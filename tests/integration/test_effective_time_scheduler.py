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


def test_video_location_migration_yields_to_favorite_and_resumes_after_restart(tmp_path, record_property):
    from photo_search.taken_time.effective_catalog import VIDEO_CURSOR_KEY, VIDEO_VERSION_KEY
    settings = ApiSettings.create(data_root=tmp_path / "video-restart-data")
    context = ApiContext(settings)
    service = context.service()
    with service.catalog.write() as db:
        db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(1,?,1,1)", ("a" * 64,))
        db.executemany("INSERT INTO file_locations(asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(1,1,?,?,1,2,'PRESENT')", [(f"{i}.jpg",f"{i}.jpg") for i in range(4000)])
    assert context.initialize_effective_time_after_lock()
    with service.catalog.write() as db:
        db.execute("UPDATE effective_time_backfill SET complete=1 WHERE singleton=1")
    worker = context._person_write_worker
    worker.submit("favorite", asset_id=1, favorite=False).result(timeout=10)
    paused = threading.Event()
    class Pause:
        def requested(self):
            return paused.is_set()
    class Refresher:
        _pause = Pause()
        def is_running(self):
            return True
    context._refresher = Refresher()
    runner = threading.Thread(target=context._run_effective_time_backfill)
    try:
        runner.start()
        deadline = time.monotonic() + 10
        current = None
        while time.monotonic() < deadline:
            current = service.catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))
            if current is not None and str(current[0]).startswith("locations:") and current[0] != "locations:0":
                break
            time.sleep(0.005)
        assert current is not None and current[0].startswith("locations:") and current[0] != "locations:0"
        started = time.perf_counter_ns()
        worker.submit("favorite", asset_id=1, favorite=True).result(timeout=10)
        record_property("location_migration_active_favorite_ms", round((time.perf_counter_ns() - started) / 1_000_000, 2))
        paused.set()
        time.sleep(0.15)  # Allow an already-submitted bounded batch to finish.
        paused_cursor = service.catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))[0]
        time.sleep(0.15)
        assert service.catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))[0] == paused_cursor
        started = time.perf_counter_ns()
        worker.submit("favorite", asset_id=1, favorite=False).result(timeout=10)
        concurrent_ms = (time.perf_counter_ns() - started) / 1_000_000
        record_property("location_migration_paused_favorite_ms", round(concurrent_ms, 2))
        paused.clear()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if service.catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))[0] != paused_cursor:
                break
            time.sleep(0.005)
        else:
            raise AssertionError("video migration did not resume")
        context.shutdown_requested.set()
        runner.join(timeout=10)
        assert not runner.is_alive()
        saved = service.catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))[0]
        assert saved.startswith("locations:")
        assert service.catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_VERSION_KEY,)) is None
    finally:
        context._refresher = None
        context.close()
    resumed = ApiContext(settings)
    try:
        resumed_service = resumed.service()
        assert resumed.initialize_effective_time_after_lock()
        assert resumed_service.catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))[0] == saved
        resumed._run_effective_time_backfill()
        assert resumed_service.catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_VERSION_KEY,))[0] == "1"
        assert resumed_service.catalog.read_one("SELECT asset_id FROM asset_favorites WHERE asset_id=1") is None
    finally:
        resumed.close()
