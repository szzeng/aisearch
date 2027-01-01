// Exercise the generated script with synthetic scores. No browser or filesystem URLs opened.
const fs = require("node:fs"), vm = require("node:vm"), assert = require("node:assert/strict");
const html = fs.readFileSync(0,"utf8");
const script = html.split("<script>")[1].split("</script>")[0];
const elements = {}, listeners = {}, stored = new Map();
const element = name => ({
  name, children:[], style:{},dataset:{},isConnected:true,value:'',focus(){},
  setAttribute(k,v){this[k]=v},
  querySelector:k=>elements[k]??=element(k),
  set innerHTML(v){
    this.content=v;
    for(const m of v.matchAll(/ id="(\w+)"/g)) elements[m[1]]=element(m[1]);
    if(v.includes('class="grid"'))this.lastElementChild=element('grid');
  },
  append(...nodes){this.children.push(...nodes)},
  replaceChildren(...nodes){this.children=nodes},
  showModal(){this.open=true},close(){this.open=false}
});
let last;
const navs=['one','two','three','four'].map(element);
const context=vm.createContext({
 document:{querySelector:()=>element('badge'),querySelectorAll:()=>navs,createElement:element,getElementById:k=>elements[k]??=element(k),
           addEventListener:(name,fn)=>listeners[name]=fn},
 Image:class {constructor(){last=this}},localStorage:{getItem:k=>stored.get(k),setItem:(k,v)=>stored.set(k,v)},
 window:{scrollTo(){}},requestAnimationFrame:f=>f(),cancelAnimationFrame:()=>{},confirm:()=>true,alert:()=>assert.fail()
});
const run=s=>vm.runInContext(s,context);
run(script);
const arrow=key=>listeners.keydown({key,preventDefault(){}});
assert.equal(elements.choices.children[0].disabled,true);
const stale=last;
elements.skip.onclick();
stale.onload();
arrow("ArrowRight");
assert.equal(run("counts()[0]"),0);
elements.prev.onclick();
last.onerror();
arrow("ArrowLeft");
assert.equal(run("counts()[0]"),0);
arrow("ArrowDown");
assert.equal(run("counts()[0]"),1);
last.onload();
arrow("ArrowRight");
assert.equal(run("read().answers[1]"),"no");
elements.prev.onclick();last.onload();arrow("ArrowLeft");
assert.equal(run("counts()[0]"),2);
assert.equal(run("read().answers[1]"),"yes");
run("for(let k=2;k<D.tasks.length;k++)answer('unsure')");
assert.equal(run("counts()[0]"),run("D.tasks.length"));
navs[1].onclick();last.onload();
if(run('v3')){
  assert.equal(elements.list,undefined);
  elements.recall.value='<b>海边日落</b>';elements.recall.oninput();
  assert.equal(run("read().checks[0].note"),'<b>海边日落</b>');
  assert.equal(run("read().checks[0].revealed"),false);
  elements.reveal.onclick();last.onload();
  assert.equal(run("read().checks[0].revealed"),true);
  assert.match(elements.question.children[0].textContent,/<b>海边日落<\/b>/);
  assert.equal(run("resultData().topicIds.length"),65);
  assert(!run("valid({...state,checks:{0:{done:true,tags:{},note:'',revealed:false}}})"));
}
assert.equal(elements.finish.disabled,true);
assert.equal(run("counts()[1]"),0);
elements.unknown.onclick();elements.prev.onclick();last.onload();
assert.equal(elements.finish.disabled,true);
assert.equal(run("state.checks[0].unknown"),true);
for(const row of elements.list.children)row.children[1].children[1].onclick();
assert.equal(elements.finish.disabled,false);
const add=text=>{elements.extraName.value=text;elements.addName.onclick()};
add(" 猫 ");
assert.match(elements.nameError.textContent,/词库/);
add("  钓鱼  ");
add("钓鱼");
assert.match(elements.nameError.textContent,/已经/);
add("<b>测试</b>");
assert.equal(elements.customNames.children[1].textContent,"<b>测试</b> ×");
elements.customNames.children[1].onclick();
elements.extraName.value=run('v3')?'骑行比赛':'骑行';
elements.all.onclick();last.onload();
assert.equal(elements.extraName.value,run('v3')?'骑行比赛':'骑行');
elements.extraName.onkeydown({key:'Enter',isComposing:true});
assert.equal(run("state.checks[0].custom.length"),1);
elements.extraName.onkeydown({key:'Enter',preventDefault(){}});
elements.extraName.value="打球";
elements.finish.onclick();
assert.equal(run("counts()[1]"),1);
assert.equal(run("read().checks[0].custom.join(',')"),run('v3')?"钓鱼,骑行比赛,打球":"钓鱼,骑行,打球");
assert.equal(run("resultData().pictures[0].review.custom.length"),3);
assert(!run("valid({...state,checks:{0:{done:false,tags:{},custom:['猫']}}})"));
assert(!run("valid({...state,checks:{0:{done:false,tags:{},custom:['AI','ai']}}})"));
assert(!run("valid({...state,checks:{0:{done:true,unknown:true,tags:{},custom:['骑行']}}})"));
if(run("followup")){
  assert.equal(run("method"),4);
  assert.equal(run("other"),2);
  assert(!run("valid({...state,key:D.parent})"));
}
assert(run("Object.values(read().checks[0].tags).every(v=>v==='no')"));
navs[2].onclick();
assert(run("valid(resultData())"));
assert(!run("JSON.stringify(resultData()).includes('file:')"));
assert.equal(elements.gallery.children.length,24);
elements.more.onclick();
assert.equal(run("page"),1);
elements.cut.value=run("bounds(method,topic)[1]");
elements.cut.oninput({target:elements.cut});elements.cut.onchange();
assert(run("valid(read())"));
assert.equal(elements.gallery.children.length,0);
elements.reset.onclick();
navs[3].onclick();
assert.equal(elements.body.children.length,2);
run("const s=resultData()");
assert(!run("valid({...s,key:'other'})"));
assert(!run("valid({...s,checks:{0:{done:true,tags:{},unknown:'false'}}})"));
assert(!run("valid({...s,checks:{0:{done:true,tags:{},extra:'x'}}})"));
assert(!run("valid({...s,checks:{0:{done:true,tags:{}}}})"));
assert(!run("valid({...s,cuts:s.cuts.map(c=>c.map(x=>333333))})"));
assert(run("valid(clean(s))"));
async function roundTrip(){
  let payload, link;
  context.Blob=Blob;
  context.URL={createObjectURL:blob=>{payload=blob;return 'blob:mock'},revokeObjectURL(){}};
  context.setTimeout=fn=>fn();
  const create=context.document.createElement;
  context.document.createElement=tag=>tag==='a'?(link={click(){this.clicked=true}}):create(tag);
  elements.export.onclick();
  assert(link.clicked);
  if(run('v3'))assert.match(link.download,/^标签快检-V3-/);
  const saved=await payload.text();
  assert(!saved.includes("file:///"));
  run("state=empty()");
  const importFile=file=>elements.file.onchange({target:{files:[file]}});
  await importFile(payload);
  assert.equal(run("JSON.stringify(resultData())"),JSON.stringify(JSON.parse(saved)));
  let refused=false;
  context.alert=()=>{refused=true};
  await importFile(new Blob([JSON.stringify({...JSON.parse(saved),key:'wrong-batch'})]));
  assert(refused);
  assert.equal(run("JSON.stringify(resultData())"),JSON.stringify(JSON.parse(saved)));
  console.log("review, persistence, range, pagination, comparison and JSON round trip checked");
}
roundTrip().catch(error=>{console.error(error);process.exitCode=1});
