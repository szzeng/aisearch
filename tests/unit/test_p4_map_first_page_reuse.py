import shutil
import subprocess
from pathlib import Path


def test_map_window_reuses_first_page_and_fetches_continuation():
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
let options, requests=[];
const box={classList:{add(){}},parentNode:{}}, more={};
const scope={bbox:{},selection:null,cluster:null,version:4,baiduRevision:null,total:2};
const ctx={PAGE:48,window:{PhotoWindow:{create(o){options=o;return {reset(){},tiles(){return []}}}}},
 $:id=>id==='grid'?box:more,mapWindow:null,mapPreviewId:null,gridAssets:[],
 validGridScope:()=>true,isTimeOrder:()=>false,
 fetchCellMembers:(...args)=>{requests.push(args);return Promise.resolve({});},
 requestClusterWindow:(...args)=>{requests.push(args);return Promise.resolve({});}};
const source=fs.readFileSync('src/photo_search/web/map.js','utf8');vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf('  function mountMapWindow('),source.indexOf('  function requestCellPage(')),ctx);
(async()=>{
 for (const cluster of [null,{}]) {
  scope.cluster=cluster; requests=[];
  const page={assets:[{asset_id:1}],start_cursor:'a',end_cursor:'a',next_cursor:'a',has_more:true,member_version:4,total:2};
  ctx.mountMapWindow(scope,page);
  const initial=await options.fetchPage({limit:48});
  assert.equal(initial,page);assert.equal(options.validate(initial),true);assert.equal(requests.length,0);
  await options.fetchPage({limit:48,cursor:'a'});assert.equal(requests.length,1);
 }
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
