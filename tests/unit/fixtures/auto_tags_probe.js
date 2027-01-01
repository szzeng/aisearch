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
assert.equal(run("read().answers[1]"),run('reasons161')?"no_adult_woman":"no");
if(run('reasons161')){
  assert.match(elements.choices.children[0].content,/有成年女性，但不符合我的审美/);
  assert.match(elements.choices.children[1].content,/没有成年女性/);
  assert.match(elements.choices.children[2].content,/看不清或无法判断/);
  assert.equal(run("resultData().judgments[0].reason"),"unsure");
  assert.equal(run("resultData().judgments[2].reason"),null);
  assert(!run("valid({...state,answers:{0:'yes'}})"));
  assert(!run("valid({...state,answers:{0:'no'}})"));
}
elements.prev.onclick();last.onload();arrow("ArrowLeft");
assert.equal(run("counts()[0]"),2);
assert.equal(run("read().answers[1]"),run('reasons161')?"not_preferred":"yes");
run("for(let k=2;k<D.tasks.length;k++)answer('unsure')");
assert.equal(run("counts()[0]"),run("D.tasks.length"));
if(run('deltaReview')){
  assert(run('valid(read()) && !D.scores && D.tasks.length===16 && D.links.length===16'));
  assert(run("D.tasks.every(([i,j],k)=>i===k && D.tasks[k].length===2 && ['T030','T156'].includes(D.ids[j]))"));
  assert(run("resultData().judgments.every((r,k)=>r.photo===k+1 && r.topic===D.names[D.tasks[k][1]] && r.answer===state.answers[k])"));
  assert.match(elements.main.content,/主题对照/);
  assert.match(elements.end.content,/导出判断/);
  for(const n of navs.slice(1)){assert.equal(n.hidden,true);n.onclick();assert.equal(run('tab'),0)}
}else if(run('supplement')){
  assert(run('valid(read()) && !D.scores && D.tasks.length===9 && D.links.length===7'));
  assert.equal(run('resultData().topicIds.length'),4);
  assert(run("resultData().judgments.every((r,k)=>r.photo===D.tasks[k][0]+1 && r.topic===D.names[D.tasks[k][1]] && r.answer===state.answers[k])"));
  const paired=run('D.tasks.findIndex(([i],k)=>D.tasks[k+1]?.[0]===i)');
  assert(paired>=0);
  run('move('+paired+')');
  assert.match(elements.main.content,/本图第 1 \/ 2 项/);
  const before=elements.question.content;
  const thumbnail=last.src;
  elements.skip.onclick();
  assert.equal(last.src,thumbnail);
  assert.notEqual(elements.question.content,before);
  assert.match(elements.main.content,/本图第 2 \/ 2 项/);
  assert.match(elements.end.content,/导出判断/);
  for(const n of navs.slice(1)){assert.equal(n.hidden,true);n.onclick();assert.equal(run('tab'),0)}
}else if(run('focus161')){
  assert.equal(navs[1].hidden,true);
  assert.equal(run('resultData().topicIds.at(-1)'),'T161');
  assert.equal(run('D.names[topic]'),'美女');
  if(run('blind161')){
    if(run('reasons161')){
      assert.equal(run('D.tasks.length'),13);
      assert(run("resultData().judgments.every((q,k)=>!('answer' in q) && q.reason===state.answers[k])"));
    }else assert(run('D.tasks.length>=40 && D.tasks.length<=60'));
    assert(run('!D.scores && !D.methods.length && !D.cuts.length && D.links.length===D.tasks.length'));
    assert(run('D.tasks.every(([i,j],k)=>i===k && j===0)'));
    assert(run("resultData().judgments.every((q,k)=>q.photo===k+1 && q.band===undefined)"));
    for(const n of navs.slice(1)){assert.equal(n.hidden,true);n.onclick();assert.equal(run('tab'),0)}
  }else assert.equal(run('D.tasks.length'),32);
  assert.equal(run('resultData().pictures.length'),0);
  assert(run('valid(read())'));
  assert(!run("valid({...state,checks:{0:{done:true,tags:{}}}})"));
  assert(!run("valid({...state,pos:[0,1]})"));
  navs[1].onclick();
  assert.equal(run('tab'),0);
  assert.match(elements.end.content,run('reasons161')?/导出原因/:/导出判断/);
}else{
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
}
navs[2].onclick();
assert(run("valid(resultData())"));
assert(!run("JSON.stringify(resultData()).includes('file:')"));
if(!run('hideScores')){
if(run('round2&&!focus161')){
  assert.equal(run('method'),4);
  assert.equal(run('other'),2);
  assert(!run("valid({...state,key:D.parent})"));
  run("topic=D.names.indexOf('日出');go(2)");
  elements.cut.value=run("bounds(4,topic)[0]");
  elements.cut.oninput({target:elements.cut});
  assert(run("ranked(4).filter(i=>hit(i,4)).every(i=>D.gate[topic].includes(i))"));
  assert(run("ranked(4).slice(0,D.gate[topic].length).every(i=>hit(i,4))"));
  run("mode='edge';go(2)");
  assert.equal(elements.gallery.children.length,run('Math.min(12,D.gate[topic].length)'));
  run("topic=D.names.indexOf('截图');go(2)");
  assert(elements.cut.disabled);
  assert.equal(elements.gallery.children.length,0);
  assert(run("D.random.every(i=>!suggestions(i).includes(topic))"));
  run("mode='all';go(2)");
  assert.match(elements.gallery.children[0].children[1].content,/本轮暂停/);
  run("mode='top';topic=D.names.indexOf('人像');go(2)");
}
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
}
run("const s=resultData()");
assert(!run("valid({...s,key:'other'})"));
assert(!run("valid({...s,checks:{0:{done:true,tags:{},unknown:'false'}}})"));
assert(!run("valid({...s,checks:{0:{done:true,tags:{},extra:'x'}}})"));
assert(!run("valid({...s,checks:{0:{done:true,tags:{}}}})"));
if(run('hideScores'))assert(!run("valid({...s,cuts:[[333333]]})"));
else assert(!run("valid({...s,cuts:s.cuts.map(c=>c.map(x=>333333))})"));
assert(run("valid(clean(s))"));
async function roundTrip(){
  let payload, link;
  context.Blob=Blob;
  context.URL={createObjectURL:blob=>{payload=blob;return 'blob:mock'},revokeObjectURL(){}};
  context.setTimeout=fn=>fn();
  const create=context.document.createElement;
  context.document.createElement=tag=>tag==='a'?(link={click(){this.clicked=true}}):create(tag);
  if(run('questionsOnly')) elements.continue.onclick(); else elements.export.onclick();
  assert(link.clicked);
  if(run('deltaReview'))assert.equal(link.download,run("'标签对照-V3-R3-'+D.key.slice(0,8)+'-16.json'"));
  else if(run('supplement'))assert.equal(link.download,run("'标签补评-V3-R3-'+D.key.slice(0,8)+'-9.json'"));
  else if(run('reasons161'))assert.equal(link.download,run("'标签补充-T161-'+D.key.slice(0,8)+'-13.json'"));
  else if(run('blind161'))assert.equal(link.download,run("'标签快检-T161-R2-'+D.key.slice(0,8)+'-'+D.tasks.length+'.json'"));
  else if(run('focus161'))assert.match(link.download,/^标签快检-T161-[a-f0-9]{8}-32\.json$/);
  else if(run('v3'))assert.match(link.download,/^标签快检-V3-/);
  if(run('round2&&!focus161'))assert.match(link.download,/^标签快检-V3-R2-/);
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
