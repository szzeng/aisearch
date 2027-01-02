"""P4-02Y §5: the observable state of one library refresh.

The refresh is an *internal* maintenance run: the public API reports counts, stage names
and a state, never an asset-id list of the user's library (P4-02Y §4). This module is the
single place that decides which facts a client may see, so the HTTP layer, the diagnostics
tool and the tests all describe the same thing.
"""

from __future__ import annotations

import copy
import re
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

#: ``IDLE`` is the state before the first refresh of a process; the rest are the stages of
#: one run. ``SEARCH_READY`` and ``COMPLETE`` are deliberately distinct: the first means
#: this round's new content is already reachable through the current search path, the second
#: that the available enrichment stages have also finished (P4-02Y §5).
REFRESH_STATES = (
    "IDLE",
    "SCANNING",
    "INDEXING",
    "SEARCH_READY",
    "ENRICHING",
    "COMPLETE",
    "PARTIAL_FAILED",
    "FAILED",
)

#: How a stage ended. ``SKIPPED_UNAVAILABLE`` is a reportable outcome, not a failure: this
#: machine has no weights/model/dataset for that processor (P4-02Y §6).
STAGE_OK = "OK"
STAGE_SKIPPED = "SKIPPED_UNAVAILABLE"
STAGE_SKIPPED_NO_TARGETS = "SKIPPED_NO_TARGETS"
STAGE_FAILED = "FAILED"


def empty_counters() -> dict[str, Any]:
    """The refresh-wide counters, all zero before the first source is scanned."""
    return {
        "sources_requested": 0,
        "sources_scanned": 0,
        "sources_failed": 0,
        "enumerated": 0,
        "unchanged_reused": 0,
        "hash_targets": 0,
        "hash_bytes": 0,
        "new_assets": 0,
        "rebound_assets": 0,
        "locations_added": 0,
        "locations_missing": 0,
        "content_delta_count": 0,
        "location_delta_count": 0,
        "delta_overflow": False,
        "scan_ms": 0,
        "search_ready_ms": None,
        "complete_ms": None,
    }


class RefreshStatus:
    """Thread-safe, JSON-ready snapshot of the refresh a process is running (or ran)."""

    def __init__(
        self,
        *,
        refresh_id: str,
        source_ids: Sequence[int] | None,
        batch_size: int,
        started_at_ms: int,
        mode: str = "refresh",
        face_profile: str = "source_detail",
        now_ms: int | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._build_root: Path | None = None
        self._stage_started = self._build_started = 0.0
        self._logged_errors = 0
        self._now_ms = now_ms
        self._rate_sample: tuple[tuple[Any, ...], int, int] | None = None
        self._data: dict[str, Any] = {
            "refresh_id": str(refresh_id),
            "state": "SCANNING",
            "mode": str(mode),
            "face_profile": str(face_profile),
            "search_ready": False,
            "search_ready_basis": None,
            "source_ids": None if source_ids is None else [int(v) for v in source_ids],
            "batch_size": int(batch_size),
            "started_at_ms": int(started_at_ms),
            "updated_at_ms": int(started_at_ms),
            "progress_updated_at_ms": None,
            "finished_at_ms": None,
            "activity": None,
            "stages": {},
            "failed_stages": [],
            "sources": [],
            "counters": empty_counters(),
            "errors": [],
        }

    # ------------------------------------------------------------------ writes
    def start_build_log(self, root: Path | None) -> None:
        if isinstance(root, Path) and self._data["mode"] == "build":
            self._build_root = root
            self._build_started = time.monotonic()
            self.log_stage("build", "START")

    def log_stage(self, stage: str, state: str, code: Any = None, *, counts: Mapping[str, Any] | None = None) -> None:
        """Worker only. Never write a status snapshot, filename or exception message."""
        if self._build_root is None:
            return
        try:
            from photo_search.config import runtime_dir
            from photo_search.storage import _safe_directory, _safe_file

            now = time.monotonic()
            if state == "START":
                self._stage_started = now
            started = self._build_started if stage == "build" else self._stage_started
            if not re.fullmatch(r"[a-z_]{1,32}", stage) or not re.fullmatch(r"[A-Z_]{1,32}", state):
                return
            stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            line = f"{stamp} {stage} {state} elapsed_ms={int((now - started) * 1000)}"
            if isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", code):
                line += f" code={code}"
            if counts:
                for key in ("sources_failed", "failed_assets", "backlog_failed", "failed", "blocked"):
                    value = counts.get(key)
                    if type(value) is int and value > 0:
                        line += f" {key}={value}"
            folder = runtime_dir(self._build_root)
            folder.mkdir(exist_ok=True)
            if not _safe_directory(folder, self._build_root):
                return
            path = folder / "build.log"
            info = _safe_file(path, self._build_root)
            if info and info.st_nlink != 1:
                return
            if info and info.st_size >= 256 * 1024:
                path.replace(folder / "build.log.1")
                info = None
            with path.open("a" if info else "x", encoding="utf-8") as stream:
                stream.write(line + "\n")
        except Exception:  # Diagnostics must never prevent a build or flood retries.
            self._build_root = None

    def _touch(self, data: dict[str, Any]) -> None:
        if self._now_ms is not None:
            data["updated_at_ms"] = int(self._now_ms())

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def set_face_profile(self, profile: str) -> None:
        with self._lock:
            self._data["face_profile"] = str(profile)
            self._touch(self._data)

    def set_state(self, state: str, **fields: Any) -> None:
        if state not in REFRESH_STATES:
            raise ValueError(f"unknown refresh state {state!r}")
        with self._lock:
            self._data["state"] = state
            self._data.update(fields)
            self._touch(self._data)

    def set_counters(self, **values: Any) -> None:
        with self._lock:
            self._data["counters"].update(values)
            self._touch(self._data)

    def set_activity(
        self,
        *,
        phase: str,
        detail: str,
        completed: int | None = None,
        total: int | None = None,
        waiting_reason: str | None = None,
        source_index: int | None = None,
        source_total: int | None = None,
        source_id: int | None = None,
        cycle: str | None = None,
        mark_progress: bool = True,
        candidates: int | None = None,
        excluded: int | None = None,
        rate_count: int | None = None,
        metric: str | None = None,
        run_confirmed: int | None = None,
        processed: int | None = None,
        current_task: int | None = None,
        batch_total: int | None = None,
        pending: int | None = None,
        failed: int | None = None,
        succeeded: int | None = None,
        blocked: int | None = None,
        retrying: int | None = None,
        work_state: str | None = None,
        confirmed_incomplete: bool | None = None,
        classification_progress: Mapping[str, Any] | None = None,
    ) -> None:
        """Publish the current in-memory activity without creating durable progress rows."""
        observed = (
            int(self._now_ms())
            if self._now_ms is not None
            else int(time.time_ns() // 1_000_000)
        )
        with self._lock:
            previous = self._data.get("activity")
            previous = previous if isinstance(previous, Mapping) else {}
            if (
                str(phase) != "semantic"
                and previous.get("phase") == str(phase)
                and previous.get("cycle") == cycle
                and previous.get("source_index") == source_index
                and previous.get("source_id") == source_id
                and previous.get("total") == total
                and completed is not None
                and previous.get("completed") is not None
            ):
                completed = max(int(completed), int(previous["completed"]))
            if completed is not None:
                completed = max(0, int(completed))
            if total is not None:
                total = max(0, int(total))
                if completed is not None and phase != "face":
                    completed = min(completed, total)
            activity: dict[str, Any] = {
                "phase": str(phase),
                "detail": str(detail),
                "completed": completed,
                "total": total,
                "waiting_reason": None if waiting_reason is None else str(waiting_reason),
            }
            if (phase == previous.get("phase") and detail == previous.get("detail")
                    and cycle == previous.get("cycle")):
                for key in ("current_operation", "operation_started_at_ms"):
                    if key in previous:
                        activity[key] = previous[key]
            activity_key = (str(phase), str(detail), cycle, source_index, source_id, waiting_reason)
            previous_key = (previous.get("phase"), previous.get("detail"), previous.get("cycle"),
                            previous.get("source_index"), previous.get("source_id"),
                            previous.get("waiting_reason"))
            activity["started_at_ms"] = (previous.get("started_at_ms", observed)
                                         if activity_key == previous_key else observed)
            if rate_count is not None and waiting_reason is None:
                count = max(0, int(rate_count))
                sample = self._rate_sample
                if sample is not None and sample[0] == activity_key:
                    elapsed = observed - sample[1]
                    delta = count - sample[2]
                    if elapsed > 0 and delta > 0:
                        activity["rate_per_second"] = delta * 1000.0 / elapsed
                        activity["rate_at_ms"] = observed
                    if delta == 0 and elapsed >= 0:
                        activity["rate_per_second"] = previous.get("rate_per_second")
                        activity["rate_at_ms"] = previous.get("rate_at_ms")
                    if delta != 0 or elapsed < 0:
                        self._rate_sample = (activity_key, observed, count)
                else:
                    self._rate_sample = (activity_key, observed, count)
            else:
                self._rate_sample = None
            for key, value in (("run_confirmed", run_confirmed), ("processed", processed),
                               ("current_task", current_task), ("batch_total", batch_total),
                               ("pending", pending), ("failed", failed), ("succeeded", succeeded),
                               ("blocked", blocked), ("retrying", retrying)):
                if value is not None:
                    activity[key] = max(0, int(value))
            if current_task is not None and int(current_task) > 0:
                activity["task_started_at_ms"] = (
                    previous.get("task_started_at_ms", observed)
                    if previous.get("current_task") == int(current_task) else observed
                )
            if (classification_progress is not None and self._data.get("mode") == "build"
                    and phase == "semantic" and detail == "classifying_images"):
                activity["classification_progress"] = dict(classification_progress)
            if confirmed_incomplete is not None:
                activity["confirmed_incomplete"] = bool(confirmed_incomplete)
            if work_state is not None:
                activity["work_state"] = str(work_state)
            if metric is not None:
                activity["metric"] = str(metric)
            if candidates is not None:
                activity["candidates"] = max(0, int(candidates))
            if excluded is not None:
                activity["excluded"] = max(0, int(excluded))
            if source_index is not None:
                activity["source_index"] = max(1, int(source_index))
            if source_total is not None:
                activity["source_total"] = max(1, int(source_total))
            if source_id is not None:
                activity["source_id"] = int(source_id)
            if cycle is not None:
                activity["cycle"] = str(cycle)
            self._data["activity"] = activity
            progressed = any(previous.get(key) != activity.get(key) for key in (
                "phase", "detail", "completed", "total", "source_index", "source_id", "cycle",
                "processed", "run_confirmed"
            ))
            if mark_progress and progressed:
                self._data["progress_updated_at_ms"] = observed
            if self._now_ms is not None:
                self._data["updated_at_ms"] = observed

    def set_current_operation(self, operation: str | None) -> None:
        """Publish only the active bounded operation; never a file or asset identity."""
        allowed = {
            "reading_candidate_page", "checking_image_format", "checking_video_poster",
            "checking_alternate_location", "registering_candidates", "marking_source_built",
            "counting_backlog", "resolving_source", "hashing_source", "decoding_image",
            "loading_model", "detecting_faces", "aligning_face", "recognizing_face",
            "building_result", "submitting_result",
        }
        if operation is not None and operation not in allowed:
            raise ValueError("unknown refresh operation")
        with self._lock:
            activity = self._data.get("activity")
            if not isinstance(activity, dict):
                return
            if operation is None:
                activity.pop("current_operation", None)
                activity.pop("operation_started_at_ms", None)
            else:
                activity["current_operation"] = operation
                activity["operation_started_at_ms"] = (int(self._now_ms()) if self._now_ms is not None
                                                       else int(time.time_ns() // 1_000_000))

    def reset_activity_rate(self) -> None:
        """Discard throughput across pause/resume without changing actual progress time."""
        with self._lock:
            self._rate_sample = None
            activity = self._data.get("activity")
            if isinstance(activity, dict):
                activity.pop("rate_per_second", None)
                activity.pop("rate_at_ms", None)

    def add_counters(self, **values: int) -> None:
        with self._lock:
            counters = self._data["counters"]
            for key, value in values.items():
                counters[key] = int(counters.get(key, 0)) + int(value)
            self._touch(self._data)

    def set_stage(self, name: str, payload: Mapping[str, Any]) -> None:
        with self._lock:
            self._data["stages"][str(name)] = dict(payload)
            self._touch(self._data)
        self.log_stage(name, payload.get("state", "UNKNOWN"), payload.get("code") or payload.get("reason"),
                       counts=payload)

    def set_failed_stages(self, names: Sequence[str]) -> None:
        """The stages (and stage-scoped reasons) that kept this run from being COMPLETE."""
        with self._lock:
            self._data["failed_stages"] = [str(name) for name in names]
            self._touch(self._data)

    def add_source(self, payload: Mapping[str, Any]) -> None:
        with self._lock:
            self._data["sources"].append(dict(payload))
            self._touch(self._data)

    def note_error(self, *, stage: str, code: str, message: str, source_id: int | None = None) -> None:
        entry: dict[str, Any] = {"stage": str(stage), "code": str(code), "message": str(message)}
        if source_id is not None:
            entry["source_id"] = int(source_id)
        with self._lock:
            self._data["errors"].append(entry)
            self._touch(self._data)
        if self._build_root is not None and self._logged_errors < 12:
            self._logged_errors += 1
            self.log_stage(stage, "ERROR", code)

    def mark_search_ready(self, *, basis: str, elapsed_ms: int) -> None:
        with self._lock:
            self._data["search_ready"] = True
            self._data["search_ready_basis"] = str(basis)
            self._data["counters"]["search_ready_ms"] = int(elapsed_ms)
            self._data["state"] = "SEARCH_READY"
            self._touch(self._data)

    def note_search_gate(self, *, basis: str) -> None:
        """Record *why* the run is not search ready, without claiming readiness (P4-02Y-I).

        ``search_ready_basis`` is the honest half of the two-part answer: a build that stopped
        with a durable backlog left reports ``semantic-backlog`` here and keeps
        ``search_ready = false``, so the caller can word it as "not finished yet" instead of
        mistaking it for the same thing as a broken scan.
        """
        with self._lock:
            self._data["search_ready_basis"] = str(basis)
            self._touch(self._data)

    def finish(self, *, state: str, elapsed_ms: int) -> None:
        if state not in ("COMPLETE", "PARTIAL_FAILED", "FAILED"):
            raise ValueError(f"a refresh may only finish as COMPLETE/PARTIAL_FAILED/FAILED, not {state!r}")
        with self._lock:
            self._data["state"] = state
            self._data["counters"]["complete_ms"] = int(elapsed_ms)
            if self._now_ms is not None:
                self._data["finished_at_ms"] = int(self._now_ms())
            self._data["updated_at_ms"] = int(self._data["finished_at_ms"] or self._data["updated_at_ms"])
        self.log_stage("build", state)


def idle_status(*, batch_size: int) -> dict[str, Any]:
    """The answer ``GET /api/v1/library/refresh`` gives before any refresh of this process."""
    return {
        "refresh_id": None,
        "state": "IDLE",
        "mode": None,
        "search_ready": False,
        "search_ready_basis": None,
        "source_ids": None,
        "batch_size": int(batch_size),
        "started_at_ms": None,
        "updated_at_ms": None,
        "progress_updated_at_ms": None,
        "finished_at_ms": None,
        "activity": None,
        "stages": {},
        "failed_stages": [],
        "sources": [],
        "counters": empty_counters(),
        "errors": [],
    }


__all__ = [
    "REFRESH_STATES",
    "STAGE_FAILED",
    "STAGE_OK",
    "STAGE_SKIPPED",
    "STAGE_SKIPPED_NO_TARGETS",
    "RefreshStatus",
    "empty_counters",
    "idle_status",
]
