"""V3 R3: compare three alternative rules against frozen R2 and ask only unjudged changes."""

import argparse
import json
import random
import tempfile
from collections import Counter
from pathlib import Path

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_t161 as trial
from tools.evaluation import auto_tags_v3_round2 as r2
from tools.evaluation import auto_tags_v3_round3_check as review
from tools.evaluation.auto_tags import check
from tools.evaluation.auto_tags_followup import fingerprint
from tools.evaluation.auto_tags_t161_reasons import read_json

PARENT = "97c7e1901a8d70bd363d3f13"
STAGE = "V3-R3-DELTA"
CHANGED = ("T063", "T156", "T030")
SEED = 6503


def merge(first, second, one, two, extra, folder):
    page, session = review.build(first, second, one, two)
    check(
        page["key"] == PARENT == extra["key"]
        and trial.frozen(folder, PARENT, "wrong supplement")
        == {k: v for k, v in page.items() if k != "key"}
        and read_json(folder / "session.json") == session,
        "supplement binding changed",
    )
    check(
        extra["stage"] == review.STAGE
        and extra["topics"] == page["names"]
        and extra["topicIds"] == page["ids"]
        and extra["counts"] == [9, 0]
        and extra["checks"] == {}
        and extra["methods"] == extra["pictures"] == extra["cuts"] == []
        and set(extra["answers"]) == {str(k) for k in range(9)},
        "invalid supplement",
    )
    values = [extra["answers"][str(k)] for k in range(9)]
    check(
        set(values) <= review.MARKS
        and extra["judgments"]
        == [
            dict(photo=i + 1, topic=page["names"][j], answer=v)
            for (i, j), v in zip(page["tasks"], values, strict=True)
        ],
        "mismatched supplement answers",
    )
    known = {}
    for result in (one, two):
        for item in result["judgments"]:
            known[item["photo"] - 1, result["topics"].index(item["topic"])] = item["answer"]
        for item in result["pictures"]:
            for j, v in item["review"]["tags"].items():
                known[item["photo"] - 1, int(j)] = v
    check(len(known) == 306, "wrong history size")
    for row, v in zip(session["mapping"], values, strict=True):
        pair = (row["photo"] - 1, second["ids"].index(row["topicId"]))
        check(pair not in known, "would overwrite prior answer")
        known[pair] = v
    return known


def changes(first, second):
    street, show, mountain = [second["ids"].index(key) for key in CHANGED]
    related = [second["names"].index(n) for n in ("徒步登山", "海边", "湖泊", "森林", "田园")]
    check(
        len(second["links"]) <= pilot.MAX_ITEMS
        and first["scale"] == second["scale"] == pilot.SCALE
        and all(str(j) not in second["gate"] for j in (street, show, mountain)),
        "unsupported rule or inputs",
    )
    oldcut, newcut = first["cuts"][2], second["cuts"][4]
    middle = (oldcut[show] + newcut[show]) // 2
    for i, (old, new) in enumerate(zip(first["scores"], second["scores"], strict=True)):
        before, now = old[2], new[4]
        check(now[show] == before[show] and now[mountain] < pilot.SCALE, "ambiguous frozen score")
        # R2 adds a single bonus even when multiple cues apply. Remove only rural-only support.
        cues = [before[j] >= oldcut[j] for j in related]
        penalty = 5000 if cues[-1] and not any(cues[:-1]) else 0
        proposed = {
            street: now[street] >= newcut[street] or before[street] >= oldcut[street],
            show: now[show] >= middle,
            mountain: now[mountain] - penalty >= newcut[mountain]
            or before[mountain] >= oldcut[mountain],
        }
        for j, hit in proposed.items():
            if hit != (now[j] >= newcut[j]):
                yield i, j, hit


def build(first, second, known):
    pending = []
    delta = []
    for i, j, hit in changes(first, second):
        answer = known.get((i, j))
        delta.append(dict(photo=i + 1, topicId=second["ids"][j], added=hit, answer=answer))
        if answer is None:
            pending.append((i, j))
    check(
        len(delta) == 23
        and len(pending) == 16
        and len({i for i, j in pending}) == 16
        and Counter(second["ids"][j] for i, j in pending) == {"T030": 11, "T156": 5},
        "unexpected change set",
    )
    random.Random(SEED).shuffle(pending)
    topics = sorted({j for i, j in pending})
    links = [second["links"][i] for i, j in pending]
    check(all(links) and len(set(links)) == len(links), "invalid thumbnail set")
    private = dict(
        parents=[r2.PARENT, trial.PARENT, PARENT],
        changes=delta,
        mapping=[dict(photo=i + 1, topicId=second["ids"][j]) for i, j in pending],
    )
    page = dict(
        stage=STAGE,
        binding=fingerprint(private),
        links=links,
        tasks=[[k, topics.index(j)] for k, (_, j) in enumerate(pending)],
        random=[],
        methods=[],
        cuts=[],
        **{k: [second[k][j] for j in topics] for k in ("ids", "names", "tips")},
    )
    page["key"] = fingerprint(page)
    return page, dict(dataset=page["key"], **private)


def run(first, second, supplement, first_export, second_export, extra):
    base, _ = r2.baseline(first)
    current = trial.previous(second, base)
    known = merge(
        base,
        current,
        read_json(first_export),
        read_json(second_export),
        read_json(extra),
        supplement,
    )
    page, session = build(base, current, known)
    body = pilot.render(page)
    pilot.safe(pilot.OUTPUT, directory=True)
    folder = Path(tempfile.mkdtemp(prefix="v3-r3-delta-", dir=pilot.OUTPUT))
    pilot.write_new(folder / "session.json", json.dumps(session, ensure_ascii=False, indent=2))
    pilot.write_new(folder / "index.html", body)
    print(page["key"], len(page["tasks"]), folder / "index.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("first", "second", "supplement", "first-export", "second-export", "extra"):
        parser.add_argument("--" + arg, type=Path, required=True)
    run(**vars(parser.parse_args()))
