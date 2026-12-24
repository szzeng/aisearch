import sqlite3
import threading

import pytest

from photo_search.api.photo_events_scan import EventScanInterrupted, read_scan_batch


def connection():
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE assets(asset_id INTEGER PRIMARY KEY, sha256 TEXT, state TEXT);
        CREATE TABLE asset_effective_times(asset_id INTEGER PRIMARY KEY, effective_time_sort INTEGER, effective_time_source TEXT);
        CREATE INDEX idx_effective_time_sort ON asset_effective_times(effective_time_sort,asset_id);
        CREATE TABLE file_locations(asset_id INTEGER, availability TEXT, relative_path TEXT);
        CREATE INDEX idx_file_locations_asset ON file_locations(asset_id);
        CREATE INDEX idx_file_locations_present_asset ON file_locations(asset_id) WHERE availability='PRESENT';
        CREATE TABLE asset_geo_facts(asset_id INTEGER PRIMARY KEY, input_revision TEXT, status TEXT, datum_status TEXT, latitude REAL, longitude REAL);
        CREATE TABLE asset_video_metadata(asset_id INTEGER PRIMARY KEY,input_revision TEXT,probe_status TEXT,geo_status TEXT,datum_status TEXT,latitude REAL,longitude REAL);
    """)
    return db


def test_scanning_advances_over_ineligible_and_equal_times():
    db = connection()
    db.executemany("INSERT INTO assets VALUES (?, 'hash', 'ACTIVE')", ((i,) for i in range(1, 802)))
    db.executemany("INSERT INTO asset_effective_times VALUES (?, 100, ?)",
                   ((i, 'CAPTURE' if i != 2 else 'FILE_MTIME') for i in range(1, 802)))
    db.executemany("INSERT INTO file_locations VALUES (?, 'PRESENT', 'x.jpg')", ((i,) for i in (1, 2)))
    db.execute("INSERT INTO asset_geo_facts VALUES (1, 'hash', 'VALID', 'WGS84', 0, 0)")
    first = read_scan_batch(db, 0, 101)
    second = read_scan_batch(db, 0, 101, cursor=first.cursor)
    third = read_scan_batch(db, 0, 101, cursor=second.cursor)
    assert (first.scanned, second.scanned, third.scanned) == (400, 400, 1)
    assert first.cursor == (100, 402) and second.cursor == (100, 2)
    assert first.eligible == second.eligible == ()
    assert third.eligible == ((1, 100, 0, 0),)
    assert third.exhausted


def test_invalid_gps_is_not_used_and_missing_location_excluded():
    db = connection()
    db.executemany("INSERT INTO assets VALUES (?, 'hash', 'ACTIVE')", [(1,), (2,)])
    db.executemany("INSERT INTO asset_effective_times VALUES (?, ?, 'CAPTURE')", [(1, 1), (2, 2)])
    db.executemany("INSERT INTO file_locations VALUES (?, ?, 'x.jpg')", [(1, 'PRESENT'), (2, 'MISSING')])
    db.execute("INSERT INTO asset_geo_facts VALUES (1, 'stale', 'VALID', 'WGS84', 1, 2)")
    assert read_scan_batch(db, 0, 3).eligible == ((1, 1, None, None),)


def test_cancelled_and_bad_cursor_refuse():
    db = connection()
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(EventScanInterrupted):
        read_scan_batch(db, 0, 100, cancelled=cancelled)
    with pytest.raises(ValueError):
        read_scan_batch(db, 0, 100, cursor=(100, 1))


def test_timeout_does_not_return_cursor_and_can_retry(monkeypatch):
    from photo_search.api import photo_events_scan

    db = connection()
    db.executemany("INSERT INTO assets VALUES (?, 'hash', 'ACTIVE')", ((i,) for i in range(1, 401)))
    db.executemany("INSERT INTO asset_effective_times VALUES (?, ?, 'CAPTURE')", ((i, i) for i in range(1, 401)))
    calls = iter([0.0] + [1.0] * 100)
    with monkeypatch.context() as patch:
        patch.setattr(photo_events_scan.time, 'monotonic', lambda: next(calls))
        with pytest.raises(photo_events_scan.EventScanBudgetExceeded):
            read_scan_batch(db, 0, 401)
    retried = read_scan_batch(db, 0, 401)
    assert retried.scanned == 400
    assert retried.cursor == (1, 1)


def test_cancel_during_sql_can_retry_without_cursor():
    class CancelOnCheck:
        def __init__(self):
            self.calls = 0

        def is_set(self):
            self.calls += 1
            return self.calls >= 2

    db = connection()
    db.executemany("INSERT INTO assets VALUES (?, 'hash', 'ACTIVE')", ((i,) for i in range(1, 401)))
    db.executemany("INSERT INTO asset_effective_times VALUES (?, ?, 'CAPTURE')", ((i, i) for i in range(1, 401)))
    with pytest.raises(EventScanInterrupted):
        read_scan_batch(db, 0, 401, cancelled=CancelOnCheck())
    assert read_scan_batch(db, 0, 401).scanned == 400


def test_late_completion_is_not_published(monkeypatch):
    from photo_search.api import photo_events_scan

    db = connection()
    calls = iter([0.0, 1.0])
    with monkeypatch.context() as patch:
        patch.setattr(photo_events_scan.time, 'monotonic', lambda: next(calls))
        with pytest.raises(photo_events_scan.EventScanBudgetExceeded):
            read_scan_batch(db, 0, 1)


def test_path_fanout_can_resume_in_bounded_chunks():
    from photo_search.api.photo_events_scan import read_location_chunk

    db = sqlite3.connect(':memory:')
    db.executescript('CREATE TABLE file_locations(location_id INTEGER PRIMARY KEY, asset_id INTEGER, '
                     'availability TEXT, relative_path TEXT); '
                     'CREATE INDEX idx_file_locations_asset ON file_locations(asset_id);')
    db.executemany('INSERT INTO file_locations VALUES (?, 1, ?, ?)',
                   ((i, 'PRESENT' if i != 401 else 'MISSING', 'x.jpg' if i in (401, 1001) else 'x.mov')
                    for i in range(1, 1002)))
    cursor = 0
    chunks = []
    while True:
        chunk = read_location_chunk(db, 1, cursor)
        chunks.append(chunk)
        if chunk.has_present_image or chunk.exhausted:
            break
        cursor = chunk.next_location_id
    assert [item.next_location_id for item in chunks] == [400, 800, 1001]
    assert not chunks[0].has_present_image and not chunks[1].has_present_image
    assert chunks[2].has_present_image and chunks[2].exhausted
    plan = db.execute('EXPLAIN QUERY PLAN SELECT location_id,availability,relative_path FROM file_locations '
                      'INDEXED BY idx_file_locations_asset WHERE asset_id=? AND location_id>? '
                      'ORDER BY location_id LIMIT ?', (1, 800, 400)).fetchall()
    assert any('idx_file_locations_asset' in row[3] and 'rowid>?' in row[3] for row in plan)


def test_real_vm_cancellation_on_extreme_path_fanout():
    from photo_search.api.photo_events_scan import read_scan_batch

    db = sqlite3.connect(':memory:')
    db.executescript("CREATE TABLE assets(asset_id INTEGER PRIMARY KEY, sha256 TEXT, state TEXT);"
                     "CREATE TABLE asset_effective_times(asset_id INTEGER PRIMARY KEY, effective_time_sort INTEGER, effective_time_source TEXT);"
                     "CREATE INDEX idx_effective_time_sort ON asset_effective_times(effective_time_sort,asset_id);"
                     "CREATE TABLE file_locations(location_id INTEGER PRIMARY KEY, asset_id INTEGER, availability TEXT, relative_path TEXT);"
                     "CREATE INDEX idx_file_locations_asset ON file_locations(asset_id);"
                     "CREATE INDEX idx_file_locations_present_asset ON file_locations(asset_id) WHERE availability='PRESENT';"
                     "CREATE TABLE asset_geo_facts(asset_id INTEGER PRIMARY KEY, input_revision TEXT, status TEXT, datum_status TEXT, latitude REAL, longitude REAL);"
                     "CREATE TABLE asset_video_metadata(asset_id INTEGER PRIMARY KEY,input_revision TEXT,probe_status TEXT,geo_status TEXT,datum_status TEXT,latitude REAL,longitude REAL);"
                     "INSERT INTO assets VALUES(1,'hash','ACTIVE');"
                     "INSERT INTO asset_effective_times VALUES(1,1,'CAPTURE');")
    db.executemany("INSERT INTO file_locations VALUES(?,1,'PRESENT','video.mov')", ((i,) for i in range(1, 100001)))
    cancelled = threading.Event()
    timer = threading.Timer(0.002, cancelled.set)
    timer.start()
    try:
        with pytest.raises(EventScanInterrupted):
            read_scan_batch(db, 0, 2, cancelled=cancelled)
    finally:
        timer.join()
    cancelled.clear()
    from photo_search.api.photo_events_scan import read_location_chunk
    assert read_location_chunk(db, 1, 0).next_location_id == 400


def test_invalid_and_assumed_gps_qualification():
    db = connection()
    db.executemany("INSERT INTO assets VALUES (?, 'hash', 'ACTIVE')", [(1,), (2,)])
    db.executemany("INSERT INTO asset_effective_times VALUES (?, ?, 'CAPTURE')", [(1, 1), (2, 2)])
    db.executemany("INSERT INTO file_locations VALUES (?, 'PRESENT', 'x.jpg')", [(1,), (2,)])
    db.execute("INSERT INTO asset_geo_facts VALUES (1, 'hash', 'INVALID', 'UNSUPPORTED', 1, 2)")
    db.execute("INSERT INTO asset_geo_facts VALUES (2, 'hash', 'VALID', 'ASSUMED_WGS84', 0, 0)")
    assert read_scan_batch(db, 0, 3).eligible == ((2, 2, 0, 0), (1, 1, None, None))


def test_supported_video_and_current_gps_follow_same_bounded_path():
    from photo_search.api.photo_events_scan import next_scan_candidate

    db = connection()
    db.executemany("INSERT INTO assets VALUES (?, 'hash', 'ACTIVE')", [(1,), (2,), (3,), (4,)])
    db.executemany("INSERT INTO asset_effective_times VALUES (?, 100, ?)",
                   [(1, 'CAPTURE'), (2, 'FILE_MTIME'), (3, 'CAPTURE'), (4, 'CAPTURE')])
    db.executemany("INSERT INTO file_locations VALUES (?, ?, ?)",
                   [(1, 'PRESENT', 'a.MP4'), (2, 'PRESENT', 'b.mp4'),
                    (3, 'MISSING', 'c.mp4'), (4, 'PRESENT', 'd.mov')])
    db.execute("INSERT INTO asset_video_metadata VALUES (1, 'hash', 'READY', 'VALID', 'ASSUMED_WGS84', 0, 1)")
    batch = read_scan_batch(db, 0, 101)
    assert batch.eligible == ((1, 100, 0, 1),)
    row = next_scan_candidate(db, 0, 101, (100, 2))
    assert tuple(row) == (1, 100, 'CAPTURE', 'ACTIVE', 0, 1)
