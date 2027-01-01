
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
let denyPlayback=false;
class Element {
  constructor(tag) { this.tagName=tag; this.children=[]; this.events={}; this.attributes={}; this.dataset={}; this.style={setProperty(k,v){this[k]=v;},removeProperty(k){delete this[k];}}; this.hidden=false; this.value=""; this.parentNode=null; this.classList={names:new Set(),add(name){this.names.add(name);},remove(name){this.names.delete(name);},contains(name){return this.names.has(name);},toggle(name){if(this.names.has(name)){this.names.delete(name);return false;}this.names.add(name);return true;}}; }
  set src(value) { this._src=value; this.srcWrites=(this.srcWrites||0)+1; }
  get src() { return this._src; }
  set textContent(value) { this.text=String(value); this.children.forEach(c=>c.parentNode=null); this.children=[]; }
  get textContent() { return (this.text||"")+this.children.map(c=>c.textContent).join(""); }
  append(...items) { items.forEach(c=>{ if(c && typeof c==="object"){c.parentNode=this;} this.children.push(c); }); }
  appendChild(item) { this.append(item); return item; }
  insertBefore(item, other) { if (!other) return this.appendChild(item); const i=this.children.indexOf(other); if(i<0) throw Error("missing child"); item.parentNode=this; this.children.splice(i,0,item); return item; }
  get firstChild() { return this.children[0] || null; }
  get firstElementChild() { return this.firstChild; }
  get lastChild() { return this.children.at(-1) || null; }
  get lastElementChild() { return this.lastChild; }
  get scrollWidth() { return this.className==="photo-viewer-strip" ? this.children.length*60 : 0; }
  get scrollHeight() { return this.className==="photo-info-ocr-text" ? (this._scrollHeight ?? 100) : 0; }
  set scrollHeight(value) { this._scrollHeight=value; }
  get clientHeight() { return this.className==="photo-info-ocr-text" ? (this._clientHeight ?? 50) : (this._clientHeight || 0); }
  set clientHeight(value) { this._clientHeight=value; }
  replaceChildren(...items) { this.text=""; this.children.forEach(c=>c.parentNode=null); this.children=[]; this.append(...items); }
  after(item) { if(!this.parentNode)return; const a=this.parentNode.children,i=a.indexOf(this); item.parentNode=this.parentNode; a.splice(i+1,0,item); }
  setAttribute(key,value) { this.attributes[key]=String(value); }
  getAttribute(key) { return this.attributes[key] ?? null; }
  removeAttribute(key) { if (key==="src") delete this._src; else delete this[key]; }
  querySelector(selector) { return selector===".maplibregl-ctrl-attrib" ? (this.attributionControl||null) : selector===".maplibregl-ctrl-attrib-button" ? (this.attributionButton||null) : null; }
  querySelectorAll(selector) { const wanted=selector.split(",").map(s=>s.trim().replace(/^\./,"")); const out=[]; const walk=n=>{(n.children||[]).forEach(c=>{if(wanted.some(v=>c.className===v))out.push(c);walk(c);});};walk(this);return out; }
  addEventListener(event,callback) { (this.events[event] ||= []).push(callback); }
  setPointerCapture(id) { (this.captured ||= new Set()).add(id); }
  hasPointerCapture(id) { return !!this.captured && this.captured.has(id); }
  releasePointerCapture(id) { if(this.captured)this.captured.delete(id); }
  fire(event,extra={}) { (this.events[event]||[]).forEach(fn=>fn(Object.assign({target:this,key:""},extra))); }
  getBoundingClientRect() {
    if(this.className==="photo-viewer-strip") { const width=this.clientWidth || 300; return {left:0,right:width,top:0,bottom:78,width,height:78}; }
    if(this.className==="photo-viewer-thumb") { const left=this.parentNode.children.indexOf(this)*60-(this.parentNode.scrollLeft||0);return {left,right:left+56,top:0,bottom:56,width:56,height:56}; }
    return {left:0,right:this.clientWidth||800,top:0,bottom:this.clientHeight||600,width:this.clientWidth||800,height:this.clientHeight||600};
  }
  click() { if (!this.disabled) this.fire("click"); }
  focus() { this.focused=true; } select() { this.selected=true; }
  play() { this.playCount=(this.playCount||0)+1; return denyPlayback ? Promise.reject(Object.assign(new Error("blocked"),{name:"NotAllowedError"})) : Promise.resolve(); }
  pause() { this.pauseCount=(this.pauseCount||0)+1; } load() { this.loadCount=(this.loadCount||0)+1; }
  canPlayType() { return "probably"; }
  remove() { if(this.parentNode){const a=this.parentNode.children;a.splice(a.indexOf(this),1);this.parentNode=null;} }
  get isConnected() { let n=this; while(n.parentNode)n=n.parentNode; return n===document.body || n===document.head; }
  showModal() { this.open=true; }
  close() { this.open=false; this.fire("close"); }
}
const document={cookie:"ps_csrf=synthetic-token",referrer:"",createElement:t=>new Element(t),createElementNS:(_ns,t)=>new Element(t),querySelector:s=>s==="dialog[open]"?(document.body.children.find(n=>n.tagName==="dialog"&&n.open)||null):null};
document.body=new Element("body"); document.head=new Element("head");
const maps=[];
class FakeMap { constructor(container,options){this.container=container;this.options=options;this.removed=false;this.events={};maps.push(this);} addEventListener(name,fn){this.events[name]=fn;} centerAndZoom(point,zoom){this.center=point;this.zoom=zoom;} getCenter(){return this.center;} getZoom(){return this.zoom;} setMapType(type){this.type=type;} addOverlay(marker){this.marker=marker;} enableScrollWheelZoom(){this.wheel=true;} panTo(point){this.center=point;} destroy(){this.removed=true;} }
const BMap={Map:FakeMap,Point:class { constructor(lng,lat){this.lng=lng;this.lat=lat;} },Marker:class { constructor(point){this.point=point;} },Geocoder:class {getLocation(point,cb){cb({address:"测试地点"});}}};
const resizeObservers=[];
class FakeResizeObserver { constructor(callback){this.callback=callback;this.disconnected=false;resizeObservers.push(this);} observe(){} disconnect(){this.disconnected=true;} }
let preferredMap="baidu", libreMarkerRemoved=0;
const windowEvents={};
const window={location:{href:"/"},AIPhotoTime:{format:value=>String(value||"").replace("T"," ").replace(/(\d{2}:\d{2}:\d{2})\.\d+(?=(?:Z|[+-]\d{2}:?\d{2})?$)/,"$1")},AISEARCH_MAP_ENGINE:{preferred:async()=>preferredMap,loadLibre:async()=>{}},AISEARCH_BAIDU:{load:async()=>BMap,convertPoints:async points=>points.map(([lng,lat])=>[lng+1,lat+2])},addEventListener(name,fn){(windowEvents[name] ||= new Set()).add(fn);},removeEventListener(name,fn){windowEvents[name]?.delete(fn);}};
window.AbortController=AbortController;
let heldFaceSignal, releaseContextFolder;
const fetches=[]; const faceWrites=[]; const changeTokens=[]; let releaseDetail,releaseFavoriteState,releaseOcr,releaseFullOcr,releaseFavoriteWrite,holdFavoriteWrite=false,faceWriteStatus=200,holdFaceWrite=false,releaseFaceWrite,holdFaceRead=false,releaseFaceRead;
window.localStorage={setItem:(key,value)=>changeTokens.push({key,value}),getItem:()=>null};
const ok=body=>({ok:true,status:200,json:async()=>body});
const detail=id=>({asset_id:id,sha256:"sha-"+id,byte_size:2048,width:1200,height:800,format:"jpeg",availability:"present",taken_time:{label:"file_time",taken_at:"2020-01-02T03:04:05.000",camera:"Camera X"},locations:[
  {location_id:11,source_id:1,source_display_name:"旅行",relative_path:"照片/海边.jpg",availability:"PRESENT"},
  {location_id:12,source_id:2,source_display_name:"备份",relative_path:"2020\\海边.jpg",availability:"MISSING"},
  {location_id:13,source_id:3,source_display_name:"盘符根目录",relative_path:"根目录照片.jpg",availability:"PRESENT"},
  {location_id:14,source_id:4,source_display_name:"非法位置",relative_path:"../escape.jpg",availability:"PRESENT"},
  {location_id:15,source_id:4,source_display_name:"绝对位置",relative_path:"\\rooted.jpg",availability:"PRESENT"},
  {location_id:16,source_id:4,source_display_name:"盘符相对位置",relative_path:"E:drive-relative.jpg",availability:"PRESENT"}]});
const postCalls=[]; let deferLocal=false,releaseLocal;
class FakeURL extends URL {}
FakeURL.createObjectURL=()=>"blob:synthetic"; FakeURL.revokeObjectURL=()=>{};
const context={document,window,setTimeout:()=>0,clearTimeout:()=>{},BMap,BMAP_NORMAL_MAP:"normal",BMAP_SATELLITE_MAP:"satellite",BMAP_HYBRID_MAP:"hybrid",navigator:{clipboard:{writeText:()=>Promise.reject(new Error("clipboard denied"))}},ResizeObserver:FakeResizeObserver,URL:FakeURL,AbortController,fetch:async (url,options)=>{
  if (/\/assets\/\d+\/preview/.test(url)) { fetches.push(url); return {ok:true,headers:{get:name=>name==="X-Photo-Display" ? (url.includes("/assets/906/") ? "thumbnail" : url.includes("/assets/905/") || url.includes("/assets/907/") ? "cached" : "original") : name==="X-Original-Available" ? (url.includes("/assets/905/") || url.includes("/assets/906/") ? "false" : url.includes("/assets/907/") ? "true" : null) : null},blob:async()=>({})}; }
  if(url.includes("/favorites/states")) {
    if(url.includes("asset_ids=701")) return new Promise(resolve=>{releaseFavoriteState=()=>resolve(ok({favorite_asset_ids:[701],favorites_revision:1}));});
    return ok({favorite_asset_ids:[],favorites_revision:0});
  }
  if(url.includes("/local-action")) { postCalls.push({url,options}); const body={status:"accepted",action:JSON.parse(options.body).action}; return deferLocal?new Promise(resolve=>{releaseLocal=()=>resolve(ok(body));}):ok(body); }
  if(options && options.method && options.method!="GET") {
    if(url.endsWith("/favorite")) {
      const result=ok({asset_id:Number(url.split("/").slice(-2,-1)[0]),is_favorite:options.method==="PUT",changed:true,favorites_revision:1});
      if (holdFavoriteWrite) return new Promise(resolve=>{releaseFavoriteWrite=()=>resolve(result);});
      return result;
    }
    if(url.endsWith("/assignment")) assert.ok(["assign","unassign","restore_auto"].includes(JSON.parse(options.body).action),"the real assignment API rejects unknown action names");
    faceWrites.push({url,options}); if (holdFaceWrite) await new Promise(resolve=>{releaseFaceWrite=resolve;}); return faceWriteStatus===200 ? ok({changed:1,operation_type:"FACE_MAPPING"}) : {ok:false,status:faceWriteStatus,json:async()=>({code:"SYNTHETIC_WRITE_FAILURE"})};
  }
  fetches.push(url);
  if (url.startsWith("/api/v1/tags/assets/777?")) {
    const next = url.includes("after=2");
    return ok({library_id:"library", next_after:next?null:2, items:next ?
      [{tag_id:3, name:"旅行", kind:"PERSONAL", source:"USER"}] :
      [{tag_id:1, name:"海边", kind:"SYSTEM", source:"MACHINE"},
       {tag_id:2, name:"山", kind:"SYSTEM", source:"USER", decision:"EXCLUDE"}]});
  }
  if(url==="/api/v1/assets/201") { await new Promise(r=>{releaseDetail=r;}); return ok(detail(201)); }
  if (/\/assets\/903\/ocr-text\?full=true$/.test(url)) return ok({status:"available",text:"完整识别文字",truncated:false});
  if (/\/assets\/904\/ocr-text\?full=true$/.test(url)) return new Promise(resolve=>{releaseFullOcr=()=>resolve(ok({status:"available",text:"旧照片全文",truncated:false}));});
  if(/\/api\/v1\/assets\/\d+\/ocr-text$/.test(url)) {
    const id=Number(url.split("/").at(-2));
    if(id===903 || id===904) return ok({status:"available",text:"部分文字",truncated:true});
    if(id===901) return new Promise(resolve=>{releaseOcr=()=>resolve(ok({status:"available",text:"late OCR leak",truncated:false}));});
    return ok(id===101?{status:"available",text:"发票 1280 元\n<script>alert(1)</script>",truncated:false}:{status:"none",text:"",truncated:false});
  }
  if (url === "/api/v1/assets/960/folders") return new Promise(resolve => {releaseContextFolder = () => resolve(ok({folders:[{source_id:1,source_name:"图库",path:"旧"}]}));});
  if (url === "/api/v1/assets/961/folders") return ok({folders:[{source_id:1,source_name:"图库",path:"甲"},{source_id:2,source_name:"备份",path:"乙"}]});
  if(/^\/api\/v1\/assets\/\d+$/.test(url)) {
    const id=Number(url.split("/").pop()), result=detail(id);
    if(id===907) result.locations.forEach(location=>location.availability="MISSING");
    if(id===9000){result.media_type="video";result.video={video_codec:"h264",duration_ms:4000,width:320,height:180,fps_num:10,fps_den:1};}
    return ok(result);
  }
  if(url.includes("/sources/1")) return ok({root_path:"D:\\相册\\旅行"});
  if(url.includes("/sources/2")) return ok({root_path:"\\\\server\\share\\archive"});
  if(url.includes("/sources/3")) return ok({root_path:"D:\\"});
  if(url.includes("/sources/4")) return ok({root_path:"D:\\library"});
  if(url.endsWith("/assets/302/faces")) return ok({has_more:true,faces:[]});
  if(url.endsWith("/assets/501/faces") && holdFaceRead) {
    heldFaceSignal=options.signal;
    await new Promise(resolve=>{releaseFaceRead=resolve;});
    return ok({faces:[{face_id:"9".repeat(64),assigned_person_id:9,assigned_person_name:"过期人物"}]});
  }
  if(url.endsWith("/assets/501/faces")) return ok({faces:[
    {face_id:"1".repeat(64),assigned_person_id:7,assigned_person_name:"爸爸",assigned_person_asset_count:2,control_revision:1,source_detail:true,thumbnail_url:"/face/assigned"},
    {face_id:"2".repeat(64),assigned_person_id:null,control_revision:2,source_detail:true,thumbnail_url:"/face/pending"},
    {face_id:"3".repeat(64),assigned_person_id:null,ignore_state:"TEMPORARY",control_revision:0,source_detail:true,thumbnail_url:"/face/temporary"},
    {face_id:"4".repeat(64),assigned_person_id:null,ignore_state:"EXCLUDED",control_revision:0,source_detail:true,thumbnail_url:"/face/excluded"}]});
  if(url.includes("/persons/browse")) return ok({persons:[{person_id:12,name:"妈妈",asset_count:4}],has_more:false});
  if(url.endsWith("/assets/401/faces")) return ok({faces:[
    {assigned_person_id:7,assigned_person_name:"爸爸",assigned_person_asset_count:2,assigned_person_avatar_face_id:"a".repeat(64),thumbnail_url:"/face/current"},
    {assigned_person_id:9,assigned_person_name:"妈妈",assigned_person_asset_count:20,assigned_person_avatar_face_id:"b".repeat(64),thumbnail_url:"/face/mom"}]});
  if(url.endsWith("/faces")) return ok({has_more:true,faces:[
    {assigned_person_id:7,assigned_person_name:"爸爸",assigned_person_asset_count:2,assigned_person_avatar_face_id:"a".repeat(64),thumbnail_url:"/face/current"},
    {assigned_person_id:7,assigned_person_name:"爸爸",assigned_person_asset_count:2,assigned_person_avatar_face_id:"a".repeat(64),thumbnail_url:"/face/duplicate"},
    {assigned_person_id:7,assigned_person_name:"爸爸",assigned_person_asset_count:2,assigned_person_avatar_face_id:"a".repeat(64),thumbnail_url:"/face/merged"}]});
  if(url.includes("/map/assets")) return ok({total:url.includes("asset_id=301")||url.includes("asset_id=302")?0:1});
  if(url.endsWith("/geo")) return ok({status:"VALID",input_revision:"sha-101",datum_status:"WGS84",normalized_wgs84:{latitude:0,longitude:0}});
  if(url==="/api/v1/map/baidu/provider-runtime") return ok({status:"CONFIGURED",ak:"fake-map-key",default_layer:"normal"});
  if(url==="/api/v1/map/provider-runtime") return ok({status:"CONFIGURED",key:"synthetic-secret",default_layer:"vector"});
  throw new Error("unexpected request: "+url);
}};
context.maplibregl={Map:class { constructor(options){this.options=options;this.events={};this.removed=false;maps.push(this)} on(name,fn){this.events[name]=fn} remove(){this.removed=true} },Marker:class {setLngLat(){return this}addTo(){return this}remove(){libreMarkerRemoved++}}};
window.AISEARCH_MAP_CONFIG={buildStyle:()=>({})};
vm.createContext(context); vm.runInContext(fs.readFileSync("src/photo_search/web/photo-info.js","utf8"),context);
const mediaHost = new Element("div");
context.window.AIPhotoInfo.mediaBadge({asset_id: 1, media_type: "video", duration_ms: 12500}, mediaHost);
assert.equal(mediaHost.children[0].children[1].textContent, " 12.5 秒"); assert.equal(mediaHost.children[0].children[0].children[0].attributes.href, "/web/assets/icons/sprite.svg#play");
context.window.AIPhotoInfo.mediaBadge({asset_id: 2, media_type: "video", duration_ms: -1}, mediaHost);
assert.equal(mediaHost.children.length, 1, "reused cards do not retain an old media label");
assert.equal(mediaHost.children[0].children[0].children[0].attributes.href, "/web/assets/icons/sprite.svg#play", "invalid duration still displays the play icon");

const flush=()=>new Promise(setImmediate), all=(root,fn)=>{const out=[];function walk(n){if(fn(n))out.push(n);(n.children||[]).forEach(walk);}walk(root);return out;};
(async()=>{
  const unknown=context.window.AIPhotoInfo.open(9000,{history:false});
  assert.equal(fetches.filter(url=>url==="/api/v1/assets/9000/preview").length,0);
  await flush(); await flush();
  const unknownPlayer=all(unknown.dialog,n=>n.tagName==="video")[0];
  assert.equal(unknownPlayer.src,"/api/v1/assets/9000/original");
  assert.equal(unknownPlayer.playCount,1,"unknown type attempts playback once after detail");
  assert.equal(fetches.filter(url=>url==="/api/v1/assets/9000/preview").length,0,"unknown video must not fetch photo preview");
  unknown.close();
  const offlineViewer=context.window.AIPhotoInfo.open(905,{history:false,mediaType:"photo"});
  await flush(); await flush(); offlineViewer.image.onload();
  assert.match(all(offlineViewer.dialog,n=>n.className==="photo-viewer-image-note")[0].textContent,/原文件离线/,"live preview availability overrides a stale PRESENT catalog snapshot");
  offlineViewer.close();
  const lowOffline=context.window.AIPhotoInfo.open(906,{history:false,mediaType:"photo"});
  await flush(); await flush(); lowOffline.image.onload();
  const lowStatus=all(lowOffline.dialog,n=>n.className==="photo-viewer-image-note")[0].textContent;
  assert.match(lowStatus,/原文件离线/); assert.match(lowStatus,/低清缩略图/); lowOffline.close();
  const liveOriginal=context.window.AIPhotoInfo.open(907,{history:false,mediaType:"photo"});
  await flush(); await flush(); liveOriginal.image.onload();
  assert.doesNotMatch(all(liveOriginal.dialog,n=>n.className==="photo-viewer-image-note")[0].textContent,/离线/,"live original availability supersedes stale missing catalog status"); liveOriginal.close();
  const photo=context.window.AIPhotoInfo.open(20,{history:false,mediaType:"photo"});
  assert.equal(fetches.filter(url=>url==="/api/v1/assets/20/preview").length,1,"known photo starts preview immediately");
  photo.close();
  const early=context.window.AIPhotoInfo.open(9000,{history:false,mediaType:"video",matchTimeFor:()=>2000});
  const earlyPlayer=all(early.dialog,n=>n.tagName==="video")[0];
  assert.equal(earlyPlayer.src,"/api/v1/assets/9000/original");
  assert.equal(earlyPlayer.poster,"/api/v1/assets/9000/thumbnail");
  assert.equal(earlyPlayer.preload,"metadata");
  assert.equal(earlyPlayer.playCount,1,"known video attempts playback immediately");
  assert.equal(earlyPlayer.autoplay,undefined);
  assert.equal(fetches.filter(url=>url==="/api/v1/assets/9000/preview").length,0);
  const loads=earlyPlayer.loadCount, writes=earlyPlayer.srcWrites;
  await flush(); await flush();
  assert.equal(earlyPlayer.loadCount,loads,"detail does not reload video");
  assert.equal(earlyPlayer.srcWrites,writes,"detail must not reset video src");
  assert.equal(earlyPlayer.playCount,1,"detail must not restart playback");
  const earlyDetails=all(early.dialog,n=>n.className==="photo-viewer-details")[0];
  const beforeDetailsReads=fetches.filter(url=>url==="/api/v1/assets/9000").length;
  earlyDetails.fire("click"); earlyDetails.fire("click");
  assert.equal(earlyPlayer.loadCount,loads,"expanding details does not reload video");
  assert.equal(earlyPlayer.srcWrites,writes,"expanding details does not change video source");
  assert.equal(earlyPlayer.playCount,1,"expanding details does not replay video");
  assert.equal(fetches.filter(url=>url==="/api/v1/assets/9000").length,beforeDetailsReads,"details reuse the current response");
  earlyPlayer.onloadedmetadata(); assert.equal(earlyPlayer.currentTime,2);
  early.setAsset(20,{mediaType:"video"});
  assert.equal(earlyPlayer.src,"/api/v1/assets/20/original");
  await flush(); await flush();
  assert.equal(earlyPlayer.hidden,true,"authoritative photo detail releases mistaken video");
  assert.equal(earlyPlayer.src,undefined);
  early.close();
  denyPlayback=true;
  const autoplayDeniedViewer=context.window.AIPhotoInfo.open(9000,{history:false,mediaType:"video"});
  const blockedPlayer=all(autoplayDeniedViewer.dialog,n=>n.tagName==="video")[0];
  await flush(); await flush();
  assert.equal(blockedPlayer.poster,"/api/v1/assets/9000/thumbnail");
  assert.match(autoplayDeniedViewer.dialog.textContent,/未允许自动播放/);
  assert.equal(blockedPlayer.playCount,1,"denial does not repeatedly play");
  autoplayDeniedViewer.setAsset(20,{mediaType:"photo"}); await flush(); await flush();
  assert.doesNotMatch(autoplayDeniedViewer.dialog.textContent,/未允许自动播放/,"denial cannot leak onto a later asset");
  autoplayDeniedViewer.close(); denyPlayback=false;
  let videoNext=0, videoPrevious=0, videoViewer;
  const videoNavigation={
    next:()=>{videoNext++;videoViewer.setAsset(20);},
    previous:()=>{videoPrevious++;videoViewer.setAsset(20);},
    getWindow:()=>[{asset_id:9000},{asset_id:20}],
  };
  videoViewer=context.window.AIPhotoInfo.open(9000,{history:false,matchTimeFor:()=>2000,navigation:videoNavigation});
  videoViewer.setNavigationEnabled(true,true);
  await flush(); await flush();
  const player=all(videoViewer.dialog,n=>n.tagName==="video")[0];
  assert.equal(player.hidden,false); assert.equal(player.src,"/api/v1/assets/9000/original");
  assert.equal(player.poster,"/api/v1/assets/9000/thumbnail");
  player.onloadedmetadata(); assert.equal(player.currentTime,2);
  assert.match(videoViewer.dialog.textContent,/代表帧位置/);
  const videoStage=all(videoViewer.dialog,n=>n.className==="photo-viewer-stage")[0];
  let videoPrevented=0;
  videoStage.fire("wheel",{target:player,deltaY:1,ctrlKey:true,preventDefault(){videoPrevented++;}});
  assert.equal(videoNext,0,"Ctrl-wheel on video does not navigate");
  videoStage.fire("wheel",{target:player,deltaY:1,ctrlKey:false,preventDefault(){videoPrevented++;}});
  videoStage.fire("wheel",{target:player,deltaY:1,ctrlKey:false,preventDefault(){videoPrevented++;}});
  assert.equal(videoNext,1,"video wheel down navigates once and throttles inertia");
  assert.equal(videoPrevented,2);
  assert.equal(player.hidden,true); assert.equal(player.src,undefined); assert.equal(player.poster,undefined);
  videoViewer.close(); assert.ok(player.pauseCount>=2);
  videoViewer=context.window.AIPhotoInfo.open(9000,{history:false,navigation:videoNavigation});
  videoViewer.setNavigationEnabled(true,true);
  await flush(); await flush();
  const previousStage=all(videoViewer.dialog,n=>n.className==="photo-viewer-stage")[0];
  const previousPlayer=all(videoViewer.dialog,n=>n.tagName==="video")[0];
  previousStage.fire("wheel",{target:previousPlayer,deltaY:-1,ctrlKey:false,preventDefault(){}});
  assert.equal(videoPrevious,1,"video wheel up navigates to previous item");
  assert.equal(previousPlayer.hidden,true); assert.equal(previousPlayer.src,undefined);
  videoViewer.close();
  let stripMoves=0, resolveStripMove;
  const stripViewer=context.window.AIPhotoInfo.open(20,{history:false,navigation:{
    getWindow:()=>[{asset_id:20},{asset_id:21}], select:()=>{}, previous:()=>{stripMoves--;},
    next:()=>{stripMoves++; return new Promise(resolve=>{resolveStripMove=resolve;});}
  }});
  stripViewer.setNavigationEnabled(true,true);
  const wheelStrip=all(stripViewer.dialog,n=>n.className==="photo-viewer-strip")[0];
  let stripPrevented=0;
  const wheel=(extra)=>wheelStrip.fire("wheel",Object.assign({deltaY:1,deltaX:0,preventDefault(){stripPrevented++;}},extra));
  wheel({ctrlKey:true}); wheel({shiftKey:true}); wheel({deltaX:4}); wheel({deltaY:0,deltaX:3});
  assert.equal(stripMoves,0); assert.equal(stripPrevented,0,"modified and horizontal wheels remain untouched");
  wheel({}); wheel({});
  assert.equal(stripMoves,1,"vertical strip wheel navigates once while busy and throttled");
  assert.equal(stripPrevented,2); resolveStripMove(); await flush();
  const stripStage=all(stripViewer.dialog,n=>n.className==="photo-viewer-stage")[0];
  stripViewer.image.naturalWidth=800;stripViewer.image.naturalHeight=600;stripViewer.image.onload();
  stripStage.fire("wheel",{target:stripViewer.image,deltaY:1,preventDefault(){}});
  assert.equal(stripMoves,1,"strip and image stage share one wheel throttle");
  stripViewer.close();
  let stripPrevious=0;
  const previousStripViewer=context.window.AIPhotoInfo.open(20,{history:false,navigation:{
    getWindow:()=>[{asset_id:20}], select:()=>{}, previous:()=>{stripPrevious++;}, next:()=>{}
  }});
  previousStripViewer.setNavigationEnabled(true,true);
  const previousStrip=all(previousStripViewer.dialog,n=>n.className==="photo-viewer-strip")[0];
  previousStrip.fire("wheel",{deltaY:-1,deltaX:0,preventDefault(){}});
  assert.equal(stripPrevious,1,"upward strip wheel chooses the previous photo");
  previousStripViewer.close();
  const axisRows=Array.from({length:120},(_,i)=>({asset_id:i+1}));
  let axisViewer, axisShown=50, axisCalls=[], failAxis=false, heldAxis=null, axisSignal=null;
  const axisNavigation={getWindow:()=>[], select:id=>{axisShown=Number(id);axisViewer.setAsset(id);axisViewer.setNavigationEnabled(true,true);},
    previous:()=>{},next:()=>{},
    getThumbnailWindow:id=>{const at=Number(id)-1;return {items:axisRows.slice(Math.max(0,at-10),at+11),hasPrevious:true,hasNext:true};},
    extendThumbnailWindow:async(direction,id,limit,signal)=>{
      axisCalls.push([direction,Number(id)]);axisSignal=signal;
      if(failAxis){failAxis=false;throw Error("temporary");}
      if(heldAxis)await new Promise(resolve=>{heldAxis.resolve=resolve;});
      const at=Number(id)-1,start=direction<0?Math.max(0,at-limit):at+1,end=direction<0?at:Math.min(axisRows.length,at+1+limit);
      return {items:axisRows.slice(start,end),hasMore:direction<0?start>0:end<axisRows.length};
    }};
  axisViewer=context.window.AIPhotoInfo.open(50,{history:false,navigation:axisNavigation,onAssetChange:(_id,viewer)=>viewer.setNavigationEnabled(true,true)});
  await flush();await flush();
  const axis=all(axisViewer.dialog,n=>n.className==="photo-viewer-strip")[0];axis.clientWidth=300;
  assert.equal(axis.children.length,21);assert.equal(axis.children[10].attributes["aria-current"],"true");
  assert.equal(axis.style.maxWidth,undefined,"the strip remains full width");
  assert.equal(axis.style["--strip-before"],undefined,"no synthetic blank leading space");
  assert.equal(axis.style["--strip-after"],undefined,"no synthetic blank trailing space");
  axis.scrollLeft=axis.scrollWidth-axis.clientWidth;const rightReference=axis.children[16], rightLeft=rightReference.getBoundingClientRect().left;
  axis.fire("scroll");await flush();await flush();
  assert.equal(axis.children.length,31);assert.equal(axisShown,50,"continuation does not select a photo");
  assert.equal(rightReference.getBoundingClientRect().left,rightLeft,"appending keeps the visible reference in place");
  axis.scrollLeft=axis.scrollWidth-axis.clientWidth;const recycledReference=axis.children[26],recycledLeft=recycledReference.getBoundingClientRect().left;
  axis.fire("scroll");await flush();await flush();
  assert.equal(axis.children.length,31);assert.equal(recycledReference.getBoundingClientRect().left,recycledLeft,"left recycling is compensated");
  assert.deepEqual(axis.children.map(n=>Number(n.dataset.assetId)),Array.from({length:31},(_,i)=>50+i));
  axis.scrollLeft=axis.scrollWidth-axis.clientWidth;axis.fire("scroll");await flush();await flush();
  const retained=axis.children[0];assert.equal(retained.dataset.assetId,"60");
  axisViewer.setNavigationEnabled(false,false);axisViewer.setNavigationEnabled(true,true);await flush();
  assert.equal(axis.children[0],retained,"button updates do not recenter an axis that no longer contains the main photo");
  const selected=axis.children[15];selected.click();await flush();
  assert.equal(axisShown,75);assert.equal(axis.children[15],selected,"selection preserves the thumbnail DOM and position");
  assert.equal(selected.attributes["aria-current"],"true");
  axis.scrollLeft=0;const leftReference=axis.children[0],leftLeft=leftReference.getBoundingClientRect().left;
  axis.fire("scroll");await flush();await flush();
  assert.equal(leftReference.getBoundingClientRect().left,leftLeft,"prepending preserves the visible reference");
  assert.equal(axis.children.length,31);assert.equal(axisShown,75);
  failAxis=true;axis.scrollLeft=0;axis.fire("scroll");await flush();await flush();
  const retryAxis=all(axisViewer.dialog,n=>n.className==="photo-viewer-strip-retry")[0];assert.equal(retryAxis.hidden,false);
  const callsAfterFailure=axisCalls.length;retryAxis.click();await flush();await flush();
  assert.equal(axisCalls.length,callsAfterFailure+1,"a failed continuation retries at the physical edge without another scroll");
  assert.equal(retryAxis.hidden,true);
  heldAxis={};axis.scrollLeft=0;axis.fire("scroll");await flush();
  const heldCalls=axisCalls.length;axis.scrollLeft=1;axis.fire("scroll");await flush();assert.equal(axisCalls.length,heldCalls,"one continuation at a time");
  axisViewer.close();assert.equal(axisSignal.aborted,true,"closing aborts pending thumbnail work");heldAxis.resolve();await flush();
  heldAxis=null;axisViewer=context.window.AIPhotoInfo.open(50,{history:false,navigation:axisNavigation,onAssetChange:(_id,viewer)=>viewer.setNavigationEnabled(true,true)});
  await flush();await flush();const staleStrip=all(axisViewer.dialog,n=>n.className==="photo-viewer-strip")[0];staleStrip.clientWidth=300;
  heldAxis={};staleStrip.scrollLeft=staleStrip.scrollWidth-staleStrip.clientWidth;staleStrip.fire("scroll");await flush();
  const staleSignal=axisSignal;axisViewer.setAsset(5);await flush();await flush();
  assert(staleSignal.aborted,"moving the main photo outside the window cancels the old continuation");
  heldAxis.resolve();await flush();await flush();
  assert(staleStrip.children.some(n=>n.dataset.assetId==="5"));
  assert(!staleStrip.children.some(n=>n.dataset.assetId==="70"),"old continuation cannot overwrite the relocated window");
  axisViewer.close();
  // A wide viewport with blank space must extend without a scroll event, but remain bounded.
  heldAxis=null;
  axisViewer=context.window.AIPhotoInfo.open(50,{history:false,navigation:axisNavigation});
  await flush(); await flush();
  const fillAxis=all(axisViewer.dialog,n=>n.className==="photo-viewer-strip")[0];
  fillAxis.clientWidth=1800; const fillBefore=axisCalls.length;
  for (const listener of windowEvents.resize || []) listener();
  await flush(); await flush(); await flush();
  assert.ok(axisCalls.length>fillBefore,"empty visible tail fetches bounded pages");
  assert.equal(axisCalls.at(-1)[0],1); assert.ok(fillAxis.children.length > 31 && fillAxis.children.length <= 54,"wide-window fill scales within its bound");
  axisViewer.close();
  axisViewer=context.window.AIPhotoInfo.open(1,{history:false,navigation:axisNavigation});
  await flush(); await flush();
  const extremeAxis=all(axisViewer.dialog,n=>n.className==="photo-viewer-strip")[0];
  extremeAxis.clientWidth=6000;
  for (const listener of windowEvents.resize || []) listener();
  for (let i=0;i<20;i++) await flush();
  assert.ok(extremeAxis.children.length<=96,"extreme widths retain a fixed thumbnail resource limit");
  assert.ok(extremeAxis.children.some(n=>n.dataset.assetId==="1"),"automatic filling retains the current photo");
  axisViewer.close();
  // Emulate the reserved overflow in a viewport wider than the loaded thumbnails.
  axisViewer=context.window.AIPhotoInfo.open(50,{history:false,navigation:axisNavigation});
  await flush();await flush();
  const wideAxis=all(axisViewer.dialog,n=>n.className==="photo-viewer-strip")[0];
  wideAxis.clientWidth=1800; Object.defineProperty(wideAxis,"scrollWidth",{get:()=>2000});
  let wideCalls=axisCalls.length; wideAxis.scrollLeft=200; wideAxis.fire("scroll"); await flush(); await flush();
  assert.equal(axisCalls.length,wideCalls+1,"dragging the right edge in a wide viewer loads forward");
  assert.equal(axisCalls.at(-1)[0],1);
  axisViewer.close();
  axisViewer=context.window.AIPhotoInfo.open(50,{history:false,navigation:axisNavigation}); await flush(); await flush();
  const wideLeft=all(axisViewer.dialog,n=>n.className==="photo-viewer-strip")[0];
  wideLeft.clientWidth=1800; Object.defineProperty(wideLeft,"scrollWidth",{get:()=>2200});
  wideCalls=axisCalls.length; wideLeft.scrollLeft=200; wideLeft.fire("scroll");
  wideLeft.scrollLeft=0; wideLeft.fire("scroll"); await flush(); await flush();
  assert.equal(axisCalls.length,wideCalls+1,"dragging the left edge in a wide viewer loads backward");
  assert.equal(axisCalls.at(-1)[0],-1); axisViewer.close();
  // Selecting a loaded boundary item proactively extends without relying on a scroll event.
  let followViewer, followCalls=[];
  const followNav={getWindow:()=>[], previous(){}, next(){},
    select:id=>followViewer.setAsset(id),
    getThumbnailWindow:id=>({items:axisRows.slice(Number(id)-6,Number(id)+5),hasPrevious:true,hasNext:true}),
    extendThumbnailWindow:(direction,id,limit)=>{followCalls.push([direction,Number(id),limit]);
      const at=Number(id)-1, start=direction<0?Math.max(0,at-limit):at+1, end=direction<0?at:Math.min(axisRows.length,at+1+limit);
      return {items:axisRows.slice(start,end),hasMore:direction<0?start>0:end<axisRows.length};}};
  followViewer=context.window.AIPhotoInfo.open(50,{history:false,navigation:followNav});
  await flush();await flush();
  const followStrip=all(followViewer.dialog,n=>n.className==="photo-viewer-strip")[0];followStrip.clientWidth=300;
  followStrip.scrollLeft=0; followStrip.clientWidth=180;
  const resizeCalls=followCalls.length, resizeFetches=fetches.length, resizeSrcWrites=followViewer.image.srcWrites;
  let pendingResize=null, resizeFrameCount=0;
  window.requestAnimationFrame=fn=>{pendingResize=fn; return ++resizeFrameCount;};
  window.cancelAnimationFrame=()=>{pendingResize=null;};
  for(const listener of windowEvents.resize || []) listener();
  for(const listener of windowEvents.resize || []) listener();
  resizeObservers.at(-1).callback();
  assert.equal(resizeFrameCount,1,"resize and observer changes share one animation frame");
  pendingResize(); pendingResize=null;
  const resizedSelection=followStrip.children.find(n=>n.dataset.assetId==="50").getBoundingClientRect();
  assert(resizedSelection.left>=0 && resizedSelection.right<=180,"resizing keeps the selected thumbnail visible");
  assert.equal(followCalls.length,resizeCalls); assert.equal(fetches.length,resizeFetches); assert.equal(followViewer.image.srcWrites,resizeSrcWrites);
  followStrip.children[10].click();await flush();await flush();
  assert.deepEqual(followCalls,[[1,55,10]],"selection near the loaded edge requests only one bounded continuation");
  assert(followStrip.children.some(n=>n.dataset.assetId==="55" && n.attributes["aria-current"]==="true"));
  assert(followStrip.children.length<=31);
  for(const listener of windowEvents.resize || []) listener();
  assert(pendingResize); followViewer.close(); assert.equal(pendingResize,null,"closing cancels pending resize work");
  delete window.requestAnimationFrame; delete window.cancelAnimationFrame;
  let raceViewer, releaseFollow, followSignal;
  const raceNav={getWindow:()=>[], previous(){}, next(){}, select:id=>raceViewer.setAsset(id),
    getThumbnailWindow:()=>({items:axisRows.slice(44,55),hasPrevious:true,hasNext:true}),
    extendThumbnailWindow:(direction,id,limit,signal)=>{
      if(direction>0) { followSignal=signal; return new Promise(resolve=>{releaseFollow=()=>resolve({items:axisRows.slice(55,65),hasMore:true});}); }
      return {items:axisRows.slice(34,44),hasMore:true};
    }};
  raceViewer=context.window.AIPhotoInfo.open(50,{history:false,navigation:raceNav});
  await flush();await flush();
  const raceStrip=all(raceViewer.dialog,n=>n.className==="photo-viewer-strip")[0];raceStrip.clientWidth=300;
  raceStrip.children[10].click();await flush();
  raceViewer.setAsset(46);await flush();await flush();
  assert(followSignal.aborted,"direction reversal cancels stale automatic continuation");
  releaseFollow();await flush();await flush();
  assert(raceStrip.children.some(n=>n.dataset.assetId==="46" && n.attributes["aria-current"]==="true"));
  assert(!raceStrip.children.some(n=>n.dataset.assetId==="65"),"stale automatic continuation cannot overwrite the new selection");
  raceViewer.close();
  let hiddenViewer, hiddenLoads=0, hiddenSignal, releaseHidden;
  const hiddenNav={getWindow:()=>[],previous(){},next(){},select:id=>hiddenViewer.setAsset(id),
    getThumbnailWindow:id=>{hiddenLoads++;return {items:axisRows.slice(Number(id)-6,Number(id)+5),hasPrevious:true,hasNext:true};},
    extendThumbnailWindow:(_direction,_id,_limit,signal)=>{hiddenSignal=signal;return new Promise(resolve=>{releaseHidden=()=>resolve({items:axisRows.slice(55,65),hasMore:true});});}};
  hiddenViewer=context.window.AIPhotoInfo.open(50,{history:false,navigation:hiddenNav});await flush();await flush();
  const hiddenStrip=all(hiddenViewer.dialog,n=>n.className==="photo-viewer-strip")[0];hiddenStrip.clientWidth=300;
  hiddenStrip.children[10].click();await flush();
  const hiddenToggle=all(hiddenViewer.dialog,n=>n.className==="photo-viewer-strip-toggle")[0];hiddenToggle.click();
  assert(hiddenSignal.aborted,"hiding the strip cancels pending continuation");
  hiddenViewer.setAsset(20);await flush();assert.equal(hiddenLoads,1,"hidden navigation does not fetch windows");
  releaseHidden();await flush();hiddenToggle.click();await flush();await flush();
  assert.equal(hiddenLoads,2);assert(hiddenStrip.children.some(n=>n.dataset.assetId==="20"));
  hiddenViewer.close();
  let autoRetryViewer, autoRetryCalls=0;
  const autoRetryNav={getWindow:()=>[],previous(){},next(){},select:id=>autoRetryViewer.setAsset(id),
    getThumbnailWindow:()=>({items:axisRows.slice(39,70),hasPrevious:true,hasNext:true}),
    extendThumbnailWindow:()=>{autoRetryCalls++;if(autoRetryCalls===1)throw Error("temporary");
      return {items:axisRows.slice(70,80),hasMore:true};}};
  autoRetryViewer=context.window.AIPhotoInfo.open(55,{history:false,navigation:autoRetryNav});await flush();await flush();
  const autoRetryStrip=all(autoRetryViewer.dialog,n=>n.className==="photo-viewer-strip")[0];autoRetryStrip.clientWidth=300;
  autoRetryStrip.children[30].click();await flush();await flush();
  const autoRetryButton=all(autoRetryViewer.dialog,n=>n.className==="photo-viewer-strip-retry")[0];
  assert.equal(autoRetryButton.hidden,false);autoRetryButton.click();await flush();await flush();
  assert.equal(autoRetryCalls,2);assert(autoRetryStrip.children.some(n=>n.dataset.assetId==="70" && n.attributes["aria-current"]==="true"));
  assert.equal(autoRetryStrip.children.length,31,"retry preserves current identity within the fixed bound");autoRetryViewer.close();
  let syncViewer, syncSelected=50;
  const syncNav={getWindow:id=>axisRows.slice(Math.max(0,Number(id)-11),Number(id)+10),
    previous(){},next(){},select:id=>{syncSelected=Number(id);syncViewer.setAsset(id);}};
  syncViewer=context.window.AIPhotoInfo.open(50,{history:false,navigation:syncNav});
  const syncStrip=all(syncViewer.dialog,n=>n.className==="photo-viewer-strip")[0];syncStrip.clientWidth=300;
  const middle=syncStrip.children[11], syncFirst=syncStrip.children[0];syncStrip.scrollLeft=510;
  middle.click();await flush();assert.equal(syncSelected,51);assert.equal(syncStrip.children[0],syncFirst,"synchronous adapters keep an already-loaded middle window stable");
  syncStrip.children[20].click();await flush();assert.equal(syncSelected,60);
  assert(syncStrip.children.some(n=>n.dataset.assetId==="60" && n.attributes["aria-current"]==="true"));
  assert(syncStrip.children.some(n=>n.dataset.assetId==="70"),"synchronous adapters refill near their loaded edge");syncViewer.close();
  let initialAttempts=0,initialViewer;
  const initialNav={getWindow:()=>[],select(){},previous(){},next(){},getThumbnailWindow:()=>{
    initialAttempts++;if(initialAttempts===1)throw Error("offline");return {items:[{asset_id:50}],hasPrevious:false,hasNext:false};}};
  initialViewer=context.window.AIPhotoInfo.open(50,{history:false,navigation:initialNav,onAssetChange:(_id,viewer)=>viewer.setNavigationEnabled(true,true)});
  await flush();await flush();const initialRetry=all(initialViewer.dialog,n=>n.className==="photo-viewer-strip-retry")[0];
  assert.equal(initialRetry.hidden,false,"initial window failure exposes retry");initialRetry.click();await flush();await flush();
  assert.equal(initialAttempts,2);assert.equal(initialRetry.hidden,true);initialViewer.close();
  let currentNav = "20", navViewer, movements = 0;
  const navRows = Array.from({length: 50}, (_, i) => ({asset_id: i + 1, media_type: i === 24 ? "video" : "photo"}));
  const nav = {
    getWindow: () => navRows,
    select: id => { currentNav = String(id); navViewer.setAsset(id); movements++; },
    previous: () => nav.select(String(Number(currentNav) - 1)),
    next: () => nav.select(String(Number(currentNav) + 1)),
  };
  const returnTarget = new Element("button"); document.body.append(returnTarget);
  let navClosed=[];
  navViewer = context.window.AIPhotoInfo.open(20, {history:false, navigation:nav, onClose:id=>navClosed.push(id), returnFocus:id => {
    assert.equal(id,"26"); return returnTarget;
  }});
  navViewer.setNavigationEnabled(true, true);
  const strip = all(navViewer.dialog, n=>n.className==="photo-viewer-strip")[0]; strip.clientWidth=300;
  assert.equal(strip.children.length,31,"the thumbnail window has a hard DOM bound");
  assert.equal(strip.children[24].children[1].children[0].children[0].attributes.href,"/web/assets/icons/sprite.svg#play","known videos retain their strip marker");
  assert.equal(strip.children[23].children.length,1,"ordinary photos have no video marker");
  assert.equal(strip.children.filter(n=>n.attributes["aria-current"]==="true").length,1);
  strip.children[24].click();
  assert.equal(currentNav,"25","thumbnail selection uses the adapter");
  await flush();
  navViewer.setNavigationEnabled(true,true);
  assert.equal(strip.children[24].attributes["aria-current"],"true");
  strip.scrollLeft=0; strip.fire("scroll");
  const navStage = all(navViewer.dialog,n=>n.className==="photo-viewer-stage")[0];
  navStage.clientWidth=800; navStage.clientHeight=600;
  navViewer.image.naturalWidth=800; navViewer.image.naturalHeight=600; navViewer.image.onload();
  let prevented=0;
  navStage.fire("wheel",{target:navViewer.image,deltaY:1,ctrlKey:false,preventDefault(){prevented++;}});
  navStage.fire("wheel",{target:navViewer.image,deltaY:1,ctrlKey:false,preventDefault(){prevented++;}});
  assert.equal(currentNav,"26","wheel down chooses next and inertia is throttled");
  assert.equal(strip.scrollLeft,1368,"wheel navigation leaves room ahead of the selected thumbnail");
  const atRight=strip.scrollLeft; strip.fire("scroll");
  navViewer.setNavigationEnabled(true,true); assert.equal(strip.scrollLeft,atRight,"button updates preserve the axis position");
  assert.equal(movements,2); assert.equal(prevented,2);
  navViewer.image.naturalWidth=800; navViewer.image.naturalHeight=600; navViewer.image.onload();
  navStage.fire("wheel",{target:navViewer.image,deltaY:-1,ctrlKey:true,clientX:0,clientY:0,preventDefault(){}});
  assert.equal(currentNav,"26","Ctrl wheel only zooms");
  await flush();
  strip.scrollLeft=1600; strip.fire("scroll");
  navViewer.dialog.fire("keydown",{key:"ArrowLeft",target:navViewer.dialog,preventDefault(){}});
  assert.equal(currentNav,"25","left arrow selects the previous photo"); assert.equal(strip.scrollLeft,1328,"backward navigation leaves room before the selected thumbnail"); await flush();
  navViewer.dialog.fire("keydown",{key:"ArrowRight",target:navViewer.dialog,preventDefault(){}});
  assert.equal(currentNav,"26","right arrow selects the next photo"); assert.equal(strip.scrollLeft,1368,"forward navigation leaves room on the right"); await flush();
  navViewer.close(); assert.deepEqual(navClosed,["26"],"normal close reports the last navigated identity once");
  assert.equal(strip.children.length,0,"closing releases thumbnails");
  assert.equal(returnTarget.focused,true,"focus is resolved for the last displayed photo"); returnTarget.remove();
  for (const how of ["button","escape","backdrop"]) {
    const closed=[];const probe=context.window.AIPhotoInfo.open(100,{history:false,onClose:id=>closed.push(id)});
    probe.setAsset(135);
    if(how==="button") all(probe.dialog,n=>n.className==="photo-viewer-close")[0].fire("click");
    else if(how==="escape") probe.dialog.fire("keydown",{key:"Escape",target:probe.dialog,preventDefault(){}});
    else probe.dialog.fire("click",{target:probe.dialog,clientX:-1,clientY:10});
    assert.deepEqual(closed,["135"],how+" closes once with the final viewed asset");
  }
  {
    const tagsHost = new Element("aside"); document.body.append(tagsHost);
    let editArgs;
    window.PhotoTags = {
      edit(ids, options) { editArgs = {ids, options}; },
      correction(item, asset, library) {
        assert.equal(library, "library"); assert.equal(asset, 777);
        const control = new Element("button"); control.textContent = "纠正" + item.name; return control;
      }
    };
    window.location.search = "?mws_generation=123";
    const tagsInfo = window.AIPhotoInfo.render(tagsHost, 777, {detail:detail(777)});
    await flush(); await flush();
    assert.match(tagsHost.textContent, /海边自动识别纠正海边山已排除/);
    assert.equal(all(tagsHost,n=>n.tagName==="a" && n.textContent==="海边")[0].href,
      "/?view=themes&tag=1&library=library&mws_generation=123");
    all(tagsHost,n=>n.textContent==="加载更多标签")[0].click(); await flush();
    assert.match(tagsHost.textContent, /旅行我的标签/);
    all(tagsHost,n=>n.textContent==="编辑标签")[0].click();
    assert.equal(String(editArgs.ids), "777"); assert.equal(editArgs.options.libraryId, "library");
    for (const fn of windowEvents["photo-tags-changed"]) fn({detail:{libraryId:"library", assetIds:[777]}});
    await flush();
    assert.doesNotMatch(tagsHost.textContent, /旅行我的标签/);
    tagsInfo.dispose(); tagsHost.remove();
    assert.equal(editArgs.options.isCurrent(), false);
    assert.equal(windowEvents["photo-tags-changed"].size, 0);
    const fetchBeforeTags = context.fetch;
    let releaseTag, tagWriteCount = 0;
    context.fetch = async (url, options) => {
      if (url.startsWith("/api/v1/tags/options?")) return ok({library_id:"library",items:[]});
      if (url !== "/api/v1/tags/decide") return fetchBeforeTags(url, options);
      tagWriteCount++;
      await new Promise(resolve => {releaseTag = resolve;});
      return ok({tag_id:1, member_version:1});
    };
    context.CustomEvent = class { constructor(type, init) { this.type=type; this.detail=init.detail; } };
    window.dispatchEvent = event => { for (const fn of windowEvents[event.type] || []) fn(event); };
    window.confirm = () => true;
    vm.runInContext(fs.readFileSync("src/photo_search/web/tag-editor.js","utf8"),context);
    const guarded = window.AIPhotoInfo.open(777, {history:false});
    await flush(); await flush();
    const inViewer = text => all(guarded.dialog,n=>n.textContent===text)[0];
    inViewer("移出主题").click();
    inViewer("恢复自动").click();
    assert.equal(tagWriteCount, 1);
    let blockedLink = false;
    inViewer("海边").fire("click",{preventDefault(){blockedLink=true;}});
    assert.ok(blockedLink);
    guarded.close();
    assert.ok(guarded.dialog.open, "pending tag write blocks viewer dismissal");
    releaseTag(); await flush(); await flush();
    inViewer("编辑标签").click();
    const nested = all(document.body,n=>n.className==="photo-tags-dialog")[0];
    guarded.close();
    assert.ok(nested.open && guarded.dialog.open, "editing keeps the source viewer alive");
    nested.close(); guarded.close();
    assert.equal(guarded.dialog.open, false);
    context.fetch = fetchBeforeTags;
    delete window.PhotoTags; delete window.location.search;
    delete window.confirm; delete context.CustomEvent; delete window.dispatchEvent;
  }
  const host=new Element("aside"); document.body.append(host); let chosen=0;
  let first=context.window.AIPhotoInfo.render(host,101,{onPerson:id=>{chosen=id;}});
  await flush(); await flush();
  const pendingVideoHost=new Element("aside"); document.body.append(pendingVideoHost);
  const pendingVideo=context.window.AIPhotoInfo.render(pendingVideoHost,301,{detail:{...detail(301),media_type:"video",taken_time:null,effective_time:null}});
  await flush(); await flush();
  assert.match(pendingVideoHost.textContent,/时间待处理/,"unpublished video time is explicitly pending");
  pendingVideo.dispose(); pendingVideoHost.remove();
  assert.match(host.textContent,/分辨率1200 × 800 像素/,"photo facts show source pixel resolution");
  assert.equal(fetches.filter(url=>url==="/api/v1/assets/101/ocr-text").length,1,"the shared photo-info panel requests OCR once for the viewed asset");
  const ocrSection=all(host,n=>n.className==="photo-info-ocr")[0];
  assert.ok(ocrSection,"non-empty OCR is shown in the shared information panel");
  const ocrText=all(ocrSection,n=>n.className==="photo-info-ocr-text")[0];
  assert.equal(ocrText.textContent,"发票 1280 元\n<script>alert(1)</script>","OCR preserves line breaks and treats markup as plain text");
  const ocrToggle=all(ocrSection,n=>n.tagName==="button"&&n.textContent==="展开")[0];
  assert.ok(ocrToggle,"long OCR has a disclosure control");
  ocrText.scrollHeight=0; ocrText.clientHeight=0;
  const infoDisclosure=all(host,n=>n.className==="photo-info-details")[0];
  infoDisclosure.fire("toggle"); assert.equal(ocrToggle.hidden,true);
  ocrText.scrollHeight=100; ocrText.clientHeight=50; infoDisclosure.fire("toggle");
  assert.equal(ocrToggle.hidden,false,"reopening the panel detects long OCR after hidden layout");
  ocrToggle.fire("click"); assert.equal(ocrToggle.getAttribute("aria-expanded"),"true");
  ocrToggle.fire("click"); assert.equal(ocrToggle.getAttribute("aria-expanded"),"false");
  const ocrCopy=all(ocrSection,n=>n.tagName==="button"&&n.textContent==="复制文字")[0];
  ocrCopy.fire("click"); await flush(); await flush();
  assert.equal(all(ocrSection,n=>n.className==="photo-info-copy-fallback")[0].value,"发票 1280 元\n<script>alert(1)</script>","clipboard fallback selects the exact returned OCR string");
  assert.equal(all(host,n=>n.tagName==="details"&&n.className==="photo-info-details").length,1,"the information panel can be folded without removing its contents");
  assert.equal(all(host,n=>n.tagName==="summary"&&n.textContent==="照片信息").length,1);
  assert.match(host.textContent,/D:\\相册\\旅行\\照片\\海边\.jpg/);
  assert.match(host.textContent,/\\\\server\\share\\archive\\2020\\海边\.jpg/);
  assert.match(host.textContent,/D:\\根目录照片\.jpg/,"a drive root keeps its root separator when joined");
  assert.ok(!host.textContent.includes("D:\\library\\escape.jpg"),"parent traversal is not shown as a complete path");
  assert.ok(!host.textContent.includes("D:\\library\\rooted.jpg"),"rooted relative paths are rejected");
  assert.ok(!host.textContent.includes("D:\\library\\E:drive-relative.jpg"),"drive-relative paths are rejected");
  assert.match(host.textContent,/文件时间 2020-01-02 03:04:05/);
  assert.ok(!host.textContent.includes("03:04:05.000"));
  assert.equal(maps[0].center.lng,0); assert.equal(maps[0].center.lat,0); assert.equal(maps[0].wheel,true);
  assert.equal(maps[0].marker.point.lng,0); assert.equal(maps[0].marker.point.lat,0);
  maps[0].center={lng:55,lat:66}; maps[0].zoom=18; all(host,n=>n.tagName==="button" && n.textContent==="回到拍摄位置")[0].onclick(); assert.equal(maps[0].center.lng,0); assert.equal(maps[0].zoom,15); assert.doesNotMatch(host.textContent,/百度位置：测试地点/, "standalone details do not request online location");
  assert.equal(maps[0].type,"normal");
  assert.ok(all(host,n=>n.tagName==="a" && n.textContent==="在地图相册中查看").length===1);
  assert.equal(all(host,n=>n.tagName==="button"&&n.textContent==="复制路径").length,3);
  const localButtons=all(host,n=>n.className==="photo-info-local-action");
  assert.equal(localButtons.length,10,"each PRESENT location has both local actions; missing locations do not");
  const openButton=localButtons.find(n=>n.textContent==="系统打开原图");
  openButton.fire("click"); assert.equal(openButton.disabled,true,"the clicked action disables immediately");
  openButton.fire("click"); assert.equal(postCalls.length,1,"duplicate clicks are blocked while the request is pending");
  await flush(); assert.equal(openButton.disabled,false);
  assert.match(postCalls[0].url,/assets\/101\/local-action$/);
  assert.equal(postCalls[0].options.method,"POST");
  assert.equal(postCalls[0].options.headers["X-CSRF-Token"],"synthetic-token");
  assert.deepEqual(JSON.parse(postCalls[0].options.body),{action:"open",location_id:11});
  const copy=all(host,n=>n.tagName==="button"&&n.textContent==="复制路径")[0]; copy.fire("click"); await flush();
  assert.ok(all(host,n=>n.tagName==="textarea"&&n.selected&&n.attributes["aria-label"]==="选择并复制完整路径").length===1);
  all(host,n=>n.tagName==="button"&&n.className==="photo-info-person")[0].fire("click"); assert.equal(chosen,7);
  assert.equal(all(host,n=>n.className==="photo-info-person").length,1,"different person IDs merged to one canonical ID render once");
  assert.equal((fetches.filter(url=>url==="/api/v1/assets/101/faces")).length,1,"the face list is fetched once");
  assert.equal(fetches.filter(url=>/\/persons\/\d+$/.test(url)).length,0,"canonical person names and avatars do not trigger per-person requests");
  first.dispose(); assert.equal(maps[0].removed,true);
  const longOcrHost=new Element("aside"); document.body.append(longOcrHost);
  context.window.AIPhotoInfo.render(longOcrHost,903); await flush(); await flush();
  const fullCopy=all(longOcrHost,n=>n.tagName==="button"&&n.textContent==="复制完整文字")[0];
  assert.equal(fetches.filter(url=>url==="/api/v1/assets/903/ocr-text?full=true").length,0,"complete OCR is read only on demand");
  fullCopy.fire("click"); await flush(); await flush();
  assert.equal(all(longOcrHost,n=>n.className==="photo-info-copy-fallback")[0].value,"完整识别文字","copy uses the complete result");
  assert.equal(fetches.filter(url=>url==="/api/v1/assets/903/ocr-text?full=true").length,1);
  const fullRaceHost=new Element("aside"); document.body.append(fullRaceHost);
  context.window.AIPhotoInfo.render(fullRaceHost,904); await flush(); await flush();
  all(fullRaceHost,n=>n.tagName==="button"&&n.textContent==="复制完整文字")[0].fire("click");
  context.window.AIPhotoInfo.render(fullRaceHost,902); await flush(); await flush();
  releaseFullOcr(); await flush(); await flush();
  assert.ok(!fullRaceHost.textContent.includes("旧照片全文"),"late full OCR cannot affect the next photo");
  assert.equal(all(fullRaceHost,n=>n.className==="photo-info-copy-fallback").length,0,"late full OCR is not copied");
  const ocrRaceHost=new Element("aside"); document.body.append(ocrRaceHost);
  context.window.AIPhotoInfo.render(ocrRaceHost,901); await flush(); await flush();
  assert.equal(typeof releaseOcr,"function","the first photo's OCR response is pending after its base information loads");
  context.window.AIPhotoInfo.render(ocrRaceHost,902); await flush(); await flush();
  releaseOcr(); await flush(); await flush();
  assert.ok(!ocrRaceHost.textContent.includes("late OCR leak"),"a late OCR response cannot cross a photo switch");

  let sharedFacePage=null; const changedFaces=[];
  const manager=context.window.AIPhotoInfo.open(501,{people:false,onFaces:(id,page)=>{sharedFacePage={id,page};},onFacesChanged:(id,result)=>changedFaces.push({id,result})}); await flush(); await flush();
  assert.equal(sharedFacePage.id,501,"people:false extensions receive the shared asset face result");
  assert.ok(sharedFacePage.page.faces.length>=3);
  const managerToggle=all(manager.panel,n=>n.className==="photo-face-manager-toggle")[0];
  assert.ok(managerToggle,"people:false viewer entries still expose the shared face manager");
  managerToggle.fire("click");
  const batchToggle=all(manager.panel,n=>n.tagName==="button"&&n.textContent==="批量整理")[0];
  const batchActions=all(manager.panel,n=>n.className==="photo-face-batch-actions")[0];
  assert.ok(batchActions.hidden,"batch actions remain hidden until batch mode is selected");
  const pendingGroup=all(manager.panel,n=>n.tagName==="details"&&n.className==="photo-face-group"&&n.textContent.includes("待整理 · 1"))[0];
  assert.ok(pendingGroup,"expanding the shared manager adds the pending-face group: "+manager.panel.textContent);
  assert.equal(pendingGroup.events.toggle.length,1,"pending group has a lazy-load listener");
  pendingGroup.open=true; pendingGroup.fire("toggle");
  assert.equal(pendingGroup.dataset.loaded,"true","opening pending group loads face cards lazily");
  const faceCheckbox=all(pendingGroup,n=>n.className==="photo-face-select")[0];
  assert.ok(faceCheckbox.hidden,"face selection is available only after batch mode is selected");
  batchToggle.fire("click");
  assert.equal(batchActions.hidden,false);
  assert.equal(faceCheckbox.hidden,false);
  const createFace=all(pendingGroup,n=>n.tagName==="button"&&n.textContent==="新建未命名人物")[0];
  assert.ok(createFace,"pending faces expose create-person action: "+pendingGroup.textContent);
  createFace.fire("click"); await flush(); await flush();
  assert.equal(faceWrites.length,1,"new-person action posts only for the selected face");
  assert.match(faceWrites[0].url,/faces\/2{64}\/create-person$/);
  assert.equal(faceWrites[0].options.headers["X-CSRF-Token"],"synthetic-token");
  assert.equal(JSON.parse(faceWrites[0].options.body).expected_control_revision,2);
  assert.ok(JSON.parse(faceWrites[0].options.body).request_id,"creation uses a stable idempotency key");
  assert.equal(changedFaces.length,1,"confirmed face writes notify the containing person album");
  assert.equal(changedFaces[0].id,501);
  assert.equal(changedFaces[0].result.changed,1);
  assert.equal(fetches.filter(url=>/faces\/[34]{64}\/thumbnail/.test(url)).length,0,"collapsed ignored faces do not trigger thumbnail requests");
  manager.close();

  function pendingFace(view) {
    all(view.panel,n=>n.className==="photo-face-manager-toggle")[0].fire("click");
    const group=all(view.panel,n=>n.tagName==="details"&&n.className==="photo-face-group"&&n.textContent.includes("待整理 · 1"))[0];
    group.open=true; group.fire("toggle"); return group;
  }
  let faceNavigationCount=0;
  const guarded=context.window.AIPhotoInfo.open(501,{history:false,onFacesChanged:()=>{},navigation:{next:()=>{faceNavigationCount++;},previous:()=>{faceNavigationCount++;}}});
  await flush(); await flush(); guarded.setNavigationEnabled(true,true);
  holdFaceWrite=true;
  all(pendingFace(guarded),n=>n.tagName==="button"&&n.textContent==="新建未命名人物")[0].fire("click");
  await flush(); guarded.controls.children[7].fire("click"); guarded.close();
  assert.equal(guarded.dialog.open,true,"a pending write cannot be bypassed by closing and reopening");
  assert.equal(faceNavigationCount,0,"face write in flight blocks viewer navigation");
  holdFaceWrite=false; releaseFaceWrite(); await flush(); await flush();
  guarded.controls.children[7].fire("click"); await flush();
  assert.equal(faceNavigationCount,1,"confirmed write permits navigation after completion");
  faceWriteStatus=500;
  all(pendingFace(guarded),n=>n.tagName==="button"&&n.textContent==="新建未命名人物")[0].fire("click");
  await flush(); await flush(); guarded.controls.children[7].fire("click");
  assert.equal(faceNavigationCount,1,"an unknown write outcome blocks navigation");
  all(guarded.panel,n=>n.tagName==="button"&&n.textContent==="刷新当前照片人脸")[0].fire("click");
  await flush(); await flush(); guarded.controls.children[7].fire("click"); await flush();
  assert.equal(faceNavigationCount,2,"a fresh face read clears the uncertain-write guard");
  guarded.close(); faceWriteStatus=200;
  const race=context.window.AIPhotoInfo.open(501,{history:false,onFacesChanged:()=>{}});
  await flush(); await flush();
  holdFaceWrite=true; faceWriteStatus=500;
  all(pendingFace(race),n=>n.tagName==="button"&&n.textContent==="新建未命名人物")[0].fire("click");
  await flush(); holdFaceRead=true;
  all(race.panel,n=>n.tagName==="button"&&n.textContent==="刷新当前照片人脸")[0].fire("click");
  await flush(); holdFaceWrite=false; releaseFaceWrite(); await flush();
  holdFaceRead=false; releaseFaceRead(); await flush(); await flush();
  race.close(); assert.equal(race.dialog.open,true,"a read begun during a write cannot clear an unknown outcome");
  pendingFace(race);
  all(race.panel,n=>n.tagName==="button"&&n.textContent==="刷新当前照片人脸")[0].fire("click");
  await flush(); await flush(); race.close(); assert.equal(race.dialog.open,false);
  faceWriteStatus=200;
  let observedFaces=[];
  const staleRead=context.window.AIPhotoInfo.open(501,{history:false,onFacesChanged:()=>{},onFaces:(_id,body)=>observedFaces.push(body)});
  await flush(); await flush(); const staleGroup=pendingFace(staleRead);
  holdFaceRead=true;
  all(staleRead.panel,n=>n.tagName==="button"&&n.textContent==="刷新当前照片人脸")[0].fire("click"); await flush();
  holdFaceRead=false;
  all(staleGroup,n=>n.tagName==="button"&&n.textContent==="新建未命名人物")[0].fire("click");
  await flush(); await flush(); const countBeforeOldRead=observedFaces.length;
  releaseFaceRead(); await flush(); await flush();
  assert.equal(observedFaces.length,countBeforeOldRead,"a pre-write read cannot repaint a newer face state");
  staleRead.close();
  for(const code of [409,500]) {
    faceWriteStatus=code;
    const failed=context.window.AIPhotoInfo.open(501,{onFacesChanged:()=>changedFaces.push("unexpected")});
    await flush(); await flush();
    all(pendingFace(failed),n=>n.tagName==="button"&&n.textContent==="新建未命名人物")[0].fire("click");
    await flush(); await flush();
    assert.equal(changedFaces.length,1,"rejected and unknown writes do not publish success notifications");
    failed.close();
    if (code === 500) {
      assert.equal(failed.dialog.open,true,"unknown outcomes cannot be bypassed by closing");
      all(failed.panel,n=>n.tagName==="button"&&n.textContent==="刷新当前照片人脸")[0].fire("click");
      await flush(); await flush(); failed.close();
    }
  }
  faceWriteStatus=200;
  const ordinary=context.window.AIPhotoInfo.open(501);
  await flush(); await flush();
  all(pendingFace(ordinary),n=>n.tagName==="button"&&n.textContent==="暂时忽略")[0].fire("click");
  await flush(); await flush();
  assert.equal(changeTokens.length,1,"ordinary photo pages notify existing person views after a confirmed write");
  assert.equal(changeTokens[0].key,"aisearch.persons.changed");
  ordinary.close();

  let rejectRefresh, refreshAttempts=0;
  const refreshFailure=context.window.AIPhotoInfo.open(501,{onFacesChanged:()=>++refreshAttempts===1 ? new Promise((resolve,reject)=>{rejectRefresh=reject;}) : Promise.resolve()});
  await flush(); await flush();
  all(pendingFace(refreshFailure),n=>n.tagName==="button"&&n.textContent==="新建未命名人物")[0].fire("click");
  await flush(); await flush();
  const successfulWrites=faceWrites.length;
  rejectRefresh(new Error("synthetic refresh failure")); await flush();
  assert.match(refreshFailure.panel.textContent,/人脸已保存；人物列表刷新失败/,"a delayed refresh failure remains visible after the manager is repainted");
  assert.doesNotMatch(refreshFailure.panel.textContent,/新建结果暂时无法确认/,"confirmed writes remain confirmed if a dependent read fails");
  assert.equal(faceWrites.length,successfulWrites,"a failed refresh does not resend the write");
  refreshFailure.close(); assert.equal(refreshFailure.dialog.open,true,"unconfirmed album refresh blocks closing");
  all(refreshFailure.panel,n=>n.tagName==="button"&&n.textContent==="重试刷新人物列表")[0].fire("click");
  await flush(); await flush(); refreshFailure.close(); assert.equal(refreshFailure.dialog.open,false);

  const removeViewer=context.window.AIPhotoInfo.open(501); await flush(); await flush();
  all(removeViewer.panel,n=>n.className==="photo-face-manager-toggle")[0].fire("click");
  const assignedGroup=all(removeViewer.panel,n=>n.className==="photo-face-group"&&n.textContent.includes("已归属 · 1"))[0];
  assignedGroup.open=true; assignedGroup.fire("toggle");
  all(assignedGroup,n=>n.tagName==="button"&&n.textContent==="移出人物")[0].fire("click");
  await flush(); await flush();
  const unassign=faceWrites.at(-1);
  assert.match(unassign.url,/faces\/1{64}\/assignment$/);
  assert.equal(unassign.options.method,"PUT");
  assert.equal(JSON.parse(unassign.options.body).action,"unassign","removal uses the backend's authoritative action contract");
  assert.equal(JSON.parse(unassign.options.body).expected_revision,1);
  removeViewer.close();

  const ordered=context.window.AIPhotoInfo.render(host,401);
  await flush();await flush();
  const orderedPeople=all(host,n=>n.className==="photo-info-person");
  assert.deepEqual(orderedPeople.map(n=>n.textContent),["妈妈","爸爸"],"all shared photo viewers put the most matched photos first");
  ordered.dispose();

  const stale=context.window.AIPhotoInfo.render(host,201);
  const current=context.window.AIPhotoInfo.render(host,102);
  releaseDetail(); await flush(); await flush();
  assert.match(host.textContent,/海边\.jpg/); assert.equal(maps.length,1,"late A response must not create a map for B");
  stale.dispose(); current.dispose();

  const invalidHost=new Element("aside"); document.body.append(invalidHost);
  const noGps=context.window.AIPhotoInfo.render(invalidHost,301);
  await flush(); await flush(); noGps.dispose();
  assert.ok(!invalidHost.textContent.includes("拍摄位置"),"an asset outside the current GPS member set has no map");

  const partialPeopleHost=new Element("aside"); document.body.append(partialPeopleHost);
  const partialPeople=context.window.AIPhotoInfo.render(partialPeopleHost,302);
  await flush(); await flush();
  assert.match(partialPeopleHost.textContent,/前 200 张人脸中还没有已归属人物/);
  assert.match(partialPeopleHost.textContent,/还有更多人脸待检查/);
  partialPeople.dispose();

  const closedHost=new Element("aside"); document.body.append(closedHost);
  const pending=context.window.AIPhotoInfo.render(closedHost,201); await flush();
  pending.dispose(); releaseDetail(); await flush();
  assert.ok(!closedHost.textContent.includes("2020"),"late detail after close cannot revive the panel");

  const faceCancelHost=new Element("aside"); document.body.append(faceCancelHost);
  holdFaceRead=true;
  const faceCancel=context.window.AIPhotoInfo.render(faceCancelHost,501);
  await flush(); await flush();
  assert.ok(heldFaceSignal && !heldFaceSignal.aborted);
  faceCancel.dispose(); assert.equal(heldFaceSignal.aborted,true);
  holdFaceRead=false; releaseFaceRead(); await flush();

  const photoReturn=context.window.AIPhotoInfo.render(host,501);
  await flush(); await flush();
  all(host,n=>n.className==="photo-info-person")[0].fire("click");
  assert.equal(window.location.href,"/persons?person_id=7&from_photo=photo","shared photo viewers mark their person-navigation return context");
  photoReturn.dispose();

  const trigger=new Element("button"); document.body.append(trigger);
  let previous=0,next=0;
  const viewer=context.window.AIPhotoInfo.open(101,{returnFocus:trigger,navigation:{previous:()=>previous++,next:()=>next++}});
  await flush(); await flush();
  const dialog=document.body.children.find(n=>n.className==="photo-viewer-dialog");
  assert.ok(dialog.attributes["aria-labelledby"],"the shared viewer has an accessible title");
  const collectionButton=all(dialog,n=>n.className==="photo-viewer-collection")[0];
  const hasCollectionIcon=()=>collectionButton.children.some(icon=>icon.tagName==="svg"&&icon.children.some(use=>use.attributes.href==="/web/assets/icons/sprite.svg#collection-add"));
  assert(hasCollectionIcon(),"the ready viewer action retains its visible collection icon");
  const closeButton=all(dialog,n=>n.className==="photo-viewer-close")[0];
  assert.equal(closeButton.focused,true,"opening the viewer places keyboard focus on its visible close button");
  const viewerImage=all(dialog,n=>n.tagName==="img")[0];
  const stage=all(dialog,n=>n.className==="photo-viewer-stage")[0]; stage.clientWidth=800; stage.clientHeight=600;
  viewerImage.naturalWidth=1600; viewerImage.naturalHeight=1200;
  viewerImage.onerror();
  await flush(); await flush();
  viewerImage.onerror();
  assert.match(viewerImage.src,/assets\/101\/thumbnail$/,"a missing preview falls back to the available thumbnail");
  viewerImage.onload();
  assert.match(all(dialog,n=>n.className==="photo-viewer-image-note")[0].textContent,/当前只能显示低清缩略图/);
  const zoom=all(dialog,n=>n.className==="photo-viewer-zoom-label")[0];
  assert.equal(zoom.textContent,"50%","opening a 1600x1200 preview fits the 800x600 stage without cropping");
  all(dialog,n=>n.tagName==="button"&&n.attributes["aria-label"]==="放大预览")[0].fire("click");
  assert.equal(zoom.textContent,"63%","zoom buttons use the 1.25 step and report the actual scale");
  all(dialog,n=>n.tagName==="button"&&n.textContent==="适合窗口")[0].fire("click");
  function nativeDoubleClick(id, firstDetail=1) {
    const clickTargets=[];
    for (let click=0; click<2; click++) {
      const pointerId=id+click;
      stage.fire("pointerdown",{target:viewerImage,pointerId,pointerType:"mouse",button:0,isPrimary:true,clientX:400,clientY:300});
      assert.equal(stage.hasPointerCapture(pointerId),false,"a click does not capture the pointer before a drag starts");
      stage.fire("pointerup",{target:viewerImage,pointerId,type:"pointerup"});
      const target=stage.hasPointerCapture(pointerId)?stage:viewerImage;
      clickTargets.push(target);
      stage.fire("click",{target,detail:firstDetail+click});
    }
    assert.equal(clickTargets[1],viewerImage,"the native second click remains targeted at the visible image");
    stage.fire("dblclick",{target:clickTargets[1],detail:2});
  }
  all(dialog,n=>n.tagName==="button"&&n.textContent==="适合窗口")[0].fire("click");
  nativeDoubleClick(20); assert.equal(zoom.textContent,"100%","two image click sequences switch fit to preview-pixel scale");
  nativeDoubleClick(22); assert.equal(zoom.textContent,"50%","the next image double click returns to fit");
  all(dialog,n=>n.tagName==="button"&&n.textContent==="预览 100%")[0].fire("click");
  nativeDoubleClick(24); assert.equal(zoom.textContent,"50%","a click entered at 100 percent also returns to fit on double click");
  stage.fire("dblclick",{target:stage,detail:2}); assert.equal(zoom.textContent,"50%","double clicking stage blank does not change zoom");
  all(dialog,n=>n.tagName==="button"&&n.textContent==="预览 100%")[0].fire("click");
  stage.fire("wheel",{target:viewerImage,ctrlKey:true,deltaY:-100,clientX:600,clientY:300,preventDefault(){this.prevented=true;}});
  assert.equal(zoom.textContent,"125%","Ctrl-wheel zooms while the pointer is on the image stage");
  const dragStart={target:viewerImage,pointerId:1,pointerType:"mouse",button:0,isPrimary:true,clientX:100,clientY:100};
  stage.fire("pointerdown",dragStart);
  assert.equal(stage.hasPointerCapture(1),false,"pointer capture waits until movement crosses the drag threshold");
  stage.fire("pointermove",{target:viewerImage,pointerId:1,clientX:102,clientY:100});
  assert.equal(stage.hasPointerCapture(1),false,"sub-threshold movement stays a click");
  stage.fire("pointermove",{target:viewerImage,pointerId:1,clientX:1200,clientY:100});
  assert.equal(stage.hasPointerCapture(1),true,"a real drag captures the pointer after crossing the threshold");
  assert.match(viewerImage.style.transform,/translate\(600px,0px\)/,"drag pan is clamped at the image boundary");
  stage.fire("pointerup",{target:stage,pointerId:1,type:"pointerup"});
  assert.equal(stage.hasPointerCapture(1),false,"pointer capture is released when dragging ends");
  stage.fire("click",{target:stage,detail:1});
  stage.fire("pointerdown",{target:viewerImage,pointerId:2,pointerType:"mouse",button:0,isPrimary:true,clientX:400,clientY:300});
  stage.fire("pointerup",{target:viewerImage,pointerId:2,type:"pointerup"});
  stage.fire("click",{target:viewerImage,detail:2});
  stage.fire("dblclick",{target:stage,detail:2});
  assert.equal(zoom.textContent,"125%","a drag followed by a click pair cannot synthesize a zoom toggle, even when capture retargets it to the stage");
  nativeDoubleClick(30); assert.equal(zoom.textContent,"50%","a clean native double click works again after a drag");
  viewer.setNavigationEnabled(true,true);
  viewer.setPosition("第 2 张");
  assert.equal(viewer.controls.children[5].textContent,"上一张","setting position does not overwrite the previous button label");
  assert.equal(viewer.controls.children[6].textContent,"第 2 张","the position status is rendered in its own navigation slot");
  dialog.fire("keydown",{target:closeButton,key:"ArrowRight",preventDefault(){this.prevented=true;}});
  assert.equal(next,1,"right arrow advances the viewer sequence");
  const input=new Element("INPUT"); dialog.fire("keydown",{target:input,key:"ArrowRight",preventDefault(){}});
  assert.equal(next,1,"arrow keys in text inputs do not hijack their editing behavior");
  dialog.fire("keydown",{target:{closest:selector=>selector===".photo-info-map"},key:"ArrowRight",preventDefault(){assert.fail("map keyboard input must not be prevented")}});
  assert.equal(next,1,"arrow keys inside the map do not change the media");
  const priorMap=maps.at(-1); priorMap.center={lng:121.25,lat:31.25}; priorMap.zoom=17;
  viewer.setAsset(101); await flush(); await flush();
  assert.equal(maps.at(-1).center.lng,121.25,"same media refresh preserves map center");
  assert.equal(maps.at(-1).zoom,17,"same media refresh preserves zoom");
  dialog.fire("click",{target:dialog.children[0]});
  assert.equal(dialog.open,true,"clicks inside the photo viewer do not dismiss it");
  for (const point of [[1,1],[799,1],[1,599],[799,599],[400,300]]) {
    dialog.fire("click",{target:dialog,clientX:point[0],clientY:point[1]});
    assert.equal(dialog.open,true,"clicks inside the dialog and its edges must not close it");
  }
  dialog.fire("click",{target:dialog,clientX:801,clientY:300});
  assert.equal(dialog.open,false,"clicking outside the dialog dismisses the shared viewer");
  assert.equal(trigger.focused,true,"closing the viewer restores focus to its opener");
  await flush();
  assert.equal(maps.at(-1).removed,true,"closing the viewer removes its map instance");

  const staleActionHost=new Element("aside"); document.body.append(staleActionHost);
  const pendingAction=context.window.AIPhotoInfo.render(staleActionHost,101); await flush(); await flush();
  deferLocal=true;
  all(staleActionHost,n=>n.className==="photo-info-local-action"&&n.textContent==="定位文件位置")[0].fire("click");
  await flush(); pendingAction.dispose(); staleActionHost.replaceChildren(new Element("p")); releaseLocal(); await flush();
  assert.ok(!staleActionHost.textContent.includes("已请求资源管理器定位"),"a response after dispose cannot update the replacement panel");

  const savedValues=new Map(); let historyPushes=0, historyBacks=0; const replacements=[];
  window.location={href:"http://localhost/search?q=lake",origin:"http://localhost",replace:path=>replacements.push(path),assign:path=>replacements.push(path)};
  window.sessionStorage={getItem:key=>savedValues.get(key)||null,setItem:(key,value)=>savedValues.set(key,value),removeItem:key=>savedValues.delete(key)};
  const historyStack=[{state:null}], popstateListeners=new Set(); let historyIndex=0;
  window.history={
    get state(){return historyStack[historyIndex].state;},
    replaceState(state){historyStack[historyIndex].state=state;},
    pushState(state){historyPushes++;historyStack.splice(historyIndex+1);historyStack.push({state});historyIndex++;},
    back(){historyBacks++;if(historyIndex){historyIndex--;popstateListeners.forEach(listener=>listener({state:this.state}));}},
    forward(){if(historyIndex+1<historyStack.length){historyIndex++;popstateListeners.forEach(listener=>listener({state:this.state}));}},
  };
  window.addEventListener=(name,listener)=>{if(name==="popstate")popstateListeners.add(listener);};
  window.removeEventListener=(name,listener)=>{if(name==="popstate")popstateListeners.delete(listener);};
  let contextOriginAsset = null;
  window.location.pathname="/search"; window.location.search="?q=lake"; window.location.hash="";
  const contextViewer=context.window.AIPhotoInfo.open(960,{history:false,contextFolder:{sourceId:2,path:"乙"},onContextBrowse:id=>{contextOriginAsset=id;}});
  await flush(); await flush();
  const contextControls=all(contextViewer.dialog,n=>n.className==="photo-viewer-context")[0];
  const contextActions=all(contextControls,n=>n.className==="photo-viewer-context-actions")[0];
  assert.equal(contextActions.children.filter(x=>x.dataset.contextKind).every(x=>x.disabled),true,"file time cannot enable capture choices");
  const contextFolderButton=contextActions.children.find(x=>x.textContent==="同一文件夹");
  contextFolderButton.fire("click"); await flush();
  contextViewer.setAsset(961); await flush(); await flush(); releaseContextFolder(); await flush(); await flush();
  assert.equal(contextOriginAsset,null,"late response cannot navigate for a previously viewed asset");
  contextFolderButton.fire("click"); await flush(); await flush();
  assert.equal(contextOriginAsset,"961");
  const contextHandoff=JSON.parse(savedValues.get("aisearch.context-browse.v1"));
  assert.equal(contextHandoff.assetId,"961"); assert.equal(contextHandoff.sourceId,2); assert.equal(contextHandoff.path,"乙");
  assert.equal(contextHandoff.returnUrl,"/search?q=lake");
  assert.equal(replacements.pop(),"/?context_browse=1&context_token="+encodeURIComponent(contextHandoff.handoffToken)); contextViewer.close();
  const blocked=context.window.AIPhotoInfo.open(101,{beforeClose:()=>false,onOpenFullDetails:()=>assert.fail("busy viewer must not navigate")});
  const blockedDetails=all(blocked.dialog,n=>n.className==="photo-viewer-details")[0];
  blockedDetails.fire("click"); assert.equal(replacements.length,0,"beforeClose blocks full-details navigation");
  blocked.close(); assert.equal(historyBacks,0,"a rejected close preserves its owned history entry");
  blocked.dialog.close(); await flush();
  assert.equal(historyBacks,1,"ordinary close keeps the viewer's existing history behavior");
  historyStack[historyIndex].state={searchHistoryEntry:true,searchHistoryEntryId:"search-entry-test",searchSnapshotToken:"search-snapshot-test"};
  const historyClosed=[], ownership=[];
  const routeListener=event=>ownership.push(context.window.AIPhotoInfo.ownsHistoryTransition(event));
  window.addEventListener("popstate",routeListener);
  const backForwardViewer=context.window.AIPhotoInfo.open(105,{onClose:id=>historyClosed.push(id)});
  backForwardViewer.setAsset(135);
  const navigatedCollectionButton=all(backForwardViewer.dialog,n=>n.className==="photo-viewer-collection")[0];
  assert(navigatedCollectionButton.children.some(icon=>icon.tagName==="svg"&&icon.children.some(use=>use.attributes.href==="/web/assets/icons/sprite.svg#collection-add")),"changing the viewed asset restores the collection icon");
  assert.equal(window.history.state.searchHistoryEntryId,"search-entry-test","the viewer marker preserves the owning search history entry");
  assert.equal(window.history.state.searchSnapshotToken,"search-snapshot-test","the viewer marker preserves the owning search snapshot");
  assert.equal(popstateListeners.size,2,"opening a new viewer releases the closed viewer listener whose Forward entry was replaced");
  window.history.back();
  assert.equal(backForwardViewer.dialog.open,false,"Back closes the viewer and returns to its prior page state");
  assert.deepEqual(historyClosed,["135"],"Back closes once with the last viewed asset");
  window.history.forward();
  assert.equal(backForwardViewer.dialog.open,true,"Forward reopens the viewer state without adding another history entry");
  assert.equal(historyPushes,2,"restoring a viewer through Forward reuses its existing history entry");
  backForwardViewer.close();
  assert.deepEqual(ownership,[true,true,true],"Back, Forward and button close belong to the same viewer session");
  assert.equal(context.window.AIPhotoInfo.ownsHistoryTransition({state:{unrelated:true}}),false,"same URL with a different history state remains page navigation");
  window.removeEventListener("popstate",routeListener);
  assert.equal(historyBacks,3,"closing a Forward-restored viewer returns to its prior page state");
  historyStack.splice(historyIndex+1); historyStack.push({state:{searchHistoryEntry:true,searchHistoryEntryId:"search-entry-restored",searchSnapshotToken:"search-snapshot-restored",photoViewerKey:"restored-search-viewer"}}); historyIndex++;
  const beforeRestoredViewerPushes=historyPushes;
  const restoredSearchViewer=context.window.AIPhotoInfo.open(106,{historyEntryKey:"restored-search-viewer"});
  assert.equal(historyPushes,beforeRestoredViewerPushes,"restoring a viewer from a browser history entry reuses its marker");
  window.history.back();
  assert.equal(restoredSearchViewer.dialog.open,false,"Back from a restored viewer closes it to the saved search state");
  window.history.forward();
  assert.equal(restoredSearchViewer.dialog.open,true,"Forward reopens the restored viewer from the same history marker");
  assert.equal(historyPushes,beforeRestoredViewerPushes,"reopening the restored viewer does not add a duplicate history entry");
  restoredSearchViewer.close();
  const detailRaceViewer=context.window.AIPhotoInfo.open(201,{history:false});
  const raceButton=all(detailRaceViewer.dialog,n=>n.className==="photo-viewer-details")[0];
  raceButton.fire("click"); detailRaceViewer.setAsset(202); await flush(); await flush();
  const raceDetails=all(detailRaceViewer.dialog,n=>n.className==="photo-viewer-full-details")[0];
  assert.match(raceDetails.textContent,/#202/,"expanded details follow the latest asset");
  releaseDetail(); await flush(); await flush();
  assert.match(raceDetails.textContent,/#202/,"late old details cannot replace current details");
  assert.doesNotMatch(raceDetails.textContent,/#201/);
  detailRaceViewer.close();
  const detailNavigationBacks=historyBacks;
  const navigated=[];
  const changing=context.window.AIPhotoInfo.open(101,{onOpenFullDetails:id=>{navigated.push(id);context.window.AIPhotoInfo.navigateToDetails(id,"search");}});
  changing.setAsset(202);
  const detailsButton=all(changing.dialog,n=>n.className==="photo-viewer-details")[0];
  await flush(); await flush();
  detailsButton.fire("click");
  const inlineDetails=all(changing.dialog,n=>n.className==="photo-viewer-full-details")[0];
  assert.equal(inlineDetails.hidden,false,"full details expand inside the current viewer");
  assert.match(inlineDetails.textContent,/#202/,"expanded details use the latest asset");
  assert.equal(all(inlineDetails,n=>n.tagName==="summary" && n.textContent==="更多信息与位置记录").length,0,"details are shown without another disclosure");
  assert.deepEqual(navigated,[],"expanding details never navigates");
  detailsButton.fire("click"); assert.equal(inlineDetails.hidden,true,"details can be collapsed");
  context.window.AIPhotoInfo.navigateToDetails(202,"search");
  assert.equal(historyBacks,detailNavigationBacks,"explicit legacy detail navigation does not go Back");
  assert.equal(changing.dialog.open,true,"successful details navigation keeps the viewer open as the browser Back target");
  assert.equal(historyPushes,3,"each viewer owns one modal history entry");
  assert.deepEqual(replacements,["/#/asset/202/details"],"navigation pushes the explicit details route above the viewer entry");
  const returnIntent=context.window.AIPhotoInfo.consumeDetailReturn("202");
  assert.equal(returnIntent.source,"search"); assert.equal(returnIntent.path,"/search?q=lake","a one-time same-origin source path is available for safe return");
  assert.equal(returnIntent.requiresBackstop,false,"a viewer-owned history transition already has an in-app predecessor");
  assert.equal(context.window.AIPhotoInfo.consumeDetailReturn("202"),null,"the source return intent is consumed once");
  assert.equal(context.window.AIPhotoInfo.restoreDetailReturn("202",returnIntent),true,"return-to-viewer can re-arm the validated source intent");
  assert.equal(context.window.AIPhotoInfo.consumeDetailReturn("202").path,"/search?q=lake");
  let favoriteChanges=0;
  const favoriteViewer=context.window.AIPhotoInfo.open(601,{history:false,onFavoriteChanged:()=>favoriteChanges++});
  await flush(); await flush();
  const favoriteButton=all(favoriteViewer.dialog,n=>n.className==="photo-viewer-favorite")[0];
  assert.equal(favoriteButton.attributes["aria-pressed"],"false");
  assert.equal(favoriteButton.disabled,false,"authoritative state enables the favorite action");
  favoriteButton.onclick(); await flush(); await flush();
  assert.equal(favoriteButton.attributes["aria-pressed"],"true","successful write updates accessible state");
  assert.equal(favoriteChanges,1,"the active asset write notifies its owning page once");
  favoriteViewer.close();
  holdFavoriteWrite=true; const lateChanges=[];
  const lateFavoriteViewer=context.window.AIPhotoInfo.open(601,{history:false,onFavoriteChanged:(id,body)=>lateChanges.push([id,body.is_favorite])});
  await flush();await flush();
  const lateFavoriteButton=all(lateFavoriteViewer.dialog,n=>n.className==="photo-viewer-favorite")[0];
  lateFavoriteButton.onclick(); await flush(); lateFavoriteViewer.setAsset(602); await flush();await flush();
  releaseFavoriteWrite(); await flush();await flush();
  assert.deepEqual(lateChanges,[["601",true]],"a late favorite write updates the original card after navigation");
  assert.equal(lateFavoriteButton.attributes["aria-pressed"],"false","a late write never repaints the new photo");
  lateFavoriteViewer.close(); holdFavoriteWrite=false;
  const racingViewer=context.window.AIPhotoInfo.open(701,{history:false});
  racingViewer.setAsset(702);
  await flush(); await flush();
  releaseFavoriteState(); await flush(); await flush();
  const racingButton=all(racingViewer.dialog,n=>n.className==="photo-viewer-favorite")[0];
  assert.equal(racingButton.attributes["aria-pressed"],"false","a late favorite state for the prior asset cannot repaint the current asset");
  racingViewer.close();
  const panViewer=context.window.AIPhotoInfo.open(801,{history:false,mediaType:"photo"});
  const panStage=all(panViewer.dialog,n=>n.className==="photo-viewer-stage")[0];
  panStage.clientWidth=800; panStage.clientHeight=600;
  panViewer.image.naturalWidth=1200; panViewer.image.naturalHeight=1600; panViewer.image.onload();
  panViewer.controls.children[2].fire("click");
  assert.match(panViewer.image.style.transform,/translate\(-50%,-50%\)/,"image position uses an explicit stage-center origin");
  panStage.fire("pointerdown",{target:panViewer.image,pointerId:2,pointerType:"mouse",button:2,isPrimary:true,clientX:0,clientY:0});
  assert.equal(panStage.hasPointerCapture(2),false,"secondary mouse buttons do not start a drag");
  panStage.fire("pointerdown",{target:panViewer.image,pointerId:2,pointerType:"touch",isPrimary:false,clientX:0,clientY:0});
  assert.equal(panStage.hasPointerCapture(2),false,"secondary touch pointers do not start a drag");
  panStage.fire("pointerdown",{target:panViewer.image,pointerId:3,pointerType:"mouse",button:0,isPrimary:true,clientX:0,clientY:0});
  panStage.fire("pointermove",{pointerId:3,clientX:0,clientY:-1000});
  assert.match(panViewer.image.style.transform,/translate\(0px,-500px\)$/,"vertical pan reaches the lower photo edge without extra blank space");
  panStage.fire("pointermove",{pointerId:3,clientX:0,clientY:1000});
  assert.match(panViewer.image.style.transform,/translate\(0px,500px\)$/,"vertical pan reaches the upper photo edge without extra blank space");
  assert.equal(panStage.hasPointerCapture(3),true);
  panStage.fire("pointercancel",{pointerId:3});
  assert.equal(panStage.hasPointerCapture(3),false,"pointer cancellation releases capture");
  panViewer.setAsset(802,{mediaType:"photo"});
  panViewer.image.naturalWidth=600; panViewer.image.naturalHeight=2400; panViewer.image.onload();
  assert.equal(panViewer.image.style.width,"150px","long portrait fits the stage in fit mode");
  panStage.clientWidth=400; panStage.clientHeight=300; resizeObservers.at(-1).callback();
  assert.equal(panViewer.image.style.width,"75px","fit mode recomputes after the available stage shrinks");
  panStage.clientWidth=800; panStage.clientHeight=600; resizeObservers.at(-1).callback();
  assert.equal(panViewer.image.style.width,"150px");
  panViewer.controls.children[2].fire("click");
  panStage.fire("pointerdown",{target:panViewer.image,pointerId:4,pointerType:"touch",isPrimary:true,clientX:0,clientY:0});
  panStage.fire("pointermove",{pointerId:4,clientX:0,clientY:-2000});
  assert.match(panViewer.image.style.transform,/translate\(0px,-900px\)$/,"long portrait can pan to its lower edge");
  panStage.fire("pointerdown",{target:panViewer.image,pointerId:5,pointerType:"mouse",button:0,isPrimary:true,clientX:0,clientY:0});
  assert.equal(panStage.hasPointerCapture(5),false,"a second pointer cannot steal an active drag");
  panViewer.setAsset(803,{mediaType:"photo"});
  assert.equal(panStage.hasPointerCapture(4),false,"changing assets releases the old pointer capture");
  panViewer.image.naturalWidth=1600; panViewer.image.naturalHeight=1200; panViewer.image.onload();
  panViewer.controls.children[2].fire("click");
  panStage.fire("pointerdown",{target:panViewer.image,pointerId:6,pointerType:"mouse",button:0,isPrimary:true,clientX:0,clientY:0});
  panStage.fire("pointermove",{pointerId:6,clientX:2000,clientY:2000});
  assert.match(panViewer.image.style.transform,/translate\(400px,300px\)$/,"landscape pan reaches the opposite horizontal and vertical edges");
  panStage.clientWidth=1200; panStage.clientHeight=900; resizeObservers.at(-1).callback();
  assert.equal(panViewer.image.style.width,"1600px","zoom mode preserves the selected scale after resize");
  assert.match(panViewer.image.style.transform,/translate\(200px,150px\)$/,"zoom mode clamps to the new stage edges");
  assert.equal(panViewer.image.style.width,"1600px","zoom mode preserves the selected scale after resize");
  panStage.fire("pointerup",{pointerId:6});
  assert.equal(panStage.hasPointerCapture(6),false,"pointer release clears capture");
  panViewer.setAsset(804,{mediaType:"photo"});
  panViewer.image.naturalWidth=120; panViewer.image.naturalHeight=80; panViewer.image.onload();
  assert.equal(panViewer.image.style.width,"120px","small images remain at 100% in fit mode");
  const panObserver=resizeObservers.at(-1); panViewer.close();
  assert.equal(panObserver.disconnected,true,"closing the viewer disconnects its resize observer");
  window.__aiPhotoDetailHandoff=null; document.referrer="http://localhost/elsewhere";
  savedValues.set("aisearch.photo-detail-return.v1",JSON.stringify({assetId:"202",source:"search",path:"/search?q=lake",requiresBackstop:false,handoffKey:"stale",savedAt:Date.now()}));
  assert.equal(context.window.AIPhotoInfo.consumeDetailReturn("202").invalid,true,"a stale same-asset session intent without the current transition or matching referrer is rejected");
  assert.equal(savedValues.has("aisearch.photo-detail-return.v1"),false,"rejected stale intents are cleared once");
  window.sessionStorage={getItem(){throw new Error("storage unavailable");},removeItem(){throw new Error("storage unavailable");},setItem(){throw new Error("storage unavailable");}};
  assert.equal(context.window.AIPhotoInfo.consumeDetailReturn("202").invalid,true,"storage denial is distinguishable from a direct route with no source intent");
  assert.equal(changing.dialog.open,true,"the viewer remains available beneath the details route for Back");
  assert.equal(popstateListeners.size,1,"the viewer retains its history listener so Back can restore it");
  assert.equal(historyBacks,detailNavigationBacks,"entering details does not consume the viewer history entry");
  console.log("photo detail probe complete");
})().catch(error=>{console.error(error);process.exitCode=1;});
