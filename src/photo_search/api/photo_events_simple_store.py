"""Small persistent cache for the simplified daily event workflow.

Day summaries and the most recent complete display state are disposable. The
Catalog remains authoritative; callers must treat a stale snapshot as pending.
"""
from __future__ import annotations

import json
import sqlite3
import datetime as dt
from typing import Any

from photo_search.api.photo_events_day_store import FORMAT_VERSION, DayStoreError
from photo_search.api.photo_events_revisions import RevisionHead, revision_head


def initialize(cache: sqlite3.Connection, *, binding: dict[str, Any]) -> None:
    if not cache.in_transaction or not isinstance(binding, dict) or not binding:
        raise DayStoreError('invalid simple event cache context')
    raw = json.dumps(binding, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    cache.execute('CREATE TABLE IF NOT EXISTS event_cache_meta '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), format_version INTEGER NOT NULL, '
                  'binding TEXT, anchor INTEGER)')
    cache.execute('CREATE TABLE IF NOT EXISTS event_day_build '
                  '(day INTEGER PRIMARY KEY CHECK(day>=0), revision INTEGER NOT NULL CHECK(revision>=0), '
                  'complete INTEGER NOT NULL CHECK(complete IN (0,1)), payload BLOB NOT NULL)')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_snapshot '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation TEXT NOT NULL, '
                  'revision INTEGER NOT NULL CHECK(revision>=0), payload BLOB NOT NULL)')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_baseline '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation TEXT NOT NULL, '
                  'revision INTEGER NOT NULL, cutoff_day INTEGER NOT NULL, payload BLOB NOT NULL)')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_full '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), phase TEXT NOT NULL, anchor INTEGER NOT NULL)')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_pause '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1))')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_home_applied '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL)')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_home_replay '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL, setting TEXT NOT NULL)')
    row = cache.execute('SELECT format_version,binding FROM event_cache_meta WHERE singleton=1').fetchone()
    if row is None:
        if (cache.execute('SELECT 1 FROM event_day_build LIMIT 1').fetchone()
                or cache.execute('SELECT 1 FROM simple_snapshot LIMIT 1').fetchone()
                or cache.execute('SELECT 1 FROM simple_baseline LIMIT 1').fetchone()
                or cache.execute('SELECT 1 FROM simple_full LIMIT 1').fetchone()
                or cache.execute('SELECT 1 FROM simple_pause LIMIT 1').fetchone()):
            raise DayStoreError('unbound simple event cache contains data')
        cache.execute('INSERT INTO event_cache_meta VALUES(1,?,?,NULL)', (FORMAT_VERSION, raw))
    elif row != (FORMAT_VERSION, raw):
        raise DayStoreError('simple event cache identity mismatch')


def import_legacy(cache: sqlite3.Connection, catalog: sqlite3.Connection, *, legacy: Any,
                  binding: dict[str, Any], today: dt.date) -> bool:
    """Keep a verified legacy state as a baseline without scanning history."""
    from photo_search.api.photo_events import _valid_state
    from photo_search.api.photo_events_rules import DAY_MS
    from photo_search.api.photo_events_simple_update import initialize as initialize_updates

    if not cache.in_transaction or not catalog.in_transaction:
        raise DayStoreError('legacy import requires both database snapshots')
    if (cache.execute('SELECT 1 FROM simple_baseline').fetchone()
            or cache.execute('SELECT 1 FROM simple_snapshot').fetchone()
            or cache.execute('SELECT 1 FROM event_day_build').fetchone()):
        raise DayStoreError('simple event cache is not empty')
    state = legacy.load(binding)
    if not _valid_state(state, today):
        return False
    head = revision_head(catalog)
    if not state.get('complete') or state.get('history_exhausted') is not True:
        # Partial old progress lacks a proven boundary for appending new days.
        return False
    payload = json.dumps(state, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    initialize_updates(cache, head=head, history_complete=True)
    if cache.execute('SELECT 1 FROM simple_update').fetchone() or cache.execute('SELECT 1 FROM simple_dirty_day').fetchone():
        raise DayStoreError('event update is already active')
    cache.execute('INSERT INTO simple_baseline VALUES(1,?,?,?,?)',
                  (head.generation, head.revision, state['high'] // DAY_MS, payload))
    cache.execute('UPDATE simple_tracking SET watermark=? WHERE singleton=1', (head.revision,))
    return True


def read_baseline(cache: sqlite3.Connection, catalog: sqlite3.Connection) -> tuple[str, dict[str, Any] | None]:
    if not catalog.in_transaction:
        raise DayStoreError('baseline read requires a Catalog transaction')
    row = cache.execute('SELECT generation,revision,payload FROM simple_baseline WHERE singleton=1').fetchone()
    if row is None:
        return 'empty', None
    try:
        state = json.loads(row[2])
        if not isinstance(state, dict):
            raise ValueError('invalid baseline')
    except (ValueError, TypeError, UnicodeError, RecursionError) as error:
        raise DayStoreError('invalid legacy baseline') from error
    head = revision_head(catalog)
    if head.generation != row[0] or head.revision < row[1]:
        raise DayStoreError('event tracking identity changed or regressed')
    return ('current' if head.revision == row[1] else 'pending'), state


def publish(cache: sqlite3.Connection, catalog: sqlite3.Connection, *,
            head: RevisionHead, state: dict[str, Any]) -> None:
    """Replace the complete snapshot only under its exact Catalog revision."""
    if not cache.in_transaction or not catalog.in_transaction or not isinstance(state, dict):
        raise DayStoreError('snapshot requires both database transactions')
    if revision_head(catalog) != head:
        raise DayStoreError('event inputs changed before snapshot publication')
    try:
        payload = json.dumps(state, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    except (TypeError, ValueError, RecursionError) as error:
        raise DayStoreError('invalid event snapshot') from error
    cache.execute('INSERT INTO simple_snapshot VALUES(1,?,?,?) ON CONFLICT(singleton) DO UPDATE SET '
                  'generation=excluded.generation,revision=excluded.revision,payload=excluded.payload',
                  (head.generation, head.revision, payload))


def read(cache: sqlite3.Connection, catalog: sqlite3.Connection) -> tuple[str, dict[str, Any] | None]:
    """Return a snapshot and whether its Catalog input is still current."""
    if not catalog.in_transaction:
        raise DayStoreError('snapshot read requires a Catalog transaction')
    row = cache.execute('SELECT generation,revision,payload FROM simple_snapshot WHERE singleton=1').fetchone()
    if row is None:
        return 'empty', None
    try:
        state = json.loads(row[2])
        if not isinstance(state, dict):
            raise ValueError('invalid state')
    except (ValueError, TypeError, UnicodeError, RecursionError) as error:
        raise DayStoreError('invalid event snapshot') from error
    current = revision_head(catalog)
    if current.generation != row[0] or current.revision < row[1]:
        raise DayStoreError('event tracking identity changed or regressed')
    return ('current' if current.revision == row[1] else 'pending'), state
