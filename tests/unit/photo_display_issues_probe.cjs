const fs = require("fs"), vm = require("vm"), assert = require("node:assert/strict");
class Element {
  constructor(tag) { this.tagName=tag; this.children=[]; this.events={}; this.attrs={}; this.dataset={}; this.style={}; this.className=""; this.hidden=false; this.disabled=false; this.value=""; this.textContent="";
    this.classList={add:()=>{}, remove:()=>{}, contains:()=>false, toggle:()=>{}}; }
  append(...nodes) { for (const n of nodes) { if (n) { this.children.push(n); n.parent=this; } } }
  replaceChildren(...nodes) { this.children=[]; this.append(...nodes); }
  replaceChild(next, old) { const index=this.children.indexOf(old); if(index>=0){this.children[index]=next;next.parent=this;} }
  remove() { if (this.parent) this.parent.children=this.parent.children.filter(x=>x!==this); }
  addEventListener(name, fn) { this.events[name]=fn; }
  setAttribute(name, value) { this.attrs[name]=String(value); }
  querySelectorAll() { return []; }
  querySelector() { return null; }
  getBoundingClientRect() { return {top:0,bottom:20,height:20}; }
}
const calls = [], events = {}, storage = {};
const window = {localStorage:{getItem:k=>storage[k]||null,setItem:(k,v)=>{storage[k]=v;}}, addEventListener:(n,f)=>{events[n]=f;}, removeEventListener:()=>{},
  requestAnimationFrame:()=>null, innerHeight:800, scrollY:0};
const document = {cookie:"", createElement:t=>new Element(t), activeElement:null};
let issueCalls=0;
const fetch = async path => { calls.push(String(path)); return {ok:true,json:async()=>String(path).includes("display-issues")
  ? (++issueCalls === 1 ? {items:[],cursor:"next",complete:false,incomplete:false,checked_assets:3} : {items:[{asset_id:7,verification_key:"a".repeat(64),time_label:"曾生成失败 · 待确认"}],cursor:null,complete:true,incomplete:false,checked_assets:8})
  : {years:[],months:[],counts:{},catalog_filter_revision:1}}; };
const context = {window,document,fetch,URLSearchParams,AbortController,URL,Promise,console,CSS:{escape:String},setTimeout,clearTimeout};
vm.createContext(context);
vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),context);
const host=new Element("div"); let opened=0, onSuccess=null;
const owner=context.window.PhotoTimeline.mount({host,deferInitialLoad:true,showDisplayIssues:true,scope:{kind:"source",source_id:3},
  adapter:{renderAsset:item=>{const card=new Element("button");card.dataset.assetId=String(item.asset_id);return card;},openDisplayIssue:(item,_card,done)=>{opened=item.asset_id;onSuccess=done;}}});
(async()=>{
  const buckets=host.children.find(x=>x.className==="photo-timeline__buckets");
  const entry=buckets.children.find(x=>x.textContent==="无法浏览");
  assert.ok(entry); assert.equal(calls.length,0,"opening normal browse does not inspect failures");
  entry.events.click();
  await new Promise(resolve=>setTimeout(resolve,20));
  assert.equal(calls.length,2); assert.match(calls[0],/display-issues\?source_id=3/);
  const panel=host.children.find(x=>x.className==="photo-timeline__issues");
  assert.equal(panel.hidden,false); assert.equal(entry.attrs["aria-pressed"],"true");
  assert.match(panel.children[0].textContent,/已检查完.*共核对 8 个照片记录/);
  const card=panel.children[1].children[0].children[0]; card.events.click(); assert.equal(opened,7);
  onSuccess(); assert.equal(panel.children[1].children.length,0);
  entry.events.click(); for(let i=0;i<12;i++) await Promise.resolve();
  assert.equal(panel.children[1].children.length,0,"success stays removed on reopening the list");
  buckets.children.find(x=>x.dataset.bucket==="all").events.click();
  assert.equal(panel.hidden,true); assert.equal(entry.attrs["aria-pressed"],"false");
  issueCalls=0; entry.events.click();
  for(let i=0;i<12;i++) await Promise.resolve();
  buckets.children.find(x=>x.dataset.bucket==="all").events.click();
  const afterLeaving=calls.filter(x=>x.includes("display-issues")).length;
  await new Promise(resolve=>setTimeout(resolve,20));
  assert.equal(calls.filter(x=>x.includes("display-issues")).length,afterLeaving,"leaving stops automatic checks");
  owner.dispose();
})().catch(error=>{ console.error(error); process.exitCode=1; });
