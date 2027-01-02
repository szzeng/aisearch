"""Per-application state: settings, session store, catalog service and scan runner.

``create_app`` must not touch the disk, so every resource here is opened lazily and a
*failed* open is deliberately not cached: a database that is momentarily too new, locked
or unreadable has to be re-checked on the next request instead of poisoning the process.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import threading
import time
from collections.abc import Callable
from contextlib import nullcontext
from typing import Any

from photo_search.api.catalog_reads import SourceDetailReads
from photo_search.api.errors import Redactor
from photo_search.api.face_detail_runner import FaceDetailRunner
from photo_search.api.person_writes import (
    PERSON_WRITE_CLOSE_GRACE_SECONDS,
    PersonWriteWorker,
    person_write_busy,
)
from photo_search.api.refresher import LibraryRefresher
from photo_search.api.runner import ScanRunner
from photo_search.api.session import SessionManager
from photo_search.api.settings import ApiSettings, generate_session_token
from photo_search.ingestion.service import CatalogService
from photo_search.runtime.lease_owner import current_app_lease_owner
from photo_search.runtime.model_resource_gate import GatedEncoder, ModelResourceGate
from photo_search.runtime.resource_lifecycle import close_owned_resource
from photo_search.search.embedding import QueryEncoder
from photo_search.search.sessions import SearchSessionStore

logger = logging.getLogger("photo_search.api")


class ApiContext:
    """Everything one live application instance owns."""

    def __init__(
        self,
        settings: ApiSettings,
        *,
        service_factory: Callable[[], CatalogService] | None = None,
        runner_executor: Callable[[Any, int], Any] | None = None,
        worker_id: str | None = None,
        encoder_factory: Callable[[], QueryEncoder] | None = None,
        reranker_factory: Callable[[], Any] | None = None,
        refresher_executor: Callable[[Any, Any, Any], Any] | None = None,
        refresh_manifest_path: str | None = None,
        refresh_device: str | None = None,
        refresh_device_policy: str = "cpu_allowed",
        refresh_batch_size: int | None = None,
        refresh_enrich: bool = True,
    ) -> None:
        self.settings = settings
        token = settings.session_token or generate_session_token()
        self.sessions = SessionManager(
            token, token_source="settings" if settings.session_token else "generated"
        )
        self._service_factory = service_factory or self._default_service_factory
        self._person_write_worker: PersonWriteWorker | None = PersonWriteWorker(self._service_factory)
        self._runner_executor = runner_executor
        self._worker_id = worker_id
        #: P2-06A: search sessions are process-local by design (architecture §9.5). A
        #: restart drops them, and a continuation token then answers SEARCH_SESSION_EXPIRED.
        self.search_sessions = SearchSessionStore()
        self.source_detail_reads = SourceDetailReads()
        self._photo_export_manager: Any | None = None
        self.place_index_read_lock = asyncio.Lock()
        self.map_index_retry: tuple[tuple[str, str, int], float] | None = None
        self._photo_collection_sources: dict[str, dict[str, Any]] = {}
        self._photo_collection_sources_lock = threading.RLock()
        self._encoder_factory = encoder_factory
        self._encoder: QueryEncoder | None = None
        self._gated_encoder: QueryEncoder | None = None
        self._background_gated_encoder: QueryEncoder | None = None
        self._encoder_closing = False
        self._encoder_failure_code: str | None = None
        self._encoder_resolved = False
        self._adapter_lock = threading.RLock()
        self._encoder_close_lock = threading.Lock()
        #: P2-06B: the optional reranker adapter, injected exactly like the query encoder.
        #: This build ships none, and a request that asks for a rerank is then answered with
        #: the base page plus ``rerank_state=UNAVAILABLE`` instead of a silent no-op.
        self._reranker_factory = reranker_factory
        self._reranker: Any = None
        self._reranker_resolved = False
        self._service: CatalogService | None = None
        self._runner: ScanRunner | None = None
        self._place_cover_warmer: Any | None = None
        self._tag_worker: Any | None = None
        self._lifecycle_lock = threading.Lock()
        self._shutdown_lock = threading.Lock()
        self._closed = False
        self._shutdown_complete = threading.Event()
        self.shutdown_requested = threading.Event()
        self._lease_release_deferred = False
        self._deferred_cleanup_active = False
        self._close_running = False
        #: P4-02Y: the single background library refresh. It reuses the *same* ADR-0003 §7
        #: adapter as the query path (never a second model instance), resolves its own
        #: connection inside its worker thread, and reports through ``photo_search.refresh``.
        self._refresher_executor = refresher_executor
        self._refresh_manifest_path = refresh_manifest_path
        self._refresh_device = refresh_device
        self._refresh_device_policy = str(refresh_device_policy)
        self._refresh_batch_size = refresh_batch_size
        self._refresh_enrich = bool(refresh_enrich)
        self._refresher: LibraryRefresher | None = None
        self._face_detail_runner: FaceDetailRunner | None = None
        self._retention_cleanup_runner: Any | None = None
        self._face_detail_recovery_started = False
        self._photo_smart_refresh_runner: Any | None = None
        self._memories_cache: Any | None = None
        self._display_issue_scans: Any | None = None
        self._display_issue_scans_lock = threading.Lock()
        self._photo_events: Any | None = None
        self._data_root_lease_acquired = False
        self._smart_refresh_recovery_complete = False
        self._smart_refresh_recovery_lock = threading.Lock()
        self.model_resource_gate = ModelResourceGate()
        self._data_root_lease: Any | None = None
        self._embedding_candidate_manager: Any | None = None
        self.map_preferences_init_failed = False

    def set_data_root_lease(self, lease: Any | None) -> None:
        """Record the actual lifespan-owned data-root lease; booleans cannot stand in for it."""
        self._data_root_lease = lease

    @property
    def data_root_lease_held(self) -> bool:
        # The lifespan sets this only after it has acquired or validated the real lease. Keep
        # this opaque here so instrumented lease proxies remain usable in lifecycle tests.
        return self._data_root_lease is not None

    def embedding_candidate_manager(self) -> Any:
        if self._embedding_candidate_manager is None:
            from photo_search.models.embedding.candidate_task import CandidateBuildManager

            self._embedding_candidate_manager = CandidateBuildManager(self)
        return self._embedding_candidate_manager

    def release_query_encoder_for_candidate(self) -> None:
        """Drop the old model while the caller owns the exclusive resource gate."""
        self._close_query_encoder()

    def release_query_encoder_for_background(self) -> None:
        """Release a resident semantic worker before another model family needs GPU.

        The caller owns the shared background slot, so no new foreground encode can
        enter while shutdown runs.  A failed close leaves the original objects and a
        ``MODEL_RESOURCE_BUSY`` refusal in place, allowing the refresh to report the
        failure and a later lifecycle retry to try again.
        """
        self._close_query_encoder()

    def _close_query_encoder(self) -> None:
        with self._encoder_close_lock:
            with self._adapter_lock:
                encoder = self._encoder
                if encoder is None:
                    return
                self._encoder_closing = True
            stop = getattr(encoder, "close", None)
            try:
                if callable(stop):
                    stop()
            except BaseException:
                raise
            with self._adapter_lock:
                if self._encoder is encoder:
                    self._encoder = None
                    self._gated_encoder = None
                    self._background_gated_encoder = None
                    self._encoder_failure_code = None
                    self._encoder_resolved = False
                self._encoder_closing = False

    def _default_service_factory(self) -> CatalogService:
        return CatalogService.open(data_root=self.settings.data_root)

    def register_photo_collection_source(self, *, auth_session_id: str, payload: dict[str, Any],
                                         result: dict[str, Any], mode: str) -> str | None:
        if mode not in {"ranked_candidates", "all_filter_matches"}:
            return None
        if not result.get("search_session_id"):
            return None
        token = secrets.token_urlsafe(32)
        now = time.time_ns() // 1_000_000
        clean_payload = json.loads(json.dumps(payload, ensure_ascii=False))
        query_block = result.get("query") if isinstance(result.get("query"), dict) else {}
        value = {
            "auth_session_hash": hashlib.sha256(str(auth_session_id).encode()).hexdigest(),
            "expires_at_ms": now + 600_000,
            "mode": mode,
            "search_session_id": str(result["search_session_id"]),
            "catalog_filter_revision": result.get("catalog_filter_revision"),
            "suggestion_revision": result.get("suggestion_revision"),
            "favorites_revision": result.get("favorites_revision"),
            "search_binding": {
                "profile_id": result.get("profile_id"),
                "space_id": result.get("space_id"),
                "image_generation_id": result.get("image_generation_id"),
                "dimension": result.get("dimension"),
                "fts_generation_id": result.get("fts_generation_id") or query_block.get("fts_generation_id"),
            },
            "search_scope": result.get("search_scope"),
            "place_scope": result.get("place_scope"),
            "collection_scope": result.get("collection_scope"),
            # Keep the server-confirmed plan and execution path beside the submitted
            # request. Smart rules must not parse natural language again on refresh.
            "confirmed_execution": {
                "mode": mode,
                "retrieval_mode": clean_payload.get("retrieval_mode"),
                "content_query": result.get("content_query"),
                "intent_plan": result.get("intent_plan"),
                "filters": result.get("filters"),
            },
            "payload": clean_payload,
        }
        with self._photo_collection_sources_lock:
            for key, item in list(self._photo_collection_sources.items()):
                if int(item["expires_at_ms"]) <= now:
                    self._photo_collection_sources.pop(key, None)
            if len(self._photo_collection_sources) >= 256:
                oldest = min(self._photo_collection_sources, key=lambda key: self._photo_collection_sources[key]["expires_at_ms"])
                self._photo_collection_sources.pop(oldest, None)
            self._photo_collection_sources[token] = value
        return token

    def resolve_photo_collection_source(self, token: str, *, auth_session_id: str) -> dict[str, Any]:
        now = time.time_ns() // 1_000_000
        with self._photo_collection_sources_lock:
            value = self._photo_collection_sources.get(str(token))
            if value is None or int(value["expires_at_ms"]) <= now:
                self._photo_collection_sources.pop(str(token), None)
                raise ValueError("搜索保存凭据已过期，请重新搜索后保存")
            supplied = hashlib.sha256(str(auth_session_id).encode()).hexdigest()
            if not secrets.compare_digest(str(value["auth_session_hash"]), supplied):
                raise ValueError("搜索保存凭据不属于当前应用会话")
            return dict(value)

    # ------------------------------------------------------------------ resources
    async def run_person_write(self, operation: str, **parameters: Any) -> dict[str, Any]:
        with self._lifecycle_lock:
            if self._closed or self._person_write_worker is None:
                raise person_write_busy()
            result = self._person_write_worker.submit(operation, **parameters)
        return await asyncio.wrap_future(result)

    async def run_foreground_write(self, operation: str, **parameters: Any) -> dict[str, Any]:
        from photo_search.api.person_writes import catalog_write_busy

        with self._lifecycle_lock:
            if self._closed or self._person_write_worker is None:
                raise catalog_write_busy()
            result = self._person_write_worker.submit(operation, **parameters)
        return await asyncio.wrap_future(result)

    async def drain_person_writes(self) -> None:
        """Give the writer an asynchronous grace period before regular shutdown takes over."""
        if (worker := self._person_write_worker) is not None and (thread := worker.stop()) is not None:
            await asyncio.to_thread(thread.join, PERSON_WRITE_CLOSE_GRACE_SECONDS)

    def service(self) -> CatalogService:
        """The catalog service of the request-handling thread (opened once)."""
        if self._service is None:
            self._service = self._service_factory()
        if self._data_root_lease_acquired and not self._smart_refresh_recovery_complete:
            self._recover_smart_refreshes(self._service)
        if not self._face_detail_recovery_started:
            try:
                from photo_search.face.source_detail_batches import running_batches

                for batch_id in running_batches(self._service.catalog):
                    self.face_detail_runner().submit_batch(batch_id)
                self._face_detail_recovery_started = True
            except Exception:  # noqa: BLE001 - app startup remains available if batch recovery fails
                logger.exception("recovering source-detail face batches failed")
        return self._service

    def display_issue_scans(self) -> Any:
        with self._display_issue_scans_lock:
            if self._display_issue_scans is None:
                from photo_search.api.display_issues import DisplayIssueScans

                self._display_issue_scans = DisplayIssueScans(self.service().data_root)
            return self._display_issue_scans

    def memories_cache(self) -> Any:
        if self._memories_cache is None:
            from photo_search.api.memories import MemoriesCache
            self._memories_cache = MemoriesCache(self.service().catalog)
        return self._memories_cache

    def photo_events(self) -> Any:
        if self._photo_events is None:
            from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery
            catalog = self.service().catalog
            self._photo_events = SimpleEventDiscovery(catalog.db_path, catalog.data_root)
        return self._photo_events

    def recover_smart_refreshes_after_lock(self) -> bool:
        """Confirm exclusive data-root ownership, then recover prior-process work."""
        self._data_root_lease_acquired = True
        try:
            return self._recover_smart_refreshes(self.service())
        except Exception:  # database startup remains delayed/retryable if it is unavailable
            logger.info("smart refresh startup recovery deferred", exc_info=True)
            return False

    def _recover_smart_refreshes(self, service: Any) -> bool:
        if self._smart_refresh_recovery_complete:
            return True
        if not self._smart_refresh_recovery_lock.acquire(blocking=False):
            return False
        try:
            from photo_search.photo_smart_collections import recover_interrupted_refreshes

            recover_interrupted_refreshes(service.catalog)
            self._smart_refresh_recovery_complete = True
            return True
        except Exception:  # retry on the next service request; do not fail app startup
            logger.info("smart refresh recovery deferred", exc_info=True)
            return False
        finally:
            self._smart_refresh_recovery_lock.release()

    def recover_clock_rollback_after_lock(self) -> list[int]:
        """Expire only prior-process leases invalidated by a wall-clock rollback.

        This runs after the exclusive data-root lease has proved that this application
        owns the catalog. Normal future leases remain untouched.
        """
        if not self.data_root_lease_held:
            raise RuntimeError("the data-root lease must be held before clock recovery")
        service = self._service_factory()
        try:
            from photo_search.jobs import queue as jobs

            with service.catalog.write() as connection:
                recovered = jobs.recover_clock_rollback_leases(
                    connection,
                    now_ms=service.catalog.lease_now_ms(),
                    app_owner_prefix=current_app_lease_owner(),
                )
            if recovered:
                logger.warning(
                    "expired %d prior-process lease(s) after a wall-clock rollback",
                    len(recovered),
                )
            return recovered
        finally:
            close_owned_resource(
                service,
                on_failure=lambda error: logger.warning(
                    "closing the clock-recovery catalog failed; retaining it for retry: %s",
                    error,
                ),
            )

    def runner(self) -> ScanRunner:
        """The single background scan executor; it opens its own service/connection."""
        if self._runner is None:
            self._runner = ScanRunner(
                self._service_factory,
                executor=self._runner_executor,
                on_idle_after_success=self.start_place_cover_warming,
                worker_id=self._worker_id,
            )
        return self._runner

    def start_tag_incremental_after_lock(self) -> bool:
        """Wake tag maintenance only while the data-root lease is held."""
        if not self.data_root_lease_held:
            return False
        try:
            catalog = self.service().catalog
            with self._lifecycle_lock:
                if self._closed or self.shutdown_requested.is_set():
                    return False
                if self._tag_worker is not None:
                    self._tag_worker.wake()
                    return True
                with catalog.read_snapshot() as db:
                    row = db.execute("SELECT identity FROM tag_library_identity").fetchone()
                    if row is None:
                        return True
                    identity = row[0]
                    state = db.execute(
                        "SELECT enabled,paused FROM tag_incremental_state WHERE singleton=1"
                    ).fetchone()
                    active = db.execute(
                        "SELECT batch_id FROM tag_runs WHERE library_id=? AND "
                        "state NOT IN ('CANCELLED','PUBLISHED') AND "
                        "state IN ('READY','RUNNING','RETRY')", (identity,)
                    ).fetchone()
                    from photo_search.tags import recognition

                    if not (state and state[0] and not state[1] and recognition.incremental_allowed(db)):
                        if not active:
                            return True
                        if not recognition.can_drive(db, active[0]):
                            return True
                from photo_search.api.tag_incremental_worker import TagIncrementalWorker

                worker = TagIncrementalWorker(
                    catalog, identity, self.shutdown_requested, self._lifecycle_lock,
                    self._retire_tag_worker,
                )
                self._tag_worker = worker
                try:
                    worker.start()
                except Exception:
                    self._tag_worker = None
                    raise
                return True
        except Exception:
            logger.warning("incremental tag startup deferred", exc_info=True)
            return False

    def _retire_tag_worker(self, worker) -> bool:
        with self._lifecycle_lock:
            if self._closed:
                return True
            if worker._wake.is_set():
                return False
            if self._tag_worker is worker:
                self._tag_worker = None
            return True

    def start_place_cover_warming(self) -> None:
        """Warm the current first-screen album covers without blocking API or scan work."""
        with self._lifecycle_lock:
            if self._closed:
                return
            if self._place_cover_warmer is None:
                from photo_search.api.place_cover_warmer import PlaceCoverWarmer

                self._place_cover_warmer = PlaceCoverWarmer(
                    self._service_factory, stop=self.shutdown_requested,
                    after_warm=self._run_effective_time_backfill,
                )
            self._place_cover_warmer.request()
        self.start_automatic_retention_cleanup()

    def _run_effective_time_backfill(self) -> None:
        """Schedule resumable batches through the existing optional-write lane."""
        from concurrent.futures import TimeoutError as FutureTimeout

        from photo_search.api.errors import ApiError
        from photo_search.catalog.errors import CatalogError

        batch_size = 300
        while not self.shutdown_requested.is_set():
            refresher = self._refresher
            if refresher is not None and refresher.is_running() and refresher._pause.requested():
                self.shutdown_requested.wait(0.1)
                continue
            worker = self._person_write_worker
            if worker is None:
                return
            try:
                started = time.monotonic()
                future = worker.submit("effective_time_backfill_batch", limit=batch_size)
            except ApiError:
                self.shutdown_requested.wait(0.1)
                continue
            except RuntimeError:
                return
            try:
                while not self.shutdown_requested.is_set():
                    try:
                        result = future.result(timeout=0.1)
                        break
                    except FutureTimeout:
                        continue
                else:
                    return
            except CatalogError as error:
                if error.details and error.details.get("phase") == "begin_immediate":
                    self.shutdown_requested.wait(0.1)
                    continue
                logger.warning("effective-time backfill deferred: %s", error)
                return
            except Exception:  # noqa: BLE001 - preserve app availability and retry on next startup
                logger.exception("effective-time backfill deferred")
                return
            if result["complete"]:
                return
            elapsed = time.monotonic() - started
            if elapsed > 0.2:
                batch_size = max(25, batch_size // 2)
            elif elapsed < 0.05:
                batch_size = min(400, batch_size + 25)
            self.shutdown_requested.wait(0.01)

    def initialize_effective_time_after_lock(self) -> bool:
        """Fix the time conversion basis before scan workers can start."""
        try:
            from photo_search.taken_time.effective_catalog import initialize_catalog

            initialize_catalog(self.service().catalog)
            return True
        except Exception:  # noqa: BLE001 - startup remains usable and initialization can retry
            logger.exception("effective-time initialization deferred")
            return False

    def start_automatic_retention_cleanup(self) -> None:
        """Check the persisted opt-in policy at startup and after a successful scan."""
        with self._lifecycle_lock:
            if self._closed:
                return
        service = None
        try:
            service = self._service_factory()
            from photo_search.library_retention import (
                create_library_retention_run,
                library_retention_automatic_settings,
            )

            if not library_retention_automatic_settings(service.catalog)["automatic_enabled"]:
                return
            run = create_library_retention_run(service.catalog, mode="AUTOMATIC")
            if not run.get("conflict") and run.get("state") in {"QUEUED", "RUNNING"}:
                if not self.retention_cleanup_runner().start(str(run["run_id"])):
                    logging.getLogger("photo_search.api.retention").warning(
                        "automatic retention run remains durable but runner is closed",
                        extra={"run_id": str(run["run_id"]), "state": str(run["state"])},
                    )
        except Exception:  # noqa: BLE001 - automatic cleanup failures stay visible in durable run state.
            logging.getLogger("photo_search.api.retention").exception(
                "automatic retention check failed"
            )
        finally:
            if service is not None:
                service.close()

    def resume_retention_cleanup_after_lock(self) -> None:
        """Resume the single durable in-flight run after this process owns the data root."""
        service = None
        try:
            service = self._service_factory()
            from photo_search.library_retention import _unsettled_retention_run

            with service.catalog.read_snapshot() as connection:
                row = _unsettled_retention_run(connection)
            if row is not None:
                if str(row["mode"]) == "AUTOMATIC":
                    from photo_search.library_retention import library_retention_automatic_settings
                    if not library_retention_automatic_settings(service.catalog)["automatic_enabled"]:
                        return
                run_id = str(row["run_id"])
                if str(row["state"]) == "PARTIAL":
                    with service.catalog.write() as connection:
                        connection.execute(
                            "UPDATE library_retention_runs SET state='QUEUED',stage='等待安全续做',updated_at_ms=? "
                            "WHERE run_id=? AND state='PARTIAL'",
                            (int(service.catalog.now_ms()), run_id),
                        )
                if not self.retention_cleanup_runner().start(run_id):
                    logging.getLogger("photo_search.api.retention").warning(
                        "retention recovery remains durable but runner is closed",
                        extra={"run_id": run_id, "state": str(row["state"])},
                    )
        except Exception:  # noqa: BLE001 - recovery remains retryable and data stays protected.
            logging.getLogger("photo_search.api.retention").exception(
                "resuming retention cleanup after lock failed"
            )
        finally:
            if service is not None:
                service.close()

    def refresher(self) -> LibraryRefresher:
        """The single background library refresh; one active refresh per process."""
        if self._refresher is None:
            from photo_search.ingestion.scanner import DEFAULT_OBSERVATION_BATCH

            self._refresher = LibraryRefresher(
                self._service_factory,
                encoder_provider=self.background_query_encoder,
                manifest_path=self._refresh_manifest_path,
                device=self._refresh_device,
                device_policy=self._refresh_device_policy,
                batch_size=(
                    DEFAULT_OBSERVATION_BATCH
                    if self._refresh_batch_size is None
                    else int(self._refresh_batch_size)
                ),
                enrich=self._refresh_enrich,
                executor=self._refresher_executor,
                encoder_release=self.release_query_encoder_for_background,
                on_success=self.start_automatic_retention_cleanup,
            )
        return self._refresher

    def refresh_manifest_path(self) -> str | None:
        """The pinned manifest the refresh (and the source card's progress) is bound to."""
        return self._refresh_manifest_path

    def refresh_device_policy(self) -> str:
        """The device policy of the refresh; the source card renders the same binding."""
        return self._refresh_device_policy

    def redactor(self) -> Redactor:
        """Build the path redactor from whatever catalog state is currently readable."""
        try:
            service = self.service()
        except Exception:  # noqa: BLE001 - reporting must work even when the catalog is not
            return Redactor(data_root=self.settings.data_root)
        return Redactor.for_catalog(service.catalog, data_root=self.settings.data_root)

    def error_redactor(self) -> Redactor:
        """Redact errors without opening a service or retrying startup recovery."""
        service = self._service
        if service is None:
            return Redactor(data_root=self.settings.data_root)
        return Redactor.for_catalog(service.catalog, data_root=self.settings.data_root)

    def face_detail_runner(self) -> FaceDetailRunner:
        """The serialized, on-demand worker for source-detail face jobs."""
        if self._face_detail_runner is None:
            self._face_detail_runner = FaceDetailRunner(
                self._service_factory,
                release_semantic_worker=self.release_query_encoder_for_background,
            )
        return self._face_detail_runner

    def retention_cleanup_runner(self) -> Any:
        """Return the one process-local runner for durable retention cleanup runs."""
        if self._retention_cleanup_runner is None:
            from photo_search.api.retention_runner import RetentionCleanupRunner

            self._retention_cleanup_runner = RetentionCleanupRunner(self._service_factory)
        return self._retention_cleanup_runner

    def photo_smart_refresh_runner(self) -> Any:
        """One bounded smart-search worker; its durable lease coordinates app instances."""
        if self._photo_smart_refresh_runner is None:
            from photo_search.photo_smart_collections import SmartRefreshRunner

            self._photo_smart_refresh_runner = SmartRefreshRunner(self)
        return self._photo_smart_refresh_runner

    def search_model_intent(self) -> Any:
        """Advertise a real search until its first GPU encode, without holding the GPU."""
        from photo_search.runtime.background_slot import (
            foreground_adapter_lock,
            foreground_model_intent,
        )

        with foreground_adapter_lock(self._adapter_lock):
            subject = self._encoder if self._encoder_resolved else self._encoder_factory
            needs_slot = subject is not None and bool(getattr(subject, "requires_gpu_slot", True))
        return foreground_model_intent() if needs_slot else nullcontext()

    def query_encoder(self) -> QueryEncoder | None:
        return self._query_encoder(background=False)

    def background_query_encoder(self) -> QueryEncoder | None:
        """Resolve the shared worker through the background priority lane."""
        return self._query_encoder(background=True)

    def _query_encoder(self, *, background: bool) -> QueryEncoder | None:
        """The query half of the embedding adapter, or ``None`` when none is wired.

        ADR-0003 §7 keeps the heavy frameworks out of the service layer, so the encoder is
        always a *supplied* adapter: the real startup entry (``photo_search.__main__``)
        supplies the managed-AI-worker adapter of ``photo_search.workers.query_encoder``
        when this machine has the pinned model, while a test or a deployment supplies its
        own through ``encoder_factory``. ``None`` - and equally a factory that raises - is
        reported honestly by ``GET /capabilities`` and turns a request that needs the
        semantic channel into a structured refusal instead of a silently text-only page.
        """
        if self.model_resource_gate.reserved:
            from photo_search.catalog.errors import RUNTIME_CAPABILITY_UNAVAILABLE, CatalogError

            raise CatalogError(
                RUNTIME_CAPABILITY_UNAVAILABLE,
                "semantic model resources are reserved for candidate index work",
                details={"reason": "MODEL_RESOURCE_BUSY", "retryable": True},
            )
        from photo_search.runtime.background_slot import (
            background_model_slot,
            foreground_adapter_lock,
            foreground_intent_active,
            foreground_model_slot,
        )

        # A real search retains its intent until its first encode. Resolve its GPU
        # proxy under the permit so a model-family switch cannot invalidate handoff;
        # read-only capability calls keep the existing nonblocking cached fast path.
        # Never wait for a model permit while holding the adapter lock.
        adapter_access = self._adapter_lock if background else foreground_adapter_lock(self._adapter_lock)
        with adapter_access:
            if self._closed:
                return None
            needs_slot = bool(getattr(
                self._encoder if self._encoder is not None else self._encoder_factory,
                "requires_gpu_slot", True,
            ))
            handoff = not background and needs_slot and foreground_intent_active()
            if self._encoder_closing and not handoff:
                from photo_search.catalog.errors import RUNTIME_CAPABILITY_UNAVAILABLE, CatalogError

                raise CatalogError(
                    RUNTIME_CAPABILITY_UNAVAILABLE,
                    "the semantic model worker is still being released",
                    details={"reason": "MODEL_RESOURCE_BUSY", "retryable": True},
                )
            if self._encoder_resolved and self._encoder is None:
                return None
            if self._encoder_resolved and not handoff:
                return self._background_gated_encoder if background else self._gated_encoder
            if not self._encoder_resolved and self._encoder_factory is None:
                self._encoder_resolved = True
                return None
        resource = (background_model_slot() if background else foreground_model_slot()) if needs_slot else nullcontext()
        adapter_access = self._adapter_lock if background else foreground_adapter_lock(self._adapter_lock)
        with resource, adapter_access:
            if self.model_resource_gate.reserved:
                from photo_search.catalog.errors import RUNTIME_CAPABILITY_UNAVAILABLE, CatalogError

                raise CatalogError(
                    RUNTIME_CAPABILITY_UNAVAILABLE, "semantic model resources are reserved",
                    details={"reason": "MODEL_RESOURCE_BUSY", "retryable": True},
                )
            if self._closed:
                return None
            if self._encoder_closing:
                from photo_search.catalog.errors import RUNTIME_CAPABILITY_UNAVAILABLE, CatalogError

                raise CatalogError(
                    RUNTIME_CAPABILITY_UNAVAILABLE,
                    "the semantic model worker is still being released",
                    details={"reason": "MODEL_RESOURCE_BUSY", "retryable": True},
                )
            if self._encoder_resolved:
                return self._background_gated_encoder if background else self._gated_encoder
            if self._encoder_factory is None:
                self._encoder_resolved = True
                return None
            try:
                self._encoder = self._encoder_factory()
            except Exception as error:  # noqa: BLE001 - a broken adapter is reported, never raised here
                logger.debug("building the query encoder failed", exc_info=True)
                self._encoder = None
                self._gated_encoder = None
                self._background_gated_encoder = None
                self._encoder_failure_code = type(error).__name__
            self._encoder_resolved = True
            if self._encoder is not None:
                encoder = self._encoder

                def is_current(*, background: bool) -> bool:
                    access = self._adapter_lock if background else foreground_adapter_lock(self._adapter_lock)
                    with access:
                        return not self._closed and self._encoder is encoder

                self._gated_encoder = GatedEncoder(encoder, self.model_resource_gate, lambda: is_current(background=False))
                self._background_gated_encoder = GatedEncoder(
                    encoder, self.model_resource_gate, lambda: is_current(background=True), background=True,
                )
            return self._background_gated_encoder if background else self._gated_encoder

    def reranker(self) -> Any:
        """The reranker half of the ADR-0003 §7 boundary, or ``None`` when none is wired.

        Same rule as :meth:`query_encoder`: the service layer never imports a heavy
        framework, a deployment supplies the adapter, and an absent or broken adapter is
        reported honestly (``rerank_state=UNAVAILABLE``) rather than faked.
        """
        from photo_search.runtime.background_slot import foreground_adapter_lock

        with foreground_adapter_lock(self._adapter_lock):
            if self._closed:
                return None
            if self._reranker_resolved:
                return self._reranker
            if self._reranker_factory is None:
                self._reranker_resolved = True
                return None
            try:
                self._reranker = self._reranker_factory()
            except Exception:  # noqa: BLE001 - a broken adapter is reported, never raised here
                logger.debug("building the reranker adapter failed", exc_info=True)
                self._reranker = None
            self._reranker_resolved = True
            return self._reranker

    def close(self, *, person_write_timeout: float = PERSON_WRITE_CLOSE_GRACE_SECONDS) -> bool:
        """Request shutdown; return false while a worker still owns resources."""
        self.shutdown_requested.set()
        try:
            shutdown_loop = asyncio.get_running_loop()
        except RuntimeError:
            shutdown_loop = None
        with self._lifecycle_lock:
            if self._closed:
                if self._shutdown_complete.is_set():
                    return True
                if self._close_running:
                    return False
                retry_now = not self._deferred_cleanup_active
                if retry_now:
                    self._close_running = True
            else:
                self._closed = True
                self._close_running = True
                retry_now = False
            deferred = bool(self._deferred_cleanup_active)
        if retry_now:
            logger.debug("retrying application shutdown after deferred cleanup")
        if deferred:
            return False
        self.source_detail_reads.close()
        workers = (
            ("_person_write_worker", self._person_write_worker),
            ("_photo_export_manager", self._photo_export_manager),
            ("_embedding_candidate_manager", self._embedding_candidate_manager),
            ("_refresher", self._refresher),
            ("_face_detail_runner", self._face_detail_runner),
            ("_retention_cleanup_runner", self._retention_cleanup_runner),
            ("_photo_smart_refresh_runner", self._photo_smart_refresh_runner),
            ("_runner", self._runner),
            ("_place_cover_warmer", self._place_cover_warmer),
            ("_tag_worker", self._tag_worker),
            ("_memories_cache", self._memories_cache),
        )
        retained: list[tuple[str, Any]] = []
        for attribute, worker in workers:
            if worker is None:
                continue
            try:
                if attribute == "_person_write_worker" or (attribute == "_memories_cache" and shutdown_loop is None):
                    released = worker.close(timeout=person_write_timeout)
                else:
                    released = worker.close()
            except Exception:  # noqa: BLE001 - one failure must not skip other workers
                logger.exception("stopping %s failed", attribute)
                released = False
            if released is False or getattr(worker, "_cleanup_failed", False):
                retained.append((attribute, worker))
            else:
                setattr(self, attribute, None)

        threads = [
            thread
            for _, worker in workers
            if worker is not None
            if isinstance((thread := getattr(worker, "_thread", None)), threading.Thread)
            and thread.is_alive()
        ]
        futures = [
            future
            for _, worker in workers
            if worker is not None
            for future in getattr(worker, "_shutdown_futures", ())
            if not future.done()
        ]
        cleanup_failed = bool(retained) or any(
            getattr(worker, "_cleanup_failed", False)
            for _, worker in workers
            if worker is not None
        )
        if threads or futures or cleanup_failed:
            self._defer_cleanup(
                shutdown_loop,
                threads=threads,
                futures=futures,
                retained=retained,
            )
            return False
        if self._finish_shutdown():
            return True
        self._defer_cleanup(
            shutdown_loop,
            threads=(),
            futures=(),
            retained=(),
        )
        return False

    def _defer_cleanup(
        self,
        shutdown_loop: asyncio.AbstractEventLoop | None,
        *,
        threads: Any,
        futures: Any,
        retained: Any,
    ) -> None:
        """Keep the lease until every thread-owned resource is definitely released."""
        with self._lifecycle_lock:
            if self._deferred_cleanup_active:
                return
            self._deferred_cleanup_active = True
        if shutdown_loop is None or shutdown_loop.is_closed():
            logger.error(
                "shutdown cleanup needs its owning event loop; retaining data-root lease"
            )
            with self._lifecycle_lock:
                self._deferred_cleanup_active = False
                self._close_running = False
            return

        def finish_after_workers() -> None:
            for thread in threads:
                thread.join()
            for future in futures:
                try:
                    future.result()
                except Exception:
                    logger.debug(
                        "smart refresh ended with an error during shutdown", exc_info=True
                    )
            pending = list(retained)
            while pending:
                retry: list[tuple[str, Any]] = []
                for attribute, worker in pending:
                    try:
                        released = worker.close()
                    except Exception:
                        logger.exception("retrying worker cleanup failed")
                        released = False
                    if released is False or getattr(worker, "_cleanup_failed", False):
                        retry.append((attribute, worker))
                    else:
                        setattr(self, attribute, None)
                pending = retry
                if pending:
                    time.sleep(0.1)
            while True:
                completed = threading.Event()
                outcome: list[bool] = []

                def finish_on_owner_thread() -> None:
                    try:
                        outcome.append(self._finish_shutdown())
                    finally:
                        completed.set()

                try:
                    shutdown_loop.call_soon_threadsafe(finish_on_owner_thread)
                except RuntimeError:
                    logger.exception(
                        "shutdown event loop unavailable; retaining data-root lease"
                    )
                    with self._lifecycle_lock:
                        self._deferred_cleanup_active = False
                        self._close_running = False
                    return
                completed.wait()
                if outcome and outcome[0]:
                    return
                time.sleep(0.1)

        threading.Thread(
            target=finish_after_workers,
            name="photo-search-shutdown",
            daemon=True,
        ).start()

    def defer_data_root_lease_release(self, lease: Any) -> None:
        """Transfer lease release to the cleanup waiter when shutdown is incomplete."""
        self._lease_release_deferred = True
        def release_after_shutdown() -> None:
            self._shutdown_complete.wait()
            self.set_data_root_lease(None)
            lease.close()
        threading.Thread(target=release_after_shutdown, name="photo-search-lease-release", daemon=True).start()

    def _finish_shutdown(self) -> bool:
        with self._shutdown_lock:
            if self._shutdown_complete.is_set():
                return True
            service = self._service
            self._face_detail_recovery_started = False
            if service is not None:
                try:
                    service.close()
                except Exception:  # pragma: no cover - shutdown must not raise
                    logger.exception("closing the catalog service failed; retaining data-root lease")
                    with self._lifecycle_lock:
                        self._deferred_cleanup_active = False
                        self._close_running = False
                    return False
                self._service = None
            with self._display_issue_scans_lock:
                if self._display_issue_scans is not None:
                    self._display_issue_scans.close()
                    self._display_issue_scans = None
            # Keep the adapter reference until close has really succeeded. The worker
            # manager likewise retains a failed child/queue/diagnostic resource.
            try:
                self._close_query_encoder()
            except Exception:  # pragma: no cover - shutdown must not raise
                logger.exception("stopping the query encoder failed; retaining data-root lease")
                with self._lifecycle_lock:
                    self._deferred_cleanup_active = False
                    self._close_running = False
                return False
            self.search_sessions.clear()
            with self._lifecycle_lock:
                self._deferred_cleanup_active = False
                self._close_running = False
            self._shutdown_complete.set()
            return True
