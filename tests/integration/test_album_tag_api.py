"""CLI-only integration checks for person and place timeline tag filters."""

import pytest
from p2_search_fixtures import assign_place, install_source_places
from p3_persons_page_fixtures import add_link, add_person, seed_library
from tag_search_fixtures import personal

from photo_search.tags import album, decide, library_identity
from photo_search.tags.browse import _decode, _encode
from photo_search.taken_time.contract import civil_key
from photo_search.taken_time.effective_catalog import (
    backfill_batch,
    initialize_state,
    video_migration_batch,
)

BASE = "/api/v1/timeline/"
BOXES = [(15, 15, 90, 90), (150, 30, 250, 130)]


def albums(env):
    cat = env.service.catalog
    data = list(seed_library(env, {f"{i}.jpg": BOXES for i in range(8)}).values())
    ids = [item["asset_id"] for item in data]
    person = add_person(cat, name="同学")
    other = add_person(cat, name="同事")
    city = install_source_places(cat)["tokyo"]
    for index, item in enumerate(data):
        add_link(cat, item["faces"][0], person if index < 6 else other)
        add_link(cat, item["faces"][1], person if not index else other)
        if index >= 2:
            assign_place(cat, asset_id=item["asset_id"], place_id=city, request_id=f"place-{index}")
    with cat.write() as db:
        initialize_state(db, offset_minutes=0)
        while not backfill_batch(db, now_ms=1)["complete"]:
            pass
        while not video_migration_batch(db, now_ms=2)["complete"]:
            pass
        for index, asset in enumerate(ids):
            db.execute(
                "UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='CAPTURE' WHERE asset_id=?",
                (civil_key(2020 + index, 1, 1), asset),
            )
    selected = personal(cat, "旅行", ids[:5] + ids[6:7])
    personal(cat, "自行车", ids[3:5])
    return (
        ids,
        selected,
        [
            {"kind": "person", "person_id": person},
            {"kind": "place", "place_kind": "city", "place_key": str(city)},
            {"kind": "person", "person_id": other},
        ],
    )


async def get(client, endpoint, params, status=200):
    response = await client.get(BASE + endpoint, params=params)
    assert response.status_code == status, response.text[:500]
    return response.json()


@pytest.mark.parametrize("index", [0, 1], ids=["person", "place"])
@pytest.mark.parametrize("basis", ["library", "effective"])
def test_album_tag_pages_periods_and_position_share_one_scope(api_env, monkeypatch, index, basis):
    ids, tag, scopes = albums(api_env)
    expected = set(ids[:5] if index == 0 else ids[2:5] + ids[6:7])
    scope = scopes[index]
    calls = []
    original = album._summaries

    def count(*args):
        calls.append(1)
        return original(*args)

    monkeypatch.setattr(album, "_summaries", count)

    async def scenario(client):
        await api_env.authenticate(client)
        base = {**scope, "time_basis": basis}
        unfiltered = await get(client, "assets", {**base, "limit": 1})
        assert unfiltered["next_cursor"]
        assert (await get(client, "periods", base))["counts"]["effective_total"] == 6
        assert not calls
        options = await get(client, "album-tags", scope)
        first, second = options["items"]
        assert (first["tag_id"], first["count"], second["count"]) == (tag, len(expected), 2)
        selected = {**base, "album_tag_key": first["album_tag_key"]}
        periods = await get(client, "periods", selected)
        assert periods["counts"]["effective_total"] == len(expected)
        assert periods["scope"]["album_tag_key"] == first["album_tag_key"]
        page = await get(client, "assets", {**selected, "limit": 2})
        rows = list(page["assets"])
        cursor = page["next_cursor"]
        while page["has_more"]:
            page = await get(
                client, "assets", {**selected, "limit": 2, "cursor": page["next_cursor"]}
            )
            rows.extend(page["assets"])
            assert len(rows) <= len(expected)
        assert {row["asset_id"] for row in rows} == expected
        assert all(row["thumbnail_url"].endswith("/cached-thumbnail") for row in rows)
        assert unfiltered["assets"][0]["thumbnail_url"].endswith("/thumbnail")
        before = await get(
            client, "assets", {**selected, "before_cursor": rows[2]["anchor"], "limit": 2}
        )
        assert [row["asset_id"] for row in before["assets"]] == [
            row["asset_id"] for row in rows[:2]
        ]
        info = await get(
            client, "assets", {**selected, "navigation_range": True, "position_summary": True}
        )
        assert info["position_total"] == len(expected)
        position = {
            "seek_position": 1,
            "position_revision": info["position_revision"],
            "position_read_version": info["read_version"],
        }
        located = await get(client, "assets", {**selected, **position})
        assert located["seek_asset_id"] == rows[1]["asset_id"]
        day = await get(client, "assets", {**selected, "seek_date": info["latest"]})
        assert day["seek_asset_id"] in expected
        assert calls == [1], "the unchanged snapshot must not recount on every navigation request"
        await get(client, "assets", {**base, **position}, 409)
        await get(client, "assets", {**selected, "cursor": unfiltered["next_cursor"]}, 409)
        await get(client, "assets", {**base, "cursor": cursor}, 409)
        await get(
            client,
            "assets",
            {**base, "album_tag_key": second["album_tag_key"], "cursor": cursor},
            409,
        )
        for wrong in (scopes[1 - index], scopes[2]):
            await get(client, "periods", {**wrong, "album_tag_key": first["album_tag_key"]}, 409)
        cat = api_env.service.catalog
        decide(
            cat,
            library_identity(cat.connection),
            tag_id=tag,
            asset_ids=ids[2:3],
            action="RESTORE",
            expected_version=1,
            request_id="remove",
        )
        for endpoint in ("periods", "assets"):
            await get(client, endpoint, selected, 409)
        new = await get(client, "album-tags", scope)
        assert new["items"][0]["count"] == len(expected) - 1
        assert new["items"][0]["album_tag_key"] != first["album_tag_key"]
        assert (await get(client, "periods", base))["counts"]["effective_total"] == 6

    api_env.scenario(scenario)


def test_album_tag_options_scope_auth_and_disabled_preview(api_env, monkeypatch):
    _, _, scopes = albums(api_env)

    async def scenario(client):
        assert (await client.get(BASE + "album-tags", params=scopes[0])).status_code == 401
        await api_env.authenticate(client)
        for invalid in (
            {"kind": "all"},
            {"kind": "collection", "collection_id": 1},
            {"kind": "person"},
            {"kind": "place"},
            {**scopes[1], "person_id": 1},
            {**scopes[0], "source_id": 1},
            {**scopes[0], "person_id": 2**63},
        ):
            await get(client, "album-tags", invalid, 422)
        key = (await get(client, "album-tags", scopes[0]))["items"][0]["album_tag_key"]
        foreign = _decode(key)
        foreign[1] = "different-library"
        for endpoint in ("periods", "assets"):
            await get(client, endpoint, {**scopes[0], "album_tag_key": _encode(foreign)}, 409)
            await get(
                client, endpoint, {"kind": "person", "person_id": 2**63, "album_tag_key": key}, 422
            )
            await get(client, endpoint, {"kind": "all", "album_tag_key": key}, 422)
            await get(client, endpoint, {**scopes[0], "album_tag_key": "invalid"}, 422)
            await get(
                client, endpoint, {**scopes[0], "album_tag_key": key, "tag_key": "conflict"}, 422
            )
        monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
        await get(client, "album-tags", scopes[0], 404)
        for endpoint in ("periods", "assets"):
            await get(client, endpoint, {**scopes[0], "album_tag_key": key}, 404)
            await get(client, endpoint, scopes[0])

    api_env.scenario(scenario)


def test_small_album_does_not_expand_a_popular_tag_across_the_library(api_env):
    from photo_search.api.timeline import _scope

    ids, tag, scopes = albums(api_env)
    cat = api_env.service.catalog
    with cat.write() as db:
        db.executemany(
            "INSERT INTO assets(sha256,byte_size,created_at) VALUES(?,1,1)",
            ((f"{i:064x}",) for i in range(6000)),
        )
        source = db.execute("SELECT source_id FROM source_roots").fetchone()[0]
        db.execute(
            "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
            "SELECT ?,asset_id||'.png',asset_id||'.png',asset_id,1,1,'PRESENT' FROM assets WHERE asset_id>?",
            (source, max(ids)),
        )
        db.execute(
            "INSERT INTO asset_tags(asset_id,tag_id,source,decision) "
            "SELECT asset_id,?,'USER','INCLUDE' FROM assets WHERE asset_id>?",
            (tag, max(ids)),
        )

    with cat.read_snapshot() as db:
        where, params, binding = _scope(cat, "person", None, scopes[0]["person_id"], None)
        observed = []
        db.set_trace_callback(observed.append)
        try:
            items = album.options(db, where, params, binding)["items"]
        finally:
            db.set_trace_callback(None)
        assert items[0]["count"] == 5
        (aggregation,) = [q for q in observed if "WITH album AS MATERIALIZED" in q]
        plan = [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + aggregation)]
        # Both USER and MACHINE probes must start from the album; no batch-wide coverage scan.
        assert sum("idx_asset_tags_asset (asset_id=?)" in line for line in plan) == 2, plan
        assert any(
            "SEARCH c " in line and "asset_id=?" in line and "batch_id=?" in line for line in plan
        ), plan
        sql, args, _ = album.scope(db, items[0]["album_tag_key"], where, params, binding)
        query = "SELECT a.asset_id FROM assets a WHERE " + where + " AND " + sql
        plan = [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + query, params + args)]
        assert (
            sum("idx_asset_tags_asset (asset_id=? AND tag_id=?)" in line for line in plan) == 2
        ), plan
        assert {r[0] for r in db.execute(query, params + args)} == set(ids[:5])
