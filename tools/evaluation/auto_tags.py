"""A0–A4. Run with uv run --no-sync python tools/evaluation/auto_tags.py --data-root ..."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import stat
import sys
import tempfile
import time
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path

import numpy as np

from photo_search.catalog.image_policy import photo_asset_sql
from photo_search.catalog.sqlite_io import open_readonly
from photo_search.indexing.store import _table_name
from photo_search.media.cache import MediaCache
from photo_search.media.contract import THUMBNAIL_SPEC
from photo_search.models.embedding.qwen3_vl import Qwen3VLEmbeddingAdapter
from photo_search.search.service import _semantic_query_text

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "test-results" / "auto-tags-a"
FAST = "猫 狗 花卉 美食 海边 建筑 日落 汽车 雪景 截图".split()
METHODS = ["单词", "完整描述", "三句平均", "三句最高"]
BATCH = 512
SCALE = 100000
MAX_ITEMS = 10000


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def safe(path: Path, *, directory=False):
    """Existing ordinary, unlinked local components only. Never follow library shortcuts."""
    check(path.is_absolute() and ".." not in path.parts, "absolute path required")
    for part in reversed((path, *path.parents)):
        st = part.lstat()
        check(
            not stat.S_ISLNK(st.st_mode)
            and not getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            "linked input or output",
        )
    check(
        stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1,
        "unexpected file type or hard link",
    )
    return path


def signature(path):
    s = safe(path).stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


@contextmanager
def stable(path):
    """On Windows deny concurrent writes and replacement, without creating a lock file."""
    before = signature(path)
    if sys.platform == "win32":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        make = kernel.CreateFileW
        make.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        make.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = make(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
        if handle == wintypes.HANDLE(-1).value:
            raise OSError("input busy or not readable")
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            kernel.CloseHandle(handle)
            raise
    else:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(fd)
        check(
            (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) == before
            and signature(path) == before,
            "changed file identity",
        )
        yield stream
    check(signature(path) == before, "input changed")


def quiet(db):
    check(
        not any(os.path.lexists(str(db) + ext) for ext in ("-wal", "-shm", "-journal")),
        "live SQLite sidecar; close the app normally before evaluating",
    )


def catalog(db):
    quiet(db)
    with closing(open_readonly(db, immutable=True)) as conn:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA temp_store=MEMORY")
        profiles = conn.execute("""
            SELECT g.generation_id,g.processor_id,g.dimension,g.space_id
            FROM active_search_profile x JOIN search_profiles p USING(profile_id)
            JOIN index_generations g ON g.generation_id=p.image_generation_id
            AND g.processor_id=p.embedding_processor_id AND g.space_id=p.space_id
            WHERE g.state='READY' AND g.is_active=1""").fetchall()
        check(len(profiles) == 1, "need one ready active profile")
        profile = dict(profiles[0])
        check(profile["space_id"].startswith("qwen3-vl-embedding-2b"), "active profile is not Qwen")
        photo, _ = photo_asset_sql(require_location=True)
        scope = f"a.state='ACTIVE' AND a.asset_id>0 AND {photo}"
        count = conn.execute(f"SELECT count(*) FROM assets a WHERE {scope}").fetchone()[0]
        check(0 < count <= MAX_ITEMS, "outside the pilot size limit")
        rows = conn.execute(
            f"""
            SELECT a.asset_id,a.sha256,e.confirmation_revision
            FROM index_entries e JOIN assets a USING(asset_id)
            JOIN artifacts ar ON ar.artifact_id=e.artifact_id
            WHERE {scope} AND e.state='CONFIRMED' AND e.generation_id=:generation_id
            AND e.space_id=:space_id AND ar.input_revision=a.sha256
            AND ar.processor_id=:processor_id AND ar.space_id=:space_id
            AND ar.dimension=:dimension AND ar.artifact_type='embedding'
            AND ar.artifact_revision='embedding.v1' AND ar.lifecycle_state='PUBLISHED'
            ORDER BY a.asset_id""",
            profile,
        ).fetchall()
        entries = {i: (digest, rev) for i, digest, rev in rows}
        check(0 < len(entries) == len(rows) <= count, "invalid or missing confirmed photos")
        check(all(re.fullmatch("[0-9a-f]{64}", d) for d, _ in entries.values()), "invalid digest")
        return profile, count, entries


def latest(table):
    """Lance uses either decimal v1 or 20-digit reverse ordered v2 version names."""
    versions = {}
    for path in safe(table / "_versions", directory=True).iterdir():
        if path.suffix == ".manifest":
            check(re.fullmatch("[0-9]{1,20}", path.stem), "unknown manifest naming")
            number = int(path.stem)
            version = 2**64 - 1 - number if len(path.stem) == 20 else number
            check(version not in versions, "ambiguous versions")
            versions[version] = path
    check(versions, "no manifest")
    v = max(versions)
    return v, versions[v].relative_to(table), signature(versions[v])


def copy_current(table, local):
    import lance

    source = latest(table)
    version, manifest, _ = source
    copied = {}
    size = 0

    def copy(key):
        nonlocal size
        if key in copied:
            return
        path = table / key
        copied[key] = signature(path)
        size += copied[key][2]
        check(size <= 2**30, "snapshot size outside pilot budget")
        target = local / key
        target.parent.mkdir(parents=True, exist_ok=True)
        with stable(path) as stream, target.open("xb") as dest:
            shutil.copyfileobj(stream, dest)

    copy(manifest)
    manifest_only = lance.dataset(str(local))
    check(manifest_only.version == version, "unexpected version")
    for fragment in manifest_only.get_fragments():
        for file in fragment.data_files():
            check(
                file.base_id is None and re.fullmatch(r"[a-zA-Z0-9_-]+\.lance", file.path),
                "external or nested fragment",
            )
            copy(Path("data") / file.path)
        removed = fragment.deletion_file()
        if removed:
            check(re.fullmatch(r"_deletions/[0-9-]+\.(arrow|bin)", removed), "unsafe deletion path")
            copy(Path(removed))
    check(
        source == latest(table) and all(signature(table / k) == sig for k, sig in copied.items()),
        "vector table changed",
    )
    return version


def unit(x):
    check(np.isfinite(x).all(), "non-finite vector")
    lengths = np.linalg.norm(x, axis=-1, keepdims=True)
    check(np.all(lengths > 1e-8), "empty vector")
    return x / lengths


def batches(dataset, profile, entries):
    seen = set()
    g, d = profile["generation_id"], profile["dimension"]
    fields = [
        "asset_id",
        "visible",
        "space_id",
        "generation_id",
        "record_id",
        "artifact_revision",
        "projection_revision",
        "vector",
    ]
    for batch in dataset.to_batches(
        columns=fields, batch_size=BATCH, batch_readahead=1, fragment_readahead=1
    ):
        arr = batch.column("vector")
        check(arr.type.list_size == d, "wrong dimension")
        meta = batch.select(fields[:-1]).to_pylist()
        ids, indices = [], []
        for pos, row in enumerate(meta):
            i = row["asset_id"]
            if i not in entries:
                continue
            check(
                i not in seen
                and row["space_id"] == profile["space_id"]
                and row["generation_id"] == g
                and row["record_id"] == f"{g}:{i}"
                and row["visible"]
                and row["artifact_revision"] == "embedding.v1"
                and row["projection_revision"] == entries[i][1]
                and arr[pos].is_valid,
                "duplicate, invisible or mismatched record",
            )
            seen.add(i)
            ids.append(i)
            indices.append(pos)
        if ids:
            mat = arr.flatten().to_numpy(zero_copy_only=False).reshape(len(batch), d)[indices]
            check(np.allclose(np.linalg.norm(mat, axis=1), 1, atol=0.002), "image norm")
            yield ids, unit(mat)
    check(seen == entries.keys(), "missing confirmed vectors")


@contextmanager
def snapshot(root, scratch):
    import lance

    db = root / "catalog/catalog.db"
    safe(root, directory=True)
    with tempfile.TemporaryDirectory(dir=scratch) as temp:
        # Only the active vector fragments enter scratch. No original, DB or thumbnail copies.
        local = Path(temp) / "eval.lance"
        with stable(db):
            profile, total, entries = catalog(db)
            table = root / "vectors" / (_table_name(profile["generation_id"]) + ".lance")
            version = copy_current(table, local)
            quiet(db)
        dataset = lance.dataset(str(local))
        check(dataset.version == version, "wrong local version")
        try:
            yield profile, total, entries, dataset
        finally:
            del dataset


def thumbnails(root, entries):
    cache = MediaCache.open(root)
    links = {}
    for i, (digest, _) in entries.items():
        path = cache.artifact_path(spec=THUMBNAIL_SPEC, sha256=digest)
        try:
            if safe(path).stat().st_size > 0:
                links[i] = path.as_uri()
        except FileNotFoundError:
            continue
    return links


def topics():
    values = [
        line.split("|")
        for line in Path(__file__)
        .with_name("auto_tags_topics.txt")
        .read_text(encoding="utf8")
        .splitlines()
    ]
    check(
        len(values) == len({row[0] for row in values}) == 36
        and all(len(row) == 4 and all(row) for row in values),
        "invalid vocabulary",
    )
    return values


def encoder(root, profile):
    for manifest in sorted((ROOT / "tools/prepare_models/manifests").glob("qwen*.json")):
        model = Qwen3VLEmbeddingAdapter(root / "models/qwen3_vl_embedding", manifest)
        if all(
            getattr(model.spec(), k) == profile[k]
            for k in ("processor_id", "space_id", "dimension")
        ):
            return model
    raise ValueError("no matching pinned Qwen manifest")


def encode(root, profile, vocab):
    # Normal adapter.load creates a model lease in the data root. Use read handles on
    # every pinned input throughout this offline operation, with full weight verification.
    model = encoder(root, profile)
    pending = root / "models/.install-pending"
    with ExitStack() as stack:
        safe(model.model_dir, directory=True)
        check(
            not os.path.lexists(pending) or not any(safe(pending, directory=True).iterdir()),
            "model install pending",
        )
        files = {w["name"] for w in model.manifest["weights"]}
        for f in model.model_dir.iterdir():
            safe(f)
            check(f.name in files, "unexpected model file")
        for name in sorted(files):
            stack.enter_context(stable(model.model_dir / name))
        try:
            model._load_under_model_guard()
            strings = [[_semantic_query_text(s, profile["space_id"]) for s in row] for row in vocab]
            outputs = np.array(
                [[model.encode_text(s) for s in row] for row in strings], dtype=np.float32
            )
            info = {
                "gpu": model._torch.cuda.get_device_name(0),
                "peak_allocated_mib": round(model._torch.cuda.max_memory_allocated() / 2**20, 1),
            }
            return unit(outputs), strings, info
        finally:
            model.close()


def score(images, text):
    """Four paired cosine comparisons with the same Qwen album query instruction."""
    desc = text[:, 1:]
    mean = unit(desc.mean(axis=1))
    multi = (images @ desc.reshape(-1, desc.shape[-1]).T).reshape(len(images), len(text), 3)
    return np.stack(
        (images @ text[:, 0].T, multi[:, :, 0], images @ mean.T, multi.max(axis=-1)), axis=1
    )


def quickset(names, scores, available, seed=20261230):
    """Thresholds are visual starting points only. Rank strata are frozen before review."""
    check(len(available) >= 90, "not enough thumbnails for screening")
    rng = random.Random(seed)
    random_images = rng.sample(available, 50)
    pool = sorted(set(available) - set(random_images))
    med = np.median(scores, axis=0)
    spread = np.median(np.abs(scores - med), axis=0) * 1.4826
    ordered = np.sort(scores, axis=0)
    cuts = np.rint(
        np.clip(med + 3 * spread, ordered[-max(20, len(scores) // 10)], ordered[-15])
    ).astype(int)
    tasks = []
    for name in FAST:
        j = names.index(name)
        ids = sorted(pool, key=lambda i: (-int(scores[i, 2, j]), i))
        # Center on the operating point, retaining room for both tails in tiny pools.
        k = max(15, min(len(ids) - 10, sum(scores[i, 2, j] >= cuts[2, j] for i in ids)))
        groups = (
            ids[:8],
            ids[8 : k - 2],
            ids[k - 2 : k + 3],
            ids[k + 3 : min(len(ids), k + 3 + max(20, k))],
        )
        for band, group in enumerate(groups):
            tasks.extend([i, j, band] for i in rng.sample(group, 5))
    rng.shuffle(tasks)
    return cuts.tolist(), tasks, random_images


def payload(names, values, links, profile, total):
    scaled = np.rint(values.clip(-1, 1) * SCALE).astype(np.int32)
    cuts, tasks, random_images = quickset(names, scaled, [i for i, url in enumerate(links) if url])
    data = dict(
        names=names,
        methods=METHODS,
        scale=SCALE,
        dimension=profile["dimension"],
        total=total,
        links=links,
        scores=scaled.tolist(),
        cuts=cuts,
        tasks=tasks,
        random=random_images,
    )
    data["key"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:24]
    return data


def render(data):
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    return (
        Path(__file__)
        .with_name("auto_tags.html")
        .read_text(encoding="utf8")
        .replace("/*PILOT_DATA*/null", raw)
    )


def write_new(path, body):
    with path.open("x", encoding="utf8") as f:
        f.write(body)


def prepare(root):
    root = root.absolute()
    safe(root, directory=True)
    for destination in (ROOT / "test-results", ROOT / ".tmp"):
        check(
            not (root.is_relative_to(destination) or destination.is_relative_to(root)),
            "output overlaps data root",
        )
    for p in (ROOT / "test-results", OUTPUT, ROOT / ".tmp"):
        if not os.path.lexists(p):
            p.mkdir()
        safe(p, directory=True)
    cache = ROOT / ".tmp" / "auto-tags-runtime"
    if not os.path.lexists(cache):
        cache.mkdir()
    safe(cache, directory=True)
    for var in [
        "TEMP",
        "TMP",
        "TMPDIR",
        "HF_HOME",
        "TORCH_HOME",
        "CUDA_CACHE_PATH",
        "XDG_CACHE_HOME",
        "TRITON_CACHE_DIR",
        "TORCHINDUCTOR_CACHE_DIR",
    ]:
        os.environ[var] = str(cache)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    return cache


def run(root, probe):
    root = root.absolute()
    cache = prepare(root)
    vocab = topics()
    start = time.perf_counter()
    before = signature(root / "catalog/catalog.db")
    with snapshot(root, cache) as (profile, total, entries, dataset):
        encoder(root, profile)
        links = thumbnails(root, entries)
        summary = {
            "dimension": profile["dimension"],
            "photos": total,
            "confirmed": len(entries),
            "thumbnails": len(links),
            "topics": len(vocab),
            "lance_version": dataset.version,
        }
        print(json.dumps(summary), flush=True)
        if probe:
            n = sum(len(ids) for ids, mat in batches(dataset, profile, entries))
            check(n == len(entries), "probe mismatch")
            print("verified rows", n, flush=True)
            return
        ids = sorted(entries)
        offset = {i: index for index, i in enumerate(ids)}
        ready = time.perf_counter()
        text, strings, info = encode(root, profile, vocab)
        encoded = time.perf_counter()
        print("encoded prompts", text.shape, flush=True)
        values = np.empty((len(ids), len(METHODS), len(vocab)), dtype=np.float32)
        for group, mat in batches(dataset, profile, entries):
            values[[offset[i] for i in group]] = score(mat, text)
        scored = time.perf_counter()
    data = payload([row[0] for row in vocab], values, [links.get(i) for i in ids], profile, total)
    body = render(data)
    quiet(root / "catalog/catalog.db")
    check(
        signature(root / "catalog/catalog.db") == before, "catalog changed, rerun with app closed"
    )
    summary.update(
        info,
        space=profile["space_id"],
        dataset=data["key"],
        quick=len(data["tasks"]),
        random=len(data["random"]),
        snapshot_and_checks_s=round(ready - start, 3),
        load_and_encode_s=round(encoded - ready, 3),
        read_and_score_s=round(scored - encoded, 3),
        total_s=round(time.perf_counter() - start, 3),
    )
    output = Path(tempfile.mkdtemp(prefix="run-", dir=OUTPUT))
    write_new(
        output / "session.json",
        json.dumps({"metrics": summary, "prompts": strings}, ensure_ascii=False, indent=2),
    )
    write_new(output / "index.html", body)
    print(json.dumps(summary), flush=True)
    print(output / "index.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    run(args.data_root, args.probe)
