const fs=require('fs');
let harness=fs.readFileSync('tests/unit/fixtures/p4_map_stall_probe.js','utf8').split('(async()=>{')[0];
harness=harness.replace('state(){return {assets:gridAssets,version,pointSnapshot,gridScope,sequence}}','setFocus(){focusIntent={assetId:"17",asset:{asset_id:17,longitude:1,latitude:2},version:1,attempts:1,centered:true}},state(){return {assets:gridAssets,version,pointSnapshot,gridScope,sequence,focusIntent}}');
eval(harness+`
(async()=>{let x=setup();x.c.probe.setBudget(1000,5000);x.c.probe.setFocus();x.c.probe.refresh();let a=take(x.requests,'/assets?'),p=take(x.requests,'/points?');assert(a.url.includes('focus_asset_id=17'));a.resolve(assets(1,17));p.resolve(points(2));await flush();a=take(x.requests,'/assets?');p=take(x.requests,'/points?');assert(a.url.includes('focus_asset_id=17'),'retry keeps target identity');a.resolve(assets(1,17));p.resolve(points(1));await flush();assert.equal(x.c.probe.state().assets[0].asset_id,17);assert.equal(x.c.probe.state().focusIntent,null);
 x=setup();x.c.probe.setBudget(1000,5000);x.c.BMap={Point:class {constructor(lng,lat){this.lng=lng;this.lat=lat}}};x.c.m.centerAndZoom=()=>{};x.c.m.getCenter=()=>({lng:1,lat:2});x.c.probe.setFocus();x.c.probe.refresh();
 a=take(x.requests,'/assets?');p=take(x.requests,'/points?');a.resolve(assets(1,17));p.resolve(points(2));await flush();
 a=take(x.requests,'/assets?');p=take(x.requests,'/points?');a.resolve(assets(2,17));p.resolve(points(2));await flush();
 let lookup=take(x.requests,'asset_id=17');lookup.resolve(assets(2,17));await flush();await pause(300);await flush();
 a=take(x.requests,'/assets?');p=take(x.requests,'/points?');assert(a.url.includes('focus_asset_id=17'));a.resolve(assets(2,17));p.resolve(points(2));await flush();
 assert.equal(x.c.probe.state().assets[0].asset_id,17);assert.equal(x.c.probe.state().focusIntent,null);
 })().catch(e=>{console.error(e);process.exitCode=1});
`);
