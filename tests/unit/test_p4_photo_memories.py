from __future__ import annotations

import datetime as dt
import hashlib
import threading

import pytest

from photo_search.api import memories as memories_module
from photo_search.api.catalog_reads import _workers
from photo_search.api.errors import ApiError
from photo_search.api.memories import (
    ALGORITHM_VERSION,
    MAX_CACHE_ENTRIES,
    MemoriesBudgetExceeded,
    MemoriesCache,
    MemoriesCancelled,
    _day_candidates,
    _day_range,
    _month_candidates,
    _range_rows,
    _spread,
)
from photo_search.catalog.db import Catalog
from photo_search.taken_time import contract


def _loaded_cache(catalog, **kwargs):
    cache = MemoriesCache(catalog, **kwargs)
    cache.start_loading().result(timeout=3)
    catalog.add_close_callback(lambda: cache.close(timeout=3))
    return cache


def _wait_for_cache_write(cache):
    for future in cache._shutdown_futures:
        future.result(timeout=3)


@pytest.fixture
def catalog(tmp_path):
    instance = Catalog.open(data_root=tmp_path / "data")
    with instance.write() as connection:
        connection.execute(
            "INSERT INTO source_roots(display_name,root_path,status) VALUES('synthetic','/synthetic','ONLINE')"
        )
    yield instance
    instance.close()


def _asset(catalog, name: str, capture: dt.datetime | None, *, source="EXIF_ORIGINAL",
           present=True, extension="jpg", offline_photo_with_present_video=False) -> int:
    digest = hashlib.sha256(name.encode()).hexdigest()
    with catalog.write() as connection:
        cursor = connection.execute(
            "INSERT INTO assets(sha256,byte_size,created_at,state) VALUES(?,1,1700000000000,'ACTIVE')",
            (digest,),
        )
        asset_id = int(cursor.lastrowid)
        if capture is not None:
            value = (None if source == "FILE_MTIME" else contract.civil_key(
                capture.year, capture.month, capture.day, capture.hour, capture.minute, capture.second
            ))
            confidence = {"EXIF_ORIGINAL": "HIGH", "EXIF_DIGITIZED": "MEDIUM",
                          "EXIF_ROOT": "LOW", "FILE_MTIME": "LOW"}[source]
            connection.execute(
                "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
                "VALUES(?,?,?,?)", (asset_id, value, source, confidence),
            )
        if present:
            connection.execute(
                "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                "VALUES(1,?,?,?,1,1,'PRESENT')", (f"{name}.{extension}", f"{name}.{extension}", asset_id),
            )
        if offline_photo_with_present_video:
            connection.execute(
                "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                "VALUES(1,?,?,?,1,1,'MISSING')", (f"{name}.jpg", f"{name}.jpg", asset_id),
            )
    return asset_id


def test_memories_dense_day_and_month_keep_later_time_slots_and_dates(catalog):
    late_day_id = 301
    with catalog.write() as connection:
        for asset_id in range(1, 304):
            connection.execute(
                "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) "
                "VALUES(?,?,1,1700000000000,'ACTIVE')",
                (asset_id, f"{asset_id:064x}"),
            )
            if asset_id <= 300:
                capture = dt.datetime(2025, 10, 4, 8, 0) + dt.timedelta(seconds=asset_id)
            elif asset_id == late_day_id:
                capture = dt.datetime(2025, 10, 4, 20, 30)
            else:
                capture = dt.datetime(2025, 10, asset_id - 295, 14, 0)
            connection.execute(
                "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
                "VALUES(?,?,'EXIF_ORIGINAL','HIGH')",
                (asset_id, contract.civil_key(capture.year, capture.month, capture.day,
                    capture.hour, capture.minute, capture.second)),
            )
            name = f"dense-{asset_id}.jpg"
            connection.execute(
                "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                "VALUES(1,?,?,?,1,1,'PRESENT')", (name, name, asset_id),
            )

    day_rows = _day_candidates(catalog.connection, 2025, 10, 4)
    assert len(day_rows) <= 240
    selected = _spread(day_rows)
    assert late_day_id in {int(row["asset_id"]) for row in day_rows}
    assert late_day_id in selected

    month_rows = _month_candidates(catalog.connection, 2025, 10)
    month_days = {contract.normalize_bound(int(row["taken_at_sort"]))[:10] for row in month_rows}
    assert len(month_rows) <= 62  # One result per date and EXIF source.
    assert {"2025-10-04", "2025-10-07", "2025-10-08"}.issubset(month_days)


def test_memories_use_only_active_present_images_with_trusted_capture_date(catalog):
    valid_day = _asset(catalog, "valid-day", dt.datetime(2025, 10, 23, 9, 15))
    _asset(catalog, "valid-month", dt.datetime(2025, 10, 4, 14, 0), source="EXIF_DIGITIZED")
    _asset(catalog, "mtime", dt.datetime(2025, 10, 23), source="FILE_MTIME")
    _asset(catalog, "root", dt.datetime(2025, 10, 23), source="EXIF_ROOT")
    _asset(catalog, "offline", dt.datetime(2025, 10, 23), present=False)
    _asset(catalog, "video", dt.datetime(2025, 10, 23), extension="mp4")
    _asset(catalog, "offline-image-only", dt.datetime(2025, 10, 23), extension="mp4",
           offline_photo_with_present_video=True)

    runner = _loaded_cache(catalog, max_years=3)
    today = dt.date(2026, 10, 23)
    day = runner.card_state(catalog, memory_type="day", now=today)
    month = runner.card_state(catalog, memory_type="month", now=today)
    assert [(item["year"], item["selected_count"]) for item in day["cards"]["day"]] == [(2025, 1)]
    assert [(item["year"], item["selected_count"]) for item in month["cards"]["month"]] == [(2025, 2)]
    ready = runner.preview_state(catalog, memory_type="day", year=2025, now=today)
    assert ready["status"] == "READY"
    assert [item["asset_id"] for item in ready["assets"]] == [valid_day]
    assert ready["assets"][0]["current_location"]["source_display_name"] == "synthetic"
    assert ready["assets"][0]["location_count"] == 1
    assert ready["assets"][0]["display_time"] == {"source": "capture", "value": "2025-10-23T09:15:00.000"}
    with catalog.write() as connection:
        connection.execute("UPDATE source_roots SET display_name='更新图库' WHERE source_id=1")
    renamed = runner.preview_state(catalog, memory_type="day", year=2025, now=today)
    assert renamed["assets"][0]["current_location"]["source_display_name"] == "更新图库"
    assert ready["assets"][0]["current_location"]["source_display_name"] == "synthetic"
    assert ready["all_range"] == {"capture_from": "2025-10-23", "capture_to_exclusive": "2025-10-24"}
    month_ready = runner.preview_state(catalog, memory_type="month", year=2025, now=today)
    assert month_ready["status"] == "READY"
    assert month_ready["selected_count"] == month["cards"]["month"][0]["selected_count"]


def test_memories_date_ranges_and_capture_index_are_bounded(catalog):
    leap = _asset(catalog, "leap", dt.datetime(2024, 2, 29, 23, 59))
    connection = catalog.connection
    leap_range = _day_range(2024, 2, 29)
    assert leap_range is not None
    assert _day_range(2025, 2, 29) is None
    rows = _range_rows(connection, *leap_range, 240)
    assert [int(row["asset_id"]) for row in rows] == [leap]

    low, high = leap_range
    sql = (
        "SELECT m.asset_id,m.taken_at_sort FROM asset_metadata AS m "
        "INDEXED BY idx_asset_metadata_capture CROSS JOIN assets AS a ON a.asset_id=m.asset_id "
        "WHERE m.time_source=? AND m.taken_at_sort>=? AND m.taken_at_sort<? "
        "AND a.state='ACTIVE' ORDER BY m.taken_at_sort,m.asset_id LIMIT ?"
    )
    plan = [str(row["detail"]) for row in connection.execute(
        "EXPLAIN QUERY PLAN " + sql, ("EXIF_ORIGINAL", low, high, 240)
    )]
    assert any("idx_asset_metadata_capture" in item for item in plan)
    assert not any("SCAN asset_metadata" in item for item in plan)


def test_memories_cache_is_bounded_and_revision_invalidates(catalog):
    today = dt.date(2026, 10, 23)
    photo = _asset(catalog, "bounded", dt.datetime(2025, 10, 23))
    cache = _loaded_cache(catalog)
    for year in range(1, MAX_CACHE_ENTRIES + 5):
        cache._remember((today.isoformat(), "day", year, 1, 0, contract.RULES_VERSION,
                         ALGORITHM_VERSION), {"year": year})
    assert cache.cache_size == MAX_CACHE_ENTRIES
    assert cache.card_state(catalog, memory_type="day", now=today)["cards"]["day"][0]["cover_asset_id"] == photo
    with catalog.write() as connection:
        connection.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (photo,))
        connection.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
    assert cache.card_state(catalog, memory_type="day", now=today)["cards"]["day"] == []


def test_memories_populated_year_window_is_bounded_and_reentry_starts_first_page(catalog, monkeypatch):
    today = dt.date(2026, 10, 23)
    for year in range(2000, 2026):
        _asset(catalog, f"bounded-{year}", dt.datetime(year, 10, 23))
    years = []
    original = memories_module._day_candidates
    def count(connection, year, *args, **kwargs):
        years.append(year)
        return original(connection, year, *args, **kwargs)
    monkeypatch.setattr(memories_module, "_day_candidates", count)
    monkeypatch.setattr(memories_module, "_month_candidates", lambda *_a, **_k: pytest.fail("unrequested category"))
    cache = _loaded_cache(catalog)
    first = cache.card_state(catalog, memory_type="day", now=today)
    assert years == list(range(2025, 2015, -1))
    assert first["next_cursor"]
    older = cache.card_state(catalog, memory_type="day", now=today, cursor=first["next_cursor"])
    assert [item["year"] for item in older["cards"]["day"]] == list(range(2015, 2005, -1))
    assert cache.card_state(catalog, memory_type="day", now=today)["cards"] == first["cards"]
    assert years.count(2025) == 1


def test_memories_completed_cache_has_no_wall_clock_expiry_and_lru_protects_cards(catalog):
    cache = _loaded_cache(catalog)
    today = dt.date(2026, 10, 23).isoformat()
    for year in range(2025, 2015, -1):
        for kind in ("day", "month"):
            cache._remember((today, kind, year, 0, 0, contract.RULES_VERSION, ALGORITHM_VERSION), {"year": year})
    for year in range(2025, 2012, -1):
        cache._remember((today, "day", year, 0, 0, 0, 1, ALGORITHM_VERSION), {"assets": []})
    assert cache.cache_size == MAX_CACHE_ENTRIES
    assert all(cache._cached((today, kind, year, 0, 0, contract.RULES_VERSION, ALGORITHM_VERSION)) is not None
               for year in range(2025, 2015, -1) for kind in ("day", "month"))


def test_memories_foreground_reads_do_not_block_other_available_catalog_worker(catalog, monkeypatch):
    _asset(catalog, "concurrent-read", dt.datetime(2025, 10, 23))
    pool = _workers(catalog)
    started, release = threading.Event(), threading.Event()
    def foreground(_worker):
        started.set()
        assert release.wait(3)
    future, _ = pool.submit(foreground, (), {}, projection=False)
    try:
        assert started.wait(2)
        cache = _loaded_cache(catalog)
        work, _ = pool.submit(cache.card_state, (), {"memory_type": "day", "now": dt.date(2026, 10, 23)}, projection=False)
        assert len(work.result(timeout=3)["cards"]["day"]) == 1
    finally:
        release.set()
        future.result(timeout=3)


def test_memories_cancelled_query_does_not_publish_and_reentry_retries(catalog, monkeypatch):
    _asset(catalog, "cancel-inflight", dt.datetime(2025, 10, 23))
    pool = _workers(catalog)
    cache = _loaded_cache(catalog)
    started, release = threading.Event(), threading.Event()
    original = memories_module._day_candidates
    def delayed(connection, year, *args, **kwargs):
        rows = original(connection, year, *args, **kwargs)
        started.set()
        assert release.wait(3)
        return rows
    monkeypatch.setattr(memories_module, "_day_candidates", delayed)
    future, request = pool.submit(cache.card_state, (), {"memory_type": "day", "now": dt.date(2026, 10, 23)}, projection=False)
    try:
        assert started.wait(3)
        request.cancel()
        release.set()
        with pytest.raises(MemoriesCancelled):
            future.result(timeout=3)
        assert cache.cache_size == 0
        result, _ = pool.submit(cache.card_state, (), {"memory_type": "day", "now": dt.date(2026, 10, 23)}, projection=False)
        assert len(result.result(timeout=3)["cards"]["day"]) == 1
    finally:
        release.set()


def test_memories_revision_change_during_snapshot_does_not_pollute_new_cache(catalog, monkeypatch):
    photo = _asset(catalog, "revision-race", dt.datetime(2025, 10, 23))
    pool = _workers(catalog)
    cache = _loaded_cache(catalog)
    started, release = threading.Event(), threading.Event()
    original = memories_module._day_candidates
    calls = 0
    guard = threading.Lock()
    def delayed(connection, year, *args, **kwargs):
        nonlocal calls
        rows = original(connection, year, *args, **kwargs)
        with guard:
            calls += 1
            first = calls == 1
        if first:
            started.set()
            assert release.wait(3)
        return rows
    monkeypatch.setattr(memories_module, "_day_candidates", delayed)
    args = {"memory_type": "day", "now": dt.date(2026, 10, 23)}
    old, _ = pool.submit(cache.card_state, (), args, projection=False)
    try:
        assert started.wait(3)
        with catalog.write() as connection:
            connection.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (photo,))
            connection.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
        new, _ = pool.submit(cache.card_state, (), args, projection=False)
        new_result = new.result(timeout=3)
        assert new_result["cards"]["day"] == []
        release.set()
        old_result = old.result(timeout=3)
        assert old_result["catalog_filter_revision"] != new_result["catalog_filter_revision"]
        latest, _ = pool.submit(cache.card_state, (), args, projection=False)
        assert latest.result(timeout=3)["cards"]["day"] == []
    finally:
        release.set()


def test_memories_shutdown_cancels_catalog_read_and_releases_worker(catalog, monkeypatch):
    _asset(catalog, "shutdown", dt.datetime(2025, 10, 23))
    pool = _workers(catalog)
    cache = _loaded_cache(catalog)
    started = threading.Event()
    def cancellable(_connection, _year, *_args, cancelled=None, **_kwargs):
        started.set()
        assert cancelled is not None and cancelled.wait(3)
        raise MemoriesCancelled()
    monkeypatch.setattr(memories_module, "_day_candidates", cancellable)
    future, _ = pool.submit(cache.card_state, (), {"memory_type": "day", "now": dt.date(2026, 10, 23)}, projection=False)
    assert started.wait(3)
    pool.close()
    with pytest.raises(MemoriesCancelled):
        future.result(timeout=1)
    assert not pool._requests


def test_memories_cache_month_reuse_across_days_and_day_invalidation(catalog, monkeypatch):
    _asset(catalog, "date-reuse", dt.datetime(2025, 10, 23))
    cache = _loaded_cache(catalog)
    today = dt.date(2026, 10, 23)
    counts = {"day": 0, "month": 0}
    for kind in counts:
        original = getattr(memories_module, "_" + kind + "_candidates")
        def wrapped(*args, _kind=kind, _original=original, **kwargs):
            counts[_kind] += 1
            return _original(*args, **kwargs)
        monkeypatch.setattr(memories_module, "_" + kind + "_candidates", wrapped)
    for day in (today, today + dt.timedelta(days=1)):
        for kind in counts:
            cache.card_state(catalog, memory_type=kind, now=day)
    assert counts == {"day": 2, "month": 1}
    cache.card_state(catalog, memory_type="month", now=dt.date(2026, 11, 1))
    assert counts["month"] == 2


def test_memories_cache_persistent_corruption_and_revision_recompute(catalog, monkeypatch):
    today = dt.date(2026, 10, 23)
    _asset(catalog, "corrupt", dt.datetime(2025, 10, 23))
    calls = []
    original = memories_module._day_candidates
    def counted(*args, **kwargs):
        calls.append(args[1])
        return original(*args, **kwargs)
    monkeypatch.setattr(memories_module, "_day_candidates", counted)
    cache = _loaded_cache(catalog)
    cache.card_state(catalog, memory_type="day", now=today)
    _wait_for_cache_write(cache)
    path = catalog.data_root / "cache" / "memories-v1.json"
    path.write_text("{bad", encoding="utf-8")
    cache = _loaded_cache(catalog)
    cache.card_state(catalog, memory_type="day", now=today)
    _wait_for_cache_write(cache)
    with catalog.write() as connection:
        connection.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
    _loaded_cache(catalog).card_state(catalog, memory_type="day", now=today)
    assert calls == [2025, 2025, 2025]


def test_memories_cache_recovers_from_invalid_entry_kind(catalog):
    import json

    today = dt.date(2026, 10, 23)
    photo = _asset(catalog, "invalid-cache-entry", dt.datetime(2025, 10, 23))
    cache = _loaded_cache(catalog)
    cache.card_state(catalog, memory_type="day", now=today)
    _wait_for_cache_write(cache)
    path = catalog.data_root / "cache" / "memories-v1.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["entries"][0]["kind"] = []
    path.write_text(json.dumps(payload), encoding="utf-8")
    restored = _loaded_cache(catalog)
    assert restored.card_state(catalog, memory_type="day", now=today)["cards"]["day"][0]["cover_asset_id"] == photo


def test_memories_atomic_replace_failure_preserves_previous_cache(catalog, monkeypatch):
    today = dt.date(2026, 10, 23)
    _asset(catalog, "atomic-old", dt.datetime(2025, 10, 23))
    cache = _loaded_cache(catalog)
    cache.card_state(catalog, memory_type="day", now=today)
    _wait_for_cache_write(cache)
    path = catalog.data_root / "cache" / "memories-v1.json"
    previous = path.read_bytes()
    def fail(*_args):
        raise OSError("injected replace failure")
    monkeypatch.setattr(memories_module.os, "replace", fail)
    cache.card_state(catalog, memory_type="month", now=today)
    _wait_for_cache_write(cache)
    assert path.read_bytes() == previous
    assert not list(path.parent.glob("memories-v1-*.tmp"))


def test_memories_replaced_database_at_same_path_rejects_cache(tmp_path):
    import os
    import shutil
    today = dt.date(2026, 10, 23)
    root = tmp_path / "original"
    original = Catalog.open(data_root=root)
    with original.write() as conn:
        conn.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES('synthetic','/synthetic','ONLINE')")
    _asset(original, "original", dt.datetime(2025, 10, 23))
    _loaded_cache(original).card_state(original, memory_type="day", now=today)
    target = original.db_path
    original.close()
    other = Catalog.open(data_root=tmp_path / "other")
    staging = target.with_name("replacement-test.db")
    other.close()
    shutil.copyfile(other.db_path, staging)
    os.replace(staging, target)
    reopened = Catalog.open(data_root=root)
    try:
        assert _loaded_cache(reopened).card_state(reopened, memory_type="day", now=today)["cards"]["day"] == []
    finally:
        reopened.close()


def test_memories_frontend_has_no_background_polling_or_false_empty_state():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[2] / "src/photo_search/web/app.js").read_text(encoding="utf-8")
    assert '后台任务繁忙，回忆将在空闲时生成' not in text
    assert '/memories/jobs' not in text
    assert '正在查找更早年份…' in text
    assert '当前批次没有回忆，可以继续查看更早年份' not in text
    assert 'memory.cardController.abort()' in text or 'state.memories.cardController.abort()' in text


def test_memory_timeline_pages_both_directions_and_preserves_eligibility(catalog, monkeypatch):
    from photo_search.api.timeline import timeline_page
    monkeypatch.setattr(memories_module, "_service_day", lambda: dt.date(2026, 2, 28))
    expected = []
    for year in (2025, 2024, 2010):
        for i in range(4):
            expected.append(_asset(catalog, f"timeline-{year}-{i}", dt.datetime(year, 2, 28, 12)))
    _asset(catalog, "timeline-offline", dt.datetime(2025, 2, 28), present=False)
    _asset(catalog, "timeline-mtime", dt.datetime(2025, 2, 28), source="FILE_MTIME")
    _asset(catalog, "timeline-video", dt.datetime(2025, 2, 28), extension="mp4")
    _asset(catalog, "timeline-other-day", dt.datetime(2025, 2, 27))
    expected = [item for year in range(3) for item in reversed(expected[year*4:year*4+4])]
    cursor = None
    actual = []
    anchors = []
    while True:
        page = timeline_page(catalog, memory_type="day", limit=3, cursor=cursor)
        actual.extend(item["asset_id"] for item in page["assets"])
        anchors.extend(item["anchor"] for item in page["assets"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert actual == expected
    back = timeline_page(catalog, memory_type="day", limit=3, before_cursor=anchors[-1])
    assert [item["asset_id"] for item in back["assets"]] == expected[-4:-1]
    reopened = timeline_page(catalog, memory_type="day", limit=3, anchor=anchors[4])
    assert [item["asset_id"] for item in reopened["assets"]] == expected[4:7]
    with pytest.raises(ApiError) as mismatch:
        timeline_page(catalog, memory_type="month", cursor=anchors[4])
    assert mismatch.value.code == "INVALID_CURSOR"
    monkeypatch.setattr(memories_module, "_service_day", lambda: dt.date(2026, 3, 1))
    with pytest.raises(ApiError) as stale_day:
        timeline_page(catalog, memory_type="day", cursor=anchors[4])
    assert stale_day.value.code == "INVALID_CURSOR"


def test_memory_timeline_leap_day_and_month(catalog, monkeypatch):
    from photo_search.api.timeline import timeline_page
    monkeypatch.setattr(memories_module, "_service_day", lambda: dt.date(2028, 2, 29))
    leap = _asset(catalog, "timeline-leap", dt.datetime(2020, 2, 29, 10))
    other = _asset(catalog, "timeline-feb", dt.datetime(2025, 2, 28, 10))
    assert [x["asset_id"] for x in timeline_page(catalog, memory_type="day")["assets"]] == [leap]
    assert [x["asset_id"] for x in timeline_page(catalog, memory_type="month")["assets"]] == [other, leap]


def test_memory_timeline_dense_pagination_revision_and_index(catalog, monkeypatch):
    from photo_search.api.timeline import timeline_page
    monkeypatch.setattr(memories_module, "_service_day", lambda: dt.date(2026, 10, 23))
    ids = [_asset(catalog, f"timeline-dense-{i}", dt.datetime(2025, 10, 23, 12)) for i in range(65)]
    statements = []
    catalog.connection.set_trace_callback(statements.append)
    try:
        first = timeline_page(catalog, memory_type="day", limit=50)
    finally:
        catalog.connection.set_trace_callback(None)
    second = timeline_page(catalog, memory_type="day", limit=50, cursor=first["next_cursor"])
    assert [x["asset_id"] for x in first["assets"] + second["assets"]] == list(reversed(ids))
    assert second["next_cursor"] is None
    indexed = [sql for sql in statements if "FROM asset_metadata AS m JOIN assets" in sql and "taken_at_sort" in sql]
    assert indexed
    for sql in indexed:
        plan = " ".join(str(row["detail"]) for row in catalog.connection.execute("EXPLAIN QUERY PLAN " + sql))
        assert "idx_asset_metadata_capture" in plan
    with catalog.write() as conn:
        conn.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
    with pytest.raises(ApiError) as stale:
        timeline_page(catalog, memory_type="day", cursor=first["next_cursor"])
    assert stale.value.code == "CATALOG_FILTER_REVISION_STALE"


def test_memory_timeline_skips_empty_years_in_bounded_batches(catalog, monkeypatch):
    from photo_search.api.timeline import timeline_page
    monkeypatch.setattr(memories_module, "_service_day", lambda: dt.date(2026, 10, 23))
    newest = _asset(catalog, "batch-new", dt.datetime(2025, 10, 23))
    oldest = _asset(catalog, "batch-old", dt.datetime(1990, 10, 23))
    for year in range(1991, 2025):
        _asset(catalog, f"batch-nonmatching-{year}", dt.datetime(year, 1, 1))
    page = timeline_page(catalog, memory_type="day", limit=1)
    assert [x["asset_id"] for x in page["assets"]] == [newest]
    cursor = page["next_cursor"]
    assert cursor
    empty = 0
    while cursor:
        page = timeline_page(catalog, memory_type="day", limit=1, cursor=cursor)
        cursor = page["next_cursor"]
        if page["assets"]:
            assert page["assets"][0]["asset_id"] == oldest
            old_anchor = page["assets"][0]["anchor"]
            break
        empty += 1
    assert empty >= 1
    cursor = old_anchor
    while cursor:
        page = timeline_page(catalog, memory_type="day", limit=1, before_cursor=cursor)
        cursor = page["previous_cursor"]
        if page["assets"]:
            assert page["assets"][0]["asset_id"] == newest
            break
    else:
        pytest.fail("reverse continuation lost the newer year")


def test_on_demand_memories_query_only_selected_kind_and_page_by_populated_year(catalog, monkeypatch):
    today = dt.date(2026, 10, 23)
    expected = [_asset(catalog, f"year-{year}", dt.datetime(year, 10, 23, 12))
                for year in (2025, 2021, 2010)]
    cache = _loaded_cache(catalog, max_years=2)
    monkeypatch.setattr(memories_module, "_month_candidates", lambda *a, **kw: pytest.fail("unrequested kind"))
    first = cache.card_state(catalog, memory_type="day", now=today)
    assert [card["cover_asset_id"] for card in first["cards"]["day"]] == expected[:2]
    assert first["next_cursor"]
    second = cache.card_state(catalog, memory_type="day", now=today, cursor=first["next_cursor"])
    assert [card["cover_asset_id"] for card in second["cards"]["day"]] == expected[2:]
    assert second["next_cursor"] is None
    with pytest.raises(ApiError):
        cache.card_state(catalog, memory_type="month", now=today, cursor=first["next_cursor"])
    with catalog.write() as connection:
        connection.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
    with pytest.raises(ApiError):
        cache.card_state(catalog, memory_type="day", now=today, cursor=first["next_cursor"])


def test_on_demand_memory_cache_persists_and_invalidates(catalog, monkeypatch):
    today = dt.date(2026, 10, 23)
    asset_id = _asset(catalog, "persisted", dt.datetime(2025, 10, 23, 9))
    cache = _loaded_cache(catalog)
    first = cache.card_state(catalog, memory_type="day", now=today)
    _wait_for_cache_write(cache)
    assert first["cards"]["day"][0]["cover_asset_id"] == asset_id
    real_candidates = memories_module._day_candidates
    monkeypatch.setattr(memories_module, "_day_candidates", lambda *a, **kw: pytest.fail("cache missed"))
    restarted = _loaded_cache(catalog)
    assert restarted.card_state(catalog, memory_type="day", now=today)["cards"] == first["cards"]
    monkeypatch.setattr(memories_module, "_day_candidates", real_candidates)
    with catalog.write() as connection:
        connection.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (asset_id,))
        connection.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
    assert restarted.card_state(catalog, memory_type="day", now=today)["cards"]["day"] == []


def test_on_demand_memory_budget_failure_is_retryable_not_empty(catalog, monkeypatch):
    _asset(catalog, "busy", dt.datetime(2025, 10, 23))
    cache = _loaded_cache(catalog)
    def fail(*args, **kwargs):
        raise MemoriesBudgetExceeded()
    monkeypatch.setattr(memories_module, "_day_candidates", fail)
    with pytest.raises(ApiError) as error:
        cache.card_state(catalog, memory_type="day", now=dt.date(2026, 10, 23))
    assert error.value.status == 503


def test_on_demand_ignores_running_jobs_and_uses_same_qualification_as_timeline(catalog, monkeypatch):
    from photo_search.api.timeline import timeline_page
    today = dt.date(2026, 10, 23)
    monkeypatch.setattr(memories_module, "_service_day", lambda: today)
    valid = _asset(catalog, "common-photo", dt.datetime(2025, 10, 23, 9))
    _asset(catalog, "offline-common", dt.datetime(2025, 10, 23, 10), present=False)
    _asset(catalog, "video-common", dt.datetime(2025, 10, 23, 11), extension="mp4")
    now = catalog.lease_now_ms()
    with catalog.write() as connection:
        for index, kind in enumerate(("scan", "semantic", "face", "ocr")):
            connection.execute("INSERT INTO jobs(subject_type,subject_id,input_revision,task_type,processor_id,state,run_after,lease_expires_at,created_at,updated_at) VALUES('asset',?,'1',?,'test','RUNNING',0,NULL,?,?)", (str(index), kind, now, now))
    cache = _loaded_cache(catalog)
    for kind in ("day", "month"):
        result = cache.card_state(catalog, memory_type=kind, now=today)
        preview = cache.preview_state(catalog, memory_type=kind, year=2025, now=today)
        timeline = timeline_page(catalog, memory_type=kind)
        assert result["cards"][kind][0]["cover_asset_id"] == valid
        assert {item["asset_id"] for item in preview["assets"]} == {item["asset_id"] for item in timeline["assets"]} == {valid}


def test_on_demand_corrupt_cache_and_atomic_write_failure(catalog, monkeypatch):
    today = dt.date(2026, 10, 23)
    _asset(catalog, "atomic", dt.datetime(2025, 10, 23))
    path = catalog.data_root / "cache" / "memories-v1.json"
    cache = _loaded_cache(catalog)
    first = cache.card_state(catalog, memory_type="day", now=today)
    _wait_for_cache_write(cache)
    previous = path.read_bytes()
    def fail_replace(*args):
        raise OSError("injected failure")
    monkeypatch.setattr(memories_module.os, "replace", fail_replace)
    assert _loaded_cache(catalog).card_state(catalog, memory_type="day", now=today)["cards"] == first["cards"]
    assert path.read_bytes() == previous
    assert not list(path.parent.glob("memories-v1-*.tmp"))
    path.write_bytes(b"{broken")
    assert _loaded_cache(catalog).card_state(catalog, memory_type="day", now=today)["cards"] == first["cards"]


def test_on_demand_cancelled_worker_cannot_publish_empty_result(catalog):
    _asset(catalog, "cancel", dt.datetime(2025, 10, 23))
    cancel = threading.Event()
    cancel.set()
    catalog._catalog_cancel_event = cancel
    try:
        with pytest.raises(MemoriesCancelled):
            _loaded_cache(catalog).card_state(catalog, memory_type="day", now=dt.date(2026, 10, 23))
    finally:
        del catalog._catalog_cancel_event


def test_on_demand_cache_date_and_database_identity(catalog, tmp_path, monkeypatch):
    import shutil
    today = dt.date(2026, 10, 23)
    _asset(catalog, "date-cache", dt.datetime(2025, 10, 23))
    cache = _loaded_cache(catalog)
    calls = []
    original = memories_module._day_candidates
    def counted(*args, **kwargs):
        calls.append(args[1])
        return original(*args, **kwargs)
    monkeypatch.setattr(memories_module, "_day_candidates", counted)
    cache.card_state(catalog, memory_type="day", now=today)
    cache.card_state(catalog, memory_type="day", now=today)
    assert calls == [2025]
    cache.card_state(catalog, memory_type="day", now=today + dt.timedelta(days=1))
    assert calls == [2025, 2025]
    _wait_for_cache_write(cache)
    other = Catalog.open(data_root=tmp_path / "other")
    try:
        target = other.data_root / "cache" / "memories-v1.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(catalog.data_root / "cache" / "memories-v1.json", target)
        loaded = _loaded_cache(other)
        with other.read_snapshot() as conn:
            revision = memories_module._revision(conn)
            loaded._prepare(today, revision)
        assert loaded.cache_size == 0
    finally:
        other.close()


def test_memories_reads_during_continuous_wal_writes(catalog, monkeypatch):
    import sqlite3
    photo = _asset(catalog, "concurrent-writes", dt.datetime(2025, 10, 23))
    started, stop = threading.Event(), threading.Event()
    during_query, overlap = threading.Event(), threading.Event()
    writes = []
    errors = []
    def writer():
        connection = sqlite3.connect(str(catalog.db_path), isolation_level=None, timeout=2)
        try:
            while not stop.is_set():
                connection.execute("UPDATE assets SET created_at=created_at+1 WHERE asset_id=?", (photo,))
                writes.append(1)
                if during_query.is_set():
                    overlap.set()
                started.set()
                stop.wait(0.003)
        except Exception as error:
            errors.append(error)
        finally:
            connection.close()
    thread = threading.Thread(target=writer)
    thread.start()
    try:
        assert started.wait(3)
        original = memories_module._day_candidates
        def concurrent_query(*args, **kwargs):
            during_query.set()
            assert overlap.wait(3)
            return original(*args, **kwargs)
        monkeypatch.setattr(memories_module, "_day_candidates", concurrent_query)
        cache = _loaded_cache(catalog)
        pool = _workers(catalog)
        for _ in range(5):
            future, _ = pool.submit(cache.card_state, (), {"memory_type": "day", "now": dt.date(2026, 10, 23)}, projection=False)
            assert future.result(timeout=3)["cards"]["day"][0]["cover_asset_id"] == photo
        assert overlap.is_set()
    finally:
        stop.set()
        thread.join(timeout=3)
    assert not thread.is_alive() and not errors


def test_memories_real_sqlite_exclusive_lock_fails_then_recovers(tmp_path, monkeypatch):
    import sqlite3

    from photo_search.catalog import sqlite_io
    root = tmp_path / "locked"
    owner = Catalog.open(data_root=root)
    path = owner.db_path
    owner.close()
    connection = sqlite3.connect(str(path), isolation_level=None, timeout=1)
    connection.execute("PRAGMA locking_mode=EXCLUSIVE")
    connection.execute("BEGIN EXCLUSIVE")
    connection.execute("UPDATE metadata SET value=value WHERE key='favorites_revision'")
    monkeypatch.setattr(sqlite_io, "BUSY_TIMEOUT_SECONDS", 0.05)
    try:
        reader = sqlite_io.open_readonly(path, immutable=False)
        worker = Catalog(reader, db_path=path, data_root=root)
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                _loaded_cache(worker).card_state(worker, memory_type="day", now=dt.date(2026, 10, 23))
        finally:
            worker.close()
    finally:
        connection.execute("ROLLBACK")
        connection.close()
    reopened = Catalog.open(data_root=root)
    try:
        result = _loaded_cache(reopened).card_state(reopened, memory_type="day", now=dt.date(2026, 10, 23))
        assert result["cards"]["day"] == [] and result["status"] == "COMPLETE"
    finally:
        reopened.close()


def test_view_all_uses_same_photo_scope_as_memory_timeline(catalog, monkeypatch):
    from photo_search.api.timeline import timeline_page, timeline_periods
    today = dt.date(2026, 10, 23)
    monkeypatch.setattr(memories_module, "_service_day", lambda: today)
    valid = _asset(catalog, "all-valid", dt.datetime(2025, 10, 23, 9))
    _asset(catalog, "all-missing", dt.datetime(2025, 10, 23, 10), present=False)
    _asset(catalog, "all-video", dt.datetime(2025, 10, 23, 11), extension="mp4")
    _asset(catalog, "all-other-day", dt.datetime(2025, 10, 24, 10))
    _asset(catalog, "all-untrusted", dt.datetime(2025, 10, 23, 10), source="EXIF_ROOT")
    scope = {"memory_range": True, "capture_from": "2025-10-23", "capture_to_exclusive": "2025-10-24"}
    timeline = timeline_page(catalog, memory_type="day")
    page = timeline_page(catalog, **scope)
    periods = timeline_periods(catalog, **scope)
    preview = _loaded_cache(catalog).preview_state(catalog, memory_type="day", year=2025, now=today)
    for assets in (timeline["assets"], page["assets"], preview["assets"]):
        assert [item["asset_id"] for item in assets] == [valid]
    assert periods["counts"]["effective_total"] == 1
    assert page["scope"]["memory_range"] is True


def test_memories_populated_year_seek_uses_capture_index(catalog):
    plan = catalog.connection.execute(
        "EXPLAIN QUERY PLAN SELECT taken_at_sort FROM asset_metadata INDEXED BY idx_asset_metadata_capture "
        "WHERE time_source=? AND taken_at_sort<? ORDER BY taken_at_sort DESC LIMIT 1",
        ("EXIF_ORIGINAL", contract.civil_key(2026, 1, 1)),
    ).fetchall()
    assert any("SEARCH" in str(row["detail"]) and "idx_asset_metadata_capture" in str(row["detail"]) for row in plan)


def test_memory_range_summary_uses_capture_index_and_budget_failure_is_retryable(catalog, monkeypatch):
    from photo_search.api import timeline
    for i in range(20):
        _asset(catalog, f"summary-{i}", dt.datetime(2025, 10, 23, i % 24))
    scope = {"memory_range": True, "capture_from": "2025-10-23", "capture_to_exclusive": "2025-10-24"}
    statements = []
    catalog.connection.set_trace_callback(statements.append)
    try:
        result = timeline.timeline_periods(catalog, **scope)
    finally:
        catalog.connection.set_trace_callback(None)
    assert result["counts"]["effective_total"] == 20
    sql = next(item for item in statements if "GROUP BY date_rank,period" in item)
    plan = catalog.connection.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
    assert any("SEARCH m USING" in str(row["detail"]) and "idx_asset_metadata_capture" in str(row["detail"]) for row in plan)
    tick = iter([0.0] + [1.0] * 10000)
    with monkeypatch.context() as patch:
        patch.setattr(timeline.time, "perf_counter", lambda: next(tick, 1.0))
        with pytest.raises(ApiError) as error:
            timeline.timeline_periods(catalog, **scope)
    assert error.value.status == 503 and error.value.code == "MEMORIES_QUERY_BUDGET"
    assert timeline.timeline_periods(catalog, **scope)["counts"]["effective_total"] == 20


def test_concurrent_memory_categories_persist_without_overwriting_each_other(catalog, monkeypatch):
    import json
    import time
    photo = _asset(catalog, "concurrent-cache", dt.datetime(2025, 10, 23))
    cache = _loaded_cache(catalog)
    pool = _workers(catalog)
    original_replace = memories_module.os.replace
    active, peak = 0, 0
    guard = threading.Lock()
    def checked_replace(*args):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.01)
            return original_replace(*args)
        finally:
            with guard:
                active -= 1
    monkeypatch.setattr(memories_module.os, "replace", checked_replace)
    today = dt.date(2026, 10, 23)
    jobs = [pool.submit(cache.card_state, (), {"memory_type": kind, "now": today}, projection=False)[0]
            for kind in ("day", "month")]
    assert all(job.result(timeout=3)["cards"][kind][0]["cover_asset_id"] == photo
               for job, kind in zip(jobs, ("day", "month")))
    _wait_for_cache_write(cache)
    assert peak == 1
    data = json.loads((catalog.data_root / "cache" / "memories-v1.json").read_text(encoding="utf-8"))
    assert {entry["kind"] for entry in data["entries"]} == {"day", "month"}
    restarted = _loaded_cache(catalog)
    for kind in ("day", "month"):
        assert restarted.card_state(catalog, memory_type=kind, now=today)["cards"][kind][0]["cover_asset_id"] == photo


def test_memory_budget_never_publishes_or_persists_empty_and_retry_recovers(catalog, monkeypatch):
    photo = _asset(catalog, "budget-preserve", dt.datetime(2025, 10, 23))
    today = dt.date(2026, 10, 23)
    cache = _loaded_cache(catalog)
    path = catalog.data_root / "cache" / "memories-v1.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"{bad")
    original = memories_module._day_candidates
    def fail(*_args, **_kwargs):
        raise MemoriesBudgetExceeded()
    monkeypatch.setattr(memories_module, "_day_candidates", fail)
    with pytest.raises(ApiError) as error:
        cache.card_state(catalog, memory_type="day", now=today)
    assert error.value.status == 503
    assert path.read_bytes() == b"{bad" and cache.cache_size == 0
    monkeypatch.setattr(memories_module, "_day_candidates", original)
    assert cache.card_state(catalog, memory_type="day", now=today)["cards"]["day"][0]["cover_asset_id"] == photo


def test_cache_write_skips_obsolete_snapshot_and_drains_on_close(catalog, monkeypatch):
    import json

    photo = _asset(catalog, "old-snapshot", dt.datetime(2025, 10, 23))
    cache = _loaded_cache(catalog)
    today = dt.date(2026, 10, 23)
    writing, release = threading.Event(), threading.Event()
    fsync = memories_module.os.fsync
    replace = memories_module.os.replace
    published = []

    def slow_first_sync(fd):
        if not writing.is_set():
            writing.set()
            assert release.wait(5)
        fsync(fd)

    def record_replace(source, target):
        published.append(json.loads(source.read_text(encoding="utf-8"))["revision"])
        return replace(source, target)

    monkeypatch.setattr(memories_module.os, "fsync", slow_first_sync)
    monkeypatch.setattr(memories_module.os, "replace", record_replace)
    try:
        before = cache.card_state(catalog, memory_type="day", now=today)
        assert before["cards"]["day"][0]["cover_asset_id"] == photo
        assert writing.wait(2)
        with catalog.write() as conn:
            conn.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (photo,))
            conn.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
        after = cache.card_state(catalog, memory_type="day", now=today)
        assert after["cards"]["day"] == []
        assert after["catalog_filter_revision"] > before["catalog_filter_revision"]
        # Persist a new equivalent cacheable card snapshot for the new revision.
        _asset(catalog, "new-snapshot", dt.datetime(2025, 10, 23))
        with catalog.write() as conn:
            conn.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
        updated = cache.card_state(catalog, memory_type="day", now=today)
        assert updated["cards"]["day"][0]["cover_asset_id"] != photo
        assert not cache.close()
    finally:
        release.set()
    assert cache.close(timeout=3)
    assert [revision[0] for revision in published] == [updated["catalog_filter_revision"]]


def test_failed_preview_does_not_discard_a_completed_cache_write(catalog, monkeypatch):
    import json

    from photo_search.api import queries

    _asset(catalog, "successful-day", dt.datetime(2025, 10, 23))
    cache = _loaded_cache(catalog)
    today = dt.date(2026, 10, 23)
    entered, release = threading.Event(), threading.Event()
    fsync = memories_module.os.fsync

    def delayed_sync(fd):
        entered.set()
        assert release.wait(5)
        fsync(fd)

    def fail_preview(*args):
        raise ValueError("injected preview failure")

    monkeypatch.setattr(memories_module.os, "fsync", delayed_sync)
    monkeypatch.setattr(queries, "location_summaries_by_asset", fail_preview)
    try:
        cache.card_state(catalog, memory_type="day", now=today)
        assert entered.wait(2)
        with pytest.raises(ValueError, match="injected preview failure"):
            cache.preview_state(catalog, memory_type="month", year=2025, now=today)
    finally:
        release.set()
    _wait_for_cache_write(cache)
    path = catalog.data_root / "cache" / "memories-v1.json"
    assert [entry["kind"] for entry in json.loads(path.read_text(encoding="utf-8"))["entries"]] == ["day"]


def test_memory_preview_can_complete_while_other_page_is_reading(catalog, monkeypatch):
    photo = _asset(catalog, "parallel-preview", dt.datetime(2025, 10, 23))
    started, release = threading.Event(), threading.Event()
    original = memories_module._day_candidates
    calls = 0
    guard = threading.Lock()
    def delayed(*args, **kwargs):
        nonlocal calls
        with guard:
            calls += 1
            first = calls == 1
        if first:
            started.set()
            assert release.wait(3)
        return original(*args, **kwargs)
    monkeypatch.setattr(memories_module, "_day_candidates", delayed)
    cache, pool = _loaded_cache(catalog), _workers(catalog)
    today = dt.date(2026, 10, 23)
    page, _ = pool.submit(cache.card_state, (), {"memory_type": "day", "now": today}, projection=False)
    try:
        assert started.wait(3)
        preview, _ = pool.submit(cache.preview_state, (), {"memory_type": "day", "year": 2025, "now": today}, projection=False)
        assert [asset["asset_id"] for asset in preview.result(timeout=3)["assets"]] == [photo]
        release.set()
        assert page.result(timeout=3)["cards"]["day"][0]["cover_asset_id"] == photo
    finally:
        release.set()


def test_memory_cursor_rejects_malformed_json_object(catalog):
    import base64
    import json
    token = base64.urlsafe_b64encode(json.dumps({str(i): i for i in range(8)}).encode()).decode().rstrip("=")
    with pytest.raises(ApiError) as error:
        _loaded_cache(catalog).card_state(catalog, memory_type="day", now=dt.date(2026, 10, 23), cursor=token)
    assert error.value.status == 409 and error.value.code == "MEMORIES_CURSOR_STALE"


@pytest.mark.parametrize("effective", [False, True])
def test_month_and_day_choose_diverse_minutes_favorites_and_refresh_persistent_cache(catalog, effective):
    from photo_search.favorites import set_favorite
    from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state

    today = dt.date(2026, 10, 23)
    morning = dt.datetime(2025, 10, 23, 8)
    burst = {_asset(catalog, f"burst-{i}", morning) for i in range(75)}
    later = [_asset(catalog, f"later-{i}", morning + dt.timedelta(minutes=5 * i)) for i in range(1, 31)]
    star = _asset(catalog, "evening", morning.replace(hour=21))
    if effective:
        with catalog.write() as connection:
            initialize_state(connection, offset_minutes=0)
            while not backfill_batch(connection, now_ms=1)["complete"]:
                pass
    cache = _loaded_cache(catalog)

    def selected(runner, kind):
        card = runner.card_state(catalog, memory_type=kind, now=today)["cards"][kind][0]
        preview = runner.preview_state(catalog, memory_type=kind, year=2025, now=today)
        ids = [item["asset_id"] for item in preview["assets"]]
        assert len(set(ids)) == len(ids) == card["selected_count"] == 24
        assert ids[0] == card["cover_asset_id"]
        assert len(burst.intersection(ids)) <= 1
        assert later[-1] in ids and star in ids
        return ids

    for kind in ("day", "month"):
        assert selected(cache, kind)[0] != star
    set_favorite(catalog, star, favorite=True)
    restarted = _loaded_cache(catalog)
    for kind in ("day", "month"):
        ids = selected(restarted, kind)
        assert ids[0] == star
        assert selected(cache, kind) == ids
    set_favorite(catalog, star, favorite=False)
    assert selected(cache, "month")[0] != star


def test_month_sampling_covers_days_then_fills_slots_with_bounded_candidates(catalog):
    for day in range(1, 32):
        for hour in (7, 12, 18):
            _asset(catalog, f"multi-{day}-{hour}", dt.datetime(2025, 10, day, hour))
    queries = []
    catalog.connection.set_trace_callback(queries.append)
    try:
        rows = memories_module._month_samples(catalog.connection, 2025, 10, None)
    finally:
        catalog.connection.set_trace_callback(None)
    seeks = [sql for sql in queries if sql.startswith("WITH s0")]
    assert 1 <= len(seeks) <= 4 * len(contract.CAPTURE_SOURCES)
    assert len(queries) <= 4 * (1 + len(contract.CAPTURE_SOURCES))
    for sql in seeks:
        plan = catalog.connection.execute("EXPLAIN QUERY PLAN " + sql)
        assert any("SEARCH m USING" in row["detail"] and "idx_asset_metadata_capture" in row["detail"]
                   for row in plan)
    assert len(rows) <= 240
    days = {row["asset_id"]: row["taken_at_sort"] // 86_400_000 for row in rows}
    star = rows[4]["asset_id"]
    chosen = _spread(rows, favorites={star})
    assert chosen[0] == star
    assert len({days[item] for item in chosen}) == 24
    subset = rows[:15]
    assert len(_spread(subset)) == 15
    assert len({days[item] for item in _spread(subset, limit=5)}) == 5


def test_memory_persisted_older_years_and_negative_results_survive_restart(catalog, monkeypatch):
    today = dt.date(2026, 10, 23)
    for year in range(1990, 2015):
        _asset(catalog, f"old-{year}", dt.datetime(year, 10, 22 if year % 2 else 23))

    def read():
        cache, cursor, years = _loaded_cache(catalog), None, []
        while True:
            body = cache.card_state(catalog, memory_type="day", cursor=cursor, now=today)
            years.extend(row["year"] for row in body["cards"]["day"])
            cursor = body["next_cursor"]
            if not cursor:
                _wait_for_cache_write(cache)
                return years

    assert read() == list(range(2014, 1989, -2))
    monkeypatch.setattr(memories_module, "_day_candidates", lambda *a, **kw: pytest.fail("cache missed"))
    assert read() == list(range(2014, 1989, -2))

def test_memory_sampling_between_bursts_and_stars_do_not_displace_time_slots(catalog):
    day = dt.datetime(2025, 10, 23)
    for count in range(40):
        for minute in (360, 539):
            _asset(catalog, f"burst-{count}-{minute}", day + dt.timedelta(minutes=minute))
    stars = {_asset(catalog, f"star-{n}", day + dt.timedelta(minutes=420 + n)) for n in range(30)}
    afternoon = _asset(catalog, "afternoon", day.replace(hour=14))
    evening = _asset(catalog, "evening", day.replace(hour=19))
    rows = _day_candidates(catalog.connection, 2025, 10, 23)
    minutes = {row["taken_at_sort"] // 60_000 % 1440 for row in rows}
    assert {360, 539}.issubset(minutes)
    selected = _spread(rows, favorites=stars)
    assert len(set(selected)) == 24
    assert selected[0] in stars
    assert {afternoon, evening}.issubset(selected)
    assert len(stars.intersection(selected)) == 22
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(MemoriesCancelled):
        memories_module._month_samples(catalog.connection, 2025, 10, cancelled)
