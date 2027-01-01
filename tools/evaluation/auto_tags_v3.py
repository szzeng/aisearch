"""Local V3 calibration. Read the existing Qwen vectors, never the photo files."""

import argparse
import json
import re
import tempfile
import time
from pathlib import Path

import numpy as np

from tools.evaluation import auto_tags as pilot
from tools.evaluation.auto_tags import check
from tools.evaluation.auto_tags_followup import A4_KEY, fingerprint

# Difficult boundaries are sampled separately from ordinary high and edge examples.
PAIRS = (
    ("日出", "日落"),
    ("霞光", "云彩"),
    ("山景", "徒步登山"),
    ("海边", "湖泊"),
    ("街景", "公路"),
    ("城市", "建筑"),
    ("人像", "合影"),
    ("骑行", "自行车"),
    ("乐器", "演出"),
    ("动漫", "模型"),
)
SEED = 20270101
SIMILARITY = 0.97
A5_KEY = "4c82523418157a2079a4c9a8"


def vocabulary():
    rows = [
        line.split("|")
        for line in Path(__file__).with_suffix(".txt").read_text(encoding="utf8").splitlines()
    ]
    check(
        len(rows) == 65
        and all(
            len(r) == 6
            and all(r)
            and re.fullmatch("T[0-9]{3}", r[0])
            and re.fullmatch("[一-龥]+", r[1])
            for r in rows
        )
        and len({r[0] for r in rows}) == len({r[1] for r in rows}) == len(rows),
        "invalid V3 vocabulary",
    )
    return rows


def prior_links(a4, a5):
    excluded = set()
    for folder, expected, count, whole in [(a4, A4_KEY, 200, 50), (a5, A5_KEY, 80, 25)]:
        folder = folder.absolute()
        check(folder.parent == pilot.OUTPUT, "not a local pilot folder")
        path = pilot.safe(folder / "index.html")
        check(path.stat().st_size <= 16 * 2**20, "unexpected pilot size")
        html = path.read_text(encoding="utf8")
        old = json.loads(html.split("const D=", 1)[1].split(";\nconst $", 1)[0])
        key = old.pop("key")
        check(
            fingerprint(old) == key and len(old["tasks"]) == count and len(old["random"]) == whole,
            "prior batch verification failed",
        )
        check(
            key == expected
            and (expected == A4_KEY or (old["stage"] == "A5" and old["parent"] == A4_KEY)),
            "unexpected previous batch",
        )
        for i in [*old["random"], *(t[0] for t in old["tasks"])]:
            check(0 <= i < len(old["links"]) and old["links"][i], "invalid previous photo")
            excluded.add(old["links"][i])
    return excluded


def thresholds(scores):
    """A robust exploration line per method and label. Do not force rare labels to hit."""
    median = np.median(scores, axis=0)
    mad = np.median(np.abs(scores - median), axis=0)
    lines = np.maximum(median + 2.8 * 1.4826 * mad, np.percentile(scores, 90, axis=0))
    return np.minimum(np.rint(lines), scores.max(axis=0) + 1).astype(np.int32)


def sample(names, images, links, excluded, scores, cuts):
    rng = np.random.default_rng(SEED)
    valid = np.array([bool(url) for url in links])
    used = [k for k, url in enumerate(links) if url in excluded]
    check(len(used) == len(excluded) and len(used) > 0, "old thumbnails not bound to this corpus")
    valid[used] = False
    for start in range(0, len(used), 64):
        valid &= (images @ images[used[start : start + 64]].T).max(axis=1) < SIMILARITY
    eligible = int(valid.sum())
    tasks, whole = [], []

    def pick(order):
        for i in order:
            if valid[i]:
                valid[i] = False
                valid[:] &= images @ images[i] < SIMILARITY
                return int(i)
        raise ValueError("insufficient independent thumbnails")

    # Reserve the random photos before inspecting topic rankings.
    for i in rng.permutation(len(images)):
        if valid[i]:
            whole.append(pick([i]))
            if len(whole) == 30:
                break
    check(len(whole) == 30, "insufficient random photos")
    # Sample within the top eight and near the line separately for every label.
    for band in ("高分", "临界"):
        for j in rng.permutation(len(names)):
            s = scores[:, j]
            order = np.argsort(-s if band == "高分" else np.abs(s - cuts[j]), kind="stable")
            pool = order[valid[order]][:8]
            tasks.append([pick(rng.permutation(pool)), int(j), band])
    for left, right in PAIRS:
        a, b = names.index(left), names.index(right)
        joint = np.minimum(scores[:, a] - cuts[a], scores[:, b] - cuts[b])
        order = np.argsort(-joint, kind="stable")
        for j in (a, b):
            tasks.append([pick(order), j, "易混对照"])
    rng.shuffle(tasks)
    return tasks, whole, eligible


def distribution(names, scores, cuts):
    hits = (scores >= cuts).astype(np.int32)
    both = hits.T @ hits
    result = []
    for j, name in enumerate(names):
        n = int(both[j, j])
        overlaps = sorted(
            ((int(both[j, k]), other) for k, other in enumerate(names) if j != k and both[j, k]),
            reverse=True,
        )
        result.append(
            dict(
                name=name,
                candidates=n,
                below_30=n < 30,
                cut=int(cuts[j]),
                quantiles=np.rint(np.percentile(scores[:, j], [50, 90, 99, 100]))
                .astype(int)
                .tolist(),
                common=overlaps[:3],
            )
        )
    pairs = [[a, b, int(both[names.index(a), names.index(b)])] for a, b in PAIRS]
    return dict(topics=result, overlaps=pairs, no_candidates=int((hits.sum(axis=1) == 0).sum()))


def build(rows, profile, total, links, excluded, images, values, binding):
    scores = np.rint(values.clip(-1, 1) * pilot.SCALE).astype(np.int32)
    names = [r[1] for r in rows]
    cuts = thresholds(scores)
    tasks, whole, eligible = sample(names, images, links, excluded, scores[:, 2], cuts[2])
    stats = distribution(names, scores[:, 2], cuts[2])
    data = dict(
        stage="V3",
        binding=binding,
        names=names,
        ids=[r[0] for r in rows],
        tips=[r[-1] for r in rows],
        methods=pilot.METHODS,
        scale=pilot.SCALE,
        dimension=profile["dimension"],
        total=total,
        links=links,
        scores=scores.tolist(),
        cuts=cuts.tolist(),
        tasks=tasks,
        random=whole,
    )
    data["key"] = fingerprint(data)
    stats.update(eligible=eligible, previous=len(excluded))
    return data, stats


def run(root, a4, a5):
    root = root.absolute()
    cache = pilot.prepare(root)
    start = time.perf_counter()
    rows = vocabulary()
    excluded = prior_links(a4, a5)
    db = root / "catalog/catalog.db"
    before = pilot.signature(db)
    with pilot.snapshot(root, cache) as (profile, total, entries, dataset):
        version = dataset.version
        table = root / "vectors" / (pilot._table_name(profile["generation_id"]) + ".lance")
        manifest = pilot.latest(table)
        check(manifest[0] == version, "vector version changed")
        ids = sorted(entries)
        offsets = {i: k for k, i in enumerate(ids)}
        urls = pilot.thumbnails(root, entries)
        links = [urls.get(i) for i in ids]
        check(len(urls) == len(set(urls.values())), "duplicate thumbnail")
        images = np.empty((len(ids), profile["dimension"]), dtype=np.float32)
        for group, block in pilot.batches(dataset, profile, entries):
            images[[offsets[i] for i in group]] = block
    ready = time.perf_counter()
    text, prompts, runtime = pilot.encode(root, profile, [r[1:5] for r in rows])
    encoded = time.perf_counter()
    values = np.concatenate(
        [pilot.score(images[i : i + pilot.BATCH], text) for i in range(0, len(images), pilot.BATCH)]
    )
    check(np.isfinite(values).all(), "invalid scores")
    scored = time.perf_counter()
    binding = fingerprint([profile, version, entries, prompts, SEED, SIMILARITY])
    data, stats = build(rows, profile, total, links, excluded, images, values, binding)
    body = pilot.render(data)
    pilot.quiet(db)
    check(
        pilot.signature(db) == before
        and pilot.latest(table) == manifest
        and pilot.thumbnails(root, entries) == urls,
        "changed inputs",
    )
    summary = dict(
        runtime,
        photos=total,
        confirmed=len(ids),
        thumbnails=len(urls),
        dataset=data["key"],
        dimension=profile["dimension"],
        version=version,
        topics=len(rows),
        quick=len(data["tasks"]),
        random=len(data["random"]),
        eligible=stats["eligible"],
        weak=sum(t["below_30"] for t in stats["topics"]),
        snapshot_and_read_s=round(ready - start, 3),
        load_and_encode_s=round(encoded - ready, 3),
        score_s=round(scored - encoded, 3),
        render_and_sample_s=round(time.perf_counter() - scored, 3),
    )
    folder = Path(tempfile.mkdtemp(prefix="v3-", dir=pilot.OUTPUT))
    session = dict(metrics=summary, profile=profile, prompts=prompts, stats=stats)
    pilot.write_new(folder / "session.json", json.dumps(session, ensure_ascii=False, indent=2))
    pilot.write_new(folder / "index.html", body)
    print(json.dumps(summary))
    print(folder / "index.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("data-root", "a4", "a5"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    run(args.data_root, args.a4, args.a5)
