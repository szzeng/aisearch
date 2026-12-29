from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def test_bounded_window_and_viewer_neighbor_recovery() -> None:
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run([node, "tests/unit/photo_window_probe.js"], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert result.returncode == 0, result.stderr


def test_window_position_seek_preserves_pages_and_restores_metadata() -> None:
    node = shutil.which("node")
    assert node
    script = r'''
const fs=require('fs');
let prefix=fs.readFileSync('tests/unit/photo_window_probe.js','utf8').split('const host=new Element(), calls=[];')[0];
prefix += `
let nav;window.PhotoDateNavigation={mount:o=>{nav=o;return {update(){},sync(){},dispose(){}}}};
const host=new Element();let stale=false;
const rows=(start,n)=>Array.from({length:n},(_,i)=>({asset_id:start+i,day:'2024-01-01'}));
const grid=window.PhotoWindow.create({host,pageSize:10,groupFor:x=>({key:x.day,label:x.day}),
 renderAsset:x=>{let e=new Element();e.dataset.assetId=String(x.asset_id);e.scrollIntoView=()=>{};return e;},
 fetchPage:async p=>({assets:rows(1,2),start_cursor:'a1',end_cursor:'a2',next_cursor:null,has_more:false,revision:1}),
 validate:b=>b.revision===1,dateNavigation:{getRange:async()=>({earliest:'2024-01-01',latest:'2024-01-01',position_total:20,position_revision:'v1',position_months:[{month:'2024-01',count:20}],revision:1}),
 seekDate:()=>{},seekPosition:async(p,n)=>({assets:rows(6,10),start_cursor:'a6',end_cursor:'a15',previous_cursor:'a6',next_cursor:'a15',has_more:true,
 position_start:5,position_count:10,position_total:20,position_revision:stale?'old':'v1',seek_asset_id:p+1,revision:1})}});
(async()=>{assert(await grid.reset());await Promise.resolve();await Promise.resolve();
 assert(await nav.seekPosition(8,new AbortController().signal));assert.equal(grid.tiles()[3].dataset.navigationPosition,'8');
 let saved=grid.serialize(x=>({asset_id:Number(x.dataset.assetId),day:'2024-01-01'}));assert.equal(saved.entries[0].positionStart,5);
 stale=true;await assert.rejects(nav.seekPosition(9,new AbortController().signal));assert.equal(grid.tiles()[3].dataset.assetId,'9');
 assert(grid.restore(saved));assert.equal(grid.tiles()[3].dataset.navigationPosition,'8');grid.dispose();
})().catch(e=>{console.error(e);process.exitCode=1});`;
new Function('require','process','console','AbortController','setTimeout','clearTimeout',prefix)(require,process,console,AbortController,setTimeout,clearTimeout);
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_window_loads_range_when_opening_at_last_asset() -> None:
    node = shutil.which("node")
    assert node
    script = r'''
const fs=require('fs');
let prefix=fs.readFileSync('tests/unit/photo_window_probe.js','utf8').split('const host=new Element(), calls=[];')[0];
prefix += `
let updates=[];window.PhotoDateNavigation={mount:()=>({update:r=>updates.push(r),sync(){},dispose(){}})};
let rangeCalls=0;const host=new Element();
const grid=window.PhotoWindow.create({host,pageSize:10,groupFor:x=>({key:x.day,label:x.day}),
 renderAsset:x=>{let e=new Element();e.dataset.assetId=String(x.asset_id);return e;},
 fetchPage:async()=>({assets:[{asset_id:20,day:'2024-01-01'}],start_cursor:'a20',end_cursor:'a20',previous_cursor:'a20',next_cursor:null,has_more:false}),
 dateNavigation:{getRange:async()=>{rangeCalls++;return {earliest:'2024-01-01',latest:'2024-01-01',position_total:20,position_revision:'v',position_months:[{month:'2024-01',count:20}]}},seekDate:()=>{},seekPosition:()=>{}}});
(async()=>{assert(await grid.reset());for(let i=0;i<10;i++)await Promise.resolve();
 assert.equal(rangeCalls,1);assert.equal(updates.at(-1).position_total,20);grid.dispose();
})().catch(e=>{console.error(e);process.exitCode=1});`;
new Function('require','process','console','AbortController','setTimeout','clearTimeout',prefix)(require,process,console,AbortController,setTimeout,clearTimeout);
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_window_scroll_end_synchronizes_last_visible_asset() -> None:
    node = shutil.which("node")
    assert node
    script = r'''
const fs=require('fs');
let prefix=fs.readFileSync('tests/unit/photo_window_probe.js','utf8').split('const host=new Element(), calls=[];')[0];
prefix += `
let synced=[];window.PhotoDateNavigation={atScrollEnd:s=>s.scrollHeight-s.clientHeight-s.scrollTop<=1,
 mount:()=>({update(){},sync:(date,pos)=>synced.push(pos),dispose(){}})};
document.scrollingElement={scrollHeight:1000,clientHeight:500,scrollTop:100};
const host=new Element(),rows=Array.from({length:3},(_,i)=>({asset_id:i+1,day:'2024-01-01'}));
const grid=window.PhotoWindow.create({host,groupFor:x=>({key:x.day,label:x.day}),
 renderAsset:x=>{let e=new Element();e.dataset.assetId=String(x.asset_id);return e;},
 fetchPage:async()=>({assets:rows,start_cursor:'a1',end_cursor:'a3',next_cursor:null,has_more:false}),
 dateNavigation:{getRange:async()=>({earliest:'2024-01-01',latest:'2024-01-01',position_total:3,position_revision:'v',position_months:[{month:'2024-01',count:3}]}),seekDate:()=>{},seekPosition:()=>{}}});
async function flush(){for(let i=0;i<10;i++){await Promise.resolve();let tasks=callbacks.splice(0);tasks.forEach(fn=>fn())}}
(async()=>{assert(await grid.reset());await flush();assert.equal(synced.at(-1),0);
 document.scrollingElement.scrollTop=500;scrollY=1;listeners.scroll();await flush();assert.equal(synced.at(-1),2);
 document.scrollingElement.scrollTop=400;scrollY=0;listeners.scroll();await flush();assert.equal(synced.at(-1),0);grid.dispose();
})().catch(e=>{console.error(e);process.exitCode=1});`;
new Function('require','process','console','AbortController','setTimeout','clearTimeout',prefix)(require,process,console,AbortController,setTimeout,clearTimeout);
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_search_time_return_validates_filter_and_image_snapshots() -> None:
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run([node, "tests/unit/search_snapshot_return_probe.js"],
                            cwd=Path(__file__).resolve().parents[2], capture_output=True,
                            text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_thumbnail_time_displays_seconds_without_offset() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const window={},context={window};vm.createContext(context);
vm.runInContext(fs.readFileSync("src/photo_search/web/media-time.js","utf8"),context);
for(const input of ["2026-12-08T07:12:57.123+00:00", "2026-12-08T07:12:57.123+08:00", "2026-12-08T07:12:57Z"])
 assert.equal(window.AIPhotoTime.format(input,true),"2026-12-08 07:12:57");
const source=fs.readFileSync("src/photo_search/web/app.js","utf8");
assert.match(source,/asset\.display_time\.source === "capture" \? "" : " · 推定"/);
assert.match(source,/AIPhotoTime\.format\(asset\.display_time\.value, true\)/);
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_person_search_time_window_uses_frozen_session() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const source=fs.readFileSync("src/photo_search/web/persons-albums.js","utf8"), calls=[];
const elements={};const $=id=>elements[id]||(elements[id]={hidden:false,textContent:"",classList:{remove(){}}});
const state={albumViewSeq:2,photoSeq:3,person:{person_id:7},searching:true,searchSession:null,writing:false};
const body={search_session_id:"frozen",catalog_filter_revision:4,taken_time_rules_version:2,
 assets:[{asset_id:9,semantic_rank:2,capture_time:{label:"capture",taken_at:"2024-01-01"}}],has_more:false};
const window={PhotoWindow:{captureDateGroup(){},create(options){return {reset:async()=>{let page=await options.fetchPage({limit:50});
 assert(options.validate(page));let card=options.renderAsset(page.assets[0]);assert.equal(card.item.taken_time.taken_at,"2024-01-01");
 options.onUpdate(page);return true;},tiles:()=>[],schedule(){}}}}};
const ctx={state,window,$,Number,String,Object,Promise,Error,params:obj=>"?"+new URLSearchParams(obj),
 api:async url=>{calls.push(url);return body},personPhotoWithFavorite:item=>({dataset:{assetId:item.asset_id},item}),
 syncDirectoryPagers(){},updatePreviewNavigation(){},emptySearchNote(){return "empty"},errorText:e=>String(e)};
vm.createContext(ctx);vm.runInContext(source.slice(source.indexOf("  function loadPersonSearchWindow("),source.indexOf("  async function loadPhotos(")),ctx);
(async()=>{await ctx.loadPersonSearchWindow({search_session_id:"frozen",catalog_filter_revision:4},3,7,"time",null);
 assert.equal(calls.length,1);assert.match(calls[0],/\/search\/sessions\/frozen\/time\?/);assert.match(calls[0],/windowed=true/);
 assert.equal(elements["search-time"].textContent,"返回相关度排序");})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_search_card_shows_time_and_path_without_frame_caption() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
function element(tag,cls,text){return {tag,className:cls,textContent:text||"",children:[],dataset:{},
 appendChild(x){this.children.push(x)},setAttribute(){},addEventListener(){}}}
const window={AIPhotoTime:{format:value=>value},PhotoTimeline:{locationLabel:hit=>hit.current_location.relative_path}};
const ctx={element,window,observeThumbnail(){},openSearchPreview(){},number:x=>String(x),HIT_REASON_TEXT:{},perfDiag:{active:null}};
const source=fs.readFileSync("src/photo_search/web/search.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function buildHit(hit)"),source.indexOf("  function invalidateSearchPreview()")),ctx);
for(const [display,label] of [[{source:"capture",value:"2024-01-01"},"2024-01-01"],
 [{source:"creation",value:"2023-02-01"},"2023-02-01 · 推定"],[{source:"unknown",value:null},"时间未知"]]){
 const card=ctx.buildHit({asset_id:1,rank:1,hit_reason:"X",display_time:display,match_time_ms:1000,matched_text:["ocr_text"],
 current_location:{relative_path:"照片/样本.jpg"}});
 const caption=card.children.at(-1), text=caption.children.map(x=>x.textContent).join("|");
 assert(text.includes(label));assert(text.includes("照片/样本.jpg"));assert(!text.includes("代表帧位置"));assert(!text.includes("匹配位置"));
}
const filter=ctx.buildHit({asset_id:2,rank:1,hit_reason:"FILTER_ONLY",display_time:{source:"unknown"}});
assert.equal(filter.children.at(-1).children.find(x=>x.className==="hit-head").children.some(x=>x.className.includes("rank")),false,"filter-only cards do not invent a rank");
const ranked=ctx.buildHit({asset_id:3,rank:42,hit_reason:"TEXT",display_time:{source:"unknown"}});
assert.equal(ranked.children.at(-1).children.find(x=>x.className==="hit-head").children[0].textContent,"第 42 名","ranked search retains its original rank for hover and focus");
'''
    result = subprocess.run([node, "-",], input=script, cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_collection_viewer_preserves_async_navigation_scope() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const document={readyState:"loading",addEventListener(){}}, window={};
let source=fs.readFileSync("src/photo_search/web/app.js","utf8");
source=source.replace('  if (document.readyState === "loading")','  globalThis.make=collectionWindowNavigation;globalThis.state=state;\n  if (document.readyState === "loading")');
const context={window,document};vm.createContext(context);vm.runInContext(source,context);
(async()=>{
 const tiles=[1,2,3].map(id=>({dataset:{assetId:String(id)},isConnected:true}));let release,valid=true,nav,selected=[];
 const owner={canNeighbor:()=>true,nearby:()=>tiles,snapshot:()=>({blocked:false}),neighbor:()=>new Promise(resolve=>{release=resolve;})};
 const handle={dialog:{open:true},setPosition(){},setNavigationEnabled(){},setNote(){},setAsset(id){selected.push(id);nav.changed(id,handle);}};
 nav=context.make(owner,tiles[1],()=>valid);nav.changed("2",handle);let back=nav.previous();release(tiles[0]);await back;
 assert.deepEqual(selected,["1"]);assert.equal(nav.current(),tiles[0]);
 let late=nav.next();valid=false;release(tiles[1]);await late;assert.deepEqual(selected,["1"],"scope change rejects late navigation");
 valid=true;nav.dispose();nav.changed("1",handle);let reopened=nav.next();release(tiles[1]);await reopened;assert.deepEqual(selected,["1","2"],"history reopen can navigate again");
})().catch(error=>{console.error(error);process.exitCode=1;});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_smart_exclusions_use_bounded_window_and_bound_revision() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Node{constructor(){this.children=[];this.options=[{value:"rank"},{value:"capture_desc"}];this.classList={add(){},remove(){}};}replaceChildren(){this.children=[];}setAttribute(){} querySelectorAll(){return []}}
const document={readyState:"loading",addEventListener(){},querySelector(){return null;}},window={setTimeout(){},clearTimeout(){}};
let source=fs.readFileSync("src/photo_search/web/app.js","utf8");
source=source.replace("function request(path, options) {","function request(path, options) { return window.__request(path, options);");
source=source.replace('  if (document.readyState === "loading")','  globalThis.ui={state,els,loadPhotoSmartAssets,resetPhotoSmartView};\n  if (document.readyState === "loading")');
const context={window,document,URLSearchParams};vm.createContext(context);vm.runInContext(source,context);const ui=context.ui;
const collection={smart_id:5,instance_token:"t",revision:2,rule_revision:3,exclusions_revision:7,build_id:"b",freshness:"CURRENT",execution_kind:"TEXT",name:"X"};
Object.assign(ui.state,{currentView:"photoSmartCollection",detailRouteActive:false});
Object.assign(ui.state.photoSmart,{smartId:"5",collection,view:"excluded",order:"rank"});
for(const name of ["photoSmartAssets","photoSmartMore","photoSmartReloadResults","photoSmartDetailStatus","photoSmartDetailTitle","photoSmartRuleSummary","photoSmartOrder"])ui.els[name]=new Node();
let options,disposed=false,calls=[];window.__request=path=>{calls.push(path);return Promise.resolve({body:{assets:[{asset_id:9}],next_cursor:null,has_more:false,start_cursor:"a",end_cursor:"a",exclusions_revision:7}});};
window.PhotoWindow={create(value){options=value;return {reset:async()=>{let body=await value.fetchPage({limit:50});assert(value.validate(body));value.onUpdate(body);return true;},dispose(){disposed=true;},snapshot(){return {blocked:false};},schedule(){}};}};
(async()=>{assert.equal(await ui.loadPhotoSmartAssets(false),true);assert(calls[0].includes("/exclusions?"));
 assert.equal(options.validate({exclusions_revision:8}),false,"revision mismatch cannot mix snapshots");
 ui.resetPhotoSmartView("results","rank");assert(disposed,"changing tabs disposes the old window");
 disposed=false;window.__request=path=>{calls.push(path);return Promise.resolve({body:{collection,assets:[{asset_id:9,smart_rank:1}],next_cursor:null,has_more:false,start_cursor:"a",end_cursor:"a",freshness:"CURRENT",coverage:"BOUNDED"}});};
 assert.equal(await ui.loadPhotoSmartAssets(false),true);assert(calls.at(-1).includes("/assets?"));
 assert.equal(options.validate({collection:{...collection,build_id:"other"},freshness:"CURRENT"}),false,"another ranked build cannot enter the window");
 ui.resetPhotoSmartView("results","effective_desc");assert(disposed);
 const dynamic={...collection,execution_kind:"FILTER",build_id:null};ui.state.photoSmart.collection=dynamic;
 window.__request=path=>{calls.push(path);return Promise.resolve({body:{collection:dynamic,assets:[{asset_id:9}],next_cursor:null,has_more:false,start_cursor:"a",end_cursor:"a",freshness:"CURRENT",coverage:"DYNAMIC"}});};
 assert.equal(await ui.loadPhotoSmartAssets(false),true);assert(calls.at(-1).includes("order=effective_desc"),"dynamic filter keeps effective ordering");
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_shared_viewer_return_recheck_stops_on_user_or_scope_change() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const listeners=new Map(),timers=new Map();let next=0,scrolls=0,generation=1;
const window={innerHeight:800,addEventListener:(n,f)=>listeners.set(n,f),removeEventListener:n=>listeners.delete(n),
setTimeout:(f,ms)=>{timers.set(++next,{f,ms});return next;},clearTimeout:id=>timers.delete(id)};
const ctx={window};vm.createContext(ctx);vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),ctx);
const card={getBoundingClientRect:()=>({top:1000,bottom:1100}),scrollIntoView:()=>scrolls++};
const owner={viewerFocusTarget:()=>card,snapshot:()=>({generation})};
async function tick(){await new Promise(resolve=>setImmediate(resolve));let item=[...timers.entries()].find(([,v])=>v.ms===120);assert(item);timers.delete(item[0]);item[1].f();}
(async()=>{window.PhotoTimeline.recheckReturn(owner,1,Promise.resolve(card),()=>true);await tick();assert.equal(scrolls,1);
 window.PhotoTimeline.recheckReturn(owner,1,Promise.resolve(card),()=>true);await new Promise(resolve=>setImmediate(resolve));generation++;await tick();assert.equal(scrolls,1);
 window.PhotoTimeline.recheckReturn(owner,1,Promise.resolve(card),()=>true);await new Promise(resolve=>setImmediate(resolve));listeners.get("wheel")();assert.equal(timers.size,0);assert.equal(scrolls,1);
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_map_return_repositions_virtualized_last_photo() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let valid=true;
const section={scrollTop:900,getBoundingClientRect:()=>({top:100,bottom:500})};
const box={parentNode:section,getBoundingClientRect:()=>({top:100-section.scrollTop})};
const tiles=new Map(),rows=Array.from({length:60},(_,i)=>({asset_id:i+1}));
const window={innerHeight:800,getComputedStyle:()=>({overflowY:"auto"}),scrollBy(){throw Error("must scroll the panel");}};
const ctx={window,mapWindow:null,$:()=>box,gridAssets:rows,gridNodes:tiles,gridColumns:4,gridStride:100,validGridScope:()=>valid,
 renderGrid(){let row=Math.floor(section.scrollTop/100),index=row*4;let node={getBoundingClientRect:()=>({top:100,bottom:200}),querySelector:()=>node};tiles.clear();tiles.set(index,node);}};
vm.createContext(ctx);let source=fs.readFileSync("src/photo_search/web/map.js","utf8");
vm.runInContext(source.slice(source.indexOf("  function mapGridReturnTarget("),source.indexOf("  function openAsset(")),ctx);
assert(ctx.mapGridReturnTarget(21,{},true));assert.equal(section.scrollTop,500,"recovered photo is positioned in its scroll panel");
valid=false;assert.equal(ctx.mapGridReturnTarget(25,{},true),null);assert.equal(section.scrollTop,500,"stale scope does not move the panel");
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_person_cover_window_viewer_navigation_and_rebind() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const document={readyState:"loading",addEventListener(){}},window={addEventListener(){}};
let source=fs.readFileSync("src/photo_search/web/persons-albums.js","utf8");
source=source.replace('  if (document.readyState === "loading")','  globalThis.ui={state,personWindowNavigation}; preview=async id=>{globalThis.selected.push(id)};\n  if (document.readyState === "loading")');
const context={window,document,selected:[]};vm.createContext(context);vm.runInContext(source,context);
(async()=>{let release;const tiles=[1,2,3].map(id=>({dataset:{assetId:String(id)}}));
 const makeOwner=()=>({canNeighbor:()=>true,nearby:()=>tiles,neighbor:()=>new Promise(resolve=>{release=resolve;}),snapshot:()=>({blocked:false}),schedule(){},setThumbnailEdges(a,b){this.cleared=a===null&&b===null;},viewerFocusTarget:id=>tiles.find(t=>t.dataset.assetId===String(id))});
 let owner=makeOwner(),ui=context.ui;Object.assign(ui.state,{person:{person_id:7},albumViewSeq:4,coverMode:true,searching:false,photoWindow:owner});
 const nav=ui.personWindowNavigation(owner,tiles[1],2);let enabled;const handle={dialog:{open:true},setPosition(){},setNavigationEnabled(a,b){enabled=[a,b]},setNote(){}};nav.bind(handle);
 let next=nav.next();release(tiles[2]);await next;assert.deepEqual(context.selected,[3]);assert.equal(nav.current().asset_id,"3");assert.deepEqual(enabled,[true,true]);
 let late=nav.previous();ui.state.albumViewSeq++;release(tiles[1]);await late;assert.deepEqual(context.selected,[3],"old album cannot navigate after a scope change");
 ui.state.albumViewSeq--;const nextOwner=makeOwner();ui.state.photoWindow=nextOwner;nav.rebind(nextOwner,tiles[2]);assert(nav.valid());assert(owner.cleared,"rebind releases the old window's thumbnail pins");
 nav.dispose();assert(nav.reopen(handle,3));assert(nav.valid(),"history reopen binds the current window");
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_person_cover_window_preserves_face_cards_and_scope() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Element{constructor(){this.children=[];this.dataset={};this.classList={add(){},remove(){}};}append(...nodes){this.children.push(...nodes)}setAttribute(){}addEventListener(){} }
const elements={},document={readyState:"loading",addEventListener(){},getElementById:id=>elements[id] ||= new Element(),createElement:()=>new Element()};
let options,disposed=false,paths=[];const person={person_id:7,revision:2};
const window={addEventListener(){},PhotoTimeline:{locationLabel:()=>"库 · a.jpg"},PhotoWindow:{create(value){options=value;return {tiles:()=>[],schedule(){},dispose(){disposed=true},snapshot:()=>({blocked:false}),reset:async()=>{let data=await value.fetchPage({limit:50});assert(value.validate(data));let card=value.renderAsset(data.assets[0]);assert(card.children.some(n=>String(n.className).includes("pa-photo-person")),"cover cards retain face badges");value.onChanged();value.onUpdate(data);return true;}};}},
 __api:path=>{paths.push(path);return Promise.resolve({person,catalog_filter_revision:4,assets:[{asset_id:9,person_faces:[{thumbnail_url:"/api/v1/faces/"+"a".repeat(64)+"/thumbnail"}],current_location:{},location_count:1}],has_more:false});}};
let source=fs.readFileSync("src/photo_search/web/persons-albums.js","utf8");source=source.replace("async function api(path, body, method, signal) {","async function api(path, body, method, signal) { return window.__api(path);");
source=source.replace('  if (document.readyState === "loading")','  globalThis.ui={state,loadPhotos}; albumHeading=()=>{};syncDirectoryPagers=()=>{};updatePreviewNavigation=()=>{};\n  if (document.readyState === "loading")');
const ctx={window,document,URLSearchParams,Set,Map,WeakSet};vm.createContext(ctx);vm.runInContext(source,ctx);
(async()=>{Object.assign(ctx.ui.state,{person,coverMode:true,searching:false,albumViewSeq:2});assert(await ctx.ui.loadPhotos(false));
 assert(paths[0].includes("limit=50")&&paths[0].includes("include_locations=true"));
 assert.equal(options.validate({person,catalog_filter_revision:5}),false,"changed catalog revision is rejected");
 ctx.ui.state.coverMode=false;ctx.ui.state.person=null;await ctx.ui.loadPhotos(false);assert(disposed,"leaving cover mode disposes its window");
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_search_viewer_return_respects_last_photo_and_search_generation() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const source=fs.readFileSync("src/photo_search/web/search.js","utf8");
const start=source.indexOf("      onClose: function () {",source.indexOf("  function createSearchPreview("));
const end=source.indexOf("\n    });",start);const method=source.slice(start,end).replace("      onClose: function () {","function close() {");
let scrolled=0,check,version=3;const target={scrollIntoView(){scrolled++}};
const preview={seq:4,assetId:22,handle:{},listVersion:3,listSeq:3};
const ctx={preview,assetId:11,findSearchPreviewTrigger:()=>target,updateSearchPreviewNavigation(){},window:{PhotoTimeline:{recheckReturn(owner,id,result,valid){check={owner,id,result,valid}}}}};
vm.createContext(ctx);vm.runInContext(method,ctx);ctx.close();
assert.equal(scrolled,1);assert.equal(check.id,22);assert(check.valid());preview.listVersion++;assert.equal(check.valid(),false);
preview.assetId=11;preview.handle={};preview.listSeq=preview.listVersion;ctx.close();assert.equal(scrolled,1,"unchanged photo does not move the view");
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_map_scroll_requests_one_page_only_near_end() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let loads=0,open=false,bottom=2000;
const more={hidden:false,disabled:false},section={getBoundingClientRect:()=>({bottom:500})},box={parentNode:section,getBoundingClientRect:()=>({bottom})};
const window={innerHeight:500,getComputedStyle:()=>({overflowY:"auto"})};
const ctx={window,mapWindow:null,document:{querySelector:()=>open},$:id=>id==="grid"?box:more,scheduleGrid(){},loadMore(){loads++;more.disabled=true;}};
vm.createContext(ctx);let source=fs.readFileSync("src/photo_search/web/map.js","utf8");
vm.runInContext(source.slice(source.indexOf("  function onGridScroll()"),source.indexOf("  function teardownMap()")),ctx);
ctx.onGridScroll();assert.equal(loads,0);bottom=900;ctx.onGridScroll();ctx.onGridScroll();assert.equal(loads,1);
more.disabled=false;open=true;ctx.onGridScroll();assert.equal(loads,1,"viewer prevents background loading");
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_person_search_uses_rank_window_and_rejects_old_scope() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Element{constructor(){this.children=[];this.dataset={};this.classList={add(){},remove(){}};}append(...nodes){this.children.push(...nodes)}setAttribute(){}addEventListener(){} }
const elements={},document={readyState:"loading",addEventListener(){},getElementById:id=>elements[id] ||= new Element(),createElement:()=>new Element()};
let options,paths=[];const person={person_id:7,revision:2},session="search-one";
const window={addEventListener(){},PhotoWindow:{create(value){options=value;return {tiles:()=>[],schedule(){},dispose(){},snapshot:()=>({blocked:false}),reset:async()=>{let data=await value.fetchPage({limit:50});assert(value.validate(data));value.renderAsset(data.assets[0]);value.onChanged();value.onUpdate(data);return true;}};}},
 __api:path=>{paths.push(path);return Promise.resolve({search_session_id:session,catalog_filter_revision:4,assets:[{asset_id:9}],has_more:false});}};
let source=fs.readFileSync("src/photo_search/web/persons-albums.js","utf8");source=source.replace("async function api(path, body, method, signal) {","async function api(path, body, method, signal) { return window.__api(path);");
source=source.replace('  if (document.readyState === "loading")','  globalThis.ui={state,loadPersonSearchWindow}; syncDirectoryPagers=()=>{};updatePreviewNavigation=()=>{};\n  if (document.readyState === "loading")');
const ctx={window,document,URLSearchParams,Set,Map,WeakSet};vm.createContext(ctx);vm.runInContext(source,ctx);
(async()=>{Object.assign(ctx.ui.state,{person,searching:true,albumViewSeq:2,photoSeq:1});
 assert(await ctx.ui.loadPersonSearchWindow({search_session_id:session,catalog_filter_revision:4},1,7));
 assert(paths[0].includes("/rank-window?"));assert.equal(options.validate({search_session_id:session,catalog_filter_revision:5}),false);
 ctx.ui.state.searchSession="another";assert.equal(options.isActive(),false);
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_search_time_window_preserves_scope_and_releases_on_exit() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Element{constructor(){this.children=[];this.dataset={};this.hidden=false;this.classList={add(){},remove(){},toggle(){}};}appendChild(n){this.children.push(n);return n;}setAttribute(){}addEventListener(){}querySelectorAll(){return []}}
const document={readyState:"loading",addEventListener(){},createElement:()=>new Element()},window={addEventListener(){}};
let options,disposed=false,seenPath="";
window.PhotoWindow={create(value){options=value;return {tiles:()=>[],dispose(){disposed=true},snapshot:()=>({blocked:false}),reset:async()=>{const body=await value.fetchPage({limit:50});assert(value.validate(body));value.onChanged();value.onUpdate(body);return true;}};}};
let source=fs.readFileSync("src/photo_search/web/search.js","utf8");
source=source.replace("function request(path, options) {","function request(path, options) { seenPath=path; return Promise.resolve({body:{search_session_id:'s1',catalog_filter_revision:3,taken_time_rules_version:7,assets:[],has_more:false,total_candidates:0}});");
source=source.replace('  if (document.readyState === "loading")','  globalThis.ui={state,els,mountCandidateTimeWindow,disposeCandidateTimeWindow}; renderSearchStatus=()=>{};updateSearchPreviewNavigation=()=>{};\n  if (document.readyState === "loading")');
const ctx={window,document,URLSearchParams,seenPath:""};vm.createContext(ctx);vm.runInContext(source,ctx);
const {state,els}=ctx.ui;els.resultGrid=new Element();els.loadMore=new Element();els.gridSentinel=new Element();
state.search.sessionId="s1";state.search.requestGeneration=2;state.search.lastBody={catalog_filter_revision:3};state.search.timeBrowse.active=true;
(async()=>{assert(await ctx.ui.mountCandidateTimeWindow());assert(ctx.seenPath.includes("/s1/time?"));
 assert.equal(options.validate({catalog_filter_revision:3,taken_time_rules_version:8}),false,"rule changes cannot mix pages");
 state.search.sessionId="other";assert.equal(options.isActive(),false);ctx.ui.disposeCandidateTimeWindow();assert(disposed);
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_search_time_toggle_restores_previous_ranked_results() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let disposed=false,enabled=false,invalidated=false;
const previous={hits:[{asset_id:1}],cursor:"rank-next",count:1,total:3,windowOffset:0,recycledCount:0,spacerHeight:0};
const state={search:{timeBrowse:{active:true,window:{dispose(){disposed=true}},previous},pager:{setEnabled(x){enabled=x},reset(){},update(){}},hits:[],cursor:null}};
const grid={children:[],classList:{add(){},remove(){}},appendChild(x){this.children.push(x)}};
const els={resultGrid:grid,loadMore:{},gridSentinel:{},candidateTimeToggle:{}};
const window={PhotoScrollPager:{setSpacerHeight(){} }};
const ctx={photoSelection:null,renderResultOperations(){},state,els,window,invalidateSearchPreview(){invalidated=true},updateSearchPreviewNavigation(){},renderSearchStatus(){},candidateTimeLabel(){return "date"},clear(node){node.children=[]},buildHit(hit){return hit}};
const source=fs.readFileSync("src/photo_search/web/search.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function disposeCandidateTimeWindow()"),source.indexOf("  function mountCandidateTimeWindow(")),ctx);
ctx.toggleCandidateTimeBrowse();assert(disposed&&enabled&&invalidated);assert.equal(state.search.timeBrowse.active,false);assert.equal(state.search.cursor,"rank-next");assert.equal(grid.children[0].asset_id,1);
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_search_rank_window_uses_bound_session_and_rejects_revision_changes() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Element{constructor(){this.children=[];this.dataset={};this.hidden=false;this.classList={add(){},remove(){},toggle(){}};}appendChild(n){this.children.push(n);return n;}setAttribute(){}addEventListener(){}querySelectorAll(){return []}}
const document={readyState:"loading",addEventListener(){},createElement:()=>new Element()},window={addEventListener(){}};
let options,disposed=false;
window.PhotoWindow={create(value){options=value;return {tiles:()=>[],dispose(){disposed=true},snapshot:()=>({blocked:false}),reset:async()=>{const body=await value.fetchPage({limit:50});assert(value.validate(body));value.onChanged();value.onUpdate(body);return true;}};}};
let source=fs.readFileSync("src/photo_search/web/search.js","utf8");
source=source.replace("function request(path, options) {","function request(path, options) { seenPath=path; return Promise.resolve({body:{search_session_id:'s1',catalog_filter_revision:3,assets:[],has_more:false,total_candidates:0}});");
source=source.replace('  if (document.readyState === "loading")','  globalThis.ui={state,els,mountRankWindow,disposeSearchRankWindow}; renderSearchStatus=()=>{};updateSearchPreviewNavigation=()=>{};saveSearchSnapshot=()=>{};\n  if (document.readyState === "loading")');
const ctx={window,document,URLSearchParams,seenPath:""};vm.createContext(ctx);vm.runInContext(source,ctx);
const {state,els}=ctx.ui;els.resultGrid=new Element();els.loadMore=new Element();els.gridSentinel=new Element();
state.search.sessionId="s1";state.search.requestGeneration=2;state.search.lastBody={catalog_filter_revision:3};
(async()=>{assert(await ctx.ui.mountRankWindow());assert(ctx.seenPath.includes("/s1/rank-window?"));
 assert.equal(options.validate({search_session_id:"s1",catalog_filter_revision:4}),false);state.search.sessionId="other";assert.equal(options.isActive(),false);
 ctx.ui.disposeSearchRankWindow();assert(disposed);
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_search_rank_window_is_suspended_and_restored_across_time_toggle() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let suspended=0,resumed=0,disposed=0;
class Node {constructor(){this.children=[];this.classList={add(){},remove(){}};}get firstChild(){return this.children[0]||null;}
 appendChild(child){if(child.isFragment){for(const c of [...child.children])this.appendChild(c);child.children=[];return child;}if(child.parentNode){child.parentNode.children=child.parentNode.children.filter(x=>x!==child)}child.parentNode=this;this.children.push(child);return child;}
 replaceChild(n,o){let i=this.children.indexOf(o);this.children[i]=n;n.parentNode=this;o.parentNode=null;}}
const grid=new Node(),page=new Node(),tile=new Node();tile.searchHit={asset_id:1};page.appendChild(tile);grid.appendChild(page);
const owner={serialize(){return {entries:[]}},suspend(){suspended++},resume(){resumed++},dispose(){disposed++},schedule(){},tiles(){return page.children}};
const state={search:{rankWindow:owner,timeBrowse:{active:false},pager:{setEnabled(){},reset(){},update(){}},sessionId:"s",confirmedSearch:{query:{}},hits:[tile.searchHit],cursor:"next",count:1,total:3,windowOffset:0,recycledCount:0}};
const els={resultGrid:grid,loadMore:{},gridSentinel:{},candidateTimeToggle:{},queryStatus:{}};
const document={createDocumentFragment(){let node=new Node();node.isFragment=true;return node}};
const window={PhotoScrollPager:{getSpacerHeight(){return 0},setSpacerHeight(){}}};
const ctx={photoSelection:null,renderResultOperations(){},state,els,window,document,invalidateSearchPreview(){},updateSearchPreviewNavigation(){},renderSearchStatus(){},candidateTimeLabel(){return "date"},
 clear(node){for(const c of node.children)c.parentNode=null;node.children=[]},buildHit(hit){let n=new Node();n.searchHit=hit;return n},loadCandidateTimeBrowse(){}};
const source=fs.readFileSync("src/photo_search/web/search.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function disposeCandidateTimeWindow()"),source.indexOf("  function mountRankWindow(")),ctx);
ctx.toggleCandidateTimeBrowse();assert.equal(suspended,1);assert.equal(state.search.rankWindow,null);assert.equal(grid.children.length,0);
ctx.toggleCandidateTimeBrowse();assert.equal(resumed,1);assert.equal(disposed,0);assert.equal(state.search.rankWindow,owner);assert.equal(grid.children[0],page);assert.notEqual(page.children[0],tile,"restored thumbnail nodes are recreated after URL cleanup");
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_search_snapshot_excludes_live_window_objects() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let stored;
const circular={};circular.self=circular;
const previous={hits:[{asset_id:1}],cursor:"next",count:1,total:10,rankWindow:circular,rankNodes:circular};
const state={search:{lastBody:{},mode:"text",hits:[],timeBrowse:{previous},preview:{}}};
const window={history:{state:{}},scrollY:0,sessionStorage:{length:0,setItem(_key,value){stored=JSON.parse(value)}}};
const ctx={window,state,els:{},SEARCH_SNAPSHOT_KEY:"search",searchFormSnapshot:()=>({})};
const source=fs.readFileSync("src/photo_search/web/search.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function snapshotStorageKey("),source.indexOf("  function restoreSearchSnapshot(")),ctx);
assert.equal(ctx.saveSearchSnapshot(),true);assert.equal(stored.timeBrowsePrevious.cursor,"next");
assert.equal("rankWindow" in stored.timeBrowsePrevious,false);assert.equal("rankNodes" in stored.timeBrowsePrevious,false);
state.search.mode="image";state.search.imageFile=circular;
assert.equal(ctx.saveSearchSnapshot(),true);assert.equal(stored.mode,"image");
assert.equal("imageFile" in stored,false,"uploaded bytes are not stored in the snapshot");
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_uploaded_image_rank_window_mount_and_retry() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const source=fs.readFileSync("src/photo_search/web/search.js","utf8");
const state={search:{mode:"image",imageFile:{name:"query.jpg"},timeBrowse:{active:false},lastRequestBody:{original_query:""}}},body={query:null,search_session_id:"s",filter_start_cursor:"initial"},hits=[{}],window={PhotoWindow:{}};
let mounted=null;
const ctx={state,body,hits,window,continuation:false,windowRestore:false,filterOnly:false,mountRankWindow:x=>mounted=x};vm.createContext(ctx);
const guard=source.slice(source.indexOf("    var filterRequest = state.search.lastRequestBody;\n    var filterWindowReady"),source.indexOf("  function confirmedSearchCanSave"));
const execute=guard.slice(0,guard.lastIndexOf("  }"));
vm.runInContext(execute,ctx);assert.equal(mounted,false);
state.search.mode="asset_image";mounted=null;vm.runInContext(execute,ctx);assert.equal(mounted,false);
state.search.mode="text";ctx.filterOnly=true;mounted=null;vm.runInContext(execute,ctx);assert.equal(mounted,true);
state.search.mode="image";
let sent=false;ctx.browseWindow=()=>({snapshot:()=>({blocked:true})});ctx.sendSearch=continuation=>{assert.equal(continuation,false);sent=true};
vm.runInContext(source.slice(source.indexOf("  function continueSearch()"),source.indexOf("  function disposeSearchRankWindow()")),ctx);
ctx.continueSearch();assert(sent);assert.equal(state.search.pendingImageFile,state.search.imageFile);
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_filter_rank_window_reuses_confirmed_plan_and_posts_boundaries() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Element{constructor(){this.children=[];this.dataset={};this.hidden=false;this.classList={add(){},remove(){},toggle(){}};}appendChild(n){this.children.push(n);return n;}setAttribute(){}addEventListener(){}querySelectorAll(){return []}}
const document={readyState:"loading",addEventListener(){},createElement:()=>new Element()},window={addEventListener(){}};
let options,seenPath,seenOptions;
window.PhotoWindow={create(value){options=value;return {tiles:()=>[],dispose(){},snapshot:()=>({blocked:false}),reset:async()=>{const initial=await value.fetchPage({limit:2});assert(value.validate(initial)); const body=await value.fetchPage({limit:2,before_anchor:"last"});assert(value.validate(body));value.onChanged();value.onUpdate(body);return true;}};}};
let source=fs.readFileSync("src/photo_search/web/search.js","utf8");
source=source.replace("function request(path, options) {","function request(path, options) { seenPath=path; seenPaths.push(path); seenOptions=options; return Promise.resolve({body:{search_session_id:'filter-only',catalog_filter_revision:3,assets:[],has_more:false,total_candidates:0}});");
source=source.replace('  if (document.readyState === "loading")','  globalThis.ui={state,els,mountRankWindow}; renderSearchStatus=()=>{};updateSearchPreviewNavigation=()=>{};saveSearchSnapshot=()=>{};\n  if (document.readyState === "loading")');
const ctx={window,document,URLSearchParams,seenPath:"",seenPaths:[],seenOptions:null};vm.createContext(ctx);vm.runInContext(source,ctx);
const {state,els}=ctx.ui;els.resultGrid=new Element();els.loadMore=new Element();els.gridSentinel=new Element();
state.search.sessionId="filter-only";state.search.requestGeneration=2;state.search.lastBody={catalog_filter_revision:3,filter_start_cursor:"initial",intent_plan:{content_query:""}};
state.search.lastRequestBody={original_query:"2020",page_size:20};
(async()=>{assert(await ctx.ui.mountRankWindow(true));assert(ctx.seenPath.includes("/search/filter-window?"));
 assert(ctx.seenPaths[0].includes("anchor=initial"));assert(ctx.seenPath.includes("before_anchor=last"));assert.equal(ctx.seenOptions.method,"POST");
 assert.equal(ctx.seenOptions.body.intent_plan.content_query,"");assert.equal(ctx.seenOptions.body.page_size,20);
 assert.equal(options.validate({search_session_id:"filter-only",catalog_filter_revision:4}),false);
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_map_window_binds_scope_and_anchors_first_page() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let options,seen,invalid=false;
const box={classList:{add(){},remove(){}},parentNode:{}},more={hidden:false,disabled:false},notice={};
let owner;
const window={PhotoWindow:{create(value){options=value;owner={tiles:()=>[{mapAsset:{asset_id:7}}],reset:async()=>{const body=await value.fetchPage({limit:48});assert(value.validate(body));value.onChanged();value.onUpdate(body);return true;},viewerFocusTarget:()=>null};return owner;}}};
const scope={bbox:{west:1},selection:null,version:4,baiduRevision:null,total:1};
let hoverCleared=false;const hover={};
const ctx={PAGE:48,window,document:{querySelector:()=>null},mapWindow:null,mapPreviewId:null,mouseHoverOwner:hover,focusHoverOwner:null,highlightedOwner:null,clearPhotoHover(){hoverCleared=true},updateSelectedTile(){},gridAssets:[],
 $:id=>id==="grid"?box:id==="more"?more:notice,validGridScope:()=>!invalid,isTimeOrder:()=>true,
 fetchCellMembers:(b,selection,version,baidu,values)=>{seen={b,selection,version,values};return Promise.resolve({member_version:4,total:1,catalog_filter_revision:2,time_rules_version:3});},makeGridTile:()=>({})};
const source=fs.readFileSync("src/photo_search/web/map.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function mountMapWindow("),source.indexOf("  function requestCellPage(")),ctx);
(async()=>{ctx.mountMapWindow(scope,{start_cursor:"first",catalog_filter_revision:2,time_rules_version:3});
 await new Promise(resolve=>setImmediate(resolve));assert.equal(seen.values.anchor,"first");assert.equal(seen.values.limit,48);assert.equal(options.pageSize,48);
 assert.equal(ctx.gridAssets[0].asset_id,7);assert.equal(more.hidden,true);
 options.onRelease({contains:node=>node===hover});assert(hoverCleared,"evicting hovered page clears map marker");
 assert.equal(options.validate({member_version:4,total:1,catalog_filter_revision:3,time_rules_version:3}),false);
 invalid=true;assert.equal(options.isActive(),false);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_map_viewer_recovers_neighbor_and_returns_to_last_photo() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let options,handle,restored=null;
function tile(id){return {dataset:{assetId:String(id)},mapAsset:{asset_id:id},scrollIntoView(){restored=id},querySelector(){return this}}}
const one=tile(1),two=tile(2),nodes=[one,two];let focused=one;
const owner={viewerFocusTarget:id=>nodes.find(node=>node.dataset.assetId===String(id)),positionOf:t=>Number(t.dataset.assetId),
 canNeighbor:(t,step)=>step===1&&t===one||step===-1&&t===two,nearby:()=>nodes,neighbor:async(t,step)=>step===1?two:one};
const window={getComputedStyle:()=>({overflowY:"visible"}),innerHeight:600,AIPhotoInfo:{open(id,opts){options=opts;handle={dialog:{open:true},setNavigationEnabled(p,n){this.prev=p;this.next=n},setPosition(s){this.position=s},setAsset(id){opts.onAssetChange(id,this)}};opts.onAssetChange(id,handle);return handle;}}};
const ctx={window,document:{activeElement:focused},location:{},mapWindow:owner,mapPreviewId:null,clusterSelectionController:null,selectionGeneration:0,
 gridScope:{total:2},gridAssets:[one.mapAsset,two.mapAsset],cursor:null,clusterPaging:null,selectedAsset:null,selectPhoto(){},validGridScope:()=>true,clearPhotoHover(){},clearPendingClusterNotice(){},
 mapGridReturnTarget:(id,scope,reposition)=>{if(reposition)restored=Number(id);return focused},$:()=>({parentNode:{getBoundingClientRect(){return {top:0,bottom:600}}}})};
const source=fs.readFileSync("src/photo_search/web/map.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function openAsset("),source.indexOf("  function openCell(")),ctx);
(async()=>{ctx.openAsset(1);assert.equal(handle.position,"第 1 / 2 张");assert(handle.next);await options.navigation.next();
 assert.equal(handle.position,"第 2 / 2 张");assert(handle.prev);handle.dialog.open=false;options.onClose();assert.equal(restored,2);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_map_cluster_window_bidirectional_keeps_snapshot_order() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const state={version:4,total:130,items:Array.from({length:130},(_,i)=>({asset_id:1000-i}))};
const ctx={PAGE:48,MAP_CYCLE_MS:20000,captureRevision:2,captureRules:3,requestClusterPage:async(s,start,limit)=>({start,rows:s.items.slice(start,start+limit)})};
const source=fs.readFileSync("src/photo_search/web/map.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function requestClusterWindow("),source.indexOf("  function applyClusterPage(")),ctx);
(async()=>{const a=await ctx.requestClusterWindow(state,{limit:48,anchor:"c0"});assert.equal(a.assets.length,48);assert.equal(a.next_cursor,"c47");
 const b=await ctx.requestClusterWindow(state,{limit:48,cursor:a.end_cursor});assert.equal(b.assets[0].asset_id,952);
 const c=await ctx.requestClusterWindow(state,{limit:48,before_cursor:b.start_cursor});assert.equal(c.start_cursor,"c0");assert.equal(c.end_cursor,"c47");
 const d=await ctx.requestClusterWindow(state,{limit:7,before_anchor:b.end_cursor});assert.equal(d.end_cursor,b.end_cursor);assert.equal(d.assets.length,7);
 await assert.rejects(()=>ctx.requestClusterWindow(state,{limit:1,anchor:"c130"}));
 ctx.requestClusterPage=async()=>({start:0,rows:state.items.slice(0,7)});
 await assert.rejects(()=>ctx.requestClusterWindow(state,{limit:7,anchor:"c50"}),/聚合范围/);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_map_keyboard_focus_crosses_a_recycled_window_boundary() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let prevented=false,focused=false,scrolled=false;
const button={disabled:false},nextButton={focus(){focused=true}},tile={querySelector:selector=>selector===".map-photo-open"?button:null};
const next={scrollIntoView(){scrolled=true},querySelector:selector=>selector===".map-photo-open"?nextButton:null};
const owner={nearby:()=>[tile],canNeighbor:()=>true,neighbor:async()=>next};
const event={key:"Tab",shiftKey:false,target:button,preventDefault(){prevented=true}};
const ctx={mapWindow:owner,document:{activeElement:button},hoverOwner:()=>tile};const source=fs.readFileSync("src/photo_search/web/map.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function moveGridFocus("),source.indexOf("  function scheduleGrid(")),ctx);
(async()=>{ctx.moveGridFocus(event);await Promise.resolve();assert(prevented&&focused&&scrolled)})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_search_snapshot_recreates_rank_window_after_session_validation() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let mounted,scroll,scheduled=0,opened;
const state={search:{timeBrowse:{},count:0,cursor:null,rankWindow:null}};
const window={PhotoWindow:{},history:{state:{}},requestAnimationFrame:fn=>fn(),scrollTo:(x,y)=>scroll=y};
const ctx={state,window,activeSearchHistoryEntryId:"active",renderPage(body){state.search.count=22;state.search.cursor="legacy";},
 mountRankWindow(filterOnly,saved){mounted={filterOnly,saved};state.search.count=0;state.search.cursor=null;state.search.rankWindow={schedule(){scheduled++}};return true},
 openSearchPreview(id){opened=id},findSearchPreviewTrigger:()=>null,saveSearchSnapshot(){},browseWindow:()=>state.search.rankWindow};
const source=fs.readFileSync("src/photo_search/web/search.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function restoreValidatedSearchSnapshot("),source.indexOf("  function prepareSearchSimilarReturn(")),ctx);
const saved={lastBody:{},hits:[],search_session_id:"session",rankWindowState:{version:1},scrollY:800,previewAssetId:7};
ctx.restoreValidatedSearchSnapshot(saved);assert.equal(mounted.filterOnly,false);assert.equal(mounted.saved.version,1);
assert.equal(state.search.count,22);assert.equal(state.search.cursor,"legacy");assert.equal(scroll,800);assert.equal(scheduled,1);assert.equal(opened,7);
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_saved_rank_window_revalidates_each_live_page() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let changed=false,calls=[];
const page={count:2,start:"s",end:"e",assets:[{asset_id:1},{asset_id:2}]};
const saved={search_session_id:"session",rankWindowState:{entries:[page,{count:9,assets:null}]}};
const ctx={URLSearchParams,request:async (path,opts)=>{calls.push({path,opts});return {body:{search_session_id:saved.search_session_id,start_cursor:"s",end_cursor:"e",taken_time_rules_version:5,assets:[{asset_id:1,current_location:{name:"fresh"}},{asset_id:changed?9:2}]}}}};
const source=fs.readFileSync("src/photo_search/web/search.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function validateSavedRankWindow("),source.indexOf("  function restoreSearchSnapshot(")),ctx);
(async()=>{await ctx.validateSavedRankWindow(saved);assert.equal(calls.length,1);assert.equal(page.assets[0].current_location.name,"fresh");
 changed=true;await assert.rejects(()=>ctx.validateSavedRankWindow(saved));
 changed=false;saved.search_session_id="filter-only";saved.lastRequestBody={original_query:"",page_size:10};saved.lastBody={};
 await ctx.validateSavedRankWindow(saved);assert(calls.at(-1).path.includes("/search/filter-window?"));assert.equal(calls.at(-1).opts.method,"POST");
 saved.search_session_id="session";saved.timeBrowseActive=true;saved.timeBrowseRulesVersion=5;
 saved.timeWindowState={entries:[page]};saved.timeBrowsePrevious={rankWindowState:{entries:[{...page}]}};calls=[];
 await ctx.validateSavedRankWindow(saved);assert.equal(calls.length,2);assert(calls.some(call=>call.path.includes("/time?")));assert(calls.some(call=>call.path.includes("/rank-window?")));
 saved.search_session_id="filter-only";saved.lastRequestBody={original_query:""};calls=[];
 await ctx.validateSavedRankWindow(saved);assert.equal(calls.length,2);
 assert(calls.some(call=>call.path.includes("order=effective_desc") && call.opts.method==="POST"));
 assert(calls.some(call=>!call.path.includes("order=effective_desc") && call.opts.method==="POST"));
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_time_snapshot_restores_previous_rank_window_on_toggle() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let mounted=false,enabled;
const previous={hits:[{asset_id:1}],cursor:"rank-next",count:2,total:3,windowOffset:0,recycledCount:0,spacerHeight:0,rankWindowState:{version:1}};
const state={search:{timeBrowse:{active:true,window:{dispose(){}},previous},pager:{setEnabled(x){enabled=x},reset(){},update(){}},hits:[],cursor:null}};
const grid={children:[],classList:{add(){},remove(){}},appendChild(x){this.children.push(x)}};
const els={resultGrid:grid,loadMore:{},gridSentinel:{},candidateTimeToggle:{}},window={PhotoWindow:{},PhotoScrollPager:{setSpacerHeight(){}}};
const ctx={photoSelection:null,renderResultOperations(){},state,els,window,validateSavedRankWindow:()=>Promise.resolve(),setStatus(){},invalidateSearchPreview(){},updateSearchPreviewNavigation(){},renderSearchStatus(){},candidateTimeLabel(){return "date"},clear(node){node.children=[]},
 buildHit(hit){return hit},mountRankWindow(filter,snapshot){assert.equal(filter,false);assert.equal(snapshot.version,1);mounted=true;state.search.rankWindow={schedule(){}};state.search.count=0;return true}};
const source=fs.readFileSync("src/photo_search/web/search.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function disposeCandidateTimeWindow()"),source.indexOf("  function mountRankWindow(")),ctx);
(async()=>{await ctx.toggleCandidateTimeBrowse();assert(mounted);assert.equal(state.search.count,2);assert.equal(state.search.cursor,"rank-next");assert.equal(enabled,false);})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_timeline_deep_placeholder_uses_nearer_boundary() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
let captured,top=-1400;
const part={coarse:true,count:500,height:2000,start:"a1",end:"a500",startExclusive:false,endExclusive:false};
const block={parts:[part],getBoundingClientRect:()=>({top})};
const state={localRecovery:null,stalePaused:false,generation:1,returnEpoch:1,assetsRevision:1};
const ctx={state,groups:{querySelectorAll:()=>[block]},viewport:()=>({top:0,bottom:500}),scopeParams:()=>new URLSearchParams(),
 PAGE_SIZE:50,AbortController,adapter:{fetchPage:params=>{captured=params;return new Promise(()=>{})}},Promise};
const source=fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("    function recoverCoarse("),source.indexOf("    function onScroll()")),ctx);
ctx.recoverCoarse(part,1);assert.equal(captured.before_anchor,"a500","downward drag in the last part uses its end");
state.localRecovery=null;top=-100;captured=null;ctx.recoverCoarse(part,-1);assert.equal(captured.anchor,"a1","upward drag in the first part uses its start");
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_snapshot_window_revalidation_is_serial_and_stops_on_scope_change() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let calls=0,inflight=0,max=0,allowed=true,release;
const one={count:1,start:"s1",end:"s1",assets:[{asset_id:1}]},two={count:1,start:"s2",end:"s2",assets:[{asset_id:2}]};
const saved={search_session_id:"s",rankWindowState:{entries:[one,two]}};
const ctx={URLSearchParams,request:path=>{calls++;inflight++;max=Math.max(max,inflight);let id=path.includes("s1")?1:2;
 return new Promise(resolve=>{release=()=>{inflight--;resolve({body:{search_session_id:"s",start_cursor:"s"+id,end_cursor:"s"+id,assets:[{asset_id:id}]}})}})}};
const source=fs.readFileSync("src/photo_search/web/search.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function validateSavedRankWindow("),source.indexOf("  function restoreSearchSnapshot(")),ctx);
(async()=>{let run=ctx.validateSavedRankWindow(saved,()=>allowed);await Promise.resolve();assert.equal(calls,1);release();await new Promise(setImmediate);
 assert.equal(calls,2);assert.equal(max,1);allowed=false;release();await assert.rejects(run);assert.equal(calls,2);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_search_time_toggle_releases_rank_dom_and_restores_bounded_snapshot() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let disposed=0,removed=0,restored=0;
const saved={version:1,entries:[{assets:[{asset_id:1}]},{assets:null}]};
const owner={serialize(encode,opts){assert.equal(opts.maxLive,2);return saved},dispose(){disposed++}};
const state={search:{rankWindow:owner,timeBrowse:{active:false},pager:{setEnabled(){},reset(){},update(){}},sessionId:"s",confirmedSearch:{query:{}},hits:[{asset_id:1},{asset_id:2}],lastBody:{hits:[{asset_id:0}]},cursor:"next",count:2,total:3,windowOffset:0,recycledCount:0}};
const grid={children:[{}],classList:{add(){},remove(){}},querySelectorAll:()=>[{removeAttribute(name){assert.equal(name,"src");removed++}}]};
const els={resultGrid:grid,loadMore:{},gridSentinel:{},candidateTimeToggle:{},queryStatus:{}},window={PhotoWindow:{},PhotoScrollPager:{getSpacerHeight:()=>0}};
const ctx={photoSelection:null,renderResultOperations(){},state,els,window,validateSavedRankWindow:()=>Promise.resolve(),setStatus(){},invalidateSearchPreview(){},updateSearchPreviewNavigation(){},renderSearchStatus(){},candidateTimeLabel(){return "date"},
 clear(node){node.children=[]},buildHit(hit){return hit},loadCandidateTimeBrowse(){},mountRankWindow(filter,snapshot){assert.equal(snapshot,saved);restored++;state.search.rankWindow={schedule(){}};return true}};
const source=fs.readFileSync("src/photo_search/web/search.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function disposeCandidateTimeWindow()"),source.indexOf("  function mountRankWindow(")),ctx);
(async()=>{ctx.toggleCandidateTimeBrowse();assert.equal(disposed,1);assert.equal(removed,1);assert.equal(grid.children.length,0);
assert.equal(state.search.timeBrowse.previous.hits.length,1);assert.equal(state.search.lastBody.hits.length,0);assert.equal(state.search.rankWindow,null);
await ctx.toggleCandidateTimeBrowse();assert.equal(restored,1);assert.equal(state.search.count,2);assert.equal(state.search.cursor,"next");})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_search_time_toggle_rejects_stale_and_ignores_superseded_validation() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let release,reject,mounted=0,invalidated=0;
function previous(){return {hits:[{asset_id:1}],cursor:"next",count:1,total:3,rankWindowState:{version:1}}}
const state={search:{requestGeneration:1,sessionId:"s",timeBrowse:{active:true,previous:previous()},pager:{setEnabled(){}},hits:[]}};
const els={resultGrid:{},loadMore:{},gridSentinel:{},candidateTimeToggle:{},queryStatus:{}},window={PhotoWindow:{}};
const ctx={photoSelection:null,renderResultOperations(){},state,els,window,clear(){},candidateTimeLabel:()=>"date",setStatus(){},describe:()=>"stale",
 validateSavedRankWindow:()=>new Promise((resolve,fail)=>{release=resolve;reject=fail}),mountRankWindow(){mounted++;return true},
 invalidateSearchForScopeChange(){invalidated++;state.search.requestGeneration++}};
const source=fs.readFileSync("src/photo_search/web/search.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function disposeCandidateTimeWindow()"),source.indexOf("  function mountRankWindow(")),ctx);
(async()=>{let pending=ctx.toggleCandidateTimeBrowse();state.search.requestGeneration++;release();await pending;assert.equal(mounted,0);assert.equal(invalidated,0);
 state.search.timeBrowse={active:true,previous:previous()};let failing=ctx.toggleCandidateTimeBrowse();reject({code:"STALE"});await failing;
 assert.equal(mounted,0);assert.equal(invalidated,1);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_timeline_continues_deep_recovery_only_while_making_progress() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let frames=[],timers=new Map(),timerSeq=0,steps=0,distance=1000,progress=true,messages=0;
const window={requestAnimationFrame(fn){frames.push(fn);return frames.length},setTimeout(fn){let id=++timerSeq;timers.set(id,fn);return id},clearTimeout(id){timers.delete(id)}};
const part={coarse:true},ctx={window,state:{disposed:false,localRecovery:null,stalePaused:false,protectedId:null},viewerRecovery:null,
 scrollFrame:null,continuationTimer:null,rearmTimer:null,continuationEpoch:0,burstStartDistance:null,continuationAllowed:true,coarseAttempts:0,attempted:new Set(),ACTIVE_PAGES:8,direction:1,
 setMessage(){messages++},candidate:()=>steps<20?part:null,coarseViewportDistance:()=>distance,recoverCoarse(){steps++;if(progress)distance-=20;ctx.attempted.delete(part);Promise.resolve().then(()=>ctx.scheduleCheck())}};
const source=fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("    function cancelCoarseContinuation()"),source.indexOf("    function scrollPosition()")),ctx);
vm.runInContext(source.slice(source.indexOf("    function scheduleCheck()"),source.indexOf("    function recoverCoarse(")),ctx);
async function pump(){for(let i=0;i<30;i++){while(frames.length){let f=frames.shift();f();await Promise.resolve()}await new Promise(setImmediate);if(timers.size||steps>=20)break}}
(async()=>{ctx.scheduleCheck();await pump();assert.equal(steps,8);assert.equal(timers.size,1);let stale=timers.values().next().value;
 ctx.cancelCoarseContinuation();assert.equal(timers.size,0);stale();await pump();assert.equal(steps,8,'input cancels queued work');
 ctx.continuationAllowed=true;ctx.coarseAttempts=0;ctx.attempted.clear();ctx.scheduleCheck();await pump();assert.equal(steps,16);assert.equal(timers.size,1);
 let [id,next]=timers.entries().next().value;timers.delete(id);next();await pump();assert.equal(steps,20,'progressive bursts reach the target');
 steps=0;distance=1000;progress=false;ctx.coarseAttempts=0;ctx.burstStartDistance=null;ctx.attempted.clear();ctx.scheduleCheck();await pump();
 assert.equal(steps,8);assert.equal(timers.size,0,'no progress never creates an infinite retry');assert.equal(messages,1);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_window_continuation_requires_progress_and_cancels_on_input() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let top=-90,timer=null,scheduled=0,reported=0;
const entry={live:false,count:100,node:{getBoundingClientRect:()=>({top,bottom:top+200})}};
const root={setTimeout(fn){timer=fn;return 1},clearTimeout(){timer=null}};
const ctx={root,navigation:null,disposed:false,suspended:false,blocked:false,activeRequest:null,continuationAllowed:true,options:{},attempts:8,
 viewport:()=>({top:0,bottom:20}),direction:1,entries:[entry],pageSize:50,burstStartDistance:100,continuationTimer:null,rearmTimer:null,continuationEpoch:0,
 schedule(){scheduled++},recover(){throw Error("must wait for next burst")},host:{getBoundingClientRect:()=>({bottom:10000})},hasMore:false};
const source=fs.readFileSync("src/photo_search/web/photo-window.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("    function cancelContinuation()"),source.indexOf("    function onScroll()")),ctx);
vm.runInContext(source.slice(source.indexOf("    function check()"),source.indexOf("    function pageTiles(")),ctx);
ctx.options.onError=()=>reported++;ctx.check();assert.equal(timer,null,'unchanged distance must not retry');assert.equal(reported,1);ctx.blocked=false;top=-40;ctx.check();assert(timer,'progress schedules another burst');
const stale=timer;ctx.cancelContinuation();assert.equal(timer,null);stale();assert.equal(scheduled,0,'cancelled timer cannot restart');
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_timeline_progressive_batches_restore_deep_interval() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let frames=[],timers=new Map(),timerSeq=0,calls=0,inflight=0,maxInflight=0;
const part={coarse:true,count:2000,height:4000,start:"a1",end:"a2000",startExclusive:false,endExclusive:false,firstNumber:1,lastNumber:40};
const groups={blocks:[],getBoundingClientRect:()=>({height:4000}),querySelectorAll(){return this.blocks},insertBefore(node){if(node.parts)this.blocks.push(node)}};
function spacerFor(parts){let node={parts,getBoundingClientRect(){return {top:-1000+(Number(part.start.slice(1))-1)*2}},remove(){groups.blocks=groups.blocks.filter(x=>x!==node)}};return node}
groups.blocks=[spacerFor([part])];
const window={requestAnimationFrame(fn){frames.push(fn);return frames.length},setTimeout(fn){let id=++timerSeq;timers.set(id,fn);return id},clearTimeout(id){timers.delete(id)}};
const state={disposed:false,localRecovery:null,stalePaused:false,protectedId:null,generation:1,returnEpoch:1,assetsRevision:1,assetsReadVersion:null,active:[],pages:[],detailCache:[],anchorCache:[]};
const ctx={window,groups,spacerFor,state,viewerRecovery:null,scrollFrame:null,continuationTimer:null,rearmTimer:null,continuationEpoch:0,burstStartDistance:null,continuationAllowed:true,
 coarseAttempts:0,attempted:new Set(),ACTIVE_PAGES:8,PAGE_SIZE:50,direction:1,viewport:()=>({top:0,bottom:20}),scrollPosition:()=>0,scrollByAmount(){},
 scopeParams:()=>new URLSearchParams(),AbortController,Promise,host:{querySelectorAll:()=>[]},responseRevision:body=>body.catalog_filter_revision,
 adapter:{fetchPage:async params=>{calls++;inflight++;maxInflight=Math.max(maxInflight,inflight);await Promise.resolve();
  const start=params.anchor?Number(params.anchor.slice(1)):Number(params.cursor.slice(1))+1;inflight--;return {catalog_filter_revision:1,assets:Array.from({length:50},(_,i)=>({asset_id:start+i,anchor:"a"+(start+i)}))}}},
 renderPage:()=>({section:{getBoundingClientRect:()=>({height:100})}}),trimPages(){},coalesceSpacers(){},setMessage(){},retry:{},next:{}};
const source=fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("    function sameReadVersion("),source.indexOf("    function updateMonths(")),ctx);
vm.runInContext(source.slice(source.indexOf("    function cancelCoarseContinuation()"),source.indexOf("    function scrollPosition()")),ctx);
vm.runInContext(source.slice(source.indexOf("    function pageAt("),source.indexOf("    function gridColumn(")),ctx);
vm.runInContext(source.slice(source.indexOf("    function candidate()"),source.indexOf("    function onScroll()")),ctx);
(async()=>{ctx.scheduleCheck();let batches=0;
 for(let i=0;i<100&&calls<11;i++){while(frames.length){frames.shift()();await Promise.resolve()}await new Promise(setImmediate);
  if(timers.size){let [id,fn]=timers.entries().next().value;timers.delete(id);batches++;fn()}}
 assert(calls>=11,'recovery progresses beyond the first eight pages');assert(batches>=1);assert.equal(maxInflight,1);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_timeline_user_input_cancels_inflight_recovery_without_stale_failure() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let rejectRequest,errors=0,aborted=false;
const part={coarse:true,count:100,height:200,start:"a1",end:"a100",startExclusive:false,endExclusive:false};
const block={parts:[part],getBoundingClientRect:()=>({top:-50})};
class AbortStub{constructor(){this.signal={}} abort(){aborted=true}}
const state={localRecovery:null,stalePaused:false,generation:1,returnEpoch:1,assetsRevision:1};
const ctx={state,groups:{querySelectorAll:()=>[block]},viewport:()=>({top:0,bottom:20}),scopeParams:()=>new URLSearchParams(),
 PAGE_SIZE:50,AbortController:AbortStub,adapter:{fetchPage:()=>new Promise((_resolve,reject)=>{rejectRequest=reject})},Promise,
 window:{clearTimeout(){},setTimeout(){return 1}},rearmTimer:null,continuationEpoch:0,continuationTimer:null,burstStartDistance:null,continuationAllowed:true,
 coalesceSpacers(){},scheduleCheck(){},setMessage(){errors++}};
const source=fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("    function cancelCoarseContinuation()"),source.indexOf("    function scrollPosition()")),ctx);
vm.runInContext(source.slice(source.indexOf("    function recoverCoarse("),source.indexOf("    function onScroll()")),ctx);
(async()=>{ctx.recoverCoarse(part,1);let pending=state.localRecovery.promise;ctx.onUserInput();assert(aborted);assert(state.localRecovery.cancelled);
 rejectRequest(new Error("late network error"));await pending;assert.equal(state.localRecovery,null);assert.equal(errors,0);assert.equal(part.restoreFailed,undefined);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_timeline_automatic_paging_waits_for_recovery_and_rechecks_scope() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let release,calls=0;
const state={disposed:false,busy:false,hasMore:true,generation:1,scope:{kind:"all"},assetsRevision:1,assetsReadVersion:null,localRecovery:{promise:new Promise(resolve=>release=resolve)}};
const ctx={state,continuationAllowed:true,next:{},retry:{},scopeParams:()=>new URLSearchParams(),AbortController,Promise,
 adapter:{fetchPage:async()=>{calls++;return {catalog_filter_revision:1,assets:[]}}},responseRevision:b=>b.catalog_filter_revision,
 appendPage:()=>null,scheduleCheck(){},maybeFetchVisibleSentinel(){},setMessage(){}};
const source=fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("    function sameReadVersion("),source.indexOf("    function updateMonths(")),ctx);
vm.runInContext(source.slice(source.indexOf("    function fetchNext("),source.indexOf("    function reset(")),ctx);
(async()=>{const waiting=ctx.fetchNext(true);await Promise.resolve();assert.equal(calls,0);
 state.localRecovery=null;release();await waiting;assert.equal(calls,1,'automatic paging begins after recovery');
 state.localRecovery={promise:new Promise(resolve=>release=resolve)};const stale=ctx.fetchNext(true);state.generation++;state.localRecovery=null;release();await stale;
 assert.equal(calls,1,'queued paging from an old scope is discarded');
 state.localRecovery={promise:new Promise(resolve=>release=resolve)};const cancelled=ctx.fetchNext(true);ctx.continuationAllowed=false;state.localRecovery=null;release();await cancelled;
 assert.equal(calls,1,'user cancellation also stops queued automatic paging');
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_map_cluster_page_different_requests_do_not_reuse_inflight_response() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let pending=[],max=0,inflight=0;
const state={version:2,offset:0,cycle:{deadline:Date.now()+20000},items:Array.from({length:6},(_,i)=>({asset_id:i+1}))};
const ctx={PAGE:48,bbox:null,captureRevision:null,captureRules:null,viewportController:{signal:{}},API:"/api/v1/map",csrfToken:()=>"x",isTimeOrder:()=>false,
 fetch:(path,options)=>new Promise((resolve,reject)=>{inflight++;max=Math.max(max,inflight);pending.push({options,resolve(body){inflight--;resolve({ok:true,json:async()=>body})}})})};
ctx.mapJson=(url,options)=>ctx.fetch(url,options).then(r=>r.json());
ctx.boundedMapOperation=(promise)=>promise;
const source=fs.readFileSync("src/photo_search/web/map.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function requestClusterPage("),source.indexOf("  function requestClusterWindow(")),ctx);
(async()=>{const c1=new AbortController(),c2=new AbortController();let a=ctx.requestClusterPage(state,0,2,c1.signal);let b=ctx.requestClusterPage(state,2,2,c2.signal);
 assert.equal(pending.length,1);assert.equal(pending[0].options.signal,c1.signal);pending.shift().resolve({member_version:2,assets:[{asset_id:1},{asset_id:2}]});
 assert.equal((await a).start,0);await new Promise(setImmediate);assert.equal(pending.length,1);assert.equal(pending[0].options.signal,c2.signal);
 pending.shift().resolve({member_version:2,assets:[{asset_id:3},{asset_id:4}]});assert.equal((await b).start,2);assert.equal(max,1);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_timeline_input_without_scroll_keeps_auto_paging_enabled() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let scheduled=0;
let idle, paging=0;
const ctx={state:{localRecovery:null,disposed:false},continuationTimer:null,rearmTimer:null,continuationEpoch:0,burstStartDistance:null,continuationAllowed:true,
 attempted:new Set(),coarseAttempts:0,sentinelVisible:true,window:{clearTimeout(){},setTimeout(fn){idle=fn;return 2}},scheduleCheck(){scheduled++},maybeFetchVisibleSentinel(){paging++}};
const source=fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("    function cancelCoarseContinuation()"),source.indexOf("    function scrollPosition()")),ctx);
ctx.onUserInput();assert(ctx.continuationAllowed);assert.equal(scheduled,1);
ctx.continuationTimer=1;ctx.onUserInput();assert.equal(ctx.continuationAllowed,false);idle();assert(ctx.continuationAllowed);assert.equal(paging,1,"visible sentinel is retried after input without a scroll event");
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_map_window_propagates_abort_signal_to_each_request_type() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let getSignal,postSignal,windowOptions;
const controller=new AbortController(),scope={bbox:{west:1},selection:null,version:4,baiduRevision:null,total:1};
const box={classList:{add(){}},parentNode:{}},more={};let owner;
const ctx={API:"/api/v1/map",PAGE:48,orderMode:"asset_id_desc",viewportController:{signal:{}},URLSearchParams,
 params:()=>new URLSearchParams(),csrfToken:()=>"x",req:(url,lifecycle,signal)=>{getSignal=signal;return Promise.resolve({})},
 fetch:(url,opts)=>{postSignal=opts.signal;return Promise.resolve({ok:true,json:async()=>({})})},
 window:{PhotoWindow:{create(o){windowOptions=o;owner={reset(){},tiles:()=>[]};return owner}}},
 $:id=>id==="grid"?box:more,mapWindow:null,gridAssets:[],mapPreviewId:null};
ctx.mapJson=(url,options)=>ctx.fetch(url,options).then(r=>r.json());
const source=fs.readFileSync("src/photo_search/web/map.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("  function fetchCellMembers("),source.indexOf("  function requestCellPage(")),ctx);
(async()=>{await ctx.fetchCellMembers({},null,4,null,{limit:1},controller.signal);assert.equal(getSignal,controller.signal);
 await ctx.fetchCellMembers({}, {ids:["a","b"],zoom:4},4,null,{limit:1},controller.signal);assert.equal(postSignal,controller.signal);
 ctx.mountMapWindow(scope,{start_cursor:"a"});await windowOptions.fetchPage({limit:1},controller.signal);assert.equal(getSignal,controller.signal);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_timeline_scroll_retries_previously_visible_sentinel() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");let requested=0,cancelled=0;
 const ctx={navigation:null,state:{busy:false,failed:false,stalePaused:false,hasMore:true,cursor:"next"},lastScroll:0,direction:0,attempted:new Set(),coarseAttempts:0,
 continuationAllowed:false,sentinelVisible:true,sentinel:{getBoundingClientRect:()=>({top:100,bottom:110,left:0,right:100}),getClientRects:()=>[{}]},viewport:()=>({top:0,bottom:500}),
 scrollPosition:()=>10,cancelCoarseContinuation(){cancelled++},cancelAutomaticRecovery(){},adapter:{},host:{},reset(){},scheduleCheck(){},
 fetchNext(auto){assert.equal(auto,true);requested++}};
const source=fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8");vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf("    function maybeFetchVisibleSentinel()"),source.indexOf("    function scrollByAmount(")),ctx);
vm.runInContext(source.slice(source.indexOf("    function syncNavigation()"),source.indexOf("    function onResize()")),ctx);
ctx.onScroll();assert.equal(cancelled,1);assert.equal(requested,1,"observer visibility retained across cancellation and scroll");
ctx.sentinel.getClientRects=()=>[];ctx.maybeFetchVisibleSentinel();assert.equal(requested,1,"hidden timeline cannot keep loading on scroll or request completion");
ctx.sentinel.getClientRects=()=>[{}];ctx.sentinel.getBoundingClientRect=()=>({top:0,bottom:0,left:0,right:0});ctx.maybeFetchVisibleSentinel();assert.equal(requested,1,"zero-size sentinel cannot keep loading");
ctx.state.failed=true;ctx.maybeFetchVisibleSentinel();assert.equal(requested,1,"failed page does not spin in retries");
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
