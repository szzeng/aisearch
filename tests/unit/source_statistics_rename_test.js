const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const document={readyState:'loading',addEventListener(){}};const window={AbortController};
let code=fs.readFileSync('src/photo_search/web/app.js','utf8');
code=code.replace('  if (document.readyState === "loading")',`  globalThis.ui={state,renderSources,loadSources,maybeRefreshSourceStatistics,setup(run,list){request=run;els={sourcesList:list,sourcesStatus:{},views:{sources:{hidden:false},browse:{hidden:true}},browseSource:{},browseOrder:{},browseCaptureFrom:{},browseCaptureTo:{}};updateSourceActions=updateGlobalRefreshActions=renderSourceOptions=updateFirstUseGuide=updateSearchScopeAction=()=>{};loadSourcePaths=()=>Promise.resolve();}};
  if (document.readyState === "loading")`);
function el(tag){return {tag,attrs:{},children:[],hidden:false,open:false,disabled:false,textContent:'',value:'',appendChild(x){this.children.push(x);return x},setAttribute(k,v){this.attrs[k]=String(v)},getAttribute(k){return this.attrs[k]},addEventListener(k,f){this[k]=f},focus(){},select(){},querySelectorAll(selector){let found=[];function visit(n){let match=selector.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/);if(match&&n.attrs&&Object.hasOwn(n.attrs,match[1])&&(match[2]===undefined||n.attrs[match[1]]===match[2]))found.push(n);(n.children||[]).forEach(visit)}this.children.forEach(visit);return found}}}
document.createElement=el;let list=el('ul');Object.defineProperty(list,'textContent',{set(){this.children=[]},get(){return ''}});
const ctx={document,window,setTimeout,clearTimeout};vm.createContext(ctx);vm.runInContext(code,ctx);let ui=ctx.ui,calls=[];
ui.setup((path,opts)=>new Promise((resolve,reject)=>calls.push({path,opts,resolve,reject})),list);
ui.state.sources=[{source_id:1,display_name:'旧名称'}];ui.state.sourcesLoaded=true;ui.state.sourcePathsLoaded=true;ui.state.sourcePathsById={'1':'path1'};ui.state.sourceStatisticsRestoreReady=true;ui.state.sourceStatisticsStatusKnown=true;
const flush=()=>new Promise(setImmediate);function find(n,p){if(p(n))return n;for(const c of n.children||[]){let x=find(c,p);if(x)return x}return null}
const getForm=()=>find(list,x=>x.tag==='form'&&x.attrs['data-source-rename']==='1');
const button=(node,label)=>find(node,x=>x.tag==='button'&&x.textContent===label);
const full={source_id:1,root_path:'path1',counts:{assets:3},progress:{stages:{}}};
(async()=>{
 ui.renderSources();button(list,'修改名称').click();let form=getForm(),input=find(form,x=>x.tag==='input');input.value='新的名称';
 ui.maybeRefreshSourceStatistics();assert.equal(calls[0].path,'/source-statistics/1');calls[0].resolve({body:{saved:true,detail:full}});await flush();assert.equal(getForm(),form);assert.equal(input.value,'新的名称');assert.equal(form.hidden,false);
 form.submit({preventDefault(){}});assert.equal(calls[1].opts.method,'PATCH');assert.equal(input.disabled,true);
 button(list,'刷新统计').click();assert.equal(calls[2].path,'/source-statistics/1');calls[2].resolve({body:{saved:true,detail:full}});await flush();assert.equal(getForm(),form);assert.equal(input.disabled,true);
 calls[1].reject({message:'temporary'});await flush();assert.equal(getForm(),form);assert.equal(input.disabled,false);assert.match(find(form,x=>x.attrs.role==='status').textContent,/保存失败/);assert.equal(input.value,'新的名称');
 form.submit({preventDefault(){}});assert.equal(calls[3].opts.method,'PATCH');ui.state.sourceStatisticsSnapshots['1'].stale=true;ui.maybeRefreshSourceStatistics();calls[4].resolve({body:{saved:true,detail:full}});await flush();assert.equal(getForm(),form);assert.equal(input.disabled,true);
 calls[3].resolve({body:{display_name:'新的名称'}});await flush();assert.equal(form.hidden,true);assert.equal(ui.state.sources[0].display_name,'新的名称');assert.equal(find(list,x=>x.attrs['data-source-title']==='1').textContent,'新的名称');

})().catch(e=>{console.error(e);process.exitCode=1});
