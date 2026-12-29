from __future__ import annotations

import hashlib

import pytest

from photo_search.api.errors import ApiError
from photo_search.api.timeline import timeline_page, timeline_periods
from photo_search.catalog.db import Catalog
from photo_search.photo_collections import (
    create_collection,
    delete_collection,
    edit_members,
    list_collections,
    rename_collection,
)


@pytest.fixture
def catalog(tmp_path):
    instance = Catalog.open(data_root=tmp_path / "data")
    with instance.write() as connection:
        connection.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES('s','/s','ONLINE')")
        for i in range(3):
            digest = hashlib.sha256(str(i).encode()).hexdigest()
            connection.execute("INSERT INTO assets(sha256,byte_size,created_at) VALUES(?,?,?)", (digest, 1, 1_700_000_000_000 + i))
    yield instance
    instance.close()


def test_collection_create_add_remove_positions_and_noop(catalog):
    made = create_collection(catalog, "  Travel  ", "create-a")
    collection = made["collection"]
    cid, token = collection["collection_id"], collection["instance_token"]
    assert create_collection(catalog, "Travel", "create-a")["reused"] is True
    first = edit_members(catalog, cid, [1, 2], action="add", instance_token=token,
                         expected_revision=1)
    assert first["changed"] == 2
    assert [r["position"] for r in catalog.read_all(
        "SELECT position FROM photo_collection_members ORDER BY position")] == [1, 2]
    assert edit_members(catalog, cid, [2], action="add", instance_token=token,
                        expected_revision=2)["changed"] == 0
    assert edit_members(catalog, cid, [1], action="remove", instance_token=token,
                        expected_revision=2)["changed"] == 1
    edit_members(catalog, cid, [3], action="add", instance_token=token,
                 expected_revision=3)
    rows = catalog.read_all("SELECT asset_id,position FROM photo_collection_members ORDER BY position")
    assert [(int(r["asset_id"]), int(r["position"])) for r in rows] == [(2, 2), (3, 3)]
    assert catalog.read_one("SELECT member_count FROM photo_collections WHERE collection_id=?", (cid,))[0] == 2


def test_photo_collection_rejects_invalid_add_without_partial_write(catalog):
    collection = create_collection(catalog, "Travel", "create-a")["collection"]
    with pytest.raises(ApiError):
        edit_members(catalog, collection["collection_id"], [1, 999], action="add",
                     instance_token=collection["instance_token"], expected_revision=1)
    assert catalog.read_one("SELECT COUNT(*) FROM photo_collection_members")[0] == 0
    assert catalog.read_one("SELECT revision,member_count FROM photo_collections")[0:2] == (1, 0)


def test_photo_collection_rename_delete_identity_and_list_cursor(catalog):
    created = create_collection(catalog, "Travel", "create-a")["collection"]
    renamed = rename_collection(catalog, created["collection_id"], instance_token=created["instance_token"],
                                expected_revision=1, name="Summer")
    assert renamed["collection"]["revision"] == 2
    with pytest.raises(ApiError):
        rename_collection(catalog, created["collection_id"], instance_token="wrong",
                          expected_revision=2, name="Oops")
    delete_collection(catalog, created["collection_id"], instance_token=created["instance_token"],
                      expected_revision=2)
    assert catalog.read_one("SELECT COUNT(*) FROM assets")[0] == 3
    assert list_collections(catalog)["collections"] == []


def test_photo_collection_timeline_is_scope_bound_and_stale_refuses(catalog):
    collection = create_collection(catalog, "Travel", "create-a", asset_ids=[1, 3])["collection"]
    common = dict(kind="photo_collection", photo_collection_id=collection["collection_id"],
                  photo_collection_instance=collection["instance_token"],
                  photo_collection_revision=collection["revision"], time_basis="library", limit=1)
    page = timeline_page(catalog, **common)
    assert [row["asset_id"] for row in page["assets"]] == [3]
    assert page["has_more"] is True
    periods = timeline_periods(catalog, **{k: v for k, v in common.items() if k != "limit"})
    assert periods["scope"]["kind"] == "photo_collection"
    edit_members(catalog, collection["collection_id"], [2], action="add",
                 instance_token=collection["instance_token"], expected_revision=collection["revision"])
    with pytest.raises(ApiError):
        timeline_page(catalog, **common)


def test_photo_collection_capture_timeline_uses_time_and_member_indexes(catalog, monkeypatch):
    collection = create_collection(catalog, "Capture order", "capture-order", asset_ids=[1, 2, 3])["collection"]
    with catalog.write() as connection:
        connection.executemany(
            "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
            "VALUES(?,?,?,'MEDIUM')",
            [(1, 3000, "EXIF_ORIGINAL"), (2, 3000, "EXIF_DIGITIZED"),
             (3, 3000, "EXIF_ORIGINAL")],
        )
    monkeypatch.setattr("photo_search.api.timeline.PHOTO_COLLECTION_MEMBER_DRIVEN_MAX", 0)
    statements: list[str] = []
    catalog.connection.set_trace_callback(
        lambda sql: statements.append(sql) if
        "FROM asset_metadata AS m CROSS JOIN photo_collection_members AS pcm CROSS JOIN assets AS a" in sql
        else None
    )
    common = dict(kind="photo_collection", photo_collection_id=collection["collection_id"],
                  photo_collection_instance=collection["instance_token"],
                  photo_collection_revision=collection["revision"], time_basis="capture",
                  bucket="capture", limit=2)
    try:
        first = timeline_page(catalog, **common)
        second = timeline_page(catalog, **common, cursor=first["next_cursor"])
    finally:
        catalog.connection.set_trace_callback(None)
    assert [row["asset_id"] for row in first["assets"] + second["assets"]] == [3, 2, 1]
    assert len(statements) >= 4
    assert all("EXISTS (SELECT 1 FROM photo_collection_members pcm WHERE" not in sql for sql in statements)
    plans = [[row["detail"] for row in catalog.read_all("EXPLAIN QUERY PLAN " + sql)]
             for sql in statements]
    assert all(any("idx_asset_metadata_capture" in step for step in plan) for plan in plans)
    assert all(any("photo_collection_members" in step for step in plan) for plan in plans)
    assert not any("TEMP B-TREE FOR ORDER BY" in step for plan in plans for step in plan)


def test_photo_collection_capture_timeline_keeps_tiny_membership_bounded(catalog):
    collection = create_collection(catalog, "Tiny capture scope", "tiny-capture", asset_ids=[1, 2, 3])["collection"]
    with catalog.write() as connection:
        connection.executemany(
            "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
            "VALUES(?,?,'EXIF_ORIGINAL','MEDIUM')", [(1, 1000), (2, 3000), (3, 2000)],
        )
    statements: list[str] = []
    catalog.connection.set_trace_callback(
        lambda sql: statements.append(sql) if "FROM photo_collection_members AS pcm CROSS JOIN assets AS a" in sql
        else None
    )
    try:
        page = timeline_page(catalog, kind="photo_collection",
            photo_collection_id=collection["collection_id"],
            photo_collection_instance=collection["instance_token"],
            photo_collection_revision=collection["revision"], time_basis="capture",
            bucket="capture", limit=2)
    finally:
        catalog.connection.set_trace_callback(None)
    assert [row["asset_id"] for row in page["assets"]] == [2, 3]
    assert statements
    plan = [row["detail"] for row in catalog.read_all("EXPLAIN QUERY PLAN " + statements[0])]
    assert any("photo_collection_members" in step for step in plan)
    assert not any("idx_asset_metadata_capture" in step for step in plan)



def test_photo_collection_search_save_rechecks_place_revisions_inside_write(catalog):
    from photo_search.places import cn_facets

    current = cn_facets.revisions(catalog)
    expected = (current[1], current[2])
    made = create_collection(catalog, "Stable place scope", "place-scope-ok",
                             expected_catalog_filter_revision=current[0], expected_place_scope=expected)
    assert made["reused"] is False

    with catalog.write() as connection:
        connection.execute("UPDATE place_suggestion_revision SET revision=revision+1 WHERE revision_id=1")
    with pytest.raises(ApiError) as error:
        create_collection(catalog, "Stale place scope", "place-scope-stale",
                          expected_catalog_filter_revision=current[0], expected_place_scope=expected)
    assert error.value.code == "CATALOG_FILTER_REVISION_STALE"
    assert catalog.read_one("SELECT COUNT(*) FROM photo_collections WHERE name='Stale place scope'")[0] == 0


def test_photo_collection_member_batch_boundaries_and_5000_candidate_collection(catalog):
    with catalog.write() as connection:
        connection.executemany(
            "INSERT INTO assets(sha256,byte_size,created_at,state) VALUES(?,1,1700000000000,'ACTIVE')",
            [(hashlib.sha256(f"boundary-{index}".encode()).hexdigest(),) for index in range(5001)],
        )
    ids = [int(row[0]) for row in catalog.read_all("SELECT asset_id FROM assets ORDER BY asset_id")]
    made = create_collection(catalog, "Five thousand", "create-5000", asset_ids=ids[:5000])
    assert made["collection"]["member_count"] == 5000
    assert catalog.read_one(
        "SELECT COUNT(*) FROM photo_collection_members WHERE collection_id=?",
        (made["collection"]["collection_id"],),
    )[0] == 5000
    with pytest.raises(ApiError):
        create_collection(catalog, "Five thousand one", "create-5001", asset_ids=ids)
    assert catalog.read_one(
        "SELECT COUNT(*) FROM photo_collections WHERE name='Five thousand one'"
    )[0] == 0

    small = create_collection(catalog, "Five hundred batch", "create-500-batch")["collection"]
    changed = edit_members(catalog, small["collection_id"], ids[:500], action="add",
                           instance_token=small["instance_token"], expected_revision=1)
    assert changed["changed"] == 500
    before = tuple(catalog.read_one(
        "SELECT revision,member_count,next_position FROM photo_collections WHERE collection_id=?",
        (small["collection_id"],),
    ))
    with pytest.raises(ApiError):
        edit_members(catalog, small["collection_id"], ids[500:1001], action="add",
                     instance_token=small["instance_token"], expected_revision=2)
    assert tuple(catalog.read_one(
        "SELECT revision,member_count,next_position FROM photo_collections WHERE collection_id=?",
        (small["collection_id"],),
    )) == before


def test_photo_collection_cover_uses_membership_index_for_sparse_offline_collection(catalog):
    with catalog.write() as connection:
        connection.executemany(
            "INSERT INTO assets(sha256,byte_size,created_at,state) VALUES(?,1,1700000000000,'ACTIVE')",
            [(hashlib.sha256(f"offline-cover-{index}".encode()).hexdigest(),) for index in range(5000)],
        )
    ids = [int(row[0]) for row in catalog.read_all("SELECT asset_id FROM assets ORDER BY asset_id")]
    made = create_collection(catalog, "Sparse cover", "create-sparse-cover", asset_ids=ids[:5000])
    listed = list_collections(catalog, limit=1)
    assert listed["collections"][0]["cover_asset_id"] is None
    assert listed["collections"][0]["member_count"] == 5000

    plan = catalog.read_all(
        "EXPLAIN QUERY PLAN SELECT c.collection_id,a.asset_id FROM photo_collections c "
        "JOIN photo_collection_members m ON m.collection_id=c.collection_id "
        "AND m.position=(SELECT m2.position FROM photo_collection_members m2 "
        "JOIN assets a2 ON a2.asset_id=m2.asset_id AND a2.state='ACTIVE' "
        "WHERE m2.collection_id=c.collection_id "
        "AND EXISTS (SELECT 1 FROM file_locations l WHERE l.asset_id=a2.asset_id AND l.availability='PRESENT') "
        "ORDER BY m2.position LIMIT 1) JOIN assets a ON a.asset_id=m.asset_id "
        "WHERE c.collection_id IN (?)", (made["collection"]["collection_id"],),
    )
    details = " ".join(str(row["detail"]) for row in plan)
    assert "SEARCH m2 USING INDEX" in details
    assert "SCAN m2" not in details
    assert "SCAN assets" not in details


def test_photo_collection_write_lock_conflict_rolls_back_and_same_request_retries(catalog):
    from photo_search.catalog.errors import CatalogError
    from photo_search.catalog.sqlite_io import connect_rw

    holder = connect_rw(catalog.db_path)
    try:
        holder.execute("BEGIN IMMEDIATE")
        catalog.connection.execute("PRAGMA busy_timeout=25")
        with pytest.raises(CatalogError):
            create_collection(catalog, "Lock retry", "lock-retry")
        assert catalog.read_one("SELECT COUNT(*) FROM photo_collections WHERE name='Lock retry'")[0] == 0
        holder.execute("ROLLBACK")
    finally:
        holder.close()
    retried = create_collection(catalog, "Lock retry", "lock-retry")
    assert retried["reused"] is False
    assert create_collection(catalog, "Lock retry", "lock-retry")["reused"] is True


def test_search_append_write_lock_conflict_retries_atomically(catalog):
    from photo_search.catalog.errors import CatalogError
    from photo_search.catalog.sqlite_io import connect_rw

    collection = create_collection(catalog, "Append lock retry", "append-lock-target")["collection"]
    holder = connect_rw(catalog.db_path)
    try:
        holder.execute("BEGIN IMMEDIATE")
        catalog.connection.execute("PRAGMA busy_timeout=25")
        with pytest.raises(CatalogError):
            edit_members(
                catalog, collection["collection_id"], [1], action="add",
                instance_token=collection["instance_token"], expected_revision=1, max_batch=5000,
                idempotency=("append-lock-request", "session-hash", "payload-hash"),
            )
        assert catalog.read_one(
            "SELECT member_count FROM photo_collections WHERE collection_id=?",
            (collection["collection_id"],),
        )[0] == 0
        assert catalog.read_one(
            "SELECT COUNT(*) FROM photo_collection_search_appends WHERE request_id='append-lock-request'"
        )[0] == 0
        holder.execute("ROLLBACK")
    finally:
        holder.close()

    retried = edit_members(
        catalog, collection["collection_id"], [1], action="add",
        instance_token=collection["instance_token"], expected_revision=1, max_batch=5000,
        idempotency=("append-lock-request", "session-hash", "payload-hash"),
    )
    assert retried["changed"] == 1
    replayed = edit_members(
        catalog, collection["collection_id"], [1], action="add",
        instance_token=collection["instance_token"], expected_revision=1, max_batch=5000,
        idempotency=("append-lock-request", "session-hash", "payload-hash"),
    )
    assert replayed["reused"] is True
    assert replayed["changed"] == 1
    assert catalog.read_one(
        "SELECT COUNT(*) FROM photo_collection_members WHERE collection_id=?",
        (collection["collection_id"],),
    )[0] == 1


def test_collection_video_facts_are_bounded_and_revision_bound(catalog):
    from photo_search.photo_collections import assets_page
    from photo_search.taken_time import contract, effective_catalog

    class Cache:
        def artifact_path(self, **kwargs):
            return kwargs["sha256"]

        def is_published(self, _path):
            return False

    collection = create_collection(catalog, "Media", "media-facts", asset_ids=[1, 2, 3])["collection"]
    with catalog.write() as connection:
        effective_catalog.initialize_state(connection, offset_minutes=480)
        connection.execute("UPDATE effective_time_backfill SET complete=1")
        connection.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES(?,?)",
                           (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
        connection.execute("INSERT OR REPLACE INTO asset_effective_times VALUES(3,?,'FILE_MTIME')",
                           (contract.parse_bound("2019-05-01T13:02:10.000"),))
        digest = connection.execute("SELECT sha256 FROM assets WHERE asset_id=1").fetchone()[0]
        for asset_id, revision, duration in ((1, digest, 12500), (2, "f" * 64, 99000)):
            connection.execute(
                "INSERT INTO asset_video_metadata(asset_id,input_revision,probe_status,duration_ms,time_source,"
                "time_confidence,geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,"
                "processor_id,updated_at) VALUES(?,?,'READY',?,'FILE_MTIME','LOW','ABSENT','ABSENT',?, ?,1,'test',1)",
                (asset_id, revision, duration, "a" * 64, f"video-{asset_id}"),
            )
    statements = []
    catalog.connection.set_trace_callback(statements.append)
    try:
        first = assets_page(catalog, Cache(), collection["collection_id"], instance_token=collection["instance_token"], limit=1)
        second = assets_page(catalog, Cache(), collection["collection_id"], instance_token=collection["instance_token"], limit=2, cursor=first["next_cursor"])
    finally:
        catalog.connection.set_trace_callback(None)
    rows = first["assets"] + second["assets"]
    assert [row["asset_id"] for row in rows] == [1, 2, 3]
    assert (rows[0]["media_type"], rows[0]["duration_ms"]) == ("video", 12500)
    assert (rows[1]["media_type"], rows[1]["duration_ms"]) == ("photo", None)
    assert rows[2]["effective_time"]["value"] == "2019-05-01T13:02:10.000"
    assert rows[2]["effective_time"]["source"] == "FILE_MTIME"
    assert len([sql for sql in statements if "FROM asset_effective_times e WHERE e.asset_id IN" in sql]) == 2
    statements = [sql for sql in statements if "FROM photo_collection_members m " in sql]
    assert statements
    plan = [row["detail"] for row in catalog.read_all("EXPLAIN QUERY PLAN " + statements[0])]
    assert any("INTEGER PRIMARY KEY" in part and "v" in part for part in plan)
    assert not any("TEMP B-TREE FOR ORDER BY" in part for part in plan)
