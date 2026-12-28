from __future__ import annotations

import hashlib
import shutil
import sqlite3
from pathlib import Path

import pytest
from httpx import AsyncClient
from p4_time_fixtures import migrations_upto

from photo_search.catalog import schema
from photo_search.catalog.errors import MIGRATION_FAILED, SCHEMA_TOO_NEW, CatalogError
from photo_search.catalog.migrate import migrate_database
from photo_search.catalog.sqlite_io import connect_rw, open_readonly


def _seed(catalog, source_id: int, asset_id: int, *, path: str, state: str = "ACTIVE", availability: str = "PRESENT") -> None:
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,?,?,?)",
            (asset_id, f"{asset_id:064x}", 8, asset_id, state),
        )
        connection.execute(
            "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,last_seen_scan_id,availability) "
            "VALUES(?,?,?,?,8,1,NULL,?)",
            (source_id, path, path.casefold(), asset_id, availability),
        )


def test_favorites_date_navigation_is_order_bound_and_bidirectional(api_env):
    from datetime import date, datetime

    from photo_search.taken_time.contract import parse_bound
    from photo_search.taken_time.effective_catalog import (
        backfill_batch,
        initialize_state,
        video_migration_batch,
    )

    root = api_env.tmp_path / "date-favorites"
    root.mkdir()
    source = int(api_env.register_source("date favorites", root)["source_id"])
    catalog = api_env.service.catalog
    for asset_id in range(1, 17):
        _seed(catalog, source, asset_id, path=f"{asset_id}.jpg")
    with catalog.write() as connection:
        connection.executemany("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES (?,?)",
                               [(i, 1_609_459_200_000 + i * 86_400_000) for i in range(1, 17)])
        connection.executemany("INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) VALUES (?,?,'EXIF_ORIGINAL','HIGH')",
                               [(i, parse_bound(f"{2000+i:04d}-01-01T12:00:00")) for i in range(1, 17)])
        initialize_state(connection, offset_minutes=0)
        while not backfill_batch(connection, now_ms=1)["complete"]:
            pass
        while not video_migration_batch(connection, now_ms=1)["complete"]:
            pass

    async def scenario(client):
        await api_env.authenticate(client)
        for order, requested in (("recent", "2021-01-08"), ("effective_desc", "2008-06-01")):
            params = {"order": order, "limit": 5}
            all_items, cursor = [], None
            while True:
                response = await client.get("/api/v1/favorites", params={**params, **({"cursor": cursor} if cursor else {})})
                assert response.status_code == 200, response.text
                body = response.json()
                all_items.extend(body["assets"])
                cursor = body["next_cursor"]
                if not cursor:
                    break
            def day(item):
                if order == "recent":
                    return datetime.fromtimestamp(item["favorited_at_ms"] / 1000).date().isoformat()
                return item["effective_time"]["value"][:10]
            span = await client.get("/api/v1/favorites", params={**params, "navigation_range": "true"})
            assert span.status_code == 200, span.text
            assert (span.json()["earliest"], span.json()["latest"]) == (min(map(day, all_items)), max(map(day, all_items)))
            if order in ("recent", "effective_desc"):
                summary = await client.get("/api/v1/favorites", params={**params, "navigation_range":"true", "position_summary":"true"})
                assert summary.status_code == 200, summary.text
                info = summary.json()
                assert info["position_total"] == len(all_items)
                for index in (0, 7, 15):
                    located = await client.get("/api/v1/favorites", params={**params, "seek_position":index, "position_revision":info["position_revision"]})
                    assert located.status_code == 200, located.text
                    result = located.json()
                    assert result["seek_asset_id"] == all_items[index]["asset_id"]
                    assert result["position_start"] + next(i for i, item in enumerate(result["assets"]) if item["asset_id"] == result["seek_asset_id"]) == index
                    start = result["position_start"]
                    if start:
                        assert result["previous_cursor"]
                        preceding = await client.get("/api/v1/favorites", params={**params, "before_cursor":result["previous_cursor"]})
                        assert preceding.status_code == 200, preceding.text
                        assert [item["asset_id"] for item in preceding.json()["assets"]] == [item["asset_id"] for item in all_items[max(0, start-5):start]]
                    if start + len(result["assets"]) < len(all_items):
                        following = await client.get("/api/v1/favorites", params={**params, "cursor":result["next_cursor"]})
                        assert following.status_code == 200, following.text
                        assert [item["asset_id"] for item in following.json()["assets"]] == [item["asset_id"] for item in all_items[start+len(result["assets"]):start+len(result["assets"])+5]]
                stale = await client.get("/api/v1/favorites", params={**params, "seek_position":0, "position_revision":"stale"})
                assert stale.status_code == 409
                wrong_order = "recent" if order == "effective_desc" else "effective_desc"
                wrong = await client.get("/api/v1/favorites", params={**params, "order":wrong_order, "seek_position":0, "position_revision":info["position_revision"]})
                assert wrong.status_code == 409
            sought = await client.get("/api/v1/favorites", params={**params, "seek_date": requested})
            assert sought.status_code == 200, sought.text
            page = sought.json()
            target = next(item for item in page["assets"] if item["asset_id"] == page["seek_asset_id"])
            distance = abs((date.fromisoformat(day(target)) - date.fromisoformat(requested)).days)
            assert distance == min(abs((date.fromisoformat(day(item)) - date.fromisoformat(requested)).days) for item in all_items)
            first = next(i for i, item in enumerate(all_items) if item["asset_id"] == page["assets"][0]["asset_id"])
            last = first + len(page["assets"])
            assert [item["asset_id"] for item in page["assets"]] == [item["asset_id"] for item in all_items[first:last]]
            if first:
                before = await client.get("/api/v1/favorites", params={**params, "before_cursor": page["previous_cursor"]})
                assert [item["asset_id"] for item in before.json()["assets"]] == [item["asset_id"] for item in all_items[max(0, first-5):first]]
            if last < len(all_items):
                after = await client.get("/api/v1/favorites", params={**params, "cursor": page["next_cursor"]})
                assert [item["asset_id"] for item in after.json()["assets"]] == [item["asset_id"] for item in all_items[last:last+5]]
    api_env.scenario(scenario)


def test_favorite_api_is_idempotent_revision_bound_and_index_driven(api_env, monkeypatch) -> None:
    source_path = api_env.tmp_path / "source"
    source_path.mkdir()
    source_id = int(api_env.register_source("favorites", source_path)["source_id"])
    _seed(api_env.service.catalog, source_id, 1, path="one.jpg")
    _seed(api_env.service.catalog, source_id, 2, path="two.jpg", availability="MISSING")
    _seed(api_env.service.catalog, source_id, 3, path="notes.txt")
    _seed(api_env.service.catalog, source_id, 5, path="retention.jpg", availability="MISSING")
    # Two locations still represent one content-addressed asset and one favorite.
    with api_env.service.catalog.write() as connection:
        connection.execute(
            "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,last_seen_scan_id,availability) "
            "VALUES(?,?,?,1,8,1,NULL,'PRESENT')",
            (source_id, "one-copy.jpg", "one-copy.jpg"),
        )

    import photo_search.favorites as favorites

    calls = []
    original_locations = favorites.locations_by_asset

    def counted_locations(catalog, ids):
        calls.append(tuple(ids))
        return original_locations(catalog, ids)

    monkeypatch.setattr(favorites, "locations_by_asset", counted_locations)

    async def scenario(client: AsyncClient):
        denied = await client.get("/api/v1/favorites")
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        csrf_denied = await client.put("/api/v1/assets/1/favorite", headers={"Origin": "http://127.0.0.1"})
        first_put = await client.put("/api/v1/assets/1/favorite", headers=headers)
        repeated_put = await client.put("/api/v1/assets/1/favorite", headers=headers)
        offline_put = await client.put("/api/v1/assets/2/favorite", headers=headers)
        text_put = await client.put("/api/v1/assets/3/favorite", headers=headers)
        inactive_put = await client.put("/api/v1/assets/999/favorite", headers=headers)
        states = await client.get("/api/v1/favorites/states", params=[("asset_ids", "1"), ("asset_ids", "2"), ("asset_ids", "999")])
        first_page = await client.get("/api/v1/favorites", params={"limit": 1})
        stale = await client.put("/api/v1/assets/5/favorite", headers=headers)
        stale_page = await client.get("/api/v1/favorites", params={"limit": 1, "cursor": first_page.json()["next_cursor"]})
        removed = await client.delete("/api/v1/assets/2/favorite", headers=headers)
        repeated_delete = await client.delete("/api/v1/assets/2/favorite", headers=headers)
        invalid_states = await client.get("/api/v1/favorites/states", params=[("asset_ids", "0")])
        oversized_states = await client.get("/api/v1/favorites/states", params=[("asset_ids", str(i)) for i in range(1, 102)])
        return locals()

    result = api_env.scenario(scenario)
    assert result["denied"].status_code == 401
    assert result["csrf_denied"].status_code == 403
    assert result["first_put"].json() == {"asset_id": 1, "is_favorite": True, "changed": True, "favorites_revision": 1}
    assert result["repeated_put"].json() == {"asset_id": 1, "is_favorite": True, "changed": False, "favorites_revision": 1}
    assert result["offline_put"].json()["changed"] is True
    assert result["text_put"].status_code == 404
    assert result["inactive_put"].status_code == 404
    assert result["states"].json() == {"favorite_asset_ids": [1, 2], "favorites_revision": 2}
    first = result["first_page"].json()
    assert first["assets"][0]["asset_id"] == 2  # same millisecond: stable asset_id tie-break
    assert first["assets"][0]["availability"] == "missing"
    assert first["assets"][0]["current_location"]["relative_path"] == "two.jpg"
    assert first["assets"][0]["current_location"]["availability"] == "MISSING"
    assert first["assets"][0]["current_location"]["source_display_name"]
    assert first["assets"][0]["favorited_at_ms"] == api_env.clock.ms
    assert first["has_more"] is True and first["next_cursor"]
    assert result["stale"].json()["favorites_revision"] == 3
    assert result["stale_page"].status_code == 409
    assert result["stale_page"].json()["code"] == "FAVORITES_REVISION_STALE"
    assert result["removed"].json()["changed"] is True
    assert result["repeated_delete"].json()["changed"] is False
    assert result["invalid_states"].status_code == 422
    assert result["oversized_states"].status_code == 422
    assert calls and all(len(ids) <= 1 for ids in calls)

    connection = api_env.service.catalog.connection
    plan = connection.execute(
        "EXPLAIN QUERY PLAN SELECT f.asset_id FROM asset_favorites AS f INDEXED BY idx_asset_favorites_recent "
        "JOIN assets AS a ON a.asset_id=f.asset_id WHERE a.state='ACTIVE' ORDER BY f.added_at_ms DESC, f.asset_id DESC LIMIT 51"
    ).fetchall()
    assert any("idx_asset_favorites_recent" in str(row["detail"]) for row in plan)

    from photo_search.library_retention import library_retention_preview
    retained = library_retention_preview(api_env.service.catalog, after_asset_id=4, limit=5)
    retention_item = next(item for item in retained["items"] if item["asset_id"] == 5)
    assert retention_item["has_human_or_protected_references"] is False
    assert "人工收藏" not in retention_item["reason"]


def test_catalog_backup_restore_preserves_favorite_row_and_revision(api_env) -> None:
    source_path = api_env.tmp_path / "source"
    source_path.mkdir()
    source_id = int(api_env.register_source("favorites", source_path)["source_id"])
    _seed(api_env.service.catalog, source_id, 1, path="one.jpg")
    from photo_search.favorites import set_favorite

    set_favorite(api_env.service.catalog, 1, favorite=True)
    revision = api_env.service.catalog.read_one(
        "SELECT value FROM metadata WHERE key='favorites_revision'"
    )["value"]
    root = api_env.data_root
    bundle, restored_root = api_env.tmp_path / "bundle", api_env.tmp_path / "restored"
    api_env.close()
    from photo_search.backup import create_backup, restore_backup

    create_backup(data_root=root, destination=bundle, stopped=True)
    restore_backup(bundle=bundle, data_root=restored_root)
    from photo_search.catalog.db import Catalog

    with Catalog.open(data_root=restored_root) as restored:
        assert restored.read_one("SELECT asset_id,added_at_ms FROM asset_favorites")["asset_id"] == 1
        assert restored.read_one("SELECT value FROM metadata WHERE key='favorites_revision'")["value"] == revision


def test_favorite_write_rolls_back_if_revision_update_fails(api_env) -> None:
    source_path = api_env.tmp_path / "source"
    source_path.mkdir()
    source_id = int(api_env.register_source("favorites", source_path)["source_id"])
    _seed(api_env.service.catalog, source_id, 1, path="one.jpg")
    catalog = api_env.service.catalog
    with catalog.write() as connection:
        connection.execute(
            "CREATE TRIGGER fail_favorite_revision BEFORE UPDATE OF value ON metadata "
            "WHEN OLD.key='favorites_revision' BEGIN SELECT RAISE(ABORT,'injected revision failure'); END"
        )
    from photo_search.favorites import set_favorite

    with pytest.raises(sqlite3.IntegrityError, match="injected revision failure"):
        set_favorite(catalog, 1, favorite=True)
    assert catalog.read_one("SELECT 1 FROM asset_favorites WHERE asset_id=1") is None
    assert catalog.read_one("SELECT value FROM metadata WHERE key='favorites_revision'")["value"] == "0"


def test_0034_migration_is_additive_backed_up_and_refuses_older_build(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "data"
    path = root / "catalog" / "catalog.db"
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 33)
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", migrations_upto(tmp_path, 33))
    migrate_database(path, data_root=root)
    connection = connect_rw(path)
    try:
        connection.execute(
            "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(9,?,9,9,'ACTIVE')",
            ("9" * 64,),
        )
    finally:
        connection.close()

    old = open_readonly(path)
    try:
        before_assets = [tuple(row) for row in old.execute("SELECT * FROM assets")]
        before_metadata = {str(row[0]): str(row[1]) for row in old.execute("SELECT key,value FROM metadata") if row[0] != "schema_version"}
    finally:
        old.close()

    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 34)
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", migrations_upto(tmp_path, 34))
    migrated = migrate_database(path, data_root=root)
    assert migrated.applied == (34,) and migrated.backup_path is not None
    backup = open_readonly(migrated.backup_path)
    try:
        assert int(backup.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()[0]) == 33
        assert backup.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='asset_favorites'").fetchone() is None
    finally:
        backup.close()
    current = open_readonly(path)
    try:
        assert [tuple(row) for row in current.execute("SELECT * FROM assets")] == before_assets
        metadata = {str(row[0]): str(row[1]) for row in current.execute("SELECT key,value FROM metadata")}
        assert {key: metadata[key] for key in before_metadata} == before_metadata
        assert metadata["favorites_revision"] == "0"
        assert current.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        current.close()
    assert migrate_database(path, data_root=root).applied == ()

    digest_before = hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 33)
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", migrations_upto(tmp_path, 33))
    with pytest.raises(CatalogError) as error:
        migrate_database(path, data_root=root)
    assert error.value.code == SCHEMA_TOO_NEW
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest_before


def test_0034_migration_failure_rolls_back(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "data"
    path = root / "catalog" / "catalog.db"
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 33)
    v33 = migrations_upto(tmp_path, 33)
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", v33)
    migrate_database(path, data_root=root)
    broken = tmp_path / "broken-migrations"
    shutil.copytree(migrations_upto(tmp_path, 34), broken)
    (broken / "0034_asset_favorites.sql").write_text("CREATE TABLE broken (", encoding="utf-8")
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 34)
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", broken)
    with pytest.raises(CatalogError) as error:
        migrate_database(path, data_root=root)
    assert error.value.code == MIGRATION_FAILED
    connection = open_readonly(path)
    try:
        assert int(connection.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()[0]) == 33
        assert connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='asset_favorites'").fetchone() is None
    finally:
        connection.close()


def test_video_favorites_are_writable_and_listed_with_capture_pagination(api_env):
    root = api_env.tmp_path / "mixed-favorites"
    root.mkdir()
    source_id = int(api_env.register_source("mixed", root)["source_id"])
    catalog = api_env.service.catalog
    for asset_id, path in ((1, "photo.jpg"), (2, "known.mp4"), (3, "unknown.mp4"), (4, "note.txt")):
        _seed(catalog, source_id, asset_id, path=path)
    with catalog.write() as db:
        db.execute("INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
                   "VALUES(1,1000,'EXIF_ORIGINAL','HIGH')")
        location = db.execute("SELECT location_id FROM file_locations WHERE asset_id=2").fetchone()[0]
        db.execute("INSERT INTO asset_video_metadata(asset_id,input_revision,location_id,probe_status,"
                   "video_codec,duration_ms,capture_time_sort,time_source,time_confidence,timezone_offset,"
                   "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,"
                   "processor_id,updated_at) VALUES(?,?,?,'READY','h264',1234,2000,'VIDEO_CONTAINER',"
                   "'HIGH',0,'ABSENT','ABSENT',?,'video-geofact-test',1,'video-poster@1',1)",
                   (2, f"{2:064x}", location, "a" * 64))

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        one = await client.put("/api/v1/assets/2/favorite", headers=headers)
        assert one.status_code == 200 and one.json()["is_favorite"]
        invalid = await client.post("/api/v1/favorites/batch", json={"asset_ids": [1, 4], "is_favorite": True}, headers=headers)
        assert invalid.status_code == 422
        states = await client.get("/api/v1/favorites/states", params=[("asset_ids", "1"), ("asset_ids", "2")])
        assert states.json()["favorite_asset_ids"] == [2]
        batch = await client.post("/api/v1/favorites/batch", json={"asset_ids": [1, 2, 3], "is_favorite": True}, headers=headers)
        assert batch.status_code == 200 and batch.json()["changed"] == 2
        recent = await client.get("/api/v1/favorites", params={"order": "recent"})
        by_id = {x["asset_id"]: x for x in recent.json()["assets"]}
        assert set(by_id) == {1, 2, 3}
        assert by_id[2]["media_type"] == "video" and by_id[2]["duration_ms"] == 1234
        assert by_id[3]["media_type"] == "video"
        found, cursor = [], None
        while True:
            params = {"order": "capture_desc", "limit": 1}
            if cursor:
                params["cursor"] = cursor
            page = await client.get("/api/v1/favorites", params=params)
            assert page.status_code == 200, page.text
            found.extend(x["asset_id"] for x in page.json()["assets"])
            cursor = page.json()["next_cursor"]
            if not cursor:
                break
        assert found == [2, 1, 3]
        from photo_search.catalog.video import media_asset_sql
        from photo_search.favorites import _capture_known_query
        photo_sql, photo_params = media_asset_sql(asset_alias="a")
        sql, params = _capture_known_query("EXIF_ORIGINAL", photo_sql=photo_sql, photo_params=photo_params,
                                          limit=3, after=(2000, 2), reverse=True, inclusive=True)
        details = " ".join(str(row["detail"]) for row in catalog.connection.execute("EXPLAIN QUERY PLAN " + sql, params)).upper()
        assert "IDX_ASSET_METADATA_CAPTURE" in details and "TEMP B-TREE" not in details
        anchors = {}
        for order, expected in (("recent", [3, 2, 1]), ("capture_desc", [2, 1, 3])):
            first = await client.get("/api/v1/favorites", params={"order": order, "limit": 2})
            assert first.status_code == 200, first.text
            first_body = first.json()
            anchors[order] = first_body["start_cursor"]
            assert [item["asset_id"] for item in first_body["assets"]] == expected[:2]
            second = await client.get("/api/v1/favorites", params={"order": order, "limit": 2,
                "cursor": first_body["next_cursor"]})
            assert [item["asset_id"] for item in second.json()["assets"]] == expected[2:]
            reverse = await client.get("/api/v1/favorites", params={"order": order, "limit": 2,
                "before_cursor": second.json()["start_cursor"]})
            assert reverse.status_code == 200, reverse.text
            assert [item["asset_id"] for item in reverse.json()["assets"]] == expected[:2]
            inclusive = await client.get("/api/v1/favorites", params={"order": order, "limit": 2,
                "before_anchor": second.json()["end_cursor"]})
            assert inclusive.status_code == 200, inclusive.text
            assert [item["asset_id"] for item in inclusive.json()["assets"]] == expected[1:]
            forward = await client.get("/api/v1/favorites", params={"order": order, "limit": 2,
                "anchor": first_body["start_cursor"]})
            assert [item["asset_id"] for item in forward.json()["assets"]] == expected[:2]
            invalid_cursor = await client.get("/api/v1/favorites", params={"order": order,
                "anchor": first_body["start_cursor"], "cursor": first_body["end_cursor"]})
            assert invalid_cursor.status_code == 422
        from photo_search.places.revision import bump_filter_revision
        with catalog.write() as connection:
            bump_filter_revision(connection, cause="TEST_FAVORITES_WINDOW", now_ms=catalog.now_ms())
        for order, stale_anchor in anchors.items():
            stale = await client.get("/api/v1/favorites", params={"order": order, "before_anchor": stale_anchor})
            assert stale.status_code == 409 and stale.json()["code"] == "FAVORITES_REVISION_STALE"
        removed = await client.delete("/api/v1/assets/2/favorite", headers=headers)
        assert removed.status_code == 200 and not removed.json()["is_favorite"]
        state = await client.get("/api/v1/favorites/states", params=[("asset_ids", "2")])
        assert state.json()["favorite_asset_ids"] == []
    api_env.scenario(scenario)


def test_effective_time_favorites_keyset_and_reverse(api_env):
    from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state

    root = api_env.tmp_path / "favorites-source"
    root.mkdir()
    source_id = int(api_env.register_source("favorites", root)["source_id"])
    for asset_id in range(1, 7):
        _seed(api_env.service.catalog, source_id, asset_id, path=f"{asset_id}.jpg")
    catalog = api_env.service.catalog
    with catalog.write() as connection:
        connection.executemany("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES (?,1)", [(i,) for i in range(1, 7)])
        initialize_state(connection, offset_minutes=0)
        backfill_batch(connection, now_ms=1)
        backfill_batch(connection, now_ms=2)
        connection.execute("UPDATE asset_effective_times SET effective_time_sort=CASE WHEN asset_id>=5 THEN NULL ELSE 100+asset_id%2 END, "
                           "effective_time_source=CASE WHEN asset_id>=5 THEN 'UNKNOWN' ELSE 'FILE_MTIME' END")
    async def scenario(client):
        await api_env.authenticate(client)
        query = {"order": "effective_desc", "limit": 2}
        first = await client.get("/api/v1/favorites", params=query)
        assert first.status_code == 200, first.text
        second = await client.get("/api/v1/favorites", params={**query, "cursor": first.json()["next_cursor"]})
        assert second.status_code == 200, second.text
        third = await client.get("/api/v1/favorites", params={**query, "cursor": second.json()["next_cursor"]})
        assert third.status_code == 200, third.text
        assert [x["asset_id"] for body in (first, second, third) for x in body.json()["assets"]] == [3,1,4,2,6,5]
        previous = await client.get("/api/v1/favorites", params={**query, "before_cursor": third.json()["start_cursor"]})
        assert [x["asset_id"] for x in previous.json()["assets"]] == [4,2]
        assert first.json()["assets"][0]["effective_time"]["source"] == "FILE_MTIME"
    api_env.scenario(scenario)
