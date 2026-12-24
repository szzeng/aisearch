"use strict";
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync('src/photo_search/web/photo-events.js','utf8');
const delay=()=>new Promise(r=>setTimeout(r,20));
function element(){return {hidden:false,disabled:false,textContent:'',children:[],listeners:{},dataset:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(t,f){this.listeners[t]=f},setAttribute(){},querySelector(){return null}}}
function setup(url){
 const els={},listeners={},pending=[],mounts=[],calls=[],history=[];
 const document={hidden:false,addEventListener(t,f){listeners[t]=f},getElementById(n){return els[n]||(els[n]=element())},createElement(){return element()}};
 const win={location:{href:'http://127.0.0.1'+url},scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},
 history:{state:null,pushState(s,t,u){this.state=s;history.push(['push',u]);win.location.href='http://127.0.0.1'+u},replaceState(s,t,u){this.state=s;history.push(['replace',u]);win.location.href='http://127.0.0.1'+u},back(){history.push(['back'])}},
 PhotoMemoriesUI:{tile(){return element()}},PhotoTimeline:{mount(opts){mounts.push(opts);return {reset(){const c=new AbortController(); pending.push({c});opts.adapter.fetchPage({},c.signal).catch(()=>{});},suspend(){},resume(){},dispose(){}}}}};
 const event={event_id:'e',kind:'activity',start_date:'2024-01-01',end_date:'2024-01-01',count:1,preview:[1]};
 function request(path,options){calls.push(path);if(path==='/memories/events/e')return Promise.resolve({body:{event}});
  if(path.includes('/timeline'))return new Promise((resolve,reject)=>{pending[pending.length-1].reject=reject;pending[pending.length-1].resolve=resolve});
  if(path.endsWith('/ignored/100%3A200'))return Promise.resolve({body:{event:{ignore_id:'100:200',kind:'activity',start_date:'2024-01-01',end_date:'2024-01-01',count:1,preview:[1]}}});
  if(path.endsWith('/ignored'))return Promise.resolve({body:{events:[],next_cursor:null}});
  return Promise.resolve({body:{events:[],complete:true,can_scan_older:false}})}
 vm.runInNewContext(source,{window:win,document,AbortController,URL,URLSearchParams,setTimeout,clearTimeout,console});listeners.DOMContentLoaded();
 return {els,listeners,pending,mounts,calls,history,win,request,enter:(id)=>win.PhotoEventsUI.enter(request,()=>true,id)};
}
(async()=>{
 let x=setup('/?view=memories&section=events&mws_generation=abc&event=e');x.enter('e');await delay();assert.equal(x.pending.length,1);
 x.pending[0].reject({code:'PHOTO_EVENTS_STALE'});await delay();assert.equal(x.history.filter(h=>h[0]==='replace').length,1);assert(!x.win.location.href.includes('event=e'));assert(!x.els['photo-events-cards'].hidden);
 x=setup('/?view=memories&section=events&mws_generation=abc&event=e');x.enter('e');await delay();x.enter('e');await delay();assert.equal(x.mounts.length,1);x.pending[0].reject({code:'PHOTO_EVENTS_STALE'});await delay();assert.equal(x.history.length,0);assert(x.win.location.href.includes('event=e'));
 x=setup('/?view=memories&section=events&mws_generation=abc&event=e');x.enter('e');await delay();x.pending[0].c.abort();x.pending[0].reject({code:'PHOTO_EVENTS_STALE'});await delay();assert.equal(x.history.length,0);
 x=setup('/?view=memories&section=events&mws_generation=abc&event=e');x.enter('e');await delay();x.enter('e');await delay();x.pending[0].resolve({body:{assets:[],next_cursor:'late'}});await delay();assert.equal(x.calls.filter(p=>p.includes('/timeline')).length,1);assert.equal(x.history.length,0);
 x=setup('/?view=memories&section=events&mws_generation=abc&event=e');x.enter('e');await delay();x.pending[0].c.abort();x.pending[0].resolve({body:{assets:[],next_cursor:'late'}});await delay();assert.equal(x.calls.filter(p=>p.includes('/timeline')).length,1);
 x=setup('/?view=memories&section=events&mws_generation=abc&ignored=1&ignored_event=100%3A200');x.enter(null);await delay();x.els['photo-events-ignored-detail-back'].listeners.click();await delay();assert.equal(x.history.length,1);assert.equal(x.history[0][0],'replace');assert(!x.win.location.href.includes('ignored_event'));assert(x.win.location.href.includes('mws_generation=abc'));
 x=setup('/?view=memories&section=events&mws_generation=abc&ignored=1');x.enter(null);await delay();x.els['photo-events-ignored-back'].listeners.click();await delay();assert.equal(x.history.length,1);assert.equal(x.history[0][0],'replace');assert(!x.win.location.href.includes('ignored='));assert(x.win.location.href.includes('mws_generation=abc'));
})().catch(e=>{console.error(e);process.exitCode=1});
