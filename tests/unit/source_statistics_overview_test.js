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
const ui=context.ui, calls=[], timers=[];
ui.setup((path,opts)=>new Promise((resolve,reject)=>calls.push({path,opts,resolve,reject})),list);
context.setTimeout=(fn,delay)=>{const t={fn,delay};timers.push(t);return t};context.clearTimeout=t=>{const i=timers.indexOf(t);if(i>=0)timers.splice(i,1)};
ui.state.sources=[{source_id:1,display_name:'A'},{source_id:2,display_name:'B'}];ui.state.sourcesLoaded=true;ui.state.sourceStatisticsStatusKnown=true;
const flush=()=>new Promise(setImmediate);
const detail=n=>({counts:{assets:n,locations_present:n,locations_missing:0},progress:{stages:{semantic:{state:'SEARCHABLE',confirmed:n,total:n},taken_time:{state:'COMPLETE'},gps:{state:'PENDING'},place:{state:'UNAVAILABLE'},face:{state:'IN_PROGRESS'},ocr:{state:'COMPLETE'}}}});
(async()=>{
 ui.restoreSourceStatistics(0);assert.equal(calls[0].path,'/source-statistics');
 calls[0].resolve({body:{snapshots:[{source_id:1,detail:detail(3),fetched_at:'2026-01-01',stale:false},{source_id:2,detail:detail(5),fetched_at:'2026-01-01',stale:false}]}});await flush();
 assert.equal(calls.length,1,'fresh history needs no full statistic request');assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,3);
 // Missing source automatically gets a single bounded request and retains other history.
 delete ui.state.sourceStatisticsSnapshots['2'];ui.maybeRefreshSourceStatistics();assert.equal(calls[1].path,'/source-statistics/2');ui.maybeRefreshSourceStatistics();assert.equal(calls.length,2);
 calls[1].reject({status:503,message:'busy'});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,3);assert.equal(timers[0].delay,2000);timers.shift().fn();assert.equal(calls.length,3);
 calls[2].reject({status:503,message:'busy'});await flush();assert.equal(timers[0].delay,5000);timers.shift().fn();assert.equal(calls.length,4);
 calls[3].resolve({body:{saved:true,detail:detail(7),fetched_at:'2026-01-01'}});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['2'].counts.assets,7);assert.equal(timers.length,0);
 // Invalidated in-flight response cannot overwrite old history.
 ui.markSourceStatisticsStale();ui.maybeRefreshSourceStatistics();let late=calls.length-1;ui.state.refreshRunning=true;ui.markSourceStatisticsStale();calls[late].resolve({body:{saved:true,detail:detail(999)}});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,3);assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,true);
 ui.state.refreshRunning=false;ui.maybeRefreshSourceStatistics();let next=calls.length-1;calls[next].resolve({body:{saved:false,detail:detail(8)}});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['1'].counts.assets,8);assert.equal(ui.state.sourceStatisticsSnapshots['1'].stale,true);
 // The remaining source can still complete when one persistence write failed.
 next=calls.length-1;assert.equal(calls[next].path,'/source-statistics/2');calls[next].resolve({body:{saved:true,detail:detail(9)}});await flush();assert.equal(ui.state.sourceStatisticsSnapshots['2'].counts.assets,9);
 // Nonretryable errors are not retried and the manual entry remains available.
 ui.state.sourceStatisticsSnapshots={};ui.state.sourceStatisticsRetries={};ui.maybeRefreshSourceStatistics();next=calls.length-1;calls[next].reject({status:404,message:'gone'});await flush();assert.equal(ui.state.sourceStatisticsRetries['1'],3);assert.equal(timers.length,0);
 next=calls.length-1;calls[next].reject({status:404,message:'gone'});await flush();assert.equal(ui.state.sourceStatisticsRetries['2'],3);assert.equal(timers.length,0);
})().catch(e=>{console.error(e);process.exitCode=1});
