from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def test_candidate_bounds_and_stale_layer_updates() -> None:
    node = shutil.which("node")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
let pending=[], layer, selected;
function PointLayer(opts){this.opts=opts;this.clearData=()=>{this.data=null};this.setData=x=>{this.data=x};
  this.addEventListener=(name,fn)=>{this.click=fn};layer=this;}
function FakeMap(){this.addLayer=()=>{};this.getBounds=()=>({getSouthWest:()=>({lng:179.8,lat:10}),getNorthEast:()=>({lng:-179.8,lat:20})})}
const w={BMap:{Map:FakeMap,PointLayer},setTimeout:fn=>fn(),AISEARCH_BAIDU:{convertPoints:(p,valid)=>new Promise(resolve=>pending.push({p,valid,resolve}))}};
const c={window:w,Map,Number,Math,Promise,document:{createElement:()=>({getContext:()=>({beginPath(){},arc(){},fill(){},stroke(){},fillText(){}})})}};vm.createContext(c);
vm.runInContext(fs.readFileSync('src/photo_search/web/baidu-map-engine.js','utf8'),c);
(async()=>{let e=w.AISEARCH_BAIDU_ENGINE.create('map',p=>selected=p);
  let b=e.bounds(); assert(b.west>179 && b.east< -179 && b.south===9.9 && b.north===20.1);
  let two=layer.opts.icon({asset_count:2}), ten=layer.opts.icon({asset_count:10});
  assert.equal(two.id,'map-count-2'); assert.equal(ten.id,'map-count-10'); assert.notEqual(two.id,ten.id);
  assert.strictEqual(two,layer.opts.icon({asset_count:2}));
  let feature=id=>({type:'Feature',geometry:{type:'Point',coordinates:[1,2]},properties:{asset_id:id}});
  let initial=e.setData({features:[feature(9)]}); pending[0].resolve([[1,2]]); await initial; pending=[];
  let first=e.setData({features:[feature(1)]});
  assert.strictEqual(layer.data.features[0].properties.asset_id,9);
  layer.click({value:{properties:{asset_id:9}}}); assert.strictEqual(selected,undefined);
  let second=e.setData({features:[feature(2)]});
  assert(!pending[0].valid() && pending[1].valid()); pending[1].resolve([[1,2]]); assert(await second);
  pending[0].resolve([[1,2]]); assert.strictEqual(await first,false);
  assert.strictEqual(layer.data.features[0].properties.asset_id,2); layer.click({value:{properties:layer.data.features[0].properties}});
  assert.strictEqual(selected.asset_id,2); e.clear(); assert.strictEqual(layer.data,null);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run([node, "-e", script], cwd=root, check=True, capture_output=True, text=True, timeout=20)


def test_deep_link_refreshes_list_after_recentering() -> None:
    node = shutil.which("node")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
let source=fs.readFileSync('src/photo_search/web/map.js','utf8');
source=source.slice(0,source.lastIndexOf('})();')) +
 ';globalThis.probe={applyFocusIntent,setState(m,i,v){map=m;focusIntent=i;version=v;},setSchedule(fn){schedule=fn}};' +
 source.slice(source.lastIndexOf('})();'));
const c={AbortController,window:{addEventListener(){},AISEARCH_BAIDU:{convertPoints:async points=>points}},document:{readyState:'loading',addEventListener(){}},BMap:{Point:class{constructor(lng,lat){this.lng=lng;this.lat=lat;}}}};
vm.createContext(c);vm.runInContext(source,c);
let center,refreshes=0;c.probe.setSchedule(()=>refreshes++);
c.probe.setState({centerAndZoom:(p,z)=>{center=[p.lng,p.lat,z]}},{version:7,asset:{longitude:0,latitude:0}},7);
c.probe.applyFocusIntent();setImmediate(()=>{assert.deepStrictEqual(center,[0,0,14]);assert.equal(refreshes,1);});
"""
    subprocess.run([node, "-e", script], cwd=root, check=True, capture_output=True, text=True, timeout=20)


def test_baidu_direct_bounds_require_unrotated_matching_projection() -> None:
    node = shutil.which("node")
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const w={BMap:{Point:class{constructor(lng,lat){this.lng=lng;this.lat=lat}}}};
const c={window:w,Map,Number,Math,Promise};vm.createContext(c);
let source=fs.readFileSync('src/photo_search/web/baidu-map-engine.js','utf8');
source=source.replace('Object.freeze({ create: create, candidateBounds: candidateBounds })',
                      'Object.freeze({ create: create, candidateBounds: candidateBounds, directBounds: directBounds })');
vm.runInContext(source,c);
let heading=0,broken=false;const map={getBounds:()=>({getSouthWest:()=>({lng:116,lat:39}),getNorthEast:()=>({lng:117,lat:40})}),
getSize:()=>({width:800,height:400}),getHeading:()=>heading,getTilt:()=>0,
pointToPixel:p=>({x:(p.lng-116)*800+(broken?5:0),y:(40-p.lat)*400})};
assert.equal(w.AISEARCH_BAIDU_ENGINE.directBounds(map).coordinate_mode,'baidu');
heading=1;assert.equal(w.AISEARCH_BAIDU_ENGINE.directBounds(map),null);
heading=0;broken=true;assert.equal(w.AISEARCH_BAIDU_ENGINE.directBounds(map),null);
"""
    subprocess.run([node, "-e", script], check=True, capture_output=True, text=True, timeout=20)

def test_baidu_screen_clusters_merge_across_cells_without_chaining() -> None:
    node = shutil.which("node")
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const w={BMap:{Point:class{constructor(lng,lat){this.lng=lng;this.lat=lat}}}};
const c={window:w,Map,Number,Math,Promise};vm.createContext(c);
let code=fs.readFileSync('src/photo_search/web/baidu-map-engine.js','utf8');
code=code.replace('Object.freeze({ create: create, candidateBounds: candidateBounds })',
                  'Object.freeze({ create: create, candidateBounds: candidateBounds, mergeScreenCells: mergeScreenCells })');
vm.runInContext(code,c);
const map={getBounds:()=>({getSouthWest:()=>({lng:116,lat:39}),getNorthEast:()=>({lng:117,lat:40})}),getSize:()=>({width:300,height:200}),pointToPixel:p=>({x:(p.lng-116)*300,y:(40-p.lat)*200})};
const f=(id,x,count,cover)=>({type:'Feature',geometry:{type:'Point',coordinates:[116+x/300,39.75]},properties:{cell_id:id,grid_zoom:4,asset_count:count,cover_asset_id:cover}});
const result=w.AISEARCH_BAIDU_ENGINE.mergeScreenCells(map,[f('w:1:1',40,2,9),f('w:2:1',74,1,3),f('w:3:1',108,1,7)]);
assert.equal(result.length,2,'near anchors merge but do not chain');
assert.deepStrictEqual(Array.from(result[0].properties.cell_ids),['w:1:1','w:2:1']);
assert.equal(result[0].properties.asset_count,3);assert.equal(result[0].properties.cover_asset_id,3);
assert(!('cell_id' in result[0].properties));assert.equal(result[1].properties.cell_id,'w:3:1');
"""
    subprocess.run([node, "-e", script], check=True, capture_output=True, text=True, timeout=20)

def test_baidu_group_click_preserves_cell_members_with_sdk_properties() -> None:
    node = shutil.which("node")
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');let layer, selected;
class Point {constructor(lng,lat){this.lng=lng;this.lat=lat}}
class FakeMap {addLayer(){} getBounds(){return {getSouthWest:()=>({lng:116,lat:39}),getNorthEast:()=>({lng:117,lat:40})}} getSize(){return {width:300,height:200}} pointToPixel(p){return {x:(p.lng-116)*300,y:(40-p.lat)*200}}}
class PointLayer {constructor(){layer=this} addEventListener(_n,fn){this.click=fn} setData(x){this.data=x} clearData(){}}
const w={BMap:{Map:FakeMap,PointLayer,Point},setTimeout:fn=>fn(),AISEARCH_BAIDU:{convertPoints(){throw Error('unexpected conversion')}}};
const c={window:w,Map,Set,Number,Math,Promise,document:{createElement:()=>({getContext:()=>({})})}};
vm.createContext(c);vm.runInContext(fs.readFileSync('src/photo_search/web/baidu-map-engine.js','utf8'),c);
const f=(id,x,cover)=>({type:'Feature',geometry:{type:'Point',coordinates:[116+x/300,39.75]},properties:{cell_id:id,grid_zoom:4,asset_count:1,cover_asset_id:cover,baidu_candidate:[116+x/300,39.75]}});
(async()=>{const e=w.AISEARCH_BAIDU_ENGINE.create('map',p=>selected=p);await e.setData({features:[f('w:1:1',40,9),f('w:2:1',74,3)],member_version:1});
assert.equal(layer.data.features.length,1);const props=layer.data.features[0].properties;assert(!('cell_ids' in props));layer.click({value:{properties:props}});assert.deepStrictEqual(Array.from(selected.cell_ids),['w:1:1','w:2:1']);assert.equal(selected.asset_count,2);console.log('ok')})().catch(e=>{console.error(e);process.exitCode=1});
"""
    result = subprocess.run([node, "-e", script], check=True, capture_output=True, text=True, timeout=20)
    assert result.stdout.strip() == "ok"
