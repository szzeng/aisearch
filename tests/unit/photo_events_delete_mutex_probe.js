"use strict";
const fs=require("fs"),vm=require("vm"),assert=require("assert"),els={},listeners={};
function el(){return {hidden:false,disabled:false,textContent:"",children:[],listeners:{},dataset:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(t,f){this.listeners[t]=f},setAttribute(){},querySelector(){return null}}}
const document={hidden:false,addEventListener(t,f){listeners[t]=f},getElementById(n){return els[n]||(els[n]=el())},createElement(){return el()}};
let decide,paths=[];const window={scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},location:{href:'http://127.0.0.1/?event=a'},history:{pushState(){},replaceState(){}},crypto:{randomUUID(){return 'id'}},PhotoMemoriesUI:{tile(){return el()}},AIPhotoInfo:{actionDialog(){return new Promise(resolve=>{decide=resolve})}}};
const event={event_id:'a',kind:'activity',start_date:'2026-01-01',end_date:'2026-01-01',count:25,preview:[1]};
const request=(path)=>{if (path === '/memories/events/' + encodeURIComponent(event.event_id)) return Promise.resolve({body:{event}});paths.push(path);if(path.includes('/people'))return Promise.resolve({body:{people:[],next_cursor:null}});return Promise.resolve({body:path.includes('/assets')?{event,assets:[{asset_id:1}],next_cursor:'next'}:{events:[event],complete:true}})};
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,setTimeout,clearTimeout,console});listeners.DOMContentLoaded();window.PhotoEventsUI.enter(request,()=>true,'a');
setTimeout(()=>{els['photo-events-delete'].listeners.click();assert(decide);for(const name of ['save','cover','delete','more'])assert(els['photo-events-'+name].disabled);
 let before=paths.filter(p=>p.includes('/assets')).length;els['photo-events-more'].listeners.click();assert.strictEqual(paths.filter(p=>p.includes('/assets')).length,before);
 decide(false);setTimeout(()=>{assert(!els['photo-events-delete'].disabled);assert(!els['photo-events-more'].disabled)},20)},30);
