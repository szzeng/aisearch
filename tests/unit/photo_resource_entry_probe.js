const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
class Node {
 constructor(){this.children=[];this.dataset={};this.style={};this.parentNode=null;this.className='';this.classList={add(){},remove(){}};}
 appendChild(n){this.children.push(n);n.parentNode=this;return n} remove(){if(this.parentNode){this.parentNode.children=this.parentNode.children.filter(x=>x!==this);this.parentNode=null}}
 get firstChild(){return this.children[0]||null} removeChild(n){n.remove()}
 contains(n){return this===n||this.children.some(c=>c.contains(n))} setAttribute(){} removeAttribute(n){if(n==='src')this.src=null}
 getBoundingClientRect(){return {top:0,bottom:100,height:100}} get nextSibling(){return null}
 replaceChild(n,o){let i=this.children.indexOf(o);assert(i>=0);this.children[i]=n;n.parentNode=this;o.parentNode=null}
 querySelectorAll(q){return this.children.flatMap(c=>[(q==='img'&&c.image)||(q==='.thumb-frame'&&c.frame)?c:null,...c.querySelectorAll(q)].filter(Boolean))}
}
const released=[],unobserved=[],created=[],window={innerHeight:500,scrollY:0,addEventListener(){},removeEventListener(){},requestAnimationFrame(){return 1},cancelAnimationFrame(){},setTimeout,clearTimeout,scrollBy(){}};
const document={activeElement:null,createElement:()=>new Node()}, state={observer:{unobserve:f=>unobserved.push(f)},thumbnailUrls:{release:f=>released.push(f)},search:{timeBrowse:{active:false},preview:{},requestGeneration:1,sessionId:'s',lastBody:{catalog_filter_revision:1},statusFilterOnly:false,count:0},browse:{requestVersion:1,scope:'favorites',favoritesOrder:'recent'}};
const grid=new Node(),els={resultGrid:grid,assetGrid:grid,loadMore:{},gridSentinel:{},favoritesReload:{},browseStatus:{}};
const context={window,document,state,els,AbortController,Promise,Array,Number,String,Math,Error,URLSearchParams,Set,
 applyAlbumPerson:()=>{}, clear:n=>{while(n.firstChild)n.removeChild(n.firstChild)},buildHit:x=>makeTile(x),buildTile:x=>makeTile(x),
 renderSearchStatus(){},updateSearchPreviewNavigation(){},saveSearchSnapshot(){},setStatus(){},restoreBrowsePosition(){},browseFingerprint:()=>'',describe:()=>'',
 request:async path=>{let q=new URL('http://example'+path).searchParams,id=Number(q.get('cursor')||0)+1;return {body:{assets:[{asset_id:id,rank:id}],start_cursor:String(id),end_cursor:String(id),next_cursor:String(id),has_more:true,search_session_id:'s',catalog_filter_revision:1,taken_time_rules_version:1,order:'recent',favorites_revision:1}}},URL};
function makeTile(x){let n=new Node(),f=new Node(),img=new Node();n.dataset.assetId=String(x.asset_id);f.frame=true;img.image=true;img.src='blob:x';f.appendChild(img);n.appendChild(f);created.push(f);return n}
vm.createContext(context);vm.runInContext(fs.readFileSync('src/photo_search/web/photo-window.js','utf8'),context);
const search=fs.readFileSync('src/photo_search/web/search.js','utf8');vm.runInContext(search.slice(search.indexOf('  function releaseWindowThumbnails('),search.indexOf('  function loadCandidateTimeBrowse(')),context);
const app=fs.readFileSync('src/photo_search/web/app.js','utf8');vm.runInContext(app.slice(app.indexOf('  function loadFavorites('),app.indexOf('  function browseSummary(')),context);
(async()=>{
 await context.mountRankWindow(false);let rank=state.search.rankWindow;for(let i=0;i<8;i++)await rank.loadMore();assert.equal(released.length,1,'rank eviction releases frame');
 await rank.reset();assert.equal(released.length,9,'rank reset releases remaining pages');rank.dispose();assert.equal(released.length,10);
 state.search.timeBrowse.active=true;await context.mountCandidateTimeWindow();let time=state.search.timeBrowse.window;await time.loadMore();time.dispose();assert.equal(released.length,12,'time disposal releases pages');
 await context.loadFavorites(true);let favorite=state.browse.favoritesWindow;await favorite.loadMore();favorite.dispose();assert.equal(released.length,14,'favorites disposal releases pages');
 assert.deepEqual(released,unobserved);assert(created.every(f=>f.children[0].src===null),'all page images released');
 let hover=null,cleared=0;Object.assign(context,{PAGE:50,mapWindow:null,mapPreviewId:null,mouseHoverOwner:null,focusHoverOwner:null,highlightedOwner:null,
  validGridScope:()=>true,isTimeOrder:()=>false,updateSelectedTile:()=>{},clearPhotoHover:()=>{cleared++},$:id=>id==='grid'?grid:els.loadMore,
  makeGridTile:asset=>{const tile=makeTile(asset);tile.mapAsset=asset;hover=tile;return tile},
  fetchCellMembers:async()=>({assets:[{asset_id:1}],start_cursor:'1',end_cursor:'1',next_cursor:null,has_more:false,member_version:1,total:1})});
 const map=fs.readFileSync('src/photo_search/web/map.js','utf8');vm.runInContext(map.slice(map.indexOf('  function mountMapWindow('),map.indexOf('  function requestCellPage(')),context);
 context.mountMapWindow({bbox:{},selection:null,version:1,baiduRevision:null,total:1},{start_cursor:'1'});
 for(let i=0;i<12;i++)await Promise.resolve();assert(hover);context.mouseHoverOwner=hover;context.mapWindow.dispose();assert.equal(cleared,1,'map page release clears hover');assert.equal(hover.children[0].children[0].src,null);
 const personElements={photos:grid};const person=fs.readFileSync('src/photo_search/web/persons-albums.js','utf8');
 Object.assign(state,{person:{person_id:7},albumViewSeq:1,photoSeq:0,photoListSeq:0,coverMode:true,searching:false});
 Object.assign(context,{$:id=>personElements[id]||(personElements[id]=new Node()),params:values=>'?' + new URLSearchParams(values),
  api:async path=>{let id=Number(new URL('http://x'+path).searchParams.get('cursor')||0)+1;return {person:{person_id:7},assets:[{asset_id:id}],start_cursor:String(id),end_cursor:String(id),next_cursor:String(id),has_more:true,catalog_filter_revision:1,search_session_id:'ps',taken_time_rules_version:1}},
  buildPersonPhotoCard:item=>makeTile(item),personPhotoWithFavorite:item=>makeTile(item),syncDirectoryPagers(){},albumHeading(){},updatePreviewNavigation(){},errorText:e=>e.message,emptySearchNote:()=>''});
 vm.runInContext(person.slice(person.indexOf('  function loadCoverWindow('),person.indexOf('  async function loadPhotos(')),context);
 let before=created.length;assert(await context.loadCoverWindow(false));let cover=state.photoWindow;for(let i=0;i<8;i++)await cover.loadMore();
 let coverFrames=created.slice(before);assert.equal(coverFrames[0].children[0].src,null,'person cover recycling clears image');cover.dispose();assert(coverFrames.every(f=>f.children[0].src===null));
 state.searching=true;state.coverMode=false;before=created.length;assert(await context.loadPersonSearchWindow({search_session_id:'ps',catalog_filter_revision:1},state.photoSeq,7,'time',null));
 let personSearch=state.photoWindow;await personSearch.loadMore();let searchFrames=created.slice(before);await personSearch.reset();personSearch.dispose();assert(searchFrames.every(f=>f.children[0].src===null),'person search reset clears images');
 state.currentView='photoCollection';state.photoCollections={collectionId:3,requestVersion:0,detailMode:'list',collection:{collection_id:3,instance_token:'token',revision:2,name:'album',member_count:1}};
 Object.assign(els,{photoCollectionAssets:grid,photoCollectionTitle:{},photoCollectionMore:{},photoCollectionDetailStatus:{}});
 Object.assign(context,{updateSearchScopeAction(){},renderPhotoCollectionTile:item=>makeTile(item),showCollectionFailure:e=>{throw e},showPhotoCollectionMode(){},
  request:async path=>{let id=Number(new URL('http://x'+path).searchParams.get('cursor')||0)+1;return {body:{collection:{instance_token:'token',revision:2},assets:[{asset_id:id}],start_cursor:String(id),end_cursor:String(id),next_cursor:String(id),has_more:true}}}});
 vm.runInContext(app.slice(app.indexOf('  function loadPhotoCollectionAssets('),app.indexOf('  function showPhotoCollectionMode(')),context);
 before=created.length;assert(await context.loadPhotoCollectionAssets(false));let collection=state.photoCollections.windowMount;for(let i=0;i<8;i++)await collection.loadMore();let collectionFrames=created.slice(before);
 assert.equal(collectionFrames[0].children[0].src,null,'collection recycling clears image');collection.dispose();assert(collectionFrames.every(f=>f.children[0].src===null),'collection disposal clears remaining images');


})().catch(e=>{console.error(e);process.exitCode=1});
