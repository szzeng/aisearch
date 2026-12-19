const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const src = fs.readFileSync('src/photo_search/web/search.js', 'utf8');
const cut = (a,b) => src.slice(src.indexOf('  function '+a), src.indexOf('  function '+b));
const data = new Map();
const storage = {get length(){return data.size}, key(i){return [...data.keys()][i]},
  getItem(k){return data.get(k) || null}, setItem(k,v){data.set(k,String(v))}, removeItem(k){data.delete(k)}};
const location = {href:'/search', pathname:'/search', search:'', hash:''};
const history = {state:{searchHistoryEntryId:'entry', searchSnapshotToken:'old',searchForm:{queryText:'old'}},
  replaceState(value,_title,url){this.state=value; if (url) {const u=new URL(url,'http://local'); location.href=u.href;location.pathname=u.pathname;location.search=u.search;}}};
const state = {search:{selectedScope:null,mode:'text',assetQueryId:null,lastBody:{}}};
const calls=[];
const ctx={window:{sessionStorage:storage,history,location,scrollY:123},URLSearchParams,Number,JSON,isFinite,
  SEARCH_SNAPSHOT_KEY:'snap',SEARCH_LATEST_KEY:'snap.latest',SEARCH_RETURN_SOURCE_KEY:'return',
  activeSearchHistoryEntryId:'entry',activeSearchHistoryForm:{queryText:'old'},freshSearchHistoryEntry:true,
  state,els:{queryText:{value:'',focus(){}},querySource:{},queryStatus:{}},
  searchFormSnapshot:()=>({queryText:'new'}),newRequestId:()=> 'new',
  saveSearchSnapshot:(key,form)=>{storage.setItem(key,JSON.stringify({form,hits:[],lastBody:{}}));return true},
  setSearchHistoryEntryId(){},similarAssetFromUrl:()=>({present:false}),
  restoreSearchSnapshot:(...args)=>calls.push(['restore',...args]),renderIntentChips(){},renderScopeControls(){},
  setStatus(){},submitSearch:()=>calls.push(['submit']),startSimilarAssetSearch(){}};
vm.createContext(ctx);
vm.runInContext(cut('saveSearchHistoryScrollPosition()', 'applySearchHistoryForm('),ctx);
vm.runInContext(cut('clearSearchSnapshot(', 'consumeEntryQuery()'),ctx);
vm.runInContext(cut('consumeEntryQuery()', 'keywordHistoryCategory()'),ctx);
vm.runInContext(cut('snapshotStorageKey(', 'saveSearchSnapshot('),ctx);
data.set('snap:old',JSON.stringify({form:{queryText:'old'},hits:[],lastBody:{}}));
data.set('snap.latest',JSON.stringify({token:'old',scrollY:9}));
ctx.clearSearchSnapshot();ctx.beginSearchHistoryEntry();
assert(data.has('snap:old'),'starting a search preserves the last successful snapshot');
assert.equal(JSON.parse(data.get('snap.latest')).token,'old');
assert.equal(ctx.saveCurrentSearchHistoryEntry({queryText:'new'},null),true);
assert.equal(JSON.parse(data.get('snap.latest')).token,'new','only a successful save promotes the target');
ctx.saveSearchHistoryScrollPosition();assert.equal(JSON.parse(data.get('snap.latest')).scrollY,123);
ctx.beginSearchHistoryEntry();ctx.saveSearchSnapshot=()=>false;
assert.equal(ctx.saveCurrentSearchHistoryEntry({queryText:'failed'},null),false);
assert.equal(JSON.parse(data.get('snap.latest')).token,'new','storage failure preserves the prior target');
for(let i=0;i<8;i++)data.set('snap:extra'+i,JSON.stringify({saved_at:i}));
ctx.pruneSearchSnapshots('snap:replacement',2);
assert(data.has('snap:new'),'pruning preserves the current recovery target');
assert([...data.keys()].filter(k=>k.startsWith('snap:')).length<=3);
history.state={searchHistoryEntryId:'fresh'};ctx.freshSearchHistoryEntry=true;
ctx.restoreOrStartSearch();assert.equal(history.state.searchSnapshotToken,'new');
assert.equal(history.state.searchScrollY,123);assert.deepEqual(calls.pop(),['restore',undefined,true]);
// An existing historical entry with no token never falls through to the unrelated latest target.
history.state={searchHistoryEntryId:'historical'};ctx.freshSearchHistoryEntry=false;
ctx.restoreOrStartSearch();assert.equal(history.state.searchSnapshotToken,undefined);
assert.equal(calls.pop(),undefined,'historical entry must not restore an unrelated default');
// An explicit keyword always starts a new search, without deleting the prior successful snapshot.
location.search='?q=cat';ctx.freshSearchHistoryEntry=true;ctx.restoreOrStartSearch();
assert.deepEqual(calls.pop(),['submit']);assert(data.has('snap:new'));
// An invalid associated snapshot is removed together with its pointer.
history.state={searchHistoryEntryId:'entry',searchSnapshotToken:'new'};
ctx.clearSearchSnapshot(false,true);assert.equal(data.has('snap.latest'),false);assert.equal(data.has('snap:new'),false);

// Similar-search route is reconstructed before the existing identity validator runs.
data.set('snap:similar',JSON.stringify({form:{queryText:''},hits:[],lastBody:{},mode:'asset_image'}));
data.set('snap.latest',JSON.stringify({token:'similar',similarAssetId:42,scrollY:8}));
history.state={searchHistoryEntryId:'fresh2'};location.search='';ctx.freshSearchHistoryEntry=true;
ctx.restoreOrStartSearch();assert.equal(location.search,'?similar_asset=42');
assert.deepEqual(calls.pop(),['restore',undefined,true]);
// Missing snapshots cannot leave a dangling association or select an unrelated token.
data.delete('snap:similar');data.set('snap','unrelated');data.set('return','search');history.state={searchHistoryEntryId:'fresh3'};location.search='';
ctx.restoreOrStartSearch();assert.equal(data.has('snap.latest'),false);assert.equal(history.state.searchSnapshotToken,undefined);
assert.equal(calls.pop(),undefined,'evicted target must not fall back to an unrelated default');
assert.equal(data.has('return'),false,'stale legacy return marker is removed');
data.set('snap.latest','{');data.set('return','search');ctx.restoreOrStartSearch();
assert.equal(calls.pop(),undefined,'corrupt pointer cannot restore an unrelated legacy snapshot');
assert.equal(data.has('return'),false);
data.set('snap.latest','null');data.set('return','search');ctx.restoreOrStartSearch();
assert.equal(calls.pop(),undefined,'null pointer cannot restore an unrelated legacy snapshot');
// Shared global entry: blank opens the resume route, typed input remains an explicit query.
let assigned=null, submit, remembered=[];
const input={value:'',addEventListener(){}};
const form={addEventListener(name,fn){if(name==='submit')submit=fn}};
const doc={readyState:'complete',getElementById(id){return id==='global-search-query'?input:id==='global-search-form'?form:null}};
const env={document:doc,window:{location:{assign(url){assigned=url}},SearchHistory:{mount(){},remember(_c,value){remembered.push(value)}}}};
vm.createContext(env);vm.runInContext(fs.readFileSync('src/photo_search/web/search-history-entries.js','utf8'),env);
let prevented=false;submit({preventDefault(){prevented=true},stopImmediatePropagation(){}});
assert(prevented);assert.equal(assigned,'/search');assert.equal(remembered.length,0);
input.value='cats';prevented=false;assigned=null;submit({preventDefault(){prevented=true},stopImmediatePropagation(){}});
assert.equal(prevented,false);assert.equal(assigned,null);assert.deepEqual(remembered,['cats']);

// A queued restore frame cannot operate after a new request.
let frame;const effects=[];
const frameCtx={window:{history:{state:null},requestAnimationFrame:fn=>frame=fn,scrollTo:()=>effects.push('scroll')},activeSearchHistoryEntryId:'x',state:{search:{requestGeneration:1,timeBrowse:{},preview:{}}},renderPage(){},browseWindow:()=>null,openSearchPreview:()=>effects.push('preview'),findSearchPreviewTrigger:()=>null};
vm.createContext(frameCtx);vm.runInContext(cut('restoreValidatedSearchSnapshot(', 'prepareSearchSimilarReturn()'),frameCtx);
frameCtx.restoreValidatedSearchSnapshot({lastBody:{},hits:[],scrollY:777,previewAssetId:42});
frameCtx.state.search.requestGeneration++;frame();assert.deepEqual(effects,[]);
