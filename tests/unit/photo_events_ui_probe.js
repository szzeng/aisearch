"use strict";
const fs = require("fs"), vm = require("vm"), assert = require("assert");
const listeners = {}, elements = {}, timers = new Map(); let nextTimer = 0;
function element() { return {hidden:false, disabled:false, textContent:"", children:[], listeners:{},
  replaceChildren(){this.children=[]}, appendChild(item){this.children.push(item)}, append(...items){this.children.push(...items)},
  addEventListener(type, fn){this.listeners[type]=fn}, setAttribute(){}, querySelector(){return null}}; }
const document = {hidden:false, addEventListener(type, fn){listeners[type]=fn},
  getElementById(name){return elements[name] || (elements[name]=element())}, createElement(){return element()}};
const window = {scrollY:0, scrollTo(){}, requestAnimationFrame(fn){fn()}, location:{href:"http://127.0.0.1/?view=memories&section=events"},
  history:{pushState(){}}, PhotoMemoriesUI:{tile(){return element()}}, crypto:{randomUUID(){return "id"}}};
const later = (fn)=>{let id=++nextTimer; timers.set(id,fn); return id}, cancel = id=>timers.delete(id);
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-events.js", "utf8"),
  {window, document, AbortController, URL, setTimeout:later, clearTimeout:cancel, console});
listeners.DOMContentLoaded();
const flush = () => new Promise(resolve=>setImmediate(resolve));
let pending=[], requests=[], maxActive=0, active=0, count=0;
const response=(complete=false,paused_reason=null)=>({body:{events:[], complete, can_scan_older:!complete, paused_reason,
  progress:{checked_assets:count,eligible_photos:count,position_date:'2024-01-01',range_start_date:'2024-01-01',range_end_date:'2024-05-01'}}});
function request(path, options){
 if (!path.includes('/scan')) return Promise.resolve(response(false));
 requests.push(path); active++; maxActive=Math.max(active,maxActive);
 return new Promise((resolve,reject)=>{ const item={resolve(body){active--;resolve(body)},reject(error){active--;reject(error)}}; pending.push(item);
   options.signal.addEventListener('abort',()=>{if (!item.aborted) {item.aborted=true;active--;reject(Object.assign(new Error('aborted'),{name:'AbortError'}))}});
 });
}
function tick(){const first=timers.entries().next();assert(!first.done,'expected continuation timer');const [key,fn]=first.value;timers.delete(key);fn()}
async function finish(complete=false,paused=null){count++;const item=pending.shift();assert(item);item.resolve(response(complete,paused));await flush()}
(async()=>{
 const button=()=>elements['photo-events-continue'];
 window.PhotoEventsUI.enter(request,()=>true,null);await flush();
 for(let n=0;n<4;n++){assert.equal(button().textContent,'停止整理');await finish();if(n<3)tick()}
 assert.equal(requests.length,4);assert.equal(timers.size,0);assert.equal(button().textContent,'继续整理');
 button().listeners.click();await flush();assert.equal(button().textContent,'停止整理');
 for(let n=0;n<7;n++){await finish();tick();await flush()}
 assert.equal(requests.length,12,'manual continuation exceeds four batches');assert.equal(maxActive,1);
 const interrupted=pending.shift();button().listeners.click();await flush();assert(interrupted.aborted);assert.equal(button().textContent,'继续整理');assert(elements['photo-events-status'].textContent.includes('停止'));
 // A transport may still resolve an already aborted request: it must not schedule another batch.
 interrupted.resolve=()=>{};await flush();assert.equal(timers.size,0);
 button().listeners.click();await flush();await finish();assert.equal(timers.size,1);button().listeners.click();assert.equal(timers.size,0);assert.equal(button().textContent,'继续整理');
 button().listeners.click();await flush();const leaving=pending.shift();window.PhotoEventsUI.stop();await flush();assert(leaving.aborted);assert.equal(timers.size,0);
 window.PhotoEventsUI.enter(request,()=>true,null);await flush();assert.equal(pending.length,0,'returning to page does not restart');
 button().listeners.click();await flush();document.hidden=true;listeners.visibilitychange();await flush();assert(pending.shift().aborted);document.hidden=false;listeners.visibilitychange();await flush();assert.equal(pending.length,0,'foreground does not restart');
 button().listeners.click();await flush();await finish(true);assert.equal(timers.size,0);assert(button().hidden);assert.equal(maxActive,1);
})().catch(error=>{console.error(error);process.exitCode=1});
