"""Third round rule contrasts. Synthetic inputs only."""

import subprocess
from copy import deepcopy
from pathlib import Path

import pytest

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_v3_round3_delta as delta
from tools.evaluation.auto_tags_followup import fingerprint


def sample():
    names = ["街景", "演出", "山景", "徒步登山", "海边", "湖泊", "森林", "田园"]
    base = dict(
        names=names,
        ids=[*delta.CHANGED, "H", "S", "L", "F", "R"],
        tips=names,
        scores=[[[0] * 8 for m in range(5)] for i in range(26)],
        cuts=[[30000] * 8 for m in range(5)],
        scale=pilot.SCALE,
        gate={},
        links=[f"file:///synthetic/{i}.jpg" for i in range(26)],
    )
    current = deepcopy(base)
    current["cuts"][4][1] = 32000
    for i in range(2):
        base["scores"][i][2][0] = 30000
    for i in range(2, 9):
        base["scores"][i][2][1] = current["scores"][i][4][1] = 31000
    for i in range(9, 21):
        base["scores"][i][2][7] = 30000
        current["scores"][i][4][2] = 34999
    for i in range(21, 23):
        base["scores"][i][2][2] = 30000
    for i in range(23, 26):
        base["scores"][i][2][7] = 31000
        current["scores"][i][4][2] = 31000
    base["scores"][23][2][3] = 30000  # second cue still qualifies
    base["scores"][24][2][2] = 30000  # old hit protected
    current["scores"][25][4][2] = 35000  # still on the line
    known = {
        (0, 0): "yes",
        (1, 0): "yes",
        (2, 1): "yes",
        (3, 1): "yes",
        (9, 2): "no",
        (10, 2): "no",
        (21, 2): "yes",
        (4, 0): "unsure",
    }
    return base, current, known


def test_delta_exact_scope_and_no_exposure():
    first, second, known = sample()
    saved = deepcopy((first, second, known))
    assert list(delta.changes(first, second)) == [
        (0, 0, True),
        (1, 0, True),
        *[(i, 1, True) for i in range(2, 9)],
        *[(i, 2, False) for i in range(9, 21)],
        (21, 2, True),
        (22, 2, True),
    ]
    page, session = delta.build(first, second, known)
    assert saved == (first, second, known)
    assert delta.build(first, second, known) == (page, session)
    assert session.pop("dataset") == page["key"]
    assert fingerprint(session) == page["binding"]
    assert not set(page).intersection({"changes", "scores", "mapping", "answers", "parents"})
    assert [second["links"][r["photo"] - 1] for r in session["mapping"]] == page["links"]
    assert {(r["photo"] - 1, r["topicId"]) for r in session["mapping"]} == {
        *((i, "T156") for i in range(4, 9)),
        *((i, "T030") for i in range(11, 21)),
        (22, "T030"),
    }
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


def test_reject_ambiguous_or_unexpected_candidates():
    first, second, known = sample()
    with pytest.raises(ValueError, match="change set"):
        delta.build(first, second, {**known, (4, 1): "unsure"})
    second["scores"][25][4][2] = pilot.SCALE
    with pytest.raises(ValueError, match="ambiguous"):
        delta.build(first, second, known)
    second["gate"]["2"] = []
    with pytest.raises(ValueError, match="unsupported"):
        delta.build(first, second, known)


def test_reject_stale_supplement_or_differing_judgments(monkeypatch):
    page = dict(key=delta.PARENT, ids=["T030"], names=["山景"], tasks=[[i, 0] for i in range(9)])
    monkeypatch.setattr(delta.review, "build", lambda *args: (page, {}))
    monkeypatch.setattr(
        delta.trial, "frozen", lambda *args: {k: v for k, v in page.items() if k != "key"}
    )
    monkeypatch.setattr(delta, "read_json", lambda path: {})
    extra = dict(
        key="old",
        stage=delta.review.STAGE,
        topics=page["names"],
        topicIds=page["ids"],
        counts=[9, 0],
        checks={},
        pictures=[],
        methods=[],
        cuts=[],
        answers={str(i): "no" for i in range(9)},
        judgments=[],
    )
    with pytest.raises(ValueError, match="binding"):
        delta.merge({}, {}, {}, {}, extra, Path("."))
    extra["key"] = delta.PARENT
    with pytest.raises(ValueError, match="mismatched"):
        delta.merge({}, {}, {}, {}, extra, Path("."))
