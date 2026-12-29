// Exercise the production multi-cell adapter with the shared window's synthetic DOM.
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
const prefix = fs.readFileSync("tests/unit/photo_window_probe.js", "utf8")
  .split("const host=new Element(), calls=[];")[0];
const dom = {require, AbortController};
vm.runInNewContext(prefix + "Object.assign(this,{Element,window,document});", dom);
const scope = {
  bbox:{west:119,south:29,east:121,north:31}, selection:{ids:["w:1:1","w:2:1"],zoom:9},
  version:4, baiduRevision:6, seq:11, order:"effective_time_desc", total:130
};
const host = new dom.Element(), more = {}, calls = [];
host.classList = {add() {}};
const page = (start, count) => ({
  assets:Array.from({length:count}, (_,i) => ({asset_id:1000-start-i})),
  start_cursor:"c"+start, end_cursor:"c"+(start+count-1),
  next_cursor:start+count<scope.total ? "c"+(start+count-1) : null, has_more:start+count<scope.total,
  member_version:4, baidu_coordinate_revision:6, total:scope.total, catalog_filter_revision:2, time_rules_version:3
});
let adapter, reply;
const create = dom.window.PhotoWindow.create;
dom.window.PhotoWindow.create = options => { adapter = options; return create(options); };
const ctx = {
  window:dom.window, document:dom.document, $:id => id==="grid" ? host : more,
  gridScope:scope, cellPaging:scope.selection, bbox:scope.bbox, orderMode:scope.order,
  current:(seq,v)=>seq===11 && v===4, baiduRevision:6, isTimeOrder:()=>true,
  PAGE:48, API:"/api/v1/map", csrfToken:()=>"synthetic", cellPageFlight:null,
  viewportController:new AbortController(), mapWindow:null, mapPreviewId:null,
  highlightedOwner:null, mouseHoverOwner:null, focusHoverOwner:null, updateSelectedTile(){},
  makeGridTile(asset) {
    const tile = new dom.Element();
    tile.dataset.assetId = String(asset.asset_id); tile.mapAsset = asset; return tile;
  },
  mapJson(url, options) {
    assert.equal(url, "/api/v1/map/assets/cells");
    assert.equal(options.method, "POST");
    const body = JSON.parse(options.body);
    assert.deepEqual(body.cell_ids, scope.selection.ids);
    assert.equal(body.grid_zoom, 9); assert.equal(body.order, scope.order);
    assert.equal(body.member_version, 4); assert.equal(body.baidu_coordinate_revision, 6);
    calls.push({body,signal:options.signal});
    return reply(body);
  }
};
const source = fs.readFileSync("src/photo_search/web/map.js", "utf8");
vm.createContext(ctx);
function load(from,to) {
  const start=source.indexOf("  function "+from+"("), end=source.indexOf("  function "+to+"(",start);
  assert.ok(start>=0 && end>start,from);
  vm.runInContext(source.slice(start,end),ctx);
}
load("validGridScope","restoreContextGrid");
load("requestCellPage","fallbackGrid");
const flush = () => new Promise(setImmediate);
async function windowProbe() {
  reply = async body => {
    if(body.cursor==="c47") return page(48,48);
    if(body.before_cursor==="c48") return page(0,48);
    if(body.before_anchor==="c95" && body.limit===48) return page(48,48);
    throw Error("invalid anchor");
  };
  const a = ctx.mapWindow.tiles();
  assert.equal(a.length,48); assert.equal(a[0].mapAsset.asset_id,1000);
  assert.equal(a[47].mapAsset.asset_id,953);
  assert.equal(await ctx.mapWindow.loadMore(),true);
  assert.equal(calls[0].body.cursor,"c47");
  assert.equal(ctx.mapWindow.tiles()[48].mapAsset.asset_id,952);
  const c=await adapter.fetchPage({limit:48,before_cursor:"c48"});
  assert.equal(c.start_cursor,"c0"); assert.equal(c.end_cursor,"c47");
  assert.deepEqual(c.assets, page(0,48).assets);
  const d=await adapter.fetchPage({limit:48,before_anchor:"c95"});
  assert.equal(d.end_cursor,"c95"); assert.equal(d.assets.length,48);
  await assert.rejects(adapter.fetchPage({limit:48,anchor:"c130"}), /invalid anchor/);
  const valid=page(96,34);
  assert.equal(adapter.validate(valid),true);
  for(const key of ["member_version","baidu_coordinate_revision","total","catalog_filter_revision","time_rules_version"])
    assert.equal(adapter.validate({...valid,[key]:-1}),false,key);
  ctx.gridScope={...scope}; assert.equal(adapter.validate(valid),false);
}
async function edgeProbe(head) {
  // A short edge page must retain the same cursor fingerprint after DOM recycling.
  scope.total=391;
  vm.runInNewContext("scrollY="+(head ? 2000 : 0),dom);
  const first=head ? 7 : 384;
  reply=async body=>{
    if(body.limit!==48) throw Error("invalid or expired map cursor");
    const boundary=body.anchor || body.before_anchor || body.cursor || body.before_cursor;
    const i=Number(boundary.slice(1));
    const end=body.before_anchor ? i+1 : i;
    if(body.before_anchor || body.before_cursor) return page(Math.max(0,end-48),Math.min(48,end));
    const start=body.anchor ? i : i+1;
    return page(start,Math.min(48,scope.total-start));
  };
  ctx.mountMapWindow(scope,page(first,head ? 48 : 7)); await flush();
  const grid=ctx.mapWindow;
  if(head){
    assert.ok(await grid.neighbor(grid.tiles()[0],-1));
    for(let i=0;i<7;i++) assert.equal(await grid.loadMore(),true);
  } else {
    for(let i=0;i<8;i++) assert.ok(await grid.neighbor(grid.tiles()[0],-1));
  }
  const id=head ? 994 : 616;
  assert.equal(grid.viewerFocusTarget(id),null);
  const adjacent=grid.viewerFocusTarget(head ? 993 : 617);
  assert.ok(adjacent);
  vm.runInNewContext("scrollY="+(head ? 0 : 500),dom);
  const tile=await grid.neighbor(adjacent,head ? -1 : 1);
  assert.equal(calls.at(-1).body.limit,48);
  assert.equal(tile.mapAsset.asset_id,id);
  assert.equal(grid.tiles().length<=8*48,true);
  assert.equal(new Set(grid.tiles().map(t=>t.mapAsset.asset_id)).size,grid.tiles().length);
  grid.dispose();
}
async function flightProbe() {
  const pending=[]; let active=0, peak=0;
  reply = () => new Promise(resolve => {
    peak=Math.max(peak,++active);
    pending.push(value=>{active--;resolve(value);});
  });
  const first=ctx.mapWindow.loadMore(); await flush();
  assert.equal(await ctx.mapWindow.loadMore(),false);
  assert.equal(calls.length,1); assert.equal(calls[0].body.cursor,"c47");
  pending.shift()(page(48,48)); assert.equal(await first,true);
  const second=ctx.mapWindow.loadMore(); await flush();
  assert.equal(calls[1].body.cursor,"c95"); assert.equal(peak,1);
  assert.ok(calls[0].signal && calls[1].signal && calls[0].signal!==calls[1].signal);
  pending.shift()(page(96,34)); assert.equal(await second,true);
  assert.deepEqual(Array.from(ctx.mapWindow.tiles(),tile=>tile.mapAsset.asset_id),page(0,130).assets.map(x=>x.asset_id));
  // The viewer's fallback shares only an identical in-flight scope and cursor.
  const a=ctx.requestCellPage(scope,"c47");
  assert.equal(ctx.requestCellPage(scope,"c47"),a);
  const b=ctx.requestCellPage(scope,"c95");
  assert.notEqual(a,b); assert.equal(pending.length,2);
  pending.shift()(page(48,48)); assert.equal((await a).assets[0].asset_id,952);
  assert.equal(ctx.requestCellPage(scope,"c95"),b);
  pending.shift()(page(96,34)); assert.equal((await b).assets[0].asset_id,904);
  assert.equal(ctx.cellPageFlight,null);
}
(async()=>{
  if(process.argv[2]==="edges") { await edgeProbe(true); await edgeProbe(false); return; }
  ctx.mountMapWindow(scope,page(0,48)); await flush();
  assert.equal(calls.length,0);
  await ({window:windowProbe,flight:flightProbe})[process.argv[2]]();
  ctx.mapWindow.dispose();
})().catch(error=>{console.error(error);process.exitCode=1;});
