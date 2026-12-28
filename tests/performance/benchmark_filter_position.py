"""Measure filter-window position queries on an existing synthetic position fixture.

Generate data with benchmark_position_navigation.py and provide its run directory.
Timings exercise the production SQL helper, without HTTP or full search planning.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
import tracemalloc
from pathlib import Path

from photo_search.api.routes import _filter_date_navigation
from photo_search.catalog.db import Catalog
from photo_search.places.revision import read_filter_revision, read_suggestion_revision
from photo_search.search.retrieval import SearchScope, scope_condition

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture-root", required=True)
    parser.add_argument("--counts", type=int, nargs="+", default=[10000, 50000, 200000])
    parser.add_argument("--samples", type=int, default=3)
    args = parser.parse_args()
    fixture_root = Path(args.fixture_root).resolve()
    if not fixture_root.is_relative_to((ROOT / ".tmp" / "position-perf").resolve()):
        raise ValueError("fixture must be a project-local synthetic position benchmark")
    results = {"fixture_root": str(fixture_root), "samples": args.samples, "scenarios": []}
    for count in args.counts:
        catalog = Catalog.open(data_root=fixture_root / str(count))
        where, values = scope_condition(catalog.connection, SearchScope.build(availability="present"))
        identity = (read_filter_revision(catalog.connection), read_suggestion_revision(catalog.connection), "benchmark")
        scenario = {"assets": count}
        start = time.perf_counter()
        summary = _filter_date_navigation(catalog, where, tuple(values), (None, True, True, None, None, False), identity)
        scenario["first_summary_ms"] = (time.perf_counter() - start) * 1000
        total = summary["position_total"]
        scenario["position_total"] = total
        for name in ("summary", "seek"):
            samples, failures = [], []
            tracemalloc.start()
            for i in range(args.samples):
                started = time.perf_counter()
                try:
                    navigation = ((None, True, True, None, None, False) if name == "summary" else
                                  (None, False, False, (total // 2 + i) % total, summary["position_revision"], False))
                    result = _filter_date_navigation(catalog, where, tuple(values), navigation, identity)
                    assert result["position_total"] == total
                except Exception as error:
                    failures.append(repr(error))
                samples.append((time.perf_counter() - started) * 1000)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            scenario[name] = {"timings_ms": samples, "p50_ms": statistics.median(samples),
                "max_ms": max(samples), "failures": failures, "python_peak_bytes": peak,
                "response_bytes": len(json.dumps(result, ensure_ascii=False).encode("utf8"))}
        statements = []
        catalog.connection.set_trace_callback(statements.append)
        try:
            _filter_date_navigation(catalog, where, tuple(values),
                (None, False, False, total // 2, summary["position_revision"], False), identity)
        finally:
            catalog.connection.set_trace_callback(None)
        statement = next((sql for sql in statements if "SELECT count(*)" in sql and "effective_time_sort" in sql), None)
        scenario["query_plan"] = [row[3] for row in catalog.connection.execute("EXPLAIN QUERY PLAN " + statement)] if statement else []
        catalog.close()
        results["scenarios"].append(scenario)
        print(json.dumps(scenario, ensure_ascii=False), flush=True)
    path = ROOT / "test-results" / "P4-PHOTO-DATE-NAVIGATION-POSITION-A" / f"filter-sql-{time.time_ns()}.json"
    path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
