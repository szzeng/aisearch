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
assert.match(target.textContent,/照片来源：2/); assert.match(target.textContent,/失败/); assert.match(target.textContent,/无法确定/);
u.state.refreshStatusReadFailed=true; u.updateManagementOverview(); assert.match(target.textContent,/读取失败/);
u.setup(build,sync,storage); u.updateGlobalRefreshActions(); assert.equal(build.hidden,true); assert.equal(retry.hidden,false);assert.equal(unknown.hidden,true);
u.state.buildStatusCheckRequested=true;u.state.sourcePathsLoaded=true;u.state.sourcePathsById={"1":"path"};
u.state.refreshStatusReadFailed=false; u.state.refreshStatus={state:"COMPLETE",mode:"build"};
u.state.sources=[{source_id:1}]; u.state.sourceBuildProgress={"1":{built:true, stages:{semantic:{state:"SEARCHABLE"},ocr:{state:"COMPLETE"}}}};
u.updateGlobalRefreshActions(); assert.equal(build.hidden,true); assert.equal(retry.hidden,false);assert.match(unknown.textContent,/未发现需要继续/);
u.state.sourceBuildProgress["1"].stages.gps={state:"NOT_STARTED",total:0};u.updateGlobalRefreshActions();assert.equal(retry.hidden,false);
u.state.sourceBuildProgress["1"].stages.gps.total=1;u.updateGlobalRefreshActions();assert.equal(retry.hidden,false);assert.match(unknown.textContent,/可继续建库/);
u.state.sources[0].display_name="旅行";u.state.sourceBuildProgress["1"].stages.gps={state:"UNAVAILABLE",total:5};u.updateGlobalRefreshActions();assert.match(unknown.textContent,/来源「旅行」定位信息不可用/);
u.state.sourceBuildProgress["1"].stages.gps={state:"BLOCKED",total:5};u.updateGlobalRefreshActions();assert.match(unknown.textContent,/定位信息受阻/);delete u.state.sourceBuildProgress["1"].stages.gps;
u.state.sourceBuildProgress["1"].stages.face={state:"PENDING",total:5,pending:0};u.updateGlobalRefreshActions();assert.match(unknown.textContent,/可继续建库/);delete u.state.sourceBuildProgress["1"].stages.face;
u.state.sourceBuildStatusBatch={};u.updateGlobalRefreshActions();assert.match(unknown.textContent,/正在读取各来源的建库进度/);assert.doesNotMatch(unknown.textContent,/建库进度尚未读到/);
u.state.sourceBuildStatusBatch=null;u.state.sourceBuildStatusError="[NETWORK_ERROR] 读取失败";u.updateGlobalRefreshActions();assert.match(unknown.textContent,/来源建库进度读取失败/);u.state.sourceBuildStatusError=null;
u.state.sourceStatisticsBatchError="缓存保存失败";u.state.sourceStatisticsBatch={};u.state.sourceBuildProgress["1"].stages.semantic.state="BUILDING";u.updateGlobalRefreshActions();assert.equal(build.hidden,false);u.state.sourceStatisticsBatchError=null;u.state.sourceStatisticsBatch=null;
u.state.sourceBuildProgress["1"].stages.semantic.state="BUILDING";u.updateGlobalRefreshActions(); assert.equal(build.hidden,false);
u.state.refreshStatusReadFailed=true; u.updateGlobalRefreshActions(); assert.equal(build.hidden,true);assert.equal(retry.hidden,false);assert.match(unknown.textContent,/任务状态读取失败/);
u.state.refreshStatusReadFailed=false;u.state.refreshRunning=true;u.state.refreshStatus={state:"COMPLETE",mode:"refresh"};u.updateGlobalRefreshActions();assert.equal(build.hidden,true);assert.equal(retry.hidden,false);
u.state.refreshRunning=false;
u.state.sourceBuildProgress={};u.updateGlobalRefreshActions(); assert.equal(build.hidden,true);assert.equal(retry.hidden,false);
u.state.refreshStatus={state:"PARTIAL_FAILED",mode:"build",failed_stages:["semantic-backlog"]};u.updateGlobalRefreshActions();assert.equal(build.hidden,true);assert.equal(retry.hidden,false);
u.state.sourceBuildProgress={"1":{built:true,stages:{semantic:{state:"SEARCHABLE"},face:{state:"COMPLETE"}}}};u.updateGlobalRefreshActions();assert.equal(build.hidden,true);assert.match(unknown.textContent,/未发现需要继续/);
u.state.sourceBuildProgress={"1":{built:true,stages:{semantic:{state:"UNAVAILABLE"}}}};u.updateGlobalRefreshActions();assert.equal(build.hidden,true);assert.match(unknown.textContent,/画面搜索索引不可用/);
u.state.sourceBuildProgress={"1":{built:true,stages:{semantic:{state:"BUILDING"}}}};u.updateGlobalRefreshActions();assert.equal(build.hidden,false);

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


def test_build_status_uses_authoritative_read_independent_of_statistics():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the JavaScript probe")
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const retry={},unknown={},build={},sync={},primary={textContent:'建库/补齐',hidden:false,attrs:{'data-primary-build':'1'},getAttribute(k){return this.attrs[k]},setAttribute(k,v){this.attrs[k]=v}};
const document={readyState:'loading',addEventListener(){},getElementById(id){return id==='build-status-retry'?retry:id==='build-status-unknown'?unknown:null}};
let code=fs.readFileSync('src/photo_search/web/app.js','utf8');
code=code.replace('  if (document.readyState === "loading")',`  globalThis.ui={state,retryBuildStatus,loadSourceDetail,setup(fn){els={buildAllLibrary:build,refreshLibrary:sync,views:{sources:{hidden:false}},sourcesList:{querySelectorAll(){return [primary]}}};request=fn;pollRefresh=()=>{};renderSources=renderSourceDetail=()=>{};element=()=>({addEventListener(){}});}};
  if (document.readyState === "loading")`);
const ctx={document,window:{AbortController},build,sync,primary,setTimeout,clearTimeout};vm.createContext(ctx);vm.runInContext(code,ctx);
const ui=ctx.ui,calls=[];
ui.setup(path=>new Promise((resolve,reject)=>calls.push({path,resolve,reject})));
Object.assign(ui.state,{sourcesLoaded:true,sources:[{source_id:1}],sourcePathsLoaded:true,sourcePathsById:{'1':'library'},sourceStatisticsStatusKnown:true,sourceStatisticsBatchError:'写入失败',sourceStatisticsSnapshots:{'1':{stale:false}}});
(async()=>{
 ui.retryBuildStatus();await Promise.resolve();assert.equal(calls[0].path,'/sources');
 const panel={textContent:'',appendChild(){}};ui.loadSourceDetail(ui.state.sources[0],panel,ui.state.sourceDetailGeneration,false,true,true);
 assert.equal(calls[1].path,'/source-statistics/1');
 calls[1].resolve({body:{saved:false,detail:{counts:{assets:0},progress:{stages:{semantic:{state:'UNBUILT'}}}}}});
 await new Promise(setImmediate);assert.equal(ui.state.sourceBuildProgress['1'],undefined);
 calls[0].resolve({body:{sources:[{source_id:1,root_path:'library',progress:{built:true,stages:{semantic:{state:'BUILDING'}}}}]}});
 await new Promise(setImmediate);assert.equal(build.hidden,false);assert.equal(build.disabled,false);assert.equal(primary.textContent,'继续建库');
 ui.loadSourceDetail(ui.state.sources[0],panel,ui.state.sourceDetailGeneration,false,true,true);
 calls[2].reject({message:'统计不可用'});await new Promise(setImmediate);
 assert.equal(ui.state.sourceBuildProgress['1'].stages.semantic.state,'BUILDING');assert.equal(build.hidden,false);
 ui.retryBuildStatus();await Promise.resolve();assert.equal(ui.state.sourceBuildProgress['1'].stages.semantic.state,'BUILDING');
 calls[3].reject({message:'暂时失败'});await new Promise(setImmediate);
 assert.equal(ui.state.sourceBuildProgress['1'].stages.semantic.state,'BUILDING');assert.match(ui.state.sourceBuildStatusError,/暂时失败/);assert.equal(build.disabled,true);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], text=True, encoding="utf-8", capture_output=True, check=False)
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


def test_continue_build_targets_only_checked_sources_and_stops_on_errors():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the JavaScript probe")
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const build={},sync={},msg={},retry={},unknown={},feedback={};const calls=[];
const document={readyState:"loading",addEventListener(){},getElementById(id){return id==="build-status-retry"?retry:id==="build-status-unknown"?unknown:id==="build-continue-error"?feedback:null}};
const window={};let code=fs.readFileSync("src/photo_search/web/app.js","utf8");
code=code.replace('  if (document.readyState === "loading")', `  globalThis.ui={state,updateGlobalRefreshActions,continueCheckedBuild,setup(b,s,m,c){els={buildAllLibrary:b,refreshLibrary:s,refreshStatus:m};refreshLibrary=(ids,mode,done)=>c.push({ids,mode,done});}};
  if (document.readyState === "loading")`);
const ctx={document,window,setTimeout,clearTimeout};vm.createContext(ctx);vm.runInContext(code,ctx);const u=ctx.ui;
u.setup(build,sync,msg,calls);u.state.sourcesLoaded=true;u.state.sourcePathsLoaded=true;u.state.sourceStatisticsStatusKnown=true;u.state.buildStatusCheckRequested=true;
function sources(n,pending){u.state.sources=[];u.state.sourcePathsById={};u.state.sourceBuildProgress={};for(let i=1;i<=n;i++){u.state.sources.push({source_id:i});u.state.sourcePathsById[i]="path"+i;u.state.sourceBuildProgress[i]={built:true,stages:{semantic:{state:pending.includes(i)?"BUILDING":"SEARCHABLE"}}};}}
(async()=>{
 sources(3,[1,3]);u.state.sourceBuildProgress[2].stages.face={state:"PENDING",total:3,pending:0,attempted:2,handled:1};u.updateGlobalRefreshActions();u.continueCheckedBuild();assert.equal(calls.length,1);assert.deepEqual(Array.from(calls[0].ids),[1,2,3]);assert.equal(calls[0].mode,"build");calls[0].done(true);await Promise.resolve();
 calls.length=0;sources(3,[1,3]);u.updateGlobalRefreshActions();u.continueCheckedBuild();assert.deepEqual(Array.from(calls[0].ids),[1,3]);calls[0].done(true);await Promise.resolve();
 calls.length=0;sources(2,[]);u.continueCheckedBuild();assert.equal(calls.length,0);assert.match(msg.textContent,/范围尚未确认/);
 sources(65,Array.from({length:65},(_,i)=>i+1));u.continueCheckedBuild();assert.equal(calls.length,1);assert.equal(calls[0].ids.length,64);calls[0].done(true);await Promise.resolve();assert.equal(calls.length,2);assert.deepEqual(Array.from(calls[1].ids),[65]);calls[1].done(false);assert.match(feedback.textContent,/已确认提交 64 个来源/);msg.textContent="后续任务进度";u.updateGlobalRefreshActions();assert.match(feedback.textContent,/已确认提交 64 个来源/);
 calls.length=0;sources(65,Array.from({length:65},(_,i)=>i+1));u.continueCheckedBuild();calls[0].done(true);u.state.sourcePathsById[65]="replaced";await Promise.resolve();assert.equal(calls.length,1);assert.match(feedback.textContent,/来源列表已变化/);
 calls.length=0;sources(3,[1]);u.state.sourceStatisticsBatch={};u.continueCheckedBuild();assert.equal(calls.length,1);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


def test_source_read_failure_is_not_empty_and_folder_stops_loading():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the JavaScript probe")
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const elements={},calls=[];
function el(){return {children:[],querySelectorAll(){return [];},replaceChildren(){this.children=[];},
  appendChild(child){this.children.push(child);},addEventListener(){}};}
const document={readyState:"loading",addEventListener(){},createElement:el,
  getElementById(id){return elements[id] || (elements[id]=el());}};
const code=fs.readFileSync("src/photo_search/web/app.js","utf8").replace(
  '  if (document.readyState === "loading")', `
  globalThis.ui={state,loadSources,retryBuildStatus,renderSources,renderFolders,showTimelineEmptyMessage,
    setup(nodes,fail){els=nodes;request=fail;}};
  if (document.readyState === "loading")`);
const context={document,window:{},setTimeout,clearTimeout};
vm.runInNewContext(code,context);
const u=context.ui, folder=document.getElementById("browse-folder-status");
const timeline={classList:{contains(){return false;}}};
const nodes={sourcesList:el(),sourcesStatus:el(),views:{sources:{hidden:true}},
  browseTimeline:{querySelector(){return timeline;}}};
u.setup(nodes,async path=>{calls.push(path);throw {code:"NETWORK_ERROR",message:"offline"};});
u.state.currentView="browse";u.state.browse.mode="folder";u.state.browse.sourceId="";
(async()=>{
  const loading=u.loadSources();
  u.renderFolders(false);assert.match(folder.textContent,/正在读取/);
  await loading;
  assert.equal(u.state.sourcesLoadFailed,true);
  assert.match(folder.textContent,/读取失败.*检查建库状态/);
  assert.deepEqual(calls,["/sources/summary"]);
  u.renderSources();
  assert.match(nodes.sourcesStatus.textContent,/检查建库状态/);
  assert.match(nodes.sourcesList.children.at(-1).textContent,/无法确认/);
  assert.doesNotMatch(nodes.sourcesList.children.at(-1).textContent,/还没有照片来源/);
  u.retryBuildStatus();await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(calls,["/sources/summary","/sources/summary"]);
  u.state.sourcesLoadFailed=false;u.renderSources();
  assert.match(nodes.sourcesList.children.at(-1).textContent,/还没有照片来源.*添加照片文件夹/);
  u.state.sources=[{source_id:1,last_successful_scan:1}];u.state.browse.timelineMount={};
  u.state.browse.folder.recursive=false;u.showTimelineEmptyMessage({source_id:1});
  assert.match(timeline.textContent,/这一层.*包含子文件夹/);
  u.state.browse.folder.recursive=true;u.showTimelineEmptyMessage({source_id:1});
  assert.doesNotMatch(timeline.textContent,/这一层/);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
