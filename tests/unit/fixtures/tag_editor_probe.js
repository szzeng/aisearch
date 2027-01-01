const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = {}; this.open = false; this.hidden = false; this.value = ''; this.textContent = ''; }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.append(node); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute() {}
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  fire(name) { (this.listeners[name] || []).forEach(fn => fn({preventDefault(){}})); }
  click() { this.fire('click'); }
  showModal() { this.open = true; }
  close() { this.open = false; this.fire('close'); }
  remove() { this.removed = true; }
}
const body = new Element('body'), events = [], calls = [];
let pending = null, fail = false, confirms = [], referenceFailure = false;
const referenceVersion = 'a'.repeat(64);
const system = {tag_id: 2, kind:'SYSTEM', name:'海边', active:true, pinned:false, member_version:4};
const personal = {tag_id: 3, kind:'PERSONAL', name:'旅行', active:true, pinned:false, member_version:5};
const document = {body, cookie:'ps_csrf=token', createElement: tag => new Element(tag)};
const window = {confirm:message=>(confirms.push(message),true), prompt:()=> '新名称', alert:s=>events.push(s), crypto:{randomUUID:()=> 'request-1'}, dispatchEvent:e=>events.push(e.detail)};
class CustomEvent { constructor(type, options) { this.type=type; this.detail=options.detail; } }
function response(value) { return {ok:true, json:async()=>value}; }
function fetch(url, opts) { calls.push({url, opts}); if (opts.method === 'POST') return Promise.resolve(fail ? {ok:false,status:409} : response({tag_id:2,member_version:5})); if (url.includes('/references?')) return Promise.resolve(referenceFailure ? {ok:false,status:503} : response({count:2,names:['旅行','海边'],reference_version:referenceVersion})); if (pending) return new Promise(resolve => { pending.resolve=resolve; }); return Promise.resolve(response({library_id:'lib',items:[system,personal],next_after:10})); }
vm.runInNewContext(fs.readFileSync('src/photo_search/web/tag-editor.js','utf8'), {window,document,fetch,CustomEvent,setTimeout,clearTimeout,console});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const find=(root,text)=>{ if(root.textContent===text) return root; for(const c of root.children || []) { const found=find(c,text); if(found) return found; } };
(async()=>{
  assert.equal(window.PhotoTags.edit(Array.from({length:101},(_,i)=>i+1), {}), null);
  let current = true;
  const dialog=window.PhotoTags.edit([1,1,2],{libraryId:'lib',isCurrent:()=>current}); await tick();
  assert(find(dialog,'加载更多')); assert.equal(find(dialog,'加载更多').hidden,false);
  find(dialog,'排除').click(); await tick(); await tick();
  const write=calls.find(c=>c.opts.method==='POST'); const payload=JSON.parse(write.opts.body);
  assert.deepEqual(Array.from(payload.asset_ids),[1,2]); assert.equal(payload.action,'EXCLUDE'); assert.equal(payload.expected_version,4); assert.equal(write.opts.headers['X-CSRF-Token'],'token');
  assert.equal(events.at(-1).libraryId,'lib'); assert.equal(events.at(-1).action,'EXCLUDE');
  assert.equal(dialog.open,false);
  fail=true; const conflict=window.PhotoTags.edit([1],{libraryId:'lib'}); await tick(); find(conflict,'恢复自动').click(); await tick(); await tick(); assert(find(conflict,'标签或照片状态已变化，请重新读取后再试。'));
  find(conflict,'恢复自动').click(); await tick(); await tick(); const retries=calls.filter(c=>c.opts.method==='POST' && JSON.parse(c.opts.body).action==='RESTORE'); assert.equal(JSON.parse(retries[0].opts.body).request_id,JSON.parse(retries[1].opts.body).request_id);
  conflict.close(); pending={}; const stale=window.PhotoTags.edit([1],{isCurrent:()=>current}); current=false; pending.resolve(response({library_id:'lib',items:[system],next_after:null})); await tick(); assert(!find(stale,'海边 · 系统主题'));
  pending=null; fail=false; current=true; const create=window.PhotoTags.edit([9],{libraryId:'lib'}); await tick(); find(create,'新建个人标签').click(); await tick(); await tick(); assert(find(create,'标签已新建，确认后可加入所选照片。')); assert(create.open); find(create,'加入').click(); await tick(); await tick(); assert.equal(create.open,false);
  const manage=window.PhotoTags.manage('lib'); await tick(); find(manage,'置顶').click(); await tick(); await tick(); assert.equal(events.at(-1).assetIds.length,0);
  assert(calls.some(c=>c.url.includes('inactive=false'))); assert(find(manage,'停用会保留已有照片关联，可以随时恢复。'));
  find(manage,'停用').click(); await tick(); await tick();
  assert(calls.some(c=>c.url.includes('/3/references?library_id=lib')));
  const deactivation=JSON.parse(calls.filter(c=>c.url.endsWith('/update')).at(-1).opts.body);
  assert.equal(deactivation.active,false); assert.equal(deactivation.reference_version,referenceVersion);
  assert(confirms.at(-1).includes('2 个智能合集') && confirms.at(-1).includes('旅行'));
  referenceFailure=true; const unsafe=window.PhotoTags.manage('lib'); await tick();
  const writesBefore=calls.filter(c=>c.opts.method==='POST').length; find(unsafe,'停用').click(); await tick(); await tick();
  assert.equal(calls.filter(c=>c.opts.method==='POST').length,writesBefore,'reference lookup failure must not deactivate');
  assert(find(unsafe,'操作未完成，请检查当前图库后重试。')); unsafe.close(); referenceFailure=false;
  const status = new Element('p');
  for (const [item, expected] of [[system,'EXCLUDE'], [{...system,decision:'EXCLUDE'},'RESTORE'], [personal,'RESTORE']]) {
    const control = window.PhotoTags.correction(item, 25, 'lib', ()=>true, status, ()=>true);
    control.click(); control.click(); await tick();
    const body = JSON.parse(calls.at(-1).opts.body);
    assert.equal(body.action, expected); assert.equal(body.expected_version, item.member_version);
    assert.deepEqual(body.asset_ids, [25]); assert.equal(events.at(-1).action, expected);
  }
  assert.equal(calls.filter(c=>c.opts.body && JSON.parse(c.opts.body).asset_ids?.[0]===25).length, 3);
  const search = window.PhotoTags.edit([22], {libraryId:'lib'}); await tick();
  const input = search.children[2].children[0];
  input.value = '海'; input.fire('input');
  assert(!find(search,'海边 · 系统主题'), 'outdated results must disappear before debounce');
  search.close();
  const late = window.PhotoTags.edit([30], {libraryId:'lib',isCurrent:()=>current});
  await tick();
  find(late,'排除').click();
  current=false;
  await tick();
  assert.equal(events.at(-1).stale, true, 'late result must not reset another selection');
  console.log('tag editor probe passed');
})().catch(e=>{ console.error(e); process.exitCode=1; });
