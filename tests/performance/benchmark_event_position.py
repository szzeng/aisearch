"""Measure event member position SQL on an existing isolated position benchmark fixture.

Generate fixtures first with benchmark_position_navigation.py, then pass the generated
project-local .tmp/position-perf/<run> directory via --fixture-root. The display cache
membership check is stubbed; this measures actual position SQL, not full HTTP latency.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
import tracemalloc
from pathlib import Path

from photo_search.api.photo_events import EventDiscovery, _event_id
from photo_search.api.photo_events_cache import snapshot_binding
from photo_search.catalog.db import Catalog
from photo_search.taken_time.contract import civil_key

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
        low, high = civil_key(2012, 6, 15), civil_key(2012, 6, 16)
        total = catalog.connection.execute(
            "SELECT count(*) FROM asset_effective_times WHERE effective_time_sort>=? AND effective_time_sort<? AND effective_time_source='CAPTURE'",
            (low, high)).fetchone()[0]
        event = {"kind": "activity", "start": low, "end": high, "count": int(total)}
        event_id = _event_id(snapshot_binding(catalog.connection, catalog.db_path, catalog.data_root), event)
        service = EventDiscovery(catalog.db_path, catalog.data_root)
        # The display snapshot is not seeded by the synthetic catalog generator.
        service._assert_event_current = lambda *_args, **_kwargs: None
        scenario = {"assets": count, "event_members": int(total)}
        for name in ("summary", "seek"):
            samples, failures = [], []
            tracemalloc.start()
            for i in range(args.samples):
                start = time.perf_counter()
                try:
                    result = service._position_data(catalog, event_id, event, None,
                        include_months=name == "summary",
                        seek_position=(total // 2 + i) % total if name == "seek" else None)
                    assert result["position_total"] == total
                    if name == "seek":
                        assert result["_target_key"]
                except Exception as error:
                    failures.append(repr(error))
                samples.append((time.perf_counter() - start) * 1000)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            scenario[name] = {"timings_ms": samples, "p50_ms": statistics.median(samples),
                "max_ms": max(samples), "failures": failures, "python_peak_bytes": peak,
                "response_bytes": len(json.dumps(result, ensure_ascii=False).encode("utf8"))}
        statements = []
        catalog.connection.set_trace_callback(statements.append)
        try:
            service._position_data(catalog, event_id, event, None, seek_position=total // 2)
        finally:
            catalog.connection.set_trace_callback(None)
        statement = next((sql for sql in statements if "SELECT count(*)" in sql and "effective_time_sort" in sql), None)
        scenario["query_plan"] = [row[3] for row in catalog.connection.execute("EXPLAIN QUERY PLAN " + statement)] if statement else []
        catalog.close()
        results["scenarios"].append(scenario)
        print(json.dumps(scenario, ensure_ascii=False), flush=True)
    path = ROOT / "test-results" / "P4-PHOTO-DATE-NAVIGATION-POSITION-A" / f"event-sql-{time.time_ns()}.json"
    path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
