from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def test_memories_timeline_adapter_continues_empty_batches_and_forwards_signal():
    node = shutil.which("node")
    assert node
    script = r'''
const fs=require("fs"), vm=require("vm"), assert=require("assert/strict");
const source=fs.readFileSync("src/photo_search/web/app.js","utf8");
const begin=source.indexOf("  function mountMemoryTimeline(section)"), end=source.indexOf("  function loadMemoriesRoute()",begin);
assert(begin>=0 && end>begin);
let opts, calls=[], bodies=[];
const host={}, state={memories:{timelineMount:null},currentView:"memories"};
const window={PhotoTimeline:{mount(o){opts=o;return {dispose(){}}}}};
const ctx={state,window,document:{getElementById(){return host}},els:{memoriesStatus:{}},
 timelineRenderAsset(){},URLSearchParams,request(path,init){calls.push({path,signal:init.signal}); return Promise.resolve({body:bodies.shift()});}};
vm.createContext(ctx); vm.runInContext(source.slice(begin,end),ctx); ctx.mountMemoryTimeline("day");
(async()=>{
 const signal={}; bodies=[{assets:[],next_cursor:"n1"},{assets:[{asset_id:7}],next_cursor:null}];
 let result=await opts.adapter.fetchPage({kind:"all",limit:"50"},signal);
 assert.equal(result.assets[0].asset_id,7); assert.equal(calls.length,2); assert(calls[1].path.includes("cursor=n1")); assert(calls[0].path.includes("memory_type=day")); assert.equal(calls[1].signal,signal);
 calls=[]; bodies=[{assets:[],previous_cursor:"p1"},{assets:[{asset_id:2}],previous_cursor:null}];
 result=await opts.adapter.fetchPage({before_anchor:"old"},signal);
 assert.equal(result.assets[0].asset_id,2); assert(calls[1].path.includes("before_cursor=p1")); assert(!calls[1].path.includes("before_anchor"));
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_reselecting_current_memory_mode_does_not_add_history_or_reload():
    node = shutil.which("node")
    assert node
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const source=fs.readFileSync("src/photo_search/web/app.js","utf8");
const begin=source.indexOf("  function setMemoryMode(mode)"), end=source.indexOf("  function mountMemoryTimeline(",begin);
assert(begin>=0 && end>begin);
let pushes=0,reloads=0,writes=0;
const state={memories:{activeMode:"timeline"}};
const window={location:{href:"http://localhost/?view=memories&mode=timeline"},history:{pushState(){pushes++},replaceState(){}}};
const ctx={state,window,URL,localStorage:{setItem(){writes++}},loadMemoriesRoute(){reloads++}};
vm.createContext(ctx);vm.runInContext(source.slice(begin,end),ctx);
ctx.setMemoryMode("timeline");assert.equal(pushes,0);assert.equal(reloads,0);assert.equal(writes,0);
ctx.setMemoryMode("cards");assert.equal(pushes,1);assert.equal(reloads,1);assert.equal(writes,1);
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
