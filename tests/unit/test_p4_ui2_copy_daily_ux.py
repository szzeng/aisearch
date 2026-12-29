from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "src" / "photo_search" / "web"


def test_daily_copy_uses_current_entries_and_truthful_photo_recycling() -> None:
    app = (WEB / "app.js").read_text(encoding="utf-8")
    search = (WEB / "search.js").read_text(encoding="utf-8")
    timeline = (WEB / "photo-timeline.js").read_text(encoding="utf-8")

    assert "图库管理与分析明细" not in app
    assert "来源与扫描" not in app
    assert "打开“图库管理”，展开“添加照片文件夹”，登记后在来源卡片点“开始建库”或“建库/补齐”。" in app
    assert "当前图库范围还没有可浏览的照片" in app
    assert "照片节点已回收" not in timeline
    assert "较早的照片已暂时移除，原照片没有删除" in timeline
    assert "原照片没有删除" in search
    assert 'photo-timeline.js?v=p4-video-viewer-startup-a-1' in (WEB / "index.html").read_text(encoding="utf-8")
    assert 'photo-timeline.js?v=p4-video-viewer-startup-a-1' in (WEB / "persons.html").read_text(encoding="utf-8")


def test_search_copy_preserves_person_and_capture_filter_meaning() -> None:
    search = (WEB / "search.js").read_text(encoding="utf-8")
    html = (WEB / "search.html").read_text(encoding="utf-8")

    assert "未选择人物，当前普通搜索不限制人物。" in search
    assert "以图搜图暂不支持人物筛选。" in search
    assert "以图搜图暂不支持拍摄时间筛选。" in search
    assert '"时间（含推定）"' in search and '"拍摄时间") + "：" + captureRangeText(from, to)' in search
    assert "（不含结束时刻）" in search
    assert "本次没有填写搜索词，结果按筛选条件列出，未按内容相关性排序。" in search
    assert "文字搜索索引仍在更新：还有 " in search
    assert "候选照片 " in search
    assert "结束日期（含）" in html
    assert "search-ux-f1-2" in html
    assert "person_ids=[]" not in search
    assert "capture_to_exclusive=" not in search


def test_map_and_collection_copy_explain_what_the_count_means() -> None:
    app = (WEB / "app.js").read_text(encoding="utf-8")
    map_source = (WEB / "map.js").read_text(encoding="utf-8")

    assert "规则候选照片：" in app
    assert "规则候选照片经排除项复核后，实际可浏览数量可能不同。" in app
    fallback = map_source.split("function fallback(id)", 1)[1].split("function revealPersonsNav", 1)[0]
    assert "地图底图暂不可用，仍可通过照片列表浏览。" in fallback
    assert "fallbackGrid(id, null)" in fallback
    assert "fallback(++sequence)" in map_source
    assert "app.js?v=events-history-1-p4-photo-batch-export-a-1-retention-final-a-1" in (WEB / "index.html").read_text(encoding="utf-8")
    assert "places.js?v=p4-album-media-time-ux-a-2" in (WEB / "places.html").read_text(encoding="utf-8")
    assert "map.js?v=p4-video-viewer-startup-a-1" in (WEB / "map.html").read_text(encoding="utf-8")


def test_place_management_copy_uses_natural_actions_and_keeps_safety_boundaries() -> None:
    page = (WEB / "places.html").read_text(encoding="utf-8")
    script = (WEB / "places.js").read_text(encoding="utf-8")

    assert "只有经你确认后才会成为人工地点归属" in page
    assert "待确认建议只包含当前地名包生成、且未被排除的识别结果" in page
    assert "确认所选照片的地点" in page
    assert "取消所选照片的地点归属" in page
    assert "恢复所选照片的自动判断" in page
    assert "取消归属后保持无地点" in page and "允许重新识别" in page
    assert "跨页固定建议（最多 2000 条）" in page and "替换当前选择" in page
    assert "var SNAPSHOT_CAP = 2000;" in script
    assert "某一批失败时会停止后续批次" in page
    assert "单条确认会保留“来自识别建议”的记录来源" in page
    assert "origin=" not in page
    assert "操作记录 #" in script
    assert "请求编号 " in script
    assert 'setError(els.editError, "未找到编号为 " + target + " 的地点，请重新确认编号。");' in script
    assert 'var message = "读取地点失败，请重新加载地点列表后重试。";' in script
    assert "places.js?v=p4-album-media-time-ux-a-2" in page


def test_known_place_errors_use_plain_language_and_keep_request_ids() -> None:
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node is not None
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const source=fs.readFileSync('src/photo_search/web/places.js','utf8');
const start=source.indexOf('  function errorText(code)');
const end=source.indexOf('\n\n  function showNotice',start);
assert(start>=0 && end>start);
const context={};
const pathStart=source.indexOf('var PATH_LIKE =');
const pathEnd=source.indexOf(';',pathStart)+1;
assert(pathStart>=0 && pathEnd>pathStart);
vm.createContext(context);
vm.runInContext(source.slice(pathStart,pathEnd)+"\nvar PATH_NOTE='错误详情包含本机路径，已省略。';",context);
vm.runInContext(source.slice(start,end)+'\nglobalThis.describe=describe;',context);
assert.equal(context.describe({code:'PLACE_ASSIGNMENT_CONFLICT',message:'raw internal details',request_id:'req-123'}),
 '这张照片的地点归属已变化，请重新加载后再试（请求编号 req-123）');
assert.match(context.describe({code:'UNMAPPED',message:'unexpected server response',request_id:'req-456'}),
 /\[UNMAPPED\] unexpected server response（请求编号 req-456）/);
assert.equal(context.describe({code:'UNMAPPED',message:'C:\\\\Users\\\\Alice\\\\Photos',request_id:'req-789'}),
 '[UNMAPPED] 错误详情包含本机路径，已省略。（请求编号 req-789）');
assert.equal(context.describe({code:'UNMAPPED',message:'\\\\server\\\\share\\\\Photos',request_id:'req-790'}),
 '[UNMAPPED] 错误详情包含本机路径，已省略。（请求编号 req-790）');
const fetchStart=source.indexOf('  function fetchPlaceById(placeId)');
const fetchEnd=source.indexOf('\n  // ----------------------------------------------------------------------- create',fetchStart);
assert(fetchStart>=0 && fetchEnd>fetchStart);
context.state={placeIndex:{}};
context.URLSearchParams=URLSearchParams;
vm.runInContext(source.slice(fetchStart,fetchEnd)+'\nglobalThis.fetchPlaceById=fetchPlaceById;',context);
(async()=>{
 context.request=()=>Promise.reject({code:'NETWORK_ERROR',message:'offline',request_id:'req-read'});
 let rejected=false;
 try { await context.fetchPlaceById(123); } catch (failure) { rejected=failure.code==='NETWORK_ERROR'; }
 assert.equal(rejected,true,'a read failure must not be converted into a missing place');
 context.request=async(path)=>{assert.equal(path,"/places/123");return {body:null};};
 assert.equal(await context.fetchPlaceById(123),null,'an empty successful read means not found');
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=10
    )
    assert result.returncode == 0, result.stderr


def test_copy_guidance_is_part_of_the_existing_visual_standard() -> None:
    standard = (ROOT / "docs" / "plans" / "P4-UI-VISUAL-TOKENS.md").read_text(encoding="utf-8")
    assert "## 用户文案与提醒" in standard
    assert "提示引用的按钮、入口和恢复操作必须实际存在" in standard


def test_desktop_entry_labels_match_actions_and_help() -> None:
    library = (WEB / "workspaces.html").read_text(encoding="utf-8")
    shell = (WEB / "index.html").read_text(encoding="utf-8")
    search = (WEB / "search.html").read_text(encoding="utf-8")
    script = (WEB / "search.js").read_text(encoding="utf-8")
    map_page = (WEB / "map.html").read_text(encoding="utf-8")
    assert "尚未创建的专用目录" in library and "勿填原照片文件夹" in library
    assert "不会被移动或复制" in library and "不会删除图库数据或原照片" in library
    assert "<summary>添加照片文件夹</summary>" in shell
    assert "展开“添加照片文件夹”" in shell and "建库/补齐" in shell
    assert "升级后需重新整理" not in shell and ">重新整理全部</button>" in shell
    assert 'type="submit">全库搜索</button>' in map_page
    assert 'aria-label="搜索地图地区"' in map_page
    assert "按文字找" not in search + script
    assert ">文字搜索</button>" in search and "请点“文字搜索”" in script


def test_browse_hints_and_maintenance_scope_match_the_actions() -> None:
    app = (WEB / "app.js").read_text(encoding="utf-8")
    html = (WEB / "index.html").read_text(encoding="utf-8")
    search = (WEB / "search.js").read_text(encoding="utf-8")
    people = (WEB / "persons.html").read_text(encoding="utf-8")
    places = (WEB / "places-albums.js").read_text(encoding="utf-8")
    assert "切换浏览模式、来源或筛选范围会清空选择" in app
    assert "更改排序或用日期条跳转会清空选择" in app
    assert "重新搜索、切换排序或更改筛选范围会清空选择" in search
    assert "未命名人物已分好组" in people and "未识别人脸还没归到具体人物" in people
    assert "可切换地点层级，或查看“整理地点”" in places
    assert "模型文件已准备不代表已启用" in html and "此处不验证模型运行环境" in html
    assert 'id="library-retention-cleanup">清理失效记录' in html
    assert "合集成员关系、人物和地点关联" in app and "此操作不可撤销" in app
    assert 'id="storage-backup-create">备份图库数据库' in html
    assert "包含人工整理数据" in html and "人脸外部文件或模型" in html
    assert "不含原图、外部向量库、人脸外部文件或模型" in app
