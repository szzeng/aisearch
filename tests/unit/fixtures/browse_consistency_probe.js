const fs=require('fs'), vm=require('vm'), assert=require('assert/strict');
class Element {
  constructor(tag) { this.tagName=tag; this.children=[]; this.dataset={}; this.attributes={}; this.events={}; this.isConnected=true; this.hidden=false; this.parentNode=null; this.classList={add(){}}; }
  set textContent(v) { this.text=String(v); } get textContent() { return this.text || ''; }
  appendChild(n) { n.parentNode=this; this.children.push(n); return n; }
  append(...nodes) { nodes.forEach(n=>this.appendChild(n)); }
  get firstChild() { return this.children[0] || null; }
  removeChild(n) { const i=this.children.indexOf(n); if(i>=0)this.children.splice(i,1); n.parentNode=null; }
  setAttribute(k,v) { this.attributes[k]=String(v); } getAttribute(k) { return this.attributes[k] ?? null; }
  hasAttribute(k) { return Object.hasOwn(this.attributes,k); } removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(k,f) { (this.events[k] ||= []).push(f); } fire(k, e={}) { (this.events[k]||[]).forEach(f=>f({target:this,...e})); }
  remove() { if(this.parentNode) { const a=this.parentNode.children; a.splice(a.indexOf(this),1); this.parentNode=null; } }
  closest() { return this; } contains(n) { return this===n || this.children.includes(n); }
}
async function main() {
  const events={}, timers=[], liveRequests=[]; let resolveLive;
  const document={cookie:'',createElement:t=>new Element(t),createElementNS:(_ns,t)=>new Element(t),addEventListener:(n,f)=>events[n]=f};
  const window={};
  const fetch=url=>{ liveRequests.push(url); return new Promise(resolve=>{resolveLive=resolve;}); };
  const ctx={window,document,fetch,Promise,Set,Map,Number,String,Object,Array,Math,Date,URL,AbortController,setTimeout:f=>timers.push(f)};
  vm.createContext(ctx); vm.runInContext(fs.readFileSync('src/photo_search/web/photo-info.js','utf8'),ctx);
  const clickable=new Element('article'), primary=new Element('button'); let opens=0;
  primary.click=()=>{opens++;}; window.AIPhotoInfo.wholeCard(clickable,primary);
  const plain={closest:()=>null}, control={closest:()=>primary};
  clickable.fire('click',{target:plain,button:0}); assert.equal(opens,1,'caption opens the media once');
  clickable.fire('click',{target:control,button:0}); assert.equal(opens,1,'independent controls do not trigger the card');
  window.getSelection=()=>({toString:()=>"selected"});
  clickable.fire('click',{target:plain,button:0}); assert.equal(opens,1,'text selection does not open the media');
  window.getSelection=()=>''; primary.disabled=true;
  clickable.fire('click',{target:plain,button:0}); assert.equal(opens,1,'disabled media is not opened');
  const text=new Element('span'); text.textContent='完整文件名称'; text.clientWidth=20; text.scrollWidth=21; text.clientHeight=text.scrollHeight=10;
  events.mouseover({target:text}); assert.equal(text.getAttribute('title'),'完整文件名称');
  events.mouseout({target:text,relatedTarget:null}); assert.equal(text.getAttribute('title'),null);
  text.scrollWidth=20; events.mouseover({target:text}); assert.equal(text.getAttribute('title'),null,'untruncated text has no title');
  text.scrollHeight=11; events.mouseover({target:text}); assert.equal(text.getAttribute('title'),'完整文件名称','height truncation is detected');
  text.textContent='复用后的文字'; events.mouseover({target:text}); assert.equal(text.getAttribute('title'),'复用后的文字','reused text replaces the previous tooltip');
  events.mouseout({target:text,relatedTarget:null}); text.textContent=''; events.mouseover({target:text}); assert.equal(text.getAttribute('title'),null);
  const img=new Element('img'); const frame=window.AIPhotoInfo.thumbnailFrame(img,{asset_id:1,media_type:'video',duration_ms:12500,current_location:{availability:'MISSING'}});
  assert.equal(frame.children[1].getAttribute('aria-label'),'视频，时长 12.5 秒'); assert.equal(frame.children[1].children[1].textContent,' 12.5 秒'); const status=frame.children[2]; assert.equal(status.hidden,true);
  img.fire('load'); assert.equal(status.hidden,false); img.fire('error'); assert.equal(status.hidden,true);
  assert.equal(frame.children.at(-1).textContent,'缩略图不可用');
  img.fire('load'); assert.equal(status.hidden,false); assert.equal(img.hidden,false); assert.equal(frame.children.length,3,'successful retry removes the failure placeholder');
  const unknown=window.AIPhotoInfo.thumbnailFrame(new Element('img'),{asset_id:3,media_type:'video',availability:'missing',location_count:0});
  assert.equal(unknown.children.some(node=>node.className==='media-original-offline'),false,'unknown source is not reported offline');
  const reused=new Element('span'); window.AIPhotoInfo.liveBadge(9,reused); timers.shift()();
  window.AIPhotoInfo.mediaBadge({asset_id:10,media_type:'video'},reused);
  resolveLive({ok:true,json:async()=>({asset_ids:[9]})}); await new Promise(resolve=>setImmediate(resolve));
  assert.equal(reused.children.length,1); assert.equal(reused.children[0].getAttribute('aria-label'),'视频','late Live response must not contaminate reused media');
  for(let id=100;id<201;id++) window.AIPhotoInfo.liveBadge(id,new Element('span'));
  timers.shift()(); assert.equal(liveRequests.length,2,'one batch begins');
  const obsolete=new Element('span'), active=new Element('span');
  window.AIPhotoInfo.liveBadge(300,obsolete); window.AIPhotoInfo.liveBadge(301,active); obsolete.isConnected=false;
  timers.shift()(); assert.equal(liveRequests.length,2,'only one state batch can be in flight');
  resolveLive({ok:true,json:async()=>({asset_ids:[]})}); await new Promise(resolve=>setImmediate(resolve));
  timers.shift()(); assert.equal(liveRequests.length,3); assert(!liveRequests[2].includes('300'));
  assert(liveRequests[2].includes('301'),'a visible pending item is retained');
  resolveLive({ok:true,json:async()=>({asset_ids:[]})}); await new Promise(resolve=>setImmediate(resolve));

  const viewerSource=fs.readFileSync('src/photo_search/web/photo-info.js','utf8');
  const stripCtx={node:(tag,text,cls)=>{const n=new Element(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;},
    svgIcon:(name)=>{const icon=new Element('svg');icon.setAttribute('data-icon',name);return icon;}, liveBadge:window.AIPhotoInfo.liveBadge, API:'/api/v1', options:{navigation:{select(){}}},currentAssetId:'400',runNavigation(){},String,encodeURIComponent};
  vm.createContext(stripCtx);vm.runInContext(viewerSource.slice(viewerSource.indexOf('    function stripThumb(item) {'),viewerSource.indexOf('    function applyStripWindow(items, center) {')),stripCtx);
  const liveThumb=stripCtx.stripThumb({asset_id:400}), ordinaryThumb=stripCtx.stripThumb({asset_id:401}), videoThumb=stripCtx.stripThumb({asset_id:402,media_type:'video'});
  timers.shift()();const stripQuery=liveRequests.at(-1);
  assert(stripQuery.includes('400') && stripQuery.includes('401') && !stripQuery.includes('402'),'viewer uses one batch for non-video thumbnails');
  resolveLive({ok:true,json:async()=>({asset_ids:[400]})});await new Promise(resolve=>setImmediate(resolve));
  assert.equal(liveThumb.children[1].textContent,'Live');assert.equal(liveThumb.children[1].className,'photo-viewer-thumb-media');
  assert.equal(ordinaryThumb.children.length,1);assert.equal(videoThumb.children[1].getAttribute('aria-label'),'视频'); assert.equal(videoThumb.children[1].children[0].getAttribute('data-icon'),'play');
  const closedThumb=stripCtx.stripThumb({asset_id:403});timers.shift()();closedThumb.isConnected=false;
  resolveLive({ok:true,json:async()=>({asset_ids:[403]})});await new Promise(resolve=>setImmediate(resolve));
  assert.equal(closedThumb.children.length,1,'a late response cannot mark a closed or recycled thumbnail');

  const appSource=fs.readFileSync('src/photo_search/web/app.js','utf8');
  const artifactFrame=new Element('button'); artifactFrame.dataset.assetId='45';
  const artifactCtx={element:(tag,cls,value)=>{const el=new Element(tag);el.className=cls;el.textContent=value;return el;},
    fetchArtifact:async()=>({ok:false,code:'SYNTHETIC_ERROR',request_id:'request-123'}),document:{createElement:t=>new Element(t)},
    objectUrlStore:()=>({release(){}}),Promise,String,Number,addBadge(){}};
  vm.createContext(artifactCtx); vm.runInContext(appSource.slice(appSource.indexOf('  function clearFrame(frame) {'),appSource.indexOf('  function addBadge(frame,')),artifactCtx);
  artifactCtx.paintThumbnail(artifactFrame);await new Promise(resolve=>setImmediate(resolve));
  assert.equal(artifactFrame.children[0].textContent,'缩略图不可用');
  assert.equal(artifactFrame.dataset.thumbnailError,'SYNTHETIC_ERROR');
  assert.equal(artifactFrame.dataset.thumbnailRequestId,'request-123','diagnostic information remains accessible without polluting the card');

  let options, valid, reloads=0, applied=0, focused=0, scrolled=0;
  const body={memory_type:'day',year:2020,assets:[{asset_id:1},{asset_id:2}]};
  const cards=[1,2].map(id=>({dataset:{assetId:String(id)},scrollIntoView(){scrolled++;},querySelector(){return {focus(){focused++;}};}}));
  const state={currentView:'memories',memories:{preview:body,previewTarget:{memory_type:'day',year:2020}}}, els={memoriesAssets:{children:cards}};
  const memoryWindow={AIPhotoInfo:{open:(_id,o)=>{options=o;},navigateToDetails(){}},PhotoFavorites:{applyChange:()=>applied++}};
  const memoryCtx={window:memoryWindow,state,els,String,Array,Number,loadedViewerNavigation:(_items,isValid)=>{valid=isValid;return {changed(){}};},
    loadMemoryPreview:async()=>{reloads++;state.memories.preview={...body};return state.memories.preview;}};
  vm.createContext(memoryCtx); let app=fs.readFileSync('src/photo_search/web/app.js','utf8');
  vm.runInContext(app.slice(app.indexOf('  function openMemoryAsset(asset) {'),app.indexOf('  function loadPhotoCollections(append)')),memoryCtx);
  memoryCtx.openMemoryAsset(body.assets[0]); options.onFavoriteChanged('1',{asset_id:1,is_favorite:true,favorites_revision:1});
  assert.equal(reloads,0); assert.equal(applied,1); assert.equal(valid(),true,'favorite write preserves active navigation scope');
  options.onClose('2'); await new Promise(resolve=>setImmediate(resolve));
  assert.equal(reloads,1); assert.equal(scrolled,1); assert.equal(focused,1,'restores last viewed item after membership refresh');
  let releaseViewerRefresh;
  state.memories.preview=body; state.memories.previewRequestVersion=0;
  memoryCtx.loadMemoryPreview=()=>{state.memories.previewRequestVersion++; return new Promise(resolve=>{releaseViewerRefresh=resolve;});};
  memoryCtx.openMemoryAsset(body.assets[0]); options.onFavoriteChanged('1',{asset_id:1,is_favorite:true,favorites_revision:1}); options.onClose('2');
  state.memories.previewRequestVersion++; state.memories.preview={...body}; releaseViewerRefresh(undefined);
  await new Promise(resolve=>setImmediate(resolve)); assert.equal(scrolled,1,'stale same-scope viewer refresh cannot steal position');
  state.memories.preview=body; memoryCtx.openMemoryAsset(body.assets[0]); options.onFavoriteChanged('1',{asset_id:1,is_favorite:true,favorites_revision:1}); options.onClose('2');
  releaseViewerRefresh(undefined); await new Promise(resolve=>setImmediate(resolve)); assert.equal(focused,1,'failed viewer refresh cannot steal focus');
  const empty=()=>({hidden:false,textContent:''}), memoryEls={memoriesCards:empty(),memoriesSwitcher:empty(),memoriesSectionDescription:empty(),
    memoriesPreview:empty(),memoriesBack:empty(),memoriesPreviewTitle:empty(),memoriesStatus:empty(),memoriesViewAll:empty(),memoriesSave:empty(),
    memoriesAssets:{children:[],replaceChildren(){this.children=[];},appendChild(card){this.children.push(card);}}};
  let restored=0; const renderState={currentView:'memories',memories:{returnAnchor:{assetId:'2',memoryType:'month',year:2020}}};
  const renderWindow={requestAnimationFrame:f=>f(),PhotoMemoriesUI:{tile:item=>({dataset:{assetId:String(item.asset_id)},scrollIntoView(){restored++;}})}};
  const renderCtx={state:renderState,els:memoryEls,window:renderWindow,document:{getElementById:()=>empty()},Array,String,Number,openMemoryAsset(){}};vm.createContext(renderCtx);
  vm.runInContext(app.slice(app.indexOf('  function renderMemoryPreview(body) {'),app.indexOf('  function openMemoryPreview(card)')),renderCtx);
  renderCtx.renderMemoryPreview({...body,status:'READY',title:'回忆',selected_count:2});
  assert.equal(restored,0,'a detail return anchor cannot cross into another memory scope');
  renderState.memories.returnAnchor={assetId:'2',memoryType:'day',year:2020};
  renderCtx.renderMemoryPreview({...body,status:'READY',title:'回忆',selected_count:2});
  assert.equal(restored,1,'the matching memory returns near the last viewed photo');

  let mountCallback, resolveRefresh, restoredScroll=0;
  const savedRenderWindow=renderWindow;
  savedRenderWindow.PhotoFavorites={mount:(_root,callback)=>{mountCallback=callback;}};
  renderState.memories.previewRequestVersion=0;
  renderCtx.loadMemoryPreview=()=>{renderState.memories.previewRequestVersion++; return new Promise(resolve=>{resolveRefresh=resolve;});};
  savedRenderWindow.scrollTo=()=>restoredScroll++;
  renderCtx.renderMemoryPreview({...body,status:'READY',title:'回忆',selected_count:2});
  mountCallback(); renderState.currentView='browse'; resolveRefresh({...body}); await new Promise(resolve=>setImmediate(resolve));
  assert.equal(restoredScroll,0,'a late refresh never scrolls another page');
  renderState.currentView='memories'; renderCtx.renderMemoryPreview({...body,status:'READY',title:'回忆',selected_count:2});
  mountCallback(); renderState.memories.previewRequestVersion++; resolveRefresh({...body,year:2019}); await new Promise(resolve=>setImmediate(resolve));
  assert.equal(restoredScroll,0,'a superseded memory request cannot scroll a new memory');
  renderCtx.renderMemoryPreview({...body,status:'READY',title:'回忆',selected_count:2});
  mountCallback(); resolveRefresh(undefined); await new Promise(resolve=>setImmediate(resolve));
  assert.equal(restoredScroll,0,'a failed or pending request does not restore position');
  renderCtx.renderMemoryPreview({...body,status:'READY',title:'回忆',selected_count:2});
  mountCallback(); const ready={...body}; renderState.memories.preview=ready; resolveRefresh(ready); await new Promise(resolve=>setImmediate(resolve));
  assert.equal(restoredScroll,1,'successful current refresh restores its scroll position');

  const searchSource=fs.readFileSync('src/photo_search/web/search.js','utf8');
  const searchState={search:{favoritesOnly:true,loading:false,lastBody:{favorites_revision:10}}};
  const searchCtx={state:searchState,Number};vm.createContext(searchCtx);
  vm.runInContext(searchSource.slice(searchSource.indexOf('  function favoriteChangeInvalidatesSearch(result) {'),searchSource.indexOf('  function invalidateSearchForScopeChange(message) {')),searchCtx);
  assert.equal(searchCtx.favoriteChangeInvalidatesSearch({changed:1,favorites_revision:9}),false,'newer search snapshot survives old write response');
  assert.equal(searchCtx.favoriteChangeInvalidatesSearch({changed:1,favorites_revision:10}),false);
  assert.equal(searchCtx.favoriteChangeInvalidatesSearch({changed:1,favorites_revision:11}),true,'older snapshot must be invalidated');
  searchState.search.lastBody={};assert.equal(searchCtx.favoriteChangeInvalidatesSearch({changed:1,favorites_revision:10}),true);
  searchState.search.lastBody={favorites_revision:10};searchState.search.loading=true;
  assert.equal(searchCtx.favoriteChangeInvalidatesSearch({changed:1,favorites_revision:9}),true,'in-flight search is treated conservatively');
  searchState.search.loading=false;assert.equal(searchCtx.favoriteChangeInvalidatesSearch({changed:0,favorites_revision:11}),false);

  let viewerOpen=true, smartReloads=0, resets=0;
  const smartState={currentView:'photoSmartCollection',photoSmart:{rule:{request:{favorites_only:true}},view:'assets',order:'rank'}};
  const smartCtx={state:smartState,window:{PhotoFavorites:{applyChange(){}}},els:{photoSmartAssets:{},photoSmartDetailStatus:{}},
    document:{querySelector:()=>viewerOpen ? {} : null},resetPhotoSmartView(){resets++;},loadPhotoSmartAssets(){smartReloads++;}};
  vm.createContext(smartCtx);
  vm.runInContext(app.slice(app.indexOf('  function photoSmartFavoriteChanged(result) {'),app.indexOf('  function renderPhotoSmartTile(')),smartCtx);
  smartCtx.photoSmartFavoriteChanged({changed:1,is_favorite:false});
  assert.equal(smartState.photoSmart.pageNeedsReload,true); assert.equal(smartState.photoSmart.pendingReload,true); assert.equal(smartReloads,0);
  viewerOpen=false; smartCtx.photoSmartFavoriteChanged({changed:1,is_favorite:false});
  assert.equal(resets,1); assert.equal(smartReloads,1,'membership changes refresh the affected smart collection');
  smartState.photoSmart.rule.request.favorites_only=false;
  smartCtx.photoSmartFavoriteChanged({changed:1,is_favorite:false}); assert.equal(smartReloads,1,'unrelated rules do not reload the list');
}
main().catch(e=>{console.error(e);process.exitCode=1;});
