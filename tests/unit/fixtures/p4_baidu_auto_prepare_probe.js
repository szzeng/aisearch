const fs=require('fs'),vm=require('vm'),assert=require('assert');
const tick=()=>new Promise(r=>setImmediate(r));
async function wait(f){for(let i=0;i<100;i++){if(f())return;await tick()}throw Error('timeout')}
function make(enabled,held){
 let handlers={},nodes={},requests=[],release=null,saved=0,converted=0;
 function node(id){return nodes[id] ||= {value:'',checked:false,disabled:false,open:false,textContent:'',addEventListener(n,f){handlers[id+':'+n]=f},focus(){},querySelectorAll(){return []},setAttribute(){}}}
 const document={getElementById:node,querySelector:()=>({}),cookie:'ps_csrf=test',readyState:'loading',addEventListener(){}};
 const window={BMap:{},confirm:()=>true,addEventListener(n,f){handlers['window:'+n]=f},navigator:{locks:{request:(_n,_o,f)=>Promise.resolve().then(()=>f({}))}},AISEARCH_BAIDU:{convertPoints(p){converted++;return held?new Promise(r=>{release=()=>r(p)}):Promise.resolve(p)}}};
 const row={asset_id:1,geo_fact_id:'synthetic',input_revision:'a'.repeat(64),fact_revision:1,longitude:1,latitude:1};
 function fetch(url,opts={}){requests.push(url);let data={};if(url.endsWith('/coordinate-revisions'))data={automatic:enabled,member:1};else if(url.endsWith('/coordinate-batch'))data={items:saved?[]:[row]};else if(url.endsWith('/coordinate-candidates')){saved++;data={saved:1}}else if(url.endsWith('/coordinate-progress'))data={ready:saved,total:1,pending:1-saved,automatic:enabled};return Promise.resolve({ok:true,json:()=>Promise.resolve(data)})}
 let source=fs.readFileSync('src/photo_search/web/map.js','utf8');source=source.slice(0,source.lastIndexOf('  if (document.readyState === "loading")'))+'  window.testStart=function(){connectSettingsUi();runtimeConfig={ak:"synthetic"};map={};startCoordinateAutomatic();};\n})();';
 vm.runInNewContext(source,{AbortController,window,document,fetch,location:{search:'',reload(){}},setTimeout,clearTimeout,setInterval:()=>1,clearInterval(){},URLSearchParams,Map,Set,Promise,Number,Math,JSON,isFinite});
 window.testStart();return {handlers,requests,get release(){return release},get saved(){return saved},get converted(){return converted}};
}
(async()=>{let a=make(true,false);await wait(()=>a.saved===1);assert.equal(a.converted,1);await tick();let before=a.requests.filter(x=>x.endsWith('/coordinate-revisions')).length;a.handlers['window:pagehide']();a.handlers['window:pageshow']();await wait(()=>a.requests.filter(x=>x.endsWith('/coordinate-revisions')).length>before);assert.equal(a.converted,1,'BFCache recovery skips completed coordinates');let b=make(false,false);await wait(()=>b.saved===1);assert.equal(b.converted,1,'legacy disabled preference no longer disables automatic preparation');let c=make(true,true);await wait(()=>c.release);c.handlers['window:pagehide']();c.release();await tick();await tick();assert.equal(c.saved,0,'late conversion after pagehide cannot save');console.log('ok')})().catch(e=>{console.error(e);process.exitCode=1});
