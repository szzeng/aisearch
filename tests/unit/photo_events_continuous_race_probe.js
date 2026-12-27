"use strict";
const fs=require('fs'),vm=require('vm'),assert=require('assert'),listeners={},els={},timers=new Map();let tid=0,scans=[],pending=[];
function el(){return {hidden:false,disabled:false,textContent:'',children:[],listeners:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(k,f){this.listeners[k]=f},setAttribute(){},querySelector(){return null}}}
const document={hidden:false,addEventListener(k,f){listeners[k]=f},getElementById(k){return els[k]||(els[k]=el())},createElement(){return el()}};
const window={scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},location:{href:'http://127.0.0.1/?section=events'},history:{pushState(){}},PhotoMemoriesUI:{tile(){return el()}}};
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,setTimeout:f=>{let i=++tid;timers.set(i,f);return i},clearTimeout:i=>timers.delete(i),console});listeners.DOMContentLoaded();
const flush=()=>new Promise(r=>setImmediate(r)), click=()=>els['photo-events-continue'].listeners.click();
const result=(count=1,paused=null)=>({body:{events:[],complete:false,can_scan_older:false,paused_reason:paused,progress:{checked_assets:count,eligible_photos:count,position_date:'2024-01-01',range_start_date:'2024-01-01',range_end_date:'2024-05-01'}}});
function request(path,options){if(!path.includes('/scan'))return Promise.resolve(result());scans.push(path);return new Promise((resolve,reject)=>pending.push({resolve,reject,signal:options.signal}))}
function tick(){let [id,fn]=timers.entries().next().value;timers.delete(id);fn()}
(async()=>{
 window.PhotoEventsUI.enter(request,()=>true,null);await flush();let old=pending.shift();click();assert(old.signal.aborted);click();await flush();let current=pending.shift();
 old.resolve(result(999));await flush();assert.equal(timers.size,0);assert.equal(els['photo-events-continue'].textContent,'停止整理');
 current.resolve(result(2));await flush();assert.equal(timers.size,1);tick();await flush();let fresh=pending.shift();
 // Increasing progress after a budget timeout is retried; repeated identical timeouts are bounded.
 fresh.resolve(result(3,'budget'));await flush();assert.equal(timers.size,1);tick();await flush();
 for(let n=0;n<3;n++){pending.shift().resolve(result(3,'budget'));await flush();if(n<2){assert.equal(timers.size,1);tick();await flush()}}
 assert.equal(timers.size,0);assert.equal(els['photo-events-continue'].textContent,'继续整理');assert(els['photo-events-status'].textContent.includes('超时'));
 click();await flush();pending.shift().reject({message:'network'});await flush();assert(els['photo-events-status'].textContent.includes('network'));assert.equal(els['photo-events-continue'].textContent,'继续整理');
 click();await flush();let after=pending.shift();window.PhotoEventsUI.stop();await flush();after.resolve(result(88));await flush();assert.equal(timers.size,0);let num=scans.length;
 window.PhotoEventsUI.enter(request,()=>true,null);await flush();assert.equal(scans.length,num+1);window.PhotoEventsUI.stop();
})().catch(e=>{console.error(e);process.exitCode=1});
