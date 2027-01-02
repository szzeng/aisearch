const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const html = fs.readFileSync("src/photo_search/web/index.html", "utf8");
class Element {
  constructor() { this.children=[]; this.events={}; this.dataset={}; this.value=""; this.hidden=false; }
  addEventListener(name, fn) { this.events[name]=fn; }
  replaceChildren(...children) { this.children=children; }
  append(...children) { this.children.push(...children); }
  setAttribute() {}
  querySelector() { return new Element(); }
  querySelectorAll() { return []; }
  focus() { document.activeElement=this; }
}
const elements = new Map([...html.matchAll(/id="(themes-[^"]+)"/g)].map(m=>[m[1],new Element()]));
const el = id=>elements.get("themes-"+id);
const document = {documentElement:{dataset:{tagsPreview:"1"}},getElementById:id=>elements.get(id),createElement:()=>new Element()};
let active=true, confirms=true, pending, rejectWrite, failPost=false, statusCalls=0, directoryCalls=0, timers=[], posts=[];
let status={library_id:"L",revision:"rev",indexed:true,approved_count:2,published_count:1,enabled:false,paused:false,
  run:{batch_id:"batch",state:"RUNNING",phase:"SCAN",processed:3,missing:1,failed:2,rule_count:2},
  actions:["pause","enable"],reason:"仅可处理已有索引"};
const changes=[];
let requestNumber=0;
const window={crypto:{randomUUID:()=>"request-"+(++requestNumber)},confirm:()=>confirms,addEventListener(){},scrollTo(){},
  dispatchEvent:event=>changes.push(event),
  PhotoBatchSelect:{create:()=>({reset(){}})}};
const location=new URL("http://localhost/?view=themes"), history={};
const fetch=async url=>{ if (!url.includes("progress_only")) directoryCalls++; return ({ok:true,json:async()=>({library_id:"L",library_name:"测试库",items:[],pinned_items:[],
  progress:{total:10,confirmed:8,covered:3,waiting:1,failed:0,run_missing:1,run_failed:2}})}); };
async function request(path,options) {
  assert.equal(path,"/tags/recognition");
  if (options.method==="POST") {
    posts.push(options.body);
    if (failPost==="delay") await new Promise((_,reject)=>{rejectWrite=reject;});
    if (failPost) { const error = new Error("网络中断"); if (failPost === "conflict") error.status=409; throw error; }
    if (options.body.action === "select") {
      status.selection.items.forEach(item => { item.selected=options.body.selected_keys.includes(item.key); });
      status.revision="next";
    }
    if (options.body.action === "enable_trial" || options.body.action === "disable_trial") {
      status.trial_enabled=options.body.action === "enable_trial";
      status.actions=status.trial_enabled ? ["disable_trial","start"] : ["enable_trial"];
      status.approved_count=status.trial_enabled ? 1 : 0;
    }
    return {body:{ok:true}};
  }
  statusCalls++;
  if (pending) await new Promise(resolve=>{pending=resolve;});
  return {body:JSON.parse(JSON.stringify(status))};
}
const context={window,document,location,history,URL,URLSearchParams,AbortController,fetch,requestAnimationFrame:()=>{},
  CustomEvent:class { constructor(type, init) { this.type=type; this.detail=init.detail; } },
  setTimeout:fn=>{timers.push(fn);return timers.length;},clearTimeout:()=>{}};
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
  vm.runInNewContext(fs.readFileSync("src/photo_search/web/tag-albums.js","utf8"),context);
  window.TagAlbums.init({isActive:()=>active,request});
  await window.TagAlbums.enter();
  assert.equal(statusCalls,0);
  el("progress").open=true;
  await el("progress").events.toggle(); await tick();
  assert.equal(statusCalls,1);
  assert.match(el("progress-detail").textContent,/未索引 2/);
  assert.match(el("recognition-status").textContent,/已处理 3 项.*未覆盖 1 项.*失败 2 项/);
  const button=name=>el("recognition-actions").children.find(b=>b.textContent===name);
  assert.equal(button("首次整理"),undefined);
  assert.equal(button("暂停整理").disabled,false);
  confirms=false; await button("开启自动补标").events.click(); assert.equal(posts.length,0);
  confirms=true; failPost=true; await button("暂停整理").events.click();
  assert.equal(posts[0].batch_id,"batch"); assert.equal(posts[0].revision,"rev");
  assert.match(el("recognition-status").textContent,/网络中断/);
  failPost=false; await button("重试刚才的操作").events.click(); await tick();
  assert.equal(posts.length,2); assert.equal(posts[0].request_id,posts[1].request_id);
  assert.equal(statusCalls,2);
  button("暂停整理").focus();
  status.run.processed=6;
  const before=statusCalls; timers.at(-1)(); await tick(); assert.equal(statusCalls,before+1);
  assert.equal(document.activeElement,button("暂停整理"));
  assert.match(el("progress-summary").textContent,/已处理 6 项.*管理自动识别/);
  status={...status,run:null,actions:["rebuild","enable"]};
  const directoryBefore=directoryCalls; timers.at(-1)(); await tick(); await tick();
  assert.ok(directoryCalls>directoryBefore, "completion refreshes directory summary and coverage");
  failPost="delay";
  const oldPost=button("开启自动补标").events.click();
  el("progress").open=false; await el("progress").events.toggle();
  el("progress").open=true; await el("progress").events.toggle(); await tick();
  assert.ok(button("开启自动补标").disabled);
  rejectWrite(new Error("上次请求失败")); await oldPost; await tick();
  assert.equal(button("开启自动补标").disabled,false);
  assert.doesNotMatch(el("recognition-status").textContent,/上次请求失败/);
  status={...status,run:null,approved_count:0,published_count:0,actions:[],reason:"没有可用规则"};
  await el("progress").events.toggle(); await tick();
  assert.deepEqual(el("recognition-actions").children.map(b=>b.textContent),["首次整理","开启自动补标"]);
  assert.ok(el("recognition-actions").children.every(b=>b.disabled));
  status={...status,indexed:false,selection:{editable:true,items:[
    {key:"T1",name:"山景",category:"自然",available:true,selected:true},
    {key:"T161",name:"美女",category:"人物",available:true,selected:false},
    {key:"T3",name:"待定",category:"自然",available:false,selected:false}
  ]}};
  await el("progress").events.toggle(); await tick();
  const selection=()=>el("recognition-selection").children[0];
  const walk=root=>[root,...root.children.flatMap(walk)];
  const find=text=>walk(selection()).find(element=>element.textContent===text);
  const input=key=>walk(selection()).find(element=>element.value===key);
  assert.equal(input("T3").disabled,true);
  assert.equal(input("T161").disabled,false);
  input("T161").checked=true; input("T161").events.change();
  assert.match(selection().children[0].textContent,/已选 2 项 · 未保存/);
  await el("progress").events.toggle(); await tick();
  assert.equal(input("T161").checked,true, "refresh preserves draft");
  failPost="conflict"; await find("保存选择").events.click(); await tick();
  assert.equal(posts.at(-1).action,"select");
  assert.equal(JSON.stringify(posts.at(-1).selected_keys),JSON.stringify(["T1","T161"]));
  assert.equal("batch_id" in posts.at(-1),false);
  assert.equal(find("保存选择").disabled,true);
  assert.equal(find("重试保存"),undefined);
  failPost=false; await find("重新读取选择").events.click(); await tick();
  assert.equal(input("T161").checked,true);
  failPost=true; await find("保存选择").events.click(); await tick();
  const retryId=posts.at(-1).request_id;
  const directoryBeforeSave=directoryCalls;
  failPost=false; await find("重试保存").events.click(); await tick(); await tick();
  assert.ok(directoryCalls>directoryBeforeSave, "saving refreshes the directory");
  assert.equal(posts.at(-1).request_id,retryId);
  assert.doesNotMatch(selection().children[0].textContent,/未保存/);
  status.indexed=true; status.actions=["start","rebuild","enable"];
  status.selection.items[0].published=true;
  await el("progress").events.toggle(); await tick();
  await find("清空选择").events.click();
  const writesBefore=posts.length;
  assert.ok(button("首次整理").disabled && button("开启自动补标").disabled);
  await button("首次整理").events.click();
  assert.equal(posts.length,writesBefore, "never start with old settings when edits are pending");
  await find("还原选择").events.click();
  assert.ok(!button("首次整理").disabled && find("保存选择").disabled);
  assert.equal(input("T161").checked,true);
  failPost=true;
  await button("首次整理").events.click();
  failPost=false;
  await find("清空选择").events.click();
  assert.ok(button("重试刚才的操作").disabled);
  await button("重试刚才的操作").events.click();
  assert.equal(posts.length,writesBefore+1);
  await find("保存选择").events.click(); await tick();
  assert.equal(JSON.stringify(posts.at(-1).selected_keys),"[]");
  assert.equal(changes.length,1);
  assert.equal(changes[0].type,"photo-tags-changed");
  assert.equal(changes[0].detail.libraryId,"L");
  assert.ok(changes[0].detail.stale);
  status.selection.editable=false; await el("progress").events.toggle(); await tick();
  assert.equal(input("T161").disabled,true);
  assert.ok(find("请先完成或取消当前整理，再修改选择。"));
  status={...status,run:null,actions:["enable_trial"],trial_enabled:false,enabled:false,published_count:0,
    manual_trial_512:true};
  delete status.selection;
  await el("progress").events.toggle(); await tick();
  const beforeTrial=posts.length;
  assert.ok(button("首次整理").disabled);
  await button("开启识别试用").events.click(); await tick();
  assert.equal(posts.length,beforeTrial+1);
  assert.equal(posts.at(-1).action,"enable_trial");
  assert.ok(!button("首次整理").disabled);
  assert.match(el("recognition-status").textContent,/识别试用已开启.*512D 仅支持手动整理，暂用原分数线/);
  assert.equal(button("开启自动补标"),undefined);
  await button("关闭识别试用").events.click(); await tick();
  assert.equal(posts.length,beforeTrial+2);
  assert.equal(posts.at(-1).action,"disable_trial");
  assert.ok(button("首次整理").disabled);
  pending=true; const delayed=el("progress").events.toggle(); await tick();
  el("progress").open=false; el("progress").events.toggle(); pending(); await delayed; await tick();
  assert.equal(el("recognition-actions").children.length,0);
  active=false; window.TagAlbums.leave();
  console.log("recognition controller complete");
})().catch(error=>{console.error(error);process.exitCode=1;});
