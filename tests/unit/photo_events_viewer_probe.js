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
let failList=false, viewerOptions, validNavigation, navigationEnabled=true, detailsOpened=0;
const detailsButton={disabled:false,setAttribute(){}};
const detailsPanel={hidden:false};
const handle={dialog:{open:true,querySelector(selector){return selector==='.photo-viewer-details' ? detailsButton : selector==='.photo-viewer-full-details' ? detailsPanel : null;}},
  setNavigationEnabled(left,right){navigationEnabled=left || right;}};
const window = {scrollY:0, scrollTo(){}, requestAnimationFrame(fn){fn();}, location:{href:"http://127.0.0.1/?view=memories&section=events"},
  history:{pushState(){}}, PhotoMemoriesUI:{tile(asset, open){const el=element(); el.listeners.click=()=>open(asset); return el;}},
  AIPhotoInfo:{open(id, options){viewerOptions=options; return handle;},navigateToDetails(){detailsOpened++;}}, crypto:{randomUUID(){return "id";}}};
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-events.js", "utf8"),
  {window, document, AbortController, URL, setTimeout, clearTimeout, console});
listeners.DOMContentLoaded();
const a={event_id:'A',kind:'activity',start_date:'2024-01-01',end_date:'2024-01-01',count:1,preview:[1]};
const request=(path)=>{
  if(path.includes('/A/assets')) return Promise.resolve({body:{event:a,assets:[{asset_id:1,media_type:'video'}],next_cursor:null}});
  if(failList) return Promise.reject({status:503,message:'busy'});
  if(path === '/memories/events/A') return Promise.resolve({body:{event:a}});
  return Promise.resolve({body:{events:[a],complete:true,can_scan_older:false}});
};
const navigationFactory=(items, valid)=>{validNavigation=valid; return {changed(){}};};
window.PhotoEventsUI.enter(request,()=>true,'A',navigationFactory);
setTimeout(()=>{
  elements['photo-events-assets'].children[0].listeners.click();
  assert.strictEqual(viewerOptions.mediaType,'video');
  assert(validNavigation());
  document.hidden=true; listeners.visibilitychange();
  assert.strictEqual(validNavigation(),false,'navigation invalid while backgrounded');
  assert.strictEqual(navigationEnabled,false,'viewer navigation disabled');
  assert.strictEqual(detailsButton.disabled,true,'full details disabled');
  assert.strictEqual(detailsPanel.hidden,true,'old full details hidden');
  viewerOptions.onOpenFullDetails(1); assert.strictEqual(detailsOpened,0);
  failList=true; document.hidden=false; listeners.visibilitychange();
  assert.strictEqual(validNavigation(),false,'pending revalidation is invalid');
  viewerOptions.onOpenFullDetails(1); assert.strictEqual(detailsOpened,0);
  setTimeout(()=>{
    assert.strictEqual(validNavigation(),false,'failed revalidation stays invalid');
    assert.strictEqual(detailsButton.disabled,true);
    viewerOptions.onOpenFullDetails(1); assert.strictEqual(detailsOpened,0);
  },20);
},20);
