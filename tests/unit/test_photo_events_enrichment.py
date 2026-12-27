import json

from photo_search.api.photo_events_accumulator import add_rows, finish, initial_state
from photo_search.api.photo_events_enrichment import covers
from photo_search.api.photo_events_rules import DAY_MS
from unit.test_photo_events_service import catalog as event_catalog  # noqa: F401


def test_representatives_cover_three_days_even_when_final_day_is_dense():
    rows = [(day * 10000 + i + 1, day * DAY_MS + (12 * 60 + i % 60) * 60000,
             0., float(day - 100)) for day, count in ((100, 20), (101, 20), (102, 1000)) for i in range(count)]
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    by_id = {row[0]: row[1] for row in rows}
    outputs = []
    for batch in (1, 400, 2000):
        state = initial_state()
        for offset in range(0, len(rows), batch):
            add_rows(state, tuple(rows[offset:offset + batch]))
            state = json.loads(json.dumps(state))
        finish(state)
        event = next(item for item in state['events'] if item['kind'] == 'travel')
        assert (event['count'], event['start'], event['end']) == (1040, rows[-1][1], rows[0][1] + 1)
        assert len(event['preview']) <= 24 and len(set(event['preview'])) == len(event['preview'])
        assert {by_id[item] // DAY_MS for item in event['preview']} == {100, 101, 102}
        assert [by_id[item] // DAY_MS for item in event['location_preview']] == [100, 101, 102]
        outputs.append(event)
    assert outputs[0] == outputs[1] == outputs[2]


def test_fourteen_days_are_represented_within_budget():
    rows = [(day * 100 + i + 1, day * DAY_MS + (720 + i % 30) * 60000, 0., float(day - 100))
            for day in range(100, 114) for i in range(20)]
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    by_id = {row[0]: row[1] for row in rows}
    state = initial_state()
    add_rows(state, tuple(rows))
    finish(state)
    event = next(item for item in state['events'] if item['kind'] == 'travel')
    assert event['count'] == 280 and len(event['preview']) <= 24
    assert {by_id[item] // DAY_MS for item in event['preview']} == set(range(100, 114))


def test_cover_favorites_are_batched_and_not_persisted(event_catalog):  # noqa: F811
    catalog = event_catalog
    with catalog.write() as db:
        db.execute('INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(?,1)', (3,))
    events = [{'preview': [1, 2, 3, 4, 5]}, {'preview': [10, 11, 12]}]
    trace = []
    catalog.connection.set_trace_callback(trace.append)
    try:
        covers(catalog.connection, events)
    finally:
        catalog.connection.set_trace_callback(None)
    assert events[0]['cover_asset_id'] == 3 and events[1]['cover_asset_id'] == 10
    assert len([line for line in trace if line.startswith('SELECT')]) == 1


def test_v6_rejects_old_binding_and_dense_cache_remains_under_limit(tmp_path):
    import datetime as dt
    import random

    from photo_search.api.photo_events import _new_state
    from photo_search.api.photo_events_cache import MAX_CACHE_BYTES, EventCacheFile

    cache = EventCacheFile(tmp_path)
    assert cache.save({'version': 'photo-events-v5'}, {'old': True})
    assert cache.load({'version': 'photo-events-v6'}) is None
    state = _new_state(dt.date.today())
    low = state['low']
    rng = random.Random(7)
    for i in range(3200):
        ids = rng.sample(range(1, 300001), 24)
        state['accumulator']['events'].append({'kind': 'travel', 'start': low + 2 * i,
            'end': low + 2 * i + 1, 'count': 24, 'preview': ids, 'location_preview': ids[:3]})
    assert cache.save({'version': 'photo-events-v6'}, state)
    assert cache.path.stat().st_size <= MAX_CACHE_BYTES
    assert cache.load({'version': 'photo-events-v6'}) == state


def test_dense_last_bucket_does_not_exhaust_per_day_time_coverage():
    rows = []
    for day in (100, 101):
        for bucket in range(72, 97):
            for index in range(30 if bucket == 96 else 1):
                asset_id = day * 10000 + bucket * 100 + index + 1
                rows.append((asset_id, day * DAY_MS + bucket * 600000, 0., float(day - 100)))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    by_id = {row[0]: row[1] for row in rows}
    state = initial_state()
    add_rows(state, tuple(rows))
    finish(state)
    event = next(item for item in state['events'] if item['kind'] == 'travel')
    for day in (100, 101):
        buckets = {(by_id[asset] % DAY_MS) // 600000 for asset in event['preview'] if by_id[asset] // DAY_MS == day}
        assert len(buckets) >= 8
        assert 72 in buckets and 96 in buckets


def test_cross_midnight_location_prefers_real_gps_samples_after_restart():
    rows = []
    for block, (day, minute) in enumerate(((100, 23 * 60 + 40), (101, 0), (101, 20))):
        for index in range(7):
            asset_id = block * 7 + index + 1
            rows.append((asset_id, day * DAY_MS + minute * 60000,
                         None if index == 6 else 0., None if index == 6 else (day - 100) * .01))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    state = initial_state()
    add_rows(state, tuple(rows[:10]))
    state = json.loads(json.dumps(state))
    add_rows(state, tuple(rows[10:]))
    finish(state)
    event = next(item for item in state['events'] if item['kind'] == 'multiday')
    known = {asset_id: (key, lat) for asset_id, key, lat, _ in rows}
    assert event['count'] == 21 and len(event['preview']) <= 24
    assert len(event['location_preview']) == 2
    assert all(known[asset][1] is not None and asset in event['preview'] for asset in event['location_preview'])
    assert [known[asset][0] // DAY_MS for asset in event['location_preview']] == [100, 101]


def test_location_projection_failure_does_not_hide_cancel(event_catalog, monkeypatch):  # noqa: F811
    import datetime as dt
    import sqlite3
    import threading

    import pytest

    from photo_search.api.errors import ApiError
    from photo_search.api.photo_events import EventDiscovery
    from photo_search.places import event_locations

    catalog = event_catalog
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    event = service.run(catalog, action='scan', today=today, include_locations=False)['events'][0]
    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError('database is busy')
    monkeypatch.setattr(event_locations, 'summaries', unavailable)
    page = service.members(catalog, event['event_id'], today=today)
    assert len(page['assets']) == event['count']
    cancelled = threading.Event()
    cancelled.set()
    catalog._catalog_cancel_event = cancelled
    with pytest.raises(ApiError) as exc:
        service.members(catalog, event['event_id'], today=today)
    assert exc.value.code == 'PHOTO_EVENTS_CANCELLED'
    del catalog._catalog_cancel_event


def test_midnight_gps_samples_survive_service_batch_restarts(event_catalog, monkeypatch):  # noqa: F811
    import datetime as dt

    from photo_search.api import photo_events
    from photo_search.taken_time import contract

    catalog = event_catalog
    with catalog.write() as db:
        db.execute('DELETE FROM asset_geo_facts')
        for asset_id in range(1, 26):
            day, hour, minute = ((1, 23, 40) if asset_id <= 7 else (2, 0, 0) if asset_id <= 14
                                 else (2, 0, 20) if asset_id <= 21 else (2, 8, 0))
            db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?',
                       (contract.civil_key(2024, 5, day, hour, minute), asset_id))
            if asset_id <= 21 and asset_id % 7:
                digest = f'{asset_id:064x}'
                db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(?,?,?,1,'VALID','EXIF_GPS','test',?,'{}',0,?,'WGS84',1,1)", (asset_id, f'geo-{asset_id}', digest, digest, (day - 1) * .01))
    original = photo_events.read_scan_batch
    def small(db, low, high, **kwargs):
        return original(db, low, high, limit=10, **kwargs)
    monkeypatch.setattr(photo_events, 'read_scan_batch', small)
    today = dt.date(2024, 5, 2)
    for _ in range(5):
        service = photo_events.EventDiscovery(catalog.db_path, catalog.data_root)
        scanned = service.run(catalog, action='scan', today=today, include_locations=False, include_covers=False)
        if scanned['complete']:
            break
    assert scanned['complete']
    event = next(item for item in scanned['events'] if item['kind'] == 'multiday')
    assert event['count'] == 21 and len(event['location_preview']) == 2
    assert all(asset_id % 7 != 0 for asset_id in event['location_preview'])


def test_midnight_full_window_keeps_gps_in_middle_bucket():
    rows = []
    for index in range(25):
        time_key = 100 * DAY_MS + (22 * 60 + 10 * index) * 60000
        count = 4 if index == 12 else 1
        for j in range(count):
            rows.append((index * 10 + j + 1, time_key, 0. if index == 12 else None, 0. if index == 12 else None))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    gps = {asset for asset, _, lat, _ in rows if lat is not None}
    state = initial_state()
    add_rows(state, tuple(rows))
    finish(state)
    event = next(item for item in state['events'] if item['kind'] == 'multiday')
    assert event['count'] == 28 and len(event['preview']) == 24
    assert gps.intersection(event['preview']) and gps.intersection(event['location_preview'])


def test_cached_gps_bucket_reference_must_be_within_observed_times():
    import datetime as dt

    from photo_search.api.photo_events import _new_state, _valid_state
    from photo_search.taken_time.contract import civil_key

    day = dt.date(2024, 5, 2)
    state = _new_state(day)
    key = civil_key(2024, 5, 1, 12)
    add_rows(state['accumulator'], ((1, key, 0., 0.),))
    assert _valid_state(state, day)
    state['accumulator']['day']['gps_bucket_refs']['72'][0] += 1000
    assert not _valid_state(state, day)


def test_disconnect_watcher_exits_if_request_swallows_cancellation(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from photo_search.api import routes

    async def scenario():
        started = asyncio.Event()
        class Request:
            async def is_disconnected(self):
                started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    return False
        async def read(*args, **kwargs):
            await started.wait()
            return {'done': True}
        monkeypatch.setattr(routes, 'service_of', lambda request: SimpleNamespace(catalog=object()))
        monkeypatch.setattr(routes, 'run_catalog_read', read)
        assert await asyncio.wait_for(routes._memory_disconnectable_read(Request(), lambda: None), 1) == {'done': True}
    asyncio.run(scenario())


def test_disconnected_request_still_cancels_the_read(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from photo_search.api import routes

    async def scenario():
        cancelled = asyncio.Event()
        class Request:
            async def is_disconnected(self):
                return True
        async def read(*args, **kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        monkeypatch.setattr(routes, 'service_of', lambda request: SimpleNamespace(catalog=object()))
        monkeypatch.setattr(routes, 'run_catalog_read', read)
        result = await asyncio.wait_for(routes._memory_disconnectable_read(Request(), lambda: None), 1)
        assert result.status_code == 499 and cancelled.is_set()
    asyncio.run(scenario())
