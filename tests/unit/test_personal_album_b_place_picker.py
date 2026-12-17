"""The local place chooser preserves explicit identities across search and submission."""

import subprocess


def test_name_picker_keeps_identity_and_rejects_late_results():
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
class E {constructor(){this.children=[];this.events={};this.value='';this.hidden=false;this.disabled=false;this.textContent='';}
 get firstChild(){return this.children[0]||null} appendChild(x){this.children.push(x);return x}
 removeChild(x){this.children.splice(this.children.indexOf(x),1)} addEventListener(n,f){this.events[n]=f}
 fire(n){this.events[n]({preventDefault(){}})} reset(){} setAttribute(){} scrollIntoView(){} }
const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,new E());return nodes.get(id)};
const context={URLSearchParams,Promise,console,document:{readyState:'loading',addEventListener(){},getElementById:get,createElement:()=>new E()},window:{}};
let source=fs.readFileSync('src/photo_search/web/places.js','utf8');
source=source.replace('  if (document.readyState === "loading")',
 '  globalThis.ui={state,searchDirectoryPicker,submitCreate,setElements(v){els=v},setRequest(v){request=v},noRefresh(){loadDirectory=function(){};}};\n  if (document.readyState === "loading")');
vm.createContext(context);vm.runInContext(source,context);
const ui=context.ui,els={};for(const name of ['createParentName','createParentResults','createParentMore','createParent','createError','createName','createKind','createAliases','createForm','directoryStatus','editPlaceNameSearch','editPlaceResults','editPlaceMore'])els[name]=new E();
ui.setElements(els);ui.noRefresh();els.createKind.value='city';els.createName.value='新地点';
const flush=async()=>{for(let i=0;i<5;i++)await new Promise(setImmediate)};
const posts=[];let releaseOld;
ui.setRequest((path,options)=>{
 if(options){posts.push(options.body);return Promise.resolve({body:{place_id:99,canonical_name:'新地点'}})}
 if(path.includes('name=old'))return new Promise(resolve=>{releaseOld=resolve});
 if(path.includes('ancestor='))return Promise.resolve({body:{places:[]}});
 return Promise.resolve({body:{places:[{place_id:11,canonical_name:'同名',kind:'city',lifecycle:'ACTIVE',parent_place_id:4},{place_id:12,canonical_name:'同名',kind:'city',lifecycle:'ACTIVE',parent_place_id:5}],has_more:true,next_cursor:'next'}});
});
(async()=>{
 els.createParentName.value='未选择';ui.submitCreate({preventDefault(){}});await flush();assert.equal(posts.length,0);
 els.createParentName.value='old';ui.searchDirectoryPicker('parent',false);
 els.createParentName.value='同名';ui.searchDirectoryPicker('parent',false);await flush();
 assert.equal(els.createParentResults.children.length,2);assert.equal(els.createParentMore.hidden,false);
 releaseOld({body:{places:[{place_id:44,canonical_name:'过期',kind:'city',lifecycle:'ACTIVE',parent_place_id:null}]}});await flush();
 assert.equal(els.createParentResults.children.length,2,'late results do not replace the new search');
 els.createParentResults.children[1].children.at(-1).fire('click');
 assert.equal(els.createParent.value,'12');assert.equal(ui.state.parentSelection,12);
 ui.submitCreate({preventDefault(){}});await flush();assert.equal(posts.length,1);assert.equal(posts[0].parent_place_id,12);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
