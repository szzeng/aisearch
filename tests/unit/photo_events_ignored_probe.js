"use strict";
const fs=require('fs'),vm=require('vm'),assert=require('assert'),els={},listeners={};
function el(){return {hidden:false,disabled:false,textContent:'',children:[],listeners:{},attrs:{},dataset:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(t,f){this.listeners[t]=f},setAttribute(k,v){this.attrs[k]=v},querySelector(){return null}}}
const document={hidden:false,addEventListener(t,f){listeners[t]=f},getElementById(n){return els[n]||(els[n]=el())},createElement(){return el()}};
const window={scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},location:{href:'http://127.0.0.1/?section=events'},history:{pushState(){},replaceState(){}},PhotoMemoriesUI:{tile(){return el()}}};
let ignored=true, calls=[];const event={ignore_id:'100:200',kind:'activity',start:100,end:200,start_date:'2024-01-01',end_date:'2024-01-01',count:20,preview:[1]};
function request(path,opts){calls.push([path,opts.method||'GET']);if(path.includes('/ignored/') && path.endsWith('/assets'))return Promise.resolve({body:{event,assets:[{asset_id:1,display_time:{value:'2024-01-01T12:00:00'}}],next_cursor:null}});
 if(path.includes('/ignored/')){ignored=false;return Promise.resolve({body:{restored:true}})}
 if(path.includes('/ignored'))return Promise.resolve({body:{events:ignored?[event]:[],next_cursor:null}});
 return Promise.resolve({body:{events:[],complete:true,can_scan_older:false}})}
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,setTimeout,clearTimeout,console});listeners.DOMContentLoaded();window.PhotoEventsUI.enter(request,()=>true,null);
setTimeout(()=>{els['photo-events-ignored-toggle'].listeners.click();setTimeout(()=>{
 assert(!els['photo-events-ignored-panel'].hidden && els['photo-events-cards'].hidden);let row=els['photo-events-ignored-list'].children[0];row.children[0].listeners.click();setTimeout(()=>{assert(!els['photo-events-ignored-detail'].hidden);assert(els['photo-events-ignored-detail-title'].textContent.includes('2024-01-01'));assert(els['photo-events-ignored-assets'].children.length===2);els['photo-events-ignored-restore'].listeners.click();
 setTimeout(()=>{assert.strictEqual(els['photo-events-ignored-list'].children.length,0);assert(els['photo-events-ignored-status'].textContent.includes('没有'));assert(calls.some(([p,m])=>p.endsWith('/ignored/100%3A200')&&m==='DELETE'));
 els['photo-events-ignored-back'].listeners.click();setTimeout(()=>assert(els['photo-events-ignored-panel'].hidden&&!els['photo-events-cards'].hidden),20)},20)},20)
},20)},20);
