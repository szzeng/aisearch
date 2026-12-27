"use strict";
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
function setup(ignored, unchanged=false) {
  const elements = {}, listeners = {};
  function el() { return {hidden:false, disabled:false, textContent:"", children:[], listeners:{}, dataset:{},
    replaceChildren(){this.children=[]}, appendChild(x){this.children.push(x)}, append(...x){this.children.push(...x)},
    addEventListener(t,f){this.listeners[t]=f}, setAttribute(){}, querySelector(){return null}}; }
  const document = {hidden:false, querySelector(){return null}, addEventListener(t,f){listeners[t]=f},
    getElementById(n){return elements[n] || (elements[n]=el())}, createElement(){return el()}};
  const event = ignored ? {ignore_id:"100:200",kind:"activity",start:100,end:200,start_date:"2024-01-01",end_date:"2024-01-02",count:20,preview:[1]}
    : {event_id:"e",kind:"activity",start_date:"2024-01-01",end_date:"2024-01-02",count:20,preview:[1]};
  let mounted, viewerOptions, restoreCalls=[], checks=[], disposed=false, current=unchanged ? {asset_id:1,anchor:"old"} : {asset_id:42,anchor:"event-anchor"};
  const navigation={bind(){},current(){return current},valid(){return true},needsRestore(){return !unchanged},dispose(){disposed=true}};
  const target={id:"target"};
  const owner={reset(){},resume(){},suspend(){},dispose(){},viewerNavigation(){return navigation},viewerFocusTarget(){return target},
    restoreViewerAsset(id,anchor){restoreCalls.push([id,anchor]);return Promise.resolve(target)}};
  const window={scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},
    location:{href:ignored?"http://127.0.0.1/?view=memories&section=events&ignored=1&ignored_event=100%3A200":"http://127.0.0.1/?event=e"},
    history:{pushState(){},replaceState(){}},crypto:{randomUUID(){return "id"}},PhotoMemoriesUI:{tile(){return el()}},
    PhotoTimeline:{mount(opts){mounted=opts;return owner},recheckReturn(o,id,result,valid){checks.push({o,id,result,valid})}},
    AIPhotoInfo:{open(id,opts){viewerOptions=opts;return {dialog:{open:true}}}}};
  function request(path){if(path === "/memories/events/e" || path.endsWith("/ignored/100%3A200"))return Promise.resolve({body:{event}});
    return Promise.resolve({body:{events:[],complete:true,can_scan_older:false}});}
  vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-events.js","utf8"),{window,document,AbortController,URL,URLSearchParams,setTimeout,clearTimeout,console});
  listeners.DOMContentLoaded();window.PhotoEventsUI.enter(request,()=>true,ignored?null:"e");
  return {window,get mounted(){return mounted},get viewer(){return viewerOptions},get calls(){return restoreCalls},get checks(){return checks},get disposed(){return disposed},target};
}
const delay=()=>new Promise(resolve=>setTimeout(resolve,25));
(async()=>{for(const ignored of [false,true]){
 const s=setup(ignored);await delay();assert(s.mounted);
 s.mounted.adapter.onOpen({asset_id:1,anchor:"old",media_type:"photo"});assert(s.viewer);
 s.viewer.onClose();assert.deepEqual(s.calls,[[42,"event-anchor"]]);assert(s.disposed);
 assert.equal(s.viewer.returnFocus(42),null,"browser focus must not undo positioning");
 assert.equal(s.checks.length,1);assert(s.checks[0].valid());assert.equal(s.checks[0].id,42);
 s.window.PhotoEventsUI.stop();assert.equal(s.checks[0].valid(),false,"old event cannot restore after leaving");
}})().catch(e=>{console.error(e);process.exitCode=1});

(async()=>{for(const ignored of [false,true]) {
 const s=setup(ignored,true);await delay();
 s.mounted.adapter.onOpen({asset_id:1,anchor:"old",media_type:"photo"});
 s.viewer.onClose();
 assert.deepEqual(s.calls,[[1,"old"]],"unchanged viewer return must check original position");
}})().catch(e=>{console.error(e);process.exitCode=1});
