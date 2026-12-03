const fs = require("fs"), vm = require("vm"), assert = require("assert");
let layer, requests = [];
function Map() { this.addLayer = () => {}; }
function PointLayer() { layer=this; this.addEventListener=()=>{}; this.setData=value=>{this.data=value}; this.clearData=()=>{}; }
const window = {BMap:{Map,PointLayer}, setTimeout:()=>{}, AISEARCH_BAIDU:{convertPoints:points=>{
  requests.push(points); return Promise.resolve(points.map(p=>[p[0]+1,p[1]+1]));
}}};
const context={window,Map:global.Map,Set,Number,Math,Promise,JSON,document:{}};
vm.createContext(context); vm.runInContext(fs.readFileSync("src/photo_search/web/baidu-map-engine.js","utf8"),context);
const feature=(source, candidate)=>({type:"Feature",geometry:{type:"Point",coordinates:source},properties:candidate ? {baidu_candidate:candidate} : {}});
(async()=>{
  const engine=window.AISEARCH_BAIDU_ENGINE.create("map",()=>{});
  await engine.setData({features:[feature([1,2],[10,20]),feature([3,4],[30,40])]});
  assert.equal(requests.length,0);
  assert.deepStrictEqual(Array.from(layer.data.features[0].geometry.coordinates),[10,20]);
  await engine.setData({features:[feature([1,2],[10,20]),feature([3,4])]});
  assert.equal(requests.length,1); assert.equal(requests[0].length,1);
  assert.deepStrictEqual(Array.from(layer.data.features[0].geometry.coordinates),[10,20]);
  assert.deepStrictEqual(Array.from(layer.data.features[1].geometry.coordinates),[4,5]);
})().catch(error=>{console.error(error);process.exitCode=1});
