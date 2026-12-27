import sqlite3

import pytest

from photo_search.api.photo_events_day_store import (
    MAX_DAY_BYTES,
    DayStoreError,
    bind,
    initialize,
    read_days,
    save_day,
    set_window_anchor,
)


def test_day_updates_are_local_paginated_and_transactional(tmp_path):
    path = tmp_path / 'cache.db'
    with sqlite3.connect(path) as db:
        initialize(db)
        bind(db, {'catalog': 'test'})
        for day in range(105):
            save_day(db, day=day, revision=1, complete=True, payload={'value': day})
    with sqlite3.connect(path) as db:
        first = read_days(db, before=105)
        assert len(first) == 90 and first[0][0] == 104 and first[-1][0] == 15
        assert [row[0] for row in read_days(db, before=15)] == list(range(14, -1, -1))
        save_day(db, day=104, revision=2, complete=False, payload={'cursor': [4, 5]})
        db.rollback()
        assert read_days(db, before=105, limit=1)[0] == (104, 1, True, {'value': 104})
        save_day(db, day=104, revision=2, complete=False, payload={'cursor': [4, 5]})
    with sqlite3.connect(path) as db:
        assert read_days(db, before=105, limit=1)[0] == (104, 2, False, {'cursor': [4, 5]})
        assert read_days(db, before=104, limit=1)[0] == (103, 1, True, {'value': 103})


def test_invalid_and_corrupted_records_are_rejected():
    with sqlite3.connect(':memory:') as db:
        initialize(db)
        bind(db, {'catalog': 'test'})
        with pytest.raises(DayStoreError):
            save_day(db, day=1, revision=1, complete=True, payload={'x': 'x' * MAX_DAY_BYTES})
        assert read_days(db, before=2) == []
        with pytest.raises(DayStoreError):
            read_days(db, before=3, limit=91)
        db.execute('INSERT INTO event_day_build VALUES(1,1,1,?)', (b'broken',))
        with pytest.raises(DayStoreError):
            read_days(db, before=2)


def test_unknown_format_does_not_get_replaced():
    with sqlite3.connect(':memory:') as db:
        initialize(db)
        bind(db, {'catalog': 'test'})
        db.execute('UPDATE event_cache_meta SET format_version=2')
        with pytest.raises(DayStoreError):
            initialize(db)
        with pytest.raises(DayStoreError):
            bind(db, {'catalog': 'test'})
        assert db.execute('SELECT format_version FROM event_cache_meta').fetchone()[0] == 2


def test_old_build_cannot_replace_newer_or_regress_completed_day():
    with sqlite3.connect(':memory:') as db:
        initialize(db)
        bind(db, {'catalog': 'test'})
        save_day(db, day=1, revision=3, complete=True, payload={'count': 10})
        with pytest.raises(DayStoreError):
            save_day(db, day=1, revision=2, complete=True, payload={'count': 9})
        with pytest.raises(DayStoreError):
            save_day(db, day=1, revision=3, complete=False, payload={'cursor': 1})
        assert read_days(db, before=2) == [(1, 3, True, {'count': 10})]
        save_day(db, day=1, revision=4, complete=False, payload={'cursor': 1})
        assert read_days(db, before=2) == [(1, 4, False, {'cursor': 1})]


def test_binding_rejects_other_catalogs_and_never_rebinds_existing_days():
    with sqlite3.connect(':memory:') as db:
        initialize(db)
        bind(db, {'catalog': 'a', 'generation': 'first', 'rules': 1})
        bind(db, {'rules': 1, 'generation': 'first', 'catalog': 'a'})
        save_day(db, day=1, revision=1, complete=True, payload={'count': 1})
        with pytest.raises(DayStoreError):
            bind(db, {'catalog': 'a', 'generation': 'restored', 'rules': 1})
        assert read_days(db, before=2) == [(1, 1, True, {'count': 1})]
    with sqlite3.connect(':memory:') as db:
        initialize(db)
        db.execute("INSERT INTO event_day_build VALUES(1,1,1,?)", (b'{}',))
        with pytest.raises(DayStoreError):
            bind(db, {'catalog': 'a'})


def test_disk_full_preserves_previous_committed_day(tmp_path):
    path = tmp_path / 'events.db'
    with sqlite3.connect(path) as db:
        initialize(db)
        bind(db, {'catalog': 'test'})
        save_day(db, day=1, revision=1, complete=True, payload={'count': 1})
    with sqlite3.connect(path) as db:
        pages = db.execute('PRAGMA page_count').fetchone()[0]
        db.execute(f'PRAGMA max_page_count={pages + 1}')
        with pytest.raises(sqlite3.OperationalError, match='full'):
            save_day(db, day=1, revision=2, complete=False, payload={'data': 'x' * (MAX_DAY_BYTES // 2)})
        db.rollback()
    with sqlite3.connect(path) as db:
        assert read_days(db, before=2) == [(1, 1, True, {'count': 1})]


def test_cache_larger_than_legacy_limit_supports_local_updates(tmp_path):
    path = tmp_path / 'events.db'
    blob = 'x' * (500 * 1024)
    with sqlite3.connect(path) as db:
        initialize(db)
        bind(db, {'catalog': 'test'})
        for day in range(35):
            save_day(db, day=day, revision=1, complete=True, payload={'data': blob, 'day': day})
    assert path.stat().st_size > 16 * 1024 * 1024
    with sqlite3.connect(path) as db:
        save_day(db, day=17, revision=2, complete=True, payload={'data': 'changed'})
        assert read_days(db, before=18, limit=1) == [(17, 2, True, {'data': 'changed'})]
        assert read_days(db, before=17, limit=1)[0][3]['day'] == 16


def test_window_anchor_is_persistent_and_cannot_be_silently_shifted(tmp_path):
    path = tmp_path / 'events.db'
    with sqlite3.connect(path) as db:
        initialize(db)
        bind(db, {'catalog': 'test'})
        set_window_anchor(db, 1000)
    with sqlite3.connect(path) as db:
        bind(db, {'catalog': 'test'})
        set_window_anchor(db, 1000)
        with pytest.raises(DayStoreError):
            set_window_anchor(db, 1001)
        assert db.execute('SELECT anchor FROM event_cache_meta').fetchone()[0] == 1000


def test_unbound_rebuild_data_cannot_be_claimed_by_another_library():
    with sqlite3.connect(':memory:') as db:
        initialize(db)
        db.execute("INSERT INTO event_day_rebuild VALUES(1,1,1,?)", (b'{}',))
        with pytest.raises(DayStoreError, match='unbound'):
            bind(db, {'catalog': 'other'})
        assert db.execute('SELECT binding FROM event_cache_meta').fetchone()[0] is None
