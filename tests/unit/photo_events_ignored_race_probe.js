"use strict";
const fs=require('fs'),vm=require('vm'),assert=require('assert'),els={},listeners={};
function el(){return {hidden:false,disabled:false,textContent:'',children:[],listeners:{},attrs:{},dataset:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(t,f){this.listeners[t]=f},setAttribute(k,v){this.attrs[k]=v},querySelector(){return null}}}
const document={hidden:false,addEventListener(t,f){listeners[t]=f},getElementById(n){return els[n]||(els[n]=el())},createElement(){return el()}};
const window={scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},location:{href:'http://127.0.0.1/?section=events'},history:{pushState(){},replaceState(){}},PhotoMemoriesUI:{tile(){return el()}}};
const event={ignore_id:'100:200',event_id:'e',kind:'activity',start:100,end:200,start_date:'2024-01-01',end_date:'2024-01-01',count:20,preview:[1]};
let finishScan,finishIgnored,finishRestore,scans=0,reads=0,restores=0;
function request(path,opts){if(path.includes('/scan')){scans++;return new Promise(r=>finishScan=r)}
 if(path.includes('/ignored/') && path.endsWith('/assets'))return Promise.resolve({body:{event,assets:[],next_cursor:null}});
 if(path.includes('/ignored/')){restores++;return new Promise(r=>finishRestore=r)}
 if(path.includes('/ignored')){reads++;if(reads===1)return new Promise(r=>finishIgnored=r);return Promise.resolve({body:{events:[],next_cursor:null}})}
 return Promise.resolve({body:{events:[],complete:false,can_scan_older:false}})}
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,setTimeout,clearTimeout,console});listeners.DOMContentLoaded();window.PhotoEventsUI.enter(request,()=>true,null);
setTimeout(()=>{assert(finishScan);els['photo-events-ignored-toggle'].listeners.click();assert(finishIgnored);finishScan({body:{events:[event],complete:false}});els['photo-events-continue'].listeners.click();finishIgnored({body:{events:[event],next_cursor:'more'}});
 setTimeout(()=>{assert.strictEqual(els['photo-events-list'].children.length,0);els['photo-events-ignored-list'].children[0].children[0].listeners.click();setTimeout(()=>{let restore=els['photo-events-ignored-restore'];restore.listeners.click();restore.listeners.click();els['photo-events-ignored-more'].listeners.click();assert.strictEqual(restores,1);assert.strictEqual(reads,1);finishRestore({body:{restored:true}});
 setTimeout(()=>{assert.strictEqual(els['photo-events-ignored-list'].children.length,0);assert.strictEqual(reads,2)},30)},30)},30)
},30);
setTimeout(()=>assert.strictEqual(scans,1,'late scan cannot restart after opening ignored list'),650);
