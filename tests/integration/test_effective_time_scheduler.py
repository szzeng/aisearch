from __future__ import annotations

import threading
import time

from photo_search.api.context import ApiContext
from photo_search.api.settings import ApiSettings


def test_application_startup_schedules_and_finishes_backfill(tmp_path):
    import sqlite3
    from starlette.testclient import TestClient
    from photo_search.app import create_app
    from photo_search.ingestion.service import CatalogService

    settings = ApiSettings.create(data_root=tmp_path / "startup-data")
    seed = CatalogService.open(data_root=settings.data_root)
    with seed.catalog.write() as connection:
        connection.executemany("INSERT INTO assets(sha256,byte_size,created_at) VALUES(?,1,1)",
                               [(f"{number:064x}",) for number in range(21)])
    seed.close()
    context = ApiContext(settings)
    app = create_app(settings=settings, context=context)
    with TestClient(app):
        with sqlite3.connect(settings.data_root / "catalog" / "catalog.db") as connection:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                row = connection.execute("SELECT complete FROM effective_time_backfill WHERE singleton=1").fetchone()
                if row is not None and row[0]:
                    break
                time.sleep(0.05)
            assert row is not None and row[0] == 1
            assert connection.execute("SELECT COUNT(*) FROM asset_effective_times").fetchone()[0] == 21


def test_existing_priority_worker_resumes_and_honors_pause(tmp_path):
    context = ApiContext(ApiSettings.create(data_root=tmp_path / "data"))
    service = context.service()
    try:
        with service.catalog.write() as connection:
            connection.executemany(
                "INSERT INTO assets(sha256,byte_size,created_at) VALUES(?,1,1)",
                [(f"{number:064x}",) for number in range(601)],
            )
        assert context.initialize_effective_time_after_lock()
        paused = threading.Event()
        paused.set()

        class Pause:
            def requested(self):
                return paused.is_set()

        class Refresher:
            _pause = Pause()

            def is_running(self):
                return True

        context._refresher = Refresher()
        runner = threading.Thread(target=context._run_effective_time_backfill)
        runner.start()
        time.sleep(0.15)
        assert service.catalog.read_one("SELECT last_asset_id FROM effective_time_backfill")[0] == 0
        paused.clear()
        runner.join(timeout=15)
        assert not runner.is_alive()
        assert service.catalog.read_one("SELECT complete FROM effective_time_backfill")[0] == 1
        assert service.catalog.read_one("SELECT count(*) FROM asset_effective_times")[0] == 601
        assert service.catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == 1
    finally:
        context._refresher = None
        context.close()


def test_foreground_write_during_synthetic_backfill(tmp_path, record_property):
    context = ApiContext(ApiSettings.create(data_root=tmp_path / "contention-data"))
    service = context.service()
    try:
        with service.catalog.write() as connection:
            connection.executemany("INSERT INTO assets(sha256,byte_size,created_at) VALUES(?,1,1)",
                                   [(f"{number:064x}",) for number in range(6000)])
        assert context.initialize_effective_time_after_lock()
        worker = context._person_write_worker
        worker.submit("favorite", asset_id=1, favorite=True).result(timeout=10)
        started = time.perf_counter_ns()
        worker.submit("favorite", asset_id=1, favorite=False).result(timeout=10)
        baseline_ms = (time.perf_counter_ns() - started) / 1_000_000
        runner = threading.Thread(target=context._run_effective_time_backfill)
        runner.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            current = service.catalog.read_one("SELECT last_asset_id,complete FROM effective_time_backfill")
            if current[0] > 0 and not current[1]:
                break
            time.sleep(0.01)
        assert current[0] > 0 and not current[1]
        started = time.perf_counter_ns()
        worker.submit("favorite", asset_id=1, favorite=True).result(timeout=10)
        concurrent_ms = (time.perf_counter_ns() - started) / 1_000_000
        runner.join(timeout=20)
        assert not runner.is_alive()
        assert service.catalog.read_one("SELECT complete FROM effective_time_backfill")[0] == 1
        record_property("baseline_favorite_ms", round(baseline_ms, 2))
        record_property("backfill_concurrent_favorite_ms", round(concurrent_ms, 2))
    finally:
        context.close()
