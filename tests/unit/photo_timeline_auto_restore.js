
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.events={};this.attrs={};this.dataset={};this.style={height:""};this.className="";this.textContent="";this.hidden=false;this.value="";
    this.classList={add:n=>{if(!this.className.split(" ").includes(n))this.className=(this.className+" "+n).trim();},remove:n=>{this.className=this.className.split(" ").filter(v=>v!==n).join(" ");},contains:n=>this.className.split(" ").includes(n),toggle:(n,on)=>on?this.classList.add(n):this.classList.remove(n)};}
  get firstChild(){return this.children[0]||null;}
  get firstElementChild(){return this.children[0]||null;}
  get previousElementSibling(){if(!this.parent)return null;return this.parent.children[this.parent.children.indexOf(this)-1]||null;}
  get nextElementSibling(){if(!this.parent)return null;return this.parent.children[this.parent.children.indexOf(this)+1]||null;}
  append(...nodes){nodes.forEach(n=>{if(n){this.children.push(n);n.parent=this;}});}
  appendChild(n){this.append(n);return n;}
  replaceChildren(...nodes){this.children=[];this.textContent="";this.append(...nodes);}
  replaceChild(next,old){const i=this.children.indexOf(old);if(i>=0){this.children[i]=next;next.parent=this;}return old;}
  insertBefore(next,old){const i=this.children.indexOf(old);if(i<0){if(old!==null)throw new Error("NotFoundError");this.append(next);}else{this.children.splice(i,0,next);next.parent=this;}return next;}
  remove(){if(this.parent){this.parent.children=this.parent.children.filter(n=>n!==this);this.parent=null;}}
  contains(){return false;}
  addEventListener(n,fn){this.events[n]=fn;}
  removeEventListener(n){delete this.events[n];}
  setAttribute(k,v){this.attrs[k]=String(v);}
  getBoundingClientRect(){
    // Only the shared grid has a box. Each synthetic batch contributes 20px.
    if (this.dataset.page) return {top:0,bottom:0,height:0};
    if (this.classList.contains("photo-timeline__groups")) {
      const height=this.children.reduce((h,c)=>h+(c.parts?parseFloat(c.style.height):20),0);
      return {top:0,bottom:height,height,width:600,left:0};
    }
    let n=this;while(n&&!n.dataset.page)n=n.parent;const top=(this.dataset.assetId && rectPositions[this.dataset.assetId] !== undefined ? rectPositions[this.dataset.assetId] : (n?(Number(n.dataset.page)-30)*100:0))+layoutOffset;return{top,bottom:top+20,height:20,width:100,left:((Number(this.dataset.assetId || 1)-1)%6)*100};}
  querySelectorAll(selector){const match=selector.match(/^\.([\w-]+)(?:\[data-asset-id="([^"]+)"\])?$/), cls=match&&match[1],found=[];const visit=n=>{for(const c of n.children){if(cls&&c.classList.contains(cls)&&(!match[2]||c.dataset.assetId===match[2]))found.push(c);visit(c);}};visit(this);return found;}
  querySelector(s){return this.querySelectorAll(s)[0]||null;}
}
let page=0, calls=[], revision=1, pending=null, layoutOffset=0, scrollDelta=null, lastScrolled=null, rectPositions={};
let frames=[], events={};
const window={innerWidth:1000,innerHeight:800,scrollY:100,localStorage:{getItem(){return null;},setItem(){}},addEventListener(n,f){events[n]=f;},removeEventListener(n){delete events[n];},scrollBy(_x,y){scrollDelta=y;},requestAnimationFrame:fn=>{frames.push(fn);return frames.length;},cancelAnimationFrame(){}};
const document={cookie:"",activeElement:null,createElement:t=>new Element(t)};
const fetch=async path=>({ok:true,json:async()=>String(path).includes("/periods")?{years:[],months:[],counts:{effective_total:70,trusted:70,unknown:0,pending:0},catalog_filter_revision:1}:{assets:[],catalog_filter_revision:1}});
const context={window,document,fetch,URLSearchParams,AbortController,URL,Promise,console,CSS:{escape:String},setTimeout,clearTimeout};
vm.createContext(context);vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),context);
const host=new Element("div"),mount=context.window.PhotoTimeline.mount({host,scope:{kind:"all"},adapter:{fetchPage:async params=>{
  calls.push(params);let id=params.anchor?Number(params.anchor.slice(1)):(params.before_cursor?Math.max(1,Number(params.before_cursor.slice(1))-50):(params.cursor?(String(params.cursor).startsWith("a")?Number(params.cursor.slice(1)):Number(params.cursor))+1:1));
  if(pending&&pending.fail&&params.anchor)throw new Error("offline");
  if(pending&&(params.anchor||(pending.holdCursor&&params.cursor&&(!pending.cursor||params.cursor===pending.cursor))))await new Promise(resolve=>pending.resolve=resolve);
  page=Math.max(page,Math.ceil(id/50));const rows=Array.from({length:50},(_,i)=>({asset_id:id+i,anchor:"a"+(id+i),group_key:"2022-01-01",date_state:"trusted"}));
  return{assets:rows,next_cursor:id+49<3500?String(id+49):null,previous_cursor:params.before_cursor && id>1 ? "a"+id : null,catalog_filter_revision:revision};
},renderAsset:item=>{const card=new Element("button");card.className="photo-timeline__card";card.scrollIntoView=()=>{lastScrolled=String(item.asset_id);};return card;}}});

const settle=async()=>{for(let i=0;i<15;i++)await Promise.resolve();};
function tick(){const batch=frames;frames=[];batch.forEach(fn=>fn());}
(async()=>{
 await settle();for(let i=1;i<30;i++)await mount.append();
 const block=host.querySelector(".photo-timeline__spacer");
 const firstLive=block.nextElementSibling.querySelector(".photo-timeline__item");
 assert.equal(firstLive.dataset.assetId,"1101");
 assert.equal(firstLive.style.gridColumnStart,"3","recycling 1100 items preserves the next card's column in six columns");
 assert.equal(block.style.height,"440px","22 recycled batches keep their total grid height");
 block.getBoundingClientRect=()=>({top:-300,bottom:140,height:440});
 window.scrollY=50;events.scroll();tick();await settle();
 assert.equal(calls.at(-1).anchor,"a701","upward scroll selects the page at the viewport inside merged spacer");
 assert.equal(lastScrolled,null,"automatic restoration does not scroll to the first photo");
 assert.ok(mount.snapshot().activePages<=8);
 const remaining=host.querySelectorAll(".photo-timeline__spacer").find(b=>b.parts.some(p=>p.number===14));
 remaining.getBoundingClientRect=()=>({top:-280,bottom:0,height:280});
 pending={fail:true};window.scrollY=40;events.scroll();tick();await settle();
 const failed=remaining.parts.find(p=>p.restoreFailed);assert.ok(failed);
 const failedAnchor=failed.firstAnchor;window.scrollY=39;events.scroll();tick();await settle();
 assert.notEqual(calls.at(-1).anchor,failedAnchor,"failed page is not retried on scroll");
 pending=null;const generation=mount.snapshot().generation;
 remaining.querySelector(".photo-timeline__restore").events.click();await settle();
 assert.equal(mount.snapshot().generation,generation,"manual retry keeps timeline");
 await mount.reset();for(let i=1;i<30;i++)await mount.append();
 const cycleBlock=host.querySelector(".photo-timeline__spacer");
 cycleBlock.getBoundingClientRect=()=>({top:-300,bottom:140,height:440});
 window.scrollY=20;events.scroll();const cycleStart=calls.length;
 for(let i=0;i<30;i++){tick();await settle();}
 const anchors=calls.slice(cycleStart).filter(x=>x.anchor).map(x=>x.anchor);
 assert.ok(anchors.length<=8,"automatic retries stop without further scrolling");
 assert.equal(new Set(anchors).size,anchors.length,"a page is not restored twice in one scroll batch");
 await mount.reset();for(let i=1;i<12;i++)await mount.append();
 const raceBlock=host.querySelector(".photo-timeline__spacer");
 raceBlock.getBoundingClientRect=()=>({top:-40,bottom:20,height:60});
 pending={};window.scrollY=10;events.scroll();tick();await settle();
 assert.equal(typeof pending.resolve,"function");
 const waiting=mount.restoreViewerAsset(999,"a999");
 const switched=mount.setScope({kind:"source",source_id:9});
 pending.resolve();pending=null;await waiting;await switched;await settle();
 assert.equal(mount.snapshot().scope.source_id,9);
 assert.equal(mount.snapshot().loadedPages,1,"old viewer return cannot reset new scope");
 const priorPages=mount.snapshot().loadedPages, beforeSuspend=calls.length;
 mount.suspend();mount.suspend();assert.equal(events.scroll,undefined,"suspend detaches scroll listener");
 await mount.append();assert.equal(calls.length,beforeSuspend,"suspended timeline cannot page");
 assert.equal(mount.snapshot().loadedPages,priorPages,"suspend preserves loaded pages");
 mount.resume();mount.resume();assert.equal(typeof events.scroll,"function");await mount.append();
 assert.equal(calls.at(-1).cursor,"50","resumed timeline uses existing cursor");
 pending={holdCursor:true};const late=mount.append();await settle();assert.equal(typeof pending.resolve,"function");
 const resolveLate=pending.resolve, pageCount=mount.snapshot().loadedPages;
 mount.suspend();assert.equal(mount.snapshot().inFlight,0,"suspend clears busy immediately");
 pending=null;mount.resume();await mount.append();const afterResume=mount.snapshot().loadedPages;
 resolveLate();await late;await settle();assert.equal(afterResume,pageCount+1);assert.equal(mount.snapshot().loadedPages,afterResume,"late response cannot append");
 mount.dispose();assert.equal(events.scroll,undefined,"window listener removed");
 const scroller=new Element("div");scroller.scrollTop=100;scroller.getBoundingClientRect=()=>({top:100,bottom:900,height:800});
 const h2=new Element("div"), m2=window.PhotoTimeline.mount({host:h2,scrollRoot:scroller,adapter:{fetchPage:async params=>{let id=params.anchor?+params.anchor.slice(1):(params.cursor?+params.cursor+1:1);return {assets:Array.from({length:50},(_,i)=>({asset_id:id+i,anchor:"a"+(id+i),group_key:"2022-01-01"})),next_cursor:String(id+49),catalog_filter_revision:1};},renderAsset:()=>{let c=new Element("button");c.className="photo-timeline__card";return c;}}});
 await settle();for(let i=1;i<12;i++)await m2.append();
 const b2=h2.querySelector(".photo-timeline__spacer");b2.getBoundingClientRect=()=>({top:60,bottom:120,height:60});
 scroller.scrollTop=50;scroller.events.scroll();tick();await settle();
 assert.ok(h2.querySelector('.photo-timeline__item[data-asset-id="51"]'),"specified scroll root restores nearest page");
 const resizeCard=h2.querySelector(".photo-timeline__card");resizeCard.getBoundingClientRect=()=>({top:100+layoutOffset,bottom:120+layoutOffset,height:20});
 window.scrollBy=(_x,y)=>{scrollDelta=y;};scrollDelta=null;layoutOffset=0;events.resize();layoutOffset=100;
 m2.suspend();tick();assert.equal(scrollDelta,null,"queued resize cannot scroll after suspend");m2.resume();layoutOffset=0;
 m2.dispose();assert.equal(scroller.events.scroll,undefined);
 let observers=[], firstResolve, initialCalls=0, initialParams=[];
 context.IntersectionObserver=class {constructor(fn){this.fn=fn;this.disconnected=false;observers.push(this)}observe(){}disconnect(){this.disconnected=true}};
 const h3=new Element("div"),m3=window.PhotoTimeline.mount({host:h3,returnAnchor:"a77",adapter:{fetchPage:(params)=>{
  initialParams.push(params);initialCalls++;if(initialCalls===1)return new Promise(resolve=>firstResolve=resolve);
  return Promise.resolve({assets:[{asset_id:2,anchor:"a2",group_key:"2022"}],next_cursor:null,catalog_filter_revision:1});},
  renderAsset:()=>new Element("button")}});
 assert.equal(initialCalls,1);m3.suspend();assert(observers[0].disconnected);observers[0].fn([{isIntersecting:true}]);
 assert.equal(initialCalls,1);m3.resume();await settle();assert.equal(initialCalls,2);assert.equal(initialParams[1].anchor,"a77","resume preserves opening anchor");assert.equal(m3.snapshot().loadedPages,1);
 firstResolve({assets:[{asset_id:1,anchor:"a1",group_key:"2022"}],next_cursor:null,catalog_filter_revision:1});await settle();
 assert.equal(m3.snapshot().loadedPages,1,"late initial response discarded");m3.dispose();m3.resume();assert.equal(initialCalls,2);
 let periodResolvers=[],periodValues=[],periodSignals=[];
 context.fetch=(path,options)=>String(path).includes('/periods')?new Promise(resolve=>{periodResolvers.push(resolve);periodSignals.push(options.signal)}):fetch(path);
 const h4=new Element("div"),m4=window.PhotoTimeline.mount({host:h4,adapter:{fetchPage:async()=>({assets:[],next_cursor:null,catalog_filter_revision:1}),onPeriods:body=>periodValues.push(body.marker)}});
 m4.suspend();assert(periodSignals[0].aborted,"suspend aborts date summary");m4.resume();assert.equal(periodResolvers.length,2);
 m4.suspend();assert(periodSignals[1].aborted,"repeated suspend aborts resumed summary");m4.resume();assert.equal(periodResolvers.length,3);
 periodResolvers[2]({ok:true,json:async()=>({years:[],months:[],counts:{},catalog_filter_revision:1,marker:'new'})});await settle();
 periodResolvers[1]({ok:true,json:async()=>({years:[],months:[],counts:{},catalog_filter_revision:1,marker:'old2'})});await settle();
 periodResolvers[0]({ok:true,json:async()=>({years:[],months:[],counts:{},catalog_filter_revision:1,marker:'old'})});await settle();
 assert.deepEqual(periodValues,['new'],"stale summary cannot overwrite resumed summary");m4.dispose();
 periodResolvers=[];periodSignals=[];
 const h5=new Element("div"),m5=window.PhotoTimeline.mount({host:h5,restoreView:{timeBasis:'capture',year:2024},adapter:{fetchPage:async()=>({assets:[],next_cursor:null,catalog_filter_revision:1})}});
 const oldScope=m5.setScope({kind:'source',source_id:4});const currentScope=m5.setScope({kind:'all'});
 assert.equal(periodResolvers.length,3);assert(periodSignals[0].aborted&&periodSignals[1].aborted);
 for(const resolve of periodResolvers.slice(0,2))resolve({ok:true,json:async()=>({years:[],months:[],counts:{},catalog_filter_revision:1})});
 await settle();assert.equal(periodResolvers.length,3,'old scope cannot launch year summary');assert.equal(periodSignals[2].aborted,false,'old chain cannot abort current summary');
 periodResolvers[2]({ok:true,json:async()=>({years:[],months:[],counts:{},catalog_filter_revision:1})});await settle();assert.equal(periodResolvers.length,4,'current scope loads selected year');
 periodResolvers[3]({ok:true,json:async()=>({years:[],months:[],counts:{},catalog_filter_revision:1})});await Promise.all([oldScope,currentScope]);m5.dispose();
 periodResolvers=[];periodSignals=[];
 const h6=new Element("div"),m6=window.PhotoTimeline.mount({host:h6,restoreView:{timeBasis:'capture',year:2024},adapter:{fetchPage:async()=>({assets:[],next_cursor:null,catalog_filter_revision:1})}});
 const grouping=h6.querySelector('.photo-timeline__group');grouping.value='month';grouping.events.change();
 periodResolvers[0]({ok:true,json:async()=>({years:[],months:[],counts:{},catalog_filter_revision:1})});await settle();
 assert.equal(periodResolvers.length,2,'group change preserves pending selected-year summary');
 periodResolvers[1]({ok:true,json:async()=>({years:[],months:[],counts:{},catalog_filter_revision:1})});await settle();m6.dispose();


 let resolveInitial, raceCalls=0;
 const hRace=new Element("div"),mRace=window.PhotoTimeline.mount({host:hRace,adapter:{fetchPage:()=>{
  raceCalls++; if(raceCalls===1)return new Promise(resolve=>resolveInitial=resolve);
  return Promise.resolve({assets:[],next_cursor:null,catalog_filter_revision:1});
 },renderAsset:()=>new Element("button")}});
 const raceSentinel=hRace.querySelector(".photo-timeline__sentinel");
 raceSentinel.getBoundingClientRect=()=>({top:100,bottom:101,left:0,right:200});
 observers.at(-1).fn([{isIntersecting:true}]);
 resolveInitial({assets:[{asset_id:1,anchor:"a1",group_key:"2022"}],next_cursor:"more",catalog_filter_revision:1});
 await settle();
 assert.equal(raceCalls,2,"visible sentinel while initial request is pending should load next page after completion");
 mRace.dispose();

 // Returning from display-issues can expose the sentinel while the new first page is pending.
 context.fetch=fetch;
 let issueReturnResolve, issueReturnCalls=0;
 const hIssue=new Element("div"),mIssue=window.PhotoTimeline.mount({host:hIssue,deferInitialLoad:true,showDisplayIssues:true,adapter:{fetchPage:()=>{
  issueReturnCalls++; if(issueReturnCalls===1)return new Promise(resolve=>issueReturnResolve=resolve);
  return Promise.resolve({assets:[],next_cursor:null,catalog_filter_revision:1});
 },renderAsset:()=>new Element("button")}});
 const issueBuckets=hIssue.children.find(x=>x.className==="photo-timeline__buckets");
 issueBuckets.children.find(x=>x.dataset.displayIssues==="true").events.click();
 issueBuckets.children.find(x=>x.dataset.bucket==="all").events.click();
 const issueSentinel=hIssue.children.find(x=>x.className==="photo-timeline__sentinel");
 assert.equal(issueSentinel.hidden,false,"return to photos restores pagination sentinel");
 issueSentinel.getBoundingClientRect=()=>({top:100,bottom:101,left:0,right:200});
 observers.at(-1).fn([{isIntersecting:true}]);
 issueReturnResolve({assets:[{asset_id:1,anchor:"a1",group_key:"2022"}],next_cursor:"more",catalog_filter_revision:1});
 await settle();
 assert.equal(issueReturnCalls,2,"returning from display issues resumes pagination after the first page");
 mIssue.dispose();

 // Scrolling to the end must work even when an observer callback is absent or late.
 let scrollCalls=0, sentinelTop=4000;
 const hScroll=new Element("div"),mScroll=window.PhotoTimeline.mount({host:hScroll,adapter:{fetchPage:()=>{
  scrollCalls++; return Promise.resolve({assets:[{asset_id:scrollCalls,anchor:"s"+scrollCalls,group_key:"2022"}],next_cursor:scrollCalls===1?"more":null,catalog_filter_revision:1});
 },renderAsset:()=>new Element("button")}});
 const scrollSentinel=hScroll.children.find(x=>x.className==="photo-timeline__sentinel");
 scrollSentinel.getBoundingClientRect=()=>({top:sentinelTop,bottom:sentinelTop+1,left:0,right:200});
 await settle(); assert.equal(scrollCalls,1);
 sentinelTop=700; window.scrollY+=100; events.scroll(); await settle();
 assert.equal(scrollCalls,2,"scrolling near the sentinel loads the next page without an observer callback");
 mScroll.dispose();

 let resumeCalls=0, resumeTop=4000;
 const hResume=new Element("div"),mResume=window.PhotoTimeline.mount({host:hResume,adapter:{fetchPage:()=>{
  resumeCalls++; return Promise.resolve({assets:[{asset_id:1,anchor:"r1",group_key:"2022"}],next_cursor:resumeCalls===1?"more":null,catalog_filter_revision:1});
 },renderAsset:()=>new Element("button")}});
 const resumeSentinel=hResume.children.find(x=>x.className==="photo-timeline__sentinel");
 resumeSentinel.getBoundingClientRect=()=>({top:resumeTop,bottom:resumeTop+1,left:0,right:200});
 await settle(); mResume.suspend(); resumeTop=700; mResume.resume(true); await settle();
 assert.equal(resumeCalls,1,"deferred resume must not page an old scope before the caller changes it");
 mResume.dispose();



})().catch(e=>{console.error(e);process.exitCode=1;});


