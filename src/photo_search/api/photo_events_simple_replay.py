"""Rebuild the existing event state from persisted daily summaries."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
from collections.abc import Iterator

from photo_search.api import photo_events_accumulator, photo_events_replay
from photo_search.api.photo_events_day_scan import day_revision
from photo_search.api.photo_events_day_store import DayStoreError, _require_binding, read_days
from photo_search.api.photo_events_home_base import read_setting
from photo_search.api.photo_events_revisions import revision_head
from photo_search.api.photo_events_rules import DAY_MS, routine_window
from photo_search.api.photo_events_scan import EventScanInterrupted
from photo_search.api.photo_events_simple_update import finish


def initialize(cache: sqlite3.Connection) -> None:
    if not cache.in_transaction:
        raise DayStoreError('event replay requires a cache transaction')
    _require_binding(cache)
    cache.execute('CREATE TABLE IF NOT EXISTS event_raw_candidate '
                  '(ordinal INTEGER PRIMARY KEY AUTOINCREMENT,event_key TEXT NOT NULL,owner_day INTEGER NOT NULL, '
                  'kind TEXT NOT NULL,start INTEGER NOT NULL,end INTEGER NOT NULL,payload BLOB NOT NULL)')
    cache.execute('CREATE INDEX IF NOT EXISTS simple_candidate_interval ON event_raw_candidate(kind,start,end)')
    cache.execute('CREATE INDEX IF NOT EXISTS simple_candidate_start ON event_raw_candidate(start,end)')
    cache.execute('CREATE TABLE IF NOT EXISTS event_routine_day (day INTEGER PRIMARY KEY,payload BLOB NOT NULL)')
    cache.execute('CREATE TABLE IF NOT EXISTS event_replay_checkpoint (day INTEGER PRIMARY KEY,payload BLOB NOT NULL)')
    cache.execute('CREATE TABLE IF NOT EXISTS event_replay_state '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1),last_day INTEGER,complete INTEGER NOT NULL,payload BLOB NOT NULL)')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_window (low_day INTEGER PRIMARY KEY,payload BLOB NOT NULL)')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_replay '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1),phase TEXT NOT NULL,before_day INTEGER NOT NULL, '
                  'anchor INTEGER NOT NULL,checked INTEGER NOT NULL,eligible INTEGER NOT NULL)')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_home_replay '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL, setting TEXT NOT NULL)')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_home_applied '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL)')


def start(cache: sqlite3.Connection, catalog: sqlite3.Connection, *, today: dt.date) -> None:
    if not cache.in_transaction or not catalog.in_transaction or not isinstance(today, dt.date):
        raise DayStoreError('invalid event replay context')
    initialize(cache)
    job = cache.execute('SELECT target,phase FROM simple_update WHERE singleton=1').fetchone()
    tracking = cache.execute('SELECT generation,watermark,history_complete FROM simple_tracking WHERE singleton=1').fetchone()
    if (tracking is None or not tracking[2] or cache.execute('SELECT 1 FROM simple_replay').fetchone()
            or cache.execute('SELECT 1 FROM simple_dirty_day').fetchone()):
        raise DayStoreError('event dates are not ready for replay')
    head = revision_head(catalog)
    if job is None:
        if head.generation != tracking[0] or head.revision != tracking[1]:
            raise DayStoreError('event changes must be scanned before replay')
        cache.execute("INSERT INTO simple_update VALUES(1,?,?, -1,'ready')", (head.revision, head.revision))
    elif job[1] != 'ready' or job[0] != head.revision or head.generation != tracking[0]:
        raise DayStoreError('event changes must be scanned before replay')
    anchor = today.toordinal()
    cache.execute("INSERT INTO simple_replay VALUES(1,'clear',?,?,0,0)", (anchor, anchor))
    setting = read_setting(catalog)
    cache.execute('INSERT OR REPLACE INTO simple_home_replay VALUES(1,?,?)',
                  (setting['revision'], json.dumps(setting, separators=(',', ':'))))


def _check_cancelled(cancelled: threading.Event | None) -> None:
    if cancelled is not None and cancelled.is_set():
        raise EventScanInterrupted()


def _publication_rows(cursor: sqlite3.Cursor, cancelled: threading.Event | None) -> Iterator[tuple]:
    try:
        while True:
            _check_cancelled(cancelled)
            rows = cursor.fetchmany(64)
            if not rows:
                return
            yield from rows
    finally:
        cursor.close()


def step(cache: sqlite3.Connection, catalog: sqlite3.Connection, *, today: dt.date,
         cancelled: threading.Event | None = None) -> dict:
    """Replay at most one day, or clear up to 400 old intermediate rows."""
    if not cache.in_transaction or not catalog.in_transaction:
        raise DayStoreError('event replay requires both database snapshots')
    _require_binding(cache)
    work = cache.execute('SELECT phase,before_day,anchor,checked,eligible FROM simple_replay WHERE singleton=1').fetchone()
    job = cache.execute('SELECT target,phase FROM simple_update WHERE singleton=1').fetchone()
    tracking = cache.execute('SELECT generation FROM simple_tracking WHERE singleton=1').fetchone()
    if work is None or job is None or tracking is None or job[1] != 'ready':
        raise DayStoreError('event replay is unavailable')
    head = revision_head(catalog)
    if head.generation != tracking[0] or head.revision < job[0]:
        raise DayStoreError('event tracking identity changed or regressed')
    if head.revision != job[0]:
        cache.execute('DELETE FROM simple_replay WHERE singleton=1')
        cache.execute('DELETE FROM simple_update WHERE singleton=1')
        return {'phase': 'restart'}
    home_job = cache.execute('SELECT revision,setting FROM simple_home_replay WHERE singleton=1').fetchone()
    current_home = read_setting(catalog)
    if home_job is None or home_job[0] != current_home['revision']:
        cache.execute('DELETE FROM simple_replay WHERE singleton=1')
        cache.execute('DELETE FROM simple_home_replay WHERE singleton=1')
        return {'phase': 'restart'}
    setting = json.loads(home_job[1])
    if setting != current_home:
        raise DayStoreError('home base replay configuration mismatch')
    if work[0] == 'clear':
        remaining = 400
        for table in ('event_raw_candidate', 'event_routine_day', 'event_replay_checkpoint', 'event_replay_state', 'simple_window'):
            if not remaining:
                break
            deleted = cache.execute(f'DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} LIMIT ?)',
                                    (remaining,)).rowcount
            remaining -= deleted
        if remaining:
            cache.execute("UPDATE simple_replay SET phase='days' WHERE singleton=1")
        return {'phase': 'clear'}
    if work[0] == 'days':
        rows = read_days(cache, before=work[1], limit=1)
        if not rows:
            photo_events_replay.finish_replay(cache)
            cache.execute("UPDATE simple_replay SET phase='windows',before_day=anchor WHERE singleton=1")
            return {'phase': 'days', 'complete': True}
        day, revision, complete, record = rows[0]
        if not complete or day_revision(catalog, day) != revision:
            cache.execute('DELETE FROM simple_replay WHERE singleton=1')
            cache.execute('DELETE FROM simple_update WHERE singleton=1')
            return {'phase': 'restart'}
        baseline = cache.execute('SELECT 1 FROM simple_baseline WHERE singleton=1').fetchone()
        full = cache.execute('SELECT 1 FROM simple_full WHERE singleton=1').fetchone()
        photo_events_replay.replay_day(cache, day=day, revision=revision,
                                       home=setting if setting['enabled'] and (not baseline or full) else None)
        count = record['day']['count'] if record['day'] is not None else 0
        cache.execute('UPDATE simple_replay SET before_day=?,checked=checked+?,eligible=eligible+? WHERE singleton=1',
                      (day, record['scanned'], count))
        return {'phase': 'days', 'day': day, 'complete': False}
    if work[0] == 'windows':
        from photo_search.api import photo_events_routine

        newest = cache.execute('SELECT max(day) FROM event_routine_day WHERE day<?', (work[1],)).fetchone()[0]
        if newest is None:
            cache.execute("UPDATE simple_replay SET phase='publish' WHERE singleton=1")
            return {'phase': 'windows', 'complete': True}
        # Empty windows cannot contain a complete event. Jump to the next
        # populated window while retaining the original 90-day alignment.
        anchor = cache.execute('SELECT anchor FROM event_cache_meta WHERE singleton=1').fetchone()[0]
        if type(anchor) is not int or not 1 <= anchor <= 3_652_059:
            raise DayStoreError('invalid window anchor')
        low, high = routine_window(newest, anchor)
        if low < 0:
            cache.execute("UPDATE simple_replay SET phase='publish' WHERE singleton=1")
            return {'phase': 'windows', 'complete': True}
        days = [json.loads(row[0]) for row in cache.execute(
            'SELECT payload FROM event_routine_day WHERE day>=? AND day<? ORDER BY day DESC', (low, high))]
        candidates = [json.loads(row[0]) for row in cache.execute(
            'SELECT payload FROM event_raw_candidate WHERE start>=? AND start<? AND end<=? LIMIT 301',
            (low * DAY_MS, high * DAY_MS, high * DAY_MS))]
        if len(candidates) > 300:
            raise DayStoreError('routine window has too many candidates')
        decisions, complete = photo_events_routine.evaluate_window(days, candidates, low_day=low, complete=True)
        entry = {'complete': complete,
                 'decisions': [[start, end, reason] for (start, end), reason in decisions.items()],
                 'daily': [[day['day'], day['first'], day['last'], day.get('quality')] for day in days]}
        cache.execute('INSERT INTO simple_window VALUES(?,?)', (low, json.dumps(entry, separators=(',', ':')).encode()))
        cache.execute('UPDATE simple_replay SET before_day=? WHERE singleton=1', (low,))
        return {'phase': 'windows', 'low_day': low, 'complete': False}
    if work[0] == 'publish':
        from photo_search.api.photo_events import _new_state, _valid_state

        anchored_today = dt.date.fromordinal(work[2])
        if anchored_today > today:
            raise DayStoreError('event replay date is in the future')
        state = _new_state(anchored_today)
        anchor = cache.execute('SELECT anchor FROM event_cache_meta WHERE singleton=1').fetchone()[0]
        if type(anchor) is not int or not 1 <= anchor <= 3_652_059:
            raise DayStoreError('invalid window anchor')
        # Validate and release the previous snapshot before assembling its replacement.
        from photo_search.api.photo_events_simple_store import read
        _check_cancelled(cancelled)
        _, published = read(cache, catalog)
        if published is not None:
            if not _valid_state(published, today):
                raise DayStoreError('cached event state is invalid')
            published_anchor = published.get('routine_anchor_day', published['high'] // DAY_MS)
            if (published_anchor - anchor) % 90:
                raise DayStoreError('event window anchor incompatible with snapshot')
            del published
        _check_cancelled(cancelled)
        state['routine_anchor_day'] = anchor
        state['low'] = max(0, min(state['low'], routine_window(work[2] - 1, anchor)[0] * DAY_MS))
        earliest = cache.execute('SELECT min(day) FROM event_routine_day WHERE day<?', (work[2],)).fetchone()[0]
        if earliest is not None:
            state['low'] = max(0, routine_window(earliest, anchor)[0] * DAY_MS)
        state['complete'] = True
        state['history_exhausted'] = True
        state['progress'] = {'checked_assets': work[3], 'eligible_photos': work[4], 'earlier_unknown': False}
        accumulator = photo_events_accumulator.initial_state()
        events = cache.execute('SELECT payload FROM event_raw_candidate')
        accumulator['events'] = [json.loads(row[0]) for row in _publication_rows(events, cancelled)]
        minimum = cache.execute('SELECT min(low_day) FROM simple_window').fetchone()[0]
        days = cache.execute('SELECT payload FROM event_routine_day ORDER BY day DESC') if minimum is None else (
            cache.execute('SELECT payload FROM event_routine_day WHERE day<? ORDER BY day DESC', (minimum,)))
        accumulator['routine_days'] = [json.loads(row[0]) for row in _publication_rows(days, cancelled)]
        state['accumulator'] = accumulator
        windows = cache.execute('SELECT low_day,payload FROM simple_window')
        state['routine_windows'] = {str(low * DAY_MS): json.loads(payload)
                                    for low, payload in _publication_rows(windows, cancelled)}
        if not _valid_state(state, today):
            raise DayStoreError('rebuilt event state is invalid')
        _check_cancelled(cancelled)
        finish(cache, catalog, state=state)
        _check_cancelled(cancelled)
        baseline = cache.execute('SELECT 1 FROM simple_baseline WHERE singleton=1').fetchone()
        full = cache.execute('SELECT 1 FROM simple_full WHERE singleton=1').fetchone()
        if not baseline or full:
            cache.execute('INSERT INTO simple_home_applied VALUES(1,?) ON CONFLICT(singleton) '
                          'DO UPDATE SET revision=excluded.revision', (setting['revision'],))
        cache.execute('DELETE FROM simple_home_replay WHERE singleton=1')
        cache.execute('DELETE FROM simple_replay WHERE singleton=1')
        return {'phase': 'publish', 'complete': True, 'published_state': state}
    raise DayStoreError('invalid event replay phase')
