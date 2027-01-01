"""D1 read-only directory, shared timeline and member invalidation."""

import pytest

from photo_search.api.errors import ApiError
from photo_search.api.timeline import timeline_page, timeline_periods
from photo_search.catalog.db import Catalog
from photo_search.tags import create_personal, decide, library_identity, members
from photo_search.tags.browse import cache_for, directory
from photo_search.tags.runs import Rule
from tests.integration.test_auto_tags_evidence import put_ocr
from tests.integration.test_auto_tags_runs import SPACE, finish, runner, seed, tag_id


def test_preview_shell_and_authenticated_routes(api_env, monkeypatch):
    async def check(client):
        monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
        shell = (await client.get("/")).text
        assert (
            "view-themes" not in shell and "tag-albums" not in shell and "?view=themes" not in shell
        )
        assert (await client.get("/api/v1/tags")).status_code in (401, 403)
        await api_env.authenticate(client)
        assert (await client.get("/api/v1/tags")).status_code == 404
        assert "tag-editor" not in shell
        for endpoint in ("assets", "periods"):
            assert (
                await client.get(f"/api/v1/timeline/{endpoint}?kind=tag&tag_key=x")
            ).status_code == 404
        monkeypatch.delenv("PHOTO_SEARCH_TAGS_PREVIEW", raising=False)
        for path in ("/", "/web/index.html", "/places", "/persons", "/map", "/search"):
            html = (await client.get(path)).text
            assert html.index("tag-editor.js") < html.index("photo-info.js")
            assert "tag-editor.css" in html
            assert html.count('data-shell-page="themes"') == 1
            assert html.index('data-shell-page="places"') < html.index('data-shell-page="themes"')
            if path in ("/", "/web/index.html"):
                assert 'data-tags-preview="1"' in html and 'id="view-themes"' in html
                assert html.index("tag-albums.js") < html.index("/web/app.js")
                assert "tag-albums.css" in html
        for asset in ("tag-albums.css", "tag-albums.js", "tag-editor.js", "tag-editor.css"):
            assert (await client.get("/web/" + asset)).status_code == 200
        response = await client.get("/api/v1/tags")
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["items"]) == 65 and len({x["category"] for x in body["items"]}) == 10
        assert not any(x["count"] for x in body["items"])
        assert not body["progress"]["indexed"]
        assert (await client.get("/api/v1/tags?progress_only=true")).json()["progress"][
            "total"
        ] == 0
        assert (await client.get("/api/v1/timeline/assets?tag_key=x")).status_code == 422
        assert (await client.get("/api/v1/timeline/periods?kind=tag&tag_key=x")).status_code == 422

    api_env.scenario(check)


def test_manual_directory_pages_and_cache_only(api_env, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "1")
    for i in range(4):
        api_env.add_photo(f"{i}.jpg", color=(60 * i, 12, 20))
    api_env.scan(api_env.register_source()["source_id"])
    cat = api_env.service.catalog
    identity = library_identity(cat.connection)
    ids = [r[0] for r in cat.read_all("SELECT asset_id FROM assets ORDER BY asset_id")]
    assert len(ids) == 4
    for name in ("旅途Ａ", "旅途B", "旅途C"):
        create_personal(cat, identity, name, request_id=name)
    for code in ("T027", "T113"):
        decide(
            cat,
            identity,
            tag_id=tag_id(cat, code),
            asset_ids=ids,
            action="INCLUDE",
            expected_version=0,
            request_id=code,
        )

    async def check(client):
        await api_env.authenticate(client)

        async def get(params):
            reply = await client.get("/api/v1/tags", params=params)
            assert reply.status_code == 200, reply.text
            return reply.json()

        one = await get({"query": "旅途", "limit": 2})
        assert [r["name"] for r in one["items"]] == ["旅途A", "旅途B"]
        two = await get({"query": "旅途", "limit": 2, "cursor": one["next_cursor"]})
        assert [r["name"] for r in two["items"]] == ["旅途C"] and not two["next_cursor"]
        assert (
            await client.get("/api/v1/tags", params={"cursor": one["next_cursor"]})
        ).status_code == 422
        private = (await get({"query": "文档"}))["items"][0]
        assert private["cover_asset_id"] is None and private["count"] == 4
        item = (await get({"query": "沙灘"}))["items"][0]
        assert item["name"] == "海边" and item["cover_asset_id"] in ids and item["count"] == 4
        assert (await get({"tag_id": item["tag_id"]}))["items"] == [item]
        thumb = await client.get(
            f"/api/v1/storage/library-retention/assets/{ids[0]}/cached-thumbnail"
        )
        assert thumb.status_code == 404
        params = {"kind": "tag", "tag_key": item["tag_key"], "time_basis": "library"}
        periods = await client.get("/api/v1/timeline/periods", params=params)
        assert periods.status_code == 200, periods.text
        assert periods.json()["counts"]["effective_total"] == 4
        url = "/api/v1/timeline/assets"
        params["limit"] = 2
        first = (await client.get(url, params=params)).json()
        assert all(a["thumbnail_url"].endswith("/cached-thumbnail") for a in first["assets"])
        second = (await client.get(url, params={**params, "cursor": first["next_cursor"]})).json()
        assert sorted(a["asset_id"] for a in first["assets"] + second["assets"]) == ids
        reverse = (
            await client.get(url, params={**params, "before_cursor": second["assets"][0]["anchor"]})
        ).json()
        assert reverse["assets"] == first["assets"]
        mixed = await client.get(
            url, params={**params, "cursor": first["next_cursor"], "tag_key": private["tag_key"]}
        )
        assert mixed.status_code in (409, 422)
        decide(
            cat,
            identity,
            tag_id=item["tag_id"],
            asset_ids=ids[:1],
            action="EXCLUDE",
            expected_version=1,
            request_id="exclude",
        )
        assert (await client.get(url, params=params)).status_code == 409
        assert (await get({"tag_id": item["tag_id"]}))["items"][0]["count"] == 3

    api_env.scenario(check)


def test_machine_and_manual_match_b_and_stale_ocr_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "1")
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        with catalog.write() as db:
            put_ocr(db, 1, "ticket")
        job = runner(catalog, identity)
        rule = Rule("T099", ("x",), 0.5, ocr_mode="required", ocr_terms=("ticket",))
        assert finish(job, job.start(SPACE, [rule]))["state"] == "PUBLISHED"
        tag = tag_id(catalog, "T099")
        decide(
            catalog,
            identity,
            tag_id=tag,
            asset_ids=[3],
            action="INCLUDE",
            expected_version=catalog.read_one(
                "SELECT member_version FROM tags WHERE tag_id=?", (tag,)
            )[0],
            request_id="include",
        )
        with catalog.write() as db:
            db.executemany(
                "INSERT INTO tag_incremental_queue(asset_id,token,dirty,attempts,error) "
                "VALUES(?,'test',1,?,'error')",
                [(1, 1), (2, 3)],
            )
        progress = directory(catalog, progress_only=True)["progress"]
        assert progress["waiting"] == 1 and progress["failed"] == 1
        assert progress["confirmed"] == 3 and progress["covered"] == 1
        cache = cache_for(catalog)
        item = directory(catalog, tag_id=tag, tag_cache=cache)["items"][0]
        manual = directory(catalog, tag_id=tag, manual_only=True)["items"][0]
        assert item["count"] == 2 and manual["count"] == 1
        assert members(db, identity, tag) == [1, 3]

        def read(row):
            return sorted(
                a["asset_id"]
                for a in timeline_page(
                    catalog,
                    kind="tag",
                    tag_key=row["tag_key"],
                    time_basis="library",
                    tag_cache=cache,
                )["assets"]
            )

        assert read(item) == [1, 3] and read(manual) == [3]
        with catalog.write() as db:
            put_ocr(db, 1, "other")
        with pytest.raises(ApiError, match="主题已变化"):
            read(item)
        assert read(manual) == [3]
        fresh = directory(catalog, tag_id=tag)["items"][0]
        assert read(fresh) == [3]
        with catalog.write() as db:
            db.execute("UPDATE index_generations SET is_active=0")
        assert directory(catalog, tag_id=tag, tag_cache=cache)["items"][0]["automatic_unavailable"]
        assert read(manual) == [3]
        with Catalog.open(data_root=tmp_path / "other") as other:
            with pytest.raises(ApiError, match="主题已变化"):
                timeline_periods(other, kind="tag", tag_key=fresh["tag_key"])


def test_cached_scope_brackets_snapshot_and_skips_rehash(api_env, monkeypatch):
    from photo_search.tags import browse
    from photo_search.taken_time.contract import civil_key

    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "1")
    cat = api_env.service.catalog
    tag = tag_id(cat, "T027")
    with cat.write() as db:
        db.execute(
            "INSERT INTO source_roots(display_name,root_path,status) VALUES ('test','test','ONLINE')"
        )
        for i in range(1, 97):
            db.execute(
                "INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES (?,?,1,1)",
                (i, f"{i:064x}"),
            )
            db.execute(
                "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES (1,?,?,?,1,1,'PRESENT')",
                (f"{i}.jpg", str(i), i),
            )
            db.execute(
                "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) VALUES(?,?,'EXIF_ORIGINAL','HIGH')",
                (i, civil_key(2026, 1 + (i - 1) // 16, 1, 12, i % 16)),
            )
    decide(
        cat,
        library_identity(db),
        tag_id=tag,
        asset_ids=list(range(1, 97)),
        action="INCLUDE",
        expected_version=0,
        request_id="all",
    )
    calls = []
    original = browse._summaries

    def counted(*args):
        calls.append(1)
        return original(*args)

    monkeypatch.setattr(browse, "_summaries", counted)

    async def check(client):
        await api_env.authenticate(client)
        item = (await client.get("/api/v1/tags", params={"tag_id": tag})).json()["items"][0]
        assert item["count"] == 96
        params = {"kind": "tag", "tag_key": item["tag_key"]}
        url = "/api/v1/timeline/assets"
        first = (await client.get(url, params={**params, "limit": 60})).json()
        assert len(first["assets"]) == 60
        second = (
            await client.get(url, params={**params, "limit": 60, "cursor": first["next_cursor"]})
        ).json()
        assert (
            len(second["assets"]) == 36
            and len({x["asset_id"] for x in first["assets"] + second["assets"]}) == 96
        )
        seek = (
            await client.get(
                url, params={**params, "seek_date": "2026-02-01", "position_metadata": True}
            )
        ).json()
        assert 17 <= seek["seek_asset_id"] <= 32
        periods = await client.get("/api/v1/timeline/periods", params={**params, "year": 2026})
        assert periods.json()["counts"]["effective_total"] == 96
        assert calls == [1]
        cache = cache_for(cat)
        before = cache.before_snapshot()
        with cat.write() as db:
            db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
        with cat.read_snapshot() as db:
            row = db.execute("SELECT * FROM tags WHERE tag_id=?", (tag,)).fetchone()
            assert cache.read(db, [row], False, before)[tag][0] == 95
        assert (
            await client.get(url, params={**params, "cursor": first["next_cursor"]})
        ).status_code == 409
        assert (await client.get("/api/v1/timeline/periods", params=params)).status_code == 409
        assert len(calls) == 3

    api_env.scenario(check)
    cache = cache_for(cat)
    cat.close()
    assert cache.closed and not cache.entries


def test_directory_disconnect_returns_response(api_env, monkeypatch):
    from photo_search.api import routes

    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "1")

    async def interrupted(*args, **kwargs):
        return routes.Response(status_code=499)

    monkeypatch.setattr(routes, "_memory_disconnectable_read", interrupted)

    async def check(client):
        await api_env.authenticate(client)
        assert (await client.get("/api/v1/tags")).status_code == 499

    api_env.scenario(check)
