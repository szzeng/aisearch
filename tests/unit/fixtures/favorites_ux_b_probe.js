const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

class FakeNode {
  constructor(tagName) {
    this.tagName = tagName;
    this.dataset = {};
    this.handlers = {};
    this.attributes = {};
    this.isConnected = true;
    this.classList = { toggle() {} };
  }
  addEventListener(name, handler) { (this.handlers[name] ||= []).push(handler); }
  setAttribute(name, value) { this.attributes[name] = value; }
  appendChild(child) { child.parentNode = this; this.children ||= []; this.children.push(child); }
  querySelector(selector) {
    const children = this.children || [];
    const direct = children.find(child => child.className === selector.slice(1));
    return direct || children.map(child => child.querySelector && child.querySelector(selector)).find(Boolean) || null;
  }
  closest(selector) {
    if (selector === "[data-asset-id]") return this.dataset.assetId ? this : null;
    return null;
  }
}

class FakeRoot {
  constructor(document) {
    this.ownerDocument = document;
    this.children = [];
    this.handlers = {};
    this.classList = { toggle() {} };
  }
  addEventListener(name, handler) { (this.handlers[name] ||= []).push(handler); }
  appendChild(child) { child.parentNode = this; this.children.push(child); }
  contains(child) { return this.children.includes(child) || this.children.some((item) => item.children?.includes(child)); }
  querySelectorAll(selector) {
    return selector === ".favorite-star" ? this.children.filter((child) => child.className === "favorite-star") : [];
  }
}

function fakeControls() {
  const make = () => new FakeNode("button");
  return { toggle: make(), toolbar: { hidden: true }, count: { textContent: "" }, all: make(), invert: make(), clear: make(), add: make(), remove: make() };
}

function loadHelper({ document, fetch }) {
  const observers = [];
  class FakeMutationObserver {
    constructor(callback) { this.callback = callback; observers.push(this); }
    observe() {}
  }
  const window = {};
  const source = fs.readFileSync("src/photo_search/web/favorites-ui.js", "utf8");
  vm.runInNewContext(source, { window, document, fetch, MutationObserver: FakeMutationObserver, Promise, WeakMap, Set, Map, Array, String, Number, Boolean, Object, JSON, Error });
  return { api: window, observers };
}

function tagBatchProbe() {
  const document = { addEventListener() {}, querySelector() { return null; }, createElement: name => new FakeNode(name) };
  const {api} = loadHelper({document});
  const root = new FakeRoot(document), controls = fakeControls(), edits = [];
  controls.toolbar = new FakeNode("div");
  api.PhotoTags = {edit(ids, options) { edits.push({ids,options}); }};
  for (let i=1; i<=101; i++) {
    const tile = new FakeNode("div");
    tile.dataset.assetId = String(i);
    root.appendChild(tile);
  }
  const selection = api.PhotoBatchSelect.create(root, controls, null, {tagLibraryId: () => "library"});
  const button = controls.toolbar.children.find(child => child.textContent === "编辑标签");
  assert.equal(button.disabled, true);
  controls.toggle.handlers.click[0]();
  controls.all.handlers.click[0]();
  button.handlers.click[0]();
  assert.equal(edits.length, 0);
  assert.match(controls.count.textContent, /100/);
  assert.equal(selection.selected.size, 101);
  root.handlers.click[0]({target:root.children[100],preventDefault(){},stopPropagation(){},stopImmediatePropagation(){}});
  root.children.splice(0,50);
  button.handlers.click[0]();
  assert.deepEqual(Array.from(edits[0].ids),Array.from({length:100},(_,i)=>i+1));
  assert.equal(edits[0].options.libraryId,"library");
  assert.equal(edits[0].options.isCurrent(),true);
  selection.reset();
  assert.equal(edits[0].options.isCurrent(),false);
}

async function selectionLimitProbe() {
  const document = { addEventListener() {}, querySelector() { return null; }, createElement: (name) => new FakeNode(name) };
  const { api } = loadHelper({ document, fetch: async () => { throw new Error("unexpected fetch"); } });
  const root = new FakeRoot(document);
  for (let id = 1; id <= 501; id += 1) { const item = new FakeNode("div"); item.dataset.assetId = String(id); root.appendChild(item); }
  const controls = fakeControls();
  const selection = api.PhotoBatchSelect.create(root, controls);
  controls.toggle.handlers.click[0]();
  const clickItem = (item) => root.handlers.click[0]({
    target: item, shiftKey: false, preventDefault() {}, stopPropagation() {}, stopImmediatePropagation() {}
  });
  for (let index = 0; index < 500; index += 1) clickItem(root.children[index]);
  assert.equal(selection.selected.size, 500);
  const recycled = root.children.shift();
  recycled.isConnected = false;
  assert.equal(selection.selected.size, 500, "selection survives DOM recycling of an explicitly selected item");
  const selectedBeforeOverflow = selection.selected;
  assert.equal(selectedBeforeOverflow.has("1"), true);
  clickItem(root.children[499]);
  assert.equal(selection.selected.size, 500, "the 501st selection leaves the prior 500 unchanged");
  assert.deepEqual(selection.selected, selectedBeforeOverflow, "the overflow attempt preserves every previously selected ID");
  assert.match(controls.count.textContent, /最多选择 500 项/);
}

async function nestedWindowSelectionProbe() {
  const document = { addEventListener() {}, querySelector() { return null; }, createElement: (name) => new FakeNode(name) };
  const { api } = loadHelper({ document, fetch: async () => { throw new Error("unexpected fetch"); } });
  const root = new FakeRoot(document), page = new FakeNode("li"), list = new FakeNode("ol");
  page.classList = { contains: name => name === "photo-window-page", toggle() {} };
  list.classList = { contains: name => name === "photo-window-items", toggle() {} };
  page.querySelector = selector => selector === ".photo-window-items" ? list : null;
  root.appendChild(page); page.appendChild(list);
  for (let id=1;id<=3;id++) { const item = new FakeNode("li"); item.dataset.assetId=String(id); list.appendChild(item); }
  const frame = new FakeNode("div"); frame.className = "thumbnail-container"; list.children[0].appendChild(frame);
  root.contains = item => list.children.includes(item) || item === list || item === page;
  const controls=fakeControls(), selection=api.PhotoBatchSelect.create(root,controls);
  assert.equal(frame.children[0].className,"photo-select-checkbox","selection is anchored to the thumbnail container");
  controls.toggle.handlers.click[0](); controls.all.handlers.click[0]();
  assert.deepEqual([...selection.selected].sort(), ["1","2","3"]);
  controls.clear.handlers.click[0]();
  root.handlers.click[0]({target:list.children[1],shiftKey:false,preventDefault(){},stopPropagation(){},stopImmediatePropagation(){}});
  assert.deepEqual([...selection.selected], ["2"], "selection resolves the tile inside a window page");
}

async function timelineSelectionProbe() {
  const document = { addEventListener() {}, querySelector() { return null; }, createElement: name => new FakeNode(name) };
  const {api} = loadHelper({document, fetch: async () => { throw new Error("unexpected fetch"); }});
  const root = new FakeRoot(document), timeline = new FakeNode("section"), controls = fakeControls();
  let items = [1, 2].map(id => {
    const item = new FakeNode("div"); item.dataset.assetId = String(id);
    item.classList = {contains:name => name === "photo-timeline__item", toggle(){}};
    item.closest = selector => selector === ".photo-timeline__item" || selector === "[data-asset-id]" ? item : null;
    root.appendChild(item); return item;
  });
  const selection=api.PhotoBatchSelect.create(root, controls, null, {subtree:true, observeElements:[timeline], currentItems:()=>items});
  controls.toggle.handlers.click[0]();
  root.handlers.click[0]({target:items[0], shiftKey:false, preventDefault(){}, stopPropagation(){}, stopImmediatePropagation(){}});
  assert.deepEqual([...selection.selected], ["1"]);
  assert.equal(controls.all.textContent,"全选当前 " + items.length + " 项");
  items = [items[1]]; controls.all.handlers.click[0]();
  assert.equal(controls.all.textContent,"全选当前 1 项");
  assert.equal(controls.invert.textContent,"反选当前 1 项");
  assert.match(controls.count.textContent,/已选 2 \/ 500 项/);
  assert.deepEqual([...selection.selected].sort(), ["1","2"], "only visible items are added without losing recycled IDs");
  controls.invert.handlers.click[0](); assert.deepEqual([...selection.selected], ["1"]);
  selection.reset(); assert.equal(selection.selected.size, 0, "scope reset clears selection");
}

async function batchInvalidatesMountedTimelineProbe() {
  const document = {cookie:"", addEventListener(){}, querySelector(){return null;}, createElement:name=>new FakeNode(name)};
  let reads=0;
  const fetch=async url => {
    if (url.includes('/favorites/batch')) return {ok:true,json:async()=>({is_favorite:true,changed:1,unchanged:0,favorites_revision:2})};
    reads++; return {ok:true,json:async()=>({favorites_revision:reads, favorite_asset_ids:reads>1?[1]:[]})};
  };
  const {api}=loadHelper({document,fetch}), root=new FakeRoot(document), timeline=new FakeRoot(document);
  const item=new FakeNode('div');item.dataset.assetId='1';root.appendChild(item);
  const star=api.PhotoFavorites.button(1);timeline.appendChild(star);api.PhotoFavorites.mount(timeline);
  await new Promise(resolve=>setImmediate(resolve));
  const controls=fakeControls(), selection=api.PhotoBatchSelect.create(root,controls,null,{invalidateRoots:[timeline]});
  controls.toggle.handlers.click[0]();controls.all.handlers.click[0]();selection.submit(true);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(reads,2,'batch operation invalidates the mounted timeline root');
  assert.equal(star.favoriteState,true,'timeline favorite state reflects the batch');
}

async function recycledLateStateProbe() {
  const document = { cookie: "", createElement: (name) => new FakeNode(name) };
  let resolveFirst;
  let stateReads = 0;
  const fetch = () => {
    stateReads += 1;
    if (stateReads === 1) return new Promise((resolve) => { resolveFirst = resolve; });
    return Promise.resolve({ ok: true, json: () => Promise.resolve({ favorites_revision: 5, favorite_asset_ids: [9] }) });
  };
  const { api, observers } = loadHelper({ document, fetch });
  const root = new FakeRoot(document);
  const oldButton = api.PhotoFavorites.button(9);
  root.appendChild(oldButton);
  api.PhotoFavorites.mount(root);
  assert.equal(stateReads, 1);

  root.children.splice(root.children.indexOf(oldButton), 1);
  oldButton.isConnected = false;
  observers[0].callback([]);
  await Promise.resolve();
  await Promise.resolve();
  resolveFirst({ ok: true, json: () => Promise.resolve({ favorites_revision: 5, favorite_asset_ids: [9] }) });
  await new Promise((resolve) => setImmediate(resolve));

  const freshButton = api.PhotoFavorites.button(9);
  root.appendChild(freshButton);
  api.PhotoFavorites.mount(root);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(stateReads, 2, "a recycled ID is reread instead of retained in a stale cache");
  assert.equal(freshButton.favoriteState, true);
}

async function boundedStatusBatchProbe() {
  const document = { cookie: "", createElement: (name) => new FakeNode(name) };
  const requests = [];
  const fetch = (url) => {
    requests.push(url);
    const ids = Array.from(url.matchAll(/asset_ids=(\d+)/g), (match) => Number(match[1]));
    return Promise.resolve({ ok: true, json: () => Promise.resolve({ favorites_revision: 6, favorite_asset_ids: ids.filter((id) => id % 2 === 0) }) });
  };
  const { api } = loadHelper({ document, fetch });
  const root = new FakeRoot(document);
  for (let id = 1; id <= 201; id += 1) root.appendChild(api.PhotoFavorites.button(id));
  api.PhotoFavorites.mount(root);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(requests.length, 3, "201 visible IDs are fetched in three bounded requests");
  assert.deepEqual(requests.map((url) => Array.from(url.matchAll(/asset_ids=(\d+)/g)).length), [100, 100, 1]);
  const requestedIds = requests.map((url) => Array.from(url.matchAll(/asset_ids=(\d+)/g), (match) => Number(match[1])));
  assert.deepEqual(requestedIds, [Array.from({ length: 100 }, (_, i) => i + 1), Array.from({ length: 100 }, (_, i) => i + 101), [201]]);
  root.children.forEach((button, index) => assert.equal(button.favoriteState, (index + 1) % 2 === 0));
  assert.match(root.children[0].innerHTML, /favorite-star__icon/);
  assert.ok(root.children[0].innerHTML.includes("sprite.svg#heart"));
  assert.ok(root.children[1].innerHTML.includes("sprite.svg#heart-filled"));
  assert.equal(root.children[0].attributes["aria-pressed"], "false");
  assert.match(root.children[1].innerHTML, /favorite-star__icon/);
  assert.equal(root.children[1].attributes["aria-pressed"], "true");
}

async function viewerChangeProbe() {
  const document = {cookie:"", createElement: name => new FakeNode(name)};
  let release, reads=0;
  const {api} = loadHelper({document, fetch: () => { reads++; return new Promise(resolve => {release=resolve;}); }});
  const root = new FakeRoot(document), first=api.PhotoFavorites.button(9), second=api.PhotoFavorites.button(10);
  root.appendChild(first); root.appendChild(second); api.PhotoFavorites.mount(root);
  api.PhotoFavorites.applyChange(root, {asset_id:9, is_favorite:true, favorites_revision:7});
  assert.equal(first.favoriteState,true);
  release({ok:true,json:()=>Promise.resolve({favorites_revision:6,favorite_asset_ids:[]})});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(first.favoriteState,true,"late status reads cannot overwrite viewer changes");
  assert.equal(reads,2,"unresolved visible status is re-read after the stale batch settles");
  release({ok:true,json:()=>Promise.resolve({favorites_revision:7,favorite_asset_ids:[9]})});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(first.favoriteState,true); assert.equal(second.favoriteState,false);
  const parent={querySelectorAll:()=>[first,second]};
  api.PhotoFavorites.applyChange(parent, {asset_id:10,is_favorite:true,favorites_revision:8});
  assert.equal(second.favoriteState,true,"changes reach mounted page roots from their shared container");
}

async function failedReadProbe() {
  const document = {cookie:"", createElement: name => new FakeNode(name)};
  const tick = () => new Promise(resolve => setImmediate(resolve));
  let reads=0;
  const {api,observers} = loadHelper({document,fetch:async (url, options) => {
    assert.ok(url.includes("/favorites/states?") && !options.method);
    reads++;
    if (reads === 1) throw new Error("offline");
    if (reads === 2) return {ok:false, status:503, json:async()=>({})};
    return {ok:true,json:async()=>({favorites_revision:8,favorite_asset_ids:[9]})};
  }});
  const root=new FakeRoot(document), button=api.PhotoFavorites.button(9);
  root.appendChild(button); api.PhotoFavorites.mount(root); await tick();
  for (let i=0;i<4;i++) { observers[0].callback([]); await tick(); }
  assert.equal(reads,1,"observer churn must not retry failed reads");
  assert.equal(button.disabled,false);
  const click=()=>button.handlers.click[0]({stopPropagation(){}});
  click(); click(); await tick();
  observers[0].callback([]); await tick();
  assert.equal(reads,2,"one retry per explicit action, including HTTP errors");
  assert.equal(button.favoriteState,null);
  click(); await tick();
  assert.equal(reads,3);
  assert.equal(button.favoriteState,true);
  api.PhotoFavorites.invalidate(root); await tick();
  assert.equal(reads,4);
}

async function focusablePendingProbe() {
  const document = { cookie: "", createElement: (name) => new FakeNode(name) };
  let rejectRead;
  const {api} = loadHelper({document, fetch: () => new Promise((_resolve, reject) => { rejectRead = reject; })});
  const root = new FakeRoot(document);
  const button = api.PhotoFavorites.button(99, {focusablePending:true});
  const ordinary = api.PhotoFavorites.button(98);
  assert.equal(button.disabled, false);
  assert.equal(ordinary.disabled, true);
  root.appendChild(button); api.PhotoFavorites.mount(root);
  assert.equal(button.favoriteState, null);
  rejectRead(new Error('synthetic failure'));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(button.disabled, false);
  assert.match(button.attributes['aria-label'], /失败/);
}

(async () => {
  await failedReadProbe();
  await viewerChangeProbe();
  await focusablePendingProbe();
  await selectionLimitProbe();
  tagBatchProbe();
  await nestedWindowSelectionProbe();
  await timelineSelectionProbe();
  await batchInvalidatesMountedTimelineProbe();
  await recycledLateStateProbe();
  await boundedStatusBatchProbe();
  process.stdout.write("favorites UX B behavior probes passed\n");
})().catch((error) => { console.error(error); process.exitCode = 1; });
