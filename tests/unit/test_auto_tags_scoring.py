from contextlib import contextmanager
from types import SimpleNamespace

import numpy as np
import pytest

from photo_search.tags.scoring import QwenTextEncoder, Space, score


def test_scores_match_exhaustive_across_groups():
    rng = np.random.default_rng(13)
    images = {i: rng.normal(size=8).tolist() for i in range(3)}
    tags = {1: [rng.normal(size=8).tolist() for _ in range(35)], 2: [rng.normal(size=8).tolist()]}
    actual = score(images, tags)
    for i, image in images.items():
        for tag, rows in tags.items():
            expected = max(
                np.dot(image, row) / np.linalg.norm(image) / np.linalg.norm(row) for row in rows
            )
            assert actual[i][tag] == pytest.approx(expected)


@pytest.mark.parametrize(
    "images,tags",
    [
        ({1: [0, 0]}, {1: [[1, 0]]}),
        ({1: [float("nan"), 0]}, {1: [[1, 0]]}),
        ({1: [1, 0]}, {1: [[1]]}),
        ({1: [1, 0]}, {1: []}),
    ],
)
def test_rejects_invalid_vectors(images, tags):
    with pytest.raises(ValueError):
        score(images, tags)


def test_encoder_identity_prompts_release_and_foreground(monkeypatch, tmp_path):
    from photo_search.models.embedding import factory, registry
    from photo_search.runtime import background_slot

    space = Space("g", "s", "p", 2)
    entry = SimpleNamespace(
        adapter="qwen3_vl",
        identity=SimpleNamespace(space_id="s", dimension=2),
        installed=True,
        model_dir=tmp_path,
        manifest_path=tmp_path / "manifest",
    )
    monkeypatch.setattr(
        registry, "registry_for", lambda _: SimpleNamespace(for_processor=lambda p: entry)
    )

    @contextmanager
    def slot(*, timeout):
        assert timeout == 0
        yield

    monkeypatch.setattr(background_slot, "background_model_slot", slot)
    calls = []

    class Adapter:
        def load(self):
            calls.append("load")

        def close(self):
            calls.append("close")

        def encode_text(self, text):
            calls.append(text)
            return [3, 4]

    monkeypatch.setattr(factory, "build_adapter", lambda *a, **kw: Adapter())
    monkeypatch.setattr(background_slot, "foreground_model_waiting", lambda: False)
    encoder = QwenTextEncoder(tmp_path, space)
    assert encoder.encode(["full prompt", "full prompt"]) == {
        "full prompt": pytest.approx([0.6, 0.8])
    }
    assert calls == ["load", "full prompt", "close"]
    monkeypatch.setattr(background_slot, "foreground_model_waiting", lambda: True)
    with pytest.raises(background_slot.BackgroundSlotBusy):
        encoder.encode(["another"])
    assert calls[-2:] == ["load", "close"]
    entry.identity.space_id = "wrong"
    with pytest.raises(ValueError):
        encoder.encode(["x"])
    with pytest.raises(ValueError):
        encoder.encode(["x"] * 33)


def test_threshold_ties_do_not_depend_on_matrix_shape():
    rng = np.random.default_rng(17)
    x, y = rng.normal(size=(2, 512)).tolist()
    single = score({1: x}, {1: [y]})[1][1]
    grouped = score({1: x, 2: y}, {1: [y], 2: [x] * 35})
    assert grouped[1][1] == single
