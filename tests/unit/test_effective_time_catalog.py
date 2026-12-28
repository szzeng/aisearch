"""Synthetic, isolated tests of batched time fact selection."""

import sqlite3

import pytest

from photo_search.taken_time import contract
from photo_search.taken_time.effective_catalog import calculate_batch


@pytest.fixture
def db():
    connection = sqlite3.connect(":memory:")
    connection.executescript("""
        CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE assets (asset_id INTEGER PRIMARY KEY, sha256 TEXT);
        CREATE TABLE asset_metadata (asset_id INTEGER PRIMARY KEY, time_source TEXT, taken_at_sort INTEGER);
        CREATE TABLE asset_video_metadata (asset_id INTEGER PRIMARY KEY, input_revision TEXT,
            probe_status TEXT, time_source TEXT, capture_time_raw TEXT, capture_time_sort INTEGER,
            timezone_offset INTEGER);
        CREATE TABLE file_locations (location_id INTEGER PRIMARY KEY, asset_id INTEGER, mtime_ns INTEGER, relative_path TEXT NOT NULL DEFAULT 'photo.jpg', availability TEXT NOT NULL DEFAULT 'PRESENT');
        CREATE TABLE file_location_creation_times (location_id INTEGER PRIMARY KEY, created_ns INTEGER);
        CREATE TABLE effective_time_pending_locations (location_id INTEGER PRIMARY KEY,
            asset_id INTEGER, created_ns INTEGER, mtime_ns INTEGER);
        INSERT INTO metadata VALUES ('taken_time_rules_version','1');
        INSERT INTO assets VALUES (1,'aaa'),(2,'bbb'),(3,'ccc');
        INSERT INTO asset_metadata VALUES (1,'EXIF_ORIGINAL',100), (2,'EXIF_ROOT',200);
        INSERT INTO file_locations(location_id,asset_id,mtime_ns) VALUES (1,1,3000000000),(2,2,4000000000),(3,2,2000000000);
        INSERT INTO file_location_creation_times VALUES (2,3000000000);
    """)
    yield connection
    connection.close()


def test_batch_selects_capture_files_pending_and_avoids_n_plus_one(db):
    statements = []
    db.set_trace_callback(statements.append)
    result = calculate_batch(db, [1, 2, 3], offset_minutes=0)
    assert (result[1].source, result[1].sort_key) == ("CAPTURE", 100)
    assert (result[2].source, result[2].sort_key) == (
        "FILE_MTIME", contract.civil_key(1970, 1, 1, 0, 0, 2))
    assert result[3].source == "UNKNOWN" and not result[3].processed
    assert len(statements) == 3


def test_old_version_and_current_invalid_video_never_claim_capture(db):
    db.execute("UPDATE metadata SET value='0'")
    assert calculate_batch(db, [1], offset_minutes=0)[1].source == "FILE_MTIME"
    db.execute("UPDATE metadata SET value='1'")
    db.execute("INSERT INTO asset_video_metadata VALUES (1,'aaa','READY','VIDEO_CONTAINER',"
               "'invalid',100,0)")
    assert calculate_batch(db, [1], offset_minutes=0)[1].source == "FILE_MTIME"
    db.execute("UPDATE asset_video_metadata SET input_revision='stale'")
    assert calculate_batch(db, [1], offset_minutes=0)[1].source == "CAPTURE"


def test_trusted_capture_does_not_query_file_times(db):
    statements = []
    db.set_trace_callback(statements.append)
    assert calculate_batch(db, [1], offset_minutes=0)[1].source == "CAPTURE"
    assert len(statements) == 2
    assert all("file_location_creation_times" not in sql for sql in statements)


def test_current_video_validates_raw_key_and_offset(db):
    key = contract.civil_key(2020, 1, 2, 3, 4, 5)
    db.execute("INSERT INTO asset_video_metadata VALUES (1,'aaa','READY','VIDEO_CONTAINER',?,?,480)",
               ("2020-01-02T03:04:05+08:00", key))
    assert calculate_batch(db, [1], offset_minutes=0)[1].sort_key == key
    db.execute("UPDATE asset_video_metadata SET timezone_offset=0")
    assert calculate_batch(db, [1], offset_minutes=0)[1].source == "FILE_MTIME"


def test_batch_limits_and_missing_asset(db):
    assert calculate_batch(db, [], offset_minutes=0) == {}
    assert calculate_batch(db, [999], offset_minutes=0) == {}
    with pytest.raises(ValueError):
        calculate_batch(db, list(range(401)), offset_minutes=0)


@pytest.fixture
def write_db(db):
    db.executescript("""
        CREATE TABLE asset_effective_times (
            asset_id INTEGER PRIMARY KEY REFERENCES assets(asset_id) ON DELETE CASCADE,
            effective_time_sort INTEGER,
            effective_time_source TEXT NOT NULL
        );
        CREATE TABLE effective_time_backfill (
            singleton INTEGER PRIMARY KEY, rules_version INTEGER NOT NULL,
            offset_minutes INTEGER NOT NULL, last_asset_id INTEGER NOT NULL, complete INTEGER NOT NULL
        );
        CREATE TABLE catalog_filter_revision (revision_id INTEGER PRIMARY KEY, revision INTEGER,
            committed_at INTEGER, cause TEXT);
        CREATE TABLE catalog_filter_revision_events (revision INTEGER, cause TEXT, changed_count INTEGER,
            all_assets INTEGER, asset_ids_json TEXT, committed_at INTEGER);
        INSERT INTO catalog_filter_revision VALUES (1,0,0,'');
    """)
    return db


def test_backfill_resume_atomic_completion_and_noop(write_db):
    from photo_search.taken_time.effective_catalog import (
        backfill_batch,
        initialize_state,
        store_batch,
    )

    write_db.execute("BEGIN")
    with write_db:
        initialize_state(write_db, offset_minutes=480)
    write_db.execute("BEGIN")
    with write_db:
        initialize_state(write_db, offset_minutes=0)
        first = backfill_batch(write_db, limit=2, now_ms=1)
        assert first == {"processed": 2, "complete": False, "changed": 2}
    assert tuple(write_db.execute("SELECT offset_minutes,last_asset_id FROM effective_time_backfill").fetchone()) == (480, 2)
    write_db.execute("BEGIN")
    with write_db:
        second = backfill_batch(write_db, limit=2, now_ms=2)
    assert second["processed"] == 1
    assert write_db.execute("SELECT revision FROM catalog_filter_revision").fetchone()[0] == 0
    write_db.execute("BEGIN")
    with write_db:
        assert backfill_batch(write_db, limit=2, now_ms=3)["complete"]
    assert write_db.execute("SELECT revision FROM catalog_filter_revision").fetchone()[0] == 1
    write_db.execute("BEGIN")
    with write_db:
        assert backfill_batch(write_db, now_ms=4)["processed"] == 0
        values = calculate_batch(write_db, [1, 2, 3], offset_minutes=480)
        assert store_batch(write_db, values) == []
    assert write_db.execute("SELECT revision FROM catalog_filter_revision").fetchone()[0] == 1


def test_backfill_rolls_back_rows_and_progress_together(write_db):
    from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state

    write_db.execute("BEGIN")
    with write_db:
        initialize_state(write_db, offset_minutes=0)
    write_db.execute("BEGIN")
    with pytest.raises(RuntimeError), write_db:
        backfill_batch(write_db, limit=2, now_ms=1)
        raise RuntimeError("interrupt")
    assert write_db.execute("SELECT count(*) FROM asset_effective_times").fetchone()[0] == 0
    assert write_db.execute("SELECT last_asset_id FROM effective_time_backfill").fetchone()[0] == 0


def test_incremental_time_change_and_revision_follow_committed_fact(write_db):
    from photo_search.taken_time.effective_catalog import (
        backfill_batch,
        initialize_state,
        refresh_assets_in_transaction,
    )

    write_db.execute("BEGIN")
    with write_db:
        initialize_state(write_db, offset_minutes=0)
        backfill_batch(write_db, now_ms=1)
        backfill_batch(write_db, now_ms=2)
    assert write_db.execute("SELECT revision FROM catalog_filter_revision").fetchone()[0] == 1
    write_db.execute("BEGIN")
    with write_db:
        write_db.execute("UPDATE file_locations SET mtime_ns=1000000000 WHERE location_id=3")
        assert refresh_assets_in_transaction(write_db, [2, 2], now_ms=3) == [2]
    assert write_db.execute("SELECT revision FROM catalog_filter_revision").fetchone()[0] == 2
    write_db.execute("BEGIN")
    with write_db:
        assert refresh_assets_in_transaction(write_db, [2], now_ms=4) == []
    assert write_db.execute("SELECT revision FROM catalog_filter_revision").fetchone()[0] == 2
    write_db.execute("BEGIN")
    with write_db:
        write_db.execute("UPDATE asset_metadata SET time_source='EXIF_ORIGINAL',taken_at_sort=44 WHERE asset_id=2")
        assert refresh_assets_in_transaction(write_db, [2], now_ms=5, already_notified=True) == [2]
    assert write_db.execute("SELECT revision FROM catalog_filter_revision").fetchone()[0] == 2
    assert write_db.execute("SELECT effective_time_sort FROM asset_effective_times WHERE asset_id=2").fetchone()[0] == 44


def test_backfill_and_incremental_interleave_without_overwriting_facts(write_db):
    from photo_search.taken_time.effective_catalog import (
        backfill_batch,
        initialize_state,
        refresh_assets_in_transaction,
    )

    write_db.execute("BEGIN")
    with write_db:
        initialize_state(write_db, offset_minutes=0)
        backfill_batch(write_db, limit=1, now_ms=1)
    write_db.execute("BEGIN")
    with write_db:
        write_db.execute("UPDATE asset_metadata SET taken_at_sort=1234 WHERE asset_id=1")
        write_db.execute("UPDATE asset_metadata SET time_source='EXIF_ORIGINAL',taken_at_sort=5678 WHERE asset_id=2")
        refresh_assets_in_transaction(write_db, [1, 2], now_ms=2, already_notified=True)
    write_db.execute("BEGIN")
    with write_db:
        backfill_batch(write_db, limit=2, now_ms=3)
        backfill_batch(write_db, limit=2, now_ms=3)
    assert dict(write_db.execute("SELECT asset_id,effective_time_sort FROM asset_effective_times WHERE asset_id IN (1,2)")) == {1: 1234, 2: 5678}


def test_legacy_video_capture_is_converted_while_migration_pending(db):
    old = contract.civil_key(2025, 1, 2, 3, 4, 5)
    db.execute("INSERT INTO asset_video_metadata VALUES (1,'aaa','READY','VIDEO_CONTAINER',?,?,0)",
               ("2025-01-02T03:04:05Z", old))
    value = calculate_batch(db, [1], offset_minutes=0)[1]
    assert (value.source, value.sort_key) == ("CAPTURE", old)
    db.execute("INSERT INTO metadata VALUES ('video_beijing_time_rules_version','1')")
    assert calculate_batch(db, [1], offset_minutes=0)[1].source == "FILE_MTIME"
