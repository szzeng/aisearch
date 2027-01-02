"""The face ``ProcessorSpec``, its structured document, its executor and its persistence.

The processor is the frozen ADR-0003 shell with the P3-02 facts filled in: an
``embedding_model`` (512-d, cosine, L2, own space) whose *published* artifact is a
structured face document, plus one 512-d vector per face in the canonical
``face_embeddings`` table. The asset-level ``embedding`` artifact kind is deliberately not
used: it is asset-keyed and would create an ``index_entries`` row in the image space, which
is exactly the identity reuse the P3-02 card forbids. The independent face candidate index
is fed by its own outbox (see :mod:`photo_search.face.index`).

The split between the durable stores follows the P2-03/P3-01 invariants exactly:

* the immutable **structured artifact** carries every face with its source-frame bbox, its
  five landmarks, the detection score, the quality measures (the recognition-frame pixel
  count and the variance of the Laplacian), the quality verdict and the 512-d vector. It is
  deterministic, so a re-execution reproduces the identical bytes and reuses the artifact
  row instead of writing a second document;
* **SQLite** carries the current facts of every face (``faces``), the canonical vectors
  (``face_embeddings``) and the durable "these facts still need a conservative association
  pass" row (``face_association_queue``);
* nothing in this module writes a person, a link or a suggestion. The association runs in
  ``photo_search.face.index`` *after* the candidate index is confirmed, which is what keeps
  the numbering of this task's two halves (facts first, grouping second) honest.

One decision is worth naming explicitly: a re-run replaces this asset's rows for the *same*
detection generation only (``spec_revision``). A future generation therefore adds its own
rows instead of destroying the old ones, and the frozen
``UNIQUE(asset_id, spec_revision, ordinal)`` makes "a re-run cannot produce a second set of
faces" a database fact rather than a promise.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from photo_search.catalog.errors import (
    ACCESS_DENIED,
    ARTIFACT_INVALID,
    ARTIFACT_MISSING,
    ASSET_NOT_FOUND,
    FACE_DEADLINE_EXCEEDED,
    FACE_DEVICE_UNAVAILABLE,
    FACE_RESULT_TOO_LARGE,
    FACE_WEIGHTS_HASH_MISMATCH,
    FACE_WEIGHTS_MISSING,
    FILE_READ_ERROR,
    INPUT_UNSTABLE,
    SOURCE_FILE_MISSING,
    SOURCE_OFFLINE,
    STALE_INPUT_REVISION,
    CatalogError,
)
from photo_search.face import contract
from photo_search.face.engine import (
    FaceCancelled,
    FaceDocument,
    FaceEngineCache,
    analyze_image,
)
from photo_search.scheduler.contracts import ProcessorSpec, canonical_json

ARTIFACT_ID_PREFIX = "face-document:"
EVENT_ID_PREFIX = "face-evt-"
#: Temporary ordinal offset used while a re-detection rewrites its own rows.
_ORDINAL_PARK_OFFSET = 1_000_000

PAYLOAD_KEYS = frozenset(
    {
        "contract_version",
        "processor_id",
        "input_revision",
        "location_id",
        "source",
        "model_id",
        "model_fingerprint",
        "config_hash",
        "engine_config",
        "space_id",
        "dimension",
        "metric",
        "normalization",
        "decode_format",
        "original_size",
        "working_size",
        "scale",
        "face_count",
        "low_quality_faces",
        "faces",
    }
)

FACE_KEYS = frozenset(
    {
        "face_id",
        "ordinal",
        "bbox",
        "landmarks",
        "det_score",
        "face_pixels",
        "blur_variance",
        "quality_state",
        "quality_reason",
        "embedding",
    }
)

#: Failures of the *environment* (a source that cannot be read, weights that are not
#: installed, a device the resolved session cannot open): the job blocks without burning an
#: attempt, exactly like the P3-01 OCR processor treats an unavailable source.
_BLOCKING_CODES = frozenset(
    {
        SOURCE_FILE_MISSING,
        ARTIFACT_MISSING,
        SOURCE_OFFLINE,
        INPUT_UNSTABLE,
        FILE_READ_ERROR,
        ACCESS_DENIED,
        FACE_WEIGHTS_MISSING,
        FACE_WEIGHTS_HASH_MISMATCH,
        FACE_DEVICE_UNAVAILABLE,
    }
)

#: The blocking reason recorded for each blocking code: a source/weight problem is not a
#: device problem, and a device problem is never reported as a missing file.
_BLOCKING_REASON = {
    FACE_DEVICE_UNAVAILABLE: "RUNTIME_CAPABILITY_UNAVAILABLE",
}


def system_now_ms() -> int:
    return time.time_ns() // 1_000_000


def onnx_runtime_package_id() -> str:
    """The runtime package this process actually resolved (P0-04 manifest: 1.30.0)."""
    import onnxruntime

    return f"onnxruntime-gpu@{onnxruntime.__version__}"


def face_processor_spec(
    *, source_detail: bool = False, automatic_detail: bool = False, video_poster: bool = False,
    video_poster_time: int | None = None, video_hd: bool = False,
) -> ProcessorSpec:
    """The frozen ``ProcessorSpec`` of the face processor (ADR-0003 §2/§4)."""
    if video_poster and (video_poster_time is None or source_detail):
        raise ValueError("video face jobs require a poster time and cannot use source detail")
    if video_hd and not video_poster:
        raise ValueError("HD video face jobs require a poster time")
    if source_detail:
        config = dict(contract.ENGINE_CONFIG)
        config["image_preprocess_version"] = contract.FACE_DETAIL_PREPROCESS_VERSION
        config.update(
            {
                "source_frame": "exif-upright-original",
                "source_decode_max_pixels": contract.MAX_DECODE_PIXELS,
                "jpeg_draft": False,
                "recognition_crop": "local-source-landmarks-align112",
            }
        )
        spec_revision = contract.FACE_DETAIL_SPEC_REVISION
        task_type = (
            contract.FACE_DETAIL_AUTO_TASK_TYPE
            if automatic_detail
            else contract.FACE_DETAIL_TASK_TYPE
        )
        config_hash = hashlib.sha256(canonical_json(config).encode("utf-8")).hexdigest()
        image_preprocess_version = contract.FACE_DETAIL_PREPROCESS_VERSION
    else:
        config = dict(contract.ENGINE_CONFIG)
        spec_revision = contract.FACE_VIDEO_HD_SPEC_REVISION if video_hd else contract.FACE_SPEC_REVISION
        task_type = (f"{contract.FACE_VIDEO_HD_TASK_TYPE}_{int(video_poster_time)}" if video_hd else
                     contract.video_face_task_type(int(video_poster_time)) if video_poster and video_poster_time is not None else contract.FACE_TASK_TYPE)
        config_hash = contract.CONFIG_HASH
        image_preprocess_version = contract.FACE_IMAGE_PREPROCESS_VERSION
    weights = [
        {
            "name": Path(str(entry["path"])).name,
            "revision": f"{contract.FACE_MODEL_REVISION}#{str(entry['sha256'])[:12]}",
            "sha256": str(entry["sha256"]),
        }
        for entry in contract.PINNED_WEIGHTS
    ]
    return ProcessorSpec.from_envelope(
        {
            "contract_version": contract.CONTRACT_VERSION,
            "spec_revision": spec_revision,
            "processor_id": contract.FACE_PROCESSOR_ID,
            "processor_kind": contract.FACE_PROCESSOR_KIND,
            "task_type": task_type,
            "config_hash": config_hash,
            "input_type": contract.FACE_INPUT_TYPE,
            "output_type": contract.FACE_OUTPUT_TYPE,
            "device_policy": contract.FACE_DEVICE_POLICY,
            "runtime_backend": contract.FACE_RUNTIME_BACKEND,
            "runtime_package_id": onnx_runtime_package_id(),
            "supported_devices": list(contract.FACE_SUPPORTED_DEVICES),
            "supported_precisions": list(contract.FACE_SUPPORTED_PRECISIONS),
            "max_batch_size": 1,
            "cancellation_supported": True,
            "resource_measurements": [],
            "model_id": contract.FACE_MODEL_ID,
            "model_revision": contract.FACE_MODEL_REVISION,
            "weights": weights,
            "image_preprocess_version": image_preprocess_version,
            "query_preprocess_version": contract.FACE_QUERY_PREPROCESS_VERSION,
            "tokenizer_version": contract.FACE_TOKENIZER_VERSION,
            "instruction_template_version": contract.FACE_INSTRUCTION_TEMPLATE_VERSION,
            "normalization_version": contract.FACE_NORMALIZATION_VERSION,
            "dimension": contract.FACE_DIMENSION,
            "metric": contract.FACE_METRIC,
            "space_id": contract.FACE_SPACE_ID,
            "max_pixels": contract.DETECT_CANVAS * contract.DETECT_CANVAS,
            #: This processor consumes no tokens; the frozen embedding spec still requires a
            #: positive bound, so it declares the smallest one instead of inventing a
            #: misleading text limit.
            "max_tokens": 1,
        }
    )


def artifact_id_for(input_revision: str, *, spec_revision: str | None = None) -> str:
    revision = contract.FACE_SPEC_REVISION if spec_revision is None else str(spec_revision)
    legacy = f"{ARTIFACT_ID_PREFIX}{contract.FACE_PROCESSOR_ID}:{str(input_revision)}"
    if revision == "face-buffalo-l-scrfd-arcface-v1":
        return legacy
    # ArtifactStore keys both the id and the logical artifact revision immutably.
    # Keep v1 bytes available to human anchors when the same asset is reprocessed.
    return f"{legacy}:{revision}"


def face_id_for(
    *,
    input_revision: str,
    ordinal: int,
    bbox: Sequence[float],
    spec_revision: str | None = None,
    video_poster_time: int | None = None,
) -> str:
    """The deterministic identity of one face of one content revision and generation.

    It depends on the content revision, the detection generation, the ordinal and the
    rounded bounding box - never on database state or on the order of two runs. Two runs
    over the same bytes therefore produce the same ids (so the grouping is idempotent), and
    a different picture produces different ids (so nothing is silently inherited).
    """
    payload = {
        "spec_revision": str(spec_revision or contract.FACE_SPEC_REVISION),
        "input_revision": str(input_revision),
        "ordinal": int(ordinal),
        "bbox": [round(float(value), contract.COORDINATE_DECIMALS) for value in bbox],
    }
    if video_poster_time is not None:
        payload["video_poster_time"] = int(video_poster_time)
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def generation_id_for(space_id: str, processor_id: str, *, spec_revision: str | None = None) -> str:
    """The independent face-index generation: face-keyed, never the image generation."""
    revision = contract.FACE_SPEC_REVISION if spec_revision is None else str(spec_revision)
    # Preserve the historical v1 identity; a preprocessing change creates a separate
    # candidate generation even when the recognition weights/space are unchanged.
    identity = f"{space_id}\0{processor_id}"
    if revision != "face-buffalo-l-scrfd-arcface-v1":
        identity += f"\0{revision}"
    suffix = hashlib.sha256(identity.encode()).hexdigest()[:24]
    return f"{contract.FACE_GENERATION_PREFIX}{suffix}"


def event_id_for(*, face_id: str, generation_id: str, revision: int) -> str:
    value = f"UPSERT_FACE\0{face_id}\0{generation_id}\0{int(revision)}"
    return f"{EVENT_ID_PREFIX}{hashlib.sha256(value.encode()).hexdigest()}"


def build_payload(
    *,
    input_revision: str,
    location_id: int | None,
    document: FaceDocument,
    decode_format: str,
    source_detail: bool = False,
    video_poster_time: int | None = None,
    video_hd: bool = False,
) -> dict[str, Any]:
    """The deterministic face document of one content revision."""
    faces: list[dict[str, Any]] = []
    if video_hd and (video_poster_time is None or source_detail):
        raise ValueError("HD video payload requires a recorded poster time")
    spec_revision = (contract.FACE_DETAIL_SPEC_REVISION if source_detail else
                     contract.FACE_VIDEO_HD_SPEC_REVISION if video_hd else contract.FACE_SPEC_REVISION)
    config = dict(contract.ENGINE_CONFIG)
    if source_detail:
        config["image_preprocess_version"] = contract.FACE_DETAIL_PREPROCESS_VERSION
        config.update(
            {
                "source_frame": "exif-upright-original",
                "source_decode_max_pixels": contract.MAX_DECODE_PIXELS,
                "jpeg_draft": False,
                "recognition_crop": "local-source-landmarks-align112",
            }
        )
    config_hash = hashlib.sha256(canonical_json(config).encode("utf-8")).hexdigest()
    for face in document.faces:
        faces.append(
            {
                "face_id": face_id_for(
                    input_revision=str(input_revision),
                    ordinal=face.ordinal,
                    bbox=face.bbox,
                    spec_revision=spec_revision,
                    video_poster_time=video_poster_time,
                ),
                "ordinal": int(face.ordinal),
                "bbox": [float(value) for value in face.bbox],
                "landmarks": [[float(x), float(y)] for x, y in face.landmarks],
                "det_score": float(face.det_score),
                "face_pixels": float(face.face_pixels),
                "blur_variance": float(face.blur_variance),
                "quality_state": str(face.quality_state),
                "quality_reason": face.quality_reason,
                "embedding": [float(value) for value in face.embedding],
            }
        )
    payload = {
        "contract_version": contract.CONTRACT_VERSION,
        "processor_id": contract.FACE_PROCESSOR_ID,
        "input_revision": str(input_revision),
        "location_id": None if location_id is None else int(location_id),
        "source": contract.FACE_SOURCE,
        "model_id": contract.FACE_MODEL_ID,
        "model_fingerprint": contract.MODEL_FINGERPRINT,
        "config_hash": config_hash,
        "engine_config": config,
        "space_id": contract.FACE_SPACE_ID,
        "dimension": int(contract.FACE_DIMENSION),
        "metric": contract.FACE_METRIC,
        "normalization": contract.FACE_NORMALIZATION,
        "decode_format": str(decode_format),
        "original_size": [int(document.original_size[0]), int(document.original_size[1])],
        "working_size": [int(document.working_size[0]), int(document.working_size[1])],
        "scale": float(document.scale),
        "face_count": len(faces),
        "low_quality_faces": int(document.low_quality_count),
        "faces": faces,
    }
    if source_detail:
        payload["spec_revision"] = spec_revision
        payload["artifact_revision"] = contract.FACE_DETAIL_ARTIFACT_REVISION
    elif video_poster_time is not None:
        payload["spec_revision"] = spec_revision
        payload["artifact_revision"] = (f"{contract.FACE_VIDEO_HD_ARTIFACT_REVISION}:{int(video_poster_time)}"
                                        if video_hd else contract.video_face_artifact_revision(video_poster_time))
        payload["poster_time_ms"] = int(video_poster_time)
    return payload


def artifact_ref(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The ``ArtifactRef`` of one face document; the executor never picks a storage path."""
    data = canonical_json(dict(payload)).encode("utf-8")
    spec_revision = str(payload.get("spec_revision", contract.FACE_SPEC_REVISION))
    artifact_revision = str(
        payload.get("artifact_revision", contract.FACE_ARTIFACT_REVISION)
    )
    return {
        "artifact_id": artifact_id_for(
            str(payload["input_revision"]), spec_revision=spec_revision
        ) + ((f":video-poster-{'2' if spec_revision == contract.FACE_VIDEO_HD_SPEC_REVISION else '1'}:{payload['poster_time_ms']}") if "poster_time_ms" in payload else ""),
        "artifact_type": "structured",
        "artifact_revision": artifact_revision,
        "media_type": contract.FACE_MEDIA_TYPE,
        "checksum_sha256": hashlib.sha256(data).hexdigest(),
        "byte_size": len(data),
        "storage_uri": None,
        "payload": dict(payload),
        "space_id": None,
        "dimension": None,
    }


def embedding_blob(vector: Sequence[float]) -> bytes:
    """The canonical little-endian float32 encoding of one face vector."""
    import struct

    return b"".join(struct.pack("<f", float(value)) for value in vector)


# --------------------------------------------------------------------------- extraction
def extract_for_asset(
    catalog: Any,
    *,
    asset_id: int,
    input_revision: str,
    device: str = "auto",
    data_root: str | Path | None = None,
    engine_cache: FaceEngineCache | None = None,
    cancel: Callable[[], bool] | None = None,
    deadline_ms: int | None = None,
    clock: Callable[[], float] | None = None,
    preserve_source_detail: bool = False,
    progress_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Read the registered original, find its faces and return the document payload."""
    now = clock or time.monotonic
    started = now()
    budget_ms = contract.DEFAULT_DEADLINE_MS if deadline_ms is None else int(deadline_ms)

    def check_task() -> None:
        if cancel is not None and cancel():
            raise FaceCancelled("the execution was cancelled before it finished")
        if (now() - started) * 1000.0 > budget_ms:
            raise CatalogError(
                FACE_DEADLINE_EXCEEDED,
                "the face task budget was exhausted",
                details={"deadline_ms": budget_ms},
            )

    def stage(name: str) -> None:
        if progress_callback is not None:
            progress_callback(name)

    check_task()
    stage("resolving_source")
    row = catalog.read_one("SELECT sha256 FROM assets WHERE asset_id = ?", (int(asset_id),))
    if row is None:
        raise CatalogError(
            ASSET_NOT_FOUND,
            f"asset {int(asset_id)} does not exist",
            details={"asset_id": int(asset_id)},
        )
    if str(row["sha256"]) != str(input_revision):
        raise CatalogError(
            STALE_INPUT_REVISION,
            "the job was created for a different content revision",
        )
    if preserve_source_detail:
        from photo_search.face.detail_policy import prepare_coordinate_frames
        prepare_coordinate_frames(catalog, asset_id=asset_id)
    location = _resolve_location(catalog, int(asset_id))
    observed = _stat_pair(location)
    stage("hashing_source")
    digest = _hash_file(location["absolute_path"], check=check_task)
    check_task()
    if digest != str(input_revision):
        raise CatalogError(
            INPUT_UNSTABLE,
            "the file bytes no longer match the catalogued content",
        )
    from photo_search.media.raw_cr2 import processing_slot

    with processing_slot(location["absolute_path"], check=check_task):
        check_task()
        stage("decoding_image")
        decoded = _decode(location["absolute_path"], preserve_source_detail=preserve_source_detail)
        try:
            _verify_unchanged(location, observed)
            check_task()
            cache = engine_cache or FaceEngineCache()
            check_task()
            stage("loading_model")
            engine = cache.engine(data_root if data_root is not None else catalog.data_root, device=str(device))
            check_task()
            remaining_ms = max(1, budget_ms - int((now() - started) * 1000.0))
            document = analyze_image(
                engine,
                decoded.image,
                cancel=cancel,
                deadline_ms=remaining_ms,
                clock=clock,
                preserve_source_detail=preserve_source_detail,
                progress_callback=progress_callback,
            )
        finally:
            decoded.image.close()
    check_task()
    stage("building_result")
    payload = build_payload(
        input_revision=str(input_revision),
        location_id=int(location["location_id"]),
        document=document,
        decode_format=str(decoded.source_format),
        source_detail=preserve_source_detail,
    )
    validate_payload(payload)
    check_task()
    return payload


def extract_for_video_poster(
    catalog: Any, *, asset_id: int, input_revision: str, device: str,
    data_root: str | Path | None, engine_cache: FaceEngineCache,
    cancel: Callable[[], bool] | None = None, deadline_ms: int | None = None,
    clock: Callable[[], float] | None = None, expected_task_type: str,
) -> dict[str, Any]:
    """Analyze only the published 320px poster; never decode the video here."""
    from PIL import Image

    from photo_search.media.cache import MediaCache
    from photo_search.media.video_processing import POSTER_SPEC

    root = data_root if data_root is not None else catalog.data_root
    row = catalog.read_one(
        "SELECT v.poster_time_ms,v.location_id FROM asset_video_metadata v "
        "JOIN assets a ON a.asset_id=v.asset_id AND a.sha256=v.input_revision "
        "WHERE v.asset_id=? AND v.input_revision=? AND v.processor_id=? "
        "AND v.probe_status='READY' AND v.poster_time_ms IS NOT NULL",
        (asset_id, input_revision, POSTER_SPEC.processor_id),
    )
    cache = MediaCache.open(root)
    path = cache.artifact_path(spec=POSTER_SPEC, sha256=input_revision)
    if row is None or not cache.is_published(path):
        raise CatalogError(SOURCE_FILE_MISSING, "video poster is not ready")
    if expected_task_type != contract.video_face_task_type(int(row["poster_time_ms"])):
        raise CatalogError(STALE_INPUT_REVISION, "video poster identity changed")
    if cancel is not None and cancel():
        raise FaceCancelled("cancelled")
    try:
        with Image.open(path) as image:
            image.load()
            if image.format != "JPEG" or max(image.size) > 320:
                raise CatalogError(ARTIFACT_INVALID, "invalid video poster")
            engine = engine_cache.engine(root, device=str(device))
            document = analyze_image(engine, image, cancel=cancel, deadline_ms=deadline_ms, clock=clock)
    except OSError as error:
        raise CatalogError(FILE_READ_ERROR, "video poster cannot be read") from error
    payload = build_payload(input_revision=input_revision, location_id=row["location_id"],
                            document=document, decode_format="JPEG", video_poster_time=int(row["poster_time_ms"]))
    validate_payload(payload)
    return payload


def extract_for_video_hd(
    catalog: Any, *, asset_id: int, input_revision: str, poster_time_ms: int, device: str,
    data_root: str | Path | None, engine_cache: FaceEngineCache,
    cancel: Callable[[], bool] | None = None, deadline_ms: int | None = None,
    clock: Callable[[], float] | None = None,
    source_ids: Sequence[int | None] | None = None,
) -> dict[str, Any]:
    """Analyze one verified HD frame and derive all avatars from that same decode."""
    import io

    from PIL import Image

    from photo_search.media.cache import MediaCache
    from photo_search.media.face_crop import crop_key, parse_bbox, render_crop
    from photo_search.media.video import VideoProcessCancelled
    from photo_search.media.video_processing import read_face_frame

    root = data_root if data_root is not None else catalog.data_root
    cancelled = cancel if cancel is not None else lambda: False
    try:
        encoded, location_id = read_face_frame(catalog, asset_id, input_revision, poster_time_ms,
                                              cancelled=cancelled, source_ids=source_ids)
    except VideoProcessCancelled as error:
        raise FaceCancelled("cancelled") from error
    try:
        with Image.open(io.BytesIO(encoded)) as image:
            image.load()
            if image.format != "JPEG" or max(image.size) > 1280:
                raise CatalogError(ARTIFACT_INVALID, "invalid video face frame")
            engine = engine_cache.engine(root, device=str(device))
            document = analyze_image(engine, image, cancel=cancel, deadline_ms=deadline_ms, clock=clock)
    except OSError as error:
        raise CatalogError(FILE_READ_ERROR, "video face frame cannot be read") from error
    payload = build_payload(input_revision=input_revision, location_id=location_id, document=document,
                            decode_format="JPEG", video_poster_time=poster_time_ms, video_hd=True)
    validate_payload(payload)
    cache = MediaCache.open(root)
    for face in payload["faces"]:
        if cancelled():
            raise FaceCancelled("cancelled")
        box = parse_bbox(face["bbox"])
        path = cache.face_crop_path(key=crop_key(face_id=face["face_id"], box=box, sha256=input_revision))
        if not cache.is_published(path):
            crop = render_crop(io.BytesIO(encoded), box=box, source_size=tuple(payload["original_size"]))
            cache.publish(path, crop)
    return payload


def _resolve_location(catalog: Any, asset_id: int) -> dict[str, Any]:
    """Reuse the accepted P1-04 controlled-file boundary instead of duplicating it."""
    from photo_search.api.errors import ApiError
    from photo_search.api.files import resolve_present_location

    try:
        location = resolve_present_location(catalog, int(asset_id))
    except ApiError as error:
        details = {
            key: value
            for key, value in (error.details or {}).items()
            if key in ("location_id", "source_id", "positions")
        }
        raise CatalogError(str(error.code), str(error.message), details=details) from error
    return {
        "location_id": location.location_id,
        "absolute_path": location.absolute_path,
        "size": location.size,
        "mtime_ns": location.mtime_ns,
    }


def _stat_pair(location: Mapping[str, Any]) -> tuple[int, int]:
    path: Path = location["absolute_path"]
    try:
        info = path.stat()
    except OSError as error:
        raise CatalogError(
            FILE_READ_ERROR,
            "the registered position is not readable",
            details={"reason": type(error).__name__},
        ) from error
    observed = (int(info.st_size), int(info.st_mtime_ns))
    if observed != (int(location["size"]), int(location["mtime_ns"])):
        raise CatalogError(
            INPUT_UNSTABLE,
            "the source file changed after the catalog observation",
            details={"location_id": int(location["location_id"])},
        )
    return observed


def _verify_unchanged(location: Mapping[str, Any], observed: tuple[int, int]) -> None:
    try:
        info = location["absolute_path"].stat()
    except OSError as error:
        raise CatalogError(
            FILE_READ_ERROR,
            "the source file disappeared during the read",
            details={"reason": type(error).__name__},
        ) from error
    if (int(info.st_size), int(info.st_mtime_ns)) != observed:
        raise CatalogError(
            INPUT_UNSTABLE,
            "the source file changed while it was being read",
            details={"location_id": int(location["location_id"])},
        )


def _hash_file(path: Path, *, chunk_bytes: int = 1024 * 1024,
               check: Callable[[], None] | None = None) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            while True:
                if check is not None:
                    check()
                chunk = stream.read(chunk_bytes)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError as error:
        raise CatalogError(
            FILE_READ_ERROR,
            "cannot read the source file",
            details={"reason": type(error).__name__},
        ) from error
    return digest.hexdigest()


def _decode(path: Path, *, preserve_source_detail: bool = False) -> Any:
    """The accepted P1-03 decode boundary: format gate, EXIF orientation, JPEG draft."""
    from photo_search.media.decode import load_normalized

    return load_normalized(
        path,
        long_edge=contract.WORKING_LONG_EDGE,
        jpeg_draft=not preserve_source_detail,
        max_pixels=contract.MAX_DECODE_PIXELS if preserve_source_detail else None,
    )


def _safe_message(error: CatalogError) -> str:
    """A blocking reason that never carries a local path (P2-03A privacy boundary)."""
    if str(error.code) in _BLOCKING_CODES:
        return "the registered original could not be read for face detection"
    return str(error.message)[:200]


# ------------------------------------------------------------------------- the executor
def face_executor(
    catalog: Any,
    *,
    data_root: str | Path | None = None,
    engine_cache: FaceEngineCache | None = None,
    cancel: Callable[[], bool] | None = None,
    deadline_ms: int | None = None,
    clock: Callable[[], float] | None = None,
    wall_clock: Callable[[], int] | None = None,
    preserve_source_detail: bool = False,
    video_source_ids: Sequence[int | None] | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Build the scheduler executor for ``image_face`` jobs over one catalog.

    The engine is opened for the device the *scheduler* resolved (never chosen here), which
    is why the resolved device travels in the request and not in a local preference.
    """
    now = wall_clock or system_now_ms
    cache = engine_cache or FaceEngineCache()

    def run(request: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {
            "contract_version": contract.CONTRACT_VERSION,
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
            "completed_at": int(now()),
        }
        try:
            payload = (
                _published_source_detail_payload(
                    catalog,
                    asset_id=int(request["subject_id"]),
                    input_revision=str(request["input_revision"]),
                    data_root=data_root,
                )
                if preserve_source_detail
                else None
            )
            if payload is None and str(request["task_type"]).startswith(contract.FACE_VIDEO_HD_TASK_TYPE + "_"):
                task_suffix = str(request["task_type"]).removeprefix(contract.FACE_VIDEO_HD_TASK_TYPE + "_")
                if not task_suffix.isascii() or not task_suffix.isdecimal():
                    raise CatalogError(ARTIFACT_INVALID, "invalid HD video task identity")
                payload = _published_video_poster_payload(catalog, request=request, data_root=data_root, video_hd=True)
                if payload is None:
                    payload = extract_for_video_hd(
                        catalog, asset_id=int(request["subject_id"]),
                        input_revision=str(request["input_revision"]), poster_time_ms=int(task_suffix),
                        device=str(request["resolved_device"]), data_root=data_root, engine_cache=cache,
                        cancel=cancel, deadline_ms=deadline_ms, clock=clock,
                        source_ids=video_source_ids,
                    )
            elif payload is None and str(request["task_type"]).startswith(contract.FACE_VIDEO_TASK_TYPE + "_"):
                payload = _published_video_poster_payload(catalog, request=request, data_root=data_root)
                if payload is None:
                    payload = extract_for_video_poster(
                        catalog, asset_id=int(request["subject_id"]),
                        input_revision=str(request["input_revision"]), device=str(request["resolved_device"]),
                        data_root=data_root, engine_cache=cache, cancel=cancel, deadline_ms=deadline_ms, clock=clock,
                        expected_task_type=str(request["task_type"]),
                    )
            elif payload is None:
                payload = extract_for_asset(
                    catalog,
                    asset_id=int(request["subject_id"]),
                    input_revision=str(request["input_revision"]),
                    device=str(request["resolved_device"]),
                    data_root=data_root,
                    engine_cache=cache,
                    cancel=cancel,
                    deadline_ms=deadline_ms,
                    clock=clock,
                    preserve_source_detail=preserve_source_detail,
                    **({"progress_callback": progress_callback} if progress_callback is not None else {}),
                )
        except FaceCancelled:
            result.update(
                state="CANCELLED",
                progress=0.0,
                artifacts=[],
                error={
                    "code": "CANCELLED",
                    "message": "the execution was cancelled before it finished",
                    "retryable": False,
                    "blocking_reason": None,
                },
            )
            return result
        except CatalogError as error:
            code = str(error.code)
            if code == FACE_DEADLINE_EXCEEDED:
                # A bounded budget that ran out is transient: the job may be retried (and
                # consumes one attempt), it is never a silent success.
                state, retryable, blocking = "RETRY_WAIT", True, None
            elif code in _BLOCKING_CODES:
                state = "BLOCKED"
                retryable = False
                blocking = _BLOCKING_REASON.get(code, "SOURCE_UNAVAILABLE")
            else:
                state, retryable, blocking = "FAILED", False, None
            result.update(
                state=state,
                progress=0.0,
                artifacts=[],
                error={
                    "code": code,
                    "message": _safe_message(error),
                    "retryable": retryable,
                    "blocking_reason": blocking,
                },
            )
            return result
        result["artifacts"] = [artifact_ref(payload)]
        return result

    return run


def _published_video_poster_payload(catalog: Any, *, request: Mapping[str, Any], data_root: Any,
                                    video_hd: bool = False) -> dict[str, Any] | None:
    """Reuse immutable completed detection when the current poster returns to a known frame."""
    from photo_search.artifacts.store import ArtifactStore

    task_type = str(request["task_type"])
    prefix = contract.FACE_VIDEO_HD_TASK_TYPE if video_hd else contract.FACE_VIDEO_TASK_TYPE
    suffix = task_type.removeprefix(prefix + "_")
    if not suffix.isascii() or not suffix.isdecimal():
        raise CatalogError(ARTIFACT_INVALID, "invalid video task identity")
    frame = int(suffix)
    revision = str(request["input_revision"])
    current = catalog.read_one(
        "SELECT 1 FROM asset_video_metadata v JOIN assets a ON a.asset_id=v.asset_id AND a.sha256=v.input_revision "
        "WHERE v.asset_id=? AND v.input_revision=? AND v.processor_id='video-poster@1' "
        "AND v.probe_status='READY' AND v.poster_time_ms=?", (int(request["subject_id"]), revision, frame),
    )
    if current is None:
        raise CatalogError(STALE_INPUT_REVISION, "video poster identity changed")
    artifact = catalog.read_one(
        "SELECT * FROM artifacts WHERE processor_id=? AND input_revision=? "
        "AND artifact_type='structured' AND artifact_revision=? LIMIT 1",
        (contract.FACE_PROCESSOR_ID, revision,
         f"{contract.FACE_VIDEO_HD_ARTIFACT_REVISION}:{frame}" if video_hd else contract.video_face_artifact_revision(frame)),
    )
    if artifact is None:
        return None
    if str(artifact["lifecycle_state"]) != "PUBLISHED":
        raise CatalogError(ARTIFACT_MISSING, "the historical video face document needs repair")
    try:
        payload = json.loads(ArtifactStore.open(data_root if data_root is not None else catalog.data_root).read(artifact))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CatalogError(ARTIFACT_INVALID, "the video face document is invalid") from error
    validate_payload(payload)
    if payload["input_revision"] != revision or payload.get("poster_time_ms") != frame:
        raise CatalogError(ARTIFACT_INVALID, "the video face document identity is invalid")
    return payload


def _published_source_detail_payload(
    catalog: Any, *, asset_id: int, input_revision: str, data_root: str | Path | None
) -> dict[str, Any] | None:
    """Reuse a verified immutable detail artifact when its catalogued location still matches."""
    current = catalog.read_one(
        "SELECT location_id FROM file_locations WHERE asset_id=? AND availability='PRESENT' "
        "ORDER BY location_id LIMIT 1",
        (int(asset_id),),
    )
    if current is None:
        return None
    artifact_id = artifact_id_for(
        str(input_revision), spec_revision=contract.FACE_DETAIL_SPEC_REVISION
    )
    row = catalog.read_one(
        "SELECT * FROM artifacts WHERE artifact_id=? AND processor_id=? AND input_revision=? "
        "AND artifact_revision=? AND lifecycle_state='PUBLISHED' LIMIT 1",
        (
            artifact_id,
            contract.FACE_PROCESSOR_ID,
            str(input_revision),
            contract.FACE_DETAIL_ARTIFACT_REVISION,
        ),
    )
    if row is None:
        return None
    from photo_search.artifacts.store import ArtifactStore

    store = ArtifactStore.open(data_root if data_root is not None else catalog.data_root)
    try:
        payload = json.loads(store.read(row).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CatalogError(ARTIFACT_INVALID, "the published source-detail artifact is invalid") from error
    validate_payload(payload)
    if (
        str(payload.get("input_revision")) != str(input_revision)
        or str(payload.get("spec_revision")) != contract.FACE_DETAIL_SPEC_REVISION
        or int(payload.get("location_id") or 0) != int(current["location_id"])
    ):
        return None
    return payload


# --------------------------------------------------------------------- payload checks
def _number(value: Any, *, where: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CatalogError(ARTIFACT_INVALID, f"{where} must be a number")
    number = float(value)
    if not (low <= number <= high):
        raise CatalogError(ARTIFACT_INVALID, f"{where} is outside [{low}, {high}]")
    return number


def _positive_int(value: Any, *, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or int(value) < 1:
        raise CatalogError(ARTIFACT_INVALID, f"{where} must be a positive integer")
    return int(value)


def validate_payload(payload: Mapping[str, Any]) -> None:
    """Enforce the frozen face-document shape before anything reaches the catalog."""
    import math

    if not isinstance(payload, Mapping) or frozenset(payload) not in (
        PAYLOAD_KEYS,
        PAYLOAD_KEYS | {"spec_revision", "artifact_revision"},
        PAYLOAD_KEYS | {"spec_revision", "artifact_revision", "poster_time_ms"},
    ):
        raise CatalogError(
            ARTIFACT_INVALID,
            "the face document does not match the frozen shape",
            details={"artifact": contract.FACE_ARTIFACT_REVISION},
        )
    if str(payload["contract_version"]) != contract.CONTRACT_VERSION:
        raise CatalogError(ARTIFACT_INVALID, "the face document carries a foreign contract")
    if str(payload["processor_id"]) != contract.FACE_PROCESSOR_ID:
        raise CatalogError(ARTIFACT_INVALID, "the face document was produced by another processor")
    if str(payload["source"]) != contract.FACE_SOURCE:
        raise CatalogError(ARTIFACT_INVALID, "the face document source is not the pinned engine")
    if str(payload["space_id"]) != contract.FACE_SPACE_ID:
        raise CatalogError(
            ARTIFACT_INVALID,
            "the face document does not belong to this processor's face space",
        )
    if int(payload["dimension"]) != contract.FACE_DIMENSION:
        raise CatalogError(ARTIFACT_INVALID, "the face document dimension is not the pinned one")
    if str(payload["metric"]) != contract.FACE_METRIC:
        raise CatalogError(ARTIFACT_INVALID, "the face document metric is not cosine")
    if str(payload["normalization"]) != contract.FACE_NORMALIZATION:
        raise CatalogError(ARTIFACT_INVALID, "the face document normalization is not L2")
    revision = str(payload["input_revision"])
    if len(revision) != 64 or any(char not in "0123456789abcdef" for char in revision):
        raise CatalogError(ARTIFACT_INVALID, "the input revision is not a sha256")
    for key in ("model_fingerprint", "config_hash"):
        text = str(payload[key])
        if len(text) != 64 or any(char not in "0123456789abcdef" for char in text):
            raise CatalogError(ARTIFACT_INVALID, f"{key} is not a sha256")
    if str(payload["model_fingerprint"]) != contract.MODEL_FINGERPRINT:
        raise CatalogError(ARTIFACT_INVALID, "the document was produced by other weights")
    video_poster = "poster_time_ms" in payload
    source_detail = "spec_revision" in payload and not video_poster
    video_hd = video_poster and payload["spec_revision"] == contract.FACE_VIDEO_HD_SPEC_REVISION
    poster_time = payload.get("poster_time_ms")
    video_revision = ((f"{contract.FACE_VIDEO_HD_ARTIFACT_REVISION}:{poster_time}"
                       if video_hd else contract.video_face_artifact_revision(poster_time))
                      if type(poster_time) is int else None)
    if video_poster and (payload["spec_revision"] not in (contract.FACE_SPEC_REVISION, contract.FACE_VIDEO_HD_SPEC_REVISION)
            or type(payload["poster_time_ms"]) is not int or payload["poster_time_ms"] < 0
            or payload["artifact_revision"] != video_revision):
        raise CatalogError(ARTIFACT_INVALID, "invalid video poster face profile")
    expected_spec = (
        contract.FACE_DETAIL_SPEC_REVISION if source_detail else
        contract.FACE_VIDEO_HD_SPEC_REVISION if video_hd else contract.FACE_SPEC_REVISION
    )
    expected_artifact = (
        contract.FACE_DETAIL_ARTIFACT_REVISION
        if source_detail
        else contract.FACE_ARTIFACT_REVISION
    )
    if source_detail and (
        str(payload["spec_revision"]) != expected_spec
        or str(payload["artifact_revision"]) != expected_artifact
    ):
        raise CatalogError(ARTIFACT_INVALID, "the document carries an unknown face profile")
    expected_config = dict(contract.ENGINE_CONFIG)
    if source_detail:
        expected_config["image_preprocess_version"] = contract.FACE_DETAIL_PREPROCESS_VERSION
        expected_config.update(
            {
                "source_frame": "exif-upright-original",
                "source_decode_max_pixels": contract.MAX_DECODE_PIXELS,
                "jpeg_draft": False,
                "recognition_crop": "local-source-landmarks-align112",
            }
        )
    expected_config_hash = hashlib.sha256(canonical_json(expected_config).encode("utf-8")).hexdigest()
    if str(payload["config_hash"]) != expected_config_hash:
        raise CatalogError(ARTIFACT_INVALID, "the document was produced by another config")
    if not isinstance(payload["engine_config"], Mapping):
        raise CatalogError(ARTIFACT_INVALID, "engine_config must be an object")
    if dict(payload["engine_config"]) != expected_config:
        raise CatalogError(ARTIFACT_INVALID, "the document engine_config does not match its profile")
    if str(payload["decode_format"]) != str(payload["decode_format"]).upper():
        raise CatalogError(ARTIFACT_INVALID, "the decode format label must be upper case")
    for key in ("original_size", "working_size"):
        size = payload[key]
        if not isinstance(size, (list, tuple)) or len(size) != 2:
            raise CatalogError(ARTIFACT_INVALID, f"{key} must be a width/height pair")
        _positive_int(size[0], where=f"{key}[0]")
        _positive_int(size[1], where=f"{key}[1]")
    _number(payload["scale"], where="scale", low=0.0, high=1.0)
    faces = payload["faces"]
    if not isinstance(faces, (list, tuple)):
        raise CatalogError(ARTIFACT_INVALID, "faces must be a list")
    if int(payload["face_count"]) != len(faces):
        raise CatalogError(ARTIFACT_INVALID, "face_count does not match the face list")
    if len(faces) > contract.MAX_FACES:
        raise CatalogError(
            FACE_RESULT_TOO_LARGE,
            "the face document has more faces than one artifact may carry",
            details={"faces": len(faces), "max_faces": contract.MAX_FACES},
        )
    low = 0
    seen: set[str] = set()
    for expected_ordinal, face in enumerate(faces):
        if not isinstance(face, Mapping) or frozenset(face) != FACE_KEYS:
            raise CatalogError(ARTIFACT_INVALID, "a face does not match the frozen shape")
        if int(face["ordinal"]) != expected_ordinal:
            raise CatalogError(ARTIFACT_INVALID, "face ordinals must be 0..n-1 in order")
        bbox = face["bbox"]
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            raise CatalogError(ARTIFACT_INVALID, "a face bbox must have four numbers")
        left, top, right, bottom = (_number(value, where="bbox", low=-1e7, high=1e7) for value in bbox)
        if right <= left or bottom <= top:
            raise CatalogError(ARTIFACT_INVALID, "a face bbox must have a positive area")
        landmarks = face["landmarks"]
        if not isinstance(landmarks, (list, tuple)) or len(landmarks) != 5:
            raise CatalogError(ARTIFACT_INVALID, "a face needs exactly five landmarks")
        for point in landmarks:
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                raise CatalogError(ARTIFACT_INVALID, "a landmark must be a pair")
            _number(point[0], where="landmark.x", low=-1e7, high=1e7)
            _number(point[1], where="landmark.y", low=-1e7, high=1e7)
        _number(face["det_score"], where="det_score", low=0.0, high=1.0)
        _number(face["face_pixels"], where="face_pixels", low=0.0, high=1e7)
        _number(face["blur_variance"], where="blur_variance", low=0.0, high=1e12)
        state = str(face["quality_state"])
        reason = face["quality_reason"]
        if state not in ("OK", "LOW"):
            raise CatalogError(ARTIFACT_INVALID, "a face quality state must be OK or LOW")
        if (state == "LOW") != (reason is not None):
            raise CatalogError(
                ARTIFACT_INVALID, "only a low-quality face carries a quality reason"
            )
        if reason is not None and str(reason) not in (
            contract.QUALITY_SMALL,
            contract.QUALITY_BLURRY,
            contract.QUALITY_LOW_SCORE,
        ):
            raise CatalogError(ARTIFACT_INVALID, "a face quality reason is not a known one")
        if state == "LOW":
            low += 1
        vector = face["embedding"]
        if not isinstance(vector, (list, tuple)) or len(vector) != contract.FACE_DIMENSION:
            raise CatalogError(
                ARTIFACT_INVALID,
                "a face embedding must have the pinned dimension",
                details={"dimension": contract.FACE_DIMENSION},
            )
        norm = 0.0
        for value in vector:
            number = _number(value, where="embedding", low=-1.0, high=1.0)
            norm += number * number
        if not math.isfinite(norm) or abs(math.sqrt(norm) - 1.0) > 1e-3:
            raise CatalogError(ARTIFACT_INVALID, "a face embedding is not L2-normalised")
        expected_id = face_id_for(
            input_revision=revision,
            ordinal=expected_ordinal,
            bbox=bbox,
            spec_revision=expected_spec,
            video_poster_time=payload["poster_time_ms"] if video_poster else None,
        )
        if str(face["face_id"]) != expected_id:
            raise CatalogError(
                ARTIFACT_INVALID,
                "a face_id does not match its content revision, generation and geometry",
            )
        if expected_id in seen:
            raise CatalogError(ARTIFACT_INVALID, "a face_id is repeated in one document")
        seen.add(expected_id)
    if int(payload["low_quality_faces"]) != low:
        raise CatalogError(ARTIFACT_INVALID, "low_quality_faces does not match the faces")


# ------------------------------------------------------------------------- persistence
def human_controlled_face_ids(connection: sqlite3.Connection, *, asset_id: int) -> set[str]:
    """Faces of one asset that P3-03/P3-04 human tables already own.

    Those tables do not exist in this build, so the answer is empty today - but the *read*
    happens here, on every commit, so the moment they exist the automatic path cannot create,
    change or delete anything about such a face. The columns read are the ones architecture
    §4.2 fixes (``face_assignment_controls.face_id``/``mode``, ``face_exclusions.face_id``).
    """
    controlled: set[str] = set()
    tables = {
        str(row[0])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if "face_person_links" in tables:
        controlled.update(
            str(row[0]) for row in connection.execute(
                "SELECT l.face_id FROM face_person_links l JOIN faces f ON f.face_id=l.face_id "
                "WHERE f.asset_id=? AND l.assignment_kind='MANUAL' AND l.decision='CONFIRMED'",
                (int(asset_id),),
            )
        )
    if "face_assignment_controls" in tables:
        controlled.update(
            str(row[0])
            for row in connection.execute(
                "SELECT c.face_id FROM face_assignment_controls AS c "
                "JOIN faces AS f ON f.face_id = c.face_id WHERE f.asset_id = ? "
                "AND c.mode IN ('MANUAL_ASSIGNED', 'MANUAL_UNASSIGNED')",
                (int(asset_id),),
            )
        )
    if "face_exclusions" in tables:
        controlled.update(
            str(row[0])
            for row in connection.execute(
                "SELECT e.face_id FROM face_exclusions AS e "
                "JOIN faces AS f ON f.face_id = e.face_id WHERE f.asset_id = ? "
                "AND e.active = 1",
                (int(asset_id),),
            )
        )
    if "face_inbox_hidden" in tables:
        controlled.update(
            str(row[0])
            for row in connection.execute(
                "SELECT h.face_id FROM face_inbox_hidden AS h "
                "JOIN faces AS f ON f.face_id=h.face_id WHERE f.asset_id=? "
                "AND h.ignore_state='EXCLUDED'",
                (int(asset_id),),
            )
        )
    return controlled


def _ensure_generation(
    connection: sqlite3.Connection, *, now_ms: int, spec_revision: str
) -> str:
    generation_id = generation_id_for(
        contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID, spec_revision=spec_revision
    )
    connection.execute(
        "INSERT OR IGNORE INTO face_index_generations(generation_id, space_id, processor_id, "
        "spec_revision, dimension, metric, normalization, state, is_active, created_at, "
        "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, ?)",
        (
            generation_id,
            contract.FACE_SPACE_ID,
            contract.FACE_PROCESSOR_ID,
            str(spec_revision),
            contract.FACE_DIMENSION,
            contract.FACE_METRIC,
            contract.FACE_NORMALIZATION,
            int(now_ms),
            int(now_ms),
        ),
    )
    row = connection.execute(
        "SELECT space_id, processor_id, spec_revision, dimension, state "
        "FROM face_index_generations WHERE generation_id = ?",
        (generation_id,),
    ).fetchone()
    if row is None or str(row["space_id"]) != contract.FACE_SPACE_ID:
        raise CatalogError(
            ARTIFACT_INVALID,
            "the face candidate generation does not belong to this processor's face space",
        )
    if str(row["spec_revision"]) != str(spec_revision):
        raise CatalogError(
            ARTIFACT_INVALID,
            "the face candidate generation was created by another detection revision",
        )
    return generation_id


def persist_face_document(
    connection: sqlite3.Connection,
    *,
    job: Any,
    result: Any,
    prepared: Any,
    now_ms: int,
) -> bool:
    """Write the current faces of one asset inside the caller's transaction."""
    documents = [
        item
        for item in prepared
        if str(item.ref.artifact_type) == "structured"
        and str(item.ref.artifact_id).startswith(ARTIFACT_ID_PREFIX)
    ]
    if not documents:
        return False
    item = documents[0]
    try:
        payload = json.loads(item.payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CatalogError(ARTIFACT_INVALID, "the face document payload is not valid JSON") from error
    spec_revision = str(payload.get("spec_revision", contract.FACE_SPEC_REVISION))
    source_detail = spec_revision == contract.FACE_DETAIL_SPEC_REVISION
    automatic_detail = source_detail and str(
        getattr(job, "task_type", "")
    ) == contract.FACE_DETAIL_AUTO_TASK_TYPE
    validate_payload(payload)
    asset_id = int(job.subject_id)
    row = connection.execute(
        "SELECT sha256 FROM assets WHERE asset_id = ?", (asset_id,)
    ).fetchone()
    if row is None:
        raise CatalogError(ARTIFACT_INVALID, "the face document subject asset does not exist")
    if str(row["sha256"]) != str(result.input_revision):
        raise CatalogError(
            STALE_INPUT_REVISION,
            "the asset content changed before the face document could be committed",
            details={"asset_id": asset_id},
        )
    task = str(getattr(job, "task_type", ""))
    video_hd = task.startswith(contract.FACE_VIDEO_HD_TASK_TYPE + "_")
    if task.startswith(contract.FACE_VIDEO_TASK_TYPE + "_") or video_hd:
        expected_task = (f"{contract.FACE_VIDEO_HD_TASK_TYPE}_{payload.get('poster_time_ms')}" if video_hd
                         else contract.video_face_task_type(payload.get("poster_time_ms", 0)))
        if ("poster_time_ms" not in payload or task != expected_task or
                (spec_revision == contract.FACE_VIDEO_HD_SPEC_REVISION) != video_hd):
            raise CatalogError(ARTIFACT_INVALID, "video job requires a poster face document")
        poster = connection.execute(
            "SELECT poster_time_ms FROM asset_video_metadata WHERE asset_id=? AND input_revision=? "
            "AND processor_id='video-poster@1' AND probe_status='READY'",
            (asset_id, str(result.input_revision)),
        ).fetchone()
        if poster is None or poster["poster_time_ms"] != payload["poster_time_ms"]:
            raise CatalogError(STALE_INPUT_REVISION, "the video poster changed before publication")
        connection.execute(
            "INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (f"video_face_current:{asset_id}",
             f"{result.input_revision}:{'video-face@2' if video_hd else 'video-poster@1'}:{payload['poster_time_ms']}"),
        )
    elif "poster_time_ms" in payload:
        raise CatalogError(ARTIFACT_INVALID, "poster document requires a video job")
    revision_row = connection.execute(
        "SELECT COALESCE(MAX(face_revision), 0) AS revision FROM faces "
        "WHERE asset_id = ? AND spec_revision = ?",
        (asset_id, spec_revision),
    ).fetchone()
    face_revision = int(revision_row["revision"]) + 1
    generation_id = _ensure_generation(
        connection, now_ms=int(now_ms), spec_revision=spec_revision
    )
    faces = list(payload["faces"])
    if video_hd and not faces:
        connection.execute(
            "UPDATE face_index_generations SET state='READY',updated_at=? "
            "WHERE generation_id=? AND state='PENDING' AND NOT EXISTS "
            "(SELECT 1 FROM face_index_outbox WHERE generation_id=? AND state IN ('PENDING','IN_FLIGHT'))",
            (int(now_ms), generation_id, generation_id),
        )
    connection.execute(
        "INSERT OR IGNORE INTO face_detail_coordinate_frames(artifact_id,input_revision,width,height) "
        "VALUES(?,?,?,?)",
        (str(item.ref.artifact_id), str(result.input_revision), *payload["original_size"]),
    )
    new_ids = {str(face["face_id"]) for face in faces}
    protected = human_controlled_face_ids(connection, asset_id=asset_id)
    if not video_hd:
        _retire_stale_faces(
            connection,
            asset_id=asset_id,
            keep=new_ids,
            protected=protected,
            generation_id=generation_id,
            spec_revision=spec_revision,
            now_ms=int(now_ms),
        )
    _park_rewritten_ordinals(
        connection, asset_id=asset_id, keep=new_ids, spec_revision=spec_revision, now_ms=int(now_ms)
    )
    ordinals = _free_ordinals(
        connection, asset_id=asset_id, keep=new_ids, wanted=len(faces), spec_revision=spec_revision
    )
    for face, ordinal in zip(faces, ordinals, strict=True):
        _upsert_face(
            connection,
            face=face,
            asset_id=asset_id,
            ordinal=ordinal,
            input_revision=str(result.input_revision),
            location_id=payload["location_id"],
            artifact_id=str(item.ref.artifact_id),
            face_revision=face_revision,
            generation_id=generation_id,
            spec_revision=spec_revision,
            queue_for_index=(not source_detail) or automatic_detail,
            now_ms=int(now_ms),
        )
    # ADR-0010 §3.1/§3.4: the reviewable old/new mapping of this asset is refreshed in the
    # very transaction that wrote the new rows, and *after* the retirement above - so a
    # removed candidate is already gone when the candidates are recomputed and can never be
    # kept alive by the provisional hold.
    from photo_search.persons import mapping as mapping_module

    if not video_hd:
        mapping_module.generate_candidates_for_asset(
            connection,
            asset_id=asset_id,
            new_face_ids=sorted(new_ids),
            now_ms=int(now_ms),
            new_spec_revision=spec_revision,
        )
    if not source_detail:
        connection.execute(
            "INSERT INTO face_association_queue(asset_id, spec_revision, face_revision, queued_at) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(asset_id) DO UPDATE SET spec_revision = excluded.spec_revision, "
            "face_revision = excluded.face_revision, queued_at = excluded.queued_at",
            (asset_id, spec_revision, int(face_revision), int(now_ms)),
        )
    elif automatic_detail:
        from photo_search.face.detail_policy import authorize

        authorize(connection, asset_id=asset_id, input_revision=str(result.input_revision),
                  artifact_id=str(item.ref.artifact_id), now_ms=int(now_ms))
        connection.execute(
            "INSERT INTO face_detail_association_queue(asset_id, spec_revision, face_revision, queued_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(asset_id, spec_revision) DO UPDATE SET "
            "face_revision = excluded.face_revision, queued_at = excluded.queued_at",
            (asset_id, spec_revision, int(face_revision), int(now_ms)),
        )
    return True


def _retire_stale_faces(
    connection: sqlite3.Connection,
    *,
    asset_id: int,
    keep: set[str],
    protected: set[str],
    generation_id: str,
    spec_revision: str,
    now_ms: int,
) -> None:
    """Drop this asset's rows a new detection no longer contains, never a human-owned one."""
    rows = connection.execute(
        "SELECT face_id FROM faces WHERE asset_id = ? AND spec_revision = ?",
        (int(asset_id), str(spec_revision)),
    ).fetchall()
    stale = [
        str(row["face_id"])
        for row in rows
        if str(row["face_id"]) not in keep and str(row["face_id"]) not in protected
    ]
    if stale:
        # ADR-0010 §3.4/§7: a removed candidate leaves a ``STALE`` mapping row behind, and a
        # removed old anchor loses its now-meaningless group before its ``faces`` row goes.
        from photo_search.persons import mapping as mapping_module

        mapping_module.retire_mapping_faces(connection, face_ids=stale, now_ms=int(now_ms))
    for face_id in stale:
        connection.execute("DELETE FROM face_candidates WHERE face_id = ?", (face_id,))
        connection.execute("DELETE FROM face_index_entries WHERE face_id = ?", (face_id,))
        connection.execute("DELETE FROM face_index_outbox WHERE face_id = ?", (face_id,))
        connection.execute("DELETE FROM face_person_links WHERE face_id = ?", (face_id,))
        connection.execute("DELETE FROM face_embeddings WHERE face_id = ?", (face_id,))
        connection.execute("DELETE FROM faces WHERE face_id = ?", (face_id,))
    # A protected face keeps its row *and* its ordinal: the new detection has to avoid it
    # (see ``_free_ordinals``), so a human-owned anchor is never renumbered or displaced.


def _park_rewritten_ordinals(
    connection: sqlite3.Connection,
    *,
    asset_id: int,
    keep: set[str],
    spec_revision: str,
    now_ms: int,
) -> None:
    """Move the rows this commit is about to rewrite out of the ordinal space.

    The frozen ``UNIQUE(asset_id, spec_revision, ordinal)`` is checked per statement, so a
    re-detection that reorders two faces would otherwise collide with itself while
    updating. The final ordinals are assigned immediately afterwards.
    """
    if not keep:
        return
    ordered = sorted(keep)
    placeholders = ", ".join("?" for _ in ordered)
    connection.execute(
        f"UPDATE faces SET ordinal = ordinal + ?, updated_at = ? "
        f"WHERE asset_id = ? AND spec_revision = ? AND ordinal < ? "
        f"AND face_id IN ({placeholders})",
        (
            _ORDINAL_PARK_OFFSET,
            int(now_ms),
            int(asset_id),
            str(spec_revision),
            _ORDINAL_PARK_OFFSET,
            *ordered,
        ),
    )


def _free_ordinals(
    connection: sqlite3.Connection,
    *,
    asset_id: int,
    keep: set[str],
    wanted: int,
    spec_revision: str,
) -> list[int]:
    """The ordinals the new detection may take, avoiding every surviving other face."""
    used = {
        int(row["ordinal"])
        for row in connection.execute(
            "SELECT ordinal, face_id FROM faces WHERE asset_id = ? AND spec_revision = ?",
            (int(asset_id), str(spec_revision)),
        ).fetchall()
        if str(row["face_id"]) not in keep
    }
    ordinals: list[int] = []
    candidate = 0
    while len(ordinals) < int(wanted):
        if candidate not in used:
            ordinals.append(candidate)
        candidate += 1
    return ordinals


def _upsert_face(
    connection: sqlite3.Connection,
    *,
    face: Mapping[str, Any],
    asset_id: int,
    ordinal: int,
    input_revision: str,
    location_id: int | None,
    artifact_id: str,
    face_revision: int,
    generation_id: str,
    spec_revision: str,
    queue_for_index: bool,
    now_ms: int,
) -> None:
    face_id = str(face["face_id"])
    blob = embedding_blob(face["embedding"])
    connection.execute(
        "INSERT INTO faces(face_id, asset_id, spec_revision, detector_id, ordinal, "
        "input_revision, location_id, bbox_json, landmarks_json, det_score, face_pixels, "
        "blur_variance, quality_state, quality_reason, artifact_id, face_revision, "
        "created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(face_id) DO UPDATE SET ordinal = excluded.ordinal, "
        "input_revision = excluded.input_revision, location_id = excluded.location_id, "
        "bbox_json = excluded.bbox_json, landmarks_json = excluded.landmarks_json, "
        "det_score = excluded.det_score, face_pixels = excluded.face_pixels, "
        "blur_variance = excluded.blur_variance, quality_state = excluded.quality_state, "
        "quality_reason = excluded.quality_reason, artifact_id = excluded.artifact_id, "
        "face_revision = excluded.face_revision, updated_at = excluded.updated_at",
        (
            face_id,
            int(asset_id),
            str(spec_revision),
            contract.FACE_DETECTOR_ID,
            int(ordinal),
            str(input_revision),
            None if location_id is None else int(location_id),
            canonical_json({"bbox": [float(value) for value in face["bbox"]]}),
            canonical_json(
                {"landmarks": [[float(x), float(y)] for x, y in face["landmarks"]]}
            ),
            float(face["det_score"]),
            float(face["face_pixels"]),
            float(face["blur_variance"]),
            str(face["quality_state"]),
            face["quality_reason"],
            str(artifact_id),
            int(face_revision),
            int(now_ms),
            int(now_ms),
        ),
    )
    connection.execute(
        "INSERT INTO face_embeddings(face_id, processor_id, space_id, dimension, metric, "
        "normalization, vector_blob, vector_sha256, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(face_id, processor_id) DO UPDATE SET space_id = excluded.space_id, "
        "dimension = excluded.dimension, metric = excluded.metric, "
        "normalization = excluded.normalization, vector_blob = excluded.vector_blob, "
        "vector_sha256 = excluded.vector_sha256, updated_at = excluded.updated_at",
        (
            face_id,
            contract.FACE_PROCESSOR_ID,
            contract.FACE_SPACE_ID,
            contract.FACE_DIMENSION,
            contract.FACE_METRIC,
            contract.FACE_NORMALIZATION,
            blob,
            hashlib.sha256(blob).hexdigest(),
            int(now_ms),
            int(now_ms),
        ),
    )
    if queue_for_index:
        queue_candidate(
            connection,
            face_id=face_id,
            generation_id=generation_id,
            artifact_id=str(artifact_id),
            now_ms=int(now_ms),
        )


def queue_candidate(
    connection: sqlite3.Connection,
    *,
    face_id: str,
    generation_id: str,
    artifact_id: str,
    now_ms: int,
    projection_revision: int | None = None,
) -> None:
    """Put one face in the independent candidate index's outbox and entry table.

    The event is written in the same transaction as the face facts (so it cannot be lost)
    but the candidate row itself is published outside it by the coordinator and only then
    confirmed - the P2-03 discipline, in its own face-scoped namespace.
    """
    if projection_revision is None:
        projection_revision = int(
            connection.execute(
                "SELECT COALESCE(MAX(projection_revision), 0) + 1 FROM face_index_outbox "
                "WHERE space_id = ? AND face_id = ? AND generation_id = ?",
                (contract.FACE_SPACE_ID, str(face_id), str(generation_id)),
            ).fetchone()[0]
        )
    payload = {
        "face_id": str(face_id),
        "generation_id": str(generation_id),
        "projection_revision": int(projection_revision),
        "space_id": contract.FACE_SPACE_ID,
    }
    payload_json = canonical_json(payload)
    connection.execute(
        "INSERT INTO face_index_outbox(event_id, event_type, face_id, space_id, generation_id, "
        "projection_revision, payload_json, payload_checksum, state, attempts, last_error_code, "
        "created_at, updated_at) VALUES (?, 'UPSERT_FACE', ?, ?, ?, ?, ?, ?, 'PENDING', 0, NULL, "
        "?, ?) ON CONFLICT(event_id) DO NOTHING",
        (
            event_id_for(
                face_id=str(face_id),
                generation_id=str(generation_id),
                revision=int(projection_revision),
            ),
            str(face_id),
            contract.FACE_SPACE_ID,
            str(generation_id),
            int(projection_revision),
            payload_json,
            hashlib.sha256(payload_json.encode("utf-8")).hexdigest(),
            int(now_ms),
            int(now_ms),
        ),
    )
    connection.execute(
        "INSERT INTO face_index_entries(generation_id, face_id, artifact_id, "
        "confirmation_revision, confirmed_at, state) VALUES (?, ?, ?, ?, NULL, "
        "'PENDING_REPAIR') "
        "ON CONFLICT(generation_id, face_id) DO UPDATE SET artifact_id = excluded.artifact_id, "
        "confirmation_revision = excluded.confirmation_revision, confirmed_at = NULL, "
        "state = 'PENDING_REPAIR'",
        (str(generation_id), str(face_id), str(artifact_id), int(projection_revision)),
    )
