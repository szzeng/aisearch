from __future__ import annotations

import asyncio

from httpx import AsyncClient
from p3_persons_page_fixtures import seed_library


def test_home_and_ordinary_browse_do_not_start_memories(api_env) -> None:
    async def scenario(client: AsyncClient) -> None:
        await api_env.authenticate(client)
        assert api_env.context._memories_runner is None
        home = await client.get("/")
        assert home.status_code == 200
        browse = await client.get("/api/v1/assets", params={"limit": 1})
        assert browse.status_code == 200, browse.text
        assert api_env.context._memories_runner is None

        memories = await client.get("/api/v1/memories/cards")
        assert memories.status_code == 200, memories.text
        assert api_env.context._memories_runner is not None

    api_env.scenario(scenario)
    runner = api_env.context._memories_runner
    assert runner is not None and runner.wait_idle()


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
    asyncio.run(scenario())
