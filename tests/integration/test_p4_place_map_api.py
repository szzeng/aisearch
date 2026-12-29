"""Synthetic GPS membership, pagination, antimeridian and revision coverage for MAP."""

from __future__ import annotations

import json
import os
from datetime import datetime

from photo_search.taken_time import contract as time_contract


def _seed_map(api_env, count: int = 20) -> None:
    for index in range(count):
        api_env.add_photo(
            f"map/photo-{index:03}.jpg",
            size=(32, 24),
            color=((index * 47) % 256, (index * 83) % 256, (index * 121) % 256),
        )
    source = api_env.service.register_source(display_name="map fixture", root_path=api_env.library)
    api_env.service.run_scan(source["source_id"])
    catalog = api_env.service.catalog
    rows = catalog.read_all(
        "SELECT a.asset_id,a.sha256,MIN(l.location_id) AS location_id FROM assets a JOIN file_locations l USING(asset_id) GROUP BY a.asset_id,a.sha256 ORDER BY a.asset_id"
    )
    with catalog.write() as conn:
        for index, row in enumerate(rows):
            if index == 17:  # deliberately no GPS fact
                continue
            latitude, longitude = (
                (None, None)
                if index == 16
                else (35.0, 179.5)
                if index == 1
                else (35.0, -179.5)
                if index == 2
                else (0.0, 0.0)
                if index in (0, 3)
                else (45.0, -73.0)
                if index == 19
                else (30.0 + index * 0.01, 120.0 + index * 0.01)
            )
            status = "INVALID" if index == 16 else "VALID"
            revision = "b" * 64 if index == 15 else row["sha256"]
            conn.execute(
                """INSERT INTO asset_geo_facts(
                    asset_id,geo_fact_id,location_id,input_revision,fact_revision,status,source,
                    processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,
                    datum_status,created_at,updated_at)
                    VALUES(?,?,?,?,1,?,'EXIF_GPS','geo-exif-gps@1',?,?,?,?,'WGS84',1,1)""",
                (
                    row["asset_id"],
                    f"geo-{row['asset_id']}",
                    row["location_id"],
                    revision,
                    status,
                    "a" * 64,
                    json.dumps({"fixture": True}),
                    latitude,
                    longitude,
                ),
            )
        # Another PRESENT copy still contributes exactly one asset; this source shares a file identity.
        duplicate = rows[12]
        location = conn.execute(
            "SELECT source_id FROM file_locations WHERE location_id=?", (duplicate["location_id"],)
        ).fetchone()
        conn.execute(
            "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,?,?,?,1024,1,'PRESENT')",
            (
                location["source_id"],
                "duplicate-copy.jpg",
                "duplicate-copy.jpg",
                duplicate["asset_id"],
            ),
        )
        conn.execute(
            "UPDATE file_locations SET availability='MISSING' WHERE asset_id=?",
            (rows[14]["asset_id"],),
        )


def test_map_membership_bbox_cursor_and_revision(api_env) -> None:
    _seed_map(api_env)

    async def scenario(client):
        await api_env.authenticate(client)
        summary = (await client.get("/api/v1/map/summary")).json()
        assert summary["total"] == 16
        assert summary["member_version"] > 1
        zero = (
            await client.get(
                "/api/v1/map/points", params={"west": -1, "south": -1, "east": 1, "north": 1}
            )
        ).json()
        assert zero["mode"] == "photos" and zero["total"] == 2
        assert zero["features"][0]["geometry"]["coordinates"] == [0.0, 0.0]
        crossing = (
            await client.get(
                "/api/v1/map/points", params={"west": 170, "south": 30, "east": -170, "north": 40}
            )
        ).json()
        assert crossing["total"] == 2
        page = (await client.get("/api/v1/map/assets", params={"limit": 7})).json()
        assert all(asset["location_count"] >= 1 and asset["current_location"]["availability"] == "PRESENT"
                   and asset["current_location"]["source_display_name"] for asset in page["assets"])
        all_ids = [asset["asset_id"] for asset in page["assets"]]
        while page["next_cursor"]:
            page = (
                await client.get(
                    "/api/v1/map/assets", params={"limit": 7, "cursor": page["next_cursor"]}
                )
            ).json()
            all_ids.extend(asset["asset_id"] for asset in page["assets"])
        assert len(all_ids) == len(set(all_ids)) == 16
        old_page = (await client.get("/api/v1/map/assets", params={"limit": 1})).json()
        with api_env.service.catalog.write() as conn:
            conn.execute(
                "UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (all_ids[0],)
            )
        stale = await client.get(
            "/api/v1/map/assets", params={"limit": 1, "cursor": old_page["next_cursor"]}
        )
        assert stale.status_code == 422
        invalid = await client.get(
            "/api/v1/map/points", params={"west": 181, "south": 0, "east": 0, "north": 1}
        )
        assert invalid.status_code == 422

    api_env.scenario(scenario)


def test_optional_grid_preserves_default_and_cell_members(api_env) -> None:
    _seed_map(api_env)

    async def scenario(client):
        await api_env.authenticate(client)
        bounds = {"west": -1, "south": -1, "east": 1, "north": 1, "zoom": 8}
        normal = (await client.get("/api/v1/map/points", params=bounds)).json()
        forced = (await client.get("/api/v1/map/points", params={**bounds, "grid": "true"})).json()
        assert normal["mode"] == "photos" and forced["mode"] == "grid"
        assert forced["member_version"] == normal["member_version"]
        assert sum(f["properties"]["asset_count"] for f in forced["features"]) == 2
        cell = forced["features"][0]["properties"]
        members = (await client.get("/api/v1/map/assets", params={**bounds, "cell_id": cell["cell_id"], "grid_zoom": cell["grid_zoom"]})).json()
        assert {a["asset_id"] for a in members["assets"]} == {f["properties"]["asset_id"] for f in normal["features"]}
        single_bounds = {"west": -74, "south": 44, "east": -72, "north": 46, "zoom": 8}
        single = (await client.get("/api/v1/map/points", params={**single_bounds, "grid": "true"})).json()
        assert single["total"] == 1
        assert single["features"][0]["properties"]["asset_id"] > 0
        crossing = {"west": 179, "south": 30, "east": -170, "north": 40, "zoom": 0, "grid": "true"}
        wrapped = (await client.get("/api/v1/map/points", params=crossing)).json()
        assert wrapped["total"] == 2
        assert sum(f["properties"]["asset_count"] for f in wrapped["features"]) == 2
        assert all(abs(f["geometry"]["coordinates"][0]) > 170 for f in wrapped["features"])
        world = {"west": -180, "south": -90, "east": 180, "north": 90, "zoom": 0}
        world_grid = (await client.get("/api/v1/map/points", params={**world, "grid": "true"})).json()
        world_cell = world_grid["features"][0]["properties"]
        response = await client.get("/api/v1/map/assets", params={**world, "cell_id": world_cell["cell_id"], "grid_zoom": world_cell["grid_zoom"]})
        assert response.status_code == 200
        assert response.json()["total"] == world_cell["asset_count"]

    api_env.scenario(scenario)


def test_forced_grid_refines_with_zoom_and_keeps_members(api_env):
    _seed_map(api_env)

    async def scenario(client):
        await api_env.authenticate(client)
        bounds = {"west": 119, "south": 29, "east": 122, "north": 32, "grid": "true"}
        low = (await client.get("/api/v1/map/points", params={**bounds, "zoom": 4})).json()
        high = (await client.get("/api/v1/map/points", params={**bounds, "zoom": 15})).json()
        assert low["grid_zoom"] < high["grid_zoom"]
        assert len(high["features"]) > len(low["features"])
        assert low["total"] == high["total"]
        for feature in low["features"] + high["features"]:
            properties = feature["properties"]
            members = (await client.get("/api/v1/map/assets", params={
                **bounds, "cell_id": properties["cell_id"], "grid_zoom": properties["grid_zoom"], "limit": 48,
            })).json()
            assert members["total"] == properties["asset_count"]

    api_env.scenario(scenario)


def test_map_capture_time_order_pages_the_complete_viewport_and_binds_revisions(api_env) -> None:
    _seed_map(api_env)
    catalog = api_env.service.catalog
    ids = [int(row[0]) for row in catalog.read_all(
        "SELECT a.asset_id FROM assets a JOIN asset_geo_facts g USING(asset_id) "
        "WHERE g.status='VALID' AND g.datum_status IN ('WGS84','ASSUMED_WGS84') "
        "AND g.latitude IS NOT NULL AND g.longitude IS NOT NULL AND g.input_revision=a.sha256 "
        "AND a.state='ACTIVE' AND EXISTS (SELECT 1 FROM file_locations l "
        "WHERE l.asset_id=a.asset_id AND l.availability='PRESENT') "
        "ORDER BY a.asset_id DESC LIMIT 3"
    )]
    with catalog.write() as conn:
        conn.execute("UPDATE assets SET created_at=1")
        for asset_id, sort_key in zip(ids, (100, 300, 200), strict=True):
            conn.execute(
                "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
                "VALUES(?,?,'EXIF_ORIGINAL','MEDIUM')",
                (asset_id, sort_key),
            )

    async def scenario(client):
        await api_env.authenticate(client)
        first = await client.get("/api/v1/map/assets", params={
            "limit": 2, "order": "capture_time_desc",
        })
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["candidate_scope"] == "complete_current_viewport"
        assert [row["asset_id"] for row in body["assets"]] == [ids[1], ids[2]]
        assert [row["capture_time"]["taken_at_sort"] for row in body["assets"]] == [300, 200]
        assert body["next_cursor"]
        points = (await client.get("/api/v1/map/points", params={"include_capture": "true"})).json()
        by_id = {feature["properties"]["asset_id"]: feature["properties"] for feature in points["features"]}
        assert [by_id[asset_id]["capture_sort"] for asset_id in ids] == [100, 300, 200]
        assert points["catalog_filter_revision"] == body["catalog_filter_revision"]
        assert points["time_rules_version"] == body["time_rules_version"]
        assert "capture_sort" not in (await client.get("/api/v1/map/points")).json()["features"][0]["properties"]
        world = {"west": -180, "south": -90, "east": 180, "north": 90}
        cells = (await client.get("/api/v1/map/points", params={**world, "grid": "true", "zoom": 0})).json()
        cell = next(feature["properties"] for feature in cells["features"] if feature["geometry"]["coordinates"][0] > 100)
        ordered_cell = await client.get("/api/v1/map/assets", params={**world, "cell_id": cell["cell_id"], "grid_zoom": cell["grid_zoom"], "order": "capture_time_desc", "limit": 2})
        assert ordered_cell.status_code == 200
        assert [row["asset_id"] for row in ordered_cell.json()["assets"]] == [ids[1], ids[2]]
        second = await client.get("/api/v1/map/assets", params={
            "limit": 2, "order": "capture_time_desc", "cursor": body["next_cursor"],
        })
        assert second.status_code == 200, second.text
        assert second.json()["assets"][0]["asset_id"] == ids[0]
        assert second.json()["assets"][1]["capture_time"] is None
        earliest = await client.get("/api/v1/map/assets", params={"limit": 8, "order": "capture_time_asc"})
        assert earliest.status_code == 200, earliest.text
        earliest_pages = list(earliest.json()["assets"])
        earliest_cursor = earliest.json()["next_cursor"]
        while earliest_cursor:
            earliest_next = await client.get("/api/v1/map/assets", params={
                "limit": 8, "order": "capture_time_asc", "cursor": earliest_cursor,
            })
            assert earliest_next.status_code == 200, earliest_next.text
            earliest_pages.extend(earliest_next.json()["assets"])
            earliest_cursor = earliest_next.json()["next_cursor"]
        assert len(earliest_pages) == earliest.json()["total"]
        effective_keys = [row["capture_time"]["taken_at_sort"] if row["capture_time"] else 1 for row in earliest_pages]
        assert effective_keys == sorted(effective_keys)
        assert [row["capture_time"]["taken_at_sort"] for row in earliest_pages[-3:]] == [100, 200, 300]
        with catalog.write() as conn:
            conn.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
        stale = await client.get("/api/v1/map/assets", params={
            "limit": 2, "order": "capture_time_desc", "cursor": body["next_cursor"],
        })
        assert stale.status_code == 422

    api_env.scenario(scenario)



def test_map_time_order_matches_original_view_with_mixed_video_facts(api_env):
    from photo_search.api import map_api

    _seed_map(api_env, 70)
    catalog = api_env.service.catalog
    with catalog.write() as conn:
        conn.execute("UPDATE assets SET created_at=200")
        rows = conn.execute("SELECT a.asset_id,a.sha256,g.location_id,g.latitude,g.longitude "
                            "FROM assets a JOIN asset_geo_facts g USING(asset_id) "
                            "WHERE g.status='VALID' AND g.input_revision=a.sha256 "
                            "AND EXISTS (SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id AND l.availability='PRESENT') "
                            "ORDER BY a.asset_id").fetchall()
        conn.executemany(
            "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
            "VALUES(?,?,'EXIF_ORIGINAL','MEDIUM')", [(r[0], 300 + int(r[0]) % 3) for r in rows])
        for row, status, source, key, stale in zip(
            rows[:4], ['READY', 'UNSUPPORTED', 'FAILED', 'READY'],
            ['VIDEO_CONTAINER', 'FILE_MTIME', 'FILE_MTIME', 'VIDEO_CONTAINER'],
            [100, None, None, 100], [False, False, False, True], strict=True
        ):
            conn.execute(
                "INSERT INTO asset_video_metadata(asset_id,input_revision,location_id,probe_status,"
                "capture_time_sort,time_source,time_confidence,timezone_offset,geo_status,latitude,longitude,"
                "datum_status,raw_gps_json,raw_fields_checksum_sha256,geo_fact_id,fact_revision,processor_id,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?, 'VALID',?,?,'ASSUMED_WGS84','{}',?,?,1,'test',1)",
                (row[0], ('f' * 64 if stale else row[1]), row[2], status, key, source,
                 'HIGH' if key is not None else 'LOW', 0 if key is not None else None,
                 row[3], row[4], 'a' * 64, f'video-{row[0]}'),
            )
    def legacy_rows(direction):
        where, args = map_api._where(None)
        source = map_api._from_sql(None) + " LEFT JOIN asset_media_time_facts m USING(asset_id)"
        sql = ("SELECT a.asset_id, CASE WHEN m.time_source IN "
               "('EXIF_ORIGINAL','EXIF_DIGITIZED','VIDEO_CONTAINER') AND m.taken_at_sort IS NOT NULL "
               "THEN m.taken_at_sort ELSE a.created_at END AS time_sort "
               f"FROM {source} WHERE {where} ORDER BY time_sort {direction},a.asset_id {direction}")
        return [(int(r[0]), int(r[1])) for r in catalog.read_all(sql, args)]

    for direction, order in [('ASC', 'capture_time_asc'), ('DESC', 'capture_time_desc')]:
        expected = legacy_rows(direction)
        found = []
        cursor = None
        while True:
            page = map_api._map_assets(catalog, order=order, cursor=cursor, limit=48)
            found.extend(item['asset_id'] for item in page['assets'])
            cursor = page['next_cursor']
            if cursor is None:
                break
        assert found == [item[0] for item in expected]
        assert len(found) == len(set(found)) and len(found) > 48
        by_id = dict(expected)
        assert by_id[int(rows[0][0])] == 100
        assert by_id[int(rows[1][0])] == 200  # current video suppresses photo time
        assert by_id[int(rows[2][0])] == 300 + int(rows[2][0]) % 3  # failed video
        assert by_id[int(rows[3][0])] == 300 + int(rows[3][0]) % 3  # stale video

    with catalog.write() as conn:
        conn.execute("UPDATE metadata SET value='999' WHERE key=?", (time_contract.RULES_VERSION_KEY,))
    traces = []
    catalog.connection.set_trace_callback(traces.append)
    try:
        page = map_api._map_assets(catalog, order='capture_time_desc', limit=48)
    finally:
        catalog.connection.set_trace_callback(None)
    sort_sql = next(sql for sql in traces if ' AS time_sort FROM ' in sql)
    assert 'asset_media_time_facts' not in sort_sql
    assert 'asset_metadata' not in sort_sql and 'asset_video_metadata AS sort_video' not in sort_sql
    assert [r['asset_id'] for r in page['assets']] == sorted((int(r[0]) for r in legacy_rows('DESC')), reverse=True)[:48]

def test_default_map_list_prefers_capture_then_uses_file_creation_time(api_env) -> None:
    _seed_map(api_env, count=15)
    catalog = api_env.service.catalog
    rows = catalog.read_all(
        "SELECT asset_id,relative_path FROM file_locations WHERE relative_path LIKE ? OR relative_path LIKE ?",
        ("%photo-000.jpg", "%photo-001.jpg"),
    )
    ids_by_path = {
        str(row["relative_path"]).replace("\\", "/").rsplit("/", 1)[-1]: int(row["asset_id"])
        for row in rows
    }
    captured_id, fallback_id = ids_by_path["photo-000.jpg"], ids_by_path["photo-001.jpg"]
    capture_sort = 20231231010257
    fallback_path = api_env.library / "map" / "photo-001.jpg"
    original = fallback_path.stat()
    creation_ns = getattr(original, "st_birthtime_ns", None)
    if creation_ns is None and os.name == "nt":
        creation_ns = getattr(original, "st_ctime_ns", None)
    assert creation_ns is not None
    deliberately_different_mtime = int(creation_ns) + 5 * 24 * 60 * 60 * 1_000_000_000
    os.utime(fallback_path, ns=(original.st_atime_ns, deliberately_different_mtime))
    with catalog.write() as conn:
        update = conn.execute(
            "UPDATE file_locations SET mtime_ns=? WHERE asset_id=? AND relative_path=?",
            (deliberately_different_mtime, fallback_id, next(
                str(row["relative_path"]) for row in rows if int(row["asset_id"]) == fallback_id
            )),
        )
        assert update.rowcount == 1
        conn.execute(
            "INSERT INTO metadata(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (time_contract.RULES_VERSION_KEY, str(time_contract.RULES_VERSION)),
        )
        conn.execute(
            "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
            "VALUES(?,?,'EXIF_ORIGINAL','MEDIUM')",
            (captured_id, capture_sort),
        )
    expected_creation_time = datetime.fromtimestamp(
        int(creation_ns) / 1_000_000_000
    ).isoformat(timespec="seconds")

    async def scenario(client):
        await api_env.authenticate(client)
        page_response = await client.get("/api/v1/map/assets", params={"limit": 100})
        assert page_response.status_code == 200, page_response.text
        page = page_response.json()
        by_id = {asset["asset_id"]: asset for asset in page["assets"]}
        assert by_id[captured_id]["display_time"] == time_contract.normalize_bound(capture_sort)
        assert by_id[fallback_id]["display_time"] == expected_creation_time
        assert by_id[captured_id]["display_time_source"] == "capture"
        assert by_id[fallback_id]["display_time_source"] == "creation"
        points_response = await client.get(
            "/api/v1/map/points", params={"include_display_time": "true"}
        )
        assert points_response.status_code == 200, points_response.text
        points = points_response.json()
        point_by_id = {feature["properties"]["asset_id"]: feature["properties"] for feature in points["features"]}
        assert point_by_id[captured_id]["display_time"] == time_contract.normalize_bound(capture_sort)
        assert point_by_id[fallback_id]["display_time"] == expected_creation_time
        assert point_by_id[captured_id]["display_time_source"] == "capture"
        assert point_by_id[fallback_id]["display_time_source"] == "creation"

    api_env.scenario(scenario)


def test_cell_capture_order_is_stable_across_page_and_rejects_stale_cursor(api_env):
    _seed_map(api_env, 60)
    catalog = api_env.service.catalog
    with catalog.write() as conn:
        conn.execute("UPDATE assets SET created_at=1")
        rows = conn.execute("SELECT asset_id FROM asset_geo_facts WHERE longitude > 100 AND status='VALID' ORDER BY asset_id").fetchall()
        for index, row in enumerate(rows):
            conn.execute("INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) VALUES(?,?,'EXIF_ORIGINAL','MEDIUM')", (row[0], index * 100))
    async def scenario(client):
        await api_env.authenticate(client)
        world = {"west": -180, "south": -90, "east": 180, "north": 90}
        points = (await client.get("/api/v1/map/points", params={**world, "grid": "true", "zoom": 0})).json()
        cell = next(f["properties"] for f in points["features"] if f["geometry"]["coordinates"][0] > 100)
        query = {**world, "cell_id": cell["cell_id"], "grid_zoom": cell["grid_zoom"], "order": "capture_time_desc", "limit": 48}
        first = (await client.get("/api/v1/map/assets", params=query)).json()
        assert first["total"] > 48 and first["next_cursor"]
        second = (await client.get("/api/v1/map/assets", params={**query, "cursor": first["next_cursor"]})).json()
        all_rows = first["assets"] + second["assets"]
        assert len({row["asset_id"] for row in all_rows}) == first["total"]
        keys = [row["capture_time"]["taken_at_sort"] if row["capture_time"] is not None else 1 for row in all_rows]
        assert keys == sorted(keys, reverse=True)
        with catalog.write() as conn:
            conn.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
        assert (await client.get("/api/v1/map/assets", params={**query, "cursor": first["next_cursor"]})).status_code == 422
    api_env.scenario(scenario)


def test_cell_unknown_capture_times_page_by_asset_id(api_env):
    _seed_map(api_env, 60)
    catalog = api_env.service.catalog
    with catalog.write() as conn:
        rows = conn.execute("SELECT asset_id FROM asset_geo_facts WHERE longitude > 100 AND status='VALID' ORDER BY asset_id").fetchall()
        for index, row in enumerate(rows):
            conn.execute("INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) VALUES(?,?,'EXIF_ROOT','LOW')", (row[0], index * 100))
    async def scenario(client):
        await api_env.authenticate(client)
        world = {"west": -180, "south": -90, "east": 180, "north": 90}
        points = (await client.get("/api/v1/map/points", params={**world, "grid": "true", "zoom": 0})).json()
        cell = next(f["properties"] for f in points["features"] if f["geometry"]["coordinates"][0] > 100)
        query = {**world, "cell_id": cell["cell_id"], "grid_zoom": cell["grid_zoom"], "order": "capture_time_desc", "limit": 48}
        first = (await client.get("/api/v1/map/assets", params=query)).json()
        assert first["total"] > 48 and first["next_cursor"]
        second = (await client.get("/api/v1/map/assets", params={**query, "cursor": first["next_cursor"]})).json()
        ids = [row["asset_id"] for row in first["assets"] + second["assets"]]
        assert len(set(ids)) == first["total"]
        assert ids == sorted(ids, reverse=True)
    api_env.scenario(scenario)


def test_baidu_candidates_are_bounded_resumable_and_invalidated(api_env):
    _seed_map(api_env)
    catalog = api_env.service.catalog

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        assert (await client.post("/api/v1/map/baidu/coordinate-batch", json={"after_asset_id": 0})).status_code == 403
        progress = (await client.get("/api/v1/map/baidu/coordinate-progress")).json()
        assert (progress["total"], progress["ready"], progress["automatic"]) == (16, 0, False)
        batch = (await client.post("/api/v1/map/baidu/coordinate-batch", headers=headers,
                                   json={"after_asset_id": 0})).json()["items"]
        assert len(batch) == 16 <= 100
        before = catalog.read_one("SELECT revision FROM map_member_revision")[0]
        derived_before = catalog.read_one("SELECT revision FROM baidu_coordinate_revision")[0]
        rows = [{"asset_id": x["asset_id"], "geo_fact_id": x["geo_fact_id"],
                 "input_revision": x["input_revision"], "fact_revision": x["fact_revision"],
                 "source_longitude": x["longitude"], "source_latitude": x["latitude"],
                 "longitude": x["longitude"], "latitude": x["latitude"]} for x in batch]
        saved = await client.post("/api/v1/map/baidu/coordinate-candidates", headers=headers, json={"items": rows})
        assert saved.status_code == 200 and saved.json()["saved"] == 16
        repeated = await client.post("/api/v1/map/baidu/coordinate-candidates", headers=headers, json={"items": rows})
        assert repeated.json()["saved"] == 0
        conflict = dict(rows[0], longitude=rows[0]["longitude"] + 0.001)
        assert (await client.post("/api/v1/map/baidu/coordinate-candidates", headers=headers,
                                  json={"items": [conflict]})).json()["saved"] == 0
        assert (await client.post("/api/v1/map/baidu/coordinate-batch", headers=headers,
                                  json={"after_asset_id": 10**30})).status_code == 422
        assert (await client.post("/api/v1/map/baidu/coordinate-candidates", headers=headers,
                                  content="{" )).status_code == 422
        assert catalog.read_one("SELECT revision FROM map_member_revision")[0] == before
        assert catalog.read_one("SELECT revision FROM baidu_coordinate_revision")[0] == derived_before + 16
        progress = (await client.get("/api/v1/map/baidu/coordinate-progress")).json()
        assert (progress["ready"], progress["pending"]) == (16, 0)
        empty = await client.post("/api/v1/map/baidu/coordinate-batch", headers=headers, json={"after_asset_id": 0})
        assert empty.json()["items"] == []
        point = (await client.get("/api/v1/map/points", params={"west":-1, "south":-1, "east":1, "north":1,
                            "zoom":8, "grid":"true", "baidu_candidates":"true"})).json()
        assert point["total"] == 2
        assert all(x["properties"]["baidu_candidate"] == [0.0, 0.0] for x in point["features"])
        with catalog.write() as conn:
            conn.execute("UPDATE asset_geo_facts SET fact_revision=fact_revision+1 WHERE asset_id=?", (rows[0]["asset_id"],))
        stale = await client.post("/api/v1/map/baidu/coordinate-candidates", headers=headers, json={"items": [rows[0]]})
        assert stale.json()["saved"] == 0
        progress = (await client.get("/api/v1/map/baidu/coordinate-progress")).json()
        assert (progress["ready"], progress["pending"]) == (15, 1)
        pending = (await client.post("/api/v1/map/baidu/coordinate-batch", headers=headers,
                                     json={"after_asset_id": 0})).json()["items"]
        assert [x["asset_id"] for x in pending] == [rows[0]["asset_id"]]
        enabled = await client.put("/api/v1/map/baidu/coordinate-automatic", headers=headers, json={"enabled": True})
        assert enabled.json()["automatic"] is True

    api_env.scenario(scenario)


def test_baidu_grid_fold_preserves_wrapped_candidate_coordinates():
    from photo_search.api.map_api import _bounded_grid

    rows = [[0, 0, 1, -179.0, -179.0, 0, 0, 1, -179.0, 0, 1, -179.0, 181.0, -179.0, -179.0, 0],
            [1, 0, 1, 179.0, 179.0, 0, 0, 2, 179.0, 0, 1, 179.0, 179.0, 179.0, 179.0, 0]]
    from unittest.mock import patch

    with patch("photo_search.api.map_api.MAX_GRID_CELLS", 1):
        result, level = _bounded_grid(rows, 1)
    row = result[0]
    assert level == 0 and row[10] == row[2] == 2
    assert row[14] - row[13] > 180
    assert abs(((row[12] / row[2] + 180) % 360) - 180) == 180


def test_baidu_pending_batch_has_100_item_limit_and_cursor(api_env):
    _seed_map(api_env, count=105)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        first = (await client.post("/api/v1/map/baidu/coordinate-batch", headers=headers,
                                   json={"after_asset_id": 0})).json()["items"]
        assert len(first) == 100
        second = (await client.post("/api/v1/map/baidu/coordinate-batch", headers=headers,
                                    json={"after_asset_id": first[-1]["asset_id"]})).json()["items"]
        assert len(second) == 1 and second[0]["asset_id"] > first[-1]["asset_id"]

    api_env.scenario(scenario)

def test_baidu_viewport_uses_same_saved_members_for_points_and_pages(api_env):
    from photo_search.baidu_coordinates import PROCESSOR_VERSION

    _seed_map(api_env, count=75)
    catalog = api_env.service.catalog
    async def scenario(client):
        await api_env.authenticate(client)
        bounds = {"west": 119.99, "south": 29.99, "east": 121.0, "north": 31.0,
                  "coordinate_mode": "baidu"}
        assert (await client.get("/api/v1/map/points", params=bounds)).status_code == 409
        with catalog.write() as conn:
            conn.execute("""INSERT INTO asset_geo_baidu_coordinates
                (asset_id,geo_fact_id,input_revision,fact_revision,latitude,longitude,datum,processor_version,updated_at)
                SELECT a.asset_id,g.geo_fact_id,g.input_revision,g.fact_revision,g.latitude,g.longitude,
                       'BAIDU_JSAPI_UNVERIFIED',?,1 FROM assets a JOIN asset_geo_facts g USING(asset_id)
                WHERE g.status='VALID' AND g.input_revision=a.sha256 AND g.latitude IS NOT NULL
                  AND EXISTS (SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id AND l.availability='PRESENT')""",
                         (PROCESSOR_VERSION,))
            conn.execute("UPDATE asset_geo_baidu_coordinates SET longitude=0,latitude=0 WHERE asset_id=(SELECT MAX(asset_id) FROM asset_geo_baidu_coordinates)")
        points = (await client.get("/api/v1/map/points", params={**bounds, "zoom": 10})).json()
        assert points["mode"] == "grid" and all("baidu_candidate" in f["properties"] for f in points["features"])
        page = (await client.get("/api/v1/map/assets", params={**bounds, "limit": 48})).json()
        assert points["total"] == page["total"] > 48
        assert sum(f["properties"]["asset_count"] for f in points["features"]) == page["total"]
        assert points["baidu_coordinate_revision"] == page["baidu_coordinate_revision"]
        assert page["next_cursor"]
        old_cursor = page["next_cursor"]
        second = (await client.get("/api/v1/map/assets", params={**bounds, "limit": 48, "cursor": old_cursor})).json()
        members = {x["asset_id"] for x in page["assets"] + second["assets"]}
        assert len(members) == page["total"]
        focus_id = second["assets"][0]["asset_id"]
        for sort in ("asset_id_desc", "capture_time_desc", "capture_time_asc"):
            focused = await client.get("/api/v1/map/assets", params={**bounds, "limit":48, "order":sort, "focus_asset_id":focus_id})
            assert focused.status_code == 200 and focused.json()["assets"][0]["asset_id"] == focus_id
            resumed = await client.get("/api/v1/map/assets", params={**bounds, "limit":48, "order":sort, "anchor":focused.json()["start_cursor"]})
            assert resumed.status_code == 200 and resumed.json()["assets"] == focused.json()["assets"]
        earlier = await client.get("/api/v1/map/assets", params={**bounds, "limit":48, "before_cursor":second["start_cursor"]})
        assert earlier.status_code == 200, earlier.text
        assert [x["asset_id"] for x in earlier.json()["assets"]] == [x["asset_id"] for x in page["assets"]]
        anchored = await client.get("/api/v1/map/assets", params={**bounds, "limit":48, "anchor":page["start_cursor"]})
        assert [x["asset_id"] for x in anchored.json()["assets"]] == [x["asset_id"] for x in page["assets"]]
        conflict = await client.get("/api/v1/map/assets", params={**bounds, "limit":48, "cursor":old_cursor, "before_cursor":old_cursor})
        assert conflict.status_code == 422
        for order, reverse in (("capture_time_desc", True), ("capture_time_asc", False)):
            sorted_assets = []
            pages = []
            cursor = None
            while True:
                response = await client.get("/api/v1/map/assets", params={**bounds, "limit": 48, "order": order, **({"cursor": cursor} if cursor else {})})
                assert response.status_code == 200
                body = response.json()
                pages.append(body)
                sorted_assets.extend(body["assets"])
                cursor = body["next_cursor"]
                if not cursor:
                    break
            ids = [item["asset_id"] for item in sorted_assets]
            assert set(ids) == members and len(ids) == len(members)
            created = {int(row[0]): int(row[1]) for row in catalog.read_all("SELECT asset_id,created_at FROM assets")}
            keys = [(item["capture_time"]["taken_at_sort"] if item["capture_time"] and item["capture_time"]["time_source"] in ("EXIF_ORIGINAL", "EXIF_DIGITIZED", "VIDEO_CONTAINER") else created[item["asset_id"]], item["asset_id"]) for item in sorted_assets]
            assert keys == sorted(keys, reverse=reverse)
            import base64
            import json
            raw_cursor = pages[1]["start_cursor"]
            token = json.loads(base64.urlsafe_b64decode(raw_cursor + "=" * (-len(raw_cursor) % 4)))
            token["t"] = None
            invalid_time = base64.urlsafe_b64encode(json.dumps(token).encode()).decode().rstrip("=")
            invalid = await client.get("/api/v1/map/assets", params={**bounds, "limit":48, "order":order,
                "before_cursor":invalid_time})
            assert invalid.status_code == 422
            earlier = await client.get("/api/v1/map/assets", params={**bounds, "limit":48, "order":order,
                "before_cursor":pages[1]["start_cursor"]})
            assert earlier.status_code == 200, earlier.text
            assert [x["asset_id"] for x in earlier.json()["assets"]] == [x["asset_id"] for x in pages[0]["assets"]]
            inclusive = await client.get("/api/v1/map/assets", params={**bounds, "limit":48, "order":order,
                "before_anchor":pages[-1]["end_cursor"]})
            assert inclusive.status_code == 200, inclusive.text
            assert [x["asset_id"] for x in inclusive.json()["assets"]] == ids[-48:]
        group_cells = [f["properties"]["cell_id"] for f in points["features"][:2]]
        assert len(group_cells) == 2
        group_body = {**bounds, "grid_zoom": points["grid_zoom"], "cell_ids": group_cells,
                      "member_version": points["member_version"],
                      "baidu_coordinate_revision": points["baidu_coordinate_revision"], "limit": 48}
        merged = await client.post("/api/v1/map/assets/cells", headers=api_env.post_headers(await api_env.authenticate(client)), json=group_body)
        assert merged.status_code == 200
        assert merged.json()["total"] == sum(f["properties"]["asset_count"] for f in points["features"][:2])
        for feature in points["features"]:
            cell = feature["properties"]
            group = (await client.get("/api/v1/map/assets", params={**bounds, "cell_id": cell["cell_id"], "grid_zoom": cell["grid_zoom"]})).json()
            assert group["total"] == cell["asset_count"]
        with catalog.write() as conn:
            conn.execute("UPDATE asset_geo_baidu_coordinates SET longitude=longitude+0.00001 WHERE asset_id=(SELECT MIN(asset_id) FROM asset_geo_baidu_coordinates)")
        assert (await client.get("/api/v1/map/assets", params={**bounds, "limit": 48, "cursor": old_cursor})).status_code == 422
        assert (await client.post("/api/v1/map/assets/cells", headers=api_env.post_headers(await api_env.authenticate(client)), json=group_body)).status_code == 409
        with catalog.write() as conn:
            conn.execute("UPDATE asset_geo_facts SET fact_revision=fact_revision+1 WHERE asset_id=(SELECT MIN(asset_id) FROM asset_geo_baidu_coordinates)")
        assert (await client.get("/api/v1/map/points", params=bounds)).status_code == 409
        assert (await client.get("/api/v1/map/assets", params=bounds)).status_code == 409
    api_env.scenario(scenario)

def test_baidu_combined_cells_keep_members_and_cursor_versions(api_env):
    _seed_map(api_env, count=75)
    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        bounds = {"west": 119.99, "south": 29.99, "east": 121.0, "north": 31.0}
        points = (await client.get("/api/v1/map/points", params={**bounds, "grid": "true", "zoom": 9})).json()
        cells = sorted((f["properties"] for f in points["features"]), key=lambda f: -f["asset_count"])[:2]
        assert len(cells) == 2 and sum(c["asset_count"] for c in cells) > 48
        body = {**bounds, "grid_zoom": points["grid_zoom"], "cell_ids": [c["cell_id"] for c in cells],
                "member_version": points["member_version"], "limit": 48, "order": "capture_time_desc"}
        first = await client.post("/api/v1/map/assets/cells", headers=headers, json=body)
        assert first.status_code == 200
        first = first.json()
        assert first["total"] == sum(c["asset_count"] for c in cells)
        assert len(first["assets"]) == 48 and first["next_cursor"]
        focus_id = first["assets"][35]["asset_id"]
        focused = await client.post("/api/v1/map/assets/cells", headers=headers, json={**body, "focus_asset_id": focus_id})
        assert focused.status_code == 200, focused.text
        assert any(row["asset_id"] == focus_id for row in focused.json()["assets"])
        for bad in (True, "1", 0, 9223372036854775808):
            assert (await client.post("/api/v1/map/assets/cells", headers=headers, json={**body, "focus_asset_id": bad})).status_code == 422
        assert (await client.post("/api/v1/map/assets/cells", headers=headers, json={**body, "focus_asset_id": focus_id, "cursor": first["next_cursor"]})).status_code == 422
        body["cursor"] = first["next_cursor"]
        body["cell_ids"].reverse()
        second = (await client.post("/api/v1/map/assets/cells", headers=headers, json=body)).json()
        assert len({x["asset_id"] for x in first["assets"] + second["assets"]}) == first["total"]
        reverse_body = {**body, "before_cursor": second["start_cursor"]}
        reverse_body.pop("cursor")
        previous = await client.post("/api/v1/map/assets/cells", headers=headers, json=reverse_body)
        assert previous.status_code == 200, previous.text
        assert [x["asset_id"] for x in previous.json()["assets"]] == [x["asset_id"] for x in first["assets"]]
        assert previous.json()["start_cursor"] == first["start_cursor"]
        assert previous.json()["end_cursor"] == first["end_cursor"]
        # Inclusive anchors now belong to the multi-cell endpoint, not a client-side slice.
        scope = {key: value for key, value in body.items() if key != "cursor"}
        changed_limit = await client.post("/api/v1/map/assets/cells", headers=headers,
                                          json={**scope, "limit": 7, "anchor": first["start_cursor"]})
        assert changed_limit.status_code == 422
        # Opening at a photo inside the first page leaves a short leading segment.
        head = await client.post("/api/v1/map/assets/cells", headers=headers,
                                 json={**scope, "before_cursor": focused.json()["start_cursor"]})
        assert head.status_code == 200
        assert head.json()["assets"] == first["assets"][:35]
        short = await client.post("/api/v1/map/assets/cells", headers=headers, json={**scope, "limit": 7})
        assert short.status_code == 200
        for key, cursor, limit, expected in (
            ("before_anchor", head.json()["end_cursor"], 48, head.json()["assets"]),
            ("anchor", first["start_cursor"], 48, first["assets"]),
            ("anchor", second["start_cursor"], 48, second["assets"]),
            ("before_anchor", second["end_cursor"], 48, (first["assets"] + second["assets"])[-48:]),
            ("before_anchor", short.json()["end_cursor"], 7, first["assets"][:7]),
        ):
            page = await client.post("/api/v1/map/assets/cells", headers=headers,
                                     json={**scope, "limit": limit, key: cursor})
            assert page.status_code == 200, page.text
            assert [row["asset_id"] for row in page.json()["assets"]] == [row["asset_id"] for row in expected]
        bad = await client.post("/api/v1/map/assets/cells", headers=headers, json={**scope, "anchor": "invalid"})
        assert bad.status_code == 422
        assert (await client.post("/api/v1/map/assets/cells", headers=headers,
                json={**body, "cell_ids": [body["cell_ids"][0]] * 2})).status_code == 422
        assert (await client.post("/api/v1/map/assets/cells", headers=headers,
                json={**body, "member_version": points["member_version"] + 1})).status_code == 409
        assert (await client.post("/api/v1/map/assets/cells", headers=headers,
                json={**body, "cell_ids": None})).status_code == 422
        assert (await client.post("/api/v1/map/assets/cells", headers=headers,
                json={**body, "cell_ids": ["w:" + "9" * 5000 + ":0", "w:1:1"]})).status_code == 422
        assert (await client.post("/api/v1/map/assets/cells", headers=headers,
                json={**body, "west": 10**1000})).status_code == 422
        thousand = [f"w:{i}:0" for i in range(1000)]
        assert (await client.post("/api/v1/map/assets/cells", headers=headers,
                json={**body, "grid_zoom": 10, "cell_ids": thousand, "cursor": None})).status_code == 422
        thousand_body = {k: v for k, v in body.items() if k != "cursor"}
        assert (await client.post("/api/v1/map/assets/cells", headers=headers,
                json={**thousand_body, "grid_zoom": 10, "cell_ids": thousand})).status_code == 200
    api_env.scenario(scenario)


def test_map_disconnect_interrupts_worker_and_other_reads_continue(api_env, monkeypatch):
    import asyncio
    import threading

    from photo_search.api import catalog_reads, map_api

    catalog = api_env.service.catalog
    started = threading.Event()
    disconnect = asyncio.Event()
    class Request:
        async def receive(self):
            await disconnect.wait()
            return {"type": "http.disconnect"}
    def long_query(db):
        with db.read_snapshot() as conn:
            started.set()
            return conn.execute("WITH RECURSIVE n(x) AS (VALUES(0) UNION ALL SELECT x+1 FROM n WHERE x<100000000) SELECT sum(x) FROM n").fetchone()[0]
    monkeypatch.setattr(map_api, "_read", lambda request: catalog)
    async def run():
        task = asyncio.create_task(map_api._disconnectable_read(Request(), long_query))
        assert await asyncio.to_thread(started.wait, 5)
        disconnect.set()
        response = await asyncio.wait_for(task, 5)
        assert response.status_code == 499
        workers = catalog_reads._workers(catalog)
        for _ in range(200):
            with workers._lock:
                active = bool(workers._requests)
            if not active:
                break
            await asyncio.sleep(.01)
        with workers._lock:
            assert not workers._requests
        result = await asyncio.wait_for(catalog_reads.run_catalog_read(catalog, lambda db: db.read_one("SELECT 1 AS n")["n"]), 5)
        assert result == 1
    asyncio.run(run())


def test_map_page_and_points_batch_time_without_filesystem(api_env, monkeypatch):
    from photo_search.api import map_api
    from photo_search.taken_time import read as time_read

    _seed_map(api_env, count=52)
    catalog = api_env.service.catalog
    with catalog.write() as conn:
        conn.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (time_contract.RULES_VERSION_KEY, str(time_contract.RULES_VERSION)))
        conn.execute("DELETE FROM file_location_creation_times")
    statements = []
    catalog.connection.set_trace_callback(statements.append)
    def forbidden(*args, **kwargs):
        raise AssertionError("unexpected per-item query or filesystem access")
    with monkeypatch.context() as patch:
        patch.setattr(time_read, "asset_view", forbidden)
        patch.setattr(os, "stat", forbidden)
        try:
            page = map_api._map_assets(catalog, limit=48, order="capture_time_desc")
            points = map_api._map_points(catalog, include_display_time=True)
        finally:
            catalog.connection.set_trace_callback(None)
    assert len(page["assets"]) == 48
    assert all("display_time" not in item and "display_time_source" not in item for item in page["assets"])
    assert all("display_time" not in item["properties"] and "display_time_source" not in item["properties"] for item in points["features"])
    assert all("capture_sort" in item["properties"] for item in points["features"])
    assert "catalog_filter_revision" in points and "time_rules_version" in points
    assert sum("JOIN file_location_creation_times" in sql for sql in statements) == 2
    assert not any("FROM asset_media_time_facts WHERE asset_id =" in sql for sql in statements)



def test_default_map_order_uses_asset_id_page_without_time_sort(api_env, monkeypatch):
    from photo_search.api import map_api

    _seed_map(api_env, count=60)
    catalog = api_env.service.catalog
    statements = []
    calls = []
    original = map_api._asset_id_page

    def page(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(map_api, "_asset_id_page", page)
    catalog.connection.set_trace_callback(statements.append)
    try:
        first = map_api._map_assets(catalog, limit=48, order="asset_id_desc")
        assert first["next_cursor"] is not None
        second = map_api._map_assets(catalog, limit=48, order="asset_id_desc", cursor=first["next_cursor"])
    finally:
        catalog.connection.set_trace_callback(None)
    ids = [item["asset_id"] for item in first["assets"] + second["assets"]]
    assert "catalog_filter_revision" in first and "time_rules_version" in first
    assert len(first["assets"]) == 48 and len(ids) == first["total"]
    assert ids == sorted(ids, reverse=True)
    assert len(calls) == 2
    assert not any("ORDER BY time_sort" in sql for sql in statements)

def test_creation_time_uses_only_online_present_locations(api_env):
    from photo_search.api.map_api import _creation_times

    _seed_map(api_env, count=15)
    catalog = api_env.service.catalog
    with catalog.write() as conn:
        first = conn.execute("SELECT location_id,asset_id,source_id FROM file_locations ORDER BY location_id LIMIT 1").fetchone()
        conn.execute("INSERT INTO file_location_creation_times(location_id,created_ns) VALUES (?,?) ON CONFLICT(location_id) DO UPDATE SET created_ns=excluded.created_ns", (first[0], 1000000000000000000))
        conn.execute("UPDATE source_roots SET status='OFFLINE' WHERE source_id=?", (first[2],))
        conn.execute("INSERT INTO source_roots(display_name,root_path,volume_hint,status) VALUES('copy','synthetic-copy','C:','ONLINE')")
        source = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,?,?, ?,1,1,'PRESENT')", (source, 'copy.jpg', 'copy.jpg', first[1]))
        location = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute("INSERT INTO file_location_creation_times VALUES(?,?)", (location, 1100000000000000000))
    with catalog.read_snapshot() as conn:
        assert _creation_times(conn, [first[1]])[first[1]] == datetime.fromtimestamp(1100000000).isoformat(timespec='seconds')
    with catalog.write() as conn:
        conn.execute("UPDATE file_locations SET availability='MISSING' WHERE location_id=?", (location,))
    with catalog.read_snapshot() as conn:
        assert _creation_times(conn, [first[1]]) == {}


def test_cluster_location_projection_rechecks_membership_and_versions(api_env):
    from photo_search.api.queries import _LOCATION_SQL

    _seed_map(api_env)
    plan = api_env.service.catalog.read_all(
        "EXPLAIN QUERY PLAN " + _LOCATION_SQL.format(placeholders="?, ?"), (1, 2)
    )
    assert any("idx_file_locations_asset" in str(row["detail"]) for row in plan)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        viewport = {"west": 119, "south": 29, "east": 122, "north": 32}
        page = (await client.get("/api/v1/map/assets", params={**viewport, "limit": 10})).json()
        selected = [row["asset_id"] for row in page["assets"][:2]]
        assert len(selected) == 2
        body = {**viewport, "asset_ids": selected, "member_version": page["member_version"],
                "catalog_filter_revision": page["catalog_filter_revision"],
                "time_rules_version": page["time_rules_version"]}
        response = await client.post("/api/v1/map/assets/location-summaries", json=body, headers=headers)
        assert response.status_code == 200, response.text
        assert [row["asset_id"] for row in response.json()["assets"]] == selected
        assert all(row["current_location"]["availability"] == "PRESENT" for row in response.json()["assets"])
        assert (await client.post("/api/v1/map/assets/location-summaries", json={**body, "asset_ids": selected + [999999]}, headers=headers)).status_code == 422
        assert (await client.post("/api/v1/map/assets/location-summaries", json={**body, "asset_ids": selected * 25}, headers=headers)).status_code == 422
        assert (await client.post("/api/v1/map/assets/location-summaries", json={**body, "member_version": body["member_version"] + 1}, headers=headers)).status_code == 422
        assert (await client.post("/api/v1/map/assets/location-summaries", json={**body, "asset_ids": [selected[0], selected[0]]}, headers=headers)).status_code == 422
        assert (await client.post("/api/v1/map/assets/location-summaries", json={**body, "time_rules_version": body["time_rules_version"] + 1}, headers=headers)).status_code == 422
        assert (await client.post("/api/v1/map/assets/location-summaries", json=body)).status_code == 403
        assert (await client.post("/api/v1/map/assets/location-summaries", json={**body, "catalog_filter_revision": body["catalog_filter_revision"] + 1}, headers=headers)).status_code == 422
        outside = {**body, "west": -10, "east": 10, "south": -10, "north": 10}
        assert (await client.post("/api/v1/map/assets/location-summaries", json=outside, headers=headers)).status_code == 422
    api_env.scenario(scenario)


def test_map_focus_asset_page_respects_scope_and_order(api_env):
    import pytest
    from fastapi import HTTPException

    from photo_search.api import map_api

    _seed_map(api_env, count=75)
    catalog = api_env.service.catalog
    bounds = dict(west=119.99, south=29.99, east=122.0, north=32.0)
    async def scenario(client):
        await api_env.authenticate(client)
        first = (await client.get("/api/v1/map/assets", params={**bounds, "limit": 10})).json()
        second = (await client.get("/api/v1/map/assets", params={**bounds, "limit": 10, "cursor": first["next_cursor"]})).json()
        target = second["assets"][0]["asset_id"]
        focused = await client.get("/api/v1/map/assets", params={**bounds, "limit": 10, "focus_asset_id": target})
        assert focused.status_code == 200 and focused.json()["assets"][0]["asset_id"] == target
        assert (await client.get("/api/v1/map/assets", params={**bounds, "focus_asset_id": 999999})).status_code == 404
        assert (await client.get("/api/v1/map/assets", params={**bounds, "focus_asset_id": 9223372036854775808})).status_code == 422
    api_env.scenario(scenario)
    for order in ("asset_id_desc", "capture_time_desc", "capture_time_asc"):
        first = map_api._map_assets(catalog, **bounds, order=order, limit=10)
        second = map_api._map_assets(catalog, **bounds, order=order, limit=10, cursor=first["next_cursor"])
        target = second["assets"][3]["asset_id"]
        focused = map_api._map_assets(catalog, **bounds, order=order, limit=10, focus_asset_id=target)
        assert focused["assets"][0]["asset_id"] == target
        assert focused["total"] == first["total"]
        assert focused["assets"][:7] == second["assets"][3:]
        again = map_api._map_assets(catalog, **bounds, order=order, limit=10, anchor=focused["start_cursor"])
        assert again["assets"] == focused["assets"]
        with pytest.raises(HTTPException) as missing:
            map_api._map_assets(catalog, **bounds, order=order, limit=10, focus_asset_id=999999)
        assert missing.value.status_code == 404
        with pytest.raises(HTTPException) as conflict:
            map_api._map_assets(catalog, **bounds, order=order, limit=10, focus_asset_id=target, cursor=first["next_cursor"])
        assert conflict.value.status_code == 422


def test_map_effective_time_paging_unknown_tail_and_focus(api_env):
    import pytest
    from fastapi import HTTPException

    from photo_search.api import map_api
    from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state

    _seed_map(api_env, count=15)
    catalog = api_env.service.catalog
    with catalog.write() as conn:
        initialize_state(conn, offset_minutes=0)
        backfill_batch(conn, now_ms=1)
        backfill_batch(conn, now_ms=2)
        conn.execute("UPDATE asset_effective_times SET effective_time_sort=CASE WHEN asset_id%3=0 THEN NULL ELSE 100+asset_id%2 END, "
                     "effective_time_source=CASE WHEN asset_id%3=0 THEN 'UNKNOWN' ELSE 'FILE_MTIME' END")
        conn.execute("INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) VALUES(3,100,'EXIF_ROOT','LOW')")
    all_ids = [int(item["asset_id"]) for item in map_api._map_assets(catalog, limit=100)["assets"]]
    root_reference = next(item for item in map_api._map_assets(catalog, order="effective_time_desc", limit=100)["assets"] if item["asset_id"] == 3)
    assert root_reference["capture_time"]["time_source"] == "EXIF_ROOT"
    assert root_reference["display_time"] is None and root_reference["display_time_source"] == "unknown"
    for order in ("effective_time_asc", "effective_time_desc"):
        result, cursor = [], None
        while True:
            page = map_api._map_assets(catalog, order=order, cursor=cursor, limit=3)
            result.extend(item["asset_id"] for item in page["assets"])
            cursor = page["next_cursor"]
            if not cursor:
                break
        known = [value for value in all_ids if value % 3]
        known.sort(key=lambda x: (100 + x % 2, x), reverse=order.endswith("desc"))
        unknown = sorted((value for value in all_ids if value % 3 == 0), reverse=order.endswith("desc"))
        assert result == known + unknown
        focused = map_api._map_assets(catalog, order=order, focus_asset_id=unknown[0], limit=3)
        assert focused["assets"][0]["asset_id"] == unknown[0]
        with pytest.raises(HTTPException):
            map_api._map_assets(catalog, order="capture_time_desc", cursor=page["start_cursor"])


def test_video_time_update_keeps_map_cache_but_invalidates_time_cursor(api_env):
    import pytest
    from fastapi import HTTPException

    from photo_search.api import map_api
    from photo_search.api.catalog_reads import map_count_cache
    from photo_search.media.video import parse_probe
    from photo_search.media.video_store import publish_video_facts

    _seed_map(api_env)
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id JOIN asset_geo_facts g ON g.asset_id=a.asset_id WHERE g.status='VALID' AND g.input_revision=a.sha256 ORDER BY a.asset_id LIMIT 1")
    def publish(raw):
        facts = parse_probe({"streams":[{"codec_type":"video","codec_name":"h264"}],"format":{"tags":{"creation_time":raw,"location":"+00.0+000.0/"}}})
        with catalog.write() as db:
            assert publish_video_facts(db,asset_id=int(row["asset_id"]),location_id=int(row["location_id"]),input_revision=str(row["sha256"]),observed_size=int(row["size"]),observed_mtime_ns=int(row["mtime_ns"]),facts=facts,poster_time_ms=1000,now_ms=1)
    publish("2024-12-31T23:00:00Z")
    first = map_api._map_assets(catalog,limit=2,order="capture_time_desc")
    assert first["next_cursor"]
    before_map = catalog.read_one("SELECT revision FROM map_member_revision")[0]
    before_filter = catalog.read_one("SELECT revision FROM catalog_filter_revision")[0]
    before_cache = dict(map_count_cache(catalog)._values)
    assert before_cache
    publish("2025-01-01T23:00:00Z")
    assert catalog.read_one("SELECT revision FROM map_member_revision")[0] == before_map
    assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == before_filter + 1
    with pytest.raises(HTTPException) as exc:
        map_api._map_assets(catalog,limit=2,order="capture_time_desc",cursor=first["next_cursor"])
    assert exc.value.status_code == 422
    statements = []
    catalog.connection.set_trace_callback(statements.append)
    try:
        again = map_api._map_assets(catalog,limit=2,order="capture_time_desc")
    finally:
        catalog.connection.set_trace_callback(None)
    assert again["total"] == first["total"]
    assert dict(map_count_cache(catalog)._values) == before_cache
    assert not any("SELECT COUNT(*) FROM assets a JOIN asset_media_geo_facts" in sql for sql in statements)


def test_unpublished_video_time_never_uses_local_creation_across_surfaces(api_env, monkeypatch):
    from datetime import timedelta
    from types import SimpleNamespace

    from photo_search.api import map_api, queries
    from photo_search.media.cache import MediaCache
    from photo_search.media.video import parse_probe
    from photo_search.media.video_store import publish_video_facts
    from photo_search.taken_time.effective_catalog import (
        backfill_batch,
        initialize_state,
        video_display_context,
    )

    _seed_map(api_env, count=15)
    catalog = api_env.service.catalog
    rows = catalog.read_all("SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id WHERE l.relative_path LIKE 'map%' ORDER BY a.asset_id LIMIT 5")
    photo, pending, captured, mixed, mtime_only = [int(row["asset_id"]) for row in rows]
    assert len({photo,pending,captured,mixed,mtime_only}) == 5
    with catalog.write() as db:
        db.execute("UPDATE effective_time_backfill SET complete=0")
        for index in (1,2,4):
            db.execute("UPDATE file_locations SET relative_path=?,path_key=? WHERE location_id=?", (f'video-{index}.MP4',f'video-{index}.mp4',rows[index]["location_id"]))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,'mixed.mp4','mixed.mp4',?,1,1,'PRESENT')", (mixed,))
        for row in rows[:4]:
            db.execute("INSERT INTO file_location_creation_times(location_id,created_ns) VALUES(?,?) ON CONFLICT(location_id) DO UPDATE SET created_ns=excluded.created_ns", (row["location_id"],1700000000000000000))
        db.executemany("UPDATE file_locations SET mtime_ns=? WHERE location_id=?", [(1700003600000000000, rows[index]["location_id"]) for index in (0,1,3)])
        db.execute("DELETE FROM file_location_creation_times WHERE location_id=?", (rows[4]["location_id"],))
        from photo_search.taken_time.contract import civil_key
        db.execute("INSERT INTO asset_metadata(asset_id,taken_at_raw,taken_at_sort,time_source,time_confidence) VALUES(?, '2024-06-01', ?, 'EXIF_ORIGINAL', 'HIGH') ON CONFLICT(asset_id) DO UPDATE SET taken_at_raw=excluded.taken_at_raw,taken_at_sort=excluded.taken_at_sort,time_source=excluded.time_source,time_confidence=excluded.time_confidence,timezone_offset=NULL", (pending,civil_key(2024,6,1)))
        facts = parse_probe({"streams":[{"codec_type":"video","codec_name":"h264"}], "format":{"tags":{"creation_time":"2024-12-31T23:00:00Z","location":"+30.0+120.0/"}}})
        assert publish_video_facts(db,asset_id=captured,location_id=int(rows[2]["location_id"]),input_revision=str(rows[2]["sha256"]),observed_size=int(rows[2]["size"]),observed_mtime_ns=int(rows[2]["mtime_ns"]),facts=facts,poster_time_ms=1000,now_ms=1)
        no_capture = parse_probe({"streams":[{"codec_type":"video","codec_name":"h264"}], "format":{"tags":{"location":"+30.0+120.0/"}}})
        assert publish_video_facts(db,asset_id=mtime_only,location_id=int(rows[4]["location_id"]),input_revision=str(rows[4]["sha256"]),observed_size=int(rows[4]["size"]),observed_mtime_ns=int(rows[4]["mtime_ns"]),facts=no_capture,poster_time_ms=1000,now_ms=1)
    assert pending in video_display_context(catalog.connection,[pending])
    assert mixed not in video_display_context(catalog.connection,[mixed])
    for offset in (0,8,9):
        class LocalDateTime(datetime):
            @classmethod
            def fromtimestamp(cls, timestamp, tz=None):
                return datetime(1970,1,1) + timedelta(seconds=timestamp,hours=offset)
        monkeypatch.setattr(queries,"dt",SimpleNamespace(datetime=LocalDateTime))
        monkeypatch.setattr(map_api,"datetime",LocalDateTime)
        expected_photo = LocalDateTime.fromtimestamp(1700000000).isoformat(timespec='seconds')
        statements=[]
        catalog.connection.set_trace_callback(statements.append)
        try:
            cards = queries.search_card_metadata(catalog,[photo,pending,captured,mixed,mtime_only])
            random = queries.random_asset_summaries(catalog,MediaCache.open(catalog.data_root),[photo,pending,captured,mixed,mtime_only],source_id=None)
            page = map_api._map_assets(catalog,limit=50)
            points = map_api._map_points(catalog,include_display_time=True)
        finally:
            catalog.connection.set_trace_callback(None)
        assert cards[photo]["display_time"] == {"source":"creation","value":expected_photo}
        assert cards[mixed]["display_time"] == {"source":"creation","value":expected_photo}
        for asset_id in (pending,mtime_only):
            assert cards[asset_id]["display_time"] == {"source":"pending","value":None}
        assert cards[captured]["display_time"] == {"source":"capture","value":"2025-01-01T07:00:00.000"}
        by_random = {item["asset_id"]:item for item in random}
        by_map = {item["asset_id"]:item for item in page["assets"]}
        by_point = {feature["properties"]["asset_id"]:feature["properties"] for feature in points["features"]}
        for asset_id in (pending,mtime_only):
            assert by_random[asset_id]["display_time"] == {"source":"pending","value":None}
            assert (by_map[asset_id]["display_time_source"],by_map[asset_id]["display_time"]) == ("pending",None)
            assert (by_point[asset_id]["display_time_source"],by_point[asset_id]["display_time"]) == ("pending",None)
        assert by_random[captured]["display_time"]["value"] == by_map[captured]["display_time"] == by_point[captured]["display_time"] == "2025-01-01T07:00:00.000"
        # One set-based projection per surface, never one query per video.
        projections = [sql for sql in statements if "v.capture_time_raw,v.capture_time_sort,v.timezone_offset" in sql]
        assert len(projections) <= 4
    assert map_api._creation_times(catalog.connection,[pending,mtime_only]) == {}
    from photo_search.api.timeline import timeline_page
    timeline = timeline_page(catalog,time_basis="effective",limit=50)
    assert timeline["time_organizing"] is True
    timeline_items = {item["asset_id"]:item for item in timeline["assets"]}
    assert timeline_items[mixed]["media_type"] == "photo"
    dated = timeline_page(catalog,time_basis="capture",bucket="capture",year=2024,limit=50)
    assert pending not in {item["asset_id"] for item in dated["assets"]}
    waiting = timeline_page(catalog,time_basis="capture",bucket="pending",limit=50)
    assert pending in {item["asset_id"] for item in waiting["assets"]}
    from photo_search.taken_time import contract as time_contract
    from photo_search.taken_time import read as time_read
    predicate, values = time_read.capture_predicate(catalog.connection, time_contract.parse_capture_range("2024-01-01", "2025-01-01"))
    assert catalog.connection.execute("SELECT count(*) FROM assets a WHERE a.asset_id=? AND " + predicate, [pending, *values]).fetchone()[0] == 0
    assert time_read.asset_view(catalog.connection, pending) is None
    for asset_id in (pending,mtime_only):
        assert (timeline_items[asset_id]["date_state"],timeline_items[asset_id]["time_label"],timeline_items[asset_id]["display_time"]) == ("pending","时间待处理",None)
    assert timeline_items[captured]["date_state"] == "capture"
    async def check_details(client):
        await api_env.authenticate(client)
        waiting = await client.get(f"/api/v1/assets/{pending}")
        assert waiting.status_code == 200
        assert waiting.json()["media_type"] == "video" and waiting.json()["effective_time"] is None
        assert waiting.json()["taken_time"] is None
        with_time = await client.get(f"/api/v1/assets/{captured}")
        assert with_time.status_code == 200
        assert with_time.json()["taken_time"]["timezone_offset_minutes"] == 0
        assert with_time.json()["taken_time"]["taken_at"] == "2025-01-01T07:00:00.000"
    api_env.scenario(check_details)
    with catalog.write() as db:
        initialize_state(db,offset_minutes=0)
        backfill_batch(db,now_ms=1)
        backfill_batch(db,now_ms=1)
        from photo_search.taken_time.effective_catalog import video_migration_batch
        while not video_migration_batch(db,now_ms=1)["complete"]:
            pass
    cards = queries.search_card_metadata(catalog,[photo,pending,captured,mixed,mtime_only])
    assert cards[pending]["display_time"] == {"source":"creation","value":"2023-11-15T06:13:20.000"}
    assert cards[captured]["display_time"] == {"source":"capture","value":"2025-01-01T07:00:00.000"}
    assert cards[photo]["display_time"] == {"source":"creation","value":"2023-11-14T22:13:20.000"}
    random = {item["asset_id"]: item for item in queries.random_asset_summaries(catalog, MediaCache.open(catalog.data_root), [pending,captured,mtime_only], source_id=None)}
    page = {item["asset_id"]: item for item in map_api._map_assets(catalog,limit=50)["assets"]}
    points = {feature["properties"]["asset_id"]: feature["properties"] for feature in map_api._map_points(catalog,include_display_time=True)["features"]}
    timeline = {item["asset_id"]: item for item in timeline_page(catalog,time_basis="effective",limit=50)["assets"]}
    capture_unknown = timeline_page(catalog,time_basis="capture",bucket="unknown",limit=50)
    assert mtime_only in {item["asset_id"] for item in capture_unknown["assets"]}
    assert next(item for item in capture_unknown["assets"] if item["asset_id"] == mtime_only)["date_state"] == "unknown"
    for asset_id in (pending,captured,mtime_only):
        expected = cards[asset_id]["display_time"]["value"]
        assert expected is not None
        assert random[asset_id]["display_time"]["value"] == expected
        assert page[asset_id]["display_time"] == points[asset_id]["display_time"] == expected
        assert timeline[asset_id]["display_time"] == expected


def test_untrusted_video_capture_is_pending_before_historical_repair(api_env):
    from photo_search.api import map_api, queries
    from photo_search.api.timeline import timeline_page
    from photo_search.media.video import parse_probe
    from photo_search.media.video_store import publish_video_facts
    from photo_search.taken_time.contract import civil_key

    _seed_map(api_env, count=15)
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id JOIN asset_geo_facts g ON g.asset_id=a.asset_id WHERE g.status='VALID' AND g.input_revision=a.sha256 ORDER BY a.asset_id LIMIT 1")
    asset_id = int(row["asset_id"])
    facts = parse_probe({"streams":[{"codec_type":"video","codec_name":"h264"}],"format":{"tags":{"creation_time":"2024-12-31T23:00:00Z","location":"+00.0+000.0/"}}})
    with catalog.write() as db:
        assert publish_video_facts(db,asset_id=asset_id,location_id=int(row["location_id"]),input_revision=str(row["sha256"]),observed_size=int(row["size"]),observed_mtime_ns=int(row["mtime_ns"]),facts=facts,poster_time_ms=1000,now_ms=1)
        db.execute("UPDATE asset_video_metadata SET capture_time_sort=? WHERE asset_id=?", (civil_key(2024,12,31,23),asset_id))
    legacy = queries.search_card_metadata(catalog,[asset_id])[asset_id]
    assert legacy["display_time"] == {"source":"capture","value":"2024-12-31T23:00:00.000"}
    from photo_search.api.timeline import timeline_periods
    dated = timeline_page(catalog,time_basis="capture",bucket="capture",year=2024,limit=50)
    assert asset_id in {item["asset_id"] for item in dated["assets"]}
    counts_before = timeline_periods(catalog,time_basis="capture")["counts"]
    from photo_search.taken_time import read as time_read
    trusted_before = time_read.counts(catalog.connection)[2]
    with catalog.write() as db:
        db.execute("UPDATE asset_video_metadata SET capture_time_raw='invalid' WHERE asset_id=?", (asset_id,))
    from photo_search.taken_time import contract as time_contract
    from photo_search.taken_time import read as time_read
    predicate, values = time_read.capture_predicate(catalog.connection, time_contract.parse_capture_range("2024-01-01", "2025-01-01"))
    assert catalog.connection.execute("SELECT count(*) FROM assets a WHERE a.asset_id=? AND " + predicate, [asset_id, *values]).fetchone()[0] == 0
    assert asset_id not in time_read.asset_views(catalog.connection, [asset_id])
    assert time_read.asset_view(catalog.connection, asset_id) is None
    assert time_read.counts(catalog.connection)[2] == trusted_before - 1
    for basis in ("capture", "effective"):
        dated = timeline_page(catalog,time_basis=basis,bucket="capture",year=2024,limit=50)
        assert asset_id not in {item["asset_id"] for item in dated["assets"]}
        pending_page = timeline_page(catalog,time_basis=basis,bucket="pending",limit=50)
        assert asset_id in {item["asset_id"] for item in pending_page["assets"]}
        counts_after = timeline_periods(catalog,time_basis=basis)["counts"]
        assert counts_after["trusted"] == counts_before["trusted"] - 1
        assert counts_after["pending"] == counts_before["pending"] + 1
    card = queries.search_card_metadata(catalog,[asset_id])[asset_id]
    assert card["display_time"] == {"source":"pending","value":None} and card["capture_time"] is None
    mapped = next(item for item in map_api._map_assets(catalog,limit=50)["assets"] if item["asset_id"] == asset_id)
    assert (mapped["display_time_source"],mapped["display_time"]) == ("pending",None)
    point = next(feature["properties"] for feature in map_api._map_points(catalog,include_display_time=True)["features"] if feature["properties"]["asset_id"] == asset_id)
    assert (point["display_time_source"],point["display_time"],point["capture_sort"]) == ("pending",None,None)
    for basis in ("effective", "capture"):
        item = next(item for item in timeline_page(catalog,time_basis=basis,limit=50)["assets"] if item["asset_id"] == asset_id)
        assert (item["date_state"],item["time_label"],item["display_time"],item["time_confidence"]) == ("pending","时间待处理",None,None)
    async def scenario(client):
        await api_env.authenticate(client)
        detail = await client.get(f"/api/v1/assets/{asset_id}")
        assert detail.status_code == 200
        assert detail.json()["taken_time"] is None and detail.json()["effective_time"] is None
    api_env.scenario(scenario)


def test_video_migration_publication_keeps_timeline_and_map_consistent(api_env):
    import pytest
    from fastapi import HTTPException

    from photo_search.api import map_api, queries
    from photo_search.api.timeline import timeline_page, timeline_periods
    from photo_search.media.video import parse_probe
    from photo_search.media.video_store import publish_video_facts
    from photo_search.taken_time.contract import civil_key
    from photo_search.taken_time.effective_catalog import (
        backfill_batch,
        initialize_state,
        published_views,
        video_migration_batch,
    )

    _seed_map(api_env, count=15)
    catalog = api_env.service.catalog
    rows = catalog.read_all("SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id JOIN asset_geo_facts g ON g.asset_id=a.asset_id WHERE g.status='VALID' AND g.input_revision=a.sha256 ORDER BY a.asset_id LIMIT 3")
    photo, waiting, capture = [int(row['asset_id']) for row in rows]
    with catalog.write() as db:
        for row in rows[1:]:
            db.execute("UPDATE file_locations SET relative_path=?,path_key=? WHERE location_id=?", (f"c-{row['asset_id']}.mp4",f"c-{row['asset_id']}.mp4",row['location_id']))
        facts = parse_probe({"streams":[{"codec_type":"video","codec_name":"h264"}],"format":{"tags":{"creation_time":"2024-12-31T23:00:00Z","location":"+30.0+120.0/"}}})
        assert publish_video_facts(db,asset_id=capture,location_id=int(rows[2]['location_id']),input_revision=str(rows[2]['sha256']),observed_size=int(rows[2]['size']),observed_mtime_ns=int(rows[2]['mtime_ns']),facts=facts,poster_time_ms=1000,now_ms=1)
        db.execute("UPDATE asset_video_metadata SET capture_time_sort=? WHERE asset_id=?", (civil_key(2024,12,31,23),capture))
        initialize_state(db,offset_minutes=0)
        backfill_batch(db,now_ms=1)
        backfill_batch(db,now_ms=2)
        db.execute("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='FILE_MTIME' WHERE asset_id=?",(civil_key(1999,1,1),waiting))
        db.execute("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='FILE_MTIME' WHERE asset_id=?",(civil_key(2001,1,1),photo))
        db.execute("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='FILE_MTIME' WHERE asset_id=?",(civil_key(2002,1,1),capture))
        db.executemany("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(?,1)",[(photo,),(waiting,),(capture,)])
    views=published_views(catalog.connection,[photo,waiting,capture])
    assert (views[waiting]['value'],views[waiting]['state'],views[waiting]['source']) == (None,'PENDING','UNKNOWN')
    assert views[photo]['sort_key'] == civil_key(2001,1,1)
    assert views[capture]['sort_key'] == civil_key(2024,12,31,23) and views[capture]['source'] == 'CAPTURE'
    from photo_search.favorites import list_favorites
    from photo_search.media.cache import MediaCache
    favorite=list_favorites(catalog,MediaCache.open(catalog.data_root),order='effective_desc',limit=10)
    assert [item['asset_id'] for item in favorite['assets']]==[capture,photo,waiting]
    random={item['asset_id']:item for item in queries.random_asset_summaries(catalog,MediaCache.open(catalog.data_root),[waiting,capture],source_id=None)}
    assert random[waiting]['display_time']=={'source':'pending','value':None}
    points={item['properties']['asset_id']:item['properties'] for item in map_api._map_points(catalog,include_display_time=True)['features']}
    assert points[waiting]['display_time_source']=='pending' and points[waiting]['display_time'] is None
    assert points[capture]['display_time']=='2024-12-31T23:00:00.000'
    async def check_detail(client):
        await api_env.authenticate(client)
        detail=await client.get(f'/api/v1/assets/{waiting}')
        assert detail.status_code==200 and detail.json()['effective_time']['state']=='PENDING'
    api_env.scenario(check_detail)
    assert catalog.read_one('SELECT effective_time_sort FROM asset_effective_times WHERE asset_id=?',(waiting,))[0] == civil_key(1999,1,1)
    pending = timeline_page(catalog,time_basis='effective',bucket='pending',limit=60)
    assert waiting in [item['asset_id'] for item in pending['assets']]
    estimated = timeline_page(catalog,time_basis='effective',bucket='estimated',limit=60)
    assert waiting not in [item['asset_id'] for item in estimated['assets']]
    dated = timeline_page(catalog,time_basis='effective',year=1999,limit=60)
    assert waiting not in [item['asset_id'] for item in dated['assets']]
    years=timeline_periods(catalog,time_basis='effective')['years']
    assert 1999 not in [row['year'] for row in years]
    filtered=timeline_page(catalog,time_basis='effective',effective_from='1999-01-01',effective_to_exclusive='2000-01-01',limit=60)
    assert waiting not in [item['asset_id'] for item in filtered['assets']]
    navigation=timeline_page(catalog,time_basis='effective',navigation_range=True)
    assert navigation['earliest'] != '1999-01-01'
    seek=timeline_page(catalog,time_basis='effective',seek_date='1999-01-01',limit=2)
    assert seek.get('seek_asset_id') != waiting
    forward=[]
    cursor=None
    while True:
        page=timeline_page(catalog,time_basis='effective',limit=2,cursor=cursor)
        forward.extend(item['asset_id'] for item in page['assets'])
        cursor=page['next_cursor']
        if not cursor:
            break
    assert len(forward)==len(set(forward)) and forward.index(waiting)>forward.index(capture)
    back=timeline_page(catalog,time_basis='effective',limit=2,before_cursor=page['assets'][0]['anchor'])
    assert [item['asset_id'] for item in back['assets']] == forward[-len(page['assets'])-len(back['assets']):-len(page['assets'])]
    for order in ('effective_time_asc','effective_time_desc'):
        full=map_api._map_assets(catalog,order=order,limit=100)
        ids=[item['asset_id'] for item in full['assets']]
        assert ids.index(waiting) > ids.index(photo) and ids.index(waiting) > ids.index(capture)
        assert map_api._map_assets(catalog,order=order,focus_asset_id=waiting,limit=2)['assets'][0]['asset_id']==waiting
        first=map_api._map_assets(catalog,order=order,limit=2)
        cursor=first['next_cursor']
        collected=[item['asset_id'] for item in first['assets']]
        while cursor:
            page=map_api._map_assets(catalog,order=order,limit=2,cursor=cursor)
            collected.extend(item['asset_id'] for item in page['assets'])
            cursor=page['next_cursor']
        assert collected==ids
        reverse_page=map_api._map_assets(catalog,order=order,limit=2,before_cursor=page['start_cursor'])
        assert [item['asset_id'] for item in reverse_page['assets']] == ids[-len(page['assets'])-len(reverse_page['assets']):-len(page['assets'])]
        cell_args={'west':-180,'south':-90,'east':180,'north':90,'cell_id':'w:0:0','grid_zoom':0,'order':order,'limit':2}
        cell_ids=[]
        cell_cursor=None
        while True:
            cell_page=map_api._map_assets(catalog,**cell_args,cursor=cell_cursor)
            cell_ids.extend(item['asset_id'] for item in cell_page['assets'])
            cell_cursor=cell_page['next_cursor']
            if not cell_cursor:
                break
        assert cell_ids==ids
    old_cursor=map_api._map_assets(catalog,order='effective_time_desc',limit=2)['next_cursor']
    with catalog.write() as db:
        while not video_migration_batch(db,now_ms=3)['complete']:
            pass
    assert published_views(catalog.connection,[waiting])[waiting]['source'] in ('FILE_MTIME','FILE_CREATION')
    with pytest.raises(HTTPException):
        map_api._map_assets(catalog,order='effective_time_desc',limit=2,cursor=old_cursor)
    assert queries.search_card_metadata(catalog,[waiting])[waiting]['display_time']['value'] is not None


def test_effective_time_actual_query_plans_during_and_after_video_migration(api_env, record_property):
    from photo_search.api import map_api
    from photo_search.api.timeline import timeline_page
    from photo_search.taken_time.effective_catalog import (
        VIDEO_VERSION_KEY,
        backfill_batch,
        initialize_state,
    )

    _seed_map(api_env,count=15)
    catalog=api_env.service.catalog
    with catalog.write() as db:
        initialize_state(db,offset_minutes=0)
        backfill_batch(db,now_ms=1)
        backfill_batch(db,now_ms=2)
    plans={}
    for phase in ('pending','complete'):
        if phase=='complete':
            with catalog.write() as db:
                db.execute("INSERT INTO metadata(key,value) VALUES(?,?)",(VIDEO_VERSION_KEY,'1'))
        statements=[]
        catalog.connection.set_trace_callback(statements.append)
        try:
            timeline_page(catalog,time_basis='effective',limit=5)
            map_api._map_assets(catalog,order='effective_time_desc',limit=5)
        finally:
            catalog.connection.set_trace_callback(None)
        timeline_sql=next(sql for sql in statements if sql.lstrip().upper().startswith('SELECT') and 'AS timeline_sort' in sql)
        map_sql=next(sql for sql in statements if sql.lstrip().upper().startswith('SELECT') and 'AS time_rank' in sql)
        for name,sql in (('timeline',timeline_sql),('map',map_sql)):
            plans[phase+'_'+name]=[str(row[3]) for row in catalog.connection.execute('EXPLAIN QUERY PLAN '+sql)]
    assert all(plans.values())
    record_property('actual_query_plans',str(plans))
