import shutil
import subprocess
from pathlib import Path


def test_truncated_candidates_show_one_clear_notice_for_either_source():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function successNotices(body)'),b=src.indexOf('\n  //: P4-00B:',a);
assert(a>=0&&b>a);const ctx={captureCondition(){return {present:false};},number:Number,safeText:String,
 state:{search:{lastRequestBody:null}},DEFAULT_SIMILAR_TOP_K:5000};
vm.createContext(ctx);vm.runInContext(src.slice(a,b)+'\nthis.successNotices=successNotices;',ctx);
for (const hits of [[], [{asset_id: 1}]]) {
 const messages = ctx.successNotices({hits, tag_filter:{fixed_id:2}}).map(n => n.text).join('');
 if (!messages.includes('未覆盖') || !messages.includes('排除标签')) throw Error(messages);
}
for(const [candidate,authoritative] of [[false,false],[true,false],[false,true],[true,true]]){
 const notices=ctx.successNotices({query:'日落',candidates_truncated:candidate,channels:{authoritative:{truncated:authoritative}}});
 assert.equal(notices.length, candidate||authoritative?1:0);
 if(notices.length){assert.match(notices[0].text,/结果可能不完整/);assert.doesNotMatch(notices[0].text,/order=|权威候选/);}
}
const ranked=(fts,vector={})=>ctx.successNotices({query:'日落',candidates_truncated:false,
 channels:{authoritative:{total:9000,listed:5000,truncated:true},fts,vector}});
assert.equal(ranked({engaged:true,candidates:1,truncated:false}).length,0);
assert.equal(ranked({engaged:true,truncated:true}).length,1);
assert.equal(ranked({}, {engaged:true,candidates:1}).length,0);
assert.equal(ranked({}, {engaged:true,candidates:5000}).length,1);
ctx.state.search.lastRequestBody={top_k:20};
assert.equal(ranked({}, {engaged:true,candidates:20}).length,1);
assert.equal(ranked({}, {engaged:true,candidates:19}).length,0);
const partial=ranked({}, {engaged:true,scan_truncated:true});
assert.equal(partial.length,1);assert.match(partial[0].text,/向量扫描/);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_media_change_clears_video_parameters_before_scheduling():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
const source = fs.readFileSync('src/photo_search/web/search.js', 'utf8');
const start = source.indexOf('    els.searchFilterControls.addEventListener("change", function (event) {');
const end = source.indexOf('\n    els.uploadForm.addEventListener', start);
assert(start >= 0 && end > start);
const controls = Object.fromEntries(['query-video-codec','query-resolution','query-duration-min','query-duration-max'].map(id => [id,{value:'123'}]));
let callback, calls = 0;
const context = {els:{searchFilterControls:{addEventListener(_, f){callback=f;}}},
  document:{getElementById(id){return controls[id];}}, scheduleAutomaticFilters(){calls++; assert.deepEqual(Object.values(controls).map(c => c.value), ['all','all','','']);}};
vm.runInNewContext(source.slice(start, end), context);
callback({target:{id:'query-media-type',value:'photo',matches(){return true;}}});
assert.equal(calls, 1);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_video_picker_visibility_includes_restored_video_rules():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function syncInferredTimeControls('),b=src.indexOf('\n  function scheduleAutomaticFilters()',a);
assert(a>=0&&b>a);const controls={};function node(id){return controls[id]||(controls[id]={value:'',hidden:false});}
node('query-media-type').value='all';node('query-video-codec').value='all';node('query-resolution').value='all';node('query-time-basis').value='capture';
const ctx={document:{getElementById:node},els:{queryCaptureFrom:{value:''},queryCaptureTo:{value:''},querySource:{value:''},queryAvailability:{value:'present'},queryText:{value:''}},
state:{search:{intentPlan:null,lastBody:null,placeAware:null,favoritesOnly:false}},manualTimeTouched:false,committedQuery:'',DEFAULT_PAGE_SIZE:20,
syncRetrievalButtons(){},selectedPersonIds(){return [];},text(el,value){el.textContent=value;}};
vm.createContext(ctx);vm.runInContext(src.slice(a,b)+'\nthis.updateFilterDisplay=updateFilterDisplay;',ctx);
ctx.updateFilterDisplay();assert.equal(node('video-picker').hidden,true);
node('query-media-type').value='video';ctx.updateFilterDisplay();assert.equal(node('video-picker').hidden,false);
node('query-media-type').value='all';node('query-video-codec').value='hevc';ctx.updateFilterDisplay();assert.equal(node('video-picker').hidden,false);
node('query-video-codec').value='all';node('query-duration-min').value='30';ctx.updateFilterDisplay();assert.equal(node('video-picker').hidden,false);
node('query-capture-status').value='unknown';ctx.state.search.lastBody={};ctx.updateFilterDisplay();
assert.equal(node('query-capture-status').value,'');
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_person_query_keeps_selection_and_ignores_old_responses():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const start=src.indexOf('  function loadPersons(reset) {'), end=src.indexOf('\n  function renderPersonEcho',start);
assert(start>=0 && end>start);
const pending=[], input={value:'甲'}, shown=[];
const state={person:{enabled:true,loading:false,selected:{'7':{person_id:7}},cursor:null,hasMore:false}};
const ctx={state,personRequestSeq:0,PERSON_LIMIT:20,els:{personStatus:{}},encodeURIComponent,
 document:{getElementById(){return input;}}, syncPersonControls(){}, setStatus(){}, describe(){return 'error';},
 renderPersonOptions(rows){shown.push(rows[0].name);}, updatePersonSelection(){},
 request(url){return new Promise((resolve,reject)=>pending.push({url,resolve,reject}));}};
vm.createContext(ctx);vm.runInContext(src.slice(start,end)+'\nthis.loadPersons=loadPersons;',ctx);
(async()=>{const first=ctx.loadPersons(true); input.value='乙'; const second=ctx.loadPersons(true);
assert.match(pending[1].url,/q=%E4%B9%99/); pending[1].resolve({body:{persons:[{name:'乙'}]}}); await second;
pending[0].resolve({body:{persons:[{name:'甲'}]}}); await first;
assert.deepEqual(shown,['乙']); const third=ctx.loadPersons(true); pending[2].reject({}); await third;
assert.equal(state.person.selected['7'].person_id,7); assert.equal(state.person.enabled,true);
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_time_presets_use_local_calendar_and_replace_inferred_time():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function applyTimePreset('), b=src.indexOf('\n  function ',a+10);
assert(a>=0 && b>a);
const context={els:{queryCaptureFrom:{value:''},queryCaptureTo:{value:''}},document:{getElementById(){return null;}},state:{search:{intentPlan:{capture_status:'unknown',time_basis:'library',library_from:'2020-01-01'}}},Date};
vm.createContext(context);vm.runInContext(src.slice(a,b)+'\nthis.applyTimePreset=applyTimePreset;',context);
function check(preset,now,from,to){context.applyTimePreset(preset,now);assert.equal(context.els.queryCaptureFrom.value,from);assert.equal(context.els.queryCaptureTo.value,to);}
check('7',new Date(2024,2,1),'2024-02-24','2024-03-02');
check('last-month',new Date(2024,0,15),'2023-12-01','2024-01-01');
check('year',new Date(2024,11,30),'2024-01-01','2025-01-01');
assert.equal(context.state.search.intentPlan.capture_status,null);assert.equal(context.state.search.intentPlan.library_from,null);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_custom_date_includes_end_day_and_rejects_reversed_range():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function applyTimePreset('), b=src.indexOf('\n  function boot()',a);
assert(a>=0 && b>a);
const context={els:{queryCaptureFrom:{value:''},queryCaptureTo:{value:''}},document:{getElementById(){return null;}},state:{search:{intentPlan:null}},Date};
vm.createContext(context);vm.runInContext(src.slice(a,b)+'\nthis.applyDateInputs=applyDateInputs;',context);
assert.equal(context.applyDateInputs('2024-02-29','2024-02-29'),true);
assert.equal(context.els.queryCaptureFrom.value,'2024-02-29');assert.equal(context.els.queryCaptureTo.value,'2024-03-01');
assert.equal(context.applyDateInputs('2025-01-02','2025-01-01'),false);
assert.equal(context.els.queryCaptureFrom.value,'2024-02-29');
assert.equal(context.applyDateInputs('','2023-12-31'),true);assert.equal(context.els.queryCaptureTo.value,'2024-01-01');
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_capture_echo_displays_calendar_dates_and_preserves_exact_boundaries():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function captureDateDisplay('),b=src.indexOf('\n  // ---------------------------------------------------------------------- search',a);
assert(a>=0&&b>a);const echo={};const ctx={Date,state:{search:{lastBody:null}},els:{captureEcho:echo},text(el,value){el.value=value;}};
vm.createContext(ctx);vm.runInContext(src.slice(a,b)+'\nthis.renderCaptureEcho=renderCaptureEcho;',ctx);
ctx.renderCaptureEcho({capture_from:'2026-11-01T00:00:00.000',capture_to_exclusive:'2026-12-01T00:00:00.000'},'text');
assert.equal(echo.value,'拍摄时间：2026年11月1日 至 2026年11月30日');
ctx.renderCaptureEcho({capture_from:'2024-02-29',capture_to_exclusive:'2024-03-01'},'text');assert.equal(echo.value,'拍摄时间：2024年2月29日');
ctx.renderCaptureEcho({capture_from:null,capture_to_exclusive:'2024-03-01T12:30:22.123'},'text');
assert.equal(echo.value,'拍摄时间：不限开始 至 2024-03-01 12:30:22.123（不含结束时刻）');
ctx.renderCaptureEcho({},'text');assert.equal(echo.value,'本次搜索未限制日期范围。');
ctx.state.search.lastBody={intent_plan:{time_basis:'effective',capture_from:'2024-02-29',capture_to_exclusive:'2024-03-01'}};
ctx.renderCaptureEcho({},'text');assert.equal(echo.value,'时间（含推定）：2024年2月29日');
ctx.state.search.lastBody.time_organizing=true;
ctx.renderCaptureEcho({},'text');assert.equal(echo.value,'时间整理中，当前只匹配明确拍摄时间：2024年2月29日');
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_strict_inferred_date_remains_strict_when_only_date_is_edited():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const helper=src.slice(src.indexOf('  function syncInferredTimeControls('),src.indexOf('  function updateFilterDisplay('));
const picker=src.slice(src.indexOf('  function updateTimePickerVisibility()'),src.indexOf('  function clearCaptureRange()'));
const preset=src.slice(src.indexOf('  function applyTimePreset('),src.indexOf('  function applyDateInputs('));
const nodes={};function node(id){return nodes[id]||(nodes[id]={value:'',hidden:false,textContent:''});}
const plan={time_basis:'capture',capture_from:'2021-01-01',capture_to_exclusive:'2022-01-01',capture_status:null};
const ctx={document:{getElementById:node},els:{queryCaptureFrom:{value:''},queryCaptureTo:{value:''}},
 state:{search:{intentPlan:plan}},manualTimeTouched:false,filterFingerprint:null,Date};
vm.createContext(ctx);vm.runInContext(helper+picker+preset,ctx);
ctx.syncInferredTimeControls(plan,node('query-time-basis'),node('query-capture-status'));
ctx.syncTimePicker();assert.equal(node('time-kind').value,'capture');
ctx.applyTimePreset('year',new Date(2024,5,1));
assert.equal(node('query-time-basis').value,'capture');assert.equal(node('query-capture-status').value,'');
assert.equal(ctx.els.queryCaptureFrom.value,'2024-01-01');assert.equal(ctx.els.queryCaptureTo.value,'2025-01-01');
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_time_picker_restores_exact_precision_and_calendar_bounds():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function updateTimePickerVisibility()'), b=src.indexOf('  function clearCaptureRange()',a);
assert(a>=0&&b>a);
const nodes={};function node(id){return nodes[id]||(nodes[id]={value:'',hidden:false,checked:false});}
node('query-time-basis').value='capture';node('query-time-preset').value='';
const ctx={document:{getElementById:node},els:{queryCaptureFrom:{value:'2024-03-01T12:34:56.123'},queryCaptureTo:{value:'2024-03-02T12:34:56.456'}},state:{search:{intentPlan:null}},manualTimeTouched:true,Date};
vm.createContext(ctx);vm.runInContext(src.slice(a,b)+'\nthis.syncTimePicker=syncTimePicker;',ctx);
ctx.syncTimePicker();assert.match(node('time-notice').textContent,/12:34:56\.123/);
assert.match(node('time-notice').textContent,/12:34:56\.456/);
assert.equal(ctx.els.queryCaptureFrom.value,'2024-03-01T12:34:56.123');
ctx.els.queryCaptureFrom.value='2024-02-29';ctx.els.queryCaptureTo.value='2024-03-01';node('query-time-preset').value='';ctx.syncTimePicker();
assert.equal(node('query-date-from').value,'2024-02-29');assert.equal(node('query-date-to').value,'2024-02-29');
assert.equal(node('time-notice').textContent,'');
ctx.state.search.intentPlan={capture_status:'unknown'};ctx.manualTimeTouched=false;ctx.els.queryCaptureFrom.value='';ctx.els.queryCaptureTo.value='';ctx.syncTimePicker();
assert.equal(node('time-kind').value,'unknown');assert.equal(node('time-custom-wrap').hidden,true);assert.equal(node('time-preset-wrap').hidden,true);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_time_kind_switch_preserves_dates_and_clears_incompatible_precision():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('    els.searchFilterControls.addEventListener("change", function (event) {'),b=src.indexOf('\n    els.uploadForm.addEventListener',a);
const p=src.indexOf('  function applyTimePreset('),q=src.indexOf('\n  function applyDateInputs(',p);
assert(a>=0&&b>a&&p>=0&&q>p);
const nodes={};function node(id){return nodes[id]||(nodes[id]={value:'',hidden:false,checked:false,textContent:''});}
node('query-time-basis').value='capture';node('query-time-preset').value='none';
let callback,calls=0;const ctx={document:{getElementById:node},els:{queryCaptureFrom:{value:''},queryCaptureTo:{value:''},searchFilterControls:{addEventListener(_,f){callback=f;}}},
state:{search:{intentPlan:null}},manualTimeTouched:false,dateInputPending:false,dateDraftInvalidated:false,filterFingerprint:null,Date,
updateTimePickerVisibility(){},scheduleAutomaticFilters(){calls++;}};
vm.createContext(ctx);vm.runInContext(src.slice(p,q)+src.slice(a,b),ctx);
function change(value){callback({target:{id:'time-kind',value,matches(){return true;}}});}
change('library');assert.equal(calls,0);assert.equal(node('query-time-basis').value,'library');
ctx.els.queryCaptureFrom.value='2024-01-01';ctx.els.queryCaptureTo.value='2024-02-01';change('capture');
assert.equal(ctx.els.queryCaptureFrom.value,'2024-01-01');assert.equal(ctx.els.queryCaptureTo.value,'2024-02-01');assert.equal(calls,1);
ctx.els.queryCaptureFrom.value='2024-01-01T12:30:01.123';ctx.els.queryCaptureTo.value='2024-01-02T12:30:01.456';change('library');
assert.equal(ctx.els.queryCaptureFrom.value,'');assert.equal(ctx.els.queryCaptureTo.value,'');assert.match(node('time-notice').textContent,/清除原精确范围/);assert.equal(calls,2);
change('unknown');assert.equal(node('query-capture-status').value,'unknown');assert.equal(node('query-time-basis').value,'effective');assert.equal(calls,3);
change('capture');assert.equal(node('query-capture-status').value,'capture');assert.equal(calls,4);
change('estimated');assert.equal(node('query-capture-status').value,'estimated');assert.equal(node('query-time-basis').value,'effective');assert.equal(calls,5);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_clear_time_discards_inferred_range_without_restoring_original_words():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function clearCaptureRange()'),b=src.indexOf('\n  function applyTimePreset(',a);
const nodes={};function node(id){return nodes[id]||(nodes[id]={value:'x'});}
const plan={capture_from:'2023-01-01',capture_to_exclusive:'2024-01-01',content_query:'日落',original_query:'2023年日落'};
let content=null;const ctx={state:{search:{intentPlan:plan}},document:{getElementById:node},els:{queryCaptureFrom:{value:'2023-01-01'},queryCaptureTo:{value:'2024-01-01'},captureEcho:{},captureState:{}},
 dateInputPending:true,dateDraftInvalidated:true,manualTimeTouched:false,filterFingerprint:'old',text(){},setStatus(){},updateTimePickerVisibility(){},setCommittedContent(value){content=value;}};
vm.createContext(ctx);vm.runInContext(src.slice(a,b)+'\nthis.clearCaptureRange=clearCaptureRange;',ctx);ctx.clearCaptureRange();
assert.equal(plan.capture_from,null);assert.equal(plan.capture_to_exclusive,null);assert.equal(content,'日落');
assert.equal(ctx.dateInputPending,false);assert.equal(ctx.els.queryCaptureFrom.value,'');assert.equal(node('query-time-basis').value,'effective');
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_time_picker_has_no_time_of_day_input():
    root = Path(__file__).resolve().parents[2]
    html = (root / 'src/photo_search/web/search.html').read_text(encoding='utf-8')
    assert 'id="time-precise"' not in html
    assert 'id="time-exact-from"' not in html
    assert 'id="time-exact-to"' not in html


def test_manual_people_replace_inferred_and_default_to_all():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function togglePerson('), b=src.indexOf('\n  function clearPersonSelection',a);
assert(a>=0 && b>a);
const state={person:{rows:{'8':{person_id:8,name:'乙',asset_count:2,face_count:2}},selected:{}},search:{intentPlan:{person_ids:[3],person_names:['甲'],person_match:'any'}}};
const context={state,els:{queryPersonMatch:{value:'any'},personEcho:{}},filterFingerprint:'old',personKey:String,number:Number,text(){},updatePersonSelection(){}, selectedPersonIds(){return Object.keys(state.person.selected);}};
vm.createContext(context);vm.runInContext(src.slice(a,b)+'\nthis.togglePerson=togglePerson;',context);
context.togglePerson(8,true);
assert.equal(state.search.intentPlan.person_ids.length,0);assert.equal(state.search.intentPlan.person_names.length,0);
assert.equal(context.els.queryPersonMatch.value,'all');assert.equal(state.person.selected['8'].person_id,8);assert.equal(context.filterFingerprint,null);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_video_duration_presets_use_non_overlapping_millisecond_bounds():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('    els.searchFilterControls.addEventListener("change", function (event) {'),b=src.indexOf('\n    els.uploadForm.addEventListener',a);
assert(a>=0 && b>a);
const controls={'query-duration-min':{value:''},'query-duration-max':{value:''}};let callback,calls=0;
const ctx={els:{searchFilterControls:{addEventListener(_,f){callback=f;}}},document:{getElementById(id){return controls[id]||null;}},scheduleAutomaticFilters(){calls++;}};
vm.runInNewContext(src.slice(a,b),ctx);
for(const [value,min,max] of [['short','0','29.999'],['half','30','59.999'],['medium','60','299.999'],['long','300','']]){
 callback({target:{id:'query-duration-preset',value,matches(){return true;}}});
 assert.equal(controls['query-duration-min'].value,min);assert.equal(controls['query-duration-max'].value,max);
}
assert.equal(calls,4);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_manual_place_preserves_person_scope_and_does_not_overwrite_fixed_place():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function chooseManualPlace('), b=src.indexOf('\n  function loadPlacePicker(',a);
assert(a>=0 && b>a); let scheduled=0,status='';
const state={search:{mode:'text',selectedScope:{kind:'person',person_id:5},intentPlan:{original_query:'2023年杭州日落',content_query:'日落',place_kind:'city',place_key:'old'}}};
const ctx={state,committedQuery:'2023年杭州日落',els:{queryStatus:{}},textRetrievalMode:()=> 'combined',
 clearPlacePlan(plan,content){plan.place_kind=null;plan.place_key=null;plan.content_query=content;},
 scheduleIntentFilter(){scheduled++;},setStatus(_el,value){status=value;}};
vm.createContext(ctx);vm.runInContext(src.slice(a,b)+'\nthis.chooseManualPlace=chooseManualPlace;',ctx);
assert.equal(ctx.chooseManualPlace({kind:'district',key:'cn:9',name:'西湖',parent:'杭州'}),true);
assert.equal(state.search.selectedScope.person_id,5);assert.equal(state.search.intentPlan.place_kind,null);
assert.equal(state.search.placeAware.place_key,'cn:9');assert.equal(state.search.placeAware.content_query,'日落');assert.equal(scheduled,1);
state.search.selectedScope={kind:'place',place_kind:'city',place_key:'fixed'};
assert.equal(ctx.chooseManualPlace({kind:'city',key:'other',name:'其他'}),false);
assert.equal(state.search.selectedScope.place_key,'fixed');assert.equal(state.search.placeAware.place_key,'cn:9');assert.match(status,/固定地点/);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_clear_filters_keeps_fixed_place_and_favorites_scope():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function resetFilters()'),b=src.indexOf('\n  function validAutomaticFilters(',a);
assert(a>=0 && b>a);
const controls={}; const get=id=>controls[id]||(controls[id]={value:'x',checked:false});
const state={search:{selectedScope:{kind:'place',place_kind:'city',place_key:'42'},historyFavoritesScope:true,favoritesOnly:true,
 placeAware:{place_kind:'city',place_key:'42'},intentPlan:{content_query:'日落',place_kind:'city',place_key:'42'}}};
const els={querySource:get('source'),queryAvailability:get('availability'),queryCaptureFrom:get('from'),queryCaptureTo:get('to'),
 queryPageSize:get('size'),queryFavoritesOnly:get('favorite'),captureState:{},captureEcho:{}};
let scheduled=0;
const ctx={state,els,document:{getElementById:get},DEFAULT_PAGE_SIZE:20,clearPersonSelection(){},
 clearPlacePlan(plan){plan.place_kind=null;plan.place_key=null;},setStatus(){},text(){},scheduleAutomaticFilters(){scheduled++;}};
ctx.setCommittedContent=function(){};
ctx.tags={fixed_id:7,include_ids:[8],exclude_ids:[9],match:"all",fingerprint:"old"};
ctx.renderTagSelection=function(){};
vm.createContext(ctx);vm.runInContext(src.slice(a,b)+'\nthis.resetFilters=resetFilters;',ctx);ctx.resetFilters();
assert.equal(ctx.tags.fixed_id,7);assert.equal(ctx.tags.include_ids.length+ctx.tags.exclude_ids.length,0);
assert.equal(ctx.tags.fingerprint,null);
assert.equal(state.search.selectedScope.place_key,'42');assert.equal(state.search.placeAware,null);
assert.equal(state.search.favoritesOnly,true);assert.equal(state.search.historyFavoritesScope,true);
assert.equal(els.queryFavoritesOnly.checked,true);assert.equal(scheduled,1);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_place_picker_discards_late_queries_and_bounds_rendered_rows():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function loadPlacePicker('),b=src.indexOf('\n  function boot()',a);
assert(a>=0 && b>a);
class Node {constructor(){this.children=[];this.hidden=false;this.value='';this.textContent='';this.dataset={};} appendChild(x){this.children.push(x);} removeChild(){this.children.shift();} get firstChild(){return this.children[0];} addEventListener(){}}
const controls={'place-picker-name':new Node(),'place-picker-source':new Node(),'place-picker-options':new Node(),'place-picker-status':new Node(),'place-picker-more':new Node()};
controls['place-picker-name'].value='杭州';controls['place-picker-source'].value='cn';let pending=[];
const ctx={document:{getElementById(id){return controls[id];}},placePickerSeq:0,placePickerCursor:null,placePickerLoading:false,encodeURIComponent,
 clear(n){n.children=[];},text(n,v){n.textContent=v;},element(_tag,_class,value){let n=new Node();n.textContent=value||'';return n;},
 request(url){return new Promise((resolve,reject)=>pending.push({url,resolve,reject}));},describe(){return 'error';}};
vm.createContext(ctx);vm.runInContext(src.slice(a,b)+'\nthis.loadPlacePicker=loadPlacePicker;',ctx);
(async()=>{const old=ctx.loadPlacePicker(true);controls['place-picker-name'].value='上海';const fresh=ctx.loadPlacePicker(true);
assert.match(pending[1].url,/%E4%B8%8A%E6%B5%B7/);pending[1].resolve({body:{places:[{name:'上海',kind:'city',key:'cn:2'}]}});await fresh;
pending[0].resolve({body:{places:[{name:'杭州',kind:'city',key:'cn:1'}]}});await old;
assert.equal(controls['place-picker-options'].children.length,1);
assert.match(controls['place-picker-options'].children[0].children[0].textContent,/上海/);
const many=ctx.loadPlacePicker(false);pending[2].resolve({body:{places:Array.from({length:100},(_,i)=>({name:String(i),kind:'city',key:String(i)}))}});await many;
assert.equal(controls['place-picker-options'].children.length,90);
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_manual_source_replaces_only_inferred_source():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('    els.searchFilterControls.addEventListener("change", function (event) {'),b=src.indexOf('\n    els.uploadForm.addEventListener',a);
assert(a>=0 && b>a);let callback,calls=0;
const state={search:{intentPlan:{source_id:4,source_name:'old',person_ids:[8],content_query:'日落'}}};
const ctx={state,filterFingerprint:'old',els:{searchFilterControls:{addEventListener(_,f){callback=f;}}},
 document:{getElementById(){return null;}},scheduleAutomaticFilters(){calls++;}};
vm.runInNewContext(src.slice(a,b),ctx);
callback({target:{id:'query-source',value:'7',matches(){return true;}}});
assert.equal(state.search.intentPlan.source_id,null);assert.equal(state.search.intentPlan.source_name,null);
assert.deepEqual(state.search.intentPlan.person_ids,[8]);assert.equal(state.search.intentPlan.content_query,'日落');assert.equal(calls,1);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_default_fingerprint_preserves_legacy_snapshot_identity():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function conditionFingerprint('),b=src.indexOf('\n  // Display calendar boundaries',a);assert(a>=0 && b>a);
const state={search:{mode:'text',selectedScope:null,placeAware:null,favoritesOnly:false}};
const ctx={state,committedQuery:'日落',tagFilter:()=>null,textRetrievalMode(){return 'combined';}};vm.createContext(ctx);vm.runInContext(src.slice(a,b)+'\nthis.conditionFingerprint=conditionFingerprint;',ctx);
const f={sourceId:null,availability:'present',placeIds:[],includeDescendants:true,placeState:'any',personIds:[],personMatch:'any',captureFrom:'',captureTo:'',mediaType:'all',videoCodec:'all',durationMin:'',durationMax:'',resolution:'all',pageSize:20,manualTimeTouched:false};
const legacy=JSON.stringify({text:'日落',retrievalMode:'combined',source:null,fixedScope:null,favoritesOnly:false,availability:'present',places:[],descendants:true,placeState:'any',persons:[],personMatch:'any',captureFrom:'',captureTo:'',mediaType:'all',videoCodec:'all',durationMin:'',durationMax:'',resolution:'all',pageSize:20});
assert.equal(ctx.conditionFingerprint(f),legacy);
ctx.tagFilter=()=>({fixed_id:8});assert.notEqual(ctx.conditionFingerprint(f),legacy);ctx.tagFilter=()=>null;
state.search.placeAware={manual:true,place_kind:'city',place_key:'cn:1'};assert.notEqual(ctx.conditionFingerprint(f),legacy);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_text_search_sends_manual_place_and_library_time_without_capture_range():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function sendTextSearch('),b=src.indexOf('\n  function showPlaceChoices',a);assert(a>=0 && b>a);
let sent;const ctx={committedQuery:'日落',CONTRACT_VERSION:'p2-contracts.v1',searchAbortController:null,tagFilter:()=>null,
 state:{search:{placeAware:{manual:true,original_query:'日落',content_query:'日落',place_kind:'city',place_key:'cn:7'},intentPlan:null,selectedScope:{kind:'person',person_id:5},favoritesOnly:false}},
 els:{queryPageSize:{value:'20'}},newRequestId(){return 'x';},perfBegin(){return null;},textRetrievalMode(){return 'text';},
 request(_path,opts){sent=opts.body;return Promise.resolve({body:{}});},JSON,Number,Math};
vm.createContext(ctx);vm.runInContext(src.slice(a,b)+'\nthis.sendTextSearch=sendTextSearch;',ctx);
const filters={availability:'present',placeState:'any',includeDescendants:true,pageSize:20,mediaType:'all',videoCodec:'all',resolution:'all',durationMin:'',durationMax:'',sourceId:null,placeIds:[],personIds:[],captureFrom:'2020-01-01',captureTo:'2021-01-01',manualTimeTouched:true,timeBasis:'library',captureStatus:''};
(async()=>{await ctx.sendTextSearch(false,filters);assert.equal(sent.retrieval_mode,'text');assert.equal(sent.manual_place_override,true);
assert.equal(sent.search_scope.person_id,5);assert.equal(sent.place_key,'cn:7');assert.equal(sent.manual_time_basis,'library');
assert.equal(sent.manual_library_from,'2020-01-01');assert.equal(sent.capture_from,undefined);assert.equal(sent.content_query,'日落');})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_invalid_date_change_cancels_pending_and_can_restore_previous_value():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('    els.searchFilterControls.addEventListener("change", function (event) {'),b=src.indexOf('\n    els.uploadForm.addEventListener',a);assert(a>=0&&b>a);
let callback, runs=0, aborted=0, cleared=0;const controls={'query-date-from':{value:'',validity:{}},'query-date-to':{value:'',validity:{}},'query-time-preset':{value:''},'query-time-year':{value:''},'time-notice':{textContent:''}};
const ctx={els:{searchFilterControls:{addEventListener(_,f){callback=f;}}},state:{search:{intentPlan:null}},document:{getElementById(id){return controls[id]||null;}},
 filterFingerprint:'old',filterTimer:42,searchAbortController:{abort(){aborted++;}},dateInputPending:false,clearTimeout(){cleared++;},
 invalidateSearchForScopeChange(){},applyDateInputs(){return true;},scheduleAutomaticFilters(){if(ctx.filterFingerprint!=='old'){runs++;ctx.filterFingerprint='old';}}};
vm.createContext(ctx);vm.runInContext(src.slice(a,b),ctx);
const target={id:'query-time-year',value:'2020',matches(){return true;}};
target.value='10000';callback({target});assert.equal(ctx.filterFingerprint,null);assert.equal(ctx.dateInputPending,true);assert.equal(cleared,1);assert.equal(aborted,1);
target.value='2020';callback({target});assert.equal(ctx.dateInputPending,false);assert.equal(runs,1);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_abandoning_date_draft_restores_a_cancelled_filter_search():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('    els.searchFilterControls.addEventListener("input", function (event) {'),b=src.indexOf('    els.searchFilterControls.addEventListener("change",',a);
const p=src.indexOf('  function bindSearchPickers()'),q=src.indexOf('\n  function boot()',p);assert(a>=0&&b>a&&p>=0&&q>p);
let input,scheduled=0,cleared=0;const nodes={};for(const id of ['time-picker','person-picker','place-picker','library-picker','video-picker']){
 const listeners={};nodes[id]={id,open:false,listeners,addEventListener(n,f){listeners[n]=f;},querySelector(){return null;},contains(){return false;}};
}
const ctx={els:{searchFilterControls:{addEventListener(_,f){input=f;}}},document:{getElementById(id){return nodes[id];},addEventListener(){},documentElement:{clientWidth:1000}},
 window:{addEventListener(){}},filterTimer:42,filterFingerprint:'new-filter',dateInputPending:false,dateDraftInvalidated:false,
 clearTimeout(){cleared++;},syncTimePicker(){},scheduleAutomaticFilters(){scheduled++;}};
vm.createContext(ctx);vm.runInContext(src.slice(a,b)+src.slice(p,q)+'\nthis.bindSearchPickers=bindSearchPickers;',ctx);ctx.bindSearchPickers();
input({target:{id:'query-date-from'}});assert.equal(cleared,1);assert.equal(ctx.dateDraftInvalidated,true);
nodes['time-picker'].listeners.toggle();assert.equal(ctx.dateInputPending,false);assert.equal(scheduled,1);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_other_filter_blocked_by_date_draft_is_retried_after_close():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');const src=fs.readFileSync('src/photo_search/web/search.js','utf8');
const a=src.indexOf('  function scheduleAutomaticFilters()'),b=src.indexOf('\n  function updateTimePickerVisibility()',a);
const p=src.indexOf('  function bindSearchPickers()'),q=src.indexOf('\n  function boot()',p);assert(a>=0&&b>a&&p>=0&&q>p);
const nodes={};for(const id of ['time-picker','person-picker','place-picker','library-picker','video-picker']){const listeners={};nodes[id]={id,open:false,listeners,addEventListener(n,f){listeners[n]=f;},querySelector(){return null;},contains(){return false;}};}
let invalidated=0;const ctx={document:{getElementById(id){return nodes[id];},addEventListener(){},documentElement:{clientWidth:1000}},window:{addEventListener(){}},
 dateInputPending:true,dateDraftInvalidated:false,filterFingerprint:null,filterTimer:null,searchAbortController:null,photoSelection:null,
 state:{search:{mode:'text'}},els:{queryStatus:{}},updateFilterDisplay(){},collectFilters(){return {};},conditionFingerprint(){return 'changed';},
 invalidateSearchForScopeChange(){invalidated++;},renderResultOperations(){},validAutomaticFilters(){return ctx.dateInputPending?'日期未完成':'';},setStatus(){},
 syncTimePicker(){},setTimeout(){return 1;},clearTimeout(){}};
vm.createContext(ctx);vm.runInContext(src.slice(a,b)+src.slice(p,q)+'\nthis.scheduleAutomaticFilters=scheduleAutomaticFilters;this.bindSearchPickers=bindSearchPickers;',ctx);
ctx.bindSearchPickers();ctx.scheduleAutomaticFilters();assert.equal(invalidated,1);assert.equal(ctx.dateDraftInvalidated,true);
nodes['time-picker'].listeners.toggle();assert.equal(ctx.dateInputPending,false);assert.equal(invalidated,2);assert.equal(ctx.filterTimer,1);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_search_ui_hidden_controls_and_compact_time_picker():
    from html.parser import HTMLParser

    class Controls(HTMLParser):
        def __init__(self):
            super().__init__()
            self.stack = []
            self.parents = {}
            self.attrs = {}

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if 'id' in attrs:
                self.parents[attrs['id']] = tuple(item[1] for item in self.stack)
                self.attrs[attrs['id']] = attrs
            if tag not in {'input', 'img', 'link', 'meta', 'br', 'hr'}:
                self.stack.append((tag, attrs.get('id') or tag))

        def handle_endtag(self, tag):
            if self.stack and self.stack[-1][0] == tag:
                self.stack.pop()

        def handle_startendtag(self, tag, attrs):
            self.handle_starttag(tag, attrs)
            if self.stack and self.stack[-1][0] == tag:
                self.stack.pop()

    root = Path(__file__).resolve().parents[2]
    html = (root / 'src/photo_search/web/search.html').read_text(encoding='utf-8')
    css = (root / 'src/photo_search/web/search.css').read_text(encoding='utf-8')
    parser = Controls()
    parser.feed(html)
    for control in ('query-time-preset', 'query-time-year', 'query-date-from', 'query-date-to'):
        assert 'time-picker' in parser.parents[control]
    assert 'hidden' in parser.attrs['query-actions']
    assert 'hidden' in parser.attrs['search-photo-selection-toolbar']
    assert '#query-actions[hidden]' in css and '#search-photo-selection-toolbar[hidden] { display: none; }' in css
    assert 'body.search-page .location-label' in css and 'text-overflow: ellipsis' in css


def test_search_pickers_are_exclusive_and_dismiss_without_searching():
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const source=fs.readFileSync('src/photo_search/web/search.js','utf8');
const start=source.indexOf('  function bindSearchPickers()'),end=source.indexOf('\n  function boot()',start);
assert(start>=0&&end>start);
const pickers={},docEvents={},inside={},panels={},winEvents={};let searches=0;
for (const id of ['time-picker','person-picker','place-picker','library-picker','video-picker']) {
  const panel={style:{},bounds:{left:800,right:1200},getBoundingClientRect(){return this.bounds;}};panels[id]=panel;
  const listeners={}; const node={id,open:false,listeners,focused:false,
    addEventListener(name,fn){listeners[name]=fn;},contains(target){return target===this||target===inside[id];},
    querySelector(selector){return selector==='summary'?{focus(){node.focused=true;}}:panel;}};
  pickers[id]=node;inside[id]={};
}
const context={document:{documentElement:{clientWidth:1000},getElementById(id){return pickers[id];},addEventListener(name,fn){docEvents[name]=fn;}},
 window:{addEventListener(name,fn){winEvents[name]=fn;}},
 syncTimePicker(){},dateInputPending:false,dateDraftInvalidated:false,scheduleAutomaticFilters(){searches++;}};
vm.createContext(context);vm.runInContext(source.slice(start,end)+'\nthis.bindSearchPickers=bindSearchPickers;',context);
context.bindSearchPickers();
const time=pickers['time-picker'],person=pickers['person-picker'],place=pickers['place-picker'],advanced=pickers['library-picker'];
time.open=true;time.listeners.toggle();person.open=true;person.listeners.toggle();
assert.equal(time.open,false);assert.equal(person.open,true);
assert.equal(panels['person-picker'].style.transform,'translateX(-208px)');
panels['person-picker'].bounds={left:200,right:600};winEvents.resize();assert.equal(panels['person-picker'].style.transform,'');
docEvents.pointerdown({target:inside['person-picker']});assert.equal(person.open,true);
place.open=true;place.listeners.toggle();assert.equal(person.open,false);assert.equal(place.open,true);
advanced.open=true;advanced.listeners.toggle();assert.equal(place.open,false);assert.equal(advanced.open,true);
docEvents.pointerdown({target:{}});assert.equal(advanced.open,false);
time.open=true;let prevented=false,stopped=false;
time.listeners.keydown({key:'Escape',preventDefault(){prevented=true;},stopPropagation(){stopped=true;}});
assert.equal(time.open,false);assert.equal(time.focused,true);assert.ok(prevented&&stopped);assert.equal(searches,0);
context.dateInputPending=true;context.dateDraftInvalidated=true;time.listeners.toggle();
assert.equal(context.dateInputPending,false);assert.equal(context.dateDraftInvalidated,false);assert.equal(searches,1);
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr
