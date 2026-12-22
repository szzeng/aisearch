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
