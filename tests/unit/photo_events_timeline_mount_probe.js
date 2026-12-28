"use strict";
const fs=require('fs'),vm=require('vm'),assert=require('assert'),els={},listeners={};
function el(){return {hidden:false,disabled:false,textContent:'',children:[],listeners:{},dataset:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(t,f){this.listeners[t]=f},setAttribute(){},querySelector(){return null}}}
const document={hidden:false,addEventListener(t,f){listeners[t]=f},getElementById(n){return els[n]||(els[n]=el())},createElement(){return el()}};
let mounts=[],paths=[],covered=null;const owner={reset(){let adapter=mounts[mounts.length-1].adapter;return adapter.fetchPage({},new AbortController().signal).then(body=>adapter.onPage(body))},resume(){},suspend(){},dispose(){},viewerNavigation(){return {bind(){},current(){return null},valid(){return true},dispose(){}}},viewerFocusTarget(){return null}};
const window={scrollY:0,scrollTo(){},requestAnimationFrame(f){f()},location:{href:'http://127.0.0.1/?event=e'},history:{pushState(){},replaceState(){}},crypto:{randomUUID(){return 'id'}},PhotoMemoriesUI:{tile(){return el()}},PhotoTimeline:{mount(opts){mounts.push(opts);return owner}},AIPhotoInfo:{open(){return {}}}};
const event={event_id:'e',kind:'activity',start_date:'2024-01-01',end_date:'2024-01-01',count:101,preview:[1]};
function request(path,opts){if (path === '/memories/events/' + encodeURIComponent(event.event_id)) return Promise.resolve({body:{event}});paths.push(path);if(path.includes('/cover?')){covered=path;return Promise.resolve({body:{cover_asset_id:999}})}
 if(path.includes('/people'))return Promise.resolve({body:{people:[],next_cursor:null}});
 if(path.includes('/timeline'))return Promise.resolve({body:{assets:[],next_cursor:null,catalog_filter_revision:'e'}});
 if(path.includes('/assets'))return Promise.resolve({body:{event,assets:[{asset_id:1}],next_cursor:'next'}});
 return Promise.resolve({body:{events:[event],complete:true}})}
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),{window,document,AbortController,URL,URLSearchParams,setTimeout,clearTimeout,console});listeners.DOMContentLoaded();window.PhotoEventsUI.enter(request,()=>true,'e');
setTimeout(()=>{assert.strictEqual(mounts.length,1);assert.strictEqual(mounts[0].host,els['photo-events-assets']);assert.strictEqual(mounts[0].deferInitialLoad,true);assert(!paths.some(p=>p.includes('/assets')));assert.strictEqual(paths.filter(p=>p.includes('/timeline')).length,1);assert.strictEqual(paths.filter(p=>p.includes('/people')).length,1);els['photo-events-cover'].listeners.click();mounts[0].adapter.onOpen({asset_id:999,media_type:'photo'});
 setTimeout(()=>{assert(covered&&covered.includes('asset_id=999'));assert.strictEqual(mounts[0].adapter.positionNavigation,true);
 mounts[0].adapter.fetchPage({seek_position:'0',position_revision:'rev',position_read_version:'rev'},new AbortController().signal).then(()=>{
 assert(paths.some(p=>p.includes('seek_position=0')&&p.includes('position_revision=rev')&&p.includes('position_read_version=rev')));
 return mounts[0].adapter.fetchPage({anchor:'abc'},new AbortController().signal)}).then(()=>assert(paths.some(p=>p.includes('/e/timeline?anchor=abc'))))},20)},30);
