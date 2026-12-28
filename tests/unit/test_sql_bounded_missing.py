import sqlite3

import pytest

from photo_search.catalog.store import reconcile_missing_detail


def make_db():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT);"
                     "CREATE TABLE scan_runs(scan_id INTEGER, source_id INTEGER);"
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
    db.executescript("CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT);"
                     "CREATE TABLE scan_runs(scan_id INTEGER,source_id INTEGER);"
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


def test_count_mismatch_rolls_back_all_updates_and_preserves_outer_work():
    db = make_db()
    db.executemany("INSERT INTO file_locations VALUES(?,1,'PRESENT',NULL)", [(1,), (2,)])
    db.execute("CREATE TRIGGER ignore_one BEFORE UPDATE ON file_locations "
               "WHEN OLD.asset_id=2 BEGIN SELECT RAISE(IGNORE); END")
    with pytest.raises(RuntimeError, match="count changed"):
        reconcile_missing_detail(db, source_id=1, scan_id=7)
    assert db.in_transaction
    assert [row[0] for row in db.execute("SELECT availability FROM file_locations ORDER BY asset_id")] == [
        "PRESENT", "PRESENT"
    ]
    db.execute("DROP TRIGGER ignore_one")
    assert reconcile_missing_detail(db, source_id=1, scan_id=7)["count"] == 2
    db.commit()
    assert db.execute("SELECT count(*) FROM file_locations WHERE availability='MISSING'").fetchone()[0] == 2


def test_deferred_snapshot_conflict_fails_without_partial_reconciliation(tmp_path):
    path = tmp_path / "snapshot.db"
    db = sqlite3.connect(path, isolation_level=None, timeout=0)
    db.row_factory = sqlite3.Row
    db.executescript("PRAGMA journal_mode=WAL; CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT);"
                     "CREATE TABLE scan_runs(scan_id INTEGER,source_id INTEGER);"
                     "CREATE TABLE file_locations(asset_id INTEGER,source_id INTEGER,"
                     "availability TEXT,last_seen_scan_id INTEGER);"
                     "INSERT INTO scan_runs VALUES(7,1);"
                     "INSERT INTO file_locations VALUES(1,1,'PRESENT',NULL);")
    other = sqlite3.connect(path, isolation_level=None, timeout=0)
    db.execute("BEGIN")
    db.execute("SELECT * FROM file_locations").fetchall()
    other.execute("INSERT INTO file_locations VALUES(2,1,'PRESENT',NULL)")
    with pytest.raises(sqlite3.OperationalError):
        reconcile_missing_detail(db, source_id=1, scan_id=7)
    db.rollback()
    assert other.execute("SELECT count(*) FROM file_locations WHERE availability='MISSING'").fetchone()[0] == 0
    assert reconcile_missing_detail(db, source_id=1, scan_id=7)["count"] == 2
    assert other.execute("SELECT count(*) FROM file_locations WHERE availability='MISSING'").fetchone()[0] == 2
    other.close()
    db.close()


def test_autocommit_failure_cleans_up_transaction_and_preserves_error():
    db = make_db()
    db.isolation_level = None
    db.executescript("PRAGMA foreign_keys=ON;"
                     "CREATE TABLE parent(id INTEGER PRIMARY KEY);"
                     "CREATE TABLE child(id INTEGER REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED);"
                     "INSERT INTO file_locations VALUES(1,1,'PRESENT',NULL);"
                     "CREATE TRIGGER bad_commit AFTER UPDATE ON file_locations "
                     "BEGIN INSERT INTO child VALUES(99); END;")
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        reconcile_missing_detail(db, source_id=1, scan_id=7)
    assert not db.in_transaction
    assert db.execute("SELECT availability FROM file_locations").fetchone()[0] == "PRESENT"
    db.execute("DROP TRIGGER bad_commit")
    assert reconcile_missing_detail(db, source_id=1, scan_id=7)["count"] == 1


def test_sqlite_rollback_trigger_preserves_original_error():
    db = make_db()
    db.execute("INSERT INTO file_locations VALUES(1,1,'PRESENT',NULL)")
    db.execute("CREATE TRIGGER rollback_all BEFORE UPDATE ON file_locations "
               "BEGIN SELECT RAISE(ROLLBACK,'original failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="original failure"):
        reconcile_missing_detail(db, source_id=1, scan_id=7)
    assert not db.in_transaction


def test_savepoint_creation_failure_releases_standalone_transaction():
    db = make_db()
    db.isolation_level = None

    def deny_savepoint(action, _one, _two, _db, _trigger):
        return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_SAVEPOINT else sqlite3.SQLITE_OK

    db.set_authorizer(deny_savepoint)
    with pytest.raises(sqlite3.DatabaseError):
        reconcile_missing_detail(db, source_id=1, scan_id=7)
    assert not db.in_transaction
    db.set_authorizer(None)
    assert reconcile_missing_detail(db, source_id=1, scan_id=7)["count"] == 0


def test_python_autocommit_mode_commits_and_cleans_up():
    db = sqlite3.connect(":memory:", autocommit=True)
    db.row_factory = sqlite3.Row
    db.executescript("CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT);"
                     "CREATE TABLE scan_runs(scan_id INTEGER,source_id INTEGER);"
                     "CREATE TABLE file_locations(asset_id INTEGER,source_id INTEGER,"
                     "availability TEXT,last_seen_scan_id INTEGER);"
                     "INSERT INTO scan_runs VALUES(7,1);"
                     "INSERT INTO file_locations VALUES(1,1,'PRESENT',NULL);")
    assert reconcile_missing_detail(db, source_id=1, scan_id=7)["count"] == 1
    assert not db.in_transaction
    assert db.execute("SELECT availability FROM file_locations").fetchone()[0] == "MISSING"
