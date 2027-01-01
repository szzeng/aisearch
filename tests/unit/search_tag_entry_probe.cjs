const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const start=src.indexOf('  function restoreOrStartSearch()'),end=src.indexOf('  function renderScopeControls()',start);assert(start>=0&&end>start);
let effects=[],enabled=true;
const location={pathname:'/search',search:'?tag_id=123&tag_library=lib&mws_generation=gen'};
const state={search:{}};
const ctx={URLSearchParams,Number,document:{getElementById:()=>enabled?{}:null},window:{location,history:{state:{existing:true},replaceState(s,_,url){effects.push(['url',url,s])}}},state,tags:null,
 els:{queryStatus:{}},setStatus(_e,msg){effects.push(['error',msg])},clearSearchSnapshot(){effects.push(['clear'])},renderTagSelection(){},renderIntentChips(){},submitSearch(){effects.push(['submit'])}};
vm.createContext(ctx);vm.runInContext(src.slice(start,end),ctx);ctx.restoreOrStartSearch();
assert.equal(ctx.tags.fixed_id,123);assert.equal(ctx.tags.library_id,'lib');assert.deepEqual(effects.map(x=>x[0]),['url','clear','submit']);assert.equal(effects[0][1],'/search?mws_generation=gen');assert.equal(effects[0][2].existing,true);
effects=[];location.search='?tag_id=123&tag_library=lib&similar_asset=4';ctx.restoreOrStartSearch();assert.equal(effects[0][0],'error');assert.equal(effects.length,1);
effects=[];enabled=false;location.search='?tag_id=123&tag_library=lib';ctx.restoreOrStartSearch();assert.equal(effects[0][0],'error');assert.equal(effects.length,1);
console.log('tag entry checks passed');
