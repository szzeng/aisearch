"use strict";
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const listeners={},elements={},timers=new Map(),requests=[],pending=[];let timer=0,kept=false,postCount=0;
const document={hidden:false,activeElement:null,addEventListener(k,f){listeners[k]=f},getElementById(k){return elements[k]||(elements[k]=element('host'))},createElement(tag){return element(tag)}};
function element(tag){return {tag,hidden:false,disabled:false,textContent:'',children:[],listeners:{},attrs:{},open:false,
 replaceChildren(){this.children=[]},appendChild(v){this.children.push(v)},append(...v){this.children.push(...v)},
 addEventListener(k,f){this.listeners[k]=f},setAttribute(k,v){this.attrs[k]=v},getAttribute(k){return this.attrs[k]??null},
 focus(){document.activeElement=this},querySelector(q){if(q==='details[data-event-suppressed]')return this.children.find(x=>x.tag==='details'&&Object.hasOwn(x.attrs,'data-event-suppressed'))||null;return null}}}
const window={scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},location:{href:'http://127.0.0.1/?section=events'},history:{pushState(){}},PhotoMemoriesUI:{tile(){return element('tile')}}};
const event={event_id:'weak',kind:'activity',start:100,end:200,start_date:'2024-01-01',end_date:'2024-01-01',count:25,preview:[1],suppression_reason:'gps_insufficient'};
function body(){return {events:kept?[event]:[],suppressed_events:kept?[]:[event],complete:false,can_scan_older:true,progress:{checked_assets:1,eligible_photos:1,earlier_unknown:false,range_start_date:'2024-01-01',range_end_date:'2024-04-01'}}}
function request(path,options){requests.push(path);if(path.includes('/suppressed/')){postCount++;if(postCount===1)return Promise.reject({code:'PHOTO_EVENTS_BUSY'});if(process.argv[2]==='restore-error')return Promise.reject({message:'write failed'});kept=true;return Promise.resolve({body:{restored:true}})}
 if(path.includes('/scan')) return new Promise((resolve,reject)=>{const entry={resolve,reject,aborted:false};pending.push(entry);options.signal.addEventListener('abort',()=>{entry.aborted=true;reject(Object.assign(new Error('cancelled'),{name:'AbortError'}))})});
 return Promise.resolve({body:body()});}
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,setTimeout:f=>{const id=++timer;timers.set(id,f);return id},clearTimeout:id=>timers.delete(id),console});listeners.DOMContentLoaded();
const flush=()=>new Promise(r=>setImmediate(r));function tick(){const pair=timers.entries().next().value;assert(pair,'expected timer');timers.delete(pair[0]);pair[1]()}
(async()=>{window.PhotoEventsUI.enter(request,()=>true,null);await flush();assert.equal(pending.length,1);
 let fold=elements['photo-events-list'].querySelector('details[data-event-suppressed]');fold.open=true;fold.listeners.toggle();fold.children[0].focus();
 pending.shift().resolve({body:body()});await flush();fold=elements['photo-events-list'].querySelector('details[data-event-suppressed]');assert(fold.open,'scan must preserve expanded candidates');assert.equal(document.activeElement,fold.children[0],'scan restores summary focus');
 tick();await flush();const scanning=pending.shift();fold.children[1].children[0].children[1].listeners.click();await flush();assert(scanning.aborted,'current scan yields for restore');assert.equal(postCount,1);assert.equal(timers.size,1,'busy restore schedules bounded retry');
 if(process.argv[2]==='stop-during-restore'){
  elements['photo-events-continue'].listeners.click();assert.equal(timers.size,1,'stop must not cancel the restore retry');
  tick();await flush();await flush();assert(kept);assert.equal(postCount,2);assert.equal(pending.length,0,'manual stop prevents automatic restart');assert(elements['photo-events-status'].textContent.includes('已停止'),'stopped status must remain truthful');
  assert(!elements['photo-events-continue'].disabled,'controls unlock after restore');elements['photo-events-continue'].listeners.click();await flush();assert.equal(pending.length,1,'manual continue works');
 }else if(process.argv[2]==='restore-error'){
  tick();await flush();await flush();assert(!kept);assert.equal(pending.length,1,'scan resumes after restore failure');assert(elements['photo-events-status'].textContent.includes('恢复失败'),'failure remains visible while scanning');
 }else{
  tick();await flush();await flush();assert(kept);assert.equal(postCount,2);assert.equal(pending.length,1,'scanning resumes automatically after restore');assert.equal(elements['photo-events-continue'].textContent,'停止整理');
 }
 elements['photo-events-continue'].listeners.click();await flush();assert(pending.shift().aborted,'explicit stop cancels resumed scan');assert.equal(timers.size,0);
})().catch(e=>{console.error(e);process.exitCode=1});
