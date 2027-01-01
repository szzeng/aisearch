"""Unanswered V3 whole-photo tags, using only synthetic sessions."""

import subprocess
from copy import deepcopy
from pathlib import Path

import pytest

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_v3_round3_check as review
from tools.evaluation.auto_tags_followup import fingerprint

PAIRS = [(0, 1), (0, 3), (1, 0), (2, 0), (2, 2), (3, 0), (4, 2), (5, 0), (6, 1)]


def fixture():
    names = ["山景", "建筑", "人像", "街景", "测试", "条件", "暂停"]
    first = dict(
        stage="V3",
        names=names,
        ids=[*review.EXPECTED, "A", "B", "C"],
        tips=names,
        links=[f"file:///synthetic/{i}.jpg" for i in range(42)],
        scores=[[[0] * 7 for _ in range(5)] for _ in range(42)],
        cuts=[[1] * 7 for _ in range(5)],
        methods=list("abcde"),
        tasks=[],
        random=list(range(30)),
    )
    for row in first["scores"]:
        row[2][4] = row[4][4] = 1
        row[4][5] = row[4][6] = 1
    second = deepcopy(first)
    second.update(stage="V3-R2", gate={"5": list(range(17)), "6": []}, random=list(range(30, 42)))
    for i, j in PAIRS:
        second["scores"][i][4][j] = 1

    def export(page, key):
        checks = {}
        pictures = []
        for k, i in enumerate(page["random"]):
            tags = {"4": ("yes", "no", "unsure")[k % 3]}
            if i < 17:
                tags["5"] = "yes"  # Manually added in V3, now predicted.
            checks[str(k)] = dict(done=True, revealed=True, tags=tags, note="private-note")
            pictures.append(dict(photo=i + 1, review=deepcopy(checks[str(k)])))
        return dict(
            key=key,
            stage=page["stage"],
            topics=names,
            topicIds=page["ids"],
            methods=page["methods"],
            cuts=page["cuts"],
            counts=[0, len(checks)],
            answers={},
            judgments=[],
            checks=checks,
            pictures=pictures,
        )

    return first, second, export(first, review.r2.PARENT), export(second, review.trial.PARENT)


def test_only_missing_candidates_grouped_by_photo_and_exported():
    args = fixture()
    before = deepcopy(args)
    page, private = review.build(*args)
    assert args == before
    assert page["tasks"] == [list(row) for row in PAIRS]
    assert page["links"] == args[0]["links"][:7]
    assert page["ids"] == list(review.EXPECTED)
    assert private.pop("dataset") == page["key"]
    assert fingerprint(private) == page["binding"]
    assert private["mapping"] == [dict(photo=i + 1, topicId=page["ids"][j]) for i, j in PAIRS]
    assert not {"scores", "mapping", "checks", "answers"}.intersection(page)
    body = pilot.render(page)
    assert "private-note" not in body
    result = subprocess.run(
        ["node", Path(__file__).parent / "fixtures/auto_tags_probe.js"],
        input=body,
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "JSON round trip" in result.stdout


def test_refuse_mismatched_batch_missing_review_and_conflicting_records():
    first, second, one, two = fixture()
    with pytest.raises(ValueError, match="incomplete V3"):
        review.build(first, second, two, one)
    one["checks"]["0"]["tags"]["4"] = "no"
    with pytest.raises(ValueError, match="whole-photo"):
        review.build(first, second, one, two)
    del one["checks"]["0"]["tags"]["4"]
    del one["pictures"][0]["review"]["tags"]["4"]
    with pytest.raises(ValueError, match="whole-photo"):
        review.build(first, second, one, two)


@pytest.mark.parametrize("answer", ["yes", "no", "unsure"])
def test_no_reasking_an_already_answered_pair(answer):
    first, second, one, two = fixture()
    one["checks"]["0"]["tags"]["1"] = answer
    one["pictures"][0]["review"]["tags"]["1"] = answer
    with pytest.raises(ValueError, match="pending topics"):
        review.build(first, second, one, two)


def test_refuse_repeated_thumbnail_or_changed_gate():
    first, second, one, two = fixture()
    second["links"][1] = second["links"][0]
    with pytest.raises(ValueError, match="thumbnail"):
        review.build(first, second, one, two)
    second["gate"]["6"] = [1]
    with pytest.raises(ValueError, match="population"):
        review.build(first, second, one, two)
