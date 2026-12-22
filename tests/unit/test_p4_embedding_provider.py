"""P4-Embedding-Arch: provider identity, the unified spec, and the candidate rules.

Nothing here loads a real model: the manifests are the shipped ones (plus small generated
copies), the adapters are deterministic stand-ins handed through the same calls the production
paths use, and the Qwen adapter is only exercised on the parts that run *before* a model is
loaded (identity, pinned-file verification, device resolution, placement auditing, local-only
input). The real CUDA closure lives in ``tools/diagnostics/p4_embedding_provider_smoke.py``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Sequence

import pytest
from p2_search_fixtures import build_library

from photo_search.catalog.errors import (
    EMBEDDING_DEVICE_UNAVAILABLE,
    EMBEDDING_MANIFEST_INVALID,
    EMBEDDING_PROVIDER_UNKNOWN,
    EMBEDDING_WEIGHTS_HASH_MISMATCH,
    EMBEDDING_WEIGHTS_MISSING,
    PROCESSOR_MISMATCH,
    SPACE_MISMATCH,
    CatalogError,
)
from photo_search.indexing import semantic
from photo_search.models.embedding import base
from photo_search.models.embedding import cli as embedding_cli
from photo_search.models.embedding.qwen3_vl import (
    Qwen3VLEmbeddingAdapter,
    QwenRuntimeConfig,
    verify_pinned_files,
)
from photo_search.models.embedding.registry import EmbeddingRegistry, registry_for
from photo_search.runtime.device import DevicePolicy, DeviceResolution
from photo_search.scheduler.contracts import canonical_json
from photo_search.search.service import (
    _channel_summary,
    _entries_of,
    strong_match_max_distance,
    strong_match_policy,
)
from photo_search.workers.query_encoder import pinned_embedding_spec

REPO_ROOT = Path(__file__).resolve().parents[2]
CLIP_MANIFEST = REPO_ROOT / "tools" / "prepare_models" / "manifests" / "chinese-clip-vit-b-16.json"
CLIP_EXIF_V2_MANIFEST = (
    REPO_ROOT / "tools" / "prepare_models" / "manifests" / "chinese-clip-vit-b-16-exif-v2.json"
)
QWEN_MANIFEST = (
    REPO_ROOT / "tools" / "prepare_models" / "manifests" / "qwen3-vl-embedding-2b.json"
)
QWEN_EXIF_V2_MANIFEST = (
    REPO_ROOT / "tools" / "prepare_models" / "manifests" / "qwen3-vl-embedding-2b-exif-v2.json"
)
QWEN_1024D_EXIF_V2_MANIFEST = (
    REPO_ROOT / "tools" / "prepare_models" / "manifests" / "qwen3-vl-embedding-2b-1024d-exif-v2.json"
)

#: The identity the historical Chinese-CLIP index was published under. These two strings are the
#: compatibility contract of this task: an existing catalog references them by name.
HISTORICAL_PROCESSOR = "chinese-clip-vit-b-16@36e679e65c2a"
HISTORICAL_SPACE = "chinese-clip-vit-b-16:c8ac42d3907c57b0"
QWEN_SPACE_PREFIX = "qwen3-vl-embedding-2b:"
DIMENSION = 512
PHOTOS = ("red.jpg", "green.jpg", "blue.jpg")


def read(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_manifest(tmp_path: Path, document: dict[str, Any], name: str = "manifest.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8", newline="\n")
    return path


def clip_manifest_with(tmp_path: Path, **provider: Any) -> Path:
    """The shipped Chinese-CLIP manifest with an explicit provider block."""
    document = read(CLIP_MANIFEST)
    block = {
        "provider_id": "chinese-clip-vit-b-16",
        "display_name": "Chinese-CLIP ViT-B-16",
        "adapter": "chinese_clip_onnx",
        "model_dir": "models/chinese_clip/vit-b-16",
        "device_policy": "cpu_allowed",
    }
    block.update(provider)
    document["provider"] = block
    return write_manifest(tmp_path, document, "clip.json")


class StubAdapter:
    """A deterministic stand-in for one space (both towers), as the production calls expect."""

    def __init__(self, spec: Any, *, device: str = "cuda") -> None:
        self._spec = spec
        self.device = str(device)
        self.paths: list[str] = []

    def spec(self) -> Any:
        return self._spec

    def health(self) -> dict[str, Any]:
        return {
            "loaded": True,
            "runtime_observed_at": 1_700_000_000_000,
            "spec": self._spec.envelope,
            "device": {
                "device": self.device,
                "provider": "CUDAExecutionProvider" if self.device == "cuda" else "CPUExecutionProvider",
                "precision": "FP32",
                "cpu_fallback_disabled": True,
            },
            "runtime": {
                "runtime_backend": "onnxruntime",
                "runtime_package": "onnxruntime-gpu",
                "runtime_version": "1.30.0",
                "providers": ["CUDAExecutionProvider", "CPUExecutionProvider"],
                "cuda_available": True,
            },
        }

    def encode_image(self, path: str) -> list[float]:
        self.paths.append(str(path))
        dimension = int(self._spec.envelope["dimension"])
        digest = hashlib.sha256(Path(path).read_bytes()).digest()
        vector = [0.0] * dimension
        vector[int.from_bytes(digest[:4], "big") % dimension] = 1.0
        return vector

    def encode_queries(self, texts: Sequence[str], cancellation: Any = None) -> list[list[float]]:
        dimension = int(self._spec.envelope["dimension"])
        return [[1.0] + [0.0] * (dimension - 1) for _ in texts]


def fake_resolution(device: str = "cuda") -> DeviceResolution:
    return DeviceResolution(
        requested_device=None,
        device=device,
        provider="PyTorchCUDA" if device == "cuda" else "PyTorchCPU",
        policy=DevicePolicy.GPU_REQUIRED,
        is_degradation=False,
        reason="test",
        available_providers=("PyTorchCUDA", "PyTorchCPU"),
        precision="FP16",
        strict_fp32=False,
    )


class FakeCuda:
    def __init__(self, available: bool) -> None:
        self._available = bool(available)
        self.empty_cache_calls = 0

    def is_available(self) -> bool:
        return self._available

    def get_device_name(self, index: int) -> str:
        return "Fake RTX"

    def empty_cache(self) -> None:
        self.empty_cache_calls += 1


class FakeTorch:
    def __init__(self, available: bool = True) -> None:
        self.cuda = FakeCuda(available)
        self.float16 = FakeDtype(True)
        self.float32 = FakeDtype(True)
        self.float16.name = "float16"
        self.float32.name = "float32"
        self.__version__ = "2.8.0+cu128"
        self.allocations: list[str] = []

    def zeros(self, *_: Any, device: str = "cpu", **__: Any) -> Any:
        if device.startswith("cuda") and not self.cuda.is_available():
            raise RuntimeError("CUDA driver is unavailable")
        self.allocations.append(str(device))
        return SimpleNamespace(add_=lambda value: None)


class FakeDtype:
    def __init__(self, floating: bool) -> None:
        self.is_floating_point = bool(floating)


class FakeParameter:
    def __init__(self, device: str, dtype: FakeDtype) -> None:
        self.device = device
        self.dtype = dtype


class FakeModel:
    def __init__(self, parameters: dict[str, FakeParameter]) -> None:
        self._parameters = parameters

    def named_parameters(self) -> list[tuple[str, FakeParameter]]:
        return list(self._parameters.items())


def qwen_adapter(tmp_path: Path, **overrides: Any) -> Qwen3VLEmbeddingAdapter:
    document = read(QWEN_MANIFEST)
    for key, value in overrides.items():
        document[key] = value
    path = write_manifest(tmp_path, document, "qwen.json")
    return Qwen3VLEmbeddingAdapter(
        tmp_path / "model", path, QwenRuntimeConfig(device_policy="gpu_required")
    )


# ------------------------------------------------------------------ identity and the spec
def test_the_historical_clip_manifest_keeps_its_exact_identity() -> None:
    manifest = read(CLIP_MANIFEST)
    identity = base.identity_of(manifest)
    assert identity.provider_id == "chinese-clip-vit-b-16"
    assert identity.adapter == base.CLIP_ADAPTER
    assert identity.processor_id == HISTORICAL_PROCESSOR
    assert identity.space_id == HISTORICAL_SPACE
    assert (identity.dimension, identity.metric, identity.normalization_version) == (512, "cosine", "L2-v1")
    # The pre-P4 digest, recomputed independently here.
    expected = hashlib.sha256(
        canonical_json(
            {
                "model": manifest["model"],
                "embedding": manifest["embedding"],
                "preprocessing": manifest["preprocessing"],
                "tokenizer": manifest["tokenizer"],
                "onnx": manifest["onnx"],
            }
        ).encode("utf-8")
    ).hexdigest()
    assert identity.config_hash == expected
    assert identity.model_revision == "36e679e65c2a2fead755ae21162091293ad37834"
    assert identity.device_policy == "cpu_allowed"


def test_the_legacy_spec_document_is_unchanged() -> None:
    spec = pinned_embedding_spec(CLIP_MANIFEST)
    assert spec.spec_revision == "chinese-clip-vit-b-16-query-v1"
    assert spec.processor_id == HISTORICAL_PROCESSOR
    assert spec.envelope["space_id"] == HISTORICAL_SPACE
    assert spec.envelope["dimension"] == DIMENSION
    assert spec.device_policy == "CPU_ALLOWED"
    assert spec.runtime_backend == "onnxruntime"
    assert spec.runtime_package_id == "onnxruntime@1.30.0"
    assert spec.envelope["max_tokens"] == 52
    assert spec.envelope["max_pixels"] == 224 * 224
    assert [item["name"] for item in spec.envelope["weights"]] == [
        "image_tower.fp32.onnx",
        "text_tower.fp32.onnx",
    ]


def test_the_qwen_manifest_is_its_own_space_at_the_same_dimension() -> None:
    identity = base.identity_of(read(QWEN_MANIFEST))
    assert identity.provider_id == "qwen3-vl-embedding-2b"
    assert identity.adapter == base.QWEN_ADAPTER
    assert identity.processor_id == "qwen3-vl-embedding-2b@9f2f7e710d6d"
    assert identity.space_id.startswith(QWEN_SPACE_PREFIX)
    assert identity.dimension == DIMENSION  # same dimension as Chinese-CLIP, different space
    spec = pinned_embedding_spec(QWEN_MANIFEST)
    assert spec.spec_revision == "qwen3-vl-embedding-2b-query-v1"
    assert spec.device_policy == "GPU_REQUIRED"
    assert spec.runtime_backend == "pytorch"
    assert spec.runtime_package_id == "torch@2.8.0+cu128"
    assert list(spec.supported_devices) == ["gpu"]
    assert list(spec.supported_precisions) == ["FP16"]
    assert spec.envelope["max_tokens"] == 8192
    assert spec.envelope["max_pixels"] == 262144
    assert spec.envelope["space_id"] != HISTORICAL_SPACE
    assert [item["name"] for item in spec.envelope["weights"]][0] == "model.safetensors"


def test_qwen_1024d_trial_is_a_shared_weight_but_distinct_identity_configuration(tmp_path: Path) -> None:
    old = read(QWEN_EXIF_V2_MANIFEST)
    trial = read(QWEN_1024D_EXIF_V2_MANIFEST)
    expected = json.loads(json.dumps(old))
    expected["provider"]["provider_id"] = "qwen3-vl-embedding-2b-1024d-exif-v2"
    expected["provider"]["display_name"] = "Qwen3-VL-Embedding-2B (1024D, EXIF v2)"
    expected["embedding"]["dimension"] = 1024
    assert trial == expected

    old_identity = base.identity_of(old)
    trial_identity = base.identity_of(trial)
    assert trial_identity.provider_id == "qwen3-vl-embedding-2b-1024d-exif-v2"
    assert trial_identity.dimension == 1024
    assert trial_identity.weights == old_identity.weights
    assert trial_identity.processor_id != old_identity.processor_id
    assert trial_identity.space_id != old_identity.space_id

    model_dir = tmp_path / "models" / "qwen3_vl_embedding"
    model_dir.mkdir(parents=True)
    for item in trial["weights"]:
        (model_dir / item["name"]).write_bytes(b"isolated fixture; registry checks presence only")
    registry = registry_for(tmp_path)
    old_entry = registry.get("qwen3-vl-embedding-2b-exif-v2")
    trial_entry = registry.get("qwen3-vl-embedding-2b-1024d-exif-v2")
    assert old_entry.model_dir == trial_entry.model_dir
    assert old_entry.installed and trial_entry.installed
    assert old_entry.identity.processor_id != trial_entry.identity.processor_id
    assert old_entry.identity.space_id != trial_entry.identity.space_id
    assert registry.default().provider_id == "qwen3-vl-embedding-2b-exif-v2"


@pytest.mark.parametrize(
    ("family", "mutate", "space_changes", "processor_changes"),
    [
        ("clip", lambda doc: doc["artifacts"]["onnx"]["image"].update({"sha256": "b" * 64}), True, False),
        ("clip", lambda doc: doc["provider"].update({"provider_id": "chinese-clip-vit-b-16-v2"}), True, True),
        ("clip", lambda doc: doc["embedding"].update({"dimension": 1024}), True, False),
        ("clip", lambda doc: doc["preprocessing"].update({"image_size": 336}), True, False),
        ("clip", lambda doc: doc["model"].update({"resolved_revision": "d" * 40}), False, True),
        ("qwen", lambda doc: doc["preprocessing"].update({"max_pixels": 65536}), True, False),
        ("qwen", lambda doc: doc["instruction"].update({"query": "Retrieve a matching photo."}), True, False),
        ("qwen", lambda doc: doc["weights"][0].update({"sha256": "c" * 64}), True, False),
        ("qwen", lambda doc: doc["model"].update({"resolved_revision": "d" * 40}), False, True),
    ],
)
def test_any_identity_change_publishes_a_new_space_or_processor(
    family: str, mutate: Any, space_changes: bool, processor_changes: bool
) -> None:
    """Weights, preprocessing, instruction and revision changes can never reuse an old space."""
    if family == "clip":
        document = read(CLIP_MANIFEST)
        document["provider"] = {
            "provider_id": "chinese-clip-vit-b-16",
            "adapter": "chinese_clip_onnx",
            "model_dir": "models/chinese_clip/vit-b-16",
            "device_policy": "cpu_allowed",
        }
        before = base.identity_of(document)
        mutate(document)
        after = base.identity_of(document)
    else:
        document = read(QWEN_MANIFEST)
        before = base.identity_of(document)
        mutate(document)
        after = base.identity_of(document)
    assert (after.space_id != before.space_id) is space_changes
    assert (after.processor_id != before.processor_id) is processor_changes
    assert (after.space_id, after.processor_id) != (before.space_id, before.processor_id)


def test_an_unknown_or_undeclared_provider_is_refused() -> None:
    with pytest.raises(CatalogError) as refused:
        base.provider_block({"model": {"id": "someone/unknown-model"}})
    assert refused.value.code == EMBEDDING_MANIFEST_INVALID
    with pytest.raises(CatalogError):
        base.provider_block(
            {
                "model": {"id": "OFA-Sys/chinese-clip-vit-base-patch16"},
                "provider": {
                    "provider_id": "x",
                    "adapter": "not_an_adapter",
                    "model_dir": "models/x",
                    "device_policy": "cpu_allowed",
                },
            }
        )
    registry = registry_for(REPO_ROOT / "tmp" / "p4-embedding-arch" / "empty-data-root")
    with pytest.raises(CatalogError) as refused:
        registry.get("does-not-exist")
    assert refused.value.code == EMBEDDING_PROVIDER_UNKNOWN
    with pytest.raises(CatalogError) as refused:
        registry.for_processor("chinese-clip-vit-b-16@000000000000")
    assert refused.value.code == EMBEDDING_PROVIDER_UNKNOWN


def test_a_manifest_only_provider_is_reported_as_not_installed(tmp_path: Path) -> None:
    registry = registry_for(tmp_path)
    assert registry.default().provider_id == "qwen3-vl-embedding-2b-exif-v2"
    clip = registry.get("chinese-clip-vit-b-16")
    assert clip.installed is False
    assert clip.reason == "WEIGHTS_MISSING"
    assert "image_tower.fp32.onnx" in clip.missing_files
    with pytest.raises(CatalogError) as refused:
        registry.require_installed("chinese-clip-vit-b-16")
    assert refused.value.code == EMBEDDING_WEIGHTS_MISSING
    assert set(registry.get("qwen3-vl-embedding-2b").missing_files) >= {"model.safetensors"}


def test_no_default_provider_never_falls_back_to_clip() -> None:
    registry = EmbeddingRegistry(())
    assert registry.default() is None


def test_a_data_root_manifest_overrides_the_shipped_one(tmp_path: Path) -> None:
    directory = tmp_path / "models" / "manifests"
    directory.mkdir(parents=True)
    document = read(CLIP_MANIFEST)
    document["provider"] = {
        "provider_id": "chinese-clip-vit-b-16",
        "adapter": "chinese_clip_onnx",
        "model_dir": "models/chinese_clip/vit-b-16",
        "device_policy": "gpu_required",
    }
    (directory / "chinese-clip-vit-b-16.json").write_text(
        json.dumps(document), encoding="utf-8", newline="\n"
    )
    registry = EmbeddingRegistry.discover(tmp_path)
    entry = registry.get("chinese-clip-vit-b-16")
    assert entry.source == "data_root"
    assert entry.device_policy == "gpu_required"


def test_a_data_root_qwen_1024d_manifest_overrides_the_shipped_trial(tmp_path: Path) -> None:
    directory = tmp_path / "models" / "manifests"
    directory.mkdir(parents=True)
    document = read(QWEN_1024D_EXIF_V2_MANIFEST)
    document["provider"]["display_name"] = "Local Qwen 1024D configuration"
    (directory / "qwen3-vl-embedding-2b-1024d-exif-v2.json").write_text(
        json.dumps(document), encoding="utf-8", newline="\n"
    )
    registry = registry_for(tmp_path)
    entry = registry.get("qwen3-vl-embedding-2b-1024d-exif-v2")
    assert entry.source == "data_root"
    assert entry.display_name == "Local Qwen 1024D configuration"
    assert registry.default().provider_id == "qwen3-vl-embedding-2b-exif-v2"


@pytest.mark.parametrize("mismatch", ["revision", "weight_hash", "dimension"])
def test_a_mismatched_data_root_qwen_1024d_manifest_is_skipped(
    tmp_path: Path, mismatch: str
) -> None:
    directory = tmp_path / "models" / "manifests"
    directory.mkdir(parents=True)
    document = read(QWEN_1024D_EXIF_V2_MANIFEST)
    if mismatch == "revision":
        document["model"]["resolved_revision"] = "0" * 40
    elif mismatch == "weight_hash":
        document["weights"][0]["sha256"] = "0" * 64
    else:
        document["embedding"]["dimension"] = 512
    local_path = directory / "qwen3-vl-embedding-2b-1024d-exif-v2.json"
    local_path.write_text(json.dumps(document), encoding="utf-8", newline="\n")

    registry = registry_for(tmp_path)
    entry = registry.get("qwen3-vl-embedding-2b-1024d-exif-v2")

    assert str(local_path) in registry.skipped
    assert entry.source == "shipped"
    assert entry.identity.dimension == 1024
    assert entry.manifest_path == QWEN_1024D_EXIF_V2_MANIFEST


def test_a_malformed_data_root_qwen_1024d_manifest_is_skipped_and_shipped_fallback_is_used(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "models" / "manifests"
    directory.mkdir(parents=True)
    local_path = directory / "qwen3-vl-embedding-2b-1024d-exif-v2.json"
    local_path.write_text("{not-json", encoding="utf-8", newline="\n")

    registry = registry_for(tmp_path)
    entry = registry.get("qwen3-vl-embedding-2b-1024d-exif-v2")

    assert str(local_path) in registry.skipped
    assert entry.source == "shipped"
    assert entry.manifest_path == QWEN_1024D_EXIF_V2_MANIFEST


def test_a_strict_model_cannot_be_softened_into_a_cpu_run(tmp_path: Path) -> None:
    assert (
        base.effective_device_policy("gpu_required", DevicePolicy.CPU_ALLOWED)
        is DevicePolicy.GPU_REQUIRED
    )
    assert (
        base.effective_device_policy("cpu_allowed", "cpu_allowed") is DevicePolicy.CPU_ALLOWED
    )
    adapter = qwen_adapter(tmp_path)
    with pytest.raises(CatalogError) as refused:
        adapter._resolve_device(FakeTorch(available=False))
    assert refused.value.code == EMBEDDING_DEVICE_UNAVAILABLE
    assert refused.value.details["reason"] == "CUDA_UNAVAILABLE"
    assert refused.value.details["cpu_fallback"] == "disabled"
    explicit_cpu = Qwen3VLEmbeddingAdapter(
        tmp_path / "model",
        write_manifest(tmp_path, read(QWEN_MANIFEST), "qwen.json"),
        QwenRuntimeConfig(requested_device="cpu", device_policy="cpu_allowed"),
    )
    with pytest.raises(CatalogError) as refused:
        explicit_cpu._resolve_device(FakeTorch(available=True))
    assert refused.value.code == EMBEDDING_DEVICE_UNAVAILABLE


def test_the_qwen_adapter_only_accepts_local_images(tmp_path: Path) -> None:
    adapter = qwen_adapter(tmp_path)
    with pytest.raises(CatalogError) as refused:
        adapter.encode_image("https://huggingface.co/example.jpg")
    assert refused.value.code == EMBEDDING_MANIFEST_INVALID
    assert refused.value.details["reason"] == "REMOTE_INPUT_REJECTED"
    with pytest.raises(CatalogError) as refused:
        adapter.encode_image(tmp_path / "missing.jpg")
    assert refused.value.code == EMBEDDING_WEIGHTS_MISSING
    with pytest.raises(ValueError):
        adapter.encode_text("   ")
    with pytest.raises(RuntimeError):
        adapter.encode_text("a real query")  # not loaded: a query path must not fake it


def test_every_model_parameter_must_be_on_the_dispatch_device(tmp_path: Path) -> None:
    adapter = qwen_adapter(tmp_path)
    adapter._torch = FakeTorch()
    adapter._resolution = fake_resolution("cuda")
    adapter._model = FakeModel({"visual.proj.weight": FakeParameter("cpu", FakeDtype(True))})
    with pytest.raises(CatalogError) as refused:
        adapter._assert_placement()
    assert refused.value.code == EMBEDDING_DEVICE_UNAVAILABLE
    assert refused.value.details["expected"] == "cuda:0"
    adapter._model = FakeModel(
        {"visual.proj.weight": FakeParameter("cuda:0", FakeDtype(True))}
    )
    with pytest.raises(CatalogError) as refused:
        adapter._assert_placement()
    assert refused.value.details["parameter"] == "visual.proj.weight"
    adapter._model = FakeModel(
        {"visual.proj.weight": FakeParameter("cuda:0", adapter._torch.float16)}
    )
    adapter._assert_placement()  # FP16 on the CUDA device is the pinned configuration


@pytest.mark.parametrize("manifest_path", [QWEN_MANIFEST, QWEN_1024D_EXIF_V2_MANIFEST])
def test_the_pinned_files_are_verified_before_any_load(tmp_path: Path, manifest_path: Path) -> None:
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    document = read(manifest_path)
    for item in document["weights"]:
        payload = f"fake-{item['name']}".encode("utf-8")
        (model_dir / item["name"]).write_bytes(payload)
        item["sha256"] = hashlib.sha256(payload).hexdigest()
        item["bytes"] = len(payload)
    report = verify_pinned_files(model_dir, document)
    assert report["files"] == len(document["weights"])
    (model_dir / "config.json").write_bytes(b"tampered")
    with pytest.raises(CatalogError) as refused:
        verify_pinned_files(model_dir, document)
    assert refused.value.code == EMBEDDING_WEIGHTS_HASH_MISMATCH
    (model_dir / "config.json").unlink()
    with pytest.raises(CatalogError) as refused:
        verify_pinned_files(model_dir, document)
    assert refused.value.code == EMBEDDING_WEIGHTS_MISSING


def test_a_smaller_output_dimension_needs_a_declared_mrl_method(tmp_path: Path) -> None:
    document = read(QWEN_MANIFEST)
    document["embedding"]["mrl"] = ""
    with pytest.raises(CatalogError) as refused:
        Qwen3VLEmbeddingAdapter(
            tmp_path / "model", write_manifest(tmp_path, document, "qwen.json")
        )
    assert refused.value.code == EMBEDDING_MANIFEST_INVALID


def test_a_manifest_cannot_claim_a_larger_output_than_its_native_dimension() -> None:
    document = read(QWEN_MANIFEST)
    document["embedding"]["dimension"] = 4096
    with pytest.raises(CatalogError) as refused:
        base.identity_of(document)
    assert refused.value.code == EMBEDDING_MANIFEST_INVALID


# ----------------------------------------------------------- build/search space isolation
def test_a_build_refuses_an_encoder_of_another_space_with_zero_side_effects(tmp_path: Path) -> None:
    library = build_library(tmp_path, PHOTOS)
    spec = semantic.semantic_spec(CLIP_MANIFEST, {})
    adapter = StubAdapter(spec)
    try:
        with pytest.raises(CatalogError) as refused:
            semantic.build_index(
                library.catalog,
                encoder=adapter,
                manifest_path=CLIP_MANIFEST,
                expected_space_id="another-space:0000000000000000",
                limit=10,
            )
        assert refused.value.code == SPACE_MISMATCH
        with pytest.raises(CatalogError) as refused:
            semantic.build_index(
                library.catalog,
                encoder=adapter,
                manifest_path=CLIP_MANIFEST,
                expected_processor_id="another-processor@000000000000",
                limit=10,
            )
        assert refused.value.code == PROCESSOR_MISMATCH
        assert adapter.paths == []
        for table in ("artifacts", "index_entries", "index_outbox", "index_generations"):
            assert library.catalog.read_one(f"SELECT COUNT(*) AS value FROM {table}")["value"] == 0
        assert library.catalog.read_one("SELECT profile_id FROM active_search_profile")["profile_id"] is None
    finally:
        library.close()


def test_a_candidate_of_another_space_never_moves_the_pointer(tmp_path: Path) -> None:
    library = build_library(tmp_path, PHOTOS)
    try:
        served = semantic.semantic_spec(CLIP_MANIFEST, {})
        served_adapter = StubAdapter(served)
        report = semantic.build_index(
            library.catalog, encoder=served_adapter, manifest_path=CLIP_MANIFEST, limit=10
        )
        activated = semantic.ensure_search_profile(
            library.catalog,
            semantic.semantic_spec(CLIP_MANIFEST, semantic.adapter_runtime_facts(served_adapter)),
            space_id=str(served.envelope["space_id"]),
            generation_id=str(report["generation"]["generation_id"]),
        )
        assert activated["activated"] is True
        assert activated["profile_id"] == activated["active_profile_id"]

        candidate_manifest = clip_manifest_with(tmp_path, provider_id="chinese-clip-vit-b-16-v2")
        candidate_spec = semantic.semantic_spec(candidate_manifest, {})
        assert candidate_spec.envelope["space_id"] != served.envelope["space_id"]
        candidate_adapter = StubAdapter(candidate_spec)
        candidate_report = semantic.build_index(
            library.catalog,
            encoder=candidate_adapter,
            manifest_path=candidate_manifest,
            expected_space_id=str(candidate_spec.envelope["space_id"]),
            limit=10,
        )
        candidate = semantic.ensure_search_profile(
            library.catalog,
            semantic.semantic_spec(
                candidate_manifest, semantic.adapter_runtime_facts(candidate_adapter)
            ),
            space_id=str(candidate_spec.envelope["space_id"]),
            generation_id=str(candidate_report["generation"]["generation_id"]),
        )
        assert candidate["created"] is True
        assert candidate["activated"] is False
        assert candidate["reason"] == "CANDIDATE_NOT_ACTIVATED"
        assert candidate["active_profile_id"] == activated["profile_id"]
        assert library.catalog.read_one(
            "SELECT COUNT(*) AS value FROM search_profiles"
        )["value"] == 2
    finally:
        library.close()


def test_strong_match_uses_exact_manifest_provider_thresholds() -> None:
    clip_exif_space = base.identity_of(read(CLIP_EXIF_V2_MANIFEST)).space_id
    qwen_space = base.identity_of(read(QWEN_MANIFEST)).space_id
    qwen_exif_space = base.identity_of(read(QWEN_EXIF_V2_MANIFEST)).space_id
    qwen_1024d_exif_space = base.identity_of(read(QWEN_1024D_EXIF_V2_MANIFEST)).space_id

    assert strong_match_policy(HISTORICAL_SPACE) is True
    assert strong_match_max_distance(HISTORICAL_SPACE) == 1.3
    assert strong_match_policy(clip_exif_space) is True
    assert strong_match_max_distance(clip_exif_space) == 1.3
    assert strong_match_max_distance(qwen_space) == 1.5
    assert strong_match_policy(qwen_space) is True
    assert strong_match_policy(qwen_exif_space) is True
    assert strong_match_max_distance(qwen_exif_space) == 1.5
    assert strong_match_policy(qwen_1024d_exif_space) is True
    assert strong_match_max_distance(qwen_1024d_exif_space) == 1.5
    assert strong_match_max_distance("unknown-space:abc") is None
    assert strong_match_max_distance("qwen3-vl-embedding-2b-1024dx-exif-v2:abc") is None
    assert strong_match_max_distance("qwen3-vl-embedding-2bx:abc") is None
    assert strong_match_max_distance("chinese-clip-vit-b-16-exif-v20:abc") is None
    assert strong_match_max_distance("") is None
    assert strong_match_policy(None) is False
    payload = {
        "channels": {
            "fts": [],
            "vector": [
                {"asset_id": 1, "distance": 1.49},
                {"asset_id": 2, "distance": 1.5},
                {"asset_id": 3, "distance": 1.500001},
            ],
        },
        "hits": [
            {
                "asset_id": asset_id,
                "score": 1.0 / asset_id,
                "matched_by": {"vector": asset_id},
                "hit_reason": "SEMANTIC",
                "matched_text": (),
                "semantic_ready": True,
            }
            for asset_id in (1, 2, 3)
        ],
        "vector_scan": {"blocks": 1, "scanned_assets": 1, "truncated": False},
        "authoritative": {"total": 1, "count": 1, "truncated": False, "order": "asset_id"},
    }
    clip_summary = _channel_summary(
        payload, match=object(), binding=SimpleNamespace(space_id=HISTORICAL_SPACE), top_k=5000
    )
    qwen_summary = _channel_summary(
        payload, match=object(), binding=SimpleNamespace(space_id=qwen_space), top_k=5000
    )
    qwen_1024d_summary = _channel_summary(
        payload,
        match=object(),
        binding=SimpleNamespace(space_id=qwen_1024d_exif_space),
        top_k=5000,
    )
    unknown_summary = _channel_summary(
        payload, match=object(), binding=SimpleNamespace(space_id="unknown-space:abc"), top_k=5000
    )
    assert clip_summary["vector"]["strong_match_available"] is True
    assert clip_summary["vector"]["strong_match_count"] == 0
    assert qwen_summary["vector"]["strong_match_available"] is True
    assert qwen_summary["vector"]["strong_match_count"] == 2
    assert qwen_1024d_summary["vector"]["strong_match_available"] is True
    assert qwen_1024d_summary["vector"]["strong_match_count"] == 2
    qwen_1024d_boundary_payload = {
        **payload,
        "channels": {
            **payload["channels"],
            "vector": [
                {"asset_id": 30, "distance": 1.49},
                {"asset_id": 31, "distance": 1.5},
                {"asset_id": 32, "distance": 1.500001},
            ],
        },
    }
    qwen_1024d_boundary = _channel_summary(
        qwen_1024d_boundary_payload,
        match=object(),
        binding=SimpleNamespace(space_id=qwen_1024d_exif_space),
        top_k=5000,
    )["vector"]
    assert qwen_1024d_boundary["strong_match_count"] == 2
    assert unknown_summary["vector"]["strong_match_available"] is False
    assert unknown_summary["vector"]["strong_match_count"] == 0
    assert clip_summary["vector"]["candidates"] == qwen_summary["vector"]["candidates"]
    assert clip_summary["vector"]["truncated"] == qwen_summary["vector"]["truncated"]
    assert clip_summary["fts"] == qwen_summary["fts"]
    assert clip_summary["authoritative"] == qwen_summary["authoritative"]
    assert tuple(entry.asset_id for entry in _entries_of(payload)) == (1, 2, 3)
    assert [r["asset_id"] for r in payload["channels"]["vector"]] == [1, 2, 3]

    clip_exif_summary = _channel_summary(
        payload,
        match=object(),
        binding=SimpleNamespace(space_id=clip_exif_space),
        top_k=5000,
    )
    qwen_exif_summary = _channel_summary(
        payload,
        match=object(),
        binding=SimpleNamespace(space_id=qwen_exif_space),
        top_k=5000,
    )
    assert clip_exif_summary["vector"]["strong_match_available"] is True
    assert clip_exif_summary["vector"]["strong_match_count"] == 0
    assert qwen_exif_summary["vector"]["strong_match_available"] is True
    assert qwen_exif_summary["vector"]["strong_match_count"] == 2
    assert tuple(entry.asset_id for entry in _entries_of(payload)) == (1, 2, 3)

    clip_boundary_payload = {**payload, "channels": {**payload["channels"], "vector": [
        {"asset_id": 10, "distance": 1.3},
        {"asset_id": 11, "distance": 1.300001},
    ]}}
    clip_boundary = _channel_summary(
        clip_boundary_payload,
        match=object(),
        binding=SimpleNamespace(space_id=clip_exif_space),
        top_k=5000,
    )["vector"]
    assert clip_boundary["strong_match_count"] == 1

    no_vector_hits_payload = {
        **payload,
        "channels": {**payload["channels"], "vector": []},
    }
    empty_clip_summary = _channel_summary(
        no_vector_hits_payload,
        match=object(),
        binding=SimpleNamespace(space_id=clip_exif_space),
        top_k=5000,
    )["vector"]
    assert empty_clip_summary["engaged"] is True
    assert empty_clip_summary["strong_match_available"] is True
    assert empty_clip_summary["strong_match_count"] == 0

    qwen_boundary_payload = {**payload, "channels": {**payload["channels"], "vector": [
        {"asset_id": 20, "distance": 1.5},
        {"asset_id": 21, "distance": 1.500001},
    ]}}
    qwen_boundary = _channel_summary(
        qwen_boundary_payload,
        match=object(),
        binding=SimpleNamespace(space_id=qwen_exif_space),
        top_k=5000,
    )["vector"]
    assert qwen_boundary["strong_match_count"] == 1

    full_top_k_payload = {
        **payload,
        "channels": {**payload["channels"], "vector": [
            {"asset_id": asset_id, "distance": 1.5} for asset_id in range(5000)
        ]},
    }
    full_top_k = _channel_summary(
        full_top_k_payload,
        match=object(),
        binding=SimpleNamespace(space_id=qwen_exif_space),
        top_k=5000,
    )["vector"]
    assert full_top_k["strong_match_count"] == 5000
    assert full_top_k["strong_match_more_possible"] is True


@pytest.fixture(params=[CLIP_MANIFEST, QWEN_MANIFEST], ids=["clip", "qwen"])
def local_model_install(request: Any, tmp_path: Path, monkeypatch: Any) -> tuple[Any, Path, str]:
    """Pinned synthetic files exercise the real installer without model downloads."""
    manifest = read(request.param)
    names = base.required_artifact_names(manifest)
    weight = next(name for name in names if name.endswith((".onnx", ".safetensors")))
    source = tmp_path / "source"
    source.mkdir()
    hashes = {}
    for name in names:
        content = b"w" * (4 * 1024 * 1024 + 17) if name == weight else name.encode("utf-8")
        (source / name).write_bytes(content)
        hashes[name] = (len(content), hashlib.sha256(content).hexdigest())
    if "weights" in manifest:
        for item in manifest["weights"]:
            item["bytes"], item["sha256"] = hashes[item["name"]]
    else:
        for item in manifest["artifacts"]["onnx"].values():
            item["bytes"], item["sha256"] = hashes[item["path"]]
        tokenizer = manifest["tokenizer"]
        tokenizer["vocab_sha256"] = hashes[tokenizer["vocab_file"]][1]
    data_root = tmp_path / "data"
    manifest_dir = data_root / "models" / "manifests"
    manifest_dir.mkdir(parents=True)
    provider = str(base.provider_block(manifest)["provider_id"])
    shipped = tmp_path / "shipped"
    shipped.mkdir()
    write_manifest(shipped, manifest, provider + ".json")
    from photo_search.models.embedding import registry as registry_module
    monkeypatch.setattr(registry_module, "shipped_manifest_dir", lambda: shipped)
    write_manifest(manifest_dir, manifest, provider + ".json")
    args = SimpleNamespace(data_root=data_root, provider=provider, source=source,
                           revision=None, force=False)
    return args, source, weight


def test_prepare_local_repairs_same_size_large_weights_and_skips_intact_files(
    local_model_install: tuple[Any, Path, str], monkeypatch: Any,
) -> None:
    args, source, weight = local_model_install
    first = embedding_cli._prepare_local(args)
    assert first["verification"]["hashes_verified"]
    destination = Path(first["model_dir"]) / weight
    # Corrupt only the final byte, past the former 4 MiB shortcut and chunk boundaries.
    with destination.open("r+b") as stream:
        stream.seek(-1, 2)
        stream.write(b"!")
    assert destination.stat().st_size == (source / weight).stat().st_size
    repaired = embedding_cli._prepare_local(args)
    assert repaired["copied_files"] == [weight]
    assert hashlib.sha256(destination.read_bytes()).digest() == hashlib.sha256(
        (source / weight).read_bytes()
    ).digest()

    def no_copy(*_args: Any, **_kwargs: Any) -> None:
        pytest.fail("intact installed files must not be copied again")

    monkeypatch.setattr(embedding_cli.shutil, "copy2", no_copy)
    assert embedding_cli._prepare_local(args)["copied_files"] == []
    args.source = Path(first["model_dir"])
    assert embedding_cli._prepare_local(args)["copied_files"] == []


def test_prepare_local_rejects_corrupt_source_before_touching_installed_model(
    local_model_install: tuple[Any, Path, str],
) -> None:
    args, source, weight = local_model_install
    installed = embedding_cli._prepare_local(args)
    manifest = Path(installed["manifest"])
    destination = Path(installed["model_dir"]) / weight
    before = (manifest.read_bytes(), embedding_cli._file_sha256(destination))
    with (source / weight).open("r+b") as stream:
        stream.seek(-1, 2)
        stream.write(b"!")
    with pytest.raises(CatalogError) as refused:
        embedding_cli._prepare_local(args)
    assert refused.value.code == EMBEDDING_WEIGHTS_HASH_MISMATCH
    assert (manifest.read_bytes(), embedding_cli._file_sha256(destination)) == before


def test_shipped_manifest_dir_uses_frozen_bundle_root(tmp_path, monkeypatch) -> None:
    import sys

    from photo_search.models.embedding.registry import shipped_manifest_dir

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    expected = tmp_path / "tools" / "prepare_models" / "manifests"
    expected.mkdir(parents=True)

    assert shipped_manifest_dir() == expected


def test_api_queries_import_does_not_eagerly_reenter_person_service() -> None:
    import os
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[2]
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(root / "src")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import photo_search.api.queries; "
            "from photo_search.persons import PersonService; "
            "assert PersonService.__name__ == 'PersonService'",
        ],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_clip_health_revalidates_both_loaded_session_providers(monkeypatch):
    from types import SimpleNamespace

    from photo_search.catalog.errors import CatalogError
    from photo_search.models.embedding import chinese_clip_onnx

    class Session:
        def __init__(self):
            self.providers = ["CUDAExecutionProvider"]
        def get_providers(self):
            return self.providers
    adapter = chinese_clip_onnx.ChineseClipOnnxAdapter.__new__(
        chinese_clip_onnx.ChineseClipOnnxAdapter
    )
    adapter._image_session = Session()
    adapter._text_session = Session()
    adapter._resolution = SimpleNamespace(
        provider="CUDAExecutionProvider", as_dict=lambda: {"device": "cuda"},
    )
    adapter._spec = SimpleNamespace(as_dict=lambda: {})
    adapter._capabilities = None
    adapter._dll_report = None
    adapter._runtime_observed_at = 10
    monkeypatch.setattr(chinese_clip_onnx.time, "time_ns", lambda: 100_000_000)
    health = adapter.health()
    assert health["runtime_observed_at"] == 100
    adapter._text_session.providers = ["CPUExecutionProvider"]
    with pytest.raises(CatalogError) as error:
        adapter.health()
    assert error.value.code == "RUNTIME_RESOLUTION_MISMATCH"
    assert error.value.details["role"] == "text"


def test_qwen_fp32_health_rejects_fp16_parameter(tmp_path: Path) -> None:
    from dataclasses import replace

    adapter = qwen_adapter(tmp_path)
    adapter._spec = replace(adapter._spec, precision="FP32")
    adapter._torch = FakeTorch()
    adapter._resolution = fake_resolution("cuda")
    adapter._model = FakeModel({"wrong": FakeParameter("cuda:0", adapter._torch.float16)})
    adapter._processor = object()
    with pytest.raises(CatalogError) as refused:
        adapter.health()
    assert refused.value.details["parameter"] == "wrong"


def test_interrupted_model_repair_blocks_load_until_retry(local_model_install):
    import os
    import subprocess
    import sys

    from photo_search.models.install_guard import model_read_guard, pending_path

    args, source, _ = local_model_install
    first = embedding_cli._prepare_local(args)
    model_dir = Path(first["model_dir"])
    manifest = Path(first["manifest"])
    names = base.required_artifact_names(base.read_manifest(manifest))
    for name in names[:2]:
        (model_dir / name).write_bytes(b"damaged")
    script = """
import os, sys
from pathlib import Path
from types import SimpleNamespace
from photo_search.models.embedding import cli, registry
registry.shipped_manifest_dir = lambda: Path(sys.argv[4])
root, source, model = map(Path, sys.argv[1:4])
original = os.replace
def crash_after_publish(src, dst):
    original(src, dst)
    if Path(dst).parent == model:
        os._exit(37)
os.replace = crash_after_publish
cli._prepare_local(SimpleNamespace(data_root=root, source=source, provider=sys.argv[5], revision=None, force=False))
"""
    result = subprocess.run([sys.executable, "-c", script, str(args.data_root), str(source),
                             str(model_dir), str(source.parent / "shipped"), args.provider],
                            env=dict(os.environ), capture_output=True, text=True, timeout=30)
    assert result.returncode == 37, result.stderr
    assert pending_path(args.data_root, model_dir).exists()
    with pytest.raises(CatalogError, match="interrupted"):
        with model_read_guard(model_dir, base.read_manifest(manifest)):
            pass
    repaired = embedding_cli._prepare_local(args)
    assert repaired["status"] == "ok"
    assert not pending_path(args.data_root, model_dir).exists()
    with model_read_guard(model_dir, base.read_manifest(manifest)):
        pass
    for name in names:
        assert embedding_cli._same_content(source / name, model_dir / name)


def test_qwen_prepare_rejects_revision_override_before_publication(local_model_install):
    args, _, _ = local_model_install
    entry = embedding_cli.registry_for(args.data_root).get(args.provider)
    if entry.adapter != "qwen3_vl":
        return
    manifest_before = entry.manifest_path.read_bytes()
    args.revision = "incorrect-revision"
    with pytest.raises(CatalogError, match="fixed pin"):
        embedding_cli._prepare_local(args)
    assert not entry.model_dir.exists()
    assert entry.manifest_path.read_bytes() == manifest_before
