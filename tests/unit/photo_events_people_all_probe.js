"use strict";
const fs=require("fs"), vm=require("vm"), assert=require("assert");
const elements={}, listeners={};
function element(){return {hidden:false,disabled:false,textContent:"",children:[],listeners:{},dataset:{},
  replaceChildren(){this.children=[]},appendChild(n){this.children.push(n)},append(...a){this.children.push(...a)},
  addEventListener(k,f){this.listeners[k]=f},setAttribute(){},querySelector(){return null}}}
const document={hidden:false,addEventListener(k,f){listeners[k]=f},getElementById(k){return elements[k]||(elements[k]=element())},createElement(){return element()}};
const window={location:{href:"http://127.0.0.1/?view=memories&section=events"},scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},
  history:{pushState(){}},PhotoMemoriesUI:{tile(){return element()}},crypto:{randomUUID(){return "id"}}};
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-events.js","utf8"),{window,document,AbortController,URL,setTimeout,clearTimeout,console});
listeners.DOMContentLoaded();
const person=n=>({person_id:n,name:'Person '+n,thumbnail_url:'/api/v1/faces/'+'a'.repeat(64)+'/thumbnail'});
const event={event_id:'event',kind:'activity',start_date:'2024-01-01',end_date:'2024-01-01',count:101,preview:[1],people_details:[person(1),person(2),person(3),person(4)]};
let peopleRequests=0;
function request(path){if (path === '/memories/events/' + encodeURIComponent(event.event_id)) return Promise.resolve({body:{event}});
 if(path.includes('/people')){peopleRequests++;return Promise.resolve({body:path.includes('cursor=')?{people:[person(1),person(5)],next_cursor:null}:{people:event.people_details,next_cursor:'next'}})}
 if(path.includes('/assets'))return Promise.resolve({body:{event,assets:[{asset_id:1}],next_cursor:'next'}});
 return Promise.resolve({body:{events:[event],complete:true,can_scan_older:false}});
}
window.PhotoEventsUI.enter(request,()=>true,'event');
let firstLink; setTimeout(()=>{firstLink=elements['photo-events-people'].children[1]},40);
setTimeout(()=>{
 const host=elements['photo-events-people'];
 assert.strictEqual(peopleRequests,2);
 assert.strictEqual(host.children.length,6,'five unique people plus label');
 assert.strictEqual(host.children[1],firstLink,'existing focused link is preserved');
 assert(host.children[0].textContent.includes('事件中的人物'));
 assert.strictEqual(elements['photo-events-people-status'].hidden,true);
},350);
