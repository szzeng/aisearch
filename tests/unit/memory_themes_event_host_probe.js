const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const elements={}, listeners={};
function el(){return {hidden:false,disabled:false,textContent:'',children:[],dataset:{},listeners:{},replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},addEventListener(t,f){this.listeners[t]=f},setAttribute(){},querySelector(){return null}};}
const document={hidden:false,readyState:'loading',addEventListener(t,f){listeners[t]=f},getElementById(n){return elements[n]||(elements[n]=el())},createElement(){return el()}};
let starts=[], resets=0, href='http://local/?view=memories&section=events';
const window={location:{get href(){return href},set href(v){href=v}},history:{pushState(s,t,u){href='http://local'+u},replaceState(s,t,u){href='http://local'+u}},scrollY:0,requestAnimationFrame(f){f()},scrollTo(){},PhotoMemoriesUI:{tile(){return el()},themePanel(){return {start(fn,path,valid){starts.push({path,valid})},reset(){resets++}}}}};
const context={window,document,AbortController,URL,setTimeout,clearTimeout,console};
vm.runInNewContext(fs.readFileSync('src/photo_search/web/photo-events.js','utf8'),context);listeners.DOMContentLoaded();
const event={event_id:'a',kind:'activity',start_date:'2024-01-01',end_date:'2024-01-01',count:2,preview:[1]};
let paths=[];function request(path){paths.push(path);return Promise.resolve({body:path==='/memories/events/a'?{event}:path.includes('/assets')?{event,assets:[],next_cursor:null}:{events:[event],complete:true,can_scan_older:false}})}
const flush=async()=>{for(let i=0;i<15;i++)await Promise.resolve()};
(async()=>{
 window.PhotoEventsUI.enter(request,()=>true,null); await flush();assert.equal(starts.length,0);assert(!paths.some(x=>x.endsWith('/themes')));
 elements['photo-events-list'].children[0].children[1].children[0].children[0].listeners.click();await flush();assert.equal(starts.at(-1).path,'/memories/events/a/themes');assert.equal(starts.at(-1).valid(),true);assert(!paths.some(x=>x.endsWith('/themes')));
 const before=resets;elements['photo-events-cover'].listeners.click();elements['photo-events-back'].listeners.click();await flush();assert(resets>before);assert.equal(starts.at(-1).valid(),false);
 window.PhotoEventsUI.enter(request,()=>true,'a');await flush();assert.equal(starts.at(-1).valid(),true);window.PhotoEventsUI.stop();assert.equal(starts.at(-1).valid(),false);
})().catch(e=>{console.error(e);process.exitCode=1});
