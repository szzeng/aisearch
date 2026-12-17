"""An unknown review count is distinct from an authoritative zero."""
import subprocess


def test_review_count_zero_nonzero_unknown_and_failure():
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,{hidden:false,textContent:''});return nodes.get(id)};
const context={document:{getElementById:get},window:{},console};
let source=fs.readFileSync('src/photo_search/web/persons.js','utf8');
source=source.replace('  window.AIPersonTools =', '  globalThis.testSummary={summary,setUI(value){ui=value;}};\n  window.AIPersonTools =');
vm.createContext(context);vm.runInContext(source,context);
let data={faces:{open_face_mappings:0}},fail=false;
context.testSummary.setUI({isOrganizing:()=>true,api:async()=>{if(fail)throw new Error('failure');return data},errorText:()=>''});
(async()=>{
 await context.testSummary.summary();assert.equal(get('pt-review-entry').hidden,true);assert.equal(get('pt-review-summary-retry').hidden,true);
 data={faces:{open_face_mappings:3}};await context.testSummary.summary();assert.equal(get('pt-review-entry').hidden,false);assert.match(get('pt-review-entry').textContent,/3/);
 data={faces:{}};await context.testSummary.summary();assert.equal(get('pt-review-entry').hidden,true);assert.equal(get('pt-review-summary-retry').hidden,false);
 fail=true;await context.testSummary.summary();assert.equal(get('pt-review-entry').hidden,true);assert.equal(get('pt-review-summary-retry').hidden,false);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
