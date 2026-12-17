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
u.setup(build,sync,storage); u.updateGlobalRefreshActions(); assert.equal(build.hidden,true); assert.equal(retry.hidden,false);
u.state.refreshStatusReadFailed=false; u.state.refreshStatus={state:"COMPLETE",mode:"build"};
u.state.sources=[{source_id:1}]; u.state.sourceBuildProgress={"1":{built:true, stages:{semantic:{state:"SEARCHABLE"},ocr:{state:"COMPLETE"}}}};
u.updateGlobalRefreshActions(); assert.equal(build.hidden,true); assert.equal(retry.hidden,true);
u.state.sourceBuildProgress["1"].stages.gps={state:"NOT_STARTED",total:0};u.updateGlobalRefreshActions();assert.equal(retry.hidden,true);
u.state.sourceBuildProgress["1"].stages.gps.total=1;u.updateGlobalRefreshActions();assert.equal(retry.hidden,false);delete u.state.sourceBuildProgress["1"].stages.gps;
u.state.sourceBuildProgress["1"].stages.semantic.state="BUILDING";u.updateGlobalRefreshActions(); assert.equal(build.hidden,false);
u.state.refreshStatusReadFailed=true; u.updateGlobalRefreshActions(); assert.equal(build.hidden,true);assert.equal(retry.hidden,false);
u.state.refreshStatusReadFailed=false;u.state.refreshRunning=true;u.state.refreshStatus={state:"COMPLETE",mode:"refresh"};u.updateGlobalRefreshActions();assert.equal(build.hidden,true);assert.equal(retry.hidden,false);
u.state.refreshRunning=false;
u.state.sourceBuildProgress={};u.updateGlobalRefreshActions(); assert.equal(build.hidden,true);assert.equal(retry.hidden,false);
u.state.refreshStatus={state:"PARTIAL_FAILED",mode:"build",failed_stages:["semantic-backlog"]};u.updateGlobalRefreshActions();assert.equal(build.hidden,false);assert.equal(retry.hidden,false);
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
