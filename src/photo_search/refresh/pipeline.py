"""P4-02Y §6: the one-click library refresh, stage by stage.

The refresh is not a second scanner, indexer or processor. It is the *orchestration* of the
existing entries in the order a daily update needs them:

1. **fast scan** every requested source with :func:`photo_search.ingestion.scanner.execute_scan`
   in ``fast`` mode, which reuses every binding a previous complete scan already confirmed
   with a full SHA-256 and routes the change set as two bounded deltas;
2. **search projection catch-up** so new/renamed/missing filenames are searchable now;
3. **semantic confirmation of the content delta** - the only step that has to finish before
   the run may call itself ``SEARCH_READY``;
4. the **enrichment stages** (thumbnail, taken-time, GPS, place resolution, face, OCR) which
   consume the deltas only and are allowed to be slow, unavailable or partly failed.

Two rules are structural rather than incidental:

* no stage ever walks the whole library when it only has to work on the delta, and every
  stage's work set is bounded by the selector the processor already owns;
* ``SEARCH_READY`` is decided by *evidence* (projection queue empty + the content delta
  confirmed in the served generation), never by reaching a stage name.
"""

from __future__ import annotations

import hashlib
import logging
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from typing import Any

from photo_search.catalog.errors import (
    FORMAT_UNSUPPORTED,
    RUNTIME_CAPABILITY_UNAVAILABLE,
    CatalogError,
)
from photo_search.ingestion.scanner import (
    DEFAULT_OBSERVATION_BATCH,
    DELTA_LIMIT,
    SCAN_MODE_FAST,
    execute_scan,
)
from photo_search.jobs import queue as jobs
from photo_search.refresh.state import (
    STAGE_FAILED,
    STAGE_OK,
    STAGE_SKIPPED,
    STAGE_SKIPPED_NO_TARGETS,
    RefreshStatus,
)

#: The semantic selector's own bounded batch (the P4-02O default) and how many of them one
#: refresh may run before it reports the remaining work instead of holding the run forever.
SEMANTIC_BATCH_LIMIT = 5000
SEMANTIC_BATCH_CAP = 40
#: Search-projection catch-up: the P4-02V bounded catch-up, repeated until the durable queue
#: is empty. Every round is a short transaction, so a concurrent search is never blocked for
#: long; a round that cannot make progress stops and reports the lag it leaves.
PROJECTION_BATCH_SIZE = 500
PROJECTION_BATCHES_PER_ROUND = 8
PROJECTION_ROUND_CAP = 40
#: Per-stage cap of one refresh. A delta beyond it is reported as truncated and the rest is
#: left for the next refresh (the selectors are all resumable).
ENRICH_LIMIT = 5000
#: P4-02Y-I §5: the two run modes of ``POST /api/v1/library/refresh``. ``refresh`` is the
#: daily incremental pass of P4-02Y; ``build`` is the first build of a source, which walks
#: the *durable* backlog of the named sources in bounded pages until their semantic index is
#: complete instead of stopping at one bounded delta.
REFRESH_MODE_DAILY = "refresh"
REFRESH_MODE_BUILD = "build"
REFRESH_MODES = (REFRESH_MODE_DAILY, REFRESH_MODE_BUILD)
#: One bounded page of a build, and the defensive cap on how many pages/rounds one build may
#: spend on a single stage in one run. The cap is not a work budget - a 30 万 first build
#: needs ~60 semantic batches, and each enrichment stage ~60 pages - it only stops a stage
#: that keeps producing no durable progress.
BUILD_PAGE_SIZE = 5000
BUILD_ROUND_CAP = 10_000
MODEL_STAGE_SLOT_WAIT_SECONDS = 60.0
#: The frozen job task type of the image-text embedding processor (P2/P4 spelling).
SEMANTIC_TASK_TYPE = "image_embedding"


class _BackgroundModelSlotBusy(TimeoutError):
    pass


class _BackgroundModelSlotCancelled(Exception):
    pass


@contextmanager
def _background_model_slot(
    cancel_check: Callable[[], bool] | None = None,
    *, pause_control: Any | None = None, before_pause: Callable[[], None] | None = None,
) -> Iterable[None]:
    """Serialize refresh model load/encoding with face work and exclusive candidate builds."""
    from photo_search.runtime.background_slot import BackgroundSlotBusy, background_model_slot

    deadline = time.monotonic() + MODEL_STAGE_SLOT_WAIT_SECONDS
    while True:
        if pause_control is not None and pause_control.requested():
            paused_at = time.monotonic()
            if before_pause is not None:
                before_pause()
            pause_control.checkpoint()
            deadline += time.monotonic() - paused_at
        if cancel_check is not None and cancel_check():
            raise _BackgroundModelSlotCancelled
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _BackgroundModelSlotBusy(
                f"shared background model resources stayed busy for {MODEL_STAGE_SLOT_WAIT_SECONDS:.0f} seconds"
            )
        resources = ExitStack()
        try:
            resources.enter_context(background_model_slot(timeout=min(0.1, remaining)))
        except BackgroundSlotBusy:
            continue
        with resources:
            yield
        return


def _release_encoder_under_slot(
    release: Callable[[], None], cancel_check: Callable[[], bool] | None = None,
) -> None:
    if cancel_check is not None and cancel_check():
        # A foreground user may still own the slot. Keep the worker resident for
        # the next safe release rather than delaying cancellation or closing it in use.
        from photo_search.runtime.background_slot import BackgroundSlotBusy, background_model_slot
        with ExitStack() as resources:
            try:
                resources.enter_context(background_model_slot(timeout=0))
            except BackgroundSlotBusy:
                return
            release()
        return
    with ExitStack() as resources:
        try:
            resources.enter_context(_background_model_slot(cancel_check))
        except _BackgroundModelSlotCancelled:
            # The shared worker remains owned by the application for later cleanup.
            return
        release()


class _ClassificationOperation:
    """Reuse one non-nested context per operation in the hot classification path."""

    def __init__(self, status: Any, name: str) -> None:
        self.status = status
        self.name = name
        self.started = 0.0

    def __enter__(self) -> None:
        self.status.set_current_operation(self.name)
        self.started = time.monotonic()

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.status.set_current_operation(None)
        elapsed = time.monotonic() - self.started
        if elapsed >= 5.0:
            logging.getLogger(__name__).warning(
                "Slow classification operation %s: %.3fs", self.name, elapsed
            )


def _release_at_pause_boundary(
    pause_control: Any, release: Callable[[], None], cancel_check: Callable[[], bool] | None = None,
) -> None:
    """Release an idle worker now, or defer its release until a busy slot is free."""
    from photo_search.runtime.background_slot import BackgroundSlotBusy, background_model_slot

    with ExitStack() as held:
        try:
            held.enter_context(background_model_slot(timeout=0))
        except BackgroundSlotBusy:
            # Keep the registered release alive while paused. On wake it either runs
            # under the slot or follows the existing cancellation cleanup path.
            pause_control.checkpoint()
            try:
                held.enter_context(_background_model_slot(cancel_check, pause_control=pause_control))
            except _BackgroundModelSlotCancelled:
                # Registered release callbacks use the existing nonblocking cancel path.
                release()
                return
        release()


@contextmanager
def _semantic_task_slot(
    cancel_check: Callable[[], bool] | None,
    pause_control: Any | None,
    encoder_release: Callable[[], None] | None,
    on_wait: Callable[[], None],
    waiting_callback: Callable[[bool], None] | None = None,
) -> Iterable[None]:
    """Flush committed outbox work before waiting, then acquire before claim."""
    from photo_search.runtime.background_slot import (
        BackgroundSlotBusy,
        BackgroundSlotCancelled,
        background_model_slot,
    )

    with ExitStack() as resources:
        waiting = pause_control is not None and pause_control.requested()
        if not waiting:
            try:
                resources.enter_context(background_model_slot(cancel_check=cancel_check, timeout=0))
            except BackgroundSlotBusy:
                waiting = True
            except BackgroundSlotCancelled as error:
                raise _BackgroundModelSlotCancelled() from error
        if waiting:
            on_wait()
            def release_after_pause() -> None:
                if pause_control is not None and encoder_release is not None:
                    _release_at_pause_boundary(
                        pause_control, lambda: _release_encoder_under_slot(encoder_release, cancel_check),
                        cancel_check,
                    )

            release = release_after_pause if encoder_release else None
            def notify_waiting(value: bool) -> None:
                if waiting_callback is not None:
                    try:
                        waiting_callback(value)
                    except Exception:  # noqa: BLE001 - status must not block model access
                        logging.getLogger(__name__).exception("semantic waiting status update failed")
            notify_waiting(True)
            resources.enter_context(_background_model_slot(
                cancel_check, pause_control=pause_control, before_pause=release,
            ))
            notify_waiting(False)
        yield



def _validate_profile_worker(encoder: Any, facts: Mapping[str, Any], last: dict[str, Any] | None,
                             spec: Any) -> None:
    """Refuse a changed runtime before writing an immutable search profile."""
    from photo_search.catalog.errors import PROCESSOR_MISMATCH, RUNTIME_RESOLUTION_MISMATCH

    current = encoder.spec()
    if (str(current.processor_id) != str(spec.processor_id)
            or str(current.envelope.get("space_id")) != str(spec.envelope["space_id"])
            or int(current.envelope.get("dimension") or 0) != int(spec.envelope["dimension"])):
        raise CatalogError(PROCESSOR_MISMATCH, "semantic worker identity changed before profile publication")
    expected = None if last is None else last.get("_validated_runtime_facts")
    if expected is None:
        raise CatalogError(RUNTIME_RESOLUTION_MISMATCH, "no validated semantic runtime for profile publication")
    keys = ("runtime_package_id", "runtime_backend", "supported_devices", "supported_precisions",
            "resolved_device", "resolved_provider", "resolved_precision")
    if any(facts.get(key) != expected.get(key) for key in keys):
        raise CatalogError(RUNTIME_RESOLUTION_MISMATCH, "semantic runtime changed before profile publication")


def _model_slot_busy_stage(
    status: RefreshStatus, *, detail: dict[str, Any]
) -> dict[str, Any]:
    message = (
        "shared background model resources remained in use; semantic indexing was deferred. "
        "Run refresh again to continue the durable backlog."
    )
    status.note_error(stage="semantic", code="MODEL_RESOURCE_BUSY", message=message)
    return {"state": STAGE_FAILED, "reason": "BACKGROUND_MODEL_SLOT_BUSY", "message": message, **detail}


def resolve_face_profile(catalog: Any, *, source_ids: Sequence[int] | None,
                         requested: str | None) -> str:
    """Persist the choice before scanning; retry/restart cannot change the selected path."""
    import json
    key = "face_build_profile:" + json.dumps(sorted(set(source_ids or [])), separators=(",", ":"))
    if requested is None:
        row = catalog.read_one("SELECT value FROM metadata WHERE key=?", (key,))
        profile = str(row["value"]) if row is not None else "source_detail"
    else:
        profile = str(requested)
    if profile not in ("source_detail", "lightweight"):
        raise ValueError("unknown face profile")
    with catalog.write() as connection:
        connection.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) "
                           "DO UPDATE SET value=excluded.value", (key, profile))
    return profile


def refresh_library(
    service: Any,
    status: RefreshStatus,
    *,
    source_ids: Sequence[int] | None = None,
    batch_size: int = DEFAULT_OBSERVATION_BATCH,
    mode: str = REFRESH_MODE_DAILY,
    face_profile: str | None = None,
    encoder_factory: Callable[[], Any] | None = None,
    manifest_path: str | Path | None = None,
    device: str = "auto",
    device_policy: str = "cpu_allowed",
    enrich: bool = True,
    cancel_check: Callable[[], bool] | None = None,
    encoder_release: Callable[[], None] | None = None,
    pause_control: Any | None = None,
) -> dict[str, Any]:
    """Run one complete refresh and return the final status snapshot.

    ``service`` is the refresh's own :class:`~photo_search.ingestion.service.CatalogService`
    (one connection, one thread); the caller owns it. Every stage failure is *reported*: the
    run only ends as ``FAILED`` when the core search path itself could not be brought up to
    date, otherwise ``COMPLETE``/``PARTIAL_FAILED`` say exactly which enrichment is missing.

    ``mode`` selects between the P4-02Y daily pass (``refresh``, delta-driven and bounded by
    one round per stage) and the P4-02Y-I first build (``build``): the build keeps draining
    the *durable* backlog of the requested sources in bounded pages, so a 20-30 万 source
    cannot be left half-built by a delta or batch ceiling, and an interrupted build is
    continued by pressing the button again.
    """
    if mode not in REFRESH_MODES:
        raise ValueError(f"unknown refresh mode {mode!r}")
    build = mode == REFRESH_MODE_BUILD
    catalog = service.catalog
    face_profile = resolve_face_profile(catalog, source_ids=source_ids, requested=face_profile)
    status.set_face_profile(face_profile)
    started = time.perf_counter()
    content_delta: set[int] = set()
    location_delta: set[int] = set()
    overflow = False

    def absorb(target: set[int], values: Iterable[int]) -> bool:
        """Merge one scan's routing ids, bounded by the refresh-wide delta limit."""
        nonlocal overflow
        bounded = False
        for value in values:
            if len(target) >= DELTA_LIMIT:
                overflow = True
                bounded = True
                break
            target.add(int(value))
        return bounded

    def cancelled() -> dict[str, Any] | None:
        if pause_control is not None:
            pause_control.checkpoint()
        if cancel_check is None or not cancel_check():
            return None
        status.note_error(stage="refresh", code="CANCELLED", message="Refresh cancelled.")
        status.set_failed_stages(["cancelled"])
        status.finish(state="FAILED", elapsed_ms=_elapsed_ms(started))
        return status.snapshot()

    # ------------------------------------------------------------------ A. fast scan
    status.log_stage("scan", "START")
    status.set_state("SCANNING")
    global_root_fingerprint = None
    if source_ids is None:
        root_rows = catalog.read_all("SELECT source_id,root_path FROM source_roots ORDER BY source_id")
        requested = [int(row["source_id"]) for row in root_rows]
        if build:
            from photo_search.refresh import classification_checkpoint as durable_classification

            global_root_fingerprint = durable_classification.fingerprint_roots([list(row) for row in root_rows])
    else:
        requested = [int(value) for value in source_ids]
    status.set_counters(sources_requested=len(requested))
    status.set_activity(
        phase="scanning",
        detail="preparing_scan",
        completed=0,
        total=None,
        source_index=1 if requested else None,
        source_total=len(requested) or None,
    )
    failed_sources = 0
    for source_index, source_id in enumerate(requested, start=1):
        stopped = cancelled()
        if stopped is not None:
            return stopped
        status.set_activity(
            phase="scanning",
            detail="preparing_scan",
            completed=0,
            total=None,
            source_index=source_index,
            source_total=len(requested),
            source_id=source_id,
            cycle=f"scan:{source_index}",
        )

        def scan_progress(update: Mapping[str, Any]) -> None:
            status.set_activity(
                phase="scanning",
                detail=str(update.get("detail") or "listing_files"),
                completed=update.get("completed"),
                total=update.get("total"),
                source_index=source_index,
                source_total=len(requested),
                source_id=source_id,
                cycle=f"scan:{source_index}",
            )

        outcome = _scan_one(
            service,
            status,
            source_id=source_id,
            content_delta=content_delta,
            location_delta=location_delta,
            absorb=absorb,
            cancel_check=cancel_check,
            progress_callback=scan_progress,
            pause_control=pause_control,
        )
        if outcome is None:
            failed_sources += 1
            continue
        overflow = overflow or bool(outcome["delta_overflow"])
    if build:
        status.log_stage("scan", "DONE", counts={"sources_failed": failed_sources})
    # The following media preparation spans all selected sources.
    status.set_activity(phase="enrichment", detail="processing_images")
    stopped = cancelled()
    if stopped is not None:
        return stopped
    if overflow:
        content_delta.clear()
        location_delta.clear()
    scopes: list[int | None] = (
        [int(value) for value in requested] if requested else [None]
    )

    status.log_stage("live_photo", "START")
    status.set_activity(phase="enrichment", detail="processing_live_photos")
    # Discover derived Live Photo facts without creating ordinary video assets.
    from photo_search.refresh.live_photo import discover_apple_pairs, discover_google_jpegs
    # New and moved photos are examined immediately even if the rotating audit
    # cursor is far away. Chunk IDs to bound the indexed lookup and SQL arguments.
    priority_failures = 0
    if not build and not overflow:
        priority_ids = sorted(content_delta | location_delta)
        for start in range(0, len(priority_ids), 500):
            chunk = priority_ids[start:start + 500]
            for discover in (discover_google_jpegs, discover_apple_pairs):
                result = discover(catalog, scopes=scopes, build=True, target_ids=chunk,
                                  cancel_check=cancel_check, pause_control=pause_control)
                priority_failures += result["failed"]
                stopped = cancelled()
                if stopped is not None:
                    return stopped
    live_photo = discover_google_jpegs(
        catalog, scopes=scopes, build=build, cancel_check=cancel_check, pause_control=pause_control,
        progress_callback=lambda count: status.set_activity(
            phase="enrichment", detail="processing_live_photos", completed=count, cycle="live:google"),
    )
    live_photo["failed"] += priority_failures
    if priority_failures:
        live_photo["state"] = STAGE_FAILED
    apple_live = discover_apple_pairs(
        catalog, scopes=scopes, build=build, cancel_check=cancel_check, pause_control=pause_control,
        progress_callback=lambda count: status.set_activity(
            phase="enrichment", detail="processing_live_photos", completed=count, cycle="live:apple"),
    )
    live_photo["apple"] = apple_live
    live_photo["failed"] += apple_live["failed"]
    if apple_live["state"] == STAGE_FAILED:
        live_photo["state"] = STAGE_FAILED
    status.set_stage("live_photo", live_photo)
    stopped = cancelled()
    if stopped is not None:
        return stopped

    # Prepare bounded MP4 facts/posters before the semantic selector sees them.
    status.log_stage("video", "START")
    status.set_activity(phase="enrichment", detail="processing_video", completed=0)
    video = _video_stage(
        catalog, scopes=scopes, content_delta=content_delta, full=build or overflow,
        cancel_check=cancel_check, pause_control=pause_control,
        status=status if build or overflow else None,
    )
    status.set_stage("video", video)
    stopped = cancelled()
    if stopped is not None:
        return stopped

    # ------------------------------------------------- B. search projection catch-up
    status.set_state("INDEXING")
    status.log_stage("search_projection", "START")
    projection_cycle = f"semantic-prepare:{uuid.uuid4().hex}"
    status.set_activity(
        phase="semantic",
        detail="preparing_index",
        completed=0,
        total=None,
        cycle=projection_cycle,
    )
    projection = _catch_up_projection(
        catalog,
        cancel_check=cancel_check,
        round_cap=BUILD_ROUND_CAP if build else PROJECTION_ROUND_CAP,
        progress_callback=lambda count: status.set_activity(
            phase="semantic", detail="preparing_index", completed=count, cycle=projection_cycle),
        **({"pause_control": pause_control} if pause_control is not None else {}),
    )
    status.set_stage("search_projection", projection)
    stopped = cancelled()
    if stopped is not None:
        return stopped

    # ------------------------------------------------ C. semantic (the SEARCH_READY gate)
    if build:
        status.log_stage("semantic", "START")
        semantic = _semantic_build_stage(
            catalog,
            status,
            scopes=[None] if source_ids is None else scopes,
            content_delta=content_delta,
            delta_overflow=overflow,
            encoder_factory=encoder_factory,
            manifest_path=manifest_path,
            device=device,
            device_policy=device_policy,
            cancel_check=cancel_check,
            encoder_release=encoder_release,
            pause_control=pause_control,
            global_root_fingerprint=global_root_fingerprint,
        )
    else:
        semantic = _semantic_stage(
            catalog,
            status,
            content_delta=content_delta,
            delta_overflow=overflow,
            encoder_factory=encoder_factory,
            manifest_path=manifest_path,
            device=device,
            device_policy=device_policy,
            cancel_check=cancel_check,
            encoder_release=encoder_release,
        )
    status.set_stage("semantic", semantic)
    stopped = cancelled()
    if stopped is not None:
        return stopped

    # A refresh runs semantic, face and OCR as a serial model-family sequence. The
    # semantic stage normally releases its worker through ExitStack, but several
    # legitimate no-work paths return before constructing an encoder. In that case a
    # worker left resident by an earlier foreground search must still be released before
    # face/OCR opens another GPU family. The callback is idempotent.
    model_family_release_failed = False
    if enrich and encoder_release is not None:
        try:
            # Foreground may have recreated the shared worker after the semantic
            # stage; never close it while another thread is using the model slot.
            with _background_model_slot(cancel_check, pause_control=pause_control):
                encoder_release()
        except Exception as error:  # noqa: BLE001 - refuse the next family, do not leak ownership
            previous_semantic_reason = (
                semantic.get("reason") or semantic.get("code") or semantic.get("state")
            )
            status.note_error(
                stage="semantic",
                code=type(error).__name__,
                message="the semantic model worker could not be released before enrichment",
            )
            semantic = {
                **semantic,
                "state": STAGE_FAILED,
                "reason": "MODEL_RESOURCE_RELEASE_FAILED",
                "model_resource_release_error": type(error).__name__,
                "model_resource_release_previous_reason": previous_semantic_reason,
            }
            status.set_stage("semantic", semantic)
            model_family_release_failed = True

    search_ready, basis = _search_ready(projection, semantic, mode=mode)
    if search_ready:
        status.mark_search_ready(
            basis=basis, elapsed_ms=_elapsed_ms(started)
        )
    else:
        status.note_search_gate(basis=basis)

    # -------------------------------------------------------------- D..G. enrichment
    enrichment: dict[str, Any] = {}
    if enrich and not model_family_release_failed:
        status.set_state("ENRICHING")
        status.set_activity(
            phase="enrichment",
            detail="preparing_enrichment",
            completed=0,
            total=len(content_delta) or None,
            cycle=f"enrichment-prepare:{uuid.uuid4().hex}",
        )
        enrichment = _enrichment_stages(
            service,
            status,
            mode=mode,
            face_profile=face_profile,
            scopes=scopes,
            content_delta=content_delta,
            location_delta=location_delta,
            delta_overflow=overflow,
            encoder_factory=encoder_factory,
            manifest_path=manifest_path,
            device=device,
            device_policy=device_policy,
            cancel_check=cancel_check,
            pause_control=pause_control,
            encoder_release=encoder_release,
        )

    stopped = cancelled()
    if stopped is not None:
        return stopped

    status.set_activity(phase="enrichment", detail="final_checks")
    failures = [
        name
        for name, payload in {**semantic_as_stage(semantic), **enrichment}.items()
        if str(payload.get("state")) == STAGE_FAILED
    ]
    if video["failed_assets"]:
        failures.append("video")
    if live_photo["failed"]:
        failures.append("live_photo")
    if max(int(semantic.get("failed_assets", 0)), int(semantic.get("backlog_failed", 0))) > 0:
        # Content the encoder was handed and refused is reported as a partial failure: the
        # rest of the library is searchable, and the durable failure remains visible.
        failures.append("semantic-content")
    if mode == REFRESH_MODE_BUILD and not search_ready and str(basis) in (
        "semantic-backlog",
        "semantic-confirmed-nothing",
    ):
        # A build that ran out of its bounded rounds, or one whose images could not be
        # encoded at all, is *not* a failure of the library and not a partial success either:
        # the core search path is simply not up to date yet. The run ends as FAILED (there is
        # no "incomplete" state in the frozen vocabulary) but names the reason, so the card can
        # say "还有 N 项语义索引待处理，可再次点击继续" or "N 张图片无法编码" instead of the
        # same word as a broken scan (P4-02Y-I review B1/F1).
        failures.append(str(basis))
    if mode == REFRESH_MODE_BUILD and not search_ready:
        # A build has one job: bring the named sources up to a searchable state. A run that did
        # not get there is FAILED, and ``failed_stages`` names why - "semantic-backlog" for a
        # bounded run that still has durable work left (press the button again to continue),
        # an unavailable semantic channel, or content the encoder refused. The P4-02Y daily
        # precedence below is deliberately left exactly as it was reviewed.
        final = "FAILED"
    elif failures:
        final = "PARTIAL_FAILED"
    elif not search_ready:
        final = "FAILED"
    else:
        final = "COMPLETE"
    status.set_failed_stages(failures)
    status.finish(state=final, elapsed_ms=_elapsed_ms(started))
    return status.snapshot()


def semantic_as_stage(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """One entry so a failed *core* stage is reported with the enrichment failures."""
    return {"semantic": payload}


def _video_stage(
    catalog: Any, *, scopes: Sequence[int | None], content_delta: set[int], full: bool,
    cancel_check: Callable[[], bool] | None, pause_control: Any | None,
    status: RefreshStatus | None = None,
) -> dict[str, Any]:
    from photo_search.media.video import VideoProcessCancelled
    from photo_search.media.video_processing import prepare_asset

    counts = {"READY": 0, "REUSED": 0, "UNSUPPORTED": 0, "NO_POSTER": 0, "FAILED": 0,
              "RUNTIME_MISSING": 0, "SKIPPED": 0}

    def stopped() -> bool:
        return bool((cancel_check and cancel_check()) or (pause_control and pause_control.requested()))

    def process(asset_id: int, selected_scopes: Sequence[int | None]) -> bool:
        while True:
            if cancel_check and cancel_check():
                return False
            if pause_control is not None:
                pause_control.checkpoint()
            try:
                result = prepare_asset(catalog, asset_id, source_ids=selected_scopes, cancelled=stopped)
            except VideoProcessCancelled:
                if cancel_check and cancel_check():
                    return False
                if pause_control is not None:
                    pause_control.checkpoint()
                    continue
                return False
            counts[result] += 1
            processed = sum(counts.values())
            if status is not None and processed % 32 == 0:
                status.set_activity(phase="enrichment", detail="processing_video",
                                    completed=processed, rate_count=processed)
            return True

    if not full:
        for asset_id in sorted(content_delta):
            if not process(asset_id, scopes):
                return {"state": STAGE_FAILED, "reason": "CANCELLED", "failed_assets": 0, **counts}
        # A prior failed probe/poster may have no content delta on the next fast
        # scan. Retry a bounded page of unfinished media without re-decoding ready ones.
        from photo_search.media.cache import MediaCache
        from photo_search.media.video import (
            POSTER_PROCESSOR_ID,
            recorded_capture_time_valid,
        )
        from photo_search.media.video_processing import POSTER_SPEC

        for scope in scopes:
            source_filter = " AND l.source_id=?" if scope is not None else ""
            index = "idx_file_locations_present_source_asset" if scope is not None else "idx_file_locations_present_asset"
            key = f"video_retry_cursor:{scope if scope is not None else 'all'}"
            saved = catalog.read_one("SELECT value FROM metadata WHERE key=?", (key,))
            try:
                cursor = max(0, int(saved["value"])) if saved is not None else 0
            except (TypeError, ValueError):
                cursor = 0

            def retry_page(after: int) -> list[Any]:
                parameters = (() if scope is None else (int(scope),)) + (after, POSTER_PROCESSOR_ID, max(1, BUILD_PAGE_SIZE // 2))
                return catalog.read_all(
                    f"SELECT DISTINCT l.asset_id FROM file_locations l INDEXED BY {index} "
                    "JOIN assets a ON a.asset_id=l.asset_id WHERE l.availability='PRESENT' "
                    f"{source_filter} AND l.asset_id>? AND LOWER(SUBSTR(l.relative_path,-4))='.mp4' "
                    "AND NOT EXISTS (SELECT 1 FROM asset_video_metadata v WHERE v.asset_id=a.asset_id "
                    "AND v.input_revision=a.sha256 AND v.processor_id=? "
                    "AND (v.probe_status='UNSUPPORTED' OR (v.probe_status='READY' AND v.poster_time_ms IS NOT NULL))) "
                    "ORDER BY l.asset_id LIMIT ?", parameters,
                )

            rows = retry_page(cursor)
            if not rows and cursor:
                rows = retry_page(0)
            last_processed = 0
            cancelled = False
            for row in rows:
                asset_id = int(row["asset_id"])
                if asset_id not in content_delta and not process(asset_id, [scope]):
                    cancelled = True
                    break
                last_processed = asset_id
            if last_processed:
                with catalog.write() as connection:
                    connection.execute(
                        "INSERT INTO metadata(key,value) VALUES(?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, str(last_processed)),
                    )
            if cancelled:
                return {"state": STAGE_FAILED, "reason": "CANCELLED", "failed_assets": 0, **counts}

            # READY facts may outlive a deleted poster cache.
            # Audit a rotating share of the same page budget, never decode on GET.
            audit_limit = max(0, BUILD_PAGE_SIZE - len(rows))
            audit_key = f"video_cache_audit_cursor:{scope if scope is not None else 'all'}"
            saved = catalog.read_one("SELECT value FROM metadata WHERE key=?", (audit_key,))
            try:
                audit_cursor = max(0, int(saved["value"])) if saved is not None else 0
            except (TypeError, ValueError):
                audit_cursor = 0

            def audit_page(after: int) -> list[Any]:
                parameters = (() if scope is None else (int(scope),)) + (after, POSTER_PROCESSOR_ID, audit_limit)
                return catalog.read_all(
                    f"SELECT DISTINCT l.asset_id,a.sha256,v.time_source,v.capture_time_raw,"
                    f"v.capture_time_sort,v.timezone_offset,v.probe_status, "
                    "(SELECT value FROM metadata WHERE key='video_beijing_time_rules_version') AS video_rules_version "
                    f"FROM file_locations l INDEXED BY {index} "
                    "JOIN assets a ON a.asset_id=l.asset_id "
                    "JOIN asset_video_metadata v ON v.asset_id=a.asset_id AND v.input_revision=a.sha256 "
                    "WHERE l.availability='PRESENT' "
                    f"{source_filter} AND l.asset_id>? AND LOWER(SUBSTR(l.relative_path,-4))='.mp4' "
                    "AND v.processor_id=? AND (v.probe_status='UNSUPPORTED' OR "
                    "(v.probe_status='READY' AND v.poster_time_ms IS NOT NULL)) "
                    "ORDER BY l.asset_id LIMIT ?", parameters,
                )

            audit_rows = audit_page(audit_cursor) if audit_limit else []
            if not audit_rows and audit_cursor and audit_limit:
                audit_rows = audit_page(0)
            cache = MediaCache.open(catalog.data_root) if audit_rows else None
            last_checked = 0
            for row in audit_rows:
                if cancel_check and cancel_check():
                    cancelled = True
                    break
                if pause_control is not None:
                    pause_control.checkpoint()
                asset_id = int(row["asset_id"])
                poster = cache.artifact_path(spec=POSTER_SPEC, sha256=str(row["sha256"]))
                invalid_time = (row["time_source"] == "VIDEO_CONTAINER" and not recorded_capture_time_valid(
                    row["capture_time_raw"], row["capture_time_sort"], row["timezone_offset"]))
                if invalid_time and row["video_rules_version"] is None:
                    # The historical pass will repair or demote this fact without
                    # probing the file; defer ordinary invalid-fact audit until then.
                    invalid_time = False
                missing_poster = row["probe_status"] == "READY" and not cache.is_published(poster)
                if (missing_poster or invalid_time) and asset_id not in content_delta:
                    if not process(asset_id, [scope]):
                        cancelled = True
                        break
                last_checked = asset_id
            if last_checked:
                with catalog.write() as connection:
                    connection.execute(
                        "INSERT INTO metadata(key,value) VALUES(?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (audit_key, str(last_checked)),
                    )
            if cancelled:
                return {"state": STAGE_FAILED, "reason": "CANCELLED", "failed_assets": 0, **counts}
    else:
        for scope in scopes:
            cursor = 0
            while True:
                source_filter = " AND l.source_id=?" if scope is not None else ""
                index = "idx_file_locations_present_source_asset" if scope is not None else "idx_file_locations_present_asset"
                parameters = (() if scope is None else (int(scope),)) + (cursor, BUILD_PAGE_SIZE)
                rows = catalog.read_all(
                    f"SELECT DISTINCT l.asset_id FROM file_locations l INDEXED BY {index} "
                    "WHERE l.availability='PRESENT' AND l.asset_id IS NOT NULL "
                    f"{source_filter} AND l.asset_id>? AND LOWER(SUBSTR(l.relative_path,-4))='.mp4' "
                    "ORDER BY l.asset_id LIMIT ?", parameters,
                )
                if not rows:
                    break
                for row in rows:
                    cursor = int(row["asset_id"])
                    if not process(cursor, [scope]):
                        return {"state": STAGE_FAILED, "reason": "CANCELLED", "failed_assets": 0, **counts}
                if len(rows) < BUILD_PAGE_SIZE:
                    break
    failed = counts["FAILED"] + counts["RUNTIME_MISSING"] + counts["NO_POSTER"]
    return {"state": STAGE_FAILED if failed else STAGE_OK, "failed_assets": failed, **counts}


# ------------------------------------------------------------------------------- scanning
def _scan_one(
    service: Any,
    status: RefreshStatus,
    *,
    source_id: int,
    content_delta: set[int],
    location_delta: set[int],
    absorb: Callable[[set[int], Iterable[int]], bool],
    cancel_check: Callable[[], bool] | None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    pause_control: Any | None = None,
) -> dict[str, Any] | None:
    """Fast-scan one source; a source that cannot be read must not stop the others."""
    started = time.perf_counter()
    try:
        outcome = execute_scan(
            service,
            int(source_id),
            mode=SCAN_MODE_FAST,
            cancel_check=cancel_check,
            progress_callback=progress_callback,
            **({"pause_control": pause_control} if pause_control is not None else {}),
        )
    except CatalogError as error:
        if pause_control is not None:
            from photo_search.ingestion.scanner import SUBMISSION_ERROR_CODES

            if error.code in SUBMISSION_ERROR_CODES:
                raise
        status.add_source(
            {
                "source_id": int(source_id),
                "state": "FAILED",
                "code": str(error.code),
                "message": str(error.message)[:200],
                "elapsed_ms": _elapsed_ms(started),
            }
        )
        status.note_error(
            stage="scan",
            code=str(error.code),
            message=str(error.message)[:200],
            source_id=int(source_id),
        )
        status.add_counters(sources_failed=1)
        return None
    payload = outcome.as_dict()
    content_ids, location_ids = outcome.deltas()
    absorb(content_delta, content_ids)
    absorb(location_delta, location_ids)
    counters = {
        key: payload[key]
        for key in (
            "enumerated",
            "unchanged_reused",
            "hash_targets",
            "hash_bytes",
            "new_assets",
            "rebound_assets",
            "locations_added",
            "locations_missing",
            "content_delta_count",
            "location_delta_count",
        )
    }
    status.add_counters(sources_scanned=1, **counters)
    status.add_counters(scan_ms=int(payload["enumeration_ms"]) + int(payload["processing_ms"]))
    status.add_source(
        {
            "source_id": int(source_id),
            "state": "SCANNED",
            "scan_id": int(payload["scan_id"]),
            "elapsed_ms": _elapsed_ms(started),
            **counters,
            "delta_overflow": bool(payload["delta_overflow"]),
        }
    )
    return payload


# ---------------------------------------------------------------------- search projection
def _catch_up_projection(
    catalog: Any,
    *,
    cancel_check: Callable[[], bool] | None,
    round_cap: int = PROJECTION_ROUND_CAP,
    pause_control: Any | None = None,
    progress_callback: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """Derive the search documents of the queued assets until the durable queue is empty."""
    from photo_search.search import documents

    processed = written = rounds = deferred = 0
    state = "SYNCED"
    for _ in range(max(int(round_cap), 1)):
        if pause_control is not None:
            pause_control.checkpoint()
        if cancel_check is not None and cancel_check():
            state = "CANCELLED"
            break
        def before_projection_batch() -> bool:
            if pause_control is not None and pause_control.requested():
                pause_control.checkpoint()
            return cancel_check is None or not cancel_check()

        result = documents.catch_up(
            catalog,
            batches=PROJECTION_BATCHES_PER_ROUND,
            batch_size=PROJECTION_BATCH_SIZE,
            **({"before_batch": before_projection_batch} if pause_control is not None else {}),
        )
        # A busy refusal can end the round without reaching another batch callback.
        if pause_control is not None and pause_control.requested():
            pause_control.checkpoint()
        processed += int(result["processed"])
        written += int(result["written"])
        deferred += int(result["deferred_batches"])
        rounds += 1
        if progress_callback is not None and int(result["processed"]) > 0:
            progress_callback(processed)
        state = str(result["state"])
        if cancel_check is not None and cancel_check():
            state = "CANCELLED"
            break
        if state == "SYNCED":
            break
        if int(result["processed"]) == 0:
            # LAGGING with nothing applied: the writer lock belongs to someone else right
            # now. Stop here, keep the durable queue, and let the caller see the lag.
            break
        if cancel_check is not None and cancel_check():
            state = "CANCELLED"
            break
    remaining = documents.queue_depth(catalog.connection)
    return {
        "state": state,
        "processed": processed,
        "written": written,
        "remaining": remaining,
        "rounds": rounds,
        "deferred_batches": deferred,
    }


# ------------------------------------------------------------------ semantic (core gate)
def _semantic_stage(
    catalog: Any,
    status: RefreshStatus,
    *,
    content_delta: set[int],
    delta_overflow: bool,
    encoder_factory: Callable[[], Any] | None,
    manifest_path: str | Path | None,
    device: str,
    device_policy: str,
    cancel_check: Callable[[], bool] | None,
    encoder_release: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Confirm the content delta in the served semantic generation.

    The step is skipped *without loading a model* when the pinned manifest shows that nothing
    is pending for the served generation - which is what makes a no-op refresh cost no AI
    work at all. ``targets``/``encoded`` are reported so the acceptance evidence can show a
    zero.
    """
    from photo_search.indexing import semantic
    from photo_search.search import profile as profile_module

    if manifest_path is None:
        return {
            "state": STAGE_SKIPPED,
            "reason": "MANIFEST_UNCONFIGURED",
            "targets": 0,
            "encoded": 0,
            "batches": 0,
            **_content_report(catalog, None, content_delta, None),
        }
    spec = semantic.semantic_spec(manifest_path, {}, device_policy=device_policy)
    derived_space = str(spec.envelope["space_id"])
    derived_generation = _generation_for(str(spec.processor_id), derived_space)
    served = _served_generation(catalog, profile_module, derived_space, derived_generation)
    if served is None:
        return {
            "state": STAGE_SKIPPED,
            "reason": "ACTIVE_PROFILE_SPACE_MISMATCH",
            "space_id": derived_space,
            "generation_id": derived_generation,
            "active_space_id": _active_profile_space(catalog, profile_module),
            "targets": 0,
            "encoded": 0,
            "batches": 0,
            **_content_report(catalog, derived_space, content_delta, spec),
        }
    space_id, generation_id = served
    semantic_cycle = f"semantic:{space_id}"
    report = _content_report(catalog, space_id, content_delta, spec)
    required = report["required"]
    status.set_activity(phase="semantic", detail="classifying_images", completed=0,
                        cycle=semantic_cycle, rate_count=0)
    selection = semantic.semantic_selection(
        catalog,
        space_id=space_id,
        processor_id=str(spec.processor_id),
        limit=SEMANTIC_BATCH_LIMIT,
        retry_failed=False,
        cancel_check=cancel_check,
        progress_callback=lambda checked, candidates, excluded: status.set_activity(
            phase="semantic", detail="classifying_images", completed=checked,
            cycle=semantic_cycle, candidates=candidates, excluded=excluded, rate_count=checked,
        ),
    )
    if cancel_check is not None and cancel_check():
        return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": 0,
                "encoded": 0, "batches": 0, **report}
    targets = len(selection["targets"])
    if targets == 0 and bool(selection["coverage_complete"]):
        published = semantic.generation_published(
            catalog, space_id=space_id, processor_id=str(spec.processor_id)
        )
        if not published:
            backlog = _backlog_report(catalog, space_id, str(spec.processor_id), [None])
            if backlog["backlog_total"]:
                return {
                    "state": STAGE_SKIPPED, "reason": "GENERATION_NOT_PUBLISHED",
                    "space_id": space_id, "generation_id": generation_id,
                    "targets": 0, "encoded": 0, "batches": 0, **report, **backlog,
                }
        # A published generation without an active profile needs a zero-target
        # build to record current runtime evidence and retry profile activation.
        if not published or profile_module.active_profile_id(catalog.connection) is not None:
            return {
                "state": STAGE_SKIPPED_NO_TARGETS,
                "space_id": space_id, "generation_id": generation_id,
                "targets": 0, "encoded": 0, "batches": 0, "required": required, **report,
            }
    if encoder_factory is None:
        return {
            "state": STAGE_SKIPPED,
            "reason": "MODEL_UNAVAILABLE",
            "space_id": space_id,
            "generation_id": generation_id,
            "targets": targets,
            "encoded": 0,
            "batches": 0,
            **_content_report(catalog, space_id, content_delta, spec),
        }
    initial_backlog = _backlog_report(catalog, space_id, str(spec.processor_id), [None])
    semantic_total = initial_backlog["backlog_total"]
    semantic_completed = initial_backlog["backlog_confirmed"]
    try:
        status.set_activity(
            phase="semantic",
            detail="waiting_model",
            completed=semantic_completed,
            total=semantic_total,
            waiting_reason="MODEL_RESOURCE",
            cycle=semantic_cycle,
            mark_progress=False,
        )
        with ExitStack() as resources:
            status.set_activity(
                phase="semantic",
                detail="loading_model",
                completed=semantic_completed,
                total=semantic_total,
                cycle=semantic_cycle,
                mark_progress=False,
            )
            try:
                with _background_model_slot(cancel_check):
                    encoder = encoder_factory()
            except (_BackgroundModelSlotBusy, _BackgroundModelSlotCancelled):
                raise
            except Exception as error:  # noqa: BLE001 - an unusable model is a reported skip
                status.note_error(
                    stage="semantic",
                    code=RUNTIME_CAPABILITY_UNAVAILABLE,
                    message=f"the image encoder could not be loaded ({type(error).__name__})",
                )
                return {
                    "state": STAGE_SKIPPED,
                    "reason": "MODEL_LOAD_FAILED",
                    "space_id": space_id,
                    "generation_id": generation_id,
                    "targets": targets,
                    "encoded": 0,
                    "batches": 0,
                    **_content_report(catalog, space_id, content_delta, spec),
                }
            if encoder_release is not None:
                resources.callback(_release_encoder_under_slot, encoder_release, cancel_check)
            batches = 0
            encoded = 0
            processed = 0
            run_confirmed = 0
            confirmed_incomplete = False
            backlog = initial_backlog
            cursor = 0
            last: dict[str, Any] | None = None
            status.set_activity(
                phase="semantic",
                detail="encoding_images",
                completed=semantic_completed,
                total=semantic_total,
                cycle=semantic_cycle,
                processed=0, run_confirmed=0, rate_count=0,
                pending=backlog["backlog_pending"], failed=backlog["backlog_failed"],
            )
            try:
                while batches < SEMANTIC_BATCH_CAP:
                    processed_before = processed
                    batch_progress = {"done": 0, "total": 0}

                    def on_encoding_progress(kind: str, count: int, batch_total: int) -> None:
                        if kind == "processed":
                            batch_progress["done"] = count
                        batch_progress["total"] = batch_total
                        done = processed_before + count - (1 if kind == "processing" else 0)
                        status.set_activity(
                            phase="semantic", detail="encoding_images",
                            completed=semantic_completed, total=semantic_total, cycle=semantic_cycle,
                            processed=done, run_confirmed=run_confirmed, rate_count=done,
                            confirmed_incomplete=confirmed_incomplete,
                            pending=backlog["backlog_pending"], failed=backlog["backlog_failed"],
                            current_task=count if kind == "processing" else 0,
                            batch_total=batch_total, work_state=kind,
                            waiting_reason="MODEL_RESOURCE" if kind == "waiting" else None,
                            mark_progress=kind == "processed",
                        )

                    status.set_activity(phase="semantic", detail="rechecking_images", completed=0,
                                        cycle=semantic_cycle, mark_progress=False)
                    payload = semantic.build_index(
                        catalog,
                        encoder=encoder,
                        manifest_path=manifest_path,
                        expected_space_id=space_id,
                        expected_processor_id=str(spec.processor_id),
                        limit=SEMANTIC_BATCH_LIMIT,
                        device=device,
                        device_policy=device_policy,
                        worker_id="library-refresh",
                        after_asset_id=cursor,
                        task_access=lambda flush: _semantic_task_slot(
                            cancel_check, None, encoder_release, flush,
                            waiting_callback=lambda waiting: on_encoding_progress(
                                "waiting" if waiting else "resumed",
                                batch_progress["done"], batch_progress["total"],
                            ),
                        ),
                        task_encoder_factory=encoder_factory,
                        progress_callback=on_encoding_progress,
                        selection_cancel=cancel_check,
                        selection_progress=lambda checked, candidates, excluded: status.set_activity(
                            phase="semantic", detail="rechecking_images", completed=checked,
                            candidates=candidates, excluded=excluded, cycle=semantic_cycle,
                        ),
                    )
                    processed += int(payload["run"]["steps"])
                    if payload.get("confirmed_targets") is None:
                        confirmed_incomplete = True
                    else:
                        run_confirmed += int(payload["confirmed_targets"])
                    cursor = int(payload["after_asset_id"])
                    batches += 1
                    encoded += int(payload["targets"])
                    backlog = _backlog_report(catalog, space_id, str(spec.processor_id), [None])
                    semantic_total = backlog["backlog_total"]
                    semantic_completed = backlog["backlog_confirmed"]
                    status.set_activity(
                        phase="semantic",
                        detail="encoding_images",
                        completed=semantic_completed,
                        total=semantic_total,
                        cycle=semantic_cycle,
                        processed=processed, run_confirmed=run_confirmed, rate_count=processed,
                        confirmed_incomplete=confirmed_incomplete,
                        pending=backlog["backlog_pending"], failed=backlog["backlog_failed"],
                        work_state="batch_complete",
                    )
                    last = payload
                    if bool(payload["coverage_complete"]) or int(payload["targets"]) == 0:
                        break
                    if cancel_check is not None and cancel_check():
                        break
                # A run that confirmed nothing into a space which has never been published leaves no
                # generation row for a profile to point at. That is not "up to date": this build has
                # no image index to serve at all, so the stage reports it instead of letting the
                # activation foreign key fail or claiming a searchable library (P4-02Y-I review B1).
                published = semantic.generation_published(
                    catalog, space_id=space_id, processor_id=str(spec.processor_id)
                )
                if published:
                    with _background_model_slot(cancel_check):
                        encoder = encoder_factory()
                        if encoder is None:
                            raise CatalogError(RUNTIME_CAPABILITY_UNAVAILABLE, "semantic encoder is unavailable")
                        live_facts = semantic.adapter_runtime_facts(encoder)
                        _validate_profile_worker(encoder, live_facts, last, spec)
                    live_spec = semantic.semantic_spec(
                        manifest_path, live_facts, device_policy=device_policy,
                    )
                    profile = semantic.ensure_search_profile(
                        catalog,
                        live_spec,
                        space_id=space_id,
                        generation_id=(
                            str(last["generation"]["generation_id"]) if last else generation_id
                        ),
                    )
                else:
                    profile = {
                        "profile_id": None,
                        "activated": False,
                        "reason": "GENERATION_NOT_PUBLISHED",
                    }
            except CatalogError as error:
                status.note_error(
                    stage="semantic", code=str(error.code), message=str(error.message)[:200]
                )
                return {
                    "state": STAGE_FAILED,
                    "code": str(error.code),
                    "space_id": space_id,
                    "generation_id": generation_id,
                    "targets": targets,
                    "encoded": encoded,
                    "batches": batches,
                    **_content_report(catalog, space_id, content_delta, spec),
                }
            if not published:
                return {
                    "state": STAGE_SKIPPED,
                    "reason": "GENERATION_NOT_PUBLISHED",
                    "space_id": space_id,
                    "generation_id": generation_id,
                    "targets": targets,
                    "encoded": encoded,
                    "batches": batches,
                    "profile": None,
                    "profile_activated": False,
                    **_content_report(catalog, space_id, content_delta, spec),
                    "delta_overflow": bool(delta_overflow),
                }
            return {
                "state": STAGE_OK,
                "space_id": space_id,
                "generation_id": generation_id,
                "targets": targets,
                "encoded": encoded,
                "batches": batches,
                "coverage_complete": bool(last["coverage_complete"]) if last else False,
                "profile": profile["profile_id"],
                "profile_activated": bool(profile["activated"]),
                "profile_reason": profile.get("reason"),
                **_content_report(catalog, space_id, content_delta, spec),
                "delta_overflow": bool(delta_overflow),
            }

    except _BackgroundModelSlotBusy:
        return _model_slot_busy_stage(
            status,
            detail={
                "space_id": space_id,
                "generation_id": generation_id,
                "targets": targets,
                "encoded": 0,
                "batches": 0,
                "required": required,
                **_content_report(catalog, space_id, content_delta, spec),
            },
        )
    except _BackgroundModelSlotCancelled:
        return {
            "state": STAGE_SKIPPED,
            "reason": "CANCELLED",
            "space_id": space_id,
            "generation_id": generation_id,
            "targets": targets,
            "encoded": 0,
            "batches": 0,
            "required": required,
            **_content_report(catalog, space_id, content_delta, spec),
        }


def _generation_for(processor_id: str, space_id: str) -> str:
    from photo_search.artifacts.store import generation_id_for

    return generation_id_for(space_id, processor_id)


def _semantic_build_stage(
    catalog: Any,
    status: RefreshStatus,
    *,
    scopes: Sequence[int | None],
    content_delta: set[int],
    delta_overflow: bool,
    encoder_factory: Callable[[], Any] | None,
    manifest_path: str | Path | None,
    device: str,
    device_policy: str,
    cancel_check: Callable[[], bool] | None,
    encoder_release: Callable[[], None] | None = None,
    pause_control: Any | None = None,
    global_root_fingerprint: str | None = None,
) -> dict[str, Any]:
    # Keep a successfully preloaded worker owned until execution takes over,
    # including cancellation or failure during classification.
    with ExitStack() as preflight_resources:
        return _semantic_build_stage_impl(
            catalog, status, scopes=scopes, content_delta=content_delta,
            delta_overflow=delta_overflow, encoder_factory=encoder_factory,
            manifest_path=manifest_path, device=device, device_policy=device_policy,
            cancel_check=cancel_check, encoder_release=encoder_release,
            pause_control=pause_control, preflight_resources=preflight_resources,
            global_root_fingerprint=global_root_fingerprint,
        )


def _semantic_build_stage_impl(
    catalog: Any,
    status: RefreshStatus,
    *,
    scopes: Sequence[int | None],
    content_delta: set[int],
    delta_overflow: bool,
    encoder_factory: Callable[[], Any] | None,
    manifest_path: str | Path | None,
    device: str,
    device_policy: str,
    cancel_check: Callable[[], bool] | None,
    encoder_release: Callable[[], None] | None = None,
    pause_control: Any | None = None,
    preflight_resources: ExitStack,
    global_root_fingerprint: str | None = None,
) -> dict[str, Any]:
    """First build of a source: classify the scope, then encode it in bounded batches.

    Two bounded phases, both driven by durable state rather than by this run's delta:

    1. **classify** - page through the scope with the existing selector and let it *enqueue*
       the jobs of every image it accepts. This is what makes the source card's denominator
       exact early ("183 500 / 231 420") and what keeps a document or a video out of it;
    2. **encode** - call the existing :func:`photo_search.indexing.semantic.build_index` in
       its own bounded batches. Advance past refused photos so later assets can still be
       built, and report any remaining work at the round, cancellation or resource boundary.

    ``SEARCH_READY`` is decided afterwards from the same durable backlog, never from the
    in-memory delta, so a 20-30 万 first build cannot be declared searchable after one batch.
    """
    from photo_search.indexing import semantic
    from photo_search.search import profile as profile_module

    if manifest_path is None:
        active_id = profile_module.active_profile_id(catalog.connection)
        message = (
            "the active SearchProfile model is unavailable; its installed manifest is required"
            if active_id is not None
            else "the default model qwen3-vl-embedding-2b is unavailable; install its ordinary provider manifest and weights"
        )
        status.note_error(stage="semantic", code="EMBEDDING_MODEL_UNAVAILABLE", message=message)
        return {
            "state": STAGE_FAILED,
            "reason": "EMBEDDING_MODEL_UNAVAILABLE",
            "message": message,
            "mode": REFRESH_MODE_BUILD,
            "scopes": [None if scope is None else int(scope) for scope in scopes],
            "classified": 0,
            "targets": 0,
            "encoded": 0,
            "batches": 0,
            "pages": 0,
            **_backlog_report(catalog, None, None, scopes),
        }
    spec = semantic.semantic_spec(manifest_path, {}, device_policy=device_policy)
    derived_space = str(spec.envelope["space_id"])
    processor_id = str(spec.processor_id)
    derived_generation = _generation_for(processor_id, derived_space)
    served = _served_generation(catalog, profile_module, derived_space, derived_generation)
    if served is None:
        return {
            "state": STAGE_SKIPPED,
            "reason": "ACTIVE_PROFILE_SPACE_MISMATCH",
            "mode": REFRESH_MODE_BUILD,
            "scopes": [None if scope is None else int(scope) for scope in scopes],
            "space_id": derived_space,
            "generation_id": derived_generation,
            "active_space_id": _active_profile_space(catalog, profile_module),
            "classified": 0,
            "targets": 0,
            "encoded": 0,
            "batches": 0,
            "pages": 0,
            **_backlog_report(catalog, derived_space, processor_id, scopes),
        }
    space_id, generation_id = served
    semantic_cycle = f"semantic-build:{space_id}"
    try:
        # Refuse orphan reuse before classification writes jobs/outbox rows or marks the
        # source as built. build_index repeats the same check immediately before its writes.
        semantic.refuse_orphan_generation_table(
            catalog, space_id=space_id, processor_id=processor_id
        )
    except CatalogError as error:
        status.note_error(stage="semantic", code=str(error.code), message=str(error.message)[:200])
        return {
            "state": STAGE_FAILED,
            "reason": str(error.details.get("reason") or error.code),
            "code": str(error.code),
            "message": str(error.message),
            "mode": REFRESH_MODE_BUILD,
            "scopes": [None if scope is None else int(scope) for scope in scopes],
            "space_id": space_id,
            "generation_id": generation_id,
            "classified": 0,
            "targets": 0,
            "encoded": 0,
            "batches": 0,
            "pages": 0,
            **_backlog_report(catalog, space_id, processor_id, scopes),
        }
    report = {
        "mode": REFRESH_MODE_BUILD,
        "scopes": [None if scope is None else int(scope) for scope in scopes],
        "space_id": space_id,
        "generation_id": generation_id,
        "classified": 0,
        "pages": 0,
        "coverage_complete": False,
    }
    # A missing model must not create classification jobs or the built marker.
    # The orphan-table refusal above deliberately stays ahead of model loading.
    if encoder_factory is None:
        message = (
            f"the required semantic model {processor_id} is unavailable; verify its weights and CUDA/runtime requirements"
        )
        status.note_error(stage="semantic", code="EMBEDDING_MODEL_UNAVAILABLE", message=message)
        return {
            "state": STAGE_FAILED, "reason": "EMBEDDING_MODEL_UNAVAILABLE", "message": message,
            "targets": 0, "encoded": 0, "batches": 0, **report,
            **_backlog_report(catalog, space_id, processor_id, scopes),
            **_content_report(catalog, space_id, content_delta, spec),
        }
    try:
        status.set_activity(phase="semantic", detail="waiting_model", waiting_reason="MODEL_RESOURCE",
                            cycle=semantic_cycle, mark_progress=False)
        with _background_model_slot(cancel_check, pause_control=pause_control):
            status.set_activity(phase="semantic", detail="loading_model",
                                cycle=semantic_cycle, mark_progress=False)
            preloaded_encoder = encoder_factory()
    except (_BackgroundModelSlotBusy, _BackgroundModelSlotCancelled) as error:
        detail = {**report, "targets": 0, "encoded": 0, "batches": 0,
                  **_backlog_report(catalog, space_id, processor_id, scopes),
                  **_content_report(catalog, space_id, content_delta, spec)}
        if isinstance(error, _BackgroundModelSlotBusy):
            return _model_slot_busy_stage(status, detail=detail)
        return {"state": STAGE_SKIPPED, "reason": "CANCELLED", **detail}
    except Exception as error:  # noqa: BLE001 - model failures remain reported and non-destructive
        code = str(error.code) if isinstance(error, CatalogError) else RUNTIME_CAPABILITY_UNAVAILABLE
        message = (
            str(error.message) if isinstance(error, CatalogError)
            else f"the required semantic model {processor_id} could not be loaded ({type(error).__name__})"
        )
        status.note_error(stage="semantic", code=code, message=message)
        return {"state": STAGE_FAILED, "reason": "MODEL_LOAD_FAILED", "code": code, "message": message,
                "targets": 0, "encoded": 0, "batches": 0, **report,
                **_backlog_report(catalog, space_id, processor_id, scopes),
                **_content_report(catalog, space_id, content_delta, spec)}
    if preloaded_encoder is None:
        message = (
            f"the required semantic model {processor_id} did not load; verify its weights and CUDA/runtime requirements"
        )
        status.note_error(stage="semantic", code=RUNTIME_CAPABILITY_UNAVAILABLE, message=message)
        return {"state": STAGE_FAILED, "reason": "MODEL_LOAD_FAILED", "code": RUNTIME_CAPABILITY_UNAVAILABLE,
                "message": message, "targets": 0, "encoded": 0, "batches": 0, **report,
                **_backlog_report(catalog, space_id, processor_id, scopes),
                **_content_report(catalog, space_id, content_delta, spec)}
    if encoder_release is not None:
        preflight_resources.callback(_release_encoder_under_slot, encoder_release, cancel_check)
        # The shared owner controls the lifetime; a local reference would keep the
        # preflight worker alive even after the pause callback releases that owner.
        del preloaded_encoder

    classified = 0
    checked = 0
    out_of_scope = 0
    pages = 0
    cancelled = False
    classification_complete = True
    classification_invalidated = False
    # Retain the existing round budget in terms of the original outer batch.
    selection_page = max(1, min(BUILD_PAGE_SIZE, semantic.SELECTION_PAGE_SIZE))
    page_cap = BUILD_ROUND_CAP * max(1, (BUILD_PAGE_SIZE + selection_page - 1) // selection_page)
    status.set_activity(
        phase="semantic",
        detail="classifying_images",
        completed=None,
        total=None,
        cycle=semantic_cycle,
        mark_progress=False,
    )
    operation_contexts = {
        name: _ClassificationOperation(status, name)
        for name in (
            "reading_candidate_page", "checking_image_format", "checking_video_poster",
            "checking_alternate_location", "registering_candidates", "marking_source_built",
            "counting_backlog",
        )
    }

    def classification_operation(name: str) -> _ClassificationOperation:
        return operation_contexts[name]

    def wait_for_classification_pause() -> None:
        while pause_control is not None and pause_control.requested():
            _release_at_pause_boundary(pause_control, preflight_resources.close, cancel_check)
            pause_control.checkpoint()
            if cancel_check is not None and cancel_check():
                break

    def classification_boundary() -> bool:
        wait_for_classification_pause()
        return not (cancel_check is not None and cancel_check())

    from photo_search.refresh import classification_checkpoint as durable_classification

    for scope_index, scope in enumerate(scopes, start=1):
        checkpoint_value, checkpoint_raw = durable_classification.begin(
            catalog, scope, space_id=space_id, processor_id=processor_id, generation_id=generation_id
        )
        if scope is None and global_root_fingerprint is not None and checkpoint_value["root_fingerprint"] != global_root_fingerprint:
            status.set_activity(
                phase="semantic", detail="classifying_images", completed=checked, total=None,
                cycle=f"{semantic_cycle}:classification:{scope_index}:{scope}",
                classification_progress={"invalidated": True}, mark_progress=False,
            )
            classification_complete = False
            classification_invalidated = True
            break
        cursor = int(checkpoint_value["last_asset_id"])
        scope_complete = False
        pending_targets: list[dict[str, Any]] = []
        batch_checked = batch_classified = batch_excluded = 0
        scope_checked = 0
        scope_cycle = f"{semantic_cycle}:classification:{scope_index}:{scope}"
        resumed = cursor > 0 and checkpoint_value["state"] != "RECHECK_REQUIRED"
        recheck_required = checkpoint_value["state"] == "RECHECK_REQUIRED"
        checkpoint_rejected = False
        page_live = {"checked": 0, "targets": 0, "excluded": 0}
        enqueue_limit = max(1, min(BUILD_PAGE_SIZE, 1024))

        def publish_classification(
            page_checked: int | None = None, page_targets: int | None = None,
            page_excluded: int | None = None, *, mark_progress: bool = False,
            invalidated: bool = False, save_failed: bool = False,
        ) -> None:
            page_checked = page_live["checked"] if page_checked is None else page_checked
            page_targets = page_live["targets"] if page_targets is None else page_targets
            page_excluded = page_live["excluded"] if page_excluded is None else page_excluded
            payload: dict[str, Any] = {"invalidated": invalidated}
            if invalidated and save_failed:
                payload["save_failed"] = True
            if not invalidated:
                payload.update(
                    resumed=resumed, recheck_required=recheck_required,
                    checked_total=int(checkpoint_value["checked"]) + batch_checked + page_checked,
                    checked_this_run=scope_checked + page_checked,
                    checked_saved=int(checkpoint_value["checked"]),
                    registered_total=int(checkpoint_value["classified"]) + batch_classified,
                    excluded_total=int(checkpoint_value["excluded"]) + batch_excluded + page_excluded,
                    pending_registration=len(pending_targets) + page_targets,
                )
            status.set_activity(
                phase="semantic", detail="classifying_images", completed=checked + page_checked,
                total=None, cycle=scope_cycle, candidates=classified + page_targets,
                excluded=out_of_scope + page_excluded,
                rate_count=None if invalidated else scope_checked + page_checked,
                source_id=scope, source_index=scope_index if len(scopes) > 1 else None,
                source_total=len(scopes) if len(scopes) > 1 else None,
                classification_progress=payload, mark_progress=mark_progress,
            )

        publish_classification()

        def page_progress(n: int, targets: int, excluded: int) -> None:
            page_live.update(checked=n, targets=targets, excluded=excluded)
            publish_classification(mark_progress=True)

        def flush_classified_targets() -> None:
            nonlocal batch_classified
            if pending_targets:
                with classification_operation("registering_candidates"):
                    _, job_ids = semantic.enqueue_targets(
                        catalog, pending_targets, space_id=space_id, processor_id=processor_id,
                        now_ms=catalog.now_ms(), device=semantic.job_device(device), source_id=scope,
                    )
                    batch_classified += len(job_ids)
                    pending_targets.clear()
                publish_classification()

        def classification_checkpoint() -> None:
            if pause_control is not None and pause_control.requested():
                wait_for_classification_pause()
                flush_classified_targets()
                wait_for_classification_pause()

        def save_classification(complete: bool) -> bool:
            nonlocal checkpoint_raw, batch_checked, batch_classified, batch_excluded, checkpoint_rejected, classification_invalidated
            flush_classified_targets()
            candidate = dict(checkpoint_value)
            candidate.update(
                last_asset_id=cursor,
                checked=int(checkpoint_value["checked"]) + batch_checked,
                classified=int(checkpoint_value["classified"]) + batch_classified,
                excluded=int(checkpoint_value["excluded"]) + batch_excluded,
                state="COMPLETE" if complete else "PARTIAL",
            )
            try:
                new_raw = durable_classification.commit(catalog, scope, checkpoint_raw, candidate)
            except Exception:
                checkpoint_rejected = True
                classification_invalidated = True
                publish_classification(invalidated=True, save_failed=True)
                raise
            if new_raw is None:
                checkpoint_rejected = True
                classification_invalidated = True
                publish_classification(invalidated=True)
                return False
            checkpoint_value.update(candidate)
            checkpoint_raw = new_raw
            batch_checked = batch_classified = batch_excluded = 0
            publish_classification()
            return True

        while pages < page_cap:
            classification_checkpoint()
            if cancel_check is not None and cancel_check():
                break
            selection = semantic.semantic_selection(
                catalog,
                space_id=space_id,
                processor_id=processor_id,
                source_id=None if scope is None else int(scope),
                after_asset_id=cursor,
                limit=selection_page,
                scan_limit=selection_page,
                cancel_check=cancel_check,
                checkpoint=classification_checkpoint,
                progress_callback=page_progress,
                operation=classification_operation,
            )
            targets = list(selection["targets"])
            pending_targets.extend(targets)
            previously_reported = page_live["checked"]
            page_live.update(checked=0, targets=0, excluded=0)
            page_checked = int(selection["checked"])
            page_excluded = int(selection["out_of_scope"]["count"])
            checked += page_checked
            scope_checked += page_checked
            out_of_scope += page_excluded
            classified += len(targets)
            batch_checked += page_checked
            batch_excluded += page_excluded
            pages += 1
            publish_classification(mark_progress=page_checked > previously_reported)
            if cancel_check is not None and cancel_check():
                cancelled = True
                break
            last_asset = int(selection["after_asset_id"])
            progressed = last_asset > cursor
            cursor = last_asset
            scope_complete = bool(selection["coverage_complete"])
            if batch_checked >= enqueue_limit or scope_complete:
                classification_checkpoint()
                if cancel_check is not None and cancel_check():
                    cancelled = True
                    break
                if not save_classification(scope_complete):
                    scope_complete = False
                    break
            if scope_complete or not progressed:
                break
        if cancel_check is not None and cancel_check():
            cancelled = True
            break
        if not scope_complete:
            if batch_checked and not checkpoint_rejected and not save_classification(False):
                pass
            classification_complete = False
            break
    if not cancelled and classification_complete:
        # The whole classification sweep finished: from now on "this scope has been looked at"
        # is a durable fact, which is what lets the card tell 未建库 from 已扫描但无可索引图片.
        if not _mark_scopes_built(
            catalog, scopes=scopes, checkpoint=classification_boundary,
            operation=classification_operation,
            global_checkpoint_raw=checkpoint_raw if scopes == [None] else None,
        ):
            if cancel_check is not None and cancel_check():
                cancelled = True
            else:
                classification_complete = False
                classification_invalidated = True
                publish_classification(invalidated=True)
    report["classification_invalidated"] = classification_invalidated
    report["classified"] = classified
    report["checked"] = checked
    report["classification_excluded"] = out_of_scope
    report["pages"] = pages
    if cancelled:
        return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": 0,
                "encoded": 0, "batches": 0, **report}
    if not classification_complete:
        if not classification_boundary():
            return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": 0,
                    "encoded": 0, "batches": 0, **report}
        with classification_operation("counting_backlog"):
            backlog = _backlog_report(catalog, space_id, processor_id, scopes)
        if not classification_boundary():
            return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": 0,
                    "encoded": 0, "batches": 0, **report}
        return {"state": STAGE_FAILED, "reason": "CLASSIFICATION_INCOMPLETE",
                "targets": 0, "encoded": 0, "batches": 0, **report, **backlog}
    if not classification_boundary():
        return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": 0,
                "encoded": 0, "batches": 0, **report}
    with classification_operation("counting_backlog"):
        initial_backlog = _backlog_report(catalog, space_id, processor_id, scopes)
    if not classification_boundary():
        return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": 0,
                "encoded": 0, "batches": 0, **report}
    semantic_total = int(initial_backlog["backlog_total"])
    semantic_completed = min(
        semantic_total, int(initial_backlog["backlog_confirmed"])
    )
    try:
        status.set_activity(
            phase="semantic",
            detail="waiting_model",
            completed=semantic_completed,
            total=semantic_total,
            waiting_reason="MODEL_RESOURCE",
            cycle=semantic_cycle,
            mark_progress=False,
        )
        with ExitStack() as resources:
            try:
                def close_preflight_after_pause() -> None:
                    if pause_control is not None:
                        _release_at_pause_boundary(pause_control, preflight_resources.close, cancel_check)
                    else:
                        preflight_resources.close()

                with _background_model_slot(
                    cancel_check, pause_control=pause_control, before_pause=close_preflight_after_pause,
                ):
                    status.set_activity(
                        phase="semantic", detail="loading_model", completed=semantic_completed,
                        total=semantic_total, cycle=semantic_cycle, mark_progress=False,
                    )
                    encoder = encoder_factory()
            except (_BackgroundModelSlotBusy, _BackgroundModelSlotCancelled):
                raise
            except Exception as error:  # noqa: BLE001 - an unusable model is a reported skip
                code = str(error.code) if isinstance(error, CatalogError) else RUNTIME_CAPABILITY_UNAVAILABLE
                message = (
                    str(error.message) if isinstance(error, CatalogError)
                    else f"the required semantic model {processor_id} could not be loaded ({type(error).__name__})"
                )
                status.note_error(
                    stage="semantic",
                    code=code,
                    message=message,
                )
                return {
                    "state": STAGE_FAILED,
                    "reason": "MODEL_LOAD_FAILED",
                    "code": code,
                    "message": message,
                    "targets": 0,
                    "encoded": 0,
                    "batches": 0,
                    **report,
                    **_backlog_report(catalog, space_id, processor_id, scopes),
                    **_content_report(catalog, space_id, content_delta, spec),
                }
            if encoder is None:
                message = (
                    f"the required semantic model {processor_id} did not load; verify its weights and CUDA/runtime requirements"
                )
                status.note_error(
                    stage="semantic", code=RUNTIME_CAPABILITY_UNAVAILABLE, message=message
                )
                return {
                    "state": STAGE_FAILED,
                    "reason": "MODEL_LOAD_FAILED",
                    "code": RUNTIME_CAPABILITY_UNAVAILABLE,
                    "message": message,
                    "targets": 0,
                    "encoded": 0,
                    "batches": 0,
                    **report,
                    **_backlog_report(catalog, space_id, processor_id, scopes),
                    **_content_report(catalog, space_id, content_delta, spec),
                }
            if encoder_release is not None:
                resources.callback(_release_encoder_under_slot, encoder_release, cancel_check)
                preflight_resources.pop_all()
            encoded = 0
            processed = 0
            run_confirmed = 0
            confirmed_incomplete = False
            backlog = initial_backlog
            batches = 0
            last: dict[str, Any] | None = None
            status.set_activity(
                phase="semantic",
                detail="encoding_images",
                completed=semantic_completed,
                total=semantic_total,
                cycle=semantic_cycle,
                processed=0, run_confirmed=0, rate_count=0,
                pending=backlog["backlog_pending"], failed=backlog["backlog_failed"],
            )
            try:
                for scope in scopes:
                    cursor = 0
                    while batches < BUILD_ROUND_CAP:
                        if pause_control is not None and pause_control.requested():
                            _release_at_pause_boundary(pause_control, resources.close, cancel_check)
                            encoder = None
                            pause_control.checkpoint()
                            if cancel_check is not None and cancel_check():
                                return {"state": STAGE_FAILED, "reason": "CANCELLED", **report}
                            with _background_model_slot(cancel_check, pause_control=pause_control):
                                encoder = encoder_factory()
                            if encoder is None:
                                raise RuntimeError("semantic encoder did not reload after pause")
                            if encoder_release is not None:
                                resources.callback(_release_encoder_under_slot, encoder_release, cancel_check)
                        processed_before = processed
                        batch_progress = {"done": 0, "total": 0}

                        def encoding_selection_checkpoint() -> None:
                            nonlocal encoder
                            if pause_control is not None and pause_control.requested():
                                _release_at_pause_boundary(pause_control, resources.close, cancel_check)
                                encoder = None
                                pause_control.checkpoint()
                                if cancel_check is not None and cancel_check():
                                    return
                                with _background_model_slot(cancel_check, pause_control=pause_control):
                                    encoder = encoder_factory()
                                if encoder is None:
                                    raise CatalogError(RUNTIME_CAPABILITY_UNAVAILABLE, "semantic encoder is unavailable")
                                if encoder_release is not None:
                                    resources.callback(_release_encoder_under_slot, encoder_release, cancel_check)

                        def on_encoding_progress(kind: str, count: int, batch_total: int) -> None:
                            if kind == "processed":
                                batch_progress["done"] = count
                            batch_progress["total"] = batch_total
                            done = processed_before + count - (1 if kind == "processing" else 0)
                            status.set_activity(
                                phase="semantic", detail="encoding_images",
                                completed=semantic_completed, total=semantic_total, cycle=semantic_cycle,
                                processed=done, run_confirmed=run_confirmed, rate_count=done,
                                confirmed_incomplete=confirmed_incomplete,
                                pending=backlog["backlog_pending"], failed=backlog["backlog_failed"],
                                current_task=count if kind == "processing" else 0,
                                batch_total=batch_total, work_state=kind,
                                waiting_reason="MODEL_RESOURCE" if kind == "waiting" else None,
                                mark_progress=kind == "processed",
                            )

                        status.set_activity(phase="semantic", detail="rechecking_images", completed=0,
                                            cycle=semantic_cycle, mark_progress=False)
                        def before_index_batch() -> bool:
                            if pause_control is not None and pause_control.requested():
                                pause_control.checkpoint()
                            return cancel_check is None or not cancel_check()

                        payload = semantic.build_index(
                            catalog,
                            encoder=encoder,
                            manifest_path=manifest_path,
                            expected_space_id=space_id,
                            expected_processor_id=processor_id,
                            limit=SEMANTIC_BATCH_LIMIT,
                            source_id=None if scope is None else int(scope),
                            device=device,
                            device_policy=device_policy,
                            worker_id="library-refresh",
                            after_asset_id=cursor,
                            task_access=lambda flush: _semantic_task_slot(
                                cancel_check, pause_control, encoder_release, flush,
                                waiting_callback=lambda waiting: on_encoding_progress(
                                    "waiting" if waiting else "resumed",
                                    batch_progress["done"], batch_progress["total"],
                                ),
                            ),
                            task_encoder_factory=encoder_factory,
                            progress_callback=on_encoding_progress,
                            selection_cancel=cancel_check,
                            selection_checkpoint=encoding_selection_checkpoint,
                            **({"index_before_batch": before_index_batch} if pause_control is not None else {}),
                            selection_progress=lambda checked, candidates, excluded: status.set_activity(
                                phase="semantic", detail="rechecking_images", completed=checked,
                                candidates=candidates, excluded=excluded, cycle=semantic_cycle,
                            ),
                        )
                        processed += int(payload["run"]["steps"])
                        if payload.get("confirmed_targets") is None:
                            confirmed_incomplete = True
                        else:
                            run_confirmed += int(payload["confirmed_targets"])
                        cursor = int(payload["after_asset_id"])
                        batches += 1
                        encoded += int(payload["targets"])
                        with classification_operation("counting_backlog"):
                            backlog = _backlog_report(catalog, space_id, processor_id, scopes)
                        semantic_total = backlog["backlog_total"]
                        semantic_completed = backlog["backlog_confirmed"]
                        status.set_activity(
                            phase="semantic",
                            detail="encoding_images",
                            completed=semantic_completed,
                            total=semantic_total,
                            cycle=semantic_cycle,
                            processed=processed, run_confirmed=run_confirmed, rate_count=processed,
                            confirmed_incomplete=confirmed_incomplete,
                            pending=backlog["backlog_pending"], failed=backlog["backlog_failed"],
                            work_state="batch_complete",
                        )
                        last = payload
                        if pause_control is not None and pause_control.requested():
                            _release_at_pause_boundary(pause_control, resources.close, cancel_check)
                            encoder = None
                            pause_control.checkpoint()
                            if cancel_check is not None and cancel_check():
                                return {"state": STAGE_FAILED, "reason": "CANCELLED", **report}
                            with _background_model_slot(cancel_check, pause_control=pause_control):
                                encoder = encoder_factory()
                            if encoder is None:
                                raise RuntimeError("semantic encoder did not reload after pause")
                            if encoder_release is not None:
                                resources.callback(_release_encoder_under_slot, encoder_release, cancel_check)
                        if bool(payload["coverage_complete"]):
                            break
                        if cancel_check is not None and cancel_check():
                            break
                if semantic.generation_published(
                    catalog, space_id=space_id, processor_id=processor_id
                ):
                    closed_for_pause = False
                    def close_before_pause() -> None:
                        nonlocal closed_for_pause
                        if pause_control is not None:
                            _release_at_pause_boundary(pause_control, resources.close, cancel_check)
                        else:
                            resources.close()
                        closed_for_pause = True
                    with _background_model_slot(
                        cancel_check, pause_control=pause_control, before_pause=close_before_pause,
                    ):
                        encoder = encoder_factory()
                        if closed_for_pause and encoder_release is not None and encoder is not None:
                            resources.callback(_release_encoder_under_slot, encoder_release, cancel_check)
                        if encoder is None:
                            raise CatalogError(RUNTIME_CAPABILITY_UNAVAILABLE, "semantic encoder is unavailable")
                        live_facts = semantic.adapter_runtime_facts(encoder)
                        _validate_profile_worker(encoder, live_facts, last, spec)
                    live_spec = semantic.semantic_spec(
                        manifest_path, live_facts, device_policy=device_policy,
                    )
                    profile = semantic.ensure_search_profile(
                        catalog,
                        live_spec,
                        space_id=space_id,
                        generation_id=(
                            str(last["generation"]["generation_id"]) if last else generation_id
                        ),
                    )
                else:
                    # Nothing of this scope entered the served generation (a scope without any
                    # indexable image, or one whose images the encoder refused), so there is no
                    # generation row for a profile to point at. That is a *reported* outcome: the
                    # backlog below decides whether the scope has nothing to index or nothing that
                    # could be encoded (P4-02Y-I review B1/F2).
                    profile = {
                        "profile_id": None,
                        "created": False,
                        "activated": False,
                        "reason": "GENERATION_NOT_PUBLISHED",
                    }
            except CatalogError as error:
                status.note_error(
                    stage="semantic", code=str(error.code), message=str(error.message)[:200]
                )
                return {
                    "state": STAGE_FAILED,
                    "code": str(error.code),
                    "targets": 0,
                    "encoded": encoded,
                    "batches": batches,
                    **report,
                    **_backlog_report(catalog, space_id, processor_id, scopes),
                    **_content_report(catalog, space_id, content_delta, spec),
                }
            with classification_operation("counting_backlog"):
                backlog = _backlog_report(catalog, space_id, processor_id, scopes)
            nothing_to_index = int(backlog["backlog_total"]) == 0
            return {
                # "There is no image this index is about" is a terminal, honest answer - not a failure
                # and not an "up to date" index either. It stays distinguishable from a normal OK run
                # so the card can say 已扫描、无可索引图片 instead of an empty progress bar.
                "state": STAGE_SKIPPED_NO_TARGETS if nothing_to_index else STAGE_OK,
                "reason": "NO_INDEXABLE_CONTENT" if nothing_to_index else None,
                "profile": profile["profile_id"],
                "profile_activated": bool(profile["activated"]),
                "profile_reason": profile.get("reason"),
                "targets": 0,
                "encoded": encoded,
                "batches": batches,
                "coverage_complete": int(backlog["backlog_pending"]) == 0,
                **report,
                **backlog,
                **_content_report(catalog, space_id, content_delta, spec),
                "delta_overflow": bool(delta_overflow),
            }

    except _BackgroundModelSlotBusy:
        return _model_slot_busy_stage(
            status,
            detail={
                **report,
                "targets": 0,
                "encoded": 0,
                "batches": 0,
                **_backlog_report(catalog, space_id, processor_id, scopes),
                **_content_report(catalog, space_id, content_delta, spec),
            },
        )
    except _BackgroundModelSlotCancelled:
        return {
            "state": STAGE_SKIPPED,
            "reason": "CANCELLED",
            **report,
            "targets": 0,
            "encoded": 0,
            "batches": 0,
            **_backlog_report(catalog, space_id, processor_id, scopes),
            **_content_report(catalog, space_id, content_delta, spec),
        }


def _mark_scopes_built(
    catalog: Any, *, scopes: Sequence[int | None],
    checkpoint: Callable[[], bool] | None = None,
    operation: Callable[[str], Any] | None = None,
    global_checkpoint_raw: str | None = None,
) -> bool:
    """Record durably that a build has classified these scopes (P4-02Y-I review F2).

    One additive ``metadata`` key per source (``source_build:<id>``), written only after the
    classification sweep really finished for that scope. A whole-library scope
    (``scopes == [None]``) covers every registered source, because its sweep classified all of
    them. No table, column or migration is added; ``metadata`` is this catalog's existing
    key/value store.
    """
    from photo_search.refresh import progress as progress_module

    if checkpoint is not None and not checkpoint():
        return False
    if scopes == [None] and global_checkpoint_raw is not None:
        from photo_search.refresh import classification_checkpoint as durable_classification

        with operation("marking_source_built") if operation is not None else nullcontext():
            with catalog.write() as connection:
                value = durable_classification.parse(global_checkpoint_raw)
                if value is None or durable_classification.raw_value(connection, None) != global_checkpoint_raw:
                    return False
                current = durable_classification.identity(connection, None, value["space_id"], value["processor_id"], value["generation_id"])
                if any(value.get(k) != v for k, v in current.items()):
                    return False
                identifiers = [int(row[0]) for row in connection.execute("SELECT source_id FROM source_roots ORDER BY source_id")]
                connection.executemany(
                    "INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    [(progress_module.built_marker_key(source_id), str(catalog.now_ms())) for source_id in identifiers],
                )
        return checkpoint is None or checkpoint()
    if scopes == [None] or None in scopes:
        with operation("marking_source_built") if operation is not None else nullcontext():
            identifiers = [
                int(row["source_id"])
                for row in catalog.read_all("SELECT source_id FROM source_roots ORDER BY source_id")
            ]
    else:
        identifiers = [int(scope) for scope in scopes if scope is not None]
    for source_id in identifiers:
        if checkpoint is not None and not checkpoint():
            return False
        with operation("marking_source_built") if operation is not None else nullcontext():
            progress_module.mark_source_built(
                catalog, source_id=int(source_id), value=str(catalog.now_ms())
            )
    return checkpoint is None or checkpoint()


def _backlog_report(
    catalog: Any, space_id: str | None, processor_id: str | None, scopes: Sequence[int | None]
) -> dict[str, int]:
    """The durable semantic backlog of the requested scopes, as one *union*.

    An asset that two of the named sources share is counted once: the number describes the
    content this build is about, not the sum of the per-source cards.
    """
    from photo_search.refresh import progress as progress_module

    if space_id is None or processor_id is None:
        return {
            "backlog_total": 0,
            "backlog_confirmed": 0,
            "backlog_pending": 0,
            "backlog_failed": 0,
            "backlog_queued": 0,
        }
    concrete = [int(scope) for scope in scopes if scope is not None]
    if None in scopes:
        part = progress_module.semantic_breakdown(
            catalog, space_id=str(space_id), processor_id=str(processor_id)
        )
    elif len(concrete) == 1:
        part = progress_module.semantic_breakdown(
            catalog,
            space_id=str(space_id),
            processor_id=str(processor_id),
            source_id=concrete[0],
        )
    else:
        part = progress_module.semantic_breakdown(
            catalog,
            space_id=str(space_id),
            processor_id=str(processor_id),
            source_ids=concrete,
        )
    return {
        "backlog_total": int(part["total"]),
        "backlog_confirmed": int(part["confirmed"]),
        "backlog_pending": int(part["pending"]),
        "backlog_failed": int(part["failed"]),
        "backlog_queued": int(part["queued"]),
    }


def _served_generation(
    catalog: Any, profile_module: Any, derived_space: str, derived_generation: str
) -> tuple[str, str] | None:
    """Which (space, generation) the *active* profile serves, or ``None`` on a space clash.

    A library whose active profile names another space is served by an older model: the
    refresh must never rebuild a different space and silently change what the user sees, so
    that case is reported instead of extended (the model upgrade is P4-03B).
    """
    active = profile_module.active_profile_id(catalog.connection)
    if active is None:
        return (derived_space, derived_generation)
    profile = profile_module.load_profile(catalog, str(active))
    if profile is None:
        return (derived_space, derived_generation)
    space = str(getattr(profile, "space_id", "") or derived_space)
    generation = str(getattr(profile, "image_generation_id", "") or derived_generation)
    if space != derived_space:
        return None
    return (space, generation)


def _active_profile_space(catalog: Any, profile_module: Any) -> str | None:
    active = profile_module.active_profile_id(catalog.connection)
    if active is None:
        return None
    profile = profile_module.load_profile(catalog, str(active))
    return None if profile is None else str(getattr(profile, "space_id", "") or "")


def _content_report(
    catalog: Any, space_id: str | None, asset_ids: Iterable[int], spec: Any
) -> dict[str, Any]:
    """What of the changed content is required for search, and how much of it is confirmed.

    Only an *image the media policy supports* can ever enter the image-text index, so a
    document or a video that changed next to the photos is out of scope instead of a
    permanent gap (P4-02Q's rule, kept here for the delta). The remaining assets are split
    into three honest buckets:

    * ``unconfirmed_content`` - still waiting for its CONFIRMED current-revision embedding,
      including jobs in RETRY_WAIT;
    * ``failed_assets`` - the encoder was already handed it and the job ended without a
      confirmation (FAILED/BLOCKED/CANCELLED), so a later attempt decides
      whether it ever becomes searchable;
    * ``confirmed`` - present in the served generation for exactly its current revision.
    """
    ids = sorted({int(value) for value in asset_ids})
    eligible, out_of_scope = _eligible_content(catalog, ids)
    if not eligible:
        return {
            "required": 0,
            "confirmed": 0,
            "unconfirmed_content": 0,
            "failed_assets": 0,
            "out_of_scope": out_of_scope,
        }
    if space_id is None or spec is None:
        return {
            "required": len(eligible),
            "confirmed": 0,
            "unconfirmed_content": len(eligible),
            "failed_assets": 0,
            "out_of_scope": out_of_scope,
        }
    unconfirmed = failed = 0
    for start in range(0, len(eligible), 256):
        batch = eligible[start : start + 256]
        placeholders = ", ".join("?" for _ in batch)
        rows = catalog.read_all(
            "SELECT a.asset_id AS asset_id, "
            "NOT EXISTS (SELECT 1 FROM index_entries AS e "
            "JOIN artifacts AS ar ON ar.artifact_id = e.artifact_id "
            "WHERE e.asset_id = a.asset_id AND e.space_id = ? AND e.state = 'CONFIRMED' "
            "AND ar.input_revision = a.sha256 AND (NOT EXISTS "
            "(SELECT 1 FROM asset_video_metadata v WHERE v.asset_id=a.asset_id AND v.input_revision=a.sha256) "
            "OR EXISTS (SELECT 1 FROM asset_video_metadata v WHERE v.asset_id=a.asset_id "
            "AND v.input_revision=a.sha256 AND v.probe_status='READY' "
            "AND ar.artifact_revision='embedding.v1:' || v.processor_id))) AS missing, "
            "EXISTS (SELECT 1 FROM jobs AS j WHERE j.subject_type = 'asset' "
            "AND j.subject_id = CAST(a.asset_id AS TEXT) AND j.processor_id = ? "
            "AND j.task_type = ? AND j.input_revision = a.sha256 "
            "AND j.state IN ('FAILED', 'BLOCKED', 'CANCELLED')) AS refused "
            f"FROM assets AS a WHERE a.asset_id IN ({placeholders})",
            (str(space_id), str(spec.processor_id), SEMANTIC_TASK_TYPE, *batch),
        )
        for row in rows:
            if not int(row["missing"]):
                continue
            if int(row["refused"]):
                failed += 1
            else:
                unconfirmed += 1
    return {
        "required": len(eligible),
        "confirmed": len(eligible) - unconfirmed - failed,
        "unconfirmed_content": unconfirmed,
        "failed_assets": failed,
        "out_of_scope": out_of_scope,
    }


def _eligible_content(
    catalog: Any, asset_ids: Sequence[int]
) -> tuple[list[int], dict[str, Any]]:
    """Split the changed assets into "an image this build can index" and everything else."""
    from photo_search.indexing import semantic

    eligible: list[int] = []
    labels: dict[str, int] = {}
    for asset_id in asset_ids:
        row = catalog.read_one(
            "SELECT l.relative_path, s.root_path, a.sha256 FROM file_locations AS l "
            "JOIN source_roots AS s ON s.source_id = l.source_id "
            "JOIN assets AS a ON a.asset_id=l.asset_id "
            "WHERE l.asset_id = ? AND l.availability = 'PRESENT' "
            "ORDER BY l.location_id LIMIT 1",
            (int(asset_id),),
        )
        if row is None:
            labels["NO_PRESENT_LOCATION"] = labels.get("NO_PRESENT_LOCATION", 0) + 1
            continue
        path = Path(str(row["root_path"])) / str(row["relative_path"])
        if path.suffix.casefold() == ".mp4":
            is_image = semantic._video_poster(catalog, int(asset_id), str(row["sha256"])) is not None
            label = "VIDEO_POSTER"
        else:
            is_image, label = semantic.image_eligibility(path)
        if is_image:
            eligible.append(int(asset_id))
        else:
            labels[str(label)] = labels.get(str(label), 0) + 1
    return eligible, {"count": sum(labels.values()), "labels": dict(sorted(labels.items()))}


def _search_ready(
    projection: dict[str, Any], semantic: dict[str, Any], *, mode: str = REFRESH_MODE_DAILY
) -> tuple[bool, str]:
    """The P4-02Y §6 search gate: projection caught up *and* the delta really searchable.

    A new photo is only "searchable" when this build can actually serve it, so a run without
    a usable semantic channel - or one that confirmed *nothing* of the changed images - must
    not claim ``SEARCH_READY``. Content the encoder already refused is reported as a partial
    failure instead: the rest stays searchable and the next run retries it.

    A **build** run is judged against the durable backlog of its scopes rather than against
    its in-memory delta: the delta of a first 20-30 万 build overflows its bound and is
    discarded, so only the durable "no image of these sources is still pending" fact can
    justify "可以语义搜索" (P4-02Y-I §3).
    """
    if str(projection["state"]) != "SYNCED":
        return (False, "projection-lagging")
    state = str(semantic["state"])
    if state not in (STAGE_OK, STAGE_SKIPPED_NO_TARGETS):
        return (False, str(semantic.get("reason") or "semantic-unavailable"))
    if mode == REFRESH_MODE_BUILD:
        if int(semantic.get("backlog_pending", 0)) > 0:
            return (False, "semantic-backlog")
        if int(semantic.get("backlog_total", 0)) == 0:
            # No image of this scope is (or ever was) part of the image-text index, so its
            # backlog is empty by construction and this round's new content is reachable by
            # definition. The card words it as 已扫描、无可索引图片 rather than "可搜索".
            return (True, "semantic-nothing-to-index")
        if int(semantic.get("backlog_confirmed", 0)) == 0:
            # Nothing of this scope is in the served generation (no image at all, or every
            # image was refused), so this run must not promise a searchable library.
            return (False, "semantic-confirmed-nothing")
        return (True, "semantic-backlog-empty")
    if int(semantic.get("unconfirmed_content", 0)) > 0:
        return (False, "semantic-pending")
    required = int(semantic.get("required", 0))
    if required > 0 and int(semantic.get("confirmed", 0)) == 0:
        return (False, "semantic-confirmed-nothing")
    if state == STAGE_SKIPPED_NO_TARGETS:
        # Nothing is outstanding in the served generation (and, when this round changed
        # something, the changed content is either confirmed or out of scope).
        return (True, "semantic-up-to-date")
    return (True, "semantic-confirmed")


# --------------------------------------------------------------------------- enrichment
def _enrichment_stages(
    service: Any,
    status: RefreshStatus,
    *,
    mode: str = REFRESH_MODE_DAILY,
    face_profile: str = "source_detail",
    scopes: Sequence[int | None] = (None,),
    content_delta: set[int],
    location_delta: set[int],
    delta_overflow: bool,
    encoder_factory: Callable[[], Any] | None,
    manifest_path: str | Path | None,
    device: str,
    device_policy: str,
    cancel_check: Callable[[], bool] | None,
    pause_control: Any | None = None,
    encoder_release: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Run the available enrichment processors, none of them a hard gate.

    A daily pass feeds every stage the delta (only what changed). A **build** walks the
    *durable* scope in bounded pages instead, because the first build of a 20-30 万 source is
    exactly the case where the delta is capped: a page that had already been processed
    before is a no-op (published artifacts are reused, jobs are keyed), so the walk both
    catches up historical backlog and never repeats finished work (P4-02Y-I §2/§4).
    """
    catalog = service.catalog
    content = set(sorted(content_delta))
    location = set(sorted(location_delta))
    stages: dict[str, Any] = {}
    from photo_search.face.engine import FaceEngineCache
    from photo_search.ocr.engine import OcrEngineCache

    face_cache = FaceEngineCache()
    ocr_cache = OcrEngineCache()

    def pause_aware_cancel() -> bool:
        if pause_control is not None:
            pause_control.checkpoint()
        return bool(cancel_check is not None and cancel_check())
    # RAW wait must not enter the blocking pause checkpoint while eligible in
    # the scheduler; it checks cancellation separately and marks paused tickets.
    pause_aware_cancel.raw_cancel_check = cancel_check
    pause_aware_cancel.raw_pause_control = pause_control
    runners: dict[str, Callable[[], dict[str, Any]]] = {
        "thumbnail": lambda: _thumbnail_stage(service, content, pause_aware_cancel, source_ids=scopes),
        "taken_time": lambda: _taken_time_stage(catalog, content | location),
        "gps": lambda: _gps_stage(catalog, content),
        "cn_admin": lambda: _cn_admin_stage(catalog, service.data_root, mode, cancel_check),
        "place_resolver": lambda: _resolver_stage(
            catalog, service.data_root,
            content | _video_resolver_backlog(catalog, scopes=scopes, limit=max(0, ENRICH_LIMIT - len(content))),
            stop_check=pause_aware_cancel,
        ),
        "face": lambda: _face_stage(
            catalog, service.data_root,
            content | _video_face_backlog(catalog, scopes=scopes, limit=max(0, ENRICH_LIMIT - len(content))),
            source_detail=face_profile == "source_detail",
            engine_cache=face_cache, source_ids=scopes,
            recover_cr2=mode == REFRESH_MODE_BUILD,
            cancel_check=cancel_check,
            resume_pending=mode != REFRESH_MODE_BUILD,
            status=status, pause_control=pause_control,
            **({"release_semantic_worker": encoder_release} if encoder_release is not None else {}),
        ),
        "ocr": lambda: _ocr_stage(
            catalog, service.data_root, content, source_ids=scopes,
            recover_cr2=mode == REFRESH_MODE_BUILD, cancel_check=cancel_check,
            engine_cache=ocr_cache, status=status,
        ),
    }
    def page_progress(name: str, detail: str) -> Callable[[int], None]:
        return lambda count: _set_activity(
            status, phase="enrichment", detail=detail, completed=count,
            cycle=f"enrichment:{name}", metric="visited", rate_count=count,
        )

    if mode == REFRESH_MODE_BUILD:
        scoped: dict[str, Callable[[], dict[str, Any]]] = {
            "thumbnail": lambda: _drain_scope(
                catalog,
                scopes=scopes,
                runner=lambda page: _thumbnail_stage(
                    service, page, pause_aware_cancel, retry_cr2_failures=True,
                    source_ids=scopes,
                ),
                cancel_check=cancel_check,
                progress_callback=page_progress("thumbnail", "generating_thumbnails"),
                **({"pause_control": pause_control} if pause_control is not None else {}),
            ),
            "taken_time": lambda: _drain_scope(
                catalog,
                scopes=scopes,
                runner=lambda page: _taken_time_stage(catalog, page, stop_check=pause_aware_cancel),
                cancel_check=cancel_check,
                progress_callback=page_progress("taken_time", "organizing_taken_time"),
                **({"pause_control": pause_control} if pause_control is not None else {}),
            ),
            "gps": lambda: _drain_scope(
                catalog,
                scopes=scopes,
                runner=lambda page: _gps_stage(catalog, page, stop_check=pause_aware_cancel),
                cancel_check=cancel_check,
                progress_callback=page_progress("gps", "organizing_places"),
                **({"pause_control": pause_control} if pause_control is not None else {}),
            ),
            "cn_admin": lambda: _cn_admin_stage(catalog, service.data_root, mode, pause_aware_cancel),
            "place_resolver": lambda: _drain_scope(
                catalog,
                scopes=scopes,
                runner=lambda page: _resolver_stage(catalog, service.data_root, page, stop_check=pause_aware_cancel),
                cancel_check=cancel_check,
                progress_callback=page_progress("place_resolver", "organizing_places"),
                **({"pause_control": pause_control} if pause_control is not None else {}),
            ),
            "face": lambda: _drain_scope(
                catalog,
                scopes=scopes,
                runner=lambda page: _face_stage(
                    catalog, service.data_root, page,
                    source_detail=face_profile == "source_detail",
                    engine_cache=face_cache,
                    source_ids=scopes,
                    recover_cr2=True,
                    cancel_check=cancel_check,
                    status=status,
                    pause_control=pause_control,
                    **({"release_semantic_worker": encoder_release} if encoder_release is not None else {}),
                ),
                cancel_check=cancel_check,
                **({"pause_control": pause_control,
                    "before_pause": face_cache.release_sessions}
                   if pause_control is not None else {}),
            ),
            "ocr": lambda: _drain_scope(
                catalog,
                scopes=scopes,
                runner=lambda page: _ocr_stage(
                    catalog, service.data_root, page, source_ids=scopes, recover_cr2=True,
                    cancel_check=cancel_check, engine_cache=ocr_cache, status=status,
                    pause_control=pause_control,
                ),
                cancel_check=cancel_check,
                **({"pause_control": pause_control,
                    "before_pause": ocr_cache.release_sessions}
                   if pause_control is not None else {}),
            ),
        }
        runners = scoped
    for name, runner in runners.items():
        if pause_control is not None and pause_control.requested():
            face_cache.release_sessions()
            ocr_cache.release_sessions()
            pause_control.checkpoint()
        if cancel_check is not None and cancel_check():
            break
        activity_phase = "face" if name == "face" else "ocr" if name == "ocr" else "enrichment"
        activity_detail = {
            "thumbnail": "generating_thumbnails",
            "taken_time": "organizing_taken_time",
            "gps": "organizing_places",
            "place_resolver": "organizing_places",
            "face": "loading_model",
            "ocr": "loading_model",
        }.get(name, "processing_images")
        _set_activity(
            status,
            phase=activity_phase,
            detail=activity_detail,
            completed=0,
            total=(len(content) or None) if mode != REFRESH_MODE_BUILD else None,
            cycle=f"enrichment:{name}",
        )
        payload = _stage(status, name, runner)
        stages[name] = payload
        status.set_stage(name, payload)
        if name == "face":
            # The next model family must start from a process that no longer owns
            # face sessions. This is an ownership boundary, not a claim that the
            # driver has already returned VRAM.
            try:
                face_cache.release_sessions()
            except Exception as error:  # noqa: BLE001 - enrichment remains independently reportable
                status.note_error(
                    stage="face",
                    code=type(error).__name__,
                    message="face session references could not be released before OCR",
                )
                failed_face = {
                    **payload,
                    "state": STAGE_FAILED,
                    "reason": "SESSION_RELEASE_FAILED",
                }
                stages["face"] = failed_face
                status.set_stage("face", failed_face)
                # OCR is the next GPU model family. A failed ownership release must
                # stop the sequence rather than allowing a second family to start.
                break
    return stages


def _scoped_asset_page(
    catalog: Any, *, source_id: int | None, after_asset_id: int, limit: int
) -> list[int]:
    """One bounded page of the assets a build still has to consider for a stage.

    The page is expressed over ``file_locations`` (a ``PRESENT``, content-bound position in
    the requested source) and keyset-paginated on ``asset_id``, so both the memory and the
    per-page transaction stay bounded however large the source is.
    """
    source_filter = "" if source_id is None else " AND l.source_id = ?"
    parameters: tuple[Any, ...] = (() if source_id is None else (int(source_id),)) + (
        int(after_asset_id),
        max(int(limit), 1),
    )
    location_index = (
        "idx_file_locations_present_source_asset" if source_id is not None
        else "idx_file_locations_present_asset"
    )
    rows = catalog.read_all(
        f"SELECT DISTINCT l.asset_id AS asset_id FROM file_locations AS l INDEXED BY {location_index} "
        "WHERE l.availability = 'PRESENT' AND l.asset_id IS NOT NULL "
        f"{source_filter} AND l.asset_id > ? ORDER BY l.asset_id LIMIT ?",
        parameters,
    )
    return [int(row["asset_id"]) for row in rows]


def _drain_scope(
    catalog: Any,
    *,
    scopes: Sequence[int | None],
    runner: Callable[[set[int]], dict[str, Any]],
    cancel_check: Callable[[], bool] | None,
    pause_control: Any | None = None,
    before_pause: Callable[[], None] | None = None,
    progress_callback: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """Run one stage over every in-scope asset in bounded pages, and merge the answers."""
    payloads: list[dict[str, Any]] = []
    page_size = BUILD_PAGE_SIZE
    walked = 0
    stop_stage = False
    cancelled = False
    for scope in scopes:
        if stop_stage:
            break
        cursor = 0
        while len(payloads) < BUILD_ROUND_CAP:
            if pause_control is not None and pause_control.requested():
                if before_pause is not None:
                    before_pause()
                pause_control.checkpoint()
            if cancel_check is not None and cancel_check():
                cancelled = True
                stop_stage = True
                break
            page = _scoped_asset_page(
                catalog, source_id=scope, after_asset_id=cursor, limit=page_size
            )
            if not page:
                break
            payload = runner(set(page))
            payloads.append(payload)
            walked += len(page)
            cursor = page[-1]
            state = str(payload.get("state"))
            if cancel_check is not None and cancel_check():
                cancelled = True
                stop_stage = True
                break
            if state not in (STAGE_FAILED, STAGE_SKIPPED) and progress_callback is not None:
                progress_callback(walked)
            if state in (STAGE_FAILED, STAGE_SKIPPED):
                # A global cancellation or shared GPU contention applies to all scopes.
                if str(payload.get("reason")) in ("CANCELLED", "BACKGROUND_MODEL_SLOT_BUSY"):
                    stop_stage = True
                break
            if len(page) < page_size:
                break
    merged = _merge_stage_payloads(payloads)
    if cancelled:
        merged["state"] = STAGE_FAILED
        merged["reason"] = "CANCELLED"
    # ``assets`` is the number of assets this stage really walked, whichever keys the
    # processor itself reports.
    merged["assets"] = walked
    return merged


def _merge_stage_payloads(payloads: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """One stage answer for many bounded pages: sums, worst state, and a page count."""
    if not payloads:
        return {"state": STAGE_SKIPPED_NO_TARGETS, "pages": 0, "assets": 0}
    states = {str(payload.get("state")) for payload in payloads}
    if STAGE_FAILED in states:
        state = STAGE_FAILED
    elif STAGE_SKIPPED in states:
        state = STAGE_SKIPPED
    elif states == {STAGE_SKIPPED_NO_TARGETS}:
        state = STAGE_SKIPPED_NO_TARGETS
    else:
        state = STAGE_OK
    merged: dict[str, Any] = {"state": state, "pages": len(payloads), "assets": 0}
    for payload in payloads:
        for key, value in payload.items():
            if key == "state":
                continue
            if isinstance(value, bool):
                merged[key] = bool(merged.get(key, False)) or value
            elif isinstance(value, (int, float)):
                merged[key] = merged.get(key, 0) + value
            elif value is not None:
                merged[key] = value
    return merged


def _stage(
    status: RefreshStatus, name: str, runner: Callable[[], dict[str, Any]]
) -> dict[str, Any]:
    """Run one enrichment stage; an unavailable or failing processor is reported, never fatal."""
    status.log_stage(name, "START")
    started = time.perf_counter()
    try:
        payload = runner()
    except CatalogError as error:
        status.note_error(stage=name, code=str(error.code), message=str(error.message)[:200])
        return {
            "state": STAGE_SKIPPED
            if str(error.code) == RUNTIME_CAPABILITY_UNAVAILABLE
            else STAGE_FAILED,
            "code": str(error.code),
            "elapsed_ms": _elapsed_ms(started),
        }
    except Exception as error:  # noqa: BLE001 - one broken enricher must not fail the run
        status.note_error(stage=name, code=type(error).__name__, message=str(error)[:200])
        return {
            "state": STAGE_FAILED,
            "code": type(error).__name__,
            "elapsed_ms": _elapsed_ms(started),
        }
    payload["elapsed_ms"] = _elapsed_ms(started)
    return payload


def _face_activity(status: RefreshStatus | None, update: dict[str, Any], *,
                   offset: int, total: int, cycle: str) -> None:
    work = update.get("work_state")
    if work is not None:
        publishing = work in ("publishing_faces", "republishing_faces")
        count = int(update["visited"])
        _set_activity(
            status, phase="face", detail="preparing_index" if publishing else "processing_faces",
            completed=count, total=update.get("total"), cycle=f"{cycle}:{work}",
            metric=None if publishing else "visited", work_state=work, rate_count=count,
        )
        return
    jobs = update.get("jobs") or {}
    _set_activity(status, phase="face", detail="processing_faces",
                  succeeded=jobs.get("SUCCEEDED", 0) if jobs else None, failed=jobs.get("FAILED", 0) if jobs else None,
                  blocked=jobs.get("BLOCKED", 0) if jobs else None, retrying=jobs.get("RETRY_WAIT", 0) if jobs else None,
                  pending=sum(int(jobs.get(key, 0)) for key in ("QUEUED", "RUNNING", "RETRY_WAIT")) if jobs else None,
                  completed=offset + int(update.get("steps") or 0), total=total,
                  current_task=(offset + int(update["current_task"]) if update.get("current_task") else 0),
                  cycle=cycle)
    setter = getattr(status, "set_current_operation", None)
    if callable(setter):
        setter(update.get("operation"))


def _set_activity(status: RefreshStatus | None, **fields: Any) -> None:
    if status is not None:
        publish = getattr(status, "set_activity", None)
        if callable(publish):
            publish(**fields)


def _thumbnail_stage(
    service: Any,
    assets: set[int],
    cancel_check: Callable[[], bool] | None,
    *,
    retry_cr2_failures: bool = False,
    source_ids: Sequence[int | None] | None = None,
) -> dict[str, Any]:
    if not assets:
        return {"state": STAGE_SKIPPED_NO_TARGETS, "assets": 0, "generated": 0}
    targets = sorted(assets)[:ENRICH_LIMIT]
    cr2_assets, rows = _cr2_assets_in_page(service, targets, source_ids=source_ids)
    retry_assets = {"thumbnail": [], "preview": []}
    if retry_cr2_failures:
        # Snapshot eligible historical failures before this page runs. A fresh failure
        # created below is reported for the next explicit build, not retried immediately.
        retry_assets = _registered_cr2_format_failures(service, targets, rows=rows)
    if cr2_assets:
        cr2_set = set(cr2_assets)
        ordinary = service.generate_media(
            "thumbnail", asset_ids=[asset_id for asset_id in targets if asset_id not in cr2_set],
            cancel_check=cancel_check,
        ) if len(cr2_set) < len(targets) else {
            "assets_considered": 0, "generated": 0, "already_published": 0,
            "failed": 0, "unsupported": 0, "source_missing": 0,
        }
        retry_by_asset: dict[int, list[str]] = {}
        for kind, asset_ids in retry_assets.items():
            for asset_id in asset_ids:
                retry_by_asset.setdefault(asset_id, []).append(kind)
        pair = service.generate_media_pair(
            asset_ids=cr2_assets,
            source_ids=source_ids,
            retry_failed_by_asset=retry_by_asset,
            cancel_check=cancel_check,
        ) if cr2_assets else {
            "thumbnail": {"generated": 0, "already_published": 0, "failed": 0,
                          "unsupported": 0, "source_missing": 0},
            "preview": {"generated": 0}, "decode_attempts": 0,
        }
        thumb_pair = pair["thumbnail"]
        preview_pair = pair["preview"]
        summary = {
            "assets_considered": int(ordinary["assets_considered"]) + int(thumb_pair["assets_considered"]),
            "generated": int(ordinary["generated"]) + int(thumb_pair["generated"]),
            "already_published": int(ordinary["already_published"])
            + int(thumb_pair["already_published"]),
            "failed": int(ordinary["failed"]) + int(thumb_pair["failed"]),
            "unsupported": int(ordinary["unsupported"]) + int(thumb_pair["unsupported"]),
            "source_missing": int(ordinary["source_missing"])
            + int(thumb_pair["source_missing"]),
        }
        cr2_retried = len({*retry_assets["thumbnail"]})
        cr2_previews = int(preview_pair["generated"])
    else:
        summary = service.generate_media("thumbnail", asset_ids=targets, cancel_check=cancel_check)
        cr2_retried = 0
        cr2_previews = 0
    return {
        "state": STAGE_OK,
        "assets": int(summary["assets_considered"]),
        "generated": int(summary["generated"]),
        "already_published": int(summary["already_published"]),
        "failed": int(summary["failed"]),
        "unsupported": int(summary["unsupported"]),
        "source_missing": int(summary["source_missing"]),
        "cr2_retry_assets": cr2_retried,
        "cr2_previews_generated": cr2_previews,
        "truncated": len(assets) > len(targets),
    }


def _cr2_assets_in_page(
    service: Any, asset_ids: Sequence[int], *, source_ids: Sequence[int | None] | None = None
) -> tuple[list[int], list[Any]]:
    """Read CR2 candidate identity and locations with one bounded page query."""
    if not asset_ids:
        return [], []
    from photo_search.catalog.video import media_filter_sql

    placeholders = ",".join("?" for _ in asset_ids)
    photo_filter, photo_parameters = media_filter_sql(asset_alias="a", media_type="photo")
    sql = (
        "SELECT DISTINCT l.asset_id, a.sha256, l.relative_path, s.root_path "
        "FROM file_locations AS l "
        "JOIN source_roots AS s ON s.source_id = l.source_id "
        "JOIN assets AS a ON a.asset_id = l.asset_id "
        f"WHERE l.availability = 'PRESENT' AND l.asset_id IN ({placeholders}) "
        "AND (lower(l.relative_path) LIKE '%.cr2' OR lower(l.relative_path) LIKE '%.arw') "
        f"AND {photo_filter}"
    )
    parameters: tuple[Any, ...] = (*tuple(int(value) for value in asset_ids), *photo_parameters)
    if source_ids is not None and None not in source_ids:
        selected_sources = sorted({int(value) for value in source_ids})
        if not selected_sources:
            return [], []
        source_slots = ",".join("?" for _ in selected_sources)
        sql += f" AND l.source_id IN ({source_slots})"
        parameters += tuple(selected_sources)
    sql += " ORDER BY l.asset_id, l.location_id"
    rows = service.catalog.read_all(sql, parameters)
    return sorted({int(row["asset_id"]) for row in rows}), rows


def _registered_cr2_format_failures(
    service: Any, asset_ids: Sequence[int], *, rows: Sequence[Any] | None = None
) -> dict[str, list[int]]:
    """Select CR2 FORMAT_UNSUPPORTED failures once; never replay a spent recovery."""
    from photo_search.media.contract import RAW_PREVIEW_SPEC, spec_for
    from photo_search.media.raw_arw import is_arw
    from photo_search.media.raw_cr2 import is_cr2

    result = {"thumbnail": [], "preview": []}
    if not asset_ids:
        return result
    if rows is None:
        _, rows = _cr2_assets_in_page(service, asset_ids)
    locations: dict[int, list[Any]] = {}
    for row in rows:
        asset_id = int(row["asset_id"])
        locations.setdefault(asset_id, []).append(row)
    cache = service.media_cache()
    verified: dict[int, bool] = {}
    for kind in result:
        spec = RAW_PREVIEW_SPEC if kind == "preview" else spec_for(kind)
        for asset_id, asset_locations in locations.items():
            row = asset_locations[0]
            sha256 = str(row["sha256"])
            artifact = cache.artifact_path(spec=spec, sha256=sha256)
            if cache.is_published(artifact):
                continue
            failure = cache.read_failure(spec=spec, sha256=sha256)
            retry_note = failure.get("cr2_format_retry") if failure is not None else None
            if (
                failure is not None
                and failure.get("code") == FORMAT_UNSUPPORTED
                and not (isinstance(retry_note, dict) and retry_note.get("attempted"))
            ):
                if asset_id not in verified:
                    verified[asset_id] = any(
                        is_cr2(path) or is_arw(path)
                        for location in asset_locations
                        for path in [Path(str(location["root_path"])) / str(location["relative_path"])]
                    )
                if verified[asset_id]:
                    result[kind].append(asset_id)
    return result


def _photo_enrichment_ids(catalog: Any, assets: set[int]) -> set[int]:
    from photo_search.catalog.video import photo_asset_sql

    found: set[int] = set()
    ids = sorted(assets)
    policy, parameters = photo_asset_sql(require_location=True)
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        marks = ",".join("?" for _ in batch)
        rows = catalog.read_all(
            f"SELECT a.asset_id FROM assets a WHERE a.asset_id IN ({marks}) AND {policy} "
            "AND NOT EXISTS (SELECT 1 FROM asset_video_metadata v WHERE v.asset_id=a.asset_id "
            "AND v.input_revision=a.sha256 AND v.probe_status IN ('READY','UNSUPPORTED'))",
            (*batch, *parameters),
        )
        found.update(int(row["asset_id"]) for row in rows)
    return found


def _taken_time_stage(
    catalog: Any, assets: set[int], *, stop_check: Callable[[], bool] | None = None
) -> dict[str, Any]:
    from photo_search.taken_time import service as taken_time_service

    assets = _photo_enrichment_ids(catalog, assets)
    if not assets:
        return {"state": STAGE_SKIPPED_NO_TARGETS, "targets": 0, "queued": 0, "new_jobs": 0}
    targets = taken_time_service.taken_time_targets(catalog, asset_ids=sorted(assets))
    enqueued = taken_time_service.enqueue_targets(catalog, targets, now_ms=catalog.now_ms())
    run = taken_time_service.run_queue(
        catalog, worker_id="library-refresh",
        **({"stop_check": stop_check} if stop_check is not None else {}),
    )
    return {
        "state": STAGE_OK,
        "targets": len(targets),
        "queued": int(enqueued["queued"]),
        "new_jobs": int(enqueued["queued"]),
        "steps": int(run["steps"]),
        "pending_jobs": int(run["pending_jobs"]),
    }


def _gps_stage(
    catalog: Any, assets: set[int], *, stop_check: Callable[[], bool] | None = None
) -> dict[str, Any]:
    from photo_search.geo import extract as geo_extract
    from photo_search.taken_time.service import PYTHON_PROVIDER, python_runtime_capability

    assets = _photo_enrichment_ids(catalog, assets)
    if not assets:
        return {"state": STAGE_SKIPPED_NO_TARGETS, "targets": 0, "new_jobs": 0, "steps": 0}
    spec = geo_extract.gps_processor_spec()
    now_ms = catalog.now_ms()
    scheduler = _python_scheduler(
        catalog, spec, now_ms=now_ms, capability=python_runtime_capability, provider=PYTHON_PROVIDER
    )
    targets = _assets_with_hash(catalog, sorted(assets)[:ENRICH_LIMIT])
    created = _enqueue_assets(catalog, targets, spec=spec, now_ms=catalog.now_ms())
    steps = _drain(
        scheduler,
        geo_extract.gps_executor(catalog, clock=catalog.now_ms),
        cap=len(targets) + 8,
        stop_check=stop_check,
    )
    return {
        "state": STAGE_OK,
        "targets": len(targets),
        "new_jobs": created,
        "steps": steps,
        "truncated": len(assets) > len(targets),
    }


def _cn_admin_stage(catalog: Any, data_root: Any, mode: str, cancel_check: Any) -> dict[str, Any]:
    from photo_search.geo import resolver
    from photo_search.places import cn_facets

    try:
        content = resolver.load_active_content(catalog.connection, data_root=data_root)
    except CatalogError as error:
        if str(error.code) == "PLACE_DATASET_MISSING":
            return {"state": STAGE_SKIPPED, "reason": str(error.code)}
        raise
    if content.cn_admin is None:
        return {"state": STAGE_SKIPPED, "reason": "CN_ADDON_MISSING"}
    result = cn_facets.update_auto(
        catalog, content, limit=BUILD_PAGE_SIZE * BUILD_ROUND_CAP
        if mode == REFRESH_MODE_BUILD else ENRICH_LIMIT, cancel_check=cancel_check
    )
    if cancel_check is not None and cancel_check():
        return {"state": STAGE_FAILED, "reason": "CANCELLED", **result}
    return {"state": STAGE_OK, **result}


def _video_resolver_backlog(catalog: Any, *, scopes: Sequence[int | None], limit: int) -> set[int]:
    """Bounded durable discovery of video GPS facts lacking an active-dataset result."""
    if limit <= 0:
        return set()
    active_dataset = catalog.read_one("SELECT dataset_id FROM active_geo_dataset WHERE singleton=1")
    if active_dataset is None or active_dataset["dataset_id"] is None:
        return set()
    found: set[int] = set()
    ordered_scopes = sorted(set(scopes), key=lambda item: (-1 if item is None else int(item)))
    if len(ordered_scopes) > 1:
        scope_key = ",".join("all" if scope is None else str(int(scope)) for scope in ordered_scopes)
        key = "video_place_source_offset:" + hashlib.sha256(scope_key.encode("ascii")).hexdigest()
        saved = catalog.read_one("SELECT value FROM metadata WHERE key=?", (key,))
        try:
            start = int(saved["value"]) % len(ordered_scopes) if saved is not None else 0
        except (TypeError, ValueError):
            start = 0
        ordered_scopes = ordered_scopes[start:] + ordered_scopes[:start]
        with catalog.write() as connection:
            connection.execute(
                "INSERT INTO metadata(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str((start + 1) % len(ordered_scopes))),
            )
    for scope_index, scope in enumerate(ordered_scopes):
        if len(found) >= limit:
            break
        per_scope_limit = max(1, (limit - len(found)) // (len(ordered_scopes) - scope_index))
        source_filter = " AND l.source_id=?" if scope is not None else ""
        index = "idx_file_locations_present_source_asset" if scope is not None else "idx_file_locations_present_asset"
        key = f"video_place_retry_cursor:{scope if scope is not None else 'all'}"
        saved = catalog.read_one("SELECT value FROM metadata WHERE key=?", (key,))
        try:
            cursor = max(0, int(saved["value"])) if saved is not None else 0
        except (TypeError, ValueError):
            cursor = 0

        def page(after: int) -> list[Any]:
            parameters = (() if scope is None else (int(scope),)) + (after, per_scope_limit)
            return catalog.read_all(
                f"SELECT DISTINCT l.asset_id FROM file_locations l INDEXED BY {index} "
                "JOIN assets a ON a.asset_id=l.asset_id "
                "JOIN asset_video_metadata v ON v.asset_id=a.asset_id AND v.input_revision=a.sha256 "
                "WHERE l.availability='PRESENT' "
                f"{source_filter} AND l.asset_id>? AND LOWER(SUBSTR(l.relative_path,-4))='.mp4' "
                "AND v.probe_status IN ('READY','UNSUPPORTED') AND v.geo_status='VALID' "
                "AND NOT EXISTS (SELECT 1 FROM place_resolutions pr WHERE pr.asset_id=v.asset_id "
                "AND pr.geo_fact_id=v.geo_fact_id AND pr.input_revision=v.input_revision "
                "AND pr.dataset_id=(SELECT dataset_id FROM active_geo_dataset WHERE singleton=1)) "
                "ORDER BY l.asset_id LIMIT ?", parameters,
            )

        rows = page(cursor)
        if not rows and cursor:
            rows = page(0)
        if rows:
            found.update(int(row["asset_id"]) for row in rows)
            with catalog.write() as connection:
                connection.execute(
                    "INSERT INTO metadata(key,value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, str(int(rows[-1]["asset_id"]))),
                )
    return found


def _resolver_stage(
    catalog: Any, data_root: Any, assets: set[int], *, stop_check: Callable[[], bool] | None = None
) -> dict[str, Any]:
    from photo_search.geo import resolver as resolver_module
    from photo_search.taken_time.service import PYTHON_PROVIDER, python_runtime_capability

    if not assets:
        return {"state": STAGE_SKIPPED_NO_TARGETS, "targets": 0, "new_jobs": 0, "steps": 0}
    try:
        active_content = resolver_module.load_active_content(catalog.connection, data_root=data_root)
    except CatalogError as error:
        return {
            "state": STAGE_SKIPPED,
            "reason": str(error.code),
            "targets": len(assets),
            "new_jobs": 0,
            "steps": 0,
        }
    spec = resolver_module.resolver_processor_spec()
    now_ms = catalog.now_ms()
    targets = _assets_with_hash(catalog, sorted(assets)[:ENRICH_LIMIT])
    for target in targets:
        fact = catalog.read_one(
            "SELECT geo_fact_id FROM asset_media_geo_facts WHERE asset_id=? "
            "AND input_revision=? AND source='VIDEO_CONTAINER_GPS'",
            (int(target["asset_id"]), str(target["input_revision"])),
        )
        if fact is not None:
            target["input_revision"] = f"{target['input_revision']}:{fact['geo_fact_id']}:{active_content.dataset_id}"
    created = _enqueue_assets(catalog, targets, spec=spec, now_ms=catalog.now_ms())
    # A video job may have failed because the active dataset changed before it ran.
    # Reuse only that exact stale logical job if the same dataset becomes active again.
    from photo_search.catalog.errors import STALE_INPUT_REVISION
    with catalog.write() as connection:
        for target in targets:
            if ":" not in str(target["input_revision"]):
                continue
            connection.execute(
                "UPDATE jobs SET state='QUEUED',attempts=0,progress=0,run_after=?,updated_at=?, "
                "last_error_code=NULL,last_error_message=NULL,blocking_reason=NULL "
                "WHERE subject_type='asset' AND subject_id=? AND input_revision=? "
                "AND task_type=? AND processor_id=? AND state='FAILED' AND last_error_code=?",
                (int(now_ms), int(now_ms), str(target["asset_id"]), str(target["input_revision"]),
                 str(spec.task_type), str(spec.processor_id), STALE_INPUT_REVISION),
            )
    scheduler = _python_scheduler(
        catalog, spec, now_ms=now_ms, capability=python_runtime_capability, provider=PYTHON_PROVIDER
    )
    steps = _drain(
        scheduler,
        resolver_module.resolver_executor(catalog, data_root=data_root, clock=catalog.now_ms),
        cap=len(targets) + 8,
        stop_check=stop_check,
    )
    return {"state": STAGE_OK, "targets": len(targets), "new_jobs": created, "steps": steps}


def _video_face_backlog(catalog: Any, *, scopes: Sequence[int | None], limit: int) -> set[int]:
    """Pick a bounded page of ready posters lacking a finished face task."""
    from photo_search.face import contract as face_contract
    from photo_search.media.video_processing import POSTER_SPEC

    if limit <= 0:
        return set()
    source_ids = sorted({int(value) for value in scopes if value is not None})
    source_sql = ""
    scope_params: list[Any] = []
    if None not in scopes:
        if not source_ids:
            return set()
        source_sql = " AND l.source_id IN (" + ",".join("?" for _ in source_ids) + ")"
        scope_params.extend(source_ids)
    key = "video_face_retry_cursor:" + ("all" if None in scopes else ",".join(map(str, source_ids)))
    saved = catalog.read_one("SELECT value FROM metadata WHERE key=?", (key,))
    try:
        cursor = max(0, int(saved["value"])) if saved else 0
    except (TypeError, ValueError):
        cursor = 0

    def page(after: int) -> list[Any]:
        return catalog.read_all(
            "SELECT v.asset_id FROM asset_video_metadata v JOIN assets a "
            "ON a.asset_id=v.asset_id AND a.sha256=v.input_revision "
            "WHERE a.state='ACTIVE' AND v.processor_id=? AND v.probe_status='READY' "
            "AND v.poster_time_ms IS NOT NULL AND v.asset_id>? AND (NOT EXISTS (SELECT 1 FROM jobs j "
            "WHERE j.subject_type='asset' AND j.subject_id=CAST(a.asset_id AS TEXT) "
            "AND j.input_revision=a.sha256 AND j.task_type=(? || '_' || CAST(v.poster_time_ms AS TEXT)) AND j.processor_id=? "
            "AND (j.state='SUCCEEDED' OR "
            "(j.state='BLOCKED' AND COALESCE(j.last_error_code,'') NOT IN ('SOURCE_FILE_MISSING','ARTIFACT_MISSING')))) "
            "OR (EXISTS (SELECT 1 FROM jobs done WHERE done.subject_type='asset' "
            "AND done.subject_id=CAST(a.asset_id AS TEXT) AND done.input_revision=a.sha256 "
            "AND done.processor_id='face-model@1' AND done.task_type='video_poster_face_v2_' || CAST(v.poster_time_ms AS TEXT) "
            "AND done.state='SUCCEEDED') AND NOT EXISTS (SELECT 1 FROM metadata mf "
            "WHERE mf.key='video_face_current:' || CAST(a.asset_id AS TEXT) "
            "AND mf.value=a.sha256 || ':video-face@2:' || CAST(v.poster_time_ms AS TEXT))) "
            "OR EXISTS (SELECT 1 FROM face_association_queue fq WHERE fq.asset_id=a.asset_id)) "
            "AND EXISTS (SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id "
            "AND l.availability='PRESENT'" + source_sql + ") ORDER BY v.asset_id LIMIT ?",
            (POSTER_SPEC.processor_id, after, face_contract.FACE_VIDEO_HD_TASK_TYPE,
             face_contract.FACE_PROCESSOR_ID, *scope_params, int(limit)),
        )
    rows = page(cursor)
    if not rows and cursor:
        rows = page(0)
    if rows:
        with catalog.write() as connection:
            connection.execute(
                "INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(rows[-1]["asset_id"])),
            )
    return {int(row["asset_id"]) for row in rows}


def _face_stage(
    catalog: Any, data_root: Any, assets: set[int], *, source_detail: bool = True,
    engine_cache: Any | None = None, source_ids: Sequence[int | None] = (None,),
    recover_cr2: bool = False, cancel_check: Callable[[], bool] | None = None,
    resume_pending: bool = False, status: RefreshStatus | None = None,
    pause_control: Any | None = None, release_semantic_worker: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Process existing photo work, followed by ready video posters in the same bounded page."""
    from photo_search.face import service as face_service
    from photo_search.media.cache import MediaCache
    from photo_search.media.video_processing import POSTER_SPEC

    photo = _photo_face_stage(
        catalog, data_root, assets, source_detail=source_detail, engine_cache=engine_cache,
        source_ids=source_ids, recover_cr2=recover_cr2, cancel_check=cancel_check,
        resume_pending=resume_pending, status=status, pause_control=pause_control,
        release_semantic_worker=release_semantic_worker,
    )
    if photo.get("state") == STAGE_FAILED:
        return photo
    ids = sorted({int(value) for value in assets})[:ENRICH_LIMIT]
    if resume_pending and len(ids) < ENRICH_LIMIT:
        pending = _video_face_backlog(catalog, scopes=source_ids, limit=ENRICH_LIMIT - len(ids))
        ids = sorted(set(ids) | pending)
    if not ids:
        return photo
    cache = MediaCache.open(data_root)
    candidates = []
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        marks = ",".join("?" for _ in batch)
        rows = catalog.read_all(
            "SELECT v.asset_id,v.input_revision FROM asset_video_metadata v JOIN assets a "
            "ON a.asset_id=v.asset_id AND a.sha256=v.input_revision "
            f"WHERE v.asset_id IN ({marks}) AND v.processor_id=? AND v.probe_status='READY' "
            "AND v.poster_time_ms IS NOT NULL", (*batch, POSTER_SPEC.processor_id),
        )
        candidates.extend(int(row["asset_id"]) for row in rows if cache.is_published(
            cache.artifact_path(spec=POSTER_SPEC, sha256=str(row["input_revision"]))))
    if not candidates:
        return photo
    if cancel_check is not None and cancel_check():
        return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": len(candidates), "steps": 0}
    if photo.get("state") == STAGE_SKIPPED and photo.get("reason"):
        return {**photo, "targets": int(photo.get("targets", 0)) + len(candidates)}
    try:
        if engine_cache is not None:
            engine_cache.verified_weights(data_root)
        else:
            from photo_search.face import weights as face_weights
            face_weights.resolve_and_verify(data_root)
    except CatalogError as error:
        return {"state": STAGE_SKIPPED, "reason": str(error.code),
                "targets": int(photo.get("targets", 0)) + len(candidates), "steps": int(photo.get("steps", 0))}
    steps = 0
    while True:
        if pause_control is not None and pause_control.requested():
            if engine_cache is not None:
                engine_cache.release_sessions()
            pause_control.checkpoint()
        def allowed() -> bool:
            return not ((cancel_check is not None and cancel_check()) or
                        (pause_control is not None and pause_control.requested()))
        result = face_service.detect(
            catalog, data_root=data_root, asset_ids=candidates, video_poster=True, video_hd=True,
            video_source_ids=source_ids,
            engine_cache=engine_cache, include_decisions=False, claim_check=allowed,
            release_semantic_worker=release_semantic_worker,
            progress_callback=lambda update: _set_activity(
                status, phase="face", detail="processing_faces",
                completed=steps + int(update.get("steps") or 0), total=len(candidates),
                cycle="video-poster-face",
            ),
        )
        steps += int(result["run"].get("steps", 0))
        if cancel_check is not None and cancel_check():
            return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": len(candidates), "steps": steps}
        if pause_control is None or not pause_control.requested():
            break
    if result["run"].get("reason") in ("BACKGROUND_MODEL_SLOT_BUSY", "CANCELLED"):
        return {"state": STAGE_FAILED, "reason": result["run"]["reason"], "targets": len(candidates), "steps": steps}
    for start in range(0, len(candidates), 500):
        batch = candidates[start:start + 500]
        marks = ",".join("?" for _ in batch)
        blocked = catalog.read_one(
            "SELECT 1 FROM jobs j JOIN asset_video_metadata v ON CAST(j.subject_id AS INTEGER)=v.asset_id "
            "AND j.input_revision=v.input_revision AND j.task_type='video_poster_face_v2_' || CAST(v.poster_time_ms AS TEXT) "
            f"WHERE v.asset_id IN ({marks}) AND j.subject_type='asset' AND j.processor_id='face-model@1' "
            "AND j.state='BLOCKED' AND j.last_error_code='ARTIFACT_MISSING' LIMIT 1", tuple(batch),
        )
        if blocked:
            return {"state": STAGE_FAILED, "reason": "ARTIFACT_MISSING", "targets": len(candidates), "steps": steps}
    return {"state": STAGE_OK, "targets": int(photo.get("targets", 0)) + len(candidates),
            "queued": int(photo.get("queued", 0)) + int(result["enqueue"]["queued"]),
            "steps": int(photo.get("steps", 0)) + steps,
            "association": int(photo.get("association", 0)) + int(result.get("association", {}).get("processed", 0))}


def _photo_face_stage(
    catalog: Any, data_root: Any, assets: set[int], *, source_detail: bool = True,
    engine_cache: Any | None = None, source_ids: Sequence[int | None] = (None,),
    recover_cr2: bool = False, cancel_check: Callable[[], bool] | None = None,
    resume_pending: bool = False,
    status: RefreshStatus | None = None,
    pause_control: Any | None = None,
    release_semantic_worker: Callable[[], None] | None = None,
) -> dict[str, Any]:
    from photo_search.face import contract as face_contract
    from photo_search.face import service as face_service
    from photo_search.face import weights as face_weights

    fresh_assets = sorted({int(asset_id) for asset_id in assets})[:ENRICH_LIMIT]
    fresh_assets = sorted(_photo_enrichment_ids(catalog, set(fresh_assets)))
    assets = set(fresh_assets)
    task_type = (
        face_contract.FACE_DETAIL_AUTO_TASK_TYPE
        if source_detail
        else face_contract.FACE_TASK_TYPE
    )
    pending_limit = max(0, ENRICH_LIMIT - len(fresh_assets))
    if resume_pending and pending_limit:
        assets.update(
            _pending_face_asset_ids(
                catalog,
                task_type=task_type,
                processor_id=face_contract.FACE_PROCESSOR_ID,
                source_ids=source_ids,
                limit=pending_limit,
            )
        )
        assets = _photo_enrichment_ids(catalog, assets)
    if not assets:
        return {"state": STAGE_SKIPPED_NO_TARGETS, "targets": 0, "steps": 0}
    try:
        if engine_cache is not None:
            engine_cache.verified_weights(data_root)
        else:
            face_weights.resolve_and_verify(data_root)
    except CatalogError as error:
        return {
            "state": STAGE_SKIPPED,
            "reason": str(error.code),
            "targets": len(assets),
            "steps": 0,
        }
    face_total = len(assets)
    face_cycle = f"face:{uuid.uuid4().hex}"
    _set_activity(
        status,
        phase="face",
        detail="loading_model",
        completed=0,
        total=face_total,
        cycle=face_cycle,
        mark_progress=False,
    )
    artifact_revision = (
        face_contract.FACE_DETAIL_ARTIFACT_REVISION
        if source_detail
        else face_contract.FACE_ARTIFACT_REVISION
    )
    recovery: dict[str, int] = {}
    try:
        # Preflight retains the existing bounded deferral and cancellation behavior.
        # Actual face work takes a fresh permit before each scheduler claim.
        _set_activity(
            status,
            phase="face",
            detail="waiting_model",
            completed=0,
            total=face_total,
            waiting_reason="MODEL_RESOURCE",
            cycle=face_cycle,
            mark_progress=False,
        )
        total_steps = 0
        total_queued = 0
        total_association = 0
        pause_observed = False

        def face_claim_allowed() -> bool:
            nonlocal pause_observed
            if cancel_check is not None and cancel_check():
                return False
            if pause_observed or (pause_control is not None and pause_control.requested()):
                pause_observed = True
                return False
            return True

        while True:
            pause_observed = False
            # Preserve the existing bounded/cancellable preflight and its durable
            # deferral behavior; never keep this permit across preparation or detect.
            with _background_model_slot(
                cancel_check, pause_control=pause_control,
                before_pause=None if engine_cache is None else engine_cache.release_sessions,
            ):
                pass
            _set_activity(
                status,
                phase="face",
                detail="processing_faces",
                completed=total_steps,
                total=face_total,
                cycle=face_cycle,
            )
            if recover_cr2 and not recovery:
                from photo_search.refresh.cr2_recovery import recover_cr2_format_failures

                recovery = recover_cr2_format_failures(
                    catalog,
                    data_root=data_root,
                    asset_ids=sorted(assets)[:ENRICH_LIMIT],
                    source_ids=source_ids,
                    task_type=task_type,
                    processor_id=face_contract.FACE_PROCESSOR_ID,
                    artifact_revision=artifact_revision,
                )
            result = face_service.detect(
                catalog, data_root=data_root, asset_ids=sorted(assets)[:ENRICH_LIMIT],
                source_detail=bool(source_detail),
                refresh_detail=bool(source_detail),
                engine_cache=engine_cache,
                include_decisions=False,
                **({"claim_check": face_claim_allowed} if pause_control is not None or cancel_check is not None else {}),
                **({"release_semantic_worker": release_semantic_worker} if release_semantic_worker is not None else {}),
                progress_callback=lambda update: _face_activity(
                    status, update, offset=total_steps, total=face_total, cycle=face_cycle,
                ),
            )
            total_steps += int(result["run"]["steps"])
            run_reason = result["run"].get("reason")
            if run_reason in ("CANCELLED", "BACKGROUND_MODEL_SLOT_BUSY") and not pause_observed:
                if run_reason == "BACKGROUND_MODEL_SLOT_BUSY":
                    raise _BackgroundModelSlotBusy()
                raise _BackgroundModelSlotCancelled()
            total_queued = int(result["enqueue"]["queued"])
            if isinstance(result.get("association"), dict):
                association = result["association"]
                total_association += int(association.get("processed", association.get("reconciled", 0)))
            if cancel_check is not None and cancel_check():
                raise _BackgroundModelSlotCancelled()
            if pause_control is None or not (pause_observed or pause_control.requested()):
                break
            if engine_cache is not None:
                engine_cache.release_sessions()
            pause_control.checkpoint()
            if cancel_check is not None and cancel_check():
                raise _BackgroundModelSlotCancelled()

    except (_BackgroundModelSlotBusy, _BackgroundModelSlotCancelled) as error:
        queued = _persist_deferred_face_jobs(
            catalog,
            face_service,
            face_contract,
            assets=assets,
            source_detail=source_detail,
        )
        code = "MODEL_RESOURCE_BUSY" if isinstance(error, _BackgroundModelSlotBusy) else "CANCELLED"
        message = (
            "background model resources stayed busy; face work was queued for a later refresh"
            if code == "MODEL_RESOURCE_BUSY"
            else "face stage was cancelled while waiting for model resources; face work was queued for a later refresh"
        )
        return {
            "state": STAGE_FAILED,
            "reason": code,
            "code": code,
            "message": message,
            "targets": len(assets),
            "queued": int(queued.get("queued", 0)),
            "steps": total_steps,
            "deferred": len(assets),
        }
    return {
        "state": STAGE_OK,
        "targets": int(result["enqueue"]["targets"]),
        "queued": total_queued,
        "steps": total_steps,
        "association": total_association,
        **recovery,
    }


def _pending_face_asset_ids(
    catalog: Any,
    *,
    task_type: str,
    processor_id: str,
    source_ids: Sequence[int | None],
    limit: int,
) -> set[int]:
    """Find durable face work deferred by an earlier refresh, bounded to this scope."""
    source_filter = ""
    parameters: list[Any] = [
        str(task_type),
        str(processor_id),
        int(catalog.now_ms()),
    ]
    if source_ids and None not in source_ids:
        selected = sorted({int(source_id) for source_id in source_ids})
        if not selected:
            return set()
        source_filter = (
            "AND EXISTS (SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id "
            "AND l.availability='PRESENT' AND l.source_id IN ("
            + ",".join("?" for _ in selected)
            + ")) "
        )
        parameters.extend(selected)
    parameters.append(max(0, int(limit)))
    rows = catalog.read_all(
        "SELECT a.asset_id FROM jobs j JOIN assets a "
        "ON j.subject_id=CAST(a.asset_id AS TEXT) AND j.input_revision=a.sha256 "
        "WHERE j.subject_type='asset' AND j.task_type=? AND j.processor_id=? "
        "AND (j.state IN ('QUEUED','RETRY_WAIT') OR "
        "(j.state='RUNNING' AND j.lease_expires_at IS NOT NULL AND j.lease_expires_at<=?)) "
        "AND a.state='ACTIVE' "
        + source_filter
        + "ORDER BY a.asset_id LIMIT ?",
        tuple(parameters),
    )
    return {int(row["asset_id"]) for row in rows}


def _persist_deferred_face_jobs(
    catalog: Any,
    face_service: Any,
    face_contract: Any,
    *,
    assets: set[int],
    source_detail: bool,
) -> dict[str, int]:
    """Persist the bounded work set only after a refresh cannot run it now."""
    targets = face_service.face_targets(
        catalog, asset_ids=sorted(assets)[:ENRICH_LIMIT]
    )
    if source_detail:
        from photo_search.face.detail_policy import restore

        targets = [
            target
            for target in targets
            if not restore(
                catalog,
                asset_id=int(target["asset_id"]),
                input_revision=str(target["input_revision"]),
                reuse_ready=True,
            )
        ]
    return face_service.enqueue_targets(
        catalog,
        targets,
        now_ms=catalog.now_ms(),
        task_type=(
            face_contract.FACE_DETAIL_AUTO_TASK_TYPE
            if source_detail
            else face_contract.FACE_TASK_TYPE
        ),
    )


def _ocr_stage(
    catalog: Any, data_root: Any, assets: set[int], *,
    source_ids: Sequence[int | None] = (None,), recover_cr2: bool = False,
    cancel_check: Callable[[], bool] | None = None,
    engine_cache: Any | None = None,
    status: RefreshStatus | None = None,
    pause_control: Any | None = None,
) -> dict[str, Any]:
    from photo_search.ocr import contract as ocr_contract
    from photo_search.ocr import service as ocr_service
    from photo_search.ocr import weights as ocr_weights

    assets = _photo_enrichment_ids(catalog, assets)
    if not assets:
        return {"state": STAGE_SKIPPED_NO_TARGETS, "targets": 0, "steps": 0}
    if cancel_check is not None and cancel_check():
        return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": len(assets),
                "queued": 0, "steps": 0}
    try:
        ocr_weights.resolve_and_verify(data_root)
    except CatalogError as error:
        if cancel_check is not None and cancel_check():
            return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": len(assets),
                    "queued": 0, "steps": 0}
        return {
            "state": STAGE_SKIPPED,
            "reason": str(error.code),
            "targets": len(assets),
            "steps": 0,
        }
    if cancel_check is not None and cancel_check():
        return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": len(assets),
                "queued": 0, "steps": 0}
    targets = ocr_service.ocr_targets(catalog, asset_ids=sorted(assets)[:ENRICH_LIMIT])
    if cancel_check is not None and cancel_check():
        return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": len(targets),
                "queued": 0, "steps": 0}
    processor_id = ocr_service.processor_id_for_request("auto")
    ocr_total = len(targets)
    ocr_cycle = f"ocr:{uuid.uuid4().hex}"
    _set_activity(
        status,
        phase="ocr",
        detail="loading_model",
        completed=0,
        total=ocr_total,
        cycle=ocr_cycle,
        mark_progress=False,
    )
    recovery: dict[str, int] = {}
    if recover_cr2:
        from photo_search.refresh.cr2_recovery import recover_cr2_format_failures

        recovery = recover_cr2_format_failures(
            catalog,
            data_root=data_root,
            asset_ids=[int(target["asset_id"]) for target in targets],
            source_ids=source_ids,
            task_type=ocr_contract.OCR_TASK_TYPE,
            processor_id=processor_id,
            artifact_revision=ocr_contract.OCR_ARTIFACT_REVISION,
        )
    if cancel_check is not None and cancel_check():
        return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": len(targets),
                "queued": 0, "steps": 0, **recovery}
    enqueued = ocr_service.enqueue_targets(catalog, targets, now_ms=catalog.now_ms())
    if cancel_check is not None and cancel_check():
        return {"state": STAGE_FAILED, "reason": "CANCELLED", "targets": len(targets),
                "queued": int(enqueued["queued"]), "steps": 0}
    total_steps = 0
    pause_observed = False

    def ocr_should_stop() -> bool:
        nonlocal pause_observed
        if cancel_check is not None and cancel_check():
            return True
        if pause_control is not None and pause_control.requested():
            pause_observed = True
            return True
        return False

    while True:
        pause_observed = False
        run = ocr_service.run_queue(
            catalog, data_root=data_root, worker_id="library-refresh",
            asset_ids=[int(target["asset_id"]) for target in targets],
            stop_check=ocr_should_stop,
            engine_cache=engine_cache,
            progress_callback=lambda update: _set_activity(
                status,
                phase="ocr",
                detail=str(update.get("detail") or "recognizing_text"),
                completed=total_steps + int(update.get("steps") or 0),
                total=ocr_total,
                waiting_reason=update.get("waiting_reason"),
                cycle=ocr_cycle,
                mark_progress=update.get("waiting_reason") is None,
            ),
        )
        total_steps += int(run["steps"])
        if (pause_control is None or not (pause_observed or pause_control.requested())
                or (cancel_check is not None and cancel_check())):
            break
        if engine_cache is not None:
            engine_cache.release_sessions()
        pause_control.checkpoint()
        if cancel_check is not None and cancel_check():
            break
    run["steps"] = total_steps

    if run.get("waiting_gpu") or run.get("stopped"):
        return {
            "state": STAGE_FAILED,
            "reason": "CANCELLED" if run.get("stopped") else "BACKGROUND_MODEL_SLOT_BUSY",
            "targets": len(targets), "queued": int(enqueued["queued"]),
            "steps": int(run["steps"]), "pending_jobs": int(run["pending_jobs"]),
        }
    return {
        "state": STAGE_OK,
        "targets": len(targets),
        "queued": int(enqueued["queued"]),
        "steps": int(run["steps"]),
        "pending_jobs": int(run["pending_jobs"]),
        "cpu_fallbacks": list(run.get("cpu_fallbacks", [])),
        **recovery,
    }


# ------------------------------------------------------------------------------- helpers
def _python_scheduler(
    catalog: Any, spec: Any, *, now_ms: int, capability: Callable[..., Any], provider: str
) -> Any:
    """A scheduler with the pure-Python runtime capability of the non-model processors."""
    from photo_search.scheduler import engine as scheduler_engine

    scheduler = scheduler_engine.Scheduler(
        catalog,
        [spec],
        lease_seconds=catalog.lease_seconds,
        lease_clock=catalog.lease_now_ms,
    )
    snapshot = capability(now_ms=int(now_ms))
    scheduler.record_capability(snapshot, now_ms=int(now_ms))
    scheduler.record_qualification(
        processor_id=str(spec.processor_id),
        spec_revision=str(spec.spec_revision),
        device="cpu",
        precision=str(spec.supported_precisions[0]),
        provider_name=str(provider),
        runtime_package_id=str(spec.runtime_package_id),
        now_ms=int(now_ms),
        note="pure-Python EXIF reader, no model weights, CPU only",
    )
    return scheduler


def _drain(
    scheduler: Any, executor: Callable[[dict[str, Any]], dict[str, Any]], *, cap: int,
    stop_check: Callable[[], bool] | None = None,
) -> int:
    steps = 0
    while steps < max(int(cap), 0):
        if stop_check is not None and stop_check():
            break
        if not scheduler.run_once(
            executor, worker_id="library-refresh", now_ms=scheduler.catalog.now_ms()
        ):
            break
        steps += 1
    return steps


def _assets_with_hash(catalog: Any, asset_ids: Sequence[int]) -> list[dict[str, Any]]:
    if not asset_ids:
        return []
    placeholders = ", ".join("?" for _ in asset_ids)
    return [
        {"asset_id": int(row["asset_id"]), "input_revision": str(row["sha256"])}
        for row in catalog.read_all(
            f"SELECT asset_id, sha256 FROM assets WHERE asset_id IN ({placeholders}) "
            "ORDER BY asset_id",
            tuple(int(value) for value in asset_ids),
        )
    ]


def _enqueue_assets(catalog: Any, targets: Sequence[dict[str, Any]], *, spec: Any, now_ms: int) -> int:
    """Queue one job per target; the five-field logical key makes this idempotent."""
    created = 0
    with catalog.write() as connection:
        for target in targets:
            before = connection.execute(
                "SELECT COUNT(*) AS n FROM jobs WHERE subject_type = 'asset' AND subject_id = ? "
                "AND input_revision = ? AND task_type = ? AND processor_id = ?",
                (
                    str(int(target["asset_id"])),
                    str(target["input_revision"]),
                    str(spec.task_type),
                    str(spec.processor_id),
                ),
            ).fetchone()["n"]
            jobs.enqueue(
                connection,
                subject_type="asset",
                subject_id=str(int(target["asset_id"])),
                input_revision=str(target["input_revision"]),
                task_type=str(spec.task_type),
                processor_id=str(spec.processor_id),
                now_ms=int(now_ms),
            )
            if not int(before):
                created += 1
    return created


def _elapsed_ms(started: float) -> int:
    return int(round((time.perf_counter() - started) * 1000))


__all__ = [
    "BUILD_PAGE_SIZE",
    "ENRICH_LIMIT",
    "PROJECTION_BATCH_SIZE",
    "REFRESH_MODE_BUILD",
    "REFRESH_MODE_DAILY",
    "REFRESH_MODES",
    "SEMANTIC_BATCH_LIMIT",
    "refresh_library",
]
