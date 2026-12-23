"""Inspect scan plans and skew in the isolated 300k event benchmark fixture."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import statistics
import tracemalloc
from pathlib import Path

from photo_search.api.photo_events_scan import EventScanBudgetExceeded, read_scan_batch
from photo_search.catalog.db import Catalog
from photo_search.taken_time import contract

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, default=ROOT / '.tmp/p4-photo-events-scale/PhotoSearchData')
    parser.add_argument('--inject-invalid', action='store_true')
    parser.add_argument('--output', type=Path, default=ROOT / 'test-results/photo-events-shapes.json')
    args = parser.parse_args()
    root = args.root.resolve()
    if not root.is_relative_to((ROOT / '.tmp').resolve()):
        raise ValueError('only project-local synthetic fixtures are allowed')
    catalog = Catalog.open(data_root=root)
    try:
        db = catalog.connection
        if db.execute('SELECT COUNT(*) FROM assets').fetchone()[0] != 300_000:
            raise ValueError('expected the isolated 300k fixture')
        if args.inject_invalid:
            with catalog.write() as writer:
                writer.execute("UPDATE asset_geo_facts SET status='INVALID',datum_status='UNSUPPORTED',"
                               'latitude=NULL,longitude=NULL WHERE asset_id % 300=0')
        counts = {
            'capture': db.execute("SELECT COUNT(*) FROM asset_effective_times WHERE effective_time_source='CAPTURE'").fetchone()[0],
            'estimated': db.execute("SELECT COUNT(*) FROM asset_effective_times WHERE effective_time_source='FILE_MTIME'").fetchone()[0],
            'missing_paths': db.execute("SELECT COUNT(*) FROM file_locations WHERE availability='MISSING'").fetchone()[0],
            'valid_current_gps': db.execute("SELECT COUNT(*) FROM asset_geo_facts g JOIN assets a USING(asset_id) "
                                            "WHERE g.status='VALID' AND g.input_revision=a.sha256").fetchone()[0],
            'stale_gps': db.execute("SELECT COUNT(*) FROM asset_geo_facts g JOIN assets a USING(asset_id) "
                                    "WHERE g.input_revision<>a.sha256").fetchone()[0],
            'invalid_gps': db.execute("SELECT COUNT(*) FROM asset_geo_facts WHERE status='INVALID'").fetchone()[0],
        }
        today = dt.date.today()
        end = contract.civil_key(today.year, today.month, today.day) + 86_400_000
        ranges = {'dense_90_days': (end - 90 * 86_400_000, end),
                  'sparse_one_minute': (end - 60_000, end),
                  'empty_old_window': (end - 1095 * 86_400_000, end - 1000 * 86_400_000)}
        results = {}
        import time
        for name, (low, high) in ranges.items():
            elapsed, errors, seen = [], [], []
            tracemalloc.start()
            for _ in range(30):
                start = time.perf_counter()
                try:
                    batch = read_scan_batch(db, low, high)
                    elapsed.append((time.perf_counter() - start) * 1000)
                    seen.append([batch.scanned, len(batch.eligible), batch.exhausted])
                except EventScanBudgetExceeded:
                    errors.append('budget_exceeded')
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            values = sorted(elapsed)
            results[name] = {'samples': len(values), 'errors': errors, 'peak_python_bytes': peak,
                             'p50_ms': statistics.median(values) if values else None,
                             'p95_ms': values[math.ceil(len(values) * .95) - 1] if values else None,
                             'max_ms': max(values) if values else None, 'row_shapes': seen}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps({'counts': counts, 'shapes': results}, indent=2), encoding='utf-8')
        print(json.dumps({'counts': counts, 'summary': {k: {x: v[x] for x in ('samples', 'errors', 'p50_ms', 'p95_ms', 'max_ms', 'peak_python_bytes')} for k,v in results.items()}}, indent=2))
    finally:
        catalog.close()


if __name__ == '__main__':
    main()
