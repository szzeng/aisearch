"""V3 round 3: ask only about missing R2 recommendations on previously reviewed random photos."""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_t161 as trial
from tools.evaluation import auto_tags_v3_round2 as r2
from tools.evaluation.auto_tags import check
from tools.evaluation.auto_tags_followup import fingerprint
from tools.evaluation.auto_tags_t161_reasons import read_json

STAGE = "V3-R3-CHECK"
EXPECTED = {"T030": 4, "T061": 2, "T152": 2, "T063": 1}
MARKS = {"yes", "no", "unsure"}


def candidates(page, i, method):
    gates = page.get("gate", {})
    return {
        j
        for j, cut in enumerate(page["cuts"][method])
        if page["scores"][i][method][j] >= cut and (str(j) not in gates or i in gates[str(j)])
    }


def reviews(page, result, key, method):
    n, m = len(page["tasks"]), len(page["random"])
    check(
        result["key"] == key
        and result["stage"] == page["stage"]
        and result["topics"] == page["names"]
        and result["topicIds"] == page["ids"]
        and result["methods"] == page["methods"]
        and result["cuts"] == page["cuts"]
        and result["counts"] == [n, m]
        and set(result["answers"]) == {str(k) for k in range(n)}
        and set(result["checks"]) == {str(k) for k in range(m)}
        and len(result["judgments"]) == n
        and len(result["pictures"]) == m,
        "wrong or incomplete V3 export",
    )
    for k, (i, j, band) in enumerate(page["tasks"]):
        mark = result["answers"][str(k)]
        check(
            mark in MARKS
            and result["judgments"][k]
            == dict(photo=i + 1, topic=page["names"][j], band=band, answer=mark),
            "mismatched individual answer",
        )
    valid = {str(j) for j in range(len(page["ids"]))}
    for k, i in enumerate(page["random"]):
        review = result["checks"][str(k)]
        tags = review["tags"]
        check(
            result["pictures"][k] == dict(photo=i + 1, review=review)
            and review["done"] is True
            and review["revealed"] is True
            and not review.get("unknown")
            and isinstance(tags, dict)
            and set(tags) <= valid
            and set(tags.values()) <= MARKS
            and all(str(j) in tags for j in candidates(page, i, method)),
            "invalid or incomplete whole-photo review",
        )
        yield i, tags


def build(first, second, one, two):
    seen = set()
    pending = []
    count = 0
    for page, export, key, method in ((first, one, r2.PARENT, 2), (second, two, trial.PARENT, 4)):
        for i, tags in reviews(page, export, key, method):
            check(i not in seen, "duplicate random photo")
            seen.add(i)
            hits = candidates(second, i, 4)
            count += len(hits)
            for j in sorted(hits):
                if str(j) not in tags:
                    check(page is first, "unexpected second round omission")
                    pending.append((i, j))
    check(len(seen) == 42 and count == 68, "changed review population")
    check(Counter(second["ids"][j] for i, j in pending) == EXPECTED, "changed pending topics")
    photos = list(dict.fromkeys(i for i, j in pending))
    links = [second["links"][i] for i in photos]
    check(len(photos) == len(set(links)) == 7 and all(links), "wrong thumbnail set")
    topics = sorted({j for _, j in pending})
    private = dict(
        parents=[r2.PARENT, trial.PARENT],
        mapping=[dict(photo=i + 1, topicId=second["ids"][j]) for i, j in pending],
    )
    data = dict(
        stage=STAGE,
        binding=fingerprint(private),
        links=links,
        tasks=[[photos.index(i), topics.index(j)] for i, j in pending],
        random=[],
        methods=[],
        cuts=[],
        **{key: [second[key][j] for j in topics] for key in ("ids", "names", "tips")},
    )
    data["key"] = fingerprint(data)
    return data, dict(dataset=data["key"], **private)


def run(first, second, first_export, second_export):
    base, _ = r2.baseline(first)
    current = trial.previous(second, base)
    data, session = build(base, current, read_json(first_export), read_json(second_export))
    body = pilot.render(data)
    pilot.safe(pilot.OUTPUT, directory=True)
    folder = Path(tempfile.mkdtemp(prefix="v3-r3-check-", dir=pilot.OUTPUT))
    pilot.write_new(folder / "session.json", json.dumps(session, ensure_ascii=False, indent=2))
    pilot.write_new(folder / "index.html", body)
    print(data["key"], len(data["links"]), len(data["tasks"]), folder / "index.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("first", "second", "first-export", "second-export"):
        parser.add_argument("--" + arg, type=Path, required=True)
    run(**vars(parser.parse_args()))
