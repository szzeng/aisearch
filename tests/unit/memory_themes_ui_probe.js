const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.events = {}; this.open = false; this.hidden = false; this.text = ''; }
  set textContent(v) { this.text = v; this.children = []; } get textContent() { return this.text; }
  appendChild(v) { this.children.push(v); return v; } replaceChildren() { this.children = []; this.text = ''; }
  addEventListener(n, f) { this.events[n] = f; } setAttribute() {} querySelector(selector) {
    if (selector === "button") return this.children.find(x => x.tag === "button") || null;
    const match = selector.match(/data-asset-id="(\d+)"/);
    if (match) { const find = node => node.dataset.assetId === match[1] ? node : node.children.map(find).find(Boolean); const card = find(this); return card ? (selector.endsWith(" button") ? card.querySelector("button") : card) : null; }
    return null;
  }
}
let enabled = '1', observer, tagChanged, opened;
const document = {createElement:t => new Element(t), documentElement:{getAttribute:() => enabled}};
const window = {addEventListener(n, f) { if(n === 'photo-tags-changed') tagChanged = f; }, AIPhotoInfo:{open(id, opts) { opened = {id,opts}; return {}; }, navigateToDetails() {}}};
const MutationObserver = class {constructor(f){observer=f;} observe(){}}; window.MutationObserver = MutationObserver;
const context = {document,window,AbortController,MutationObserver,console};
vm.runInNewContext(fs.readFileSync('src/photo_search/web/memories.js','utf8'),context);
const fold = new Element('details'), content = new Element('div');
const panel = window.PhotoMemoriesUI.themePanel(fold,content), pending = [], calls = [];
function request(path, opts) { calls.push({path,opts}); return new Promise(resolve => pending.push(resolve)); }
const flush = async () => { for(let i=0;i<8;i++) await Promise.resolve(); };
const result = name => ({body:{library_id:'L',items:[{tag_id:1,name,assets:[{asset_id:7,year:2020,thumbnail_url:'/api/v1/storage/library-retention/assets/7/cached-thumbnail'}]}]}});
(async()=>{
 let valid=true; panel.start(request,'/memories/themes',()=>valid); assert.equal(calls.length,0); assert.equal(fold.hidden,false);
 fold.open=true; fold.events.toggle(); assert.equal(calls.length,1); const old=pending.shift();
 fold.open=false; fold.events.toggle(); assert.equal(calls[0].opts.signal.aborted,true); old(result('旧')); await flush(); assert.equal(content.children.length,0);
 fold.open=true; fold.events.toggle(); pending.shift()(result('海边')); await flush();
 const group=content.children[1], button=group.children[1].children[0].children[0]; assert.equal(button.children[0].src,'/api/v1/storage/library-retention/assets/7/cached-thumbnail');
 button.events.click(); assert.equal(opened.id,'7'); assert.equal(opened.opts.returnFocus('7'),button);
 tagChanged(); assert.equal(fold.open,false); assert.equal(content.children.length,0);
 const app = fs.readFileSync('src/photo_search/web/app.js','utf8');
 const navigationFactory = vm.runInNewContext('(' + app.slice(
   app.indexOf('  function loadedViewerNavigation('),
   app.indexOf('  // Collection grids already own')
 ) + ')', context);
 panel.start(request,'/memories/themes',()=>true,navigationFactory);
 fold.open=true; fold.events.toggle();
 const two = result('海边');
 two.body.items[0].assets.push({asset_id:8,year:2019,thumbnail_url:'/api/v1/assets/8/thumbnail'});
 pending.shift()(two); await flush();
 const second = content.querySelector('[data-asset-id="8"] button');
 assert.equal(second.children[0].src,undefined,'reject non-cache URL');
 content.querySelector('[data-asset-id="7"] button').events.click();
 let selected = [];
 const handle = {dialog:{open:true},setPosition(){},setNavigationEnabled(){},setAsset(id){selected.push(id);}};
 opened.opts.onAssetChange(7,handle);
 await opened.opts.navigation.next();
 assert.deepEqual(selected,[8]);
 opened.opts.onAssetChange(8,handle);
 assert.equal(opened.opts.returnFocus(8),second);
 tagChanged();
 opened.opts.navigation.previous();
 assert.deepEqual(selected,[8],'stale viewer cannot navigate');
 assert.equal(opened.opts.returnFocus(8),null);
 fold.open=true; fold.events.toggle(); const delayed=pending.shift(); enabled='0'; observer(); assert.equal(fold.hidden,true); delayed(result('错库')); await flush(); assert.equal(content.children.length,0);
 enabled='1'; observer(); assert.equal(fold.hidden,false); fold.open=true; fold.events.toggle(); const gone=pending.shift(); valid=false; panel.reset(); gone(result('离开')); await flush(); assert.equal(content.children.length,0);
 panel.start(request,'/memories/events/e/themes',()=>true); fold.open=true; fold.events.toggle(); pending.shift()({body:{event_id:'e',items:[{name:'花'}],suggested_cover:{asset_id:8,thumbnail_url:'/api/v1/storage/library-retention/assets/8/cached-thumbnail'}}}); await flush();
 assert.match(content.children[0].textContent,/花/); assert.match(content.children[1].textContent,/仅供参考/); assert.equal(content.children[2].children[0].children[0].children[0].src,'/api/v1/storage/library-retention/assets/8/cached-thumbnail');
 assert.ok(calls.every(call=>!call.opts.method)); panel.reset(); assert.equal(fold.hidden,true);
})().catch(e=>{console.error(e);process.exitCode=1});
