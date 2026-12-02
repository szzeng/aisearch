import shutil
import subprocess
from pathlib import Path


def test_object_url_ownership_removal_and_late_results() -> None:
    node = shutil.which("node")
    assert node
    script = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
const observers = [], revoked = []; let next = 0;
class Observer { constructor(fn) { this.fn = fn; observers.push(this); } observe() {} }
const context = { window: {}, document: {documentElement: {}}, MutationObserver: Observer,
  URL: {createObjectURL: () => 'blob:' + ++next, revokeObjectURL: url => revoked.push(url)},
  Map, Array, Number, Math, parseFloat };
vm.runInNewContext(fs.readFileSync('src/photo_search/web/scroll-pager.js', 'utf8'), context);
const a = context.window.PhotoScrollPager.createObjectUrlStore();
const viewer = context.window.PhotoScrollPager.createObjectUrlStore();
const frame = {isConnected: true}, detail = {isConnected: true};
const token = a.token();
assert.equal(a.create(frame, token, {}), 'blob:1');
assert.equal(viewer.create(detail, viewer.token(), {}), 'blob:2');
frame.isConnected = false;
observers[0].fn([{removedNodes:[{isConnected:false,querySelectorAll:()=>[frame]}]}]);
assert.deepEqual(revoked, ['blob:1']);
a.release(frame); assert.deepEqual(revoked, ['blob:1']);
assert.equal(a.create(frame, token, {}), null, 'late response must not create a URL');
const another = {isConnected:true}, stale = a.token();
a.releaseAll();
assert.equal(a.create(another, stale, {}), null, 'reset invalidates in-flight requests');
assert.deepEqual(revoked, ['blob:1'], 'reset must not revoke viewer URL');
viewer.releaseAll(); viewer.releaseAll();
assert.deepEqual(revoked, ['blob:1', 'blob:2']);
const moved = {isConnected:true}; a.create(moved, a.token(), {});
observers[0].fn([{removedNodes:[moved]}]);
assert.deepEqual(revoked, ['blob:1', 'blob:2'], 'a reconnected node keeps its URL');
a.releaseAll(); assert.deepEqual(revoked, ['blob:1', 'blob:2', 'blob:3']);
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_page_fetches_discard_late_blob_responses() -> None:
    node = shutil.which("node")
    assert node
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
(async()=>{
 for(const page of ['app','search']) {
  let finish, created=0, revoked=[];
  const context={window:{},document:{documentElement:{}},Map,Array,Number,Math,parseFloat,
   URL:{createObjectURL:()=>{created++;return 'blob:'+created},revokeObjectURL:u=>revoked.push(u)},
   fetch:()=>new Promise(resolve=>finish=resolve),API:'',state:{thumbnailUrls:null,detailUrls:null}};
  vm.createContext(context);
  vm.runInContext(fs.readFileSync('src/photo_search/web/scroll-pager.js','utf8'),context);
  let source=fs.readFileSync('src/photo_search/web/'+page+'.js','utf8');
  let start=source.indexOf('  function releaseObjectUrls()');
  let end=source.indexOf(page==='app'?'  function clearFrame(frame)':'  // ------------------------------------------------------------------- notices',start);
  vm.runInContext(source.slice(start,end)+';globalThis.run=fetchArtifact;globalThis.reset=releaseObjectUrls;',context);
  let frame={isConnected:true}, request=context.run('/fake',frame,false);
  frame.isConnected=false;
  finish({ok:true,headers:{get:()=>null},blob:async()=>({})});
  assert.equal((await request).cancelled,true,page+' removed owner');
  assert.equal(created,0);
  frame={isConnected:true};request=context.run('/fake',frame,false);context.reset();
  finish({ok:true,headers:{get:()=>null},blob:async()=>({})});
  assert.equal((await request).cancelled,true,page+' reset');
  assert.equal(created,0);
  request=context.run('/fake',frame,false);
  finish({ok:true,headers:{get:()=>null},blob:async()=>({})});
  assert.equal((await request).url,'blob:1');context.reset();assert.deepEqual(revoked,['blob:1']);
 }
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_detail_response_after_navigating_away_is_ignored() -> None:
    node = shutil.which("node")
    assert node
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
let released=0;
const window={scrollTo(){},location:{pathname:'/',search:'',hash:''}};
const document={readyState:'loading',addEventListener(){},querySelectorAll:()=>[],
 createElement:()=>({appendChild(){},setAttribute(){}})};
let code=fs.readFileSync('src/photo_search/web/app.js','utf8');
code=code.replace('  if (document.readyState === "loading")',
 '  globalThis.ui={state,renderDetail,showView,setElements(v){els=v},setup(){request=()=>new Promise(r=>finish=r);drawDetail=()=>drawn++;showBrowseMode=()=>{}}};\n  if (document.readyState === "loading")');
const context={window,document,location:window.location,history:{replaceState(){}},URLSearchParams,URL,console,
 setTimeout,clearTimeout,finish:null,drawn:0};
vm.createContext(context);
// Resolve the deferred request from the same VM environment.
vm.runInContext(code,context);let ui=context.ui;
context.finish=undefined;
vm.runInContext('ui.setup()',context);
ui.setElements({views:{browse:{},detail:{}},navButtons:[],main:{focus(){}},
 detailBody:{textContent:'',appendChild(){}}});
ui.state.detailUrls={releaseAll(){released++}};
ui.state.browse.loaded=true;
ui.renderDetail(1);assert(!ui.state.detailInfoMount);
ui.showView('browse');assert.equal(released,2);
vm.runInContext('finish({body:{}})',context);
setImmediate(()=>{assert.equal(context.drawn,0);});
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
