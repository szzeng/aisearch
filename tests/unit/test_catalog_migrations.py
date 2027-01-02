"""P1-01: version discovery, atomic migration, backup and WAL (ADR-0002 §7)."""

from __future__ import annotations

import hashlib
import inspect
import shutil
import sqlite3
import uuid
from pathlib import Path

import pytest

from photo_search.catalog import schema
from photo_search.catalog.db import Catalog
from photo_search.catalog.errors import (
    DISK_SPACE_INSUFFICIENT,
    MIGRATION_FAILED,
    SCHEMA_INCONSISTENT,
    SCHEMA_TOO_NEW,
    CatalogError,
)
from photo_search.catalog.migrate import catalog_info, inspect_database, migrate_database
from photo_search.catalog.sqlite_io import connect_rw, open_readonly
from photo_search.ingestion.service import CatalogService

CORE_TABLES = {
    "tags", "asset_tags", "tag_library_identity", "tag_rules", "tag_rule_packages",
    "tag_batches", "tag_coverage", "tag_requests",
    "tag_runs", "tag_run_rules", "tag_text_cache",
    "tag_incremental_state", "tag_incremental_queue", "tag_ocr_evidence",
    "active_geo_dataset",
    "active_search_profile",
    "assets",
    "asset_geo_facts",
    "asset_geo_baidu_coordinates",
    "baidu_coordinate_revision",
    # P4-00B: the derived taken-time fact of every already-processed asset (ADR-0011 §2), plus
    # the library-level ``taken_time_rules_version`` key inside ``metadata``.
    "asset_effective_times",
    "effective_time_backfill",
    "effective_time_pending_locations",
    "asset_metadata",
    "asset_video_metadata",
    "asset_live_photo_pairs",
    "asset_favorites",
    "asset_retention_source_evidence",
    "asset_retention_state",
    "asset_retention_barriers",
    "library_retention_settings",
    "library_retention_runs",
    "library_retention_run_items",
    "library_retention_run_candidates",
    "retention_place_cleanup_guard",
    "place_retention_receipts",
    "cr2_job_recoveries",
    # P3-01: the current OCR document of every asset and its per-region metadata.
    "asset_ocr_regions",
    "asset_ocr_text",
    "asset_place_assignment_history",
    "asset_place_assignments",
    "asset_place_exclusions",
    "artifacts",
    "catalog_filter_revision",
    "catalog_filter_revision_events",
    # P4-PLACE-UNIFIED-A (0021): package-proven GeoNames references and the
    # FK carrier bridge for OSM administrative identities.
    "cn_admin_place_refs",
    "geo_dataset_place_refs",
    # P3-02: the face layer. ``faces``/``face_embeddings`` carry the current detection facts
    # and the canonical vectors, ``persons``/``face_person_links`` the unnamed groups with
    # their automatic links and suggestions, and the ``face_index_*``/``face_candidates``
    # family is the independent face candidate index (its own generations, never the
    # asset-keyed image index).
    "face_association_queue",
    "face_candidates",
    # P4-DETAIL source-coordinate and batch artifacts (0019/0020).
    "face_detail_association_queue",
    "face_detail_auto_assets",
    "face_detail_batch_assets",
    "face_detail_batches",
    "face_detail_coordinate_frames",
    "face_embeddings",
    "face_index_entries",
    "face_index_generations",
    "face_index_outbox",
    "face_person_links",
    # P3-08B: the reviewable old/new face mapping of one asset (ADR-0010). The group row is
    # the review unit keyed by the surviving old face, the mapping row one stable candidate
    # pair; both are additive to the frozen 0010/0011 tables.
    "face_redetection_groups",
    "face_redetection_mappings",
    "faces",
    # P4-PERSON-INBOX-HIDE-A: visibility is independent for each detected face.
    "face_inbox_hidden",
    "file_locations",
    "file_location_creation_times",
    # P4-PLACE-MAP-A materialized membership revision (0017).
    "map_member_revision",
    # P4-PLACE-CN validated admin identities, package rows, and source links (0018).
    "cn_admin_ids",
    "cn_admin_resolutions",
    "cn_base_china_places",
    "cn_dataset_regions",
    "cn_legacy_links",
    "cn_update_runs",
    "geo_dataset_files",
    "geo_datasets",
    "jobs",
    "index_entries",
    "index_generations",
    "index_outbox",
    "metadata",
    # P3-03: the person-knowledge layer. ``person_operations``/``person_operation_items`` are
    # the append-only operation log with its bounded before/after bundles, ``person_aliases``
    # the search aliases of a named person, and ``face_assignment_controls``/
    # ``face_exclusions`` the human locks and denials P3-02 already reads.
    # P3-04B (0012) adds no table at all: it rebuilds ``person_operations`` and
    # ``person_operation_items`` in place to widen their closed CHECK vocabulary, so this set
    # is deliberately unchanged by that migration.
    "face_assignment_controls",
    "face_exclusions",
    "person_aliases",
    "person_hidden",
    # P4-PERSON-COLLECTION-A: stable person anchors and collection metadata.
    "person_collections",
    "person_collection_members",
    "person_collection_face_members",
    # P4-PHOTO-COLLECTION-A (0036): ordinary photo collection directory and static membership.
    "photo_event_tracking",
    "photo_event_decision_revision",
    "photo_event_decision_day_revision",
    "photo_event_day_revision",
    "photo_collections",
    "photo_collection_members",
    "photo_collection_search_appends",
    # P4-PHOTO-SMART-COLLECTION-A (0037): durable rules, user exclusions,
    # bounded published candidates, idempotency receipts, and publication revisions.
    "photo_smart_collections",
    "photo_smart_exclusions",
    "photo_smart_cache_state",
    "photo_smart_cache_entries",
    "photo_smart_rule_replacements",
    "photo_smart_vector_publish_revisions",
    "person_operation_items",
    "person_operations",
    "person_operation_retention",
    "place_aliases",
    "place_external_refs",
    "place_operation_items",
    "place_operations",
    "place_resolution_candidates",
    "place_resolutions",
    "place_suggestion_revision",
    "places",
    "persons",
    "runtime_capabilities",
    "runtime_qualification_evidence",
    "retention_source_anomalies",
    "scan_runs",
    "scheduler_state",
    "source_roots",
    # P2-04: the derived search layer. ``search_documents_fts`` is an FTS5 virtual table
    # and the ``_data``/``_idx``/``_docsize``/``_config`` rows are the shadow tables SQLite
    # creates for it; they are part of the frozen schema, which is why they are listed.
    "search_documents",
    "search_documents_fts",
    "search_documents_fts_config",
    "search_documents_fts_data",
    "search_documents_fts_docsize",
    "search_documents_fts_idx",
    "search_projection_queue",
    # P2-06A: the immutable search profile and its single active pointer.
    "search_profiles",
    # P2-06B: the append-only explicit-relevance feedback log.
    "search_feedback",
}

#: This build's supported version, and the next one a synthetic migration may use.
SUPPORTED = int(schema.SUPPORTED_SCHEMA_VERSION)
NEXT_VERSION = SUPPORTED + 1


def _data_root(tmp_path: Path) -> Path:
    return tmp_path / "PhotoSearchData"


def _db_path(tmp_path: Path) -> Path:
    return _data_root(tmp_path) / "catalog" / "catalog.db"


def _file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _create_historical_catalog(path: Path, version: int) -> None:
    """Build the actual migration prefix, without future objects in an old fixture."""
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        for number, script in schema.migration_files():
            if number > version:
                break
            connection.executescript(script.read_text(encoding="utf-8"))
        connection.execute(
            "INSERT INTO metadata(key,value) VALUES(?,?)",
            (schema.SCHEMA_VERSION_KEY, str(version)),
        )
        connection.commit()
        schema.verify_schema(connection, version)
    finally:
        connection.close()


def _migration_directory_through(tmp_path: Path, version: int) -> Path:
    directory = tmp_path / f"migrations-through-{version}-{uuid.uuid4().hex}"
    source = Path(__file__).resolve().parents[2] / "src/photo_search/catalog/migrations"
    shutil.copytree(source, directory)
    for migration in directory.glob("[0-9][0-9][0-9][0-9]_*.sql"):
        if int(migration.name[:4]) > version:
            migration.unlink()
    return directory


def test_0055_tags_upgrade_rollback_and_reopen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = _db_path(tmp_path)
    root = _data_root(tmp_path)
    old = _migration_directory_through(tmp_path, 54)
    # Freeze the pre-change SQL from f79708cf, independent of the new migration.
    digest = hashlib.sha256()
    for path in sorted(old.glob("*.sql")):
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    assert digest.hexdigest() == "f2e4c303c0b79f0adf8a90788676054aeaf9ef276fc194fc2acb1b0bd9f99c90"
    with monkeypatch.context() as previous:
        previous.setattr(schema, "MIGRATIONS_DIR", old)
        previous.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 54)
        assert migrate_database(db, data_root=root).schema_version == 54
    conn = connect_rw(db)
    conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(73,?,1,1)", ("a" * 64,))
    conn.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(73,123)")
    conn.execute("INSERT INTO persons(name,name_key,created_at,updated_at) VALUES('A','a',1,1)")
    conn.close()

    broken = tmp_path / "failed-55"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    with (broken / "0055_auto_tags.sql").open("a", encoding="utf-8") as script:
        script.write("\nSELECT injected_failure;\n")
    with monkeypatch.context() as failure:
        failure.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as error:
            migrate_database(db, data_root=root)
        assert error.value.code == MIGRATION_FAILED

    def verify_old(path: Path) -> None:
        assert inspect_database(path) == 54
        conn = open_readonly(path)
        try:
            schema.verify_schema(conn, 54)
            assert "tags" not in schema.business_tables(conn)
            assert conn.execute("SELECT added_at_ms FROM asset_favorites WHERE asset_id=73").fetchone()[0] == 123
            assert conn.execute("SELECT name FROM persons").fetchone()[0] == "A"
        finally:
            conn.close()

    verify_old(db)
    result = migrate_database(db, data_root=root)
    assert result.applied == tuple(range(55, SUPPORTED + 1))
    assert result.backup_path is not None
    verify_old(result.backup_path)
    with Catalog.open(data_root=root) as catalog:
        assert catalog.read_one("SELECT COUNT(*) FROM tags WHERE kind='SYSTEM'")[0] == 66
        assert catalog.read_one("SELECT COUNT(*) FROM tag_rules")[0] == 0
        assert catalog.read_one("SELECT COUNT(*) FROM asset_tags")[0] == 0
        assert catalog.read_one("SELECT added_at_ms FROM asset_favorites WHERE asset_id=73")[0] == 123
        assert catalog.read_one("SELECT name FROM persons")[0] == "A"
        assert not catalog.read_all("PRAGMA foreign_key_check")
    with monkeypatch.context() as previous:
        previous.setattr(schema, "MIGRATIONS_DIR", old)
        previous.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 54)
        with pytest.raises(CatalogError) as error:
            migrate_database(db, data_root=root)
        assert error.value.code == SCHEMA_TOO_NEW
    assert inspect_database(db) == SUPPORTED


def test_0056_run_state_upgrade_preserves_published_tags_and_rollback(tmp_path, monkeypatch):
    path, root = _db_path(tmp_path), _data_root(tmp_path)
    old = _migration_directory_through(tmp_path, 55)
    digest = hashlib.sha256()
    for script in sorted(old.glob("*.sql")):
        digest.update(script.read_bytes().replace(b"\r\n", b"\n"))
    # ff47b575, including the pre-staging insertion guard.
    assert digest.hexdigest() == "6918fd7de392331d20a6c1bec090e979fe3cfeca1ea54aaa23d379c7cb75a585"
    with monkeypatch.context() as previous:
        previous.setattr(schema, "MIGRATIONS_DIR", old)
        previous.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 55)
        assert migrate_database(path, data_root=root).schema_version == 55
    db = connect_rw(path)
    db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES (1,?,1,1)", ("a"*64,))
    db.execute("INSERT INTO tag_rule_packages VALUES ('p','v1',1)")
    db.execute("INSERT INTO tag_batches VALUES ('b','p','PUBLISHED','v1','s','g','proc')")
    db.execute("INSERT INTO tag_rules VALUES(1,'p',1,'b',1)")
    db.execute("INSERT INTO asset_tags VALUES(1,1,'USER','EXCLUDE',NULL,NULL)")
    db.execute("INSERT INTO asset_tags VALUES(1,1,'MACHINE','INCLUDE',0.9,'b')")
    identity = db.execute("SELECT identity FROM tag_library_identity").fetchone()[0]
    db.close()

    def verify(target, version):
        conn = open_readonly(target)
        try:
            schema.verify_schema(conn, version)
            assert inspect_database(target) == version
            assert conn.execute("SELECT identity FROM tag_library_identity").fetchone()[0] == identity
            assert [tuple(r) for r in conn.execute(
                "SELECT source,decision,batch_id FROM asset_tags ORDER BY source"
            )] == [("MACHINE", "INCLUDE", "b"), ("USER", "EXCLUDE", None)]
            assert conn.execute("SELECT published_batch_id FROM tag_rules").fetchone()[0] == "b"
            if version >= 56:
                assert conn.execute("SELECT COUNT(*) FROM tag_runs").fetchone()[0] == 0
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        finally:
            conn.close()

    broken = tmp_path / "failed-56"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    with (broken / "0056_tag_runs.sql").open("a", encoding="utf-8") as script:
        script.write("\nSELECT fail_after_guard_replacement;\n")
    with monkeypatch.context() as failure:
        failure.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as error:
            migrate_database(path, data_root=root)
        assert error.value.code == MIGRATION_FAILED
    verify(path, 55)
    result = migrate_database(path, data_root=root)
    assert result.applied == tuple(range(56, SUPPORTED + 1))
    assert result.backup_path is not None
    verify(result.backup_path, 55)
    verify(path, SUPPORTED)
    with monkeypatch.context() as previous:
        previous.setattr(schema, "MIGRATIONS_DIR", old)
        previous.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 55)
        with pytest.raises(CatalogError) as error:
            migrate_database(path, data_root=root)
        assert error.value.code == SCHEMA_TOO_NEW


def test_0057_upgrade_keeps_manual_decisions_and_paused_run_and_rolls_back(tmp_path, monkeypatch):
    path, root = _db_path(tmp_path), _data_root(tmp_path)
    old = _migration_directory_through(tmp_path, 56)
    digest = hashlib.sha256()
    for script in sorted(old.glob("*.sql")):
        digest.update(script.read_bytes().replace(b"\r\n", b"\n"))
    # Frozen 66b74c80 migration chain.
    assert digest.hexdigest() == "9c7e61cc210014429541a20205a994b9c2d56c8e9b3d71b7f0f20526921e0e59"
    with monkeypatch.context() as previous:
        previous.setattr(schema, "MIGRATIONS_DIR", old)
        previous.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 56)
        assert migrate_database(path, data_root=root).schema_version == 56
    db = connect_rw(path)
    try:
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES (1,?,1,1)", ("a"*64,))
        db.execute("INSERT INTO asset_tags VALUES(1,1,'USER','EXCLUDE',NULL,NULL)")
        db.execute("INSERT INTO tag_rule_packages VALUES ('p','v1',0)")
        db.execute("INSERT INTO tag_batches VALUES ('p','p','STAGING','v1','s','g','proc')")
        db.execute("INSERT INTO tag_runs(batch_id,library_id,dimension,state,phase,upper_id,cursor_id) "
                   "SELECT 'p',identity,512,'PAUSED','SCAN',1,1 FROM tag_library_identity")
    finally:
        db.close()

    def verify(target, version):
        conn = open_readonly(target)
        try:
            schema.verify_schema(conn, version)
            assert inspect_database(target) == version
            assert conn.execute("SELECT decision FROM asset_tags").fetchone()[0] == "EXCLUDE"
            assert tuple(conn.execute("SELECT state,cursor_id FROM tag_runs").fetchone()) == ("PAUSED", 1)
            if version >= 57:
                assert tuple(conn.execute("SELECT enabled,paused,reconcile_cursor FROM tag_incremental_state")
                             .fetchone()) == (0, 0, None)
                for table in ("tag_incremental_queue", "tag_ocr_evidence"):
                    assert not conn.execute(f"SELECT 1 FROM {table}").fetchone()
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        finally:
            conn.close()

    broken = tmp_path / "failed-57"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    with (broken / "0057_tag_incremental.sql").open("a", encoding="utf-8") as script:
        script.write("\nSELECT fail_after_queue_triggers;\n")
    with monkeypatch.context() as failure:
        failure.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as error:
            migrate_database(path, data_root=root)
        assert error.value.code == MIGRATION_FAILED
    verify(path, 56)
    result = migrate_database(path, data_root=root)
    assert result.applied == tuple(range(57, SUPPORTED + 1))
    assert result.backup_path is not None
    verify(result.backup_path, 56)
    verify(path, SUPPORTED)
    with monkeypatch.context() as previous:
        previous.setattr(schema, "MIGRATIONS_DIR", old)
        previous.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 56)
        with pytest.raises(CatalogError) as error:
            migrate_database(path, data_root=root)
        assert error.value.code == SCHEMA_TOO_NEW


class _Usage:
    def __init__(self, free: int) -> None:
        self.total = 10**12
        self.used = 0
        self.free = free


def test_fresh_database_migrates_to_the_supported_version(tmp_path: Path) -> None:
    db_path = _db_path(tmp_path)

    result = migrate_database(db_path, data_root=_data_root(tmp_path))

    assert result.previous_version == 0
    assert result.schema_version == schema.SUPPORTED_SCHEMA_VERSION
    assert result.applied == tuple(range(1, SUPPORTED + 1))
    assert result.backup_path is None
    assert inspect_database(db_path) == SUPPORTED
    connection = open_readonly(db_path)
    try:
        assert set(schema.business_tables(connection)) == CORE_TABLES
        barrier_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(asset_retention_barriers)")
        }
        assert {"media_sha256", "face_crop_keys_json", "media_cleaned_at_ms"} <= barrier_columns
        schema.verify_schema(connection, SUPPORTED)
    finally:
        connection.close()
    writable = connect_rw(db_path)
    try:
        assert str(writable.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        assert str(writable.execute("PRAGMA journal_mode = WAL").fetchone()[0]).lower() == "wal"
    finally:
        writable.close()
    assert sorted(path.name for path in db_path.parent.iterdir()) == ["catalog.db"]


def test_repeated_migration_is_idempotent(tmp_path: Path) -> None:
    db_path = _db_path(tmp_path)
    migrate_database(db_path, data_root=_data_root(tmp_path))
    before = _file_digest(db_path)

    second = migrate_database(db_path, data_root=_data_root(tmp_path))

    assert second.previous_version == SUPPORTED
    assert second.applied == ()
    assert second.backup_path is None
    assert _file_digest(db_path) == before


def test_face_inbox_ignore_state_migration_preserves_legacy_rows_as_temporary() -> None:
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE TABLE face_inbox_hidden(face_id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO face_inbox_hidden(face_id) VALUES ('legacy-face')")
        connection.executescript(
            (schema.MIGRATIONS_DIR / "0031_face_inbox_ignore_state.sql").read_text(encoding="utf-8")
        )
        row = connection.execute(
            "SELECT face_id, ignore_state FROM face_inbox_hidden"
        ).fetchone()
        assert row == ("legacy-face", "TEMPORARY")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE face_inbox_hidden SET ignore_state='INVALID' WHERE face_id='legacy-face'"
            )
    finally:
        connection.close()


def test_schema_31_upgrade_adds_empty_face_members_without_changing_existing_facts(tmp_path: Path, monkeypatch) -> None:
    source_migrations = schema.MIGRATIONS_DIR
    old_migrations = tmp_path / "migrations-v31"
    old_migrations.mkdir()
    for migration in source_migrations.glob("[0-9][0-9][0-9][0-9]_*.sql"):
        if int(migration.name[:4]) <= 31:
            shutil.copy2(migration, old_migrations / migration.name)
    db_path = _db_path(tmp_path)
    with monkeypatch.context() as old:
        old.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 31)
        old.setattr(schema, "MIGRATIONS_DIR", old_migrations)
        migrate_database(db_path, data_root=_data_root(tmp_path))
        connection = connect_rw(db_path)
        try:
            person = int(connection.execute(
                "INSERT INTO persons(name,name_key,avatar_face_id,merged_into,revision,created_at,updated_at) "
                "VALUES ('保留人物','保留人物',NULL,NULL,1,1,1)"
            ).lastrowid)
            collection = int(connection.execute(
                "INSERT INTO person_collections(name,name_key,revision,created_at,updated_at,instance_token) "
                "VALUES ('既有合集','nfc1:既有合集',7,10,20,?)",
                ("a" * 32,),
            ).lastrowid)
            connection.execute(
                "INSERT INTO person_collection_members(collection_id,person_id) VALUES (?,?)", (collection, person)
            )
            connection.execute("INSERT INTO person_hidden(person_id,ignore_state) VALUES (?,'EXCLUDED')", (person,))
            connection.commit()
            person_rows = [tuple(row) for row in connection.execute("SELECT * FROM persons")]
            person_members = [tuple(row) for row in connection.execute("SELECT * FROM person_collection_members")]
            person_hidden = [tuple(row) for row in connection.execute("SELECT * FROM person_hidden")]
        finally:
            connection.close()

    with monkeypatch.context() as current:
        current.setattr(schema, "SUPPORTED_SCHEMA_VERSION", SUPPORTED)
        current.setattr(schema, "MIGRATIONS_DIR", source_migrations)
        broken_migrations = tmp_path / "migrations-v32-broken"
        shutil.copytree(source_migrations, broken_migrations)
        face_migration = broken_migrations / "0032_person_collection_face_members.sql"
        face_migration.write_text(face_migration.read_text(encoding="utf-8") + "\nSELECT missing_fault_column;\n", encoding="utf-8")
        current.setattr(schema, "MIGRATIONS_DIR", broken_migrations)
        with pytest.raises(CatalogError) as failed:
            migrate_database(db_path, data_root=_data_root(tmp_path))
        assert failed.value.code == MIGRATION_FAILED
        assert inspect_database(db_path) == 31
        after_rollback = open_readonly(db_path)
        try:
            assert after_rollback.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='person_collection_face_members'"
            ).fetchone() is None
        finally:
            after_rollback.close()

        current.setattr(schema, "MIGRATIONS_DIR", source_migrations)
        result = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert result.previous_version == 31
    assert result.applied == tuple(range(32, SUPPORTED + 1))
    assert result.backup_path is not None
    repeated = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert repeated.schema_version == SUPPORTED
    assert repeated.applied == ()
    connection = open_readonly(db_path)
    try:
        schema.verify_schema(connection, SUPPORTED)
        assert [tuple(row) for row in connection.execute("SELECT * FROM persons")] == person_rows
        assert [tuple(row) for row in connection.execute("SELECT * FROM person_collection_members")] == person_members
        assert [tuple(row) for row in connection.execute("SELECT * FROM person_hidden")] == person_hidden
        assert connection.execute("SELECT COUNT(*) FROM person_collection_face_members").fetchone()[0] == 0
        foreign_keys = [tuple(row) for row in connection.execute("PRAGMA foreign_key_list(person_collection_face_members)")]
        assert len(foreign_keys) == 1
        assert foreign_keys[0][2] == "person_collections"
        assert list(connection.execute("PRAGMA foreign_key_check")) == []
    finally:
        connection.close()
    restore_root = tmp_path / "isolated-restore"
    restore_root.mkdir()
    restored_path = restore_root / "catalog.sqlite3"
    shutil.copy2(result.backup_path, restored_path)
    restored = open_readonly(restored_path)
    try:
        assert schema.read_schema_version(restored) == 31
        assert [tuple(row) for row in restored.execute("SELECT * FROM persons")] == person_rows
        assert [tuple(row) for row in restored.execute("SELECT * FROM person_collection_members")] == person_members
        assert [tuple(row) for row in restored.execute("SELECT * FROM person_hidden")] == person_hidden
        assert "person_collection_face_members" not in schema.business_tables(restored)
    finally:
        restored.close()


def test_schema_21_people_remain_visible_after_visibility_migration(tmp_path: Path) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 21)
    connection = connect_rw(db_path)
    try:
        connection.execute(
            "INSERT INTO persons(name, name_key, avatar_face_id, merged_into, revision, "
            "created_at, updated_at) VALUES (NULL, NULL, NULL, NULL, 1, 1, 1)"
        )
        connection.commit()
    finally:
        connection.close()

    result = migrate_database(db_path, data_root=_data_root(tmp_path))

    assert result.previous_version == 21
    assert result.schema_version == SUPPORTED
    assert result.applied == tuple(range(22, SUPPORTED + 1))
    connection = open_readonly(db_path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM persons").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM person_hidden").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM person_collections").fetchone()[0] == 0
        schema.verify_schema(connection, SUPPORTED)
    finally:
        connection.close()


def test_schema_24_upgrade_protects_stale_instance_when_deleted_id_is_reused(tmp_path: Path) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 24)
    connection = connect_rw(db_path)
    try:
        person_id = int(connection.execute(
            "INSERT INTO persons(name, name_key, avatar_face_id, merged_into, revision, "
            "created_at, updated_at) VALUES (NULL, NULL, NULL, NULL, 1, 1, 1)"
        ).lastrowid)
        collection_id = 41
        connection.execute(
            "INSERT INTO person_collections(collection_id, name, name_key, revision, created_at, updated_at) "
            "VALUES (?, '保留合集', 'nfc1:保留合集', 7, 10, 20)", (collection_id,)
        )
        deleted_id = collection_id + 1
        connection.execute(
            "INSERT INTO person_collections(collection_id, name, name_key, revision, created_at, updated_at) "
            "VALUES (?, '升级前已删除', 'nfc1:升级前已删除', 1, 10, 10)", (deleted_id,)
        )
        connection.execute("DELETE FROM person_collections WHERE collection_id = ?", (deleted_id,))
        connection.execute(
            "INSERT INTO person_collection_members(collection_id, person_id) VALUES (?, ?)",
            (collection_id, person_id),
        )
        connection.commit()
    finally:
        connection.close()

    result = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert result.previous_version == 24
    assert result.schema_version == SUPPORTED
    assert result.applied == tuple(range(25, SUPPORTED + 1))
    assert result.backup_path is not None
    backup = open_readonly(result.backup_path)
    try:
        schema.verify_schema(backup, 24)
        assert backup.execute(
            "SELECT person_id FROM person_collection_members WHERE collection_id = ?",
            (collection_id,),
        ).fetchone()["person_id"] == person_id
    finally:
        backup.close()

    catalog = Catalog.open(db_path, data_root=_data_root(tmp_path))
    try:
        assert catalog.schema_version == SUPPORTED
        row = catalog.read_one(
            "SELECT name, revision, created_at, updated_at FROM person_collections WHERE collection_id = ?",
            (collection_id,),
        )
        assert tuple(row) == ("保留合集", 7, 10, 20)
        assert catalog.read_one(
            "SELECT person_id FROM person_collection_members WHERE collection_id = ?",
            (collection_id,),
        )["person_id"] == person_id
        from photo_search.persons import collections

        collection_token = str(catalog.read_one(
            "SELECT instance_token FROM person_collections WHERE collection_id = ?", (collection_id,)
        )["instance_token"])
        collections.delete_collection(catalog, collection_id, instance_token=collection_token)
        replacement_record = collections.create_collection(catalog, "迁移后新合集")["collection"]
        replacement = replacement_record["collection_id"]
        # AUTOINCREMENT cannot recover a v24 deleted high-water ID. The durable instance
        # token protects stale operations and cursors even when that integer is reused.
        assert replacement == deleted_id
        assert len(replacement_record["instance_token"]) == 32
        from photo_search.api.errors import ApiError
        from photo_search.persons.collections import _encode, people_page
        from photo_search.places.revision import read_filter_revision

        stale_v24_cursor = _encode(
            "pcp1", [deleted_id, 1, read_filter_revision(catalog.connection)], 1
        )
        with pytest.raises(ApiError) as stale_cursor_error:
            people_page(
                catalog, replacement, instance_token=replacement_record["instance_token"],
                cursor=stale_v24_cursor,
            )
        assert stale_cursor_error.value.status == 409
        with pytest.raises(ApiError) as stale_instance_error:
            collections.delete_collection(catalog, replacement, instance_token="")
        assert stale_instance_error.value.status == 404
        assert catalog.read_one(
            "SELECT collection_id FROM person_collections WHERE collection_id = ?", (replacement,)
        ) is not None
        schema.verify_schema(catalog.connection, SUPPORTED)
        assert catalog.connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        catalog.close()


def test_versioned_database_with_missing_core_object_is_inconsistent(tmp_path: Path) -> None:
    db_path = _db_path(tmp_path)
    migrate_database(db_path, data_root=_data_root(tmp_path))
    connection = connect_rw(db_path)
    connection.execute("DROP INDEX idx_file_locations_asset")
    connection.close()

    with pytest.raises(CatalogError) as error:
        inspect_database(db_path)

    assert error.value.code == SCHEMA_INCONSISTENT
    assert "idx_file_locations_asset" in error.value.details["missing_objects"][0]


def test_tables_without_a_usable_version_are_inconsistent(tmp_path: Path) -> None:
    db_path = _db_path(tmp_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.execute("CREATE TABLE legacy_photos (photo_id INTEGER PRIMARY KEY)")
    connection.commit()
    connection.close()

    with pytest.raises(CatalogError) as error:
        inspect_database(db_path)

    assert error.value.code == SCHEMA_INCONSISTENT
    with pytest.raises(CatalogError) as open_error:
        migrate_database(db_path, data_root=_data_root(tmp_path))
    assert open_error.value.code == SCHEMA_INCONSISTENT


def test_too_new_schema_is_refused_before_any_write_side_effect(tmp_path: Path) -> None:
    db_path = _db_path(tmp_path)
    migrate_database(db_path, data_root=_data_root(tmp_path))
    connection = connect_rw(db_path)
    connection.execute("BEGIN IMMEDIATE")
    connection.execute(
        "UPDATE metadata SET value = ? WHERE key = 'schema_version'", (str(NEXT_VERSION),)
    )
    connection.execute("COMMIT")
    connection.close()
    before_bytes = db_path.read_bytes()
    before_names = sorted(path.name for path in db_path.parent.iterdir())

    with pytest.raises(CatalogError) as error:
        inspect_database(db_path)
    assert error.value.code == SCHEMA_TOO_NEW
    assert error.value.details == {
        "schema_version": NEXT_VERSION,
        "supported_schema_version": SUPPORTED,
    }

    with pytest.raises(CatalogError) as migrate_error:
        migrate_database(db_path, data_root=_data_root(tmp_path))
    assert migrate_error.value.code == SCHEMA_TOO_NEW

    with pytest.raises(CatalogError) as open_error:
        Catalog.open(db_path, data_root=_data_root(tmp_path))
    assert open_error.value.code == SCHEMA_TOO_NEW

    assert db_path.read_bytes() == before_bytes
    assert sorted(path.name for path in db_path.parent.iterdir()) == before_names
    assert before_names == ["catalog.db"]
    info = catalog_info(db_path, data_root=_data_root(tmp_path))
    assert info["status"] == "schema_too_new"
    assert info["writable"] is False
    assert info["schema_version"] is None


def _fake_migrations(tmp_path: Path, extra: dict[str, str]) -> Path:
    directory = tmp_path / "migrations"
    directory.mkdir(parents=True, exist_ok=True)
    for version, path in schema.migration_files():
        (directory / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    for name, text in extra.items():
        (directory / name).write_text(text, encoding="utf-8")
    return directory


def test_failed_migration_rolls_back_and_keeps_the_old_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db_path(tmp_path)
    migrate_database(db_path, data_root=_data_root(tmp_path))
    directory = _fake_migrations(
        tmp_path,
        {
            f"{NEXT_VERSION:04d}_broken.sql": (
                "CREATE TABLE probe_half (probe_id INTEGER PRIMARY KEY);\n"
                "INSERT INTO metadata(key, value) VALUES('probe', 'yes');\n"
                "SELECT * FROM table_that_does_not_exist;\n"
            )
        },
    )
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", directory)
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", NEXT_VERSION)

    with pytest.raises(CatalogError) as error:
        migrate_database(db_path, data_root=_data_root(tmp_path))

    assert error.value.code == MIGRATION_FAILED
    assert inspect_database(db_path) == SUPPORTED
    connection = open_readonly(db_path)
    try:
        assert "probe_half" not in schema.business_tables(connection)
        assert connection.execute("SELECT COUNT(*) FROM metadata WHERE key = 'probe'").fetchone()[0] == 0
    finally:
        connection.close()


def test_photo_collection_0036_failure_rolls_back_and_old_build_refuses_new_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 35)
    broken_migrations = tmp_path / "migrations-0036-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken_migrations)
    migration = broken_migrations / "0036_photo_collections.sql"
    migration.write_text(
        migration.read_text(encoding="utf-8") + "\nSELECT missing_photo_collection_fault;\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", broken_migrations)
    with pytest.raises(CatalogError) as failed:
        migrate_database(db_path, data_root=_data_root(tmp_path))
    assert failed.value.code == MIGRATION_FAILED
    assert inspect_database(db_path) == 35
    rolled_back = open_readonly(db_path)
    try:
        tables = set(schema.business_tables(rolled_back))
        assert not {"photo_collections", "photo_collection_members", "photo_collection_search_appends"} & tables
        assert rolled_back.execute(
            "SELECT COUNT(*) FROM metadata WHERE key='photo_collections_revision'"
        ).fetchone()[0] == 0
        assert list(rolled_back.execute("PRAGMA foreign_key_check")) == []
    finally:
        rolled_back.close()

    monkeypatch.setattr(schema, "MIGRATIONS_DIR", _migration_directory_through(tmp_path, 42))
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 42)
    migrated = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert migrated.previous_version == 35
    assert migrated.applied == (36, 37, 38, 39, 40, 41, 42)
    assert migrated.backup_path is not None
    old_build_backup = open_readonly(migrated.backup_path)
    try:
        assert schema.read_schema_version(old_build_backup) == 35
        assert "photo_collections" not in schema.business_tables(old_build_backup)
        assert "photo_smart_collections" not in schema.business_tables(old_build_backup)
    finally:
        old_build_backup.close()

    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 35)
    with pytest.raises(CatalogError) as refused:
        inspect_database(db_path)
    assert refused.value.code == SCHEMA_TOO_NEW


def test_retention_0038_migration_failure_rolls_back_without_losing_human_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 37)
    connection = connect_rw(db_path)
    try:
        connection.execute(
            "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,1,1,'ACTIVE')",
            ("a" * 64,),
        )
        connection.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(1,10)")
    finally:
        connection.close()
    broken_migrations = tmp_path / "migrations-0038-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken_migrations)
    migration = broken_migrations / "0038_library_retention_evidence.sql"
    migration.write_text(
        migration.read_text(encoding="utf-8") + "\nSELECT retention_migration_fault;\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", broken_migrations)
    with pytest.raises(CatalogError) as failed:
        migrate_database(db_path, data_root=_data_root(tmp_path))
    assert failed.value.code == MIGRATION_FAILED
    assert inspect_database(db_path) == 37
    rolled_back = open_readonly(db_path)
    try:
        tables = set(schema.business_tables(rolled_back))
        assert not {
            "asset_retention_source_evidence", "asset_retention_state", "retention_source_anomalies"
        } & tables
        assert rolled_back.execute("SELECT COUNT(*) FROM asset_favorites WHERE asset_id=1").fetchone()[0] == 1
        assert rolled_back.execute("SELECT COUNT(*) FROM assets WHERE asset_id=1").fetchone()[0] == 1
        assert list(rolled_back.execute("PRAGMA foreign_key_check")) == []
    finally:
        rolled_back.close()


def test_retention_0039_barrier_migration_failure_rolls_back_and_old_upgrade_preserves_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 38)
    connection = connect_rw(db_path)
    try:
        connection.execute(
            "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(7,?,1,1,'ACTIVE')",
            ("b" * 64,),
        )
        connection.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(7,10)")
    finally:
        connection.close()

    broken_migrations = tmp_path / "migrations-0039-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken_migrations)
    migration = broken_migrations / "0039_library_retention_barrier.sql"
    migration.write_text(
        migration.read_text(encoding="utf-8") + "\nSELECT retention_barrier_migration_fault;\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", broken_migrations)
    with pytest.raises(CatalogError) as failed:
        migrate_database(db_path, data_root=_data_root(tmp_path))
    assert failed.value.code == MIGRATION_FAILED
    assert inspect_database(db_path) == 38
    rolled_back = open_readonly(db_path)
    try:
        assert "asset_retention_barriers" not in schema.business_tables(rolled_back)
        assert rolled_back.execute("SELECT COUNT(*) FROM asset_favorites WHERE asset_id=7").fetchone()[0] == 1
        assert rolled_back.execute("SELECT COUNT(*) FROM assets WHERE asset_id=7").fetchone()[0] == 1
        assert list(rolled_back.execute("PRAGMA foreign_key_check")) == []
    finally:
        rolled_back.close()

    monkeypatch.setattr(
        schema,
        "MIGRATIONS_DIR",
        _migration_directory_through(tmp_path, 42),
    )
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 42)
    upgraded = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert upgraded.previous_version == 38
    assert upgraded.applied == (39, 40, 41, 42)
    assert upgraded.backup_path is not None
    backup = open_readonly(upgraded.backup_path)
    try:
        assert schema.read_schema_version(backup) == 38
        assert "asset_retention_barriers" not in schema.business_tables(backup)
        assert backup.execute("SELECT COUNT(*) FROM asset_favorites WHERE asset_id=7").fetchone()[0] == 1
    finally:
        backup.close()
    live = open_readonly(db_path)
    try:
        assert schema.read_schema_version(live) == 42
        assert "asset_retention_barriers" in schema.business_tables(live)
        assert live.execute("SELECT COUNT(*) FROM asset_favorites WHERE asset_id=7").fetchone()[0] == 1
    finally:
        live.close()


def test_retention_0040_media_identity_migration_new_upgrade_and_failure_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 39)
    connection = connect_rw(db_path)
    try:
        connection.execute(
            "INSERT INTO asset_retention_barriers(asset_id,barrier_id,state,created_at_ms,updated_at_ms) "
            "VALUES(7,?,'COMPLETE',10,10)",
            ("7" * 32,),
        )
        connection.execute(
            "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(7,?,1,1,'ACTIVE')",
            ("c" * 64,),
        )
        connection.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(7,10)")
    finally:
        connection.close()

    broken_migrations = tmp_path / "migrations-0040-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken_migrations)
    migration = broken_migrations / "0040_retention_media_identity.sql"
    migration.write_text(
        migration.read_text(encoding="utf-8") + "\nSELECT retention_media_identity_migration_fault;\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", broken_migrations)
    with pytest.raises(CatalogError) as failed:
        migrate_database(db_path, data_root=_data_root(tmp_path))
    assert failed.value.code == MIGRATION_FAILED
    assert inspect_database(db_path) == 39
    rolled_back = open_readonly(db_path)
    try:
        columns = {str(row[1]) for row in rolled_back.execute("PRAGMA table_info(asset_retention_barriers)")}
        assert "media_sha256" not in columns
        assert rolled_back.execute("SELECT COUNT(*) FROM asset_favorites WHERE asset_id=7").fetchone()[0] == 1
        assert list(rolled_back.execute("PRAGMA foreign_key_check")) == []
    finally:
        rolled_back.close()

    monkeypatch.setattr(
        schema,
        "MIGRATIONS_DIR",
        _migration_directory_through(tmp_path, 42),
    )
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 42)
    upgraded = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert upgraded.previous_version == 39
    assert upgraded.applied == (40, 41, 42)
    assert upgraded.backup_path is not None
    backup = open_readonly(upgraded.backup_path)
    try:
        assert schema.read_schema_version(backup) == 39
        old_columns = {str(row[1]) for row in backup.execute("PRAGMA table_info(asset_retention_barriers)")}
        assert "media_sha256" not in old_columns
    finally:
        backup.close()
    live = open_readonly(db_path)
    try:
        assert schema.read_schema_version(live) == 42
        columns = {str(row[1]) for row in live.execute("PRAGMA table_info(asset_retention_barriers)")}
        assert {"media_sha256", "face_crop_keys_json", "media_cleaned_at_ms"} <= columns
        row = live.execute(
            "SELECT media_sha256,face_crop_keys_json,media_cleaned_at_ms FROM asset_retention_barriers WHERE asset_id=7"
        ).fetchone()
        assert tuple(row) == (None, "[]", None)
        assert live.execute("SELECT COUNT(*) FROM asset_favorites WHERE asset_id=7").fetchone()[0] == 1
        assert list(live.execute("PRAGMA foreign_key_check")) == []
    finally:
        live.close()


def test_retention_0041_progress_migration_upgrade_and_failed_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 40)
    connection = connect_rw(db_path)
    try:
        connection.execute(
            "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(7,?,1,1,'ACTIVE')",
            ("d" * 64,),
        )
        connection.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(7,10)")
    finally:
        connection.close()

    broken = tmp_path / "migrations-0041-broken"
    shutil.copytree(_migration_directory_through(tmp_path, 43), broken)
    (broken / "0042_retention_cleanup_run_fences.sql").unlink()
    (broken / "0043_photo_smart_match_policy.sql").unlink()
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 41)
    migration = broken / "0041_retention_cleanup_runs.sql"
    migration.write_text(
        migration.read_text(encoding="utf-8") + "\nSELECT retention_runs_migration_fault;\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", broken)
    with pytest.raises(CatalogError) as failed:
        migrate_database(db_path, data_root=_data_root(tmp_path))
    assert failed.value.code == MIGRATION_FAILED
    assert inspect_database(db_path) == 40
    rolled_back = open_readonly(db_path)
    try:
        tables = set(schema.business_tables(rolled_back))
        assert not {"library_retention_settings", "library_retention_runs", "library_retention_run_items"} & tables
        assert rolled_back.execute("SELECT COUNT(*) FROM asset_favorites WHERE asset_id=7").fetchone()[0] == 1
        assert list(rolled_back.execute("PRAGMA foreign_key_check")) == []
    finally:
        rolled_back.close()

    migrations_41 = _migration_directory_through(tmp_path, 41)
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", migrations_41)
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 41)
    upgraded = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert upgraded.previous_version == 40 and upgraded.applied == (41,)
    live = open_readonly(db_path)
    try:
        assert schema.read_schema_version(live) == 41
        assert live.execute(
            "SELECT automatic_enabled FROM library_retention_settings WHERE singleton=1"
        ).fetchone()[0] == 0
        assert live.execute("SELECT COUNT(*) FROM asset_favorites WHERE asset_id=7").fetchone()[0] == 1
        assert list(live.execute("PRAGMA foreign_key_check")) == []
    finally:
        live.close()


def test_retention_0042_run_fence_migration_upgrade_and_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db_path(tmp_path)
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 41)
    migrations_41 = _migration_directory_through(tmp_path, 41)
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", migrations_41)
    migrate_database(db_path, data_root=_data_root(tmp_path))
    seeded = connect_rw(db_path)
    try:
        seeded.execute(
            "INSERT INTO library_retention_runs(run_id,mode,state,stage,total_assets,completed_assets,"
            "skipped_assets,failed_assets,created_at_ms,updated_at_ms) "
            "VALUES('legacy-active','MANUAL','PARTIAL','旧批次',2,1,0,1,100,200)"
        )
        seeded.executemany(
            "INSERT INTO library_retention_run_items(run_id,asset_id,state,stage) VALUES('legacy-active',?,?,?)",
            [(123, "COMPLETE", "已清理"), (124, "FAILED", "可恢复失败")],
        )
        seeded.commit()
    finally:
        seeded.close()
    broken = tmp_path / "migrations-0042-broken"
    shutil.copytree(_migration_directory_through(tmp_path, 42), broken)
    migration = broken / "0042_retention_cleanup_run_fences.sql"
    migration.write_text(
        migration.read_text(encoding="utf-8") + "\nSELECT retention_0042_fault;\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", broken)
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 42)
    with pytest.raises(CatalogError) as failed:
        migrate_database(db_path, data_root=_data_root(tmp_path))
    assert failed.value.code == MIGRATION_FAILED
    assert inspect_database(db_path) == 41
    rolled_back = open_readonly(db_path)
    try:
        run_columns = {str(row[1]) for row in rolled_back.execute("PRAGMA table_info(library_retention_runs)")}
        assert "selection_max_asset_id" not in run_columns
        assert list(rolled_back.execute("PRAGMA foreign_key_check")) == []
    finally:
        rolled_back.close()
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", _migration_directory_through(tmp_path, 42))
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", 42)
    upgraded = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert upgraded.previous_version == 41 and upgraded.applied == (42,)
    live = open_readonly(db_path)
    try:
        assert schema.read_schema_version(live) == 42
        columns = {str(row[1]) for row in live.execute("PRAGMA table_info(library_retention_runs)")}
        assert {"selection_max_asset_id", "selection_cutoff_at_ms", "selection_after_asset_id", "checked_assets"} <= columns
        legacy = live.execute(
            "SELECT selection_max_asset_id,selection_after_asset_id,total_assets,completed_assets,"
            "failed_assets,has_more_candidates FROM library_retention_runs WHERE run_id='legacy-active'"
        ).fetchone()
        assert tuple(legacy) == (124, 0, 0, 0, 0, 1)
        assert [int(row[0]) for row in live.execute(
            "SELECT asset_id FROM library_retention_run_candidates WHERE run_id='legacy-active' ORDER BY asset_id"
        )] == [123, 124]
        assert list(live.execute("PRAGMA foreign_key_check")) == []
    finally:
        live.close()


def test_upgrade_creates_a_consistent_backup_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db_path(tmp_path)
    migrate_database(db_path, data_root=_data_root(tmp_path))
    directory = _fake_migrations(
        tmp_path,
        {
            f"{NEXT_VERSION:04d}_add_probe.sql": (
                "CREATE TABLE probe_table (probe_id INTEGER PRIMARY KEY);\n"
            )
        },
    )
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", directory)
    monkeypatch.setattr(schema, "SUPPORTED_SCHEMA_VERSION", NEXT_VERSION)

    result = migrate_database(db_path, data_root=_data_root(tmp_path))

    assert result.previous_version == SUPPORTED
    assert result.schema_version == NEXT_VERSION
    assert result.applied == (NEXT_VERSION,)
    assert result.backup_path is not None
    assert result.backup_path.parent == _data_root(tmp_path) / "backups" / "catalog"
    backup = open_readonly(result.backup_path)
    try:
        assert schema.read_schema_version(backup) == SUPPORTED
        assert "probe_table" not in schema.business_tables(backup)
        assert set(schema.business_tables(backup)) == CORE_TABLES
    finally:
        backup.close()
    live = open_readonly(db_path)
    try:
        assert schema.read_schema_version(live) == NEXT_VERSION
        assert "probe_table" in schema.business_tables(live)
    finally:
        live.close()


def _seed_legacy_smart_cache(db_path: Path) -> None:
    connection = connect_rw(db_path)
    try:
        connection.execute(
            "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) "
            "VALUES(7,?,10,100,'ACTIVE')", ("7" * 64,),
        )
        cursor = connection.execute(
            "INSERT INTO photo_smart_collections(instance_token,name,name_key,rule_version,rule_json,rule_hash,"
            "execution_kind,create_request_id,create_request_hash,create_auth_hash,create_source_hash,"
            "created_at_ms,updated_at_ms) VALUES('legacy-token','Legacy','legacy',1,'{}','old-hash','COMBINED',"
            "'legacy-create','request-hash','auth-hash','source-hash',1,2)"
        )
        smart_id = int(cursor.lastrowid)
        connection.execute(
            "INSERT INTO photo_smart_cache_state(smart_id,build_id,dependency_signature,cache_rule_revision,"
            "candidate_count,refreshed_at_ms,refresh_status) VALUES(?,?,?,?,?,?,?)",
            (smart_id, "legacy-build", "legacy-signature", 1, 1, 2, "NO_CACHE"),
        )
        connection.execute(
            "INSERT INTO photo_smart_cache_entries(smart_id,build_id,rank,asset_id) VALUES(?,?,1,7)",
            (smart_id, "legacy-build"),
        )
        connection.execute(
            "INSERT INTO photo_smart_exclusions(smart_id,asset_id,created_at_ms) VALUES(?,?,3)",
            (smart_id, 7),
        )
        connection.commit()
    finally:
        connection.close()


def test_photo_smart_policy_migration_creates_nullable_identity_in_new_catalog(tmp_path: Path) -> None:
    db_path = _db_path(tmp_path)
    migrated = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert migrated.schema_version == SUPPORTED
    connection = open_readonly(db_path)
    try:
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(photo_smart_cache_state)")}
        assert "cache_policy_identity" in columns
        assert list(connection.execute("PRAGMA foreign_key_check")) == []
    finally:
        connection.close()


def test_photo_smart_policy_migration_preserves_legacy_rule_exclusions_and_cache(
    tmp_path: Path,
) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 42)
    _seed_legacy_smart_cache(db_path)
    migrated = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert migrated.previous_version == 42 and migrated.applied == tuple(range(43, SUPPORTED + 1))
    connection = open_readonly(db_path)
    try:
        cache = connection.execute(
            "SELECT build_id,cache_policy_identity,candidate_count FROM photo_smart_cache_state WHERE smart_id=1"
        ).fetchone()
        assert tuple(cache) == ("legacy-build", None, 1)
        assert connection.execute(
            "SELECT execution_kind,rule_json FROM photo_smart_collections WHERE smart_id=1"
        ).fetchone()[0] == "COMBINED"
        assert connection.execute("SELECT COUNT(*) FROM photo_smart_exclusions WHERE smart_id=1").fetchone()[0] == 1
        assert connection.execute("SELECT asset_id FROM photo_smart_cache_entries WHERE smart_id=1").fetchone()[0] == 7
        assert list(connection.execute("PRAGMA foreign_key_check")) == []
    finally:
        connection.close()


def test_photo_smart_policy_migration_failure_rolls_back_column_and_preserves_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 42)
    _seed_legacy_smart_cache(db_path)
    broken = tmp_path / "migrations-0043-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    migration = broken / "0043_photo_smart_match_policy.sql"
    migration.write_text(
        migration.read_text(encoding="utf-8") + "\nSELECT photo_smart_policy_fault;\n", encoding="utf-8",
    )
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", broken)
    with pytest.raises(CatalogError) as failed:
        migrate_database(db_path, data_root=_data_root(tmp_path))
    assert failed.value.code == MIGRATION_FAILED
    assert inspect_database(db_path) == 42
    connection = open_readonly(db_path)
    try:
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(photo_smart_cache_state)")}
        assert "cache_policy_identity" not in columns
        assert connection.execute(
            "SELECT build_id FROM photo_smart_cache_state WHERE smart_id=1"
        ).fetchone()[0] == "legacy-build"
        assert connection.execute("SELECT COUNT(*) FROM photo_smart_exclusions WHERE smart_id=1").fetchone()[0] == 1
    finally:
        connection.close()


def test_retention_scope_0044_upgrade_and_failure_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 43)
    _seed_legacy_smart_cache(db_path)
    connection = connect_rw(db_path)
    connection.execute("INSERT INTO library_retention_runs(run_id,mode,state,stage,created_at_ms,updated_at_ms) VALUES('old-run','MANUAL','COMPLETE','done',1,1)")
    connection.commit()
    connection.close()
    broken = tmp_path / "migrations-0044-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    migration = broken / "0044_retention_run_scope.sql"
    migration.write_text(migration.read_text(encoding="utf-8") + "\nSELECT injected_scope_fault;\n", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as failure:
            migrate_database(db_path, data_root=_data_root(tmp_path))
        assert failure.value.code == MIGRATION_FAILED
        assert inspect_database(db_path) == 43
    upgraded = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert upgraded.previous_version == 43 and upgraded.applied == tuple(range(44, SUPPORTED + 1))
    connection = open_readonly(db_path)
    try:
        assert connection.execute("SELECT cleanup_scope FROM library_retention_runs WHERE run_id='old-run'").fetchone()[0] == "MISSING"
        assert connection.execute("SELECT COUNT(*) FROM photo_smart_exclusions WHERE smart_id=1").fetchone()[0] == 1
        assert list(connection.execute("PRAGMA foreign_key_check")) == []
    finally:
        connection.close()


def test_insufficient_disk_space_blocks_a_new_database(tmp_path: Path) -> None:
    db_path = _db_path(tmp_path)

    with pytest.raises(CatalogError) as error:
        migrate_database(
            db_path,
            data_root=_data_root(tmp_path),
            disk_usage=lambda path: _Usage(free=1024),
        )

    assert error.value.code == DISK_SPACE_INSUFFICIENT
    assert not db_path.exists()


def test_preflight_reads_a_live_wal_database_without_changing_it(tmp_path: Path) -> None:
    db_path = _db_path(tmp_path)
    migrate_database(db_path, data_root=_data_root(tmp_path))
    writer = connect_rw(db_path)
    try:
        writer.execute("INSERT INTO metadata (key, value) VALUES ('probe', 'live')")
        assert (db_path.parent / "catalog.db-wal").exists()
        before = db_path.read_bytes()

        info = catalog_info(db_path, data_root=_data_root(tmp_path))
        assert info["status"] == "ok"
        assert info["schema_version"] == SUPPORTED
        assert info["journal_mode"] == "wal"
        assert inspect_database(db_path) == SUPPORTED
        assert db_path.read_bytes() == before
        assert writer.execute("SELECT value FROM metadata WHERE key = 'probe'").fetchone()[0] == "live"
    finally:
        writer.close()


def test_catalog_open_exposes_no_migration_bypass() -> None:
    """ADR-0002 §7.1/§7.4: every business write path starts with the read-only preflight."""
    assert "migrate" not in inspect.signature(Catalog.open).parameters
    assert "migrate" not in inspect.signature(CatalogService.open).parameters


def test_a_build_without_migration_scripts_fails_loudly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A frozen build must not silently create an empty catalog (ADR-0002 §7.1 item 7).

    P1-04's packaged smoke test found exactly this: the ``.sql`` migrations were not
    collected into the bundle, ``migration_files()`` returned an empty list, the
    "expected vs actual" comparison became vacuous and the first business query failed with
    ``no such table``. The set must therefore cover 0001..supported.
    """
    empty = tmp_path / "migrations"
    empty.mkdir()
    monkeypatch.setattr(schema, "MIGRATIONS_DIR", empty)

    with pytest.raises(CatalogError) as failure:
        schema.migration_files()
    assert failure.value.code == SCHEMA_INCONSISTENT
    assert failure.value.details["versions"] == []
    assert failure.value.details["expected_versions"] == list(range(1, SUPPORTED + 1))

    fresh = tmp_path / "catalog" / "catalog.db"
    with pytest.raises(CatalogError) as open_failure:
        Catalog.open(fresh, data_root=tmp_path)
    assert open_failure.value.code == SCHEMA_INCONSISTENT
    # Nothing usable was created: the file, if any, still has no business tables.
    if fresh.exists():
        connection = open_readonly(fresh)
        try:
            assert schema.business_tables(connection) == []
        finally:
            connection.close()


def test_baidu_0045_upgrade_and_failure_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 44)
    _seed_legacy_smart_cache(db_path)
    broken = tmp_path / "migrations-0045-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    migration = broken / "0045_baidu_coordinates.sql"
    migration.write_text(migration.read_text(encoding="utf-8") + "\nSELECT baidu_fault;\n", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as failure:
            migrate_database(db_path, data_root=_data_root(tmp_path))
        assert failure.value.code == MIGRATION_FAILED
        assert inspect_database(db_path) == 44
        old = open_readonly(db_path)
        try:
            assert "asset_geo_baidu_coordinates" not in schema.business_tables(old)
            assert old.execute("SELECT COUNT(*) FROM photo_smart_exclusions WHERE smart_id=1").fetchone()[0] == 1
        finally:
            old.close()
    upgraded = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert upgraded.previous_version == 44 and upgraded.applied == tuple(range(45, SUPPORTED + 1))
    connection = open_readonly(db_path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM photo_smart_exclusions WHERE smart_id=1").fetchone()[0] == 1
        assert connection.execute("SELECT revision FROM baidu_coordinate_revision").fetchone()[0] == 1
        assert list(connection.execute("PRAGMA foreign_key_check")) == []
    finally:
        connection.close()


def test_video_0046_upgrade_and_failure_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 45)
    _seed_legacy_smart_cache(db_path)
    broken = tmp_path / "migrations-0046-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    migration = broken / "0046_video_media.sql"
    migration.write_text(migration.read_text(encoding="utf-8") + "\nSELECT video_fault;\n", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as failure:
            migrate_database(db_path, data_root=_data_root(tmp_path))
        assert failure.value.code == MIGRATION_FAILED
        assert inspect_database(db_path) == 45
        old = open_readonly(db_path)
        try:
            assert "asset_video_metadata" not in schema.business_tables(old)
            assert old.execute("SELECT COUNT(*) FROM photo_smart_exclusions WHERE smart_id=1").fetchone()[0] == 1
        finally:
            old.close()
    upgraded = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert upgraded.previous_version == 45 and upgraded.applied == tuple(range(46, SUPPORTED + 1))
    connection = open_readonly(db_path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM photo_smart_exclusions WHERE smart_id=1").fetchone()[0] == 1
        assert list(connection.execute("PRAGMA foreign_key_check")) == []
    finally:
        connection.close()


def test_live_photo_0047_failure_rolls_back_and_preserves_favorite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 46)
    connection = connect_rw(db_path)
    connection.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,1,1,'ACTIVE')", ('a' * 64,))
    connection.execute('INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(1,1)')
    connection.close()
    broken = tmp_path / 'migrations-0047-broken'
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    migration = broken / '0047_live_photo_pairs.sql'
    migration.write_text(migration.read_text(encoding='utf-8') + '\nSELECT live_photo_fault;\n', encoding='utf-8')
    with monkeypatch.context() as patch:
        patch.setattr(schema, 'MIGRATIONS_DIR', broken)
        with pytest.raises(CatalogError) as failure:
            migrate_database(db_path, data_root=_data_root(tmp_path))
        assert failure.value.code == MIGRATION_FAILED
        assert inspect_database(db_path) == 46
    old = open_readonly(db_path)
    try:
        assert 'asset_live_photo_pairs' not in schema.business_tables(old)
        assert old.execute('SELECT count(*) FROM asset_favorites WHERE asset_id=1').fetchone()[0] == 1
    finally:
        old.close()
    upgraded = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert upgraded.previous_version == 46 and upgraded.applied == tuple(range(47, SUPPORTED + 1))
    new = open_readonly(db_path)
    try:
        assert new.execute('SELECT count(*) FROM asset_favorites WHERE asset_id=1').fetchone()[0] == 1
        assert list(new.execute('PRAGMA foreign_key_check')) == []
    finally:
        new.close()


def test_creation_times_0048_upgrade_and_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 47)
    conn = connect_rw(db_path)
    conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,1,1,'ACTIVE')", ('a' * 64,))
    conn.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(1,1)")
    conn.close()
    broken = tmp_path / "migrations-0048-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    migration = broken / "0048_file_location_creation_times.sql"
    migration.write_text(migration.read_text(encoding="utf-8") + "\nSELECT injected_failure;\n", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as failure:
            migrate_database(db_path, data_root=_data_root(tmp_path))
        assert failure.value.code == MIGRATION_FAILED
        assert inspect_database(db_path) == 47
    conn = open_readonly(db_path)
    try:
        assert "file_location_creation_times" not in schema.business_tables(conn)
        assert conn.execute("SELECT count(*) FROM asset_favorites WHERE asset_id=1").fetchone()[0] == 1
    finally:
        conn.close()
    result = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert result.previous_version == 47 and result.applied == tuple(range(48, SUPPORTED + 1))
    conn = open_readonly(db_path)
    try:
        assert conn.execute("SELECT count(*) FROM asset_favorites WHERE asset_id=1").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM file_location_creation_times").fetchone()[0] == 0
    finally:
        conn.close()


def test_retention_0049_old_authority_and_failed_upgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 48)
    conn = connect_rw(db_path)
    conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,1,1,'ACTIVE')", ("a" * 64,))
    conn.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(1,1)")
    conn.execute("INSERT INTO library_retention_runs(run_id,mode,state,stage,created_at_ms,updated_at_ms,cleanup_scope) VALUES('old-zero','MANUAL','QUEUED','test',1,1,'ZERO_LOCATION')")
    conn.execute("INSERT INTO library_retention_run_candidates(run_id,asset_id) VALUES('old-zero',1)")
    conn.close()
    broken = tmp_path / "migrations-0049-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    migration = broken / "0049_retention_candidate_authorization.sql"
    migration.write_text(migration.read_text(encoding="utf-8") + "\nSELECT injected_failure;\n", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as failure:
            migrate_database(db_path, data_root=_data_root(tmp_path))
        assert failure.value.code == MIGRATION_FAILED
        assert inspect_database(db_path) == 48
    conn = open_readonly(db_path)
    assert "candidate_kind" not in {row[1] for row in conn.execute("PRAGMA table_info(library_retention_run_candidates)")}
    assert conn.execute("SELECT COUNT(*) FROM asset_favorites").fetchone()[0] == 1
    conn.close()
    upgraded = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert upgraded.previous_version == 48 and upgraded.applied == tuple(range(49, SUPPORTED + 1))
    conn = open_readonly(db_path)
    assert conn.execute("SELECT candidate_kind FROM library_retention_run_candidates").fetchone()[0] == "ZERO_LOCATION"
    assert conn.execute("SELECT authorization_key FROM library_retention_runs").fetchone()[0] == "PRE51:LEGACY"
    assert conn.execute("SELECT COUNT(*) FROM asset_favorites").fetchone()[0] == 1
    assert not list(conn.execute("PRAGMA foreign_key_check"))
    conn.close()


def test_retention_place_0050_upgrade_and_failure_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 49)
    conn = connect_rw(db_path)
    conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,1,1,'ACTIVE')", ("a" * 64,))
    conn.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(1,1)")
    conn.close()
    broken = tmp_path / "migrations-0050-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    migration = broken / "0050_retention_place_cleanup.sql"
    migration.write_text(migration.read_text(encoding="utf-8") + "\nSELECT injected_failure;\n", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as failure:
            migrate_database(db_path, data_root=_data_root(tmp_path))
        assert failure.value.code == MIGRATION_FAILED
        assert inspect_database(db_path) == 49
    conn = open_readonly(db_path)
    assert "retention_place_cleanup_guard" not in schema.business_tables(conn)
    assert conn.execute("SELECT COUNT(*) FROM asset_favorites").fetchone()[0] == 1
    conn.close()
    result = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert result.previous_version == 49 and result.applied == tuple(range(50, SUPPORTED + 1))
    conn = open_readonly(db_path)
    assert conn.execute("SELECT COUNT(*) FROM asset_favorites").fetchone()[0] == 1
    assert not list(conn.execute("PRAGMA foreign_key_check"))
    conn.close()


def test_retention_place_0051_upgrade_and_failure_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 50)
    conn = connect_rw(db_path)
    conn.execute("UPDATE library_retention_settings SET automatic_enabled=1 WHERE singleton=1")
    conn.execute("INSERT INTO library_retention_runs(run_id,mode,state,stage,created_at_ms,updated_at_ms,authorization_key) VALUES('old-manual','MANUAL','QUEUED','waiting',1,1,'UNIFIED')")
    conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,1,1,'ACTIVE')", ("a" * 64,))
    conn.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(1,1)")
    conn.close()
    broken = tmp_path / "migrations-0051-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    migration = broken / "0051_retention_place_receipts.sql"
    migration.write_text(migration.read_text(encoding="utf-8") + "\nSELECT injected_failure;\n", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as failure:
            migrate_database(db_path, data_root=_data_root(tmp_path))
        assert failure.value.code == MIGRATION_FAILED
        assert inspect_database(db_path) == 50
    conn = open_readonly(db_path)
    assert "place_retention_receipts" not in schema.business_tables(conn)
    assert conn.execute("SELECT COUNT(*) FROM asset_favorites").fetchone()[0] == 1
    conn.close()
    result = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert result.previous_version == 50 and result.applied == tuple(range(51, SUPPORTED + 1))
    conn = open_readonly(db_path)
    assert conn.execute("SELECT automatic_enabled FROM library_retention_settings").fetchone()[0] == 0
    assert conn.execute("SELECT authorization_key FROM library_retention_runs WHERE run_id='old-manual'").fetchone()[0] == 'PRE51:UNIFIED'
    assert conn.execute("SELECT COUNT(*) FROM asset_favorites").fetchone()[0] == 1
    assert not list(conn.execute("PRAGMA foreign_key_check"))
    conn.close()


def test_effective_time_0052_upgrade_and_failure_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 51)
    conn = connect_rw(db_path)
    conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,1,1,'ACTIVE')", ("a" * 64,))
    conn.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(1,1)")
    conn.close()
    broken = tmp_path / "migrations-0052-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    migration = broken / "0052_asset_effective_times.sql"
    migration.write_text(migration.read_text(encoding="utf-8") + "\nSELECT injected_failure;\n", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as failure:
            migrate_database(db_path, data_root=_data_root(tmp_path))
        assert failure.value.code == MIGRATION_FAILED
        assert inspect_database(db_path) == 51
    conn = open_readonly(db_path)
    assert "asset_effective_times" not in schema.business_tables(conn)
    assert conn.execute("SELECT COUNT(*) FROM asset_favorites").fetchone()[0] == 1
    conn.close()
    result = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert result.previous_version == 51 and result.applied == tuple(range(52, SUPPORTED + 1))
    conn = connect_rw(db_path)
    assert conn.execute("SELECT COUNT(*) FROM asset_favorites").fetchone()[0] == 1
    assert not list(conn.execute("PRAGMA foreign_key_check"))
    conn.execute("DELETE FROM asset_favorites WHERE asset_id=1")
    conn.execute("INSERT INTO asset_effective_times VALUES (1,?,?)", (100, "FILE_MTIME"))
    conn.execute("DELETE FROM assets WHERE asset_id=1")
    assert conn.execute("SELECT COUNT(*) FROM asset_effective_times").fetchone()[0] == 0
    conn.close()


def test_photo_event_0053_upgrade_preserves_data_and_rolls_back_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 52)
    conn = connect_rw(db_path)
    conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,1,1,'ACTIVE')", ('a' * 64,))
    conn.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(1,1)")
    conn.execute("INSERT INTO asset_effective_times VALUES(1,100,'CAPTURE')")
    conn.execute("INSERT INTO metadata(key,value) VALUES('photo_event_ignored_v1:1:2','ignored')")
    conn.execute("INSERT INTO metadata(key,value) VALUES('photo_event_kept_v1:3:4','kept')")
    conn.execute("INSERT INTO metadata(key,value) VALUES('photo_event_cover_v1:5:6','cover')")
    conn.close()
    broken = tmp_path / 'migrations-0053-broken'
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    migration = broken / '0053_photo_event_day_revision.sql'
    migration.write_text(migration.read_text(encoding='utf-8') + '\nSELECT injected_failure;\n', encoding='utf-8')
    with monkeypatch.context() as patch:
        patch.setattr(schema, 'MIGRATIONS_DIR', broken)
        with pytest.raises(CatalogError) as failure:
            migrate_database(db_path, data_root=_data_root(tmp_path))
        assert failure.value.code == MIGRATION_FAILED
        assert inspect_database(db_path) == 52
    conn = open_readonly(db_path)
    assert 'photo_event_tracking' not in schema.business_tables(conn)
    assert conn.execute('SELECT COUNT(*) FROM asset_favorites').fetchone()[0] == 1
    conn.close()
    result = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert result.previous_version == 52 and result.applied == tuple(range(53, SUPPORTED + 1))
    assert result.backup_path is not None
    assert inspect_database(db_path) == SUPPORTED
    conn = connect_rw(db_path)
    assert conn.execute('SELECT COUNT(*) FROM asset_favorites').fetchone()[0] == 1
    assert conn.execute('SELECT COUNT(*) FROM asset_effective_times').fetchone()[0] == 1
    assert conn.execute('SELECT COUNT(*) FROM photo_event_day_revision').fetchone()[0] == 0
    assert dict(conn.execute("SELECT key,value FROM metadata WHERE key LIKE 'photo_event_%'")) == {
        'photo_event_ignored_v1:1:2': 'ignored', 'photo_event_kept_v1:3:4': 'kept',
        'photo_event_cover_v1:5:6': 'cover',
    }
    assert not list(conn.execute('PRAGMA foreign_key_check'))
    conn.close()


@pytest.mark.parametrize("completed", [False, True])
def test_video_map_0054_upgrade_preserves_progress_and_rolls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, completed: bool) -> None:
    db_path = _db_path(tmp_path)
    _create_historical_catalog(db_path, 53)
    conn = connect_rw(db_path)
    conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,1,1,'ACTIVE')", ("a" * 64,))
    conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(2,?,1,1,'ACTIVE')", ("b" * 64,))
    conn.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
    conn.execute("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(18,2,1,'pending.mp4','pending.mp4',1,2000000000,'PRESENT')")
    conn.execute("INSERT INTO asset_effective_times VALUES(2,100,'FILE_MTIME')")
    conn.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(1,1)")
    conn.execute("INSERT INTO persons(person_id,name,name_key,created_at,updated_at) VALUES(1,'person','person',1,1)")
    conn.execute("INSERT INTO photo_collections(collection_id,instance_token,name,name_key,member_count,create_request_id,create_request_hash,created_at_ms,updated_at_ms) VALUES(1,'tok','album','album',1,'req','hash',1,1)")
    conn.execute("INSERT INTO photo_collection_members(collection_id,asset_id,position,added_at_ms) VALUES(1,1,1,1)")
    conn.execute("INSERT INTO places(place_id,kind,canonical_name,normalized_name,origin,lifecycle,revision,created_at,updated_at) VALUES(1,'custom','home','home','USER','ACTIVE',1,1,1)")
    conn.execute("INSERT INTO place_operations(operation_id,request_id,payload_sha256,operation_type,operation_revision,actor,atomic,status,created_at,committed_at) VALUES('op','request',?,'ASSIGN',1,'LOCAL_USER',1,'COMMITTED',1,1)", ("c" * 64,))
    conn.execute("INSERT INTO asset_place_assignments(asset_id,assignment_id,place_id,mode,origin,manual_lock,revision,record_state,actor,operation_id,created_at,updated_at) VALUES(1,'assign',1,'MANUAL_ASSIGNED','MANUAL',1,1,'ACTIVE','LOCAL_USER','op',1,1)")
    conn.execute("INSERT INTO asset_effective_times VALUES(1,100,'CAPTURE')")
    conn.execute("INSERT INTO effective_time_backfill VALUES(1,1,0,1,1)")
    conn.execute("INSERT INTO metadata(key,value) VALUES('video_beijing_time_migration_cursor','locations:17')")
    if completed:
        conn.execute("INSERT INTO metadata(key,value) VALUES('video_beijing_time_rules_version','1')")
    conn.execute("INSERT INTO asset_video_metadata(asset_id,input_revision,probe_status,capture_time_raw,capture_time_sort,time_source,time_confidence,timezone_offset,geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,poster_time_ms,processor_id,updated_at) VALUES(1,?,'READY','2025-01-01T00:00:00+08:00',100,'VIDEO_CONTAINER','HIGH',480,'ABSENT','ABSENT',?,'fact',1,1000,'video-poster@1',1)", ("a" * 64, "b" * 64))
    before = tuple(conn.execute("SELECT * FROM asset_video_metadata").fetchone())
    old_trigger = conn.execute("SELECT sql FROM sqlite_master WHERE name='trg_map_member_video_update'").fetchone()[0]
    conn.close()
    broken = tmp_path / "migrations-0054-broken"
    shutil.copytree(schema.MIGRATIONS_DIR, broken)
    script = broken / "0054_video_map_revision_scope.sql"
    script.write_text(script.read_text(encoding="utf-8") + "\nSELECT injected_failure;\n", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS_DIR", broken)
        with pytest.raises(CatalogError) as failure:
            migrate_database(db_path, data_root=_data_root(tmp_path))
        assert failure.value.code == MIGRATION_FAILED
        assert inspect_database(db_path) == 53
    conn = open_readonly(db_path)
    assert conn.execute("SELECT sql FROM sqlite_master WHERE name='trg_map_member_video_update'").fetchone()[0] == old_trigger
    assert tuple(conn.execute("SELECT * FROM asset_video_metadata").fetchone()) == before
    conn.close()
    result = migrate_database(db_path, data_root=_data_root(tmp_path))
    assert result.previous_version == 53 and result.applied == tuple(range(54, SUPPORTED + 1))
    assert result.backup_path is not None
    assert inspect_database(db_path) == SUPPORTED
    conn = connect_rw(db_path)
    assert tuple(conn.execute("SELECT * FROM asset_video_metadata").fetchone()) == before
    assert tuple(conn.execute("SELECT * FROM asset_effective_times").fetchone()) == (1,100,"CAPTURE")
    assert conn.execute("SELECT COUNT(*) FROM asset_favorites").fetchone()[0] == 1
    assert conn.execute("SELECT name FROM persons WHERE person_id=1").fetchone()[0] == "person"
    assert conn.execute("SELECT asset_id FROM photo_collection_members WHERE collection_id=1").fetchone()[0] == 1
    assert tuple(conn.execute("SELECT place_id,mode,manual_lock FROM asset_place_assignments WHERE asset_id=1").fetchone()) == (1,"MANUAL_ASSIGNED",1)
    assert conn.execute("SELECT value FROM metadata WHERE key='video_beijing_time_migration_cursor'").fetchone()[0] == "locations:17"
    row = conn.execute("SELECT value FROM metadata WHERE key='video_beijing_time_rules_version'").fetchone()
    assert (None if row is None else row[0]) == ("1" if completed else None)
    version_before = conn.execute("SELECT revision FROM map_member_revision").fetchone()[0]
    conn.execute("UPDATE asset_video_metadata SET capture_time_sort=101 WHERE asset_id=1")
    assert conn.execute("SELECT revision FROM map_member_revision").fetchone()[0] == version_before
    assert not list(conn.execute("PRAGMA foreign_key_check"))
    conn.close()
    from photo_search.catalog.db import Catalog
    from photo_search.taken_time.contract import civil_key
    from photo_search.taken_time.effective_catalog import run_background_batch
    with Catalog.open(data_root=_data_root(tmp_path)) as catalog:
        statements = []
        catalog.connection.set_trace_callback(statements.append)
        try:
            resumed = run_background_batch(catalog, limit=1)
        finally:
            catalog.connection.set_trace_callback(None)
        if completed:
            assert resumed["complete"] and resumed["processed"] == 0
            assert not any("FROM file_locations" in statement for statement in statements)
            assert catalog.read_one("SELECT effective_time_sort FROM asset_effective_times WHERE asset_id=2")[0] == 100
        else:
            assert not resumed["complete"] and resumed["processed"] == 1
            assert catalog.read_one("SELECT value FROM metadata WHERE key='video_beijing_time_migration_cursor'")[0] == "locations:18"
            assert catalog.read_one("SELECT effective_time_sort FROM asset_effective_times WHERE asset_id=2")[0] == civil_key(1970,1,1,8,0,2)
            assert run_background_batch(catalog,limit=1)["complete"]
