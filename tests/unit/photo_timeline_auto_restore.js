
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
  getBoundingClientRect(){let n=this;while(n&&!n.dataset.page)n=n.parent;const top=(this.dataset.assetId && rectPositions[this.dataset.assetId] !== undefined ? rectPositions[this.dataset.assetId] : (n?(Number(n.dataset.page)-30)*100:0))+layoutOffset;return{top,bottom:top+20,height:20};}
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
 mount.dispose();assert.equal(events.scroll,undefined,"window listener removed");
 const scroller=new Element("div");scroller.scrollTop=100;scroller.getBoundingClientRect=()=>({top:100,bottom:900,height:800});
 const h2=new Element("div"), m2=window.PhotoTimeline.mount({host:h2,scrollRoot:scroller,adapter:{fetchPage:async params=>{let id=params.anchor?+params.anchor.slice(1):(params.cursor?+params.cursor+1:1);return {assets:Array.from({length:50},(_,i)=>({asset_id:id+i,anchor:"a"+(id+i),group_key:"2022-01-01"})),next_cursor:String(id+49),catalog_filter_revision:1};},renderAsset:()=>{let c=new Element("button");c.className="photo-timeline__card";return c;}}});
 await settle();for(let i=1;i<12;i++)await m2.append();
 const b2=h2.querySelector(".photo-timeline__spacer");b2.getBoundingClientRect=()=>({top:60,bottom:120,height:60});
 scroller.scrollTop=50;scroller.events.scroll();tick();await settle();
 assert.ok(h2.querySelector('.photo-timeline__item[data-asset-id="51"]'),"specified scroll root restores nearest page");
 m2.dispose();assert.equal(scroller.events.scroll,undefined);
})().catch(e=>{console.error(e);process.exitCode=1;});


