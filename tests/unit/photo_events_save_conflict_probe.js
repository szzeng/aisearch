"use strict";
const fs=require("fs"),vm=require("vm"),assert=require("assert"), els={},listeners={};
function el(){return {hidden:false,disabled:false,textContent:"",children:[],listeners:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(t,f){this.listeners[t]=f},setAttribute(){},querySelector(){return null}}}
const document={hidden:false,addEventListener(t,f){listeners[t]=f},getElementById(n){return els[n]||(els[n]=el())},createElement(){return el()}};
let replaced=0, code='VALIDATION_ERROR';
const window={scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},location:{href:'http://127.0.0.1/?event=a'},history:{pushState(){},replaceState(){replaced++}},crypto:{randomUUID(){return 'id'}},PhotoMemoriesUI:{tile(){return el()}},AIPhotoInfo:{actionDialog(){return Promise.resolve('name')}}};
const event={event_id:'a',kind:'activity',start:1,end:2,start_date:'2026-01-01',end_date:'2026-01-01',count:1,preview:[1]};
const request=(path)=>path.endsWith('/save')?Promise.reject({status:409,code,message:'名称冲突'}):Promise.resolve({body:path === '/memories/events/' + event.event_id ? {event} : path.includes('/assets')?{event,assets:[],next_cursor:null}:{events:[event],complete:true}});
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,setTimeout,clearTimeout,console});listeners.DOMContentLoaded();window.PhotoEventsUI.enter(request,()=>true,'a');
setTimeout(()=>{els['photo-events-save'].listeners.click();setTimeout(()=>{assert.strictEqual(replaced,0);assert(!els['photo-events-detail'].hidden);assert(els['photo-events-status'].textContent.includes('名称冲突'));code='PHOTO_EVENTS_STALE';els['photo-events-save'].listeners.click();setTimeout(()=>{assert.strictEqual(replaced,1);assert(!els['photo-events-cards'].hidden)},15)},15)},15);
