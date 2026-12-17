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
const target = {textContent:""}, retry = {}, unknown = {}, build = {}, sync = {};
const document = {readyState:"loading", addEventListener(){}, getElementById(id){return id === "management-overview-status" ? target : id === "build-status-retry" ? retry : id === "build-status-unknown" ? unknown : null;}};
const window = {};
let code = fs.readFileSync("src/photo_search/web/app.js", "utf8");
code = code.replace('  if (document.readyState === "loading")', `  globalThis.ui = {state, updateManagementOverview, storageOverview, updateGlobalRefreshActions, setup(b,s){els={buildAllLibrary:b,refreshLibrary:s};}};
  if (document.readyState === "loading")`);
const context = {document, window, setTimeout, clearTimeout}; vm.createContext(context); vm.runInContext(code, context);
const u = context.ui;
u.updateManagementOverview(); assert.match(target.textContent, /无法确定/); assert.match(target.textContent, /未核验/);
u.state.sourcesLoaded=true; u.state.sources=[{},{}]; u.state.sourceStatisticsStatusKnown=true;
u.state.refreshStatus={state:"PARTIAL_FAILED", counters:{sources_failed:1}}; u.updateManagementOverview();
assert.match(target.textContent,/图库：2/); assert.match(target.textContent,/失败/); assert.match(target.textContent,/无法确定/);
u.state.refreshStatusReadFailed=true; u.updateManagementOverview(); assert.match(target.textContent,/读取失败/);
u.setup(build,sync); u.updateGlobalRefreshActions(); assert.equal(build.hidden,true); assert.equal(retry.hidden,false);
u.state.refreshStatusReadFailed=false; u.state.refreshStatus={state:"COMPLETE",mode:"build"};
u.state.sources=[{source_id:1}]; u.state.sourceBuildProgress={"1":{built:true, stages:{semantic:{state:"SEARCHABLE"},ocr:{state:"COMPLETE"}}}};
u.updateGlobalRefreshActions(); assert.equal(build.hidden,true); assert.equal(retry.hidden,true);
u.state.sourceBuildProgress["1"].stages.semantic.state="BUILDING";u.updateGlobalRefreshActions(); assert.equal(build.hidden,false);
u.state.sourceBuildProgress={};u.updateGlobalRefreshActions(); assert.equal(build.hidden,true);assert.equal(retry.hidden,false);
u.state.refreshStatus={state:"PARTIAL_FAILED",mode:"build",failed_stages:["semantic-backlog"]};u.updateGlobalRefreshActions();assert.equal(build.hidden,false);assert.equal(retry.hidden,false);
let summary = u.storageOverview({exists:true,physical_bytes:42}, null); assert.match(summary,/总占用：无法确定/); assert.match(summary,/尚无检查结果/);
summary = u.storageOverview({physical_bytes:42}, {partial:true,directories:{vectors:{bytes:123},thumbnails:{bytes:0}}});
assert.match(summary,/部分结果/); assert.doesNotMatch(summary,/搜索索引：尚无/); assert.doesNotMatch(summary,/缩略图：尚无/);
'''
    result = subprocess.run([node, "-e", script], text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
