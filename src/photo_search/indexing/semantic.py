"""P4-02O: the production build entry of the semantic (image-text) index.

Before this module the semantic index had a *maintenance* half only: ``drain`` confirmed
already-published embedding events and ``reexecute`` re-ran reclaimed artifacts, but nothing in
``src/`` ever turned a scanned photo into an embedding. This module is that missing half, and
it follows the shape the face/OCR/taken-time processors already use: select the assets that
need the work, enqueue one idempotent job per asset, run the scheduler with an executor that
produces the artifact, then drain the outbox so the derived rows become ``CONFIRMED``.

Four rules decide what is written here:

* **The space is the manifest's.** :func:`photo_search.workers.query_encoder.pinned_embedding_spec`
  - the very helper the API's query encoder uses - derives ``processor_id``/``space_id``/
  ``dimension`` from the pinned manifest, so an index can never be built into a space the query
  side does not encode into.
* **The device is resolved, never guessed.** The caller loads one pinned adapter; the facts it
  reports (device, provider, precision, runtime package) are recorded as the capability
  snapshot and qualification evidence, which is exactly what the search-profile activation gate
  re-reads later.
* **Incremental by content revision.** A target is selected only when the asset has no
  ``CONFIRMED`` entry whose artifact came from the asset's current ``sha256``; the job key is
  the five-field logical identity, so re-running the command is idempotent and a changed file is
  picked up as a new revision.
* **Nothing here invents a second pipeline.** Jobs, artifacts, outbox rows, generations and the
  confirmation step are the P2-03/P2-04 production path; a build is "enqueue + execute + drain".
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import stat
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from PIL import Image

from photo_search.artifacts.store import generation_id_for
from photo_search.catalog.db import Catalog
from photo_search.catalog.errors import (
    INDEX_REPAIR_REQUIRED,
    INPUT_UNSTABLE,
    PROCESSOR_MISMATCH,
    RUNTIME_CAPABILITY_UNAVAILABLE,
    RUNTIME_RESOLUTION_MISMATCH,
    SOURCE_FILE_MISSING,
    SPACE_MISMATCH,
    CatalogError,
)
from photo_search.indexing.maintenance import drain_semantic_outbox
from photo_search.jobs import queue as jobs
from photo_search.media import decode as media_decode
from photo_search.media import heif as media_heif
from photo_search.media import raw_arw, raw_cr2
from photo_search.media.cache import MediaCache
from photo_search.media.video_processing import POSTER_SPEC
from photo_search.runtime.device import CPU_PROVIDER, CUDA_PROVIDER
from photo_search.scheduler import engine as scheduler_engine
from photo_search.scheduler.contracts import RuntimeCapabilities, canonical_json
from photo_search.workers.query_encoder import pinned_embedding_spec

logger = logging.getLogger(__name__)

#: The frozen task/artifact spellings of the image-text embedding processor. They match what
#: the P2/P4 capacity tooling published, so a library built by either path shares one logical
#: key per (processor, input revision, kind, revision).
SEMANTIC_TASK_TYPE = "image_embedding"
ARTIFACT_ID_PREFIX = "image-embedding:"
ARTIFACT_REVISION = "embedding.v1"
MEDIA_TYPE = "application/json"
#: The profile this module publishes names the FTS expression builder it was built for; the
#: value is descriptive metadata (nothing validates it), unlike the two FTS constants below,
#: which the activation gate *does* compare against the supported ones.
PROFILE_ID_PREFIX = "semantic-"
PROFILE_QUERY_PARSER_VERSION = "match-expression-v1"
#: The default number of assets one build command enqueues when no bound is given.
DEFAULT_BUILD_LIMIT = 5000
#: Candidate rows are read in bounded SQL pages, including one row of lookahead.
SELECTION_PAGE_SIZE = 256
LOCATION_PROBE_PAGE_SIZE = 64
DISPATCH_PAGE_SIZE = 100

#: The location a build reads from. Only a ``PRESENT`` location is usable: encoding a
#: ``MISSING`` one would publish a vector for a file the catalog no longer has.
_PRESENT_SOURCE_SQL = (
    "SELECT l.location_id, l.relative_path, s.root_path, l.size, l.mtime_ns "
    "FROM file_locations AS l JOIN source_roots AS s ON s.source_id = l.source_id "
    "JOIN assets AS a ON a.asset_id = l.asset_id "
    "WHERE l.asset_id = ? AND a.sha256 = ? AND l.availability = 'PRESENT' {source_predicate}"
    "ORDER BY l.location_id"
)

_CURRENT_VECTOR = (
    "SELECT 1 FROM index_entries AS e JOIN artifacts AS ar ON ar.artifact_id = e.artifact_id "
    "WHERE e.asset_id = a.asset_id AND e.space_id = ? AND e.generation_id = ? "
    "AND e.state = 'CONFIRMED' AND ar.input_revision = a.sha256 "
    "AND (NOT EXISTS (SELECT 1 FROM asset_video_metadata v WHERE v.asset_id=a.asset_id "
    "AND v.input_revision=a.sha256 AND v.probe_status='READY') OR "
    f"ar.artifact_revision = 'embedding.v1:{POSTER_SPEC.processor_id}' AND "
    "(SELECT v.processor_id FROM asset_video_metadata v WHERE v.asset_id=a.asset_id "
    f"AND v.input_revision=a.sha256 AND v.probe_status='READY') = '{POSTER_SPEC.processor_id}')"
)

_RECOVERABLE_FAILURE = (
    "(j.state = 'FAILED' AND (j.last_error_code IN ('SOURCE_FILE_MISSING', 'INPUT_UNSTABLE') OR "
    "(j.last_error_code = 'RUNTIME_CAPABILITY_UNAVAILABLE' AND j.attempts < j.max_attempts "
    "AND CASE WHEN json_valid(j.last_error_message) "
    "THEN json_extract(j.last_error_message, '$.message') ELSE j.last_error_message END "
    "= 'semantic model adapter was replaced')))"
)

#: Start from the ordered PRESENT locations, not an unbounded materialisation of assets.
#: For a source-scoped build, choose the first position *in that source*: choosing the
#: global first position before filtering would omit content shared with an earlier source.
#: Migration 0032 supplies both ordered partial indexes; the hints keep paging bounded
#: independently of SQLite's statistics and of the relative sizes of the sources.
#: Assets that have a readable original and no confirmed embedding for their *current*
#: content revision. A confirmed entry whose artifact came from a different revision (the file
#: changed) is deliberately not a hit: that asset needs a new job.
_TARGET_SQL = (
    "SELECT a.asset_id AS asset_id, a.sha256 AS sha256, "
    "f.relative_path AS relative_path, r.root_path AS root_path, "
    "j.state AS job_state, j.last_error_code AS job_error "
    "FROM file_locations AS f INDEXED BY {location_index} "
    "JOIN assets AS a ON a.asset_id = f.asset_id "
    "JOIN source_roots AS r ON r.source_id = f.source_id "
    "LEFT JOIN jobs AS j ON j.subject_type = 'asset' AND j.subject_id = CAST(a.asset_id AS TEXT) "
    "AND j.input_revision = a.sha256 AND j.task_type = 'image_embedding' AND j.processor_id = ? "
    "WHERE f.availability = 'PRESENT' AND f.asset_id IS NOT NULL AND f.asset_id > ? "
    "{source_predicate}AND f.location_id = ("
    "SELECT l.location_id FROM file_locations AS l WHERE l.asset_id = f.asset_id "
    "AND l.availability = 'PRESENT' {location_source_predicate}"
    "ORDER BY l.location_id LIMIT 1) "
    f"AND NOT EXISTS ({_CURRENT_VECTOR}) "
    "{job_predicate}"
    "ORDER BY f.asset_id LIMIT ?"
)


def artifact_id_for(processor_id: str, input_revision: str) -> str:
    """The deterministic artifact id of one asset's embedding (same shape as face/OCR)."""
    return f"{ARTIFACT_ID_PREFIX}{processor_id}:{str(input_revision)}"


def embedding_artifact(
    artifact_id: str,
    vector: Sequence[float],
    *,
    space_id: str,
    dimension: int,
    artifact_revision: str = ARTIFACT_REVISION,
) -> dict[str, Any]:
    """One embedding artifact in the frozen ``ArtifactRef`` shape (payload = the vector)."""
    payload = {"vector": [float(value) for value in vector]}
    data = canonical_json(payload).encode("utf-8")
    return {
        "artifact_id": str(artifact_id),
        "artifact_type": "embedding",
        "artifact_revision": artifact_revision,
        "media_type": MEDIA_TYPE,
        "checksum_sha256": hashlib.sha256(data).hexdigest(),
        "byte_size": len(data),
        "storage_uri": None,
        "payload": payload,
        "space_id": str(space_id),
        "dimension": int(dimension),
    }


def image_eligibility(path: str | Path) -> tuple[bool, str]:
    """Whether the media layer would decode this file as a supported image, and its label.

    The decision is the frozen media policy (:mod:`photo_search.media.decode`): a format
    Pillow identifies is accepted only when it is in the *supported* set, and a file Pillow
    cannot identify is classified by the same magic-byte sniff the decode path uses. Video,
    audio, documents and archives therefore come back as ``ISO-BMFF``/``UNIDENTIFIED`` and are
    out of scope for an image-text index - not failures.
    """
    if Path(path).suffix.lower() == ".arw":
        return raw_arw.is_arw(path), "ARW"
    if raw_cr2.is_cr2(path):
        return raw_cr2.runtime_available(), "CR2"
    media_heif.ensure_heif_support()
    try:
        with Image.open(Path(path)) as source:
            label, decodable = media_decode.plugin_format_decision(source.format)
        return bool(decodable), str(label)
    except Exception:  # noqa: BLE001 - one unreadable file must not stop the selection
        try:
            sniffed = media_decode.sniff_format(media_decode.read_header(Path(path)))
        except Exception:  # noqa: BLE001 - an unreadable header is reported, never raised
            return False, "UNREADABLE"
        if sniffed is None:
            return False, "UNIDENTIFIED"
        return str(sniffed) in media_decode.supported_input_formats(), str(sniffed)



def _iter_present_locations(
    catalog: Catalog, asset_id: int, revision: str, source_id: int | None,
    *, cancel_check: Callable[[], bool] | None, checkpoint: Callable[[], None] | None,
    operation: Callable[[str], Any] | None = None,
) -> Iterator[sqlite3.Row]:
    """Read duplicate positions in bounded pages without holding a write transaction."""
    source_predicate = "AND l.source_id = ? " if source_id is not None else ""
    sql = _PRESENT_SOURCE_SQL.format(source_predicate=source_predicate).replace(
        "ORDER BY l.location_id", "AND l.location_id > ? ORDER BY l.location_id LIMIT ?"
    )
    base = (asset_id, revision) if source_id is None else (asset_id, revision, source_id)
    cursor = 0
    while True:
        if checkpoint is not None:
            checkpoint()
        if cancel_check is not None and cancel_check():
            return
        with operation("checking_alternate_location") if operation is not None else nullcontext():
            rows = catalog.read_all(sql, (*base, cursor, LOCATION_PROBE_PAGE_SIZE))
        if not rows:
            return
        yield from rows
        cursor = int(rows[-1]["location_id"])
        if len(rows) < LOCATION_PROBE_PAGE_SIZE:
            return


def _location_matches_catalog(location: sqlite3.Row) -> bool:
    path = Path(str(location["root_path"])) / str(location["relative_path"])
    try:
        actual = path.stat()
    except OSError:
        return False
    return stat.S_ISREG(actual.st_mode) and (
        actual.st_size, actual.st_mtime_ns
    ) == (location["size"], location["mtime_ns"])


def _video_poster(catalog: Catalog, asset_id: int, revision: str) -> Path | None:
    row = catalog.read_one(
        "SELECT processor_id,poster_time_ms FROM asset_video_metadata WHERE asset_id=? "
        "AND input_revision=? AND probe_status='READY'", (asset_id, revision),
    )
    if row is None or row["processor_id"] != POSTER_SPEC.processor_id or row["poster_time_ms"] is None:
        return None
    cache = MediaCache.open(catalog.data_root)
    path = cache.artifact_path(spec=POSTER_SPEC, sha256=revision)
    return path if cache.is_published(path) else None


def semantic_selection(
    catalog: Catalog,
    *,
    space_id: str,
    processor_id: str,
    source_id: int | None = None,
    after_asset_id: int | None = None,
    limit: int | None = None,
    retry_failed: bool | None = None,
    scan_limit: int | None = None,
    progress_callback: Callable[[int, int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    checkpoint: Callable[[], None] | None = None,
    operation: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Split the pending assets into embeddable targets and out-of-scope files.

    ``limit`` bounds how many *targets* are selected; the out-of-scope histogram is complete
    only when the whole pending set was examined, which the returned ``coverage_complete``
    says explicitly. ``after_asset_id`` starts the walk after one already-processed asset, so
    a caller that has to cover a 20-30 万 first build can page through the whole scope with
    bounded memory instead of asking for every pending row at once (P4-02Y-I §2).
    Classification and explicit retries inspect all uncovered current inputs. Ordinary
    builds skip settled failures except for restored files and legacy adapter replacement.
    ``scan_limit`` bounds candidate assets; duplicate positions use bounded pages and
    checkpoints so one asset cannot hold unbounded memory or defer cancellation.
    """
    scoped = source_id is not None
    sql = _TARGET_SQL.format(
        location_index=(
            "idx_file_locations_present_source_asset" if scoped
            else "idx_file_locations_present_asset"
        ),
        source_predicate="AND f.source_id = ? " if scoped else "",
        location_source_predicate="AND l.source_id = f.source_id " if scoped else "",
        job_predicate=(
            "AND (j.state IS NULL OR j.state IN ('QUEUED', 'RUNNING', 'RETRY_WAIT', 'SUCCEEDED') "
            f"OR {_RECOVERABLE_FAILURE}) "
            if retry_failed is False else ""
        ),
    )
    source_parameters = (int(source_id),) if scoped else ()
    cursor = int(after_asset_id) if after_asset_id is not None else 0
    generation_id = generation_id_for(str(space_id), str(processor_id))
    wanted = None if limit is None else max(0, int(limit))
    scan_budget = None if scan_limit is None else max(1, int(scan_limit))
    targets: list[dict[str, Any]] = []
    labels: dict[str, int] = {}
    sample: list[dict[str, Any]] = []
    out_of_scope = 0
    checked = 0
    complete = False
    progress_active = progress_callback is not None
    last_progress = -1

    def notify_selection_progress() -> None:
        nonlocal progress_active, last_progress
        if progress_active and progress_callback is not None and checked != last_progress:
            try:
                progress_callback(checked, len(targets), out_of_scope)
                last_progress = checked
            except Exception:  # noqa: BLE001 - status display cannot abort classification
                progress_active = False
                logger.exception("semantic selection progress callback failed; further updates disabled")

    def observed(name: str) -> Any:
        return operation(name) if operation is not None else nullcontext()

    while True:
        if checkpoint is not None:
            checkpoint()
        if cancel_check is not None and cancel_check():
            break
        # The extra row distinguishes a full last page from a truncated answer without
        # opening/decode-checking a file outside the requested target budget.
        page_size = SELECTION_PAGE_SIZE
        if wanted is not None:
            page_size = min(page_size, max(1, wanted - len(targets)))
        if scan_budget is not None:
            page_size = min(page_size, scan_budget - checked)
        with observed("reading_candidate_page"):
            rows = catalog.read_all(
                sql,
                (str(processor_id), cursor, *source_parameters, str(space_id), generation_id, page_size + 1),
            )
        page = rows[:page_size]
        has_more = len(rows) > page_size
        reached_limit = False
        for row in page:
            if checkpoint is not None:
                checkpoint()
            if cancel_check is not None and cancel_check():
                break
            previous_cursor = cursor
            checked += 1
            cursor = int(row["asset_id"])
            path = Path(str(row["root_path"])) / str(row["relative_path"])
            if path.suffix.casefold() == ".mp4":
                with observed("checking_video_poster"):
                    poster = _video_poster(catalog, cursor, str(row["sha256"]))
                eligible, label = poster is not None, "VIDEO_POSTER"
            else:
                with observed("checking_image_format"):
                    eligible, label = image_eligibility(path)
            if label == "UNREADABLE" and row["job_state"] in REWINDABLE_STATES:
                # A restored duplicate may be usable even while the first registered
                # path is gone. An already-refused asset with no readable copy stays put.
                for location in _iter_present_locations(
                    catalog, cursor, str(row["sha256"]), source_id,
                    cancel_check=cancel_check, checkpoint=checkpoint, operation=operation,
                ):
                    alternate = Path(str(location["root_path"])) / str(location["relative_path"])
                    if alternate == path:
                        continue
                    if checkpoint is not None:
                        checkpoint()
                    if cancel_check is not None and cancel_check():
                        break
                    with observed("checking_alternate_location"):
                        eligible, label = image_eligibility(alternate)
                    if eligible:
                        break
            if label == "UNREADABLE" and row["job_state"] not in REWINDABLE_STATES:
                # A catalog PRESENT input that vanished before classification must surface
                # the same file error as an input that vanished between selection and encode.
                eligible = True
            if row["job_state"] == "FAILED" and row["job_error"] == INPUT_UNSTABLE:
                # A scan may rebind the same SHA. Require a current disk/scan match before
                # reopening its existing failure, so unchanged failures stay settled.
                def location_matches(location: sqlite3.Row) -> bool:
                    if checkpoint is not None:
                        checkpoint()
                    if cancel_check is not None and cancel_check():
                        return False
                    with observed("checking_alternate_location"):
                        return _location_matches_catalog(location)

                if not any(
                    location_matches(location)
                    for location in _iter_present_locations(
                        catalog, cursor, str(row["sha256"]), source_id,
                        cancel_check=cancel_check, checkpoint=checkpoint, operation=operation,
                    )
                ):
                    eligible, label = False, INPUT_UNSTABLE
            if cancel_check is not None and cancel_check():
                # This asset may have an unchecked usable copy: retry it on resume.
                checked -= 1
                cursor = previous_cursor
                break
            if eligible:
                if wanted is None or len(targets) < wanted:
                    targets.append(
                        {"asset_id": cursor, "input_revision": str(row["sha256"])}
                    )
                if wanted is not None and len(targets) >= wanted:
                    reached_limit = True
            else:
                out_of_scope += 1
                labels[label] = labels.get(label, 0) + 1
                if len(sample) < 20:
                    sample.append({"asset_id": cursor, "label": label})
            if checked % 32 == 0:
                notify_selection_progress()
            if reached_limit:
                break
        if page:
            notify_selection_progress()
        if cancel_check is not None and cancel_check():
            break
        if reached_limit or not has_more or checked == scan_budget:
            complete = not has_more and (not page or cursor == int(page[-1]["asset_id"]))
            break
    return {
        "checked": checked,
        "coverage_complete": complete,
        "after_asset_id": cursor,
        "targets": targets,
        "out_of_scope": {
            "count": out_of_scope,
            "labels": dict(sorted(labels.items())),
            "sample": sample,
        },
    }


def semantic_targets(
    catalog: Catalog,
    *,
    space_id: str,
    processor_id: str,
    source_id: int | None = None,
    after_asset_id: int | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """The embeddable assets that still need an embedding for this generation."""
    return semantic_selection(
        catalog,
        space_id=str(space_id),
        processor_id=str(processor_id),
        source_id=source_id,
        after_asset_id=after_asset_id,
        limit=limit,
    )["targets"]


def job_device(requested: str) -> str:
    """The *job-protocol* spelling (``auto``/``cpu``/``gpu``) of one device request.

    The CLI and the adapter speak ``cuda``/``cpu``/``auto`` (ADR-0001) while a job row and the
    scheduler speak ``auto``/``cpu``/``gpu`` (p2-contracts.v1). Translating in one place keeps
    the two vocabularies from leaking into each other.
    """
    value = str(requested).strip().lower()
    if value in ("", "auto", "none"):
        return "auto"
    if value in ("cpu", "host"):
        return "cpu"
    if value in ("cuda", "gpu"):
        return "gpu"
    raise CatalogError(
        "USAGE",
        "the requested device must be auto, cpu, cuda or gpu",
        details={"requested_device": str(requested)},
    )


def enqueue_targets(
    catalog: Catalog,
    targets: Sequence[Mapping[str, Any]],
    *,
    space_id: str,
    processor_id: str,
    now_ms: int,
    device: str = "auto",
    retry_failed: bool = False,
    source_id: int | None = None,
) -> tuple[dict[str, int], list[int]]:
    """Queue one embedding job per target, idempotently (the logical key is the identity).

    Recovery reuses the same logical job. A live job and a current confirmed vector are
    left alone. The returned ids are the only jobs this batch may claim.
    """
    requested = job_device(device)
    queued = rewound = 0
    job_ids: list[int] = []
    generation_id = generation_id_for(str(space_id), str(processor_id))
    source_predicate = "AND l.source_id = ?" if source_id is not None else ""
    source_parameters = (int(source_id),) if source_id is not None else ()
    with catalog.write() as connection:
        for target in targets:
            asset_id = int(target["asset_id"])
            revision = str(target["input_revision"])
            if connection.execute(
                "SELECT 1 FROM assets AS a WHERE a.asset_id = ? AND a.sha256 = ? "
                "AND EXISTS (SELECT 1 FROM file_locations AS l WHERE l.asset_id = a.asset_id "
                f"AND l.availability = 'PRESENT' {source_predicate}) "
                f"AND NOT EXISTS ({_CURRENT_VECTOR})",
                (asset_id, revision, *source_parameters, str(space_id), generation_id),
            ).fetchone() is None:
                continue
            if _rewind(
                connection,
                asset_id=asset_id,
                revision=revision,
                processor_id=str(processor_id),
                now_ms=int(now_ms),
                retry_failed=retry_failed,
                video_stale=connection.execute(
                    "SELECT 1 FROM asset_video_metadata WHERE asset_id=? AND input_revision=? "
                    "AND probe_status='READY' AND processor_id=?", (asset_id, revision, POSTER_SPEC.processor_id),
                ).fetchone() is not None,
            ):
                rewound += 1
            else:
                queued += 1
            job_ids.append(jobs.enqueue(
                connection, subject_type="asset", subject_id=str(asset_id),
                input_revision=revision,
                task_type=SEMANTIC_TASK_TYPE,
                processor_id=str(processor_id),
                now_ms=int(now_ms),
                requested_device=requested,
            ))
    return {"targets": len(targets), "queued": queued, "rewound": rewound, "live": 0}, job_ids


#: States a retry may rewind: everything except a live execution.
REWINDABLE_STATES = ("FAILED", "CANCELLED", "BLOCKED")


def _rewind(
    connection: sqlite3.Connection,
    *,
    asset_id: int,
    revision: str,
    processor_id: str,
    now_ms: int,
    retry_failed: bool,
    video_stale: bool = False,
) -> bool:
    """Reuse the same logical job for a retry (never a second row)."""
    placeholders = ", ".join("?" for _ in REWINDABLE_STATES)
    predicate = f"j.state IN ({placeholders})" if retry_failed else _RECOVERABLE_FAILURE
    if video_stale:
        predicate = f"({predicate} OR j.state='SUCCEEDED')"
    cursor = connection.execute(
        "UPDATE jobs AS j SET state = ?, attempts = 0, progress = 0.0, lease_token = NULL, "
        "lease_expires_at = NULL, worker_id = NULL, run_after = ?, last_error_code = NULL, "
        "last_error_message = NULL, blocking_reason = NULL, resolved_device = NULL, "
        "runtime_provider = NULL, precision = NULL, runtime_capability_revision = NULL, "
        "dispatch_spec_revision = NULL, updated_at = ? "
        "WHERE subject_type = 'asset' AND subject_id = ? AND input_revision = ? "
        "AND task_type = ? AND processor_id = ? "
        f"AND {predicate}",
        (
            jobs.STATE_QUEUED,
            int(now_ms),
            int(now_ms),
            str(int(asset_id)),
            str(revision),
            SEMANTIC_TASK_TYPE,
            str(processor_id),
            *(REWINDABLE_STATES if retry_failed else ()),
        ),
    )
    return bool(cursor.rowcount)


def adapter_runtime_facts(adapter: Any) -> dict[str, Any]:
    """The live facts one loaded pinned adapter reports (device, provider, package)."""
    health = adapter.health()
    runtime = health.get("runtime") or {}
    device = health.get("device") or {}
    resolved = str(device.get("device") or "cpu")
    resolved_provider = str(device.get("provider") or "")
    package = str(runtime.get("runtime_package") or "onnxruntime-gpu")
    version = str(runtime.get("runtime_version") or "")
    precision = str(device.get("precision") or "FP32")
    devices = ["cpu"]
    if bool(runtime.get("cuda_available")):
        devices.insert(0, "gpu")
    return {
        "runtime_package_id": f"{package}@{version}" if version else package,
        # Worker health returns cached load-time facts, never a live enumeration.
        "observed_at": int(health.get("runtime_observed_at") or 0),
        "runtime_backend": str(runtime.get("runtime_backend") or "onnxruntime"),
        "supported_devices": tuple(devices),
        "supported_precisions": (precision,),
        "resolved_device": "gpu" if resolved == "cuda" else resolved,
        "resolved_provider": resolved_provider,
        # The provider *names* of the two device entries of the capability snapshot. An ONNX
        # build reports its execution providers; the PyTorch provider reports its own honest
        # backend name, so the P2-02 qualification gate compares like with like and a PyTorch
        # CUDA run is never recorded as if it were an ONNX CUDA session.
        "gpu_provider_name": (
            resolved_provider if resolved == "cuda" and resolved_provider else CUDA_PROVIDER
        ),
        "cpu_provider_name": (
            resolved_provider if resolved == "cpu" and resolved_provider else CPU_PROVIDER
        ),
        "resolved_precision": precision,
        "providers": [str(name) for name in (runtime.get("providers") or ())],
        "cuda_available": bool(runtime.get("cuda_available")),
    }


def record_runtime_evidence(
    scheduler: scheduler_engine.Scheduler,
    spec: Any,
    facts: Mapping[str, Any],
    *,
    now_ms: int,
) -> dict[str, Any]:
    """Record the capability snapshot and the qualification of the device really used."""
    observed_at = int(facts.get("observed_at") or 0)
    if observed_at <= 0:
        raise CatalogError(
            RUNTIME_CAPABILITY_UNAVAILABLE,
            "the loaded model has no trustworthy runtime observation time",
            details={"reason": "RUNTIME_OBSERVATION_TIME_UNKNOWN", "retryable": True},
        )
    now_ms = observed_at
    resolved = str(facts["resolved_device"])
    provider = str(facts["resolved_provider"])
    precision = str(facts["resolved_precision"])
    entries: list[dict[str, Any]] = []
    if bool(facts["cuda_available"]):
        entries.append(
            {
                "name": str(facts.get("gpu_provider_name") or CUDA_PROVIDER),
                "device": "gpu",
                "precisions": [precision],
                "available": resolved == "gpu",
                "health": "healthy" if resolved == "gpu" else "unknown",
                "health_checked_at": int(now_ms),
                "evidence_id": None,
            }
        )
    entries.append(
        {
            "name": str(facts.get("cpu_provider_name") or CPU_PROVIDER),
            "device": "cpu",
            "precisions": [precision],
            "available": resolved == "cpu",
            "health": "healthy" if resolved == "cpu" else "unknown",
            "health_checked_at": int(now_ms),
            "evidence_id": None,
        }
    )
    package = str(spec.runtime_package_id)
    package_name, _, version = package.partition("@")
    snapshot = RuntimeCapabilities.seal(
        {
            "runtime_package_id": package,
            "runtime_backend": str(spec.runtime_backend),
            "runtime_package_name": package_name,
            "runtime_package_version": version,
            "python_version": "3.12.10",
            "platform": "windows-x86_64",
            "driver_version": None,
            "providers": entries,
            "health_status": "healthy" if resolved in ("cpu", "gpu") else "unhealthy",
            "health_checked_at": int(now_ms),
            "measured_at": int(now_ms),
            "evidence_ids": [],
            "failure_code": None,
        }
    )
    snapshot = scheduler.record_observation(
        snapshot, observed_devices=(resolved,), now_ms=scheduler.catalog.now_ms(),
        authoritative_enumeration=False,
    )
    evidence = scheduler.record_qualification(
        processor_id=str(spec.processor_id),
        spec_revision=str(spec.spec_revision),
        device=resolved,
        precision=precision,
        provider_name=provider,
        runtime_package_id=package,
        now_ms=int(now_ms),
        note="pinned Chinese-CLIP ONNX sessions created for this device",
    )
    return {
        "capability_revision": str(snapshot.capability_revision),
        "runtime_package_id": package,
        "resolved_device": resolved,
        "resolved_provider": provider,
        "resolved_precision": precision,
        "qualification_evidence_id": str(getattr(evidence, "evidence_id", "")),
    }


def semantic_spec(
    manifest_path: str | Path, facts: Mapping[str, Any], *, device_policy: str = "cpu_allowed"
) -> Any:
    """The frozen embedding ``ProcessorSpec`` of the pinned manifest, with live facts."""
    return pinned_embedding_spec(
        manifest_path,
        device_policy=device_policy,
        runtime_package_id=facts.get("runtime_package_id"),
        runtime_backend=facts.get("runtime_backend"),
        supported_devices=facts.get("supported_devices"),
        supported_precisions=facts.get("supported_precisions"),
    )


def semantic_executor(
    catalog: Catalog,
    *,
    encoder: Any,
    space_id: str,
    dimension: int,
    processor_id: str,
    source_id: int | None = None,
    wall_clock: Callable[[], int] | None = None,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """The scheduler executor for ``image_embedding`` jobs over one catalog."""
    def run(request: Mapping[str, Any]) -> dict[str, Any]:
        moment = int((wall_clock or catalog.now_ms)())
        result: dict[str, Any] = {
            "contract_version": "p2-contracts.v1",
            "job_id": int(request["job_id"]),
            "lease_token": str(request["lease_token"]),
            "input_revision": str(request["input_revision"]),
            "task_type": str(request["task_type"]),
            "processor_id": str(request["processor_id"]),
            "state": "SUCCEEDED",
            "resolved_device": str(request["resolved_device"]),
            "runtime_provider": str(request["runtime_provider"]),
            "precision": str(request["precision"]),
            "progress": 1.0,
            "artifacts": [],
            "error": None,
            "completed_at": moment,
        }
        asset_id = int(request["subject_id"])
        try:
            locations = _iter_present_locations(
                catalog, asset_id, str(request["input_revision"]), source_id,
                cancel_check=None, checkpoint=None,
            )
            changed = False
            for source in locations:
                path = Path(str(source["root_path"])) / str(source["relative_path"])
                try:
                    before = path.stat()
                except (FileNotFoundError, NotADirectoryError):
                    continue
                if not stat.S_ISREG(before.st_mode):
                    continue
                if (before.st_size, before.st_mtime_ns) == (source["size"], source["mtime_ns"]):
                    break
                changed = True
            else:
                raise CatalogError(
                    INPUT_UNSTABLE if changed else SOURCE_FILE_MISSING,
                    "the source file changed; rescan before encoding" if changed
                    else "the asset has no available location for this revision",
                )
            poster = _video_poster(catalog, asset_id, str(request["input_revision"]))
            if path.suffix.casefold() == ".mp4" and poster is None:
                raise CatalogError(INPUT_UNSTABLE, "the video poster is unavailable or outdated")
            vector = _validated_image_vector(
                encoder,
                path=poster if poster is not None else path,
                dimension=int(dimension),
                temp_root=catalog.data_root,
            )
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise CatalogError(INPUT_UNSTABLE, "the source file changed during encoding")
            if catalog.read_one(
                "SELECT 1 FROM file_locations AS l JOIN assets AS a ON a.asset_id = l.asset_id "
                "WHERE l.location_id = ? AND l.asset_id = ? AND a.sha256 = ? "
                "AND l.availability = 'PRESENT' AND l.relative_path = ? "
                "AND l.size = ? AND l.mtime_ns = ?",
                (source["location_id"], asset_id, str(request["input_revision"]),
                 source["relative_path"], before.st_size, before.st_mtime_ns),
            ) is None:
                raise CatalogError(INPUT_UNSTABLE, "the source location changed during encoding")
            if poster is not None and _video_poster(catalog, asset_id, str(request["input_revision"])) != poster:
                raise CatalogError(INPUT_UNSTABLE, "the video poster changed during encoding")
            video_revision = f"{ARTIFACT_REVISION}:{POSTER_SPEC.processor_id}" if poster is not None else ARTIFACT_REVISION
            artifact_id = artifact_id_for(str(processor_id), str(request["input_revision"]))
            if poster is not None:
                artifact_id += f":{POSTER_SPEC.processor_id}"
            result["artifacts"] = [
                embedding_artifact(
                    artifact_id,
                    vector,
                    space_id=str(space_id),
                    dimension=int(dimension),
                    artifact_revision=video_revision,
                )
            ]
        except CatalogError as error:
            retryable = error.details.get("retryable") is True
            result.update(
                state="RETRY_WAIT" if retryable else "FAILED",
                progress=0.0,
                error={
                    "code": str(error.code),
                    "message": str(error.message),
                    "retryable": retryable,
                    "blocking_reason": None,
                },
            )
        except FileNotFoundError:
            result.update(
                state="FAILED",
                progress=0.0,
                error={
                    "code": SOURCE_FILE_MISSING,
                    "message": "the source file disappeared during encoding",
                    "retryable": False,
                    "blocking_reason": None,
                },
            )
        except Exception as error:  # noqa: BLE001 - one bad photo must not stop the build
            result.update(
                state="FAILED",
                progress=0.0,
                error={
                    "code": str(RUNTIME_RESOLUTION_MISMATCH),
                    "message": f"the image encoder failed: {type(error).__name__}",
                    "retryable": False,
                    "blocking_reason": None,
                },
            )
        return result

    return run


def _validated_image_vector(
    encoder: Any, *, path: Path, dimension: int, temp_root: str | Path
) -> list[float]:
    """One image vector, validated exactly like a query vector (no padding, no trimming)."""
    input_adapter = raw_arw if path.suffix.lower() == ".arw" else raw_cr2
    with input_adapter.encoder_input(path, temp_root=temp_root) as encoder_path:
        raw = encoder.encode_image(str(encoder_path))
    if not isinstance(raw, (list, tuple)) or len(raw) != int(dimension):
        raise CatalogError(
            RUNTIME_RESOLUTION_MISMATCH,
            "the encoded image vector does not match the embedding dimension",
            details={
                "expected_dimension": int(dimension),
                "actual_dimension": None if not isinstance(raw, (list, tuple)) else len(raw),
            },
        )
    values: list[float] = []
    for value in raw:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise CatalogError(
                RUNTIME_RESOLUTION_MISMATCH,
                "the encoded vector contains a value that is not a number",
            )
        values.append(float(value))
    return values


def refuse_orphan_generation_table(
    catalog: Catalog, *, space_id: str, processor_id: str
) -> None:
    """Refuse the first write if its deterministic Lance table is orphaned in SQLite."""
    generation_id = generation_id_for(str(space_id), str(processor_id))
    if catalog.read_one(
        "SELECT 1 FROM index_generations WHERE generation_id = ?", (generation_id,)
    ) is not None:
        return

    from photo_search.config import vectors_dir
    from photo_search.indexing.store import _table_name

    vector_root = Path(vectors_dir(catalog.data_root))
    if not vector_root.is_dir():
        return
    try:
        import lancedb

        physical = set(lancedb.connect(str(vector_root)).list_tables().tables)
    except Exception as error:  # noqa: BLE001 - uncertain physical state must never be written.
        raise CatalogError(
            INDEX_REPAIR_REQUIRED,
            "could not verify existing Lance tables; semantic indexing was refused",
            details={"generation_id": generation_id, "reason": "LANCE_CHECK_FAILED"},
        ) from error
    table_name = _table_name(generation_id)
    if table_name in physical:
        raise CatalogError(
            INDEX_REPAIR_REQUIRED,
            "an old Lance vector table remains without a SQLite generation; use the existing embedding maintenance flow to isolate it before building",
            details={"generation_id": generation_id, "table_name": table_name, "reason": "ORPHAN_TABLE"},
        )


def build_index(
    catalog: Catalog,
    *,
    encoder: Any,
    manifest_path: str | Path,
    expected_space_id: str | None = None,
    expected_processor_id: str | None = None,
    limit: int | None = DEFAULT_BUILD_LIMIT,
    source_id: int | None = None,
    batch_size: int | None = None,
    device: str = "auto",
    device_policy: str = "cpu_allowed",
    worker_id: str = "semantic-build",
    retry_failed: bool = False,
    after_asset_id: int | None = None,
    scan_limit: int | None = None,
    yield_to_foreground: Callable[[], bool] | None = None,
    task_access: Callable[[Callable[[], None]], Any] | None = None,
    task_encoder_factory: Callable[[], Any] | None = None,
    progress_callback: Callable[[str, int, int], None] | None = None,
    selection_progress: Callable[[int, int, int], None] | None = None,
    selection_cancel: Callable[[], bool] | None = None,
    selection_checkpoint: Callable[[], None] | None = None,
    index_before_batch: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Build (or extend) the semantic index of one catalog with the pinned model.

    One call does one bounded piece of work and returns: the live runtime facts and the
    evidence it recorded, the targets it selected, the jobs it enqueued, the scheduler steps it
    ran, the outbox confirmation it drained, and the resulting generation/entry counts.

    Refresh callers may provide task_access and task_encoder_factory together. The former
    takes a callback that drains committed outbox work before a model-slot wait; the latter
    re-resolves the shared worker under that slot before the scheduler claims each job.
    Omitting both preserves the candidate/CLI build path.
    """
    if (task_access is None) != (task_encoder_factory is None):
        raise ValueError("task access and encoder factory must be supplied together")
    if task_access is not None:
        with task_access(lambda: None):
            encoder = task_encoder_factory()
            if encoder is None:
                raise CatalogError(RUNTIME_CAPABILITY_UNAVAILABLE, "semantic encoder is unavailable")
            facts = adapter_runtime_facts(encoder)
            adapter_spec = encoder.spec()
    else:
        facts = adapter_runtime_facts(encoder)
        adapter_spec = None
    facts_observed_at = int(facts.get("observed_at") or 0)
    spec = semantic_spec(manifest_path, facts, device_policy=device_policy)
    space_id = str(spec.envelope["space_id"])
    dimension = int(spec.envelope["dimension"])
    if task_access is not None:
        if str(adapter_spec.processor_id) != str(spec.processor_id):
            raise CatalogError(PROCESSOR_MISMATCH, "loaded semantic worker does not match the build processor")
        if (str(adapter_spec.envelope.get("space_id")) != space_id
                or int(adapter_spec.envelope.get("dimension") or 0) != dimension):
            raise CatalogError(SPACE_MISMATCH, "loaded semantic worker does not match the build space")
    # P4-Embedding-Arch: the caller that follows an active profile names the space it intends to
    # extend. A worker that loaded a different (even same-dimensional) model is refused here, so a
    # build can never write vectors into a space nobody serves.
    if expected_space_id is not None and str(expected_space_id) != space_id:
        raise CatalogError(
            SPACE_MISMATCH,
            "the loaded encoder produces a different space than the one being built",
            details={
                "expected_space_id": str(expected_space_id),
                "derived_space_id": space_id,
                "processor_id": str(spec.processor_id),
            },
        )
    if expected_processor_id is not None and str(expected_processor_id) != str(spec.processor_id):
        raise CatalogError(
            PROCESSOR_MISMATCH,
            "the loaded encoder is a different processor than the one being built",
            details={
                "expected_processor_id": str(expected_processor_id),
                "derived_processor_id": str(spec.processor_id),
            },
        )
    refuse_orphan_generation_table(catalog, space_id=space_id, processor_id=str(spec.processor_id))
    scheduler = scheduler_engine.Scheduler(
        catalog,
        [spec],
        lease_seconds=catalog.lease_seconds,
        lease_clock=catalog.lease_now_ms,
    )
    evidence = record_runtime_evidence(scheduler, spec, facts, now_ms=facts_observed_at)
    scheduler.capability_revision = str(evidence["capability_revision"])
    selection = semantic_selection(
        catalog,
        space_id=space_id,
        processor_id=str(spec.processor_id),
        source_id=source_id,
        limit=limit,
        retry_failed=retry_failed,
        after_asset_id=after_asset_id,
        scan_limit=scan_limit,
        progress_callback=selection_progress,
        cancel_check=selection_cancel,
        checkpoint=selection_checkpoint,
    )
    if selection_cancel is not None and selection_cancel():
        raise CatalogError("CANCELLED", "semantic selection was cancelled")
    targets = list(selection["targets"])
    enqueued, job_ids = enqueue_targets(
        catalog,
        targets,
        space_id=space_id,
        processor_id=str(spec.processor_id),
        now_ms=catalog.now_ms(),
        device=str(device),
        retry_failed=bool(retry_failed),
        source_id=source_id,
    )
    encode = semantic_executor(
        catalog,
        encoder=encoder,
        space_id=space_id,
        dimension=dimension,
        processor_id=str(spec.processor_id),
        source_id=source_id,
    )
    retry_wait = False
    progress_active = progress_callback is not None

    def notify_progress(kind: str, count: int, total: int) -> None:
        nonlocal progress_active
        if progress_active and progress_callback is not None:
            try:
                progress_callback(kind, count, total)
            except Exception:  # noqa: BLE001 - presentation must never change job execution
                progress_active = False
                logger.exception("semantic progress callback failed; further updates disabled")

    def executor(request: dict[str, Any]) -> dict[str, Any]:
        nonlocal retry_wait
        notify_progress("processing", steps + 1, len(job_ids))
        result = encode(request)
        retry_wait = result["state"] == "RETRY_WAIT"
        return result

    steps = 0
    yielded = False
    drained: dict[str, Any] = {
        "applied": 0, "confirmed_delta": 0, "batches": 0, "duration_ms": 0.0,
        "write_rejections": {"count": 0}, "awaiting_reexecution": {"count": 0},
    }
    pending_drain = False

    def flush() -> None:
        nonlocal pending_drain
        if not pending_drain:
            return
        notify_progress("confirming", steps, len(job_ids))
        result = drain_semantic_outbox(
            catalog, limit=max(0, len(targets)) + 16, batch_size=batch_size,
            **({"before_batch": index_before_batch} if index_before_batch is not None else {}),
        )
        for key in ("applied", "confirmed_delta", "batches", "duration_ms"):
            drained[key] += result.get(key, 0)
        drained["write_rejections"]["count"] += int((result.get("write_rejections") or {}).get("count", 0))
        drained["awaiting_reexecution"] = result.get("awaiting_reexecution") or {"count": 0}
        pending_drain = False

    try:
        for start in range(0, len(job_ids), DISPATCH_PAGE_SIZE):
            group = job_ids[start : start + DISPATCH_PAGE_SIZE]
            scheduler.job_ids = tuple(group)
            for _ in group:
                if task_access is None:
                    if yield_to_foreground is not None and yield_to_foreground():
                        yielded = True
                        break
                    ran = scheduler.run_once(executor, worker_id=str(worker_id), now_ms=catalog.now_ms())
                else:
                    # The wait callback flushes outside the permit. No job has been
                    # claimed until the permit and a current, verified encoder exist.
                    with task_access(flush):
                        current = task_encoder_factory()
                        if current is None:
                            raise CatalogError(RUNTIME_CAPABILITY_UNAVAILABLE, "semantic encoder is unavailable")
                        if current is not encoder:
                            current_spec = current.spec()
                            if (str(current_spec.processor_id) != str(adapter_spec.processor_id)
                                    or dict(current_spec.envelope) != dict(adapter_spec.envelope)):
                                raise CatalogError(PROCESSOR_MISMATCH, "semantic worker model changed during indexing")
                            current_facts = adapter_runtime_facts(current)
                            comparable = ("runtime_package_id", "runtime_backend", "supported_devices",
                                          "supported_precisions", "resolved_device", "resolved_provider",
                                          "resolved_precision")
                            if any(current_facts[key] != facts[key] for key in comparable):
                                raise CatalogError(RUNTIME_RESOLUTION_MISMATCH, "semantic worker identity changed during indexing")
                            encoder = current
                            encode = semantic_executor(
                                catalog, encoder=current, space_id=space_id, dimension=dimension,
                                processor_id=str(spec.processor_id), source_id=source_id,
                            )
                        ran = scheduler.run_once(executor, worker_id=str(worker_id), now_ms=catalog.now_ms())
                if not ran:
                    break
                steps += 1
                notify_progress("processed", steps, len(job_ids))
                pending_drain = True
                if retry_wait:
                    break
            if retry_wait or yielded:
                break
    finally:
        if task_access is not None:
            pending_drain = True
            flush()
    if task_access is None:
        # Preserve the default path, including draining previously pending events.
        pending_drain = True
        flush()
    confirmed_targets = 0
    if progress_callback is not None and targets:
        # Targets were not confirmed at selection time. Count only current-revision,
        # in-scope targets that are confirmed after the existing outbox drain.
        source_filter = "AND l.source_id = ? " if source_id is not None else ""
        parameters = (json.dumps(targets),) + (() if source_id is None else (int(source_id),))
        try:
            row = catalog.read_one(
                "SELECT COUNT(*) AS n FROM json_each(?) t "
                "JOIN assets a ON a.asset_id=json_extract(t.value, '$.asset_id') "
                "AND a.sha256=json_extract(t.value, '$.input_revision') "
                "WHERE EXISTS (SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id "
                f"AND l.availability='PRESENT' {source_filter}) AND EXISTS ({_CURRENT_VECTOR})",
                (*parameters, space_id, generation_id_for(space_id, str(spec.processor_id))),
            )
            confirmed_targets = int(row["n"])
        except sqlite3.Error:
            # This optional display statistic must not turn a successful build into a failure.
            logger.warning("unable to read current batch confirmation count", exc_info=True)
            confirmed_targets = None
    return {
        "status": "ok",
        **({"confirmed_targets": confirmed_targets} if progress_callback is not None else {}),
        "model": {
            "processor_id": str(spec.processor_id),
            "space_id": space_id,
            "dimension": dimension,
            "runtime_package_id": str(spec.runtime_package_id),
            "supported_devices": list(spec.envelope["supported_devices"]),
        },
        "evidence": evidence,
        **({"_validated_runtime_facts": dict(facts)} if task_access is not None else {}),
        "checked": int(selection["checked"]),
        "coverage_complete": bool(selection["coverage_complete"]),
        "after_asset_id": int(selection["after_asset_id"]),
        "targets": len(targets),
        "out_of_scope": dict(selection["out_of_scope"]),
        "enqueue": enqueued,
        "run": {"steps": steps, "jobs": job_counts(catalog, processor_id=str(spec.processor_id))},
        "drain": {
            "applied": int(drained.get("applied", 0)),
            "confirmed_delta": int(drained.get("confirmed_delta", 0)),
            "batches": int(drained.get("batches", 0)),
            "duration_ms": float(drained.get("duration_ms", 0.0)),
            "write_rejections": int((drained.get("write_rejections") or {}).get("count", 0)),
            "awaiting_reexecution": int(
                (drained.get("awaiting_reexecution") or {}).get("count", 0)
            ),
        },
        "generation": generation_summary(catalog, space_id=space_id, processor_id=str(spec.processor_id)),
    }


def generation_published(catalog: Catalog, *, space_id: str, processor_id: str) -> bool:
    """Whether this space/processor pair has ever had an embedding published.

    The ``index_generations`` row is written when the *first* embedding artifact of the space
    is published (:meth:`photo_search.artifacts.store.ArtifactStore.publish`), so "no row"
    means "nothing has ever been confirmed into this space". Both the search-profile
    publication below and the refresh pipeline need that fact: a build that confirmed nothing
    has no index to serve yet - a reportable outcome, not a failure (P4-02Y-I review B1).
    """
    generation_id = generation_id_for(str(space_id), str(processor_id))
    return (
        catalog.read_one(
            "SELECT 1 FROM index_generations WHERE generation_id = ?", (generation_id,)
        )
        is not None
    )


def ensure_search_profile(
    catalog: Catalog,
    spec: Any,
    *,
    space_id: str,
    generation_id: str,
    profile_id: str | None = None,
    now_ms: int | None = None,
    activate_if_unset: bool = True,
) -> dict[str, Any]:
    """Create (once) and activate the search profile of one built generation.

    No product entry creates a search profile yet, so this writes the row the ``0007`` DDL
    defines - the schema stays the authority - and then publishes it through the product
    activation gate (capability snapshot + qualification evidence + generation state), which
    is the check a servable profile must pass. Search profiles are immutable: a rebuild
    publishes a new ``profile_id`` instead of editing the old row.

    A profile may only name a generation that *exists*: ``search_profiles.image_generation_id``
    is a foreign key into ``index_generations``. A run that confirmed no image at all - a scope
    with no indexable file, or one whose images the encoder refused - therefore has nothing to
    publish; that is returned as ``profile_id = None`` + ``reason`` instead of letting the
    foreign key fail, and the caller decides what the run's terminal state is (P4-02Y-I
    review B1).

    P4-Embedding-Arch changes exactly one thing: **a build for another space never moves the
    pointer**. The daily build of a new library (no active profile) and every incremental build
    of the space that is already served keep activating, which is the pre-existing behaviour;
    a *candidate* - a different provider or a different revision of one - only publishes its
    immutable profile row and waits for the controlled stopped-service selection.
    """
    from photo_search.search.profile import (
        DEFAULT_FUSION_CONFIG,
        SUPPORTED_FTS_GENERATION_ID,
        SUPPORTED_FTS_TOKENIZER_VERSION,
        activate_profile,
        active_profile_id,
        load_profile,
    )

    moment = int(catalog.now_ms() if now_ms is None else now_ms)
    if not generation_published(
        catalog, space_id=str(space_id), processor_id=str(spec.processor_id)
    ):
        return {
            "profile_id": None,
            "created": False,
            "activated": False,
            "readiness": None,
            "reason": "GENERATION_NOT_PUBLISHED",
            "active_profile_id": active_profile_id(catalog.connection),
        }
    identifier = str(profile_id or f"{PROFILE_ID_PREFIX}{generation_id}")
    created = False
    if load_profile(catalog, identifier) is None:
        with catalog.write() as connection:
            connection.execute(
                "INSERT INTO search_profiles(profile_id, embedding_processor_id, space_id, "
                "image_generation_id, query_preprocess_version, query_parser_version, "
                "fts_tokenizer_version, fts_generation_id, reranker_processor_id, "
                "fusion_config_json, runtime_package_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    identifier,
                    str(spec.processor_id),
                    str(space_id),
                    str(generation_id),
                    str(spec.envelope.get("query_preprocess_version") or "none-v1"),
                    PROFILE_QUERY_PARSER_VERSION,
                    SUPPORTED_FTS_TOKENIZER_VERSION,
                    SUPPORTED_FTS_GENERATION_ID,
                    None,
                    json.dumps(DEFAULT_FUSION_CONFIG, sort_keys=True),
                    str(spec.runtime_package_id),
                    moment,
                ),
            )
        created = True
    activated_id = active_profile_id(catalog.connection)
    if activated_id is None and not activate_if_unset:
        return {
            "profile_id": identifier,
            "created": created,
            "activated": False,
            "readiness": None,
            "reason": "CANDIDATE_ACTIVATION_DISABLED",
            "active_profile_id": None,
        }
    if activated_id is not None:
        activated_profile = load_profile(catalog, activated_id)
        served_space = None if activated_profile is None else str(activated_profile.space_id)
        if served_space != str(space_id):
            # A different space is being built. Its profile exists as an immutable candidate and
            # nothing else changes: the served model keeps serving until the operator selects the
            # candidate through the controlled stopped-service entry.
            return {
                "profile_id": identifier,
                "created": created,
                "activated": False,
                "readiness": None,
                "reason": "CANDIDATE_NOT_ACTIVATED",
                "active_profile_id": activated_id,
                "active_space_id": served_space,
                "candidate_space_id": str(space_id),
            }
    profile, changed, readiness = activate_profile(catalog, profile_id=identifier, now_ms=moment)
    return {
        "profile_id": str(profile.profile_id),
        "created": created,
        "activated": bool(changed),
        "readiness": readiness,
        "active_profile_id": active_profile_id(catalog.connection),
    }


def job_counts(catalog: Catalog, *, processor_id: str) -> dict[str, int]:
    """Per-state job counts of one processor (the build's own work queue)."""
    return {
        str(row["state"]): int(row["count"])
        for row in catalog.read_all(
            "SELECT state, COUNT(*) AS count FROM jobs WHERE processor_id = ? GROUP BY state "
            "ORDER BY state",
            (str(processor_id),),
        )
    }


def candidate_job_progress(
    connection: sqlite3.Connection, *, space_id: str, processor_id: str
) -> dict[str, Any]:
    """Classify candidate jobs against the current coverage scope in one read."""
    rows = connection.execute(
        "SELECT j.state, j.last_error_code, COUNT(*) AS count, "
        "(a.asset_id IS NOT NULL AND EXISTS (SELECT 1 FROM file_locations AS l "
        "WHERE l.asset_id = a.asset_id AND l.availability = 'PRESENT') "
        f"AND NOT EXISTS ({_CURRENT_VECTOR})) AS current "
        "FROM jobs AS j LEFT JOIN assets AS a ON a.asset_id = CAST(j.subject_id AS INTEGER) "
        "AND a.sha256 = j.input_revision "
        "WHERE j.subject_type = 'asset' AND j.task_type = ? AND j.processor_id = ? "
        "GROUP BY j.state, j.last_error_code, current",
        (str(space_id), generation_id_for(str(space_id), str(processor_id)),
         SEMANTIC_TASK_TYPE, str(processor_id)),
    )
    failed = pending = historical = 0
    errors: dict[str, int] = {}
    for row in rows:
        count = int(row["count"])
        refused = row["state"] in ("FAILED", "BLOCKED", "CANCELLED")
        if row["current"]:
            if refused:
                failed += count
            else:
                pending += count
            if row["last_error_code"]:
                code = str(row["last_error_code"])
                errors[code] = errors.get(code, 0) + count
        elif refused:
            historical += count
    return {
        "failed": failed, "pending": pending, "historical_failed": historical, "errors": errors,
    }


def generation_summary(catalog: Catalog, *, space_id: str, processor_id: str) -> dict[str, Any]:
    """The state of the generation this space/processor pair publishes into."""
    generation_id = generation_id_for(str(space_id), str(processor_id))
    row = catalog.read_one(
        "SELECT state, dimension, is_active FROM index_generations WHERE generation_id = ?",
        (generation_id,),
    )
    entries = catalog.read_all(
        "SELECT state, COUNT(*) AS count FROM index_entries WHERE generation_id = ? GROUP BY state",
        (generation_id,),
    )
    return {
        "generation_id": generation_id,
        "state": None if row is None else str(row["state"]),
        "dimension": None if row is None else int(row["dimension"]),
        "is_active": False if row is None else bool(row["is_active"]),
        "entries": {str(item["state"]): int(item["count"]) for item in entries},
    }


__all__ = [
    "ARTIFACT_ID_PREFIX",
    "ARTIFACT_REVISION",
    "DEFAULT_BUILD_LIMIT",
    "SEMANTIC_TASK_TYPE",
    "adapter_runtime_facts",
    "artifact_id_for",
    "build_index",
    "embedding_artifact",
    "enqueue_targets",
    "ensure_search_profile",
    "generation_published",
    "generation_summary",
    "image_eligibility",
    "job_counts",
    "record_runtime_evidence",
    "semantic_executor",
    "semantic_selection",
    "semantic_spec",
    "semantic_targets",
]
