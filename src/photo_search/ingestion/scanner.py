"""Streaming production scan: enumerate, wait for stability, hash, reconcile once.

P1-02 turns the P1-01 minimal deterministic loop into a scanner that can run a real
library:

* :func:`iter_observations` streams the directory tree, so the file list never has to fit
  in memory (one directory's entries at a time plus the depth-first stack);
* the content pass reads the positions of this execution back from the catalog in bounded
  chunks instead of from an in-memory list;
* a position is only committed once its ``size``/``mtime_ns`` have been quiet for a
  configurable window, and the full SHA-256 has to survive a stat before and after it;
* negative facts (``MISSING`` and ``last_successful_scan``) are still written only by the
  single final success transaction of a complete scan.

The frozen ADR-0002 semantics are untouched: content identity, ``(source_id, path_key)``
uniqueness, lease/submission qualification and "only a complete successful scan may
conclude that something is missing". File I/O never happens inside a SQLite write
transaction and the user's originals are only ever read.
"""

from __future__ import annotations

import hashlib
import heapq
import os
import sqlite3
import stat
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from photo_search.catalog import store
from photo_search.catalog.errors import (
    ACCESS_DENIED,
    DISK_SPACE_INSUFFICIENT,
    FILE_READ_ERROR,
    INPUT_UNSTABLE,
    INVALID_SCAN_MODE,
    JOB_NOT_FOUND,
    LEASE_CONFLICT,
    PATH_KEY_COLLISION,
    PROCESSOR_MISMATCH,
    RETRY_EXHAUSTED,
    SOURCE_NOT_FOUND,
    SOURCE_OFFLINE,
    STALE_INPUT_REVISION,
    STALE_LEASE,
    CatalogError,
)
from photo_search.catalog.image_policy import is_image_path
from photo_search.catalog.paths import path_key
from photo_search.catalog.video import is_supported_video_path
from photo_search.jobs import queue as jobs

HASH_CHUNK_BYTES = 1024 * 1024
MIN_SCAN_HEADROOM_BYTES = 64 * 1024 * 1024
#: Inline re-observations allowed for one file before the scan request is re-queued.
UNSTABLE_FILE_ATTEMPTS = 3

#: P1-02 stability window: a file is only bound once ``size``/``mtime_ns`` have been
#: unchanged for this long. 1500 ms is the shipped default (P1-02 report §3).
DEFAULT_STABILITY_WINDOW_MS = 1_500
#: Upper bound on the time one execution spends waiting for one file (or for the whole
#: enumeration to settle) before the scan request is re-queued instead.
DEFAULT_STABILITY_WAIT_LIMIT_MS = 30_000
#: Positions are read back for content confirmation in bounded chunks, not as one list.
LOCATION_CHUNK_SIZE = 256

#: P4-02Y §3: the scan modes. ``full`` is the frozen complete-verification scan (every seen
#: position is hashed again); ``fast`` is the daily refresh: it re-enumerates every position
#: but only re-hashes the ones whose previously *confirmed* binding cannot be reused.
SCAN_MODE_FULL = "full"
SCAN_MODE_FAST = "fast"
SCAN_MODES = (SCAN_MODE_FULL, SCAN_MODE_FAST)

#: P4-02Y §10: how many observations one enumeration write transaction commits. Only these
#: two values were measured; 128 is the shipped default because its single write transaction
#: is shorter (the write lock is what a concurrent reader contends with).
OBSERVATION_BATCH_CHOICES = (128, 256)
DEFAULT_OBSERVATION_BATCH = 128

#: Upper bound of one refresh's in-memory delta sets. A library-scale change set is allowed
#: to overflow: the count stays exact, the affected ids fall back to the existing full
#: selectors, and correctness never depends on the set fitting in memory (P4-02Y §4).
DELTA_LIMIT = 50_000
#: Progress split of the two passes; the values only have to be monotone and bounded.
ENUMERATION_PROGRESS_CEILING = 0.45
ENUMERATION_PROGRESS_SCALE_FILES = 2_000
PROCESSING_PROGRESS_CEILING = 0.99
PROGRESS_EPSILON = 0.001

#: ADR-0002 §6.5: these mean "this execution may no longer write anything". The scan and
#: job state must be left exactly as the current execution owner has it; a late submit
#: never overwrites the newer execution's results or its state.
SUBMISSION_ERROR_CODES = frozenset(
    {
        JOB_NOT_FOUND,
        LEASE_CONFLICT,
        STALE_LEASE,
        STALE_INPUT_REVISION,
        PROCESSOR_MISMATCH,
    }
)
FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

#: Indirection so tests can inject a failing directory enumerator without patching the
#: process-wide ``os`` module.
_scandir = os.scandir


class ScanInterrupted(Exception):
    """The execution stopped early: no negative fact, no SUCCEEDED, lease left in place.

    Raised by the fault-injection hook (``interrupt_after``), by an injected
    ``cancel_check`` and when the process receives ``KeyboardInterrupt`` mid-scan. The
    persistent state stays exactly as the stopped execution left it, so the same logical
    ``scan_run`` can be recovered later under a new lease (ADR-0002 §5.3).
    """


@dataclass(frozen=True)
class StabilityPolicy:
    """How long one execution waits for ``size``/``mtime_ns`` to settle (P1-02 §2)."""

    window_ms: int = DEFAULT_STABILITY_WINDOW_MS
    wait_limit_ms: int = DEFAULT_STABILITY_WAIT_LIMIT_MS

    def __post_init__(self) -> None:
        if self.window_ms < 0:
            raise ValueError("stability window must not be negative")
        if self.wait_limit_ms < 0:
            raise ValueError("stability wait limit must not be negative")


@dataclass
class _Execution:
    """The live execution identity: token, revision, processor and current lease."""

    job: jobs.Job

    def maybe_extend(
        self,
        connection: Any,
        *,
        worker: str,
        lease_seconds: int,
        now_ms: int,
    ) -> None:
        """Renew the lease once less than half of it remains (time-based, not file-based)."""
        if self.job.lease_expires_at is None:
            return
        half_lease_ms = (int(lease_seconds) * 1000) // 2
        if now_ms + half_lease_ms >= self.job.lease_expires_at:
            self.job = jobs.heartbeat(
                connection,
                job_id=self.job.job_id,
                lease_token=self.job.lease_token or "",
                worker_id=worker,
                now_ms=now_ms,
                lease_seconds=lease_seconds,
            )

    def require(self, connection: Any, *, now_ms: int) -> None:
        _require_submission(connection, self.job, now_ms=now_ms)


@dataclass(frozen=True)
class FileObservation:
    relative_path: str
    absolute_path: Path
    size: int
    mtime_ns: int
    path_key: str
    created_ns: int | None = None


@dataclass(frozen=True)
class _ContentBinding:
    """One confirmed content binding, as the fast refresh has to report it."""

    asset_id: int | None
    #: ``True`` when this hash created a new asset row (the content is new to the library).
    created: bool
    byte_size: int


def _batched(
    iterator: Iterator[FileObservation], size: int
) -> Iterator[list[FileObservation]]:
    """Group a stream into bounded batches without materialising the whole listing."""
    batch_size = max(int(size), 1)
    batch: list[FileObservation] = []
    for item in iterator:
        batch.append(item)
        if len(batch) >= batch_size:
            yield batch
            batch = []
    if batch:
        yield batch


@dataclass(frozen=True)
class ScanOutcome:
    scan_id: int
    source_id: int
    job_id: int
    state: str
    files_seen: int
    locations_missing: int
    locations_pending_content: int
    unstable_retries: int
    counts: dict[str, Any]
    reused_scan_request: bool
    enumerated: int
    stability_waits: int
    stability_wait_ms: int
    prepare_ms: int
    enumeration_ms: int
    processing_ms: int
    #: P4-02Y: the mode this execution ran in and the fast-refresh accounting. A ``full``
    #: scan reports the same keys with ``unchanged_reused = 0`` so one consumer can read
    #: either mode without a second shape.
    mode: str = SCAN_MODE_FULL
    unchanged_reused: int = 0
    hash_targets: int = 0
    hash_bytes: int = 0
    content_confirmed: int = 0
    new_assets: int = 0
    rebound_assets: int = 0
    locations_added: int = 0
    content_delta_count: int = 0
    location_delta_count: int = 0
    delta_overflow: bool = False
    content_delta: tuple[int, ...] = ()
    location_delta: tuple[int, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "scan_id": self.scan_id,
            "source_id": self.source_id,
            "job_id": self.job_id,
            "state": self.state,
            "files_seen": self.files_seen,
            "locations_missing": self.locations_missing,
            "locations_pending_content": self.locations_pending_content,
            "unstable_retries": self.unstable_retries,
            "counts": self.counts,
            "reused_scan_request": self.reused_scan_request,
            "enumerated": self.enumerated,
            "stability_waits": self.stability_waits,
            "stability_wait_ms": self.stability_wait_ms,
            "prepare_ms": self.prepare_ms,
            "enumeration_ms": self.enumeration_ms,
            "processing_ms": self.processing_ms,
            "mode": self.mode,
            "unchanged_reused": self.unchanged_reused,
            "hash_targets": self.hash_targets,
            "hash_bytes": self.hash_bytes,
            "content_confirmed": self.content_confirmed,
            "new_assets": self.new_assets,
            "rebound_assets": self.rebound_assets,
            "locations_added": self.locations_added,
            "content_delta_count": self.content_delta_count,
            "location_delta_count": self.location_delta_count,
            "delta_overflow": self.delta_overflow,
        }

    def deltas(self) -> tuple[tuple[int, ...], tuple[int, ...]]:
        """The affected-asset routing sets, for the refresh orchestrator only (P4-02Y §4).

        Deliberately *not* part of :meth:`as_dict`: the CLI and the HTTP layer report counts
        and states, never an asset-id list of the user's library.
        """
        return (tuple(self.content_delta), tuple(self.location_delta))


def _is_reparse_point(entry: os.DirEntry[str]) -> bool:
    """True for junctions, symlinks and other reparse points.

    On Windows a directory junction reports ``is_dir() == True`` and ``is_symlink() ==
    False``; only the reparse-point file attribute identifies it, and the frozen contract
    forbids following it by default.
    """
    if entry.is_symlink():
        return True
    try:
        attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        # Let the normal per-entry handling report the real access problem.
        return False
    return bool(attributes & FILE_ATTRIBUTE_REPARSE_POINT)


def _wrap_os_error(error: OSError, *, target: Path, directory: bool) -> CatalogError:
    if isinstance(error, PermissionError):
        return CatalogError(
            ACCESS_DENIED,
            f"access denied while reading {target}",
            details={"path": str(target), "directory": directory},
        )
    return CatalogError(
        FILE_READ_ERROR,
        f"cannot read {target}: {error}",
        details={"path": str(target), "directory": directory},
    )


def observe_file(relative_path: str, absolute_path: Path) -> FileObservation:
    try:
        info = os.stat(absolute_path)
    except OSError as error:
        raise _wrap_os_error(error, target=absolute_path, directory=False) from error
    created_ns = getattr(info, "st_birthtime_ns", None)
    if created_ns is None and os.name == "nt":
        created_ns = getattr(info, "st_ctime_ns", None)
    return FileObservation(
        relative_path=relative_path,
        absolute_path=absolute_path,
        size=int(info.st_size),
        mtime_ns=int(info.st_mtime_ns),
        path_key=path_key(relative_path),
        created_ns=created_ns,
    )


def _record_creation_time(connection: Any, location_id: int | None, created_ns: int | None, *, preserve_missing: bool = False) -> bool:
    """Record a changed creation observation, without rewriting identical values."""
    if location_id is None:
        return False
    if created_ns is None:
        if preserve_missing:
            return False
        cursor = connection.execute("DELETE FROM file_location_creation_times WHERE location_id=?", (location_id,))
    else:
        cursor = connection.execute(
            "INSERT INTO file_location_creation_times(location_id,created_ns) VALUES (?,?) "
            "ON CONFLICT(location_id) DO UPDATE SET created_ns=excluded.created_ns "
            "WHERE file_location_creation_times.created_ns IS NOT excluded.created_ns",
            (location_id, int(created_ns)),
        )
    return bool(cursor.rowcount)


def _ordered_entries(directory: Path, checkpoint: Callable[[], None] | None) -> Iterable[os.DirEntry[str]]:
    """Bound each non-interruptible sort while keeping the original directory order."""
    def key(entry: os.DirEntry[str]) -> tuple[str, str]:
        return entry.name.casefold(), entry.name

    runs = []
    chunk = []
    with _scandir(directory) as entries:
        for entry in entries:
            if checkpoint is not None:
                checkpoint()
            chunk.append(entry)
            if len(chunk) == 1024:
                chunk.sort(key=key)
                runs.append(chunk)
                chunk = []
    chunk.sort(key=key)
    if not runs:
        return chunk
    return heapq.merge(*runs, chunk, key=key)


def iter_observations(root: Path, *, checkpoint: Callable[[], None] | None = None) -> Iterator[FileObservation]:
    """Stream one source tree depth-first, without ever following junctions or symlinks.

    Memory stays bounded by one directory's entries plus the stack of subdirectories that
    are still to be visited; the file list of the whole library is never materialised.
    """
    stack: list[tuple[str, Path]] = [("", root)]
    while stack:
        relative_dir, absolute_dir = stack.pop()
        if checkpoint is not None:
            checkpoint()
        try:
            entries = _ordered_entries(absolute_dir, checkpoint)
        except OSError as error:
            raise _wrap_os_error(error, target=absolute_dir, directory=True) from error
        subdirectories: list[tuple[str, Path]] = []
        for entry in entries:
            if checkpoint is not None:
                checkpoint()
            try:
                relative = f"{relative_dir}\\{entry.name}" if relative_dir else entry.name
                if _is_reparse_point(entry):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    subdirectories.append((relative, Path(entry.path)))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                # Other paths are excluded before file stat/hash observation. The
                # extension policy is independent of media decoder support.
                if not (is_image_path(relative) or is_supported_video_path(relative)):
                    continue
                yield observe_file(relative, Path(entry.path))
            except CatalogError:
                raise
            except OSError as error:
                raise _wrap_os_error(error, target=Path(entry.path), directory=False) from error
        stack.extend(subdirectories)


def collect_observations(root: Path) -> list[FileObservation]:
    """Materialise the streaming walk; kept for diagnostics and small injected fixtures."""
    return list(iter_observations(root))


def check_path_key_collisions(observations: Sequence[FileObservation]) -> None:
    """Two different path spellings must never collapse into one location key."""
    seen: dict[str, str] = {}
    for observation in observations:
        existing = seen.get(observation.path_key)
        if existing is not None and existing != observation.relative_path:
            raise CatalogError(
                PATH_KEY_COLLISION,
                "two different paths in this source produce the same comparison key",
                details={
                    "path_key": observation.path_key,
                    "first_path": existing,
                    "second_path": observation.relative_path,
                },
            )
        seen[observation.path_key] = observation.relative_path


def sha256_file(path: Path, *, on_chunk: Callable[[], None] | None = None) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            while True:
                if on_chunk is not None:
                    on_chunk()
                chunk = stream.read(HASH_CHUNK_BYTES)
                if not chunk:
                    if on_chunk is not None:
                        on_chunk()
                    break
                digest.update(chunk)
    except OSError as error:
        raise _wrap_os_error(error, target=path, directory=False) from error
    return digest.hexdigest()


def require_free_space(disk_usage: Callable[[str | Path], Any], target: Path) -> int:
    usage = disk_usage(target if target.exists() else target.parent)
    free = int(getattr(usage, "free"))
    if free < MIN_SCAN_HEADROOM_BYTES:
        raise CatalogError(
            DISK_SPACE_INSUFFICIENT,
            f"catalog scan needs {MIN_SCAN_HEADROOM_BYTES} bytes free but only {free} are available",
            details={
                "required_bytes": MIN_SCAN_HEADROOM_BYTES,
                "free_bytes": free,
                "path": str(target),
            },
        )
    return free


def execute_scan(
    service: Any,
    source_id: int,
    *,
    worker_id: str | None = None,
    lease_seconds: int | None = None,
    interrupt_after: int | None = None,
    observations: Sequence[FileObservation] | None = None,
    stability: StabilityPolicy | None = None,
    cancel_check: Callable[[], bool] | None = None,
    mode: str = SCAN_MODE_FULL,
    observation_batch: int = DEFAULT_OBSERVATION_BATCH,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    pause_control: Any | None = None,
) -> ScanOutcome:
    """Run one logical scan request to a terminal state, or raise with it persisted.

    ``mode`` selects the frozen complete-verification scan (``full``, the default and the
    behaviour every existing entry keeps) or the P4-02Y fast refresh (``fast``): the same
    enumeration, the same stability guards and the same success/reconcile contract, but the
    content pass only visits the positions whose confirmed binding cannot be reused.
    """
    if mode not in SCAN_MODES:
        raise CatalogError(
            INVALID_SCAN_MODE,
            "unknown scan mode",
            details={"mode": mode, "supported": list(SCAN_MODES)},
        )
    catalog = service.catalog
    requested = service.start_scan(source_id)
    scan_id = int(requested["scan_id"])
    job_id = int(requested["job_id"])
    worker = worker_id or f"catalog-scan:{os.getpid()}"
    lease = int(lease_seconds if lease_seconds is not None else catalog.lease_seconds)
    policy = stability if stability is not None else service.stability_policy()

    with catalog.write() as connection:
        job = jobs.get_job(connection, job_id)
        if job.state == jobs.STATE_BLOCKED:
            jobs.resume_blocked(connection, job_id=job_id, now_ms=catalog.now_ms())
            store.set_scan_state(connection, scan_id=scan_id, state="QUEUED", now_ms=catalog.now_ms())

    # The claim starts exactly one execution of this logical scan. Exhaustion has to be
    # persisted inside the transaction and re-raised only after it commits, otherwise the
    # rollback would undo the terminal job/scan_run state (P1-01 C2 F1).
    prepare_started = time.perf_counter()
    exhausted: CatalogError | None = None
    with catalog.write() as connection:
        try:
            job = jobs.claim_job(
                connection,
                job_id=job_id,
                worker_id=worker,
                now_ms=catalog.now_ms(),
                lease_seconds=lease,
            )
        except CatalogError as error:
            if error.code != RETRY_EXHAUSTED:
                raise
            store.ensure_scan_failed(
                connection,
                scan_id=scan_id,
                now_ms=catalog.now_ms(),
                error_text=error.error_json,
            )
            exhausted = error
        else:
            # Coverage belongs to the current execution: a killed execution's last_seen
            # markers must not hide a deleted position from this complete re-enumeration
            # and must not leave an unbound row blocking the final success guard (P1-01 F2).
            store.reset_execution_coverage(connection, source_id=source_id, scan_id=scan_id)
            if store.get_scan_row(connection, scan_id)["state"] != "RUNNING":
                store.set_scan_state(
                    connection, scan_id=scan_id, state="RUNNING", now_ms=catalog.now_ms()
                )
    if exhausted is not None:
        raise exhausted

    run = _ScanRun(
        service,
        execution=_Execution(job),
        scan_id=scan_id,
        source_id=source_id,
        worker=worker,
        lease=lease,
        policy=policy,
        interrupt_after=interrupt_after,
        cancel_check=cancel_check,
        mode=mode,
        observation_batch=max(int(observation_batch), 1),
        progress_callback=progress_callback,
        pause_control=pause_control,
    )
    run.prepare_ms = _elapsed_ms(prepare_started)

    source = catalog.read_one(
        "SELECT source_id, root_path, status FROM source_roots WHERE source_id = ?", (source_id,)
    )
    if source is None:
        raise CatalogError(
            SOURCE_NOT_FOUND, f"source {source_id} does not exist", details={"source_id": source_id}
        )
    root = Path(str(source["root_path"]))

    if not root.is_dir():
        raise _block(
            catalog,
            job=run.execution.job,
            scan_id=scan_id,
            source_id=source_id,
            error=CatalogError(
                SOURCE_OFFLINE,
                f"source root is not reachable: {root}",
                details={"source_id": source_id, "root_path": str(root)},
            ),
            source_status="OFFLINE",
        )

    try:
        require_free_space(service.disk_usage, service.data_root)
        enumeration_started = time.perf_counter()
        run.enumerate(root=root, observations=observations)
        run.enumeration_ms = _elapsed_ms(enumeration_started)
        run.soak()
        processing_started = time.perf_counter()
        run.process(
            root=root,
            total=run.content_targets(),
        )
        run.processing_ms = _elapsed_ms(processing_started)
        require_free_space(service.disk_usage, service.data_root)
    except KeyboardInterrupt as error:
        raise ScanInterrupted(f"scan {scan_id} was interrupted by the user") from error
    except CatalogError as error:
        if is_scan_begin_busy(error):
            retry = _requeue(
                catalog,
                job=run.execution.job,
                scan_id=scan_id,
                source_id=source_id,
                backoff_ms=service.retry_backoff_ms,
                error=error,
            )
            raise retry from error
        classified = run.classify(error)
        if classified is error:
            raise
        raise classified from error

    run._check_cancel()
    try:
        with catalog.write() as connection:
            now_ms = catalog.now_ms()
            run.execution.require(connection, now_ms=now_ms)
            pending = store.count_unbound_locations(connection, source_id=source_id, scan_id=scan_id)
            if pending:
                # Defensive invariant: a scan may only succeed once every position it saw has a
                # confirmed content identity (ADR-0002 §5.2).
                raise CatalogError(
                    INPUT_UNSTABLE,
                    "scan cannot succeed while a seen position still needs content confirmation",
                    details={"source_id": source_id, "scan_id": scan_id, "pending_content": pending},
                )
            from photo_search.retention import scan_missing_counts

            retention_baseline, retention_newly_missing = scan_missing_counts(
                connection, source_id=source_id, scan_id=scan_id
            )
            state = connection.execute("SELECT offset_minutes,complete FROM effective_time_backfill WHERE singleton=1").fetchone()
            if state is not None:
                # Capture only this reconciliation's affected identities before
                # availability is changed; old missing history is not reprocessed.
                connection.execute("CREATE TEMP TABLE IF NOT EXISTS effective_time_scan_affected "
                                   "(asset_id INTEGER PRIMARY KEY) WITHOUT ROWID")
                connection.execute("DELETE FROM effective_time_scan_affected")
                connection.execute(
                    "INSERT OR IGNORE INTO effective_time_scan_affected "
                    "SELECT asset_id FROM file_locations WHERE source_id=? AND availability<>'MISSING' "
                    "AND (last_seen_scan_id IS NULL OR last_seen_scan_id<>?) AND asset_id IS NOT NULL",
                    (source_id, scan_id),
                )
                connection.execute(
                    "INSERT OR IGNORE INTO effective_time_scan_affected "
                    "SELECT p.asset_id FROM effective_time_pending_locations p JOIN file_locations l "
                    "ON l.location_id=p.location_id WHERE l.source_id=? AND (l.availability='MISSING' "
                    "OR l.last_seen_scan_id IS NULL OR l.last_seen_scan_id<>?)",
                    (source_id, scan_id),
                )
            reconciled = store.reconcile_missing_detail(
                connection, source_id=source_id, scan_id=scan_id, sample_limit=DELTA_LIMIT
            )
            missing = int(reconciled["count"])
            run.note_missing(reconciled["asset_ids"], truncated=bool(reconciled["truncated"]))
            availability_changed = bool(reconciled["truncated"])
            if not availability_changed:
                from photo_search.catalog.video import media_location_sql
                media_filter = media_location_sql("media_location")
                missing_ids = list(set(reconciled["asset_ids"]))
                for offset in range(0, len(missing_ids), 400):
                    batch = missing_ids[offset:offset + 400]
                    marks = ",".join("?" for _ in batch)
                    if connection.execute(
                        f"SELECT 1 FROM assets a WHERE a.asset_id IN ({marks}) AND NOT EXISTS "
                        "(SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id AND l.availability='PRESENT') "
                        "AND EXISTS (SELECT 1 FROM file_locations media_location WHERE media_location.asset_id=a.asset_id "
                        f"AND {media_filter}) LIMIT 1", batch,
                    ).fetchone():
                        availability_changed = True
                        break
            any_changed = False
            if state is not None:
                # Only a completed scan may conclude that positions are gone. Recompute
                # their assets in bounded query batches within that same transaction.
                from photo_search.taken_time.effective_catalog import calculate_batch, store_batch
                if connection.execute("SELECT 1 FROM effective_time_scan_affected LIMIT 1").fetchone():
                    last_id = 0
                    while True:
                        ids = [int(row[0]) for row in connection.execute(
                            "SELECT asset_id FROM effective_time_scan_affected WHERE asset_id>? "
                            "ORDER BY asset_id LIMIT 400", (last_id,))]
                        if not ids:
                            break
                        marks = ",".join("?" for _ in ids)
                        connection.execute(
                            "DELETE FROM effective_time_pending_locations WHERE location_id IN "
                            "(SELECT p.location_id FROM effective_time_pending_locations p "
                            "JOIN file_locations l ON l.location_id=p.location_id "
                            f"WHERE l.source_id=? AND l.availability='MISSING' AND p.asset_id IN ({marks}))",
                            (source_id, *ids),
                        )
                        any_changed |= bool(store_batch(connection, calculate_batch(connection, ids, offset_minutes=int(state[0]))))
                        last_id = ids[-1]
                    if any_changed and state[1]:
                        from photo_search.source_statistics import invalidate_for_business_operation
                        invalidate_for_business_operation(connection)
                connection.execute("DELETE FROM effective_time_scan_affected")
            if availability_changed or (any_changed and state is not None and state[1]):
                from photo_search.places.revision import bump_filter_revision
                bump_filter_revision(connection, cause="ASSET_AVAILABILITY_CHANGED" if availability_changed else "EFFECTIVE_TIME_CHANGED",
                                     now_ms=now_ms, all_assets=True)
            store.set_scan_state(connection, scan_id=scan_id, state="SUCCEEDED", now_ms=now_ms)
            store.set_last_successful_scan(
                connection, source_id=source_id, scan_id=scan_id, status="ONLINE"
            )
            from photo_search.retention import record_successful_source_scan

            record_successful_source_scan(
                connection,
                source_id=source_id,
                scan_id=scan_id,
                now_ms=now_ms,
                baseline_present_assets=retention_baseline,
                newly_missing_assets=retention_newly_missing,
            )
            jobs.finish(
                connection,
                job_id=job_id,
                lease_token=run.execution.job.lease_token or "",
                state=jobs.STATE_SUCCEEDED,
                input_revision=run.execution.job.input_revision,
                processor_id=run.execution.job.processor_id,
                now_ms=now_ms,
                progress=1.0,
            )
    except CatalogError as error:
        if is_scan_begin_busy(error):
            retry = _requeue(
                catalog,
                job=run.execution.job,
                scan_id=scan_id,
                source_id=source_id,
                backoff_ms=service.retry_backoff_ms,
                error=error,
            )
            raise retry from error
        raise
    return ScanOutcome(
        scan_id=scan_id,
        source_id=source_id,
        job_id=job_id,
        state="SUCCEEDED",
        # ``files_seen`` stays "how many positions this execution saw": in a fast refresh the
        # content pass only visits the hash targets, so ``content_confirmed`` carries the
        # number of positions that really were hashed again.
        files_seen=run.enumerated,
        locations_missing=missing,
        locations_pending_content=0,
        unstable_retries=run.unstable_retries,
        counts=service.counts(source_id=source_id),
        reused_scan_request=bool(requested["reused"]),
        enumerated=run.enumerated,
        stability_waits=run.stability_waits,
        stability_wait_ms=run.stability_wait_ms,
        prepare_ms=run.prepare_ms,
        enumeration_ms=run.enumeration_ms,
        processing_ms=run.processing_ms,
        mode=run.mode,
        unchanged_reused=run.unchanged_reused,
        hash_targets=run.hash_targets,
        hash_bytes=run.hash_bytes,
        content_confirmed=run.processed,
        new_assets=run.new_assets,
        rebound_assets=run.rebound_assets,
        locations_added=run.locations_added,
        content_delta_count=run.content_count,
        location_delta_count=run.location_count,
        delta_overflow=run.delta_overflow,
        content_delta=tuple(sorted(run.content_delta)),
        location_delta=tuple(sorted(run.location_delta)),
    )


class _ScanRun:
    """Mutable state of one execution: credential, progress, waits and timing."""

    def __init__(
        self,
        service: Any,
        *,
        execution: _Execution,
        scan_id: int,
        source_id: int,
        worker: str,
        lease: int,
        policy: StabilityPolicy,
        interrupt_after: int | None,
        cancel_check: Callable[[], bool] | None,
        mode: str = SCAN_MODE_FULL,
        observation_batch: int = DEFAULT_OBSERVATION_BATCH,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
        pause_control: Any | None = None,
    ) -> None:
        self.service = service
        self.catalog = service.catalog
        self.execution = execution
        self.scan_id = scan_id
        self.source_id = source_id
        self.worker = worker
        self.lease = lease
        self.policy = policy
        self.interrupt_after = interrupt_after
        self.cancel_check = cancel_check
        self.pause_control = pause_control
        self.mode = str(mode)
        self.fast = self.mode == SCAN_MODE_FAST
        self.observation_batch = max(int(observation_batch), 1)
        self.progress_callback = progress_callback
        self.enumerated = 0
        self.processed = 0
        self.unchanged_reused = 0
        self.hash_targets = 0
        self.hash_bytes = 0
        self.new_assets = 0
        self.rebound_assets = 0
        self.locations_added = 0
        #: P4-02Y §4: the routing deltas. The counts stay exact; the sets are bounded and an
        #: overflow is reported so the consumers fall back to their full selectors.
        self.content_delta: set[int] = set()
        self.location_delta: set[int] = set()
        self.content_count = 0
        self.location_count = 0
        self.delta_overflow = False
        #: ``MISSING`` -> ``PRESENT`` recoveries the enumeration saw; they must be re-hashed
        #: even though their previous binding survived (P4-02Y §2).
        self.restored_location_ids: set[int] = set()
        self.restored_overflow = False
        self.unstable_retries = 0
        self.stability_waits = 0
        self.stability_wait_ms = 0
        self.progress_written = 0.0
        self.newest_recent_mtime_ms: int | None = None
        self.prepare_ms = 0
        self.enumeration_ms = 0
        self.processing_ms = 0

    # ------------------------------------------------------------- time and progress
    def wall_now_ms(self) -> int:
        reader = getattr(self.service, "wall_clock_ms", None)
        return int(reader()) if reader is not None else time.time_ns() // 1_000_000

    def sleep(self, milliseconds: int) -> None:
        if milliseconds <= 0:
            return
        sleeper = getattr(self.service, "stability_sleep", None)
        if self.pause_control is None:
            if sleeper is None:
                time.sleep(milliseconds / 1000.0)
            else:
                sleeper(milliseconds)
            return
        remaining = milliseconds
        while remaining > 0:
            self._check_cancel()
            amount = min(remaining, 100)
            if sleeper is None:
                time.sleep(amount / 1000.0)
            else:
                sleeper(amount)
            remaining -= amount
        self._check_cancel()

    def _check_cancel(self) -> None:
        if self.pause_control is not None:
            def renew_and_validate() -> None:
                with self.catalog.write() as connection:
                    now_ms = self.catalog.now_ms()
                    self.execution.maybe_extend(
                        connection, worker=self.worker, lease_seconds=self.lease, now_ms=now_ms
                    )
                    self.execution.require(connection, now_ms=now_ms)

            self.pause_control.checkpoint(
                lease_check=renew_and_validate, interval=max(0.01, self.lease / 4)
            )
        if self.cancel_check is not None and self.cancel_check():
            raise ScanInterrupted(
                f"scan {self.scan_id} was cancelled after {self.processed} confirmed files"
            )

    def _notify_progress(
        self, detail: str, *, completed: int | None, total: int | None
    ) -> None:
        if self.progress_callback is None:
            return
        try:
            self.progress_callback(
                {
                    "source_id": int(self.source_id),
                    "detail": str(detail),
                    "completed": None if completed is None else int(completed),
                    "total": None if total is None else int(total),
                }
            )
        except Exception:
            # Display progress must never alter the scan's durable semantics.
            pass

    def _write_progress(
        self, connection: Any, value: float, now_ms: int, *, force: bool = False
    ) -> None:
        """Store monotone progress inside an already submission-qualified transaction."""
        value = min(max(float(value), 0.0), 1.0)
        # The first update always lands so even a tiny scan is observable; later updates are
        # throttled so a large library does not write one row per file just for progress.
        if (
            not force
            and self.progress_written > 0.0
            and value - self.progress_written < PROGRESS_EPSILON
        ):
            return
        self.progress_written = jobs.set_progress(
            connection,
            job_id=self.execution.job.job_id,
            lease_token=self.execution.job.lease_token or "",
            now_ms=now_ms,
            progress=value,
        )

    # ------------------------------------------------------------------ enumeration
    def enumerate(self, *, root: Path, observations: Sequence[FileObservation] | None) -> None:
        """Stream the source tree and commit one positive observation per file."""
        if observations is not None:
            # Injected listings are already in memory, so the canonical collision check
            # can run before anything is written (P1-01 contract, unchanged).
            listing = list(observations)
            check_path_key_collisions(listing)
            iterator: Iterator[FileObservation] = iter(listing)
        else:
            # Both enumeration and metadata reads can run for a long time before
            # a single supported file reaches the observation batch.
            next_check = self.catalog.now_ms() + 100
            remaining = 128

            def checkpoint() -> None:
                nonlocal next_check, remaining
                remaining -= 1
                now = self.catalog.now_ms()
                if remaining > 0 and now < next_check:
                    return
                remaining = 128
                next_check = now + 100
                self._io_checkpoint()

            iterator = iter_observations(root, checkpoint=checkpoint)
        # A fast refresh commits its "nothing changed" observations in bounded batches
        # (P4-02Y §10) - the per-file write transaction is the dominant fixed cost once the
        # full SHA-256 pass is skipped. The complete-verification scan keeps the frozen
        # one-observation-per-transaction shape.
        batch_size = self.observation_batch if self.fast else 1
        for batch in _batched(iterator, batch_size):
            self._check_cancel()
            with self.catalog.write() as connection:
                now_ms = self.catalog.now_ms()
                self.execution.maybe_extend(
                    connection, worker=self.worker, lease_seconds=self.lease, now_ms=now_ms
                )
                self.execution.require(connection, now_ms=now_ms)
                from photo_search.places.revision import read_filter_revision

                revision_before = read_filter_revision(connection)
                effective_affected: set[int] = set()
                classification_affected: set[int] = set()
                for observation in batch:
                    observed = store.observe_location_detailed(
                        connection,
                        source_id=self.source_id,
                        scan_id=self.scan_id,
                        relative_path=observation.relative_path,
                        path_key=observation.path_key,
                        size=observation.size,
                        mtime_ns=observation.mtime_ns,
                        now_ms=now_ms,
                    )
                    creation_changed = _record_creation_time(connection, observed.location_id, observation.created_ns,
                                                             preserve_missing=not observed.changed and not observed.restored)
                    if creation_changed and observed.asset_id is not None and not observed.changed and not observed.restored:
                        effective_affected.add(int(observed.asset_id))
                    self._note_observation(observed)
                    if (observed.changed or observed.renamed or observed.restored) and observed.previous_asset_id is not None:
                        classification_affected.add(observed.previous_asset_id)
                if classification_affected:
                    from photo_search.refresh.classification_checkpoint import invalidate

                    invalidate(connection, self.source_id, min(classification_affected), now_ms=now_ms)
                if effective_affected:
                    from photo_search.taken_time.effective_catalog import (
                        refresh_assets_in_transaction,
                    )

                    refresh_assets_in_transaction(
                        connection, sorted(effective_affected), now_ms=now_ms,
                        already_notified=read_filter_revision(connection) != revision_before,
                    )
                self._write_progress(
                    connection,
                    _enumeration_progress(self.enumerated + len(batch)),
                    now_ms,
                )
            self.enumerated += len(batch)
            self._notify_progress(
                "listing_files", completed=self.enumerated, total=None
            )
            for observation in batch:
                recent = _recent_mtime_ms(
                    observation.mtime_ns, self.wall_now_ms(), self.policy.window_ms
                )
                if recent is not None:
                    self.newest_recent_mtime_ms = max(
                        self.newest_recent_mtime_ms or recent, recent
                    )

    def _note_observation(self, observed: store.LocationObservation) -> None:
        """Turn one enumeration result into the fast refresh's counters and deltas.

        Everything here is derived from the frozen observation semantics: a position whose
        stored ``size``/``mtime_ns`` still match a *confirmed* binding is reusable, one whose
        observation cleared the binding is not, and ``MISSING`` -> ``PRESENT`` is a
        recovery that has to be re-confirmed even when the old binding survived.
        """
        if observed.created:
            self.locations_added += 1
        if observed.restored and observed.location_id is not None:
            if len(self.restored_location_ids) >= DELTA_LIMIT:
                self.restored_overflow = True
            else:
                self.restored_location_ids.add(int(observed.location_id))
        if (
            observed.created
            or observed.changed
            or observed.renamed
            or observed.restored
        ):
            if observed.created:
                # A brand-new position has no asset yet: it reaches the location delta
                # through the content pass once its hash resolves the content identity.
                pass
            else:
                self._note_location(observed.asset_id)
        if (
            self.fast
            and not observed.created
            and not observed.changed
            and not observed.restored
            and observed.asset_id is not None
        ):
            # The reusable case: the stored ``size``/``mtime_ns`` still match a binding a
            # previous *complete* scan confirmed, so no hash happens for this position.
            self.unchanged_reused += 1

    def _note_location(self, asset_id: int | None) -> None:
        """Record one changed location fact for the location-delta consumers."""
        if asset_id is None:
            return
        self.location_count += 1
        if len(self.location_delta) >= DELTA_LIMIT:
            self.delta_overflow = True
            return
        self.location_delta.add(int(asset_id))

    def _note_content(self, asset_id: int | None) -> None:
        """Record one position whose content identity this execution confirmed."""
        if asset_id is None:
            return
        self.content_count += 1
        self._note_location(asset_id)
        if len(self.content_delta) >= DELTA_LIMIT:
            self.delta_overflow = True
            return
        self.content_delta.add(int(asset_id))

    def note_missing(self, asset_ids: Iterable[int], *, truncated: bool) -> None:
        """Record the assets the final reconciliation just marked ``MISSING``."""
        if truncated:
            self.delta_overflow = True
        for asset_id in asset_ids:
            self._note_location(int(asset_id))

    def content_targets(self) -> int:
        """How many positions this execution still intends to confirm content for."""
        if not self.fast:
            return store.count_seen_locations(
                self.catalog.connection, source_id=self.source_id, scan_id=self.scan_id
            )
        if self.restored_overflow:
            # Too many recoveries to route individually: fall back to the frozen complete
            # content pass rather than hashing an incomplete set (correctness first).
            self.unchanged_reused = 0
            return store.count_seen_locations(
                self.catalog.connection, source_id=self.source_id, scan_id=self.scan_id
            )
        unbound = store.count_unbound_locations(
            self.catalog.connection, source_id=self.source_id, scan_id=self.scan_id
        )
        return unbound + len(self.restored_location_ids)

    def soak(self) -> None:
        """Wait once for the newest still-fresh file instead of once per file.

        The enumeration already produced the first observation of every file, so a single
        bounded lead-in wait covers a whole batch that was just written and keeps the
        per-file wait rare.
        """
        self._check_cancel()
        window = self.policy.window_ms
        if window <= 0 or self.newest_recent_mtime_ms is None:
            return
        needed = self.newest_recent_mtime_ms + window - self.wall_now_ms()
        if needed <= 0:
            return
        wait = min(needed, self.policy.wait_limit_ms)
        if wait <= 0:
            return
        self.stability_waits += 1
        self.stability_wait_ms += wait
        self.sleep(wait)

    # ------------------------------------------------------------------- processing
    def process(self, *, root: Path, total: int) -> None:
        """Confirm content for every position of this execution that still needs a hash.

        A complete-verification scan visits every position it saw; a fast refresh visits the
        ones whose confirmed binding cannot be reused, which is what keeps its cost
        proportional to the change set rather than to the library (P4-02Y §3).
        """
        if self.fast and not self.restored_overflow:
            iterator = store.iter_unbound_seen_locations(
                self.catalog.connection,
                source_id=self.source_id,
                scan_id=self.scan_id,
                also_location_ids=self.restored_location_ids,
                chunk_size=LOCATION_CHUNK_SIZE,
            )
        else:
            iterator = store.iter_seen_locations(
                self.catalog.connection,
                source_id=self.source_id,
                scan_id=self.scan_id,
                chunk_size=LOCATION_CHUNK_SIZE,
            )
        self._notify_progress("hashing_files", completed=0, total=total)
        for row in iterator:
            self._check_cancel()
            if self.interrupt_after is not None and self.processed >= self.interrupt_after:
                raise ScanInterrupted(
                    f"scan {self.scan_id} interrupted after {self.processed} of {total} files"
                )
            relative = str(row["relative_path"])
            bound = self._process_file(
                row=row, relative=relative, absolute=Path(root, relative), total=total
            )
            if bound is not None:
                self.hash_targets += 1
                self.hash_bytes += int(bound.byte_size)
                if bound.asset_id is None:
                    pass
                elif bound.created:
                    self.new_assets += 1
                else:
                    self.rebound_assets += 1
                if self.fast:
                    self._note_content(bound.asset_id)
            self.processed += 1
            self._notify_progress(
                "hashing_files", completed=self.processed, total=total
            )

    def _io_checkpoint(self) -> None:
        self._check_cancel()
        expires = self.execution.job.lease_expires_at
        if expires is not None and self.catalog.now_ms() + self.lease * 500 >= expires:
            # Recheck the clock after acquiring the writer. A stale owner cannot revive.
            with self.catalog.write() as connection:
                self.execution.maybe_extend(
                    connection, worker=self.worker, lease_seconds=self.lease,
                    now_ms=self.catalog.now_ms(),
                )

    def _process_file(
        self, *, row: Any, relative: str, absolute: Path, total: int
    ) -> _ContentBinding | None:
        """Commit one file's positive facts, or re-queue the scan when it stays unstable."""
        current = FileObservation(
            relative_path=relative,
            absolute_path=absolute,
            size=int(row["size"]),
            mtime_ns=int(row["mtime_ns"]),
            path_key=str(row["path_key"]),
        )
        attempts = 0
        while True:
            current = self._await_stability(relative, absolute, current)
            with self.catalog.write() as connection:
                now_ms = self.catalog.now_ms()
                self.execution.maybe_extend(
                    connection, worker=self.worker, lease_seconds=self.lease, now_ms=now_ms
                )
                self.execution.require(connection, now_ms=now_ms)
                observed = store.observe_location_detailed(
                    connection,
                    source_id=self.source_id,
                    scan_id=self.scan_id,
                    relative_path=current.relative_path,
                    path_key=current.path_key,
                    size=current.size,
                    mtime_ns=current.mtime_ns,
                    now_ms=now_ms,
                )
                location_id = observed.location_id
                if (observed.changed or observed.renamed or observed.restored) and observed.previous_asset_id is not None:
                    from photo_search.refresh.classification_checkpoint import invalidate

                    invalidate(connection, self.source_id, observed.previous_asset_id, now_ms=now_ms)
                self._write_progress(
                    connection, _processing_progress(self.processed, total), now_ms
                )
            digest = sha256_file(current.absolute_path, on_chunk=self._io_checkpoint)
            confirmed = observe_file(current.relative_path, current.absolute_path)
            if confirmed.size != current.size or confirmed.mtime_ns != current.mtime_ns:
                attempts += 1
                if attempts >= UNSTABLE_FILE_ATTEMPTS:
                    raise _requeue(
                        self.catalog,
                        job=self.execution.job,
                        scan_id=self.scan_id,
                        source_id=self.source_id,
                        backoff_ms=self.service.retry_backoff_ms,
                        error=_unstable_error(current, confirmed),
                    )
                self.unstable_retries += 1
                current = confirmed
                continue
            with self.catalog.write() as connection:
                now_ms = self.catalog.now_ms()
                self.execution.maybe_extend(
                    connection, worker=self.worker, lease_seconds=self.lease, now_ms=now_ms
                )
                self.execution.require(connection, now_ms=now_ms)
                from photo_search.places.revision import read_filter_revision

                revision_before = read_filter_revision(connection)
                existing = connection.execute(
                    "SELECT asset_id FROM assets WHERE sha256 = ?", (digest,)
                ).fetchone()
                pending = connection.execute(
                    "SELECT asset_id FROM effective_time_pending_locations WHERE location_id=?",
                    (location_id,),
                ).fetchone()
                bound = store.bind_location_content(
                    connection,
                    location_id=location_id,
                    observed_size=current.size,
                    observed_mtime_ns=current.mtime_ns,
                    sha256=digest,
                    byte_size=current.size,
                    now_ms=now_ms,
                )
                if bound:
                    _record_creation_time(connection, location_id, confirmed.created_ns, preserve_missing=pending is None)
                    connection.execute(
                        "DELETE FROM effective_time_pending_locations WHERE location_id=?", (location_id,)
                    )
                    asset_row = connection.execute(
                        "SELECT asset_id FROM assets WHERE sha256 = ?", (digest,)
                    ).fetchone()
                    if asset_row is not None:
                        from photo_search.taken_time.effective_catalog import (
                            refresh_assets_in_transaction,
                        )

                        refresh_assets_in_transaction(
                            connection,
                            [int(asset_row["asset_id"])] + ([] if pending is None else [int(pending[0])]),
                            now_ms=now_ms,
                            already_notified=read_filter_revision(connection) != revision_before,
                        )
                    return _ContentBinding(
                        asset_id=None if asset_row is None else int(asset_row["asset_id"]),
                        created=existing is None,
                        byte_size=int(current.size),
                    )
            attempts += 1
            if attempts >= UNSTABLE_FILE_ATTEMPTS:
                raise _requeue(
                    self.catalog,
                    job=self.execution.job,
                    scan_id=self.scan_id,
                    source_id=self.source_id,
                    backoff_ms=self.service.retry_backoff_ms,
                    error=CatalogError(
                        INPUT_UNSTABLE,
                        "the position changed before its confirmed content could be bound",
                        details={"relative_path": relative},
                    ),
                )
            self.unstable_retries += 1
            current = observe_file(current.relative_path, current.absolute_path)

    def _await_stability(
        self, relative: str, absolute: Path, observation: FileObservation
    ) -> FileObservation:
        """Return the first observation that has been quiet for the whole window.

        ``mtime`` is compared against the wall clock, not against the lease clock. A file
        whose timestamp is newer than that clock (clock skew, or a camera date in the
        future) cannot be judged this way; it stays protected by the stat before and after
        the hash. A file that keeps changing past the wait budget is not committed at all:
        the scan request goes back to ``RETRY_WAIT`` (P1-02 §2).
        """
        window = self.policy.window_ms
        if window <= 0:
            return observation
        current = observation
        waited_ms = 0
        while True:
            self._check_cancel()
            age_ms = self.wall_now_ms() - (current.mtime_ns // 1_000_000)
            if age_ms < 0 or age_ms >= window:
                return current
            needed = window - age_ms
            if waited_ms + needed > self.policy.wait_limit_ms:
                raise _requeue(
                    self.catalog,
                    job=self.execution.job,
                    scan_id=self.scan_id,
                    source_id=self.source_id,
                    backoff_ms=self.service.retry_backoff_ms,
                    error=CatalogError(
                        INPUT_UNSTABLE,
                        "the file did not stay unchanged for the stability window",
                        details={
                            "relative_path": relative,
                            "size": current.size,
                            "mtime_ns": current.mtime_ns,
                            "waited_ms": waited_ms + needed,
                            "window_ms": window,
                        },
                    ),
                )
            self.stability_waits += 1
            self.stability_wait_ms += needed
            waited_ms += needed
            self.sleep(needed)
            current = observe_file(relative, absolute)

    # ------------------------------------------------------------ error classification
    def classify(self, error: CatalogError) -> CatalogError:
        """Map one execution failure onto the frozen P1-01 classification."""
        if error.code in SUBMISSION_ERROR_CODES:
            # Late/expired execution: no state change, no persistent result.
            return error
        if error.code in (INPUT_UNSTABLE, RETRY_EXHAUSTED):
            # Already persisted as a retryable re-queue or a terminal failure.
            return error
        if error.code in (PATH_KEY_COLLISION, DISK_SPACE_INSUFFICIENT):
            return _fail(
                self.catalog,
                job=self.execution.job,
                scan_id=self.scan_id,
                source_id=self.source_id,
                error=error,
            )
        if error.code in (SOURCE_OFFLINE, ACCESS_DENIED, FILE_READ_ERROR):
            status = "OFFLINE" if error.code == SOURCE_OFFLINE else "ERROR"
            return _block(
                self.catalog,
                job=self.execution.job,
                scan_id=self.scan_id,
                source_id=self.source_id,
                error=error,
                source_status=status,
            )
        return _fail(
            self.catalog,
            job=self.execution.job,
            scan_id=self.scan_id,
            source_id=self.source_id,
            error=error,
        )


def _elapsed_ms(started: float) -> int:
    return int(round((time.perf_counter() - started) * 1000))


def is_scan_begin_busy(error: CatalogError) -> bool:
    """Only a bounded SQLITE_BUSY before BEGIN is safe to requeue as contention."""
    if str(error.code) != "CATALOG_UNREADABLE" or error.details.get("phase") != "begin_immediate":
        return False
    code = error.details.get("sqlite_errorcode")
    return isinstance(code, int) and (int(code) & 0xFF) == sqlite3.SQLITE_BUSY


def _recent_mtime_ms(mtime_ns: int, now_ms: int, window_ms: int) -> int | None:
    """Return the mtime of a file that is still inside its stability window."""
    if window_ms <= 0:
        return None
    mtime_ms = int(mtime_ns) // 1_000_000
    if mtime_ms > now_ms:
        return None
    return mtime_ms if now_ms - mtime_ms < window_ms else None


def _enumeration_progress(files: int) -> float:
    """Saturating, strictly monotone enumeration progress inside its own budget."""
    return ENUMERATION_PROGRESS_CEILING * (files / (files + ENUMERATION_PROGRESS_SCALE_FILES))


def _processing_progress(processed: int, total: int) -> float:
    if total <= 0:
        return PROCESSING_PROGRESS_CEILING
    span = PROCESSING_PROGRESS_CEILING - ENUMERATION_PROGRESS_CEILING
    return ENUMERATION_PROGRESS_CEILING + span * (processed / total)


def _require_submission(connection: Any, job: jobs.Job, *, now_ms: int) -> None:
    """ADR-0002 §6.5 gate: no persistent result without a live, matching execution."""
    jobs.validate_submission(
        connection,
        job_id=job.job_id,
        lease_token=job.lease_token or "",
        now_ms=now_ms,
        input_revision=job.input_revision,
        processor_id=job.processor_id,
    )


def _unstable_error(previous: FileObservation, confirmed: FileObservation) -> CatalogError:
    return CatalogError(
        INPUT_UNSTABLE,
        "the file changed between observation and content confirmation",
        details={
            "relative_path": previous.relative_path,
            "observed_size": previous.size,
            "confirmed_size": confirmed.size,
        },
    )


def _requeue(
    catalog: Any,
    *,
    job: jobs.Job,
    scan_id: int,
    source_id: int,
    backoff_ms: int,
    error: CatalogError,
) -> CatalogError:
    """Return the scan request to RETRY_WAIT; the scan_run keeps RUNNING (ADR-0002 §3.3)."""
    terminal: CatalogError | None = None
    with catalog.write() as connection:
        now_ms = catalog.now_ms()
        from photo_search.retention import invalidate_source_retention_evidence

        invalidate_source_retention_evidence(
            connection, source_id=source_id, now_ms=now_ms
        )
        finished = jobs.finish(
            connection,
            job_id=job.job_id,
            lease_token=job.lease_token or "",
            state=jobs.STATE_RETRY_WAIT,
            input_revision=job.input_revision,
            processor_id=job.processor_id,
            now_ms=now_ms,
            error=error,
            run_after_ms=now_ms + int(backoff_ms),
        )
        if finished.state != jobs.STATE_RETRY_WAIT:
            # The retry ceiling turned this into a terminal failure; the scan_run must
            # reach the same terminal state in the same commit (ADR-0002 §3.3).
            store.ensure_scan_failed(
                connection, scan_id=scan_id, now_ms=now_ms, error_text=error.error_json
            )
            terminal = CatalogError(
                RETRY_EXHAUSTED,
                f"scan {scan_id} exhausted its retry budget after an unstable input",
                details={
                    "scan_id": scan_id,
                    "reason_code": error.code,
                    "attempts": finished.attempts,
                    "max_attempts": finished.max_attempts,
                },
            )
    return terminal if terminal is not None else error


def _block(
    catalog: Any,
    *,
    job: jobs.Job,
    scan_id: int,
    source_id: int,
    error: CatalogError,
    source_status: str,
) -> CatalogError:
    """Persist a BLOCKED scan/job pair (no negative facts, no finished_at)."""
    with catalog.write() as connection:
        now_ms = catalog.now_ms()
        from photo_search.retention import invalidate_source_retention_evidence

        invalidate_source_retention_evidence(
            connection, source_id=source_id, now_ms=now_ms
        )
        store.set_source_status(connection, source_id=source_id, status=source_status)
        store.set_scan_state(
            connection, scan_id=scan_id, state="BLOCKED", now_ms=now_ms, error_text=error.error_json
        )
        jobs.finish(
            connection,
            job_id=job.job_id,
            lease_token=job.lease_token or "",
            state=jobs.STATE_BLOCKED,
            input_revision=job.input_revision,
            processor_id=job.processor_id,
            now_ms=now_ms,
            error=error,
        )
    return error


def _fail(
    catalog: Any,
    *,
    job: jobs.Job,
    scan_id: int,
    source_id: int,
    error: CatalogError,
) -> CatalogError:
    """Persist a FAILED scan/job pair; existing identities and annotations stay untouched."""
    with catalog.write() as connection:
        now_ms = catalog.now_ms()
        from photo_search.retention import invalidate_source_retention_evidence

        invalidate_source_retention_evidence(
            connection, source_id=source_id, now_ms=now_ms
        )
        store.set_scan_state(
            connection, scan_id=scan_id, state="FAILED", now_ms=now_ms, error_text=error.error_json
        )
        jobs.finish(
            connection,
            job_id=job.job_id,
            lease_token=job.lease_token or "",
            state=jobs.STATE_FAILED,
            input_revision=job.input_revision,
            processor_id=job.processor_id,
            now_ms=now_ms,
            error=error,
        )
    return error


def scan_job_state(service: Any, *, scan_id: int) -> Mapping[str, Any]:
    """Diagnostic helper for tests/reports: the job row bound to one scan_run."""
    job_id = service.catalog.read_one(
        "SELECT job_id FROM jobs WHERE subject_type = ? AND subject_id = ?",
        (store.SCAN_SUBJECT_TYPE, str(scan_id)),
    )
    if job_id is None:
        return {}
    return jobs.get_job(service.catalog.connection, int(job_id["job_id"])).as_dict()
