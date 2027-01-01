"""Synthetic holdout inputs, no model, real library, or user judgments."""

import subprocess
from pathlib import Path

import numpy as np
import pytest

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_t161 as trial
from tools.evaluation import auto_tags_t161_blind as blind
from tools.evaluation.auto_tags_followup import fingerprint


def fixture():
    n = 400
    scores = np.zeros((n, 5, 1), dtype=int)
    scores[:216, 0] = 1
    scores[:198, 4] = scores[216:234, 4] = 1
    scores[234:, 0, 0] = -np.arange(n - 234)
    scores[234:, 4, 0] = -np.arange(n - 234)
    images = np.eye(n, dtype=np.float32)
    images[199] = images[198]  # near a previous question
    images[218] = images[217]  # near another current candidate
    data = dict(
        links=[f"file:///synthetic/{i}.jpg" for i in range(n)],
        tasks=[[198, 0, "old"]],
        scores=scores.tolist(),
        cuts=[[1]] * 5,
        tips=[trial.TIP],
    )
    return data, {data["links"][216]}, images


def test_blind_mapping_disjoint_reproducible_and_exportable():
    data, prior, images = fixture()
    before = fingerprint(data)
    page, secret = blind.build(data, prior, images)
    assert (page, secret) == blind.build(data, prior, images)
    assert fingerprint(data) == before and prior == {data["links"][216]}
    assert secret.pop("dataset") == page["key"]
    assert fingerprint(secret) == page["binding"]
    assert secret["counts"] == {
        "仅原词": 16,
        "仅混合": 16,
        "共同入选": 8,
        "线外随机": 8,
        "线外临界": 8,
    }
    assert secret["eligible"] == 397
    rows = [entry["photo"] - 1 for entry in secret["mapping"]]
    assert len(rows) == len(set(rows)) == 56
    assert not {198, 199, 216}.intersection(rows)
    assert len({217, 218}.intersection(rows)) == 1
    assert page["links"] == [data["links"][i] for i in rows]
    for i, row in zip(rows, secret["mapping"], strict=True):
        band = row["band"]
        if band == "线外临界":
            assert 234 <= i < 234 + 50 + 8
        elif band == "线外随机":
            assert i >= 234
        else:
            assert band == ("共同入选" if i < 198 else "仅原词" if i < 216 else "仅混合")
    assert page["tasks"] == [[i, 0] for i in range(len(rows))]
    assert not {"scores", "mapping", "seed"}.intersection(page)
    html = pilot.render(page)
    assert not any(b in html for b in secret["counts"])
    result = subprocess.run(
        ["node", Path(__file__).parent / "fixtures/auto_tags_probe.js"],
        input=html,
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "JSON round trip" in result.stdout


def test_swapping_methods_does_not_change_cross_side_duplicate_selection():
    data, _, images = fixture()
    images[219:225] = images[200:206]
    margins = np.asarray(data["scores"])[:, [0, 4], 0] - 1
    a = blind.sample(np.ones(len(images), dtype=bool), images, margins)
    b = blind.sample(np.ones(len(images), dtype=bool), images, margins[:, ::-1])
    swap = {"仅原词": "仅混合", "仅混合": "仅原词"}
    assert [(i, swap.get(band, band)) for i, band in a] == b
    selected = {i for i, _ in a}
    assert all(len({i, i + 19} & selected) == 1 for i in range(200, 206))


def test_refuse_wrong_batch_or_changed_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "OUTPUT", tmp_path)
    folder = tmp_path / "unrelated"
    folder.mkdir()
    (folder / "index.html").write_text(pilot.render({"key": "other"}), encoding="utf8")
    with pytest.raises(ValueError, match="wrong T161 batch"):
        blind.run(None, None, None, None, None, folder)
    data, prior, images = fixture()
    data["scores"][0][0][0] = 0
    with pytest.raises(ValueError, match="frozen lines"):
        blind.build(data, prior, images)


@pytest.mark.parametrize("start, band", [(198, "仅原词"), (216, "仅混合"), (234, "线外临界")])
def test_never_substitute_missing_strata(start, band):
    data, prior, images = fixture()
    stop = start + 12 if start != 234 else 390
    prior.update(data["links"][start:stop])
    with pytest.raises(ValueError, match=band):
        blind.build(data, prior, images)
