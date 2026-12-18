"""Focused state presentation checks for personal-album management."""
import shutil
import subprocess

import pytest


def test_management_overview_uses_existing_state_and_keeps_uncertainty():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the JavaScript probe")
    script = r'''
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
const target = {textContent:""}, retry = {}, unknown = {}, build = {}, sync = {}, details = {}, storage = {};
const document = {readyState:"loading", addEventListener(){}, getElementById(id){return id === "management-overview-status" ? target : id === "build-status-retry" ? retry : id === "build-status-unknown" ? unknown : id === "storage-summary-details" ? details : null;}};
const window = {};
let code = fs.readFileSync("src/photo_search/web/app.js", "utf8");
code = code.replace('  if (document.readyState === "loading")', `  globalThis.ui = {state, updateManagementOverview, storageOverview, renderDeepStorage, updateGlobalRefreshActions, retryBuildStatus, setupRetry(calls){markSourceStatisticsStale=()=>calls.push("stale");loadSources=()=>calls.push("sources");loadSourcePaths=()=>calls.push("paths");pollRefresh=()=>calls.push("status");maybeRefreshSourceStatistics=()=>calls.push("statistics");}, setup(b,s,st){els={buildAllLibrary:b,refreshLibrary:s,storageSummary:st};}};
  if (document.readyState === "loading")`);
const context = {document, window, setTimeout, clearTimeout}; vm.createContext(context); vm.runInContext(code, context);
const u = context.ui;
u.updateManagementOverview(); assert.match(target.textContent, /无法确定/); assert.match(target.textContent, /未核验/);
u.state.sourcesLoaded=true; u.state.sources=[{},{}]; u.state.sourceStatisticsStatusKnown=true;
u.state.refreshStatus={state:"PARTIAL_FAILED", counters:{sources_failed:1}}; u.updateManagementOverview();
assert.match(target.textContent,/图库：2/); assert.match(target.textContent,/失败/); assert.match(target.textContent,/无法确定/);
u.state.refreshStatusReadFailed=true; u.updateManagementOverview(); assert.match(target.textContent,/读取失败/);
u.setup(build,sync,storage); u.updateGlobalRefreshActions(); assert.equal(build.hidden,true); assert.equal(retry.hidden,false);assert.equal(unknown.hidden,true);
u.state.buildStatusCheckRequested=true;u.state.sourcePathsLoaded=true;u.state.sourcePathsById={"1":"path"};
u.state.refreshStatusReadFailed=false; u.state.refreshStatus={state:"COMPLETE",mode:"build"};
u.state.sources=[{source_id:1}]; u.state.sourceBuildProgress={"1":{built:true, stages:{semantic:{state:"SEARCHABLE"},ocr:{state:"COMPLETE"}}}};
u.updateGlobalRefreshActions(); assert.equal(build.hidden,true); assert.equal(retry.hidden,false);assert.match(unknown.textContent,/未发现需要继续/);
u.state.sourceBuildProgress["1"].stages.gps={state:"NOT_STARTED",total:0};u.updateGlobalRefreshActions();assert.equal(retry.hidden,false);
u.state.sourceBuildProgress["1"].stages.gps.total=1;u.updateGlobalRefreshActions();assert.equal(retry.hidden,false);assert.match(unknown.textContent,/定位信息尚未开始/);
u.state.sources[0].display_name="旅行";u.state.sourceBuildProgress["1"].stages.gps={state:"UNAVAILABLE",total:5};u.updateGlobalRefreshActions();assert.match(unknown.textContent,/图库「旅行」定位信息不可用/);
u.state.sourceBuildProgress["1"].stages.gps={state:"BLOCKED",total:5};u.updateGlobalRefreshActions();assert.match(unknown.textContent,/定位信息受阻/);delete u.state.sourceBuildProgress["1"].stages.gps;
u.state.sourceBuildProgress["1"].stages.face={state:"PENDING",total:5,pending:0};u.updateGlobalRefreshActions();assert.match(unknown.textContent,/人物识别尚未完成/);delete u.state.sourceBuildProgress["1"].stages.face;
u.state.sourceStatisticsBatch={};u.updateGlobalRefreshActions();assert.match(unknown.textContent,/正在读取图库建库进度/);assert.doesNotMatch(unknown.textContent,/建库进度尚未读到/);
u.state.sourceStatisticsBatch=null;u.state.sourceStatisticsBatchError="[NETWORK_ERROR] 读取失败";u.updateGlobalRefreshActions();assert.match(unknown.textContent,/图库建库进度读取失败/);u.state.sourceStatisticsBatchError=null;
u.state.sourceBuildProgress["1"].stages.semantic.state="BUILDING";u.updateGlobalRefreshActions(); assert.equal(build.hidden,false);
u.state.refreshStatusReadFailed=true; u.updateGlobalRefreshActions(); assert.equal(build.hidden,true);assert.equal(retry.hidden,false);assert.match(unknown.textContent,/任务状态读取失败/);
u.state.refreshStatusReadFailed=false;u.state.refreshRunning=true;u.state.refreshStatus={state:"COMPLETE",mode:"refresh"};u.updateGlobalRefreshActions();assert.equal(build.hidden,true);assert.equal(retry.hidden,false);
u.state.refreshRunning=false;
u.state.sourceBuildProgress={};u.updateGlobalRefreshActions(); assert.equal(build.hidden,true);assert.equal(retry.hidden,false);
u.state.refreshStatus={state:"PARTIAL_FAILED",mode:"build",failed_stages:["semantic-backlog"]};u.updateGlobalRefreshActions();assert.equal(build.hidden,true);assert.equal(retry.hidden,false);
u.state.sourceBuildProgress={"1":{built:true,stages:{semantic:{state:"SEARCHABLE"},face:{state:"COMPLETE"}}}};u.updateGlobalRefreshActions();assert.equal(build.hidden,true);assert.match(unknown.textContent,/未发现需要继续/);
u.state.sourceBuildProgress={"1":{built:true,stages:{semantic:{state:"UNAVAILABLE"}}}};u.updateGlobalRefreshActions();assert.equal(build.hidden,true);assert.match(unknown.textContent,/画面搜索索引不可用/);
u.state.sourceBuildProgress={"1":{built:true,stages:{semantic:{state:"BUILDING"}}}};u.updateGlobalRefreshActions();assert.equal(build.hidden,false);
const calls=[];u.setupRetry(calls);u.state.sourcesLoadFailed=false;u.state.sourcePathsLoaded=false;u.retryBuildStatus();assert.deepEqual(calls,["stale","paths","status","statistics"]);
calls.length=0;u.state.sourcesLoadFailed=true;u.retryBuildStatus();assert.deepEqual(calls,["stale","sources","status","statistics"]);
let summary = u.storageOverview({exists:true,physical_bytes:42}, null); assert.match(summary,/总占用：无法确定/); assert.match(summary,/尚无检查结果/);
summary = u.storageOverview({physical_bytes:42}, {partial:true,directories:{vectors:{bytes:123},thumbnails:{bytes:0}}});
assert.match(summary,/部分结果/); assert.doesNotMatch(summary,/搜索索引：尚无/); assert.doesNotMatch(summary,/缩略图：尚无/);
u.state.storageOverviewCatalog={exists:true,physical_bytes:42};u.state.storageOverviewScan={completed_at_ms:1,directories:{vectors:{bytes:100}}};u.state.storageQuickDetails="数据库页：99";
u.renderDeepStorage({status:"busy"});assert.match(storage.textContent,/42 B/);assert.doesNotMatch(storage.textContent,/搜索索引：尚无/);assert.match(storage.textContent,/占用检查锁/);assert.match(details.textContent,/数据库页：99/);
u.renderDeepStorage({status:"ok",completed_at_ms:2,directories:{vectors:{bytes:123}}});assert.match(storage.textContent,/42 B/);assert.match(storage.textContent,/123 B/);assert.match(details.textContent,/数据库页：99/);
u.renderDeepStorage({status:"busy"});assert.match(details.textContent,/123 B/);assert.match(details.textContent,/数据库页：99/);assert.match(details.textContent,/扫描占用检查锁/);
'''
    result = subprocess.run([node, "-e", script], text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


def test_storage_late_quick_result_keeps_newer_deep_scan():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the JavaScript probe")
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const summary={},details={}, control={};
const document={readyState:"loading",addEventListener(){},getElementById(){return details;}};
const window={};let code=fs.readFileSync("src/photo_search/web/app.js","utf8");
code=code.replace('  if (document.readyState === "loading")', `  globalThis.ui={state,loadStorageSummary,renderDeepStorage,setup(){els={storageSummary:summary};request=()=>new Promise(resolve=>control.resolve=resolve);}};
  if (document.readyState === "loading")`);
const ctx={document,window,summary,control,setTimeout,clearTimeout};vm.createContext(ctx);vm.runInContext(code,ctx);const ui=ctx.ui;
(async()=>{ui.setup();const pending=ui.loadStorageSummary();
ui.renderDeepStorage({status:"ok",completed_at_ms:200,directories:{vectors:{bytes:123}}});
control.resolve({body:{catalog:{exists:true,physical_bytes:42,page_count:3,page_size:1,freelist_count:0},last_deep_scan:{completed_at_ms:100,directories:{vectors:{bytes:11}}}}});
await pending;assert.match(summary.textContent,/123 B/);assert.doesNotMatch(summary.textContent,/11 B/);assert.match(details.textContent,/数据库页：3/);assert.match(details.textContent,/vectors：123 B/);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


def test_model_management_defaults_closed_and_search_link_opens_it():
    from html.parser import HTMLParser
    from pathlib import Path

    class PanelParser(HTMLParser):
        panel = None

        def handle_starttag(self, tag, attrs):
            data = dict(attrs)
            if data.get("id") == "search-model-panel":
                self.panel = (tag, data)

    panel = PanelParser()
    panel.feed(Path("src/photo_search/web/index.html").read_text(encoding="utf8"))
    assert "random-status-1-model-status-2" in Path("src/photo_search/web/index.html").read_text(encoding="utf8")
    assert panel.panel is not None
    assert panel.panel[0] == "details"
    assert "open" not in panel.panel[1]
    assert '/?view=sources#search-model-panel' in Path("src/photo_search/web/search.html").read_text(encoding="utf8")
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the JavaScript probe")
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const panel={open:false,scrolls:0,scrollIntoView(){this.scrolls++}};
const document={readyState:"loading",addEventListener(){},getElementById(id){return id==="search-model-panel"?panel:null}};
const window={};let code=fs.readFileSync("src/photo_search/web/app.js","utf8").replace('  if (document.readyState === "loading")', '  globalThis.openPanel=openSearchModelFromHash;\n  if (document.readyState === "loading")');
const ctx={document,window,setTimeout,clearTimeout};vm.createContext(ctx);vm.runInContext(code,ctx);
ctx.openPanel("sources","");assert.equal(panel.open,false);assert.equal(panel.scrolls,0);
ctx.openPanel("browse","#search-model-panel");assert.equal(panel.open,false);
ctx.openPanel("sources","#search-model-panel");assert.equal(panel.open,true);assert.equal(panel.scrolls,1);
'''
    result = subprocess.run([node, "-e", script], text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
