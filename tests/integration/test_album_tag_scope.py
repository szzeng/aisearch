"""Synthetic album tag membership, isolation, and snapshot invalidation."""

import pytest

from photo_search.api.errors import ApiError
from photo_search.catalog.db import Catalog
from photo_search.tags import album, create_personal, decide
from photo_search.tags.browse import cache_for
from photo_search.tags.runs import Rule
from tests.integration.test_auto_tags_runs import SPACE, finish, runner, seed, tag_id

BINDING = {"kind": "person", "person_id": 1, "media_type": "all"}
WHERE = "a.asset_id IN (?,?)"
PARAMS = [1, 2]


def test_album_options_scope_and_cache(tmp_path, monkeypatch):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as cat:
        personal = create_personal(cat, identity, "个人", request_id="personal")
        decide(
            cat,
            identity,
            tag_id=personal,
            asset_ids=[1, 2, 3],
            action="INCLUDE",
            expected_version=0,
            request_id="include",
        )
        cache = cache_for(cat)
        before = cache.before_snapshot()
        with cat.read_snapshot() as db:
            result = album.options(db, WHERE, PARAMS, BINDING, cache=cache, before=before)
            assert [(x["tag_id"], x["count"]) for x in result["items"]] == [(personal, 2)]
            token = result["items"][0]["album_tag_key"]
            monkeypatch.setattr(album, "_summaries", lambda *_: pytest.fail("unexpected recompute"))
            sql, args, echo = album.scope(
                db, token, WHERE, PARAMS, BINDING, cache=cache, before=before
            )
            assert echo == {"album_tag_key": token}
            assert [
                r[0]
                for r in db.execute(
                    "SELECT a.asset_id FROM assets a WHERE "
                    + WHERE
                    + " AND "
                    + sql
                    + " ORDER BY a.asset_id",
                    PARAMS + args,
                )
            ] == [1, 2]
            with pytest.raises(ApiError):
                album.scope(
                    db,
                    token,
                    WHERE,
                    PARAMS,
                    {**BINDING, "person_id": 2},
                    cache=cache,
                    before=before,
                )
        monkeypatch.undo()
        with cat.write() as db:
            db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
        before = cache.before_snapshot()
        with cat.read_snapshot() as db:
            with pytest.raises(ApiError):
                album.scope(db, token, WHERE, PARAMS, BINDING, cache=cache, before=before)
            assert (
                album.options(db, WHERE, PARAMS, BINDING, cache=cache, before=before)["items"][0][
                    "count"
                ]
                == 1
            )
            monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
            with pytest.raises(ApiError):
                album.options(db, WHERE, PARAMS, BINDING)


def test_system_compatibility_and_manual_override(tmp_path):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as cat:
        system = tag_id(cat, "T099")
        decide(
            cat,
            identity,
            tag_id=system,
            asset_ids=[1],
            action="INCLUDE",
            expected_version=0,
            request_id="manual",
        )
        assert album.options(cat.connection, WHERE, PARAMS, BINDING)["items"] == []
        job = runner(cat, identity)
        assert finish(job, job.start(SPACE, [Rule("T099", ("x",), 0.5)]))["state"] == "PUBLISHED"
        items = album.options(cat.connection, WHERE, PARAMS, BINDING)["items"]
        assert [(x["tag_id"], x["count"]) for x in items] == [(system, 2)]
        sql, values, _ = album.scope(
            cat.connection, items[0]["album_tag_key"], WHERE, PARAMS, BINDING
        )
        assert [
            row[0]
            for row in cat.connection.execute(
                "SELECT a.asset_id FROM assets a WHERE "
                + WHERE
                + " AND "
                + sql
                + " ORDER BY a.asset_id",
                PARAMS + values,
            )
        ] == [1, 2]
        decide(
            cat,
            identity,
            tag_id=system,
            asset_ids=[1],
            action="EXCLUDE",
            expected_version=cat.connection.execute(
                "SELECT member_version FROM tags WHERE tag_id=?", (system,)
            ).fetchone()[0],
            request_id="exclude",
        )
        assert album.options(cat.connection, WHERE, PARAMS, BINDING)["items"][0]["count"] == 1
        with cat.write() as db:
            db.execute("UPDATE index_generations SET is_active=0")
        assert album.options(cat.connection, WHERE, PARAMS, BINDING)["items"] == []


def test_top_twelve_and_empty_album(tmp_path):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as cat:
        tags = []
        for i in range(14):
            tag = create_personal(cat, identity, f"标签{i}", request_id=f"create-{i}")
            decide(
                cat,
                identity,
                tag_id=tag,
                asset_ids=[1] if i else [1, 2],
                action="INCLUDE",
                expected_version=0,
                request_id=f"add-{i}",
            )
            tags.append(tag)
        result = album.options(cat.connection, WHERE, PARAMS, BINDING)
        assert [(x["tag_id"], x["count"]) for x in result["items"]] == [
            (tags[0], 2),
            *[(tag, 1) for tag in tags[1:12]],
        ]
        assert album.options(cat.connection, "a.asset_id=?", [999999], BINDING)["items"] == []
