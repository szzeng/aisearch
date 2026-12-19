const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
const source = fs.readFileSync('src/photo_search/web/search.js', 'utf8');
const fn = source.slice(source.indexOf('  function hasLegacyPlaceFilter('), source.indexOf('  function restoreValidatedSearchSnapshot('));

async function run(mode, options = {}) {
  const events = [];
  const saved = {mode, form:{}, hits:[{asset_id:9}], lastBody:{query:null},
    search_session_id:mode === 'image' ? 'frozen' : 'filter-only', lastRequestBody:{},
    timeBrowseActive:true, timeBrowseRulesVersion:1,
    timeWindowState:options.noWindow ? null : {entries:[{count:1,start:'s',end:'s',assets:[{asset_id:9}]}]},
    timeBrowsePrevious:options.noPrevious ? null : {rankWindowState:{entries:[{count:1,start:'r',end:'r',assets:[{asset_id:9}]}]}}, scrollY:1800};
  const els = new Proxy({}, {get:(obj,key) => obj[key] || (obj[key] = {})});
  const state = {search:{requestGeneration:0,timeBrowse:{}},person:{}};
  const ctx = {window:{sessionStorage:{getItem:()=>JSON.stringify(saved),removeItem(){}},history:{},
    requestAnimationFrame:fn=>fn(),scrollTo:(...args)=>events.push(['scroll',...args])},
    document:{getElementById:()=>null},els,state,SEARCH_RETURN_SOURCE_KEY:'x',DEFAULT_PAGE_SIZE:20,
    activeSearchHistoryForm:null,DEFAULT_SIMILAR_TOP_K:100,CONTRACT_VERSION:'x',snapshotStorageKey:()=>'',similarAssetFromUrl:()=>({valid:false}),
    clearSearchSnapshot:()=>events.push(['clearSnapshot']),setStatus:(_node,text)=>events.push(['status',text]),
    clear:()=>events.push(['clear']),updatePersonSelection(){},syncRetrievalButtons(){},setSimilarQueryControls(){},newRequestId:()=> 'id',
    request:url=>{events.push(['request',url]);return Promise.resolve({body:{taken_time_rules_version:options.staleRules ? 2 : 1}})},
    disposeCandidateTimeWindow:()=>events.push(['disposeTime']),disposeSearchRankWindow(){},
    renderPage:()=>events.push(['renderPage']),seedSearchHistoryEntryFromSnapshot(){},renderResultOperations(){},
    renderIntentChips(){},describe:error=>error.code,
    validateSavedRankWindow:()=>{events.push(['validate']);return options.failValidation ? Promise.reject({code:'SNAPSHOT_UNVERIFIABLE'}) : Promise.resolve()},
    restoreValidatedSearchSnapshot:value=>events.push(['restore',value.mode,value.scrollY,value.timeBrowseActive])};
  vm.createContext(ctx); vm.runInContext(fn,ctx); ctx.restoreSearchSnapshot();
  await new Promise(resolve=>setTimeout(resolve,0));
  return {events,state};
}

(async()=>{
  const filter=await run('text');
  assert(filter.events.some(event=>event[0]==='validate'));
  assert(filter.events.some(event=>event[0]==='restore' && event[2]===1800 && event[3]===true));
  assert(!filter.events.some(event=>event[0]==='request' || event[0]==='renderPage'));
  const image=await run('image');
  assert.equal(image.state.search.mode,'image');
  assert(image.events.some(event=>event[0]==='request' && event[1].includes('/search/sessions/frozen/time?limit=1')));
  assert(image.events.some(event=>event[0]==='validate'));
  assert(image.events.some(event=>event[0]==='restore' && event[2]===1800 && event[3]===true));
  for (const failed of [await run('image',{staleRules:true}), await run('image',{noWindow:true}),
                        await run('image',{noPrevious:true}), await run('text',{noPrevious:true}),
                        await run('text',{failValidation:true}), await run('text',{noWindow:true})]) {
    assert(!failed.events.some(event=>event[0]==='restore'));
    assert(failed.events.some(event=>event[0]==='status' && /未恢复旧结果/.test(event[1])));
  }
})().catch(error=>{console.error(error);process.exitCode=1});
