"""Small reproducible map-order comparison using a project-local synthetic catalog."""

from __future__ import annotations

import argparse
import importlib.util
import json
import statistics
import time
from pathlib import Path

from photo_search.api.map_api import _map_assets
from photo_search.catalog.db import Catalog


def seed(db, count):
    if db.connection.execute("SELECT count(*) FROM assets").fetchone()[0]:
        return
    with db.write() as c:
        c.execute(
            "INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'synthetic','synthetic','ONLINE')"
        )
        c.executemany(
            "INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(?,?,1,?)",
            [(i, f"{i:064x}", 1700000000000 + i % 400) for i in range(1, count + 1)],
        )
        c.executemany(
            "INSERT INTO file_locations(location_id,source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,1,?,?,?,1,1,'PRESENT')",
            [(i, f"{i}.jpg", f"{i}.jpg", i) for i in range(1, count + 1)],
        )
        c.executemany(
            "INSERT INTO asset_geo_facts(asset_id,geo_fact_id,location_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(?,?,?,?,1,'VALID','EXIF_GPS','bench',?,'{}',?,?,'WGS84',1,1)",
            [
                (
                    i,
                    str(i),
                    i,
                    f"{i:064x}",
                    "a" * 64,
                    30 + (i % 1000) / 1000,
                    120 + (i % 1000) / 1000,
                )
                for i in range(1, count + 1)
            ],
        )
        c.executemany(
            "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) VALUES(?,?,'EXIF_ORIGINAL','MEDIUM')",
            [(i, 1600000000000 + (i % 1000) * 1000) for i in range(1, count + 1) if i % 4],
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--count", type=int, default=10000)
    parser.add_argument("--baseline-module", type=Path)
    args = parser.parse_args()
    map_assets = _map_assets
    if args.baseline_module:
        spec = importlib.util.spec_from_file_location(
            "photo_search.api.map_perf_baseline", args.baseline_module
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        map_assets = module._map_assets
    db = Catalog.open(data_root=args.root.resolve())
    try:
        seed(db, args.count)
        conn = db.connection
        result = {
            "assets": conn.execute("SELECT count(*) FROM assets").fetchone()[0],
            "scenarios": {},
        }
        for name, bounds in {
            "small": (120.05, 30.05, 120.06, 30.06),
            "large": (120, 30, 121, 31),
        }.items():
            west, south, east, north = bounds
            params = dict(west=west, south=south, east=east, north=north, limit=48)
            for order in ("asset_id_desc", "capture_time_desc", "capture_time_asc"):
                traces = []
                conn.set_trace_callback(traces.append)
                try:
                    first = map_assets(db, **params, order=order)
                finally:
                    conn.set_trace_callback(None)
                times = []
                for _ in range(3):
                    start = time.perf_counter()
                    page = map_assets(db, **params, order=order)
                    times.append((time.perf_counter() - start) * 1000)
                    assert [x["asset_id"] for x in page["assets"]] == [
                        x["asset_id"] for x in first["assets"]
                    ]
                select = next((sql for sql in traces if " AS time_sort FROM " in sql), None)
                gps = next(
                    (
                        sql
                        for sql in traces
                        if sql.startswith("SELECT COUNT(*) FROM ")
                        and "asset_media_geo_facts" in sql
                    ),
                    None,
                )
                media = next(
                    (sql for sql in traces if "SELECT a.asset_id,v.asset_id,v.duration_ms" in sql),
                    None,
                )
                stages = {}
                for stage, sql in [("gps_count", gps), ("sort", select), ("media", media)]:
                    if sql:
                        plan = [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + sql)]
                        samples = []
                        for _ in range(3):
                            start = time.perf_counter()
                            conn.execute(sql).fetchall()
                            samples.append((time.perf_counter() - start) * 1000)
                        stages[stage] = {
                            "median_ms": round(statistics.median(samples), 3),
                            "plan": plan,
                        }
                result["scenarios"][name + "_" + order] = {
                    "matches": first["total"],
                    "api_median_ms": round(statistics.median(times), 3),
                    "first_ids": [x["asset_id"] for x in first["assets"]],
                    "stages": stages,
                }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(
            json.dumps(
                {
                    k: {
                        "matches": v["matches"],
                        "api_ms": v["api_median_ms"],
                        "stages": {n: x["median_ms"] for n, x in v["stages"].items()},
                    }
                    for k, v in result["scenarios"].items()
                },
                ensure_ascii=False,
            )
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
