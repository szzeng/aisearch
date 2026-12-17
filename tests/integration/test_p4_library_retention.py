from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest
from httpx import AsyncClient


def test_schema_reference_cache_invalidates_after_rolled_back_ddl() -> None:
    from photo_search.library_retention import _tables, _unknown_asset_reference_schema

    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE TABLE assets(asset_id INTEGER PRIMARY KEY)")
        assert not _unknown_asset_reference_schema(connection, _tables(connection))
        connection.execute("BEGIN")
        connection.execute("CREATE TABLE future_protection(asset_id INTEGER)")
        assert _unknown_asset_reference_schema(connection, _tables(connection))
        version = connection.execute("PRAGMA schema_version").fetchone()[0]
        connection.rollback()
        connection.execute("CREATE TABLE unrelated(value INTEGER)")
        assert connection.execute("PRAGMA schema_version").fetchone()[0] == version
        assert not _unknown_asset_reference_schema(connection, _tables(connection))
    finally:
        connection.close()


def _seed_asset(catalog, asset_id: int, *, locations=(), state: str = "ACTIVE") -> None:
    sha = f"{asset_id:064x}"
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,?,?,?)",
            (asset_id, sha, 1, 1, state),
        )
        for index, (source_id, availability) in enumerate(locations):
            connection.execute(
                "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,last_seen_scan_id,availability) "
                "VALUES(?,?,?,?,1,1,NULL,?)",
                (source_id, f"asset-{asset_id}-{index}.jpg", f"asset-{asset_id}-{index}.jpg", asset_id, availability),
            )


def _seed_retention_eligible(catalog, asset_id: int, source_id: int, *, now_ms: int) -> None:
    from photo_search.retention import OBSERVATION_MS

    first_missing = int(now_ms) - OBSERVATION_MS - 1_000
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')",
            (asset_id, f"{asset_id:064x}"),
        )
        connection.execute(
            "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,"
            "last_seen_scan_id,availability) VALUES(?,?,?, ?,1,1,NULL,'MISSING')",
            (source_id, f"retention-{asset_id}.jpg", f"retention-{asset_id}.jpg", asset_id),
        )
        cursor = connection.execute(
            "INSERT INTO scan_runs(source_id,started_at,finished_at,state,error) "
            "VALUES(?,?,?,'SUCCEEDED',NULL)",
            (source_id, first_missing + OBSERVATION_MS, now_ms),
        )
        scan_id = int(cursor.lastrowid)
        connection.execute(
            "UPDATE source_roots SET last_successful_scan=? WHERE source_id=?",
            (scan_id, source_id),
        )
        connection.execute(
            "INSERT INTO asset_retention_source_evidence(asset_id,source_id,scan_id,"
            "missing_confirmed_at_ms) VALUES(?,?,?,?)",
            (asset_id, source_id, scan_id, now_ms),
        )
        connection.execute(
            "INSERT INTO asset_retention_state(asset_id,first_missing_at_ms,last_qualified_at_ms,"
            "state,updated_at_ms) VALUES(?,?,?,'ELIGIBLE',?)",
            (asset_id, first_missing, now_ms, now_ms),
        )


def _run_retention_to_terminal(api_env, run_id: str) -> dict:
    import time

    for _ in range(2_000):
        row = api_env.service.catalog.read_one(
            "SELECT * FROM library_retention_runs WHERE run_id=?", (run_id,)
        )
        if row["state"] not in {"QUEUED", "RUNNING"}:
            return dict(row)
        time.sleep(0.01)
    raise AssertionError(f"retention run did not reach a terminal state: {run_id}")


def test_zero_location_manual_cleanup_batches_and_preserves_favorite_and_copy(api_env) -> None:
    from photo_search.library_retention import (
        create_library_retention_run,
        library_retention_preview,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "zero-copy"
    source_path.mkdir()
    source_id = int(api_env.register_source("zero-copy", source_path)["source_id"])
    for asset_id in range(2001, 2027):
        _seed_asset(catalog, asset_id)
    _seed_asset(catalog, 2027, locations=((source_id, "PRESENT"),))
    with catalog.write() as connection:
        connection.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(2001,1)")
    preview = library_retention_preview(catalog)["zero_location_preview"]
    assert preview == {"total": 26, "eligible": 26, "protected_or_active": 0}
    with pytest.raises(ValueError):
        create_library_retention_run(catalog, mode="AUTOMATIC", cleanup_scope="ZERO_LOCATION")
    created = create_library_retention_run(catalog, mode="MANUAL", cleanup_scope="ZERO_LOCATION")
    assert api_env.context.retention_cleanup_runner().start(created["run_id"])
    run = _run_retention_to_terminal(api_env, created["run_id"])
    assert (run["checked_assets"], run["completed_assets"], run["skipped_assets"]) == (26, 26, 0)
    assert catalog.read_one("SELECT COUNT(*) FROM assets WHERE asset_id BETWEEN 2001 AND 2027")[0] == 1
    assert catalog.read_one("SELECT COUNT(*) FROM asset_favorites WHERE asset_id=2001")[0] == 0


def test_unified_snapshot_batches_and_single_authorization(api_env) -> None:
    from photo_search.library_retention import create_library_retention_run

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "unified-source"
    source_path.mkdir()
    source_id = int(api_env.register_source("unified-source", source_path)["source_id"])
    now = int(catalog.now_ms())
    for asset_id in range(2400, 2423):
        _seed_retention_eligible(catalog, asset_id, source_id, now_ms=now)
    for asset_id in range(2423, 2427):
        _seed_asset(catalog, asset_id)
    with catalog.write() as connection:
        connection.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(2400,1)")
    run = create_library_retention_run(catalog, mode="MANUAL", authorization_key="UNIFIED")
    # A candidate that loses its location after confirmation retains its original authority.
    with catalog.write() as connection:
        connection.execute("DELETE FROM file_locations WHERE asset_id=2401")
    _seed_asset(catalog, 2427)  # Not in the original snapshot.
    assert create_library_retention_run(catalog, mode="MANUAL", authorization_key="UNIFIED")["reused"]
    assert create_library_retention_run(catalog, mode="MANUAL", authorization_key="SINGLE", asset_id=2427)["conflict"]
    assert api_env.context.retention_cleanup_runner().start(run["run_id"])
    result = _run_retention_to_terminal(api_env, run["run_id"])
    assert (result["checked_assets"], result["completed_assets"], result["skipped_assets"]) == (27, 26, 1)
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2400") is None
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2401")
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2427")
    single = create_library_retention_run(catalog, mode="MANUAL", authorization_key="SINGLE", asset_id=2427)
    assert api_env.context.retention_cleanup_runner().start(single["run_id"])
    result = _run_retention_to_terminal(api_env, single["run_id"])
    assert result["completed_assets"] == 1
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2427") is None


def test_video_cleanup_removes_facts_and_keeps_other_media(api_env) -> None:
    from photo_search.library_retention import (
        create_library_retention_run,
        library_retention_preview,
    )
    from photo_search.media.video import parse_probe
    from photo_search.media.video_store import publish_video_facts

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "video-retention"
    source_path.mkdir()
    source_id = int(api_env.register_source("video-retention", source_path)["source_id"])
    _seed_retention_eligible(catalog, 2430, source_id, now_ms=int(catalog.now_ms()))
    _seed_asset(catalog, 2431, locations=((source_id, "PRESENT"),))
    with catalog.write() as connection:
        row = connection.execute("SELECT location_id FROM file_locations WHERE asset_id=2430").fetchone()
        location_id = int(row[0])
        connection.execute("UPDATE file_locations SET availability='PRESENT' WHERE location_id=?", (location_id,))
        assert publish_video_facts(connection, asset_id=2430, location_id=location_id,
                                   input_revision=f"{2430:064x}", observed_size=1, observed_mtime_ns=1,
                                   facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}]}),
                                   poster_time_ms=None, now_ms=int(catalog.now_ms()))
        connection.execute("UPDATE file_locations SET availability='MISSING' WHERE location_id=?", (location_id,))
    assert next(x for x in library_retention_preview(catalog)["items"] if x["asset_id"] == 2430)["media_type"] == "VIDEO"
    run = create_library_retention_run(catalog, mode="MANUAL", authorization_key="SINGLE", asset_id=2430)
    assert api_env.context.retention_cleanup_runner().start(run["run_id"])
    assert _run_retention_to_terminal(api_env, run["run_id"])["completed_assets"] == 1
    assert catalog.read_one("SELECT 1 FROM asset_video_metadata WHERE asset_id=2430") is None
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2431") is not None
    with catalog.read_snapshot() as connection:
        assert not connection.execute("PRAGMA foreign_key_check").fetchall()


def test_unified_recovery_keeps_original_candidate_kinds(api_env) -> None:
    from photo_search.app import create_app
    from photo_search.library_retention import (
        create_library_retention_run,
        prepare_library_retention_run_batch,
    )

    catalog = api_env.service.catalog
    source = api_env.tmp_path / "mixed-recovery"
    source.mkdir()
    source_id = int(api_env.register_source("mixed-recovery", source)["source_id"])
    _seed_retention_eligible(catalog, 2440, source_id, now_ms=int(catalog.now_ms()))
    _seed_asset(catalog, 2441)
    run = create_library_retention_run(catalog, mode="MANUAL", authorization_key="UNIFIED")
    batch = prepare_library_retention_run_batch(catalog, run_id=run["run_id"])
    assert [item["candidate_kind"] for item in batch["assets"]] == ["MISSING", "ZERO_LOCATION"]
    with catalog.write() as connection:
        connection.execute("DELETE FROM file_locations WHERE asset_id=2440")
        connection.execute("UPDATE library_retention_runs SET state='PARTIAL' WHERE run_id=?", (run["run_id"],))
    _seed_asset(catalog, 2442)
    factory = api_env.context._service_factory
    assert api_env.context.close()
    api_env.app = create_app(settings=api_env.settings, service_factory=factory)
    api_env.context.resume_retention_cleanup_after_lock()
    result = _run_retention_to_terminal(api_env, run["run_id"])
    assert (result["checked_assets"], result["completed_assets"], result["skipped_assets"]) == (2, 1, 1)
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2440")
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2441") is None
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2442")


def test_single_eligibility_api_requires_evidence_and_respects_favorite(api_env) -> None:
    catalog = api_env.service.catalog
    source = api_env.tmp_path / "single-evidence"
    source.mkdir()
    source_id = int(api_env.register_source("single-evidence", source)["source_id"])
    _seed_asset(catalog, 2450, locations=((source_id, "MISSING"),))
    _seed_asset(catalog, 2451)
    with catalog.write() as connection:
        connection.execute("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(2451,1)")
    async def scenario(client: AsyncClient) -> None:
        assert (await client.get("/api/v1/storage/library-retention/assets/2450")).status_code == 401
        await api_env.authenticate(client)
        missing = (await client.get("/api/v1/storage/library-retention/assets/2450")).json()
        protected = (await client.get("/api/v1/storage/library-retention/assets/2451")).json()
        assert not missing["eligible"] and any("可信" in x for x in missing["blockers"])
        assert protected["eligible"] and protected["zero_location"]
    api_env.scenario(scenario)


def test_retention_thumbnail_reads_only_existing_cache(api_env) -> None:
    from photo_search.media.video_processing import POSTER_SPEC

    catalog = api_env.service.catalog
    _seed_asset(catalog, 2452)
    path = api_env.service.media_cache().artifact_path(spec=POSTER_SPEC, sha256=f"{2452:064x}")
    async def scenario(client: AsyncClient) -> None:
        await api_env.authenticate(client)
        url = "/api/v1/storage/library-retention/assets/2452/cached-thumbnail"
        assert (await client.get(url)).status_code == 404
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic-cache")
        response = await client.get(url)
        assert response.status_code == 200 and response.content == b"synthetic-cache"
        assert response.headers["cache-control"] == "no-store"
    api_env.scenario(scenario)


def test_zero_location_rechecks_restored_location_and_unknown_reference(api_env) -> None:
    from photo_search.catalog.errors import CatalogError
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "zero-restore"
    source_path.mkdir()
    source_id = int(api_env.register_source("zero-restore", source_path)["source_id"])
    _seed_asset(catalog, 2101)
    begin_asset_retention_cleanup(catalog, asset_id=2101, now_ms=10, zero_location=True)
    with catalog.write() as connection:
        connection.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,?,?,2101,1,1,'MISSING')", (source_id, "restored.jpg", "restored.jpg"))
    result = finalize_asset_retention_cleanup(catalog, asset_id=2101, now_ms=11, zero_location=True)
    assert result["state"] == "CANCELLED_RESTORED"
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2101") is not None
    _seed_asset(catalog, 2102)
    with catalog.write() as connection:
        connection.execute("CREATE TABLE unknown_user_reference(asset_id INTEGER)")
    with pytest.raises(CatalogError, match="not currently safe"):
        begin_asset_retention_cleanup(catalog, asset_id=2102, now_ms=12, zero_location=True)


def test_zero_location_activity_and_restart_scope(api_env) -> None:
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        create_library_retention_run,
        library_retention_preview,
        prepare_library_retention_run_batch,
    )

    catalog = api_env.service.catalog
    _seed_asset(catalog, 2201)
    _seed_asset(catalog, 2202)
    with catalog.write() as connection:
        connection.execute("INSERT INTO jobs(subject_type,subject_id,input_revision,task_type,processor_id,state,run_after,created_at,updated_at) VALUES('asset','2202','r1','semantic','test@1','QUEUED',1,1,1)")
    assert library_retention_preview(catalog)["zero_location_preview"] == {
        "total": 2, "eligible": 1, "protected_or_active": 1,
    }
    created = create_library_retention_run(catalog, mode="MANUAL", cleanup_scope="ZERO_LOCATION")
    assert create_library_retention_run(catalog, mode="MANUAL")["conflict"] is True
    prepare_library_retention_run_batch(catalog, run_id=created["run_id"])
    begin_asset_retention_cleanup(catalog, asset_id=2201, now_ms=int(catalog.now_ms()), zero_location=True)
    assert library_retention_preview(catalog)["zero_location_preview"]["eligible"] == 1
    with catalog.write() as connection:
        connection.execute("UPDATE library_retention_runs SET state='PARTIAL' WHERE run_id=?", (created["run_id"],))
        connection.execute("UPDATE library_retention_run_items SET state='RUNNING',attempt_count=1 WHERE run_id=? AND asset_id=2201", (created["run_id"],))
    from photo_search.app import create_app

    factory = api_env.context._service_factory
    assert api_env.context.close()
    api_env.app = create_app(settings=api_env.settings, service_factory=factory)
    api_env.context.resume_retention_cleanup_after_lock()
    result = _run_retention_to_terminal(api_env, created["run_id"])
    assert result["cleanup_scope"] == "ZERO_LOCATION"
    assert (result["completed_assets"], result["skipped_assets"]) == (1, 1)
    assert result["skipped_human_assets"] == 1
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2202") is not None


def test_unknown_foreign_key_with_arbitrary_name_blocks_orphan_cleanup(api_env) -> None:
    from photo_search.library_retention import library_retention_preview

    catalog = api_env.service.catalog
    _seed_asset(catalog, 2301)
    with catalog.write() as connection:
        connection.execute("CREATE TABLE future_links (target INTEGER REFERENCES ASSETS(asset_id))")
    assert library_retention_preview(catalog)["zero_location_preview"] == {
        "total": 1, "eligible": 0, "protected_or_active": 1,
    }


def test_unknown_cascade_reference_to_derived_row_is_not_deleted(api_env) -> None:
    from photo_search.catalog.errors import CatalogError
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        library_retention_preview,
    )

    catalog = api_env.service.catalog
    _seed_asset(catalog, 2302)
    with catalog.write() as connection:
        connection.execute("INSERT INTO asset_metadata(asset_id,time_source,time_confidence) VALUES(2302,'FILE_MTIME','LOW')")
        connection.execute("CREATE TABLE future_notes (target INTEGER REFERENCES asset_metadata(asset_id) ON DELETE CASCADE, note TEXT)")
        connection.execute("INSERT INTO future_notes VALUES(2302,'manual note')")
    assert library_retention_preview(catalog)["zero_location_preview"]["eligible"] == 0
    with pytest.raises(CatalogError, match="not currently safe"):
        begin_asset_retention_cleanup(catalog, asset_id=2302, now_ms=10, zero_location=True)
    assert catalog.read_one("SELECT note FROM future_notes")[0] == "manual note"
    assert catalog.read_one("SELECT 1 FROM asset_retention_barriers WHERE asset_id=2302") is None


def test_schema48_creation_time_cascades_and_unknown_child_blocks(api_env) -> None:
    from photo_search.library_retention import (
        _schema_reference_issue,
        _tables,
        _unknown_asset_reference_schema,
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "creation-time"
    source_path.mkdir()
    source_id = int(api_env.register_source("creation-time", source_path)["source_id"])
    _seed_retention_eligible(catalog, 2310, source_id, now_ms=130_000_000_000)
    with catalog.write() as connection:
        location_id = connection.execute(
            "SELECT location_id FROM file_locations WHERE asset_id=2310"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO file_location_creation_times(location_id,created_ns) VALUES(?,1)",
            (location_id,),
        )
        assert not _unknown_asset_reference_schema(connection, _tables(connection))
        connection.execute(
            "CREATE TABLE future_creation_notes (target INTEGER REFERENCES "
            "file_location_creation_times(location_id) ON DELETE CASCADE)"
        )
        assert _unknown_asset_reference_schema(connection, _tables(connection))
        assert "future_creation_notes.target" in _schema_reference_issue(connection, _tables(connection))
        connection.execute("DROP TABLE future_creation_notes")
        assert not _unknown_asset_reference_schema(connection, _tables(connection))
    begin_asset_retention_cleanup(catalog, asset_id=2310, now_ms=130_000_000_001)
    result = finalize_asset_retention_cleanup(catalog, asset_id=2310, now_ms=130_000_000_002)
    assert result["state"] == "COMPLETE"
    assert catalog.read_one("SELECT 1 FROM file_location_creation_times WHERE location_id=?", (location_id,)) is None
    with catalog.read_snapshot() as connection:
        assert not connection.execute("PRAGMA foreign_key_check").fetchall()


def test_observation_copy_explains_manual_and_place_protection(api_env) -> None:
    from integration.test_p2_search_documents import add_suggestion
    from photo_search.catalog.errors import CatalogError
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        library_retention_preview,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "observation-copy"
    source_path.mkdir()
    source_id = int(api_env.register_source("observation-copy", source_path)["source_id"])
    now = int(catalog.now_ms())
    for asset_id in (2350, 2351):
        _seed_retention_eligible(catalog, asset_id, source_id, now_ms=now)
    with catalog.write() as connection:
        connection.execute("UPDATE asset_retention_state SET state='OBSERVING' WHERE asset_id IN (2350,2351)")
    add_suggestion(catalog, 2350, display_name="synthetic suggestion")
    with catalog.write() as connection:
        connection.execute("INSERT INTO search_feedback(request_id,search_session_id,asset_id,rank,relevance,created_at) VALUES('feedback-2350','session',2350,1,'RELEVANT',1)")
    items = {item["asset_id"]: item for item in library_retention_preview(catalog)["items"]}
    assert items[2350]["reason"] == "搜索反馈历史"
    assert items[2350]["retention_eligibility"] == "存在受保护记录，手动和自动清理均不可用"
    assert not items[2350]["manual_candidate"]
    assert "手动清理无需等待 30 天" in items[2351]["retention_eligibility"]
    assert "自动清理需等待 30 天" in items[2351]["retention_eligibility"]
    with pytest.raises(CatalogError):
        begin_asset_retention_cleanup(catalog, asset_id=2350, now_ms=now, manual_early=True)
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2350") is not None
    assert begin_asset_retention_cleanup(catalog, asset_id=2351, now_ms=now, manual_early=True)["state"] in {
        "READY_TO_FINALIZE", "WAITING_FOR_VECTOR_DELETE",
    }


def test_zero_location_cleans_only_machine_place_candidates(api_env) -> None:
    from integration.test_p2_search_documents import add_suggestion
    from photo_search.library_retention import (
        _tables,
        _unknown_asset_reference_schema,
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
        library_retention_preview,
    )

    catalog = api_env.service.catalog
    _seed_asset(catalog, 2303)
    _seed_asset(catalog, 2304)
    add_suggestion(catalog, 2303, display_name="synthetic suggestion")
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO place_resolutions(resolution_id,asset_id,geo_fact_id,input_revision,control_revision_seen,"
            "processor_id,dataset_id,dataset_version,config_hash,status,suggestion_revision,created_at) "
            "VALUES('empty-resolution',2304,'empty-fact',?,0,'test','ds-1','1',?,'NO_CANDIDATE',0,5)",
            ("a" * 64, "b" * 64),
        )
    assert library_retention_preview(catalog)["zero_location_preview"]["eligible"] == 2
    with catalog.write() as connection:
        connection.execute("CREATE TABLE future_place_reference(resolution_id TEXT)")
        assert _unknown_asset_reference_schema(connection, _tables(connection))
        connection.execute("DROP TABLE future_place_reference")
        with pytest.raises(sqlite3.IntegrityError, match="safe active retention barrier"):
            connection.execute("INSERT INTO retention_place_cleanup_guard(asset_id) VALUES(2303)")
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute("DELETE FROM place_resolution_candidates WHERE resolution_id='res-2303'")
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute("DELETE FROM place_resolutions WHERE resolution_id='empty-resolution'")
    before_revision = catalog.read_one("SELECT revision FROM place_suggestion_revision")[0]
    for asset_id in (2303, 2304):
        begin_asset_retention_cleanup(catalog, asset_id=asset_id, now_ms=10, zero_location=True)
        assert finalize_asset_retention_cleanup(catalog, asset_id=asset_id, now_ms=11, zero_location=True)["state"] == "COMPLETE"
        assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=?", (asset_id,)) is None
    assert catalog.read_one("SELECT 1 FROM place_resolution_candidates WHERE resolution_id='res-2303'") is None
    assert catalog.read_one("SELECT revision FROM place_suggestion_revision")[0] == before_revision + 1
    assert catalog.read_one("SELECT COUNT(*) FROM retention_place_cleanup_guard")[0] == 0
    with catalog.read_snapshot() as connection:
        assert not connection.execute("PRAGMA foreign_key_check").fetchall()


def test_place_cleanup_preserves_manual_confirmation_and_restored_asset(api_env) -> None:
    from integration.test_p2_search_documents import add_place, add_suggestion, assign
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )

    catalog = api_env.service.catalog
    _seed_asset(catalog, 2360)
    _seed_asset(catalog, 2361)
    add_suggestion(catalog, 2360, display_name="synthetic suggestion")
    place_id = add_place(catalog, kind="city", name="Synthetic")
    assign(catalog, 2360, place_id, operation_id="confirmed-place")
    with catalog.write() as connection:
        connection.execute("UPDATE asset_place_assignments SET origin='CONFIRMED_SUGGESTION',resolution_id='res-2360' WHERE asset_id=2360")
    begin_asset_retention_cleanup(catalog, asset_id=2360, now_ms=10, zero_location=True)
    assert finalize_asset_retention_cleanup(catalog, asset_id=2360, now_ms=11, zero_location=True)["state"] == "COMPLETE"
    assert catalog.read_one("SELECT 1 FROM asset_place_assignments WHERE asset_id=2360") is None
    assert catalog.read_one("SELECT 1 FROM place_resolution_candidates WHERE resolution_id='res-2360'") is None
    begin_asset_retention_cleanup(catalog, asset_id=2361, now_ms=10, zero_location=True)
    assign(catalog, 2361, place_id, operation_id="late-manual-place")
    assert finalize_asset_retention_cleanup(catalog, asset_id=2361, now_ms=11, zero_location=True)["state"] == "COMPLETE"
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2361") is None



def test_place_cleanup_failure_rolls_back_machine_rows_and_guard(api_env) -> None:
    from integration.test_p2_search_documents import add_suggestion
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )

    catalog = api_env.service.catalog
    _seed_asset(catalog, 2362)
    add_suggestion(catalog, 2362, display_name="synthetic suggestion")
    begin_asset_retention_cleanup(catalog, asset_id=2362, now_ms=10, zero_location=True)
    with catalog.write() as connection:
        connection.execute("CREATE TEMP TRIGGER fault_place_cleanup BEFORE DELETE ON main.place_resolutions BEGIN SELECT RAISE(ABORT,'injected failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="injected failure"):
        finalize_asset_retention_cleanup(catalog, asset_id=2362, now_ms=11, zero_location=True)
    assert catalog.read_one("SELECT 1 FROM place_resolution_candidates WHERE resolution_id='res-2362'")
    assert catalog.read_one("SELECT 1 FROM place_resolutions WHERE resolution_id='res-2362'")
    assert catalog.read_one("SELECT COUNT(*) FROM retention_place_cleanup_guard")[0] == 0
    assert catalog.read_one("SELECT state FROM asset_retention_barriers WHERE asset_id=2362")[0] == "ACTIVE"
    with catalog.write() as connection:
        connection.execute("DROP TRIGGER temp.fault_place_cleanup")
    assert finalize_asset_retention_cleanup(catalog, asset_id=2362, now_ms=12, zero_location=True)["state"] == "COMPLETE"


def test_place_cleanup_preserves_manual_history_after_return_to_auto(api_env) -> None:
    from integration.test_p2_search_documents import add_place, add_suggestion, assign
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        library_retention_preview,
    )

    catalog = api_env.service.catalog
    _seed_asset(catalog, 2366)
    add_suggestion(catalog, 2366, display_name="synthetic")
    place_id = add_place(catalog, kind="city", name="Synthetic")
    assign(catalog, 2366, place_id, operation_id="historical-place")
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO asset_place_assignment_history SELECT asset_id,revision,assignment_id,place_id,mode,origin,"
            "manual_lock,resolution_id,'SUPERSEDED',actor,operation_id,created_at,updated_at "
            "FROM asset_place_assignments WHERE asset_id=2366"
        )
        connection.execute("UPDATE asset_place_assignments SET place_id=NULL,mode='AUTO_ALLOWED',origin='NONE',manual_lock=0 WHERE asset_id=2366")
    from photo_search.library_retention import finalize_asset_retention_cleanup
    item = next(item for item in library_retention_preview(catalog)["items"] if item["asset_id"] == 2366)
    assert not item["has_human_or_protected_references"]
    begin_asset_retention_cleanup(catalog, asset_id=2366, now_ms=10, zero_location=True)
    assert finalize_asset_retention_cleanup(catalog, asset_id=2366, now_ms=11, zero_location=True)["state"] == "COMPLETE"
    assert catalog.read_one("SELECT 1 FROM asset_place_assignment_history WHERE asset_id=2366") is None
    assert catalog.read_one("SELECT 1 FROM place_resolution_candidates WHERE resolution_id='res-2366'") is None



def test_place_cleanup_protects_cross_asset_confirmation_reference(api_env) -> None:
    from integration.test_p2_search_documents import add_place, add_suggestion, assign
    from photo_search.catalog.errors import CatalogError
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        library_retention_preview,
    )

    catalog = api_env.service.catalog
    _seed_asset(catalog, 2363)
    _seed_asset(catalog, 2364)
    add_suggestion(catalog, 2363, display_name="synthetic")
    place_id = add_place(catalog, kind="city", name="Synthetic")
    assign(catalog, 2364, place_id, operation_id="cross-reference")
    with catalog.write() as connection:
        connection.execute("UPDATE asset_place_assignments SET origin='CONFIRMED_SUGGESTION',resolution_id='res-2363' WHERE asset_id=2364")
    target = next(item for item in library_retention_preview(catalog)["items"] if item["asset_id"] == 2363)
    assert target["reason"].endswith("地点确认引用")
    with pytest.raises(CatalogError):
        begin_asset_retention_cleanup(catalog, asset_id=2363, now_ms=10, zero_location=True)
    assert catalog.read_one("SELECT 1 FROM place_resolution_candidates WHERE resolution_id='res-2363'")
    assert catalog.read_one("SELECT resolution_id FROM asset_place_assignments WHERE asset_id=2364")[0] == "res-2363"
    with catalog.read_snapshot() as connection:
        for table, index in (("asset_place_assignments", "idx_retention_place_assignment_resolution"),
                             ("asset_place_assignment_history", "idx_retention_place_history_resolution"),
                             ("place_operation_items", "idx_retention_place_operations_asset")):
            column = "asset_id" if table == "place_operation_items" else "resolution_id"
            details = " ".join(str(row[3]) for row in connection.execute(
                f"EXPLAIN QUERY PLAN SELECT 1 FROM {table} WHERE {column}=?", ("test",),
            ))
            assert index in details


def test_automatic_missing_cleanup_removes_machine_place_result(api_env) -> None:
    from integration.test_p2_search_documents import add_suggestion
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "auto-place"
    source_path.mkdir()
    source_id = int(api_env.register_source("auto-place", source_path)["source_id"])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 2365, source_id, now_ms=now)
    add_suggestion(catalog, 2365, display_name="synthetic")
    begin_asset_retention_cleanup(catalog, asset_id=2365, now_ms=now)
    assert finalize_asset_retention_cleanup(catalog, asset_id=2365, now_ms=now + 1, require_expired=True)["state"] == "COMPLETE"
    assert catalog.read_one("SELECT 1 FROM place_resolutions WHERE asset_id=2365") is None


def test_zero_location_manual_person_avatar_blocks_and_revokes_barrier(api_env) -> None:
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
        library_retention_preview,
    )

    catalog = api_env.service.catalog
    for asset_id in (2401, 2402):
        _seed_asset(catalog, asset_id)
    faces = {asset_id: hashlib.sha256(f"orphan-avatar-{asset_id}".encode()).hexdigest()
             for asset_id in (2401, 2402)}
    with catalog.write() as connection:
        for asset_id, face_id in faces.items():
            connection.execute(
                "INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,"
                "location_id,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,"
                "artifact_id,face_revision,created_at,updated_at) "
                "VALUES(?,?,'face-v1','detector',0,?,NULL,'[0,0,10,10]','[]',0.9,100,10,'OK','derived',1,1,1)",
                (face_id, asset_id, f"{asset_id:064x}"),
            )
        connection.execute(
            "INSERT INTO persons(name,name_key,avatar_face_id,revision,created_at,updated_at) "
            "VALUES('封面','nfc1:封面',?,1,1,1)", (faces[2401],),
        )
    preview = library_retention_preview(catalog)
    assert preview["zero_location_preview"] == {"total": 2, "eligible": 2, "protected_or_active": 0}
    begin_asset_retention_cleanup(catalog, asset_id=2401, now_ms=10, zero_location=True)
    assert finalize_asset_retention_cleanup(catalog, asset_id=2401, now_ms=11, zero_location=True)["state"] == "COMPLETE"
    assert catalog.read_one("SELECT avatar_face_id FROM persons WHERE name_key='nfc1:封面'")[0] is None
    begin_asset_retention_cleanup(catalog, asset_id=2402, now_ms=12, zero_location=True)
    with catalog.write() as connection:
        connection.execute("UPDATE persons SET avatar_face_id=? WHERE name_key='nfc1:封面'", (faces[2402],))
    assert finalize_asset_retention_cleanup(catalog, asset_id=2402, now_ms=13, zero_location=True)["state"] == "COMPLETE"
    assert catalog.read_one("SELECT avatar_face_id FROM persons WHERE name_key='nfc1:封面'")[0] is None



def test_zero_location_preserves_person_rename_history_and_replay(api_env) -> None:
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        library_retention_preview,
    )
    from photo_search.persons.operations import rename_person

    catalog = api_env.service.catalog
    _seed_asset(catalog, 2403)
    _seed_asset(catalog, 2404)
    face_id = hashlib.sha256(b"orphan-person-undo").hexdigest()
    other_face_id = hashlib.sha256(b"orphan-unrelated-face").hexdigest()
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,location_id,"
            "bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,artifact_id,face_revision,created_at,updated_at) "
            "VALUES(?,2403,'face-v1','detector',0,?,NULL,'[0,0,10,10]','[]',0.9,100,10,'OK','derived',1,1,1)",
            (face_id, f"{2403:064x}"),
        )
        connection.execute(
            "INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,location_id,"
            "bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,artifact_id,face_revision,created_at,updated_at) "
            "VALUES(?,2404,'face-v1','detector',0,?,NULL,'[0,0,10,10]','[]',0.9,100,10,'OK','derived',1,1,1)",
            (other_face_id, f"{2404:064x}"),
        )
        person_id = int(connection.execute(
            "INSERT INTO persons(revision,created_at,updated_at) VALUES(1,1,1)"
        ).lastrowid)
        connection.execute(
            "INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,revision,created_at,updated_at) "
            "VALUES(?,?,'AUTO','CONFIRMED',1,1,1,1)", (face_id, person_id),
        )
        operation = rename_person(connection, person_id=person_id, name="Family", request_id="orphan-rename",
                                  expected_revision=1, now_ms=100)
    assert library_retention_preview(catalog)["zero_location_preview"]["eligible"] == 2
    begin_asset_retention_cleanup(catalog, asset_id=2403, now_ms=200, zero_location=True)
    from photo_search.library_retention import finalize_asset_retention_cleanup
    assert finalize_asset_retention_cleanup(catalog, asset_id=2403, now_ms=201, zero_location=True)["state"] == "COMPLETE"
    with catalog.write() as connection:
        replay = rename_person(connection, person_id=person_id, name="Family", request_id="orphan-rename",
                               expected_revision=1, now_ms=300)
    assert replay["replayed"] is True and replay["items"] == operation["items"]
    assert catalog.read_one("SELECT 1 FROM faces WHERE face_id=?", (face_id,)) is None
    assert catalog.read_one("SELECT 1 FROM faces WHERE face_id=?", (other_face_id,)) is not None



def test_legacy_undo_records_and_compact_receipt_preserve_replay_and_protection(api_env) -> None:
    from photo_search.catalog.db import Catalog
    from photo_search.catalog.errors import CatalogError
    from photo_search.library_retention import begin_asset_retention_cleanup
    from photo_search.persons.service import PersonService
    from photo_search.places.service import PlaceService

    catalog = api_env.service.catalog
    _seed_asset(catalog, 2410)
    _seed_asset(catalog, 2411)
    face_id = hashlib.sha256(b"legacy-undo-reference").hexdigest()
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,location_id,"
            "bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,artifact_id,face_revision,created_at,updated_at) "
            "VALUES(?,2410,'face-v1','detector',0,?,NULL,'[0,0,10,10]','[]',0.9,100,10,'OK','derived',1,1,1)",
            (face_id, f"{2410:064x}"),
        )
        person = int(connection.execute("INSERT INTO persons(revision,created_at,updated_at) VALUES(1,1,1)").lastrowid)
        connection.execute(
            "INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,revision,created_at,updated_at) "
            "VALUES(?,?,'AUTO','CONFIRMED',1,1,1,1)", (face_id, person),
        )
        second_person = int(connection.execute("INSERT INTO persons(revision,created_at,updated_at) VALUES(1,1,1)").lastrowid)
    persons = PersonService(catalog)
    original = persons.rename(person_id=person, name="旧整理", request_id="old-renamed", expected_revision=1)
    receipt = persons.rename(person_id=second_person, name="旧回执", request_id="old-receipt", expected_revision=1)
    place = PlaceService(catalog).write_assignment(
        asset_id=2411, action="UNASSIGN", target_place_id=None, request_id="old-place", expected_revision=0,
    )
    with catalog.write() as connection:
        rev = int(connection.execute("SELECT MAX(operation_revision) FROM person_operations").fetchone()[0]) + 1
        connection.execute(
            "INSERT INTO person_operations(operation_id,request_id,payload_sha256,type,source_person_ids_json,"
            "target_person_id,state,operation_revision,undo_of_operation_id,catalog_filter_revision,created_at,committed_at) "
            "VALUES('legacy-undo-person','legacy-undo-person',?,'UNDO','[]',?,'COMMITTED',?,?,1,1,1)",
            ("0" * 64, person, rev, original["operation_id"]),
        )
        connection.execute("UPDATE person_operations SET state='UNDONE',undone_by='legacy-undo-person' WHERE operation_id=?", (original["operation_id"],))
        connection.execute(
            "INSERT INTO person_operation_retention(operation_id,expired_at,summary_json,replay_json,item_count,snapshot_bytes,receipt_bytes) "
            "VALUES(?,1,?,?,?,10000,1)",
            (receipt["operation_id"], json.dumps({"c": True, "n": len(receipt["items"]), "p": [second_person], "f": []}),
             json.dumps(receipt["items"]), len(receipt["items"])),
        )
        connection.execute("DELETE FROM person_operation_items WHERE operation_id=?", (receipt["operation_id"],))
        connection.execute(
            "INSERT INTO place_operations(operation_id,request_id,payload_sha256,operation_type,operation_revision,actor,atomic,status,"
            "undo_of_operation_id,catalog_filter_revision,created_at,committed_at) VALUES('legacy-undo-place','legacy-undo-place',?,'UNDO',?,'LOCAL_USER',1,'COMMITTED',?,0,1,1)",
            ("1" * 64, place["operation_revision"] + 1, place["operation_id"]),
        )
        connection.execute("UPDATE place_operations SET status='REVERSED' WHERE operation_id=?", (place["operation_id"],))
    reopened = Catalog.open(catalog.db_path, data_root=catalog.data_root)
    try:
        reopened_persons = PersonService(reopened)
        replay_person = reopened_persons.rename(person_id=person, name="旧整理", request_id="old-renamed", expected_revision=1)
        replay_receipt = reopened_persons.rename(person_id=second_person, name="旧回执", request_id="old-receipt", expected_revision=1)
        replay_place = PlaceService(reopened).write_assignment(
            asset_id=2411, action="UNASSIGN", target_place_id=None, request_id="old-place", expected_revision=0,
        )
        assert replay_person["replayed"] and replay_person["items"] == original["items"]
        assert replay_receipt["replayed"] and replay_receipt["items"] == receipt["items"]
        assert replay_place["replayed"] and replay_place["items"] == place["items"]
        assert replay_person["status"] == "UNDONE"
        assert replay_place["status"] == "REVERSED"
        before_conflicts = tuple(reopened.connection.iterdump())
        with pytest.raises(CatalogError) as person_conflict:
            reopened_persons.rename(person_id=person, name="不同名字", request_id="old-renamed", expected_revision=1)
        assert person_conflict.value.code == "PERSON_IDEMPOTENCY_CONFLICT"
        with pytest.raises(CatalogError) as place_conflict:
            PlaceService(reopened).write_assignment(
                asset_id=2411, action="RESTORE_AUTO", target_place_id=None, request_id="old-place", expected_revision=0,
            )
        assert place_conflict.value.code == "PLACE_IDEMPOTENCY_CONFLICT"
        assert tuple(reopened.connection.iterdump()) == before_conflicts
        assert reopened.read_one("SELECT name FROM persons WHERE person_id=?", (person,))[0] == "旧整理"
        assert reopened.read_one("SELECT mode FROM asset_place_assignments WHERE asset_id=2411")[0] == "MANUAL_UNASSIGNED"
        begin_asset_retention_cleanup(reopened, asset_id=2410, now_ms=300, zero_location=True)
        from photo_search.library_retention import finalize_asset_retention_cleanup
        assert finalize_asset_retention_cleanup(reopened, asset_id=2410, now_ms=301, zero_location=True)["state"] == "COMPLETE"
        assert reopened_persons.rename(person_id=person, name="旧整理", request_id="old-renamed", expected_revision=1)["items"] == original["items"]
        begin_asset_retention_cleanup(reopened, asset_id=2411, now_ms=300, zero_location=True)
        from photo_search.library_retention import finalize_asset_retention_cleanup
        assert finalize_asset_retention_cleanup(reopened, asset_id=2411, now_ms=301, zero_location=True)["state"] == "COMPLETE"
        replay_after = PlaceService(reopened).write_assignment(asset_id=2411, action="UNASSIGN", target_place_id=None, request_id="old-place", expected_revision=0)
        assert replay_after["replayed"] and replay_after["items"] == place["items"]
        assert replay_after["status"] == "REVERSED"
        assert reopened.read_one("PRAGMA integrity_check")[0] == "ok"
        assert not reopened.read_all("PRAGMA foreign_key_check")
    finally:
        reopened.close()

def test_retention_one_click_scans_past_first_preview_page(api_env) -> None:
    from photo_search.library_retention import create_library_retention_run

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-many"
    source_path.mkdir()
    source_id = int(api_env.register_source("many", source_path)["source_id"])
    now = int(catalog.now_ms())
    for asset_id in range(1, 151):
        _seed_retention_eligible(catalog, asset_id, source_id, now_ms=now)
    with catalog.write() as connection:
        connection.executemany(
            "INSERT INTO search_feedback(request_id,search_session_id,asset_id,rank,relevance,created_at) VALUES(?,'session',?,1,'RELEVANT',?)",
            ((f"feedback-{asset_id}", asset_id, now) for asset_id in range(1, 51)),
        )

    created = create_library_retention_run(catalog, mode="MANUAL")
    assert created["state"] == "QUEUED"
    assert api_env.context.retention_cleanup_runner().start(created["run_id"])
    run = _run_retention_to_terminal(api_env, created["run_id"])
    assert run["state"] == "PARTIAL"
    assert run["checked_assets"] == 150
    assert run["completed_assets"] == 100
    assert run["skipped_human_assets"] == 50
    assert catalog.read_one(
        "SELECT COUNT(*) FROM library_retention_run_items WHERE run_id=?", (created["run_id"],)
    )[0] <= 20


def test_retention_one_click_processes_more_than_one_batch(api_env) -> None:
    from photo_search.library_retention import create_library_retention_run

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-sixty-five"
    source_path.mkdir()
    source_id = int(api_env.register_source("sixty-five", source_path)["source_id"])
    now = int(catalog.now_ms())
    for asset_id in range(1, 66):
        _seed_retention_eligible(catalog, asset_id, source_id, now_ms=now)

    created = create_library_retention_run(catalog, mode="MANUAL")
    assert api_env.context.retention_cleanup_runner().start(created["run_id"])
    run = _run_retention_to_terminal(api_env, created["run_id"])
    assert run["state"] == "COMPLETE"
    assert run["checked_assets"] == 65
    assert run["total_assets"] == 65
    assert run["completed_assets"] == 65
    assert run["has_more_candidates"] == 0


def test_retention_runs_reject_cross_mode_reuse_including_partial(api_env) -> None:
    from photo_search.library_retention import (
        create_library_retention_run,
        set_library_retention_automatic,
    )

    catalog = api_env.service.catalog
    set_library_retention_automatic(catalog, enabled=True)
    automatic = create_library_retention_run(catalog, mode="AUTOMATIC")
    with catalog.write() as connection:
        connection.execute(
            "UPDATE library_retention_runs SET state='PARTIAL',has_more_candidates=1,"
            "selection_max_asset_id=1 WHERE run_id=?", (automatic["run_id"],),
        )
        connection.execute(
            "INSERT INTO library_retention_run_candidates(run_id,asset_id) VALUES(?,1)",
            (automatic["run_id"],),
        )
    conflict = create_library_retention_run(catalog, mode="MANUAL")
    assert conflict["conflict"] is True
    assert conflict["code"] == "RUN_IN_PROGRESS"
    assert conflict["run_id"] == automatic["run_id"]
    resumed = create_library_retention_run(catalog, mode="AUTOMATIC")
    assert resumed["run_id"] == automatic["run_id"]
    assert resumed["reused"] is True
    assert resumed["state"] == "QUEUED"


def test_terminal_partial_creates_fresh_run_without_rewriting_old_history(api_env) -> None:
    from photo_search.library_retention import create_library_retention_run

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-terminal-partial"
    source_path.mkdir()
    source_id = int(api_env.register_source("terminal-partial", source_path)["source_id"])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 41, source_id, now_ms=now)
    old = create_library_retention_run(catalog, mode="MANUAL")
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO library_retention_run_items(run_id,asset_id,state,stage,attempt_count,reason) "
            "VALUES(?,41,'FAILED','可恢复失败',3,'old failure')", (old["run_id"],),
        )
        connection.execute(
            "UPDATE library_retention_runs SET state='PARTIAL',selection_after_asset_id=41,"
            "checked_assets=1,total_assets=1,failed_assets=1,has_more_candidates=0 WHERE run_id=?",
            (old["run_id"],),
        )
        connection.execute(
            "DELETE FROM library_retention_run_candidates WHERE run_id=?", (old["run_id"],)
        )

    fresh = create_library_retention_run(catalog, mode="MANUAL")
    assert fresh["run_id"] != old["run_id"]
    assert fresh["state"] == "QUEUED"
    assert tuple(catalog.read_one(
        "SELECT selection_after_asset_id,checked_assets,failed_assets,state FROM library_retention_runs WHERE run_id=?",
        (old["run_id"],),
    )) == (41, 1, 1, "PARTIAL")
    assert catalog.read_one(
        "SELECT COUNT(*) FROM library_retention_run_candidates WHERE run_id=? AND asset_id=41",
        (fresh["run_id"],),
    )[0] == 1
    from photo_search.library_retention import library_retention_run_progress
    old_progress = library_retention_run_progress(catalog, run_id=old["run_id"])
    assert old_progress["has_unsettled_work"] is False


def test_exhausted_partial_batch_settles_once_and_is_not_retried_on_startup(api_env) -> None:
    from photo_search.library_retention import create_library_retention_run

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-exhausted-partial"
    source_path.mkdir()
    source_id = int(api_env.register_source("exhausted-partial", source_path)["source_id"])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 42, source_id, now_ms=now)
    run = create_library_retention_run(catalog, mode="MANUAL")
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO library_retention_run_items(run_id,asset_id,state,stage,attempt_count,reason) "
            "VALUES(?,42,'FAILED','可恢复失败',3,'exhausted')", (run["run_id"],),
        )
        connection.execute(
            "UPDATE library_retention_runs SET state='PARTIAL',checked_assets=0,total_assets=0,"
            "failed_assets=0 WHERE run_id=?", (run["run_id"],),
        )
    resumed = create_library_retention_run(catalog, mode="MANUAL")
    assert resumed["run_id"] == run["run_id"]
    assert resumed["reused"] is True
    assert api_env.context.retention_cleanup_runner().start(run["run_id"])
    settled = _run_retention_to_terminal(api_env, run["run_id"])
    assert settled["state"] == "PARTIAL"
    assert settled["selection_after_asset_id"] == 42
    assert settled["checked_assets"] == 1
    assert settled["failed_assets"] == 1
    assert catalog.read_one(
        "SELECT attempt_count FROM library_retention_run_items WHERE run_id=? AND asset_id=42",
        (run["run_id"],),
    )[0] == 3
    assert create_library_retention_run(catalog, mode="MANUAL")["run_id"] != run["run_id"]


def test_crashed_third_running_attempt_recovers_as_failed(api_env) -> None:
    from photo_search.library_retention import (
        create_library_retention_run,
        prepare_library_retention_run_batch,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-crashed-third-attempt"
    source_path.mkdir()
    source_id = int(api_env.register_source("crashed-third-attempt", source_path)["source_id"])
    _seed_retention_eligible(catalog, 51, source_id, now_ms=int(catalog.now_ms()))
    run = create_library_retention_run(catalog, mode="MANUAL")
    prepare_library_retention_run_batch(catalog, run_id=run["run_id"])
    with catalog.write() as connection:
        connection.execute(
            "UPDATE library_retention_run_items SET state='RUNNING',stage='资格复核',"
            "attempt_count=3,reason='third attempt interrupted' WHERE run_id=? AND asset_id=51",
            (run["run_id"],),
        )

    assert api_env.context.retention_cleanup_runner().start(run["run_id"])
    settled = _run_retention_to_terminal(api_env, run["run_id"])
    item = catalog.read_one(
        "SELECT state,attempt_count,reason FROM library_retention_run_items WHERE run_id=? AND asset_id=51",
        (run["run_id"],),
    )
    assert settled["state"] == "PARTIAL"
    assert settled["checked_assets"] == settled["failed_assets"] == 1
    assert tuple(item) == ("FAILED", 3, "third attempt interrupted")
    assert settled["selection_after_asset_id"] == 51


def test_running_item_below_attempt_limit_recovers_normally(api_env) -> None:
    from photo_search.library_retention import (
        create_library_retention_run,
        prepare_library_retention_run_batch,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-running-recovery"
    source_path.mkdir()
    source_id = int(api_env.register_source("running-recovery", source_path)["source_id"])
    _seed_retention_eligible(catalog, 55, source_id, now_ms=int(catalog.now_ms()))
    run = create_library_retention_run(catalog, mode="MANUAL")
    prepare_library_retention_run_batch(catalog, run_id=run["run_id"])
    with catalog.write() as connection:
        connection.execute(
            "UPDATE library_retention_run_items SET state='RUNNING',stage='资格复核',"
            "attempt_count=2,reason='previous retry' WHERE run_id=? AND asset_id=55",
            (run["run_id"],),
        )

    assert api_env.context.retention_cleanup_runner().start(run["run_id"])
    settled = _run_retention_to_terminal(api_env, run["run_id"])
    assert settled["state"] == "COMPLETE"
    assert settled["completed_assets"] == 1
    assert tuple(catalog.read_one(
        "SELECT state,attempt_count FROM library_retention_run_items WHERE run_id=? AND asset_id=55",
        (run["run_id"],),
    )) == ("COMPLETE", 3)


def test_exhausted_crashed_item_does_not_block_later_asset(api_env) -> None:
    from photo_search.library_retention import (
        create_library_retention_run,
        prepare_library_retention_run_batch,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-crashed-batch"
    source_path.mkdir()
    source_id = int(api_env.register_source("crashed-batch", source_path)["source_id"])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 61, source_id, now_ms=now)
    _seed_retention_eligible(catalog, 62, source_id, now_ms=now)
    run = create_library_retention_run(catalog, mode="MANUAL")
    prepare_library_retention_run_batch(catalog, run_id=run["run_id"])
    with catalog.write() as connection:
        connection.execute(
            "UPDATE library_retention_run_items SET state='RUNNING',stage='资格复核',"
            "attempt_count=3 WHERE run_id=? AND asset_id=61", (run["run_id"],),
        )

    assert api_env.context.retention_cleanup_runner().start(run["run_id"])
    settled = _run_retention_to_terminal(api_env, run["run_id"])
    assert settled["state"] == "PARTIAL"
    assert (settled["checked_assets"], settled["failed_assets"], settled["completed_assets"]) == (2, 1, 1)
    exhausted = catalog.read_one(
        "SELECT state,attempt_count,reason FROM library_retention_run_items WHERE run_id=? AND asset_id=61",
        (run["run_id"],),
    )
    assert tuple(exhausted[:2]) == ("FAILED", 3)
    assert exhausted["reason"] == "尝试次数已耗尽，执行中断"
    assert tuple(catalog.read_one(
        "SELECT state,attempt_count FROM library_retention_run_items WHERE run_id=? AND asset_id=62",
        (run["run_id"],),
    )) == ("COMPLETE", 1)


def test_exhausted_failure_is_not_repeated_or_counted_twice(api_env) -> None:
    import time

    from photo_search.library_retention import create_library_retention_run

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-exhausted-count-once"
    source_path.mkdir()
    source_id = int(api_env.register_source("exhausted-count-once", source_path)["source_id"])
    _seed_retention_eligible(catalog, 71, source_id, now_ms=int(catalog.now_ms()))
    run = create_library_retention_run(catalog, mode="MANUAL")
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO library_retention_run_items(run_id,asset_id,state,stage,attempt_count) "
            "VALUES(?,71,'QUEUED','重启恢复',3)", (run["run_id"],),
        )

    runner = api_env.context.retention_cleanup_runner()
    assert runner.start(run["run_id"])
    first = _run_retention_to_terminal(api_env, run["run_id"])
    assert runner.start(run["run_id"])
    time.sleep(0.05)
    second = catalog.read_one(
        "SELECT checked_assets,failed_assets,completed_assets,state FROM library_retention_runs WHERE run_id=?",
        (run["run_id"],),
    )
    assert tuple(second) == (
        first["checked_assets"], first["failed_assets"], first["completed_assets"], first["state"]
    )
    assert catalog.read_one(
        "SELECT attempt_count,state FROM library_retention_run_items WHERE run_id=? AND asset_id=71",
        (run["run_id"],),
    )[:] == (3, "FAILED")


def test_retention_runner_queues_successor_while_current_worker_finishes() -> None:
    import threading
    import time

    from photo_search.api.retention_runner import RetentionCleanupRunner

    entered = threading.Event()
    release = threading.Event()
    second_started = threading.Event()
    order: list[str] = []
    active = 0
    max_active = 0
    guard = threading.Lock()
    runner = RetentionCleanupRunner(lambda: None)

    def run_one(run_id: str) -> None:
        nonlocal active, max_active
        with guard:
            active += 1
            max_active = max(max_active, active)
            order.append(run_id)
        if run_id == "first":
            entered.set()
            assert release.wait(2)
        else:
            second_started.set()
        with guard:
            active -= 1

    runner._run_one = run_one
    assert runner.start("first")
    assert entered.wait(2)
    assert runner.start("successor")
    assert runner.start("successor")
    release.set()
    assert second_started.wait(2)
    for _ in range(200):
        with runner._lock:
            if runner._thread is None:
                break
        time.sleep(0.005)
    runner.close()
    assert order == ["first", "successor"]
    assert max_active == 1
    assert runner.start("after-close") is False


def test_concurrent_retention_start_requests_keep_one_worker() -> None:
    import threading
    import time

    from photo_search.api.retention_runner import RetentionCleanupRunner

    caller_barrier = threading.Barrier(9)
    entered = threading.Event()
    release = threading.Event()
    calls: list[str] = []
    active = 0
    max_active = 0
    guard = threading.Lock()
    runner = RetentionCleanupRunner(lambda: None)

    def run_one(run_id: str) -> None:
        nonlocal active, max_active
        with guard:
            active += 1
            max_active = max(max_active, active)
            calls.append(run_id)
        entered.set()
        assert release.wait(2)
        with guard:
            active -= 1

    runner._run_one = run_one
    results: list[bool] = []

    def start() -> None:
        caller_barrier.wait()
        results.append(runner.start("same-run"))

    callers = [threading.Thread(target=start) for _ in range(8)]
    for caller in callers:
        caller.start()
    caller_barrier.wait()
    for caller in callers:
        caller.join(2)
    assert all(not caller.is_alive() for caller in callers)
    assert entered.wait(2)
    release.set()
    for _ in range(200):
        with runner._lock:
            if runner._thread is None:
                break
        time.sleep(0.005)
    runner.close()
    assert len(results) == 8 and all(results)
    assert calls == ["same-run", "same-run"]
    assert max_active == 1
    assert runner.start("after-close") is False


def test_three_failed_attempts_finish_partial_and_next_click_retries_only_safe_failure(api_env, monkeypatch) -> None:
    from photo_search.catalog.errors import CatalogError
    from photo_search.library_retention import create_library_retention_run

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-three-failures"
    source_path.mkdir()
    source_id = int(api_env.register_source("three-failures", source_path)["source_id"])
    now = int(catalog.now_ms())
    for asset_id in range(1, 26):
        _seed_retention_eligible(catalog, asset_id, source_id, now_ms=now)

    from photo_search import library_retention
    real_begin = library_retention.begin_asset_retention_cleanup

    def fail_last_asset(current_catalog, *, asset_id, now_ms, manual_early=False, zero_location=False, legacy_policy=False, automatic_authorization=False, automatic_run_id=None):
        if asset_id == 25:
            raise CatalogError("INJECTED_FAILURE", "synthetic retry fault")
        return real_begin(
            current_catalog, asset_id=asset_id, now_ms=now_ms, manual_early=manual_early, zero_location=zero_location,
            legacy_policy=legacy_policy, automatic_authorization=automatic_authorization, automatic_run_id=automatic_run_id,
        )

    first = create_library_retention_run(catalog, mode="MANUAL")
    with monkeypatch.context() as patcher:
        patcher.setattr(library_retention, "begin_asset_retention_cleanup", fail_last_asset)
        assert api_env.context.retention_cleanup_runner().start(first["run_id"])
        first_result = _run_retention_to_terminal(api_env, first["run_id"])

    assert first_result["state"] == "PARTIAL"
    assert first_result["checked_assets"] == 25
    assert first_result["completed_assets"] == 24
    assert first_result["failed_assets"] == 1
    assert first_result["selection_after_asset_id"] == 25
    assert catalog.read_one(
        "SELECT attempt_count,state FROM library_retention_run_items WHERE run_id=? AND asset_id=25",
        (first["run_id"],),
    )[:] == (3, "FAILED")

    second = create_library_retention_run(catalog, mode="MANUAL")
    assert second["run_id"] != first["run_id"]
    assert catalog.read_one(
        "SELECT COUNT(*) FROM library_retention_run_candidates WHERE run_id=?",
        (second["run_id"],),
    )[0] == 1
    assert api_env.context.retention_cleanup_runner().start(second["run_id"])
    second_result = _run_retention_to_terminal(api_env, second["run_id"])
    assert second_result["state"] == "COMPLETE"
    assert second_result["checked_assets"] == 1
    assert second_result["completed_assets"] == 1
    assert tuple(catalog.read_one(
        "SELECT selection_after_asset_id,checked_assets,completed_assets,failed_assets,state "
        "FROM library_retention_runs WHERE run_id=?", (first["run_id"],),
    )) == (25, 25, 24, 1, "PARTIAL")


def test_retention_candidate_cursor_uses_asset_primary_key(api_env) -> None:
    from photo_search.library_retention import create_library_retention_run

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-plan"
    source_path.mkdir()
    source_id = int(api_env.register_source("plan", source_path)["source_id"])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 22, source_id, now_ms=now)
    run = create_library_retention_run(catalog, mode="MANUAL")
    persisted = catalog.read_one(
        "SELECT selection_max_asset_id,selection_cutoff_at_ms FROM library_retention_runs WHERE run_id=?",
        (run["run_id"],),
    )
    plan = catalog.read_all(
        "EXPLAIN QUERY PLAN SELECT asset_id FROM library_retention_run_candidates "
        "WHERE run_id=? AND asset_id>? AND asset_id<=? ORDER BY asset_id LIMIT ?",
        (run["run_id"], 0, persisted["selection_max_asset_id"], 21),
    )
    detail = " ".join(str(row["detail"]) for row in plan).upper()
    assert "COVERING INDEX" in detail and "ASSET_ID>?" in detail

    from photo_search.library_retention import _partial_retention_unsettled_predicate
    resume_plan = catalog.read_all(
        "EXPLAIN QUERY PLAN SELECT r.run_id FROM library_retention_runs r "
        "WHERE r.state='PARTIAL' AND (" + _partial_retention_unsettled_predicate() + ") LIMIT 1",
    )
    resume_detail = " ".join(str(row["detail"]) for row in resume_plan).upper()
    assert "IDX_LIBRARY_RETENTION_RUNS_RESUME" in resume_detail
    assert "SEARCH I" in resume_detail and "SEARCH C" in resume_detail
    assert "TEMP B-TREE" not in resume_detail


def test_retention_click_time_candidates_are_rechecked_after_state_changes(api_env) -> None:
    from photo_search.library_retention import create_library_retention_run

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-changed-after-click"
    source_path.mkdir()
    source_id = int(api_env.register_source("changed-after-click", source_path)["source_id"])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 77, source_id, now_ms=now)
    created = create_library_retention_run(catalog, mode="MANUAL")
    assert catalog.read_one(
        "SELECT COUNT(*) FROM library_retention_run_candidates WHERE run_id=? AND asset_id=77",
        (created["run_id"],),
    )[0] == 1
    with catalog.write() as connection:
        connection.execute("UPDATE source_roots SET status='OFFLINE' WHERE source_id=?", (source_id,))
        connection.execute(
            "UPDATE asset_retention_state SET state='BLOCKED',updated_at_ms=? WHERE asset_id=77",
            (now + 1,),
        )

    assert api_env.context.retention_cleanup_runner().start(created["run_id"])
    run = _run_retention_to_terminal(api_env, created["run_id"])
    assert run["state"] == "PARTIAL"
    assert run["checked_assets"] == 1
    assert run["skipped_assets"] == 1
    assert catalog.read_one(
        "SELECT state FROM library_retention_run_items WHERE run_id=? AND asset_id=77",
        (created["run_id"],),
    )[0] == "SKIPPED"


def test_library_retention_preview_is_bounded_read_only_and_keyset_paged(api_env) -> None:
    catalog = api_env.service.catalog
    path_a, path_b = api_env.tmp_path / "source-a", api_env.tmp_path / "source-b"
    path_a.mkdir()
    path_b.mkdir()
    source_a = api_env.register_source("A", path_a)
    source_b = api_env.register_source("B", path_b)
    a, b = int(source_a["source_id"]), int(source_b["source_id"])
    _seed_asset(catalog, 1, locations=((a, "MISSING"), (b, "PRESENT")))
    _seed_asset(catalog, 2, locations=((a, "MISSING"),))
    _seed_asset(catalog, 3, locations=((a, "MISSING"),))
    for asset_id in range(4, 55):
        _seed_asset(catalog, asset_id)
    with catalog.write() as connection:
        connection.execute("DELETE FROM search_projection_queue WHERE asset_id = 2")
        connection.execute(
            "INSERT INTO jobs(subject_type,subject_id,input_revision,task_type,processor_id,state,run_after,created_at,updated_at) "
            "VALUES('asset','3','r1','semantic','test-v1','QUEUED',1,1,1)"
        )

    before = catalog.connection.total_changes

    async def scenario(client: AsyncClient) -> dict:
        denied = await client.get("/api/v1/storage/library-retention")
        await api_env.authenticate(client)
        first = await client.get("/api/v1/storage/library-retention")
        next_cursor = first.json()["next_cursor"]
        second = await client.get("/api/v1/storage/library-retention", params={"after_asset_id": next_cursor})
        return {"denied": denied, "first": first, "second": second}

    result = api_env.scenario(scenario)
    first, second = result["first"].json(), result["second"].json()
    assert result["denied"].status_code == 401
    assert first["read_only"] is True
    assert first["unknown_reference_schema"] is False
    assert first["counts"] == {
        "missing_locations": 3,
        "assets_without_present": 53,
        "zero_location_assets": 51,
        "assets_with_present_copy": 1,
    }
    rows = first["items"] + second["items"]
    assert len(first["items"]) == 50
    assert len(second["items"]) == 4
    assert len({row["asset_id"] for row in rows}) == 54
    by_id = {row["asset_id"]: row for row in rows}
    assert by_id[1]["classification"] == "已有有效副本"
    assert by_id[1]["has_human_or_protected_references"] is False
    assert by_id[2]["classification"] == "全局无可用位置但证据不足"
    assert "观察期起点未知" in by_id[2]["retention_eligibility"]
    assert by_id[3]["classification"] == "包含人工信息或受保护引用"
    assert by_id[3]["has_human_or_protected_references"] is True
    assert by_id[4]["classification"] == "来源已取消登记/零位置"
    assert by_id[2]["relative_path"] == "asset-2-0.jpg"
    assert all("root_path" not in row for row in rows)
    assert catalog.connection.total_changes == before


def test_library_retention_cleanup_authorization_and_progress_are_persisted(api_env) -> None:
    async def scenario(client: AsyncClient) -> dict:
        await api_env.authenticate(client)
        before = await client.get("/api/v1/storage/library-retention")
        cleanup = await client.post(
            "/api/v1/storage/library-retention/cleanup", json={"confirmed": True},
            headers=api_env.post_headers(api_env.csrf_token),
        )
        assert cleanup.status_code == 200, cleanup.text
        denied = await client.post(
            "/api/v1/storage/library-retention/cleanup", json={"confirmed": False},
            headers=api_env.post_headers(api_env.csrf_token),
        )
        progress = await client.get(
            "/api/v1/storage/library-retention/runs/" + cleanup.json()["run_id"]
        )
        toggle = await client.post(
            "/api/v1/storage/library-retention/automatic", json={"enabled": True, "confirmed": True},
            headers=api_env.post_headers(api_env.csrf_token),
        )
        return {"before": before, "toggle": toggle, "cleanup": cleanup,
                "denied": denied, "progress": progress}

    result = api_env.scenario(scenario)
    assert result["before"].json()["automatic"]["automatic_enabled"] is False
    assert result["toggle"].status_code == 200
    assert result["toggle"].json()["automatic_enabled"] is True
    assert result["cleanup"].status_code == 200
    run = result["cleanup"].json()
    assert run["state"] in {"QUEUED", "RUNNING", "PARTIAL", "COMPLETE"}
    assert result["progress"].json()["run"]["state"] in {"QUEUED", "RUNNING", "PARTIAL", "COMPLETE"}
    assert result["progress"].json()["durable"] is True
    assert result["denied"].status_code in {400, 422}


def test_cleanup_api_reports_closed_runner_and_preserves_queued_run(api_env, monkeypatch) -> None:
    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-closed-runner-api"
    source_path.mkdir()
    source_id = int(api_env.register_source("closed-runner-api", source_path)["source_id"])
    _seed_retention_eligible(catalog, 89, source_id, now_ms=int(catalog.now_ms()))

    class ClosedRunner:
        def start(self, _run_id: str) -> bool:
            return False

    monkeypatch.setattr(api_env.context, "retention_cleanup_runner", lambda: ClosedRunner())

    async def scenario(client: AsyncClient):
        await api_env.authenticate(client)
        return await client.post(
            "/api/v1/storage/library-retention/cleanup", json={"confirmed": True},
            headers=api_env.post_headers(api_env.csrf_token),
        )

    response = api_env.scenario(scenario)
    assert response.status_code == 503
    assert response.json()["code"] == "RETENTION_RUNNER_CLOSED"
    run = catalog.read_one(
        "SELECT run_id,state FROM library_retention_runs ORDER BY created_at_ms DESC LIMIT 1"
    )
    assert run["state"] == "QUEUED"
    assert response.json()["details"] == {"run_id": run["run_id"], "state": "QUEUED"}


def test_library_retention_worker_persists_revalidated_skip(api_env) -> None:
    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "source-worker"
    source_path.mkdir()
    source = api_env.register_source("worker", source_path)
    _seed_retention_eligible(catalog, 17, int(source["source_id"]), now_ms=int(catalog.now_ms()))
    with catalog.write() as connection:
        connection.execute("UPDATE source_roots SET status='OFFLINE' WHERE source_id=?", (int(source["source_id"]),))

    async def scenario(client: AsyncClient) -> dict:
        await api_env.authenticate(client)
        headers = api_env.post_headers(api_env.csrf_token)
        started = await client.post(
            "/api/v1/storage/library-retention/cleanup", json={"confirmed": True}, headers=headers
        )
        assert started.status_code == 200, started.text
        assert started.json().get("state") in {"QUEUED", "RUNNING", "PARTIAL", "COMPLETE"}, started.json()
        run_id = started.json()["run_id"]
        progress = None
        for _ in range(80):
            response = await client.get("/api/v1/storage/library-retention/runs/" + run_id)
            progress = response.json()
            if progress["run"]["state"] not in {"QUEUED", "RUNNING"}:
                break
            await asyncio.sleep(0.025)
        return {"started": started, "progress": progress}

    result = api_env.scenario(scenario)
    progress = result["progress"]
    assert progress["durable"] is True
    assert progress["run"]["state"] == "PARTIAL", progress
    assert progress["run"]["checked_assets"] == 1
    assert progress["run"]["skipped_assets"] == 1
    assert progress["items"][0]["state"] == "SKIPPED"
    assert "相关来源未全部在线" in progress["items"][0]["reason"]


def test_library_retention_resumes_partial_run_after_lock(api_env, monkeypatch) -> None:
    catalog = api_env.service.catalog
    now = int(catalog.now_ms())
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO library_retention_runs(run_id,mode,state,stage,total_assets,created_at_ms,updated_at_ms) "
            "VALUES('resume-manual','MANUAL','PARTIAL','可恢复待继续',1,?,?)", (now, now)
        )
        connection.execute(
            "INSERT INTO library_retention_run_items(run_id,asset_id,state,stage) "
            "VALUES('resume-manual',123,'QUEUED','等待向量删除回执')"
        )

    started: list[str] = []

    class Runner:
        def start(self, run_id: str) -> bool:
            started.append(run_id)
            return True

    monkeypatch.setattr(api_env.context, "retention_cleanup_runner", lambda: Runner())
    api_env.context.resume_retention_cleanup_after_lock()

    run = catalog.read_one(
        "SELECT state FROM library_retention_runs WHERE run_id='resume-manual'"
    )
    assert started == ["resume-manual"]
    assert run["state"] == "QUEUED"


def test_library_retention_preview_fails_closed_on_unknown_reference_table(api_env) -> None:
    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "source-a"
    source_path.mkdir()
    source = api_env.register_source("A", source_path)
    _seed_asset(catalog, 1, locations=((int(source["source_id"]), "MISSING"),))
    with catalog.write() as connection:
        connection.execute("CREATE TABLE future_asset_reference(asset_id INTEGER NOT NULL)")
        connection.execute("INSERT INTO future_asset_reference(asset_id) VALUES(1)")

    async def scenario(client: AsyncClient) -> int:
        await api_env.authenticate(client)
        response = await client.get("/api/v1/storage/library-retention")
        # The normal API schema guard refuses an unregistered catalog table.
        return response.status_code

    assert api_env.scenario(scenario) == 409
    from photo_search.library_retention import library_retention_preview
    result = library_retention_preview(catalog)
    assert result["unknown_reference_schema"] is True
    item = result["items"][0]
    assert item["classification"] == "待核实/受保护"
    assert item["has_human_or_protected_references"] is False
    assert not item["manual_candidate"]
    assert "无法解释" in item["reason"]


def test_zero_location_asset_with_unknown_reference_stays_protected(api_env) -> None:
    from photo_search.library_retention import library_retention_preview

    catalog = api_env.service.catalog
    _seed_asset(catalog, 1)
    with catalog.write() as connection:
        connection.execute("CREATE TABLE future_asset_reference(asset_id INTEGER NOT NULL)")

    result = library_retention_preview(catalog)
    item = result["items"][0]
    assert result["unknown_reference_schema"] is True
    assert item["classification"] == "待核实/受保护"
    assert item["has_human_or_protected_references"] is False
    assert item["manual_candidate"] is False


def test_library_retention_renderer_displays_classification_counts_and_next_page() -> None:
    source = Path("src/photo_search/web/app.js").read_text(encoding="utf-8")
    start = source.index("function renderLibraryRetention()")
    end = source.index("\n  function loadLibraryRetention", start)
    renderer = source[start:end]
    model = {"overview": {"unavailable_media_counts": {"total": 2, "photo": 1, "video": 1, "unknown": 0},
              "unknown_reference_schema": True, "retention_counts": {}, "source_anomalies": []},
             "items": [{"asset_id": 19, "relative_path": "test.mp4", "media_type": "VIDEO", "reason": "受保护",
                        "has_human_or_protected_references": True, "manual_candidate": False, "retention_eligibility": "不能清理"}], "cursor": 20}
    harness = "\n".join([
        f"const state = {{ libraryRetention: {json.dumps(model, ensure_ascii=False)} }};",
        "function n(){return {dataset:{},children:[],appendChild(x){this.children.push(x)},append(...x){this.children.push(...x)},replaceChildren(){this.children=[]}}};",
        "const list=n(), diag=n(); const els={libraryRetentionStatus:n(),libraryRetentionMore:n(),libraryRetentionAnomalies:n()};",
        "const document={createElement:n,getElementById(id){return id==='library-retention-items'?list:diag}};",
        "function text(node,value){node.textContent=value}", renderer, "renderLibraryRetention();",
        "process.stdout.write(JSON.stringify({text:els.libraryRetentionStatus.textContent,hidden:els.libraryRetentionMore.hidden,rows:list.children}));",
    ])
    rendered = json.loads(subprocess.run(["node", "-e", harness], check=True, capture_output=True, text=True, encoding="utf-8").stdout)
    assert "失效记录 2" in rendered["text"] and "视频 1" in rendered["text"]
    assert "数据库兼容性异常" in rendered["text"]
    assert "test.mp4" in json.dumps(rendered["rows"], ensure_ascii=False)
    assert "retentionAsset" not in json.dumps(rendered["rows"], ensure_ascii=False)
    assert rendered["hidden"] is False


def test_unified_and_single_cleanup_require_confirmation() -> None:
    source = Path("src/photo_search/web/app.js").read_text(encoding="utf-8")
    start = source.index("  function startLibraryRetentionCleanup(")
    end = source.index("\n  function setLibraryRetentionAutomatic()", start)
    code = source[start:end]
    script = r'''const assert=require("assert/strict");
let calls=[], accept=false;
const state={}; const els={libraryRetentionStatus:{},libraryRetentionCleanup:{}};
const window={confirm(){return accept;}};
function setStatus(){} function request(url,options){calls.push({url,options});return Promise.resolve({body:{}});}
function loadLibraryRetention(){return Promise.resolve();} function pollLibraryRetentionRun(){return Promise.resolve();} function describe(x){return String(x);}
''' + code + r'''(async()=>{startLibraryRetentionCleanup(); assert.equal(calls.length,0); accept=true;
startLibraryRetentionCleanup(); await Promise.resolve(); assert.deepEqual(calls[0].options.body,{confirmed:true,scope:"UNIFIED"});
startLibraryRetentionCleanup(19); await Promise.resolve(); assert.deepEqual(calls[1].options.body,{confirmed:true,scope:"SINGLE",asset_id:19});
})().catch(e=>{console.error(e);process.exitCode=1;});'''
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr


def test_retention_observation_requires_each_source_and_post_expiry_success(api_env) -> None:
    from photo_search.retention import OBSERVATION_MS, record_successful_source_scan

    catalog = api_env.service.catalog
    source_path_a = api_env.tmp_path / "source-a"
    source_path_b = api_env.tmp_path / "source-b"
    source_path_a.mkdir()
    source_path_b.mkdir()
    source_a = int(api_env.register_source("A", source_path_a)["source_id"])
    source_b = int(api_env.register_source("B", source_path_b)["source_id"])
    _seed_asset(catalog, 901, locations=((source_a, "MISSING"), (source_b, "MISSING")))

    def successful_scan(source_id: int, stamp: int) -> int:
        with catalog.write() as connection:
            scan_id = int(connection.execute(
                "INSERT INTO scan_runs(source_id, started_at, finished_at, state) VALUES(?,?,?,'SUCCEEDED')",
                (source_id, stamp, stamp),
            ).lastrowid)
            connection.execute(
                "UPDATE source_roots SET status='ONLINE', last_successful_scan=? WHERE source_id=?",
                (scan_id, source_id),
            )
            record_successful_source_scan(
                connection, source_id=source_id, scan_id=scan_id, now_ms=stamp,
                baseline_present_assets=1, newly_missing_assets=0,
            )
            return scan_id

    first_a = successful_scan(source_a, 100_000)
    with catalog.read_snapshot() as connection:
        assert connection.execute("SELECT 1 FROM asset_retention_state WHERE asset_id=901").fetchone() is None
    first_b = successful_scan(source_b, 200_000)
    with catalog.read_snapshot() as connection:
        observing = connection.execute("SELECT * FROM asset_retention_state WHERE asset_id=901").fetchone()
        assert observing["state"] == "OBSERVING"
        assert observing["first_missing_at_ms"] == 200_000

    # Rechecking only one source after expiry cannot qualify an asset with a second source.
    successful_scan(source_a, 200_000 + OBSERVATION_MS + 10)
    with catalog.read_snapshot() as connection:
        assert connection.execute("SELECT state FROM asset_retention_state WHERE asset_id=901").fetchone()[0] == "OBSERVING"
    successful_scan(source_b, 200_000 + OBSERVATION_MS + 20)
    with catalog.read_snapshot() as connection:
        eligible = connection.execute("SELECT * FROM asset_retention_state WHERE asset_id=901").fetchone()
        assert eligible["state"] == "ELIGIBLE"
        assert eligible["last_qualified_at_ms"] == 200_000 + OBSERVATION_MS + 20
    assert first_a < first_b


def test_retention_anomaly_threshold_and_review_reset(api_env) -> None:
    from photo_search.retention import (
        is_bulk_missing_anomaly,
        record_successful_source_scan,
        resolve_source_anomaly,
    )

    assert is_bulk_missing_anomaly(baseline_present_assets=12, newly_missing_assets=10)
    assert not is_bulk_missing_anomaly(baseline_present_assets=12, newly_missing_assets=9)
    assert is_bulk_missing_anomaly(baseline_present_assets=1_000, newly_missing_assets=301)
    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "source-a"
    source_path.mkdir()
    source_id = int(api_env.register_source("A", source_path)["source_id"])
    _seed_asset(catalog, 902, locations=((source_id, "MISSING"),))
    with catalog.write() as connection:
        scan_id = int(connection.execute(
            "INSERT INTO scan_runs(source_id, started_at, finished_at, state) VALUES(?,?,?,'SUCCEEDED')",
            (source_id, 1, 2),
        ).lastrowid)
        record_successful_source_scan(
            connection, source_id=source_id, scan_id=scan_id, now_ms=2_000,
            baseline_present_assets=12, newly_missing_assets=10,
        )
        anomaly = connection.execute(
            "SELECT state FROM retention_source_anomalies WHERE source_id=? AND scan_id=?",
            (source_id, scan_id),
        ).fetchone()
        assert anomaly["state"] == "NEEDS_REVIEW"
        assert connection.execute(
            "SELECT state FROM asset_retention_state WHERE asset_id=902"
        ).fetchone()[0] == "BLOCKED"
        assert resolve_source_anomaly(connection, source_id=source_id, scan_id=scan_id, now_ms=3_000)
        state = connection.execute(
            "SELECT state, first_missing_at_ms FROM asset_retention_state WHERE asset_id=902"
        ).fetchone()
        assert tuple(state) == ("BLOCKED", None)


def test_retention_anomaly_api_acknowledges_without_deleting_data(api_env) -> None:
    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "source-a"
    source_path.mkdir()
    source_id = int(api_env.register_source("A", source_path)["source_id"])
    _seed_asset(catalog, 903, locations=((source_id, "MISSING"),))
    with catalog.write() as connection:
        scan_id = int(connection.execute(
            "INSERT INTO scan_runs(source_id, started_at, finished_at, state) VALUES(?,?,?,'SUCCEEDED')",
            (source_id, 1, 2),
        ).lastrowid)
        connection.execute(
            "INSERT INTO retention_source_anomalies(source_id,scan_id,baseline_present_assets,newly_missing_assets,state,created_at_ms) "
            "VALUES(?,?,12,10,'NEEDS_REVIEW',2)",
            (source_id, scan_id),
        )
        connection.execute(
            "INSERT INTO asset_retention_state(asset_id,state,updated_at_ms) VALUES(903,'BLOCKED',2)"
        )

    async def scenario(client: AsyncClient):
        csrf = await api_env.authenticate(client)
        return await client.post(
            f"/api/v1/storage/library-retention/anomalies/{source_id}/{scan_id}/resolve",
            json={}, headers=api_env.post_headers(csrf),
        )

    response = api_env.scenario(scenario)
    assert response.status_code == 200
    assert response.json() == {
        "source_id": source_id,
        "scan_id": scan_id,
        "resolved": True,
        "requires_new_successful_scan": True,
        "deletes_data": False,
    }
    assert catalog.read_one("SELECT asset_id FROM assets WHERE asset_id=903") is not None


def test_library_retention_preview_reference_query_failure_is_protected(api_env, monkeypatch) -> None:
    from photo_search import library_retention

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "source-a"
    source_path.mkdir()
    source = api_env.register_source("A", source_path)
    _seed_asset(catalog, 1, locations=((int(source["source_id"]), "MISSING"),))

    def fail(*_args, **_kwargs):
        raise RuntimeError("injected reference read error")

    monkeypatch.setattr(library_retention, "_human_or_protected", fail)
    result = library_retention.library_retention_preview(catalog)
    item = result["items"][0]
    assert item["classification"] == "待核实/受保护"
    assert item["reason"] == "引用查询失败，按受保护处理"


def test_library_retention_marks_manual_place_faces_hidden_and_collection_refs(api_env) -> None:
    import hashlib

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "source-a"
    source_path.mkdir()
    source = api_env.register_source("A", source_path)
    source_id = int(source["source_id"])
    _seed_asset(catalog, 1, locations=((source_id, "MISSING"),))
    _seed_asset(catalog, 2, locations=((source_id, "MISSING"),))
    _seed_asset(catalog, 3, locations=((source_id, "MISSING"),))
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO place_operations(operation_id,request_id,payload_sha256,operation_type,operation_revision,actor,atomic,status,catalog_filter_revision,created_at,committed_at) "
            "VALUES('op-retention','req-retention',?,'UNASSIGN',1,'LOCAL_USER',1,'COMMITTED',0,1,1)",
            (hashlib.sha256(b"op-retention").hexdigest(),),
        )
        connection.execute(
            "INSERT INTO asset_place_assignments(asset_id,assignment_id,place_id,mode,origin,manual_lock,resolution_id,revision,record_state,actor,operation_id,created_at,updated_at) "
            "VALUES(1,'assignment-1',NULL,'MANUAL_UNASSIGNED','MANUAL',1,NULL,1,'ACTIVE','LOCAL_USER','op-retention',1,1)"
        )
        locations = {
            int(row["asset_id"]): int(row["location_id"])
            for row in connection.execute("SELECT asset_id,location_id FROM file_locations WHERE asset_id IN (2,3)")
        }
        face_ids = {asset_id: hashlib.sha256(f"retention-face-{asset_id}".encode()).hexdigest() for asset_id in (2, 3)}
        for asset_id, face_id in face_ids.items():
            connection.execute(
                "INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,location_id,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,quality_reason,artifact_id,face_revision,created_at,updated_at) "
                "VALUES(?,?, 'face-v1','det',0,?,?,'[0,0,10,10]','[[1,1],[2,2],[3,3],[4,4],[5,5]]',0.9,90,20,'OK',NULL,'face-artifact',1,1,1)",
                (face_id, asset_id, f"{asset_id:064x}", locations[asset_id]),
            )
        connection.execute("INSERT INTO face_inbox_hidden(face_id) VALUES(?)", (face_ids[3],))
        connection.execute(
            "INSERT INTO persons(name,name_key,revision,created_at,updated_at) VALUES('人像','nfc1:人像',1,1,1)"
        )
        person_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
        connection.execute(
            "INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,revision,created_at,updated_at) "
            "VALUES(?,?,'MANUAL','CONFIRMED',1,1,1,1)",
            (face_ids[2], person_id),
        )
    from photo_search.persons.collections import create_collection
    collection = create_collection(catalog, "家庭")["collection"]
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO person_collection_members(collection_id,person_id) VALUES(?,?)",
            (collection["collection_id"], person_id),
        )

    from photo_search.library_retention import library_retention_preview
    result = library_retention_preview(catalog)
    by_id = {row["asset_id"]: row for row in result["items"]}
    assert by_id[1]["classification"] == "全局无可用位置但证据不足"
    assert not by_id[1]["has_human_or_protected_references"]
    assert by_id[2]["classification"] == "全局无可用位置但证据不足"
    assert by_id[2]["has_human_or_protected_references"] is False
    assert by_id[3]["has_human_or_protected_references"] is False


def test_library_retention_protects_index_outbox_and_offline_sources(api_env) -> None:
    import hashlib

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "source-a"
    source_path.mkdir()
    source = api_env.register_source("A", source_path)
    source_id = int(source["source_id"])
    _seed_asset(catalog, 1, locations=((source_id, "MISSING"),))
    _seed_asset(catalog, 2, locations=((source_id, "MISSING"),))
    with catalog.write() as connection:
        connection.execute("DELETE FROM search_projection_queue WHERE asset_id IN (1,2)")
        connection.execute("UPDATE source_roots SET status='OFFLINE' WHERE source_id=?", (source_id,))
        connection.execute(
            "INSERT INTO jobs(subject_type,subject_id,input_revision,task_type,processor_id,state,run_after,created_at,updated_at) "
            "VALUES('asset','1','r1','semantic','test-v1','SUCCEEDED',1,1,1)"
        )
        job_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
        connection.execute(
            "INSERT INTO index_generations(generation_id,space_id,processor_id,dimension,state,is_active,created_at,updated_at) "
            "VALUES('gen-1','space-1','test-v1',2,'PENDING',0,1,1)"
        )
        digest = hashlib.sha256(b"retention-artifact").hexdigest()
        connection.execute(
            "INSERT INTO artifacts(artifact_id,processor_id,input_revision,artifact_type,artifact_revision,media_type,checksum_sha256,byte_size,storage_uri,space_id,dimension,job_id,lifecycle_state,created_at,updated_at) "
            "VALUES('art-1','test-v1','r1','embedding','a1','application/octet-stream',?,8,'artifacts/pending/a','space-1',2,?,'PENDING',1,1)",
            (digest, job_id),
        )
        connection.execute(
            "INSERT INTO index_outbox(event_id,event_type,artifact_id,space_id,asset_id,generation_id,projection_revision,payload_json,payload_checksum,state,attempts,created_at,updated_at) "
            "VALUES('evt-1','UPSERT_VECTOR','art-1','space-1',1,'gen-1',1,'{}',?,'PENDING',0,1,1)",
            (digest,),
        )

    from photo_search.library_retention import library_retention_preview
    result = library_retention_preview(catalog)
    by_id = {row["asset_id"]: row for row in result["items"]}
    assert by_id[1]["classification"] == "全局无可用位置但证据不足"
    assert by_id[1]["has_human_or_protected_references"] is False
    assert by_id[2]["classification"] == "全局无可用位置但证据不足"
    assert "离线" in by_id[2]["reason"]


@pytest.mark.parametrize("with_location", [False, True])
def test_archived_face_soft_anchor_remains_protected_after_face_and_content_change(
    api_env, with_location: bool,
) -> None:
    from photo_search.library_retention import library_retention_preview
    from photo_search.persons.collections import create_collection

    catalog = api_env.service.catalog
    locations = ()
    if with_location:
        source_path = api_env.tmp_path / "source-archive"
        source_path.mkdir()
        source = api_env.register_source("Archived", source_path)
        locations = ((int(source["source_id"]), "MISSING"),)
    for asset_id in (1, 2):
        _seed_asset(catalog, asset_id, locations=locations)
    collection = create_collection(catalog, "Archived faces")["collection"]
    with catalog.write() as connection:
        connection.execute("DELETE FROM search_projection_queue WHERE asset_id IN (1,2)")
        # The archived face has disappeared; preview itself must remain read-only.
        connection.execute(
            "INSERT INTO person_collection_face_members"
            "(collection_id,source_face_id,asset_id,input_revision,created_at) VALUES(?,?,?,?,1)",
            (collection["collection_id"], "f" * 64, 1, "a" * 64),
        )
    before = catalog.connection.total_changes
    result = library_retention_preview(catalog)
    by_id = {row["asset_id"]: row for row in result["items"]}
    assert result["unknown_reference_schema"] is False
    assert by_id[1]["has_human_or_protected_references"] is False
    assert by_id[2]["has_human_or_protected_references"] is False
    if with_location:
        assert by_id[1]["classification"] == "全局无可用位置但证据不足"
    assert catalog.read_one("SELECT 1 FROM person_collection_face_members WHERE asset_id=1")
    assert catalog.connection.total_changes == before


def test_retention_barrier_is_durable_and_blocks_asset_jobs_and_projection(api_env) -> None:
    from photo_search.catalog.errors import ASSET_RETENTION_BLOCKED, LEASE_CONFLICT, CatalogError
    from photo_search.jobs import queue as jobs
    from photo_search.retention import activate_asset_retention_barrier
    from photo_search.search.documents import sync_document

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "barrier-source"
    source_path.mkdir()
    source_id = int(api_env.register_source("barrier", source_path)["source_id"])
    _seed_asset(catalog, 904, locations=((source_id, "MISSING"),))
    with catalog.write() as connection:
        job_id = jobs.enqueue(
            connection,
            subject_type="asset",
            subject_id="904",
            input_revision="sha-904",
            task_type="embedding",
            processor_id="test-embed@1",
            now_ms=10,
        )
        location_id = int(connection.execute(
            "SELECT location_id FROM file_locations WHERE asset_id=904"
        ).fetchone()[0])
        location_job_id = jobs.enqueue(
            connection,
            subject_type="location",
            subject_id=str(location_id),
            input_revision="loc-904",
            task_type="ocr",
            processor_id="test-ocr@1",
            now_ms=10,
        )
        face_id = hashlib.sha256(b"retention-face-904").hexdigest()
        connection.execute(
            "INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,"
            "location_id,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,"
            "quality_reason,artifact_id,face_revision,created_at,updated_at) "
            "VALUES(?,904,'retention-test-v1','retention-detector',0,?,?,'{}','{}',0.9,100,10,'OK',NULL,?,1,1,1)",
            (face_id, "a" * 64, location_id, "retention-face-artifact"),
        )
        face_job_id = jobs.enqueue(
            connection,
            subject_type="face",
            subject_id=face_id,
            input_revision="face-904",
            task_type="face_embedding",
            processor_id="test-face@1",
            now_ms=10,
        )
        connection.execute(
            "INSERT INTO search_projection_queue(asset_id,cause,queued_at) "
            "VALUES(904,'OCR_TEXT_CHANGED',11) ON CONFLICT(asset_id) DO UPDATE "
            "SET cause=excluded.cause,queued_at=excluded.queued_at"
        )
        running = jobs.claim_job(
            connection,
            job_id=job_id,
            worker_id="retention-test",
            now_ms=11,
            lease_seconds=60,
        )

    with catalog.write() as connection:
        barrier_id = activate_asset_retention_barrier(connection, asset_id=904, now_ms=12)
        cancelled = jobs.get_job(connection, job_id)
        assert jobs.get_job(connection, location_job_id).state == jobs.STATE_CANCELLED
        assert jobs.get_job(connection, face_job_id).state == jobs.STATE_CANCELLED
    assert cancelled.state == jobs.STATE_CANCELLED
    assert cancelled.lease_token is None

    with catalog.write() as connection:
        with pytest.raises(CatalogError) as blocked_enqueue:
            jobs.enqueue(
                connection,
                subject_type="asset",
                subject_id="904",
                input_revision="sha-904-v2",
                task_type="ocr",
                processor_id="test-ocr@1",
                now_ms=13,
            )
        assert blocked_enqueue.value.code == ASSET_RETENTION_BLOCKED
        for kind, subject, task in (("location", str(location_id), "ocr"), ("face", face_id, "face_embedding")):
            with pytest.raises(CatalogError) as blocked_child_enqueue:
                jobs.enqueue(
                    connection,
                    subject_type=kind,
                    subject_id=subject,
                    input_revision=f"{kind}-904-after",
                    task_type=task,
                    processor_id="test-child@1",
                    now_ms=13,
                )
            assert blocked_child_enqueue.value.code == ASSET_RETENTION_BLOCKED
        opaque_ids = {
            jobs.enqueue(
                connection,
                subject_type="asset",
                subject_id=subject_id,
                input_revision=f"opaque-{subject_id}",
                task_type="maintenance",
                processor_id="test-opaque@1",
                now_ms=13,
            )
            for subject_id in ("904abc", "00904")
        }
        assert opaque_ids <= {
            int(row["job_id"])
            for row in jobs.claimable_candidates(
                connection,
                now_ms=14,
                processor_ids=None,
                aging_window_ms=60_000,
                limit=10,
                task_types=("maintenance",),
            )
        }
        with pytest.raises(CatalogError) as blocked_claim:
            jobs.claim_job(
                connection,
                job_id=job_id,
                worker_id="stale-worker",
                now_ms=13,
                lease_seconds=60,
            )
        assert blocked_claim.value.code == ASSET_RETENTION_BLOCKED
        for child_job_id in (location_job_id, face_job_id):
            with pytest.raises(CatalogError) as blocked_child_claim:
                jobs.claim_job(
                    connection,
                    job_id=child_job_id,
                    worker_id="stale-child-worker",
                    now_ms=13,
                    lease_seconds=60,
                )
            assert blocked_child_claim.value.code == ASSET_RETENTION_BLOCKED
        with pytest.raises(CatalogError) as stale_submission:
            jobs.validate_submission(
                connection,
                job_id=job_id,
                lease_token=running.lease_token or "",
                now_ms=13,
                input_revision="sha-904",
                processor_id="test-embed@1",
            )
        assert stale_submission.value.code == LEASE_CONFLICT
        assert sync_document(connection, 904, now_ms=14) == "blocked"

    with catalog.read_snapshot() as connection:
        stored = connection.execute(
            "SELECT barrier_id,state FROM asset_retention_barriers WHERE asset_id=904"
        ).fetchone()
        assert stored["barrier_id"] == barrier_id
        assert stored["state"] == "ACTIVE"
        assert connection.execute(
            "SELECT COUNT(*) FROM search_documents WHERE asset_id=904"
        ).fetchone()[0] == 0
        from photo_search.search.documents import catch_up, projection_summary, queue_depth

        assert queue_depth(connection) == 0
        assert projection_summary(connection)["queued_assets"] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM search_projection_queue WHERE asset_id=904"
        ).fetchone()[0] == 1

    projection = catch_up(catalog)
    assert projection["state"] == "SYNCED"
    assert projection["remaining"] == 0
    with catalog.write() as connection:
        # Even a stale direct requeue cannot make an asset job claimable after restart.
        connection.execute(
            "UPDATE jobs SET state='QUEUED',run_after=0,lease_token=NULL,lease_expires_at=NULL,"
            "worker_id=NULL WHERE job_id=?",
            (job_id,),
        )
        assert jobs.claim_next(
            connection,
            worker_id="restart-worker",
            now_ms=20,
            lease_seconds=60,
            task_type="embedding",
        ) is None
        assert jobs.claimable_candidates(
            connection,
            now_ms=20,
            processor_ids=None,
            aging_window_ms=1,
            limit=10,
            task_types=("embedding",),
        ) == []
        connection.execute(
            "UPDATE jobs SET state='CANCELLED',updated_at=20 WHERE job_id=?", (job_id,)
        )


def test_retention_barrier_supports_bounded_synthetic_bulk_and_primary_key_lookups(api_env) -> None:
    from photo_search.retention import activate_asset_retention_barrier

    catalog = api_env.service.catalog
    with catalog.write() as connection:
        connection.executemany(
            "INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) "
            "VALUES(?,?,1,1,'ACTIVE')",
            [
                (asset_id, f"{asset_id:064x}")
                for asset_id in range(20_000, 21_000)
            ],
        )
        for asset_id in range(20_000, 21_000):
            activate_asset_retention_barrier(
                connection, asset_id=asset_id, now_ms=asset_id
            )
        assert connection.execute(
            "SELECT COUNT(*) FROM asset_retention_barriers "
            "WHERE asset_id BETWEEN 20000 AND 20999"
        ).fetchone()[0] == 1_000
        plan = " ".join(
            str(row["detail"])
            for row in connection.execute(
                "EXPLAIN QUERY PLAN SELECT barrier_id FROM asset_retention_barriers "
                "WHERE asset_id=?",
                (20_500,),
            )
        ).upper()
        assert "INTEGER PRIMARY KEY" in plan or "PRIMARY KEY" in plan


def test_retention_asset_protection_and_vector_probes_use_asset_indexes(api_env) -> None:
    connection = api_env.service.catalog.connection
    cases = [
        ("SELECT 1 FROM search_feedback WHERE asset_id=? LIMIT 1", "IDX_RETENTION_SEARCH_FEEDBACK_ASSET"),
        ("SELECT 1 FROM face_detail_batch_assets WHERE asset_id=? AND state IN ('QUEUED','RUNNING') LIMIT 1", "IDX_RETENTION_FACE_DETAIL_ASSET_STATE"),
        ("SELECT 1 FROM face_redetection_groups WHERE asset_id=? LIMIT 1", "IDX_RETENTION_REDETECTION_GROUPS_ASSET"),
        ("SELECT 1 FROM face_redetection_mappings WHERE asset_id=? LIMIT 1", "IDX_RETENTION_REDETECTION_MAPPINGS_ASSET"),
        ("SELECT 1 FROM index_outbox WHERE asset_id=? AND event_type='DELETE_VECTOR' AND state<>'CONFIRMED' LIMIT 1", "IDX_RETENTION_OUTBOX_ASSET_EVENT_STATE"),
        ("SELECT 1 FROM index_entries WHERE asset_id=? LIMIT 1", "IDX_RETENTION_ENTRIES_ASSET"),
        ("SELECT 1 FROM persons WHERE avatar_face_id=? LIMIT 1", "IDX_RETENTION_PERSON_AVATAR"),
        ("SELECT 1 FROM jobs INDEXED BY idx_jobs_subject WHERE subject_type='asset' AND subject_id=? AND state IN ('QUEUED','RUNNING','RETRY_WAIT') LIMIT 1", "IDX_JOBS_SUBJECT"),
    ]
    for sql, index in cases:
        plan = " ".join(str(row["detail"]) for row in connection.execute("EXPLAIN QUERY PLAN " + sql, ("1",))).upper()
        assert index in plan, (sql, plan)


def test_retention_cleanup_waits_for_vectors_then_removes_machine_rows(api_env) -> None:
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "cleanup-source"
    source_path.mkdir()
    source_id = int(api_env.register_source("cleanup", source_path)["source_id"])
    _seed_retention_eligible(catalog, 905, source_id, now_ms=100_000_000_000)
    face_id = hashlib.sha256(b"retention-cleanup-face-905").hexdigest()
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO asset_metadata(asset_id,time_source,time_confidence) "
            "VALUES(905,'FILE_MTIME','LOW')"
        )
        connection.execute(
            "INSERT INTO asset_geo_baidu_coordinates(asset_id,geo_fact_id,input_revision,fact_revision,"
            "latitude,longitude,datum,processor_version,updated_at) "
            "VALUES(905,'synthetic-gps',?,1,30,120,'BAIDU_JSAPI_UNVERIFIED','test@1',1)",
            (f"{905:064x}",),
        )
        baidu_revision = connection.execute("SELECT revision FROM baidu_coordinate_revision").fetchone()[0]
        location_id = int(connection.execute(
            "SELECT location_id FROM file_locations WHERE asset_id=905"
        ).fetchone()[0])
        connection.execute(
            "INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,"
            "location_id,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,"
            "quality_reason,artifact_id,face_revision,created_at,updated_at) "
            "VALUES(?,905,'retention-test-v1','retention-detector',0,?,?,'[10,10,40,40]','{}',0.9,100,10,'OK',NULL,?,1,1,1)",
            (face_id, "a" * 64, location_id, "retention-face-artifact-905"),
        )
        connection.execute(
            "INSERT INTO face_embeddings(face_id,processor_id,space_id,dimension,metric,normalization,"
            "vector_blob,vector_sha256,created_at,updated_at) VALUES(?, 'face-test@1','face:test',1,"
            "'cosine','L2',?,?,1,1)",
            (face_id, b"\x00\x00\x80?", hashlib.sha256(b"\x00\x00\x80?").hexdigest()),
        )
        connection.execute(
            "INSERT INTO face_index_generations(generation_id,space_id,processor_id,spec_revision,"
            "dimension,metric,normalization,state,is_active,created_at,updated_at) "
            "VALUES('retention-face-gen','face:test','face-test@1','retention-test-v1',1,"
            "'cosine','L2','READY',0,1,1)"
        )
        connection.execute(
            "INSERT INTO face_candidates(generation_id,face_id,is_representative,quality_state,"
            "vector_blob,vector_sha256,published_at) VALUES('retention-face-gen',?,0,'OK',?,?,1)",
            (face_id, b"\x00\x00\x80?", hashlib.sha256(b"\x00\x00\x80?").hexdigest()),
        )
        connection.execute(
            "INSERT INTO face_index_entries(generation_id,face_id,artifact_id,confirmation_revision,"
            "confirmed_at,state) VALUES('retention-face-gen',?,'retention-face-artifact-905',1,1,'CONFIRMED')",
            (face_id,),
        )
        connection.execute(
            "INSERT INTO face_index_outbox(event_id,event_type,face_id,space_id,generation_id,"
            "projection_revision,payload_json,payload_checksum,state,attempts,created_at,updated_at) "
            "VALUES('retention-face-event-905','UPSERT_FACE',?,'face:test','retention-face-gen',1,"
            "'{}',?, 'PENDING',0,1,1)",
            (face_id, hashlib.sha256(b"{}").hexdigest()),
        )
        person_id = int(connection.execute(
            "INSERT INTO persons(name,name_key,revision,created_at,updated_at) VALUES(NULL,NULL,1,1,1)"
        ).lastrowid)
        connection.execute(
            "INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,"
            "revision,created_at,updated_at) VALUES(?,?,'AUTO','CONFIRMED',0.9,1,1,1)",
            (face_id, person_id),
        )

    started = begin_asset_retention_cleanup(catalog, asset_id=905, now_ms=100_000_000_001)
    assert started["state"] == "READY_TO_FINALIZE"
    completed = finalize_asset_retention_cleanup(catalog, asset_id=905, now_ms=100_000_000_002)
    assert completed["state"] == "COMPLETE"
    with catalog.read_snapshot() as connection:
        assert connection.execute("SELECT 1 FROM assets WHERE asset_id=905").fetchone() is None
        assert connection.execute("SELECT 1 FROM file_locations WHERE asset_id=905").fetchone() is None
        assert connection.execute("SELECT 1 FROM asset_metadata WHERE asset_id=905").fetchone() is None
        assert connection.execute("SELECT 1 FROM asset_geo_baidu_coordinates WHERE asset_id=905").fetchone() is None
        assert connection.execute("SELECT revision FROM baidu_coordinate_revision").fetchone()[0] == baidu_revision + 1
        assert connection.execute("SELECT 1 FROM faces WHERE asset_id=905").fetchone() is None
        assert connection.execute("SELECT 1 FROM face_person_links WHERE face_id=?", (face_id,)).fetchone() is None
        assert connection.execute("SELECT 1 FROM face_embeddings WHERE face_id=?", (face_id,)).fetchone() is None
        assert connection.execute("SELECT 1 FROM face_candidates WHERE face_id=?", (face_id,)).fetchone() is None
        assert connection.execute("SELECT 1 FROM face_index_outbox WHERE face_id=?", (face_id,)).fetchone() is None
        barrier = connection.execute(
            "SELECT state,media_sha256,face_crop_keys_json FROM asset_retention_barriers WHERE asset_id=905"
        ).fetchone()
        assert barrier[0] == "COMPLETE"
        assert barrier[1] == f"{905:064x}"
        from photo_search.media.face_crop import crop_key, parse_bbox
        assert json.loads(barrier[2]) == [
            crop_key(face_id=face_id, box=parse_bbox("[10,10,40,40]"), sha256=barrier[1])
        ]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_retention_releases_barrier_if_human_data_appears_during_cleanup(api_env) -> None:
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "cleanup-human-race"
    source_path.mkdir()
    source_id = int(api_env.register_source("human-race", source_path)["source_id"])
    _seed_retention_eligible(catalog, 908, source_id, now_ms=100_000_000_000)
    begin_asset_retention_cleanup(catalog, asset_id=908, now_ms=100_000_000_001, manual_early=True)
    with catalog.write() as connection:
        connection.execute("INSERT INTO search_feedback(request_id,search_session_id,asset_id,rank,relevance,created_at) VALUES('feedback-908','session',908,1,'RELEVANT',1)")
    result = finalize_asset_retention_cleanup(catalog, asset_id=908, now_ms=100_000_000_003)
    assert result["state"] == "BLOCKED_RECHECK"
    assert "搜索反馈历史" in result["blockers"]
    assert catalog.read_one(
        "SELECT COUNT(*) FROM asset_retention_barriers WHERE asset_id=908 AND state='ACTIVE'"
    )[0] == 0


def test_finalize_retention_keeps_active_barrier_for_offline_source(api_env) -> None:
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "cleanup-offline-finalize"
    source_path.mkdir()
    source_id = int(api_env.register_source("offline-finalize", source_path)["source_id"])
    _seed_retention_eligible(catalog, 914, source_id, now_ms=100_000_000_000)
    begin_asset_retention_cleanup(catalog, asset_id=914, now_ms=100_000_000_001, manual_early=True)
    with catalog.write() as connection:
        connection.execute("UPDATE source_roots SET status='OFFLINE' WHERE source_id=?", (source_id,))

    result = finalize_asset_retention_cleanup(catalog, asset_id=914, now_ms=100_000_000_002)
    assert result["state"] == "BLOCKED_RECHECK"
    assert any("来源" in reason for reason in result["blockers"])
    assert catalog.read_one(
        "SELECT 1 FROM asset_retention_barriers WHERE asset_id=914 AND state='ACTIVE'"
    ) is not None
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=914") is not None


def test_automatic_finalize_rechecks_new_observation_period(api_env) -> None:
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )
    from photo_search.retention import (
        invalidate_source_retention_evidence,
        record_successful_source_scan,
    )

    catalog = api_env.service.catalog
    root = api_env.tmp_path / "automatic-new-observation"
    root.mkdir()
    source_id = int(api_env.register_source("automatic-new-observation", root)["source_id"])
    now = 100_000_000_000
    _seed_retention_eligible(catalog, 2410, source_id, now_ms=now)
    begin_asset_retention_cleanup(catalog, asset_id=2410, now_ms=now + 1)
    # Exercise the real invalidated-scan and subsequent successful-scan path.
    with catalog.write() as connection:
        invalidate_source_retention_evidence(connection, source_id=source_id, now_ms=now + 2)
        scan_id = int(connection.execute(
            "INSERT INTO scan_runs(source_id,started_at,finished_at,state) VALUES(?,?,?,'SUCCEEDED')",
            (source_id, now + 3, now + 3),
        ).lastrowid)
        connection.execute("UPDATE source_roots SET last_successful_scan=? WHERE source_id=?", (scan_id, source_id))
        record_successful_source_scan(connection, source_id=source_id, scan_id=scan_id, now_ms=now + 3,
                                      baseline_present_assets=0, newly_missing_assets=0)
    assert catalog.read_one("SELECT state FROM asset_retention_state WHERE asset_id=2410")[0] == "OBSERVING"
    result = finalize_asset_retention_cleanup(catalog, asset_id=2410, now_ms=now + 3, require_expired=True)
    assert result["state"] == "BLOCKED_RECHECK"
    assert any("30 天" in reason for reason in result["blockers"])
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=2410") is not None
    assert catalog.read_one("SELECT state FROM asset_retention_barriers WHERE asset_id=2410")[0] == "ACTIVE"


def test_retry_revokes_active_barrier_when_human_favorite_appears(api_env) -> None:
    import hashlib

    from photo_search.library_retention import begin_asset_retention_cleanup

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "cleanup-human-retry"
    source_path.mkdir()
    source_id = int(api_env.register_source("human-retry", source_path)["source_id"])
    now = 100_000_000_000
    _seed_retention_eligible(catalog, 913, source_id, now_ms=now)
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO jobs(subject_type,subject_id,input_revision,task_type,processor_id,state,run_after,created_at,updated_at) "
            "VALUES('asset','913','r1','semantic','retention-test@1','SUCCEEDED',1,1,1)"
        )
        job_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
        connection.execute(
            "INSERT INTO index_generations(generation_id,space_id,processor_id,dimension,state,is_active,created_at,updated_at) "
            "VALUES('retention-human-gen','retention-human-space','retention-test@1',2,'READY',1,1,1)"
        )
        digest = hashlib.sha256(b"retention-human-retry").hexdigest()
        connection.execute(
            "INSERT INTO artifacts(artifact_id,processor_id,input_revision,artifact_type,artifact_revision,media_type,checksum_sha256,byte_size,storage_uri,space_id,dimension,job_id,lifecycle_state,created_at,updated_at) "
            "VALUES('retention-human-artifact','retention-test@1','r1','embedding','a1','application/octet-stream',?,8,'artifacts/pending/retention-human','retention-human-space',2,?,'PENDING',1,1)",
            (digest, job_id),
        )
        connection.execute(
            "INSERT INTO index_entries(space_id,asset_id,generation_id,artifact_id,confirmation_revision,confirmed_at,state) "
            "VALUES('retention-human-space',913,'retention-human-gen','retention-human-artifact',1,1,'CONFIRMED')"
        )

    started = begin_asset_retention_cleanup(catalog, asset_id=913, now_ms=now + 1, manual_early=True)
    assert started["state"] in {"READY_TO_FINALIZE", "WAITING_FOR_VECTOR_DELETE"}
    with catalog.write() as connection:
        connection.execute("INSERT INTO search_feedback(request_id,search_session_id,asset_id,rank,relevance,created_at) VALUES('feedback-913','session',913,1,'RELEVANT',1)")

    retried = begin_asset_retention_cleanup(catalog, asset_id=913, now_ms=now + 3, manual_early=True)
    assert retried["state"] == "CANCELLED_PROTECTED"
    assert "搜索反馈历史" in retried["blockers"]
    with catalog.read_snapshot() as connection:
        assert connection.execute("SELECT 1 FROM search_feedback WHERE asset_id=913").fetchone() is not None
        assert connection.execute(
            "SELECT 1 FROM asset_retention_barriers WHERE asset_id=913 AND state='ACTIVE'"
        ).fetchone() is None
        assert connection.execute(
            "SELECT 1 FROM index_outbox WHERE asset_id=913 AND event_type='DELETE_VECTOR'"
        ).fetchone() is None
        assert connection.execute(
            "SELECT 1 FROM index_entries WHERE asset_id=913 AND state='PENDING_REPAIR'"
        ).fetchone() is not None
        assert connection.execute(
            "SELECT 1 FROM index_outbox WHERE asset_id=913 AND event_type='UPSERT_VECTOR' AND state<>'CONFIRMED'"
        ).fetchone() is not None


def test_retention_cleanup_allows_explicit_early_confirmation_but_keeps_human_data(api_env) -> None:
    from photo_search.catalog.errors import ASSET_RETENTION_BLOCKED, CatalogError
    from photo_search.library_retention import begin_asset_retention_cleanup

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "early-cleanup-source"
    source_path.mkdir()
    source_id = int(api_env.register_source("early-cleanup", source_path)["source_id"])
    early_now = 110_000_000_000
    _seed_retention_eligible(catalog, 906, source_id, now_ms=early_now)
    with catalog.write() as connection:
        connection.execute(
            "UPDATE asset_retention_state SET first_missing_at_ms=?,state='OBSERVING' "
            "WHERE asset_id=906",
            (early_now - 24 * 60 * 60 * 1000,),
        )
    started = begin_asset_retention_cleanup(
        catalog, asset_id=906, now_ms=early_now + 1, manual_early=True
    )
    assert started["state"] == "READY_TO_FINALIZE"

    _seed_retention_eligible(catalog, 907, source_id, now_ms=120_000_000_000)
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO search_feedback(request_id,search_session_id,asset_id,rank,relevance,created_at) VALUES('feedback-907','session',907,1,'RELEVANT',1)"
        )
    with pytest.raises(CatalogError) as blocked:
        begin_asset_retention_cleanup(catalog, asset_id=907, now_ms=120_000_000_001)
    assert blocked.value.code == ASSET_RETENTION_BLOCKED
    assert catalog.read_one(
        "SELECT COUNT(*) FROM asset_retention_barriers WHERE asset_id=907"
    )[0] == 0
    assert catalog.read_one("SELECT COUNT(*) FROM search_feedback WHERE asset_id=907")[0] == 1


def test_new_automatic_authorization_rechecks_old_manual_active_barrier(api_env) -> None:
    from photo_search.catalog.errors import ASSET_RETENTION_BLOCKED, CatalogError
    from photo_search.library_retention import begin_asset_retention_cleanup

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-manual-to-automatic"
    source_path.mkdir()
    source_id = int(api_env.register_source("manual-to-automatic", source_path)["source_id"])
    now = 160_000_000_000
    _seed_retention_eligible(catalog, 911, source_id, now_ms=now)
    with catalog.write() as connection:
        connection.execute(
            "UPDATE asset_retention_state SET first_missing_at_ms=?,state='OBSERVING' WHERE asset_id=911",
            (now - 24 * 60 * 60 * 1000,),
        )

    manual = begin_asset_retention_cleanup(
        catalog, asset_id=911, now_ms=now + 1, manual_early=True
    )
    barrier_before = catalog.read_one(
        "SELECT barrier_id,state FROM asset_retention_barriers WHERE asset_id=911"
    )
    assert manual["state"] in {"READY_TO_FINALIZE", "WAITING_FOR_VECTOR_DELETE"}
    assert barrier_before["state"] == "ACTIVE"
    with pytest.raises(CatalogError) as blocked:
        begin_asset_retention_cleanup(
            catalog, asset_id=911, now_ms=now + 2, manual_early=False
        )
    assert blocked.value.code == ASSET_RETENTION_BLOCKED
    assert "30 天观察期或到期后来源复核未完成" in blocked.value.details["blockers"]
    barrier_after = catalog.read_one(
        "SELECT barrier_id,state FROM asset_retention_barriers WHERE asset_id=911"
    )
    assert tuple(barrier_after) == tuple(barrier_before)
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=911") is not None


def test_existing_manual_barrier_is_cancelled_when_copy_is_restored_before_retry(api_env) -> None:
    from photo_search.library_retention import begin_asset_retention_cleanup

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "retention-restore-before-retry"
    source_path.mkdir()
    source_id = int(api_env.register_source("restore-before-retry", source_path)["source_id"])
    now = 170_000_000_000
    _seed_retention_eligible(catalog, 912, source_id, now_ms=now)
    begin_asset_retention_cleanup(catalog, asset_id=912, now_ms=now + 1, manual_early=True)
    with catalog.write() as connection:
        connection.execute("UPDATE file_locations SET availability='PRESENT' WHERE asset_id=912")

    result = begin_asset_retention_cleanup(
        catalog, asset_id=912, now_ms=now + 2, manual_early=False
    )
    assert result["state"] == "CANCELLED_RESTORED"
    assert catalog.read_one(
        "SELECT 1 FROM asset_retention_barriers WHERE asset_id=912"
    ) is None
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=912") is not None


def test_retention_cleanup_rejects_evidence_from_another_source_scan(api_env) -> None:
    from photo_search.catalog.errors import ASSET_RETENTION_BLOCKED, CatalogError
    from photo_search.library_retention import begin_asset_retention_cleanup

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "evidence-source"
    other_path = api_env.tmp_path / "evidence-other-source"
    source_path.mkdir()
    other_path.mkdir()
    source_id = int(api_env.register_source("evidence-source", source_path)["source_id"])
    other_source_id = int(api_env.register_source("evidence-other-source", other_path)["source_id"])
    _seed_retention_eligible(catalog, 910, source_id, now_ms=150_000_000_000)
    with catalog.write() as connection:
        other_scan = int(connection.execute(
            "INSERT INTO scan_runs(source_id,started_at,finished_at,state,error) "
            "VALUES(?,?,?,'SUCCEEDED',NULL)",
            (other_source_id, 1, 2),
        ).lastrowid)
        connection.execute(
            "UPDATE asset_retention_source_evidence SET scan_id=? WHERE asset_id=910 AND source_id=?",
            (other_scan, source_id),
        )

    with pytest.raises(CatalogError) as blocked:
        begin_asset_retention_cleanup(catalog, asset_id=910, now_ms=150_000_000_001)
    assert blocked.value.code == ASSET_RETENTION_BLOCKED
    assert "来源缺少匹配的成功失效复核证据" in blocked.value.details["blockers"]
    assert catalog.read_one(
        "SELECT COUNT(*) FROM asset_retention_barriers WHERE asset_id=910"
    )[0] == 0


def test_retention_cleanup_cancels_if_a_copy_is_restored_before_finalize(api_env) -> None:
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "restore-before-finalize-source"
    source_path.mkdir()
    source_id = int(api_env.register_source("restore-before-finalize", source_path)["source_id"])
    _seed_retention_eligible(catalog, 908, source_id, now_ms=130_000_000_000)
    begin_asset_retention_cleanup(catalog, asset_id=908, now_ms=130_000_000_001)
    with catalog.write() as connection:
        connection.execute(
            "UPDATE file_locations SET availability='PRESENT' WHERE asset_id=908"
        )
    result = finalize_asset_retention_cleanup(catalog, asset_id=908, now_ms=130_000_000_002)
    assert result["state"] == "CANCELLED_RESTORED"
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=908") is not None
    assert catalog.read_one(
        "SELECT 1 FROM asset_retention_barriers WHERE asset_id=908"
    ) is None


def test_retention_cleanup_database_failure_rolls_back_and_retries(api_env) -> None:
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )

    catalog = api_env.service.catalog
    source_path = api_env.tmp_path / "cleanup-retry-source"
    source_path.mkdir()
    source_id = int(api_env.register_source("cleanup-retry", source_path)["source_id"])
    _seed_retention_eligible(catalog, 909, source_id, now_ms=140_000_000_000)
    begin_asset_retention_cleanup(catalog, asset_id=909, now_ms=140_000_000_001)
    with catalog.write() as connection:
        connection.execute(
            "CREATE TEMP TRIGGER reject_asset_cleanup BEFORE DELETE ON assets "
            "WHEN OLD.asset_id=909 BEGIN SELECT RAISE(ABORT,'injected cleanup failure'); END"
        )
    with pytest.raises(Exception, match="injected cleanup failure"):
        finalize_asset_retention_cleanup(catalog, asset_id=909, now_ms=140_000_000_002)
    assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=909") is not None
    assert catalog.read_one(
        "SELECT state FROM asset_retention_barriers WHERE asset_id=909"
    )[0] == "ACTIVE"
    with catalog.write() as connection:
        connection.execute("DROP TRIGGER reject_asset_cleanup")
    assert finalize_asset_retention_cleanup(catalog, asset_id=909, now_ms=140_000_000_003)["state"] == "COMPLETE"
