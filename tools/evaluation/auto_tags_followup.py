"""A5 local follow-up. Use python -m tools.evaluation.auto_tags_followup."""

import argparse
import hashlib
import json
import random
import tempfile
import time
from pathlib import Path

import numpy as np

from tools.evaluation import auto_tags as pilot
from tools.evaluation.auto_tags import check

# Frozen A4 exploratory settings for this one personal trial, never production defaults.
A4_KEY = "9e7684ac06641c9ed5520a32"
CUTS = {"海边": 36000, "日落": 40000, "雪景": 35500, "猫": 30700, "花卉": 31500, "美食": 27200}
SCENES = {
    "建筑": [
        "画面中能看到房屋、楼房或建筑物，即使在远处或人物身后",
        "有街道和房子的城市或村镇生活照片",
        "旅行风景里出现高楼、民居、屋顶或建筑群",
    ],
    "山景": [
        "远处能看见起伏的山峦或山脊线",
        "照片背景有山坡、山峰或山谷",
        "人物、道路或水面后方有连绵的山",
    ],
    "河流": [
        "穿过城镇的河道与河岸",
        "画面里有河水和两旁岸线，远处有桥或楼房",
        "自然风景中的江河溪流和沿岸景色",
    ],
}
FRACTIONS = {"建筑": 0.08, "山景": 0.04, "河流": 0.03}
SEED = 20261231


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:24]


def verify(data, results):
    check(
        data["key"] == results["key"] == A4_KEY
        and fingerprint({k: v for k, v in data.items() if k != "key"}) == A4_KEY,
        "wrong A4 batch",
    )
    check(
        results["topics"] == data["names"] == [r[0] for r in pilot.topics()]
        and results["methods"] == data["methods"] == pilot.METHODS
        and results["cuts"] == data["cuts"]
        and data["scale"] == pilot.SCALE,
        "changed A4 settings",
    )
    check(
        len(results["answers"]) == len(results["judgments"]) == len(data["tasks"]) == 200
        and len(results["checks"]) == len(results["pictures"]) == len(data["random"]) == 50,
        "incomplete A4",
    )
    for k, (i, j, b) in enumerate(data["tasks"]):
        ans = results["answers"][str(k)]
        check(
            ans in ("yes", "no")
            and results["judgments"][k]
            == dict(photo=i + 1, topic=data["names"][j], band=b, answer=ans),
            "wrong blind item",
        )
    for k, i in enumerate(data["random"]):
        review = results["checks"][str(k)]
        check(
            review["done"] is True
            and not review.get("unknown")
            and results["pictures"][k] == dict(photo=i + 1, review=review),
            "wrong review item",
        )
        tags = review["tags"]
        check(
            all(
                j in {str(x) for x in range(len(data["names"]))} and v in ("yes", "no")
                for j, v in tags.items()
            )
            and all(
                str(j) in tags
                for j, c in enumerate(data["cuts"][2])
                if data["scores"][i][2][j] >= c
            ),
            "invalid review tags",
        )


def load_a4(folder, answers):
    # Parse JSON only. No evaluation of HTML or navigation to file URLs.
    html = pilot.safe(folder / "index.html").read_text(encoding="utf8")
    data = json.loads(html.split("const D=", 1)[1].split(";\nconst $", 1)[0])
    results = json.loads(pilot.safe(answers).read_text(encoding="utf-8-sig"))
    verify(data, results)
    info = json.loads(pilot.safe(folder / "session.json").read_text(encoding="utf8"))["metrics"]
    check(info["dataset"] == data["key"], "mismatched session")
    return data, results, info


def hits(labeled, flags):
    return sum(bool(flags[i]) for i in labeled)


def top_mask(scores, depth):
    # Ties are broken by frozen A4 row order, just as in the local result browser.
    selected = np.zeros(len(scores), dtype=bool)
    selected[np.argsort(-scores, kind="stable")[:depth]] = True
    return selected


def scene_depth(name, previous):
    return max(int(previous.sum()), round(len(previous) * FRACTIONS[name]), 1)


def propose(data, results, scene_scores):
    """Use the better of the original and contextual cosine. Audit equal-depth ranks too."""
    names = data["names"]
    old = np.asarray(data["scores"], dtype=np.int32)[:, 2, :]
    trial = old.copy()
    cuts = np.array(data["cuts"][2])
    metrics = {}
    for name, cut in CUTS.items():
        j = names.index(name)
        check(old[:, j].min() <= cut <= old[:, j].max() + 1, "trial cut outside observed range")
        cuts[j] = cut
    for col, name in enumerate(SCENES):
        j = names.index(name)
        candidate = scene_scores[:, col]
        trial[:, j] = np.maximum(old[:, j], candidate)
        k = scene_depth(name, old[:, j] >= cuts[j])
        cuts[j] = np.sort(trial[:, j])[-k]
        pos = [
            r["photo"] - 1 for r in results["pictures"] if r["review"]["tags"].get(str(j)) == "yes"
        ]
        metrics[name] = {
            "depth": k,
            "known": len(pos),
            "old_equal": hits(pos, top_mask(old[:, j], k)),
            "context_equal": hits(pos, top_mask(candidate, k)),
            "combined_equal": hits(pos, top_mask(trial[:, j], k)),
            "combined": hits(pos, trial[:, j] >= cuts[j]),
        }
    j = names.index("截图")
    cuts[j] = int(old[:, j].max()) + 1
    return trial, cuts, metrics


def fresh_samples(data, old, trial, cuts, images):
    """One photo per question. Reserve random checks first and use no old photo."""
    rng = random.Random(SEED)
    names = data["names"]
    used = sorted({i for i, _, _ in data["tasks"]} | set(data["random"]))
    eligible = np.array([bool(link) for link in data["links"]])
    eligible[used] = False
    reference = images[used].T
    for start in range(0, len(images), pilot.BATCH):
        block = images[start : start + pilot.BATCH]
        eligible[start : start + len(block)] &= (block @ reference).max(axis=1) < 0.97
    initial = int(eligible.sum())
    check(initial >= 105, "too few fresh evaluation items")

    def take(i):
        eligible[i] = False
        eligible[(images @ images[i]) >= 0.97] = False

    whole = []
    for i in rng.sample(np.flatnonzero(eligible).tolist(), initial):
        if eligible[i]:
            whole.append(i)
            take(i)
            if len(whole) == 25:
                break
    check(len(whole) == 25, "insufficient independent random images")
    tasks = []

    def choose(j, mask, n, band):
        pool = np.flatnonzero(eligible & mask).tolist()
        rng.shuffle(pool)
        taken = 0
        for i in pool:
            if taken == n:
                break
            if eligible[i]:
                tasks.append([i, j, band])
                take(i)
                taken += 1
        return n - taken

    # Prefer scarce changes first. Fill shortfalls with new boundary controls, explicitly marked.
    for name in [*CUTS, "截图", *SCENES]:
        j = names.index(name)
        pre = old[:, j] >= data["cuts"][2][j]
        post = trial[:, j] >= cuts[j]
        n = 12 if name in SCENES else 8 if name == "截图" else 6
        if name in SCENES:
            depth = scene_depth(name, pre)
            same_depth = top_mask(old[:, j], depth)
            new_depth = top_mask(trial[:, j], depth)
            left = choose(j, new_depth & ~same_depth, 5, "trial-only-equal-depth")
            left += choose(j, same_depth & ~new_depth, 5, "old-only-equal-depth")
            left += choose(j, post & ~pre, 2, "expanded")
        elif name == "截图":
            left = choose(j, pre, n, "disabled-diagnostic")
        else:
            left = choose(j, pre ^ post, n, "added" if cuts[j] < data["cuts"][2][j] else "removed")
        if left:
            ranked = np.argsort(np.abs(trial[:, j] - cuts[j]), kind="stable")
            for i in ranked:
                if eligible[i]:
                    tasks.append([int(i), j, "boundary-control"])
                    take(int(i))
                    left -= 1
                    if not left:
                        break
        check(not left, "not enough unused boundary items")
    rng.shuffle(tasks)
    return tasks, whole, initial


def followup(data, results, scene_scores, images):
    trial, cuts, metrics = propose(data, results, scene_scores)
    old = np.asarray(data["scores"], dtype=np.int32)
    tasks, whole, eligible = fresh_samples(data, old[:, 2], trial, cuts, images)
    output = {k: data[k] for k in ("names", "scale", "dimension", "total", "links")}
    output.update(
        stage="A5",
        parent=data["key"],
        methods=[*pilot.METHODS, "A5 试验"],
        scores=np.concatenate([old, trial[:, None, :]], axis=1).tolist(),
        cuts=[*data["cuts"], cuts.tolist()],
        tasks=tasks,
        random=whole,
    )
    output["key"] = fingerprint(output)
    changes = {}
    for name in (*CUTS, *SCENES, "截图"):
        j = data["names"].index(name)
        pre = old[:, 2, j] >= data["cuts"][2][j]
        post = trial[:, j] >= cuts[j]
        changes[name] = dict(
            before=int(pre.sum()),
            after=int(post.sum()),
            cut=int(cuts[j]),
            added=int((post & ~pre).sum()),
            removed=int((pre & ~post).sum()),
        )
    return output, dict(scenes=metrics, changes=changes, eligible=eligible)


def run(root, folder, answers):
    cache = pilot.prepare(root)
    data, results, info = load_a4(folder, answers)
    before = pilot.signature(root / "catalog/catalog.db")
    start = time.perf_counter()
    with pilot.snapshot(root, cache) as (profile, total, entries, dataset):
        check(dataset.version == info["lance_version"], "A4 vector version changed")
        ids = sorted(entries)
        links = pilot.thumbnails(root, entries)
        check(
            profile["space_id"] == info["space"]
            and profile["dimension"] == data["dimension"]
            and total == data["total"]
            and [links.get(i) for i in ids] == data["links"],
            "A4 corpus or space changed",
        )
        offsets = {i: k for k, i in enumerate(ids)}
        # A single bounded working matrix (<= 10k photos), no persistent image embeddings.
        images = np.empty((len(ids), profile["dimension"]), dtype=np.float32)
        for group, block in pilot.batches(dataset, profile, entries):
            images[[offsets[i] for i in group]] = block
        text, prompts, runtime = pilot.encode(
            root, profile, [[n, *phrases] for n, phrases in SCENES.items()]
        )
        scored = pilot.score(images, text)
        # The shared single-word anchors must reproduce the A4 baseline.
        anchors = np.asarray(data["scores"])[:, 0, [data["names"].index(n) for n in SCENES]]
        check(
            np.max(np.abs(anchors / pilot.SCALE - scored[:, 0])) < 0.001, "keyword scores drifted"
        )
        scenes = np.rint(scored[:, 2].clip(-1, 1) * pilot.SCALE).astype(np.int32)
        page, metrics = followup(data, results, scenes, images)
        metrics.update(
            runtime, space=profile["space_id"], version=dataset.version, dataset=page["key"]
        )
    body = pilot.render(page)
    pilot.quiet(root / "catalog/catalog.db")
    check(before == pilot.signature(root / "catalog/catalog.db"), "catalog changed")
    metrics["elapsed_s"] = round(time.perf_counter() - start, 3)
    directory = Path(tempfile.mkdtemp(prefix="followup-", dir=pilot.OUTPUT))
    pilot.write_new(
        directory / "session.json",
        json.dumps(dict(metrics=metrics, prompts=prompts), ensure_ascii=False, indent=2),
    )
    pilot.write_new(directory / "index.html", body)
    print(json.dumps(metrics, ensure_ascii=False))
    print(directory / "index.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("data-root", "a4", "answers"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    run(args.data_root.absolute(), args.a4.absolute(), args.answers.absolute())
