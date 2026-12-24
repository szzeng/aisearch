"use strict";
const fs=require("fs"),vm=require("vm"),assert=require("assert"),elements={},listeners={};
function el(){return {hidden:false,disabled:false,textContent:"",children:[],listeners:{},dataset:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(k,f){this.listeners[k]=f},setAttribute(){},querySelector(){return null}}}
const document={hidden:false,addEventListener(k,f){listeners[k]=f},getElementById(k){return elements[k]||(elements[k]=el())},createElement(){return el()}};
const window={location:{href:'http://127.0.0.1/?section=events'},scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},history:{pushState(){}},PhotoMemoriesUI:{tile(){return el()}},crypto:{randomUUID(){return 'id'}}};
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,setTimeout,clearTimeout,console});listeners.DOMContentLoaded();
const event={event_id:'e',kind:'activity',start_date:'2024-01-01',end_date:'2024-01-01',count:1,preview:[1]};
let fail=true;
function request(path){if (path === '/memories/events/' + encodeURIComponent(event.event_id)) return Promise.resolve({body:{event}});if(path.includes('/people')){if(fail)return Promise.reject({status:503});return Promise.resolve({body:{people:[{person_id:1,name:'A'}],next_cursor:null}})}
 if(path.includes('/assets'))return Promise.resolve({body:{event,assets:[{asset_id:1}],next_cursor:null}});
 return Promise.resolve({body:{events:[event],complete:true}})}
window.PhotoEventsUI.enter(request,()=>true,'e');
setTimeout(()=>{assert.strictEqual(elements['photo-events-assets'].children.length,1);assert.strictEqual(elements['photo-events-save'].disabled,false);
 assert.strictEqual(elements['photo-events-people-retry'].hidden,false);fail=false;elements['photo-events-people-retry'].listeners.click();
 setTimeout(()=>{assert.strictEqual(elements['photo-events-people'].children.length,2);assert(elements['photo-events-people-retry'].hidden)},30)},30);
