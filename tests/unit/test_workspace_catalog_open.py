"""A registered catalog must not silently become an empty new library."""

import sqlite3

import pytest

from photo_search.catalog.db import Catalog
from photo_search.catalog.errors import CatalogError
from photo_search.catalog.migrate import migrate_database


def test_registered_catalog_missing_does_not_create_directories(tmp_path):
    root = tmp_path / "offline"
    with pytest.raises(CatalogError, match="refusing to create"):
        Catalog.open(data_root=root, create=False)
    assert not root.exists()


def test_registered_empty_database_is_not_initialized(tmp_path):
    path = tmp_path / "catalog.db"
    sqlite3.connect(path).close()
    with pytest.raises(CatalogError, match="refusing to create"):
        migrate_database(path, data_root=tmp_path, create=False)
    assert path.stat().st_size == 0


def test_registered_catalog_reopens_without_creating(tmp_path):
    with Catalog.open(data_root=tmp_path) as original:
        path = original.db_path
        version = original.schema_version
    with Catalog.open(data_root=tmp_path, create=False) as reopened:
        assert reopened.db_path == path
        assert reopened.schema_version == version


def test_registered_catalog_removed_after_preflight_does_not_reappear(tmp_path, monkeypatch):
    with Catalog.open(data_root=tmp_path) as original:
        path = original.db_path
    from photo_search.catalog import db

    original_migrate = db.migrate_database

    def remove_after_preflight(*args, **kwargs):
        result = original_migrate(*args, **kwargs)
        path.unlink()
        return result

    monkeypatch.setattr(db, "migrate_database", remove_after_preflight)
    with pytest.raises(CatalogError):
        Catalog.open(data_root=tmp_path, create=False)
    assert not path.exists()


def test_registered_catalog_replaced_after_preflight_is_not_opened(tmp_path, monkeypatch):
    with Catalog.open(data_root=tmp_path) as original:
        path = original.db_path
    replacement = tmp_path / "replacement.db"
    sqlite3.connect(replacement).close()
    from photo_search.catalog import db

    original_migrate = db.migrate_database

    def replace_after_preflight(*args, **kwargs):
        result = original_migrate(*args, **kwargs)
        replacement.replace(path)
        return result

    monkeypatch.setattr(db, "migrate_database", replace_after_preflight)
    with pytest.raises(CatalogError):
        Catalog.open(data_root=tmp_path, create=False)
    assert path.stat().st_size == 0


def test_replacement_before_migration_is_rejected(tmp_path, monkeypatch):
    with Catalog.open(data_root=tmp_path) as original:
        path = original.db_path
    replacement_root = tmp_path / "other"
    with Catalog.open(data_root=replacement_root) as other:
        replacement = other.db_path
    from photo_search.catalog import db

    original_migrate = db.migrate_database

    def replace_before_migration(*args, **kwargs):
        replacement.replace(path)
        return original_migrate(*args, **kwargs)

    monkeypatch.setattr(db, "migrate_database", replace_before_migration)
    with pytest.raises(CatalogError, match="identity changed"):
        Catalog.open(data_root=tmp_path, create=False)
    assert not (tmp_path / "backups").exists()


def test_replacement_during_space_check_is_not_backed_up(tmp_path, monkeypatch):
    with Catalog.open(data_root=tmp_path) as original:
        path = original.db_path
        current = original.schema_version
    with Catalog.open(data_root=tmp_path / "other") as other:
        replacement = other.db_path
    from photo_search.catalog import migrate

    monkeypatch.setattr(migrate, "_supported_version", lambda: current + 1)

    def replace_during_check(_path):
        replacement.replace(path)
        return type("DiskUsage", (), {"free": 2**50})()

    with pytest.raises(CatalogError, match="identity changed"):
        migrate.migrate_database(path, data_root=tmp_path, create=False, disk_usage=replace_during_check)
    assert not (tmp_path / "backups").exists()


def test_registered_old_catalog_upgrades_with_verified_backup(tmp_path):
    from photo_search.catalog import schema

    path = tmp_path / "catalog" / "catalog.db"
    path.parent.mkdir()
    old_version = schema.SUPPORTED_SCHEMA_VERSION - 1
    with sqlite3.connect(path) as connection:
        for number, script in schema.migration_files():
            if number > old_version:
                break
            connection.executescript(script.read_text(encoding="utf-8"))
        connection.execute("INSERT INTO metadata(key,value) VALUES(?,?)",
                           (schema.SCHEMA_VERSION_KEY, str(old_version)))
        connection.execute("INSERT INTO metadata(key,value) VALUES('workspace_fixture','preserved')")
    result = migrate_database(path, data_root=tmp_path, create=False)
    assert result.previous_version == old_version
    assert result.backup_path is not None
    with sqlite3.connect(result.backup_path) as backup:
        assert backup.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()[0] == str(old_version)
        assert backup.execute("SELECT value FROM metadata WHERE key='workspace_fixture'").fetchone()[0] == "preserved"
    with Catalog.open(data_root=tmp_path, create=False) as opened:
        assert opened.schema_version == schema.SUPPORTED_SCHEMA_VERSION
        assert opened.read_one("SELECT value FROM metadata WHERE key='workspace_fixture'")[0] == "preserved"
