"""Foreground writes share the bounded person lane without blocking the API loop."""
import asyncio
import threading
from contextlib import closing, suppress

import pytest

import photo_search.favorites as favorites
from photo_search.api import context as api_context
from photo_search.api.errors import ApiError
from photo_search.catalog import db as catalog_db
from photo_search.catalog import sqlite_io
from photo_search.catalog.errors import CATALOG_UNREADABLE, CatalogError
from photo_search.catalog.sqlite_io import connect_rw
from photo_search.runtime.data_root_lease import DataRootLeaseBusy, acquire_data_root_lease
from tests.integration.test_p3_person_api import seed_person
from tests.integration.test_p4_favorites_core import _seed


def _setup(api_env):
    root = api_env.tmp_path / "foreground-source"
    root.mkdir()
    source_id = api_env.register_source("foreground", root)["source_id"]
    _seed(api_env.service.catalog, int(source_id), 1, path="one.jpg")
    return seed_person(api_env, name="Before")[0]


def test_favorite_lock_keeps_api_responsive_and_uses_owned_connection(api_env, monkeypatch):
    _setup(api_env)
    entered, locked, release = (threading.Event() for _ in range(3))
    owners = []
    original = favorites.set_favorite

    def traced(catalog, *args, **kwargs):
        owners.append((threading.get_ident(), catalog, catalog.connection))
        catalog.connection.set_trace_callback(lambda sql: entered.set() if sql == "BEGIN IMMEDIATE" else None)
        try:
            return original(catalog, *args, **kwargs)
        finally:
            catalog.connection.set_trace_callback(None)

    def hold():
        with closing(connect_rw(api_env.service.catalog.db_path)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            locked.set()
            assert release.wait(10)
            connection.rollback()

    monkeypatch.setattr(favorites, "set_favorite", traced)
    holder = threading.Thread(target=hold)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        # Create the worker's own service before the external write lock.
        warm = await client.delete("/api/v1/assets/1/favorite", headers=headers)
        assert warm.status_code == 200
        owners.clear()
        holder.start()
        assert await asyncio.to_thread(locked.wait, 3)
        request = asyncio.create_task(client.put("/api/v1/assets/1/favorite", headers=headers))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            assert not request.done()
            for path in ("/api/v1/health", "/api/v1/persons/browse", "/api/v1/assets", "/api/v1/sources/summary"):
                response = await asyncio.wait_for(client.get(path), 2)
                assert response.status_code == 200, (path, response.text)
            assert not request.done()
            thread_id, catalog, connection = owners[0]
            assert thread_id != threading.get_ident()
            assert catalog is not api_env.context.service().catalog
            assert connection is not api_env.context.service().catalog.connection
        finally:
            release.set()
            response = await asyncio.wait_for(request, 5)
        assert response.status_code == 200 and response.json()["changed"] is True

    async def with_lifespan(client):
        async with api_env.app.router.lifespan_context(api_env.app):
            assert api_env.context._service is not None
            await scenario(client)

    monkeypatch.setattr(api_env.context, "start_place_cover_warming", lambda: None)
    monkeypatch.setattr(api_env.context, "start_automatic_retention_cleanup", lambda: None)
    try:
        api_env.scenario(with_lifespan)
    finally:
        release.set()
        if holder.ident is not None:
            holder.join(10)


def test_mixed_queue_busy_codes_cancel_and_drain(api_env, monkeypatch):
    person_id = _setup(api_env)
    entered, release = threading.Event(), threading.Event()
    original = favorites.set_favorite
    completed = []

    def blocked(catalog, *args, **kwargs):
        entered.set()
        assert release.wait(10)
        result = original(catalog, *args, **kwargs)
        completed.append((kwargs["favorite"], result["changed"]))
        return result

    monkeypatch.setattr(favorites, "set_favorite", blocked)
    worker = api_env.context._person_write_worker

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        active = asyncio.create_task(client.put("/api/v1/assets/1/favorite", headers=headers))
        tasks = [active]
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            for index in range(4):
                if index % 2:
                    task = asyncio.create_task(client.delete("/api/v1/assets/1/favorite", headers=headers))
                else:
                    task = asyncio.create_task(client.put(
                        f"/api/v1/persons/{person_id}/name", headers=headers,
                        json={"name": "After", "expected_revision": 1, "request_id": "mixed-replay"},
                    ))
                tasks.append(task)
                for _ in range(200):
                    with worker._condition:
                        count = len(worker._pending)
                    if count == index + 1:
                        break
                    await asyncio.sleep(.01)
                assert count == index + 1
            for path, body in (("/api/v1/assets/1/favorite", None),
                               (f"/api/v1/persons/{person_id}/name", {"name": "After", "expected_revision": 1, "request_id": "overflow"})):
                response = await client.put(path, headers=headers, json=body)
                assert response.status_code == 503 and response.headers["Retry-After"] == "1"
                assert response.json()["code"] == ("PERSON_WRITE_BUSY" if body else "CATALOG_WRITE_BUSY")
                assert response.json()["details"] == {"retryable": True}
            tasks[2].cancel()
            with suppress(asyncio.CancelledError):
                await tasks[2]
            worker.stop()
            assert worker._thread.is_alive()
        finally:
            release.set()
            responses = await asyncio.gather(*tasks, return_exceptions=True)
        assert all(response.status_code == 200 for i, response in enumerate(responses) if i != 2)
        assert await asyncio.to_thread(worker.close, timeout=5)
        assert api_env.service.catalog.read_one("SELECT COUNT(*) FROM person_operations WHERE request_id='mixed-replay'")[0] == 1
        assert completed == [(True, True), (False, True), (False, False)]
        assert api_env.service.catalog.read_one("SELECT COUNT(*) FROM asset_favorites WHERE asset_id=1")[0] == 0

    api_env.scenario(scenario)


@pytest.mark.parametrize("deferred", [False, True])
def test_mixed_writes_drain_on_shutdown_and_hold_lease(api_env, monkeypatch, deferred):
    person_id = _setup(api_env)
    api = api_env.context
    worker = api._person_write_worker
    if deferred:
        monkeypatch.setattr(api_context, "PERSON_WRITE_CLOSE_GRACE_SECONDS", 0)
    monkeypatch.setattr(api, "start_place_cover_warming", lambda: None)
    monkeypatch.setattr(api, "start_automatic_retention_cleanup", lambda: None)
    entered, release = threading.Event(), threading.Event()
    original = favorites.set_favorite

    def blocked(catalog, *args, **kwargs):
        entered.set()
        assert release.wait(10)
        return original(catalog, *args, **kwargs)

    monkeypatch.setattr(favorites, "set_favorite", blocked)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        lifespan = api_env.app.router.lifespan_context(api_env.app)
        await lifespan.__aenter__()
        active = asyncio.create_task(client.put("/api/v1/assets/1/favorite", headers=headers))
        pending = None
        shutdown = None
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            pending = asyncio.create_task(client.put(
                f"/api/v1/persons/{person_id}/name", headers=headers,
                json={"name": "Saved", "expected_revision": 1, "request_id": "shutdown-mixed"},
            ))
            for _ in range(200):
                with worker._condition:
                    queued = len(worker._pending)
                if queued:
                    break
                await asyncio.sleep(.01)
            assert queued == 1
            shutdown = asyncio.create_task(lifespan.__aexit__(None, None, None))
            if deferred:
                await asyncio.wait_for(asyncio.shield(shutdown), 3)
                assert api._lease_release_deferred
            else:
                for _ in range(200):
                    if worker._stopping:
                        break
                    await asyncio.sleep(.01)
                assert worker._stopping and not shutdown.done()
            with pytest.raises(DataRootLeaseBusy):
                acquire_data_root_lease(api_env.data_root)
            assert worker._thread.is_alive()
        finally:
            release.set()
            if shutdown is None:
                await lifespan.__aexit__(None, None, None)
            else:
                await asyncio.wait_for(shutdown, 5)
            results = await asyncio.gather(active, *([pending] if pending else []))
        assert len(results) == 2 and all(result.status_code == 200 for result in results)
        assert await asyncio.to_thread(api._shutdown_complete.wait, 5)
        assert not worker._thread.is_alive()
        assert api_env.service.catalog.read_one("SELECT COUNT(*) FROM asset_favorites WHERE asset_id=1")[0] == 1
        assert api_env.service.catalog.read_one("SELECT COUNT(*) FROM person_operations WHERE request_id='shutdown-mixed'")[0] == 1
        with acquire_data_root_lease(api_env.data_root):
            pass

    api_env.scenario(scenario)


def test_photo_collection_write_routes_preserve_revision_and_instance(api_env):
    _setup(api_env)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        created = await client.post("/api/v1/photo-collections", headers=headers,
                                    json={"name": "Before", "create_request_id": "lane-create"})
        assert created.status_code == 200, created.text
        item = created.json()["collection"]
        url = f"/api/v1/photo-collections/{item['collection_id']}"
        token = item["instance_token"]
        renamed = await client.patch(url, headers=headers, json={"instance_token": token,
                                     "expected_revision": item["revision"], "name": "After"})
        assert renamed.status_code == 200, renamed.text
        revision = renamed.json()["collection"]["revision"]
        assert revision == item["revision"] + 1
        stale = await client.post(url + "/members/batch", headers=headers, json={
            "instance_token": token, "expected_revision": item["revision"], "action": "add", "asset_ids": [1]})
        assert stale.status_code == 409
        added = await client.post(url + "/members/batch", headers=headers, json={
            "instance_token": token, "expected_revision": revision, "action": "add", "asset_ids": [1]})
        assert added.status_code == 200 and added.json()["changed"] == 1, added.text
        revision = added.json()["collection"]["revision"]
        removed = await client.post(url + "/members/batch", headers=headers, json={
            "instance_token": token, "expected_revision": revision, "action": "remove", "asset_ids": [1]})
        assert removed.status_code == 200 and removed.json()["changed"] == 1, removed.text
        deleted = await client.request("DELETE", url, headers=headers, json={
            "instance_token": token, "expected_revision": removed.json()["collection"]["revision"]})
        assert deleted.status_code == 200 and deleted.json()["deleted"] is True, deleted.text

    api_env.scenario(scenario)


def test_error_responses_do_not_retry_deferred_recovery_under_writer_lock(api_env, monkeypatch):
    _setup(api_env)
    api = api_env.context
    manager = api.embedding_candidate_manager()
    recover_candidate = manager.recover_after_lock
    startup_lock = connect_rw(api_env.service.catalog.db_path)
    entered, locked, release, watchdog = (threading.Event() for _ in range(4))
    original = favorites.set_favorite
    source = str(api_env.tmp_path / "foreground-source")
    data_root = str(api_env.data_root)
    statements = []

    def defer_recovery():
        recover_candidate()
        startup_lock.execute("BEGIN IMMEDIATE")

    def traced(catalog, asset_id, **kwargs):
        if asset_id == -2:
            raise ApiError("TEST_REFUSAL", f"{source}/private.jpg", status=422, details={"path": data_root})
        if asset_id == -1:
            raise CatalogError(CATALOG_UNREADABLE, f"{source}/private.jpg", details={"path": data_root})
        catalog.connection.set_trace_callback(lambda sql: entered.set() if sql == "BEGIN IMMEDIATE" else None)
        try:
            return original(catalog, asset_id, **kwargs)
        finally:
            catalog.connection.set_trace_callback(None)

    def hold():
        with closing(connect_rw(api_env.service.catalog.db_path)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            locked.set()
            if not release.wait(3):
                watchdog.set()
            connection.rollback()

    monkeypatch.setattr(manager, "recover_after_lock", defer_recovery)
    monkeypatch.setattr(api, "start_place_cover_warming", lambda: None)
    monkeypatch.setattr(api, "start_automatic_retention_cleanup", lambda: None)
    monkeypatch.setattr(favorites, "set_favorite", traced)
    holder = threading.Thread(target=hold)

    async def scenario(client):
        lifespan = api_env.app.router.lifespan_context(api_env.app)
        with monkeypatch.context() as startup_patch:
            startup_patch.setattr(sqlite_io, "BUSY_TIMEOUT_SECONDS", .01)
            startup_patch.setattr(catalog_db, "BEGIN_BUSY_RETRIES", 0)
            await lifespan.__aenter__()
        tasks = []
        try:
            assert api.data_root_lease_held and api._service is not None
            assert not api._smart_refresh_recovery_complete
            startup_lock.rollback()
            api._service.catalog.connection.execute("PRAGMA busy_timeout=2000")
            api._service.catalog.connection.set_trace_callback(statements.append)
            headers = api_env.post_headers(await api_env.authenticate(client))
            assert (await client.delete("/api/v1/assets/1/favorite", headers=headers)).status_code == 200
            holder.start()
            assert await asyncio.to_thread(locked.wait, 2)
            # Business ApiError and CatalogError must preserve both code and path redaction.
            invalid = await client.put("/api/v1/assets/-2/favorite", headers=headers)
            assert not watchdog.is_set()
            catalog_error = await client.put("/api/v1/assets/-1/favorite", headers=headers)
            assert invalid.status_code == 422 and invalid.json()["code"] == "TEST_REFUSAL"
            assert source not in invalid.text and data_root not in invalid.text
            assert "<source_root>" in invalid.text and "<data_root>" in invalid.text
            assert catalog_error.status_code == 500 and catalog_error.json()["code"] == CATALOG_UNREADABLE
            assert source not in catalog_error.text and data_root not in catalog_error.text
            assert "<source_root>" in catalog_error.text and "<data_root>" in catalog_error.text
            assert not watchdog.is_set()
            tasks.append(asyncio.create_task(client.put("/api/v1/assets/1/favorite", headers=headers)))
            assert await asyncio.to_thread(entered.wait, 2)
            worker = api._person_write_worker
            for count in range(1, 5):
                tasks.append(asyncio.create_task(client.put("/api/v1/assets/1/favorite", headers=headers)))
                for _ in range(200):
                    with worker._condition:
                        pending = len(worker._pending)
                    if pending == count:
                        break
                    await asyncio.sleep(.005)
                assert pending == count
            response = await client.put("/api/v1/assets/1/favorite", headers=headers)
            health = await client.get("/api/v1/health")
            assert response.status_code == 503 and response.json()["code"] == "CATALOG_WRITE_BUSY"
            assert response.headers["Retry-After"] == "1" and response.json()["details"] == {"retryable": True}
            assert health.status_code == 200 and not watchdog.is_set()
            assert "BEGIN IMMEDIATE" not in statements
            assert not api._smart_refresh_recovery_complete
        finally:
            release.set()
            if holder.ident is not None:
                holder.join(5)
            await asyncio.gather(*tasks, return_exceptions=True)
            if api._service is not None:
                api._service.catalog.connection.set_trace_callback(None)
            startup_lock.close()
            await lifespan.__aexit__(None, None, None)

    api_env.scenario(scenario)


def test_source_registration_lock_keeps_api_responsive(api_env, monkeypatch):
    from photo_search.ingestion.service import CatalogService

    _setup(api_env)
    expected_assets = api_env.service.counts()["assets_total"]
    entered, locked, release = (threading.Event() for _ in range(3))
    original = CatalogService.register_source

    def traced(service, **kwargs):
        service.catalog.connection.set_trace_callback(
            lambda sql: entered.set() if sql == "BEGIN IMMEDIATE" else None
        )
        try:
            return original(service, **kwargs)
        finally:
            service.catalog.connection.set_trace_callback(None)

    def hold():
        with closing(connect_rw(api_env.service.catalog.db_path)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            locked.set()
            assert release.wait(10)
            connection.rollback()

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        # Warm the shared worker before taking the lock.
        warm = await client.delete("/api/v1/assets/1/favorite", headers=headers)
        assert warm.status_code == 200
        holder.start()
        assert await asyncio.to_thread(locked.wait, 3)
        request = asyncio.create_task(client.post(
            "/api/v1/sources", headers=headers,
            json={"display_name": "new", "root_path": str(api_env.tmp_path / "new-source")},
        ))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            assert not request.done()
            for path in ("/api/v1/health", "/api/v1/persons/browse"):
                assert (await asyncio.wait_for(client.get(path), 2)).status_code == 200
            assert not request.done()
        finally:
            release.set()
        response = await asyncio.wait_for(request, 5)
        assert response.status_code == 201, response.text
        assert response.json()["display_name"] == "new"
        assert response.json()["counts"]["assets_total"] == expected_assets
        assert response.json()["counts"]["locations"] == 0

    async def with_lifespan(client):
        async with api_env.app.router.lifespan_context(api_env.app):
            await scenario(client)

    monkeypatch.setattr(CatalogService, "register_source", traced)
    monkeypatch.setattr(api_env.context, "start_place_cover_warming", lambda: None)
    monkeypatch.setattr(api_env.context, "start_automatic_retention_cleanup", lambda: None)
    holder = threading.Thread(target=hold)
    try:
        api_env.scenario(with_lifespan)
    finally:
        release.set()
        if holder.ident is not None:
            holder.join(10)


def test_source_registration_overflow_and_cancelled_waiter(api_env, monkeypatch):
    from photo_search.ingestion.service import CatalogService

    entered, release = threading.Event(), threading.Event()
    original = CatalogService.register_source
    def blocked(service, **kwargs):
        if kwargs["display_name"] == "active":
            entered.set()
            assert release.wait(10)
        return original(service, **kwargs)
    monkeypatch.setattr(CatalogService, "register_source", blocked)
    worker = api_env.context._person_write_worker

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        def send(name):
            return client.post("/api/v1/sources", headers=headers,
                               json={"display_name": name, "root_path": str(api_env.tmp_path / name)})
        active = asyncio.create_task(send("active"))
        pending = []
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            for i in range(4):
                pending.append(asyncio.create_task(send(f"pending-{i}")))
                for _ in range(300):
                    with worker._condition:
                        queued = len(worker._pending)
                    if queued == i + 1:
                        break
                    await asyncio.sleep(.01)
                assert queued == i + 1
            overflow = await send("overflow")
            assert overflow.status_code == 503
            assert overflow.json()["code"] == "CATALOG_WRITE_BUSY"
            assert overflow.json()["details"]["retryable"] is True
            pending[0].cancel()
            with suppress(asyncio.CancelledError):
                await pending[0]
        finally:
            release.set()
        results = await asyncio.gather(active, *pending, return_exceptions=True)
        assert all(r.status_code == 201 for i, r in enumerate(results) if i != 1)
        assert await asyncio.to_thread(worker.close, timeout=5)
        assert {s["display_name"] for s in api_env.service.list_sources()} == {
            "active", "pending-0", "pending-1", "pending-2", "pending-3"
        }
    api_env.scenario(scenario)


def test_place_writer_lock_does_not_block_health(api_env, monkeypatch):
    from photo_search.places.service import PlaceService

    entered, locked, release = (threading.Event() for _ in range(3))
    owners = []
    original = PlaceService.create_place

    def traced(service, **kwargs):
        owners.append((threading.get_ident(), service.catalog))
        service.catalog.connection.set_trace_callback(
            lambda sql: entered.set() if sql == "BEGIN IMMEDIATE" else None
        )
        try:
            return original(service, **kwargs)
        finally:
            service.catalog.connection.set_trace_callback(None)

    def hold():
        with closing(connect_rw(api_env.service.catalog.db_path)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            locked.set()
            assert release.wait(10)
            connection.rollback()

    monkeypatch.setattr(PlaceService, "create_place", traced)
    holder = threading.Thread(target=hold)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        request_catalog = api_env.context.service().catalog
        warm = await client.post("/api/v1/places", headers=headers,
                                 json={"kind": "city", "canonical_name": "Warm"})
        assert warm.status_code == 201, warm.text
        entered.clear()
        owners.clear()
        holder.start()
        assert await asyncio.to_thread(locked.wait, 3)
        task = asyncio.create_task(client.post(
            "/api/v1/places", headers=headers,
            json={"kind": "city", "canonical_name": "Blocked"},
        ))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            assert not task.done()
            response = await asyncio.wait_for(client.get("/api/v1/health"), 2)
            assert response.status_code == 200
            assert owners[0][0] != threading.get_ident()
            assert owners[0][1] is not request_catalog
        finally:
            release.set()
            response = await asyncio.wait_for(task, 5)
        assert response.status_code == 201, response.text
        assert response.json()["canonical_name"] == "Blocked"

    try:
        api_env.scenario(scenario)
    finally:
        release.set()
        if holder.ident is not None:
            holder.join(10)


def test_rename_during_repeated_synthetic_background_commits(api_env):
    import time

    person_id = _setup(api_env)
    started, stop = threading.Event(), threading.Event()
    commits = []
    errors = []

    def background():
        try:
            with closing(connect_rw(api_env.service.catalog.db_path)) as connection:
                while not stop.is_set():
                    connection.execute("BEGIN IMMEDIATE")
                    connection.execute("UPDATE persons SET name=name WHERE person_id=?", (person_id,))
                    connection.execute("COMMIT")
                    commits.append(time.perf_counter())
                    started.set()
        except BaseException as error:
            errors.append(error)
            started.set()

    thread = threading.Thread(target=background)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        warm = await client.put(
            f"/api/v1/persons/{person_id}/name", headers=headers,
            json={"request_id": "priority-warm", "name": "Before", "expected_revision": 1},
        )
        assert warm.status_code == 200, warm.text
        thread.start()
        assert await asyncio.to_thread(started.wait, 3)
        before = len(commits)
        began = time.perf_counter()
        response = await asyncio.wait_for(client.put(
            f"/api/v1/persons/{person_id}/name", headers=headers,
            json={"request_id": "priority-contended", "name": "After", "expected_revision": 1},
        ), 15)
        elapsed_ms = (time.perf_counter() - began) * 1000
        assert response.status_code == 200, response.text
        assert response.json()["changed"]
        print(f"synthetic rename elapsed_ms={elapsed_ms:.1f}, background_commits={len(commits) - before}")

    try:
        api_env.scenario(scenario)
    finally:
        stop.set()
        if thread.ident is not None:
            thread.join(5)
    assert not thread.is_alive()
    assert not errors
    assert len(commits) >= 1


def test_scan_yields_consistent_results_while_users_browse_search_and_rename(api_env, monkeypatch):
    from photo_search.ingestion import scanner

    person_id = _setup(api_env)
    for index in range(4):
        api_env.add_photo(f"synthetic-{index}.jpg", noise=index + 1)
    source_id = api_env.register_source("scan-fixture")["source_id"]
    reached, release = threading.Event(), threading.Event()
    original = scanner._ScanRun._process_file
    calls = []

    def gated(scan, **kwargs):
        result = original(scan, **kwargs)
        calls.append(1)
        if len(calls) == 1:
            reached.set()
            assert release.wait(10)
        return result

    monkeypatch.setattr(scanner._ScanRun, "_process_file", gated)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        warm = await client.put(
            f"/api/v1/persons/{person_id}/name", headers=headers,
            json={"request_id": "scan-warm", "name": "Before", "expected_revision": 1},
        )
        assert warm.status_code == 200, warm.text
        response = await client.post(f"/api/v1/sources/{source_id}/scan", headers=headers)
        assert response.status_code == 202, response.text
        try:
            assert await asyncio.to_thread(reached.wait, 5)
            assert not api_env.context.runner().is_idle()
            for route in ("/api/v1/health", "/api/v1/assets", "/api/v1/persons/browse"):
                response = await asyncio.wait_for(client.get(route), 3)
                assert response.status_code == 200, (route, response.text)
            search = await asyncio.wait_for(client.post(
                "/api/v1/search", headers=headers,
                json={"request_id": "scan-search", "retrieval_mode": "text", "text": "synthetic"},
            ), 5)
            assert search.status_code == 200, search.text
            rename = await asyncio.wait_for(client.put(
                f"/api/v1/persons/{person_id}/name", headers=headers,
                json={"request_id": "scan-rename", "name": "After", "expected_revision": 1},
            ), 5)
            assert rename.status_code == 200, rename.text
            assert rename.json()["changed"]
        finally:
            release.set()
        runner = api_env.context.runner()
        assert await asyncio.to_thread(runner.wait_idle, 10)
        state = runner.state()
        assert state.failed == 0
        assert state.last is not None and state.last.state == "SUCCEEDED"
        assert len(calls) == 4
        assert api_env.service.catalog.read_one(
            "SELECT name FROM persons WHERE person_id=?", (person_id,)
        )[0] == "After"

    try:
        api_env.scenario(scenario)
    finally:
        release.set()


def test_cancelled_place_assignment_completes_replays_and_drains_on_close(api_env, monkeypatch):
    from p2_search_fixtures import install_source_places

    from photo_search.places.service import PlaceService
    from tests.integration.test_p2_place_api import prepare

    assets = prepare(api_env, photos=2)
    place_id = install_source_places(api_env.service.catalog)["hangzhou"]
    entered, release, committed = threading.Event(), threading.Event(), threading.Event()
    original = PlaceService.write_assignment
    calls = []

    def blocked(service, **kwargs):
        calls.append(kwargs["request_id"])
        if kwargs["request_id"] in ("cancel-place", "close-place"):
            entered.set()
            assert release.wait(8)
        result = original(service, **kwargs)
        committed.set()
        return result

    monkeypatch.setattr(PlaceService, "write_assignment", blocked)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        catalog = api_env.context.service().catalog
        revision = catalog.read_one("SELECT revision FROM catalog_filter_revision")[0]
        payload = {"action": "assign", "target_place_id": place_id,
                   "request_id": "cancel-place", "expected_revision": 0}
        request = asyncio.create_task(client.put(
            f"/api/v1/assets/{assets[0]}/place-assignment", headers=headers, json=payload,
        ))
        assert await asyncio.to_thread(entered.wait, 5)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        release.set()
        assert await asyncio.to_thread(committed.wait, 5)
        replay = await client.put(
            f"/api/v1/assets/{assets[0]}/place-assignment", headers=headers, json=payload,
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["replayed"]
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == revision + 1
        assert catalog.read_one(
            "SELECT COUNT(*) FROM place_operations WHERE request_id='cancel-place'"
        )[0] == 1

        entered.clear()
        release.clear()
        committed.clear()
        payload.update(request_id="close-place")
        request = asyncio.create_task(client.put(
            f"/api/v1/assets/{assets[1]}/place-assignment", headers=headers, json=payload,
        ))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            worker = api_env.context._person_write_worker
            assert worker.stop() is not None
            assert not await asyncio.to_thread(worker.close, timeout=0.01)
        finally:
            release.set()
        assert await asyncio.to_thread(worker.close, timeout=5)
        assert committed.is_set()
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == revision + 2
        assert catalog.read_one(
            "SELECT COUNT(*) FROM place_operations WHERE request_id='close-place'"
        )[0] == 1
        assert calls == ["cancel-place", "cancel-place", "close-place"]

    try:
        api_env.scenario(scenario)
    finally:
        release.set()


def test_scan_transaction_contends_with_person_writer_without_blocking_api(api_env, monkeypatch):
    from contextlib import contextmanager

    from photo_search.ingestion import scanner
    from photo_search.persons.service import PersonService

    person_id = _setup(api_env)
    for index in range(3):
        api_env.add_photo(f"scan-contention-{index}.jpg", noise=index + 1)
    source_id = api_env.register_source("scan-contention")["source_id"]
    locked, release, begin = (threading.Event() for _ in range(3))
    original_file = scanner._ScanRun._process_file
    original_rename = PersonService.rename
    gated = False

    def instrumented_file(scan, **kwargs):
        nonlocal gated
        original_write = scan.catalog.write

        @contextmanager
        def instrumented_write():
            nonlocal gated
            with original_write() as connection:
                if not gated:
                    gated = True
                    locked.set()
                    assert release.wait(8)
                yield connection

        scan.catalog.write = instrumented_write
        try:
            return original_file(scan, **kwargs)
        finally:
            scan.catalog.write = original_write

    def instrumented_rename(service, **kwargs):
        if kwargs["request_id"] == "scan-locked-rename":
            service.catalog.connection.set_trace_callback(
                lambda sql: begin.set() if sql == "BEGIN IMMEDIATE" else None
            )
        try:
            return original_rename(service, **kwargs)
        finally:
            service.catalog.connection.set_trace_callback(None)

    monkeypatch.setattr(scanner._ScanRun, "_process_file", instrumented_file)
    monkeypatch.setattr(PersonService, "rename", instrumented_rename)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        warm = await client.put(
            f"/api/v1/persons/{person_id}/name", headers=headers,
            json={"request_id": "scan-lock-warm", "name": "Before", "expected_revision": 1},
        )
        assert warm.status_code == 200, warm.text
        scan = await client.post(f"/api/v1/sources/{source_id}/scan", headers=headers)
        assert scan.status_code == 202, scan.text
        request = None
        try:
            assert await asyncio.to_thread(locked.wait, 5)
            request = asyncio.create_task(client.put(
                f"/api/v1/persons/{person_id}/name", headers=headers,
                json={"request_id": "scan-locked-rename", "name": "After", "expected_revision": 1},
            ))
            assert await asyncio.to_thread(begin.wait, 5)
            assert not request.done()
            for path in ("/api/v1/health", "/api/v1/assets"):
                response = await asyncio.wait_for(client.get(path), 3)
                assert response.status_code == 200, response.text
        finally:
            release.set()
        response = await asyncio.wait_for(request, 8)
        assert response.status_code == 200, response.text
        assert response.json()["changed"]
        runner = api_env.context.runner()
        assert await asyncio.to_thread(runner.wait_idle, 10)
        state = runner.state()
        assert state.failed == 0
        assert state.last is not None and state.last.state == "SUCCEEDED"
        assert api_env.service.catalog.read_one(
            "SELECT COUNT(*) FROM person_operations WHERE request_id='scan-locked-rename'"
        )[0] == 1

    try:
        api_env.scenario(scenario)
    finally:
        release.set()


def test_smart_collection_rename_waits_off_api_loop(api_env, monkeypatch):
    from photo_search import photo_smart_collections

    rule = {"version": 1, "execution_kind": "TEXT", "request": {"retrieval_mode": "text"},
            "display_query": "fixture", "content_query": "fixture", "confirmed_scope": None,
            "confirmed_place_scope": None, "confirmed_person_scope": None,
            "confirmed_filter_revision": 0, "confirmed_suggestion_revision": 0,
            "confirmed_favorites_revision": None}
    collection = photo_smart_collections.create_collection(
        api_env.service.catalog, "Before", "smart-lock", rule,
        request_hash="hash", auth_hash="auth", source_hash="source",
    )["collection"]
    locked, release, begin = (threading.Event() for _ in range(3))
    original = photo_smart_collections.rename_collection

    def traced(catalog, *args, **kwargs):
        if kwargs["name"] == "After":
            catalog.connection.set_trace_callback(
                lambda sql: begin.set() if sql == "BEGIN IMMEDIATE" else None
            )
        try:
            return original(catalog, *args, **kwargs)
        finally:
            catalog.connection.set_trace_callback(None)

    def hold():
        with closing(connect_rw(api_env.service.catalog.db_path)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            locked.set()
            assert release.wait(8)
            connection.rollback()

    monkeypatch.setattr(photo_smart_collections, "rename_collection", traced)
    holder = threading.Thread(target=hold)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        api_env.context.service()
        path = f"/api/v1/photo-smart-collections/{collection['smart_id']}"
        payload = {"instance_token": collection["instance_token"],
                   "expected_revision": 1, "name": "Before"}
        warm = await client.patch(path, headers=headers, json=payload)
        assert warm.status_code == 200, warm.text
        holder.start()
        assert await asyncio.to_thread(locked.wait, 5)
        payload["name"] = "After"
        request = asyncio.create_task(client.patch(path, headers=headers, json=payload))
        try:
            assert await asyncio.to_thread(begin.wait, 5)
            assert not request.done()
            health = await asyncio.wait_for(client.get("/api/v1/health"), 2)
            assert health.status_code == 200
        finally:
            release.set()
        response = await asyncio.wait_for(request, 5)
        assert response.status_code == 200, response.text
        assert response.json()["collection"]["name"] == "After"
        assert response.json()["collection"]["revision"] == 2
        stale = await client.patch(path, headers=headers, json=payload)
        assert stale.status_code == 409
        assert stale.json()["code"] == "PHOTO_SMART_REVISION_CONFLICT"
        deleted = await client.request(
            "DELETE", path, headers=headers,
            json={"instance_token": collection["instance_token"], "expected_revision": 2},
        )
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["deleted"]

    try:
        api_env.scenario(scenario)
    finally:
        release.set()
        if holder.ident is not None:
            holder.join(10)
