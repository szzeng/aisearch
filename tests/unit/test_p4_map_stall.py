import shutil
import subprocess
from pathlib import Path


def test_map_loading_delays_failures_cancellation_and_conflicts():
    result = subprocess.run([shutil.which("node"), "tests/unit/fixtures/p4_map_stall_probe.js"], cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_cluster_retry_gets_new_time_budget_after_first_page_failure():
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
let attempts=[], calls=0, rendered=false;
const state={offset:0,loading:false,seq:1,version:1,cycle:{deadline:1}};
const nodes={more:{},notice:{}};
const ctx={clusterPaging:state,pendingCluster:null,MAP_CYCLE_MS:20000,Date,Promise,$:id=>nodes[id],current:()=>true,
 requestClusterPage(s){attempts.push(s.cycle.deadline);return ++calls===1?Promise.reject(Object.assign(new Error('timeout'),{name:'TimeoutError'})):Promise.resolve({});},
 applyClusterPage(){rendered=true}};
const src=fs.readFileSync('src/photo_search/web/map.js','utf8');vm.createContext(ctx);
vm.runInContext(src.slice(src.indexOf('  function loadClusterLeaves('),src.indexOf('  function selectCluster(')),ctx);
(async()=>{ctx.loadClusterLeaves();await new Promise(setImmediate);assert.equal(state.cycle,null);assert.equal(nodes.more.hidden,false);
 ctx.loadClusterLeaves();await new Promise(setImmediate);assert(attempts[1]>Date.now());assert(rendered);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    result = subprocess.run([shutil.which("node"), "-e", script], cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
