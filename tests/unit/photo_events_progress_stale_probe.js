"use strict";
const fs = require("fs"), vm = require("vm"), assert = require("assert");
const listeners = {}, elements = {};
function element() {
  return {hidden:false, disabled:false, textContent:"", children:[], listeners:{},
    replaceChildren(){this.children=[];}, appendChild(item){this.children.push(item);}, append(...items){this.children.push(...items);},
    addEventListener(type, fn){this.listeners[type]=fn;}, setAttribute(){}, querySelector(){return null;}};
}
const document = {hidden:false, addEventListener(type, fn){listeners[type]=fn;},
  getElementById(name){return elements[name] || (elements[name]=element());}, createElement(){return element();}};
const window = {scrollY:0, scrollTo(){}, requestAnimationFrame(fn){fn();}, location:{href:"http://127.0.0.1/?view=memories&section=events"},
  history:{pushState(){}}, PhotoMemoriesUI:{tile(){return element();}}, crypto:{randomUUID(){return "id";}}};
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-events.js", "utf8"),
  {window, document, AbortController, URL, setTimeout, clearTimeout, console});
listeners.DOMContentLoaded();
let reads=0, scans=0, finishRead;
const progress={checked_assets:10,eligible_photos:10,earlier_unknown:false,position_date:'2024-02-03',range_start_date:'2024-02-03',range_end_date:'2024-05-02'};
const oldEvent={event_id:'old',kind:'activity',start_date:'2024-04-01',end_date:'2024-04-01',count:20,preview:[1]};
const request=(path)=>{
  if(path.includes('/scan')){scans++;return Promise.reject({status:409,message:'图库已变化'});}
  reads++;
  if(reads===1) return Promise.resolve({body:{events:[oldEvent],complete:true,can_scan_older:true,progress}});
  return new Promise(resolve=>{finishRead=resolve;});
};
window.PhotoEventsUI.enter(request,()=>true,null,undefined,true);
setTimeout(()=>{
  assert.strictEqual(elements['photo-events-list'].children.length,1);
  assert.strictEqual(elements['photo-events-older'].hidden,false);
  elements['photo-events-older'].listeners.click();
  setTimeout(()=>{
    assert.strictEqual(scans,1);
    assert.strictEqual(elements['photo-events-list'].children.length,0,'stale event cards are removed');
    assert.strictEqual(elements['photo-events-progress'].hidden,true,'stale progress is hidden');
    assert.strictEqual(elements['photo-events-older'].hidden,true,'stale older button is hidden');
    finishRead({body:{events:[],complete:false,can_scan_older:true,progress:{...progress,checked_assets:0,eligible_photos:0,position_date:null}}});
    setTimeout(()=>{
      assert.strictEqual(scans,1,'refresh must not start an automatic scan');
      assert.strictEqual(elements['photo-events-continue'].hidden,false,'user can continue the new scan');
      assert.strictEqual(elements['photo-events-continue'].disabled,false);
      assert.strictEqual(elements['photo-events-older'].hidden,true);
      assert(elements['photo-events-status'].textContent.includes('暂停'));
    },20);
  },20);
},20);
