const fs=require("fs"), vm=require("vm"), assert=require("assert");
const events={}, nodes={}; let resolveWrite, lockCalls=0, batchCalls=0;
function node(id) { return nodes[id] ||= {id, value:"", checked:false, disabled:false, open:true,
  addEventListener(name, fn) { events[id+":"+name]=fn; }, focus(){}, querySelectorAll(){return []},
  setAttribute(){}, textContent:"", innerHTML:""}; }
const document={getElementById:node,querySelector:()=>({}),cookie:"ps_csrf=test",readyState:"loading",addEventListener(){}};
const window={BMap:{}, confirm:()=>true, addEventListener(){}, navigator:{locks:{request:()=>{lockCalls++;return Promise.resolve();}}}};
function fetch(url,options={}) {
  if (url.endsWith("/coordinate-automatic")) return new Promise(resolve=>{resolveWrite=()=>resolve({ok:true,json:()=>Promise.resolve({})});});
  if (url.endsWith("/coordinate-batch")) batchCalls++;
  return Promise.resolve({ok:true,json:()=>Promise.resolve({ready:0,total:0,pending:0,automatic:true,member:1})});
}
let source=fs.readFileSync("src/photo_search/web/map.js","utf8");
const marker='  if (document.readyState === "loading")';
source=source.slice(0,source.lastIndexOf(marker)) + '  window.setupTest=function(){connectSettingsUi(); runtimeConfig={ak:"synthetic"};};\n})();';
const context={window,document,fetch,location:{search:"",reload(){}},setTimeout,clearTimeout,setInterval,clearInterval,URLSearchParams,Map,Set,Promise,Number,Math,JSON,isFinite};
vm.createContext(context); vm.runInContext(source,context); window.setupTest();
(async()=>{
 const checkbox=node("baidu-coordinate-auto"); checkbox.checked=true;
 events["baidu-coordinate-auto:change"].call(checkbox);
 node("map-settings").open=false; events["map-settings:close"]();
 resolveWrite(); await new Promise(resolve=>setImmediate(resolve));
 assert.equal(lockCalls,0); assert.equal(batchCalls,0);
})().catch(error=>{console.error(error);process.exitCode=1});
