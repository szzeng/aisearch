"""P1-01 D-level: real temp fixtures, interruption, late submit and CLI contract."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from photo_search.api.runner import ScanRunner
from photo_search.catalog import schema
from photo_search.catalog.errors import (
    CATALOG_UNREADABLE,
    DATA_ROOT_INSIDE_SOURCE,
    DISK_SPACE_INSUFFICIENT,
    PATH_KEY_COLLISION,
    SOURCE_OFFLINE,
    SOURCE_OVERLAP,
    STALE_LEASE,
    CatalogError,
)
from photo_search.catalog.paths import path_key
from photo_search.ingestion import scanner
from photo_search.ingestion.scanner import (
    FileObservation,
    ScanInterrupted,
    check_path_key_collisions,
)
from photo_search.ingestion.service import CatalogService
from photo_search.jobs import queue as jobs

PROJECT_ROOT = Path(__file__).resolve().parents[2]

#: Wall clock the fixtures compare their ``mtime`` against (P1-02 stability window).
#: Fixtures written by ``_write`` are one hour old, so they are quiet immediately; a test
#: that wants a "still being written" file passes ``age_ms=0`` and drives the wall clock
#: through ``Harness.wall.advance`` instead of sleeping for real.
WALL_BASE_MS = time.time_ns() // 1_000_000
QUIET_AGE_MS = 3_600_000


class Clock:
    def __init__(self, start: int = 1_000_000) -> None:
        self.ms = start

    def __call__(self) -> int:
        return self.ms

    def advance(self, delta_ms: int) -> None:
        self.ms += delta_ms


class WallClock(Clock):
    """Wall-clock stand-in: the scanner compares file ``mtime`` against this, not leases."""


class Usage:
    def __init__(self, free: int) -> None:
        self.total = 10**12
        self.used = 0
        self.free = free


@dataclass
class Harness:
    service: CatalogService
    clock: Clock
    wall: WallClock
    data_root: Path


@pytest.fixture()
def harness(tmp_path: Path):
    clock = Clock()
    wall = WallClock(WALL_BASE_MS)
    data_root = tmp_path / "PhotoSearchData"
    service = CatalogService.open(
        data_root=data_root,
        clock=clock,
        lease_seconds=60,
        wall_clock_ms=wall,
        stability_sleep=wall.advance,
    )
    try:
        yield Harness(service=service, clock=clock, wall=wall, data_root=data_root)
    finally:
        service.close()


def _write(path: Path, payload: bytes, *, age_ms: int = QUIET_AGE_MS) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    stamp = (WALL_BASE_MS - age_ms) * 1_000_000
    os.utime(path, ns=(stamp, stamp))
    return path


def _locations(harness: Harness, source_id: int = 1) -> list[dict]:
    rows = harness.service.catalog.read_all(
        "SELECT location_id, relative_path, path_key, asset_id, size, mtime_ns, "
        "last_seen_scan_id, availability FROM file_locations WHERE source_id = ? "
        "ORDER BY path_key",
        (source_id,),
    )
    return [dict(row) for row in rows]


def _asset_id(harness: Harness, relative_path: str) -> int | None:
    return next(
        row["asset_id"] for row in _locations(harness) if row["relative_path"] == relative_path
    )


def _scan_row(harness: Harness, scan_id: int) -> dict:
    row = harness.service.catalog.read_one(
        "SELECT scan_id, source_id, started_at, finished_at, state, error FROM scan_runs "
        "WHERE scan_id = ?",
        (scan_id,),
    )
    return dict(row)


def _jobs(harness: Harness) -> list[dict]:
    rows = harness.service.catalog.read_all(
        "SELECT job_id, subject_id, state, attempts, progress, lease_token, last_error_code "
        "FROM jobs ORDER BY job_id"
    )
    return [dict(row) for row in rows]


def _make_junction(link: Path, target: Path) -> bool:
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.returncode == 0 and link.exists()


def test_scan_records_identity_for_hard_fixtures(harness: Harness, tmp_path: Path) -> None:
    source_root = tmp_path / "照片 库"
    long_dir = source_root / "照片 子目录" / ("long-segment-0123456789" * 6)
    long_file = long_dir / "c 图片.jpg"
    # The fixture must exercise real long-path semantics, not a short ASCII path.
    assert len(str(long_file)) > 220
    _write(source_root / "a.jpg", b"AAAA")
    _write(source_root / "b.jpg", b"AAAA")
    _write(long_file, b"CCCC")
    # Registration depends on the allowed image path, not successful decoding.
    _write(source_root / "empty.jpg", b"")
    _write(source_root / "invalid.jpg", b"not an image")
    read_only = _write(source_root / "readonly.jpg", b"RO")
    os.chmod(read_only, stat.S_IREAD)
    try:
        registered = harness.service.register_source(display_name="照片库", root_path=source_root)
        assert Path(registered["root_path"]) == source_root
        assert registered["status"] == "ONLINE"
        assert registered["last_successful_scan"] is None

        outcome = harness.service.run_scan(registered["source_id"])

        assert outcome["state"] == "SUCCEEDED"
        assert outcome["files_seen"] == 6
        assert outcome["locations_missing"] == 0
        assert outcome["locations_pending_content"] == 0
        assert outcome["reused_scan_request"] is False
        counts = harness.service.counts(source_id=registered["source_id"])
        assert counts["locations"] == 6
        assert counts["locations_present"] == 6
        assert counts["assets"] == 5
        assert counts["scans"] == 1
        assert counts["jobs"] == 1

        shared = _asset_id(harness, "a.jpg")
        assert shared is not None
        assert _asset_id(harness, "b.jpg") == shared
        assert any(row["relative_path"].endswith("c 图片.jpg") for row in _locations(harness))
        assert _asset_id(harness, "empty.jpg") is not None
        assert _asset_id(harness, "invalid.jpg") is not None
        assert _asset_id(harness, "readonly.jpg") is not None

        os.replace(source_root / "a.jpg", source_root / "renamed.jpg")
        second = harness.service.run_scan(registered["source_id"])
        assert second["state"] == "SUCCEEDED"
        assert second["scan_id"] == 2
        assert _asset_id(harness, "renamed.jpg") == shared
        assert _asset_id(harness, "a.jpg") == shared
        assert _scan_row(harness, 2)["state"] == "SUCCEEDED"
        assert harness.service.get_source(registered["source_id"])["last_successful_scan"] == 2
        renamed_counts = harness.service.counts(source_id=registered["source_id"])
        assert renamed_counts["locations"] == 7
        assert renamed_counts["locations_missing"] == 1
        assert renamed_counts["assets"] == 5

        (source_root / "b.jpg").unlink()
        third = harness.service.run_scan(registered["source_id"])
        assert third["locations_missing"] == 1
        final_counts = harness.service.counts(source_id=registered["source_id"])
        assert final_counts["locations"] == 7
        assert final_counts["locations_present"] == 5
        assert final_counts["locations_missing"] == 2
        assert final_counts["assets"] == 5
        assert harness.service.get_source(registered["source_id"])["last_successful_scan"] == 3
        assert [job["state"] for job in _jobs(harness)] == ["SUCCEEDED"] * 3
    finally:
        os.chmod(read_only, stat.S_IWRITE | stat.S_IREAD)


def test_retention_evidence_commits_with_scan_and_resets_on_offline_failure(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search import retention

    root = tmp_path / "retention-source"
    photo = _write(root / "a.jpg", b"RETENTION")
    source_id = harness.service.register_source(display_name="retention", root_path=root)["source_id"]
    assert harness.service.run_scan(source_id)["state"] == "SUCCEEDED"
    asset_id = _asset_id(harness, "a.jpg")
    assert asset_id is not None
    photo.unlink()

    def fail_evidence_write(*args, **kwargs):
        raise RuntimeError("injected retention write failure")

    monkeypatch.setattr(retention, "record_successful_source_scan", fail_evidence_write)
    with pytest.raises(RuntimeError, match="injected retention write failure"):
        harness.service.run_scan(source_id)

    # Reconciliation, scan success and retention evidence share one transaction.
    assert _locations(harness)[0]["availability"] == "PRESENT"
    assert _scan_row(harness, 2)["state"] == "RUNNING"
    assert harness.service.catalog.read_one(
        "SELECT 1 FROM asset_retention_source_evidence WHERE asset_id=?", (asset_id,)
    ) is None

    monkeypatch.undo()
    # The interrupted final transaction leaves the job RUNNING; let its normal lease expire
    # before exercising the production takeover/retry path.
    harness.clock.advance(60_001)
    assert harness.service.run_scan(source_id)["state"] == "SUCCEEDED"
    with harness.service.catalog.read_snapshot() as connection:
        evidence = connection.execute(
            "SELECT scan_id FROM asset_retention_source_evidence WHERE asset_id=? AND source_id=?",
            (asset_id, source_id),
        ).fetchone()
        state = connection.execute(
            "SELECT state, first_missing_at_ms FROM asset_retention_state WHERE asset_id=?",
            (asset_id,),
        ).fetchone()
    assert evidence["scan_id"] == 2
    assert state["state"] == "OBSERVING"

    moved = tmp_path / "retention-source-offline"
    os.replace(root, moved)
    with pytest.raises(CatalogError) as error:
        harness.service.run_scan(source_id)
    assert error.value.code == SOURCE_OFFLINE
    with harness.service.catalog.read_snapshot() as connection:
        blocked = connection.execute(
            "SELECT state, first_missing_at_ms FROM asset_retention_state WHERE asset_id=?",
            (asset_id,),
        ).fetchone()
        evidence_count = connection.execute(
            "SELECT COUNT(*) FROM asset_retention_source_evidence WHERE asset_id=?", (asset_id,)
        ).fetchone()[0]
    assert tuple(blocked) == ("BLOCKED", None)
    assert evidence_count == 0


def test_source_registration_rejects_overlap_and_the_data_root(
    harness: Harness, tmp_path: Path
) -> None:
    with pytest.raises(CatalogError) as data_root_error:
        harness.service.register_source(display_name="data", root_path=harness.data_root)
    assert data_root_error.value.code == DATA_ROOT_INSIDE_SOURCE

    with pytest.raises(CatalogError) as container_error:
        harness.service.register_source(display_name="container", root_path=tmp_path)
    assert container_error.value.code == DATA_ROOT_INSIDE_SOURCE

    root = tmp_path / "library"
    (root / "2020").mkdir(parents=True)
    first = harness.service.register_source(display_name="library", root_path=root)
    assert first["status"] == "ONLINE"

    with pytest.raises(CatalogError) as child_error:
        harness.service.register_source(display_name="child", root_path=root / "2020")
    assert child_error.value.code == SOURCE_OVERLAP
    assert child_error.value.details["existing_source_id"] == first["source_id"]

    with pytest.raises(CatalogError) as same_error:
        harness.service.register_source(display_name="same", root_path=root)
    assert same_error.value.code == SOURCE_OVERLAP

    inner = tmp_path / "outer" / "inner"
    inner.mkdir(parents=True)
    harness.service.register_source(display_name="inner", root_path=inner)
    with pytest.raises(CatalogError) as parent_error:
        harness.service.register_source(display_name="outer", root_path=tmp_path / "outer")
    assert parent_error.value.code == SOURCE_OVERLAP
    assert harness.service.counts()["sources"] == 2


def test_offline_source_blocks_the_scan_without_missing_marks(
    harness: Harness, tmp_path: Path
) -> None:
    root = tmp_path / "photos"
    _write(root / "a.jpg", b"AAAA")
    _write(root / "b.jpg", b"BBBB")
    source_id = harness.service.register_source(display_name="photos", root_path=root)["source_id"]
    assert harness.service.run_scan(source_id)["state"] == "SUCCEEDED"

    moved = tmp_path / "photos-moved"
    os.replace(root, moved)
    with pytest.raises(CatalogError) as error:
        harness.service.run_scan(source_id)
    assert error.value.code == SOURCE_OFFLINE

    blocked = _scan_row(harness, 2)
    assert blocked["state"] == "BLOCKED"
    assert blocked["finished_at"] is None
    assert json.loads(blocked["error"])["code"] == SOURCE_OFFLINE
    source = harness.service.get_source(source_id)
    assert source["status"] == "OFFLINE"
    assert source["last_successful_scan"] == 1
    blocked_counts = harness.service.counts(source_id=source_id)
    assert blocked_counts["locations_present"] == 2
    assert blocked_counts["locations_missing"] == 0
    jobs_after_block = _jobs(harness)
    assert [job["state"] for job in jobs_after_block] == ["SUCCEEDED", "BLOCKED"]
    assert jobs_after_block[1]["attempts"] == 0
    assert jobs_after_block[1]["lease_token"] is None

    requested = harness.service.start_scan(source_id)
    assert requested["reused"] is True
    assert requested["scan_id"] == 2
    assert requested["state"] == "BLOCKED"
    assert _scan_row(harness, 2)["state"] == "BLOCKED"

    os.replace(moved, root)
    resumed = harness.service.run_scan(source_id)
    assert resumed["scan_id"] == 2
    assert resumed["state"] == "SUCCEEDED"
    assert resumed["reused_scan_request"] is True
    assert harness.service.get_source(source_id)["last_successful_scan"] == 2
    assert harness.service.counts()["scans"] == 2


def test_interrupted_scan_resumes_after_restart_without_duplicate_jobs(
    harness: Harness, tmp_path: Path
) -> None:
    root = tmp_path / "library"
    for index in range(5):
        _write(root / f"photo-{index}.jpg", b"CONTENT-%d" % index)
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]

    with pytest.raises(ScanInterrupted):
        harness.service.run_scan(source_id, interrupt_after=2)

    interrupted = _scan_row(harness, 1)
    assert interrupted["state"] == "RUNNING"
    assert interrupted["finished_at"] is None
    jobs_after_interrupt = _jobs(harness)
    assert len(jobs_after_interrupt) == 1
    assert jobs_after_interrupt[0]["state"] == "RUNNING"
    assert jobs_after_interrupt[0]["attempts"] == 0
    assert jobs_after_interrupt[0]["lease_token"] is not None
    # P1-02 phases: the whole streamed enumeration is a positive observation, while only
    # the files whose content was confirmed may hold an asset binding.
    partial = harness.service.counts(source_id=source_id)
    assert partial["locations"] == 5
    assert partial["locations_pending_content"] == 3
    assert partial["assets"] == 2
    assert partial["scans"] == 1
    bound = {row["relative_path"]: row for row in _locations(harness)}
    assert bound["photo-0.jpg"]["asset_id"] is not None
    assert bound["photo-1.jpg"]["asset_id"] is not None
    assert all(bound[f"photo-{index}.jpg"]["asset_id"] is None for index in (2, 3, 4))
    assert 0.0 < jobs_after_interrupt[0]["progress"] < 1.0

    harness.service.close()
    harness.clock.advance(61_000)
    restarted = CatalogService.open(
        data_root=harness.data_root,
        clock=harness.clock,
        lease_seconds=60,
        wall_clock_ms=harness.wall,
        stability_sleep=harness.wall.advance,
    )
    try:
        outcome = restarted.run_scan(source_id)
        assert outcome["scan_id"] == 1
        assert outcome["state"] == "SUCCEEDED"
        assert outcome["reused_scan_request"] is True
        assert outcome["files_seen"] == 5
        assert outcome["locations_missing"] == 0
        assert outcome["locations_pending_content"] == 0
        final_counts = restarted.counts(source_id=source_id)
        assert final_counts["locations"] == 5
        assert final_counts["assets"] == 5
        assert final_counts["scans"] == 1
        assert final_counts["jobs"] == 1
        final_job = restarted.catalog.read_one("SELECT state, attempts, progress FROM jobs")
        assert final_job["state"] == "SUCCEEDED"
        assert final_job["attempts"] == 1
        assert final_job["progress"] == 1.0
    finally:
        restarted.close()


def test_expired_lease_result_is_refused_and_recovered_later(
    harness: Harness, tmp_path: Path
) -> None:
    root = tmp_path / "library"
    _write(root / "a.jpg", b"AAAA")
    _write(root / "b.jpg", b"BBBB")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]

    with pytest.raises(CatalogError) as error:
        harness.service.run_scan(source_id, lease_seconds=0)
    assert error.value.code == STALE_LEASE
    late = _scan_row(harness, 1)
    assert late["state"] == "RUNNING"
    assert late["finished_at"] is None
    assert harness.service.get_source(source_id)["last_successful_scan"] is None
    late_counts = harness.service.counts(source_id=source_id)
    # C2 B1: an executor without a live lease must not leave any new persistent result.
    assert late_counts["locations"] == 0
    assert late_counts["assets_total"] == 0
    assert late_counts["locations_missing"] == 0
    assert _jobs(harness)[0]["state"] == "RUNNING"

    harness.clock.advance(1)
    recovered = harness.service.run_scan(source_id)
    assert recovered["state"] == "SUCCEEDED"
    assert recovered["scan_id"] == 1
    assert harness.service.counts(source_id=source_id)["locations_present"] == 2
    job = _jobs(harness)[0]
    assert job["state"] == "SUCCEEDED"
    assert job["attempts"] == 1
    assert harness.service.get_source(source_id)["last_successful_scan"] == 1


def test_positive_writes_require_a_live_submission(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C2 B1: no persistent scan result may be written without a qualified execution."""
    root = tmp_path / "library"
    _write(root / "a.jpg", b"AAAA")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    calls = {"count": 0}
    real_validate = jobs.validate_submission

    def refuse_first(connection, **kwargs):
        if connection is not harness.service.catalog.connection:
            return real_validate(connection, **kwargs)
        calls["count"] += 1
        if calls["count"] == 1:
            raise CatalogError("PROCESSOR_MISMATCH", "simulated unqualified execution")
        return real_validate(connection, **kwargs)

    monkeypatch.setattr(scanner.jobs, "validate_submission", refuse_first)
    with pytest.raises(CatalogError) as error:
        harness.service.run_scan(source_id)
    assert error.value.code == "PROCESSOR_MISMATCH"
    assert calls["count"] == 1
    counts = harness.service.counts(source_id=source_id)
    assert counts["locations"] == 0
    assert counts["assets_total"] == 0
    assert _scan_row(harness, 1)["state"] == "RUNNING"

    calls["count"] = 0
    monkeypatch.setattr(scanner.jobs, "validate_submission", real_validate)
    harness.clock.advance(61_000)
    harness.service.run_scan(source_id)
    assert harness.service.counts(source_id=source_id)["locations"] == 1


def test_content_binding_requires_a_live_submission(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C2 B1: the asset upsert + binding transaction is gated before it writes.

    P1-02 order for one file: #1 enumeration observation, #2 content-pass observation,
    #3 asset upsert + bind, #4 final success transaction. Refusing #3 keeps the streamed
    observation but must not create an asset.
    """
    root = tmp_path / "library"
    _write(root / "a.jpg", b"AAAA")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    calls = {"count": 0}
    real_validate = jobs.validate_submission

    def refuse_binding(connection, **kwargs):
        if connection is not harness.service.catalog.connection:
            return real_validate(connection, **kwargs)
        calls["count"] += 1
        if calls["count"] == 3:
            raise CatalogError("STALE_INPUT_REVISION", "simulated revision change")
        return real_validate(connection, **kwargs)

    monkeypatch.setattr(scanner.jobs, "validate_submission", refuse_binding)
    with pytest.raises(CatalogError) as error:
        harness.service.run_scan(source_id)
    assert error.value.code == "STALE_INPUT_REVISION"
    assert calls["count"] == 3
    counts = harness.service.counts(source_id=source_id)
    assert counts["locations"] == 1
    assert counts["locations_pending_content"] == 1
    assert counts["assets_total"] == 0
    assert _scan_row(harness, 1)["state"] == "RUNNING"


def test_input_change_during_hashing_discards_the_stale_hash(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C2 B4: a hash taken before a change is discarded, never bound to the location."""
    root = tmp_path / "library"
    target = _write(root / "a.jpg", b"ORIGINAL")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    real_hash = scanner.sha256_file
    mutated = {"done": False}

    def hashing_mutator(path: Path, **kwargs) -> str:
        digest = real_hash(path, **kwargs)
        if path.name == "a.jpg" and not mutated["done"]:
            mutated["done"] = True
            target.write_bytes(b"REPLACED-CONTENT")
        return digest

    monkeypatch.setattr(scanner, "sha256_file", hashing_mutator)
    outcome = harness.service.run_scan(source_id)

    assert outcome["state"] == "SUCCEEDED"
    assert outcome["unstable_retries"] == 1
    assert outcome["locations_pending_content"] == 0
    locations = _locations(harness)
    assert len(locations) == 1
    asset = harness.service.catalog.read_one(
        "SELECT sha256, byte_size FROM assets WHERE asset_id = ?", (locations[0]["asset_id"],)
    )
    assert asset["sha256"] == hashlib.sha256(b"REPLACED-CONTENT").hexdigest()
    assert asset["byte_size"] == len(b"REPLACED-CONTENT")
    assert harness.service.counts()["assets_total"] == 1


def test_long_scan_renews_its_lease_before_it_expires(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C2 B1: the per-write qualification must not be lost by a slow multi-file scan."""
    root = tmp_path / "library"
    for index in range(6):
        _write(root / f"photo-{index}.jpg", b"CONTENT-%d" % index)
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    real_hash = scanner.sha256_file

    def slow_hash(path: Path, **kwargs) -> str:
        harness.clock.advance(600)
        return real_hash(path, **kwargs)

    monkeypatch.setattr(scanner, "sha256_file", slow_hash)
    outcome = harness.service.run_scan(source_id, lease_seconds=1)

    assert outcome["state"] == "SUCCEEDED"
    assert outcome["files_seen"] == 6
    job = _jobs(harness)[0]
    assert job["state"] == "SUCCEEDED"
    assert job["attempts"] == 0
    assert harness.service.counts(source_id=source_id)["locations_present"] == 6


def test_only_begin_immediate_sqlite_busy_is_classified_as_scan_contention() -> None:
    busy = CatalogError(
        CATALOG_UNREADABLE,
        "busy",
        details={"phase": "begin_immediate", "sqlite_errorcode": sqlite3.SQLITE_BUSY},
    )
    extended_busy = CatalogError(
        CATALOG_UNREADABLE,
        "busy snapshot",
        details={
            "phase": "begin_immediate",
            "sqlite_errorcode": sqlite3.SQLITE_BUSY_SNAPSHOT,
        },
    )
    commit_busy = CatalogError(
        CATALOG_UNREADABLE,
        "commit busy",
        details={"phase": "commit", "sqlite_errorcode": sqlite3.SQLITE_BUSY},
    )
    corruption = CatalogError(
        CATALOG_UNREADABLE,
        "corrupt",
        details={"phase": "begin_immediate", "sqlite_errorcode": sqlite3.SQLITE_CORRUPT},
    )

    assert scanner.is_scan_begin_busy(busy)
    assert scanner.is_scan_begin_busy(extended_busy)
    assert not scanner.is_scan_begin_busy(commit_busy)
    assert not scanner.is_scan_begin_busy(corruption)


def test_runner_resumes_scan_after_sustained_external_write_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Committed scan progress survives a drain-like lock longer than BEGIN's retry budget."""
    data_root = tmp_path / "PhotoSearchData"
    library = tmp_path / "library"
    _write(library / "existing.jpg", b"already-confirmed")

    def service_factory() -> CatalogService:
        service = CatalogService.open(
            data_root=data_root,
            lease_seconds=30,
            retry_backoff_ms=5,
        )
        service.catalog.connection.execute("PRAGMA busy_timeout=50")
        return service

    setup = service_factory()
    try:
        source_id = setup.register_source(display_name="library", root_path=library)["source_id"]
        setup.run_scan(source_id)
        before = setup.counts(source_id=source_id)
        database_path = setup.catalog.db_path
    finally:
        setup.close()

    for index in range(3):
        _write(library / f"new-{index}.jpg", f"new-content-{index}".encode())

    entered = threading.Event()
    continue_scan = threading.Event()
    real_process = scanner._ScanRun.process
    paused = False

    def pause_processing(self: scanner._ScanRun, *, root: Path, total: int) -> None:
        nonlocal paused
        if not paused:
            paused = True
            entered.set()
            assert continue_scan.wait(timeout=10), "test did not release the scan"
        real_process(self, root=root, total=total)

    monkeypatch.setattr(scanner._ScanRun, "process", pause_processing)
    runner = ScanRunner(service_factory)
    external = sqlite3.connect(database_path, isolation_level=None, timeout=0.1)
    try:
        assert runner.submit(source_id)
        assert entered.wait(timeout=10), "scan did not reach content processing"
        external.execute("BEGIN IMMEDIATE")
        probe = sqlite3.connect(database_path, isolation_level=None, timeout=0.01)
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                probe.execute("BEGIN IMMEDIATE")
        finally:
            probe.close()
        continue_scan.set()
        # Three 50 ms SQLite waits plus the finite retry backoff total ~300 ms. Releasing
        # shortly after that point lets the durable RETRY_WAIT transition commit.
        time.sleep(0.75)
        external.execute("COMMIT")
        assert runner.wait_idle(timeout=20), "runner did not finish its bounded recovery"
        state = runner.state()
        assert state.last is not None
        assert state.last.state == "SUCCEEDED"

        check = service_factory()
        try:
            counts = check.counts(source_id=source_id)
            assert counts["assets_total"] == before["assets_total"] + 3
            assert counts["locations_present"] == before["locations_present"] + 3
            assert counts["locations_pending_content"] == 0
            assert counts["scans"] == 2
            scan = check.catalog.read_one(
                "SELECT state FROM scan_runs WHERE source_id=? ORDER BY scan_id DESC LIMIT 1",
                (source_id,),
            )
            assert scan["state"] == "SUCCEEDED"
            jobs_rows = check.catalog.read_all(
                "SELECT state, attempts FROM jobs WHERE task_type='catalog_scan' "
                "AND subject_id=(SELECT CAST(MAX(scan_id) AS TEXT) FROM scan_runs WHERE source_id=?)",
                (source_id,),
            )
            assert len(jobs_rows) == 1
            assert jobs_rows[0]["state"] == "SUCCEEDED"
            assert jobs_rows[0]["attempts"] == 1, dict(jobs_rows[0])
        finally:
            check.close()
    finally:
        continue_scan.set()
        if external.in_transaction:
            external.execute("ROLLBACK")
        external.close()
        runner.close(timeout=10)


def test_persistent_instability_requeues_instead_of_succeeding(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C2 B4: unstable input must not be reported as a complete successful scan."""
    root = tmp_path / "library"
    target = _write(root / "a.jpg", b"ORIGINAL")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    real_hash = scanner.sha256_file
    state = {"grow": True, "writes": 0}

    def always_changing(path: Path, **kwargs) -> str:
        digest = real_hash(path, **kwargs)
        if path.name == "a.jpg" and state["grow"]:
            state["writes"] += 1
            target.write_bytes(b"X" * (8 + state["writes"]))
        return digest

    monkeypatch.setattr(scanner, "sha256_file", always_changing)
    with pytest.raises(CatalogError) as error:
        harness.service.run_scan(source_id)

    assert error.value.code == "INPUT_UNSTABLE"
    unstable = _scan_row(harness, 1)
    assert unstable["state"] == "RUNNING"
    assert unstable["finished_at"] is None
    job = _jobs(harness)[0]
    assert job["state"] == "RETRY_WAIT"
    assert job["attempts"] == 1
    assert job["last_error_code"] == "INPUT_UNSTABLE"
    assert job["lease_token"] is None
    assert harness.service.get_source(source_id)["last_successful_scan"] is None
    counts = harness.service.counts(source_id=source_id)
    assert counts["locations_missing"] == 0
    assert counts["locations_pending_content"] == 1
    assert counts["scans"] == 1

    state["grow"] = False
    harness.clock.advance(harness.service.retry_backoff_ms)
    recovered = harness.service.run_scan(source_id)

    assert recovered["scan_id"] == 1
    assert recovered["state"] == "SUCCEEDED"
    assert recovered["reused_scan_request"] is True
    assert recovered["locations_pending_content"] == 0
    final_counts = harness.service.counts(source_id=source_id)
    assert final_counts["locations"] == 1
    assert final_counts["locations_pending_content"] == 0
    assert final_counts["locations_missing"] == 0
    assert final_counts["scans"] == 1
    assert harness.service.get_source(source_id)["last_successful_scan"] == 1


def _set_max_attempts(harness: Harness, job_id: int, value: int) -> None:
    with harness.service.catalog.write() as connection:
        connection.execute("UPDATE jobs SET max_attempts = ? WHERE job_id = ?", (value, job_id))


def test_expired_lease_exhaustion_fails_job_and_scan_on_the_production_path(
    harness: Harness, tmp_path: Path
) -> None:
    """C2 F1: the real execute_scan path must persist the terminal state, not roll it back."""
    root = tmp_path / "library"
    _write(root / "a.jpg", b"AAAA")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    requested = harness.service.start_scan(source_id)
    _set_max_attempts(harness, requested["job_id"], 1)

    with pytest.raises(CatalogError) as stale:
        harness.service.run_scan(source_id, lease_seconds=0)
    assert stale.value.code == "STALE_LEASE"
    assert _jobs(harness)[0]["state"] == "RUNNING"

    harness.clock.advance(1)
    with pytest.raises(CatalogError) as error:
        harness.service.run_scan(source_id)

    assert error.value.code == "RETRY_EXHAUSTED"
    job = _jobs(harness)[0]
    assert job["state"] == "FAILED"
    assert job["attempts"] == 1
    assert job["lease_token"] is None
    assert job["last_error_code"] == "LEASE_EXPIRED"
    scan = _scan_row(harness, 1)
    assert scan["state"] == "FAILED"
    assert scan["finished_at"] is not None
    assert json.loads(scan["error"])["code"] == "RETRY_EXHAUSTED"
    assert harness.service.get_source(source_id)["last_successful_scan"] is None

    with harness.service.catalog.write() as connection:
        with pytest.raises(CatalogError) as terminal:
            jobs.claim_job(
                connection,
                job_id=job["job_id"],
                worker_id="worker-2",
                now_ms=harness.clock(),
                lease_seconds=60,
            )
        assert terminal.value.code == "INVALID_STATE_TRANSITION"

    fresh = harness.service.start_scan(source_id)
    assert fresh["scan_id"] == 2
    assert fresh["reused"] is False
    assert harness.service.counts()["jobs"] == 2


def test_unstable_input_ceiling_fails_job_and_scan_together(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C2 F1: retry exhaustion must not leave job FAILED while the scan_run stays RUNNING."""
    root = tmp_path / "library"
    target = _write(root / "a.jpg", b"ORIGINAL")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    requested = harness.service.start_scan(source_id)
    _set_max_attempts(harness, requested["job_id"], 1)
    real_hash = scanner.sha256_file
    state = {"writes": 0}

    def always_changing(path: Path, **kwargs) -> str:
        digest = real_hash(path, **kwargs)
        if path.name == "a.jpg":
            state["writes"] += 1
            target.write_bytes(b"X" * (8 + state["writes"]))
        return digest

    monkeypatch.setattr(scanner, "sha256_file", always_changing)
    with pytest.raises(CatalogError) as error:
        harness.service.run_scan(source_id)

    assert error.value.code == "RETRY_EXHAUSTED"
    assert error.value.details["reason_code"] == "INPUT_UNSTABLE"
    job = _jobs(harness)[0]
    assert job["state"] == "FAILED"
    assert job["attempts"] == 1
    assert job["last_error_code"] == "INPUT_UNSTABLE"
    assert job["lease_token"] is None
    scan = _scan_row(harness, 1)
    assert scan["state"] == "FAILED"
    assert scan["finished_at"] is not None
    assert json.loads(scan["error"])["code"] == "INPUT_UNSTABLE"
    counts = harness.service.counts(source_id=source_id)
    assert counts["locations_missing"] == 0
    assert counts["locations_pending_content"] == 1
    assert harness.service.get_source(source_id)["last_successful_scan"] is None


def test_scheduler_fails_an_exhausted_scan_job_and_syncs_the_scan_run(
    harness: Harness, tmp_path: Path
) -> None:
    """C2 F1: the generic claim path mirrors the terminal state onto the scan_run too."""
    root = tmp_path / "library"
    _write(root / "a.jpg", b"AAAA")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    requested = harness.service.start_scan(source_id)
    _set_max_attempts(harness, requested["job_id"], 1)
    with harness.service.catalog.write() as connection:
        jobs.claim_job(
            connection,
            job_id=requested["job_id"],
            worker_id="worker-1",
            now_ms=harness.clock(),
            lease_seconds=1,
        )

    harness.clock.advance(2_000)
    with harness.service.catalog.write() as connection:
        assert (
            jobs.claim_next(connection, worker_id="worker-2", now_ms=harness.clock(), lease_seconds=60)
            is None
        )
    job = _jobs(harness)[0]
    assert job["state"] == "FAILED"
    assert job["attempts"] == 1
    assert job["last_error_code"] == "LEASE_EXPIRED"
    assert _scan_row(harness, 1)["state"] == "FAILED"


def test_resume_marks_positions_deleted_before_recovery_as_missing(
    harness: Harness, tmp_path: Path
) -> None:
    """C2 F2: missing must follow the current complete execution, not the killed one."""
    root = tmp_path / "library"
    _write(root / "a.jpg", b"AAAA")
    _write(root / "b.jpg", b"BBBB")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]

    with pytest.raises(ScanInterrupted):
        harness.service.run_scan(source_id, interrupt_after=1)
    observed = {row["relative_path"]: row for row in _locations(harness)}
    assert observed["a.jpg"]["last_seen_scan_id"] == 1
    assert observed["a.jpg"]["asset_id"] is not None

    (root / "a.jpg").unlink()
    harness.clock.advance(61_000)
    recovered = harness.service.run_scan(source_id)

    assert recovered["scan_id"] == 1
    assert recovered["state"] == "SUCCEEDED"
    assert recovered["locations_missing"] == 1
    final = {row["relative_path"]: row for row in _locations(harness)}
    assert final["a.jpg"]["availability"] == "MISSING"
    assert final["a.jpg"]["asset_id"] is not None
    assert final["b.jpg"]["availability"] == "PRESENT"
    counts = harness.service.counts(source_id=source_id)
    assert counts["locations_missing"] == 1
    assert counts["assets_total"] == 2
    assert harness.service.get_source(source_id)["last_successful_scan"] == 1


def test_resume_ignores_unbound_leftovers_from_a_killed_execution(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C2 F2: an unbound row from the killed execution must not block the recovery scan."""
    root = tmp_path / "library"
    _write(root / "a.jpg", b"AAAA")
    _write(root / "b.jpg", b"BBBB")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    real_hash = scanner.sha256_file
    killed = {"done": False}

    def kill_after_observe(path: Path, **kwargs) -> str:
        if not killed["done"]:
            killed["done"] = True
            raise ScanInterrupted("simulated kill between observe and bind")
        return real_hash(path, **kwargs)

    monkeypatch.setattr(scanner, "sha256_file", kill_after_observe)
    with pytest.raises(ScanInterrupted):
        harness.service.run_scan(source_id)
    leftover = {row["relative_path"]: row for row in _locations(harness)}
    assert leftover["a.jpg"]["last_seen_scan_id"] == 1
    assert leftover["a.jpg"]["asset_id"] is None

    monkeypatch.setattr(scanner, "sha256_file", real_hash)
    (root / "a.jpg").unlink()
    harness.clock.advance(61_000)
    recovered = harness.service.run_scan(source_id)

    assert recovered["state"] == "SUCCEEDED"
    assert recovered["scan_id"] == 1
    assert recovered["locations_pending_content"] == 0
    final = {row["relative_path"]: row for row in _locations(harness)}
    assert final["a.jpg"]["availability"] == "MISSING"
    assert final["a.jpg"]["asset_id"] is None
    assert final["b.jpg"]["availability"] == "PRESENT"
    counts = harness.service.counts(source_id=source_id)
    assert counts["locations_pending_content"] == 0
    assert counts["locations_missing"] == 1
    assert counts["assets_total"] == 1


def test_same_path_content_change_rebinds_without_losing_the_old_asset(
    harness: Harness, tmp_path: Path
) -> None:
    root = tmp_path / "library"
    target = _write(root / "a.jpg", b"AAAA")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    harness.service.run_scan(source_id)
    first_location = _locations(harness)[0]
    first_asset = first_location["asset_id"]
    assert first_asset is not None

    target.write_bytes(b"BBBBBB")
    harness.service.run_scan(source_id)
    replaced = _locations(harness)
    assert len(replaced) == 1
    assert replaced[0]["location_id"] == first_location["location_id"]
    assert replaced[0]["asset_id"] not in (None, first_asset)
    assert replaced[0]["size"] == 6
    old_asset = harness.service.catalog.read_one(
        "SELECT sha256, byte_size, state FROM assets WHERE asset_id = ?", (first_asset,)
    )
    assert old_asset["byte_size"] == 4
    assert old_asset["state"] == "ACTIVE"
    counts = harness.service.counts(source_id=source_id)
    # A source-scoped asset count follows this source's locations; the retired asset
    # stays in the catalog and is still visible in the global total.
    assert counts["assets"] == 1
    assert counts["assets_total"] == 2
    assert counts["locations"] == 1
    assert counts["locations_missing"] == 0

    previous_mtime = replaced[0]["mtime_ns"]
    target.write_bytes(b"CCCC")
    os.utime(target, ns=(previous_mtime, previous_mtime))
    harness.service.run_scan(source_id)
    same_size = _locations(harness)[0]
    assert same_size["size"] == 4
    assert same_size["asset_id"] not in (None, first_asset, replaced[0]["asset_id"])
    assert harness.service.counts(source_id=source_id)["assets"] == 1
    assert harness.service.counts(source_id=source_id)["assets_total"] == 3


def test_directory_junction_is_never_followed(harness: Harness, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    _write(outside / "outside.jpg", b"OUTSIDE")
    root = tmp_path / "library"
    _write(root / "inside.jpg", b"INSIDE")
    if not _make_junction(root / "link", outside):
        pytest.skip("directory junctions are unavailable on this machine")
    _make_junction(root / "self", root)

    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    outcome = harness.service.run_scan(source_id)

    assert outcome["state"] == "SUCCEEDED"
    assert outcome["files_seen"] == 1
    locations = _locations(harness)
    assert [row["relative_path"] for row in locations] == ["inside.jpg"]
    assert (root / "link").exists()
    assert (outside / "outside.jpg").exists()


def test_two_sources_share_one_asset_and_survive_losing_one_location(
    harness: Harness, tmp_path: Path
) -> None:
    first_root = tmp_path / "photos-a"
    second_root = tmp_path / "photos-b"
    _write(first_root / "copy.jpg", b"SHARED-CONTENT")
    _write(second_root / "copy.jpg", b"SHARED-CONTENT")
    first = harness.service.register_source(display_name="a", root_path=first_root)["source_id"]
    second = harness.service.register_source(display_name="b", root_path=second_root)["source_id"]
    harness.service.run_scan(first)
    harness.service.run_scan(second)

    assert harness.service.counts()["assets_total"] == 1
    assert _asset_id(harness, "copy.jpg") is not None
    first_asset = _asset_id(harness, "copy.jpg")
    second_asset = next(
        row["asset_id"]
        for row in harness.service.catalog.read_all(
            "SELECT asset_id FROM file_locations WHERE source_id = ?", (second,)
        )
    )
    assert first_asset == second_asset

    (first_root / "copy.jpg").unlink()
    harness.service.run_scan(first)

    first_counts = harness.service.counts(source_id=first)
    assert first_counts["locations_missing"] == 1
    assert first_counts["locations_present"] == 0
    second_counts = harness.service.counts(source_id=second)
    assert second_counts["locations_present"] == 1
    assert second_counts["locations_missing"] == 0
    assert harness.service.counts()["assets_total"] == 1
    assert harness.service.get_source(second)["last_successful_scan"] == 2


def test_path_key_collision_fails_the_scan_without_writing_locations(
    harness: Harness, tmp_path: Path
) -> None:
    root = tmp_path / "library"
    target = _write(root / "a.jpg", b"AAAA")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    info = target.stat()
    upper = FileObservation(
        relative_path="Photos/A.JPG",
        absolute_path=target,
        size=info.st_size,
        mtime_ns=info.st_mtime_ns,
        path_key=path_key("Photos/A.JPG"),
    )
    lower = FileObservation(
        relative_path="photos/a.jpg",
        absolute_path=target,
        size=info.st_size,
        mtime_ns=info.st_mtime_ns,
        path_key=path_key("photos/a.jpg"),
    )
    assert upper.path_key == lower.path_key
    with pytest.raises(CatalogError) as guard:
        check_path_key_collisions([upper, lower])
    assert guard.value.code == PATH_KEY_COLLISION

    with pytest.raises(CatalogError) as error:
        harness.service.run_scan(source_id, observations=[upper, lower])

    assert error.value.code == PATH_KEY_COLLISION
    assert error.value.details["first_path"] == "Photos/A.JPG"
    assert _scan_row(harness, 1)["state"] == "FAILED"
    assert json.loads(_scan_row(harness, 1)["error"])["code"] == PATH_KEY_COLLISION
    assert _jobs(harness)[0]["state"] == "FAILED"
    assert harness.service.counts(source_id=source_id)["locations"] == 0
    assert harness.service.get_source(source_id)["last_successful_scan"] is None


def test_disk_space_shortage_at_the_final_commit_keeps_every_identity(
    harness: Harness, tmp_path: Path
) -> None:
    root = tmp_path / "library"
    _write(root / "a.jpg", b"AAAA")
    _write(root / "b.jpg", b"BBBB")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    assert harness.service.run_scan(source_id)["state"] == "SUCCEEDED"
    (root / "b.jpg").unlink()

    calls = {"count": 0}

    def failing_disk_usage(path: object) -> Usage:
        calls["count"] += 1
        return Usage(free=1 if calls["count"] >= 2 else 10**12)

    harness.service.disk_usage = failing_disk_usage
    with pytest.raises(CatalogError) as error:
        harness.service.run_scan(source_id)

    assert error.value.code == DISK_SPACE_INSUFFICIENT
    assert calls["count"] >= 2
    assert _scan_row(harness, 2)["state"] == "FAILED"
    assert harness.service.get_source(source_id)["last_successful_scan"] == 1
    counts = harness.service.counts(source_id=source_id)
    assert counts["locations"] == 2
    assert counts["locations_present"] == 2
    assert counts["locations_missing"] == 0
    assert counts["assets"] == 2


def _run_cli(data_root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "photo_search",
            "catalog",
            *arguments,
            "--data-root",
            str(data_root),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment,
        cwd=str(PROJECT_ROOT),
        check=False,
    )


def test_cli_reports_json_results_and_structured_errors(tmp_path: Path) -> None:
    data_root = tmp_path / "PhotoSearchData"
    root = tmp_path / "照片 库"
    _write(root / "a.jpg", b"AAAA")

    initialized = _run_cli(data_root, "init", "--json")
    assert initialized.returncode == 0, initialized.stderr
    init_body = json.loads(initialized.stdout)
    assert init_body["status"] == "ok"
    # P2-02 adds 0002, P2-03 adds 0003, P2-03A adds 0004 and P2-03B adds 0005; 0001 stays
    # byte-identical (ADR-0002 §7.1 continuity).
    supported = int(schema.SUPPORTED_SCHEMA_VERSION)
    assert init_body["schema_version"] == supported
    assert init_body["applied"] == list(range(1, supported + 1))

    info = _run_cli(data_root, "info", "--json")
    assert info.returncode == 0
    info_body = json.loads(info.stdout)
    assert info_body["status"] == "ok"
    assert info_body["journal_mode"] == "wal"

    added = _run_cli(data_root, "add-source", "--name", "照片库", "--path", str(root), "--json")
    assert added.returncode == 0, added.stderr
    source = json.loads(added.stdout)["source"]
    assert Path(source["root_path"]) == root

    scanned = _run_cli(data_root, "scan", "--source-id", "1", "--json")
    assert scanned.returncode == 0, scanned.stderr
    scan_body = json.loads(scanned.stdout)["scan"]
    assert scan_body["state"] == "SUCCEEDED"
    # P1-02 adds observable streaming fields without changing the P1-01 ones.
    assert scan_body["enumerated"] == 1
    assert scan_body["files_seen"] == 1
    assert scan_body["stability_wait_ms"] == 0
    assert scan_body["enumeration_ms"] >= 0
    assert scan_body["processing_ms"] >= 0

    status = _run_cli(data_root, "status", "--source-id", "1", "--json")
    assert status.returncode == 0
    assert json.loads(status.stdout)["source"]["counts"]["assets"] == 1

    listed = _run_cli(data_root, "list-sources", "--json")
    assert listed.returncode == 0
    assert len(json.loads(listed.stdout)["sources"]) == 1

    missing_source = _run_cli(data_root, "scan", "--source-id", "42", "--json")
    assert missing_source.returncode == 1
    assert json.loads(missing_source.stdout)["error"]["code"] == "SOURCE_NOT_FOUND"

    overlap = _run_cli(data_root, "add-source", "--name", "again", "--path", str(root), "--json")
    assert overlap.returncode == 1
    assert json.loads(overlap.stdout)["error"]["code"] == "SOURCE_OVERLAP"

    plain_error = _run_cli(data_root, "status", "--source-id", "42")
    assert plain_error.returncode == 1
    assert "SOURCE_NOT_FOUND" in plain_error.stderr


def test_slow_hash_renews_lease_at_chunk_boundaries(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "slow-library"
    _write(root / "photo.jpg", b"abcdefghij")
    source_id = harness.service.register_source(display_name="slow", root_path=root)["source_id"]
    real_hash = scanner.sha256_file
    real_heartbeat = jobs.heartbeat
    heartbeats = []
    monkeypatch.setattr(scanner, "HASH_CHUNK_BYTES", 2)

    def heartbeat(*args, **kwargs):
        heartbeats.append(kwargs["now_ms"])
        return real_heartbeat(*args, **kwargs)

    def slow_hash(path: Path, *, on_chunk=None):
        def checkpoint():
            assert not harness.service.catalog.connection.in_transaction
            harness.clock.advance(300)
            on_chunk()
            assert not harness.service.catalog.connection.in_transaction
        return real_hash(path, on_chunk=checkpoint)

    monkeypatch.setattr(jobs, "heartbeat", heartbeat)
    monkeypatch.setattr(scanner, "sha256_file", slow_hash)
    result = harness.service.run_scan(source_id, lease_seconds=1)
    assert result["state"] == "SUCCEEDED"
    assert len(heartbeats) == 3
    assert _jobs(harness)[0]["state"] == "SUCCEEDED"
    assert harness.service.counts(source_id=source_id)["assets"] == 1


def test_cancel_inside_hash_preserves_unfinished_scan_for_recovery(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "slow-library"
    _write(root / "photo.jpg", b"abcdefghij")
    source_id = harness.service.register_source(display_name="slow", root_path=root)["source_id"]
    real_hash = scanner.sha256_file
    checkpoints = []
    cancelled = threading.Event()
    monkeypatch.setattr(scanner, "HASH_CHUNK_BYTES", 2)

    def interrupt_hash(path: Path, *, on_chunk=None):
        def checkpoint():
            checkpoints.append(1)
            if len(checkpoints) == 3:
                cancelled.set()
            on_chunk()
        return real_hash(path, on_chunk=checkpoint)

    monkeypatch.setattr(scanner, "sha256_file", interrupt_hash)
    with pytest.raises(ScanInterrupted):
        harness.service.run_scan(source_id, lease_seconds=1, cancel_check=cancelled.is_set)
    assert len(checkpoints) == 3
    assert _jobs(harness)[0]["state"] == "RUNNING"
    assert harness.service.counts(source_id=source_id)["assets"] == 0
    monkeypatch.setattr(scanner, "sha256_file", real_hash)
    harness.clock.advance(1001)
    result = harness.service.run_scan(source_id, lease_seconds=1)
    assert result["state"] == "SUCCEEDED"
    assert harness.service.counts(source_id=source_id)["assets"] == 1
    assert len(_jobs(harness)) == 1


def test_expired_lease_during_single_hash_read_cannot_bind_content(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "slow-library"
    _write(root / "photo.jpg", b"abcdefghij")
    source_id = harness.service.register_source(display_name="slow", root_path=root)["source_id"]
    real_hash = scanner.sha256_file
    calls = []
    monkeypatch.setattr(scanner, "HASH_CHUNK_BYTES", 2)

    def stalled_hash(path: Path, *, on_chunk=None):
        def checkpoint():
            calls.append(1)
            if len(calls) == 2:
                harness.clock.advance(1001)
            on_chunk()
        return real_hash(path, on_chunk=checkpoint)

    monkeypatch.setattr(scanner, "sha256_file", stalled_hash)
    with pytest.raises(CatalogError) as error:
        harness.service.run_scan(source_id, lease_seconds=1)
    assert error.value.code == STALE_LEASE
    assert harness.service.counts(source_id=source_id)["assets"] == 0
    assert _jobs(harness)[0]["state"] == "RUNNING"
    monkeypatch.setattr(scanner, "sha256_file", real_hash)
    assert harness.service.run_scan(source_id, lease_seconds=1)["state"] == "SUCCEEDED"
    assert harness.service.counts(source_id=source_id)["assets"] == 1
    assert len(_jobs(harness)) == 1


def test_lease_expiring_while_waiting_for_write_is_not_used_for_binding(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import contextmanager

    root = tmp_path / "slow-library"
    _write(root / "photo.jpg", b"content")
    source_id = harness.service.register_source(display_name="slow", root_path=root)["source_id"]
    catalog = harness.service.catalog
    real_hash = scanner.sha256_file
    real_write = catalog.write
    after_hash = threading.Event()

    def finish_hash(path: Path, *, on_chunk=None):
        digest = real_hash(path, on_chunk=on_chunk)
        after_hash.set()
        return digest

    @contextmanager
    def delayed_write():
        with real_write() as connection:
            if after_hash.is_set():
                after_hash.clear()
                harness.clock.advance(1001)
            yield connection

    monkeypatch.setattr(scanner, "sha256_file", finish_hash)
    monkeypatch.setattr(catalog, "write", delayed_write)
    with pytest.raises(CatalogError) as error:
        harness.service.run_scan(source_id, lease_seconds=1)
    assert error.value.code == STALE_LEASE
    assert harness.service.counts(source_id=source_id)["assets"] == 0
    assert _jobs(harness)[0]["state"] == "RUNNING"


def test_external_writer_lock_thirty_seconds_keeps_scan_recoverable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root = tmp_path / "data"
    library = tmp_path / "library"
    _write(library / "photo.jpg", b"content")

    def factory():
        return CatalogService.open(data_root=data_root, lease_seconds=2, retry_backoff_ms=5)

    setup = factory()
    try:
        source_id = setup.register_source(display_name="library", root_path=library)["source_id"]
        db_path = setup.catalog.db_path
    finally:
        setup.close()
    entered = threading.Event()
    go = threading.Event()
    real_process = scanner._ScanRun.process
    first = True

    def pause_once(self, *, root, total):
        nonlocal first
        if first:
            first = False
            entered.set()
            assert go.wait(5)
        return real_process(self, root=root, total=total)

    monkeypatch.setattr(scanner._ScanRun, "process", pause_once)
    runner = ScanRunner(factory)
    external = sqlite3.connect(db_path, isolation_level=None, timeout=1)
    try:
        assert runner.submit(source_id)
        assert entered.wait(5)
        external.execute("BEGIN IMMEDIATE")
        go.set()
        started = time.monotonic()
        threading.Event().wait(30.0)
        external.execute("COMMIT")
        assert time.monotonic() - started >= 30.0
        assert runner.wait_idle(timeout=25)
        check = factory()
        try:
            current = check.catalog.read_one("SELECT state FROM jobs WHERE task_type='catalog_scan'")
            assert current is not None
            if current["state"] != "SUCCEEDED":
                # The first bounded wait may end while the external writer is still active.
                check.run_scan(source_id)
            assert check.counts(source_id=source_id)["assets"] == 1
            rows = check.catalog.read_all("SELECT state FROM jobs WHERE task_type='catalog_scan'")
            assert len(rows) == 1
            assert rows[0]["state"] == "SUCCEEDED"
        finally:
            check.close()
    finally:
        go.set()
        if external.in_transaction:
            external.execute("ROLLBACK")
        external.close()
        runner.close(timeout=5)


def test_requeue_rechecks_lease_after_writer_wait(
    harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import contextmanager

    root = tmp_path / "library"
    _write(root / "photo.jpg", b"content")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    with pytest.raises(ScanInterrupted):
        harness.service.run_scan(source_id, lease_seconds=1, cancel_check=lambda: True)
    catalog = harness.service.catalog
    job_id = _jobs(harness)[0]["job_id"]
    job = jobs.get_job(catalog.connection, job_id)
    real_write = catalog.write

    @contextmanager
    def delayed_write():
        with real_write() as connection:
            harness.clock.advance(1001)
            yield connection

    monkeypatch.setattr(catalog, "write", delayed_write)
    with pytest.raises(CatalogError) as error:
        scanner._requeue(
            catalog, job=job, scan_id=int(job.subject_id), source_id=source_id,
            backoff_ms=5, error=CatalogError(CATALOG_UNREADABLE, "busy"),
        )
    assert error.value.code == STALE_LEASE
    assert _jobs(harness)[0]["state"] == "RUNNING"
    assert _scan_row(harness, int(job.subject_id))["state"] == "RUNNING"


def test_effective_time_retains_last_confirmed_observation_until_hash(harness: Harness, tmp_path: Path) -> None:
    from photo_search.taken_time.effective_catalog import (
        backfill_batch,
        calculate_batch,
        initialize_state,
    )

    root = tmp_path / "library"
    _write(root / "a.jpg", b"AAAA")
    _write(root / "b.jpg", b"BBBB")
    source_id = harness.service.register_source(display_name="library", root_path=root)["source_id"]
    harness.service.run_scan(source_id)
    old_id = _asset_id(harness, "b.jpg")
    catalog = harness.service.catalog
    with catalog.write() as connection:
        initialize_state(connection, offset_minutes=0)
        backfill_batch(connection, now_ms=1)
        backfill_batch(connection, now_ms=1)
    old_time = catalog.read_one(
        "SELECT effective_time_sort FROM asset_effective_times WHERE asset_id=?", (old_id,)
    )[0]
    _write(root / "a.jpg", b"NEW-A")
    _write(root / "b.jpg", b"NEW-B")
    with pytest.raises(ScanInterrupted):
        harness.service.run_scan(source_id, interrupt_after=1)
    assert _asset_id(harness, "b.jpg") is None
    assert catalog.read_one(
        "SELECT asset_id FROM effective_time_pending_locations WHERE asset_id=?", (old_id,)
    ) is not None
    with catalog.read_snapshot() as connection:
        assert calculate_batch(connection, [old_id], offset_minutes=0)[old_id].sort_key == old_time
    harness.clock.advance(61_000)
    harness.service.run_scan(source_id)
    assert catalog.read_one(
        "SELECT 1 FROM effective_time_pending_locations WHERE asset_id=?", (old_id,)
    ) is None
    assert catalog.read_one(
        "SELECT effective_time_source FROM asset_effective_times WHERE asset_id=?", (old_id,)
    )[0] == "UNKNOWN"


def test_effective_time_updates_after_confirmed_source_removal(harness: Harness, tmp_path: Path) -> None:
    from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state

    root_a, root_b = tmp_path / "source-a", tmp_path / "source-b"
    file_a = _write(root_a / "same.jpg", b"SAME")
    file_b = _write(root_b / "same.jpg", b"SAME")
    os.utime(file_a, ns=(1_000_000_000, 1_000_000_000))
    os.utime(file_b, ns=(2_000_000_000, 2_000_000_000))
    source_a = harness.service.register_source(display_name="a", root_path=root_a)["source_id"]
    source_b = harness.service.register_source(display_name="b", root_path=root_b)["source_id"]
    harness.service.run_scan(source_a)
    harness.service.run_scan(source_b)
    catalog = harness.service.catalog
    with catalog.write() as connection:
        initialize_state(connection, offset_minutes=0)
        backfill_batch(connection, now_ms=1)
        backfill_batch(connection, now_ms=1)
    before = catalog.read_one("SELECT effective_time_sort FROM asset_effective_times")[0]
    rev = catalog.read_one("SELECT revision FROM catalog_filter_revision")[0]
    harness.service.delete_source(source_a)
    after = catalog.read_one("SELECT effective_time_sort FROM asset_effective_times")[0]
    assert after > before
    assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == rev + 1


def test_effective_time_ignores_confirmed_missing_copy_but_retains_offline_copy(harness: Harness, tmp_path: Path) -> None:
    from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state

    root_a, root_b = tmp_path / "first", tmp_path / "second"
    file_a = _write(root_a / "same.jpg", b"SAME")
    file_b = _write(root_b / "same.jpg", b"SAME")
    os.utime(file_a, ns=(1_000_000_000, 1_000_000_000))
    os.utime(file_b, ns=(2_000_000_000, 2_000_000_000))
    source_a = harness.service.register_source(display_name="a", root_path=root_a)["source_id"]
    source_b = harness.service.register_source(display_name="b", root_path=root_b)["source_id"]
    harness.service.run_scan(source_a)
    harness.service.run_scan(source_b)
    catalog = harness.service.catalog
    with catalog.write() as connection:
        initialize_state(connection, offset_minutes=0)
        backfill_batch(connection, now_ms=1)
        backfill_batch(connection, now_ms=1)
    before = catalog.read_one("SELECT effective_time_sort FROM asset_effective_times")[0]
    offline = tmp_path / "offline"
    root_a.rename(offline)
    with pytest.raises(CatalogError):
        harness.service.run_scan(source_a)
    assert catalog.read_one("SELECT effective_time_sort FROM asset_effective_times")[0] == before

    offline.rename(root_a)
    file_a.unlink()
    harness.service.run_scan(source_a)
    assert catalog.read_one("SELECT effective_time_sort FROM asset_effective_times")[0] > before
    _write(file_a, b"SAME")
    os.utime(file_a, ns=(1_000_000_000, 1_000_000_000))
    from photo_search.catalog import store
    from photo_search.catalog.paths import path_key
    from photo_search.taken_time.effective_catalog import calculate_batch
    info = file_a.stat()
    last_scan = catalog.read_one("SELECT last_successful_scan FROM source_roots WHERE source_id=?", (source_a,))[0]
    with catalog.write() as connection:
        observed = store.observe_location_detailed(connection, source_id=source_a, scan_id=last_scan,
            relative_path="same.jpg", path_key=path_key("same.jpg"), size=info.st_size,
            mtime_ns=info.st_mtime_ns, now_ms=1)
        assert observed.restored
        asset_id = int(connection.execute("SELECT asset_id FROM assets").fetchone()[0])
        assert calculate_batch(connection, [asset_id], offset_minutes=0)[asset_id].sort_key > before
        assert [r["location_id"] for r in store.iter_unbound_seen_locations(connection, source_id=source_a, scan_id=last_scan)] == [observed.location_id]
    harness.service.run_scan(source_a)
    assert catalog.read_one("SELECT effective_time_sort FROM asset_effective_times")[0] == before


def test_changed_pending_copy_deleted_before_next_scan_drops_its_old_time(harness: Harness, tmp_path: Path) -> None:
    from photo_search.catalog import store
    from photo_search.catalog.paths import path_key
    from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state

    root_a, root_b = tmp_path / "pending-first", tmp_path / "pending-second"
    file_a = _write(root_a / "same.jpg", b"SAME")
    file_b = _write(root_b / "same.jpg", b"SAME")
    os.utime(file_a, ns=(1_000_000_000, 1_000_000_000))
    os.utime(file_b, ns=(2_000_000_000, 2_000_000_000))
    source_a = harness.service.register_source(display_name="a", root_path=root_a)["source_id"]
    source_b = harness.service.register_source(display_name="b", root_path=root_b)["source_id"]
    harness.service.run_scan(source_a)
    harness.service.run_scan(source_b)
    catalog = harness.service.catalog
    with catalog.write() as connection:
        initialize_state(connection, offset_minutes=0)
        backfill_batch(connection, now_ms=1)
        backfill_batch(connection, now_ms=1)
    old = catalog.read_one("SELECT effective_time_sort FROM asset_effective_times")[0]
    last_scan = catalog.read_one("SELECT last_successful_scan FROM source_roots WHERE source_id=?", (source_a,))[0]
    with catalog.write() as connection:
        changed = store.observe_location_detailed(connection, source_id=source_a, scan_id=last_scan,
            relative_path="same.jpg", path_key=path_key("same.jpg"), size=5, mtime_ns=3_000_000_000, now_ms=1)
        assert changed.changed and changed.asset_id is None
        assert connection.execute("SELECT COUNT(*) FROM effective_time_pending_locations").fetchone()[0] == 1
    file_a.unlink()
    harness.service.run_scan(source_a)
    assert catalog.read_one("SELECT COUNT(*) FROM effective_time_pending_locations")[0] == 0
    assert catalog.read_one("SELECT effective_time_sort FROM asset_effective_times")[0] > old


def test_missing_reconciliation_does_not_recompute_old_missing_assets(harness: Harness, tmp_path: Path, monkeypatch) -> None:
    from photo_search.taken_time import effective_catalog

    root = tmp_path / "missing-history"
    first = _write(root / "first.jpg", b"FIRST")
    second = _write(root / "second.jpg", b"SECOND")
    source = harness.service.register_source(display_name="source", root_path=root)["source_id"]
    harness.service.run_scan(source)
    first_id, second_id = _asset_id(harness, "first.jpg"), _asset_id(harness, "second.jpg")
    catalog = harness.service.catalog
    with catalog.write() as connection:
        effective_catalog.initialize_state(connection, offset_minutes=0)
        effective_catalog.backfill_batch(connection, now_ms=1)
        effective_catalog.backfill_batch(connection, now_ms=2)
    first.unlink()
    harness.service.run_scan(source)
    calls = []
    original = effective_catalog.calculate_batch
    def track(connection, asset_ids, **kwargs):
        calls.extend(asset_ids)
        return original(connection, asset_ids, **kwargs)
    monkeypatch.setattr(effective_catalog, "calculate_batch", track)
    second.unlink()
    harness.service.run_scan(source)
    assert second_id in calls
    assert first_id not in calls


def test_event_day_tracking_ignores_unchanged_scan_and_asset_preserving_move(harness: Harness, tmp_path: Path) -> None:
    source = tmp_path / 'event-source'
    _write(source / 'a.jpg', b'event-synthetic')
    source_id = harness.service.register_source(display_name='events', root_path=source)['source_id']
    assert harness.service.run_scan(source_id)['state'] == 'SUCCEEDED'
    asset_id = _asset_id(harness, 'a.jpg')
    assert asset_id is not None
    connection = harness.service.catalog.connection
    connection.execute("INSERT INTO asset_metadata(asset_id,taken_at_raw,taken_at_sort,time_source,time_confidence) "
                       "VALUES(?, '2020:01:01 00:00:00', 86400001, 'EXIF_ORIGINAL', 'MEDIUM')", (asset_id,))
    connection.execute("INSERT INTO asset_effective_times VALUES(?,86400001,'CAPTURE') "
                       "ON CONFLICT(asset_id) DO UPDATE SET effective_time_sort=excluded.effective_time_sort, "
                       "effective_time_source=excluded.effective_time_source", (asset_id,))
    before = connection.execute('SELECT revision FROM photo_event_tracking WHERE singleton=1').fetchone()[0]
    assert harness.service.run_scan(source_id)['state'] == 'SUCCEEDED'
    assert connection.execute('SELECT revision FROM photo_event_tracking WHERE singleton=1').fetchone()[0] == before
    os.replace(source / 'a.jpg', source / 'moved.jpg')
    assert harness.service.run_scan(source_id)['state'] == 'SUCCEEDED'
    assert _asset_id(harness, 'moved.jpg') == asset_id
    assert connection.execute('SELECT revision FROM photo_event_tracking WHERE singleton=1').fetchone()[0] == before
