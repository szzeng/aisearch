"""Schema 58 upgrade against a catalog created by 40aa36ab before this migration."""

from __future__ import annotations

import gzip
import shutil
from pathlib import Path

import pytest

from photo_search.catalog import schema
from photo_search.catalog.db import Catalog
from photo_search.catalog.errors import MIGRATION_FAILED, SCHEMA_TOO_NEW, CatalogError
from photo_search.catalog.migrate import inspect_database, migrate_database
from photo_search.catalog.sqlite_io import open_readonly

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "schema57_auto_tags_40aa36ab.db.gz"


def _old_catalog(tmp_path):
    root = tmp_path / "data"
    db = root / "catalog" / "catalog.db"
    db.parent.mkdir(parents=True)
    db.write_bytes(gzip.decompress(FIXTURE.read_bytes()))
    return db, root


def _check(path, version):
    assert inspect_database(path) == version
    conn = open_readonly(path)
    try:
        schema.verify_schema(conn, version)
        assert conn.execute("SELECT enabled FROM tag_incremental_state").fetchone()[0] == 1
        assert tuple(
            conn.execute("SELECT tag_id,kind,name FROM tags WHERE kind='PERSONAL'").fetchone()
        ) == (66, "PERSONAL", "美女")
        assert [
            tuple(r)
            for r in conn.execute(
                "SELECT asset_id,tag_id,source,decision,batch_id FROM asset_tags ORDER BY tag_id,source"
            )
        ] == [
            (1, 1, "MACHINE", "INCLUDE", "b"),
            (1, 1, "USER", "EXCLUDE", None),
            (1, 66, "USER", "INCLUDE", None),
        ]
        assert tuple(
            conn.execute("SELECT system_key,name FROM tags WHERE tag_id=1").fetchone()
        ) == ("T030", "山景")
        assert tuple(
            conn.execute(
                "SELECT published_batch_id,enabled FROM tag_rules WHERE tag_id=1"
            ).fetchone()
        ) == ("b", 1)
        assert (
            conn.execute(
                "SELECT rule_json FROM photo_smart_collections WHERE smart_id=1"
            ).fetchone()[0]
            == "{}"
        )
        assert conn.execute("SELECT count(*) FROM tag_incremental_queue").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM tags WHERE system_key='T161'").fetchone()[0] == (
            1 if version >= 58 else 0
        )
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        conn.close()


def test_new_catalog_has_t161_and_reopens(tmp_path):
    root = tmp_path / "new"
    with Catalog.open(data_root=root) as catalog:
        assert tuple(
            catalog.read_one("SELECT kind,name,category FROM tags WHERE system_key='T161'")
        ) == ("SYSTEM", "美女", "人物")
        assert catalog.read_one("SELECT enabled FROM tag_incremental_state")[0] == 0
        assert catalog.read_one("SELECT count(*) FROM tag_rules")[0] == 0
    with Catalog.open(data_root=root) as catalog:
        assert catalog.schema_version == schema.SUPPORTED_SCHEMA_VERSION
        assert catalog.read_one("SELECT count(*) FROM tags WHERE kind='SYSTEM'")[0] == 66


def test_0058_upgrade_preserves_old_data_and_rolls_back(tmp_path, monkeypatch):
    db, root = _old_catalog(tmp_path)
    _check(db, 57)
    broken = tmp_path / "broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    with (broken / "0058_auto_tags_t161.sql").open("a", encoding="utf-8") as script:
        script.write("\nSELECT injected_failure_after_0058;\n")
    with monkeypatch.context() as failure:
        failure.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as exc:
            migrate_database(db, data_root=root)
        assert exc.value.code == MIGRATION_FAILED
    _check(db, 57)
    result = migrate_database(db, data_root=root)
    assert result.applied == (58, 59)
    assert result.backup_path is not None
    _check(result.backup_path, 57)
    _check(db, schema.SUPPORTED_SCHEMA_VERSION)
    with Catalog.open(data_root=root) as catalog:
        assert catalog.schema_version == schema.SUPPORTED_SCHEMA_VERSION
    with monkeypatch.context() as previous:
        previous.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 57)
        old = tmp_path / "migrations57"
        old.mkdir()
        for path in schema.MIGRATIONS_DIR.glob("*.sql"):
            if int(path.name[:4]) <= 57:
                shutil.copyfile(path, old / path.name)
        previous.setattr(schema, "MIGRATIONS_DIR", old)
        with pytest.raises(CatalogError) as exc:
            migrate_database(db, data_root=root)
        assert exc.value.code == SCHEMA_TOO_NEW
    _check(db, schema.SUPPORTED_SCHEMA_VERSION)
