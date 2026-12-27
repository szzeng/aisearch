"""Bounded day-build storage for the future incremental event engine.

This module is not connected to publication. Input revisions must be checked in
Catalog snapshots by the caller; a cache transaction cannot atomically validate
another database.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

MAX_DAY_BYTES = 512 * 1024
MAX_PAGE_DAYS = 90
FORMAT_VERSION = 1


class DayStoreError(ValueError):
    """A cache record or cache format is invalid."""


def initialize(connection: sqlite3.Connection) -> None:
    """Create the bounded day and replay tables in the caller's transaction."""
    connection.execute('CREATE TABLE IF NOT EXISTS event_cache_meta '
                       '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), '
                       'format_version INTEGER NOT NULL, binding TEXT, anchor INTEGER)')
    connection.execute('INSERT OR IGNORE INTO event_cache_meta VALUES(1,?,NULL,NULL)', (FORMAT_VERSION,))
    row = connection.execute('SELECT format_version FROM event_cache_meta WHERE singleton=1').fetchone()
    if row is None or row[0] != FORMAT_VERSION:
        raise DayStoreError('unsupported event cache format')
    for table in ('event_day_build', 'event_day_rebuild'):
        connection.execute(f'CREATE TABLE IF NOT EXISTS {table} '
                           '(day INTEGER PRIMARY KEY CHECK(day>=0), revision INTEGER NOT NULL CHECK(revision>=0), '
                           'complete INTEGER NOT NULL CHECK(complete IN (0,1)), payload BLOB NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS event_raw_candidate '
                       '(ordinal INTEGER PRIMARY KEY AUTOINCREMENT,event_key TEXT NOT NULL,owner_day INTEGER NOT NULL, '
                       'kind TEXT NOT NULL,start INTEGER NOT NULL,end INTEGER NOT NULL,payload BLOB NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS event_routine_day (day INTEGER PRIMARY KEY,payload BLOB NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS event_replay_checkpoint (day INTEGER PRIMARY KEY,payload BLOB NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS event_replay_state '
                       '(singleton INTEGER PRIMARY KEY CHECK(singleton=1),last_day INTEGER,complete INTEGER NOT NULL,payload BLOB NOT NULL)')


def bind(connection: sqlite3.Connection, binding: dict[str, Any]) -> None:
    """Bind the cache once to a workspace, Catalog and tracking generation."""
    if not isinstance(binding, dict) or not binding:
        raise DayStoreError('invalid event cache binding')
    try:
        raw = json.dumps(binding, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError, RecursionError) as error:
        raise DayStoreError('invalid event cache binding') from error
    if len(raw.encode('utf-8')) > 16 * 1024:
        raise DayStoreError('event cache binding exceeds limit')
    row = connection.execute('SELECT binding,format_version FROM event_cache_meta WHERE singleton=1').fetchone()
    if row is None or row[1] != FORMAT_VERSION:
        raise DayStoreError('event cache not initialized or unsupported')
    if row[0] is None:
        tables = ('event_day_build', 'event_day_rebuild', 'event_raw_candidate', 'event_routine_day',
                  'event_replay_checkpoint', 'event_replay_state')
        if any(connection.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone() for table in tables):
            raise DayStoreError('unbound event cache already contains data')
        connection.execute('UPDATE event_cache_meta SET binding=? WHERE singleton=1 AND binding IS NULL', (raw,))
    elif row[0] != raw:
        raise DayStoreError('event cache identity mismatch')


def set_window_anchor(connection: sqlite3.Connection, anchor: int) -> None:
    """Persist the original exclusive civil-day boundary and never silently shift it."""
    _require_binding(connection)
    if type(anchor) is not int or not 1 <= anchor <= 3_652_059:
        raise DayStoreError('invalid window anchor')
    row = connection.execute('SELECT anchor FROM event_cache_meta WHERE singleton=1').fetchone()
    if row[0] is None:
        connection.execute('UPDATE event_cache_meta SET anchor=? WHERE singleton=1 AND anchor IS NULL', (anchor,))
    elif row[0] != anchor:
        raise DayStoreError('event window anchor changed')


def _require_binding(connection: sqlite3.Connection) -> None:
    row = connection.execute('SELECT binding,format_version FROM event_cache_meta WHERE singleton=1').fetchone()
    if row is None or row[1] != FORMAT_VERSION or not isinstance(row[0], str) or not row[0]:
        raise DayStoreError('event cache is not bound')


def save_day(connection: sqlite3.Connection, *, day: int, revision: int,
             complete: bool, payload: dict[str, Any], rebuild: bool = False) -> None:
    """Replace one day in the current or isolated full-rebuild workspace."""
    _require_binding(connection)
    if (type(day) is not int or day < 0 or type(revision) is not int or revision < 0
            or type(complete) is not bool or type(rebuild) is not bool or not isinstance(payload, dict)):
        raise DayStoreError('invalid day record')
    try:
        raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':'),
                         allow_nan=False).encode('utf-8')
    except (ValueError, TypeError, RecursionError) as error:
        raise DayStoreError('invalid day payload') from error
    if len(raw) > MAX_DAY_BYTES:
        raise DayStoreError('day payload exceeds limit')
    table = 'event_day_rebuild' if rebuild else 'event_day_build'
    cursor = connection.execute(f'INSERT INTO {table}(day,revision,complete,payload) VALUES(?,?,?,?) '
                                'ON CONFLICT(day) DO UPDATE SET revision=excluded.revision, '
                                'complete=excluded.complete,payload=excluded.payload '
                                f'WHERE excluded.revision > {table}.revision OR '
                                f'(excluded.revision = {table}.revision AND '
                                f'({table}.complete=0 OR excluded.complete=1))',
                                (day, revision, int(complete), raw))
    if cursor.rowcount != 1:
        raise DayStoreError('stale or regressive day build')


def read_days(connection: sqlite3.Connection, *, before: int, limit: int = MAX_PAGE_DAYS, rebuild: bool = False
              ) -> list[tuple[int, int, bool, dict[str, Any]]]:
    """Read a bounded descending page; the next cursor is the last day."""
    _require_binding(connection)
    if (type(before) is not int or before < 0 or type(limit) is not int or not 1 <= limit <= MAX_PAGE_DAYS
            or type(rebuild) is not bool):
        raise DayStoreError('invalid day page')
    table = 'event_day_rebuild' if rebuild else 'event_day_build'
    rows = connection.execute(f'SELECT day,revision,complete,payload FROM {table} '
                              'WHERE day<? ORDER BY day DESC LIMIT ?', (before, limit)).fetchall()
    result = []
    for day, revision, complete, raw in rows:
        if not isinstance(raw, bytes) or len(raw) > MAX_DAY_BYTES:
            raise DayStoreError('invalid stored day payload')
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError) as error:
            raise DayStoreError('invalid stored day payload') from error
        if not isinstance(payload, dict) or complete not in (0, 1):
            raise DayStoreError('invalid stored day record')
        result.append((day, revision, bool(complete), payload))
    return result
