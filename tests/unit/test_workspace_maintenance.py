"""Offline maintenance reuses only the selected workspace's live lease."""

import pytest

from photo_search.catalog.db import Catalog
from photo_search.runtime.data_root_lease import DataRootLeaseBusy, acquire_data_root_lease
from photo_search.storage_ui import execute_pending_maintenance, queue_maintenance
from photo_search.workspaces import WorkspaceRegistry, WorkspaceRegistryError


@pytest.fixture(autouse=True)
def project_fixture_install(tmp_path, monkeypatch):
    from photo_search import workspaces

    monkeypatch.setattr(workspaces, "_application_root", lambda: tmp_path / "install")


def _catalog(root):
    with Catalog.open(data_root=root):
        pass


def test_maintenance_keeps_selected_lease_held(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    _catalog(root)
    monkeypatch.setattr("photo_search.storage_ui.MAINTENANCE_REVIEWED", True)
    queued = queue_maintenance(root, "clean:artifacts", confirmed=True)
    with acquire_data_root_lease(root) as lease:
        result = execute_pending_maintenance(root, borrowed_lease=lease)
        assert result["request_id"] == queued["request_id"]
        assert result["status"] == "ok"
        assert lease.is_live_for(root)
        try:
            acquire_data_root_lease(root)
        except DataRootLeaseBusy:
            pass
        else:
            raise AssertionError("maintenance released the selected workspace lease")


def test_wrong_or_closed_lease_does_not_consume_request(tmp_path, monkeypatch):
    root, other = tmp_path / "workspace", tmp_path / "other"
    _catalog(root)
    _catalog(other)
    monkeypatch.setattr("photo_search.storage_ui.MAINTENANCE_REVIEWED", True)
    queued = queue_maintenance(root, "clean:artifacts", confirmed=True)
    with acquire_data_root_lease(other) as wrong:
        assert execute_pending_maintenance(root, borrowed_lease=wrong)["code"] == "DATA_ROOT_BUSY"
    assert execute_pending_maintenance(root, borrowed_lease=wrong)["code"] == "DATA_ROOT_BUSY"
    with acquire_data_root_lease(root) as right:
        assert execute_pending_maintenance(root, borrowed_lease=right)["request_id"] == queued["request_id"]


def test_activation_runs_maintenance_before_opening_business_resources(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    _catalog(root)
    monkeypatch.setattr("photo_search.storage_ui.MAINTENANCE_REVIEWED", True)
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(root, "old")
    request = queue_maintenance(root, "clean:artifacts", confirmed=True)
    with registry.activate(record.workspace_id) as activation:
        assert activation.run_startup_maintenance()["request_id"] == request["request_id"]
        with activation.open_catalog() as catalog:
            assert catalog.read_one("SELECT count(*) FROM assets")[0] == 0
        with pytest.raises(WorkspaceRegistryError, match="no longer available"):
            activation.run_startup_maintenance()


def test_activation_refuses_maintenance_after_business_started(tmp_path):
    root = tmp_path / "workspace"
    _catalog(root)
    registry = WorkspaceRegistry(tmp_path / "global")
    record = registry.register_existing(root, "old")
    with registry.activate(record.workspace_id) as activation:
        activation.open_catalog()
        with pytest.raises(WorkspaceRegistryError, match="no longer available"):
            activation.run_startup_maintenance()
