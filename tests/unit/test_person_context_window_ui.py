"""Bounded person window handoff preserves scope and rejects wrong identity."""
import shutil
import subprocess


def test_person_context_window_save_and_restore():
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const file=fs.readFileSync('src/photo_search/web/persons-albums.js','utf8');
const code=file.slice(file.indexOf('  function readContextPersonWindow('),file.indexOf('  function previewPosition('));
let data={},calls=[],history={state:{},replaceState(v){this.state=v}};
const sessionStorage={setItem:(k,v)=>data[k]=v,getItem:k=>data[k]||null,removeItem:k=>delete data[k]};
const savedWindow={entries:[{assets:[{asset_id:9}]}]};
let scrolled=false;
const target={scrollIntoView(){scrolled=true}};
const owner={serialize(fn){assert.equal(fn({searchHit:{asset_id:9}}).asset_id,9);return savedWindow},viewerFocusTarget:id=>id==='9'?target:null,dispose(){}};
const state={person:{person_id:2},searching:true,coverMode:false,photoWindow:owner,searchBody:{text:'test'},personSearchOrder:'rank',personSearchPage:{search_session_id:'session',catalog_filter_revision:4,query:'test'},albumViewSeq:1,photoSeq:3,photoListSeq:1};
const controls={'photo-query':{value:'test'},'timeline':{},'photos':{replaceChildren(){}},'photo-note':{}};
const context={state,contextReturnEpoch:0,window:{history,sessionStorage,location:{href:'/persons'}},$:id=>controls[id],requestId:()=> 'id',Number,String,JSON,Object,Promise,
  loadPersonSearchWindow:async(page,seq,pid,order,window)=>{calls.push({page,seq,pid,order,window});state.photoWindow=owner},loadCoverWindow:async()=>{},albumHeading(){}};
vm.runInNewContext(code,context);
assert.equal(context.saveContextPersonWindow(owner,9),true);
assert.equal(context.readContextPersonWindow(3),null);
const saved=context.readContextPersonWindow(2);assert.equal(saved.assetId,'9');assert.equal(saved.page.search_session_id,'session');
context.restoreContextPersonWindow(saved).then(()=>{assert.equal(calls.length,1);assert.equal(calls[0].pid,2);assert.equal(calls[0].window,saved.window);assert.equal(scrolled,true);
 delete data[history.state.__contextPersonWindow.key];assert.equal(context.readContextPersonWindow(2).mode,'invalid');
 const badKey='aisearch.person-context-window.wrong';history.state.__contextPersonWindow={key:badKey,personId:2};
 data[badKey]=JSON.stringify({personId:3,window:savedWindow});assert.equal(context.readContextPersonWindow(2).mode,'invalid');
 sessionStorage.setItem=()=>{throw Error('storage unavailable')};
 assert.equal(context.saveContextPersonWindow(owner,9),false,'storage failures do not claim a saved context');
}).catch(e=>{console.error(e);process.exitCode=1});
"""
    node = shutil.which("node")
    assert node
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
