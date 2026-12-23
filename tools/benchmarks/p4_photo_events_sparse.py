"""Copy the isolated 300k fixture and probe a sparse recent-90-day window."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sqlite3
import statistics
import time
from pathlib import Path

from photo_search.api.photo_events_scan import read_scan_batch
from photo_search.taken_time import contract

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / '.tmp/p4-photo-events-scale/PhotoSearchData/catalog/catalog.db'
TARGET = ROOT / '.tmp/p4-photo-events-sparse/catalog.db'


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--reuse', action='store_true')
    parser.add_argument('--output', type=Path, default=ROOT / 'test-results/photo-events-sparse.json')
    args = parser.parse_args()
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    if TARGET.exists() and not args.reuse:
        raise RuntimeError('sparse fixture already exists; pass --reuse')
    if not args.reuse:
        with sqlite3.connect(SOURCE) as source, sqlite3.connect(TARGET) as destination:
            source.backup(destination)
            destination.execute('UPDATE asset_effective_times SET effective_time_sort=effective_time_sort-?',
                                (365 * 86_400_000,))
            today = dt.date.today()
            today_key = contract.civil_key(today.year, today.month, today.day)
            destination.execute('UPDATE asset_effective_times SET effective_time_sort=?+asset_id*60000 '
                                'WHERE asset_id<=10', (today_key,))
            destination.commit()
    with sqlite3.connect(TARGET) as db:
        total = db.execute('SELECT COUNT(*) FROM assets').fetchone()[0]
        today = dt.date.today()
        upper = contract.civil_key(today.year, today.month, today.day) + 86_400_000
        low = upper - 90 * 86_400_000
        recent = db.execute('SELECT COUNT(*) FROM asset_effective_times WHERE effective_time_sort>=? '
                            'AND effective_time_sort<?', (low, upper)).fetchone()[0]
        assert total == 300_000 and recent == 10
        samples, rows = [], []
        for _ in range(30):
            start = time.perf_counter()
            result = read_scan_batch(db, low, upper)
            samples.append((time.perf_counter() - start) * 1000)
            rows.append([result.scanned, len(result.eligible), result.exhausted])
        ordered = sorted(samples)
        result = {'assets': total, 'recent_90_day_candidates': recent, 'samples': len(samples),
                  'p50_ms': statistics.median(samples), 'p95_ms': ordered[math.ceil(len(ordered) * .95) - 1],
                  'max_ms': max(samples), 'errors': [], 'rows': rows, 'samples_ms': samples}
        args.output.write_text(json.dumps(result, indent=2), encoding='utf-8')
        print(json.dumps({key: value for key, value in result.items() if key not in ('rows', 'samples_ms')}, indent=2))


if __name__ == '__main__':
    main()
