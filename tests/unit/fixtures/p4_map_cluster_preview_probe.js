const fs=require('fs'),vm=require('vm'),assert=require('assert');
let nodes={},pending=[], viewers=[];
function el(id){return nodes[id] ||= {textContent:'',hidden:false,disabled:false,children:[],appendChild(x){this.children.push(x)},setAttribute(){},querySelectorAll(){return []}}}
const w={AIPhotoInfo:{open(id,options){const handle={dialog:{open:true},assetId:String(id),setAsset(id){this.assetId=String(id);options.onAssetChange(this.assetId,this)},setPosition(t){this.position=t},setNavigationEnabled(p,n){this.prev=p;this.next=n},setNote(t){this.note=t},close(){this.dialog.open=false;options.onClose()}};viewers.push({handle,options});options.onAssetChange(String(id),handle);return handle;},navigateToDetails(){}}};
const c={window:w,document:{readyState:'loading',addEventListener(){},getElementById:el,createElement:()=>({appendChild(){},setAttribute(){},className:'',dataset:{}})}, URLSearchParams,Promise,Number,Math,Map,location:{href:''},fetch:url=>new Promise((resolve,reject)=>pending.push({url,resolve,reject}))};
let code=fs.readFileSync('src/photo_search/web/map.js','utf8').replace('  if (document.readyState === "loading")','  globalThis.probe={openCell,openAsset,loadMore,restoreWithNewOrder(){cellPaging=null;orderMode="asset_id_desc";sequence++;restoreState={version:9,bbox:bbox,order:"capture_time_desc",assets:[{asset_id:777}],cursor:"old"};return fetchSnapshot(sequence,bbox,0)},setOrderOnly(order){orderMode=order},getAssets(){return gridAssets.map(x=>x.asset_id)},setState(){bbox={west:1,south:2,east:3,north:4};sequence=7;version=9;},setNearby(order){cellPaging=null;clusterPaging=null;orderMode=order;sequence++;drawGrid({total:49,assets:Array.from({length:48},(_,i)=>({asset_id:200+i})),next_cursor:"near"},true);}};\n  if (document.readyState === "loading")');
vm.createContext(c);vm.runInContext(code,c);
const flush=()=>new Promise(setImmediate), tick=async()=>{for(let i=0;i<5;i++)await flush()},respond=(r,body)=>r.resolve({ok:true,json:async()=>body});
(async()=>{c.probe.setState();c.probe.openCell('1:2',4,50);respond(pending.shift(),{member_version:9,total:50,assets:Array.from({length:48},(_,i)=>({asset_id:i+1})),next_cursor:'next'});await tick();
 c.probe.openAsset(48);let {handle,options}=viewers.at(-1);assert.equal(handle.position,'第 48 / 50 张');assert(handle.prev && handle.next);
 options.navigation.previous();assert.equal(handle.assetId,'47');options.navigation.next();assert.equal(handle.assetId,'48');
 options.navigation.next();let request=pending.shift();assert(request.url.includes('cell_id=1%3A2')&&request.url.includes('cursor=next'));options.navigation.next();assert.equal(pending.length,0);
 respond(request,{member_version:9,total:50,assets:[{asset_id:49},{asset_id:50}],next_cursor:null});await tick();assert.equal(handle.assetId,'49');assert.equal(handle.position,'第 49 / 50 张');
 options.navigation.next();assert.equal(handle.assetId,'50');assert.equal(handle.next,false);options.navigation.previous();assert.equal(handle.assetId,'49');handle.close();
 c.probe.openCell('2:2',4,49);respond(pending.shift(),{member_version:9,total:49,assets:Array.from({length:48},(_,i)=>({asset_id:100+i})),next_cursor:'last'});await tick();c.probe.loadMore(); c.probe.openAsset(147);({handle,options}=viewers.at(-1));options.navigation.next();assert.equal(pending.length,1,'list and viewer reuse the same cursor request');request=pending.shift();request.reject(new Error('offline'));await tick();assert.equal(handle.assetId,'147');assert(handle.next);assert(handle.position.includes('重试'));
 options.navigation.next();request=pending.shift();handle.close();respond(request,{member_version:9,total:49,assets:[{asset_id:148}],next_cursor:null});await tick();assert.equal(handle.assetId,'147');
 c.probe.openAsset(147);({handle,options}=viewers.at(-1));options.navigation.next();request=pending.shift();request.resolve({ok:false,status:422,json:async()=>({detail:'invalid or expired map cursor'})});await tick();assert.equal(handle.next,false);assert(handle.position.includes('重新选择'));handle.close();
 c.probe.openAsset(147);({handle,options}=viewers.at(-1));options.navigation.next();request=pending.shift();c.probe.openCell('3:2',4,1);let newer=pending.shift();respond(newer,{member_version:9,total:1,assets:[{asset_id:999}],next_cursor:null});await tick();respond(request,{member_version:9,total:49,assets:[{asset_id:148}],next_cursor:null});await tick();assert.equal(handle.assetId,'147');
 for (const order of ['asset_id_desc','capture_time_desc']) {
   c.probe.setNearby(order); c.probe.loadMore(); c.probe.openAsset(247); ({handle,options}=viewers.at(-1));
   assert.equal(handle.position,'第 48 / 49 张'); options.navigation.next();
   assert.equal(pending.length,1); request=pending.shift();
   assert(!request.url.includes('cell_id=')); assert.equal(request.url.includes('order=capture_time_desc'),order==='capture_time_desc');
   respond(request,{member_version:9,total:49,assets:[{asset_id:248}],next_cursor:null}); await tick();
   assert.equal(handle.assetId,'248'); assert.equal(handle.next,false); options.navigation.previous(); assert.equal(handle.assetId,'247'); handle.close();
 }
 c.probe.setNearby('capture_time_desc'); c.probe.loadMore(); request=pending.shift(); c.probe.setOrderOnly('asset_id_desc'); c.probe.loadMore(); assert.equal(pending.length,0); respond(request,{member_version:9,total:49,assets:[{asset_id:998}],next_cursor:null}); await tick(); assert.equal(c.probe.getAssets().length,48);
 c.probe.setNearby('capture_time_desc'); c.probe.openAsset(247); ({handle,options}=viewers.at(-1)); options.navigation.next(); request=pending.shift();
 c.probe.setNearby('asset_id_desc'); respond(request,{member_version:9,total:49,assets:[{asset_id:999}],next_cursor:null}); await tick(); assert.equal(handle.assetId,'247');
 const restore=c.probe.restoreWithNewOrder(); assert.equal(pending.length,2);
 respond(pending.shift(),{member_version:9,total:2,mode:'grid',features:[]});
 respond(pending.shift(),{member_version:9,total:2,assets:[{asset_id:4},{asset_id:3}],next_cursor:null});
 await restore; assert.equal(c.probe.getAssets().join(','),'4,3','saved different ordering cannot replace the current result');
})().catch(e=>{console.error(e);process.exitCode=1});
