import shutil
import subprocess
from pathlib import Path


def test_search_history_storage_is_bounded_isolated_and_recovers_from_errors():
    root = Path(__file__).resolve().parents[2]
    node = shutil.which('node')
    assert node
    script = r'''
const fs=require('fs'), vm=require('vm'), assert=require('assert');
const data=new Map(); let failRead=false, failWrite=false;
const localStorage={getItem(k){if(failRead)throw Error('denied');return data.has(k)?data.get(k):null;},setItem(k,v){if(failWrite)throw Error('denied');data.set(k,v);}};
const context={window:{localStorage}, WeakMap, AbortController}; vm.createContext(context);
vm.runInContext(fs.readFileSync('src/photo_search/web/search-history.js','utf8'),context);
const h=context.window.SearchHistory, list=(category)=>Array.from(h.read(category));
for(let i=0;i<25;i++)h.remember('global',' q'+i+' ');
assert.equal(list('global').length,20); assert.equal(list('global')[0],'q24'); assert.equal(list('global')[19],'q5');
h.remember('global','q10'); assert.equal(list('global')[0],'q10'); assert.equal(list('global').filter(x=>x==='q10').length,1);
h.remember('global','  '); assert.equal(list('global').length,20);
h.remember('scope','private'); h.write('global',[]); assert.deepEqual(list('scope'),['private']);
h.remember('place-album','济'); h.remember('place-album','济南','济'); assert.deepEqual(list('place-album'),['济南']);
data.set('aisearch.search-history.v1.bad','{'); assert.deepEqual(list('bad'),[]); assert.deepEqual(list('scope'),['private']);
data.set('aisearch.search-history.v1.malformed',JSON.stringify([' a ','a',42,'', 'x'.repeat(257)])); assert.deepEqual(list('malformed'),['a']);
failWrite=true; h.remember('offline','first'); h.remember('offline','second'); failWrite=false; assert.deepEqual(list('offline'),['second','first']);
failRead=true; h.remember('offline2','works'); failRead=false; assert.deepEqual(list('offline2'),['works']);
'''
    subprocess.run([node, '-e', script], cwd=root, check=True, capture_output=True, text=True, timeout=20)


def test_history_panel_selection_deletion_and_lifecycle():
    root = Path(__file__).resolve().parents[2]
    node = shutil.which('node')
    assert node
    subprocess.run([node, 'tests/unit/search_history_probe.cjs'], cwd=root, check=True, capture_output=True, text=True, timeout=20)


def test_map_legacy_entries_select_and_delete_without_reappearing():
    root = Path(__file__).resolve().parents[2]
    node = shutil.which('node')
    assert node
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const key='aisearch.map-region-search.v1', entries=[{value:{city:'北京市',address:'北京市东城区',location:{lng:116,lat:39}}},{value:{city:'杭州市',location:{lng:120,lat:30}}}];
let data=JSON.stringify(entries), options, instance;
const input={value:'',addEventListener(){}}, control={hidden:true}, notice={textContent:''};
const w={localStorage:{getItem(){return data},setItem(k,v){data=v},removeItem(){data=null}},addEventListener(){},
 SearchHistory:{mount(i,o){options=o;return {close(){}}}}, BMap:{coordType:'WGS84',Point:function(lng,lat){this.lng=lng;this.lat=lat},Autocomplete:function(o){instance=this;this.options=o;this.dispose=()=>{}}},BMAP_COORD_BD09:'BD09'};
const d={readyState:'loading',addEventListener(){},getElementById:id=>({'map-region-query':input,'map-region-search':control,notice})[id]};
let source=fs.readFileSync('src/photo_search/web/map.js','utf8').replace('  openCoordinateChannel();','  globalThis.probe={bindBaiduRegionSearch,setState(m){map=m;mapLifecycle=1;engineName="baidu";}};\n  openCoordinateChannel();');
const c={window:w,document:d,AbortController,URLSearchParams,Map,Set,Promise,Number,Math,JSON,isFinite,setTimeout,clearTimeout,setInterval,clearInterval};vm.createContext(c);vm.runInContext(source,c);
const centers=[], map={centerAndZoom(point,zoom){centers.push([point.lng,point.lat,zoom])}};c.probe.setState(map);c.probe.bindBaiduRegionSearch(1,map);
assert.equal(options.read().length,2);assert.equal(options.detail(options.read()[0]),'北京市东城区');options.select(options.read()[1]);assert.deepEqual(centers,[[120,30,11]]);assert.equal(options.read()[0].label,'杭州市');
options.remove(options.read()[0]);assert.equal(options.read().length,1);assert.equal(JSON.parse(data).length,1);assert.equal(input.value,'杭州市');assert.equal(centers.length,1);
options.clear();assert.equal(options.read().length,0);assert.equal(data,null);
'''
    subprocess.run([node, '-e', script], cwd=root, check=True, capture_output=True, text=True, timeout=20)


def test_place_filter_coalesces_typing_and_waits_for_composition():
    root = Path(__file__).resolve().parents[2]
    node = shutil.which('node')
    assert node
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync('src/photo_search/web/places-albums.js','utf8');
const code=source.slice(source.indexOf('  var timer = null;'),source.indexOf('  window.addEventListener("popstate"'));
let pending, calls=0, entries=['济']; const handlers={};
const name={value:'',addEventListener(n,fn){(handlers[n] ||= []).push(fn)}};
const history={read(){return [...entries]},mount(){},write(category,values){entries=values.slice(0,20)},remember(category,value,replace){entries=[value,...entries.filter(x=>x!==value&&x!==replace)].slice(0,20)}};
const document={activeElement:name}; const window={SearchHistory:history,clearTimeout(){pending=null},setTimeout(fn){pending=fn;return 1}};
const c={name,document,window,loadAlbums(){calls++}};vm.createContext(c);vm.runInContext(code,c);
const fire=n=>(handlers[n]||[]).forEach(fn=>fn()), flush=()=>{const fn=pending;pending=null;if(fn)fn()};
fire('compositionstart');name.value='临';fire('input');flush();assert.equal(calls,0);
name.value='济';fire('compositionend');flush();assert.equal(calls,1);
name.value='济南';fire('input');flush();assert.equal(calls,2);assert.deepEqual(entries,['济南','济']);
name.value='济南市';fire('input');flush();assert.deepEqual(entries,['济南市','济']);
document.activeElement=null;fire('blur');document.activeElement=name; entries=Array.from({length:20},(_,i)=>'旧'+i);
name.value='前';fire('input');flush();assert.equal(entries.length,20);
name.value='旧5';fire('input');flush();assert.equal(entries.length,20);assert.equal(entries[0],'旧5');assert(entries.includes('旧19'),'intermediate input must not evict the oldest committed item');
document.activeElement=null;fire('blur');document.activeElement=name; entries=['甲','乙'];name.value='丙';fire('input');flush();entries=['外部'];
name.value='丙丁';fire('input');flush();assert.deepEqual(entries,['丙丁','外部'],'external edits are not overwritten by an old snapshot');
document.activeElement=null;fire('blur');document.activeElement=name;entries=Array.from({length:20},(_,i)=>'旧'+i);
name.value='前';fire('input');flush();name.value='旧5';fire('input');document.activeElement=null;fire('blur');flush();
assert.equal(entries.length,20);assert.equal(entries[0],'旧5');assert(entries.includes('旧19'));
'''
    subprocess.run([node, '-e', script], cwd=root, check=True, capture_output=True, text=True, timeout=20)


def test_explicit_favorites_scope_is_distinct_from_the_favorites_filter():
    root = Path(__file__).resolve().parents[2]
    node = shutil.which("node")
    assert node
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
let source=fs.readFileSync('src/photo_search/web/search.js','utf8');
source=source.replace('  if (document.readyState === "loading")','  globalThis.probe={state,keywordHistoryCategory};\n  if (document.readyState === "loading")');
const c={window:{addEventListener(){}},document:{readyState:'loading',addEventListener(){}},URLSearchParams,URL,AbortController,console};vm.createContext(c);vm.runInContext(source,c);
const s=c.probe.state.search;assert.equal(c.probe.keywordHistoryCategory(),'global');
s.favoritesOnly=true;assert.equal(c.probe.keywordHistoryCategory(),'global','ordinary filter does not change history class');
s.historyFavoritesScope=true;assert.equal(c.probe.keywordHistoryCategory(),'scope');
s.favoritesOnly=false;assert.equal(c.probe.keywordHistoryCategory(),'global');
s.selectedScope={kind:'person',person_id:1};assert.equal(c.probe.keywordHistoryCategory(),'scope');
"""
    subprocess.run([node, "-e", script], cwd=root, check=True, capture_output=True, text=True, timeout=20)
