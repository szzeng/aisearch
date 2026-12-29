"use strict";
const fs = require("fs"), vm = require("vm"), assert = require("assert");
const listeners = {}, elements = {};
function element() {
  return {hidden:false, disabled:false, textContent:"", children:[], listeners:{},
    replaceChildren(){this.children=[];}, appendChild(item){this.children.push(item);}, append(...items){this.children.push(...items);},
    addEventListener(type, fn){this.listeners[type]=fn;}, setAttribute(){}, querySelector(){return null;}};
}
const document = {hidden:false, addEventListener(type, fn){listeners[type]=fn;},
  getElementById(name){return elements[name] || (elements[name]=element());}, createElement(){return element();}};
const window = {scrollY:0, scrollTo(){}, requestAnimationFrame(fn){fn();}, location:{href:"http://127.0.0.1/?view=memories&section=events"},
  history:{pushState(){}}, PhotoMemoriesUI:{tile(){return element();}}, crypto:{randomUUID(){return "id";}}};
vm.runInNewContext(fs.readFileSync("src/photo_search/web/photo-events.js", "utf8"),
  {window, document, AbortController, URL, setTimeout, clearTimeout, console});
listeners.DOMContentLoaded();
let progress={checked_assets:28,eligible_photos:25,earlier_unknown:false,
              position_date:'2024-02-03',range_start_date:'2024-02-03',range_end_date:'2024-05-02'};
let complete=true, paused=null, full_history=false;
const request=()=>Promise.resolve({body:{events:[],complete,can_scan_older:!full_history,full_history,progress,paused_reason:paused}});
window.PhotoEventsUI.enter(request,()=>true,null,undefined,true);
setTimeout(()=>{
  const output=elements['photo-events-progress'];
  assert.strictEqual(output.hidden,false);
  assert(output.textContent.includes('28 项有时间记录的内容'));
  assert(output.textContent.includes('照片和视频 25 项'));
  assert(output.textContent.includes('已覆盖至：2024-02-03'));
  assert(output.textContent.includes('2024-05-02'));
  progress={...progress,checked_assets:0,eligible_photos:0,earlier_unknown:true};
  window.PhotoEventsUI.enter(request,()=>true,null,undefined,true);
  setTimeout(()=>{
    assert(output.textContent.includes('此前检查数量未记录'));
    assert(!output.textContent.includes('已检查 0 项'));
    progress={...progress,checked_assets:7,eligible_photos:5};
    window.PhotoEventsUI.enter(request,()=>true,null,undefined,true);
    setTimeout(()=>{
      assert(output.textContent.includes('自更新后检查 7 项'));
      assert(output.textContent.includes('照片和视频 5 项'));
      assert(output.textContent.includes('此前数量未记录'));
      complete=false; paused='budget';
      progress={...progress,checked_assets:1000,eligible_photos:675,earlier_unknown:false,position_date:'2024-04-25'};
      window.PhotoEventsUI.enter(request,()=>true,null,undefined,true);
      setTimeout(()=>{
        assert(output.textContent.includes('1,000 项有时间记录的内容'));
        assert(output.textContent.includes('照片和视频 675 项'));
        assert(output.textContent.includes('当前检查位置：2024-04-25'));
        assert(elements['photo-events-status'].textContent.includes('暂停'));
        complete=true; paused=null; full_history=true;
        window.PhotoEventsUI.enter(request,()=>true,null,undefined,true);
        setTimeout(()=>{
          assert(output.textContent.includes('已扫描全部历史'));
          assert(elements['photo-events-older'].hidden);
          const status=elements['photo-events-status'];
          assert(status.textContent.includes('已检查全部历史，暂未发现精彩事件'));
          assert(!status.textContent.includes('重新整理全部'));
          let saved=true,home=false;
          const stale=()=>Promise.resolve({body:{events:[],complete:true,updating:true,simple_mode:true,
            has_saved_result:saved,home_base_requires_rebuild:home,requires_rebuild:true,full_history:true,progress}});
          window.PhotoEventsUI.enter(stale,()=>true,null,undefined,true);
          setTimeout(()=>{
            assert(status.textContent.includes('请点“重新整理全部”'));
            assert(status.textContent.includes('上次结果仅供参考'));
            assert(elements['photo-events-continue'].hidden);
            assert(output.textContent.includes('上次整理'));
            assert(!output.textContent.includes('正在准备'));
            saved=false;home=true;
            window.PhotoEventsUI.enter(stale,()=>true,null,undefined,true);
            setTimeout(()=>{
              assert(status.textContent.includes('常住地设置已保存'));
              assert(status.textContent.includes('重新整理全部'));
              assert(!status.textContent.includes('上次结果'));
              assert(output.hidden);
            },15);
          },15);
        },15);
      },15);
    },15);
  },15);
},15);
