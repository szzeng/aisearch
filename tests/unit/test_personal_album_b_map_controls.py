"""Exercise the real map display controls with bounded map and API stubs."""
import subprocess


def test_map_sort_and_layer_controls_keep_existing_semantics():
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,{value:'',hidden:false,disabled:false,textContent:'',events:{},addEventListener(n,f){this.events[n]=f},fire(n){return this.events[n].call(this,{target:this})},click(){this.clicked=true}});return nodes.get(id)};
const layers=[], map={setMapType(v){this.type=v},getLayer(){return true},setLayoutProperty(id,_key,v){layers.push([id,v])}};
const context={URLSearchParams,AbortController,console,document:{readyState:'loading',addEventListener(){},getElementById:get},window:{addEventListener(){},AISEARCH_MAP_CONFIG:{layerIds:x=>x==='imagery'?['td-img-layer','td-cia-layer']:['td-vec-layer','td-cva-layer']}},BMAP_NORMAL_MAP:1,BMAP_SATELLITE_MAP:2,BMAP_HYBRID_MAP:3};
let s=fs.readFileSync('src/photo_search/web/map.js','utf8');s=s.replace('  if (document.readyState === "loading")',
 '  globalThis.ui={bindMapDisplayControls,setBaseLayer,setMap(v){map=v},setEngine(v){engineName=v},setRuntime(v){runtimeConfig=v},setMutate(v){mutateSettings=v},setRefresh(v){refreshOrder=v}};\n  if (document.readyState === "loading")');
vm.createContext(context);vm.runInContext(s,context);const ui=context.ui;ui.setMap(map);ui.setEngine('baidu');ui.setRuntime({status:'CONFIGURED'});
let refresh=0,fail=false;ui.setRefresh(()=>refresh++);ui.setMutate((_method,body)=>fail?Promise.reject(Error('fail')):Promise.resolve({default_layer:body.default_layer}));ui.bindMapDisplayControls();
const flush=async()=>{for(let i=0;i<4;i++)await new Promise(setImmediate)};
(async()=>{
 get('map-order').value='capture_time_desc';get('map-order').fire('change');assert.equal(refresh,1);
 get('map-order').fire('change');assert.equal(refresh,1,'same sort does not refresh again');
 get('map-layer').value='hybrid';get('map-layer').fire('change');await flush();assert.equal(map.type,3);
 fail=true;get('map-layer').value='satellite';get('map-layer').fire('change');await flush();assert.equal(get('map-layer').value,'hybrid','failed persistence restores the actual layer');
 ui.setEngine('maplibre');ui.setBaseLayer('imagery');assert.equal(get('map-layer').value,'imagery');assert(layers.some(([id,v])=>id==='td-img-layer'&&v==='visible'));assert(layers.some(([id,v])=>id==='td-vec-layer'&&v==='none'));
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
