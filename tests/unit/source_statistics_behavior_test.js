const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
const document = {readyState:'loading', addEventListener(){}};
const window = {AbortController};
const guide={hidden:true}, modelStatus={textContent:''};
document.getElementById = id => id==='first-use-guide' ? guide : id==='first-use-model-status' ? modelStatus : null;
let code = fs.readFileSync('src/photo_search/web/app.js','utf8');
code = code.replace('  if (document.readyState === "loading")', `  globalThis.ui = {state, renderSources, pollRefresh, restoreSourceStatistics, updateFirstUseGuide, setup(run, list) {
 request = run; els = {sourcesList:list, views:{sources:{hidden:false}}};
 updateSourceActions = updateGlobalRefreshActions = renderRefresh = () => {};
 loadSources = () => Promise.resolve();
 }};
  if (document.readyState === "loading")`);
const context = {document, window, setTimeout, clearTimeout}; vm.createContext(context); vm.runInContext(code, context);
const ui = context.ui;
function el(tag) {return {tag, children:[], attrs:{}, hidden:false, open:false, textContent:'',
 appendChild(x){this.children.push(x); return x;}, append(...xs){this.children.push(...xs);}, setAttribute(k,v){this.attrs[k]=String(v);},
 getAttribute(k){return this.attrs[k];}, addEventListener(k,f){this[k]=f;}, querySelectorAll(selector){let found=[]; function visit(n){if(selector==='[data-source-advanced]' && n.attrs && n.attrs['data-source-advanced']) found.push(n); for(const child of n.children||[]) visit(child);} for(const child of this.children) visit(child); return found;}};}
document.createElement = el; document.createElementNS = (_ns,tag) => el(tag);
const list = el('ul'); Object.defineProperty(list,'textContent',{set(){this.children=[]},get(){return ''}});
const calls=[]; let terminal=null;
ui.setup((path, opts) => {if(path==='/library/refresh') return Promise.resolve({body:terminal});
 return new Promise((resolve,reject)=>calls.push({path,opts,resolve,reject}));}, list);
ui.state.sources=[{source_id:1,display_name:'A'},{source_id:2,display_name:'B'}];
ui.state.sourcesLoaded=true; ui.state.sourcePathsLoaded=true;
function find(n,p){if(p(n))return n;for(const c of n.children||[]){const x=find(c,p);if(x)return x;}return null;}
function card(id){return list.children[id-1]}
function allText(n){return [n.textContent,...(n.children||[]).map(allText)].join(' ')}
function refresh(id){return find(card(id), x=>x.attrs && x.attrs['data-statistics-refresh']===String(id));}
function advanced(id){return find(card(id), x=>x.tag==='details' && x.children.some(y=>y.tag==='summary' && y.textContent.startsWith('更多操作')));}
const flush=()=>new Promise(setImmediate);
(async()=>{
 // Model status can arrive before source identities; a missing model must stay visible.
 ui.state.embeddingManagementStatus={first_run_models:{components:{qwen:{state:'missing'}}},providers:[]};
 ui.state.sourcesLoaded=false;ui.updateFirstUseGuide();assert.equal(guide.open,true);
 ui.state.sourcesLoaded=true;ui.state.sources=[{source_id:1}];ui.updateFirstUseGuide();assert.equal(guide.open,true);
 ui.state.firstUseGuideInitialized=false;ui.state.firstUseModelGuideInitialized=false;ui.state.embeddingManagementStatus=null;guide.open=undefined;
 ui.state.sourcesLoaded=false;ui.updateFirstUseGuide();assert.equal(guide.open,undefined);
 ui.state.sourcesLoaded=true;ui.state.sources=[];ui.updateFirstUseGuide();assert.equal(guide.open,true);
 guide.open=false; ui.updateFirstUseGuide(); assert.equal(guide.open,false);
 ui.state.sourcesLoadFailed=true;ui.updateFirstUseGuide();assert.equal(guide.open,false);ui.state.sourcesLoadFailed=false;
 ui.state.embeddingManagementStatus={first_run_models:{components:{qwen:{state:'missing'}}},providers:[]};
 ui.updateFirstUseGuide();assert.equal(guide.open,true);assert.match(modelStatus.textContent,/缺失/); guide.open=false;
 ui.state.sources=[{source_id:1,display_name:'A'},{source_id:2,display_name:'B'}];ui.updateFirstUseGuide();assert.equal(guide.open,false);
 ui.renderSources(); assert.equal(calls.length,0);
 let d=advanced(1); assert.ok(d); assert.equal(find(card(1),x=>x.tag==='summary' && x.textContent==='任务与统计明细'),null);
 for (const name of ['data-scan','data-delete']) assert.ok(find(d,x=>x.attrs && x.attrs[name]==='1'));
 assert.equal(find(d,x=>x.attrs && x.attrs['data-build']==='1'),null); assert.ok(find(card(1),x=>x.attrs && x.attrs['data-primary-build']==='1'));
 d.open=true; d.toggle(); d.open=false; d.toggle(); d.open=true; d.toggle(); assert.equal(calls.length,0);
 ui.renderSources(); assert.equal(advanced(1).open,true);
 // Browser toggle events are asynchronous: redraw before the event, then deliver it late.
 let oldAdvanced=advanced(1);oldAdvanced.open=false;ui.renderSources();assert.equal(advanced(1).open,false);
 oldAdvanced.toggle();assert.equal(ui.state.sourceAdvancedOpen['1'],false);
 oldAdvanced=advanced(1);oldAdvanced.open=true;ui.renderSources();assert.equal(advanced(1).open,true);
 oldAdvanced.toggle();assert.equal(ui.state.sourceAdvancedOpen['1'],true);
 ui.state.sourceStatisticsFingerprints['1']='same';ui.state.sourceStatisticsLastFingerprints['1']='same';
 ui.state.sourceDetails['1']={progress:{built:true,stages:{semantic:{state:'SEARCHABLE'}}}};ui.renderSources();
 let primary=find(card(1),x=>x.attrs && x.attrs['data-primary-build']==='1');assert.equal(primary.hidden,false);assert.equal(primary.textContent,'建库/补齐');
 delete ui.state.sourceDetails['1'];delete ui.state.sourceStatisticsFingerprints['1'];delete ui.state.sourceStatisticsLastFingerprints['1'];
 refresh(1).click(); refresh(1).click(); assert.equal(calls.length,1); refresh(2).click(); assert.equal(calls.length,1);
 calls[0].resolve({body:{counts:{assets:3,locations_present:3,locations_missing:0},progress:{stages:{semantic:{state:'SEARCHABLE',confirmed:3,total:3},gps:{state:'COMPLETE'}}}}}); await flush();
 assert.equal(calls.length,2); assert.equal(calls[1].path,'/sources/2');
 assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,3); assert.match(allText(card(1)),/3 张资产/); assert.match(allText(card(1)),/画面搜索索引 3 \/ 3/); assert.match(allText(card(1)),/定位信息 完成/); assert.equal(advanced(1).open,true);
 calls[1].reject({code:'TEMP',message:'failed'}); await flush();
 refresh(1).click(); assert.equal(calls.length,3); calls[2].reject({code:'TEMP',message:'failed'}); await flush();
 assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,3);
 ui.state.sourceStatisticsActive=true; terminal={state:'COMPLETE',running:false,refresh_id:'r1'}; ui.pollRefresh(); await flush();
 assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,true); assert.equal(ui.state.sourceDetails['1'],undefined); assert.equal(calls.length,3);
 // A late response from a refresh started before a build terminal cannot replace the snapshot.
 refresh(1).click(); assert.equal(calls.length,4);
 ui.state.sourceStatisticsActive=true; terminal={state:'FAILED',running:false,refresh_id:'r2'}; ui.pollRefresh(); await flush();
 assert.equal(calls[3].opts.signal.aborted,true);
 calls[3].resolve({body:{counts:{assets:999}}}); await flush();
 assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,3);
 // Only matching path fingerprints can recover persisted rows; removed sources are pruned.
 let written;
 const one='a'.repeat(64), other='b'.repeat(64);
 window.SourceStatisticsCache={fingerprint: path=>Promise.resolve(path==='new-path'?other:one),
   read:()=>[{source_id:'1',root_fingerprint:one,counts:{assets:44},detail_rows:[],fetched_at:'old'}],
   clean:item=>item,write:items=>{written=items;}};
 ui.state.sources=[{source_id:1,display_name:'renamed'}];
 ui.state.sourceStatisticsSnapshots={}; ui.state.sourcePathsById={'1':'new-path'};
 ui.restoreSourceStatistics(ui.state.sourcesRequestVersion); await flush();
 assert.equal(ui.state.sourceStatisticsSnapshots['1'],undefined); assert.equal(written.length,0);
 ui.state.sourcePathsById={'1':'same-path'};
 ui.restoreSourceStatistics(ui.state.sourcesRequestVersion); await flush();
 assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,44);
 ui.state.sourceStatisticsSnapshots={'1':{source_id:'1',root_fingerprint:'',sessionPath:null,counts:{assets:777},detail_rows:[]}};
 ui.restoreSourceStatistics(ui.state.sourcesRequestVersion); await flush();
 assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,44, 'pathless snapshot cannot be assigned to a newly resolved root');
 ui.state.sources=[]; ui.restoreSourceStatistics(ui.state.sourcesRequestVersion); await flush();
 assert.equal(Object.keys(ui.state.sourceStatisticsSnapshots).length,0); assert.equal(written.length,0);
})().catch(e=>{console.error(e);process.exitCode=1});
