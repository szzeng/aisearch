const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
function cut(a,b){let i=src.indexOf('  function '+a),j=src.indexOf('  function '+b,i);assert(i>=0&&j>i);return src.slice(i,j)}
function el(){return {children:[],events:{},textContent:'',value:'',open:false,appendChild(x){this.children.push(x)},replaceChildren(){this.children=[]},addEventListener(k,f){this.events[k]=f},setAttribute(){}}}
const nodes={};['tag-picker','tag-query','tag-options','tag-status','tag-selection','tag-picker-summary','tag-match','tag-clear','tag-more'].forEach(k=>nodes[k]=el());
let pending=[],changes=0,controllers=[];
class AbortController { constructor(){this.signal={aborted:false};controllers.push(this)} abort(){this.signal.aborted=true} }
const ctx={AbortController,window:{addEventListener(){}},document:{getElementById:id=>nodes[id],createElement:el},tags:{library_id:null,include_ids:[],exclude_ids:[],match:'any',fixed_id:null,names:{},fingerprint:null},tagLookupSequence:0,tagLookupTimer:null,tagLookupController:null,tagNextAfter:null,
 setTimeout:f=>{f();return 1},clearTimeout(){},request:url=>new Promise(resolve=>pending.push({url,resolve})),describe:()=> 'error',tagChanged(){changes++},encodeURIComponent,Number};
vm.createContext(ctx);vm.runInContext(src.slice(src.indexOf('  function bindTagPicker()'),src.indexOf('  var personQueryTimer')),ctx);
// renderTagSelection is called on binding; selection behaviour is exercised through real listeners.
ctx.renderTagSelection=()=>{};ctx.bindTagPicker();
nodes['tag-query'].value='old';nodes['tag-query'].events.input();nodes['tag-query'].value='new';nodes['tag-query'].events.input();assert.equal(controllers[0].signal.aborted,true);
(async()=>{pending[1].resolve({body:{library_id:'lib',items:[{tag_id:8,name:'新',kind:'PERSONAL'}],next_after:8}});await Promise.resolve();
 pending[0].resolve({body:{library_id:'lib',items:[{tag_id:7,name:'旧',kind:'AUTO'}]}});await Promise.resolve();
 let rows=nodes['tag-options'].children;assert.equal(rows.length,1);assert.match(rows[0].children[0].textContent,/新/);
 assert.equal(nodes['tag-more'].hidden,false);nodes['tag-more'].events.click();assert.match(pending[2].url,/after=8/);assert.equal(nodes['tag-options'].children.length,0);pending[2].resolve({body:{library_id:'lib',items:[{tag_id:8,name:'新',kind:'PERSONAL'}]}});await Promise.resolve();rows=nodes['tag-options'].children;
 rows[0].children[1].events.click();assert.deepEqual(Array.from(ctx.tags.include_ids),[8]);assert.equal(changes,1);
 rows[0].children[2].events.click();assert.deepEqual(Array.from(ctx.tags.exclude_ids),[]);assert.match(nodes['tag-status'].textContent,/不能同时/);
 nodes['tag-clear'].events.click();assert.equal(ctx.tags.include_ids.length,0);assert.equal(changes,2);
 vm.runInContext(cut('tagFilter()', 'tagChanged()')+cut('renderTagSelection()', 'bindTagPicker()'),ctx);
 ctx.tags={library_id:'lib',fixed_id:1,include_ids:[2,3],exclude_ids:[4],match:'all',names:{2:'日落'}};
 ctx.renderTagSelection();
 const remove = nodes['tag-selection'].children.find(n=>n.textContent.includes('日落'));
 assert.match(remove.textContent,/包含全部/);remove.events.click();
 assert.deepEqual(Array.from(ctx.tags.include_ids),[3]);assert.equal(ctx.tags.fixed_id,1);
 assert.deepEqual(Array.from(ctx.tags.exclude_ids),[4]);
 console.log('tag picker race checks passed');
})().catch(e=>{console.error(e);process.exitCode=1});
