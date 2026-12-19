const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
const pending = [], markers = [], moves = [], tiles = [];
class Marker { constructor(point) { this.point=point; this.visible=false; markers.push(this); } setPosition(p){this.point=p;} show(){this.visible=true;} hide(){this.visible=false;} }
const map={addOverlay(){}, getBounds(){return {containsPoint:p=>p.lng<100};}, panTo(p){moves.push(p);}};
const box={querySelectorAll(){return tiles;}};
const document={readyState:'loading',addEventListener(){},getElementById(){return box;},querySelector(){return null;},createElement(){return {style:{}};}};
const window={AISEARCH_BAIDU:{convertPoints(points){return new Promise(resolve=>pending.push({points,resolve}));}},addEventListener(){}};
const ctx={window,document,URLSearchParams,Promise,Map,Set,Number,Array,String,Math,JSON,Error,BMap:{Marker,Point:class {constructor(lng,lat){this.lng=lng;this.lat=lat;}}},setTimeout,clearTimeout,AbortController};
vm.createContext(ctx);
let source=fs.readFileSync('src/photo_search/web/map.js','utf8');
source=source.replace('  if (document.readyState === "loading")','  globalThis.testSelect={selectPhoto, setMap(value){map=value;engineName="baidu";}, drag(){mapDragGeneration++;}, state(){return selectedAsset;}};\n  if (document.readyState === "loading")');
vm.runInContext(source,ctx);ctx.testSelect.setMap(map);
(async()=>{
 ctx.testSelect.selectPhoto({asset_id:1,longitude:1,latitude:2},true);
 ctx.testSelect.selectPhoto({asset_id:2,longitude:1,latitude:2},true);
 pending[1].resolve([[110,20]]); await new Promise(setImmediate);
 pending[0].resolve([[20,20]]); await new Promise(setImmediate);
 assert.equal(ctx.testSelect.state().asset_id,2); assert.equal(markers.length,1); assert.equal(markers[0].point.lng,110); assert.equal(moves.length,1);
 ctx.testSelect.selectPhoto({asset_id:3,longitude:3,latitude:4},false); assert.equal(markers[0].visible,false);
 pending[2].resolve([[30,40]]); await new Promise(setImmediate);
 assert.equal(markers.length,1); assert.equal(markers[0].point.lng,30); assert.equal(markers[0].visible,true); assert.equal(moves.length,1);
 ctx.testSelect.selectPhoto({asset_id:4,longitude:4,latitude:5},true); ctx.testSelect.drag(); pending[3].resolve([[150,50]]); await new Promise(setImmediate);
 assert.equal(markers[0].point.lng,150); assert.equal(moves.length,1, "drag must cancel a pending camera move");
})().catch(e=>{console.error(e);process.exitCode=1});
