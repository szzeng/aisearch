const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const app=fs.readFileSync('src/photo_search/web/app.js','utf8');let queued,scrolls=0,generation=1,suspended=false;
const owner={snapshot:()=>({generation,suspended})};const state={currentView:'browse',browse:{timelineMount:owner,mode:'timeline',returnScrollY:50,returnAssetTop:null}};
const ctx={state,window:{requestAnimationFrame:f=>queued=f,scrollTo(){scrolls++}} ,Math};vm.createContext(ctx);
vm.runInContext(app.slice(app.indexOf('  function restoreBrowseTimelinePosition('),app.indexOf('  function showBrowseMode(')),ctx);
ctx.restoreBrowseTimelinePosition(null);suspended=true;generation++;queued();assert.equal(scrolls,0,'old restore cannot scroll hidden view');
suspended=false;ctx.restoreBrowseTimelinePosition(null);queued();assert.equal(scrolls,1,'active restore still scrolls');
for(const change of [()=>state.currentView='sources',()=>state.browse.mode='list',()=>state.browse.timelineMount={snapshot:()=>({generation,suspended:false})}]){
 state.currentView='browse';state.browse.mode='timeline';state.browse.timelineMount=owner;ctx.restoreBrowseTimelinePosition(null);change();queued();assert.equal(scrolls,1,'changed view, mode or owner cannot scroll');
}
const source=fs.readFileSync('src/photo_search/web/persons-albums.js','utf8');let adapter,resolveBody;
const elements={},personState={timeline:null,timelineScopeKey:'',albumViewSeq:1,collection:{collection_id:7,instance_token:'old',revision:2},collectionMode:'photos',person:null};
const pc={state:personState,window:{PhotoTimeline:{mount(o){adapter=o.adapter;return {}}}},URLSearchParams,Number,Boolean,Promise,Error,
 timelineScope:()=>({kind:'collection',collection_id:7}),timelineKey:()=> 'collection:7:old:2',syncDirectoryPagers(){},
 $:id=>elements[id]||(elements[id]={hidden:false,dataset:{},textContent:''}),
 fetch:async()=>({ok:false,status:409,json:()=>new Promise(resolve=>resolveBody=resolve)})};
vm.createContext(pc);vm.runInContext(source.slice(source.indexOf('  function showTimeline('),source.indexOf('  function personWindowNavigation(')),pc);
(async()=>{await pc.showTimeline(false);
 for(const variant of ['abort','scope']){
  personState.collection={collection_id:7,instance_token:'old',revision:2};
  const controller=new AbortController(),pending=adapter.fetchPage({kind:'collection',collection_id:7},controller.signal);
  await Promise.resolve();if(variant==='abort')controller.abort();else personState.collection={collection_id:8,instance_token:'new',revision:1};
  resolveBody({code:'INVALID_CURSOR'});await assert.rejects(pending,e=>e.name==='AbortError');
  assert.equal(elements['timeline'].dataset.collectionExpired,undefined);assert.equal(elements['timeline-refresh'],undefined);assert.equal(elements['photo-note'],undefined);
 }
})().catch(e=>{console.error(e);process.exitCode=1});
