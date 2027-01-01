"""Explicit tag scopes use current, bounded SQL membership."""

import pytest

from photo_search.api.errors import ApiError
from photo_search.catalog.db import Catalog
from photo_search.tags import create_personal, decide
from photo_search.tags.browse import cache_for
from photo_search.tags.runs import Rule
from photo_search.tags.search import resolve
from tests.integration.test_auto_tags_runs import SPACE, finish, runner, seed, tag_id


def test_combinations_and_fingerprint(tmp_path):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as cat:
        first = create_personal(cat, identity, "乐器", request_id="one")
        second = create_personal(cat, identity, "旅途", request_id="two")
        for tag, ids in ((first, [1, 2]), (second, [2, 3])):
            decide(
                cat,
                identity,
                tag_id=tag,
                asset_ids=ids,
                action="INCLUDE",
                expected_version=0,
                request_id=str(tag),
            )
        db = cat.connection

        def query(**kw):
            sql, args, echo = resolve(db, {"library_id": identity, **kw})
            return (
                [
                    r[0]
                    for r in db.execute(
                        "SELECT a.asset_id FROM assets a WHERE " + sql + " ORDER BY 1", args
                    )
                ],
                echo,
                sql,
                args,
            )

        assert query(include_ids=[first, second], match="any")[0] == [1, 2, 3]
        assert query(include_ids=[first, second], match="all")[0] == [2]
        assert query(fixed_id=first, include_ids=[second], exclude_ids=[])[0] == [2]
        assert query(include_ids=[first], exclude_ids=[second])[0] == [1]
        result, echo, sql, args = query(include_ids=[second, first, first])
        assert echo["include_ids"] == sorted([first, second]) and len(echo["fingerprint"]) == 64
        assert query(include_ids=[first, second], fingerprint=echo["fingerprint"])[0] == result
        plan = " ".join(
            str(tuple(row))
            for row in db.execute(
                "EXPLAIN QUERY PLAN SELECT a.asset_id FROM assets a WHERE " + sql, args
            )
        )
        assert "asset_tags" in plan and "INDEX" in plan
        decide(
            cat,
            identity,
            tag_id=first,
            asset_ids=[1],
            action="RESTORE",
            expected_version=1,
            request_id="change",
        )
        with pytest.raises(ApiError) as exc:
            query(include_ids=[first, second], fingerprint=echo["fingerprint"])
        assert exc.value.code == "TAG_FILTER_STALE"


def test_system_requires_current_published_rule_even_in_any(tmp_path):
    from photo_search.tags.browse import directory
    from photo_search.tags.edit import options

    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as cat:
        personal = create_personal(cat, identity, "乐器", request_id="p")
        system = tag_id(cat, "T099")
        request = {"library_id": identity, "include_ids": [personal, system]}

        def choices():
            return {row["tag_id"] for row in options(cat, for_search=True)["items"]}

        assert choices() == {personal}
        assert not directory(cat, tag_id=system)["items"][0]["searchable"]
        with pytest.raises(ApiError) as exc:
            resolve(cat.connection, request)
        assert exc.value.code == "TAG_FILTER_STALE"
        job = runner(cat, identity)
        assert finish(job, job.start(SPACE, [Rule("T099", ("x",), 0.5)]))["state"] == "PUBLISHED"
        assert choices() == {personal, system}
        assert directory(cat, tag_id=system)["items"][0]["searchable"]
        assert not directory(cat, tag_id=system, manual_only=True)["items"][0]["searchable"]
        cache = cache_for(cat)
        before = cache.before_snapshot()
        sql, args, echo = resolve(cat.connection, request, cache=cache, before=before)
        assert [
            r[0]
            for r in cat.connection.execute(
                "SELECT a.asset_id FROM assets a WHERE " + sql + " ORDER BY 1", args
            )
        ] == [1, 2]
        assert len([x for x in echo["items"] if x["name"] == "乐器"]) == 2
        with cat.write() as db:
            db.execute("UPDATE tag_coverage SET status='FAILED' WHERE asset_id=1")
        with pytest.raises(ApiError) as exc:
            resolve(
                cat.connection,
                {**request, "fingerprint": echo["fingerprint"]},
                cache=cache,
                before=cache.before_snapshot(),
            )
        assert exc.value.code == "TAG_FILTER_STALE"
        with cat.write() as db:
            db.execute("UPDATE index_generations SET is_active=0")
        assert choices() == {personal}
        assert not directory(cat, tag_id=system)["items"][0]["searchable"]
        with pytest.raises(ApiError) as exc:
            resolve(cat.connection, request)
        assert exc.value.code == "TAG_FILTER_STALE"


def test_validation_and_empty_members(tmp_path, monkeypatch):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as cat:
        tag = create_personal(cat, identity, "空", request_id="p")
        sql, args, _ = resolve(cat.connection, {"library_id": identity, "include_ids": [tag]})
        assert (
            list(cat.connection.execute("SELECT a.asset_id FROM assets a WHERE " + sql, args)) == []
        )
        for extra in (
            {"include_ids": [True]},
            {"include_ids": [2**63]},
            {"include_ids": [tag], "exclude_ids": [tag]},
            {"fixed_id": tag, "exclude_ids": [tag]},
            {"include_ids": [tag], "x": 1},
            {"include_ids": [tag], "match": []},
            {"include_ids": [tag], "fingerprint": "bad"},
        ):
            with pytest.raises(ApiError) as exc:
                resolve(cat.connection, {"library_id": identity, **extra})
            assert exc.value.code == "TAG_FILTER_INVALID"
        for data in (
            {"library_id": "other", "include_ids": [tag]},
            {"library_id": identity, "include_ids": [999999]},
        ):
            with pytest.raises(ApiError) as exc:
                resolve(cat.connection, data)
            assert exc.value.code == "TAG_FILTER_STALE"
        monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
        with pytest.raises(ApiError) as exc:
            resolve(cat.connection, {"library_id": identity, "include_ids": [tag]})
        assert exc.value.code == "TAG_FILTER_STALE"


def test_cache_invalidates_on_visibility_and_disabled_tags(tmp_path):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as cat:
        tag = create_personal(cat, identity, "可见", request_id="v")
        decide(
            cat,
            identity,
            tag_id=tag,
            asset_ids=[1],
            action="INCLUDE",
            expected_version=0,
            request_id="add",
        )
        cache = cache_for(cat)
        request = {"library_id": identity, "include_ids": [tag]}
        _, _, echo = resolve(cat.connection, request, cache=cache, before=cache.before_snapshot())
        with cat.write() as db:
            db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
        with pytest.raises(ApiError) as exc:
            resolve(
                cat.connection,
                {**request, "fingerprint": echo["fingerprint"]},
                cache=cache,
                before=cache.before_snapshot(),
            )
        assert exc.value.code == "TAG_FILTER_STALE"
        with cat.write() as db:
            db.execute("UPDATE tags SET active=0 WHERE tag_id=?", (tag,))
        with pytest.raises(ApiError) as exc:
            resolve(cat.connection, request)
        assert exc.value.code == "TAG_FILTER_STALE"


def test_twenty_all_conditions_and_unavailable_names(tmp_path):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as cat:
        tags = [
            create_personal(cat, identity, f"标签{i:02d}", request_id=f"p{i}") for i in range(20)
        ]
        for i, tag in enumerate(tags):
            decide(
                cat,
                identity,
                tag_id=tag,
                asset_ids=[1],
                action="INCLUDE",
                expected_version=0,
                request_id=f"a{i}",
            )
        sql, args, _ = resolve(
            cat.connection, {"library_id": identity, "include_ids": tags, "match": "all"}
        )
        assert [
            r[0]
            for r in cat.connection.execute("SELECT a.asset_id FROM assets a WHERE " + sql, args)
        ] == [1]
        with cat.write() as db:
            db.execute("UPDATE tags SET active=0 WHERE tag_id=?", (tags[0],))
        with pytest.raises(ApiError) as exc:
            resolve(cat.connection, {"library_id": identity, "include_ids": [tags[0], 999999]})
        assert (
            str(tags[0]) in str(exc.value)
            and "标签00" in str(exc.value)
            and "999999" in str(exc.value)
        )
