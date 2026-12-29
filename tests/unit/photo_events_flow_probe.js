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
let viewer = 0, saved = null, requests = [];
const window = {scrollY:0, scrollTo(){}, requestAnimationFrame(fn){fn();}, location:{href:"http://127.0.0.1/?view=memories&section=events"},
  history:{pushState(){}}, PhotoMemoriesUI:{tile(asset, open, options){assert(options.hideLocation); const el=element(); el.listeners.click=()=>open(asset); return el;}},
  AIPhotoInfo:{open(){viewer++;}, actionDialog(){return Promise.resolve("旅程");}}, crypto:{randomUUID(){return "test-id";}}};
const sandbox = {window, document, AbortController, URL, setTimeout, clearTimeout, console};
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-events.js", "utf8"), sandbox);
listeners.DOMContentLoaded();
const event = {event_id:"event1", kind:"activity", start_date:"2024-01-01", end_date:"2024-01-01", count:101, preview:[1]};
const request = (path, options) => {if (path === '/memories/events/' + encodeURIComponent(event.event_id)) return Promise.resolve({body:{event}});
  requests.push(path);
  if (path.endsWith('/save')) {saved=options.body; return Promise.resolve({body:{ok:true}});}
  if (path.includes('/assets')) {
    const second=path.includes('cursor=');
    const tail=path.includes('cursor=tail');
    return Promise.resolve({body:{event, assets:tail ? [] : [{asset_id:second ? 2 : 1,display_time:{value:second?'2024-01-01T12:00:00':'2024-01-02T12:00:00'}}], next_cursor:tail ? null : second ? 'tail' : 'next'}});
  }
  return Promise.resolve({body:{events:[event],complete:true,can_scan_older:false}});
};
window.PhotoEventsUI.enter(request, ()=>true, null, ()=>({changed(){}}));
setTimeout(()=>{
  elements['photo-events-list'].children[0].children[1].children[0].children[0].listeners.click();
  setTimeout(()=>{
    assert.strictEqual(elements['photo-events-assets'].children.length, 2);
    assert.strictEqual(elements['photo-events-assets'].children[0].textContent, '2024-01-02');
    elements['photo-events-assets'].children[1].listeners.click();
    assert.strictEqual(viewer, 1, 'uses shared viewer');
    elements['photo-events-more'].listeners.click();
    setTimeout(()=>{
      assert.strictEqual(elements['photo-events-assets'].children.length, 4, 'new day appends to timeline');
      assert.strictEqual(elements['photo-events-previous'].hidden, true);
      elements['photo-events-more'].listeners.click();
      setTimeout(()=>{
        assert.strictEqual(elements['photo-events-assets'].children.length, 4, 'empty tail preserves timeline');
        assert.strictEqual(elements['photo-events-more'].hidden, true);
        assert.equal(elements['photo-events-save'].textContent,'保存整个事件（101 项）');
        elements['photo-events-save'].listeners.click();
        setTimeout(()=>{
          assert.deepStrictEqual(JSON.parse(JSON.stringify(saved)), {name:'旅程',create_request_id:'test-id'});
          assert(requests.some(path=>path.endsWith('/save')));
        }, 15);
      },15);
    }, 15);
  }, 15);
}, 15);
