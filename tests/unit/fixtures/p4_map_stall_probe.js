const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const source=fs.readFileSync('src/photo_search/web/map.js','utf8');
const pause=ms=>new Promise(r=>setTimeout(r,ms));
const flush=async()=>{for(let i=0;i<8;i++) await new Promise(setImmediate)};
function setup() {
 const nodes=new Map(), requests=[], listeners={};
 function el(){return {textContent:'',hidden:false,disabled:false,children:[],classList:{add(){},remove(){}},appendChild(x){this.children.push(x)},addEventListener(n,f){this[n]=f},querySelectorAll(){return []}}}
 const document={cookie:'',readyState:'loading',addEventListener(){},getElementById(id){if(!nodes.has(id))nodes.set(id,el());return nodes.get(id)},createElement:el,querySelector(){return null}};
 let west=1, applied=0;
 const map={getZoom:()=>5};
 const engine={bounds:()=>({west,south:2,east:3,north:4}),invalidate(){},setData(){applied++;return Promise.resolve(true)}};
 const c={document,URLSearchParams,AbortController,Promise,Map,Set,Math,Number,Date,Error,setTimeout,clearTimeout,setInterval,clearInterval,
  window:{addEventListener(name,fn){listeners[name]=fn},scrollTo(){},requestAnimationFrame(){},navigator:{}},
  fetch(url,options){return new Promise((resolve,reject)=>{const item={url,options,resolve:body=>resolve({ok:true,json:async()=>body}),fail:(status,detail)=>resolve({ok:false,status,json:async()=>({detail})}),reject};requests.push(item); options.signal.addEventListener('abort',()=>{item.aborted=true;reject(Object.assign(new Error('abort'),{name:'AbortError'}))},{once:true})})}};
 let code=source.replace('  if (document.readyState === "loading")',`  renderGrid=function(){};clearPhotoHover=function(){};
 globalThis.probe={init(){engine=globalThis.eng;map=globalThis.m;engineName='maplibre';MAP_REQUEST_MS=40;MAP_CYCLE_MS=95;MAP_SLOW_MS=10},refresh,openCell,
 state(){return {assets:gridAssets,version,pointSnapshot,gridScope,sequence}}, setBudget(request,cycle){MAP_REQUEST_MS=request;MAP_CYCLE_MS=cycle}, stallEngine(){engine.setData=()=>new Promise(()=>{})}, baidu(){engineName='baidu';engine.directBounds=()=>({west:1,south:2,east:3,north:4,coordinate_mode:'baidu'})}, hide(){globalThis.pagehide()}, setWest(v){globalThis.changeWest(v)}};
 if (document.readyState === "loading")`);
 c.eng=engine;c.m=map;c.pagehide=()=>listeners.pagehide();c.changeWest=v=>west=v;vm.createContext(c);vm.runInContext(code,c);c.probe.init();
 return {c,requests,nodes,applied:()=>applied};
}
const assets=(v,id)=>({member_version:v,total:1,assets:[{asset_id:id}],next_cursor:null});
const points=v=>({member_version:v,total:1,features:[],mode:'grid'});
const take=(r,path)=>{const i=r.findIndex(x=>x.url.includes(path));assert(i>=0,`missing ${path}`);return r.splice(i,1)[0]};
(async()=>{
 let x=setup(); x.c.probe.refresh(); x.c.probe.refresh(); assert.equal(x.requests.length,2,'identical in-flight refresh is reused'); assert(x.requests[0].url.includes('/assets?')); let a=take(x.requests,'/assets?'),p=take(x.requests,'/points?');
 a.resolve(assets(1,11)); await flush(); assert.equal(x.c.probe.state().assets[0].asset_id,11,'list displays before points');
 p.reject(new Error('offline'));await flush();assert.equal(x.c.probe.state().assets[0].asset_id,11);assert.match(x.nodes.get('notice').textContent,/地图点读取失败/);
 x=setup();x.c.probe.refresh(); a=take(x.requests,'/assets?');p=take(x.requests,'/points?');await pause(55);await flush();assert(a.aborted&&p.aborted,'timeouts abort both network reads');assert.match(x.nodes.get('grid-title').textContent,/超时/);assert(x.nodes.get('notice').children.length,'manual retry is present');
 x=setup();x.c.probe.refresh();a=take(x.requests,'/assets?');p=take(x.requests,'/points?');x.c.probe.setWest(2);x.c.probe.refresh();assert(a.aborted&&p.aborted,'new viewport cancels prior reads');let a2=take(x.requests,'/assets?'),p2=take(x.requests,'/points?');a2.resolve(assets(2,22));p2.resolve(points(2));await flush();assert.equal(x.c.probe.state().assets[0].asset_id,22);assert.equal(x.c.probe.state().version,2);
 x=setup();x.c.probe.refresh();for(let v=1;v<=3;v++){a=take(x.requests,'/assets?');p=take(x.requests,'/points?');a.resolve(assets(v,v));p.resolve(points(v+1));await flush();}assert.equal(x.requests.length,0,'mismatches do not retry forever');assert.equal(x.applied(),0,'mismatched points are never selectable');assert.equal(x.c.probe.state().gridScope,null);assert.match(x.nodes.get('notice').textContent,/版本不一致/);
 x=setup();x.c.probe.setBudget(90,50);let started=Date.now();x.c.probe.refresh();a=take(x.requests,'/assets?');p=take(x.requests,'/points?');await pause(30);a.resolve(assets(1,1));p.resolve(points(2));await flush();a=take(x.requests,'/assets?');p=take(x.requests,'/points?');await pause(35);await flush();assert(a.aborted&&p.aborted,'retry uses remaining cycle budget');assert(Date.now()-started<100);assert.match(x.nodes.get('grid-title').textContent,/超时/);
 x=setup();x.c.probe.baidu();x.c.probe.refresh();a=take(x.requests,'/assets?');p=take(x.requests,'/points?');a.reject(Object.assign(new Error('coordinates'),{status:409}));await flush();assert(p.aborted);assert.equal(x.requests.length,0,'ordinary failure does not change coordinate scope');
 x=setup();x.c.probe.baidu();x.c.probe.refresh();a=take(x.requests,'/assets?');p=take(x.requests,'/points?');a.fail(409,'baidu coordinates incomplete');await flush();assert(p.aborted);a=take(x.requests,'/assets?');p=take(x.requests,'/points?');assert(!a.url.includes('coordinate_mode=baidu'),'fallback switches to candidate bounds');a.resolve(assets(1,77));p.resolve(points(1));await flush();assert.equal(x.c.probe.state().assets[0].asset_id,77);assert.match(x.nodes.get('notice').textContent,/候选照片/);
 x=setup();x.c.probe.baidu();x.c.probe.refresh();a=take(x.requests,'/assets?');p=take(x.requests,'/points?');a.resolve({member_version:1,coordinate_mode:'baidu',baidu_coordinate_revision:3,total:1,assets:[{asset_id:5}]});p.resolve({member_version:1,coordinate_mode:'baidu',baidu_coordinate_revision:4,total:1,features:[],mode:'grid'});await flush();assert.equal(x.applied(),0,'different Baidu revisions never mix');a=take(x.requests,'/assets?');p=take(x.requests,'/points?');a.resolve({member_version:1,coordinate_mode:'baidu',baidu_coordinate_revision:4,total:1,assets:[{asset_id:6}]});p.resolve({member_version:1,coordinate_mode:'baidu',baidu_coordinate_revision:4,total:1,features:[],mode:'grid'});await flush();assert.equal(x.c.probe.state().assets[0].asset_id,6);
 x=setup();x.c.probe.stallEngine();x.c.probe.refresh();a=take(x.requests,'/assets?');p=take(x.requests,'/points?');a.resolve(assets(3,33));p.resolve(points(3));await pause(55);await flush();assert.equal(x.c.probe.state().assets[0].asset_id,33);assert.match(x.nodes.get('notice').textContent,/地图点暂时无法显示/,'stalled SDK leaves the list usable');
 x=setup();x.c.probe.refresh();a=take(x.requests,'/assets?');p=take(x.requests,'/points?');x.c.probe.hide();assert(a.aborted&&p.aborted,'pagehide cancels pending reads');await flush();
 process.stdout.write('ok');
})().catch(e=>{console.error(e);process.exitCode=1});
