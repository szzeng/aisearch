from __future__ import annotations

import subprocess


def test_delayed_map_initialization_survives_sort_change():
    result = subprocess.run(["node", "tests/unit/fixtures/p4_map_init_race_probe.js"],
                            capture_output=True, text=True, encoding="utf-8", check=True)
    assert result.stdout == "ok"


def test_failed_startup_preferences_recover_once_without_overwriting_corruption():
    import subprocess

    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
async function run(status,writeOK){
 let writes=[],started=0,fallbacks=0;const nodes={};
 const el=id=>nodes[id] ||= {textContent:'',addEventListener(){},parentNode:{addEventListener(){}}};
 const c={URLSearchParams,AbortController,Promise,Number,Math,document:{readyState:'loading',cookie:'ps_csrf=fake',addEventListener(){},getElementById:el},
  window:{addEventListener(){},AISEARCH_MAP_ENGINE:{preferences:async()=>{let e=Error('failed');e.status=status;throw e}}},
  fetch:async(url,options)=>{writes.push({url,options});return {ok:writeOK,json:async()=>({engine:'baidu',views:{}})}}};
 let src=fs.readFileSync('src/photo_search/web/map.js','utf8').replace('  if (document.readyState === "loading")',
  '  bindMapCurrentLocationButton=function(){};bindPhotoHover=function(){};probePageCapabilities=function(){};bindMapDisplayControls=function(){};connectSettingsUi=function(){};init=globalThis.start;fallback=globalThis.fail;globalThis.probe={startMap};\n  if (document.readyState === "loading")');
 c.start=()=>started++;c.fail=()=>fallbacks++;vm.createContext(c);vm.runInContext(src,c);c.probe.startMap();
 for(let i=0;i<8;i++)await new Promise(setImmediate);return {writes,started,fallbacks,notice:el('notice').textContent};
}
(async()=>{let recovered=await run(503,true);assert.equal(recovered.writes.length,1);assert.deepEqual(JSON.parse(recovered.writes[0].options.body),{engine:'baidu'});assert.equal(recovered.started,1);assert.equal(recovered.fallbacks,0);
 let unavailable=await run(503,false);assert.equal(unavailable.writes.length,1);assert.equal(unavailable.started,0);assert.equal(unavailable.fallbacks,1);assert.match(unavailable.notice,/照片列表仍可用/);
 let corrupt=await run(500,true);assert.equal(corrupt.writes.length,0);assert.equal(corrupt.started,0);assert.equal(corrupt.fallbacks,1);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True, timeout=10)
