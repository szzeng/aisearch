"""Ordering and summary regression for bounded timeline queries."""

from __future__ import annotations

from datetime import datetime
from time import perf_counter

import pytest

from photo_search.api.errors import ApiError
from photo_search.api.timeline import timeline_page, timeline_periods
from photo_search.places import revision
from photo_search.taken_time.contract import parse_bound


def test_effective_time_backfill_and_indexed_page_on_synthetic_library(api_env, record_property):
    """A paired small-fixture observation, not a production capacity guarantee."""
    from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state

    catalog = api_env.service.catalog
    with catalog.write() as db:
        source = db.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES ('synthetic','synthetic://effective-perf','ONLINE')").lastrowid
        db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES (?,?,1,?,'ACTIVE')",
                       [(i, f'{i:064x}', i) for i in range(1, 2501)])
        db.executemany("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES (?,?,?,?,1,?,'PRESENT')",
                       [(source, f'{i}.jpg', f'{i}.jpg', i, 1_600_000_000_000_000_000 + i * 1_000_000) for i in range(1, 2501)])
        initialize_state(db, offset_minutes=0)
    writes = []
    while True:
        started = perf_counter()
        with catalog.write() as db:
            result = backfill_batch(db, now_ms=1)
        writes.append(perf_counter() - started)
        if result['complete']:
            break
    assert len(writes) == 10
    timings = {}
    for basis in ('capture', 'effective'):
        started = perf_counter()
        page = timeline_page(catalog, time_basis=basis, limit=50)
        timings[basis] = perf_counter() - started
        assert len(page['assets']) == 50
    plan = ' '.join(str(row[3]) for row in catalog.connection.execute(
        "EXPLAIN QUERY PLAN SELECT asset_id FROM asset_effective_times WHERE effective_time_sort>=? ORDER BY effective_time_sort DESC,asset_id DESC LIMIT 50", (1,)))
    assert 'idx_effective_time_sort' in plan
    record_property('fixture_assets', 2500)
    record_property('backfill_max_transaction_ms', round(max(writes) * 1000, 2))
    record_property('capture_page_ms', round(timings['capture'] * 1000, 2))
    record_property('effective_page_ms', round(timings['effective'] * 1000, 2))


def test_paired_effective_map_search_and_memories_synthetic(api_env, record_property):
    """Observe old/new paths on the same synthetic catalog; not a latency guarantee."""
    from photo_search.api import map_api, memories
    from photo_search.taken_time.contract import civil_key
    from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state

    catalog = api_env.service.catalog
    low, high = civil_key(2020, 1, 1), civil_key(2021, 1, 1)
    with catalog.write() as db:
        source = db.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES ('synthetic','synthetic://paired-times','ONLINE')").lastrowid
        db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES (?,?,1,?,'ACTIVE')",
                       [(i, f'{i:064x}', i) for i in range(1, 501)])
        db.executemany("INSERT INTO file_locations(location_id,source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES (?,?,?,?,?,1,?,'PRESENT')",
                       [(i, source, f'{i}.jpg', f'{i}.jpg', i, 1_590_000_000_000_000_000 + i * 1_000_000) for i in range(1, 501)])
        db.executemany("INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) VALUES (?,?,'EXIF_ORIGINAL','HIGH')",
                       [(i, low + i) for i in range(1, 251)])
        db.executemany("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,location_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES (?,?,?,?,1,'VALID','EXIF_GPS','synthetic',?,'{}',30,120,'WGS84',1,1)",
                       [(i, f'geo-{i}', i, f'{i:064x}', 'a' * 64) for i in range(1, 501)])
        initialize_state(db, offset_minutes=0)

    timings = {}
    def measure(name, call):
        started = perf_counter()
        answer = call()
        timings[name] = round((perf_counter() - started) * 1000, 2)
        return answer

    old_map = measure('map_capture_ms', lambda: map_api._map_assets(catalog, order='capture_time_desc', limit=50))
    old_memory = measure('memory_capture_ms', lambda: memories._range_rows(catalog.connection, low, high, 50))
    async def search_once(client, request_id):
        csrf = await api_env.authenticate(client)
        started = perf_counter()
        response = await client.post('/api/v1/search/place-aware', headers=api_env.post_headers(csrf), json={
            'request_id': request_id, 'original_query': '2020年照片', 'page_size': 50,
        })
        timings[request_id] = round((perf_counter() - started) * 1000, 2)
        assert response.status_code == 200, response.text
        return response.json()
    old_search = api_env.scenario(lambda client: search_once(client, 'search_capture_ms'))
    with catalog.write() as db:
        while not backfill_batch(db, now_ms=1)['complete']:
            pass
    new_map = measure('map_effective_ms', lambda: map_api._map_assets(catalog, order='effective_time_desc', limit=50))
    new_memory = measure('memory_effective_ms', lambda: memories._range_rows(catalog.connection, low, high, 50))
    new_search = api_env.scenario(lambda client: search_once(client, 'search_effective_ms'))
    assert len(old_map['assets']) == len(new_map['assets']) == 50
    assert len(old_memory) == len(new_memory) == 50
    assert old_search['total_candidates'] == 250 and new_search['total_candidates'] == 500
    for key, value in timings.items():
        record_property(key, value)
    record_property('fixture_assets', 500)


def test_deep_folder_target_window_and_revision(api_env, record_property):
    catalog = api_env.service.catalog
    with catalog.write() as db:
        source = db.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES ('synthetic','synthetic://folder','ONLINE')").lastrowid
        db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES (?,?,1,?,'ACTIVE')",
                       [(i, f'{i:064x}', i) for i in range(1, 2501)])
        db.executemany("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES (?,?,?,?,1,1,'PRESENT')",
                       [(source, f'deep/one/two/{i}.jpg', f'deep\\one\\two\\{i}.jpg', i) for i in range(1, 2501)])
        db.executemany("INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) VALUES (?,?,'EXIF_ORIGINAL','HIGH')",
                       [(i, parse_bound('2024-01-01') + i) for i in range(1, 2501)])
    scope = dict(kind='source', source_id=source, directory_path='deep/one/two')
    counts = []
    for target in (100, 1500):
        statements = []
        catalog.connection.set_trace_callback(statements.append)
        try:
            page = timeline_page(catalog, **scope, target_asset_id=target, limit=50)
        finally:
            catalog.connection.set_trace_callback(None)
        assert len(page['assets']) == 50
        counts.append(sum(statement.lstrip().upper().startswith('SELECT') for statement in statements))
    assert counts[0] == counts[1]
    page = timeline_page(catalog, **scope, target_asset_id=100, limit=50)
    assert page['target_status'] == 'found'
    assert len(page['assets']) == 50
    assert [item['asset_id'] for item in page['assets']] == list(range(125, 75, -1))
    assert page['previous_cursor'] and page['next_cursor']
    before = timeline_page(catalog, **scope, before_cursor=page['previous_cursor'], limit=50)
    after = timeline_page(catalog, **scope, cursor=page['next_cursor'], limit=50)
    assert before['assets'][-1]['asset_id'] == 126
    assert after['assets'][0]['asset_id'] == 75
    with catalog.write() as db:
        revision.bump_filter_revision(db, cause='TEST_FOLDER_CHANGE', now_ms=1)
    with pytest.raises(ApiError) as error:
        timeline_page(catalog, **scope, cursor=page['next_cursor'], limit=50)
    assert getattr(error.value, 'code', None) == 'CATALOG_FILTER_REVISION_STALE'
    with catalog.write() as db:
        db.execute("UPDATE file_locations SET relative_path='outside/'||asset_id||'.jpg', "
                   "path_key='outside\\'||asset_id||'.jpg' WHERE asset_id % 50 != 0")
    steps = [0]
    def progress():
        steps[0] += 1
        return 0
    catalog.connection.set_progress_handler(progress, 1000)
    try:
        sparse = timeline_page(catalog, **scope, target_asset_id=100, limit=50)
    finally:
        catalog.connection.set_progress_handler(None, 0)
    assert sparse['target_status'] == 'found'
    assert all(item['asset_id'] % 50 == 0 for item in sparse['assets'])
    record_property('sparse_sqlite_progress_callbacks_per_1000_ops', steps[0])


def _seed(catalog):
    moments = [
        int(datetime(2023, 12, 31, 23, 59, 59).timestamp() * 1000),
        int(datetime(2024, 1, 1).timestamp() * 1000),
    ]
    civil = [parse_bound("2023-12-31T23:59:59"), parse_bound("2024-01-01")]
    sources = ["EXIF_ORIGINAL", "EXIF_DIGITIZED", "EXIF_ROOT", "FILE_MTIME", None]
    expected = []
    with catalog.write() as db:
        source = db.execute(
            "INSERT INTO source_roots(display_name,root_path,status) VALUES ('synthetic','synthetic://timeline','ONLINE')"
        ).lastrowid
        for asset_id in range(1, 146):
            category = asset_id % len(sources)
            time_source = sources[category]
            created = moments[asset_id % 2]
            capture = civil[asset_id % 2] if category < 3 else None
            db.execute(
                "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES (?,?,1,?,'ACTIVE')",
                (asset_id, f"{asset_id:064x}", created),
            )
            if asset_id != 145:  # The legacy zero-location photo remains visible.
                suffix = ".mp4" if asset_id == 144 else ".jpg"
                path = f"photo-{asset_id}{suffix}"
                db.execute(
                    "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES (?,?,?,?,1,1,'PRESENT')",
                    (source, path, path, asset_id),
                )
            if time_source:
                db.execute(
                    "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) VALUES (?,?,?,?)",
                    (asset_id, capture, time_source, "MEDIUM" if category < 2 else "LOW"),
                )
            expected.append((asset_id, created, category, capture))
    return expected


def _walk(catalog, **params):
    rows, cursor = [], None
    while True:
        page = timeline_page(catalog, limit=7, cursor=cursor, **params)
        rows.extend(page["assets"])
        cursor = page["next_cursor"]
        if cursor is None:
            return rows


@pytest.mark.parametrize("basis,bucket", [
    ("library", "all"), ("capture", "all"), ("capture", "capture"),
    ("capture", "unknown"), ("capture", "pending"),
])
def test_timeline_tied_keys_paging_and_exact_anchors(api_env, basis, bucket):
    catalog = api_env.service.catalog
    expected = _seed(catalog)
    ranks = {0: 0, 1: 0, 2: 1, 3: 1, 4: 2}
    if bucket != "all":
        target = {"capture": 0, "unknown": 1, "pending": 2}[bucket]
        expected = [row for row in expected if ranks[row[2]] == target]
    expected.sort(key=lambda row: (
        0 if basis == "library" else ranks[row[2]],
        -(row[3] if basis == "capture" and row[2] < 2 else row[1]), -row[0],
    ))
    params = {"time_basis": basis, "bucket": bucket}
    actual = _walk(catalog, **params)
    assert [row["asset_id"] for row in actual] == [row[0] for row in expected]
    assert len({row["asset_id"] for row in actual}) == len(actual)
    # Anchoring at a tied timestamp must include that exact ID, not rewind its ties.
    for position in (3, len(actual) // 2, len(actual) - 1):
        anchored = timeline_page(catalog, anchor=actual[position]["anchor"], limit=7, **params)
        assert [row["asset_id"] for row in anchored["assets"]] == [
            row["asset_id"] for row in actual[position:position + 7]
        ]


@pytest.mark.parametrize("basis", ["library", "capture"])
@pytest.mark.parametrize("month", [None, 12])
def test_timeline_seek_excludes_next_year_boundary(api_env, basis, month):
    catalog = api_env.service.catalog
    _seed(catalog)
    page = timeline_page(catalog, time_basis=basis, seek_year=2023, seek_month=month, limit=60)
    dated = [row for row in page["assets"] if row["date_state"] in ("capture", "library")]
    assert dated
    assert all(row["display_time"].startswith("2023-") for row in dated)


def test_timeline_last_civil_millisecond_in_december_9999(api_env):
    catalog = api_env.service.catalog
    _seed(catalog)
    with catalog.write() as db:
        db.execute("UPDATE asset_metadata SET taken_at_sort=? WHERE asset_id=1",
                   (parse_bound("9999-12-31T23:59:59.999"),))
    page = timeline_page(catalog, bucket="capture", year=9999, month=12,
                         seek_year=9999, seek_month=12)
    assert [row["asset_id"] for row in page["assets"]] == [1]
    assert page["assets"][0]["display_time"] == "9999-12-31T23:59:59.999"
    assert timeline_periods(catalog, year=9999)["months"] == [{"month": 12, "count": 1}]


@pytest.mark.parametrize("basis", ["capture", "library"])
def test_seek_date_nearest_has_position_and_both_directions(api_env, basis):
    catalog = api_env.service.catalog
    _seed(catalog)
    kwargs = {"time_basis": basis, "bucket": "capture" if basis == "capture" else "all"}
    all_rows = _walk(catalog, **kwargs)
    for wanted in ("1960-01-01", "2023-12-31", "2024-01-01", "9999-12-31"):
        page = timeline_page(catalog, seek_date=wanted, limit=7, **kwargs)
        assert page["target_status"] == "found"
        target = next(row for row in page["assets"] if row["asset_id"] == page["seek_asset_id"])
        dates = {row["display_time"][:10] for row in all_rows}
        from datetime import date
        nearest = min(abs((date.fromisoformat(day) - date.fromisoformat(wanted)).days) for day in dates)
        assert abs((date.fromisoformat(target["display_time"][:10]) - date.fromisoformat(wanted)).days) == nearest
        first = next(i for i, row in enumerate(all_rows) if row["asset_id"] == page["assets"][0]["asset_id"])
        last = first + len(page["assets"])
        assert [row["asset_id"] for row in page["assets"]] == [row["asset_id"] for row in all_rows[first:last]]
        if first:
            assert page["previous_cursor"]
            before = timeline_page(catalog, before_cursor=page["previous_cursor"], limit=7, **kwargs)
            assert [row["asset_id"] for row in before["assets"]] == [row["asset_id"] for row in all_rows[max(0, first-7):first]]
        if last < len(all_rows):
            assert page["next_cursor"]
            after = timeline_page(catalog, cursor=page["next_cursor"], limit=7, **kwargs)
            assert [row["asset_id"] for row in after["assets"]] == [row["asset_id"] for row in all_rows[last:last+7]]


@pytest.mark.parametrize("value", ["2022-02-29", "20220101", "2022-1-01", "0000-01-01"])
def test_seek_date_invalid(api_env, value):
    with pytest.raises(ApiError):
        timeline_page(api_env.service.catalog, seek_date=value)


def test_seek_date_unknown_scope_is_rejected(api_env):
    with pytest.raises(ApiError):
        timeline_page(api_env.service.catalog, bucket="unknown", seek_date="2023-01-01")


def test_seek_library_pre_epoch_date_uses_local_calendar_on_windows(api_env):
    catalog = api_env.service.catalog
    _seed(catalog)
    with catalog.write() as db:
        db.execute("UPDATE assets SET created_at=? WHERE asset_id=1", (-315_532_800_000,))
    actual_day = catalog.connection.execute("SELECT date(? / 1000.0, 'unixepoch', 'localtime')", (-315_532_800_000,)).fetchone()[0]
    page = timeline_page(catalog, time_basis="library", seek_date=actual_day, limit=1)
    assert page["seek_asset_id"] == 1
    assert page["assets"][0]["display_time"][:10] == actual_day


@pytest.mark.parametrize("basis", ["capture", "library", "effective"])
def test_navigation_range_matches_scope_and_ignores_unknown(api_env, basis):
    catalog = api_env.service.catalog
    _seed(catalog)
    if basis == "effective":
        from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state
        with catalog.write() as db:
            initialize_state(db, offset_minutes=0)
            while not backfill_batch(db, now_ms=1)["complete"]:
                pass
    source = catalog.connection.execute("SELECT source_id FROM source_roots WHERE root_path='synthetic://timeline'").fetchone()[0]
    params = {"time_basis": basis, "kind": "source", "source_id": source}
    rows = _walk(catalog, **params)
    dates = [row["display_time"][:10] for row in rows if row["display_time"]]
    result = timeline_page(catalog, navigation_range=True, **params)
    assert result["earliest"] == min(dates)
    assert result["latest"] == max(dates)
    assert result["scope"]["source_id"] == source
    assert result["catalog_filter_revision"] == timeline_page(catalog, **params)["catalog_filter_revision"]


def _published_timeline(catalog):
    from photo_search.taken_time.effective_catalog import (
        backfill_batch,
        initialize_state,
        video_migration_batch,
    )

    _seed(catalog)
    with catalog.write() as db:
        initialize_state(db, offset_minutes=0)
        while not backfill_batch(db, now_ms=1)["complete"]:
            pass
        while not video_migration_batch(db, now_ms=1)["complete"]:
            pass


def test_effective_homepage_actual_query_uses_time_index(api_env):
    catalog = api_env.service.catalog
    _published_timeline(catalog)
    sql = []
    catalog.connection.set_trace_callback(sql.append)
    try:
        page = timeline_page(catalog, time_basis="effective", limit=7)
    finally:
        catalog.connection.set_trace_callback(None)
    assert len(page["assets"]) == 7
    query = next(q for q in sql if "ORDER BY e.effective_time_sort DESC" in q)
    plan = " ".join(row[3] for row in catalog.connection.execute("EXPLAIN QUERY PLAN " + query))
    assert "idx_effective_time_sort" in plan and "TEMP B-TREE" not in plan
    assert not any("GROUP BY" in q for q in sql)


@pytest.mark.parametrize("navigation_first", [False, True])
def test_effective_periods_share_one_summary_and_bound_date_rank(api_env, navigation_first):
    catalog = api_env.service.catalog
    _published_timeline(catalog)
    params = dict(time_basis="effective")
    expected = [row["asset_id"] for row in _walk(catalog, **params) if row["display_time"]]
    sql = []
    catalog.connection.set_trace_callback(sql.append)
    try:
        if navigation_first:
            timeline_page(catalog, navigation_range=True, position_summary=True, **params)
        periods = timeline_periods(catalog, **params)
        selected = timeline_periods(catalog, year=2023, **params)
        nav = timeline_page(catalog, navigation_range=True, position_summary=True, **params)
        located = timeline_page(catalog, seek_date="2023-12-31", position_metadata=True, limit=7, **params)
    finally:
        catalog.connection.set_trace_callback(None)
    assert nav["position_total"] == located["position_total"] == len(expected)
    assert located["position_start"] == expected.index(located["assets"][0]["asset_id"])
    assert periods["counts"] == selected["counts"]
    assert sum(item["count"] for item in periods["years"]) == len(expected)
    assert selected["months"] == [{"month": 12, "count": expected_count["count"]}
                                  for expected_count in periods["years"] if expected_count["year"] == 2023]
    assert sum("GROUP BY" in q and "asset_effective_times" in q for q in sql) == 1
    counts = [q for q in sql if q.startswith("SELECT count(*)") and "asset_effective_times" in q]
    assert len(counts) == 1 and "e.effective_time_sort<" in counts[0]


def test_calendar_boundaries_filters_and_revision(api_env):
    from photo_search.taken_time.contract import MAX_SORT_KEY

    catalog = api_env.service.catalog
    _published_timeline(catalog)
    with catalog.write() as db:
        db.execute("UPDATE asset_effective_times SET effective_time_sort=NULL,effective_time_source='UNKNOWN'")
        db.executemany("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source=? WHERE asset_id=?",
                       [(0, "CAPTURE", 1), (MAX_SORT_KEY, "CAPTURE", 2),
                        (parse_bound("2024-03-01") - 1, "FILE_CREATION", 3),
                        (parse_bound("2024-03-01"), "FILE_MTIME", 4),
                        (parse_bound("2024-03-01"), "CAPTURE", 5)])
    def periods(**kwargs):
        return timeline_periods(catalog, time_basis="effective", **kwargs)

    cold = periods(year=2024)
    full = periods()
    assert cold == periods(year=2024)
    assert cold["months"] == [{"month": 3, "count": 2}, {"month": 2, "count": 1}]
    assert full["counts"] == {"effective_total": 145, "trusted": 3, "estimated": 2, "unknown": 112, "pending": 28}
    assert periods(effective_from="2024-03-01")["counts"]["effective_total"] == 3
    assert periods(kind="source", source_id=1)["counts"]["effective_total"] == 144
    assert periods(media_type="video")["counts"]["effective_total"] == 1
    assert periods() == full
    params = dict(time_basis="effective", position_metadata=True, limit=1)
    for index, asset in enumerate([2, 5, 4, 3, 1]):
        page = timeline_page(catalog, target_asset_id=asset, **params)
        assert page["position_total"] == 5 and page["position_start"] == index
        assert page["assets"][0]["asset_id"] == asset
    with catalog.write() as db:
        db.execute("UPDATE asset_effective_times SET effective_time_sort=1,effective_time_source='CAPTURE' WHERE asset_id=6")
        revision.bump_filter_revision(db, cause="test-calendar", now_ms=2, all_assets=True)
    assert periods()["counts"]["trusted"] == 4
    assert timeline_page(catalog, seek_date="0001-01-01", **params)["position_total"] == 6


@pytest.mark.parametrize("cancel", [None, "builder", "waiter"])
def test_calendar_worker_coalescing_and_cancel_recovery(api_env, monkeypatch, cancel):
    import asyncio
    import threading
    from concurrent.futures import CancelledError

    from photo_search.api.catalog_reads import MapCountCache, run_catalog_read

    catalog = api_env.service.catalog
    _published_timeline(catalog)
    entered, second, release = threading.Event(), threading.Event(), threading.Event()
    builds = []
    original = MapCountCache.calendar_rows

    def observed(self, key, build, cancelled):
        def controlled():
            builds.append(key)
            if len(builds) == 1:
                # Observe the actual wait, not just arrival at the worker.
                ready = self._building[key]
                original_wait = ready.wait

                def waiting(timeout):
                    second.set()
                    return original_wait(timeout)

                monkeypatch.setattr(ready, "wait", waiting)
                entered.set()
                assert release.wait(5)
            if cancelled.is_set():
                raise CancelledError()
            return build()
        return original(self, key, controlled, cancelled)

    monkeypatch.setattr(MapCountCache, "calendar_rows", observed)

    async def run():
        first = asyncio.create_task(run_catalog_read(catalog, timeline_periods, time_basis="effective"))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            other = asyncio.create_task(run_catalog_read(catalog, timeline_page, time_basis="effective",
                                                        navigation_range=True, position_summary=True))
            assert await asyncio.to_thread(second.wait, 3)
            if cancel:
                task = first if cancel == "builder" else other
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                if cancel == "waiter":
                    # The second worker must be reusable while the first is still held.
                    assert await asyncio.wait_for(run_catalog_read(catalog, lambda _: True), 2)
        finally:
            release.set()
        if cancel != "builder":
            assert (await first)["counts"]["effective_total"] == 145
        if cancel != "waiter":
            assert (await other)["position_total"] > 0
        again = await run_catalog_read(catalog, timeline_periods, time_basis="effective")
        assert again["counts"]["effective_total"] == 145

    asyncio.run(run())
    assert len(builds) == (2 if cancel == "builder" else 1)


def test_effective_position_navigation_matches_complete_keyset_walk(api_env):
    catalog = api_env.service.catalog
    _published_timeline(catalog)
    params = {"time_basis": "effective"}
    expected = [row for row in _walk(catalog, **params) if row["display_time"]]
    summary = timeline_page(catalog, navigation_range=True, position_summary=True, **params)
    assert summary["position_total"] == len(expected)
    assert sum(month["count"] for month in summary["position_months"]) == len(expected)
    for position in range(len(expected)):
        page = timeline_page(catalog, seek_position=position, position_revision=summary["position_revision"],
                             position_read_version=summary["read_version"], limit=7, **params)
        assert page["seek_asset_id"] == expected[position]["asset_id"]
        assert page["position_total"] == len(expected)
        first = next(i for i, row in enumerate(expected) if row["asset_id"] == page["assets"][0]["asset_id"])
        assert page["position_start"] == first
    with pytest.raises(ApiError):
        timeline_page(catalog, seek_position=0, position_revision=str(int(summary["position_revision"]) + 1),
                      position_read_version=summary["read_version"], **params)
    with pytest.raises(ApiError):
        timeline_page(catalog, seek_position=len(expected), position_revision=summary["position_revision"],
                      position_read_version=summary["read_version"], **params)
    # Cached month/day counts cannot survive a committed membership/time revision.
    from photo_search.taken_time.contract import civil_key
    with catalog.write() as db:
        db.execute("UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?",
                   (civil_key(1980, 1, 1), expected[0]["asset_id"]))
        revision.bump_filter_revision(db, cause="test-position", now_ms=2, all_assets=True)
    with pytest.raises(ApiError):
        timeline_page(catalog, seek_position=0, position_revision=summary["position_revision"],
                      position_read_version=summary["read_version"], **params)
    updated = timeline_page(catalog, navigation_range=True, position_summary=True, **params)
    actual = [row for row in _walk(catalog, **params) if row["display_time"]]
    last = timeline_page(catalog, seek_position=len(actual) - 1, position_revision=updated["position_revision"],
                         position_read_version=updated["read_version"], **params)
    assert last["seek_asset_id"] == actual[-1]["asset_id"]


def test_position_navigation_falls_back_during_video_migration(api_env):
    from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state
    catalog = api_env.service.catalog
    _seed(catalog)
    with catalog.write() as db:
        initialize_state(db, offset_minutes=0)
        while not backfill_batch(db, now_ms=1)["complete"]:
            pass
    summary = timeline_page(catalog, time_basis="effective", navigation_range=True, position_summary=True)
    assert "position_total" not in summary
    with pytest.raises(ApiError) as caught:
        timeline_page(catalog, time_basis="effective", seek_position=0,
                      position_revision=str(summary["catalog_filter_revision"]),
                      position_read_version=summary["read_version"])
    assert caught.value.code == "POSITION_UNSUPPORTED"


def test_library_position_navigation_matches_paging_including_pre_epoch(api_env):
    catalog = api_env.service.catalog
    _seed(catalog)
    with catalog.write() as db:
        db.execute("UPDATE assets SET created_at=? WHERE asset_id=1", (-315_532_800_000,))
    params = {"time_basis": "library"}
    expected = _walk(catalog, **params)
    summary = timeline_page(catalog, navigation_range=True, position_summary=True, **params)
    assert summary["position_total"] == len(expected)
    for index in (0, 1, 70, len(expected) - 2, len(expected) - 1):
        page = timeline_page(catalog, seek_position=index, position_revision=summary["position_revision"],
                             position_read_version=summary["read_version"], limit=7, **params)
        assert page["seek_asset_id"] == expected[index]["asset_id"]
        start = next(i for i, row in enumerate(expected) if row["asset_id"] == page["assets"][0]["asset_id"])
        assert page["position_start"] == start
        if page["previous_cursor"]:
            previous = timeline_page(catalog, before_cursor=page["previous_cursor"], limit=7, **params)
            assert [r["asset_id"] for r in previous["assets"]] == [r["asset_id"] for r in expected[max(0, start - 7):start]]


def test_library_position_sparse_and_uneven_times(api_env):
    catalog = api_env.service.catalog
    _seed(catalog)
    with catalog.write() as db:
        db.executemany("UPDATE assets SET created_at=? WHERE asset_id=?",
                       ((1_000_000_000_000 + ((i * i * 37) % 4000) * 3600_000 + (i % 3), i)
                        for i in range(1, 146)))
    params = {"time_basis": "library"}
    expected = _walk(catalog, **params)
    summary = timeline_page(catalog, navigation_range=True, position_summary=True, **params)
    for index in range(0, len(expected), 5):
        page = timeline_page(catalog, seek_position=index, position_revision=summary["position_revision"],
                             position_read_version=summary["read_version"], limit=7, **params)
        assert page["seek_asset_id"] == expected[index]["asset_id"]


@pytest.mark.parametrize("bucket", ["all", "capture"])
def test_capture_position_navigation_matches_keyset_order(api_env, bucket):
    from photo_search.taken_time.contract import civil_key
    catalog = api_env.service.catalog
    _seed(catalog)
    with catalog.write() as db:
        db.execute("INSERT INTO asset_video_metadata(asset_id,input_revision,probe_status,capture_time_raw,capture_time_sort,time_source,time_confidence,timezone_offset,geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,processor_id,updated_at) VALUES(144,?,'READY','2024-01-01T12:00:00+08:00',?,'VIDEO_CONTAINER','HIGH',480,'ABSENT','ABSENT',?,'fact',1,'test',1)",
                   (f"{144:064x}", civil_key(2024, 1, 1, 12), "b" * 64))
    source = catalog.connection.execute("SELECT source_id FROM source_roots WHERE root_path='synthetic://timeline'").fetchone()[0]
    params = {"time_basis": "capture", "bucket": bucket, "kind": "source", "source_id": source}
    expected = [row for row in _walk(catalog, **params) if row["date_state"] == "capture"]
    summary = timeline_page(catalog, navigation_range=True, position_summary=True, **params)
    assert summary["position_total"] == len(expected)
    assert 144 in [row["asset_id"] for row in expected]
    for index in (0, len(expected) // 2, len(expected) - 1):
        page = timeline_page(catalog, seek_position=index, position_revision=summary["position_revision"],
                             position_read_version=summary["read_version"], limit=7, **params)
        assert page["seek_asset_id"] == expected[index]["asset_id"]
        start = next(i for i, row in enumerate(expected) if row["asset_id"] == page["assets"][0]["asset_id"])
        assert page["position_start"] == start
    filtered = {**params, "capture_from": "2024-01-01", "capture_to_exclusive": "2024-01-02"}
    filtered_expected = [row for row in _walk(catalog, **filtered) if row["date_state"] == "capture"]
    filtered_summary = timeline_page(catalog, navigation_range=True, position_summary=True, **filtered)
    assert filtered_summary["position_total"] == len(filtered_expected)
    filtered_page = timeline_page(catalog, seek_position=len(filtered_expected) - 1,
                                  position_revision=filtered_summary["position_revision"],
                                  position_read_version=filtered_summary["read_version"], **filtered)
    assert filtered_page["seek_asset_id"] == filtered_expected[-1]["asset_id"]
    with pytest.raises(ApiError):
        timeline_page(catalog, seek_position=0, position_revision=summary["position_revision"],
                      position_read_version=summary["read_version"], **filtered)


def test_seek_effective_scope_and_unknown_date(api_env):
    from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state
    catalog = api_env.service.catalog
    _seed(catalog)
    with catalog.write() as db:
        initialize_state(db, offset_minutes=0)
        while not backfill_batch(db, now_ms=1)["complete"]:
            pass
    source = catalog.connection.execute("SELECT source_id FROM source_roots WHERE root_path='synthetic://timeline'").fetchone()[0]
    kwargs = {"kind": "source", "source_id": source, "time_basis": "effective"}
    page = timeline_page(catalog, seek_date="1960-01-01", limit=7, **kwargs)
    assert page["target_status"] == "found"
    assert any(row["asset_id"] == page["seek_asset_id"] and row["display_time"] for row in page["assets"])
    scoped = _walk(catalog, **kwargs)
    assert page["seek_asset_id"] in {row["asset_id"] for row in scoped}
    with pytest.raises(ApiError):
        timeline_page(catalog, seek_date="2020-01-01", anchor=page["assets"][0]["anchor"], **kwargs)


def test_capture_source_merge_orders_civil_time_without_offset_conversion(api_env):
    catalog = api_env.service.catalog
    _seed(catalog)
    civil = parse_bound("2030-01-01T00:00:00")
    with catalog.write() as db:
        db.execute("UPDATE asset_metadata SET taken_at_sort=?,timezone_offset=-720 WHERE asset_id=5",
                   (civil,))
        db.execute("UPDATE asset_metadata SET taken_at_sort=?,timezone_offset=840 WHERE asset_id=6",
                   (civil,))
    page = timeline_page(catalog, limit=2)
    assert [row["asset_id"] for row in page["assets"]] == [6, 5]
    assert [row["display_time"] for row in page["assets"]] == [
        "2030-01-01T00:00:00.000+14:00", "2030-01-01T00:00:00.000-12:00",
    ]
    assert timeline_periods(catalog)["years"][0] == {"year": 2030, "count": 2}


def test_timeline_one_scan_summaries_preserve_global_counts_and_selected_months(api_env):
    catalog = api_env.service.catalog
    expected = _seed(catalog)
    counts = {"effective_total": len(expected), "trusted": sum(row[2] < 2 for row in expected),
              "unknown": sum(row[2] in (2, 3) for row in expected),
              "pending": sum(row[2] == 4 for row in expected)}
    for basis in ("library", "capture"):
        eligible = [row for row in expected if basis == "library" or row[2] < 2]
        summary = timeline_periods(catalog, time_basis=basis)
        assert summary["counts"] == counts
        assert summary["years"] == [
            {"year": 2024, "count": sum(row[0] % 2 == 1 for row in eligible)},
            {"year": 2023, "count": sum(row[0] % 2 == 0 for row in eligible)},
        ]
        months = timeline_periods(catalog, time_basis=basis, year=2023)
        assert months["counts"] == counts
        assert months["months"] == [{"month": 12, "count": sum(row[0] % 2 == 0 for row in eligible)}]
        assert timeline_periods(catalog, time_basis=basis, year=2020)["months"] == []
    with catalog.write() as db:
        db.execute("UPDATE metadata SET value='999' WHERE key='taken_time_rules_version'")
    summary = timeline_periods(catalog)
    assert summary["counts"] == {"effective_total": len(expected), "trusted": 0,
                                 "unknown": 0, "pending": len(expected)}
    assert summary["years"] == []
    assert len(_walk(catalog)) == len(expected)


@pytest.mark.parametrize("route", ["assets", "periods"])
def test_timeline_worker_preserves_http_scope_errors(api_env, route):
    async def scenario(client):
        await api_env.authenticate(client)
        invalid = await client.get(f"/api/v1/timeline/{route}", params={"kind": "invalid"})
        assert invalid.status_code == 422
        assert invalid.json()["code"] == "VALIDATION_ERROR"
        assert invalid.json()["details"]["field"] == "kind"
        missing = await client.get(f"/api/v1/timeline/{route}",
                                   params={"kind": "source", "source_id": 999999})
        assert missing.status_code == 404
        assert missing.json()["code"] == "SOURCE_NOT_FOUND"
        # A structured failure must close its snapshot/reader and free the slot.
        valid = await client.get(f"/api/v1/timeline/{route}")
        assert valid.status_code == 200

    api_env.scenario(scenario)


def test_timeline_worker_preserves_stale_cursor_and_reposition_anchor(api_env):
    catalog = api_env.service.catalog
    _seed(catalog)

    async def scenario(client):
        await api_env.authenticate(client)
        first = await client.get("/api/v1/timeline/assets", params={"limit": 7})
        assert first.status_code == 200
        body = first.json()
        anchor = body["assets"][3]
        with catalog.write() as db:
            changed = revision.bump_filter_revision(db, cause="TEST_WORKER_STALE", now_ms=1)
        stale = await client.get("/api/v1/timeline/assets",
                                 params={"cursor": body["next_cursor"], "limit": 7})
        assert stale.status_code == 409
        assert stale.json()["code"] == "CATALOG_FILTER_REVISION_STALE"
        assert stale.json()["details"]["current_catalog_filter_revision"] == changed
        positioned = await client.get("/api/v1/timeline/assets",
                                      params={"anchor": anchor["anchor"], "limit": 7})
        assert positioned.status_code == 200
        assert positioned.json()["assets"][0]["asset_id"] == anchor["asset_id"]
        assert positioned.json()["catalog_filter_revision"] == changed

    api_env.scenario(scenario)

@pytest.mark.parametrize("basis", ["capture", "library"])
def test_reverse_timeline_walk_matches_forward_over_multiple_pages(api_env, basis):
    catalog = api_env.service.catalog
    _seed(catalog)
    with catalog.write() as db:
        for asset_id in range(146, 176):
            db.execute(
                "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES (?,?,1,?,'ACTIVE')",
                (asset_id, f"{asset_id:064x}", 1700000000000),
            )
    forward = _walk(catalog, time_basis=basis)
    assert len(forward) > 150
    cursor = forward[-1]["anchor"]
    backwards = [forward[-1]]
    while cursor:
        page = timeline_page(catalog, time_basis=basis, before_cursor=cursor, limit=13)
        backwards = page["assets"] + backwards
        cursor = page["previous_cursor"]
    assert [row["asset_id"] for row in backwards] == [row["asset_id"] for row in forward]


def test_reverse_cursor_rejects_stale_and_conflicting_parameters(api_env):
    catalog = api_env.service.catalog
    _seed(catalog)
    page = timeline_page(catalog, limit=2)
    token = page["assets"][-1]["anchor"]
    from photo_search.api.errors import ApiError
    with pytest.raises(ApiError):
        timeline_page(catalog, before_cursor="")
    for params in ({"cursor": token}, {"anchor": token}, {"seek_month": 1}, {"seek_year": 2023}):
        with pytest.raises(ApiError):
            timeline_page(catalog, before_cursor=token, **params)
    with pytest.raises(ApiError):
        timeline_page(catalog, before_cursor=token, time_basis="library")
    with catalog.write() as db:
        revision.bump_filter_revision(db, cause="TEST_REVERSE_STALE", now_ms=1)
    with pytest.raises(ApiError):
        timeline_page(catalog, before_cursor=token)
