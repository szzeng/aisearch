from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def test_conversion_scheduler_deduplicates_limits_and_discards() -> None:
    node = shutil.which("node")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
let times=[], callbacks=[], active=0, max=0;
const w={BMap:{Point:function(lng,lat){this.lng=lng;this.lat=lat},Convertor:function(){
 this.translate=(pts,from,to,cb)=>{times.push(Date.now());active++;max=Math.max(max,active);
  callbacks.push(()=>{active--;cb({status:0,points:pts})})};
}}};
const c={window:w,setTimeout,clearTimeout,Number,Promise,Array,Math,Map,Date,JSON};
vm.createContext(c);vm.runInContext(fs.readFileSync('src/photo_search/web/map-config.js','utf8'),c);
const wait=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 let current=true;
 const a=w.AISEARCH_BAIDU.convertPoints(Array.from({length:200},(_,i)=>[i/100,1]),()=>current).catch(e=>e.code);
 await wait(30); assert.equal(callbacks.length,1);
 const shared=w.AISEARCH_BAIDU.convertPoints([[0,1],[0,1],[40,1]]);
 current=false; callbacks.shift()();
 await wait(650); assert.equal(callbacks.length,1); callbacks.shift()();
 assert.equal(await a,'obsolete'); assert.deepEqual(Array.from(await shared,p=>p[0]),[0,0,40]);
 assert.equal(times.length,2); assert(times[1]-times[0]>=590); assert.equal(max,1);
 const before=times.length; await w.AISEARCH_BAIDU.convertPoints([[0,1],[40,1]]);
 assert.equal(times.length,before);
 const stats=w.AISEARCH_BAIDU.conversionStats();
 assert(stats.inFlightHits>=2); assert(stats.cacheHits>=2); assert(stats.obsolete>=100); assert(stats.maxQps<=2);
 assert(!JSON.stringify(stats).includes('40,1'));
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run([node, "-e", script], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8", timeout=15)


def test_same_origin_locks_serialize_and_space_tabs() -> None:
    node = shutil.which("node")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
let tail=Promise.resolve(), starts=[], active=0,max=0;
const locks={request(_name,_options,fn){let p=tail.then(fn);tail=p.catch(()=>{});return p}};
function tab(){let w={navigator:{locks},BMap:{Point:function(lng,lat){this.lng=lng;this.lat=lat},
 Convertor:function(){this.translate=(points,_f,_t,cb)=>{starts.push(Date.now());active++;max=Math.max(max,active);
 setTimeout(()=>{active--;cb({status:0,points})},20)}}}};
 let c={window:w,setTimeout,clearTimeout,Number,Promise,Array,Math,Map,Date,JSON};vm.createContext(c);
 vm.runInContext(fs.readFileSync('src/photo_search/web/map-config.js','utf8'),c);return w;}
(async()=>{let a=tab(),b=tab();await Promise.all([a.AISEARCH_BAIDU.convertPoints([[1,1]]),b.AISEARCH_BAIDU.convertPoints([[2,2]])]);
 assert.equal(starts.length,2);assert.equal(max,1);assert(starts[1]-starts[0]>=590);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run([node, "-e", script], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8", timeout=10)


def test_synthetic_sizes_and_cache_counts() -> None:
    node = shutil.which("node")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync('src/photo_search/web/map-config.js','utf8');
async function run(size){let now=10000,calls=0;
 const w={BMap:{Point:function(lng,lat){this.lng=lng;this.lat=lat},Convertor:function(){
 this.translate=(pts,_f,_t,cb)=>{calls++;cb({status:0,points:pts})}}}};
 const fakeTimer=(fn,ms)=>ms>=10000?setTimeout(fn,ms):setTimeout(()=>{now+=ms;fn()},0);
 const c={window:w,setTimeout:fakeTimer,clearTimeout,Number,Promise,Array,Math,Map,Date:{now:()=>now},JSON};
 vm.createContext(c);vm.runInContext(source,c);
 const input=Array.from({length:size},(_,i)=>[-100+i/100,10]);
 let out=await w.AISEARCH_BAIDU.convertPoints(input);assert.equal(out.length,size);
 assert.deepEqual(Array.from(out,p=>p[0]),input.map(p=>p[0]));
 assert.equal(calls,Math.ceil(size/100));
 await w.AISEARCH_BAIDU.convertPoints(input);assert.equal(calls,Math.ceil(size/100));
 let stats=w.AISEARCH_BAIDU.conversionStats();assert.equal(stats.cacheHits,size);assert(stats.maxQps<=2);
}
(async()=>{for(let size of [10,100,500,1000])await run(size)})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run([node, "-e", script], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8", timeout=20)


def test_timeout_keeps_lane_until_late_callback_and_status_is_not_retried() -> None:
    node = shutil.which("node")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
let calls=0,cb,timeoutFn,mode='timeout';
const w={BMap:{Point:function(lng,lat){this.lng=lng;this.lat=lat},Convertor:function(){
 this.translate=(pts,_f,_t,done)=>{calls++;if(mode==='timeout')cb=()=>done({status:0,points:pts});else done({status:25})}
}}};
const timer=(fn,ms)=>{if(ms===10000){timeoutFn=fn;return 0}return setTimeout(fn,ms)};
const c={window:w,setTimeout:timer,clearTimeout,Number,Promise,Array,Math,Map,Date,JSON};vm.createContext(c);
vm.runInContext(fs.readFileSync('src/photo_search/web/map-config.js','utf8'),c);
const wait=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 let first=w.AISEARCH_BAIDU.convertPoints([[1,1]]).catch(e=>e.code);await wait(20);timeoutFn();
 assert.equal(await first,'timeout');mode='status';let second=w.AISEARCH_BAIDU.convertPoints([[2,2]]).catch(e=>e.code);
 await wait(650);assert.equal(calls,1);cb();assert.equal(await second,'status_25');
 await wait(650);assert.equal(calls,2);assert.equal(w.AISEARCH_BAIDU.conversionStats().failures.timeout,1);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run([node, "-e", script], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8", timeout=10)


def test_sdk_constructor_failure_rejects_and_releases_lane() -> None:
    node = shutil.which("node")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
let fail=true;
const w={BMap:{Point:function(lng,lat){if(fail)throw Error('private');this.lng=lng;this.lat=lat},
 Convertor:function(){this.translate=(pts,_f,_t,cb)=>cb({status:0,points:pts})}}};
const c={window:w,setTimeout,clearTimeout,Number,Promise,Array,Math,Map,Date,JSON};vm.createContext(c);
vm.runInContext(fs.readFileSync('src/photo_search/web/map-config.js','utf8'),c);
(async()=>{await assert.rejects(w.AISEARCH_BAIDU.convertPoints([[1,1]]),e=>e.code==='exception'&&!e.message.includes('private'));
 fail=false;let value=await w.AISEARCH_BAIDU.convertPoints([[2,2]]);assert.equal(value[0][0],2);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run([node, "-e", script], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8", timeout=10)
