from photo_search.config import SHARED_MODEL_DATA_ROOT_ENV
from photo_search.face import weights as face_weights
from photo_search.models.embedding.registry import registry_for
from photo_search.ocr import weights as ocr_weights


def test_libraries_share_the_original_model_directory(tmp_path, monkeypatch):
    global_root = tmp_path / "global"
    library = tmp_path / "library"
    monkeypatch.setenv(SHARED_MODEL_DATA_ROOT_ENV, str(global_root))
    assert face_weights.model_root(library) == global_root / "models"
    assert ocr_weights.model_root(library) == global_root / "models"
    registry = registry_for(library)
    assert registry.providers()
    assert all(entry.model_dir.is_relative_to(global_root / "models") for entry in registry.providers())
    assert not library.exists()


def test_custom_control_root_is_discovered_by_fresh_cli(tmp_path, monkeypatch):
    import json
    import os
    import subprocess
    import sys

    from photo_search import workspaces
    from photo_search.catalog.db import Catalog
    from photo_search.config import DATA_ROOT_ENV, SHARED_MODEL_DATA_ROOT_ENV, vectors_dir
    from photo_search.workspaces import WorkspaceRegistry

    control, default = tmp_path / "custom-control", tmp_path / "default"
    libraries = [tmp_path / "one", tmp_path / "two"]
    monkeypatch.delenv(SHARED_MODEL_DATA_ROOT_ENV, raising=False)
    monkeypatch.setenv(DATA_ROOT_ENV, str(default))
    monkeypatch.setattr(workspaces, "_application_root", lambda: tmp_path / "install")
    registry = WorkspaceRegistry(control)
    for root in libraries:
        with Catalog.open(data_root=root):
            pass
        registry.register_existing(root, root.name)
    for root in libraries:
        result = subprocess.run([sys.executable, "-m", "photo_search", "models", "status",
                                 "--data-root", str(root), "--json"], env=dict(os.environ),
                                capture_output=True, text=True, encoding="utf-8", timeout=30)
        assert result.returncode == 0, result.stderr
        status = json.loads(result.stdout)
        assert status["data_root"] == str(root)
        assert status["model_data_root"] == str(control)
    assert vectors_dir(libraries[0]) != vectors_dir(libraries[1])


def test_actual_installer_rejects_another_process_and_can_retry(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys

    from photo_search.models.install_guard import install_guard

    root = tmp_path / "shared"
    monkeypatch.setenv(SHARED_MODEL_DATA_ROOT_ENV, str(root))
    script = "from photo_search.models.first_run import prepare_ocr\nfrom photo_search.catalog.errors import CatalogError\ntry:\n prepare_ocr()\nexcept CatalogError as e:\n print(e.code); raise SystemExit(7)"
    with install_guard(tmp_path / "library-one"):
        result = subprocess.run([sys.executable, "-c", script], env=dict(os.environ),
                                capture_output=True, text=True, timeout=20)
        assert result.returncode == 7
        assert "MODEL_INSTALL_BUSY" in result.stdout
    with install_guard(tmp_path / "library-two"):
        pass


def test_pending_repair_is_limited_to_the_affected_model(tmp_path, monkeypatch):
    import json

    import pytest

    from photo_search.catalog.errors import CatalogError
    from photo_search.models.embedding.base import read_manifest
    from photo_search.models.embedding.registry import shipped_manifest_dir
    from photo_search.models.install_guard import model_read_guard, pending_path

    root = tmp_path / "shared"
    monkeypatch.setenv(SHARED_MODEL_DATA_ROOT_ENV, str(root))
    manifest = read_manifest(shipped_manifest_dir() / "qwen3-vl-embedding-2b-exif-v2.json")
    qwen = root / "models" / "qwen3_vl_embedding"
    clip = root / "models" / "chinese_clip" / "vit-b-16"
    marker = pending_path(root, clip)
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps({"model_dir": str(clip)}), encoding="utf-8")
    with model_read_guard(qwen, manifest):
        pass
    with pytest.raises(CatalogError, match="interrupted"):
        with model_read_guard(clip, manifest):
            pass


def test_windows_unsafe_model_paths_are_rejected(tmp_path):
    import pytest

    from photo_search.catalog.errors import CatalogError
    from photo_search.models.install_guard import validate_model_target

    for unsafe in ("face.", "ocr ", "CON", "model:stream"):
        with pytest.raises(CatalogError):
            validate_model_target(tmp_path, tmp_path / "models" / unsafe, ("weights.bin",))
    for unsafe in ("data.", "data ", "CON", "model:stream", "../escape"):
        with pytest.raises(CatalogError):
            validate_model_target(tmp_path, tmp_path / "models" / "other", (unsafe,))


def test_existing_workspace_can_activate_while_model_install_is_active(tmp_path, monkeypatch):
    from photo_search import workspaces
    from photo_search.catalog.db import Catalog
    from photo_search.models.install_guard import install_guard
    from photo_search.workspaces import WorkspaceRegistry

    monkeypatch.delenv(SHARED_MODEL_DATA_ROOT_ENV, raising=False)
    monkeypatch.setattr(workspaces, "_application_root", lambda: tmp_path / "install")
    library = tmp_path / "library"
    with Catalog.open(data_root=library):
        pass
    registry = WorkspaceRegistry(tmp_path / "control")
    record = registry.register_existing(library, "first")
    with install_guard(library):
        with registry.activate(record.workspace_id) as activation:
            assert activation.record.workspace_id == record.workspace_id


def test_legacy_semantic_model_remains_readable_if_shared_missing(tmp_path, monkeypatch):
    from photo_search.models.embedding.base import read_manifest, required_artifact_names
    from photo_search.models.embedding.registry import shipped_manifest_dir

    shared, library = tmp_path / "shared", tmp_path / "library"
    monkeypatch.setenv(SHARED_MODEL_DATA_ROOT_ENV, str(shared))
    manifest = read_manifest(shipped_manifest_dir() / "qwen3-vl-embedding-2b-exif-v2.json")
    legacy = library / "models" / "qwen3_vl_embedding"
    legacy.mkdir(parents=True)
    for name in required_artifact_names(manifest):
        (legacy / name).write_bytes(b"fixture")
    entry = registry_for(library).get("qwen3-vl-embedding-2b-exif-v2")
    assert entry.model_dir == legacy
    assert entry.source == "legacy_data_root"
    assert not shared.exists()


def test_legacy_processor_selected_by_exact_identity_when_shared_differs(tmp_path, monkeypatch):
    import json

    from photo_search.models.embedding.base import (
        analyze_manifest,
        read_manifest,
        required_artifact_names,
    )
    from photo_search.models.embedding.registry import shipped_manifest_dir

    shared, library = tmp_path / "shared", tmp_path / "library"
    monkeypatch.setenv(SHARED_MODEL_DATA_ROOT_ENV, str(shared))
    shipped = read_manifest(shipped_manifest_dir() / "chinese-clip-vit-b-16.json")
    shared_manifest = json.loads(json.dumps(shipped))
    legacy_manifest = json.loads(json.dumps(shipped))
    legacy_manifest["model"]["resolved_revision"] = "legacy-revision"
    provider = "chinese-clip-vit-b-16"
    for root, document in ((shared, shared_manifest), (library, legacy_manifest)):
        manifests = root / "models" / "manifests"
        manifests.mkdir(parents=True)
        (manifests / f"{provider}.json").write_text(json.dumps(document), encoding="utf-8")
        directory = root / "models" / "chinese_clip" / "vit-b-16"
        directory.mkdir(parents=True)
        for name in required_artifact_names(document):
            (directory / name).write_bytes(b"fixture")
    registry = registry_for(library)
    _, identity = analyze_manifest(legacy_manifest)
    assert registry.find(provider).model_dir.is_relative_to(shared)
    exact = registry.for_processor(identity.processor_id)
    assert exact.model_dir.is_relative_to(library)
    assert exact.source == "legacy_data_root"
    assert registry.for_space(identity.space_id).identity.space_id == identity.space_id


def test_served_model_status_does_not_mix_generation_identity(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from photo_search.api.routes import active_embedding_model
    from photo_search.models.embedding import cli, registry

    entry = SimpleNamespace(display_name="legacy", adapter="clip", installed=True, reason="READY",
                            identity=SimpleNamespace(space_id="p:space", dimension=512))
    monkeypatch.setattr(registry, "registry_for", lambda _root: SimpleNamespace(
        for_processor=lambda processor: entry, for_space=lambda _space: entry))
    monkeypatch.setattr(cli, "read_active_profile", lambda _root: {
        "processor_id": "p@legacy", "generation_id": "old"})
    context = SimpleNamespace(settings=SimpleNamespace(data_root=tmp_path))
    profile = {"active_image_generation_id": "old", "active_generations": [
        {"generation_id": "old", "space_id": "p:space"}]}
    assert active_embedding_model(context, profile)["display_name"] == "legacy"
    monkeypatch.setattr(cli, "read_active_profile", lambda _root: {
        "processor_id": "p@new", "generation_id": "new"})
    result = active_embedding_model(context, profile)
    assert result["installed"] is False
    assert result["reason"] == "PROVIDER_UNKNOWN"
