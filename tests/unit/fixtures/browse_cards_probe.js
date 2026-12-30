"use strict";
const fs = require("node:fs"), vm = require("node:vm"), assert = require("node:assert/strict");
class Element {
  constructor(tag) {
    this.tag = tag; this.children = []; this.dataset = {}; this.attributes = {};
    this.isConnected = true; this.value = ""; this.text = "";
  }
  set textContent(v) { this.text = String(v); this.children = []; }
  get textContent() { return [this.text, ...this.children.map(x => x.textContent)].join(" "); }
  get firstChild() { return this.children[0]; }
  appendChild(x) { this.children.push(x); return x; }
  append(...xs) { this.children.push(...xs); }
  removeChild(x) { this.children.splice(this.children.indexOf(x), 1); }
  setAttribute(k,v) { this.attributes[k] = String(v); }
  addEventListener(k,fn) { this["on"+k] = fn; }
  all() { return [this, ...this.children.flatMap(x => x.all())]; }
}
const window = {addEventListener(){}}, document = {readyState:"loading", addEventListener(){},
  createElement: t => new Element(t), getElementById: () => new Element("div")};
const ctx = vm.createContext({window,document,URLSearchParams,AbortController});
function run(file, expose) {
  let source = fs.readFileSync("src/photo_search/web/" + file + ".js", "utf8");
  if (expose) source = source.replace('  if (document.readyState === "loading")', expose + '\n$&');
  vm.runInContext(source, ctx, {filename:file});
}
run("media-time"); run("photo-timeline"); run("photo-window");
run("app", 'globalThis.app = {els,state,timelineRenderAsset,buildTile,renderPhotoSmartTile,renderPhotoCollectionTile,syncSmartOrder,cardPhotoTime};');
const ui = ctx.app, state = ui.state;
state.observer = {observe(){}};
const asset = {asset_id:7, created_at:Date.parse("2024-07-01T10:00:00"), favorited_at_ms:Date.parse("2026-01-03T14:30:00"),
  effective_time:{source:"FILE_MTIME",state:"READY",value:"2019-05-01T13:02:10.000"}, location_count:3,
  current_location:{source_id:3,source_display_name:"家庭",relative_path:"旅行/IMG.jpg"}, collection_position:32, smart_rank:5};
state.sources = [{source_id:3,display_name:"家庭"}];
state.currentView = "browse";
Object.assign(state.browse,{mode:"folder",sourceId:"3"});
state.browse.folder.path = "旅行";
const pathOf = data => ui.timelineRenderAsset(data).all().find(n=>n.className && n.className.includes("card-path"));
const local = pathOf(asset);
assert.equal(local.title,"家庭 · 旅行/IMG.jpg · 另有 2 个位置");
assert.equal(local.attributes["aria-label"],local.title);
assert.doesNotMatch(local.textContent,/家庭|旅行/);
assert.match(local.textContent,/IMG.jpg.*另有 2 个位置/);
const withPath = path=>({...asset,current_location:{...asset.current_location,relative_path:path,availability:"MISSING"}});
const nested = pathOf(withPath("旅行\\杭州\\一段很长很长的名字😀0001.jpg"));
assert.equal(nested.children[0].textContent,"杭州\\");
assert.equal(nested.children[2].textContent,"0001.jpg");
assert.match(nested.textContent,/不可用.*另有 2 个位置/);
assert.match(pathOf(withPath("旅行中/a.jpg")).textContent,/家庭.*旅行中/);
state.browse.folder.path = "Family/Trip";
assert.equal(pathOf(withPath("family/TRIP/Hangzhou/a.jpg")).children[0].textContent,"Hangzhou/");
state.browse.folder.path = "旅行";
assert.match(pathOf({...asset,current_location:{...asset.current_location,source_id:4}}).textContent,/家庭.*旅行/);
for(const path of ["C:\\秘密.jpg","../秘密.jpg","/秘密.jpg"]) {
  const invalid=pathOf(withPath(path));
  assert.equal(invalid.title,"位置不可用"); assert.equal(invalid.textContent,"位置不可用");
}
const mapCard = new Element("div");
window.PhotoTimeline.appendPlace(mapCard,{},true);
assert.equal(mapCard.children.length,1); assert.equal(mapCard.firstChild.textContent,"");
window.PhotoTimeline.appendPlace(mapCard,{admin_names:["浙江省","杭州市","西湖区"],admin_source:"GPS_ADMIN"},true);
assert.equal(mapCard.children[1].title,"浙江省 · 杭州市 · 西湖区（GPS 行政区）");
assert.equal(mapCard.children[1].children.map(x=>x.textContent).join(""),"杭州市 · 西湖区（GPS 行政区）");
run("map", "globalThis.mapTile = makeGridTile;");
const mapCaption = data => ctx.mapTile({...asset,display_time:"2026-12-06T17:59:27",...data})
  .children.find(n=>n.className==="map-photo-caption");
const located = mapCaption({admin_names:["深圳市","福田区"],admin_source:"GPS_ADMIN"});
assert.deepEqual(located.children.map(n=>n.className),["map-photo-date","card-place","location-label card-path"]);
assert.equal(located.firstChild.textContent,"2026-12-06 17:59:27");
assert.match(located.children[1].textContent,/深圳市 · 福田区/);
const noPlace = mapCaption({display_time_source:"mtime"});
assert.deepEqual(noPlace.children.map(n=>n.className),["map-photo-date","location-label card-path"]);
assert.match(noPlace.firstChild.textContent,/推定/);
run("persons-albums",'globalThis.people = {state,appendTimelineFaces,buildPersonPhotoCard};');
const peopleCard = new Element("button");
ctx.people.appendTimelineFaces(peopleCard,{});
assert.equal(peopleCard.children.length,0);
const face = {thumbnail_url:"/api/v1/faces/"+"a".repeat(64)+"/thumbnail"};
const personPhoto=ctx.people.buildPersonPhotoCard({...asset,person_faces:[face]},true);
assert.deepEqual(personPhoto.children.slice(1).map(n=>n.className),["pa-photo-date","pa-photo-person","pa-photo-source pa-photo-location card-path"]);
ctx.people.appendTimelineFaces(peopleCard,{person_faces:[face]});
assert.equal(peopleCard.all().find(n=>n.tag==="img").loading,"lazy");
ctx.people.state.collection = {collection_id:1};
const groupCard = new Element("button");
ctx.people.appendTimelineFaces(groupCard,{person_faces:[face,face,face],archived_faces:[face,face]});
assert.equal(groupCard.all().filter(n=>n.tag==="img").length,3);
assert.match(groupCard.textContent,/成员.*更多.*单独收录.*更多/);
ctx.people.appendTimelineFaces(groupCard,{archived_faces:[{thumbnail_url:null}]});
assert.match(groupCard.textContent,/待重新关联/);
Object.assign(state.browse,{mode:"list",scope:"favorites",favoritesOrder:"recent"});
const favoriteCard = ui.buildTile(asset);
const recent = favoriteCard.textContent;
assert.deepEqual(favoriteCard.children.at(-1).children.map(n=>n.className),["meta card-time","meta","location-label card-path"]);
assert.match(recent,/2019-05-01 13:02:10 · 推定/);
assert.match(recent,/收藏于 2026/); assert.doesNotMatch(recent,/2024/);
assert.equal(window.PhotoWindow.favoriteDateGroup(asset).label,"2026-01-03");
state.browse.favoritesOrder = "effective_desc";
const time = ui.buildTile(asset).textContent;
assert.match(time,/2019-05-01/); assert.doesNotMatch(time,/收藏于|2024/);
assert.equal(window.PhotoWindow.captureDateGroup(asset).label,"2019-05-01");
assert.equal(ui.cardPhotoTime({effective_time:{state:"PENDING"}}),"时间待处理");
assert.equal(ui.cardPhotoTime({effective_time:{state:"READY",value:null}}),"时间未知");
assert.equal(ui.cardPhotoTime({effective_time:{source:"CAPTURE",value:"2020-01-01T00:00:00.000"}}),"2020-01-01 00:00:00");
assert.equal(ui.cardPhotoTime({time_pending:false,taken_time:{label:"capture",taken_at:"2019-05-01"}}),"2019-05-01");
state.browse.mode = "random";
const random = ui.buildTile({...asset,display_time:{value:asset.effective_time.value,source:"mtime"}}).textContent;
assert.match(random,/推定/); assert.match(random,/另有 2 个位置/);
assert.equal(random.match(/个位置/g).length,1);
const collectionCard = ui.renderPhotoCollectionTile(asset);
const ordinary = collectionCard.textContent;
assert.deepEqual(collectionCard.firstChild.children.slice(1).map(n=>n.className),["tile-label card-time","tile-label","collection-location card-path"]);
run("memories");
const memoryAsset={...asset,display_time:{source:"capture",value:asset.effective_time.value}};
for(const withPlace of [false,true]) {
  const value=withPlace?{...memoryAsset,card_place:{label:"上海",source:"MANUAL"}}:memoryAsset;
  const memory=window.PhotoMemoriesUI.tile(value,()=>{});
  assert.deepEqual(memory.firstChild.children.slice(1).map(n=>n.className),
    ["tile-label card-time",...(withPlace?["card-place"]:[]),"location-label card-path"]);
}
assert.match(ordinary,/2019-05-01.*推定.*收录编号 32/); assert.doesNotMatch(ordinary,/第 32 张/);
assert.match(ordinary,/移出此合集/);
const smart = state.photoSmart;
const order = ui.els.photoSmartOrder = {options:["rank","effective_desc","excluded_desc"].map(value=>({value}))};
smart.order = "rank"; smart.view = "results"; ui.syncSmartOrder({execution_kind:"TEXT"});
const smartCard=ui.renderPhotoSmartTile(asset,false);
const smartOpen=smartCard.children.find(n=>n.className==="collection-asset-open");
assert.deepEqual(smartOpen.children.map(n=>n.className),["smart-thumbnail-frame","tile-label card-time","collection-location card-path"]);
assert.equal(smartOpen.firstChild.children.find(n=>n.className==="photo-rank").textContent,"相关度第 5 位");
assert.match(smartOpen.children[1].textContent,/2019-05-01.*推定/);
smart.view = "excluded"; ui.syncSmartOrder();
assert.equal(order.value,"excluded_desc"); assert.equal(order.disabled,true); assert.equal(smart.order,"rank");
const excluded = ui.renderPhotoSmartTile({...asset,created_at_ms:Date.parse("2025-04-01T12:30:00")},true).textContent;
assert.match(excluded,/排除于 2025.*恢复按规则匹配/); assert.doesNotMatch(excluded,/相关度|2019/);
smart.view = "results"; ui.syncSmartOrder(); assert.equal(order.disabled,false); assert.equal(order.value,"rank");
smart.order = "effective_desc"; ui.syncSmartOrder({execution_kind:"FILTER"});
assert.deepEqual(order.options.map(o=>o.hidden),[true,false,true]);
assert.match(ui.renderPhotoSmartTile(asset,false).textContent,/2019-05-01.*推定/);
let render;
window.PhotoTimeline.mount = options => {render=options.adapter.renderAsset;return {reset(){},dispose(){}};};
vm.runInContext(fs.readFileSync("src/photo_search/web/photo-events.js","utf8").replace("{enter:enter, stop:stop}","{mountEventTimeline}"),ctx);
for (const ignored of [false,true]) {
  window.PhotoEventsUI.mountEventTimeline({event_id:"event",ignore_id:"ignored"},ignored);
  assert.equal(render({asset_id:7,thumbnail_url:"/thumb",display_time:asset.effective_time}).textContent.trim(),"2019-05-01 13:02:10");
  const travel = source=>render({asset_id:7,thumbnail_url:"/thumb",display_time:asset.effective_time,card_place:{label:"上海",source}});
  assert.match(travel("MANUAL").textContent,/上海\s*（手动）/);
  assert.match(travel("GPS_NEARBY_CITY").textContent,/上海\s*（附近城市候选）/);
}
run("places",'globalThis.places = {buildSuggestionRow,suggestedParams,loadSuggested,els,state,inject(fn){request=fn;loadDirectory=()=>{};}};');
const api = ctx.places, calls = [], token = "a".repeat(64);
api.inject((path,options) => { calls.push({path,options});return Promise.reject({code:"PLACE_SUGGESTION_REVISION_STALE"}); });
assert.equal(api.suggestedParams(false).get("include_suggestion_previews"),"true");
const preview = {display_name:"候选城市",ancestor_names:["省"],target_name:"本地城市",target_place_id:12,
  parent_name:"本地省",suggestion_token:token,rank:2,expected_revision:4};
const row = api.buildSuggestionRow({...asset,thumbnail_ready:true},preview);
const lastButton = r => r.all().filter(n=>n.tag==="button").at(-1);
assert.match(row.textContent,/候选 2.*候选城市.*当前手动归属：无.*本地省 › 本地城市/);
assert.match(row.all().find(n=>n.tag==="img").src,/assets\/7\/thumbnail\?verify_original=0/);
assert.doesNotMatch(row.all().find(n=>n.tag==="img").alt,/不可用/);
row.all().find(n=>n.tag==="img").onerror();
assert.match(row.textContent,/缩略图不可用/);
assert.match(lastButton(row).textContent,/确认归属「本地省 › 本地城市」/);
for (const p of [undefined,{...preview,target_place_id:null},{...preview,suggestion_token:""}]) {
  const btn=lastButton(api.buildSuggestionRow(asset,p)); assert.equal(btn.disabled,true); btn.onclick();
}
assert.equal(calls.length,0);
lastButton(row).onclick(); lastButton(row).onclick();
assert.equal(calls.length,1); assert.equal(calls[0].path,"/assets/7/place-assignment");
assert.equal(calls[0].options.method,"PUT");
const sent=calls[0].options.body;
assert.equal(sent.target_place_id,12); assert.equal(sent.suggestion_token,token);
assert.equal(sent.origin,"CONFIRMED_SUGGESTION"); assert.equal(sent.expected_revision,4);
setImmediate(async ()=>{
  assert.match(row.textContent,/识别建议已更新，请重新加载/); assert.equal(lastButton(row).disabled,true);
  for (const key of ["batchResultSummary","batchLog","suggestedList","suggestedStatus","suggestedMore","selectionSummary"])
    api.els[key]=new Element("div");
  const wait=()=>new Promise(resolve=>setImmediate(resolve));
  const active=api.buildSuggestionRow(asset,preview);
  api.els.suggestedList.appendChild(active);
  api.state.suggested.cursor="old-cursor";
  let finish, reads=0;
  api.inject((path,options)=>{
    if(options) return Promise.resolve({body:{operation_id:"saved"}});
    reads++;
    if(reads===1) return new Promise(resolve=>{finish=resolve;});
    assert.doesNotMatch(path,/cursor=|suggestion_revision=/);
    return Promise.resolve({body:{assets:[],suggestion_revision:8}});
  });
  api.loadSuggested(false,true);
  lastButton(active).onclick();
  await wait();
  assert.equal(api.state.suggested.reloadPending,true);
  finish({body:{assets:[asset],suggestion_revision:7}});
  await wait();
  assert.equal(reads,2);
  assert.equal(api.state.suggested.revision,8); assert.equal(api.els.suggestedList.children.length,0);
  console.log("cards checked");
});
