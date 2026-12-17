from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def test_region_search_uses_global_autocomplete_with_lifecycle_and_coordinate_guards() -> None:
    node = shutil.which("node")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    script = r"""
(async()=>{
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const elements={'map-region-query':{},'map-region-search':{hidden:true},notice:{textContent:''}};
const instances=[];
const w={BMap:{coordType:'WGS84',Autocomplete:function(options){this.options=options;this.disposed=0;this.dispose=()=>this.disposed++;instances.push(this);},Point:function(lng,lat){this.lng=lng;this.lat=lat;}},BMAP_COORD_BD09:'BD09',addEventListener(){}};
let source=fs.readFileSync('src/photo_search/web/map.js','utf8');
source=source.replace('  openCoordinateChannel();','  globalThis.probe={bindBaiduRegionSearch,disposeRegionSearch,resolveCurrentDeviceCenter,setState(m,g,n){map=m;mapLifecycle=g;engineName=n;},getInstance(){return regionAutocomplete;}};\n  openCoordinateChannel();');
const c={window:w,document:{readyState:'loading',addEventListener(){},getElementById:id=>elements[id]},URLSearchParams,Map,Set,Promise,Number,Math,JSON,AbortController,isFinite,setTimeout,clearTimeout,setInterval,clearInterval,
  fetch(){throw Error('unexpected network request')}};
vm.createContext(c);vm.runInContext(source,c);
function createMap(){return {centers:[],modes:[],centerAndZoom(point,zoom){this.centers.push([point.lng,point.lat,zoom]);this.modes.push(w.BMap.coordType);}};}
function confirm(instance,value){instance.options.onConfirm({item:{value}});}
function confirmDirect(instance,value){instance.options.onConfirm({index:0,value});}
const first=createMap();c.probe.setState(first,4,'baidu');c.probe.bindBaiduRegionSearch(4,first);c.probe.bindBaiduRegionSearch(4,first);
assert.equal(instances.length,1,'one autocomplete per map lifecycle');
assert.equal(instances[0].options.input,elements['map-region-query']);
assert(!Object.prototype.hasOwnProperty.call(instances[0].options,'location'),'search remains nationwide');
assert.equal(elements['map-region-search'].hidden,false);
confirm(instances[0],{location:null});assert.equal(first.centers.length,0);assert.match(elements.notice.textContent,/更具体/);
confirm(instances[0],{location:{lng:NaN,lat:39}});assert.equal(first.centers.length,0);
confirm(instances[0],{location:{lng:181,lat:39}});assert.equal(first.centers.length,0);
confirm(instances[0],{location:{lng:116.4,lat:39.9},province:'北京市'});assert.deepEqual(first.centers.pop(),[116.4,39.9,7]);assert.equal(first.modes.pop(),'BD09');assert.equal(w.BMap.coordType,'WGS84');
confirm(instances[0],{location:{lng:120.2,lat:30.3},province:'浙江省',city:'杭州市'});assert.deepEqual(first.centers.pop(),[120.2,30.3,11]);
confirm(instances[0],{location:{lng:120.1,lat:30.2},district:'西湖区'});assert.deepEqual(first.centers.pop(),[120.1,30.2,13]);
confirm(instances[0],{location:{lng:120.15,lat:30.25},street:'某路'});assert.deepEqual(first.centers.pop(),[120.15,30.25,16]);
confirmDirect(instances[0],{location:{lng:114.3,lat:30.6},city:'武汉市'});assert.deepEqual(first.centers.pop(),[114.3,30.6,11]);
confirm(instances[0],{location:{lng:-118.2,lat:34.0},country:'美国',province:'加利福尼亚州',city:'洛杉矶市'});assert.deepEqual(first.centers.pop(),[-118.2,34.0,11]);assert.equal(first.modes.pop(),'WGS84');
const second=createMap();c.probe.setState(second,5,'baidu');c.probe.bindBaiduRegionSearch(5,second);
assert.equal(instances.length,2);assert.equal(instances[0].disposed,1);
confirm(instances[0],{location:{lng:1,lat:1},city:'旧回调'});assert.equal(second.centers.length,0,'old callbacks cannot move the new map');
confirm(instances[1],{location:{lng:121.5,lat:31.2},city:'上海市'});assert.deepEqual(second.centers.pop(),[121.5,31.2,11]);
c.probe.disposeRegionSearch();assert.equal(instances[1].disposed,1);assert.equal(elements['map-region-search'].hidden,true);
assert.equal(c.probe.getInstance(),null);
 w.navigator={geolocation:{getCurrentPosition(success,error,options){assert.equal(options.enableHighAccuracy,false);success({coords:{longitude:116.4,latitude:39.9}});}}};
assert.equal(JSON.stringify(await c.probe.resolveCurrentDeviceCenter()),'[116.4,39.9]','device geolocation returns WGS84 coordinates for the existing map input mode');
 w.navigator={geolocation:{getCurrentPosition(success,error){error(new Error('permission denied'));}}};
assert.equal(await c.probe.resolveCurrentDeviceCenter(),null,'location denial falls back to the existing map default');
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    subprocess.run([node, "-e", script], cwd=root, check=True, capture_output=True, text=True, timeout=20)


def test_region_search_markup_and_assets_are_scoped_to_baidu_map_page() -> None:
    root = Path(__file__).resolve().parents[2]
    html = (root / "src/photo_search/web/map.html").read_text(encoding="utf-8")
    js = (root / "src/photo_search/web/map.js").read_text(encoding="utf-8")
    css = (root / "src/photo_search/web/map.css").read_text(encoding="utf-8")
    assert 'id="map-region-search"' in html and 'id="map-region-query"' in html
    assert 'autocomplete="off"' in html
    assert 'onConfirm: function (event)' in js
    assert 'new window.BMap.Autocomplete({ input: input, onConfirm:' in js
    assert 'var item = event && (event.item || event);' in js
    assert 'var value = item && item.value;' in js
    assert 'window.BMap.coordType = window.BMAP_COORD_BD09;' in js
    assert 'finally { if (useBaiduCoordinates) window.BMap.coordType = previousCoordType; }' in js
    assert 'function isBaiduSearchCoordinate(value)' in js
    assert 'function resolveCurrentDeviceCenter()' in js
    assert 'if (!returnedView && !hasFocusedAsset)' in js
    assert 'if (deviceCenter) { center=deviceCenter; zoom=13; }' in js
    assert 'navigator.geolocation' in js
    assert 'location: map' not in js
    assert 'disposeRegionSearch();' in js[js.index('function teardownMap()'):js.index('function teardownMap()') + 400]
    assert 'bindBaiduRegionSearch(mapLifecycle, map); startCoordinateAutomatic();' in js
    assert '.map-region-search {' in css and '@media (max-width: 850px)' in css
    assert 'targetMap.centerAndZoom(new window.BMap.Point(saved.location.lng, saved.location.lat), zoom)' in js
    assert '搜索定位已暂停' not in js
    assert 'REGION_SEARCH_HISTORY_LIMIT = 20' in js
    assert 'localStorage.removeItem(REGION_SEARCH_HISTORY_KEY)' in js
    assert 'id="map-region-history"' in html and 'id="map-region-history-clear"' in html
    assert 'id="map-locate-current"' in html
    assert '/web/map.js?v=' in html
    assert '/web/map.css?v=' in html

