"""Targeted, local-only comparison against the frozen V3 calibration batch."""

import argparse
import json
import tempfile
import time
from pathlib import Path

import numpy as np

from photo_search.face import contract as face
from photo_search.geo.extract import GPS_PROCESSOR_ID
from photo_search.taken_time.contract import RULES_VERSION, RULES_VERSION_KEY
from tools.evaluation import auto_tags as pilot
from tools.evaluation import auto_tags_v3 as v3
from tools.evaluation.auto_tags import check
from tools.evaluation.auto_tags_followup import fingerprint

PARENT = "3c812624e71191fd7cdfdf27"
SEED = 20270102
PROMPTS = {
    "人像": [
        "真人在旅行途中留影，人物是主要拍摄对象",
        "日常生活中拍摄的人物半身或全身照片",
        "风景中的人物写真，侧脸、背影或逆光人像",
    ],
    "建筑": [
        "旅行照片里有看得清窗户和外墙的楼房",
        "山水或人物后面有清晰的建筑物和屋顶",
        "沿途拍到的居民楼、街边房屋或地标建筑",
    ],
    "山景": [
        "照片远处的地平线是连绵的山脊",
        "画面背景里有山坡、山峰或起伏的青山",
        "路边或水面后方可见层层远山",
    ],
    "城市": [
        "视野中有成片城区、楼群和城市道路",
        "在城市里随手拍的沿街环境和楼房",
        "远处可以看见城市轮廓和密集建筑",
    ],
    "街景": [
        "走在街道上随手拍到的城市生活环境",
        "从人行道上望向沿街店铺和楼房",
        "街边行人、路口和两侧街巷的日常照片",
    ],
    "骑行": [
        "有人正坐在自行车上用脚踩踏板",
        "道路上骑自行车的人双手握着车把",
        "骑手正在骑着单车前行的户外照片",
    ],
    "露营": [
        "野外扎营的帐篷和营地设施",
        "露营天幕下有折叠桌椅和露营装备",
        "户外营地里搭好的露营帐篷",
    ],
    "低空日轮": [
        "太阳圆盘紧贴远处的地平线",
        "山脊或海平面上方可见一轮低悬的太阳",
        "日轮从天际线露出一部分的照片",
    ],
}
# Trial retrieval budgets only, never the number of true positives.
WIDER = {"人像": 0.06, "建筑": 0.05, "山景": 0.07, "城市": 0.13, "街景": 0.04}
SHIFT = {"乐器": 2000, "演出": 2000, "霞光": 2000, "海边": -5000}
DEFER = "彩虹 瀑布 票据 二维码 生日 婚礼 游戏 截图".split()
SUN = ("日出", "日落")
STABLE = ("云彩", "夜景", "徒步登山", "花卉")


def baseline(folder):
    folder = folder.absolute()
    check(folder.parent == pilot.OUTPUT, "not a pilot folder")
    path = pilot.safe(folder / "index.html")
    check(path.stat().st_size <= 16 * 2**20, "unexpected baseline size")
    text = path.read_text(encoding="utf8")
    data = json.loads(text.split("const D=", 1)[1].split(";\nconst $", 1)[0])
    key = data.pop("key")
    check(key == PARENT == fingerprint(data), "wrong or modified V3 batch")
    rows = v3.vocabulary()
    check(
        data["stage"] == "V3"
        and data["ids"] == [r[0] for r in rows]
        and data["names"] == [r[1] for r in rows],
        "vocabulary changed",
    )
    path = pilot.safe(folder / "session.json")
    check(path.stat().st_size <= 2**20, "unexpected session size")
    session = json.loads(path.read_text(encoding="utf8"))
    check(session["metrics"]["dataset"] == PARENT, "wrong V3 session")
    return data, session


def check_binding(data, session, profile, version, entries, total, links):
    binding = fingerprint([profile, version, entries, session["prompts"], v3.SEED, v3.SIMILARITY])
    check(
        binding == data["binding"]
        and session["profile"] == profile
        and data["total"] == total
        and data["links"] == links,
        "V3 input changed",
    )


def daylight(civil_ms, offset, longitude):
    """Conservative coarse windows only. Require both clock and local mean solar time."""
    if civil_ms is None or offset is None or longitude is None or not -180 <= longitude <= 180:
        return 0
    civil = (civil_ms % 86400000) / 3600000
    solar = (civil - offset / 60 + longitude / 15) % 24
    for flag, low, high in ((1, 4, 9), (2, 15.5, 21)):
        if low <= civil < high and low <= solar < high:
            return flag
    return 0


def evidence(db, ids):
    # Only existence of a reliable detection and a coarse time band leave this function.
    faces = np.zeros(len(ids), dtype=bool)
    periods = np.zeros(len(ids), dtype=np.int8)
    rule = db.execute("SELECT value FROM metadata WHERE key=?", (RULES_VERSION_KEY,)).fetchone()
    time_ok = rule and rule[0] == str(RULES_VERSION)
    for start in range(0, len(ids), pilot.BATCH):
        part = ids[start : start + pilot.BATCH]
        offsets = {i: start + k for k, i in enumerate(part)}
        marks = ",".join("?" for _ in part)
        for (i,) in db.execute(
            f"""
            SELECT a.asset_id FROM assets a WHERE a.asset_id IN ({marks}) AND EXISTS(
            SELECT 1 FROM faces f JOIN artifacts ar ON ar.artifact_id=f.artifact_id
            WHERE f.asset_id=a.asset_id AND f.input_revision=a.sha256 AND ar.input_revision=a.sha256
            AND ar.processor_id=? AND ar.lifecycle_state='PUBLISHED' AND ar.artifact_type='structured'
            AND f.det_score>=0.8 AND f.face_pixels>=48 AND f.quality_state='OK'
            AND ((f.spec_revision=? AND ar.artifact_revision=?)
            OR (f.spec_revision=? AND ar.artifact_revision=?)))""",
            (
                *part,
                face.FACE_PROCESSOR_ID,
                face.FACE_SPEC_REVISION,
                face.FACE_ARTIFACT_REVISION,
                face.FACE_DETAIL_SPEC_REVISION,
                face.FACE_DETAIL_ARTIFACT_REVISION,
            ),
        ):
            faces[offsets[i]] = True
        if time_ok:
            for i, civil, offset, longitude in db.execute(
                f"""
                SELECT a.asset_id,m.taken_at_sort,m.timezone_offset,g.longitude FROM assets a
                JOIN asset_metadata m USING(asset_id) JOIN asset_geo_facts g USING(asset_id)
                WHERE a.asset_id IN ({marks}) AND m.time_source='EXIF_ORIGINAL'
                AND m.time_confidence='HIGH' AND g.input_revision=a.sha256 AND g.status='VALID'
                AND g.source='EXIF_GPS' AND g.processor_id=?""",
                (*part, GPS_PROCESSOR_ID),
            ):
                periods[offsets[i]] = daylight(civil, offset, longitude)
    return faces, periods


def line_at(scores, depth):
    if depth < 1:
        return int(scores.max()) + 1
    return int(np.sort(scores)[-min(depth, len(scores))])


def propose(names, old, cuts, fresh, faces, periods):
    trial = old.copy()
    lines = cuts.copy()
    allowed = np.ones_like(old, dtype=bool)
    equal = {}
    for name in (*WIDER, "骑行", "露营"):
        j = names.index(name)
        depth = int(np.sum(old[:, j] >= cuts[j]))
        blend = 0.4 * old[:, j] + 0.6 * fresh[name]
        if name == "人像":
            blend += 2500 * faces
        trial[:, j] = np.rint(blend).clip(-pilot.SCALE, pilot.SCALE).astype(np.int32)
        # Count rank changes separately from widening the retrieval budget.
        order = np.argsort(-trial[:, j], kind="stable")
        text_order = np.argsort(-fresh[name], kind="stable")
        equal[name] = dict(
            prompt_only=int(np.sum(old[text_order[:depth], j] < cuts[j])),
            intermediate=int(np.sum(old[order[:depth], j] < cuts[j])),
        )
        if name in WIDER:
            lines[j] = line_at(trial[:, j], max(depth, round(len(old) * WIDER[name])))
        else:
            # A stronger activity prompt must agree with the tightened original score.
            margin = 5000 if name == "骑行" else 3000
            trial[:, j] = np.minimum(
                old[:, j] - cuts[j] - margin, trial[:, j] - line_at(trial[:, j], depth)
            ).clip(-pilot.SCALE, pilot.SCALE)
            lines[j] = 0
    # Use only first-round signals, never feed new hits back into another label.
    # A weak scene score cannot pass on a related label alone.
    support = {}
    for name, related, bonus in (
        ("人像", ("自拍", "背影", "剪影"), 3000),
        ("山景", ("徒步登山", "海边", "湖泊", "森林", "田园"), 5000),
    ):
        j = names.index(name)
        cols = [names.index(label) for label in related]
        cue = (old[:, cols] >= cuts[cols]).any(axis=1)
        before = trial[:, j] >= lines[j]
        trial[:, j] = np.minimum(pilot.SCALE, trial[:, j] + bonus * cue)
        support[name] = ~before & (trial[:, j] >= lines[j])
    # Retain strong visual architecture scores when a new background prompt loses them.
    j = names.index("建筑")
    before = trial[:, j] >= lines[j]
    floor = line_at(old[:, j], round(len(old) * 0.04))
    trial[:, j] = np.maximum(trial[:, j], old[:, j] - floor + lines[j]).clip(
        -pilot.SCALE, pilot.SCALE
    )
    support["建筑"] = ~before & (trial[:, j] >= lines[j])
    for name, shift in SHIFT.items():
        j = names.index(name)
        lines[j] += shift
    # Both directions use the same visual evidence. Expose only eligibility and a coarse hint on sampled questions.
    disk = fresh["低空日轮"]
    disk_cut = line_at(disk, round(len(old) * 0.08))
    for flag, name in enumerate(SUN, 1):
        j = names.index(name)
        trial[:, j] = disk
        lines[j] = disk_cut
        allowed[:, j] = (periods == flag) & (old[:, j] >= cuts[j]) & (disk >= disk_cut)
    for name in DEFER:
        allowed[:, names.index(name)] = False
    # Keep a representable empty range, even if a whole topic falls below its trial line.
    lines = np.clip(lines, trial.min(0), trial.max(0) + 1)
    return trial, lines, allowed, equal, support


def sample(names, images, links, excluded, old, new, scores, lines, support):
    rng = np.random.default_rng(SEED)
    valid = np.array([bool(url) for url in links])
    used = [i for i, url in enumerate(links) if url in excluded]
    check(len(used) == len(excluded) > 0, "previous images missing")
    valid[used] = False
    for start in range(0, len(used), 64):
        valid &= (images @ images[used[start : start + 64]].T).max(axis=1) < v3.SIMILARITY
    eligible = int(valid.sum())
    tasks, whole = [], []

    def reserve(i):
        valid[i] = False
        valid[:] &= images @ images[i] < v3.SIMILARITY

    for i in rng.permutation(len(images)):
        if valid[i]:
            whole.append(int(i))
            reserve(i)
            if len(whole) == 12:
                break

    def take(name, kind, n):
        j = names.index(name)
        pre, post = old[:, j], new[:, j]
        added = post & ~pre
        aided = support.get(name, np.zeros_like(pre))
        pool = np.flatnonzero(
            valid
            & {
                "新增": added & ~aided,
                "辅助新增": added & aided,
                "剔除": pre & ~post,
                "保留": post & pre,
            }[kind]
        )
        if kind == "保留":
            pool = pool[np.argsort(np.abs(scores[pool, j] - lines[j]), kind="stable")]
            pool = np.concatenate([pool[:1], rng.permutation(pool[1:])])
        else:
            pool = rng.permutation(pool)
        for i in pool:
            if n and valid[i]:
                tasks.append([int(i), j, kind])
                reserve(i)
                n -= 1
            if not n:
                break

    for name in SUN:
        take(name, "保留", 2)
        take(name, "剔除", 2)
    for name in ("骑行", "露营", "乐器", "演出", "霞光"):
        take(name, "剔除", 3 if name in ("骑行", "露营") else 4)
        take(name, "保留", 1)
    for name in WIDER:
        if name in support:
            take(name, "辅助新增", 2)
        take(name, "新增", 3)
        take(name, "剔除", 2)
    take("海边", "新增", 4)
    for name in STABLE:
        take(name, "保留", 3)
    check(len(whole) == 12 and 45 <= len(tasks) <= 78, "insufficient or excessive review examples")
    rng.shuffle(tasks)
    return tasks, whole, eligible


def build(data, images, excluded, fresh, faces, periods):
    names = data["names"]
    old = np.asarray(data["scores"], dtype=np.int32)[:, 2]
    cuts = np.asarray(data["cuts"], dtype=np.int32)[2]
    trial, lines, allowed, equal, support = propose(names, old, cuts, fresh, faces, periods)
    pre = old >= cuts
    post = (trial >= lines) & allowed
    prior = excluded | {data["links"][i] for i in [*data["random"], *(x[0] for x in data["tasks"])]}
    tasks, whole, eligible = sample(
        names, images, data["links"], prior, pre, post, trial, lines, support
    )
    gate = {
        str(names.index(n)): np.flatnonzero(allowed[:, names.index(n)]).tolist()
        for n in (*SUN, *DEFER)
    }
    result = {k: data[k] for k in ("names", "ids", "tips", "scale", "total", "dimension", "links")}
    result.update(
        stage="V3-R2",
        parent=PARENT,
        methods=[*data["methods"], "第二轮试验"],
        cuts=[*data["cuts"], lines.tolist()],
        scores=[
            [*row, [int(v) for v in extra]]
            for row, extra in zip(data["scores"], trial, strict=True)
        ],
        tasks=tasks,
        timeHint=[
            bool(periods[i] == SUN.index(names[j]) + 1) if names[j] in SUN else None
            for i, j, _ in tasks
        ],
        random=whole,
        gate=gate,
        deferred=DEFER,
        seed=SEED,
    )
    result["key"] = fingerprint(result)
    changes = {}
    for j, name in enumerate(names):
        changes[name] = dict(
            before=int(pre[:, j].sum()),
            after=int(post[:, j].sum()),
            added=int((~pre[:, j] & post[:, j]).sum()),
            removed=int((pre[:, j] & ~post[:, j]).sum()),
        )
    metrics = dict(
        changes=changes,
        equal_depth_replaced=equal,
        extra_support={name: int(flags.sum()) for name, flags in support.items()},
        eligible=eligible,
        excluded=len(prior),
        face_support=int(faces.sum()),
        both_sun=int((post[:, names.index("日出")] & post[:, names.index("日落")]).sum()),
    )
    return result, metrics


def run(root, a4, a5, first):
    root = root.absolute()
    cache = pilot.prepare(root)
    started = time.perf_counter()
    data, session = baseline(first)
    prior = v3.prior_links(a4, a5)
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
        links = [urls.get(i) for i in ids]
        check_binding(data, session, profile, dataset.version, entries, total, links)
        with pilot.stable(db), pilot.closing(pilot.open_readonly(db, immutable=True)) as conn:
            pilot.quiet(db)
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA temp_store=MEMORY")
            faces, periods = evidence(conn, ids)
        images = np.empty((len(ids), profile["dimension"]), dtype=np.float32)
        offsets = {i: k for k, i in enumerate(ids)}
        for group, block in pilot.batches(dataset, profile, entries):
            images[[offsets[i] for i in group]] = block
    ready = time.perf_counter()
    text, prompts, runtime = pilot.encode(
        root, profile, [[name, *values] for name, values in PROMPTS.items()]
    )
    encoded = time.perf_counter()
    values = np.concatenate(
        [pilot.score(images[i : i + pilot.BATCH], text) for i in range(0, len(ids), pilot.BATCH)]
    )
    check(np.isfinite(values).all(), "invalid scores")
    fresh = {}
    for j, name in enumerate(PROMPTS):
        if name in data["names"]:
            anchor = np.asarray(data["scores"])[:, 0, data["names"].index(name)]
            check(
                np.max(np.abs(anchor / pilot.SCALE - values[:, 0, j])) < 0.001,
                "original keyword drift",
            )
        fresh[name] = np.rint(values[:, 2, j].clip(-1, 1) * pilot.SCALE).astype(np.int32)
    result, stats = build(data, images, prior, fresh, faces, periods)
    body = pilot.render(result)
    pilot.quiet(db)
    check(
        pilot.signature(db) == before
        and pilot.latest(table) == manifest
        and pilot.thumbnails(root, entries) == urls,
        "inputs changed",
    )
    runtime.update(
        dataset=result["key"],
        parent=PARENT,
        confirmed=len(entries),
        quick=len(result["tasks"]),
        random=len(result["random"]),
        read_s=round(ready - started, 3),
        encode_s=round(encoded - ready, 3),
        comparison_s=round(time.perf_counter() - encoded, 3),
    )
    folder = Path(tempfile.mkdtemp(prefix="v3-r2-", dir=pilot.OUTPUT))
    pilot.write_new(
        folder / "session.json",
        json.dumps(
            dict(metrics=runtime, stats=stats, prompts=prompts), ensure_ascii=False, indent=2
        ),
    )
    pilot.write_new(folder / "index.html", body)
    print(json.dumps(runtime))
    print(folder / "index.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("data-root", "a4", "a5", "first"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    run(args.data_root, args.a4, args.a5, args.first)
