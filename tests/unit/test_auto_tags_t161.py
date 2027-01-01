"""Isolated extension to the two V3 batches. No real files or model."""

import subprocess
from pathlib import Path

import numpy as np
import pytest

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_t161 as trial
from tools.evaluation.auto_tags_followup import fingerprint
from tools.evaluation.auto_tags_v3_round2 import build

from .test_auto_tags_v3_round2 import generated


def test_new_only_independent_review_and_export():
    args = generated()
    parent, _ = build(*args)
    signature = fingerprint(parent)
    rng = np.random.default_rng(42)
    images = args[1]
    values = rng.uniform(-0.03, 0.6, (len(images), 4))
    prior = {
        parent["links"][i] for i in [0, 10, 15, *parent["random"], *(t[0] for t in parent["tasks"])]
    }
    page, stats = trial.build(parent, prior, images, values)
    assert fingerprint(parent) == signature
    assert page["ids"] == [*parent["ids"], "T161"]
    assert page["names"] == [*parent["names"], "美女"]
    assert page["key"] == fingerprint({k: v for k, v in page.items() if k != "key"})
    assert np.array_equal(np.array(page["scores"])[:, :, :-1], parent["scores"])
    assert np.array_equal(np.array(page["cuts"])[:, :-1], parent["cuts"])
    assert stats["outside_portrait"] > 0 and not page["random"]
    chosen = [i for i, j, band in page["tasks"]]
    assert len(chosen) == len(set(chosen)) == 32 and not {30, 31}.intersection(chosen)
    assert not prior.intersection(page["links"][i] for i in chosen)
    assert all(j == 65 for i, j, band in page["tasks"])
    assert all(
        parent["scores"][i][4][parent["names"].index("人像")]
        < parent["cuts"][4][parent["names"].index("人像")]
        for i, j, band in page["tasks"]
        if band == "人像以外"
    )
    assert sum(band == "人像以外" for i, j, band in page["tasks"]) == 8
    with pytest.raises(ValueError, match="prior examples"):
        trial.build(parent, prior | {"unknown"}, images, values)
    with pytest.raises(ValueError, match="duplicate"):
        trial.build(page, prior, images, values)
    result = subprocess.run(
        ["node", Path(__file__).parent / "fixtures/auto_tags_probe.js"],
        input=pilot.render(page),
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "JSON round trip" in result.stdout


def test_no_disagreement_cannot_be_replaced_by_edge_examples():
    scores = np.zeros((100, 5), dtype=int)
    with pytest.raises(ValueError, match="方法分歧"):
        trial.questions(
            [str(i) for i in range(100)],
            {"0"},
            np.eye(100),
            scores,
            [0] * 5,
            np.zeros(100, dtype=bool),
        )


def test_reject_previous_batch_replacement(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "OUTPUT", tmp_path)
    folder = tmp_path / "test"
    folder.mkdir()
    (folder / "index.html").write_text(pilot.render({"key": "different"}), encoding="utf8")
    with pytest.raises(ValueError, match="wrong second"):
        trial.previous(folder, {})
    with pytest.raises(ValueError, match="not a pilot"):
        trial.previous(tmp_path, {})
