from __future__ import annotations

import pytest

from photo_search.catalog.db import Catalog
from photo_search.media.video import parse_probe
from photo_search.media.video_store import publish_video_facts
from photo_search.taken_time.contract import civil_key
from photo_search.taken_time.effective_catalog import (
    VIDEO_CURSOR_KEY,
    VIDEO_VERSION_KEY,
    backfill_batch,
    calculate_batch,
    initialize_state,
    run_background_batch,
    video_migration_batch,
)


def test_historical_video_migration_atomic_resumable_and_idempotent(tmp_path, monkeypatch):
    from photo_search.media import video
    def forbidden(*args, **kwargs):
        raise AssertionError("migration must not access media")
    monkeypatch.setattr(video, "probe_video", forbidden)
    monkeypatch.setattr(video, "extract_poster", forbidden)
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            for i in range(1, 7):
                sha = f"{i:064x}"
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,4,1,'ACTIVE')", (i, sha))
                suffix = "jpg" if i == 6 else "mp4"
                db.execute("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(?,?,1,?,?,4,?,'PRESENT')", (i, i, f"{i}.{suffix}", f"{i}.{suffix}", 2_000_000_000))
                if i in (4, 6):
                    db.execute("INSERT INTO file_location_creation_times(location_id,created_ns) VALUES(?,?)", (i, 1_000_000_000))
            for i, raw in ((1,"2024-12-31T23:00:00Z"),(2,"2025-01-02T03:00:00+08:00"),(3,"2025-01-02T03:00:00+09:00")):
                facts = parse_probe({"streams": [{"codec_type":"video", "codec_name":"h264"}], "format":{"tags":{"creation_time":raw}}})
                assert publish_video_facts(db, asset_id=i, location_id=i, input_revision=f"{i:064x}", observed_size=4, observed_mtime_ns=2_000_000_000, facts=facts, poster_time_ms=1000, now_ms=1)
                db.execute("UPDATE asset_video_metadata SET capture_time_sort=? WHERE asset_id=?", (civil_key(2024,12,31,23) if i == 1 else civil_key(2025,1,2,3), i))
            initialize_state(db, offset_minutes=0)
            backfill_batch(db, now_ms=2)
            backfill_batch(db, now_ms=2)
            db.execute("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='CAPTURE' WHERE asset_id=1", (civil_key(2024,12,31,23),))
        before = tuple(catalog.read_one("SELECT capture_time_sort,poster_time_ms,processor_id FROM asset_video_metadata WHERE asset_id=1"))
        with pytest.raises(RuntimeError):
            with catalog.write() as db:
                video_migration_batch(db, limit=2, now_ms=3)
                raise RuntimeError("simulate interruption")
        assert tuple(catalog.read_one("SELECT capture_time_sort,poster_time_ms,processor_id FROM asset_video_metadata WHERE asset_id=1")) == before
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,)) is None
        results = []
        while True:
            result = run_background_batch(catalog, limit=2)
            results.append(result)
            if result["complete"]:
                break
        assert sum(x["processed"] for x in results) == 8  # Metadata and location phases can overlap.
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_VERSION_KEY,))[0] == "1"
        rows = {r[0]:(r[1],r[2]) for r in catalog.read_all("SELECT asset_id,effective_time_sort,effective_time_source FROM asset_effective_times")}
        assert rows[1] == (civil_key(2025,1,1,7), "CAPTURE")
        days = {r[0] for r in catalog.read_all("SELECT day FROM photo_event_day_revision")}
        assert {civil_key(2024,12,31,23) // 86400000, civil_key(2025,1,1,7) // 86400000} <= days
        assert rows[2] == (civil_key(2025,1,2,3), "CAPTURE")
        assert rows[3] == (civil_key(2025,1,2,2), "CAPTURE")
        assert rows[4] == (civil_key(1970,1,1,8,0,1), "FILE_CREATION")
        assert rows[5] == (civil_key(1970,1,1,8,0,2), "FILE_MTIME")
        assert rows[6] == (civil_key(1970,1,1,0,0,1), "FILE_CREATION")
        assert tuple(catalog.read_one("SELECT poster_time_ms,processor_id FROM asset_video_metadata WHERE asset_id=1")) == (1000, "video-poster@1")
        revision = catalog.read_one("SELECT revision FROM catalog_filter_revision")[0]
        assert run_background_batch(catalog, limit=2)["complete"]
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == revision


def test_video_location_fallback_uses_beijing_and_photo_uses_library_offset(tmp_path):
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            for i, suffix in ((1,'mp4'),(2,'jpg')):
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(?,?,4,1)", (i,f"{i:064x}"))
                db.execute("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(?,?,1,?,?,4,?,'PRESENT')", (i,i,f"{i}.{suffix}",f"{i}.{suffix}",2_000_000_000))
            values = calculate_batch(db, [1,2], offset_minutes=0)
            assert values[1].sort_key == civil_key(1970,1,1,8,0,2)
            assert values[2].sort_key == civil_key(1970,1,1,0,0,2)


def test_scheduler_finishes_initial_backfill_before_video_repair(tmp_path):
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(1,?,4,1)", ("a" * 64,))
            db.execute("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(1,1,1,'a.mp4','a.mp4',4,2000000000,'PRESENT')")
            initialize_state(db, offset_minutes=0)
        first = run_background_batch(catalog, limit=1)
        assert first["processed"] == 1 and not first["complete"]
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,)) is None
        second = run_background_batch(catalog, limit=1)
        assert not second["complete"] and second["processed"] == 0
        assert catalog.read_one("SELECT complete FROM effective_time_backfill")[0] == 1
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,)) is None
        revision = catalog.read_one("SELECT revision FROM catalog_filter_revision")[0]
        third = run_background_batch(catalog, limit=1)
        assert not third["complete"] and third["processed"] == 0
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))[0] == "locations:0"
        fourth = run_background_batch(catalog, limit=1)
        assert not fourth["complete"] and fourth["processed"] == 1
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))[0] == "locations:1"
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == revision
        assert run_background_batch(catalog, limit=1)["complete"]


def test_multiple_video_locations_use_earliest_instant(tmp_path):
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(1,?,4,1)", ("a" * 64,))
            for i, mtime in ((1,4_000_000_000),(2,2_000_000_000)):
                db.execute("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(?,1,1,?,?,4,?,'PRESENT')", (i,f"{i}.mp4",f"{i}.mp4",mtime))
            db.execute("INSERT INTO file_location_creation_times(location_id,created_ns) VALUES(1,3000000000)")
            value = calculate_batch(db, [1], offset_minutes=0)[1]
            assert (value.sort_key, value.source) == (civil_key(1970,1,1,8,0,2), "FILE_MTIME")


def test_unknown_video_rules_version_refuses_without_writes(tmp_path):
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO metadata(key,value) VALUES(?,?)", (VIDEO_VERSION_KEY,"999"))
        with pytest.raises(ValueError, match="unsupported video time rules"):
            with catalog.write() as db:
                video_migration_batch(db, now_ms=1)
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_VERSION_KEY,))[0] == "999"
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,)) is None


def test_pending_unbound_mp4_is_repaired_without_waiting_for_hash(tmp_path):
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(1,?,4,1)", ("a" * 64,))
            db.execute("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(1,NULL,1,'a.mp4','a.mp4',4,5000000000,'PRESENT')")
            db.execute("INSERT INTO effective_time_pending_locations(location_id,asset_id,created_ns,mtime_ns) VALUES(1,1,NULL,2000000000)")
            initialize_state(db, offset_minutes=0)
            backfill_batch(db, now_ms=1)
            backfill_batch(db, now_ms=1)
            db.execute("UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=1", (civil_key(1970,1,1,0,0,2),))
        assert run_background_batch(catalog, limit=1)["processed"] == 0
        assert run_background_batch(catalog, limit=1)["processed"] == 1
        assert tuple(catalog.read_one("SELECT effective_time_sort,effective_time_source FROM asset_effective_times WHERE asset_id=1")) == (civil_key(1970,1,1,8,0,2),"FILE_MTIME")
        assert run_background_batch(catalog, limit=1)["complete"]


@pytest.mark.parametrize("raw,zone,old_sort", [
    ("9999-12-31T23:00:00Z", 0, civil_key(9999, 12, 31, 23)),
    ("2025-01-02T03:00:00+08:00", 0, civil_key(2025, 1, 2, 3)),
    ("2025-01-02T03:00:00+00:99", 0, civil_key(2025, 1, 2, 3)),
])
def test_untrusted_historical_capture_is_demoted_across_consumers(tmp_path, raw, zone, old_sort):
    from photo_search.favorites import _capture_known_query, _capture_unknown_query
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(1,?,4,1)", ("a" * 64,))
            db.execute("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(1,1,1,'a.mp4','a.mp4',4,2000000000,'PRESENT')")
            facts = parse_probe({"streams": [{"codec_type":"video", "codec_name":"h264"}], "format":{"tags":{"creation_time":"2025-01-02T03:00:00Z"}}})
            assert publish_video_facts(db, asset_id=1, location_id=1, input_revision="a" * 64, observed_size=4, observed_mtime_ns=2000000000, facts=facts, poster_time_ms=1000, now_ms=1)
            db.execute("UPDATE asset_video_metadata SET capture_time_raw=?,timezone_offset=?,capture_time_sort=? WHERE asset_id=1", (raw,zone,old_sort))
            db.execute("INSERT INTO asset_favorites VALUES(1,1)")
            initialize_state(db, offset_minutes=0)
            backfill_batch(db, now_ms=1)
            backfill_batch(db, now_ms=1)
        assert run_background_batch(catalog, limit=1)["changed"] == 1
        row = catalog.read_one("SELECT capture_time_raw,capture_time_sort,timezone_offset,time_source,time_confidence,poster_time_ms,processor_id FROM asset_video_metadata WHERE asset_id=1")
        assert tuple(row) == (raw,None,None,"FILE_MTIME","LOW",1000,"video-poster@1")
        fact = catalog.read_one("SELECT taken_at_raw,taken_at_sort,time_source,timezone_offset FROM asset_media_time_facts WHERE asset_id=1")
        assert tuple(fact) == (raw,None,"FILE_MTIME",None)
        value = catalog.read_one("SELECT effective_time_sort,effective_time_source FROM asset_effective_times WHERE asset_id=1")
        assert tuple(value) == (civil_key(1970,1,1,8,0,2),"FILE_MTIME")
        known, args = _capture_known_query("VIDEO_CONTAINER", photo_sql="1", photo_params=[], limit=10, after=None)
        unknown, other = _capture_unknown_query(photo_sql="1", photo_params=[], limit=10, after_asset_id=None)
        assert catalog.read_all(known,args) == []
        assert [r["asset_id"] for r in catalog.read_all(unknown,other)] == [1]
        assert catalog.read_one("SELECT sha256 FROM assets WHERE asset_id=1")[0] == "a" * 64


def test_position_scan_is_keyset_bounded_and_resumable(tmp_path, record_property):
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(1,?,4,1)", ("a" * 64,))
            db.executemany("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(?,1,1,?,?,4,2,'PRESENT')", [(i, f"{i}.jpg", f"{i}.jpg") for i in range(1, 5001)])
            initialize_state(db, offset_minutes=0)
            db.execute("UPDATE effective_time_backfill SET complete=1")
            db.execute("INSERT INTO metadata(key,value) VALUES(?,?)", (VIDEO_CURSOR_KEY,"locations:0"))
        conn = catalog.connection
        plan = [row[3] for row in conn.execute(
            "EXPLAIN QUERY PLAN SELECT l.location_id,l.relative_path,l.asset_id,p.asset_id "
            "FROM file_locations l LEFT JOIN effective_time_pending_locations p ON p.location_id=l.location_id "
            "WHERE l.location_id>? ORDER BY l.location_id LIMIT ?", (0, 200))]
        assert any("INTEGER PRIMARY KEY" in detail for detail in plan)
        counts = []
        for start in (0, 4000):
            with catalog.write() as db:
                db.execute("UPDATE metadata SET value=? WHERE key=?", (f"locations:{start}",VIDEO_CURSOR_KEY))
            steps = []
            conn.set_progress_handler(lambda: steps.append(1) and 0, 100)
            try:
                with catalog.write() as db:
                    result = video_migration_batch(db, limit=300, now_ms=1)
            finally:
                conn.set_progress_handler(None, 0)
            counts.append(len(steps))
            assert result == {"processed": 0, "complete": False, "changed": 0}
            assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))[0] == f"locations:{start+200}"
        record_property("sqlite_vm_steps_per_100_first_and_late_page", str(counts))
        assert max(counts) <= min(counts) * 2 + 10
        before = catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))[0]
        with pytest.raises(RuntimeError):
            with catalog.write() as db:
                video_migration_batch(db, limit=300, now_ms=1)
                raise RuntimeError("interrupted")
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))[0] == before
        with catalog.write() as db:
            result = video_migration_batch(db, limit=300, now_ms=1)
        assert not result["complete"]
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))[0] == "locations:4400"


def test_position_page_repairs_both_bound_and_pending_video_assets(tmp_path):
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            for i in (1, 2):
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(?,?,4,1)", (i,f"{i:064x}"))
            db.execute("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(1,2,1,'a.mp4','a.mp4',4,5000000000,'PRESENT')")
            db.execute("INSERT INTO effective_time_pending_locations(location_id,asset_id,created_ns,mtime_ns) VALUES(1,1,NULL,2000000000)")
            initialize_state(db, offset_minutes=0)
            backfill_batch(db, now_ms=1)
            backfill_batch(db, now_ms=1)
            db.executemany("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='FILE_MTIME' WHERE asset_id=?", [(civil_key(1970,1,1),1),(civil_key(1970,1,1),2)])
        assert run_background_batch(catalog, limit=1)["processed"] == 0
        result = run_background_batch(catalog, limit=1)
        assert result["processed"] == 2
        values = {int(r[0]):(r[1],r[2]) for r in catalog.read_all("SELECT asset_id,effective_time_sort,effective_time_source FROM asset_effective_times")}
        assert values[1] == (civil_key(1970,1,1,8,0,2), "FILE_MTIME")
        # An unresolved pending observation must not leak the new stat into asset 2.
        assert values[2] == (None,"UNKNOWN")


def test_video_repair_sql_failure_rolls_back_cursor_and_metadata(tmp_path):
    import sqlite3
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(1,?,4,1)", ("a" * 64,))
            db.execute("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(1,1,1,'a.mp4','a.mp4',4,2000000000,'PRESENT')")
            facts = parse_probe({"streams":[{"codec_type":"video","codec_name":"h264"}],"format":{"tags":{"creation_time":"2025-01-02T03:00:00Z"}}})
            assert publish_video_facts(db, asset_id=1, location_id=1, input_revision="a" * 64, observed_size=4, observed_mtime_ns=2000000000, facts=facts, poster_time_ms=1000, now_ms=1)
            db.execute("UPDATE asset_video_metadata SET capture_time_sort=? WHERE asset_id=1", (civil_key(2025,1,2,3),))
            initialize_state(db, offset_minutes=0)
            backfill_batch(db, now_ms=1)
            backfill_batch(db, now_ms=1)
        before = tuple(catalog.read_one("SELECT capture_time_sort,timezone_offset,time_source FROM asset_video_metadata WHERE asset_id=1"))
        old_effective = tuple(catalog.read_one("SELECT effective_time_sort,effective_time_source FROM asset_effective_times WHERE asset_id=1"))
        revision = catalog.read_one("SELECT revision FROM catalog_filter_revision")[0]
        catalog.connection.execute("CREATE TEMP TRIGGER fail_video_time BEFORE UPDATE OF capture_time_sort ON asset_video_metadata BEGIN SELECT RAISE(ABORT,'injected'); END")
        try:
            with pytest.raises(sqlite3.IntegrityError, match="injected"):
                run_background_batch(catalog, limit=1)
        finally:
            catalog.connection.execute("DROP TRIGGER fail_video_time")
        assert tuple(catalog.read_one("SELECT capture_time_sort,timezone_offset,time_source FROM asset_video_metadata WHERE asset_id=1")) == before
        assert tuple(catalog.read_one("SELECT effective_time_sort,effective_time_source FROM asset_effective_times WHERE asset_id=1")) == old_effective
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,)) is None
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_VERSION_KEY,)) is None
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == revision
        assert run_background_batch(catalog, limit=1)["changed"] == 1
        assert catalog.read_one("SELECT capture_time_sort FROM asset_video_metadata WHERE asset_id=1")[0] == civil_key(2025,1,2,11)


def test_legacy_video_capture_and_effective_switch_together(tmp_path):
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(1,?,4,1)", ("a" * 64,))
            db.execute("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(1,1,1,'a.mp4','a.mp4',4,2000000000,'PRESENT')")
            facts = parse_probe({"streams":[{"codec_type":"video","codec_name":"h264"}], "format":{"tags":{"creation_time":"2024-12-31T23:00:00Z"}}})
            assert publish_video_facts(db, asset_id=1, location_id=1, input_revision="a" * 64, observed_size=4, observed_mtime_ns=2000000000, facts=facts, poster_time_ms=1000, now_ms=1)
            db.execute("UPDATE asset_video_metadata SET capture_time_sort=? WHERE asset_id=1", (civil_key(2024,12,31,23),))
            initialize_state(db, offset_minutes=0)
            backfill_batch(db, now_ms=1)
            backfill_batch(db, now_ms=1)
        before = tuple(catalog.read_one("SELECT v.capture_time_sort,e.effective_time_sort FROM asset_video_metadata v JOIN asset_effective_times e ON e.asset_id=v.asset_id WHERE v.asset_id=1"))
        assert before == (civil_key(2024,12,31,23),) * 2
        assert run_background_batch(catalog, limit=1)["processed"] == 1
        after = tuple(catalog.read_one("SELECT v.capture_time_sort,e.effective_time_sort FROM asset_video_metadata v JOIN asset_effective_times e ON e.asset_id=v.asset_id WHERE v.asset_id=1"))
        assert after == (civil_key(2025,1,1,7),) * 2
