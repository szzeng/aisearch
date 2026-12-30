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


def test_memory_cards_late_responses_and_append_failures_do_not_overwrite():
    node = shutil.which("node")
    assert node
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const source=fs.readFileSync("src/photo_search/web/app.js","utf8");
const begin=source.indexOf("  function renderMemoryCards(body, append)"), end=source.indexOf("  function renderMemoryPreview(body)",begin);
assert(begin>=0 && end>begin);
const memory={section:"day",requestVersion:0,previewTarget:null,loading:false,cards:null,revision:null,cursor:null};
const state={memories:memory,currentView:"memories"}, els={memoriesRetry:{},memoriesStatus:{},memoriesMore:{}};
const pending=[];
const ctx={state,els,AbortController,Promise,Set,String,Boolean,encodeURIComponent,
  renderMemorySection(){},cancelMemoryRequests(){ if(memory.cardController) memory.cardController.abort(); },
  request(path,options){return new Promise((resolve,reject)=>pending.push({path,options,resolve,reject}));}};
vm.createContext(ctx); vm.runInContext(source.slice(begin,end),ctx);
const body=(kind,year,next)=>({today:"2026-10-23",catalog_filter_revision:1,favorites_revision:1,taken_time_rules_version:1,cards:{[kind]:[{memory_type:kind,year}]},status:"MORE",next_cursor:next});
(async()=>{
 const first=ctx.loadMemoryCards(false); assert(pending[0].path.includes("memory_type=day"));
 ctx.cancelMemoryRequests(); memory.requestVersion++; memory.loading=false; memory.section="month";
 const second=ctx.loadMemoryCards(false); assert(pending[0].options.signal.aborted); assert(pending[1].path.includes("memory_type=month"));
 pending[1].resolve({body:body("month",2025,"next")}); await second;
 pending[0].resolve({body:body("day",2024,null)}); await first;
 assert.equal(memory.cards.month[0].year,2025); assert.equal(memory.cards.day.length,0);
 const third=ctx.loadMemoryCards(true); assert(pending[2].path.includes("cursor=next"));
 pending[2].reject({status:503,message:"busy"}); await third;
 assert.equal(memory.cards.month[0].year,2025); assert.equal(memory.cursor,"next"); assert.equal(memory.status,"ERROR"); assert.equal(memory.retryAppend,true);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_memory_card_actions_cancel_prior_requests_and_ignore_late_completion():
    node = shutil.which("node")
    assert node
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const src=fs.readFileSync("src/photo_search/web/app.js","utf8");
const a=src.indexOf("  function memoryCardPreview("),b=src.indexOf("  function navigateMemoryRange(",a);
const memory={revision:"r",previewRequestVersion:0,section:"day",previewTarget:null};
const state={memories:memory,currentView:"memories"}, els={memoriesStatus:{},memoriesList:{children:[{dataset:{memoryKey:"day-2025"}},{dataset:{memoryKey:"day-2024"}}]}};
let pending=[],actions=[];
const ctx={state,els,AbortController,Array,Promise,encodeURIComponent,renderMemorySection(){},request(path,options){return new Promise((resolve,reject)=>pending.push({path,options,resolve,reject}));}};
vm.createContext(ctx);vm.runInContext(src.slice(a,b),ctx);
(async()=>{
 const b1={},b2={}, one=ctx.memoryCardPreview({memory_type:"day",year:2025},b1,p=>actions.push(p.year));
 const two=ctx.memoryCardPreview({memory_type:"day",year:2024},b2,p=>actions.push(p.year));
 assert(pending[0].options.signal.aborted);
 pending[0].resolve({body:{status:"READY",year:2025}}); await one;
 pending[1].resolve({body:{status:"READY",year:2024}}); await two;
 assert.deepEqual(actions,[2024]); assert.equal(b1.disabled,false); assert.equal(b2.disabled,false);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_clearing_memory_capture_range_also_clears_memory_scope():
    node = shutil.which("node")
    assert node
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const source=fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8");
const a=source.indexOf("    function clearCaptureRange()"),b=source.indexOf("    function changedRange()",a);
let calls=0;const state={scope:{memory_range:true,capture_from:"2025-10-23",capture_to_exclusive:"2025-10-24"}};
const ctx={state,adapter:{onCaptureRangeCleared(){calls++}}};vm.createContext(ctx);vm.runInContext(source.slice(a,b),ctx);ctx.clearCaptureRange();
assert.equal(state.scope.memory_range,undefined);assert.equal(state.scope.capture_from,undefined);assert.equal(state.scope.capture_to_exclusive,undefined);assert.equal(calls,1);
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_memory_cards_automatic_empty_pages_resume_revision_and_retry_bounds():
    node = shutil.which("node")
    assert node
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const src=fs.readFileSync("src/photo_search/web/app.js","utf8");
const memory={section:"day",requestVersion:0,activeMode:"cards"};
const state={memories:memory,currentView:"memories"}, timers=[], calls=[], responses=[];
const el=()=>({setAttribute(){}}), list={children:[],replaceChildren(){this.children=[]},appendChild(c){this.children.push(c)}};
const els={memoriesRetry:el(),memoriesStatus:el(),memoriesSectionDay:el(),memoriesSectionMonth:el(),
 memoriesSectionDescription:el(),memoriesBack:el(),memoriesList:Object.assign(list,el())};
const ctx={state,els,AbortController,openMemoryPreview(){},memoryCardViewAll(){},memoryCardSave(){},
 window:{PhotoMemoriesUI:{card(item){return {dataset:{memoryKey:item.memory_type+"-"+item.year}}}}},
 setTimeout(fn){timers.push(fn);return timers.length},
 request(path){calls.push(path); const body=responses.shift();assert(body);return body.fail?Promise.reject({status:body.fail}):Promise.resolve({body})}};
vm.createContext(ctx);
vm.runInContext(src.slice(src.indexOf("  function renderMemorySection()"),src.indexOf("  function renderMemoryPreview(body)")),ctx);
const page=(year,next,revision=1)=>({today:"2026-10-23",catalog_filter_revision:1,favorites_revision:revision,taken_time_rules_version:1,
 cards:{[memory.section]:year?[{memory_type:memory.section,year}]:[]},next_cursor:next});
const tick=async()=>{assert.equal(timers.length,1);timers.shift()();await new Promise(setImmediate)};
(async()=>{
 responses.push(page(null,"a"),page(2015,"b"),page(2005,null));
 await ctx.loadMemoryCards(false);assert.match(els.memoriesStatus.textContent,/正在查找更早年份/);
 await tick();assert.match(calls.at(-1),/cursor=a/);await tick();assert.match(calls.at(-1),/cursor=b/);
 assert.equal(timers.length,0);assert.equal(list.children.length,2);
 memory.section="month";responses.push(page(2022,null));await ctx.loadMemoryCards(false);assert.equal(list.children.length,1);
 memory.section="day";responses.push(page(null,"a"));await ctx.loadMemoryCards(false);
 assert.equal(timers.length,0);assert.equal(list.children.length,2);assert.equal(calls.length,5);
 responses.push(page(2021,"fresh",2));await ctx.loadMemoryCards(false);
 assert.equal(list.children.length,1);assert.equal(list.children[0].dataset.memoryKey,"day-2021");
 memory.requestVersion++;await tick();assert.equal(calls.length,6);
 responses.push(page(2021,"fresh",2),{fail:409},page(2020,"new",3),{fail:409});
 await ctx.loadMemoryCards(false);await tick();assert(!calls.at(-1).includes("cursor="));await tick();
 assert.equal(memory.status,"ERROR");assert.equal(els.memoriesRetry.hidden,false);assert.equal(timers.length,0);
 responses.push(page(2020,"x",3),page(2010,"x",3));await ctx.loadMemoryCards(false);await tick();
 assert.equal(memory.status,"ERROR");assert.equal(timers.length,0);assert.equal(list.children.length,1);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
