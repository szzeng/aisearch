"use strict";
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
const source = fs.readFileSync("src/photo_search/web/photo-timeline.js", "utf8");
let timers = new Map(), serial = 0, resolve, scrolled = 0, epoch = 1;
const card = {getBoundingClientRect:()=>({top:50,bottom:100})};
const root = {innerWidth:800, innerHeight:600, setTimeout(fn){timers.set(++serial,fn);return serial;},
  clearTimeout(id){timers.delete(id);}, addEventListener(){}, removeEventListener(){}, scrollBy(){scrolled++;}};
const context = {root, Promise, Number, Math}; vm.createContext(context);
vm.runInContext(source.slice(source.indexOf("  function recheckReturn("), source.indexOf("  root.PhotoTimeline =")), context);
const owner = {returnStamp:()=>({generation:1,returnEpoch:1,viewerSessionEpoch:epoch}),viewerFocusTarget:()=>card};
(async()=>{
 const pending = new Promise(r=>resolve=r);
 context.recheckReturn(owner, 1, pending, ()=>true);
 epoch++; resolve(card); await Promise.resolve(); await Promise.resolve();
 assert.equal(timers.size,0,"reopened session cancels an old unresolved return check");
 assert.equal(scrolled,0);
})().catch(e=>{console.error(e);process.exitCode=1});
