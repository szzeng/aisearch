const fs=require('fs'),vm=require('vm'),assert=require('assert');
const stored=new Set(), batches=[], calls=[], posts=[]; let release;
const rows=Array.from({length:101},(_,i)=>({asset_id:i+1,geo_fact_id:'synthetic-'+(i+1),input_revision:'a'.repeat(64),fact_revision:1,longitude:110+i/10000,latitude:30}));
const flush=()=>new Promise(r=>setImmediate(r));
async function until(pred) { for(let i=0;i<100;i++){if(pred())return;await flush()} throw Error('timed out'); }
function page(){
 const events={},nodes={};
 function node(id){return nodes[id] ||= {value:'',checked:false,disabled:false,open:true,textContent:'',addEventListener(n,f){events[id+':'+n]=f},focus(){},querySelectorAll(){return []},setAttribute(){}}}
 const document={getElementById:node,querySelector:()=>({}),cookie:'ps_csrf=test',readyState:'loading',addEventListener(){}};
 const window={BMap:{},confirm:()=>true,addEventListener(){},navigator:{locks:{request:(_n,_o,fn)=>Promise.resolve().then(()=>fn({}))}},AISEARCH_BAIDU:{convertPoints(points){calls.push(points.length);if(calls.length===2)return new Promise(r=>{release=()=>r(points)});return Promise.resolve(points)}}};
 function fetch(url,opts={}) {let data={}; if(url.endsWith('/coordinate-batch')){const after=JSON.parse(opts.body).after_asset_id;batches.push(after);data={items:rows.filter(r=>r.asset_id>after&&!stored.has(r.asset_id)).slice(0,100)}} else if(url.endsWith('/coordinate-candidates')){const items=JSON.parse(opts.body).items;posts.push(items.map(r=>r.asset_id));items.forEach(r=>stored.add(r.asset_id));data={saved:items.length}} else if(url.endsWith('/coordinate-progress'))data={ready:stored.size,total:101,pending:101-stored.size,automatic:false};return Promise.resolve({ok:true,json:()=>Promise.resolve(data)})}
 let source=fs.readFileSync('src/photo_search/web/map.js','utf8');const marker='  if (document.readyState === "loading")';source=source.slice(0,source.lastIndexOf(marker))+'  window.setupTest=function(){connectSettingsUi(); runtimeConfig={ak:"synthetic"};map={};}; window.testStart=prepareCoordinates; window.testPause=function(){cancelCoordinatePreparation(false)};\n})();';
 vm.runInNewContext(source,{AbortController,window,document,fetch,location:{search:'',reload(){}},setTimeout,clearTimeout,setInterval,clearInterval,URLSearchParams,Map,Set,Promise,Number,Math,JSON,isFinite});window.setupTest();return {click(id){if(id==='baidu-coordinate-start')window.testStart();else window.testPause()},node,window};
}
(async()=>{
 for(const reloadBeforeResume of [false,true]){
  stored.clear();batches.length=0;calls.length=0;posts.length=0;release=null;
  let p=page();p.click('baidu-coordinate-start');await until(()=>!!release);
  assert.equal(stored.size,100);assert.deepStrictEqual(calls,[100,1]);
  p.click('baidu-coordinate-pause');release();await flush();await flush();
  assert.equal(stored.size,100,'paused in-flight result must not be saved');
  assert.deepStrictEqual(posts,[Array.from({length:100},(_,i)=>i+1)]);
  if(reloadBeforeResume)p=page();
  p.click('baidu-coordinate-start');await until(()=>stored.size===101);await flush();await flush();
  assert.deepStrictEqual(calls,[100,1,1]);assert.deepStrictEqual(posts[1],[101]);
  assert.equal(batches.at(-2),0,'resume seeks missing items from saved state');
  const count=calls.length;p=page();p.click('baidu-coordinate-start');await flush();await flush();
  assert.equal(calls.length,count,'fresh page skips all saved members');
 }
 console.log('ok');
})().catch(e=>{console.error(e);process.exitCode=1});
