const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
class Node {constructor(tag){this.children=[];this.dataset={};this.hidden=false;this.options=tag==='select'?[]:undefined;this.classList={add(){},remove(){}};} replaceChildren(){this.children=[];} appendChild(n){this.children.push(n);} setAttribute(){} querySelectorAll(){return this.children;}}
const document={readyState:'loading',addEventListener(){},querySelector(){return null;},createElement:t=>new Node(t)};
const window={setTimeout(){return 1},clearTimeout(){},scrollY:0};
let src=fs.readFileSync('src/photo_search/web/app.js','utf8');
src=src.replace('function request(path, options) {','function request(path, options) { if(window.__request) return window.__request(path,options);');
src=src.replace('  if (document.readyState === "loading")','  globalThis.ui={state,els,loadPhotoSmartAssets,photoSmartTagsChanged,photoSmartTagSummary};\n  if (document.readyState === "loading")');
const context={document,window};vm.createContext(context);vm.runInContext(src,context);const ui=context.ui;
Object.assign(ui.state,{currentView:'photoSmartCollection',detailRouteActive:false});
Object.assign(ui.state.photoSmart,{smartId:'5',view:'results',order:'rank'});
for(const k of ['photoSmartAssets','photoSmartMore','photoSmartReloadResults','photoSmartDetailStatus','photoSmartDetailTitle','photoSmartRuleSummary','photoSmartSaveStatic','photoSmartRefresh']) ui.els[k]=new Node('div');
ui.els.photoSmartOrder=new Node('select');
const rule={display_query:'海',request:{tag_filter:{library_id:'lib',include_ids:[1,2],exclude_ids:[3],fixed_id:4,match:'all'}},tag_items:[{tag_id:1,name:'日落',kind:'SYSTEM'},{tag_id:4,name:'旅行',kind:'PERSONAL'}]};
const summary=ui.photoSmartTagSummary(rule); for(const text of ['当前有效标签','日落','标签 #2','标签 #3','旅行','包含全部','排除','固定范围']) assert(summary.includes(text),text);
let collection={smart_id:5,instance_token:'token',revision:1,rule_revision:1,exclusions_revision:1,build_id:'old',freshness:'TAG_UNAVAILABLE',tag_notice:'请恢复标签',execution_kind:'TEXT',refresh_status:'IDLE',name:'测试'};
let calls=[];window.__request=(path,opts)=>{calls.push(path); if(path.endsWith('/refresh')) return Promise.resolve({body:{status:'BUSY'}});if(path.includes('/assets?')) throw Error('must not fetch old assets');return Promise.resolve({body:{collection,rule}})};
(async()=>{
 assert.equal(await ui.loadPhotoSmartAssets(false),true);assert.equal(ui.els.photoSmartDetailStatus.textContent,'请恢复标签');assert(ui.els.photoSmartSaveStatic.disabled);assert(ui.els.photoSmartRefresh.disabled);assert(!calls.some(x=>x.includes('/assets?')||x.endsWith('/refresh')));
 collection={...collection,freshness:'STALE'};calls=[];await ui.loadPhotoSmartAssets(false,true);await Promise.resolve();assert(ui.els.photoSmartSaveStatic.disabled);assert(!calls.some(x=>x.includes('/assets?')));assert(calls.some(x=>x.endsWith('/refresh')));
 calls=[];ui.photoSmartTagsChanged({detail:{libraryId:'other',tagId:1}});ui.photoSmartTagsChanged({detail:{libraryId:'lib',tagId:9}});assert.equal(calls.length,0);
 ui.photoSmartTagsChanged({detail:{libraryId:'lib',tagId:1}});await new Promise(resolve=>setImmediate(resolve));assert(calls.some(x=>x.includes('/photo-smart-collections/5')));assert.equal(ui.els.photoSmartAssets.children.length,0);assert(calls.some(x=>x.includes('instance_token=token')));
 // Another refresh may finish between the stale detail read and the refresh request.
 let rereads=0;
 window.setTimeout=fn=>setImmediate(fn);
 window.__request=(path)=>{
   if(path.endsWith('/refresh')){
     collection={...collection,freshness:'CURRENT',build_id:'fresh'};
     return Promise.resolve({body:{status:'ALREADY_CURRENT'}});
   }
   if(path.includes('/assets?'))return Promise.resolve({body:{collection,assets:[],has_more:false,freshness:'CURRENT'}});
   rereads++;return Promise.resolve({body:{collection,rule}});
 };
 ui.state.photoSmart.autoRefreshKeys={};
 await ui.loadPhotoSmartAssets(false,true);
 for(let i=0;i<3;i++)await new Promise(resolve=>setImmediate(resolve));
 assert.equal(rereads,2);assert.equal(ui.state.photoSmart.collection.build_id,'fresh');
 assert(!ui.els.photoSmartSaveStatic.disabled);
})().catch(e=>{console.error(e);process.exitCode=1});
