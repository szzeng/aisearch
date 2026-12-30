from __future__ import annotations

import asyncio
import datetime as dt
import threading

import pytest
from httpx import AsyncClient
from p3_persons_page_fixtures import seed_library

from photo_search.api import memories
from photo_search.taken_time.contract import civil_key


def test_home_and_ordinary_browse_do_not_start_memories(api_env) -> None:
    async def scenario(client: AsyncClient) -> None:
        await api_env.authenticate(client)
        assert api_env.context._memories_cache is None
        home = await client.get("/")
        assert home.status_code == 200
        browse = await client.get("/api/v1/assets", params={"limit": 1})
        assert browse.status_code == 200, browse.text
        assert api_env.context._memories_cache is None

        memories = await client.get("/api/v1/memories/cards", params={"memory_type": "day"})
        assert memories.status_code == 200, memories.text
        assert api_env.context._memories_cache is not None

    api_env.scenario(scenario)
    assert api_env.context._memories_cache is not None


def _seed_dated_memory(api_env, monkeypatch):
    monkeypatch.setattr(memories, "_service_day", lambda: dt.date(2026, 10, 23))
    seeded = seed_library(api_env, {"dated.jpg": []})
    asset_id = int(seeded["dated.jpg"]["asset_id"])
    with api_env.service.catalog.write() as conn:
        conn.execute(
            "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
            "VALUES(?,?,'EXIF_ORIGINAL','HIGH') ON CONFLICT(asset_id) DO UPDATE SET "
            "taken_at_sort=excluded.taken_at_sort,time_source=excluded.time_source,time_confidence=excluded.time_confidence",
            (asset_id, civil_key(2025, 10, 23, 12)),
        )
    return asset_id


@pytest.mark.parametrize("phase", ["load", "write"])
def test_slow_cache_disk_io_does_not_occupy_catalog_workers(api_env, monkeypatch, phase):
    asset_id = _seed_dated_memory(api_env, monkeypatch)
    entered, release = threading.Event(), threading.Event()

    async def scenario(client):
        await api_env.authenticate(client)
        owner, operation = ((memories.MemoriesCache, "_load_persistent") if phase == "load"
                            else (memories.os, "fsync"))
        original = getattr(owner, operation)

        def slow(*args):
            entered.set()
            assert release.wait(5)
            return original(*args)

        monkeypatch.setattr(owner, operation, slow)
        cards = asyncio.create_task(client.get("/api/v1/memories/cards", params={"memory_type": "day"}))
        preview = asyncio.create_task(client.get("/api/v1/memories/preview",
                                                 params={"memory_type": "month", "year": 2025}))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            timeline = await asyncio.wait_for(client.get("/api/v1/timeline/assets"), 2)
            assert timeline.status_code == 200, timeline.text
            if phase == "write":
                await asyncio.wait_for(asyncio.shield(asyncio.gather(cards, preview)), 2)
            else:
                cards.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await cards
                cards = asyncio.create_task(client.get("/api/v1/memories/cards", params={"memory_type": "day"}))
        finally:
            release.set()
            card_result, preview_result = await asyncio.gather(cards, preview)
        assert card_result.json()["cards"]["day"][0]["cover_asset_id"] == asset_id
        assert preview_result.json()["assets"][0]["asset_id"] == asset_id

    api_env.scenario(scenario)


def test_memory_cache_shutdown_retains_lease_until_disk_write_finishes(api_env, monkeypatch):
    from photo_search.runtime.data_root_lease import DataRootLeaseBusy, acquire_data_root_lease

    _seed_dated_memory(api_env, monkeypatch)
    entered, release = threading.Event(), threading.Event()
    original = memories.os.fsync

    def slow_cache_sync(fd):
        if threading.current_thread().name.startswith("memories-cache"):
            entered.set()
            assert release.wait(5)
        return original(fd)

    monkeypatch.setattr(memories.os, "fsync", slow_cache_sync)

    async def scenario(client):
        try:
            async with api_env.app.router.lifespan_context(api_env.app):
                await api_env.authenticate(client)
                cards = await client.get("/api/v1/memories/cards", params={"memory_type": "day"})
                assert cards.status_code == 200
                assert await asyncio.to_thread(entered.wait, 2)
            with pytest.raises(DataRootLeaseBusy):
                acquire_data_root_lease(api_env.data_root)
        finally:
            release.set()
        assert await asyncio.to_thread(api_env.context._shutdown_complete.wait, 3)
        for _ in range(100):
            try:
                lease = acquire_data_root_lease(api_env.data_root)
            except DataRootLeaseBusy:
                await asyncio.sleep(0.01)
            else:
                lease.close()
                return
        pytest.fail("cache writer finished but the application retained the data-root lease")

    api_env.scenario(scenario)


def test_memories_save_rechecks_stale_members_without_partial_collection(api_env) -> None:
    seeded = seed_library(api_env, {"selected.jpg": [], "stale.jpg": []})
    asset_ids = [int(item["asset_id"]) for item in seeded.values()]
    stale_id = asset_ids[-1]
    with api_env.service.catalog.write() as connection:
        connection.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (stale_id,))
    before = int(api_env.service.catalog.read_one("SELECT COUNT(*) FROM photo_collections")[0])

    async def scenario(client: AsyncClient) -> None:
        csrf = await api_env.authenticate(client)
        response = await client.post("/api/v1/photo-collections", headers=api_env.post_headers(csrf), json={
            "name": "Stale memory selection", "create_request_id": "memories-stale-save",
            "asset_ids": asset_ids, "require_present": True,
        })
        assert response.status_code == 409, response.text
        assert int(api_env.service.catalog.read_one("SELECT COUNT(*) FROM photo_collections")[0]) == before
        assert api_env.service.catalog.read_one(
            "SELECT 1 FROM photo_collections WHERE create_request_id='memories-stale-save'"
        ) is None

    api_env.scenario(scenario)


def test_memories_save_idempotency_does_not_reuse_collection_without_present_images(api_env) -> None:
    seeded = seed_library(api_env, {"selected.jpg": [], "stale.jpg": []})
    asset_ids = [int(item["asset_id"]) for item in seeded.values()]
    stale_id = asset_ids[-1]
    with api_env.service.catalog.write() as connection:
        connection.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (stale_id,))
    before = int(api_env.service.catalog.read_one("SELECT COUNT(*) FROM photo_collections")[0])

    async def scenario(client: AsyncClient) -> None:
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        base = {"name": "Existing ordinary save", "create_request_id": "memories-present-replay",
                "asset_ids": asset_ids}
        existing = await client.post("/api/v1/photo-collections", headers=headers, json=base)
        assert existing.status_code == 200, existing.text
        replay = await client.post("/api/v1/photo-collections", headers=headers,
                                   json={**base, "require_present": True})
        assert replay.status_code == 409, replay.text
        assert int(api_env.service.catalog.read_one("SELECT COUNT(*) FROM photo_collections")[0]) == before + 1

    api_env.scenario(scenario)


def test_memories_timeline_api_returns_full_indexed_photo_set(api_env, monkeypatch):
    import datetime as dt

    from p4_time_fixtures import write_exif_jpeg

    from photo_search.api import memories

    monkeypatch.setattr(memories, "_service_day", lambda: dt.date(2026, 10, 23))
    for number in range(3):
        write_exif_jpeg(api_env.library / f"memory-timeline-{number}.jpg",
                        original=f"{2010 + number}:10:23 12:00:00",
                        color=(30 + number * 60, 50, 80))
    source = api_env.register_source()
    api_env.scan(int(source["source_id"]))
    # Scanning registers files; this fixture explicitly supplies the trusted
    # metadata normally populated by the capture-time processing stage.
    from photo_search.taken_time.contract import civil_key
    with api_env.service.catalog.write() as conn:
        rows = conn.execute("SELECT asset_id FROM assets ORDER BY asset_id").fetchall()
        for number, row in enumerate(rows):
            conn.execute("INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
                         "VALUES(?,?,'EXIF_ORIGINAL','HIGH') ON CONFLICT(asset_id) DO UPDATE SET "
                         "taken_at_sort=excluded.taken_at_sort,time_source=excluded.time_source,time_confidence=excluded.time_confidence",
                         (int(row[0]), civil_key(2010 + number, 10, 23, 12)))

    async def scenario():
        async with api_env.client() as client:
            await api_env.authenticate(client)
            home = await client.get("/")
            assert home.status_code == 200
            assert 'id="memories-mode-cards"' in home.text
            assert 'id="memories-mode-timeline"' in home.text
            assert 'id="memories-timeline"' in home.text
            first = await client.get("/api/v1/timeline/assets", params={"memory_type": "day", "limit": 2})
            assert first.status_code == 200, first.text
            page = first.json()
            assert len(page["assets"]) == 2 and page["next_cursor"]
            second = await client.get("/api/v1/timeline/assets", params={"memory_type": "day", "limit": 2, "cursor": page["next_cursor"]})
            assert second.status_code == 200, second.text
            assert len(second.json()["assets"]) == 1 and second.json()["next_cursor"] is None
            assert len({x["asset_id"] for x in page["assets"] + second.json()["assets"]}) == 3
            span = await client.get("/api/v1/timeline/assets", params={"memory_type":"day", "navigation_range":"true"})
            assert span.status_code == 200, span.text
            assert (span.json()["earliest"], span.json()["latest"]) == ("2010-10-23", "2012-10-23")
            positioned = await client.get("/api/v1/timeline/assets", params={"memory_type":"day", "seek_date":"2011-10-23", "limit":1})
            assert positioned.status_code == 200, positioned.text
            selected = positioned.json()
            assert selected["assets"][0]["display_time"].startswith("2011-10-23")
            assert selected["previous_cursor"] and selected["next_cursor"]
            newer = await client.get("/api/v1/timeline/assets", params={"memory_type":"day", "before_cursor":selected["previous_cursor"], "limit":1})
            older = await client.get("/api/v1/timeline/assets", params={"memory_type":"day", "cursor":selected["next_cursor"], "limit":1})
            assert newer.json()["assets"][0]["display_time"].startswith("2012-10-23")
            assert older.json()["assets"][0]["display_time"].startswith("2010-10-23")
            cards = await client.get("/api/v1/memories/cards", params={"memory_type": "day"})
            assert cards.status_code == 200, cards.text
            preview = await client.get("/api/v1/memories/preview", params={"memory_type": "day", "year": 2012})
            assert preview.status_code == 200, preview.text
            bounds = preview.json()["all_range"]
            scoped = {"memory_range": "true", **bounds}
            all_page = await client.get("/api/v1/timeline/assets", params=scoped)
            periods = await client.get("/api/v1/timeline/periods", params=scoped)
            assert all_page.status_code == periods.status_code == 200
            assert {item["asset_id"] for item in all_page.json()["assets"]} == {item["asset_id"] for item in preview.json()["assets"]}
            assert periods.json()["counts"]["effective_total"] == 1
    asyncio.run(scenario())


def test_memory_route_maps_actual_busy_to_retryable_error(monkeypatch):
    import sqlite3
    from types import SimpleNamespace

    import pytest

    from photo_search.api import routes
    from photo_search.api.errors import ApiError

    async def busy(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")
    class Request:
        async def is_disconnected(self):
            return False
    monkeypatch.setattr(routes, "run_catalog_read", busy)
    monkeypatch.setattr(routes, "service_of", lambda _r: SimpleNamespace(catalog=object()))
    with pytest.raises(ApiError) as error:
        asyncio.run(routes._memory_disconnectable_read(Request(), lambda _: None))
    assert error.value.status == 503 and error.value.code == "MEMORIES_DATABASE_BUSY"


def test_memory_route_disconnect_cancels_catalog_read(monkeypatch):
    from types import SimpleNamespace

    from photo_search.api import routes
    started, cancelled = asyncio.Event(), asyncio.Event()
    async def blocked(*_args, **_kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    class Request:
        async def is_disconnected(self):
            await started.wait()
            return True
    monkeypatch.setattr(routes, "run_catalog_read", blocked)
    monkeypatch.setattr(routes, "service_of", lambda _r: SimpleNamespace(catalog=object()))
    result = asyncio.run(routes._memory_disconnectable_read(Request(), lambda _: None))
    assert result.status_code == 499 and cancelled.is_set()


def test_position_route_disconnect_cancels_catalog_read(monkeypatch):
    from types import SimpleNamespace

    from photo_search.api import routes
    started, cancelled = asyncio.Event(), asyncio.Event()
    async def blocked(*_args, **_kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    class Request:
        async def is_disconnected(self):
            await started.wait()
            return True
    monkeypatch.setattr(routes, "run_catalog_read", blocked)
    monkeypatch.setattr(routes, "service_of", lambda _r: SimpleNamespace(catalog=object()))
    result = asyncio.run(routes._memory_disconnectable_read(Request(), lambda _: None, map_memory_busy=False))
    assert result.status_code == 499 and cancelled.is_set()


def test_position_filter_disconnect_cancels_search_worker(monkeypatch):
    from types import SimpleNamespace

    from photo_search.api import routes
    started, cancelled = asyncio.Event(), asyncio.Event()
    async def blocked(*_args, **_kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    class Request:
        async def is_disconnected(self):
            await started.wait()
            return True
    monkeypatch.setattr(routes, "run_catalog_search", blocked)
    monkeypatch.setattr(routes, "service_of", lambda _r: SimpleNamespace(catalog=object()))
    result = asyncio.run(routes._disconnectable_search(Request(), lambda _: None))
    assert result.status_code == 499 and cancelled.is_set()


def test_application_close_cancels_inflight_memories_and_releases_workers(api_env, monkeypatch):
    import datetime as dt
    import threading

    import pytest

    from photo_search.api import memories
    from photo_search.api.catalog_reads import _workers
    from photo_search.taken_time.contract import civil_key

    seeded = seed_library(api_env, {"memory-close.jpg": []})
    asset_id = int(next(iter(seeded.values()))["asset_id"])
    with api_env.service.catalog.write() as connection:
        connection.execute("INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) VALUES(?,?,'EXIF_ORIGINAL','HIGH') ON CONFLICT(asset_id) DO UPDATE SET taken_at_sort=excluded.taken_at_sort,time_source=excluded.time_source,time_confidence=excluded.time_confidence", (asset_id, civil_key(2025, 10, 23)))
    started = threading.Event()
    def wait_for_cancel(_connection, _year, *_args, cancelled=None, **_kwargs):
        started.set()
        assert cancelled is not None and cancelled.wait(3)
        raise memories.MemoriesCancelled()
    monkeypatch.setattr(memories, "_day_candidates", wait_for_cancel)
    owner = api_env.context.service().catalog
    pool = _workers(owner)
    cache = api_env.context.memories_cache()
    future, _ = pool.submit(cache.card_state, (), {"memory_type": "day", "now": dt.date(2026, 10, 23)}, projection=False)
    assert started.wait(3)
    assert api_env.context.close()
    with pytest.raises(memories.MemoriesCancelled):
        future.result(timeout=2)
    assert not pool._requests
    assert all(not thread.is_alive() for thread in pool._executor._threads)


def test_memory_timeline_routes_use_disconnectable_catalog_reads(api_env, monkeypatch):
    from photo_search.api import routes
    calls = []
    original = routes._memory_disconnectable_read
    async def observed(request, query, **kwargs):
        calls.append((query.__name__, kwargs.get("memory_type"), kwargs.get("memory_range")))
        return await original(request, query, **kwargs)
    monkeypatch.setattr(routes, "_memory_disconnectable_read", observed)
    async def scenario(client):
        await api_env.authenticate(client)
        assert (await client.get("/api/v1/timeline/assets", params={"memory_type": "day"})).status_code == 200
        bounds = {"memory_range": "true", "capture_from": "2025-10-23", "capture_to_exclusive": "2025-10-24"}
        assert (await client.get("/api/v1/timeline/assets", params=bounds)).status_code == 200
        assert (await client.get("/api/v1/timeline/periods", params=bounds)).status_code == 200
        assert (await client.get("/api/v1/timeline/assets")).status_code == 200
        assert (await client.get("/api/v1/timeline/periods")).status_code == 200
        assert (await client.get("/api/v1/timeline/assets", params={"navigation_range":"true", "position_summary":"true"})).status_code == 200
    api_env.scenario(scenario)
    assert calls == [("timeline_page", "day", False), ("timeline_page", None, True),
                     ("timeline_periods", None, True), ("timeline_page", None, False)]
