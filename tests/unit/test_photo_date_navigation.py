"""Behavioral checks for the shared date control without a browser driver."""

import shutil
import subprocess
from pathlib import Path


def test_navigation_remains_visible_at_list_edges_and_tracks_owner():
    node = shutil.which("node")
    assert node
    root = Path(__file__).resolve().parents[2]
    css = (root / "src/photo_search/web/photo-date-navigation.css").read_text(encoding="utf-8")
    assert "position: fixed" in css.split("}", 1)[0]
    assert "calc(100vh - min(6rem, 12vh) - 0.5rem)" in css
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Node {
 constructor(){this.children=[];this.events={};this.attrs={};this.style={};this.hidden=false;this.value="";
  this.classes=new Set();this.classList={toggle:(name,on)=>on?this.classes.add(name):this.classes.delete(name)};}
 append(...x){this.children.push(...x)} prepend(x){this.children.unshift(x)} replaceChildren(){this.children=[]}
 querySelectorAll(){return []} remove(){this.removed=true} setAttribute(k,v){this.attrs[k]=v} addEventListener(k,v){this.events[k]=v}
}
let events={}, frames=new Map(), n=0, observer;
const win={innerWidth:1200,innerHeight:800,addEventListener:(name,fn)=>events[name]=fn,
 removeEventListener:(name)=>delete events[name],requestAnimationFrame:fn=>{frames.set(++n,fn);return n},cancelAnimationFrame:id=>frames.delete(id),
 ResizeObserver:class {constructor(fn){this.notify=fn;observer=this} observe(node){this.node=node} disconnect(){this.disconnected=true}}};
const context={window:win,document:{createElement:()=>new Node()},AbortController,Date,Promise,Number,Math};
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-date-navigation.js","utf8"),context);
let rect={left:100,right:1100,top:100,bottom:3000,width:1000,height:2900};
const host=new Node();host.getBoundingClientRect=()=>rect;
const nav=win.PhotoDateNavigation.mount({host,seekDate:()=>{}});
assert.equal(observer.node,host);
function flush(){const pending=[...frames.values()];frames.clear();pending.forEach(fn=>fn())}
nav.update({earliest:"2020-01-01",latest:"2024-01-01"});flush();
assert.equal(nav.node.hidden,false);assert.equal(nav.node.classes.has("is-outside"),false);assert.equal(nav.node.style.right,"100px");
rect={...rect,top:-2800,bottom:200};events.scroll();flush();
assert.equal(nav.node.classes.has("is-outside"),false,"the bottom remains visible");
rect={...rect,top:-3200,bottom:-1};events.scroll();flush();assert(nav.node.classes.has("is-outside"));
rect={...rect,top:100,bottom:200,width:1000,height:100};
host.parentElement={parentElement:null,getBoundingClientRect:()=>({left:0,right:1200,top:300,bottom:600})};
win.getComputedStyle=()=>({overflowX:"visible",overflowY:"auto"});events.scroll();flush();
assert(nav.node.classes.has("is-outside"),"an inner scroll container clips the owner");
host.parentElement=null;
rect={...rect,top:10,bottom:700,width:1000,height:690};observer.notify();flush();assert(!nav.node.classes.has("is-outside"));
rect={...rect,top:10,bottom:700,width:0,height:0};events.resize();flush();assert(nav.node.classes.has("is-outside"));
nav.dispose();assert.equal(events.scroll,undefined);assert.equal(events.resize,undefined);assert(nav.node.removed);assert(observer.disconnected);
'''
    result = subprocess.run([node, "-e", script], cwd=root, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_date_navigation_mapping_and_cancellation():
    node = shutil.which("node")
    assert node
    root = Path(__file__).resolve().parents[2]
    css = (root / "src/photo_search/web/photo-date-navigation.css").read_text(encoding="utf-8")
    slider_css = css.split('.photo-date-navigation input[type="range"] {', 1)[1].split("}", 1)[0]
    assert "writing-mode: vertical-lr" in slider_css
    assert "direction: ltr" in slider_css
    script = r'''
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
class Node {
  constructor(){ this.children=[]; this.events={}; this.attrs={}; this.style={}; this.hidden=false; this.value=""; }
  append(...items){ this.children.push(...items); }
  prepend(item){ this.children.unshift(item); }
  querySelectorAll(){ return []; }
  replaceChildren(){ this.children=[]; }
  remove(){ this.removed=true; }
  setAttribute(name, value){ this.attrs[name]=value; }
  addEventListener(name, fn){ this.events[name]=fn; }
  fire(name){ this.events[name](); }
}
const context={window:{}, document:{createElement:()=>new Node()}, AbortController, Date, Promise, Number, Math};
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-date-navigation.js", "utf8"), context);
const api=context.window.PhotoDateNavigation, host=new Node(), requests=[];
assert(api.atScrollEnd({scrollHeight:1000,clientHeight:400,scrollTop:600}));
assert(!api.atScrollEnd({scrollHeight:1000,clientHeight:400,scrollTop:590}));
assert(!api.atScrollEnd({scrollHeight:400,clientHeight:400,scrollTop:0}));
assert.equal(api.dayText(api.toDay("0001-01-01")), "0001-01-01");
assert.ok(Number.isNaN(api.toDay("2023-02-29")));
const nav=api.mount({host,seekDate:(date,signal)=>{requests.push({date,signal});return new Promise(()=>{});}});
assert.equal(nav.node.children[4].className,"photo-date-navigation__panel");
assert.equal(nav.node.children[4].children[2].className,"photo-date-navigation__date-controls");
nav.update({earliest:"2020-01-01",latest:"2024-01-01"});
assert.equal(nav.node.hidden,false);
assert.equal(nav.node.children[0].attrs["aria-label"],"定位到最新照片 2024-01-01");
nav.node.children[0].fire("click");assert.equal(requests.at(-1).date,"2024-01-01");
nav.node.children[2].fire("click");assert.equal(requests.at(-1).date,"2020-01-01");
const slider=nav.node.children[1], label=nav.node.children[4].children[0];
assert.equal(slider.value,"0");assert.equal(label.textContent,"2024-01-01");
slider.value="5000";slider.fire("input");assert.equal(label.textContent,"2022-01-01");
slider.fire("change"); assert.equal(requests[2].date,"2022-01-01");
slider.value="10000";slider.fire("change");assert.equal(requests[2].signal.aborted,true);
assert.equal(requests[3].date,"2020-01-01");
nav.sync("2023-01-01");assert.equal(label.textContent,"2023-01-01");
nav.update({earliest:"2021-01-01",latest:"2021-01-01"});assert.equal(nav.node.hidden,true);
assert.equal(requests[3].signal.aborted,true);nav.dispose();assert.equal(nav.node.removed,true);
'''
    result = subprocess.run([node, "-e", script], cwd=root, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_date_previews_are_debounced_and_single_flight():
    node = shutil.which("node")
    assert node
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
let clock=1000, timers=new Map(), next=0, requests=[];
class FakeDate extends Date { static now(){return clock;} }
class Node {constructor(){this.children=[];this.events={};this.attrs={};this.style={};this.value="";this.hidden=false;}
 append(...x){this.children.push(...x)} prepend(x){this.children.unshift(x)} replaceChildren(){this.children=[]}
 querySelectorAll(){return []} remove(){} setAttribute(k,v){this.attrs[k]=v} addEventListener(k,v){this.events[k]=v} fire(k){this.events[k]()} }
const context={window:{},document:{createElement:()=>new Node()},AbortController,Date:FakeDate,Promise,Number,Math,
 setTimeout:(fn,delay)=>{let id=++next;timers.set(id,{fn,when:clock+delay});return id},clearTimeout:id=>timers.delete(id)};
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-date-navigation.js","utf8"),context);
const nav=context.window.PhotoDateNavigation.mount({host:new Node(),seekDate:()=>{},previewDate:(date,signal)=>new Promise(resolve=>requests.push({date,signal,resolve,at:clock}))});
const run=()=>{for(const [id,timer] of [...timers])if(timer.when<=clock){timers.delete(id);timer.fn()}};
const settle=async()=>{for(let i=0;i<12;i++)await Promise.resolve()};
(async()=>{nav.update({earliest:"2020-01-01",latest:"2024-01-01"});const slider=nav.node.children[1];
 slider.value="2000";slider.fire("input");clock+=249;run();await settle();assert.equal(requests.length,0);
 clock++;run();await settle();assert.equal(requests.length,1);
 slider.value="8000";slider.fire("input");assert(requests[0].signal.aborted);
 clock+=500;run();await settle();assert.equal(requests.length,1,"old request must settle before next preview");
 requests[0].resolve([]);await settle();assert.equal(requests.length,2);assert(requests[1].at-requests[0].at>=500);
 nav.dispose();assert(requests[1].signal.aborted);requests[1].resolve([]);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=root, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_position_slider_uses_asset_ordinals_and_preserves_drag():
    node = shutil.which("node")
    assert node
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Node {constructor(){this.children=[];this.events={};this.attrs={};this.style={};this.value="";}
 append(...v){this.children.push(...v)} prepend(v){this.children.unshift(v)} replaceChildren(){this.children=[]}
 querySelectorAll(){return []} remove(){} setAttribute(k,v){this.attrs[k]=v} addEventListener(k,v){this.events[k]=v} fire(k){this.events[k]()} }
const context={window:{},document:{createElement:()=>new Node()},AbortController,Date,Promise,Number,Math,setTimeout,clearTimeout};
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-date-navigation.js","utf8"),context);
let sought=[], signals=[];const nav=context.window.PhotoDateNavigation.mount({host:new Node(),seekDate:()=>{},seekPosition:(p,s)=>{sought.push(p);signals.push(s);return new Promise(()=>{})}});
nav.update({earliest:"2024-01-01",latest:"2024-01-01",position_total:200000,position_months:[{month:"2024-01",count:200000}]});
const slider=nav.node.children[1],label=nav.node.children[4].children[0];
assert.equal(nav.node.hidden,false);assert.equal(slider.max,"199999");
nav.sync("2024-01-01",123456);assert.equal(slider.value,"123456");assert.equal(label.textContent,"2024-01-01");
slider.fire("pointerdown");slider.value="123457";nav.sync("2024-01-01",42);assert.equal(slider.value,"123457");
slider.fire("pointerup");slider.fire("change");assert.deepEqual(sought,[123457]);
slider.fire("pointerdown");assert(signals[0].aborted,"a new drag cancels the earlier pending seek");slider.fire("pointerup");
slider.fire("input");assert.equal(label.textContent,"2024-01");assert.equal(nav.node.children[4].children[2].children[0].value,"");
nav.node.children[0].fire("click");nav.node.children[2].fire("click");assert.deepEqual(sought,[123457,0,199999]);
nav.sync("2024-01-01",null);assert.equal(slider.value,"123457");nav.dispose();
'''
    result = subprocess.run([node, "-e", script], cwd=root, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_position_stale_recovery_discards_old_tokens():
    node = shutil.which("node")
    assert node
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const source=fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8");
const code=source.slice(source.indexOf('    retry.addEventListener("click"'),source.indexOf('    next.addEventListener("click"'));
let handler,seen;const state={stalePaused:true,staleAnchor:"old-anchor",scope:{},lastOpenParams:"kind=all&seek_position=10&position_revision=3&position_read_version=abc"};
const ctx={state,URLSearchParams,Promise,retry:{addEventListener:(_,fn)=>handler=fn},scopeParams:()=>new URLSearchParams(),
 visibleAnchor:()=>({assetId:77}),reset:(anchor,params)=>{seen={anchor,params:new URLSearchParams(params)};return Promise.resolve()},
 loadPeriodsWithYear:()=>Promise.resolve(),fetchNext:()=>{}};
vm.runInNewContext(code,ctx);
(async()=>{await handler();assert.equal(seen.anchor,"old-anchor");assert(!seen.params.has("seek_position"));assert(!seen.params.has("position_revision"));assert(!seen.params.has("position_read_version"));
state.scope={directory_path:"folder"};await handler();assert.equal(seen.anchor,null);assert.equal(seen.params.get("target_asset_id"),"77");assert(!seen.params.has("seek_position"));
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=root, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_opted_in_timeline_adapter_uses_position_contract():
    node = shutil.which("node")
    assert node
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require("fs"),vm=require("vm");
let prefix=fs.readFileSync("tests/unit/photo_timeline_local_restore.js","utf8").split('const host=new Element("div"),mount=')[0];
prefix += `
let control;calls=[];document.querySelector=()=>null;
window.PhotoDateNavigation={mount:options=>{control=options;return {update(){},dispose(){},sync(){}}}};
const rows=start=>Array.from({length:10},(_,i)=>({asset_id:start+i,anchor:"a"+(start+i),group_key:"2022-01-01",display_time:"2022-01-01",date_state:"capture"}));
const host=new Element("div"),mount=window.PhotoTimeline.mount({host,scope:{kind:"person",person_id:2},adapter:{positionNavigation:true,
 fetchPage:async params=>{calls.push(params);if(params.navigation_range)return {earliest:"2022-01-01",latest:"2022-01-01",position_total:10,position_months:[{month:"2022-01",count:10}],position_revision:"1",read_version:"v",catalog_filter_revision:1};
 if(params.seek_position!==undefined)return {assets:rows(4),position_start:3,position_total:10,position_revision:"1",read_version:"v",catalog_filter_revision:1,seek_asset_id:6,target_status:"found",previous_cursor:"a4"};
 return {assets:rows(1),read_version:"v",catalog_filter_revision:1};},renderAsset:()=>{const card=new Element("button");card.className="photo-timeline__card";return card;}}});
const settle=async()=>{for(let i=0;i<12;i++)await Promise.resolve()};
(async()=>{await settle();assert(calls.some(x=>x.position_summary==="true"));assert(!calls[0].position_metadata);
 await control.seekPosition(5,new AbortController().signal);assert(calls.some(x=>x.seek_position==="5"&&x.position_read_version==="v"));
 assert(host.querySelector('.photo-timeline__item[data-asset-id="6"]'));mount.dispose();
})().catch(e=>{console.error(e);process.exitCode=1});`;
new Function("require","process","console","AbortController","setTimeout","clearTimeout",prefix)(require,process,console,AbortController,setTimeout,clearTimeout);
'''
    result = subprocess.run([node, "-e", script], cwd=root, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_timeline_seek_preserves_content_on_failure_and_old_scope():
    node = shutil.which("node")
    assert node
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require("fs"), vm=require("vm");
let prefix=fs.readFileSync("tests/unit/photo_timeline_local_restore.js","utf8").split('const host=new Element("div"),mount=')[0];
prefix += `
let dateControl, range, resolveSeek, viewerOpen=false;
document.querySelector=()=>viewerOpen ? {} : null;
window.PhotoDateNavigation={mount:options=>{dateControl=options;return {update:value=>{range=value},dispose(){},sync(){}};}};
const host=new Element("div");
const rows=start=>Array.from({length:10},(_,i)=>({asset_id:start+i,anchor:"a"+(start+i),group_key:"2022-01-01",display_time:"2022-01-01",date_state:"capture"}));
const mount=window.PhotoTimeline.mount({host,scope:{kind:"all"},adapter:{
 fetchPage:params=>params.navigation_range ? Promise.resolve({earliest:"2020-01-01",latest:"2024-01-01",catalog_filter_revision:1}) :
  params.seek_date ? new Promise(resolve=>{resolveSeek=resolve}) :
  params.before_cursor ? Promise.resolve({assets:rows(100).slice(0,3),previous_cursor:null,catalog_filter_revision:1}) :
  params.cursor ? Promise.resolve({assets:rows(100).slice(4),next_cursor:null,catalog_filter_revision:1}) :
  Promise.resolve({assets:rows(1),next_cursor:null,catalog_filter_revision:1}),
 renderAsset:item=>{const card=new Element("button");card.className="photo-timeline__card";card.scrollIntoView=()=>{lastScrolled=String(item.asset_id)};return card;}}});
const settle=async()=>{for(let i=0;i<10;i++)await Promise.resolve();};
(async()=>{await settle();assert.equal(range.latest,"2024-01-01");
 const control=new AbortController();let pending=dateControl.seekDate("2021-01-01",control.signal);await settle();
 resolveSeek({assets:rows(100),seek_asset_id:103,target_status:"found",previous_cursor:"a100",next_cursor:"a109",catalog_filter_revision:1});
 await pending;assert.equal(lastScrolled,"103");assert.ok(host.querySelector('.photo-timeline__item[data-asset-id="103"]'));
 const viewerNav=mount.viewerNavigation(rows(100)[3]);
 const viewer={dialog:{open:true},setPosition(){},setNavigationEnabled(){},setAsset(){},setNote(){}};
 viewerNav.bind(viewer);await settle();await settle();viewerNav.select("104");
 const last=viewerNav.current();assert.equal(last.asset_id,104);viewerNav.dispose();
 assert.ok(await mount.restoreViewerAsset(last.asset_id,last.anchor),"last viewed photo restores after date navigation");
 pending=dateControl.seekDate("2020-01-01",new AbortController().signal);await settle();
 resolveSeek({assets:rows(200),seek_asset_id:203,target_status:"found",catalog_filter_revision:2});await pending;
 assert.ok(host.querySelector('.photo-timeline__item[data-asset-id="103"]'),"stale response preserves old page");
 pending=dateControl.seekDate("2020-01-01",new AbortController().signal);await settle();viewerOpen=true;
 resolveSeek({assets:rows(200),seek_asset_id:203,target_status:"found",catalog_filter_revision:1});await pending;viewerOpen=false;
 assert.ok(host.querySelector('.photo-timeline__item[data-asset-id="103"]'),"viewer prevents replacement");
 pending=dateControl.seekDate("2020-01-01",new AbortController().signal);await settle();await mount.setScope({kind:"source",source_id:9});
 resolveSeek({assets:rows(200),seek_asset_id:203,target_status:"found",catalog_filter_revision:1});await pending;
 assert.equal(mount.snapshot().scope.source_id,9);assert.equal(host.querySelector('.photo-timeline__item[data-asset-id="203"]'),null);
 mount.dispose();
})().catch(error=>{console.error(error);process.exitCode=1});`;
new Function("require", "process", "console", "AbortController", "setTimeout", "clearTimeout", prefix)(require, process, console, AbortController, setTimeout, clearTimeout);
'''
    result = subprocess.run([node, "-e", script], cwd=root, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
