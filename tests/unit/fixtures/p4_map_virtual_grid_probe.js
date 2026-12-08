const fs = require('fs');
const vm = require('vm');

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
  focus(options) { context.document.activeElement = this; this.focusOptions = options; }
  get isConnected() { return this === section || Boolean(this.parentNode && this.parentNode.isConnected); }
  get nextSibling() { if (!this.parentNode) return null; return this.parentNode.children[this.parentNode.children.indexOf(this) + 1] || null; }
  getBoundingClientRect() { return {top: 0, bottom: 600, height: 200}; }
  get clientWidth() { return 600; }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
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
  window: { innerHeight: 600, addEventListener() {}, AIPhotoTime: {format: value => String(value || "")}, getComputedStyle(node) { return node === grid ? {gridTemplateColumns: "200px 200px 200px", rowGap: "8px"} : {overflowY: "auto"}; } },
  BMap: { Point: class { constructor(lng,lat){this.lng=lng;this.lat=lat;} }, Marker: class {
    constructor(point) { this.lngLat=[point.lng,point.lat]; this.element={style:{display:"none"}}; markers.push(this); }
    setPosition(point) { this.lngLat=[point.lng,point.lat]; }
    show() { this.element.style.display="block"; }
    hide() { this.element.style.display="none"; }
  } },
  fetch(url) { requests.push(url); return Promise.reject(new Error('unexpected fetch')); },
  setTimeout, clearTimeout, location: { href: '', search: '' },
  globalThis: null
};
context.globalThis = context;
context.AbortController = AbortController; vm.createContext(context);
let source = fs.readFileSync('src/photo_search/web/map.js', 'utf8');
source = source.slice(0, source.lastIndexOf('})();')) +
  ';globalThis.hoverReview={drawGrid,renderGrid,moveGridFocus,state(){return {gridAssets,gridNodes};}};' + source.slice(source.lastIndexOf('})();'));
vm.runInContext(source, context);
const review = context.hoverReview;
let scroll = 0;
Object.defineProperty(section, 'scrollTop', {get(){return scroll;},set(value){scroll = value;}});
grid.getBoundingClientRect = () => ({ top: -scroll, bottom: 100000, height: 100000 });
section.getBoundingClientRect = () => ({top: 0, bottom: 600, height: 600});
const rows = [];
for (let page = 0; page < 50; page++) {
  review.drawGrid({assets: Array.from({length:48}, (_, i) => ({asset_id:page*48+i+1, longitude:0, latitude:0})), next_cursor:'next'}, page === 0);
  if ([9,24,49].includes(page)) rows.push({page:page+1, tiles:grid.children.filter(n=>n.classList.contains('tile')).length});
}
const assetCount = review.state().gridAssets.length;
const initial = review.state().gridNodes.get(0);
context.document.activeElement = initial.children[0];
scroll = 166400; review.renderGrid();
const bottom = grid.children.filter(n => n.classList.contains("tile")).map(n => Number(n.dataset.assetId) - 1);
const focusMigrated = context.document.activeElement === grid && grid.focusOptions.preventScroll === true;
const removed = !initial.parentNode && !Array.from(review.state().gridNodes.values()).includes(initial);
scroll = 0; review.renderGrid();
const top = grid.children.filter(n => n.classList.contains("tile")).map(n => Number(n.dataset.assetId) - 1);
const high = Math.max(...review.state().gridNodes.keys());
const oldLast = review.state().gridNodes.get(high);
let preventedForward = false;
review.moveGridFocus({key:'Tab', shiftKey:false, target:oldLast.children[0], preventDefault(){preventedForward=true;}});
const forwardId = context.document.activeElement.parentNode.dataset.assetId;
const low = Math.min(...review.state().gridNodes.keys());
const oldFirst = review.state().gridNodes.get(low);
let preventedBackward = false;
review.moveGridFocus({key:'Tab', shiftKey:true, target:oldFirst.children[0], preventDefault(){preventedBackward=true;}});
const backwardId = context.document.activeElement.parentNode.dataset.assetId;
console.log(JSON.stringify({rows, removed, focusMigrated, bottom, top, forward: {prevented:preventedForward, from:high+1, to:Number(forwardId)}, backward:{prevented:preventedBackward, from:low+1,to:Number(backwardId)}, count:assetCount}));
