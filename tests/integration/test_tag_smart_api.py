"""End-to-end save/replay and invalidation using only synthetic assets."""

import asyncio
import json

import pytest
from p3_persons_page_fixtures import seed_library
from tag_search_fixtures import SEARCH, personal, request

from photo_search.tags import decide, library_identity

SMART = "/api/v1/photo-smart-collections"
STATIC = "/api/v1/photo-collections"
TAGS = "/api/v1/tags"


async def post(client, headers, path, data, status=200):
    response = await client.post(path, headers=headers, json=data)
    assert response.status_code == status, response.text[:600]
    return response.json()


def members(cat, collection):
    return {
        row[0]
        for row in cat.read_all(
            "SELECT asset_id FROM photo_collection_members WHERE collection_id=?",
            (collection["collection_id"],),
        )
    }


def photos(env):
    seeded = seed_library(env, {f"sunset-{i}.jpg": [] for i in range(5)})
    return sorted(item["asset_id"] for item in seeded.values())


def test_dynamic_intersection_exclusions_and_independent_static_saves(api_env):
    cat = api_env.service.catalog
    ids = photos(api_env)
    lib = library_identity(cat.connection)
    fixed = personal(cat, "相机", ids[:4])
    a = personal(cat, "日落", ids)
    b = personal(cat, "海边", ids[1:])
    c = personal(cat, "废片", ids[3:])
    scope = dict(library_id=lib, include_ids=[a, b], match="all", exclude_ids=[c], fixed_id=fixed)

    async def scenario(client):
        h = api_env.post_headers(await api_env.authenticate(client))
        body = request(cat, a, tag_filter=scope, page_size=1)
        page = await post(client, h, SEARCH, body)
        src = {"source_token": page["photo_collection_source_token"]}
        normal = {**src, "mode": "all_filter_matches"}
        create = {**src, "create_request_id": "dynamic", "name": "海边日落"}
        smart = (await post(client, h, SMART + "/from-search", create))["collection"]
        path = SMART + f"/{smart['smart_id']}"
        token = {"instance_token": smart["instance_token"]}
        saved = json.loads(cat.read_one("SELECT rule_json FROM photo_smart_collections")[0])
        assert saved["request"]["tag_filter"] == scope
        detail = (await client.get(path, params=token)).json()
        assert {t["name"] for t in detail["rule"]["tag_items"]} == {"相机", "日落", "海边", "废片"}
        for tag in (fixed, a, b, c):
            refs = await client.get(TAGS + f"/{tag}/references", params={"library_id": lib})
            assert refs.status_code == 200 and refs.json()["names"] == ["海边日落"]
        direct = (
            await post(
                client,
                h,
                STATIC + "/from-search",
                {**normal, "create_request_id": "direct", "name": "直接保存"},
            )
        )["collection"]
        dest = (await post(client, h, STATIC, {"name": "追加", "create_request_id": "dest"}))[
            "collection"
        ]
        append = {
            **normal,
            "request_id": "append",
            "instance_token": dest["instance_token"],
            "expected_revision": dest["revision"],
        }
        endpoint = STATIC + f"/{dest['collection_id']}/members/from-search"
        assert (await post(client, h, endpoint, append))["changed"] == 2
        first = (await client.get(path + "/assets", params={**token, "limit": 1})).json()
        assert [row["asset_id"] for row in first["assets"]] == ids[1:2]
        decide(
            cat,
            lib,
            tag_id=c,
            action="RESTORE",
            asset_ids=[ids[3]],
            expected_version=1,
            request_id="restore",
        )
        stale = await client.get(path + "/assets", params={**token, "cursor": first["next_cursor"]})
        assert stale.status_code == 409, stale.text[:300]
        live = (await client.get(path + "/assets", params=token)).json()
        assert {x["asset_id"] for x in live["assets"]} == set(ids[1:4])
        excluded = await client.put(
            path + f"/exclusions/{ids[1]}",
            headers=h,
            json={**token, "expected_revision": smart["revision"]},
        )
        assert excluded.status_code == 200, excluded.text
        copy = await post(
            client,
            h,
            path + "/save-static",
            {**token, "expected_revision": 2, "create_request_id": "copy", "name": "另存"},
        )
        assert members(cat, copy["collection"]) == set(ids[2:4])
        assert members(cat, direct) == members(cat, dest) == set(ids[1:3])
        assert (await post(client, h, SMART + "/from-search", create))["reused"]
        await post(client, h, endpoint, append)
        await post(
            client,
            h,
            STATIC + "/from-search",
            {**normal, "name": "过期", "create_request_id": "stale"},
            409,
        )
        await post(
            client,
            h,
            SMART + "/from-search",
            {**create, "name": "过期", "create_request_id": "old"},
            409,
        )
        assert cat.read_one("SELECT COUNT(*) FROM photo_collections")[0] == 3

    api_env.scenario(scenario)


def test_tag_references_require_fresh_confirmation_and_allow_rule_repair(api_env):
    cat = api_env.service.catalog
    ids = photos(api_env)
    lib = library_identity(cat.connection)
    tag = personal(cat, "石头", ids[:2])
    other = personal(cat, "新题材", ids[2:])

    async def scenario(client):
        h = api_env.post_headers(await api_env.authenticate(client))
        ref = TAGS + f"/{tag}/references"
        assert (await client.get(ref, params={"library_id": "wrong"})).status_code == 409
        query = {"library_id": lib}
        old = (await client.get(ref, params=query)).json()
        assert old["count"] == 0
        result = await post(client, h, SEARCH, request(cat, tag))
        for i in range(4):
            smart = (
                await post(
                    client,
                    h,
                    SMART + "/from-search",
                    {
                        "name": f"合集{i}",
                        "create_request_id": f"new{i}",
                        "source_token": result["photo_collection_source_token"],
                    },
                )
            )["collection"]
        path = SMART + f"/{smart['smart_id']}"
        token = {"instance_token": smart["instance_token"]}
        refs = (await client.get(ref, params=query)).json()
        assert refs["count"] == 4 and refs["names"] == ["合集0", "合集1", "合集2"]
        disable = dict(
            library_id=lib, request_id="disable", tag_id=tag, expected_version=1, active=False
        )
        await post(client, h, TAGS + "/update", disable, 409)
        await post(
            client,
            h,
            TAGS + "/update",
            {**disable, "reference_version": old["reference_version"]},
            409,
        )
        disable["reference_version"] = refs["reference_version"]
        await post(client, h, TAGS + "/update", disable)
        await post(client, h, TAGS + "/update", disable)
        detail = (await client.get(path, params=token)).json()
        assert detail["collection"]["freshness"] == "TAG_UNAVAILABLE"
        assert detail["rule"]["tag_items"][0]["name"] == "石头"
        assert (await client.get(path + "/assets", params=token)).json()["assets"] == []
        await post(
            client,
            h,
            path + "/save-static",
            {**token, "expected_revision": 1, "name": "不可保存", "create_request_id": "blocked"},
            409,
        )
        new = await post(client, h, SEARCH, request(cat, other))
        body = {
            **token,
            "expected_revision": 1,
            "request_id": "replace",
            "source_token": new["photo_collection_source_token"],
        }
        assert (await post(client, h, path + "/replace-rule", body))["changed"]
        await post(client, h, path + "/replace-rule", body)
        assets = (await client.get(path + "/assets", params=token)).json()["assets"]
        assert {row["asset_id"] for row in assets} == set(ids[2:])
        await post(
            client,
            h,
            TAGS + "/update",
            dict(library_id=lib, request_id="enable", tag_id=tag, expected_version=2, active=True),
        )
        assert (await client.get(ref, params=query)).json()["count"] == 3

    api_env.scenario(scenario)


def test_text_cache_correction_refresh_and_static_copy(api_env):
    cat = api_env.service.catalog
    ids = photos(api_env)
    tag = personal(cat, "户外", ids[:3])
    lib = library_identity(cat.connection)

    async def scenario(client):
        h = api_env.post_headers(await api_env.authenticate(client))
        body = request(cat, tag, original_query="sunset", retrieval_mode="text")
        search = await post(client, h, SEARCH, body)
        result = await post(
            client,
            h,
            SMART + "/from-search",
            {
                "name": "户外日落",
                "create_request_id": "ranked",
                "source_token": search["photo_collection_source_token"],
            },
        )
        assert result["initial_cache"]["candidate_count"] == 3, result
        smart = result["collection"]
        path = SMART + f"/{smart['smart_id']}"
        token = {"instance_token": smart["instance_token"]}
        static = {
            **token,
            "expected_revision": smart["revision"],
            "name": "保存户外",
            "create_request_id": "save",
            "confirm_stale": True,
            "confirm_indexing": True,
        }
        page = (await client.get(path + "/assets", params=token)).json()
        assert {row["asset_id"] for row in page["assets"]} == set(ids[:3])
        decide(
            cat,
            lib,
            tag_id=tag,
            action="RESTORE",
            asset_ids=[ids[0]],
            expected_version=1,
            request_id="exclude",
        )
        stale = (await client.get(path + "/assets", params=token)).json()
        assert stale["assets"] == [] and stale["refresh_required"]
        await post(client, h, path + "/save-static", static, 409)
        await post(client, h, path + "/refresh", {**token, "manual": True})
        for _ in range(100):
            detail = (await client.get(path, params=token)).json()["collection"]
            if detail["freshness"] == "CURRENT" or detail.get("refresh_status") == "FAILED":
                break
            await asyncio.sleep(0.05)
        assert detail["freshness"] == "CURRENT", detail
        page = (await client.get(path + "/assets", params=token)).json()
        assert {row["asset_id"] for row in page["assets"]} == set(ids[1:3])
        static["expected_revision"] = detail["revision"]
        copy = await post(client, h, path + "/save-static", static)
        assert members(cat, copy["collection"]) == set(ids[1:3])

    api_env.scenario(scenario)


def test_combined_tag_rule_keeps_only_confirmed_strong_matches(tmp_path, monkeypatch):
    from p2_search_api_fixtures import SPACE, build_search_env

    from photo_search.search import service
    from photo_search.search.profile import activate_profile

    # The three-dimensional fake encoder has no production cutoff.
    monkeypatch.setitem(service._STRONG_MATCH_THRESHOLDS, SPACE, 0.3)
    env = build_search_env(tmp_path)
    try:
        activate_profile(env.catalog, profile_id=env.create_profile("tag-smart-combined"))
        target = env.assets["beach sunset.jpg"]
        tag = personal(env.catalog, "旅行", [target, env.assets["IMG_0001.JPG"]])

        async def scenario(client):
            h = env.post_headers(await env.authenticate(client))
            search = await post(
                client, h, SEARCH, request(env.catalog, tag, original_query="sunset")
            )
            assert search["channels"]["vector"]["engaged"]
            assert len(search["hits"]) == 2
            source = {"source_token": search["photo_collection_source_token"]}
            result = await post(
                client,
                h,
                SMART + "/from-search",
                {**source, "name": "海滩", "create_request_id": "combined"},
            )
            assert result["initial_cache"]["candidate_count"] == 1, result
            item = result["collection"]
            path = SMART + f"/{item['smart_id']}"
            token = {"instance_token": item["instance_token"]}
            assert item["execution_kind"] == "COMBINED"
            refresh = await post(client, h, path + "/refresh", {**token, "manual": True})
            assert refresh["status"] == "QUEUED"
            for _ in range(100):
                detail = (await client.get(path, params=token)).json()
                if detail["collection"]["refresh_status"] not in ("QUEUED", "RUNNING"):
                    break
                await asyncio.sleep(0.05)
            assert detail["collection"]["freshness"] == "CURRENT", detail
            assert detail["build_id"] != result["initial_cache"]["build_id"], detail
            page = (await client.get(path + "/assets", params=token)).json()
            assert [x["asset_id"] for x in page["assets"]] == [target]
            copy = await post(
                client,
                h,
                path + "/save-static",
                {
                    **token,
                    "expected_revision": detail["collection"]["revision"],
                    "name": "高度匹配",
                    "create_request_id": "copy",
                    "confirm_indexing": True,
                    "confirm_truncated": True,
                },
            )
            assert members(env.catalog, copy["collection"]) == {target}

        env.scenario(scenario)
    finally:
        env.context.close()
        env.library.close()


@pytest.mark.parametrize("mode", ["create", "append", "copy"])
def test_final_write_rechecks_tags_after_collecting_ids(api_env, monkeypatch, mode):
    from photo_search import photo_collections

    cat = api_env.service.catalog
    ids = photos(api_env)
    tag = personal(cat, "候选", ids[:2])
    lib = library_identity(cat.connection)

    async def scenario(client):
        h = api_env.post_headers(await api_env.authenticate(client))
        initial = await post(client, h, SEARCH, request(cat, tag))
        source = {"source_token": initial["photo_collection_source_token"]}
        data = {"create_request_id": "new", "name": "测试"}
        if mode == "copy":
            smart = (
                await post(
                    client,
                    h,
                    SMART + "/from-search",
                    {**source, "name": "动态", "create_request_id": "rules"},
                )
            )["collection"]
            path = SMART + f"/{smart['smart_id']}/save-static"
            data.update(instance_token=smart["instance_token"], expected_revision=smart["revision"])
        elif mode == "append":
            empty = (
                await post(client, h, STATIC, {"create_request_id": "empty", "name": "原合集"})
            )["collection"]
            path = STATIC + f"/{empty['collection_id']}/members/from-search"
            data = {
                **source,
                "request_id": "append",
                "mode": "all_filter_matches",
                "instance_token": empty["instance_token"],
                "expected_revision": empty["revision"],
            }
        else:
            path = STATIC + "/from-search"
            data.update(**source, mode="all_filter_matches")
        operation = "edit_members" if mode == "append" else "create_collection"
        write = getattr(photo_collections, operation)

        def race(catalog, **args):
            decide(
                catalog,
                lib,
                tag_id=tag,
                action="RESTORE",
                asset_ids=ids[:1],
                expected_version=1,
                request_id="late-change",
            )
            return write(catalog, **args)

        monkeypatch.setattr(photo_collections, operation, race)
        error = await post(client, h, path, data, 409)
        assert error["code"] == "TAG_FILTER_STALE"
        assert cat.read_one("SELECT COUNT(*) FROM photo_collection_members")[0] == 0
        assert cat.read_one("SELECT COUNT(*) FROM photo_collections")[0] == int(mode == "append")

    api_env.scenario(scenario)
