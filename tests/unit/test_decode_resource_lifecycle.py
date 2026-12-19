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
    monkeypatch.setattr(module, "_hash_file", lambda *_: "digest")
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
    monkeypatch.setattr(module, "_hash_file", lambda *_: "digest")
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
