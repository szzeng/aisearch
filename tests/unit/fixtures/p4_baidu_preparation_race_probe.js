const fs=require('fs'),vm=require('vm'),assert=require('assert');
const handlers={},nodes={}; let resolveRevision,batches=0;
function node(id){return nodes[id] ||= {value:'',open:false,addEventListener(){},focus(){},querySelectorAll(){return []},setAttribute(){}}}
const document={getElementById:node,querySelector:()=>({}),cookie:'ps_csrf=test',readyState:'loading',addEventListener(){}};
const window={BMap:{},addEventListener(n,f){handlers[n]=f},navigator:{locks:{request:(_n,_o,fn)=>Promise.resolve().then(()=>fn({}))}}};
function fetch(url){if(url.endsWith('/coordinate-revisions'))return new Promise(resolve=>{resolveRevision=()=>resolve({ok:true,json:()=>Promise.resolve({member:1})})});if(url.endsWith('/coordinate-batch'))batches++;return Promise.resolve({ok:true,json:()=>Promise.resolve({items:[]})})}
let source=fs.readFileSync('src/photo_search/web/map.js','utf8');source=source.slice(0,source.lastIndexOf('  if (document.readyState === "loading")'))+'  window.testStart=function(){connectSettingsUi(); map={};startCoordinateAutomatic();};\n})();';
vm.runInNewContext(source,{AbortController,window,document,fetch,location:{search:'',reload(){}},setTimeout,clearTimeout,setInterval:()=>1,clearInterval(){},URLSearchParams,Map,Set,Promise,Number,Math,JSON,isFinite});
(async()=>{window.testStart();assert(resolveRevision);handlers.pagehide();resolveRevision();await new Promise(r=>setImmediate(r));await new Promise(r=>setImmediate(r));assert.equal(batches,0,'late revision must not start conversion after pagehide');console.log('ok')})().catch(e=>{console.error(e);process.exitCode=1});
