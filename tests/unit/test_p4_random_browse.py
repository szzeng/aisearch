from __future__ import annotations

import random
import shutil
import sqlite3
import subprocess
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

import pytest

from photo_search.api import random_browse
from photo_search.api.errors import ApiError
from photo_search.api.queries import random_asset_summaries
from photo_search.api.random_browse import sample_asset_ids, validate_ids
from photo_search.taken_time import contract as time_contract


class MiniCatalog:
    def __init__(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.query_log: list[str] = []
        self.connection.executescript(
            """
            CREATE TABLE asset_video_metadata(asset_id INTEGER PRIMARY KEY, input_revision TEXT, probe_status TEXT,
              processor_id TEXT, duration_ms INTEGER, poster_time_ms INTEGER, capture_time_sort INTEGER, time_source TEXT,
              capture_time_raw TEXT, timezone_offset INTEGER);
            CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE effective_time_backfill(singleton INTEGER PRIMARY KEY, rules_version INTEGER, complete INTEGER);
            CREATE TABLE asset_effective_times(asset_id INTEGER PRIMARY KEY, effective_time_sort INTEGER, effective_time_source TEXT);
            CREATE TABLE effective_time_pending_locations(location_id INTEGER PRIMARY KEY, asset_id INTEGER, created_ns INTEGER, mtime_ns INTEGER);
            INSERT INTO metadata VALUES ('taken_time_rules_version', '1');
            CREATE TABLE asset_metadata(asset_id INTEGER PRIMARY KEY, taken_at_sort INTEGER, time_source TEXT);
            CREATE VIEW asset_media_time_facts AS SELECT asset_id,taken_at_sort,time_source FROM asset_metadata;
            CREATE TABLE assets(asset_id INTEGER PRIMARY KEY, sha256 TEXT, byte_size INTEGER, created_at INTEGER);
            CREATE TABLE source_roots(source_id INTEGER PRIMARY KEY, display_name TEXT);
            CREATE TABLE file_location_creation_times(location_id INTEGER PRIMARY KEY, created_ns INTEGER);
            CREATE TABLE file_locations(location_id INTEGER PRIMARY KEY, asset_id INTEGER, source_id INTEGER,
              relative_path TEXT, availability TEXT, size INTEGER, mtime_ns INTEGER);
            CREATE INDEX idx_file_locations_asset ON file_locations(asset_id);
            CREATE INDEX idx_file_locations_present_asset ON file_locations(asset_id, location_id)
              WHERE availability='PRESENT' AND asset_id IS NOT NULL;
            CREATE INDEX idx_file_locations_present_source_asset ON file_locations(source_id, asset_id, location_id)
              WHERE availability='PRESENT' AND asset_id IS NOT NULL;
            """
        )
        self.connection.executemany("INSERT INTO source_roots VALUES (?,?)", [(1, "一号图库"), (2, "二号图库")])
        for asset_id in range(1, 651):
            digest = f"{asset_id:064x}"
            self.connection.execute("INSERT INTO assets VALUES (?,?,?,?)", (asset_id, digest, 123, asset_id))
            self.connection.execute("INSERT INTO file_locations VALUES (?,?,?,?,?,?,?)",
                (asset_id, asset_id, 1, f"{asset_id}.jpg", "PRESENT", 123, 1))
        # Two paths for one asset still represent one photo.
        self.connection.execute("INSERT INTO file_locations VALUES (?,?,?,?,?,?,?)",
            (10000, 1, 1, "duplicate-copy.jpg", "PRESENT", 123, 1))
        # Same asset has a location in another source; scope checks stay source-bound.
        self.connection.execute("INSERT INTO file_locations VALUES (?,?,?,?,?,?,?)",
            (10001, 1, 2, "copy.jpg", "PRESENT", 123, 1))
        self.connection.execute("INSERT INTO assets VALUES (652,?,?,?)", ("f" * 64, 12, 652))
        self.connection.execute("INSERT INTO file_locations VALUES (?,?,?,?,?,?,?)",
            (10002, 652, 1, "movie.mp4", "PRESENT", 12, 1))
        self.connection.execute("INSERT INTO assets VALUES (653,?,?,?)", ("e" * 64, 12, 653))
        self.connection.execute("INSERT INTO file_locations VALUES (?,?,?,?,?,?,?)",
            (10003, 653, 1, "offline.jpg", "MISSING", 12, 1))
        self.connection.execute("INSERT INTO assets VALUES (654,?,?,?)", ("d" * 64, 12, 654))
        self.connection.execute("INSERT INTO file_locations VALUES (?,?,?,?,?,?,?)",
            (10004, 654, 2, "other.jpg", "PRESENT", 12, 1))
        self.connection.commit()

    @contextmanager
    def read_snapshot(self):
        self.connection.execute("BEGIN")
        try:
            yield self.connection
        finally:
            self.connection.execute("COMMIT")

    def read_one(self, sql: str, parameters: tuple = ()):
        self.query_log.append(sql)
        return self.connection.execute(sql, parameters).fetchone()

    def read_all(self, sql: str, parameters: tuple = ()):
        self.query_log.append(sql)
        return list(self.connection.execute(sql, parameters))


class EmptyMediaCache:
    def artifact_path(self, *, spec, sha256):
        return Path("Z:/not-a-real-cache") / sha256

    def is_published(self, _path):
        return False


def test_sampling_deduplicates_and_excludes_ineligible_assets_with_bounded_queries() -> None:
    catalog = MiniCatalog()
    result = sample_asset_ids(catalog, source_id=None, count=1000, rng=random.Random(1))
    expected = set(range(1, 651)) | {652, 654}
    assert len(result["asset_ids"]) == len(expected)
    assert set(result["asset_ids"]) == expected
    assert result["candidate_count"] == len(expected)
    assert len(catalog.query_log) <= 4
    assert all("ORDER BY RANDOM" not in sql.upper() for sql in catalog.query_log)

    source_result = sample_asset_ids(catalog, source_id=1, count=1000, rng=random.Random(2))
    assert set(source_result["asset_ids"]) == set(range(1, 651)) | {652}


def test_random_window_queries_use_primary_and_present_source_indexes() -> None:
    catalog = MiniCatalog()
    global_plan = catalog.connection.execute(
        "EXPLAIN QUERY PLAN SELECT asset_id FROM assets "
        "WHERE asset_id>=? AND asset_id<? ORDER BY asset_id LIMIT ?",
        (1, 1001, 1000),
    ).fetchall()
    source_plan = catalog.connection.execute(
        "EXPLAIN QUERY PLAN SELECT asset_id FROM file_locations "
        "INDEXED BY idx_file_locations_present_source_asset "
        "WHERE source_id=? AND availability='PRESENT' AND asset_id IS NOT NULL "
        "AND asset_id>=? AND asset_id<? GROUP BY asset_id ORDER BY asset_id LIMIT ?",
        (1, 1, 1001, 1000),
    ).fetchall()
    global_details = " ".join(str(row["detail"]) for row in global_plan)
    source_details = " ".join(str(row["detail"]) for row in source_plan)
    assert "INTEGER PRIMARY KEY" in global_details
    assert "idx_file_locations_present_source_asset" in source_details
    assert "SEARCH file_locations" in source_details


def test_circular_random_windows_give_contiguous_endpoints_equal_coverage(monkeypatch) -> None:
    width = 4
    low, high = 1, 31
    coverage = {asset_id: 0 for asset_id in range(low, high + 1)}
    for start in range(low, high + 1):
        for range_start, range_end in random_browse._circular_ranges(start, width, low, high):
            for asset_id in range(range_start, range_end):
                coverage[asset_id] += 1
    assert set(coverage.values()) == {width}

    class SequenceRng:
        def __init__(self):
            self.starts = iter(range(1, 655))

        def randint(self, _low, _high):
            return next(self.starts)

    monkeypatch.setattr(random_browse, "WINDOW_IDS", 4)
    monkeypatch.setattr(random_browse, "WINDOW_COUNT", 654)
    catalog = MiniCatalog()
    sampled = random_browse._random_global_windows(catalog, SequenceRng())
    counts = Counter(sampled)
    assert set(counts) == set(range(1, 651)) | {652, 653, 654}
    assert set(counts.values()) == {4}


def test_recent_exclusion_releases_old_ids_only_when_candidate_pool_is_small() -> None:
    catalog = MiniCatalog()
    first = sample_asset_ids(catalog, source_id=None, count=300, rng=random.Random(3))["asset_ids"]
    second = sample_asset_ids(catalog, source_id=None, count=300, recent_ids=first, rng=random.Random(4))["asset_ids"]
    assert len(first) == len(set(first)) == 300
    assert len(second) == len(set(second)) == 300
    assert set(first).isdisjoint(second)

    only_one = sample_asset_ids(catalog, source_id=None, count=2, recent_ids=[1, 2, 3, 4, 5, 6, 7, 8, 9, 10], rng=random.Random(5))
    assert len(only_one["asset_ids"]) == 2
    assert len(set(only_one["asset_ids"])) == 2


def test_random_summary_rechecks_scope_presence_and_preserves_sample_order(monkeypatch) -> None:
    catalog = MiniCatalog()
    cards = random_asset_summaries(catalog, EmptyMediaCache(), [654, 652, 1, 653], source_id=None)
    assert [card["asset_id"] for card in cards] == [654, 652, 1]
    assert cards[2]["location_count"] == 3
    scoped = random_asset_summaries(catalog, EmptyMediaCache(), [1, 654], source_id=1)
    assert [card["asset_id"] for card in scoped] == [1]



def test_random_summary_time_priority_and_bounded_reads(monkeypatch) -> None:
    catalog = MiniCatalog()
    key = time_contract.parse_bound("2020-01-02T03:04:05", field="from")
    catalog.connection.executemany("INSERT INTO asset_metadata VALUES (?,?,?)", [
        (1, key, "EXIF_ORIGINAL"), (2, key, "EXIF_ROOT"), (3, key, "FILE_MTIME")])
    catalog.connection.commit()
    catalog.connection.execute("INSERT INTO file_location_creation_times VALUES (?, ?)", (2, 1_600_000_000_000_000_000))
    catalog.connection.commit()
    def no_original_stat(*_args, **_kwargs):
        raise AssertionError("random browse must not stat original files")
    monkeypatch.setattr(Path, "stat", no_original_stat)
    cards = random_asset_summaries(catalog, EmptyMediaCache(), [3, 1, 2], source_id=None)
    assert [card["asset_id"] for card in cards] == [3, 1, 2]
    assert [card["display_time"]["source"] for card in cards] == ["unknown", "capture", "creation"]
    assert cards[1]["display_time"]["value"] == "2020-01-02T03:04:05.000"
    assert sum("FROM file_location_creation_times" in sql for sql in catalog.query_log) == 1
    assert sum("FROM asset_media_time_facts" in sql for sql in catalog.query_log) == 1
    assert all(set(card["display_time"]) == {"source", "value"} for card in cards)
    assert all("created_at" not in card for card in cards)


def test_random_creation_time_belongs_to_displayed_location() -> None:
    catalog = MiniCatalog()
    catalog.connection.execute("INSERT INTO file_location_creation_times VALUES (?, ?)", (10000, 1_600_000_000_000_000_000))
    catalog.connection.commit()
    card = random_asset_summaries(catalog, EmptyMediaCache(), [1], source_id=None)[0]
    assert card["current_location"]["relative_path"] == "1.jpg"
    assert card["display_time"] == {"source": "unknown", "value": None}
    catalog.connection.execute("INSERT INTO file_location_creation_times VALUES (?, ?)", (1, 1_500_000_000_000_000_000))
    catalog.connection.commit()
    card = random_asset_summaries(catalog, EmptyMediaCache(), [1], source_id=None)[0]
    assert card["display_time"]["source"] == "creation"


def test_random_summary_uses_published_asset_time_across_copies() -> None:
    catalog = MiniCatalog()
    key = time_contract.parse_bound("2018-01-02", field="from")
    catalog.connection.execute("INSERT INTO effective_time_backfill VALUES (1,1,1)")
    catalog.connection.execute("INSERT INTO asset_effective_times VALUES (1,?,'FILE_MTIME')", (key,))
    catalog.connection.commit()
    card = random_asset_summaries(catalog, EmptyMediaCache(), [1], source_id=None)[0]
    assert card["display_time"] == {"source": "mtime", "value": "2018-01-02T00:00:00.000"}
    assert not any("FROM file_location_creation_times" in sql for sql in catalog.query_log)


def test_random_time_ignores_stale_rules_and_uses_registered_creation() -> None:
    catalog = MiniCatalog()
    catalog.connection.execute("UPDATE metadata SET value='999' WHERE key='taken_time_rules_version'")
    catalog.connection.execute("INSERT INTO asset_metadata VALUES (1, 1, 'EXIF_ORIGINAL')")
    catalog.connection.execute("INSERT INTO file_location_creation_times VALUES (?, ?)", (1, 1_600_000_000_000_000_000))
    catalog.connection.commit()
    card = random_asset_summaries(catalog, EmptyMediaCache(), [1], source_id=None)[0]
    assert card["display_time"]["source"] == "creation"


def test_random_tile_time_is_independent_of_favorite_order() -> None:
    app = (WEB / "app.js").read_text(encoding="utf-8")
    tile = app.split("function buildTile(asset)", 1)[1].split("// --------------------------------------------------------------------- detail", 1)[0]
    random_part, regular_part = tile.split('var meta = element("span", "meta card-time", state.browse.mode === "random"', 1)[1].split(' : cardPhotoTime(asset)', 1)
    assert "加入时间" not in random_part
    assert 'asset.display_time.source === "capture" ? "" : " · 推定"' in random_part
    assert 'asset.display_time.source === "pending" ? "时间待处理" : "时间未知"' in random_part
    assert "时间未知" in random_part and "asset.display_time.value, true" in random_part
    assert "location_count" not in random_part and "asset.created_at" not in tile
    assert "formatMoment(asset.favorited_at_ms)" in regular_part


def test_random_id_validation_rejects_invalid_and_oversized_payloads() -> None:
    with pytest.raises(ApiError):
        validate_ids([1, True], limit=10)
    with pytest.raises(ApiError):
        validate_ids([1.8], limit=10)
    with pytest.raises(ApiError):
        validate_ids([1, 2], limit=1)
ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "src" / "photo_search" / "web"


def test_random_browse_uses_the_shared_photo_page_and_explicit_next_batch() -> None:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert 'id="browse-show-random"' in html
    assert 'id="browse-random-size" type="number" min="1" max="1000"' in html
    assert 'id="browse-random-next">换一批</button>' in html
    assert 'id="browse-random-restart"' not in html
    assert "if (els.browseStatus) els.browseStatus.hidden = useRandom;" in app
    assert 'request("/photo-random-sample"' in app
    assert 'request("/photo-random-summaries"' in app
    assert "random.batchIds.slice(0, 1000)" in app
    assert "random.recentIds.slice(0, 1200)" in app
    assert "els.browseRandomSize.disabled = random.loading || random.nextInFlight || Boolean(random.pendingBatch);" in app
    assert 'state.browse.mode === "random"' in app and '"时间未知"' in app
    assert "random.recentIds = Array.from(new Set(random.batchIds.concat(random.recentIds))).slice(0, 1200)" in app
    activation = app.split("function activateRandomBrowse()", 1)[1].split("function resetRandomForSource()", 1)[0]
    assert "requestNextRandomBatch()" not in activation
    assert activation.index("if (!random.batchIds.length)") < activation.index("if (random.assets.length)")


def test_random_batch_failure_restores_current_batch_and_retries_same_pending_ids() -> None:
    node = shutil.which("node")
    assert node is not None, "Node is required for the random batch recovery check"
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const app=fs.readFileSync("src/photo_search/web/app.js","utf8");
function extract(name,next){const start=app.indexOf(`  function ${name}(`);const end=app.indexOf(`\n  function ${next}(`,start);assert.ok(start>=0&&end>start,name);return app.slice(start,end);}
const state={browse:{mode:"random",sourceId:"",loading:false,requestVersion:0,returnScrollY:0,pager:null,
  random:{sourceId:"",batchIds:[1,2],recentIds:[1,2],batchSize:2,loadedPages:1,hasMore:false,loading:false,
    requestVersion:0,nextInFlight:false,pendingBatch:null,assets:[{asset_id:1},{asset_id:2}],skippedCount:0,
    scrollY:0,statusError:"",restorePagesTarget:0}}};
const el=()=>({value:"2",textContent:"",disabled:false,hidden:false,classList:{toggle(){}}});
const els={browseRandomCount:el(),browseRandomState:el(),browseRandomNext:el(),browseRandomSize:el(),assetGrid:el(),loadMore:el(),gridSentinel:el()};
let failSummary=false,sampleCalls=0,emptySample=false;
const request=async(path,{body}={})=>{
  if(path==="/photo-random-sample"){sampleCalls++;return{body:{asset_ids:emptySample?[]:[3,4],underfilled:emptySample}};}
  if(path==="/photo-random-summaries"){
    if(failSummary){failSummary=false;throw new Error("synthetic summary failure");}
    return{body:{assets:body.asset_ids.map(asset_id=>({asset_id}))}};
  }
  throw new Error(path);
};
const context={state,els,document:{getElementById(){return {value:"all"};}},window:{PhotoScrollPager:null,PhotoFavorites:null,scrollTo(){},requestAnimationFrame(fn){fn();}},
  PAGE_SIZE:50,request,Promise,Number,Array,Set,Boolean,Math,String,Date,
  text:(element,value)=>{element.textContent=value;},describe:error=>error.message,persistRandomBrowse(){},
  renderRandomAssets(){const random=state.browse.random;random.hasMore=random.loadedPages*context.PAGE_SIZE<random.batchIds.length;},
  console};
vm.createContext(context);
vm.runInContext([
  extract("restoreRandomSnapshot","updateRandomStatus"),
  extract("updateRandomStatus","activateRandomBrowse"),
  extract("activateRandomBrowse","resetRandomForSource"),
  extract("readRandomPage","loadRandomPage"),
  extract("loadRandomPage","requestNextRandomBatch"),
  extract("requestNextRandomBatch","timelineRenderAsset"),
].join("\n"),context);
(async()=>{
  const random=state.browse.random;
  random.assets=[];random.pendingBatch={sourceId:"",requestedCount:2,underfilled:false,assetIds:[3,4]};
  await context.activateRandomBrowse();
  assert.equal(sampleCalls,0,"restoring a page must not auto-apply the pending batch");
  assert.equal(JSON.stringify(random.batchIds),"[1,2]");assert.equal(JSON.stringify(random.assets.map(x=>x.asset_id)),"[1,2]");
  random.pendingBatch=null;random.assets=[{asset_id:1},{asset_id:2}];random.loadedPages=1;
  failSummary=true;await context.requestNextRandomBatch();
  assert.equal(JSON.stringify(random.batchIds),"[1,2]","failed next page keeps the old visible batch");
  assert.equal(JSON.stringify(random.assets.map(x=>x.asset_id)),"[1,2]");
  assert.equal(JSON.stringify(random.pendingBatch.assetIds),"[3,4]");
  assert.ok(els.browseRandomState.textContent.includes("synthetic summary failure"));
  assert.equal(els.browseRandomNext.textContent,"重试加载");
  assert.equal(els.browseRandomCount.textContent,"本批抽取 2 项");
  assert.equal(els.browseRandomSize.disabled,true);
  const retry=context.requestNextRandomBatch();
  assert.match(els.browseRandomState.textContent,/重新加载/);
  await retry;
  assert.equal(JSON.stringify(random.batchIds),"[3,4]");assert.equal(JSON.stringify(random.assets.map(x=>x.asset_id)),"[3,4]");
  assert.equal(sampleCalls,1,"retry reuses the exact pending IDs instead of sampling again");
  emptySample=true;
  await context.requestNextRandomBatch();
  assert.equal(random.pendingBatch,null);
  assert.equal(els.browseRandomSize.disabled,false);
  assert.equal(JSON.stringify(random.assets.map(x=>x.asset_id)),"[3,4]");
  assert.ok(els.browseRandomState.textContent.includes("没有抽取到"));
  assert.equal(random.statusError,"");
  assert.match(els.browseRandomState.textContent,/仍显示上一批/);
  assert.equal(els.browseRandomNext.textContent,"换一批");
  els.browseRandomSize.value="300";random.skippedCount=1;context.updateRandomStatus();
  assert.equal(els.browseRandomCount.textContent,"本批抽取 2 项，已跳过 1 项");
  emptySample=false;
  await context.requestNextRandomBatch();
  assert.equal(sampleCalls,3,"empty samples must allow another draw");
  assert.equal(els.browseRandomState.hidden,true);
  assert.equal(els.browseRandomCount.textContent,"本批抽取 2 项");
  assert.equal(random.statusError,"");
  assert.ok(context.restoreRandomSnapshot({batchIds:[3,4],recentIds:[],pendingBatch:{assetIds:[0,-1]}}));
  assert.equal(random.pendingBatch,null,"empty saved candidates must not pin retries");
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=10
    )
    assert result.returncode == 0, result.stderr


def test_random_media_filter_applies_before_sampling() -> None:
    catalog = MiniCatalog()
    video = sample_asset_ids(catalog, source_id=1, count=1000, rng=random.Random(2), media_type="video")
    photo = sample_asset_ids(catalog, source_id=1, count=1000, rng=random.Random(2), media_type="photo")
    assert video["asset_ids"] == [652]
    assert set(photo["asset_ids"]) == set(range(1, 651))
    assert sample_asset_ids(catalog, source_id=2, count=10, media_type="video")["asset_ids"] == []
    with pytest.raises(ApiError):
        sample_asset_ids(catalog, source_id=None, count=1, media_type="invalid")


def test_random_recycled_return_restores_bounded_window_and_retains_tail() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const app=fs.readFileSync("src/photo_search/web/app.js","utf8");
const render=app.slice(app.indexOf("  function renderRandomAssets("),app.indexOf("  function readRandomPage("));
const restore=app.slice(app.indexOf("  function loadRandomPage("),app.indexOf("  function requestNextRandomBatch("));
const grid={children:[],set textContent(_){this.children=[]},appendChild(x){this.children.push(x)},
 querySelector(selector){const id=selector.match(/data-asset-id="(\d+)"/)[1]; return this.children.find(x=>String(x.id)===id)||null}};
const random={assets:Array.from({length:1000},(_,i)=>({asset_id:i+1})),batchIds:Array.from({length:1000},(_,i)=>i+1),loadedPages:20,hasMore:false,loading:false};
const state={browse:{random,recycledCount:0,pager:{update(){}}}};const els={assetGrid:grid,loadMore:{},gridSentinel:{}};
let focused=null;const window={PhotoScrollPager:{trimGrid(g,n){let excess=Math.max(0,g.children.length-n);g.children.splice(0,excess);return excess}}};
function buildTile(a){return {id:a.asset_id,scrollIntoView(){},focus(){focused=this.id}}}
const ctx={state,els,window,buildTile,PAGE_SIZE:50,Promise,Math};vm.createContext(ctx);vm.runInContext(render+restore,ctx);
ctx.renderRandomAssets();assert.equal(grid.children.length,500);assert.equal(ctx.focusRandomAsset(20),true);
assert.equal(focused,20);assert.ok(grid.children.length<=500);assert.equal(random.hasMore,true);const before=random.visibleThrough;
ctx.loadRandomPage(false).then(ok=>{assert.equal(ok,true);assert.ok(random.visibleThrough>before);assert.ok(grid.children.length<=500);}).catch(e=>{console.error(e);process.exitCode=1});
"""
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_random_scope_reset_clears_stale_restore_target() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const app=fs.readFileSync("src/photo_search/web/app.js","utf8");
const code=app.slice(app.indexOf("  function resetRandomForSource("),app.indexOf("  function startRandomBatch("));
const random={requestVersion:5,restorePagesTarget:8,returnAssetId:"123"};
const context={state:{browse:{random,sourceId:"new"}},els:{assetGrid:{textContent:""}},window:{},persistRandomBrowse(){}};
vm.runInNewContext(code,context);context.resetRandomForSource();
assert.equal(random.restorePagesTarget,0);assert.equal(random.returnAssetId,null);assert.equal(random.sourceId,"new");
const batch=app.slice(app.indexOf("  function readRandomPage("),app.indexOf("  function loadRandomPage("));
assert.match(batch,/random\.batchIds = ids\.slice\(0, 1000\);\s*random\.restorePagesTarget = 0; random\.returnAssetId = null;/);
"""
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_random_viewer_back_rechecks_after_browser_scroll_restoration() -> None:
    node = shutil.which("node")
    assert node is not None
    script = r"""
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const app=fs.readFileSync("src/photo_search/web/app.js","utf8");
const recheck=app.slice(app.indexOf("  function recheckPhotoReturn("),app.indexOf("  var API ="));
const detail=app.slice(app.indexOf("  function showDetail("),app.indexOf("  function renderDetail("));
let y=0, options, frames=[], timers=[], listeners={}, reopened=false;
const target={isConnected:true,getBoundingClientRect(){return y===0?{top:100,bottom:200}:{top:1800,bottom:1900}},scrollIntoView(){y=0},focus(){}};
const original={isConnected:true,dataset:{mediaType:"photo"},querySelector(){return {focus(){y=1}}}};
const grid={querySelector(sel){return sel.includes("thumb-frame")?target:original}};
const random={batchIds:[1,80],assets:[{asset_id:1},{asset_id:80}],requestVersion:4,hasMore:false,loading:false};
const state={currentView:"browse",detailViewer:null,detailRouteTransition:false,browse:{mode:"random",random,scope:"all",requestVersion:3}};
const window={scrollY:0,innerHeight:800,requestAnimationFrame(fn){frames.push(fn)},
 addEventListener(n,fn){listeners[n]=fn},removeEventListener(n){delete listeners[n]},
 setTimeout(fn,ms){const t={fn,ms,dead:false};timers.push(t);return t},clearTimeout(t){t.dead=true},
 AIPhotoInfo:{open(id,opts){options=opts;return {dialog:{open:true}}}}};
const context={window,state,document:{querySelector(){return reopened ? {} : null}},els:{assetGrid:grid},photoReturnCheckSeq:0,persistRandomBrowse(){},
 loadedViewerNavigation(){return {changed(){}}},focusRandomAsset(){y=0;return true},Promise,String,Math};
vm.createContext(context);vm.runInContext(recheck+detail,context);
(async()=>{context.showDetail(1); options.onClose(80); options.returnFocus(80).focus();
 frames.shift()(); assert.equal(y,0,"initial return positions last asset");
 y=1; await Promise.resolve(); const t=timers.find(x=>x.ms===120&&!x.dead); assert.ok(t); t.fn();
 assert.equal(y,0,"late browser scroll restoration is corrected");
 context.showDetail(1); options.onClose(80);frames.shift()();await Promise.resolve();y=1;
 listeners.wheel(); const pending=timers.filter(x=>x.ms===120&&!x.dead);pending.forEach(x=>{if(!x.dead)x.fn()});
 assert.equal(y,1,"user scroll cancels the delayed correction");
 context.showDetail(1);options.onClose(80);frames.shift()();await Promise.resolve();y=1;
 context.showDetail(1);timers.filter(x=>x.ms===120&&!x.dead).forEach(x=>x.fn());
 assert.equal(y,1,"opening another viewer invalidates the old correction");
 state.detailViewer=null;context.showDetail(1);options.onClose(80);frames.shift()();await Promise.resolve();y=1;
 reopened=true;timers.filter(x=>x.ms===120&&!x.dead).forEach(x=>x.fn());
 assert.equal(y,1,"history-reopened dialog invalidates the old correction");
 reopened=false;context.showDetail(1);options.onClose(80);y=1;listeners.wheel();frames.shift()();await Promise.resolve();
 assert.equal(y,1,"user input before the first animation frame cancels positioning");
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
