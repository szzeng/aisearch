const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const document={readyState:'loading',addEventListener(){}};const window={AbortController};
let code=fs.readFileSync('src/photo_search/web/app.js','utf8');
code=code.replace('  if (document.readyState === "loading")', `  globalThis.ui={state,loadSources,renderSources,restoreSourceStatistics,setup(run,list){request=run; els={sourcesList:list,sourcesStatus:{},views:{sources:{hidden:false},browse:{hidden:true}},browseSource:{},browseOrder:{},browseCaptureFrom:{},browseCaptureTo:{}}; updateSourceActions=updateGlobalRefreshActions=updateFirstUseGuide=renderSourceOptions=updateSearchScopeAction=()=>{}; loadSourcePaths=()=>Promise.resolve();}};
  if (document.readyState === "loading")`);
const context={document,window,setTimeout,clearTimeout};vm.createContext(context);vm.runInContext(code,context);const ui=context.ui;
function el(tag){return {tag,children:[],attrs:{},hidden:false,open:false,textContent:'',appendChild(x){this.children.push(x);return x},setAttribute(k,v){this.attrs[k]=String(v)},getAttribute(k){return this.attrs[k]},addEventListener(k,f){this[k]=f},querySelectorAll(){return []}}}
document.createElement=el;const list=el('ul');Object.defineProperty(list,'textContent',{set(){this.children=[]},get(){return ''}});
let pending, calls=[];ui.setup(path=>{if(path==='/sources/summary')return new Promise((resolve,reject)=>pending={resolve,reject});return new Promise((resolve,reject)=>calls.push({path,resolve,reject}))},list);
ui.state.sources=[{source_id:1,display_name:'old'}];ui.state.sourcesLoaded=true;ui.state.sourcePathsLoaded=true;ui.state.sourcePathsById={'1':'old-path'};ui.state.sourceStatisticsActive=true;
function find(n){if(n.attrs&&n.attrs['data-statistics-refresh'])return n;for(const c of n.children||[]){let x=find(c);if(x)return x;}return null;}
const flush=()=>new Promise(setImmediate);
(async()=>{
 ui.renderSources();const staleButton=find(list);let request=ui.loadSources();staleButton.click();assert.equal(calls.length,0,'old card must not initiate a request during summary');pending.reject({code:'TEMP',message:'failed'});await request;assert.equal(find(list).disabled,false,'summary failure must leave refresh retryable');
 // A server-validated snapshot does not depend on the paths response.
 ui.state.sourcePathsLoaded=false;ui.restoreSourceStatistics(ui.state.sourcesRequestVersion);assert.equal(calls[0].path,'/source-statistics');
 calls[0].resolve({body:{snapshots:[{source_id:1,detail:{counts:{assets:5},progress:{stages:{}}},stale:false}]}});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,5);
 // An invalidation that happens while restoration is in flight rejects the older result.
 ui.restoreSourceStatistics(ui.state.sourcesRequestVersion);ui.state.sourceStatisticsStaleEpoch++;
 calls[1].resolve({body:{snapshots:[{source_id:1,detail:{counts:{assets:9},progress:{stages:{}}}}]}});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,true);
 // If history cannot be read, keep a prior same-path result as stale.
 ui.state.sourceStatisticsSnapshots['1'].identityPath='old-path';ui.state.sourcePathsLoaded=true;ui.state.sourcePathsById={'1':'old-path'};ui.state.sourceStatisticsActive=true;
 ui.restoreSourceStatistics(ui.state.sourcesRequestVersion);calls[2].reject({message:'offline'});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,9);assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,true);
 ui.state.sourcePathsById={'1':'different'};ui.restoreSourceStatistics(ui.state.sourcesRequestVersion);calls[3].reject({message:'offline'});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'],undefined);
 // A later history request wins, even when an earlier one finishes last.
 ui.restoreSourceStatistics(ui.state.sourcesRequestVersion);ui.restoreSourceStatistics(ui.state.sourcesRequestVersion);
 calls[5].resolve({body:{snapshots:[{source_id:1,detail:{counts:{assets:12},progress:{stages:{}}}}]}});await flush();
 calls[4].resolve({body:{snapshots:[{source_id:1,detail:{counts:{assets:2},progress:{stages:{}}}}]}});await flush();
 assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,12);
 // A new list hides old per-session data before an ID can be reused.
 request=ui.loadSources();assert.equal(ui.state.sourceStatisticsRestoreReady,false);pending.reject({message:'offline'});await request;
})().catch(e=>{console.error(e);process.exitCode=1});
