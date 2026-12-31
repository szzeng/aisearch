"""Synthetic-only contract tests for the independent A0-A5 evaluator."""

import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import lance
import numpy as np
import pyarrow as pa
import pytest

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_followup as follow


def fixture(tmp_path):
    root = tmp_path / "data"
    db = root / "catalog/catalog.db"
    db.parent.mkdir(parents=True)
    c = sqlite3.connect(db)
    c.executescript("""
    CREATE TABLE active_search_profile(profile_id);
    CREATE TABLE search_profiles(profile_id,space_id,embedding_processor_id,image_generation_id);
    CREATE TABLE index_generations(generation_id,space_id,processor_id,dimension,state,is_active);
    CREATE TABLE assets(asset_id,state,sha256);
    CREATE TABLE file_locations(asset_id,relative_path);
    CREATE INDEX idx_file_locations_asset ON file_locations(asset_id);
    CREATE TABLE artifacts(artifact_id,processor_id,input_revision,space_id,dimension,artifact_type,artifact_revision,lifecycle_state);
    CREATE TABLE index_entries(asset_id,artifact_id,confirmation_revision,state,generation_id,space_id);
    INSERT INTO active_search_profile VALUES(1);
    INSERT INTO search_profiles VALUES(1,'qwen3-vl-embedding-2b:test','p','g');
    INSERT INTO index_generations VALUES('g','qwen3-vl-embedding-2b:test','p',2,'READY',1);
    """)
    for i in range(1, 6):
        h = str(i) * 64
        c.execute("INSERT INTO assets VALUES(?,?,?)", (i, "REMOVED" if i == 3 else "ACTIVE", h))
        c.execute(
            "INSERT INTO file_locations VALUES(?,?)", (i, "a.mp4" if i == 2 else "NEVER_OPEN.jpg")
        )
        c.execute(
            """INSERT INTO artifacts VALUES(?,'p',?,'qwen3-vl-embedding-2b:test',2,'embedding','embedding.v1','PUBLISHED')""",
            (i, "stale" if i == 4 else h),
        )
        c.execute(
            """INSERT INTO index_entries VALUES(?,?,1,?,'g','qwen3-vl-embedding-2b:test')""",
            (i, i, "PENDING" if i == 5 else "CONFIRMED"),
        )
    c.commit()
    c.close()
    path = root / "vectors" / (pilot._table_name("g") + ".lance")
    path.parent.mkdir()
    lance.write_dataset(table(), str(path))
    return root, db


def table(**kw):
    row = dict(
        asset_id=1,
        visible=True,
        space_id="qwen3-vl-embedding-2b:test",
        generation_id="g",
        record_id="g:1",
        projection_revision=1,
        artifact_revision="embedding.v1",
    )
    row.update(kw)
    vec = row.pop("vector", [0.0, 1.0])
    return pa.Table.from_pylist([row]).append_column(
        "vector", pa.array([vec], type=pa.list_(pa.float32(), 2))
    )


def test_read_only(tmp_path):
    root, db = fixture(tmp_path)

    def state():
        return {p: pilot.signature(p) for p in root.rglob("*") if p.is_file()}

    before = state()
    with pilot.snapshot(root, tmp_path) as (profile, total, entries, dataset):
        assert total == 3 and list(entries) == [1]  # exclude the video and removed photo
        assert pilot.thumbnails(root, entries) == {}
        path = pilot.MediaCache.open(root).artifact_path(spec=pilot.THUMBNAIL_SPEC, sha256="1" * 64)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"stub")
        assert pilot.thumbnails(root, entries) == {1: path.as_uri()}
        path.unlink()
        assert list(pilot.batches(dataset, profile, entries))[0][0] == [1]
    assert state() == before
    Path(str(db) + "-wal").touch()
    with pytest.raises(ValueError, match="sidecar"), pilot.snapshot(root, tmp_path):
        pytest.fail()


@pytest.mark.parametrize(
    "change",
    [
        dict(visible=False),
        dict(record_id="x"),
        dict(generation_id="new"),
        dict(projection_revision=3),
        dict(space_id="x"),
        dict(vector=[0.0, 0.0]),
        dict(vector=[0.0, np.nan]),
        dict(asset_id=42),
        dict(artifact_revision="old"),
    ],
)
def test_invalid_vector(change, tmp_path):
    dataset = lance.write_dataset(table(**change), str(tmp_path / "case.lance"))
    with pytest.raises(ValueError):
        list(
            pilot.batches(
                dataset,
                dict(generation_id="g", dimension=2, space_id="qwen3-vl-embedding-2b:test"),
                {1: ("hash", 1)},
            )
        )


def test_hardlink(tmp_path):
    src = tmp_path / "a"
    src.touch()
    (tmp_path / "b").hardlink_to(src)
    with pytest.raises(ValueError, match="hard link"):
        pilot.safe(src)


def test_scores_and_blind_sample():
    rng = np.random.default_rng(5)
    images = pilot.unit(rng.random((200, 16)))
    phrases = pilot.unit(rng.random((36, 4, 16)))
    scores = pilot.score(images, phrases)
    np.testing.assert_allclose(scores[:, 0], images @ phrases[:, 0].T)
    np.testing.assert_allclose(scores[:, 1], images @ phrases[:, 1].T)
    np.testing.assert_allclose(scores[:, 2], images @ pilot.unit(phrases[:, 1:].mean(axis=1)).T)
    np.testing.assert_allclose(
        scores[:, 3], np.max([images @ phrases[:, i].T for i in (1, 2, 3)], axis=0)
    )
    names = [x[0] for x in pilot.topics()]
    links = [None] * 10 + ["file:///synthetic.jpg"] * 190
    data = pilot.payload(names, scores, links, {"dimension": 16}, 200)
    assert len(data["tasks"]) == 200 and len(set(data["random"])) == 50
    assert not set(data["random"]).intersection(i for i, _, _ in data["tasks"])
    for name in pilot.FAST:
        cases = [(i, b) for i, j, b in data["tasks"] if names[j] == name]
        assert len({i for i, b in cases}) == 20 and min(i for i, b in cases) >= 10
        assert [sum(b == s for i, b in cases) for s in range(4)] == [5] * 4
    assert json.loads(json.dumps(data)) == pilot.payload(
        names, scores, links, {"dimension": 16}, 200
    )


@pytest.mark.parametrize("stage", ["A4", "A5"])
def test_page(stage):
    names = [row[0] for row in pilot.topics()]
    data = pilot.payload(
        names,
        np.ones((100, 4, len(names))),
        ["file:///synthetic.jpg"] * 100,
        {"dimension": 16},
        100,
    )
    if stage == "A5":
        data["parent"] = data["key"]
        data["stage"] = "A5"
        data["key"] = "new-batch"
        data["methods"] = [*data["methods"], "A5 试验"]
        data["cuts"].append(data["cuts"][2])
        data["tasks"] = data["tasks"][:80]
        for row in data["scores"]:
            row.append(row[2])
    page = pilot.render(data)
    assert "/*PILOT_DATA*/" not in page
    assert "connect-src 'none'" in page
    node = shutil.which("node")
    assert node
    result = subprocess.run(
        [node, Path(__file__).parent / "fixtures/auto_tags_probe.js"],
        input=page,
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "persistence" in result.stdout


def synthetic_followup():
    names = [row[0] for row in pilot.topics()]
    rng = np.random.default_rng(21)
    n = 550
    images = pilot.unit(rng.standard_normal((n, 64)).astype("f"))
    values = rng.uniform(-0.1, 0.5, (n, 4, 36))
    data = pilot.payload(names, values, ["file:///synthetic.jpg"] * n, {"dimension": 64}, n)
    answers = dict(
        key=data["key"],
        topics=names,
        methods=data["methods"],
        cuts=data["cuts"],
        answers={str(k): "yes" for k in range(200)},
        judgments=[
            dict(photo=i + 1, topic=names[j], band=b, answer="yes") for i, j, b in data["tasks"]
        ],
    )
    answers["checks"] = {
        str(k): dict(done=True, tags={str(j): "yes" for j in range(36)}) for k in range(50)
    }
    answers["pictures"] = [
        dict(photo=i + 1, review=answers["checks"][str(k)]) for k, i in enumerate(data["random"])
    ]
    return data, answers, rng.integers(-10000, 55000, (n, 3)), images


def test_rank_breaks_ties_in_frozen_order():
    assert follow.top_mask(np.array([4, 5, 4, 4, 3]), 2).tolist() == [
        True,
        True,
        False,
        False,
        False,
    ]


def test_changed_vector_version_fails_before_read(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    root, db = fixture(tmp_path)
    monkeypatch.setattr(pilot, "prepare", lambda _: tmp_path)
    monkeypatch.setattr(follow, "load_a4", lambda *_: ({}, {}, {"lance_version": 1}))
    monkeypatch.setattr(
        pilot, "snapshot", lambda *_: nullcontext(({}, 0, {}, SimpleNamespace(version=2)))
    )
    with pytest.raises(ValueError, match="version changed"):
        follow.run(root, None, None)


def test_followup_separate_blind_and_random():
    data, answers, scenes, images = synthetic_followup()
    previous = {i for i, _, _ in data["tasks"]} | set(data["random"])
    duplicate = next(i for i in range(len(images)) if i not in previous)
    images[duplicate] = images[data["random"][0]]
    page, metrics = follow.followup(data, answers, scenes, images)
    chosen = [i for i, _, _ in page["tasks"]] + page["random"]
    assert len(set(chosen)) == 105 and len(page["tasks"]) == 80
    assert not previous.intersection(chosen) and duplicate not in chosen
    assert (images[chosen] @ images[sorted(previous)].T).max() < 0.97
    assert page["key"] != data["key"] and page["parent"] == data["key"]
    assert page == follow.followup(data, answers, scenes, images)[0]
    assert [r[:4] for r in page["scores"]] == data["scores"]
    assert metrics["changes"]["截图"]["after"] == 0
    for name, cut in follow.CUTS.items():
        j = data["names"].index(name)
        assert page["cuts"][4][j] == cut
    for name, counts in metrics["scenes"].items():
        assert counts["known"] == 50
        assert metrics["changes"][name]["after"] >= counts["depth"]
    with pytest.raises(ValueError, match="too few"):
        follow.followup(data, answers, scenes, np.ones_like(images))


def test_followup_binds_exact_export(monkeypatch):
    data, answers, _, _ = synthetic_followup()
    monkeypatch.setattr(follow, "A4_KEY", data["key"])
    follow.verify(data, answers)
    with pytest.raises(ValueError, match="wrong A4 batch"):
        follow.verify(data, dict(answers, key="other"))
    answers["judgments"][0]["photo"] += 1
    with pytest.raises(ValueError, match="blind item"):
        follow.verify(data, answers)
    data["links"][0] = "file:///other"
    with pytest.raises(ValueError, match="wrong A4 batch"):
        follow.verify(data, answers)


@pytest.mark.parametrize("dirname", [".tmp", "test-results"])
def test_output_overlap(tmp_path, monkeypatch, dirname):
    root = tmp_path / dirname
    root.mkdir()
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="overlaps"):
        pilot.run(root, False)
    assert list(tmp_path.iterdir()) == [root] and not list(root.iterdir())


def test_active_fragments_only(tmp_path):
    source = tmp_path / "source.lance"
    dataset = lance.write_dataset(pa.table({"i": [0, 1, 2]}), str(source))
    dataset.delete("i=1")
    (source / "data" / "orphan.lance").write_bytes(b"unreferenced")
    local = tmp_path / "local.lance"
    assert pilot.copy_current(source, local) == dataset.version
    assert len(list((local / "_versions").glob("*.manifest"))) == 1
    assert not (local / "data" / "orphan.lance").exists()
    assert lance.dataset(str(local)).to_table()["i"].to_pylist() == [0, 2]
