const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const document={readyState:'loading',addEventListener(){}};const window={AbortController};
let code=fs.readFileSync('src/photo_search/web/app.js','utf8');
code=code.replace('  if (document.readyState === "loading")', `  globalThis.ui={state,loadSources,renderSources,restoreSourceStatistics,setup(run,list){request=run; els={sourcesList:list,sourcesStatus:{},views:{sources:{hidden:false},browse:{hidden:true}},browseSource:{},browseOrder:{},browseCaptureFrom:{},browseCaptureTo:{}}; updateSourceActions=updateGlobalRefreshActions=updateFirstUseGuide=renderSourceOptions=updateSearchScopeAction=()=>{}; loadSourcePaths=()=>Promise.resolve();}};
  if (document.readyState === "loading")`);
const context={document,window,setTimeout,clearTimeout};vm.createContext(context);vm.runInContext(code,context);const ui=context.ui;
function el(tag){return {tag,children:[],attrs:{},hidden:false,open:false,textContent:'',appendChild(x){this.children.push(x);return x},setAttribute(k,v){this.attrs[k]=String(v)},getAttribute(k){return this.attrs[k]},addEventListener(k,f){this[k]=f},querySelectorAll(){return []}}}
document.createElement=el;const list=el('ul');Object.defineProperty(list,'textContent',{set(){this.children=[]},get(){return ''}});
let pending, details=0;ui.setup(path=>{if(path==='/sources/summary')return new Promise((resolve,reject)=>pending={resolve,reject});details++;return new Promise(()=>{})},list);
ui.state.sources=[{source_id:1,display_name:'old'}];ui.state.sourcesLoaded=true;ui.state.sourcePathsLoaded=true;ui.state.sourcePathsById={'1':'old-path'};
function find(n){if(n.attrs&&n.attrs['data-statistics-refresh'])return n;for(const c of n.children||[]){let x=find(c);if(x)return x;}return null;}
const flush=()=>new Promise(setImmediate);
(async()=>{ui.renderSources();const staleButton=find(list);let request=ui.loadSources();staleButton.click();assert.equal(details,0,'old card must not initiate a request during summary');pending.reject({code:'TEMP',message:'failed'});await request;assert.equal(find(list).disabled,false,'summary failure must leave refresh retryable');
window.SourceStatisticsCache={fingerprint:()=>Promise.resolve(null),read:()=>[],write:()=>{},clean:x=>x};
ui.state.sourceStatisticsSnapshots={'1':{source_id:'1',root_fingerprint:'',sessionPath:'old-path',sourceVersion:ui.state.sourcesRequestVersion,counts:{assets:5},detail_rows:[],stale:true}};
ui.state.sourcePathsById={'1':'old-path'};ui.restoreSourceStatistics(ui.state.sourcesRequestVersion);await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,5,'no crypto preserves session snapshot with matching path');
ui.state.sourceStatisticsSnapshots={'1':{source_id:'1',root_fingerprint:'',sessionPath:null,sourceVersion:ui.state.sourcesRequestVersion,counts:{assets:9},detail_rows:[],stale:false}};
ui.state.sourcePathsById={'1':'old-path'};ui.restoreSourceStatistics(ui.state.sourcesRequestVersion);await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,9,'fast successful refresh survives delayed path');
ui.state.sourcePathsById={'1':'different'};ui.restoreSourceStatistics(ui.state.sourcesRequestVersion);await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'],undefined,'reused ID must not inherit session snapshot');
})().catch(e=>{console.error(e);process.exitCode=1});
