import asyncio
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from photo_search.api.settings import ApiSettings
from photo_search.api.workspace_startup import create_workspace_startup
from photo_search.catalog.db import Catalog
from photo_search.workspaces import WorkspaceRegistry


@pytest.fixture(autouse=True)
def project_fixture_install(tmp_path, monkeypatch):
    from photo_search import workspaces

    monkeypatch.setattr(workspaces, "_application_root", lambda: tmp_path / "install")


def test_startup_lists_only_after_authentication_and_does_not_open_catalog(tmp_path):
    root = tmp_path / "old"
    with Catalog.open(data_root=root):
        pass
    registry = WorkspaceRegistry(tmp_path / "global")
    row = registry.register_existing(root, "原图库")
    database = row.catalog_path
    before = database.stat()
    settings = ApiSettings.create(data_root=tmp_path / "global", session_token="test-token")
    app = create_workspace_startup(settings, registry)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/v1/workspaces").status_code == 401
        assert client.get("/api/v1/stats").status_code in (401, 404)
        page = client.get("/")
        assert page.status_code == 200
        assert '/web/styles.css?v=mws-style-1' in page.text
        assert '/web/theme.js?v=mws-style-1' in page.text
        assert client.get("/web/styles.css").status_code == 200
        assert client.get("/web/theme.js").status_code == 200
        assert client.get("/web/index.html").status_code == 404
        assert client.get("/api/v1/session?token=test-token").status_code == 200
        response = client.get("/api/v1/workspaces")
        assert response.status_code == 200
        assert response.json()["workspaces"][0]["id"] == row.workspace_id
    after = database.stat()
    assert (before.st_ino, before.st_size, before.st_mtime_ns) == (
        after.st_ino, after.st_size, after.st_mtime_ns
    )


def test_select_requires_csrf_and_is_single_use(tmp_path):
    root = tmp_path / "old"
    with Catalog.open(data_root=root):
        pass
    registry = WorkspaceRegistry(tmp_path / "global")
    row = registry.register_existing(root, "old")
    settings = ApiSettings.create(data_root=tmp_path / "global", session_token="test-token")
    app = create_workspace_startup(settings, registry)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        client.get("/api/v1/session?token=test-token")
        path = f"/api/v1/workspaces/{row.workspace_id}/activate"
        assert client.post(path).status_code == 403
        headers = {"origin": "http://127.0.0.1:8000", "x-csrf-token": client.cookies["ps_csrf"]}
        assert client.post(path, headers=headers).status_code == 200
        assert client.post(path, headers=headers).status_code == 409
        app.state.activation.close()


def test_cancelled_selection_releases_late_activation(tmp_path, monkeypatch):
    registry = WorkspaceRegistry(tmp_path / "global")
    entered, release, closed = threading.Event(), threading.Event(), threading.Event()

    class Activation:
        def close(self):
            closed.set()

    def slow_activate(_workspace_id):
        entered.set()
        assert release.wait(5)
        return Activation()

    monkeypatch.setattr(registry, "activate", slow_activate)
    settings = ApiSettings.create(data_root=tmp_path / "global", session_token="test-token")
    app = create_workspace_startup(settings, registry)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://127.0.0.1:8000") as client:
            await client.get("/api/v1/session?token=test-token")
            headers = {"origin": "http://127.0.0.1:8000", "x-csrf-token": client.cookies["ps_csrf"]}
            request = asyncio.create_task(client.post("/api/v1/workspaces/a/activate", headers=headers))
            assert await asyncio.to_thread(entered.wait, 5)
            request.cancel()
            await asyncio.sleep(0)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            release.set()
            assert await asyncio.to_thread(closed.wait, 5)
            assert closed.is_set()
            assert app.state.activation is None

    asyncio.run(run())


def test_cancelled_creation_is_tracked_until_worker_finishes(tmp_path, monkeypatch):
    registry = WorkspaceRegistry(tmp_path / "global")
    entered, release = threading.Event(), threading.Event()

    def slow_create(_root, _name):
        entered.set()
        assert release.wait(5)
        return object()

    monkeypatch.setattr(registry, "create", slow_create)
    settings = ApiSettings.create(data_root=tmp_path / "global", session_token="test-token")
    app = create_workspace_startup(settings, registry)

    async def run():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="http://127.0.0.1:8000") as client:
                await client.get("/api/v1/session?token=test-token")
                headers = {"origin": "http://127.0.0.1:8000", "x-csrf-token": client.cookies["ps_csrf"]}
                request = asyncio.create_task(client.post(
                    "/api/v1/workspaces", headers=headers,
                    json={"name": "x", "data_root": str(tmp_path / "new")},
                ))
                assert await asyncio.to_thread(entered.wait, 5)
                request.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await request
                assert len(app.state.pending_activations) == 1
                release.set()
        assert not app.state.pending_activations

    asyncio.run(run())


def test_cancelled_business_start_keeps_owner_until_cleanup(tmp_path, monkeypatch):
    registry = WorkspaceRegistry(tmp_path / "global")
    closed = threading.Event()

    class Activation:
        _deferred_release = False

        def close(self):
            closed.set()

    class Lifespan:
        async def __aexit__(self, *_):
            closed.set()

    monkeypatch.setattr(registry, "activate", lambda _: Activation())
    settings = ApiSettings.create(data_root=tmp_path / "global", session_token="test-token")

    async def run():
        entered, proceed = asyncio.Event(), asyncio.Event()

        async def start(_activation, _sessions):
            entered.set()
            await proceed.wait()
            return object(), Lifespan(), "epoch"

        app = create_workspace_startup(settings, registry, on_activate=start)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="http://127.0.0.1:8000") as client:
                await client.get("/api/v1/session?token=test-token")
                headers = {"origin": "http://127.0.0.1:8000", "x-csrf-token": client.cookies["ps_csrf"]}
                request = asyncio.create_task(client.post("/api/v1/workspaces/a/activate", headers=headers))
                await asyncio.wait_for(entered.wait(), timeout=5)
                request.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await request
                assert not closed.is_set()
                proceed.set()
        assert closed.is_set()

    asyncio.run(run())
