"use strict";
const fs=require('fs'),vm=require('vm'),assert=require('assert'),els={},listeners={};
function el(){return {hidden:false,disabled:false,textContent:'',children:[],listeners:{},dataset:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(t,f){this.listeners[t]=f},setAttribute(){},querySelector(){return null}}}
const document={hidden:false,addEventListener(t,f){listeners[t]=f},getElementById(n){return els[n]||(els[n]=el())},createElement(){return el()}};
let mounts=0,disposed=0;const event={ignore_id:'100:200',kind:'activity',start:100,end:200,start_date:'2024-01-01',end_date:'2024-01-01',count:20,preview:[1]};
const window={location:{href:'http://127.0.0.1/?view=memories&section=events&ignored=1&ignored_event=100%3A200'},scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},history:{pushState(){},replaceState(){}},
 PhotoMemoriesUI:{tile(){return el()}},PhotoTimeline:{mount(opts){mounts++;opts.host.appendChild(el());return {reset(){},suspend(){},resume(){},dispose(){disposed++;opts.host.replaceChildren()}}}}};
function request(path){if(path.endsWith('/ignored/100%3A200'))return Promise.resolve({body:{event}});return Promise.resolve({body:{events:[],complete:true,can_scan_older:false}})}
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,URLSearchParams,setTimeout,clearTimeout,console});listeners.DOMContentLoaded();
function enter(){window.PhotoEventsUI.enter(request,()=>true,null)}
enter();setTimeout(()=>{assert.strictEqual(mounts,1);assert.strictEqual(els['photo-events-ignored-assets'].children.length,1);
 window.location.href='http://127.0.0.1/?view=memories&section=events';enter();setTimeout(()=>{
 window.location.href='http://127.0.0.1/?view=memories&section=events&ignored=1&ignored_event=100%3A200';enter();setTimeout(()=>{
 assert.strictEqual(mounts,2);assert(disposed>=1);assert.strictEqual(els['photo-events-ignored-assets'].children.length,1);
 },20)},20)},20);
