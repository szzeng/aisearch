const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
class N {constructor(){this.children=[];this.isConnected=true;this.textContent='';} append(...xs){this.children.push(...xs)} insertBefore(n){this.children.unshift(n)} setAttribute(){} }
let callbacks=[], calls=0, timers=new Map(), clock=0, next=0, authHandler=null, releaseLoad=null, holdLoad=false;
function setTimer(fn,ms){const id=++next;timers.set(id,{fn,at:clock+ms});return id}
function clearTimer(id){timers.delete(id)}
function tick(ms){clock+=ms;for(const [id,t] of [...timers])if(t.at<=clock){timers.delete(id);t.fn()}}
const BMap={Point:class {constructor(lng,lat){this.lng=lng;this.lat=lat}},Map:class {centerAndZoom(){} enableScrollWheelZoom(){} setMapType(){} addOverlay(){}},Marker:class{},Geocoder:class {getLocation(_p,cb){calls++;callbacks.push(cb)}}};
const window={AISEARCH_MAP_ENGINE:{preferred:async()=> 'baidu'},AISEARCH_BAIDU:{load:()=>holdLoad ? new Promise(resolve=>{releaseLoad=resolve}) : Promise.resolve()},addEventListener(_name,fn){authHandler=fn},removeEventListener(){}};
const ctx={window,document:{createElement:()=>new N()},node:(_tag,text)=>{let n=new N();n.textContent=text||'';return n;},BMap,BMAP_NORMAL_MAP:0,BMAP_SATELLITE_MAP:1,BMAP_HYBRID_MAP:2,fetch:async()=>({ok:true,json:async()=>({status:'CONFIGURED',ak:'test'})}),Promise,setTimeout:setTimer,clearTimeout:clearTimer};
vm.createContext(ctx);const source=fs.readFileSync('src/photo_search/web/photo-info.js','utf8');vm.runInContext(source.slice(source.indexOf('  // One page-wide SDK flight'),source.indexOf('  function faceRequestId()')),ctx);
(async()=>{
 let h1=new N(),session={live:true,started:false,text:''},s1={active:true,locationSession:session};
 ctx.showMap(h1,{latitude:30,longitude:120,admin_names:['广东省','深圳市']},1,s1);await new Promise(setImmediate);
 assert(h1.children[0].children.some(n=>n.textContent==='广东省 · 深圳市'));tick(1499);assert.equal(calls,0);tick(1);assert.equal(calls,1);
 let label=h1.children[0].children.find(n=>n.textContent==='正在读取百度位置…');assert(label);
 let h2=new N(),s2={active:true,locationSession:{live:true,started:false,text:''}};
 session.live=false;ctx.disposeMap(s1);ctx.showMap(h2,{latitude:31,longitude:121,admin_names:['浙江省','杭州市']},2,s2);await new Promise(setImmediate);tick(1500);assert.equal(calls,1,'one flight even after target changes');
 callbacks[0]({address:'旧地址'});assert.equal(calls,2,'only current target starts after flight ends');assert.doesNotMatch(h2.children[0].children.map(n=>n.textContent).join(''),/旧地址/);
 callbacks[1]({address:'测试地址',business:'测试商圈',surroundingPois:[{title:'地标甲'},{title:'地标乙'},{title:'地标丙'},{title:'地标丁'}]});
 assert(h2.children[0].children.some(n=>n.textContent==='测试地址；商圈：测试商圈；附近：地标甲、地标乙、地标丙'));
 assert(!h2.children[0].children.some(n=>n.textContent==='浙江省 · 杭州市'), 'success replaces local address');
 let h3=new N(),s3={active:true,locationSession:{live:true,started:false,text:''}};ctx.showMap(h3,{latitude:30,longitude:120},3,s3);await new Promise(setImmediate);tick(1499);ctx.disposeMap(s3);tick(1);assert.equal(calls,2,'cancel pending dwell');
 let h4=new N(),s4={active:true,locationSession:{live:true,started:false,text:''}};ctx.showMap(h4,{latitude:30,longitude:120,admin_names:['广东省']},4,s4);await new Promise(setImmediate);tick(1500);callbacks[2](null);assert(h4.children[0].children.some(n=>n.textContent==='百度位置暂不可用'));assert(h4.children[0].children.some(n=>n.textContent==='广东省'), 'failure preserves local address');
 // A refresh of the same presentation attaches to its existing flight.
 let shared={live:true,started:false,text:''},h5=new N(),s5={active:true,locationSession:shared};ctx.showMap(h5,{latitude:30,longitude:120},5,s5);await new Promise(setImmediate);tick(1500);assert.equal(calls,4);
 s5.active=false;ctx.disposeMap(s5,true);let h6=new N(),s6={active:true,locationSession:shared};ctx.showMap(h6,{latitude:30,longitude:120},5,s6);await new Promise(setImmediate);tick(1500);assert.equal(calls,4);callbacks[3]({address:'刷新后地址'});assert(h6.children[0].children.some(n=>n.textContent==='刷新后地址'));
 holdLoad=true;let h7=new N(),s7={active:true,locationSession:{live:true,started:false,text:''}};ctx.showMap(h7,{latitude:30,longitude:120},7,s7);await new Promise(setImmediate);authHandler();releaseLoad();await new Promise(setImmediate);tick(1500);assert.equal(calls,4,'authentication failure does not query');

})().catch(e=>{console.error(e);process.exitCode=1});
