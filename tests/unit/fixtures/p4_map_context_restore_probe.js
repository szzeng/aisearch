const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const code=fs.readFileSync('src/photo_search/web/map.js','utf8');
let requests=[],pending,drawn=[],alerts=[],node={textContent:''};
const b={west:1,east:2,south:1,north:2,coordinate_mode:'baidu'};
const ctx={sequence:4,selectionGeneration:0,contextReturnEpoch:0,cellPaging:null,version:8,baiduRevision:3,captureRevision:5,captureRules:1,pendingFocusScroll:null,selectedAsset:null,
 isTimeOrder:()=>true,sameBounds:(a,b)=>JSON.stringify(a)===JSON.stringify(b),
 fetchCellMembers:(...args)=>{requests.push(args);return new Promise(r=>pending=r)},
 showMapRetry:m=>alerts.push(m),drawGrid:body=>drawn.push(body),updateSelectedTile:()=>{},$:()=>node};
vm.createContext(ctx);vm.runInContext(code.slice(code.indexOf('  function restoreContextGrid('),code.indexOf('  function requestCellPage(')),ctx);
const saved={assetId:'234',bounds:b,memberVersion:8,baiduRevision:3,captureRevision:5,captureRules:1,pendingFocusScroll:null,selectedAsset:null,selection:{id:null,ids:['a','b'],zoom:9,total:80}};
const body={member_version:8,baidu_coordinate_revision:3,catalog_filter_revision:5,time_rules_version:1,total:80,assets:[{asset_id:234}]};
(function(){const history={state:{contextBrowseOriginToken:'a',contextMapSnapshot:{context:{assetId:'234'}}},replaceState(s){this.state=s}};
 const x={window:{history,location:{href:'/map'}},contextReturnEpoch:7,Object};vm.createContext(x);
 vm.runInContext(code.slice(code.indexOf('  function takeContextMapSnapshot('),code.indexOf('  window.addEventListener("pageshow"')),x);
 assert.equal(x.takeContextMapSnapshot().context.interactionEpoch,7);assert.equal(history.state.contextMapSnapshot,undefined);
})();
(async()=>{ctx.restoreContextGrid(saved,b,4);assert.equal(requests[0][4].focus_asset_id,234);pending(body);await Promise.resolve();assert.equal(drawn.length,1);assert.equal(ctx.pendingFocusScroll,'234');
 ctx.restoreContextGrid(saved,b,4);ctx.selectionGeneration++;pending(body);await Promise.resolve();assert.equal(drawn.length,1,'late response is ignored');
 const prior=ctx.cellPaging;saved.interactionEpoch=0;ctx.restoreContextGrid(saved,b,4);ctx.contextReturnEpoch++;pending(body);await Promise.resolve();
 assert.equal(ctx.cellPaging,prior,'user interaction must not replace the active map scope');
 ctx.version=9;ctx.restoreContextGrid(saved,b,4);assert.equal(requests.length,3);assert.match(alerts.at(-1),/范围已变化/);
})().catch(e=>{console.error(e);process.exitCode=1});
