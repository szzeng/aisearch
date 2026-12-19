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
 ctx.testSelect.selectPhoto({asset_id:1,longitude:110,latitude:20},true);
 ctx.testSelect.selectPhoto({asset_id:2,longitude:111,latitude:21},true);
 await new Promise(setImmediate);
 assert.equal(ctx.testSelect.state().asset_id,2); assert.equal(markers.length,1); assert.equal(markers[0].point.lng,111); assert.equal(moves.length,1); assert.equal(pending.length,0,"WGS84 marker input must not be explicitly converted");
 ctx.testSelect.selectPhoto({asset_id:3,longitude:3,latitude:4},false); assert.equal(markers[0].visible,false);
 await new Promise(setImmediate);
 assert.equal(markers.length,1); assert.equal(markers[0].point.lng,3); assert.equal(markers[0].visible,true); assert.equal(moves.length,1);
 ctx.testSelect.selectPhoto({asset_id:4,longitude:150,latitude:50},true); ctx.testSelect.drag(); await new Promise(setImmediate);
 assert.equal(markers[0].point.lng,150); assert.equal(moves.length,1, "drag must cancel a pending camera move");
})().catch(e=>{console.error(e);process.exitCode=1});
