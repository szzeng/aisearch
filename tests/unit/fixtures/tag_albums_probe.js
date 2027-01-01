// Run the preview controller with a small DOM and controlled network responses.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const html = fs.readFileSync("src/photo_search/web/index.html", "utf8");
const script = fs.readFileSync("src/photo_search/web/tag-albums.js", "utf8");
class Element {
  constructor() {
    this.dataset = {};
    this.children = [];
    this.events = {};
    this.value = "";
  }
  setAttribute(name, value) { this[name] = value; }
  addEventListener(name, listener) { this.events[name] = listener; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  all() { return [this, ...this.children.flatMap(child => child.all())]; }
  querySelectorAll() { return this.all().filter(e => e.dataset.tagId); }
  querySelector() { return this.toolbar ||= new Element(); }
  focus() { focused = this; }
}
const els = new Map([...html.matchAll(/id="(themes-[^"]+)"/g)].map(match => [match[1],new Element()]));
const el = name => els.get("themes-" + name);
const document = {
  documentElement:{dataset:{}}, getElementById:id => els.get(id),
  createElement:() => new Element(), createElementNS:() => new Element(), querySelector:() => null
};
let active = true, focused, mounted, viewer, restored, resets = 0, disposed = 0, pending, postpone = false;
let count = 96, pin = false, located, manager;
const location = new URL("http://127.0.0.1/?view=themes");
const history = {
  pushState(state, _, url) { this.state = state; location.href = url; },
  replaceState(state, _, url) { this.state = state; location.href = url; },
  back() { this.state = {}; location.search = "?view=themes"; window.TagAlbums.enter(); }
};
const events = {}, requests = [];
const navigation = {
  bind(v) { assert.equal(v,viewer); }, valid:() => true, current:() => ({asset_id:2,anchor:"two"}), dispose() {},
  getWindow:() => [1,2,3].map(asset_id=>({asset_id}))
};
const window = {
  scrollY:240, scrollTo(_x,y) { this.scrollY = y; }, addEventListener(name, fn) { events[name] = fn; },
  PhotoBatchSelect:{create:() => ({reset() { resets++; }})},
  PhotoTags:{manage(id) { manager=id; }},
  AIPhotoInfo:{open(id,options) {
    viewer = {id,options,setNavigationEnabled(a,b){this.blocked=!a&&!b;},setNote(note){this.note=note;}};
    return viewer;
  }},
  PhotoTimeline:{
    mount(options) {
      mounted = options;
      return {
        dispose() { disposed++; }, viewerNavigation:() => navigation,
        snapshot:()=>({assetId:"2",timeBasis:"capture",year:2026,month:3,anchor:"obsolete"}),
        locateScope:async (scope,target,filters)=>{located={scope,target,filters};return {};},
        viewerFocusTarget:()=>new Element(),
        restoreViewerAsset(id, anchor) { restored = [id,anchor]; return true; }
      };
    },
    recheckReturn(owner,id,result,valid) { assert.ok(result && valid()); }
  }
};
let published = true, incompatible = false;
async function fetch(url,{signal}) {
  const p = new URL(url,location).searchParams;
  requests.push({p,signal});
  if (postpone) await new Promise(resolve => { pending = resolve; });
  const manual = p.get("manual_only") === "true";
  const beach = {tag_id:1,name:"海边",category:"风光",kind:"SYSTEM",count,cover_asset_id:1,
    searchable:published && !manual && !incompatible,automatic_unavailable:incompatible,
    manual_only:manual,tag_key:manual?"manual":"full"+count};
  const rows = [beach,
    {tag_id:2,name:"文档",category:"截图与资料",kind:"SYSTEM",count:2,cover_asset_id:42},
    {tag_id:3,name:"旅行",kind:"PERSONAL",count:0,tag_key:"own"}];
  const items = p.has("tag_id") || p.has("query") && p.get("query") ? [beach] : rows;
  return {ok:true,json:async() => ({library_id:"L",library_name:"合成库",items,pinned_items:pin?[rows[2]]:[],
    progress:{total:96,covered:0,confirmed:0,waiting:1,failed:0,run_missing:0,run_failed:0}})};
}
const context = {window,document,history,location,URL,URLSearchParams,AbortController,fetch,
  requestAnimationFrame:fn=>fn(),setTimeout:fn=>fn(),clearTimeout:()=>{}};
const tick = () => new Promise(resolve=>setImmediate(resolve));
(async () => {
  vm.runInNewContext(script,context);
  assert.equal(window.TagAlbums,undefined);
  document.documentElement.dataset.tagsPreview = "1";
  vm.runInNewContext(script,context);
  const app = window.TagAlbums;
  app.init({isActive:()=>active});
  await app.enter();
  assert.equal(el("library").textContent,"合成库");
  assert.equal(requests.length,1);
  const cards = () => el("groups").querySelectorAll();
  assert.equal(cards().length,5);
  const images = el("groups").all().filter(x=>x.src);
  assert.ok(images.length && images.every(x=>x.src.endsWith("/1/cached-thumbnail")));
  el("progress").open = true;
  await el("progress").events.toggle();
  assert.match(el("progress-detail").textContent,/未索引 96/);
  el("progress").open = false;
  window.scrollY = 240;
  const beach = cards().find(x=>x.dataset.group==="风光");
  beach.events.click();
  assert.equal(el("search").hidden, false);
  assert.equal(el("search").href, "/search?tag_id=1&tag_library=L");
  assert.equal(mounted.scope.kind,"tag");
  assert.equal(mounted.scope.tag_key,"full96");
  assert.ok(mounted.dateNavigation);
  mounted.adapter.onOpen({asset_id:1});
  viewer.options.onClose();
  assert.deepEqual(restored,[2,"two"]);
  await el("manual").events.click();
  assert.equal(mounted.scope.tag_key,"manual");
  assert.equal(el("search").hidden, true, "manual-only browsing is not a complete tag scope");
  assert.ok(!location.search.includes("name="));
  count = 95;
  el("back").events.click();
  await tick();
  assert.equal(focused.dataset.group,"风光");
  assert.equal(window.scrollY,240);
  assert.ok(focused.children.some(child=>child.textContent==="95 项"));
  assert.ok(resets>=3 && disposed===2);
  el("query").value = "沙滩";
  el("query").events.input();
  await tick();
  assert.equal(requests.at(-1).p.get("query"),"沙滩");
  assert.equal(cards().length,1);
  cards()[0].events.click();
  postpone = true;
  const delayed = el("refresh").events.click();
  events.pagehide();
  active = false;
  assert.equal(requests.at(-1).signal.aborted,true);
  pending();
  await delayed;
  assert.equal(disposed,3);
  active = true;
  postpone = false;
  location.search = "?view=themes&tag=1&library=wrong";
  await app.enter();
  assert.match(el("detail-scope").textContent,/其他图库/);
  assert.equal(disposed,3);
  location.search = "?view=themes&tag=1&library=wrong&mws_generation=7";
  history.state = {};
  el("back").events.click();
  await tick();
  assert.equal(location.search, "?view=themes&mws_generation=7");
  el("query").value = "";
  await app.enter();
  el("manage").events.click();
  assert.equal(manager,"L");
  const changed = detail => events["photo-tags-changed"]({detail});
  pin = true;
  changed({libraryId:"L",tagId:3,action:"PINNED",assetIds:[]});
  await tick();
  assert.equal(cards()[0].dataset.tagId,"3","empty personal pin comes before common system themes");
  cards().find(card=>card.dataset.tagId==="1").events.click();
  assert.equal(el("search").href, "/search?tag_id=1&tag_library=L&mws_generation=7");
  mounted.adapter.onOpen({asset_id:2});
  count = 94;
  changed({libraryId:"other",tagId:1,assetIds:[2],action:"EXCLUDE"});
  const resetsBeforeLate = resets;
  changed({libraryId:"L",tagId:1,assetIds:[2],action:"EXCLUDE",stale:true});
  assert.equal(resets, resetsBeforeLate);
  assert.equal(viewer.blocked,undefined);
  changed({libraryId:"L",tagId:1,assetIds:[2],action:"EXCLUDE"});
  assert.ok(viewer.blocked && viewer.note);
  viewer.options.onClose();
  await tick();
  assert.equal(located.scope.tag_key,"full94");
  assert.equal(located.target,"3");
  assert.equal(located.filters.month,3);
  assert.equal(located.filters.anchor,undefined);
  mounted.adapter.onOpen({asset_id:2});
  el("timeline").querySelectorAll = () => [1,2,3,4].map(assetId=>({dataset:{assetId}}));
  changed({libraryId:"L",tagId:1,assetIds:[2],action:"EXCLUDE"});
  changed({libraryId:"L",tagId:1,assetIds:[1,3],action:"EXCLUDE"});
  viewer.options.onClose();
  await tick();
  assert.equal(located.target, "4", "keep the next mounted neighbor after multiple corrections");
  count=0;
  changed({libraryId:"L",tagId:1,assetIds:[2,3],action:"EXCLUDE"});
  await tick();
  assert.match(el("timeline").textContent,/暂无照片/);
  assert.equal(disposed,6);
  count = 2;
  published = false;
  await el("refresh").events.click();
  assert.equal(el("search").hidden, true);
  assert.match(el("detail-scope").textContent,/暂无自动识别结果.*仅显示人工加入/);
  incompatible = true;
  await el("refresh").events.click();
  assert.match(el("detail-scope").textContent,/不兼容/);
  incompatible = false;
  published = true;
  await el("refresh").events.click();
  assert.equal(el("search").hidden, false);
  assert.match(el("detail-scope").textContent,/包含自动识别和人工加入/);
  console.log("theme controller complete");
})().catch(e => {console.error(e); process.exitCode=1;});
