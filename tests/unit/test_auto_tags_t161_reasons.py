"""Synthetic false positives and recoverable reason-only exports."""

import subprocess
from copy import deepcopy
from pathlib import Path

import pytest

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_t161_reasons as reasons
from tools.evaluation.auto_tags_followup import fingerprint


def fixture():
    links = [f"file:///test/{i}.jpg" for i in range(81)]
    first = dict(
        stage="V3-T161",
        ids=["T161"],
        names=["美女"],
        links=links,
        scores=[[[0] for _ in range(5)] for i in range(81)],
        cuts=[[1] for _ in range(5)],
        tasks=[[i, 0, "sample"] for i in range(32)],
        methods=list("abcde"),
        random=[],
    )
    indices = list(range(80, 31, -1))
    session = dict(
        parent=reasons.blind.PARENT,
        mapping=[dict(photo=i + 1) for i in indices],
    )
    second = dict(
        stage="V3-T161-R2",
        ids=["T161"],
        names=["美女"],
        binding=fingerprint(session),
        links=[links[i] for i in indices],
        tasks=[[i, 0] for i in range(49)],
        cuts=[],
        methods=[],
        random=[],
    )
    session["dataset"] = reasons.SECOND

    def export(page, key, order, count):
        rows, marks = [], {}
        for k, i in enumerate(order):
            if k < count + 2:
                first["scores"][i][0 if k % 2 else 4][0] = 1
            first["scores"][i][2][0] = 2
            marks[str(k)] = mark = "yes" if k == count else "unsure" if k == count + 1 else "no"
            row = dict(photo=k + 1, topic="美女", answer=mark)
            if page is first:
                row.update(band="sample")
            rows.append(row)
        return dict(
            key=key,
            stage=page["stage"],
            topics=page["names"],
            topicIds=page["ids"],
            answers=marks,
            judgments=rows,
            checks={},
            cuts=page["cuts"],
            methods=page["methods"],
            pictures=[],
            counts=[len(order), 0],
        )

    one = export(first, reasons.blind.PARENT, range(32), 6)
    two = export(second, reasons.SECOND, indices, 7)
    return first, second, session, one, two


def test_only_rejected_candidates_are_shown_and_answers_are_separate():
    args = fixture()
    saved = deepcopy(args)
    page, mapping = reasons.build(*args)
    assert saved == args
    assert mapping.pop("dataset") == page["key"]
    assert fingerprint(mapping) == page["binding"]
    assert [r["photo"] for r in mapping["mapping"]] == [*range(1, 7), *range(81, 74, -1)]
    assert [r["question"] for r in mapping["mapping"]] == [*range(1, 7), *range(1, 8)]
    assert page["links"] == args[0]["links"][:6] + args[1]["links"][:7]
    assert not {"mapping", "scores", "answers", "judgments"}.intersection(page)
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


def test_refuse_wrong_mapping_or_batch():
    first, second, session, one, two = fixture()
    with pytest.raises(ValueError, match="batch"):
        reasons.build(first, second, session, two, one)
    session["mapping"].reverse()
    with pytest.raises(ValueError, match="blind mapping"):
        reasons.build(first, second, session, one, two)


def test_refuse_mismatched_incomplete_or_changed_answers():
    args = fixture()
    two = args[-1]
    two["answers"]["0"] = "yes"
    with pytest.raises(ValueError, match="mismatched judgment"):
        reasons.build(*args)
    two["judgments"][0]["answer"] = "yes"
    with pytest.raises(ValueError, match="rejection count"):
        reasons.build(*args)
    del two["answers"]["1"]
    with pytest.raises(ValueError, match="incomplete"):
        reasons.build(*args)


def test_refuse_duplicate_keys(tmp_path):
    f = tmp_path / "input.json"
    f.write_text('{"answers":{"0":"yes","0":"no"}}', encoding="utf8")
    with pytest.raises(ValueError, match="duplicate JSON key"):
        reasons.read_json(f)
