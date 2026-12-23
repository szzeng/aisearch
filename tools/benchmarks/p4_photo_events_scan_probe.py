"""Reproduce the scan planning risk for P4-PHOTO-EVENTS-A; synthetic SQLite only.

Run from the repository root with .venv/Scripts/python.exe and PYTHONPATH=src.
This is a query-shape experiment, not an application or foreground benchmark.
"""
from __future__ import annotations

import json
import sqlite3
import time

from photo_search.api.photo_events_scan import read_scan_batch
from photo_search.catalog.image_policy import image_location_sql, photo_asset_sql

N = 300_000
BATCH = 400
BUDGET = 0.075


def main() -> None:
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE assets(asset_id INTEGER PRIMARY KEY, sha256 TEXT, state TEXT);
        CREATE TABLE asset_effective_times(asset_id INTEGER PRIMARY KEY, effective_time_sort INTEGER,
                                          effective_time_source TEXT);
        CREATE INDEX idx_effective_time_sort ON asset_effective_times(effective_time_sort, asset_id);
        CREATE INDEX idx_effective_time_source_sort ON asset_effective_times(effective_time_source, effective_time_sort, asset_id);
        CREATE TABLE file_locations(asset_id INTEGER, availability TEXT, relative_path TEXT);
        CREATE INDEX idx_file_locations_asset ON file_locations(asset_id);
        CREATE INDEX idx_file_locations_present_asset ON file_locations(asset_id) WHERE availability='PRESENT';
        CREATE TABLE asset_geo_facts(asset_id INTEGER PRIMARY KEY, input_revision TEXT, status TEXT,
                                     datum_status TEXT, latitude REAL, longitude REAL);
    """)
    db.executemany("INSERT INTO assets VALUES (?, 'hash', 'ACTIVE')", ((i,) for i in range(1, N + 1)))
    db.executemany("INSERT INTO asset_effective_times VALUES (?, ?, 'CAPTURE')", ((i, i) for i in range(1, N + 1)))
    # Adversarial but legal: only the oldest 400 have present image paths.
    db.executemany("INSERT INTO file_locations VALUES (?, 'PRESENT', 'image.jpg')", ((i,) for i in range(1, BATCH + 1)))
    db.commit()
    photo, params = photo_asset_sql(asset_alias="a")
    assert not params
    sql = ("SELECT e.asset_id,e.effective_time_sort,g.latitude,g.longitude "
           "FROM asset_effective_times e INDEXED BY idx_effective_time_sort "
           "CROSS JOIN assets a ON a.asset_id=e.asset_id "
           "LEFT JOIN asset_geo_facts g ON g.asset_id=a.asset_id AND g.status='VALID' "
           "AND g.datum_status IN ('WGS84','ASSUMED_WGS84') AND g.input_revision=a.sha256 "
           "WHERE e.effective_time_sort>=? AND e.effective_time_sort<? "
           "AND e.effective_time_source='CAPTURE' AND a.state='ACTIVE' "
           "AND EXISTS (SELECT 1 FROM file_locations p INDEXED BY idx_file_locations_present_asset "
           "WHERE p.asset_id=a.asset_id AND p.availability='PRESENT' AND " + image_location_sql('p') + ") "
           "AND " + photo + " ORDER BY e.effective_time_sort DESC,e.asset_id DESC LIMIT ?")
    args = (1, N + 1, BATCH)
    plan = [row[3] for row in db.execute('EXPLAIN QUERY PLAN ' + sql, args)]
    attempts = []
    for _ in range(3):
        start = time.perf_counter()
        db.set_progress_handler(lambda: int(time.perf_counter() - start >= BUDGET), 1000)
        try:
            rows = db.execute(sql, args).fetchall()
            state = f'completed {len(rows)} rows'
        except sqlite3.OperationalError as exc:
            state = str(exc)
        finally:
            db.set_progress_handler(None, 0)
        attempts.append({'outcome': state, 'elapsed_ms': round((time.perf_counter() - start) * 1000, 2)})
    bounded = ("SELECT asset_id,effective_time_sort FROM asset_effective_times "
               "INDEXED BY idx_effective_time_sort WHERE effective_time_sort>=? AND effective_time_sort<? "
               "ORDER BY effective_time_sort DESC,asset_id DESC LIMIT ?")
    start = time.perf_counter()
    rows = db.execute(bounded, args).fetchall()
    candidate_elapsed = round((time.perf_counter() - start) * 1000, 2)
    start = time.perf_counter()
    batch = read_scan_batch(db, 1, N + 1)
    production = {'scanned': batch.scanned, 'eligible': len(batch.eligible),
                  'cursor': batch.cursor, 'elapsed_ms': round((time.perf_counter() - start) * 1000, 2)}
    print(json.dumps({'assets': N, 'filtered_query_plan': plan, 'filtered_attempts': attempts, 'bounded_batch': production,
                      'bounded_candidate_count': len(rows),
                      'bounded_candidate_elapsed_ms': candidate_elapsed}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
