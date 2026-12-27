"""One bounded, revision-checked day scan for the incremental event engine.

The caller owns both database transactions, validates Catalog identity and
rechecks this day's revision before accepting or publishing the cached result.
"""
from __future__ import annotations

import math
import sqlite3
import threading
from typing import Any

from photo_search.api.photo_events_day_store import read_days, save_day
from photo_search.api.photo_events_revisions import RevisionHead, revision_head
from photo_search.api.photo_events_rules import DAY_MS, add_photo, new_day
from photo_search.api.photo_events_scan import (
    EventScanBudgetExceeded,
    EventScanInterrupted,
    next_scan_candidate,
    read_location_chunk,
    read_scan_batch,
)


class DayChanged(Exception):
    """The day input changed while a batch was being built."""


def day_revision(connection: sqlite3.Connection, day: int) -> int:
    row = connection.execute('SELECT revision FROM photo_event_day_revision WHERE day=?', (day,)).fetchone()
    return int(row[0]) if row else 0


def validate_day(catalog: sqlite3.Connection, *, head: RevisionHead, day: int, revision: int) -> None:
    """Reject a stale day against a fresh Catalog read transaction before use."""
    current = revision_head(catalog)
    if (current.generation != head.generation or current.revision < head.revision
            or day_revision(catalog, day) != revision):
        raise DayChanged()


def _validate_checkpoint(day: int, record: dict[str, Any], *, complete: bool) -> None:
    """Reject malformed day aggregates instead of reusing them as authoritative."""
    def key(value: Any) -> bool:
        return (isinstance(value, list) and len(value) == 2 and all(type(item) is int for item in value)
                and day * DAY_MS <= value[0] < (day + 1) * DAY_MS and 1 <= value[1] <= 2**63 - 1)

    def point(value: Any) -> bool:
        return (isinstance(value, list) and len(value) == 2
                and all(type(item) in (int, float) and math.isfinite(item) for item in value)
                and -90 <= value[0] <= 90 and -180 <= value[1] <= 180)

    try:
        if (not isinstance(record, dict) or set(record) != {'day', 'cursor', 'last_key', 'scanned', 'complete', 'fallback'}
                or type(record['scanned']) is not int or record['scanned'] < 0
                or type(record['complete']) is not bool or record['complete'] != complete
                or (record['cursor'] is not None and not key(record['cursor']))
                or (record['fallback'] is not None and (type(record['fallback']) is not int
                    or not 0 <= record['fallback'] <= 2**63 - 1))
                or (complete and record['fallback'] is not None)
                or (record['cursor'] is None and record['scanned'] != 0)
                or (record['last_key'] is not None and not key(record['last_key']))):
            raise ValueError('invalid scan state')
        aggregate = record['day']
        if aggregate is None:
            if record['last_key'] is not None:
                raise ValueError('invalid empty day')
            return
        fields = {'day', 'count', 'first', 'last', 'buckets', 'gps_count', 'gps_anchor', 'gps_far',
                  'gps_sample', 'gps_sample_refs', 'gps_buckets', 'gps_bucket_refs', 'preview', 'preview_refs'}
        if (not isinstance(aggregate, dict) or set(aggregate) != fields or aggregate['day'] != day
                or type(aggregate['count']) is not int or not 1 <= aggregate['count'] <= record['scanned']
                or type(aggregate['first']) is not int or type(aggregate['last']) is not int
                or not day * DAY_MS <= aggregate['first'] <= aggregate['last'] < (day + 1) * DAY_MS
                or record['last_key'] is None or record['last_key'][0] != aggregate['first']
                or (record['cursor'] is not None and record['cursor'] > record['last_key'])
                or type(aggregate['gps_count']) is not int or not 0 <= aggregate['gps_count'] <= aggregate['count']):
            raise ValueError('invalid day aggregate')
        buckets = aggregate['buckets']
        if not isinstance(buckets, dict) or not 1 <= len(buckets) <= 144:
            raise ValueError('invalid day buckets')
        for bucket, value in buckets.items():
            if (not isinstance(bucket, str) or not bucket.isdecimal() or str(int(bucket)) != bucket
                    or not 0 <= int(bucket) < 144 or not isinstance(value, list) or len(value) != 4
                    or any(type(item) is not int for item in value) or value[0] <= 0
                    or not aggregate['first'] <= value[1] <= value[2] <= aggregate['last']
                    or value[1] // DAY_MS != day or (value[1] % DAY_MS) // 600_000 != int(bucket)
                    or (value[2] % DAY_MS) // 600_000 != int(bucket) or not 1 <= value[3] <= 2**63 - 1):
                raise ValueError('invalid day bucket')
        if sum(value[0] for value in buckets.values()) != aggregate['count']:
            raise ValueError('invalid day count')
        preview, refs = aggregate['preview'], aggregate['preview_refs']
        if (not isinstance(preview, list) or not 1 <= len(preview) <= 24
                or len(set(preview)) != len(preview) or any(type(item) is not int or item <= 0 for item in preview)
                or not isinstance(refs, list) or len(refs) != len(preview)
                or any(not key(ref) for ref in refs) or [ref[1] for ref in refs] != preview):
            raise ValueError('invalid day previews')
        gps, gps_refs = aggregate['gps_buckets'], aggregate['gps_bucket_refs']
        samples, sample_refs = aggregate['gps_sample'], aggregate['gps_sample_refs']
        if (not isinstance(gps, dict) or not isinstance(gps_refs, dict) or set(gps) != set(gps_refs)
                or not set(gps).issubset(buckets) or not isinstance(samples, list)
                or len(samples) != min(aggregate['gps_count'], 15) or any(not point(item) for item in samples)
                or not isinstance(sample_refs, list) or len(sample_refs) != len(samples)
                or any(not key(ref) for ref in sample_refs)):
            raise ValueError('invalid GPS evidence')
        if aggregate['gps_count']:
            if not point(aggregate['gps_anchor']) or not point(aggregate['gps_far']):
                raise ValueError('invalid GPS endpoints')
        elif aggregate['gps_anchor'] is not None or aggregate['gps_far'] is not None:
            raise ValueError('invalid empty GPS endpoints')
        for bucket, value in gps.items():
            ref = gps_refs[bucket]
            if (not isinstance(value, list) or len(value) != 3 or type(value[0]) is not int
                    or not 1 <= value[0] <= buckets[bucket][0] or not point(value[1]) or not point(value[2])
                    or not key(ref) or (ref[0] % DAY_MS) // 600_000 != int(bucket)
                    or not buckets[bucket][1] <= ref[0] <= buckets[bucket][2]):
                raise ValueError('invalid GPS bucket')
        if sum(value[0] for value in gps.values()) != aggregate['gps_count']:
            raise ValueError('invalid GPS count')
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise ValueError('invalid day scan checkpoint') from error


def scan_day_step(catalog: sqlite3.Connection, cache: sqlite3.Connection, *, day: int,
                  cancelled: threading.Event | None = None, rebuild: bool = False,
                  limit: int = 400) -> dict[str, Any]:
    """Inspect at most one normal 400-candidate batch and persist its continuation."""
    if type(day) is not int or not 0 <= day < 3652059 or type(limit) is not int or not 1 <= limit <= 400:
        raise ValueError('invalid civil day')
    version = day_revision(catalog, day)
    existing = read_days(cache, before=day + 1, limit=1, rebuild=rebuild)
    record = existing[0] if existing and existing[0][0] == day else None
    if record:
        _validate_checkpoint(day, record[3], complete=record[2])
    if record and record[1] == version and record[2]:
        return record[3]
    if record and record[1] == version:
        state = record[3]
    else:
        state = {'day': None, 'cursor': None, 'last_key': None, 'scanned': 0, 'complete': False, 'fallback': None}
    if (set(state) != {'day', 'cursor', 'last_key', 'scanned', 'complete', 'fallback'}
            or type(state['scanned']) is not int or state['scanned'] < 0
            or state['complete'] is not False):
        raise ValueError('invalid day scan checkpoint')
    cursor = tuple(state['cursor']) if state['cursor'] is not None else None
    low, high = day * DAY_MS, (day + 1) * DAY_MS
    if state['fallback'] is None:
        try:
            batch = read_scan_batch(catalog, low, high, cursor=cursor, cancelled=cancelled, limit=limit)
        except EventScanBudgetExceeded:
            # The time cursor stays put until a bounded path continuation succeeds.
            state['fallback'] = 0
        else:
            for asset_id, key, lat, lon in batch.eligible:
                if state['day'] is None:
                    state['day'] = new_day(day)
                add_photo(state['day'], asset_id, key, lat, lon)
                state['last_key'] = [key, asset_id]
            state['cursor'] = list(batch.cursor) if batch.cursor is not None else None
            state['scanned'] += batch.scanned
            state['complete'] = batch.exhausted
    else:
        if type(state['fallback']) is not int or not 0 <= state['fallback'] <= 2**63 - 1:
            raise ValueError('invalid day scan path continuation')
        try:
            row = next_scan_candidate(catalog, low, high, cursor, cancelled=cancelled)
            if row is None:
                state['complete'] = True
                state['fallback'] = None
            else:
                asset_id, key, source, asset_state, lat, lon = row
                done = source != 'CAPTURE' or asset_state != 'ACTIVE'
                eligible = False
                if not done:
                    chunk = read_location_chunk(catalog, int(asset_id), state['fallback'], cancelled=cancelled)
                    eligible = chunk.has_present_image
                    done = eligible or chunk.exhausted
                    if not done:
                        state['fallback'] = chunk.next_location_id
                if done:
                    if eligible:
                        if state['day'] is None:
                            state['day'] = new_day(day)
                        add_photo(state['day'], int(asset_id), int(key), lat, lon)
                        state['last_key'] = [int(key), int(asset_id)]
                    state['scanned'] += 1
                    state['cursor'] = [int(key), int(asset_id)]
                    state['fallback'] = None
        except EventScanBudgetExceeded:
            pass  # Keep the same cursor and retry in a later bounded step.
    if day_revision(catalog, day) != version:
        raise DayChanged()
    if cancelled is not None and cancelled.is_set():
        raise EventScanInterrupted()
    save_day(cache, day=day, revision=version, complete=state['complete'], payload=state, rebuild=rebuild)
    return state
