// The current map controller, with deterministic API and map stubs.
const fs=require('fs'),vm=require('vm'),assert=require('assert');
function setup(fetchImpl) {
  const elements=new Map(), calls=[];
  function element(){return {textContent:'',hidden:false,disabled:false,children:[],value:'',dataset:{},classList:{add(){},remove(){}},appendChild(n){this.children.push(n)},setAttribute(){},addEventListener(){},querySelectorAll(){return []},focus(){}};}
  let west=119;
  const map={getCenter:()=>({lng:120,lat:30}),getZoom:()=>16,centerAndZoom(){calls.push('jump')},jumpTo(){calls.push('jump')},easeTo(){},setMapType(){}};
  const engine={map,bounds:()=>({west,south:29,east:122,north:32}),invalidate(){},setData:async()=>true,clear(){},clusterZoom:async()=>17,
    clusterLeaves:async()=>[{properties:{asset_id:17},geometry:{coordinates:[120,30]}},{properties:{asset_id:18},geometry:{coordinates:[120,30]}}]};
  const document={readyState:'loading',cookie:'',addEventListener(){},getElementById(id){if(!elements.has(id))elements.set(id,element());return elements.get(id)},
    createElement(){return element()},querySelector(){return element()}};
  const context={URLSearchParams,Promise,Math,JSON,Error,Array,String,Number,Map,Set,document,
    window:{scrollY:0,addEventListener(){},scrollTo(){},requestAnimationFrame(){},AISEARCH_BAIDU:{convertPoints:async points=>points},AISEARCH_MAP_CONFIG:{layerIds:()=>[]}},
    BMap:{Point:function(lng,lat){this.lng=lng;this.lat=lat}},BMAP_NORMAL_MAP:1,BMAP_SATELLITE_MAP:2,BMAP_HYBRID_MAP:3,
    sessionStorage:{getItem(){return null},setItem(){}},location:{search:'',href:''},setTimeout(){return 1},clearTimeout(){},setInterval(){return 1},clearInterval(){},
    fetch(url,options){calls.push(url);return fetchImpl(url,options)}};
  context.AbortController = AbortController; vm.createContext(context);
  let src=fs.readFileSync('src/photo_search/web/map.js','utf8');
  src=src.replace('  if (document.readyState === "loading")',`  renderGrid=function(){}; clearPhotoHover=function(){};
  globalThis.review={refresh,schedule,loadSettingsUi,fallback,loadMore,selectCluster,requestFocusAsset,applyFocusIntent,openAsset,
   initFocus(){focusIntent={assetId:'17',asset:null,version:null,attempts:0};requestFocusAsset(focusIntent)},
   initMap(){map=globalThis.mapStub;engine=globalThis.engineStub;engineName='baidu'},
   initLibre(){map=globalThis.mapStub;engine=globalThis.engineStub;engineName='maplibre'},
   markVersion(v){version=v}, setRuntimeConfig(v){runtimeConfig=v}, state(){return {version,gridAssets,runtimeConfig,clusterPaging}},};
  if (document.readyState === "loading")`);
  context.mapStub=map;context.engineStub=engine;vm.runInContext(src,context);context.review.initMap();
  return {context,calls,elements,setWest(v){west=v}};
}
const flush=async()=>{for(let i=0;i<8;i++)await new Promise(setImmediate)};
const response=x=>({ok:true,json:async()=>x});
const points=v=>({mode:'photos',member_version:v,total:v,features:[]});
const assets=v=>({member_version:v,total:v,assets:[],next_cursor:null,catalog_filter_revision:null,time_rules_version:null});
(async()=>{
 const result={};
 const mixed=setup(url=>Promise.resolve(response(url.includes('/points')?points(1):assets(2))));mixed.context.review.refresh();await flush();
 result.mixed={requests:mixed.calls.length,accepted_version:mixed.context.review.state().version};
 const missing=setup(url=>Promise.resolve(response({member_version:1,total:49,assets:[],next_cursor:url.includes('cursor=')?null:'next'})));
 missing.context.review.fallback(0);await flush();const first=missing.calls.length;missing.context.review.loadMore();await flush();result.missing={requests:first,more_requests:missing.calls.length-first};
 let runtimeCalls=0;const recover=setup(url=>{if(url.endsWith('/provider-runtime')){runtimeCalls++;return Promise.resolve(response({status:'CONFIGURED',ak:'saved-runtime-key'}));}return Promise.resolve(response({status:'CONFIGURED',configured:true,default_layer:'normal'}));});
 recover.context.review.setRuntimeConfig({status:'RUNTIME_UNAVAILABLE'});await recover.context.review.loadSettingsUi();result.runtimeRecovery={runtimeCalls,status:recover.context.review.state().runtimeConfig.status,key:recover.context.review.state().runtimeConfig.ak};
 const identical=setup((url,options)=>Promise.resolve(response(url.endsWith('/assets/location-summaries') ? {member_version:7,assets:JSON.parse(options.body).asset_ids.map(id=>({asset_id:id,current_location:null,location_count:0}))} : assets(7))));identical.context.review.initLibre();identical.context.review.markVersion(7);identical.context.review.selectCluster(1,[120,30],2);await flush();
 const members=identical.context.review.state().gridAssets.map(x=>x.asset_id);let hrefs=[];for(const id of members){identical.context.review.openAsset(id);hrefs.push(identical.context.location.href)}
 result.identical={leaves_calls:members.length?1:0,members:members.length,detailHrefs:hrefs};
 const pending=[];const race=setup(url=>new Promise(resolve=>pending.push({url,resolve})));race.context.review.refresh();race.setWest(120);race.context.review.schedule();race.context.review.refresh();
 for(const p of pending.filter(x=>x.url.includes('west=120')))p.resolve(response(p.url.includes('/points')?points(2):assets(2)));await flush();
 for(const p of pending.filter(x=>x.url.includes('west=119')))p.resolve(response(p.url.includes('/points')?points(1):assets(1)));await flush();
 result.race={version:race.context.review.state().version,title:race.elements.get('grid-title').textContent};
 process.stdout.write(JSON.stringify(result));
})().catch(e=>{console.error(e);process.exitCode=1});
