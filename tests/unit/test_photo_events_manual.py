import datetime as dt
import json
import sqlite3

import pytest

from photo_search.api.errors import ApiError
from photo_search.api.photo_events import EventDiscovery
from photo_search.api.photo_events_enrichment import cover_key, manual_covers
from unit.test_photo_events_service import catalog as event_catalog  # noqa: F401


def test_manual_cover_survives_restart_revision_and_scan(event_catalog):  # noqa: F811
    catalog = event_catalog
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    assert 1 not in event['preview']
    service.set_cover(catalog, event_id=event['event_id'], asset_id=1)
    same = service.run(catalog, today=today)['events'][0]
    assert same['event_id'] == event['event_id']
    assert same['cover_asset_id'] == 1 and same['manual_cover'] is True
    with catalog.write() as db:
        db.execute('UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1')
    restarted = EventDiscovery(catalog.db_path, catalog.data_root)
    assert restarted.run(catalog, today=today)['events'] == []
    rescanned = restarted.run(catalog, action='scan', today=today)['events'][0]
    assert rescanned['event_id'] != event['event_id']
    assert rescanned['start'] == event['start'] and rescanned['end'] == event['end']
    assert rescanned['cover_asset_id'] == 1 and rescanned['manual_cover'] is True
    changed = dict(rescanned, start=rescanned['start'] + 1, cover_asset_id=2)
    with catalog.read_snapshot() as db:
        manual_covers(db, [changed])
    assert changed['cover_asset_id'] == 2


def test_invalid_cover_preserves_existing_human_choice(event_catalog):  # noqa: F811
    catalog = event_catalog
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    service.set_cover(catalog, event_id=event['event_id'], asset_id=1)
    before = catalog.read_one('SELECT value FROM metadata WHERE key=?', (cover_key(event),))[0]
    with pytest.raises(ApiError) as exc:
        service.set_cover(catalog, event_id=event['event_id'], asset_id=999)
    assert exc.value.code == 'PHOTO_EVENTS_INVALID'
    assert catalog.read_one('SELECT value FROM metadata WHERE key=?', (cover_key(event),))[0] == before
    saved = json.loads(before)
    with catalog.write() as db:
        db.execute('UPDATE metadata SET value=? WHERE key=?', (json.dumps([saved[0], '0' * 64]), cover_key(event)))
    probe = dict(event, cover_asset_id=2)
    with catalog.read_snapshot() as db:
        manual_covers(db, [probe])
    assert probe['cover_asset_id'] == 2


def test_ignore_persists_and_blocks_members_and_save(event_catalog):  # noqa: F811
    catalog = event_catalog
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    assert service.hide(catalog, event['event_id']) == {'hidden': True}
    assert service.run(catalog, today=today)['events'] == []
    for operation in (lambda: service.members(catalog, event['event_id'], today=today),
                      lambda: service.prepare_save(catalog, event['event_id']),
                      lambda: service.set_cover(catalog, event_id=event['event_id'], asset_id=1)):
        with pytest.raises(ApiError) as exc:
            operation()
        assert exc.value.code == 'PHOTO_EVENTS_STALE'
    assert service.run(catalog, action='scan', today=today)['events'] == []
    restarted = EventDiscovery(catalog.db_path, catalog.data_root)
    assert restarted.run(catalog, today=today)['events'] == []
    records = restarted.ignored_page(catalog)['events']
    assert len(records) == 1 and records[0]['start'] == event['start']
    assert restarted.restore_ignored(catalog, records[0]['ignore_id']) == {'restored': True}
    assert restarted.run(catalog, today=today)['events'][0]['event_id'] == event['event_id']
    assert catalog.read_one('SELECT COUNT(*) FROM assets')[0] == 25


def test_manual_cover_remains_in_sqlite_snapshot_backup(event_catalog, tmp_path):  # noqa: F811
    catalog = event_catalog
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    service.set_cover(catalog, event_id=event['event_id'], asset_id=1)
    backup = sqlite3.connect(tmp_path / 'backup.db')
    try:
        catalog.connection.backup(backup)
        row = backup.execute('SELECT value FROM metadata WHERE key=?', (cover_key(event),)).fetchone()
        assert json.loads(row[0])[0] == 1
    finally:
        backup.close()


def test_manual_cover_projection_batches_and_uses_indexes(event_catalog):  # noqa: F811
    catalog = event_catalog
    row = catalog.read_one('SELECT a.sha256,e.effective_time_sort FROM assets a JOIN asset_effective_times e USING(asset_id) WHERE a.asset_id=1')
    key, sha = int(row['effective_time_sort']), str(row['sha256'])
    events = [{'start': key - index, 'end': key + index + 1, 'preview': [2], 'cover_asset_id': 2}
              for index in range(3200)]
    with catalog.write() as db:
        db.executemany('INSERT INTO metadata(key,value) VALUES(?,?)',
                       [(cover_key(event), json.dumps([1, sha])) for event in events])
    statements = []
    catalog.connection.set_trace_callback(statements.append)
    try:
        with catalog.read_snapshot() as db:
            manual_covers(db, events)
    finally:
        catalog.connection.set_trace_callback(None)
    selects = [sql for sql in statements if sql.lstrip().upper().startswith('SELECT')]
    assert len(selects) == 5
    assert all(event['cover_asset_id'] == 1 for event in events)
    metadata_plan = [row[-1] for row in catalog.connection.execute('EXPLAIN QUERY PLAN ' + selects[0])]
    asset_plan = [row[-1] for row in catalog.connection.execute('EXPLAIN QUERY PLAN ' + selects[-1])]
    assert any('sqlite_autoindex_metadata' in part for part in metadata_plan)
    assert any('idx_file_locations_present_asset' in part for part in asset_plan)


def test_cover_ignores_large_missing_path_history(event_catalog):  # noqa: F811
    catalog = event_catalog
    today = dt.date(2024, 5, 2)
    with catalog.write() as db:
        db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
        db.executemany("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,?,?,1,1,1,'MISSING')", [(f'history-{i}.mov', f'history-{i}.mov') for i in range(1700)])
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,'new-current.jpg','new-current.jpg',1,1,1,'PRESENT')")
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    assert service.set_cover(catalog, event_id=event['event_id'], asset_id=1)['cover_asset_id'] == 1
    assert service.run(catalog, today=today)['events'][0]['cover_asset_id'] == 1


def test_cover_timeout_rolls_back_existing_preference(event_catalog, monkeypatch):  # noqa: F811
    from photo_search.api import photo_events

    catalog = event_catalog
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    service.set_cover(catalog, event_id=event['event_id'], asset_id=1)
    original = catalog.read_one('SELECT value FROM metadata WHERE key=?', (cover_key(event),))[0]
    def timeout(*args, **kwargs):
        raise photo_events.EventScanBudgetExceeded()
    monkeypatch.setattr(photo_events, 'has_present_image', timeout)
    with pytest.raises(ApiError) as exc:
        service.set_cover(catalog, event_id=event['event_id'], asset_id=2)
    assert exc.value.code == 'PHOTO_EVENTS_BUSY'
    assert catalog.read_one('SELECT value FROM metadata WHERE key=?', (cover_key(event),))[0] == original


def test_hidden_event_rejects_member_page_already_in_flight(event_catalog, monkeypatch):  # noqa: F811
    import threading

    from photo_search.api import photo_events
    from photo_search.catalog.db import Catalog

    catalog = event_catalog
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    started, release = threading.Event(), threading.Event()
    original = photo_events.read_scan_batch
    result = []
    def paused(*args, **kwargs):
        started.set()
        if not release.wait(5):
            raise AssertionError('timed out waiting for hide')
        return original(*args, **kwargs)
    monkeypatch.setattr(photo_events, 'read_scan_batch', paused)
    def reader():
        worker_catalog = Catalog.open(data_root=catalog.data_root)
        try:
            service.members(worker_catalog, event['event_id'], today=today)
        except Exception as error:
            result.append(error)
        finally:
            worker_catalog.close()
    thread = threading.Thread(target=reader)
    thread.start()
    try:
        assert started.wait(5)
        assert service.hide(catalog, event['event_id']) == {'hidden': True}
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert len(result) == 1 and isinstance(result[0], ApiError)
    assert result[0].code == 'PHOTO_EVENTS_STALE'


def test_ignore_remains_during_paused_and_successful_scan(event_catalog, monkeypatch):  # noqa: F811
    from photo_search.api import photo_events

    catalog = event_catalog
    today = dt.date(2024, 5, 2)
    with catalog.write() as db:
        asset_id = 99999
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, f'{asset_id:064x}'))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,'oldest.jpg','oldest.jpg',?,1,1,'PRESENT')", (asset_id,))
        db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, photo_events._civil(dt.date(2023, 12, 1))))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    service.hide(catalog, event['event_id'])
    with monkeypatch.context() as patch:
        def timeout(*args, **kwargs):
            raise photo_events.EventScanBudgetExceeded()
        patch.setattr(photo_events, 'read_scan_batch', timeout)
        paused = service.run(catalog, action='older', today=today)
    assert paused['paused_reason'] == 'budget'
    assert len(service.ignored_page(catalog)['events']) == 1
    assert not any(item['event_id'] == event['event_id'] for item in paused['events'])
    finished = service.run(catalog, action='scan', today=today)
    assert len(service.ignored_page(catalog)['events']) == 1
    assert not any(item['event_id'] == event['event_id'] for item in finished['events'])


def test_ignore_survives_revision_and_backup_then_can_restore_without_cache(event_catalog, tmp_path):  # noqa: F811
    from photo_search.api.photo_events_ignored import ignore_id

    catalog = event_catalog
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    service.hide(catalog, event['event_id'])
    backup = sqlite3.connect(tmp_path / 'ignored-backup.db')
    try:
        catalog.connection.backup(backup)
        assert backup.execute("SELECT COUNT(*) FROM metadata WHERE key LIKE 'photo_event_ignored_v1:%'").fetchone()[0] == 1
    finally:
        backup.close()
    with catalog.write() as db:
        db.execute('UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1')
    restarted = EventDiscovery(catalog.db_path, catalog.data_root)
    assert restarted.ignored_page(catalog)['events'][0]['ignore_id'] == ignore_id(event)
    assert restarted.run(catalog, action='scan', today=today)['events'] == []
    assert restarted.restore_ignored(catalog, ignore_id(event)) == {'restored': True}
    assert restarted.run(catalog, today=today)['events'][0]['start'] == event['start']


def test_ignore_matches_exact_range_not_partial_overlap(event_catalog):  # noqa: F811
    from photo_search.api.photo_events_ignored import PREFIX, ignore_id, ignored_keys

    catalog = event_catalog
    event = EventDiscovery(catalog.db_path, catalog.data_root).run(catalog, action='scan', today=dt.date(2024, 5, 2))['events'][0]
    with catalog.write() as db:
        db.execute('INSERT INTO metadata(key,value) VALUES(?,?)', (PREFIX + ignore_id(event), '{}'))
    with catalog.read_snapshot() as db:
        changed = dict(event, end=event['end'] + 1)
        assert ignored_keys(db, [event, changed]) == {PREFIX + ignore_id(event)}


def test_ignore_write_failure_rolls_back_without_hiding(event_catalog):  # noqa: F811
    catalog = event_catalog
    today = dt.date(2024, 5, 2)
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=today)['events'][0]
    with catalog.write() as db:
        db.execute("CREATE TEMP TRIGGER fail_ignored BEFORE INSERT ON metadata WHEN NEW.key LIKE 'photo_event_ignored_v1:%' BEGIN SELECT RAISE(ABORT, 'simulated'); END")
    with pytest.raises(sqlite3.IntegrityError):
        service.hide(catalog, event['event_id'])
    assert service.ignored_page(catalog)['events'] == []
    assert service.run(catalog, today=today)['events'][0]['event_id'] == event['event_id']


def test_ignored_list_is_bounded_and_works_without_event_cache(event_catalog):  # noqa: F811
    from photo_search.api import photo_events_ignored as ignored

    catalog = event_catalog
    start = 63800000000000
    with catalog.write() as db:
        for i in range(55):
            event = {'kind': 'activity', 'start': start + i * 1000, 'end': start + i * 1000 + 1,
                     'count': 1, 'preview': [1]}
            db.execute('INSERT INTO metadata(key,value) VALUES(?,?)',
                       (ignored.key_for_id(ignored.ignore_id(event)), ignored.snapshot(event)))
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    first = service.ignored_page(catalog)
    assert len(first['events']) == 50 and first['next_cursor']
    second = service.ignored_page(catalog, cursor=first['next_cursor'])
    assert len(second['events']) == 5 and second['next_cursor'] is None
    assert len({item['ignore_id'] for item in first['events'] + second['events']}) == 55
    identity = second['events'][0]['ignore_id']
    assert service.restore_ignored(catalog, identity) == {'restored': True}
    assert service.restore_ignored(catalog, identity) == {'restored': False}


def test_restore_write_failure_preserves_ignored_record(event_catalog):  # noqa: F811
    from photo_search.api.photo_events_ignored import ignore_id

    catalog = event_catalog
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=dt.date(2024, 5, 2))['events'][0]
    service.hide(catalog, event['event_id'])
    with catalog.write() as db:
        db.execute("CREATE TEMP TRIGGER fail_restore BEFORE DELETE ON metadata WHEN OLD.key LIKE 'photo_event_ignored_v1:%' BEGIN SELECT RAISE(ABORT, 'simulated'); END")
    with pytest.raises(sqlite3.IntegrityError):
        service.restore_ignored(catalog, ignore_id(event))
    assert service.ignored_page(catalog)['events'][0]['ignore_id'] == ignore_id(event)


def test_ignored_event_cannot_be_saved_from_prepared_snapshot(event_catalog):  # noqa: F811
    catalog = event_catalog
    service = EventDiscovery(catalog.db_path, catalog.data_root)
    event = service.run(catalog, action='scan', today=dt.date(2024, 5, 2))['events'][0]
    prepared = service.prepare_save(catalog, event['event_id'])
    service.hide(catalog, event['event_id'])
    with pytest.raises(ApiError) as error:
        service.commit_save(catalog, event_id=event['event_id'], prepared=prepared, name='ignored',
                            request_id='ignored-before-commit', request_payload_hash='hash', auth_session_hash='session')
    assert error.value.code == 'PHOTO_EVENTS_STALE'
    assert catalog.read_one('SELECT COUNT(*) FROM photo_collections')[0] == 0


def test_simplified_cover_survives_unrelated_revision_without_rescan(event_catalog, monkeypatch):
    from photo_search.api import photo_events_day_scan
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    service = SimpleEventDiscovery(event_catalog.db_path, event_catalog.data_root)
    today = dt.date(2024, 5, 2)
    event = service.run(event_catalog, action='scan', today=today)['events'][0]
    service.set_cover(event_catalog, event_id=event['event_id'], asset_id=1)
    with event_catalog.write() as db:
        db.execute('UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1')
    monkeypatch.setattr(photo_events_day_scan, 'read_scan_batch', lambda *a, **k: pytest.fail('unexpected scan'))
    refreshed = service.run(event_catalog, today=today)['events'][0]
    assert refreshed['cover_asset_id'] == 1 and refreshed['manual_cover'] is True
    assert (refreshed['start'], refreshed['end']) == (event['start'], event['end'])


def test_simplified_ignored_event_rejects_prepared_save(event_catalog, monkeypatch):
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    monkeypatch.setitem(globals(), 'EventDiscovery', SimpleEventDiscovery)
    test_ignored_event_cannot_be_saved_from_prepared_snapshot(event_catalog)


def test_simplified_ignore_in_flight_recheck(event_catalog, monkeypatch):
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    monkeypatch.setitem(globals(), 'EventDiscovery', SimpleEventDiscovery)
    test_hidden_event_rejects_member_page_already_in_flight(event_catalog, monkeypatch)
