import sqlite3
from pathlib import Path

import pytest

from photo_search.catalog.migrate import migrate_database


@pytest.fixture
def db(tmp_path: Path):
    path = tmp_path / 'catalog' / 'catalog.db'
    migrate_database(path, data_root=tmp_path)
    connection = sqlite3.connect(path)
    connection.execute('PRAGMA foreign_keys=ON')
    connection.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES('x','x','ONLINE')")
    connection.execute("INSERT INTO assets(sha256,byte_size,created_at,state) VALUES(?,1,0,'ACTIVE')", ('a' * 64,))
    connection.execute("INSERT INTO asset_effective_times VALUES(1,86400001,'CAPTURE')")
    connection.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                       "VALUES(1,'a.jpg','a.jpg',1,1,0,'PRESENT')")
    connection.commit()
    yield connection
    connection.close()


def revisions(db):
    return dict(db.execute('SELECT day,revision FROM photo_event_day_revision'))


def test_date_changes_record_old_and_new_days_and_noop_does_not_write(db):
    before = revisions(db)
    db.execute("UPDATE asset_effective_times SET effective_time_sort=effective_time_sort WHERE asset_id=1")
    assert revisions(db) == before
    db.execute("UPDATE asset_effective_times SET effective_time_sort=172800001 WHERE asset_id=1")
    after = revisions(db)
    assert after[1] > before[1] and after[2] > after[1]
    db.execute("DELETE FROM asset_effective_times WHERE asset_id=1")
    assert revisions(db)[2] > after[2]


def test_move_same_media_type_is_ignored_but_eligibility_changes_are_tracked(db):
    before = revisions(db)
    db.execute("UPDATE file_locations SET relative_path='moved.JPG' WHERE asset_id=1")
    assert revisions(db) == before
    db.execute("UPDATE file_locations SET relative_path='moved.mov' WHERE asset_id=1")
    assert revisions(db)[1] > before[1]
    before = revisions(db)
    db.execute("UPDATE file_locations SET relative_path='moved.mp4' WHERE asset_id=1")
    assert revisions(db)[1] > before[1]


def test_rollback_restores_day_revision_and_watermark(db):
    before = revisions(db)
    watermark = db.execute('SELECT revision FROM photo_event_tracking').fetchone()[0]
    db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
    assert revisions(db)[1] > before[1]
    db.rollback()
    assert revisions(db) == before
    assert db.execute('SELECT revision FROM photo_event_tracking').fetchone()[0] == watermark


def test_change_index_supports_watermark_query(db):
    plan = db.execute('EXPLAIN QUERY PLAN SELECT day,revision FROM photo_event_day_revision '
                      'WHERE revision>? ORDER BY revision,day LIMIT 90', (0,)).fetchall()
    assert any('idx_photo_event_day_revision' in row[3] for row in plan)


def test_revision_pages_freeze_head_and_refuse_restore_or_generation_change(db):
    from photo_search.api.photo_events_revisions import (
        EventRevisionInvalid,
        changed_days,
        revision_head,
    )

    db.execute("UPDATE asset_effective_times SET effective_time_sort=172800001 WHERE asset_id=1")
    head = revision_head(db)
    first = changed_days(db, head=head, after=(0, -1), limit=1)
    assert len(first) == 1
    second = changed_days(db, head=head, after=first[-1], limit=1)
    assert len(second) == 1 and first[0][1] != second[0][1]
    db.execute("UPDATE asset_effective_times SET effective_time_sort=259200001 WHERE asset_id=1")
    assert changed_days(db, head=head, after=second[-1]) == []
    later = revision_head(db)
    assert any(day == 3 for _, day in changed_days(db, head=later, after=(head.revision, -1)))
    db.execute("UPDATE photo_event_tracking SET generation='11111111111111111111111111111111'")
    with pytest.raises(EventRevisionInvalid):
        changed_days(db, head=head, after=(0, -1))
    db.execute('UPDATE photo_event_tracking SET generation=?,revision=0', (head.generation,))
    with pytest.raises(EventRevisionInvalid):
        changed_days(db, head=head, after=(0, -1))


def test_day_scan_persists_batches_and_restarts_changed_day(db, tmp_path):
    from photo_search.api.photo_events_day_scan import scan_day_step
    from photo_search.api.photo_events_day_store import bind, initialize

    for asset_id in range(2, 403):
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,0,'ACTIVE')",
                   (asset_id, f'{asset_id:064x}'))
        db.execute("INSERT INTO asset_effective_times VALUES(?,?, 'CAPTURE')", (asset_id, 86400000 + asset_id))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                   "VALUES(1,?,?,?,1,0,'PRESENT')", (f'{asset_id}.jpg', f'{asset_id}.jpg', asset_id))
    db.commit()
    path = tmp_path / 'events.db'
    with sqlite3.connect(path) as cache:
        initialize(cache)
        bind(cache, {'catalog': 'test'})
        first = scan_day_step(db, cache, day=1)
        assert first['scanned'] == 400 and not first['complete']
    with sqlite3.connect(path) as cache:
        second = scan_day_step(db, cache, day=1)
        assert second['complete'] and second['scanned'] == 402
        assert second['day']['count'] == 402
        db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=2")
        db.commit()
        restarted = scan_day_step(db, cache, day=1)
        assert not restarted['complete'] and restarted['scanned'] == 400
    with sqlite3.connect(path) as cache:
        finished = scan_day_step(db, cache, day=1)
        assert finished['complete'] and finished['day']['count'] == 401


def test_day_scan_does_not_save_a_batch_if_revision_changes(db, monkeypatch):
    from photo_search.api import photo_events_day_scan
    from photo_search.api.photo_events_day_store import bind, initialize, read_days

    with sqlite3.connect(':memory:') as cache:
        initialize(cache)
        bind(cache, {'catalog': 'test'})
        real_scan = photo_events_day_scan.read_scan_batch

        def concurrent_change(*args, **kwargs):
            batch = real_scan(*args, **kwargs)
            db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
            return batch

        monkeypatch.setattr(photo_events_day_scan, 'read_scan_batch', concurrent_change)
        with pytest.raises(photo_events_day_scan.DayChanged):
            photo_events_day_scan.scan_day_step(db, cache, day=1)
        assert read_days(cache, before=2) == []


def test_geo_changes_and_cascade_deletion_are_tracked(db):
    before = revisions(db)[1]
    db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,"
               "processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) "
               "VALUES(1,'geo',?,1,'VALID','EXIF_GPS','test',?,'{}',10,20,'WGS84',0,0)", ('a' * 64, 'b' * 64))
    assert revisions(db)[1] > before
    before = revisions(db)[1]
    db.execute('UPDATE asset_geo_facts SET latitude=latitude,updated_at=1 WHERE asset_id=1')
    assert revisions(db)[1] == before
    db.execute('UPDATE asset_geo_facts SET latitude=11 WHERE asset_id=1')
    assert revisions(db)[1] > before
    db.execute('DELETE FROM asset_geo_facts WHERE asset_id=1')
    db.execute('DELETE FROM file_locations WHERE asset_id=1')
    before = revisions(db)[1]
    db.execute('DELETE FROM assets WHERE asset_id=1')
    assert revisions(db)[1] > before
    assert db.execute('SELECT COUNT(*) FROM asset_effective_times').fetchone()[0] == 0


def test_video_gps_changes_are_tracked_without_unrelated_updates(db):
    before = revisions(db)[1]
    db.execute("INSERT INTO asset_video_metadata(asset_id,input_revision,probe_status,time_source,time_confidence,"
               "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,processor_id,updated_at) "
               "VALUES(1,?,'READY','FILE_MTIME','LOW','ABSENT','ABSENT',?,'v',1,'test',0)", ('a' * 64, 'b' * 64))
    assert revisions(db)[1] > before
    before = revisions(db)[1]
    db.execute('UPDATE asset_video_metadata SET width=123 WHERE asset_id=1')
    assert revisions(db)[1] == before
    db.execute("UPDATE asset_video_metadata SET geo_status='VALID',datum_status='ASSUMED_WGS84',"
               "latitude=10,longitude=20,raw_gps_json='{}' WHERE asset_id=1")
    assert revisions(db)[1] > before




def test_published_day_must_be_revalidated_after_catalog_changes(db):
    from photo_search.api.photo_events_day_scan import DayChanged, day_revision, validate_day
    from photo_search.api.photo_events_revisions import revision_head

    head = revision_head(db)
    old = day_revision(db, 1)
    validate_day(db, head=head, day=1, revision=old)
    db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
    with pytest.raises(DayChanged):
        validate_day(db, head=head, day=1, revision=old)


def test_window_validity_depends_on_affected_days_not_global_changes(db):
    from photo_search.api.photo_events_revisions import (
        EventRevisionInvalid,
        revision_head,
        window_is_current,
    )

    head = revision_head(db)
    db.execute("UPDATE asset_effective_times SET effective_time_sort=172800001 WHERE asset_id=1")
    assert not window_is_current(db, head=head, low_day=1, high_day=2)
    assert not window_is_current(db, head=head, low_day=2, high_day=3)
    assert window_is_current(db, head=head, low_day=3, high_day=93)
    with pytest.raises(EventRevisionInvalid):
        window_is_current(db, head=head, low_day=0, high_day=91)








def test_large_single_day_resumes_from_persisted_batch_cursor(db, tmp_path):
    from photo_search.api.photo_events_day_scan import scan_day_step
    from photo_search.api.photo_events_day_store import bind, initialize

    db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,0,'ACTIVE')",
                   ((asset_id, f'{asset_id:064x}') for asset_id in range(2, 20002)))
    db.executemany("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')",
                   ((asset_id, 86400000 + asset_id) for asset_id in range(2, 20002)))
    db.executemany("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                   "VALUES(1,?,?,?,1,0,'PRESENT')",
                   ((f'{asset_id}.jpg', f'{asset_id}.jpg', asset_id) for asset_id in range(2, 20002)))
    db.commit()
    path = tmp_path / 'large-day.db'
    with sqlite3.connect(path) as cache:
        initialize(cache)
        bind(cache, {'catalog': 'large'})
        partial = scan_day_step(db, cache, day=1)
        assert partial['scanned'] == 400 and not partial['complete']
    with sqlite3.connect(path) as cache:
        steps = 1
        while not partial['complete']:
            partial = scan_day_step(db, cache, day=1)
            steps += 1
        assert steps == 51
        assert partial['scanned'] == 20001 and partial['day']['count'] == 20001


def test_day_scan_fallback_resumes_large_path_fanout(db, monkeypatch):
    from photo_search.api import photo_events_day_scan
    from photo_search.api.photo_events_day_store import bind, initialize
    from photo_search.api.photo_events_scan import EventScanBudgetExceeded

    db.execute("UPDATE file_locations SET relative_path='a.mov' WHERE asset_id=1")
    db.executemany("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                   "VALUES(1,?,?,1,1,0,'PRESENT')",
                   ((f'path-{i}.mov' if i < 801 else f'path-{i}.jpg', f'path-{i}') for i in range(1, 802)))
    db.commit()
    original = photo_events_day_scan.read_scan_batch
    calls = 0

    def first_batch_times_out(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise EventScanBudgetExceeded()
        return original(*args, **kwargs)

    monkeypatch.setattr(photo_events_day_scan, 'read_scan_batch', first_batch_times_out)
    with sqlite3.connect(':memory:') as cache:
        initialize(cache)
        bind(cache, {'catalog': 'test'})
        state = photo_events_day_scan.scan_day_step(db, cache, day=1)
        assert state['fallback'] == 0 and state['cursor'] is None
        state = photo_events_day_scan.scan_day_step(db, cache, day=1)
        assert state['fallback'] == 400 and state['scanned'] == 0
        state = photo_events_day_scan.scan_day_step(db, cache, day=1)
        assert state['fallback'] == 800 and state['scanned'] == 0
        state = photo_events_day_scan.scan_day_step(db, cache, day=1)
        assert state['fallback'] is None and state['scanned'] == 1
        state = photo_events_day_scan.scan_day_step(db, cache, day=1)
        assert state['complete'] and state['day']['count'] == 1


def test_incremental_binding_ignores_unrelated_global_revisions(db, tmp_path):
    from pathlib import Path

    from photo_search.api.photo_events_cache import incremental_binding
    from photo_search.taken_time import contract, effective_catalog

    db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
    db.execute('INSERT INTO effective_time_backfill VALUES(1,?,480,1,1)', (effective_catalog.EFFECTIVE_RULES_VERSION,))
    db.commit()
    path = Path(db.execute('PRAGMA database_list').fetchone()[2])
    before = incremental_binding(db, path, tmp_path)
    db.execute('UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1')
    db.execute('UPDATE effective_time_backfill SET last_asset_id=2 WHERE singleton=1')
    db.commit()
    assert incremental_binding(db, path, tmp_path) == before
    db.execute("UPDATE photo_event_tracking SET generation='11111111111111111111111111111111'")
    assert incremental_binding(db, path, tmp_path) != before


def test_human_settings_favorites_and_other_unrelated_updates_do_not_change_tracking(db):
    before = db.execute('SELECT generation,revision FROM photo_event_tracking').fetchone()
    days = revisions(db)
    db.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(1,1)")
    db.execute("INSERT INTO metadata(key,value) VALUES('photo_event_cover_v1:test','1')")
    db.execute("INSERT INTO metadata(key,value) VALUES('photo_event_ignored_v1:test','ignored')")
    db.execute("UPDATE assets SET width=999 WHERE asset_id=1")
    assert db.execute('SELECT generation,revision FROM photo_event_tracking').fetchone() == before
    assert revisions(db) == days


def test_moving_an_asset_with_unchanged_membership_does_not_mark_day(db):
    before = revisions(db)
    db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
               "VALUES(1,'new.jpg','new.jpg',1,1,0,'PRESENT')")
    assert revisions(db) == before
    db.execute("UPDATE file_locations SET availability='MISSING' WHERE relative_path='a.jpg'")
    assert revisions(db) == before
    db.execute("UPDATE file_locations SET availability='MISSING' WHERE relative_path='new.jpg'")
    assert revisions(db)[1] > before[1]


def test_concurrent_commit_after_snapshot_is_rejected_before_use(db):
    from photo_search.api.photo_events_day_scan import DayChanged, scan_day_step, validate_day
    from photo_search.api.photo_events_day_store import bind, initialize
    from photo_search.api.photo_events_revisions import revision_head

    path = db.execute('PRAGMA database_list').fetchone()[2]
    with sqlite3.connect(':memory:') as cache, sqlite3.connect(path) as writer:
        initialize(cache)
        bind(cache, {'catalog': 'test'})
        db.execute('BEGIN')
        head = revision_head(db)
        old_revision = db.execute('SELECT revision FROM photo_event_day_revision WHERE day=1').fetchone()[0]
        writer.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
        writer.commit()
        old = scan_day_step(db, cache, day=1)
        assert old['complete'] and old['day']['count'] == 1
        db.commit()
        with pytest.raises(DayChanged):
            validate_day(db, head=head, day=1, revision=old_revision)
        fresh = scan_day_step(db, cache, day=1)
        assert fresh['complete'] and fresh['day'] is None


















def test_human_decision_dates_track_changes_without_triggering_photo_rescan(db):
    from photo_search.api.photo_events_revisions import (
        decision_revision,
        decision_window_is_current,
    )

    before_day = revisions(db)
    before = decision_revision(db)
    db.execute("INSERT INTO metadata VALUES('photo_event_kept_v1:86400001:86400002','yes')")
    assert decision_revision(db) > before
    assert not decision_window_is_current(db, revision=before, low_day=1, high_day=2)
    assert decision_window_is_current(db, revision=before, low_day=2, high_day=3)
    assert revisions(db) == before_day
    current = decision_revision(db)
    db.execute("UPDATE metadata SET value=value WHERE key='photo_event_kept_v1:86400001:86400002'")
    db.execute("INSERT INTO metadata VALUES('photo_event_cover_v1:86400001:86400002','1')")
    assert decision_revision(db) == current
    db.execute("DELETE FROM metadata WHERE key='photo_event_kept_v1:86400001:86400002'")
    assert decision_revision(db) > current












































def test_day_scan_rejects_corrupt_completed_or_incomplete_checkpoint(db):
    import json

    from photo_search.api.photo_events_day_scan import scan_day_step
    from photo_search.api.photo_events_day_store import bind, initialize

    with sqlite3.connect(':memory:') as cache:
        initialize(cache)
        bind(cache, {'catalog': 'test'})
        state = scan_day_step(db, cache, day=1)
        assert state['complete'] and state['day']['count'] == 1
        state['day']['count'] = 999
        cache.execute('UPDATE event_day_build SET payload=? WHERE day=1', (json.dumps(state).encode(),))
        with pytest.raises(ValueError, match='invalid day scan checkpoint'):
            scan_day_step(db, cache, day=1)
        state['complete'] = False
        cache.execute('UPDATE event_day_build SET complete=0,payload=? WHERE day=1', (json.dumps(state).encode(),))
        with pytest.raises(ValueError, match='invalid day scan checkpoint'):
            scan_day_step(db, cache, day=1)














def test_simplified_update_scans_only_changed_days_and_keeps_snapshot_on_failure(db, tmp_path, monkeypatch):
    from photo_search.api import photo_events_day_scan, photo_events_simple_store, photo_events_simple_update
    from photo_search.api.photo_events_day_store import DayStoreError
    from photo_search.api.photo_events_revisions import revision_head

    path = tmp_path / 'simple.db'
    db.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        photo_events_simple_store.initialize(cache, binding={'library': 'synthetic'})
        head = revision_head(db)
        photo_events_simple_update.initialize(cache, head=head, history_complete=True)
        assert photo_events_simple_update.start(cache, db)
    db.rollback()
    scans = []
    original = photo_events_day_scan.read_scan_batch

    def record_scan(*args, **kwargs):
        scans.append((args[1], args[2]))
        return original(*args, **kwargs)

    monkeypatch.setattr(photo_events_day_scan, 'read_scan_batch', record_scan)
    for _ in range(20):
        db.execute('BEGIN')
        with sqlite3.connect(path) as cache:
            cache.execute('BEGIN')
            result = photo_events_simple_update.step(cache, db)
        db.rollback()
        if result['phase'] == 'ready':
            break
    else:
        pytest.fail('simple update did not reach ready state')
    assert scans == [(86_400_000, 172_800_000)]
    db.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        photo_events_simple_update.finish(cache, db, state={'events': [{'count': 1}]})
        assert not photo_events_simple_update.start(cache, db)
    db.rollback()
    assert len(scans) == 1
    db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
    db.commit()
    db.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        assert photo_events_simple_store.read(cache, db)[0] == 'pending'
        assert photo_events_simple_update.start(cache, db)
        with pytest.raises(DayStoreError, match='incomplete'):
            photo_events_simple_update.finish(cache, db, state={'events': []})
        assert photo_events_simple_store.read(cache, db)[1] == {'events': [{'count': 1}]}
    db.rollback()


def test_simplified_initial_history_resumes_with_zero_revision_dates(db, tmp_path):
    from photo_search.api import photo_events_simple_store, photo_events_simple_update
    from photo_search.api.photo_events_revisions import revision_head

    db.execute('DELETE FROM photo_event_day_revision')
    db.execute('UPDATE photo_event_tracking SET revision=0')
    db.commit()
    path = tmp_path / 'simple-history.db'
    db.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        photo_events_simple_store.initialize(cache, binding={'library': 'synthetic'})
        photo_events_simple_update.initialize(cache, head=revision_head(db), history_complete=False)
        photo_events_simple_update.start_history(cache, upper_day=3)
        result = photo_events_simple_update.history_step(cache, db)
        assert result['day'] == 1 and result['scanned'] == 1
    db.rollback()
    db.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        assert photo_events_simple_update.history_step(cache, db)['complete']
        assert cache.execute('SELECT day,revision,complete FROM event_day_build').fetchall() == [(1, 0, 1)]
        assert cache.execute('SELECT history_complete FROM simple_tracking').fetchone()[0] == 1
    db.rollback()


def test_simplified_replay_publishes_existing_v8_state_from_day_summaries(db, tmp_path):
    import datetime as dt

    from photo_search.api import photo_events_simple_replay, photo_events_simple_store, photo_events_simple_update
    from photo_search.api.photo_events import _valid_state
    from photo_search.api.photo_events_revisions import revision_head

    day = 739_000
    today = dt.date.fromordinal(day + 2)
    db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=1', (day * 86_400_000 + 1,))
    db.commit()
    path = tmp_path / 'simple-replay.db'
    db.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        photo_events_simple_store.initialize(cache, binding={'library': 'synthetic'})
        from photo_search.api.photo_events_day_store import set_window_anchor
        set_window_anchor(cache, today.toordinal())
        photo_events_simple_update.initialize(cache, head=revision_head(db), history_complete=False)
        photo_events_simple_update.start_history(cache, upper_day=today.toordinal())
    db.rollback()
    for _ in range(20):
        db.execute('BEGIN')
        with sqlite3.connect(path) as cache:
            cache.execute('BEGIN')
            result = photo_events_simple_update.history_step(cache, db)
        db.rollback()
        if result['complete']:
            break
    else:
        pytest.fail('history did not finish')
    db.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        assert photo_events_simple_update.start(cache, db)
    db.rollback()
    for _ in range(20):
        db.execute('BEGIN')
        with sqlite3.connect(path) as cache:
            cache.execute('BEGIN')
            result = photo_events_simple_update.step(cache, db)
        db.rollback()
        if result['phase'] == 'ready':
            break
    else:
        pytest.fail('changed-day update did not finish')
    db.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        photo_events_simple_replay.start(cache, db, today=today)
    db.rollback()
    for _ in range(20):
        db.execute('BEGIN')
        with sqlite3.connect(path) as cache:
            cache.execute('BEGIN')
            result = photo_events_simple_replay.step(cache, db, today=today)
        db.rollback()
        if result['phase'] == 'publish':
            break
    else:
        pytest.fail('simple replay did not finish')
    db.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        status, state = photo_events_simple_store.read(cache, db)
        assert status == 'current' and _valid_state(state, today)
        assert state['progress']['eligible_photos'] == 1
    db.rollback()


def test_simplified_legacy_baseline_preserves_original_and_marks_old_date_changes(db, tmp_path):
    import datetime as dt

    from photo_search.api import photo_events_simple_store, photo_events_simple_update
    from photo_search.api.photo_events import _new_state
    from photo_search.api.photo_events_cache import EventCacheFile

    today = dt.date(2026, 1, 1)
    legacy = EventCacheFile(tmp_path / 'workspace')
    binding = {'legacy': 'synthetic'}
    state = _new_state(today)
    state['complete'] = True
    state['history_exhausted'] = True
    assert legacy.save(binding, state)
    original = legacy.path.read_bytes()
    path = tmp_path / 'simple-legacy.db'
    db.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        photo_events_simple_store.initialize(cache, binding={'library': 'synthetic'})
        assert photo_events_simple_store.import_legacy(cache, db, legacy=legacy, binding=binding, today=today)
        assert photo_events_simple_store.read_baseline(cache, db)[0] == 'current'
        assert not photo_events_simple_update.start(cache, db)
    db.rollback()
    assert legacy.path.read_bytes() == original
    db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
    db.commit()
    db.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        assert photo_events_simple_update.start(cache, db)
        assert photo_events_simple_store.read_baseline(cache, db)[0] == 'pending'
        photo_events_simple_update.step(cache, db)
        assert photo_events_simple_update.step(cache, db)['phase'] == 'historical_update_required'
        assert legacy.path.read_bytes() == original
    db.rollback()


def test_simplified_service_runs_first_use_and_incremental_refresh(db, tmp_path, monkeypatch):
    import datetime as dt
    from contextlib import contextmanager

    from photo_search.api import photo_events_day_scan
    from photo_search.api.photo_events_simple_service import SimpleEventService
    from photo_search.taken_time import contract, effective_catalog

    day = 739_000
    today = dt.date.fromordinal(day + 2)
    db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=1', (day * 86_400_000 + 1,))
    db.execute('INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
               (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
    db.execute('INSERT INTO effective_time_backfill VALUES(1,?,480,1,1)', (effective_catalog.EFFECTIVE_RULES_VERSION,))
    db.execute('DELETE FROM photo_event_day_revision')
    db.execute('UPDATE photo_event_tracking SET revision=0')
    db.commit()

    class Catalog:
        @contextmanager
        def read_snapshot(self):
            db.execute('BEGIN')
            try:
                yield db
            finally:
                db.rollback()

    catalog = Catalog()
    service = SimpleEventService(Path(db.execute('PRAGMA database_list').fetchone()[2]), tmp_path / 'workspace')
    scans = []
    original = photo_events_day_scan.read_scan_batch

    def record_scan(*args, **kwargs):
        scans.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(photo_events_day_scan, 'read_scan_batch', record_scan)
    assert not service.run(catalog, today=today)['complete']
    for _ in range(50):
        result = service.run(catalog, today=today, scan=True)
        if result['complete']:
            break
    else:
        pytest.fail('first-use event workflow did not finish')
    assert result['progress']['eligible_photos'] == 1 and len(scans) == 1
    assert service.run(catalog, today=today)['complete'] and len(scans) == 1
    db.execute("INSERT INTO metadata(key,value) VALUES('unrelated-demo','x')")
    db.commit()
    assert service.run(catalog, today=today)['complete'] and len(scans) == 1
    db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
    db.commit()
    assert service.run(catalog, today=today)['updating']
    service.set_paused(catalog, today=today, paused=True)
    service = SimpleEventService(Path(db.execute('PRAGMA database_list').fetchone()[2]), tmp_path / 'workspace')
    assert service.run(catalog, today=today, scan=True)['paused'] and len(scans) == 1
    service.set_paused(catalog, today=today, paused=False)
    for _ in range(50):
        result = service.run(catalog, today=today, scan=True)
        if result['complete']:
            break
    else:
        pytest.fail('incremental event workflow did not finish')
    assert result['progress']['eligible_photos'] == 0 and len(scans) == 2
    from photo_search.api.photo_events_day_store import DayStoreError

    with pytest.raises(DayStoreError, match='confirmation'):
        service.start_full(catalog, today=today, confirmed=False)
    service.start_full(catalog, today=today, confirmed=True)
    assert service.run(catalog, today=today)['updating']
    for _ in range(50):
        result = service.run(catalog, today=today, scan=True)
        if result['complete']:
            break
    else:
        pytest.fail('confirmed full rebuild did not finish')
    assert result['progress']['eligible_photos'] == 0 and len(scans) == 3


def test_simplified_service_keeps_verified_legacy_when_new_date_is_added(db, tmp_path):
    import datetime as dt
    from contextlib import contextmanager

    from photo_search.api.photo_events import _new_state
    from photo_search.api.photo_events_cache import EventCacheFile, snapshot_binding
    from photo_search.api.photo_events_simple_service import SimpleEventService
    from photo_search.taken_time import contract, effective_catalog

    old_today = dt.date(2026, 1, 1)
    new_today = dt.date(2026, 1, 3)
    db.execute('INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
               (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
    db.execute('INSERT INTO effective_time_backfill VALUES(1,?,480,1,1)', (effective_catalog.EFFECTIVE_RULES_VERSION,))
    db.commit()
    database = Path(db.execute('PRAGMA database_list').fetchone()[2])
    root = tmp_path / 'workspace'
    legacy = EventCacheFile(root)
    state = _new_state(old_today)
    state['complete'] = True
    state['history_exhausted'] = True
    state['progress']['checked_assets'] = 3
    assert legacy.save(snapshot_binding(db, database, root), state)
    original = legacy.path.read_bytes()

    class Catalog:
        @contextmanager
        def read_snapshot(self):
            db.execute('BEGIN')
            try:
                yield db
            finally:
                db.rollback()

    catalog = Catalog()
    service = SimpleEventService(database, root)
    result = service.run(catalog, today=old_today)
    assert result['complete'] and result['progress']['checked_assets'] == 3
    # Exercise an older baseline alongside a later snapshot whose fixed
    # alignment was established independently.
    with service._cache() as cache:
        cache.execute('UPDATE event_cache_meta SET anchor=anchor+2')
    db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(2,?,1,0,'ACTIVE')", ('2' * 64,))
    db.execute("INSERT INTO asset_effective_times VALUES(2,?,'CAPTURE')", (old_today.toordinal() * 86_400_000 + 1,))
    db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
               "VALUES(1,'new.jpg','new.jpg',2,1,0,'PRESENT')")
    db.commit()
    assert service.run(catalog, today=new_today)['updating']
    for _ in range(50):
        result = service.run(catalog, today=new_today, scan=True)
        if result['complete']:
            break
    else:
        pytest.fail('legacy incremental workflow did not finish')
    assert result['progress']['checked_assets'] == 4 and not result['updating']
    with service._cache() as cache:
        import json
        baseline = json.loads(cache.execute('SELECT payload FROM simple_baseline').fetchone()[0])
        current = json.loads(cache.execute('SELECT payload FROM simple_snapshot').fetchone()[0])
        assert baseline['high'] // 86_400_000 == old_today.toordinal()
        assert current['routine_anchor_day'] == old_today.toordinal() + 2
    assert legacy.path.read_bytes() == original


def test_simplified_service_visible_event_and_write_proof_rejects_intervening_decision(db, tmp_path):
    import datetime as dt
    from contextlib import contextmanager

    from photo_search.api.photo_events_day_store import DayStoreError
    from photo_search.api.photo_events_simple_service import SimpleEventService
    from photo_search.taken_time import contract, effective_catalog

    day = 739_000
    today = dt.date.fromordinal(day + 2)
    first = day * 86_400_000 + 1
    db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=1', (first,))
    for asset_id in range(2, 31):
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,0,'ACTIVE')",
                   (asset_id, f'{asset_id:064x}'))
        db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')",
                   (asset_id, first + (asset_id % 4) * 600_000))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                   "VALUES(1,?,?,?,1,0,'PRESENT')", (f'{asset_id}.jpg', f'{asset_id}.jpg', asset_id))
    keep_id = f'{first}:{first + 1_800_001}'
    db.execute('INSERT INTO metadata(key,value) VALUES(?,?)', (f'photo_event_kept_v1:{keep_id}', '1'))
    db.execute('INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
               (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
    db.execute('INSERT INTO effective_time_backfill VALUES(1,?,480,1,1)', (effective_catalog.EFFECTIVE_RULES_VERSION,))
    db.commit()

    class Catalog:
        @contextmanager
        def read_snapshot(self):
            db.execute('BEGIN')
            try:
                yield db
            finally:
                db.rollback()

    catalog = Catalog()
    service = SimpleEventService(Path(db.execute('PRAGMA database_list').fetchone()[2]), tmp_path / 'workspace')
    service.run(catalog, today=today)
    for _ in range(60):
        result = service.run(catalog, today=today, scan=True)
        if result['complete']:
            break
    else:
        pytest.fail('event workflow did not finish')
    assert len(result['events']) == 1 and result['events'][0]['count'] == 30
    proof = service.prepare_write(catalog, today=today)
    db.execute("DELETE FROM metadata WHERE key=?", (f'photo_event_kept_v1:{keep_id}',))
    db.commit()
    db.execute('BEGIN')
    with pytest.raises(DayStoreError, match='changed before'):
        service.validate_write(db, proof)
    db.rollback()


def test_simplified_service_limits_each_request_to_400_candidates(db, tmp_path, monkeypatch):
    import datetime as dt
    from contextlib import contextmanager

    from photo_search.api import photo_events_day_scan
    from photo_search.api.photo_events_simple_service import SimpleEventService
    from photo_search.taken_time import contract, effective_catalog

    day = 739_000
    today = dt.date.fromordinal(day + 2)
    db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=1', (day * 86_400_000 + 1,))
    for asset_id in range(2, 406):
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,0,'ACTIVE')",
                   (asset_id, f'{asset_id:064x}'))
        db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, day * 86_400_000 + asset_id))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                   "VALUES(1,?,?,?,1,0,'PRESENT')", (f'{asset_id}.jpg', f'{asset_id}.jpg', asset_id))
    db.execute('INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
               (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
    db.execute('INSERT INTO effective_time_backfill VALUES(1,?,480,1,1)', (effective_catalog.EFFECTIVE_RULES_VERSION,))
    db.commit()

    class Catalog:
        @contextmanager
        def read_snapshot(self):
            db.execute('BEGIN')
            try:
                yield db
            finally:
                db.rollback()

    catalog = Catalog()
    service = SimpleEventService(Path(db.execute('PRAGMA database_list').fetchone()[2]), tmp_path / 'workspace')
    original = photo_events_day_scan.read_scan_batch
    counts = []

    def record_scan(*args, **kwargs):
        result = original(*args, **kwargs)
        counts.append(result.scanned)
        return result

    monkeypatch.setattr(photo_events_day_scan, 'read_scan_batch', record_scan)
    service.run(catalog, today=today)
    for _ in range(30):
        counts.clear()
        result = service.run(catalog, today=today, scan=True)
        assert sum(counts) <= 400
        if result['complete']:
            break
    else:
        pytest.fail('bounded event workflow did not finish')
    assert result['progress']['eligible_photos'] == 405


def test_simplified_service_includes_cached_future_date_when_day_arrives(db, tmp_path):
    import datetime as dt
    from contextlib import contextmanager

    from photo_search.api.photo_events_simple_service import SimpleEventService
    from photo_search.taken_time import contract, effective_catalog

    day = 739_000
    today = dt.date.fromordinal(day + 1)
    db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=1', ((day + 1) * 86_400_000 + 1,))
    db.execute('INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
               (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
    db.execute('INSERT INTO effective_time_backfill VALUES(1,?,480,1,1)', (effective_catalog.EFFECTIVE_RULES_VERSION,))
    # An upgraded catalog has no tracking row for pre-existing future photos.
    db.execute('DELETE FROM photo_event_day_revision')
    db.execute('UPDATE photo_event_tracking SET revision=0')
    db.commit()

    class Catalog:
        @contextmanager
        def read_snapshot(self):
            db.execute('BEGIN')
            try:
                yield db
            finally:
                db.rollback()

    catalog = Catalog()
    service = SimpleEventService(Path(db.execute('PRAGMA database_list').fetchone()[2]), tmp_path / 'workspace')
    service.run(catalog, today=today)
    for _ in range(20):
        result = service.run(catalog, today=today, scan=True)
        if result['complete']:
            break
    assert result['complete'] and result['progress']['eligible_photos'] == 0
    tomorrow = today + dt.timedelta(days=1)
    assert service.run(catalog, today=tomorrow)['updating']
    for _ in range(20):
        result = service.run(catalog, today=tomorrow, scan=True)
        if result['complete']:
            break
    assert result['complete'] and result['progress']['eligible_photos'] == 1


def test_simplified_cancel_rolls_back_current_request(db, tmp_path):
    import datetime as dt
    import threading
    from contextlib import contextmanager
    from photo_search.api.photo_events_scan import EventScanInterrupted
    from photo_search.api.photo_events_simple_service import SimpleEventService
    from photo_search.taken_time import contract, effective_catalog

    day = 739_000
    today = dt.date.fromordinal(day + 2)
    db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=1', (day * 86_400_000 + 1,))
    db.execute('INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
               (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
    db.execute('INSERT INTO effective_time_backfill VALUES(1,?,480,1,1)', (effective_catalog.EFFECTIVE_RULES_VERSION,))
    db.commit()

    class Catalog:
        _catalog_cancel_event = threading.Event()
        @contextmanager
        def read_snapshot(self):
            db.execute('BEGIN')
            try:
                yield db
            finally:
                db.rollback()

    catalog = Catalog()
    service = SimpleEventService(Path(db.execute('PRAGMA database_list').fetchone()[2]), tmp_path / 'workspace')
    service.run(catalog, today=today)
    catalog._catalog_cancel_event.set()
    with pytest.raises(EventScanInterrupted):
        service.run(catalog, today=today, scan=True)
    with sqlite3.connect(service.path) as cache:
        assert cache.execute('SELECT count(*) FROM event_day_build').fetchone()[0] == 0
        assert cache.execute('SELECT upper_day FROM simple_history').fetchone()[0] == 3_652_059
    catalog._catalog_cancel_event.clear()
    assert service.run(catalog, today=today, scan=True)['complete']


def test_simplified_ready_update_restarts_if_catalog_changes_before_replay(db, tmp_path):
    import datetime as dt
    from contextlib import contextmanager
    from photo_search.api import photo_events_simple_store, photo_events_simple_update
    from photo_search.api.photo_events_revisions import revision_head
    from photo_search.api.photo_events_simple_service import SimpleEventService
    from photo_search.taken_time import contract, effective_catalog

    day = 739_000
    today = dt.date.fromordinal(day + 2)
    db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=1', (day * 86_400_000 + 1,))
    db.execute('INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
               (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
    db.execute('INSERT INTO effective_time_backfill VALUES(1,?,480,1,1)', (effective_catalog.EFFECTIVE_RULES_VERSION,))
    db.commit()

    class Catalog:
        @contextmanager
        def read_snapshot(self):
            db.execute('BEGIN')
            try:
                yield db
            finally:
                db.rollback()

    catalog = Catalog()
    service = SimpleEventService(Path(db.execute('PRAGMA database_list').fetchone()[2]), tmp_path / 'workspace')
    db.execute('BEGIN')
    with service._cache() as cache:
        photo_events_simple_store.initialize(cache, binding={'library': 'synthetic'})
        photo_events_simple_update.initialize(cache, head=revision_head(db), history_complete=True)
        assert photo_events_simple_update.start(cache, db)
        for _ in range(10):
            if photo_events_simple_update.step(cache, db)['phase'] == 'ready':
                break
        else:
            pytest.fail('update did not reach ready')
    db.rollback()
    db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
    db.commit()
    db.execute('BEGIN')
    with service._cache() as cache:
        assert service._step(cache, db, today=today)['phase'] == 'restart'
        assert cache.execute('SELECT count(*) FROM simple_update').fetchone()[0] == 0
        assert service._step(cache, db, today=today)['phase'] == 'start_update'
    db.rollback()


def test_simplified_legacy_finds_preexisting_future_photo_when_date_arrives(db, tmp_path):
    import datetime as dt
    from contextlib import contextmanager
    from photo_search.api.photo_events import _new_state
    from photo_search.api.photo_events_cache import EventCacheFile, snapshot_binding
    from photo_search.api.photo_events_simple_service import SimpleEventService
    from photo_search.taken_time import contract, effective_catalog

    first_day = dt.date(2026, 1, 1)
    future_day = first_day + dt.timedelta(days=2)
    db.execute('UPDATE asset_effective_times SET effective_time_sort=? WHERE asset_id=1',
               (contract.civil_key(future_day.year, future_day.month, future_day.day, 12),))
    db.execute('INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
               (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
    db.execute('INSERT INTO effective_time_backfill VALUES(1,?,480,1,1)', (effective_catalog.EFFECTIVE_RULES_VERSION,))
    db.commit()
    path = Path(db.execute('PRAGMA database_list').fetchone()[2])
    root = tmp_path / 'workspace'
    legacy = EventCacheFile(root)
    old = _new_state(first_day)
    old['complete'] = old['history_exhausted'] = True
    assert legacy.save(snapshot_binding(db, path, root), old)

    class Catalog:
        @contextmanager
        def read_snapshot(self):
            db.execute('BEGIN')
            try:
                yield db
            finally:
                db.rollback()

    catalog = Catalog()
    service = SimpleEventService(path, root)
    assert service.run(catalog, today=first_day)['complete']
    assert service.run(catalog, today=future_day)['updating']
    for _ in range(20):
        result = service.run(catalog, today=future_day, scan=True)
        if result['complete']:
            break
    else:
        pytest.fail('calendar continuation did not finish')
    assert result['progress']['eligible_photos'] == 1 and not result['updating']
