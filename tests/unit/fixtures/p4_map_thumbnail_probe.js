const fs = require('fs'), vm = require('vm'), assert = require('assert');
let layer, calls = 0, images = [], frames = [], selected, rejectSetData = false, failDrawCount = 0, deferIcons = false;
class FakeImage { constructor() { this.naturalWidth=40; this.naturalHeight=30; images.push(this); } set src(value) { this.url=value; } }
function PointLayer(opts) { this.opts=opts; this.setData=d=>{if(rejectSetData) throw new Error("SDK error"); this.data=d;this.draws=(this.draws||0)+1; this.lastIcons=deferIcons ? [] : d.features.map(f=>opts.icon(f.properties).id)}; this.clearData=()=>{this.data=null}; this.addEventListener=(n,f)=>{this.click=f}; layer=this; }
let destroyed=0; function FakeMap() { this.addLayer=()=>{}; this.destroy=()=>destroyed++; }
const ops=[];
function context() { return {beginPath(){},arc(){},fill(){},stroke(){},fillText(t){ops.push(['text',t])},moveTo(){ops.push(['video-triangle'])},lineTo(){},closePath(){},save(){},restore(){},roundRect(){},clip(){},drawImage(i){if(failDrawCount>0){failDrawCount--;throw new Error('draw failure')} ops.push(['image',i.url])},measureText(t){return {width:t.length*7}}}; }
const w={BMap:{Map:FakeMap,PointLayer},setTimeout:(f,ms)=>{assert.equal(ms,250);frames.push(f)},AISEARCH_BAIDU:{convertPoints:p=>{calls++;return Promise.resolve(p)}}};
const c={window:w,Image:FakeImage,Map,Set,Number,Math,Promise,JSON,document:{createElement:()=>({getContext:context})}};
vm.createContext(c); vm.runInContext(fs.readFileSync('src/photo_search/web/baidu-map-engine.js','utf8'),c);
const f=(id,count=1)=>({type:'Feature',geometry:{type:'Point',coordinates:[id,0]},properties:{cover_asset_id:id,asset_count:count,cell_id:'cell'}});
(async()=>{
 const e=w.AISEARCH_BAIDU_ENGINE.create('map',p=>selected=p);
 assert.equal(layer.opts.renderStage,'poi'); assert.deepStrictEqual(Array.from(layer.opts.iconSize),[40,40]);
 await e.setData({member_version:1,features:Array.from({length:60},(_,i)=>{const feature=f(i+1,2);if(i===0)feature.properties.cover_video_asset_id=1;return feature})});
 assert.equal(calls,1); assert.equal(images.length,4); assert.equal(layer.data.features.length,0);
 while(images.some(i=>i.onload)) { const i=images.find(x=>x.onload); i.onload(); }
 assert.equal(images.length,60); assert.equal(frames.length,1); frames.shift()(); assert.equal(calls,1); assert.equal(layer.draws,2);
 const icon1=layer.opts.icon(f(1,2).properties),icon2=layer.opts.icon(f(2,2).properties);
 assert.notEqual(icon1.id,icon2.id);
 await e.setData({member_version:1,features:[f(1,2)]});
 assert.equal(layer.lastIcons[0],icon1.id); assert.equal(images.length,60);
 assert(ops.some(x=>x[0]==='text'&&x[1]==='2'));
 assert(ops.some(x=>x[0]==='video-triangle'),'video marker icon is drawn over its cover without replacing the count');
 layer.click({value:{properties:layer.data.features[0].properties}}); assert.equal(selected.cell_id,'cell');
 await e.setData({member_version:2,features:[f(1,2),f(99)]}); assert.equal(images.length,62);
 assert.equal(layer.data.features.length,0);
 const old=images[60]; await e.setData({member_version:3,features:[f(100)]});
 old.onload(); while(frames.length) frames.shift()(); assert.equal(layer.data.features.length,0);
 let current=images.find(i=>i.url.endsWith('/100/thumbnail')); current.onerror();
 assert.equal(layer.opts.icon(f(100).properties).id,'map-count-1');
 const afterFailure=images.length; while(frames.length) frames.shift()();
 assert.equal(images.length,afterFailure, 'failure must not retry within the same view');
 await e.setData({member_version:3,features:[f(100)]});
 assert.equal(images.length,afterFailure+1, 'a later view may recover from a transient failure');
 images[images.length-1].onload();
 while(frames.length) frames.shift()();
 assert(layer.opts.icon(f(100).properties).id.startsWith('map-photo-'));
 e.clear(); assert.equal(layer.data,null); assert.equal(calls,5);
 while(images.some(i=>i.onload)) images.find(i=>i.onload).onload();
 for (let page=0; page<3; page++) {
   await e.setData({member_version:4,features:Array.from({length:48},(_,i)=>f(1000+page*48+i))});
   while(images.some(i=>i.onload)) {
     assert(images.filter(i=>i.onload).length<=4);
     images.find(i=>i.onload).onload();
   }
   while(frames.length) frames.shift()();
 }
 await e.setData({member_version:6,features:Array.from({length:150},(_,i)=>f(3000+i))});
 while(images.some(i=>i.onload)) images.find(i=>i.onload).onload();
 while(frames.length) frames.shift()();
 assert(layer.opts.icon(f(3000).properties).id.startsWith('map-photo-'), 'icons survive image LRU eviction');
 assert(layer.opts.icon(f(3149).properties).id.startsWith('map-photo-'));
 const before=images.length;
 await e.setData({member_version:4,features:[f(1000),f(1001)]});
 assert.equal(images.length,before+2, 'oldest of more than 128 images must be evicted');
 images[before].onload(); while(frames.length) frames.shift()();
 images[before+1].onload();
 rejectSetData=true; while(frames.length) frames.shift()();
 selected=undefined; layer.click({value:{properties:layer.data.features[0].properties}}); assert.equal(selected.cover_asset_id,1000);
 const previousProperties=layer.data.features[0].properties;
 await assert.rejects(e.setData({member_version:5,features:[f(2000)]}), /SDK error/);
 selected=undefined; layer.click({value:{properties:previousProperties}}); assert.equal(selected,undefined);
 rejectSetData=false;
 await e.setData({member_version:7,features:Array.from({length:8},(_,i)=>f(5000+i))});
 selected=undefined; layer.click({value:{properties:previousProperties}}); assert.equal(selected,undefined, 'late old SDK pick is rejected after new view commits');
 failDrawCount=4;
 const beforeDrawFailure=images.length;
 for(let i=0;i<4;i++) images.find(x=>x.onload).onload();
 assert.equal(images.length,beforeDrawFailure+4, 'draw failures must not stall queued images');
 while(images.some(i=>i.onload)) images.find(i=>i.onload).onload();
 assert.equal(layer.opts.icon(f(5007).properties).id.startsWith('map-photo-'),true);
 e.clear();
 await e.setData({member_version:8,features:Array.from({length:8},(_,i)=>f(6000+i))});
 const active=images.filter(i=>i.onload);assert.equal(active.length,4);
 const staleCallback=active[0].onload;e.destroy();assert.equal(destroyed,1);
 assert(active.every(i=>i.onload===null && i.onerror===null && i.url===''),'destroy cancels in-flight thumbnail requests');
 staleCallback();assert.equal(images.filter(i=>i.onload).length,0,'late callback cannot restart queue');
})().catch(e=>{console.error(e);process.exitCode=1});
