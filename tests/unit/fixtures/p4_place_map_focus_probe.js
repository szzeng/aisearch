// Selected-asset focus survives either ordering of the snapshot and detail response.
const fs=require('fs');
const harness=fs.readFileSync('tests/unit/fixtures/p4_place_map_review_probe.js','utf8').split('(async()=>{')[0];
eval(harness+`
async function scenario(late) {
 let release;
 const f=setup(url=>{
   if(url.includes('asset_id=17')) {
     const value=response({member_version:7,total:1,assets:[{asset_id:17,longitude:120,latitude:30}],next_cursor:null});
     return late ? new Promise(resolve=>{release=()=>resolve(value)}) : Promise.resolve(value);
   }
   return Promise.resolve(response(url.includes('/points')?points(7):assets(7)));
 });
 f.context.review.initFocus();
 if(!late) await flush();
 f.context.review.refresh();await flush();
 if(late) { release();await flush(); }
 return {jump_count:f.calls.filter(x=>x==='jump').length};
}
(async()=>{process.stdout.write(JSON.stringify({early:await scenario(false),late:await scenario(true)}));})().catch(e=>{console.error(e);process.exitCode=1});
`);
