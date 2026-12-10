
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
  setAttribute(k,v){this.attrs[k]=String(v);}
  getBoundingClientRect(){let n=this;while(n&&!n.dataset.page)n=n.parent;const top=(n?(Number(n.dataset.page)-30)*100:0)+layoutOffset;return{top,bottom:top+20,height:20};}
  querySelectorAll(selector){const match=selector.match(/^\.([\w-]+)(?:\[data-asset-id="([^"]+)"\])?$/), cls=match&&match[1],found=[];const visit=n=>{for(const c of n.children){if(cls&&c.classList.contains(cls)&&(!match[2]||c.dataset.assetId===match[2]))found.push(c);visit(c);}};visit(this);return found;}
  querySelector(s){return this.querySelectorAll(s)[0]||null;}
}
let page=0, calls=[], revision=1, pending=null, layoutOffset=0, scrollDelta=null;
const window={innerWidth:1000,innerHeight:800,localStorage:{getItem(){return null;},setItem(){}},addEventListener(){},removeEventListener(){},scrollBy(_x,y){scrollDelta=y;},requestAnimationFrame:fn=>fn()};
const document={cookie:"",activeElement:null,createElement:t=>new Element(t)};
const fetch=async path=>({ok:true,json:async()=>String(path).includes("/periods")?{years:[],months:[],counts:{effective_total:70,trusted:70,unknown:0,pending:0},catalog_filter_revision:1}:{assets:[],catalog_filter_revision:1}});
const context={window,document,fetch,URLSearchParams,AbortController,URL,Promise,console,CSS:{escape:String},setTimeout,clearTimeout};
vm.createContext(context);vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),context);
const host=new Element("div"),mount=context.window.PhotoTimeline.mount({host,scope:{kind:"all"},adapter:{fetchPage:async params=>{
  calls.push(params);let id=params.anchor?Number(params.anchor.slice(1)):(params.cursor?Number(params.cursor)+1:1);
  if(params.anchor&&pending)await new Promise(resolve=>pending.resolve=resolve);
  page=Math.max(page,Math.ceil(id/50));const rows=Array.from({length:50},(_,i)=>({asset_id:id+i,anchor:"a"+(id+i),group_key:"2022-01-01",date_state:"trusted"}));
  return{assets:rows,next_cursor:id+49<3500?String(id+49):null,catalog_filter_revision:revision};
},renderAsset:item=>{const card=new Element("button");card.className="photo-timeline__card";card.scrollIntoView=()=>{};return card;}}});
const settle=async()=>{for(let i=0;i<8;i++)await Promise.resolve();await new Promise(resolve=>setTimeout(resolve,0));};
const watchdog=setTimeout(()=>{console.error("async scenario timed out");process.exit(1);},9000);
(async()=>{await settle();for(let i=1;i<30;i++)await mount.append();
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
  await mount.reset();for(let i=1;i<70;i++)await mount.append();
  assert.equal(mount.snapshot().anchorPages,64);
  const oldGeneration=mount.snapshot().generation;
  await mount.restoreViewerAsset(1,"a1");
  assert.equal(mount.snapshot().generation,oldGeneration+1,"evicted descriptor uses safe anchor fallback");
  await mount.reset();for(let i=1;i<12;i++)await mount.append();
  pending={};const stale=mount.restoreViewerAsset(1,"a1"), same=mount.restoreViewerAsset(1,"a1");
  const requestCount=calls.length;assert.equal(await mount.restoreViewerAsset(51,"a51"),null);
  assert.equal(calls.length,requestCount,"only one local restoration request may run");
  await Promise.resolve();
  const switched=mount.setScope({kind:"source",source_id:9});
  pending.resolve();await stale;await same;await switched;
  assert.equal(mount.snapshot().scope.source_id,9);
  assert.equal(mount.snapshot().loadedPages,1,"late restoration cannot enter new scope");clearTimeout(watchdog);
})().catch(error=>{console.error(error);process.exitCode=1;});
