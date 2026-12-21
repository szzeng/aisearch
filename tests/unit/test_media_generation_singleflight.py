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


def test_promote_waiting_background_media_without_duplicate_work(tmp_path, monkeypatch) -> None:
    from photo_search.api import media_generation as media
    from photo_search.media import raw_cr2

    promoted_all = threading.Event()
    count = 0
    wake = raw_cr2.wake_scheduler

    def count_promotions(*args):
        nonlocal count
        count += 1  # Called while the single-flight condition is held.
        if count == 3:
            promoted_all.set()
        wake(*args)

    monkeypatch.setattr(raw_cr2, "wake_scheduler", count_promotions)

    db_path = tmp_path / "catalog.db"
    with sqlite3.connect(db_path):
        pass
    service = SimpleNamespace(catalog=SimpleNamespace(db_path=db_path), data_root=tmp_path,
                              disk_usage=shutil.disk_usage, wall_clock_ms=lambda: 1)
    background = threading.BoundedSemaphore(1)
    assert background.acquire()
    monkeypatch.setattr(media, "_BACKGROUND_MEDIA_GENERATION_SLOTS", background)
    calls = []
    entered = threading.Event()
    release = threading.Event()

    def generate(*_args):
        calls.append(1)
        entered.set()
        assert release.wait(5)

    with ThreadPoolExecutor(max_workers=4) as executor:
        warm = executor.submit(generate_one_in_worker, service, 17, "thumbnail",
                               generator=generate, foreground=False)
        deadline = time.monotonic() + 5
        while media._generation_key(service, 17, "thumbnail") not in media._MEDIA_GENERATION_INFLIGHT:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        requests = [executor.submit(generate_one_in_worker, service, 17, "thumbnail",
                                    generator=generate, raw_lane=True) for _ in range(3)]
        assert entered.wait(3), "promoted task remained behind the occupied background slot"
        assert promoted_all.wait(3)
        release.set()
        warm.result(timeout=5)
        for request in requests:
            request.result(timeout=5)
    background.release()
    assert calls == [1]
    assert media._generation_key(service, 17, "thumbnail") not in media._MEDIA_GENERATION_INFLIGHT


def test_failed_background_task_allows_waiting_foreground_retry(tmp_path) -> None:
    db_path = tmp_path / "catalog.db"
    with sqlite3.connect(db_path):
        pass
    service = SimpleNamespace(catalog=SimpleNamespace(db_path=db_path), data_root=tmp_path,
                              disk_usage=shutil.disk_usage, wall_clock_ms=lambda: 1)
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def fail(*_args):
        entered.set()
        assert release.wait(5)
        raise ValueError("warm failed")

    with ThreadPoolExecutor(max_workers=2) as executor:
        warm = executor.submit(generate_one_in_worker, service, 18, "thumbnail",
                               generator=fail, foreground=False)
        assert entered.wait(5)
        request = executor.submit(generate_one_in_worker, service, 18, "thumbnail",
                                  generator=lambda *_: calls.append(1))
        time.sleep(0.1)
        release.set()
        with pytest.raises(ValueError, match="warm failed"):
            warm.result(timeout=5)
        request.result(timeout=5)
    assert calls == [1]


def test_promote_existing_raw_waiter_and_reuse_running_decode(tmp_path, monkeypatch) -> None:
    from photo_search.api import media_generation as media
    from photo_search.media import raw_cr2

    db_path = tmp_path / "catalog.db"
    with sqlite3.connect(db_path):
        pass
    service = SimpleNamespace(catalog=SimpleNamespace(db_path=db_path), data_root=tmp_path,
                              disk_usage=shutil.disk_usage, wall_clock_ms=lambda: 1)
    source = tmp_path / "image.arw"
    second_waiting = threading.Event()
    count = 0
    wake = raw_cr2.wake_scheduler

    def count_promotions(*args):
        nonlocal count
        count += 1
        if count == 2:
            second_waiting.set()
        wake(*args)

    monkeypatch.setattr(raw_cr2, "wake_scheduler", count_promotions)
    decoding = threading.Event()
    release = threading.Event()
    calls = []

    def generate(*_args):
        with raw_cr2.processing_slot(source):
            calls.append(1)
            decoding.set()
            assert release.wait(5)

    held = threading.Event()
    unlock = threading.Event()

    def hold_slot():
        with raw_cr2.processing_slot(source):
            held.set()
            assert unlock.wait(5)

    with ThreadPoolExecutor(max_workers=5) as executor:
        holder = executor.submit(hold_slot)
        assert held.wait(5)
        warm = executor.submit(generate_one_in_worker, service, 19, "thumbnail",
                               generator=generate, foreground=False)
        deadline = time.monotonic() + 5
        while True:
            with raw_cr2._RAW_CONDITION:
                queued = list(raw_cr2._RAW_QUEUES[raw_cr2.BACKGROUND])
            if queued:
                break
            assert time.monotonic() < deadline
            time.sleep(0.01)
        request = executor.submit(generate_one_in_worker, service, 19, "thumbnail",
                                  generator=generate, raw_lane=True)
        deadline = time.monotonic() + 5
        while True:
            with raw_cr2._RAW_CONDITION:
                promoted = list(raw_cr2._RAW_QUEUES[raw_cr2.FOREGROUND])
            if promoted:
                break
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert promoted == queued
        assert media._MEDIA_GENERATION_INFLIGHT[media._generation_key(service, 19, "thumbnail")].state == "waiting_raw"
        unlock.set()
        holder.result(timeout=5)
        assert decoding.wait(5)
        another = executor.submit(generate_one_in_worker, service, 19, "thumbnail",
                                   generator=generate, raw_lane=True)
        assert second_waiting.wait(5)
        release.set()
        for future in (warm, request, another):
            future.result(timeout=5)
    assert calls == [1]


def test_promotion_while_background_acquire_returns_uses_foreground_slot(tmp_path, monkeypatch):
    from photo_search.api import media_generation as media
    from photo_search.media import raw_cr2

    db_path = tmp_path / "catalog.db"
    with sqlite3.connect(db_path):
        pass
    service = SimpleNamespace(catalog=SimpleNamespace(db_path=db_path), data_root=tmp_path,
                              disk_usage=shutil.disk_usage, wall_clock_ms=lambda: 1)
    blocked = threading.Event()
    unblock = threading.Event()
    promoted = threading.Event()
    foreground = threading.BoundedSemaphore(1)
    assert foreground.acquire()

    class BackgroundSlot:
        def __init__(self):
            self.slot = threading.BoundedSemaphore(1)

        def acquire(self, timeout):
            blocked.set()
            assert unblock.wait(5)
            return self.slot.acquire(timeout=timeout)

        def release(self):
            self.slot.release()

    monkeypatch.setattr(media, "_BACKGROUND_MEDIA_GENERATION_SLOTS", BackgroundSlot())
    monkeypatch.setattr(media, "_RAW_MEDIA_GENERATION_SLOTS", foreground)
    original_wake = raw_cr2.wake_scheduler

    def wake(*args):
        original_wake(*args)
        promoted.set()

    monkeypatch.setattr(raw_cr2, "wake_scheduler", wake)
    entered = threading.Event()
    with ThreadPoolExecutor(max_workers=2) as executor:
        warm = executor.submit(generate_one_in_worker, service, 44, "thumbnail",
                               generator=lambda *_: entered.set(), foreground=False)
        assert blocked.wait(5)
        request = executor.submit(generate_one_in_worker, service, 44, "thumbnail",
                                  generator=lambda *_: entered.set(), raw_lane=True)
        assert promoted.wait(5)
        unblock.set()
        assert not entered.wait(0.3)
        foreground.release()
        warm.result(timeout=5)
        request.result(timeout=5)
    assert entered.is_set()


def test_unpublished_normal_result_allows_foreground_to_take_over(tmp_path, monkeypatch):
    from photo_search.api import media_generation as media
    from photo_search.media import raw_cr2

    db_path = tmp_path / "catalog.db"
    with sqlite3.connect(db_path):
        pass
    service = SimpleNamespace(catalog=SimpleNamespace(db_path=db_path), data_root=tmp_path,
                              disk_usage=shutil.disk_usage, wall_clock_ms=lambda: 1)
    entered, release, joined = threading.Event(), threading.Event(), threading.Event()
    wake = raw_cr2.wake_scheduler

    def observe(*args):
        wake(*args)
        joined.set()

    monkeypatch.setattr(raw_cr2, "wake_scheduler", observe)

    def no_artifact(*_args):
        entered.set()
        assert release.wait(5)
        return False

    calls = []
    with ThreadPoolExecutor(max_workers=2) as executor:
        warm = executor.submit(generate_one_in_worker, service, 45, "thumbnail",
                               generator=no_artifact, foreground=False)
        assert entered.wait(5)
        request = executor.submit(generate_one_in_worker, service, 45, "thumbnail",
                                  generator=lambda *_: calls.append("retry"))
        assert joined.wait(5)
        release.set()
        warm.result(timeout=5)
        request.result(timeout=5)
    assert calls == ["retry"]
    assert media._generation_key(service, 45, "thumbnail") not in media._MEDIA_GENERATION_INFLIGHT


def test_pipeline_summary_only_shares_published_artifact():
    from photo_search.api.media_generation import generate_one

    service = SimpleNamespace(generate_media=lambda *_args, **_kwargs: {
        "generated": 0, "already_published": 0, "source_missing": 1,
    })
    assert generate_one(service, 1, "thumbnail") is False
    service.generate_media = lambda *_args, **_kwargs: {"generated": 1, "already_published": 0}
    assert generate_one(service, 1, "thumbnail") is True
    service.generate_media = lambda *_args, **_kwargs: {"generated": 0, "already_published": 1}
    assert generate_one(service, 1, "thumbnail") is True


def test_cancelled_waiter_does_not_promote_and_catalogs_are_isolated(tmp_path):
    from photo_search.api import media_generation as media

    def make_service(name):
        root = tmp_path / name
        root.mkdir()
        db = root / "catalog.db"
        with sqlite3.connect(db):
            pass
        return SimpleNamespace(catalog=SimpleNamespace(db_path=db), data_root=root,
                               disk_usage=shutil.disk_usage, wall_clock_ms=lambda: 1)

    first, second = make_service("first"), make_service("second")
    entered, release = threading.Event(), threading.Event()
    stop = threading.Event()
    stop.set()

    def wait(*_args):
        entered.set()
        assert release.wait(5)

    with ThreadPoolExecutor(max_workers=2) as executor:
        warm = executor.submit(generate_one_in_worker, first, 46, "thumbnail",
                               generator=wait, foreground=False)
        assert entered.wait(5)
        with pytest.raises(ApiError, match="stopped during shutdown"):
            generate_one_in_worker(first, 46, "thumbnail", stop=stop)
        task = media._MEDIA_GENERATION_INFLIGHT[media._generation_key(first, 46, "thumbnail")]
        assert not task.promoted.is_set()
        independent = executor.submit(generate_one_in_worker, second, 46, "thumbnail",
                                      generator=lambda *_: None)
        independent.result(timeout=5)
        release.set()
        warm.result(timeout=5)


def test_raw_lane_upgrade_discards_stale_normal_foreground_slot(tmp_path, monkeypatch):
    from photo_search.api import media_generation as media
    from photo_search.media import raw_cr2

    db = tmp_path / "catalog.db"
    with sqlite3.connect(db):
        pass
    service = SimpleNamespace(catalog=SimpleNamespace(db_path=db), data_root=tmp_path,
                              disk_usage=shutil.disk_usage, wall_clock_ms=lambda: 1)
    blocked, unblock, first_joined, second_joined, entered = (threading.Event() for _ in range(5))
    background = threading.BoundedSemaphore(1)
    raw_slot = threading.BoundedSemaphore(1)
    assert background.acquire()
    assert raw_slot.acquire()

    class NormalSlot:
        def __init__(self):
            self.slot = threading.BoundedSemaphore(1)

        def acquire(self, timeout):
            blocked.set()
            assert unblock.wait(5)
            return self.slot.acquire(timeout=timeout)

        def release(self):
            self.slot.release()

    monkeypatch.setattr(media, "_BACKGROUND_MEDIA_GENERATION_SLOTS", background)
    monkeypatch.setattr(media, "_MEDIA_GENERATION_SLOTS", NormalSlot())
    monkeypatch.setattr(media, "_RAW_MEDIA_GENERATION_SLOTS", raw_slot)
    wake = raw_cr2.wake_scheduler
    count = 0

    def observe(*args):
        nonlocal count
        wake(*args)
        count += 1
        (first_joined if count == 1 else second_joined).set()

    monkeypatch.setattr(raw_cr2, "wake_scheduler", observe)
    with ThreadPoolExecutor(max_workers=3) as executor:
        warm = executor.submit(generate_one_in_worker, service, 47, "thumbnail",
                               generator=lambda *_: entered.set(), foreground=False)
        normal = executor.submit(generate_one_in_worker, service, 47, "thumbnail",
                                 generator=lambda *_: entered.set(), raw_lane=False)
        assert first_joined.wait(5)
        assert blocked.wait(5)
        raw = executor.submit(generate_one_in_worker, service, 47, "thumbnail",
                              generator=lambda *_: entered.set(), raw_lane=True)
        assert second_joined.wait(5)
        unblock.set()
        assert not entered.wait(0.3)
        raw_slot.release()
        for future in (warm, normal, raw):
            future.result(timeout=5)
    background.release()
    assert entered.is_set()
