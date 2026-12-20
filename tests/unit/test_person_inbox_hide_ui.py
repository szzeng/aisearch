"""Bounded DOM regression for per-face hiding in the personal inbox."""

import shutil
import subprocess
from pathlib import Path


def test_inbox_face_selection_paging_preview_and_hide_restore_keep_explicit_ids():
    node = shutil.which("node")
    assert node, "Node is required for the personal-page behavior check"
    script = r"""
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
// Keep real timer behavior during the scenario, then dispose its UI on completion.
const pendingTimers = new Set();
const testSetTimeout = (callback, delay, ...args) => {
  const timer = setTimeout(() => { pendingTimers.delete(timer); callback(...args); }, delay);
  pendingTimers.add(timer); return timer;
};
const testClearTimeout = timer => { clearTimeout(timer); pendingTimers.delete(timer); };
const disposeTimers = () => { for (const timer of pendingTimers) clearTimeout(timer); pendingTimers.clear(); };
class Element {
  constructor(tag) { this.tag=tag; this.children=[]; this.value=""; this.hidden=false; this.disabled=false;
    this.textContent=""; this.dataset={}; this.listeners={}; this.attributes={}; this.open=false;
    this.classList={add(){}}; }
  append(...items) { items.forEach(item=>{if(item&&typeof item==="object")item.parentNode=this;this.children.push(item);}); }
  replaceChildren(...items) { this.children.forEach(item=>item.parentNode=null);this.children=[];this.append(...items); }
  contains(item) { for(let current=item;current;current=current.parentNode)if(current===this)return true;return false; }
  setAttribute(key,value) { this.attributes[key]=value; }
  addEventListener(name,callback) { const prior=this.listeners[name];this.listeners[name]=prior?event=>{prior(event);return callback(event);}:callback; }
  fire(name,event={target:this,currentTarget:this,preventDefault(){},stopPropagation(){}}) { if(this.listeners[name]) return this.listeners[name](event); }
  querySelector(selector) { return this.children.find(item=>String(item.className||"").includes(selector.slice(1))); }
  focus() {} showModal() { this.open=true; } close() { this.open=false; }
}
const elements=new Map(), requests=[];
const get=id=>{if(!elements.has(id))elements.set(id,new Element("div"));return elements.get(id);};
get("pa-inbox-kind").value="all";
const faceA={face_id:"a".repeat(64),asset_id:1,organization_reason:"BORDERLINE",suggestions:[{person_id:17,name:"候选甲",thumbnail_url:null}]};
const faceB={face_id:"b".repeat(64),asset_id:2,organization_reason:"NO_MATCH",suggestions:[]};
const hiddenA={face_id:"c".repeat(64),asset_id:3,organization_reason:"BLURRY",suggestions:[]};
const hiddenB={face_id:"d".repeat(64),asset_id:4,organization_reason:"SMALL",suggestions:[]};
let groupPage=0, hiddenPage=0, confirmResult=true, failVisibility=false, restored=false;
const context={
  URL, URLSearchParams, crypto:{randomUUID:()=>"synthetic-request"}, setTimeout:testSetTimeout, clearTimeout:testClearTimeout,
  window:{confirm:()=>confirmResult,addEventListener(){},history:{pushState(){},replaceState(){}},location:{search:"",href:"http://local/persons"},AIPhotoInfo:{open(id){return {dialog:{open:true},setAsset(){},setPosition(){},setNavigationEnabled(){},close(){}};}}},
  document:{readyState:"loading",cookie:"ps_csrf=synthetic-csrf",addEventListener(){},
    getElementById:get,createElement:tag=>new Element(tag)},
  fetch:async(url,options)=>{
    requests.push({url,options}); let value={};
    if(url.startsWith("/api/v1/faces/inbox/hidden/groups/candidate%3A") && url.includes("/selection?")) {
      value={group_key:"candidate:17",overflow:false,faces:[hiddenA,hiddenB].map(face=>({...face,control_revision:0}))};
    } else if(url.startsWith("/api/v1/faces/inbox/groups/candidate%3A") && url.includes("/selection?")) {
      value={group_key:"candidate:17",overflow:false,faces:[faceA,faceB]};
    } else if(url.startsWith("/api/v1/faces/inbox/groups/candidate%3A")) {
      groupPage++;
      const cursor=new URL("http://local"+url).searchParams.get("cursor");
      value=cursor ? {faces:[faceB],has_more:false,next_cursor:null}
        : {faces:[faceA],has_more:true,next_cursor:"page-two"};
    } else if(url.startsWith("/api/v1/faces/inbox/groups?")) value={cards:[
      {type:"candidate_group",group_key:"candidate:17",candidate_name:"候选甲",photo_count:2,face:faceA},
    ],has_more:false,next_cursor:null};
    else if(url==="/api/v1/faces/inbox/summary") value={total:2,reasons:{BORDERLINE:1,NO_MATCH:1},held:0};
    else if(url.startsWith("/api/v1/faces/inbox/hidden/groups/candidate%3A")) {
      hiddenPage++;
      const cursor=new URL("http://local"+url).searchParams.get("cursor");
      value=cursor ? {faces:[hiddenB],has_more:false,next_cursor:null}
        : {faces:[hiddenA],has_more:true,next_cursor:"hidden-two"};
    } else if(url.startsWith("/api/v1/faces/inbox/hidden/groups?")) value={cards:restored?[]:[
      {type:"candidate_group",group_key:"candidate:17",candidate_name:"候选甲",photo_count:2,face:hiddenA},
    ],has_more:false,next_cursor:null};
    else if(url.startsWith("/api/v1/faces/inbox/hidden?")) value={faces:[{...hiddenA,ignore_state:"EXCLUDED"}],has_more:false,next_cursor:null};
    else if(url==="/api/v1/faces/inbox/visibility" && failVisibility) {
      return {ok:false,status:503,json:async()=>({code:"TEMPORARY"})};
    } else if(url==="/api/v1/faces/inbox/visibility") {
      const body=JSON.parse(options.body); if(!body.hidden) restored=true;
      value={hidden:body.hidden,face_count:body.face_ids.length,changed:body.face_ids.length};
    }
    else if(url.startsWith("/api/v1/assets/")) value={faces:[]};
    else value={persons:[],has_more:false,next_cursor:null};
    return {ok:true,json:async()=>value};
  },
};
let code=fs.readFileSync("src/photo_search/web/persons-albums.js","utf8");
  code=code.replace('  if (document.readyState === "loading")',
  '  globalThis.ui={state,directoryNavigationBusy,loadInbox,loadHiddenFaces,renderPeopleManagement,renderFaceManagement,submitInboxVisibility,setIgnoreState,setIgnoredObject,setLibraryView,enterIgnored};\n  if (document.readyState === "loading")');
vm.createContext(context);vm.runInContext(code,context);
const ui=context.ui,flush=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
  ui.state.inboxBatchMode=true;ui.state.hiddenBatchMode=true;ui.renderFaceManagement();
  await ui.loadInbox(false);const group=get("pa-inbox-cards").children[0];
  group.open=true;group.fire("toggle");await flush();
  const firstCard=group.querySelector(".pa-inbox-group-faces").children[0];
  const comparison=firstCard.children[0];assert(comparison,"face card has comparison layout");
  const avatar=comparison.children[0]&&comparison.children[0].children[0];assert(avatar,"face comparison has clickable avatar wrapper");
  const facePicture=avatar.children[0];assert(facePicture,"avatar wrapper contains the photo");
  assert.equal(firstCard.selectionButton.parentNode,firstCard,"checkbox is outside the clickable avatar wrapper");
  avatar.fire("click",{target:facePicture.children[0],currentTarget:avatar,preventDefault(){},stopPropagation(){}});
  assert.equal(ui.state.previewAssetId,faceA.asset_id,"avatar opens its photo in batch mode");
  assert.equal(ui.state.selectedInboxFaces.size,0,"opening a face photo does not select it");
  facePicture.fire("keydown",{target:facePicture,key:"Enter",preventDefault(){},stopPropagation(){}});
  assert.equal(ui.state.previewAssetId,faceA.asset_id,"keyboard activation also opens the face photo");
  const reference=comparison.children[1].children[0];
  firstCard.fire("click",{target:reference.children[0],shiftKey:false});
  assert.equal(ui.state.selectedInboxFaces.size,0,"reference avatar does not select its candidate face");
  firstCard.fire("click",{target:firstCard,shiftKey:false});
  assert.equal(ui.state.selectedInboxFaces.has(faceA.face_id),true,"the card body toggles face selection");
  ui.state.selectedInboxFaces.clear();
  firstCard.selectionButton.checked=true;firstCard.selectionButton.fire("change");
  assert.equal(ui.state.selectedInboxFaces.has(faceA.face_id),true);
  assert.equal(get("pa-inbox-cards").children[0],group);
  const more=group.querySelector(".pa-inbox-group-more");assert.equal(more.hidden,false);await more.fire("click");
  const secondCard=group.querySelector(".pa-inbox-group-faces").children[1];
  secondCard.selectionButton.checked=true;secondCard.selectionButton.fire("change");
  assert.deepEqual(Array.from(ui.state.selectedInboxFaces),[faceA.face_id,faceB.face_id]);
  assert.equal(get("pa-inbox-selection-count").textContent,"已选 2 / 500 张脸");
  const groupCalls=()=>requests.filter(r=>r.url.startsWith("/api/v1/faces/inbox/groups?")).length;
  const inboxCalls=groupCalls();
  group.open=false;group.fire("toggle");group.open=true;group.fire("toggle");await flush();
  assert.equal(groupCalls(),inboxCalls);assert.equal(ui.state.selectedInboxFaces.size,2);
  await secondCard.children[2].fire("click");
  assert.equal(ui.state.selectedInboxFaces.size,2); // Previewing the photo never selects a face.

  confirmResult=false;await ui.submitInboxVisibility(true);
  assert.equal(requests.filter(r=>r.url==="/api/v1/faces/inbox/visibility").length,0);
  assert.equal(ui.state.selectedInboxFaces.size,2);
  confirmResult=true;failVisibility=true;await ui.submitInboxVisibility(true,"EXCLUDED");
  assert.equal(ui.state.selectedInboxFaces.size,2);
  failVisibility=false;await ui.submitInboxVisibility(true,"EXCLUDED");
  const hideRequest=requests.filter(r=>r.url==="/api/v1/faces/inbox/visibility").at(-1);
  assert.deepEqual(JSON.parse(hideRequest.options.body),{face_ids:[faceA.face_id,faceB.face_id],hidden:true,ignore_state:"EXCLUDED"});
  assert.equal(hideRequest.options.headers["X-CSRF-Token"],"synthetic-csrf");
  assert.equal(ui.state.selectedInboxFaces.size,0);
  assert(requests.some(r=>r.url.startsWith("/api/v1/faces/inbox/groups?limit=30&kind=all&quality_view=clean")));

  ui.state.libraryNavigationReady=true;ui.state.libraryView="ignored";ui.state.ignoredObject="faces";ui.state.ignoreState="TEMPORARY";
  ui.state.inboxHiddenVisible=true;ui.state.hiddenBatchMode=true;ui.renderFaceManagement();await ui.loadHiddenFaces(false);
  assert(requests.some(r=>r.url.startsWith("/api/v1/faces/inbox/hidden/groups?limit=30&ignore_state=TEMPORARY")));
  const hiddenCards=get("pa-inbox-hidden-cards");
  const hiddenGroup=hiddenCards.children[0];
  assert.equal(hiddenGroup.groupKey,"candidate:17");
  hiddenGroup.children[0].fire("click"); // The group heading never selects every face.
  assert.equal(ui.state.selectedHiddenFaces.size,0);
  hiddenGroup.children[1].fire("click"); await flush();
  const hiddenGroupSelection=requests.filter(r=>r.url.startsWith("/api/v1/faces/inbox/hidden/groups/candidate%3A"));
  assert(hiddenGroupSelection.length===1&&hiddenGroupSelection[0].url.includes("/selection?")&&hiddenGroupSelection[0].url.includes("ignore_state=TEMPORARY"),"bulk-selecting a hidden candidate group uses one request scoped to the visible ignore state");
  assert.deepEqual(Array.from(ui.state.selectedHiddenFaces),[hiddenA.face_id,hiddenB.face_id]);
  ui.state.selectedHiddenFaces.clear();
  hiddenGroup.open=true;hiddenGroup.fire("toggle");await flush();
  hiddenGroup.querySelector(".pa-inbox-group-faces").children[0].selectionButton.checked=true;hiddenGroup.querySelector(".pa-inbox-group-faces").children[0].selectionButton.fire("change");
  const hiddenMore=hiddenGroup.querySelector(".pa-inbox-group-more");assert.equal(hiddenMore.hidden,false);await hiddenMore.fire("click");
  hiddenGroup.querySelector(".pa-inbox-group-faces").children[1].selectionButton.checked=true;hiddenGroup.querySelector(".pa-inbox-group-faces").children[1].selectionButton.fire("change");
  assert.deepEqual(Array.from(ui.state.selectedHiddenFaces),[hiddenA.face_id,hiddenB.face_id]);
  const ignoredCard=hiddenGroup.querySelector(".pa-inbox-group-faces").children[0],ignoredAvatar=ignoredCard.children[0].children[0].children[0];
  ui.state.hiddenBatchMode=false;
  ignoredAvatar.fire("click",{target:ignoredAvatar.children[0],currentTarget:ignoredAvatar,preventDefault(){},stopPropagation(){}});
  assert.equal(ui.state.previewAssetId,hiddenA.asset_id,"ignored-face avatar still previews its source in ordinary browsing");
  ui.state.hiddenBatchMode=true;
  assert.equal(ignoredCard.selectionButton.parentNode,ignoredCard,"ignored-face checkbox sits outside the avatar");
  const selectedBeforeAvatar=Array.from(ui.state.selectedHiddenFaces);
  const anchorBeforeAvatar=ui.state.selectAnchors.get("faces:hidden:list");
  ignoredAvatar.fire("click",{target:ignoredAvatar.children[0],currentTarget:ignoredAvatar,shiftKey:false,preventDefault(){},stopPropagation(){}});
  assert.equal(ui.state.previewAssetId,hiddenA.asset_id,"ignored-face avatar previews while managing");
  assert.deepEqual(Array.from(ui.state.selectedHiddenFaces),selectedBeforeAvatar,"avatar preview leaves the hidden-face selection intact");
  assert.equal(ui.state.selectAnchors.get("faces:hidden:list"),anchorBeforeAvatar,"avatar preview leaves the hidden-face range anchor intact");
  const secondIgnoredCard=hiddenGroup.querySelector(".pa-inbox-group-faces").children[1];
  secondIgnoredCard.fire("click",{target:secondIgnoredCard,shiftKey:false});
  assert.equal(ui.state.selectedHiddenFaces.has(hiddenB.face_id),false,"the ignored-face card body toggles selection");
  secondIgnoredCard.fire("click",{target:secondIgnoredCard,shiftKey:false});
  assert.equal(ui.state.selectedHiddenFaces.has(hiddenB.face_id),true);
  await ui.submitInboxVisibility(false);
  const restoreRequest=requests.filter(r=>r.url==="/api/v1/faces/inbox/visibility").at(-1);
  assert.deepEqual(JSON.parse(restoreRequest.options.body),{face_ids:[hiddenA.face_id,hiddenB.face_id],hidden:false,ignore_state:"TEMPORARY"});
  assert.equal(ui.state.selectedHiddenFaces.size,0);
  assert(hiddenPage>=2);
  ui.state.ignoreState="EXCLUDED";await ui.loadHiddenFaces(false);
  assert(requests.some(r=>r.url.startsWith("/api/v1/faces/inbox/hidden?limit=30&ignore_state=EXCLUDED")),"excluded mode uses the flat, explicitly filtered endpoint");
  assert(!requests.some(r=>r.url.startsWith("/api/v1/faces/inbox/hidden/groups?limit=30&ignore_state=EXCLUDED")),"excluded mode never requests grouped candidates");
  assert.equal(get("pa-inbox-hidden-cards").children[0].groupKey,undefined,"excluded faces render as flat cards");
  assert(!code.includes("查看整张照片"),"inbox face cards do not render a duplicate full-photo button");
  ui.enterIgnored("faces");await flush();
  assert.equal(ui.state.libraryView,"ignored");assert.equal(ui.state.ignoreState,"TEMPORARY","opening ignored resets to temporary");
  ui.setIgnoredObject("people");await flush();
  const peopleRequest=requests.filter(r=>r.url.startsWith("/api/v1/persons/browse?")).at(-1);
  assert(peopleRequest.url.includes("visibility=hidden")&&peopleRequest.url.includes("ignore_state=TEMPORARY"),"ignored people includes named and unnamed hidden persons with explicit state");
  ui.setIgnoredObject("faces");await flush();
  assert.equal(ui.state.selectedPeople.size,0,"switching ignored object clears the other object selection");
  ui.state.libraryView="ignored";ui.state.ignoredObject="people";ui.state.hiddenView=true;ui.state.ignoreState="TEMPORARY";
  ui.state.writing=false;ui.state.pendingWrite=null;ui.state.visibilityBusy=false;ui.state.faceVisibilityBusy=false;ui.state.collectionActionBusy=false;ui.state.collectionPeopleBusy=false;
  assert.equal(ui.directoryNavigationBusy(),false,"fixture has no in-flight directory mutation");
  assert.equal(ui.state.libraryView,"ignored");assert.equal(ui.state.ignoreState,"TEMPORARY");
  get("pa-cards").append(new Element("div"));
  const switchPeopleState=ui.setIgnoreState("EXCLUDED");
  assert.equal(ui.state.ignoreState,"EXCLUDED","ignored status updates synchronously");
  assert.equal(get("pa-cards").children.length,0,"changing ignored-person status clears the old filtered cards immediately");
  await switchPeopleState;await flush();
  ui.setIgnoredObject("faces");await flush();
  ui.setIgnoreState("EXCLUDED");await flush();
  const excludedRequest=requests.filter(r=>r.url.startsWith("/api/v1/faces/inbox/hidden?")).at(-1);
  assert(excludedRequest.url.includes("ignore_state=EXCLUDED"),"status switch reloads the flat excluded page");
  assert.equal(get("pa-ignored-excluded").attributes["aria-pressed"],"true","selected status stays in sync with the filtered page");
  // A snapshot belonging to TEMPORARY must be used even after the previous DOM showed EXCLUDED.
  const savedAnchor="candidate:17";
  ui.state.inboxRestorePosition={y:0,anchors:[{key:savedAnchor,top:0}]};
  ui.state.ignoreState="TEMPORARY";ui.state.hiddenBinding="EXCLUDED";
  await ui.loadHiddenFaces(false);await flush();
  const restoredRequest=requests.filter(r=>r.url.startsWith("/api/v1/faces/inbox/hidden/groups?")).at(-1);
  assert.equal(new URL("http://local"+restoredRequest.url).searchParams.get("anchor"),savedAnchor,"saved state-specific anchor survives a different prior binding");
  // A delayed group reopen cannot overwrite the newly selected ignore filter.
  restored=false;ui.state.ignoreState="TEMPORARY";let releaseOld;const originalFetch=context.fetch;
  context.fetch=async(url,options)=>{
    if(url.startsWith("/api/v1/faces/inbox/hidden/groups/candidate%3A")&&!url.includes("/selection?"))
      return await new Promise((_resolve,reject)=>{releaseOld=()=>reject(Object.assign(new Error("aborted"),{name:"AbortError"}));});
    return originalFetch(url,options);
  };
  await ui.loadHiddenFaces(false,["candidate:17"]);await flush();
  const oldGroup=get("pa-inbox-hidden-cards").children[0];
  const oldRefresh=oldGroup.openGroup();await flush();assert(releaseOld);
  await ui.setIgnoreState("EXCLUDED");await flush();
  ui.state.hiddenConfirmationsPending=true;const latestCursor=ui.state.inboxHiddenCursor, latestHidden=get("pa-inbox-hidden-more").hidden;
  releaseOld();await oldRefresh;assert.equal(ui.state.inboxHiddenCursor,latestCursor);
  assert.equal(get("pa-inbox-hidden-more").hidden,latestHidden);assert.equal(ui.state.hiddenConfirmationsPending,true);
})().finally(disposeTimers).catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr
