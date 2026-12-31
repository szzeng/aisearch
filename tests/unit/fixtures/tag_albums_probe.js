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
let count = 96;
const location = new URL("http://127.0.0.1/?view=themes");
const history = {
  pushState(state, _, url) { this.state = state; location.href = url; },
  replaceState(state, _, url) { this.state = state; location.href = url; },
  back() { this.state = {}; location.search = "?view=themes"; window.TagAlbums.enter(); }
};
const events = {}, requests = [];
const navigation = {
  bind(v) { assert.equal(v,viewer); }, valid:() => true, current:() => ({asset_id:2,anchor:"two"}), dispose() {}
};
const window = {
  scrollY:240, scrollTo(_x,y) { this.scrollY = y; }, addEventListener(name, fn) { events[name] = fn; },
  PhotoBatchSelect:{create:() => ({reset() { resets++; }})},
  AIPhotoInfo:{open(id,options) { viewer = {id,options}; return viewer; }},
  PhotoTimeline:{
    mount(options) {
      mounted = options;
      return {
        dispose() { disposed++; }, viewerNavigation:() => navigation,
        restoreViewerAsset(id, anchor) { restored = [id,anchor]; return true; }
      };
    },
    recheckReturn(owner,id,result,valid) { assert.ok(result && valid()); }
  }
};
async function fetch(url,{signal}) {
  const p = new URL(url,location).searchParams;
  requests.push({p,signal});
  if (postpone) await new Promise(resolve => { pending = resolve; });
  const manual = p.get("manual_only") === "true";
  const beach = {tag_id:1,name:"海边",category:"风光",kind:"SYSTEM",count,cover_asset_id:1,
    manual_only:manual,tag_key:manual?"manual":"full"+count};
  const rows = [beach,
    {tag_id:2,name:"文档",category:"截图与资料",kind:"SYSTEM",count:2,cover_asset_id:42},
    {tag_id:3,name:"旅行",kind:"PERSONAL",count:0,tag_key:"own"}];
  const items = p.has("tag_id") || p.has("query") && p.get("query") ? [beach] : rows;
  return {ok:true,json:async() => ({library_id:"L",library_name:"合成库",items,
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
  assert.equal(mounted.scope.kind,"tag");
  assert.equal(mounted.scope.tag_key,"full96");
  assert.ok(mounted.dateNavigation);
  mounted.adapter.onOpen({asset_id:1});
  viewer.options.onClose();
  assert.deepEqual(restored,[2,"two"]);
  await el("manual").events.click();
  assert.equal(mounted.scope.tag_key,"manual");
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
})().catch(e => {console.error(e); process.exitCode=1;});
