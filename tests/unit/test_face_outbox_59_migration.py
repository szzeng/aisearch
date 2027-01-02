"""Schema 59 upgrade from an independently produced schema 58 catalog."""

import gzip
import shutil
from pathlib import Path

import pytest

from photo_search.catalog import schema
from photo_search.catalog.db import Catalog
from photo_search.catalog.errors import MIGRATION_FAILED, SCHEMA_TOO_NEW, CatalogError
from photo_search.catalog.migrate import inspect_database, migrate_database
from photo_search.catalog.sqlite_io import open_readonly
from photo_search.face.index import FaceIndexCoordinator

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "schema58_face_e1d4876e.db.gz"


def snapshot(path):
    conn = open_readonly(path)
    try:
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        return tuple(
            tuple(conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall())
            for table in (
                "faces",
                "face_assignment_controls",
                "face_index_outbox",
                "face_person_links",
                "persons",
            )
        )
    finally:
        conn.close()


def test_59_new_reopen(tmp_path):
    with Catalog.open(data_root=tmp_path) as catalog:
        assert catalog.schema_version == 59
    with Catalog.open(data_root=tmp_path) as catalog:
        assert catalog.schema_version == 59
        assert (
            catalog.read_one(
                "SELECT count(*) FROM sqlite_master WHERE type='index' AND name IN ('idx_face_outbox_revision','idx_face_outbox_unfinished_generation')"
            )[0]
            == 2
        )


def test_59_upgrade_rollback_backup_and_old_refusal(tmp_path, monkeypatch):
    root = tmp_path / "data"
    db = root / "catalog" / "catalog.db"
    db.parent.mkdir(parents=True)
    db.write_bytes(gzip.decompress(FIXTURE.read_bytes()))
    before = snapshot(db)
    assert before[1][0][1:3] == ("MANUAL_ASSIGNED", 3)
    assert before[3][0][2:4] == ("MANUAL", "CONFIRMED")
    assert before[3][0][6] == 4 and before[4][0][1] and before[4][0][5] == 1
    assert [(r[5], r[8]) for r in before[2]] == [(7, "PENDING"), (2, "CONFIRMED")]
    broken = tmp_path / "broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    with (broken / "0059_face_outbox_indexes.sql").open("a", encoding="utf-8") as stream:
        stream.write("\nSELECT injected_failure_after_0059;\n")
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as exc:
            migrate_database(db, data_root=root)
        assert exc.value.code == MIGRATION_FAILED
    assert inspect_database(db) == 58 and snapshot(db) == before
    result = migrate_database(db, data_root=root)
    assert result.applied == (59,) and result.backup_path is not None
    assert inspect_database(result.backup_path) == 58 and snapshot(result.backup_path) == before
    assert inspect_database(db) == 59 and snapshot(db) == before
    with Catalog.open(data_root=root) as catalog:
        assert catalog.schema_version == 59
    with monkeypatch.context() as patch:
        old = tmp_path / "old"
        old.mkdir()
        for path in schema.MIGRATIONS_DIR.glob("*.sql"):
            if int(path.name[:4]) <= 58:
                shutil.copyfile(path, old / path.name)
        patch.setattr(schema, "MIGRATIONS_DIR", old)
        patch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 58)
        with pytest.raises(CatalogError) as exc:
            migrate_database(db, data_root=root)
        assert exc.value.code == SCHEMA_TOO_NEW
    assert snapshot(db) == before
    with Catalog.open(data_root=root) as catalog:
        coordinator = FaceIndexCoordinator(catalog)
        assert coordinator.process_next(now_ms=10)
        assert (
            catalog.read_one("SELECT state FROM face_index_outbox WHERE projection_revision=7")[0]
            == "CONFIRMED"
        )
        assert catalog.read_one("SELECT confirmation_revision FROM face_index_entries")[0] == 7
    after = snapshot(db)
    assert after[1] == before[1] and after[3:] == before[3:]


def test_59_actual_query_plans_and_history_bound(tmp_path):
    with Catalog.open(data_root=tmp_path) as catalog:
        conn = catalog.connection
        insert = (
            "INSERT INTO face_index_outbox(event_id,event_type,face_id,space_id,generation_id,"
            "projection_revision,payload_json,payload_checksum,state,created_at,updated_at) "
            "VALUES(?, 'UPSERT_FACE', ?, 'space', ?, ?, '{}', printf('%064x', 0), ?, ?, 1)"
        )
        with catalog.write() as writer:
            writer.executemany(
                insert,
                (
                    (f"e{i}", f"f{i}", "other", 1, "PENDING" if i % 2 else "CONFIRMED", 0)
                    for i in range(20000)
                ),
            )
            writer.executemany(
                insert,
                [
                    ("late", "target", "gen", 7, "PENDING", 2),
                    ("early", "face-early", "prior", 1, "IN_FLIGHT", 1),
                    ("old", "target", "gen", 2, "CONFIRMED", 0),
                ],
            )
        pick = (
            "SELECT * FROM face_index_outbox WHERE state IN ('PENDING', 'IN_FLIGHT') "
            "AND generation_id IN ({marks}) AND NOT EXISTS (SELECT 1 FROM faces f "
            "JOIN asset_retention_barriers b ON b.asset_id=f.asset_id "
            "WHERE f.face_id=face_index_outbox.face_id) ORDER BY created_at, event_id LIMIT 1"
        )
        pending_index = "idx_face_outbox_unfinished_generation"
        queries = [
            (
                "SELECT COALESCE(MAX(projection_revision), 0) + 1 FROM face_index_outbox "
                "WHERE space_id = ? AND face_id = ? AND generation_id = ?",
                ("space", "target", "gen"),
                "idx_face_outbox_revision",
                8,
            ),
            (pick.format(marks="?"), ("gen",), pending_index, "late"),
            (pick.format(marks="?, ?"), ("gen", "prior"), pending_index, "early"),
        ]
        for sql, params, index, expected in queries:
            plan = " ".join(
                str(row[3]) for row in conn.execute("EXPLAIN QUERY PLAN " + sql, params)
            )
            assert index in plan, plan
            calls = [0]

            def tick():
                calls[0] += 1
                return 0

            conn.set_progress_handler(tick, 100)
            try:
                assert conn.execute(sql, params).fetchone()[0] == expected
            finally:
                conn.set_progress_handler(None, 0)
            assert calls[0] < 20, (index, calls[0])
