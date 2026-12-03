from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from photo_search.catalog.errors import CatalogError
from photo_search.catalog.migrate import _apply_migration, inspect_database, migrate_database
from photo_search.map_engine_preferences import read
from photo_search.map_provider_config import MapProviderConfigError


def test_cli_init_then_preferences_keep_new_identity(tmp_path):
    root = tmp_path / "cli-new"
    result = subprocess.run([sys.executable, "-m", "photo_search", "catalog", "init", "--data-root", str(root)],
                            env=os.environ.copy(), capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert read(root)["engine"] == "maplibre"


def test_frozen_old_catalog_upgrade_keeps_data_and_baidu(tmp_path):
    root = tmp_path / "old"
    db = root / "catalog" / "catalog.db"
    db.parent.mkdir(parents=True)
    migration = Path(__file__).resolve().parents[2] / "src/photo_search/catalog/migrations/0001_initial.sql"
    historical = migration.read_text(encoding="utf-8")
    assert hashlib.sha256(historical.encode("utf-8")).hexdigest() == "4010535c214275bebdd5c7b82e975f15a2c858c6dc36b3b7bfdb2b04eeb86c10"
    with sqlite3.connect(db) as conn:
        conn.executescript(historical)
        conn.execute("INSERT INTO metadata(key,value) VALUES('schema_version','1')")
        conn.execute("INSERT INTO metadata(key,value) VALUES('legacy_sentinel','preserved')")
    assert read(root)["engine"] == "baidu"
    migrate_database(db, data_root=root)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT value FROM metadata WHERE key='legacy_sentinel'").fetchone()[0] == "preserved"
        assert conn.execute("SELECT value FROM metadata WHERE key='catalog_bootstrap_generation'").fetchone() is None
    assert read(root)["engine"] == "baidu"


def test_first_transaction_failure_rolls_back_marker_and_retries(tmp_path):
    root = tmp_path / "fail"
    db = root / "catalog" / "catalog.db"
    db.parent.mkdir(parents=True)
    script = tmp_path / "broken.sql"
    script.write_text(
        "CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);"
        "CREATE TRIGGER reject_bootstrap BEFORE INSERT ON metadata "
        "WHEN NEW.key = 'catalog_bootstrap_generation' "
        "BEGIN SELECT RAISE(ABORT, 'probe'); END;",
        encoding="utf-8",
    )
    with sqlite3.connect(db, isolation_level=None) as conn:
        with pytest.raises(CatalogError, match="probe"):
            _apply_migration(conn, 1, script)
        assert conn.execute("SELECT name FROM sqlite_master WHERE name='metadata'").fetchone() is None
    assert inspect_database(db) == 0
    migrate_database(db, data_root=root)
    assert read(root)["engine"] == "maplibre"


def test_unreadable_catalog_is_not_guessed(tmp_path):
    path = tmp_path / "catalog" / "catalog.db"
    path.parent.mkdir()
    path.write_bytes(b"not-a-database")
    with pytest.raises(MapProviderConfigError):
        read(tmp_path)
