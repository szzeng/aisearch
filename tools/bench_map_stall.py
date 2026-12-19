"""Compare bounded map queries on the synthetic catalog created by bench_map_time_sort."""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import time
from pathlib import Path
from threading import Event

from photo_search.api import map_api
from photo_search.api.catalog_reads import run_catalog_read
from photo_search.catalog.db import Catalog


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline-module", type=Path)
    parser.add_argument("--check-cancel", action="store_true")
    args = parser.parse_args()
    module = map_api
    if args.baseline_module:
        spec = importlib.util.spec_from_file_location("photo_search.api.map_stall_baseline", args.baseline_module)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    db = Catalog.open(data_root=args.root.resolve())
    result = {}
    try:
        result["asset_count"] = db.connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
        for name, bbox in {"small": (120.05, 30.05, 120.06, 30.06), "large": (120, 30, 121, 31)}.items():
            bounds = dict(zip(("west", "south", "east", "north"), bbox))
            for order in ("asset_id_desc", "capture_time_desc", "capture_time_asc"):
                for kind in ("assets", "points"):
                    samples = []
                    outputs = []
                    for _ in range(4):
                        started = time.perf_counter()
                        if kind == "assets":
                            value = module._map_assets(db, **bounds, limit=48, order=order)
                            signature = [row["asset_id"] for row in value["assets"]]
                        else:
                            value = module._map_points(db, **bounds, zoom=5, grid=True,
                                                       include_capture=order != "asset_id_desc", include_display_time=True)
                            signature = len(value["features"])
                        samples.append(round((time.perf_counter() - started) * 1000, 3))
                        outputs.append((value["total"], signature))
                    assert all(item == outputs[0] for item in outputs)
                    result[f"{name}_{order}_{kind}"] = {"total": outputs[0][0], "first_ms": samples[0], "repeat_ms": samples[1:]}
        if args.check_cancel:
            result["cancellation"] = asyncio.run(check_cancel(db))
    finally:
        db.close()
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


async def check_cancel(db: Catalog) -> dict[str, float | bool]:
    started, finished = Event(), Event()

    def query(worker):
        started.set()
        try:
            return map_api._map_assets(worker, west=120, south=30, east=121, north=31,
                                       limit=48, order="capture_time_desc")
        finally:
            finished.set()

    task = asyncio.create_task(run_catalog_read(db, query))
    if not await asyncio.to_thread(started.wait, 5):
        raise RuntimeError("map read did not start")
    await asyncio.sleep(0.03)
    cancel_at = time.perf_counter()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    if not await asyncio.to_thread(finished.wait, 5):
        raise RuntimeError("cancelled read did not finish")
    release_ms = (time.perf_counter() - cancel_at) * 1000
    begin = time.perf_counter()
    row = await run_catalog_read(db, lambda worker: worker.read_one("SELECT 1 AS value"))
    assert row["value"] == 1
    return {"worker_released": True, "release_ms": round(release_ms, 3),
            "recovery_read_ms": round((time.perf_counter() - begin) * 1000, 3)}


if __name__ == "__main__":
    main()
