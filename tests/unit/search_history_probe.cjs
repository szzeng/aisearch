const fs = require('fs'), vm = require('vm'), assert = require('assert');
class Element {
  constructor() { this.children=[]; this.listeners={}; this.hidden=false; this.style={}; this.isConnected=true; this.value=''; }
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  fire(name, extra={}) { for (const fn of this.listeners[name] || []) fn({target:this, preventDefault(){}, stopImmediatePropagation(){}, ...extra}); }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.append(node); }
  replaceChildren(...nodes) { this.children=nodes; }
  setAttribute() {} closest(){ return null; } contains(node){ return this === node || this.children.some(child => child.contains && child.contains(node)); }
  getClientRects(){return this.isConnected ? [1] : [];} getBoundingClientRect(){return {left:10,top:50,bottom:90,width:240};}
  remove(){this.isConnected=false;}
}
const document = new Element(); document.body=new Element(); document.createElement=()=>new Element(); document.createElementNS=()=>{const svg=new Element();Object.defineProperty(svg,'className',{set(){throw Error('SVGAnimatedString.className is read-only');}});return svg;};
let observer;
class MutationObserver { constructor(fn){this.fn=fn;observer=this;} observe(){} disconnect(){this.disconnected=true;} }
const data=new Map(), storage={getItem:k=>data.get(k)||null,setItem:(k,v)=>data.set(k,v)};
const window=new Element(); Object.assign(window,{localStorage:storage,innerWidth:400,innerHeight:600});
const ctx={window,document,MutationObserver,AbortController,WeakMap};vm.createContext(ctx);
vm.runInContext(fs.readFileSync('src/photo_search/web/search-history.js','utf8'),ctx);
const h=window.SearchHistory, input=new Element(), selected=[];
h.remember('global','first'); h.remember('global','second');
const mount=h.mount(input,{category:'global',select:value=>selected.push(value)}), panel=document.body.children[0];
input.fire('focus'); assert.equal(panel.hidden,false); assert.equal(panel.children.length,3);
panel.children[1].children[1].fire('click'); assert.equal(panel.hidden,false); assert.deepEqual(Array.from(h.read('global')),['first']); assert.deepEqual(selected,[]);
panel.children[1].children[0].fire('click'); assert.equal(panel.hidden,true); assert.deepEqual(selected,['first']);
input.fire('focus'); panel.children[0].children[1].fire('click'); assert.equal(panel.hidden,true); assert.deepEqual(Array.from(h.read('global')),[]);
h.remember('global','stale'); input.fire('focus'); h.write('global',[]); panel.children[1].children[0].fire('click'); assert.deepEqual(selected,['first']); assert.deepEqual(Array.from(h.read('global')),[]);
h.remember('global','long'); input.fire('focus'); input.fire('input'); assert.equal(panel.hidden,true);
input.fire('focus'); document.fire('keydown',{key:'Escape'}); assert.equal(panel.hidden,true);
input.fire('focus'); input.isConnected=false; observer.fn([{type:"childList",removedNodes:[input]}]); assert.equal(observer.disconnected,true); assert.equal(panel.isConnected,false);

let activeCategory='scope'; const secondInput=new Element(); h.write('global',[]); h.remember('scope','old'); h.remember('global','kept');
h.mount(secondInput,{category:()=>activeCategory,select:()=>{throw Error('stale selection must not run');}});
const secondPanel=document.body.children[1]; secondInput.fire('focus'); activeCategory='global'; secondPanel.children[0].children[1].fire('click');
assert.deepEqual(Array.from(h.read('global')),['kept']); assert.deepEqual(Array.from(h.read('scope')),['old']); assert.equal(secondPanel.hidden,true);
