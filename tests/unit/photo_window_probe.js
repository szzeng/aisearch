const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
let scrollY=0, callbacks=[], listeners={}, timers=new Map(), timerId=0;
class Element {
  constructor(){this.children=[];this.parentNode=null;this.style={};this.dataset={};this.className='';this.isConnected=true;}
  get nextSibling(){if(!this.parentNode)return null;const a=this.parentNode.children;return a[a.indexOf(this)+1]||null;}
  appendChild(node){this.children.push(node);node.parentNode=this;node.isConnected=true;return node;}
  insertBefore(node,other){if(other===null)return this.appendChild(node);let i=this.children.indexOf(other);if(i<0)throw Error('missing node');this.children.splice(i,0,node);node.parentNode=this;node.isConnected=true;}
  replaceChild(node,old){const i=this.children.indexOf(old);if(i<0)throw Error('missing child');this.children[i]=node;node.parentNode=this;node.isConnected=true;old.parentNode=null;old.isConnected=false;}
  replaceChildren(){this.children.forEach(n=>{n.parentNode=null;n.isConnected=false;});this.children=[];}
  remove(){if(this.parentNode){const p=this.parentNode;p.children.splice(p.children.indexOf(this),1);this.parentNode=null;this.isConnected=false;}}
  setAttribute(){} removeAttribute(){} contains(node){return node===this||this.children.some(child=>child.contains(node));}
  querySelectorAll(selector){let out=[];for(const child of this.children){if((selector==='img'&&child.isImage)||(selector==='[data-asset-id]'&&child.dataset.assetId)||(selector==='.photo-window-heading'&&child.className==='photo-window-heading'))out.push(child);out.push(...child.querySelectorAll(selector));}return out;}
  getBoundingClientRect(){if(!this.parentNode){let h=this.children.reduce((n,c)=>n+c.height(),0);return {top:-scrollY,bottom:h-scrollY,height:h};}let top=-scrollY;for(const sibling of this.parentNode.children){if(sibling===this)break;top+=sibling.height();}let h=this.height();return {top,bottom:top+h,height:h};}
  height(){return this.className==='photo-window-spacer'?Number.parseFloat(this.style.height):100;}
}
const document={activeElement:null,createElement:()=>new Element()};
const window={innerHeight:500,get scrollY(){return scrollY;},addEventListener:(name,fn)=>listeners[name]=fn,removeEventListener:name=>delete listeners[name],
 requestAnimationFrame:fn=>{callbacks.push(fn);return callbacks.length;},cancelAnimationFrame(){},scrollBy(_x,y){scrollY+=y;},
 setTimeout(fn){let id=++timerId;timers.set(id,fn);return id;},clearTimeout(id){timers.delete(id);}};
const context={window,document,AbortController,Promise,Array,Number,Math,Error};vm.createContext(context);
vm.runInContext(fs.readFileSync('src/photo_search/web/photo-window.js','utf8'),context);
const host=new Element(), calls=[];let pending=null, revision=1, protectedTile=null;
const decode=t=>Number(t.slice(1));
const grid=window.PhotoWindow.create({host,protectedNode:()=>protectedTile,renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);return tile;},
 fetchPage:async params=>{calls.push(params);if(pending){let gate=pending;await new Promise(resolve=>gate.resolve=resolve);}
  let size=params.limit,start=params.anchor?decode(params.anchor):params.cursor?decode(params.cursor)+1:params.before_anchor?decode(params.before_anchor)-size+1:params.before_cursor?decode(params.before_cursor)-size:1;
  start=Math.max(1,start);let end=Math.min(5000,start+size-1);let assets=Array.from({length:end-start+1},(_,i)=>({asset_id:start+i}));
  return {assets,start_cursor:'a'+start,end_cursor:'a'+end,next_cursor:end<5000?'a'+end:null,has_more:end<5000,revision};},validate:body=>body.revision===1});
(async()=>{
 assert(await grid.reset());for(let i=1;i<100;i++)assert(await grid.loadMore());
 let snap=grid.snapshot();assert(snap.active<=8);assert(snap.entries<=72);assert.equal(host.querySelectorAll('[data-asset-id]').length,400);
 const compactSnapshot=grid.serialize(node=>({asset_id:Number(node.dataset.assetId)}),{maxLive:2});
 assert.equal(compactSnapshot.entries.filter(entry=>entry.assets).length,2,'switching views retains at most two detailed pages');
 const coarse=grid.serialize(node=>({asset_id:Number(node.dataset.assetId)})).entries.filter(entry=>entry.assets===null);
 assert(Math.max(...coarse.map(entry=>entry.count))<=100,'100 visited pages keep distributed recovery boundaries');
 const boundaryIndex=host.children.findIndex((node,index)=>node.className==='photo-window-page grid'&&index>0&&host.children[index-1].className==='photo-window-spacer');
 assert(boundaryIndex>=0,'a recycled page borders an active page');
 protectedTile=host.children[boundaryIndex].querySelectorAll('[data-asset-id]')[0];
 const before=Number(protectedTile.dataset.assetId), prev=await grid.neighbor(protectedTile,-1);
 assert(prev);assert.equal(Number(prev.dataset.assetId),before-1,'viewer can navigate into a recycled page');
 assert.equal(grid.positionOf(prev),Number(prev.dataset.assetId),'position accounts for evicted pages');
 assert(protectedTile.isConnected,'viewer page survives eviction during restoration');
 protectedTile=prev;const forward=await grid.neighbor(prev,1);assert(forward);assert.equal(Number(forward.dataset.assetId),before,'viewer crosses the restored page boundary');
 protectedTile=null;
 scrollY=10000;listeners.scroll();scrollY=0;listeners.scroll();while(callbacks.length){const tasks=callbacks.splice(0);tasks.forEach(fn=>fn());await Promise.resolve();await Promise.resolve();if(calls.length>110)break;}
 await new Promise(resolve=>setTimeout(resolve,0));
 assert(calls.some(p=>p.before_anchor||p.anchor),'recycled region is requested');
 let ids=host.querySelectorAll('[data-asset-id]').map(n=>n.dataset.assetId);assert.equal(ids.length,new Set(ids).size);assert(grid.snapshot().active<=8);
 grid.suspend();const suspendedPage=host.children.find(node=>node.className==='photo-window-page grid');
 const originalRect=suspendedPage.getBoundingClientRect.bind(suspendedPage);suspendedPage.getBoundingClientRect=()=>({height:0,top:0,bottom:0});
 const suspendedSnapshot=grid.serialize(node=>({asset_id:Number(node.dataset.assetId)}));
 assert(suspendedSnapshot.entries.some(entry=>entry.assets&&entry.height===100),'detached pages retain their measured height');
 suspendedPage.getBoundingClientRect=originalRect;grid.resume();
 const saved=grid.serialize(node=>({asset_id:Number(node.dataset.assetId)})), restoredHost=new Element();
 const restored=window.PhotoWindow.create({host:restoredHost,renderAsset:item=>{let t=new Element();t.dataset.assetId=String(item.asset_id);return t;},
  fetchPage:async params=>{let end=decode(params.before_anchor),start=end-params.limit+1;return {assets:Array.from({length:params.limit},(_,i)=>({asset_id:start+i})),start_cursor:'a'+start,end_cursor:'a'+end,has_more:true};}});
 assert(restored.restore(saved));assert.equal(restored.snapshot().entries,saved.entries.length);assert.equal(restored.snapshot().active,saved.entries.filter(e=>e.assets).length);
 const restoredTile=restored.tiles()[0];assert.equal(restored.positionOf(restoredTile),Number(restoredTile.dataset.assetId));
 const brokenSnapshot={...saved,entries:saved.entries.map((entry,i)=>i?entry:{...entry,count:-1})};assert.equal(restored.restore(brokenSnapshot),false);
 restored.dispose();grid.dispose();
 const retryHost=new Element(),retryCalls=[];let failRecovery=false;
 const retryGrid=window.PhotoWindow.create({host:retryHost,pageSize:1,renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);return tile;},
  fetchPage:async params=>{retryCalls.push({...params});if(failRecovery){failRecovery=false;throw new Error('offline');}
   const start=params.before_anchor?decode(params.before_anchor):params.anchor?decode(params.anchor):params.cursor?decode(params.cursor)+1:1;
   return {assets:[{asset_id:start}],start_cursor:'a'+start,end_cursor:'a'+start,next_cursor:start<10?'a'+start:null,has_more:start<10};}});
 assert(await retryGrid.reset());for(let i=1;i<10;i++)assert(await retryGrid.loadMore());assert(!retryGrid.hasMore());
 const retryBoundary=retryHost.children.findIndex((node,i)=>node.className==='photo-window-page grid'&&i>0&&retryHost.children[i-1].className==='photo-window-spacer');
 assert(retryBoundary>=0,'recycled page borders live page');const retryTile=retryHost.children[retryBoundary].querySelectorAll('[data-asset-id]')[0];
 failRecovery=true;assert.equal(await retryGrid.neighbor(retryTile,-1),null);assert(retryGrid.snapshot().blocked);const failedParams=retryCalls.at(-1);
 assert(await retryGrid.retry());assert.deepEqual(retryCalls.at(-1),failedParams,'retry repeats the failed recovery, even at end of list');
 assert(!retryGrid.snapshot().blocked);retryGrid.dispose();
 const axisHost=new Element(),axisCalls=[];let axisFail=false,axisHold=null,axisRevision=1;
 const axis=window.PhotoWindow.create({host:axisHost,pageSize:5,beforeFirst:true,
  renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);if(item.asset_id===102)tile.dataset.mediaType="video";return tile;},
  fetchPage:async(params,signal)=>{axisCalls.push(params);if(axisFail){axisFail=false;throw Error('temporary');}
   if(axisHold)await new Promise(resolve=>{axisHold.resolve=resolve;});
   if(signal&&signal.aborted){const error=Error('aborted');error.name='AbortError';throw error;}
   const size=params.limit,back=Boolean(params.before_cursor);
   let start=back?Math.max(1,decode(params.before_cursor)-size):params.cursor?decode(params.cursor)+1:100;
   let end=back?decode(params.before_cursor)-1:Math.min(200,start+size-1);
   const assets=Array.from({length:Math.max(0,end-start+1)},(_,i)=>({asset_id:start+i}));
   return {assets,start_cursor:'a'+start,end_cursor:'a'+end,next_cursor:end<200?'a'+end:null,has_more:end<200,has_previous:start>1,revision:axisRevision};},validate:body=>body.revision===1});
 assert(await axis.reset());const controller=new AbortController();
 const initial=await axis.getThumbnailWindow(102,controller.signal);
 assert.deepEqual(Array.from(initial.items,x=>Number(x.asset_id)),Array.from({length:21},(_,i)=>92+i));
 assert.equal(initial.items.find(item=>Number(item.asset_id)===102).media_type,"video","known type propagates through the bounded window");
 assert(initial.hasPrevious&&initial.hasNext,'anchored first page extends in both directions');
 let left=await axis.extendThumbnailWindow(-1,'92',10,controller.signal);
 assert.deepEqual(Array.from(left.items,x=>Number(x.asset_id)),Array.from({length:10},(_,i)=>82+i));
 axis.setThumbnailEdges(left.items[0],initial.items.at(-1));
 let right=await axis.extendThumbnailWindow(1,'112',10,controller.signal);
 assert.deepEqual(Array.from(right.items,x=>Number(x.asset_id)),Array.from({length:10},(_,i)=>113+i));
 assert.equal(new Set(axis.tiles().map(x=>x.dataset.assetId)).size,axis.tiles().length,'cross-page results have no duplicates');
 axisFail=true;let failed=false;try{await axis.extendThumbnailWindow(1,'123',10,controller.signal);}catch(_error){failed=true;}
 assert(failed,'failed page load reports failure');
 right=await axis.extendThumbnailWindow(1,'123',10,controller.signal);assert.equal(Number(right.items[0].asset_id),124,'failed continuation can be retried');
 axisHold={};const abortController=new AbortController(),pendingAxis=axis.extendThumbnailWindow(1,'133',10,abortController.signal);
 const rejectedAxis=assert.rejects(pendingAxis);await new Promise(resolve=>setImmediate(resolve));assert.equal(typeof axisHold.resolve,'function');
 abortController.abort();axisHold.resolve();await rejectedAxis;axisHold=null;
 axisRevision=2;await assert.rejects(axis.extendThumbnailWindow(1,'133',10,controller.signal));
 await assert.rejects(axis.getThumbnailWindow(102,controller.signal),/范围已变化/,"revision mismatch permanently rejects the old thumbnail scope");
 assert.equal(axis.isValid(),false);assert.equal(axis.viewerFocusTarget(102),null);assert.equal(axis.canNeighbor(axis.tiles()[0],1),false);
 assert.equal(await axis.neighbor(axis.tiles()[0],1),null,"stale loaded members cannot navigate");axis.dispose();
 const lifeHost=new Element(),foreign=new Element();lifeHost.appendChild(foreign);let released=0,images=[];
 const life=window.PhotoWindow.create({host:lifeHost,renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);
   let image=new Element();image.isImage=true;image.src='blob:test';image.removeAttribute=name=>{if(name==='src')image.src=null;};images.push(image);tile.appendChild(image);return tile;},
   fetchPage:async params=>{let id=params.cursor?2:1;return {assets:[{asset_id:id}],start_cursor:'a'+id,end_cursor:'a'+id,next_cursor:'a'+id,has_more:true};},
   onRelease:()=>{released++;throw Error('client failure');}});
 await life.reset();await life.loadMore();const lifeSnapshot=life.serialize(node=>({asset_id:Number(node.dataset.assetId)}));
 assert(life.restore(lifeSnapshot));assert.equal(released,2);assert(images.slice(0,2).every(i=>i.src===null));assert(lifeHost.children.includes(foreign));
 await life.reset();assert.equal(released,4);assert(lifeHost.children.includes(foreign));
 life.dispose();life.dispose();assert.equal(released,5);assert(images.every(i=>i.src===null));assert.deepEqual(lifeHost.children,[foreign]);
 const groupedHost=new Element();let groupedCalls=[];
 const grouped=window.PhotoWindow.create({host:groupedHost,groupFor:()=>({key:'2024-01-01',label:'2024-01-01'}),
  renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);return tile;},
  fetchPage:async params=>{groupedCalls.push(params);let start=params.anchor?decode(params.anchor):params.before_anchor?decode(params.before_anchor)-49:params.cursor?decode(params.cursor)+1:1;
   let end=start+49;return {assets:Array.from({length:50},(_,i)=>({asset_id:start+i})),start_cursor:'a'+start,end_cursor:'a'+end,next_cursor:'a'+end,has_more:true};}});
 await grouped.reset();await grouped.loadMore();
 assert.equal(groupedHost.querySelectorAll('.photo-window-heading').filter(n=>!n.hidden).length,1,'adjacent pages share their date heading');
 for(let i=2;i<10;i++)await grouped.loadMore();
 const last=grouped.tiles()[0];await grouped.neighbor(last,-1);
 const live=groupedHost.children.filter(node=>node.className==='photo-window-page grid');
 for(let i=1;i<live.length;i++)if(live[i-1].nextSibling===live[i])assert(live[i].querySelectorAll('.photo-window-heading')[0].hidden,'recovered adjacent page does not duplicate its heading');
 grouped.dispose();
 const deepHost=new Element(),deepCalls=[];let deepInFlight=0,deepMaxInFlight=0;scrollY=0;callbacks=[];
 const deep=window.PhotoWindow.create({host:deepHost,renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);return tile;},
  fetchPage:async params=>{deepCalls.push(params);deepInFlight++;deepMaxInFlight=Math.max(deepMaxInFlight,deepInFlight);await Promise.resolve();
   let start=params.anchor?decode(params.anchor):params.cursor?decode(params.cursor)+1:params.before_anchor?decode(params.before_anchor)-params.limit+1:params.before_cursor?decode(params.before_cursor)-params.limit:1;
   let end=Math.min(300000,start+params.limit-1);deepInFlight--;return {assets:Array.from({length:end-start+1},(_,i)=>({asset_id:start+i})),start_cursor:'a'+start,end_cursor:'a'+end,next_cursor:end<300000?'a'+end:null,has_more:end<300000};}});
 await deep.reset();for(let i=1;i<6000;i++)assert(await deep.loadMore());
 while(callbacks.length){callbacks.splice(0).forEach(fn=>fn());await Promise.resolve();}
 const candidateIndices=deep.serialize(node=>({asset_id:Number(node.dataset.assetId)})).entries.map((entry,index)=>entry.assets===null&&entry.count>50?index:-1).filter(index=>index>=0);
 const middleIndex=candidateIndices[Math.floor(candidateIndices.length/2)];
 assert(Number.isInteger(middleIndex));const middleNode=deepHost.children[middleIndex],middleStart=middleNode.getBoundingClientRect().top,middleHeight=middleNode.height();
 window.innerHeight=20;scrollY=middleStart+middleHeight*0.75;listeners.scroll();scrollY=middleStart+middleHeight*0.25;listeners.scroll();
 const beforeMid=deepCalls.length;while(callbacks.length){callbacks.splice(0).forEach(fn=>fn());await Promise.resolve();await Promise.resolve();}
 await new Promise(resolve=>setTimeout(resolve,0));const middleRequest=deepCalls[beforeMid];
 assert(middleRequest&&(middleRequest.anchor||middleRequest.cursor),'dragging upward into the first half uses the nearer start boundary');
 let batches=0;
 for(let spin=0;spin<180;spin++){while(callbacks.length){callbacks.splice(0).forEach(fn=>fn());await Promise.resolve();}await new Promise(resolve=>setTimeout(resolve,0));
  if(deepHost.children.some(node=>node.className==='photo-window-page grid'&&node.getBoundingClientRect().bottom>0&&node.getBoundingClientRect().top<window.innerHeight))break;
  if(timers.size){const [id,fn]=timers.entries().next().value;timers.delete(id);batches++;fn();}}
 assert(deepHost.children.some(node=>node.className==='photo-window-page grid'&&node.getBoundingClientRect().bottom>0&&node.getBoundingClientRect().top<window.innerHeight),'300k restore: '+JSON.stringify({batches,requests:deepCalls.length-beforeMid,state:deep.snapshot(),scrollY,queued:callbacks.length,timers:timers.size,near:deepHost.children.map((n,i)=>({i,r:n.getBoundingClientRect(),c:n.className})).filter(x=>x.r.bottom> -100&&x.r.top<120)}));
 assert(deep.snapshot().active<=8&&deep.snapshot().entries<=72,'300k-result window remains bounded');
 const visiblePage=deepHost.children.find(node=>node.className==='photo-window-page grid'&&node.getBoundingClientRect().bottom>0&&node.getBoundingClientRect().top<window.innerHeight);
 const actualFirst=Number(visiblePage.querySelectorAll('[data-asset-id]')[0].dataset.assetId),expectedFirst=Math.floor(scrollY/100)*50+1;
 assert.equal(actualFirst,expectedFirst,'deep recovery returns the correct page, not merely a nearby page');
 assert(batches>0&&deepCalls.length-beforeMid>8,'deep recovery continues after a bounded burst');
 assert.equal(deepMaxInFlight,1,'deep recovery keeps at most one request in flight');
 deep.dispose();scrollY=0;callbacks=[];timers.clear();
 const cancelHost=new Element(),cancelCalls=[];
 const cancel=window.PhotoWindow.create({host:cancelHost,renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);return tile;},
  fetchPage:async params=>{cancelCalls.push(params);let start=params.anchor?decode(params.anchor):params.cursor?decode(params.cursor)+1:params.before_anchor?decode(params.before_anchor)-params.limit+1:params.before_cursor?decode(params.before_cursor)-params.limit:1;
   let end=Math.min(100000,start+params.limit-1);return {assets:Array.from({length:end-start+1},(_,i)=>({asset_id:start+i})),start_cursor:'a'+start,end_cursor:'a'+end,next_cursor:end<100000?'a'+end:null,has_more:end<100000};}});
 await cancel.reset();for(let i=1;i<2000;i++)assert(await cancel.loadMore());
 while(callbacks.length){callbacks.splice(0).forEach(fn=>fn());await Promise.resolve();}
 const ci=cancel.serialize(node=>({asset_id:Number(node.dataset.assetId)})).entries.findIndex(entry=>entry.assets===null&&entry.count>800);
 assert(ci>=0);const cn=cancelHost.children[ci],ctop=cn.getBoundingClientRect().top+scrollY,ch=cn.height();
 scrollY=ctop+ch*.2;listeners.scroll();scrollY=ctop+ch*.5;listeners.scroll();
 for(let spin=0;spin<80&&!timers.size;spin++){while(callbacks.length){callbacks.splice(0).forEach(fn=>fn());await Promise.resolve();}await new Promise(resolve=>setTimeout(resolve,0));}
 assert(timers.size,'deep recovery pauses between bursts');const staleTimer=timers.values().next().value,atCancel=cancelCalls.length;
 listeners.pointerdown();assert.equal(timers.size,1,'user input replaces continuation with idle recheck');staleTimer();
 while(callbacks.length){callbacks.splice(0).forEach(fn=>fn());await Promise.resolve();}await new Promise(resolve=>setTimeout(resolve,0));
 assert.equal(cancelCalls.length,atCancel,'stale continuation cannot issue another request');
 const idle=timers.values().next().value;timers.clear();idle();assert(callbacks.length,'one input without scrolling schedules idle recovery');
 for(let spin=0;spin<20&&cancelCalls.length===atCancel;spin++){while(callbacks.length){callbacks.splice(0).forEach(fn=>fn());await Promise.resolve();}await new Promise(resolve=>setTimeout(resolve,0));}
 assert(cancelCalls.length>atCancel,'recovery resumes after one input even if no scroll event occurs');
 scrollY=0;await cancel.reset();for(let spin=0;spin<20;spin++){while(callbacks.length){callbacks.splice(0).forEach(fn=>fn());await Promise.resolve();}await new Promise(resolve=>setTimeout(resolve,0));}
 const afterReset=cancelCalls.length;staleTimer();while(callbacks.length){callbacks.splice(0).forEach(fn=>fn());await Promise.resolve();}
 assert.equal(cancelCalls.length,afterReset,'old continuation cannot enter a reset scope');cancel.dispose();scrollY=0;callbacks=[];timers.clear();
 const otherHost=new Element(),otherCalls=[];
 const other=window.PhotoWindow.create({host:otherHost,renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);return tile;},
  fetchPage:async params=>{otherCalls.push(params);let start=params.anchor?decode(params.anchor):params.cursor?decode(params.cursor)+1:params.before_anchor?decode(params.before_anchor)-params.limit+1:params.before_cursor?decode(params.before_cursor)-params.limit:1;
   let end=Math.min(5000,start+params.limit-1);return {assets:Array.from({length:end-start+1},(_,i)=>({asset_id:start+i})),start_cursor:'a'+start,end_cursor:'a'+end,next_cursor:end<5000?'a'+end:null,has_more:end<5000};}});
 await other.reset();for(let i=1;i<100;i++)assert(await other.loadMore());
 while(callbacks.length){callbacks.splice(0).forEach(fn=>fn());await Promise.resolve();}
 const otherIndex=other.serialize(node=>({asset_id:Number(node.dataset.assetId)})).entries.findIndex(entry=>entry.assets===null&&entry.count>50);
 const otherNode=otherHost.children[otherIndex],otherTop=otherNode.getBoundingClientRect().top+scrollY,otherHeight=otherNode.height();
 scrollY=otherTop+otherHeight*0.25;listeners.scroll();scrollY=otherTop+otherHeight*0.75;listeners.scroll();
 const otherBefore=otherCalls.length;while(callbacks.length){callbacks.splice(0).forEach(fn=>fn());await Promise.resolve();await Promise.resolve();}
 await new Promise(resolve=>setTimeout(resolve,0));const otherRequest=otherCalls[otherBefore];
 assert(otherRequest&&(otherRequest.before_anchor||otherRequest.before_cursor),'dragging down into the last half uses the nearer end boundary');
 other.dispose();window.innerHeight=20;scrollY=40;callbacks=[];
 const stillHost=new Element(),stillCalls=[];
 const still=window.PhotoWindow.create({host:stillHost,renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);return tile;},
  fetchPage:async params=>{stillCalls.push(params);return {assets:Array.from({length:50},(_,i)=>({asset_id:i+1})),start_cursor:'a1',end_cursor:'a50',next_cursor:'a50',has_more:true};}});
 assert(still.restore({version:1,nextCursor:null,hasMore:false,entries:[
  {count:100,start:'a1',end:'a100',startExclusive:false,endExclusive:false,height:200,assets:null},
  {count:1,start:'a101',end:'a101',startExclusive:false,endExclusive:false,height:100,assets:[{asset_id:101}]}]}));
 still.schedule();while(callbacks.length){callbacks.splice(0).forEach(fn=>fn());await Promise.resolve();await Promise.resolve();}
 await new Promise(resolve=>setTimeout(resolve,0));assert(stillCalls.length>0,'restoring inside a placeholder recovers without a new scroll event');
 still.dispose();window.innerHeight=500;scrollY=0;callbacks=[];

 const boundedHost=new Element();let requestedSize;
 const bounded=window.PhotoWindow.create({host:boundedHost,pageSize:48,renderAsset:item=>{let t=new Element();t.dataset.assetId=String(item.asset_id);return t;},
  fetchPage:async params=>{requestedSize=params.limit;return {assets:[{asset_id:1}],start_cursor:"a1",end_cursor:"a1",has_more:false};}});
 assert(await bounded.reset());assert.equal(requestedSize,48,"adapter honors the map endpoint's 48-item limit");bounded.dispose();
 const containerListeners={};let containerTop=0,overflow="auto";
 const container={get scrollTop(){return containerTop},set scrollTop(value){containerTop=value;scrollY=value},
  getBoundingClientRect(){return {top:200,bottom:600}},addEventListener(name,fn){containerListeners[name]=fn},removeEventListener(name){delete containerListeners[name]}};
 window.getComputedStyle=()=>({overflowY:overflow});
 const containerHost=new Element();let containerCalls=0;
 const inContainer=window.PhotoWindow.create({host:containerHost,scrollContainer:container,
  renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);return tile;},
  fetchPage:async params=>{containerCalls++;let start=params.cursor?decode(params.cursor)+1:1,end=start+49;
   return {assets:Array.from({length:50},(_,i)=>({asset_id:start+i})),start_cursor:'a'+start,end_cursor:'a'+end,next_cursor:'a'+end,has_more:true};}});
 await inContainer.reset();assert.equal(typeof containerListeners.scroll,'function');
 container.scrollTop=1;containerListeners.scroll();let containerFrames=callbacks.splice(0);containerFrames.forEach(fn=>fn());
 await new Promise(resolve=>setTimeout(resolve,0));assert(containerCalls>1,'container viewport triggers paging');
 overflow="visible";scrollY=5;listeners.scroll();assert.equal(typeof listeners.scroll,"function",'window scrolling remains active at narrow widths');
 inContainer.dispose();assert.equal(containerListeners.scroll,undefined);scrollY=0;callbacks=[];
 const listHost=new Element();let pinned=null;
 const nested=window.PhotoWindow.create({host:listHost,itemTag:'li',protectedNode:()=>pinned,
  renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);let button=new Element();button.dataset.assetId=String(item.asset_id);tile.appendChild(button);return tile;},
  fetchPage:async params=>{let start=params.cursor?decode(params.cursor)+1:params.before_anchor?decode(params.before_anchor)-params.limit+1:1;
   let end=Math.min(600,start+params.limit-1);return {assets:Array.from({length:end-start+1},(_,i)=>({asset_id:start+i})),start_cursor:'a'+start,end_cursor:'a'+end,next_cursor:end<600?'a'+end:null,has_more:end<600};}});
 await nested.reset();for(let i=1;i<12;i++)await nested.loadMore();
 let boundary=listHost.children.findIndex((node,index)=>node.className==='photo-window-page'&&index>0&&listHost.children[index-1].className==='photo-window-spacer');
 assert(boundary>=0);pinned=listHost.children[boundary].children[0].children[0];
 const prior=await nested.neighbor(pinned,-1);assert(prior);assert.equal(Number(prior.dataset.assetId),Number(pinned.dataset.assetId)-1);
 assert(nested.nearby(pinned).every(tile=>tile.parentNode.className==='grid photo-window-items'), 'nested thumbnail buttons are not duplicate tiles');
 nested.dispose();
 const brokenHost=new Element();let duplicateError='';
 const broken=window.PhotoWindow.create({host:brokenHost,renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);return tile;},
  onError:error=>duplicateError=error.message,fetchPage:async params=>({assets:[{asset_id:1}],start_cursor:'a1',end_cursor:'a1',next_cursor:params.cursor?'a2':'a1',has_more:true})});
 assert(await broken.reset());assert.equal(await broken.loadMore(),false);assert.match(duplicateError,/重复/);assert.equal(broken.snapshot().blocked,true);broken.dispose();
 const failureHost=new Element();let failureCount=0;
 const failure=window.PhotoWindow.create({host:failureHost,renderAsset:item=>{let t=new Element();t.dataset.assetId=String(item.asset_id);return t;},onError(){failureCount++},
  fetchPage:async params=>{if(params.cursor)throw new Error('network failure');return {assets:[{asset_id:1}],start_cursor:'a1',end_cursor:'a1',next_cursor:'a1',has_more:true}}});
 assert(await failure.reset());assert.equal(await failure.loadMore(),false);assert.equal(failure.snapshot().blocked,true);assert.equal(failureCount,1);
 assert.equal(await failure.loadMore(),false,'failure stops further automatic retries');failure.dispose();
 const forwardHost=new Element();let resolveForward,forwardCalls=0;
 const forwardGrid=window.PhotoWindow.create({host:forwardHost,renderAsset:item=>{let t=new Element();t.dataset.assetId=String(item.asset_id);return t;},
  fetchPage:params=>{forwardCalls++;return params.cursor?new Promise(resolve=>{resolveForward=resolve}):Promise.resolve({assets:[{asset_id:1}],start_cursor:'a1',end_cursor:'a1',next_cursor:'a1',has_more:true})}});
 assert(await forwardGrid.reset());const forwardRequest=forwardGrid.loadMore(true);await Promise.resolve();listeners.pointerdown();
 resolveForward({assets:[{asset_id:2}],start_cursor:'a2',end_cursor:'a2',has_more:false});assert.equal(await forwardRequest,true,'unrelated click does not interrupt forward paging');
 assert.equal(forwardCalls,2);forwardGrid.dispose();
 const manualHost=new Element();let resolveManual;
 const manual=window.PhotoWindow.create({host:manualHost,renderAsset:item=>{let t=new Element();t.dataset.assetId=String(item.asset_id);return t;},
  fetchPage:()=>new Promise(resolve=>{resolveManual=resolve})});
 const manualFetch=manual.reset();listeners.pointerdown();await Promise.resolve();resolveManual({assets:[{asset_id:1}],start_cursor:'a1',end_cursor:'a1',has_more:false});
 assert.equal(await manualFetch,true,'user input does not cancel an explicit initial load');manual.dispose();
 const host2=new Element();let release;
 const race=window.PhotoWindow.create({host:host2,renderAsset:item=>{let t=new Element();t.dataset.assetId=String(item.asset_id);return t;},
 fetchPage:params=>params.cursor?new Promise(resolve=>{release=()=>resolve({assets:[{asset_id:2}],start_cursor:'a2',end_cursor:'a2',has_more:false,revision:1});}):Promise.resolve({assets:[{asset_id:1}],start_cursor:'a1',end_cursor:'a1',next_cursor:'a1',has_more:true,revision:1})});
 assert(await race.reset());let old=race.loadMore();await Promise.resolve();assert.equal(typeof release,'function');
 race.suspend();let lateRelease=release;race.resume();lateRelease();assert.equal(await old,false);assert.deepEqual(host2.querySelectorAll('[data-asset-id]').map(n=>n.dataset.assetId),['1']);
 old=race.loadMore();await Promise.resolve();await race.reset();release();assert.equal(await old,false);assert.deepEqual(host2.querySelectorAll('[data-asset-id]').map(n=>n.dataset.assetId),['1']);race.dispose();
 let dateControl, dateRange, pendingSeek, isActive=true;
 window.PhotoDateNavigation={mount:options=>{dateControl=options;return {update:value=>{dateRange=value},dispose(){},sync(){}};}};
 const dateHost=new Element();let dateScroll=null;
 const dateWindow=window.PhotoWindow.create({host:dateHost,isActive:()=>isActive,
  renderAsset:item=>{let tile=new Element();tile.dataset.assetId=String(item.asset_id);tile.scrollIntoView=()=>{dateScroll=item.asset_id};return tile;},
  fetchPage:async()=>({assets:Array.from({length:10},(_,i)=>({asset_id:i+1})),start_cursor:'a1',end_cursor:'a10',next_cursor:'a10',has_more:true,revision:1}),
  validate:body=>body.revision===1,
  dateNavigation:{getRange:async()=>({earliest:'2020-01-01',latest:'2024-01-01',revision:1}),
   seekDate:()=>new Promise(resolve=>{pendingSeek=resolve})}});
 assert(await dateWindow.reset());await Promise.resolve();assert.equal(dateRange.latest,'2024-01-01');
 const seek=dateControl.seekDate('2021-01-01',new AbortController().signal);await Promise.resolve();
 pendingSeek({assets:[{asset_id:50},{asset_id:51}],seek_asset_id:50,start_cursor:'a50',end_cursor:'a51',previous_cursor:'a50',next_cursor:'a51',has_more:true,revision:1});
 assert(await seek);assert.equal(dateScroll,50);assert.deepEqual(Array.from(dateWindow.tiles(),n=>n.dataset.assetId),['50','51']);
 const lastViewed=await dateWindow.neighbor(dateWindow.viewerFocusTarget(50),1);assert.equal(lastViewed.dataset.assetId,'51');
 assert(await dateWindow.restoreViewerAsset(51));assert.equal(dateScroll,51,'return after date seek follows the last viewed photo');
 const beforeFailed=Array.from(dateWindow.tiles(),n=>n.dataset.assetId);const invalidSeek=dateControl.seekDate('2020-01-01',new AbortController().signal);await Promise.resolve();
 pendingSeek({assets:[{asset_id:80}],seek_asset_id:80,start_cursor:'a80',end_cursor:'a80',revision:2});await assert.rejects(invalidSeek);
 assert.deepEqual(Array.from(dateWindow.tiles(),n=>n.dataset.assetId),beforeFailed,'failed seek preserves original window');
 const staleSeek=dateControl.seekDate('2020-01-01',new AbortController().signal);await Promise.resolve();isActive=false;
 pendingSeek({assets:[{asset_id:80}],seek_asset_id:80,start_cursor:'a80',end_cursor:'a80',revision:1});assert.equal(await staleSeek,false);
 assert.deepEqual(Array.from(dateWindow.tiles(),n=>n.dataset.assetId),beforeFailed,'viewer or scope changes discard pending seek');dateWindow.dispose();
})().catch(error=>{console.error(error);process.exitCode=1;});
