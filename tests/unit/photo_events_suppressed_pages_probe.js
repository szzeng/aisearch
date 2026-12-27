"use strict";
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const els={},listeners={};let calls=[], stale=false;
function el(){return {hidden:false,disabled:false,textContent:'',children:[],listeners:{},append(...x){this.children.push(...x)},appendChild(x){this.children.push(x)},replaceChildren(){this.children=[]},addEventListener(k,f){this.listeners[k]=f},setAttribute(){},querySelector(){return null},focus(){}}}
const document={hidden:false,addEventListener(k,f){listeners[k]=f},getElementById(k){return els[k]||(els[k]=el())},createElement(){return el()}};
const window={scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},location:{href:'http://127.0.0.1/?view=memories&section=events'},history:{pushState(){},replaceState(){}},PhotoMemoriesUI:{tile(){return el()}}};
const event={event_id:'weak',kind:'activity',start:100,end:200,start_date:'2024-01-01',end_date:'2024-01-01',count:500,preview:[1],suppression_reason:'gps_insufficient'};
function request(path){calls.push(path);if(path.includes('/suppressed/')&&path.includes('/assets')){if(stale)return Promise.reject({code:'PHOTO_EVENTS_CURSOR_STALE'});let n=Number(new URL('http://x'+path).searchParams.get('cursor')||0);return Promise.resolve({body:{event,assets:Array.from({length:100},(_,i)=>({asset_id:n*100+i+1})),next_cursor:n<4?String(n+1):null}})}return Promise.resolve({body:{events:[],suppressed_events:[event],complete:true,can_scan_older:false}})}
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,setTimeout,clearTimeout,console});listeners.DOMContentLoaded();
const flush=()=>new Promise(r=>setImmediate(r));
(async()=>{window.PhotoEventsUI.enter(request,()=>true,null);await flush();els['photo-events-list'].children[0].children[1].children[0].children[0].listeners.click();await flush();
for(let i=0;i<4;i++){els['photo-events-suppressed-more'].listeners.click();await flush()}
assert.equal(els['photo-events-suppressed-assets'].children.length,100);assert(!els['photo-events-suppressed-previous'].hidden);
els['photo-events-suppressed-previous'].listeners.click();await flush();assert(calls.at(-1).endsWith('/assets'));assert.equal(els['photo-events-suppressed-assets'].children.length,100);
stale=true;els['photo-events-suppressed-more'].listeners.click();await flush();assert(els['photo-events-suppressed-more'].hidden);assert(els['photo-events-suppressed-restore'].disabled);
})().catch(e=>{console.error(e);process.exitCode=1});
