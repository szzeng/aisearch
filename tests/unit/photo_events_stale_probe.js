"use strict";
const fs = require("fs"), vm = require("vm"), assert = require("assert");
const listeners = {}, elements = {};
function element() {
  return {hidden:false, disabled:false, textContent:"", children:[], listeners:{}, dataset:{},
    replaceChildren(){this.children=[];}, appendChild(item){this.children.push(item);}, append(...items){this.children.push(...items);},
    addEventListener(type, fn){this.listeners[type]=fn;}, setAttribute(){}, querySelector(){return null;}};
}
const document = {hidden:false, addEventListener(type, fn){listeners[type]=fn;},
  getElementById(name){return elements[name] || (elements[name]=element());}, createElement(){return element();}};
let viewer = 0, failList = false;
const window = {scrollY:0, scrollTo(){}, requestAnimationFrame(fn){fn();}, location:{href:"http://127.0.0.1/?view=memories&section=events"},
  history:{pushState(){}}, PhotoMemoriesUI:{tile(asset, open){const el=element(); el.listeners.click=()=>open(asset); return el;}},
  AIPhotoInfo:{open(){viewer++;}}, crypto:{randomUUID(){return "id";}}};
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-events.js", "utf8"),
  {window, document, AbortController, URL, setTimeout, clearTimeout, console});
listeners.DOMContentLoaded();
const a={event_id:'A',kind:'activity',start_date:'2024-01-01',end_date:'2024-01-01',count:1,preview:[1]};
const b={event_id:'B',kind:'activity',start_date:'2024-01-02',end_date:'2024-01-02',count:1,preview:[2]};
const request=(path)=>{
  if(path.includes('/A/assets')) return Promise.resolve({body:{event:a,assets:[{asset_id:1}],next_cursor:null}});
  if(path.includes('/B/assets')) return Promise.reject({message:'expired'});
  if (failList) return Promise.reject({status:503,message:'busy'});
  if(path === '/memories/events/A') return Promise.resolve({body:{event:a}});
  if(path === '/memories/events/B') return Promise.resolve({body:{event:b}});
  return Promise.resolve({body:{events:[a,b],complete:true,can_scan_older:false}});
};
window.PhotoEventsUI.enter(request,()=>true,'A');
setTimeout(()=>{
  const old=elements['photo-events-assets'].children[0]; assert(old);
  failList=true;
  window.PhotoEventsUI.enter(request,()=>true,'A');
  assert.strictEqual(elements['photo-events-assets'].hidden,true,'same event hides photos while revalidating');
  assert.strictEqual(elements['photo-events-save'].disabled,true,'save disabled during revalidation');
  assert.strictEqual(elements['photo-events-detail-title'].hidden,true,'stale title hidden during revalidation');
  assert.strictEqual(elements['photo-events-more'].disabled,true,'paging disabled during revalidation');
  old.listeners.click(); assert.strictEqual(viewer,0,'unverified tile cannot open the viewer');
  setTimeout(()=>{
    assert.strictEqual(elements['photo-events-assets'].hidden,true,'failed revalidation remains hidden');
    assert.strictEqual(elements['photo-events-save'].disabled,true);
    assert.strictEqual(elements['photo-events-detail-title'].hidden,true);
    failList=false;
    window.PhotoEventsUI.enter(request,()=>true,'B');
    assert.strictEqual(elements['photo-events-assets'].children.length,0,'clear previous event immediately');
    old.listeners.click(); assert.strictEqual(viewer,0,'stale tile cannot open the viewer');
    setTimeout(()=>{
      assert.strictEqual(elements['photo-events-assets'].children.length,0,'failed replacement leaves no old photos');
      assert(elements['photo-events-status'].textContent.includes('expired'));
    },20);
  },20);
},20);
