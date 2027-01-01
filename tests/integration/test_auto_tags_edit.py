from photo_search.tags import library_identity


def test_edit_routes_and_atomic_state(api_env, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "1")
    api_env.add_photo("one.jpg")
    api_env.scan(api_env.register_source()["source_id"])
    catalog = api_env.service.catalog
    identity = library_identity(catalog.connection)
    asset = api_env.first_asset_id()

    async def check(client):
        assert (await client.get("/api/v1/tags/options")).status_code in (401, 403)
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)

        async def post(path, body):
            return await client.post("/api/v1/tags/" + path, json=body, headers=headers)

        base = {"library_id": identity}
        create = {**base, "request_id": "create", "name": "自选"}
        assert (await client.post("/api/v1/tags/create", json=create)).status_code == 403
        result = await post("create", create)
        assert result.status_code == 200, result.text
        tag = result.json()["tag_id"]
        assert result.json()["member_version"] == 0
        assert (await post("create", create)).json() == result.json()
        assert (await post("create", {**create, "name": "不同"})).status_code == 409
        pin = {**base, "request_id": "pin", "tag_id": tag, "expected_version": 0, "pinned": True}
        assert (await post("update", pin)).json()["member_version"] == 1
        assert (await post("update", pin)).json()["member_version"] == 1
        page = (await client.get("/api/v1/tags", params={"limit": 1})).json()
        assert [x["tag_id"] for x in page["pinned_items"]] == [tag]
        assert page["pinned_items"][0]["count"] == 0
        assert (await client.get("/api/v1/tags/options", params={"query": "自选"})).json()["items"][
            0
        ]["pinned"]
        body = {
            **base,
            "request_id": "include",
            "tag_id": tag,
            "expected_version": 1,
            "asset_ids": [asset],
            "action": "INCLUDE",
        }
        assert (await post("decide", body)).json()["member_version"] == 2
        assert (await post("decide", body)).json()["member_version"] == 2
        assert (await post("decide", {**body, "action": "RESTORE"})).status_code == 409
        for invalid_ids in ([True], [str(asset)], [asset, asset], [], list(range(1, 102))):
            assert (await post("decide", {**body, "asset_ids": invalid_ids})).status_code == 422
        for extra in ({"pinned": 1}, {"pinned": None}, {"extra": True}, {"active": False}):
            assert (await post("update", {**pin, **extra})).status_code == 422
        wrong = {
            **body,
            "request_id": "cross-library",
            "expected_version": 2,
            "library_id": "another-library",
            "action": "RESTORE",
        }
        assert (await post("decide", wrong)).status_code == 409
        entry = (await client.get(f"/api/v1/tags/assets/{asset}")).json()["items"][0]
        assert entry["source"] == "USER" and entry["decision"] == "INCLUDE"
        assert (await post("decide", {**body, "request_id": "stale"})).status_code == 409
        invalid = {
            **body,
            "request_id": "invalid",
            "expected_version": 2,
            "asset_ids": [asset, 99999999],
        }
        assert (await post("decide", invalid)).status_code == 409
        assert (await client.get(f"/api/v1/tags/assets/{asset}")).json()["items"][0][
            "decision"
        ] == "INCLUDE"
        deactivate = {
            **base,
            "request_id": "off",
            "tag_id": tag,
            "expected_version": 2,
            "active": False,
        }
        assert (await post("update", deactivate)).json()["member_version"] == 3
        assert not (await client.get("/api/v1/tags")).json()["pinned_items"]
        assert (await client.get("/api/v1/tags/options?inactive=true")).json()["items"][0][
            "tag_id"
        ] == tag
        assert not (await client.get(f"/api/v1/tags/assets/{asset}")).json()["items"]
        assert (
            await post(
                "update", {**deactivate, "request_id": "on", "expected_version": 3, "active": True}
            )
        ).status_code == 200
        assert (await client.get(f"/api/v1/tags/assets/{asset}")).json()["items"][0][
            "decision"
        ] == "INCLUDE"
        rename = {
            **base,
            "request_id": "rename",
            "tag_id": tag,
            "expected_version": 4,
            "name": "出游",
        }
        assert (await post("update", rename)).json() == {"tag_id": tag, "member_version": 5}
        renamed = (await client.get(f"/api/v1/tags/assets/{asset}")).json()["items"][0]
        assert renamed["tag_id"] == tag and renamed["name"] == "出游" and not renamed["pinned"]
        remove = {**body, "action": "RESTORE", "expected_version": 5, "request_id": "remove"}
        assert (await post("decide", remove)).json()["member_version"] == 6
        assert not (await client.get(f"/api/v1/tags/assets/{asset}")).json()["items"]
        system = (await client.get("/api/v1/tags/options?limit=1")).json()["items"][0]
        excluded = {
            **base,
            "request_id": "exclude",
            "tag_id": system["tag_id"],
            "expected_version": system["member_version"],
            "asset_ids": [asset],
            "action": "EXCLUDE",
        }
        assert (await post("decide", excluded)).status_code == 200
        entries = (await client.get(f"/api/v1/tags/assets/{asset}")).json()["items"]
        assert next(x for x in entries if x["tag_id"] == system["tag_id"])["decision"] == "EXCLUDE"
        assert (
            await post(
                "decide",
                {
                    **excluded,
                    "request_id": "restore",
                    "expected_version": system["member_version"] + 1,
                    "action": "RESTORE",
                },
            )
        ).status_code == 200
        assert all(
            x["tag_id"] != system["tag_id"]
            for x in (await client.get(f"/api/v1/tags/assets/{asset}")).json()["items"]
        )
        monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
        assert (await client.get("/api/v1/tags/options")).status_code == 404
        assert (await post("create", {**create, "request_id": "closed"})).status_code == 404

    api_env.scenario(check)


def test_pin_limit_and_duplicate_name(api_env, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "1")
    identity = library_identity(api_env.service.catalog.connection)

    async def check(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)

        async def post(path, body):
            return await client.post("/api/v1/tags/" + path, json=body, headers=headers)

        base = {"library_id": identity}
        options = (await client.get("/api/v1/tags/options", params={"limit": 7})).json()
        tags = options["items"]
        assert len(tags) == 7 and options["next_after"] == tags[-1]["tag_id"]
        another = (
            await client.get("/api/v1/tags/options", params={"after": options["next_after"]})
        ).json()
        assert another["items"][0]["tag_id"] > tags[-1]["tag_id"]
        alias = (await client.get("/api/v1/tags/options", params={"query": "沙滩"})).json()
        assert any("海" in item["name"] for item in alias["items"])
        for i, tag in enumerate(tags):
            response = await post(
                "update",
                {
                    **base,
                    "request_id": f"pin{i}",
                    "tag_id": tag["tag_id"],
                    "expected_version": 0,
                    "pinned": True,
                },
            )
            assert response.status_code == (200 if i < 6 else 409), response.text
        directory = (await client.get("/api/v1/tags")).json()
        assert len(directory["pinned_items"]) == 6
        assert not next(x for x in directory["items"] if x["tag_id"] == tags[6]["tag_id"])["pinned"]
        body = {**base, "name": "  示例Ａ ", "request_id": "first"}
        assert (await post("create", body)).status_code == 200
        assert (
            await post("create", {**body, "name": "示例A", "request_id": "second"})
        ).status_code == 409
        assert (
            await post(
                "decide",
                {
                    **base,
                    "request_id": "big",
                    "tag_id": tags[0]["tag_id"],
                    "expected_version": 1,
                    "asset_ids": [2**63],
                    "action": "INCLUDE",
                },
            )
        ).status_code == 422

    api_env.scenario(check)


def test_pinned_beyond_first_page_and_manual_asset_pagination(api_env):
    from photo_search.tags.browse import directory
    from photo_search.tags.edit import asset_tags, create, decision, update

    api_env.add_photo("pages.jpg")
    api_env.scan(api_env.register_source()["source_id"])
    cat, asset = api_env.service.catalog, api_env.first_asset_id()
    identity = library_identity(cat.connection)
    ids = []
    for i in range(51):
        tag = create(cat, library_id=identity, name=f"项目{i}", request_id=f"create{i}")["tag_id"]
        ids.append(tag)
        decision(
            cat,
            library_id=identity,
            tag_id=tag,
            asset_ids=[asset],
            action="INCLUDE",
            expected_version=0,
            request_id=f"add{i}",
        )
    update(cat, library_id=identity, tag_id=tag, expected_version=1, pinned=True, request_id="pin")
    page = directory(cat, limit=50)
    assert tag not in [item["tag_id"] for item in page["items"]]
    assert [(item["tag_id"], item["count"]) for item in page["pinned_items"]] == [(tag, 1)]
    first = asset_tags(cat, asset_id=asset)
    assert first["next_after"] == ids[49]
    last = asset_tags(cat, asset_id=asset, after=first["next_after"])
    assert [item["tag_id"] for item in first["items"] + last["items"]] == ids
    assert last["next_after"] is None and last["items"][0]["pinned"]


def test_pins_survive_backup_and_reopen(tmp_path):
    from photo_search.backup import create_backup, restore_backup
    from photo_search.catalog.db import Catalog
    from photo_search.tags.edit import create, options, update

    root, bundle, restored = tmp_path / "data", tmp_path / "backup", tmp_path / "restored"
    with Catalog.open(data_root=root) as catalog:
        identity = library_identity(catalog.connection)
        tag = create(catalog, library_id=identity, request_id="new", name="备份主题")["tag_id"]
        update(
            catalog,
            library_id=identity,
            request_id="pin",
            tag_id=tag,
            expected_version=0,
            pinned=True,
        )
    create_backup(data_root=root, destination=bundle, stopped=True)
    restore_backup(bundle=bundle, data_root=restored)
    with Catalog.open(data_root=restored) as catalog:
        assert library_identity(catalog.connection) == identity
        item = options(catalog, search="备份主题")["items"][0]
        assert item["tag_id"] == tag and item["pinned"] and item["member_version"] == 1


def test_manual_decisions_survive_republish_reopen_and_receipt_failure(tmp_path):
    import sqlite3

    import pytest

    from photo_search.catalog.db import Catalog
    from photo_search.tags import members
    from photo_search.tags.edit import asset_tags, decision
    from photo_search.tags.runs import Rule
    from tests.integration.test_auto_tags_runs import SPACE, finish, runner, seed, tag_id

    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        job = runner(catalog, identity)
        rules = [Rule("T099", ("x",), 0.5)]
        assert finish(job, job.start(SPACE, rules))["state"] == "PUBLISHED"
        tag = tag_id(catalog, "T099")
        first = asset_tags(catalog, asset_id=1)["items"][0]
        assert first["source"] == "MACHINE"
        batch = dict(
            library_id=identity,
            tag_id=tag,
            asset_ids=[1, 2],
            expected_version=first["member_version"],
            action="EXCLUDE",
        )
        with catalog.write() as db:
            db.execute("""CREATE TEMP TRIGGER reject_receipt BEFORE INSERT ON tag_requests
                WHEN NEW.request_id='fail' BEGIN SELECT RAISE(ABORT, 'failed receipt'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="failed receipt"):
            decision(catalog, request_id="fail", **batch)
        assert members(catalog.connection, identity, tag) == [1, 2]
        assert asset_tags(catalog, asset_id=1)["items"] == [first]
        decision(catalog, request_id="exclude", **batch)
        assert finish(job, job.start(SPACE, rules, force=True))["state"] == "PUBLISHED"
    with Catalog.open(data_root=root) as catalog:
        assert members(catalog.connection, identity, tag) == []
        item = asset_tags(catalog, asset_id=1)["items"][0]
        assert item["source"] == "USER" and item["decision"] == "EXCLUDE"
        decision(
            catalog,
            request_id="restore",
            library_id=identity,
            tag_id=tag,
            expected_version=item["member_version"],
            asset_ids=[1],
            action="RESTORE",
        )
        assert members(catalog.connection, identity, tag) == [1]
        assert asset_tags(catalog, asset_id=1)["items"][0]["source"] == "MACHINE"
        assert asset_tags(catalog, asset_id=2)["items"][0]["decision"] == "EXCLUDE"
