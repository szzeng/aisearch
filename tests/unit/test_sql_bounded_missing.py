import sqlite3

import pytest

from photo_search.catalog.store import reconcile_missing_detail


def make_db():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("CREATE TABLE scan_runs(scan_id INTEGER, source_id INTEGER);"
                     "CREATE TABLE file_locations(asset_id INTEGER, source_id INTEGER, "
                     "availability TEXT, last_seen_scan_id INTEGER);"
                     "INSERT INTO scan_runs VALUES(7,1);")
    return db


@pytest.mark.parametrize("n,limit", [(0, 4096), (4096, 4096), (4100, 4096), (4, 0)])
def test_missing_sample_is_bounded_and_count_includes_null_assets(n, limit):
    db = make_db()
    db.executemany("INSERT INTO file_locations VALUES (?,1,'PRESENT',NULL)", ((i,) for i in range(n)))
    db.execute("INSERT INTO file_locations VALUES(NULL,1,'PRESENT',NULL)")
    db.execute("INSERT INTO file_locations VALUES(99,1,'PRESENT',7)")
    result = reconcile_missing_detail(db, source_id=1, scan_id=7, sample_limit=limit)
    assert result == {"count": n + 1, "asset_ids": list(range(min(n, limit))), "truncated": n > limit}
    db.rollback()
    assert db.execute("SELECT count(*) FROM file_locations").fetchone()[0] == 0


def test_update_failure_rolls_back_without_losing_outer_transaction():
    db = make_db()
    db.execute("CREATE TRIGGER fail_missing BEFORE UPDATE ON file_locations BEGIN SELECT RAISE(ABORT,'failure'); END")
    db.execute("INSERT INTO file_locations VALUES(1,1,'PRESENT',NULL)")
    with pytest.raises(sqlite3.IntegrityError):
        reconcile_missing_detail(db, source_id=1, scan_id=7)
    assert db.in_transaction
    assert db.execute("SELECT availability FROM file_locations").fetchone()[0] == "PRESENT"


def test_standalone_autocommit_and_concurrent_writer_are_safe(tmp_path):
    path = tmp_path / "test.db"
    db = sqlite3.connect(path, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript("CREATE TABLE scan_runs(scan_id INTEGER,source_id INTEGER);"
                     "CREATE TABLE file_locations(asset_id INTEGER,source_id INTEGER,"
                     "availability TEXT,last_seen_scan_id INTEGER);"
                     "INSERT INTO scan_runs VALUES(7,1);"
                     "INSERT INTO file_locations VALUES(1,1,'PRESENT',NULL);")
    other = sqlite3.connect(path, isolation_level=None, timeout=0)
    attempts = []

    def on_sql(statement):
        if statement.startswith("SELECT COUNT(*) FROM file_locations"):
            try:
                other.execute("INSERT INTO file_locations VALUES(2,1,'PRESENT',NULL)")
            except sqlite3.OperationalError:
                attempts.append("locked")

    db.set_trace_callback(on_sql)
    assert reconcile_missing_detail(db, source_id=1, scan_id=7)["count"] == 1
    assert attempts == ["locked"]
    assert not db.in_transaction
    assert other.execute("SELECT availability FROM file_locations").fetchone()[0] == "MISSING"
    other.close()
    db.close()
