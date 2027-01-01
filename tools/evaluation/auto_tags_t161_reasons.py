"""Collect reasons for the 13 rejected T161 candidates, without opening the library."""

import argparse
import json
import tempfile
from pathlib import Path

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_t161 as trial
from tools.evaluation import auto_tags_t161_blind as blind
from tools.evaluation.auto_tags import check
from tools.evaluation.auto_tags_followup import fingerprint

SECOND = "9eea1183958ff1b657eb0080"
STAGE = "V3-T161-REASONS"


def read_json(path):
    def unique(items):
        values = dict(items)
        check(len(values) == len(items), "duplicate JSON key")
        return values

    path = pilot.safe(path.absolute())
    check(path.stat().st_size <= 2**20, "unexpected JSON size")
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def answers(page, export, key):
    n = len(page["tasks"])
    check(
        export["key"] == key
        and export["stage"] == page["stage"]
        and export["topicIds"] == page["ids"]
        and export["topics"] == page["names"]
        and export["methods"] == page["methods"]
        and export["cuts"] == page["cuts"]
        and export["checks"] == {}
        and export["pictures"] == page["random"] == []
        and export["counts"] == [n, 0]
        and set(export["answers"]) == {str(k) for k in range(n)},
        "wrong or incomplete judgment batch",
    )
    marks = [export["answers"][str(k)] for k in range(n)]
    check(set(marks) <= {"yes", "no", "unsure"}, "invalid judgment")
    expected = []
    for (i, j, *band), mark in zip(page["tasks"], marks, strict=True):
        row = dict(photo=i + 1, topic=trial.LABEL, answer=mark)
        if band:
            row["band"] = band[0]
        check(page["ids"][j] == trial.KEY, "wrong topic")
        expected.append(row)
    check(export["judgments"] == expected, "mismatched judgment records")
    return marks


def build(first, second, session, one, two):
    private = {k: v for k, v in session.items() if k != "dataset"}
    check(
        session["dataset"] == SECOND
        and private["parent"] == blind.PARENT
        and fingerprint(private) == second["binding"],
        "wrong blind mapping",
    )
    prior = [i for i, *_ in first["tasks"]]
    recent = [entry["photo"] - 1 for entry in private["mapping"]]
    links = first["links"]
    check(
        len(prior) == 32
        and len(recent) == 49
        and len(set(prior + recent)) == 81
        and all(0 <= i < len(links) for i in prior + recent)
        and second["tasks"] == [[i, 0] for i in range(49)]
        and [links[i] for i in recent] == second["links"],
        "wrong photo mapping",
    )
    rows = []
    for key, indices, marks, count in (
        (blind.PARENT, prior, answers(first, one, blind.PARENT), 6),
        (SECOND, recent, answers(second, two, SECOND), 7),
    ):
        before = len(rows)
        for q, (i, mark) in enumerate(zip(indices, marks, strict=True), 1):
            if mark == "no" and any(
                first["scores"][i][m][-1] >= first["cuts"][m][-1] for m in (0, 4)
            ):
                rows.append(dict(batch=key, question=q, photo=i + 1))
        check(len(rows) == before + count, "unexpected rejection count")

    selected = [links[r["photo"] - 1] for r in rows]
    check(all(selected) and len(set(selected)) == 13, "missing or repeated thumbnail")
    mapping = dict(mapping=rows, parents=[blind.PARENT, SECOND])
    page = dict(
        stage=STAGE,
        binding=fingerprint(mapping),
        ids=[trial.KEY],
        names=[trial.LABEL],
        tips=["只补充当时的原因，原来的判断会保留。"],
        links=selected,
        tasks=[[i, 0] for i in range(13)],
        random=[],
        methods=[],
        cuts=[],
    )
    page["key"] = fingerprint(page)
    return page, dict(dataset=page["key"], **mapping)


def run(first, second, first_export, second_export):
    page, session = build(
        trial.frozen(first, blind.PARENT, "wrong first T161 batch"),
        trial.frozen(second, SECOND, "wrong second T161 batch"),
        read_json(second / "session.json"),
        read_json(first_export),
        read_json(second_export),
    )
    body = pilot.render(page)
    pilot.safe(pilot.OUTPUT, directory=True)
    folder = Path(tempfile.mkdtemp(prefix="v3-t161-reasons-", dir=pilot.OUTPUT))
    pilot.write_new(folder / "session.json", json.dumps(session, ensure_ascii=False, indent=2))
    pilot.write_new(folder / "index.html", body)
    print(page["key"], len(page["tasks"]), folder / "index.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("first", "second", "first-export", "second-export"):
        parser.add_argument("--" + arg, type=Path, required=True)
    run(**vars(parser.parse_args()))
