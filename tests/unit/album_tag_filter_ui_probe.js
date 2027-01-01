const fs=require('fs'),vm=require('vm');
let source=fs.readFileSync('tests/unit/photo_timeline_context_probe.js','utf8').split('const host=new Element("div"),mount=')[0];
source=source.replace('const document={cookie:"",activeElement:null,','const document={documentElement:{dataset:{tagsPreview:"1"}},cookie:"",activeElement:null,');
source=source.replace('const fetch=async path=>', 'const originalFetch=async path=>');
source=source.replace('const context={window,document,fetch,', `let tagRequests=[], periodUrls=[], pendingTags=[];
const fetch=async path=>{ if(String(path).includes('/album-tags?')) {tagRequests.push(String(path)); return await new Promise(resolve=>pendingTags.push(resolve));} if(String(path).includes('/periods?'))periodUrls.push(String(path)); return originalFetch(path);};
const context={window,document,fetch,`);
source+=`
const host=new Element('div'), pageCalls=[]; let failStale=false;
const mount=context.window.PhotoTimeline.mount({host,deferInitialLoad:true,albumTags:true,scope:{kind:'person',person_id:1},adapter:{fetchPage:async p=>{pageCalls.push(p);if(failStale){failStale=false;const e=new Error('过期');e.code='TAG_SCOPE_STALE';e.status=409;throw e;}return {assets:[],previous_cursor:'prior',catalog_filter_revision:1};}}});
const flush=async()=>{for(let i=0;i<20;i++)await Promise.resolve()};
const response=items=>({ok:true,json:async()=>({library_id:'L',items})});
(async()=>{
 await mount.reset(); assert.equal(tagRequests.length,0,'initial load does not aggregate');
 const details=host.querySelector('.photo-timeline__album-tags'); assert.equal(details.hidden,false);
 details.open=true;details.events.toggle(); assert.equal(tagRequests.length,1); assert.match(tagRequests[0],/person_id=1/);
 pendingTags.shift()(response([{name:'海边',tag_id:11,count:4,album_tag_key:'key1'}]));await flush();
 let list=host.querySelector('.photo-timeline__album-tags-list');list.children[0].events.click();await flush();
 assert.equal(pageCalls.at(-1).album_tag_key,'key1'); assert.match(periodUrls.at(-1),/album_tag_key=key1/);
 const saved=mount.snapshot(); assert.equal(saved.albumTag.key,'key1');
 await mount.locateScope({kind:'person',person_id:1},1,saved); assert.equal(host.querySelector('.photo-timeline__previous').hidden,false,'fixture has a previous cursor');
 events['photo-tags-changed']({detail:{libraryId:'L',tagId:12}});assert.equal(mount.snapshot().scope.album_tag_key,'key1');assert.doesNotMatch(host.querySelector('.photo-timeline__status').textContent,/重新选择/);
 events['photo-tags-changed']({detail:{libraryId:'L',tagId:11}}); assert.match(host.querySelector('.photo-timeline__status').textContent,/重新选择/);
 const count=pageCalls.length; await mount.reset();host.querySelector('.photo-timeline__previous').events.click();window.scrollY=0;events.scroll();await mount.restoreViewerAsset('1','anchor');mount.suspend();mount.resume();await flush();assert.equal(pageCalls.length,count,'stale filter blocks previous, scroll, recovery and resume');
 const staleView=mount.snapshot(); await mount.locateScope({kind:'person',person_id:1},1,staleView);host.querySelector('.photo-timeline__previous').events.click();assert.equal(pageCalls.length,count,'restored stale view blocks previous and target request');
 details.open=true;details.events.toggle();pendingTags.shift()(response([{name:'海边',count:3,album_tag_key:'key2'}]));await flush();
 list.children[1].events.click(); await flush();assert.equal(pageCalls.at(-1).album_tag_key,'key2');
 details.open=true;details.events.toggle();const old=pendingTags.shift();await mount.setScope({kind:'place',place_kind:'city',place_key:'p'});old(response([{name:'旧',count:1,album_tag_key:'old'}]));await flush();
 assert.equal(mount.snapshot().scope.album_tag_key,undefined);assert.equal(details.open,false);
 details.open=true;details.events.toggle();assert.match(tagRequests.at(-1),/place_kind=city/);pendingTags.shift()(response([]));await flush();
 assert.match(host.querySelector('.photo-timeline__album-tags-status').textContent,/暂无/);
 await mount.locateScope({kind:'person',person_id:1},1,saved); assert.equal(pageCalls.at(-1).album_tag_key,'key1');
 await mount.locateScope({kind:'person',person_id:2},1,saved); assert.equal(pageCalls.at(-1).album_tag_key,undefined);
 await mount.locateScope({kind:'person',person_id:1},1,saved); failStale=true;await mount.reset();assert.match(host.querySelector('.photo-timeline__status').textContent,/重新选择/);const staleCount=pageCalls.length;host.querySelector('.photo-timeline__previous').events.click();await mount.restoreViewerAsset('1','anchor');assert.equal(pageCalls.length,staleCount);
 await mount.locateScope({kind:'person',person_id:1},1,saved); document.documentElement.dataset.tagsPreview='0'; await mount.reset();assert.match(host.querySelector('.photo-timeline__status').textContent,/重新开启/);const offCount=pageCalls.length;host.querySelector('.photo-timeline__previous').events.click();assert.equal(pageCalls.length,offCount);document.documentElement.dataset.tagsPreview='1';
 await mount.locateScope({kind:'person',person_id:1},1,saved); details.open=true;details.events.toggle(); const delayed=pendingTags.shift(); list.children[0].events.click(); await flush(); assert.equal(pageCalls.at(-1).album_tag_key,undefined); delayed(response([{name:'旧',tag_id:11,count:1,album_tag_key:'old'}]));await flush(); assert.equal(mount.snapshot().albumTag,null);
 mount.dispose();
})().catch(e=>{console.error(e);process.exitCode=1});`;
new Function('require', source)(require);

// Run both actual card renderers. A cache-only URL from a filtered timeline
// must survive the adapter without changing the ordinary album path.
function checkThumbnailAdapters() {
  const assert = require('node:assert/strict');
  const people = fs.readFileSync('src/photo_search/web/persons-albums.js', 'utf8');
  const places = fs.readFileSync('src/photo_search/web/places-albums.js', 'utf8').replace(/\r/g, '');
  let images = [];
  function element(type) {
    const item = {setAttribute(){}, append(){}, appendChild(){}, addEventListener(){}};
    if (type === 'img') images.push(item);
    return item;
  }
  const sandbox = vm.createContext({
    node: element, el: element, button: element, api: '/api/v1', appendTimelineFaces(){},
    window: {AIPhotoTime:{format(){return '';}}, PhotoTimeline:{locationNode(){}}}
  });
  const helpers = people.slice(people.indexOf('  function photoURL('), people.indexOf('  function requestId('));
  const person = people.slice(people.indexOf('        renderAsset(item) {'), people.indexOf('        onPage(body, page, values) {'));
  const start = places.indexOf('        renderAsset: function (item) {');
  const place = places.slice(start, places.indexOf('\n      }\n    });', start));
  vm.runInContext(helpers + '\nthis.renderers=[({' + person + '}).renderAsset,({' + place + '}).renderAsset];', sandbox);
  const cached = '/api/v1/storage/library-retention/assets/7/cached-thumbnail';
  for (const render of sandbox.renderers) {
    images = [];
    render({asset_id:7,thumbnail_url:cached});
    assert.equal(images.length, 1);
    assert.equal(images[0].src.split('?')[0], cached);
    render({asset_id:7});
    assert.match(images[1].src, /^\/api\/v1\/assets\/7\/thumbnail\?.*verify_original=0$/);
  }
}
checkThumbnailAdapters();
