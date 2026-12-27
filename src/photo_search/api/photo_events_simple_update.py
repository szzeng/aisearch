"""Discover and rescan changed dates for the simplified event cache."""
from __future__ import annotations

import sqlite3
from typing import Any

from photo_search.api.photo_events_day_scan import day_revision, scan_day_step
from photo_search.api.photo_events_day_store import DayStoreError, _require_binding, read_days
from photo_search.api.photo_events_revisions import RevisionHead, revision_head
from photo_search.api.photo_events_rules import DAY_MS
from photo_search.api.photo_events_scan import EventScanBudgetExceeded, next_scan_candidate
from photo_search.api.photo_events_simple_store import publish

PAGE_DAYS = 100


def initialize(cache: sqlite3.Connection, *, head: RevisionHead, history_complete: bool) -> None:
    if not cache.in_transaction or type(history_complete) is not bool:
        raise DayStoreError('invalid event update context')
    _require_binding(cache)
    cache.execute('CREATE TABLE IF NOT EXISTS simple_tracking '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation TEXT NOT NULL, '
                  'watermark INTEGER NOT NULL CHECK(watermark>=0), history_complete INTEGER NOT NULL '
                  'CHECK(history_complete IN (0,1)))')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_update '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), target INTEGER NOT NULL, '
                  'cursor_revision INTEGER NOT NULL, cursor_day INTEGER NOT NULL, phase TEXT NOT NULL)')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_dirty_day '
                  '(day INTEGER PRIMARY KEY CHECK(day>=0), revision INTEGER NOT NULL CHECK(revision>0))')
    cache.execute('CREATE TABLE IF NOT EXISTS simple_history '
                  '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), upper_day INTEGER NOT NULL CHECK(upper_day>=0), '
                  'lower_day INTEGER NOT NULL DEFAULT 0 CHECK(lower_day>=0))')
    if 'lower_day' not in {row[1] for row in cache.execute('PRAGMA table_info(simple_history)')}:
        cache.execute('ALTER TABLE simple_history ADD COLUMN lower_day INTEGER NOT NULL DEFAULT 0 CHECK(lower_day>=0)')
    cache.execute('INSERT OR IGNORE INTO simple_tracking VALUES(1,?,0,?)',
                  (head.generation, int(history_complete)))
    tracking = cache.execute('SELECT generation,watermark FROM simple_tracking WHERE singleton=1').fetchone()
    if tracking[0] != head.generation or tracking[1] > head.revision:
        raise DayStoreError('event tracking identity changed or regressed')


def start_history(cache: sqlite3.Connection, *, upper_day: int, lower_day: int = 0, continuation: bool = False) -> None:
    """Explicitly start a first-use or user-confirmed historical scan."""
    if (not cache.in_transaction or type(upper_day) is not int or not 1 <= upper_day <= 3_652_059
            or type(lower_day) is not int or not 0 <= lower_day < upper_day or type(continuation) is not bool):
        raise DayStoreError('invalid event history boundary')
    tracking = cache.execute('SELECT history_complete FROM simple_tracking WHERE singleton=1').fetchone()
    if tracking is None or (tracking[0] and not continuation) or cache.execute('SELECT 1 FROM simple_history').fetchone():
        raise DayStoreError('event history is unavailable')
    cache.execute('INSERT INTO simple_history(singleton,upper_day,lower_day) VALUES(1,?,?)', (upper_day, lower_day))


def _scan(cache: sqlite3.Connection, catalog: sqlite3.Connection, *, day: int, limit: int, cancelled: Any) -> tuple[dict, int, bool]:
    rows = read_days(cache, before=day + 1, limit=1)
    prior = rows[0] if rows and rows[0][0] == day and rows[0][1] == day_revision(catalog, day) else None
    state = prior[3] if prior else None
    try:
        result = scan_day_step(catalog, cache, day=day, cancelled=cancelled, limit=limit)
    except ValueError as error:
        if isinstance(error, DayStoreError):
            raise
        raise DayStoreError('invalid day scan checkpoint') from error
    processed = result['scanned'] - (state['scanned'] if state else 0)
    return result, processed, bool(state == result and not result['complete'])


def history_step(cache: sqlite3.Connection, catalog: sqlite3.Connection, *, cancelled: Any = None,
                 limit: int = 400) -> dict:
    """Scan one bounded batch of the next older day and persist the cursor."""
    if not cache.in_transaction or not catalog.in_transaction:
        raise DayStoreError('event history requires both database snapshots')
    _require_binding(cache)
    history = cache.execute('SELECT upper_day,lower_day FROM simple_history WHERE singleton=1').fetchone()
    tracking = cache.execute('SELECT generation FROM simple_tracking WHERE singleton=1').fetchone()
    if history is None or tracking is None or revision_head(catalog).generation != tracking[0]:
        raise DayStoreError('event history identity changed or is unavailable')
    try:
        candidate = next_scan_candidate(catalog, history[1] * DAY_MS, history[0] * DAY_MS,
                                        cancelled=cancelled) if history[0] > history[1] else None
    except EventScanBudgetExceeded:
        return {'phase': 'history', 'complete': False, 'blocked': True}
    if candidate is None:
        cache.execute('UPDATE simple_tracking SET history_complete=1 WHERE singleton=1')
        cache.execute('DELETE FROM simple_history WHERE singleton=1')
        return {'phase': 'history', 'complete': True}
    day = int(candidate[1]) // DAY_MS
    result, processed, blocked = _scan(cache, catalog, day=day, limit=limit, cancelled=cancelled)
    if result['complete']:
        cache.execute('UPDATE simple_history SET upper_day=? WHERE singleton=1', (day,))
    return {'phase': 'history', 'day': day, 'scanned': result['scanned'], 'complete': False,
            'processed': processed, 'blocked': blocked}


def start(cache: sqlite3.Connection, catalog: sqlite3.Connection) -> bool:
    """Capture a head; return false without scanning if no input changed."""
    if not cache.in_transaction or not catalog.in_transaction:
        raise DayStoreError('event update requires both database snapshots')
    _require_binding(cache)
    head = revision_head(catalog)
    tracking = cache.execute('SELECT generation,watermark,history_complete FROM simple_tracking WHERE singleton=1').fetchone()
    if tracking is None or tracking[0] != head.generation or tracking[1] > head.revision:
        raise DayStoreError('event tracking identity changed or regressed')
    if not tracking[2]:
        raise DayStoreError('initial event history is incomplete')
    if cache.execute('SELECT 1 FROM simple_update').fetchone():
        raise DayStoreError('event update already exists')
    if tracking[1] == head.revision and not cache.execute('SELECT 1 FROM simple_dirty_day').fetchone():
        return False
    # The persisted watermark already includes every day at that revision.
    cache.execute("INSERT INTO simple_update VALUES(1,?,?,3652059,'discover')", (head.revision, tracking[1]))
    return True


def step(cache: sqlite3.Connection, catalog: sqlite3.Connection, *, cancelled: Any = None, limit: int = 400) -> dict:
    """Commit at most one changed-date page or one date-scan batch."""
    if not cache.in_transaction or not catalog.in_transaction:
        raise DayStoreError('event update requires both database snapshots')
    _require_binding(cache)
    job = cache.execute('SELECT target,cursor_revision,cursor_day,phase FROM simple_update WHERE singleton=1').fetchone()
    tracking = cache.execute('SELECT generation,watermark FROM simple_tracking WHERE singleton=1').fetchone()
    if job is None or tracking is None:
        raise DayStoreError('event update is unavailable')
    head = revision_head(catalog)
    if head.generation != tracking[0] or head.revision < job[0]:
        raise DayStoreError('event tracking identity changed or regressed')
    if job[3] == 'discover':
        rows = catalog.execute('SELECT revision,day FROM photo_event_day_revision '
                               'WHERE (revision,day)>(?,?) AND revision<=? '
                               'ORDER BY revision,day LIMIT ?', (job[1], job[2], job[0], PAGE_DAYS)).fetchall()
        cache.executemany('INSERT INTO simple_dirty_day VALUES(?,?) ON CONFLICT(day) DO UPDATE SET '
                          'revision=max(simple_dirty_day.revision,excluded.revision)',
                          [(day, revision) for revision, day in rows])
        if len(rows) < PAGE_DAYS:
            old = cache.execute('SELECT cutoff_day FROM simple_baseline WHERE singleton=1').fetchone()
            historical = old is not None and not cache.execute('SELECT 1 FROM simple_full').fetchone() and cache.execute(
                'SELECT 1 FROM simple_dirty_day WHERE day<? LIMIT 1', (old[0],)).fetchone()
            phase = 'historical' if historical else 'scan'
            cache.execute('UPDATE simple_update SET phase=? WHERE singleton=1', (phase,))
        else:
            cache.execute('UPDATE simple_update SET cursor_revision=?,cursor_day=? WHERE singleton=1', rows[-1])
        return {'phase': 'discover', 'days': len(rows)}
    if job[3] == 'scan':
        day = cache.execute('SELECT day,revision FROM simple_dirty_day ORDER BY day DESC LIMIT 1').fetchone()
        if day is None:
            if head.revision != job[0]:
                cache.execute('DELETE FROM simple_update WHERE singleton=1')
                return {'phase': 'restart'}
            cache.execute("UPDATE simple_update SET phase='ready' WHERE singleton=1")
            return {'phase': 'ready'}
        current = day_revision(catalog, day[0])
        if current != day[1]:
            cache.execute('DELETE FROM simple_update WHERE singleton=1')
            return {'phase': 'restart'}
        result, processed, blocked = _scan(cache, catalog, day=day[0], limit=limit, cancelled=cancelled)
        if result['complete']:
            cache.execute('DELETE FROM simple_dirty_day WHERE day=? AND revision=?', day)
        return {'phase': 'scan', 'day': day[0], 'scanned': result['scanned'], 'complete': result['complete'],
                'processed': processed, 'blocked': blocked}
    if job[3] == 'ready':
        return {'phase': 'ready'}
    if job[3] == 'historical':
        return {'phase': 'historical_update_required'}
    raise DayStoreError('invalid event update phase')


def finish(cache: sqlite3.Connection, catalog: sqlite3.Connection, *, state: dict[str, Any]) -> None:
    """Publish a rebuilt display and advance its input watermark together."""
    if not cache.in_transaction or not catalog.in_transaction:
        raise DayStoreError('event update requires both database snapshots')
    job = cache.execute('SELECT target,phase FROM simple_update WHERE singleton=1').fetchone()
    tracking = cache.execute('SELECT generation FROM simple_tracking WHERE singleton=1').fetchone()
    if job is None or tracking is None or job[1] != 'ready' or cache.execute('SELECT 1 FROM simple_dirty_day').fetchone():
        raise DayStoreError('event update is incomplete')
    head = RevisionHead(tracking[0], job[0])
    publish(cache, catalog, head=head, state=state)
    cache.execute('UPDATE simple_baseline SET revision=? WHERE singleton=1', (head.revision,))
    cache.execute('UPDATE simple_tracking SET watermark=? WHERE singleton=1', (head.revision,))
    cache.execute('DELETE FROM simple_update WHERE singleton=1')
