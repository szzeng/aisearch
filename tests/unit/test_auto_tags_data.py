from __future__ import annotations

import sqlite3

import pytest

from photo_search.catalog.db import Catalog
from photo_search.tags import (
    TagConflict,
    coverage_status,
    create_personal,
    decide,
    library_identity,
    list_tags,
    manual_decisions,
    members,
    tags_for_assets,
    update_personal,
)


@pytest.fixture
def db(tmp_path):
    with Catalog.open(
        tmp_path / "data" / "catalog" / "catalog.db", data_root=tmp_path / "data"
    ) as catalog:
        conn = catalog.connection
        conn.execute(
            "INSERT INTO source_roots(display_name,root_path,status) VALUES ('x','x','ONLINE')"
        )
        for i in range(1, 4):
            conn.execute(
                "INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES (?,?,1,1)",
                (i, str(i) * 64),
            )
            conn.execute(
                "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES (1,?,?,?,1,1,'PRESENT')",
                (f"{i}.jpg", str(i), i),
            )
        conn.commit()
        yield catalog


def test_seed_and_manual_operations(db):
    catalog = db
    db = catalog.connection
    identity = library_identity(db)
    assert db.execute("SELECT COUNT(*) FROM tags WHERE kind='SYSTEM'").fetchone()[0] == 66
    assert db.execute("SELECT COUNT(*) FROM tag_rule_packages").fetchone()[0] == 0
    catalog_tags = list_tags(db, identity)
    assert len({row["category"] for row in catalog_tags}) == 10
    assert len({row["system_key"] for row in catalog_tags}) == 66
    assert list_tags(db, identity, after=catalog_tags[0]["tag_id"], limit=1) == catalog_tags[1:2]
    tag = db.execute("SELECT tag_id FROM tags WHERE system_key='T099'").fetchone()[0]
    assert (
        decide(
            catalog,
            identity,
            request_id="a",
            tag_id=tag,
            asset_ids=[1, 2],
            action="INCLUDE",
            expected_version=0,
        )
        == 1
    )
    assert (
        decide(
            catalog,
            identity,
            request_id="a",
            tag_id=tag,
            asset_ids=[2, 1],
            action="INCLUDE",
            expected_version=0,
        )
        == 1
    )
    with pytest.raises(TagConflict):
        decide(
            catalog,
            identity,
            request_id="a",
            tag_id=tag,
            asset_ids=[1],
            action="INCLUDE",
            expected_version=0,
        )
    with pytest.raises(TagConflict):
        decide(
            catalog,
            identity,
            request_id="b",
            tag_id=tag,
            asset_ids=[1],
            action="EXCLUDE",
            expected_version=0,
        )
    assert members(db, identity, tag, limit=1) == [1]
    assert members(db, identity, tag, after=1) == [2]
    assert tags_for_assets(db, identity, [1, 2, 3]) == {1: [tag], 2: [tag], 3: []}
    assert (
        decide(
            catalog,
            identity,
            request_id="b",
            tag_id=tag,
            asset_ids=[2],
            action="EXCLUDE",
            expected_version=1,
        )
        == 2
    )
    assert members(db, identity, tag) == [1]
    assert (
        decide(
            catalog,
            identity,
            request_id="c",
            tag_id=tag,
            asset_ids=[1],
            action="RESTORE",
            expected_version=2,
        )
        == 3
    )
    assert members(db, identity, tag) == []
    assert coverage_status(db, identity, tag, [1, 2]) == {1: "MISSING", 2: "MISSING"}
    assert manual_decisions(db, identity, [1, 2]) == {1: {}, 2: {tag: "EXCLUDE"}}
    assert next(t for t in list_tags(db, identity) if t["tag_id"] == tag)["member_version"] == 3


def test_personal_identity_visibility_barriers_and_atomicity(db):
    catalog = db
    db = catalog.connection
    identity = library_identity(db)
    tag = create_personal(catalog, identity, "乐器", request_id="create")
    with pytest.raises(TagConflict):
        create_personal(catalog, identity, "乐器", request_id="create2")
    with pytest.raises(TagConflict):
        decide(
            catalog,
            "different",
            request_id="wrong",
            tag_id=tag,
            asset_ids=[1],
            action="INCLUDE",
            expected_version=0,
        )
    with pytest.raises(ValueError):
        decide(
            catalog,
            identity,
            request_id="wrong",
            tag_id=tag,
            asset_ids=[1],
            action="EXCLUDE",
            expected_version=0,
        )
    db.execute(
        "INSERT INTO asset_retention_barriers(asset_id,barrier_id,state,created_at_ms,updated_at_ms) VALUES (2,?,'ACTIVE',1,1)",
        ("a" * 32,),
    )
    db.commit()
    with pytest.raises(TagConflict):
        decide(
            catalog,
            identity,
            request_id="blocked",
            tag_id=tag,
            asset_ids=[1, 2],
            action="INCLUDE",
            expected_version=0,
        )
    assert members(db, identity, tag) == []
    decide(
        catalog,
        identity,
        request_id="ok",
        tag_id=tag,
        asset_ids=[1],
        action="INCLUDE",
        expected_version=0,
    )
    assert (
        update_personal(
            catalog, identity, tag, expected_version=1, request_id="disable", active=False
        )
        == 2
    )
    with pytest.raises(TagConflict):
        members(db, identity, tag)
    assert (
        db.execute(
            "SELECT count(*) FROM asset_tags WHERE tag_id=? AND source='USER'", (tag,)
        ).fetchone()[0]
        == 1
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM assets WHERE asset_id=1")
    db.rollback()


def test_machine_published_binding_and_human_override(db):
    catalog = db
    db = catalog.connection
    identity = library_identity(db)
    tag = db.execute("SELECT tag_id FROM tags WHERE system_key='T099'").fetchone()[0]
    db.execute("INSERT INTO tag_rule_packages VALUES ('p','v1',1)")
    db.execute("INSERT INTO tag_batches VALUES ('new','p','PUBLISHED','v1','space','gen','proc')")
    db.execute("INSERT INTO tag_batches VALUES ('old','p','PUBLISHED','v1','space','gen','proc')")
    db.execute("INSERT INTO tag_batches VALUES ('stage','p','STAGING','v1','space','gen','proc')")
    db.execute("INSERT INTO tag_rules VALUES (?,'p',1,'new',1)", (tag,))
    db.execute("INSERT INTO index_generations VALUES ('gen','space','proc',2,'READY',1,1,1)")
    db.execute(
        "INSERT INTO search_profiles VALUES ('profile','proc','space','gen','p','p','1','f',NULL,?, 'runtime',1)",
        ('{"revision":"1","method":"x","parameters":{}}',),
    )
    db.execute("UPDATE active_search_profile SET profile_id='profile' WHERE state_id=1")
    for i in (1, 2):
        db.execute(
            "INSERT INTO jobs(subject_type,subject_id,input_revision,task_type,processor_id,state,run_after,created_at,updated_at) VALUES ('asset',?,?,'embedding','proc','SUCCEEDED',1,1,1)",
            (str(i), str(i) * 64),
        )
        db.execute(
            "INSERT INTO artifacts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                f"a{i}",
                "proc",
                str(i) * 64,
                "embedding",
                "embedding.v1",
                "application/x-test",
                "a" * 64,
                1,
                f"a{i}",
                "space",
                2,
                i,
                "PUBLISHED",
                1,
                1,
            ),
        )
        db.execute(
            "INSERT INTO index_entries VALUES ('space',?,'gen',?,1,1,'CONFIRMED')", (i, f"a{i}")
        )
        db.execute(
            "INSERT INTO tag_coverage VALUES (?,'p','new',?,?,1,'COMPLETE',NULL)",
            (i, str(i) * 64, f"a{i}"),
        )
    db.execute("INSERT INTO asset_tags VALUES (1,?,'MACHINE','INCLUDE',0.8,'new')", (tag,))
    db.execute("INSERT INTO asset_tags VALUES (2,?,'MACHINE','INCLUDE',0.8,'old')", (tag,))
    db.execute("INSERT INTO asset_tags VALUES (3,?,'MACHINE','INCLUDE',0.8,'stage')", (tag,))
    db.commit()
    assert members(db, identity, tag) == [1]
    assert coverage_status(db, identity, tag, [1, 2, 3]) == {
        1: "COMPLETE",
        2: "COMPLETE",
        3: "MISSING",
    }
    assert tags_for_assets(db, identity, [1, 2, 3]) == {1: [tag], 2: [], 3: []}
    db.execute(
        "UPDATE artifacts SET artifact_revision='embedding.v1:poster' WHERE artifact_id='a1'"
    )
    assert coverage_status(db, identity, tag, [1]) == {1: "STALE"}
    assert members(db, identity, tag) == []
    db.execute("UPDATE artifacts SET artifact_revision='embedding.v1' WHERE artifact_id='a1'")
    db.commit()
    decide(
        catalog,
        identity,
        request_id="exclude",
        tag_id=tag,
        asset_ids=[1],
        action="EXCLUDE",
        expected_version=0,
    )
    assert members(db, identity, tag) == []
    with pytest.raises(sqlite3.IntegrityError, match="identity is immutable"):
        db.execute(
            "UPDATE asset_tags SET source='MACHINE',batch_id='old',decision='INCLUDE',score=0.5 "
            "WHERE asset_id=1 AND source='USER'"
        )
    db.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="identity is immutable"):
        db.execute("UPDATE asset_tags SET source='USER',batch_id=NULL,score=NULL WHERE asset_id=2")
    db.rollback()
    assert tags_for_assets(db, identity, [1]) == {1: []}
    decide(
        catalog,
        identity,
        request_id="restore",
        tag_id=tag,
        asset_ids=[1],
        action="RESTORE",
        expected_version=1,
    )
    assert members(db, identity, tag) == [1]
    db.execute("UPDATE index_entries SET state='STALE',confirmed_at=NULL WHERE asset_id=1")
    db.commit()
    assert members(db, identity, tag) == []
    assert coverage_status(db, identity, tag, [1])[1] == "STALE"
    db.execute("UPDATE tag_coverage SET status='FAILED',error='test' WHERE asset_id=2")
    db.execute(
        "INSERT INTO tag_coverage VALUES (3,'p','new',?,NULL,NULL,'MISSING',NULL)", ("3" * 64,)
    )
    db.commit()
    assert coverage_status(db, identity, tag, [1, 2, 3]) == {1: "STALE", 2: "FAILED", 3: "MISSING"}
    db.execute(
        "UPDATE tag_coverage SET artifact_id=NULL,confirmation_revision=NULL WHERE asset_id=2"
    )
    assert coverage_status(db, identity, tag, [2]) == {2: "FAILED"}
    db.execute("UPDATE active_search_profile SET profile_id=NULL WHERE state_id=1")
    assert coverage_status(db, identity, tag, [2, 3]) == {2: "STALE", 3: "STALE"}
    db.execute("UPDATE active_search_profile SET profile_id='profile' WHERE state_id=1")
    db.execute("UPDATE tag_rule_packages SET rule_version='v2' WHERE package_id='p'")
    db.commit()
    assert coverage_status(db, identity, tag, [1, 2]) == {1: "MISSING", 2: "MISSING"}
    assert members(db, identity, tag) == []
    personal = create_personal(catalog, identity, "personal", request_id="personal")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO asset_tags VALUES (1,?,'MACHINE','INCLUDE',0.9,'new')", (personal,))
    db.rollback()


def test_two_connections_cannot_apply_same_version(db):
    catalog = db
    conn = catalog.connection
    identity = library_identity(conn)
    tag = create_personal(catalog, identity, "双连接", request_id="new")
    with Catalog.open(catalog.db_path, data_root=catalog.data_root) as other:
        assert (
            decide(
                catalog,
                identity,
                request_id="first",
                tag_id=tag,
                asset_ids=[1],
                action="INCLUDE",
                expected_version=0,
            )
            == 1
        )
        with pytest.raises(TagConflict):
            decide(
                other,
                identity,
                request_id="second",
                tag_id=tag,
                asset_ids=[2],
                action="INCLUDE",
                expected_version=0,
            )
        assert members(other.connection, identity, tag) == [1]
        assert (
            decide(
                other,
                identity,
                request_id="first",
                tag_id=tag,
                asset_ids=[1],
                action="INCLUDE",
                expected_version=0,
            )
            == 1
        )


def test_replay_personal_and_media_visibility(db):
    catalog = db
    conn = catalog.connection
    identity = library_identity(conn)
    tag = create_personal(catalog, identity, "名字", request_id="create-personal")
    assert create_personal(catalog, identity, "名字", request_id="create-personal") == tag
    assert (
        update_personal(
            catalog, identity, tag, expected_version=0, request_id="rename", name="新名"
        )
        == 1
    )
    assert (
        update_personal(
            catalog, identity, tag, expected_version=0, request_id="rename", name="新名"
        )
        == 1
    )
    decide(
        catalog,
        identity,
        request_id="include",
        tag_id=tag,
        asset_ids=[1],
        action="INCLUDE",
        expected_version=1,
    )
    conn.execute("UPDATE file_locations SET relative_path='file.mov' WHERE asset_id=1")
    conn.commit()
    assert members(conn, identity, tag) == []
    with pytest.raises(TagConflict):
        decide(
            catalog,
            identity,
            request_id="bad",
            tag_id=tag,
            asset_ids=[1],
            action="RESTORE",
            expected_version=2,
        )


def test_visible_location_must_be_present_and_supported_on_the_same_path(db):
    conn = db.connection
    identity = library_identity(conn)
    tag = create_personal(db, identity, "沿途", request_id="create")
    decide(
        db,
        identity,
        request_id="add",
        tag_id=tag,
        asset_ids=[1],
        action="INCLUDE",
        expected_version=0,
    )
    with db.write() as tx:
        tx.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
        tx.execute(
            "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
            "VALUES(1,'alias.bin','alias.bin',1,1,1,'PRESENT')"
        )
    assert members(conn, identity, tag) == []
    assert tags_for_assets(conn, identity, [1]) == {1: []}
    with pytest.raises(TagConflict):
        decide(
            db,
            identity,
            request_id="bad",
            tag_id=tag,
            asset_ids=[1, 2],
            action="INCLUDE",
            expected_version=1,
        )
    with db.write() as tx:
        tx.execute(
            "UPDATE file_locations SET relative_path='renamed.jpg',path_key='renamed.jpg' WHERE path_key='alias.bin'"
        )
    assert members(conn, identity, tag) == [1]
    with db.write() as tx:
        tx.execute("UPDATE file_locations SET asset_id=3 WHERE path_key='renamed.jpg'")
    assert members(conn, identity, tag) == []
    assert tags_for_assets(conn, identity, [3]) == {3: []}
    with pytest.raises(ValueError):
        tags_for_assets(conn, identity, [1] * 101)


def test_empty_current_batch_does_not_walk_historical_hits(db):
    conn = db.connection
    identity = library_identity(conn)
    tag = list_tags(conn, identity)[0]["tag_id"]
    with db.write() as tx:
        tx.execute("INSERT INTO tag_rule_packages VALUES ('p','v1',1)")
        tx.execute("INSERT INTO tag_batches VALUES ('current','p','PUBLISHED','v1','s','g','proc')")
        tx.execute("INSERT INTO tag_rules VALUES (?,'p',1,'current',1)", (tag,))
        tx.executemany(
            "INSERT INTO tag_batches VALUES (?,'p','RETIRED','v1','s','g','proc')",
            [(str(i),) for i in range(2000)],
        )
        tx.execute(
            "INSERT INTO asset_tags SELECT 1,?,'MACHINE','INCLUDE',0.8,batch_id "
            "FROM tag_batches WHERE state='RETIRED'",
            (tag,),
        )
    # A scan of even one row per retired batch would exhaust this VM budget.
    conn.set_progress_handler(lambda: 1, 2000)
    try:
        assert members(conn, identity, tag, limit=1) == []
        assert tags_for_assets(conn, identity, [1, 2]) == {1: [], 2: []}
        assert manual_decisions(conn, identity, [1]) == {1: {}}
    finally:
        conn.set_progress_handler(None, 0)


def test_simultaneous_writers_serialize_and_conflict(db):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    catalog = db
    identity = library_identity(catalog.connection)
    tag = create_personal(catalog, identity, "并发", request_id="new-concurrent")
    barrier = Barrier(2)

    def run(asset_id):
        with Catalog.open(catalog.db_path, data_root=catalog.data_root) as separate:
            barrier.wait(timeout=10)
            try:
                return decide(
                    separate,
                    identity,
                    request_id=f"write-{asset_id}",
                    tag_id=tag,
                    asset_ids=[asset_id],
                    action="INCLUDE",
                    expected_version=0,
                )
            except TagConflict:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(run, [1, 2]))
    assert sorted(map(str, result)) == ["1", "conflict"]
    assert len(members(catalog.connection, identity, tag)) == 1
