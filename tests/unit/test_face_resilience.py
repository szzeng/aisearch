"""Fault checks for face task progress and lease budgets."""
from __future__ import annotations

import threading
import time
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image

from photo_search.catalog.errors import FACE_DEADLINE_EXCEEDED, CatalogError
from photo_search.face.engine import DetectedFace, analyze_image
from photo_search.face.processor import _hash_file
from photo_search.refresh.state import RefreshStatus
from photo_search.scheduler import lease_heartbeat


def test_hash_checks_each_chunk(tmp_path):
    path = tmp_path / "image"
    path.write_bytes(b"abcdef")
    checks = []
    def check():
        checks.append(1)
        if len(checks) == 2:
            raise RuntimeError("cancelled")
    with pytest.raises(RuntimeError, match="cancelled"):
        _hash_file(path, chunk_bytes=2, check=check)
    assert len(checks) == 2


@pytest.mark.parametrize("slow", ["detect", "recognize"])
def test_slow_native_return_is_checked_even_for_zero_or_last_face(slow):
    tick = [0.0]
    face = DetectedFace(0, (20., 20., 80., 80.), ((30., 30.), (70., 30.), (50., 50.),
                        (35., 70.), (65., 70.)), .9)
    class Engine:
        def detect(self, blob):
            if slow == "detect":
                tick[0] = 2.0
            return []
        def recognize(self, aligned):
            tick[0] = 2.0
            return (1.0,) * 512
    with patch("photo_search.face.engine.decode_detections", return_value=[face] if slow == "recognize" else []):
        with pytest.raises(CatalogError) as error:
            analyze_image(Engine(), Image.new("RGB", (100, 100)), clock=lambda: tick[0], deadline_ms=1000)
    assert error.value.code == FACE_DEADLINE_EXCEEDED


def test_operation_change_does_not_mark_progress():
    tick = [1000]
    status = RefreshStatus(refresh_id="1", source_ids=None, batch_size=1, started_at_ms=1000,
                           now_ms=lambda: tick[0])
    status.set_activity(phase="face", detail="processing_faces", completed=0, total=3)
    before = status.snapshot()["progress_updated_at_ms"]
    tick[0] = 2000
    status.set_current_operation("detecting_faces")
    result = status.snapshot()
    assert result["progress_updated_at_ms"] == before
    assert result["activity"]["operation_started_at_ms"] == 2000


def test_heartbeat_stops_at_budget_and_closes(monkeypatch):
    renewals = []
    first = threading.Event()
    class FakeCatalog:
        def __init__(self, *args, **kwargs): pass
        def write(self): return nullcontext(object())
        def close(self): pass
    def renew(*args, **kwargs):
        renewals.append(time.monotonic())
        first.set()
    monkeypatch.setattr(lease_heartbeat, "Catalog", FakeCatalog)
    monkeypatch.setattr(lease_heartbeat, "connect_rw", lambda *args, **kwargs: object())
    monkeypatch.setattr(lease_heartbeat.jobs, "heartbeat", renew)
    catalog = SimpleNamespace(db_path="x", data_root="x", clock=lambda: 0, lease_now_ms=lambda: 0)
    heartbeat = lease_heartbeat.JobLeaseHeartbeat(catalog, lease_seconds=1, budget_seconds=.7)
    try:
        with heartbeat.track(SimpleNamespace(job_id=1, lease_token="t"), "w"):
            assert first.wait(2)
            time.sleep(.8)
            count = len(renewals)
            time.sleep(.45)
            assert len(renewals) == count
            assert count >= 1
    finally:
        heartbeat.close()
    assert not heartbeat._thread.is_alive()

@pytest.mark.parametrize("slow", ["hash", "decode", "model"])
def test_source_checks_budget_after_slow_operation(tmp_path, monkeypatch, slow):
    from photo_search.face import processor

    tick = [0.0]
    path = tmp_path / "source.jpg"
    path.write_bytes(b"source")
    class Catalog:
        data_root = tmp_path
        def read_one(self, *args): return {"sha256": "revision"}
    class Cache:
        def engine(self, *args, **kwargs):
            if slow == "model":
                tick[0] = 2.0
            return object()
    def hash_file(*args, **kwargs):
        if slow == "hash":
            tick[0] = 2.0
        return "revision"
    def decode(*args, **kwargs):
        if slow == "decode":
            tick[0] = 2.0
        return SimpleNamespace(image=Image.new("RGB", (8, 8)), source_format="JPEG")
    monkeypatch.setattr(processor, "_resolve_location", lambda *args: {"absolute_path": path, "location_id": 1})
    monkeypatch.setattr(processor, "_stat_pair", lambda *args: (1, 1))
    monkeypatch.setattr(processor, "_verify_unchanged", lambda *args: None)
    monkeypatch.setattr(processor, "_hash_file", hash_file)
    monkeypatch.setattr(processor, "_decode", decode)
    with pytest.raises(CatalogError) as error:
        processor.extract_for_asset(Catalog(), asset_id=1, input_revision="revision", engine_cache=Cache(),
                                    deadline_ms=1000, clock=lambda: tick[0])
    assert error.value.code == FACE_DEADLINE_EXCEEDED


def test_face_execution_count_is_not_clamped_to_candidates():
    tick = [1000]
    status = RefreshStatus(refresh_id="1", source_ids=None, batch_size=1, started_at_ms=1000,
                           now_ms=lambda: tick[0])
    status.set_activity(phase="face", detail="processing_faces", completed=1, total=1)
    tick[0] = 2000
    status.set_activity(phase="face", detail="processing_faces", completed=2, total=1)
    snapshot = status.snapshot()
    assert snapshot["activity"]["completed"] == 2
    assert snapshot["progress_updated_at_ms"] == 2000


def test_delayed_heartbeat_cannot_borrow_next_task_deadline(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    renewals = []
    class Write:
        def __enter__(self):
            entered.set()
            assert release.wait(3)
            return object()
        def __exit__(self, *args): pass
    class FakeCatalog:
        def __init__(self, *args, **kwargs): pass
        def write(self): return Write()
        def close(self): pass
    monkeypatch.setattr(lease_heartbeat, "Catalog", FakeCatalog)
    monkeypatch.setattr(lease_heartbeat, "connect_rw", lambda *args, **kwargs: object())
    monkeypatch.setattr(lease_heartbeat.jobs, "heartbeat", lambda *args, **kw: renewals.append(kw["job_id"]))
    catalog = SimpleNamespace(db_path="x", data_root="x", clock=lambda: 0, lease_now_ms=lambda: 0)
    heartbeat = lease_heartbeat.JobLeaseHeartbeat(catalog, lease_seconds=1, budget_seconds=5)
    first = heartbeat.track(SimpleNamespace(job_id=1, lease_token="a"), "w")
    second = heartbeat.track(SimpleNamespace(job_id=2, lease_token="b"), "w")
    try:
        first.__enter__()
        assert entered.wait(2)
        first.__exit__(None, None, None)
        second.__enter__()
        release.set()
        time.sleep(.1)
        assert 1 not in renewals
        second.__exit__(None, None, None)
    finally:
        release.set()
        heartbeat.close()


def test_queue_continues_after_stale_submission(monkeypatch):
    from photo_search.catalog.errors import STALE_LEASE
    from photo_search.face import service

    calls = []
    class Scheduler:
        def run_once(self, executor, **kwargs):
            if len(calls) == 2:
                return False
            with kwargs["lease_monitor"](SimpleNamespace(job_id=len(calls), lease_token="t")):
                executor({})
                calls.append(1)
                if len(calls) == 1:
                    raise CatalogError(STALE_LEASE, "expired")
            return True
    monkeypatch.setattr(service, "face_processor_spec", lambda **kwargs: SimpleNamespace(task_type="face"))
    monkeypatch.setattr(service, "build_scheduler", lambda *args: Scheduler())
    monkeypatch.setattr(service, "record_runtime_evidence", lambda *args, **kwargs: {"capability_revision": "1"})
    monkeypatch.setattr(service, "face_executor", lambda *args, **kwargs: lambda request: {"state": "FAILED"})
    monkeypatch.setattr(service, "job_counts", lambda *args, **kwargs: {})
    monkeypatch.setattr(service, "pending_job_count", lambda *args, **kwargs: 0)
    class Heartbeat:
        def __init__(self, *args, **kwargs): pass
        def track(self, *args): return nullcontext()
        def close(self): pass
    monkeypatch.setattr(service, "JobLeaseHeartbeat", Heartbeat)
    catalog = SimpleNamespace(now_ms=lambda: 1, lease_now_ms=lambda: 1, lease_seconds=120, data_root=None)
    result = service.run_queue(catalog, device="cpu", limit=2)
    assert result["steps"] == 2
    assert len(calls) == 2


def test_sqlite_face_lease_window_expiry_and_takeover(tmp_path):
    from photo_search.catalog.db import Catalog
    from photo_search.catalog.errors import STALE_LEASE
    from photo_search.jobs import queue as jobs

    path = tmp_path / "data" / "catalog" / "catalog.db"
    lease_time = [1_000_000]
    catalog = Catalog.open(path, lease_seconds=1, clock=lambda: lease_time[0])
    heartbeat = None
    try:
        with catalog.write() as connection:
            job_id = jobs.enqueue(connection, subject_type="asset", subject_id="1", input_revision="rev",
                                  task_type="image_face", processor_id="face-model@1", now_ms=catalog.lease_now_ms())
            original = jobs.claim_job(connection, job_id=job_id, worker_id="old",
                                      now_ms=catalog.lease_now_ms(), lease_seconds=1)
        lease_time[0] += 100
        heartbeat = lease_heartbeat.JobLeaseHeartbeat(catalog, lease_seconds=1, budget_seconds=.75)
        with heartbeat.track(SimpleNamespace(job_id=job_id, lease_token=original.lease_token), "old"):
            end = time.monotonic() + 2
            while jobs.get_job(catalog.connection, job_id).lease_expires_at <= original.lease_expires_at:
                assert time.monotonic() < end
                time.sleep(.03)
            time.sleep(.8)
            expiry = jobs.get_job(catalog.connection, job_id).lease_expires_at
            jobs.validate_submission(catalog.connection, job_id=job_id, lease_token=original.lease_token,
                                     now_ms=catalog.lease_now_ms(), input_revision="rev", processor_id="face-model@1")
            lease_time[0] = expiry
            assert jobs.get_job(catalog.connection, job_id).lease_expires_at == expiry
        heartbeat.close()
        heartbeat = None
        catalog.close()
        catalog = Catalog.open(path, lease_seconds=1, clock=lambda: lease_time[0])
        with catalog.write() as connection:
            replacement = jobs.claim_job(connection, job_id=job_id, worker_id="new",
                                         now_ms=catalog.lease_now_ms(), lease_seconds=1)
            with pytest.raises(CatalogError) as error:
                jobs.validate_submission(connection, job_id=job_id, lease_token=original.lease_token,
                                         now_ms=catalog.lease_now_ms(), input_revision="rev", processor_id="face-model@1")
            assert error.value.code == STALE_LEASE
        assert replacement.lease_token != original.lease_token
        assert jobs.get_job(catalog.connection, job_id).lease_token == replacement.lease_token
        assert catalog.read_one("SELECT COUNT(*) AS n FROM artifacts")["n"] == 0
    finally:
        if heartbeat is not None:
            heartbeat.close()
        catalog.close()
