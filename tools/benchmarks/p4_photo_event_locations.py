"""HTTP event-location experiment on a copy of the 300k synthetic event fixture."""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import math
import shutil
import statistics
import time
import tracemalloc
from pathlib import Path

from conftest import ApiEnv

from photo_search.api.photo_events import _new_state
from photo_search.api.photo_events_cache import snapshot_binding
from photo_search.places import event_locations

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / ".tmp/p4-photo-events-scale/PhotoSearchData/catalog/catalog.db"
DEST = ROOT / ".tmp/p4-photo-event-locations-bench-final2"
OUTPUT = ROOT / "test-results/photo-event-locations-bench-final2.json"


async def measure(env, n, density):
    catalog = env.service.catalog
    state = _new_state(dt.date.today())
    state["complete"] = True
    state["accumulator"]["events"] = [
        {"kind": "activity", "start": state["low"] + i * 1000,
         "end": state["low"] + i * 1000 + 999, "count": 24,
         "preview": [3 * i + 1, 3 * i + 2, 3 * i + 3]} for i in range(n)]
    service = env.context.photo_events() if hasattr(env, "context") else env.app.state.context.photo_events()
    assert service.cache.save(snapshot_binding(catalog.connection, catalog.db_path, catalog.data_root), state)
    traces = []
    original = event_locations.summaries
    def traced(catalog, root, events):
        statements = []
        catalog.connection.set_trace_callback(statements.append)
        try:
            original(catalog, root, events)
        finally:
            catalog.connection.set_trace_callback(None)
        traces.append(len(statements))
    event_locations.summaries = traced
    samples, errors = [], []
    tracemalloc.start()
    try:
        async with env.client() as client:
            await env.authenticate(client)
            for _ in range(30):
                start = time.perf_counter()
                try:
                    response = await client.get('/api/v1/memories/events')
                    elapsed = (time.perf_counter() - start) * 1000
                    if response.status_code != 200 or len(response.json().get('events', [])) != n:
                        errors.append(f'{response.status_code}: {response.text[:100]}')
                    else:
                        samples.append(elapsed)
                except Exception as error:
                    errors.append(repr(error))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
        event_locations.summaries = original
    ordered = sorted(samples)
    return {"events": n, "sample_ids": n * 3, "density": density,
            "successful": len(samples), "errors": errors,
            "api_p50_ms": statistics.median(ordered) if ordered else None,
            "api_p95_ms": ordered[math.ceil(len(ordered) * .95) - 1] if ordered else None,
            "api_max_ms": max(ordered) if ordered else None, "sql_counts": sorted(set(traces)),
            "python_peak_bytes": peak, "samples_ms": samples}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, default=DEST)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    args = parser.parse_args()
    dest = args.root.resolve()
    if not dest.is_relative_to((ROOT / '.tmp').resolve()):
        raise ValueError('benchmark destination must be under project .tmp')
    if not SOURCE.exists() or dest.exists():
        raise RuntimeError('synthetic source missing or benchmark destination already exists')
    (dest / 'PhotoSearchData/catalog').mkdir(parents=True)
    shutil.copy2(SOURCE, dest / 'PhotoSearchData/catalog/catalog.db')
    env = ApiEnv.build(dest)
    try:
        catalog = env.service.catalog
        assert catalog.read_one('SELECT COUNT(*) FROM assets')[0] == 300000
        with catalog.write() as db:
            db.execute("INSERT INTO places(kind,canonical_name,normalized_name,origin,lifecycle,revision,created_at,updated_at) VALUES('custom','synthetic','synthetic','USER','ACTIVE',1,1,1)")
            place = db.execute('SELECT last_insert_rowid()').fetchone()[0]
            db.execute("INSERT INTO place_operations(operation_id,request_id,payload_sha256,operation_type,operation_revision,actor,atomic,status,created_at,committed_at) VALUES('bench','bench',?,'BATCH_ASSIGN',1,'LOCAL_USER',1,'COMMITTED',1,1)", ('0'*64,))
        results = []
        for density, divisor in [('none', None), ('sparse', 100), ('dense', 1)]:
            if divisor is not None:
                with catalog.write() as db:
                    db.execute("DELETE FROM asset_place_assignments WHERE operation_id='bench'")
                    db.execute("INSERT INTO asset_place_assignments SELECT asset_id,'bench-' || asset_id,?,'MANUAL_ASSIGNED','MANUAL',1,NULL,1,'ACTIVE','LOCAL_USER','bench',1,1 FROM assets WHERE asset_id % ? = 0", (place, divisor))
            for n in (3, 300):
                results.append(asyncio.run(measure(env, n, density)))
                print(density, n, results[-1]['api_p95_ms'], flush=True)
        args.output.write_text(json.dumps(results, indent=2), encoding='utf-8')
    finally:
        env.service.close()


if __name__ == '__main__':
    main()
