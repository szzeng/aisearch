"""P4-02A acceptance: the production semantic-outbox entry, its contention and its injections.

The card's question is not "can ``IndexCoordinator`` drain an outbox" (P2-03/P4-01C answered
that) but "is there a *production* entry, what concurrency discipline does it rely on, and
does that discipline still hold when a real second maintainer, a real foreground writer or a
real ``busy_timeout`` refusal is in the way". Every case below therefore drives
``photo_search.indexing.maintenance`` / ``python -m photo_search.indexing.cli`` rather than a
test-local replay loop, and reads its facts back from SQLite and the Lance generation.

The fixture builder is shared with the P4-02A probe (``tools/diagnostics/``), exactly like the
P4-01C tests share the P4-01 benchmark: one real catalog, real embedding artifacts published
through ``ArtifactStore``, real ``index_outbox`` events, real Lance rows.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from conftest import write_jpeg

from photo_search.catalog.db import Catalog
from photo_search.catalog.errors import CATALOG_UNREADABLE, CatalogError
from photo_search.indexing import cli as index_cli
from photo_search.indexing import maintenance
from photo_search.indexing.store import IndexCoordinator
from photo_search.ingestion.service import CatalogService
from photo_search.places import revision as places_revision

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PROBE_PATH = PROJECT_ROOT / "tools" / "diagnostics" / "index_maintenance_probe.py"


def load_probe() -> ModuleType:
    spec = importlib.util.spec_from_file_location("p4_02a_probe", PROBE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


probe = load_probe()
benchmark = probe.benchmark


def build(tmp_path: Path, *, scale: int = 40, events: int = 6, seed: int = 20260923) -> Any:
    """A real fixture plus ``events`` real pending ``UPSERT_VECTOR`` events."""
    fixture = probe.fresh_fixture(
        tmp_path / "work", scale=scale, seed=seed, distribution="clustered"
    )
    probe.grow_library(fixture, events=events, seed=seed + 1, prefix="p4-02a")
    return fixture


def open_like_a_second_process(fixture: Any) -> Catalog:
    """A maintainer connection, as a second process would hold it."""
    return Catalog.open(data_root=fixture.data_root)


@contextmanager
def engine_delay(ms: int) -> Any:
    with probe.engine_delay(ms):
        yield


# ---------------------------------------------------------------------------- the entry
def test_the_cli_entry_drains_a_pending_outbox(tmp_path: Path, capsys: Any) -> None:
    fixture = build(tmp_path, events=6)
    try:
        data_root = str(fixture.data_root)
        assert index_cli.main(["status", "--data-root", data_root, "--json"]) == 0
        before = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert before["status"] == "ok"
        assert before["index"]["pending"] == 6
        assert before["index"]["semantic_ready"] == 40

        assert index_cli.main(["drain", "--data-root", data_root, "--json"]) == 0
        report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert report["status"] == "ok"
        assert report["applied"] == 6
        assert report["confirmed_delta"] == 6
        assert report["index"]["after"]["pending"] == 0
        assert report["index"]["after"]["semantic_ready"] == 46
        assert report["write_transactions"] >= 1

        assert index_cli.main(["status", "--data-root", data_root, "--json"]) == 0
        after = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert after["index"]["pending"] == 0

        # A second drain has nothing left to apply and confirms nothing new.
        assert index_cli.main(["drain", "--data-root", data_root, "--json"]) == 0
        again = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert again["applied"] == 0 and again["confirmed_delta"] == 0
    finally:
        fixture.catalog.close()


def test_status_is_read_only_and_usage_errors_exit_two(tmp_path: Path, capsys: Any) -> None:
    missing_root = tmp_path / "nothing-here"
    assert index_cli.main(["status", "--data-root", str(missing_root), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload == {"status": "ok", "schema_version": 0, "index": None}
    # The read-only command must not create (or migrate) anything.
    assert not (missing_root / "catalog" / "catalog.db").exists()

    assert index_cli.main([]) == 2
    assert index_cli.main(["drain", "--data-root", str(missing_root), "--limit", "-1"]) == 2
    assert index_cli.main(["drain", "--data-root", str(missing_root), "--batch-size", "0"]) == 2
    capsys.readouterr()


def test_the_entry_bounds_events_and_reports_its_transactions(tmp_path: Path) -> None:
    fixture = build(tmp_path, events=7)
    try:
        # The limit is a bound, not a failure: two events now, the rest stays claimable.
        limited = maintenance.drain_semantic_outbox(fixture.catalog, limit=2, batch_size=1)
        assert limited["applied"] == 2
        assert limited["limit"] == 2
        assert limited["batches"] == limited["write_phases"]["apply"] == 2
        assert limited["index"]["after"]["pending"] == 5

        report = maintenance.drain_semantic_outbox(fixture.catalog, batch_size=3)
        assert report["applied"] == 5
        assert report["batch_size"] == 3
        # 5 remaining events with a batch bound of 3 = 2 engine writes (3 + 2).
        assert report["batches"] == 2
        assert report["write_transactions"] == report["write_phases"]["claim"] + 2
        assert report["lock_wait_ms"]["count"] == report["write_transactions"]
        assert report["lock_wait_ms"]["p50_ms"] is not None
        assert report["write_rejections"]["count"] == 0
        assert report["index"]["after"]["pending"] == 0
        assert all(
            generation["state"] == "READY" for generation in report["index"]["after"]["active_generations"]
        )
        assert probe.state_digest(fixture)["outbox"] == {"CONFIRMED": 7}
    finally:
        fixture.catalog.close()


def test_a_busy_timeout_refusal_is_structured_and_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The only retryable maintenance outcome: an expired ``busy_timeout`` (5 s in this build)."""
    # Keep this regression focused on the drain retry layer. Catalog.write now has its own
    # bounded BEGIN-only recovery, covered separately by test_catalog_write_contention_recovery.
    monkeypatch.setattr("photo_search.catalog.db.BEGIN_BUSY_RETRIES", 0)
    fixture = build(tmp_path, events=4)
    try:
        locked = threading.Event()
        holder_state: dict[str, Any] = {"released": False, "error": None}

        def hold_the_write_lock() -> None:
            holder = sqlite3.connect(
                str(fixture.catalog.db_path), isolation_level=None, timeout=1.0
            )
            try:
                holder.execute("BEGIN IMMEDIATE")
                locked.set()
                time.sleep(6.6)
                holder.execute("ROLLBACK")
                holder_state["released"] = True
            except Exception as error:  # noqa: BLE001 - reported, not swallowed
                holder_state["error"] = f"{type(error).__name__}: {error}"
            finally:
                holder.close()

        thread = threading.Thread(target=hold_the_write_lock, daemon=True)
        thread.start()
        assert locked.wait(timeout=30)
        report = maintenance.drain_semantic_outbox(
            fixture.catalog, batch_size=2, retry_limit=1, retry_backoff_ms=10
        )
        thread.join(timeout=60)

        rejections = report["write_rejections"]
        assert rejections["count"] == 1, rejections
        assert rejections["retries"] == 1
        sample = rejections["samples"][0]
        assert sample["code"] == CATALOG_UNREADABLE
        assert "locked" in sample["message"].lower()
        # The refusal waited out the configured 5 s busy timeout, then the retry recovered.
        # (A refused transaction never ran its body, so it is reported as a rejection with its
        # own wait rather than as a transaction sample.)
        assert sample["phase"] == "claim"
        assert sample["waited_ms"] > 4000
        assert report["batches"] == 2
        assert report["applied"] == 4
        state = probe.state_digest(fixture)
        assert state["outbox"] == {"CONFIRMED": 4}
        assert state["semantic_ready"] == 44
        assert holder_state == {"released": True, "error": None}
    finally:
        fixture.catalog.close()


def test_a_refused_write_leaves_the_events_claimable(tmp_path: Path) -> None:
    """A refusal is transient: nothing is written and a later call still drains everything."""
    fixture = build(tmp_path, events=4)
    try:
        holder = sqlite3.connect(str(fixture.catalog.db_path), isolation_level=None, timeout=1.0)
        holder.execute("BEGIN IMMEDIATE")
        try:
            with pytest.raises(CatalogError) as refused:
                maintenance.drain_semantic_outbox(
                    fixture.catalog, retry_limit=0, retry_backoff_ms=0
                )
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        assert refused.value.code == CATALOG_UNREADABLE
        assert "locked" in refused.value.message.lower()
        assert probe.outbox_states(fixture) == {"PENDING": 4}

        report = maintenance.drain_semantic_outbox(fixture.catalog)
        assert report["applied"] == 4
        assert probe.state_digest(fixture)["outbox"] == {"CONFIRMED": 4}
    finally:
        fixture.catalog.close()


def test_a_refusal_after_partial_progress_still_reports_every_confirmed_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P4-02A review A1: a retry must add to ``applied``, never replace it.

    A ``busy_timeout`` refusal can land on a *later* batch of the same call, after earlier
    batches were already confirmed. Those confirmations are exactly the events the entry
    reports as its own work - the number P4-02B quotes - so the retry has to accumulate them
    (and re-attempt the rest with the remaining ``limit``) instead of overwriting the count.
    """
    fixture = build(tmp_path, events=5)
    try:
        original = Catalog.write
        calls = {"writes": 0, "refused": 0}

        @contextmanager
        def flaky_write(self: Any) -> Any:
            calls["writes"] += 1
            # #1 claim(1-2), #2 apply(1-2), #3 claim(3-4), #4 apply(3-4) <- refused once
            if calls["writes"] == 4:
                calls["refused"] += 1
                raise CatalogError(
                    CATALOG_UNREADABLE,
                    "cannot start a catalog write transaction: database is locked",
                    details={"phase": "begin_immediate", "sqlite_errorcode": sqlite3.SQLITE_BUSY},
                )
            with original(self) as connection:
                yield connection

        monkeypatch.setattr(Catalog, "write", flaky_write)
        report = maintenance.drain_semantic_outbox(
            fixture.catalog, batch_size=2, retry_limit=1, retry_backoff_ms=0
        )

        assert calls["refused"] == 1
        assert report["write_rejections"]["count"] == 1
        assert report["write_rejections"]["retries"] == 1
        # The first attempt confirmed the first two events, the retry the remaining three.
        assert report["applied"] == report["confirmed_delta"] == 5
        assert report["applied"] <= report["limit"]
        assert probe.state_digest(fixture)["outbox"] == {"CONFIRMED": 5}
        assert probe.semantic_ready(fixture) == 45
    finally:
        fixture.catalog.close()


# ------------------------------------------------------------------------ D-level cases
def test_a_mid_drain_restart_converges_to_the_uninterrupted_state(tmp_path: Path) -> None:
    """D-1: stop halfway, restart the process, and land on exactly the uninterrupted state."""
    events = 12
    reference = build(tmp_path / "reference", events=events, seed=101)
    try:
        assert maintenance.drain_semantic_outbox(reference.catalog)["applied"] == events
        expected = probe.state_digest(reference)
    finally:
        reference.catalog.close()

    interrupted = build(tmp_path / "interrupted", events=events, seed=101)
    try:
        first = maintenance.drain_semantic_outbox(interrupted.catalog, limit=events // 2)
        assert first["applied"] == events // 2
        assert probe.outbox_states(interrupted) == {
            "CONFIRMED": events // 2,
            "PENDING": events - events // 2,
        }

        # The process ends here: its connection, its coordinator and its in-memory samples go.
        data_root = interrupted.data_root
        interrupted.catalog.close()
        reopened = Catalog.open(data_root=data_root)
        interrupted.catalog = reopened
        second = maintenance.drain_semantic_outbox(reopened)
        assert first["applied"] + second["applied"] == events
        recovered = probe.state_digest(interrupted)
        assert recovered["sha256"] == expected["sha256"]
        assert recovered["lance_rows"] == recovered["lance_unique_assets"] == 40 + events
        assert recovered["outbox"] == {"CONFIRMED": events}
    finally:
        interrupted.catalog.close()


def test_the_crash_window_replays_through_the_entry_without_duplicates(tmp_path: Path) -> None:
    """D-2: Lance written, outbox unconfirmed - the entry replays it exactly once."""
    events = 8
    fixture = build(tmp_path, events=events)
    try:
        coordinator = IndexCoordinator(fixture.catalog)
        with pytest.raises(RuntimeError, match="after_lance"):
            coordinator.process_batch(
                now_ms=benchmark.now_ms(), max_events=3, failpoint="after_lance"
            )
        assert probe.outbox_states(fixture) == {"IN_FLIGHT": 3, "PENDING": events - 3}
        assert probe.semantic_ready(fixture) == 40

        report = maintenance.drain_semantic_outbox(fixture.catalog)
        assert report["applied"] == events
        state = probe.state_digest(fixture)
        assert state["outbox"] == {"CONFIRMED": events}
        assert state["lance_rows"] == state["lance_unique_assets"] == 40 + events
        assert state["semantic_ready"] == 40 + events
    finally:
        fixture.catalog.close()


def test_a_content_change_leaves_only_the_newest_vector_reachable(tmp_path: Path) -> None:
    """D-3: the newer projection revision lands, the superseded vector stops matching."""
    fixture = build(tmp_path, events=2)
    try:
        assert maintenance.drain_semantic_outbox(fixture.catalog)["applied"] == 2
        asset_id = 1
        older = fixture.matrix[asset_id - 1]
        newer = benchmark.synthetic_vectors(1, seed=555, distribution="clustered")[0]
        assert probe._asset_distance(fixture, query=older, asset_id=asset_id) <= 1e-6

        benchmark.bump_filter_revision(fixture, cause="CONTENT_CHANGED")
        benchmark.publish_embedding(
            fixture,
            artifact_id="p4-02a-content-change",
            asset_id=asset_id,
            vector=newer,
            now=benchmark.now_ms(),
            input_revision="d" * 64,
        )
        report = maintenance.drain_semantic_outbox(fixture.catalog)
        assert report["applied"] == 1

        row = probe._row_for(fixture, asset_id) or {}
        entry = probe._entry_revision(fixture, asset_id)
        newest_revision = probe._max_event_revision(fixture, asset_id)
        assert int(row["projection_revision"]) == newest_revision == 1
        assert int(entry["confirmation_revision"]) == newest_revision
        assert str(entry["state"]) == "CONFIRMED"
        assert probe._asset_distance(fixture, query=newer, asset_id=asset_id) <= 1e-6
        distance_old = probe._asset_distance(fixture, query=older, asset_id=asset_id)
        assert distance_old is not None and distance_old > 0.0
        rows = probe.lance_rows(fixture)
        assert len(rows) == len({int(row["asset_id"]) for row in rows}) == 42
    finally:
        fixture.catalog.close()


def test_two_maintainers_confirm_every_event_exactly_once(tmp_path: Path) -> None:
    """D-4: two connections drain concurrently; invariants 1 and 3 both hold."""
    events = 12
    fixture = build(tmp_path, events=events)
    try:
        target = 41
        newest = benchmark.synthetic_vectors(1, seed=777, distribution="clustered")[0]
        benchmark.bump_filter_revision(fixture, cause="CONTENT_CHANGED")
        benchmark.publish_embedding(
            fixture,
            artifact_id="p4-02a-two-maintainers",
            asset_id=target,
            vector=newest,
            now=benchmark.now_ms(),
            input_revision="e" * 64,
        )
        total_events = events + 1
        results: list[dict[str, Any] | None] = [None, None]
        failures: list[str | None] = [None, None]

        def maintainer(index: int) -> None:
            handle = open_like_a_second_process(fixture)
            try:
                results[index] = maintenance.drain_semantic_outbox(
                    handle,
                    limit=total_events * 2,
                    batch_size=2,
                    retry_limit=5,
                    retry_backoff_ms=20,
                )
            except BaseException as error:  # noqa: BLE001 - reported, not swallowed
                failures[index] = f"{type(error).__name__}: {error}"
            finally:
                handle.close()

        with engine_delay(25):
            first = threading.Thread(target=maintainer, args=(0,))
            first.start()
            assert probe._wait_for_confirmed_events(fixture, minimum=1, timeout_s=30)
            second = threading.Thread(target=maintainer, args=(1,))
            second.start()
            for thread in (first, second):
                thread.join(timeout=300)
        assert failures == [None, None]

        leftover = maintenance.drain_semantic_outbox(fixture.catalog)
        applied = [int(item["applied"]) for item in results if item is not None]
        assert sum(applied) + int(leftover["applied"]) == total_events
        # The second maintainer really ran against the first one's write transaction: it
        # either applied events itself or was blocked by a transaction it then found confirmed.
        contender = results[1]
        assert contender is not None
        assert contender["applied"] > 0 or (
            contender["write_transactions"] >= 1
            and float(contender["lock_wait_ms"]["max_ms"] or 0.0) >= 10.0
        )
        assert leftover["applied"] == 0

        state = probe.state_digest(fixture)
        assert state["outbox"] == {"CONFIRMED": total_events}
        assert state["lance_rows"] == state["lance_unique_assets"] == 40 + events
        row = probe._row_for(fixture, target) or {}
        entry = probe._entry_revision(fixture, target)
        newest_revision = probe._max_event_revision(fixture, target)
        assert int(row["projection_revision"]) == newest_revision == 1
        assert int(entry["confirmation_revision"]) == newest_revision
        assert probe._asset_distance(fixture, query=newest, asset_id=target) <= 1e-6
    finally:
        fixture.catalog.close()


def test_scan_completes_while_maintenance_drain_holds_an_engine_write(
    tmp_path: Path,
) -> None:
    """A real scanner can make progress during a real outbox apply transaction."""
    fixture = build(tmp_path, events=6)
    scan_root = tmp_path / "scan-library"
    for index in range(5):
        write_jpeg(scan_root / f"scan-{index:02d}.jpg", noise=200 + index)

    setup = CatalogService.open(data_root=fixture.data_root)
    try:
        source = setup.register_source(display_name="scan-overlap", root_path=scan_root)
        source_id = int(source["source_id"])
    finally:
        setup.close()

    apply_entered = threading.Event()
    scan_begin_attempted = threading.Event()
    scan_begin_acquired = threading.Event()
    release_engine_write = threading.Event()
    scan_service_ready = threading.Event()
    start_scan = threading.Event()
    scan_finished = threading.Event()
    reports: dict[str, Any] = {}
    failures: dict[str, str] = {}

    original_upsert_batch = benchmark.LanceVectorIndex.upsert_batch

    def overlap_window(index: Any, *, generation: Any, records: Any) -> Any:
        if records:
            apply_entered.set()
            if not scan_begin_attempted.wait(timeout=10):
                raise AssertionError("scan never attempted BEGIN IMMEDIATE during the drain write")
            if not release_engine_write.wait(timeout=10):
                raise AssertionError("test did not release the held engine write")
        return original_upsert_batch(index, generation=generation, records=records)

    def drain() -> None:
        handle = open_like_a_second_process(fixture)
        try:
            reports["drain"] = maintenance.drain_semantic_outbox(
                handle, batch_size=2, retry_limit=5, retry_backoff_ms=20
            )
        except BaseException as error:  # noqa: BLE001 - assert worker outcome below
            failures["drain"] = f"{type(error).__name__}: {error}"
        finally:
            handle.close()

    def scan() -> None:
        service = CatalogService.open(data_root=fixture.data_root)
        try:
            original_write = service.catalog.write

            @contextmanager
            def observe_scan_write() -> Any:
                scan_begin_attempted.set()
                with original_write() as connection:
                    scan_begin_acquired.set()
                    yield connection

            service.catalog.write = observe_scan_write
            scan_service_ready.set()
            if not start_scan.wait(timeout=10):
                raise AssertionError("test did not release the prepared scan worker")
            reports["scan"] = service.run_scan(source_id)
        except BaseException as error:  # noqa: BLE001 - assert worker outcome below
            failures["scan"] = f"{type(error).__name__}: {error}"
        finally:
            service.close()
            scan_finished.set()

    try:
        benchmark.LanceVectorIndex.upsert_batch = overlap_window
        scanner = threading.Thread(target=scan, name="test-catalog-scan")
        scanner.start()
        assert scan_service_ready.wait(timeout=10), "scan service did not finish startup"
        drainer = threading.Thread(target=drain, name="test-maintenance-drain")
        drainer.start()
        assert apply_entered.wait(timeout=10), "drain never reached its engine write"
        start_scan.set()
        assert scan_begin_attempted.wait(timeout=10), "scan never reached its write boundary"
        # The drain's upsert hook remains blocked with its SQLite transaction open until the
        # main thread releases it below. The scan has entered its write boundary but cannot
        # acquire BEGIN IMMEDIATE during that interval.
        assert not scan_begin_acquired.wait(timeout=0.05)
        release_engine_write.set()
        drainer.join(timeout=60)
        scanner.join(timeout=60)

        assert not drainer.is_alive() and not scanner.is_alive()
        assert failures == {}
        assert scan_finished.is_set()
        assert reports["drain"]["applied"] == 6
        assert reports["scan"]["new_assets"] == 5
        assert reports["scan"]["locations_added"] == 5
        state = probe.state_digest(fixture)
        assert state["outbox"] == {"CONFIRMED": 6}
        assert state["lance_rows"] == state["lance_unique_assets"] == 46
        assert int(
            fixture.catalog.read_one(
                "SELECT COUNT(*) AS total FROM assets WHERE state='ACTIVE'"
            )["total"]
        ) == 51
    finally:
        release_engine_write.set()
        start_scan.set()
        benchmark.LanceVectorIndex.upsert_batch = original_upsert_batch
        fixture.catalog.close()


def test_a_foreground_writer_is_never_silently_lost_during_maintenance(tmp_path: Path) -> None:
    """Invariant 6: every concurrent foreground write commits or fails structurally."""
    fixture = build(tmp_path, events=12)
    try:
        revision_before = int(
            fixture.catalog.read_one(
                "SELECT revision FROM catalog_filter_revision WHERE revision_id = 1"
            )["revision"]
        )
        events_before = int(
            fixture.catalog.read_one(
                "SELECT COUNT(*) AS total FROM catalog_filter_revision_events"
            )["total"]
        )
        record: dict[str, Any] = {"committed": 0, "refusals": [], "waits": []}
        stop = threading.Event()

        def foreground_writer() -> None:
            handle = open_like_a_second_process(fixture)
            try:
                for _ in range(12):
                    if stop.is_set():
                        break
                    started = time.perf_counter()
                    try:
                        with handle.write() as connection:
                            acquired = time.perf_counter()
                            places_revision.bump_filter_revision(
                                connection, cause="CONTENT_CHANGED", now_ms=benchmark.now_ms()
                            )
                    except CatalogError as error:
                        record["refusals"].append((error.code, error.message))
                        continue
                    record["waits"].append((acquired - started) * 1000)
                    record["committed"] += 1
            finally:
                handle.close()

        with engine_delay(40):
            writer = threading.Thread(target=foreground_writer, daemon=True)
            writer.start()
            report = maintenance.drain_semantic_outbox(
                fixture.catalog, retry_limit=5, retry_backoff_ms=20
            )
            writer.join(timeout=300)
        stop.set()

        # No silent failure: the singleton row moved exactly as often as a writer committed,
        # and each refusal is the structured, retryable lock claim.
        assert int(
            fixture.catalog.read_one(
                "SELECT revision FROM catalog_filter_revision WHERE revision_id = 1"
            )["revision"]
        ) == revision_before + int(record["committed"])
        assert int(
            fixture.catalog.read_one(
                "SELECT COUNT(*) AS total FROM catalog_filter_revision_events"
            )["total"]
        ) == events_before + int(record["committed"])
        for code, message in record["refusals"]:
            assert code == CATALOG_UNREADABLE
            assert "locked" in message.lower()
        assert len(record["waits"]) == int(record["committed"])

        assert report["applied"] == 12
        state = probe.state_digest(fixture)
        assert state["outbox"] == {"CONFIRMED": 12}
        assert state["lance_rows"] == state["lance_unique_assets"]
    finally:
        fixture.catalog.close()


def test_person_rename_waits_for_active_outbox_batch_and_both_finish(tmp_path, monkeypatch):
    from photo_search.persons.service import PersonService

    fixture = build(tmp_path, events=6)
    with fixture.catalog.write() as connection:
        person_id = int(connection.execute(
            "INSERT INTO persons(name, name_key, avatar_face_id, merged_into, revision, "
            "created_at, updated_at) VALUES ('Before', 'before', NULL, NULL, 1, 1, 1)"
        ).lastrowid)
    apply_entered, writer_attempted, release_apply = (threading.Event() for _ in range(3))
    writer_ready = threading.Event()
    start_writer = threading.Event()
    results, failures = {}, []
    original_upsert = benchmark.LanceVectorIndex.upsert_batch

    def gated_upsert(index, *, generation, records):
        if records and not apply_entered.is_set():
            apply_entered.set()
            assert writer_attempted.wait(10)
            assert release_apply.wait(10)
        return original_upsert(index, generation=generation, records=records)

    def rename():
        handle = open_like_a_second_process(fixture)
        try:
            handle.connection.set_trace_callback(
                lambda sql: writer_attempted.set() if sql == "BEGIN IMMEDIATE" else None
            )
            writer_ready.set()
            assert start_writer.wait(10)
            started = time.perf_counter()
            results['rename'] = PersonService(handle).rename(
                person_id=person_id, name='After', expected_revision=1, request_id='priority-outbox',
            )
            results['rename_wait_ms'] = (time.perf_counter() - started) * 1000
        except BaseException as error:
            failures.append(error)
        finally:
            handle.close()

    def drain():
        handle = open_like_a_second_process(fixture)
        try:
            results['drain'] = maintenance.drain_semantic_outbox(handle, batch_size=2)
        except BaseException as error:
            failures.append(error)
        finally:
            handle.close()

    person_thread = threading.Thread(target=rename)
    drain_thread = threading.Thread(target=drain)
    try:
        monkeypatch.setattr(benchmark.LanceVectorIndex, 'upsert_batch', gated_upsert)
        person_thread.start()
        assert writer_ready.wait(10)
        drain_thread.start()
        assert apply_entered.wait(10)
        start_writer.set()
        assert writer_attempted.wait(10)
        assert person_thread.is_alive()
        release_apply.set()
        person_thread.join(30)
        drain_thread.join(30)
        assert not person_thread.is_alive() and not drain_thread.is_alive()
        assert not failures
        assert results['rename']['changed']
        assert results['drain']['applied'] == 6
        assert probe.state_digest(fixture)['outbox'] == {'CONFIRMED': 6}
        assert fixture.catalog.read_one('SELECT name FROM persons WHERE person_id=?', (person_id,))[0] == 'After'
        print('rename_ms=%.3f drain_hold=%s drain_wait=%s batches=%s' % (
            results['rename_wait_ms'], results['drain']['write_hold_ms'],
            results['drain']['lock_wait_ms'], results['drain']['batches'],
        ))
    finally:
        start_writer.set()
        release_apply.set()
        if person_thread.ident is not None:
            person_thread.join(30)
        if drain_thread.ident is not None:
            drain_thread.join(30)
        fixture.catalog.close()


def test_commit_busy_after_index_apply_propagates_without_automatic_retry(tmp_path, monkeypatch):
    fixture = build(tmp_path, events=4)
    original = Catalog.write
    error = CatalogError(CATALOG_UNREADABLE, "database is locked", details={
        "phase": "commit", "sqlite_errorcode": sqlite3.SQLITE_BUSY,
    })
    calls = {"writes": 0, "failed": False}

    @contextmanager
    def fail_apply_commit(self):
        calls["writes"] += 1
        call = calls["writes"]
        with original(self) as connection:
            yield connection
            if call == 2:
                calls["failed"] = True
                # Fail after the Lance apply body but before the SQLite commit.
                raise error

    try:
        monkeypatch.setattr(Catalog, "write", fail_apply_commit)
        with pytest.raises(CatalogError) as raised:
            maintenance.drain_semantic_outbox(
                fixture.catalog, batch_size=2, retry_limit=2, retry_backoff_ms=0,
            )
        assert raised.value is error
        assert calls == {"writes": 3, "failed": True}  # claim, apply, revert; no retry
        assert probe.outbox_states(fixture) == {"PENDING": 4}
        monkeypatch.setattr(Catalog, "write", original)
        report = maintenance.drain_semantic_outbox(fixture.catalog, batch_size=2)
        assert report["applied"] == 4
        state = probe.state_digest(fixture)
        assert state["outbox"] == {"CONFIRMED": 4}
        assert state["lance_rows"] == state["lance_unique_assets"]
    finally:
        fixture.catalog.close()


@pytest.mark.parametrize("single_event", [False, True], ids=["batch", "single"])
@pytest.mark.parametrize("raw_error", [False, True], ids=["catalog-error", "body-error"])
def test_apply_commit_failure_then_revert_begin_busy_keeps_original_and_recovers(
    tmp_path, monkeypatch, single_event, raw_error,
):
    fixture = build(tmp_path, events=4)
    original = Catalog.write
    commit_error = (ValueError("injected body error") if raw_error else
        CatalogError(CATALOG_UNREADABLE, "database is locked", details={
            "phase": "commit", "sqlite_errorcode": sqlite3.SQLITE_BUSY,
        }))
    revert_error = CatalogError(CATALOG_UNREADABLE, "database is locked", details={
        "phase": "begin_immediate", "sqlite_errorcode": sqlite3.SQLITE_BUSY,
    })
    calls = []

    @contextmanager
    def fail_twice(self):
        calls.append(len(calls) + 1)
        if len(calls) == 3:
            raise revert_error
        with original(self) as connection:
            yield connection
            if len(calls) == 2:
                raise commit_error

    try:
        monkeypatch.setattr(Catalog, "write", fail_twice)
        with pytest.raises(CatalogError) as raised:
            if single_event:
                IndexCoordinator(fixture.catalog).process_next(now_ms=benchmark.now_ms())
            else:
                maintenance.drain_semantic_outbox(
                    fixture.catalog, batch_size=2, retry_limit=2, retry_backoff_ms=0,
                )
        if raw_error:
            assert raised.value.code == "INDEX_SUBMISSION_FAILED"
            assert raised.value.__cause__ is commit_error
            assert any("revert also failed" in note for note in commit_error.__notes__)
        else:
            assert raised.value is commit_error
            assert raised.value.__cause__ is revert_error
        assert calls == [1, 2, 3]
        expected_flight = 1 if single_event else 2
        assert probe.outbox_states(fixture) == {
            "IN_FLIGHT": expected_flight, "PENDING": 4 - expected_flight,
        }
        monkeypatch.setattr(Catalog, "write", original)
        report = maintenance.drain_semantic_outbox(fixture.catalog, batch_size=2)
        assert report["applied"] == 4
        state = probe.state_digest(fixture)
        assert state["outbox"] == {"CONFIRMED": 4}
        assert state["lance_rows"] == state["lance_unique_assets"]
    finally:
        fixture.catalog.close()


def test_pause_boundary_preserves_pending_outbox_and_resume(tmp_path: Path) -> None:
    fixture = build(tmp_path, events=4)
    try:
        calls = 0

        def before_batch() -> bool:
            nonlocal calls
            assert not fixture.catalog.connection.in_transaction
            calls += 1
            return calls <= 2

        first = maintenance.drain_semantic_outbox(
            fixture.catalog, batch_size=1, before_batch=before_batch)
        assert first["applied"] == 1 and first["confirmed_delta"] == 1
        assert first["index"]["after"]["pending"] == 3
        assert probe.outbox_states(fixture) == {"CONFIRMED": 1, "PENDING": 3}
        resumed = maintenance.drain_semantic_outbox(fixture.catalog, batch_size=1)
        assert resumed["applied"] == 3 and resumed["index"]["after"]["pending"] == 0
        assert probe.state_digest(fixture)["outbox"] == {"CONFIRMED": 4}
    finally:
        fixture.catalog.close()
