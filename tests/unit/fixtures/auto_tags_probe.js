// Exercise the generated script with synthetic scores. No browser or filesystem URLs opened.
const fs = require("node:fs"), vm = require("node:vm"), assert = require("node:assert/strict");
const html = fs.readFileSync(0,"utf8");
const script = html.split("<script>")[1].split("</script>")[0];
const elements = {}, listeners = {}, stored = new Map();
const element = name => ({
  name, children:[], style:{},dataset:{},isConnected:true,
  setAttribute(k,v){this[k]=v},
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
 document:{querySelectorAll:()=>navs,createElement:element,getElementById:k=>elements[k]??=element(k),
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
run("for(let k=2;k<200;k++)answer('unsure')");
assert.equal(run("counts()[0]"),200);
navs[1].onclick();last.onload();
assert.equal(elements.finish.disabled,true);
assert.equal(run("counts()[1]"),0);
elements.unknown.onclick();elements.prev.onclick();last.onload();
assert.equal(elements.finish.disabled,true);
assert.equal(run("state.checks[0].unknown"),true);
for(const row of elements.list.children)row.children[1].children[1].onclick();
assert.equal(elements.finish.disabled,false);
elements.finish.onclick();
assert.equal(run("counts()[1]"),1);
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
console.log("review, persistence, range, pagination and comparison checked");
