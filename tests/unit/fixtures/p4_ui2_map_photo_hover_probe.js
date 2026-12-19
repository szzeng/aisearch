const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');

class Node {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.parentNode = null;
    this.style = {};
    this.attributes = {};
    this.listeners = {};
    this.dataset = {};
    this._text = '';
    this._classes = new Set();
    this.classList = {
      add: (name) => this._classes.add(name),
      contains: (name) => this._classes.has(name),
      remove: (name) => this._classes.delete(name),
      toggle: (name, force) => {
        const on = force === undefined ? !this._classes.has(name) : force;
        if (on) this._classes.add(name); else this._classes.delete(name);
        return on;
      }
    };
  }
  set className(value) { this._classes = new Set(String(value).split(/\s+/).filter(Boolean)); }
  get className() { return Array.from(this._classes).join(' '); }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text; }
  appendChild(child) { if (child.parentNode) child.remove(); child.parentNode = this; this.children.push(child); return child; }
  prepend(child) { if (child.parentNode) child.remove(); child.parentNode = this; this.children.unshift(child); }
  insertBefore(child, before) { if (child.parentNode) child.remove(); child.parentNode = this; this.children.splice(this.children.indexOf(before), 0, child); }
  remove() { if (this.parentNode) { const i = this.parentNode.children.indexOf(this); if (i >= 0) this.parentNode.children.splice(i, 1); this.parentNode = null; } }
  contains(node) { while (node) { if (node === this) return true; node = node.parentNode; } return false; }
  get nextSibling() { if (!this.parentNode) return null; return this.parentNode.children[this.parentNode.children.indexOf(this) + 1] || null; }
  getBoundingClientRect() { return {top: 0, bottom: 600, height: 200}; }
  get clientWidth() { return 600; }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return Object.hasOwn(this.attributes, name) ? this.attributes[name] : null; }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  querySelectorAll(selector) {
    const wanted = selector.split(',').map((s) => s.trim().slice(1));
    const out = [];
    const walk = (node) => node.children.forEach((child) => {
      if (wanted.some((name) => child.classList.contains(name))) out.push(child);
      walk(child);
    });
    walk(this);
    return out;
  }
  dispatch(name, event = {}) {
    const e = Object.assign({ target: this, relatedTarget: null, pointerType: 'mouse' }, event);
    (this.listeners[name] || []).forEach((fn) => fn(e));
  }
}

const nodes = new Map();
const markers = [];
const requests = [];
const docListeners = {};
function getElement(id) { if (!nodes.has(id)) nodes.set(id, new Node('div')); return nodes.get(id); }
const grid = getElement('grid');
const section = new Node('section'); section.appendChild(grid);
const map = { center: [120, 30], zoom: 7, addOverlay(marker) { marker.map=this; }, getSource() { return memberSource; }, isStyleLoaded() { return false; }, getBounds() { return { getWest: () => 119, getEast: () => 122, getSouth: () => 29, getNorth: () => 32 }; } };
const context = {
  URLSearchParams, Promise, Math, JSON, Error, Array, String, Number,
  document: {
    readyState: 'loading', addEventListener() {}, getElementById: getElement,
    createElement(tag) { return new Node(tag); }, querySelectorAll() { return []; },
    addEventListener(name, fn) { (docListeners[name] ||= []).push(fn); }
  },
  window: { addEventListener(){}, AISEARCH_BAIDU:{convertPoints:async points=>points}, AIPhotoTime: {format: value => String(value || "")}, innerHeight: 600, getComputedStyle(node) { return node === grid ? {gridTemplateColumns: "200px 200px 200px", rowGap: "8px"} : {overflowY: "auto"}; } },
  BMap: { Point: class { constructor(lng,lat){this.lng=lng;this.lat=lat;} }, Marker: class {
    constructor(point) { this.lngLat=[point.lng,point.lat]; this.element={style:{display:"none"}}; markers.push(this); }
    setPosition(point) { this.lngLat=[point.lng,point.lat]; }
    show() { this.element.style.display="block"; }
    hide() { this.element.style.display="none"; }
  } },
  fetch(url) { requests.push(url); return Promise.reject(new Error('unexpected fetch')); },
  setTimeout, clearTimeout, setInterval, clearInterval, location: { href: '', search: '' },
  globalThis: null
};
context.globalThis = context;
context.AbortController = AbortController; vm.createContext(context);
let source = fs.readFileSync('src/photo_search/web/map.js', 'utf8');
source = source.slice(0, source.lastIndexOf('})();')) +
  ';globalThis.hoverReview={bindPhotoHover,drawGrid,loadClusterLeaves,clearPhotoHover,openAsset,fallback,setMap(m){map=m;},state(){return {mouseHoverOwner,focusHoverOwner,hoverMarker,hoverMarkerElement,keyboardFocusMode};},setClusterPaging(value){clusterPaging=value;},setSequence(id,v){sequence=id;version=v;}};' + source.slice(source.lastIndexOf('})();'));
vm.runInContext(source, context);
const review = context.hoverReview;
review.setMap(map);
review.bindPhotoHover();
review.bindPhotoHover();
review.drawGrid({ assets: [
  { asset_id: 1, longitude: 0, latitude: 0, admin_names: ["浙江省", "杭州市"] },
  { asset_id: 2, longitude: -73.5, latitude: 40.7 },
  { asset_id: 3, longitude: null, latitude: 12 }
], next_cursor: 'next' }, true);
const [a, b, invalid] = grid.children.filter(node => node.classList.contains("tile"));
const aButton = a.children[0];
const state = () => review.state();
const result = {};
let scheduled=[], cancelled=[];
context.window.AIPhotoInfo = {reverseLocation:{schedule(t){scheduled.push(t)},cancel(t){cancelled.push(t)}}};
result.listenerCounts = { pointerover: grid.listeners.pointerover.length, keydown: docListeners.keydown.length };

grid.dispatch('pointerover', { target: a, pointerType: 'mouse' });
const marker = state().hoverMarker;
assert.equal(getElement('map-hover-location').textContent, '浙江省 · 杭州市');
assert.equal(scheduled.length, 1);
assert.equal(scheduled[0].valid(), true);
review.setMap({}); assert.equal(scheduled[0].valid(), false, 'map replacement invalidates the target'); review.setMap(map);
assert.equal(a.getAttribute('title'), null, 'no location tooltip on card');
scheduled[0].update('百度位置暂不可用', false);
assert.equal(getElement('map-hover-location').textContent, '浙江省 · 杭州市；百度位置暂不可用', 'failure preserves local address');
scheduled[0].update('测试长地址', true);
assert.equal(a.getAttribute('title'), null, 'online result does not add a card tooltip');
assert.equal(getElement('map-hover-location').textContent, '测试长地址');

result.mouseA = { coords: marker && marker.lngLat, visible: marker.element.style.display };
aButton.dispatch('pointerover', { relatedTarget: a, pointerType: 'mouse' });
result.sameCardStable = state().hoverMarker === marker;
assert.equal(scheduled.length, 1, 'movement within a card does not restart the dwell');
b.setAttribute('title', '原有提示');
grid.dispatch('pointerover', { target: b, relatedTarget: a, pointerType: 'mouse' });
grid.dispatch('pointerout', { target: a, relatedTarget: b, pointerType: 'mouse' });
result.mouseB = { coords: marker && marker.lngLat, visible: marker.element.style.display };
grid.dispatch('pointerout', { target: b, relatedTarget: null, pointerType: 'mouse' });
result.mouseLeft = marker.element.style.display;
assert.equal(b.getAttribute('title'), '原有提示', 'unrelated title remains untouched');
assert.equal(getElement('map-hover-location').textContent, '');
assert.equal(a.getAttribute('title'), null);
const savedBMap = context.BMap; context.BMap = undefined; review.setMap(null);
const beforeFallback = scheduled.length;
grid.dispatch('pointerover', {target:a, pointerType:'mouse'});
assert.equal(getElement('map-hover-location').textContent, '浙江省 · 杭州市');
assert.equal(scheduled.length, beforeFallback, 'offline fallback never schedules a Baidu request');
grid.dispatch('pointerout', {target:a, pointerType:'mouse'});
context.BMap = savedBMap; review.setMap(map);
assert(cancelled.length >= 2, 'leaving or changing cards cancels pending targets');
context.window.AIPhotoInfo = null;
grid.dispatch('pointerover', { target: invalid, pointerType: 'mouse' });
result.invalidGps = marker.element.style.display;
grid.dispatch('pointerout', { target: invalid, relatedTarget: null, pointerType: 'mouse' });
grid.dispatch('pointerover', { target: a, pointerType: 'mouse' });
docListeners.pointerdown[0]({ pointerType: 'touch' });
result.mouseAfterTouch = marker.element.style.display;

docListeners.keydown[0]({ key: 'Tab' });
grid.dispatch('focusin', { target: aButton });
const focusMarker = state().hoverMarker;
grid.dispatch('focusout', { target: aButton, relatedTarget: aButton });
result.focusWithinCard = state().hoverMarker === focusMarker && marker.element.style.display === 'block';
grid.dispatch('pointerover', { target: b, pointerType: 'mouse' });
result.mousePriority = marker.lngLat;
grid.dispatch('pointerout', { target: b, pointerType: 'mouse' });
result.focusRestored = marker.lngLat;
docListeners.pointerdown[0]({ pointerType: 'touch' });
result.touchCleared = marker.element.style.display;

grid.dispatch('pointerover', { target: a, pointerType: 'mouse' });
review.openAsset(1);
result.viewerCleared = marker.element.style.display;

review.drawGrid({ assets: [{ asset_id: 4, longitude: 100, latitude: -20 }], next_cursor: null }, true);
const memberSource = { getClusterLeaves() { return Promise.resolve([
  { properties: { asset_id: 5 }, geometry: { coordinates: [121.5, 31.2] } },
  { properties: { asset_id: 6 }, geometry: { coordinates: [121.5, 31.2] } }
]); } };
review.setClusterPaging({ id: 8, offset: 0, seq: 2, version: 3 });
review.setSequence(2, 3);
const opened = [];
context.window.AIPhotoInfo = { open(id) { opened.push(id); } };
review.drawGrid({ assets: [{asset_id:5,longitude:121.5,latitude:31.2},{asset_id:6,longitude:121.5,latitude:31.2}], next_cursor:null }, true);
Promise.resolve().then(() => Promise.resolve()).then(() => {
  const [member, sameCoordinateMember] = grid.children.filter(node => node.classList.contains("tile"));
  grid.dispatch('pointerover', { target: member, pointerType: 'mouse' });
  const firstCoordinates = marker.lngLat.slice();
  member.children[0].onclick();
  grid.dispatch('pointerover', { target: sameCoordinateMember, pointerType: 'mouse' });
  result.cluster = { coords: marker.lngLat, firstCoordinates, visible: marker.element.style.display, memberCount: grid.children.filter(node => node.classList.contains("tile")).length };
  sameCoordinateMember.children[0].onclick();
  result.clusterOpened = opened;
  result.singleMarker = state().hoverMarker === marker && markers.filter(value => value === marker).length;
  result.hoverRequests = requests.length;
  result.mapUnchanged = { center: map.center, zoom: map.zoom };
  grid.dispatch('pointerover', { target: member, pointerType: 'mouse' });
  review.fallback(2);
  result.mapErrorCleared = marker.element.style.display;
  review.clearPhotoHover();
  process.stdout.write(JSON.stringify(result));
});
