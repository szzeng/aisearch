"""Measure date range and seek in isolated synthetic catalogs under the project.

Run: .venv/Scripts/python.exe tests/performance/benchmark_date_navigation.py
Results and SQLite databases remain in ignored project-local directories.
"""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
from pathlib import Path

from photo_search.api.timeline import timeline_page
from photo_search.catalog.db import Catalog
from photo_search.taken_time.contract import civil_key

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--counts", type=int, nargs="+", default=[10_000, 50_000, 200_000])
    parser.add_argument("--samples", type=int, default=30)
    args = parser.parse_args()
    run = str(time.time_ns())
    output = ROOT / "test-results" / "P4-PHOTO-DATE-NAVIGATION-A"
    output.mkdir(parents=True, exist_ok=True)
    measurements = {"run": run, "python": platform.python_version(), "scenarios": []}
    for count in args.counts:
        directory = ROOT / ".tmp" / "date-navigation-perf" / run / str(count)
        catalog = Catalog.open(data_root=directory)
        with catalog.write() as db:
            source = db.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES('synthetic',?,'ONLINE')", (f"synthetic://{run}/{count}",)).lastrowid
            db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,?,'ACTIVE')",
                           ((i, f"{i:064x}", 1_600_000_000_000 + i) for i in range(1, count + 1)))
            db.executemany("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,?,?,?,1,1,'PRESENT')",
                           ((source, f"{i}.jpg", f"{i}.jpg", i) for i in range(1, count + 1)))
            db.executemany("INSERT INTO asset_effective_times(asset_id,effective_time_sort,effective_time_source) VALUES(?,?,?)",
                           ((i, None if i % 10 == 0 else civil_key(2000 + i % 25, 1 + i % 12, 1 + i % 28),
                             "UNKNOWN" if i % 10 == 0 else "CAPTURE") for i in range(1, count + 1)))
            db.execute("INSERT INTO effective_time_backfill VALUES(1,1,0,?,1)", (count,))
        conn = catalog.connection
        plan = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN SELECT asset_id FROM asset_effective_times WHERE effective_time_sort>=? ORDER BY effective_time_sort,asset_id LIMIT 50", (civil_key(2012, 1, 1),))]
        scenario = {"assets": count, "query_plan": plan}
        for name, kwargs in (("range", {"navigation_range": True}), ("seek", {"seek_date": "2012-06-15", "limit": 50})):
            timings, failures = [], []
            for _ in range(args.samples):
                started = time.perf_counter()
                try:
                    result = timeline_page(catalog, time_basis="effective", **kwargs)
                    if name == "range":
                        assert result["earliest"] and result["latest"]
                    else:
                        assert result["seek_asset_id"] and len(result["assets"]) <= 50
                except Exception as error:
                    failures.append(repr(error))
                timings.append((time.perf_counter() - started) * 1000)
            statements = []
            conn.set_trace_callback(statements.append)
            try:
                timeline_page(catalog, time_basis="effective", **kwargs)
            finally:
                conn.set_trace_callback(None)
            plans = []
            for statement in statements:
                if "FROM asset_effective_times e" in statement and "ORDER BY" in statement:
                    plans.append([row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + statement)])
            scenario[name] = {"p50_ms": statistics.median(timings),
                              "p95_ms": sorted(timings)[max(0, (95 * len(timings) + 99) // 100 - 1)],
                              "max_ms": max(timings), "samples": len(timings), "failures": failures,
                              "selects": sum(sql.lstrip().upper().startswith(("SELECT", "WITH")) for sql in statements),
                              "writes": sum(sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "REPLACE")) for sql in statements),
                              "actual_query_plans": plans}
        catalog.close()
        measurements["scenarios"].append(scenario)
        print(json.dumps(scenario, ensure_ascii=False), flush=True)
    (output / f"performance-{run}.json").write_text(json.dumps(measurements, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
