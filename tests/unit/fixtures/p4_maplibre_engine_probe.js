const fs = require('fs'), vm = require('vm'), assert = require('assert');
const events = {}, sources = {}, layers = {}, images = new Map();
let selected = 0, clustered = 0, badgeOnly = false, imageRequests = [], removed = false, renderedId = 4, timers = [], filterCalls = 0;
class FakeMap {
  addControl() {} on(name, fn) { events[name] = fn; }
  getBounds() { return {getWest:()=>170,getEast:()=>190,getSouth:()=>-20,getNorth:()=>30}; }
  getLayer(id) { return layers[id]; } setFilter(id,filter) { filterCalls++; layers[id].filter=filter; } addLayer(x) { layers[x.id] = x; } removeLayer(id) { delete layers[id]; }
  getSource(id) { return sources[id]; } addSource(id, data) { sources[id] = {data, setData(x){this.data=x;}, getClusterLeaves(){}, getClusterExpansionZoom(){}}; }
  removeSource(id) { delete sources[id]; } hasImage(id) { return images.has(id); } addImage(id, x) { images.set(id,x); } removeImage(id) { images.delete(id); }
  queryRenderedFeatures(point,options) { if(options) assert(options.layers.includes("photo-count") && options.layers.includes("photo-image") && options.layers.includes("photo-video"),"badges and thumbnail are clickable"); if(options && badgeOnly) return [{properties:{cluster:true,cluster_id:7,point_count:9},geometry:{coordinates:[1,2]}}]; return [{properties:{asset_id:renderedId,cover_asset_id:renderedId},geometry:{coordinates:[1,2]}}]; }
  remove() { removed=true; }
}
class FakeImage { constructor(){this.naturalWidth=48;this.naturalHeight=48;} set src(x) { this.url=x; if(x) imageRequests.push(this); } }
const ctx={window:{setTimeout:fn=>{timers.push(fn);return timers.length},clearTimeout(id){timers[id-1]=null},maplibregl:{Map:FakeMap,NavigationControl:class{}},AISEARCH_MAP_CONFIG:{buildStyle:()=>({})}},Image:FakeImage,document:{createElement:()=>({getContext:()=>({drawImage(){},getImageData(){return {}},beginPath(){},roundRect(){},fill(){},fillText(){},moveTo(){},lineTo(){},closePath(){},save(){},clip(){},restore(){},stroke(){}})})},Set,Map,Promise,console};
vm.runInNewContext(fs.readFileSync('src/photo_search/web/maplibre-map-engine.js','utf8'),ctx);
(async()=>{
 const engine=ctx.window.AISEARCH_MAPLIBRE_ENGINE.create('map',{center:[0,0],zoom:3,key:'x',layer:'vector',onSelect(){selected++},onCluster(id,_coord,count){assert.equal(id,7);assert.equal(count,9);clustered++}});
 assert.deepStrictEqual(JSON.parse(JSON.stringify(engine.bounds())),{west:170,south:-20,east:-170,north:30});
 const features=Array.from({length:200},(_,i)=>({type:'Feature',geometry:{type:'Point',coordinates:[1,2]},properties:{asset_id:i+1,cover_asset_id:i+1,...(i===0?{cover_video_asset_id:1}:{})}}));
 await engine.setData({type:'FeatureCollection',mode:'photos',features}); assert.strictEqual(imageRequests.length,4); assert.strictEqual(sources.photos.data.cluster,true); assert.equal(sources.photos.data.clusterRadius,40); assert.equal(sources.photos.data.maxzoom,20); assert.equal(sources.photos.data.clusterMaxZoom,19); assert.equal(sources.photos.data.clusterProperties.cover_video_asset_id[0],"min"); assert.equal(layers["photo-image"].layout["icon-size"],40/48); assert(layers["photo-video"],"video cover has a separate corner icon layer");
 events.click({point:{}}); assert.strictEqual(selected,1);
 events.styleimagemissing({id:'map-count-9'}); assert(images.has('map-count-9'),'cluster count badge is rendered without remote glyphs'); events.styleimagemissing({id:'map-video-icon'}); assert(images.has('map-video-icon'),'video marker icon is drawn locally'); badgeOnly=true; events.click({point:{}}); assert.equal(clustered,1,'badge-only hit opens its cluster'); badgeOnly=false;
 imageRequests[0].onload(); timers.filter(Boolean).forEach(fn=>fn()); timers=[];
 assert.deepStrictEqual(JSON.parse(JSON.stringify(layers['photo-image'].filter))[2][1],['1'],'loaded images become visible');
 renderedId=1; events.idle(); timers.filter(Boolean).forEach(fn=>fn()); timers=[];
 const stableCalls=filterCalls; events.idle(); timers.filter(Boolean).forEach(fn=>fn()); timers=[];
 assert.strictEqual(filterCalls,stableCalls,'idle with unchanged images does not trigger perpetual repaint');
 renderedId=199;events.idle();assert(imageRequests.some(i=>i.__asset==='199'),'visible thumbnail is prioritized beyond the first 128');
 assert(imageRequests.filter(i=>i.__asset!=='199').every(i=>i.onload===null),'obsolete thumbnail requests are cancelled');
 engine.invalidate(); events.click({point:{}}); assert.strictEqual(selected,1); assert(imageRequests.every(i=>i.onload===null));
 await assert.rejects(engine.setData({mode:'grid',features:Array(1001).fill(features[0])}));
 engine.destroy(); assert(removed); process.stdout.write('ok');
})().catch(e=>{console.error(e);process.exit(1)});
