import json
import os
import sqlite3
import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from photo_search.catalog.db import Catalog
from photo_search.catalog.errors import CatalogError
from photo_search.runtime.data_root_lease import DataRootLeaseBusy, acquire_data_root_lease
from photo_search.workspaces import WorkspaceRegistry, WorkspaceRegistryError, validate_workspace


def _library(root):
    with Catalog.open(data_root=root):
        pass


@pytest.fixture(autouse=True)
def project_fixture_install(tmp_path, monkeypatch):
    from photo_search import workspaces

    monkeypatch.setattr(workspaces, "_application_root", lambda: tmp_path / "install")


@pytest.fixture
def isolated_install(tmp_path, monkeypatch):
    from photo_search import workspaces

    monkeypatch.setattr(workspaces, "_application_root", lambda: tmp_path / "install")


def test_register_existing_in_place_and_reopen(tmp_path):
    root = tmp_path / "old"
    _library(root)
    catalog = root / "catalog" / "catalog.db"
    before = catalog.stat()
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(root, "原图库")
    after = catalog.stat()
    assert (before.st_ino, before.st_size, before.st_mtime_ns) == (
        after.st_ino, after.st_size, after.st_mtime_ns
    )
    assert record.catalog_path == catalog
    assert registry.read() == (record,)
    validate_workspace(record)
    assert registry.mark_opened(record.workspace_id).last_opened_at is not None


def test_missing_catalog_cannot_be_registered(tmp_path):
    root = tmp_path / "missing"
    root.mkdir()
    registry = WorkspaceRegistry(tmp_path / "global")
    with pytest.raises(WorkspaceRegistryError):
        registry.register_existing(root, "missing")
    assert not (root / "catalog").exists()
    assert registry.read() == ()


def test_duplicate_and_nested_roots_are_rejected(tmp_path):
    root = tmp_path / "first"
    _library(root)
    nested = root / "nested"
    _library(nested)
    registry = WorkspaceRegistry(tmp_path / "global")
    registry.register_existing(root, "first")
    with pytest.raises(WorkspaceRegistryError):
        registry.register_existing(root, "duplicate")
    with pytest.raises(WorkspaceRegistryError):
        registry.register_existing(nested, "nested")
    assert len(registry.read()) == 1


def test_unregister_never_deletes_library_data(tmp_path):
    root = tmp_path / "first"
    _library(root)
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(root, "first")
    before = record.catalog_path.stat()
    registry.unregister(record.workspace_id)
    assert registry.read() == ()
    after = record.catalog_path.stat()
    assert (before.st_ino, before.st_size, before.st_mtime_ns) == (
        after.st_ino, after.st_size, after.st_mtime_ns
    )
    registry.register_existing(root, "first")


def test_corrupt_registry_is_not_replaced(tmp_path):
    root = tmp_path / "old"
    _library(root)
    registry = WorkspaceRegistry(tmp_path / "global")
    registry.root.mkdir(parents=True)
    registry.path.write_text("{bad", encoding="utf-8")
    with pytest.raises(WorkspaceRegistryError):
        registry.register_existing(root, "old")
    assert registry.path.read_text(encoding="utf-8") == "{bad"


def test_deleted_single_entry_registry_is_not_treated_as_new_install(tmp_path):
    root = tmp_path / "old"
    _library(root)
    registry = WorkspaceRegistry(tmp_path / "global")
    registry.register_existing(root, "old")
    registry.path.unlink()
    with pytest.raises(WorkspaceRegistryError, match="recovery is required"):
        registry.read()


def test_explicit_registry_recovery_preserves_corrupted_file(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    _library(first)
    _library(second)
    registry = WorkspaceRegistry(tmp_path / "global")
    old = registry.register_existing(first, "first")
    registry.register_existing(second, "second")
    registry.path.write_text("{damaged", encoding="utf-8")
    registry.recover_previous()
    assert registry.read() == (old,)
    damaged = list(registry.root.glob("registry-damaged-*.json"))
    assert len(damaged) == 1
    assert damaged[0].read_text(encoding="utf-8") == "{damaged"


def test_first_registry_publication_failure_is_recoverable(tmp_path, monkeypatch):
    root = tmp_path / "old"
    _library(root)
    registry = WorkspaceRegistry(tmp_path / "global")
    real_replace = os.replace

    def fail_publish(source, target):
        if Path(target) == registry.path:
            raise OSError("synthetic interrupted publication")
        return real_replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_publish)
        with pytest.raises(OSError, match="interrupted"):
            registry.register_existing(root, "old")
    with pytest.raises(WorkspaceRegistryError, match="recovery is required"):
        registry.read()
    registry.recover_previous()
    assert registry.read()[0].catalog_path == root / "catalog" / "catalog.db"


def test_first_registry_marker_publication_failure_is_retryable(tmp_path, monkeypatch):
    root = tmp_path / "old"
    _library(root)
    registry = WorkspaceRegistry(tmp_path / "global")
    real_replace = os.replace

    def fail_marker(source, target):
        if Path(target) == registry.root / "registry.initialized":
            raise OSError("synthetic marker failure")
        return real_replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_marker)
        with pytest.raises(OSError, match="marker failure"):
            registry.register_existing(root, "old")
    assert not registry.path.exists()
    assert not (registry.root / "registry.initialized").exists()
    assert registry.read() == ()
    assert registry.register_existing(root, "old").catalog_path.is_file()


def test_registry_rejects_duplicate_ids(tmp_path):
    registry = WorkspaceRegistry(tmp_path)
    registry.root.mkdir(parents=True)
    row = {"workspace_id": "a" * 32, "display_name": "x", "data_root": str(tmp_path),
           "created_at": "now", "last_opened_at": None,
           "root_identity": [1, 1], "catalog_identity": [1, 2]}
    registry.path.write_text(json.dumps({"version": 1, "workspaces": [row, row]}), encoding="utf-8")
    with pytest.raises(WorkspaceRegistryError):
        registry.read()


def test_hardlinked_catalogs_are_not_registered_twice(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    _library(first)
    registry = WorkspaceRegistry(tmp_path / "global")
    registry.register_existing(first, "first")
    (second / "catalog").mkdir(parents=True)
    os.link(first / "catalog" / "catalog.db", second / "catalog" / "catalog.db")
    with pytest.raises(WorkspaceRegistryError):
        registry.register_existing(second, "second")


def test_registry_updates_refuse_a_busy_writer(tmp_path):
    root = tmp_path / "old"
    _library(root)
    registry = WorkspaceRegistry(tmp_path / "global")
    with acquire_data_root_lease(registry.root):
        with pytest.raises(DataRootLeaseBusy):
            registry.register_existing(root, "old")
    assert registry.read() == ()


def test_register_refuses_install_directory(tmp_path, monkeypatch):
    from photo_search import workspaces

    install = tmp_path / "installation"
    root = install / "data"
    _library(root)
    monkeypatch.setattr(workspaces, "_application_root", lambda: install)
    registry = WorkspaceRegistry(tmp_path / "global")
    with pytest.raises(WorkspaceRegistryError, match="application or registry"):
        registry.register_existing(root, "unsafe")
    assert registry.read() == ()


def test_registry_rejects_linked_control_directory(tmp_path, monkeypatch):
    registry = WorkspaceRegistry(tmp_path / "global")
    original = Path.is_junction
    monkeypatch.setattr(Path, "is_junction", lambda self: self == registry.root or original(self))
    with pytest.raises(WorkspaceRegistryError, match="control path is a link"):
        registry.read()


def test_registered_catalog_replacement_is_rejected(tmp_path):
    root = tmp_path / "old"
    other = tmp_path / "other"
    _library(root)
    _library(other)
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(root, "old")
    (other / "catalog" / "catalog.db").replace(record.catalog_path)
    with pytest.raises(WorkspaceRegistryError, match="identity changed"):
        validate_workspace(registry.read()[0])


def test_activation_excludes_other_workspaces_and_releases_on_exit(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    _library(first)
    _library(second)
    registry = WorkspaceRegistry(tmp_path / "global")
    a = registry.register_existing(first, "A")
    b = registry.register_existing(second, "B")
    with registry.activate(a.workspace_id) as active:
        assert active.record == a
        with pytest.raises(DataRootLeaseBusy):
            registry.activate(b.workspace_id)
        with pytest.raises(DataRootLeaseBusy):
            acquire_data_root_lease(first)
    with registry.activate(b.workspace_id) as active:
        assert active.record == b


def test_activation_blocks_a_second_process(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    _library(first)
    _library(second)
    registry = WorkspaceRegistry(tmp_path / "global")
    a = registry.register_existing(first, "A")
    b = registry.register_existing(second, "B")
    command = (
        "import sys; from photo_search.workspaces import WorkspaceRegistry; "
        "from photo_search.runtime.data_root_lease import DataRootLeaseBusy; "
        "r=WorkspaceRegistry(sys.argv[1]); "
        "\ntry:\n r.activate(sys.argv[2])\nexcept DataRootLeaseBusy:\n sys.exit(7)\n"
    )
    with registry.activate(a.workspace_id):
        result = subprocess.run(
            [sys.executable, "-c", command, str(tmp_path / "global"), b.workspace_id],
            capture_output=True, text=True, timeout=30,
        )
    assert result.returncode == 7, result.stderr


def test_catalog_cli_refuses_open_library(tmp_path):
    root = tmp_path / "first"
    _library(root)
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(root, "A")
    with registry.activate(record.workspace_id):
        result = subprocess.run(
            [sys.executable, "-m", "photo_search", "catalog", "status", "--data-root", str(root), "--json"],
            capture_output=True, text=True, timeout=30,
        )
    assert result.returncode == 1
    assert "DATA_ROOT_BUSY" in result.stdout


def test_activation_fails_closed_after_catalog_replacement(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    _library(first)
    _library(second)
    registry = WorkspaceRegistry(tmp_path / "global")
    a = registry.register_existing(first, "A")
    (second / "catalog" / "catalog.db").replace(a.catalog_path)
    with pytest.raises(WorkspaceRegistryError, match="identity changed"):
        registry.activate(a.workspace_id)
    with acquire_data_root_lease(registry.root / "active-instance"):
        pass


def test_replacement_after_activation_cannot_be_opened(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    _library(first)
    _library(second)
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(first, "A")
    with registry.activate(record.workspace_id) as activation:
        (second / "catalog" / "catalog.db").replace(record.catalog_path)
        with pytest.raises(WorkspaceRegistryError, match="identity changed"):
            activation.open_catalog()


def test_activation_closes_catalog_and_refuses_reopen(tmp_path):
    first = tmp_path / "first"
    _library(first)
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(first, "A")
    active = registry.activate(record.workspace_id)
    catalog = active.open_catalog()
    active.close()
    with pytest.raises(WorkspaceRegistryError, match="closed"):
        active.open_catalog()
    with pytest.raises(sqlite3.ProgrammingError):
        catalog.connection.execute("SELECT 1")


def test_activation_owns_business_service(tmp_path):
    first = tmp_path / "first"
    _library(first)
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(first, "A")
    active = registry.activate(record.workspace_id)
    service = active.open_service()
    assert service.catalog.read_one("SELECT count(*) FROM assets")[0] == 0
    active.close()
    with pytest.raises(sqlite3.ProgrammingError):
        service.catalog.connection.execute("SELECT 1")


def test_closed_short_lived_catalogs_are_not_retained(tmp_path):
    root = tmp_path / "first"
    _library(root)
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(root, "A")
    with registry.activate(record.workspace_id) as active:
        for _ in range(10):
            with active.open_catalog():
                pass
        assert not active._resources


def test_active_library_refuses_sources_overlapping_another_workspace(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    _library(first)
    _library(second)
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(first, "A")
    registry.register_existing(second, "B")
    with registry.activate(record.workspace_id) as active:
        service = active.open_service()
        with pytest.raises(CatalogError, match="overlaps a workspace"):
            service.register_source(display_name="unsafe", root_path=second / "previews")
        shared = tmp_path / "photos"
        shared.mkdir()
        assert service.register_source(display_name="photos", root_path=shared)["display_name"] == "photos"


def test_existing_source_is_rechecked_before_scan(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    _library(first)
    _library(second)
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(first, "A")
    registry.register_existing(second, "B")
    with Catalog.open(data_root=first) as catalog:
        with catalog.write() as connection:
            cursor = connection.execute(
                "INSERT INTO source_roots(display_name,root_path,status) VALUES(?,?,?)",
                ("old mapping", str(second), "OFFLINE"),
            )
            source_id = cursor.lastrowid
    with registry.activate(record.workspace_id) as active:
        service = active.open_service()
        with pytest.raises(CatalogError, match="overlaps a workspace"):
            service.start_scan(source_id)


def test_register_existing_refuses_other_library_source_overlap(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    _library(first)
    _library(second)
    with Catalog.open(data_root=first) as catalog:
        with catalog.write() as connection:
            connection.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES(?,?,?)",
                               ("old mapping", str(second), "OFFLINE"))
    registry = WorkspaceRegistry(tmp_path / "global")
    registry.register_existing(first, "A")
    with pytest.raises(WorkspaceRegistryError, match="source overlaps"):
        registry.register_existing(second, "B")
    assert len(registry.read()) == 1


def test_activation_identity_cannot_be_reassigned(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    _library(first)
    _library(second)
    registry = WorkspaceRegistry(tmp_path / "global")
    a = registry.register_existing(first, "A")
    b = registry.register_existing(second, "B")
    with registry.activate(a.workspace_id) as active:
        with pytest.raises(FrozenInstanceError):
            active.record = b


def test_shutdown_failure_keeps_lock_and_refuses_new_resources(tmp_path):
    first = tmp_path / "first"
    _library(first)
    registry = WorkspaceRegistry(tmp_path / "global")
    a = registry.register_existing(first, "A")
    active = registry.activate(a.workspace_id)

    class Resource:
        failed = False

        def close(self):
            if not self.failed:
                self.failed = True
                raise RuntimeError("retry")

    active._resources.append(Resource())
    with pytest.raises(RuntimeError, match="retry"):
        active.close()
    with pytest.raises(WorkspaceRegistryError, match="closed"):
        active.open_catalog()
    with pytest.raises(DataRootLeaseBusy):
        registry.activate(a.workspace_id)
    active.close()


def test_activation_rejects_linked_place_dataset(tmp_path, monkeypatch):
    first = tmp_path / "first"
    _library(first)
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(first, "A")
    linked = first / "places" / "datasets"
    original = Path.is_junction
    monkeypatch.setattr(Path, "is_junction", lambda self: self == linked or original(self))
    with pytest.raises(WorkspaceRegistryError, match="managed path is a link"):
        registry.activate(record.workspace_id)


def test_create_is_empty_and_does_not_touch_existing_library(tmp_path, isolated_install):
    first = tmp_path / "first"
    _library(first)
    old_db = first / "catalog" / "catalog.db"
    before = old_db.stat()
    registry = WorkspaceRegistry(tmp_path / "global")
    registry.register_existing(first, "first")
    record = registry.create(tmp_path / "second", "second")
    with Catalog.open(data_root=record.data_root, create=False) as catalog:
        assert catalog.read_one("SELECT count(*) FROM source_roots")[0] == 0
        assert catalog.read_one("SELECT count(*) FROM assets")[0] == 0
    after = old_db.stat()
    assert (before.st_ino, before.st_size, before.st_mtime_ns) == (
        after.st_ino, after.st_size, after.st_mtime_ns
    )
    assert len(registry.read()) == 2


def test_create_refuses_existing_or_nested_directory(tmp_path, isolated_install):
    first = tmp_path / "first"
    _library(first)
    registry = WorkspaceRegistry(tmp_path / "global")
    registry.register_existing(first, "first")
    with pytest.raises(WorkspaceRegistryError):
        registry.create(first, "existing")
    with pytest.raises(WorkspaceRegistryError):
        registry.create(first / "nested", "nested")
    assert not (first / "nested").exists()


def test_create_refuses_directory_in_an_existing_photo_source(tmp_path, isolated_install):
    first = tmp_path / "first"
    photos = tmp_path / "photos"
    photos.mkdir()
    _library(first)
    with Catalog.open(data_root=first, create=False) as catalog:
        with catalog.write() as connection:
            connection.execute(
                "INSERT INTO source_roots(display_name, root_path, status) VALUES(?, ?, ?)",
                ("photos", str(photos), "ONLINE"),
            )
    registry = WorkspaceRegistry(tmp_path / "global")
    registry.register_existing(first, "first")
    with pytest.raises(WorkspaceRegistryError, match="overlap photo sources"):
        registry.create(photos / "new-library", "unsafe")
    assert not (photos / "new-library").exists()


def test_create_allows_unrelated_offline_source(tmp_path, isolated_install):
    first = tmp_path / "first"
    _library(first)
    with Catalog.open(data_root=first, create=False) as catalog:
        with catalog.write() as connection:
            connection.execute(
                "INSERT INTO source_roots(display_name, root_path, status) VALUES(?, ?, ?)",
                ("offline", str(tmp_path / "offline"), "OFFLINE"),
            )
    registry = WorkspaceRegistry(tmp_path / "global")
    registry.register_existing(first, "first")
    record = registry.create(tmp_path / "new-library", "new")
    assert record.catalog_path.is_file()


def test_rename_offline_workspace_changes_only_registry(tmp_path):
    root = tmp_path / "old"
    _library(root)
    registry = WorkspaceRegistry(tmp_path / "global")
    row = registry.register_existing(root, "old")
    before = row.catalog_path.stat()
    renamed = registry.rename(row.workspace_id, "  新名称  ")
    after = row.catalog_path.stat()
    assert renamed.display_name == "新名称"
    assert (before.st_ino, before.st_size, before.st_mtime_ns) == (after.st_ino, after.st_size, after.st_mtime_ns)
    with pytest.raises(WorkspaceRegistryError):
        registry.rename(row.workspace_id, " ")
    assert registry.read() == (renamed,)
    row.catalog_path.rename(row.catalog_path.with_suffix(".offline"))
    with pytest.raises(WorkspaceRegistryError, match="unavailable"):
        validate_workspace(renamed)
    assert registry.rename(row.workspace_id, "离线图库").display_name == "离线图库"
