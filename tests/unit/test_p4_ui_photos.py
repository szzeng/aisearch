"""Focused photo timeline controls and scope-local state checks for PHOTOS-B."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "src" / "photo_search" / "web"


def test_advanced_filter_preserves_exact_memory_range_until_dates_are_edited() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r"""
const fs=require("fs"), vm=require("vm"), assert=require("assert/strict");
const app=fs.readFileSync("src/photo_search/web/app.js","utf8");
const start=app.indexOf("  function updateAdvancedSummary()"),end=app.indexOf("  function showTimelineEmptyMessage(",start);
assert.ok(start>=0 && end>start);
const nodes={"browse-filter-error":{textContent:""},"browse-filter-summary":{textContent:""},
 "browse-video-codec":{value:"h264"},"browse-resolution":{value:"all"},
 "browse-duration-min":{value:""},"browse-duration-max":{value:""},"browse-media-type":{value:"all"}};
const state={browse:{advanced:{},captureFrom:"2024-01-02T01:15:00",captureTo:"2024-01-03T01:15:00",dateDraftDirty:false}};
const els={browseCaptureFrom:{value:"",validity:{valid:true}},browseCaptureTo:{value:"",validity:{valid:true}}};
nodes["browse-duration-min"].validity = nodes["browse-duration-max"].validity = {valid:true}; let opens=0;
const context={state,els,window:{clearTimeout(){}},document:{getElementById:id=>nodes[id]},Date,Number,Object,Boolean,
 showBrowseMode:()=>opens++};
vm.runInNewContext(app.slice(start,end),context);
context.applyAdvancedFilters(false);
assert.equal(state.browse.captureFrom,"2024-01-02T01:15:00");
assert.equal(state.browse.captureTo,"2024-01-03T01:15:00");
assert.equal(state.browse.advanced.video_codec,"h264");assert.equal(nodes["browse-media-type"].value,"video");
els.browseCaptureFrom.value="2024-03-01";els.browseCaptureTo.value="2024-03-02";state.browse.dateDraftDirty=true;
context.applyAdvancedFilters(false);
assert.equal(state.browse.captureFrom,"2024-03-01T00:00:00");assert.equal(state.browse.captureTo,"2024-03-03T00:00:00");
els.browseCaptureFrom.value="2024-03-05";state.browse.dateDraftDirty=true;
context.applyAdvancedFilters(false);assert.equal(opens,2,"invalid draft must not replace effective results");
assert.equal(state.browse.captureFrom,"2024-03-01T00:00:00");assert.match(nodes["browse-filter-error"].textContent,/无效/);
els.browseCaptureFrom.value="2024-03-01"; nodes["browse-duration-min"].value="1.5";
context.applyAdvancedFilters(false); assert.equal(state.browse.advanced.duration_min_ms,1500);
assert.equal(opens,3); context.applyAdvancedFilters(false); assert.equal(opens,3,"same filters do not reload");
els.browseCaptureFrom.value="10000-01-01"; els.browseCaptureTo.value="";state.browse.dateDraftDirty=true;
context.applyAdvancedFilters(false); assert.equal(opens,3); assert.equal(state.browse.captureFrom,"2024-03-01T00:00:00");
"""
    result = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_reapplying_cleared_capture_range_reopens_timeline_scope() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const app=fs.readFileSync("src/photo_search/web/app.js","utf8");
const begin=app.indexOf("  function showBrowseMode("),end=app.indexOf("  function loadBrowse(",begin);
const element=()=>({hidden:false,setAttribute(){},classList:{add(){},remove(){}}});
const els={};for(const key of ["assetGrid","browseTimeline","browseListView","browseShowTimeline","browseShowRandom",
 "browseListFilters","browseRandomControls","browseRandomState","browseTimelineNote","browseCaptureFrom","browseCaptureTo"]) els[key]=element();
const controls={"browse-media-type":{value:"all"},"browse-timeline-retry":element()};
const state={browse:{scope:"all",mode:"timeline",sourceId:"",advanced:{},captureFrom:"2024-01-01T00:00:00",
 captureTo:"2024-02-01T00:00:00",returnPending:false,timelineMount:null}};
let adapter, changed=[];
const window={PhotoTimeline:{mount:options=>{adapter=options.adapter;return {resume(){},setScope(scope){changed.push(scope);}};}}};
const context={state,els,window,document:{getElementById:id=>controls[id]},Number,Object,JSON,
 timelineRenderAsset(){},restoreBrowseTimelinePosition(){},updateAdvancedSummary(){},cancelAdvancedFilterTimer(){}};
vm.runInNewContext(app.slice(begin,end),context);
context.showBrowseMode("timeline");
adapter.onCaptureRangeCleared();
state.browse.captureFrom="2024-01-01T00:00:00";state.browse.captureTo="2024-02-01T00:00:00";
context.showBrowseMode("timeline");
assert.equal(changed.length,1);assert.equal(changed[0].effective_from,"2024-01-01T00:00:00");
assert.equal(changed[0].effective_to_exclusive,"2024-02-01T00:00:00");
"""
    result = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_photos_default_to_timeline_and_keep_filters_and_management_actions() -> None:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    app = (WEB / "app.js").read_text(encoding="utf-8")
    styles = (WEB / "styles.css").read_text(encoding="utf-8")
    timeline_styles = (WEB / "photo-timeline.css").read_text(encoding="utf-8")

    assert 'class="view photos-page"' in html
    assert 'id="browse-show-list"' not in html
    assert 'id="browse-show-timeline" aria-pressed="true"' in html
    assert 'id="browse-show-random" aria-pressed="false">随机浏览</button>' in html
    assert 'id="browse-list-filters" hidden' in html
    assert 'id="browse-list-time-hint"' not in html
    assert 'id="browse-time-policy" class="browse-time-policy hint"' in html
    assert "拍摄时间”来自可信的照片或视频元数据" in html
    assert "使用文件创建时间和修改时间中较早的有效值作为“推定时间”" in html
    assert "时间轴可按拍摄或加入图库时间浏览" not in html
    assert 'if (els.browseTimePolicy) els.browseTimePolicy.hidden = favorites || state.browse.mode === "random";' in app
    assert ".browse-controls #browse-list-filters[hidden] {\n  display: none;\n}" in timeline_styles
    assert 'photo-timeline.css?v=p4-auto-restore-a-1' in html
    assert 'class="view gallery-management-page"' in html
    assert '查看完整校验扫描' not in html  # Management stays in the per-source details.
    assert 'mode: "timeline"' in app
    assert "onRequest: function ()" in app and "timelineEmptyParams = null" in app
    assert 'id="browse-filter-apply"' not in html and 'id="browse-filter-clear"' in html
    assert "browseCaptureFrom" in app and "function loadListWindow" not in app
    assert 'timelineView: (state.browse.mode === "timeline" || state.browse.mode === "folder")' in app and "returnContext.timelineView" in app
    assert 'snapshot.mode === "timeline" || snapshot.mode === "folder" ? String(snapshot.timelineReturnAnchor || "") : ""' in app
    assert 'id="favorites-reload"' in html
    assert 'data-shell-page="favorites" href="/?view=favorites"' in html
    assert 'request("/favorites?" + query.toString(), {signal:signal})' in app
    assert 'params.get("view") === "favorites"' in app
    assert 'state.browse.scope === "favorites"' in app
    assert "source-primary-actions" in app and "source-primary" in app
    assert 'method: "PATCH"' in app and 'body: { display_name: name }' in app
    assert 'request("/library/refresh"' in app
    assert 'request("/sources/" + encodeURIComponent(sourceId) + "/scan", { method: "POST" })' in app
    assert 'item.filename || "文件信息不可用"' not in app
    assert 'window.PhotoTimeline.locationNode(item, "photo-timeline__directory", folder)' in app
    assert 'card.title = directory' not in app  # Full relative path belongs on the location line only.
    assert '.photo-timeline__directory' in (WEB / 'photo-info.js').read_text(encoding='utf-8')
    assert 'item.directory_path' not in app.split('function timelineRenderAsset', 1)[1].split('function ', 1)[0]
    assert ".photo-timeline__filename" in timeline_styles and "text-overflow: ellipsis" in timeline_styles
    assert ".photos-page .browse-mode-controls" in styles
    assert ".gallery-management-page" in styles
    assert ".photo-timeline__buckets" in timeline_styles
    assert 'element("button", "photo-timeline__summary-retry"' in (WEB / "photo-timeline.js").read_text(encoding="utf-8")
    assert "按加入图库日期" in (WEB / "photo-timeline.js").read_text(encoding="utf-8")


def test_gallery_management_sections_keep_existing_controls_and_order() -> None:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    app = (WEB / "app.js").read_text(encoding="utf-8")
    styles = (WEB / "styles.css").read_text(encoding="utf-8")

    overview = html.index('id="management-overview"')
    sources = html.index('id="gallery-sources-panel"')
    model = html.index('id="search-model-panel"')
    maintenance = html.index('class="management-panel maintenance-management-panel"')
    assert overview < sources < model < maintenance
    for element_id in (
        "sources-status", "active-search-model", "sources-list",
        "source-form", "source-name", "source-root", "build-all-library", "refresh-library",
        "embedding-provider-list", "storage-management-details",
    ):
        assert f'id="{element_id}"' in html
    assert '已登记 " + state.sources.length + " 个照片来源。' in app
    assert ".management-overview" in styles and ".gallery-sources-panel" in styles


def test_timeline_preferences_are_global_and_date_state_stays_with_source_scope() -> None:
    node = shutil.which("node")
    assert node is not None, "Node is required for the synthetic timeline behavior check"
    script = r"""
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
class Element {
  constructor(tag) {
    this.tagName=tag; this.children=[]; this.events={}; this.attrs={}; this.dataset={}; this.style={};
    this.value=""; this.hidden=false; this.textContent=""; this.className="";
    this.classList={add:n=>{if(!this.className.split(" ").includes(n))this.className=(this.className+" "+n).trim();},
      remove:n=>{this.className=this.className.split(" ").filter(v=>v!==n).join(" ");},
      contains:n=>this.className.split(" ").includes(n),
      toggle:(n,on)=>{if(on)this.classList.add(n);else this.classList.remove(n);}};
  }
  append(...nodes){nodes.forEach(n=>{if(n){this.children.push(n);n.parent=this;}});}
  appendChild(n){this.append(n);return n;}
  replaceChildren(...nodes){this.children=[];this.textContent="";this.append(...nodes);}
  replaceChild(next,old){const i=this.children.indexOf(old);if(i>=0){this.children[i]=next;next.parent=this;}return old;}
  addEventListener(name,fn){this.events[name]=fn;}
  removeEventListener(name){delete this.events[name];}
  fire(name){if(this.events[name])this.events[name]({target:this,currentTarget:this,preventDefault(){}});}
  setAttribute(k,v){this.attrs[k]=String(v);}
  getAttribute(k){return this.attrs[k]||null;}
  getBoundingClientRect(){return {top:10,bottom:150,height:140};}
  scrollIntoView(){}
  querySelectorAll(selector){
    const cls=selector.startsWith(".")?selector.slice(1):null, found=[];
    const visit=n=>{for(const child of n.children){if(cls&&child.classList.contains(cls))found.push(child);visit(child);}};
    visit(this);return found;
  }
  querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
}
const storage=new Map([["photo-timeline.preferences.v1",JSON.stringify({timeBasis:"library",groupBy:"month"})]]);
const requests=[];
const opened=[];
let catalogRevision=1;
const window={AIPhotoTime:{format:value=>String(value||"")},innerHeight:900,localStorage:{getItem:k=>storage.get(k)||null,setItem:(k,v)=>storage.set(k,v)},
  addEventListener(){},removeEventListener(){},scrollBy(){},requestAnimationFrame:fn=>fn()};
const document={cookie:"",createElement:tag=>new Element(tag)};
const pageItem=(id,anchor,key,state="trusted")=>({asset_id:id,anchor,group_key:key,date_state:state,
  display_time:key||"加入图库日期",time_label:"照片日期",thumbnail_url:"data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg'/>"});
const fetch=async path=>{
  requests.push(String(path));
  const url=new URL(String(path),"http://local");
  if(url.pathname.endsWith("/timeline/periods"))return{ok:true,json:async()=>({years:[{year:2022,count:2}],months:[{month:2,count:2}],counts:{effective_total:2,trusted:2,unknown:0,pending:0},catalog_filter_revision:catalogRevision})};
  const kind=url.searchParams.get("kind"),source=url.searchParams.get("source_id"),bucket=url.searchParams.get("bucket");
  const anchor=source?"source-asset":"all-asset";
  const row=bucket==="unknown"?pageItem(2,"unknown-asset",null,"unknown"):pageItem(source?3:1,anchor,"2022-02-28");
  return{ok:true,json:async()=>({assets:[row],next_cursor:null,catalog_filter_revision:catalogRevision})};
};
const context={window,document,fetch,URLSearchParams,AbortController,URL,Promise,console,CSS:{escape:String},setTimeout,clearTimeout};
vm.createContext(context);vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),context);
const host=new Element("div"),mount=context.window.PhotoTimeline.mount({host,scope:{kind:"all"},adapter:{
  renderAsset:item=>{const card=new Element("button");card.className="photo-timeline__card";card.dataset.assetId=String(item.asset_id);return card;},
  onOpen:item=>opened.push(item.asset_id)
}});
const settle=async()=>{for(let i=0;i<8;i++)await Promise.resolve();await new Promise(resolve=>setTimeout(resolve,0));};
const find=(selector)=>host.querySelector(selector);
(async()=>{
  await settle();
  // Exercise bounded viewer paging with strict scope invalidation independently of the grid.
  const viewerHost=new Element("div"), rows=Array.from({length:160},(_,i)=>pageItem(i+1,String(i+1),"2022-02-28"));
  const calls=[]; let holdRecovery=false, releaseRecovery, holdPrefetch=false, releasePrefetch, rejectThumbnail=false, holdThumbnail=false, releaseThumbnail, rejectMain=false, failPrefetch=false;
  const viewerMount=context.window.PhotoTimeline.mount({host:viewerHost,scope:{kind:"all"},adapter:{
    fetchPage:async params=>{calls.push(params);if(holdThumbnail&&Number(params.limit)===10)await new Promise(resolve=>{releaseThumbnail=resolve;});if((rejectThumbnail&&Number(params.limit)===10)||(rejectMain&&Number(params.limit)===50)){const error=new Error("stale");error.status=409;throw error;}if((params.anchor || params.cursor) && holdRecovery) await new Promise(resolve=>{releaseRecovery=resolve;});if(params.cursor && holdPrefetch) await new Promise(resolve=>{releasePrefetch=resolve;});if(params.cursor && failPrefetch) throw new Error("network failed");const size=Number(params.limit)||50;let assets=rows.slice(0,size), previous_cursor=null,next_cursor=String(size);
      if(params.before_cursor){const at=Number(params.before_cursor)-1;assets=rows.slice(Math.max(0,at-size),at);previous_cursor=at>size?assets[0].anchor:null;next_cursor=null;}
      else if(params.cursor){const at=Number(params.cursor);assets=rows.slice(at,at+size);next_cursor=at+size<rows.length?assets.at(-1).anchor:null;}
      return {assets,next_cursor,previous_cursor,catalog_filter_revision:1};},
    renderAsset:item=>{const card=new Element("button");card.className="photo-timeline__card";return card;}
  }});
  await settle();
  let shown=80, enabled=[];
  const viewer={dialog:{open:true},setPosition(){},setNavigationEnabled:(a,b)=>{enabled=[a,b];},setAsset:id=>{shown=Number(id);},setNote(){}};
  const nav=viewerMount.viewerNavigation(rows[79]); nav.bind(viewer); await settle();
  assert.equal(calls.filter(p=>p.before_cursor).length,1);assert.equal(calls.filter(p=>p.cursor).length,1);
  assert.equal(nav.getWindow().length,21);assert.deepEqual(enabled,[true,true]);
  holdPrefetch=true;
  nav.select("120"); await settle();
  assert.equal(calls.filter(p=>p.cursor).length,2,"approaching the end starts the next page before reaching the boundary");
  assert.equal(shown,120);
  await nav.next(); assert.equal(shown,121,"cached photos remain navigable while prefetch is in flight");
  await nav.next(); assert.equal(shown,122);
  assert.equal(calls.filter(p=>p.cursor).length,2,"prefetch does not queue duplicate page requests");
  holdPrefetch=false;releasePrefetch();await settle();
  nav.select("112");assert.equal(shown,112);
  nav.select("102");assert.equal(shown,102);
  nav.select("92");assert.equal(shown,92);
  nav.select("89"); assert.equal(shown,89,"thumbnail selection preserves timeline order and identity");
  nav.previous(); assert.equal(shown,88,"previous follows the same adapter");
  const savedQuery=viewerHost.querySelector, liveCard={scrollIntoView(){this.scrolled=true;}};
  viewerHost.querySelector=selector=>selector.includes('.photo-timeline__item[data-asset-id="88"]')?{firstElementChild:liveCard}:savedQuery.call(viewerHost,selector);
  const generationBeforeReturn=viewerMount.snapshot().generation;
  assert.equal(await viewerMount.restoreViewerAsset(88,"88"),liveCard);
  assert.equal(liveCard.scrolled,true,"an existing card is restored directly");
  assert.equal(viewerMount.snapshot().generation,generationBeforeReturn,"direct return does not reset the timeline");
  viewerHost.querySelector=savedQuery;
  viewer.dialog.open=false; const last=nav.current(); assert.equal(last.asset_id,88);
  assert.equal(nav.valid(),true,"closed viewer retains valid scope for return positioning");
  nav.dispose(); const reopened={...viewer,dialog:{open:true}};
  assert.equal(nav.reopen(reopened,88),true,"same scope and revision can restore the disposed viewer");
  await settle(); await nav.next(); assert.equal(shown,89,"reopened viewer can navigate again");
  reopened.dialog.open=false;nav.dispose();
  viewerHost.querySelector=()=>null; holdRecovery=true;
  const recovery=viewerMount.restoreViewerAsset(89,"89");
  const afterForward={...viewer,dialog:{open:true}}, recoveringNav=nav.reopen(afterForward,89);
  assert.ok(recoveringNav && typeof recoveringNav.then==="function","Forward waits for an in-flight anchor recovery");
  holdRecovery=false;releaseRecovery();await recovery;
  assert.equal(await recoveringNav,true,"same scope is rebound after anchor recovery completes");
  await settle();
  const beforeWalk=calls.filter(p=>p.before_cursor).length;
  for(let i=0;i<55;i++) await nav.previous();
  assert.equal(shown,34,"reverse navigation crosses the retained page boundary in original order");
  assert.ok(calls.filter(p=>p.before_cursor).length>beforeWalk,"crossing the boundary requests an earlier page");
  for(let i=0;i<55;i++) await nav.next();assert.equal(shown,89,"forward navigation returns to the original asset");
  const axisSignal=new AbortController(), axisInitial=await nav.getThumbnailWindow("89",axisSignal.signal);
  assert.deepEqual(Array.from(axisInitial.items,x=>x.asset_id),Array.from({length:21},(_,i)=>79+i));
  let edge="99";
  for(let i=0;i<5;i++) { const page=await nav.extendThumbnailWindow(1,edge,10,axisSignal.signal);edge=String(page.items.at(-1).asset_id); }
  assert.equal(edge,"149");assert.equal(shown,89,"thumbnail paging does not move the main photo");
  nav.select("149");assert.equal(shown,149,"selection works beyond the main navigation window");
  const farViewer={...viewer,dialog:{open:true}}, farNav=viewerMount.viewerNavigation(rows[4]);farNav.bind(farViewer);await settle();
  const farInitial=await farNav.getThumbnailWindow("5",new AbortController().signal);
  assert.equal(farInitial.items.length,21,"initial window fills from the available side near a boundary");
  let farEdge=String(farInitial.items.at(-1).asset_id), farPage;
  for(let i=0;i<12;i++){farPage=await farNav.extendThumbnailWindow(1,farEdge,10,new AbortController().signal);farEdge=String(farPage.items.at(-1).asset_id);}
  assert.equal(farEdge,"141");farNav.select("141");assert.equal(shown,141,"selection can relocate beyond records retained by the main viewer");
  farViewer.dialog.open=false;farNav.dispose();
  const staleViewer={...viewer,dialog:{open:true}},staleNav=viewerMount.viewerNavigation(rows[49]);staleNav.bind(staleViewer);await settle();
  rejectThumbnail=true;await assert.rejects(staleNav.getThumbnailWindow("50",new AbortController().signal));rejectThumbnail=false;
  assert.equal(staleNav.valid(),false,"stale thumbnail cursor invalidates viewer navigation");
  staleViewer.dialog.open=false;staleNav.dispose();
  const raceViewer={...viewer,dialog:{open:true}},raceNav=viewerMount.viewerNavigation(rows[49]);raceNav.bind(raceViewer);await settle();
  holdThumbnail=true;const lateThumbnail=raceNav.getThumbnailWindow("50",new AbortController().signal);await settle();
  rejectMain=true;raceNav.select("100");await settle();assert.equal(raceNav.valid(),false,"main prefetch detects a stale scope");
  rejectMain=false;holdThumbnail=false;releaseThumbnail();
  await assert.rejects(lateThumbnail,error=>error.status===409,"late thumbnail propagates permanent scope invalidation");
  raceViewer.dialog.open=false;raceNav.dispose();
  holdPrefetch=true; const staleAxis=nav.getThumbnailWindow("149",new AbortController().signal);
  const rejectedStale=assert.rejects(staleAxis,error=>error.status===409); await settle();
  await viewerMount.setScope({kind:"source",source_id:7});
  holdPrefetch=false; failPrefetch=true; releasePrefetch(); await rejectedStale; failPrefetch=false;
  afterForward.dialog.open=false;nav.dispose(); viewerHost.querySelector=savedQuery;
  assert.equal(nav.valid(),false,"scope change invalidates old navigation");
  assert.equal(nav.reopen({...viewer,dialog:{open:true}},89),false,"a different scope cannot revive the old viewer");
  viewerHost.querySelector=()=>null;
  await viewerMount.restoreViewerAsset(88,"88");
  assert.ok(calls.some(p=>p.anchor==="88"),"a recycled card falls back to bounded anchor positioning");
  viewerMount.dispose();
  host.querySelectorAll(".photo-timeline__card")[0].fire("click");
  assert.deepEqual(opened,[1],"custom timeline cards forward exactly one open event");
  assert.equal(mount.snapshot().timeBasis,"library");
  assert.equal(mount.snapshot().groupBy,"month");
  assert.match(requests[0],/time_basis=library/);
  const capture=find(".photo-timeline__bucket").parent.children.find(b=>b.dataset.bucket==="capture");
  const captureLabel=capture.querySelector(".photo-timeline__bucket-label");
  const captureCount=capture.querySelector(".photo-timeline__bucket-count");
  assert.equal(captureLabel.textContent,"明确拍摄时间");
  assert.equal(captureCount.textContent,"· 2");
  assert.equal(captureCount.hidden,false);
  const unknown=find(".photo-timeline__bucket").parent.children.find(b=>b.dataset.bucket==="unknown");
  unknown.fire("click");await settle();
  const unknownHeading=host.querySelectorAll(".photo-timeline__heading").find(h=>h.textContent.includes("时间未知"));
  assert.ok(unknownHeading,"unknown effective times have their own group");
  assert.equal(mount.snapshot().timeBasis,"effective");
  assert.equal(mount.snapshot().bucket,"unknown");
  assert.equal(capture.querySelector(".photo-timeline__bucket-label"),captureLabel);
  assert.equal(capture.querySelector(".photo-timeline__bucket-count"),captureCount);
  assert.equal(capture.children.length,2,"refresh keeps one label and one count");
  assert.equal(unknown.querySelector(".photo-timeline__bucket-count").textContent,"· 0");
  assert.equal(JSON.parse(storage.get("photo-timeline.preferences.v1")).timeBasis,"effective");
  const pending=find(".photo-timeline__bucket").parent.children.find(b=>b.dataset.bucket==="pending");
  pending.fire("click");await settle();assert.equal(mount.snapshot().bucket,"pending");
  unknown.fire("click");await settle();
  const grouping=find(".photo-timeline__group");grouping.value="year";grouping.fire("change");await settle();
  assert.equal(mount.snapshot().groupBy,"year");
  assert.equal(JSON.parse(storage.get("photo-timeline.preferences.v1")).groupBy,"year");
  const year=find(".photo-timeline__year"),month=find(".photo-timeline__month");
  const rangeAction=find(".photo-timeline__filter"),seekAction=find(".photo-timeline__jump");
  assert.equal(rangeAction.textContent,"查看全部年份");
  assert.match(seekAction.title,/不改变筛选范围/);
  const pagesBeforeChoice=requests.filter(path=>path.includes("/timeline/assets?")).length;
  year.value="2022";year.fire("change");await settle();
  assert.equal(rangeAction.textContent,"只看该年");assert.equal(seekAction.textContent,"跳到该年");
  month.value="2";month.fire("change");
  assert.equal(rangeAction.textContent,"只看所选年月");assert.equal(seekAction.textContent,"跳到所选年月");
  assert.equal(requests.filter(path=>path.includes("/timeline/assets?")).length,pagesBeforeChoice);
  rangeAction.fire("click");await settle();
  assert.equal(mount.snapshot().year,2022);assert.equal(mount.snapshot().month,2);
  assert.equal(mount.snapshot().bucket,"all");
  const allAnchor=host.querySelectorAll(".photo-timeline__card")[0].dataset.anchor;
  await mount.setScope({kind:"source",source_id:7});await settle();
  assert.equal(mount.snapshot().scope.source_id,7);
  assert.equal(mount.snapshot().year,null,"all-photo year filter does not leak into a source");
  const sourceRequest=requests.filter(path=>path.includes("/timeline/assets")&&path.includes("source_id=7")).at(-1);
  assert.doesNotMatch(sourceRequest,/year=2022|month=2/);
  await mount.setScope({kind:"all"});await settle();
  assert.equal(mount.snapshot().year,2022);assert.equal(mount.snapshot().month,2);
  const restored=requests.filter(path=>path.includes("/timeline/assets")&&!path.includes("source_id=")).at(-1);
  assert.match(restored,/anchor=all-asset/);
  assert.equal(allAnchor,"all-asset");
  year.value="2022";year.fire("change");await settle();month.value="2";
  month.fire("change");assert.equal(seekAction.textContent,"跳到所选年月");
  seekAction.fire("click");await settle();
  const seek=requests.filter(path=>path.includes("/timeline/assets?")).at(-1);
  assert.match(seek,/seek_year=2022/);assert.match(seek,/seek_month=2/);assert.match(seek,/[?&]year=2022/);assert.match(seek,/[?&]month=2/);
  find(".photo-timeline__bucket").parent.children.find(b=>b.dataset.bucket==="library").fire("click");await settle();
  assert.equal(mount.snapshot().timeBasis,"library");assert.equal(mount.snapshot().bucket,"all");
  const restoredHost=new Element("div");
  const restoredTimeline=context.window.PhotoTimeline.mount({host:restoredHost,scope:{kind:"place",place_kind:"city",place_key:"cn:3"},
    restoreView:{catalogFilterRevision:1,timeBasis:"capture",groupBy:"month",bucket:"unknown",year:2022,month:2,anchor:"unknown-asset",assetId:2}});
  await settle();
  assert.equal(restoredTimeline.snapshot().timeBasis,"capture");assert.equal(restoredTimeline.snapshot().groupBy,"month");
  assert.equal(restoredTimeline.snapshot().bucket,"unknown");assert.equal(restoredTimeline.snapshot().year,2022);assert.equal(restoredTimeline.snapshot().month,2);
  assert.equal(restoredTimeline.snapshot().anchor,"unknown-asset");assert.equal(restoredTimeline.snapshot().assetId,"2");
  const restoreRequest=requests.filter(path=>path.includes("/timeline/assets")&&path.includes("place_key=cn%3A3")).at(-1);
  assert.match(restoreRequest,/time_basis=capture/);assert.match(restoreRequest,/group_by=month/);assert.match(restoreRequest,/bucket=unknown/);
  assert.match(restoreRequest,/year=2022/);assert.match(restoreRequest,/month=2/);assert.match(restoreRequest,/anchor=unknown-asset/);
  catalogRevision=2;
  const restoredYear=restoredHost.querySelectorAll(".photo-timeline__year")[0];
  const restoredMonth=restoredHost.querySelectorAll(".photo-timeline__month")[0];
  restoredYear.value="2022";restoredYear.fire("change");await settle();restoredMonth.value="2";
  restoredMonth.fire("change");
  restoredHost.querySelectorAll(".photo-timeline__controls")[0].children.find(b=>b.textContent==="只看所选年月").fire("click");await settle();
  assert.equal(restoredTimeline.snapshot().year,2022,"a later catalog revision does not discard the user's selected year");
  assert.equal(restoredTimeline.snapshot().month,2);
  const userFilterRequest=requests.filter(path=>path.includes("/timeline/assets")&&path.includes("place_key=cn%3A3")).at(-1);
  assert.match(userFilterRequest,/year=2022/);assert.match(userFilterRequest,/month=2/);assert.match(userFilterRequest,/bucket=capture/);
  const staleRequestStart=requests.length;
  const staleHost=new Element("div");
  const restoredAssets=[];
  const staleTimeline=context.window.PhotoTimeline.mount({host:staleHost,scope:{kind:"place",place_kind:"city",place_key:"cn:3"},
    restoreView:{catalogFilterRevision:0,timeBasis:"capture",groupBy:"month",bucket:"unknown",year:2022,month:2,anchor:"unknown-asset",assetId:2},
    adapter:{onRestoreAsset:(_target,id)=>restoredAssets.push(id)}});
  await settle();
  assert.equal(staleTimeline.snapshot().bucket,"all","stale cross-mount filters are discarded");
  assert.equal(staleTimeline.snapshot().year,null);assert.equal(staleTimeline.snapshot().month,null);
  assert.deepEqual(restoredAssets,[],"stale selected asset is not restored");
  assert.equal(staleTimeline.snapshot().anchor,"all-asset","authoritative first page becomes the new anchor");
  const staleRequests=requests.slice(staleRequestStart).filter(path=>path.includes("/timeline/assets")&&path.includes("place_key=cn%3A3"));
  assert.equal(staleRequests.length,2,"revision mismatch reopens exactly one authoritative first page");
  assert.match(staleRequests[0],/bucket=unknown/);assert.match(staleRequests[0],/year=2022/);assert.match(staleRequests[0],/month=2/);assert.match(staleRequests[0],/anchor=unknown-asset/);
  assert.match(staleRequests[1],/bucket=all/);assert.doesNotMatch(staleRequests[1],/year=2022|month=2|anchor=unknown-asset/);
  assert.match(staleHost.querySelectorAll(".photo-timeline__status")[0].textContent,/已更新/,"degraded restore is visible");
  const filterHost=new Element("div"), filterStart=requests.length;
  const filterScope={kind:"all",media_type:"video",capture_from:"2024-01-01T00:00:00",capture_to_exclusive:"2024-02-01T00:00:00",video_codec:"h264",duration_min_ms:0,resolution:"hd"};
  const filteredTimeline=context.window.PhotoTimeline.mount({host:filterHost,scope:filterScope});
  await settle();
  const filteredRequests=requests.slice(filterStart).filter(path=>path.includes("/timeline/"));
  assert.ok(filteredRequests.some(path=>path.includes("/assets?")) && filteredRequests.some(path=>path.includes("/periods?")));
  for(const path of filteredRequests) {
    const p=new URL(path,"http://local").searchParams;
    assert.equal(p.get("capture_from"),filterScope.capture_from);assert.equal(p.get("capture_to_exclusive"),filterScope.capture_to_exclusive);
    assert.equal(p.get("video_codec"),"h264");assert.equal(p.get("duration_min_ms"),"0");assert.equal(p.get("resolution"),"hd");
    assert.equal(p.get("time_basis"),"capture");
  }
  assert.equal(filteredTimeline.snapshot().bucket,"capture");filteredTimeline.dispose();
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10
    )
    assert result.returncode == 0, result.stderr


def test_timeline_keeps_a_bounded_window_after_thirty_one_pages() -> None:
    node = shutil.which("node")
    assert node is not None, "Node is required for the synthetic page-window check"
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.events={};this.attrs={};this.dataset={};this.style={height:""};this.className="";this.textContent="";this.hidden=false;this.value="";
    this.classList={add:n=>{if(!this.className.split(" ").includes(n))this.className=(this.className+" "+n).trim();},remove:n=>{this.className=this.className.split(" ").filter(v=>v!==n).join(" ");},contains:n=>this.className.split(" ").includes(n),toggle:(n,on)=>on?this.classList.add(n):this.classList.remove(n)};}
  get firstChild(){return this.children[0]||null;}
  get nextElementSibling(){if(!this.parent)return null;return this.parent.children[this.parent.children.indexOf(this)+1]||null;}
  append(...nodes){nodes.forEach(n=>{if(n){this.children.push(n);n.parent=this;}});}
  appendChild(n){this.append(n);return n;}
  replaceChildren(...nodes){this.children=[];this.textContent="";this.append(...nodes);}
  replaceChild(next,old){const i=this.children.indexOf(old);if(i>=0){this.children[i]=next;next.parent=this;}return old;}
  insertBefore(next,old){const i=this.children.indexOf(old);if(i<0)this.append(next);else{this.children.splice(i,0,next);next.parent=this;}return next;}
  remove(){if(this.parent){this.parent.children=this.parent.children.filter(n=>n!==this);this.parent=null;}}
  contains(){return false;}
  addEventListener(n,fn){this.events[n]=fn;}
  setAttribute(k,v){this.attrs[k]=String(v);}
  getBoundingClientRect(){return{top:10,bottom:30,height:20};}
  querySelectorAll(selector){const cls=selector.startsWith(".")?selector.slice(1):null,found=[];const visit=n=>{for(const c of n.children){if(cls&&c.classList.contains(cls))found.push(c);visit(c);}};visit(this);return found;}
  querySelector(s){return this.querySelectorAll(s)[0]||null;}
}
let page=0;
const window={AIPhotoTime:{format:value=>String(value||"")},innerHeight:800,localStorage:{getItem(){return null;},setItem(){}},addEventListener(){},removeEventListener(){},scrollBy(){},requestAnimationFrame:fn=>fn()};
const document={cookie:"",activeElement:null,createElement:t=>new Element(t)};
const fetch=async path=>({ok:true,json:async()=>String(path).includes("/periods")?{years:[],months:[],counts:{effective_total:31,trusted:31,unknown:0,pending:0},catalog_filter_revision:1}:{assets:[],catalog_filter_revision:1}});
const context={window,document,fetch,URLSearchParams,AbortController,URL,Promise,console,CSS:{escape:String},setTimeout,clearTimeout};
vm.createContext(context);vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),context);
const host=new Element("div"),mount=context.window.PhotoTimeline.mount({host,scope:{kind:"all"},adapter:{fetchPage:async()=>{page++;return{assets:[{asset_id:page,anchor:"a"+page,group_key:"2022-01-01",date_state:"trusted",display_time:"2022-01-01"}],next_cursor:page<31?"c"+page:null,catalog_filter_revision:1};},renderAsset:item=>{const card=new Element("button");card.className="photo-timeline__card";card.dataset.assetId=String(item.asset_id);return card;}}});
const settle=async()=>{for(let i=0;i<8;i++)await Promise.resolve();await new Promise(resolve=>setTimeout(resolve,0));};
(async()=>{await settle();for(let i=1;i<31;i++){await mount.append();await settle();}
  const state=mount.snapshot(),groups=host.querySelector(".photo-timeline__groups");
  assert.equal(page,31);assert.ok(state.activePages<=8);assert.ok(state.detailPages<=10);assert.ok(state.anchorPages<=64);
  assert.ok(groups.querySelectorAll(".photo-timeline__page").length<=8);
  assert.ok(groups.querySelectorAll(".photo-timeline__spacer").length<=1);
  assert.ok(groups.querySelectorAll(".photo-timeline__card").length<=8);
  assert.equal(groups.querySelectorAll(".photo-timeline__heading").length,1,"one same-day heading spans all 31 pages");
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10
    )
    assert result.returncode == 0, result.stderr


def test_timeline_discards_a_late_response_after_scope_change() -> None:
    node = shutil.which("node")
    assert node is not None, "Node is required for the synthetic stale-response check"
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Element {
  constructor(){this.children=[];this.events={};this.attrs={};this.dataset={};this.style={};this.className="";this.textContent="";this.hidden=false;this.value="";this.classList={add:n=>{this.className=(this.className+" "+n).trim();},remove:n=>{this.className=this.className.split(" ").filter(v=>v!==n).join(" ");},contains:n=>this.className.split(" ").includes(n),toggle:(n,on)=>on?this.classList.add(n):this.classList.remove(n)};}
  append(...nodes){nodes.forEach(n=>{if(n){this.children.push(n);n.parent=this;}});}
  replaceChildren(...nodes){this.children=[];this.textContent="";this.append(...nodes);}
  replaceChild(next,old){const i=this.children.indexOf(old);if(i>=0){this.children[i]=next;next.parent=this;}return old;}
  addEventListener(n,fn){this.events[n]=fn;}
  fire(n){if(this.events[n])this.events[n]({target:this,currentTarget:this,preventDefault(){}});}
  setAttribute(k,v){this.attrs[k]=String(v);}
  getBoundingClientRect(){return{top:0,bottom:10,height:10};}
  querySelectorAll(selector){const cls=selector.startsWith(".")?selector.slice(1):null,out=[];const visit=n=>{for(const c of n.children){if(cls&&c.classList.contains(cls))out.push(c);visit(c);}};visit(this);return out;}
  querySelector(s){return this.querySelectorAll(s)[0]||null;}
}
const window={AIPhotoTime:{format:value=>String(value||"")},innerHeight:800,localStorage:{getItem(){return null;}},addEventListener(){},removeEventListener(){},scrollBy(){},requestAnimationFrame:fn=>fn()};
const document={cookie:"",createElement:()=>new Element()};
const fetch=async()=>({ok:true,json:async()=>({years:[],months:[],counts:{effective_total:1,trusted:1,unknown:0,pending:0},catalog_filter_revision:1})});
const context={window,document,fetch,URLSearchParams,AbortController,URL,Promise,console,CSS:{escape:String},setTimeout,clearTimeout};
vm.createContext(context);vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),context);
let releaseFirst,requestCount=0;
const host=new Element(),mount=context.window.PhotoTimeline.mount({host,scope:{kind:"all"},adapter:{fetchPage:params=>{requestCount++;const id=params.bucket==="unknown"?2:(params.kind==="source"?3:1);const item={asset_id:id,anchor:params.kind==="source"?"source":"all",group_key:params.bucket==="unknown"?null:"2022-01-01",date_state:params.bucket==="unknown"?"unknown":"trusted"};const body={assets:[item],next_cursor:null,catalog_filter_revision:1};return requestCount===1?new Promise(resolve=>{releaseFirst=()=>resolve(body);}):Promise.resolve(body);},renderAsset:item=>{const card=new Element();card.className="photo-timeline__card";card.dataset.assetId=String(item.asset_id);return card;}}});
(async()=>{const unknown=host.querySelectorAll(".photo-timeline__bucket").find(button=>button.dataset.bucket==="unknown");unknown.fire("click");await new Promise(resolve=>setTimeout(resolve,0));releaseFirst();await new Promise(resolve=>setTimeout(resolve,0));
  let ids=host.querySelectorAll(".photo-timeline__card").map(card=>card.dataset.assetId);
  assert.deepEqual(ids,["2"],"a late all-photo response cannot replace the newly selected date bucket");
  await mount.setScope({kind:"source",source_id:4});ids=host.querySelectorAll(".photo-timeline__card").map(card=>card.dataset.assetId);
  assert.deepEqual(ids,["3"]);assert.equal(mount.snapshot().scope.source_id,4);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10
    )
    assert result.returncode == 0, result.stderr


def test_timeline_keeps_summary_failure_visible_and_retryable() -> None:
    node = shutil.which("node")
    assert node is not None, "Node is required for the synthetic summary failure check"
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Element {
  constructor(){this.children=[];this.events={};this.attrs={};this.dataset={};this.style={};this.className="";this.textContent="";this.hidden=false;this.value="";this.classList={add:n=>{if(!this.className.split(" ").includes(n))this.className=(this.className+" "+n).trim();},remove:n=>{this.className=this.className.split(" ").filter(v=>v!==n).join(" ");},contains:n=>this.className.split(" ").includes(n),toggle:(n,on)=>on?this.classList.add(n):this.classList.remove(n)};}
  append(...nodes){nodes.forEach(n=>{if(n){this.children.push(n);n.parent=this;}});}
  replaceChildren(...nodes){this.children=[];this.textContent="";this.append(...nodes);}
  addEventListener(n,fn){this.events[n]=fn;}
  fire(n){if(this.events[n])this.events[n]({target:this,currentTarget:this,preventDefault(){}});}
  setAttribute(k,v){this.attrs[k]=String(v);}
  getBoundingClientRect(){return{height:100,top:0,bottom:100};}
  querySelectorAll(selector){const cls=selector.startsWith(".")?selector.slice(1):null,out=[];const visit=n=>{for(const c of n.children){if(cls&&c.classList.contains(cls))out.push(c);visit(c);}};visit(this);return out;}
  querySelector(s){return this.querySelectorAll(s)[0]||null;}
}
let summaryCalls=0;
const window={AIPhotoTime:{format:value=>String(value||"")},innerHeight:800,localStorage:{getItem(){return null;}},addEventListener(){},removeEventListener(){},scrollBy(){},requestAnimationFrame:fn=>fn()};
const document={cookie:"",createElement:()=>new Element()};
const fetch=async path=>{if(String(path).includes("/periods")){summaryCalls++;return{ok:false,json:async()=>({message:"offline"})};}return{ok:true,json:async()=>({assets:[],next_cursor:null,catalog_filter_revision:1})};};
const context={window,document,fetch,URLSearchParams,AbortController,URL,Promise,console,CSS:{escape:String},setTimeout,clearTimeout};
vm.createContext(context);vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),context);
const host=new Element();context.window.PhotoTimeline.mount({host,scope:{kind:"all"}});
const settle=async()=>{for(let i=0;i<8;i++)await Promise.resolve();await new Promise(resolve=>setTimeout(resolve,0));};
(async()=>{await settle();const retry=host.querySelector(".photo-timeline__summary-retry"),status=host.querySelector(".photo-timeline__summary-status");
  assert.equal(summaryCalls,1);assert.equal(retry.hidden,false);assert.match(status.textContent,/日期摘要暂不可用/);
  const all=host.querySelectorAll(".photo-timeline__bucket").find(button=>button.dataset.bucket==="all");
  assert.equal(all.querySelector(".photo-timeline__bucket-count").hidden,true);
  retry.fire("click");await settle();assert.equal(summaryCalls,2);assert.equal(retry.hidden,false);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10
    )
    assert result.returncode == 0, result.stderr


def test_year_summary_refresh_preserves_photo_page_error() -> None:
    node = shutil.which("node")
    assert node is not None, "Node is required for the synthetic timeline error-state check"
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Element {
  constructor(){this.children=[];this.events={};this.attrs={};this.dataset={};this.style={};this.className="";this.textContent="";this.hidden=false;this.value="";this.classList={add:n=>{if(!this.className.split(" ").includes(n))this.className=(this.className+" "+n).trim();},remove:n=>{this.className=this.className.split(" ").filter(v=>v!==n).join(" ");},contains:n=>this.className.split(" ").includes(n),toggle:(n,on)=>on?this.classList.add(n):this.classList.remove(n)};}
  append(...nodes){nodes.forEach(n=>{if(n){this.children.push(n);n.parent=this;}});}
  replaceChildren(...nodes){this.children=[];this.textContent="";this.append(...nodes);}
  addEventListener(n,fn){this.events[n]=fn;}
  fire(n){if(this.events[n])this.events[n]({target:this,currentTarget:this,preventDefault(){}});}
  setAttribute(k,v){this.attrs[k]=String(v);}
  querySelectorAll(selector){const cls=selector.startsWith(".")?selector.slice(1):null,out=[];const visit=n=>{for(const c of n.children){if(cls&&c.classList.contains(cls))out.push(c);visit(c);}};visit(this);return out;}
  querySelector(s){return this.querySelectorAll(s)[0]||null;}
}
let periodCalls=0;
const window={AIPhotoTime:{format:value=>String(value||"")},innerHeight:800,localStorage:{getItem(){return null;}},addEventListener(){},removeEventListener(){},scrollBy(){},requestAnimationFrame:fn=>fn()};
const document={cookie:"",createElement:()=>new Element()};
const fetch=async path=>{if(String(path).includes("/periods")){periodCalls++;return{ok:true,json:async()=>({years:[{year:2022,count:1}],months:[],counts:{effective_total:1,trusted:1,unknown:0,pending:0},catalog_filter_revision:1})};}return{ok:false,json:async()=>({message:"page offline"})};};
const context={window,document,fetch,URLSearchParams,AbortController,URL,Promise,console,CSS:{escape:String},setTimeout,clearTimeout};
vm.createContext(context);vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),context);
const host=new Element();context.window.PhotoTimeline.mount({host,scope:{kind:"all"}});
const settle=async()=>{for(let i=0;i<8;i++)await Promise.resolve();await new Promise(resolve=>setTimeout(resolve,0));};
(async()=>{await settle();const status=host.querySelector(".photo-timeline__status"),retry=host.querySelector(".photo-timeline__retry"),year=host.querySelector(".photo-timeline__year");
  assert.match(status.textContent,/无法打开时间轴：page offline/);assert.equal(status.classList.contains("is-error"),true);assert.equal(retry.hidden,false);
  year.value="2022";year.fire("change");await settle();
  assert.equal(periodCalls,2);assert.match(status.textContent,/无法打开时间轴：page offline/);assert.equal(status.classList.contains("is-error"),true);assert.equal(retry.hidden,false,"year summary refresh keeps the photo page retry available");
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10
    )
    assert result.returncode == 0, result.stderr


def test_summary_revision_mismatch_has_summary_error_and_retry() -> None:
    node = shutil.which("node")
    assert node is not None, "Node is required for the synthetic timeline revision check"
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Element {
  constructor(){this.children=[];this.events={};this.attrs={};this.dataset={};this.style={};this.className="";this.textContent="";this.hidden=false;this.value="";this.classList={add:n=>{if(!this.className.split(" ").includes(n))this.className=(this.className+" "+n).trim();},remove:n=>{this.className=this.className.split(" ").filter(v=>v!==n).join(" ");},contains:n=>this.className.split(" ").includes(n),toggle:(n,on)=>on?this.classList.add(n):this.classList.remove(n)};}
  append(...nodes){nodes.forEach(n=>{if(n){this.children.push(n);n.parent=this;}});}
  replaceChildren(...nodes){this.children=[];this.textContent="";this.append(...nodes);}
  addEventListener(n,fn){this.events[n]=fn;}
  fire(n){if(this.events[n])this.events[n]({target:this,currentTarget:this,preventDefault(){}});}
  setAttribute(k,v){this.attrs[k]=String(v);}
  getBoundingClientRect(){return{height:100,top:0,bottom:100};}
  querySelectorAll(selector){const cls=selector.startsWith(".")?selector.slice(1):null,out=[];const visit=n=>{for(const c of n.children){if(cls&&c.classList.contains(cls))out.push(c);visit(c);}};visit(this);return out;}
  querySelector(s){return this.querySelectorAll(s)[0]||null;}
}
const window={AIPhotoTime:{format:value=>String(value||"")},innerHeight:800,localStorage:{getItem(){return null;}},addEventListener(){},removeEventListener(){},scrollBy(){},requestAnimationFrame:fn=>fn()};
const document={cookie:"",createElement:()=>new Element()};
let releaseSummary,periodCalls=0,pageCalls=0,pageRevision=1,periodRevision=2,total=1;const paths=[];const fetch=async path=>(paths.push(String(path)),String(path).includes("/periods"))
  ? {ok:true,json:()=>{periodCalls++;return periodCalls===1
    ? new Promise(resolve=>{releaseSummary=()=>resolve({years:[],months:[],counts:{effective_total:total,trusted:total,unknown:0,pending:0},catalog_filter_revision:periodRevision});})
    : Promise.resolve({years:[],months:[],counts:{effective_total:total,trusted:total,unknown:0,pending:0},catalog_filter_revision:periodRevision});}}
  : {ok:true,json:async()=>{pageCalls++;return{assets:total?[{asset_id:1,anchor:"a",group_key:"2022-01-01",date_state:"trusted"}]:[],next_cursor:null,catalog_filter_revision:pageRevision};}};
const context={window,document,fetch,URLSearchParams,AbortController,URL,Promise,console,CSS:{escape:String},setTimeout,clearTimeout};
vm.createContext(context);vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),context);
const host=new Element();const timeline=context.window.PhotoTimeline.mount({host,scope:{kind:"all"}});
const settle=async()=>{for(let i=0;i<8;i++)await Promise.resolve();await new Promise(resolve=>setTimeout(resolve,0));};
(async()=>{await settle();assert.equal(typeof releaseSummary,"function");releaseSummary();await settle();const summary=host.querySelector(".photo-timeline__summary-status"),summaryRetry=host.querySelector(".photo-timeline__summary-retry"),pageStatus=host.querySelector(".photo-timeline__status");
  assert.ok(summary.textContent.length>0);assert.equal(summaryRetry.hidden,false,"revision mismatch leaves summary retry available");
  assert.equal(pageStatus.classList.contains("is-error"),false,"summary revision mismatch does not masquerade as a photo page error");
  const all=host.querySelectorAll(".photo-timeline__bucket").find(button=>button.dataset.bucket==="all");
  const allCount=all.querySelector(".photo-timeline__bucket-count");
  assert.equal(allCount.hidden,true,"mismatched counts are removed from scope controls");
  pageRevision=2;periodRevision=2;summaryRetry.fire("click");await settle();
  assert.equal(pageCalls,2,"revision mismatch retry refreshes the photo page");assert.equal(periodCalls,2,"revision mismatch retry refreshes the summary");
  assert.equal(summaryRetry.hidden,true,"aligned retry clears the summary retry state");
  assert.equal(allCount.hidden,false);
  assert.equal(allCount.textContent,"· 1","aligned revision restores trusted counts");
  const year=host.querySelector(".photo-timeline__year"),month=host.querySelector(".photo-timeline__month");
  year.value="2022";month.value="1";
  month.fire("change");
  host.children[0].children.find(control=>control.textContent==="只看所选年月").fire("click");await settle();
  const beforePages=pageCalls,beforePeriods=periodCalls;
  pageRevision=3;periodRevision=3;total=0;
  await timeline.refresh();await settle();
  assert.equal(pageCalls,beforePages+1,"confirmed membership writes re-read the photo page");
  assert.equal(periodCalls,beforePeriods+2,"refresh reads scope totals and selected-year months");
  assert.equal(summaryRetry.hidden,true,"fresh empty album has no stale-summary warning");
  assert.match(summary.textContent,/当前范围 0 张/);
  assert.equal(allCount.textContent,"· 0");
  assert.equal(host.querySelectorAll(".photo-timeline__card").length,0);
  const lastPage=new URL(paths.filter(path=>path.includes("/assets?")).at(-1),"http://local");
  assert.equal(lastPage.searchParams.get("year"),"2022");assert.equal(lastPage.searchParams.get("month"),"1");

})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10
    )
    assert result.returncode == 0, result.stderr


def test_summary_revision_mismatch_after_summary_response_clears_counts() -> None:
    node = shutil.which("node")
    assert node is not None, "Node is required for the summary-first revision race check"
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
class Element {
  constructor(){this.children=[];this.events={};this.attrs={};this.dataset={};this.style={};this.className="";this.textContent="";this.hidden=false;this.value="";this.classList={add:n=>{if(!this.className.split(" ").includes(n))this.className=(this.className+" "+n).trim();},remove:n=>{this.className=this.className.split(" ").filter(v=>v!==n).join(" ");},contains:n=>this.className.split(" ").includes(n),toggle:(n,on)=>on?this.classList.add(n):this.classList.remove(n)};}
  append(...nodes){nodes.forEach(n=>{if(n){this.children.push(n);n.parent=this;}});}
  replaceChildren(...nodes){this.children=[];this.textContent="";this.append(...nodes);}
  addEventListener(n,fn){this.events[n]=fn;}
  fire(n){if(this.events[n])this.events[n]({target:this,currentTarget:this,preventDefault(){}});}
  setAttribute(k,v){this.attrs[k]=String(v);}
  getBoundingClientRect(){return{height:100,top:0,bottom:100};}
  querySelectorAll(selector){const cls=selector.startsWith(".")?selector.slice(1):null,out=[];const visit=n=>{for(const c of n.children){if(cls&&c.classList.contains(cls))out.push(c);visit(c);}};visit(this);return out;}
  querySelector(s){return this.querySelectorAll(s)[0]||null;}
}
const window={AIPhotoTime:{format:value=>String(value||"")},innerHeight:800,localStorage:{getItem(){return null;}},addEventListener(){},removeEventListener(){},scrollBy(){},requestAnimationFrame:fn=>fn()};
const document={cookie:"",createElement:()=>new Element()};
const fetch=async()=>({ok:true,json:async()=>({years:[],months:[],counts:{effective_total:1,trusted:1,unknown:0,pending:0},catalog_filter_revision:2})});
const context={window,document,fetch,URLSearchParams,AbortController,URL,Promise,console,CSS:{escape:String},setTimeout,clearTimeout};
vm.createContext(context);vm.runInContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),context);
let releasePage;const host=new Element();context.window.PhotoTimeline.mount({host,scope:{kind:"all"},adapter:{
  fetchPage:()=>new Promise(resolve=>{releasePage=()=>resolve({assets:[{asset_id:1,anchor:"a",group_key:"2022-01-01",date_state:"trusted"}],next_cursor:null,catalog_filter_revision:1});}),
  onPeriods:()=>releasePage()
}});
const settle=async()=>{for(let i=0;i<8;i++)await Promise.resolve();await new Promise(resolve=>setTimeout(resolve,0));};
(async()=>{await settle();const summaryRetry=host.querySelector(".photo-timeline__summary-retry"),pageStatus=host.querySelector(".photo-timeline__status"),all=host.querySelectorAll(".photo-timeline__bucket").find(button=>button.dataset.bucket==="all");
  assert.equal(summaryRetry.hidden,false,"page response detects a conflict after summary has returned");assert.equal(pageStatus.classList.contains("is-error"),false);
  assert.equal(all.querySelector(".photo-timeline__bucket-count").hidden,true,
    "late conflicting page clears already rendered summary counts");
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10
    )
    assert result.returncode == 0, result.stderr


def test_timeline_locally_restores_a_middle_recycled_page() -> None:
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, "tests/unit/photo_timeline_local_restore.js"], cwd=ROOT,
        capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_timeline_automatically_restores_recycled_pages() -> None:
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, "tests/unit/photo_timeline_auto_restore.js"], cwd=ROOT,
        capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_timeline_location_labels_are_relative_and_show_status() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const window={};vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-timeline.js","utf8"),{window});
const label=window.PhotoTimeline.locationLabel;
assert.equal(label({current_location:{source_display_name:"家庭照片",relative_path:"2024/春节/图.jpg",availability:"PRESENT"},location_count:3}),"家庭照片 · 2024/春节/图.jpg · 另有 2 个位置");
assert.equal(label({current_location:{source_display_name:"备份",relative_path:"旧/图.jpg",availability:"MISSING"},location_count:1}),"备份 · 旧/图.jpg · 不可用");
assert.equal(label({current_location:null,location_count:0}),"位置不可用");
for(const path of ["C:\\private\\image.jpg", "/private/image.jpg", "../private/image.jpg", "a/../private.jpg"])
  assert.equal(label({current_location:{source_display_name:"库",relative_path:path}}),"位置不可用");
assert.equal(label({current_location:{source_display_name:"库",relative_path:"2024\\春节\\图.jpg",availability:"PRESENT"},location_count:1}),"库 · 2024\\春节\\图.jpg");
const filename=window.PhotoTimeline.filenameLabel;
assert.equal(filename({current_location:{relative_path:"2024/春节/图.jpg"}}),"图.jpg");
assert.equal(filename({current_location:{relative_path:"../private.jpg"}}),"");
assert.equal(filename({current_location:{relative_path:"C:\\private\\image.jpg"}}),"");
"""
    result = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_clear_filters_restores_defaults_without_leaving_random_mode() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const app=fs.readFileSync("src/photo_search/web/app.js","utf8");
const start=app.indexOf('document.getElementById("browse-filter-clear").addEventListener("click", function () {');
const end=app.indexOf('\n    });',start); assert(start>0 && end>start);
const body=app.slice(app.indexOf('function () {',start)+'function () {'.length,end);
const nodes={"browse-media-type":{value:"video"},"browse-video-codec":{value:"h264"},"browse-resolution":{value:"4k"},"browse-duration-min":{value:"2"},"browse-duration-max":{value:"5"}};
const state={browse:{mode:"random",sourceId:"3",captureFrom:"2024",captureTo:"2025",advanced:{video_codec:"h264"},dateDraftDirty:true}};
const els={browseSource:{value:"3"},browseCaptureFrom:{value:"2024"},browseCaptureTo:{value:"2025"}};let starts=0,resets=0,selectionResets=0; state.browse.photoSelection={reset(){selectionResets++}};
const context={state,els,Object,Boolean,cancelAdvancedFilterTimer(){},document:{getElementById:id=>nodes[id]},updateSearchScopeAction(){},updateAdvancedSummary(){},resetRandomForSource(){resets++},startRandomBatch(){starts++},applyAdvancedFilters(){throw Error("unexpected timeline clear")},showBrowseMode(){throw Error("changed mode")}};
vm.runInNewContext('(function(){'+body+'})()',context);
assert.equal(state.browse.mode,"random");assert.equal(state.browse.sourceId,"");assert.equal(nodes["browse-media-type"].value,"all");
assert.equal(nodes["browse-video-codec"].value,"all");assert.equal(nodes["browse-duration-min"].value,"");assert.equal(Object.keys(state.browse.advanced).length,0);assert.equal(resets,1);assert.equal(starts,1);assert.equal(selectionResets,1);assert.equal(state.browse.returnPending,false);
state.browse.mode="timeline";state.browse.sourceId="8";state.browse.advanced={};state.browse.captureFrom="";state.browse.captureTo="";
state.browse.returnPending=true;state.browse.timelineReturnAnchor="stale";nodes["browse-media-type"].value="photo";
let clears=0,reopens=0;context.applyAdvancedFilters=()=>{clears++};context.showBrowseMode=mode=>{assert.equal(mode,"timeline");reopens++};
vm.runInNewContext('(function(){'+body+'})()',context);
assert.equal(selectionResets,2,"clearing source/media also clears the old batch selection");assert.equal(state.browse.returnPending,false);assert.equal(state.browse.timelineReturnAnchor,"");assert.equal(clears,1);assert.equal(reopens,1);

"""
    result = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_gallery_build_and_refresh_use_source_detail() -> None:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert "建库选项与来源说明" not in html
    assert 'id="face-profile"' not in html
    node = shutil.which("node")
    assert node is not None
    script = r"""
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
const app = fs.readFileSync("src/photo_search/web/app.js", "utf8");
const start = app.indexOf("  function refreshLibrary("), end = app.indexOf("  function changeBuildPause(", start);
assert.ok(start >= 0 && end > start);
const calls = [];
const state = {sources: [{source_id: 1}], refreshTimer: null, refreshStatusRevision: 0, sourceStatisticsStartPending: 0};
const context = {state, els: {}, REFRESH_MODE_TEXT: {build: "build", refresh: "refresh"},
 setStatus() {}, markSourceStatisticsStale() {}, request(path, options) { calls.push({path, body: options.body}); return new Promise(() => {}); }};
vm.runInNewContext(app.slice(start, end), context);
context.refreshLibrary([1], "build");
context.refreshLibrary(null, "refresh");
assert.equal(calls.length, 2);
assert.equal(calls[0].body.mode, "build");
assert.equal(calls[0].body.face_profile, "source_detail");
assert.equal(calls[0].body.source_ids[0], 1);
assert.equal(calls[1].body.mode, "refresh");
assert.equal(calls[1].body.face_profile, "source_detail");
"""
    result = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
