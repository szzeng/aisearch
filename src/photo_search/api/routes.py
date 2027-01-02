"""The read-only business API plus the controlled file endpoints (architecture §10.2).

Writes use the application's owned connection on the event loop. Expensive browse
and search work uses a bounded pool with thread-owned catalog connections.
Media generation separately owns read-only worker connections and bounded worker slots;
reading published media bytes also stays in a worker thread.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import ipaddress
import json
import secrets
import sqlite3
import sys
import threading
from bisect import bisect_right
from collections.abc import Coroutine, Mapping
from concurrent.futures import Future
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import date
from email.utils import formatdate
from functools import partial
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Body, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from photo_search import photo_collections, photo_smart_collections
from photo_search.api import random_browse
from photo_search.api import timeline as timeline_queries
from photo_search.api.catalog_reads import (
    run_catalog_projection,
    run_catalog_read,
    run_catalog_search,
)
from photo_search.api.context import ApiContext
from photo_search.api.errors import (
    MEDIA_NOT_READY,
    SESSION_INVALID,
    VALIDATION_ERROR,
    ApiError,
)
from photo_search.api.files import (
    OpenedFileResponse,
    artifact_etag,
    content_disposition,
    list_asset_locations,
    media_type_for,
    original_etag,
    parse_range,
    resolve_observed_location_row,
    resolve_optional_location_rows,
    resolve_present_location,
    resolve_present_location_rows,
    resolve_registered_location,
    resolve_registered_location_rows,
    resolve_source_relative_location,
    safe_display_filename,
)
from photo_search.api.local_actions import perform_local_action
from photo_search.api.media_generation import check_media_source
from photo_search.api.media_generation import (
    generate_one as _generate_one_core,
)
from photo_search.api.media_generation import (
    generate_one_in_worker as _generate_one_in_worker_core,
)
from photo_search.api.models import (
    AssetDetail,
    AssetFaceReviewResponse,
    AssetListResponse,
    AssetLocalActionRequest,
    AssetOrder,
    AssetPlaceResponse,
    AssetQuerySessionValidationModel,
    CapabilitiesResponse,
    CreatePersonFromFaceRequest,
    CreatePersonFromFaceResponse,
    FaceControlState,
    FaceCorrectionBatchRequest,
    FaceCorrectionRequest,
    FaceDetailBatchRequest,
    FaceInboxVisibilityRequest,
    FaceInboxVisibilityResponse,
    FaceListResponse,
    FaceOperationResponse,
    FaceRegroupRequest,
    FaceRegroupResponse,
    FaceRematchRequest,
    FavoriteBatchRequest,
    FavoriteBatchResponse,
    FavoriteListResponse,
    FavoriteStatesResponse,
    FavoriteWriteResponse,
    FeedbackListResponseModel,
    FeedbackRequestModel,
    FeedbackResponseModel,
    GeoFactResponse,
    ImageSearchResultModel,
    JobListResponse,
    JobRecord,
    LibraryRefreshPauseRequest,
    LibraryRefreshRequest,
    LibraryRefreshStatus,
    MappingGroup,
    MappingListResponse,
    MappingOperationResponse,
    PageCapabilitiesResponse,
    PersonCollectionFaceMembersRequest,
    PersonCollectionMembersRequest,
    PersonCollectionNameRequest,
    PersonCoverRequest,
    PersonListResponse,
    PersonMergeRequest,
    PersonNameRequest,
    PersonOperationResponse,
    PersonRecord,
    PersonSplitOperationResponse,
    PersonSplitRequest,
    PersonVisibilityRequest,
    PersonVisibilityResponse,
    PhotoCollectionAppendFromSearchRequest,
    PhotoCollectionCreateRequest,
    PhotoCollectionDeleteRequest,
    PhotoCollectionFromSearchRequest,
    PhotoCollectionMembersRequest,
    PhotoCollectionRenameRequest,
    PhotoSmartCollectionDeleteRequest,
    PhotoSmartCollectionFromSearchRequest,
    PhotoSmartCollectionRenameRequest,
    PhotoSmartExclusionRequest,
    PhotoSmartRefreshRequest,
    PhotoSmartRuleReplaceRequest,
    PhotoSmartSaveStaticRequest,
    PlaceAssignmentRequest,
    PlaceAwareSearchRequestModel,
    PlaceBatchRequest,
    PlaceCoverageResponse,
    PlaceCreateRequest,
    PlaceDatasetStateResponse,
    PlaceListResponse,
    PlaceOperationResponse,
    PlacePatchRequest,
    PlaceRecord,
    PlaceStateFilter,
    ScanRequestResponse,
    SchedulerStateResponse,
    SearchProfileActivateRequest,
    SearchProfileActivationResponse,
    SearchProfileResponse,
    SearchRequestModel,
    SearchResultModel,
    SessionResponse,
    SimilarAssetSearchRequestModel,
    SimilarAssetSearchResultModel,
    SimilarAssetSearchSessionValidationRequestModel,
    SourceCreateRequest,
    SourceDeleteResponse,
    SourceDetail,
    SourceListResponse,
    SourcePathsResponse,
    SourceRenameRequest,
    SourceSummary,
    SourceSummaryResponse,
    StatsResponse,
    TagCreateRequest,
    TagDecisionRequest,
    TagRecognitionRequest,
    TagUpdateRequest,
    TagWriteRequest,
)
from photo_search.api.queries import (
    OCR_TEXT_MAX_BYTES,
    _ocr_text_recheck,
    _ocr_text_snapshot,
    asset_detail,
    clamp_limit,
    job_detail,
    job_page,
    media_state,
    prepare_asset_page,
    random_asset_summaries,
    read_asset_page,
    source_list,
)
from photo_search.api.session import (
    COOKIE_PATH,
    COOKIE_SAMESITE,
    CSRF_COOKIE,
    SESSION_COOKIE,
    safe_redirect_target,
)
from photo_search.catalog.errors import (
    CATALOG_FILTER_REVISION_STALE,
    FACE_NOT_FOUND,
    INVALID_CURSOR,
    INVALID_STATE_TRANSITION,
    PROFILE_GENERATION_MISMATCH,
    RUNTIME_CAPABILITY_UNAVAILABLE,
    SEARCH_SESSION_EXPIRED,
    UPLOAD_TOO_LARGE,
    CatalogError,
)
from photo_search.catalog.migrate import catalog_info
from photo_search.config import catalog_db_path
from photo_search.face.weights import weights_present as face_weights_present
from photo_search.favorites import (
    favorite_states,
    list_favorites,
)
from photo_search.geo import resolver as geo_resolver
from photo_search.ingestion.service import CatalogService
from photo_search.media.cache import MediaCache
from photo_search.media.contract import (
    DETAIL_CONVERSION_LONG_EDGE,
    DETAIL_ORIGINAL_MAX_EDGE,
    DETAIL_ORIGINAL_MAX_PIXELS,
    FACE_CROP_PROCESSOR_ID,
    PREVIEW,
    PREVIEW_SPEC,
    RAW_PREVIEW_SPEC,
    SPECS,
    THUMBNAIL,
    spec_for,
)
from photo_search.media.decode import read_normalized_dimensions
from photo_search.media.face_crop import (
    crop_key,
    parse_bbox,
    probe_original_frame,
    recorded_face_frame,
    render_crop,
)
from photo_search.media.pipeline import require_unchanged
from photo_search.media.status import (
    MEDIA_STATE_FAILED,
    MEDIA_STATE_READY,
    MEDIA_STATE_UNSUPPORTED,
)
from photo_search.ocr.weights import weights_present as ocr_weights_present
from photo_search.persons import albums as person_albums
from photo_search.persons import collections as person_collections
from photo_search.persons.read import (
    clamp_page_limit as clamp_person_limit,
)
from photo_search.persons.read import (
    face_page,
    person_page,
)
from photo_search.persons.service import PersonService
from photo_search.places import albums as place_albums
from photo_search.places import backfill as place_backfill
from photo_search.places import choices as place_choices
from photo_search.places import cn_facets
from photo_search.places import datasets as place_datasets_module
from photo_search.places import revision as place_revision
from photo_search.places import search_picker as place_search_picker
from photo_search.places.contracts import fail as place_fail
from photo_search.places.service import PlaceService, clamp_place_limit
from photo_search.refresh import progress as refresh_progress
from photo_search.scheduler import state as scheduler_state
from photo_search.scheduler.contracts import CONTRACT_VERSION
from photo_search.scheduler.projection import (
    face_summary,
    index_summary,
    ocr_summary,
    scheduler_summary,
    search_perf_identity_summary,
    search_profile_summary,
    search_projection_summary,
)
from photo_search.search import perf_diagnostics
from photo_search.search.contracts import FeedbackRequest, SearchRequest
from photo_search.search.contracts import fail as search_fail
from photo_search.search.embedding import check_encoder_binding
from photo_search.search.profile import activate_profile, profile_projection
from photo_search.search.retrieval import (
    SearchScope,
    check_search_cancelled,
    person_condition,
    scope_condition,
)
from photo_search.search.service import (
    _person_authority_base,
    _projection_block,
    _resolve_profile,
    feedback_limit,
    list_feedback,
    resolve_request_binding,
    search_request,
    submit_feedback,
)
from photo_search.search.upload import (
    DEFAULT_LIMITS,
    UploadedImage,
    checked_query_vector,
    encode_image_query,
    image_encoder_of,
    image_query_identity,
    parse_multipart_form,
    stage_upload,
)
from photo_search.storage import quick_storage_summary
from photo_search.taken_time import read as taken_time_read

APP_VERSION = "0.8.5"

# Keep media out of HTTP caches; content-addressed application artifacts remain reusable.
ARTIFACT_CACHE_CONTROL = "no-store"
ORIGINAL_CACHE_CONTROL = "no-store"

router = APIRouter(prefix="/api/v1", tags=["photo-search"])
_OCR_ARTIFACT_READ_SLOTS = asyncio.Semaphore(2)
_LIVE_IDENTITY_READ_SLOTS = asyncio.Semaphore(2)
_FACE_CROP_DECODE_SLOTS = asyncio.Semaphore(2)
_RAW_FOREGROUND_SLOTS = asyncio.Semaphore(2)
_MEDIA_FOREGROUND_SLOTS = asyncio.Semaphore(2)
_MEDIA_CLASSIFY_SLOTS = asyncio.Semaphore(2)
_MEDIA_CACHE_IO_SLOTS = asyncio.Semaphore(2)
_ORIGINAL_IO_SLOTS = asyncio.Semaphore(2)
# Dimension probes share the existing decode slots; cap their admitted waiters.
_DETAIL_DIMENSION_MAX_PENDING = 16
_detail_dimension_pending = 0
_PLACE_CHOICES_MAX_PENDING = 16
_place_choices_pending = 0
_embedding_provider_check_tasks: dict[tuple[int, str, str], asyncio.Task[dict[str, Any]]] = {}


class _MediaStop:
    def __init__(self, shutdown: Any) -> None:
        self.shutdown = shutdown
        self.request = threading.Event()

    def is_set(self) -> bool:
        return self.request.is_set() or (self.shutdown is not None and self.shutdown.is_set())


def _raw_location(path: Path) -> bool:
    from photo_search.media.raw_cr2 import has_cr2_header
    if path.suffix.lower() == ".arw":
        return True
    try:
        with path.open("rb") as stream:
            return has_cr2_header(stream.read(16))
    except OSError:
        return True


def _locations_may_use_raw(rows: list[Any], asset_id: int) -> bool:
    # Match the first usable position; a RAW fallback is re-admitted explicitly.
    for row in rows:
        if str(row["availability"]) != "PRESENT":
            continue
        try:
            location = resolve_present_location_rows([row], asset_id)
        except (ApiError, CatalogError, OSError):
            continue
        return _raw_location(location.absolute_path)
    return True


async def _classify_raw(request: Request, call: Any, *args: Any) -> bool:
    stop = _MediaStop(context_of(request).shutdown_requested)
    return await _request_media_call(request, _MEDIA_CLASSIFY_SLOTS, call, *args, worker_stop=stop)


async def _bounded_media_call(slot: asyncio.Semaphore, call: Any, *args: Any,
                              worker_stop: _MediaStop, **kwargs: Any) -> Any:
    while True:
        if worker_stop.is_set():
            raise ApiError("MEDIA_INTERRUPTED", "media generation stopped during shutdown")
        try:
            await asyncio.wait_for(slot.acquire(), timeout=0.1)
            break
        except TimeoutError:
            continue
    try:
        if worker_stop.is_set():
            raise ApiError("MEDIA_INTERRUPTED", "media generation stopped during shutdown")
        work = asyncio.get_running_loop().run_in_executor(None, partial(call, *args, **kwargs))
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            worker_stop.request.set()
            await _drain_cancelled_task(work)
            raise
    finally:
        slot.release()


async def _wait_raw_publication(request: Request, paths: tuple[Path, ...], stop: _MediaStop) -> None:
    from photo_search.media import raw_publication

    while raw_publication.any_pending(paths):
        if stop.is_set():
            raise ApiError("MEDIA_INTERRUPTED", "media generation stopped during shutdown")
        if await request.is_disconnected():
            stop.request.set()
            raise ApiError("MEDIA_INTERRUPTED", "client disconnected", status=499)
        await asyncio.sleep(0.05)


async def _request_media_call(request: Request, slot: asyncio.Semaphore, call: Any, *args: Any,
                              worker_stop: _MediaStop, **kwargs: Any) -> Any:
    stopping = asyncio.Event()

    async def watch_disconnect() -> None:
        while not stopping.is_set():
            if await request.is_disconnected() or stopping.is_set():
                return
            await asyncio.sleep(0.1)

    work = asyncio.create_task(_bounded_media_call(
        slot, call, *args, worker_stop=worker_stop, **kwargs,
    ))
    watcher = asyncio.create_task(watch_disconnect())
    try:
        await asyncio.wait((work, watcher), return_when=asyncio.FIRST_COMPLETED)
        if work.done():
            return work.result()
        worker_stop.request.set()
        work.cancel()
        await _drain_cancelled_task(work)
        raise ApiError("MEDIA_INTERRUPTED", "client disconnected", status=499)
    except asyncio.CancelledError:
        worker_stop.request.set()
        work.cancel()
        await _drain_cancelled_task(work)
        raise
    finally:
        stopping.set()  # is_disconnected() can consume a simultaneous cancellation.
        watcher.cancel()
        await _drain_cancelled_task(watcher)


async def _media_source_check(request: Request, check: Any, *args: Any, **kwargs: Any) -> Any:
    return await _request_media_call(
        request, _MEDIA_CLASSIFY_SLOTS, check_media_source, service_of(request).catalog.db_path,
        check, *args, worker_stop=_MediaStop(context_of(request).shutdown_requested), **kwargs,
    )


async def _media_io(request: Request, call: Any, *args: Any, **kwargs: Any) -> Any:
    return await _request_media_call(
        request, _MEDIA_CACHE_IO_SLOTS, call, *args,
        worker_stop=_MediaStop(context_of(request).shutdown_requested), **kwargs,
    )


def _desktop_supported() -> bool:
    return sys.platform == "win32"


def context_of(request: Request) -> ApiContext:
    return request.app.state.api


def service_of(request: Request) -> CatalogService:
    return context_of(request).service()


def cache_of(request: Request) -> MediaCache:
    return service_of(request).media_cache()


def places_of(request: Request) -> PlaceService:
    """One place service per request over the request thread's own catalog connection."""
    return PlaceService(service_of(request).catalog)


def persons_of(request: Request) -> PersonService:
    """One person service per request over the request thread's own catalog connection."""
    return PersonService(service_of(request).catalog)


# ------------------------------------------------------------------------------ health
@router.get("/health", summary="Process-level readiness (no session required)")
async def health() -> dict[str, str]:
    """Unchanged P0-01 behaviour: no models, no catalog, no user data."""
    return {"status": "ok", "service": "photo-search"}


# ----------------------------------------------------------------------------- session
@router.get(
    "/session",
    response_model=SessionResponse,
    summary="Exchange the one-time local credential for a session cookie",
)
async def exchange_session(
    request: Request,
    token: str | None = None,
    redirect_to: str | None = Query(default=None, alias="next"),
) -> Response:
    """Burn the launcher credential and set the HttpOnly session plus CSRF cookies.

    Without ``next`` this is exactly the P1-04 behaviour: ``200`` plus the same JSON body
    and the same two cookies. With a safe same-origin ``next`` the exchange answers
    ``303 See Other`` instead, so the launcher link can drop the user straight on the
    front-end while still setting both cookies on the redirect response.
    """
    target = safe_redirect_target(redirect_to)
    context = context_of(request)
    session = context.sessions.exchange(token)
    if session is None:
        raise ApiError(
            SESSION_INVALID,
            "the session credential is not valid",
            details={"hint": "use the credential printed by the launcher; it is single-use"},
        )
    if target is None:
        response: Response = JSONResponse(
            status_code=200,
            content={
                "status": "ok",
                "csrf_token": session.csrf_token,
                "session_expires": "process",
            },
        )
    else:
        response = RedirectResponse(url=target, status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        session.session_id,
        httponly=True,
        samesite=COOKIE_SAMESITE,
        path=COOKIE_PATH,
    )
    response.set_cookie(
        CSRF_COOKIE,
        session.csrf_token,
        httponly=False,
        samesite=COOKIE_SAMESITE,
        path=COOKIE_PATH,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


# ------------------------------------------------------------------------ capabilities
@router.get(
    "/capabilities/page",
    response_model=PageCapabilitiesResponse,
    summary="Lightweight page startup facts without model initialization",
)
def page_capabilities(request: Request) -> dict[str, Any]:
    """Validate schema using a local read-only connection, without resolving the encoder.

    This sync route runs outside the event loop. It never uses the request-thread catalog
    service: catalog_info opens and closes its own read-only connection in this thread.
    """
    info = catalog_info(None, data_root=context_of(request).settings.data_root)
    error = info.get("error")
    if isinstance(error, dict) and error.get("code"):
        raise CatalogError(
            str(error["code"]),
            str(error.get("message") or "the catalog is not usable"),
            details=error.get("details") or None,
        )
    return {
        "app_version": APP_VERSION,
        "schema_version": info.get("schema_version"),
        "supported_schema_version": info.get("supported_schema_version"),
        "schema_status": str(info.get("status") or "unknown"),
    }


@router.get(
    "/capabilities",
    response_model=CapabilitiesResponse,
    summary="Build facts, media contract and access boundary (no user data)",
)
async def capabilities(request: Request) -> dict[str, Any] | Response:
    """Read-only build facts. Opens the catalog read-only, so it never writes anything."""
    # Capabilities use independent read-only probes even for an absent/old catalog;
    # opening the application's mutable Catalog here would change that contract.
    from photo_search.runtime.background_slot import cancel_foreground_waits_when

    context = context_of(request)
    cancelled = threading.Event()

    def read() -> dict[str, Any]:
        with cancel_foreground_waits_when(lambda: cancelled.is_set() or context.shutdown_requested.is_set()):
            return _capabilities_read(context)

    try:
        return await _disconnectable_work(request, asyncio.to_thread(read))
    finally:
        cancelled.set()


def _capabilities_read(context: ApiContext) -> dict[str, Any]:
    settings = context.settings
    info = catalog_info(None, data_root=settings.data_root)
    error = info.get("error")
    if isinstance(error, dict) and error.get("code"):
        raise CatalogError(
            str(error["code"]),
            str(error.get("message") or "the catalog is not usable"),
            details=error.get("details") or None,
        )
    # P2-02: the scheduler/runtime health summary is read through its own read-only
    # connection, so a catalog that predates migration 0002 simply reports ``None``.
    summary = scheduler_summary(catalog_db_path(settings.data_root)) or {}
    return {
        "app_version": APP_VERSION,
        "api_version": "v1",
        "schema_version": info.get("schema_version"),
        "supported_schema_version": info.get("supported_schema_version"),
        "writable": bool(info.get("writable")),
        "schema_status": str(info.get("status") or "unknown"),
        "journal_mode": info.get("journal_mode"),
        "controlled_reads": True,
        "session_required": True,
        "loopback_only": settings.loopback_only,
        "allowed_hosts": sorted(settings.effective_allowed_hosts()),
        "media": {kind: spec.as_dict() for kind, spec in SPECS.items()},
        "supported_input_formats": sorted(SPECS[THUMBNAIL].as_dict()["supported_input_formats"]),
        "scheduler": summary.get("scheduler"),
        "runtime": summary.get("runtime"),
        "qualification_evidence": int(summary.get("qualification_evidence") or 0),
        "indexing": index_summary(catalog_db_path(settings.data_root)),
        # P2-04 derived-search counts plus the P2-06A active profile (never any search
        # text, session token, coordinate or path).
        "search": _search_capabilities(context),
        # P3-01: how much of the library carries a current OCR document, how much is still
        # catching up, and whether the pinned weights are installed. Counts and states only:
        # no recognised text and no coordinate is projected here.
        "ocr": ocr_summary(
            catalog_db_path(settings.data_root),
            weights_present=ocr_weights_present(settings.data_root),
        ),
        # P3-02: how many assets carry *current* face facts, how many are still queued, how
        # the unnamed groups/suggestions and the independent candidate index are doing, and
        # which calibrated thresholds this build applies. Counts, states and thresholds only:
        # no bbox, no landmark, no vector and no path is projected here.
        "faces": face_summary(
            catalog_db_path(settings.data_root),
            weights_present=face_weights_present(settings.data_root),
        ),
    }


def _search_capabilities(context: ApiContext) -> dict[str, Any] | None:
    """Merge the read-only search facts of this catalog, or ``None`` when none exist.

    ``query_encoder_available`` is the honest answer to "can this process run the semantic
    channel at all?": this build ships no embedding adapter inside the API process
    (ADR-0003 §7), so a caller can disable the semantic entry instead of being refused.
    """
    db_path = catalog_db_path(context.settings.data_root)
    projection = search_projection_summary(db_path)
    profile = search_profile_summary(db_path)
    if projection is None and profile is None:
        return None
    served_model = active_embedding_model(context, profile)
    try:
        query_encoder = context.query_encoder()
    except CatalogError as error:
        if error.details.get("reason") != "MODEL_RESOURCE_BUSY":
            raise
        query_encoder = None
        query_encoder_state = "BUSY"
    else:
        query_encoder_state = (
            "AVAILABLE" if query_encoder is not None else
            "DAMAGED" if context._encoder_failure_code else
            "MODEL_MISSING" if served_model is not None and not served_model.get("installed") else
            "UNAVAILABLE"
        )
    return {
        **(projection or {}),
        **(profile or {}),
        "query_encoder_available": query_encoder is not None,
        "query_encoder_state": query_encoder_state,
        "query_encoder_failure": context._encoder_failure_code,
        "active_embedding_model": served_model,
    }


def active_embedding_model(context: Any, profile: Any) -> dict[str, Any] | None:
    """The *served* semantic model of this catalog, named without loading it (P4-Embedding-Arch).

    The served space comes from the active generation, so the page can say which model is
    answering and whether the P4-02Y-W strong-match statistic belongs to it - without starting a
    worker, opening a model directory or leaking a path.
    """
    from photo_search.models.embedding.registry import registry_for
    from photo_search.search.service import strong_match_policy

    # The *served* generation is the one the active profile names. ``active_generations`` lists
    # every generation whose own space is marked active (ADR-0003 §8 keeps one per space), so
    # picking the first one would name another space's model as soon as two providers are
    # installed - the profile's own ``image_generation_id`` is what decides.
    generations = (profile or {}).get("active_generations") or []
    active_generation_id = str((profile or {}).get("active_image_generation_id") or "")
    served = next(
        (
            item
            for item in generations
            if str(item.get("generation_id") or "") == active_generation_id
        ),
        None,
    )
    if served is None:
        return None
    space_id = str(served.get("space_id") or "")
    if not space_id:
        return None
    provider_id = space_id.split(":", 1)[0]
    registry = registry_for(context.settings.data_root)
    from photo_search.models.embedding.cli import read_active_profile

    active = read_active_profile(context.settings.data_root)
    entry = None
    if active and active.get("processor_id"):
        if str(active.get("generation_id") or "") == active_generation_id:
            try:
                exact = registry.for_processor(active["processor_id"])
                if exact.identity.space_id == space_id:
                    entry = exact
            except CatalogError:
                pass
    else:
        entry = registry.for_space(space_id)
    return {
        "provider_id": provider_id,
        "space_id": space_id,
        "display_name": None if entry is None else str(entry.display_name),
        "adapter": None if entry is None else str(entry.adapter),
        "dimension": None if entry is None else int(entry.identity.dimension),
        "installed": bool(entry is not None and entry.installed),
        "reason": "PROVIDER_UNKNOWN" if entry is None else str(entry.reason),
        "strong_match_available": bool(strong_match_policy(space_id)),
    }


# -------------------------------------------------------------------------- scheduler
@router.post(
    "/scheduler/pause",
    response_model=SchedulerStateResponse,
    summary="Persistently stop claiming new background work",
)
async def pause_scheduler(request: Request) -> dict[str, Any]:
    """Idempotent: repeating a pause that is already persisted changes nothing.

    Pausing never touches a live lease, so a running execution may still heartbeat and
    finish legally (architecture §6.2: pause is a scheduler strategy, not a job state).
    """
    service = service_of(request)
    now_ms = service.catalog.now_ms()
    with service.catalog.write() as connection:
        snapshot, changed = scheduler_state.set_paused(connection, paused=True, now_ms=now_ms)
    return {**snapshot.as_dict(), "changed": changed, "reason": None}


@router.post(
    "/scheduler/resume",
    response_model=SchedulerStateResponse,
    summary="Resume background claiming from the persistent queue",
)
async def resume_scheduler(request: Request) -> dict[str, Any]:
    service = service_of(request)
    now_ms = service.catalog.now_ms()
    with service.catalog.write() as connection:
        snapshot, changed = scheduler_state.set_paused(connection, paused=False, now_ms=now_ms)
    return {**snapshot.as_dict(), "changed": changed, "reason": None}


# ------------------------------------------------------------------------------- stats
_MEDIA_SUMMARY_FIELDS = (
    "processor_id",
    "long_edge",
    "published",
    "pending",
    "source_missing",
    "failed",
    "unsupported",
    "failure_codes",
    "published_files",
    "published_bytes",
    "temp_files",
    "stale_versions",
)


@router.get("/stats", response_model=StatsResponse, summary="Counts plus artifact coverage")
async def stats(request: Request) -> dict[str, Any]:
    service = service_of(request)
    return await run_catalog_read(service.catalog, _stats_read, data_root=service.data_root)


def _stats_read(catalog: Any, *, data_root: Path) -> dict[str, Any]:
    service = CatalogService(catalog, data_root=data_root)
    report = service.media_report()
    media = {
        kind: {field: bucket.get(field) for field in _MEDIA_SUMMARY_FIELDS}
        for kind, bucket in report["kinds"].items()
    }
    return {
        "counts": service.counts(),
        "media": media,
        "assets_examined": int(report["assets_examined"]),
        "assets_total": int(report["assets_total"]),
        "partial": bool(report["partial"]),
        "indexing": index_summary(service.catalog.db_path),
    }


@router.get("/storage/summary", summary="Read-only quick storage overview")
async def storage_summary(request: Request) -> dict[str, Any]:
    """Quick accounting only; never recursively walks local storage directories."""
    return quick_storage_summary(service_of(request).data_root)


@router.get("/storage/library-retention", summary="Read-only unavailable-photo retention preview")
async def storage_library_retention(
    request: Request,
    after_asset_id: int = Query(default=0, ge=0, le=9223372036854775807),
    limit: int = Query(default=50, ge=1, le=50),
) -> dict[str, Any]:
    """Summarize missing locations without inferring deletion or changing the catalog."""
    from photo_search.library_retention import library_retention_preview

    catalog = service_of(request).catalog
    result = library_retention_preview(catalog, after_asset_id=after_asset_id, limit=limit)
    from photo_search.library_retention import (
        library_retention_automatic_settings,
        library_retention_run_progress,
    )

    result["automatic"] = library_retention_automatic_settings(catalog)
    result["latest_run"] = library_retention_run_progress(catalog)
    return result


@router.get("/storage/library-retention/assets/{asset_id}/cached-thumbnail")
async def storage_library_retention_cached_thumbnail(request: Request, asset_id: int) -> Response:
    """Serve an existing managed thumbnail only; never resolve or decode an original."""
    from photo_search.media.video_processing import POSTER_SPEC

    service = service_of(request)
    row = service.catalog.read_one(
        "SELECT sha256 FROM assets a WHERE a.asset_id=? AND NOT EXISTS "
        "(SELECT 1 FROM asset_retention_barriers b WHERE b.asset_id=a.asset_id AND b.state='ACTIVE')",
        (asset_id,),
    )
    if row is None:
        return Response(status_code=404, headers={"Cache-Control": "no-store"})
    cache = service.media_cache()
    for spec in (POSTER_SPEC, spec_for(THUMBNAIL)):
        path = cache.artifact_path(spec=spec, sha256=str(row["sha256"]))
        if await _media_io(request, cache.is_published, path):
            try:
                payload = await _media_io(request, path.read_bytes)
            except OSError:
                continue
            return Response(content=payload, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    return Response(status_code=404, headers={"Cache-Control": "no-store"})


@router.get("/storage/library-retention/assets/{asset_id}")
async def storage_library_retention_asset(request: Request, asset_id: int) -> dict[str, Any]:
    from photo_search.library_retention import _cleanup_preflight

    with service_of(request).catalog.read_snapshot() as connection:
        locations = connection.execute(
            "SELECT availability FROM file_locations WHERE asset_id=?", (asset_id,)
        ).fetchall()
        zero = not locations
        blockers = _cleanup_preflight(connection, asset_id=asset_id, require_expired=False, zero_location=zero)
        return {"eligible": not blockers, "zero_location": zero, "blockers": blockers}


@router.post("/storage/library-retention/cleanup", summary="Start confirmed unavailable-photo cleanup")
async def storage_library_retention_cleanup(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if payload.get("confirmed") is not True:
        raise ApiError("INVALID_REQUEST", "explicit cleanup confirmation is required", status=400)
    from photo_search.library_retention import (
        create_library_retention_run,
        library_retention_run_progress,
    )

    context = context_of(request)
    scope = payload.get("scope", "MISSING")
    if not isinstance(scope, str) or scope not in {"MISSING", "ZERO_LOCATION", "UNIFIED", "SINGLE"}:
        raise ApiError("INVALID_REQUEST", "invalid cleanup scope", status=400)
    asset_id = payload.get("asset_id")
    if scope == "SINGLE" and (type(asset_id) is not int or asset_id <= 0):
        raise ApiError("INVALID_REQUEST", "invalid asset id", status=400)
    created = create_library_retention_run(
        service_of(request).catalog, mode="MANUAL",
        cleanup_scope=scope if scope in {"MISSING", "ZERO_LOCATION"} else "MISSING",
        authorization_key=scope if scope in {"UNIFIED", "SINGLE"} else "LEGACY",
        asset_id=asset_id,
    )
    if created.get("conflict"):
        raise ApiError(
            "RUN_IN_PROGRESS", "另一授权模式的清理任务仍在执行，请待其结束后重试。",
            status=409, details=created,
        )
    if created.get("state") in {"QUEUED", "RUNNING"}:
        if not context.retention_cleanup_runner().start(str(created["run_id"])):
            raise ApiError(
                "RETENTION_RUNNER_CLOSED",
                "清理任务已持久保存，但当前后台 runner 已关闭；请在应用恢复后继续。",
                status=503,
                details={"run_id": str(created["run_id"]), "state": str(created["state"])},
            )
    progress = library_retention_run_progress(service_of(request).catalog, run_id=str(created["run_id"]))
    return {**created, "progress": progress, "physical_reclaim": "需要应用停止后运行 storage clean-retained"}


@router.post("/storage/library-retention/automatic", summary="Set automatic unavailable-photo cleanup")
async def storage_library_retention_automatic(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        raise ApiError("INVALID_REQUEST", "enabled must be a boolean", status=400)
    if enabled and payload.get("confirmed") is not True:
        raise ApiError("INVALID_REQUEST", "请确认自动清理会移除失效媒体的人工关联", status=400)
    from photo_search.library_retention import (
        create_library_retention_run,
        library_retention_run_progress,
        set_library_retention_automatic,
    )

    context = context_of(request)
    catalog = service_of(request).catalog
    setting = set_library_retention_automatic(catalog, enabled=enabled)
    created = None
    if enabled:
        created = create_library_retention_run(catalog, mode="AUTOMATIC")
        if not created.get("conflict") and created.get("state") in {"QUEUED", "RUNNING"}:
            if not context.retention_cleanup_runner().start(str(created["run_id"])):
                raise ApiError(
                    "RETENTION_RUNNER_CLOSED",
                    "自动清理任务已持久保存，但当前后台 runner 已关闭；请在应用恢复后继续。",
                    status=503,
                    details={"run_id": str(created["run_id"]), "state": str(created["state"])},
                )
    return {
        **setting,
        "run": None if not created or created.get("conflict") else library_retention_run_progress(catalog, run_id=str(created["run_id"])),
        "run_conflict": created if created and created.get("conflict") else None,
    }


@router.get("/storage/library-retention/runs/{run_id}", summary="Read durable unavailable-photo cleanup progress")
async def storage_library_retention_run(request: Request, run_id: str) -> dict[str, Any]:
    from photo_search.library_retention import library_retention_run_progress

    progress = library_retention_run_progress(service_of(request).catalog, run_id=run_id)
    if progress is None:
        raise ApiError("NOT_FOUND", "retention cleanup run was not found", status=404)
    return progress


@router.post(
    "/storage/library-retention/anomalies/{source_id}/{scan_id}/resolve",
    summary="Acknowledge a reviewed bulk-missing source scan",
)
async def storage_resolve_retention_anomaly(
    request: Request,
    source_id: int,
    scan_id: int,
) -> dict[str, Any]:
    """Clear only the reviewed hold; a later full scan must restart observation."""
    from photo_search.retention import resolve_source_anomaly

    catalog = service_of(request).catalog
    with catalog.write() as connection:
        resolved = resolve_source_anomaly(
            connection,
            source_id=source_id,
            scan_id=scan_id,
            now_ms=catalog.now_ms(),
        )
    return {
        "source_id": int(source_id),
        "scan_id": int(scan_id),
        "resolved": resolved,
        "requires_new_successful_scan": resolved,
        "deletes_data": False,
    }


@router.post("/storage/inspect", summary="Run a bounded storage scan")
async def storage_deep_inspect(request: Request) -> dict[str, Any]:
    from photo_search.storage import storage_inspect

    return await asyncio.to_thread(storage_inspect, context_of(request).settings.data_root, deep=True)


@router.get("/storage/maintenance/preview", summary="Preview available maintenance")
async def storage_maintenance_preview(request: Request) -> dict[str, Any]:
    from photo_search.storage_ui import maintenance_request_state, preview_maintenance

    root = context_of(request).settings.data_root
    preview = await asyncio.to_thread(preview_maintenance, root)
    return {**preview, **maintenance_request_state(root)}


@router.get("/storage/backup", summary="Read manual catalog backup settings")
async def storage_backup_settings(request: Request) -> dict[str, Any]:
    from photo_search.storage_ui import backup_settings

    return backup_settings(context_of(request).settings.data_root)


@router.put("/storage/backup", summary="Save and check manual backup directory")
async def storage_save_backup_settings(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from photo_search.storage_ui import save_backup_directory

    try:
        return await asyncio.to_thread(save_backup_directory, context_of(request).settings.data_root, payload.get("directory", ""))
    except (OSError, ValueError, sqlite3.Error) as error:
        return {"status": "error", "message": str(error)}


@router.post("/storage/backup", summary="Create a manually requested catalog snapshot")
async def storage_create_manual_backup(request: Request) -> dict[str, Any]:
    from photo_search.storage_ui import create_catalog_snapshot

    try:
        return await asyncio.to_thread(create_catalog_snapshot, context_of(request).settings.data_root)
    except (OSError, ValueError, sqlite3.Error) as error:
        return {"status": "error", "message": str(error)}


@router.post("/storage/maintenance/request", summary="Confirm one offline maintenance batch")
async def storage_request_maintenance(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from photo_search.storage_ui import MAINTENANCE_REVIEWED, queue_maintenance

    if not MAINTENANCE_REVIEWED:
        return {"status": "error", "code": "INDEPENDENT_REVIEW_REQUIRED", "message": "独立窄审完成前暂不开放离线维护执行"}

    try:
        operations = payload.get("operations", payload.get("operation"))
        return queue_maintenance(context_of(request).settings.data_root, operations, confirmed=payload.get("confirmed") is True)
    except (OSError, ValueError) as error:
        return {"status": "error", "message": str(error)}


@router.delete("/storage/maintenance/request", summary="Cancel pending offline maintenance")
async def storage_cancel_maintenance(request: Request) -> dict[str, Any]:
    from photo_search.storage_ui import cancel_maintenance

    return cancel_maintenance(context_of(request).settings.data_root)


# ----------------------------------------------------------------------------- sources
def _statistics_model_key(context: ApiContext) -> str | None:
    path = context.refresh_manifest_path()
    if path is None:
        return None
    try:
        with Path(path).open("rb") as manifest:
            contents = manifest.read(1024 * 1024 + 1)
        if len(contents) > 1024 * 1024:
            return "unreadable:" + secrets.token_hex(16)
        return f"{hashlib.sha256(contents).hexdigest()}:{context.refresh_device_policy()}"
    except OSError:
        return "unreadable:" + secrets.token_hex(16)


@router.get("/source-statistics", summary="Saved display-only source statistics")
async def get_source_statistics(request: Request) -> dict[str, Any]:
    from photo_search.source_statistics import load

    context = context_of(request)
    result = await run_catalog_read(service_of(request).catalog, load, model_key=_statistics_model_key(context))
    if context.refresher().is_running() or context.face_detail_runner().statistics_generation()[1]:
        for snapshot in result["snapshots"]:
            snapshot["stale"] = True
    return result


@router.post("/source-statistics/{source_id}", response_model=None, summary="Refresh one source's display statistics")
async def refresh_source_statistics(request: Request, source_id: int) -> dict[str, Any] | Response:
    cancelled = threading.Event()
    async def wait_for_disconnect() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass

    work = asyncio.create_task(_refresh_source_statistics(request, source_id, cancelled=cancelled))
    disconnected = asyncio.create_task(wait_for_disconnect())
    try:
        await asyncio.wait((work, disconnected), return_when=asyncio.FIRST_COMPLETED)
        if work.done():
            return work.result()
        disconnected.result()
        return Response(status_code=499)
    finally:
        if not work.done():
            cancelled.set()
        disconnected.cancel()
        work.cancel()
        await asyncio.gather(disconnected, work, return_exceptions=True)


async def _refresh_source_statistics(request: Request, source_id: int, *, cancelled: threading.Event) -> dict[str, Any]:
    from photo_search.source_statistics import active_profile, effective_time_coverage

    context = context_of(request)
    service = context.service()
    model_key = _statistics_model_key(context)
    refresher = context.refresher()
    generation, running_at_start = refresher.statistics_generation()
    face_runner = context.face_detail_runner()
    face_generation, face_running_at_start = face_runner.statistics_generation()
    token = None
    try:
        token = await context.run_foreground_write("source_statistics_reserve", source_id=int(source_id))
    except Exception:  # noqa: BLE001 - display persistence must not break a successful read
        pass

    def read(catalog: Any) -> dict[str, Any]:
        scoped = CatalogService(catalog, data_root=service.data_root)
        with catalog.read_snapshot():
            profile = active_profile(catalog.connection)
            binding, available = _source_progress_context(context, scoped)
            full = _with_progress(scoped, scoped.get_source(int(source_id)),
                                  binding=binding, available=available)
            full["counts"]["effective_time"] = effective_time_coverage(catalog.connection, int(source_id))
            return {"source_id": int(source_id), "root_path": full["root_path"], "model_key": model_key,
                    "profile": profile, "detail": {"counts": full["counts"],
                    "progress": full["progress"], "last_successful_scan": full["last_successful_scan"]}}

    item = await context.source_detail_reads.read(service.catalog, read)
    saved: dict[str, Any] = {"saved": False, "reason": "persistence_unavailable"}
    @contextmanager
    def guard():
        with refresher.statistics_save_guard(generation) as refresh_ok:
            with face_runner.statistics_save_guard(face_generation) as face_ok:
                yield refresh_ok and face_ok

    if token is not None and not running_at_start and not face_running_at_start and model_key == _statistics_model_key(context):
        try:
            saved = await context.run_foreground_write(
                "source_statistics_save", token=token, items=[item], cancelled=cancelled,
                _statistics_guard=guard,
            )
        except Exception:  # noqa: BLE001 - keep the successfully computed result visible
            pass
    return {"source_id": item["source_id"], "detail": item["detail"], **saved}


@router.get(
    "/sources/summary",
    response_model=SourceSummaryResponse,
    summary="Lightweight registered source identities",
)
async def list_source_summaries(request: Request) -> dict[str, Any]:
    """Return only catalog identity fields; do not count assets or probe source roots."""
    from photo_search.refresh.classification_checkpoint import summaries

    service = service_of(request)
    context = context_of(request)
    with service.catalog.read_snapshot() as connection:
        sources = service.list_sources()
        try:
            binding = refresh_progress.served_binding(
                service.catalog, manifest_path=context.refresh_manifest_path(),
                device_policy=context.refresh_device_policy(),
            )
        except (CatalogError, OSError, ValueError):
            binding = None
        classification, source_classifications = summaries(connection, sources, binding)
    return {
        "classification": classification,
        "source_classifications": source_classifications,
        "sources": [
            {key: row[key] for key in ("source_id", "display_name", "volume_hint", "status", "last_successful_scan")}
            for row in sources
        ],
    }



@router.get(
    "/sources/paths",
    response_model=SourcePathsResponse,
    summary="Registered source paths for gallery management",
)
async def list_source_paths(request: Request) -> dict[str, Any]:
    """Return registered roots only when the gallery-management view requests them."""
    return {
        "sources": [
            {"source_id": row["source_id"], "root_path": row["root_path"]}
            for row in service_of(request).list_sources()
        ]
    }


def _source_progress_context(context: ApiContext, service: CatalogService) -> tuple[Any, dict[str, bool]]:
    """The served semantic binding and the enrichment availability of this machine.

    Resolved once per request: the manifest is read once and the weight/dataset probes are
    done once, however many sources the answer carries. Both are *reported*: a build without
    a pinned model or without face weights shows ``UNAVAILABLE`` instead of a progress bar
    that could never move.
    """
    binding = refresh_progress.served_binding(
        service.catalog,
        manifest_path=context.refresh_manifest_path(),
        device_policy=context.refresh_device_policy(),
    )
    available = refresh_progress.enrichment_availability(
        service.catalog, data_root=context.settings.data_root
    )
    return binding, available


def _with_progress(
    service: CatalogService,
    payload: dict[str, Any],
    *,
    binding: Any,
    available: dict[str, bool],
) -> dict[str, Any]:
    """Attach the durable P4-02Y-I build progress to one source payload (additive)."""
    payload["progress"] = refresh_progress.source_progress(
        service.catalog,
        source_id=int(payload["source_id"]),
        binding=binding,
        available=available,
        location_counts=payload["counts"],
    )
    return payload


@router.get("/sources", response_model=SourceListResponse, summary="Registered sources")
async def list_sources(request: Request) -> dict[str, Any]:
    context = context_of(request)
    service = context.service()
    return await run_catalog_read(
        service.catalog, source_list,
        manifest_path=context.refresh_manifest_path(),
        device_policy=context.refresh_device_policy(),
        data_root=context.settings.data_root,
    )


@router.post(
    "/sources",
    response_model=SourceDetail,
    status_code=201,
    summary="Register a photo source root",
)
async def create_source(request: Request, payload: SourceCreateRequest) -> dict[str, Any]:
    """Reuses the CLI registration rules: overlap and data-root checks are identical."""
    return await context_of(request).run_foreground_write(
        "source_register",
        display_name=payload.display_name,
        root_path=payload.root_path,
        volume_hint=payload.volume_hint,
    )


@router.get("/sources/{source_id}", response_model=SourceDetail, summary="One source")
async def get_source(request: Request, source_id: int) -> dict[str, Any] | Response:
    context = context_of(request)
    service = context.service()

    async def wait_for_disconnect() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass

    work = asyncio.create_task(context.source_detail_reads.read(
        service.catalog, _source_detail_read, source_id,
        context=context, data_root=service.data_root,
    ))
    disconnected = asyncio.create_task(wait_for_disconnect())
    try:
        await asyncio.wait((work, disconnected), return_when=asyncio.FIRST_COMPLETED)
        if work.done():
            return work.result()
        disconnected.result()
        return Response(status_code=499)
    finally:
        disconnected.cancel()
        work.cancel()
        await asyncio.gather(disconnected, work, return_exceptions=True)


def _source_detail_read(catalog: Any, source_id: int, *, context: ApiContext, data_root: Path) -> dict[str, Any]:
    service = CatalogService(catalog, data_root=data_root)
    with catalog.read_snapshot():
        binding, available = _source_progress_context(context, service)
        return _with_progress(
            service,
            service.get_source(int(source_id)),
            binding=binding,
            available=available,
        )


@router.patch("/sources/{source_id}", response_model=SourceSummary, summary="Rename a photo source")
async def rename_source(
    request: Request, source_id: int, payload: SourceRenameRequest
) -> dict[str, Any]:
    """Change only display metadata, including while this source is being built."""
    return await context_of(request).run_foreground_write("source_rename", source_id=int(source_id), display_name=payload.display_name)


@router.delete(
    "/sources/{source_id}",
    response_model=SourceDeleteResponse,
    summary="Stop managing a source root (records only; never a photo)",
)
async def delete_source(request: Request, source_id: int) -> dict[str, Any]:
    """Remove the registration, its locations and its scan state - and nothing else.

    The card's promise is "删除来源只会移除 PhotoSearch 中的记录，不会删除文件夹中的照片"
    (P4-02Y-I §5). This endpoint therefore never touches a file: it drops the source's
    ``file_locations``/``scan_runs``/``source_roots`` rows in one transaction and reports
    ``originals_touched = 0``. An asset that also lives in another source keeps everything;
    the library refresh (``P4-02Y-I`` §2) may be running as a second writer, so a removal is
    refused with a structured state conflict while one is active - exactly like a scan in
    flight, which the store refuses on its own.
    """
    context = context_of(request)
    refresher = context.refresher()
    if refresher.is_running():
        raise CatalogError(
            INVALID_STATE_TRANSITION,
            "a library refresh is running; delete the source after it finishes",
            details={"source_id": int(source_id), "reason": "REFRESH_IN_PROGRESS"},
        )
    return context.service().delete_source(int(source_id))


@router.post(
    "/sources/{source_id}/scan",
    response_model=ScanRequestResponse,
    status_code=202,
    summary="Request a scan; returns immediately with the scan and job ids",
)
async def request_scan(request: Request, source_id: int) -> dict[str, Any]:
    """Create or reuse the single non-terminal scan, then let the runner execute it."""
    context = context_of(request)
    requested = context.service().start_scan(int(source_id))
    context.runner().submit(int(source_id))
    return {
        "source_id": int(requested["source_id"]),
        "scan_id": int(requested["scan_id"]),
        "job_id": int(requested["job_id"]),
        "state": str(requested["state"]),
        "reused": bool(requested["reused"]),
    }


# ------------------------------------------------------------------------------ refresh


@router.post("/library/refresh/pause", response_model=LibraryRefreshStatus)
async def pause_library_refresh(request: Request, payload: LibraryRefreshPauseRequest) -> dict[str, Any]:
    try:
        return context_of(request).refresher().set_paused(payload.source_id, paused=True)
    except ValueError as error:
        raise ApiError("REFRESH_PAUSE_CONFLICT", str(error), status=409) from error


@router.post("/library/refresh/resume", response_model=LibraryRefreshStatus)
async def resume_library_refresh(request: Request, payload: LibraryRefreshPauseRequest) -> dict[str, Any]:
    try:
        return context_of(request).refresher().set_paused(payload.source_id, paused=False)
    except ValueError as error:
        raise ApiError("REFRESH_PAUSE_CONFLICT", str(error), status=409) from error


@router.post(
    "/library/refresh",
    response_model=LibraryRefreshStatus,
    status_code=202,
    summary="Refresh the library: fast scan, incremental derivation, searchable first",
)
async def request_library_refresh(
    request: Request, payload: LibraryRefreshRequest | None = Body(default=None)
) -> dict[str, Any]:
    """Start the one-click refresh and answer ``202`` with the current status.

    The request never waits for the scan, the embeddings or the enrichment stages: the
    refresh runs on its own worker thread and reports through
    ``GET /api/v1/library/refresh``. Daily refresh requests reuse the active run. A distinct
    source-scoped or all-sources build is queued in FIFO order
    (``accepted = true, queued = true``); duplicate builds are reused. Status fields still
    describe the active run, with ``pending_builds`` and ``pending_all_build`` listing waiting
    scopes. This process-local queue is lost on shutdown.

    ``mode = "build"`` is the P4-02Y-I first build ("开始建库"): the same additive entry, but
    it drains the durable backlog of the selected sources in bounded batches instead of stopping
    at one bounded delta. Omitting ``source_ids`` means all sources registered when execution
    starts. The requested mode is echoed in the status so the caller sees which
    pass it is watching.
    """
    source_ids = None if payload is None else payload.source_ids
    mode = "refresh" if payload is None else str(payload.mode)
    face_profile = None if payload is None else payload.face_profile
    return context_of(request).refresher().start(
        source_ids, mode=mode, face_profile=face_profile
    )


@router.get(
    "/library/refresh",
    response_model=LibraryRefreshStatus,
    summary="The status of this process's library refresh",
)
async def library_refresh_status(request: Request) -> dict[str, Any]:
    """Read-only status: stage, search readiness and per-source counters (no asset ids)."""
    return context_of(request).refresher().status()


# -------------------------------------------------------------------------------- jobs
@router.get("/jobs", response_model=JobListResponse, summary="Job and scan state")
async def list_jobs(
    request: Request,
    state: str | None = None,
    task_type: str | None = None,
    source_id: int | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    context = context_of(request)
    return await run_catalog_read(
        context.service().catalog, job_page,
        limit=clamp_limit(limit),
        cursor=cursor,
        state=state,
        task_type=task_type,
        source_id=source_id,
        redactor=context.redactor(),
    )


@router.get("/jobs/{job_id}", response_model=JobRecord, summary="One job")
async def get_job(request: Request, job_id: int) -> dict[str, Any]:
    context = context_of(request)
    return await run_catalog_read(context.service().catalog, job_detail, int(job_id), redactor=context.redactor())


# ------------------------------------------------------------------------------ assets
@router.get("/media/display-issues", summary="Inspect existing photo display failures")
async def list_display_issues(
    request: Request, source_id: int | None = Query(default=None, ge=1),
    cursor: str | None = Query(default=None, min_length=1, max_length=128),
) -> dict[str, Any]:
    context = context_of(request)
    scans = context.display_issue_scans()
    return await run_catalog_read(context.service().catalog, scans.page, cursor=cursor, source_id=source_id)


@router.get("/favorites", response_model=FavoriteListResponse, summary="Paged favorite photos")
async def get_favorites(
    request: Request,
    limit: int = Query(default=50, ge=1, le=50),
    cursor: str | None = Query(default=None, max_length=2048),
    before_cursor: str | None = Query(default=None, max_length=2048),
    anchor: str | None = Query(default=None, max_length=2048),
    before_anchor: str | None = Query(default=None, max_length=2048),
    seek_date: str | None = Query(default=None, min_length=10, max_length=10),
    navigation_range: bool = False,
    position_summary: bool = False, position_metadata: bool = False,
    seek_position: int | None = Query(default=None, ge=0),
    position_revision: str | None = Query(default=None, max_length=64),
    order: Literal["recent", "capture_desc", "effective_desc"] = "recent",
) -> dict[str, Any]:
    service = service_of(request)
    read = _memory_disconnectable_read if seek_position is not None or position_summary else run_catalog_read
    target = request if seek_position is not None or position_summary else service.catalog
    return await read(
        target, list_favorites, service.media_cache(), limit=limit, cursor=cursor, order=order,
        before_cursor=before_cursor, anchor=anchor, before_anchor=before_anchor,
        seek_date=seek_date, navigation_range=navigation_range,
        position_summary=position_summary, position_metadata=position_metadata,
        seek_position=seek_position, position_revision=position_revision,
        **({"map_memory_busy": False} if seek_position is not None or position_summary else {}),
    )


async def _memory_disconnectable_read(
    request: Request, query: Any, *args: Any, map_memory_busy: bool = True,
    cache_loading: Future[None] | None = None, **kwargs: Any,
) -> Any:
    stopping = asyncio.Event()

    async def wait_for_disconnect() -> None:
        while not stopping.is_set():
            if await request.is_disconnected() or stopping.is_set():
                return
            await asyncio.sleep(0.1)

    async def read() -> Any:
        if cache_loading is not None:
            # An aborted request must leave the shared startup read available
            # to the other memory tab. No catalog worker is waiting on it.
            await asyncio.shield(asyncio.wrap_future(cache_loading))
        return await run_catalog_read(service_of(request).catalog, query, *args, **kwargs)

    work = asyncio.create_task(read())
    disconnected = asyncio.create_task(wait_for_disconnect())
    try:
        await asyncio.wait((work, disconnected), return_when=asyncio.FIRST_COMPLETED)
        if work.done():
            try:
                return work.result()
            except sqlite3.OperationalError as error:
                if map_memory_busy and ("locked" in str(error).casefold() or "busy" in str(error).casefold()):
                    raise ApiError("MEMORIES_DATABASE_BUSY", "数据库繁忙，请重试", status=503) from error
                raise
        return Response(status_code=499)
    finally:
        # request.is_disconnected() may swallow a simultaneous cancellation.
        # The flag lets the watcher exit on its next iteration in that race.
        stopping.set()
        disconnected.cancel()
        work.cancel()
        await asyncio.gather(disconnected, work, return_exceptions=True)


async def _disconnectable_work(request: Request, operation: Coroutine[Any, Any, Any]) -> Any:
    stopping = asyncio.Event()
    async def wait_for_disconnect() -> None:
        while not stopping.is_set() and not await request.is_disconnected():
            await asyncio.sleep(0.1)

    work = asyncio.create_task(operation)
    disconnected = asyncio.create_task(wait_for_disconnect())
    try:
        await asyncio.wait((work, disconnected), return_when=asyncio.FIRST_COMPLETED)
        if work.done():
            return work.result()
        return Response(status_code=499)
    finally:
        stopping.set()
        disconnected.cancel()
        work.cancel()
        await asyncio.gather(disconnected, work, return_exceptions=True)


async def _disconnectable_search(request: Request, query: Any, *args: Any, **kwargs: Any) -> Any:
    return await _disconnectable_work(
        request, run_catalog_search(service_of(request).catalog, query, *args, **kwargs),
    )


@router.get("/memories/cards", summary="Discover a bounded page of photo memories")
async def get_memory_cards(
    request: Request,
    memory_type: Literal["day", "month"] = Query(...),
    cursor: str | None = Query(default=None, max_length=2048),
) -> dict[str, Any]:
    cache = context_of(request).memories_cache()
    return await _memory_disconnectable_read(
        request, cache.card_state, memory_type=memory_type, cursor=cursor, cache_loading=cache.start_loading(),
    )


@router.get("/memories/preview", summary="Read a bounded photo memory preview")
async def get_memory_preview(
    request: Request,
    memory_type: Literal["day", "month"] = Query(...),
    year: int = Query(..., ge=1, le=9998),
) -> dict[str, Any]:
    cache = context_of(request).memories_cache()
    return await _memory_disconnectable_read(
        request, cache.preview_state, memory_type=memory_type, year=year, cache_loading=cache.start_loading(),
    )


@router.get("/memories/themes", summary="Read sampled themes across years")
async def memory_themes(request: Request) -> dict[str, Any]:
    from photo_search.tags.memories import memory_themes as read_memory_themes

    _require_tag_preview()
    return await _memory_disconnectable_read(request, read_memory_themes)


@router.get("/memories/events", summary="Read discovered photo events")
async def list_photo_events(request: Request, verify: bool = Query(default=False)) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().run, action="read",
                                             include_locations=not verify, include_covers=not verify)


@router.get("/memories/events/home-base", summary="Read the travel home base")
async def get_photo_event_home_base(request: Request) -> dict[str, Any]:
    from photo_search.api.photo_events_home_base import get_setting
    return await _memory_disconnectable_read(request, get_setting)


@router.put("/memories/events/home-base", summary="Set the travel home base")
async def put_photo_event_home_base(request: Request, asset_id: int | None = Query(default=None, ge=1),
                                    radius_km: int | None = Query(default=None, ge=5, le=50)) -> dict[str, Any]:
    return await context_of(request).run_foreground_write('photo_event_home', asset_id=asset_id, radius_km=radius_km)


@router.delete("/memories/events/home-base", summary="Clear the travel home base")
async def delete_photo_event_home_base(request: Request) -> dict[str, Any]:
    return await context_of(request).run_foreground_write('photo_event_home', clear=True)


@router.get("/memories/events/ignored", summary="List permanently ignored events")
async def list_ignored_photo_events(request: Request, cursor: str | None = Query(default=None, max_length=64)) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().ignored_page, cursor=cursor)


@router.get("/memories/events/ignored/{ignore_id}", summary="Read an ignored event")
async def ignored_photo_event(request: Request, ignore_id: str) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().ignored_detail,
                                             ignore_id=ignore_id)


@router.get("/memories/events/ignored/{ignore_id}/timeline", summary="Browse an ignored event timeline")
async def ignored_photo_event_timeline(request: Request, ignore_id: str,
        cursor: str | None = None, anchor: str | None = None,
        before_cursor: str | None = None, before_anchor: str | None = None,
        seek_date: str | None = Query(default=None, min_length=10, max_length=10),
        navigation_range: bool = False, limit: int = Query(default=50, ge=1, le=50),
        position_summary: bool = False, position_metadata: bool = False,
        seek_position: int | None = Query(default=None, ge=0), position_read_version: str | None = None,
        position_revision: str | None = None) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().timeline_page,
        event_id='', ignored_identity=ignore_id, cursor=cursor, anchor=anchor,
        before_cursor=before_cursor, before_anchor=before_anchor, seek_date=seek_date,
        navigation_range=navigation_range, limit=limit, position_summary=position_summary,
        position_metadata=position_metadata, seek_position=seek_position,
        position_read_version=position_read_version, position_revision=position_revision)


@router.get("/memories/events/ignored/{ignore_id}/assets", summary="Page an ignored event")
async def ignored_photo_event_assets(request: Request, ignore_id: str,
                                     cursor: str | None = Query(default=None, max_length=2048)) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().ignored_members,
                                             ignore_id=ignore_id, cursor=cursor)


@router.delete("/memories/events/ignored/{ignore_id}", summary="Restore an ignored event")
async def restore_ignored_photo_event(request: Request, ignore_id: str) -> dict[str, Any]:
    context = context_of(request)
    return await context.run_foreground_write("photo_event_restore", discovery=context.photo_events(), ignore_id=ignore_id)


@router.post("/memories/events/scan", summary="Inspect one bounded photo-event batch")
async def scan_photo_events(request: Request, older: bool = Query(default=False)) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().run,
                                             action="older" if older else "scan")


@router.post("/memories/events/pause", summary="Pause or resume event organization")
async def pause_photo_events(request: Request, paused: bool = Query(...)) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().set_paused, paused=paused)


@router.post("/memories/events/full", summary="Start a confirmed complete event rebuild")
async def rebuild_photo_events(request: Request, confirmed: bool = Query(default=False)) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().start_full, confirmed=confirmed)


@router.get("/memories/events/suppressed/{event_id}/assets", summary="Browse a suppressed event")
async def suppressed_photo_event_assets(request: Request, event_id: str,
                                        cursor: str | None = Query(default=None, max_length=2048)) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().members,
                                             event_id=event_id, cursor=cursor, suppressed=True,
                                             include_locations=False)


@router.post("/memories/events/suppressed/{event_id}/restore", summary="Keep a suppressed event")
async def keep_suppressed_photo_event(request: Request, event_id: str) -> dict[str, Any]:
    context = context_of(request)
    return await context.run_foreground_write("photo_event_keep", discovery=context.photo_events(), event_id=event_id)


@router.get("/memories/events/{event_id}/themes", summary="Read themes in a photo event")
async def event_themes(request: Request, event_id: str) -> dict[str, Any]:
    from photo_search.tags.memories import event_themes as read_event_themes

    _require_tag_preview()
    return await _memory_disconnectable_read(
        request, read_event_themes, discovery=context_of(request).photo_events(), event_id=event_id
    )


@router.get("/memories/events/{event_id}", summary="Read a photo event")
async def photo_event_detail(request: Request, event_id: str) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().detail, event_id=event_id)


@router.get("/memories/events/{event_id}/timeline", summary="Browse a photo event timeline")
async def photo_event_timeline(request: Request, event_id: str,
        cursor: str | None = None, anchor: str | None = None,
        before_cursor: str | None = None, before_anchor: str | None = None,
        seek_date: str | None = Query(default=None, min_length=10, max_length=10),
        navigation_range: bool = False, limit: int = Query(default=50, ge=1, le=50),
        position_summary: bool = False, position_metadata: bool = False,
        seek_position: int | None = Query(default=None, ge=0), position_read_version: str | None = None,
        position_revision: str | None = None) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().timeline_page,
        event_id=event_id, cursor=cursor, anchor=anchor, before_cursor=before_cursor, before_anchor=before_anchor,
        seek_date=seek_date, navigation_range=navigation_range, limit=limit, position_summary=position_summary,
        position_metadata=position_metadata, seek_position=seek_position,
        position_read_version=position_read_version, position_revision=position_revision)


@router.get("/memories/events/{event_id}/assets", summary="Page a photo event")
async def photo_event_assets(request: Request, event_id: str,
                             cursor: str | None = Query(default=None, max_length=2048),
                             include_people: bool = Query(default=False)) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().members,
                                             event_id=event_id, cursor=cursor, include_people=include_people)


@router.get("/memories/events/{event_id}/people", summary="Page people in a photo event")
async def photo_event_people(request: Request, event_id: str,
                             cursor: str | None = Query(default=None, max_length=2048)) -> dict[str, Any]:
    return await _memory_disconnectable_read(request, context_of(request).photo_events().people_page,
                                             event_id=event_id, cursor=cursor)


@router.delete("/memories/events/{event_id}", summary="Permanently ignore a discovered photo event")
async def hide_photo_event(request: Request, event_id: str) -> dict[str, Any]:
    context = context_of(request)
    return await context.run_foreground_write("photo_event_hide", discovery=context.photo_events(), event_id=event_id)


@router.put("/memories/events/{event_id}/cover", summary="Set a photo event cover")
async def set_photo_event_cover(request: Request, event_id: str,
                                asset_id: int = Query(..., ge=1, le=2**63 - 1)) -> dict[str, Any]:
    context = context_of(request)
    return await context.run_foreground_write("photo_event_cover", discovery=context.photo_events(),
                                              event_id=event_id, asset_id=asset_id)


@router.post("/memories/events/{event_id}/save", summary="Save a photo event as an ordinary collection")
async def save_photo_event(payload: PhotoCollectionCreateRequest, request: Request, event_id: str) -> dict[str, Any]:
    if payload.asset_ids is not None:
        raise ApiError("PHOTO_EVENTS_INVALID", "事件成员由服务端确认", status=422)
    context = context_of(request)
    session = request.cookies.get(SESSION_COOKIE)
    if not session:
        raise ApiError(SESSION_INVALID, "application session is required", status=401)
    name, _ = photo_collections._name(payload.name)
    auth_hash = hashlib.sha256(session.encode()).hexdigest()
    base_hash = hashlib.sha256(json.dumps(["photo-event", event_id, name, auth_hash],
                                          ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    payload_hash = hashlib.sha256(json.dumps([base_hash, "require_present", True],
                                             separators=(",", ":")).encode()).hexdigest()
    replay = await run_catalog_read(context.service().catalog, photo_collections.replay_create_request,
                                    payload.create_request_id, payload_hash=payload_hash,
                                    auth_session_hash=auth_hash)
    if replay is not None:
        return replay
    prepared = await _memory_disconnectable_read(request, context.photo_events().prepare_save, event_id=event_id)
    if isinstance(prepared, Response):
        return prepared
    return await context.run_foreground_write("photo_event_save", discovery=context.photo_events(),
        event_id=event_id, prepared=prepared, name=name, request_id=payload.create_request_id,
        request_payload_hash=base_hash, auth_session_hash=auth_hash)


@router.get("/favorites/states", response_model=FavoriteStatesResponse, summary="Batch favorite states")
async def get_favorite_states(
    request: Request,
    asset_ids: list[int] = Query(..., min_length=1, max_length=100),
) -> dict[str, Any]:
    return await run_catalog_read(service_of(request).catalog, favorite_states, asset_ids)


@router.put("/assets/{asset_id}/favorite", response_model=FavoriteWriteResponse, summary="Favorite a photo")
async def put_favorite(request: Request, asset_id: int) -> dict[str, Any]:
    return await context_of(request).run_foreground_write("favorite", asset_id=asset_id, favorite=True)


@router.delete("/assets/{asset_id}/favorite", response_model=FavoriteWriteResponse, summary="Unfavorite a photo")
async def delete_favorite(request: Request, asset_id: int) -> dict[str, Any]:
    return await context_of(request).run_foreground_write("favorite", asset_id=asset_id, favorite=False)


@router.post("/favorites/batch", response_model=FavoriteBatchResponse, summary="Set favorite state for photos")
async def batch_favorites(payload: FavoriteBatchRequest, request: Request) -> dict[str, Any]:
    return await context_of(request).run_foreground_write("favorites_batch", asset_ids=payload.asset_ids, favorite=payload.is_favorite)


@router.get("/photo-collections", summary="Paged ordinary photo collections")
async def list_photo_collections(request: Request, limit: int = Query(default=20, ge=1, le=50),
                                 cursor: str | None = Query(default=None, max_length=2048)) -> dict[str, Any]:
    return await run_catalog_read(service_of(request).catalog, photo_collections.list_collections,
                                  limit=limit, cursor=cursor)


@router.post("/photo-collections", summary="Create an ordinary photo collection")
async def create_photo_collection(payload: PhotoCollectionCreateRequest, request: Request) -> dict[str, Any]:
    return await context_of(request).run_foreground_write("photo_collection_create", name=payload.name, request_id=payload.create_request_id,
        asset_ids=payload.asset_ids, require_present=payload.require_present)


@router.get("/photo-collections/{collection_id}", summary="Read one ordinary photo collection")
async def get_photo_collection(request: Request, collection_id: int,
                               instance_token: str | None = Query(default=None, max_length=128)) -> dict[str, Any]:
    return await run_catalog_read(service_of(request).catalog, photo_collections.collection_detail,
                                  collection_id, instance_token=instance_token)


@router.patch("/photo-collections/{collection_id}", summary="Rename an ordinary photo collection")
async def patch_photo_collection(payload: PhotoCollectionRenameRequest, request: Request,
                                 collection_id: int) -> dict[str, Any]:
    return await context_of(request).run_foreground_write("photo_collection_rename", collection_id=collection_id,
        instance_token=payload.instance_token, expected_revision=payload.expected_revision, name=payload.name)


@router.delete("/photo-collections/{collection_id}", summary="Delete an ordinary photo collection")
async def delete_photo_collection(payload: PhotoCollectionDeleteRequest, request: Request,
                                  collection_id: int) -> dict[str, Any]:
    return await context_of(request).run_foreground_write("photo_collection_delete", collection_id=collection_id,
        instance_token=payload.instance_token, expected_revision=payload.expected_revision)


@router.get("/photo-smart-collections", summary="Paged smart photo collection metadata")
async def list_photo_smart_collections(request: Request, limit: int = Query(default=20, ge=1, le=50),
                                       cursor: str | None = Query(default=None, max_length=2048)) -> dict[str, Any]:
    return await run_catalog_read(service_of(request).catalog, photo_smart_collections.list_collections,
                                  limit=limit, cursor=cursor)


@router.post("/photo-smart-collections/from-search", summary="Save a confirmed search rule as a smart collection")
async def create_photo_smart_collection_from_search(payload: PhotoSmartCollectionFromSearchRequest,
                                                    request: Request) -> dict[str, Any]:
    context = context_of(request)
    auth_session_id = request.cookies.get(SESSION_COOKIE)
    if not auth_session_id:
        raise ApiError(SESSION_INVALID, "application session is required", status=401)
    source_hash = hashlib.sha256(payload.source_token.encode()).hexdigest()
    auth_hash = hashlib.sha256(auth_session_id.encode()).hexdigest()
    request_hash = hashlib.sha256(json.dumps([payload.name, source_hash], ensure_ascii=False,
                                              separators=(",", ":")).encode()).hexdigest()
    # Durable idempotent replay precedes resolving the short-lived source credential.
    old = context.service().catalog.read_one(
        "SELECT * FROM photo_smart_collections WHERE create_request_id=?", (payload.create_request_id,))
    if old is not None:
        return photo_smart_collections.create_collection(
            context.service().catalog, payload.name, payload.create_request_id, {},
            request_hash=request_hash, auth_hash=auth_hash, source_hash=source_hash)
    try:
        source = context.resolve_photo_collection_source(payload.source_token, auth_session_id=auth_session_id)
    except ValueError as error:
        raise ApiError(INVALID_CURSOR, str(error), status=409) from error
    rule = photo_smart_collections.rule_from_search(source)
    dependency_signature_before = await _read_smart_dependency(context.service().catalog, rule)
    if source["mode"] == "ranked_candidates":
        session = context.search_sessions.get(str(source["search_session_id"]))
        if session is None:
            raise ApiError(SEARCH_SESSION_EXPIRED, "搜索候选已过期，请重新搜索后创建智能合集", status=409)
        if not session.entries:
            raise ApiError("PHOTO_SMART_EMPTY_SEARCH", "本次搜索没有可保存的候选照片", status=409)
        try:
            seed = PlaceAwareSearchRequestModel.model_validate(source["payload"])
        except Exception as error:
            raise ApiError(INVALID_CURSOR, "搜索凭据无效，请重新搜索", status=409) from error
        validation_request = seed.model_copy(update={
            "search_session_id": session.session_id,
            "cursor": context.search_sessions.encode_cursor(session.session_id, 0),
        })
        await run_catalog_search(context.service().catalog, _place_aware_search_worker,
                                 validation_request, context=context,
                                 data_root=context.service().data_root)
    else:
        try:
            seed = PlaceAwareSearchRequestModel.model_validate(source["payload"])
        except Exception as error:
            raise ApiError(INVALID_CURSOR, "搜索凭据无效，请重新搜索", status=409) from error
        await run_catalog_search(context.service().catalog, _place_aware_search_worker,
                                 seed.model_copy(update={"cursor": None, "search_session_id": None}),
                                 context=context, data_root=context.service().data_root)
    dependency_signature_after = await _read_smart_dependency(context.service().catalog, rule)
    if dependency_signature_after != dependency_signature_before:
        raise ApiError("PHOTO_SMART_DEPENDENCY_CHANGED", "搜索依赖在保存期间发生变化，请重新搜索", status=409)
    result = await context.run_foreground_write(
        "photo_smart_create", name=payload.name, request_id=payload.create_request_id, rule=rule,
        expected_tag_filter=source["payload"].get("tag_filter"),
        request_hash=request_hash, auth_hash=auth_hash, source_hash=source_hash)
    # Reuse the exact live ranked snapshot only after the ordinary search binding check.
    if source["mode"] == "ranked_candidates" and not result["reused"]:
        ids = [int(entry.asset_id) for entry in session.entries]
        if str(rule.get("execution_kind")) == "COMBINED":
            ids = photo_smart_collections.select_strong_match_candidates(session)
        indexing, truncated = photo_smart_collections.session_coverage(session)
        try:
            result["initial_cache"] = await context.run_foreground_write(
                "photo_smart_publish", smart_id=int(result["collection"]["smart_id"]), asset_ids=ids,
                signature=dependency_signature_before, truncated=truncated, indexing=indexing,
                expected_tag_fingerprint=(source["payload"].get("tag_filter") or {}).get("fingerprint"),
                expected_rule_revision=int(result["collection"]["rule_revision"]),
                match_session=session if str(rule.get("execution_kind")) == "COMBINED" else None)
        except ApiError as error:
            # The rule is already committed. Report that durable success and let the UI
            # queue a safe refresh instead of returning an error that invites a duplicate.
            result["initial_cache"] = {"published": False, "refresh_required": True,
                                       "reason": str(error.code)}
    return result


def _smart_tag_cache(catalog: Any):
    from photo_search.tags.browse import cache_for

    return cache_for(catalog)


async def _read_smart_dependency(catalog: Any, rule: dict[str, Any]) -> str:
    cache = _smart_tag_cache(catalog) if rule["request"].get("tag_filter") else None
    return await run_catalog_read(catalog, _photo_smart_dependency_signature, rule, cache)


def _photo_smart_dependency_signature(catalog: Any, rule: dict[str, Any], cache: Any) -> str:
    """Read cache dependencies together; incomplete indexing is represented separately."""
    before = cache.before_snapshot() if cache is not None else None
    with catalog.read_snapshot() as connection:
        signature, _, _ = photo_smart_collections.dependency_signature(
            connection, rule, tag_cache=cache, tag_before=before)
        return signature


@router.post("/photo-smart-collections/{smart_id}/replace-rule", summary="Replace a smart rule from a newly confirmed search")
async def replace_photo_smart_rule(payload: PhotoSmartRuleReplaceRequest, request: Request,
                                   smart_id: int) -> dict[str, Any]:
    context = context_of(request)
    auth_session_id = request.cookies.get(SESSION_COOKIE)
    if not auth_session_id:
        raise ApiError(SESSION_INVALID, "application session is required", status=401)
    auth_hash = hashlib.sha256(auth_session_id.encode()).hexdigest()
    source_hash = hashlib.sha256(payload.source_token.encode()).hexdigest()
    request_hash = hashlib.sha256(json.dumps(
        [int(smart_id), payload.instance_token, int(payload.expected_revision), source_hash],
        separators=(",", ":")).encode()).hexdigest()
    replay = photo_smart_collections.replay_rule_replacement(
        context.service().catalog, payload.request_id, smart_id=smart_id,
        auth_hash=auth_hash, request_hash=request_hash)
    if replay is not None:
        return replay
    try:
        source = context.resolve_photo_collection_source(payload.source_token, auth_session_id=auth_session_id)
    except ValueError as error:
        raise ApiError(INVALID_CURSOR, str(error), status=409) from error
    rule = photo_smart_collections.rule_from_search(source)
    dependency_signature_before = await _read_smart_dependency(context.service().catalog, rule)
    session = None
    if source["mode"] == "ranked_candidates":
        session = context.search_sessions.get(str(source["search_session_id"]))
        if session is None or not session.entries:
            raise ApiError(SEARCH_SESSION_EXPIRED, "搜索候选已过期，请重新搜索后替换", status=409)
        seed = PlaceAwareSearchRequestModel.model_validate(source["payload"])
        validation_request = seed.model_copy(update={"search_session_id": session.session_id,
            "cursor": context.search_sessions.encode_cursor(session.session_id, 0)})
        await run_catalog_search(context.service().catalog, _place_aware_search_worker,
            validation_request, context=context, data_root=context.service().data_root)
    else:
        seed = PlaceAwareSearchRequestModel.model_validate(source["payload"])
        await run_catalog_search(context.service().catalog, _place_aware_search_worker,
            seed.model_copy(update={"cursor": None, "search_session_id": None}),
            context=context, data_root=context.service().data_root)
    dependency_signature_after = await _read_smart_dependency(context.service().catalog, rule)
    if dependency_signature_after != dependency_signature_before:
        raise ApiError("PHOTO_SMART_DEPENDENCY_CHANGED", "搜索依赖在替换规则期间发生变化，请重新搜索", status=409)
    result = await context.run_foreground_write(
        "photo_smart_replace", smart_id=smart_id, expected_tag_filter=source["payload"].get("tag_filter"),
        instance_token=payload.instance_token, expected_revision=payload.expected_revision,
        rule=rule, request_id=payload.request_id, auth_hash=auth_hash, request_hash=request_hash)
    if result["changed"] and session is not None:
        indexing, truncated = photo_smart_collections.session_coverage(session)
        ids = [int(entry.asset_id) for entry in session.entries]
        if str(rule.get("execution_kind")) == "COMBINED":
            ids = photo_smart_collections.select_strong_match_candidates(session)
        try:
            result["initial_cache"] = await context.run_foreground_write(
                "photo_smart_publish", smart_id=smart_id, asset_ids=ids,
                signature=dependency_signature_before, truncated=truncated, indexing=indexing,
                expected_tag_fingerprint=(source["payload"].get("tag_filter") or {}).get("fingerprint"),
                expected_rule_revision=int(result["collection"]["rule_revision"]),
                match_session=session if str(rule.get("execution_kind")) == "COMBINED" else None)
        except ApiError as error:
            # Rule replacement is durable even if the old search snapshot can no longer
            # seed its cache; detail/refresh will present the new rule with no valid cache.
            result["initial_cache"] = {"published": False, "refresh_required": True,
                                       "reason": str(error.code)}
    return result


@router.get("/photo-smart-collections/{smart_id}", summary="Read a smart collection and its rule")
async def get_photo_smart_collection(request: Request, smart_id: int,
        instance_token: str | None = Query(default=None, min_length=1, max_length=128)) -> dict[str, Any]:
    catalog = service_of(request).catalog
    return await run_catalog_read(catalog, photo_smart_collections.detail,
                                  smart_id, instance_token=instance_token, tag_cache=_smart_tag_cache(catalog))


@router.post("/photo-smart-collections/{smart_id}/refresh", summary="Queue one bounded smart collection refresh")
async def post_photo_smart_refresh(payload: PhotoSmartRefreshRequest, request: Request,
                                   smart_id: int) -> dict[str, Any]:
    context = context_of(request)
    result = await context.run_foreground_write(
        "photo_smart_refresh", runner=context.photo_smart_refresh_runner(), smart_id=smart_id,
        instance_token=payload.instance_token, manual=payload.manual)
    return {key: value for key, value in result.items() if key != "lease_owner"}


@router.patch("/photo-smart-collections/{smart_id}", summary="Rename a smart collection")
async def patch_photo_smart_collection(payload: PhotoSmartCollectionRenameRequest, request: Request,
                                       smart_id: int) -> dict[str, Any]:
    context_of(request).service()
    return await context_of(request).run_foreground_write(
        "photo_smart_rename", smart_id=smart_id, instance_token=payload.instance_token,
        expected_revision=payload.expected_revision, name=payload.name)


@router.delete("/photo-smart-collections/{smart_id}", summary="Delete a smart collection")
async def delete_photo_smart_collection(payload: PhotoSmartCollectionDeleteRequest, request: Request,
                                        smart_id: int) -> dict[str, Any]:
    context_of(request).service()
    return await context_of(request).run_foreground_write(
        "photo_smart_delete", smart_id=smart_id, instance_token=payload.instance_token,
        expected_revision=payload.expected_revision)


@router.get("/photo-smart-collections/{smart_id}/exclusions", summary="Page recoverable smart collection exclusions")
async def get_photo_smart_exclusions(request: Request, smart_id: int,
        instance_token: str = Query(min_length=1, max_length=128),
        limit: int = Query(default=50, ge=1, le=50), cursor: str | None = Query(default=None, max_length=2048),
        before_cursor: str | None = Query(default=None, max_length=2048),
        anchor: str | None = Query(default=None, max_length=2048),
        before_anchor: str | None = Query(default=None, max_length=2048)) -> dict[str, Any]:
    return await run_catalog_read(service_of(request).catalog, photo_smart_collections.exclusions_page,
        smart_id, instance_token=instance_token, limit=limit, cursor=cursor, before_cursor=before_cursor,
        anchor=anchor, before_anchor=before_anchor)


@router.get("/photo-smart-collections/{smart_id}/assets", summary="Page a smart collection's current or cached results")
async def get_photo_smart_assets(request: Request, smart_id: int,
        instance_token: str = Query(min_length=1, max_length=128),
        limit: int = Query(default=50, ge=1, le=50), cursor: str | None = Query(default=None, max_length=2048),
        before_cursor: str | None = Query(default=None, max_length=2048),
        anchor: str | None = Query(default=None, max_length=2048),
        before_anchor: str | None = Query(default=None, max_length=2048),
        seek_date: str | None = Query(default=None, min_length=10, max_length=10),
        navigation_range: bool = False,
        position_summary: bool = False, position_metadata: bool = False,
        seek_position: int | None = Query(default=None, ge=0), position_revision: str | None = Query(default=None, max_length=256),
        order: Literal["rank", "capture_desc", "effective_desc"] = "rank") -> dict[str, Any]:
    if sum(value is not None for value in (cursor, before_cursor, anchor, before_anchor)) > 1:
        raise ApiError(INVALID_CURSOR, "不能同时使用多个游标", status=409)
    if (position_summary or position_metadata) and order != "effective_desc":
        raise ApiError(VALIDATION_ERROR, "位置元数据需要有效时间排序", status=422)
    context = context_of(request)
    service = context.service()
    info = await run_catalog_read(service.catalog, photo_smart_collections.detail, smart_id,
                                  tag_cache=_smart_tag_cache(service.catalog), instance_token=instance_token)
    collection, rule = info["collection"], info["rule"]
    if collection["freshness"] == "TAG_UNAVAILABLE":
        return {"collection": collection, "assets": [], "has_more": False, "next_cursor": None,
                "freshness": "TAG_UNAVAILABLE", "refresh_required": False}
    if (seek_date is not None or navigation_range) and collection["execution_kind"] != "FILTER" and collection["freshness"] != "CURRENT":
        raise ApiError("PHOTO_SMART_NAVIGATION_UNAVAILABLE", "当前结果尚无可定位的稳定快照", status=409)
    if (seek_date is not None or navigation_range) and (order != "effective_desc" or
            any(value is not None for value in (cursor, before_cursor, anchor, before_anchor)) or (seek_date is not None and navigation_range)):
        raise ApiError(VALIDATION_ERROR, "日期导航需要时间排序且不能与游标同时使用", status=422)
    if seek_position is not None and (order != "effective_desc" or
            (collection["execution_kind"] != "FILTER" and collection["freshness"] != "CURRENT") or
            any(value is not None for value in (cursor, before_cursor, anchor, before_anchor, seek_date)) or navigation_range or not position_revision):
        raise ApiError(VALIDATION_ERROR, "位置导航需要稳定的筛选时间排序", status=422)
    if collection.get("strong_match_rebuild_required"):
        return {"collection": collection, "assets": [], "has_more": False, "next_cursor": None,
                "freshness": collection["freshness"], "coverage": "BOUNDED",
                "refresh_required": True}
    if collection["execution_kind"] == "FILTER":
        def position_suffix(inner: str) -> str:
            return hashlib.sha256(json.dumps([inner, int(smart_id), instance_token, collection["rule_revision"],
                collection["exclusions_revision"], collection["revision"], collection.get("build_id")],
                separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        inner_position_revision = None
        if seek_position is not None:
            inner_position_revision, separator, suffix = str(position_revision).partition(".")
            if not separator or suffix != position_suffix(inner_position_revision):
                raise ApiError(CATALOG_FILTER_REVISION_STALE, "智能合集范围已变化，请重新加载", status=409)
        if order == "rank" and any(value is not None for value in (before_cursor, anchor, before_anchor)):
            raise ApiError(INVALID_CURSOR, "此筛选排序暂不支持反向游标", status=409)
        binding = [int(smart_id), str(instance_token), int(collection["rule_revision"]),
                   int(collection["exclusions_revision"]), order]
        supplied = next((value for value in (cursor, before_cursor, anchor, before_anchor) if value is not None), None)
        position = photo_smart_collections._cursor_decode(supplied, "psf1", binding)
        if position is not None and (not isinstance(position, list) or
                                     (len(position) not in (10, 12) if order in {"capture_desc", "effective_desc"} else
                                      len(position) != 2)):
            raise ApiError(INVALID_CURSOR, "智能合集游标无效，请刷新", status=409)
        inner_session, inner_cursor = position if position and order == "rank" else [None, None]
        capture_position = position if position and order in {"capture_desc", "effective_desc"} else None
        seed_values = dict(rule["request"])
        seed_values["request_id"] = "smart-page-seed-" + secrets.token_hex(8)
        seed = PlaceAwareSearchRequestModel.model_validate(seed_values)
        query = seed.model_copy(update={"request_id": "smart-page-" + secrets.token_hex(8),
            "cursor": inner_cursor if order == "rank" else None,
            "search_session_id": inner_session if order == "rank" else None,
            "page_size": 50 if order in {"capture_desc", "effective_desc"} else int(limit)})
        reverse = before_cursor is not None or before_anchor is not None
        read = _disconnectable_search if position_summary or seek_position is not None else run_catalog_search
        target = request if position_summary or seek_position is not None else service.catalog
        page = await read(target, _place_aware_search_worker, query,
            context=context, data_root=service.data_root, filter_statistics=False,
            filter_exclusion_smart_id=int(smart_id),
            filter_order=order if order in {"capture_desc", "effective_desc"} else "asset_id",
            filter_capture_position=capture_position, filter_capture_reverse=reverse,
            filter_capture_inclusive=anchor is not None or before_anchor is not None,
            filter_capture_limit=int(limit) if order in {"capture_desc", "effective_desc"} else None,
            filter_navigation=(seek_date, navigation_range, position_summary, seek_position, inner_position_revision, position_metadata)
                if seek_date is not None or navigation_range or seek_position is not None or position_metadata else None)
        if isinstance(page, Response):
            return page
        selected = page.get("hits", [])
        ids = [int(hit["asset_id"]) for hit in selected]
        assets = _photo_smart_summaries(service, ids)
        if rule["request"].get("tag_filter") or seek_date is not None or navigation_range or seek_position is not None:
            await run_catalog_read(service.catalog, _verify_smart_navigation_identity, smart_id,
                                   instance_token=instance_token, rule_revision=int(collection["rule_revision"]),
                                   exclusions_revision=int(collection["exclusions_revision"]),
                                   filter_revision=int(page["catalog_filter_revision"]))
        has_more = bool(page.get("has_more"))
        start_position, end_position = page.get("smart_capture_start"), page.get("smart_capture_end")
        next_position = ([page.get("search_session_id"), page.get("next_cursor")] if order == "rank" else
                         end_position if reverse else page.get("smart_capture_position"))
        result = {"collection": collection, "assets": assets, "hits": selected,
                "has_more": bool(selected) if reverse else has_more,
                "next_cursor": photo_smart_collections._cursor_encode("psf1", binding, next_position)
                    if next_position and (reverse or has_more) else None,
                "start_cursor": photo_smart_collections._cursor_encode("psf1", binding, start_position) if start_position else None,
                "end_cursor": photo_smart_collections._cursor_encode("psf1", binding, end_position) if end_position else None,
                "freshness": "CURRENT", "coverage": "DYNAMIC",
                "catalog_filter_revision": page.get("catalog_filter_revision"),
                "navigation_scope": hashlib.sha256(json.dumps([page.get("navigation_scope"), int(smart_id),
                    instance_token, collection["rule_revision"], collection["exclusions_revision"], collection.get("build_id")],
                    separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()}
        if navigation_range:
            result.update(earliest=page.get("earliest"), latest=page.get("latest"))
        if page.get("position_revision") is not None:
            inner = str(page["position_revision"])
            result.update({key:page[key] for key in ("position_start", "position_count", "position_total", "position_months") if key in page})
            result["position_revision"] = inner + "." + position_suffix(inner)
        if seek_date is not None or seek_position is not None:
            result.update(seek_asset_id=page.get("seek_asset_id"),
                          previous_cursor=result["start_cursor"] if page.get("navigation_has_previous") else None)
        return result
    stale_browse = info["collection"]["freshness"] in {"STALE", "REFRESHING"}
    if stale_browse:
        if rule["request"].get("tag_filter") or not info.get("build_id"):
            return {"collection": collection, "assets": [], "has_more": False, "next_cursor": None,
                    "freshness": collection["freshness"], "coverage": "BOUNDED",
                    "refresh_required": True}
        cache_rule = service.catalog.read_one(
            "SELECT cache_rule_revision FROM photo_smart_cache_state WHERE smart_id=?", (int(smart_id),),
        )
        if cache_rule is None or int(cache_rule["cache_rule_revision"] or 0) != int(collection["rule_revision"]):
            return {"collection": collection, "assets": [], "has_more": False, "next_cursor": None,
                    "freshness": "STALE", "coverage": "BOUNDED", "refresh_required": True,
                    "rule_replaced": True}
        try:
            seed_values = dict(rule["request"])
            seed_values["request_id"] = "smart-stale-seed-" + secrets.token_hex(8)
            seed = PlaceAwareSearchRequestModel.model_validate(seed_values)
        except Exception as error:
            raise ApiError("PHOTO_SMART_SCOPE_UNVERIFIABLE", "无法验证当前智能合集范围，旧候选不可展示", status=409) from error
        qualification = await run_catalog_search(
            service.catalog, _place_aware_search_worker,
            seed.model_copy(update={"request_id": "smart-stale-qualify-" + secrets.token_hex(8),
                                    "cursor": None, "search_session_id": None}),
            context=context, data_root=service.data_root,
            ranked_candidate_build=(int(smart_id), str(info["build_id"])),
        )
        eligible_ids = [int(hit["asset_id"]) for hit in qualification.get("hits", [])]
        page = await run_catalog_read(
            service.catalog, photo_smart_collections.ranked_assets_page,
            service.media_cache(), smart_id, instance_token=instance_token, limit=limit,
            cursor=cursor, order=order, eligible_asset_ids=eligible_ids,
            before_cursor=before_cursor, anchor=anchor, before_anchor=before_anchor,
        )
        if page.get("freshness") != "CURRENT":
            page["stale_label"] = "上次结果·待更新"
        page["refresh_required"] = True
        return page
    read = _memory_disconnectable_read if position_summary or seek_position is not None else run_catalog_read
    target = request if position_summary or seek_position is not None else service.catalog
    return await read(target, photo_smart_collections.ranked_assets_page,
        service.media_cache(), smart_id, tag_cache=_smart_tag_cache(service.catalog),
        instance_token=instance_token, limit=limit, cursor=cursor, order=order,
        before_cursor=before_cursor, anchor=anchor, before_anchor=before_anchor,
        seek_date=seek_date, navigation_range=navigation_range, position_summary=position_summary,
        position_metadata=position_metadata, seek_position=seek_position, position_revision=position_revision,
        **({"map_memory_busy": False} if position_summary or seek_position is not None else {}))


@router.post("/photo-smart-collections/{smart_id}/save-static",
             summary="Save a smart collection result as an ordinary collection")
async def save_photo_smart_collection_static(payload: PhotoSmartSaveStaticRequest,
                                             request: Request, smart_id: int) -> dict[str, Any]:
    context = context_of(request)
    auth_session_id = request.cookies.get(SESSION_COOKIE)
    if not auth_session_id:
        raise ApiError(SESSION_INVALID, "application session is required", status=401)
    service = context.service()
    auth_hash = hashlib.sha256(auth_session_id.encode()).hexdigest()
    display_name, _ = photo_collections._name(payload.name)
    payload_hash = hashlib.sha256(json.dumps(
        [display_name, int(smart_id), payload.instance_token, int(payload.expected_revision), payload.order,
         bool(payload.confirm_stale), bool(payload.confirm_truncated), bool(payload.confirm_indexing)],
        ensure_ascii=False, separators=(",", ":"),
    ).encode()).hexdigest()
    replay = photo_collections.replay_create_request(
        service.catalog, payload.create_request_id, payload_hash=payload_hash, auth_session_hash=auth_hash,
    )
    if replay is not None:
        return replay
    info = await run_catalog_read(service.catalog, photo_smart_collections.detail, smart_id,
                                  tag_cache=_smart_tag_cache(service.catalog), instance_token=payload.instance_token)
    collection, rule = info["collection"], info["rule"]
    if int(collection["revision"]) != int(payload.expected_revision):
        raise ApiError("PHOTO_SMART_REVISION_CONFLICT", "智能合集已变化，请刷新后另存", status=409)
    execution_kind = str(collection["execution_kind"])
    tagged = bool(rule["request"].get("tag_filter"))
    if tagged and (collection["freshness"] == "TAG_UNAVAILABLE"
                   or (execution_kind != "FILTER" and collection["freshness"] != "CURRENT")):
        raise ApiError("TAG_FILTER_STALE", collection.get("tag_notice") or "标签合集结果需要更新后才能另存", status=409)
    if collection.get("strong_match_rebuild_required"):
        raise ApiError("PHOTO_SMART_STRONG_MATCH_REBUILD_REQUIRED",
                       "需要重新生成高度匹配结果后才能另存", status=409)
    eligible_ids: list[int]
    validation_state: dict[str, Any] | None = None
    if execution_kind == "FILTER":
        try:
            seed_values = dict(rule["request"])
            seed_values["request_id"] = "smart-static-filter-seed-" + secrets.token_hex(8)
            seed = PlaceAwareSearchRequestModel.model_validate(seed_values)
        except Exception as error:
            raise ApiError("PHOTO_SMART_SCOPE_UNVERIFIABLE", "无法验证当前筛选范围，不能另存", status=409) from error
        current = await run_catalog_search(
            service.catalog, _place_aware_search_worker,
            seed.model_copy(update={"request_id": "smart-static-filter-" + secrets.token_hex(8),
                                    "cursor": None, "search_session_id": None}),
            context=context, data_root=service.data_root, filter_authoritative_all=int(smart_id),
            filter_order=payload.order if payload.order in {"capture_desc", "effective_desc"} else "asset_id",
        )
        validation_state = current
        eligible_ids = [int(hit["asset_id"]) for hit in current.get("hits", [])]
        if bool(current.get("has_more")) or len(eligible_ids) > photo_collections.MAX_CREATE_IDS:
            raise ApiError("PHOTO_SMART_STATIC_TOO_LARGE", "当前筛选结果超过 5000 张，未创建普通合集", status=409,
                           details={"limit": photo_collections.MAX_CREATE_IDS})
    else:
        freshness = str(collection["freshness"])
        if freshness in {"NO_CACHE", "MODEL_REBIND_REQUIRED", "BLOCKED"} or not info.get("build_id"):
            raise ApiError("PHOTO_SMART_STATIC_CACHE_UNAVAILABLE", "当前没有可验证的已发布结果，不能另存", status=409,
                           details={"freshness": freshness})
        cache_rule = service.catalog.read_one(
            "SELECT cache_rule_revision FROM photo_smart_cache_state WHERE smart_id=?", (int(smart_id),),
        )
        if cache_rule is None or int(cache_rule["cache_rule_revision"] or 0) != int(collection["rule_revision"]):
            raise ApiError("PHOTO_SMART_STATIC_CACHE_UNAVAILABLE", "规则已替换，旧排名候选不能另存", status=409,
                           details={"freshness": freshness})
        needs_stale = freshness in {"STALE", "REFRESHING"}
        needs_truncated = bool(collection.get("truncated"))
        needs_indexing = bool(collection.get("indexing")) or bool(info.get("indexing"))
        required = {"confirm_stale": needs_stale, "confirm_truncated": needs_truncated,
                    "confirm_indexing": needs_indexing}
        if ((needs_stale and not payload.confirm_stale)
                or (needs_truncated and not payload.confirm_truncated)
                or (needs_indexing and not payload.confirm_indexing)):
            raise ApiError("PHOTO_SMART_STATIC_CONFIRMATION_REQUIRED",
                           "请确认要保存上次结果、可能截断的候选或索引未完成时的当前候选快照",
                           status=409, details={"required_confirmations": required,
                                                "candidate_count": int(collection["candidate_count"])})
        try:
            seed_values = dict(rule["request"])
            seed_values["request_id"] = "smart-static-rank-seed-" + secrets.token_hex(8)
            seed = PlaceAwareSearchRequestModel.model_validate(seed_values)
        except Exception as error:
            raise ApiError("PHOTO_SMART_SCOPE_UNVERIFIABLE", "无法验证当前智能合集范围，不能另存", status=409) from error
        qualification = await run_catalog_search(
            service.catalog, _place_aware_search_worker,
            seed.model_copy(update={"request_id": "smart-static-rank-" + secrets.token_hex(8),
                                    "cursor": None, "search_session_id": None}),
            context=context, data_root=service.data_root,
            ranked_candidate_build=(int(smart_id), str(info["build_id"])),
        )
        validation_state = qualification
        eligible_ids = [int(hit["asset_id"]) for hit in qualification.get("hits", [])]
        ordered = await run_catalog_read(
            service.catalog, photo_smart_collections.ranked_assets_for_static_save,
            service.media_cache(), smart_id, instance_token=payload.instance_token,
            order=payload.order, eligible_asset_ids=eligible_ids, tag_cache=_smart_tag_cache(service.catalog),
        )
        if tagged and ordered.get("freshness") != "CURRENT":
            raise ApiError("TAG_FILTER_STALE", "标签合集结果已变化，请更新后另存", status=409)
        eligible_ids = [int(asset["asset_id"]) for asset in ordered["assets"]]
    source_hash = hashlib.sha256(json.dumps(
        [int(smart_id), payload.instance_token, int(payload.expected_revision)], separators=(",", ":"),
    ).encode()).hexdigest()
    search_scope = None if validation_state is None else validation_state.get("search_scope")
    person_scope = None if validation_state is None else validation_state.get("collection_scope")
    place_scope = None if validation_state is None else validation_state.get("place_scope")
    expected_photo_scope = None if not isinstance(search_scope, dict) or search_scope.get("kind") != "photo_collection" else (
        int(search_scope["photo_collection_id"]), str(search_scope["instance_token"]), int(search_scope["revision"])
    )
    expected_person_scope = None if not isinstance(person_scope, dict) else (
        int(person_scope["collection_id"]), str(person_scope["instance_token"]), int(person_scope["revision"])
    )
    expected_place_scope = None if not isinstance(place_scope, dict) else (
        int(place_scope["suggestion_revision"]), place_scope.get("package_revision")
    )
    return await context.run_foreground_write(
        "photo_collection_create", name=payload.name, request_id=payload.create_request_id, source_hash=source_hash,
        expected_tag_filter=_confirmed_tag_filter(validation_state) if tagged else None,
        asset_ids=eligible_ids, request_payload_hash=payload_hash,
        auth_session_hash=auth_hash,
        expected_catalog_filter_revision=(None if validation_state is None else
                                           validation_state.get("catalog_filter_revision")),
        expected_favorites_revision=(None if validation_state is None else
                                     validation_state.get("favorites_revision")),
        expected_photo_collection=expected_photo_scope,
        expected_person_collection=expected_person_scope,
        expected_place_scope=expected_place_scope,
        expected_smart_collection=(int(smart_id), payload.instance_token, int(payload.expected_revision),
                                   int(collection["rule_revision"]), int(collection["exclusions_revision"]),
                                   None if execution_kind == "FILTER" else str(info["build_id"])),
    )


def _verify_smart_navigation_identity(catalog: Any, smart_id: int, *, instance_token: str,
                                      rule_revision: int, exclusions_revision: int, filter_revision: int) -> None:
    with catalog.read_snapshot() as connection:
        row = connection.execute("SELECT instance_token,rule_revision,exclusions_revision FROM photo_smart_collections WHERE smart_id=?", (smart_id,)).fetchone()
        if (row is None or str(row[0]) != instance_token or int(row[1]) != rule_revision or
                int(row[2]) != exclusions_revision or place_revision.read_filter_revision(connection) != filter_revision):
            raise ApiError(CATALOG_FILTER_REVISION_STALE, "智能合集范围已变化，请重新打开", status=409)


def _photo_smart_summaries(service: Any, asset_ids: list[int]) -> list[dict[str, Any]]:
    if not asset_ids:
        return []
    from photo_search.api.queries import (
        locations_by_asset,
        summarize_asset,
        summarize_registered_locations,
    )

    marks = ",".join("?" for _ in asset_ids)
    rows = service.catalog.read_all(
        f"SELECT asset_id,sha256,byte_size,created_at FROM assets WHERE asset_id IN ({marks})", tuple(asset_ids))
    by_id = {int(row["asset_id"]): row for row in rows}
    locations = locations_by_asset(service.catalog, asset_ids)
    time_views = taken_time_read.asset_views(service.catalog.connection, asset_ids)
    from photo_search.taken_time import effective_catalog

    effective_views = effective_catalog.published_views(service.catalog.connection, asset_ids)
    time_pending = not taken_time_read.rules_version_matches(service.catalog.connection)
    result = [summarize_asset(service.media_cache(), asset_id=asset_id, sha256=str(by_id[asset_id]["sha256"]),
        byte_size=int(by_id[asset_id]["byte_size"]), created_at=int(by_id[asset_id]["created_at"]),
        locations=locations.get(asset_id, [])) for asset_id in asset_ids if asset_id in by_id]
    for asset in result:
        asset.update(summarize_registered_locations(locations.get(int(asset["asset_id"]), [])))
        asset["taken_time"] = time_views.get(int(asset["asset_id"]))
        asset["effective_time"] = effective_views.get(int(asset["asset_id"]))
        asset["time_pending"] = time_pending
    return result


@router.put("/photo-smart-collections/{smart_id}/exclusions/{asset_id}", summary="Exclude a photo from a smart collection")
async def put_photo_smart_exclusion(payload: PhotoSmartExclusionRequest, request: Request,
                                   smart_id: int, asset_id: int) -> dict[str, Any]:
    context_of(request).service()
    return await context_of(request).run_foreground_write(
        "photo_smart_exclusion", smart_id=smart_id, asset_id=asset_id,
        instance_token=payload.instance_token, expected_revision=payload.expected_revision, excluded=True)


@router.delete("/photo-smart-collections/{smart_id}/exclusions/{asset_id}", summary="Restore a smart collection exclusion")
async def delete_photo_smart_exclusion(payload: PhotoSmartExclusionRequest, request: Request,
                                      smart_id: int, asset_id: int) -> dict[str, Any]:
    context_of(request).service()
    return await context_of(request).run_foreground_write(
        "photo_smart_exclusion", smart_id=smart_id, asset_id=asset_id,
        instance_token=payload.instance_token, expected_revision=payload.expected_revision, excluded=False)


@router.get("/photo-collections/{collection_id}/assets", summary="Page ordinary photo collection members")
async def get_photo_collection_assets(request: Request, collection_id: int,
        instance_token: str = Query(min_length=1, max_length=128),
        limit: int = Query(default=50, ge=1, le=50), cursor: str | None = Query(default=None, max_length=2048),
        before_cursor: str | None = Query(default=None, max_length=2048),
        anchor: str | None = Query(default=None, max_length=2048),
        before_anchor: str | None = Query(default=None, max_length=2048)) -> dict[str, Any]:
    service = service_of(request)
    return await run_catalog_read(service.catalog, photo_collections.assets_page, service.media_cache(),
        collection_id, instance_token=instance_token, limit=limit, cursor=cursor, before_cursor=before_cursor,
        anchor=anchor, before_anchor=before_anchor)


@router.post("/photo-collections/{collection_id}/members/batch", summary="Edit ordinary photo collection members")
async def edit_photo_collection_members(payload: PhotoCollectionMembersRequest, request: Request,
                                       collection_id: int) -> dict[str, Any]:
    return await context_of(request).run_foreground_write("photo_collection_members", collection_id=collection_id, asset_ids=payload.asset_ids,
        action=payload.action, instance_token=payload.instance_token, expected_revision=payload.expected_revision)


@router.post("/photo-collections/from-search", summary="Save an authoritative search result in a new collection")
async def create_photo_collection_from_search(payload: PhotoCollectionFromSearchRequest,
                                              request: Request) -> dict[str, Any]:
    context = context_of(request)
    auth_session_id = request.cookies.get(SESSION_COOKIE)
    if not auth_session_id:
        raise ApiError(SESSION_INVALID, "application session is required", status=401)
    replay = photo_collections.replay_search_create(
        context.service().catalog, payload.create_request_id, payload.name,
        payload.source_token, auth_session_id,
    )
    if replay is not None:
        return replay
    try:
        source = context.resolve_photo_collection_source(payload.source_token, auth_session_id=auth_session_id)
    except ValueError as error:
        raise ApiError(INVALID_CURSOR, str(error), status=409) from error
    if source["mode"] != payload.mode:
        raise ApiError(INVALID_CURSOR, "保存模式与搜索来源不符，请重新搜索", status=409)
    ids: list[int] = []
    expected_catalog_revision = source.get("catalog_filter_revision")
    place_scope = source.get("place_scope")
    expected_place_scope = None if not isinstance(place_scope, dict) else (
        int(place_scope["suggestion_revision"]), place_scope.get("package_revision")
    )
    expected_favorites_revision = source.get("favorites_revision")
    expected_photo_collection = None
    scope = source.get("search_scope")
    if isinstance(scope, dict) and scope.get("kind") == "photo_collection":
        expected_photo_collection = (int(scope["photo_collection_id"]), str(scope["instance_token"]), int(scope["revision"]))
    collection_scope = source.get("collection_scope")
    expected_person_collection = None if not isinstance(collection_scope, dict) else (
        int(collection_scope["collection_id"]), str(collection_scope["instance_token"]), int(collection_scope["revision"])
    )
    if payload.mode == "ranked_candidates":
        session = context.search_sessions.get(str(source["search_session_id"]))
        if session is None:
            raise ApiError(SEARCH_SESSION_EXPIRED, "搜索候选已过期，请重新搜索后保存", status=409)
        if not session.entries:
            raise ApiError("PHOTO_COLLECTION_EMPTY_SEARCH", "本次搜索没有可保存的候选照片", status=409)
        try:
            seed = PlaceAwareSearchRequestModel.model_validate(source["payload"])
        except Exception as error:
            raise ApiError(INVALID_CURSOR, "搜索保存凭据与原始请求不匹配，请重新搜索", status=409) from error
        validation_request = seed.model_copy(update={
            "search_session_id": session.session_id,
            "cursor": context.search_sessions.encode_cursor(session.session_id, 0),
        })
        # Re-enter the authoritative continuation path with a valid position-zero cursor.
        # It checks profile/generation, catalog and suggestion revisions, and place/person/
        # photo-collection scope bindings without running retrieval for another candidate set.
        await run_catalog_search(service_of(request).catalog, _place_aware_search_worker,
                                 validation_request, context=context,
                                 data_root=context.service().data_root)
        if bool(session.candidates_truncated) and not payload.confirm_truncated:
            raise ApiError("PHOTO_COLLECTION_TRUNCATION_CONFIRMATION_REQUIRED",
                           "候选可能被截断；确认后将保存当前候选快照", status=409,
                           details={"candidate_count": len(session.entries), "candidates_truncated": True})
        ids = [int(entry.asset_id) for entry in session.entries]
        expected_catalog_revision = int(session.catalog_filter_revision)
        expected_favorites_revision = session.extra.get("favorites_revision")
    else:
        service = context.service()
        try:
            seed = PlaceAwareSearchRequestModel.model_validate(source["payload"])
        except Exception as error:
            raise ApiError(INVALID_CURSOR, "保存搜索来源已损坏，请重新搜索", status=409) from error
        cursor = None
        search_session_id = str(source["search_session_id"])
        first_page = True
        while True:
            page_payload = seed.model_copy(update={"cursor": cursor, "search_session_id": None if first_page else search_session_id})
            page = await run_catalog_search(service.catalog, _place_aware_search_worker, page_payload,
                                            context=context, data_root=service.data_root,
                                            filter_statistics=first_page)
            if page.get("catalog_filter_revision") != expected_catalog_revision:
                raise ApiError(CATALOG_FILTER_REVISION_STALE, "搜索筛选已变化，请重新搜索后保存", status=409)
            if not _photo_collection_source_scope_matches(source, page):
                raise ApiError(CATALOG_FILTER_REVISION_STALE, "地点或人物合集搜索范围已变化，请重新搜索后保存", status=409)
            ids.extend(int(hit["asset_id"]) for hit in page.get("hits", []))
            total_candidates = page.get("total_candidates")
            if len(ids) > 5000 or (total_candidates is not None and int(total_candidates) > 5000):
                raise ApiError("PHOTO_COLLECTION_FILTER_RESULT_TOO_LARGE",
                               "全部筛选结果超过 5000 张，本次未创建合集；请细化筛选或分批选择", status=409,
                               details={"limit": 5000, "observed_at_least": max(5001, len(ids))})
            if not page.get("has_more"):
                break
            cursor = page.get("next_cursor")
            if not cursor:
                raise ApiError(INVALID_CURSOR, "筛选结果续页凭据缺失，请重新搜索", status=409)
            first_page = False
            expected_favorites_revision = page.get("favorites_revision", expected_favorites_revision)
            if len(ids) + int(page.get("page_size", 0)) > 5000:
                raise ApiError("PHOTO_COLLECTION_FILTER_RESULT_TOO_LARGE",
                               "全部筛选结果超过 5000 张，本次未创建合集；请细化筛选或分批选择", status=409,
                               details={"limit": 5000, "observed_at_least": 5001})
        if not ids:
            raise ApiError("PHOTO_COLLECTION_EMPTY_SEARCH", "本次搜索没有可保存的照片", status=409)
    token_hash = hashlib.sha256(payload.source_token.encode()).hexdigest()
    source_identity = hashlib.sha256(json.dumps(
        ["photo_collection_search", token_hash], separators=(",", ":")
    ).encode()).hexdigest()
    return await context.run_foreground_write(
        "photo_collection_create", name=payload.name, request_id=payload.create_request_id,
        expected_tag_filter=source["payload"].get("tag_filter"),
        source_hash=source_identity, asset_ids=ids,
        request_payload_hash=photo_collections.create_request_payload_hash(payload.name, source_identity),
        auth_session_hash=hashlib.sha256(auth_session_id.encode()).hexdigest(),
        source_token_hash=token_hash,
        expected_catalog_filter_revision=None if expected_catalog_revision is None else int(expected_catalog_revision),
        expected_favorites_revision=None if expected_favorites_revision is None else int(expected_favorites_revision),
        expected_photo_collection=expected_photo_collection,
        expected_person_collection=expected_person_collection,
        expected_place_scope=expected_place_scope,
    )


def _photo_collection_source_scope_matches(source: dict[str, Any], page: dict[str, Any]) -> bool:
    """Compare every separately versioned search scope captured by the source token."""
    for key in ("place_scope", "collection_scope"):
        expected, current = source.get(key), page.get(key)
        if expected is None or current is None:
            if expected is not current:
                return False
            continue
        if not isinstance(expected, dict) or not isinstance(current, dict):
            return False
        fields = ("kind", "key", "collection_id", "instance_token", "revision",
                  "catalog_filter_revision", "suggestion_revision", "package_revision")
        if any(expected.get(field) != current.get(field) for field in fields):
            return False
    return True


@router.post("/photo-collections/{collection_id}/members/from-search",
             summary="Append an authoritative search result to an existing photo collection")
async def append_photo_collection_from_search(payload: PhotoCollectionAppendFromSearchRequest,
                                             request: Request, collection_id: int) -> dict[str, Any]:
    context = context_of(request)
    auth_session_id = request.cookies.get(SESSION_COOKIE)
    if not auth_session_id:
        raise ApiError(SESSION_INVALID, "application session is required", status=401)
    service = context.service()
    replay = photo_collections.replay_search_append(
        service.catalog, payload.request_id, collection_id=collection_id,
        instance_token=payload.instance_token, source_token=payload.source_token,
        mode=payload.mode, confirm_truncated=payload.confirm_truncated,
        auth_session_id=auth_session_id,
    )
    if replay is not None:
        return replay
    try:
        source = context.resolve_photo_collection_source(payload.source_token, auth_session_id=auth_session_id)
    except ValueError as error:
        raise ApiError(INVALID_CURSOR, str(error), status=409) from error
    if source["mode"] != payload.mode:
        raise ApiError(INVALID_CURSOR, "保存模式与搜索来源不符，请重新搜索", status=409)
    scope = source.get("search_scope")
    expected_photo_collection = None
    if isinstance(scope, dict) and scope.get("kind") == "photo_collection":
        expected_photo_collection = (int(scope["photo_collection_id"]), str(scope["instance_token"]), int(scope["revision"]))
    expected_catalog_revision = source.get("catalog_filter_revision")
    place_scope = source.get("place_scope")
    expected_place_scope = None if not isinstance(place_scope, dict) else (
        int(place_scope["suggestion_revision"]), place_scope.get("package_revision")
    )
    expected_favorites_revision = source.get("favorites_revision")
    person_scope = source.get("collection_scope")
    expected_person_collection = None if not isinstance(person_scope, dict) else (
        int(person_scope["collection_id"]), str(person_scope["instance_token"]), int(person_scope["revision"])
    )
    ids: list[int] = []
    if payload.mode == "ranked_candidates":
        session = context.search_sessions.get(str(source["search_session_id"]))
        if session is None:
            raise ApiError(SEARCH_SESSION_EXPIRED, "搜索候选已过期，请重新搜索后保存", status=409)
        if not session.entries:
            raise ApiError("PHOTO_COLLECTION_EMPTY_SEARCH", "本次搜索没有可保存的候选照片", status=409)
        try:
            seed = PlaceAwareSearchRequestModel.model_validate(source["payload"])
        except Exception as error:
            raise ApiError(INVALID_CURSOR, "搜索保存凭据与原始请求不匹配，请重新搜索", status=409) from error
        validation_request = seed.model_copy(update={
            "search_session_id": session.session_id,
            "cursor": context.search_sessions.encode_cursor(session.session_id, 0),
        })
        await run_catalog_search(service.catalog, _place_aware_search_worker, validation_request,
                                 context=context, data_root=service.data_root)
        if bool(session.candidates_truncated) and not payload.confirm_truncated:
            raise ApiError("PHOTO_COLLECTION_TRUNCATION_CONFIRMATION_REQUIRED",
                           "候选可能被截断；确认后将追加当前候选快照", status=409,
                           details={"candidate_count": len(session.entries), "candidates_truncated": True})
        ids = [int(entry.asset_id) for entry in session.entries]
        expected_catalog_revision = int(session.catalog_filter_revision)
        expected_favorites_revision = session.extra.get("favorites_revision")
    else:
        try:
            seed = PlaceAwareSearchRequestModel.model_validate(source["payload"])
        except Exception as error:
            raise ApiError(INVALID_CURSOR, "保存搜索来源已损坏，请重新搜索", status=409) from error
        cursor = None
        first_page = True
        while True:
            page_payload = seed.model_copy(update={"cursor": cursor,
                "search_session_id": None if first_page else str(source["search_session_id"])})
            page = await run_catalog_search(service.catalog, _place_aware_search_worker, page_payload,
                                            context=context, data_root=service.data_root,
                                            filter_statistics=first_page)
            if page.get("catalog_filter_revision") != expected_catalog_revision:
                raise ApiError(CATALOG_FILTER_REVISION_STALE, "搜索筛选已变化，请重新搜索后保存", status=409)
            if not _photo_collection_source_scope_matches(source, page):
                raise ApiError(CATALOG_FILTER_REVISION_STALE, "地点或人物合集搜索范围已变化，请重新搜索后保存", status=409)
            ids.extend(int(hit["asset_id"]) for hit in page.get("hits", []))
            total_candidates = page.get("total_candidates")
            if len(ids) > 5000 or (total_candidates is not None and int(total_candidates) > 5000):
                raise ApiError("PHOTO_COLLECTION_FILTER_RESULT_TOO_LARGE",
                               "全部筛选结果超过 5000 张，本次未追加；请细化筛选或分批选择", status=409,
                               details={"limit": 5000, "observed_at_least": max(5001, len(ids))})
            if not page.get("has_more"):
                break
            cursor = page.get("next_cursor")
            if not cursor:
                raise ApiError(INVALID_CURSOR, "筛选结果续页凭据缺失，请重新搜索", status=409)
            first_page = False
            expected_favorites_revision = page.get("favorites_revision", expected_favorites_revision)
    if not ids:
        raise ApiError("PHOTO_COLLECTION_EMPTY_SEARCH", "本次搜索没有可追加的照片", status=409)
    append_payload_hash = photo_collections.append_request_payload_hash(
        collection_id, payload.instance_token, payload.source_token,
        payload.mode, payload.confirm_truncated,
    )
    return await context.run_foreground_write(
        "photo_collection_members", collection_id=collection_id, asset_ids=ids,
        expected_tag_filter=source["payload"].get("tag_filter"),
        action="add", instance_token=payload.instance_token,
        expected_revision=payload.expected_revision, max_batch=5000,
        expected_catalog_filter_revision=None if expected_catalog_revision is None else int(expected_catalog_revision),
        expected_favorites_revision=None if expected_favorites_revision is None else int(expected_favorites_revision),
        expected_photo_collection=expected_photo_collection,
        expected_person_collection=expected_person_collection,
        expected_place_scope=expected_place_scope,
        idempotency=(payload.request_id, hashlib.sha256(auth_session_id.encode()).hexdigest(), append_payload_hash),
    )


@router.get(
    "/assets",
    response_model=AssetListResponse,
    # ``taken_time`` is *conditional* by contract (ADR-0011 §8.1): it appears only when the
    # request carried a capture bound. ``exclude_unset`` keeps that promise without changing
    # any other key, because ``asset_page`` always returns every other field explicitly.
    response_model_exclude_unset=True,
    summary="Paged asset list",
)
async def list_assets(
    request: Request,
    source_id: int | None = None,
    availability: Literal["present", "missing", "any"] = "any",
    has_thumbnail: Literal["true", "false", "any"] = "any",
    order: AssetOrder = "asset_id",
    place_ids: list[int] | None = Query(default=None),
    include_descendants: bool = True,
    place_state: PlaceStateFilter = "any",
    suggestion_revision: int | None = Query(default=None, ge=0),
    text: str | None = Query(default=None),
    capture_from: str | None = Query(default=None, max_length=32),
    capture_to_exclusive: str | None = Query(default=None, max_length=32),
    media_type: Literal["all", "photo", "video"] = "all",
    video_codec: Literal["all", "h264", "hevc"] = "all",
    duration_min_ms: int | None = Query(default=None, ge=0, le=9223372036854775807),
    duration_max_ms: int | None = Query(default=None, ge=0, le=9223372036854775807),
    resolution: Literal["all", "sd", "hd", "fhd", "4k"] = "all",
    limit: int | None = None,
    cursor: str | None = None,
    include_locations: bool = False,
    include_taken_time: bool = False,
    include_suggestion_previews: bool = False,
    windowed: bool = False,
    before_cursor: str | None = Query(default=None, max_length=2048),
    anchor: str | None = Query(default=None, max_length=2048),
    before_anchor: str | None = Query(default=None, max_length=2048),
) -> dict[str, Any]:
    service = service_of(request)
    parameters = dict(
        limit=clamp_limit(limit),
        cursor=cursor,
        source_id=source_id,
        availability=availability,
        has_thumbnail=has_thumbnail,
        order=order,
        place_ids=place_ids,
        include_descendants=include_descendants,
        place_state=place_state,
        suggestion_revision=suggestion_revision,
        text=text,
        capture_from=capture_from,
        capture_to_exclusive=capture_to_exclusive,
        media_type=media_type, video_codec=video_codec, duration_min_ms=duration_min_ms,
        duration_max_ms=duration_max_ms, resolution=resolution,
        include_locations=include_locations,
        include_taken_time=include_taken_time,
        include_suggestion_previews=include_suggestion_previews,
        windowed=windowed, before_cursor=before_cursor, anchor=anchor, before_anchor=before_anchor,
    )
    projection = None
    if text is not None:
        projection = await run_catalog_projection(
            service.catalog, prepare_asset_page, **parameters
        )
    return await run_catalog_read(
        service.catalog, read_asset_page, service.media_cache(),
        projection=projection, **parameters,
    )


@router.post("/photo-random-sample", summary="Read one bounded random photo batch")
async def sample_random_photos(
    request: Request, payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    auth_session_id = request.cookies.get(SESSION_COOKIE)
    if not auth_session_id:
        raise ApiError(SESSION_INVALID, "a browser session is required", status=401)
    source_id = payload.get("source_id")
    if source_id is not None and (isinstance(source_id, bool) or not str(source_id).isdigit() or int(source_id) < 1):
        raise ApiError(random_browse.RANDOM_SAMPLE_INVALID, "图库范围参数无效", status=422)
    media_type = payload.get("media_type", "all")
    if media_type not in ("all", "photo", "video"):
        raise ApiError(random_browse.RANDOM_SAMPLE_INVALID, "媒体类型参数无效", status=422)
    count = payload.get("count", 300)
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= random_browse.MAX_BATCH_SIZE:
        raise ApiError(random_browse.RANDOM_SAMPLE_INVALID, "随机数量必须在 1 到 1000 之间", status=422)
    recent_ids = random_browse.validate_ids(
        payload.get("recent_ids", []), limit=random_browse.MAX_RECENT_IDS,
    )
    service = service_of(request)
    return await run_catalog_read(
        service.catalog, random_browse.sample_asset_ids,
        source_id=None if source_id is None else int(source_id), count=count, recent_ids=recent_ids,
        media_type=media_type,
    )


@router.post("/photo-random-summaries", summary="Read one bounded random photo page")
async def read_random_photo_summaries(
    request: Request, payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    auth_session_id = request.cookies.get(SESSION_COOKIE)
    if not auth_session_id:
        raise ApiError(SESSION_INVALID, "a browser session is required", status=401)
    source_id = payload.get("source_id")
    if source_id is not None and (isinstance(source_id, bool) or not str(source_id).isdigit() or int(source_id) < 1):
        raise ApiError(random_browse.RANDOM_SAMPLE_INVALID, "图库范围参数无效", status=422)
    asset_ids = random_browse.validate_ids(payload.get("asset_ids", []), limit=50)
    service = service_of(request)
    assets = await run_catalog_read(
        service.catalog, random_asset_summaries, service.media_cache(), asset_ids,
        source_id=None if source_id is None else int(source_id),
    )
    return {"assets": assets, "requested_count": len(asset_ids), "skipped_count": len(asset_ids) - len(assets)}


def _tag_read_options(service: Any, kind: str, album_tag_key: str | None) -> dict[str, Any]:
    if kind != "tag" and album_tag_key is None:
        return {}
    from photo_search.tags import preview_enabled
    from photo_search.tags.browse import cache_for

    return {"tag_cache": cache_for(service.catalog)} if preview_enabled() else {}


@router.get("/tags", summary="Photo tag directory")
async def list_tag_directory(request: Request, query: str = Query(default="", max_length=100),
                             cursor: str | None = Query(default=None, max_length=2048),
                             limit: int = Query(default=50, ge=1, le=100),
                             tag_id: int | None = Query(default=None, ge=1, le=9223372036854775807),
                             progress_only: bool = False, manual_only: bool = False) -> dict[str, Any]:
    from photo_search.tags import preview_enabled
    from photo_search.tags.browse import cache_for, directory
    if not preview_enabled():
        raise ApiError("TAG_PREVIEW_DISABLED", "主题预览未启用", status=404)
    body = await _memory_disconnectable_read(
        request, directory, map_memory_busy=False, search=query, cursor=cursor, limit=limit,
        manual_only=manual_only, tag_id=tag_id, progress_only=progress_only,
        tag_cache=cache_for(service_of(request).catalog),
    )
    if isinstance(body, Response):
        return body
    body["library_name"] = getattr(request.app.state, "workspace_name", "")
    return body


def _require_tag_preview() -> None:
    from photo_search.tags import preview_enabled

    if not preview_enabled():
        raise ApiError("TAG_PREVIEW_DISABLED", "主题功能未启用", status=404)


def _tag_error(exc: ValueError) -> ApiError:
    from photo_search.tags import TagConflict

    if isinstance(exc, TagConflict):
        message = {
            "personal tag name already exists": "个人标签名称已存在，请检查启用和已停用的标签。",
            "pin limit": "最多置顶 6 个主题，请先取消一个置顶。",
            "tag references changed": "引用此标签的智能合集已变化，请重新确认后停用。",
            "wrong library": "图库已切换，请重新打开照片。",
            "asset unavailable or being cleaned": "部分照片已不可用，本次修改未保存。",
        }.get(str(exc), "标签或照片状态已变化，请重新读取后再试。")
        return ApiError("TAG_CONFLICT", message, status=409)
    return ApiError("TAG_INVALID", "主题请求无效，请检查后重试。", status=422)


@router.get("/tags/options")
async def tag_options(
    request: Request,
    query: str = Query(default="", max_length=100),
    after: int = Query(default=0, ge=0, le=9223372036854775807),
    limit: int = Query(default=50, ge=1, le=100),
    inactive: bool = False,
    for_search: bool = False,
) -> dict[str, Any]:
    from photo_search.tags.edit import options

    _require_tag_preview()
    if inactive and for_search:
        raise ApiError("TAG_FILTER_INVALID", "不能搜索已停用的标签", status=422)
    return await _memory_disconnectable_read(
        request,
        options,
        map_memory_busy=False,
        search=query,
        after=after,
        limit=limit,
        inactive=inactive,
        for_search=for_search,
    )


@router.get("/tags/recognition", summary="Read automatic recognition status without loading a model")
async def tag_recognition_status(request: Request) -> dict[str, Any]:
    _require_tag_preview()
    from photo_search.tags import TagConflict
    from photo_search.tags.recognition import status

    try:
        return await _memory_disconnectable_read(request, status, map_memory_busy=False)
    except TagConflict as exc:
        raise ApiError(
            "TAG_RECOGNITION_CONFLICT", "当前图库的识别配置不可用，已停止加载。", status=409
        ) from exc


@router.post("/tags/recognition", summary="Save a library's topic selection or control recognition jobs")
async def control_tag_recognition(request: Request, payload: TagRecognitionRequest) -> dict[str, Any]:
    _require_tag_preview()
    context = context_of(request)
    if not context.data_root_lease_held:
        raise ApiError("TAG_CONTROL_UNAVAILABLE", "图库尚未就绪，请稍后重试。", status=503)

    async def submit_and_wake() -> dict[str, Any]:
        try:
            result = await context.run_foreground_write(
                "tag_recognition", **payload.model_dump(exclude_none=True)
            )
        except ValueError as exc:
            from photo_search.tags import TagConflict

            if isinstance(exc, TagConflict):
                raise ApiError(
                    "TAG_RECOGNITION_CONFLICT", "图库、识别规则或任务状态已变化，请刷新后重试。", status=409
                ) from exc
            raise _tag_error(exc) from exc
        if payload.action in ("select", "enable_trial", "disable_trial"):
            # Configuration alone never starts a worker, including on request replay.
            return result
        if not context.start_tag_incremental_after_lock():
            raise ApiError(
                "TAG_WORKER_UNAVAILABLE",
                "操作已保存，后台任务暂未唤醒。请重试刚才的操作或重新启动应用。",
                status=503,
            )
        return result

    # A disconnect between the durable write and the wake-up must not strand a run.
    work = asyncio.create_task(submit_and_wake())
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        await _drain_cancelled_task(work)
        raise


@router.get("/tags/{tag_id}/references")
async def tag_references(
    request: Request, tag_id: int, library_id: str = Query(min_length=1, max_length=200)
) -> dict[str, Any]:
    from photo_search.tags.edit import references

    _require_tag_preview()
    if not 1 <= tag_id <= 9223372036854775807:
        raise ApiError("TAG_INVALID", "标签编号无效", status=422)
    try:
        return await _memory_disconnectable_read(
            request, references, map_memory_busy=False, library_id=library_id, tag_id=tag_id
        )
    except ValueError as exc:
        raise _tag_error(exc) from exc


@router.get("/tags/assets/{asset_id}")
async def tag_asset(
    request: Request,
    asset_id: int,
    after: int = Query(default=0, ge=0, le=9223372036854775807),
    limit: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    from photo_search.tags.edit import asset_tags

    _require_tag_preview()
    if not 1 <= asset_id <= 9223372036854775807:
        raise ApiError("TAG_INVALID", "照片编号无效", status=422)
    try:
        return await _memory_disconnectable_read(
            request, asset_tags, map_memory_busy=False, asset_id=asset_id, after=after, limit=limit
        )
    except ValueError as exc:
        raise _tag_error(exc) from exc


async def _tag_write(request: Request, operation: str, payload: TagWriteRequest) -> dict[str, Any]:
    _require_tag_preview()
    try:
        return await context_of(request).run_foreground_write(
            operation, **payload.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        raise _tag_error(exc) from exc


@router.post("/tags/create")
async def create_tag(request: Request, payload: TagCreateRequest) -> dict[str, Any]:
    return await _tag_write(request, "tag_create", payload)


@router.post("/tags/update")
async def update_tag(request: Request, payload: TagUpdateRequest) -> dict[str, Any]:
    return await _tag_write(request, "tag_update", payload)


@router.post("/tags/decide")
async def decide_tag(request: Request, payload: TagDecisionRequest) -> dict[str, Any]:
    return await _tag_write(request, "tag_decide", payload)


@router.get("/timeline/album-tags", summary="Frequent tags within a person or place album")
async def get_timeline_album_tags(
    request: Request,
    kind: Literal["person", "place"],
    person_id: int | None = Query(default=None, ge=1, le=9223372036854775807),
    place_kind: Literal["city", "province", "district", "country"] | None = None,
    place_key: str | None = Query(default=None, min_length=1, max_length=256),
) -> dict[str, Any]:
    from photo_search.tags.browse import cache_for

    _require_tag_preview()
    allowed = {"kind", "person_id", "place_kind", "place_key", "mws_generation"}
    if any(k not in allowed or len(request.query_params.getlist(k)) != 1 for k in request.query_params):
        raise ApiError(VALIDATION_ERROR, "请选择单个人物或地点相册", status=422)
    service = service_of(request)
    return await _memory_disconnectable_read(
        request, timeline_queries.album_tags, map_memory_busy=False,
        kind=kind, person_id=person_id, place_kind=place_kind, place_key=place_key,
        data_root=service.data_root, tag_cache=cache_for(service.catalog),
    )


@router.get("/timeline/assets", summary="Read-only, scope-bound timeline page")
async def list_timeline_assets(
    request: Request,
    kind: str = "all",
    memory_type: Literal["day", "month"] | None = None,
    source_id: int | None = Query(default=None, ge=1),
    directory_path: str | None = Query(default=None, max_length=4096),
    include_descendants: bool = False,
    target_asset_id: int | None = Query(default=None, ge=1, le=9223372036854775807),
    person_id: int | None = Query(default=None, ge=1, le=9223372036854775807),
    collection_id: int | None = Query(default=None, ge=1),
    photo_collection_id: int | None = Query(default=None, ge=1),
    photo_collection_instance: str | None = Query(default=None, min_length=1, max_length=128),
    photo_collection_revision: int | None = Query(default=None, ge=1),
    place_kind: Literal["city", "province", "district", "country"] | None = None,
    place_key: str | None = Query(default=None, min_length=1, max_length=256),
    tag_key: str | None = Query(default=None, min_length=1, max_length=2048),
    album_tag_key: str | None = Query(default=None, min_length=1, max_length=2048),
    media_type: Literal["all", "photo", "video"] = "all",
    memory_range: bool = False,
    capture_from: str | None = None,
    capture_to_exclusive: str | None = None,
    effective_from: str | None = None,
    effective_to_exclusive: str | None = None,
    video_codec: Literal["all", "h264", "hevc"] = "all",
    duration_min_ms: int | None = Query(default=None, ge=0, le=9223372036854775807),
    duration_max_ms: int | None = Query(default=None, ge=0, le=9223372036854775807),
    resolution: Literal["all", "sd", "hd", "fhd", "4k"] = "all",
    time_basis: Literal["capture", "effective", "library"] = "capture",
    group_by: Literal["day", "month", "year"] = "day",
    bucket: Literal["all", "capture", "estimated", "unknown", "pending"] = "all",
    year: int | None = Query(default=None, ge=1, le=9999),
    month: int | None = Query(default=None, ge=1, le=12),
    seek_year: int | None = Query(default=None, ge=1, le=9999),
    seek_month: int | None = Query(default=None, ge=1, le=12),
    seek_date: str | None = Query(default=None, min_length=10, max_length=10),
    navigation_range: bool = False,
    position_summary: bool = False,
    position_metadata: bool = False,
    seek_position: int | None = Query(default=None, ge=0),
    position_read_version: str | None = Query(default=None, max_length=128),
    position_revision: str | None = Query(default=None, min_length=1, max_length=32),
    cursor: str | None = Query(default=None, max_length=2048),
    anchor: str | None = Query(default=None, max_length=2048),
    before_cursor: str | None = Query(default=None, max_length=2048),
    before_anchor: str | None = Query(default=None, max_length=2048),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> dict[str, Any]:
    service = service_of(request)
    memory_read = memory_type is not None or memory_range
    disconnectable = kind == "tag" or album_tag_key is not None or memory_read or seek_position is not None or position_summary or (
        time_basis == "effective" and position_metadata)
    read = _memory_disconnectable_read if disconnectable else run_catalog_read
    target = request if disconnectable else service.catalog
    return await read(
        target, timeline_queries.timeline_page,
        kind=kind, memory_type=memory_type,
        source_id=source_id,
        directory_path=directory_path,
        include_descendants=include_descendants,
        target_asset_id=target_asset_id,
        person_id=person_id,
        collection_id=collection_id,
        photo_collection_id=photo_collection_id,
        photo_collection_instance=photo_collection_instance,
        photo_collection_revision=photo_collection_revision,
        place_kind=place_kind,
        place_key=place_key,
        tag_key=tag_key,
        album_tag_key=album_tag_key,
        **_tag_read_options(service, kind, album_tag_key),
        data_root=service.data_root,
        media_type=media_type,
        memory_range=memory_range, capture_from=capture_from, capture_to_exclusive=capture_to_exclusive,
        effective_from=effective_from, effective_to_exclusive=effective_to_exclusive,
        video_codec=video_codec, duration_min_ms=duration_min_ms,
        duration_max_ms=duration_max_ms, resolution=resolution,
        time_basis=time_basis,
        group_by=group_by,
        bucket=bucket,
        year=year,
        month=month,
        seek_year=seek_year,
        seek_month=seek_month,
        seek_date=seek_date,
        navigation_range=navigation_range,
        position_summary=position_summary, position_metadata=position_metadata,
        seek_position=seek_position, position_read_version=position_read_version,
        position_revision=position_revision,
        cursor=cursor,
        anchor=anchor,
        before_cursor=before_cursor,
        before_anchor=before_anchor,
        limit=limit,
        **({"map_memory_busy": False} if disconnectable and not memory_read else {}),
    )


@router.get("/timeline/periods", summary="Read-only, scoped timeline date summary")
async def get_timeline_periods(
    request: Request,
    kind: str = "all",
    source_id: int | None = Query(default=None, ge=1),
    directory_path: str | None = Query(default=None, max_length=4096),
    include_descendants: bool = False,
    person_id: int | None = Query(default=None, ge=1, le=9223372036854775807),
    collection_id: int | None = Query(default=None, ge=1),
    photo_collection_id: int | None = Query(default=None, ge=1),
    photo_collection_instance: str | None = Query(default=None, min_length=1, max_length=128),
    photo_collection_revision: int | None = Query(default=None, ge=1),
    place_kind: Literal["city", "province", "district", "country"] | None = None,
    place_key: str | None = Query(default=None, min_length=1, max_length=256),
    tag_key: str | None = Query(default=None, min_length=1, max_length=2048),
    album_tag_key: str | None = Query(default=None, min_length=1, max_length=2048),
    media_type: Literal["all", "photo", "video"] = "all",
    memory_range: bool = False,
    capture_from: str | None = None,
    capture_to_exclusive: str | None = None,
    effective_from: str | None = None,
    effective_to_exclusive: str | None = None,
    video_codec: Literal["all", "h264", "hevc"] = "all",
    duration_min_ms: int | None = Query(default=None, ge=0, le=9223372036854775807),
    duration_max_ms: int | None = Query(default=None, ge=0, le=9223372036854775807),
    resolution: Literal["all", "sd", "hd", "fhd", "4k"] = "all",
    time_basis: Literal["capture", "effective", "library"] = "capture",
    year: int | None = Query(default=None, ge=1, le=9999),
) -> dict[str, Any]:
    service = service_of(request)
    disconnectable = kind == "tag" or album_tag_key is not None or memory_range or time_basis == "effective"
    read = _memory_disconnectable_read if disconnectable else run_catalog_read
    target = request if disconnectable else service.catalog
    return await read(
        target, timeline_queries.timeline_periods,
        kind=kind,
        source_id=source_id,
        directory_path=directory_path,
        include_descendants=include_descendants,
        person_id=person_id,
        collection_id=collection_id,
        photo_collection_id=photo_collection_id,
        photo_collection_instance=photo_collection_instance,
        photo_collection_revision=photo_collection_revision,
        place_kind=place_kind,
        place_key=place_key,
        tag_key=tag_key,
        album_tag_key=album_tag_key,
        **_tag_read_options(service, kind, album_tag_key),
        data_root=service.data_root,
        media_type=media_type,
        memory_range=memory_range, capture_from=capture_from, capture_to_exclusive=capture_to_exclusive,
        effective_from=effective_from, effective_to_exclusive=effective_to_exclusive,
        video_codec=video_codec, duration_min_ms=duration_min_ms,
        duration_max_ms=duration_max_ms, resolution=resolution,
        time_basis=time_basis,
        year=year,
        **({"map_memory_busy": False} if disconnectable and not memory_range else {}),
    )


@router.get("/assets/{asset_id}/admin-place", summary="Current administrative facets and exclusion reason")
async def get_asset_admin_place(request: Request, asset_id: int) -> dict[str, Any]:
    return cn_facets.asset_projection(context_of(request).service().catalog, asset_id)


@router.get("/assets/live-photo-states", summary="Live Photo availability for one bounded page")
async def live_photo_states(request: Request, asset_ids: str = Query(...)) -> dict[str, list[int]]:
    from photo_search.refresh.live_photo import PARSER_VERSION

    try:
        parts = asset_ids.split(",")
        if not 1 <= len(parts) <= 100 or any(not part.isascii() or not part.isdecimal() for part in parts):
            raise ValueError
        ids = list(dict.fromkeys(int(part) for part in parts))
        if any(value <= 0 or value > 9223372036854775807 for value in ids):
            raise ValueError
    except ValueError as error:
        raise ApiError("VALIDATION_ERROR", "Provide up to 100 valid asset IDs", status=422) from error
    rows = await run_catalog_read(service_of(request).catalog, _live_badge_rows, ids)
    return {"asset_ids": await asyncio.to_thread(_validated_live_badges, rows, PARSER_VERSION)}


def _live_badge_rows(catalog: Any, ids: list[int]) -> list[Any]:
    marks = ",".join("?" for _ in ids)
    rows = catalog.read_all(
        "SELECT l.location_id,l.asset_id,l.source_id,l.relative_path,l.size,l.mtime_ns,s.root_path,"
        "s.status AS source_status,a.sha256,p.still_asset_id,p.still_revision,p.still_size,p.still_mtime_ns,"
        "p.status AS pair_status,p.parser_version,p.pair_format,p.motion_source_id,p.motion_relative_path,"
        "p.motion_size,p.motion_mtime_ns "
        "FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id "
        "JOIN source_roots s ON s.source_id=l.source_id "
        "LEFT JOIN asset_live_photo_pairs p ON p.still_location_id=l.location_id "
        f"WHERE l.asset_id IN ({marks}) AND l.availability='PRESENT' ORDER BY l.asset_id,l.location_id",
        tuple(ids),
    )
    return rows


def _live_badge_candidate(row: Any, parser_version: int) -> bool:
    """Use database facts only; actual locations are still checked separately."""
    if (row["source_status"] != "ONLINE" or row["pair_status"] != "READY"
            or row["still_asset_id"] != int(row["asset_id"]) or row["still_revision"] != row["sha256"]
            or row["still_size"] != row["size"] or row["still_mtime_ns"] != row["mtime_ns"]
            or row["parser_version"] != parser_version or row["motion_source_id"] != row["source_id"]):
        return False
    if row["pair_format"] == "APPLE":
        return True
    return (row["pair_format"] in ("GOOGLE_1", "GOOGLE_V1")
            and row["motion_relative_path"] == row["relative_path"]
            and row["motion_size"] == row["size"] and row["motion_mtime_ns"] == row["mtime_ns"])


def _validated_live_badges(rows: list[Any], parser_version: int) -> list[int]:
    """Match the viewer's first actually readable location for each requested asset."""
    result = []
    # Keep every location for a candidate asset: the first readable copy still wins.
    candidates = {int(row["asset_id"]) for row in rows
                  if _live_badge_candidate(row, parser_version)}
    selected: set[int] = set()
    for row in rows:
        asset_id = int(row["asset_id"])
        if asset_id not in candidates or asset_id in selected:
            continue
        observed = {"location_id": row["location_id"], "source_id": row["source_id"],
                    "relative_path": row["relative_path"], "root_path": row["root_path"],
                    "size": row["size"], "mtime_ns": row["mtime_ns"]}
        try:
            resolve_observed_location_row(observed)
        except (ApiError, CatalogError, OSError):
            continue
        selected.add(asset_id)
        if not _live_badge_candidate(row, parser_version):
            continue
        try:
            if row["pair_format"] == "APPLE":
                observed.update(relative_path=row["motion_relative_path"], size=row["motion_size"], mtime_ns=row["motion_mtime_ns"])
                resolve_observed_location_row(observed)
            elif (row["pair_format"] not in ("GOOGLE_1", "GOOGLE_V1")
                  or row["motion_relative_path"] != row["relative_path"]
                  or row["motion_size"] != row["size"] or row["motion_mtime_ns"] != row["mtime_ns"]):
                continue
            result.append(asset_id)
        except (ApiError, CatalogError, OSError):
            continue
    return result


@router.get("/assets/{asset_id}", response_model=AssetDetail, summary="Asset detail")
async def get_asset(request: Request, asset_id: int) -> dict[str, Any]:
    context = context_of(request)
    service = context.service()
    detail = await _media_source_check(
        request, asset_detail, service.media_cache(), int(asset_id), redactor=context.redactor(),
    )
    if detail["media_type"] != "video" and (detail["width"] is None or detail["height"] is None):
        dimensions = await _disconnectable_dimension_probe(
            request, service.catalog, int(asset_id), detail["sha256"],
        )
        if isinstance(dimensions, Response):
            return dimensions
        if dimensions is not None:
            detail["width"], detail["height"] = dimensions
    has_live_candidate = detail.pop("_has_live_candidate")
    if detail["media_type"] != "video":
        from photo_search.refresh.live_photo import PARSER_VERSION

        detail["live_photo"] = None
        if not has_live_candidate:
            return detail
        # A pair on any copy is only a candidate: resolution still chooses the
        # first readable copy before checking whether that copy has a valid pair.
        try:
            try:
                rows = await _disconnectable_catalog_read(request, _live_badge_rows, [int(asset_id)])
            except sqlite3.OperationalError as error:
                code = getattr(error, "sqlite_errorcode", None)
                if code is None or (code & 0xff) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise
                return detail
            if isinstance(rows, Response):
                return rows
            if any(_live_badge_candidate(row, PARSER_VERSION) for row in rows):
                detail["live_photo"] = await _media_source_check(request, _live_photo_detail, int(asset_id))
        except (ApiError, CatalogError) as error:
            if error.code == "MEDIA_INTERRUPTED":
                raise
    return detail


def _probe_detail_dimensions(rows: list[Any], asset_id: int, stop: Any = None) -> tuple[int, int] | None:
    """Resolve and recheck the same registered source on the I/O thread."""
    try:
        location = resolve_present_location_rows(rows, asset_id)
        observed = {"location_id": location.location_id, "source_id": location.source_id,
                    "relative_path": location.relative_path, "root_path": location.root_path,
                    "size": location.size, "mtime_ns": location.mtime_ns}
        from photo_search.media.raw_cr2 import FOREGROUND, scheduling_context

        def check() -> None:
            if stop is not None and stop.is_set():
                raise ApiError("MEDIA_INTERRUPTED", "dimension probe stopped")

        with scheduling_context(FOREGROUND, check):
            dimensions = read_normalized_dimensions(location.absolute_path)
        check()
        resolve_observed_location_row(observed)
        return dimensions
    except (ApiError, CatalogError):
        return None


def _dimension_location_snapshot(catalog: Any, asset_id: int) -> tuple[str | None, list[dict[str, Any]]]:
    with catalog.read_snapshot():
        asset = catalog.read_one("SELECT sha256 FROM assets WHERE asset_id=?", (asset_id,))
        rows = [dict(row) for row in list_asset_locations(catalog, asset_id)]
        return (None if asset is None else str(asset["sha256"]), rows)


async def _drain_cancelled_task(task: asyncio.Future[Any]) -> bool:
    """Never free an I/O permit before its thread has actually finished."""
    interrupted = False
    current = asyncio.current_task()
    cancel_count = current.cancelling() if current is not None else 0
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if current is not None and current.cancelling() > cancel_count:
                interrupted = True
                cancel_count = current.cancelling()
        except Exception:
            break
    try:
        task.result()
    except (asyncio.CancelledError, Exception):
        pass
    return interrupted


async def _disconnectable_dimension_probe(
    request: Request, catalog: Any, asset_id: int, expected_sha256: str,
) -> Any:
    """Bound admission before any query; retain decode slot through actual I/O."""
    global _detail_dimension_pending
    if _detail_dimension_pending >= _DETAIL_DIMENSION_MAX_PENDING:
        raise ApiError("MEDIA_BUSY", "图片信息读取较多，请稍后重试", status=503,
                       headers={"Retry-After": "1"})
    _detail_dimension_pending += 1

    async def probe() -> tuple[int, int] | None:
        try:
            before = await run_catalog_read(catalog, _dimension_location_snapshot, asset_id)
            if before[0] != expected_sha256:
                return None
            raw_lane = await _classify_raw(request, _locations_may_use_raw, before[1], asset_id)
            stop = _MediaStop(context_of(request).shutdown_requested)
            dimensions = await _bounded_media_call(
                _RAW_FOREGROUND_SLOTS if raw_lane else _FACE_CROP_DECODE_SLOTS,
                _probe_detail_dimensions, before[1], asset_id, stop, worker_stop=stop,
            )
            if dimensions is None:
                return None
            after = await run_catalog_read(catalog, _dimension_location_snapshot, asset_id)
            return dimensions if before == after else None
        except (ApiError, CatalogError):
            return None
        except sqlite3.OperationalError as error:
            code = getattr(error, "sqlite_errorcode", None)
            if code is None or (code & 0xff) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            return None

    async def wait_for_disconnect() -> None:
        while not await request.is_disconnected():
            await asyncio.sleep(0.1)

    work = asyncio.create_task(probe())
    disconnected = asyncio.create_task(wait_for_disconnect())
    try:
        await asyncio.wait((work, disconnected), return_when=asyncio.FIRST_COMPLETED)
        return work.result() if work.done() else Response(status_code=499)
    finally:
        disconnected.cancel()
        work.cancel()
        try:
            interrupted = await _drain_cancelled_task(disconnected)
            interrupted |= await _drain_cancelled_task(work)
        finally:
            _detail_dimension_pending -= 1
        if interrupted:
            raise asyncio.CancelledError


def _read_ocr_artifact(data_root: Any, metadata: dict[str, Any], expected: dict[str, Any]) -> str:
    """Read and validate one bounded OCR document outside the Catalog worker pool."""
    import json

    from photo_search.artifacts.store import ArtifactStore
    from photo_search.ocr.processor import validate_payload

    row = metadata
    payload_bytes = ArtifactStore(data_root).read(row)
    payload = json.loads(payload_bytes.decode("utf-8"))
    validate_payload(payload)
    if (
        not isinstance(payload, dict)
        or str(payload.get("processor_id")) != str(expected["processor_id"])
        or str(payload.get("input_revision")) != str(expected["input_revision"])
        or int(payload.get("region_count", -1)) != int(expected["region_count"])
        or not isinstance(payload.get("original_text"), str)
    ):
        raise ValueError("OCR document identity does not match its current pointer")
    return payload["original_text"]


def _bounded_ocr_text(text: str) -> tuple[str, bool]:
    encoded = text.encode("utf-8")
    if len(encoded) <= OCR_TEXT_MAX_BYTES:
        return text, False
    return encoded[:OCR_TEXT_MAX_BYTES].decode("utf-8", errors="ignore"), True


async def _read_ocr_artifact_bounded(
    data_root: Any, metadata: dict[str, Any], expected: dict[str, Any]
) -> str:
    async with _OCR_ARTIFACT_READ_SLOTS:
        operation = asyncio.create_task(asyncio.to_thread(
            _read_ocr_artifact, data_root, metadata, expected,
        ))
        try:
            return await asyncio.shield(operation)
        except asyncio.CancelledError:
            # A cancelled HTTP request must not release its slot while the thread still reads.
            try:
                await operation
            finally:
                raise


@router.get("/assets/{asset_id}/ocr-text", summary="Read saved OCR original text")
async def get_asset_ocr_text(request: Request, asset_id: int, full: bool = False) -> dict[str, Any]:
    service = context_of(request).service()
    snapshot = await run_catalog_read(service.catalog, _ocr_text_snapshot, int(asset_id))
    if snapshot["state"] == "none":
        return {"status": "none", "text": "", "truncated": False}
    if snapshot["state"] == "unavailable":
        return {"status": "unavailable", "text": "", "truncated": False}
    expected = snapshot["value"]
    metadata = expected["artifact"]
    from photo_search.artifacts.store import MAX_ARTIFACT_BYTES
    from photo_search.ocr import contract

    if (
        metadata["artifact_id"] != expected["artifact_id"]
        or metadata["processor_id"] != expected["processor_id"]
        or metadata["input_revision"] != expected["input_revision"]
        or metadata["artifact_type"] != "structured"
        or metadata["artifact_revision"] != contract.OCR_ARTIFACT_REVISION
        or metadata["media_type"] != contract.OCR_MEDIA_TYPE
        or metadata["lifecycle_state"] != "PUBLISHED"
        or int(metadata["byte_size"]) > MAX_ARTIFACT_BYTES
        or expected["processor_id"] not in contract.OCR_READABLE_PROCESSOR_IDS
    ):
        return {"status": "unavailable", "text": "", "truncated": False}
    try:
        original_text = await _read_ocr_artifact_bounded(service.data_root, metadata, expected)
    except (CatalogError, UnicodeDecodeError, ValueError, TypeError, KeyError, OverflowError):
        return {"status": "unavailable", "text": "", "truncated": False}
    if not original_text.strip():
        return {"status": "none", "text": "", "truncated": False}
    state = await run_catalog_read(
        service.catalog, _ocr_text_recheck, int(asset_id), expected,
    )
    if state != "available":
        return {"status": state, "text": "", "truncated": False}
    text, truncated = (original_text, False) if full else _bounded_ocr_text(original_text)
    return {"status": "available", "text": text, "truncated": truncated}


@router.get("/assets/{asset_id}/thumbnail", summary="Grid thumbnail (generated on demand)")
async def asset_thumbnail(request: Request, asset_id: int) -> Response:
    return await _media_response(request, int(asset_id), THUMBNAIL)


@router.head("/assets/{asset_id}/thumbnail", include_in_schema=False)
async def asset_thumbnail_head(request: Request, asset_id: int) -> Response:
    return await _media_response(request, int(asset_id), THUMBNAIL)


@router.get("/assets/{asset_id}/preview", summary="Detail preview (generated on demand)")
async def asset_preview(request: Request, asset_id: int) -> Response:
    return await _media_response(request, int(asset_id), PREVIEW)


@router.head("/assets/{asset_id}/preview", include_in_schema=False)
async def asset_preview_head(request: Request, asset_id: int) -> Response:
    return await _media_response(request, int(asset_id), PREVIEW)


def _live_photo_detail(catalog: Any, asset_id: int) -> dict[str, Any]:
    location = resolve_present_location(catalog, asset_id)
    pair, _, _ = _current_live_pair(catalog, asset_id, location.location_id)
    return {"location_id": location.location_id, "mime": str(pair["motion_mime"])}


def _current_live_pair(catalog: Any, asset_id: int, location_id: int) -> tuple[dict[str, Any], Any, Any]:
    from photo_search.refresh.live_photo import PARSER_VERSION

    pair = catalog.read_one(
        "SELECT p.* FROM asset_live_photo_pairs p JOIN file_locations l ON l.location_id=p.still_location_id "
        "JOIN assets a ON a.asset_id=l.asset_id JOIN source_roots s ON s.source_id=l.source_id "
        "WHERE p.still_asset_id=? AND p.still_location_id=? AND l.asset_id=? AND p.status='READY' "
        "AND p.parser_version=? AND p.still_revision=a.sha256 AND p.still_size=l.size "
        "AND p.still_mtime_ns=l.mtime_ns AND l.availability='PRESENT' AND s.status='ONLINE' "
        "AND p.motion_source_id=l.source_id",
        (asset_id, location_id, asset_id, PARSER_VERSION),
    )
    if pair is None:
        raise ApiError("LIVE_PHOTO_UNAVAILABLE", "No current motion video for this location", status=404)
    still = resolve_registered_location(catalog, asset_id, location_id)
    if pair["pair_format"] == "APPLE":
        location = resolve_source_relative_location(catalog, int(pair["motion_source_id"]), str(pair["motion_relative_path"]),
                                                    location_id=location_id, size=int(pair["motion_size"]),
                                                    mtime_ns=int(pair["motion_mtime_ns"]))
    elif pair["pair_format"] in ("GOOGLE_1", "GOOGLE_V1"):
        if (pair["motion_relative_path"] != still.relative_path or pair["motion_size"] != still.size
                or pair["motion_mtime_ns"] != still.mtime_ns):
            raise ApiError("LIVE_PHOTO_UNAVAILABLE", "Motion photo position is stale", status=404)
        location = still
    else:
        raise ApiError("LIVE_PHOTO_UNAVAILABLE", "Unsupported motion photo", status=404)
    offset, length = int(pair["motion_offset"]), int(pair["motion_length"])
    if offset < 0 or length <= 0 or offset > location.size or length > location.size - offset:
        raise ApiError("LIVE_PHOTO_UNAVAILABLE", "Motion video extent is invalid", status=404)
    return dict(pair), location, still


def _live_identity_digest(stream: Any, stop: _MediaStop) -> str:
    from photo_search.ingestion.scanner import HASH_CHUNK_BYTES

    digest = hashlib.sha256()
    while not stop.is_set():
        chunk = stream.read(HASH_CHUNK_BYTES)
        if not chunk:
            return digest.hexdigest()
        digest.update(chunk)
    raise ApiError("MEDIA_INTERRUPTED", "Live Photo validation stopped")


@router.get("/assets/{asset_id}/live-photo-video", summary="Controlled Live Photo video")
@router.head("/assets/{asset_id}/live-photo-video", include_in_schema=False)
async def asset_live_photo_video(request: Request, asset_id: int, location_id: int = Query(..., gt=0)) -> Response:
    from photo_search.photo_export import open_controlled

    stop = _MediaStop(context_of(request).shutdown_requested)
    head = request.method == "HEAD"
    condition, requested = request.headers.get("if-none-match"), request.headers.get("range")
    prepared: Response | None = None

    def prepare(reader: Any) -> None:
        nonlocal prepared
        pair, location, still = _current_live_pair(reader, asset_id, location_id)
        apple = pair["pair_format"] == "APPLE"
        if apple:
            with open_controlled(still) as image:
                if _live_identity_digest(image, stop) != pair["still_revision"]:
                    raise ApiError("LIVE_PHOTO_UNAVAILABLE", "Still photo has changed", status=404)
            if resolve_registered_location(reader, asset_id, location_id) != still:
                raise ApiError("LIVE_PHOTO_UNAVAILABLE", "Still photo has changed", status=404)
        # For embedded motion this is the still itself. Hash and serve the
        # same handle, including when the path is replaced after validation.
        stream = open_controlled(location)
        try:
            if _live_identity_digest(stream, stop) != pair["motion_revision" if apple else "still_revision"]:
                raise ApiError("LIVE_PHOTO_UNAVAILABLE", "Motion video has changed", status=404)
            if _current_live_pair(reader, asset_id, location_id) != (pair, location, still):
                raise ApiError("LIVE_PHOTO_UNAVAILABLE", "Motion photo changed during validation", status=404)
            prepared = _live_video_response(pair, stream, head, condition, requested)
        finally:
            if not isinstance(prepared, OpenedFileResponse):
                stream.close()

    try:
        await _request_media_call(request, _LIVE_IDENTITY_READ_SLOTS, check_media_source,
                                  service_of(request).catalog.db_path, prepare, worker_stop=stop)
        assert prepared is not None
        return prepared
    except BaseException as error:
        if isinstance(prepared, OpenedFileResponse):
            await prepared.close()
        if isinstance(error, (OSError, ValueError)):
            raise ApiError("LIVE_PHOTO_UNAVAILABLE", "Cannot verify motion photo", status=404) from error
        raise


def _live_video_response(pair: dict[str, Any], stream: Any, head: bool, condition: str | None,
                         requested: str | None) -> Response:
    length = int(pair["motion_length"])
    offset = int(pair["motion_offset"])
    identity = ":".join(str(pair[key]) for key in (
        "still_revision", "still_location_id", "motion_revision", "motion_size", "motion_mtime_ns",
        "motion_offset", "motion_length", "parser_version", "pair_format",
    ))
    etag = '"' + hashlib.sha256(identity.encode("utf-8")).hexdigest() + '"'
    headers = {"ETag": etag, "Accept-Ranges": "bytes", "Cache-Control": "no-store"}
    if _etag_matches(condition, etag):
        return Response(status_code=304, headers=headers)
    byte_range = parse_range(requested, size=length)
    if byte_range is None:
        start, count, status = 0, length, 200
    else:
        start, count, status = byte_range.start, byte_range.length, 206
        headers["Content-Range"] = f"bytes {byte_range.start}-{byte_range.end}/{length}"
    headers["Content-Length"] = str(count)
    headers["Content-Type"] = str(pair["motion_mime"])
    if head:
        return Response(status_code=status, headers=headers)
    stream.seek(offset + start)
    return OpenedFileResponse(stream, length=count, status_code=status, headers=headers)


def _original_snapshot(catalog: Any, asset_id: int) -> tuple[str | None, list[dict[str, Any]], bool]:
    from photo_search.catalog.video import is_video_asset

    with catalog.read_snapshot() as connection:
        asset = catalog.read_one("SELECT sha256 FROM assets WHERE asset_id=?", (asset_id,))
        if asset is None:
            return None, [], False
        rows = [dict(row) for row in list_asset_locations(catalog, asset_id)]
        return str(asset["sha256"]), rows, is_video_asset(connection, asset_id)


@router.get("/assets/{asset_id}/original", summary="Original bytes behind a controlled id")
async def asset_original(request: Request, asset_id: int) -> Response:
    """Serve the original only through the registered, still-matching position."""
    catalog = service_of(request).catalog
    before = await run_catalog_read(catalog, _original_snapshot, asset_id)
    digest, rows, video = before
    if digest is None:
        raise ApiError(
            "ASSET_NOT_FOUND",
            f"asset {int(asset_id)} does not exist",
            details={"asset_id": int(asset_id)},
        )
    head = request.method.upper() == "HEAD"
    condition = request.headers.get("if-none-match")
    range_header = request.headers.get("range")
    prepared: Response | None = None

    def prepare() -> None:
        nonlocal prepared
        location = resolve_present_location_rows(rows, asset_id)
        prepared = _original_response(location, digest, asset_id, video, head, condition, range_header)

    # Cancellation drains the worker before cleanup. Never reopen a path after the recheck.
    try:
        await _request_media_call(
            request, _ORIGINAL_IO_SLOTS, prepare,
            worker_stop=_MediaStop(context_of(request).shutdown_requested),
        )
        if before != await run_catalog_read(catalog, _original_snapshot, asset_id):
            raise ApiError("INPUT_UNSTABLE", "source location changed during original file checks")
        assert prepared is not None
        return prepared
    except BaseException:
        if isinstance(prepared, OpenedFileResponse):
            await prepared.close()
        raise


def _original_response(location: Any, digest: str, asset_id: int, video: bool, head: bool,
                       condition: str | None, range_header: str | None) -> Response:
    from photo_search.photo_export import open_controlled

    etag = original_etag(digest, location.size, location.mtime_ns)
    headers = {
        "ETag": etag,
        "Accept-Ranges": "bytes",
        "Cache-Control": ORIGINAL_CACHE_CONTROL,
        "Last-Modified": formatdate(location.mtime_ns / 1_000_000_000, usegmt=True),
        "Content-Disposition": content_disposition(
            safe_display_filename(location.relative_path, f"asset-{int(asset_id)}")
        ),
    }
    if _etag_matches(condition, etag):
        return Response(status_code=304, headers=headers)
    try:
        byte_range = parse_range(range_header, size=location.size)
    except ApiError as refusal:
        # RFC 7233 §4.4: an unsatisfiable range answers 416 with the current extent.
        if refusal.status == 416 and "Content-Range" not in refusal.headers:
            refusal.headers["Content-Range"] = f"bytes */{location.size}"
        raise
    if byte_range is None:
        start, length, status = 0, location.size, 200
    else:
        start, length, status = byte_range.start, byte_range.length, 206
        headers["Content-Range"] = f"bytes {byte_range.start}-{byte_range.end}/{location.size}"
    headers["Content-Length"] = str(int(length))
    headers["Content-Type"] = "video/mp4" if video else media_type_for(location.relative_path)
    if head:
        return Response(status_code=status, headers=headers)
    try:
        stream = open_controlled(location)
    except (ValueError, OSError) as error:
        raise ApiError("INPUT_UNSTABLE", "cannot verify the opened original") from error
    try:
        if start:
            stream.seek(start)
        return OpenedFileResponse(stream, length=length, status_code=status, headers=headers)
    except BaseException:
        stream.close()
        raise


@router.head("/assets/{asset_id}/original", include_in_schema=False)
async def asset_original_head(request: Request, asset_id: int) -> Response:
    """``HEAD`` shares the whole guarded path of ``GET`` and drops the body."""
    return await asset_original(request, asset_id)


@router.post("/assets/{asset_id}/local-action", summary="Request a Windows action on a registered original")
async def asset_local_action(
    request: Request, asset_id: int, payload: AssetLocalActionRequest
) -> dict[str, str]:
    """Open or reveal exactly one validated, registered original on the local desktop."""
    settings = context_of(request).settings
    peer = request.client.host if request.client is not None else None
    try:
        peer_is_loopback = bool(peer) and ipaddress.ip_address(str(peer).strip("[]")).is_loopback
    except ValueError:
        peer_is_loopback = False
    if not settings.loopback_only or not peer_is_loopback:
        raise ApiError(
            "LOCAL_ACTION_UNAVAILABLE",
            "local desktop actions are unavailable for this connection",
            status=403,
        )
    if not _desktop_supported():
        raise ApiError("LOCAL_ACTION_UNAVAILABLE", "local desktop actions are available only on Windows", status=409)

    service = service_of(request)
    location = resolve_registered_location(service.catalog, int(asset_id), payload.location_id)
    try:
        await asyncio.to_thread(perform_local_action, location, payload.action)
    except ApiError:
        raise
    except OSError as error:
        raise ApiError(
            "LOCAL_ACTION_FAILED",
            "Windows could not start the requested file action",
            status=409,
        ) from error
    return {"status": "accepted", "action": payload.action}


async def _photo_source(request: Request, asset_id: int, digest: str, *, classify: bool = False) -> Any:
    """Copy catalog data on its owning thread, never hold a read transaction over source I/O."""
    catalog = service_of(request).catalog
    before = _dimension_location_snapshot(catalog, asset_id)
    if before[0] != digest:
        raise ApiError("INPUT_UNSTABLE", "photo changed before source checks", status=409)

    def probe() -> Any:
        if classify:
            # The same successful guard supplies the RAW probe. Generation
            # independently rechecks the chosen input and handles a changed lane.
            location = resolve_present_location_rows(before[1], asset_id)
            return _raw_location(location.absolute_path)
        return resolve_optional_location_rows(before[1], asset_id)

    result = await _request_media_call(
        request, _MEDIA_CLASSIFY_SLOTS, probe, worker_stop=_MediaStop(context_of(request).shutdown_requested),
    )
    if before != _dimension_location_snapshot(catalog, asset_id):
        raise ApiError("INPUT_UNSTABLE", "photo changed during source checks", status=409)
    return result


async def _media_response(request: Request, asset_id: int, kind: str) -> Response:
    """Serve (generating once when needed) one derived artifact for one asset."""
    service = service_of(request)
    cache = service.media_cache()
    from photo_search.catalog.video import is_video_asset
    from photo_search.media.video_processing import POSTER_SPEC

    if is_video_asset(service.catalog.connection, asset_id):
        row = service.catalog.read_one("SELECT sha256 FROM assets WHERE asset_id=?", (asset_id,))
        if row is None:
            raise ApiError("ASSET_NOT_FOUND", "asset does not exist", details={"asset_id": asset_id})
        digest = str(row["sha256"])
        poster = cache.artifact_path(spec=POSTER_SPEC, sha256=digest)
        current = service.catalog.read_one(
            "SELECT 1 FROM asset_video_metadata WHERE asset_id=? AND input_revision=? "
            "AND processor_id=? AND poster_time_ms IS NOT NULL", (asset_id, digest, POSTER_SPEC.processor_id),
        )
        if current is None or not await _media_io(request, cache.is_published, poster):
            svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180" '
                   'viewBox="0 0 320 180"><rect width="320" height="180" fill="#30343b"/>'
                   '<path d="M135 55v70l60-35z" fill="#fff"/></svg>')
            return Response(content="" if request.method.upper() == "HEAD" else svg,
                            media_type="image/svg+xml", headers={"Cache-Control": "no-store"})
        etag = artifact_etag(POSTER_SPEC.processor_id, digest)
        headers = {"ETag": etag, "Cache-Control": ARTIFACT_CACHE_CONTROL}
        if _not_modified(request, etag):
            return Response(status_code=304, headers=headers)
        if request.method.upper() == "HEAD":
            headers["Content-Length"] = str((await _media_io(request, poster.stat)).st_size)
            return Response(content=b"", headers=headers, media_type="image/jpeg")
        payload = await _media_io(request, poster.read_bytes)
        headers["Content-Length"] = str(len(payload))
        return Response(content=payload, headers=headers, media_type="image/jpeg")
    if kind == PREVIEW:
        return await _photo_preview_response(request, asset_id)
    spec = spec_for(kind)
    sha256, state = await _media_io(request, check_media_source, service.catalog.db_path, _thumbnail_state, cache, asset_id)
    etag = artifact_etag(spec.processor_id, sha256)
    if state["state"] in (MEDIA_STATE_FAILED, MEDIA_STATE_UNSUPPORTED):
        # The recorded failure is a deterministic property of the content bytes; report it
        # instead of decoding the same input again (P1-03 failure records are reused).
        raise ApiError(
            str(state["code"]),
            str(
                (state["record"] or {}).get("message")
                or "this input cannot be decoded into a derived artifact"
            ),
            details={"asset_id": int(asset_id), "kind": kind, "state": state["state"]},
        )
    if state["state"] != MEDIA_STATE_READY:
        # Generation is only attempted when a registered position passes the same
        # controlled boundary check the original endpoint uses, so a junction swapped in
        # after the scan cannot make the media pipeline read outside its source root.
        raw_lane = await _photo_source(request, asset_id, sha256, classify=True)
        stop = _MediaStop(context_of(request).shutdown_requested)
        if raw_lane:
            await _wait_raw_publication(request, (cache.artifact_path(spec=spec, sha256=sha256),), stop)
        try:
            await _request_media_call(
                request, _RAW_FOREGROUND_SLOTS if raw_lane else _MEDIA_FOREGROUND_SLOTS,
                _generate_one_in_worker, service, asset_id, kind, stop, raw_lane, worker_stop=stop,
            )
        except ApiError as error:
            if raw_lane or error.code != "MEDIA_RAW_LANE_REQUIRED":
                raise
            await _request_media_call(
                request, _RAW_FOREGROUND_SLOTS, _generate_one_in_worker, service, asset_id, kind, stop, True,
                worker_stop=stop,
            )
        current_sha256, state = await _media_io(
            request, check_media_source, service.catalog.db_path, _thumbnail_state, cache, asset_id,
        )
        if current_sha256 != sha256:
            raise ApiError("INPUT_UNSTABLE", "photo changed during thumbnail generation", status=409)
    if state["state"] != MEDIA_STATE_READY:
        raise ApiError(
            str(state["code"] or MEDIA_NOT_READY),
            str(
                (state["record"] or {}).get("message")
                or "no usable artifact could be produced for this asset"
            ),
            details={"asset_id": int(asset_id), "kind": kind, "state": state["state"]},
        )
    path = cache.artifact_path(spec=spec, sha256=sha256)
    headers = {"ETag": etag, "Cache-Control": ARTIFACT_CACHE_CONTROL}
    # Browsing may explicitly request the managed artifact without a live source probe.
    # Absence of X-Original-Available means unverified, never PRESENT or MISSING.
    if request.query_params.get("verify_original") != "0":
        available = await _photo_source(request, asset_id, sha256) is not None
        headers["X-Original-Available"] = "true" if available else "false"
    if _not_modified(request, etag):
        return Response(status_code=304, headers=headers)
    if request.method.upper() == "HEAD":
        headers["Content-Length"] = str((await _media_io(request, path.stat)).st_size)
        return Response(status_code=200, headers=headers, media_type="image/jpeg")
    payload = await _media_io(request, path.read_bytes)
    headers["Content-Length"] = str(len(payload))
    return Response(content=payload, status_code=200, headers=headers, media_type="image/jpeg")


def _thumbnail_state(catalog: Any, cache: MediaCache, asset_id: int) -> tuple[str, dict[str, Any]]:
    from photo_search.media.status import asset_media_states

    row = catalog.read_one("SELECT sha256 FROM assets WHERE asset_id = ?", (asset_id,))
    if row is None:
        raise ApiError("ASSET_NOT_FOUND", f"asset {asset_id} does not exist", details={"asset_id": asset_id})
    digest = str(row["sha256"])
    # The async route uses the guarded source resolver if generation is needed.
    # Cache inspection need not probe the original or share its I/O lane.
    states = asset_media_states(
        catalog, cache, asset_id=asset_id, sha256=digest, kinds=(THUMBNAIL,), is_video=False, check_source=False,
    )
    return digest, states[THUMBNAIL]


def _photo_preview_work(location: Any, *, force: bool, stop: Any = None, cached_raw: Any = None,
                        pending_raw: tuple[Path, ...] = ()) -> tuple[str, str, Any]:
    """Inspect real source dimensions, and decode only when conversion is required."""
    from PIL import Image

    from photo_search.media import heif, raw_cr2
    from photo_search.media.decode import load_normalized, render_jpeg

    path = location.absolute_path
    observed = {"location_id": location.location_id, "size": location.size, "mtime_ns": location.mtime_ns}
    require_unchanged(path, observed)
    special_raw = path.suffix.lower() == ".arw" or raw_cr2.is_cr2(path)
    source_format = "RAW"
    original = False
    if not special_raw:
        heif.ensure_heif_support()
        try:
            with Image.open(path) as image:
                source_format = str(image.format or "").upper()
                width, height = image.size  # Before JPEG draft: actual file dimensions.
                original = (not force and source_format in {"JPEG", "PNG", "WEBP", "GIF", "BMP"}
                            and width * height <= DETAIL_ORIGINAL_MAX_PIXELS
                            and max(width, height) <= DETAIL_ORIGINAL_MAX_EDGE)
        except Image.DecompressionBombError as error:
            raise CatalogError("DECODE_FAILED", "image exceeds the pixel safety limit") from error
    if original:
        require_unchanged(path, observed)
        return "original", source_format, None
    def check_stop() -> None:
        if stop is not None and stop.is_set():
            raise ApiError("MEDIA_INTERRUPTED", "preview stopped during shutdown")

    from photo_search.media import raw_publication

    while True:
        if special_raw and not force:
            raw_publication.wait(pending_raw, check=check_stop)
        with raw_cr2.processing_slot(path, priority=raw_cr2.FOREGROUND, check=check_stop):
            if special_raw and not force and raw_publication.any_pending(pending_raw):
                continue
            if special_raw and not force and cached_raw is not None:
                cached = cached_raw()
                if cached is not None:
                    return "cached", cached[0], cached[1]
            decoded = load_normalized(path, long_edge=DETAIL_CONVERSION_LONG_EDGE)
            try:
                payload = render_jpeg(decoded.image, long_edge=DETAIL_CONVERSION_LONG_EDGE,
                                      quality=PREVIEW_SPEC.jpeg_quality)
            finally:
                decoded.image.close()
            break
    require_unchanged(path, observed)
    return "scaled", source_format, payload


async def _check_preview_source(request: Request, asset_id: int, digest: str, location: Any,
                                display: str, source_format: str, headers: dict[str, str]) -> Response | None:
    """Revalidate the exact decoded copy and pin the handle when returning original bytes."""
    from photo_search.photo_export import open_controlled

    catalog = service_of(request).catalog
    before = _dimension_location_snapshot(catalog, asset_id)
    if before[0] != digest:
        raise ApiError("INPUT_UNSTABLE", "photo changed during preview", status=409)
    head = request.method == "HEAD"
    condition = request.headers.get("if-none-match")
    prepared: Response | None = None

    def check() -> None:
        nonlocal prepared
        current = resolve_registered_location_rows(before[1], location.location_id)
        if current != location:
            raise ApiError("INPUT_UNSTABLE", "source location changed during preview")
        if display != "original":
            return
        headers["ETag"] = original_etag(digest, location.size, location.mtime_ns)
        if _etag_matches(condition, headers["ETag"]):
            prepared = Response(status_code=304, headers=headers)
            return
        headers["Content-Type"] = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp",
                                   "GIF": "image/gif", "BMP": "image/bmp"}[source_format]
        headers["Content-Length"] = str(location.size)
        if head:
            prepared = Response(status_code=200, headers=headers)
            return
        stream = open_controlled(current)
        try:
            prepared = OpenedFileResponse(stream, length=current.size, status_code=200, headers=headers)
        except BaseException:
            stream.close()
            raise

    try:
        await _request_media_call(request, _MEDIA_CLASSIFY_SLOTS, check,
                                  worker_stop=_MediaStop(context_of(request).shutdown_requested))
        if before != _dimension_location_snapshot(catalog, asset_id):
            raise ApiError("INPUT_UNSTABLE", "photo changed during preview checks", status=409)
        return prepared
    except BaseException:
        if isinstance(prepared, OpenedFileResponse):
            await prepared.close()
        raise


async def _photo_preview_response(request: Request, asset_id: int) -> Response:
    service = service_of(request)
    catalog, cache = service.catalog, service.media_cache()
    row = catalog.read_one("SELECT sha256 FROM assets WHERE asset_id=?", (asset_id,))
    if row is None:
        raise ApiError("ASSET_NOT_FOUND", "asset does not exist", details={"asset_id": asset_id})
    digest = str(row["sha256"])
    raw_path = cache.artifact_path(spec=RAW_PREVIEW_SPEC, sha256=digest)
    old_path = cache.artifact_path(spec=PREVIEW_SPEC, sha256=digest)
    thumb_path = cache.artifact_path(spec=spec_for(THUMBNAIL), sha256=digest)
    location = await _photo_source(request, asset_id, digest)
    raw_location = bool(location and Path(location.relative_path).suffix.lower() in {".cr2", ".arw"})
    force = request.query_params.get("converted") == "1"
    cached = None
    conversion_error = None
    if not force:
        if await _media_io(request, cache.is_published, raw_path):
            cached = raw_path
        elif raw_location and await _media_io(request, cache.is_published, old_path):
            cached = old_path
    if location is not None and cached is None:
        try:
            def published_raw_preview() -> tuple[str, Path] | None:
                for path, spec in ((raw_path, RAW_PREVIEW_SPEC), (old_path, PREVIEW_SPEC)):
                    if cache.is_published(path):
                        return spec.processor_id, path
                return None

            raw_lane = await _classify_raw(request, _raw_location, location.absolute_path)
            media_stop = _MediaStop(context_of(request).shutdown_requested)
            slot = _RAW_FOREGROUND_SLOTS if raw_lane else _FACE_CROP_DECODE_SLOTS
            if raw_lane and not force:
                await _wait_raw_publication(request, (raw_path, old_path), media_stop)
            display, source_format, payload = await _request_media_call(
                request, slot, _photo_preview_work, location, force=force, stop=media_stop,
                cached_raw=published_raw_preview, pending_raw=(raw_path, old_path),
                worker_stop=media_stop,
            )
            headers = {"Cache-Control": "no-store", "X-Original-Available": "true", "X-Photo-Display": display}
            prepared = await _check_preview_source(request, asset_id, digest, location, display, source_format, headers)
            if prepared is not None:
                return prepared
            if display == "cached":
                try:
                    payload = await _media_io(request, payload.read_bytes)
                except FileNotFoundError:
                    display, source_format, payload = await _request_media_call(
                        request, slot, _photo_preview_work, location, force=force, stop=media_stop,
                        worker_stop=media_stop,
                    )
                    headers["X-Photo-Display"] = display
                    prepared = await _check_preview_source(
                        request, asset_id, digest, location, display, source_format, headers)
                    if prepared is not None:
                        return prepared
            headers["Content-Length"] = str(len(payload))
            headers["ETag"] = artifact_etag(
                source_format if display == "cached" else "temporary-preview@1", digest
            )
            if _not_modified(request, headers["ETag"]):
                return Response(status_code=304, headers=headers)
            return Response(content=b"" if request.method.upper() == "HEAD" else payload,
                            headers=headers, media_type="image/jpeg")
        except (ApiError, CatalogError, OSError, ValueError) as error:
            if isinstance(error, ApiError) and error.code in ("MEDIA_INTERRUPTED", "INPUT_UNSTABLE"):
                raise
            conversion_error = error
    if cached is None:
        if await _media_io(request, cache.is_published, old_path):
            cached = old_path
        elif await _media_io(request, cache.is_published, thumb_path):
            cached = thumb_path
    if cached is None:
        if isinstance(conversion_error, (ApiError, CatalogError)):
            raise ApiError(conversion_error.code, "photo preview cannot be decoded", status=409) from conversion_error
        if conversion_error is not None:
            raise ApiError("DECODE_FAILED", "photo preview cannot be decoded", status=409) from conversion_error
        raise ApiError(MEDIA_NOT_READY, "no usable photo or cached preview is available", status=404)
    payload = await _media_io(request, cached.read_bytes)
    display = "thumbnail" if cached == thumb_path else "cached"
    headers = {"Cache-Control": "no-store", "X-Original-Available": "true" if location else "false",
               "X-Photo-Display": display, "Content-Length": str(len(payload))}
    spec = RAW_PREVIEW_SPEC if cached == raw_path else PREVIEW_SPEC if cached == old_path else spec_for(THUMBNAIL)
    headers["ETag"] = artifact_etag(spec.processor_id, digest)
    if _not_modified(request, headers["ETag"]):
        return Response(status_code=304, headers=headers)
    return Response(content=b"" if request.method.upper() == "HEAD" else payload,
                    headers=headers, media_type="image/jpeg")


def _generate_one(service: CatalogService, asset_id: int, kind: str) -> bool:
    """Run the frozen P1-03 single-asset pipeline; per-asset failures become 409s."""
    return _generate_one_core(service, asset_id, kind)


def _generate_one_in_worker(service: CatalogService, asset_id: int, kind: str, stop: Any = None,
                            raw_lane: bool | None = None) -> None:
    """Generate on a worker with its own read-only SQLite connection."""
    _generate_one_in_worker_core(
        service, asset_id, kind, generator=_generate_one, stop=stop, raw_lane=raw_lane
    )


def _not_modified(request: Request, etag: str) -> bool:
    return _etag_matches(request.headers.get("if-none-match"), etag)


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    candidates = [value.strip() for value in str(header).split(",")]
    return "*" in candidates or etag in candidates


# ------------------------------------------------------------------------------ places
_ACTION_BY_REQUEST = {"assign": "ASSIGN", "unassign": "UNASSIGN", "restore_auto": "RESTORE_AUTO"}

@router.get("/places", response_model=PlaceListResponse, response_model_exclude_unset=True, summary="Paged place directory")
async def list_places(
    request: Request,
    name: str | None = None,
    kind: str | None = None,
    parent: int | None = None,
    ancestor: int | None = None,
    lifecycle: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    include_parent_names: bool = False,
) -> dict[str, Any]:
    """Keyset paging bound to the place-directory revision (ADR-0005 §9)."""
    service = places_of(request)
    result = service.list_places(
        limit=clamp_place_limit(limit),
        cursor=cursor,
        name=name,
        kind=kind,
        parent_place_id=None if parent is None else int(parent),
        ancestor_place_id=None if ancestor is None else int(ancestor),
        lifecycle=lifecycle,
    )
    if include_parent_names:
        ids = sorted({int(item["parent_place_id"]) for item in result["places"] if item.get("parent_place_id") is not None})
        if ids:
            placeholders = ",".join("?" for _ in ids)
            rows = service.catalog.read_all(
                f"SELECT place_id, canonical_name FROM places WHERE place_id IN ({placeholders})", tuple(ids)
            )
            result["parent_names"] = {str(row["place_id"]): str(row["canonical_name"]) for row in rows}
        else:
            result["parent_names"] = {}
    return result


@router.get("/places/choices", summary="Source-backed choices for manual place selection")
async def list_place_choices(
    request: Request, name: str = Query(min_length=1, max_length=200)
) -> dict[str, Any]:
    service = service_of(request)
    return await _disconnectable_place_choices(request, service.catalog, service.data_root, name)


def _place_index_facts(catalog: Any) -> dict[str, Any] | None:
    with catalog.read_snapshot():
        return place_albums._index_facts(catalog)


def _place_choices_from_index(
    catalog: Any, data_root: Any, name: str, facts: dict[str, Any] | None,
    index: tuple[dict[str, Any], str | None, str | None, bool],
) -> dict[str, Any] | None:
    # Dataset identity, candidates and revision are from one authoritative snapshot.
    with catalog.read_snapshot():
        current = place_albums._index_facts(catalog)
        keys = ("dataset_id", "content_sha256", "provider", "pointer_revision")
        if ((current is None) != (facts is None)
                or (current is not None and facts is not None
                    and any(current[key] != facts[key] for key in keys))):
            return None
        values = place_choices.choices(catalog, text=name, data_root=data_root, prepared_index=index)
        return {"choices": values, "catalog_filter_revision": place_revision.read_filter_revision(catalog.connection),
                "package_revision": cn_facets.revisions(catalog)[2]}


async def read_place_index_files(facts: dict[str, Any], data_root: Any) -> tuple[dict[str, Any], str | None, str | None, bool]:
    """Call under place_index_read_lock, without holding a Catalog worker or snapshot."""
    async with _OCR_ARTIFACT_READ_SLOTS:
        future = asyncio.get_running_loop().run_in_executor(
            None, place_albums._index_from_facts, facts, data_root,
        )
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            await _drain_cancelled_task(future)
            raise


async def _disconnectable_place_choices(request: Request, catalog: Any, data_root: Any, name: str) -> Any:
    """Bound optional lookups and keep package file I/O off the Catalog workers."""
    global _place_choices_pending
    if _place_choices_pending >= _PLACE_CHOICES_MAX_PENDING:
        raise ApiError("PLACE_CHOICES_BUSY", "地点查询较多，请稍后重试", status=503,
                       headers={"Retry-After": "1"})
    _place_choices_pending += 1

    async def lookup() -> dict[str, Any]:
        for _ in range(2):
            facts = await run_catalog_read(catalog, _place_index_facts)
            if facts is None:
                index = ({}, None, None, False)
            else:
                async with context_of(request).place_index_read_lock:
                    index = await read_place_index_files(facts, data_root)
            result = await run_catalog_read(catalog, _place_choices_from_index, data_root, name, facts, index)
            if result is not None:
                return result
        raise ApiError("PLACE_DATASET_CHANGED", "地点数据已更新，请重试", status=409)

    async def wait_for_disconnect() -> None:
        while not await request.is_disconnected():
            await asyncio.sleep(0.1)

    work = asyncio.create_task(lookup())
    disconnected = asyncio.create_task(wait_for_disconnect())
    try:
        await asyncio.wait((work, disconnected), return_when=asyncio.FIRST_COMPLETED)
        return work.result() if work.done() else Response(status_code=499)
    finally:
        disconnected.cancel()
        work.cancel()
        try:
            interrupted = await _drain_cancelled_task(disconnected)
            interrupted |= await _drain_cancelled_task(work)
        finally:
            _place_choices_pending -= 1
        if interrupted:
            raise asyncio.CancelledError


@router.get("/places/search-picker", summary="Paged place identities for search")
async def search_place_picker(
    request: Request, name: str = Query(min_length=1, max_length=200),
    source: Literal["cn", "geo"] = "cn",
    kind: Literal["country", "province", "city", "district"] | None = None,
    limit: int = Query(default=30, ge=1, le=30), cursor: str | None = Query(default=None, max_length=512),
) -> dict[str, Any]:
    return await run_catalog_read(service_of(request).catalog, place_search_picker.search_page,
                                  name=name, source=source, kind=kind, limit=limit, cursor=cursor)


@router.get("/places/albums", summary="Photo albums grouped by current GPS or manual place")
async def list_place_albums(
    request: Request,
    kind: Literal["city", "province", "country", "district"] = "city",
    name: str | None = Query(default=None, max_length=200),
    include_covered: bool = False,
) -> dict[str, Any]:
    service = service_of(request)
    return await run_catalog_read(service.catalog, place_albums.albums,
                                  service.data_root, kind=kind, name=name, include_covered=include_covered)


@router.post("/places/albums/backfill", summary="Fill missing GPS and nearby-place results in one bounded batch")
async def backfill_place_albums(request: Request) -> dict[str, Any]:
    service = service_of(request)
    return place_backfill.run(service.catalog, service.data_root)


@router.get("/places/albums/{kind}/{key}/assets", summary="Paged photos in one place album")
async def list_place_album_assets(
    request: Request,
    kind: Literal["city", "province", "country", "district"],
    key: str,
    limit: int = 48,
    cursor: str | None = None,
) -> dict[str, Any]:
    service = service_of(request)
    return await run_catalog_read(
        service.catalog, place_albums.album_assets, service.data_root,
        kind=kind, key=key, limit=limit, cursor=cursor
    )


@router.get("/places/admin/capabilities", summary="Versioned Chinese administrative facet capability")
async def cn_admin_capabilities(request: Request) -> dict[str, Any]:
    service = service_of(request)
    rows = cn_facets.choices(service.catalog)
    active = service.catalog.read_one("SELECT dataset_id FROM active_geo_dataset WHERE singleton=1")
    run = service.catalog.read_one("SELECT * FROM cn_update_runs WHERE dataset_id=?", (active["dataset_id"],))
    return {"contract_version": "cn-admin-facets.v1", "available": bool(rows),
            "kinds": ["province", "city", "district"], "manual_district_assignment": bool(rows),
            "dataset_id": active["dataset_id"], "update": None if run is None else dict(run),
            "package_revision": cn_facets.revisions(service.catalog)[2],
            "records": len(rows)}


@router.post("/places/admin/update", summary="Resolve one bounded batch of existing GPS, without reading photos")
async def cn_admin_update(request: Request, restart: bool = False, dataset_id: str | None = None) -> dict[str, Any]:
    service = service_of(request)
    active = service.catalog.read_one("SELECT g.* FROM geo_datasets g JOIN active_geo_dataset a ON a.dataset_id=g.dataset_id WHERE a.singleton=1")
    if active is None:
        raise ApiError("PLACE_DATASET_MISSING", "no active place package", status=409)
    content = await asyncio.to_thread(geo_resolver.load_content_snapshot, dict(active), data_root=service.data_root)
    if dataset_id is not None and dataset_id != content.dataset_id:
        raise ApiError(CATALOG_FILTER_REVISION_STALE, "the Chinese place package changed", status=409)
    return await run_catalog_projection(
        service.catalog, cn_facets.update_auto, content, limit=100, restart=restart
    )


@router.get("/places/coverage", response_model=PlaceCoverageResponse, summary="Place coverage")
async def place_coverage(request: Request) -> dict[str, Any]:
    return places_of(request).coverage()


@router.get(
    "/places/datasets",
    response_model=PlaceDatasetStateResponse,
    summary="Offline name-dataset state, the active package and any defect",
)
async def place_datasets(request: Request) -> dict[str, Any]:
    """The read-only dataset projection of the catalog (ADR-0005 §8/§9).

    With no imported package it stays ``unavailable`` and never invents an ACTIVE one; a
    package that is present but missing/faulty is reported as ``missing``/``invalid``.
    """
    service = service_of(request)
    snapshot = place_datasets_module.status_snapshot(service.catalog.connection)
    result = await asyncio.to_thread(place_datasets_module.render_status_snapshot, snapshot, data_root=service.data_root)
    if place_datasets_module.status_snapshot(service.catalog.connection) != snapshot:
        raise ApiError(CATALOG_FILTER_REVISION_STALE, "the place package changed; reload", status=409)
    return result


@router.post(
    "/places",
    response_model=PlaceRecord,
    status_code=201,
    summary="Create a manual city, attraction or custom place",
)
async def create_place(request: Request, payload: PlaceCreateRequest) -> dict[str, Any]:
    if payload.kind == "country":
        raise place_fail(
            "VALIDATION_ERROR",
            "a country place comes from a validated name dataset, not from a manual create",
            field="kind",
        )
    context_of(request).service()  # Preserve request-side initialization and recovery.
    return await context_of(request).run_foreground_write(
        "place_create",
        kind=payload.kind,
        canonical_name=payload.canonical_name,
        parent_place_id=payload.parent_place_id,
        aliases=[alias.model_dump() for alias in payload.aliases],
    )


@router.get("/places/{place_id}", response_model=PlaceRecord, summary="Read one exact place")
async def get_exact_place(request: Request, place_id: int) -> dict[str, Any]:
    return places_of(request).get_place(place_id)


@router.patch(
    "/places/{place_id}",
    response_model=PlaceRecord,
    summary="Rename a place or edit its alias set (never re-parents)",
)
async def patch_place(
    request: Request, place_id: int, payload: PlacePatchRequest
) -> dict[str, Any]:
    if "parent_place_id" in payload.model_fields_set:
        raise place_fail(
            "VALIDATION_ERROR",
            "re-parenting a place is reserved for a later task and is refused here",
            field="parent_place_id",
        )
    context_of(request).service()
    return await context_of(request).run_foreground_write(
        "place_patch",
        place_id=int(place_id),
        expected_revision=int(payload.expected_revision),
        canonical_name=payload.canonical_name,
        aliases=None if payload.aliases is None else [alias.model_dump() for alias in payload.aliases],
    )


@router.get(
    "/assets/{asset_id}/geo",
    response_model=GeoFactResponse,
    summary="The exact GPS fact of one asset (session-protected detail endpoint)",
)
async def asset_geo(request: Request, asset_id: int) -> dict[str, Any]:
    fact = places_of(request).asset_geo(int(asset_id))
    if fact is None:
        raise place_fail(
            "PLACE_NOT_FOUND",
            "no current GPS fact exists for this asset",
            asset_ids=[int(asset_id)],
        )
    return fact


@router.get(
    "/assets/{asset_id}/place",
    response_model=AssetPlaceResponse,
    summary="Effective place, lock, exclusions and revision facts for one asset",
)
async def asset_place(request: Request, asset_id: int) -> dict[str, Any]:
    return places_of(request).asset_place(int(asset_id))


@router.put(
    "/assets/{asset_id}/place-assignment",
    response_model=PlaceOperationResponse,
    summary="Assign, unassign or restore automatic place handling for one asset",
)
async def put_place_assignment(
    request: Request, asset_id: int, payload: PlaceAssignmentRequest
) -> dict[str, Any]:
    context_of(request).service()
    return await context_of(request).run_foreground_write(
        "place_assignment",
        asset_id=int(asset_id),
        action=_ACTION_BY_REQUEST[payload.action],
        target_place_id=payload.target_place_id,
        target_place_ref=payload.target_place_ref,
        request_id=payload.request_id,
        expected_revision=int(payload.expected_revision),
        origin=payload.origin,
        suggestion_token=payload.suggestion_token,
    )


@router.post(
    "/place-assignments/batch",
    response_model=PlaceOperationResponse,
    summary="Apply one atomic place operation to 1..500 assets",
)
async def post_place_batch(request: Request, payload: PlaceBatchRequest) -> dict[str, Any]:
    context_of(request).service()
    items = [
        {
            "asset_id": int(item.asset_id),
            "action": _ACTION_BY_REQUEST[item.action],
            "target_place_id": item.target_place_id,
            "target_place_ref": item.target_place_ref,
            "expected_revision": int(item.expected_revision),
        }
        for item in payload.items
    ]
    return await context_of(request).run_foreground_write(
        "place_batch", items=items, request_id=payload.request_id,
    )






# ------------------------------------------------------------------------------ search

def _search_page_locations(catalog: Any, result: dict[str, Any]) -> dict[str, Any]:
    """Attach bounded database-backed card facts to an already-qualified search page."""
    from photo_search.api.queries import search_card_metadata

    hits = result.get("hits")
    if not hits:
        return result
    expected_revision = result.get("catalog_filter_revision")
    if expected_revision is None:
        raise ApiError(CATALOG_FILTER_REVISION_STALE, "搜索范围无法校验，请重新搜索", status=409)
    ids = [int(hit["asset_id"]) for hit in hits]
    with catalog.read_snapshot() as connection:
        if place_revision.read_filter_revision(connection) != int(expected_revision):
            raise ApiError(CATALOG_FILTER_REVISION_STALE, "图库已变化，请重新搜索", status=409)
        metadata = search_card_metadata(catalog, ids)
        page_hits = [{**hit, **metadata[int(hit["asset_id"])]} for hit in hits]
    return {**result, "hits": page_hits}


def _search_page_capture_times(catalog: Any, result: dict[str, Any]) -> dict[str, Any]:
    hits = result.get("hits") or []
    with catalog.read_snapshot() as conn:
        if place_revision.read_filter_revision(conn) != int(result["catalog_filter_revision"]):
            raise ApiError(CATALOG_FILTER_REVISION_STALE, "图库已变化，请重新搜索", status=409)
        rules = taken_time_read.rules_version(conn)
        pending = not taken_time_read.rules_version_matches(conn)
    return {**result, "taken_time_rules_version": rules,
            "hits": [{**hit, "semantic_rank": hit["rank"], "time_pending": pending}
                     for hit in hits]}

@router.get(
    "/persons",
    response_model=PersonListResponse,
    summary="Paged active canonical persons with their effective counts",
)
async def list_persons(
    request: Request,
    kind: Literal["all", "named", "unnamed"] = "all",
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    """The person list of the P3-06 page.

    Only *active canonical* persons are listed, so a merged id is never shown twice: the row
    it used to be resolves to the person the list already carries. The counts are the
    effective members of ADR-0006 §5 (no ``MANUAL_UNASSIGNED`` face, no actively denied
    one), the ordering is the stable ``person_id``, and the page never materialises the
    library in memory.
    """
    return person_page(
        service_of(request).catalog,
        limit=clamp_person_limit(limit),
        cursor=cursor,
        kind=kind,
    )


@router.get(
    "/faces",
    response_model=FaceListResponse,
    summary="Paged faces: one person's effective members, or the manual-unassigned queue",
)
async def list_faces(
    request: Request,
    person_id: int | None = None,
    assignment_state: Literal["manual_unassigned"] | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Two mutually exclusive views, exactly as the page uses them.

    ``person_id=<id>`` resolves to the canonical person and lists that person's current
    effective member faces; ``assignment_state=manual_unassigned`` lists the faces a human
    deliberately took out of every automatic assignment. Asking for both (or neither) is a
    caller-shape error, and a face is identified by ``face_id`` alone: no geometry, embedding,
    score or local path leaves the catalog through this projection.
    """
    return face_page(
        service_of(request).catalog,
        limit=clamp_person_limit(limit),
        cursor=cursor,
        person_id=None if person_id is None else int(person_id),
        assignment_state=None if assignment_state is None else str(assignment_state),
    )








@router.get(
    "/face-mappings",
    response_model=MappingListResponse,
    summary="Paged face-redetection review groups (open or all)",
)
async def list_face_mappings(
    request: Request,
    state: str = "open",
    limit: str | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    """The review list of ADR-0010 §8.1.

    ``state=open`` shows the groups a human still has to decide; ``state=all`` adds the
    decided ones. The limit is *validated* (1..200, default 50) rather than clamped, the
    cursor is the independent ``fm1`` space, and every field is an id, a state, a revision, a
    count or a controlled crop URL - never a box, a landmark, a similarity or a path.

    Both parameters are typed as plain strings on purpose: ADR-0010 §8.2 freezes the refusal
    body of this surface, and the transport validator would answer first with its generic
    ``{"errors": [...]}`` shape. The read layer therefore parses ``limit`` and checks ``state``
    itself, so every 422 of this path is the frozen ``VALIDATION_ERROR`` closure.
    """
    return persons_of(request).mapping_page(limit=limit, cursor=cursor, state=str(state))


@router.get(
    "/face-mappings/{old_face_id}",
    response_model=MappingGroup,
    summary="One face-redetection review group and its live candidates",
)
async def get_face_mapping(request: Request, old_face_id: str) -> dict[str, Any]:
    return persons_of(request).mapping_group(str(old_face_id))


@router.get(
    "/assets/{asset_id}/face-review",
    response_model=AssetFaceReviewResponse,
    summary="Bounded OPEN face reviews of one photo",
)
async def asset_face_review(
    request: Request, asset_id: int, limit: str | None = None, cursor: str | None = None
) -> dict[str, Any]:
    if asset_id < 1:
        raise ApiError("VALIDATION_ERROR", "asset_id must be positive", status=422)
    return persons_of(request).asset_mapping_page(asset_id, limit=limit, cursor=cursor)


@router.post(
    "/face-mappings/decisions",
    response_model=MappingOperationResponse,
    summary="Confirm or reject 1..200 review groups atomically, or nothing at all",
)
async def post_face_mapping_decisions(
    request: Request, payload: Any = Body(default=None)
) -> dict[str, Any]:
    """The one mapping write of ADR-0010 §5.2.

    The body is validated by the mapping module - not by the transport - so every refusal
    answers in the frozen per-code ``details`` closure (``VALIDATION_ERROR.reason``,
    ``FACE_MAPPING_STALE`` revision pair, ...) instead of a transport-shaped error list.
    """
    body = payload if isinstance(payload, Mapping) else {}
    return await context_of(request).run_person_write(
        "decide_face_mappings",
        payload=payload,
        contract_version=body.get("contract_version"),
        request_id=body.get("request_id"),
        asset_id=body.get("asset_id"),
        decisions=body.get("decisions"),
    )


@router.get("/persons/browse", summary="Find people by name for personal browsing")
async def browse_persons(
    request: Request,
    kind: str = "all",
    q: str = "",
    sort: Literal["person_id", "photos_desc", "photos_recent_desc"] = "person_id",
    visibility: Literal["all", "visible", "hidden"] = "all",
    ignore_state: Literal["TEMPORARY", "EXCLUDED"] | None = None,
    quality_view: Literal["all", "clean"] = "all",
    collection_state: Literal["all", "none"] = "all",
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    return await run_catalog_read(
        service_of(request).catalog, person_albums.people_page,
        kind=kind,
        q=q,
        sort=sort,
        limit=clamp_person_limit(limit),
        cursor=cursor,
        visibility=visibility,
        ignore_state=ignore_state,
        quality_view=quality_view,
        collection_state=collection_state,
    )


@router.get("/persons/collections", summary="List personal person collections")
async def list_person_collections(
    request: Request, limit: int = 40, cursor: str | None = None
) -> dict[str, Any]:
    return await run_catalog_read(
        service_of(request).catalog, person_collections.list_collections, limit=limit, cursor=cursor
    )


@router.post("/persons/collections", summary="Create a personal person collection")
async def create_person_collection(
    request: Request, payload: PersonCollectionNameRequest
) -> dict[str, Any]:
    return await context_of(request).run_foreground_write("person_collection_create", name=payload.name)


@router.get("/persons/collections/{collection_id}/{instance_token}", summary="Read a person collection instance")
async def get_person_collection(
    request: Request, collection_id: int, instance_token: str
) -> dict[str, Any]:
    return await run_catalog_read(
        service_of(request).catalog, person_collections.collection_detail, collection_id, instance_token=instance_token
    )


@router.patch("/persons/collections/{collection_id}/{instance_token}", summary="Rename a person collection")
async def patch_person_collection(
    request: Request, collection_id: int, instance_token: str, payload: PersonCollectionNameRequest
) -> dict[str, Any]:
    return await context_of(request).run_foreground_write(
        "person_collection_rename", collection_id=collection_id, name=payload.name, instance_token=instance_token
    )


@router.delete("/persons/collections/{collection_id}/{instance_token}", summary="Delete a person collection instance")
async def remove_person_collection(
    request: Request, collection_id: int, instance_token: str
) -> dict[str, Any]:
    return await context_of(request).run_foreground_write(
        "person_collection_delete", collection_id=collection_id, instance_token=instance_token
    )


@router.post("/persons/collections/{collection_id}/{instance_token}/members", summary="Add or remove collection members")
async def edit_person_collection_members(
    request: Request, collection_id: int, instance_token: str, payload: PersonCollectionMembersRequest
) -> dict[str, Any]:
    return await context_of(request).run_foreground_write(
        "person_collection_members",
        collection_id=collection_id,
        instance_token=instance_token,
        action=payload.action,
        person_ids=payload.person_ids,
        hide_after_add=payload.hide_after_add,
    )


@router.get("/persons/collections/{collection_id}/{instance_token}/faces", summary="Page saved faces in a collection")
async def person_collection_faces(
    request: Request, collection_id: int, instance_token: str, limit: int = 40, cursor: str | None = None
) -> dict[str, Any]:
    return await run_catalog_read(
        service_of(request).catalog, person_collections.face_members_page,
        collection_id, instance_token=instance_token, limit=limit, cursor=cursor
    )


@router.post("/persons/collections/{collection_id}/{instance_token}/faces", summary="Add or remove saved face members")
async def edit_person_collection_faces(
    request: Request, collection_id: int, instance_token: str, payload: PersonCollectionFaceMembersRequest
) -> dict[str, Any]:
    return await context_of(request).run_foreground_write(
        "person_collection_faces", collection_id=collection_id, instance_token=instance_token,
        action=payload.action, face_ids=payload.face_ids, expected_revision=payload.expected_revision,
        hide_after_add=payload.hide_after_add,
    )


@router.get("/persons/collections/{collection_id}/{instance_token}/people", summary="Page the people in a collection")
async def person_collection_people(
    request: Request, collection_id: int, instance_token: str, limit: int = 40, cursor: str | None = None
) -> dict[str, Any]:
    return await run_catalog_read(
        service_of(request).catalog, person_collections.people_page, collection_id, instance_token=instance_token, limit=limit, cursor=cursor
    )


@router.get("/persons/collections/{collection_id}/{instance_token}/photos", summary="Page collection photos")
async def person_collection_photos(
    request: Request, collection_id: int, instance_token: str, limit: int = 60,
    cursor: str | None = Query(default=None, max_length=2048),
    before_cursor: str | None = Query(default=None, max_length=2048),
    anchor: str | None = Query(default=None, max_length=2048),
    before_anchor: str | None = Query(default=None, max_length=2048), include_locations: bool = False,
    order: Literal["capture_desc", "effective_desc"] = "capture_desc",
) -> dict[str, Any]:
    service = service_of(request)
    return await run_catalog_read(
        service.catalog, person_collections.photo_page, service.media_cache(), collection_id,
        instance_token=instance_token, limit=limit, cursor=cursor, include_locations=include_locations,
        before_cursor=before_cursor, anchor=anchor, before_anchor=before_anchor, order=order,
    )


@router.post(
    "/persons/visibility",
    response_model=PersonVisibilityResponse,
    summary="Hide or restore selected people in album lists",
)
async def post_person_visibility(
    request: Request, payload: PersonVisibilityRequest
) -> dict[str, Any]:
    return await context_of(request).run_person_write(
        "set_visibility",
        person_ids=payload.person_ids, hidden=bool(payload.hidden), ignore_state=payload.ignore_state
    )


@router.get(
    "/persons/{person_id}/photos",
    summary="All effective photos of one person, without a semantic model",
)
async def person_photos(
    request: Request, person_id: int, limit: int | None = None,
    cursor: str | None = Query(default=None, max_length=2048),
    before_cursor: str | None = Query(default=None, max_length=2048),
    anchor: str | None = Query(default=None, max_length=2048),
    before_anchor: str | None = Query(default=None, max_length=2048), include_locations: bool = False,
    order: Literal["capture_desc", "effective_desc"] = "capture_desc",
    seek_date: str | None = Query(default=None, min_length=10, max_length=10), navigation_range: bool = False,
    position_summary: bool = False, position_metadata: bool = False,
    seek_position: int | None = Query(default=None, ge=0), position_revision: str | None = None,
    position_read_version: str | None = None,
) -> dict[str, Any]:
    service = service_of(request)
    read = _memory_disconnectable_read if position_summary or seek_position is not None else run_catalog_read
    target = request if position_summary or seek_position is not None else service.catalog
    return await read(
        target, person_albums.photo_page,
        service.media_cache(),
        person_id=person_id,
        limit=clamp_person_limit(limit),
        cursor=cursor,
        before_cursor=before_cursor, anchor=anchor, before_anchor=before_anchor,
        include_locations=include_locations, order=order, seek_date=seek_date, navigation_range=navigation_range,
        position_summary=position_summary, position_metadata=position_metadata, seek_position=seek_position,
        position_revision=position_revision, position_read_version=position_read_version,
        **({"map_memory_busy": False} if position_summary or seek_position is not None else {}),
    )


@router.put("/persons/{person_id}/cover", summary="Choose an effective member face as album cover")
async def put_person_cover(
    request: Request, person_id: int, payload: PersonCoverRequest
) -> dict[str, Any]:
    return await context_of(request).run_foreground_write(
        "person_cover",
        person_id=person_id,
        face_id=payload.face_id,
        expected_revision=payload.expected_revision,
    )


def _inbox_snapshot(catalog: Any, query: Any, **kwargs: Any) -> Any:
    """Keep the cursor revision, membership and projection in one read snapshot."""
    catalog.connection.execute("BEGIN")
    try:
        return query(catalog, **kwargs)
    finally:
        catalog.connection.rollback()


async def _inbox_disconnectable_read(request: Request, query: Any, **kwargs: Any) -> Any:
    async def wait_for_disconnect() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass

    work = asyncio.create_task(run_catalog_read(
        service_of(request).catalog, _inbox_snapshot, query, **kwargs
    ))
    disconnected = asyncio.create_task(wait_for_disconnect())
    try:
        await asyncio.wait((work, disconnected), return_when=asyncio.FIRST_COMPLETED)
        if work.done():
            return work.result()
        disconnected.result()
        return Response(status_code=499)
    finally:
        disconnected.cancel()
        work.cancel()
        await asyncio.gather(disconnected, work, return_exceptions=True)


@router.get("/faces/inbox", summary="Detected faces still needing personal organization")
async def face_inbox(
    request: Request,
    limit: int | None = None,
    cursor: str | None = None,
    kind: Literal["all", "suggested", "quality", "manual", "pending"] = "all",
    quality_view: Literal["all", "clean"] = "all",
    before_cursor: str | None = None, anchor: str | None = None,
) -> dict[str, Any]:
    return await _inbox_disconnectable_read(
        request, person_albums.inbox_page, limit=clamp_person_limit(limit), cursor=cursor, kind=kind, quality_view=quality_view, before_cursor=before_cursor, anchor=anchor
    )


@router.get("/faces/inbox/hidden", summary="Read a page of explicitly hidden inbox faces")
async def face_inbox_hidden(
    request: Request, limit: int | None = None, cursor: str | None = None,
    ignore_state: Literal["TEMPORARY", "EXCLUDED"] | None = None,
    before_cursor: str | None = None, anchor: str | None = None,
) -> dict[str, Any]:
    return await _inbox_disconnectable_read(
        request, person_albums.inbox_hidden_page, limit=clamp_person_limit(limit), cursor=cursor, ignore_state=ignore_state, before_cursor=before_cursor, anchor=anchor
    )


@router.get("/faces/inbox/hidden/groups", summary="Read grouped ignored inbox faces")
async def face_inbox_hidden_groups(
    request: Request, limit: int | None = None, cursor: str | None = None,
    ignore_state: Literal["TEMPORARY", "EXCLUDED"] | None = None,
    before_cursor: str | None = None, anchor: str | None = None,
) -> dict[str, Any]:
    return await _inbox_disconnectable_read(
        request, person_albums.inbox_hidden_group_page, limit=min(clamp_person_limit(limit), 30), cursor=cursor,
        ignore_state=ignore_state,
        before_cursor=before_cursor, anchor=anchor,
    )


@router.get(
    "/faces/inbox/hidden/groups/{group_key}",
    summary="Read one ignored-face candidate group's faces",
)
async def face_inbox_hidden_group_faces(
    request: Request, group_key: str, limit: int | None = None, cursor: str | None = None,
    ignore_state: Literal["TEMPORARY", "EXCLUDED"] | None = None,
    before_cursor: str | None = None, anchor: str | None = None,
) -> dict[str, Any]:
    return await _inbox_disconnectable_read(
        request, person_albums.inbox_hidden_group_faces,
        group_key=group_key,
        limit=min(clamp_person_limit(limit), 30),
        cursor=cursor,
        ignore_state=ignore_state,
        before_cursor=before_cursor, anchor=anchor,
    )


@router.get("/faces/inbox/hidden/groups/{group_key}/selection", summary="Read bounded ignored group selection")
async def face_inbox_hidden_group_selection(
    request: Request, group_key: str, ignore_state: Literal["TEMPORARY", "EXCLUDED"] | None = None,
) -> dict[str, Any]:
    return await _inbox_disconnectable_read(
        request, person_albums.inbox_group_selection, group_key=group_key,
        hidden=True, ignore_state=ignore_state,
    )


@router.post(
    "/faces/inbox/visibility",
    response_model=FaceInboxVisibilityResponse,
    summary="Hide or restore selected detected faces in the personal inbox",
)
async def post_face_inbox_visibility(
    request: Request, payload: FaceInboxVisibilityRequest
) -> dict[str, Any]:
    return await context_of(request).run_foreground_write(
        "inbox_visibility", face_ids=payload.face_ids, hidden=bool(payload.hidden),
        ignore_state=payload.ignore_state,
    )


@router.get("/faces/inbox/groups", summary="Read globally ordered candidate groups and single faces")
async def face_inbox_groups(
    request: Request,
    limit: int | None = None,
    cursor: str | None = None,
    kind: Literal["all", "suggested", "quality", "manual", "pending"] = "all",
    quality_view: Literal["all", "clean"] = "all",
    before_cursor: str | None = None, anchor: str | None = None,
) -> dict[str, Any]:
    return await _inbox_disconnectable_read(
        request, person_albums.inbox_group_page, limit=min(clamp_person_limit(limit), 30), cursor=cursor, kind=kind, quality_view=quality_view,
        before_cursor=before_cursor, anchor=anchor,
    )


@router.get("/faces/inbox/groups/{group_key}", summary="Read one candidate group's pending faces")
async def face_inbox_group_faces(
    request: Request,
    group_key: str,
    limit: int | None = None,
    cursor: str | None = None,
    kind: Literal["all", "suggested", "quality", "manual", "pending"] = "all",
    quality_view: Literal["all", "clean"] = "all",
    before_cursor: str | None = None, anchor: str | None = None,
) -> dict[str, Any]:
    return await _inbox_disconnectable_read(
        request, person_albums.inbox_group_faces,
        group_key=group_key,
        limit=min(clamp_person_limit(limit), 30),
        cursor=cursor,
        kind=kind,
        quality_view=quality_view,
        before_cursor=before_cursor, anchor=anchor,
    )


@router.get("/faces/inbox/groups/{group_key}/selection", summary="Read bounded inbox group selection")
async def face_inbox_group_selection(
    request: Request, group_key: str,
    kind: Literal["all", "suggested", "quality", "manual", "pending"] = "all",
    quality_view: Literal["all", "clean"] = "all",
) -> dict[str, Any]:
    return await _inbox_disconnectable_read(
        request, person_albums.inbox_group_selection, group_key=group_key,
        kind=kind, quality_view=quality_view,
    )


@router.get("/faces/inbox/summary", summary="Safe counts of face organization reasons")
async def face_inbox_summary(
    request: Request, quality_view: Literal["all", "clean"] = "all"
) -> dict[str, Any]:
    return await _inbox_disconnectable_read(request, person_albums.inbox_summary, quality_view=quality_view)


@router.post("/faces/rematch", summary="Reconsider one batch of unassigned stored faces")
async def face_rematch(request: Request, payload: FaceRematchRequest) -> dict[str, Any]:
    from photo_search.face.service import rematch_unassigned

    result = rematch_unassigned(
        service_of(request).catalog,
        limit=payload.limit,
        after_asset_id=payload.after_asset_id,
        publication_limit=400,
        include_index_state=False,
    )
    # Internal association decisions contain similarity; only counts cross the API.
    return {
        key: result[key]
        for key in (
            "selected_assets",
            "processed",
            "merged",
            "new_groups",
            "suggested",
            "deferred",
            "has_more",
            "next_after_asset_id",
            "recovery_pending",
        )
    }


@router.post("/faces/source-detail-batches", summary="Queue one durable source-detail face batch")
async def post_source_detail_batch(
    request: Request, payload: FaceDetailBatchRequest | None = Body(default=None)
) -> dict[str, Any]:
    from photo_search.face import source_detail_batches

    catalog = service_of(request).catalog
    result = source_detail_batches.create_batch(
        catalog, source_id=None if payload is None else payload.source_id
    )
    if result["batch_id"] and result["state"] in ("QUEUED", "RUNNING"):
        context_of(request).face_detail_runner().submit_batch(str(result["batch_id"]))
    return result


@router.get("/faces/source-detail-batches/active", summary="Current durable source-detail batch")
async def get_active_source_detail_batch(request: Request, source_id: int | None = None) -> dict[str, Any]:
    from photo_search.face import source_detail_batches

    return source_detail_batches.status(service_of(request).catalog, source_id=source_id)


@router.get("/faces/source-detail-preview", summary="Count eligible photos without reading originals")
async def get_source_detail_preview(request: Request, source_id: int | None = None) -> dict[str, Any]:
    from photo_search.face import source_detail_batches

    return source_detail_batches.preview(service_of(request).catalog, source_id=source_id)


@router.get("/faces/source-detail-batches/{batch_id}", summary="Durable source-detail batch progress")
async def get_source_detail_batch(request: Request, batch_id: str) -> dict[str, Any]:
    from photo_search.face import source_detail_batches

    return source_detail_batches.status(service_of(request).catalog, str(batch_id))


@router.post("/faces/source-detail-batches/{batch_id}/pause", summary="Pause after the current photo")
async def pause_source_detail_batch(request: Request, batch_id: str) -> dict[str, Any]:
    from photo_search.face import source_detail_batches

    return source_detail_batches.pause(service_of(request).catalog, str(batch_id))


@router.post("/faces/source-detail-batches/{batch_id}/resume", summary="Resume a paused face batch")
async def resume_source_detail_batch(request: Request, batch_id: str) -> dict[str, Any]:
    from photo_search.face import source_detail_batches

    result = source_detail_batches.resume(service_of(request).catalog, str(batch_id))
    context_of(request).face_detail_runner().submit_batch(str(batch_id))
    return result


@router.post("/faces/source-detail-batches/{batch_id}/retry", summary="Retry failed photos in a face batch")
async def retry_source_detail_batch(request: Request, batch_id: str) -> dict[str, Any]:
    from photo_search.face import source_detail_batches

    result = source_detail_batches.resume(
        service_of(request).catalog, str(batch_id), retry_failed=True
    )
    context_of(request).face_detail_runner().submit_batch(str(batch_id))
    return result


@router.get("/assets/{asset_id}/faces", summary="Safe cropped faces of one photo")
async def photo_faces(request: Request, asset_id: int) -> dict[str, Any]:
    return await _disconnectable_catalog_read(request, person_albums.asset_faces, asset_id)


async def _disconnectable_catalog_read(request: Request, query: Any, *args: Any) -> Any:
    async def wait_for_disconnect() -> None:
        while not await request.is_disconnected():
            await asyncio.sleep(0.1)

    work = asyncio.create_task(run_catalog_read(
        service_of(request).catalog, query, *args,
    ))
    disconnected = asyncio.create_task(wait_for_disconnect())
    try:
        await asyncio.wait((work, disconnected), return_when=asyncio.FIRST_COMPLETED)
        return work.result() if work.done() else Response(status_code=499)
    finally:
        disconnected.cancel()
        work.cancel()
        await asyncio.gather(disconnected, work, return_exceptions=True)


@router.post("/assets/{asset_id}/face-detail", summary="Queue on-demand source-detail face recognition")
async def post_face_detail(request: Request, asset_id: int) -> dict[str, Any]:
    from photo_search.face.service import enqueue_source_detail

    context = context_of(request)
    result = enqueue_source_detail(service_of(request).catalog, asset_id=int(asset_id))
    if not result["already_available"] and result["state"] in (
        "QUEUED",
        "RETRY_WAIT",
        "RUNNING",
    ):
        context.face_detail_runner().submit(int(asset_id))
    return result


@router.put(
    "/persons/{person_id}/label",
    response_model=PersonOperationResponse,
    summary="Rename without implicitly merging another person",
)
async def put_person_label(
    request: Request, person_id: int, payload: PersonNameRequest
) -> dict[str, Any]:
    return await context_of(request).run_person_write(
        "rename",
        person_id=person_id,
        name=payload.name,
        request_id=payload.request_id,
        expected_revision=int(payload.expected_revision),
        merge_by_name=False,
    )


@router.get(
    "/persons/{person_id}",
    response_model=PersonRecord,
    summary="The canonical person behind one id, with alias and member counts",
)
async def get_person(request: Request, person_id: int) -> dict[str, Any]:
    """An id that was merged away is answered with its canonical person, not a redirect."""
    return persons_of(request).get_person(int(person_id))


@router.put(
    "/persons/{person_id}/name",
    response_model=PersonOperationResponse,
    summary="Save a display name; a name another active person owns merges into it",
)
async def put_person_name(
    request: Request, person_id: int, payload: PersonNameRequest
) -> dict[str, Any]:
    """The single naming entry point: rename, same-name merge, never a second person."""
    return await context_of(request).run_person_write(
        "rename",
        person_id=int(person_id),
        name=payload.name,
        request_id=payload.request_id,
        expected_revision=int(payload.expected_revision),
    )


@router.post(
    "/persons/merge",
    response_model=PersonOperationResponse,
    summary="Merge 1..500 selected persons into one target, atomically",
)
async def post_person_merge(
    request: Request, payload: PersonMergeRequest
) -> dict[str, Any]:
    return await context_of(request).run_person_write(
        "merge",
        target_person_id=int(payload.target_person_id),
        target_expected_revision=int(payload.target_expected_revision),
        sources=[
            {
                "person_id": int(source.person_id),
                "expected_revision": int(source.expected_revision),
            }
            for source in payload.sources
        ],
        request_id=payload.request_id,
    )


@router.post(
    "/persons/{source_person_id}/split",
    response_model=PersonSplitOperationResponse,
    summary="Split selected faces of one person into a new unnamed person, atomically",
)
async def post_person_split(
    request: Request, source_person_id: int, payload: PersonSplitRequest
) -> dict[str, Any]:
    """The only split entry point of ADR-0008: 1..500 explicit ``face_id``s, or nothing.

    The request never widens to the other faces of a photo, and a rejected split leaves the
    catalog byte-identical: the server validates every selected face, every revision and the
    remaining members before it writes the operation row or creates the new person.
    """
    return await context_of(request).run_person_write(
        "split",
        source_person_id=int(source_person_id),
        contract_version=payload.contract_version,
        source_expected_revision=int(payload.source_expected_revision),
        faces=[
            {
                "face_id": selection.face_id,
                "expected_control_revision": int(selection.expected_control_revision),
                "expected_assignment_revision": int(selection.expected_assignment_revision),
            }
            for selection in payload.faces
        ],
        request_id=payload.request_id,
    )




# ------------------------------------------------------------------------ face control
@router.get(
    "/faces/{face_id}/assignment",
    response_model=FaceControlState,
    summary="The mode, logical revision, effective person and denials of one face",
)
async def get_face_assignment(request: Request, face_id: str) -> dict[str, Any]:
    return persons_of(request).face_assignment(str(face_id))


@router.put(
    "/faces/{face_id}/assignment",
    response_model=FaceOperationResponse,
    summary="Assign, unassign or restore one face without touching its photo's other faces",
)
async def put_face_assignment(
    request: Request, face_id: str, payload: FaceCorrectionRequest
) -> dict[str, Any]:
    return await context_of(request).run_person_write(
        "set_face_assignment",
        face_id=str(face_id),
        contract_version=payload.contract_version,
        action=payload.action,
        target_person_id=payload.target_person_id,
        expected_revision=int(payload.expected_revision),
        request_id=payload.request_id,
    )


@router.post(
    "/faces/{face_id}/create-person",
    response_model=CreatePersonFromFaceResponse,
    summary="Create one unnamed person from one explicitly selected inbox face",
)
async def post_create_person_from_face(
    request: Request, face_id: str, payload: CreatePersonFromFaceRequest
) -> dict[str, Any]:
    return await context_of(request).run_person_write(
        "create_person_from_face",
        face_id=str(face_id),
        contract_version=payload.contract_version,
        request_id=payload.request_id,
        expected_control_revision=int(payload.expected_control_revision),
    )


@router.post(
    "/face-assignments/batch",
    response_model=FaceOperationResponse,
    summary="Apply 1..500 explicit face corrections atomically, or nothing at all",
)
async def post_face_assignment_batch(
    request: Request, payload: FaceCorrectionBatchRequest
) -> dict[str, Any]:
    return await context_of(request).run_person_write(
        "edit_face_assignments",
        items=[
            {
                "face_id": item.face_id,
                "action": item.action,
                "target_person_id": item.target_person_id,
                "expected_revision": int(item.expected_revision),
            }
            for item in payload.items
        ],
        contract_version=payload.contract_version,
        request_id=payload.request_id,
    )


@router.post("/persons/{person_id}/regroup", response_model=FaceRegroupResponse,
             summary="Remove and safely regroup only explicitly selected faces")
async def post_face_regroup(request: Request, person_id: int, payload: FaceRegroupRequest) -> dict[str, Any]:
    return await context_of(request).run_person_write(
        "regroup_faces",
        source_person_id=person_id, **payload.model_dump(),
    )


@router.get(
    "/faces/{face_id}/thumbnail",
    summary="Bounded face-avatar crop, rendered from the safe preview of its photo",
)
async def face_thumbnail(request: Request, face_id: str) -> Response:
    """Serve the avatar of one face, cropped server-side from the published preview.

    The client names a ``face_id`` and nothing else: it cannot supply a path, a box or a
    size. The authoritative box comes from ``faces``, the pixels from the frozen P1-03
    preview (generated on demand through the same controlled boundary the asset endpoints
    use), and the result is published into the rebuildable face-crop cache. A missing face is
    a structured 404, an offline source or an undecodable input keeps its own stable code,
    and the photo's other faces are never involved.
    """
    return await _face_crop_response(request, str(face_id))


@router.head("/faces/{face_id}/thumbnail", include_in_schema=False)
async def face_thumbnail_head(request: Request, face_id: str) -> Response:
    return await _face_crop_response(request, str(face_id))


async def _face_crop_response(request: Request, face_id: str) -> Response:
    service = service_of(request)
    catalog = service.catalog
    cache = service.media_cache()
    row = catalog.read_one(
        "SELECT face_id, asset_id, bbox_json, artifact_id, input_revision, spec_revision "
        "FROM faces WHERE face_id = ?",
        (str(face_id),),
    )
    if row is None:
        raise ApiError(
            FACE_NOT_FOUND,
            f"face {str(face_id)} does not exist",
            details={"face_id": str(face_id)},
        )
    # A stored box that is not a finite four-number rectangle is a catalog defect, not a
    # request error; it is reported as a state conflict instead of being guessed at.
    box = parse_bbox(row["bbox_json"])
    asset_id = int(row["asset_id"])
    asset = catalog.read_one(
        "SELECT sha256 FROM assets WHERE asset_id = ?", (asset_id,)
    )
    if asset is None:
        raise ApiError(
            FACE_NOT_FOUND,
            "the face refers to an asset that no longer exists",
            details={"face_id": str(face_id)},
        )
    sha256 = str(asset["sha256"])
    key = crop_key(face_id=str(row["face_id"]), box=box, sha256=sha256)
    path = cache.face_crop_path(key=key)
    etag = f'"{FACE_CROP_PROCESSOR_ID}:{key}"'
    headers = {"ETag": etag, "Cache-Control": ARTIFACT_CACHE_CONTROL}
    from photo_search.catalog.video import is_video_asset
    from photo_search.media.video_processing import POSTER_SPEC

    video = is_video_asset(catalog.connection, asset_id)
    source_size = None
    preview = None
    if video:
        poster_fact = catalog.read_one(
            "SELECT poster_time_ms FROM asset_video_metadata WHERE asset_id=? AND input_revision=? "
            "AND processor_id=? AND probe_status='READY' AND poster_time_ms IS NOT NULL",
            (asset_id, sha256, POSTER_SPEC.processor_id),
        )
        preview = cache.artifact_path(spec=POSTER_SPEC, sha256=sha256)
        if (poster_fact is None or not await _media_io(request, cache.is_published, preview)) and not await _media_io(
            request, cache.is_published, path,
        ):
            raise ApiError("SOURCE_FILE_MISSING", "视频封面尚未就绪", status=404)
        artifact = catalog.read_one("SELECT * FROM artifacts WHERE artifact_id = ?", (str(row["artifact_id"]),))
        face_poster_time = None if poster_fact is None else int(poster_fact["poster_time_ms"])
        if artifact is not None and str(artifact["artifact_revision"]).startswith(
                ("face-document.video-poster-1.v1:", "face-document.video-poster-1.v2:")):
            try:
                face_poster_time = int(str(artifact["artifact_revision"]).rsplit(":", 1)[1])
            except ValueError as error:
                raise ApiError("FACE_STATE_CONFLICT", "视频人脸帧身份不可验证", status=409) from error
        source_size = await _media_io(
            request, recorded_face_frame, catalog.data_root, dict(row),
            None if artifact is None else dict(artifact), box=box, sha256=sha256,
            poster_time_ms=face_poster_time,
        )
        if source_size is None:
            raise ApiError("FACE_STATE_CONFLICT", "视频人脸坐标不可验证", status=409)
    if not await _media_io(request, cache.is_published, path):
        if video and (poster_fact is None or face_poster_time != int(poster_fact["poster_time_ms"])):
            raise ApiError("FACE_STATE_CONFLICT", "旧视频头像缓存不可用", status=409)
        if not video:
            preview = cache.artifact_path(spec=PREVIEW_SPEC, sha256=sha256)
            raw_preview = cache.artifact_path(spec=RAW_PREVIEW_SPEC, sha256=sha256)
            if await _media_io(request, cache.is_published, raw_preview):
                preview = raw_preview
            artifact = catalog.read_one("SELECT * FROM artifacts WHERE artifact_id = ?", (str(row["artifact_id"]),))
            source_size = await _media_io(
                request, recorded_face_frame, catalog.data_root, dict(row),
                None if artifact is None else dict(artifact), box=box, sha256=sha256,
            )
            location = None
            if not await _media_io(request, cache.is_published, preview) or source_size is None:
                location = await _media_source_check(request, resolve_present_location, asset_id)
            media_stop = _MediaStop(context_of(request).shutdown_requested)
            raw_lane = (await _classify_raw(request, _raw_location, location.absolute_path)) if location else False
            slot = _RAW_FOREGROUND_SLOTS if raw_lane else _FACE_CROP_DECODE_SLOTS
            if source_size is None:
                source_size = await _request_media_call(
                    request, slot, _probe_face_original, location.absolute_path, media_stop, worker_stop=media_stop,
                )
            if not await _media_io(request, cache.is_published, preview):
                payload = await _request_media_call(
                    request, slot, _crop_from_original, location, box=box, source_size=source_size,
                    stop=media_stop, worker_stop=media_stop,
                )
                current = await _media_source_check(request, resolve_registered_location, asset_id, location.location_id)
                if current != location:
                    raise ApiError("INPUT_UNSTABLE", "source location changed during face crop")
            else:
                payload = await _request_media_call(
                    request, slot, render_crop, preview, box=box, source_size=source_size, worker_stop=media_stop,
                )
        elif artifact is not None and str(artifact["artifact_revision"]).startswith("face-document.video-poster-1.v2:"):
            async with _FACE_CROP_DECODE_SLOTS:
                operation = asyncio.create_task(asyncio.to_thread(
                    _crop_from_video_hd, catalog.data_root, asset_id, sha256,
                    face_poster_time, box, source_size,
                ))
                try:
                    payload = await asyncio.shield(operation)
                except asyncio.CancelledError:
                    try:
                        await operation
                    finally:
                        raise
        else:
            payload = await _request_media_call(
                request, _FACE_CROP_DECODE_SLOTS, render_crop, preview, box=box, source_size=source_size,
                worker_stop=_MediaStop(context_of(request).shutdown_requested),
            )
        await _media_io(request, cache.publish, path, payload)
    if _not_modified(request, etag):
        return Response(status_code=304, headers=headers)
    if request.method.upper() == "HEAD":
        headers["Content-Length"] = str((await _media_io(request, path.stat)).st_size)
        return Response(status_code=200, headers=headers, media_type="image/jpeg")
    payload = await _media_io(request, path.read_bytes)
    headers["Content-Length"] = str(len(payload))
    return Response(content=payload, status_code=200, headers=headers, media_type="image/jpeg")


def _probe_face_original(path: Path, stop: Any) -> Any:
    from photo_search.media.raw_cr2 import FOREGROUND, scheduling_context

    def check() -> None:
        if stop.is_set():
            raise ApiError("MEDIA_INTERRUPTED", "face geometry probe stopped")

    with scheduling_context(FOREGROUND, check):
        result = probe_original_frame(path)
    check()
    return result


def _crop_from_original(location: Any, *, box: Any, source_size: tuple[int, int], stop: Any = None) -> bytes:
    """Render the frozen 1600px working image in memory and publish only its crop."""
    from photo_search.media.decode import load_normalized, render_jpeg

    observed = {"location_id": location.location_id, "size": location.size, "mtime_ns": location.mtime_ns}
    require_unchanged(location.absolute_path, observed)
    from photo_search.media.raw_cr2 import FOREGROUND, processing_slot

    def check() -> None:
        if stop is not None and stop.is_set():
            raise ApiError("MEDIA_INTERRUPTED", "face crop stopped")

    with processing_slot(location.absolute_path, priority=FOREGROUND, check=check):
        decoded = load_normalized(location.absolute_path, long_edge=PREVIEW_SPEC.long_edge)
        try:
            preview = render_jpeg(decoded.image, long_edge=PREVIEW_SPEC.long_edge, quality=PREVIEW_SPEC.jpeg_quality)
        finally:
            decoded.image.close()
    require_unchanged(location.absolute_path, observed)
    return render_crop(io.BytesIO(preview), box=box, source_size=source_size)


def _crop_from_video_hd(data_root: Any, asset_id: int, sha256: str, poster_time_ms: int,
                        box: Any, source_size: tuple[int, int]) -> bytes:
    from PIL import Image

    from photo_search.catalog.db import Catalog
    from photo_search.media.video_processing import read_face_frame

    with Catalog.open(data_root=data_root) as catalog:
        encoded, _ = read_face_frame(catalog, asset_id, sha256, poster_time_ms, cancelled=lambda: False)
    with Image.open(io.BytesIO(encoded)) as image:
        if image.size != source_size:
            raise CatalogError("FACE_STATE_CONFLICT", "video face frame dimensions changed")
    return render_crop(io.BytesIO(encoded), box=box, source_size=source_size)


def _ensure_preview(service: CatalogService, asset_id: int, sha256: str) -> Path:
    """Publish (once) the frozen P1-03 preview of one asset, or refuse with its own code.

    The state machine is the one ``GET /assets/{id}/preview`` already implements: a recorded
    deterministic failure is reported from its record instead of re-decoding the same bytes,
    and generation only starts after a registered position passed the controlled boundary.
    """
    catalog = service.catalog
    cache = service.media_cache()
    state = media_state(catalog, cache, int(asset_id), PREVIEW)
    if state["state"] in (MEDIA_STATE_FAILED, MEDIA_STATE_UNSUPPORTED):
        raise ApiError(
            str(state["code"]),
            str(
                (state["record"] or {}).get("message")
                or "this input cannot be decoded into a derived artifact"
            ),
            details={"asset_id": int(asset_id), "kind": PREVIEW, "state": state["state"]},
        )
    if state["state"] != MEDIA_STATE_READY:
        resolve_present_location(catalog, int(asset_id))
        _generate_one(service, int(asset_id), PREVIEW)
        state = media_state(catalog, cache, int(asset_id), PREVIEW)
    if state["state"] != MEDIA_STATE_READY:
        raise ApiError(
            str(state["code"] or MEDIA_NOT_READY),
            str(
                (state["record"] or {}).get("message")
                or "no usable preview could be produced for this asset"
            ),
            details={"asset_id": int(asset_id), "kind": PREVIEW, "state": state["state"]},
        )
    return cache.artifact_path(spec=PREVIEW_SPEC, sha256=str(sha256))


# ------------------------------------------------------------------------------ search
@router.post(
    "/search",
    response_model=SearchResultModel,
    # ADR-0011 §8.1: the ``taken_time`` honesty block is conditional (a capture-conditioned
    # query only), so unset keys are not serialised. Every other field is always returned by
    # the service, so this changes nothing else in the frozen envelope.
    response_model_exclude_unset=True,
    summary="One page of a fused search bound to a session, profile and catalog revision",
)
async def post_search(request: Request, payload: SearchRequestModel,
                      include_locations: bool = False) -> dict[str, Any]:
    """Run or continue one search.

    The first request runs the retrieval once and answers page one together with its
    ``search_session_id`` and ``next_cursor``; a continuation repeats the same body plus
    those two fields and receives the next slice of the very same frozen ranking. An
    expired session, a foreign cursor, a switched profile or a moved catalog revision is
    reported with its own stable code instead of a silently different ordering.
    """
    context = context_of(request)
    envelope = SearchRequest.from_envelope(payload.model_dump())
    catalog = context.service().catalog
    result = await _disconnectable_search(request, _search_request_worker, envelope, context=context)
    if isinstance(result, Response):
        return result
    return await run_catalog_read(catalog, _search_page_locations, result) if include_locations else result


def _search_request_worker(catalog: Any, envelope: SearchRequest, *, context: ApiContext) -> dict[str, Any]:
    intent = (
        context.search_model_intent()
        if envelope.retrieval_mode != "text" and envelope.cursor is None and envelope.text is not None
        else nullcontext()
    )
    with intent:
        return search_request(
            catalog, envelope, sessions=context.search_sessions,
            encoder=None if envelope.retrieval_mode == "text" else context.query_encoder(),
            reranker=None if envelope.retrieval_mode == "text" else context.reranker(),
        )


@router.get("/search/sessions/{session_id}/time")
async def search_session_time_page(
    request: Request,
    session_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=2048),
    before_cursor: str | None = Query(default=None, max_length=2048),
    anchor: str | None = Query(default=None, max_length=2048),
    before_anchor: str | None = Query(default=None, max_length=2048),
    include_locations: bool = False, windowed: bool = False,
    basis: Literal["capture", "effective"] = "capture",
    seek_date: str | None = Query(default=None, min_length=10, max_length=10),
    navigation_range: bool = False,
    position_summary: bool = False, position_metadata: bool = False,
    seek_position: int | None = Query(default=None, ge=0),
    position_revision: str | None = Query(default=None, max_length=128),
) -> dict[str, Any]:
    """Page by trusted capture time within one frozen, bounded semantic candidate set."""
    context = context_of(request)
    service = context.service()
    read = _memory_disconnectable_read if position_summary or seek_position is not None else run_catalog_read
    target = request if position_summary or seek_position is not None else service.catalog
    return await read(
        target, _search_session_time_validated_worker, session_id,
        context=context, limit=limit, cursor=cursor,
        include_locations=include_locations, time_boundary=(before_cursor, anchor, before_anchor),
        time_windowed=windowed, time_basis=basis, seek_date=seek_date, navigation_range=navigation_range,
        position_summary=position_summary, position_metadata=position_metadata,
        seek_position=seek_position, position_revision=position_revision,
        **({"map_memory_busy": False} if position_summary or seek_position is not None else {}),
    )


def _validate_asset_session_query(catalog: Any, session_id: str, context: ApiContext) -> bool:
    session = context.search_sessions.get(session_id)
    asset_query_id = None if session is None else session.extra.get("asset_query_id")
    if asset_query_id is None:
        return False
    top_k, page_size = session.extra.get("asset_query_top_k"), session.extra.get("asset_query_page_size")
    if not isinstance(top_k, int) or not isinstance(page_size, int):
        raise ApiError(INVALID_CURSOR, "查询照片的旧会话需要重新搜索", status=409)
    _search_by_asset_worker(catalog, {"request_id": "window-validation", "asset_id": asset_query_id,
        "top_k": top_k, "page_size": page_size, "search_session_id": session_id},
        context=context, validate_only=True)
    return True


def _search_session_time_validated_worker(catalog: Any, session_id: str, *, context: ApiContext,
                                          **parameters: Any) -> dict[str, Any]:
    validated = _validate_asset_session_query(catalog, session_id, context)
    return _search_session_time_worker(catalog, session_id, sessions=context.search_sessions,
        data_root=context.service().data_root, cache_owner=context.service().catalog,
        asset_query_validated=validated, **parameters)


@router.get("/search/sessions/{session_id}/rank-window")
async def search_session_rank_window(
    request: Request, session_id: str, limit: int = Query(default=50, ge=1, le=50),
    cursor: str | None = Query(default=None, max_length=512),
    before_cursor: str | None = Query(default=None, max_length=512),
    anchor: str | None = Query(default=None, max_length=512),
    before_anchor: str | None = Query(default=None, max_length=512),
    include_locations: bool = False,
) -> dict[str, Any]:
    context = context_of(request)
    return await run_catalog_read(context.service().catalog, _search_session_rank_worker, session_id,
        context=context, limit=limit, include_locations=include_locations,
        rank_window=(cursor, before_cursor, anchor, before_anchor))


def _search_session_rank_worker(
    catalog: Any, session_id: str, *, context: ApiContext, limit: int, include_locations: bool,
    rank_window: tuple[str | None, str | None, str | None, str | None],
) -> dict[str, Any]:
    validated = _validate_asset_session_query(catalog, session_id, context)
    return _search_session_time_worker(catalog, session_id, sessions=context.search_sessions,
        data_root=context.service().data_root, cache_owner=context.service().catalog, limit=limit, cursor=None,
        include_locations=include_locations, rank_window=rank_window, asset_query_validated=validated)


def _search_session_time_worker(
    catalog: Any, session_id: str, *, sessions: Any, data_root: Path, limit: int,
    cache_owner: Any,
    cursor: str | None, include_locations: bool = False,
    rank_window: tuple[str | None, str | None, str | None, str | None] | None = None,
    time_boundary: tuple[str | None, str | None, str | None] = (None, None, None),
    time_windowed: bool = False, asset_query_validated: bool = False, time_basis: str = "capture",
    seek_date: str | None = None, navigation_range: bool = False,
    position_summary: bool = False, position_metadata: bool = False,
    seek_position: int | None = None, position_revision: str | None = None,
) -> dict[str, Any]:
    session = sessions.get(session_id)
    if session is None:
        raise CatalogError(
            SEARCH_SESSION_EXPIRED,
            "the search session is unknown or expired; run the query again",
            details={"reason": "SESSION_NOT_LIVE"},
        )
    favorites_revision = session.extra.get("favorites_revision")
    if favorites_revision is not None:
        from photo_search.favorites import _revision

        current_revision = _revision(catalog.connection)
        if int(favorites_revision) != current_revision:
            raise ApiError(
                "FAVORITES_REVISION_STALE", "收藏已变化，请重新搜索", status=409,
                details={"reason": "FAVORITES_REVISION_CHANGED",
                         "favorites_revision": int(favorites_revision),
                         "current_favorites_revision": current_revision},
            )
    image_candidate = bool((session.channels.get("vector") or {}).get("engaged"))
    if not session.entries or (session.extra.get("asset_query_id") is not None and not asset_query_validated) or (
        session.query is None and rank_window is None and not image_candidate
    ):
        raise CatalogError(
            INVALID_CURSOR,
            "capture-time browsing is available only for a semantic candidate snapshot",
            details={"reason": "SEMANTIC_CANDIDATE_SNAPSHOT_REQUIRED"},
        )
    requested_profile_id = session.extra.get("requested_profile_id", session.profile_id)
    binding_request = SearchRequest(
        request_id="semantic-time-browse",
        profile_id=requested_profile_id,
        space_id=session.space_id,
        image_generation_id=session.image_generation_id,
        dimension=session.dimension,
    )
    retrieval_mode = session.extra.get("retrieval_mode", "combined")
    current_profile = None if retrieval_mode == "text" else _resolve_profile(catalog, binding_request)
    current_binding = None if retrieval_mode == "text" else resolve_request_binding(catalog, binding_request)
    current_session_binding = (
        None if current_profile is None else current_profile.profile_id,
        None if current_binding is None else current_binding.generation_id,
        None if current_binding is None else current_binding.space_id,
        None if current_binding is None else int(current_binding.dimension),
    )
    if session.binding != current_session_binding:
        raise CatalogError(
            PROFILE_GENERATION_MISMATCH,
            "this page belongs to a different search profile or index generation",
            details={"reason": "SESSION_BINDING_CHANGED", "search_session_id": session.session_id},
        )
    search_scope = session.extra.get("search_scope")
    if not isinstance(search_scope, SearchScope):
        raise CatalogError(
            INVALID_CURSOR,
            "the semantic candidate session has no authoritative scope binding",
            details={"reason": "SESSION_SCOPE_UNAVAILABLE"},
        )
    album_scope_revision = tuple(session.extra.get("album_scope_revision", ()))
    revision_offset = 0
    if search_scope.album_membership_sql is not None:
        if len(album_scope_revision) < 5:
            raise CatalogError(
                INVALID_CURSOR,
                "the selected place session has no complete revision binding",
                details={"reason": "SESSION_SCOPE_REVISION_UNAVAILABLE"},
            )
        from photo_search.places.timeline import selected_members_sql

        _, _, place_revisions = selected_members_sql(
            catalog, data_root,
            kind=str(album_scope_revision[3]), key=str(album_scope_revision[4]),
        )
        current_place_revision = (
            place_revisions["catalog_filter_revision"],
            place_revisions["suggestion_revision"],
            place_revisions["package_revision"],
            str(album_scope_revision[3]),
            str(album_scope_revision[4]),
        )
        if current_place_revision != album_scope_revision[:5]:
            raise CatalogError(
                CATALOG_FILTER_REVISION_STALE,
                "the selected place changed after this search started",
                details={"reason": "PLACE_ALBUM_REVISION_CHANGED"},
            )
        revision_offset = 5
    if search_scope.collection_id is not None:
        try:
            marker = album_scope_revision.index("person_collection", revision_offset)
            expected_collection = album_scope_revision[marker + 1 : marker + 4]
        except (ValueError, IndexError) as exc:
            raise CatalogError(
                INVALID_CURSOR,
                "the selected collection session has no complete revision binding",
                details={"reason": "SESSION_SCOPE_REVISION_UNAVAILABLE"},
            ) from exc
        current_collection = catalog.read_one(
            "SELECT instance_token,revision FROM person_collections WHERE collection_id=?",
            (int(search_scope.collection_id),),
        )
        if (
            current_collection is None
            or int(expected_collection[0]) != int(search_scope.collection_id)
            or str(current_collection["instance_token"]) != str(expected_collection[1])
            or int(current_collection["revision"]) != int(expected_collection[2])
        ):
            raise CatalogError(
                CATALOG_FILTER_REVISION_STALE,
                "the selected collection changed after this search started",
                details={"reason": "COLLECTION_REVISION_CHANGED"},
            )
    try:
        photo_marker = album_scope_revision.index("photo_collection")
        expected_photo_collection = album_scope_revision[photo_marker + 1 : photo_marker + 4]
    except ValueError:
        expected_photo_collection = ()
    if expected_photo_collection:
        current_photo_collection = catalog.read_one(
            "SELECT instance_token,revision FROM photo_collections WHERE collection_id=?",
            (int(expected_photo_collection[0]),),
        )
        if (len(expected_photo_collection) != 3 or current_photo_collection is None
                or str(current_photo_collection["instance_token"]) != str(expected_photo_collection[1])
                or int(current_photo_collection["revision"]) != int(expected_photo_collection[2])):
            raise ApiError("PHOTO_COLLECTION_REVISION_STALE", "照片合集已变化，请重新搜索", status=409,
                           details={"reason": "PHOTO_COLLECTION_REVISION_CHANGED"})
    tag_filter = session.extra.get("tag_filter")
    if tag_filter is not None:
        from photo_search.tags.browse import cache_for
        from photo_search.tags.search import resolve as resolve_tags

        tag_cache = cache_for(cache_owner)
        tag_before = tag_cache.before_snapshot()
    with catalog.read_snapshot() as conn:
        if tag_filter is not None:
            resolve_tags(conn, tag_filter, cache=tag_cache, before=tag_before)
        if favorites_revision is not None:
            from photo_search.favorites import _revision

            snapshot_favorites_revision = _revision(conn)
            if int(favorites_revision) != snapshot_favorites_revision:
                raise ApiError(
                    "FAVORITES_REVISION_STALE", "收藏已变化，请重新搜索", status=409,
                    details={"reason": "FAVORITES_REVISION_CHANGED",
                             "favorites_revision": int(favorites_revision),
                             "current_favorites_revision": snapshot_favorites_revision},
                )
        revision_row = conn.execute(
            "SELECT revision FROM catalog_filter_revision WHERE revision_id=1"
        ).fetchone()
        revision = int(revision_row[0]) if revision_row else 0
        time_rules_version = taken_time_read.rules_version(conn)
        from photo_search.taken_time import effective_catalog

        effective_ready = time_basis == "effective" and effective_catalog.is_ready(conn)
        if revision != int(session.catalog_filter_revision):
            raise CatalogError(
                CATALOG_FILTER_REVISION_STALE,
                "the search candidate snapshot is stale; run the query again",
                details={"reason": "CATALOG_FILTER_REVISION_CHANGED"},
            )
        if search_scope.place_state == "suggested" and int(place_revision.read_suggestion_revision(conn)) != int(session.suggestion_revision):
            raise ApiError("PLACE_SUGGESTION_REVISION_STALE", "地点建议已变化，请重新搜索", status=409)
        if rank_window is not None:
            from photo_search.search.service import _render_page
            supplied = [value for value in rank_window if value is not None]
            if len(supplied) > 1:
                raise ApiError(INVALID_CURSOR, "不能同时使用多个游标", status=409)
            offset = 0
            if supplied:
                token_session, offset = sessions.decode_cursor(supplied[0])
                if token_session != session.session_id or offset < 0 or offset >= len(session.entries):
                    raise ApiError(INVALID_CURSOR, "搜索游标已失效", status=409)
            forward, backward, first_anchor, last_anchor = rank_window
            reverse = backward is not None or last_anchor is not None
            if reverse:
                end = offset + (1 if last_anchor is not None else 0)
                start = max(0, end - int(limit))
                size = end - start
            else:
                start = offset + (1 if forward is not None else 0)
                size = min(int(limit), len(session.entries) - start)
            if size < 1:
                return {"search_session_id": session.session_id, "assets": [], "has_more": False,
                        "next_cursor": None, "start_cursor": None, "end_cursor": None,
                        "catalog_filter_revision": revision}
            hits, _, _, _ = _render_page(catalog, search_scope, session, sessions=sessions,
                                         page_size=size, offset=start)
            assets = [hit.to_envelope() for hit in hits]
            if len(assets) != size:
                raise ApiError(CATALOG_FILTER_REVISION_STALE, "搜索结果范围已变化，请重新搜索", status=409)
            if include_locations:
                from photo_search.api.queries import search_card_metadata
                metadata = search_card_metadata(catalog, [int(item["asset_id"]) for item in assets])
                assets = [{**item, **metadata[int(item["asset_id"])]} for item in assets]
            end = start + size
            def encode(index: int) -> str:
                return sessions.encode_cursor(session.session_id, index)
            return {"search_session_id": session.session_id, "assets": assets,
                    "start_cursor": encode(start), "end_cursor": encode(end - 1),
                    "next_cursor": encode(end - 1) if end < len(session.entries) else None,
                    "legacy_next_cursor": encode(end) if end < len(session.entries) else None,
                    "has_more": end < len(session.entries), "catalog_filter_revision": revision,
                    "total_candidates": len(session.entries), "candidates_truncated": bool(session.candidates_truncated)}
        previous_cursor, first_anchor, last_anchor = time_boundary
        supplied = [value for value in (cursor, previous_cursor, first_anchor, last_anchor) if value is not None]
        if len(supplied) > 1 or (supplied and not supplied[0]):
            raise ApiError(INVALID_CURSOR, "不能同时使用多个游标", status=409)
        if (seek_date is not None or navigation_range) and (not time_windowed or supplied or (seek_date is not None and navigation_range)):
            raise ApiError("VALIDATION_ERROR", "日期导航需要时间窗口且不能与游标同时使用", status=422)
        if seek_position is not None and (not time_windowed or supplied or seek_date is not None or navigation_range or not position_revision):
            raise ApiError("VALIDATION_ERROR", "位置导航需要时间窗口及有效的范围版本", status=422)
        token_offset = 0
        if supplied:
            try:
                raw = base64.urlsafe_b64decode(supplied[0] + "=" * (-len(supplied[0]) % 4))
                token = json.loads(raw.decode("utf-8"))
                if (token.get("v") != 1 or token.get("s") != session.session_id or token.get("q") != session.query_hash
                        or int(token.get("r")) != revision or token.get("tr") != time_rules_version
                        or token.get("b", "capture") != time_basis
                        or (time_basis == "effective" and (token.get("er") != effective_ready or
                            token.get("vr") != effective_catalog.VIDEO_RULES_VERSION or
                            token.get("vm") != effective_catalog.video_migration_complete(conn)))):
                    raise ValueError("cursor binding mismatch")
                if isinstance(token.get("o"), bool) or not isinstance(token.get("o"), int):
                    raise ValueError("invalid cursor offset")
                token_offset = token["o"]
                if token_offset < 0 or token_offset >= len(session.entries):
                    raise ValueError("cursor offset out of range")
                if (previous_cursor is not None or first_anchor is not None or last_anchor is not None) and token.get("boundary") is not True:
                    raise ValueError("boundary cursor required")
                if cursor is not None and token.get("boundary") is True:
                    token_offset += 1
            except Exception as exc:
                raise CatalogError(INVALID_CURSOR, "the time-order cursor is invalid or belongs to another search snapshot",
                                   details={"field": "cursor"}) from exc
        ids = [entry.asset_id for entry in session.entries]
        where, scope_parameters = scope_condition(conn, search_scope)
        placeholders = ",".join("?" for _ in ids)
        navigation = seek_date is not None or navigation_range or position_summary or position_metadata or seek_position is not None
        navigation_binding = (revision, time_rules_version, time_basis, effective_ready,
                              effective_catalog.VIDEO_RULES_VERSION, effective_catalog.video_migration_complete(conn))
        position_token = hashlib.sha256(json.dumps([session.session_id, session.query_hash, navigation_binding],
            separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        position_supported = time_windowed and time_basis == "effective" and effective_ready and navigation_binding[-1]
        if seek_position is not None and (not position_supported or position_revision != position_token):
            raise ApiError(CATALOG_FILTER_REVISION_STALE, "搜索范围已变化，请重新搜索", status=409)
        cached = session.extra.get("_date_navigation_order") if navigation else None
        if not isinstance(cached, tuple) or cached[0] != navigation_binding:
            cached = None
        if not effective_ready and not cached:
            taken_time_read.install_video_time_validator(conn)
        metadata = ({} if effective_ready or cached else {
            int(row[0]): (str(row[1]), None if row[2] is None else int(row[2]))
            for row in conn.execute(
                "SELECT m.asset_id,m.time_source,m.taken_at_sort FROM asset_media_time_facts m "
                "JOIN assets a ON a.asset_id=m.asset_id LEFT JOIN asset_video_metadata v ON v.asset_id=m.asset_id "
                "WHERE ((m.time_source='VIDEO_CONTAINER' AND "
                "timeline_video_time_valid(v.capture_time_raw,v.capture_time_sort,v.timezone_offset)) OR "
                f"(m.time_source!='VIDEO_CONTAINER' AND NOT {effective_catalog.video_asset_sql('a')})) "
                f"AND m.asset_id IN ({placeholders})",
                ids,
            ).fetchall()
        })
        trusted = taken_time_read.rules_version_matches(conn)
        ranked = ([(index + 1, session.entries[index]) for index in cached[1]] if cached
                  else list(enumerate(session.entries, start=1)))
        effective_times: dict[int, Any] = {}
        if effective_ready and not cached:
            effective_times = {}
            for start in range(0, len(ids), effective_catalog.MAX_BATCH_SIZE):
                effective_times.update(effective_catalog.published_views(conn, ids[start:start + effective_catalog.MAX_BATCH_SIZE]))
            ranked.sort(key=lambda pair: (
                0 if effective_times.get(pair[1].asset_id, {}).get("sort_key") is not None else 1,
                -int(effective_times[pair[1].asset_id]["sort_key"]) if effective_times.get(pair[1].asset_id, {}).get("sort_key") is not None else 0,
                -int(pair[1].asset_id),
            ))
        elif not effective_ready and not cached:
            ranked.sort(
            key=lambda pair: (
                0
                if trusted
                and metadata.get(pair[1].asset_id, ("", None))[0]
                in {"EXIF_ORIGINAL", "EXIF_DIGITIZED", "VIDEO_CONTAINER"}
                and metadata.get(pair[1].asset_id, ("", None))[1] is not None
                else 1,
                -int(metadata[pair[1].asset_id][1])
                if trusted
                and pair[1].asset_id in metadata
                and metadata[pair[1].asset_id][0] in {"EXIF_ORIGINAL", "EXIF_DIGITIZED", "VIDEO_CONTAINER"}
                and metadata[pair[1].asset_id][1] is not None
                else 0,
                -int(pair[1].asset_id),
            )
            )
        if navigation:
            if cached:
                navigation_keys = cached[2]
            else:
                def nav_key(entry: Any) -> int | None:
                    if effective_ready:
                        return effective_times.get(entry.asset_id, {}).get("sort_key")
                    source, key = metadata.get(entry.asset_id, ("", None))
                    return key if trusted and source in {"EXIF_ORIGINAL", "EXIF_DIGITIZED", "VIDEO_CONTAINER"} else None
                navigation_keys = tuple(nav_key(entry) for _, entry in ranked)
                session.extra["_date_navigation_order"] = (navigation_binding,
                    tuple(rank - 1 for rank, _entry in ranked), navigation_keys)
            from photo_search.taken_time.contract import normalize_bound
            valid_keys = [int(key) for key in navigation_keys if key is not None]
            if navigation_range:
                position_extra = {}
                if position_summary and position_supported:
                    month_counts: dict[str, int] = {}
                    for key in valid_keys:
                        month = normalize_bound(key)[:7]
                        month_counts[month] = month_counts.get(month, 0) + 1
                    position_extra = {"position_total": len(valid_keys), "position_revision": position_token,
                                      "position_months": [{"month": month, "count": count} for month, count in month_counts.items()]}
                return {"search_session_id": session.session_id, "catalog_filter_revision": revision,
                        "taken_time_rules_version": time_rules_version, **position_extra,
                        "earliest": normalize_bound(valid_keys[-1])[:10] if valid_keys else None,
                        "latest": normalize_bound(valid_keys[0])[:10] if valid_keys else None,
                        "total_candidates": len(session.entries), "candidates_truncated": bool(session.candidates_truncated)}
            if seek_position is not None:
                if seek_position >= len(valid_keys):
                    raise ApiError("POSITION_OUT_OF_RANGE", "搜索照片位置超出范围", status=409)
                target_index = seek_position
                token_offset = max(0, target_index - int(limit) // 2)
                end_offset = min(len(ranked), token_offset + int(limit))
                seek_asset_id = int(ranked[target_index][1].asset_id)
            elif seek_date is not None:
                wanted, boundary = timeline_queries._navigation_date(conn, seek_date, "effective")
            if seek_date is None:
                pass
            elif not valid_keys:
                return {"search_session_id": session.session_id, "catalog_filter_revision": revision,
                        "taken_time_rules_version": time_rules_version, "assets": [], "seek_asset_id": None}
            else:
                index = bisect_right([-key for key in valid_keys], -boundary)
                choices = [i for i in (index - 1, index) if 0 <= i < len(valid_keys)]
                target_index = min(choices, key=lambda i: (abs((date.fromisoformat(normalize_bound(valid_keys[i])[:10]) - wanted).days), i))
                token_offset = max(0, target_index - int(limit) // 2)
                end_offset = min(len(ranked), token_offset + int(limit))
                seek_asset_id = int(ranked[target_index][1].asset_id)
        if seek_date is not None or seek_position is not None:
            pass
        elif previous_cursor is not None or last_anchor is not None:
            end_offset = token_offset + (1 if last_anchor is not None else 0)
            token_offset = max(0, end_offset - int(limit))
        else:
            end_offset = min(len(ranked), token_offset + int(limit))
        page = ranked[token_offset:end_offset]
        has_more = end_offset < len(ranked)
        page_ids = [int(entry.asset_id) for _, entry in page]
        if effective_ready and cached:
            effective_times = effective_catalog.published_views(conn, page_ids)
        qualified_ids = set()
        if page_ids:
            page_placeholders = ",".join("?" for _ in page_ids)
            qualified_ids = {int(row[0]) for row in conn.execute(
                f"SELECT a.asset_id FROM assets AS a WHERE ({where}) AND a.asset_id IN ({page_placeholders})",
                [*scope_parameters, *page_ids],
            ).fetchall()}
        from photo_search.search.service import _render_frozen_hits
        hits = _render_frozen_hits(catalog, [(rank, entry) for rank, entry in page if entry.asset_id in qualified_ids])
        if include_locations:
            from photo_search.api.queries import search_card_metadata
            metadata = search_card_metadata(catalog, [int(hit.asset_id) for hit in hits])
            time_views = {asset_id: item["capture_time"] for asset_id, item in metadata.items()}
        else:
            metadata = {}
            time_views = taken_time_read.asset_views(conn, [int(hit.asset_id) for hit in hits])
        assets = [{**hit.to_envelope(), "semantic_rank": int(hit.rank), "time_pending": not trusted,
                   "capture_time": time_views.get(int(hit.asset_id)),
                   "thumbnail": f"/api/v1/assets/{int(hit.asset_id)}/thumbnail",
                   "detail": f"/#/asset/{int(hit.asset_id)}"} for hit in hits]
        if effective_ready:
            assets = [{**item, "effective_time": effective_times.get(int(item["asset_id"]))} for item in assets]
        if time_windowed and len(assets) != len(page):
            raise ApiError(CATALOG_FILTER_REVISION_STALE, "搜索结果范围已变化，请重新搜索", status=409)
        if include_locations and assets:
            assets = [{**item, **metadata[int(item["asset_id"])]} for item in assets]
        next_cursor = None
        if has_more:
            next_cursor = base64.urlsafe_b64encode(
                json.dumps(
                    {"v": 1, "s": session.session_id, "q": session.query_hash,
                     "r": revision, "tr": time_rules_version, "b": time_basis, "er": effective_ready,
                     "vr": effective_catalog.VIDEO_RULES_VERSION, "vm": effective_catalog.video_migration_complete(conn),
                     "o": token_offset + len(page)},
                    separators=(",", ":"),
                ).encode("utf-8")
            ).decode("ascii").rstrip("=")
        def boundary_token(index: int) -> str:
            return base64.urlsafe_b64encode(json.dumps(
                {"v":1, "s":session.session_id, "q":session.query_hash, "r":revision,
                 "tr":time_rules_version, "b":time_basis, "er":effective_ready, "vr":effective_catalog.VIDEO_RULES_VERSION, "vm":effective_catalog.video_migration_complete(conn), "o":index, "boundary":True},
                separators=(",", ":"),
            ).encode()).decode("ascii").rstrip("=")
        return {
            "search_session_id": session.session_id,
            "start_cursor": boundary_token(token_offset) if page else None,
            "end_cursor": boundary_token(end_offset - 1) if page else None,
            **({"previous_cursor": boundary_token(token_offset) if token_offset else None,
                "seek_asset_id": seek_asset_id} if seek_date is not None or seek_position is not None else {}),
            **({"position_start": token_offset if token_offset < len(valid_keys) else None,
                "position_count": max(0, min(end_offset, len(valid_keys)) - token_offset),
                "position_total": len(valid_keys), "position_revision": position_token}
               if navigation and position_supported and (position_metadata or seek_position is not None) else {}),
            "has_more": has_more,
            "retrieval_mode": retrieval_mode,
            "order": "effective_time_desc" if effective_ready else "capture_time_desc",
            **({"time_organizing": not effective_ready} if time_basis == "effective" else {}),
            "candidate_scope": (
                "current_text_candidate_snapshot" if retrieval_mode == "text"
                else "current_semantic_candidate_snapshot"
            ),
            "total_candidates": len(session.entries),
            "candidates_truncated": bool(session.candidates_truncated),
            "candidate_limit": (
                int(session.extra.get("candidate_limit", 5000)) if retrieval_mode == "text" else 5000
            ),
            "catalog_filter_revision": revision,
            "taken_time_rules_version": time_rules_version,
            "assets": assets,
            "next_cursor": next_cursor,
        }


def _place_aware_choices(service: Any) -> list[dict[str, Any]]:
    """Use the same source-backed candidate set as manual assignment."""
    return place_choices.choices(service.catalog, data_root=service.data_root)


@router.get("/search-perf/config", summary="Development-only search performance diagnostic switch")
async def search_perf_config() -> dict[str, Any]:
    return {"enabled": True}


@router.get("/search-perf/identity", summary="Read the active search profile and bound generation")
def search_perf_identity(request: Request) -> dict[str, Any]:
    """Return the active profile binding from a read-only catalog query; never resolve a model."""
    return search_perf_identity_summary(catalog_db_path(context_of(request).settings.data_root))


@router.post("/search/place-aware", summary="Personal local place plus content search")
async def post_place_aware_search(
    request: Request, payload: PlaceAwareSearchRequestModel, response: Response,
    include_locations: bool = False,
) -> dict[str, Any]:
    """Additive entry that resolves place intent before reusing the existing search/session service."""
    context = context_of(request)
    service = context.service()
    diagnostic = request.headers.get("x-search-perf") == "1" and payload.cursor is None
    metrics: dict[str, Any] | None = {} if diagnostic else None
    if metrics is not None:
        metrics["page_size"] = int(payload.page_size)
    search_execution_started = perf_diagnostics.started() if diagnostic else 0.0
    result = await _disconnectable_search(
        request, _place_aware_search_worker, payload,
        context=context, data_root=service.data_root, perf_metrics=metrics,
    )
    if isinstance(result, Response):
        return result
    if diagnostic and metrics is not None:
        elapsed = perf_diagnostics.elapsed_ms(search_execution_started)
        metrics["search_execution_ms"] = elapsed
        metrics["phase_tree"] = perf_diagnostics.phase_tree(metrics, elapsed)
        response.headers["Server-Timing"] = perf_diagnostics.server_timing(metrics, elapsed)
        response.headers["X-Search-Perf-Meta"] = perf_diagnostics.encode_metrics(metrics)
        response.headers["X-Search-Request-Id"] = payload.request_id
    source_mode = result.pop("photo_collection_source_mode", None)
    auth_session_id = request.cookies.get(SESSION_COOKIE)
    if source_mode and auth_session_id and payload.cursor is None:
        source_payload = payload.model_dump(mode="json", exclude={"tag_filter"})
        if payload.tag_filter is not None:
            source_payload["tag_filter"] = _confirmed_tag_filter(result)
        # The picker revision protects a click on a stale directory. Saved rules
        # revalidate their place identity and must not freeze that transient guard.
        source_payload["manual_place_revision"] = None
        # A combined search may resolve a server-authored intent plan on the first
        # request. Its continuation must reuse that exact accepted plan; replaying only
        # the user's raw text loses the plan and is refused as a stale/missing cursor.
        if isinstance(result.get("intent_plan"), dict):
            source_payload["intent_plan"] = result["intent_plan"]
        source_token = context.register_photo_collection_source(
            auth_session_id=auth_session_id, payload=source_payload,
            result=result, mode=str(source_mode),
        )
        if source_token:
            result["photo_collection_source_token"] = source_token
            result["photo_collection_source_mode"] = source_mode
    return await run_catalog_read(service.catalog, _search_page_locations, result) if include_locations else result



@router.post("/search/filter-window", summary="Bidirectional pages for a pure-filter search")
async def post_filter_search_window(
    request: Request, payload: PlaceAwareSearchRequestModel,
    limit: int = Query(default=50, ge=1, le=50),
    cursor: str | None = Query(default=None, max_length=4096),
    before_cursor: str | None = Query(default=None, max_length=4096),
    anchor: str | None = Query(default=None, max_length=4096),
    before_anchor: str | None = Query(default=None, max_length=4096),
    order: Literal["asset_id", "capture_desc", "effective_desc"] = "asset_id",
    seek_date: str | None = Query(default=None, min_length=10, max_length=10), navigation_range: bool = False,
    position_summary: bool = False, position_metadata: bool = False,
    seek_position: int | None = Query(default=None, ge=0), position_revision: str | None = Query(default=None, max_length=128),
) -> dict[str, Any]:
    if payload.cursor is not None or payload.search_session_id is not None:
        raise ApiError(INVALID_CURSOR, "窗口请求不能包含旧分页游标", status=409)
    if (position_summary or position_metadata) and order != "effective_desc":
        raise ApiError(VALIDATION_ERROR, "位置元数据需要有效时间排序", status=422)
    supplied = [value for value in (cursor, before_cursor, anchor, before_anchor) if value is not None]
    if len(supplied) > 1 or (supplied and not supplied[0]):
        raise ApiError(INVALID_CURSOR, "不能同时使用多个游标", status=409)
    if (seek_date is not None or navigation_range) and (order != "effective_desc" or supplied or (seek_date is not None and navigation_range)):
        raise ApiError(VALIDATION_ERROR, "日期导航需要时间排序且不能与游标同时使用", status=422)
    if seek_position is not None and (order != "effective_desc" or supplied or seek_date is not None or navigation_range or not position_revision):
        raise ApiError(VALIDATION_ERROR, "位置导航需要时间排序和有效的范围版本", status=422)
    if payload.retrieval_mode != "text" and payload.original_query.strip() and payload.intent_plan is None:
        raise ApiError(INVALID_CURSOR, "需要已确认的搜索计划，请重新搜索", status=409)
    context = context_of(request)
    service = context.service()
    if order in {"capture_desc", "effective_desc"}:
        position = photo_smart_collections._cursor_decode(supplied[0] if supplied else None, "fw1", [order])
        read = _disconnectable_search if position_summary or seek_position is not None else run_catalog_search
        target = request if position_summary or seek_position is not None else service.catalog
        result = await read(target, _place_aware_search_worker, payload,
            context=context, data_root=service.data_root, filter_statistics=False,
            filter_time_window=True,
            filter_order=order, filter_capture_position=position,
            filter_navigation=(seek_date, navigation_range, position_summary, seek_position, position_revision, position_metadata)
                if seek_date is not None or navigation_range or seek_position is not None or position_metadata else None,
            filter_capture_reverse=before_cursor is not None or before_anchor is not None,
            filter_capture_inclusive=anchor is not None or before_anchor is not None, filter_capture_limit=limit)
        if isinstance(result, Response):
            return result
        for target, source in (("start_cursor", "smart_capture_start"), ("end_cursor", "smart_capture_end"),
                               ("next_cursor", "smart_capture_position")):
            value = result.get(source)
            result[target] = photo_smart_collections._cursor_encode("fw1", [order], value) if value else None
        if seek_date is not None or seek_position is not None:
            result["previous_cursor"] = result.get("start_cursor") if result.get("navigation_has_previous") else None
        if isinstance(result.get("channels"), dict) and isinstance(result["channels"].get("authoritative"), dict):
            result["channels"]["authoritative"]["order"] = order
        result = await run_catalog_read(service.catalog, _search_page_capture_times, result)
    else:
        result = await run_catalog_search(service.catalog, _place_aware_search_worker, payload,
            context=context, data_root=service.data_root, filter_statistics=False,
            filter_asset_window=(cursor, before_cursor, anchor, before_anchor, limit))
    if not isinstance(result.get("hits"), list) or result.get("query") is not None:
        raise ApiError(INVALID_CURSOR, "搜索条件已变化，请重新搜索", status=409)
    result = await run_catalog_read(service.catalog, _search_page_locations, result)
    result["assets"] = result.pop("hits")
    result["legacy_next_cursor"] = result.get("next_cursor")
    return result


def _confirmed_tag_filter(result: dict[str, Any]) -> dict[str, Any]:
    echo = result.get("tag_filter")
    if not isinstance(echo, dict) or not echo.get("fingerprint"):
        raise ApiError("TAG_FILTER_STALE", "标签条件未确认，请重新搜索", status=409)
    return {key: value for key, value in echo.items() if key != "items"}


def _read_tag_filter(catalog: Any, context: ApiContext, value: dict[str, Any]):
    from photo_search.tags.browse import cache_for
    from photo_search.tags.search import resolve

    cache = cache_for(context.service().catalog)
    before = cache.before_snapshot()
    with catalog.read_snapshot() as db:
        return resolve(db, value, cache=cache, before=before)


def _place_aware_search_worker(
    catalog: Any, payload: PlaceAwareSearchRequestModel, *, context: ApiContext, **options: Any,
) -> dict[str, Any]:
    if payload.tag_filter is None:
        return _execute_place_aware_search(catalog, payload, context=context, **options)

    # Resolve before interpreting the query, including ambiguity/choice responses.
    # Recheck after retrieval without holding a read transaction during inference.
    sql, params, echo = _read_tag_filter(catalog, context, payload.tag_filter.model_dump(exclude_none=True))
    binding = {key: value for key, value in echo.items() if key != "items" and value is not None}
    result = _execute_place_aware_search(
        catalog, payload, context=context, tag_scope=(sql, params, binding), **options,
    )
    _read_tag_filter(catalog, context, binding)
    result["tag_filter"] = echo
    return result


def _execute_place_aware_search(
    catalog: Any, payload: PlaceAwareSearchRequestModel, *, context: ApiContext, data_root: Path,
    tag_scope: tuple[str, tuple[Any, ...], dict[str, Any]] | None = None,
    filter_statistics: bool = True,
    filter_exclusion_smart_id: int | None = None,
    filter_order: str = "asset_id",
    filter_capture_position: list[Any] | None = None,
    filter_capture_reverse: bool = False,
    filter_capture_inclusive: bool = False,
    filter_capture_limit: int | None = None,
    filter_time_window: bool = False,
    filter_navigation: tuple[Any, ...] | None = None,
    filter_asset_window: tuple[str | None, str | None, str | None, str | None, int] | None = None,
    ranked_candidate_build: tuple[int, str] | None = None,
    filter_authoritative_all: int | None = None,
    perf_metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    place_aware_prepare_started = (
        perf_diagnostics.started() if perf_metrics is not None else 0.0
    )
    service = CatalogService(catalog, data_root=data_root)
    favorites_only = bool(payload.favorites_only)
    favorites_revision = _favorites_revision(catalog) if favorites_only else None
    original = payload.original_query
    if payload.manual_person_override and not payload.person_ids:
        raise ApiError("VALIDATION_ERROR", "手动人物条件缺少人物", status=422)
    if payload.manual_source_override and payload.source_id is None:
        raise ApiError("VALIDATION_ERROR", "手动来源条件缺少来源", status=422)
    manual_time = {"time_basis": payload.manual_time_basis, "capture_status": payload.manual_capture_status,
                   "library_from": payload.manual_library_from, "library_to_exclusive": payload.manual_library_to_exclusive,
                   "effective_from": payload.effective_from, "effective_to_exclusive": payload.effective_to_exclusive}
    if not payload.manual_time_override and (payload.manual_time_basis != "capture" or payload.manual_capture_status is not None
            or payload.manual_library_from is not None or payload.manual_library_to_exclusive is not None
            or payload.effective_from is not None or payload.effective_to_exclusive is not None):
        raise ApiError("VALIDATION_ERROR", "手动时间条件缺少覆盖标记", status=422)
    if payload.manual_time_override and (
        (payload.manual_time_basis == "library" and (payload.manual_capture_status is not None or payload.capture_from is not None or payload.capture_to_exclusive is not None))
        or (payload.manual_time_basis == "capture" and (payload.manual_library_from is not None or payload.manual_library_to_exclusive is not None))
        or (payload.manual_time_basis != "effective" and (payload.effective_from is not None or payload.effective_to_exclusive is not None))
        or (payload.manual_time_basis == "effective" and (payload.capture_from is not None or payload.capture_to_exclusive is not None
            or payload.manual_library_from is not None or payload.manual_library_to_exclusive is not None))
        or (payload.manual_time_basis == "capture" and payload.manual_capture_status not in (None, "unknown", "pending"))
        or (payload.manual_capture_status is not None and (payload.capture_from is not None or payload.capture_to_exclusive is not None))
    ):
        raise ApiError("VALIDATION_ERROR", "时间范围与日期状态不能同时使用", status=422)
    text_mode = payload.retrieval_mode == "text"
    if text_mode:
        SearchRequest(
            request_id=payload.request_id, retrieval_mode="text", profile_id=payload.profile_id,
            space_id=payload.space_id, image_generation_id=payload.image_generation_id,
            dimension=payload.dimension, rerank=payload.rerank,
        ).validate_retrieval_mode()
        if payload.intent_plan is not None or any(
            value is not None and value != original for value in (payload.text, payload.content_query)
        ):
            raise ApiError("VALIDATION_ERROR", "文字搜索使用原文，不能同时提交自动搜索计划或改写的查询", status=422)
        if (payload.place_kind is None) != (payload.place_key is None):
            raise ApiError("VALIDATION_ERROR", "地点范围需要同时提供类型和标识", status=422)
    kind, key, content = payload.place_kind, payload.place_key, payload.content_query
    if payload.manual_place_override and (kind is None or key is None or payload.place_cancelled):
        raise ApiError("VALIDATION_ERROR", "手动地点需要有效的地点类型和标识", status=422)
    if payload.manual_place_revision is not None and (
        not payload.manual_place_override or payload.manual_place_revision != place_search_picker.identity_revision(catalog)
    ):
        raise ApiError(CATALOG_FILTER_REVISION_STALE, "地点目录已变化，请重新选择", status=409)
    selected_scope = payload.search_scope
    if selected_scope is not None:
        if not isinstance(selected_scope, dict) or len(selected_scope) > 8:
            raise ApiError(INVALID_CURSOR, "搜索范围无效，请重新选择", status=409)
        selected_kind = selected_scope.get("kind")
        if selected_kind == "place":
            selected_place_kind = selected_scope.get("place_kind")
            selected_place_key = selected_scope.get("place_key")
            if selected_place_kind not in {"city", "province", "country", "district"} or not isinstance(selected_place_key, str) or not selected_place_key or len(selected_place_key) > 128:
                raise ApiError(INVALID_CURSOR, "地点搜索范围无效，请重新选择", status=409)
            if kind is not None and (kind != selected_place_kind or str(key) != selected_place_key):
                raise ApiError(INVALID_CURSOR, "固定地点范围与查询条件冲突，请重新搜索", status=409)
            kind, key = selected_place_kind, selected_place_key
        elif selected_kind not in {"person", "collection", "photo_collection"}:
            raise ApiError(INVALID_CURSOR, "搜索范围无效，请重新选择", status=409)
    parse_notice = None
    intent_plan = payload.intent_plan
    if (payload.manual_time_override or payload.manual_person_override or payload.manual_source_override) and intent_plan is not None:
        intent_plan = dict(intent_plan)
        if payload.manual_time_override:
            intent_plan.update({"capture_from": None, "capture_to_exclusive": None, "capture_status": None,
                                "time_basis": "capture", "library_from": None, "library_to_exclusive": None,
                                "effective_from": None, "effective_to_exclusive": None})
        if payload.manual_person_override:
            intent_plan.update({"person_ids": [], "person_names": [], "person_match": "any"})
        if payload.manual_source_override:
            intent_plan.update({"source_id": None, "source_name": None})
    client_plan_supplied = intent_plan is not None
    collection_scope = None
    query_source = original
    from photo_search.search.personal_search import PersonalSearchCoordinator

    coordinator = PersonalSearchCoordinator(service.catalog, service.data_root)
    unified = None
    if not text_mode and payload.cursor is None and intent_plan is None:
        intent_started = perf_diagnostics.started() if perf_metrics is not None else 0.0
        unified = perf_diagnostics.timed_call(
            perf_metrics, "intent_collect_ms", coordinator.collect, original,
            perf_metrics=perf_metrics,
        )
        if perf_metrics is not None:
            perf_metrics["intent_parse_ms"] = perf_diagnostics.elapsed_ms(intent_started)
        if (kind is not None and key is not None and unified.get("place_kind") is not None
                and (kind != unified.get("place_kind") or str(key) != str(unified.get("place_key")))):
            if not payload.manual_place_override:
                raise ApiError(INVALID_CURSOR, "自动识别地点与手动地点条件冲突，请重新搜索", status=409)
        if payload.manual_place_override:
            unified["place_kind"] = unified["place_key"] = None
            unified["place_name"] = unified["place_selection"] = None
        if payload.manual_time_override:
            unified.update({"capture_from": None, "capture_to_exclusive": None, "capture_status": None,
                            "time_basis": "capture", "library_from": None, "library_to_exclusive": None})
        if payload.manual_person_override:
            unified.update({"person_ids": [], "person_names": [], "person_match": "any"})
        if payload.manual_source_override:
            unified.update({"source_id": None, "source_name": None})
        pending_choices = [candidate for candidate in unified.get("candidates", [])
                           if candidate.get("status") == "needs_choice"]
        if unified.get("state") == "needs_choice" and pending_choices and all(
            (candidate.get("type") == "place" and payload.manual_place_override)
            or (candidate.get("type") == "time" and payload.manual_time_override)
            or (candidate.get("type") == "person" and payload.manual_person_override)
            or (candidate.get("type") == "source" and payload.manual_source_override)
            for candidate in pending_choices
        ):
            unified["state"] = "ready"
        choice_candidates = unified.get("candidates", [])
        if any((payload.manual_place_override, payload.manual_time_override,
                payload.manual_person_override, payload.manual_source_override)):
            choice_candidates = [candidate for candidate in choice_candidates
                                 if candidate.get("status") == "needs_choice"
                                 and not ((candidate.get("type") == "place" and payload.manual_place_override)
                                     or (candidate.get("type") == "time" and payload.manual_time_override)
                                     or (candidate.get("type") == "person" and payload.manual_person_override)
                                     or (candidate.get("type") == "source" and payload.manual_source_override))]
        if unified["state"] == "needs_choice":
            choice_types = {str(candidate.get("type")) for candidate in choice_candidates}
            if choice_types == {"collection"}:
                choices = []
                for candidate in choice_candidates:
                    scope = {key: candidate[key] for key in
                             ("collection_id", "instance_token", "revision", "name")}
                    choices.append({**scope, "label": str(candidate["name"]), "intent_plan": {
                        "plan_version": unified["plan_version"], "original_query": original,
                        "collection_scope": scope, "collection_query": unified.get("content_query") or "",
                        "content_query": unified.get("content_query"), "capture_from": unified.get("capture_from"),
                        "capture_to_exclusive": unified.get("capture_to_exclusive"),
                        "time_basis": unified.get("time_basis", "capture"),
                        "capture_status": unified.get("capture_status"),
                        "library_from": unified.get("library_from"),
                        "library_to_exclusive": unified.get("library_to_exclusive"),
                        "person_ids": list(unified.get("person_ids", [])),
                        "person_names": list(unified.get("person_names", [])),
                        "person_match": unified.get("person_match", "any"),
                        "place_kind": unified.get("place_kind"), "place_key": unified.get("place_key"),
                        "place_selection": unified.get("place_selection"),
                        "source_id": unified.get("source_id"), "source_name": unified.get("source_name"),
                    }})
                collection_label_counts: dict[str, int] = {}
                for choice in choices:
                    collection_label_counts[choice["label"]] = collection_label_counts.get(choice["label"], 0) + 1
                for choice in choices:
                    if collection_label_counts[choice["label"]] > 1:
                        choice["label"] += " #" + str(choice["collection_id"])
                return {"needs_collection_choice": True, "original_query": original,
                        "collection_choices": choices}
            if unified.get("choice_kind") == "person_match":
                choices = []
                for match_mode, label in (("any", "任一人物的照片"), ("all", "两人同框的合照")):
                    plan = {"plan_version": unified["plan_version"], "original_query": original,
                            "collection_query": unified.get("content_query") or "",
                            "content_query": unified.get("content_query"),
                            "capture_from": unified.get("capture_from"),
                            "capture_to_exclusive": unified.get("capture_to_exclusive"),
                            "time_basis": unified.get("time_basis", "capture"),
                            "capture_status": unified.get("capture_status"),
                            "library_from": unified.get("library_from"),
                            "library_to_exclusive": unified.get("library_to_exclusive"),
                            "person_ids": list(unified["person_ids"]),
                            "person_match": match_mode, "person_names": list(unified.get("person_names", [])),
                            "place_kind": unified.get("place_kind"), "place_key": unified.get("place_key"),
                            "place_name": unified.get("place_name"),
                            "place_selection": unified.get("place_selection"),
                            "source_id": unified.get("source_id"), "source_name": unified.get("source_name"),
                            "collection_scope": unified.get("collection_scope")}
                    choices.append({"type": "person", "label": label, "intent_plan": plan})
                return {"needs_scope_choice": True, "original_query": original,
                        "scope_choices": choices, "content_query": unified.get("content_query")}
            choices = []
            for candidate in choice_candidates:
                plan = {"plan_version": unified["plan_version"], "original_query": original,
                        "collection_query": unified.get("content_query") or "",
                        "content_query": unified.get("content_query"),
                        "capture_from": unified.get("capture_from"),
                        "capture_to_exclusive": unified.get("capture_to_exclusive"),
                        "time_basis": unified.get("time_basis", "capture"),
                        "capture_status": unified.get("capture_status"),
                        "library_from": unified.get("library_from"),
                        "library_to_exclusive": unified.get("library_to_exclusive"),
                        "person_ids": list(unified.get("person_ids", [])),
                        "person_match": unified.get("person_match", "any"),
                        "person_names": list(unified.get("person_names", [])),
                        "place_kind": unified.get("place_kind"), "place_key": unified.get("place_key"),
                        "place_name": unified.get("place_name"),
                        "place_selection": unified.get("place_selection"),
                        "source_id": unified.get("source_id"), "source_name": unified.get("source_name"),
                        "collection_scope": unified.get("collection_scope")}
                kind = str(candidate.get("type", ""))
                label = str(candidate.get("name") or kind)
                if kind == "collection":
                    plan["collection_scope"] = {key: candidate[key] for key in
                        ("collection_id", "instance_token", "revision", "name")}
                    label = "人物合集：" + label
                elif kind == "person":
                    if int(candidate["person_id"]) not in plan["person_ids"]:
                        plan["person_ids"].append(int(candidate["person_id"]))
                        plan["person_names"].append(label)
                    label = "人物：" + label + " #" + str(candidate["person_id"])
                elif kind == "place":
                    plan["place_kind"], plan["place_key"] = candidate["kind"], str(candidate["key"])
                    plan["place_selection"] = {key: candidate.get(key) for key in
                        ("kind", "key", "source", "source_id", "selection_ref", "dataset_id", "dataset_version")}
                    label = "地点：" + label
                    place_context = [str(candidate.get(field) or "").strip()
                                     for field in ("parent", "source")]
                    place_context = [value for value in place_context if value]
                    if place_context:
                        label += "（" + " · ".join(place_context) + "）"
                elif kind == "time":
                    value = candidate.get("value")
                    time_basis = str(candidate.get("time_basis", "capture"))
                    capture_status = candidate.get("capture_status")
                    plan["time_basis"] = time_basis
                    plan["capture_status"] = capture_status
                    if time_basis == "library" and value is not None:
                        plan["capture_from"] = plan["capture_to_exclusive"] = None
                        plan["library_from"], plan["library_to_exclusive"] = value
                        label = "入库时间：" + "—".join(value)
                    elif capture_status is not None:
                        plan["capture_from"] = plan["capture_to_exclusive"] = None
                        plan["library_from"] = plan["library_to_exclusive"] = None
                        label = "拍摄日期：" + ("未知" if capture_status == "unknown" else "待处理")
                    elif value is not None:
                        plan["capture_from"], plan["capture_to_exclusive"] = value
                        plan["library_from"] = plan["library_to_exclusive"] = None
                        label = "拍摄时间：" + "—".join(value)
                elif kind == "source":
                    plan["source_id"] = int(candidate["source_id"])
                    plan["source_name"] = label
                    label = "图库来源：" + label
                choices.append({"type": kind, "label": label, "intent_plan": plan,
                                "place": candidate if kind == "place" else None})
            label_counts: dict[str, int] = {}
            for choice in choices:
                label_counts[choice["label"]] = label_counts.get(choice["label"], 0) + 1
            for choice in choices:
                if label_counts[choice["label"]] < 2:
                    continue
                if choice["type"] == "place" and choice.get("place"):
                    identity_fields = ("kind", "key", "source", "source_id", "selection_ref",
                                       "dataset_id", "dataset_version")
                    identity = " / ".join(
                        str(choice["place"][field]) for field in identity_fields
                        if choice["place"].get(field) not in (None, "")
                    )
                elif choice["type"] == "source":
                    identity = str(choice["intent_plan"].get("source_id", ""))
                elif choice["type"] == "collection":
                    identity = str((choice["intent_plan"].get("collection_scope") or {}).get("collection_id", ""))
                else:
                    identity = ""
                if identity:
                    choice["label"] += " #" + identity
            return {"needs_scope_choice": True, "original_query": original,
                    "scope_choices": choices, "content_query": unified.get("content_query")}
        if unified["state"] == "unsupported":
            return {"unsupported_intent": True, "original_query": original,
                    "notice": unified.get("notice") or "这组条件暂不支持自动筛选，请改写或使用明确筛选。"}
        intent_plan = {**unified, "collection_query": unified.get("content_query") or ""}
        if unified.get("place_kind") is not None:
            kind, key = unified.get("place_kind"), unified.get("place_key")
        query_source = str(unified.get("content_query") or "")

    if intent_plan is not None and intent_plan.get("plan_version") is None:
        raise ApiError(INVALID_CURSOR, "搜索计划版本已过期，请重新搜索", status=409)
    if intent_plan is not None:
        try:
            if "person_match_before_fixed_scope" in intent_plan:
                raise ValueError("人物范围计划已更新，请重新搜索")
            intent_plan = coordinator.validate(
                intent_plan, original_query=original, parsed=unified,
                continuation=payload.cursor is not None,
                perf_metrics=perf_metrics,
            )
        except ValueError as error:
            code = CATALOG_FILTER_REVISION_STALE if "已变化" in str(error) else INVALID_CURSOR
            raise ApiError(code, str(error), status=409) from error
        plan_source = intent_plan.get("source_id")
        if plan_source is not None:
            if payload.source_id is not None and int(payload.source_id) != plan_source:
                raise ApiError(INVALID_CURSOR, "自动识别来源与手动来源条件冲突，请重新搜索", status=409)
        planned_people = set(map(int, intent_plan.get("person_ids", [])))
        if payload.person_ids and planned_people and set(map(int, payload.person_ids)) != planned_people:
            raise ApiError(INVALID_CURSOR, "自动识别人物与手动人物条件冲突，请重新搜索", status=409)
        if payload.person_ids and planned_people and payload.person_match != intent_plan.get("person_match", "any"):
            raise ApiError(INVALID_CURSOR, "自动识别人物匹配方式与手动人物条件冲突，请重新搜索", status=409)
        for bound in ("capture_from", "capture_to_exclusive"):
            planned, explicit = intent_plan.get(bound), getattr(payload, bound)
            if explicit is not None and planned is not None and str(explicit) != str(planned):
                raise ApiError(INVALID_CURSOR, "自动识别时间与手动时间条件冲突，请重新搜索", status=409)
        planned_kind, planned_key = intent_plan.get("place_kind"), intent_plan.get("place_key")
        if payload.place_kind is not None and planned_kind is not None and (
            payload.place_kind != planned_kind or str(payload.place_key) != str(planned_key)
        ):
            raise ApiError(INVALID_CURSOR, "自动识别地点与手动地点条件冲突，请重新搜索", status=409)
    if intent_plan and isinstance(intent_plan.get("collection_scope"), dict):
        requested = intent_plan["collection_scope"]
        try:
            requested_id = int(requested.get("collection_id", 0))
            requested_revision = int(requested.get("revision", -1))
        except (TypeError, ValueError, OverflowError) as error:
            raise ApiError(INVALID_CURSOR, "人物合集计划无效，请重新搜索", status=409) from error
        requested_token = str(requested.get("instance_token", ""))
        if requested_id < 1 or requested_revision < 0 or len(requested_token) != 32 or any(
            character not in "0123456789abcdef" for character in requested_token
        ):
            raise ApiError(INVALID_CURSOR, "人物合集计划无效，请重新搜索", status=409)
        current = person_collections._require_collection_instance(
            service.catalog.connection, requested_id, requested_token,
        )
        if (int(current["revision"]) != requested_revision
                or str(current["name"]) != str(requested.get("name", ""))):
            raise ApiError(CATALOG_FILTER_REVISION_STALE, "人物合集已变化，请重新搜索", status=409)
        collection_scope = {"collection_id": int(current["collection_id"]),
                            "instance_token": str(current["instance_token"]),
                            "revision": int(current["revision"]), "name": str(current["name"])}
        query_source = str(intent_plan.get("collection_query", ""))
        if intent_plan.get("place_kind") is not None:
            kind, key = intent_plan.get("place_kind"), intent_plan.get("place_key")
    elif intent_plan is not None and "collection_query" in intent_plan:
        query_source = str(intent_plan.get("collection_query") or "")
        if intent_plan.get("place_kind") is not None:
            kind, key = intent_plan.get("place_kind"), intent_plan.get("place_key")
    elif not text_mode and payload.cursor is not None and intent_plan is None and not (kind is not None and key is not None):
        raise ApiError(INVALID_CURSOR, "合集搜索计划缺失，请重新搜索", status=409)
    if text_mode:
        query_text = original.strip() or None
    elif payload.place_cancelled:
        kind = key = None
        if client_plan_supplied and intent_plan is not None:
            intent_plan["place_kind"] = intent_plan["place_key"] = None
            intent_plan["place_name"] = intent_plan["place_selection"] = None
            query_text = (intent_plan.get("content_query") or "").strip() or None
        else:
            query_text = (content if content is not None else query_source).strip() or None
    elif kind is None and key is None and intent_plan is None:
        from photo_search.places.natural_search import parse_place_query

        plan = parse_place_query(
            query_source,
            place_choices.choices(
                service.catalog, text=query_source, data_root=service.data_root,
                include_parent_identity=True,
                perf_metrics=perf_metrics,
            ),
        )
        if plan["state"] == "ambiguous":
            return {"needs_place_choice": True, "original_query": original,
                    "content_query": plan["content_query"], "place_choices": plan["choices"]}
        if plan["state"] == "recognized":
            chosen = plan["choices"][0]
            kind, key, content = chosen["kind"], chosen["key"], chosen["content_query"]
            query_text = content or None
        else:
            # SearchRequest treats an empty text field as invalid; a blank query is the
            # documented pure-filter search, so normalize it to None at this boundary.
            query_text = query_source.strip() or None
        parse_notice = plan["notice"]
    else:
        query_text = (content if content is not None else query_source).strip() or None
    album_ids = None
    revision = None
    place_block = None
    place_membership_sql = None
    place_membership_parameters: tuple[Any, ...] = ()
    if kind is not None and key is not None:
        album_ids, collection = place_albums.album_member_ids(
            service.catalog, service.data_root, kind=kind, key=key, include_ids=False,
        )
        from photo_search.places.timeline import selected_members_sql

        place_membership_sql, place_membership_parameters, revision = selected_members_sql(
            service.catalog, service.data_root, kind=kind, key=str(key),
        )
        album = next((item for item in collection["albums"] if item["key"] == str(key)), None)
        revision = (revision["catalog_filter_revision"], revision["suggestion_revision"],
                    revision["package_revision"], kind, str(key))
        if payload.manual_place_revision is not None and (
            revision[2] is None or str(revision[2]).rsplit(":", 1)[0] != payload.manual_place_revision
        ):
            raise ApiError(CATALOG_FILTER_REVISION_STALE, "地点目录已变化，请重新选择", status=409)
        collection["catalog_filter_revision"], collection["suggestion_revision"], \
            collection["package_revision"] = revision[:3]
        if album is None and kind in ("city", "country") and not str(key).startswith("cn:"):
            known = service.catalog.read_one("SELECT canonical_name, parent_place_id FROM places WHERE place_id=? AND kind=? AND lifecycle='ACTIVE'", (int(key), kind))
            if known is None:
                raise ApiError("PLACE_NOT_FOUND", "the selected place is no longer available", status=409)
            parent_row = service.catalog.read_one("SELECT canonical_name FROM places WHERE place_id=?", (int(known["parent_place_id"]),)) if known["parent_place_id"] else None
            album = {"name": str(known["canonical_name"]), "parent": "" if parent_row is None else str(parent_row["canonical_name"]), "origin": None}
        if album is None and kind == "province":
            province_index, _, _, available = place_albums._index(service.catalog, service.data_root)
            region = next((value for value in province_index.get("city_to_admin1", {}).values() if available and str(value["id"]) == str(key)), None)
            if region is not None:
                album = {"name": str(region["name"]), "parent": "", "origin": None}
        if album is None:
            raise ApiError("PLACE_NOT_FOUND", "the selected place is no longer available", status=409)
        place_selection = intent_plan.get("place_selection") if intent_plan is not None else None
        if not isinstance(place_selection, dict) or (
            place_selection.get("kind") != kind or str(place_selection.get("key")) != str(key)
        ):
            source_choice = next(
                (item for item in place_choices.choices(
                    service.catalog, data_root=service.data_root, perf_metrics=perf_metrics,
                )
                 if item["kind"] == kind and str(item["key"]) == str(key)),
                None,
            )
            place_source = None if source_choice is None else source_choice["source"]
        else:
            place_source = place_selection.get("source")
        if payload.manual_place_override and place_source is None:
            raise ApiError(CATALOG_FILTER_REVISION_STALE, "地点身份已变化，请重新选择", status=409)
        place_block = {"kind": kind, "key": str(key), "name": album["name"], "parent": album.get("parent", ""), "origin": album.get("origin"), "source": place_source, "catalog_filter_revision": revision[0], "suggestion_revision": revision[1], "package_revision": revision[2]}
    # A continuation reuses the structured first-page plan and never re-parses relative dates.
    if not text_mode and payload.cursor is None and intent_plan is None:
        from photo_search.search.natural_intent import parse_natural_intent

        natural = perf_diagnostics.timed_call(
            perf_metrics, "natural_intent_ms", parse_natural_intent,
            query_text or "", connection=service.catalog.connection,
        )
        if parse_notice and natural["state"] != "ambiguous" and not natural["choices"] and not natural["capture_from"]:
            # Keep unknown/negative/multi-place phrases intact unless another condition is
            # positively grounded in the active catalog or capture-time syntax.
            natural = {"state": "ready", "choices": [], "person_match": "any",
                       "capture_from": None, "capture_to_exclusive": None,
                       "content_query": query_text, "notice": parse_notice}
        if natural["state"] == "ambiguous":
            return {"needs_person_choice": True, "original_query": original,
                    "content_query": natural["content_query"], "person_choices": natural["choices"],
                    "intent_plan": {"original_query": original,
                                    "collection_scope": collection_scope,
                                    "collection_query": query_source,
                                    "content_query": natural["content_query"],
                                    "capture_from": natural["capture_from"],
                                    "capture_to_exclusive": natural["capture_to_exclusive"],
                                    "time_basis": "capture", "capture_status": None,
                                    "library_from": None, "library_to_exclusive": None,
                                    "person_ids": natural.get("known_person_ids", []),
                                    "person_names": natural.get("known_person_names", []),
                                    "person_match": natural.get("person_match", "any"),
                                    "place_kind": kind, "place_key": key}}
        if payload.capture_from is None and payload.capture_to_exclusive is None:
            values_time = {
                "capture_from": natural["capture_from"],
                "capture_to_exclusive": natural["capture_to_exclusive"],
            }
        else:
            values_time = {"capture_from": payload.capture_from,
                           "capture_to_exclusive": payload.capture_to_exclusive}
        inferred_people = [int(item["person_id"]) for item in natural["choices"]]
        if payload.person_ids:
            inferred_people = list(payload.person_ids)
            inferred_match = payload.person_match
        else:
            inferred_match = natural["person_match"]
        query_text = natural["content_query"]
        intent_plan = {
            "original_query": original,
            "collection_scope": collection_scope,
            "collection_query": query_source,
            "content_query": query_text,
            "capture_from": values_time["capture_from"],
            "capture_to_exclusive": values_time["capture_to_exclusive"],
            "time_basis": "effective" if payload.capture_from is None and payload.capture_to_exclusive is None else "capture", "capture_status": None,
            "library_from": None, "library_to_exclusive": None,
            "person_ids": inferred_people,
            "person_match": inferred_match,
            "person_names": [str(item["name"]) for item in natural["choices"]],
            "place_kind": kind,
            "place_key": key,
            "unresolved": parse_notice,
        }
    elif intent_plan is not None and not payload.place_cancelled:
        query_text = (intent_plan.get("content_query") or "").strip() or None
    resolved_search_scope = None
    fixed_person_sql = None
    fixed_person_parameters: tuple[Any, ...] = ()
    fixed_person_revision = None
    photo_collection_scope = None
    photo_collection_sql = None
    photo_collection_parameters: tuple[Any, ...] = ()
    if selected_scope is not None:
        selected_kind = str(selected_scope.get("kind"))
        if selected_kind == "person":
            try:
                selected_person_id = int(selected_scope.get("person_id", 0))
            except (TypeError, ValueError, OverflowError) as error:
                raise ApiError(INVALID_CURSOR, "人物搜索范围无效，请重新选择", status=409) from error
            person_row = service.catalog.read_one(
                "SELECT person_id, name, (SELECT revision FROM catalog_filter_revision "
                "WHERE revision_id=1) AS filter_revision "
                "FROM persons WHERE person_id=? AND merged_into IS NULL",
                (selected_person_id,),
            )
            if selected_person_id < 1 or person_row is None:
                raise ApiError(CATALOG_FILTER_REVISION_STALE, "人物身份已变化，请重新选择", status=409)
            # The album is an independent AND condition. Preserve the query's ANY/ALL
            # group: A's album plus (B OR C) means A AND (B OR C), never A AND B AND C.
            fixed_person_sql, fixed_parameters = person_condition(
                SearchScope.build(person_ids=[selected_person_id]),
            )
            fixed_person_parameters = tuple(fixed_parameters)
            fixed_person_revision = int(person_row["filter_revision"])
            resolved_search_scope = {"kind": "person", "person_id": selected_person_id,
                                     "name": str(person_row["name"] or "未命名人物")}
        elif selected_kind == "collection":
            try:
                selected_collection_id = int(selected_scope.get("collection_id", 0))
                selected_collection_revision = int(selected_scope.get("revision", -1))
                selected_collection_token = str(selected_scope.get("instance_token", ""))
            except (TypeError, ValueError, OverflowError) as error:
                raise ApiError(INVALID_CURSOR, "合集搜索范围无效，请重新选择", status=409) from error
            if selected_collection_id < 1 or selected_collection_revision < 0 or len(selected_collection_token) != 32:
                raise ApiError(INVALID_CURSOR, "合集搜索范围无效，请重新选择", status=409)
            current_collection = person_collections._require_collection_instance(
                service.catalog.connection, selected_collection_id, selected_collection_token,
            )
            current_collection_scope = {
                "collection_id": int(current_collection["collection_id"]),
                "instance_token": str(current_collection["instance_token"]),
                "revision": int(current_collection["revision"]),
                "name": str(current_collection["name"]),
            }
            if (current_collection_scope["revision"] != selected_collection_revision
                    or (collection_scope is not None and collection_scope != current_collection_scope)):
                raise ApiError(CATALOG_FILTER_REVISION_STALE, "合集已变化或与查询条件冲突，请重新选择", status=409)
            collection_scope = current_collection_scope
            if intent_plan is None:
                intent_plan = {"original_query": original, "content_query": query_text,
                               "collection_query": query_text or ""}
            intent_plan["collection_scope"] = current_collection_scope
            intent_plan["collection_query"] = str(intent_plan.get("content_query") or "")
            resolved_search_scope = {"kind": "collection", **current_collection_scope}
        elif selected_kind == "photo_collection":
            try:
                selected_photo_collection_id = int(selected_scope.get("photo_collection_id", 0))
                selected_photo_collection_revision = int(selected_scope.get("revision", -1))
                selected_photo_collection_token = str(selected_scope.get("instance_token", ""))
            except (TypeError, ValueError, OverflowError) as error:
                raise ApiError(INVALID_CURSOR, "照片合集搜索范围无效，请重新选择", status=409) from error
            if selected_photo_collection_id < 1 or selected_photo_collection_revision < 1 or len(selected_photo_collection_token) != 32:
                raise ApiError(INVALID_CURSOR, "照片合集搜索范围无效，请重新选择", status=409)
            current_photo_collection = service.catalog.read_one(
                "SELECT collection_id,instance_token,revision,name FROM photo_collections WHERE collection_id=?",
                (selected_photo_collection_id,),
            )
            if current_photo_collection is None:
                raise ApiError("PHOTO_COLLECTION_NOT_FOUND", "照片合集不存在", status=404)
            photo_collection_scope = {
                "photo_collection_id": int(current_photo_collection["collection_id"]),
                "instance_token": str(current_photo_collection["instance_token"]),
                "revision": int(current_photo_collection["revision"]),
                "name": str(current_photo_collection["name"]),
            }
            if (photo_collection_scope["instance_token"] != selected_photo_collection_token
                    or photo_collection_scope["revision"] != selected_photo_collection_revision):
                raise ApiError("PHOTO_COLLECTION_REVISION_STALE", "照片合集已变化，请重新搜索", status=409)
            photo_collection_sql = (
                "EXISTS (SELECT 1 FROM photo_collection_members pcm "
                "WHERE pcm.collection_id=? AND pcm.asset_id=a.asset_id)"
            )
            photo_collection_parameters = (selected_photo_collection_id,)
            resolved_search_scope = {"kind": "photo_collection", **photo_collection_scope}
        else:
            selected_choice = next((item for item in place_choices.choices(
                service.catalog, data_root=service.data_root, perf_metrics=perf_metrics,
            ) if item.get("kind") == kind and str(item.get("key")) == str(key)), None)
            if selected_choice is None:
                raise ApiError(CATALOG_FILTER_REVISION_STALE, "地点身份已变化，请重新选择", status=409)
            if intent_plan is None:
                intent_plan = {"original_query": original, "content_query": query_text}
            planned_place = intent_plan.get("place_kind")
            if planned_place is not None and (planned_place != kind or str(intent_plan.get("place_key")) != str(key)):
                raise ApiError(INVALID_CURSOR, "固定地点范围与查询条件冲突，请重新搜索", status=409)
            intent_plan.update({
                "place_kind": kind, "place_key": str(key),
                "place_name": str(selected_choice.get("name") or ""),
                "place_selection": {field: selected_choice.get(field) for field in
                    ("kind", "key", "source", "source_id", "selection_ref", "dataset_id", "dataset_version")},
            })
            resolved_search_scope = {"kind": "place", "place_kind": kind, "place_key": str(key),
                                     "name": str(selected_choice.get("name") or ""),
                                     "parent": str(selected_choice.get("parent") or "")}
    if payload.manual_time_override and intent_plan is not None:
        intent_plan.update(manual_time)
        intent_plan["capture_from"] = payload.capture_from
        intent_plan["capture_to_exclusive"] = payload.capture_to_exclusive
    if intent_plan is not None:
        coordinator.refresh_person_names(intent_plan)
    search_time_sql, search_time_parameters, search_time_identity = _search_time_condition(
        service.catalog, manual_time if payload.manual_time_override else intent_plan,
    )
    time_organizing = bool(len(search_time_identity) >= 5 and search_time_identity[0] == "effective"
                           and search_time_identity[4] == 0)
    if fixed_person_sql is not None:
        search_time_sql = (
            f"({search_time_sql}) AND ({fixed_person_sql})" if search_time_sql is not None
            else fixed_person_sql
        )
        search_time_parameters += fixed_person_parameters
        search_time_identity += ("fixed_person", selected_person_id)
    if photo_collection_sql is not None:
        search_time_sql = (
            f"({search_time_sql}) AND ({photo_collection_sql})" if search_time_sql is not None
            else photo_collection_sql
        )
        search_time_parameters += photo_collection_parameters
        search_time_identity += ("photo_collection", photo_collection_scope["photo_collection_id"],
                                 photo_collection_scope["instance_token"], photo_collection_scope["revision"])
    if tag_scope is not None:
        tag_sql, tag_parameters, tag_binding = tag_scope
        search_time_sql = f"({search_time_sql}) AND ({tag_sql})" if search_time_sql else tag_sql
        search_time_parameters += tag_parameters
        search_time_identity += ("tag_filter", tag_binding["fingerprint"])
    values = payload.model_dump(exclude={"original_query", "content_query", "place_kind", "place_key", "place_cancelled", "manual_place_override", "manual_place_revision", "manual_person_override", "manual_source_override", "manual_time_override", "manual_time_basis", "manual_capture_status", "manual_library_from", "manual_library_to_exclusive", "effective_from", "effective_to_exclusive", "intent_plan", "search_scope", "favorites_only", "tag_filter"})
    values["text"] = query_text
    if intent_plan is not None:
        for bound in ("capture_from", "capture_to_exclusive"):
            if intent_plan.get(bound) is not None and intent_plan.get("time_basis", "capture") != "effective":
                values[bound] = intent_plan[bound]
        if intent_plan.get("person_ids"):
            values["person_ids"] = intent_plan["person_ids"]
            values["person_match"] = intent_plan.get("person_match", "any")
        if intent_plan.get("source_id") is not None:
            values["source_id"] = int(intent_plan["source_id"])
    envelope = SearchRequest.from_envelope(values)
    execution_path = coordinator.execution_path(
        place_scope=kind is not None and key is not None,
        content_query=envelope.text,
    )
    if (filter_asset_window is not None or filter_time_window) and execution_path not in {"place_album", "filter_only"}:
        raise ApiError(INVALID_CURSOR, "当前搜索不是纯条件结果，请重新搜索", status=409)
    if ranked_candidate_build is not None or filter_authoritative_all is not None:
        # Revalidate the bounded published candidate set against the exact saved,
        # structured SQL scope. This path deliberately bypasses FTS and vector retrieval.
        smart_id = int(ranked_candidate_build[0]) if ranked_candidate_build is not None else int(filter_authoritative_all)
        if ranked_candidate_build is not None:
            candidate_sql = (
                "EXISTS (SELECT 1 FROM photo_smart_cache_entries AS pse "
                "WHERE pse.smart_id=? AND pse.build_id=? AND pse.asset_id=a.asset_id)"
            )
            search_time_sql = f"({search_time_sql}) AND ({candidate_sql})" if search_time_sql else candidate_sql
            search_time_parameters += (smart_id, str(ranked_candidate_build[1]))
        exclusion_sql = (
            "NOT EXISTS (SELECT 1 FROM photo_smart_exclusions AS pse "
            "WHERE pse.smart_id=? AND pse.asset_id=a.asset_id)"
        )
        search_time_sql = f"({search_time_sql}) AND ({exclusion_sql})" if search_time_sql else exclusion_sql
        search_time_parameters += (int(smart_id),)
        bounded_envelope = replace(envelope, page_size=5001, cursor=None, search_session_id=None)
        qualification_order = filter_order if filter_order in {"capture_desc", "effective_desc"} else "asset_id"
        if kind is not None and key is not None:
            page = _place_album_search_page(
                service, bounded_envelope, kind=kind, key=str(key), album_ids=album_ids or [],
                collection=collection, place_block=place_block, original_query=original,
                person_collection=collection_scope, membership_sql=place_membership_sql,
                membership_parameters=place_membership_parameters,
                additional_condition_sql=search_time_sql,
                additional_condition_parameters=search_time_parameters,
                time_identity=search_time_identity, favorites_only=favorites_only,
                include_statistics=False, order=qualification_order,
            )
        else:
            page = _filter_only_search_page(
                service, bounded_envelope, collection_scope=collection_scope,
                additional_condition_sql=search_time_sql,
                additional_condition_parameters=search_time_parameters,
                time_identity=search_time_identity, favorites_only=favorites_only,
                include_statistics=False, order=qualification_order,
            )
        _verify_person_collection(service.catalog, collection_scope)
        _verify_fixed_person_revision(service.catalog, fixed_person_revision)
        _verify_favorites_revision(service.catalog, favorites_revision)
        return {**page, "hits": page.get("hits", []), "has_more": page.get("has_more", False),
                "validated_current_scope": True, "search_scope": resolved_search_scope,
                "collection_scope": collection_scope,
                "place_scope": page.get("place_scope") or place_block}
    if execution_path == "place_album":
        result = _place_album_search_page(
            service, envelope, kind=kind, key=str(key), album_ids=album_ids or [],
            collection=collection, place_block=place_block, original_query=original,
            person_collection=collection_scope, membership_sql=place_membership_sql,
            membership_parameters=place_membership_parameters,
            additional_condition_sql=search_time_sql,
            additional_condition_parameters=search_time_parameters,
            time_identity=search_time_identity,
            favorites_only=favorites_only,
            filter_exclusion_smart_id=filter_exclusion_smart_id,
            include_statistics=filter_statistics,
            order=filter_order,
            capture_position=filter_capture_position, capture_reverse=filter_capture_reverse,
            capture_inclusive=filter_capture_inclusive, capture_limit=filter_capture_limit,
            navigation=filter_navigation,
            asset_window=filter_asset_window,
        )
        result["place_parse_notice"] = parse_notice
        result["intent_plan"] = None if text_mode else intent_plan
        result["time_organizing"] = time_organizing
        result["search_scope"] = resolved_search_scope
        result["photo_collection_source_mode"] = (
            "all_filter_matches" if not (envelope.text or "").strip() else None
        )
        _verify_person_collection(service.catalog, collection_scope)
        _verify_fixed_person_revision(service.catalog, fixed_person_revision)
        _verify_favorites_revision(service.catalog, favorites_revision)
        _attach_favorites_echo(result, favorites_only=favorites_only, favorites_revision=favorites_revision)
        return result
    if execution_path == "filter_only":
        if filter_exclusion_smart_id is not None:
            exclusion_sql = (
                "NOT EXISTS (SELECT 1 FROM photo_smart_exclusions AS pse "
                "WHERE pse.smart_id=? AND pse.asset_id=a.asset_id)"
            )
            if search_time_sql is None:
                search_time_sql, search_time_parameters = exclusion_sql, (int(filter_exclusion_smart_id),)
            else:
                search_time_sql = f"({search_time_sql}) AND ({exclusion_sql})"
                search_time_parameters += (int(filter_exclusion_smart_id),)
        result = _filter_only_search_page(
            service, envelope, collection_scope=collection_scope,
            additional_condition_sql=search_time_sql,
            additional_condition_parameters=search_time_parameters,
            time_identity=search_time_identity,
            favorites_only=favorites_only,
            include_statistics=filter_statistics,
            order=filter_order,
            capture_position=filter_capture_position, capture_reverse=filter_capture_reverse,
            capture_inclusive=filter_capture_inclusive, capture_limit=filter_capture_limit,
            navigation=filter_navigation,
            asset_window=filter_asset_window,
        )
        result["original_query"] = original
        result["content_query"] = None
        result["place_parse_notice"] = parse_notice
        result["intent_plan"] = None if text_mode else intent_plan
        result["time_organizing"] = time_organizing
        result["place_scope"] = None
        result["collection_scope"] = collection_scope
        result["search_scope"] = resolved_search_scope
        result["photo_collection_source_mode"] = (
            "all_filter_matches" if not (envelope.text or "").strip() else None
        )
        _verify_person_collection(service.catalog, collection_scope)
        _verify_fixed_person_revision(service.catalog, fixed_person_revision)
        _verify_favorites_revision(service.catalog, favorites_revision)
        _attach_favorites_echo(result, favorites_only=favorites_only, favorites_revision=favorites_revision)
        return result
    collection_revision = () if collection_scope is None else ("person_collection", collection_scope["collection_id"], collection_scope["instance_token"], collection_scope["revision"])
    session_revision = tuple(revision or ()) + collection_revision + tuple(search_time_identity)
    intent = (
        context.search_model_intent()
        if not text_mode and envelope.cursor is None and envelope.text is not None
        else nullcontext()
    )
    with intent:
        encoder_started = perf_diagnostics.started() if perf_metrics is not None and not text_mode else 0.0
        encoder = None if text_mode else context.query_encoder()
        if perf_metrics is not None and not text_mode:
            perf_metrics["encoder_resolve_ms"] = perf_diagnostics.elapsed_ms(encoder_started)
        if perf_metrics is not None:
            perf_metrics["place_aware_prepare_ms"] = perf_diagnostics.elapsed_ms(
                place_aware_prepare_started,
            )
        result = search_request(
            service.catalog, envelope, sessions=context.search_sessions,
            encoder=encoder,
            reranker=None if text_mode else context.reranker(),
            album_asset_ids=None if place_membership_sql is not None else album_ids,
            album_scope_revision=session_revision or None,
            session_extra={"tag_filter": tag_binding} if tag_scope is not None else None,
            collection_id=None if collection_scope is None else collection_scope["collection_id"],
            album_membership_sql=place_membership_sql,
            album_membership_parameters=place_membership_parameters,
            additional_condition_sql=search_time_sql,
            additional_condition_parameters=search_time_parameters,
            favorites_only=favorites_only,
            perf_metrics=perf_metrics,
        )
    place_aware_finalize_started = (
        perf_diagnostics.started() if perf_metrics is not None else 0.0
    )
    if perf_metrics is not None and encoder is not None:
        try:
            adapter = getattr(encoder, "_encoder", encoder)
            client = getattr(adapter, "_client", None)
            process = getattr(client, "_process", None)
            perf_metrics["worker_pid"] = getattr(process, "pid", None)
            perf_metrics["worker_started_for_request"] = (
                not bool(perf_metrics.get("worker_started_before_request"))
                and bool(getattr(client, "_started", False))
            )
        except Exception:  # noqa: BLE001 - diagnostics are observational only
            perf_metrics["worker_pid"] = None
    result["place_scope"] = place_block
    result["original_query"] = original
    result["content_query"] = query_text
    result["place_parse_notice"] = parse_notice
    result["intent_plan"] = None if text_mode else intent_plan
    result["time_organizing"] = time_organizing
    result["collection_scope"] = collection_scope
    result["search_scope"] = resolved_search_scope
    result["photo_collection_source_mode"] = "ranked_candidates"
    _attach_favorites_echo(result, favorites_only=favorites_only, favorites_revision=favorites_revision)
    if collection_scope is not None:
        result["filters"]["person_collection"] = dict(collection_scope)
    if kind is not None and key is not None:
        from photo_search.places.timeline import selected_members_sql

        _, _, after_place_revision = selected_members_sql(
            service.catalog, service.data_root, kind=kind, key=str(key),
        )
        if tuple(after_place_revision[name] for name in (
            "catalog_filter_revision", "suggestion_revision", "package_revision",
        )) != tuple(revision[:3]):
            raise ApiError(CATALOG_FILTER_REVISION_STALE, "the place scope changed; restart the search", status=409)
    _verify_person_collection(service.catalog, collection_scope)
    _verify_fixed_person_revision(service.catalog, fixed_person_revision)
    _verify_favorites_revision(service.catalog, favorites_revision)
    if perf_metrics is not None:
        perf_metrics["place_aware_finalize_ms"] = perf_diagnostics.elapsed_ms(
            place_aware_finalize_started,
        )
    return result


def _favorites_revision(catalog: Any) -> int:
    from photo_search.favorites import _revision

    return _revision(catalog.connection)


def _verify_favorites_revision(catalog: Any, expected: int | None) -> None:
    if expected is not None and _favorites_revision(catalog) != int(expected):
        raise ApiError(
            "FAVORITES_REVISION_STALE", "收藏已变化，请重新搜索", status=409,
            details={"reason": "FAVORITES_REVISION_CHANGED", "favorites_revision": int(expected),
                     "current_favorites_revision": _favorites_revision(catalog)},
        )


def _attach_favorites_echo(
    result: dict[str, Any], *, favorites_only: bool, favorites_revision: int | None,
) -> None:
    result["favorites_only"] = bool(favorites_only)
    if favorites_only:
        result["favorites_revision"] = int(favorites_revision if favorites_revision is not None else 0)
        result.setdefault("filters", {})["favorites_only"] = True
        result["filters"]["favorites_revision"] = result["favorites_revision"]


def _require_favorites_cursor_revision(cursor: str | None, expected: int | None) -> None:
    """Give a changed favorites member set its own stale code before generic cursor checks."""
    if cursor is None or expected is None:
        return
    try:
        raw = base64.urlsafe_b64decode(str(cursor) + "=" * (-len(str(cursor)) % 4))
        values = json.loads(raw)
        token_revision = int(values[-1])
    except (ValueError, TypeError, IndexError, json.JSONDecodeError):
        return  # The normal cursor decoder returns the established invalid-cursor response.
    if token_revision != int(expected):
        raise ApiError(
            "FAVORITES_REVISION_STALE", "收藏已变化，请重新搜索", status=409,
            details={"reason": "FAVORITES_REVISION_CHANGED",
                     "favorites_revision": token_revision,
                     "current_favorites_revision": int(expected)},
        )


def _verify_fixed_person_revision(catalog: Any, expected_revision: int | None) -> None:
    """The fixed album identity was resolved before the retrieval's own snapshot."""
    if expected_revision is not None and place_revision.read_filter_revision(catalog.connection) != expected_revision:
        raise ApiError(CATALOG_FILTER_REVISION_STALE, "人物范围已变化，请重新搜索", status=409)


def _verify_person_collection(catalog: Any, collection_scope: dict[str, Any] | None) -> None:
    if collection_scope is None:
        return
    row = catalog.read_one(
        "SELECT instance_token, revision FROM person_collections WHERE collection_id = ?",
        (int(collection_scope["collection_id"]),),
    )
    if (row is None or str(row["instance_token"]) != str(collection_scope["instance_token"])
            or int(row["revision"]) != int(collection_scope["revision"])):
        raise ApiError(CATALOG_FILTER_REVISION_STALE, "人物合集已变化，请重新搜索", status=409)


def _search_time_condition(catalog: Any, plan: dict[str, Any] | None) -> tuple[str | None, tuple[Any, ...], tuple[Any, ...]]:
    """Compile the SEARCH-MAP additive time intent into one bound read predicate."""
    if not plan:
        return None, (), ()
    basis = str(plan.get("time_basis", "capture"))
    status = plan.get("capture_status")
    if basis == "effective":
        from photo_search.taken_time import contract as time_contract
        from photo_search.taken_time import effective_catalog
        from photo_search.taken_time import read as time_read

        effective_low = plan.get("effective_from") if plan.get("effective_from") is not None else plan.get("capture_from")
        effective_high = plan.get("effective_to_exclusive") if plan.get("effective_to_exclusive") is not None else plan.get("capture_to_exclusive")
        date_range = (None if status in {"unknown", "pending"} else
                      time_contract.parse_capture_range(effective_low, effective_high))
        ready = effective_catalog.is_ready(catalog.connection)
        identity = (basis, status, None if date_range is None else date_range.from_key,
                    None if date_range is None else date_range.to_key, int(ready),
                    effective_catalog.EFFECTIVE_RULES_VERSION, effective_catalog.VIDEO_RULES_VERSION)
        if not ready:
            if status in {"estimated", "unknown"}:
                raise ApiError("EFFECTIVE_TIME_PENDING", "正在整理照片时间，请稍后再筛选", status=409)
            if status == "pending":
                if not time_read.rules_version_matches(catalog.connection):
                    return "1", (), identity
                capture_sql, values = time_read.capture_predicate(
                    catalog.connection, time_contract.CaptureRange(from_key=0), alias="a")
                video = effective_catalog.video_asset_sql("a")
                return (f"(({video} AND NOT ({capture_sql})) OR "
                        f"(NOT {video} AND NOT EXISTS "
                        "(SELECT 1 FROM asset_media_time_facts tm WHERE tm.asset_id=a.asset_id)))",
                        tuple(values), identity)
            if date_range is not None:
                sql, parameters = time_read.capture_predicate(catalog.connection, date_range, alias="a")
                return sql, tuple(parameters), identity
            if status == "capture":
                sql, parameters = time_read.capture_predicate(
                    catalog.connection, time_contract.CaptureRange(from_key=0), alias="a")
                return sql, tuple(parameters), identity
            return None, (), identity
        relation = effective_catalog.published_relation(catalog.connection)
        migrating = "video_pending" in relation
        terms = ["e.asset_id=a.asset_id"]
        params: list[Any] = []
        if status == "capture":
            terms.append("e.effective_time_source='CAPTURE'")
        elif status == "estimated":
            terms.append("e.effective_time_source IN ('FILE_CREATION','FILE_MTIME')")
        elif status in {"unknown", "pending"}:
            terms.append("e.effective_time_source='UNKNOWN'")
            processed = "EXISTS (SELECT 1 FROM asset_media_time_facts tm WHERE tm.asset_id=a.asset_id)"
            if migrating:
                processed = "(e.video_pending=0 AND " + processed + ")"
            terms.append(processed if status == "unknown" else "NOT " + processed)
        elif status is not None:
            raise ApiError("VALIDATION_ERROR", "无效的时间类型", status=422)
        if date_range is not None:
            if date_range.from_key is not None:
                terms.append("e.effective_time_sort>=?")
                params.append(date_range.from_key)
            if date_range.to_key is not None:
                terms.append("e.effective_time_sort<?")
                params.append(date_range.to_key)
        if status is None and date_range is None:
            return None, (), identity
        return "EXISTS (SELECT 1 FROM " + relation + " WHERE " + " AND ".join(terms) + ")", tuple(params), identity
    if basis == "library" and (plan.get("library_from") or plan.get("library_to_exclusive")):
        from datetime import date, datetime, time

        def millis(value: Any) -> int:
            return int(datetime.combine(date.fromisoformat(str(value)), time.min).timestamp() * 1000)

        try:
            low = millis(plan["library_from"]) if plan.get("library_from") else None
            high = millis(plan["library_to_exclusive"]) if plan.get("library_to_exclusive") else None
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise ApiError(INVALID_CURSOR, "入库时间条件无效，请重新搜索", status=409) from error
        if low is not None and high is not None and low >= high:
            raise ApiError(INVALID_CURSOR, "入库时间范围无效，请重新搜索", status=409)
        fragments = []
        parameters: list[int] = []
        if low is not None:
            fragments.append("a.created_at >= ?")
            parameters.append(low)
        if high is not None:
            fragments.append("a.created_at < ?")
            parameters.append(high)
        return " AND ".join(fragments), tuple(parameters), (basis, low, high)
    if basis == "capture" and status in {"unknown", "pending"}:
        from photo_search.api.timeline import UNKNOWN_SOURCES
        from photo_search.taken_time import read as time_read

        if status == "unknown":
            if not time_read.rules_version_matches(catalog.connection):
                return "0", (), (basis, status, "rules-mismatch")
            marks = ",".join("?" for _ in UNKNOWN_SOURCES)
            return (f"EXISTS (SELECT 1 FROM asset_media_time_facts AS tm WHERE tm.asset_id=a.asset_id "
                    f"AND tm.time_source IN ({marks}))", tuple(UNKNOWN_SOURCES), (basis, status))
        if not time_read.rules_version_matches(catalog.connection):
            return "1", (), (basis, status, "rules-mismatch")
        return ("NOT EXISTS (SELECT 1 FROM asset_media_time_facts AS tm WHERE tm.asset_id=a.asset_id)",
                (), (basis, status))
    return None, (), ()


def _filter_capture_desc_rows(catalog: Any, where: str, parameters: tuple[Any, ...], *,
                              limit: int, position: list[int] | None,
                              reverse: bool = False, inclusive: bool = False) -> list[Any]:
    """Read bounded capture streams and the unknown tail in the requested direction."""
    def known_rows(boundary: list[int] | None, size: int) -> list[Any]:
        known: list[Any] = []
        for source in ("EXIF_ORIGINAL", "EXIF_DIGITIZED", "VIDEO_CONTAINER"):
            clauses = ["m.time_source=?", "m.taken_at_sort IS NOT NULL", f"({where})"]
            values: list[Any] = [source, *parameters]
            if boundary is not None:
                operator = (">=" if inclusive else ">") if reverse else ("<=" if inclusive else "<")
                clauses.append(f"(m.taken_at_sort,m.asset_id) {operator} (?,?)")
                values.extend((int(boundary[1]), int(boundary[2])))
            direction = "ASC" if reverse else "DESC"
            if source == "VIDEO_CONTAINER":
                table = ("(SELECT asset_id,input_revision,capture_time_sort AS taken_at_sort,time_source "
                         "FROM asset_video_metadata WHERE probe_status IN ('READY','UNSUPPORTED')) AS m")
                clauses.append("m.input_revision=a.sha256")
            else:
                table = "asset_metadata AS m INDEXED BY idx_asset_metadata_capture"
                clauses.append("NOT EXISTS (SELECT 1 FROM asset_video_metadata v WHERE v.asset_id=a.asset_id "
                               "AND v.input_revision=a.sha256 AND v.probe_status IN ('READY','UNSUPPORTED'))")
            known.extend(catalog.read_all(
                f"SELECT a.asset_id,m.taken_at_sort AS capture_sort FROM {table} "
                "CROSS JOIN assets AS a ON a.asset_id=m.asset_id "
                f"WHERE {' AND '.join(clauses)} "
                f"ORDER BY m.taken_at_sort {direction},m.asset_id {direction} LIMIT ?",
                (*values, size),
            ))
        known.sort(key=lambda row: (int(row["capture_sort"]), int(row["asset_id"])), reverse=not reverse)
        return known[:size]

    def unknown_rows(boundary: list[int] | None, size: int) -> list[Any]:
        time_source = "CASE WHEN v.asset_id IS NOT NULL THEN v.time_source ELSE m.time_source END"
        time_sort = "CASE WHEN v.asset_id IS NOT NULL THEN v.capture_time_sort ELSE m.taken_at_sort END"
        clauses = [f"({where})",
            f"NOT COALESCE(({time_source}) IN ('EXIF_ORIGINAL','EXIF_DIGITIZED','VIDEO_CONTAINER') AND ({time_sort}) IS NOT NULL, 0)"]
        values = list(parameters)
        if boundary is not None:
            operator = (">=" if inclusive else ">") if reverse else ("<=" if inclusive else "<")
            clauses.append(f"a.asset_id {operator} ?")
            values.append(int(boundary[2]))
        direction = "ASC" if reverse else "DESC"
        return catalog.read_all(
            "SELECT a.asset_id,NULL AS capture_sort FROM assets AS a "
            "LEFT JOIN asset_metadata AS m ON m.asset_id=a.asset_id "
            "LEFT JOIN asset_video_metadata AS v ON v.asset_id=a.asset_id AND v.input_revision=a.sha256 "
            "AND v.probe_status IN ('READY','UNSUPPORTED') "
            f"WHERE {' AND '.join(clauses)} ORDER BY a.asset_id {direction} LIMIT ?",
            (*values, size),
        )

    size = int(limit) + 1
    if reverse:
        if position is None:
            raise ApiError(INVALID_CURSOR, "反向游标缺失", status=409)
        unknown = unknown_rows(position, size) if int(position[0]) == 0 else []
        if len(unknown) >= size:
            return unknown
        boundary = position if int(position[0]) == 1 else None
        return unknown + known_rows(boundary, size - len(unknown))
    known = known_rows(position if position is not None else None, size) if position is None or int(position[0]) == 1 else []
    if len(known) >= size:
        return known
    boundary = position if position is not None and int(position[0]) == 0 else None
    return known + unknown_rows(boundary, size - len(known))


def _filter_effective_desc_rows(catalog: Any, where: str, parameters: tuple[Any, ...], *,
                                limit: int, position: list[int] | None,
                                reverse: bool = False, inclusive: bool = False) -> list[Any]:
    from photo_search.taken_time import effective_catalog

    if not effective_catalog.is_ready(catalog.connection):
        return _filter_capture_desc_rows(catalog, where, parameters, limit=limit,
                                         position=position, reverse=reverse, inclusive=inclusive)
    result = []
    for known in ((0, 1) if reverse else (1, 0)):
        if position is not None and (known < position[0] if reverse else known > position[0]):
            continue
        conditions = [f"({where})", "e.effective_time_sort IS NOT NULL" if known else "e.effective_time_sort IS NULL"]
        values: list[Any] = list(parameters)
        if position is not None and known == position[0]:
            operator = (">=" if inclusive else ">") if reverse else ("<=" if inclusive else "<")
            if known:
                conditions.append(f"(e.effective_time_sort,e.asset_id) {operator} (?,?)")
                values.extend(position[1:])
            else:
                conditions.append(f"e.asset_id {operator} ?")
                values.append(position[2])
        direction = "ASC" if reverse else "DESC"
        sort = f"e.effective_time_sort {direction},e.asset_id {direction}" if known else f"e.asset_id {direction}"
        result.extend(catalog.read_all(
            "SELECT a.asset_id,e.effective_time_sort AS capture_sort FROM " + effective_catalog.published_relation(catalog.connection) + " "
            "JOIN assets a ON a.asset_id=e.asset_id WHERE " + " AND ".join(conditions) + f" ORDER BY {sort} LIMIT ?",
            (*values, int(limit) + 1 - len(result)),
        ))
        if len(result) > limit:
            break
    return result


def _filter_date_navigation(catalog: Any, where: str, parameters: tuple[Any, ...],
                            navigation: tuple[Any, ...], identity: tuple[Any, ...]) -> dict[str, Any]:
    """Seek only within the already validated filter scope, without materializing IDs."""
    from photo_search.taken_time import effective_catalog
    from photo_search.taken_time.contract import MAX_SORT_KEY, normalize_bound
    if not effective_catalog.is_ready(catalog.connection):
        raise ApiError("EFFECTIVE_TIME_PENDING", "照片时间正在整理，请稍后再定位", status=409)
    position_summary = len(navigation) > 2 and bool(navigation[2])
    seek_position = navigation[3] if len(navigation) > 3 else None
    expected_revision = navigation[4] if len(navigation) > 4 else None
    position_metadata = len(navigation) > 5 and bool(navigation[5])
    position_supported = effective_catalog.video_migration_complete(catalog.connection)
    token = hashlib.sha256(json.dumps([catalog._lease_scope_key, identity, where, parameters,
        effective_catalog.VIDEO_RULES_VERSION, position_supported], sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
    relation = None
    values: list[Any] = []
    if position_supported and (position_summary or position_metadata or seek_position is not None):
        relation, values = timeline_queries._position_relation(catalog.connection, where, list(parameters), None, "effective")
    if seek_position is not None and (relation is None or expected_revision != token):
        raise ApiError(CATALOG_FILTER_REVISION_STALE, "搜索范围已变化，请重新搜索", status=409)
    dated = f"({where}) AND e.effective_time_sort IS NOT NULL"
    def read(position: list[int], reverse: bool) -> list[Any]:
        return _filter_effective_desc_rows(catalog, dated, parameters, limit=1, position=position, reverse=reverse)[:1]
    if navigation[1]:
        newest = read([1, MAX_SORT_KEY + 1, 0], False)
        oldest = read([1, -1, 0], True)
        extra = {}
        if relation is not None and position_summary:
            months = timeline_queries._position_months(catalog.connection, relation, values, catalog, ("filter-position", token), "effective")
            extra = {"position_months": months, "position_total": sum(item["count"] for item in months), "position_revision": token}
        return {"earliest": normalize_bound(int(oldest[0]["capture_sort"]))[:10] if oldest else None,
                "latest": normalize_bound(int(newest[0]["capture_sort"]))[:10] if newest else None, **extra}
    if seek_position is not None:
        months = timeline_queries._position_months(catalog.connection, relation, values, catalog, ("filter-position", token), "effective")
        target = timeline_queries._position_target(catalog.connection, relation, values, seek_position, months, catalog,
                                                   ("filter-position-day", token), "effective")
        if target is None:
            raise ApiError("POSITION_OUT_OF_RANGE", "搜索照片位置超出范围", status=409)
        position = [1, *target]
        candidates = _filter_effective_desc_rows(catalog, dated, parameters, limit=1, position=position, inclusive=True)
        if not candidates or (int(candidates[0]["capture_sort"]), int(candidates[0]["asset_id"])) != target:
            raise ApiError(CATALOG_FILTER_REVISION_STALE, "搜索范围已变化，请重新搜索", status=409)
        return {"seek_asset_id": target[1], "position": position, "navigation_has_previous": bool(read(position, True)),
                "position_start": seek_position, "position_total": sum(item["count"] for item in months), "position_revision": token}
    if navigation[0] is None:
        if relation is not None and position_metadata:
            return {"position_total": int(catalog.connection.execute(f"SELECT count(*) {relation}", values).fetchone()[0]),
                    "position_revision": token, "_position_relation": relation, "_position_values": values}
        return {}
    wanted, boundary = timeline_queries._navigation_date(catalog.connection, navigation[0], "effective")
    candidates = read([1, boundary, 0], False) + read([1, boundary, 0], True)
    if not candidates:
        return {"seek_asset_id": None, "navigation_has_previous": False}
    target = min(candidates, key=lambda row: (abs((date.fromisoformat(normalize_bound(int(row["capture_sort"]))[:10]) - wanted).days),
                                               -int(row["capture_sort"]), -int(row["asset_id"])))
    position = [1, int(target["capture_sort"]), int(target["asset_id"])]
    extra = {}
    if relation is not None and position_metadata:
        start = int(catalog.connection.execute(f"SELECT count(*) {relation} AND (e.effective_time_sort,e.asset_id) > (?,?)",
                                               [*values, position[1], position[2]]).fetchone()[0])
        total = int(catalog.connection.execute(f"SELECT count(*) {relation}", values).fetchone()[0])
        extra = {"position_start": start, "position_total": total, "position_revision": token}
    return {"seek_asset_id": int(target["asset_id"]), "position": position,
            "navigation_has_previous": bool(read(position, True)), **extra}


def _finish_filter_position_metadata(catalog: Any, data: dict[str, Any] | None, page: list[Any]) -> None:
    if data is None:
        return
    if "_position_relation" in data:
        relation, values = data.pop("_position_relation"), data.pop("_position_values")
        dated = [row for row in page if row["capture_sort"] is not None]
        data["position_start"] = (int(catalog.connection.execute(
            f"SELECT count(*) {relation} AND (e.effective_time_sort,e.asset_id) > (?,?)",
            [*values, int(dated[0]["capture_sort"]), int(dated[0]["asset_id"])]).fetchone()[0]) if dated else None)
    if "position_start" in data:
        data["position_count"] = sum(row["capture_sort"] is not None for row in page)


def _attach_video_hit_facts(catalog: Any, hits: list[dict[str, Any]]) -> None:
    if not hits:
        return
    from photo_search.catalog.image_policy import is_image_path
    from photo_search.catalog.video import is_supported_video_path

    ids = [int(hit["asset_id"]) for hit in hits]
    marks = ",".join("?" for _ in ids)
    rows = catalog.read_all(
        "SELECT a.asset_id,v.asset_id AS video_asset_id,v.duration_ms,l.relative_path FROM assets a "
        "LEFT JOIN asset_video_metadata v ON a.asset_id=v.asset_id AND a.sha256=v.input_revision "
        "LEFT JOIN file_locations l ON l.asset_id=a.asset_id AND v.asset_id IS NULL "
        f"WHERE a.asset_id IN ({marks})", tuple(ids),
    )
    facts: dict[int, dict[str, Any]] = {}
    for row in rows:
        fact = facts.setdefault(int(row["asset_id"]), {
            "recorded": row["video_asset_id"] is not None, "duration_ms": row["duration_ms"],
            "has_video": False, "has_image": False,
        })
        path = str(row["relative_path"] or "")
        fact["has_video"] |= is_supported_video_path(path)
        fact["has_image"] |= is_image_path(path)
    for hit in hits:
        fact = facts.get(int(hit["asset_id"]))
        if fact and (fact["recorded"] or (fact["has_video"] and not fact["has_image"])):
            hit["media_type"] = "video"
            hit["duration_ms"] = fact["duration_ms"]


def _filter_only_search_page(service: Any, request: SearchRequest, *, collection_scope: dict[str, Any] | None = None, additional_condition_sql: str | None = None, additional_condition_parameters: tuple[Any, ...] = (), time_identity: tuple[Any, ...] = (), favorites_only: bool = False, include_statistics: bool = True, order: str = "asset_id", capture_position: list[int] | None = None, capture_reverse: bool = False, capture_inclusive: bool = False, capture_limit: int | None = None, asset_window: tuple[str | None, str | None, str | None, str | None, int] | None = None, navigation: tuple[Any, ...] | None = None) -> dict[str, Any]:
    """Unbounded keyset pages for pure filters, without materializing IDs or sessions."""
    from photo_search.search.service import _person_authority_base

    catalog = service.catalog
    base = _person_authority_base(catalog, request)
    scope = SearchScope.build(
        source_id=request.source_id, availability=request.availability,
        place_ids=request.place_ids, include_descendants=request.include_descendants,
        place_state=request.place_state, person_ids=base.canonical_person_ids,
        person_match=request.person_match, capture=request.capture_range,
        media_type=request.media_type, video_codec=request.video_codec,
        duration_min_ms=request.duration_min_ms, duration_max_ms=request.duration_max_ms,
        resolution=request.resolution,
        collection_id=None if collection_scope is None else collection_scope["collection_id"],
        additional_condition_sql=additional_condition_sql,
        additional_condition_parameters=additional_condition_parameters,
        favorites_only=favorites_only,
    )
    fingerprint_payload = json.dumps({
        "retrieval_mode": request.retrieval_mode,
        "source_id": scope.source_id, "availability": scope.availability,
        "place_ids": list(scope.place_ids), "include_descendants": scope.include_descendants,
        "place_state": scope.place_state, "person_ids": list(scope.person_ids),
        "person_match": scope.person_match, "capture_from": request.capture_from,
        "capture_to_exclusive": request.capture_to_exclusive, "page_size": request.page_size,
        "media_type": request.media_type, "video_codec": request.video_codec,
        "duration_min_ms": request.duration_min_ms, "duration_max_ms": request.duration_max_ms,
        "resolution": request.resolution,
        "person_collection": collection_scope,
        "time_identity": list(time_identity),
        "favorites_only": bool(favorites_only),
    }, sort_keys=True, separators=(",", ":"))
    fingerprint = hashlib.sha256(fingerprint_payload.encode("utf-8")).hexdigest()
    favorites_revision = _favorites_revision(catalog) if favorites_only else None
    revisions = (base.filter_revision, base.suggestion_revision, "filter-only", fingerprint,
                 None if collection_scope is None else collection_scope["instance_token"],
                 None if collection_scope is None else collection_scope["revision"], favorites_revision)
    session_id = "filter-only"
    capture_after = None
    if order not in {"asset_id", "capture_desc", "effective_desc"}:
        raise ApiError("VALIDATION_ERROR", "unsupported filter ordering")
    if order in {"capture_desc", "effective_desc"}:
        if request.cursor is not None:
            raise ApiError(INVALID_CURSOR, "the capture cursor does not match this search", status=409)
        if capture_position is not None:
            if (len(capture_position) != len(revisions) + 3
                    or capture_position[:len(revisions)] != list(revisions)):
                raise ApiError(CATALOG_FILTER_REVISION_STALE,
                               "the filter scope changed; restart the smart collection page", status=409)
            capture_after = capture_position[len(revisions):]
            if (any(isinstance(value, bool) or not isinstance(value, int) for value in capture_after)
                    or capture_after[0] not in (0, 1) or capture_after[1] < 0
                    or capture_after[2] < 1):
                raise ApiError(INVALID_CURSOR, "the capture cursor does not match this search", status=409)
        after = 0
    elif asset_window is not None:
        forward, backward, first_anchor, last_anchor, window_limit = asset_window
        selected = forward or backward or first_anchor or last_anchor
        after = place_albums._decode(selected, revisions) if selected else 0
    elif request.cursor is not None:
        if request.search_session_id != session_id:
            raise ApiError(INVALID_CURSOR, "the filter cursor does not match this search")
        _require_favorites_cursor_revision(request.cursor, favorites_revision)
        after = place_albums._decode(request.cursor, revisions)
    else:
        after = 0
    where, params = scope_condition(catalog.connection, scope)
    navigation_data = _filter_date_navigation(catalog, where, tuple(params), navigation, revisions) if navigation else None
    if navigation_data and "position" in navigation_data:
        capture_after = navigation_data["position"]
        capture_inclusive = True
    total = (int(catalog.read_one(f"SELECT COUNT(*) AS value FROM assets AS a WHERE {where}", tuple(params))["value"])
             if include_statistics else None)
    row_limit = (int(asset_window[4]) if asset_window is not None else
                 int(capture_limit) if order in {"capture_desc", "effective_desc"} and capture_limit is not None else int(request.page_size))
    reverse_window = bool(asset_window and (asset_window[1] is not None or asset_window[3] is not None))
    inclusive_window = bool(asset_window and (asset_window[2] is not None or asset_window[3] is not None))
    rows = ([] if navigation and (navigation[1] or ((navigation[0] is not None or (len(navigation) > 3 and navigation[3] is not None)) and navigation_data.get("seek_asset_id") is None)) else (_filter_effective_desc_rows if order == "effective_desc" else _filter_capture_desc_rows)(catalog, where, tuple(params), limit=row_limit,
                                      position=capture_after, reverse=capture_reverse, inclusive=capture_inclusive)
            if order in {"capture_desc", "effective_desc"} else catalog.read_all(
                f"SELECT a.asset_id,NULL AS capture_sort FROM assets AS a WHERE ({where}) AND a.asset_id"
                + ("<=" if reverse_window and inclusive_window else "<" if reverse_window else ">=" if inclusive_window else ">")
                + "? ORDER BY a.asset_id " + ("DESC" if reverse_window else "ASC") + " LIMIT ?",
                (*params, int(after), row_limit + 1),
            ))
    page = rows[:row_limit]
    if (order in {"capture_desc", "effective_desc"} and capture_reverse) or reverse_window:
        page.reverse()
    _finish_filter_position_metadata(catalog, navigation_data, page)
    if (place_revision.read_filter_revision(catalog.connection),
        place_revision.read_suggestion_revision(catalog.connection)) != revisions[:2]:
        raise ApiError(CATALOG_FILTER_REVISION_STALE, "the filters changed; restart the search", status=409)
    _verify_favorites_revision(catalog, favorites_revision)
    ids = [int(row["asset_id"]) for row in page]
    offset = int(catalog.read_one(
        f"SELECT COUNT(*) AS value FROM assets AS a WHERE ({where}) AND a.asset_id<=?",
        (*params, int(after)),
    )["value"]) if order == "asset_id" and after and include_statistics else 0
    if asset_window is not None and ids:
        offset = int(catalog.read_one(
            f"SELECT COUNT(*) AS value FROM assets AS a WHERE ({where}) AND a.asset_id<?",
            (*params, ids[0]),
        )["value"])
    has_more = len(rows) > len(page)
    token = place_albums._token(ids[-1], revisions) if order == "asset_id" and has_more and ids else None
    hits = [{"asset_id": asset_id, "rank": offset + index + 1,
             "score": None, "matched_by": {"filter": offset + index + 1},
             "hit_reason": "FILTER_ONLY", "matched_text": [], "semantic_ready": False}
            for index, asset_id in enumerate(ids)]
    _attach_video_hit_facts(catalog, hits)
    result = {
        "contract_version": "p2-contracts.v1", "request_id": request.request_id,
        "retrieval_mode": request.retrieval_mode,
        "search_session_id": session_id, "profile_id": None, "image_generation_id": None,
        "space_id": None, "dimension": None,
        "catalog_filter_revision": int(base.filter_revision),
        "suggestion_revision": int(base.suggestion_revision), "fusion_config": {},
        "query": None,
        "filters": {"source_id": scope.source_id, "availability": scope.availability,
                    "place_ids": list(scope.place_ids), "include_descendants": scope.include_descendants,
                    "place_state": scope.place_state, "person_ids": list(scope.person_ids),
                    "person_match": scope.person_match, "capture_from": request.capture_from,
                    "capture_to_exclusive": request.capture_to_exclusive,
                    "person_collection": collection_scope},
        "hits": hits, "page_size": int(request.page_size), "page_offset": offset,
        "next_cursor": token, "has_more": has_more, "total_candidates": total,
        "candidates_truncated": False,
        "channels": {"fts": {"engaged": False, "candidates": 0, "truncated": False},
                     "vector": {"engaged": False, "candidates": 0, "scan_truncated": False},
                     "authoritative": {"total": total, "listed": len(ids),
                                       "truncated": False, "order": "asset_id"}},
        "pending_semantic": None, "search_projection": _projection_block(catalog, match=None, catch_up=None),
        "rerank_state": "NOT_REQUESTED", "reranked": None, "state": "OK",
    }
    if order == "asset_id" and ids:
        result["filter_start_cursor"] = place_albums._token(ids[0], revisions)
    if asset_window is not None:
        result["start_cursor"] = place_albums._token(ids[0], revisions) if ids else None
        result["end_cursor"] = place_albums._token(ids[-1], revisions) if ids else None
        result["next_cursor"] = result["end_cursor"] if has_more and not reverse_window else None
    if order in {"capture_desc", "effective_desc"}:
        def position_for(row: Any) -> list[Any] | None:
            return ([*revisions, int(row["capture_sort"] is not None), int(row["capture_sort"] or 0),
                     int(row["asset_id"])] if row is not None else None)
        first, last = (page[0], page[-1]) if page else (None, None)
        result["smart_capture_position"] = position_for(first if capture_reverse else last) if has_more else None
        result["smart_capture_start"] = position_for(first)
        result["smart_capture_end"] = position_for(last)
        result["navigation_scope"] = hashlib.sha256(json.dumps(revisions, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
    if navigation_data is not None:
        result.update({key: value for key, value in navigation_data.items() if key != "position"})
    _attach_favorites_echo(result, favorites_only=favorites_only, favorites_revision=favorites_revision)
    return result


def _place_album_search_page(service: Any, request: SearchRequest, *, kind: str, key: str, album_ids: list[int], collection: dict[str, Any], place_block: dict[str, Any], original_query: str, person_collection: dict[str, Any] | None = None, membership_sql: str | None = None, membership_parameters: tuple[Any, ...] = (), additional_condition_sql: str | None = None, additional_condition_parameters: tuple[Any, ...] = (), time_identity: tuple[Any, ...] = (), favorites_only: bool = False, filter_exclusion_smart_id: int | None = None, include_statistics: bool = True, order: str = "asset_id", capture_position: list[Any] | None = None, capture_reverse: bool = False, capture_inclusive: bool = False, capture_limit: int | None = None, asset_window: tuple[str | None, str | None, str | None, str | None, int] | None = None, navigation: tuple[Any, ...] | None = None) -> dict[str, Any]:
    """Uncapped SQLite pages for a pure selected place; keeps album membership authoritative."""
    catalog = service.catalog
    favorites_revision = _favorites_revision(catalog) if favorites_only else None
    base = _person_authority_base(catalog, request)
    if filter_exclusion_smart_id is not None:
        exclusion_sql = (
            "NOT EXISTS (SELECT 1 FROM photo_smart_exclusions AS pse "
            "WHERE pse.smart_id=? AND pse.asset_id=a.asset_id)"
        )
        if additional_condition_sql is None:
            additional_condition_sql = exclusion_sql
            additional_condition_parameters = (int(filter_exclusion_smart_id),)
        else:
            additional_condition_sql = f"({additional_condition_sql}) AND ({exclusion_sql})"
            additional_condition_parameters += (int(filter_exclusion_smart_id),)
        time_identity = (*time_identity, "smart_exclusions", int(filter_exclusion_smart_id))
    scope = SearchScope.build(
        source_id=request.source_id,
        availability=request.availability,
        place_ids=request.place_ids,
        include_descendants=request.include_descendants,
        place_state=request.place_state,
        person_ids=base.canonical_person_ids,
        person_match=request.person_match,
        capture=request.capture_range,
        media_type=request.media_type, video_codec=request.video_codec,
        duration_min_ms=request.duration_min_ms, duration_max_ms=request.duration_max_ms,
        resolution=request.resolution,
        album_asset_ids=None,
        album_membership_sql=membership_sql,
        album_membership_parameters=membership_parameters,
        additional_condition_sql=additional_condition_sql,
        additional_condition_parameters=additional_condition_parameters,
        collection_id=None if person_collection is None else person_collection["collection_id"],
        favorites_only=favorites_only,
    )
    filter_payload = json.dumps({"retrieval_mode": request.retrieval_mode, "source_id": request.source_id, "availability": request.availability, "place_ids": list(request.place_ids), "include_descendants": request.include_descendants, "place_state": request.place_state, "person_ids": list(scope.person_ids), "person_match": request.person_match, "capture_from": request.capture_from, "capture_to_exclusive": request.capture_to_exclusive, "page_size": request.page_size, "person_collection": person_collection, "time_identity": list(time_identity), "favorites_only": bool(favorites_only), "media_type": request.media_type, "video_codec": request.video_codec, "duration_min_ms": request.duration_min_ms, "duration_max_ms": request.duration_max_ms, "resolution": request.resolution}, sort_keys=True, separators=(",", ":"))
    filter_fingerprint = hashlib.sha256(filter_payload.encode("utf-8")).hexdigest()
    revisions = (collection["catalog_filter_revision"], collection["suggestion_revision"], collection["package_revision"], kind, key, filter_fingerprint, None if person_collection is None else person_collection["instance_token"], None if person_collection is None else person_collection["revision"], favorites_revision)
    session_id = f"place-album:{kind}:{key}"
    if order not in {"asset_id", "capture_desc", "effective_desc"}:
        raise ApiError("VALIDATION_ERROR", "unsupported filter ordering")
    capture_after = None
    if order in {"capture_desc", "effective_desc"}:
        if request.cursor is not None:
            raise ApiError(INVALID_CURSOR, "the capture cursor does not match this search", status=409)
        if capture_position is not None:
            if (len(capture_position) != len(revisions) + 3
                    or capture_position[:len(revisions)] != list(revisions)):
                raise ApiError(CATALOG_FILTER_REVISION_STALE,
                               "the place scope changed; restart the smart collection page", status=409)
            capture_after = capture_position[len(revisions):]
            if (any(isinstance(value, bool) or not isinstance(value, int) for value in capture_after)
                    or capture_after[0] not in (0, 1) or capture_after[1] < 0
                    or capture_after[2] < 1):
                raise ApiError(INVALID_CURSOR, "the capture cursor does not match this search", status=409)
        start = 0
    elif asset_window is not None:
        forward, backward, first_anchor, last_anchor, window_limit = asset_window
        selected = forward or backward or first_anchor or last_anchor
        start = place_albums._decode(selected, revisions) if selected else 0
    elif request.cursor is not None:
        if request.search_session_id != session_id:
            raise ApiError(INVALID_CURSOR, "the place album cursor does not match this search")
        _require_favorites_cursor_revision(request.cursor, favorites_revision)
        start = place_albums._decode(request.cursor, revisions)
    else:
        start = 0
    where, params = scope_condition(catalog.connection, scope)
    navigation_data = _filter_date_navigation(catalog, where, tuple(params), navigation, revisions) if navigation else None
    if navigation_data and "position" in navigation_data:
        capture_after = navigation_data["position"]
        capture_inclusive = True
    total = (int(catalog.read_one(f"SELECT COUNT(*) AS value FROM assets AS a WHERE {where}", tuple(params))["value"])
             if include_statistics else None)
    row_limit = (int(asset_window[4]) if asset_window is not None else
                 int(capture_limit) if order in {"capture_desc", "effective_desc"} and capture_limit is not None else int(request.page_size))
    reverse_window = bool(asset_window and (asset_window[1] is not None or asset_window[3] is not None))
    inclusive_window = bool(asset_window and (asset_window[2] is not None or asset_window[3] is not None))
    rows = ([] if navigation and (navigation[1] or ((navigation[0] is not None or (len(navigation) > 3 and navigation[3] is not None)) and navigation_data.get("seek_asset_id") is None)) else (_filter_effective_desc_rows if order == "effective_desc" else _filter_capture_desc_rows)(catalog, where, tuple(params), limit=row_limit,
                                      position=capture_after, reverse=capture_reverse, inclusive=capture_inclusive)
            if order in {"capture_desc", "effective_desc"} else catalog.read_all(
                f"SELECT a.asset_id,NULL AS capture_sort FROM assets AS a WHERE ({where}) AND a.asset_id"
                + ("<=" if reverse_window and inclusive_window else "<" if reverse_window else ">=" if inclusive_window else ">")
                + "? ORDER BY a.asset_id " + ("DESC" if reverse_window else "ASC") + " LIMIT ?",
                (*params, int(start), row_limit + 1),
            ))
    page = rows[:row_limit]
    if (order in {"capture_desc", "effective_desc"} and capture_reverse) or reverse_window:
        page.reverse()
    _finish_filter_position_metadata(catalog, navigation_data, page)
    offset = int(catalog.read_one(
        f"SELECT COUNT(*) AS n FROM assets AS a WHERE ({where}) AND a.asset_id<=?",
        (*params, int(start)),
    )["n"]) if start and include_statistics and order == "asset_id" else 0
    from photo_search.places.timeline import selected_members_sql

    _, _, current_revisions = selected_members_sql(
        catalog, service.data_root, kind=kind, key=key,
    )
    if (
        current_revisions["catalog_filter_revision"],
        current_revisions["suggestion_revision"],
        current_revisions["package_revision"],
    ) != revisions[:3]:
        raise ApiError(CATALOG_FILTER_REVISION_STALE, "the place album changed; reload the search", status=409)
    _verify_favorites_revision(catalog, favorites_revision)
    if asset_window is not None and page:
        offset = int(catalog.read_one(
            f"SELECT COUNT(*) AS value FROM assets AS a WHERE ({where}) AND a.asset_id<?",
            (*params, int(page[0]["asset_id"])),
        )["value"])
    has_more = len(rows) > len(page)
    next_offset = int(page[-1]["asset_id"]) if page else start
    token = place_albums._token(next_offset, revisions) if has_more and order == "asset_id" else None
    ids = [int(row["asset_id"]) for row in page]
    hits = [{"asset_id": asset_id, "rank": offset + index + 1, "score": None, "matched_by": {"filter": offset + index + 1}, "hit_reason": "FILTER_ONLY", "matched_text": [], "semantic_ready": False} for index, asset_id in enumerate(ids)]
    _attach_video_hit_facts(catalog, hits)
    result = {
        "contract_version": "p2-contracts.v1", "request_id": request.request_id,
        "retrieval_mode": request.retrieval_mode,
        "search_session_id": session_id, "profile_id": None, "image_generation_id": None,
        "space_id": None, "dimension": None,
        "catalog_filter_revision": int(collection["catalog_filter_revision"]),
        "suggestion_revision": int(collection["suggestion_revision"]), "fusion_config": {},
        "query": None,
        "filters": {"source_id": request.source_id, "availability": request.availability,
                    "place_ids": [int(value) for value in request.place_ids],
                    "include_descendants": request.include_descendants, "place_state": request.place_state,
                    "person_ids": list(scope.person_ids), "person_match": scope.person_match,
                    "capture_from": request.capture_from, "capture_to_exclusive": request.capture_to_exclusive,
                    "catalog_filter_revision": int(collection["catalog_filter_revision"]),
                    "suggestion_revision": int(collection["suggestion_revision"]),
                    "person_collection": person_collection},
        "hits": hits, "page_size": int(request.page_size), "page_offset": offset,
        "next_cursor": token, "has_more": has_more, "total_candidates": total,
        "candidates_truncated": False,
        "channels": {"fts": {"engaged": False, "candidates": 0, "truncated": False},
                     "vector": {"engaged": False, "candidates": 0, "scan_truncated": False},
                     "authoritative": {"total": total, "listed": len(ids), "truncated": False, "order": "asset_id"}},
        "pending_semantic": None,
        "search_projection": _projection_block(catalog, match=None, catch_up=None),
        "rerank_state": "NOT_REQUESTED", "reranked": None, "state": "OK",
        "place_scope": place_block, "collection_scope": person_collection,
        "original_query": original_query, "content_query": None,
    }
    if order == "asset_id" and ids:
        result["filter_start_cursor"] = place_albums._token(ids[0], revisions)
    if asset_window is not None:
        result["start_cursor"] = place_albums._token(ids[0], revisions) if ids else None
        result["end_cursor"] = place_albums._token(ids[-1], revisions) if ids else None
        result["next_cursor"] = result["end_cursor"] if has_more and not reverse_window else None
    if order in {"capture_desc", "effective_desc"}:
        def position_for(row: Any) -> list[Any] | None:
            return ([*revisions, int(row["capture_sort"] is not None), int(row["capture_sort"] or 0),
                     int(row["asset_id"])] if row is not None else None)
        first, last = (page[0], page[-1]) if page else (None, None)
        result["smart_capture_position"] = position_for(first if capture_reverse else last) if has_more else None
        result["smart_capture_start"] = position_for(first)
        result["smart_capture_end"] = position_for(last)
        result["navigation_scope"] = hashlib.sha256(json.dumps(revisions, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
    if navigation_data is not None:
        result.update({key: value for key, value in navigation_data.items() if key != "position"})
    _attach_favorites_echo(result, favorites_only=favorites_only, favorites_revision=favorites_revision)
    return result


#: The multipart fields ``POST /search/image`` defines. ``text`` is deliberately absent: an
#: uploaded image has no text, and accepting one would let a caller mix two query kinds
#: under a single ranking.
_IMAGE_FORM_FIELDS = frozenset(
    {
        "request_id",
        "contract_version",
        "profile_id",
        "space_id",
        "image_generation_id",
        "dimension",
        "source_id",
        "availability",
        "place_ids",
        "include_descendants",
        "place_state",
        "top_k",
        "page_size",
        "search_session_id",
        "cursor",
        "media_type", "video_codec", "duration_min_ms", "duration_max_ms", "resolution",
    }
)
_IMAGE_TEXT_FIELDS = (
    "contract_version",
    "profile_id",
    "space_id",
    "image_generation_id",
    "availability",
    "place_state",
    "search_session_id",
    "cursor",
    "media_type", "video_codec", "resolution",
)
_IMAGE_INT_FIELDS = ("dimension", "source_id", "top_k", "page_size", "duration_min_ms", "duration_max_ms")


@router.post(
    "/search/image",
    response_model=ImageSearchResultModel,
    response_model_exclude_unset=True,
    summary="Find similar photos for one uploaded image",
)
async def post_search_image(request: Request, include_locations: bool = False) -> dict[str, Any]:
    """Search with one uploaded image, reusing the frozen binding and ranking path.

    The upload is validated against the architecture §10.3 hard bounds (byte ceiling, pixel
    ceiling, format allow-list, decode time) and its temporary file is removed before the
    response is sent, on the success and the failure path alike. The image never becomes an
    asset: no ``assets`` row, no index row, no search document and no feedback row is written
    for it, and the returned page is produced by the very same retrieval, RRF and
    authoritative re-check that serves a text query.
    """
    context = context_of(request)
    body = await _read_bounded_body(request, limit=DEFAULT_LIMITS.max_body_bytes)
    catalog = context.service().catalog
    result = await _disconnectable_search(request, _search_image_worker, body,
        content_type=request.headers.get("content-type"), context=context)
    if isinstance(result, Response):
        return result
    return await run_catalog_read(catalog, _search_page_locations, result) if include_locations else result


@router.post(
    "/search/by-asset",
    response_model=SimilarAssetSearchResultModel,
    response_model_exclude_unset=True,
    summary="Find similar photos from one asset's confirmed embedding",
)
async def post_search_by_asset(
    request: Request, payload: SimilarAssetSearchRequestModel, include_locations: bool = False,
) -> dict[str, Any]:
    context = context_of(request)
    service = context.service()
    result = await _disconnectable_search(
        request, _search_by_asset_worker, payload.model_dump(), context=context,
    )
    if isinstance(result, Response):
        return result
    return await run_catalog_read(service.catalog, _search_page_locations, result) if include_locations else result


@router.post(
    "/search/by-asset/validate",
    response_model=AssetQuerySessionValidationModel,
    summary="Validate a frozen asset-image search session without paging",
)
async def post_validate_search_by_asset(
    request: Request, payload: SimilarAssetSearchSessionValidationRequestModel
) -> dict[str, Any]:
    context = context_of(request)
    service = context.service()
    return await run_catalog_search(
        service.catalog, _validate_search_by_asset_worker, payload.model_dump(), context=context,
    )


def _search_by_asset_worker(
    catalog: Any, payload: Mapping[str, Any], *, context: ApiContext,
    validate_only: bool = False,
) -> dict[str, Any]:
    """Read one current confirmed embedding, then reuse the ordinary frozen search path."""
    asset_id = int(payload["asset_id"])
    envelope = SearchRequest.from_envelope({
        "contract_version": str(payload.get("contract_version") or CONTRACT_VERSION),
        "request_id": str(payload["request_id"]),
        "retrieval_mode": "combined",
        "top_k": int(payload["top_k"]),
        "page_size": int(payload["page_size"]),
        **({} if payload.get("search_session_id") is None else {
            "search_session_id": str(payload["search_session_id"])
        }),
        **({} if payload.get("cursor") is None else {"cursor": str(payload["cursor"])}),
    })
    profile = _resolve_profile(catalog, envelope)
    if profile is None:
        raise ApiError(
            "SEARCH_PROFILE_REQUIRED",
            "相似照片搜索需要已启用且可用的图像搜索 Profile",
            status=409,
            details={"reason": "SEARCH_PROFILE_REQUIRED"},
        )
    envelope = replace(envelope, profile_id=profile.profile_id)
    binding = resolve_request_binding(catalog, envelope)
    if binding is None:
        raise ApiError(
            "SEARCH_PROFILE_REQUIRED",
            "相似照片搜索需要已启用且可用的图像搜索 Profile",
            status=409,
            details={"reason": "SEARCH_PROFILE_REQUIRED"},
        )

    row = catalog.read_one(
        "SELECT a.sha256 AS asset_sha256, e.artifact_id, e.space_id AS entry_space_id, "
        "e.generation_id AS entry_generation_id, ar.*, g.state AS generation_state, "
        "g.is_active AS generation_is_active, "
        "(SELECT f.relative_path FROM file_locations f WHERE f.asset_id = a.asset_id "
        "ORDER BY CASE f.availability WHEN 'PRESENT' THEN 0 ELSE 1 END, f.location_id LIMIT 1) "
        "AS relative_path "
        "FROM assets a JOIN index_entries e ON e.asset_id = a.asset_id "
        "JOIN artifacts ar ON ar.artifact_id = e.artifact_id "
        "JOIN index_generations g ON g.generation_id = e.generation_id "
        "WHERE a.asset_id = ? AND a.state = 'ACTIVE' AND e.space_id = ? "
        "AND e.generation_id = ? AND e.state = 'CONFIRMED' "
        "AND ar.input_revision = a.sha256 AND ar.artifact_type = 'embedding' "
        "AND ar.lifecycle_state = 'PUBLISHED' AND ar.processor_id = ? "
        "AND ar.space_id = ? AND ar.dimension = ? "
        "AND g.state = 'READY' AND g.is_active = 1 AND g.space_id = ? "
        "AND g.dimension = ? AND g.processor_id = ?",
        (asset_id, binding.space_id, binding.generation_id, binding.processor_id,
         binding.space_id, binding.dimension, binding.space_id, binding.dimension,
         binding.processor_id),
    )
    if row is None:
        exists = catalog.read_one(
            "SELECT 1 FROM assets WHERE asset_id = ? AND state = 'ACTIVE'", (asset_id,)
        )
        raise ApiError(
            "ASSET_QUERY_VECTOR_UNAVAILABLE",
            "当前照片没有可用于相似搜索的已确认有效向量",
            status=404 if exists is None else 409,
            details={"reason": "ASSET_NOT_FOUND" if exists is None else "VECTOR_UNAVAILABLE",
                     "asset_id": asset_id},
        )

    identity = "asset:{}:{}:{}:{}:{}:{}:{}".format(
        asset_id, str(row["asset_sha256"]), str(row["artifact_id"]),
        str(row["checksum_sha256"]), str(binding.generation_id),
        str(binding.space_id), str(profile.profile_id),
    )
    vector = None
    if envelope.cursor is None and not validate_only:
        from photo_search.artifacts.store import ArtifactStore

        try:
            artifact_bytes = ArtifactStore.open(catalog.data_root).read(row)
            vector_payload = json.loads(artifact_bytes.decode("utf-8"))
        except CatalogError as error:
            raise ApiError(
                "ASSET_QUERY_VECTOR_INVALID",
                "照片的已发布向量 artifact 缺失或校验失败",
                status=409,
                details={"reason": "ARTIFACT_CORRUPT", "asset_id": asset_id},
            ) from error
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
            raise ApiError(
                "ASSET_QUERY_VECTOR_INVALID",
                "照片的已发布向量 artifact 无法读取或解析",
                status=409,
                details={"reason": "ARTIFACT_CORRUPT", "asset_id": asset_id},
            ) from error
        if not isinstance(vector_payload, dict) or set(vector_payload) != {"vector"}:
            raise ApiError(
                "ASSET_QUERY_VECTOR_INVALID",
                "照片的向量 artifact 格式无效",
                status=409,
                details={"reason": "ARTIFACT_CORRUPT", "asset_id": asset_id},
            )
        vector = checked_query_vector(vector_payload["vector"], dimension=int(binding.dimension))

    result = search_request(
        catalog,
        envelope,
        sessions=context.search_sessions,
        query_vector=vector,
        query_identity=identity,
        additional_condition_sql="a.asset_id <> ?",
        additional_condition_parameters=(asset_id,),
        session_extra={"asset_query_id": asset_id, "asset_query_identity": identity,
                       "asset_query_top_k": int(envelope.top_k), "asset_query_page_size": int(envelope.page_size)},
        validate_session_only=validate_only,
    )
    if validate_only:
        return {"valid": True, "asset_id": asset_id,
                "search_session_id": envelope.search_session_id}
    relative_path = str(row["relative_path"] or "")
    filename = safe_display_filename(relative_path, f"asset-{asset_id}")
    cache = MediaCache.open(catalog.data_root)
    thumb_state = media_state(catalog, cache, asset_id, THUMBNAIL)
    thumbnail_url = None
    if thumb_state.get("state") == MEDIA_STATE_READY:
        thumbnail_url = f"/api/v1/assets/{asset_id}/thumbnail"
    result["asset_query"] = {
        "asset_id": asset_id,
        "filename": filename,
        "thumbnail_url": thumbnail_url,
    }
    return result


def _validate_search_by_asset_worker(
    catalog: Any, payload: Mapping[str, Any], *, context: ApiContext
) -> dict[str, Any]:
    return _search_by_asset_worker(catalog, payload, context=context, validate_only=True)


def _search_image_worker(
    catalog: Any, body: bytes, *, content_type: str | None, context: ApiContext,
) -> dict[str, Any]:
    form = parse_multipart_form(
        content_type,
        body,
        max_body_bytes=DEFAULT_LIMITS.max_body_bytes,
    )
    unexpected_files = sorted(set(form.files) - {"image"})
    if unexpected_files:
        raise search_fail("this endpoint does not define those multipart fields", fields=unexpected_files)
    upload = form.files.get("image")
    if upload is None:
        raise search_fail(
            "the request must carry one multipart file field named image", field="image"
        )
    envelope = _image_search_request(form.fields)
    binding = resolve_request_binding(catalog, envelope)
    if binding is None:
        raise search_fail(
            "an image query needs a bound space_id, image_generation_id and dimension "
            "(or an activated search profile)",
            field="profile_id",
        )
    intent = context.search_model_intent() if envelope.cursor is None else nullcontext()
    with intent:
        encoder = image_encoder_of(context.query_encoder())
        facts, vector = _prepare_upload(
            catalog,
            upload.payload,
            encoder,
            str(binding.space_id),
            int(binding.dimension),
            envelope.cursor is not None,
            cache_identity=(str(binding.processor_id), str(binding.generation_id)),
        )
    if vector is None and envelope.cursor is None:
        # No image tower in this process (ADR-0003 §7). The text channel is *not* used as a
        # stand-in: "no image encoder" and "nothing looked similar" must stay different.
        raise CatalogError(
            RUNTIME_CAPABILITY_UNAVAILABLE,
            "this process has no image encoder for the bound embedding space",
            details={
                "reason": "IMAGE_ENCODER_UNAVAILABLE",
                "generation_id": binding.generation_id,
                "space_id": binding.space_id,
            },
        )
    result = search_request(
        catalog,
        envelope,
        sessions=context.search_sessions,
        query_vector=vector,
        query_identity=image_query_identity(facts),
    )
    result["image_query"] = facts.to_envelope(limits=DEFAULT_LIMITS)
    return result


def _image_search_request(fields: Mapping[str, str]) -> SearchRequest:
    """The frozen ``SearchRequest`` one multipart image query declares, or a 422.

    The multipart fields are converted into the *same* envelope a JSON caller sends, so the
    frozen shape (closed keys, bounds, the all-or-nothing binding triple) is enforced once,
    by :meth:`SearchRequest.from_envelope`, instead of by a second set of rules here.
    """
    unexpected = sorted(set(str(name) for name in fields) - _IMAGE_FORM_FIELDS)
    if unexpected:
        raise search_fail(
            "this endpoint does not define those multipart fields", fields=unexpected
        )
    body: dict[str, Any] = {
        "contract_version": str(fields.get("contract_version") or CONTRACT_VERSION),
        "request_id": str(fields.get("request_id") or ""),
    }
    for name in _IMAGE_TEXT_FIELDS:
        if name in ("contract_version",):
            continue
        value = fields.get(name)
        if value:
            body[name] = str(value)
    for name in _IMAGE_INT_FIELDS:
        if name in fields:
            body[name] = _form_integer(fields[name], field=name)
    if "include_descendants" in fields:
        body["include_descendants"] = _form_boolean(
            fields["include_descendants"], field="include_descendants"
        )
    if "place_ids" in fields:
        body["place_ids"] = _form_integer_list(fields["place_ids"], field="place_ids")
    return SearchRequest.from_envelope(body)


def _form_integer(value: str, *, field: str) -> int:
    text = str(value).strip()
    try:
        return int(text)
    except ValueError as error:
        raise search_fail(f"{field} must be an integer", field=field) from error


def _form_integer_list(value: str, *, field: str) -> list[int]:
    text = str(value).strip()
    if not text:
        return []
    return [_form_integer(part, field=field) for part in text.split(",") if part.strip() != ""]


def _form_boolean(value: str, *, field: str) -> bool:
    text = str(value).strip().lower()
    if text in ("true", "1"):
        return True
    if text in ("false", "0"):
        return False
    raise search_fail(f"{field} must be true or false", field=field)


def _prepare_upload(
    catalog: Any,
    payload: bytes,
    encoder: Any,
    space_id: str,
    dimension: int,
    continuation: bool,
    cache_identity: tuple[str, ...] = (),
) -> tuple[UploadedImage, list[float] | None]:
    """Validate one upload in its temporary directory and encode it when needed.

    Runs off the event loop. The temporary directory is created and removed inside
    :func:`stage_upload`, so this function cannot leak one whatever it raises.
    """
    with stage_upload(payload, limits=DEFAULT_LIMITS) as staged:
        check_search_cancelled(catalog)
        vector: list[float] | None = None
        if encoder is not None and not continuation:
            spec = encoder.spec()
            key = ("image", image_query_identity(staged.facts), str(space_id), int(dimension), *cache_identity,
                   getattr(spec, "config_hash", None), getattr(spec, "spec_revision", None),
                   getattr(spec, "runtime_package_id", None))
            cache_read = getattr(encoder, "cached_query_vector", None)
            cache_write = getattr(encoder, "remember_query_vector", None)
            if callable(cache_read) and callable(cache_write):
                check_encoder_binding(spec, space_id=str(space_id), dimension=int(dimension))
                vector = cache_read(key)
            if vector is None:
                check_search_cancelled(catalog)
                vector = encode_image_query(
                    encoder, staged.path, space_id=str(space_id), dimension=int(dimension)
                )
                check_search_cancelled(catalog)
                if callable(cache_write):
                    cache_write(key, vector)
        return staged.facts, vector


async def _read_bounded_body(request: Request, *, limit: int) -> bytes:
    """Read the request body with a hard ceiling, whatever ``Content-Length`` claims."""
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > int(limit):
                raise CatalogError(
                    UPLOAD_TOO_LARGE,
                    "the uploaded image is larger than this build accepts",
                    details={"byte_size": int(declared), "max_bytes": int(limit)},
                )
        except ValueError:
            # A malformed length is not trusted either way; the read ceiling below decides.
            pass
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > int(limit):
            raise CatalogError(
                UPLOAD_TOO_LARGE,
                "the uploaded image is larger than this build accepts",
                details={"byte_size": int(total), "max_bytes": int(limit)},
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post(
    "/search/feedback",
    response_model=FeedbackResponseModel,
    status_code=201,
    summary="Record one explicit relevance verdict (idempotent by request_id)",
)
async def post_search_feedback(
    request: Request, payload: FeedbackRequestModel
) -> Response:
    """Store one verdict and answer ``201``; an identical replay answers ``200``.

    The verdict is an audit fact: it never hides an asset, never changes the authoritative
    place/person filters and never feeds back into ranking in this phase. A repeated
    ``request_id`` with the same payload returns the recorded row; a repeated
    ``request_id`` with a different payload is a structured 409 and writes nothing.
    """
    envelope = FeedbackRequest.from_envelope(payload.model_dump())
    result = submit_feedback(service_of(request).catalog, envelope)
    return JSONResponse(
        status_code=200 if bool(result.get("replayed")) else 201, content=result
    )


@router.get(
    "/search/feedback",
    response_model=FeedbackListResponseModel,
    summary="Paged, read-only view of the recorded relevance verdicts",
)
async def get_search_feedback(
    request: Request, limit: int | None = None, cursor: str | None = None
) -> dict[str, Any]:
    """The audit view of the feedback log: its own fields, keyset paged, nothing else."""
    return list_feedback(
        service_of(request).catalog, limit=feedback_limit(limit), cursor=cursor
    )


@router.get(
    "/search-profile",
    response_model=SearchProfileResponse,
    summary="The activated search profile (read-only; profile_id is null when unset)",
)
async def get_search_profile(request: Request) -> dict[str, Any]:
    return profile_projection(service_of(request).catalog)


@router.get(
    "/embedding-management/status",
    summary="Lightweight installed and active semantic model status",
)
async def get_embedding_management_status(request: Request) -> dict[str, Any]:
    """Read model identity and catalog metadata without loading a model."""
    from photo_search.models.embedding.management import (
        embedding_management_status as read_status,
    )

    context = context_of(request)
    result = read_status(context.settings.data_root)
    from photo_search.models.first_run import status as first_run_status

    result["first_run_models"] = first_run_status(context.settings.data_root)
    result["candidate_task"] = context.embedding_candidate_manager().status()
    from photo_search.models.embedding.offline_transition import transition_status

    result["offline_transition"] = transition_status(context.settings.data_root)
    return result


@router.get("/embedding-management/task-progress", summary="Read candidate build progress only")
async def get_embedding_task_progress(request: Request) -> dict[str, Any]:
    """Return persisted task progress without aggregating catalog entries."""
    task = context_of(request).embedding_candidate_manager().status(refresh_counts=False)
    return {"candidate_task": task}


@router.post("/embedding-management/providers/{provider_id}/candidate-build")
async def start_embedding_candidate_build(request: Request, provider_id: str) -> dict[str, Any]:
    payload = await request.json()
    if not isinstance(payload, dict):
        raise ApiError("VALIDATION_ERROR", "request body must be an object")
    manager = context_of(request).embedding_candidate_manager()
    return manager.start(
        provider_id,
        str(payload.get("request_id") or ""),
        exclusive_confirmed=payload.get("exclusive_model_use_confirmed") is True,
    )


@router.post("/embedding-management/tasks/{task_id}/pause")
async def pause_embedding_candidate_build(request: Request, task_id: str) -> dict[str, Any]:
    return context_of(request).embedding_candidate_manager().pause(task_id)


@router.post("/embedding-management/tasks/{task_id}/resume")
async def resume_embedding_candidate_build(request: Request, task_id: str) -> dict[str, Any]:
    return context_of(request).embedding_candidate_manager().resume(task_id)


@router.post("/embedding-management/providers/{provider_id}/check")
async def check_embedding_provider(request: Request, provider_id: str) -> dict[str, Any]:
    """Run the explicit, full candidate coverage/artifact/Lance selection check."""
    context = context_of(request)
    root = str(Path(context.settings.data_root).resolve()).casefold()
    key = (id(asyncio.get_running_loop()), root, str(provider_id))
    task = _embedding_provider_check_tasks.get(key)
    if task is None or task.done():
        task = asyncio.create_task(asyncio.to_thread(_embedding_provider_check_sync, context, str(provider_id)))
        _embedding_provider_check_tasks[key] = task

        def discard(completed: asyncio.Task[dict[str, Any]]) -> None:
            if _embedding_provider_check_tasks.get(key) is completed:
                _embedding_provider_check_tasks.pop(key, None)

        task.add_done_callback(discard)
    return await asyncio.shield(task)


def _embedding_provider_check_sync(context: ApiContext, provider_id: str) -> dict[str, Any]:
    """Deep check on a worker thread with a connection created and closed on that thread."""
    from photo_search.artifacts.store import ArtifactStore, generation_id_for
    from photo_search.catalog.errors import CatalogError
    from photo_search.config import catalog_db_path, vectors_dir
    from photo_search.indexing import selection as selection_module
    from photo_search.models.embedding.registry import registry_for
    from photo_search.search import profile as profile_module

    data_root = context.settings.data_root
    entry = registry_for(data_root).require_installed(provider_id)
    generation_id = generation_id_for(entry.identity.space_id, entry.identity.processor_id)
    database = Path(catalog_db_path(data_root))
    try:
        connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            row = connection.execute(
                "SELECT 1 FROM index_generations WHERE generation_id=?", (generation_id,)
            ).fetchone()
            if row is None:
                return {"status": "not_ready", "provider_id": provider_id,
                        "reason": "NO_GENERATION", "switch_eligible": False}
            store = ArtifactStore.open(data_root)
            report, lance = selection_module.selection_report(
                connection,
                store,
                generation_id=generation_id,
                space_id=str(entry.identity.space_id),
                processor_id=str(entry.identity.processor_id),
                vectors_root=vectors_dir(data_root),
                verify_artifact_bytes=True,
            )
            gate_error = None
            try:
                selection_module.require_selection_ready(report, lance=lance)
            except CatalogError as error:
                gate_error = error.as_dict()
            profile = connection.execute(
                "SELECT * FROM search_profiles WHERE image_generation_id=? "
                "ORDER BY created_at DESC LIMIT 1",
                (generation_id,),
            ).fetchone()
            profile_binding_error = None
            if profile is not None:
                bound_profile = profile_module.SearchProfile.from_row(profile)
                if (
                    str(bound_profile.space_id) != str(entry.identity.space_id)
                    or str(bound_profile.embedding_processor_id)
                    != str(entry.identity.processor_id)
                ):
                    profile_binding_error = CatalogError(
                        "PROFILE_GENERATION_MISMATCH",
                        "the candidate profile does not bind the installed provider generation",
                        details={
                            "reason": "CANDIDATE_PROFILE_BINDING_MISMATCH",
                            "profile_id": str(bound_profile.profile_id),
                            "profile_space_id": str(bound_profile.space_id),
                            "candidate_space_id": str(entry.identity.space_id),
                            "profile_processor_id": str(bound_profile.embedding_processor_id),
                            "candidate_processor_id": str(entry.identity.processor_id),
                        },
                    ).as_dict()
                else:
                    try:
                        profile_module.resolve_profile_binding(
                            None, bound_profile, connection=connection
                        )
                    except CatalogError as error:
                        profile_binding_error = error.as_dict()
            if profile_binding_error is not None:
                gate_error = profile_binding_error
            eligible = bool(entry.installed and profile and gate_error is None)
            return {
                "status": "ok",
                "provider_id": provider_id,
                "generation_id": generation_id,
                "profile_id": None if profile is None else str(profile["profile_id"]),
                "coverage": report.to_dict(),
                "lance": lance,
                "switch_eligible": eligible,
                "selection_error": gate_error,
            }
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise CatalogError("CATALOG_UNREADABLE", "the catalog could not be read for selection checking") from error


@router.post("/embedding-management/providers/{provider_id}/isolate-orphan")
async def schedule_orphan_vector_isolation(request: Request, provider_id: str) -> dict[str, Any]:
    payload = await request.json()
    if not isinstance(payload, dict) or payload.get("confirmed") is not True:
        raise ApiError("VALIDATION_ERROR", "confirm the separately scheduled orphan isolation")
    from photo_search.models.embedding.offline_transition import schedule_orphan_isolation

    try:
        return schedule_orphan_isolation(
            context_of(request).settings.data_root,
            provider_id=provider_id,
            request_id=str(payload.get("request_id") or ""),
        )
    except ValueError as error:
        raise ApiError("VALIDATION_ERROR", str(error)) from error


@router.post("/embedding-management/providers/{provider_id}/switch")
async def schedule_embedding_profile_switch(request: Request, provider_id: str) -> dict[str, Any]:
    payload = await request.json()
    if not isinstance(payload, dict):
        raise ApiError("VALIDATION_ERROR", "request body must be an object")
    check = await check_embedding_provider(request, provider_id)
    profile_id = str(payload.get("profile_id") or "")
    if not check.get("switch_eligible") or profile_id != str(check.get("profile_id") or ""):
        selection_error = check.get("selection_error")
        error_code = (
            str(selection_error.get("code"))
            if isinstance(selection_error, dict) and selection_error.get("code")
            else "SELECTION_COVERAGE_INCOMPLETE"
        )
        raise CatalogError(
            error_code,
            "the candidate did not pass the current selection check",
            details={"selection_error": selection_error, "reason": check.get("reason")},
        )
    from photo_search.models.embedding.offline_transition import schedule_profile_switch

    try:
        return schedule_profile_switch(
            context_of(request).settings.data_root,
            provider_id=provider_id,
            profile_id=profile_id,
            request_id=str(payload.get("request_id") or ""),
            confirmed=payload.get("confirmed") is True,
        )
    except ValueError as error:
        raise ApiError("VALIDATION_ERROR", str(error)) from error


@router.delete("/embedding-management/offline-transition")
async def cancel_embedding_offline_transition(request: Request) -> dict[str, Any]:
    from photo_search.models.embedding.offline_transition import cancel_transition

    return cancel_transition(context_of(request).settings.data_root)


@router.post(
    "/search-profile/activate",
    response_model=SearchProfileActivationResponse,
    summary="Activate one immutable search profile, atomically and idempotently",
)
async def activate_search_profile(
    request: Request, payload: SearchProfileActivateRequest
) -> dict[str, Any]:
    """Verify the whole profile bundle, then move the pointer and ``is_active`` together.

    A profile whose embedding processor has no healthy, evidenced runtime, whose index
    generation is not READY or whose FTS generation this build cannot serve is refused with
    a structured 409 and **zero** writes, so no reader can ever observe a half-switched
    encoder/index pair (ADR-0003 §8/§10).
    """
    service = service_of(request)
    profile, changed, readiness = activate_profile(
        service.catalog, profile_id=payload.profile_id, now_ms=service.catalog.now_ms()
    )
    pointer = profile_projection(service.catalog)
    return {
        "contract_version": profile.to_dict()["contract_version"],
        "profile_id": profile.profile_id,
        "image_generation_id": profile.image_generation_id,
        "space_id": profile.space_id,
        "fts_generation_id": profile.fts_generation_id,
        "updated_at": int(pointer["updated_at"]),
        "changed": bool(changed),
        "state": "ACTIVE" if changed else "ALREADY_ACTIVE",
        "readiness": readiness,
    }


__all__ = ["APP_VERSION", "context_of", "router", "service_of"]

@router.get("/folders", summary="Registered immediate folders")
async def list_registered_folders(request: Request, source_id: int = Query(ge=1, le=9223372036854775807),
                                  path: str = Query(default="", max_length=4096),
                                  cursor: str | None = Query(default=None, max_length=65536),
                                  limit: int = Query(default=50, ge=1, le=60)) -> dict[str, Any]:
    from photo_search.api import folders
    return await run_catalog_read(service_of(request).catalog, folders.folder_page,
                                  source_id=source_id, path=path, cursor=cursor, limit=limit)


@router.get("/assets/{asset_id}/folders", summary="Registered present asset folders")
async def list_asset_folders(request: Request, asset_id: int) -> dict[str, Any]:
    from photo_search.api import folders
    if not 1 <= asset_id <= 9223372036854775807:
        raise ApiError(VALIDATION_ERROR, "无效的照片编号", status=422)
    return await run_catalog_read(service_of(request).catalog, folders.asset_folders, asset_id=asset_id)
