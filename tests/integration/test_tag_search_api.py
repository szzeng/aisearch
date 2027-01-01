"""E1 integration checks against disposable catalogs and synthetic embeddings."""

from p2_search_api_fixtures import build_search_env
from p3_persons_page_fixtures import seed_library
from tag_search_fixtures import SEARCH, WINDOW, personal, request

from photo_search.favorites import set_favorite
from photo_search.search.profile import activate_profile
from photo_search.tags import decide, library_identity
from photo_search.taken_time.contract import civil_key
from photo_search.taken_time.effective_catalog import (
    backfill_batch,
    initialize_state,
    video_migration_batch,
)


def test_tag_filter_pages_all_6200_members_and_invalidates_only_its_scope(api_env, monkeypatch):
    from photo_search.tags import browse

    cat = api_env.service.catalog
    source = api_env.register_source()["source_id"]
    tag = personal(cat, "日常", [])
    other = personal(cat, "另一个", [])
    with cat.write() as db:
        db.executemany(
            "INSERT INTO assets(sha256,byte_size,created_at) VALUES(?,1,1)",
            ((f"{i:064x}",) for i in range(6201)),
        )
        db.execute(
            "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
            "SELECT ?,asset_id||'.jpg',asset_id||'.jpg',asset_id,1,1,'PRESENT' FROM assets",
            (source,),
        )
        db.execute(
            "INSERT INTO asset_tags(asset_id,tag_id,source,decision) "
            "SELECT asset_id,?,'USER','INCLUDE' FROM assets WHERE asset_id<=6200",
            (tag,),
        )
    original = browse._summaries
    calls = []

    def summaries(db, rows, manual):
        calls.append(len(rows))
        return original(db, rows, manual)

    monkeypatch.setattr(browse, "_summaries", summaries)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        body = request(cat, tag, page_size=100)
        page = body
        ids = []
        for _ in range(63):
            response = await client.post(SEARCH, headers=headers, json=page)
            assert response.status_code == 200, response.text[:400]
            result = response.json()
            assert result["total_candidates"] == 6200 and not result["candidates_truncated"]
            assert bool(result.get("photo_collection_source_token")) == (not ids)
            assert result["search_session_id"] == "filter-only"
            ids.extend(row["asset_id"] for row in result["hits"])
            if not result["next_cursor"]:
                break
            page = {
                **body,
                "intent_plan": result["intent_plan"],
                "cursor": result["next_cursor"],
                "search_session_id": result["search_session_id"],
            }
        assert ids == list(range(1, 6201))
        assert calls == [1], "unchanged pages must reuse the digest"
        first = (await client.post(WINDOW, headers=headers, json=body, params={"limit": 2})).json()
        assert [r["asset_id"] for r in first["assets"]] == [1, 2]
        cursor = first["end_cursor"]
        lib = body["tag_filter"]["library_id"]
        for target, expected in [(other, 200), (tag, 409)]:
            decide(
                cat,
                lib,
                tag_id=target,
                asset_ids=[6201],
                action="INCLUDE",
                expected_version=0,
                request_id=f"change-{target}",
            )
            response = await client.post(
                WINDOW, headers=headers, json=body, params={"cursor": cursor}
            )
            assert response.status_code == expected, response.text[:250]
        assert (await client.post(SEARCH, headers=headers, json=page)).status_code == 409

    api_env.scenario(scenario)


def test_tag_date_navigation_fixed_scope_conflicts_and_off_switch(api_env, monkeypatch):
    seeded = seed_library(api_env, {f"d{i}.jpg": [] for i in range(4)})
    ids = [seeded[f"d{i}.jpg"]["asset_id"] for i in range(4)]
    cat = api_env.service.catalog
    chosen = personal(cat, "旅行", ids)
    fixed = personal(cat, "海边", ids[:3])
    exclude = personal(cat, "截图", [ids[0]])
    set_favorite(cat, ids[2], favorite=True)
    with cat.write() as db:
        initialize_state(db, offset_minutes=0)
        backfill_batch(db, now_ms=1)
        backfill_batch(db, now_ms=2)
        while not video_migration_batch(db, now_ms=3)["complete"]:
            pass
        for i, asset in enumerate(ids):
            db.execute(
                "UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='CAPTURE' WHERE asset_id=?",
                (civil_key(2020 + i, 1, 1), asset),
            )

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        body = request(cat, chosen)
        tags = body["tag_filter"]
        tags.update(fixed_id=fixed, exclude_ids=[exclude])
        for extra, status in [
            ({"library_id": "other"}, 409),
            ({"include_ids": [True]}, 422),
            ({"match": "some"}, 422),
            ({"manual_only": True}, 422),
            ({"exclude_ids": [fixed]}, 422),
            ({"exclude_ids": [chosen]}, 422),
            ({"include_ids": [chosen, 999999]}, 409),
            ({"include_ids": [chosen, 1]}, 409),
        ]:
            response = await client.post(
                SEARCH, headers=headers, json={**body, "tag_filter": {**tags, **extra}}
            )
            assert response.status_code == status, response.text[:200]
        response = await client.post(SEARCH, headers=headers, json={**body, "favorites_only": True})
        assert response.status_code == 200, response.text
        assert [r["asset_id"] for r in response.json()["hits"]] == [ids[2]]
        params = {"order": "effective_desc", "limit": 1}
        span = await client.post(
            WINDOW,
            headers=headers,
            json=body,
            params={**params, "navigation_range": True, "position_summary": True},
        )
        assert span.status_code == 200, span.text
        assert span.json()["position_total"] == 2
        assert (span.json()["earliest"], span.json()["latest"]) == ("2021-01-01", "2022-01-01")
        seek = await client.post(
            WINDOW, headers=headers, json=body, params={**params, "seek_date": "2021-01-01"}
        )
        assert seek.status_code == 200, seek.text
        assert seek.json()["assets"][0]["asset_id"] == ids[1]
        monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
        assert (await client.post(SEARCH, headers=headers, json=body)).status_code == 409
        for path, payload in [
            ("/search", {"text": "sunset"}),
            ("/search/by-asset", {"asset_id": ids[1]}),
        ]:
            response = await client.post(
                "/api/v1" + path,
                headers=headers,
                json={"request_id": "reject", "tag_filter": tags, **payload},
            )
            assert response.status_code == 422

    api_env.scenario(scenario)


def test_tag_text_prefilter_and_rank_time_snapshot_stale(api_env):
    seeded = seed_library(api_env, {f"sunset-{i}.jpg": [] for i in range(4)})
    ids = sorted(row["asset_id"] for row in seeded.values())
    cat = api_env.service.catalog
    tag = personal(cat, "未写入文件名", ids[-2:])

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        body = request(cat, tag, original_query="sunset", retrieval_mode="text", page_size=1)
        unfiltered = {k: v for k, v in body.items() if k != "tag_filter"}
        baseline = (await client.post(SEARCH, headers=headers, json=unfiltered)).json()
        assert "tag_filter" not in baseline and baseline["photo_collection_source_token"]
        top = await client.post(SEARCH, headers=headers, json={**body, "top_k": 1})
        assert top.status_code == 200, top.text
        assert top.json()["hits"][0]["asset_id"] in ids[-2:]
        result = (await client.post(SEARCH, headers=headers, json=body)).json()
        assert result["total_candidates"] == 2 and result["next_cursor"]
        assert result["photo_collection_source_token"] and result["photo_collection_source_mode"] == "ranked_candidates"
        assert result["tag_filter"]["items"][0]["name"] == "未写入文件名"
        literal = await client.post(
            SEARCH, headers=headers, json={**body, "original_query": "未写入文件名"}
        )
        assert literal.status_code == 200 and not literal.json()["hits"]
        scope = body["tag_filter"]
        scope["fingerprint"] = result["tag_filter"]["fingerprint"]
        paths = [
            f"/api/v1/search/sessions/{result['search_session_id']}/{kind}"
            for kind in ("time", "rank-window")
        ]
        for path in paths:
            r = await client.get(path)
            assert r.status_code == 200, r.text
            assert {row["asset_id"] for row in r.json()["assets"]} == set(ids[-2:])
        decide(
            cat,
            scope["library_id"],
            tag_id=tag,
            asset_ids=ids[-1:],
            expected_version=1,
            action="RESTORE",
            request_id="remove",
        )
        for path in paths:
            r = await client.get(path)
            assert r.status_code == 409 and r.json()["code"] == "TAG_FILTER_STALE"
        for source, expected in [(result, 409), (baseline, 200)]:
            r = await client.post(
                SEARCH,
                headers=headers,
                json={
                    **(body if source is result else unfiltered),
                    "search_session_id": source["search_session_id"],
                    "cursor": source["next_cursor"],
                },
            )
            assert r.status_code == expected, r.text[:300]

    api_env.scenario(scenario)


def test_tag_combined_filters_before_top_k(tmp_path):
    env = build_search_env(tmp_path)
    try:
        activate_profile(env.catalog, profile_id=env.create_profile("tag-combined"))
        target = env.assets["IMG_0001.JPG"]
        tag = personal(env.catalog, "旅行", [target])

        async def scenario(client):
            headers = env.post_headers(await env.authenticate(client))
            response = await client.post(
                SEARCH,
                headers=headers,
                json=request(env.catalog, tag, original_query="sunset", top_k=1),
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["channels"]["vector"]["engaged"]
            assert body["channels"]["fts"]["candidates"] == 0
            assert [row["asset_id"] for row in body["hits"]] == [target]

        env.scenario(scenario)
    finally:
        env.context.close()
        env.library.close()


def test_tag_video_picker_and_saving_contract(api_env, monkeypatch):
    import pytest

    from photo_search.api.errors import ApiError
    from photo_search.media.video import parse_probe
    from photo_search.media.video_store import publish_video_facts
    from photo_search.photo_smart_collections import rule_from_search

    api_env.add_photo("still.jpg")
    (api_env.library / "sample.mp4").write_bytes(b"synthetic clip")
    api_env.scan(api_env.register_source()["source_id"])
    catalog = api_env.service.catalog
    row = catalog.read_one(
        "SELECT l.*, a.sha256 FROM file_locations l JOIN assets a USING(asset_id) WHERE relative_path='sample.mp4'"
    )
    with catalog.write() as db:
        assert publish_video_facts(
            db,
            asset_id=row["asset_id"],
            location_id=row["location_id"],
            input_revision=row["sha256"],
            observed_size=row["size"],
            observed_mtime_ns=row["mtime_ns"],
            poster_time_ms=1000,
            now_ms=api_env.clock(),
            facts=parse_probe(
                {
                    "streams": [
                        {"codec_type": "video", "codec_name": "hevc", "width": 3840, "height": 2160}
                    ],
                    "format": {"duration": "12"},
                }
            ),
        )
    ids = [r[0] for r in catalog.read_all("SELECT asset_id FROM assets")]
    tag = personal(catalog, "视频测试", ids)
    body = request(catalog, tag, media_type="video", video_codec="hevc")
    with pytest.raises(ApiError, match="标签"):
        rule_from_search({"payload": body, "confirmed_execution": {"mode": "all_filter_matches"}})

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        options = "/api/v1/tags/options?for_search=true"
        page = (await client.get(options)).json()
        assert [r["tag_id"] for r in page["items"]] == [tag]
        assert (await client.get(options + "&inactive=true")).status_code == 422
        assert 'id="tag-picker"' in (await client.get("/search")).text
        assert 'id="themes-search"' in (await client.get("/")).text
        result = await client.post(SEARCH, headers=headers, json=body)
        assert result.status_code == 200, result.text
        assert [x["asset_id"] for x in result.json()["hits"]] == [row["asset_id"]]
        assert result.json()["photo_collection_source_token"]
        monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
        assert 'id="tag-picker"' not in (await client.get("/search")).text
        assert 'id="themes-search"' not in (await client.get("/")).text
        assert (await client.get(options)).status_code == 404

    api_env.scenario(scenario)


def test_tag_membership_change_during_search_never_returns_old_hits(api_env, monkeypatch):
    from photo_search.api import routes

    cat = api_env.service.catalog
    item = seed_library(api_env, {"one.jpg": []})["one.jpg"]["asset_id"]
    tag = personal(cat, "修正", [item])
    original = routes._filter_only_search_page

    def change_after_page(service, *args, **kw):
        result = original(service, *args, **kw)
        assert result["hits"]
        decide(
            service.catalog,
            library_identity(service.catalog.connection),
            request_id="late-remove",
            tag_id=tag,
            asset_ids=[item],
            action="RESTORE",
            expected_version=1,
        )
        return result

    monkeypatch.setattr(routes, "_filter_only_search_page", change_after_page)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        r = await client.post(SEARCH, headers=headers, json=request(cat, tag))
        assert r.status_code == 409 and r.json()["code"] == "TAG_FILTER_STALE"

    api_env.scenario(scenario)
