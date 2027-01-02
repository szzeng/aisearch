"""Orchestration of the face processor: warn, enqueue, run, publish, group, report.

The face processor is an ordinary P2 scheduler job: this module only *feeds* it, reads back
what happened, then drains the two derived steps (the independent candidate index and the
conservative association). It creates no thread and no daemon - one call does one bounded
piece of work and returns, which is exactly the "no resident scheduler thread" boundary of
this build.

``force`` re-detection reuses the same five-field logical job identity (ADR-0003 §8): a
finished job is rewound to QUEUED with a fresh attempt budget rather than becoming a second
row. A job that is RUNNING under a live lease is never touched.

The device story deserves one paragraph, because it is the ADR-0001/ADR-0003 boundary in
practice. Before the first claim this module *probes* the runtime: it tries to open the
pinned graphs on the resolved device and records what really happened as the capability
snapshot, then records qualification evidence only for the devices that really worked. A
GPU that cannot be opened is therefore a recorded capability fact (``unhealthy``), not a
silent CPU run: an explicit ``--device gpu`` blocks, and the default ``auto`` resolves to CPU
under the documented ``CPU_ALLOWED`` policy (which is why the status projection reports the
degradation instead of hiding it).
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable, Sequence
from contextlib import contextmanager, nullcontext
from functools import wraps
from pathlib import Path
from typing import Any

from photo_search.catalog.db import Catalog
from photo_search.catalog.errors import LEASE_CONFLICT, STALE_LEASE, CatalogError
from photo_search.face import contract, weights
from photo_search.face.engine import FaceEngineCache
from photo_search.face.index import FaceIndexCoordinator, reconcile
from photo_search.face.processor import face_executor, face_processor_spec
from photo_search.jobs import queue as jobs
from photo_search.media.video import POSTER_PROCESSOR_ID
from photo_search.runtime.background_slot import (
    BackgroundSlotBusy,
    BackgroundSlotCancelled,
    background_model_slot,
)
from photo_search.runtime.device import CPU_PROVIDER, CUDA_PROVIDER
from photo_search.runtime.machine_model_slot import MachineModelSlot
from photo_search.scheduler import engine as scheduler_engine
from photo_search.scheduler.contracts import RuntimeCapabilities
from photo_search.scheduler.lease_heartbeat import JobLeaseHeartbeat

logger = logging.getLogger(__name__)

BACKGROUND_MODEL_SLOT = MachineModelSlot()


def _report_face_slot_errors(function: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Translate failures while admitting the initial face-model probe."""
    @wraps(function)
    def guarded(catalog: Catalog, *args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return function(catalog, *args, **kwargs)
        except (BackgroundSlotBusy, BackgroundSlotCancelled) as error:
            task_type = (
                contract.FACE_DETAIL_AUTO_TASK_TYPE if kwargs.get("automatic_detail")
                else contract.FACE_DETAIL_TASK_TYPE if kwargs.get("source_detail")
                else f"{contract.FACE_VIDEO_HD_TASK_TYPE}_{int(kwargs['video_poster_time'])}" if kwargs.get("video_hd") and kwargs.get("video_poster_time") is not None
                else contract.video_face_task_type(int(kwargs["video_poster_time"])) if kwargs.get("video_poster") and kwargs.get("video_poster_time") is not None
                else contract.FACE_TASK_TYPE
            )
            return {
                "steps": 0, "jobs": job_counts(catalog, task_type=task_type),
                "pending_jobs": pending_job_count(catalog, task_type=task_type),
                "reason": "CANCELLED" if isinstance(error, BackgroundSlotCancelled)
                else "BACKGROUND_MODEL_SLOT_BUSY",
            }

    return guarded

#: States a forced re-detection may rewind: everything except a live execution.
REWINDABLE_STATES = ("SUCCEEDED", "FAILED", "CANCELLED", "BLOCKED", "RETRY_WAIT")

_TARGET_SQL = (
    "SELECT DISTINCT a.asset_id AS asset_id, a.sha256 AS sha256{poster_column} "
    "FROM assets AS a "
    "JOIN file_locations AS f ON f.asset_id = a.asset_id AND f.availability = 'PRESENT' "
    "{poster_join}"
    "WHERE {filters} "
    "ORDER BY a.asset_id"
)


def face_targets(
    catalog: Catalog,
    *,
    asset_ids: Sequence[int] | None = None,
    source_id: int | None = None,
    limit: int | None = None,
    with_poster_time: bool = False,
) -> list[dict[str, Any]]:
    """Every asset that currently has a readable original - the face work set."""
    wanted = None if asset_ids is None else sorted({int(value) for value in asset_ids})
    if wanted == []:
        return []
    filters = ["f.availability = 'PRESENT'"]
    parameters: list[Any] = []
    poster_column = poster_join = ""
    if with_poster_time:
        # LEFT JOIN keeps the original LIMIT over present assets, even for missing/stale posters.
        poster_column = ", v.poster_time_ms"
        poster_join = (
            "LEFT JOIN asset_video_metadata AS v ON v.asset_id=a.asset_id "
            "AND v.input_revision=a.sha256 AND v.processor_id=? AND v.probe_status='READY' "
        )
        parameters.append(POSTER_PROCESSOR_ID)
    if wanted is not None:
        filters.append("a.asset_id IN (" + ",".join("?" for _ in wanted) + ")")
        parameters.extend(wanted)
    if source_id is not None:
        filters.append("f.source_id = ?")
        parameters.append(int(source_id))
    sql = _TARGET_SQL.format(filters=" AND ".join(filters), poster_column=poster_column,
                             poster_join=poster_join)
    if limit is not None:
        sql += " LIMIT ?"
        parameters.append(max(0, int(limit)))
    rows = catalog.read_all(sql, tuple(parameters))
    targets = [
        {"asset_id": int(row["asset_id"]), "input_revision": str(row["sha256"]),
         **({"poster_time_ms": row["poster_time_ms"]} if with_poster_time else {})}
        for row in rows
    ]
    return targets


def enqueue_targets(
    catalog: Catalog,
    targets: Sequence[dict[str, Any]],
    *,
    now_ms: int,
    force: bool = False,
    device: str = "auto",
    task_type: str = contract.FACE_TASK_TYPE,
    claim_check: Callable[[], bool] | None = None,
) -> dict[str, int]:
    """Queue (or force-requeue) one face job per target, idempotently."""
    requested = str(device)
    if requested not in ("auto", "cpu", "gpu"):
        raise CatalogError(
            "USAGE",
            "the requested device must be auto, cpu or gpu",
            details={"requested_device": requested},
        )
    queued = rewound = live = 0
    with catalog.write() as connection:
        for target in targets:
            if claim_check is not None and not claim_check():
                break
            asset_id = int(target["asset_id"])
            revision = str(target["input_revision"])
            if force and _rewind(
                connection, asset_id=asset_id, revision=revision, now_ms=now_ms,
                task_type=str(task_type),
            ):
                rewound += 1
                continue
            if force and _is_live(
                connection, asset_id=asset_id, revision=revision, task_type=str(task_type)
            ):
                live += 1
                continue
            jobs.enqueue(
                connection,
                subject_type="asset",
                subject_id=str(asset_id),
                input_revision=revision,
                task_type=str(task_type),
                processor_id=contract.FACE_PROCESSOR_ID,
                now_ms=int(now_ms),
                requested_device=requested,
            )
            queued += 1
    return {"targets": len(targets), "queued": queued, "rewound": rewound, "live": live}


def enqueue_source_detail(catalog: Catalog, *, asset_id: int, device: str = "auto") -> dict[str, Any]:
    """Queue one opt-in source-detail run, deduplicated by the durable job identity."""
    from photo_search.catalog.video import is_video_asset

    if is_video_asset(catalog.connection, int(asset_id)):
        raise CatalogError("USAGE", "source-detail face detection is only available for photos")
    target = face_targets(catalog, asset_ids=[int(asset_id)], limit=1)
    if not target:
        raise CatalogError("ASSET_NOT_FOUND", "the selected photo has no readable original")
    requested = str(device)
    if requested not in ("auto", "cpu", "gpu"):
        raise CatalogError("USAGE", "the requested device must be auto, cpu or gpu")
    item = target[0]
    now_ms = catalog.now_ms()
    published = catalog.read_one(
        "SELECT 1 FROM artifacts WHERE processor_id = ? AND input_revision = ? "
        "AND artifact_type='structured' AND artifact_revision = ? AND lifecycle_state = 'PUBLISHED' LIMIT 1",
        (
            contract.FACE_PROCESSOR_ID,
            str(item["input_revision"]),
            contract.FACE_DETAIL_ARTIFACT_REVISION,
        ),
    )
    if published is not None:
        succeeded = catalog.read_one(
            "SELECT job_id FROM jobs WHERE subject_type = 'asset' AND subject_id = ? "
            "AND input_revision = ? AND task_type = ? AND processor_id = ? "
            "AND state = 'SUCCEEDED' ORDER BY job_id DESC LIMIT 1",
            (
                str(item["asset_id"]),
                str(item["input_revision"]),
                contract.FACE_DETAIL_TASK_TYPE,
                contract.FACE_PROCESSOR_ID,
            ),
        )
        return {
            "job_id": None if succeeded is None else int(succeeded["job_id"]),
            "state": "SUCCEEDED",
            "asset_id": int(asset_id),
            "already_available": True,
        }
    with catalog.write() as connection:
        job_id = jobs.enqueue(
            connection,
            subject_type="asset",
            subject_id=str(item["asset_id"]),
            input_revision=str(item["input_revision"]),
            task_type=contract.FACE_DETAIL_TASK_TYPE,
            processor_id=contract.FACE_PROCESSOR_ID,
            now_ms=now_ms,
            requested_device=requested,
        )
        row = connection.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise CatalogError("JOB_NOT_FOUND", "the face enhancement task was not stored")
        state_value = str(row["state"])
        if state_value in REWINDABLE_STATES:
            connection.execute(
                "UPDATE jobs SET state = 'QUEUED', attempts = 0, progress = 0.0, "
                "lease_token = NULL, lease_expires_at = NULL, worker_id = NULL, run_after = ?, "
                "last_error_code = NULL, last_error_message = NULL, blocking_reason = NULL, "
                "resolved_device = NULL, runtime_provider = NULL, precision = NULL, "
                "runtime_capability_revision = NULL, dispatch_spec_revision = NULL, updated_at = ? "
                "WHERE job_id = ?",
                (now_ms, now_ms, int(job_id)),
            )
            state_value = "QUEUED"
        return {
            "job_id": int(job_id),
            "state": state_value,
            "asset_id": int(asset_id),
            "already_available": False,
        }


def _is_live(
    connection: sqlite3.Connection, *, asset_id: int, revision: str,
    task_type: str = contract.FACE_TASK_TYPE,
) -> bool:
    row = connection.execute(
        "SELECT 1 FROM jobs WHERE subject_type = 'asset' AND subject_id = ? "
        "AND input_revision = ? AND task_type = ? AND processor_id = ? AND state = 'RUNNING' "
        "AND lease_expires_at IS NOT NULL",
        (str(int(asset_id)), str(revision), str(task_type), contract.FACE_PROCESSOR_ID),
    ).fetchone()
    return row is not None


def _rewind(
    connection: sqlite3.Connection, *, asset_id: int, revision: str, now_ms: int,
    task_type: str = contract.FACE_TASK_TYPE,
) -> bool:
    """Reuse the same logical job for a forced re-detection (never a second row)."""
    placeholders = ", ".join("?" for _ in REWINDABLE_STATES)
    cursor = connection.execute(
        "UPDATE jobs SET state = ?, attempts = 0, progress = 0.0, lease_token = NULL, "
        "lease_expires_at = NULL, worker_id = NULL, run_after = ?, last_error_code = NULL, "
        "last_error_message = NULL, blocking_reason = NULL, resolved_device = NULL, "
        "runtime_provider = NULL, precision = NULL, runtime_capability_revision = NULL, "
        "dispatch_spec_revision = NULL, updated_at = ? "
        "WHERE subject_type = 'asset' AND subject_id = ? AND input_revision = ? "
        "AND task_type = ? AND processor_id = ? "
        f"AND state IN ({placeholders})",
        (
            jobs.STATE_QUEUED,
            int(now_ms),
            int(now_ms),
            str(int(asset_id)),
            str(revision),
            str(task_type),
            contract.FACE_PROCESSOR_ID,
            *REWINDABLE_STATES,
        ),
    )
    return bool(cursor.rowcount)


def job_counts(catalog: Catalog, *, task_type: str = contract.FACE_TASK_TYPE) -> dict[str, int]:
    return {
        str(row["state"]): int(row["count"])
        for row in catalog.read_all(
            "SELECT state, COUNT(*) AS count FROM jobs WHERE task_type = ? GROUP BY state "
            "ORDER BY state",
            (str(task_type),),
        )
    }


def pending_job_count(catalog: Catalog, *, task_type: str = contract.FACE_TASK_TYPE) -> int:
    counts = job_counts(catalog, task_type=task_type)
    return sum(
        count for state, count in counts.items() if state in ("QUEUED", "RUNNING", "RETRY_WAIT")
    )


def build_scheduler(catalog: Catalog, spec: Any) -> scheduler_engine.Scheduler:
    return scheduler_engine.Scheduler(
        catalog,
        [spec],
        lease_seconds=catalog.lease_seconds,
        lease_clock=catalog.lease_now_ms,
    )


def seal_snapshot(
    probe: dict[str, Any], *, runtime_package_id: str, now_ms: int
) -> RuntimeCapabilities:
    """Turn the observed device probe into one sealed capability snapshot.

    An installed-but-broken provider is reported as ``unavailable``/``unhealthy`` with the
    reason it failed, and a provider that was deliberately not probed (an explicit CPU run
    never opens the GPU driver) stays ``available`` with health ``unknown`` - it is listed,
    but this process has no evidence about it.
    """
    capabilities = probe["runtime"]
    entries: list[dict[str, Any]] = []
    if bool(probe["cuda_listed"]):
        gpu = probe["gpu"]
        checked = bool(gpu.get("checked"))
        entries.append(
            {
                "name": CUDA_PROVIDER,
                "device": "gpu",
                "precisions": ["FP32"],
                "available": True if not checked else bool(gpu["usable"]),
                "health": ("healthy" if gpu["usable"] else ("unhealthy" if checked else "unknown")),
                "health_checked_at": int(now_ms),
                "evidence_id": None,
            }
        )
    entries.append(
        {
            "name": CPU_PROVIDER,
            "device": "cpu",
            "precisions": ["FP32"],
            "available": bool(probe["cpu"]["usable"]),
            "health": "healthy" if probe["cpu"]["usable"] else "unhealthy",
            "health_checked_at": int(now_ms),
            "evidence_id": None,
        }
    )
    if probe["cpu"]["usable"] and (probe["gpu"]["usable"] or not bool(probe["cuda_listed"])):
        health = "healthy"
    elif probe["cpu"]["usable"]:
        health = "degraded"
    else:
        health = "unhealthy"
    facts = {
        "contract_version": contract.CONTRACT_VERSION,
        "capability_revision": "",
        "runtime_package_id": str(runtime_package_id),
        "runtime_backend": "onnxruntime",
        "runtime_package_name": "onnxruntime-gpu",
        "runtime_package_version": str(capabilities.runtime_version),
        "python_version": str(capabilities.python),
        "platform": str(capabilities.platform),
        "driver_version": None,
        "providers": entries,
        "health_status": health,
        "health_checked_at": int(now_ms),
        "measured_at": int(now_ms),
        "evidence_ids": [],
        "failure_code": None,
    }
    return RuntimeCapabilities.seal(facts)


def record_runtime_evidence(
    scheduler: scheduler_engine.Scheduler,
    spec: Any,
    cache: FaceEngineCache,
    *,
    data_root: str | Path | None,
    device: str,
    now_ms: int,
    observation_clock: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """Probe the devices, record the capability snapshot and the real qualifications."""
    probe = cache.probe(
        data_root, include_gpu=str(device) != "cpu", observation_clock=observation_clock,
    )
    times = probe.get("observed_at") or {}
    enumeration = times.get("enumeration")
    snapshot = seal_snapshot(
        probe, runtime_package_id=str(spec.runtime_package_id),
        now_ms=int(now_ms if enumeration is None else enumeration),
    )
    facts = dict(snapshot.envelope)
    facts["providers"] = [dict(provider) for provider in facts["providers"]]
    for provider in facts["providers"]:
        observed_at = times.get(provider["device"])
        if observed_at is not None:
            provider["health_checked_at"] = int(observed_at)
    snapshot = RuntimeCapabilities.seal(facts)
    observed_devices = ("cpu", "gpu") if probe["gpu"].get("checked") else ("cpu",)
    snapshot = scheduler.record_observation(
        snapshot, observed_devices=observed_devices, now_ms=scheduler.catalog.now_ms(),
    )
    qualified: list[str] = []
    for name, entry in (("cpu", probe["cpu"]), ("gpu", probe["gpu"])):
        if not entry.get("usable"):
            continue
        scheduler.record_qualification(
            processor_id=str(spec.processor_id),
            spec_revision=str(spec.spec_revision),
            device=str(name),
            precision=str(spec.supported_precisions[0]),
            provider_name=str(entry["provider"]),
            runtime_package_id=str(spec.runtime_package_id),
            now_ms=int(times.get(name) if times.get(name) is not None else now_ms),
            note=("pinned buffalo_l detection+recognition sessions created for this device"),
        )
        qualified.append(str(name))
    return {
        "capability_revision": str(snapshot.capability_revision),
        "runtime_package_id": str(snapshot.runtime_package_id),
        "providers": probe["reported_providers"],
        "qualified_devices": qualified,
        "cpu": probe["cpu"],
        "gpu": probe["gpu"],
    }


@_report_face_slot_errors
def run_queue(
    catalog: Catalog,
    *,
    data_root: str | Path | None = None,
    device: str = "auto",
    worker_id: str = "face-cli",
    limit: int | None = None,
    engine_cache: FaceEngineCache | None = None,
    cancel: Callable[[], bool] | None = None,
    deadline_ms: int | None = None,
    clock: Callable[[], float] | None = None,
    source_detail: bool = False,
    automatic_detail: bool = False,
    video_poster: bool = False,
    video_poster_time: int | None = None,
    video_hd: bool = False,
    video_source_ids: Sequence[int | None] | None = None,
    job_ids: Sequence[int] | None = None,
    claim_check: Callable[[], bool] | None = None,
    release_semantic_worker: Callable[[], None] | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Drain the runnable face jobs; bounded, single-threaded, no sleeping."""
    spec = face_processor_spec(
        source_detail=source_detail, automatic_detail=automatic_detail, video_poster=video_poster,
        video_poster_time=video_poster_time, video_hd=video_hd
    )
    scheduler = build_scheduler(catalog, spec)
    scheduler.job_ids = None if job_ids is None else tuple(int(value) for value in job_ids)
    if (job_ids is not None and not job_ids) or (claim_check is not None and not claim_check()):
        return {"steps": 0, "jobs": job_counts(catalog, task_type=spec.task_type),
                "pending_jobs": pending_job_count(catalog, task_type=spec.task_type), "reason": "NO_CLAIM_ALLOWED"}
    cache = engine_cache or FaceEngineCache()

    def stopped() -> bool:
        return bool((cancel is not None and cancel()) or (claim_check is not None and not claim_check()))

    def resource() -> Any:
        return nullcontext() if str(device).lower() == "cpu" else background_model_slot(cancel_check=stopped)

    # A probe may initialize GPU models, so switch model families while holding the slot.
    with resource():
        if release_semantic_worker is not None and str(device).lower() != "cpu":
            release_semantic_worker()
        def report_probe(operation: str | None) -> None:
            if progress_callback is not None:
                try:
                    progress_callback({"steps": 0, "detail": "processing_faces", "operation": operation,
                                       "current_task": 0})
                except Exception:
                    pass
        report_probe("loading_model")
        try:
            evidence = record_runtime_evidence(
                scheduler,
                spec,
                cache,
                data_root=data_root if data_root is not None else catalog.data_root,
                device=str(device),
                now_ms=catalog.now_ms(),
                observation_clock=catalog.now_ms,
            )
        finally:
            report_probe(None)
    scheduler.capability_revision = str(evidence["capability_revision"])
    executor = face_executor(
        catalog,
        data_root=data_root,
        engine_cache=cache,
        cancel=stopped if video_hd else cancel,
        deadline_ms=deadline_ms,
        clock=clock,
        preserve_source_detail=source_detail,
        video_source_ids=video_source_ids,
        **({"progress_callback": lambda operation: report_progress(operation)} if progress_callback is not None else {}),
    )
    steps = 0
    last_counts_steps = -1
    counts: dict[str, int] = {}

    def report_progress(operation: str | None = None, *, active: bool = False) -> None:
        if progress_callback is None:
            return
        nonlocal last_counts_steps, counts
        if operation is None and last_counts_steps < 0:
            last_counts_steps = steps
            try:
                counts = job_counts(catalog, task_type=spec.task_type)
            except Exception:
                logger.warning("Face task status count failed", exc_info=True)
        try:
            progress_callback({"steps": steps, "detail": "processing_faces", "operation": operation,
                               "current_task": steps + 1 if active or operation else 0, "jobs": counts})
        except Exception:
            pass

    task_clock = clock or time.monotonic
    task_started = 0.0
    budget = contract.DEFAULT_DEADLINE_MS if deadline_ms is None else int(deadline_ms)

    def execute(request: dict[str, Any]) -> dict[str, Any]:
        result = executor(request)
        report_progress("submitting_result")
        return result

    def guard_result(result: Any) -> Any:
        if result.state != "SUCCEEDED" or (task_clock() - task_started) * 1000.0 <= budget:
            return result
        envelope = result.to_envelope()
        envelope.update(state="RETRY_WAIT", progress=0.0, artifacts=[], error={
            "code": "FACE_DEADLINE_EXCEEDED", "message": "the face task budget was exhausted",
            "retryable": True, "blocking_reason": None,
        })
        return scheduler_engine.JobResult.from_envelope(envelope)

    execution_started = False

    @contextmanager
    def monitor(request: Any) -> Any:
        nonlocal execution_started, task_started
        execution_started = True
        task_started = task_clock()
        with heartbeat.track(request, worker_id):
            report_progress("resolving_source", active=True)
            try:
                yield
            finally:
                report_progress()

    heartbeat = JobLeaseHeartbeat(
        catalog, lease_seconds=catalog.lease_seconds, clock=catalog.lease_now_ms,
        budget_seconds=(contract.DEFAULT_DEADLINE_MS if deadline_ms is None else max(0, int(deadline_ms))) / 1000,
    )
    if progress_callback is not None:
        report_progress()
    try:
        while limit is None or steps < max(0, int(limit)):
            if claim_check is not None and not claim_check():
                break
            if cancel is not None and cancel():
                break
            try:
                # Taking the slot before run_once also precedes the job claim and lease.
                with resource():
                    if stopped():
                        break
                    if release_semantic_worker is not None and str(device).lower() != "cpu":
                        release_semantic_worker()
                    execution_started = False
                    ran = scheduler.run_once(execute, worker_id=worker_id, now_ms=catalog.lease_now_ms(),
                                             completion_clock=catalog.lease_now_ms,
                                             lease_monitor=None if video_poster or video_hd else monitor,
                                             **({} if video_poster or video_hd else {"result_guard": guard_result}))
            except CatalogError as error:
                if not execution_started or error.code not in (STALE_LEASE, LEASE_CONFLICT):
                    raise
                logger.warning("Face result rejected after lease loss: %s", error.code)
                ran = True
            except (BackgroundSlotBusy, BackgroundSlotCancelled) as error:
                final_counts = job_counts(catalog, task_type=spec.task_type)
                return {
                    "steps": steps, "jobs": final_counts,
                    "pending_jobs": sum(count for state, count in final_counts.items()
                                        if state in ("QUEUED", "RUNNING", "RETRY_WAIT")),
                    "reason": "CANCELLED" if isinstance(error, BackgroundSlotCancelled)
                    else "BACKGROUND_MODEL_SLOT_BUSY", **evidence,
                }
            if not ran:
                break
            steps += 1
            report_progress()
    finally:
        heartbeat.close()
    counts = job_counts(catalog, task_type=spec.task_type)
    last_counts_steps = steps
    report_progress()
    return {
        "steps": steps,
        "jobs": counts,
        "pending_jobs": sum(count for state, count in counts.items()
                            if state in ("QUEUED", "RUNNING", "RETRY_WAIT")),
        **evidence,
    }



def catch_up_index(
    catalog: Catalog, *, coordinator: FaceIndexCoordinator | None = None, limit: int = 100_000,
    claim_check: Callable[[], bool] | None = None,
    include_index_state: bool = True,
    on_published: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """Publish and confirm pending events, optionally returning full index statistics."""
    index = coordinator or FaceIndexCoordinator(catalog)
    published = index.process_all(
        now_ms=catalog.now_ms(), limit=int(limit),
        **({"claim_check": claim_check} if claim_check is not None else {}),
        **({"on_published": on_published} if on_published is not None else {}),
    )
    result = {"published": published}
    if include_index_state:
        result["index"] = index.index_state()
    return result


def catch_up_association(
    catalog: Catalog, *, coordinator: FaceIndexCoordinator | None = None,
    limit: int = 100_000, spec_revision: str = contract.FACE_SPEC_REVISION,
) -> dict[str, Any]:
    """Group the faces whose facts are already published and confirmed."""
    return reconcile(
        catalog, coordinator=coordinator, limit=int(limit), spec_revision=str(spec_revision)
    )


def rematch_unassigned(
    catalog: Catalog,
    *,
    limit: int = 100_000,
    after_asset_id: int = 0,
    publication_limit: int = 100_000,
    include_index_state: bool = True,
) -> dict[str, Any]:
    """Reconsider stored, unassigned faces without detection or resetting human knowledge.

    Only the explicitly compatible buffalo_l v1/v2 generations are eligible. Old faces
    superseded by a v2 publication (including a zero-face result) are not resurrected.
    The existing durable queue/index/control gates still own publication and assignment.
    """
    legacy = "face-buffalo-l-scrfd-arcface-v1"
    current = contract.FACE_SPEC_REVISION
    limit = max(0, int(limit))
    with catalog.write() as connection:
        targets = connection.execute(
            "SELECT f.asset_id, f.spec_revision, MAX(f.face_revision) AS face_revision "
            "FROM faces AS f JOIN assets AS a ON a.asset_id = f.asset_id "
            "JOIN face_embeddings AS e ON e.face_id = f.face_id "
            "WHERE a.state = 'ACTIVE' AND f.input_revision = a.sha256 AND f.asset_id > ? "
            "AND f.spec_revision IN (?, ?) AND e.processor_id = ? AND e.space_id = ? "
            "AND e.dimension = ? AND e.metric = 'cosine' AND e.normalization = 'L2' "
            "AND NOT EXISTS (SELECT 1 FROM face_person_links AS l "
            " WHERE l.face_id = f.face_id AND l.decision = 'CONFIRMED') "
            "AND NOT EXISTS (SELECT 1 FROM face_assignment_controls AS c "
            " WHERE c.face_id = f.face_id AND c.mode IN ('MANUAL_ASSIGNED', 'MANUAL_UNASSIGNED')) "
            "AND (f.spec_revision = ? OR ("
            " NOT EXISTS (SELECT 1 FROM faces AS n WHERE n.asset_id = f.asset_id "
            "  AND n.spec_revision = ?) AND NOT EXISTS (SELECT 1 FROM artifacts AS ar "
            "  WHERE ar.processor_id = ? AND ar.input_revision = f.input_revision "
            "  AND ar.artifact_type='structured' AND ar.artifact_revision = ? AND ar.lifecycle_state = 'PUBLISHED'))) "
            "GROUP BY f.asset_id, f.spec_revision ORDER BY f.asset_id LIMIT ?",
            (
                max(0, int(after_asset_id)),
                legacy,
                current,
                contract.FACE_PROCESSOR_ID,
                contract.FACE_SPACE_ID,
                contract.FACE_DIMENSION,
                current,
                current,
                contract.FACE_PROCESSOR_ID,
                contract.FACE_ARTIFACT_REVISION,
                limit + 1 if limit else 0,
            ),
        ).fetchall()
        has_more = len(targets) > limit
        targets = targets[:limit]
        for row in targets:
            connection.execute(
                "INSERT INTO face_association_queue(asset_id, spec_revision, face_revision, "
                "queued_at) VALUES (?, ?, ?, ?) ON CONFLICT(asset_id) DO NOTHING",
                (
                    int(row["asset_id"]),
                    str(row["spec_revision"]),
                    int(row["face_revision"]),
                    catalog.now_ms(),
                ),
            )
    # Candidate publication needs no model files or ONNX session. It also resumes a
    # previous interrupted rematch before computing any new assignments.
    index = FaceIndexCoordinator(catalog)
    published = (
        catch_up_index(
            catalog, coordinator=index, limit=publication_limit, include_index_state=include_index_state
        ) if limit else None
    )
    # Existing automatic detail and video publications have their own generations.
    # Manual detail faces are not enqueued here. Share one bounded publication budget.
    publication_remaining = max(0, int(publication_limit) - int(published["published"])) if published else 0
    recovery_indices: dict[str, Any] = {}
    from photo_search.face import detail_policy

    recovery_specs = [contract.FACE_VIDEO_HD_SPEC_REVISION]
    if detail_policy.compatibility_verified():
        recovery_specs.insert(0, contract.FACE_DETAIL_SPEC_REVISION)
    for spec in recovery_specs:
        if publication_remaining <= 0:
            break
        result = catch_up_index(
            catalog, coordinator=FaceIndexCoordinator(catalog, spec_revision=spec),
            limit=publication_remaining, include_index_state=include_index_state,
        )
        recovery_indices[spec] = result
        publication_remaining -= int(result["published"])
    budget = [publication_remaining]
    results: dict[str, Any] = {}
    remaining = limit
    for revision in (legacy, current):
        if remaining <= 0:
            break
        result = reconcile(
            catalog,
            coordinator=FaceIndexCoordinator(catalog, spec_revision=revision),
            spec_revision=revision,
            limit=remaining,
            asset_ids=[
                int(row["asset_id"]) for row in targets if str(row["spec_revision"]) == revision
            ],
            publication_limit=publication_limit,
            publication_budget=budget,
        )
        results[revision] = result
        remaining -= int(result["processed"])
    for spec in recovery_specs:
        if remaining <= 0:
            break
        queue = "face_detail_association_queue" if spec == contract.FACE_DETAIL_SPEC_REVISION else "face_association_queue"
        selected = catalog.read_all(
            f"SELECT asset_id, face_revision, queued_at FROM {queue} "
            "WHERE spec_revision=? ORDER BY queued_at, asset_id LIMIT ?",
            (spec, remaining),
        )
        if not selected:
            continue
        deferred_ids: list[int] = []
        result = reconcile(
            catalog, coordinator=FaceIndexCoordinator(catalog, spec_revision=spec),
            spec_revision=spec, limit=remaining,
            asset_ids=[int(row["asset_id"]) for row in selected],
            publication_limit=publication_limit, include_decisions=False,
            publication_budget=budget, deferred_asset_ids=deferred_ids,
        )
        if deferred_ids:
            # Move only unchanged, actually deferred rows behind the current queue.
            # A fresh detection or mapping decision owns any concurrently replaced row.
            deferred_set = set(deferred_ids)
            with catalog.write() as connection:
                if queue == "face_detail_association_queue":
                    last = connection.execute(
                        f"SELECT queued_at FROM {queue} WHERE spec_revision=? "
                        "ORDER BY queued_at DESC LIMIT 1", (spec,),
                    ).fetchone()
                else:
                    last = connection.execute(
                        f"SELECT queued_at FROM {queue} ORDER BY queued_at DESC LIMIT 1"
                    ).fetchone()
                next_time = max(catalog.now_ms(), int(last[0]) + 1 if last else 0)
                for row in selected:
                    if int(row["asset_id"]) not in deferred_set:
                        continue
                    connection.execute(
                        f"UPDATE {queue} SET queued_at=? WHERE asset_id=? AND spec_revision=? "
                        "AND face_revision=? AND queued_at=?",
                        (next_time, int(row["asset_id"]), spec,
                         int(row["face_revision"]), int(row["queued_at"])),
                    )
                    next_time += 1
        results[spec] = result
        remaining -= int(result["processed"])
    # Reconciliation may enqueue representative repairs; spend only the remainder.
    publication_remaining = budget[0]
    for spec in (current, *recovery_specs):
        if publication_remaining <= 0:
            break
        result = catch_up_index(
            catalog, coordinator=FaceIndexCoordinator(catalog, spec_revision=spec),
            limit=publication_remaining, include_index_state=False,
        )
        publication_remaining -= int(result["published"])
    recovery_pending = any(
        catalog.read_one(
            f"SELECT 1 FROM {queue} WHERE spec_revision=? LIMIT 1", (spec,)
        ) is not None
        for spec, queue in (
            (contract.FACE_DETAIL_SPEC_REVISION, "face_detail_association_queue"),
            (contract.FACE_VIDEO_HD_SPEC_REVISION, "face_association_queue"),
        )
    )
    recovery_pending = recovery_pending or any(
        catalog.read_one(
            "SELECT 1 FROM face_index_outbox WHERE state IN ('PENDING','IN_FLIGHT') "
            "AND generation_id=? LIMIT 1",
            (FaceIndexCoordinator(catalog, spec_revision=spec).generation_id,),
        ) is not None
        for spec in (legacy, current, contract.FACE_DETAIL_SPEC_REVISION, contract.FACE_VIDEO_HD_SPEC_REVISION)
    )
    return {
        "recovery_pending": recovery_pending,
        "policy_revision": contract.ASSOCIATION_POLICY_REVISION,
        "merge_threshold": contract.MERGE_THRESHOLD,
        "selected_assets": len(targets),
        "has_more": has_more,
        "next_after_asset_id": int(targets[-1]["asset_id"]) if has_more and targets else None,
        "index": published,
        "recovery_indices": recovery_indices,
        "association": results,
        "processed": sum(int(r["processed"]) for r in results.values()),
        "merged": sum(int(r["merged"]) for r in results.values()),
        "new_groups": sum(int(r["new_groups"]) for r in results.values()),
        "suggested": sum(int(r["suggested"]) for r in results.values()),
        "deferred": sum(int(r["deferred"]) for r in results.values()),
    }


def detect(
    catalog: Catalog,
    *,
    data_root: str | Path | None = None,
    device: str = "auto",
    force: bool = False,
    limit: int | None = None,
    asset_ids: Sequence[int] | None = None,
    engine_cache: FaceEngineCache | None = None,
    source_detail: bool = False,
    video_poster: bool = False,
    video_poster_time: int | None = None,
    video_hd: bool = False,
    video_source_ids: Sequence[int | None] | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    claim_check: Callable[[], bool] | None = None,
    include_decisions: bool = True,
    refresh_detail: bool = False,
    _video_group: bool = False,
    release_semantic_worker: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """The whole closed loop: queue, detect, publish candidates, group conservatively."""
    if video_poster and video_poster_time is None:
        # Separate scheduler identities by actual poster frame, preserving photo job identities.
        groups: dict[int, list[int]] = {}
        for candidate in face_targets(catalog, asset_ids=asset_ids, limit=limit, with_poster_time=True):
            if candidate["poster_time_ms"] is not None:
                groups.setdefault(int(candidate["poster_time_ms"]), []).append(int(candidate["asset_id"]))
        combined: dict[str, Any] = {"enqueue": {"targets": 0, "queued": 0, "rewound": 0, "live": 0},
                                    "run": {"steps": 0}, "index": {}, "association": {},
                                    "index_after_association": {}, "jobs": {}}
        for frame, ids in groups.items():
            if claim_check is not None and not claim_check():
                break
            completed = int(combined["run"]["steps"])
            def report_group(update: dict[str, Any]) -> None:
                if progress_callback is not None:
                    progress_callback({**update, "steps": completed + int(update.get("steps", 0))})
            result = detect(catalog, data_root=data_root, device=device, force=force, limit=limit,
                            asset_ids=ids, engine_cache=engine_cache, video_poster=True,
                            video_poster_time=frame, video_hd=video_hd, video_source_ids=video_source_ids,
                            _video_group=True,
                            progress_callback=report_group if progress_callback is not None else None,
                            claim_check=claim_check, include_decisions=include_decisions,
                            release_semantic_worker=release_semantic_worker)
            for key in combined["enqueue"]:
                combined["enqueue"][key] += int(result["enqueue"].get(key, 0))
            combined["run"]["steps"] += int(result["run"].get("steps", 0))
            if result["run"].get("reason"):
                combined["run"]["reason"] = result["run"]["reason"]
            combined["association"]["processed"] = int(combined["association"].get("processed", 0)) + int(result.get("association", {}).get("processed", 0))
            if combined["run"].get("reason") in ("CANCELLED", "BACKGROUND_MODEL_SLOT_BUSY"):
                break
        return combined
    if video_poster:
        from photo_search.media.cache import MediaCache
        from photo_search.media.video_processing import POSTER_SPEC

        candidates = face_targets(catalog, asset_ids=asset_ids, limit=limit, with_poster_time=True)
        media_cache = MediaCache.open(data_root if data_root is not None else catalog.data_root)
        targets = []
        for candidate in candidates:
            if candidate.pop("poster_time_ms") != video_poster_time:
                continue
            path = media_cache.artifact_path(spec=POSTER_SPEC, sha256=candidate["input_revision"])
            if media_cache.is_published(path):
                targets.append(candidate)
    else:
        targets = face_targets(catalog, asset_ids=asset_ids, limit=limit)
    all_targets = list(targets)
    refresh_detail = refresh_detail and source_detail and not force and not video_poster

    def report_work(kind: str, count: int, total: int | None = None) -> None:
        if progress_callback is not None:
            try:
                progress_callback({"work_state": kind, "visited": count, "total": total})
            except Exception:
                logger.warning("Face maintenance progress callback failed", exc_info=True)

    if source_detail:
        from photo_search.face.detail_policy import restore
        eligible = []
        for checked, target in enumerate(targets, 1):
            if claim_check is not None and not claim_check():
                break
            if not restore(
                catalog, asset_id=int(target["asset_id"]), input_revision=str(target["input_revision"]),
                **({"reuse_ready": True} if refresh_detail else {}),
            ):
                eligible.append(target)
            if refresh_detail and (checked == 1 or checked % 32 == 0 or checked == len(targets)):
                report_work("checking_faces", checked, len(targets))
        targets = eligible
    task_type = (f"{contract.FACE_VIDEO_HD_TASK_TYPE}_{int(video_poster_time)}" if video_hd else
                 contract.video_face_task_type(int(video_poster_time)) if video_poster and video_poster_time is not None else
                 contract.FACE_DETAIL_AUTO_TASK_TYPE if source_detail else contract.FACE_TASK_TYPE)
    queued = enqueue_targets(
        catalog, targets, now_ms=catalog.now_ms(), force=bool(force), device=str(device),
        task_type=task_type,
        **({"claim_check": claim_check} if claim_check is not None else {}),
    )
    if claim_check is not None and not claim_check():
        return {"enqueue": queued, "run": {"steps": 0}, "index": {}, "association": {},
                "index_after_association": {}, "jobs": job_counts(catalog)}
    selected_jobs = _job_ids_for_targets(
        catalog, targets, task_type=task_type, processor_id=contract.FACE_PROCESSOR_ID
    )
    if video_poster and selected_jobs:
        # Verify repaired immutable documents before reopening blocked work. No file I/O
        # takes place inside the write transaction below.
        from photo_search.artifacts.store import ArtifactStore
        repaired = []
        store = ArtifactStore.open(data_root if data_root is not None else catalog.data_root)
        for job_id in selected_jobs:
            blocked = catalog.read_one(
                "SELECT input_revision FROM jobs WHERE job_id=? AND state='BLOCKED' AND last_error_code='ARTIFACT_MISSING'", (job_id,),
            )
            if blocked is None:
                continue
            artifact = catalog.read_one(
                "SELECT * FROM artifacts WHERE processor_id=? AND input_revision=? "
                "AND artifact_type='structured' AND artifact_revision=? AND lifecycle_state='PUBLISHED'",
                (contract.FACE_PROCESSOR_ID, blocked["input_revision"],
                 f"{contract.FACE_VIDEO_HD_ARTIFACT_REVISION}:{int(video_poster_time)}" if video_hd
                 else contract.video_face_artifact_revision(int(video_poster_time))),
            )
            if artifact is not None:
                try:
                    store.read(artifact)
                except CatalogError:
                    continue
                repaired.append(job_id)
        with catalog.write() as connection:
            for job_id in repaired:
                connection.execute(
                    "UPDATE jobs SET state='QUEUED',attempts=0,run_after=?,updated_at=?, "
                    "last_error_code=NULL,last_error_message=NULL,blocking_reason=NULL "
                    "WHERE job_id=? AND state='BLOCKED' AND last_error_code='ARTIFACT_MISSING'",
                    (catalog.now_ms(), catalog.now_ms(), job_id),
                )
            for job_id in selected_jobs:
                if video_hd:
                    connection.execute(
                        "UPDATE jobs SET state='QUEUED',attempts=0,run_after=?,updated_at=?, "
                        "last_error_code=NULL,last_error_message=NULL,blocking_reason=NULL "
                        "WHERE job_id=? AND state IN ('FAILED','CANCELLED')",
                        (catalog.now_ms(), catalog.now_ms(), job_id),
                    )
                connection.execute(
                    "UPDATE jobs SET state='QUEUED',attempts=0,run_after=?,updated_at=?, "
                    "last_error_code=NULL,last_error_message=NULL,blocking_reason=NULL "
                    "WHERE job_id=? AND state='SUCCEEDED' AND NOT EXISTS (SELECT 1 FROM metadata m "
                    "JOIN jobs j ON j.job_id=? WHERE m.key='video_face_current:' || j.subject_id "
                    "AND m.value=j.input_revision || ? || ?)",
                    (catalog.now_ms(), catalog.now_ms(), job_id, job_id,
                     ':video-face@2:' if video_hd else ':video-poster@1:', str(video_poster_time)),
                )
                connection.execute(
                    "UPDATE jobs SET state='QUEUED',attempts=0,run_after=?,updated_at=?, "
                    "last_error_code=NULL,last_error_message=NULL,blocking_reason=NULL "
                    "WHERE job_id=? AND state='BLOCKED' AND last_error_code='SOURCE_FILE_MISSING'",
                    (catalog.now_ms(), catalog.now_ms(), job_id),
                )
        active = []
        for start in range(0, len(selected_jobs), 500):
            batch = selected_jobs[start:start + 500]
            marks = ",".join("?" for _ in batch)
            active.extend(int(row["job_id"]) for row in catalog.read_all(
                f"SELECT job_id FROM jobs WHERE job_id IN ({marks}) AND state IN ('QUEUED','RETRY_WAIT','RUNNING')",
                tuple(batch),
            ))
        selected_jobs = active
    run = run_queue(
        catalog,
        data_root=data_root,
        device=str(device),
        limit=limit,
        engine_cache=engine_cache,
        source_detail=bool(source_detail),
        automatic_detail=bool(source_detail),
        video_poster=video_poster,
        video_poster_time=video_poster_time,
        video_hd=video_hd,
        video_source_ids=video_source_ids,
        job_ids=selected_jobs,
        progress_callback=progress_callback,
        claim_check=claim_check,
        **({"release_semantic_worker": release_semantic_worker} if release_semantic_worker is not None else {}),
    ) if selected_jobs else {"steps": 0, "jobs": {} if _video_group else job_counts(catalog, task_type=task_type)}
    if claim_check is not None and not claim_check():
        # Keep durable detection results and outbox entries for the resumed call.
        # Publication and association can be lengthy, so do not keep the model slot
        # occupied after the worker has observed a pause request.
        return {
            "enqueue": queued,
            "run": run,
            "index": {},
            "association": {},
            "index_after_association": {},
            "jobs": job_counts(catalog),
        }
    spec_revision = (
        contract.FACE_DETAIL_SPEC_REVISION if source_detail else
        contract.FACE_VIDEO_HD_SPEC_REVISION if video_hd else contract.FACE_SPEC_REVISION
    )
    index = FaceIndexCoordinator(catalog, spec_revision=spec_revision)
    gate = {"claim_check": claim_check} if claim_check is not None else {}
    def publish_pending(kind: str) -> dict[str, Any]:
        if _video_group:
            # The grouped result consumes only counts, never a per-frame index snapshot.
            return catch_up_index(catalog, coordinator=index, include_index_state=False, **gate)
        if not refresh_detail:
            return catch_up_index(catalog, coordinator=index, **gate)
        return catch_up_index(
            catalog, coordinator=index, include_index_state=False,
            on_published=lambda count: report_work(kind, count), **gate,
        )

    published = publish_pending("publishing_faces")
    association: dict[str, Any] = {}
    published_again: dict[str, Any] = {}
    if claim_check is None or claim_check():
        association = reconcile(
            catalog, coordinator=index, spec_revision=spec_revision,
            asset_ids=[int(target["asset_id"]) for target in all_targets],
            **({"on_visited": lambda count, total: report_work("associating_faces", count, total)}
               if refresh_detail else {}),
            **({"include_decisions": False} if not include_decisions else {}), **gate,
        )
    if claim_check is None or claim_check():
        published_again = publish_pending("republishing_faces")
    return {
        "enqueue": queued,
        "run": run,
        "index": published,
        "association": association,
        "index_after_association": published_again,
        "jobs": {} if _video_group else job_counts(catalog),
    }


def _job_ids_for_targets(
    catalog: Catalog,
    targets: Sequence[dict[str, Any]],
    *,
    task_type: str,
    processor_id: str,
) -> list[int]:
    """Fetch the exact current job identities for a target batch in bounded SQL calls."""
    target_revisions = {
        (str(int(target["asset_id"])), str(target["input_revision"])) for target in targets
    }
    if not target_revisions:
        return []
    asset_ids = sorted({int(asset_id) for asset_id, _ in target_revisions})
    job_ids: dict[tuple[str, str], int] = {}
    # Stay below SQLite's portable bind parameter ceiling while keeping one query per chunk.
    for start in range(0, len(asset_ids), 800):
        batch = asset_ids[start : start + 800]
        slots = ",".join("?" for _ in batch)
        rows = catalog.read_all(
            "SELECT job_id,subject_id,input_revision FROM jobs WHERE subject_type='asset' "
            f"AND subject_id IN ({slots}) AND task_type=? AND processor_id=? ORDER BY job_id",
            (*tuple(str(asset_id) for asset_id in batch), str(task_type), str(processor_id)),
        )
        for row in rows:
            key = (str(row["subject_id"]), str(row["input_revision"]))
            if key in target_revisions:
                job_ids[key] = int(row["job_id"])
    return [job_ids[key] for key in sorted(target_revisions) if key in job_ids]


def weights_report(data_root: str | Path | None = None) -> dict[str, Any]:
    """Verify the pinned files and describe them without leaking a local path."""
    resolved = weights.resolve_and_verify(data_root)
    return {
        "status": "ok",
        "model_fingerprint": resolved.fingerprint,
        "config_hash": resolved.config_hash,
        "space_id": resolved.space_id,
        "files": weights.inspect(resolved),
    }
