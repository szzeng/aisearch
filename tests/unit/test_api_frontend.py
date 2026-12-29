"""Unit tests for the packaged front end, the redirect target and the cursor spaces."""

from __future__ import annotations

import base64
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from photo_search.api.errors import ApiError
from photo_search.api.queries import (
    decode_cursor,
    decode_time_cursor,
    encode_cursor,
    encode_time_cursor,
)
from photo_search.api.session import safe_redirect_target
from photo_search.api.web import (
    INDEX_NAME,
    PERSONS_NAME,
    PLACES_NAME,
    SEARCH_NAME,
    media_type_for_name,
    read_static,
)


def _blob(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("ascii")).decode("ascii").rstrip("=")


@pytest.mark.parametrize("target", ["/", "/sources", "/web/app.js", "/assets?order=time_desc"])
def test_redirect_target_accepts_plain_local_paths(target: str) -> None:
    assert safe_redirect_target(target) == target
    assert safe_redirect_target(None) is None


@pytest.mark.parametrize(
    "target",
    [
        "",
        "http://evil.example",
        "https://evil.example/",
        "//evil.example",
        "/\\evil.example",
        "\\evil.example",
        "relative/path",
        "/a\r\nb",
        "/a\nb",
        "/x\x00y",
        "javascript:alert(1)",
    ],
)
def test_redirect_target_refuses_everything_else(target: str) -> None:
    with pytest.raises(ApiError) as failure:
        safe_redirect_target(target)
    assert failure.value.code == "VALIDATION_ERROR"
    assert failure.value.status == 422
    assert failure.value.details == {"param": "next"}


def test_time_cursor_round_trip() -> None:
    assert decode_time_cursor(encode_time_cursor(1_700_000_000_000, 42)) == (
        1_700_000_000_000,
        42,
    )
    assert decode_time_cursor(None) is None
    assert decode_time_cursor("") is None


def test_the_two_cursor_spaces_never_mix() -> None:
    time_cursor = encode_time_cursor(1_700_000_000_000, 7)
    id_cursor = encode_cursor(7)
    assert time_cursor != id_cursor

    with pytest.raises(ApiError) as failure:
        decode_cursor(time_cursor)
    assert failure.value.code == "INVALID_CURSOR"

    with pytest.raises(ApiError) as failure:
        decode_time_cursor(id_cursor)
    assert failure.value.code == "INVALID_CURSOR"


@pytest.mark.parametrize(
    "cursor",
    [
        "!!!!",
        _blob("t1:1"),
        _blob("t1:1:2:3"),
        _blob("t1:-1:2"),
        _blob("t1:a:b"),
        _blob("t1:"),
        _blob("v1:1"),
    ],
)
def test_malformed_time_cursors_are_rejected(cursor: str) -> None:
    with pytest.raises(ApiError) as failure:
        decode_time_cursor(cursor)
    assert failure.value.code == "INVALID_CURSOR"
    assert failure.value.status == 422


@pytest.mark.parametrize("relative", ["index.html", "app.js", "styles.css"])
def test_packaged_assets_are_readable(relative: str) -> None:
    payload = read_static(relative)
    assert payload and len(payload) > 0


@pytest.mark.parametrize(
    "relative",
    [
        "",
        "/",
        "..",
        "../app.js",
        "..\\app.js",
        "app.js/../../index.html",
        "/etc/passwd",
        "%2e%2e/app.js",
        "index.html\x00.js",
    ],
)
def test_read_static_refuses_anything_outside_the_package(relative: str) -> None:
    assert read_static(relative) is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("index.html", "text/html"),
        ("app.js", "text/javascript"),
        ("styles.css", "text/css"),
        ("logo.svg", "image/svg+xml"),
        ("mystery.bin", "application/octet-stream"),
    ],
)
def test_web_media_types(name: str, expected: str) -> None:
    assert media_type_for_name(name) == expected


def test_the_shipped_shell_has_no_external_reference_or_credential() -> None:
    shell = (read_static(INDEX_NAME) or b"").decode("utf-8")
    script = (read_static("app.js") or b"").decode("utf-8")
    style = (read_static("styles.css") or b"").decode("utf-8")

    for document in (shell, script, style):
        assert "http://" not in document.replace('"http://www.w3.org/2000/svg"', '"SVG_NAMESPACE"')
        assert "https://" not in document
    assert 'lang="zh-CN"' in shell
    assert "/web/app.js" in shell
    assert "/web/styles.css" in shell
    # The token is only ever read from the cookie and sent in the CSRF header.
    assert "ps_csrf" in script
    assert "X-CSRF-Token" in script
    assert 'credentials: "same-origin"' in script
    assert script.count('localStorage.getItem("memories.mode.v1")') == 1
    assert script.count('localStorage.setItem("memories.mode.v1", mode)') == 1
    remaining = script.replace('localStorage.getItem("memories.mode.v1")', '').replace(
        'localStorage.setItem("memories.mode.v1", mode)', '')
    assert "localStorage" not in remaining
    memory_mode = script.split("function setMemoryMode(mode)", 1)[1].split("function mountMemoryTimeline", 1)[0]
    assert 'mode = mode === "timeline" ? "timeline" : "cards";' in memory_mode
    assert "window.sessionStorage" in script
    assert 'var SEARCH_RETURN_SOURCE_KEY = "aisearch.search-return-source.v1";' in script
    assert 'fromSearch = window.sessionStorage.getItem(SEARCH_RETURN_SOURCE_KEY) === "search";' in script
    assert 'window.location.href = "/search";' in script
    assert "console." not in script
    # A media failure message can carry a repr-escaped absolute path that the server-side
    # redactor does not replace, so the page has to withhold such text itself.
    assert "错误详情包含本机路径" in script
    assert "PATH_LIKE" in script
    # The browsing dimension is honestly labelled and uses the documented ordering.
    assert "加入时间" in shell + script
    assert '["library", "加入图库时间"]' in (read_static("photo-timeline.js") or b"").decode("utf-8")


# ---------------------------------------------------------------------------------------
# P1-05B: the front-end contract, one assertion per promise the page makes to the user.
# Each of these guards one specific regression; they are static on purpose (the repository
# deliberately ships no Node/npm chain, so there is no DOM test harness -- see
# docs/diagnostics/frontend-smoke-checklist.md).
# ---------------------------------------------------------------------------------------
def _web_documents() -> tuple[str, str, str]:
    shell = (read_static(INDEX_NAME) or b"").decode("utf-8")
    script = (read_static("app.js") or b"").decode("utf-8")
    style = (read_static("styles.css") or b"").decode("utf-8")
    assert shell and script and style
    return shell, script, style


def test_frontend_reaches_data_only_through_the_protected_api() -> None:
    """Every data request goes through ``/api/v1``; nothing bypasses the boundary."""
    _, script, _ = _web_documents()

    assert 'var API = "/api/v1";' in script
    # No request may be issued without the API prefix, so the count of call sites and the
    # count of prefixed call sites have to match exactly.
    assert script.count("fetch(") == script.count("fetch(API +")
    assert "fetch(" in script
    # The original bytes are reached by navigating to a controlled asset id, not a path.
    viewer = (read_static("photo-info.js") or b"").decode("utf-8")
    assert 'link.href = API + "/assets/" + encodeURIComponent(assetId) + "/original"' in viewer
    assert 'fetch(API + path' in viewer and 'credentials: "same-origin"' in viewer
    assert 'fetch("/api/v1/map/baidu/provider-runtime", {credentials:"same-origin", cache:"no-store"})' in viewer
    assert 'API + "/assets/" + encodeURIComponent(currentAssetId) + "/preview"' in viewer
    assert 'csrf_token' not in viewer and re.search(r"[?&]token=", viewer) is None
    allowed = 'window.localStorage.setItem("aisearch.persons.changed", faceRequestId())'
    assert viewer.count(allowed) == 1 and "localStorage" not in viewer.replace(allowed, "")
    # The page never opens the catalog or a source directory itself.
    # User-facing storage labels may name SQLite; the page must not open a browser-side DB.
    assert "sqlite3" not in script.lower()
    assert "indexeddb" not in script.lower()
    assert "catalog.db" not in script


def test_frontend_never_puts_a_credential_in_a_url_or_in_storage() -> None:
    """The bootstrap credential and the CSRF value never leave the cookie/header channel."""
    _, script, _ = _web_documents()

    assert "ps_csrf" in script
    assert "X-CSRF-Token" in script
    assert re.search(r"[?&]token=", script) is None
    assert "csrf_token" not in script
    assert "document.cookie =" not in script  # read-only cookie access
    assert script.count('localStorage.getItem("memories.mode.v1")') == 1
    assert script.count('localStorage.setItem("memories.mode.v1", mode)') == 1
    remaining = script.replace('localStorage.getItem("memories.mode.v1")', '').replace(
        'localStorage.setItem("memories.mode.v1", mode)', '')
    assert "localStorage" not in remaining
    memory_mode = script.split("function setMemoryMode(mode)", 1)[1].split("function mountMemoryTimeline", 1)[0]
    assert 'mode = mode === "timeline" ? "timeline" : "cards";' in memory_mode
    assert "window.sessionStorage" in script
    assert "console." not in script


def test_gallery_management_loads_source_paths_separately_from_details() -> None:
    """The path list stays separate from the lightweight summary and lazy detail payload."""
    _, script, _ = _web_documents()

    # The management view requests only registered paths; the general source summary remains
    # rootless and task/statistics details remain lazy.
    assert "root_path: root" in script
    assert 'request("/sources/paths")' in script
    assert 'state.sourcePathsById[String(source.source_id)]' in script
    summaries = script.split("function loadSources()", 1)[1].split("function sourcePathsCoverSources", 1)[0]
    assert "root_path" not in summaries
    cards = script.split("function renderSources()", 1)[1].split("function addSourceRename", 1)[0]
    assert "source.root_path" not in cards
    assert 'detail.root_path' not in script
    assert "任务与统计明细" not in cards
    assert "更多操作（完整校验扫描、删除来源）" in script
    assert "刷新统计" in cards
    assert "loadSourceDetail(source, detailContent, generation, true)" not in cards
    # Server-supplied text is scrubbed before it is shown (P1-05 report §8.1).
    assert "PATH_LIKE" in script
    assert "错误详情包含本机路径" in script


def test_frontend_copy_stays_honest_about_time_and_offline_media() -> None:
    """The page states the browsing dimension and the offline reason explicitly."""
    shell, script, _ = _web_documents()

    assert "加入时间" in shell + script
    assert "加入时间”是照片进入本机图库的时间" in shell
    assert "原文件不可用" in script
    assert "请使用启动器打印的一次性链接建立会话。" in script
    # A refused artifact shows the server-supplied code as visible text, never a broken image.
    assert "result.code" in script
    assert "缩略图不可用" in (read_static("photo-info.js") or b"").decode("utf-8")


def test_home_loads_rootless_summaries_and_source_scoped_browse() -> None:
    shell, script, style = _web_documents()

    assert 'request("/sources/summary")' in script
    assert 'request("/source-statistics/" + encodeURIComponent(entry.key),' in script
    summaries = script.split("function loadSources()", 1)[1].split("function sourcePathsCoverSources", 1)[0]
    assert "root_path" not in summaries
    assert 'loadSources().then(probeCapabilities)' in script
    assert "全部来源" in shell and "全部来源" in script
    assert 'element("button", "view-source source-primary", "看照片")' in script
    assert "current_location.source_id" in script
    assert "图库管理" in shell
    assert "generation !== state.generation" in (read_static("photo-timeline.js") or b"").decode("utf-8")
    assert ".detail-preview-frame img" in style
    viewer = (read_static("photo-info.js") or b"").decode("utf-8")
    assert "适合窗口" in viewer
    assert "预览 100%" in viewer
    assert "缩小预览" in viewer
    assert "放大预览" in viewer
    assert "height: max(12rem, calc(100svh - 15rem))" in style
    assert "max-width: min(100%, 48rem)" not in style


@pytest.mark.parametrize("stale_failure", [False, True])
def test_source_paths_refresh_after_inflight_source_list_changes(stale_failure: bool) -> None:
    """Adding a source during a path request must not leave its path unavailable."""
    node = shutil.which("node")
    assert node is not None, "Node is required for the source-path concurrency check"
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const document={readyState:"loading",addEventListener(){},getElementById(){return null;}},window={};
let code=fs.readFileSync("src/photo_search/web/app.js","utf8");
code=code.replace('  if (document.readyState === "loading")',
  '  globalThis.ui={state,loadSources,loadSourcePaths,setRequest(fn){request=fn;},setElements(value){els=value;renderSources=function(){};renderSourceOptions=function(){};updateGlobalRefreshActions=function(){};updateSearchScopeAction=function(){};maybeRefreshSourceStatistics=function(){};}};\n  if (document.readyState === "loading")');
const context={document,window};vm.createContext(context);vm.runInContext(code,context);
const ui=context.ui,sourceView={hidden:false},status={};
ui.setElements({sourcesStatus:status,views:{sources:sourceView,browse:{hidden:true}},
  browseSource:{},browseOrder:{},browseCaptureFrom:{},browseCaptureTo:{}});
ui.state.sources=[{source_id:1}];ui.state.sourcesLoaded=true;
const pathRequests=[];
ui.setRequest(path=>{
  if(path==="/sources/summary")return Promise.resolve({body:{sources:[{source_id:1},{source_id:2}]}});
  if(path==="/source-statistics")return Promise.resolve({body:{snapshots:[]}});
  assert.equal(path,"/sources/paths");
  return new Promise((resolve,reject)=>pathRequests.push({resolve,reject}));
});
const reply=(request,second)=>request.resolve({body:{sources:[{source_id:1,root_path:"D:/first"},{source_id:2,root_path:second}]}});
const flush=()=>new Promise(setImmediate);
(async()=>{
  const old=ui.loadSourcePaths(false);
  await ui.loadSources();
  assert.equal(pathRequests.length,1,"coalesce requests while the old request is in flight");
  if(process.argv[1]==="true")pathRequests[0].reject({code:"OLD",message:"obsolete error"});
  else pathRequests[0].resolve({body:{sources:[{source_id:1,root_path:"D:/old"}]}});
  await flush();
  assert.equal(pathRequests.length,2,"the old snapshot must trigger a current path request");
  assert.equal(ui.state.sourcePathsLoaded,false,"an obsolete result cannot mark the current list loaded");
  assert.equal(ui.state.sourcePathsError,false,"an obsolete failure cannot replace current status");
  reply(pathRequests[1],"D:/new");await old;
  assert.equal(ui.state.sourcePathsById["2"],"D:/new");
  await ui.loadSourcePaths(false);
  assert.equal(pathRequests.length,2,"reuse the paths when the source list has not changed");
  await ui.loadSources();
  assert.equal(pathRequests.length,3,"refresh also invalidates cached paths for unchanged IDs");
  reply(pathRequests[2],"D:/remapped");await ui.state.sourcePathsPromise;
  assert.equal(ui.state.sourcePathsById["2"],"D:/remapped");
  const pending=ui.loadSourcePaths(true);sourceView.hidden=true;await ui.loadSources();
  reply(pathRequests[3],"D:/stale");await pending;
  assert.equal(pathRequests.length,4,"do not reload local paths while management is hidden");
  sourceView.hidden=false;const shown=ui.loadSourcePaths(false);
  assert.equal(pathRequests.length,5);reply(pathRequests[4],"D:/current");await shown;
  assert.equal(ui.state.sourcePathsById["2"],"D:/current");
  const failed=ui.loadSourcePaths(true);pathRequests[5].reject({code:"FAILED",message:"current error"});await failed;
  assert.equal(ui.state.sourcePathsError,true);
  assert.equal(pathRequests.length,6,"a current failure must not create an automatic retry loop");
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script, str(stale_failure).lower()],
        cwd=Path(__file__).resolve().parents[2], capture_output=True,
        text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_page_startup_avoids_model_probes_and_automatic_coverage() -> None:
    _, home_script, _ = _web_documents()
    search_shell, search_script, _ = _search_documents()
    assert 'request("/capabilities/page")' in home_script
    assert 'request("/capabilities")' not in home_script
    sources_loader = search_script.split("function loadSources()", 1)[1].split("function renderSourceOptions", 1)[0]
    assert 'request("/sources/summary")' in sources_loader
    assert 'request("/capabilities/page")' in search_script
    assert "capabilitiesPromise.then(loadCoverage)" not in search_script
    assert 'els.coverageReload.addEventListener("click", loadCoverage)' in search_script
    assert 'closeOnBackdrop(els.coverageDialog);' in search_script
    assert 'id="open-coverage"' in search_shell and "索引状态" in search_shell
    assert 'id="coverage-refresh" hidden' in search_shell
    assert "点击“读取覆盖率”查看" in search_shell


# ---------------------------------------------------------------------------------------
# P2-03C: the place-curation page. It is a separate document in the same package-data
# directory, so it keeps the P1-05 rules and adds the frozen ADR-0005 vocabulary verbatim.
# ---------------------------------------------------------------------------------------
PLACES_DOCUMENTS = ("places.html", "places.js", "places.css")


def _places_documents() -> tuple[str, str, str]:
    shell = (read_static(PLACES_NAME) or b"").decode("utf-8")
    script = (read_static("places.js") or b"").decode("utf-8")
    style = (read_static("places.css") or b"").decode("utf-8")
    assert shell and script and style
    return shell, script, style


@pytest.mark.parametrize("relative", PLACES_DOCUMENTS)
def test_the_places_page_assets_are_packaged(relative: str) -> None:
    payload = read_static(relative)
    assert payload and len(payload) > 0


def test_the_places_page_route_never_shadows_the_place_api() -> None:
    """``/places`` is a document; every place record still comes from ``/api/v1/places``."""
    from photo_search.api.routes import router as api_router
    from photo_search.api.web import router as web_router

    api_paths = {route.path for route in api_router.routes}
    web_paths = {route.path for route in web_router.routes}
    assert PLACES_NAME == "places.html"
    assert "/places" in web_paths
    assert "/api/v1/places" in api_paths
    assert "/places" not in api_paths


def test_the_places_page_has_no_external_reference_credential_or_html_sink() -> None:
    shell, script, style = _places_documents()

    for document in (shell, script, style):
        assert "http://" not in document
        assert "https://" not in document
    assert 'lang="zh-CN"' in shell
    assert "/web/places.js" in shell
    assert "/web/styles.css" in shell
    assert "/web/places.css" in shell
    # The page can go back to the shell, which links here in turn.
    assert 'href="/"' in shell
    assert "ps_csrf" in script
    assert "X-CSRF-Token" in script
    assert 'credentials: "same-origin"' in script
    assert "localStorage" not in script
    assert "sessionStorage" not in script
    assert "console." not in script
    assert "innerHTML" not in script
    assert "token=" not in script
    assert "csrf_token" not in script
    assert "错误详情包含本机路径" in script


def test_the_persons_page_carries_the_redetection_review_view() -> None:
    """The on-demand dialog preserves explicit mapping decisions and privacy."""
    shell, script, style = _persons_documents()
    for element_id in ("pt-review", "pt-review-entry", "pt-review-list", "pt-review-status",
                       "pt-review-retry", "pt-review-more"):
        assert 'id="' + element_id + '"' in shell
    assert 'id="pt-review-entry" type="button" hidden' in shell
    for endpoint in ("/face-mappings?state=", "/face-mappings/",
                     "/face-mappings/decisions"):
        assert endpoint in script
    assert "open_face_mappings" in script and "if (!ui.isOrganizing()) return;" in script
    assert 'const selected = new Map();' in script
    assert 'if (!selected.size)' in script
    assert 'expected_review_revision: group.revision' in script
    assert 'decision: targets.length ? "confirm" : "reject"' in script
    assert '未提交更改，待确认保护继续保留。' in script
    for forbidden in ('"bbox"', '"landmarks"', '"iou"', '"embedding"', '"similarity"'):
        assert forbidden not in script
    assert ".pt-dialog" in style


def test_the_places_page_reaches_data_only_through_the_protected_api() -> None:
    _, script, _ = _places_documents()

    assert 'var API = "/api/v1";' in script
    assert script.count("fetch(") == script.count("fetch(API +")
    assert "sqlite" not in script.lower()
    assert "catalog.db" not in script


def test_the_places_page_never_asks_for_coordinates_or_a_stored_root_path() -> None:
    """Exact coordinates stay on the session-protected ``/geo`` endpoint only."""
    _, script, _ = _places_documents()

    assert "/geo" not in script
    assert "root_path" not in script
    assert "normalized_wgs84" not in script
    assert "latitude" not in script


def test_the_places_page_keeps_the_frozen_place_vocabulary() -> None:
    shell, script, _ = _places_documents()

    # Revision binding and the two "reload instead of mixing versions" prompts.
    assert "CATALOG_FILTER_REVISION_STALE" in script
    assert "PLACE_SUGGESTION_REVISION_STALE" in script
    assert "目录已变化，需重新加载" in script
    assert "建议集合已变化，需重新加载" in script
    # The frozen write vocabulary is used as-is, including the origin of a confirmation.
    assert "CONFIRMED_SUGGESTION" in script
    assert 'origin: "CONFIRMED_SUGGESTION",' in script
    assert "restore_auto" in script
    assert "PLACE_OPERATION_NOT_UNDOABLE" not in script
    assert "PLACE_IDEMPOTENCY_CONFLICT" in script
    assert "PLACE_ASSIGNMENT_CONFLICT" in script
    assert "PLACE_BATCH_TOO_LARGE" in script
    assert "expected_revision: revision," in script
    assert "expected_operation_revision" not in script
    assert "MAX_BATCH = 500" in script
    # A candidate is never shown as a conclusion.
    assert "SUGGESTION_ONLY" in script
    assert "全选结果" in script
    assert "freeze an asset_id snapshot" in script
    # Batch provenance is stated honestly instead of being silently upgraded.
    assert "批量确认按人工操作记录" in shell
    assert "单条确认" in shell
    # The page admits that re-parenting is refused by the server instead of hiding it.
    assert "不提供改父级" in shell


# ---------------------------------------------------------------------------------------
# P2-07: the search page. Same package-data rules as the two documents above, plus one
# assertion per promise the page makes about *how* it shows a search result.
# ---------------------------------------------------------------------------------------
SEARCH_DOCUMENTS = ("search.html", "search.js", "search.css", "search-scope-entry.js")


def _search_documents() -> tuple[str, str, str]:
    shell = (read_static(SEARCH_NAME) or b"").decode("utf-8")
    script = (read_static("search.js") or b"").decode("utf-8")
    style = (read_static("search.css") or b"").decode("utf-8")
    assert shell and script and style
    return shell, script, style


@pytest.mark.parametrize("relative", SEARCH_DOCUMENTS)
def test_the_search_page_assets_are_packaged(relative: str) -> None:
    payload = read_static(relative)
    assert payload and len(payload) > 0


def test_the_search_page_route_never_shadows_the_search_api() -> None:
    """``/search`` is a document; the results still come from ``/api/v1/search``."""
    from photo_search.api.routes import router as api_router
    from photo_search.api.web import router as web_router

    api_paths = {route.path for route in api_router.routes}
    web_paths = {route.path for route in web_router.routes}
    assert SEARCH_NAME == "search.html"
    assert "/search" in web_paths
    assert "/api/v1/search" in api_paths
    assert "/api/v1/search/image" in api_paths
    assert "/search" not in api_paths


def test_the_search_page_has_no_external_reference_or_credential() -> None:
    shell, script, style = _search_documents()

    for document in (shell, script, style):
        assert "http://" not in document
        assert "https://" not in document
    assert 'lang="zh-CN"' in shell
    assert "/web/search.js" in shell
    assert "/web/styles.css" in shell
    assert "/web/search.css" in shell
    assert "ps_csrf" in script
    assert "X-CSRF-Token" in script
    assert 'credentials: "same-origin"' in script
    assert "localStorage" not in script
    assert "window.sessionStorage" in script
    assert "console." not in script
    assert "innerHTML" not in script
    assert "token=" not in script
    assert "csrf_token" not in script
    assert "错误详情包含本机路径" in script
    assert "PATH_LIKE" in script


def test_search_page_validates_authority_before_restoring_results() -> None:
    _, script, _ = _search_documents()
    assert "window.sessionStorage.setItem" in script
    assert "window.sessionStorage.getItem" in script
    restore = script.split("function restoreSearchSnapshot(", 1)[1].split(
        "// ----------------------------------------------------------------------- tiles", 1
    )[0]
    assert "sendSearch(" not in restore
    # Semantic snapshots validate the live session; FILTER_ONLY re-queries its
    # saved authority scope, and an unverifiable snapshot is never painted.
    assert 'request("/search/sessions/"' in restore
    assert 'request("/search/place-aware", { method: "POST", body: refreshBody })' in restore
    assert 'SNAPSHOT_UNVERIFIABLE' in restore
    assert 'restoreGeneration !== state.search.requestGeneration' in restore
    assert 'restoreValidatedSearchSnapshot(saved);' in restore
    assert "renderPage(body, false, {" in restore
    assert "window.scrollTo(0, Number(saved.scrollY) || 0);" in restore
    assert 'window.sessionStorage.setItem(SEARCH_RETURN_SOURCE_KEY, "search");' in script
    assert 'frame.addEventListener("click", function () { openSearchPreview(hit.asset_id, frame); });' in script
    submit = script.split("function submitSearch()", 1)[1].split("function continueSearch()", 1)[0]
    reset = script.split("function resetFilters()", 1)[1].split("function clearCaptureRange()", 1)[0]
    assert "clearSearchSnapshot();" in submit
    assert "scheduleAutomaticFilters();" in reset
    invalidate = script.split("function invalidateSearchForScopeChange(", 1)[1].split("function ordinaryContentAfterPlaceCancel(", 1)[0]
    assert "clearSearchSnapshot(true);" in invalidate and "state.search.confirmedSearch = null;" in invalidate


def test_the_search_page_reaches_data_only_through_the_protected_api() -> None:
    _, script, _ = _search_documents()

    assert 'var API = "/api/v1";' in script
    assert script.count("fetch(") == script.count("fetch(API +")
    assert "sqlite" not in script.lower()
    assert "catalog.db" not in script
    # The exact endpoints this page is allowed to use.
    for path in (
        "/search",
        "/search/image",
        "/capabilities",
        "/places/coverage",
        "/stats",
        "/sources",
        "/persons",
    ):
        assert '"' + path in script
    # Exact coordinates stay on the session-protected per-asset /geo endpoint only.
    assert "/geo" not in script
    assert "latitude" not in script
    assert "normalized_wgs84" not in script


def test_the_search_page_keeps_the_frozen_hit_reason_vocabulary() -> None:
    shell, script, _ = _search_documents()

    # All four API reasons have display labels; none becomes an accuracy score.
    for reason in ("TEXT:", "SEMANTIC:", '"TEXT+SEMANTIC"', "FILTER_ONLY"):
        assert reason in script
    assert "匹配原因" in shell
    assert "matched_text" in script
    assert "semantic_ready" in script
    assert "hit_reason" in script
    # Candidate adapters may retain raw scores, but no visible hit renders them.
    rendered = script.split("function buildHit(", 1)[1]
    assert ".score" not in rendered
    assert "reranker_score" not in script
    # Byte-size formatting may round with toFixed; score fields remain prohibited above.
    assert "不把它当成准确率" in script
    assert "整体 AI 准确率" in script


def test_the_search_page_states_every_non_success_state_instead_of_downgrading_it() -> None:
    _, script, _ = _search_documents()

    # A missing encoder must be said out loud, in both of its two spellings.
    assert "本次尚未完成画面搜索" in script
    assert "QUERY_ENCODER_UNAVAILABLE" in script
    assert "IMAGE_ENCODER_UNAVAILABLE" in script
    assert "RUNTIME_CAPABILITY_UNAVAILABLE" in script
    assert "本次没有改用文字搜索，也不代表没有匹配照片" in script
    # Session/cursor/revision refusals keep the query and offer a re-run.
    for code in (
        "SEARCH_SESSION_EXPIRED",
        "INVALID_CURSOR",
        "PROFILE_GENERATION_MISMATCH",
        "CATALOG_FILTER_REVISION_STALE",
        "PLACE_SUGGESTION_REVISION_STALE",
    ):
        assert code in script
    assert "重新搜索" in script
    assert "query-retry" in script
    # Lagging projection and truncation are reported with their counts.
    assert "语义索引仍在追赶" in script
    assert "pending_semantic" in script
    assert "search_projection" in script
    assert "文字搜索索引仍在更新" in script
    assert "candidates_truncated" in script
    assert "按时间查看当前语义候选" in script
    assert "原始语义搜索" in script
    assert "truncated" in script
    assert "向量扫描未完整完成，本次结果可能不完整。" in script
    assert "高度匹配" in script
    assert "5000+ 张高度匹配" in script
    assert 'vector.engaged && vector.strong_match_available !== false' in script
    assert 'strongMatch.count' in script
    assert "return isFinite(parsed) ? parsed : 0;" in script


def test_the_search_page_keeps_the_p2_03_place_filter_semantics() -> None:
    shell, script, _ = _search_documents()

    for field in ("place_ids", "include_descendants", "place_state"):
        assert field in script
    # The page never mints a revision: the search session binds the authoritative ones.
    assert "suggestion_revision" not in script
    assert "state.search.lastBody.catalog_filter_revision" in script
    # Legacy manual place filters are refused during snapshot restoration.
    assert "旧搜索包含已移除的地点筛选，请重新搜索" in script
    assert "function hasLegacyPlaceFilter(form)" in script


def test_the_search_page_uploads_without_adding_anything_to_the_catalog() -> None:
    shell, script, _ = _search_documents()

    assert "FormData" in script
    assert 'form.append("image"' in script
    # The browser owns the multipart boundary; the page never sets Content-Type by hand.
    assert 'headers["Content-Type"] = "application/json";' in script
    assert "multipart/form-data" not in script
    assert "不会加入图库" in shell
    assert "图片只用于本次搜索，不会加入图库" in shell
    assert 'id="open-upload" type="button" title="以图搜图" aria-label="以图搜图"' in shell
    assert 'id="upload-submit" type="submit">搜索相似照片</button>' in shell
    assert ".heic,.heif" in shell and ".mpo" in shell
    assert 'showModal()' in script and 'addEventListener("close"' in script
    assert '<section id="panel-upload"' not in shell
    assert 'state.search.mode !== "image"' in script
    assert "state.search.imageFile = state.search.pendingImageFile;" in script
    assert "state.search.selectedScope || state.search.favoritesOnly" in script
    assert 'setStatus(els.uploadStatus, state.search.loading ? "当前搜索仍在进行中。" : "")' in script
    assert "UPLOAD_TOO_LARGE" in script
    assert "UPLOAD_TOO_MANY_PIXELS" in script
    assert "FORMAT_UNSUPPORTED" in script
    assert "DECODE_FAILED" in script
    # A refused upload is never reported as a success: the submit handler branches on the
    # outcome the search returned instead of assuming the request resolved.
    assert "promise.then(function (succeeded) {" in script
    assert 'generation !== state.search.requestGeneration' in script
    assert "state.search.hits = [];" not in script.split("function submitUpload(", 1)[1].split("function resetFilters", 1)[0]
    assert 'els.panelResults.scrollIntoView' in script


def test_the_search_page_reports_coverage_by_category_and_never_as_one_accuracy() -> None:
    shell, script, _ = _search_documents()

    assert 'id="coverage-title">索引状态</h2>' in shell
    for title in (
        "文本投影覆盖",
        "语义索引覆盖",
        "地点覆盖",
        "来源可用性",
    ):
        assert title in script
    # Every card states its own basis instead of being folded into one number.
    assert "口径：" in script
    assert "本页不把任何一个换算成「整体 AI 准确率」" in script
    assert '<section id="panel-coverage"' not in shell
    assert "if (state.coverageLoading) return Promise.resolve(false);" in script


def test_search_tools_fit_the_sticky_header_and_narrow_layout() -> None:
    shell, _, style = _search_documents()
    assert 'class="search-coverage-entry"' in shell
    assert 'id="open-coverage" class="search-coverage-entry"' in shell
    assert "@media (max-width: 760px)" in style
    assert "grid-template-columns: minmax(0, 1fr);" in style


def test_the_three_documents_navigate_to_each_other() -> None:
    shell, _, _ = _web_documents()
    places_shell = (read_static(PLACES_NAME) or b"").decode("utf-8")
    search_shell, _, _ = _search_documents()

    assert 'action="/search"' in shell
    assert 'action="/search"' in places_shell
    assert 'href="/"' in search_shell
    assert 'href="/places"' in search_shell


# ---------------------------------------------------------------------------------------
# P3-06: the person-curation page. Same package-data rules as the three documents above, plus
# one assertion per promise the page makes about the frozen person/face/split surface.
# ---------------------------------------------------------------------------------------
PERSONS_DOCUMENTS = ("persons.html", "persons.js", "persons.css")


def _persons_documents() -> tuple[str, str, str]:
    shell = (read_static(PERSONS_NAME) or b"").decode("utf-8")
    script = "\n".join((read_static(name) or b"").decode("utf-8")
                       for name in ("persons.js", "persons-albums.js"))
    style = (read_static("persons.css") or b"").decode("utf-8")
    assert shell and script and style
    return shell, script, style


@pytest.mark.parametrize("relative", PERSONS_DOCUMENTS)
def test_the_persons_page_assets_are_packaged(relative: str) -> None:
    payload = read_static(relative)
    assert payload and len(payload) > 0


def test_the_persons_page_route_never_shadows_the_person_api() -> None:
    """``/persons`` is a document; the data still comes from ``/api/v1``."""
    from photo_search.api.routes import router as api_router
    from photo_search.api.web import router as web_router

    api_paths = {route.path for route in api_router.routes}
    web_paths = {route.path for route in web_router.routes}
    assert PERSONS_NAME == "persons.html"
    assert "/persons" in web_paths
    assert "/api/v1/persons" in api_paths
    assert "/api/v1/faces" in api_paths
    assert "/api/v1/faces/{face_id}/thumbnail" in api_paths
    assert "/api/v1/person-operations" not in api_paths
    assert "/persons" not in api_paths


def test_the_persons_page_has_no_external_reference_credential_or_html_sink() -> None:
    shell, script, style = _persons_documents()
    for document in (shell, script, style):
        assert "http://" not in document.replace('"http://www.w3.org/2000/svg"', '"SVG_NAMESPACE"') and "https://" not in document
    assert 'lang="zh-CN"' in shell
    for asset in ("persons.js", "persons-albums.js", "styles.css", "persons.css"):
        assert "/web/" + asset in shell
    assert 'href="/"' in shell
    assert "ps_csrf=" in script and 'headers["X-CSRF-Token"]' in script
    assert 'credentials: "same-origin"' in script
    assert 'window.localStorage.setItem("aisearch.persons.changed", state.peopleChangeToken)' in script
    # The cross-tab marker contains no identity, query, credential or photo data.
    assert 'state.peopleChangeToken = requestId();' in script
    # The person-album context handoff stores its window and search context under
    # an ephemeral session key. Keep the old no-session-storage rule elsewhere.
    context_start = script.index("  function readContextPersonWindow(")
    context_end = script.index("  async function restoreContextPersonWindow(", context_start)
    context_handoff = script[context_start:context_end]
    assert context_handoff.count("window.sessionStorage.getItem(") == 1
    assert context_handoff.count("window.sessionStorage.setItem(") == 1
    assert context_handoff.count("window.sessionStorage.removeItem(") == 1
    assert context_handoff.count("sessionStorage") == 3
    assert "sessionStorage" not in script[:context_start] + script[context_end:]
    for forbidden in ('localStorage.setItem("csrf', 'localStorage.setItem("token',
                      'sessionStorage.setItem("csrf', 'sessionStorage.setItem("token',
                      "console.", "innerHTML", "insertAdjacentHTML", "token=", "csrf_token"):
        assert forbidden not in script
    assert 'item.textContent = value' in script
    assert 'const e = new Error(); e.status = response.status;' in script
    assert 'e.code = result.code || "HTTP_" + response.status; e.details = result.details;' in script
    assert 'result.message' not in script


def test_the_persons_page_reports_application_and_catalog_versions() -> None:
    shell, script, _ = _persons_documents()

    assert 'id="app-meta"' in shell
    assert 'api("/capabilities/page").then((body) =>' in script
    assert "window.AIPhotoTime.showCachedVersion()" in script
    assert "window.AIPhotoTime.versionLabel(body)" in script
    assert "只读受控访问" not in script
    assert "本机人物整理" not in script


def test_shell_version_metadata_uses_consistent_user_facing_copy() -> None:
    for asset in ("app.js", "search.js", "places.js", "persons-albums.js"):
        script = (read_static(asset) or b"").decode("utf-8")
        assert "window.AIPhotoTime.versionLabel(body)" in script, asset
        assert "只读受控访问" not in script, asset
        assert "本机人工整理" not in script, asset


def test_shared_media_time_formatter_removes_fractional_seconds_only() -> None:
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node is not None, "Node is required for the shared media-time formatting check"
    root = Path(__file__).resolve().parents[2]
    helper = root / "src" / "photo_search" / "web" / "media-time.js"
    script = (
        'global.window={}; require(' + repr(str(helper)) + '); '
        'const assert=require("node:assert/strict"); '
        'assert.equal(window.AIPhotoTime.format("2026-12-08T07:12:57.000"),"2026-12-08 07:12:57"); '
        'assert.equal(window.AIPhotoTime.format("2026-12-08T07:12:57.123+08:00"),"2026-12-08 07:12:57+08:00"); '
        'assert.equal(window.AIPhotoTime.format("2026-12-08T07:12:57.123+00:00",true),"2026-12-08 07:12:57"); '
        'assert.equal(window.AIPhotoTime.versionLabel({app_version:"0.8.0",schema_version:47}),"v0.8.0\\n图库格式 V47");'
    )
    result = subprocess.run([node, "-e", script], cwd=root, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_source_cards_omit_the_unchecked_disk_status_hint() -> None:
    script = (read_static("app.js") or b"").decode("utf-8")
    assert "磁盘状态未实时检查" not in script


def test_the_persons_page_reaches_data_only_through_the_protected_api() -> None:
    _, script, _ = _persons_documents()
    # Writes use the CSRF-aware client; the shared timeline has one read-only adapter.
    assert script.count("fetch(") == 2
    assert script.count('fetch("/api/v1" + path') == 1
    assert script.count('fetch("/api/v1/timeline/assets?"') == 1
    assert 'query.toString(), { credentials: "same-origin", signal,' in script
    assert 'await ui.api(' in script and 'await ui.mutate(' in script
    assert "sqlite" not in script.lower() and "catalog.db" not in script
    for path in ("/persons", "/faces", "/face-assignments/batch",
                 "/capabilities"):
        assert '"' + path in script, path
    assert 'picture(person.thumbnail_url' in script
    assert 'picture(face.thumbnail_url' in script
    assert 'img.src = mediaURL(url)' in script
    for fragment in ("/geo", "latitude", "normalized_wgs84", "root_path",
                     "bbox", "landmark", "similarity", "confidence", "name_key"):
        assert fragment not in script, fragment
    assert "page.estimated_net_savings_bytes" not in script
    assert "body.snapshot =" not in script and "snapshot_json" not in script


def test_the_persons_page_keeps_the_frozen_person_vocabulary() -> None:
    shell, script, _ = _persons_documents()
    # Refusal codes are rendered generically, so new server refusals cannot be
    # mistaken for success merely because a front-end enumeration omitted them.
    assert 'e.code = result.code || "HTTP_" + response.status; e.details = result.details;' in script
    assert '(error.code ? "（" + error.code + "）" : "")' in script
    for token in ("p3-person-split-contracts.v1", "p3-face-correction-contracts.v1",
                  "restore_auto", '"assign"', '"unassign"', "expected_revision",
                  "source_expected_revision", "expected_control_revision",
                  "expected_assignment_revision", "request_id"):
        assert token in script, token
    assert "faces.length > 500" in script
    assert "state.selected.size < 500" in script
    assert "MANUAL_UNASSIGNED" in script and "NAME_IN_USE" in script
    assert "选择精确到这张脸，合照中其他人保持原来的归属" in shell
    assert "撤销由服务器检查后续修改" not in shell
    assert "搜索模型尚未就绪" in script
    assert "人脸" in shell and "thumbnail_url" in script


def test_the_navigation_offers_the_persons_page_only_when_the_read_layer_exists() -> None:
    """The entry is hidden by default and revealed from ``/capabilities``."""
    shell, script, _ = _web_documents()
    places_shell = (read_static(PLACES_NAME) or b"").decode("utf-8")
    search_shell = (read_static(SEARCH_NAME) or b"").decode("utf-8")
    places_script = (read_static("places.js") or b"").decode("utf-8")
    search_script = (read_static("search.js") or b"").decode("utf-8")
    persons_shell = (read_static(PERSONS_NAME) or b"").decode("utf-8")

    for document in (shell, places_shell, search_shell):
        assert 'id="nav-persons" href="/persons" hidden' in document
    for code in (script, places_script, search_script):
        assert "function revealPersonsNav(body)" in code
        assert 'link.hidden = !usable;' in code
        # The gate is the schema the person read layer needs, not the presence of a model.
        assert "version >= 13" in code
        assert 'schema_status' in code
    # The page itself navigates back to the other three documents.
    assert 'href="/"' in persons_shell
    assert 'action="/search"' in persons_shell
    assert 'href="/places"' in persons_shell


# ---------------------------------------------------------------------------------------
# P3-08D: the person condition on the search page. The page only re-uses the frozen
# ADR-0009 surface: it reads the paged person list, sends ``person_ids``/``person_match``
# only for a real selection, echoes the server's canonical answer and never turns a refusal
# into an empty grid. Every assertion here guards one promise of the task card.
# ---------------------------------------------------------------------------------------


def test_the_search_page_reads_the_person_choice_from_the_paged_person_api() -> None:
    _, script, _ = _search_documents()

    assert 'request("/persons/browse" + query)' in script
    assert '"?kind=all&sort=photos_desc&limit=" + PERSON_LIMIT' in script
    assert 'query += "&cursor=" + encodeURIComponent(state.person.cursor);' in script
    # One bounded page at a time: the whole person list is never materialised in the DOM.
    assert "var PERSON_LIMIT = 25;" in script
    assert "els.personOptions.appendChild(item);" in script
    # The page never resolves a merged id itself and never reaches past the read API.
    assert "merged_into" not in script
    assert "name_key" not in script
    assert "state.person.selected" in script


def test_the_search_page_keeps_the_selection_by_id_and_never_merges_same_names() -> None:
    shell, script, _ = _search_documents()

    # The option text carries the stable id next to a possibly empty name, so two people who
    # share a name are two options instead of one.
    assert "number(person.person_id)" in script
    assert "未命名人物" in script
    assert "同名人物用编号区分" in shell
    # The selection lives outside the DOM and is re-applied whenever a page is drawn again.
    assert "box.checked = Object.prototype.hasOwnProperty.call(state.person.selected, key);" in script
    assert "function togglePerson(personId, checked)" in script
    assert "function clearPersonSelection()" in script


def test_the_search_page_sends_the_person_condition_only_for_a_real_selection() -> None:
    _, script, _ = _search_documents()

    assert "var personIds = selectedPersonIds();" in script
    assert 'var personMatch = els.queryPersonMatch.value === "all" ? "all" : "any";' in script
    assert 'personMatch = "any";' in script
    # Ascending and de-duplicated before it is sent, and only when something is selected.
    assert "ids.sort(function (left, right) {" in script
    assert "if (filters.personIds.length) {" in script
    assert "body.person_ids = filters.personIds;" in script
    assert "body.person_match = filters.personMatch;" in script
    # "all" without any selected person is never built by the page.
    assert "allOption.disabled = !usable || !ids.length;" in script


def test_the_search_page_keeps_the_upload_request_free_of_person_fields() -> None:
    shell, script, _ = _search_documents()

    upload = script.split("function sendImageSearch(", 1)[1].split("\n  function ", 1)[0]
    assert 'form.append("image"' in upload
    assert "person_ids" not in upload
    assert "person_match" not in upload
    assert "上传搜图暂不支持人物筛选" in shell
    assert "以图搜图暂不支持人物筛选" in script


def test_the_search_page_echoes_the_canonical_person_filter_from_the_server() -> None:
    _, script, _ = _search_documents()

    assert "renderPersonEcho(body.filters, state.search.mode);" in script
    assert "Array.isArray(body.person_ids)" in script
    assert 'body.person_match === "all" ? "all" : "any"' in script
    assert "实际生效的人物筛选：" in script
    assert "人物归属已变化，实际筛选范围以本次搜索为准" in script
    # The page renders what the server returned instead of filtering the hits locally.
    assert "hits.filter(" not in script


def test_the_search_page_shows_every_person_refusal_instead_of_an_empty_grid() -> None:
    shell, script, _ = _search_documents()

    for code in (
        "INVALID_PERSON_FILTER",
        "PERSON_NOT_FOUND",
        "PERSON_REDIRECT_CYCLE",
        "CATALOG_FILTER_REVISION_STALE",
        "SEARCH_SESSION_EXPIRED",
        "INVALID_CURSOR",
    ):
        assert code in script, code
    # A failure keeps the conditions and offers the re-run button instead of a blank grid.
    assert "query-retry" in shell
    assert "重新搜索" in shell
    assert "els.queryActions.hidden = false;" in script
    # The shared-revision copy names people too: ADR-0009 §6.1 reuses the one counter.
    assert "人物、地点或可见性在翻页期间发生了变化" in script


def test_the_search_page_never_continues_a_cursor_after_the_condition_changed() -> None:
    _, script, _ = _search_documents()

    assert "function conditionFingerprint(filters)" in script
    assert "state.search.binding = conditionFingerprint(filters);" in script
    assert "conditionFingerprint(filters) !== state.search.binding" in script
    assert "旧会话的游标只能沿用首次查询绑定的条件，不能续页" in script
    # The condition digest covers the person condition, not only the place one.
    assert "persons: filters.personIds," in script
    assert "personMatch: filters.personIds.length ? filters.personMatch : \"any\"," in script


def test_the_search_page_disables_the_person_filter_without_the_person_read_layer() -> None:
    _, script, _ = _search_documents()

    assert "function personFilterUsable(body)" in script
    assert "version >= 13" in script
    assert "schema_status" in script
    assert "人物选择器不可用，已选人物条件仍然保留" in script
    # An unusable read layer is stated, never rendered as "this library has no people".
    assert "读取程序能力失败" in script
    assert "这个图库还没有可供筛选的人物。" in script


def test_the_search_page_person_picker_is_labelled_keyboard_reachable_and_narrow_safe() -> None:
    shell, script, style = _search_documents()

    for element_id in (
        "person-filter",
        "query-person-match",
        "person-options",
        "person-more",
        "person-clear",
        "person-reload",
        "person-selection",
        "person-echo",
        "person-status",
    ):
        assert 'id="' + element_id + '"' in shell, element_id
    assert 'for="query-person-match"' in shell
    # Every rendered option is a labelled checkbox, so the picker is keyboard operable.
    assert 'box.type = "checkbox";' in script
    assert 'label.setAttribute("for", box.id);' in script
    # Narrow viewports: the option grid collapses to one column and never overflows.
    assert "grid-template-columns: repeat(auto-fill, minmax(min(100%, 18rem), 1fr));" in style
    assert "overflow-wrap: anywhere;" in style


def test_the_search_page_keeps_the_person_choice_out_of_the_url_and_the_html_sink() -> None:
    _, script, _ = _search_documents()
    for fragment in ("innerHTML", "insertAdjacentHTML", "history.pushState"):
        assert fragment not in script, fragment
    # Query parameters are now used for scope handoff and timeline pagination;
    # selected person identities still travel only in the protected POST body.
    assert 'query.set("person_ids"' not in script
    assert 'query.set("person_match"' not in script
    assert 'params.set("person_ids"' not in script
    assert 'params.set("person_match"' not in script
    assert "text(label, personOptionText(person));" in script


def test_the_browse_page_binds_the_capture_order_and_the_two_bounds() -> None:
    shell, script, _ = _web_documents()
    timeline = (read_static("photo-timeline.js") or b"").decode("utf-8")
    for element_id in ("browse-capture-from", "browse-capture-to", "browse-filter-clear"):
        assert 'id="' + element_id + '"' in shell
    assert 'id="browse-filter-apply"' not in shell
    assert "function applyAdvancedFilters(clear)" in script
    assert "capture_from" in timeline and "capture_to_exclusive" in timeline
    assert "duration_min_ms" in timeline and "video_codec" in timeline
    assert "state.generation += 1" in timeline and "state.request.controller.abort()" in timeline
    assert "generation !== state.generation" in timeline
    assert 'scopeParams()' in timeline


def test_the_browse_page_labels_file_time_and_never_invents_a_timezone() -> None:
    shell, script, _ = _web_documents()
    timeline = (read_static("photo-timeline.js") or b"").decode("utf-8")
    assert "文件创建时间和修改时间" in shell and "推定时间" in shell
    assert "不含结束" in script and "setUTCDate" in script
    assert "capture_from" in timeline and "capture_to_exclusive" in timeline
    assert "effective_from" in timeline and "effective_to_exclusive" in timeline
    assert "getTimezoneOffset" not in script
    assert "文件未记录（不会显示或推断为 UTC）" in (read_static("photo-info.js") or b"").decode("utf-8")


def test_the_browse_page_states_the_honest_capture_state_and_refusals() -> None:
    _, script, _ = _web_documents()
    timeline = (read_static("photo-timeline.js") or b"").decode("utf-8")
    assert "日期或时长范围无效" in script
    assert "日期未知" in timeline and "日期待就绪" in timeline
    assert "CATALOG_FILTER_REVISION_STALE" in timeline
    assert "重新定位时间轴" in timeline
    assert "不含结束" in script


def test_the_asset_detail_view_shows_the_capture_truth_without_the_raw_text() -> None:
    script = (read_static("photo-info.js") or b"").decode("utf-8")

    assert 'capture.appendChild(element("h3", null, "拍摄时间（EXIF）"));' in script
    assert "规范化墙上时间" in script
    assert "文件未记录（不会显示或推断为 UTC）" in (read_static("photo-info.js") or b"").decode("utf-8")
    assert "排序键（civil key）" in script
    assert "原始 EXIF 时间文本不会通过接口返回" in script
    for document in ("index.html", "app.js", "styles.css", "search.html", "search.js", "search.css"):
        payload = (read_static(document) or b"").decode("utf-8")
        assert "taken_at_raw" not in payload, document


def test_the_search_page_sends_the_capture_bounds_only_for_the_text_search() -> None:
    shell, script, _ = _search_documents()

    for element_id in (
        "query-capture-from",
        "query-capture-to",
        "capture-clear",
        "capture-echo",
        "capture-state",
    ):
        assert 'id="' + element_id + '"' in shell, element_id
    assert 'id="query-date-from"' in shell and 'id="query-date-to"' in shell
    text_search = script.split("function sendTextSearch(", 1)[1].split("\n  function ", 1)[0]
    assert "body.capture_from = filters.captureFrom;" in text_search
    assert "body.capture_to_exclusive = filters.captureTo;" in text_search
    upload = script.split("function sendImageSearch(", 1)[1].split("\n  function ", 1)[0]
    for field in ("capture_from", "capture_to_exclusive"):
        assert field not in upload, field
    assert "暂不支持人物或拍摄时间筛选" in shell


def test_the_search_page_echoes_the_normalized_capture_condition() -> None:
    _, script, _ = _search_documents()

    assert "function renderCaptureEcho(filters, mode)" in script
    assert "renderCaptureEcho(body.filters, state.search.mode);" in script
    assert '"时间（含推定）"' in script and '"拍摄时间") + "：" + captureRangeText(from, to)' in script
    assert "本次搜索未限制日期范围" in script
    assert "以图搜图暂不支持拍摄时间筛选" in script
    # The continuation fingerprint covers the capture condition like every other condition.
    assert "captureFrom: filters.captureFrom," in script
    assert "captureTo: filters.captureTo," in script
    # A failed request clears the echo instead of leaving a stale statement standing.
    assert "text(els.captureEcho, \"\");" in script


def test_the_search_page_distinguishes_an_empty_page_from_an_unextracted_library() -> None:
    _, script, _ = _search_documents()

    assert "function captureCondition(body)" in script
    assert "function captureNotice(block, hits)" in script
    assert "taken_time" in script
    assert "这一页为空说明拍摄时间还没跟上，不代表这些照片不存在。" in script
    assert 'state.search.statusEmptyNote = "（拍摄时间已抽取完成，这个范围内确实没有命中）"' in script
    assert "拍摄时间范围不被接受：只支持 YYYY-MM-DD 或 YYYY-MM-DDTHH:MM:SS[.毫秒] 的墙上时间写法" in script
    for state in ("PENDING", "PARTIAL", "READY", "NO_CAPTURE_TIME"):
        assert state + ":" in script, state

def test_source_detail_requests_keep_current_consumers_and_scope_cache() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r"""
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
const document = {readyState: "loading", addEventListener() {}};
const window = {AbortController};
let code = fs.readFileSync("src/photo_search/web/app.js", "utf8");
code = code.replace('  if (document.readyState === "loading")',
  '  globalThis.ui = {state, loadSourceDetail, releaseSourceDetail, reconcileSourceDetails, ' +
  'pruneSourceDetailConsumers, invalidateSourceDetails, setup(run, render, dom) {' +
  'request = run; renderSourceDetail = render; element = dom; maybeRefreshSourceStatistics = () => {}; }};\n  if (document.readyState === "loading")');
const context = {document, window};
vm.createContext(context);
vm.runInContext(code, context);
const ui = context.ui;
const requests = [];
function container() {
  return {
    textContent: "", record: null, children: [],
    appendChild(item) { this.children.push(item); },
    addEventListener(_event, handler) { this.click = handler; }
  };
}
ui.setup((path, options) => new Promise((resolve, reject) => {
  requests.push({path, signal: options.signal, resolve, reject});
}), (_source, payload, target) => { target.record = payload.label; }, container);
const a = {source_id: 1}, b = {source_id: 2}, c = {source_id: 3};
ui.state.sources = [a, b];
const load = (source, target) => ui.loadSourceDetail(source, target, ui.state.sourceDetailGeneration);
const reply = (index, label) => requests[index].resolve({body: {saved:true,detail:{label,counts:{assets:0,locations_present:0,locations_missing:0},progress:{stages:{}}}}});
const flush = () => new Promise(setImmediate);
(async () => {
  const old = container(), alternate = container(), waiting = container();
  load(a, old);
  load(a, old);
  load(a, alternate);
  load(b, waiting);
  assert.equal(requests.length, 1);
  assert.match(waiting.textContent, /排队/);
  ui.releaseSourceDetail(a.source_id, old);
  assert.equal(requests[0].signal.aborted, false);

  const fresh = container(), newWaiting = container();
  ui.state.sourceDetailGeneration++;
  load(a, fresh);
  load(b, newWaiting);
  ui.pruneSourceDetailConsumers(ui.state.sourceDetailGeneration);
  assert.equal(requests.length, 1, "rebuilds must reuse the in-flight request");
  reply(0, "A");
  await flush();
  assert.equal(old.record, null);
  assert.equal(alternate.record, null);
  assert.equal(fresh.record, "A");
  assert.equal(requests[1].path, "/source-statistics/2");

  ui.reconcileSourceDetails([a, b, c]);
  ui.state.sources = [a, b, c];
  const cached = container();
  load(a, cached);
  assert.equal(cached.record, "A", "registering a third source keeps the first cache");
  assert.equal(requests.length, 2);

  ui.releaseSourceDetail(b.source_id, newWaiting);
  assert.equal(requests[1].signal.aborted, true);
  const reopened = container();
  load(b, reopened);
  assert.equal(requests.length, 3);
  reply(1, "stale B");
  await flush();
  assert.equal(reopened.record, null);
  assert.equal(ui.state.sourceDetails["2"], undefined);
  requests[2].reject({code: "TEMP", message: "temporary"});
  await flush();
  assert.match(reopened.textContent, /失败/);
  reopened.children.at(-1).click();
  assert.equal(requests.length, 4);

  ui.reconcileSourceDetails([a, c]);
  ui.state.sources = [a, c];
  assert.equal(requests[3].signal.aborted, true);
  reply(3, "removed B");
  await flush();
  assert.equal(ui.state.sourceDetails["2"], undefined);

  const cPanel = container();
  load(c, cPanel);
  ui.pruneSourceDetailConsumers(++ui.state.sourceDetailGeneration);
  assert.equal(requests[4].signal.aborted, true);
  load(c, cPanel);
  reply(5, "C");
  reply(4, "obsolete C");
  await flush();
  assert.equal(cPanel.record, "C");
  assert.equal(Object.keys(ui.state.sourceDetailRequests).length, 0);

  ui.reconcileSourceDetails([{source_id: 1, last_successful_scan: 12}, c]);
  assert.equal(ui.state.sourceDetails["1"], undefined);
  assert.equal(ui.state.sourceDetails["3"].label, "C");
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [node, "-e", script], cwd=Path(__file__).resolve().parents[2],
        capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr



@pytest.mark.parametrize(
    ("mode", "terminal_state", "summary_outcome"),
    [
        ("build", "COMPLETE", "ok"),
        ("refresh", "PARTIAL_FAILED", "ok"),
        ("refresh", "FAILED", "ok"),
        ("build", "COMPLETE", "failed"),
        ("build", "COMPLETE", "superseded"),
    ],
)
def test_scoped_refresh_invalidates_shared_photo_progress_cache(
    mode: str, terminal_state: str, summary_outcome: str
) -> None:
    node = shutil.which("node")
    assert node is not None
    script = r"""
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
const document = {readyState: "loading", addEventListener() {}};
const window = {AbortController};
const [mode, terminalState, summaryOutcome] = process.argv.slice(1);
let code = fs.readFileSync("src/photo_search/web/app.js", "utf8");
code = code.replace('  if (document.readyState === "loading")',
  '  globalThis.ui = {state, pollRefresh, loadSourceDetail, loadSources, ' +
  'pruneSourceDetailConsumers, setup(run, renderDetail, renderCards) {' +
  'request = run; renderSourceDetail = renderDetail; renderSources = renderCards;' +
  'renderRefresh = setStatus = updateFirstUseGuide = updateGlobalRefreshActions = () => {};' +
  'maybeRefreshSourceStatistics = () => {};' +
  'renderSourceOptions = updateSearchScopeAction = () => {}; sourcePathsCoverSources = () => true;' +
  'els = {views: {sources: {hidden: false}}, browseSource: {}, browseOrder: {}, ' +
  'browseCaptureFrom: {}, browseCaptureTo: {}}; }};' +
  '\n  if (document.readyState === "loading")');
const context = {document, window};
vm.createContext(context);
vm.runInContext(code, context);
const ui = context.ui;
const a = {source_id: 1}, b = {source_id: 2, status: "ACTIVE", last_successful_scan: 10};
const c = {source_id: 3};
const detailCalls = [], summaries = [];
let terminal = {refresh_id: "round-1", mode, state: terminalState, running: false, source_ids: [1]};
let bPanel = {};
const flush = () => new Promise(setImmediate);
// The API integration test shows that building A can update B's shared-photo
// progress without a scan of B. Model that response here to exercise the client cache.
const detail = (stage) => ({counts:{assets:0,locations_present:0,locations_missing:0},progress: {stages: {semantic: {state: stage}}}});
ui.state.sources = [a, b];
ui.state.sourcesLoaded = true;
const open = (source, panel) => ui.loadSourceDetail(source, panel, ui.state.sourceDetailGeneration);
const replyWithSummary = (index) => summaries[index].resolve({body: {sources: [a, {...b}, c]}});
ui.setup((path, options) => {
  if (path === "/library/refresh") return Promise.resolve({body: terminal});
  if (path === "/sources/summary") return new Promise((resolve, reject) => summaries.push({resolve, reject}));
  if (path === "/source-statistics") return new Promise(() => {});
  return new Promise(resolve => detailCalls.push({path, signal: options.signal, resolve}));
}, (_source, payload, panel) => { panel.stage = payload.progress.stages.semantic.state; }, () => {
  ui.state.sourceDetailGeneration++;
  bPanel = {};
  ui.pruneSourceDetailConsumers(ui.state.sourceDetailGeneration);
});

(async () => {
  open(b, bPanel);
  detailCalls[0].resolve({body: {saved:true,detail:detail("UNBUILT")}});
  await flush();
  assert.equal(ui.state.sourceDetails["2"].progress.stages.semantic.state, "UNBUILT");
  const registration = ui.loadSources();
  replyWithSummary(0);
  await registration;
  assert.equal(detailCalls.length, 1, "registration must not automatically fetch details");
  const oldAPanel = {};
  open(a, oldAPanel);
  ui.state.sourceStatisticsSnapshots["2"] = {source_id:"2", root_fingerprint:"a".repeat(64), counts:{assets:1}, stale:false};
  ui.pollRefresh();
  await flush();
  assert.equal(detailCalls[1].signal.aborted, true);
  assert.equal(ui.state.sourceStatisticsSnapshots["2"].stale, true);
  assert.equal(ui.state.sourceDetails["2"], undefined);
  assert.equal(detailCalls.length, 2, "terminal state must not automatically fetch details");
  const summaryError = {code: "TEMP", message: "summary temporarily unavailable"};
  if (summaryOutcome === "superseded") {
    const latestSummary = ui.loadSources();
    replyWithSummary(1);
    summaries[2].reject(summaryError);
    await latestSummary;
  } else if (summaryOutcome === "failed") {
    summaries[1].reject(summaryError);
  } else {
    replyWithSummary(1);
  }
  await flush();
  assert.equal(ui.state.sourcesLoadFailed, summaryOutcome !== "ok");
  detailCalls[1].resolve({body: {saved:true,detail:detail("UNBUILT")}});
  await flush();
  assert.equal(oldAPanel.stage, undefined, "late old result must not render");
  assert.equal(ui.state.sourceDetails["1"], undefined);
  const summariesAfterTerminal = summaries.length;
  ui.pollRefresh();
  await flush();
  assert.equal(summaries.length, summariesAfterTerminal, "repeated terminal is deduplicated");
  assert.equal(detailCalls.length, 2);
  terminal = {...terminal, refresh_id: "round-2"};
  ui.pollRefresh();
  await flush();
  assert.equal(summaries.length, summariesAfterTerminal + 1);
  replyWithSummary(summariesAfterTerminal);
  await flush();
  assert.equal(detailCalls.length, 2, "a later terminal also remains manual-only");
  open(b, bPanel);
  assert.equal(detailCalls[2].path, "/source-statistics/2");
  detailCalls[2].resolve({body: {saved:true,detail:detail("SEARCHABLE")}});
  await flush();
  assert.equal(ui.state.sourceDetails["2"].progress.stages.semantic.state, "SEARCHABLE");
  assert.equal(Object.keys(ui.state.sourceDetailRequests).length, 0);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [node, "-e", script, mode, terminal_state, summary_outcome],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_sidebar_version_cache_is_shared_across_page_loads_and_fails_safely() -> None:
    import subprocess
    helper = Path(__file__).resolve().parents[2] / "src/photo_search/web/media-time.js"
    script = r"""
const vm=require('node:vm'), fs=require('node:fs'), assert=require('node:assert/strict');
const data=new Map(), storage={getItem:k=>data.get(k)||null,setItem:(k,v)=>data.set(k,v)};
const source=fs.readFileSync(process.argv[1],'utf8');
function page(store) { const meta={textContent:'读取版本…'}; const context={window:{sessionStorage:store},document:{cookie:'ps_csrf=first-session',readyState:'complete',getElementById:()=>meta}}; vm.runInNewContext(source,context); return {context,meta}; }
const first=page(storage); assert.equal(first.context.window.AIPhotoTime.showCachedVersion(),'');
first.context.window.AIPhotoTime.versionLabel({app_version:'0.8.0',schema_version:48});
const second=page(storage); assert.equal(second.meta.textContent,'v0.8.0\n图库格式 V48');
second.context.window.AIPhotoTime.versionLabel({app_version:'0.8.1',schema_version:48});
assert.equal(page(storage).meta.textContent,'v0.8.1\n图库格式 V48');
const different=page(storage); different.context.document.cookie='ps_csrf=second-session'; assert.equal(different.context.window.AIPhotoTime.showCachedVersion(),'');
const blocked=page({getItem(){throw Error()},setItem(){throw Error()}}); assert.equal(blocked.context.window.AIPhotoTime.showCachedVersion(),'');
"""
    result = subprocess.run(["node", "-e", script, str(helper)], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
