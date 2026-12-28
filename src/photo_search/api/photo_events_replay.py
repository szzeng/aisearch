"""Transactional, bounded replay of complete day aggregates.

This builds raw candidates and routine evidence only. It does not publish events;
callers must validate Catalog input revisions and determine dependency convergence.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from photo_search.api import photo_events_accumulator as accumulator
from photo_search.api.photo_events_day_scan import _validate_checkpoint as _validate_day_checkpoint
from photo_search.api.photo_events_day_store import (
    MAX_DAY_BYTES,
    DayStoreError,
    _require_binding,
    read_days,
)


def _encode(value: Any) -> bytes:
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(',', ':'), allow_nan=False).encode('utf-8')
    except (TypeError, ValueError, RecursionError) as error:
        raise DayStoreError('invalid replay checkpoint') from error
    if len(raw) > MAX_DAY_BYTES:
        raise DayStoreError('replay record exceeds limit')
    return raw


def _load(cache: sqlite3.Connection) -> tuple[int | None, bool, dict[str, Any]]:
    row = cache.execute('SELECT last_day,complete,payload FROM event_replay_state WHERE singleton=1').fetchone()
    if row is None:
        return None, False, accumulator.initial_state()
    try:
        if not isinstance(row[2], bytes) or len(row[2]) > MAX_DAY_BYTES:
            raise ValueError('invalid checkpoint size')
        state = json.loads(row[2])
        if (not isinstance(state, dict) or set(state) != set(accumulator.initial_state())
                or state['day'] is not None or state['events'] != [] or state['routine_days'] != []
                or row[1] not in (0, 1)):
            raise ValueError('invalid checkpoint shape')
    except (ValueError, TypeError, UnicodeError, RecursionError) as error:
        raise DayStoreError('invalid replay checkpoint') from error
    return row[0], bool(row[1]), state


def _drain(cache: sqlite3.Connection, state: dict[str, Any], owner_day: int) -> None:
    for event in state['events']:
        raw = _encode(event)
        key = hashlib.sha256(raw).hexdigest()
        cache.execute('INSERT INTO event_raw_candidate(event_key,owner_day,kind,start,end,payload) VALUES(?,?,?,?,?,?)',
                      (key, owner_day, event['kind'], event['start'], event['end'], raw))
    for summary in state['routine_days']:
        cache.execute('INSERT INTO event_routine_day(day,payload) VALUES(?,?) '
                      'ON CONFLICT(day) DO UPDATE SET payload=excluded.payload',
                      (summary['day'], _encode(summary)))
    state['events'] = []
    state['routine_days'] = []


def _remove(cache: sqlite3.Connection, start: int, end: int) -> None:
    cache.execute("DELETE FROM event_raw_candidate WHERE kind='multiday' AND start=? AND end=?", (start, end))


def replay_day(cache: sqlite3.Connection, *, day: int, revision: int,
               home: dict[str, Any] | None = None) -> None:
    """Replay one complete day, atomically storing its outputs and checkpoint."""
    if not cache.in_transaction:
        raise DayStoreError('replay requires an explicit cache transaction')
    rows = read_days(cache, before=day + 1, limit=1)
    if not rows or rows[0][0] != day or rows[0][1] != revision or not rows[0][2]:
        raise DayStoreError('complete day at required revision is unavailable')
    record = rows[0][3]
    _validate_day_checkpoint(day, record, complete=True)
    last_day, complete, state = _load(cache)
    if complete or (last_day is not None and day >= last_day):
        raise DayStoreError('replay days must be strictly descending')
    if record.get('complete') is not True:
        raise DayStoreError('invalid completed day record')
    aggregate = record.get('day')
    if aggregate is not None and (not isinstance(aggregate, dict) or aggregate.get('day') != day):
        raise DayStoreError('invalid day aggregate')
    cache.execute('SAVEPOINT event_replay_step')
    try:
        if aggregate is not None:
            accumulator.add_day_snapshot(state, aggregate, record.get('last_key'),
                                         remove_event=lambda start, end: _remove(cache, start, end), home=home)
        _drain(cache, state, day)
        checkpoint = _encode(state)
        cache.execute('INSERT INTO event_replay_checkpoint(day,payload) VALUES(?,?) '
                      'ON CONFLICT(day) DO UPDATE SET payload=excluded.payload', (day, checkpoint))
        cache.execute('INSERT INTO event_replay_state VALUES(1,?,0,?) '
                      'ON CONFLICT(singleton) DO UPDATE SET last_day=excluded.last_day, '
                      'complete=excluded.complete,payload=excluded.payload', (day, checkpoint))
        cache.execute('RELEASE event_replay_step')
    except BaseException:
        cache.execute('ROLLBACK TO event_replay_step')
        cache.execute('RELEASE event_replay_step')
        raise


def finish_replay(cache: sqlite3.Connection) -> None:
    """Finish the last group after all required days have been replayed."""
    if not cache.in_transaction:
        raise DayStoreError('replay requires an explicit cache transaction')
    _require_binding(cache)
    last_day, complete, state = _load(cache)
    if complete:
        return
    cache.execute('SAVEPOINT event_replay_step')
    try:
        accumulator.finish(state, remove_event=lambda start, end: _remove(cache, start, end))
        _drain(cache, state, last_day if last_day is not None else 0)
        cache.execute('INSERT INTO event_replay_state VALUES(1,?,1,?) '
                      'ON CONFLICT(singleton) DO UPDATE SET last_day=excluded.last_day, '
                      'complete=excluded.complete,payload=excluded.payload', (last_day, _encode(state)))
        cache.execute('RELEASE event_replay_step')
    except BaseException:
        cache.execute('ROLLBACK TO event_replay_step')
        cache.execute('RELEASE event_replay_step')
        raise
