"""Paired synthetic candidate-query comparison; no photo files or real catalog."""
from __future__ import annotations

import importlib.util
import json
import platform
import sqlite3
import statistics
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "candidate_fixture", ROOT / "tests/unit/test_p4_build_redundant_work.py"
)
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


def measure(catalog, function, ids):
    samples = []
    result = None
    for _ in range(3):
        catalog.calls.clear()
        catalog.rows.clear()
        start = time.perf_counter()
        result = function(catalog, ids)
        elapsed_ms = (time.perf_counter() - start) * 1000
        samples.append({
            "elapsed_ms": elapsed_ms,
            "sql_calls": len(catalog.calls),
            "returned_assets": len({row["asset_id"] for row in catalog.rows}),
            "returned_locations": sum(row["location_id"] is not None for row in catalog.rows),
            "python_grouped_assets": len({row["asset_id"] for row in catalog.rows}),
            "python_grouped_locations": sum(row["location_id"] is not None for row in catalog.rows),
        })
    return result, samples


def main():
    catalog = fixture.SyntheticCatalog(20000)
    ids = [2, 8, 19999]
    old, before = measure(catalog, fixture.old_targets, ids)
    new, after = measure(
        catalog, lambda db, selected: fixture.service.taken_time_targets(db, asset_ids=selected), ids
    )
    assert new == old
    sql, params = catalog.calls[0]
    plan = [row[3] for row in catalog.connection.execute("EXPLAIN QUERY PLAN " + sql, params)]
    report = {
        "assets": 20000, "selected": ids, "results_equal": True,
        "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(), "old": before, "new": after, "new_plan": plan,
        "median_elapsed_ms": {
            "old": statistics.median(item["elapsed_ms"] for item in before),
            "new": statistics.median(item["elapsed_ms"] for item in after),
        },
        "note": "Rows returned to Python, not physical SQLite pages; warm sequential calls."
    }
    path = ROOT / "test-results/P4-BUILD-REDUNDANT-WORK-A/comparison.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
