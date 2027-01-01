from __future__ import annotations

import pytest
from p3_persons_page_fixtures import seed_library

from photo_search import photo_smart_collections as smart
from photo_search.api.errors import ApiError
from photo_search.tags import (
    create_personal,
    decide,
    library_identity,
    rule_references,
    update_personal,
)
from photo_search.tags.browse import cache_for
from photo_search.tags.search import resolve


def test_tag_rule_snapshot_dependency_and_recovery(api_env, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "1")
    cat = api_env.service.catalog
    assets = [
        int(x["asset_id"]) for x in seed_library(api_env, {"a.jpg": [], "b.jpg": []}).values()
    ]
    lib = library_identity(cat.connection)
    tag = create_personal(cat, lib, "主题", request_id="smart-tag-create")
    other = create_personal(cat, lib, "无关", request_id="smart-tag-other")
    decide(
        cat,
        lib,
        tag_id=tag,
        asset_ids=[assets[0]],
        action="INCLUDE",
        expected_version=0,
        request_id="smart-tag-include",
    )
    with cat.read_snapshot() as db:
        _, _, echo = resolve(db, {"library_id": lib, "include_ids": [tag]})
    source = {
        "payload": {
            "request_id": "source",
            "retrieval_mode": "text",
            "original_query": "测试",
            "tag_filter": {k: v for k, v in echo.items() if k != "items"},
        },
        "confirmed_execution": {"mode": "ranked_candidates", "retrieval_mode": "text"},
    }
    rule = smart.rule_from_search(source)
    assert rule["request"]["tag_filter"] == {
        k: echo[k] for k in ("library_id", "include_ids", "exclude_ids", "match", "fixed_id")
    }
    invalid = {
        **source,
        "payload": {**source["payload"], "tag_filter": {"library_id": lib, "include_ids": [tag]}},
    }
    with pytest.raises(ApiError, match="标签"):
        smart.rule_from_search(invalid)
    with cat.read_snapshot() as db:
        signature = smart.dependency_signature(db, rule)[0]
    collection = smart.create_collection(
        cat,
        "收藏",
        "smart-tag-save",
        rule,
        request_hash="h",
        auth_hash="a",
        source_hash="s",
        expected_tag_filter=source["payload"]["tag_filter"],
    )["collection"]
    ident, token = collection["smart_id"], collection["instance_token"]
    smart.publish_candidates(
        cat, ident, [assets[0]], signature=signature, expected_tag_fingerprint=echo["fingerprint"]
    )
    listed = smart.list_collections(cat)["collections"][0]
    assert listed["cover_asset_id"] is None and listed["candidate_count"] is None
    cache = cache_for(cat)
    detail = smart.detail(cat, ident, instance_token=token, tag_cache=cache)
    assert detail["rule"]["tag_items"][0]["name"] == "主题"
    update_personal(cat, lib, tag, expected_version=1, request_id="smart-tag-rename", name="新名称")
    update_personal(
        cat, lib, other, expected_version=0, request_id="smart-tag-unrelated", name="无关新名称"
    )
    with cat.read_snapshot() as db:
        assert smart.dependency_signature(db, rule)[0] == signature
    assert (
        smart.detail(cat, ident, instance_token=token, tag_cache=cache)["rule"]["tag_items"][0][
            "name"
        ]
        == "新名称"
    )
    decide(
        cat,
        lib,
        tag_id=tag,
        asset_ids=[assets[1]],
        action="INCLUDE",
        expected_version=2,
        request_id="smart-tag-second",
    )
    with cat.read_snapshot() as db:
        current = smart.dependency_signature(db, rule)[0]
        actual = resolve(db, rule["request"]["tag_filter"])[2]["fingerprint"]
    assert current != signature
    for reader in (smart.ranked_assets_page, smart.ranked_assets_for_static_save):
        kwargs = {
            "order": "rank",
            "eligible_asset_ids": assets,
            "instance_token": token,
            "tag_cache": cache,
        }
        result = reader(cat, None, ident, **kwargs)
        assert result["assets"] == [] and result["refresh_required"]
        assert result["collection"]["candidate_count"] is None
        assert result["collection"]["truncated"] is False
    with pytest.raises(ApiError) as rejected:
        smart.publish_candidates(
            cat,
            ident,
            [assets[0]],
            signature=signature,
            expected_tag_fingerprint=echo["fingerprint"],
        )
    assert rejected.value.code == "PHOTO_SMART_DEPENDENCY_CHANGED"
    smart.publish_candidates(cat, ident, assets, signature=current, expected_tag_fingerprint=actual)
    with cat.read_snapshot() as db:
        reference_version = rule_references(db, lib, tag)["reference_version"]
    update_personal(
        cat,
        lib,
        tag,
        expected_version=3,
        request_id="smart-tag-disable",
        active=False,
        reference_version=reference_version,
    )
    unavailable = smart.detail(cat, ident, instance_token=token, tag_cache=cache)
    assert unavailable["collection"]["freshness"] == "TAG_UNAVAILABLE"
    assert "恢复" in unavailable["collection"]["tag_notice"]
    with pytest.raises(ApiError) as stale:
        smart.ranked_assets_page(
            cat, None, ident, instance_token=token, eligible_asset_ids=assets, tag_cache=cache
        )
    assert stale.value.code == "TAG_FILTER_STALE"
    update_personal(cat, lib, tag, expected_version=4, request_id="smart-tag-enable", active=True)
    assert (
        smart.detail(cat, ident, instance_token=token, tag_cache=cache)["collection"]["freshness"]
        == "CURRENT"
    )


def test_tag_source_rechecked_inside_write_and_idempotency(api_env, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "1")
    cat = api_env.service.catalog
    asset = int(next(iter(seed_library(api_env, {"one.jpg": []}).values()))["asset_id"])
    lib = library_identity(cat.connection)
    tag = create_personal(cat, lib, "来源", request_id="source-tag")
    with cat.read_snapshot() as db:
        _, _, echo = resolve(db, {"library_id": lib, "include_ids": [tag]})
    expected = {k: v for k, v in echo.items() if k != "items"}
    rule = smart.rule_from_search(
        {
            "payload": {"request_id": "src", "original_query": "", "tag_filter": expected},
            "confirmed_execution": {"mode": "all_filter_matches", "retrieval_mode": "text"},
        }
    )
    args = dict(request_hash="h", auth_hash="a", source_hash="s", expected_tag_filter=expected)
    created = smart.create_collection(cat, "一次", "once", rule, **args)["collection"]
    decide(
        cat,
        lib,
        tag_id=tag,
        asset_ids=[asset],
        action="INCLUDE",
        expected_version=0,
        request_id="source-change",
    )
    assert smart.create_collection(cat, "一次", "once", rule, **args)["reused"]
    with pytest.raises(ApiError) as error:
        smart.create_collection(cat, "新建", "new", rule, **args)
    assert error.value.code == "TAG_FILTER_STALE"
    with pytest.raises(ApiError) as error:
        smart.replace_rule(
            cat,
            created["smart_id"],
            instance_token=created["instance_token"],
            expected_revision=1,
            rule=rule,
            request_id="replace",
            auth_hash="a",
            request_hash="h",
            expected_tag_filter=expected,
        )
    assert error.value.code == "TAG_FILTER_STALE"


def test_tag_refresh_coalesces_rejects_old_work_and_recovers(api_env, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "1")
    cat = api_env.service.catalog
    assets = [
        int(x["asset_id"]) for x in seed_library(api_env, {"a.jpg": [], "b.jpg": []}).values()
    ]
    lib = library_identity(cat.connection)
    tag = create_personal(cat, lib, "刷新", request_id="refresh-tag")
    decide(
        cat,
        lib,
        tag_id=tag,
        asset_ids=[assets[0]],
        action="INCLUDE",
        expected_version=0,
        request_id="refresh-first",
    )
    with cat.read_snapshot() as db:
        _, _, echo = resolve(db, {"library_id": lib, "include_ids": [tag]})
    scope = {k: v for k, v in echo.items() if k != "items"}
    rule = smart.rule_from_search(
        {
            "payload": {
                "request_id": "src",
                "retrieval_mode": "text",
                "original_query": "测试",
                "tag_filter": scope,
            },
            "confirmed_execution": {"mode": "ranked_candidates", "retrieval_mode": "text"},
        }
    )
    collection = smart.create_collection(
        cat,
        "刷新",
        "refresh-collection",
        rule,
        request_hash="h",
        auth_hash="a",
        source_hash="s",
        expected_tag_filter=scope,
    )["collection"]
    ident, token = collection["smart_id"], collection["instance_token"]
    first = smart.request_refresh(cat, ident, instance_token=token)
    same = smart.request_refresh(cat, ident, instance_token=token)
    assert same["refresh_id"] == first["refresh_id"]
    lease = smart.claim_refresh_lease(cat, ident, refresh_id=first["refresh_id"], rule_revision=1)
    assert lease is not None
    decide(
        cat,
        lib,
        tag_id=tag,
        asset_ids=[assets[1]],
        action="INCLUDE",
        expected_version=1,
        request_id="refresh-second",
    )
    with pytest.raises(ApiError) as rejected:
        smart.publish_candidates(
            cat,
            ident,
            [assets[0]],
            signature=first["signature"],
            expected_tag_fingerprint=scope["fingerprint"],
            expected_rule_revision=1,
            lease_owner=lease["lease_owner"],
            refresh_id=first["refresh_id"],
        )
    assert rejected.value.code == "PHOTO_SMART_DEPENDENCY_CHANGED"
    assert smart.recover_interrupted_refreshes(cat) == 1
    retry = smart.request_refresh(cat, ident, instance_token=token)
    assert retry["status"] == "QUEUED" and retry["refresh_id"] != first["refresh_id"]
    lease2 = smart.claim_refresh_lease(cat, ident, refresh_id=retry["refresh_id"], rule_revision=1)
    with cat.read_snapshot() as db:
        actual = resolve(db, rule["request"]["tag_filter"])[2]["fingerprint"]
    with pytest.raises(ApiError) as old_lease:
        smart.publish_candidates(
            cat,
            ident,
            assets,
            signature=retry["signature"],
            expected_rule_revision=1,
            expected_tag_fingerprint=actual,
            lease_owner=lease["lease_owner"],
            refresh_id=first["refresh_id"],
        )
    assert old_lease.value.code == "PHOTO_SMART_LEASE_EXPIRED"
    smart.publish_candidates(
        cat,
        ident,
        assets,
        signature=retry["signature"],
        expected_rule_revision=1,
        expected_tag_fingerprint=actual,
        lease_owner=lease2["lease_owner"],
        refresh_id=retry["refresh_id"],
    )
    assert smart.detail(cat, ident, instance_token=token)["collection"]["freshness"] == "CURRENT"

    # A refresh that saw an intermediate membership cannot publish when the set
    # returns to its initial contents, even though the long-lived signature matches.
    decide(
        cat,
        lib,
        tag_id=tag,
        asset_ids=[assets[1]],
        action="RESTORE",
        expected_version=2,
        request_id="aba-remove",
    )
    with cat.read_snapshot() as db:
        intermediate = resolve(db, rule["request"]["tag_filter"])[2]["fingerprint"]
    decide(
        cat,
        lib,
        tag_id=tag,
        asset_ids=[assets[1]],
        action="INCLUDE",
        expected_version=3,
        request_id="aba-return",
    )
    with cat.read_snapshot() as db:
        assert smart.dependency_signature(db, rule)[0] == retry["signature"]
    with pytest.raises(ApiError) as aba:
        smart.publish_candidates(
            cat,
            ident,
            [assets[0]],
            signature=retry["signature"],
            expected_tag_fingerprint=intermediate,
        )
    assert aba.value.code == "PHOTO_SMART_DEPENDENCY_CHANGED"
    assert smart.detail(cat, ident, instance_token=token)["collection"]["candidate_count"] == 2
