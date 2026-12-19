from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def test_missing_tile_event_does_not_destroy_active_map_or_reset_view() -> None:
    node = shutil.which("node")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
let timers=[], requests=[], destroyed=0, handlers={}, nodes={};
function el(id){return nodes[id] ||= {textContent:'',hidden:false,disabled:false,setAttribute(){},querySelectorAll(){return []}}}
const map={addEventListener:(n,fn)=>handlers[n]=fn,centerAndZoom(){},setMapType(){},getCenter:()=>({lng:114,lat:23}),getZoom:()=>8,destroy(){destroyed++}};
const engine={map,clear(){},invalidate(){},bounds:()=>({west:113,south:22,east:115,north:24}),setData:()=>Promise.resolve(true)};
const window={AISEARCH_BAIDU:{load:async()=>{}},AISEARCH_BAIDU_ENGINE:{create:()=>engine},scrollTo(){},addEventListener(){}};
const c={window,AbortController,document:{readyState:'loading',addEventListener(){},getElementById:el},
 BMap:{Point:function(lng,lat){this.lng=lng;this.lat=lat}},BMAP_NORMAL_MAP:1,BMAP_HYBRID_MAP:2,BMAP_SATELLITE_MAP:3,
 URLSearchParams,location:{search:''},sessionStorage:{getItem:()=>null,removeItem(){}},
 setTimeout:(fn,delay)=>{timers.push({fn,delay});return timers.length},clearTimeout(){},setInterval(){return 1},clearInterval(){},
 fetch:async url=>{requests.push(url);let body=url.endsWith('/summary')?{total:1,member_version:1,bounds:null}:
   url.endsWith('/baidu/provider-runtime')?{status:'CONFIGURED',ak:'fake-ak',default_layer:'normal'}:
   url.includes('/points?')?{member_version:1,total:1,features:[],mode:'grid'}:
   {member_version:1,total:1,assets:[],next_cursor:null};return {ok:true,json:async()=>body}}};
vm.createContext(c);let code=fs.readFileSync('src/photo_search/web/map.js','utf8');
code=code.replace('  if (document.readyState === "loading")','  globalThis.probe={init,schedule};\n  if (document.readyState === "loading")');
vm.runInContext(code,c);
const flush=()=>new Promise(setImmediate);
(async()=>{c.probe.init();for(let i=0;i<6;i++)await flush();
 assert(handlers.moveend);handlers.moveend();let zoomTimer=timers.filter(t=>t.delay===250).at(-1);zoomTimer.fn();
 for(let i=0;i<6;i++)await flush();let timeout=timers.find(t=>t.delay===12000);assert(timeout);const noticeBefore=el('notice').textContent;timeout.fn();
 for(let i=0;i<4;i++)await flush();assert.equal(destroyed,0);
 assert.equal(el('map-connection-status').textContent,'SDK 已加载；底图状态未确认，请查看地图。');
 assert.equal(el('notice').textContent,noticeBefore, 'missing tile event must not warn on the map page');
 handlers.firsttileload();assert.equal(el('map-connection-status').textContent,'SDK 已加载；底图已加载。');
 assert(!requests.some(u=>u==='/api/v1/map/assets?limit=48'));
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run([node, "-e", script], cwd=root, check=True, capture_output=True, text=True, timeout=20)


def test_missing_ak_prompts_and_loads_gps_list() -> None:
    root = Path(__file__).resolve().parents[2]
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const nodes={},requests=[];
const el=id=>nodes[id] ||= {textContent:'',hidden:false,disabled:false,classList:{remove(){}}};
const c={window:{addEventListener(){}},document:{readyState:'loading',addEventListener(){},getElementById:el},
 AbortController,URLSearchParams,Promise,Map,Set,Date,Math,Number,location:{search:''},
 setTimeout,clearTimeout,setInterval,clearInterval,
 fetch:async url=>{requests.push(url);let body=url.endsWith('/summary')?{total:2,member_version:1}:
  url.endsWith('/baidu/provider-runtime')?{status:'NOT_CONFIGURED'}:{member_version:1,total:2,assets:[{asset_id:1}],next_cursor:null};
  return {ok:true,json:async()=>body}}};
let src=fs.readFileSync('src/photo_search/web/map.js','utf8').replace('  if (document.readyState === "loading")',
 '  clearPhotoHover=function(){};drawGrid=function(x){globalThis.result=x};globalThis.probe={init};\n  if (document.readyState === "loading")');
vm.createContext(c);vm.runInContext(src,c);
(async()=>{c.probe.init();for(let i=0;i<10;i++)await new Promise(setImmediate);
 assert.match(el('notice').textContent,/百度 AK/);assert.match(el('grid-title').textContent,/全部带位置照片/);
 assert.equal(c.result.assets[0].asset_id,1);assert(requests.some(url=>url.includes('/assets?')));
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run([shutil.which("node"), "-e", script], cwd=root, check=True, capture_output=True, text=True, timeout=20)


def test_saved_baidu_view_precedes_device_location() -> None:
    root = Path(__file__).resolve().parents[2]
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
async function scenario(saved,returned) {
 let centers=[],locationCalls=0;const nodes={};const el=id=>nodes[id] ||= {textContent:'',hidden:false,disabled:false};
 const map={addEventListener(){},centerAndZoom(point,zoom){centers.push([point.lng,point.lat,zoom])},setMapType(){}};
 const c={window:{addEventListener(){},AISEARCH_BAIDU:{load:async()=>{}},AISEARCH_BAIDU_ENGINE:{create:()=>({map})}},
  document:{readyState:'loading',addEventListener(){},getElementById:el},AbortController,URLSearchParams,Promise,Date,Math,Number,
  BMap:{Point:class{constructor(lng,lat){this.lng=lng;this.lat=lat}}},BMAP_NORMAL_MAP:1,BMAP_HYBRID_MAP:2,BMAP_SATELLITE_MAP:3,
  location:{search:''},sessionStorage:{getItem(){return returned ? JSON.stringify(returned) : null},removeItem(){}},setTimeout(){return 1},clearTimeout(){},setInterval(){return 1},clearInterval(){},
  fetch:async url=>({ok:true,json:async()=>url.endsWith('/summary')?{total:1,member_version:1}: {status:'CONFIGURED',ak:'fake',default_layer:'normal'}})};
 let code=fs.readFileSync('src/photo_search/web/map.js','utf8').replace('  if (document.readyState === "loading")',
  '  refresh=function(){};bindBaiduRegionSearch=function(){};startCoordinateAutomatic=function(){};resolveCurrentDeviceCenter=function(){globalThis.locate();return Promise.resolve([10,20])};globalThis.probe={init,setPrefs(p){enginePreferences=p}};\n  if (document.readyState === "loading")');
 c.locate=()=>locationCalls++;vm.createContext(c);vm.runInContext(code,c);c.probe.setPrefs({views:{baidu:saved}});c.probe.init();
 for(let i=0;i<8;i++)await new Promise(setImmediate);return {centers,locationCalls};
}
(async()=>{let saved=await scenario({center:[113,22],zoom:12});assert.deepEqual(saved.centers[0],[113,22,12]);assert.equal(saved.locationCalls,0);
 let invalid=await scenario({center:[113,22],zoom:12},{engine:'baidu',center:[999,22],zoom:12});assert.deepEqual(invalid.centers[0],[113,22,12]);assert.equal(invalid.locationCalls,0);
 for(const bad of [{center:[null,22],zoom:12},{center:['',22],zoom:12},{center:[false,22],zoom:12},{center:[113,22],zoom:null}]){bad.engine='baidu';let result=await scenario({center:[113,22],zoom:12},bad);assert.deepEqual(result.centers[0],[113,22,12]);assert.equal(result.locationCalls,0);}
 let other=await scenario({center:[113,22],zoom:12},{engine:'maplibre',center:[1,2],zoom:5});assert.deepEqual(other.centers[0],[113,22,12]);assert.equal(other.locationCalls,0);
 let returned=await scenario({center:[113,22],zoom:12},{engine:'baidu',center:[114,23],zoom:15});assert.deepEqual(returned.centers[0],[114,23,15]);assert.equal(returned.locationCalls,0);
 let missing=await scenario(null);assert.deepEqual(missing.centers[0],[10,20,13]);assert.equal(missing.locationCalls,1);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run([shutil.which("node"), "-e", script], cwd=root, check=True, capture_output=True, text=True, timeout=20)
