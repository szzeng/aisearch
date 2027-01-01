"""Round two on generated vectors, an in-memory catalog and a synthetic DOM."""

import json
import sqlite3
import subprocess
from pathlib import Path

import numpy as np
import pytest

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_v3 as v3
from tools.evaluation import auto_tags_v3_round2 as r2


@pytest.mark.parametrize(
    "hour,offset,longitude,expected",
    [
        (6, 480, 120, 1),
        (18, 480, 120, 2),
        (12, 480, 120, 0),
        (6, None, 120, 0),
        (6, 480, None, 0),
        (6, 480, -60, 0),
        (18, 0, 181, 0),
        (21, 480, 120, 0),
    ],
)
def test_direction_needs_consistent_clock_and_longitude(hour, offset, longitude, expected):
    assert r2.daylight(hour * 3600000, offset, longitude) == expected


def test_advisory_metadata_only_with_current_inputs():
    db = sqlite3.connect(":memory:")
    db.executescript("""
    CREATE TABLE assets(asset_id INTEGER PRIMARY KEY,sha256);
    CREATE TABLE metadata(key,value);
    CREATE TABLE asset_metadata(asset_id,time_source,time_confidence,taken_at_sort,timezone_offset);
    CREATE TABLE asset_geo_facts(asset_id,input_revision,status,source,processor_id,longitude);
    CREATE TABLE faces(asset_id,artifact_id,input_revision,spec_revision,det_score,face_pixels,quality_state);
    CREATE TABLE artifacts(artifact_id,input_revision,artifact_revision,processor_id,lifecycle_state,artifact_type);
    INSERT INTO assets VALUES(1,'abc'),(2,'other');
    INSERT INTO asset_metadata VALUES(1,'EXIF_ORIGINAL','HIGH',21600000,480);
    """)
    db.execute("INSERT INTO metadata VALUES(?,?)", (r2.RULES_VERSION_KEY, str(r2.RULES_VERSION)))
    db.execute(
        "INSERT INTO asset_geo_facts VALUES(1,'abc','VALID','EXIF_GPS',?,120)",
        (r2.GPS_PROCESSOR_ID,),
    )
    db.execute(
        "INSERT INTO faces VALUES(1,1,'abc',?,0.9,60,'OK')", (r2.face.FACE_DETAIL_SPEC_REVISION,)
    )
    db.execute(
        "INSERT INTO artifacts VALUES(1,'abc',?,?,'PUBLISHED','structured')",
        (r2.face.FACE_DETAIL_ARTIFACT_REVISION, r2.face.FACE_PROCESSOR_ID),
    )

    def read():
        before = db.total_changes
        result = [x.tolist() for x in r2.evidence(db, [2, 1])]
        assert db.total_changes == before
        return result

    assert read() == [[False, True], [0, 1]]
    db.execute("UPDATE assets SET sha256='new'")
    assert read() == [[False, False], [0, 0]]
    db.execute("UPDATE assets SET sha256='abc' WHERE asset_id=1")
    db.execute("UPDATE metadata SET value='stale'")
    db.execute("UPDATE artifacts SET lifecycle_state='RETIRED'")
    assert read() == [[False, False], [0, 0]]
    db.close()


def test_frozen_parent_and_binding(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "OUTPUT", tmp_path)
    folder = tmp_path / "round1"
    folder.mkdir()
    (folder / "index.html").write_text(pilot.render({"key": "wrong"}), encoding="utf8")
    with pytest.raises(ValueError, match="modified"):
        r2.baseline(folder)
    session = {"profile": {"dimension": 16}, "prompts": [["a"]]}
    inputs = [session["profile"], 42, {1: ("abc", 1)}, 1, ["cache"]]
    old = {
        "total": 1,
        "links": ["cache"],
        "binding": r2.fingerprint([*inputs[:3], session["prompts"], v3.SEED, v3.SIMILARITY]),
    }
    r2.check_binding(old, session, *inputs)
    for k, v in enumerate([{"dimension": 8}, 43, {1: ("abc", 2)}, 2, ["other"]]):
        bad = inputs.copy()
        bad[k] = v
        with pytest.raises(ValueError, match="input changed"):
            r2.check_binding(old, session, *bad)


def generated():
    rng = np.random.default_rng(127)
    names = [r[1] for r in v3.vocabulary()]
    n = 1200
    images = pilot.unit(rng.normal(size=(n, 36)))
    images[30] = images[0]
    images[31] = images[10]
    images[200:205] = images[199]
    # One group at a time has a strong label, with enough disagreements to sample both sides.
    scores = rng.integers(10000, 50000, size=(n, 4, 65), dtype=np.int32)
    cuts = np.full((4, 65), 45000, dtype=np.int32)
    cuts[2, names.index("猫")] = scores[:, 2, names.index("猫")].min()
    data = dict(
        names=names,
        ids=[r[0] for r in v3.vocabulary()],
        tips=[r[-1] for r in v3.vocabulary()],
        scores=scores.tolist(),
        cuts=cuts.tolist(),
        links=[f"file:///synthetic/{i}.jpg" for i in range(n)],
        methods=pilot.METHODS,
        total=n,
        dimension=36,
        scale=pilot.SCALE,
        tasks=[[10, 1, "高分"]],
        random=[15],
    )
    fresh = {name: rng.integers(10000, 50000, size=n, dtype=np.int32) for name in r2.PROMPTS}
    return data, images, {data["links"][0]}, fresh, rng.random(n) < 0.2, rng.integers(0, 3, size=n)


def test_auxiliary_scores_do_not_replace_visual_evidence():
    data, images, _, fresh, faces, periods = generated()
    names = data["names"]
    old = np.array(data["scores"])[:, 2]
    cuts = np.array(data["cuts"])[2]
    for name in ("人像", "山景"):
        old[0, names.index(name)] = fresh[name][0] = -50000
    faces[0] = True
    for name in ("背影", "徒步登山"):
        old[0, names.index(name)] = 90000
    trial, lines, allowed, _, _ = r2.propose(names, old, cuts, fresh, faces, periods)
    for name in ("人像", "山景"):
        j = names.index(name)
        assert trial[0, j] < lines[j]
    for flag, name in enumerate(r2.SUN, 1):
        j = names.index(name)
        assert allowed[:, j].any()
        assert (periods[allowed[:, j]] == flag).all()
        assert (old[allowed[:, j], j] >= cuts[j]).all()
        assert (trial[allowed[:, j], j] >= lines[j]).all()
    for name in r2.DEFER:
        assert not allowed[:, names.index(name)].any()


def test_new_examples_direction_and_summary():
    args = generated()
    data, stats = r2.build(*args)
    assert (data, stats) == r2.build(*args)
    assert data["key"] == r2.fingerprint({k: v for k, v in data.items() if k != "key"})
    ids = data["random"] + [t[0] for t in data["tasks"]]
    assert len(ids) == len(set(ids)) <= 90 and len(data["random"]) == 12
    assert not set(ids) & {0, 10, 15, 30, 31}
    assert len(set(ids) & set(range(199, 205))) <= 1
    assert not stats["both_sun"] and stats["excluded"] == 3
    values = np.array(data["scores"])
    assert np.array_equal(values[:, :4], args[0]["scores"])
    hits = values >= data["cuts"]
    for j, mask in data["gate"].items():
        hits[:, 4, int(j)] &= np.isin(np.arange(len(values)), mask)
    for name in r2.SUN:
        assert {kind for i, j, kind in data["tasks"] if data["names"][j] == name} == {
            "保留",
            "剔除",
        }
    for k, (i, j, kind) in enumerate(data["tasks"]):
        name = data["names"][j]
        expected = bool(args[-1][i] == r2.SUN.index(name) + 1) if name in r2.SUN else None
        assert data["timeHint"][k] is expected
        assert (bool(hits[i, 2, j]), bool(hits[i, 4, j])) == {
            "新增": (False, True),
            "辅助新增": (False, True),
            "剔除": (True, False),
            "保留": (True, True),
        }[kind]
    for j, name in enumerate(data["names"]):
        c = stats["changes"][name]
        assert c["before"] + c["added"] - c["removed"] == c["after"] == int(hits[:, 4, j].sum())
    with pytest.raises(ValueError, match="previous images missing"):
        r2.build(*args[:2], {"wrong"}, *args[3:])


def test_round2_page_and_gate():
    data, _ = r2.build(*generated())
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
    assert "JSON round trip" in result.stdout
