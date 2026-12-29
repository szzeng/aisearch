"""Folder navigation keeps late directory results out of a newer scope."""
import shutil
import subprocess
from pathlib import Path


def test_folder_late_response_is_discarded():
    node = shutil.which("node")
    assert node
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const app=fs.readFileSync('src/photo_search/web/app.js','utf8');
const code=app.slice(app.indexOf('  function folderScope()'),app.indexOf('  function showBrowseMode('));
function element(){return {children:[],hidden:false,textContent:'',disabled:false,appendChild(v){this.children.push(v)},replaceChildren(){this.children=[]},addEventListener(n,f){this[n]=f}}}
const ids={}; for(const id of ['browse-folder-children','browse-folder-status','browse-folder-more','browse-folder-path','browse-folder-up']) ids[id]=element();
let calls=[];
const state={browse:{sourceId:'1',mode:'folder',folder:{path:'old',cursor:null,generation:0},},sources:[]};
const context={state,els:{browseSource:{}},window:{},document:{getElementById:id=>ids[id],createElement:element},URLSearchParams,Promise,Number,String,Boolean,describe:()=>'',request:url=>new Promise(resolve=>calls.push({url,resolve})),showBrowseMode(){}};
vm.runInNewContext(code,context); context.renderFolders(false);
state.browse.folder.path='new'; context.renderFolders(false);
calls[1].resolve({body:{folders:[{name:'new child',path:'new\\child'}]}});
Promise.resolve().then(()=>{calls[0].resolve({body:{folders:[{name:'old child',path:'old\\child'}]}});return Promise.resolve()}).then(()=>{
 assert.equal(ids['browse-folder-children'].children.length,1);
 assert.match(ids['browse-folder-children'].children[0].textContent,/new child/);
 assert.match(calls[1].url,/path=new/);
}).catch(error=>{console.error(error);process.exitCode=1});
"""
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_context_handoff_opens_scope_and_switches_with_original_time():
    node = shutil.which("node")
    assert node
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const app=fs.readFileSync('src/photo_search/web/app.js','utf8');
const code=app.slice(app.indexOf('  function leaveContextBrowse()'),app.indexOf('  function showBrowseMode('));
let calls=[],buttons=['30m','2h','day'].map(k=>({dataset:{contextRange:k}}));
const nodes={'context-browse-toolbar':{hidden:true,querySelectorAll:()=>buttons},'context-browse-range':{},'context-browse-return':{},'browse-media-type':{value:'all'}};
const intent={kind:'30m',assetId:'42',handoffToken:'abc',issuedAt:Date.now(),returnUrl:'/search',capture_time:'2024-02-29T23:50:00',capture_from:'2024-02-29T23:20:00',capture_to_exclusive:'2024-03-01T00:20:00'};
let stored; const storage={getItem:()=>JSON.stringify(intent),setItem:(k,v)=>{stored=JSON.parse(v)}};
const mount={locateScope:(scope,id)=>calls.push({scope,id})};
const state={browse:{timelineMount:mount,folder:{path:'',recursive:false},mode:'timeline'}};
const history={state:{},length:2,back(){},replaceState(value){this.state=value;stored=value.contextBrowseIntent}};
const context={state,els:{browseSource:{}},window:{sessionStorage:storage,history,location:{href:'https://example.test/?context_browse=1&context_token=abc',origin:'https://example.test'},AIPhotoInfo:{contextBounds:(time,kind)=>{assert.equal(time,intent.capture_time);return {capture_from:'2024-02-29T21:50:00',capture_to_exclusive:'2024-03-01T01:50:00'}}}},location:{search:'?context_browse=1&context_token=abc'},document:{referrer:'https://example.test/search',getElementById:id=>nodes[id]},URL,Date,Object,URLSearchParams,JSON,String,Number,Boolean,showView(){state.currentView="browse"}};
vm.runInNewContext(code,context); context.consumeContextBrowse();
assert.equal(nodes['context-browse-return'].textContent,'返回搜索结果');
assert.equal(context.contextBackLabel('/persons?person=3'),'返回人物相册');
assert.equal(context.contextBackLabel('/places?album_key=123'),'返回地点相册');
assert.equal(context.contextBackLabel('/?view=memories-all'),'返回回忆的全部照片');
assert.equal(context.contextBackLabel('/?view=memories&section=events'),'返回精彩事件');
assert.equal(context.contextBackLabel('/?view=photo-smart-collection'),'返回智能合集');
assert.equal(context.contextBackLabel('https://external.test/search'),'返回原浏览页面');
assert.equal(context.contextBackLabel('/unknown'),'返回原浏览页面');
assert.equal(calls.length,1);assert.equal(calls[0].id,'42');assert.equal(calls[0].scope.kind,'all');
assert.equal(context.formatContextTime('2026-11-09T00:00:00.000'),'2026-11-09 00:00:00');
assert.match(nodes['context-browse-range'].textContent,/2024-02-29 23:20:00 至 2024-03-01 00:20:00/);
buttons[1].onclick();assert.equal(calls.length,2);assert.equal(calls[1].scope.capture_from,'2024-02-29T21:50:00');
assert.match(nodes['context-browse-range'].textContent,/2024-02-29 21:50:00 至 2024-03-01 01:50:00/);
state.browse.sourceId='9';nodes['browse-media-type'].value='photo';context.saveContextBrowse();
assert.equal(stored.activeSourceId,'9');assert.equal(stored.mediaType,'photo');
storage.getItem=()=>JSON.stringify({...intent,assetId:'99',handoffToken:'new'});
state.browse.contextIntent=null;context.consumeContextBrowse();
assert.equal(calls.at(-1).id,'42','a later handoff cannot overwrite the previous history entry');
"""
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_context_exit_and_history_guard():
    node = shutil.which("node")
    assert node
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const app=fs.readFileSync('src/photo_search/web/app.js','utf8');
const code=app.slice(app.indexOf('  function leaveContextBrowse()'),app.indexOf('  function consumeContextBrowse()'));
const toolbar={hidden:false}; let saves=0;
const state={browse:{contextIntent:{kind:'30m'},captureFrom:'x',captureTo:'y',folder:{generation:3}}};
const history={length:1,state:{},replaceState(v){this.state=v;saves++}};
const context={state,document:{referrer:'https://example.test/search?q=x',getElementById:()=>toolbar},window:{history,location:{origin:'https://example.test',href:'https://example.test/?context_browse=1'}},URL,Date,Number,Object};
vm.runInNewContext(code,context);
const intent={handoffToken:'abc',issuedAt:Date.now(),returnUrl:'/search?q=x'};
assert.equal(context.validContextBack(intent),false); history.length=2;
assert.equal(context.validContextBack(intent),true);assert.equal(history.state.contextBrowseToken,'abc');
assert.equal(context.validContextBack({...intent,handoffToken:'other',returnUrl:'/places'}),false);
context.leaveContextBrowse(); assert.equal(toolbar.hidden,true);assert.equal(state.browse.contextIntent,null);
assert.equal(state.browse.folder.generation,4);assert.equal(state.browse.captureFrom,'');
assert.equal(history.state.contextBrowseClosed,true);assert.equal(context.validContextBack(intent),false);
"""
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_home_origin_restores_the_last_viewed_asset_in_its_folder():
    node = shutil.which('node')
    assert node
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const app=fs.readFileSync('src/photo_search/web/app.js','utf8');
const code=app.slice(app.indexOf('  function restoreHomeContextOrigin()'),app.indexOf('  function restoreBrowsePosition()'));
const calls=[],snapshot={assetId:'77',mode:'folder',folder:{path:'旅行',recursive:false}};
const state={browse:{mode:'timeline',contextStarting:false,timelineMount:{locateScope:(scope,id)=>calls.push({scope,id})}}};
const context={state,window:{history:{state:{contextHomeOrigin:snapshot}}},
 restoreBrowseReturn:(id,saved)=>{assert.equal(id,'77');assert.equal(saved,snapshot);state.browse.mode='folder';return true},
 showView(){},showBrowseMode(){},folderScope:()=>({kind:'source',source_id:1,directory_path:'旅行'}),restoreBrowsePosition(){},JSON,Number};
vm.runInNewContext(code,context);assert.equal(context.restoreHomeContextOrigin(),true);
assert.equal(calls.length,1);assert.equal(calls[0].id,'77');assert.equal(calls[0].scope.directory_path,'旅行');
assert.equal(state.browse.contextStarting,false);
"""
    result = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=10)
    assert result.returncode == 0, result.stderr


def test_source_options_follow_active_scope_and_keep_missing_source_visible():
    node = shutil.which("node")
    assert node is not None
    script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const app=fs.readFileSync("src/photo_search/web/app.js","utf8");
const code=app.slice(app.indexOf("  function renderSourceOptions()"),app.indexOf("  function updateSearchScopeAction()"));
const select={value:"",children:[],set textContent(v){this.children=[]},appendChild(v){this.children.push(v)}};
const status={textContent:""};
const state={browse:{sourceId:"9",mode:"folder"},sourcesLoaded:true,sourceLoadFailed:false,sources:[{source_id:9,display_name:"Nine"}]};
const ctx={state,els:{browseSource:select},document:{getElementById:()=>status},element:(_tag,_class,label)=>({textContent:label}),safeText:String,updateBrowseScope(){}};
vm.runInNewContext(code,ctx);ctx.renderSourceOptions();
assert.equal(select.value,"9"); assert.equal(select.children[1].textContent,"Nine · #9");
state.sources=[];ctx.renderSourceOptions();assert.equal(select.value,"9");
assert.match(select.children[1].textContent,/不可用/);assert.match(status.textContent,/不可用/);
state.browse.sourceId="";ctx.renderSourceOptions();assert.equal(select.value,"");
'''
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
