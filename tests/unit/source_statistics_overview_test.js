const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
const document = {readyState:'loading', addEventListener(){}};
const window = {AbortController};
let code = fs.readFileSync('src/photo_search/web/app.js','utf8');
code = code.replace('  if (document.readyState === "loading")', `  globalThis.ui = {state, renderSources, restoreSourceStatistics, maybeRefreshSourceStatistics, markSourceStatisticsStale, pollRefresh, refreshLibrary, setup(run, list) {
 request = run; els = {sourcesList:list, sourcesStatus:{}, refreshStatus:{}, views:{sources:{hidden:false}}};
 updateSourceActions = updateGlobalRefreshActions = () => {}; renderRefresh = status => {state.refreshRunning = !!status.running}; loadSources = () => {maybeRefreshSourceStatistics(); return Promise.resolve()};
 }};
  if (document.readyState === "loading")`);
const context = {document, window, setTimeout, clearTimeout}; vm.createContext(context); vm.runInContext(code, context);
function el(tag){return {tag,children:[],attrs:{},textContent:'',appendChild(x){this.children.push(x);return x;},append(...xs){this.children.push(...xs);},setAttribute(k,v){this.attrs[k]=String(v)},addEventListener(k,f){this[k]=f},querySelectorAll(){return []}}}
document.createElement=el; document.createElementNS=(_ns,tag)=>el(tag);
const list=el('ul');Object.defineProperty(list,'textContent',{set(){this.children=[]},get(){return ''}});
const ui=context.ui, calls=[]; let stored=[]; const fp='a'.repeat(64);
window.SourceStatisticsCache={fingerprint:()=>Promise.resolve(fp),read:()=>stored.map(x=>({...x})),clean:x=>({...x}),write:x=>{stored=x.map(y=>({...y}));return true},now:()=> '2026-01-01'};
ui.setup((path,opts)=>new Promise((resolve,reject)=>calls.push({path,opts,resolve,reject})),list);
ui.state.sources=[{source_id:1,display_name:'A'},{source_id:2,display_name:'B'}];ui.state.sourcesLoaded=true;ui.state.sourcePathsLoaded=true;ui.state.sourcePathsById={'1':'path1','2':'path2'};ui.state.sourceStatisticsStatusKnown=true;
const flush=()=>new Promise(setImmediate);
const full=(id,count)=>({source_id:id,root_path:'path'+id,counts:{assets:count,locations_present:count,locations_missing:0},progress:{stages:{semantic:{state:'SEARCHABLE',confirmed:count,total:count},taken_time:{state:'COMPLETE'},gps:{state:'PENDING'},place:{state:'UNAVAILABLE'},face:{state:'IN_PROGRESS'},ocr:{state:'COMPLETE',succeeded:count,fallback_ordered:id===1?1:0,fallback_uncertain:id===2?1:0}}}});
function allText(n){return [n.textContent,...(n.children||[]).map(allText)].join(' ')}
(async()=>{
 ui.restoreSourceStatistics(0);await flush();assert.equal(calls.length,1);assert.equal(calls[0].path,'/sources');
 calls[0].resolve({body:{sources:[full(1,3),full(2,5)]}});await flush();
 assert.equal(stored.length,2);assert.match(allText(list.children[0]),/画面搜索索引 3 \/ 3/);assert.match(allText(list.children[1]),/定位信息 待处理/);assert.match(allText(list.children[1]),/人物 处理中/);assert.match(allText(list.children[0]),/可能 GPU 故障转 CPU 1 张/);assert.match(allText(list.children[1]),/无法确认是否兜底/);assert.match(allText(list.children[0]), /上次读取：[^ ·]+[^·]*[0-9]{2}:[0-9]{2}:[0-9]{2}/);assert.doesNotMatch(allText(list.children[0]),/2026-01-01T00:00:00/);
 ui.state.sourceStatisticsSnapshots={};ui.restoreSourceStatistics(0);await flush();assert.equal(calls.length,1);assert.equal(ui.state.sourceStatisticsSnapshots['2'].counts.assets,5);assert.match(allText(list.children[0]),/可能 GPU 故障转 CPU 1 张/);
 delete ui.state.sourceStatisticsSnapshots['2'];stored=stored.filter(x=>x.source_id!=='2');ui.restoreSourceStatistics(0);await flush();assert.equal(calls.length,2);
 calls[1].reject({code:'TEMP',message:'failed'});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,3);
 ui.markSourceStatisticsStale();assert.equal(stored[0].stale,true);ui.state.sourceStatisticsSnapshots={};ui.restoreSourceStatistics(0);await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,true);assert.equal(calls.length,3);
 calls[2].resolve({body:{sources:[full(1,7),full(2,9)]}});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,false);assert.equal(ui.state.sourceStatisticsSnapshots['2'].counts.assets,9);
 // An in-flight read invalidated by a task cannot replace the prior snapshot.
 ui.markSourceStatisticsStale();ui.maybeRefreshSourceStatistics();assert.equal(calls.length,4);ui.state.refreshRunning=true;ui.markSourceStatisticsStale();calls[3].resolve({body:{sources:[full(1,99),full(2,99)]}});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,7);assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,true);
 ui.state.refreshRunning=false;ui.maybeRefreshSourceStatistics();assert.equal(calls.length,5);calls[4].resolve({body:{sources:[full(1,10),full(2,11)]}});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['2'].counts.assets,11);
 // Existing terminal status on a fresh page does not invalidate a complete cache.
 ui.pollRefresh(); calls[5].resolve({body:{state:'COMPLETE',running:false,refresh_id:'old'}});await flush();assert.equal(calls.length,6);
 // A running task followed by a partial failure triggers one batch for every source.
 ui.pollRefresh(); calls[6].resolve({body:{state:'SCANNING',running:true,refresh_id:'new'}});await flush();
 assert.equal(stored[0].stale,true); if(ui.state.refreshTimer !== null) {clearTimeout(ui.state.refreshTimer);ui.state.refreshTimer=null;}
 ui.pollRefresh(); calls[7].resolve({body:{state:'PARTIAL_FAILED',running:false,refresh_id:'new'}});await flush();
 assert.equal(calls[8].path,'/sources');calls[8].resolve({body:{sources:[full(1,12),full(2,13)]}});await flush();
 assert.equal(ui.state.sourceStatisticsSnapshots['2'].counts.assets,13); assert.equal(stored[0].stale,false);
 ui.pollRefresh();calls[9].resolve({body:{state:'PARTIAL_FAILED',running:false,refresh_id:'new'}});await flush();assert.equal(calls.length,10);
 // A task accepted before its first poll may already be terminal; invalidate browse and refresh all.
 ui.state.browse.loaded=true;
 ui.refreshLibrary([1], 'build'); let post=calls.length-1;
 assert.equal(calls[post].opts.method,'POST'); assert.equal(stored[0].stale,true);
 function find(n,p){if(p(n))return n;for(const child of n.children||[]){const found=find(child,p);if(found)return found;}return null;}
 const manual=find(list.children[0],x=>x.attrs && x.attrs['data-statistics-refresh']==='1');
 manual.click(); let detail=calls.length-1; assert.equal(calls[detail].path,'/sources/1');
 calls[detail].resolve({body:full(1,14)}); await flush(); assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,true); assert.ok(stored.find(x=>x.source_id==='1').stale);
 calls[post].resolve({body:{accepted:true,running:true,mode:'build',source_ids:[1]}});await flush(); let poll=calls.length-1;
 calls[poll].resolve({body:{state:'COMPLETE',running:false,refresh_id:'fast'}});await flush();
 assert.equal(ui.state.browse.loaded,false);let batch=calls.length-1;assert.equal(calls[batch].path,'/sources');calls[batch].resolve({body:{sources:[full(1,15),full(2,16)]}});await flush();
 // An ambiguous POST failure still checks the server and refreshes the affected snapshots.
 ui.state.browse.loaded=true;ui.refreshLibrary([1],'refresh');post=calls.length-1;calls[post].reject({message:'lost response'});await flush();poll=calls.length-1;assert.equal(calls[poll].path,'/library/refresh');
 calls[poll].resolve({body:{state:'COMPLETE',running:false,refresh_id:'uncertain'}});await flush();assert.equal(ui.state.browse.loaded,false);batch=calls.length-1;assert.equal(calls[batch].path,'/sources');calls[batch].resolve({body:{sources:[full(1,17),full(2,18)]}});await flush();
 // Initial status failure schedules the existing poll and a later success unblocks missing snapshots.
 ui.state.sourceStatisticsStatusKnown=false;delete ui.state.sourceStatisticsSnapshots['2'];ui.pollRefresh();poll=calls.length-1;calls[poll].reject({message:'offline'});await flush();assert.notEqual(ui.state.refreshTimer,null);clearTimeout(ui.state.refreshTimer);ui.state.refreshTimer=null;
 ui.pollRefresh();poll=calls.length-1;calls[poll].resolve({body:{state:'IDLE',running:false}});await flush();batch=calls.length-1;assert.equal(calls[batch].path,'/sources');calls[batch].resolve({body:{sources:[full(1,19),full(2,20)]}});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['2'].counts.assets,20);
 // An old in-flight status request cannot suppress recovery after an ambiguous POST.
 ui.pollRefresh();let oldPoll=calls.length-1;ui.refreshLibrary([1],'build');post=calls.length-1;calls[post].reject({message:'lost response'});await flush();assert.equal(calls.length,post+1);
 calls[oldPoll].resolve({body:{state:'IDLE',running:false}});await flush();assert.notEqual(ui.state.refreshTimer,null);clearTimeout(ui.state.refreshTimer);ui.state.refreshTimer=null;
 ui.pollRefresh();poll=calls.length-1;calls[poll].reject({message:'still offline'});await flush();assert.notEqual(ui.state.refreshTimer,null);clearTimeout(ui.state.refreshTimer);ui.state.refreshTimer=null;
 let before=calls.length;ui.maybeRefreshSourceStatistics();assert.equal(calls.length,before);
 find(list.children[0],x=>x.attrs && x.attrs['data-statistics-refresh']==='1').click();detail=calls.length-1;calls[detail].resolve({body:full(1,90)});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,true);assert.equal(stored.find(x=>x.source_id==='1').stale,true);
 ui.pollRefresh();poll=calls.length-1;calls[poll].resolve({body:{state:'COMPLETE',running:false,refresh_id:'recovered'}});await flush();batch=calls.length-1;assert.equal(calls[batch].path,'/sources');calls[batch].resolve({body:{sources:[full(1,21),full(2,22)]}});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['2'].counts.assets,22);
 // A status failure while a batch is in flight invalidates its late result.
 ui.state.sourceStatisticsActive=false;ui.state.refreshRunning=false;ui.state.sourceStatisticsStatusKnown=true;
 ui.markSourceStatisticsStale();ui.maybeRefreshSourceStatistics();let lateBatch=calls.length-1;assert.equal(calls[lateBatch].path,'/sources');
 ui.pollRefresh();poll=calls.length-1;calls[poll].reject({code:'NETWORK_ERROR',message:'offline'});await flush();assert.equal(ui.state.refreshStatusReadFailed,true);
 calls[lateBatch].resolve({body:{sources:[full(1,999),full(2,999)]}});await flush();assert.notEqual(ui.state.sourceStatisticsSnapshots['1'].counts.assets,999);assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,true);
 let countBefore=calls.length;ui.maybeRefreshSourceStatistics();assert.equal(calls.length,countBefore);
 // A failed status read cannot make a freshly read snapshot look confirmed.
 ui.renderSources();
 find(list.children[0],x=>x.attrs && x.attrs['data-statistics-refresh']==='1').click();detail=calls.length-1;calls[detail].resolve({body:full(1,101)});await flush();
 assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,true);assert.match(allText(list.children[0]),/任务状态读取失败/);
 ui.pollRefresh();poll=calls.length-1;calls[poll].resolve({body:{state:'IDLE',running:false}});await flush();
 batch=calls.length-1;assert.equal(calls[batch].path,'/sources');calls[batch].resolve({body:{sources:[full(1,102),full(2,22)]}});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,false);
 // Concurrent starts keep the remaining request pending when the first response arrives.
 ui.refreshLibrary([1],'build');let firstPost=calls.length-1;ui.refreshLibrary([2],'build');let secondPost=calls.length-1;assert.equal(ui.state.sourceStatisticsStartPending,2);
 calls[firstPost].resolve({body:{accepted:false,running:false}});await flush();assert.equal(ui.state.sourceStatisticsStartPending,1);assert.equal(ui.state.sourceStatisticsActive,false);assert.equal(ui.state.refreshRunning,false);
 find(list.children[0],x=>x.attrs && x.attrs['data-statistics-refresh']==='1').click();detail=calls.length-1;calls[detail].resolve({body:full(1,100)});await flush();assert.equal(stored.find(x=>x.source_id==='1').stale,true);
 calls[secondPost].resolve({body:{accepted:true,running:true,mode:'build',source_ids:[2]}});await flush();assert.equal(ui.state.sourceStatisticsStartPending,0);
 // Fresh persisted counts do not carry live build progress across a restart.
 ui.state.refreshRunning=false;ui.state.sourceStatisticsActive=false;ui.state.sourceStatisticsStatusKnown=true;ui.state.sourceBuildProgress={};
 stored=stored.map(x=>({...x,stale:false}));ui.state.sourceStatisticsSnapshots={};
 const prior=calls.length;ui.restoreSourceStatistics(0);await flush();assert.equal(calls.length,prior+1);assert.equal(calls[prior].path,'/sources');
 calls[prior].resolve({body:{sources:[full(1,21),full(2,22)]}});await flush();assert.ok(ui.state.sourceBuildProgress['1']);ui.maybeRefreshSourceStatistics();assert.equal(calls.length,prior+1);
 assert.ok(calls.every(x=>x.path==='/sources'||x.path==='/sources/1'||x.path==='/library/refresh'));
})().catch(e=>{console.error(e);process.exitCode=1});
