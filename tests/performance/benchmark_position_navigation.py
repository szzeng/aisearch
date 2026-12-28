"""Measure position summary and exact seek against isolated synthetic catalogs."""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
import tracemalloc
from pathlib import Path

from photo_search.api.timeline import timeline_page
from photo_search.catalog.db import Catalog
from photo_search.favorites import list_favorites
from photo_search.media.cache import MediaCache
from photo_search.taken_time.contract import RULES_VERSION, RULES_VERSION_KEY, civil_key
from photo_search.taken_time.effective_catalog import VIDEO_RULES_VERSION, VIDEO_VERSION_KEY

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--counts", type=int, nargs="+", default=[10_000, 50_000, 200_000])
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--basis", choices=("effective", "capture", "library", "favorites", "favorites_recent"), default="effective")
    args = parser.parse_args()
    run = str(time.time_ns())
    output = ROOT / "test-results" / "P4-PHOTO-DATE-NAVIGATION-POSITION-A"
    output.mkdir(parents=True, exist_ok=True)
    results = {"run": run, "python": platform.python_version(), "scenarios": []}
    for count in args.counts:
        catalog = Catalog.open(data_root=ROOT / ".tmp" / "position-perf" / run / str(count))
        with catalog.write() as db:
            source = db.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES('synthetic',?,'ONLINE')", (f"synthetic://position/{run}/{count}",)).lastrowid
            db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,?,'ACTIVE')",
                           ((i, f"{i:064x}", 1_600_000_000_000 + i) for i in range(1, count + 1)))
            db.executemany("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,?,?,?,1,1,'PRESENT')",
                           ((source, f"{i}.jpg", f"{i}.jpg", i) for i in range(1, count + 1)))
            db.executemany("INSERT INTO asset_effective_times(asset_id,effective_time_sort,effective_time_source) VALUES(?,?,?)",
                           ((i, civil_key(2012, 6, 15) if i % 2 == 0 else civil_key(2000 + i % 25, 1 + i % 12, 1 + i % 28), "CAPTURE") for i in range(1, count + 1)))
            if args.basis == "capture":
                db.executemany("INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) VALUES(?,?,?,?)",
                    ((i, civil_key(2012, 6, 15) if i % 2 == 0 else civil_key(2000 + i % 25, 1 + i % 12, 1 + i % 28), "EXIF_ORIGINAL", "HIGH") for i in range(1, count + 1)))
                db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                           (RULES_VERSION_KEY, str(RULES_VERSION)))
            db.execute("INSERT INTO effective_time_backfill VALUES(1,1,0,?,1)", (count,))
            db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (VIDEO_VERSION_KEY, VIDEO_RULES_VERSION))
            if args.basis in ("favorites", "favorites_recent"):
                db.executemany("INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(?,?)",
                               ((i, i) for i in range(1, count + 1) if i % 5 == 0))
        scenario = {"assets": count, "samples": args.samples, "basis": args.basis}
        base = {"time_basis": args.basis}
        total = count
        if args.basis in ("favorites", "favorites_recent"):
            total = count // 5
            media = MediaCache.open(catalog.data_root)
            def request(**kwargs):
                kwargs.pop("time_basis", None)
                kwargs.pop("position_read_version", None)
                return list_favorites(catalog, media, order="recent" if args.basis == "favorites_recent" else "effective_desc", **kwargs)
        else:
            def request(**kwargs):
                return timeline_page(catalog, **kwargs)
        started = time.perf_counter()
        summary = request(navigation_range=True, position_summary=True, **base)
        scenario["first_summary_ms"] = (time.perf_counter() - started) * 1000
        assert summary["position_total"] == total
        for name, metadata in (("page_baseline", False), ("page_with_position", True)):
            samples = []
            for _ in range(args.samples):
                started = time.perf_counter()
                page = request(position_metadata=metadata, **base)
                assert len(page["assets"]) == 50
                if metadata:
                    assert page["position_start"] == 0 and page["position_total"] == total
                samples.append((time.perf_counter() - started) * 1000)
            scenario[name] = {"p50_ms": statistics.median(samples), "max_ms": max(samples), "timings_ms": samples}
        for name in ("summary", "seek"):
            samples, failures = [], []
            tracemalloc.start()
            for i in range(args.samples):
                started = time.perf_counter()
                try:
                    result = (request(navigation_range=True, position_summary=True, **base)
                              if name == "summary" else request(seek_position=(total // 2 + i) % total,
                                position_revision=summary["position_revision"], position_read_version=summary.get("read_version"), **base))
                    assert result["position_total"] == total
                    if name == "seek":
                        assert result["seek_asset_id"] and len(result["assets"]) <= 50
                except Exception as error:
                    failures.append(repr(error))
                samples.append((time.perf_counter() - started) * 1000)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            scenario[name] = {"p50_ms": statistics.median(samples), "p95_ms": sorted(samples)[max(0, (95 * len(samples) + 99) // 100 - 1)],
                              "max_ms": max(samples), "failures": failures, "python_peak_bytes": peak,
                              "response_bytes": len(json.dumps(result, ensure_ascii=False).encode("utf-8")),
                              "timings_ms": samples}
        statements = []
        catalog.connection.set_trace_callback(statements.append)
        try:
            request(seek_position=total // 2, position_revision=summary["position_revision"],
                    position_read_version=summary.get("read_version"), **base)
        finally:
            catalog.connection.set_trace_callback(None)
        query = next((sql for sql in statements if "SELECT count(*)" in sql and "effective_time_sort" in sql), None)
        scenario["query_plan"] = ([row[3] for row in catalog.connection.execute("EXPLAIN QUERY PLAN " + query)]
                                  if query else [])
        catalog.close()
        results["scenarios"].append(scenario)
        (output / f"performance-{run}.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(scenario, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
