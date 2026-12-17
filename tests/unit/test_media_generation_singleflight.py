from __future__ import annotations

import shutil
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from photo_search.api.errors import ApiError
from photo_search.api.media_generation import generate_one_in_worker


def test_same_asset_pre_warm_and_request_share_one_cold_decode(tmp_path) -> None:
    db_path = tmp_path / "catalog.db"
    with sqlite3.connect(db_path):
        pass
    service = SimpleNamespace(
        catalog=SimpleNamespace(db_path=db_path),
        data_root=tmp_path,
        disk_usage=shutil.disk_usage,
        wall_clock_ms=lambda: 1,
    )
    entered = threading.Event()
    release = threading.Event()
    state_lock = threading.Lock()
    published = False
    decode_count = 0

    def generate(_worker_service, _asset_id: int, _kind: str) -> None:
        nonlocal published, decode_count
        with state_lock:
            if published:
                return
            decode_count += 1
        entered.set()
        assert release.wait(timeout=5)
        with state_lock:
            published = True

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(
            generate_one_in_worker, service, 7, "thumbnail", generator=generate
        )
        assert entered.wait(timeout=5)
        second = executor.submit(
            generate_one_in_worker, service, 7, "thumbnail", generator=generate
        )
        release.set()
        first.result(timeout=5)
        second.result(timeout=5)

    assert decode_count == 1


def test_shutdown_releases_same_key_and_slot_waiters_without_interrupting_active_work(tmp_path) -> None:
    db_path = tmp_path / "catalog.db"
    with sqlite3.connect(db_path):
        pass
    service = SimpleNamespace(catalog=SimpleNamespace(db_path=db_path), data_root=tmp_path,
                              disk_usage=shutil.disk_usage, wall_clock_ms=lambda: 1)
    stop = threading.Event()
    release = threading.Event()
    both_started = threading.Barrier(3)
    calls = []

    def slow(_service, asset_id, _kind):
        calls.append(asset_id)
        both_started.wait(timeout=5)
        assert release.wait(timeout=5)

    with ThreadPoolExecutor(max_workers=4) as executor:
        active = [executor.submit(generate_one_in_worker, service, i, "thumbnail",
                                  generator=slow, stop=stop) for i in (1, 2)]
        both_started.wait(timeout=5)
        same = executor.submit(generate_one_in_worker, service, 1, "thumbnail",
                               generator=slow, stop=stop)
        slot = executor.submit(generate_one_in_worker, service, 3, "thumbnail",
                               generator=slow, stop=stop)
        time.sleep(0.2)
        stop.set()
        for future in (same, slot):
            with pytest.raises(ApiError, match="stopped during shutdown"):
                future.result(timeout=2)
        assert all(not f.done() for f in active)
        release.set()
        for future in active:
            future.result(timeout=5)
    assert sorted(calls) == [1, 2]

    # Both the single-flight key and the bounded semaphore remain reusable.
    generate_one_in_worker(service, 3, "thumbnail", generator=lambda *_: None)


def test_generation_failure_releases_key_and_slot(tmp_path) -> None:
    db_path = tmp_path / "catalog.db"
    with sqlite3.connect(db_path):
        pass
    service = SimpleNamespace(catalog=SimpleNamespace(db_path=db_path), data_root=tmp_path,
                              disk_usage=shutil.disk_usage, wall_clock_ms=lambda: 1)

    def fail(*_args):
        raise ValueError("synthetic failure")

    with pytest.raises(ValueError, match="synthetic failure"):
        generate_one_in_worker(service, 7, "thumbnail", generator=fail)
    generate_one_in_worker(service, 7, "thumbnail", generator=lambda *_: None)
