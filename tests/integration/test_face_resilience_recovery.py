"""Synthetic model output through real face scheduling, artifact and recovery paths."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest
from p3_persons_page_fixtures import add_link, add_person, seed_library, set_control

from photo_search.catalog.errors import (
    FACE_DEADLINE_EXCEEDED,
    LEASE_CONFLICT,
    STALE_LEASE,
    CatalogError,
)
from photo_search.face import contract, processor, service
from photo_search.face.engine import FaceDocument, FaceRecord
from photo_search.jobs import queue as jobs
from photo_search.scheduler.contracts import JobResult


def prepare(api_env, *, target_boxes=None):
    photos = seed_library(api_env, {"protected.jpg": [(40, 30, 120, 110)], "target.jpg": target_boxes or [], "interrupted.jpg": []})
    catalog = api_env.service.catalog
    anchor = photos["protected.jpg"]["faces"][0]
    person = add_person(catalog, name="人工关联")
    add_link(catalog, anchor, person, assignment_kind="MANUAL")
    set_control(catalog, anchor, "MANUAL_ASSIGNED")
    target = photos["target.jpg"]
    spec = processor.face_processor_spec()
    scheduler = service.build_scheduler(catalog, spec)
    probe = {
        "runtime": SimpleNamespace(runtime_version="synthetic", python="3.12.10", platform="windows-x86_64"),
        "cuda_listed": False, "gpu": {"checked": False, "usable": False},
        "cpu": {"usable": True, "provider": "CPUExecutionProvider"},
    }
    snapshot = service.seal_snapshot(probe, runtime_package_id=spec.runtime_package_id, now_ms=api_env.clock())
    scheduler.record_capability(snapshot, now_ms=api_env.clock())
    scheduler.record_qualification(processor_id=spec.processor_id, spec_revision=spec.spec_revision,
                                   device="cpu", precision="FP32", provider_name="CPUExecutionProvider",
                                   runtime_package_id=spec.runtime_package_id, now_ms=api_env.clock())
    service.enqueue_targets(catalog, [{"asset_id": target["asset_id"], "input_revision": target["sha256"]}],
                            now_ms=api_env.clock(), device="cpu")
    return target, anchor, person, spec, scheduler


def success(request, target, bbox):
    face = FaceRecord(ordinal=0, bbox=bbox, landmarks=((50., 50.), (90., 50.), (70., 70.),
                      (55., 90.), (85., 90.)), det_score=.95, face_pixels=80., blur_variance=100.,
                      quality_state="OK", quality_reason=None, embedding=(1.,) + (0.,) * 511)
    payload = processor.build_payload(input_revision=target["sha256"], location_id=target["location_id"],
                                      document=FaceDocument(original_size=(320, 240), working_size=(320, 240),
                                                            scale=1., faces=(face,), elapsed_ms=1),
                                      decode_format="JPEG")
    return JobResult.from_envelope({"contract_version": contract.CONTRACT_VERSION, "job_id": request.job_id,
        "lease_token": request.lease_token, "input_revision": request.input_revision, "task_type": request.task_type,
        "processor_id": request.processor_id, "state": "SUCCEEDED", "resolved_device": request.resolved_device,
        "runtime_provider": request.runtime_provider, "precision": request.precision, "progress": 1.,
        "artifacts": [processor.artifact_ref(payload)], "error": None, "completed_at": 1})


def assert_manual(catalog, anchor, person):
    row = catalog.read_one("SELECT person_id, assignment_kind, decision FROM face_person_links WHERE face_id=?", (anchor,))
    assert (row["person_id"], row["assignment_kind"], row["decision"]) == (person, "MANUAL", "CONFIRMED")
    assert catalog.read_one("SELECT mode FROM face_assignment_controls WHERE face_id=?", (anchor,))["mode"] == "MANUAL_ASSIGNED"


@pytest.mark.parametrize("same_content", [False, True])
def test_face_scheduler_rejects_stale_artifact_after_takeover_during_staging(api_env, monkeypatch, same_content):
    target, anchor, person, spec, old_scheduler = prepare(api_env)
    catalog = api_env.service.catalog
    old = old_scheduler.claim_next(worker_id="old", now_ms=api_env.clock())
    assert old is not None
    new_bbox = (20., 20., 100., 100.) if same_content else (30., 30., 110., 110.)
    old_result = success(old, target, (20., 20., 100., 100.))
    replacement_scheduler = service.build_scheduler(catalog, spec)
    real_prepare = old_scheduler.artifact_store.prepare
    replacement = []

    def interleave(ref):
        staged = real_prepare(ref)
        api_env.clock.advance(60_001)
        new = replacement_scheduler.claim_next(worker_id="new", now_ms=api_env.clock())
        assert new is not None and new.job_id == old.job_id and new.lease_token != old.lease_token
        replacement_scheduler.submit(success(new, target, new_bbox), now_ms=api_env.clock())
        replacement.append(new)
        return staged

    monkeypatch.setattr(old_scheduler.artifact_store, "prepare", interleave)
    with pytest.raises(CatalogError) as error:
        old_scheduler.submit(old_result, now_ms=api_env.clock())
    assert error.value.code in (STALE_LEASE, LEASE_CONFLICT)
    row = jobs.get_job(catalog.connection, old.job_id)
    assert row.state == "SUCCEEDED" and row.input_revision == old.input_revision
    faces = catalog.read_all("SELECT bbox_json FROM faces WHERE asset_id=?", (target["asset_id"],))
    assert len(faces) == 1 and json.loads(faces[0]["bbox_json"])["bbox"] == list(new_bbox)
    artifacts = catalog.read_all("SELECT artifact_id, storage_uri, checksum_sha256 FROM artifacts WHERE job_id=?", (old.job_id,))
    assert len(artifacts) == 1
    artifact_path = api_env.data_root / artifacts[0]["storage_uri"]
    assert artifact_path.is_file()
    assert hashlib.sha256(artifact_path.read_bytes()).hexdigest() == artifacts[0]["checksum_sha256"]
    assert_manual(catalog, anchor, person)
    assert replacement_scheduler.claim_next(worker_id="again", now_ms=api_env.clock()) is None


def test_face_timeout_commits_retry_then_resume_without_duplicate(api_env):
    target, anchor, person, spec, scheduler = prepare(api_env)
    catalog = api_env.service.catalog
    request = scheduler.claim_next(worker_id="first", now_ms=api_env.clock())
    assert request is not None
    failed = success(request, target, (20., 20., 100., 100.)).to_envelope()
    failed.update(state="RETRY_WAIT", progress=0., artifacts=[], error={"code": FACE_DEADLINE_EXCEEDED,
                  "message": "budget exceeded", "retryable": True, "blocking_reason": None})
    scheduler.submit(JobResult.from_envelope(failed), now_ms=api_env.clock())
    retry = jobs.get_job(catalog.connection, request.job_id)
    assert retry.state == "RETRY_WAIT" and retry.last_error_code == FACE_DEADLINE_EXCEEDED
    assert not catalog.read_all("SELECT * FROM artifacts WHERE job_id=?", (request.job_id,))
    assert not catalog.read_all("SELECT * FROM faces WHERE asset_id=?", (target["asset_id"],))
    api_env.clock.advance(retry.run_after - api_env.clock())
    scheduler = service.build_scheduler(catalog, spec)
    resumed = scheduler.claim_next(worker_id="resumed", now_ms=api_env.clock())
    assert resumed is not None and resumed.job_id == request.job_id and resumed.input_revision == request.input_revision
    scheduler.submit(success(resumed, target, (20., 20., 100., 100.)), now_ms=api_env.clock())
    assert jobs.get_job(catalog.connection, request.job_id).state == "SUCCEEDED"
    assert len(catalog.read_all("SELECT face_id FROM faces WHERE asset_id=?", (target["asset_id"],))) == 1
    assert scheduler.claim_next(worker_id="again", now_ms=api_env.clock()) is None
    assert_manual(catalog, anchor, person)


def test_real_process_exit_reclaims_only_unfinished_face_job(api_env):
    from photo_search.scheduler.contracts import JobRequest

    completed, anchor, person, spec, scheduler = prepare(api_env)
    catalog = api_env.service.catalog
    first = scheduler.claim_next(worker_id="completed", now_ms=api_env.clock())
    scheduler.submit(success(first, completed, (20., 20., 100., 100.)), now_ms=api_env.clock())
    row = catalog.read_one(
        "SELECT a.asset_id, a.sha256, l.location_id FROM assets a JOIN file_locations l "
        "ON l.asset_id=a.asset_id WHERE l.relative_path=?", ("interrupted.jpg",),
    )
    interrupted = dict(row)
    service.enqueue_targets(catalog, [{"asset_id": interrupted["asset_id"], "input_revision": interrupted["sha256"]}],
                            now_ms=api_env.clock(), device="cpu")
    script = r"""
import json, os, sys
from photo_search.catalog.db import Catalog
from photo_search.face import processor, service
now = int(sys.argv[2])
catalog = Catalog.open(data_root=sys.argv[1], clock=lambda: now, lease_seconds=60)
scheduler = service.build_scheduler(catalog, processor.face_processor_spec())
request = scheduler.claim_next(worker_id="crashed-process", now_ms=now)
assert request is not None
print(json.dumps(request.to_envelope()), flush=True)
os._exit(0)
"""
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    child = subprocess.run([sys.executable, "-c", script, str(api_env.data_root), str(api_env.clock())],
                           cwd=os.getcwd(), env=env, capture_output=True,
                           text=True, encoding="utf-8", timeout=30)
    assert child.returncode == 0, child.stderr
    old = JobRequest.from_envelope(json.loads(child.stdout))
    assert old.job_id != first.job_id
    assert jobs.get_job(catalog.connection, old.job_id).state == "RUNNING"
    api_env.clock.advance(60_001)
    scheduler = service.build_scheduler(catalog, spec)
    takeover = scheduler.claim_next(worker_id="restart", now_ms=api_env.clock())
    assert takeover is not None and takeover.job_id == old.job_id and takeover.lease_token != old.lease_token
    scheduler.submit(success(takeover, interrupted, (30., 30., 110., 110.)), now_ms=api_env.clock())
    with pytest.raises(CatalogError) as error:
        scheduler.submit(success(old, interrupted, (20., 20., 100., 100.)), now_ms=api_env.clock())
    assert error.value.code in (STALE_LEASE, LEASE_CONFLICT)
    assert jobs.get_job(catalog.connection, first.job_id).state == "SUCCEEDED"
    assert jobs.get_job(catalog.connection, old.job_id).state == "SUCCEEDED"
    for asset in (completed, interrupted):
        assert len(catalog.read_all("SELECT face_id FROM faces WHERE asset_id=?", (asset["asset_id"],))) == 1
    assert scheduler.claim_next(worker_id="idle", now_ms=api_env.clock()) is None
    assert_manual(catalog, anchor, person)


def test_face_run_queue_renews_during_execution_and_commits_timeout(api_env, monkeypatch):
    import time

    target, anchor, person, _spec, _scheduler = prepare(api_env)
    catalog = api_env.service.catalog
    catalog.lease_seconds = 1
    class Cache:
        def probe(self, *args, **kwargs):
            return {
                "runtime": SimpleNamespace(runtime_version="synthetic", python="3.12.10", platform="windows-x86_64"),
                "cuda_listed": False, "gpu": {"checked": False, "usable": False},
                "cpu": {"usable": True, "provider": "CPUExecutionProvider"},
                "reported_providers": ["CPUExecutionProvider"],
            }
    seen = []
    def timeout_after_renewal(*args, **kwargs):
        job = catalog.read_one("SELECT job_id, lease_expires_at FROM jobs WHERE task_type=? AND state='RUNNING'",
                               (contract.FACE_TASK_TYPE,))
        initial = int(job["lease_expires_at"])
        api_env.clock.advance(100)
        deadline = time.monotonic() + 3
        while True:
            current = jobs.get_job(catalog.connection, job["job_id"])
            if current.lease_expires_at > initial:
                seen.append(current.lease_expires_at)
                break
            assert time.monotonic() < deadline, "face queue heartbeat did not renew the live lease"
            time.sleep(.02)
        raise CatalogError(FACE_DEADLINE_EXCEEDED, "synthetic timeout")
    monkeypatch.setattr(processor, "extract_for_asset", timeout_after_renewal)
    output = service.run_queue(catalog, data_root=api_env.data_root, device="cpu", limit=1,
                               engine_cache=Cache(), deadline_ms=2000)
    assert output["steps"] == 1 and seen
    job = catalog.read_one("SELECT * FROM jobs WHERE task_type=? AND subject_id=?",
                           (contract.FACE_TASK_TYPE, str(target["asset_id"])))
    assert job["state"] == "RETRY_WAIT" and job["last_error_code"] == FACE_DEADLINE_EXCEEDED
    assert not catalog.read_all("SELECT * FROM artifacts WHERE job_id=?", (job["job_id"],))
    assert_manual(catalog, anchor, person)


def test_face_run_queue_continues_when_replacement_commits_first(api_env, monkeypatch):
    target, anchor, person, spec, _scheduler = prepare(api_env)
    catalog = api_env.service.catalog
    class Cache:
        def probe(self, *args, **kwargs):
            return {
                "runtime": SimpleNamespace(runtime_version="synthetic", python="3.12.10", platform="windows-x86_64"),
                "cuda_listed": False, "gpu": {"checked": False, "usable": False},
                "cpu": {"usable": True, "provider": "CPUExecutionProvider"},
                "reported_providers": ["CPUExecutionProvider"],
            }
    def slow_extraction(*args, **kwargs):
        api_env.clock.advance(60_001)
        replacement = service.build_scheduler(catalog, spec)
        claimed = replacement.claim_next(worker_id="replacement", now_ms=api_env.clock())
        assert claimed is not None
        replacement.submit(success(claimed, target, (30., 30., 110., 110.)), now_ms=api_env.clock())
        return success(claimed, target, (20., 20., 100., 100.)).artifacts[0].payload
    monkeypatch.setattr(processor, "extract_for_asset", slow_extraction)
    result = service.run_queue(catalog, data_root=api_env.data_root, device="cpu", limit=2, engine_cache=Cache())
    assert result["steps"] == 1
    row = catalog.read_one("SELECT state, attempts FROM jobs WHERE task_type=? AND subject_id=?",
                           (contract.FACE_TASK_TYPE, str(target["asset_id"])))
    assert row["state"] == "SUCCEEDED" and row["attempts"] >= 1
    faces = catalog.read_all("SELECT bbox_json FROM faces WHERE asset_id=?", (target["asset_id"],))
    assert len(faces) == 1 and json.loads(faces[0]["bbox_json"])["bbox"] == [30., 30., 110., 110.]
    assert_manual(catalog, anchor, person)


def test_scheduler_keeps_manual_link_on_the_same_reprocessed_asset(api_env):
    target, _anchor, _person, _spec, scheduler = prepare(api_env, target_boxes=[(40, 30, 120, 110)])
    catalog = api_env.service.catalog
    anchor = target["faces"][0]
    person = add_person(catalog, name="当前照片的人工关联")
    add_link(catalog, anchor, person, assignment_kind="MANUAL")
    set_control(catalog, anchor, "MANUAL_ASSIGNED")
    request = scheduler.claim_next(worker_id="reprocess", now_ms=api_env.clock())
    scheduler.submit(success(request, target, (30., 30., 110., 110.)), now_ms=api_env.clock())
    assert_manual(catalog, anchor, person)
    faces = catalog.read_all("SELECT face_id FROM faces WHERE asset_id=?", (target["asset_id"],))
    assert len(faces) == 2 and anchor in {row["face_id"] for row in faces}


def test_face_commit_crossing_budget_becomes_retry_without_artifact(api_env, monkeypatch):
    from photo_search.artifacts.store import ArtifactStore

    target, anchor, person, spec, _scheduler = prepare(api_env)
    catalog = api_env.service.catalog
    tick = [0.0]
    class Cache:
        def probe(self, *args, **kwargs):
            return {
                "runtime": SimpleNamespace(runtime_version="synthetic", python="3.12.10", platform="windows-x86_64"),
                "cuda_listed": False, "gpu": {"checked": False, "usable": False},
                "cpu": {"usable": True, "provider": "CPUExecutionProvider"},
                "reported_providers": ["CPUExecutionProvider"],
            }
    def extraction(*args, **kwargs):
        job = catalog.read_one("SELECT job_id FROM jobs WHERE task_type=? AND state='RUNNING'", (contract.FACE_TASK_TYPE,))
        scheduler = service.build_scheduler(catalog, spec)
        request = scheduler._request_from(jobs.get_job(catalog.connection, job["job_id"]))
        return success(request, target, (20., 20., 100., 100.)).artifacts[0].payload
    real_prepare = ArtifactStore.prepare
    staged_paths = []
    def slow_prepare(self, ref):
        prepared = real_prepare(self, ref)
        staged_paths.append((prepared.temporary, prepared.target))
        tick[0] = 2.0
        return prepared
    monkeypatch.setattr(processor, "extract_for_asset", extraction)
    monkeypatch.setattr(ArtifactStore, "prepare", slow_prepare)
    result = service.run_queue(catalog, data_root=api_env.data_root, device="cpu", limit=1,
                               engine_cache=Cache(), deadline_ms=1000, clock=lambda: tick[0])
    assert result["steps"] == 1
    job = catalog.read_one("SELECT job_id, state, last_error_code FROM jobs WHERE task_type=? AND subject_id=?",
                           (contract.FACE_TASK_TYPE, str(target["asset_id"])))
    assert job["state"] == "RETRY_WAIT" and job["last_error_code"] == FACE_DEADLINE_EXCEEDED
    assert not catalog.read_all("SELECT * FROM artifacts WHERE job_id=?", (job["job_id"],))
    assert not catalog.read_all("SELECT * FROM faces WHERE asset_id=?", (target["asset_id"],))
    assert len(staged_paths) == 1
    temporary, final = staged_paths[0]
    assert temporary is not None and not temporary.exists() and not final.exists()
    assert_manual(catalog, anchor, person)


def test_rollback_leaves_published_orphan_for_safe_later_cleanup(api_env, monkeypatch):
    import time

    target, anchor, person, _spec, scheduler = prepare(api_env)
    catalog = api_env.service.catalog
    request = scheduler.claim_next(worker_id="rollback", now_ms=api_env.clock())
    result = success(request, target, (20., 20., 100., 100.))
    target_path, _ = scheduler.artifact_store._target(result.artifacts[0])
    def fail_persist(*args, **kwargs):
        raise RuntimeError("synthetic failure after publish")
    monkeypatch.setattr(processor, "persist_face_document", fail_persist)
    with pytest.raises(RuntimeError, match="synthetic failure after publish"):
        scheduler.submit(result, now_ms=api_env.clock())
    assert target_path.is_file()
    assert not catalog.read_all("SELECT * FROM artifacts WHERE job_id=?", (request.job_id,))
    assert jobs.get_job(catalog.connection, request.job_id).state == "RUNNING"
    assert not catalog.read_all("SELECT * FROM faces WHERE asset_id=?", (target["asset_id"],))
    assert_manual(catalog, anchor, person)
    removed = scheduler.artifact_store.prune_orphans(catalog, min_age_ms=0, now_ms=int(time.time() * 1000) + 1000)
    assert target_path in removed and not target_path.exists()


def test_scheduler_result_guard_cannot_change_job_identity(api_env):
    from dataclasses import replace

    from photo_search.catalog.errors import INVALID_JOB_RESULT

    target, anchor, person, _spec, scheduler = prepare(api_env)
    catalog = api_env.service.catalog
    request = scheduler.claim_next(worker_id="guard", now_ms=api_env.clock())
    result = success(request, target, (20., 20., 100., 100.))
    with pytest.raises(CatalogError) as error:
        scheduler.submit(result, now_ms=api_env.clock(),
                         result_guard=lambda candidate: replace(candidate, job_id=candidate.job_id + 1))
    assert error.value.code == INVALID_JOB_RESULT
    assert jobs.get_job(catalog.connection, request.job_id).state == "RUNNING"
    assert not catalog.read_all("SELECT * FROM artifacts WHERE job_id=?", (request.job_id,))
    assert_manual(catalog, anchor, person)
