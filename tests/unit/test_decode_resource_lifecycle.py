from contextlib import contextmanager
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from PIL import Image

from photo_search.face import processor as face
from photo_search.media import raw_cr2
from photo_search.ocr import processor as ocr


@pytest.mark.parametrize("module", [face, ocr])
@pytest.mark.parametrize("failure", ["verify", "engine", "inference", "none"])
def test_extract_closes_decoded_image_on_success_and_failure(monkeypatch, module, failure):
    image = Image.new("RGB", (8, 8))
    decoded = SimpleNamespace(image=image, source_format="JPEG")
    catalog = SimpleNamespace(read_one=lambda *_: {"sha256": "digest"}, data_root="unused")
    monkeypatch.setattr(module, "_resolve_location", lambda *_: {"absolute_path": "unused", "location_id": 1})
    monkeypatch.setattr(module, "_stat_pair", lambda *_: (0, 0))
    monkeypatch.setattr(module, "_hash_file", lambda *_, check=None: "digest")
    monkeypatch.setattr(module, "_decode", lambda *args, **kwargs: decoded)
    exited = []

    @contextmanager
    def slot(*args, **kwargs):
        try:
            yield
        finally:
            with pytest.raises(ValueError, match="closed"):
                image.getpixel((0, 0))
            exited.append(True)

    monkeypatch.setattr(raw_cr2, "processing_slot", slot)

    def verify(*_):
        if failure == "verify":
            raise RuntimeError("verify")

    def engine(*args, **kwargs):
        if failure == "engine":
            raise RuntimeError("engine")
        return object()

    def inference(*args, **kwargs):
        if failure == "inference":
            raise RuntimeError("inference")
        return object()

    monkeypatch.setattr(module, "_verify_unchanged", verify)
    monkeypatch.setattr(module, "analyze_image" if module is face else "recognize_image", inference)
    monkeypatch.setattr(module, "build_payload", lambda **_: {"ok": True})
    monkeypatch.setattr(module, "validate_payload", lambda _: None)
    kwargs = {"asset_id": 1, "input_revision": "digest", "engine_cache": SimpleNamespace(engine=engine)}
    if failure == "none":
        assert module.extract_for_asset(catalog, **kwargs) == {"ok": True}
    else:
        with pytest.raises(RuntimeError, match=failure):
            module.extract_for_asset(catalog, **kwargs)
    with pytest.raises(ValueError, match="closed"):
        image.getpixel((0, 0))
    assert exited == [True]


def test_raw_slot_bounds_lifetime_and_waiter_can_cancel(tmp_path):
    path = tmp_path / "synthetic.arw"
    entered = Event()
    release = Event()
    acquired = Event()

    def holder():
        with raw_cr2.processing_slot(path):
            entered.set()
            assert release.wait(5)

    def waiter():
        with raw_cr2.processing_slot(path):
            acquired.set()

    first = Thread(target=holder)
    second = Thread(target=waiter)
    first.start()
    assert entered.wait(2)
    second.start()
    assert not acquired.wait(0.2)
    checks = []

    def cancel_after_wait():
        checks.append(True)
        if len(checks) > 1:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        with raw_cr2.processing_slot(path, check=cancel_after_wait):
            pass
    with raw_cr2.processing_slot(tmp_path / "not-raw.jpg"):
        pass
    release.set()
    first.join(2)
    second.join(2)
    assert not first.is_alive() and not second.is_alive() and acquired.is_set()
    with pytest.raises(RuntimeError, match="failed"):
        with raw_cr2.processing_slot(path):
            raise RuntimeError("failed")
    with raw_cr2.processing_slot(path):
        pass


def test_pair_cancellation_while_waiting_does_not_spend_retry(tmp_path, monkeypatch):
    from photo_search.media.pipeline import MediaGenerator, MediaTarget

    source = tmp_path / "sample.cr2"
    source.write_bytes(b"II*\x00" + bytes(4) + b"CR\x02\x00")
    info = source.stat()
    row = {"root_path": str(tmp_path), "relative_path": source.name, "availability": "PRESENT",
           "size": info.st_size, "mtime_ns": info.st_mtime_ns, "location_id": 1}
    catalog = SimpleNamespace(read_all=lambda *_: [row])
    cache = SimpleNamespace(artifact_path=lambda **_: tmp_path / "missing.jpg",
                            is_published=lambda _: False,
                            read_failure=lambda **_: None)
    generator = MediaGenerator(catalog, cache=cache, data_root=tmp_path, min_free_bytes=0)
    claims = []
    monkeypatch.setattr(generator, "_claim_raw_format_retry", lambda *_: claims.append(1))

    def cancel():
        raise RuntimeError("cancelled before retry")

    with pytest.raises(RuntimeError, match="cancelled before retry"):
        generator.build_cr2_pair(MediaTarget(asset_id=1, sha256="a" * 64, byte_size=info.st_size, photo_checked=True),
                                 retry_failed_kinds=["thumbnail"], wait_check=cancel)
    assert not claims


def test_media_batch_cancellation_interrupts_wait_for_raw_slot(tmp_path):
    from photo_search.media.cache import MediaCache
    from photo_search.media.contract import THUMBNAIL_SPEC
    from photo_search.media.pipeline import MediaGenerator, MediaInterrupted, MediaTarget

    source = tmp_path / "sample.cr2"
    source.write_bytes(b"II*\x00" + bytes(4) + b"CR\x02\x00")
    info = source.stat()
    row = {"root_path": str(tmp_path), "relative_path": source.name, "availability": "PRESENT",
           "size": info.st_size, "mtime_ns": info.st_mtime_ns, "location_id": 1}
    catalog = SimpleNamespace(read_all=lambda *_: [row])
    cache = MediaCache.open(tmp_path / "data")
    generator = MediaGenerator(catalog, cache=cache, data_root=tmp_path / "data", min_free_bytes=0)
    target = MediaTarget(asset_id=1, sha256="a" * 64, byte_size=info.st_size, photo_checked=True)
    started, cancelled, finished = Event(), Event(), Event()
    errors = []

    def cancel():
        started.set()
        return cancelled.is_set()

    def worker():
        try:
            generator.run(THUMBNAIL_SPEC, [target], cancel_check=cancel)
        except Exception as error:
            errors.append(error)
        finally:
            finished.set()

    with raw_cr2.processing_slot(source):
        thread = Thread(target=worker)
        thread.start()
        assert started.wait(2)
        assert not finished.wait(0.2)
        cancelled.set()
        assert finished.wait(2)
        thread.join(2)
    assert len(errors) == 1 and isinstance(errors[0], MediaInterrupted)
    assert cache.read_failure(spec=THUMBNAIL_SPEC, sha256=target.sha256) is None


@pytest.mark.parametrize("module,cancel_error", [(face, face.FaceCancelled), (ocr, ocr.OcrCancelled)])
def test_face_and_ocr_cancel_while_waiting_for_raw_slot(tmp_path, monkeypatch, module, cancel_error):
    source = tmp_path / "synthetic.arw"
    catalog = SimpleNamespace(read_one=lambda *_: {"sha256": "digest"}, data_root=tmp_path)
    monkeypatch.setattr(module, "_resolve_location", lambda *_: {"absolute_path": source, "location_id": 1})
    monkeypatch.setattr(module, "_stat_pair", lambda *_: (0, 0))
    monkeypatch.setattr(module, "_hash_file", lambda *_, check=None: "digest")
    decoded = []
    monkeypatch.setattr(module, "_decode", lambda *args, **kwargs: decoded.append(True))
    started, cancelled, finished = Event(), Event(), Event()
    errors = []

    def check_cancel():
        started.set()
        return cancelled.is_set()

    def worker():
        try:
            module.extract_for_asset(catalog, asset_id=1, input_revision="digest", cancel=check_cancel)
        except Exception as error:
            errors.append(error)
        finally:
            finished.set()

    with raw_cr2.processing_slot(source):
        thread = Thread(target=worker)
        thread.start()
        assert started.wait(2)
        assert not finished.wait(0.2)
        cancelled.set()
        assert finished.wait(2)
        thread.join(2)
    assert len(errors) == 1 and isinstance(errors[0], cancel_error)
    assert decoded == []
    with raw_cr2.processing_slot(source):
        pass


def test_ocr_raw_wait_deadline_stops_before_decode(tmp_path, monkeypatch):
    from photo_search.catalog.errors import OCR_DEADLINE_EXCEEDED, CatalogError

    source = tmp_path / "synthetic.arw"
    catalog = SimpleNamespace(read_one=lambda *_: {"sha256": "digest"}, data_root=tmp_path)
    monkeypatch.setattr(ocr, "_resolve_location", lambda *_: {"absolute_path": source, "location_id": 1})
    monkeypatch.setattr(ocr, "_stat_pair", lambda *_: (0, 0))
    monkeypatch.setattr(ocr, "_hash_file", lambda *_: "digest")
    decoded = []
    monkeypatch.setattr(ocr, "_decode", lambda *_: decoded.append(True))
    times = iter((0.0, 0.2))
    errors, finished = [], Event()

    def worker():
        try:
            ocr.extract_for_asset(catalog, asset_id=1, input_revision="digest",
                                  deadline_ms=100, clock=lambda: next(times))
        except Exception as error:
            errors.append(error)
        finally:
            finished.set()

    with raw_cr2.processing_slot(source):
        thread = Thread(target=worker)
        thread.start()
        assert finished.wait(2)
        thread.join(2)
    assert len(errors) == 1 and isinstance(errors[0], CatalogError)
    assert errors[0].code == OCR_DEADLINE_EXCEEDED
    assert decoded == []
    with raw_cr2.processing_slot(source):
        pass


def test_ocr_raw_wait_is_deducted_from_recognition_budget(tmp_path, monkeypatch):
    source = tmp_path / "synthetic.arw"
    catalog = SimpleNamespace(read_one=lambda *_: {"sha256": "digest"}, data_root=tmp_path)
    monkeypatch.setattr(ocr, "_resolve_location", lambda *_: {"absolute_path": source, "location_id": 1})
    monkeypatch.setattr(ocr, "_stat_pair", lambda *_: (0, 0))
    monkeypatch.setattr(ocr, "_hash_file", lambda *_: "digest")
    monkeypatch.setattr(ocr, "_verify_unchanged", lambda *_: None)
    monkeypatch.setattr(ocr, "_decode", lambda *_: SimpleNamespace(image=Image.new("RGB", (2, 2)), source_format="ARW"))
    monkeypatch.setattr(ocr, "build_payload", lambda **_: {"ok": True})
    monkeypatch.setattr(ocr, "validate_payload", lambda _: None)
    budgets = []
    monkeypatch.setattr(ocr, "recognize_image", lambda *_, **kwargs: budgets.append(kwargs["deadline_ms"]) or object())

    @contextmanager
    def delayed_slot(*_, check):
        check()
        check()
        yield

    monkeypatch.setattr(raw_cr2, "processing_slot", delayed_slot)
    times = iter((0.0, 0.04))
    assert ocr.extract_for_asset(catalog, asset_id=1, input_revision="digest", deadline_ms=100,
                                 clock=lambda: next(times), engine_cache=SimpleNamespace(engine=lambda *_, **__: object())) == {"ok": True}
    assert budgets == [60]


def test_foreground_overtakes_background_and_background_progresses(tmp_path):
    import time

    path = tmp_path / "test.arw"
    acquired = []
    threads = []
    entered = Event()
    release = Event()

    def hold():
        with raw_cr2.processing_slot(path):
            entered.set()
            assert release.wait(5)

    def worker(name, priority):
        with raw_cr2.processing_slot(path, priority=priority):
            acquired.append(name)

    def wait_queue(priority, count):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            with raw_cr2._RAW_CONDITION:
                if len(raw_cr2._RAW_QUEUES[priority]) >= count:
                    return
            Event().wait(0.01)
        pytest.fail("RAW waiter did not enter queue")

    holder = Thread(target=hold)
    holder.start()
    assert entered.wait(2)
    try:
        for name, priority in [("background", raw_cr2.BACKGROUND), *[(str(i), raw_cr2.FOREGROUND) for i in range(5)]]:
            thread = Thread(target=worker, args=(name, priority))
            thread.start()
            threads.append(thread)
            wait_queue(priority, 1 if priority == raw_cr2.BACKGROUND else int(name) + 1)
    finally:
        release.set()
    holder.join(3)
    for thread in threads:
        thread.join(3)
        assert not thread.is_alive()
    assert acquired[:3] == ["0", "1", "2"]
    assert acquired[3] == "background"
    assert acquired[4:] == ["3", "4"]


def test_raw_cache_rechecked_after_wait(tmp_path, monkeypatch):
    from photo_search.media import pipeline
    from photo_search.media.cache import MediaCache
    from photo_search.media.contract import THUMBNAIL_SPEC
    from photo_search.media.pipeline import MediaGenerator, MediaTarget

    source = tmp_path / "sample.arw"
    source.write_bytes(b"synthetic")
    info = source.stat()
    row = {"root_path": str(tmp_path), "relative_path": source.name, "availability": "PRESENT",
           "size": info.st_size, "mtime_ns": info.st_mtime_ns, "location_id": 1}
    cache = MediaCache.open(tmp_path / "data")
    generator = MediaGenerator(SimpleNamespace(read_all=lambda *_: [row]), cache=cache,
                               data_root=tmp_path / "data", min_free_bytes=0)
    target = MediaTarget(asset_id=1, sha256="b" * 64, byte_size=info.st_size, photo_checked=True)
    waiting = Event()
    finished = Event()
    outcomes = []
    monkeypatch.setattr(pipeline, "load_normalized", lambda *a, **k: pytest.fail("decoded published artifact"))

    def worker():
        try:
            outcomes.append(generator.build(THUMBNAIL_SPEC, target, wait_check=waiting.set))
        finally:
            finished.set()

    with raw_cr2.processing_slot(source):
        thread = Thread(target=worker)
        thread.start()
        assert waiting.wait(2)
        artifact = cache.artifact_path(spec=THUMBNAIL_SPEC, sha256=target.sha256)
        cache.publish(artifact, b"published")
    assert finished.wait(3)
    thread.join(3)
    assert outcomes[0].state == pipeline.STATE_PUBLISHED


def test_paused_background_waiter_does_not_hold_raw_scheduler(tmp_path):
    path = tmp_path / "pause.arw"
    from photo_search.refresh.pause import RefreshPause

    paused, foreground_done = RefreshPause(), Event()
    paused.pause()

    def check():
        pass

    check.raw_pause_control = paused

    def background():
        with raw_cr2.processing_slot(path, check=check):
            pass

    def foreground():
        with raw_cr2.processing_slot(path, priority=raw_cr2.FOREGROUND):
            foreground_done.set()

    with raw_cr2.processing_slot(path):
        bg = Thread(target=background)
        bg.start()
        import time
        deadline = time.monotonic() + 2
        while paused.state() != "PAUSED" and time.monotonic() < deadline:
            Event().wait(0.01)
        assert paused.state() == "PAUSED"
    try:
        for _ in range(5):
            foreground_done.clear()
            fg = Thread(target=foreground)
            fg.start()
            assert foreground_done.wait(2)
            fg.join(3)
            assert not fg.is_alive()
    finally:
        paused.resume()
        bg.join(3)
    assert not bg.is_alive()


def test_pair_releases_raw_before_publish_and_same_artifact_waits(tmp_path, monkeypatch):
    from photo_search.media import pipeline
    from photo_search.media.cache import MediaCache
    from photo_search.media.contract import THUMBNAIL_SPEC
    from photo_search.media.pipeline import MediaGenerator, MediaTarget

    source = tmp_path / "test.cr2"
    source.write_bytes(b"II*\x00" + bytes(4) + b"CR\x02\x00")
    stat = source.stat()
    row = {"root_path": str(tmp_path), "relative_path": source.name, "availability": "PRESENT",
           "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "location_id": 1}
    cache = MediaCache.open(tmp_path / "data")
    generator = MediaGenerator(SimpleNamespace(read_all=lambda *_: [row]), cache=cache,
                               data_root=tmp_path / "data", min_free_bytes=0)
    target = MediaTarget(asset_id=1, sha256="c" * 64, byte_size=stat.st_size, photo_checked=True)
    publishing, release, second_done = Event(), Event(), Event()
    calls, outputs = [], {}
    original_publish = cache.publish

    def decode(*args, **kwargs):
        calls.append(1)
        return SimpleNamespace(image=Image.new("RGB", (8, 8)), source_format="CR2",
                               width=8, height=8, orientation=1)

    def publish(path, payload):
        if not publishing.is_set():
            publishing.set()
            assert release.wait(5)
        return original_publish(path, payload)

    monkeypatch.setattr(pipeline, "load_normalized", decode)
    monkeypatch.setattr(cache, "publish", publish)
    first = Thread(target=lambda: outputs.update(pair=generator.build_cr2_pair(target)))
    def second_build():
        try:
            outputs["single"] = generator.build(THUMBNAIL_SPEC, target)
        finally:
            second_done.set()

    first.start()
    assert publishing.wait(2)
    second = Thread(target=second_build)
    second.start()
    try:
        assert not second_done.wait(0.2)
        with raw_cr2.processing_slot(tmp_path / "different.arw"):
            pass
    finally:
        release.set()
        first.join(4)
        second.join(4)
    assert not first.is_alive() and not second.is_alive()
    assert second_done.is_set()
    assert len(calls) == 1
    assert outputs["single"].state == pipeline.STATE_PUBLISHED


def test_bounded_raw_waiters_leave_ordinary_and_default_pool_available(monkeypatch):
    import asyncio

    from photo_search.api import routes

    async def scenario():
        raw_lane, normal_lane = asyncio.Semaphore(1), asyncio.Semaphore(2)
        started, release = Event(), Event()
        shutdown = Event()
        def blocked(stop):
            started.set()
            assert release.wait(5)
            return stop.is_set()
        stop = routes._MediaStop(shutdown)
        first = asyncio.create_task(routes._bounded_media_call(
            raw_lane, blocked, stop, worker_stop=stop))
        assert await asyncio.to_thread(started.wait, 2)
        waiting = [asyncio.create_task(routes._bounded_media_call(
            raw_lane, lambda: None, worker_stop=routes._MediaStop(shutdown))) for _ in range(20)]
        try:
            result = await asyncio.wait_for(routes._bounded_media_call(
                normal_lane, lambda: "jpeg", worker_stop=routes._MediaStop(shutdown)), 2)
            assert result == "jpeg"
            assert await asyncio.wait_for(asyncio.to_thread(lambda: "heartbeat"), 2) == "heartbeat"
            shutdown.set()
            for task in waiting:
                with pytest.raises(routes.ApiError, match="stopped"):
                    await asyncio.wait_for(task, 2)
        finally:
            release.set()
            await first
    asyncio.run(scenario())


def test_disconnect_cancels_queued_raw_request_without_starting_worker():
    import asyncio

    from photo_search.api import routes

    async def scenario():
        slot = asyncio.Semaphore(1)
        await slot.acquire()
        disconnected = asyncio.Event()
        started = Event()
        stop = routes._MediaStop(Event())
        request = SimpleNamespace(is_disconnected=lambda: disconnected.wait())
        task = asyncio.create_task(routes._request_media_call(
            request, slot, started.set, worker_stop=stop))
        await asyncio.sleep(0.05)
        disconnected.set()
        with pytest.raises(routes.ApiError, match="disconnected"):
            await asyncio.wait_for(task, 2)
        assert not started.is_set()
        slot.release()
        assert stop.is_set()
    asyncio.run(scenario())


def test_publication_reservation_releases_after_failure(tmp_path):
    from photo_search.media import raw_publication

    artifact = tmp_path / "artifact.jpg"
    raw_publication.reserve([artifact])
    finished = Event()
    def waiter():
        raw_publication.reserve([artifact])
        raw_publication.finish([artifact])
        finished.set()

    thread = Thread(target=waiter)
    thread.start()
    try:
        assert not finished.wait(0.15)
    finally:
        raw_publication.finish([artifact])
        thread.join(2)
    assert finished.is_set()
    assert not raw_publication.any_pending([artifact])


def test_failed_single_publish_releases_reservation_and_can_retry(tmp_path, monkeypatch):
    from photo_search.catalog.errors import CatalogError
    from photo_search.media import pipeline, raw_publication
    from photo_search.media.cache import MediaCache
    from photo_search.media.contract import THUMBNAIL_SPEC
    from photo_search.media.pipeline import MediaGenerator, MediaTarget

    source = tmp_path / "test.cr2"
    source.write_bytes(b"II*\x00" + bytes(4) + b"CR\x02\x00")
    stat = source.stat()
    row = {"root_path": str(tmp_path), "relative_path": source.name, "availability": "PRESENT",
           "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "location_id": 1}
    cache = MediaCache.open(tmp_path / "data")
    generator = MediaGenerator(SimpleNamespace(read_all=lambda *_: [row]), cache=cache,
                               data_root=tmp_path / "data", min_free_bytes=0)
    target = MediaTarget(asset_id=1, sha256="d" * 64, byte_size=stat.st_size, photo_checked=True)
    artifact = cache.artifact_path(spec=THUMBNAIL_SPEC, sha256=target.sha256)
    monkeypatch.setattr(pipeline, "load_normalized", lambda *a, **k: SimpleNamespace(
        image=Image.new("RGB", (8, 8)), source_format="CR2", width=8, height=8, orientation=1))
    original = cache.publish
    def fail(*_):
        raise CatalogError("WRITE_FAILED", "injected publish failure")
    monkeypatch.setattr(cache, "publish", fail)
    with pytest.raises(CatalogError, match="injected publish failure"):
        generator.build(THUMBNAIL_SPEC, target)
    assert not raw_publication.any_pending([artifact])
    monkeypatch.setattr(cache, "publish", original)
    assert generator.build(THUMBNAIL_SPEC, target).state == pipeline.STATE_GENERATED


def test_plain_lane_promotes_raw_fallback_without_recording_failure(tmp_path, monkeypatch):
    from photo_search.media import pipeline
    from photo_search.media.cache import MediaCache
    from photo_search.media.contract import THUMBNAIL_SPEC
    from photo_search.media.pipeline import MediaGenerator, MediaInterrupted, MediaTarget

    source = tmp_path / "fallback.arw"
    source.write_bytes(b"synthetic")
    stat = source.stat()
    row = {"root_path": str(tmp_path), "relative_path": source.name, "availability": "PRESENT",
           "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "location_id": 1}
    cache = MediaCache.open(tmp_path / "data")
    generator = MediaGenerator(SimpleNamespace(read_all=lambda *_: [row]), cache=cache,
                               data_root=tmp_path / "data", min_free_bytes=0)
    target = MediaTarget(asset_id=1, sha256="e" * 64, byte_size=stat.st_size, photo_checked=True)
    monkeypatch.setattr(pipeline, "load_normalized", lambda *a, **k: SimpleNamespace(
        image=Image.new("RGB", (8, 8)), source_format="ARW", width=8, height=8, orientation=1))
    with raw_cr2.scheduling_context(raw_cr2.FOREGROUND, allow_raw=False):
        with pytest.raises(MediaInterrupted, match="RAW_LANE_REQUIRED"):
            generator.build(THUMBNAIL_SPEC, target)
    assert cache.read_failure(spec=THUMBNAIL_SPEC, sha256=target.sha256) is None
    with raw_cr2.scheduling_context(raw_cr2.FOREGROUND, allow_raw=True):
        assert generator.build(THUMBNAIL_SPEC, target).state == pipeline.STATE_GENERATED


def test_promoted_ticket_respects_foreground_burst_and_fifo(tmp_path):
    import time

    path = tmp_path / "fair.arw"
    entered, release = Event(), Event()
    promotion = Event()
    order = []
    threads = []

    def hold():
        with raw_cr2.processing_slot(path, priority=raw_cr2.BACKGROUND):
            entered.set()
            assert release.wait(5)

    def worker(name, priority, signal=None):
        with raw_cr2.scheduling_context(priority, promotion=signal):
            with raw_cr2.processing_slot(path):
                order.append(name)

    def wait_count(priority, count):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with raw_cr2._RAW_CONDITION:
                if len(raw_cr2._RAW_QUEUES[priority]) == count:
                    return
            time.sleep(0.01)
        pytest.fail("ticket did not reach expected queue")

    holder = Thread(target=hold)
    holder.start()
    assert entered.wait(5)
    try:
        for name, priority, signal in [("promoted", raw_cr2.BACKGROUND, promotion),
                                       ("background", raw_cr2.BACKGROUND, None),
                                       ("first", raw_cr2.FOREGROUND, None),
                                       ("second", raw_cr2.FOREGROUND, None)]:
            thread = Thread(target=worker, args=(name, priority, signal))
            thread.start()
            threads.append(thread)
            wait_count(priority, 1 if name in ("promoted", "first") else 2)
        with raw_cr2._RAW_CONDITION:
            ticket = raw_cr2._RAW_QUEUES[raw_cr2.BACKGROUND][0]
            raw_cr2.wake_scheduler(promotion)
            assert raw_cr2._RAW_QUEUES[raw_cr2.FOREGROUND][-1] is ticket
        wait_count(raw_cr2.FOREGROUND, 3)
        with raw_cr2._RAW_CONDITION:
            assert raw_cr2._RAW_QUEUES[raw_cr2.FOREGROUND][-1] is ticket
            assert sum(item is ticket for queue in raw_cr2._RAW_QUEUES.values() for item in queue) == 1
        thread = Thread(target=worker, args=("last", raw_cr2.FOREGROUND))
        thread.start()
        threads.append(thread)
        wait_count(raw_cr2.FOREGROUND, 4)
    finally:
        release.set()
    holder.join(5)
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive()
    assert order == ["first", "second", "promoted", "background", "last"]
    with raw_cr2.processing_slot(path):
        assert raw_cr2._RAW_BUSY


def test_raw_promotion_signal_is_set_under_scheduler_lock():
    promotion = Event()
    started = Event()
    finished = Event()

    def promote():
        started.set()
        raw_cr2.wake_scheduler(promotion)
        finished.set()

    with raw_cr2._RAW_CONDITION:
        thread = Thread(target=promote)
        thread.start()
        assert started.wait(5)
        assert not finished.wait(0.1)
        assert not promotion.is_set()
    thread.join(5)
    assert finished.is_set()
    assert promotion.is_set()


def test_cancel_promoted_raw_waiter_removes_ticket(tmp_path):
    import time

    path = tmp_path / "cancel.arw"
    promotion, cancelled = Event(), Event()
    errors = []

    def check():
        if cancelled.is_set():
            raise RuntimeError("cancelled")

    def waiter():
        try:
            with raw_cr2.scheduling_context(raw_cr2.BACKGROUND, check, promotion=promotion):
                with raw_cr2.processing_slot(path):
                    pytest.fail("cancelled ticket acquired RAW slot")
        except RuntimeError as error:
            errors.append(str(error))

    with raw_cr2.processing_slot(path):
        thread = Thread(target=waiter)
        thread.start()
        deadline = time.monotonic() + 5
        while True:
            with raw_cr2._RAW_CONDITION:
                if raw_cr2._RAW_QUEUES[raw_cr2.BACKGROUND]:
                    break
            assert time.monotonic() < deadline
            time.sleep(0.01)
        raw_cr2.wake_scheduler(promotion)
        deadline = time.monotonic() + 5
        while True:
            with raw_cr2._RAW_CONDITION:
                if raw_cr2._RAW_QUEUES[raw_cr2.FOREGROUND]:
                    break
            assert time.monotonic() < deadline
            time.sleep(0.01)
        cancelled.set()
        raw_cr2.wake_scheduler()
        thread.join(5)
        assert not thread.is_alive()
        with raw_cr2._RAW_CONDITION:
            assert not raw_cr2._RAW_QUEUES[raw_cr2.FOREGROUND]
            assert not raw_cr2._RAW_QUEUES[raw_cr2.BACKGROUND]
    assert errors == ["cancelled"]
    with raw_cr2.processing_slot(path):
        assert raw_cr2._RAW_BUSY
