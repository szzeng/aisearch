"use strict";
const fs=require('fs'),vm=require('vm'),assert=require('assert'),els={},listeners={},timers=new Map();let timerId=0,mountOptions;
function el(){return {hidden:false,disabled:false,textContent:'',children:[],listeners:{},dataset:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(t,f){this.listeners[t]=f},setAttribute(){},querySelector(){return null}}}
const document={hidden:false,addEventListener(t,f){listeners[t]=f},getElementById(n){return els[n]||(els[n]=el())},createElement(){return el()}};
const owner={reset(){},resume(){},suspend(){},dispose(){}};
const event={event_id:'e',kind:'activity',start_date:'2024-01-01',end_date:'2024-01-01',count:25,preview:[1]};
const window={scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},location:{href:'http://127.0.0.1/?event=e'},history:{pushState(){},replaceState(){}},PhotoMemoriesUI:{tile(){return el()}},PhotoTimeline:{mount(opts){mountOptions=opts;return owner}}};
let calls=0,failures=0;
function request(path){if(path==='/memories/events/e')return Promise.resolve({body:{event}});if(path.includes('/timeline')){calls++;if(calls<=failures)return Promise.reject({code:'PHOTO_EVENTS_BUSY',message:'精彩事件正在整理，请稍后重试'});return Promise.resolve({body:{assets:[{asset_id:1}],next_cursor:null}})};return Promise.resolve({body:{people:[],next_cursor:null}})}
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,URLSearchParams,setTimeout:f=>{let id=++timerId;timers.set(id,f);return id},clearTimeout:id=>timers.delete(id),console});listeners.DOMContentLoaded();
const flush=()=>new Promise(r=>setImmediate(r));function tick(){const pair=timers.entries().next().value;assert(pair,'retry timer expected');timers.delete(pair[0]);pair[1]()}
(async()=>{window.PhotoEventsUI.enter(request,()=>true,'e');await flush();assert(mountOptions);
 failures=2;let result=mountOptions.adapter.fetchPage({anchor:'abc'},new AbortController().signal);await flush();tick();await flush();tick();assert.equal((await result).assets.length,1);assert.equal(calls,3);
 calls=0;failures=20;let rejected=mountOptions.adapter.fetchPage({seek_date:'2024-01-01'},new AbortController().signal).then(()=>null,e=>e);await flush();for(let i=0;i<6;i++){tick();await flush()}assert.equal((await rejected).code,'PHOTO_EVENTS_BUSY');assert.equal(calls,7);assert.equal(timers.size,0);
 calls=0;let controller=new AbortController();let cancelled=mountOptions.adapter.fetchPage({},controller.signal).then(()=>null,e=>e);await flush();assert.equal(timers.size,1);controller.abort();assert.equal((await cancelled).name,'AbortError');assert.equal(timers.size,0);assert.equal(calls,1);console.log('TIMELINE_BUSY_PROBE_COMPLETE');
})().catch(e=>{console.error(e);process.exitCode=1});
