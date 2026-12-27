"use strict";
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync('src/photo_search/web/photo-events.js','utf8');
const flush=()=>new Promise(r=>setImmediate(r));
function harness(){
 const els={},listeners={},timers=new Map(),pending=[],calls=[];let timer=0,mode='complete',busyRead=0;
 function el(){return {hidden:false,disabled:false,textContent:'',children:[],listeners:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(k,f){this.listeners[k]=f},setAttribute(){},querySelector(){return null}}}
 const document={hidden:false,addEventListener(k,f){listeners[k]=f},getElementById(k){return els[k]||(els[k]=el())},createElement(){return el()}};
 const win={location:{href:'http://127.0.0.1/?section=events'},scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},history:{pushState(){}},PhotoMemoriesUI:{tile(){return el()}}};
 const event={event_id:'e',kind:'activity',start_date:'2024-01-01',end_date:'2024-01-01',count:1,preview:[1]};
 function request(path,opts){calls.push(path);if(path.includes('/scan'))return new Promise((resolve,reject)=>pending.push({resolve,reject,signal:opts.signal}));
 if(busyRead>0){busyRead--;return Promise.reject({code:'PHOTO_EVENTS_BUSY',status:503})}
 if(path==='/memories/events/e')return Promise.resolve({body:{event}});
 if(path.includes('/assets'))return Promise.resolve({body:{event,assets:[],next_cursor:null}});
 if(path.includes('/people'))return Promise.resolve({body:{people:[],next_cursor:null}});
 return Promise.resolve({body:{events:[],complete:mode!=='incomplete',can_scan_older:true,range_start:mode==='advanced'?'2023-01-01':'2024-01-01'}})}
 vm.runInNewContext(source,{window:win,document,AbortController,URL,setTimeout:f=>{const id=++timer;timers.set(id,f);return id},clearTimeout:id=>timers.delete(id),console});listeners.DOMContentLoaded();
 return {els,win,calls,pending,timers,request,enter:(event)=>win.PhotoEventsUI.enter(request,()=>true,event,undefined,true),enterAuto:(event)=>win.PhotoEventsUI.enter(request,()=>true,event),mode:v=>mode=v,busy:n=>busyRead=n,tick(){const [id,fn]=timers.entries().next().value;timers.delete(id);fn()}};
}
(async()=>{
 let x=harness();x.enter(null);await flush();x.els['photo-events-older'].listeners.click();await flush();let old=x.pending.shift();assert(x.calls.at(-1).includes('older=true'));x.els['photo-events-continue'].listeners.click();assert(old.signal.aborted);
 x.busy(1);x.els['photo-events-continue'].listeners.click();await flush();assert.equal(x.timers.size,1);x.tick();await flush();assert(x.calls.at(-1).includes('older=true'));
 x.pending.shift().reject({status:503,code:'PHOTO_EVENTS_BUSY'});await flush();assert.equal(x.timers.size,1);x.tick();await flush();assert(x.calls.at(-1).includes('older=true'));x.pending.shift().resolve({body:{events:[],complete:false,can_scan_older:true}});await flush();assert.equal(x.timers.size,1);assert(x.els['photo-events-status'].textContent.includes('正在整理'));
 x.els['photo-events-continue'].listeners.click();old.resolve({body:{events:[],complete:true,can_scan_older:true}});await flush();assert.equal(x.timers.size,0);
 x=harness();x.enter(null);await flush();x.els['photo-events-older'].listeners.click();await flush();old=x.pending.shift();x.els['photo-events-continue'].listeners.click();x.mode('incomplete');x.els['photo-events-continue'].listeners.click();await flush();assert(x.calls.at(-1)==='/memories/events/scan','already extended range uses ordinary scan');x.els['photo-events-continue'].listeners.click();
 x=harness();x.enter(null);await flush();x.els['photo-events-older'].listeners.click();await flush();x.pending.shift();x.els['photo-events-continue'].listeners.click();x.busy(2);x.els['photo-events-continue'].listeners.click();await flush();assert.equal(x.timers.size,1);x.els['photo-events-continue'].listeners.click();x.els['photo-events-continue'].listeners.click();await flush();assert.equal(x.timers.size,2);let before=x.calls.length;x.tick();await flush();assert.equal(x.calls.length,before,'cancelled progress retry cannot issue another request');x.tick();await flush();assert(x.calls.at(-1).includes('older=true'),'only the latest retry resumes older scanning');x.els['photo-events-continue'].listeners.click();
 x=harness();x.enter(null);await flush();x.els['photo-events-older'].listeners.click();await flush();x.pending.shift();x.els['photo-events-continue'].listeners.click();x.mode('advanced');const n=x.calls.length;x.els['photo-events-continue'].listeners.click();await flush();assert.equal(x.calls.length,n+2);assert(x.calls.at(-1).includes('older=true'),'continuous resume moves to next window');assert.equal(x.pending.length,1);x.els['photo-events-continue'].listeners.click();
 x=harness();x.enterAuto(null);await flush();assert(x.calls.at(-1).includes('older=true'),'completed current range automatically starts older history');x.pending.shift().resolve({body:{events:[],complete:true,can_scan_older:false,full_history:true}});await flush();assert.equal(x.timers.size,0);assert(x.els['photo-events-continue'].hidden,'no scan after oldest record');
 x=harness();x.mode('incomplete');x.enter(null);await flush();x.els['photo-events-continue'].listeners.click();await flush();const ordinary=x.pending.shift();x.busy(1);x.enter('e');await flush();assert(ordinary.signal.aborted,'ordinary scan is cancelled on detail navigation');assert.equal(x.timers.size,1,'detail retries a cancelled ordinary scan lock');x.tick();await flush();assert(!x.els['photo-events-detail-title'].hidden);
 x=harness();x.enter(null);await flush();x.els['photo-events-older'].listeners.click();await flush();x.pending.shift();x.win.PhotoEventsUI.stop();x.busy(1);x.enter('e');await flush();assert.equal(x.timers.size,1);x.tick();await flush();assert(!x.els['photo-events-detail-title'].hidden,'detail retries lock contention');
})().catch(e=>{console.error(e);process.exitCode=1});
