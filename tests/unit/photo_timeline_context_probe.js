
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
let splitDayAt=Infinity, targetStatus="found", page=0, calls=[], revision=1, pending=null, failureCode=null, layoutOffset=0, scrollDelta=null, lastScrolled=null, rectPositions={};
const events={};
const window={scrollY:100,innerWidth:1000,innerHeight:800,localStorage:{getItem(){return null;},setItem(){}},addEventListener(n,fn){events[n]=fn;},removeEventListener(){},scrollBy(_x,y){scrollDelta=y;},requestAnimationFrame:fn=>{fn();return null;}};
const document={cookie:"",activeElement:null,createElement:t=>new Element(t)};
let periodRequests=0;
const fetch=async path=>(periodRequests+=String(path).includes("/periods")?1:0, {ok:true,json:async()=>String(path).includes("/periods")?{years:[],months:[],counts:{effective_total:70,trusted:70,unknown:0,pending:0},catalog_filter_revision:1}:{assets:[],catalog_filter_revision:1}});
const context={window,document,fetch,URLSearchParams,AbortController,URL,Promise,console,CSS:{escape:String},setTimeout,clearTimeout};
vm.createContext(context);vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),context);
const host=new Element("div"),mount=context.window.PhotoTimeline.mount({host,deferInitialLoad:true,scope:{kind:"all"},adapter:{fetchPage:async params=>{
  calls.push(params);const size=Number(params.limit||50);let id=params.anchor?Number(params.anchor.slice(1)):(params.before_anchor?Math.max(1,Number(params.before_anchor.slice(1))-size+1):(params.before_cursor?Math.max(1,Number(params.before_cursor.slice(1))-size):(params.cursor?(String(params.cursor).startsWith("a")?Number(params.cursor.slice(1)):Number(params.cursor))+1:1)));
  if(failureCode){const error=new Error("图库正在扫描或同步，请完成后重新打开文件夹。");error.code=failureCode;failureCode=null;throw error;}
  if(params.target_asset_id) id=Number(params.target_asset_id)-25;
  if(pending&&((pending.holdTarget&&params.target_asset_id)||(pending.holdCoarse&&params.before_anchor)||params.anchor||(pending.holdCursor&&params.cursor&&(!pending.cursor||params.cursor===pending.cursor))))await new Promise(resolve=>pending.resolve=resolve);
  page=Math.max(page,Math.ceil(id/50));const rows=Array.from({length:size},(_,i)=>({asset_id:id+i,anchor:"a"+(id+i),group_key:id+i<splitDayAt?"2022-01-01":"2021-12-31",date_state:"trusted"}));
  return{assets:rows,next_cursor:id+49<6000?String(id+49):null,previous_cursor:(params.before_cursor || params.target_asset_id) && id>1 ? "a"+id : null,target_status:params.target_asset_id ? targetStatus : undefined,catalog_filter_revision:revision};
},renderAsset:item=>{const card=new Element("button");card.className="photo-timeline__card";card.scrollIntoView=()=>{lastScrolled=String(item.asset_id);};return card;}}});

(async()=>{
 assert.equal(calls.length,0); assert.equal(periodRequests,0);
 await mount.locateScope({kind:"source",source_id:9,directory_path:"a",include_descendants:false},1000);
 assert.equal(periodRequests,0,"target opening does not request exact date totals");
 assert.equal(calls.length,1,"target opening makes one page request");
 assert.equal(calls.at(-1).target_asset_id,"1000"); assert.equal(calls.at(-1).directory_path,"a");
 assert.ok(host.querySelector('[data-asset-id="1000"]')); assert.equal(lastScrolled,"1000");
 const previous=host.children.find(x=>x.className==="photo-timeline__previous"); assert.equal(previous.hidden,false);
 previous.events.click(); for(let i=0;i<12;i++) await Promise.resolve();
 assert.equal(calls.at(-1).before_cursor,"a975");
 assert.equal(host.querySelectorAll(".photo-timeline__heading").length,1,"prepending keeps one same-day heading");
 assert.deepEqual(host.querySelectorAll(".photo-timeline__item").map(n=>Number(n.dataset.assetId)),
   Array.from({length:100},(_,i)=>925+i),"the two batches stay in order");
 assert.ok(host.querySelector('[data-asset-id="925"]'));
 assert.ok(host.querySelector('[data-asset-id="1000"]'));
 lastScrolled=null; pending={holdTarget:true};
 const slow=mount.locateScope({kind:"all"},1200); await Promise.resolve();
 events.wheel(); pending.resolve(); await slow; pending=null;
 assert.equal(lastScrolled,null,"user input prevents a delayed target scroll");
 targetStatus="excluded"; await mount.locateScope({kind:"all"},1250);
 assert.equal(host.querySelector(".photo-timeline__status").textContent,"当前照片不在所选范围。");
 targetStatus="invalid"; await mount.locateScope({kind:"all"},1250);
 assert.equal(host.querySelector(".photo-timeline__status").textContent,"当前照片已失效。");
 targetStatus="found"; pending={holdTarget:true}; const stale=mount.locateScope({kind:"all"},1300); await Promise.resolve();
 const current=mount.setScope({kind:"source",source_id:7}); pending.resolve(); await stale; await current; pending=null;
 assert.equal(mount.snapshot().scope.source_id,7); assert.equal(host.querySelector('[data-asset-id="1300"]'),null);
 await mount.locateScope({kind:"source",source_id:9,directory_path:"a"},1000);
 lastScrolled=null; failureCode="TEMPORARY"; await mount.locateScope({kind:"all",context_time:true,capture_from:"2024-01-01",capture_to_exclusive:"2024-01-02"},1100);
 assert.equal(host.querySelector(".photo-timeline__basis").hidden,true);
 assert.equal(host.querySelector(".photo-timeline__buckets").hidden,true);
 assert.equal(host.querySelector(".photo-timeline__buckets").style.display,"none");
 const retryInitial=host.querySelector(".photo-timeline__retry"); await retryInitial.events.click();
 assert.equal(lastScrolled,"1100","retry actually scrolls to the failed target");
 assert.equal(host.querySelector('[data-asset-id="1100"]').style.outline,"2px solid var(--accent, #377dff)");
 await mount.locateScope({kind:"all",context_time:true,effective_from:"2024-01-01",effective_to_exclusive:"2024-01-02"},1100);
 assert.equal(calls.at(-1).time_basis,"effective");
 assert.equal(calls.at(-1).effective_from,"2024-01-01");
 await mount.locateScope({kind:"source",source_id:9,directory_path:"a"},1000);
 assert.equal(host.querySelector(".photo-timeline__basis").hidden,false);
 const periodsBeforeRetry=periodRequests;
 failureCode="FOLDER_SCAN_IN_PROGRESS"; previous.events.click(); for(let i=0;i<12;i++) await Promise.resolve();
 assert.match(host.querySelector(".photo-timeline__status").textContent,/扫描或同步/);
 const retry=host.querySelector(".photo-timeline__retry"); assert.equal(retry.hidden,false);
 lastScrolled=null; await retry.events.click(); assert.equal(calls.at(-1).target_asset_id,"1000");
 assert.equal(lastScrolled,"1000","reopening after pause scrolls and highlights the recovered target");
 assert.equal(periodRequests,periodsBeforeRetry,"retrying a folder does not request exact date totals");
 await mount.locateScope({kind:"source",source_id:9,directory_path:"a"},1000,
   {timeBasis:"library",groupBy:"month",bucket:"all",year:2022,month:3});
 assert.equal(calls.at(-1).time_basis,"library");assert.equal(calls.at(-1).group_by,"month");
 assert.equal(calls.at(-1).year,"2022");assert.equal(calls.at(-1).month,"3");
 layoutOffset=4100; // The viewport follows the prepended pages.
 for(let n=0;n<10;n++){previous.events.click();for(let j=0;j<12;j++) await Promise.resolve();}
 const pages=host.querySelectorAll(".photo-timeline__page").map(x=>x.dataset.page);
 assert.equal(new Set(pages).size,pages.length,"recycled pages never reuse a live page number");
 const grid=host.querySelector(".photo-timeline__groups");
 assert.ok(grid.children.at(-1).parts,"reverse paging recycled the last batch");
 await mount.append();
 assert.equal(grid.children.at(-1).firstChild.dataset.group,"2022-01-01","a run after a spacer needs a heading");
 layoutOffset=0;
 pending={holdTarget:true}; const interrupted=mount.locateScope({kind:"source",source_id:8,directory_path:"gone"},1200); await Promise.resolve();
 const release= pending.resolve; mount.suspend(); const count=calls.length; mount.resume(true);
 assert.equal(calls.length,count,"resuming for a new scope must not replay the old request");
 pending=null; await mount.locateScope({kind:"source",source_id:9,directory_path:"new"},1000); release(); await interrupted;
 assert.equal(calls.length,count+1); assert.equal(mount.snapshot().scope.source_id,9);
 splitDayAt=73;
 await mount.reset();await mount.append();
 const second=grid.children[1];
 assert.equal(second.firstChild.dataset.assetId,"51","the next batch starts with a card, without a row break");
 assert.equal(second.children[21].dataset.assetId,"72");
 assert.equal(second.children[22].dataset.group,"2021-12-31","only a date change needs another heading");
 assert.equal(second.children[23].dataset.assetId,"73");
 mount.dispose();
})().catch(e=>{console.error(e);process.exitCode=1});
