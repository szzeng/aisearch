const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
const source = fs.readFileSync('src/photo_search/web/search.js', 'utf8');
function cut(a,b) { const i=source.indexOf('  function '+a), j=source.indexOf('  function '+b,i); assert(i>=0 && j>i); return source.slice(i,j); }
let calls=[];
const c={tags:{library_id:'lib',include_ids:[1,2],exclude_ids:[3],match:'all',fixed_id:4,names:{1:'name'},fingerprint:'fp'},
 state:{search:{placeAware:null,intentPlan:null,selectedScope:null,favoritesOnly:false,sessionId:'s',cursor:'c'}},
 committedQuery:'',els:{queryPageSize:{value:'50'}}, DEFAULT_PAGE_SIZE:50, CONTRACT_VERSION:'v1',
 newRequestId:()=> 'r', perfBegin:()=>null, textRetrievalMode:()=> 'combined', searchAbortController:null,
 request:(path,init)=>{calls.push({path,body:JSON.parse(JSON.stringify(init.body))});return Promise.resolve({body:{}})},
 Number,Math,JSON,Boolean,encodeURIComponent};
vm.createContext(c);vm.runInContext(cut('tagFilter()', 'tagChanged()'),c);vm.runInContext(cut('sendTextSearch(', 'showPlaceChoices('),c);
const f={availability:'present',placeState:'any',includeDescendants:true,pageSize:50,mediaType:'all',videoCodec:'all',resolution:'all',durationMin:'',durationMax:'',sourceId:null,placeIds:[],personIds:[],captureFrom:'',captureTo:'',manualTimeTouched:false};
(async()=>{
 await c.sendTextSearch(false,f); let b=calls.pop().body;
 assert.deepEqual(b.tag_filter,{library_id:'lib',include_ids:[1,2],exclude_ids:[3],match:'all',fixed_id:4});
 assert.equal(b.text,undefined);assert.deepEqual(c.state.search.lastRequestBody.tag_filter,b.tag_filter);
 c.committedQuery='猫';c.textRetrievalMode=()=> 'text';await c.sendTextSearch(true,f);b=calls.pop().body;
 assert.equal(b.text,'猫');assert.equal(b.retrieval_mode,'text');assert.equal(b.tag_filter.fingerprint,'fp');assert.equal(b.tag_filter.items,undefined);assert.equal(b.cursor,'c');
 c.tags={library_id:null,include_ids:[],exclude_ids:[],match:'any',fixed_id:null,names:{},fingerprint:null};await c.sendTextSearch(false,f);assert.equal(calls.pop().body.tag_filter,undefined);
 console.log('tag search request checks passed');
})().catch(e=>{console.error(e);process.exitCode=1});
