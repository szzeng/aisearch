const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/persons-albums.js','utf8');
let resumed=0,resets=0,refreshes=0,scopes=0,suspended=true;
const timeline={resume(){resumed++;suspended=false},snapshot(){return {suspended}},reset(){resets++},refresh(){refreshes++;return Promise.resolve({})},setScope(){scopes++;return Promise.resolve({})}};
const state={timeline,timelineScopeKey:'same',photoIds:[],photoListSeq:0},elements={};
const ctx={state,window:{PhotoTimeline:{}},timelineScope:()=>({kind:'person',person_id:1}),timelineKey:()=> 'same',
 $:id=>elements[id]||(elements[id]={hidden:false,dataset:{}}),syncDirectoryPagers(){},Promise,Boolean};
vm.createContext(ctx);vm.runInContext(src.slice(src.indexOf('  function showTimeline('),src.indexOf('  function personWindowNavigation(')),ctx);
(async()=>{await ctx.showTimeline(false);assert.equal(resumed,1);assert.equal(resets,0,'return from hidden timeline retains pages');
 await ctx.showTimeline(false);assert.equal(resets,1,'active explicit reload still refreshes');
 suspended=true;await ctx.showTimeline(false,undefined,{});assert.equal(refreshes,1,'face write still refreshes');assert.equal(scopes,0);
})().catch(e=>{console.error(e);process.exitCode=1});
