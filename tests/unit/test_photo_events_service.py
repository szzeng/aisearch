import datetime as dt

import pytest

from photo_search.api.errors import ApiError
from photo_search.api.photo_events import EventDiscovery
from photo_search.catalog.db import Catalog
from photo_search.taken_time import contract


@pytest.fixture
def catalog(tmp_path):
    instance = Catalog.open(data_root=tmp_path / 'data')
    with instance.write() as db:
        db.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES('synthetic','/synthetic','ONLINE')")
        db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
        db.execute('INSERT INTO effective_time_backfill VALUES(1,1,0,0,1)')
        for i in range(1, 26):
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')",
                       (i, f'{i:064x}'))
            db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                       "VALUES(1,?,?,?,1,1,'PRESENT')", (f'{i}.jpg', f'{i}.jpg', i))
            key = contract.civil_key(2024, 5, 1, 12, (i % 3) * 10)
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (i, key))
            if i >= 17:
                digest = f'{i:064x}'
                db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(?,?,?,1,'VALID','EXIF_GPS','test',?,'{}',30,120,'WGS84',1,1)", (i, f'fixture-geo-{i}', digest, digest))
    yield instance
    instance.close()


def test_scan_persists_and_invalidates_on_gps_revision(catalog):
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    assert service.run(catalog, today=today)['events'] == []
    scanned = service.run(catalog, action='scan', today=today)
    assert scanned['complete']
    assert scanned['events'][0]['kind'] == 'activity' and scanned['events'][0]['count'] == 25
    assert service.run(catalog, today=today) == scanned
    with catalog.write() as db:
        db.execute('UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1')
    reset = service.run(catalog, today=today)
    assert reset['events'] == []
    assert reset['progress']['checked_assets'] == reset['progress']['eligible_photos'] == 0
    assert reset['progress']['earlier_unknown'] is False


def test_confirmed_full_rebuild_preserves_unfinished_legacy_snapshot(catalog):
    from photo_search.api import photo_events_simple_store
    from photo_search.api.photo_events import _new_state
    from photo_search.api.photo_events_cache import snapshot_binding
    from photo_search.api.photo_events_simple_service import SimpleEventService

    today = dt.date(2024, 5, 2)
    legacy = EventDiscovery(catalog.db_path, catalog.data_root)
    with catalog.read_snapshot() as source:
        assert legacy.cache.save(snapshot_binding(source, catalog.db_path, catalog.data_root), _new_state(today))
    service = SimpleEventService(catalog.db_path, catalog.data_root)
    service.start_full(catalog, today=today, confirmed=True)
    with catalog.read_snapshot() as source, service._cache() as cache:
        status, state = photo_events_simple_store.read(cache, source)
        assert status == 'current' and state is not None and not state['complete']
        assert cache.execute('SELECT 1 FROM simple_full').fetchone()
        assert legacy.cache.load(snapshot_binding(source, catalog.db_path, catalog.data_root)) is not None


def test_home_setting_legacy_baseline_waits_for_confirmed_full_rebuild(catalog):
    from photo_search.api.photo_events import _new_state
    from photo_search.api.photo_events_cache import snapshot_binding
    from photo_search.api.photo_events_home_base import update_setting
    from photo_search.api.photo_events_simple_service import SimpleEventService

    old_today, today = dt.date(2024, 4, 29), dt.date(2024, 5, 2)
    legacy = EventDiscovery(catalog.db_path, catalog.data_root)
    old = _new_state(old_today)
    old.update(complete=True, history_exhausted=True)
    with catalog.read_snapshot() as source:
        assert legacy.cache.save(snapshot_binding(source, catalog.db_path, catalog.data_root), old)
    service = SimpleEventService(catalog.db_path, catalog.data_root)
    service.run(catalog, today=today)
    update_setting(catalog, asset_id=17)
    for _ in range(40):
        view = service.run(catalog, today=today, scan=True)
        if view['requires_rebuild'] and not view['updating']:
            break
    else:
        pytest.fail('legacy update did not finish')
    assert view['home_base_requires_rebuild']
    with service._cache() as cache:
        assert cache.execute('SELECT 1 FROM simple_baseline').fetchone()
        assert not cache.execute('SELECT 1 FROM simple_home_applied').fetchone()
    service.start_full(catalog, today=today, confirmed=True)
    service.set_paused(catalog, today=today, paused=True)
    paused = service.run(catalog, today=today, scan=True)
    assert paused['paused'] and not paused['home_base_requires_rebuild']
    service.set_paused(catalog, today=today, paused=False)
    for _ in range(40):
        view = service.run(catalog, today=today, scan=True)
        if view['complete'] and not view['updating']:
            break
    else:
        pytest.fail('confirmed full rebuild did not finish')
    assert not view['home_base_requires_rebuild'] and not view['home_base_pending']


def test_home_setting_is_independent_of_tracking_and_other_library(catalog, tmp_path):
    from photo_search.api.photo_events_home_base import get_setting, update_setting
    from photo_search.api.photo_events_revisions import revision_head

    other = Catalog.open(data_root=tmp_path / 'other-data')
    try:
        with catalog.read_snapshot() as source:
            before = revision_head(source)
        setting = update_setting(catalog, asset_id=17)
        assert setting['enabled'] and setting['revision'] == 1
        assert not get_setting(other)['enabled'] and get_setting(other)['revision'] == 0
        with catalog.read_snapshot() as source:
            assert revision_head(source) == before
        assert update_setting(catalog, radius_km=30)['revision'] == 2
        assert update_setting(catalog, clear=True)['revision'] == 3
        with pytest.raises(ApiError):
            update_setting(catalog, asset_id=1)
        assert get_setting(catalog)['revision'] == 3
    finally:
        other.close()


def test_partial_scan_timeout_keeps_cursor_and_recovers(catalog, monkeypatch):
    from photo_search.api import photo_events

    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    with monkeypatch.context() as patch:
        def timeout(*args, **kwargs):
            raise photo_events.EventScanBudgetExceeded()
        patch.setattr(photo_events, 'read_scan_batch', timeout)
        assert service.run(catalog, action='scan', today=today)['fallback']
    intermediate = service.run(catalog, action='scan', today=today)
    assert not intermediate['fallback'] and not intermediate['complete']
    complete = service.run(catalog, action='scan', today=today)
    assert complete['complete'] and complete['events'][0]['count'] == 25


def test_older_requires_complete_scan(catalog):
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    with pytest.raises(ApiError) as exc:
        service.run(catalog, action='older', today=dt.date(2024, 5, 2))
    assert exc.value.code == 'PHOTO_EVENTS_INCOMPLETE'


def test_event_members_are_time_sorted_and_revision_bound(catalog):
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    result = service.run(catalog, action='scan', today=today)
    event = result['events'][0]
    page = service.members(catalog, event['event_id'], today=today)
    assert len(page['assets']) == 25 and page['next_cursor'] is None
    assert [a['display_time']['value'] for a in page['assets']] == sorted(
        [a['display_time']['value'] for a in page['assets']], reverse=True)
    with catalog.write() as db:
        db.execute('UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1')
    with pytest.raises(ApiError) as exc:
        service.members(catalog, event['event_id'], today=today)
    assert exc.value.code == 'PHOTO_EVENTS_STALE'


def test_malformed_bound_cache_is_discarded(catalog):
    from photo_search.api.photo_events_cache import snapshot_binding

    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    assert service.cache.save(binding, {'format': 1, 'today': today.isoformat(), 'low': 0, 'high': 1,
                                       'cursor': None, 'complete': True, 'fallback': None,
                                       'accumulator': {'day': {}, 'group': None, 'events': [], 'last_key': None}})
    result = service.run(catalog, today=today)
    assert result['events'] == [] and not result['complete']


def test_collection_save_refuses_stale_event_binding(catalog):
    from photo_search import photo_collections
    from photo_search.api.photo_events_cache import snapshot_binding

    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    with catalog.write() as db:
        db.execute('UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1')
    with pytest.raises(ApiError) as exc:
        photo_collections.create_collection(catalog, 'stale event', 'stale-event-request',
                                            asset_ids=[1], require_present=True, expected_event_binding=binding)
    assert exc.value.code == 'PHOTO_EVENTS_STALE'
    assert catalog.read_one('SELECT COUNT(*) FROM photo_collections')[0] == 0


def test_oversized_event_cannot_save(catalog, monkeypatch):
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    monkeypatch.setattr(service, 'run', lambda *a, **kw: {'events': [{'event_id': 'x', 'count': 5001}]})
    with pytest.raises(ApiError) as exc:
        service.prepare_save(catalog, 'x')
    assert exc.value.code == 'PHOTO_EVENTS_TOO_LARGE'
    assert catalog.read_one('SELECT COUNT(*) FROM photo_collections')[0] == 0


def test_workspace_cache_never_reused_for_another_catalog(catalog, tmp_path):
    from photo_search.api.photo_events_cache import EventCacheFile

    today = dt.date(2024, 5, 2)
    first = EventDiscovery(catalog.db_path, catalog.data_root)
    assert first.run(catalog, action='scan', today=today)['events']
    second = Catalog.open(data_root=tmp_path / 'second')
    try:
        with second.write() as db:
            db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
            db.execute('INSERT INTO effective_time_backfill VALUES(1,1,0,0,1)')
        other_cache = EventCacheFile(second.data_root)
        other_cache.path.parent.mkdir(parents=True, exist_ok=True)
        other_cache.path.write_bytes(first.cache.path.read_bytes())
        other = EventDiscovery(second.db_path, second.data_root)
        assert other.run(second, today=today)['events'] == []
        assert first.run(catalog, today=today)['events']
    finally:
        second.close()


def test_cancelled_batch_does_not_publish_progress(catalog):
    import threading

    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    event = threading.Event()
    event.set()
    catalog._catalog_cancel_event = event
    with pytest.raises(ApiError) as exc:
        service.run(catalog, action='scan', today=today)
    assert exc.value.code == 'PHOTO_EVENTS_CANCELLED'
    assert not service.cache.path.exists()
    event.clear()
    assert service.run(catalog, action='scan', today=today)['events'][0]['count'] == 25
    del catalog._catalog_cancel_event


def test_member_busy_is_retryable(catalog, monkeypatch):
    import sqlite3

    from photo_search.api import photo_events

    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    def busy(*args, **kwargs):
        raise sqlite3.OperationalError('database is locked')
    monkeypatch.setattr(photo_events, 'read_scan_batch', busy)
    with pytest.raises(ApiError) as exc:
        service.members(catalog, event['event_id'], today=today)
    assert exc.value.code == 'PHOTO_EVENTS_BUSY'


def test_older_window_continues_group_across_ninety_day_boundary(catalog):
    today = dt.date(2024, 8, 1)
    with catalog.write() as db:
        for day_offset in (89, 90):
            day = today - dt.timedelta(days=day_offset)
            for index in range(4):
                asset_id = 1000 + day_offset * 10 + index
                digest = f'{asset_id:064x}'
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')",
                           (asset_id, digest))
                name = f'boundary-{asset_id}.jpg'
                db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                           "VALUES(1,?,?,?,1,1,'PRESENT')", (name, name, asset_id))
                db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')",
                           (asset_id, contract.civil_key(day.year, day.month, day.day, 12, index)))
                db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,"
                           "processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,"
                           "created_at,updated_at) VALUES(?,?,?,1,'VALID','EXIF_GPS','test',?,'{}',0,?,'WGS84',1,1)",
                           (asset_id, f'geo-{asset_id}', digest, digest, float(day_offset - 89)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    first = service.run(catalog, action='scan', today=today)
    assert first['complete'] and not any(event['kind'] == 'travel' for event in first['events'])
    older = service.run(catalog, action='older', today=today)
    assert older['complete']
    travel = next(event for event in older['events'] if event['kind'] == 'travel')
    assert travel['count'] == 8
    assert service.run(catalog, today=today)['events'] == older['events']


def test_location_invalidation_rebuilds_counts(catalog):
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    before = service.run(catalog, action='scan', today=today)
    assert before['events'][0]['count'] == 25
    with catalog.write() as db:
        db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
    assert service.run(catalog, today=today)['events'] == []
    after = service.run(catalog, action='scan', today=today)
    assert after['events'][0]['count'] == 24
    assert before['events'][0]['event_id'] != after['events'][0]['event_id']


def test_time_rule_or_backfill_change_refuses_old_cache(catalog):
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    assert service.run(catalog, action='scan', today=today)['events']
    with catalog.write() as db:
        db.execute('UPDATE effective_time_backfill SET complete=0 WHERE singleton=1')
    with pytest.raises(ApiError) as exc:
        service.run(catalog, today=today)
    assert exc.value.code == 'PHOTO_EVENTS_TIME_PENDING'
    with catalog.write() as db:
        db.execute('UPDATE effective_time_backfill SET complete=1 WHERE singleton=1')
        db.execute('UPDATE metadata SET value=? WHERE key=?', ('999', contract.RULES_VERSION_KEY))
    with pytest.raises(ApiError) as exc:
        service.run(catalog, today=today)
    assert exc.value.code == 'PHOTO_EVENTS_TIME_PENDING'


def test_full_5000_photo_event_saves_all_members_in_order(catalog):
    from photo_search import photo_collections

    day = dt.date.today() - dt.timedelta(days=1)
    with catalog.write() as db:
        for asset_id in range(10000, 15000):
            digest = f'{asset_id:064x}'
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')",
                       (asset_id, digest))
            name = f'large-{asset_id}.jpg'
            db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                       "VALUES(1,?,?,?,1,1,'PRESENT')", (name, name, asset_id))
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')",
                       (asset_id, contract.civil_key(day.year, day.month, day.day, 12, (asset_id % 6) * 10)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    for _ in range(20):
        scanned = service.run(catalog, action='scan')
        if scanned['complete']:
            break
    assert scanned['complete']
    event = next(item for item in scanned['events'] if item['count'] == 5000)
    prepared = service.prepare_save(catalog, event['event_id'])
    assert len(prepared['asset_ids']) == 5000 and len(set(prepared['asset_ids'])) == 5000
    created = photo_collections.create_collection(catalog, '5000 photos', 'event-5000-request',
        asset_ids=prepared['asset_ids'], require_present=True, expected_event_binding=prepared['binding'])
    collection_id = created['collection']['collection_id']
    rows = catalog.read_all('SELECT asset_id,position FROM photo_collection_members WHERE collection_id=? ORDER BY position',
                            (collection_id,))
    assert [int(row['asset_id']) for row in rows] == prepared['asset_ids']
    assert [int(row['position']) for row in rows] == list(range(1, 5001))


def test_scan_progress_survives_local_midnight_without_revision_change(catalog):
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    day = dt.date(2024, 5, 2)
    first = service.run(catalog, action='scan', today=day)
    assert first['events'] and first['complete']
    second = service.run(catalog, today=day + dt.timedelta(days=1))
    assert second['events'] == first['events']
    assert second['range_start'] == first['range_start']


def test_overflowing_member_cursor_is_rejected(catalog):
    import base64
    import json

    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    for pos, path in (([event['start'], 2**63], -1), (None, 2**63)):
        raw = json.dumps([event['event_id'], pos, path]).encode()
        cursor = base64.urlsafe_b64encode(raw).decode().rstrip('=')
        with pytest.raises(ApiError) as exc:
            service.members(catalog, event['event_id'], cursor=cursor, today=today)
        assert exc.value.code == 'PHOTO_EVENTS_CURSOR_STALE'


def test_exact_event_members_exclude_unrelated_earlier_photo(catalog):
    with catalog.write() as db:
        asset_id = 99
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')",
                   (asset_id, f'{asset_id:064x}'))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                   "VALUES(1,'unrelated.jpg','unrelated.jpg',?,1,1,'PRESENT')", (asset_id,))
        db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')",
                   (asset_id, contract.civil_key(2024, 5, 1, 8)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    result = service.run(catalog, action='scan', today=today)
    event = result['events'][0]
    assert event['count'] == 25
    page = service.members(catalog, event['event_id'], today=today)
    assert len(page['assets']) == 25
    assert 99 not in [asset['asset_id'] for asset in page['assets']]
    assert 99 not in event['preview']


def test_partial_cursor_and_range_survive_a_new_civil_day(catalog):
    with catalog.write() as db:
        for asset_id in range(1000, 1400):
            digest = f'{asset_id:064x}'
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')",
                       (asset_id, digest))
            name = f'rollover-{asset_id}.jpg'
            db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                       "VALUES(1,?,?,?,1,1,'PRESENT')", (name, name, asset_id))
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')",
                       (asset_id, contract.civil_key(2024, 5, 1, 12, (asset_id % 6) * 10)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    day = dt.date(2024, 5, 2)
    first = service.run(catalog, action='scan', today=day)
    assert not first['complete']
    resumed = service.run(catalog, action='scan', today=day + dt.timedelta(days=1))
    assert resumed['complete']
    assert resumed['range_start'] == first['range_start']
    assert resumed['events'][0]['count'] == 425


def test_expanded_range_survives_midnight(catalog):
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    day = dt.date(2024, 5, 2)
    assert service.run(catalog, action='scan', today=day)['complete']
    older = service.run(catalog, action='older', today=day)
    assert older['complete']
    resumed = service.run(catalog, today=day + dt.timedelta(days=1))
    assert resumed['range_start'] == older['range_start']
    assert resumed['events'] == older['events']


def test_gps_fact_change_invalidates_scanned_snapshot(catalog):
    digest = f'{1:064x}'
    with catalog.write() as db:
        db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,"
                   "processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,"
                   "created_at,updated_at) VALUES(1,'test-geo',?,1,'VALID','EXIF_GPS','test',?,'{}',30,120,'WGS84',1,1)",
                   (digest, digest))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    assert service.run(catalog, action='scan', today=today)['events']
    with catalog.write() as db:
        db.execute("UPDATE asset_geo_facts SET status='INVALID',datum_status='UNSUPPORTED',latitude=NULL,longitude=NULL WHERE asset_id=1")
    assert service.run(catalog, today=today)['events'] == []


def test_scan_progress_counts_eligible_photos_and_restores(catalog):
    with catalog.write() as db:
        for asset_id, filename, availability, source in (
            (101, 'estimated.jpg', 'PRESENT', 'FILE_MTIME'),
            (102, 'video.mov', 'PRESENT', 'CAPTURE'),
            (103, 'missing.jpg', 'MISSING', 'CAPTURE'),
        ):
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')",
                       (asset_id, f'{asset_id:064x}'))
            db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                       "VALUES(1,?,?,?,1,1,?)", (filename, filename, asset_id, availability))
            db.execute('INSERT INTO asset_effective_times VALUES(?,?,?)',
                       (asset_id, contract.civil_key(2024, 5, 2, 10), source))
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    first = service.run(catalog, today=today)
    assert first['progress']['checked_assets'] == first['progress']['eligible_photos'] == 0
    assert first['progress']['position_date'] is None
    scanned = service.run(catalog, action='scan', today=today)
    assert scanned['complete']
    assert scanned['progress']['checked_assets'] == 28
    assert scanned['progress']['eligible_photos'] == 25
    assert scanned['progress']['position_date'] == scanned['progress']['range_start_date']
    restarted = EventDiscovery(catalog.db_path, catalog.data_root).run(catalog, today=today)
    assert restarted['progress'] == scanned['progress']
    older = service.run(catalog, action='older', today=today)
    assert older['progress']['checked_assets'] == 28
    assert older['progress']['eligible_photos'] == 25
    assert older['full_history'] and not older['can_scan_older']
    assert older['progress']['range_start_date'] == scanned['progress']['range_start_date']


def test_legacy_cache_retains_events_and_discloses_unknown_counts(catalog):
    from photo_search.api.photo_events_cache import snapshot_binding

    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    original = service.run(catalog, action='scan', today=today)
    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    old_state = service.cache.load(binding)
    old_state.pop('progress')
    assert service.cache.save(binding, old_state)
    restored = EventDiscovery(catalog.db_path, catalog.data_root).run(catalog, today=today)
    assert restored['events'] == original['events'] and restored['complete']
    assert restored['progress']['earlier_unknown'] is True
    assert restored['progress']['checked_assets'] == restored['progress']['eligible_photos'] == 0
    assert restored['progress']['position_date'] == original['progress']['position_date']


def test_timeout_and_fallback_count_only_finished_candidates(catalog, monkeypatch):
    from photo_search.api import photo_events

    with catalog.write() as db:
        asset_id = 200
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')",
                   (asset_id, f'{asset_id:064x}'))
        paths = [(f'fallback-{i}.mov', f'fallback-{i}.mov', asset_id) for i in range(801)]
        paths.append(('fallback.jpg', 'fallback.jpg', asset_id))
        db.executemany("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                       "VALUES(1,?,?,?,1,1,'PRESENT')", paths)
        db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')",
                   (asset_id, contract.civil_key(2024, 5, 2, 12)))
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    with monkeypatch.context() as patch:
        def timeout(*args, **kwargs):
            raise photo_events.EventScanBudgetExceeded()
        patch.setattr(photo_events, 'read_scan_batch', timeout)
        timed_out = service.run(catalog, action='scan', today=today)
    assert timed_out['paused_reason'] == 'budget'
    assert timed_out['progress']['checked_assets'] == 0 and timed_out['progress']['position_date'] is None
    first = service.run(catalog, action='scan', today=today)
    second = service.run(catalog, action='scan', today=today)
    assert first['progress']['checked_assets'] == second['progress']['checked_assets'] == 0
    third = service.run(catalog, action='scan', today=today)
    assert third['progress']['checked_assets'] == third['progress']['eligible_photos'] == 1
    assert third['progress']['position_date'] == '2024-05-02'
    final = service.run(catalog, action='scan', today=today)
    assert final['complete'] and final['progress']['checked_assets'] == final['progress']['eligible_photos'] == 26


def test_malformed_progress_does_not_discard_event_cache(catalog):
    from photo_search.api.photo_events_cache import snapshot_binding

    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    original = service.run(catalog, action='scan', today=today)
    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    state = service.cache.load(binding)
    state['progress']['eligible_photos'] = -1
    assert service.cache.save(binding, state)
    restored = service.run(catalog, today=today)
    assert restored['events'] == original['events']
    assert restored['progress']['earlier_unknown'] is True


def test_partial_legacy_progress_counts_only_new_work(catalog, monkeypatch):
    from photo_search.api import photo_events
    from photo_search.api.photo_events_cache import snapshot_binding

    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    original_read = photo_events.read_scan_batch
    with monkeypatch.context() as patch:
        def one_candidate(db, low, high, **kwargs):
            return original_read(db, low, high, limit=1, **kwargs)
        patch.setattr(photo_events, 'read_scan_batch', one_candidate)
        first = service.run(catalog, action='scan', today=today)
    assert first['progress']['checked_assets'] == 1 and not first['complete']
    assert first['progress']['position_date'] == '2024-05-01'
    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    old_state = service.cache.load(binding)
    old_state.pop('progress')
    assert service.cache.save(binding, old_state)
    resumed = EventDiscovery(catalog.db_path, catalog.data_root).run(catalog, action='scan', today=today)
    assert resumed['complete'] and resumed['events'][0]['count'] == 25
    assert resumed['progress']['earlier_unknown'] is True
    assert resumed['progress']['checked_assets'] == resumed['progress']['eligible_photos'] == 24


def test_cache_write_failure_does_not_advance_persisted_progress(catalog, monkeypatch):
    from photo_search.api import photo_events

    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    original_read = photo_events.read_scan_batch
    with monkeypatch.context() as patch:
        def one_candidate(db, low, high, **kwargs):
            return original_read(db, low, high, limit=1, **kwargs)
        patch.setattr(photo_events, 'read_scan_batch', one_candidate)
        first = service.run(catalog, action='scan', today=today)
    assert first['progress']['checked_assets'] == 1
    with monkeypatch.context() as patch:
        patch.setattr(service.cache, 'save', lambda *args: False)
        with pytest.raises(ApiError) as exc:
            service.run(catalog, action='scan', today=today)
        assert exc.value.code == 'PHOTO_EVENTS_CACHE_WRITE'
    recovered = service.run(catalog, today=today)
    assert recovered['progress'] == first['progress'] and not recovered['complete']
    finished = service.run(catalog, action='scan', today=today)
    assert finished['progress']['checked_assets'] == finished['progress']['eligible_photos'] == 25


def test_cached_three_day_trip_suppresses_daily_events_for_all_consumers(catalog, monkeypatch):
    from photo_search.api import photo_events
    from photo_search.api.photo_events_cache import snapshot_binding
    from photo_search.places import event_locations

    today = dt.date.today()
    dates = [today - dt.timedelta(days=n) for n in (3, 2, 1)]
    with catalog.write() as db:
        for day_index, day in enumerate(dates):
            for i in range(30):
                asset_id = 2000 + day_index * 30 + i
                digest = f'{asset_id:064x}'
                name = f'trip-{asset_id}.jpg'
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, digest))
                db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,?,1,1,'PRESENT')", (name, name, asset_id))
                db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(day.year, day.month, day.day, 12, (i % 3) * 10)))
                db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(?,?,?,1,'VALID','EXIF_GPS','test',?,'{}',0,?,'WGS84',1,1)", (asset_id, f'geo-{asset_id}', digest, digest, float(day_index)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    scanned = service.run(catalog, action='scan', today=today, include_locations=False)
    assert scanned['complete']
    trip = next(e for e in scanned['events'] if e['kind'] == 'travel')
    assert trip['count'] == 90
    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    state = service.cache.load(binding)
    visible = __import__('copy').deepcopy(state['accumulator'])
    photo_events.accumulator.finish(visible)
    daily = [e for e in visible['events'] if e['kind'] == 'activity' and e['start'] >= trip['start']]
    assert len(daily) == 3
    suppressed_id = photo_events._event_id(binding, daily[0])
    calls = []
    monkeypatch.setattr(event_locations, 'summaries', lambda catalog, root, events: calls.append([e['event_id'] for e in events]))
    monkeypatch.setattr(photo_events, 'read_scan_batch', lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('unexpected scan')))
    cached = EventDiscovery(catalog.db_path, catalog.data_root).run(catalog, today=today)
    assert [e['event_id'] for e in cached['events']] == [trip['event_id']]
    assert calls == [[trip['event_id']]]
    with pytest.raises(ApiError) as exc:
        service.members(catalog, suppressed_id, today=today)
    assert exc.value.code == 'PHOTO_EVENTS_STALE'
    with pytest.raises(ApiError) as exc:
        service.prepare_save(catalog, suppressed_id)
    assert exc.value.code == 'PHOTO_EVENTS_STALE'


def test_dense_trip_deduplicates_after_ninety_day_expansion(catalog):
    today = dt.date(2024, 8, 1)
    dates = [today - dt.timedelta(days=n) for n in (90, 89)]
    with catalog.write() as db:
        db.execute("DELETE FROM asset_effective_times WHERE asset_id <= 25")
        for day_index, day in enumerate(dates):
            for i in range(20):
                asset_id = 5000 + day_index * 20 + i
                digest = f'{asset_id:064x}'
                name = f'older-dense-{asset_id}.jpg'
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, digest))
                db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,?,1,1,'PRESENT')", (name, name, asset_id))
                db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(day.year, day.month, day.day, 12, (i % 3) * 10)))
                db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(?,?,?,1,'VALID','EXIF_GPS','test',?,'{}',0,?,'WGS84',1,1)", (asset_id, f'geo-{asset_id}', digest, digest, float(day_index)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    first = service.run(catalog, action='scan', today=today, include_locations=False)
    assert first['complete']
    assert [(e['kind'], e['count']) for e in first['events']] == [('activity', 20)]
    older = service.run(catalog, action='older', today=today, include_locations=False)
    assert older['complete']
    assert [(e['kind'], e['count'], e['start'], e['end']) for e in older['events']] == [
        ('travel', 40, contract.civil_key(dates[0].year, dates[0].month, dates[0].day, 12),
         contract.civil_key(dates[1].year, dates[1].month, dates[1].day, 12, 20) + 1)]
    assert EventDiscovery(catalog.db_path, catalog.data_root).run(catalog, today=today, include_locations=False)['events'] == older['events']


def test_save_rechecks_candidate_under_scan_lock_before_commit(catalog):
    from photo_search.api.photo_events_cache import snapshot_binding

    today = dt.date.today()
    day = today - dt.timedelta(days=1)
    with catalog.write() as db:
        db.execute("UPDATE asset_effective_times SET effective_time_sort=?", (contract.civil_key(day.year, day.month, day.day, 12),))
        for i in range(1, 26):
            db.execute("UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?", (contract.civil_key(day.year, day.month, day.day, 12, (i % 3) * 10), i))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    original = service.run(catalog, action='scan', today=today, include_locations=False)['events'][0]
    prepared = service.prepare_save(catalog, original['event_id'])
    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    state = service.cache.load(binding)
    state['accumulator']['events'].append({'kind':'travel', 'start':original['start'] - 1,
        'end':original['end'] + 1, 'count':25, 'preview':original['preview']})
    assert service.cache.save(binding, state)
    with pytest.raises(ApiError) as exc:
        service.commit_save(catalog, event_id=original['event_id'], prepared=prepared,
            name='trip', request_id='late-save', request_payload_hash='hash', auth_session_hash='session')
    assert exc.value.code == 'PHOTO_EVENTS_STALE'
    assert catalog.read_one('SELECT COUNT(*) FROM photo_collections')[0] == 0


def test_older_window_scans_in_batches_and_resumes_after_restart(catalog):
    today = dt.date(2024, 5, 2)
    with catalog.write() as db:
        for asset_id in range(1000, 1425):
            filename = f'history-{asset_id}.jpg'
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')",
                       (asset_id, f'{asset_id:064x}'))
            db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                       "VALUES(1,?,?,?,1,1,'PRESENT')", (filename, filename, asset_id))
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')",
                       (asset_id, contract.civil_key(2023, 12, 3, 12, (asset_id % 6) * 10)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    recent = service.run(catalog, action='scan', today=today, include_locations=False)
    assert recent['complete'] and recent['can_scan_older'] and not recent['full_history']
    partial = service.run(catalog, action='older', today=today, include_locations=False)
    assert not partial['complete'] and not partial['full_history'] and partial['can_scan_older']
    assert partial['progress']['checked_assets'] == 425
    restored = EventDiscovery(catalog.db_path, catalog.data_root)
    assert restored.run(catalog, today=today, include_locations=False)['progress'] == partial['progress']
    final = restored.run(catalog, action='scan', today=today, include_locations=False)
    assert final['complete'] and final['full_history'] and not final['can_scan_older']
    assert final['progress']['checked_assets'] == 450
    assert any(event['count'] == 425 and event['start_date'] == '2023-12-03' for event in final['events'])
    next_window = restored.run(catalog, action='older', today=today, include_locations=False)
    assert next_window['progress']['range_start_date'] == final['progress']['range_start_date']


def test_all_history_save_failure_keeps_previous_range_and_retry(catalog, monkeypatch):
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    previous = service.run(catalog, action='scan', today=today, include_locations=False)
    with monkeypatch.context() as patch:
        patch.setattr(service.cache, 'save', lambda *args: False)
        with pytest.raises(ApiError) as error:
            service.run(catalog, action='older', today=today, include_locations=False)
        assert error.value.code == 'PHOTO_EVENTS_CACHE_WRITE'
    restored = EventDiscovery(catalog.db_path, catalog.data_root)
    assert restored.run(catalog, today=today, include_locations=False)['progress'] == previous['progress']
    finished = restored.run(catalog, action='older', today=today, include_locations=False)
    assert finished['complete'] and finished['full_history'] and not finished['can_scan_older']
    assert finished['progress']['checked_assets'] == previous['progress']['checked_assets']


def test_mixed_event_includes_video_in_details_cover_and_saved_collection(catalog):
    today = dt.date.today()
    day = today - dt.timedelta(days=1)
    with catalog.write() as db:
        for asset_id in range(1, 26):
            db.execute("UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?",
                       (contract.civil_key(day.year, day.month, day.day, 12, (asset_id % 3) * 10), asset_id))
        for asset_id in range(1, 6):
            db.execute("UPDATE file_locations SET relative_path=?,path_key=? WHERE asset_id=?",
                       (f'{asset_id}.mp4', f'{asset_id}.mp4', asset_id))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    scanned = service.run(catalog, action='scan', today=today, include_locations=False)
    assert scanned['complete'] and scanned['events'][0]['count'] == 25
    event = scanned['events'][0]
    page = service.members(catalog, event['event_id'], today=today, include_locations=False)
    assert {a['asset_id'] for a in page['assets'] if a['media_type'] == 'video'} == set(range(1, 6))
    assert service.set_cover(catalog, event_id=event['event_id'], asset_id=1)['cover_asset_id'] == 1
    assert service.run(catalog, today=today, include_locations=False)['events'][0]['cover_asset_id'] == 1
    prepared = service.prepare_save(catalog, event['event_id'])
    saved = service.commit_save(catalog, event_id=event['event_id'], prepared=prepared, name='mixed event',
                                request_id='mixed-event', request_payload_hash='mixed', auth_session_hash='session')
    collection_id = saved['collection']['collection_id']
    rows = catalog.read_all('SELECT asset_id FROM photo_collection_members WHERE collection_id=?', (collection_id,))
    assert {int(row[0]) for row in rows} == set(range(1, 26))
    from photo_search import photo_collections
    result = photo_collections.edit_members(catalog, collection_id, [1, 10], action='remove',
        instance_token=saved['collection']['instance_token'], expected_revision=saved['collection']['revision'])
    assert result['changed'] == 2
    remaining = catalog.read_all('SELECT asset_id FROM photo_collection_members WHERE collection_id=?', (collection_id,))
    assert {int(row[0]) for row in remaining} == set(range(1, 26)) - {1, 10}


def test_video_only_event_and_v7_cache_invalidation(catalog):
    from photo_search.api.photo_events_cache import ALGORITHM_VERSION, snapshot_binding

    today = dt.date(2024, 5, 2)
    with catalog.write() as db:
        for asset_id in range(1, 26):
            db.execute("UPDATE file_locations SET relative_path=?,path_key=? WHERE asset_id=?",
                       (f'{asset_id}.mp4', f'{asset_id}.mp4', asset_id))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    old = dict(binding, version='photo-events-v7')
    assert service.cache.save(old, {'old': True})
    assert ALGORITHM_VERSION == 'photo-events-v8' and service.cache.load(binding) is None
    event = service.run(catalog, action='scan', today=today, include_locations=False)['events'][0]
    assert event['count'] == 25
    page = service.members(catalog, event['event_id'], today=today, include_locations=False)
    assert len(page['assets']) == 25 and all(a['media_type'] == 'video' for a in page['assets'])


def test_event_timeline_forward_reverse_anchor_and_ignore_resume(catalog):
    from photo_search.api.photo_events_ignored import ignore_id

    today = dt.date.today()
    day = today - dt.timedelta(days=1)
    with catalog.write() as db:
        for asset_id in range(1, 26):
            db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?',
                       (contract.civil_key(day.year, day.month, day.day, 12, (asset_id % 6) * 10), asset_id))
        for asset_id in range(1000, 1120):
            name = f'timeline-{asset_id}.jpg'
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, f'{asset_id:064x}'))
            db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,?,1,1,'PRESENT')", (name, name, asset_id))
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(day.year, day.month, day.day, 12, (asset_id % 6) * 10)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today, include_locations=False)['events'][0]
    first = service.timeline_page(catalog, event['event_id'])
    second = service.timeline_page(catalog, event['event_id'], cursor=first['next_cursor'])
    assert len(first['assets']) == len(second['assets']) == 50
    middle = first['assets'][30]['anchor']
    for direction in ('cursor', 'before_cursor'):
        small = service.timeline_page(catalog, event['event_id'], **{direction: middle}, limit=10)
        assert len(small['assets']) == 10, 'timeline must honor the requested thumbnail page size'
        expected = first['assets'][31:41] if direction == 'cursor' else first['assets'][20:30]
        assert [a['asset_id'] for a in small['assets']] == [a['asset_id'] for a in expected]
    replay = service.timeline_page(catalog, event['event_id'], anchor=first['assets'][0]['anchor'])
    assert [a['asset_id'] for a in replay['assets']] == [a['asset_id'] for a in first['assets']]
    previous = service.timeline_page(catalog, event['event_id'], before_cursor=second['assets'][0]['anchor'])
    assert [a['asset_id'] for a in previous['assets']] == [a['asset_id'] for a in first['assets']]
    # Repeated small pages preserve the same membership and order as full pages.
    def collect(limit, ignored_identity=None):
        result, cursor = [], None
        for _ in range(40):
            page = service.timeline_page(catalog, event['event_id'], ignored_identity=ignored_identity,
                                         cursor=cursor, limit=limit)
            assert len(page['assets']) <= limit
            result.extend(a['asset_id'] for a in page['assets'])
            cursor = page['next_cursor']
            if not cursor:
                return result
        pytest.fail('event timeline pagination did not terminate')
    expected_all = collect(50)
    assert collect(10) == expected_all
    assert len(expected_all) == len(set(expected_all))
    reverse_ids, before = [], None
    tail = service.timeline_page(catalog, event['event_id'], cursor=first['assets'][30]['anchor'], limit=10)
    before = tail['assets'][0]['anchor']
    for _ in range(10):
        page = service.timeline_page(catalog, event['event_id'], before_cursor=before, limit=10)
        reverse_ids = [a['asset_id'] for a in page['assets']] + reverse_ids
        before = page['previous_cursor']
        if not before:
            break
    assert reverse_ids == expected_all[:31]
    span = service.timeline_page(catalog, event['event_id'], navigation_range=True)
    assert span['earliest'] == span['latest'] == day.isoformat()
    position_span = service.timeline_page(catalog, event['event_id'], navigation_range=True, position_summary=True)
    assert position_span['position_total'] == len(expected_all)
    for index in (0, 1, 49, 50, len(expected_all) - 1):
        position_page = service.timeline_page(catalog, event['event_id'], seek_position=index, limit=10,
            position_revision=position_span['position_revision'], position_read_version=position_span['read_version'])
        assert position_page['seek_asset_id'] == expected_all[index]
        assert position_page['position_start'] + next(i for i, item in enumerate(position_page['assets']) if item['asset_id'] == expected_all[index]) == index
        assert [item['asset_id'] for item in position_page['assets']] == expected_all[position_page['position_start']:position_page['position_start'] + len(position_page['assets'])]
    for wanted in ('1960-01-01', day.isoformat(), '9999-12-31'):
        sought = service.timeline_page(catalog, event['event_id'], seek_date=wanted, limit=6)
        assert len(sought['assets']) <= 6
        assert sought['seek_asset_id'] in {item['asset_id'] for item in sought['assets']}
        assert all(item['group_key'] == day.isoformat() for item in sought['assets'])
        assert not any(item['asset_id'] == 26 for item in sought['assets'])
    service.hide(catalog, event['event_id'])
    assert collect(10, ignore_id(event)) == expected_all
    ignored_page = service.timeline_page(catalog, '', ignored_identity=ignore_id(event))
    assert [a['asset_id'] for a in ignored_page['assets']] == [a['asset_id'] for a in first['assets']]
    ignored_span = service.timeline_page(catalog, '', ignored_identity=ignore_id(event), navigation_range=True)
    assert ignored_span['earliest'] == ignored_span['latest'] == day.isoformat()
    ignored_positions = service.timeline_page(catalog, '', ignored_identity=ignore_id(event), navigation_range=True, position_summary=True)
    ignored_target = service.timeline_page(catalog, '', ignored_identity=ignore_id(event), seek_position=50, limit=10,
        position_revision=ignored_positions['position_revision'], position_read_version=ignored_positions['read_version'])
    assert ignored_target['seek_asset_id'] == expected_all[50]
    ignored_seek = service.timeline_page(catalog, '', ignored_identity=ignore_id(event), seek_date=day.isoformat(), limit=6)
    assert ignored_seek['seek_asset_id'] in {item['asset_id'] for item in ignored_seek['assets']}
    service.restore_ignored(catalog, ignore_id(event))
    with pytest.raises(ApiError) as error:
        service.timeline_page(catalog, '', ignored_identity=ignore_id(event))
    assert error.value.code == 'PHOTO_EVENTS_STALE'


def test_ignored_event_position_uses_current_membership(catalog):
    from photo_search.api.photo_events_ignored import ignore_id
    from photo_search.places import revision as filter_revision
    today = dt.date.today()
    day = today - dt.timedelta(days=1)
    with catalog.write() as db:
        for asset_id in range(1, 26):
            db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?',
                       (contract.civil_key(day.year, day.month, day.day, 12, (asset_id % 3) * 10), asset_id))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today, include_locations=False)['events'][0]
    service.hide(catalog, event['event_id'])
    old = service.timeline_page(catalog, '', ignored_identity=ignore_id(event), navigation_range=True, position_summary=True)
    assert old['position_total'] == 25
    with catalog.write() as db:
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(100,?,1,1,'ACTIVE')", ('a' * 64,))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,'new.jpg','new.jpg',100,1,1,'PRESENT')")
        db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (100, event['start']))
        filter_revision.bump_filter_revision(db, cause='test-event-position', now_ms=1, asset_ids=[100])
    current = service.timeline_page(catalog, '', ignored_identity=ignore_id(event), navigation_range=True, position_summary=True)
    assert current['position_total'] == 26
    rows = service.timeline_page(catalog, '', ignored_identity=ignore_id(event))['assets']
    index = next(i for i, item in enumerate(rows) if item['asset_id'] == 100)
    page = service.timeline_page(catalog, '', ignored_identity=ignore_id(event), seek_position=index, limit=5,
        position_revision=current['position_revision'], position_read_version=current['read_version'])
    assert page['seek_asset_id'] == 100
    with pytest.raises(ApiError) as stale:
        service.timeline_page(catalog, '', ignored_identity=ignore_id(event), seek_position=0,
            position_revision=old['position_revision'], position_read_version=old['read_version'])
    assert stale.value.code == 'PHOTO_EVENTS_STALE'


def test_event_position_seek_survives_large_ineligible_gap(catalog):
    today = dt.date.today()
    day = today - dt.timedelta(days=1)
    with catalog.write() as db:
        for asset_id in range(1, 26):
            db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?',
                       (contract.civil_key(day.year, day.month, day.day, 12, (asset_id % 3) * 10), asset_id))
        bad_time = contract.civil_key(day.year, day.month, day.day, 12, 5)
        db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')",
                       ((i, f'{i:064x}',) for i in range(1000, 1250)))
        db.executemany("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,?,1,1,'PRESENT')",
                       ((f'gap-{i}.jpg', f'gap-{i}.jpg', i) for i in range(1000, 1250)))
        db.executemany("INSERT INTO asset_effective_times VALUES(?,?,'FILE_MTIME')", ((i, bad_time) for i in range(1000, 1250)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today, include_locations=False)['events'][0]
    span = service.timeline_page(catalog, event['event_id'], navigation_range=True, position_summary=True)
    assert span['position_total'] == 25
    page = service.timeline_page(catalog, event['event_id'], seek_position=17, limit=6,
        position_revision=span['position_revision'], position_read_version=span['read_version'])
    assert page['position_start'] == 17 and page['seek_asset_id'] == page['assets'][0]['asset_id']
    assert page['previous_cursor']
    cursor, found, empty_seen = page['previous_cursor'], [], False
    for _ in range(8):
        previous = service.timeline_page(catalog, event['event_id'], before_cursor=cursor, limit=6, position_metadata=True)
        if not previous['assets']:
            empty_seen = True
            assert previous['position_start'] is None and previous['position_count'] == 0
            assert previous['position_total'] == 25
        found.extend(previous['assets'])
        cursor = previous['previous_cursor']
        if found or not cursor:
            break
    assert found, 'bounded continuation must reach photos beyond the ineligible gap'
    assert empty_seen


def test_event_timeline_small_pages_keep_sparse_scanned_members(catalog):
    today = dt.date.today()
    day = today - dt.timedelta(days=1)
    with catalog.write() as db:
        for asset_id in range(1, 26):
            db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?',
                       (contract.civil_key(day.year, day.month, day.day, 12, asset_id), asset_id))
        for asset_id in range(1000, 1080):
            name = f'sparse-{asset_id}.jpg'
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, f'{asset_id:064x}'))
            availability = 'MISSING' if asset_id % 3 == 0 else 'PRESENT'
            db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,?,1,1,?)", (name, name, asset_id, availability))
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(day.year, day.month, day.day, 12, asset_id % 60)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today, include_locations=False)['events'][0]
    def collect(limit):
        result, cursor = [], None
        for _ in range(50):
            page = service.timeline_page(catalog, event['event_id'], cursor=cursor, limit=limit)
            assert len(page['assets']) <= limit
            result.extend(a['asset_id'] for a in page['assets'])
            cursor = page['next_cursor']
            if not cursor:
                return result
        pytest.fail('sparse timeline failed to advance')
    expected = collect(50)
    assert collect(7) == expected
    assert len(expected) == len(set(expected))
    span = service.timeline_page(catalog, event['event_id'], navigation_range=True, position_summary=True)
    assert span['position_total'] == len(expected)
    for index in (0, len(expected) // 2, len(expected) - 1):
        page = service.timeline_page(catalog, event['event_id'], seek_position=index, limit=7,
            position_revision=span['position_revision'], position_read_version=span['read_version'])
        assert page['seek_asset_id'] == expected[index]
        assert [item['asset_id'] for item in page['assets']] == expected[page['position_start']:page['position_start'] + len(page['assets'])]
    first = service.timeline_page(catalog, event['event_id'], limit=1)
    assert [a['asset_id'] for a in first['assets']] == expected[:1]
    inclusive = service.timeline_page(catalog, event['event_id'], anchor=first['assets'][0]['anchor'], limit=1)
    assert [a['asset_id'] for a in inclusive['assets']] == expected[:1]
    last = None
    for _ in range(50):
        page = service.timeline_page(catalog, event['event_id'], cursor=last, limit=7)
        if page['assets']:
            tail_anchor = page['assets'][-1]['anchor']
        last = page['next_cursor']
        if not last:
            break
    else:
        pytest.fail('sparse timeline failed to find tail')
    reverse_ids, before = [], tail_anchor
    for _ in range(50):
        page = service.timeline_page(catalog, event['event_id'], before_cursor=before, limit=7)
        reverse_ids = [a['asset_id'] for a in page['assets']] + reverse_ids
        before = page['previous_cursor']
        if not before:
            break
    else:
        pytest.fail('sparse reverse timeline failed to terminate')
    assert reverse_ids == expected[:-1]


def test_multiday_event_date_navigation_keeps_event_members(catalog):
    today = dt.date.today()
    older, newer = today - dt.timedelta(days=2), today - dt.timedelta(days=1)
    with catalog.write() as db:
        for asset_id in range(1, 26):
            day = older if asset_id <= 12 else newer
            db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?',
                       (contract.civil_key(day.year, day.month, day.day, 23 if day == older else 0,
                                           (30 if day == older else 0) + (asset_id % 3) * 10), asset_id))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    events = service.run(catalog, action='scan', today=today, include_locations=False)['events']
    event = next(item for item in events if item['start_date'] == older.isoformat() and item['end_date'] == newer.isoformat())
    span = service.timeline_page(catalog, event['event_id'], navigation_range=True)
    assert (span['earliest'], span['latest']) == (older.isoformat(), newer.isoformat())
    for day in (older, newer):
        page = service.timeline_page(catalog, event['event_id'], seek_date=day.isoformat(), limit=6)
        target = next(item for item in page['assets'] if item['asset_id'] == page['seek_asset_id'])
        assert target['group_key'] == day.isoformat()
        assert len(page['assets']) <= 6


def test_timeline_timeout_falls_back_to_bounded_paths_and_resumes(catalog, monkeypatch):
    from photo_search.api import photo_events

    day = dt.date.today() - dt.timedelta(days=1)
    with catalog.write() as db:
        for asset_id in range(1, 26):
            db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?',
                       (contract.civil_key(day.year, day.month, day.day, 12, (asset_id % 3) * 10), asset_id))
        db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=25',
                   (contract.civil_key(day.year, day.month, day.day, 12, 20),))
        db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=25")
        db.executemany("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,25,1,1,'MISSING')", [(f'old-{i}.mov', f'old-{i}.mov') for i in range(450)])
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,'new-25.jpg','new-25.jpg',25,1,1,'PRESENT')")
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', include_locations=False)['events'][0]
    with monkeypatch.context() as patch:
        def timeout(*args, **kwargs):
            raise photo_events.EventScanBudgetExceeded()
        patch.setattr(photo_events, 'read_scan_batch', timeout)
        first = service.timeline_page(catalog, event['event_id'])
    assert not first['assets'] and first['next_cursor']
    second = service.timeline_page(catalog, event['event_id'], cursor=first['next_cursor'])
    assert [item['asset_id'] for item in second['assets']] == [25]
    assert second['next_cursor']


def test_display_snapshot_reuses_work_and_invalidates(catalog, monkeypatch):
    import os

    from photo_search.api import photo_events
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    count = {'display': 0, 'load': 0}
    display, load = photo_events._display, service.cache.load
    def track_display(*args):
        count['display'] += 1
        return display(*args)
    def track_load(*args):
        count['load'] += 1
        return load(*args)
    monkeypatch.setattr(photo_events, '_display', track_display)
    monkeypatch.setattr(service.cache, 'load', track_load)
    for _ in range(3):
        result = service.run(catalog, today=today, target_event_id=event['event_id'], include_covers=False)
        result['events'][0]['preview'].append(99999)
        service.members(catalog, event['event_id'], today=today, include_locations=False)
    assert count == {'display': 1, 'load': 1}
    assert 99999 not in service.run(catalog, today=today)['events'][0]['preview']
    path = service.cache.path
    replacement = path.with_name('replacement.json')
    replacement.write_bytes(path.read_bytes())
    os.replace(replacement, path)
    service.run(catalog, today=today, include_locations=False, include_covers=False)
    assert count == {'display': 2, 'load': 2}
    service.run(catalog, action='scan', today=today, include_locations=False, include_covers=False)
    service.run(catalog, today=today, include_locations=False, include_covers=False)
    assert count == {'display': 4, 'load': 4}
    with catalog.write() as db:
        db.execute('UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1')
    assert not service.run(catalog, today=today, include_locations=False, include_covers=False)['events']
    assert count == {'display': 5, 'load': 5}


def test_display_snapshot_oversized_falls_back(catalog, monkeypatch):
    from photo_search.api import photo_events
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    service.run(catalog, action='scan', today=today)
    original = photo_events._display
    def large(*args):
        result = original(*args)
        result['oversized'] = 'x' * (4 * 1_048_576)
        return result
    monkeypatch.setattr(photo_events, '_display', large)
    service.run(catalog, today=today, include_locations=False, include_covers=False)
    assert service._display_snapshot is None
    service.run(catalog, today=today, include_locations=False, include_covers=False)
    assert service._display_snapshot is None


def test_display_snapshot_timing_observation(catalog):
    import json
    import statistics
    import time
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    samples = {'rebuild': [], 'reuse': []}
    for _ in range(30):
        for name in samples:
            if name == 'rebuild':
                service._display_snapshot = None
            start = time.perf_counter_ns()
            result = service.run(catalog, today=today, target_event_id=event['event_id'],
                                 include_locations=False, include_covers=False)
            samples[name].append((time.perf_counter_ns() - start) / 1_000_000)
            assert result['events'][0]['event_id'] == event['event_id']
    print('EVENT_DETAIL_TIMING_MS', json.dumps({name: {'p50': statistics.median(values),
        'p95': sorted(values)[28], 'max': max(values)} for name, values in samples.items()}))


def test_snapshot_does_not_retain_dynamic_locations_or_covers(catalog, monkeypatch):
    from photo_search.places import event_locations
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    event = service.run(catalog, action='scan', today=today, include_locations=False)['events'][0]
    label = ['first']
    def locations(_catalog, _root, events):
        for item in events:
            item['location_summary'] = {'locations': [{'label': label[0]}]}
    monkeypatch.setattr(event_locations, 'summaries', locations)
    first = service.run(catalog, today=today, target_event_id=event['event_id'])['events'][0]
    assert first['location_summary']['locations'][0]['label'] == 'first'
    assert all('location_summary' not in e and 'cover_asset_id' not in e
               and 'manual_cover' not in e for e in service._display_snapshot[1]['events'])
    snapshot = service._display_snapshot
    service.set_cover(catalog, event_id=event['event_id'], asset_id=1)
    label[0] = 'second'
    second = service.run(catalog, today=today, target_event_id=event['event_id'])['events'][0]
    assert second['manual_cover'] is True and second['cover_asset_id'] == 1
    assert service._display_snapshot is snapshot
    assert second['location_summary']['locations'][0]['label'] == 'second'
    assert all('location_summary' not in e and 'cover_asset_id' not in e
               and 'manual_cover' not in e for e in service._display_snapshot[1]['events'])


def test_multi_event_pages_performance_and_snapshot_memory(catalog, monkeypatch):
    import json
    import statistics
    import time
    import tracemalloc

    from photo_search.api import photo_events
    from photo_search.api.photo_events_cache import snapshot_binding

    today = dt.date.today()
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    state = photo_events._new_state(today)
    expected = []
    with catalog.write() as db:
        for n in range(3):
            day = today - dt.timedelta(days=n + 1)
            start = contract.civil_key(day.year, day.month, day.day, 12)
            ids = list(range(1000 + n * 120, 1120 + n * 120))
            for i, asset_id in enumerate(ids):
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, f'{asset_id:064x}'))
                db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,?,1,1,'PRESENT')", (f'{asset_id}.jpg', f'{asset_id}.jpg', asset_id))
                db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, start + i * 1000))
            state['accumulator']['events'].append({'kind': 'activity', 'start': start, 'end': start + 120000, 'count': 120, 'preview': ids[:24]})
            expected.append(set(ids))
    state['complete'] = True
    assert photo_events._valid_state(state, today)
    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    assert service.cache.save(binding, state)
    calls = {'display': 0, 'load': 0}
    original_display, original_load = photo_events._display, service.cache.load
    def tracked_display(*args):
        calls['display'] += 1
        return original_display(*args)
    def tracked_load(*args):
        calls['load'] += 1
        return original_load(*args)
    monkeypatch.setattr(photo_events, '_display', tracked_display)
    monkeypatch.setattr(service.cache, 'load', tracked_load)
    tracemalloc.start()
    before, _ = tracemalloc.get_traced_memory()
    listing = service.run(catalog, include_locations=False, include_covers=False)
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    events = listing['events']
    assert len(events) == 3
    for event, ids in zip(events, expected):
        first = service.timeline_page(catalog, event['event_id'])
        second = service.timeline_page(catalog, event['event_id'], cursor=first['next_cursor'])
        assert len(first['assets']) == len(second['assets']) == 50
        first_ids = {a['asset_id'] for a in first['assets']}
        second_ids = {a['asset_id'] for a in second['assets']}
        assert first_ids.isdisjoint(second_ids) and first_ids | second_ids <= ids
        members = service.members(catalog, event['event_id'], include_locations=False)
        assert len(members['assets']) == 100 and members['next_cursor']
        tail = service.members(catalog, event['event_id'], cursor=members['next_cursor'], include_locations=False)
        first_ids = {item['asset_id'] for item in members['assets']}
        tail_ids = {item['asset_id'] for item in tail['assets']}
        assert first_ids.isdisjoint(tail_ids) and first_ids | tail_ids == ids
    assert calls == {'display': 1, 'load': 1}
    samples = {'rebuild': [], 'reuse': []}
    for _ in range(30):
        for name in samples:
            if name == 'rebuild':
                service._display_snapshot = None
            event = events[_ % len(events)]
            start = time.perf_counter_ns()
            first = service.timeline_page(catalog, event['event_id'])
            if name == 'rebuild':
                service._display_snapshot = None
            second = service.timeline_page(catalog, event['event_id'], cursor=first['next_cursor'])
            samples[name].append((time.perf_counter_ns() - start) / 1_000_000)
            assert len(first['assets']) == len(second['assets']) == 50
            pair = ([a['asset_id'] for a in first['assets']], [a['asset_id'] for a in second['assets']])
            if name == 'rebuild':
                expected_pair = pair
            else:
                assert pair == expected_pair
    assert calls == {'display': 61, 'load': 61}
    from pathlib import Path
    evidence_path = Path('test-results/events-detail-multipage-samples.json')
    evidence_path.parent.mkdir(exist_ok=True)
    evidence_path.write_text(json.dumps(samples), encoding='utf-8')
    print('EVENT_MULTI_PAGE_EVIDENCE', json.dumps({'events': len(events), 'assets': 360,
        'snapshot_retained_bytes_delta': current-before, 'snapshot_peak_bytes_delta': peak-before,
        'snapshot_json_bytes': len(json.dumps(service._display_snapshot[1], ensure_ascii=False, separators=(',', ':')).encode()),
        'timing_ms': {name: {'p50': statistics.median(values), 'p95': sorted(values)[28], 'max': max(values)}
                      for name, values in samples.items()}, 'display_calls': calls['display'], 'load_calls': calls['load']}))


def test_large_display_snapshot_memory_observation(catalog):
    import json
    import tracemalloc
    from pathlib import Path

    from photo_search.api import photo_events
    from photo_search.api.photo_events_cache import snapshot_binding
    today = dt.date.today()
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    state = photo_events._new_state(today)
    day = today - dt.timedelta(days=1)
    start = contract.civil_key(day.year, day.month, day.day)
    state['accumulator']['events'] = [
        {'kind': 'activity', 'start': start + i * 2000, 'end': start + i * 2000 + 1000,
         'count': 24, 'preview': list(range(1, 25))} for i in range(10000)]
    assert photo_events._valid_state(state, today)
    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    assert service.cache.save(binding, state)
    del state
    tracemalloc.start()
    base, _ = tracemalloc.get_traced_memory()
    with catalog.read_snapshot() as db:
        result = service._read_display(binding, today)
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert len(result['events']) == 10000 and service._display_snapshot is not None
    size = len(json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode())
    evidence = {'events': 10000, 'json_bytes': size, 'retained_traced_bytes': current-base,
                'peak_traced_bytes': peak-base}
    target = Path('test-results/events-detail-memory.json')
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(evidence), encoding='utf-8')
    print('EVENT_MEMORY_EVIDENCE', json.dumps(evidence))


def test_real_manual_location_remains_live_in_warm_snapshot(catalog):
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    event = service.run(catalog, action='scan', today=today, include_locations=False)['events'][0]
    asset_id = event['preview'][0]
    with catalog.write() as db:
        place_id = db.execute("INSERT INTO places(kind,canonical_name,normalized_name,origin,lifecycle,revision,created_at,updated_at) VALUES('city','First City','first city','USER','ACTIVE',1,1,1)").lastrowid
        db.execute("INSERT INTO place_operations(operation_id,request_id,payload_sha256,operation_type,operation_revision,actor,atomic,status,created_at,committed_at) VALUES('op-loc','req-loc',?,'ASSIGN',1,'LOCAL_USER',1,'COMMITTED',1,1)", ('a' * 64,))
        db.execute("INSERT INTO asset_place_assignments(asset_id,assignment_id,place_id,mode,origin,manual_lock,revision,record_state,actor,operation_id,created_at,updated_at) VALUES(?,'asg-loc',?,'MANUAL_ASSIGNED','MANUAL',1,1,'ACTIVE','LOCAL_USER','op-loc',1,1)", (asset_id, place_id))
    first = service.run(catalog, today=today, target_event_id=event['event_id'], include_covers=False)['events'][0]
    assert first['location_summary']['locations'] == [{'label': 'First City', 'source': 'MANUAL'}]
    snapshot = service._display_snapshot
    with catalog.write() as db:
        db.execute("UPDATE places SET canonical_name='Second City',normalized_name='second city' WHERE place_id=?", (place_id,))
    second = service.run(catalog, today=today, target_event_id=event['event_id'], include_covers=False)['events'][0]
    assert second['location_summary']['locations'] == [{'label': 'Second City', 'source': 'MANUAL'}]
    assert service._display_snapshot is snapshot
    assert 'location_summary' not in snapshot[1]['events'][0]


def test_older_scan_continues_past_three_years_in_ninety_day_windows(catalog):
    today = dt.date(2024, 5, 2)
    with catalog.write() as db:
        asset_id = 99999
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, f'{asset_id:064x}'))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,'oldest.jpg','oldest.jpg',?,1,1,'PRESENT')", (asset_id,))
        db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(2010, 1, 1)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    result = service.run(catalog, action='scan', today=today, include_locations=False)
    low = result['range_start']
    for _ in range(12):
        result = service.run(catalog, action='older', today=today, include_locations=False)
        assert result['complete'] and result['range_start'] < low
        low = result['range_start']
    assert result['can_scan_older'] and not result['full_history']
    repeat = service.run(catalog, action='older', today=today, include_locations=False)
    assert repeat['range_start'] < low


def test_daily_routine_summaries_survive_persistent_reload(catalog):
    today = dt.date(2024, 5, 2)
    with catalog.write() as db:
        db.execute('DELETE FROM asset_geo_facts')
        for asset_id in range(1, 26):
            day = today - dt.timedelta(days=1 + (asset_id % 3))
            key = contract.civil_key(day.year, day.month, day.day, 12, (asset_id % 3) * 10)
            db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?', (key, asset_id))
            digest = db.execute('SELECT sha256 FROM assets WHERE asset_id=?', (asset_id,)).fetchone()[0]
            db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(?,?,?,1,'VALID','EXIF_GPS','test',?,'{}',30,120,'WGS84',1,1)", (asset_id, f'geo-routine-{asset_id}', digest, digest))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    result = service.run(catalog, action='scan', today=today, include_locations=False)
    assert result['complete']
    from photo_search.api.photo_events_cache import snapshot_binding
    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    state = service.cache.load(binding)
    assert not state['accumulator']['routine_days']
    window = state['routine_windows'][str(state['low'])]
    assert window['complete'] and len(window['daily']) == 3
    assert state['accumulator']['day']['gps_count'] > 0
    restored = EventDiscovery(catalog.db_path, catalog.data_root).run(catalog, today=today, include_locations=False)
    assert restored['complete'] and restored['progress'] == result['progress']
    assert restored['events'] == result['events']


def test_malformed_routine_summary_is_rejected(catalog):
    from photo_search.api import photo_events
    from photo_search.api.photo_events_cache import snapshot_binding
    today = dt.date(2024, 5, 2)
    with catalog.write() as db:
        for asset_id in range(1, 26):
            day = today - dt.timedelta(days=1 + (asset_id % 3))
            db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?',
                       (contract.civil_key(day.year, day.month, day.day, 12), asset_id))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    result = service.run(catalog, action='scan', today=today, include_locations=False)
    assert result['complete']
    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    state = service.cache.load(binding)
    assert photo_events._valid_state(state, today)
    state['routine_windows'][str(state['low'])]['daily'][0][0] = -1
    assert not photo_events._valid_state(state, today)


def test_quality_suppression_is_recoverable_and_applies_to_event_consumers(catalog):
    from photo_search.api.photo_events_ignored import KEPT_PREFIX, PREFIX
    today = dt.date.today()
    day = today - dt.timedelta(days=1)
    with catalog.write() as db:
        db.execute('DELETE FROM asset_geo_facts')
        for asset_id in range(1, 26):
            db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?',
                       (contract.civil_key(day.year, day.month, day.day, 12, (asset_id % 3) * 10), asset_id))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    result = service.run(catalog, action='scan', today=today, include_locations=False)
    assert result['complete'] and not result['events'] and len(result['suppressed_events']) == 1
    candidate = result['suppressed_events'][0]
    assert candidate['suppression_reason'] == 'gps_insufficient'
    with pytest.raises(ApiError) as error:
        service.detail(catalog, candidate['event_id'])
    assert error.value.code == 'PHOTO_EVENTS_STALE'
    assert service.restore_suppressed(catalog, candidate['event_id'])['restored']
    visible = service.run(catalog, today=today, include_locations=False)
    assert len(visible['events']) == 1 and not visible['suppressed_events']
    assert service.detail(catalog, candidate['event_id'])['event']['count'] == 25
    assert len(service.members(catalog, candidate['event_id'], today=today, include_locations=False)['assets']) == 25
    service.hide(catalog, candidate['event_id'])
    identity = f"{candidate['start']}:{candidate['end']}"
    assert catalog.read_one('SELECT 1 FROM metadata WHERE key=?', (KEPT_PREFIX + identity,)) is None
    assert catalog.read_one('SELECT 1 FROM metadata WHERE key=?', (PREFIX + identity,)) is not None
    assert service.restore_ignored(catalog, identity)['restored']
    assert service.detail(catalog, candidate['event_id'])['event']['count'] == 25


def test_scan_filters_repeated_place_but_preserves_large_special_activity(catalog):
    today = dt.date.today()
    with catalog.write() as db:
        for occurrence in range(8):
            day = today - dt.timedelta(days=1 + occurrence * 4)
            count = 70 if occurrence == 0 else 24
            for i in range(count):
                asset_id = 10000 + occurrence * 100 + i
                digest = f'{asset_id:064x}'
                name = f'place-{asset_id}.jpg'
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, digest))
                db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,?,1,1,'PRESENT')", (name, name, asset_id))
                db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(day.year, day.month, day.day, 12, (i % 3) * 10)))
                db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(?,?,?,1,'VALID','EXIF_GPS','test',?,'{}',30,120,'WGS84',1,1)", (asset_id, f'place-geo-{asset_id}', digest, digest))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    result = service.run(catalog, action='scan', today=today, include_locations=False)
    assert result['complete']
    assert any(event['count'] == 70 for event in result['events'])
    assert sum(event['suppression_reason'] == 'frequent_place' for event in result['suppressed_events']) == 7
    again = EventDiscovery(catalog.db_path, catalog.data_root).run(catalog, today=today, include_locations=False)
    assert again['events'] == result['events'] and again['suppressed_events'] == result['suppressed_events']


def test_manual_keep_failure_rolls_back_ignore_decision(catalog):
    import sqlite3

    from photo_search.api.photo_events_ignored import KEPT_PREFIX, PREFIX
    today = dt.date.today()
    day = today - dt.timedelta(days=1)
    with catalog.write() as db:
        db.execute('DELETE FROM asset_geo_facts')
        for asset_id in range(1, 26):
            db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=?',
                       (contract.civil_key(day.year, day.month, day.day, 12, (asset_id % 3) * 10), asset_id))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today, include_locations=False)['suppressed_events'][0]
    service.restore_suppressed(catalog, event['event_id'])
    service.hide(catalog, event['event_id'])
    identity = f"{event['start']}:{event['end']}"
    with catalog.write() as db:
        db.execute("CREATE TRIGGER reject_keep BEFORE INSERT ON metadata WHEN NEW.key LIKE 'photo_event_kept_v1:%' BEGIN SELECT RAISE(ABORT, 'injected'); END")
    with pytest.raises(sqlite3.IntegrityError):
        service.restore_ignored(catalog, identity)
    assert catalog.read_one('SELECT 1 FROM metadata WHERE key=?', (PREFIX + identity,)) is not None
    assert catalog.read_one('SELECT 1 FROM metadata WHERE key=?', (KEPT_PREFIX + identity,)) is None
    with catalog.write() as db:
        db.execute('DROP TRIGGER reject_keep')
    assert service.restore_ignored(catalog, identity)['restored']


def test_history_probe_timeout_never_claims_full_history(catalog, monkeypatch):
    from photo_search.api import photo_events
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    original = photo_events.next_scan_candidate
    def timeout_older(connection, low, high, *args, **kwargs):
        if low == 0:
            raise photo_events.EventScanBudgetExceeded()
        return original(connection, low, high, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(photo_events, 'next_scan_candidate', timeout_older)
        result = service.run(catalog, action='scan', today=today, include_locations=False)
        assert result['complete'] and result['can_scan_older'] and not result['full_history']
        assert result['paused_reason'] == 'budget'
    resumed = EventDiscovery(catalog.db_path, catalog.data_root).run(catalog, action='scan', today=today, include_locations=False)
    assert resumed['complete'] and resumed['full_history'] and not resumed['can_scan_older']


def test_history_probe_detects_earlier_records_and_finishes_at_oldest(catalog):
    today = dt.date(2024, 5, 2)
    with catalog.write() as db:
        asset_id = 99999
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, f'{asset_id:064x}'))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,'oldest.jpg','oldest.jpg',?,1,1,'PRESENT')", (asset_id,))
        db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(2023, 12, 1)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    recent = service.run(catalog, action='scan', today=today, include_locations=False)
    assert recent['complete'] and recent['can_scan_older'] and not recent['full_history']
    older = service.run(catalog, action='older', today=today, include_locations=False)
    assert older['complete'] and older['full_history'] and not older['can_scan_older']
    assert older['progress']['checked_assets'] == recent['progress']['checked_assets'] + 1
    restored = EventDiscovery(catalog.db_path, catalog.data_root).run(catalog, today=today, include_locations=False)
    assert restored['full_history'] and restored['progress'] == older['progress']


def test_history_exhaustion_is_invalidated_when_library_revision_changes(catalog):
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    done = service.run(catalog, action='scan', today=today, include_locations=False)
    assert done['full_history'] and not done['can_scan_older']
    with catalog.write() as db:
        asset_id = 99999
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, f'{asset_id:064x}'))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,'oldest.jpg','oldest.jpg',?,1,1,'PRESENT')", (asset_id,))
        db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(2023, 12, 1)))
        db.execute('UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1')
    refreshed = service.run(catalog, action='scan', today=today, include_locations=False)
    assert refreshed['complete'] and not refreshed['full_history'] and refreshed['can_scan_older']
    older = service.run(catalog, action='older', today=today, include_locations=False)
    assert older['full_history'] and older['progress']['checked_assets'] == refreshed['progress']['checked_assets'] + 1


def test_older_history_probe_timeout_runs_once_per_request(catalog, monkeypatch):
    from photo_search.api import photo_events
    from photo_search.api.photo_events_cache import snapshot_binding
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=today, include_locations=False)['complete']
    with catalog.read_snapshot() as db:
        binding = snapshot_binding(db, catalog.db_path, catalog.data_root)
    state = service.cache.load(binding)
    state['history_exhausted'] = None
    assert service.cache.save(binding, state)
    count = 0
    def timeout(*args, **kwargs):
        nonlocal count
        count += 1
        raise photo_events.EventScanBudgetExceeded()
    monkeypatch.setattr(photo_events, 'next_scan_candidate', timeout)
    result = service.run(catalog, action='older', today=today, include_locations=False)
    assert result['paused_reason'] == 'budget' and not result['full_history']
    assert count == 1


def test_simplified_adapter_preserves_event_detail_cover_and_ignore(catalog):
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    result = service.run(catalog, action='scan', today=today)
    assert result['complete'] and len(result['events']) == 1
    event = result['events'][0]
    page = service.members(catalog, event['event_id'], today=today, include_locations=False)
    assert len(page['assets']) == 25 and event['count'] == 25
    assert service.set_cover(catalog, event_id=event['event_id'], asset_id=1)['cover_asset_id'] == 1
    assert service.hide(catalog, event['event_id'])['hidden']
    assert service.run(catalog, today=today)['events'] == []
    identity = f"{event['start']}:{event['end']}"
    assert service.restore_ignored(catalog, identity)['restored']
    assert len(service.run(catalog, today=today)['events']) == 1


def test_simplified_adapter_rechecks_prepared_collection_before_write(catalog):
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=dt.date(2024, 5, 2))['events'][0]
    prepared = service.prepare_save(catalog, event['event_id'])
    assert len(prepared['asset_ids']) == 25
    service.hide(catalog, event['event_id'])
    with pytest.raises(ApiError) as error:
        service.commit_save(catalog, event_id=event['event_id'], prepared=prepared, name='kept safe',
                            request_id='simple-stale-save', request_payload_hash='hash', auth_session_hash='session')
    assert error.value.code == 'PHOTO_EVENTS_STALE'
    assert catalog.read_one('SELECT COUNT(*) FROM photo_collections')[0] == 0


def test_simplified_adapter_saves_exact_members(catalog):
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=dt.date(2024, 5, 2))['events'][0]
    prepared = service.prepare_save(catalog, event['event_id'])
    result = service.commit_save(catalog, event_id=event['event_id'], prepared=prepared, name='event collection',
                                 request_id='simple-save-1', request_payload_hash='hash', auth_session_hash='session')
    assert result and catalog.read_one('SELECT COUNT(*) FROM photo_collections')[0] == 1
    assert catalog.read_one('SELECT COUNT(*) FROM photo_collection_members')[0] == 25


def test_simplified_adapter_reuses_display_and_refreshes_manual_cover(catalog, monkeypatch):
    from photo_search.api import photo_events
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date(2024, 5, 2)
    initial = service.run(catalog, action='scan', today=today)
    event = initial['events'][0]
    original = photo_events._display
    calls = []

    def record(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(photo_events, '_display', record)
    service.run(catalog, today=today)
    service.run(catalog, today=today)
    assert calls == []
    service.set_cover(catalog, event_id=event['event_id'], asset_id=1)
    calls.clear()
    result = service.run(catalog, today=today)
    assert result['events'][0]['cover_asset_id'] == 1
    # The write uses the real current day while this fixture pins 2024, so it
    # may invalidate the old-day memo once. Repeated reads must then be warm.
    assert len(calls) <= 1
    calls.clear()
    service.run(catalog, today=today)
    assert calls == []


def test_simplified_adapter_continues_partial_legacy_scan(catalog, monkeypatch):
    from photo_search.api import photo_events
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    today = dt.date(2024, 5, 2)
    legacy = EventDiscovery(catalog.db_path, catalog.data_root)
    original = photo_events.read_scan_batch
    with monkeypatch.context() as patch:
        def one(db, low, high, **kwargs):
            return original(db, low, high, limit=1, **kwargs)
        patch.setattr(photo_events, 'read_scan_batch', one)
        first = legacy.run(catalog, action='scan', today=today)
    assert not first['complete'] and first['progress']['checked_assets'] == 1
    adapter = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    result = adapter.run(catalog, action='scan', today=today)
    assert result['complete'] and result['events'][0]['count'] == 25
    assert result['legacy_pending'] and not adapter.simple.path.exists()
    next_result = adapter.run(catalog, today=today)
    assert next_result['events'][0]['count'] == 25


def test_simplified_adapter_requires_confirmation_for_unverifiable_legacy(catalog):
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    service.cache.path.parent.mkdir(parents=True, exist_ok=True)
    service.cache.path.write_bytes(b'{damaged')
    result = service.run(catalog, today=dt.date(2024, 5, 2))
    assert result['requires_rebuild'] and result['updating'] and result['events'] == []
    assert service.cache.path.read_bytes() == b'{damaged'
    with pytest.raises(ApiError):
        service.start_full(catalog, confirmed=False)
    assert service.start_full(catalog, confirmed=True)['started']
    assert service.cache.path.read_bytes() == b'{damaged'


def test_simplified_confirmed_rebuild_preserves_mismatched_or_corrupt_cache(catalog):
    import sqlite3

    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    service.run(catalog, action='scan', today=dt.date(2024, 5, 2))
    with service.simple._cache() as cache:
        cache.execute("UPDATE event_cache_meta SET binding='different'")
    assert service.run(catalog)['requires_rebuild']
    assert service.start_full(catalog, confirmed=True)['started']
    preserved = list(service.simple.path.parent.glob('photo-events-simple.preserved-*.db'))
    assert len(preserved) == 1 and preserved[0].is_file()
    with sqlite3.connect(preserved[0]) as old:
        assert old.execute('SELECT binding FROM event_cache_meta').fetchone()[0] == 'different'


def test_simplified_confirmed_rebuild_preserves_malformed_snapshot(catalog):
    import sqlite3

    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    service.run(catalog, action='scan', today=dt.date(2024, 5, 2))
    with service.simple._cache() as cache:
        cache.execute("UPDATE simple_snapshot SET payload=x'7b' WHERE singleton=1")
    service.simple._memo = None
    assert service.run(catalog)['requires_rebuild']
    assert service.start_full(catalog, confirmed=True)['started']
    preserved = list(service.simple.path.parent.glob('photo-events-simple.preserved-*.db'))
    assert len(preserved) == 1
    with sqlite3.connect(preserved[0]) as old:
        assert old.execute('SELECT payload FROM simple_snapshot').fetchone()[0] == b'{'
    for _ in range(10):
        result = service.run(catalog, action='scan')
        if result['complete']:
            break
    assert result['complete'] and not result['updating']


def test_simplified_memo_never_hides_another_instance_rebuild(catalog):
    from photo_search.api.photo_events_day_store import DayStoreError
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    today = dt.date(2024, 5, 2)
    first = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert first.run(catalog, action='scan', today=today)['complete']
    first.run(catalog, today=today)
    key, result = first.simple._memo
    other = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    other.simple.start_full(catalog, today=today, confirmed=True)
    # Simulate a concurrent writer committing between rendering and the
    # first instance's final file-identity read.
    first.simple._memo = ((*key[:4], first.simple._identity()), result)
    with catalog.read_snapshot() as source:
        with pytest.raises(DayStoreError, match='being updated'):
            first.simple.current_display(source, today=today)


def test_simplified_confirmed_rebuild_preserves_wrong_snapshot_generation(catalog):
    import sqlite3

    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    service.run(catalog, action='scan', today=dt.date(2024, 5, 2))
    with service.simple._cache() as cache:
        cache.execute("UPDATE simple_snapshot SET generation='other' WHERE singleton=1")
    service.simple._memo = None
    assert service.run(catalog)['requires_rebuild']
    assert service.start_full(catalog, confirmed=True)['started']
    preserved = list(service.simple.path.parent.glob('photo-events-simple.preserved-*.db'))
    assert len(preserved) == 1
    with sqlite3.connect(preserved[0]) as old:
        assert old.execute('SELECT generation FROM simple_snapshot').fetchone()[0] == 'other'
    assert service.run(catalog, action='scan')['complete']


@pytest.mark.parametrize('corrupt_payload', [b'{', b'{"scanned":1e999}'])
def test_simplified_rebuild_clears_corrupt_partial_day_in_batches(catalog, corrupt_payload):
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    today = dt.date.today()
    service.run(catalog, action='scan', today=today)
    with service.simple._cache() as cache:
        cache.executemany('INSERT OR REPLACE INTO event_day_build VALUES(?,0,1,?)',
                          [(day, b'{}') for day in range(401)])
        cache.execute('INSERT INTO event_day_build VALUES(999999,0,0,?)', (corrupt_payload,))
    service.simple.start_full(catalog, today=today, confirmed=True)
    with catalog.read_snapshot() as source, service.simple._cache() as cache:
        assert service.simple._step(cache, source, today=today)['phase'] == 'clear_full'
        assert cache.execute('SELECT 1 FROM event_day_build WHERE day=999999').fetchone()
        state = service.simple._view(cache, source, today=today)
        assert state['updating'] and state['update_progress']['phase'] == 'prepare'
    for _ in range(20):
        result = service.run(catalog, action='scan', today=today)
        if result['complete']:
            break
    assert result['complete'] and not result['updating']


def test_simplified_output_matches_existing_v8_for_same_photos(catalog, tmp_path):
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    today = dt.date(2024, 5, 2)
    old = EventDiscovery(catalog.db_path, catalog.data_root).run(
        catalog, action='scan', today=today, include_locations=False, include_covers=False)
    new = SimpleEventDiscovery(catalog.db_path, tmp_path / 'separate-cache').run(
        catalog, action='scan', today=today, include_locations=False, include_covers=False)
    fields = ('kind', 'start', 'end', 'count', 'preview')
    def values(result, category):
        return [tuple(event[field] for field in fields) for event in result[category]]
    assert values(new, 'events') == values(old, 'events')
    assert values(new, 'suppressed_events') == values(old, 'suppressed_events')
    assert new['progress']['eligible_photos'] == old['progress']['eligible_photos']


def test_simplified_controls_report_unready_time_index(catalog, monkeypatch):
    from photo_search.api.photo_events_cache import EventTimeNotReady
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    def unready(*args, **kwargs):
        raise EventTimeNotReady()
    for name, invoke in (
        ('set_paused', lambda: service.set_paused(catalog, paused=True)),
        ('start_full', lambda: service.start_full(catalog, confirmed=True)),
        ('prepare_write', lambda: service.hide(catalog, 'synthetic')),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(service.simple, name, unready)
            with pytest.raises(ApiError) as error:
                invoke()
            assert error.value.code == 'PHOTO_EVENTS_TIME_PENDING'


def test_stable_routine_window_calendar_boundaries():
    from photo_search.api.photo_events_rules import routine_window

    anchor = dt.date(2024, 3, 1).toordinal() - 1
    for day in range(anchor - 365, anchor + 366):
        low, high = routine_window(day, anchor)
        assert low <= day < high and high - low == 90
        assert routine_window(low, anchor) == (low, high)
        assert routine_window(high, anchor) == (high, high + 90)
        assert routine_window(low - 1, anchor) == (low - 90, low)
    assert routine_window(anchor, anchor) == (anchor, anchor + 90)
    assert routine_window(anchor - 1, anchor) == (anchor - 90, anchor)
    assert routine_window(dt.date(2000, 2, 29).toordinal() - 1, anchor)[0] % 90 == anchor % 90


def test_simple_replay_keeps_windows_stable_and_includes_new_window(catalog):
    import json

    from photo_search.api import photo_events_simple_replay
    from photo_search.api.photo_events_rules import DAY_MS
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    start = dt.date(2024, 5, 2)
    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=start)['complete']
    with service.simple._cache() as cache:
        initial = json.loads(cache.execute('SELECT payload FROM simple_snapshot').fetchone()[0])
        anchor = cache.execute('SELECT anchor FROM event_cache_meta').fetchone()[0]
        assert anchor == start.toordinal() == initial['routine_anchor_day']
        original = initial['routine_windows']
        scanned = cache.execute('SELECT day,revision,payload FROM event_day_build ORDER BY day').fetchall()
    for offset in (1, 7, 90):
        day = start + dt.timedelta(days=offset)
        with catalog.read_snapshot() as source, service.simple._cache() as cache:
            photo_events_simple_replay.start(cache, source, today=day)
        result = service.run(catalog, action='scan', today=day)
        assert result['complete']
        with service.simple._cache() as cache:
            state = json.loads(cache.execute('SELECT payload FROM simple_snapshot').fetchone()[0])
            assert state['routine_anchor_day'] == anchor
            assert state['routine_windows'] == original
            assert cache.execute('SELECT day,revision,payload FROM event_day_build ORDER BY day').fetchall() == scanned
    # The day after initial publication is the first day of the new window.
    new_day = start + dt.timedelta(days=1)
    with catalog.write() as db:
        for asset_id in range(101, 126):
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, f'{asset_id:064x}'))
            db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,?,1,1,'PRESENT')", (f'n{asset_id}.jpg', f'n{asset_id}.jpg', asset_id))
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(2024, 5, 3, 12, (asset_id % 3) * 10)))
    result = service.run(catalog, action='scan', today=start + dt.timedelta(days=90))
    assert result['complete']
    with service.simple._cache() as cache:
        state = json.loads(cache.execute('SELECT payload FROM simple_snapshot').fetchone()[0])
        assert state['routine_windows'][str(anchor * DAY_MS)]['daily'][0][0] == new_day.toordinal() - 1
        assert all(state['routine_windows'][key] == value for key, value in original.items())
    assert any(e['count'] == 25 for e in result['events'] + result['suppressed_events'])


def test_simple_anchor_upgrade_and_full_rebuild_preserve_alignment(catalog):
    import json

    from photo_search.api.photo_events_day_store import DayStoreError
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    today = dt.date(2024, 5, 2)
    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=today)['complete']
    with service.simple._cache() as cache:
        state = json.loads(cache.execute('SELECT payload FROM simple_snapshot').fetchone()[0])
        del state['routine_anchor_day']
        cache.execute('UPDATE simple_snapshot SET payload=?', (json.dumps(state).encode(),))
        cache.execute('UPDATE event_cache_meta SET anchor=NULL')
    service.run(catalog, today=today + dt.timedelta(days=7))
    assert service.run(catalog, today=today + dt.timedelta(days=7))['complete']
    with service.simple._cache() as cache:
        assert cache.execute('SELECT anchor FROM event_cache_meta').fetchone()[0] == today.toordinal()
    service.simple.start_full(catalog, today=today + dt.timedelta(days=7), confirmed=True)
    assert service.run(catalog, action='scan', today=today + dt.timedelta(days=7))['complete']
    with service.simple._cache() as cache:
        assert cache.execute('SELECT anchor FROM event_cache_meta').fetchone()[0] == today.toordinal()
        cache.execute('UPDATE event_cache_meta SET anchor=-1')
    with pytest.raises(DayStoreError, match='invalid window anchor'):
        service.simple.run(catalog, today=today + dt.timedelta(days=7))
    service.simple.start_full(catalog, today=today + dt.timedelta(days=7), confirmed=True)
    with service.simple._cache() as cache:
        assert cache.execute('SELECT anchor FROM event_cache_meta').fetchone()[0] == today.toordinal()
    assert service.run(catalog, action='scan', today=today + dt.timedelta(days=7))['complete']


def test_simple_clock_advance_without_changes_does_not_replay(catalog, monkeypatch):
    from photo_search.api import photo_events_simple_replay, photo_events_simple_update
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    today = dt.date(2024, 5, 2)
    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=today)['complete']
    def unexpected(*args, **kwargs):
        pytest.fail('unchanged calendar triggered replay or daily scanning')
    monkeypatch.setattr(photo_events_simple_replay, 'start', unexpected)
    monkeypatch.setattr(photo_events_simple_update, 'scan_day_step', unexpected)
    for offset in (1, 7, 90):
        assert service.run(catalog, action='scan', today=today + dt.timedelta(days=offset))['complete']


def test_simple_upgrade_restarts_old_replay_and_keeps_published_data(catalog):
    import json

    from photo_search.api import photo_events_simple_replay
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    today = dt.date(2024, 5, 2)
    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=today)['complete']
    with catalog.read_snapshot() as source, service.simple._cache() as cache:
        state = json.loads(cache.execute('SELECT payload FROM simple_snapshot').fetchone()[0])
        del state['routine_anchor_day']
        cache.execute('UPDATE simple_snapshot SET payload=?', (json.dumps(state).encode(),))
        photo_events_simple_replay.start(cache, source, today=today + dt.timedelta(days=1))
        cache.execute('UPDATE event_cache_meta SET anchor=NULL')
        before = cache.execute('SELECT day,revision,payload FROM event_day_build').fetchall()
    with catalog.read_snapshot() as source, service.simple._cache() as cache:
        service.simple._prepare(cache, source, today=today + dt.timedelta(days=1))
        assert cache.execute('SELECT anchor FROM event_cache_meta').fetchone()[0] == today.toordinal()
        assert cache.execute('SELECT 1 FROM simple_replay').fetchone() is None
        assert cache.execute('SELECT phase FROM simple_update').fetchone()[0] == 'ready'
        assert cache.execute('SELECT day,revision,payload FROM event_day_build').fetchall() == before
        assert json.loads(cache.execute('SELECT payload FROM simple_snapshot').fetchone()[0]) == state
    assert service.run(catalog, action='scan', today=today + dt.timedelta(days=1))['complete']


def test_simple_publication_reuses_validated_snapshot_in_same_transaction(catalog, monkeypatch):
    from photo_search.api import photo_events_simple_store
    from photo_search.api.photo_events_simple_service import SimpleEventService

    today = dt.date(2024, 5, 2)
    service = SimpleEventService(catalog.db_path, catalog.data_root)
    reads = []
    original = photo_events_simple_store.read

    def counted(*args):
        result = original(*args)
        reads.append(result[0])
        return result

    monkeypatch.setattr(photo_events_simple_store, 'read', counted)
    first = service.run(catalog, today=today, scan=True)
    assert first['complete'] and len(first['events']) == 1
    assert reads == ['empty']
    restarted = SimpleEventService(catalog.db_path, catalog.data_root).run(catalog, today=today)
    assert restarted['events'] == first['events']
    assert reads == ['empty', 'current']


@pytest.mark.parametrize('trigger', ['SELECT payload FROM event_raw_candidate',
                                     'UPDATE simple_tracking SET watermark', 'render'])
def test_cancel_during_event_publication_preserves_previous_snapshot(catalog, monkeypatch, trigger):
    import threading

    from photo_search.api.photo_events_scan import EventScanInterrupted
    from photo_search.api.photo_events_simple_service import SimpleEventService

    today = dt.date(2024, 5, 2)
    service = SimpleEventService(catalog.db_path, catalog.data_root)
    first = service.run(catalog, today=today, scan=True)
    cancel = threading.Event()
    tomorrow = today + dt.timedelta(days=1)
    with catalog.write() as db:
        db.execute('UPDATE asset_effective_times SET effective_time_sort=effective_time_sort+1 WHERE asset_id=1')
    with catalog.read_snapshot() as source, service._cache() as cache:
        previous = cache.execute('SELECT * FROM simple_snapshot').fetchone()
        tracking = cache.execute('SELECT * FROM simple_tracking').fetchone()
        for _ in range(50):
            if cache.execute('SELECT phase FROM simple_replay').fetchone() == ('publish',):
                break
            service._step(cache, source, today=tomorrow)
        else:
            pytest.fail('never reached publication')
        target = cache.execute('SELECT target FROM simple_update').fetchone()[0]
        assert target > tracking[2]

    def interrupt(sql):
        if trigger in sql:
            cancel.set()

    if trigger == 'render':
        original = service._view

        def interrupted_view(*args, **kwargs):
            result = original(*args, **kwargs)
            cancel.set()
            return result

        with monkeypatch.context() as patch:
            patch.setattr(catalog, '_catalog_cancel_event', cancel, raising=False)
            patch.setattr(service, '_view', interrupted_view)
            with pytest.raises(EventScanInterrupted):
                service.run(catalog, today=tomorrow, scan=True)
    else:
        with pytest.raises(EventScanInterrupted), catalog.read_snapshot() as source, service._cache() as cache:
            cache.set_trace_callback(interrupt)
            service._step(cache, source, today=tomorrow, cancelled=cancel, limit=400)
    assert cancel.is_set()
    with service._cache() as cache:
        assert cache.execute('SELECT * FROM simple_snapshot').fetchone() == previous
        assert cache.execute('SELECT * FROM simple_tracking').fetchone() == tracking
        assert cache.execute('SELECT phase FROM simple_update').fetchone() == ('ready',)
        assert cache.execute('SELECT phase FROM simple_replay').fetchone() == ('publish',)
    # Asset 1 moved just past the other middle timestamps, changing the preview only.
    assert first['events'][0]['preview'] == [23, 25, 24]
    expected = [{**first['events'][0], 'preview': [23, 1, 24]}]
    assert service.run(catalog, today=tomorrow, scan=True)['events'] == expected
    with service._cache() as cache:
        assert cache.execute('SELECT watermark FROM simple_tracking').fetchone() == (target,)


def test_simple_replay_keeps_cutoff_when_midnight_passes(catalog):
    import json

    from photo_search.api import photo_events_simple_replay
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    today = dt.date(2024, 5, 2)
    tomorrow = today + dt.timedelta(days=1)
    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=today)['complete']
    with catalog.read_snapshot() as source, service.simple._cache() as cache:
        photo_events_simple_replay.start(cache, source, today=today)
    for _ in range(50):
        with catalog.read_snapshot() as source, service.simple._cache() as cache:
            result = photo_events_simple_replay.step(cache, source, today=tomorrow)
        if result['phase'] == 'publish':
            break
    else:
        pytest.fail('replay did not publish')
    with service.simple._cache() as cache:
        state = json.loads(cache.execute('SELECT payload FROM simple_snapshot').fetchone()[0])
        assert state['today'] == today.isoformat()
        assert state['high'] == today.toordinal() * 86_400_000


def test_simple_new_window_today_and_future_photo_boundary(catalog):
    import json

    from photo_search.api.photo_events_rules import DAY_MS
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    first = dt.date(2024, 5, 2)
    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=first)['complete']
    with catalog.write() as db:
        for offset, base in ((1, 100), (2, 200)):
            day = first + dt.timedelta(days=offset)
            for asset_id in range(base + 1, base + 26):
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, f'{asset_id:064x}'))
                db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,?,1,1,'PRESENT')", (f'n{asset_id}.jpg', f'n{asset_id}.jpg', asset_id))
                db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(day.year, day.month, day.day, 12, (asset_id % 3) * 10)))
    for offset in (1, 2):
        day = first + dt.timedelta(days=offset)
        result = service.run(catalog, action='scan', today=day)
        assert result['complete']
        with service.simple._cache() as cache:
            state = json.loads(cache.execute('SELECT payload FROM simple_snapshot').fetchone()[0])
            window = state['routine_windows'][str(first.toordinal() * DAY_MS)]
            days = {item[0] for item in window['daily']}
            assert day.toordinal() - 1 in days
            assert (first.toordinal() + 1 in days) == (offset == 2)
        all_events = result['events'] + result['suppressed_events']
        assert any(event['start'] // DAY_MS == day.toordinal() - 1 for event in all_events)
        assert any(event['start'] // DAY_MS == day.toordinal() - 1
                   and event['suppression_reason'] == 'gps_insufficient'
                   for event in result['suppressed_events'])


def test_simple_confirmed_full_recovers_misaligned_anchor_from_snapshot(catalog):
    from photo_search.api.photo_events_day_store import DayStoreError
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    today = dt.date(2024, 5, 2)
    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=today)['complete']
    with service.simple._cache() as cache:
        cache.execute('UPDATE event_cache_meta SET anchor=anchor+1')
    with pytest.raises(DayStoreError, match='incompatible'):
        service.simple.run(catalog, today=today)
    service.simple.start_full(catalog, today=today, confirmed=True)
    with service.simple._cache() as cache:
        assert cache.execute('SELECT anchor FROM event_cache_meta').fetchone()[0] == today.toordinal()
    assert service.run(catalog, action='scan', today=today)['complete']


def test_new_window_state_rejects_days_and_decisions_after_cutoff(catalog):
    import copy
    import json

    from photo_search.api.photo_events import _valid_state
    from photo_search.api.photo_events_rules import DAY_MS
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    today = dt.date(2024, 5, 2)
    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=today)['complete']
    with service.simple._cache() as cache:
        state = json.loads(cache.execute('SELECT payload FROM simple_snapshot').fetchone()[0])
    anchor = state['routine_anchor_day']
    # Simulate a complete current partial window at the publication boundary.
    state['routine_windows'][str(anchor * DAY_MS)] = {'complete': True, 'decisions': [], 'daily': []}
    state['today'] = (today + dt.timedelta(days=1)).isoformat()
    state['high'] += DAY_MS
    assert _valid_state(state, today + dt.timedelta(days=1))
    corrupt = copy.deepcopy(state)
    corrupt['routine_windows'][str(anchor * DAY_MS)]['daily'] = [[anchor + 1, (anchor + 1) * DAY_MS, (anchor + 1) * DAY_MS, None]]
    assert not _valid_state(corrupt, today + dt.timedelta(days=1))
    corrupt = copy.deepcopy(state)
    corrupt['routine_windows'][str(anchor * DAY_MS)]['decisions'] = [[state['high'], state['high'] + 1, 'frequent_place']]
    assert not _valid_state(corrupt, today + dt.timedelta(days=1))


def test_simple_scan_refuses_misaligned_anchor_before_publication(catalog):
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    today = dt.date(2024, 5, 2)
    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=today)['complete']
    with service.simple._cache() as cache:
        original = cache.execute('SELECT payload FROM simple_snapshot').fetchone()[0]
        cache.execute('UPDATE event_cache_meta SET anchor=anchor+1')
    with catalog.write() as db:
        db.execute('UPDATE asset_effective_times SET effective_time_sort=effective_time_sort+1 WHERE asset_id=1')
    result = service.run(catalog, action='scan', today=today)
    assert result['requires_rebuild']
    with service.simple._cache() as cache:
        assert cache.execute('SELECT payload FROM simple_snapshot').fetchone()[0] == original
    service.simple.start_full(catalog, today=today, confirmed=True)
    assert service.run(catalog, action='scan', today=today)['complete']


def test_simple_travel_crosses_fixed_window_without_split(catalog):
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    today = dt.date(2024, 5, 2)
    with catalog.write() as db:
        db.execute('UPDATE asset_effective_times SET effective_time_sort=?', (contract.civil_key(2020, 1, 1),))
    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=today)['complete']
    with catalog.write() as db:
        for offset in (0, 1):
            day = today + dt.timedelta(days=offset)
            for index in range(4):
                asset_id = 500 + offset * 10 + index
                digest = f'{asset_id:064x}'
                name = f'cross-{asset_id}.jpg'
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, digest))
                db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,?,1,1,'PRESENT')", (name, name, asset_id))
                db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(day.year, day.month, day.day, 12, index)))
                db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(?,?,?,1,'VALID','EXIF_GPS','test',?,'{}',0,?,'WGS84',1,1)", (asset_id, f'cross-geo-{asset_id}', digest, digest, float(offset)))
    result = service.run(catalog, action='scan', today=today + dt.timedelta(days=1))
    assert result['complete']
    travel = [event for event in result['events'] if event['kind'] == 'travel']
    assert len(travel) == 1 and travel[0]['count'] == 8


def test_simple_confirmed_rebuild_repairs_anchor_and_resumes_existing_full(catalog):
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    today = dt.date(2024, 5, 2)
    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=today)['complete']
    service.simple.start_full(catalog, today=today, confirmed=True)
    with service.simple._cache() as cache:
        full = cache.execute('SELECT phase,anchor FROM simple_full').fetchone()
        cache.execute('UPDATE event_cache_meta SET anchor=anchor+1')
    assert service.run(catalog, action='scan', today=today)['requires_rebuild']
    service.simple.start_full(catalog, today=today, confirmed=True)
    with service.simple._cache() as cache:
        assert cache.execute('SELECT anchor FROM event_cache_meta').fetchone()[0] == today.toordinal()
        assert cache.execute('SELECT phase,anchor FROM simple_full').fetchone() == full
    assert service.run(catalog, action='scan', today=today)['complete']


def test_simple_partial_window_builds_frequent_place_evidence(catalog):
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    first = dt.date(2024, 5, 2)
    service = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
    assert service.run(catalog, action='scan', today=first)['complete']

    def add_visit(occurrence):
        day = first + dt.timedelta(days=1 + 4 * occurrence)
        with catalog.write() as db:
            for index in range(24):
                asset_id = 2000 + occurrence * 100 + index
                digest = f'{asset_id:064x}'
                name = f'visit-{asset_id}.jpg'
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, digest))
                db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,?,1,1,'PRESENT')", (name, name, asset_id))
                db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(day.year, day.month, day.day, 12, (index % 3) * 10)))
                db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(?,?,?,1,'VALID','EXIF_GPS','test',?,'{}',30,120,'WGS84',1,1)", (asset_id, f'visit-geo-{asset_id}', digest, digest))
        return day

    for occurrence in range(7):
        day = add_visit(occurrence)
    before = service.run(catalog, action='scan', today=day)
    assert before['complete']
    assert not any(event['suppression_reason'] == 'frequent_place' for event in before['suppressed_events'])
    day = add_visit(7)
    after = service.run(catalog, action='scan', today=day)
    assert after['complete']
    assert any(event['suppression_reason'] == 'frequent_place' for event in after['suppressed_events'])


def test_home_noop_does_not_start_other_library_replay(catalog, tmp_path):
    from photo_search.api.photo_events_home_base import get_setting, update_setting
    from photo_search.api.photo_events_simple_service import SimpleEventService

    other = Catalog.open(data_root=tmp_path / 'other-replay')
    today = dt.date(2024, 5, 2)
    try:
        with other.write() as db:
            db.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES('synthetic','/other','ONLINE')")
            db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
            db.execute('INSERT INTO effective_time_backfill VALUES(1,1,0,0,1)')
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(17,?,1,1,'ACTIVE')", ('a' * 64,))
            db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,'x.jpg','x.jpg',17,1,1,'PRESENT')")
            db.execute("INSERT INTO asset_effective_times VALUES(17,?,'CAPTURE')", (contract.civil_key(2024, 5, 1, 12),))
            db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(17,'geo',?,1,'VALID','EXIF_GPS','test',?,'{}',31,121,'WGS84',1,1)", ('a' * 64, 'a' * 64))
        assert update_setting(catalog, asset_id=17)['revision'] == 1
        before = update_setting(other, asset_id=17)
        service = SimpleEventService(other.db_path, other.data_root)
        for _ in range(40):
            view = service.run(other, today=today, scan=True)
            if view['complete'] and not view['updating']:
                break
        else:
            pytest.fail('other library replay did not finish')
        with service._cache() as cache:
            applied = cache.execute('SELECT revision FROM simple_home_applied').fetchone()[0]
            assert applied == 1
        assert update_setting(catalog, asset_id=17)['revision'] == 1
        assert get_setting(other) == before
        with other.read_snapshot() as source, service._cache() as cache:
            assert service._step(cache, source, today=today)['phase'] == 'current'
            assert cache.execute('SELECT * FROM simple_replay').fetchone() is None
            assert cache.execute('SELECT revision FROM simple_home_applied').fetchone()[0] == applied
    finally:
        other.close()
