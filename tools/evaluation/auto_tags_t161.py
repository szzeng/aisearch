"""Independent photo-level T161 calibration. No writes to the library or prior sessions."""

import argparse
import json
import tempfile
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_v3 as v3
from tools.evaluation import auto_tags_v3_round2 as r2
from tools.evaluation.auto_tags import check
from tools.evaluation.auto_tags_followup import fingerprint

PARENT = "62427b6037629067fb2a6841"
LABEL = "美女"
KEY = "T161"
PROMPTS = [
    LABEL,
    "照片中有好看漂亮的成年女性",
    "生活或旅行中拍到的漂亮成年女性，面容清晰可辨",
    "画面中有容貌出众的成年女性，单人或与他人同框",
]
TIP = "按你的审美，画面中有你觉得好看、漂亮的成年女性就选「有」，不要求是照片主角。只看真人，无法判断选「不确定」。"
SEED = 161


def frozen(folder, expected, error):
    folder = folder.absolute()
    check(folder.parent == pilot.OUTPUT, "not a pilot folder")
    page = pilot.safe(folder / "index.html")
    check(page.stat().st_size <= 16 * 2**20, "unexpected page size")
    data = json.loads(
        page.read_text(encoding="utf8").split("const D=", 1)[1].split(";\nconst $", 1)[0]
    )
    check(data.pop("key") == expected == fingerprint(data), error)
    return data


def previous(folder, first):
    data = frozen(folder, PARENT, "wrong second round")
    check(
        data["parent"] == r2.PARENT
        and data["stage"] == "V3-R2"
        and all(data[k] == first[k] for k in ("links", "names", "ids", "total", "dimension")),
        "first and second rounds differ",
    )
    return data


def fresh(links, excluded, images):
    used = [i for i, url in enumerate(links) if url in excluded]
    check(0 < len(used) == len(excluded), "prior examples not bound")
    valid = np.array([bool(link) for link in links])
    valid[used] = False
    for start in range(0, len(used), 64):
        valid &= (images @ images[used[start : start + 64]].T).max(axis=1) < v3.SIMILARITY
    return valid


def questions(links, excluded, images, scores, cuts, portrait):
    # Disjoint strata: sample outside portraits first, then high, method disagreement and edge.
    rng = np.random.default_rng(SEED)
    valid = fresh(links, excluded, images)
    eligible = int(valid.sum())
    chosen = []

    def take(order, count, band):
        for i in order:
            if valid[i]:
                chosen.append((int(i), band))
                valid[i] = False
                valid[:] &= images @ images[i] < v3.SIMILARITY
                count -= 1
                if not count:
                    break
        check(count == 0, f"insufficient fresh examples for {band}")

    order = np.argsort(-scores[:, 4], kind="stable")
    outside = order[valid[order] & ~portrait[order]]
    take(rng.permutation(outside[:32]), 8, "人像以外")
    take(rng.permutation(order[valid[order]][:24]), 12, "前排")
    diff = np.flatnonzero((scores[:, 0] >= cuts[0]) != (scores[:, 2] >= cuts[2]))
    take(rng.permutation(diff), 6, "方法分歧")
    take(np.argsort(np.abs(scores[:, 4] - cuts[4]), kind="stable"), 6, "临界")
    check(len(chosen) == 32, "insufficient fresh examples")
    rng.shuffle(chosen)
    return chosen, eligible


def build(parent, prior, images, values):
    check(KEY not in parent["ids"] and LABEL not in parent["names"], "duplicate label")
    check(values.shape == (len(images), 4) and np.isfinite(values).all(), "invalid scores")
    # The last method is a blend only for the appended column. Other scores are frozen.
    combined = 0.3 * values[:, 0] + 0.7 * values[:, 2]
    scores = np.rint(np.column_stack((values, combined)).clip(-1, 1) * pilot.SCALE).astype(np.int32)
    depth = max(1, round(len(images) * 0.05))
    cuts = [r2.line_at(column, depth) for column in scores.T]
    j = parent["names"].index("人像")
    portrait = np.asarray([s[4][j] >= parent["cuts"][4][j] for s in parent["scores"]])
    chosen, eligible = questions(parent["links"], prior, images, scores, cuts, portrait)
    new = {k: parent[k] for k in ("scale", "total", "dimension", "links", "gate", "deferred")}
    new.update(
        stage="V3-T161",
        parent=PARENT,
        ids=[*parent["ids"], KEY],
        names=[*parent["names"], LABEL],
        tips=[*parent["tips"], TIP],
        methods=[*parent["methods"][:4], "当前试验"],
        scores=[
            [[*row, int(x)] for row, x in zip(old, col, strict=True)]
            for old, col in zip(parent["scores"], scores, strict=True)
        ],
        cuts=[[*row, c] for row, c in zip(parent["cuts"], cuts, strict=True)],
        tasks=[[i, len(parent["names"]), band] for i, band in chosen],
        random=[],
        prompts=PROMPTS,
        seed=SEED,
    )
    new["key"] = fingerprint(new)
    hits = scores[:, 4] >= cuts[4]
    return new, dict(
        eligible=eligible,
        excluded=len(prior),
        candidates=int(hits.sum()),
        outside_portrait=int((hits & ~portrait).sum()),
        questions=len(chosen),
    )


@contextmanager
def verified_inputs(root, a4, a5, first, second):
    root = root.absolute()
    cache = pilot.prepare(root)
    base, session = r2.baseline(first)
    parent = previous(second, base)
    prior = v3.prior_links(a4, a5)
    for stage in (base, parent):
        prior.update(stage["links"][i] for i in [*stage["random"], *(t[0] for t in stage["tasks"])])
    db = root / "catalog/catalog.db"
    before = pilot.signature(db)
    with pilot.snapshot(root, cache) as (profile, total, entries, dataset):
        table = root / "vectors" / (pilot._table_name(profile["generation_id"]) + ".lance")
        manifest = pilot.latest(table)
        check(
            manifest[0] == dataset.version == session["metrics"]["version"],
            "vector version changed",
        )
        ids = sorted(entries)
        urls = pilot.thumbnails(root, entries)
        r2.check_binding(
            base, session, profile, dataset.version, entries, total, [urls.get(i) for i in ids]
        )
        images = np.empty((len(ids), profile["dimension"]), dtype=np.float32)
        offsets = {i: k for k, i in enumerate(ids)}
        for group, block in pilot.batches(dataset, profile, entries):
            images[[offsets[i] for i in group]] = block
    yield parent, prior, images, profile
    pilot.quiet(db)
    check(
        pilot.signature(db) == before
        and pilot.latest(table) == manifest
        and pilot.thumbnails(root, entries) == urls,
        "inputs changed",
    )


def run(root, a4, a5, first, second):
    with verified_inputs(root, a4, a5, first, second) as (parent, prior, images, profile):
        text, prompts, metrics = pilot.encode(root.absolute(), profile, [PROMPTS])
        values = np.concatenate(
            [
                pilot.score(images[i : i + pilot.BATCH], text)[:, :, 0]
                for i in range(0, len(images), pilot.BATCH)
            ]
        )
        result, stats = build(parent, prior, images, values)
        body = pilot.render(result)
    metrics.update(stats, dataset=result["key"], parent=PARENT, confirmed=len(images))
    folder = Path(tempfile.mkdtemp(prefix="v3-t161-", dir=pilot.OUTPUT))
    pilot.write_new(
        folder / "session.json",
        json.dumps(dict(metrics=metrics, prompts=prompts), ensure_ascii=False, indent=2),
    )
    pilot.write_new(folder / "index.html", body)
    print(json.dumps(metrics))
    print(folder / "index.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("data-root", "a4", "a5", "first", "second"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    run(args.data_root, args.a4, args.a5, args.first, args.second)
