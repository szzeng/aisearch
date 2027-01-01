"""Blinded T161 holdout. Reuse frozen scores, isolate the sampling key from the page."""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_t161 as trial
from tools.evaluation import auto_tags_v3 as v3
from tools.evaluation.auto_tags import check
from tools.evaluation.auto_tags_followup import fingerprint

PARENT = "3063c19889828bce94216cda"
SEED = 16102
STAGE = "V3-T161-R2"


def sample(valid, images, margins):
    rng = np.random.default_rng(SEED)
    word, blend = (margins >= 0).T
    outside = ~word & ~blend
    chosen = []

    def take(i, band):
        chosen.append((int(i), band))
        valid[i] = False
        valid[:] &= images @ images[i] < v3.SIMILARITY

    # A shared shuffle gives neither method priority in cross-method duplicate pairs.
    for i in rng.permutation(np.flatnonzero((word ^ blend) & valid)):
        if valid[i]:
            take(i, "仅原词" if word[i] else "仅混合")
    counts = Counter(b for _, b in chosen)
    for band in ("仅原词", "仅混合"):
        check(counts[band] >= 8, f"insufficient fresh examples for {band}")

    def draw(mask, band):
        n = 0
        for i in rng.permutation(np.flatnonzero(mask & valid)):
            if not valid[i]:
                continue
            take(i, band)
            n += 1
            if n == 8:
                break
        check(n >= 8, f"insufficient fresh examples for {band}")

    draw(word & blend, "共同入选")
    # Sample across the entire remaining outside pool before targeting near misses.
    draw(outside, "线外随机")
    remaining = np.flatnonzero(valid & outside)
    closest = remaining[np.argsort(-margins[remaining].max(axis=1), kind="stable")[:50]]
    near = np.zeros_like(valid)
    near[closest] = True
    draw(near, "线外临界")
    rng.shuffle(chosen)
    return chosen


def build(data, prior, images):
    links = data["links"]
    excluded = prior.union(links[i] for i, _, _ in data["tasks"])
    valid = trial.fresh(links, excluded, images)
    eligible = int(valid.sum())
    scores = np.array([[s[0][-1], s[4][-1]] for s in data["scores"]])
    cuts = [data["cuts"][m][-1] for m in (0, 4)]
    margins = scores - cuts
    word, blend = (margins >= 0).T
    check(word.sum() == blend.sum() == 216 and (word ^ blend).sum() == 36, "wrong frozen lines")
    chosen = sample(valid, images, margins)
    private = dict(
        parent=PARENT,
        seed=SEED,
        excluded=len(excluded),
        eligible=eligible,
        counts=dict(Counter(b for _, b in chosen)),
        mapping=[dict(photo=i + 1, band=b) for i, b in chosen],
    )
    # Only batch-local numbers and the selected thumbnail URLs go to the browser.
    page = dict(
        stage=STAGE,
        binding=fingerprint(private),
        links=[links[i] for i, _ in chosen],
        ids=[trial.KEY],
        names=[trial.LABEL],
        tips=[data["tips"][-1]],
        tasks=[[k, 0] for k in range(len(chosen))],
        random=[],
        methods=[],
        cuts=[],
    )
    page["key"] = fingerprint(page)
    return page, dict(dataset=page["key"], **private)


def run(root, a4, a5, first, second, t161):
    data = trial.frozen(t161, PARENT, "wrong T161 batch")
    with trial.verified_inputs(root, a4, a5, first, second) as (parent, prior, images, _):
        check(
            data["stage"] == "V3-T161"
            and data["parent"] == trial.PARENT
            and data["links"] == parent["links"]
            and data["ids"] == [*parent["ids"], trial.KEY]
            and data["names"] == [*parent["names"], trial.LABEL]
            and not data["random"]
            and len(data["tasks"]) == 32,
            "mismatched T161 inputs",
        )
        page, session = build(data, prior, images)
        body = pilot.render(page)
    folder = Path(tempfile.mkdtemp(prefix="v3-t161-r2-", dir=pilot.OUTPUT))
    pilot.write_new(folder / "session.json", json.dumps(session, ensure_ascii=False, indent=2))
    pilot.write_new(folder / "index.html", body)
    print(json.dumps({k: v for k, v in session.items() if k != "mapping"}, ensure_ascii=False))
    print(folder / "index.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("data-root", "a4", "a5", "first", "second", "t161"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    run(args.data_root, args.a4, args.a5, args.first, args.second, args.t161)
