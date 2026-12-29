// Exercise the real album, timeline and selection controllers with synthetic DOM and pages.
const fs = require("node:fs"), assert = require("node:assert/strict"), vm = require("node:vm");
const read = file => fs.readFileSync("src/photo_search/web/" + file + ".js", "utf8");
const dom = fs.readFileSync("tests/unit/photo_timeline_local_restore.js", "utf8")
  .split('const host=new Element("div"),mount=')[0];
const {context, Element, positions, delta} = new Function("require", dom +
  "\nreturn {context,Element,positions:rectPositions,delta:()=>scrollDelta};")(require);
const {window, document} = context;
const home = "http://localhost/?mws_generation=one", requests = [], storage = new Map();
let version = "range", revision = 1, fail = false, invalid = false, type = "back_forward";
const history = {state:{other:7},replaceState(next) {this.state = structuredClone(next);}};
const location = {href:home, hash:"", search:"?mws_generation=one", assign(url) {
  assert(history.state.searchBrowse, "saved before navigation"); this.href = url;
}};
Object.assign(window, {location, history, performance:{getEntriesByType:()=>[{type}]},
  sessionStorage:{setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k),getItem:k=>storage.get(k)},
  SearchHistory:{mount(){},remember(){}},AIPhotoTime:{format:()=>""}});
const controls = {}, node = () => new Element("div");
for (const id of ["global-search-form","global-search-query","browse-media-type","browse-timeline-retry",
    "browse-video-codec","browse-resolution","browse-duration-min","browse-duration-max"]) controls[id] = node();
controls["browse-media-type"].value = "video";
controls["browse-video-codec"].value = "hevc";
Object.assign(document, {readyState:"complete",addEventListener(){},getElementById:id=>controls[id] || null,
  querySelector:()=>null, querySelectorAll:()=>[]});
Object.assign(context, {location, history, MutationObserver:class {observe(){}},fetch:async path=>{
  const url = new URL(path,home), p = Object.fromEntries(url.searchParams);
  if (url.pathname.endsWith("periods")) return {ok:true,json:async()=>({years:[],months:[],counts:{},catalog_filter_revision:revision})};
  requests.push(p);
  if (fail) throw new Error("temporary");
  const start = p.target_asset_id ? Math.max(1,Number(p.target_asset_id)-25) : (p.before_cursor ? 826 : 1);
  return {ok:true,json:async()=>({read_version:version,catalog_filter_revision:revision,
    previous_cursor:p.target_asset_id ? "prev" : null, next_cursor:"next",
    target_status:invalid ? "invalid" : "found",
    assets:Array.from({length:50},(_,i)=>({asset_id:start+i,anchor:"a"+(start+i),group_key:"2025-02-01"}))})};
}});
for (const script of ["favorites-ui","search-history-entries","search-scope-entry"]) vm.runInContext(read(script),context);
delete window.PhotoFavorites;
document.readyState = "loading";
const src = read("app");
vm.runInContext(src.replace('  if (document.readyState === "loading")',
  '  globalThis.ui={state,showView,restoreSearchBrowse,saveSearchBrowse,trackBrowseSelection,bind(value){els=value;bindBrowseSearch();}};\n  if (document.readyState === "loading")'),context);
const ui = context.ui, state = ui.state, browse = state.browse;
const root = node(), host = node(), buttons = {}, els = {views:{browse:root,photoCollection:node()},
  main:{focus(){}},navButtons:[],browseTimeline:host,searchScopeAction:node()};
root.ownerDocument = document;
for (const key of ["assetGrid","browseListView","browseShowTimeline","browseShowRandom","browseRandomControls",
  "browseRandomState","browseListFilters","browseTimelineNote","browseSource","browseCaptureFrom","browseCaptureTo"])
  els[key] = node();
for (const key of ["toggle","toolbar","count","all","invert","clear","add","remove"]) buttons[key] = node();
ui.bind(els);
state.sourcesLoaded = true;
state.sources = [{source_id:2, display_name:"test"}];
browse.sourceId = "2"; browse.mode = "timeline"; browse.advanced = {video_codec:"hevc"};
browse.captureFrom = "2025-01-01T00:00:00";
const selection = browse.photoSelection = window.PhotoBatchSelect.create(root,buttons,()=>{},
  {currentItems:()=>host.querySelectorAll(".photo-timeline__item"),onSelectionChange:ui.trackBrowseSelection});
const settle = () => new Promise(resolve=>setImmediate(resolve));
const submit = () => controls["global-search-form"].events.submit({preventDefault(){},stopImmediatePropagation(){}});
(async()=>{
  ui.showView("browse"); await settle();
  host.querySelectorAll(".photo-timeline__bucket").find(n=>n.dataset.bucket==="estimated").events.click();
  await settle();
  buttons.toggle.events.click(); buttons.all.events.click();
  assert.equal(selection.selected.size,50);
  // Move the visible window away from all 50 selected items.
  await browse.timelineMount.reset(null,"target_asset_id=901");
  positions["901"] = -8;
  assert.equal(browse.timelineMount.snapshot().assetId,"901");
  controls["browse-video-codec"].value = "h264"; // not yet applied
  submit();
  assert.equal(location.href,"/search");
  const saved = structuredClone(history.state);
  assert.equal(saved.searchBrowse.selection.length,50);
  assert.equal(saved.searchBrowse.returnAssetTop,-8);
  location.href = home;
  controls["global-search-query"].value = "sunset";
  history.state = {other:7}; submit(); assert(history.state.searchBrowse);
  history.state = {other:7}; els.searchScopeAction.events.click();
  assert(location.href.startsWith("/search?scope_entry=")); assert(history.state.searchBrowse);
  const restore = (persisted=false) => {
    location.href = home;
    history.state = structuredClone(saved);
    return ui.restoreSearchBrowse(persisted);
  };
  positions["901"] = 220;
  controls["browse-media-type"].value = "all";
  browse.sourceId = ""; browse.captureFrom = ""; browse.advanced = {};
  requests.length = 0;
  assert(restore()); await settle();
  assert.equal(requests.length,1);
  assert.equal(requests[0].target_asset_id,"901"); assert.equal(requests[0].source_id,"2");
  assert.equal(requests[0].effective_from,"2025-01-01T00:00:00");
  assert.equal(requests[0].video_codec,"hevc"); assert.equal(requests[0].media_type,"video");
  assert.equal(controls["browse-video-codec"].value,"hevc"); assert.equal(requests[0].bucket,"estimated");
  assert.equal(delta(),228);
  assert.deepEqual(Array.from(selection.selected),Array.from({length:50},(_,i)=>String(i+1)));
  assert.equal(history.state.other,7); assert.equal(ui.restoreSearchBrowse(false),false);
  assert.equal(host.querySelector(".photo-timeline__previous").hidden,false);
  await browse.timelineMount.append(); assert.equal(requests.at(-1).cursor,"next");
  selection.reset(); await browse.timelineMount.reset(); assert.equal(selection.selected.size,0);

  type = "reload"; assert.equal(restore(),false);
  history.state = structuredClone(saved); location.href = home+"-other";
  assert.equal(ui.restoreSearchBrowse(true),false);
  assert(restore(true)); await settle(); assert.equal(selection.selected.size,50);
  type = "back_forward";
  revision++;
  await browse.timelineMount.reset(null,"target_asset_id=901");
  ui.saveSearchBrowse(); assert(ui.restoreSearchBrowse(false)); await settle();
  assert.equal(selection.selected.size,0,"a new page must not bless older selections");
  revision--;
  revision++; assert(restore()); await settle(); assert.equal(selection.selected.size,0); revision--;
  version = "changed"; assert(restore()); await settle(); assert.equal(selection.selected.size,0); version = "range";
  invalid = true; assert(restore()); await settle(); assert.equal(selection.selected.size,0); invalid = false;
  fail = true; assert(restore()); await settle(); assert.equal(selection.selected.size,0);
  fail = false; await host.querySelector(".photo-timeline__retry").events.click();
  assert.equal(selection.selected.size,50);
  assert(restore()); buttons.toggle.events.click(); buttons.toggle.events.click(); await settle();
  assert.equal(selection.selected.size,0); assert.equal(buttons.toolbar.hidden,true);
  assert(restore()); await browse.timelineMount.setScope({kind:"all"}); await settle();
  assert.equal(selection.selected.size,0);
  selection.reset(); selection.prepareRestore(Array(501).fill("1"),true)(true); assert.equal(selection.selected.size,0);
  selection.reset(); selection.prepareRestore(["0"],true)(true); assert.equal(selection.selected.size,0);
  selection.reset(); selection.prepareRestore(Array.from({length:500},(_,i)=>String(i+1)),true)(true);
  assert.equal(selection.selected.size,500);
  selection.reset(); browse.sourceId = ""; browse.captureFrom = ""; browse.advanced = {};
  controls["browse-media-type"].value = "all";
  await browse.timelineMount.setScope({kind:"all",media_type:"all"});
  positions["1"] = 75;
  buttons.toggle.events.click(); buttons.all.events.click(); ui.saveSearchBrowse();
  browse.timelineMount.dispose(); browse.timelineMount = null;
  assert(ui.restoreSearchBrowse(false)); await settle();
  assert.equal(requests.at(-1).kind,"all"); assert.equal(selection.selected.size,50);
  browse.mode = "random"; history.state = {}; ui.saveSearchBrowse(); assert(!history.state.searchBrowse);
  browse.timelineMount.dispose();
})().catch(error=>{console.error(error);process.exitCode=1;});
