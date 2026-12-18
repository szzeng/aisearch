from __future__ import annotations

import hashlib
from typing import Any

from httpx import AsyncClient
from p2_search_api_fixtures import build_search_env
from p3_person_search_fixtures import build_person_search_env


def test_pure_filter_keyset_pages_past_5000_without_semantic_session(tmp_path: Any) -> None:
    env = build_search_env(tmp_path)
    try:
        with env.catalog.write() as connection:
            connection.executemany(
                "INSERT INTO assets (sha256,byte_size,created_at,state) VALUES (?,0,1,'ACTIVE')",
                [(hashlib.sha256(f"nl-ux-{index}".encode()).hexdigest(),) for index in range(5002)],
            )
            connection.execute(
                "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                "SELECT ?, 'synthetic-' || asset_id || '.jpg', 'synthetic-' || asset_id || '.jpg', "
                "asset_id, 0, 0, 'PRESENT' FROM assets AS a WHERE NOT EXISTS "
                "(SELECT 1 FROM file_locations AS l WHERE l.asset_id=a.asset_id)",
                (env.library.source_id,),
            )

        def forbidden_encoder() -> Any:
            raise AssertionError("pure filter search must not request a query encoder")

        env.context.query_encoder = forbidden_encoder

        async def scenario(client: AsyncClient) -> list[dict[str, Any]]:
            csrf = await env.authenticate(client)
            pages = []
            request_id = 0
            body: dict[str, Any] = {
                "request_id": "nl-filter-0", "original_query": "", "page_size": 100,
            }
            while True:
                response = await client.post(
                    "/api/v1/search/place-aware", json=body, headers=env.post_headers(csrf)
                )
                assert response.status_code == 200, response.text
                page = response.json()
                pages.append(page)
                if not page["has_more"]:
                    break
                request_id += 1
                body = {
                    "request_id": f"nl-filter-{request_id}", "original_query": "",
                    "page_size": 100, "intent_plan": page["intent_plan"],
                    "search_session_id": page["search_session_id"], "cursor": page["next_cursor"],
                }
            return pages

        pages = env.scenario(scenario)
        ids = [int(hit["asset_id"]) for page in pages for hit in page["hits"]]
        assert sum(int(page["total_candidates"]) for page in pages) == len(pages) * 5005
        assert all(page["total_candidates"] == 5005 for page in pages)
        assert len(ids) == 5005 and len(set(ids)) == 5005
        assert pages[0]["search_session_id"] == "filter-only"
        assert pages[-1]["next_cursor"] is None
        assert pages[-1]["has_more"] is False
        assert pages[0]["channels"]["authoritative"]["order"] == "asset_id"
    finally:
        env.context.close()
        env.library.close()


def test_named_person_natural_query_uses_canonical_all_and_any_scope(tmp_path: Any) -> None:
    env = build_person_search_env(tmp_path)
    first = int(env.assets["beach sunset.jpg"])
    second = int(env.assets["杭州西湖 照片.jpg"])
    a = env.person("张三")
    b = env.person("李四")
    face_a = env.face(first)
    face_b = env.face(first, ordinal=1)
    face_a_second = env.face(second)
    env.link(face_a, a)
    env.link(face_b, b)
    env.link(face_a_second, a)

    async def scenario(client: AsyncClient) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        csrf = await env.search.authenticate(client)
        replies = []
        for index, query in enumerate(("张三和李四的合照", "张三或者李四的照片")):
            response = await client.post(
                "/api/v1/search/place-aware",
                json={"request_id": f"nl-person-{index}", "original_query": query, "page_size": 20},
                headers=env.search.post_headers(csrf),
            )
            assert response.status_code == 200, response.text
            replies.append(response.json())
        manual = await client.post(
            "/api/v1/search/place-aware",
            json={"request_id": "nl-manual-person", "original_query": "张三的照片", "page_size": 20,
                  "person_ids": [b], "person_match": "all", "manual_person_override": True},
            headers=env.search.post_headers(csrf),
        )
        assert manual.status_code == 200, manual.text
        return replies[0], replies[1], manual.json()

    try:
        all_page, any_page, manual_page = env.search.scenario(scenario)
        assert [hit["asset_id"] for hit in all_page["hits"]] == [first]
        assert all_page["filters"]["person_ids"] == [a, b]
        assert all_page["filters"]["person_match"] == "all"
        assert [hit["asset_id"] for hit in any_page["hits"]] == [first, second]
        assert any_page["filters"]["person_ids"] == [a, b]
        assert any_page["filters"]["person_match"] == "any"
        assert all_page["channels"]["vector"]["engaged"] is False
        assert [hit["asset_id"] for hit in manual_page["hits"]] == [first]
        assert manual_page["filters"]["person_ids"] == [b]
    finally:
        env.close()


def test_library_and_capture_status_filters_use_authoritative_sql_only(tmp_path: Any) -> None:
    from datetime import datetime

    from p2_search_fixtures import assign_place
    from p4_cn_fixtures import install

    from photo_search.taken_time.contract import civil_key

    env = build_search_env(tmp_path)
    try:
        install(env.catalog, tmp_path / "places")
        city_id = int(env.catalog.read_one(
            "SELECT place_id FROM place_external_refs WHERE external_id='city-hangzhou'"
        )["place_id"])
        asset_ids = [
            int(env.assets["beach sunset.jpg"]),
            int(env.assets["杭州西湖 照片.jpg"]),
            int(env.assets["IMG_0001.JPG"]),
        ]
        for index, asset_id in enumerate(asset_ids):
            assign_place(env.catalog, asset_id=asset_id, place_id=city_id,
                         request_id=f"time-map-{index}")

        with env.catalog.write() as connection:
            connection.execute("DELETE FROM asset_metadata WHERE asset_id IN (?,?,?)", asset_ids)
            connection.executemany(
                "UPDATE assets SET created_at=? WHERE asset_id=?",
                [
                    (int(datetime(2020, 6, 1).timestamp() * 1000), asset_ids[0]),
                    (int(datetime(2021, 6, 1).timestamp() * 1000), asset_ids[1]),
                    (int(datetime(2020, 7, 1).timestamp() * 1000), asset_ids[2]),
                ],
            )
            connection.execute(
                "INSERT INTO asset_metadata(asset_id,taken_at_raw,taken_at_sort,time_source,"
                "time_confidence,timezone_offset,camera) VALUES(?, ?, NULL, 'FILE_MTIME','LOW',NULL,NULL)",
                (asset_ids[0], "2020-06-01T12:00:00"),
            )
            connection.execute(
                "INSERT INTO asset_metadata(asset_id,taken_at_raw,taken_at_sort,time_source,"
                "time_confidence,timezone_offset,camera) VALUES(?, ?, ?, 'EXIF_ORIGINAL','HIGH',NULL,NULL)",
                (asset_ids[2], "2020:07:01 12:00:00", civil_key(2020, 7, 1, 12, 0, 0)),
            )

        def forbidden_encoder() -> Any:
            raise AssertionError("time-only filters must not request a query encoder")

        env.context.query_encoder = forbidden_encoder

        async def scenario(client: AsyncClient) -> dict[str, dict[str, Any]]:
            csrf = await env.authenticate(client)
            results = {}
            for request_id, query in (
                ("library-time", "2020年入库的照片在杭州拍摄"),
                ("capture-unknown", "没有拍摄日期的照片"),
                ("capture-pending", "拍摄日期待处理"),
            ):
                response = await client.post(
                    "/api/v1/search/place-aware",
                    json={"request_id": request_id, "original_query": query, "page_size": 10},
                    headers=env.post_headers(csrf),
                )
                assert response.status_code == 200, response.text
                results[request_id] = response.json()
            for request_id, extra in (
                ("manual-library", {"manual_time_basis": "library", "manual_library_from": "2020-01-01", "manual_library_to_exclusive": "2021-01-01"}),
                ("manual-unknown", {"manual_capture_status": "unknown"}),
                ("manual-pending", {"manual_capture_status": "pending"}),
            ):
                response = await client.post(
                    "/api/v1/search/place-aware",
                    json={"request_id": request_id, "original_query": "", "retrieval_mode": "text",
                          "manual_time_override": True, "page_size": 10, **extra},
                    headers=env.post_headers(csrf),
                )
                assert response.status_code == 200, response.text
                results[request_id] = response.json()
            conflict = await client.post(
                "/api/v1/search/place-aware",
                json={"request_id": "manual-invalid", "original_query": "", "manual_time_override": True,
                      "manual_capture_status": "unknown", "capture_from": "2020-01-01"},
                headers=env.post_headers(csrf),
            )
            assert conflict.status_code == 422
            overridden = await client.post(
                "/api/v1/search/place-aware",
                json={"request_id": "manual-replace", "original_query": "2021年入库的照片",
                      "manual_time_override": True, "manual_time_basis": "library",
                      "manual_library_from": "2020-01-01", "manual_library_to_exclusive": "2021-01-01"},
                headers=env.post_headers(csrf),
            )
            assert overridden.status_code == 200, overridden.text
            results["manual-replace"] = overridden.json()
            first_page = await client.post(
                "/api/v1/search/place-aware",
                json={"request_id": "manual-page-1", "original_query": "", "manual_time_override": True,
                      "manual_time_basis": "library", "manual_library_from": "2020-01-01",
                      "manual_library_to_exclusive": "2021-01-01", "page_size": 1},
                headers=env.post_headers(csrf),
            )
            assert first_page.status_code == 200, first_page.text
            first_body = first_page.json()
            second_page = await client.post(
                "/api/v1/search/place-aware",
                json={"request_id": "manual-page-2", "original_query": "", "manual_time_override": True,
                      "manual_time_basis": "library", "manual_library_from": "2020-01-01",
                      "manual_library_to_exclusive": "2021-01-01", "page_size": 1,
                      "intent_plan": first_body["intent_plan"], "search_session_id": first_body["search_session_id"],
                      "cursor": first_body["next_cursor"]},
                headers=env.post_headers(csrf),
            )
            assert second_page.status_code == 200, second_page.text
            results["manual-first-page"] = first_body
            results["manual-second-page"] = second_page.json()
            return results

        results = env.scenario(scenario)
        assert [hit["asset_id"] for hit in results["library-time"]["hits"]] == [asset_ids[0], asset_ids[2]]
        assert results["library-time"]["intent_plan"]["time_basis"] == "library"
        assert [hit["asset_id"] for hit in results["capture-unknown"]["hits"]] == [asset_ids[0]]
        assert results["capture-unknown"]["intent_plan"]["capture_status"] == "unknown"
        assert [hit["asset_id"] for hit in results["capture-pending"]["hits"]] == [asset_ids[1]]
        assert [hit["asset_id"] for hit in results["manual-library"]["hits"]] == [asset_ids[0], asset_ids[2]]
        assert [hit["asset_id"] for hit in results["manual-unknown"]["hits"]] == [asset_ids[0]]
        assert [hit["asset_id"] for hit in results["manual-pending"]["hits"]] == [asset_ids[1]]
        assert [hit["asset_id"] for hit in results["manual-replace"]["hits"]] == [asset_ids[0], asset_ids[2]]
        assert [results["manual-first-page"]["hits"][0]["asset_id"], results["manual-second-page"]["hits"][0]["asset_id"]] == [asset_ids[0], asset_ids[2]]
        assert results["capture-pending"]["intent_plan"]["capture_status"] == "pending"
        assert all(result["channels"]["vector"]["engaged"] is False for result in results.values())
    finally:
        env.context.close()
        env.library.close()


def test_filter_window_bidirectional_and_scope_bound(tmp_path: Any) -> None:
    env = build_search_env(tmp_path)
    try:
        async def scenario(client: AsyncClient):
            csrf = await env.authenticate(client)
            headers = env.post_headers(csrf)
            body = {"request_id": "filter-window", "original_query": "", "page_size": 2}
            async def page(params: dict[str, Any], payload: dict[str, Any] = body):
                return await client.post("/api/v1/search/filter-window", params=params, json=payload, headers=headers)
            first = await page({"limit": 1})
            assert first.status_code == 200, first.text
            second = await page({"limit": 1, "cursor": first.json()["end_cursor"]})
            assert second.status_code == 200, second.text
            reverse = await page({"limit": 1, "before_cursor": second.json()["start_cursor"]})
            anchor = await page({"limit": 1, "anchor": second.json()["start_cursor"]})
            before_anchor = await page({"limit": 1, "before_anchor": second.json()["start_cursor"]})
            other_scope = await page({"limit": 1, "cursor": first.json()["end_cursor"]}, {**body, "availability": "present"})
            conflict = await page({"limit": 1, "cursor": first.json()["end_cursor"], "anchor": first.json()["end_cursor"]})
            time_first = await page({"limit": 1, "order": "capture_desc"})
            assert time_first.status_code == 200, time_first.text
            time_second = await page({"limit": 1, "order": "capture_desc", "cursor": time_first.json()["next_cursor"]})
            assert time_second.status_code == 200, time_second.text
            time_prior = await page({"limit": 1, "order": "capture_desc", "before_cursor": time_second.json()["start_cursor"]})
            assert time_prior.status_code == 200, time_prior.text
            assert time_prior.json()["assets"] == time_first.json()["assets"]
            wrong_time_scope = await page({"limit": 1, "order": "capture_desc", "cursor": time_first.json()["next_cursor"]}, {**body, "availability": "present"})
            assert wrong_time_scope.status_code == 409
            with env.catalog.write() as connection:
                connection.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
            stale = await page({"limit": 1, "cursor": first.json()["end_cursor"]})
            time_stale = await page({"limit": 1, "order": "capture_desc", "cursor": time_first.json()["next_cursor"]})
            assert time_stale.status_code == 409
            return first, second, reverse, anchor, before_anchor, other_scope, conflict, stale
        first, second, reverse, anchor, before_anchor, other_scope, conflict, stale = env.scenario(scenario)
        assert reverse.status_code == anchor.status_code == before_anchor.status_code == 200
        assert reverse.json()["assets"] == first.json()["assets"]
        assert anchor.json()["assets"] == before_anchor.json()["assets"] == second.json()["assets"]
        assert first.json()["assets"][0]["rank"] == 1
        assert second.json()["assets"][0]["rank"] == 2
        assert other_scope.status_code == 409
        assert conflict.status_code == stale.status_code == 409
    finally:
        env.context.close()
        env.library.close()


def test_filter_window_rejects_semantic_query_without_running_encoder(tmp_path: Any) -> None:
    env = build_search_env(tmp_path)
    try:
        def forbidden_encoder() -> Any:
            raise AssertionError("filter window must not resolve an encoder")
        env.context.query_encoder = forbidden_encoder

        async def scenario(client: AsyncClient):
            csrf = await env.authenticate(client)
            return await client.post("/api/v1/search/filter-window", headers=env.post_headers(csrf), json={
                "request_id": "wrong-filter-window", "original_query": "sunset", "retrieval_mode": "text",
                "page_size": 2,
            })
        response = env.scenario(scenario)
        assert response.status_code == 409, response.text
    finally:
        env.context.close()
        env.library.close()


def test_filter_window_first_page_rejects_changed_original_scope(tmp_path: Any) -> None:
    env = build_search_env(tmp_path)
    try:
        async def scenario(client: AsyncClient):
            csrf = await env.authenticate(client)
            body = {"request_id": "first-window-stale", "original_query": "", "page_size": 2}
            first = await client.post("/api/v1/search/place-aware", json=body, headers=env.post_headers(csrf))
            assert first.status_code == 200, first.text
            anchor = first.json()["filter_start_cursor"]
            with env.catalog.write() as connection:
                connection.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
            return await client.post("/api/v1/search/filter-window", json=body, headers=env.post_headers(csrf),
                                     params={"limit": 50, "anchor": anchor})
        stale = env.scenario(scenario)
        assert stale.status_code == 409, stale.text
    finally:
        env.context.close()
        env.library.close()


def test_manual_place_combines_with_fixed_person_without_widening(tmp_path: Any) -> None:
    from p2_search_fixtures import assign_place
    from p4_cn_fixtures import install

    env = build_person_search_env(tmp_path)
    try:
        install(env.search.catalog, tmp_path / "fixed-person-place")
        first = int(env.assets["beach sunset.jpg"])
        second = int(env.assets["杭州西湖 照片.jpg"])
        person = env.person("固定人物")
        env.link(env.face(first), person)
        env.link(env.face(second), person)
        city_id = int(env.search.catalog.read_one(
            "SELECT place_id FROM place_external_refs WHERE external_id='city-hangzhou'"
        )["place_id"])
        assign_place(env.search.catalog, asset_id=first, place_id=city_id, request_id="fixed-place-one")

        async def scenario(client: AsyncClient) -> dict[str, Any]:
            csrf = await env.search.authenticate(client)
            picker = await client.get("/api/v1/places/search-picker", params={"name": "杭州", "source": "cn", "kind": "city"})
            assert picker.status_code == 200, picker.text
            chosen = picker.json()["places"][0]
            response = await client.post(
                "/api/v1/search/place-aware", headers=env.search.post_headers(csrf),
                json={"request_id": "fixed-person-manual-place", "original_query": "",
                      "search_scope": {"kind": "person", "person_id": person},
                      "place_kind": chosen["kind"], "place_key": chosen["key"], "manual_place_override": True},
            )
            assert response.status_code == 200, response.text
            return response.json()

        body = env.search.scenario(scenario)
        assert [hit["asset_id"] for hit in body["hits"]] == [first]
        assert body["search_scope"]["person_id"] == person
        assert body["place_scope"]["kind"] == "city"
    finally:
        env.close()
