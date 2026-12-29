"""Slow primary flows must leave the authenticated API event loop responsive."""
from __future__ import annotations

import asyncio
import sqlite3
import threading

import pytest

from photo_search.api import catalog_reads, routes
from photo_search.catalog.db import Catalog
from photo_search.persons import albums, collections
from photo_search.search.personal_search import PersonalSearchCoordinator


@pytest.mark.parametrize("path,hold_last", [
    ("preview", False), ("preview?converted=1", True),
    ("thumbnail?verify_original=0", False), ("thumbnail", False),
])
def test_slow_photo_path_keeps_loop_and_browse_responsive(api_env, monkeypatch, path, hold_last):
    from photo_search.api import files

    api_env.add_photo("slow.jpg")
    api_env.scan(api_env.register_source()["source_id"])
    asset = api_env.first_asset_id()
    if path == "thumbnail":
        api_env.service.generate_thumbnail(asset_ids=[asset])
    started, release, expired = threading.Event(), threading.Event(), threading.Event()
    original = files._reject_reparse_points
    threads = []

    def slow(*args, **kwargs):
        threads.append(threading.get_ident())
        if len(threads) == (2 if hold_last else 1):
            started.set()
            if not release.wait(2):
                expired.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(files, "_reject_reparse_points", slow)

    async def scenario(client):
        await api_env.authenticate(client)
        task = asyncio.create_task(client.get(f"/api/v1/assets/{asset}/{path}"))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            assert (await client.get("/api/v1/health")).status_code == 200
            assert (await client.get("/api/v1/timeline/assets?limit=1")).status_code == 200
            assert not expired.is_set() and not task.done()
        finally:
            release.set()
            response = await task
        assert response.status_code == 200
        assert threading.get_ident() not in threads

    api_env.scenario(scenario)


def test_saturated_search_keeps_timeline_and_scan_status_responsive(api_env, monkeypatch):
    api_env.add_photo("busy.jpg")
    api_env.scan(api_env.register_source()["source_id"])
    release, expired = threading.Event(), threading.Event()
    entered = [threading.Event(), threading.Event()]
    original = routes.search_request
    workers = []

    def slow(*args, **kwargs):
        workers.append(threading.get_ident())
        entered[len(workers) - 1].set()
        if not release.wait(3):
            expired.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(routes, "search_request", slow)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        before = await client.get("/api/v1/timeline/assets?limit=1")
        job = await client.get("/api/v1/jobs/1")
        assert before.status_code == job.status_code == 200
        tasks = []
        try:
            for i in range(2):
                tasks.append(asyncio.create_task(client.post("/api/v1/search",
                    json={"request_id": f"held-{i}"}, headers=headers)))
                assert await asyncio.to_thread(entered[i].wait, 2)
            page = await client.get("/api/v1/timeline/assets?limit=1")
            status = await client.get("/api/v1/jobs/1")
            assert page.json() == before.json() and status.json() == job.json()
            assert not expired.is_set() and not any(task.done() for task in tasks)
        finally:
            release.set()
            results = await asyncio.gather(*tasks)
        assert [response.status_code for response in results] == [200, 200]

    api_env.scenario(scenario)


@pytest.mark.parametrize("case", ["text", "place", "image", "people", "collections", "capabilities", "stats", "job", "faces"])
def test_primary_query_does_not_block_health(api_env, monkeypatch, case):
    started, release, watchdog_fired = threading.Event(), threading.Event(), threading.Event()
    if case == "text":
        target, name = routes, "search_request"
    elif case == "place":
        target, name = PersonalSearchCoordinator, "collect"
    elif case == "image":
        target, name = routes, "parse_multipart_form"
    elif case == "people":
        target, name = albums, "people_page"
    elif case == "collections":
        target, name = collections, "list_collections"
    elif case == "capabilities":
        target, name = routes, "catalog_info"
    elif case == "stats":
        target, name = routes.CatalogService, "media_report"
    elif case == "job":
        target, name = routes, "job_detail"
    else:
        target, name = albums, "asset_faces"
    original = getattr(target, name)

    def slow(*args, **kwargs):
        started.set()
        if not release.wait(2):
            watchdog_fired.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(target, name, slow)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        if case == "text":
            call = client.post("/api/v1/search", json={"request_id": "responsive"}, headers=headers)
        elif case == "place":
            call = client.post("/api/v1/search/place-aware", json={"request_id": "responsive", "original_query": ""}, headers=headers)
        elif case == "image":
            call = client.post("/api/v1/search/image", files={"image": ("invalid.jpg", b"bad", "image/jpeg")}, headers=headers)
        else:
            path = {
                "people": "/api/v1/persons/browse",
                "collections": "/api/v1/persons/collections",
                "capabilities": "/api/v1/capabilities",
                "stats": "/api/v1/stats",
                "job": "/api/v1/jobs/1",
                "faces": "/api/v1/assets/1/faces",
            }[case]
            call = client.get(path)
        task = asyncio.create_task(call)
        try:
            assert await asyncio.to_thread(started.wait, 4), "primary path did not run"
            health = await asyncio.wait_for(client.get("/api/v1/health"), 1)
            assert health.status_code == 200
            assert not watchdog_fired.is_set(), "primary query blocked the HTTP event loop"
            assert not task.done(), "health should complete while the primary query is still held"
        finally:
            release.set()
            response = await task
        assert response.status_code in (200, 404, 422), response.text

    api_env.scenario(scenario)


@pytest.mark.parametrize(("suffix", "worker", "extra"), [
    ("", "_search_request_worker", {"text": "sunset"}),
    ("/place-aware", "_place_aware_search_worker", {"original_query": "sunset"}),
    ("/by-asset", "_search_by_asset_worker", {"asset_id": 1}),
    ("/image", "_search_image_worker", None),
])
def test_disconnected_search_signals_running_worker(api_env, monkeypatch, suffix, worker, extra):
    started, observed = threading.Event(), threading.Event()

    def busy(catalog, *args, **kwargs):
        started.set()
        if catalog._catalog_cancel_event.wait(2):
            observed.set()
        return {}

    async def disconnected(self):
        return started.is_set()

    monkeypatch.setattr(routes, worker, busy)
    monkeypatch.setattr(routes.Request, "is_disconnected", disconnected)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        body = ({"json": {"request_id": "cancel", **extra}} if extra is not None
                else {"files": {"image": ("test.jpg", b"test", "image/jpeg")}})
        response = await client.post("/api/v1/search" + suffix + "?include_locations=true",
                                     headers=api_env.post_headers(csrf), **body)
        assert response.status_code == 499
        assert await asyncio.to_thread(observed.wait, 1)

    api_env.scenario(scenario)


@pytest.mark.parametrize(("query", "path"), [
    ("timeline_periods", "periods?time_basis=effective"),
    ("timeline_page", "assets?time_basis=effective&seek_date=2024-03-01&position_metadata=true"),
])
def test_effective_calendar_disconnect_stops_worker(api_env, monkeypatch, query, path):
    entered, stopped = threading.Event(), threading.Event()

    def slow(catalog, **kwargs):
        entered.set()
        if catalog._catalog_cancel_event.wait(3):
            stopped.set()
        return {}

    async def disconnected(self):
        return entered.is_set()

    monkeypatch.setattr(routes.timeline_queries, query, slow)
    monkeypatch.setattr(routes.Request, "is_disconnected", disconnected)

    async def scenario(client):
        await api_env.authenticate(client)
        response = await client.get("/api/v1/timeline/" + path)
        assert response.status_code == 499
        assert await asyncio.to_thread(stopped.wait, 1)

    api_env.scenario(scenario)


@pytest.mark.parametrize("cancel_request", [False, True])
def test_search_shutdown_drains_model_and_connection_before_encoder_close(api_env, monkeypatch, cancel_request):
    entered, release, closing = threading.Event(), threading.Event(), threading.Event()
    order = []
    errors = []

    class ObservedCatalog(Catalog):
        def close(self):
            super().close()
            with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                self.connection.execute("SELECT 1")
            order.append("connection-closed")

    class Encoder:
        def close(self):
            order.append("encoder-closed")

    context = api_env.context
    owner = context.service().catalog
    context._encoder_factory = Encoder
    assert context.query_encoder() is not None
    monkeypatch.setattr(catalog_reads, "Catalog", ObservedCatalog)
    original_close = catalog_reads._CatalogWorkers.close

    def close_pool(pool):
        closing.set()
        original_close(pool)

    monkeypatch.setattr(catalog_reads._CatalogWorkers, "close", close_pool)

    def query(worker):
        assert worker.read_one("SELECT 1")[0] == 1
        entered.set()
        assert release.wait(3)
        order.append("model-finished")
        return 1

    def release_during_close():
        try:
            assert closing.wait(3)
            assert order == [], "shutdown closed a resource while encoding was active"
        except BaseException as error:
            errors.append(error)
        finally:
            release.set()

    async def scenario():
        running = asyncio.create_task(catalog_reads.run_catalog_search(owner, query))
        assert await asyncio.to_thread(entered.wait, 3)
        if cancel_request:
            running.cancel()
            with pytest.raises(asyncio.CancelledError):
                await running
        releaser = threading.Thread(target=release_during_close)
        releaser.start()
        try:
            # Catalog stays on its creating thread; shutdown must drain its worker.
            context.close()
        finally:
            release.set()
            releaser.join(timeout=3)
        if not cancel_request:
            assert await running == 1

    asyncio.run(scenario())
    assert errors == []
    assert order == ["model-finished", "connection-closed", "encoder-closed"]
    assert all(not thread.is_alive() for thread in owner._catalog_workers._executor._threads)
    assert all(not thread.is_alive() for thread in owner._catalog_workers._search_executor._threads)


def test_search_queue_cancellation_while_both_workers_are_busy(api_env):
    owner = api_env.service.catalog
    release, obsolete = threading.Event(), threading.Event()
    started = [threading.Event(), threading.Event()]

    def hold(reader, i):
        started[i].set()
        assert release.wait(5)
        return reader.read_one("SELECT 1")[0]

    async def scenario():
        tasks = [asyncio.create_task(catalog_reads.run_catalog_search(owner, hold, i)) for i in range(2)]
        try:
            for event in started:
                assert await asyncio.to_thread(event.wait, 2)
            queued = asyncio.create_task(catalog_reads.run_catalog_search(owner, lambda _: obsolete.set()))
            await asyncio.sleep(0)
            assert not queued.done()
            queued.cancel()
            with pytest.raises(asyncio.CancelledError):
                await queued
            assert await catalog_reads.run_catalog_read(owner, lambda reader: reader.read_one("SELECT 2")[0]) == 2
        finally:
            release.set()
            assert await asyncio.gather(*tasks) == [1, 1]
        assert await catalog_reads.run_catalog_search(owner, lambda _: True)
        assert not obsolete.is_set()

    asyncio.run(scenario())


def test_photo_faces_disconnect_interrupts_sql_and_releases_connection(api_env, monkeypatch):
    started, stopped, closed = threading.Event(), threading.Event(), threading.Event()
    owner = api_env.service.catalog

    class ObservedCatalog(Catalog):
        def close(self):
            super().close()
            with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                self.connection.execute("SELECT 1")
            closed.set()

    monkeypatch.setattr(catalog_reads, "Catalog", ObservedCatalog)

    def slow_read(worker, asset_id):
        started.set()
        try:
            worker.read_one("WITH RECURSIVE n(x) AS (VALUES(0) UNION ALL SELECT x+1 FROM n WHERE x<1000000000) SELECT sum(x) FROM n")
        except sqlite3.OperationalError:
            stopped.set()
            raise
        raise AssertionError("read unexpectedly finished")

    monkeypatch.setattr(albums, "asset_faces", slow_read)
    class Request:
        app = None
        async def is_disconnected(self):
            return disconnected.is_set()

    async def scenario():
        nonlocal disconnected
        disconnected = asyncio.Event()
        monkeypatch.setattr(routes, "service_of", lambda request: api_env.service)
        request = Request()
        pending = asyncio.create_task(routes._disconnectable_catalog_read(request, albums.asset_faces, 1))
        assert await asyncio.to_thread(started.wait, 3)
        disconnected.set()
        response = await asyncio.wait_for(pending, 3)
        assert response.status_code == 499
        assert await asyncio.to_thread(stopped.wait, 3)
        assert await asyncio.to_thread(closed.wait, 3)
        assert await asyncio.wait_for(catalog_reads.run_catalog_read(owner, lambda worker: worker.read_one("SELECT 1")[0]), 3) == 1

    disconnected = None
    asyncio.run(scenario())


def test_scan_poll_single_job_matches_history_without_materializing_other_jobs(api_env):
    api_env.add_photo("scan.jpg")
    source_id = int(api_env.register_source()["source_id"])

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        starts = []
        for _ in range(3):
            response = await client.post(f"/api/v1/sources/{source_id}/scan", headers=api_env.post_headers(csrf))
            assert response.status_code == 202, response.text
            starts.append(response.json())
            assert await asyncio.to_thread(api_env.context.runner().wait_idle, 30)
        listed = await client.get("/api/v1/jobs", params={"source_id": source_id, "limit": 200})
        assert listed.status_code == 200
        old_rows = listed.json()["jobs"]
        job_id = starts[-1]["job_id"]
        detail = await client.get(f"/api/v1/jobs/{job_id}")
        assert detail.status_code == 200
        assert len(old_rows) == 3
        assert detail.json() == next(row for row in old_rows if row["job_id"] == job_id)
        assert detail.json()["state"] == "SUCCEEDED"
        assert detail.json()["scan"]["source_id"] == source_id
        missing = await client.get("/api/v1/jobs/999999999")
        assert missing.status_code == 404 and missing.json()["code"] == "JOB_NOT_FOUND"

    api_env.scenario(scenario)


def test_accepted_favorite_write_finishes_after_client_disconnect(api_env, monkeypatch):
    from photo_search.api import person_writes

    api_env.add_photo("favorite.jpg")
    source_id = api_env.register_source()["source_id"]
    api_env.scan(source_id)
    asset_id = api_env.first_asset_id()
    started, release, committed = threading.Event(), threading.Event(), threading.Event()
    original = person_writes._dispatch

    def held(service, operation, parameters):
        if operation != "favorite":
            return original(service, operation, parameters)
        started.set()
        if not release.wait(5):
            raise AssertionError("write was not released")
        result = original(service, operation, parameters)
        committed.set()
        return result

    monkeypatch.setattr(person_writes, "_dispatch", held)
    async def scenario(client):
        csrf = await api_env.authenticate(client)
        request = asyncio.create_task(client.put(f"/api/v1/assets/{asset_id}/favorite", headers=api_env.post_headers(csrf)))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
        finally:
            release.set()
        assert await asyncio.to_thread(committed.wait, 4)
        response = await client.get("/api/v1/favorites/states", params={"asset_ids": str(asset_id)})
        assert response.status_code == 200
        assert asset_id in response.json()["favorite_asset_ids"]
    api_env.scenario(scenario)


def test_slow_dimension_probe_does_not_block_health(api_env, monkeypatch):
    api_env.add_photo("dimensions.jpg", size=(80, 60))
    source_id = api_env.register_source()["source_id"]
    api_env.scan(source_id)
    asset_id = api_env.first_asset_id()
    with api_env.service.catalog.write() as connection:
        connection.execute("UPDATE assets SET width=NULL,height=NULL WHERE asset_id=?", (asset_id,))
    started, release, watchdog = threading.Event(), threading.Event(), threading.Event()
    original = routes.read_normalized_dimensions

    def slow(path):
        started.set()
        if not release.wait(3):
            watchdog.set()
        return original(path)

    monkeypatch.setattr(routes, "read_normalized_dimensions", slow)
    async def scenario(client):
        await api_env.authenticate(client)
        task = asyncio.create_task(client.get(f"/api/v1/assets/{asset_id}"))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            health = await asyncio.wait_for(client.get("/api/v1/health"), 1)
            assert health.status_code == 200 and not watchdog.is_set() and not task.done()
        finally:
            release.set()
            response = await task
        assert response.status_code == 200 and (response.json()["width"], response.json()["height"]) == (80, 60)
    api_env.scenario(scenario)


@pytest.mark.parametrize("kind", ["original", "preview"])
def test_cancelled_original_drains_worker_closes_handle_and_leaves_preview_slots(api_env, monkeypatch, kind):
    from photo_search import photo_export

    api_env.add_photo("cancel.jpg", size=(80, 60), color=(90, 100, 110))
    api_env.scan(api_env.register_source()["source_id"])
    asset_id = api_env.first_asset_id()
    opened, release = threading.Event(), threading.Event()
    streams = []
    original_open = photo_export.open_controlled

    def delayed_open(location):
        streams.append(original_open(location))
        opened.set()
        assert release.wait(5)
        return streams[-1]

    monkeypatch.setattr(photo_export, "open_controlled", delayed_open)

    async def scenario():
        class Request:
            app = api_env.app
            headers = {}
            method = "GET"
            query_params = {}

            async def is_disconnected(self):
                return False

        available = routes._ORIGINAL_IO_SLOTS._value
        preview = routes._MEDIA_CLASSIFY_SLOTS._value
        endpoint = routes.asset_original if kind == "original" else routes.asset_preview
        task = asyncio.create_task(endpoint(Request(), asset_id))
        try:
            assert await asyncio.to_thread(opened.wait, 3)
            task.cancel()
            await asyncio.sleep(0.05)
            assert not task.done()
            assert routes._ORIGINAL_IO_SLOTS._value == available - (kind == "original")
            assert routes._MEDIA_CLASSIFY_SLOTS._value == preview - (kind == "preview")
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 3)
        assert streams[0].closed
        assert routes._ORIGINAL_IO_SLOTS._value == available
        assert routes._MEDIA_CLASSIFY_SLOTS._value == preview

    asyncio.run(scenario())


def test_media_watcher_exits_even_if_disconnect_probe_swallows_cancel():
    entered = threading.Event()

    class Request:
        async def is_disconnected(self):
            entered.set()
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                return False

    async def scenario():
        result = await asyncio.wait_for(routes._request_media_call(
            Request(), asyncio.Semaphore(1), entered.wait, 2, worker_stop=routes._MediaStop(None)), 3)
        assert result

    asyncio.run(scenario())


def test_dimension_disconnect_keeps_slot_until_probe_ends(api_env, monkeypatch):
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    def slow(rows, asset_id, stop):
        started.set()
        assert release.wait(3)
        finished.set()
        return (80, 60)
    monkeypatch.setattr(routes, "_probe_detail_dimensions", slow)
    monkeypatch.setattr(routes, "_dimension_location_snapshot", lambda catalog, asset_id: ("sha", []))
    monkeypatch.setattr(routes, "_locations_may_use_raw", lambda rows, asset_id: False)

    async def scenario():
        disconnected = asyncio.Event()
        class Request:
            app = api_env.app
            async def is_disconnected(self):
                return disconnected.is_set()
        baseline = routes._detail_dimension_pending
        baseline_slots = routes._FACE_CROP_DECODE_SLOTS._value
        task = asyncio.create_task(routes._disconnectable_dimension_probe(Request(), api_env.service.catalog, 1, "sha"))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            disconnected.set()
            await asyncio.sleep(0.2)
            assert not task.done()
            task.cancel()
            await asyncio.sleep(0.05)
            assert not task.done()
            assert routes._detail_dimension_pending == baseline + 1
            assert routes._FACE_CROP_DECODE_SLOTS._value == baseline_slots - 1
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 3)
        assert finished.is_set() and routes._detail_dimension_pending == baseline
        assert routes._FACE_CROP_DECODE_SLOTS._value == baseline_slots
    asyncio.run(scenario())


def test_dimension_shutdown_cancels_all_tasks_but_retains_slot(api_env, monkeypatch):
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    def slow(rows, asset_id, stop):
        started.set()
        assert release.wait(3)
        finished.set()
        return (80, 60)
    monkeypatch.setattr(routes, "_probe_detail_dimensions", slow)
    monkeypatch.setattr(routes, "_dimension_location_snapshot", lambda catalog, asset_id: ("sha", []))
    monkeypatch.setattr(routes, "_locations_may_use_raw", lambda rows, asset_id: False)

    async def scenario():
        class Request:
            app = api_env.app
            async def is_disconnected(self):
                return False
        baseline = routes._detail_dimension_pending
        baseline_slots = routes._FACE_CROP_DECODE_SLOTS._value
        task = asyncio.create_task(routes._disconnectable_dimension_probe(Request(), api_env.service.catalog, 1, "sha"))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            for other in asyncio.all_tasks():
                if other is not asyncio.current_task():
                    other.cancel()
            await asyncio.sleep(0.1)
            assert not task.done()
            assert routes._detail_dimension_pending == baseline + 1
            assert routes._FACE_CROP_DECODE_SLOTS._value == baseline_slots - 1
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 3)
        assert finished.is_set() and routes._detail_dimension_pending == baseline
        assert routes._FACE_CROP_DECODE_SLOTS._value == baseline_slots
    asyncio.run(scenario())


def test_slow_place_package_io_does_not_block_health_or_catalog(api_env, monkeypatch):
    api_env.add_photo("background.jpg")
    source_id = api_env.register_source()["source_id"]
    started, release, watchdog = threading.Event(), threading.Event(), threading.Event()
    facts = {"dataset_id": "synthetic", "content_sha256": "a" * 64, "provider": "test",
             "pointer_revision": 1, "gps_revision": 1}
    monkeypatch.setattr(routes.place_albums, "_index_facts", lambda catalog: facts)
    monkeypatch.setattr(routes.place_choices, "choices", lambda *args, **kwargs: [])
    def slow(facts, data_root):
        started.set()
        if not release.wait(8):
            watchdog.set()
        return ({}, "stamp", "test", True)
    monkeypatch.setattr(routes.place_albums, "_index_from_facts", slow)
    async def scenario(client):
        csrf = await api_env.authenticate(client)
        task = asyncio.create_task(client.get("/api/v1/places/choices", params={"name": "x"}))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            health = await asyncio.wait_for(client.get("/api/v1/health"), 1)
            read = await asyncio.wait_for(catalog_reads.run_catalog_read(
                api_env.service.catalog, lambda worker: worker.read_one("SELECT 1")[0]), 1)
            assert health.status_code == 200 and read == 1 and not task.done() and not watchdog.is_set()
            scan = await client.post(f"/api/v1/sources/{source_id}/scan", headers=api_env.post_headers(csrf))
            assert scan.status_code == 202
            assert await asyncio.to_thread(api_env.context.runner().wait_idle, 5)
            assert not task.done() and not watchdog.is_set()
        finally:
            release.set()
            response = await task
        assert response.status_code == 200 and response.json()["choices"] == []
    api_env.scenario(scenario)


def test_dimension_does_not_publish_after_location_changes(api_env, monkeypatch):
    api_env.add_photo("changing.jpg", size=(80, 60))
    api_env.scan(api_env.register_source()["source_id"])
    asset_id = api_env.first_asset_id()
    with api_env.service.catalog.write() as connection:
        connection.execute("UPDATE assets SET width=NULL,height=NULL WHERE asset_id=?", (asset_id,))
    started, release = threading.Event(), threading.Event()
    original = routes._probe_detail_dimensions
    def held(rows, asset, stop):
        result = original(rows, asset, stop)
        started.set()
        assert release.wait(3)
        return result
    monkeypatch.setattr(routes, "_probe_detail_dimensions", held)
    async def scenario(client):
        await api_env.authenticate(client)
        task = asyncio.create_task(client.get(f"/api/v1/assets/{asset_id}"))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            with api_env.service.catalog.write() as connection:
                connection.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (asset_id,))
        finally:
            release.set()
        response = await task
        assert response.status_code == 200
        assert response.json()["width"] is None and response.json()["height"] is None
    api_env.scenario(scenario)


def test_place_package_switch_retries_and_gps_change_does_not(api_env, monkeypatch):
    facts_a = {"dataset_id": "a", "content_sha256": "a" * 64, "provider": "test", "pointer_revision": 1, "gps_revision": 1}
    facts_b = {"dataset_id": "b", "content_sha256": "b" * 64, "provider": "test", "pointer_revision": 2, "gps_revision": 1}
    sequence = iter([facts_a, facts_b, facts_b, {**facts_b, "gps_revision": 2}])
    loaded = []
    monkeypatch.setattr(routes.place_albums, "_index_facts", lambda catalog: next(sequence))
    def index(facts, data_root):
        loaded.append(facts["dataset_id"])
        return ({"id": facts["dataset_id"]}, "stamp", "test", True)
    monkeypatch.setattr(routes.place_albums, "_index_from_facts", index)
    monkeypatch.setattr(routes.place_choices, "choices", lambda *args, **kwargs: [kwargs["prepared_index"][0]])
    async def scenario(client):
        await api_env.authenticate(client)
        response = await client.get("/api/v1/places/choices", params={"name": "x"})
        assert response.status_code == 200 and response.json()["choices"] == [{"id": "b"}]
    api_env.scenario(scenario)
    assert loaded == ["a", "b"]


def test_concurrent_place_cold_reads_are_serialized(api_env, monkeypatch):
    facts = {"dataset_id": "a", "content_sha256": "a" * 64, "provider": "test", "pointer_revision": 1, "gps_revision": 1}
    started, release = threading.Event(), threading.Event()
    cache = {}
    expensive = []
    monkeypatch.setattr(routes.place_albums, "_index_facts", lambda catalog: facts)
    monkeypatch.setattr(routes.place_choices, "choices", lambda *args, **kwargs: [])
    def load(facts, data_root):
        if "ready" not in cache:
            expensive.append(1)
            started.set()
            assert release.wait(4)
            cache["ready"] = ({}, "stamp", "test", True)
        return cache["ready"]
    monkeypatch.setattr(routes.place_albums, "_index_from_facts", load)
    async def scenario(client):
        await api_env.authenticate(client)
        first = asyncio.create_task(client.get("/api/v1/places/choices", params={"name": "a"}))
        assert await asyncio.to_thread(started.wait, 3)
        second = asyncio.create_task(client.get("/api/v1/places/choices", params={"name": "b"}))
        try:
            await asyncio.sleep(0.1)
            health = await asyncio.wait_for(client.get("/api/v1/health"), 1)
            assert health.status_code == 200 and len(expensive) == 1
        finally:
            release.set()
        results = await asyncio.gather(first, second)
        assert [r.status_code for r in results] == [200, 200]
    api_env.scenario(scenario)
    assert len(expensive) == 1


def test_place_shutdown_retains_io_slot_until_thread_finishes(api_env, monkeypatch):
    facts = {"dataset_id": "a", "content_sha256": "a" * 64, "provider": "test", "pointer_revision": 1, "gps_revision": 1}
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    monkeypatch.setattr(routes.place_albums, "_index_facts", lambda catalog: facts)
    monkeypatch.setattr(routes, "context_of", lambda request: api_env.context)
    def slow(facts, data_root):
        started.set()
        assert release.wait(3)
        finished.set()
        return ({}, "stamp", "test", True)
    monkeypatch.setattr(routes.place_albums, "_index_from_facts", slow)
    async def scenario():
        class Request:
            app = api_env.app
            async def is_disconnected(self):
                return False
        baseline, slots = routes._place_choices_pending, routes._OCR_ARTIFACT_READ_SLOTS._value
        task = asyncio.create_task(routes._disconnectable_place_choices(
            Request(), api_env.service.catalog, api_env.data_root, "x"))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            for other in asyncio.all_tasks():
                if other is not asyncio.current_task():
                    other.cancel()
            await asyncio.sleep(0.1)
            assert not task.done()
            assert routes._place_choices_pending == baseline + 1
            assert routes._OCR_ARTIFACT_READ_SLOTS._value == slots - 1
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 3)
        assert finished.is_set() and routes._place_choices_pending == baseline
        assert routes._OCR_ARTIFACT_READ_SLOTS._value == slots
    asyncio.run(scenario())


def test_dimension_admission_is_bounded_before_catalog_read(api_env, monkeypatch):
    from photo_search.api.errors import ApiError
    monkeypatch.setattr(routes, "_detail_dimension_pending", routes._DETAIL_DIMENSION_MAX_PENDING)
    calls = []
    monkeypatch.setattr(routes, "run_catalog_read", lambda *args, **kwargs: calls.append(1))
    async def scenario():
        with pytest.raises(ApiError) as failure:
            await routes._disconnectable_dimension_probe(object(), api_env.service.catalog, 1, "sha")
        assert failure.value.code == "MEDIA_BUSY" and failure.value.status == 503
        assert calls == []
    asyncio.run(scenario())


def test_place_admission_is_bounded_before_catalog_read(api_env, monkeypatch):
    from photo_search.api.errors import ApiError
    monkeypatch.setattr(routes, "_place_choices_pending", routes._PLACE_CHOICES_MAX_PENDING)
    calls = []
    monkeypatch.setattr(routes, "run_catalog_read", lambda *args, **kwargs: calls.append(1))
    async def scenario():
        with pytest.raises(ApiError) as failure:
            await routes._disconnectable_place_choices(object(), api_env.service.catalog, api_env.data_root, "x")
        assert failure.value.code == "PLACE_CHOICES_BUSY" and failure.value.status == 503
        assert calls == []
    asyncio.run(scenario())


def test_queued_place_lookup_can_cancel_without_starting_file_io(api_env, monkeypatch):
    facts = {"dataset_id": "a", "content_sha256": "a" * 64, "provider": "test", "pointer_revision": 1, "gps_revision": 1}
    started, release = threading.Event(), threading.Event()
    calls = []
    monkeypatch.setattr(routes.place_albums, "_index_facts", lambda catalog: facts)
    monkeypatch.setattr(routes.place_choices, "choices", lambda *args, **kwargs: [])
    monkeypatch.setattr(routes, "context_of", lambda request: api_env.context)
    def slow(facts, data_root):
        calls.append(1)
        started.set()
        assert release.wait(3)
        return ({}, "stamp", "test", True)
    monkeypatch.setattr(routes.place_albums, "_index_from_facts", slow)
    async def scenario():
        class Request:
            app = api_env.app
            async def is_disconnected(self):
                return False
        baseline = routes._place_choices_pending
        first = asyncio.create_task(routes._disconnectable_place_choices(Request(), api_env.service.catalog, api_env.data_root, "a"))
        assert await asyncio.to_thread(started.wait, 3)
        second = asyncio.create_task(routes._disconnectable_place_choices(Request(), api_env.service.catalog, api_env.data_root, "b"))
        try:
            await asyncio.sleep(0.1)
            assert routes._place_choices_pending == baseline + 2
            second.cancel()
            with pytest.raises(asyncio.CancelledError):
                await second
            assert calls == [1] and routes._place_choices_pending == baseline + 1
        finally:
            release.set()
        assert (await first)["choices"] == []
        assert routes._place_choices_pending == baseline and calls == [1]
    asyncio.run(scenario())


def test_dimension_probe_revalidates_controlled_path_after_read(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from photo_search.api.errors import ApiError

    path = tmp_path / "photo.jpg"
    location = SimpleNamespace(location_id=1, source_id=1, relative_path="photo.jpg",
                               root_path=str(tmp_path), absolute_path=path, size=10, mtime_ns=20)
    seen = []
    monkeypatch.setattr(routes, "resolve_present_location_rows", lambda rows, asset_id: location)
    monkeypatch.setattr(routes, "read_normalized_dimensions", lambda selected: (80, 60))
    def refused(observed):
        seen.append(observed)
        raise ApiError("ACCESS_DENIED", "synthetic swapped path", status=403)
    monkeypatch.setattr(routes, "resolve_observed_location_row", refused)
    assert routes._probe_detail_dimensions([], 1) is None
    assert seen and seen[0]["relative_path"] == "photo.jpg" and seen[0]["root_path"] == str(tmp_path)


def test_thumbnail_reroutes_to_raw_lane_after_worker_detects_raw_fallback(api_env, monkeypatch):
    api_env.add_photo("ordinary.jpg")
    api_env.scan(api_env.register_source()["source_id"])
    asset_id = api_env.first_asset_id()
    real_worker = routes._generate_one_in_worker
    lanes = []

    def worker(service, asset, kind, stop, raw_lane):
        lanes.append(raw_lane)
        if not raw_lane:
            raise routes.ApiError("MEDIA_RAW_LANE_REQUIRED", "RAW_LANE_REQUIRED")
        return real_worker(service, asset, kind, stop, raw_lane)

    monkeypatch.setattr(routes, "_generate_one_in_worker", worker)
    async def scenario(client):
        await api_env.authenticate(client)
        response = await client.get(f"/api/v1/assets/{asset_id}/thumbnail")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("image/jpeg")
    api_env.scenario(scenario)
    assert lanes == [False, True]
