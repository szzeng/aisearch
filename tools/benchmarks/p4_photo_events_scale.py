"""Isolated 300k photo-event scan and foreground HTTP contention experiment.

Uses the project's synthetic ApiEnv and never scans a real source directory.
Run from repo root; results apply only to this fixture and machine.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import math
import statistics
import time
from pathlib import Path

from conftest import ApiEnv

from photo_search.api.photo_events_scan import read_scan_batch
from photo_search.taken_time import contract

COUNT = 300_000
BATCH = 5000


def build(env: ApiEnv) -> None:
    catalog = env.service.catalog
    if catalog.read_one('SELECT COUNT(*) FROM assets')[0]:
        raise RuntimeError('fixture is not empty')
    today = dt.date.today()
    base = contract.civil_key(today.year, today.month, today.day)
    with catalog.write() as db:
        db.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES('synthetic',?,'ONLINE')",
                   (str(env.library),))
        db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
        db.execute('INSERT INTO effective_time_backfill VALUES(1,1,0,0,1) '
                   'ON CONFLICT(singleton) DO UPDATE SET rules_version=1,complete=1')
        for start in range(1, COUNT + 1, BATCH):
            ids = range(start, min(start + BATCH, COUNT + 1))
            db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,width,height,created_at,state) "
                           "VALUES(?,?,1,128,96,1,'ACTIVE')", ((i, f'{i:064x}') for i in ids))
            ids = range(start, min(start + BATCH, COUNT + 1))
            db.executemany('INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) '
                           'VALUES(1,?,?,?,1,1,?)',
                           ((f'{i}.jpg', f'{i}.jpg', i, 'MISSING' if i % 3 == 0 else 'PRESENT') for i in ids))
            ids = range(start, min(start + BATCH, COUNT + 1))
            db.executemany('INSERT INTO asset_effective_times VALUES(?,?,?)',
                           ((i, base - (i % 365) * 86_400_000 + (i % 144) * 600_000,
                             'FILE_MTIME' if i % 4 == 0 else 'CAPTURE') for i in ids))
            ids = range(start, min(start + BATCH, COUNT + 1))
            gps = [(i, f'geo-{i}', f'{i:064x}' if i % 200 == 0 else '0' * 64,
                    'INVALID' if i % 300 == 0 else 'VALID', f'{i:064x}',
                    None if i % 300 == 0 else 30.0 + (i % 10) / 10,
                    None if i % 300 == 0 else 100.0 + (i % 10) / 10,
                    'UNSUPPORTED' if i % 300 == 0 else 'WGS84')
                   for i in ids if i % 100 == 0]
            db.executemany("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,"
                           "source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,"
                           "datum_status,created_at,updated_at) VALUES(?,?,?,1,?,'EXIF_GPS','synthetic',?,"
                           "'{}',?,?,?,1,1)", gps)
            if start % 50000 == 1:
                print(f'fixture_assets={start}', flush=True)


def summary(samples: list[float], errors: list[str]) -> dict:
    values = sorted(samples)
    return {'samples': len(values), 'p50_ms': statistics.median(values) if values else None,
            'p95_ms': values[math.ceil(len(values) * 0.95) - 1] if values else None,
            'max_ms': max(values) if values else None, 'errors': errors, 'samples_ms': samples}


async def compare(env: ApiEnv, samples: int) -> dict:
    async with env.client() as client:
        csrf = await env.authenticate(client)
        headers = env.post_headers(csrf)
        today = dt.date.today()
        year = str(today.year)
        scenarios = {
            'browse': ('GET', '/api/v1/assets?limit=40', None),
            'search': ('POST', '/api/v1/search/place-aware', {'request_id':'events-benchmark', 'original_query':'',
                        'retrieval_mode':'text', 'manual_time_override':True, 'manual_time_basis':'effective',
                        'effective_from': year + '-01-01', 'effective_to_exclusive': str(today.year + 1) + '-01-01'}),
            'timeline': ('GET', '/api/v1/timeline/assets?time_basis=effective&limit=40', None),
            'map': ('GET', '/api/v1/map/assets?west=99&south=29&east=102&north=32&limit=40', None),
            'viewer_detail': ('GET', '/api/v1/assets/2', None),
        }
        output = {}
        for label, (method, path, body) in scenarios.items():
            output[label] = {}
            for overlap in (False, True):
                stopped = asyncio.Event()
                scan_results: list[int] = []
                scan_intervals: list[tuple[float, float]] = []
                started = asyncio.Event()
                if overlap:
                    cache_file = env.data_root / 'cache' / 'photo-events-v1.json'
                    cache_file.unlink(missing_ok=True)
                async def scanning():
                    while not stopped.is_set():
                        scan_start = time.perf_counter()
                        started.set()
                        response = await client.post('/api/v1/memories/events/scan', headers=headers)
                        scan_intervals.append((scan_start, time.perf_counter()))
                        scan_results.append(response.status_code)
                        if response.status_code != 200 or response.json().get('complete'):
                            break
                        await asyncio.sleep(0.5)
                task = asyncio.create_task(scanning()) if overlap else None
                if task:
                    await started.wait()
                    await asyncio.sleep(0)
                durations, errors, intervals = [], [], []
                for index in range(samples):
                    start = time.perf_counter()
                    try:
                        if method == 'POST':
                            value = dict(body or {})
                            value['request_id'] = f'events-{label}-{overlap}-{index}'
                            response = await client.post(path, json=value, headers=headers)
                        else:
                            response = await client.get(path)
                        end = time.perf_counter()
                        elapsed = (end - start) * 1000
                        intervals.append((start, end))
                        if response.status_code != 200:
                            errors.append(f'{response.status_code}: {response.text[:300]}')
                        else:
                            durations.append(elapsed)
                    except Exception as error:  # record every failed sample
                        errors.append(repr(error))
                stopped.set()
                if task:
                    await task
                output[label]['overlap' if overlap else 'baseline'] = {
                    **summary(durations, errors), 'scan_requests': len(scan_results),
                    'scan_statuses': scan_results,
                    'overlap_samples': sum(any(a < end and b > start for a, b in scan_intervals)
                                           for start, end in intervals),
                }
                print(f'{label} overlap={overlap} ok={len(durations)} errors={len(errors)} scan={len(scan_results)}', flush=True)
        return output


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, default=Path('.tmp/p4-photo-events-scale'))
    parser.add_argument('--samples', type=int, default=30)
    parser.add_argument('--reuse', action='store_true')
    parser.add_argument('--output', type=Path, default=Path('test-results/photo-events-scale.json'))
    args = parser.parse_args()
    env = ApiEnv.build(args.root.resolve())
    try:
        start = time.perf_counter()
        if args.reuse:
            if env.service.catalog.read_one('SELECT COUNT(*) FROM assets')[0] != COUNT:
                raise RuntimeError('existing fixture does not contain 300000 assets')
        else:
            build(env)
        print(f'fixture_complete seconds={time.perf_counter()-start:.1f}', flush=True)
        db = env.service.catalog.connection
        today = dt.date.today()
        upper = contract.civil_key(today.year, today.month, today.day) + 86_400_000
        low = upper - 90 * 86_400_000
        traces: list[str] = []
        db.set_trace_callback(traces.append)
        first = read_scan_batch(db, low, upper)
        second = read_scan_batch(db, low, upper, cursor=first.cursor)
        db.set_trace_callback(None)
        sqls = [sql for sql in traces if sql.lstrip().upper().startswith('WITH CANDIDATES')]
        plans = [[row[3] for row in db.execute('EXPLAIN QUERY PLAN ' + sql)] for sql in sqls]
        report = {'assets': COUNT, 'data_root': str(env.data_root), 'first_scanned': first.scanned,
                  'first_eligible': len(first.eligible), 'second_scanned': second.scanned,
                  'query_plans': plans, 'http': asyncio.run(compare(env, args.samples))}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    finally:
        env.close()


if __name__ == '__main__':
    main()
