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
const sandbox = {window, document, AbortController, URL, setTimeout:fn=>setImmediate(fn), clearTimeout:clearImmediate, console};
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-events.js", "utf8"), sandbox);
listeners.DOMContentLoaded();
let scans = 0;
const request = path => { if (path.includes("/scan")) scans++; return Promise.resolve({body:{events:[],complete:false,can_scan_older:false}}); };
window.PhotoEventsUI.enter(request, ()=>true, null);
setTimeout(()=>{
  assert.strictEqual(scans, 4, "one entry must submit at most four batches");
  elements["photo-events-continue"].listeners.click();
  elements["photo-events-continue"].listeners.click();
  setTimeout(()=>{
    assert.strictEqual(scans, 8, "double click must not start overlapping scan sequences");
    document.hidden=true; listeners.visibilitychange();
    elements["photo-events-continue"].listeners.click();
    setTimeout(()=>{
      assert.strictEqual(scans, 8, "hidden page must not submit scans");
      document.hidden=false; listeners.visibilitychange();
      setTimeout(()=>{
        assert.strictEqual(scans, 8, "foreground revalidation must not resume scanning automatically");
        elements["photo-events-continue"].listeners.click();
        setTimeout(()=>{ assert.strictEqual(scans, 12, "manual continuation resumes scanning"); },25);
      },25);
    }, 25);
  }, 25);
}, 25);
