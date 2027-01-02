"""Synthetic accounting tests for build status, independent of models and real photos."""
import sqlite3

from photo_search.artifacts.store import generation_id_for
from photo_search.ocr.contract import OCR_ACTIVE_PROCESSOR_IDS, OCR_TASK_TYPE
from photo_search.refresh.progress import ocr_enrichment_counts, semantic_breakdown
from photo_search.refresh.state import RefreshStatus


class Catalog:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE assets(asset_id INTEGER, sha256 TEXT);
        CREATE TABLE file_locations(asset_id INTEGER, source_id INTEGER, availability TEXT, relative_path TEXT DEFAULT 'fixture.jpg');
        CREATE INDEX idx_file_locations_asset ON file_locations(asset_id);
        CREATE TABLE asset_video_metadata(asset_id INTEGER, input_revision TEXT, probe_status TEXT);
        CREATE TABLE jobs(subject_id TEXT, subject_type TEXT, input_revision TEXT,
                          task_type TEXT, processor_id TEXT, state TEXT);
        CREATE TABLE artifacts(artifact_id INTEGER, input_revision TEXT);
        CREATE TABLE index_entries(asset_id INTEGER, artifact_id INTEGER, space_id TEXT,
                                   generation_id TEXT, state TEXT);
        CREATE TABLE asset_ocr_text(asset_id INTEGER, input_revision TEXT);
        """)

    def read_one(self, sql, parameters):
        return self.db.execute(sql, parameters).fetchone()


def test_semantic_counts_unique_current_confirmed_generation_and_present_scope():
    c = Catalog()
    c.db.executemany("INSERT INTO assets VALUES (?, ?)", [(i, f"rev{i}") for i in range(1, 5)])
    c.db.executemany("INSERT INTO file_locations(asset_id, source_id, availability) VALUES (?, 1, ?)",
                     [(1, "PRESENT"), (2, "PRESENT"), (3, "PRESENT"), (4, "MISSING")])
    c.db.executemany("INSERT INTO jobs VALUES (?, 'asset', ?, 'image_embedding', 'p', 'SUCCEEDED')",
                     [(str(i), f"rev{i}") for i in range(1, 5)])
    c.db.executemany("INSERT INTO artifacts VALUES (?, ?)", [(1, "rev1"), (2, "old"), (3, "rev2"), (4, "rev4")])
    generation = generation_id_for("s", "p")
    c.db.executemany("INSERT INTO index_entries VALUES (?, ?, 's', ?, 'CONFIRMED')", [
        (1, 1, generation), (1, 1, generation), (2, 2, generation),
        (2, 3, "other"), (4, 4, generation),
    ])
    counts = semantic_breakdown(c, space_id="s", processor_id="p", source_id=1)
    assert counts["total"] == 3
    assert counts["confirmed"] == 1
    assert counts["confirmed"] <= counts["total"]


def test_ocr_precedence_is_disjoint_and_ignores_old_revision():
    c = Catalog()
    c.db.executemany("INSERT INTO assets VALUES (?, ?)", [(i, f"r{i}") for i in range(1, 8)])
    c.db.executemany("INSERT INTO file_locations(asset_id, source_id, availability) VALUES (?, 1, 'PRESENT')", [(i,) for i in range(1, 8)])
    processor = OCR_ACTIVE_PROCESSOR_IDS[0]
    rows = [(1, 'RUNNING'), (2, 'RUNNING'), (3, 'QUEUED'), (4, 'RETRY_WAIT'),
            (5, 'BLOCKED'), (6, 'FAILED')]
    c.db.executemany("INSERT INTO jobs VALUES (?, 'asset', ?, ?, ?, ?)",
                     [(str(i), f"r{i}", OCR_TASK_TYPE, processor, state) for i, state in rows])
    c.db.execute("INSERT INTO jobs VALUES ('7', 'asset', 'old', ?, ?, 'RUNNING')", (OCR_TASK_TYPE, processor))
    # Competing active states on the other active processor must still yield one class.
    c.db.execute("INSERT INTO jobs VALUES ('2', 'asset', 'r2', ?, ?, 'QUEUED')",
                 (OCR_TASK_TYPE, OCR_ACTIVE_PROCESSOR_IDS[1]))
    c.db.execute("INSERT INTO jobs VALUES ('3', 'asset', 'r3', ?, ?, 'RETRY_WAIT')",
                 (OCR_TASK_TYPE, OCR_ACTIVE_PROCESSOR_IDS[1]))
    c.db.execute("INSERT INTO asset_ocr_text VALUES (1, 'r1')")
    counts = ocr_enrichment_counts(c, source_id=1)
    for key in ('succeeded', 'running', 'queued', 'retry_wait', 'blocked', 'failed', 'unattempted'):
        assert counts[key] == 1
    assert counts['pending'] == 3
    assert sum(counts[key] for key in ('succeeded', 'running', 'queued', 'retry_wait', 'blocked', 'failed', 'unattempted')) == counts['total']


def test_duplicate_activity_does_not_refresh_progress_clock():
    times = iter([1000, 2000, 40000])
    status = RefreshStatus(refresh_id='x', source_ids=None, batch_size=1,
                           started_at_ms=0, now_ms=lambda: next(times))
    assert status.snapshot()['progress_updated_at_ms'] is None
    status.set_activity(phase='semantic', detail='encoding_images', completed=1, total=2)
    status.set_activity(phase='semantic', detail='encoding_images', completed=1, total=2)
    assert status.snapshot()['progress_updated_at_ms'] == 1000
    status.set_activity(phase='semantic', detail='encoding_images', completed=0, total=2)
    assert status.snapshot()['activity']['completed'] == 0
    assert status.snapshot()['progress_updated_at_ms'] == 40000


def test_frontend_statuses_and_candidate_area():
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    assert node
    script = r'''
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
let source = fs.readFileSync("src/photo_search/web/app.js", "utf8");
source = source.replace('  if (document.readyState === "loading") {',
  '  globalThis.ui = {ocrProgressText, refreshActivityText, renderCandidateTaskArea};\n  if (document.readyState === "loading") {');
const elements = {};
function element() { return {children: [], textContent: "", className:"", disabled:false,
  replaceChildren() {this.children = [];}, appendChild(x) {this.children.push(x);}, addEventListener() {}}; }
const context = {window: {}, document: {readyState:"loading", addEventListener(){}, createElement:element,
  getElementById(id){return elements[id] || null;}}, Date:{now:()=>100000}};
vm.createContext(context); vm.runInContext(source, context);
const ui = context.ui;
let text = ui.ocrProgressText({state:"IN_PROGRESS", pending:3, running:1, queued:1, retry_wait:1});
assert.match(text, /正在识别/); assert.match(text, /排队中/); assert.match(text, /等待重试/);
text = ui.ocrProgressText({state:"IN_PROGRESS", running:1, queued:2, retry_wait:0, fallback_ordered:4, fallback_uncertain:1});
assert.match(text, /可能 GPU 故障转 CPU 4 张（按任务时间推测）/);
assert.match(text, /无法确认是否兜底/); assert.match(text, /正在识别/); assert.match(text, /排队中/);
text = ui.ocrProgressText({state:"COMPLETE", succeeded:2});
assert.doesNotMatch(text, /GPU 故障转 CPU/);
text = ui.ocrProgressText({state:"COMPLETE", succeeded:2, failed:1, fallback_uncertain:1});
assert.match(text, /1 张识别失败/); assert.match(text, /无法确认/);
text = ui.ocrProgressText({state:"IN_PROGRESS", pending:3});
assert.match(text, /等待处理或执行/); assert.doesNotMatch(text, /正在识别/);
let status = {running:true, worker_alive:true, progress_updated_at_ms:65000,
 activity:{phase:"semantic", detail:"encoding_images", completed:1, total:2}};
assert.match(ui.refreshActivityText(status).join(" "), /暂未报告新的处理进度，请检查运行状态/);
status.activity.waiting_reason="MODEL_RESOURCE";
assert.match(ui.refreshActivityText(status).join(" "), /等待模型资源/);
assert.doesNotMatch(ui.refreshActivityText(status).join(" "), /暂未报告新的处理进度/);
status.worker_alive=false; assert.match(ui.refreshActivityText(status).join(" "), /后台线程已退出/);
status.worker_alive=true; status.progress_updated_at_ms=null; status.updated_at_ms=65000;
assert.match(ui.refreshActivityText(status).join(" "), /暂未报告/);
status = {mode:"build", running:true, worker_alive:true, progress_updated_at_ms:65000,
 activity:{phase:"face", detail:"processing_faces", metric:"visited", completed:25, total:4683}};
for (const [work, label] of Object.entries({checking_faces:"核对已有人脸识别结果",
  associating_faces:"匹配人物归属", publishing_faces:"写入人脸索引", republishing_faces:"更新归组后的人脸索引"})) {
  const publishing = work.includes("publishing");
  Object.assign(status.activity, {work_state:work, metric:publishing ? null : "visited",
    detail:publishing ? "preparing_index" : "processing_faces", total:publishing ? null : 4683});
  text = ui.refreshActivityText(status).join(" ");
  assert.ok(text.includes(label));
  assert.match(text, publishing ? /已处理索引队列：25/ : /已检查照片：25.*候选照片：4683/);
  assert.match(text, /尚未收到等待原因/);
  assert.doesNotMatch(text, /检测和识别人脸|本轮已执行/);
}
status.activity = {phase:"semantic", detail:"encoding_images", work_state:"confirming",
 current_operation:"counting_backlog", operation_started_at_ms:60000};
text = ui.refreshActivityText(status).join(" ");
assert.match(text, /正在统计画面索引覆盖和待处理任务.*当前操作已持续：40 秒.*当前操作尚未返回/);
assert.doesNotMatch(text, /正在写入和确认索引|任务可能超时/);
status.activity.operation_started_at_ms=99000;
text = ui.refreshActivityText(status).join(" ");
assert.match(text, /当前操作已持续：1 秒.*最近进度：35 秒前/);
assert.doesNotMatch(text, /尚未返回|尚未收到等待原因|请检查运行状态/);
status.activity.operation_started_at_ms=60000;
for (const pause_state of ["PAUSED", "PAUSING"]) {
  text = ui.refreshActivityText({...status, pause_state}).join(" ");
  assert.doesNotMatch(text, /尚未返回|尚未收到等待原因|请检查运行状态/);
}
status.activity.waiting_reason="MODEL_RESOURCE";
text = ui.refreshActivityText(status).join(" ");
assert.match(text, /正在等待模型资源/);
assert.doesNotMatch(text, /当前操作|尚未收到等待原因|请检查运行状态/);
const provider={provider_id:"candidate",installed:true,index_state:"READY"};
const area=elements["candidate-task-candidate"]=element();
const active=elements["active-search-model"]=element(); active.textContent="当前搜索模型：active；有效向量：5";
ui.renderCandidateTaskArea(provider,{provider_id:"candidate",status:"RUNNING",confirmed_entries:2});
assert.match(area.children[0].textContent, /RUNNING/); assert.equal(area.children[2].textContent,"暂停");
const pauseButton = area.children[2];
ui.renderCandidateTaskArea(provider,{provider_id:"candidate",status:"RUNNING",confirmed_entries:3});
assert.equal(area.children[2], pauseButton);
ui.renderCandidateTaskArea(provider,{provider_id:"candidate",status:"FAILED",confirmed_entries:2});
assert.match(area.children[0].textContent, /FAILED/); assert.equal(area.children[2].textContent,"继续建库");
assert.equal(active.textContent,"当前搜索模型：active；有效向量：5");
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_worker_liveness_is_separate_from_running_flag():
    from photo_search.api.refresher import LibraryRefresher

    class Worker:
        def __init__(self, alive):
            self.alive = alive

        def is_alive(self):
            return self.alive

    refresher = LibraryRefresher(lambda: None)
    refresher._running = True
    refresher._thread = Worker(True)
    assert refresher.status()["running"] is True
    assert refresher.status()["worker_alive"] is True
    refresher._thread.alive = False
    assert refresher.status()["running"] is True
    assert refresher.status()["worker_alive"] is False
    refresher._running = False
    assert refresher.status()["running"] is False


def test_classification_progress_frontend_compatibility():
    import shutil
    import subprocess
    from pathlib import Path

    script = r'''
const fs=require("fs"), vm=require("vm"), assert=require("assert/strict");
let code=fs.readFileSync("src/photo_search/web/app.js","utf8");
code=code.replace('  if (document.readyState === "loading") {', '  globalThis.ui={refreshActivityText,state};\n  if (document.readyState === "loading") {');
const context={window:{},document:{readyState:"loading",addEventListener(){},getElementById(){return null}},Date:{now:()=>100000}};
vm.createContext(context);vm.runInContext(code,context);const ui=context.ui;
ui.state.sources=[{source_id:7,display_name:"旅行"}];
let s={mode:"build",running:true,worker_alive:true,progress_updated_at_ms:90000,activity:{phase:"semantic",detail:"classifying_images",completed:350,total:null,source_id:7,source_index:2,source_total:5,classification_progress:{resumed:true,recheck_required:false,checked_total:12350,checked_this_run:350,checked_saved:12000,registered_total:8200,excluded_total:4150,pending_registration:230}}};
let lines=ui.refreshActivityText(s).join(" ");
for(const text of ["累计已检查：12350","本轮检查：350","已保存进度：12000","已登记候选：8200","待登记候选：230","不支持或异常：4150","已恢复上次建库进度","当前分类来源：旅行","来源进度：2 / 5"]) assert.ok(lines.includes(text),text);
assert.ok(!lines.includes("已检查：350"));
s.activity.classification_progress.recheck_required=true;lines=ui.refreshActivityText(s).join(" ");assert.match(lines,/重新核对必要范围/);assert.doesNotMatch(lines,/已恢复上次/);
s.activity.classification_progress={invalidated:true};lines=ui.refreshActivityText(s).join(" ");assert.match(lines,/需要重新确认/);assert.doesNotMatch(lines,/累计已检查/);
delete s.activity.classification_progress;lines=ui.refreshActivityText(s).join(" ");assert.match(lines,/已检查：350/);
s.activity={phase:"face",detail:"processing_faces",completed:3,total:10,current_task:4,succeeded:2,current_operation:"detecting_faces"};lines=ui.refreshActivityText(s).join(" ");assert.match(lines,/本轮已执行：3/);assert.match(lines,/正在检测人脸/);assert.match(lines,/成功 2/);
s.activity={phase:"semantic",detail:"encoding_images",completed:5,total:10,run_confirmed:3};lines=ui.refreshActivityText(s).join(" ");assert.match(lines,/画面索引覆盖：5/);assert.match(lines,/本轮目标已确认：3/);
'''
    result = subprocess.run([shutil.which("node"), "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_terminal_classification_failure_keeps_user_facing_reason():
    import shutil
    import subprocess
    from pathlib import Path

    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
let code=fs.readFileSync("src/photo_search/web/app.js","utf8");
code=code.replace('  if (document.readyState === "loading") {',
  '  globalThis.ui={renderRefresh, setup(node){els={refreshStatus:node,sourcesList:{}}; updateSourceActions=function(){}; updateGlobalRefreshActions=function(){}; setStatus=function(target){target.children=[]};}};\n  if (document.readyState === "loading") {');
function node(){return {children:[],textContent:"",hidden:false,appendChild(x){this.children.push(x)},setAttribute(){}}}
const context={window:{},document:{readyState:"loading",addEventListener(){},createElement:node,getElementById(){return null}},Date:{now:()=>100000}};
vm.createContext(context);vm.runInContext(code,context);
const output=node();context.ui.setup(output);
let status={running:false,mode:"build",state:"FAILED",counters:{},failed_stages:[],activity:{phase:"semantic",detail:"classifying_images",classification_progress:{invalidated:true}}};
context.ui.renderRefresh(status);assert.match(output.children.map(x=>x.textContent).join(" "),/图库内容已变化/);
status.activity.classification_progress={invalidated:true,save_failed:true};context.ui.renderRefresh(status);
assert.match(output.children.map(x=>x.textContent).join(" "),/保存分类进度失败/);
status.activity={phase:"enrichment",detail:"final_checks"}; status.stages={semantic:{classification_invalidated:true}};context.ui.renderRefresh(status);
assert.match(output.children.map(x=>x.textContent).join(" "),/图库内容已变化/);
'''
    result = subprocess.run([shutil.which("node"), "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
