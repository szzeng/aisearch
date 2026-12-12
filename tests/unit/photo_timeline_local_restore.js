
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
  scrollIntoView(){lastScrolled=String(this.dataset.assetId || "");}
  addEventListener(n,fn){this.events[n]=fn;}
  setAttribute(k,v){this.attrs[k]=String(v);}
  getBoundingClientRect(){let n=this;while(n&&!n.dataset.page)n=n.parent;const top=(this.dataset.assetId && rectPositions[this.dataset.assetId] !== undefined ? rectPositions[this.dataset.assetId] : (n?(Number(n.dataset.page)-30)*100:0))+layoutOffset;return{top,bottom:top+20,height:20};}
  querySelectorAll(selector){const match=selector.match(/^\.([\w-]+)(?:\[data-asset-id="([^"]+)"\])?$/), cls=match&&match[1],found=[];const visit=n=>{for(const c of n.children){if(cls&&c.classList.contains(cls)&&(!match[2]||c.dataset.assetId===match[2]))found.push(c);visit(c);}};visit(this);return found;}
  querySelector(s){const m=s.match(/^\[data-asset-id="([^"\]]+)"\]$/);if(m){const visit=n=>{for(const c of n.children){if(c.dataset.assetId===m[1])return c;const found=visit(c);if(found)return found;}return null;};return visit(this);}return this.querySelectorAll(s)[0]||null;}
}
let page=0, calls=[], revision=1, pending=null, layoutOffset=0, scrollDelta=null, lastScrolled=null, rectPositions={};
const events={};
const window={scrollY:100,innerWidth:1000,innerHeight:800,localStorage:{getItem(){return null;},setItem(){}},addEventListener(n,fn){events[n]=fn;},removeEventListener(){},scrollBy(_x,y){scrollDelta=y;},requestAnimationFrame:fn=>{fn();return null;}};
const document={cookie:"",activeElement:null,createElement:t=>new Element(t)};
const fetch=async path=>({ok:true,json:async()=>String(path).includes("/periods")?{years:[],months:[],counts:{effective_total:70,trusted:70,unknown:0,pending:0},catalog_filter_revision:1}:{assets:[],catalog_filter_revision:1}});
const context={window,document,fetch,URLSearchParams,AbortController,URL,Promise,console,CSS:{escape:String},setTimeout,clearTimeout};
vm.createContext(context);vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),context);
const host=new Element("div"),mount=context.window.PhotoTimeline.mount({host,scope:{kind:"all"},adapter:{fetchPage:async params=>{
  calls.push(params);const size=Number(params.limit||50);let id=params.anchor?Number(params.anchor.slice(1)):(params.before_anchor?Math.max(1,Number(params.before_anchor.slice(1))-size+1):(params.before_cursor?Math.max(1,Number(params.before_cursor.slice(1))-size):(params.cursor?(String(params.cursor).startsWith("a")?Number(params.cursor.slice(1)):Number(params.cursor))+1:1)));
  if(pending&&((pending.holdCoarse&&params.before_anchor)||params.anchor||(pending.holdCursor&&params.cursor&&(!pending.cursor||params.cursor===pending.cursor))))await new Promise(resolve=>pending.resolve=resolve);
  page=Math.max(page,Math.ceil(id/50));const rows=Array.from({length:size},(_,i)=>({asset_id:id+i,anchor:"a"+(id+i),group_key:"2022-01-01",date_state:"trusted"}));
  return{assets:rows,next_cursor:id+49<6000?String(id+49):null,previous_cursor:params.before_cursor && id>1 ? "a"+id : null,catalog_filter_revision:revision};
},renderAsset:item=>{const card=new Element("button");card.className="photo-timeline__card";card.scrollIntoView=()=>{lastScrolled=String(item.asset_id);};return card;}}});
const settle=async()=>{for(let i=0;i<8;i++)await Promise.resolve();await new Promise(resolve=>setTimeout(resolve,0));};
const watchdog=setTimeout(()=>{console.error("async scenario timed out");process.exit(1);},9000);
(async()=>{await settle();
  // Open at an anchored first page and move to a preceding photo that has never
  // been rendered by the timeline; closing must show the last-viewed photo.
  await mount.reset("a1451");
  const backwardNav=mount.viewerNavigation({asset_id:1451,anchor:"a1451"});
  const backwardViewer={dialog:{open:true},setPosition(){},setNavigationEnabled(){},setAsset(){},setNote(){}};
  backwardNav.bind(backwardViewer);await settle();await settle();
  for(let i=0;i<220;i++){await backwardNav.previous();await settle();}
  assert.equal(backwardNav.current().asset_id,1231);
  const backwardItem=backwardNav.current();backwardNav.dispose();lastScrolled=null;
  await mount.restoreViewerAsset(backwardItem.asset_id,backwardItem.anchor);
  assert.ok(host.querySelector('.photo-timeline__item[data-asset-id="1231"]'),"backward target is rendered");
  assert.equal(lastScrolled,"1231","backward target is brought into view");
  await mount.reset();await mount.append();
  const outsideNav=mount.viewerNavigation({asset_id:100,anchor:"a100"});
  const outsideViewer={dialog:{open:true},setPosition(){},setNavigationEnabled(){},setAsset(){},setNote(){}};
  outsideNav.bind(outsideViewer);await settle();await settle();outsideNav.select("135");
  const outsideLast=outsideNav.current(), outsideValid=outsideNav.valid(), outsideGeneration=mount.snapshot().generation;
  assert.equal(outsideLast.asset_id,135);assert.equal(outsideValid,true);outsideNav.dispose();
  assert.ok(await mount.restoreViewerAsset(outsideLast.asset_id,outsideLast.anchor));
  assert.equal(mount.snapshot().generation,outsideGeneration,"returning beyond the loaded range keeps the existing timeline");
  assert.ok(host.querySelector('.photo-timeline__item[data-asset-id="1"]'),"previously loaded photos remain available");
  assert.ok(host.querySelector('.photo-timeline__item[data-asset-id="135"]'),"last viewed photo appears");
  assert.equal(mount.snapshot().loadedPages,3);await mount.append();
  assert.equal(calls.at(-1).cursor,"150","normal continuation resumes after the bridged page");
  assert.equal(host.querySelectorAll('.photo-timeline__item[data-asset-id="135"]').length,1,"continuation does not duplicate the target");
  await mount.reset();await mount.append();
  const staleNav=mount.viewerNavigation({asset_id:100,anchor:"a100"});staleNav.bind(outsideViewer);await settle();await settle();
  staleNav.select("135");const staleItem=staleNav.current();staleNav.dispose();revision=2;
  const beforeMismatch=mount.snapshot().generation;
  assert.equal(await mount.restoreViewerAsset(staleItem.asset_id,staleItem.anchor),null);
  assert.equal(mount.snapshot().generation,beforeMismatch,"a changed revision must not reset or mix the old timeline");
  assert.ok(host.querySelector('.photo-timeline__item[data-asset-id="1"]'));
  assert.equal(host.querySelector('.photo-timeline__item[data-asset-id="135"]'),null);
  revision=1;await mount.reset();await mount.append();
  const switchingNav=mount.viewerNavigation({asset_id:100,anchor:"a100"});switchingNav.bind(outsideViewer);await settle();await settle();
  switchingNav.select("135");const switchingItem=switchingNav.current();switchingNav.dispose();
  pending={holdCursor:true};const bridging=mount.restoreViewerAsset(switchingItem.asset_id,switchingItem.anchor);await Promise.resolve();
  const scopeSwitch=mount.setScope({kind:"source",source_id:9});pending.resolve();await bridging;await scopeSwitch;pending=null;
  assert.equal(mount.snapshot().scope.source_id,9);assert.equal(mount.snapshot().loadedPages,1);
  assert.equal(host.querySelector('.photo-timeline__item[data-asset-id="135"]'),null,"late bridge cannot enter a new scope");
  await mount.reset();await mount.append();
  const priorNav=mount.viewerNavigation({asset_id:100,anchor:"a100"});priorNav.bind(outsideViewer);await settle();await settle();
  priorNav.select("135");const priorItem=priorNav.current();priorNav.dispose();
  pending={holdCursor:true,cursor:"100"};const priorReturn=mount.restoreViewerAsset(priorItem.asset_id,priorItem.anchor);await Promise.resolve();
  const newestNav=mount.viewerNavigation({asset_id:1,anchor:"a1"});newestNav.bind(outsideViewer);await settle();await settle();
  newestNav.select("2");const newestItem=newestNav.current();newestNav.dispose();lastScrolled=null;
  await mount.restoreViewerAsset(newestItem.asset_id,newestItem.anchor);assert.equal(lastScrolled,"2");
  pending.resolve();await priorReturn;pending=null;
  assert.equal(lastScrolled,"2","an older in-flight return cannot override the later viewer's position");
  await mount.reset();await mount.append();
  const firstBridgeNav=mount.viewerNavigation({asset_id:100,anchor:"a100"});firstBridgeNav.bind(outsideViewer);await settle();await settle();
  firstBridgeNav.select("135");const firstBridgeItem=firstBridgeNav.current();firstBridgeNav.dispose();
  pending={holdCursor:true,cursor:"100"};const firstBridge=mount.restoreViewerAsset(firstBridgeItem.asset_id,firstBridgeItem.anchor);await Promise.resolve();
  const nextBridgeNav=mount.viewerNavigation({asset_id:100,anchor:"a100"});nextBridgeNav.bind(outsideViewer);await settle();await settle();
  nextBridgeNav.select("140");const nextBridgeItem=nextBridgeNav.current();nextBridgeNav.dispose();
  const nextBridge=mount.restoreViewerAsset(nextBridgeItem.asset_id,nextBridgeItem.anchor);lastScrolled=null;pending.resolve();pending=null;
  assert.equal(await firstBridge,null);assert.ok(await nextBridge);
  assert.equal(lastScrolled,"140","queued last-viewed target wins over the earlier bridge");
  await mount.reset();for(let i=1;i<30;i++)await mount.append();
  const recycledNav=mount.viewerNavigation({asset_id:1451,anchor:"a1451"});
  recycledNav.bind(outsideViewer);await settle();await settle();
  for(let i=0;i<450;i++){await recycledNav.previous();for(let j=0;j<12;j++)await Promise.resolve();}
  const recycledItem=recycledNav.current();assert.equal(recycledItem.asset_id,1001);
  recycledNav.dispose();lastScrolled=null;
  assert.ok(await mount.restoreViewerAsset(recycledItem.asset_id,recycledItem.anchor));
  assert.equal(lastScrolled,"1001","long backward return restores recycled target");
  await mount.reset();for(let i=1;i<30;i++)await mount.append();
  rectPositions={1451:100,1452:1200,1453:180};
  const nav=mount.viewerNavigation({asset_id:1451,anchor:"a1451"});
  const viewer={dialog:{open:true},setPosition(){},setNavigationEnabled(){},setAsset(){},setNote(){}};
  nav.bind(viewer);await settle();await settle();
  await nav.next();assert.equal(nav.current().asset_id,1452);
  scrollDelta=null;lastScrolled=null;const noExtra=calls.length;
  await mount.restoreViewerAsset(1452,"a1452");
  assert.equal(lastScrolled,"1452","offscreen last photo is scrolled into view");
  assert.equal(scrollDelta,null,"offscreen target must not reuse the previous photo's top");
  assert.equal(calls.length,noExtra,"a live target does not request another page");
  nav.select("1453");assert.equal(nav.current().asset_id,1453);
  layoutOffset=17;scrollDelta=null;await mount.restoreViewerAsset(1453,"a1453");
  assert.equal(scrollDelta,17,"visible selected photo keeps its own viewport position");
  layoutOffset=0;nav.select("1452");nav.select("1453");window.innerWidth=800;
  scrollDelta=null;lastScrolled=null;await mount.restoreViewerAsset(1453,"a1453");
  assert.equal(scrollDelta,null,"changed viewport does not reuse a saved pixel position");
  assert.equal(lastScrolled,"1453","changed viewport makes the last photo visible");window.innerWidth=1000;
  nav.dispose();assert.equal(await nav.reopen(viewer,1453),true);await settle();await settle();
  assert.equal(nav.needsRestore(),false,"Forward reopen starts a new viewer session");
  nav.select("1451");assert.equal(nav.current().asset_id,1451);
  assert.equal(nav.needsRestore(),true,"returning to original A after reopening at B still restores A");
  nav.dispose();rectPositions={};
  mount.viewerNavigation({asset_id:1451,anchor:"a1451"});
  layoutOffset=17;await mount.restoreViewerAsset(1451,"a1451");assert.equal(scrollDelta,17,"same-layout return compensates the original viewport position");layoutOffset=0;
  const before=mount.snapshot(), start=calls.length;
  const card=await mount.restoreViewerAsset(451,"a451");
  assert.ok(card);assert.equal(calls.length,start+1);assert.equal(calls.at(-1).anchor,"a451");
  assert.equal(mount.snapshot().generation,before.generation);assert.equal(mount.snapshot().loadedPages,30);
  assert.ok(mount.snapshot().activePages<=8);assert.equal(host.querySelectorAll(".photo-timeline__spacer").length,2);
  await mount.append();assert.equal(calls.at(-1).cursor,"1500");
  const direct=calls.length;await mount.restoreViewerAsset(1501,"a1501");assert.equal(calls.length,direct);
  await mount.restoreViewerAsset(1101,"a1101");
  assert.equal(host.querySelectorAll(".photo-timeline__heading").length,1,"adjacent same-day restored pages share one heading");
  // A normal append may recycle the intervening page and merge both spacers.
  await mount.reset();for(let i=1;i<30;i++)await mount.append();
  await mount.restoreViewerAsset(451,"a451");
  const mergedBlock=host.querySelectorAll(".photo-timeline__spacer").find(block=>block.parts.some(part=>part.number===12));
  pending={};const merging=mount.restoreViewerAsset(551,"a551");await Promise.resolve();
  await mount.append();assert.equal(mergedBlock.parent,null,"append really merged away the captured block");pending.resolve();assert.ok(await merging,"restoration follows the descriptor after spacer merge");pending=null;
  revision=2;const mismatch=await mount.restoreViewerAsset(601,"a601");assert.equal(mismatch,null);assert.equal(mount.snapshot().loadedPages,31);
  assert.match(host.querySelector(".photo-timeline__status").textContent,/变化/);
  revision=1;await mount.reset();for(let i=1;i<64;i++)await mount.append();
  pending={};const protectedRecovery=mount.restoreViewerAsset(1,"a1");await Promise.resolve();
  await mount.append();assert.equal(mount.snapshot().anchorPages,64);
  pending.resolve();assert.ok(await protectedRecovery,"in-flight descriptor survives the 64-page eviction");pending=null;
  await mount.reset();for(let i=1;i<100;i++)await mount.append();
  assert.equal(mount.snapshot().anchorPages,64);
  const oldGeneration=mount.snapshot().generation;
  const parts=host.querySelectorAll(".photo-timeline__spacer").flatMap(block=>block.parts);
  assert.ok(parts.length<=73,"compressed ranges and retained descriptors remain bounded");
  const coarseRanges=parts.filter(part=>part.coarse);
  assert.ok(coarseRanges.length<=4,"coarse boundaries remain bounded");
  assert.ok(Math.max(...coarseRanges.map(part=>part.count))<=600,"old timeline pages keep distributed boundaries");
  const coarseEnd=parts.find(part=>part.coarse).end;
  const coarseStart=calls.length;window.scrollY=99;events.scroll();await settle();
  assert.ok(calls.some(call=>call.before_anchor === coarseEnd), "old compressed interval is recovered from its end");
  for (const page of host.querySelectorAll(".photo-timeline__page")) {
    const next = page.nextElementSibling;
    if (next && next.classList.contains("photo-timeline__page")) {
      assert.equal(next.querySelectorAll(".photo-timeline__heading").length, 0,
        "same-day coarse recovery does not duplicate the adjacent heading");
    }
  }
  assert.ok(calls.length-coarseStart<=8, "one scroll does not start an unbounded recovery cascade");
  const rendered=host.querySelectorAll(".photo-timeline__item");
  assert.ok(rendered.length <= 400, "rendered pages stay bounded");
  assert.equal(new Set(rendered.map(item=>item.dataset.assetId)).size, rendered.length, "recovery never duplicates visible assets");
  assert.equal(mount.snapshot().generation,oldGeneration);
  assert.ok(mount.snapshot().anchorPages<=64 && mount.snapshot().activePages<=8);
  window.innerHeight=1;const forwardStart=calls.length;window.scrollY=100;events.scroll();await settle();
  assert.ok(calls.slice(forwardStart).some(call=>call.anchor === "a1"), "forward recovery reads the compressed start");
  window.innerHeight=800;
  await mount.restoreViewerAsset(1,"a1");
  assert.equal(mount.snapshot().generation,oldGeneration,"automatically recovered photo retains the timeline");
  await mount.reset();for(let i=1;i<100;i++)await mount.append();
  pending={holdCoarse:true};window.scrollY=99;events.scroll();await Promise.resolve();
  assert.equal(typeof pending.resolve,"function","coarse request is in flight");
  const releaseCoarse=pending.resolve;await mount.reset();pending=null;releaseCoarse();await settle();
  assert.equal(mount.snapshot().loadedPages,1,"late coarse recovery cannot enter the new timeline");
  await mount.reset();for(let i=1;i<12;i++)await mount.append();
  pending={};const oldLocal=mount.restoreViewerAsset(1,"a1"), newLocal=mount.restoreViewerAsset(51,"a51");
  pending.resolve();pending=null;assert.equal(await oldLocal,null,"superseded local return does not change the timeline");
  assert.ok(await newLocal,"new target is restored after the earlier request finishes");
  assert.ok(host.querySelector('.photo-timeline__item[data-asset-id="51"]'));
  await mount.reset();for(let i=1;i<12;i++)await mount.append();
  pending={};const stale=mount.restoreViewerAsset(1,"a1"), same=mount.restoreViewerAsset(1,"a1");
  const requestCount=calls.length, queued=mount.restoreViewerAsset(51,"a51");
  assert.equal(calls.length,requestCount,"a newer restoration waits for the running request");
  await Promise.resolve();
  const switched=mount.setScope({kind:"source",source_id:9});
  pending.resolve();await stale;await same;await queued;await switched;
  assert.equal(mount.snapshot().scope.source_id,9);
  assert.equal(mount.snapshot().loadedPages,1,"late restoration cannot enter new scope");pending=null;
  await mount.reset();for(let i=1;i<30;i++)await mount.append();
  const finalNav=mount.viewerNavigation({asset_id:1101,anchor:"a1101"});finalNav.bind(viewer);
  await settle();await settle();finalNav.select("1051");
  const finalItem=finalNav.current(), finalValid=finalNav.valid(), finalGeneration=mount.snapshot().generation;
  assert.equal(finalItem.asset_id,1051);assert.equal(finalValid,true);finalNav.dispose();
  const localStart=calls.length;assert.ok(await mount.restoreViewerAsset(finalItem.asset_id,finalItem.anchor));
  assert.equal(calls.length,localStart+1,"last viewed recycled page needs just one local request");
  assert.equal(mount.snapshot().generation,finalGeneration,"last viewed recovery does not reset the timeline");
  clearTimeout(watchdog);
})().catch(error=>{console.error(error);process.exitCode=1;});
