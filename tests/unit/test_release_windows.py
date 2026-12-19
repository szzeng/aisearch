from __future__ import annotations

import hashlib
import importlib.util
import json
import zipfile
from pathlib import Path

import pytest
from p2_dataset_fixtures import build_package

_MODULE_PATH = Path(__file__).resolve().parents[2] / "tools" / "packaging" / "release_windows.py"
_SPEC = importlib.util.spec_from_file_location("release_windows", _MODULE_PATH)
assert _SPEC and _SPEC.loader
release = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(release)


def make_bundle(root: Path) -> Path:
    bundle = root / "PhotoSearch"
    for name in (
        "PhotoSearch.exe",
        "Start-PhotoSearch.cmd",
        "Download-Qwen.cmd",
        "Setup-AI-Models.cmd",
        "Select-PhotoSearchDataRoot.ps1",
        "Set-PhotoSearch-Data.cmd",
        "README-PORTABLE.txt",
        "NEW-PC-QUICK-START.txt",
    ):
        path = bundle / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    for directory in (
        "_internal/tools/prepare_models/manifests",
        "_internal/photo_search/catalog/migrations",
        "_internal/photo_search/web",
    ):
        (bundle / directory).mkdir(parents=True, exist_ok=True)
    manifest_dir = bundle / "_internal/tools/prepare_models/manifests"
    (manifest_dir / "qwen3-vl-embedding-2b-exif-v2.json").write_text("{}", encoding="utf-8")
    (manifest_dir / "qwen3-vl-embedding-2b-1024d-exif-v2.json").write_text("{}", encoding="utf-8")
    ocr_files = {
        "classification": ("ch_ppocr_mobile_v2.0_cls_infer.onnx", b"cls-ocr"),
        "config": ("config.yaml", b"ocr-config"),
        "detection": ("ch_PP-OCRv4_det_infer.onnx", b"det-ocr"),
        "recognition": ("ch_PP-OCRv4_rec_infer.onnx", b"rec-ocr"),
    }
    artifacts = {}
    for role, (filename, payload) in ocr_files.items():
        relative = (
            "_internal/rapidocr_onnxruntime/config.yaml"
            if role == "config"
            else f"_internal/rapidocr_onnxruntime/models/{filename}"
        )
        resource = bundle / relative
        resource.parent.mkdir(parents=True, exist_ok=True)
        resource.write_bytes(payload)
        artifacts[role] = {
            "path": f"ocr/ppocr-v4-mobile/{filename}",
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
    manifest_text = json.dumps({"ocr": {"artifacts": artifacts}})
    (manifest_dir / "face-ocr.json").write_text(manifest_text, encoding="utf-8")
    trusted_manifest = root / "trusted-face-ocr.json"
    trusted_manifest.write_text(manifest_text, encoding="utf-8")
    release.SOURCE_OCR_MANIFEST = trusted_manifest
    (bundle / "_internal/photo_search/web/app.js").write_text("fixture", encoding="utf-8")
    place_root = bundle / "_internal/place-datasets"
    place_id = "geonames-asia-cities500-v1-cn-c3c03b41ffe4cbe3"
    package = place_root / place_id
    manifest = build_package(package, dataset_id=place_id, previous_dataset_id="geonames-asia-cities500-v1")
    pin = {
        "dataset_id": place_id,
        "content_sha256": manifest["content_sha256"],
        "manifest_sha256": hashlib.sha256((package / "manifest.json").read_bytes()).hexdigest(),
        "file_count": len(manifest["files"]),
        "uncompressed_bytes": sum(int(item["byte_size"]) for item in manifest["files"]),
        "license_review": "SYNTHETIC TEST FIXTURE",
        "release_pin_status": "TEST ONLY",
    }
    (place_root / "release-resource.json").write_text(json.dumps(pin), encoding="utf-8")
    trusted_pin = root / "trusted-place-dataset.json"
    trusted_pin.write_text(json.dumps(pin), encoding="utf-8")
    release.PLACE_DATASET_RELEASE_MANIFEST = trusted_pin
    ffmpeg_files = {}
    for name in (
        "ffmpeg.exe",
        "ffprobe.exe",
        "avcodec-63.dll",
        "avdevice-63.dll",
        "avfilter-12.dll",
        "avformat-63.dll",
        "avutil-61.dll",
        "swresample-7.dll",
        "swscale-10.dll",
    ):
        payload = f"pinned {name}".encode()
        target = bundle / "_internal/ffmpeg" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        ffmpeg_files[name] = hashlib.sha256(payload).hexdigest()
    trusted_ffmpeg = root / "trusted-ffmpeg.json"
    trusted_ffmpeg.write_text(json.dumps({"files": ffmpeg_files}), encoding="utf-8")
    release.FFMPEG_RUNTIME_MANIFEST = trusted_ffmpeg
    return bundle


def test_version_sources_must_match(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('version = "1.2.3"\n', encoding="utf-8")
    api = tmp_path / "src/photo_search/api/routes.py"
    api.parent.mkdir(parents=True)
    api.write_text('APP_VERSION = "1.2.3"\n', encoding="utf-8")
    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname = "photo-search"\nversion = "1.2.3"\n', encoding="utf-8"
    )
    assert release.release_metadata(tmp_path) == {"version": "1.2.3"}
    api.write_text('APP_VERSION = "1.2.4"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="version mismatch"):
        release.release_metadata(tmp_path)


def test_repository_place_dataset_pin_matches_the_verified_composite_candidate() -> None:
    from photo_search.places.bundled_dataset import validate_release_pin

    pin = json.loads(release.PLACE_DATASET_RELEASE_MANIFEST.read_text(encoding="utf-8"))
    assert validate_release_pin(pin) is pin
    assert pin["dataset_id"] == "geonames-asia-cities500-v1-cn-c3c03b41ffe4cbe3"
    assert pin["content_sha256"] == "4a5ed1d4a45ca95be15bce38415f0db95266b665a096c06eef9191b37c2b78c4"
    assert pin["manifest_sha256"] == "bb0781448e27d7a24c0cbe197c7f06165f2e761c355df9b10625bb29aba79d7a"


def test_bundle_required_paths_and_missing_executable(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    release.validate_bundle(bundle)
    (bundle / "PhotoSearch.exe").unlink()
    with pytest.raises(ValueError, match="PhotoSearch.exe"):
        release.validate_bundle(bundle)
    (bundle / "PhotoSearch.exe").write_bytes(b"fixture")
    (bundle / "_internal/tools/prepare_models/manifests/qwen3-vl-embedding-2b-1024d-exif-v2.json").unlink()
    with pytest.raises(ValueError, match="1024d-exif-v2.json"):
        release.validate_bundle(bundle)


def test_bundle_requires_ai_setup_launcher(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    (bundle / "Setup-AI-Models.cmd").unlink()
    with pytest.raises(ValueError, match="Setup-AI-Models.cmd"):
        release.validate_bundle(bundle)


def test_bundle_rejects_missing_or_modified_ffmpeg_runtime(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    (bundle / "_internal/ffmpeg/ffprobe.exe").unlink()
    with pytest.raises(ValueError, match="ffprobe.exe"):
        release.validate_bundle(bundle)


def test_ffmpeg_version_smoke_runs_both_frozen_executables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bundle = make_bundle(tmp_path)
    commands: list[list[str]] = []

    class Result:
        def __init__(self, executable: str) -> None:
            self.returncode = 0
            self.stdout = f"{executable.removesuffix('.exe')} version pinned\n"
            self.stderr = ""

    def fake_run(command: list[str], **kwargs: object) -> Result:
        commands.append(command)
        return Result(Path(command[0]).name)

    import subprocess

    monkeypatch.setattr(subprocess, "run", fake_run)
    details = release.validate_ffmpeg_bundle(bundle, run_versions=True)
    assert details["version_smoke"] == "PASS"
    assert [Path(command[0]).name for command in commands] == ["ffmpeg.exe", "ffprobe.exe"]
    assert all(command[1:] == ["-version"] for command in commands)
    (bundle / "_internal/ffmpeg/ffprobe.exe").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        release.validate_bundle(bundle)


def test_bundle_inventory_reports_sizes_categories_and_largest_files(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    (bundle / "large.dll").write_bytes(b"x" * 100000)
    (bundle / "small.txt").write_bytes(b"y" * 5)
    details = release.create_zip(bundle, tmp_path / "inventory.zip")
    inventory = details["bundle_inventory"]
    assert inventory["file_count"] == details["entries"]
    assert inventory["onedir_bytes"] == sum(path.stat().st_size for path, _ in release.archive_entries(bundle))
    assert inventory["zip_bytes"] == details["zip_bytes"]
    assert inventory["largest_files"][0]["path"] == "large.dll"
    assert sum(item["bytes"] for item in inventory["categories"]) == inventory["onedir_bytes"]


def test_build_cache_reuse_clean_and_unknown_identity_isolation(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "uv.lock").write_text("lock-a", encoding="utf-8")
    script = root / "tools/packaging/build_onedir.py"
    script.parent.mkdir(parents=True)
    script.write_text("build-a", encoding="utf-8")
    (root / "tools/packaging/release_windows.py").write_text("helper-a", encoding="utf-8")
    (root / "tools/packaging/ffmpeg-runtime.json").write_text("ffmpeg-a", encoding="utf-8")
    (root / "tools/places/bundled-dataset-release.json").parent.mkdir(parents=True)
    (root / "tools/places/bundled-dataset-release.json").write_text("places-a", encoding="utf-8")
    (root / "pyproject.toml").write_text("config-a", encoding="utf-8")
    cache_root = root / "build/release-cache"
    first = release.prepare_build_cache(root, cache_root)
    second = release.prepare_build_cache(root, cache_root)
    assert first["path"] == second["path"]
    assert first["cache_reused"] is False
    assert second["cache_reused"] is True
    marker = Path(first["path"]) / "cache-identity.json"
    marker.write_text("{}", encoding="utf-8")
    isolated = release.prepare_build_cache(root, cache_root)
    assert isolated["path"] != first["path"]
    assert Path(first["path"]).exists()
    clean = release.prepare_build_cache(root, cache_root, clean=True)
    assert clean["path"] != isolated["path"]
    assert clean["clean_build"] is True


def test_archive_is_zip64_readable_and_refuses_overwrite(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    part = tmp_path / "release.zip.part"
    details = release.create_zip(bundle, part)
    assert details["entries"] > 15
    assert len(details["sha256"]) == 64
    assert details["place_dataset"]["dataset_id"] == "geonames-asia-cities500-v1-cn-c3c03b41ffe4cbe3"
    assert details["place_dataset"]["zip_increment_bytes"] > 0
    with zipfile.ZipFile(part) as archive:
        assert archive.testzip() is None
        assert all(name.startswith("PhotoSearch/") for name in archive.namelist())
    with pytest.raises(FileExistsError):
        release.create_zip(bundle, part)


def test_bundle_rejects_a_changed_pinned_place_dataset(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    package_file = next((bundle / "_internal/place-datasets").glob("*/places.jsonl"))
    package_file.write_text("not the pinned source content", encoding="utf-8")
    with pytest.raises(ValueError, match="place dataset"):
        release.validate_bundle(bundle)


def test_bundle_rejects_manifest_metadata_change_without_data_file_change(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    manifest_path = next((bundle / "_internal/place-datasets").glob("*/manifest.json"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["source"]["attribution"] = "changed attribution"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="release resource pin"):
        release.validate_bundle(bundle)


def test_zip_rejects_place_content_changed_after_archive_creation(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    part = tmp_path / "release.zip.part"
    release.create_zip(bundle, part)
    changed = tmp_path / "changed.zip"
    with zipfile.ZipFile(part) as source, zipfile.ZipFile(changed, "w", zipfile.ZIP_DEFLATED) as target:
        place_member = next(name for name in source.namelist() if name.endswith("/places.jsonl"))
        for name in source.namelist():
            payload = source.read(name)
            if name == place_member:
                payload += b"tampered\n"
            target.writestr(name, payload)
    with pytest.raises(ValueError, match="SHA-256"):
        release.verify_zip(changed)


@pytest.mark.parametrize(
    "relative",
    [
        "source/china.osm.pbf",
        "source/allCountries.txt",
        "source/allCountries.zip",
        "source/alternateNamesV2.txt",
        ".tmp/build-piece.json",
        "build/temp-output.txt",
    ],
)
def test_release_archive_rejects_raw_source_and_temporary_files(tmp_path: Path, relative: str) -> None:
    bundle = make_bundle(tmp_path)
    extra = bundle / Path(relative)
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_bytes(b"forbidden release input")
    with pytest.raises(ValueError, match="raw place source or temporary"):
        release.archive_entries(bundle)


def test_final_zip_verification_rejects_raw_osm_source_added_after_archive(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    part = tmp_path / "release.zip.part"
    release.create_zip(bundle, part)
    changed = tmp_path / "with-pbf.zip"
    with zipfile.ZipFile(part) as source, zipfile.ZipFile(changed, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            target.writestr(name, source.read(name))
        target.writestr("PhotoSearch/source/china.osm.pbf", b"raw input")
    with pytest.raises(ValueError, match="raw place source or temporary"):
        release.verify_zip(changed)


def test_archive_refuses_private_files_and_unsafe_names(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    (bundle / "models" / "secret.safetensors").parent.mkdir(parents=True)
    (bundle / "models" / "secret.safetensors").write_bytes(b"private")
    with pytest.raises(ValueError, match="private configuration"):
        release.archive_entries(bundle)
    for name in ("/PhotoSearch/file", "C:/PhotoSearch/file", "PhotoSearch/../escape", "PhotoSearch\\file"):
        with pytest.raises(ValueError, match="path"):
            release._validate_zip_name(name)


def test_archive_allows_dependency_package_named_models(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    stub = bundle / "_internal/tokenizers/models/__init__.pyi"
    stub.parent.mkdir(parents=True)
    stub.write_text("class Model: ...\n", encoding="utf-8")
    entries = release.archive_entries(bundle)
    assert any(name.endswith("_internal/tokenizers/models/__init__.pyi") for _, name in entries)
    weight = stub.parent / "weights.safetensors"
    weight.write_bytes(b"private model weight")
    with pytest.raises(ValueError, match="private configuration"):
        release.archive_entries(bundle)


def test_archive_allows_only_manifest_pinned_ocr_resources(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    entries = release.archive_entries(bundle)
    assert sum(name.endswith(".onnx") for _, name in entries) == 3
    unexpected = bundle / "_internal/other/model.onnx"
    unexpected.parent.mkdir(parents=True)
    unexpected.write_bytes(b"unapproved weight")
    with pytest.raises(ValueError, match="private configuration"):
        release.archive_entries(bundle)


def test_archive_rejects_modified_pinned_ocr_resource(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    resource = bundle / "_internal/rapidocr_onnxruntime/models/ch_PP-OCRv4_det_infer.onnx"
    resource.write_bytes(b"tamper!")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        release.archive_entries(bundle)


def test_archive_rejects_bundle_manifest_and_ocr_weight_changed_together(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    resource = bundle / "_internal/rapidocr_onnxruntime/models/ch_PP-OCRv4_det_infer.onnx"
    replacement = b"another"
    resource.write_bytes(replacement)
    manifest_path = bundle / "_internal/tools/prepare_models/manifests/face-ocr.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["ocr"]["artifacts"]["detection"].update(
        bytes=len(replacement), sha256=hashlib.sha256(replacement).hexdigest()
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid pinned OCR metadata"):
        release.archive_entries(bundle)


def test_build_sanitizes_local_model_root_from_bundle_manifest(tmp_path: Path) -> None:
    build_path = Path(__file__).resolve().parents[2] / "tools" / "packaging" / "build_onedir.py"
    build_spec = importlib.util.spec_from_file_location("build_onedir_test", build_path)
    assert build_spec and build_spec.loader
    build = importlib.util.module_from_spec(build_spec)
    build_spec.loader.exec_module(build)
    bundle = tmp_path / "PhotoSearch"
    manifest = bundle / "_internal/tools/prepare_models/manifests/face-ocr.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        json.dumps({"resolved_model_root": "C:/private/PhotoSearchData/models", "ocr": {"artifacts": {}}}),
        encoding="utf-8",
    )
    validation_manifest = manifest.parent / "face-ocr-validation.json"
    validation_manifest.write_text(
        json.dumps({"resolved_model_root": "C:/private/PhotoSearchData/models"}), encoding="utf-8"
    )
    build.sanitize_bundled_manifests(bundle)
    assert "resolved_model_root" not in json.loads(manifest.read_text(encoding="utf-8"))
    assert not manifest.with_suffix(".json.tmp").exists()
    assert not validation_manifest.exists()


def test_bundle_validation_rejects_validation_only_manifests(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    validation_manifest = bundle / "_internal/tools/prepare_models/manifests/face-ocr-validation.json"
    validation_manifest.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="validation-only manifests"):
        release.validate_bundle(bundle)


def test_archive_refuses_local_model_root_in_bundle_manifest(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    manifest_path = bundle / "_internal/tools/prepare_models/manifests/face-ocr.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["resolved_model_root"] = "C:/private/PhotoSearchData/models"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="private local model-root path"):
        release.archive_entries(bundle)


def test_preflight_guards_for_space_outputs_and_build_exit(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="insufficient disk space"):
        release.require_free_space(10, 11)
    release.require_free_space(11, 11)
    existing = tmp_path / "existing.zip"
    existing.write_bytes(b"prior release")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        release.require_new_outputs([existing, tmp_path / "new.zip"])
    release.require_new_outputs([tmp_path / "new.zip"])
    with pytest.raises(RuntimeError, match="build failed"):
        release.require_success_exit(1, "build")


def test_zip_integrity_check_rejects_corrupted_payload(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    part = tmp_path / "release.zip.part"
    release.create_zip(bundle, part)
    damaged = bytearray(part.read_bytes())
    damaged[50] ^= 0xFF
    part.write_bytes(damaged)
    with pytest.raises((ValueError, zipfile.BadZipFile, RuntimeError)):
        release.verify_zip(part)


def test_zip_integrity_check_rejects_duplicate_members(tmp_path: Path) -> None:
    duplicate = tmp_path / "duplicate.zip"
    with pytest.warns(UserWarning, match="Duplicate name"):
        with zipfile.ZipFile(duplicate, "w") as archive:
            archive.writestr("PhotoSearch/entry.txt", b"first")
            archive.writestr("PhotoSearch/entry.txt", b"second")
    with pytest.raises(ValueError, match="duplicate entries"):
        release.verify_zip(duplicate)


def test_gpu_summary_requires_cuda_and_normalized_synthetic_vectors(tmp_path: Path) -> None:
    report_path = tmp_path / "gpu.json"
    report = {
        "status": "ok",
        "device": {
            "device": "cuda",
            "provider": "PyTorchCUDA",
            "policy": "gpu_required",
            "cpu_fallback_disabled": True,
        },
        "runtime": {"cuda_available": True, "runtime_backend": "pytorch"},
        "query_l2_norm": 1.0,
        "images": [{"id": name, "l2_norm": 1.0} for name in ("red", "green", "blue")],
        "top_k": [{"id": name, "cosine": 0.25} for name in ("red", "green", "blue")],
    }
    report_path.write_text(json.dumps(report), encoding="utf-8")
    summary = release.summarize_gpu_smoke(report_path)
    assert summary["status"] == "GPU_VERIFIED"
    assert summary["dimension"] == 512
    report["device"]["provider"] = "PyTorchCPU"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="CUDA/normalization"):
        release.summarize_gpu_smoke(report_path)


def test_portable_launchers_share_selected_root() -> None:
    packaging = Path(__file__).resolve().parents[2] / "tools" / "packaging"
    start = (packaging / "Start-PhotoSearch.cmd").read_text(encoding="utf-8")
    download = (packaging / "Download-Qwen.cmd").read_text(encoding="utf-8")
    setup = (packaging / "Setup-AI-Models.cmd").read_text(encoding="utf-8")
    selector = (packaging / "Select-PhotoSearchDataRoot.ps1").read_text(encoding="utf-8-sig")
    assert "Select-PhotoSearchDataRoot.ps1" in start
    assert "-Mode Start" in start
    assert "Select-PhotoSearchDataRoot.ps1" in download
    assert "-Mode Download" in download
    assert "Select-PhotoSearchDataRoot.ps1" in setup
    assert "-Mode Setup" in setup
    assert "Setup" in selector
    assert "portable-operation.lock" in selector
    assert "portable-data-root.txt" in selector
    assert "'--data-root', $selected" in selector
    assert "Move-Item -LiteralPath $temporary -Destination $script:ConfigPath -Force | Out-Null" in selector
    assert "Read-Host" in selector


def test_release_script_publishes_without_overwriting() -> None:
    packaging = Path(__file__).resolve().parents[2] / "tools" / "packaging"
    script = (packaging / "release_windows.ps1").read_text(encoding="utf-8")
    assert "[IO.File]::Move($shaPart, $shaOutput)" in script
    assert "[IO.File]::Move($reportPart, $reportOutput)" in script
    assert "[IO.File]::Move($zipPart, $zipOutput)" in script
    assert "-NoClobber" not in script
    assert "finally {" in script
    assert "$stageCreatedByThisRun" in script
    assert "build\\release-cache" in script
    assert "[IO.FileShare]::None" in script
    assert "$CleanBuild" in script
    assert "bundle_validation_seconds" in script
    assert "archive_seconds" in script
    assert "[Parameter(Mandatory = $true)][string]$PlaceDatasetDir" not in script
    assert "resources\\place-datasets\\$datasetId" in script


def test_smoke_failure_report_is_bounded_and_does_not_block_retry(tmp_path: Path) -> None:
    stage = tmp_path / "stage"
    stage.mkdir()
    releases = tmp_path / "releases"
    releases.mkdir()
    source = stage / "packaged-smoke.json"
    source.write_text(json.dumps({"problems": ["packaged persons list"], "checks": {
        "persons_list_status": 404, "private_path": "C:/private/photos", "csrf_token": "secret"
    }}), encoding="utf-8")
    report = release.save_smoke_failure(source, releases, "0.8.0", "a" * 40, 1)
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["problems"] == ["packaged persons list"]
    assert payload["checks"]["persons_list_status"] == 404
    assert "private" not in report.read_text(encoding="utf-8")
    assert "secret" not in report.read_text(encoding="utf-8")
    source.unlink()
    stage.rmdir()
    assert report.is_file()
    release.require_new_outputs([releases / "PhotoSearch-v0.8.0-win-x64.zip"])


def test_smoke_failure_preserves_early_exit_without_report(tmp_path: Path) -> None:
    report = release.save_smoke_failure(tmp_path / "missing", tmp_path, "0.8.0", "b" * 40, 7)
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["exit_code"] == 7
    assert payload["problems"]
    assert payload["exception"] == "No safe exception summary available"


def test_smoke_failure_keeps_safe_exception_without_message(tmp_path: Path) -> None:
    source = tmp_path / "source.json"
    source.write_text(json.dumps({"problems": ["smoke exited early"],
        "exception": "RuntimeError at packaged_api_smoke.py:42 (run_smoke)"}), encoding="utf-8")
    result = release.save_smoke_failure(source, tmp_path, "0.8.0", "c" * 40, 1)
    assert json.loads(result.read_text(encoding="utf-8"))["exception"].startswith("RuntimeError at")


def test_smoke_no_longer_uses_deleted_person_history_contract() -> None:
    source = (_MODULE_PATH.parents[1] / "diagnostics" / "packaged_api_smoke.py").read_text(encoding="utf-8")
    assert "/api/v1/person-operations" not in source
    assert "person_operations_without_session" not in source
    assert "packaged_person_schema" in source
    assert '"/api/v1/source-statistics"' in source
    assert '"source statistics persistence"' in source


@pytest.mark.parametrize("scenario", ["assertion", "early", "save_error", "success"])
def test_release_smoke_failure_branch_in_powershell(tmp_path: Path, scenario: str) -> None:
    import os
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[2]
    script = (root / "tools/packaging/release_windows.ps1").read_text(encoding="utf-8")
    branch = script[script.index("    $smokeWork ="):script.index("    $gpuSummary =")]
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "large-temporary-fixture").write_bytes(b"temporary")
    releases = tmp_path / "releases"
    releases.mkdir()
    if scenario == "save_error":
        (releases / "diagnostics").write_text("block directory", encoding="utf-8")
    fake = tmp_path / "fake_smoke.py"
    fake.write_text("""import json, os, pathlib, sys
scenario = os.environ['TEST_SMOKE_SCENARIO']
if scenario == 'early':
    print('synthetic exception', file=sys.stderr)
    sys.exit(7)
output = pathlib.Path(sys.argv[sys.argv.index('--output') + 1])
if scenario == 'success':
    result = {'status': 'ok', 'checks': {'in_place_frozen_run': True}, 'problems': []}
else:
    result = {'status': 'failed', 'checks': {'persons_list_status': 404}, 'problems': ['packaged persons list']}
output.write_text(json.dumps(result), encoding='utf-8')
sys.exit(0 if scenario == 'success' else 3)
""", encoding="utf-8")
    def quoted(value: Path) -> str:
        return "'" + str(value).replace("'", "''") + "'"
    harness = tmp_path / "harness.ps1"
    harness.write_text("\n".join([
        "$ErrorActionPreference = 'Stop'",
        f"$stage = {quoted(stage)}", f"$releases = {quoted(releases)}",
        f"$pythonExe = {quoted(Path(sys.executable))}", f"$smokeScript = {quoted(fake)}",
        f"$helper = {quoted(root / 'tools/packaging/release_windows.py')}",
        "$bundle = $stage", "$version = '0.8.0'", "$sha = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'",
        "$result = 0", "try {", branch,
        "} catch { Write-Host ('CAUGHT: ' + $_.Exception.Message); $result = 1 } finally {",
        "Remove-Item -LiteralPath $stage -Recurse -Force", "}", "exit $result",
    ]), encoding="utf-8")
    env = os.environ.copy()
    env["TEST_SMOKE_SCENARIO"] = scenario
    result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
                            capture_output=True, text=True, errors="replace", env=env)
    output = result.stdout + result.stderr
    assert result.returncode == (0 if scenario == "success" else 1), output
    assert not stage.exists()
    assert not list(releases.glob("PhotoSearch-v*"))
    if scenario == "success":
        assert not (releases / "diagnostics").exists()
    elif scenario == "save_error":
        assert "exit code 3" in output
        assert "Could not save smoke failure diagnostics" in output
    else:
        reports = list((releases / "diagnostics").glob("release-failed-*.json"))
        assert len(reports) == 1, output
        data = json.loads(reports[0].read_text(encoding="utf-8"))
        assert data["exit_code"] == (7 if scenario == "early" else 3)
        assert f"exit code {data['exit_code']}" in output
        if scenario == "assertion":
            assert "packaged persons list" in output
            assert data["checks"]["persons_list_status"] == 404
    release.require_new_outputs([releases / "PhotoSearch-v0.8.0-win-x64.zip"])
