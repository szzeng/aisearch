"use strict";
const fs = require("fs"), vm = require("vm"), assert = require("assert");
const listeners = {}, elements = {}, timers = new Map(); let nextTimer = 0;
function element() { return {hidden:false, disabled:false, textContent:"", children:[], listeners:{},
  replaceChildren(){this.children=[]}, appendChild(item){this.children.push(item)}, append(...items){this.children.push(...items)},
  addEventListener(type, fn){this.listeners[type]=fn}, setAttribute(){}, querySelector(){return null}}; }
const document = {hidden:false, addEventListener(type, fn){listeners[type]=fn},
  getElementById(name){return elements[name] || (elements[name]=element())}, createElement(){return element()}};
const window = {confirm(){return true}, scrollY:0, scrollTo(){}, requestAnimationFrame(fn){fn()}, location:{href:"http://127.0.0.1/?view=memories&section=events"},
  history:{pushState(){}}, PhotoMemoriesUI:{tile(){return element()}}, crypto:{randomUUID(){return "id"}}};
const later = (fn)=>{let id=++nextTimer; timers.set(id,fn); return id}, cancel = id=>timers.delete(id);
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-events.js", "utf8"),
  {window, document, AbortController, URL, setTimeout:later, clearTimeout:cancel, console});
listeners.DOMContentLoaded();
const flush = () => new Promise(resolve=>setImmediate(resolve));
let pending=[], requests=[], maxActive=0, active=0, count=0, fullPending=null;
const response=(complete=false,paused_reason=null,can_older=!complete)=>({body:{events:[], updating:!complete, has_saved_result:false, complete, can_scan_older:can_older, paused_reason,
  progress:{checked_assets:count,eligible_photos:count,position_date:'2024-01-01',range_start_date:'2024-01-01',range_end_date:'2024-05-01'}}});
function request(path, options){
 if (path.includes('/full?')) return new Promise((resolve,reject)=>{fullPending={resolve,reject}});
 if (!path.includes('/scan')) return Promise.resolve(response(false));
 requests.push(path); active++; maxActive=Math.max(active,maxActive);
 return new Promise((resolve,reject)=>{ const item={resolve(body){active--;resolve(body)},reject(error){active--;reject(error)}}; pending.push(item);
   options.signal.addEventListener('abort',()=>{if (!item.aborted) {item.aborted=true;active--;reject(Object.assign(new Error('aborted'),{name:'AbortError'}))}});
 });
}
function tick(){const first=timers.entries().next();assert(!first.done,'expected continuation timer');const [key,fn]=first.value;timers.delete(key);fn()}
async function finish(complete=false,paused=null,canOlder=!complete){count++;const item=pending.shift();assert(item);item.resolve(response(complete,paused,canOlder));await flush()}
(async()=>{
 const button=()=>elements['photo-events-continue'];
 window.PhotoEventsUI.enter(request,()=>true,null);await flush();
 assert.equal(elements['photo-events-rebuild'].disabled,true); assert.equal(elements['photo-events-rebuild'].textContent,'正在整理');
 for(let n=0;n<7;n++){assert.equal(button().textContent,'停止整理');await finish();tick();await flush()}
 assert.equal(requests.length,8,'automatic scan continues beyond four batches');assert.equal(maxActive,1);
 await finish(true,null,true);assert.equal(timers.size,1);tick();await flush();
 assert(requests.at(-1).includes('older=true'),'continues into an earlier window');
 await finish();assert.equal(timers.size,1);tick();await flush();
 assert(!requests.at(-1).includes('older=true'),'continues current earlier window');
 const interrupted=pending.shift();button().listeners.click();await flush();assert(interrupted.aborted);assert.equal(button().textContent,'继续整理');assert.equal(elements['photo-events-rebuild'].disabled,false);assert(elements['photo-events-status'].textContent.includes('停止'));assert(!elements['photo-events-status'].textContent.includes('上次结果'));
 // A transport may still resolve an already aborted request: it must not schedule another batch.
 interrupted.resolve=()=>{};await flush();assert.equal(timers.size,0);
 button().listeners.click();await flush();await finish();assert.equal(timers.size,1);button().listeners.click();assert.equal(timers.size,0);assert.equal(button().textContent,'继续整理');
 button().listeners.click();await flush();const leaving=pending.shift();window.PhotoEventsUI.stop();await flush();assert(leaving.aborted);assert.equal(timers.size,0);
 window.PhotoEventsUI.enter(request,()=>true,null);await flush();assert.equal(pending.length,1,'returning to page restarts automatically');
 document.hidden=true;listeners.visibilitychange();await flush();assert(pending.shift().aborted);document.hidden=false;listeners.visibilitychange();await flush();assert.equal(pending.length,1,'foreground resumes automatically');
 await finish(true);assert.equal(timers.size,0);assert(button().hidden);assert.equal(elements['photo-events-rebuild'].disabled,false);assert.equal(elements['photo-events-rebuild'].textContent,'重新整理全部');assert.equal(maxActive,1);
 const rebuild=elements['photo-events-rebuild']; rebuild.listeners.click(); await flush(); assert(fullPending); assert(rebuild.disabled);
 fullPending.reject(new Error('failed')); await flush(); assert(!rebuild.disabled); assert(elements['photo-events-status'].textContent.includes('无法重新整理'));
 rebuild.listeners.click(); await flush(); assert(rebuild.disabled); fullPending.resolve({body:{started:true}}); await flush(); assert(rebuild.disabled);
 await finish(true); assert(!rebuild.disabled); assert.equal(rebuild.textContent,'重新整理全部');
 rebuild.listeners.click(); await flush(); window.PhotoEventsUI.stop(); window.PhotoEventsUI.enter(request,()=>true,null); await flush();
 assert(rebuild.disabled); assert.equal(pending.length,0,'must not scan while full request is pending');
 fullPending.resolve({body:{started:true}}); await flush(); assert.equal(pending.length,1,'resume on current list after full request');
 await finish(true); assert(!rebuild.disabled);
})().catch(error=>{console.error(error);process.exitCode=1});
