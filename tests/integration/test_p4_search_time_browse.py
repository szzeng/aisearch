"""Read-only time browsing over the existing bounded semantic candidate session."""

from __future__ import annotations

from datetime import datetime

from photo_search.search.retrieval import SearchScope
from photo_search.search.sessions import SessionEntry


def test_time_window_preserves_video_projection_and_original_rank(api_env):
    api_env.add_photo("video-projection.jpg", size=(24, 16))
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT asset_id,sha256 FROM assets")
    asset_id = int(row["asset_id"])
    with catalog.write() as conn:
        conn.execute(
            "INSERT INTO asset_video_metadata(asset_id,input_revision,probe_status,duration_ms,"
            "capture_time_sort,time_source,time_confidence,timezone_offset,capture_time_raw,geo_status,datum_status,"
            "raw_fields_checksum_sha256,geo_fact_id,fact_revision,poster_time_ms,processor_id,updated_at) "
            "VALUES(?,?,'READY',12500,63850161600000,'VIDEO_CONTAINER','HIGH',0,'2024-05-01T04:00:00Z','ABSENT','ABSENT',?,'g',1,1500,'test',1)",
            (asset_id, row["sha256"], "0" * 64),
        )
        revision = int(conn.execute("SELECT revision FROM catalog_filter_revision WHERE revision_id=1").fetchone()[0])
        suggestion = int(conn.execute("SELECT revision FROM place_suggestion_revision WHERE revision_id=1").fetchone()[0])
    session = api_env.context.search_sessions.create(
        query_hash="video-time", entries=[SessionEntry(asset_id, score=0.8, matched_by={"vector": 1},
                  hit_reason="SEMANTIC", matched_text=("filename",), semantic_ready=True)],
        profile_id=None, image_generation_id=None, space_id=None, dimension=None,
        catalog_filter_revision=revision, suggestion_revision=suggestion, fusion_config={},
        query={"text": "test"}, filters={"availability": "present"}, channels={}, pending_semantic=None,
        search_projection={}, state="OK", extra={"search_scope": SearchScope.build(availability="present"),
                                                    "requested_profile_id": None})
    async def scenario(client):
        await api_env.authenticate(client)
        rank = await client.get(f"/api/v1/search/sessions/{session.session_id}/rank-window", params={"include_locations": "true"})
        time = await client.get(f"/api/v1/search/sessions/{session.session_id}/time", params={"windowed": "true", "include_locations": "true"})
        assert rank.status_code == time.status_code == 200
        ranked, timed = rank.json()["assets"][0], time.json()["assets"][0]
        for key in ("asset_id", "rank", "score", "matched_by", "hit_reason", "matched_text",
                    "media_type", "duration_ms", "match_time_ms"):
            assert timed[key] == ranked[key]
        assert timed["semantic_rank"] == 1
        assert (timed["media_type"], timed["duration_ms"], timed["match_time_ms"]) == ("video", 12500, 1500)
        assert timed["capture_time"]["time_source"] == "VIDEO_CONTAINER"
        assert timed["display_time"]["source"] == "capture"
        assert timed["current_location"]["relative_path"] == "video-projection.jpg"
        assert timed["display_time"] == ranked["display_time"]
    api_env.scenario(scenario)


def test_filter_search_card_time_and_path_use_batched_database_facts(api_env):
    for index in range(3):
        api_env.add_photo(f"folder/item-{index}.jpg", color=(index * 60, 10, 20))
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    rows = catalog.read_all("SELECT l.asset_id,l.location_id,l.relative_path FROM file_locations l ORDER BY l.relative_path")
    with catalog.write() as conn:
        conn.execute("INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
                     "VALUES (?,63850161600000,'EXIF_ORIGINAL','HIGH')", (rows[0]["asset_id"],))
        conn.execute("INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
                     "VALUES (?,NULL,'FILE_MTIME','LOW')", (rows[1]["asset_id"],))
        conn.execute("INSERT OR REPLACE INTO file_location_creation_times(location_id,created_ns) VALUES (?,?)",
                     (rows[1]["location_id"], 1700000000000000000))
        copy = conn.execute(
            "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
            "VALUES(?,?,?,?,1,1,'PRESENT')",
            (source["source_id"], "copy/item-1.jpg", "copy/item-1.jpg", rows[1]["asset_id"]),
        ).lastrowid
        conn.execute("INSERT INTO file_location_creation_times(location_id,created_ns) VALUES (?,?)",
                     (copy, 1600000000000000000))
        conn.execute("DELETE FROM file_location_creation_times WHERE location_id=?", (rows[2]["location_id"],))
    from photo_search.api.queries import search_card_metadata
    statements: list[str] = []
    catalog.connection.set_trace_callback(statements.append)
    try:
        search_card_metadata(catalog, [int(row["asset_id"]) for row in rows])
    finally:
        catalog.connection.set_trace_callback(None)
    assert sum("FROM file_locations AS l" in sql for sql in statements) == 1
    assert sum("FROM asset_media_time_facts" in sql for sql in statements) == 1
    assert sum("FROM file_location_creation_times" in sql for sql in statements) == 1
    async def scenario(client):
        csrf = await api_env.authenticate(client)
        body = {"request_id":"display-metadata", "original_query":"", "page_size":10}
        for order in ("asset_id", "capture_desc"):
            response = await client.post("/api/v1/search/filter-window", params={"order":order},
                                         headers=api_env.post_headers(csrf), json=body)
            assert response.status_code == 200, response.text
            hits = {int(hit["asset_id"]): hit for hit in response.json()["assets"]}
            assert hits[rows[0]["asset_id"]]["display_time"]["source"] == "capture"
            fallback = hits[rows[1]["asset_id"]]
            assert fallback["display_time"] == {"source":"creation", "value":datetime.fromtimestamp(1700000000).isoformat(timespec="seconds")}
            assert fallback["current_location"]["relative_path"].replace("\\", "/") == "folder/item-1.jpg"
            assert fallback["location_count"] == 2
            assert hits[rows[2]["asset_id"]]["display_time"] == {"source":"unknown", "value":None}
    api_env.scenario(scenario)


def test_semantic_time_browse_sorts_only_frozen_candidates_and_rejects_stale_revision(api_env) -> None:
    for index in range(4):
        api_env.add_photo(
            f"time-browse/{index}.jpg",
            size=(24, 16),
            color=(index * 40, index * 30, index * 20),
        )
    source = api_env.service.register_source(
        display_name="time-browse fixture", root_path=api_env.library
    )
    api_env.service.run_scan(source["source_id"])
    catalog = api_env.service.catalog
    ids = [int(row[0]) for row in catalog.read_all("SELECT asset_id FROM assets ORDER BY asset_id")]
    with catalog.write() as conn:
        for asset_id, sort_key in zip(ids[:3], (100, 300, 300), strict=True):
            conn.execute(
                "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
                "VALUES(?,?,'EXIF_ORIGINAL','MEDIUM')",
                (asset_id, sort_key),
            )
        catalog_revision = int(conn.execute(
            "SELECT revision FROM catalog_filter_revision WHERE revision_id=1"
        ).fetchone()[0])
        suggestion_revision = int(conn.execute(
            "SELECT revision FROM place_suggestion_revision WHERE revision_id=1"
        ).fetchone()[0])

    session = api_env.context.search_sessions.create(
        query_hash="time-browse-query-hash",
        entries=[
            SessionEntry(asset_id, score=1.0 / (rank + 1), matched_by={"vector": rank},
                         hit_reason="SEMANTIC", semantic_ready=True)
            for rank, asset_id in enumerate(ids[:3])
        ],
        profile_id=None,
        image_generation_id=None,
        space_id=None,
        dimension=None,
        catalog_filter_revision=catalog_revision,
        suggestion_revision=suggestion_revision,
        fusion_config={},
        query={"text": "semantic fixture"},
        filters={"availability": "present"},
        channels={"vector": {"engaged": True}},
        pending_semantic=None,
        search_projection={},
        state="OK",
        extra={
            "search_scope": SearchScope.build(availability="present"),
            "requested_profile_id": None,
        },
    )

    async def scenario(client):
        await api_env.authenticate(client)
        first = await client.get(
            f"/api/v1/search/sessions/{session.session_id}/time", params={"limit": 2}
        )
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["candidate_scope"] == "current_semantic_candidate_snapshot"
        assert body["candidates_truncated"] is False
        assert [item["asset_id"] for item in body["assets"]] == [ids[2], ids[1]]
        assert [item["semantic_rank"] for item in body["assets"]] == [3, 2]
        assert all("current_location" not in item for item in body["assets"])
        located = await client.get(f"/api/v1/search/sessions/{session.session_id}/time",
                                   params={"limit": 2, "include_locations": "true"})
        assert located.status_code == 200, located.text
        located_body = located.json()
        assert [item["asset_id"] for item in located_body["assets"]] == [ids[2], ids[1]]
        assert located_body["next_cursor"] == body["next_cursor"]
        assert all(item["location_count"] == 1 and item["current_location"]["availability"] == "PRESENT"
                   for item in located_body["assets"])
        second = await client.get(
            f"/api/v1/search/sessions/{session.session_id}/time",
            params={"limit": 2, "cursor": body["next_cursor"]},
        )
        assert second.status_code == 200, second.text
        assert second.json()["assets"][0]["asset_id"] == ids[0]
        time_url = f"/api/v1/search/sessions/{session.session_id}/time"
        reverse_time = await client.get(time_url, params={"limit":2, "before_cursor":second.json()["start_cursor"]})
        assert reverse_time.status_code == 200, reverse_time.text
        assert [item["asset_id"] for item in reverse_time.json()["assets"]] == [ids[2], ids[1]]
        inclusive_time = await client.get(time_url, params={"limit":2, "before_anchor":second.json()["end_cursor"]})
        assert [item["asset_id"] for item in inclusive_time.json()["assets"]] == [ids[1], ids[0]]
        anchored_time = await client.get(time_url, params={"limit":2, "anchor":body["start_cursor"]})
        assert [item["asset_id"] for item in anchored_time.json()["assets"]] == [ids[2], ids[1]]
        legacy_boundary = await client.get(time_url, params={"limit":2, "before_cursor":body["next_cursor"]})
        assert legacy_boundary.status_code == 422 and legacy_boundary.json()["code"] == "INVALID_CURSOR"
        rank_url = f"/api/v1/search/sessions/{session.session_id}/rank-window"
        rank_first = await client.get(rank_url, params={"limit": 2, "include_locations": "true"})
        assert rank_first.status_code == 200, rank_first.text
        assert [item["asset_id"] for item in rank_first.json()["assets"]] == ids[:2]
        _, legacy_offset = api_env.context.search_sessions.decode_cursor(rank_first.json()["legacy_next_cursor"])
        assert legacy_offset == 2
        assert all(item["current_location"]["availability"] == "PRESENT" for item in rank_first.json()["assets"])
        rank_last = await client.get(rank_url, params={"limit": 2, "cursor": rank_first.json()["next_cursor"]})
        assert [item["asset_id"] for item in rank_last.json()["assets"]] == ids[2:3]
        prior = await client.get(rank_url, params={"limit": 2, "before_cursor": rank_last.json()["start_cursor"]})
        assert [item["asset_id"] for item in prior.json()["assets"]] == ids[:2]
        included = await client.get(rank_url, params={"limit": 2, "before_anchor": rank_last.json()["end_cursor"]})
        assert [item["asset_id"] for item in included.json()["assets"]] == ids[1:3]
        bad = await client.get(rank_url, params={"cursor":rank_first.json()["start_cursor"], "anchor":rank_first.json()["end_cursor"]})
        assert bad.status_code == 409
        foreign_token = api_env.context.search_sessions.encode_cursor("foreign", 0)
        foreign = await client.get(rank_url, params={"anchor":foreign_token})
        assert foreign.status_code == 409
        with catalog.write() as conn:
            conn.execute(
                "UPDATE file_locations SET availability='MISSING' WHERE asset_id=?",
                (ids[0],),
            )
            unchanged_revision = int(conn.execute(
                "SELECT revision FROM catalog_filter_revision WHERE revision_id=1"
            ).fetchone()[0])
            assert unchanged_revision == catalog_revision
        ineligible = await client.get(
            f"/api/v1/search/sessions/{session.session_id}/time",
            params={"limit": 2, "cursor": body["next_cursor"]},
        )
        assert ineligible.status_code == 200, ineligible.text
        assert ineligible.json()["assets"] == []
        window_ineligible = await client.get(time_url, params={"limit":2, "cursor":body["next_cursor"], "windowed":"true"})
        assert window_ineligible.status_code == 409 and window_ineligible.json()["code"] == "CATALOG_FILTER_REVISION_STALE"
        rank_ineligible = await client.get(rank_url, params={"limit":1, "anchor":rank_first.json()["start_cursor"]})
        assert rank_ineligible.status_code == 409 and rank_ineligible.json()["code"] == "CATALOG_FILTER_REVISION_STALE"
        with catalog.write() as conn:
            conn.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
        stale = await client.get(
            f"/api/v1/search/sessions/{session.session_id}/time",
            params={"limit": 2, "cursor": body["next_cursor"]},
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "CATALOG_FILTER_REVISION_STALE"
        stale_time = await client.get(time_url, params={"before_anchor":second.json()["end_cursor"]})
        assert stale_time.status_code == 409
        stale_rank = await client.get(rank_url, params={"before_anchor": rank_last.json()["end_cursor"]})
        assert stale_rank.status_code == 409
        assert stale_rank.json()["code"] == "CATALOG_FILTER_REVISION_STALE"
        session.profile_id = "changed-profile"
        stale_binding = await client.get(
            f"/api/v1/search/sessions/{session.session_id}/time",
            params={"limit": 2},
        )
        assert stale_binding.status_code == 409
        assert stale_binding.json()["code"] == "PROFILE_GENERATION_MISMATCH"

    api_env.scenario(scenario)


def test_effective_order_is_bounded_to_the_frozen_semantic_session(api_env):
    from photo_search.taken_time.contract import parse_bound
    from photo_search.taken_time.effective_catalog import (
        backfill_batch,
        initialize_state,
        video_migration_batch,
    )

    for i in range(4):
        api_env.add_photo(f"effective-session-{i}.jpg", color=(i * 45, 30, 40))
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    ids = [int(row[0]) for row in catalog.read_all("SELECT asset_id FROM assets ORDER BY asset_id")]
    with catalog.write() as connection:
        initialize_state(connection, offset_minutes=0)
        backfill_batch(connection, now_ms=1)
        backfill_batch(connection, now_ms=2)
        while not video_migration_batch(connection, now_ms=3)['complete']:
            pass
        connection.executemany("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='FILE_MTIME' WHERE asset_id=?",
                               [(parse_bound(f"{2010 + asset_id * 2}-01-01T12:00:00"), asset_id) for asset_id in ids])
        revision = int(connection.execute("SELECT revision FROM catalog_filter_revision").fetchone()[0])
        suggestion = int(connection.execute("SELECT revision FROM place_suggestion_revision").fetchone()[0])
    session = api_env.context.search_sessions.create(
        query_hash="effective-session", entries=[SessionEntry(value, score=1.0, matched_by={"vector": 1},
            hit_reason="SEMANTIC", semantic_ready=True) for value in ids[:3]],
        profile_id=None, image_generation_id=None, space_id=None, dimension=None,
        catalog_filter_revision=revision, suggestion_revision=suggestion, fusion_config={},
        query={"text":"fixture"}, filters={"availability":"present"}, channels={"vector":{"engaged": True}},
        pending_semantic=None, search_projection={}, state="OK",
        extra={"search_scope": SearchScope.build(availability="present"), "requested_profile_id": None})
    async def scenario(client):
        await api_env.authenticate(client)
        first = await client.get(f"/api/v1/search/sessions/{session.session_id}/time", params={"basis":"effective", "limit":2})
        assert first.status_code == 200, first.text
        assert [item["asset_id"] for item in first.json()["assets"]] == [ids[2], ids[1]]
        second = await client.get(f"/api/v1/search/sessions/{session.session_id}/time", params={"basis":"effective", "limit":2, "cursor":first.json()["next_cursor"]})
        assert [item["asset_id"] for item in second.json()["assets"]] == [ids[0]]
        url = f"/api/v1/search/sessions/{session.session_id}/time"
        span = await client.get(url, params={"basis":"effective", "windowed":"true", "navigation_range":"true"})
        assert span.status_code == 200, span.text
        assert (span.json()["earliest"], span.json()["latest"]) == ("2012-01-01", "2016-01-01")
        positions = await client.get(url, params={"basis":"effective", "windowed":"true", "navigation_range":"true", "position_summary":"true"})
        assert positions.status_code == 200, positions.text
        info = positions.json()
        assert info["position_total"] == 3
        for index, asset_id in enumerate((ids[2], ids[1], ids[0])):
            located = await client.get(url, params={"basis":"effective", "windowed":"true", "seek_position":index,
                "position_revision":info["position_revision"], "limit":2})
            assert located.status_code == 200, located.text
            page = located.json()
            assert page["seek_asset_id"] == asset_id
            assert page["position_start"] + next(i for i, asset in enumerate(page["assets"]) if asset["asset_id"] == asset_id) == index
        assert (await client.get(url, params={"basis":"effective", "windowed":"true", "seek_position":0, "position_revision":"wrong"})).status_code == 409
        cached = session.extra["_date_navigation_order"]
        sought = await client.get(url, params={"basis":"effective", "windowed":"true", "seek_date":"2013-01-01", "limit":2})
        assert sought.status_code == 200, sought.text
        assert session.extra["_date_navigation_order"] is cached
        assert sought.json()["seek_asset_id"] == ids[1]
        assert ids[3] not in [item["asset_id"] for item in sought.json()["assets"]]
        next_page = await client.get(url, params={"basis":"effective", "windowed":"true", "limit":2, "cursor":sought.json()["end_cursor"]})
        assert next_page.status_code == 200, next_page.text
        wrong = await client.get(f"/api/v1/search/sessions/{session.session_id}/time", params={"basis":"capture", "limit":2, "cursor":first.json()["next_cursor"]})
        assert wrong.status_code in (409, 422)
        session.extra["search_scope"] = SearchScope.build(availability="present", place_state="suggested")
        with catalog.write() as connection:
            connection.execute("UPDATE place_suggestion_revision SET revision=revision+1 WHERE revision_id=1")
        stale_suggestion = await client.get(url, params={"basis":"effective", "windowed":"true", "navigation_range":"true"})
        assert stale_suggestion.status_code == 409 and stale_suggestion.json()["code"] == "PLACE_SUGGESTION_REVISION_STALE"
        session.extra["search_scope"] = SearchScope.build(availability="present")
        with catalog.write() as connection:
            connection.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
        stale = await client.get(url, params={"basis":"effective", "windowed":"true", "navigation_range":"true"})
        assert stale.status_code == 409 and stale.json()["code"] == "CATALOG_FILTER_REVISION_STALE"
        stale_position = await client.get(url, params={"basis":"effective", "windowed":"true", "seek_position":0,
                                                       "position_revision":info["position_revision"]})
        assert stale_position.status_code == 409
    api_env.scenario(scenario)
