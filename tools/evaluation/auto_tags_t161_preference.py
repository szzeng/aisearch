"""Offline T161 preference check on two frozen rounds. No fitting or publishing to the app."""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_t161 as trial
from tools.evaluation import auto_tags_t161_blind as blind
from tools.evaluation import auto_tags_t161_reasons as reasons
from tools.evaluation.auto_tags import check
from tools.evaluation.auto_tags_followup import fingerprint

REASONS = "3598b3ef3117996c169fb403"
PREF = "not_preferred"
KINDS = ("yes", PREF, "no_adult_woman", "unsure", "other_no")
METHODS = ("word", "contrast", "strong", "nearest", "positive", "negative")
BUDGET = 216


def reason_values(page, result):
    check(
        result["key"] == page["key"] == REASONS
        and result["stage"] == page["stage"] == reasons.STAGE
        and result["topicIds"] == page["ids"]
        and result["topics"] == page["names"]
        and result["counts"] == [13, 0]
        and result["cuts"] == result["methods"] == result["pictures"] == []
        and result["checks"] == {}
        and set(result["answers"]) == {str(k) for k in range(13)},
        "wrong reason export",
    )
    values = [result["answers"][str(i)] for i in range(13)]
    check(
        Counter(values) == {PREF: 7, "no_adult_woman": 1, "unsure": 5}
        and result["judgments"]
        == [dict(photo=i, topic=trial.LABEL, reason=v) for i, v in enumerate(values, 1)],
        "changed or mismatched reasons",
    )
    return values


def history(first, second, followup, one, two, extra):
    data = trial.frozen(first, blind.PARENT, "wrong T161 round")
    other = trial.frozen(second, reasons.SECOND, "wrong blind round")
    session = reasons.read_json(second / "session.json")
    exports = [reasons.read_json(p) for p in (one, two, extra)]
    page, mapping = reasons.build(data, other, session, *exports[:2])
    check(
        trial.frozen(followup, REASONS, "wrong reason page")
        == {k: v for k, v in page.items() if k != "key"}
        and reasons.read_json(followup / "session.json") == mapping,
        "changed followup mapping",
    )
    values = reason_values(page, exports[2])
    codes = {r["photo"] - 1: v for r, v in zip(mapping["mapping"], values, strict=True)}
    indices = [t[0] for t in data["tasks"]] + [r["photo"] - 1 for r in session["mapping"]]
    marks = [e["answers"][str(i)] for e in exports[:2] for i in range(len(e["answers"]))]
    labels = [
        "yes" if mark == "yes" else codes.get(i, "other_no")
        for i, mark in zip(indices, marks, strict=True)
    ]
    check(
        set(marks) == {"yes", "no"}
        and len(indices) == len(set(indices)) == 81
        and Counter(labels) == dict(zip(KINDS, (60, 7, 1, 5, 8), strict=True)),
        "unexpected labels",
    )
    return data, np.array(indices), np.array(labels), fingerprint(exports)


def standardized(values, active):
    ref = values[active]
    sd = float(ref.std())
    if sd < 1e-10:
        return np.zeros_like(values)
    return (values - ref.mean()) / sd


def fold(raw, sim, history_sim, labels, hold, limit):
    """Columns correspond to reviewed photos. No held label or its close neighbor can be used."""
    train = ~hold & (history_sim[hold].max(axis=0) < limit)
    pos = train & (labels == "yes")
    neg = train & (labels == PREF)
    check(pos.any() and neg.any(), "missing reference class")
    active = sim[:, pos | neg].max(axis=1) < limit
    check(active.any(), "no independent candidates")
    p, n = sim[:, pos], sim[:, neg]
    pm, nm = p.mean(axis=1), n.mean(axis=1)
    base = standardized(raw, active)
    gap = standardized(pm - nm, active)
    local = standardized(p.max(axis=1) - n.max(axis=1), active)
    predictions = np.array(
        [
            base,
            base + 0.25 * gap,
            base + 0.5 * gap,
            base + 0.25 * local,
            base + 0.25 * standardized(pm, active),
            base - 0.25 * standardized(nm, active),
        ]
    )
    return predictions, active, [int(pos.sum()), int(neg.sum())]


def select(scores, active, budget):
    """Input ordered by word score. Preserve frozen slots and original order for ties."""
    chosen = np.arange(len(scores)) < budget
    slots = int(chosen[active].sum())
    ids = np.flatnonzero(active)
    chosen[active] = False
    chosen[ids[np.argsort(-scores[ids], kind="stable")[:slots]]] = True
    return chosen


def comparison(raw, sim, hist, labels, where, hold, limit, budget):
    predictions, active, counts = fold(raw, sim, hist, labels, hold, limit)
    tested = hold & (where < len(raw))
    check(active[where[tested]].all(), "test example was frozen")
    result = {}
    for name, scores in zip(METHODS, predictions, strict=True):
        chosen = select(scores, active, budget)
        found = np.zeros(len(labels), dtype=bool)
        found[tested] = chosen[where[tested]]
        old = hold & (where < budget)
        result[name] = dict(
            hits=[int((found & (labels == k)).sum()) for k in KINDS],
            added=[int((found & ~old & (labels == k)).sum()) for k in KINDS],
            dropped=[int((old & ~found & (labels == k)).sum()) for k in KINDS],
            swaps=int(chosen[budget:].sum()),
            selected_questions=(np.flatnonzero(found) + 1).tolist(),
        )
    return dict(references=counts, active=int(active.sum()), methods=result)


def leave_pairs(raw, sim, hist, labels, where, limit):
    pos = np.flatnonzero(labels == "yes")
    neg = np.flatnonzero(labels == PREF)
    check(np.all(where[np.r_[pos, neg]] < len(raw)), "pair outside candidate pool")
    wins = np.zeros((len(neg), len(METHODS)))
    sizes = []
    for k, j in enumerate(neg):
        for i in pos:
            hold = np.zeros(len(labels), dtype=bool)
            hold[[i, j]] = True
            predictions, active, counts = fold(raw, sim, hist, labels, hold, limit)
            check(active[where[hold]].all(), "pair was frozen")
            sizes.append(counts)
            diff = predictions[:, where[i]] - predictions[:, where[j]]
            wins[k] += (diff > 0) + 0.5 * (diff == 0)
    return dict(
        pairs=len(sizes),
        minimum_references=np.min(sizes, axis=0).tolist(),
        wins=dict(zip(METHODS, wins.sum(axis=0).tolist(), strict=True)),
        by_negative=dict(zip(METHODS, wins.T.tolist(), strict=True)),
    )


def balanced_checks(raw, sim, hist, labels, where, limit, budget):
    """Sensitivity to small, unequal negative counts. These are not new independent trials."""
    rng = np.random.default_rng(16103)
    groups = int((labels == PREF).sum())
    runs = {name: [] for name in METHODS}
    for _ in range(20):
        partition = np.empty(len(labels), dtype=int)
        for kind in KINDS:
            ids = rng.permutation(np.flatnonzero(labels == kind))
            partition[ids] = np.arange(len(ids)) % groups
        folds = [
            comparison(raw, sim, hist, labels, where, partition == k, limit, budget)
            for k in range(groups)
        ]
        for name in METHODS:
            hits = [row["methods"][name]["hits"] for row in folds]
            runs[name].append(np.sum(hits, axis=0).tolist())
    return runs


def evaluate(images, word, indices, labels, rounds, budget=BUDGET):
    check(
        len(images) == len(word)
        and 0 < 2 * budget <= len(images) <= pilot.MAX_ITEMS
        and len(labels) == len(indices) == len(set(indices)) == len(rounds) <= 81
        and np.all((indices >= 0) & (indices < len(images)))
        and set(rounds) == {1, 2}
        and set(labels) <= set(KINDS)
        and np.isfinite(word).all()
        and np.isfinite(images).all()
        and np.allclose(np.linalg.norm(images, axis=1), 1, atol=1e-5),
        "invalid evaluation input",
    )
    order = np.argsort(-word, kind="stable")
    where = np.argsort(order)[indices]
    pool = order[: 2 * budget]
    raw = word[pool].astype(float)
    refs = images[indices].astype(float)
    sim = images[pool].astype(float) @ refs.T
    hist = refs @ refs.T
    neg = labels == PREF
    within = hist[np.ix_(neg, neg)]
    check(neg.sum() >= 2 and (labels == "yes").any(), "insufficient examples")
    pairs = within[np.triu_indices(len(within), 1)]
    nearest = hist[np.ix_(neg, labels == "yes")].max(axis=1)
    result = dict(
        classes=KINDS,
        budget=budget,
        pool=len(pool),
        negative_pairs=[float(np.median(pairs)), float(pairs.max())],
        negative_to_positive=nearest.tolist(),
        negative_ranks=(where[neg] + 1).tolist(),
        outside=Counter(labels[where >= len(pool)].tolist()),
        checks={},
    )
    for limit in (0.97, 0.90):
        result["checks"][str(limit)] = dict(
            rounds=[
                comparison(raw, sim, hist, labels, where, rounds == r, limit, budget)
                for r in (1, 2)
            ],
            pairwise=leave_pairs(raw, sim, hist, labels, where, limit),
            balanced=balanced_checks(raw, sim, hist, labels, where, limit, budget),
        )
    return result


def run(args):
    data, indices, labels, binding = history(
        args.t161, args.blind, args.reasons, args.one, args.two, args.extra
    )
    word = np.array([s[0][-1] for s in data["scores"]])
    with trial.verified_inputs(args.data_root, args.a4, args.a5, args.first, args.second) as inputs:
        parent, _, images, _ = inputs
        check(
            data["parent"] == trial.PARENT
            and data["links"] == parent["links"]
            and data["dimension"] == images.shape[1]
            and len(word) == len(images)
            and int((word >= data["cuts"][0][-1]).sum()) == BUDGET,
            "mismatched library or baseline",
        )
        rounds = np.repeat([1, 2], [32, 49])
        stats = evaluate(images, word, indices, labels, rounds)
        stats.update(exports=binding, stage=REASONS, shape=images.shape)
    body = json.dumps(stats, ensure_ascii=False, allow_nan=False, indent=2)
    folder = Path(tempfile.mkdtemp(prefix="v3-t161-preference-", dir=pilot.OUTPUT))
    pilot.write_new(folder / "results.json", body)
    print(folder / "results.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (
        "data-root",
        "a4",
        "a5",
        "first",
        "second",
        "t161",
        "blind",
        "reasons",
        "one",
        "two",
        "extra",
    ):
        parser.add_argument("--" + name, type=Path, required=True)
    run(parser.parse_args())
