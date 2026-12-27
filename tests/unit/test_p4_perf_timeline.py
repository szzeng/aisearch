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
