"use strict";
const fs=require('fs'),vm=require('vm'),assert=require('assert'),els={},listeners={};
function el(){return {hidden:false,disabled:false,textContent:'',children:[],listeners:{},dataset:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(t,f){this.listeners[t]=f},setAttribute(){},querySelector(){return null}}}
const document={hidden:false,addEventListener(t,f){listeners[t]=f},getElementById(n){return els[n]||(els[n]=el())},createElement(){return el()}};
let stack=['/?view=memories&section=events&mws_generation=abc'],states=[null],index=0;
const window={location:{href:'http://127.0.0.1'+stack[0]},scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},
 history:{get state(){return states[index]},pushState(s,_t,url){stack=stack.slice(0,index+1);states=states.slice(0,index+1);stack.push(url);states.push(s);index++;window.location.href='http://127.0.0.1'+url},
 replaceState(s,_t,url){states[index]=s;stack[index]=url;window.location.href='http://127.0.0.1'+url},back(){move(-1)}},PhotoMemoriesUI:{tile(){return el()}}};
let removed=false;
const event={ignore_id:'100:200',kind:'activity',start:100,end:200,start_date:'2024-01-01',end_date:'2024-01-01',count:20,preview:[1]};
function request(path,options){if(path.endsWith('/ignored'))return Promise.resolve({body:{events:removed?[]:[event],next_cursor:null}});
 if(path.endsWith('/ignored/100%3A200') && options.method==='DELETE'){removed=true;return Promise.resolve({body:{restored:true}})}
 if(path.includes('/ignored/100%3A200/assets'))return Promise.resolve({body:{event,assets:[],next_cursor:null}});
 if(path.endsWith('/ignored/100%3A200'))return removed?Promise.reject({status:409,code:'PHOTO_EVENTS_STALE'}):Promise.resolve({body:{event}});
 return Promise.resolve({body:{events:[],complete:true,can_scan_older:false}})}
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,setTimeout,clearTimeout,console});listeners.DOMContentLoaded();
function enter(){window.PhotoEventsUI.enter(request,()=>true,null)}
function move(delta){index+=delta;window.location.href='http://127.0.0.1'+stack[index];enter()}
enter();setTimeout(()=>{els['photo-events-ignored-toggle'].listeners.click();setTimeout(()=>{
 assert(!els['photo-events-ignored-panel'].hidden);assert(stack[index].includes('mws_generation=abc'));
 els['photo-events-ignored-list'].children[0].children[0].listeners.click();setTimeout(()=>{
 assert(!els['photo-events-ignored-detail'].hidden);els['photo-events-ignored-detail-back'].listeners.click();setTimeout(()=>{
 assert(!els['photo-events-ignored-panel'].hidden && els['photo-events-ignored-detail'].hidden);els['photo-events-ignored-back'].listeners.click();setTimeout(()=>{
 assert(!els['photo-events-cards'].hidden && els['photo-events-ignored-panel'].hidden);move(1);setTimeout(()=>{
 assert(!els['photo-events-ignored-panel'].hidden);move(1);setTimeout(()=>{
 assert(!els['photo-events-ignored-detail'].hidden);assert(els['photo-events-ignored-detail-title'].textContent.includes('2024-01-01'));
 els['photo-events-ignored-restore'].listeners.click();setTimeout(()=>{assert(removed && !els['photo-events-ignored-panel'].hidden);
 move(-1);setTimeout(()=>{move(1);setTimeout(()=>{assert(!els['photo-events-ignored-panel'].hidden);assert(!window.location.href.includes('ignored_event='));assert.strictEqual(els['photo-events-ignored-list'].children.length,0);
 move(1);setTimeout(()=>{assert(!els['photo-events-ignored-panel'].hidden);assert(!window.location.href.includes('ignored_event='));els['photo-events-ignored-back'].listeners.click();setTimeout(()=>{assert(!els['photo-events-cards'].hidden);assert.strictEqual(index,0)},20)},20);
 },20)},20)},20);
 },20)},20)},20)},20)},20)},20)},20);
