"""P4-02Y §5/§6/§11: the refresh pipeline, its HTTP entry and the delta-only consumers.

Everything runs on ``%TEMP%`` fixtures through the production scanner, the production
derivation entries and the real HTTP application. The only stand-ins are the deterministic
clock and - for the semantic half - one adapter object that plays both halves of the
ADR-0003 §7 boundary, exactly like P4-02O's stub: no real model, GPU or network.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from conftest import DEFAULT_SESSION_TOKEN, Clock, Usage, WallClock, write_jpeg
from httpx import ASGITransport, AsyncClient

from photo_search.api.settings import ApiSettings
from photo_search.app import create_app
from photo_search.face import contract as face_contract
from photo_search.face import service as face_service
from photo_search.indexing import semantic
from photo_search.ingestion.service import CatalogService
from photo_search.jobs import queue as jobs
from photo_search.ocr import service as ocr_service
from photo_search.refresh.cr2_recovery import (
    _published_document_matches,
    _rewind_once,
    recover_cr2_format_failures,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "tools" / "prepare_models" / "manifests" / "chinese-clip-vit-b-16.json"
DIMENSION = 512
ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]", "testserver"})


class StubPinnedAdapter:
    """One deterministic adapter for both towers of the pinned space (P4-02O's stub shape)."""

    def __init__(self) -> None:
        self.vectors: dict[str, list[float]] = {}
        self.image_calls: list[str] = []
        self.query_calls: list[str] = []
        self._spec = semantic.semantic_spec(MANIFEST, {})

    def spec(self) -> Any:
        return self._spec

    def health(self) -> dict[str, Any]:
        return {
            "loaded": True,
            "runtime_observed_at": 1_700_000_000_000,
            "spec": {"dimension": DIMENSION},
            "device": {"device": "cpu", "provider": "CPUExecutionProvider", "precision": "FP32"},
            "runtime": {
                "runtime_backend": "onnxruntime",
                "runtime_package": "onnxruntime-cpu",
                "runtime_version": "1.30.0",
                "providers": ["CPUExecutionProvider"],
                "cuda_available": False,
            },
        }

    @staticmethod
    def vector_for(payload: bytes) -> list[float]:
        digest = hashlib.sha256(payload).digest()
        vector = [0.0] * DIMENSION
        vector[int.from_bytes(digest[:4], "big") % DIMENSION] = 1.0
        return vector

    def encode_image(self, path: str) -> list[float]:
        self.image_calls.append(str(path))
        if "broken" in Path(path).name:
            raise RuntimeError("this fixture pretends the image tower failed")
        return self.vector_for(Path(path).read_bytes())

    def encode_queries(self, texts: Sequence[str], cancellation: Any = None) -> list[list[float]]:
        self.query_calls.extend(str(item) for item in texts)
        return [list(self.vectors[str(item)]) for item in texts]


@dataclass
class RefreshEnv:
    """A temp library plus the application over its data root."""

    tmp_path: Path
    data_root: Path
    library: Path
    clock: Clock
    wall: WallClock
    disk: Usage
    settings: ApiSettings
    app: Any
    factory: Callable[[], CatalogService]
    adapter: StubPinnedAdapter | None = None
    session_id: str | None = None
    csrf_token: str | None = None

    # ------------------------------------------------------------------- fixtures
    @classmethod
    def build(
        cls,
        tmp_path: Path,
        *,
        photos: int = 3,
        adapter: StubPinnedAdapter | None = None,
        manifest: Path | None = None,
        refresher_executor: Callable[[Any, Any, Any], Any] | None = None,
        batch_size: int = 128,
        enrich: bool = True,
    ) -> RefreshEnv:
        tmp_path = Path(tmp_path)
        data_root = tmp_path / "PhotoSearchData"
        library = tmp_path / "library"
        clock = Clock()
        wall = WallClock()
        disk = Usage()

        def factory() -> CatalogService:
            return CatalogService.open(
                data_root=data_root,
                clock=clock,
                lease_seconds=60,
                disk_usage=disk,
                wall_clock_ms=wall,
                stability_sleep=wall.advance,
            )

        service = factory()
        try:
            for index in range(photos):
                write_jpeg(library / f"photo-{index:03d}.jpg", noise=index + 1)
            service.register_source(display_name="library", root_path=library)
            service.run_scan(1)
        finally:
            service.close()
        settings = ApiSettings(
            data_root=data_root,
            bind_host="127.0.0.1",
            bind_port=80,
            session_token=DEFAULT_SESSION_TOKEN,
            allowed_hosts=ALLOWED_HOSTS,
        )
        app = create_app(
            settings=settings,
            service_factory=factory,
            encoder_factory=(None if adapter is None else (lambda: adapter)),
            refresh_manifest_path=(None if manifest is None else str(manifest)),
            refresh_batch_size=batch_size,
            refresh_enrich=enrich,
            refresher_executor=refresher_executor,
        )
        return cls(
            tmp_path=tmp_path,
            data_root=data_root,
            library=library,
            clock=clock,
            wall=wall,
            disk=disk,
            settings=settings,
            app=app,
            factory=factory,
            adapter=adapter,
        )

    # ------------------------------------------------------------------ resources
    @property
    def context(self) -> Any:
        return self.app.state.api

    def service(self) -> CatalogService:
        return self.context.service()

    def client(self) -> AsyncClient:
        return AsyncClient(
            transport=ASGITransport(app=self.app),
            base_url="http://127.0.0.1",
            follow_redirects=False,
        )

    def scenario(self, func):
        async def main():
            async with self.client() as client:
                return await func(client)

        return asyncio.run(main())

    async def authenticate(self, client: AsyncClient) -> str:
        if self.session_id and self.csrf_token:
            client.cookies.set("ps_session", self.session_id, domain="127.0.0.1")
            client.cookies.set("ps_csrf", self.csrf_token, domain="127.0.0.1")
            return self.csrf_token
        response = await client.get("/api/v1/session", params={"token": DEFAULT_SESSION_TOKEN})
        assert response.status_code == 200, response.text
        self.session_id = client.cookies.get("ps_session")
        self.csrf_token = str(response.json()["csrf_token"])
        return self.csrf_token

    @staticmethod
    def post_headers(csrf: str) -> dict[str, str]:
        return {"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1"}

    # -------------------------------------------------------------------- refresh
    def start_refresh(self, source_ids: Sequence[int] | None = None) -> dict:
        async def start(client: AsyncClient) -> dict:
            csrf = await self.authenticate(client)
            body: dict[str, Any] = {} if source_ids is None else {"source_ids": list(source_ids)}
            response = await client.post(
                "/api/v1/library/refresh", json=body, headers=self.post_headers(csrf)
            )
            assert response.status_code == 202, response.text
            return response.json()

        return self.scenario(start)

    def refresh(self, *, source_ids: Sequence[int] | None = None, timeout: float = 180.0) -> dict:
        """POST the refresh, wait for it to finish and return the final status."""
        self.start_refresh(source_ids)
        refresher = self.context.refresher()
        assert refresher.wait_idle(timeout=timeout), "the refresh did not finish in time"
        status = refresher.status()
        assert status["state"] in ("COMPLETE", "PARTIAL_FAILED", "FAILED"), status
        return status

    def search(self, query: str, *, limit: int = 10) -> dict:
        return self.search_payload({"request_id": f"p4-02y-{abs(hash(query)) % 100000}",
                                    "text": query, "page_size": limit})

    def search_payload(self, payload: dict[str, Any]) -> dict:
        async def run(client: AsyncClient) -> dict:
            csrf = await self.authenticate(client)
            response = await client.post(
                "/api/v1/search",
                json=payload,
                headers=self.post_headers(csrf),
            )
            assert response.status_code == 200, response.text
            return response.json()

        return self.scenario(run)

    def close(self) -> None:
        self.context.close()


def query_vector_for(path: Path) -> list[float]:
    return StubPinnedAdapter.vector_for(path.read_bytes())


def asset_of(env: RefreshEnv, relative_path: str) -> int:
    row = env.service().catalog.read_one(
        "SELECT asset_id FROM file_locations WHERE relative_path = ?", (relative_path,)
    )
    assert row is not None, relative_path
    return int(row["asset_id"])


@pytest.fixture()
def env(tmp_path: Path):
    value = RefreshEnv.build(tmp_path, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        yield value
    finally:
        value.close()


@pytest.fixture()
def env_text_only(tmp_path: Path):
    value = RefreshEnv.build(tmp_path, adapter=None, manifest=None)
    try:
        yield value
    finally:
        value.close()


# --------------------------------------------------------------------- §14.20/§14.22 API
def test_source_build_is_queued_while_a_daily_refresh_is_running(tmp_path: Path) -> None:
    gate = threading.Event()
    entered = threading.Event()
    calls = []

    def executor(service: Any, status: Any, source_ids: Any) -> dict:
        calls.append((source_ids, status.snapshot()["mode"]))
        if len(calls) == 1:
            entered.set()
            assert gate.wait(10)
        status.finish(state="COMPLETE", elapsed_ms=0)
        return {}

    env = RefreshEnv.build(tmp_path, refresher_executor=executor)
    try:
        # Register a new synthetic library while the existing library's daily run waits.
        async def scenario(client: AsyncClient) -> None:
            csrf = await env.authenticate(client)
            headers = env.post_headers(csrf)
            first = await client.post("/api/v1/library/refresh", json={}, headers=headers)
            assert first.status_code == 202
            assert entered.wait(5)
            library = tmp_path / "new-library"
            write_jpeg(library / "new.jpg", noise=42)
            registered = await client.post(
                "/api/v1/sources",
                json={"display_name": "new-library", "root_path": str(library)},
                headers=headers,
            )
            assert registered.status_code == 201, registered.text
            source_id = registered.json()["source_id"]
            payload = {"mode": "build", "source_ids": [source_id]}
            queued = await client.post("/api/v1/library/refresh", json=payload, headers=headers)
            assert queued.status_code == 202
            body = queued.json()
            assert body["accepted"] is True and body["queued"] is True
            assert body["pending_builds"] == [[source_id]]
            assert body["refresh_id"] == first.json()["refresh_id"]
            duplicate = await client.post("/api/v1/library/refresh", json=payload, headers=headers)
            assert duplicate.json()["accepted"] is False
            assert duplicate.json()["queued"] is True
            observed = (await client.get("/api/v1/library/refresh")).json()
            assert observed["pending_builds"] == [[source_id]]
            assert observed["running"] is True
            renamed = await client.patch(
                f"/api/v1/sources/{source_id}", json={"display_name": "renamed-library"},
                headers=headers,
            )
            assert renamed.status_code == 200
            assert renamed.json()["display_name"] == "renamed-library"
            assert env.context.refresher().status()["pending_builds"] == [[source_id]]
            assert calls == [(None, "refresh")]
            gate.set()

        env.scenario(scenario)
        assert env.context.refresher().wait_idle(timeout=10)
        assert calls == [(None, "refresh"), ([2], "build")]
        assert env.context.refresher().status()["pending_builds"] == []
    finally:
        gate.set()
        env.close()


def test_a_double_click_never_starts_a_second_refresh(tmp_path: Path) -> None:
    gate = threading.Event()
    entered = threading.Event()
    adapter = StubPinnedAdapter()

    def executor(service: Any, status: Any, source_ids: Any) -> dict:
        entered.set()
        assert gate.wait(timeout=60), "the test never released the refresh"
        from photo_search.refresh.pipeline import refresh_library

        return refresh_library(
            service,
            status,
            source_ids=source_ids,
            encoder_factory=lambda: adapter,
            manifest_path=MANIFEST,
        )

    env = RefreshEnv.build(
        tmp_path, adapter=adapter, manifest=MANIFEST, refresher_executor=executor
    )
    try:
        async def scenario(client: AsyncClient) -> dict:
            csrf = await env.authenticate(client)
            started = await client.post(
                "/api/v1/library/refresh", json={}, headers=env.post_headers(csrf)
            )
            assert entered.wait(timeout=30), "the refresh worker never started"
            duplicate = await client.post(
                "/api/v1/library/refresh", json={}, headers=env.post_headers(csrf)
            )
            status = await client.get("/api/v1/library/refresh")
            return {"started": started, "duplicate": duplicate, "status": status}

        result = env.scenario(scenario)
        first = result["started"].json()
        assert result["started"].status_code == 202
        assert first["accepted"] is True
        assert first["running"] is True
        assert first["state"] in ("SCANNING", "INDEXING", "SEARCH_READY", "ENRICHING")
        assert first["source_ids"] is None
        assert first["batch_size"] == 128
        # Counts and stage names only: the routing id lists stay internal (P4-02Y §4).
        assert "content_delta" not in first["counters"]
        assert "location_delta" not in first["counters"]

        second = result["duplicate"].json()
        assert result["duplicate"].status_code == 202
        assert second["accepted"] is False
        assert second["refresh_id"] == first["refresh_id"]
        assert second["running"] is True
        assert result["status"].json()["refresh_id"] == first["refresh_id"]
        scans = 0
    finally:
        gate.set()
        assert env.context.refresher().wait_idle(timeout=180)
        scans = len(env.service().catalog.read_all("SELECT scan_id FROM scan_runs"))
        env.close()
    # A duplicate click never started a second pass: exactly one scan_run beyond the initial
    # complete scan of the fixture.
    assert scans == 2


def test_refresh_scanning_releases_model_slot_but_semantic_encoding_holds_it(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """File enumeration is model-free; actual semantic inference stays serialized."""
    from photo_search.refresh import pipeline

    scan_entered = threading.Event()
    allow_scan = threading.Event()
    encode_entered = threading.Event()
    allow_encode = threading.Event()
    real_scan = pipeline.execute_scan
    real_encode = env.adapter.encode_image

    def slow_scan(*args: Any, **kwargs: Any) -> Any:
        scan_entered.set()
        assert allow_scan.wait(timeout=30), "test did not release the scanner"
        return real_scan(*args, **kwargs)

    def slow_encode(*args: Any, **kwargs: Any) -> Any:
        encode_entered.set()
        assert allow_encode.wait(timeout=30), "test did not release semantic encoding"
        return real_encode(*args, **kwargs)

    monkeypatch.setattr(pipeline, "execute_scan", slow_scan)
    monkeypatch.setattr(env.adapter, "encode_image", slow_encode)
    try:
        env.start_refresh()
        assert scan_entered.wait(timeout=30), "refresh did not enter SCANNING"
        assert face_service.BACKGROUND_MODEL_SLOT.acquire(blocking=False), (
            "ordinary file scanning must not hold the background model slot"
        )
        face_service.BACKGROUND_MODEL_SLOT.release()

        allow_scan.set()
        assert encode_entered.wait(timeout=60), "refresh did not reach semantic encoding"
        assert not face_service.BACKGROUND_MODEL_SLOT.acquire(blocking=False), (
            "semantic model loading/encoding must hold the background model slot"
        )
    finally:
        allow_scan.set()
        allow_encode.set()
        assert env.context.refresher().wait_idle(timeout=180)


def test_semantic_encoder_load_failure_releases_background_model_slot(
    tmp_path: Path,
) -> None:
    from photo_search.refresh import pipeline

    attempted = threading.Event()

    def executor(service: Any, status: Any, source_ids: Any) -> dict[str, Any]:
        def fail_to_load() -> Any:
            attempted.set()
            raise RuntimeError("synthetic encoder load failure")

        return pipeline.refresh_library(
            service,
            status,
            source_ids=source_ids,
            batch_size=128,
            encoder_factory=fail_to_load,
            manifest_path=MANIFEST,
        )

    env = RefreshEnv.build(
        tmp_path,
        adapter=StubPinnedAdapter(),
        manifest=MANIFEST,
        refresher_executor=executor,
    )
    try:
        write_jpeg(env.library / "photo-000.jpg", noise=91)
        env.refresh()
        assert attempted.is_set(), "refresh did not try to load the semantic encoder"
        assert face_service.BACKGROUND_MODEL_SLOT.acquire(blocking=False), (
            "encoder load failure leaked the background model slot"
        )
        face_service.BACKGROUND_MODEL_SLOT.release()
    finally:
        env.close()


def test_background_model_slot_wait_can_cancel_without_leaking_the_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from photo_search.refresh import pipeline

    slot = threading.Lock()
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", slot)
    slot.acquire()
    try:
        with pytest.raises(pipeline._BackgroundModelSlotCancelled):
            with pipeline._background_model_slot(lambda: True):
                pytest.fail("cancelled acquisition must not enter the model stage")
    finally:
        slot.release()
    assert slot.acquire(blocking=False)
    slot.release()


def test_face_stage_defers_durable_work_when_candidate_holds_model_slot(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search.refresh import pipeline

    asset_id = asset_of(env, "photo-000.jpg")
    slot = threading.Lock()
    slot.acquire()
    detect_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", slot)
    monkeypatch.setattr(pipeline, "MODEL_STAGE_SLOT_WAIT_SECONDS", 0.01)
    monkeypatch.setattr("photo_search.face.weights.resolve_and_verify", lambda _root: None)
    monkeypatch.setattr(face_service, "detect", lambda *args, **kwargs: detect_calls.append(kwargs))
    try:
        deferred = pipeline._face_stage(
            env.service().catalog,
            env.data_root,
            {asset_id},
            source_detail=False,
            source_ids=[1],
            resume_pending=True,
        )
        assert deferred["state"] == "FAILED"
        assert deferred["reason"] == "MODEL_RESOURCE_BUSY"
        assert deferred["queued"] == 1
        assert not detect_calls

        queued = env.service().catalog.read_one(
            "SELECT state FROM jobs WHERE subject_type='asset' AND subject_id=? "
            "AND task_type=? ORDER BY job_id DESC LIMIT 1",
            (str(asset_id), face_service.contract.FACE_TASK_TYPE),
        )
        assert queued is not None and queued["state"] == "QUEUED"
    finally:
        slot.release()

    reentrant_slot = threading.RLock()
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", reentrant_slot)

    def resumed_detect(*args: Any, **kwargs: Any) -> dict[str, Any]:
        assert reentrant_slot.acquire(blocking=False), "nested run_queue lock must be reentrant"
        reentrant_slot.release()
        detect_calls.append(kwargs)
        return {
            "enqueue": {"targets": 1, "queued": 0},
            "run": {"steps": 1},
            "association": {"reconciled": 0},
        }

    monkeypatch.setattr(face_service, "detect", resumed_detect)
    resumed = pipeline._face_stage(
        env.service().catalog,
        env.data_root,
        set(),
        source_detail=False,
        source_ids=[1],
        resume_pending=True,
    )
    assert resumed["state"] == pipeline.STAGE_OK
    assert detect_calls and asset_id in detect_calls[0]["asset_ids"]


def test_face_session_release_failure_stops_before_ocr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from photo_search.face import engine as face_engine
    from photo_search.ocr import engine as ocr_engine
    from photo_search.refresh import pipeline
    from photo_search.refresh.state import RefreshStatus

    class FailingFaceCache:
        def release_sessions(self) -> None:
            raise OSError("synthetic face session release failure")

    monkeypatch.setattr(face_engine, "FaceEngineCache", FailingFaceCache)
    monkeypatch.setattr(ocr_engine, "OcrEngineCache", lambda: object())
    visited: list[str] = []

    def stage(_status: Any, name: str, _runner: Any) -> dict[str, Any]:
        visited.append(name)
        return {"state": "SKIPPED_NO_TARGETS"}

    monkeypatch.setattr(pipeline, "_stage", stage)
    status = RefreshStatus(
        refresh_id="face-release",
        source_ids=[1],
        batch_size=128,
        started_at_ms=1,
    )
    stages = pipeline._enrichment_stages(
        SimpleNamespace(catalog=None, data_root=tmp_path),
        status,
        mode="refresh",
        face_profile="source_detail",
        scopes=[1],
        content_delta=set(),
        location_delta=set(),
        delta_overflow=False,
        encoder_factory=None,
        manifest_path=None,
        device="cuda",
        device_policy="GPU_REQUIRED",
        cancel_check=None,
    )

    assert visited == ["thumbnail", "taken_time", "gps", "cn_admin", "place_resolver", "face"]
    assert stages["face"]["state"] == "FAILED"
    assert stages["face"]["reason"] == "SESSION_RELEASE_FAILED"
    assert "ocr" not in stages
    assert status.snapshot()["stages"]["face"]["reason"] == "SESSION_RELEASE_FAILED"


def test_face_backlog_cap_does_not_drop_current_scan_delta(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search.refresh import pipeline

    slot = threading.RLock()
    detect_calls: list[dict[str, Any]] = []
    pending_calls: list[int] = []
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", slot)
    monkeypatch.setattr(pipeline, "ENRICH_LIMIT", 2)
    # This scheduling-only probe uses synthetic IDs with no catalog rows.
    monkeypatch.setattr(pipeline, "_photo_enrichment_ids", lambda _catalog, assets: assets)
    monkeypatch.setattr("photo_search.face.weights.resolve_and_verify", lambda _root: None)

    def pending_assets(*_args: Any, limit: int, **_kwargs: Any) -> set[int]:
        pending_calls.append(limit)
        return {1, 2}

    def detect(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        assert slot.acquire(blocking=False), "nested run_queue lock must remain reentrant"
        slot.release()
        detect_calls.append(kwargs)
        return {
            "enqueue": {"targets": 2, "queued": 0},
            "run": {"steps": 2},
            "association": {"reconciled": 0},
        }

    monkeypatch.setattr(pipeline, "_pending_face_asset_ids", pending_assets)
    monkeypatch.setattr(face_service, "detect", detect)
    result = pipeline._face_stage(
        env.service().catalog,
        env.data_root,
        {100, 101},
        source_detail=False,
        resume_pending=True,
    )

    assert result["state"] == pipeline.STAGE_OK
    assert detect_calls[0]["asset_ids"] == [100, 101]
    assert pending_calls == []


def test_face_stage_cancellation_persists_unprocessed_work_and_releases_slot(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search.refresh import pipeline

    asset_id = asset_of(env, "photo-000.jpg")
    slot = threading.Lock()
    slot.acquire()
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", slot)
    monkeypatch.setattr(pipeline, "MODEL_STAGE_SLOT_WAIT_SECONDS", 1.0)
    monkeypatch.setattr("photo_search.face.weights.resolve_and_verify", lambda _root: None)
    try:
        cancelled = pipeline._face_stage(
            env.service().catalog,
            env.data_root,
            {asset_id},
            source_detail=False,
            source_ids=[1],
            cancel_check=lambda: True,
        )
        assert cancelled["state"] == "FAILED"
        assert cancelled["reason"] == "CANCELLED"
        assert cancelled["queued"] == 1
    finally:
        slot.release()
    assert slot.acquire(blocking=False)
    slot.release()


def test_face_stage_async_cancel_during_model_slot_wait_keeps_resumable_job(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancellation during a real lock wait keeps one durable revision-scoped job."""
    from photo_search.refresh import pipeline

    asset_id = asset_of(env, "photo-000.jpg")
    asset = env.service().catalog.read_one(
        "SELECT sha256 FROM assets WHERE asset_id=?", (asset_id,)
    )
    assert asset is not None
    input_revision = str(asset["sha256"])

    underlying = threading.RLock()
    holder_acquired = threading.Event()
    release_holder = threading.Event()
    waiter_attempted = threading.Event()
    cancel_requested = threading.Event()
    waiter_done = threading.Event()
    holder_errors: list[BaseException] = []

    class ObservableRLock:
        def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
            if timeout == -1:
                acquired = underlying.acquire(blocking)
            else:
                acquired = underlying.acquire(blocking, timeout)
            if threading.current_thread().name == "face-lock-waiter" and not acquired:
                # Signal only after the underlying RLock actually waited and timed out.
                waiter_attempted.set()
            return acquired

        def release(self) -> None:
            underlying.release()

    slot = ObservableRLock()
    detect_calls: list[dict[str, Any]] = []
    worker_results: list[dict[str, Any]] = []
    worker_errors: list[BaseException] = []
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", slot)
    monkeypatch.setattr("photo_search.face.weights.resolve_and_verify", lambda _root: None)

    def hold_slot() -> None:
        try:
            underlying.acquire()
            holder_acquired.set()
            if not release_holder.wait(timeout=15):
                raise AssertionError("test did not release the original model-slot owner")
            underlying.release()
        except BaseException as error:  # surface thread failures in the test thread
            holder_errors.append(error)
            if underlying._is_owned():
                underlying.release()

    def run_face_stage(*, resume_pending: bool) -> None:
        service = env.factory()
        try:
            worker_results.append(
                pipeline._face_stage(
                    service.catalog,
                    env.data_root,
                    {asset_id} if not resume_pending else set(),
                    source_detail=False,
                    source_ids=[1],
                    cancel_check=(cancel_requested.is_set if not resume_pending else None),
                    resume_pending=resume_pending,
                )
            )
        except BaseException as error:
            worker_errors.append(error)
        finally:
            service.close()
            waiter_done.set()

    holder = threading.Thread(target=hold_slot, name="face-lock-holder")
    waiter = threading.Thread(
        target=run_face_stage, kwargs={"resume_pending": False}, name="face-lock-waiter"
    )
    holder.start()
    try:
        assert holder_acquired.wait(timeout=5), "holder did not acquire the model slot"
        waiter.start()
        assert waiter_attempted.wait(timeout=5), "refresh never attempted the busy lock"
        assert not release_holder.is_set(), "original owner released the slot before cancellation"

        # Its underlying acquire call has waited to timeout while the holder still owns RLock.
        cancel_requested.set()
        assert waiter_done.wait(timeout=3), "cancellation did not interrupt the lock wait promptly"
        assert not waiter.is_alive()
        assert not worker_errors
        assert len(worker_results) == 1
        cancelled = worker_results[0]
        assert cancelled["state"] == "FAILED"
        assert cancelled["reason"] == "CANCELLED"
        assert cancelled["code"] == "CANCELLED"
        assert cancelled["steps"] == 0
        assert cancelled["queued"] == 1
        assert not detect_calls, "detect ran without acquiring the model slot"

        # A different thread still cannot acquire the holder's lock: cancellation must not
        # release a lock it did not own.
        other_acquired = threading.Event()

        def probe_lock() -> None:
            acquired = underlying.acquire(blocking=False)
            if acquired:
                underlying.release()
                other_acquired.set()

        probe = threading.Thread(target=probe_lock, name="face-lock-probe")
        probe.start()
        probe.join(timeout=2)
        assert not probe.is_alive()
        assert not other_acquired.is_set(), "cancelled waiter released another thread's lock"

        with env.factory() as service:
            jobs_before = service.catalog.read_all(
                "SELECT job_id, input_revision, state FROM jobs "
                "WHERE subject_type='asset' AND subject_id=? AND task_type=?",
                (str(asset_id), face_service.contract.FACE_TASK_TYPE),
            )
        assert len(jobs_before) == 1
        job_id = int(jobs_before[0]["job_id"])
        assert str(jobs_before[0]["input_revision"]) == input_revision
        assert str(jobs_before[0]["state"]) == "QUEUED"
    finally:
        release_holder.set()
        holder.join(timeout=5)
        if waiter.ident is not None:
            waiter.join(timeout=5)
    assert not holder.is_alive()
    assert not holder_errors
    assert underlying.acquire(blocking=False), "model slot leaked after the holder exited"
    underlying.release()

    def resume_detect(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        detect_calls.append(kwargs)
        return {
            "enqueue": {"targets": 1, "queued": 0},
            "run": {"steps": 1},
            "association": {"reconciled": 0},
        }

    monkeypatch.setattr(face_service, "detect", resume_detect)
    run_face_stage(resume_pending=True)
    assert not worker_errors
    assert len(worker_results) == 2
    resumed = worker_results[1]
    assert resumed["state"] == pipeline.STAGE_OK
    assert detect_calls and detect_calls[0]["asset_ids"] == [asset_id]
    with env.factory() as service:
        jobs_after = service.catalog.read_all(
            "SELECT job_id, input_revision FROM jobs "
            "WHERE subject_type='asset' AND subject_id=? AND task_type=?",
            (str(asset_id), face_service.contract.FACE_TASK_TYPE),
        )
    assert len(jobs_after) == 1
    assert int(jobs_after[0]["job_id"]) == job_id
    assert str(jobs_after[0]["input_revision"]) == input_revision


def test_face_inference_exception_releases_refresh_model_slot(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search.refresh import pipeline

    slot = threading.RLock()
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", slot)
    monkeypatch.setattr("photo_search.face.weights.resolve_and_verify", lambda _root: None)

    def fail_inference(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("synthetic face inference failure")

    monkeypatch.setattr(face_service, "detect", fail_inference)
    with pytest.raises(RuntimeError, match="synthetic face inference failure"):
        pipeline._face_stage(
            env.service().catalog,
            env.data_root,
            {asset_of(env, "photo-000.jpg")},
            source_detail=False,
        )
    assert slot.acquire(blocking=False)
    slot.release()


def test_the_refresh_entry_is_additive_next_to_the_full_scan(env: RefreshEnv) -> None:
    """The 202 answer and the read-only status keep their documented shape."""

    async def scenario(client: AsyncClient) -> dict:
        csrf = await env.authenticate(client)
        started = await client.post(
            "/api/v1/library/refresh", json={}, headers=env.post_headers(csrf)
        )
        status = await client.get("/api/v1/library/refresh")
        return {"started": started, "status": status}

    result = env.scenario(scenario)
    assert result["started"].status_code == 202
    first = result["started"].json()
    assert first["accepted"] is True
    assert first["running"] is True
    assert first["state"] in ("SCANNING", "INDEXING", "SEARCH_READY", "ENRICHING")
    assert first["source_ids"] is None
    assert first["batch_size"] == 128
    assert "content_delta" not in first["counters"]
    assert "location_delta" not in first["counters"]
    assert result["status"].status_code == 200
    assert result["status"].json()["refresh_id"] == first["refresh_id"]

    refresher = env.context.refresher()
    assert refresher.wait_idle(timeout=180)
    # The additive entry did not disturb the frozen complete-verification entry.
    assert first["state"] in ("SCANNING", "INDEXING", "SEARCH_READY", "ENRICHING")
    assert len(env.service().catalog.read_all("SELECT scan_id FROM scan_runs")) == 2
    assert env.service().catalog.read_one(
        "SELECT COUNT(*) AS n FROM jobs WHERE task_type = 'catalog_scan'"
    )["n"] == 2


def test_refresh_status_is_idle_before_the_first_run(env: RefreshEnv) -> None:
    async def scenario(client: AsyncClient) -> dict:
        await env.authenticate(client)
        response = await client.get("/api/v1/library/refresh")
        assert response.status_code == 200
        return response.json()

    body = env.scenario(scenario)
    assert body["state"] == "IDLE"
    assert body["refresh_id"] is None
    assert body["running"] is False
    assert body["batch_size"] == 128
    assert body["counters"]["hash_targets"] == 0


def test_the_sources_page_wires_the_refresh_entry(env: RefreshEnv) -> None:
    """§14.22, asset level: the page carries the button and the client calls the product API.

    A browser-driven check is not available in this environment (the same ``BROWSER_TIMING
    BLOCKED`` limit P4-02W recorded); this asserts what the served shell and script really
    contain - the additive product entry and the stage names the client renders.
    """

    async def scenario(client: AsyncClient) -> dict[str, str]:
        await env.authenticate(client)
        shell = await client.get("/")
        script = await client.get("/web/app.js")
        assert shell.status_code == 200 and script.status_code == 200
        return {"shell": shell.text, "script": script.text}

    served = env.scenario(scenario)
    assert 'id="refresh-library"' in served["shell"]
    assert 'id="refresh-status"' in served["shell"]
    assert 'id="refresh-library" disabled>同步全部图库</button>' in served["shell"]
    assert 'var refreshAction = element("button", null, "同步变化");' in served["script"]
    assert 'refreshLibrary([Number(source.source_id)], "refresh");' in served["script"]
    assert '"/library/refresh"' in served["script"]
    assert "SEARCH_READY" in served["script"]
    assert "ENRICHING" in served["script"]
    assert "COMPLETE" in served["script"]
    # The complete-verification entry keeps its own wording and endpoint.
    assert "完整校验扫描" in served["script"]
    assert "/scan" in served["script"]


def test_the_refresh_requires_a_session_and_a_csrf_token(env: RefreshEnv) -> None:
    async def scenario(client: AsyncClient) -> dict:
        return {
            "anonymous": await client.post("/api/v1/library/refresh", json={}),
            "status_anonymous": await client.get("/api/v1/library/refresh"),
        }

    result = env.scenario(scenario)
    assert result["anonymous"].status_code == 401
    assert result["status_anonymous"].status_code == 401


# ------------------------------------------------------------- §14.15 SEARCH_READY truth
def test_the_first_refresh_makes_the_library_searchable_and_reaches_search_ready(
    env: RefreshEnv,
) -> None:
    env.adapter.vectors["canary"] = query_vector_for(env.library / "photo-000.jpg")

    status = env.refresh()

    assert status["state"] == "COMPLETE"
    assert status["search_ready"] is True
    assert status["search_ready_basis"] == "semantic-confirmed"
    assert status["stages"]["semantic"]["state"] == "OK"
    assert status["stages"]["semantic"]["encoded"] == 3
    assert status["stages"]["semantic"]["unconfirmed_content"] == 0
    assert status["counters"]["hash_targets"] == 0
    assert status["counters"]["unchanged_reused"] == 3

    found = env.search("canary")
    assert [int(item["asset_id"]) for item in found["hits"]][:1] == [
        asset_of(env, "photo-000.jpg")
    ]


def test_a_new_photo_is_searchable_when_the_refresh_says_search_ready(env: RefreshEnv) -> None:
    assert env.refresh()["search_ready"] is True
    write_jpeg(env.library / "fresh arrival.jpg", noise=77)
    env.adapter.vectors["fresh arrival"] = query_vector_for(env.library / "fresh arrival.jpg")

    status = env.refresh()

    assert status["search_ready"] is True
    assert status["search_ready_basis"] == "semantic-confirmed"
    assert status["counters"]["hash_targets"] == 1
    assert status["counters"]["content_delta_count"] == 1
    assert status["stages"]["semantic"]["encoded"] == 1
    assert status["stages"]["semantic"]["unconfirmed_content"] == 0
    found = env.search("fresh arrival")
    assert [int(item["asset_id"]) for item in found["hits"]][:1] == [
        asset_of(env, "fresh arrival.jpg")
    ]


def test_a_build_without_a_semantic_channel_never_claims_search_ready(
    env_text_only: RefreshEnv,
) -> None:
    """No model means no searchable content in this build: say so instead of pretending.

    The scan and the projection still do their job - the photo is catalogued, named and
    correctly bound - but ``search_ready`` stays false and the run ends as ``FAILED`` with the
    reason, because a user pressing "刷新图库" cannot search that photo yet.
    """
    write_jpeg(env_text_only.library / "brand new name.jpg", noise=31)

    status = env_text_only.refresh()

    assert status["search_ready"] is False
    assert status["state"] == "FAILED"
    assert status["stages"]["semantic"]["state"] == "SKIPPED_UNAVAILABLE"
    assert status["stages"]["semantic"]["reason"] == "MANIFEST_UNCONFIGURED"
    assert status["stages"]["semantic"]["required"] == 1
    assert status["counters"]["hash_targets"] == 1
    assert status["stages"]["thumbnail"]["generated"] == 1
    assert status["counters"]["content_delta_count"] == 1


# ------------------------------------------------------------------------ §14.11/§14.12
def test_a_no_op_refresh_does_no_ai_work_and_keeps_the_generation(env: RefreshEnv) -> None:
    first = env.refresh()
    assert first["state"] == "COMPLETE"
    catalog = env.service().catalog
    snapshot = _state(catalog, env)
    encoded_before = len(env.adapter.image_calls)

    outcome = env.refresh()

    assert outcome["state"] == "COMPLETE"
    assert outcome["search_ready"] is True
    assert outcome["counters"]["enumerated"] == 3
    assert outcome["counters"]["unchanged_reused"] == 3
    assert outcome["counters"]["hash_targets"] == 0
    assert outcome["counters"]["hash_bytes"] == 0
    assert outcome["counters"]["content_delta_count"] == 0
    assert outcome["counters"]["location_delta_count"] == 0
    assert outcome["counters"]["new_assets"] == 0
    assert outcome["stages"]["semantic"]["state"] == "SKIPPED_NO_TARGETS"
    assert outcome["stages"]["semantic"]["encoded"] == 0
    assert outcome["stages"]["thumbnail"]["state"] == "SKIPPED_NO_TARGETS"
    assert outcome["stages"]["thumbnail"]["generated"] == 0
    assert outcome["stages"]["taken_time"]["state"] == "SKIPPED_NO_TARGETS"
    assert outcome["stages"]["taken_time"]["new_jobs"] == 0
    assert outcome["stages"]["gps"]["new_jobs"] == 0
    assert outcome["stages"]["face"]["state"] in ("SKIPPED_UNAVAILABLE", "SKIPPED_NO_TARGETS")
    assert outcome["stages"]["ocr"]["state"] in ("SKIPPED_UNAVAILABLE", "SKIPPED_NO_TARGETS")
    assert len(env.adapter.image_calls) == encoded_before
    assert _state(catalog, env) == snapshot


def test_no_op_refresh_releases_a_resident_semantic_worker_before_enrichment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from photo_search.refresh import pipeline

    class ClosingAdapter(StubPinnedAdapter):
        def __init__(self) -> None:
            super().__init__()
            self.closed = 0
            self.closed_under_slot: list[bool] = []

        def close(self) -> None:
            from photo_search.runtime.background_slot import background_slot_owned_by_current_thread
            self.closed_under_slot.append(background_slot_owned_by_current_thread())
            self.closed += 1

    adapter = ClosingAdapter()
    env = RefreshEnv.build(tmp_path, adapter=adapter, manifest=MANIFEST)
    try:
        env.refresh()
        assert env.context.query_encoder() is not None
        before = adapter.closed
        observed: list[Any] = []

        def enrichment(*args: Any, **kwargs: Any) -> dict[str, Any]:
            del args, kwargs
            observed.append(env.context._encoder)
            return {}

        monkeypatch.setattr(pipeline, "_enrichment_stages", enrichment)
        outcome = env.refresh()
        assert outcome["stages"]["semantic"]["state"] == "SKIPPED_NO_TARGETS"
        assert adapter.closed == before + 1
        assert adapter.closed_under_slot[-1]
        assert observed == [None]
    finally:
        env.close()


def test_semantic_release_failure_stops_before_face_or_ocr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from photo_search.refresh import pipeline

    class FailingCloseAdapter(StubPinnedAdapter):
        def __init__(self) -> None:
            super().__init__()
            self.close_calls = 0

        def close(self) -> None:
            self.close_calls += 1
            if self.close_calls == 2:
                raise OSError("synthetic semantic worker shutdown failure")

    adapter = FailingCloseAdapter()
    env = RefreshEnv.build(tmp_path, adapter=adapter, manifest=MANIFEST)
    try:
        env.refresh()
        assert env.context.query_encoder() is not None
        enriched: list[bool] = []

        def enrichment(*args: Any, **kwargs: Any) -> dict[str, Any]:
            del args, kwargs
            enriched.append(True)
            return {}

        monkeypatch.setattr(pipeline, "_enrichment_stages", enrichment)
        outcome = env.refresh()
        semantic = outcome["stages"]["semantic"]
        assert semantic["state"] == "FAILED"
        assert semantic["reason"] == "MODEL_RESOURCE_RELEASE_FAILED"
        assert semantic["model_resource_release_previous_reason"] == "SKIPPED_NO_TARGETS"
        assert enriched == []
    finally:
        env.close()


def _state(catalog: Any, env: RefreshEnv) -> dict[str, Any]:
    spec = env.adapter.spec() if env.adapter is not None else None
    return {
        "assets": catalog.read_one("SELECT COUNT(*) AS n FROM assets")["n"],
        "locations": catalog.read_one("SELECT COUNT(*) AS n FROM file_locations")["n"],
        # The refresh's own scan job is per run by design; every other job count is the
        # derived work the acceptance has to see as unchanged.
        "jobs": catalog.read_one(
            "SELECT COUNT(*) AS n FROM jobs WHERE task_type <> 'catalog_scan'"
        )["n"],
        "entries": catalog.read_one(
            "SELECT COUNT(*) AS n FROM index_entries WHERE state = 'CONFIRMED'"
        )["n"],
        "profile": catalog.read_one(
            "SELECT profile_id FROM active_search_profile WHERE state_id = 1"
        )["profile_id"],
        "generation": None
        if spec is None
        else semantic.generation_summary(
            catalog,
            space_id=str(spec.envelope["space_id"]),
            processor_id=str(spec.processor_id),
        ),
    }


def test_a_no_op_refresh_keeps_the_search_results(env: RefreshEnv) -> None:
    env.refresh()
    env.adapter.vectors["stable"] = query_vector_for(env.library / "photo-001.jpg")
    before = env.search("stable")["hits"]

    env.refresh()

    after = env.search("stable")["hits"]
    assert before and [item["asset_id"] for item in before] == [
        item["asset_id"] for item in after
    ]


# ---------------------------------------------------------- §14.12 delta-only processors
def test_a_small_delta_day_runs_every_stage_on_the_delta_only(env: RefreshEnv) -> None:
    env.refresh()
    # A library that is already in daily use has its thumbnails: the delta refresh must
    # reuse the published ones instead of regenerating them.
    env.service().generate_thumbnail()
    for index in range(5):
        write_jpeg(env.library / f"new-{index}.jpg", noise=200 + index)
    os.rename(env.library / "photo-002.jpg", env.library / "renamed-002.jpg")
    (env.library / "photo-001.jpg").unlink()
    missing_asset = asset_of(env, "photo-001.jpg")
    renamed_asset = asset_of(env, "photo-002.jpg")
    env.adapter.vectors["day delta"] = query_vector_for(env.library / "new-0.jpg")
    jobs_before = _processor_jobs(env)

    status = env.refresh()

    assert status["state"] == "COMPLETE"
    assert status["search_ready"] is True
    assert status["counters"]["enumerated"] == 7
    assert status["counters"]["unchanged_reused"] == 1
    assert status["counters"]["hash_targets"] == 6
    assert status["counters"]["new_assets"] == 5
    assert status["counters"]["rebound_assets"] == 1
    assert status["counters"]["locations_missing"] == 2
    assert status["counters"]["content_delta_count"] == 6
    assert status["counters"]["location_delta_count"] >= 7

    # Only the genuinely new content is encoded again; the rename reuses its embedding and
    # the deleted position keeps its asset.
    assert status["stages"]["semantic"]["encoded"] == 5
    assert status["stages"]["semantic"]["unconfirmed_content"] == 0
    assert status["stages"]["thumbnail"]["generated"] == 5
    assert status["stages"]["thumbnail"]["already_published"] == 1
    # taken-time's input revision carries the recorded observations, so it is a
    # location-delta consumer: the five new photos, the renamed position *and* the deleted
    # one (whose availability changed) get a new logical job.
    assert status["stages"]["taken_time"]["new_jobs"] == 7
    # GPS is a content-delta consumer keyed on the content hash: the five new photos and the
    # renamed one (which never had a GPS job) get one job each, the deleted asset none.
    assert status["stages"]["gps"]["new_jobs"] == 6
    assert status["stages"]["gps"]["state"] == "OK"
    jobs_after = _processor_jobs(env)
    assert jobs_after["image_embedding"] - jobs_before["image_embedding"] == 5
    assert jobs_after["geo_extract"] - jobs_before.get("geo_extract", 0) == 6
    assert (
        jobs_after["taken_time_extract"] - jobs_before.get("taken_time_extract", 0) == 7
    )
    row = env.service().catalog.read_one(
        "SELECT availability, asset_id FROM file_locations WHERE relative_path = 'photo-001.jpg'"
    )
    assert str(row["availability"]) == "MISSING"
    assert int(row["asset_id"]) == missing_asset
    assert asset_of(env, "renamed-002.jpg") == renamed_asset
    assert env.search("day delta")["hits"]

    # A second refresh of the same state must not repeat any of it.
    repeat = env.refresh()
    assert repeat["stages"]["semantic"]["encoded"] == 0
    assert repeat["stages"]["thumbnail"]["generated"] == 0
    assert repeat["stages"]["taken_time"]["new_jobs"] == 0
    assert repeat["stages"]["gps"]["new_jobs"] == 0
    assert _processor_jobs(env) == jobs_after


def _processor_jobs(env: RefreshEnv) -> dict[str, int]:
    """Per-task job counts without the refresh's own scan jobs (one per source per run)."""
    rows = env.service().catalog.read_all(
        "SELECT task_type, COUNT(*) AS n FROM jobs WHERE task_type <> 'catalog_scan' "
        "GROUP BY task_type ORDER BY task_type"
    )
    return {str(row["task_type"]): int(row["n"]) for row in rows}


def test_the_enrichment_stages_never_walk_the_whole_library(env: RefreshEnv) -> None:
    # The fixture's initial complete scan already confirmed every binding, so the first
    # refresh has no content delta: the enrichment stages have nothing to do even though the
    # semantic index itself still has to be built once.
    opening = env.refresh()
    assert opening["stages"]["semantic"]["encoded"] == 3
    assert opening["stages"]["thumbnail"]["state"] == "SKIPPED_NO_TARGETS"
    assert opening["stages"]["thumbnail"]["assets"] == 0
    assert opening["stages"]["taken_time"]["state"] == "SKIPPED_NO_TARGETS"
    assert opening["stages"]["gps"]["state"] == "SKIPPED_NO_TARGETS"
    assert opening["stages"]["face"]["state"] in ("SKIPPED_UNAVAILABLE", "SKIPPED_NO_TARGETS")

    write_jpeg(env.library / "one-more.jpg", noise=61)

    delta = env.refresh()

    assert delta["counters"]["enumerated"] == 4
    assert delta["stages"]["thumbnail"]["assets"] == 1
    assert delta["stages"]["taken_time"]["targets"] == 1
    assert delta["stages"]["gps"]["targets"] == 1
    assert delta["stages"]["semantic"]["encoded"] == 1


def test_arw_job_recovery_is_scoped_and_preserves_original_failure(env: RefreshEnv, monkeypatch) -> None:
    from photo_search.refresh import cr2_recovery

    catalog = env.service().catalog
    row = catalog.read_one(
        "SELECT a.asset_id,l.location_id,l.relative_path,l.source_id FROM assets a "
        "JOIN file_locations l ON l.asset_id=a.asset_id WHERE l.availability='PRESENT' LIMIT 1"
    )
    source = env.library / str(row["relative_path"])
    arw = source.with_suffix(".arw")
    source.rename(arw)
    payload = b"synthetic-arw-recovery"
    arw.write_bytes(payload)
    revision = hashlib.sha256(payload).hexdigest()
    asset_id = int(row["asset_id"])
    with catalog.write() as connection:
        connection.execute("UPDATE assets SET sha256=?,byte_size=? WHERE asset_id=?",
                           (revision, len(payload), asset_id))
        relative = arw.relative_to(env.library).as_posix()
        connection.execute("UPDATE file_locations SET relative_path=?,path_key=? WHERE location_id=?",
                           (relative, relative.casefold(), int(row["location_id"])))
        job_id = jobs.enqueue(connection, subject_type="asset", subject_id=str(asset_id),
                              input_revision=revision, task_type=face_contract.FACE_TASK_TYPE,
                              processor_id=face_contract.FACE_PROCESSOR_ID, now_ms=catalog.now_ms())
        connection.execute("UPDATE jobs SET state='FAILED',last_error_code='FORMAT_UNSUPPORTED',"
                           "last_error_message='old ARW error' WHERE job_id=?", (job_id,))
    monkeypatch.setattr(cr2_recovery, "is_arw", lambda path: Path(path) == arw)
    args = dict(data_root=env.data_root, asset_ids=[asset_id],
                task_type=face_contract.FACE_TASK_TYPE, processor_id=face_contract.FACE_PROCESSOR_ID,
                artifact_revision=face_contract.FACE_ARTIFACT_REVISION)
    assert recover_cr2_format_failures(catalog, source_ids=[999999], **args)["cr2_recovery_jobs"] == 0
    assert recover_cr2_format_failures(catalog, source_ids=[int(row["source_id"])], **args)["cr2_recovery_jobs"] == 1
    record = catalog.read_one("SELECT * FROM cr2_job_recoveries WHERE job_id=?", (job_id,))
    assert record["source_error_message"] == "old ARW error"
    with catalog.write() as connection:
        connection.execute("UPDATE jobs SET state='FAILED',last_error_code='FORMAT_UNSUPPORTED' "
                           "WHERE job_id=?", (job_id,))
    assert recover_cr2_format_failures(catalog, source_ids=[int(row["source_id"])], **args)["cr2_recovery_jobs"] == 0


def test_cr2_format_failure_is_recovered_once_and_original_error_is_retained(
    env: RefreshEnv, monkeypatch,
) -> None:
    catalog = env.service().catalog
    asset = catalog.read_one(
        "SELECT a.asset_id,l.location_id,l.relative_path FROM assets a "
        "JOIN file_locations l ON l.asset_id=a.asset_id WHERE l.availability='PRESENT' "
        "ORDER BY a.asset_id LIMIT 1"
    )
    assert asset is not None
    asset_id = int(asset["asset_id"])
    original = env.library / str(asset["relative_path"])
    cr2_path = original.with_suffix(".cr2")
    if cr2_path.exists():
        cr2_path.unlink()
    original.rename(cr2_path)
    content = b"II*\x00\x08\x00\x00\x00CR\x02\x00synthetic-cr2"
    cr2_path.write_bytes(content)
    revision = hashlib.sha256(content).hexdigest()
    with catalog.write() as connection:
        connection.execute(
            "UPDATE assets SET sha256=?,byte_size=? WHERE asset_id=?",
            (revision, len(content), asset_id),
        )
        relative = cr2_path.relative_to(env.library).as_posix()
        connection.execute(
            "UPDATE file_locations SET relative_path=?,path_key=? WHERE location_id=?",
            (relative, relative.casefold(), int(asset["location_id"])),
        )
        job_id = jobs.enqueue(
            connection,
            subject_type="asset",
            subject_id=str(asset_id),
            input_revision=revision,
            task_type=face_contract.FACE_TASK_TYPE,
            processor_id=face_contract.FACE_PROCESSOR_ID,
            now_ms=catalog.now_ms(),
        )
        connection.execute(
            "UPDATE jobs SET state='FAILED',attempts=1,last_error_code='FORMAT_UNSUPPORTED',"
            "last_error_message='legacy CR2 format unsupported' WHERE job_id=?",
            (job_id,),
        )

    # A source revision can change after candidate classification. The transactional CAS
    # must recheck the current asset SHA before writing a durable marker or requeueing.
    stale_job = catalog.read_one("SELECT * FROM jobs WHERE job_id=?", (job_id,))
    assert stale_job is not None
    with catalog.write() as connection:
        connection.execute("UPDATE assets SET sha256=? WHERE asset_id=?", ("f" * 64, asset_id))
    assert _rewind_once(catalog, stale_job) is False
    assert catalog.read_one(
        "SELECT 1 FROM cr2_job_recoveries WHERE job_id=?", (job_id,)
    ) is None
    assert catalog.read_one("SELECT state FROM jobs WHERE job_id=?", (job_id,))["state"] == "FAILED"

    with catalog.write() as connection:
        connection.execute("UPDATE assets SET sha256=? WHERE asset_id=?", (revision, asset_id))

    captured: list[tuple[str, tuple[Any, ...]]] = []
    read_all = catalog.read_all

    def capture(sql: str, parameters: Sequence[Any] = ()):
        captured.append((sql, tuple(parameters)))
        return read_all(sql, parameters)

    monkeypatch.setattr(catalog, "read_all", capture)
    first = recover_cr2_format_failures(
        catalog,
        data_root=env.data_root,
        asset_ids=[asset_id],
        source_ids=[1],
        task_type=face_contract.FACE_TASK_TYPE,
        processor_id=face_contract.FACE_PROCESSOR_ID,
        artifact_revision=face_contract.FACE_ARTIFACT_REVISION,
    )
    assert first["cr2_recovery_jobs"] == 1
    candidate_query = next(sql for sql, _ in captured if "FROM jobs j JOIN assets a" in sql)
    artifact_query = next(
        sql for sql, _ in captured
        if "FROM artifacts WHERE processor_id=? AND input_revision IN (" in sql
    )
    candidate_params = next(params for sql, params in captured if sql == candidate_query)
    artifact_params = next(params for sql, params in captured if sql == artifact_query)
    candidate_plan = read_all("EXPLAIN QUERY PLAN " + candidate_query, candidate_params)
    artifact_plan = read_all("EXPLAIN QUERY PLAN " + artifact_query, artifact_params)
    candidate_details = " ".join(str(row["detail"]) for row in candidate_plan)
    artifact_details = " ".join(str(row["detail"]) for row in artifact_plan)
    assert "idx_jobs_subject" in candidate_details
    assert "SCAN j" not in candidate_details
    assert "SEARCH artifacts USING INDEX sqlite_autoindex_artifacts_2" in artifact_details
    assert "sqlite_autoindex_artifacts_2" in artifact_details
    assert "SCAN artifacts" not in artifact_details
    assert "input_revision IN" in artifact_query
    assert "artifact_type='structured'" in artifact_query
    assert "job_id IN" not in artifact_query
    assert catalog.read_one("SELECT state FROM jobs WHERE job_id=?", (job_id,))["state"] == "QUEUED"
    saved = catalog.read_one("SELECT * FROM cr2_job_recoveries WHERE job_id=?", (job_id,))
    assert saved["source_error_code"] == "FORMAT_UNSUPPORTED"
    assert saved["source_error_message"] == "legacy CR2 format unsupported"

    # A later failure on the same logical job is not automatically resurrected again.
    with catalog.write() as connection:
        connection.execute(
            "UPDATE jobs SET state='FAILED',attempts=1,last_error_code='FORMAT_UNSUPPORTED',"
            "last_error_message='still unsupported' WHERE job_id=?",
            (job_id,),
        )
    second = recover_cr2_format_failures(
        catalog,
        data_root=env.data_root,
        asset_ids=[asset_id],
        source_ids=[1],
        task_type=face_contract.FACE_TASK_TYPE,
        processor_id=face_contract.FACE_PROCESSOR_ID,
        artifact_revision=face_contract.FACE_ARTIFACT_REVISION,
    )
    assert second["cr2_recovery_jobs"] == 0
    assert second["cr2_recovery_already_attempted"] == 1
    assert catalog.read_one("SELECT state FROM jobs WHERE job_id=?", (job_id,))["state"] == "FAILED"
    before_empty_scope = len(captured)
    empty_scope = recover_cr2_format_failures(
        catalog,
        data_root=env.data_root,
        asset_ids=[asset_id],
        source_ids=[],
        task_type=face_contract.FACE_TASK_TYPE,
        processor_id=face_contract.FACE_PROCESSOR_ID,
        artifact_revision=face_contract.FACE_ARTIFACT_REVISION,
    )
    assert empty_scope["cr2_recovery_candidates"] == 0
    assert len(captured) == before_empty_scope


def test_cr2_recovery_honors_shared_manual_auto_source_detail_artifact(env: RefreshEnv) -> None:
    """The logical artifact may belong to the other job sharing its content identity."""
    catalog = env.service().catalog
    asset = catalog.read_one(
        "SELECT a.asset_id,l.location_id,l.relative_path FROM assets a "
        "JOIN file_locations l ON l.asset_id=a.asset_id WHERE l.availability='PRESENT' "
        "ORDER BY a.asset_id LIMIT 1"
    )
    assert asset is not None
    asset_id = int(asset["asset_id"])
    original = env.library / str(asset["relative_path"])
    cr2_path = original.with_suffix(".cr2")
    if cr2_path.exists():
        cr2_path.unlink()
    original.rename(cr2_path)
    content = b"II*\x00\x08\x00\x00\x00CR\x02\x00shared-source-detail"
    cr2_path.write_bytes(content)
    revision = hashlib.sha256(content).hexdigest()
    now_ms = catalog.now_ms()
    with catalog.write() as connection:
        connection.execute(
            "UPDATE assets SET sha256=?,byte_size=? WHERE asset_id=?",
            (revision, len(content), asset_id),
        )
        relative = cr2_path.relative_to(env.library).as_posix()
        connection.execute(
            "UPDATE file_locations SET relative_path=?,path_key=? WHERE location_id=?",
            (relative, relative.casefold(), int(asset["location_id"])),
        )
        manual_job_id = jobs.enqueue(
            connection,
            subject_type="asset",
            subject_id=str(asset_id),
            input_revision=revision,
            task_type=face_contract.FACE_DETAIL_TASK_TYPE,
            processor_id=face_contract.FACE_PROCESSOR_ID,
            now_ms=now_ms,
        )
        automatic_job_id = jobs.enqueue(
            connection,
            subject_type="asset",
            subject_id=str(asset_id),
            input_revision=revision,
            task_type=face_contract.FACE_DETAIL_AUTO_TASK_TYPE,
            processor_id=face_contract.FACE_PROCESSOR_ID,
            now_ms=now_ms,
        )
        connection.execute(
            "UPDATE jobs SET state='SUCCEEDED',attempts=1 WHERE job_id=?", (manual_job_id,)
        )
        connection.execute(
            "UPDATE jobs SET state='FAILED',attempts=1,last_error_code='FORMAT_UNSUPPORTED',"
            "last_error_message='legacy automatic detail decode failure' WHERE job_id=?",
            (automatic_job_id,),
        )

    payload = {
        "processor_id": face_contract.FACE_PROCESSOR_ID,
        "input_revision": revision,
        "spec_revision": face_contract.FACE_DETAIL_SPEC_REVISION,
        "artifact_revision": face_contract.FACE_DETAIL_ARTIFACT_REVISION,
    }
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    checksum = hashlib.sha256(body).hexdigest()
    storage_uri = f"artifacts/pending/test/{checksum}.json"
    artifact_path = env.data_root / storage_uri
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_bytes(body)
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO artifacts(artifact_id,processor_id,input_revision,artifact_type,"
            "artifact_revision,media_type,checksum_sha256,byte_size,storage_uri,space_id,"
            "dimension,job_id,lifecycle_state,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,NULL,NULL,?,'PUBLISHED',?,?)",
            (
                "face-document:shared-manual-auto-detail",
                face_contract.FACE_PROCESSOR_ID,
                revision,
                "structured",
                face_contract.FACE_DETAIL_ARTIFACT_REVISION,
                "application/json",
                checksum,
                len(body),
                storage_uri,
                manual_job_id,
                now_ms,
                now_ms,
            ),
        )

    result = recover_cr2_format_failures(
        catalog,
        data_root=env.data_root,
        asset_ids=[asset_id],
        source_ids=[1],
        task_type=face_contract.FACE_DETAIL_AUTO_TASK_TYPE,
        processor_id=face_contract.FACE_PROCESSOR_ID,
        artifact_revision=face_contract.FACE_DETAIL_ARTIFACT_REVISION,
    )
    assert result["cr2_recovery_jobs"] == 0
    assert result["cr2_recovery_published_skips"] == 1
    assert catalog.read_one(
        "SELECT state FROM jobs WHERE job_id=?", (automatic_job_id,)
    )["state"] == "FAILED"
    assert catalog.read_one(
        "SELECT job_id FROM artifacts WHERE input_revision=? AND artifact_revision=?",
        (revision, face_contract.FACE_DETAIL_ARTIFACT_REVISION),
    )["job_id"] == manual_job_id
    assert catalog.read_one(
        "SELECT 1 FROM cr2_job_recoveries WHERE job_id=?", (automatic_job_id,)
    ) is None


def test_asset_target_queries_and_face_job_lookup_are_bounded(env: RefreshEnv, monkeypatch) -> None:
    catalog = env.service().catalog
    asset_ids = [
        int(row["asset_id"])
        for row in catalog.read_all("SELECT asset_id FROM assets ORDER BY asset_id LIMIT 2")
    ]
    assert asset_ids
    calls: list[tuple[str, tuple[Any, ...]]] = []
    original_read_all = catalog.read_all

    def capture(sql: str, parameters: Sequence[Any] = ()):
        calls.append((sql, tuple(parameters)))
        return original_read_all(sql, parameters)

    monkeypatch.setattr(catalog, "read_all", capture)
    for targeter in (face_service.face_targets, ocr_service.ocr_targets):
        selected = targeter(catalog, asset_ids=asset_ids)
        assert [row["asset_id"] for row in selected] == asset_ids
        sql, parameters = calls[-1]
        assert "a.asset_id IN" in sql
        assert tuple(asset_ids) == parameters[: len(asset_ids)]
        assert "LIMIT" not in sql or "a.asset_id IN" in sql

    assert face_service.face_targets(catalog, asset_ids=[]) == []
    assert len(calls) == 2  # empty scopes issue no SQL

    targets = [
        {"asset_id": asset_ids[0], "input_revision": "a" * 64},
        {"asset_id": asset_ids[1], "input_revision": "b" * 64},
    ]
    with catalog.write() as connection:
        for target in targets:
            jobs.enqueue(
                connection,
                subject_type="asset",
                subject_id=str(target["asset_id"]),
                input_revision=str(target["input_revision"]),
                task_type=face_contract.FACE_TASK_TYPE,
                processor_id=face_contract.FACE_PROCESSOR_ID,
                now_ms=catalog.now_ms(),
            )
    found = face_service._job_ids_for_targets(
        catalog,
        targets,
        task_type=face_contract.FACE_TASK_TYPE,
        processor_id=face_contract.FACE_PROCESSOR_ID,
    )
    assert len(found) == 2
    assert len(calls) == 3  # one batched lookup, not one read per asset
    assert "subject_id IN" in calls[-1][0]


def test_cr2_published_document_requires_matching_profile_identity() -> None:
    face_doc = {
        "processor_id": face_contract.FACE_PROCESSOR_ID,
        "input_revision": "a" * 64,
    }
    assert _published_document_matches(
        face_doc,
        task_type=face_contract.FACE_TASK_TYPE,
        processor_id=face_contract.FACE_PROCESSOR_ID,
        input_revision="a" * 64,
        artifact_revision=face_contract.FACE_ARTIFACT_REVISION,
    )
    assert not _published_document_matches(
        {**face_doc, "processor_id": "other-face-profile"},
        task_type=face_contract.FACE_TASK_TYPE,
        processor_id=face_contract.FACE_PROCESSOR_ID,
        input_revision="a" * 64,
        artifact_revision=face_contract.FACE_ARTIFACT_REVISION,
    )
    assert not _published_document_matches(
        {
            **face_doc,
            "spec_revision": face_contract.FACE_DETAIL_SPEC_REVISION,
            "artifact_revision": face_contract.FACE_DETAIL_ARTIFACT_REVISION,
        },
        task_type=face_contract.FACE_TASK_TYPE,
        processor_id=face_contract.FACE_PROCESSOR_ID,
        input_revision="a" * 64,
        artifact_revision=face_contract.FACE_ARTIFACT_REVISION,
    )


def test_a_failing_face_or_ocr_processor_never_blocks_search_ready(env: RefreshEnv) -> None:
    status = env.refresh()
    assert status["search_ready"] is True
    for name in ("face", "ocr"):
        payload = status["stages"][name]
        assert payload["state"] in ("SKIPPED_UNAVAILABLE", "OK", "SKIPPED_NO_TARGETS"), payload
    assert status["state"] == "COMPLETE"
    assert status["errors"] == [] or all(
        entry["code"] == "RUNTIME_CAPABILITY_UNAVAILABLE" for entry in status["errors"]
    )


def test_one_refused_photo_never_blocks_the_rest(env: RefreshEnv) -> None:
    """Card §12: a single bad photo must not stop the other new assets or the search path."""
    assert env.refresh()["search_ready"] is True
    write_jpeg(env.library / "good-new.jpg", noise=88)
    write_jpeg(env.library / "broken-new.jpg", noise=89)
    env.adapter.vectors["good new"] = query_vector_for(env.library / "good-new.jpg")

    status = env.refresh()

    assert status["search_ready"] is True
    assert status["state"] == "PARTIAL_FAILED"
    assert status["stages"]["semantic"]["required"] == 2
    assert status["stages"]["semantic"]["confirmed"] == 1
    assert status["stages"]["semantic"]["failed_assets"] == 1
    assert status["stages"]["semantic"]["unconfirmed_content"] == 0
    assert status["stages"]["thumbnail"]["generated"] == 2
    hits = env.search("good new")["hits"]
    assert [int(item["asset_id"]) for item in hits][:1] == [asset_of(env, "good-new.jpg")]
    # The refused photo keeps its catalogued identity and a durable job to retry.
    assert asset_of(env, "broken-new.jpg") > 0
    assert status["counters"]["hash_targets"] == 2
    assert "semantic-content" in status["failed_stages"]


def test_a_non_image_change_is_out_of_scope_not_a_failure(env: RefreshEnv) -> None:
    """A changed document in the source tree is not an image the index is about (P4-02Q)."""
    assert env.refresh()["search_ready"] is True
    notes = env.library / "notes.txt"
    notes.write_text("not a photo", encoding="utf-8")
    os.utime(notes, ns=((1_700_000_000_000 - 3_600_000) * 1_000_000,) * 2)

    status = env.refresh()

    assert status["search_ready"] is True
    assert status["state"] == "COMPLETE"
    assert status["counters"]["new_assets"] == 0
    assert status["stages"]["semantic"]["required"] == 0
    assert status["stages"]["semantic"]["out_of_scope"]["labels"] == {}


# ------------------------------------------------------------- §14.17/§14.18 sources
def test_a_source_scoped_refresh_leaves_the_other_source_alone(tmp_path: Path) -> None:
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        second = tmp_path / "second-library"
        write_jpeg(second / "other-0.jpg", noise=5)
        other = env.service().register_source(display_name="second", root_path=second)
        env.refresh()
        write_jpeg(env.library / "first-extra.jpg", noise=9)
        write_jpeg(second / "other-extra.jpg", noise=11)
        scans_before = len(env.service().catalog.read_all("SELECT scan_id FROM scan_runs"))

        status = env.refresh(source_ids=[1])

        assert status["counters"]["sources_requested"] == 1
        assert status["counters"]["sources_scanned"] == 1
        assert status["counters"]["hash_targets"] == 1
        scans = env.service().catalog.read_all(
            "SELECT scan_id, source_id FROM scan_runs ORDER BY scan_id"
        )
        assert len(scans) == scans_before + 1
        assert int(scans[-1]["source_id"]) == 1
        other_row = env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM file_locations WHERE source_id = ? AND asset_id IS NULL",
            (int(other["source_id"]),),
        )
        assert int(other_row["n"]) == 0
        assert (
            env.service().catalog.read_one(
                "SELECT COUNT(*) AS n FROM file_locations WHERE relative_path = 'other-extra.jpg'"
            )["n"]
            == 0
        )
    finally:
        env.close()


def test_a_global_refresh_reports_a_cross_source_move_as_location_changes(tmp_path: Path) -> None:
    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=2, adapter=adapter, manifest=MANIFEST)
    try:
        second = tmp_path / "second-library"
        second.mkdir()
        env.service().register_source(display_name="second", root_path=second)
        initial = env.refresh()
        assert initial["counters"]["sources_scanned"] == 2

        source_path = env.library / "photo-000.jpg"
        moved_asset = asset_of(env, "photo-000.jpg")
        os.rename(source_path, second / source_path.name)

        status = env.refresh()

        assert status["counters"]["sources_requested"] == 2
        assert status["counters"]["sources_scanned"] == 2
        assert status["counters"]["locations_added"] == 1
        assert status["counters"]["locations_missing"] == 1
        assert status["counters"]["new_assets"] == 0
        assert status["counters"]["rebound_assets"] == 1
        rows = env.service().catalog.read_all(
            "SELECT source_id, relative_path, availability, asset_id "
            "FROM file_locations WHERE relative_path = 'photo-000.jpg' ORDER BY source_id"
        )
        assert [(int(row["source_id"]), str(row["availability"]), int(row["asset_id"])) for row in rows] == [
            (1, "MISSING", moved_asset),
            (2, "PRESENT", moved_asset),
        ]
    finally:
        env.close()


def test_an_offline_source_does_not_stop_the_others(tmp_path: Path) -> None:
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        second = tmp_path / "second-library"
        write_jpeg(second / "other-0.jpg", noise=5)
        env.service().register_source(display_name="second", root_path=second)
        env.refresh()

        offline = tmp_path / "library-offline"
        os.rename(env.library, offline)
        write_jpeg(second / "other-extra.jpg", noise=13)
        try:
            status = env.refresh()
        finally:
            os.rename(offline, env.library)

        assert status["counters"]["sources_failed"] == 1
        assert status["counters"]["sources_scanned"] == 1
        assert status["counters"]["hash_targets"] == 1
        assert [entry["code"] for entry in status["errors"]] == ["SOURCE_OFFLINE"]
        # The offline source produced no MISSING fact.
        rows = env.service().catalog.read_all(
            "SELECT availability FROM file_locations WHERE source_id = 1"
        )
        assert {str(row["availability"]) for row in rows} == {"PRESENT"}
        assert (
            env.service().catalog.read_one(
                "SELECT COUNT(*) AS n FROM file_locations WHERE relative_path = 'other-extra.jpg'"
            )["n"]
            == 1
        )
        assert status["search_ready"] is True
    finally:
        env.close()


# ----------------------------------------------------------------- §14.19/§14.21 recovery
def test_an_interrupted_scan_is_continued_by_the_next_refresh(env: RefreshEnv) -> None:
    from photo_search.ingestion.scanner import SCAN_MODE_FAST, ScanInterrupted, execute_scan

    env.adapter.vectors["canary"] = query_vector_for(env.library / "photo-000.jpg")
    assert env.refresh()["state"] == "COMPLETE"
    catalog = env.service().catalog
    first_assets = int(catalog.read_one("SELECT COUNT(*) AS n FROM assets")["n"])

    # A refresh whose scan is killed mid-content-pass leaves exactly the durable facts of the
    # completed positions; nothing negative and nothing half-bound.
    write_jpeg(env.library / "arrival.jpg", noise=41)
    env.adapter.vectors["arrival"] = query_vector_for(env.library / "arrival.jpg")
    with pytest.raises(ScanInterrupted):
        execute_scan(env.service(), 1, mode=SCAN_MODE_FAST, interrupt_after=0)
    assert (
        catalog.read_one(
            "SELECT COUNT(*) AS n FROM file_locations WHERE availability = 'PRESENT' "
            "AND asset_id IS NULL"
        )["n"]
        == 1
    )
    assert catalog.read_one("SELECT COUNT(*) AS n FROM assets")["n"] == first_assets

    env.clock.advance(61_000)
    status = env.refresh()

    assert status["state"] == "COMPLETE"
    assert status["search_ready"] is True
    assert status["counters"]["hash_targets"] == 1
    assert status["stages"]["semantic"]["encoded"] == 1
    assert int(catalog.read_one("SELECT COUNT(*) AS n FROM assets")["n"]) == first_assets + 1
    assert catalog.read_one(
        "SELECT COUNT(*) AS n FROM file_locations WHERE availability = 'PRESENT' "
        "AND asset_id IS NULL"
    )["n"] == 0
    assert catalog.read_one("SELECT COUNT(*) AS n FROM search_projection_queue")["n"] == 0
    assert env.search("arrival")["hits"]


def test_a_repeat_refresh_after_completion_changes_nothing(env: RefreshEnv) -> None:
    assert env.refresh()["state"] == "COMPLETE"
    catalog = env.service().catalog
    before = _processor_jobs(env)

    again = env.refresh()

    assert again["counters"]["hash_targets"] == 0
    assert again["stages"]["semantic"]["encoded"] == 0
    assert _processor_jobs(env) == before
    assert (
        catalog.read_one(
            "SELECT COUNT(*) AS n FROM file_locations WHERE availability = 'PRESENT' "
            "AND asset_id IS NULL"
        )["n"]
        == 0
    )


# ------------------------------------------------------------------------- §14.21 search
def test_a_refresh_in_flight_never_refuses_a_legal_search(tmp_path: Path) -> None:
    """P4-02V keeps holding: the refresh's own writes must not turn a search into an error."""
    adapter = StubPinnedAdapter()
    releases = {"count": 0}
    entered = threading.Event()

    def executor(service: Any, status: Any, source_ids: Any) -> dict:
        from photo_search.ingestion.scanner import SCAN_MODE_FAST, execute_scan
        from photo_search.refresh.pipeline import refresh_library

        refresh_library(
            service, status, source_ids=source_ids, encoder_factory=lambda: adapter,
            manifest_path=MANIFEST, enrich=False,
        )
        entered.set()
        # Keep the writer busy with extra fast scans while the test searches.
        for _ in range(6):
            if releases["count"]:
                break
            execute_scan(service, 1, mode=SCAN_MODE_FAST)
        return status.snapshot()

    env = RefreshEnv.build(
        tmp_path, photos=60, adapter=adapter, manifest=MANIFEST, refresher_executor=executor,
        enrich=False,
    )
    try:
        assert env.refresh()["state"] == "COMPLETE"
        adapter.vectors["canary"] = query_vector_for(env.library / "photo-000.jpg")

        async def scenario(client: AsyncClient) -> list[dict]:
            csrf = await env.authenticate(client)
            await client.post(
                "/api/v1/library/refresh", json={}, headers=env.post_headers(csrf)
            )
            assert entered.wait(timeout=30), "the refresh worker never started"
            observed: list[dict] = []
            for _ in range(12):
                response = await client.post(
                    "/api/v1/search",
                    json={"request_id": "p4-02y-inflight", "text": "canary", "page_size": 5},
                    headers=env.post_headers(csrf),
                )
                observed.append({"status": response.status_code, "body": response.json()})
            releases["count"] = 1
            return observed

        observed = env.scenario(scenario)
        assert env.context.refresher().wait_idle(timeout=180)
        assert observed, "no search was issued"
        assert {item["status"] for item in observed} == {200}
        states = {str(item["body"]["state"]) for item in observed}
        assert states <= {"OK", "LAGGING"}, states
        assert not [
            item
            for item in observed
            if str(item["body"].get("state")) not in ("OK", "LAGGING")
        ]
        assert all(item["body"]["hits"] for item in observed if item["body"]["state"] == "OK")
    finally:
        releases["count"] = 1
        env.context.refresher().wait_idle(timeout=180)
        env.close()


def test_refresh_cancelled_before_scan_is_not_reported_complete(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search.refresh import pipeline
    from photo_search.refresh.state import RefreshStatus

    def unexpected_scan(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("cancelled refresh started a scan")

    monkeypatch.setattr(pipeline, "_scan_one", unexpected_scan)
    status = RefreshStatus(refresh_id="cancel-test", source_ids=[1], batch_size=10, started_at_ms=0)
    result = pipeline.refresh_library(
        env.service(), status, source_ids=[1], cancel_check=lambda: True,
    )
    assert result["state"] == "FAILED"
    assert result["failed_stages"] == ["cancelled"]
    assert result["errors"][-1]["code"] == "CANCELLED"


def test_cancel_between_enrichment_stages_prevents_new_work(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search.refresh import pipeline
    from photo_search.refresh.state import RefreshStatus

    cancelled = threading.Event()
    calls = []

    def fake_stage(_status, name, _runner):
        calls.append(name)
        cancelled.set()
        return {"state": "OK"}

    monkeypatch.setattr(pipeline, "_stage", fake_stage)
    status = RefreshStatus(refresh_id="cancel-stages", source_ids=[1], batch_size=10, started_at_ms=0)
    result = pipeline._enrichment_stages(
        env.service(), status, content_delta={1}, location_delta=set(), delta_overflow=False,
        encoder_factory=None, manifest_path=None, device="cpu", device_policy="cpu_allowed",
        cancel_check=cancelled.is_set,
    )
    assert calls == ["thumbnail"]
    assert list(result) == ["thumbnail"]


@pytest.mark.parametrize(
    ("waiting", "stopped", "reason"),
    [(True, False, "BACKGROUND_MODEL_SLOT_BUSY"), (True, True, "CANCELLED")],
)
def test_ocr_stage_reports_deferred_work_instead_of_success(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch, waiting: bool, stopped: bool, reason: str,
) -> None:
    from photo_search.refresh import pipeline

    asset_id = asset_of(env, "photo-000.jpg")
    monkeypatch.setattr("photo_search.ocr.weights.resolve_and_verify", lambda _root: None)
    monkeypatch.setattr(ocr_service, "ocr_targets", lambda *_args, **_kwargs: [{"asset_id": asset_id}])
    monkeypatch.setattr(ocr_service, "enqueue_targets", lambda *_args, **_kwargs: {"queued": 1})
    monkeypatch.setattr(ocr_service, "run_queue", lambda *_args, **_kwargs: {
        "steps": 0, "pending_jobs": 1, "waiting_gpu": waiting, "stopped": stopped,
    })
    result = pipeline._ocr_stage(env.service().catalog, env.data_root, {asset_id})
    assert result["state"] == "FAILED"
    assert result["reason"] == reason
    assert result["pending_jobs"] == 1


def test_face_queue_reports_busy_without_losing_pending_job(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search.runtime.background_slot import background_model_slot

    asset_id = asset_of(env, "photo-000.jpg")
    catalog = env.service().catalog
    targets = face_service.face_targets(catalog, asset_ids=[asset_id])
    face_service.enqueue_targets(catalog, targets, now_ms=catalog.now_ms())
    lock = threading.RLock()
    held = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", lock)
    monkeypatch.setattr(face_service, "background_model_slot", lambda **kwargs: background_model_slot(
        timeout=0.05, cancel_check=kwargs.get("cancel_check"),
    ))
    def holder():
        with lock:
            held.set()
            assert release.wait(3)
    thread = threading.Thread(target=holder, daemon=True)
    thread.start()
    try:
        assert held.wait(2)
        result = face_service.run_queue(catalog, data_root=env.data_root)
        assert result["reason"] == "BACKGROUND_MODEL_SLOT_BUSY"
        assert result["steps"] == 0
        assert result["pending_jobs"] >= 1
        rows = catalog.read_all("SELECT state,attempts,lease_token FROM jobs WHERE task_type=?", (
            face_contract.FACE_TASK_TYPE,
        ))
        assert len(rows) == 1
        assert (rows[0]["state"], rows[0]["attempts"], rows[0]["lease_token"]) == ("QUEUED", 0, None)
    finally:
        release.set()
        thread.join(timeout=2)


def test_build_reuses_one_ocr_cache_across_scope_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from photo_search.refresh import pipeline

    seen = []
    def fake_ocr(_catalog, _root, assets, **kwargs):
        seen.append((set(assets), kwargs["engine_cache"]))
        return {"state": "OK", "targets": len(assets), "steps": 1}
    def two_pages(_catalog, *, scopes, runner, cancel_check):
        runner({1})
        runner({2})
        return {"state": "OK"}
    def only_ocr(_status, name, runner):
        return runner() if name == "ocr" else {"state": "SKIPPED"}
    class Status:
        def set_stage(self, _name, _payload):
            pass
    monkeypatch.setattr(pipeline, "_ocr_stage", fake_ocr)
    monkeypatch.setattr(pipeline, "_drain_scope", two_pages)
    monkeypatch.setattr(pipeline, "_stage", only_ocr)
    pipeline._enrichment_stages(
        SimpleNamespace(catalog=object(), data_root="synthetic"), Status(),
        mode=pipeline.REFRESH_MODE_BUILD, content_delta=set(), location_delta=set(),
        delta_overflow=False, encoder_factory=None, manifest_path=None, device="cpu",
        device_policy="cpu_allowed", cancel_check=None,
    )
    assert [item[0] for item in seen] == [{1}, {2}]
    assert seen[0][1] is seen[1][1]


@pytest.mark.parametrize("reason", ["CANCELLED", "BACKGROUND_MODEL_SLOT_BUSY"])
def test_scoped_drain_stops_all_sources_on_global_ocr_wait_or_cancel(
    monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    from photo_search.refresh import pipeline

    pages, calls = [], []
    def page(_catalog, *, source_id, after_asset_id, limit):
        pages.append(source_id)
        return [int(source_id)]
    def runner(assets):
        calls.append(assets)
        return {"state": pipeline.STAGE_FAILED, "reason": reason}
    monkeypatch.setattr(pipeline, "_scoped_asset_page", page)
    result = pipeline._drain_scope(object(), scopes=[1, 2], runner=runner, cancel_check=None)
    assert result["state"] == pipeline.STAGE_FAILED and result["reason"] == reason
    assert pages == [1] and calls == [{1}]


def test_scoped_drain_cancels_before_any_source_work(monkeypatch: pytest.MonkeyPatch) -> None:
    from photo_search.refresh import pipeline

    monkeypatch.setattr(
        pipeline, "_scoped_asset_page", lambda *_args, **_kwargs: pytest.fail("unexpected page read"),
    )
    result = pipeline._drain_scope(
        object(), scopes=[1, 2], runner=lambda _assets: pytest.fail("unexpected work"),
        cancel_check=lambda: True,
    )
    assert result["state"] == pipeline.STAGE_FAILED and result["reason"] == "CANCELLED"
    assert result["assets"] == 0 and result["pages"] == 0


def test_scoped_drain_counts_only_executed_pages_when_cancelled(monkeypatch: pytest.MonkeyPatch) -> None:
    from photo_search.refresh import pipeline

    cancelled = [False]
    sources = []
    def page(_catalog, *, source_id, after_asset_id, limit):
        sources.append(source_id)
        return [int(source_id)]
    def runner(_assets):
        cancelled[0] = True
        return {"state": pipeline.STAGE_OK, "steps": 1}
    monkeypatch.setattr(pipeline, "_scoped_asset_page", page)
    result = pipeline._drain_scope(
        object(), scopes=[1, 2], runner=runner, cancel_check=lambda: cancelled[0],
    )
    assert result["state"] == pipeline.STAGE_FAILED and result["reason"] == "CANCELLED"
    assert result["pages"] == 1 and result["assets"] == 1 and sources == [1]


def test_ocr_stage_cancels_before_weight_validation_or_enqueue(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search.refresh import pipeline

    monkeypatch.setattr(
        "photo_search.ocr.weights.resolve_and_verify",
        lambda *_args: pytest.fail("unexpected weight check"),
    )
    monkeypatch.setattr(
        ocr_service, "enqueue_targets", lambda *_args, **_kwargs: pytest.fail("unexpected enqueue"),
    )
    asset = asset_of(env, "photo-000.jpg")
    result = pipeline._ocr_stage(
        env.service().catalog, env.data_root, {asset}, cancel_check=lambda: True,
    )
    assert result["state"] == pipeline.STAGE_FAILED and result["reason"] == "CANCELLED"
    assert result["queued"] == 0


def test_scoped_drain_short_final_page_reports_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    from photo_search.refresh import pipeline

    cancelled = [False]
    monkeypatch.setattr(pipeline, "_scoped_asset_page", lambda *_args, **_kwargs: [1])
    def runner(_assets):
        cancelled[0] = True
        return {"state": pipeline.STAGE_OK, "steps": 1}
    result = pipeline._drain_scope(
        object(), scopes=[1], runner=runner, cancel_check=lambda: cancelled[0],
    )
    assert result["state"] == pipeline.STAGE_FAILED and result["reason"] == "CANCELLED"
    assert result["pages"] == 1 and result["assets"] == 1


def test_ocr_cancel_during_weight_check_prevents_recovery_and_enqueue(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search.refresh import pipeline

    cancelled = [False]
    def verify(_root):
        cancelled[0] = True
    monkeypatch.setattr("photo_search.ocr.weights.resolve_and_verify", verify)
    monkeypatch.setattr(
        ocr_service, "ocr_targets", lambda *_args, **_kwargs: pytest.fail("unexpected target query"),
    )
    monkeypatch.setattr(
        ocr_service, "enqueue_targets", lambda *_args, **_kwargs: pytest.fail("unexpected enqueue"),
    )
    asset = asset_of(env, "photo-000.jpg")
    result = pipeline._ocr_stage(
        env.service().catalog, env.data_root, {asset}, recover_cr2=True,
        cancel_check=lambda: cancelled[0],
    )
    assert result["state"] == pipeline.STAGE_FAILED and result["reason"] == "CANCELLED"
    assert result["queued"] == 0


def test_ocr_cancel_during_recovery_prevents_enqueue(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search.refresh import cr2_recovery, pipeline

    cancelled = [False]
    monkeypatch.setattr("photo_search.ocr.weights.resolve_and_verify", lambda *_args: None)
    asset = asset_of(env, "photo-000.jpg")
    monkeypatch.setattr(ocr_service, "ocr_targets", lambda *_args, **_kwargs: [{"asset_id": asset}])
    def recover(*_args, **_kwargs):
        cancelled[0] = True
        return {"recovered": 0}
    monkeypatch.setattr(cr2_recovery, "recover_cr2_format_failures", recover)
    monkeypatch.setattr(
        ocr_service, "enqueue_targets", lambda *_args, **_kwargs: pytest.fail("unexpected enqueue"),
    )
    result = pipeline._ocr_stage(
        env.service().catalog, env.data_root, {asset}, recover_cr2=True,
        cancel_check=lambda: cancelled[0],
    )
    assert result["state"] == pipeline.STAGE_FAILED and result["reason"] == "CANCELLED"
    assert result["queued"] == 0


def test_ocr_cancel_during_failed_weight_check_reports_cancelled(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search.catalog.errors import CatalogError
    from photo_search.refresh import pipeline

    cancelled = [False]
    def verify(_root):
        cancelled[0] = True
        raise CatalogError("OCR_WEIGHTS_MISSING", "synthetic failure")
    monkeypatch.setattr("photo_search.ocr.weights.resolve_and_verify", verify)
    asset = asset_of(env, "photo-000.jpg")
    result = pipeline._ocr_stage(
        env.service().catalog, env.data_root, {asset}, cancel_check=lambda: cancelled[0],
    )
    assert result["state"] == pipeline.STAGE_FAILED and result["reason"] == "CANCELLED"


def test_ocr_cancel_during_target_read_prevents_recovery(
    env: RefreshEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from photo_search.refresh import cr2_recovery, pipeline

    cancelled = [False]
    monkeypatch.setattr("photo_search.ocr.weights.resolve_and_verify", lambda *_args: None)
    asset = asset_of(env, "photo-000.jpg")
    def targets(*_args, **_kwargs):
        cancelled[0] = True
        return [{"asset_id": asset}]
    monkeypatch.setattr(ocr_service, "ocr_targets", targets)
    monkeypatch.setattr(
        cr2_recovery, "recover_cr2_format_failures",
        lambda *_args, **_kwargs: pytest.fail("unexpected recovery"),
    )
    result = pipeline._ocr_stage(
        env.service().catalog, env.data_root, {asset}, recover_cr2=True,
        cancel_check=lambda: cancelled[0],
    )
    assert result["state"] == pipeline.STAGE_FAILED and result["reason"] == "CANCELLED"
    assert result["queued"] == 0


def test_semantic_batch_yields_publishes_and_rebinds_without_skipping(env, monkeypatch):
    from photo_search.runtime.background_slot import (
        background_slot_owned_by_current_thread,
        foreground_model_intent,
        foreground_model_slot,
    )

    first_started = threading.Event()
    foreground_waiting = threading.Event()
    foreground_entered = threading.Event()
    outbox_flushed = threading.Event()
    foreground_release = threading.Event()
    second_started = threading.Event()
    errors = []
    original_encode = env.adapter.encode_image
    original_drain = semantic.drain_semantic_outbox
    calls = []

    def encode(path):
        assert background_slot_owned_by_current_thread()
        calls.append(path)
        if len(calls) == 1:
            first_started.set()
            assert foreground_waiting.wait(10)
        else:
            second_started.set()
        return original_encode(path)

    def drain(*args, **kwargs):
        assert not background_slot_owned_by_current_thread()
        result = original_drain(*args, **kwargs)
        if result.get("confirmed_delta", 0):
            outbox_flushed.set()
        return result

    def foreground():
        try:
            assert first_started.wait(20)
            with foreground_model_intent():
                foreground_waiting.set()
                with foreground_model_slot(consume_intent=True):
                    env.context.release_query_encoder_for_background()
                    foreground_entered.set()
                    assert foreground_release.wait(20)
        except BaseException as error:
            errors.append(error)
            foreground_entered.set()

    monkeypatch.setattr(env.adapter, "encode_image", encode)
    monkeypatch.setattr(semantic, "drain_semantic_outbox", drain)
    thread = threading.Thread(target=foreground, daemon=True)
    thread.start()
    try:
        env.start_refresh()
        assert foreground_entered.wait(30)
        assert not errors
        assert outbox_flushed.wait(20), "committed image was not published outside the GPU slot"
        assert not second_started.is_set()
        # Waiting for the permit must not consume a scheduler lease.
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM jobs WHERE task_type='image_embedding' AND state='RUNNING'"
        )["n"] == 0
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM jobs WHERE task_type='image_embedding' AND state='QUEUED'"
        )["n"] == 2
        foreground_release.set()
        assert env.context.refresher().wait_idle(timeout=60)
        assert len(calls) == 3 and len(set(calls)) == 3
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM index_entries WHERE state='CONFIRMED'"
        )["n"] == 3
        assert env.context.refresher().status()["stages"]["semantic"]["state"] == "OK"
        assert not errors
    finally:
        foreground_release.set()
        thread.join(timeout=10)


def test_semantic_wait_cancel_preserves_committed_and_resumes_without_duplicate(env, monkeypatch):
    from photo_search.runtime.background_slot import foreground_model_intent, foreground_model_slot

    first_started = threading.Event()
    foreground_waiting = threading.Event()
    foreground_entered = threading.Event()
    foreground_release = threading.Event()
    errors = []
    original_encode = env.adapter.encode_image
    calls = []

    def encode(path):
        calls.append(path)
        if len(calls) == 1:
            first_started.set()
            assert foreground_waiting.wait(10)
        return original_encode(path)

    def foreground():
        try:
            assert first_started.wait(20)
            with foreground_model_intent():
                foreground_waiting.set()
                with foreground_model_slot(consume_intent=True):
                    foreground_entered.set()
                    assert foreground_release.wait(20)
        except BaseException as error:
            errors.append(error)
            foreground_entered.set()

    monkeypatch.setattr(env.adapter, "encode_image", encode)
    thread = threading.Thread(target=foreground, daemon=True)
    thread.start()
    try:
        env.start_refresh()
        assert foreground_entered.wait(30) and not errors
        refresher = env.context.refresher()
        refresher._cancel.set()
        assert refresher.wait_idle(timeout=4), "cancel waited for the foreground model slot"
        assert len(calls) == 1
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM index_entries WHERE state='CONFIRMED'"
        )["n"] == 1
        foreground_release.set()
        thread.join(timeout=10)
        assert not thread.is_alive() and not errors
        refresher._cancel.clear()
        status = env.refresh(timeout=60)
        assert status["stages"]["semantic"]["state"] == "OK"
        assert len(calls) == 3 and len(set(calls)) == 3
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM index_entries WHERE state='CONFIRMED'"
        )["n"] == 3
    finally:
        foreground_release.set()
        thread.join(timeout=10)


def test_semantic_build_pauses_between_jobs_and_resumes_same_batch(env, monkeypatch):
    from photo_search.runtime.background_slot import background_model_slot

    first_started = threading.Event()
    finish_first = threading.Event()
    original_encode = env.adapter.encode_image
    calls = []

    def encode(path):
        calls.append(path)
        if len(calls) == 1:
            first_started.set()
            assert finish_first.wait(15)
        return original_encode(path)

    monkeypatch.setattr(env.adapter, "encode_image", encode)
    refresher = env.context.refresher()
    try:
        refresher.start([1], mode="build")
        assert first_started.wait(30)
        refresher.set_paused(1, paused=True)
        finish_first.set()
        import time
        deadline = time.monotonic() + 20
        while refresher._pause.state() != "PAUSED" and time.monotonic() < deadline:
            time.sleep(0.02)
        assert refresher._pause.state() == "PAUSED"
        assert len(calls) == 1
        # The completed encoding is durable, but a pause need not drain its outbox.
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM index_outbox WHERE state='PENDING'"
        )["n"] == 1
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM index_entries WHERE state='CONFIRMED'"
        )["n"] == 0
        with background_model_slot(timeout=0):
            pass
        refresher.set_paused(1, paused=False)
        assert refresher.wait_idle(timeout=60)
        assert len(calls) == 3 and len(set(calls)) == 3
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM index_entries WHERE state='CONFIRMED'"
        )["n"] == 3
        assert refresher.status()["stages"]["semantic"]["state"] == "OK"
    finally:
        finish_first.set()
        refresher._pause.close()


def test_semantic_worker_replacement_with_other_identity_refuses_before_next_claim(env, monkeypatch):
    from types import SimpleNamespace

    from photo_search.runtime.background_slot import foreground_model_intent, foreground_model_slot

    first_started = threading.Event()
    foreground_waiting = threading.Event()
    errors = []
    original_encode = env.adapter.encode_image
    calls = []

    def encode(path):
        calls.append(path)
        first_started.set()
        assert foreground_waiting.wait(10)
        return original_encode(path)

    class DifferentAdapter(StubPinnedAdapter):
        def spec(self):
            return SimpleNamespace(processor_id="different-processor", envelope={})
        def encode_image(self, path):
            pytest.fail("a replacement with another identity must not receive a claimed job")

    def replace_worker():
        try:
            assert first_started.wait(20)
            with foreground_model_intent():
                foreground_waiting.set()
                with foreground_model_slot(consume_intent=True):
                    env.context.release_query_encoder_for_background()
                    env.context._encoder_factory = DifferentAdapter
        except BaseException as error:
            errors.append(error)

    monkeypatch.setattr(env.adapter, "encode_image", encode)
    thread = threading.Thread(target=replace_worker, daemon=True)
    thread.start()
    try:
        env.start_refresh()
        assert env.context.refresher().wait_idle(timeout=60)
        thread.join(timeout=10)
        assert not errors and not thread.is_alive()
        stage = env.context.refresher().status()["stages"]["semantic"]
        assert stage["state"] == "FAILED" and stage["code"] == "PROCESSOR_MISMATCH"
        assert len(calls) == 1
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM index_entries WHERE state='CONFIRMED'"
        )["n"] == 1
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM jobs WHERE task_type='image_embedding' AND state='RUNNING'"
        )["n"] == 0
    finally:
        thread.join(timeout=10)


def test_semantic_explicit_cpu_task_retains_slot_for_shared_worker_lifecycle(env, monkeypatch):
    from photo_search.runtime.background_slot import background_slot_owned_by_current_thread

    env.adapter.requires_gpu_slot = False
    env.context.refresher()._device = "cpu"
    original_encode = env.adapter.encode_image
    observed = []

    def encode(path):
        # The shared worker can be closed by a model-family switch; until its
        # lifecycle can be independently pinned, hold the slot through the task.
        observed.append(background_slot_owned_by_current_thread())
        return original_encode(path)

    monkeypatch.setattr(env.adapter, "encode_image", encode)
    status = env.refresh(timeout=60)
    assert status["stages"]["semantic"]["state"] == "OK"
    assert observed == [True, True, True]


def test_semantic_preloaded_worker_released_before_classification_pause(env, monkeypatch):
    import time

    selection_started = threading.Event()
    finish_selection = threading.Event()
    worker_released = threading.Event()
    original_selection = semantic.semantic_selection
    selection_calls = []

    def selection(*args, **kwargs):
        result = original_selection(*args, **kwargs)
        selection_calls.append(True)
        if len(selection_calls) == 1:
            selection_started.set()
            assert finish_selection.wait(15)
        return result

    def close():
        from photo_search.runtime.background_slot import background_slot_owned_by_current_thread
        assert background_slot_owned_by_current_thread()
        worker_released.set()

    monkeypatch.setattr(semantic, "semantic_selection", selection)
    monkeypatch.setattr(env.adapter, "close", close, raising=False)
    refresher = env.context.refresher()
    try:
        refresher.start([1], mode="build")
        assert selection_started.wait(30)
        refresher.set_paused(1, paused=True)
        finish_selection.set()
        deadline = time.monotonic() + 20
        while refresher._pause.state() != "PAUSED" and time.monotonic() < deadline:
            time.sleep(0.02)
        assert refresher._pause.state() == "PAUSED"
        assert worker_released.is_set()
        assert env.context._encoder is None
        refresher.set_paused(1, paused=False)
        assert refresher.wait_idle(timeout=60)
        assert refresher.status()["stages"]["semantic"]["state"] == "OK"
        assert len(env.adapter.image_calls) == 3
    finally:
        finish_selection.set()
        refresher._pause.close()


def test_semantic_initial_worker_identity_is_checked_before_claim(env):
    from types import SimpleNamespace

    class DifferentAdapter(StubPinnedAdapter):
        def spec(self):
            return SimpleNamespace(processor_id="different-processor", envelope={})
        def encode_image(self, path):
            pytest.fail("an encoder for a different processor must not run")

    env.context._encoder_factory = DifferentAdapter
    status = env.refresh(timeout=60)
    stage = status["stages"]["semantic"]
    assert stage["state"] == "FAILED" and stage["code"] == "PROCESSOR_MISMATCH"
    assert env.service().catalog.read_one(
        "SELECT COUNT(*) AS n FROM jobs WHERE task_type='image_embedding'"
    )["n"] == 0
    assert env.service().catalog.read_one(
        "SELECT COUNT(*) AS n FROM index_entries WHERE state='CONFIRMED'"
    )["n"] == 0


def test_semantic_classification_pause_race_releases_preloaded_worker(env):
    from photo_search.refresh import pipeline
    from photo_search.refresh.pause import RefreshPause
    from photo_search.refresh.state import RefreshStatus
    from photo_search.runtime.background_slot import background_slot_owned_by_current_thread

    pause = RefreshPause()
    closed = threading.Event()
    outcome = []
    errors = []

    class RacingPause:
        checks = 0
        def requested(self):
            result = pause.requested()
            self.checks += 1
            # The first check belongs to preflight acquisition, the second to
            # classification. Pause arrives after that check has returned False.
            if self.checks == 2:
                pause.pause()
                return False
            return result
        def checkpoint(self):
            pause.checkpoint()

    def release():
        assert background_slot_owned_by_current_thread()
        env.context.release_query_encoder_for_background()
        closed.set()

    def run():
        service = env.factory()
        try:
            status = RefreshStatus(refresh_id="pause-race", source_ids=[1], batch_size=128,
                                   started_at_ms=1, mode="build")
            outcome.append(pipeline._semantic_build_stage(
                service.catalog, status, scopes=[1], content_delta=set(), delta_overflow=False,
                encoder_factory=env.context.background_query_encoder, manifest_path=MANIFEST,
                device="auto", device_policy="cpu_allowed", cancel_check=lambda: False,
                encoder_release=release, pause_control=RacingPause(),
            ))
        except BaseException as error:
            errors.append(error)
        finally:
            service.close()

    import time
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 20
        while pause.state() != "PAUSED" and time.monotonic() < deadline:
            time.sleep(0.02)
        assert pause.state() == "PAUSED"
        assert closed.is_set() and env.context._encoder is None
        pause.resume()
        thread.join(60)
        assert not thread.is_alive() and not errors
        assert outcome[0]["state"] == "OK"
    finally:
        pause.close()
        thread.join(10)


def test_semantic_final_pause_health_failure_still_releases_reloaded_worker(env, monkeypatch):
    import time

    from photo_search.catalog.errors import RUNTIME_CAPABILITY_UNAVAILABLE, CatalogError
    from photo_search.runtime.background_slot import background_slot_owned_by_current_thread

    pause_requested = threading.Event()
    closed = []
    original_generation = semantic.generation_published
    original_facts = semantic.adapter_runtime_facts
    refresher = env.context.refresher()

    def generation(*args, **kwargs):
        result = original_generation(*args, **kwargs)
        if result and not pause_requested.is_set():
            refresher.set_paused(1, paused=True)
            pause_requested.set()
        return result

    def facts(encoder):
        if pause_requested.is_set() and refresher._pause.state() == "RUNNING":
            raise CatalogError(RUNTIME_CAPABILITY_UNAVAILABLE, "synthetic health failure after resume")
        return original_facts(encoder)

    def close():
        assert background_slot_owned_by_current_thread()
        closed.append(True)

    monkeypatch.setattr(semantic, "generation_published", generation)
    monkeypatch.setattr(semantic, "adapter_runtime_facts", facts)
    monkeypatch.setattr(env.adapter, "close", close, raising=False)
    try:
        refresher.start([1], mode="build")
        assert pause_requested.wait(30)
        deadline = time.monotonic() + 20
        while refresher._pause.state() != "PAUSED" and time.monotonic() < deadline:
            time.sleep(0.02)
        assert refresher._pause.state() == "PAUSED" and len(closed) == 1
        refresher.set_paused(1, paused=False)
        assert refresher.wait_idle(timeout=30)
        assert refresher.status()["stages"]["semantic"]["state"] == "FAILED"
        assert len(closed) == 2 and env.context._encoder is None
    finally:
        refresher._pause.close()


def test_semantic_search_retry_reuses_vector_after_worker_closed(env, monkeypatch):
    from photo_search.runtime.background_slot import background_model_slot
    from photo_search.search import service as search_service

    env.refresh()
    env.adapter.vectors["canary"] = query_vector_for(env.library / "photo-000.jpg")
    original = search_service._authority_drift
    calls = []

    def drift(catalog, request, base):
        calls.append(True)
        if len(calls) == 1:
            with background_model_slot():
                env.context.release_query_encoder_for_background()
            return "filter"
        return original(catalog, request, base)

    monkeypatch.setattr(search_service, "_authority_drift", drift)
    result = env.search("canary")
    assert len(calls) == 2
    assert env.adapter.query_calls == ["canary"]
    assert result["hits"]


@pytest.mark.parametrize("mode", ["refresh", "build"])
def test_profile_runtime_change_refused_before_profile_write(env, monkeypatch, mode):
    original_generation = semantic.generation_published
    switched = []

    def generation(catalog, **kwargs):
        result = original_generation(catalog, **kwargs)
        if result and not switched:
            switched.append(True)
            env.context.release_query_encoder_for_background()
            class NewRuntime(StubPinnedAdapter):
                def health(self):
                    result = super().health()
                    result["runtime"]["runtime_version"] = "99.0"
                    return result
            env.context._encoder_factory = NewRuntime
        return result

    # generation_published runs outside the permit; acquire it around the model switch.
    from photo_search.runtime.background_slot import background_model_slot
    def synchronized_generation(*args, **kwargs):
        with background_model_slot():
            return generation(*args, **kwargs)

    monkeypatch.setattr(semantic, "generation_published", synchronized_generation)
    if mode == "build":
        refresher = env.context.refresher()
        refresher.start([1], mode="build")
        assert refresher.wait_idle(timeout=60)
        result = refresher.status()
    else:
        result = env.refresh()
    assert switched
    stage = result["stages"]["semantic"]
    assert stage["state"] == "FAILED" and stage["code"] == "RUNTIME_RESOLUTION_MISMATCH"
    assert env.service().catalog.read_one("SELECT COUNT(*) AS n FROM search_profiles")["n"] == 0
    assert env.service().catalog.read_one("SELECT COUNT(*) AS n FROM index_entries WHERE state='CONFIRMED'")["n"] == 3
    monkeypatch.setattr(semantic, "generation_published", original_generation)
    env.context._encoder_factory = lambda: env.adapter
    calls_before = len(env.adapter.image_calls)
    if mode == "build":
        refresher.start([1], mode="build")
        assert refresher.wait_idle(timeout=60)
        recovered = refresher.status()
    else:
        recovered = env.refresh()
    assert recovered["stages"]["semantic"]["state"] == "OK"
    assert env.service().catalog.read_one("SELECT COUNT(*) AS n FROM active_search_profile WHERE profile_id IS NOT NULL")["n"] == 1
    assert len(env.adapter.image_calls) == calls_before


def test_multi_source_scan_publishes_current_source_identity(tmp_path: Path, monkeypatch) -> None:
    from photo_search.api.models import LibraryRefreshStatus
    from photo_search.refresh import pipeline

    env = RefreshEnv.build(tmp_path, photos=1, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    observed = []
    original = pipeline._scan_one

    def capture(service, status, **kwargs):
        current = status.snapshot()
        observed.append((kwargs["source_id"], LibraryRefreshStatus.model_validate(current).activity))
        return original(service, status, **kwargs)

    try:
        second = tmp_path / "second-library"
        write_jpeg(second / "other.jpg", noise=7)
        other = env.service().register_source(display_name="second", root_path=second)
        monkeypatch.setattr(pipeline, "_scan_one", capture)
        result = env.refresh()
        assert result["counters"]["sources_scanned"] == 2
        assert [item[0] for item in observed] == [1, int(other["source_id"])]
        assert [item[1]["source_id"] for item in observed] == [1, int(other["source_id"])]
        assert all(item[1]["phase"] == "scanning" for item in observed)
        assert "source_id" not in (result.get("activity") or {})
    finally:
        env.close()


@pytest.mark.parametrize("small_batch", [False, True])
def test_classification_pause_defers_unsubmitted_targets_until_resume(env, monkeypatch, small_batch):
    import sqlite3
    import time

    from photo_search.refresh import pipeline

    if small_batch:
        monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 1)
    original_selection = semantic.semantic_selection
    refresher = env.context.refresher()
    selected, continue_selection = threading.Event(), threading.Event()
    calls = []
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 1)

    def selection(*args, **kwargs):
        result = original_selection(*args, **kwargs)
        if not calls:
            calls.append(1)
            refresher.set_paused(1, paused=True)
            selected.set()
            assert continue_selection.wait(10)
        return result

    monkeypatch.setattr(semantic, "semantic_selection", selection)
    lock = sqlite3.connect(env.service().catalog.db_path, isolation_level=None)
    try:
        refresher.start([1], mode="build")
        assert selected.wait(30)
        # Keep a real external writer active as the paused worker reaches its
        # classification boundary. A new enqueue here would block on this lock.
        lock.execute("BEGIN IMMEDIATE")
        continue_selection.set()
        deadline = time.monotonic() + 3
        while refresher._pause.state() != "PAUSED" and time.monotonic() < deadline:
            time.sleep(0.02)
        assert refresher._pause.state() == "PAUSED"
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM jobs WHERE task_type='image_embedding'"
        )["n"] == 0
        lock.execute("ROLLBACK")
        refresher.set_paused(1, paused=False)
        assert refresher.wait_idle(60)
        assert refresher.status()["stages"]["semantic"]["state"] == "OK"
        assert len(env.adapter.image_calls) == 3
    finally:
        continue_selection.set()
        if lock.in_transaction:
            lock.execute("ROLLBACK")
        lock.close()
        refresher._pause.close()


def test_classification_close_persists_buffered_targets_without_encoding(env, monkeypatch):
    import time

    original_selection = semantic.semantic_selection
    refresher = env.context.refresher()
    selected = threading.Event()
    calls = []
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 1)

    def selection(*args, **kwargs):
        result = original_selection(*args, **kwargs)
        if not calls:
            calls.append(1)
            refresher.set_paused(1, paused=True)
            selected.set()
        return result

    monkeypatch.setattr(semantic, "semantic_selection", selection)
    try:
        refresher.start([1], mode="build")
        assert selected.wait(30)
        deadline = time.monotonic() + 10
        while refresher._pause.state() != "PAUSED" and time.monotonic() < deadline:
            time.sleep(0.02)
        assert refresher._pause.state() == "PAUSED"
        assert refresher.close(timeout=10)
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM jobs WHERE task_type='image_embedding'"
        )["n"] == 1
        assert len(env.adapter.image_calls) == 0
    finally:
        refresher._pause.close()


def test_classification_pause_waits_for_current_image_then_stops_before_next(env, monkeypatch):
    """A blocked file operation is visible and never interrupted by pause."""
    from photo_search.indexing import semantic

    refresher = env.context.refresher()
    entered, release, paused = threading.Event(), threading.Event(), threading.Event()
    calls = []
    original = semantic.image_eligibility
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 4)

    def eligibility(path):
        calls.append(path)
        if len(calls) == 1:
            entered.set()
            assert release.wait(15)
        return original(path)

    monkeypatch.setattr(semantic, "image_eligibility", eligibility)
    try:
        refresher.start([1], mode="build")
        assert entered.wait(30)
        original_wait = refresher._pause._condition.wait
        def pause_wait(timeout=None):
            paused.set()
            return original_wait(timeout)
        monkeypatch.setattr(refresher._pause._condition, "wait", pause_wait)
        async def request_pause(client):
            csrf = await env.authenticate(client)
            response = await client.post(
                "/api/v1/library/refresh/pause", json={"source_id": 1},
                headers=env.post_headers(csrf), timeout=5,
            )
            assert response.status_code == 200
            return response.json()
        snapshot = env.scenario(request_pause)
        assert snapshot["pause_state"] == "PAUSING"
        assert snapshot["activity"]["current_operation"] == "checking_image_format"
        assert snapshot["activity"]["operation_started_at_ms"] > 0
        assert len(calls) == 1
        release.set()
        assert paused.wait(10)
        assert refresher._pause.state() == "PAUSED"
        assert len(calls) == 1
        refresher.set_paused(1, paused=False)
        assert refresher.wait_idle(60)
        assert refresher.status()["stages"]["semantic"]["state"] == "OK"
        assert len(env.adapter.image_calls) == 3
    finally:
        release.set()
        refresher._pause.close()


@pytest.mark.parametrize("blocked", ["enqueue", "mark", "backlog"])
def test_classification_pause_after_current_database_operation(env, monkeypatch, blocked):
    """Registration, marking and statistics finish before the next build operation."""
    from photo_search.indexing import semantic
    from photo_search.refresh import pipeline, progress

    refresher = env.context.refresher()
    entered, release, paused = threading.Event(), threading.Event(), threading.Event()
    if blocked == "enqueue":
        owner, name, operation = semantic, "enqueue_targets", "registering_candidates"
    elif blocked == "mark":
        owner, name, operation = progress, "mark_source_built", "marking_source_built"
    else:
        owner, name, operation = pipeline, "_backlog_report", "counting_backlog"
    original = getattr(owner, name)
    calls = []

    def wrapped(*args, **kwargs):
        calls.append(1)
        # Other backlog calls can precede classification; only block the observed one.
        activity = refresher.status().get("activity") or {}
        if activity.get("current_operation") == operation and not entered.is_set():
            entered.set()
            assert release.wait(15)
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, name, wrapped)
    try:
        refresher.start([1], mode="build")
        assert entered.wait(30)
        original_wait = refresher._pause._condition.wait
        def pause_wait(timeout=None):
            paused.set()
            return original_wait(timeout)
        monkeypatch.setattr(refresher._pause._condition, "wait", pause_wait)
        snapshot = refresher.set_paused(1, paused=True)
        assert snapshot["pause_state"] == "PAUSING"
        assert snapshot["activity"]["current_operation"] == operation
        release.set()
        assert paused.wait(10)
        assert refresher._pause.state() == "PAUSED"
        assert not env.adapter.image_calls
        if blocked in ("mark", "backlog"):
            assert env.service().catalog.read_one(
                "SELECT COUNT(*) AS n FROM jobs WHERE task_type='image_embedding'"
            )["n"] == 3
        refresher.set_paused(1, paused=False)
        assert refresher.wait_idle(60)
        assert refresher.status()["stages"]["semantic"]["state"] == "OK"
        assert len(env.adapter.image_calls) == 3
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM jobs WHERE task_type='image_embedding'"
        )["n"] == 3
    finally:
        release.set()
        refresher._pause.close()


def test_mark_scopes_pause_between_commits(monkeypatch):
    from photo_search.refresh import pipeline, progress
    from photo_search.refresh.pause import RefreshPause

    class Catalog:
        def read_all(self, sql):
            return [{"source_id": 1}, {"source_id": 2}]
        def now_ms(self):
            return 1

    pause = RefreshPause()
    first_entered, release, waiting = threading.Event(), threading.Event(), threading.Event()
    original_wait = pause._condition.wait
    def wait(timeout=None):
        waiting.set()
        return original_wait(timeout)
    monkeypatch.setattr(pause._condition, "wait", wait)
    completed = []
    def mark(catalog, *, source_id, value):
        if source_id == 1:
            first_entered.set()
            assert release.wait(10)
        completed.append(source_id)
    monkeypatch.setattr(progress, "mark_source_built", mark)
    def checkpoint():
        pause.checkpoint()
        return True
    result = []
    worker = threading.Thread(target=lambda: result.append(
        pipeline._mark_scopes_built(Catalog(), scopes=[None], checkpoint=checkpoint)
    ))
    worker.start()
    try:
        assert first_entered.wait(10)
        pause.pause()
        release.set()
        assert waiting.wait(10)
        assert completed == [1] and pause.state() == "PAUSED"
        pause.resume()
        worker.join(10)
        assert not worker.is_alive()
        assert completed == [1, 2] and result == [True]
    finally:
        release.set()
        pause.close()
        worker.join(10)


def test_classification_quick_repause_does_not_flush_buffer(env, monkeypatch):
    refresher = env.context.refresher()
    selected, release, first_wait, second_wait = (threading.Event() for _ in range(4))
    original_selection = semantic.semantic_selection
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 1)
    seen = []
    def selection(*args, **kwargs):
        result = original_selection(*args, **kwargs)
        if not seen:
            seen.append(True)
            selected.set()
            assert release.wait(10)
        return result
    monkeypatch.setattr(semantic, "semantic_selection", selection)
    try:
        refresher.start([1], mode="build")
        assert selected.wait(30)
        pause = refresher._pause
        original_wait = pause._condition.wait
        wait_count = []
        def condition_wait(timeout=None):
            wait_count.append(True)
            (first_wait if len(wait_count) == 1 else second_wait).set()
            return original_wait(timeout)
        original_checkpoint = pause.checkpoint
        repaused = []
        def checkpoint(**kwargs):
            original_checkpoint(**kwargs)
            if not repaused:
                repaused.append(True)
                pause.pause()
        monkeypatch.setattr(pause._condition, "wait", condition_wait)
        monkeypatch.setattr(pause, "checkpoint", checkpoint)
        refresher.set_paused(1, paused=True)
        release.set()
        assert first_wait.wait(10)
        refresher.set_paused(1, paused=False)
        assert second_wait.wait(10)
        assert pause.state() == "PAUSED"
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM jobs WHERE task_type='image_embedding'"
        )["n"] == 0
        refresher.set_paused(1, paused=False)
        assert refresher.wait_idle(60)
        assert len(env.adapter.image_calls) == 3
    finally:
        release.set()
        refresher._pause.close()


def test_pause_during_real_registration_transaction_commits_before_paused(env, monkeypatch):
    from contextlib import contextmanager

    from photo_search.catalog.db import Catalog

    refresher = env.context.refresher()
    entered, release, paused = threading.Event(), threading.Event(), threading.Event()
    original_write = Catalog.write
    once = []
    @contextmanager
    def write(catalog, *args, **kwargs):
        with original_write(catalog, *args, **kwargs) as connection:
            activity = refresher.status().get("activity") or {}
            if activity.get("current_operation") == "registering_candidates" and not once:
                once.append(True)
                entered.set()
                assert release.wait(10)
            yield connection
    monkeypatch.setattr(Catalog, "write", write)
    try:
        refresher.start([1], mode="build")
        assert entered.wait(30)
        pause = refresher._pause
        original_wait = pause._condition.wait
        def wait(timeout=None):
            paused.set()
            return original_wait(timeout)
        monkeypatch.setattr(pause._condition, "wait", wait)
        assert refresher.set_paused(1, paused=True)["pause_state"] == "PAUSING"
        release.set()
        assert paused.wait(10)
        assert pause.state() == "PAUSED"
        assert env.service().catalog.read_one(
            "SELECT COUNT(*) AS n FROM jobs WHERE task_type='image_embedding'"
        )["n"] == 3
        assert not env.adapter.image_calls
        refresher.set_paused(1, paused=False)
        assert refresher.wait_idle(60)
        assert len(env.adapter.image_calls) == 3
    finally:
        release.set()
        refresher._pause.close()


@pytest.mark.parametrize("boundary", ["full_batch", "mark"])
def test_classification_close_after_commit_keeps_counts_without_new_statistics(env, monkeypatch, boundary):
    from photo_search.refresh import pipeline, progress

    refresher = env.context.refresher()
    committed, release, paused = threading.Event(), threading.Event(), threading.Event()
    after_commit = []
    stats_after_commit = []
    original_backlog = pipeline._backlog_report
    def backlog(*args, **kwargs):
        if after_commit:
            stats_after_commit.append(True)
        return original_backlog(*args, **kwargs)
    monkeypatch.setattr(pipeline, "_backlog_report", backlog)
    if boundary == "full_batch":
        monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
        monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
        owner, name = semantic, "enqueue_targets"
    else:
        owner, name = progress, "mark_source_built"
    original = getattr(owner, name)
    def blocked(*args, **kwargs):
        result = original(*args, **kwargs)
        if not after_commit:
            after_commit.append(True)
            committed.set()
            assert release.wait(10)
        return result
    monkeypatch.setattr(owner, name, blocked)
    try:
        refresher.start([1], mode="build")
        assert committed.wait(30)
        pause = refresher._pause
        original_wait = pause._condition.wait
        def wait(timeout=None):
            paused.set()
            return original_wait(timeout)
        monkeypatch.setattr(pause._condition, "wait", wait)
        assert refresher.set_paused(1, paused=True)["pause_state"] == "PAUSING"
        release.set()
        assert paused.wait(10)
        assert refresher.close(timeout=10)
        result = refresher.status()["stages"]["semantic"]
        assert result["reason"] == "CANCELLED"
        assert result["checked"] == (2 if boundary == "full_batch" else 3)
        assert stats_after_commit == []
        assert not env.adapter.image_calls
    finally:
        release.set()
        refresher._pause.close()


def test_repause_during_resume_flush_stops_before_next_candidate(env, monkeypatch):
    refresher = env.context.refresher()
    selected, release_selection, flushing, release_flush, first_wait, second_wait = (
        threading.Event() for _ in range(6)
    )
    original_selection, original_enqueue = semantic.semantic_selection, semantic.enqueue_targets
    original_eligibility = semantic.image_eligibility
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    checked, pages = [], []
    def eligibility(path):
        checked.append(path)
        return original_eligibility(path)
    def selection(*args, **kwargs):
        result = original_selection(*args, **kwargs)
        if not pages:
            pages.append(True)
            selected.set()
            assert release_selection.wait(10)
        return result
    def enqueue(*args, **kwargs):
        if not flushing.is_set():
            flushing.set()
            assert release_flush.wait(10)
        return original_enqueue(*args, **kwargs)
    monkeypatch.setattr(semantic, "image_eligibility", eligibility)
    monkeypatch.setattr(semantic, "semantic_selection", selection)
    monkeypatch.setattr(semantic, "enqueue_targets", enqueue)
    try:
        refresher.start([1], mode="build")
        assert selected.wait(30)
        pause = refresher._pause
        original_wait = pause._condition.wait
        waits = []
        def wait(timeout=None):
            waits.append(True)
            (first_wait if len(waits) == 1 else second_wait).set()
            return original_wait(timeout)
        monkeypatch.setattr(pause._condition, "wait", wait)
        refresher.set_paused(1, paused=True)
        release_selection.set()
        assert first_wait.wait(10)
        refresher.set_paused(1, paused=False)
        assert flushing.wait(10)
        refresher.set_paused(1, paused=True)
        release_flush.set()
        assert second_wait.wait(10)
        assert pause.state() == "PAUSED" and len(checked) == 2
        refresher.set_paused(1, paused=False)
        assert refresher.wait_idle(60)
        assert len(env.adapter.image_calls) == 3
    finally:
        release_selection.set()
        release_flush.set()
        refresher._pause.close()
