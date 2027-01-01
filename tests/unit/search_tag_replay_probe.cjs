const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
function cut(a,b){let i=src.indexOf('  function '+a),j=src.indexOf('  function '+b,i);assert(i>=0&&j>i);return src.slice(i,j)}
let requests=[],failed=[],outcome='ok';
const state={search:{requestGeneration:5}};
const c={state,URLSearchParams,Promise,Array,String,encodeURIComponent,
 request:(path,options)=>{requests.push({path,options});if(outcome==='stale')return Promise.reject({code:'TAG_FILTER_STALE',message:'changed'});return Promise.resolve({body:{search_session_id:'filter-only',start_cursor:'a',end_cursor:'b',assets:[{asset_id:9}]}})},
 onSearchFailure:e=>{failed.push(e.code);state.search.requestGeneration++}};
vm.createContext(c);vm.runInContext(cut('validateSavedRankWindow(', 'hasLegacyPlaceFilter('),c);vm.runInContext(cut('windowTagRequest(', 'mountRankWindow('),c);
const saved={search_session_id:'filter-only',lastRequestBody:{tag_filter:{library_id:'lib',fixed_id:4,include_ids:[],exclude_ids:[],match:'any',fingerprint:'abc'}},lastBody:{},rankWindowState:{entries:[{start:'a',end:'b',count:1,assets:[{asset_id:9}]}]}};
(async()=>{await c.validateSavedRankWindow(saved,()=>true);assert.match(requests[0].path,/filter-window/);assert.equal(requests[0].options.body.tag_filter.fingerprint,'abc');
 outcome='stale';await assert.rejects(c.windowTagRequest('/search/filter-window',{},5));assert.deepEqual(failed,['TAG_FILTER_STALE']);
 await assert.rejects(c.windowTagRequest('/search/filter-window',{},5));assert.deepEqual(failed,['TAG_FILTER_STALE'],'an obsolete request must not clear the new search');
 console.log('tag replay and stale-window checks passed');
})().catch(e=>{console.error(e);process.exitCode=1});
