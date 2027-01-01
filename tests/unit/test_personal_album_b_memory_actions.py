"""Memory card shortcuts use the server range and reject stale saves."""
import subprocess


def test_memory_card_actions_keep_server_scope_and_stale_guard():
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const calls=[];let dialogResolve, dialogOptions,assigned='';
const context={URL,URLSearchParams,AbortController,console,document:{readyState:'loading',addEventListener(){}},window:{location:{origin:'http://local',assign(v){assigned=v}},setTimeout(fn){fn()},crypto:{randomUUID:()=>"test"},AIPhotoInfo:{actionDialog(opts){dialogOptions=opts;return new Promise(resolve=>{dialogResolve=resolve})}}}};
let source=fs.readFileSync('src/photo_search/web/app.js','utf8').replace('  if (document.readyState === "loading")',
 '  globalThis.ui={state,memoryCardViewAll,memoryCardSave,setElements(v){els=v},setRequest(v){request=v}};\n  if (document.readyState === "loading")');
vm.createContext(context);vm.runInContext(source,context);const ui=context.ui;
const card={memory_type:'day',year:2020},item={dataset:{memoryKey:'day-2020'}},button={disabled:false};
const els={memoriesList:{children:[item],setAttribute(){},replaceChildren(){this.children=[]}},memoriesStatus:{textContent:''},memoriesSectionDay:{setAttribute(){}},memoriesSectionMonth:{setAttribute(){}},memoriesSectionDescription:{},memoriesBack:{},memoriesRetry:{}};ui.setElements(els);
ui.state.currentView='memories';Object.assign(ui.state.memories,{section:'day',revision:'rev',renderedSection:'day',renderedRevision:'rev',previewTarget:null});
const ready={status:'READY',title:'回忆',assets:[{asset_id:7}],all_range:{capture_from:'2020-02-29',capture_to_exclusive:'2020-03-01'}};
ui.setRequest((path,opts)=>{calls.push({path,opts});return opts.method==="POST"?Promise.resolve({body:{}}):Promise.resolve({body:ready})});
const flush=async()=>{for(let i=0;i<5;i++)await new Promise(setImmediate)};
(async()=>{
 ui.memoryCardViewAll(card,button);await flush();assert.match(assigned,/capture_from=2020-02-29/);assert.match(assigned,/capture_to_exclusive=2020-03-01/);
 ui.memoryCardSave(card,button);await flush();assert.equal(typeof dialogResolve,'function');
 ui.state.memories.section='month';dialogResolve('旧回忆');await flush();assert.equal(calls.filter(x=>x.opts.method==="POST").length,0);
 assert.match(dialogOptions.message,/只会保存当前精选的 1 张照片/);
 ui.state.memories.section='day';ui.memoryCardSave(card,button);await flush();dialogResolve('新回忆');await flush();
 const post=calls.find(x=>x.opts.method==="POST");assert.equal(calls.filter(x=>x.opts.method==="POST").length,1);assert.deepEqual(Array.from(post.opts.body.asset_ids),[7]);assert.equal(post.opts.body.require_present,true);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
