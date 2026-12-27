"""Compare event-tracking overhead on isolated synthetic CatalogService scans.

Run from repository root with PYTHONPATH=src.  Both arms use the same synthetic
files; only the event-tracking triggers differ.  This is a small diagnostic, not
an application latency, CPU/RAM, or real-library acceptance benchmark.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import time
import uuid
from pathlib import Path

from photo_search.ingestion.service import CatalogService


def measure(source: Path, root: Path, *, tracking: bool) -> dict:
    with CatalogService.open(data_root=root, stability_window_ms=0, stability_wait_limit_ms=0) as service:
        if not tracking:
            # Only a disposable synthetic Catalog is altered, after schema preflight.
            with service.catalog.write() as connection:
                names = [row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger' AND name GLOB 'trg_event_*'")]
                for name in names:
                    if not name.replace('_', '').isalnum():
                        raise ValueError('unexpected trigger name')
                    connection.execute(f'DROP TRIGGER "{name}"')
        source_id = service.register_source(display_name='synthetic', root_path=source)['source_id']
        started = time.perf_counter()
        first = service.run_scan(source_id)
        first_elapsed = time.perf_counter() - started
        if first['state'] != 'SUCCEEDED':
            raise RuntimeError(f"initial scan failed: {first['state']}")
        # Seed capture facts only in this disposable Catalog, so the second scan
        # exercises the unchanged-CAPTURE path rather than merely FILE_MTIME.
        with service.catalog.write() as connection:
            ids = [row[0] for row in connection.execute('SELECT asset_id FROM assets ORDER BY asset_id')]
            connection.executemany(
                "INSERT INTO asset_metadata(asset_id,taken_at_raw,taken_at_sort,time_source,time_confidence) "
                "VALUES(?,'2020:01:01 00:00:00',86400001,'EXIF_ORIGINAL','MEDIUM')", [(i,) for i in ids])
            connection.executemany(
                "INSERT INTO asset_effective_times VALUES(?,86400001,'CAPTURE') "
                "ON CONFLICT(asset_id) DO UPDATE SET effective_time_sort=excluded.effective_time_sort, "
                "effective_time_source=excluded.effective_time_source", [(i,) for i in ids])
        before = service.catalog.read_one('SELECT revision FROM photo_event_tracking WHERE singleton=1')[0]
        started = time.perf_counter()
        repeat = service.run_scan(source_id)
        repeat_elapsed = time.perf_counter() - started
        after = service.catalog.read_one('SELECT revision FROM photo_event_tracking WHERE singleton=1')[0]
        if repeat['state'] != 'SUCCEEDED' or repeat['files_seen'] != len(ids):
            raise RuntimeError('repeat scan failed or saw an unexpected file count')
        if tracking and before != after:
            raise RuntimeError('unchanged scan changed the event tracking revision')
        return {'first_s': first_elapsed, 'unchanged_s': repeat_elapsed,
                'assets': len(ids), 'revision_before': before, 'revision_after': after}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--files', type=int, default=500)
    parser.add_argument('--rounds', type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.files <= 5000 or not 1 <= args.rounds <= 10:
        parser.error('files must be 1–5000 and rounds 1–10')
    base = Path('.tmp') / ('events-tracking-benchmark-' + uuid.uuid4().hex)
    source = base / 'synthetic-source'
    source.mkdir(parents=True)
    stamp = time.time() - 3600
    for i in range(args.files):
        path = source / f'{i:06}.jpg'
        path.write_bytes(f'synthetic-event-{i}'.encode())
        os.utime(path, (stamp, stamp))
    results = {'off': [], 'on': []}
    for round_no in range(args.rounds):
        order = (False, True) if round_no % 2 == 0 else (True, False)
        for tracking in order:
            key = 'on' if tracking else 'off'
            results[key].append(measure(source.resolve(), (base / f'{key}-{round_no}').resolve(), tracking=tracking))
    output = {'files': args.files, 'rounds': args.rounds, 'synthetic_root': str(base), 'samples': results,
              'medians_s': {key: {field: statistics.median(item[field] for item in values)
                                  for field in ('first_s', 'unchanged_s')} for key, values in results.items()}}
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
