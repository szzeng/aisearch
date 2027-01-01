"""Synthetic calibration and browser-controller checks. No real library or images."""

import json
import re
import subprocess
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_v3 as v3


def test_v3_matches_frozen_system_tags():
    rows = v3.vocabulary()
    sql = (pilot.ROOT / "src/photo_search/catalog/migrations/0055_auto_tags.sql").read_text(
        encoding="utf8"
    )
    expected = re.findall(r"\('(T\d+)','SYSTEM','([^']+)'", sql)
    assert [(row[0], row[1]) for row in rows] == expected
    assert all(len(set(r[2:5])) == 3 for r in rows)


def fixture():
    rng = np.random.default_rng(1024)
    rows = v3.vocabulary()
    images = pilot.unit(rng.normal(size=(350, 48)))
    images[1] = images[0]
    images[51:80] = images[50]
    links = [f"file:///synthetic/{i}.webp" for i in range(len(images))]
    links[2] = None
    vectors = pilot.unit(rng.normal(size=(len(rows), 4, 48)))
    return (
        rows,
        {"dimension": 48},
        len(images),
        links,
        {links[0]},
        images,
        pilot.score(images, vectors),
        "synthetic",
    )


def test_v3_sampling_excludes_neighbours_and_is_reproducible():
    args = fixture()
    data, stats = v3.build(*args)
    assert stats["eligible"] == 347
    assert data == v3.build(*args)[0]
    assert data["key"] != v3.build(*args[:-1], "another")[0]["key"]
    ids = [i for i, _, _ in data["tasks"]] + data["random"]
    assert len(set(ids)) == len(ids) == 180
    assert min(ids) >= 3
    assert len(set(ids) & set(range(50, 80))) <= 1
    assert len(data["random"]) == 30
    assert Counter(b for _, _, b in data["tasks"]) == {"高分": 65, "临界": 65, "易混对照": 20}
    for band in ("高分", "临界"):
        assert sorted(j for _, j, b in data["tasks"] if b == band) == list(range(65))
    scores = np.array(data["scores"])[:, 2]
    hits = scores >= data["cuts"][2]
    assert [r["candidates"] for r in stats["topics"]] == hits.sum(axis=0).tolist()
    for a, b, count in stats["overlaps"]:
        assert count == np.sum(hits[:, data["names"].index(a)] & hits[:, data["names"].index(b)])


def test_v3_rejects_mismatched_corpus_and_repeated_images():
    args = list(fixture())
    with pytest.raises(ValueError, match="not bound"):
        v3.build(*args[:4], {"unknown"}, *args[5:])
    args[5][:] = args[5][0]
    with pytest.raises(ValueError, match="insufficient"):
        v3.build(*args)


def test_v3_rejects_edited_history(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="local pilot"):
        v3.prior_links(tmp_path, tmp_path)
    monkeypatch.setattr(pilot, "OUTPUT", tmp_path.parent)
    (tmp_path / "index.html").write_text('const D={"key":"wrong"};\nconst $', encoding="utf8")
    with pytest.raises(ValueError, match="verification"):
        v3.prior_links(tmp_path, tmp_path)


def test_v3_rejects_another_valid_followup(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "OUTPUT", tmp_path)

    def write(folder, n, whole, **extra):
        folder.mkdir()
        old = dict(links=["mock"], tasks=[[0, 1, 2]] * n, random=[0] * whole, **extra)
        old["key"] = v3.fingerprint(old)
        (folder / "index.html").write_text(pilot.render(old), encoding="utf8")
        return old["key"]

    a4, a5 = tmp_path / "run", tmp_path / "followup"
    key = write(a4, 200, 50)
    monkeypatch.setattr(v3, "A4_KEY", key)
    other = write(a5, 80, 25, stage="A5", parent=key)
    with pytest.raises(ValueError, match="unexpected previous"):
        v3.prior_links(a4, a5)
    monkeypatch.setattr(v3, "A5_KEY", other)
    assert v3.prior_links(a4, a5) == {"mock"}


def test_v3_page():
    data, _ = v3.build(*fixture())
    # Force the controller fixture to have both a suggested tag and multiple pages.
    cat = data["names"].index("猫")
    data["cuts"][2][cat] = min(row[2][cat] for row in data["scores"])
    html = pilot.render(data)
    assert "connect-src 'none'" in html
    assert json.loads(html.split("const D=", 1)[1].split(";\nconst $", 1)[0]) == data
    result = subprocess.run(
        ["node", Path(__file__).parent / "fixtures/auto_tags_probe.js"],
        input=html,
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "persistence" in result.stdout
