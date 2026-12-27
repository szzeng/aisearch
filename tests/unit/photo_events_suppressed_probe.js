"use strict";
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const els={},listeners={},calls=[];
function el(){return {hidden:false,disabled:false,textContent:'',children:[],listeners:{},append(...x){this.children.push(...x)},appendChild(x){this.children.push(x)},replaceChildren(){this.children=[]},addEventListener(k,f){this.listeners[k]=f},setAttribute(){},querySelector(){return null}}}
const document={hidden:false,addEventListener(k,f){listeners[k]=f},getElementById(k){return els[k]||(els[k]=el())},createElement(){return el()}};
const window={scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},location:{href:'http://127.0.0.1/?section=events'},history:{pushState(){},replaceState(){}},PhotoMemoriesUI:{tile(){return el()}}};
const event={event_id:'weak',kind:'activity',start:100,end:200,start_date:'2024-01-01',end_date:'2024-01-01',count:25,preview:[1],suppression_reason:'gps_insufficient'};
let kept=false;
function request(path,opts){calls.push([path,opts.method]); if(path.includes('/suppressed/') && path.endsWith('/assets')) return Promise.resolve({body:{event,assets:[{asset_id:1}],next_cursor:null}}); if(path.includes('/suppressed/')){kept=true;return Promise.resolve({body:{restored:true}})} return Promise.resolve({body:{events:kept?[event]:[],suppressed_events:kept?[]:[event],complete:true,can_scan_older:false}})}
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,setTimeout,clearTimeout,console});listeners.DOMContentLoaded();
const flush=()=>new Promise(r=>setImmediate(r));
(async()=>{window.PhotoEventsUI.enter(request,()=>true,null);await flush();
 const fold=els['photo-events-list'].children[0];assert(fold && !fold.open);assert(fold.children[0].textContent.includes('（1）'));
 const card=fold.children[1].children[0]; card.children[0].listeners.click(); await flush(); await flush();
 assert(!els['photo-events-suppressed-detail'].hidden); assert.strictEqual(els['photo-events-suppressed-assets'].children.length,1);
 els['photo-events-suppressed-restore'].listeners.click();await flush();await flush();
 assert(kept);assert(calls.some(([url,method])=>url.includes('/suppressed/weak/restore')&&method==='POST'));
 assert(els['photo-events-list'].children[0].children[0].textContent.includes('精彩活动'));})().catch(e=>{console.error(e);process.exitCode=1});
