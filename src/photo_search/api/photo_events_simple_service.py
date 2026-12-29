"""On-demand simplified event workflow with a single durable snapshot."""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from photo_search.api import (
    photo_events_simple_display,
    photo_events_simple_replay,
    photo_events_simple_store,
    photo_events_simple_update,
)
from photo_search.api.photo_events_cache import (
    EventCacheFile,
    incremental_binding,
    snapshot_binding,
)
from photo_search.api.photo_events_day_store import DayStoreError, set_window_anchor
from photo_search.api.photo_events_home_base import read_setting
from photo_search.api.photo_events_revisions import decision_revision, revision_head
from photo_search.api.photo_events_rules import DAY_MS
from photo_search.api.photo_events_scan import EventScanInterrupted, next_scan_candidate


class SimpleEventService:
    def __init__(self, database: Path, data_root: Path):
        self.database, self.data_root = Path(database), Path(data_root)
        self.path = self.data_root / 'cache' / 'photo-events-simple.db'
        self._memo: tuple[Any, dict[str, Any]] | None = None

    def _identity(self) -> tuple[int, int, int, int, int] | None:
        try:
            info = self.path.stat()
            if not info.st_ino:
                return None
            return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        except OSError:
            return None

    @staticmethod
    def _pending_work(cache: sqlite3.Connection) -> bool:
        if any(cache.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone()
               for table in ('simple_full', 'simple_history', 'simple_update', 'simple_pause')):
            return True
        if cache.execute('SELECT 1 FROM simple_calendar WHERE needs_replay=1 LIMIT 1').fetchone():
            return True
        replay_table = cache.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='simple_replay'").fetchone()
        return bool(replay_table and cache.execute('SELECT 1 FROM simple_replay LIMIT 1').fetchone())

    @contextmanager
    def _cache(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        cache = sqlite3.connect(self.path, isolation_level=None, timeout=0.075)
        try:
            cache.execute('PRAGMA busy_timeout=75')
            cache.execute('BEGIN IMMEDIATE')
            yield cache
            cache.execute('COMMIT')
        except BaseException:
            if cache.in_transaction:
                cache.execute('ROLLBACK')
            raise
        finally:
            cache.close()

    def _prepare(self, cache: sqlite3.Connection, catalog: sqlite3.Connection, *, today: dt.date) -> None:
        photo_events_simple_store.initialize(cache, binding=incremental_binding(catalog, self.database, self.data_root))
        exists = cache.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='simple_tracking'").fetchone()
        if exists:
            photo_events_simple_update.initialize(cache, head=revision_head(catalog), history_complete=False)
            self._ensure_anchor(cache, today=today)
            return
        legacy = EventCacheFile(self.data_root)
        if legacy.path.exists():
            if not photo_events_simple_store.import_legacy(cache, catalog, legacy=legacy,
                                                          binding=snapshot_binding(catalog, self.database, self.data_root),
                                                          today=today):
                raise DayStoreError('legacy event cache requires an explicitly confirmed rebuild')
        else:
            photo_events_simple_update.initialize(cache, head=revision_head(catalog), history_complete=False)
            # Record future-dated assets once as well; replay excludes them
            # until their calendar date arrives.
            photo_events_simple_update.start_history(cache, upper_day=3_652_059)
        self._ensure_anchor(cache, today=today)

    @staticmethod
    def _ensure_anchor(cache: sqlite3.Connection, *, today: dt.date) -> None:
        from photo_search.api.photo_events import _valid_state

        row = cache.execute('SELECT anchor FROM event_cache_meta WHERE singleton=1').fetchone()
        if row is None:
            raise DayStoreError('event cache is not bound')
        anchor = row[0]
        if anchor is not None:
            set_window_anchor(cache, anchor)
            return
        snapshot = cache.execute('SELECT payload FROM simple_snapshot WHERE singleton=1').fetchone()
        baseline = cache.execute('SELECT payload FROM simple_baseline WHERE singleton=1').fetchone()
        state = None
        if snapshot or baseline:
            try:
                state = json.loads((snapshot or baseline)[0])
            except (ValueError, TypeError, UnicodeError, RecursionError) as error:
                raise DayStoreError('simple event cache is corrupt') from error
            if not _valid_state(state, today):
                raise DayStoreError('simple event cache is corrupt')
        anchor = state.get('routine_anchor_day', state['high'] // DAY_MS) if state else today.toordinal()
        set_window_anchor(cache, anchor)
        # Restart old moving-window intermediates, preserving the update and summaries.
        replay = cache.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='simple_replay'").fetchone()
        if replay:
            cache.execute('DELETE FROM simple_replay WHERE singleton=1')

    @staticmethod
    def _check_snapshot_anchor(cache: sqlite3.Connection, current: dict[str, Any]) -> None:
        anchor = cache.execute('SELECT anchor FROM event_cache_meta WHERE singleton=1').fetchone()[0]
        current_anchor = current.get('routine_anchor_day', current['high'] // DAY_MS)
        if type(anchor) is not int or (current_anchor - anchor) % 90:
            raise DayStoreError('event window anchor incompatible with snapshot')

    def _discover_calendar(self, cache: sqlite3.Connection, catalog: sqlite3.Connection, *, today: dt.date) -> None:
        """Discover newly arrived dates that predate the tracking migration."""
        cache.execute('CREATE TABLE IF NOT EXISTS simple_calendar '
                      '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), checked_until INTEGER NOT NULL, '
                      'needs_replay INTEGER NOT NULL CHECK(needs_replay IN (0,1)))')
        row = cache.execute('SELECT checked_until,needs_replay FROM simple_calendar WHERE singleton=1').fetchone()
        if row is None:
            baseline = cache.execute('SELECT cutoff_day FROM simple_baseline WHERE singleton=1').fetchone()
            current = cache.execute('SELECT payload FROM simple_snapshot WHERE singleton=1').fetchone()
            initial = int(baseline[0]) if baseline else today.toordinal()
            if current is not None:
                try:
                    initial = int(json.loads(current[0])['high']) // DAY_MS
                except (ValueError, TypeError, KeyError, UnicodeError, RecursionError) as error:
                    raise DayStoreError('invalid event snapshot') from error
            cache.execute('INSERT INTO simple_calendar VALUES(1,?,0)', (initial,))
            row = (initial, 0)
        target = today.toordinal()
        if row[0] >= target or row[1] or cache.execute('SELECT 1 FROM simple_history').fetchone():
            return
        if cache.execute('SELECT 1 FROM simple_update').fetchone() or cache.execute('SELECT 1 FROM simple_full').fetchone():
            return
        candidate = next_scan_candidate(catalog, row[0] * DAY_MS, target * DAY_MS)
        if candidate is not None:
            photo_events_simple_update.start_history(cache, upper_day=target, lower_day=row[0], continuation=True)
            cache.execute('UPDATE simple_calendar SET checked_until=?,needs_replay=1 WHERE singleton=1', (target,))
        else:
            cache.execute('UPDATE simple_calendar SET checked_until=? WHERE singleton=1', (target,))

    def _step(self, cache: sqlite3.Connection, catalog: sqlite3.Connection, *, today: dt.date,
              cancelled: Any = None, limit: int = 400) -> dict[str, Any]:
        full = cache.execute('SELECT phase,anchor FROM simple_full WHERE singleton=1').fetchone()
        if full and full[0] == 'clear':
            remaining = 400
            for table in ('event_day_build', 'simple_dirty_day', 'simple_history', 'simple_update'):
                if not remaining:
                    break
                removed = cache.execute(f'DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} LIMIT ?)',
                                        (remaining,)).rowcount
                remaining -= removed
            replay_table = cache.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='simple_replay'").fetchone()
            if remaining and replay_table:
                remaining -= cache.execute('DELETE FROM simple_replay WHERE singleton=1').rowcount
            if remaining:
                cache.execute('UPDATE simple_tracking SET watermark=0,history_complete=0 WHERE singleton=1')
                photo_events_simple_update.start_history(cache, upper_day=3_652_059)
                cache.execute("UPDATE simple_full SET phase='history' WHERE singleton=1")
            return {'phase': 'clear_full'}
        if cache.execute('SELECT 1 FROM simple_history').fetchone():
            return photo_events_simple_update.history_step(cache, catalog, cancelled=cancelled, limit=limit)
        replay = cache.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='simple_replay'").fetchone()
        if replay and cache.execute('SELECT 1 FROM simple_replay').fetchone():
            result = photo_events_simple_replay.step(cache, catalog, today=today, cancelled=cancelled)
            if result['phase'] == 'publish':
                cache.execute('UPDATE simple_calendar SET needs_replay=0 WHERE singleton=1')
                if full:
                    cache.execute('DELETE FROM simple_baseline WHERE singleton=1')
                    cache.execute('DELETE FROM simple_full WHERE singleton=1')
            return result
        job = cache.execute('SELECT phase,target FROM simple_update WHERE singleton=1').fetchone()
        if job:
            if job[0] == 'ready':
                head = revision_head(catalog)
                if head.revision > job[1]:
                    # Rescan any newly changed dates instead of repeatedly
                    # trying to replay a captured head that is already stale.
                    cache.execute('DELETE FROM simple_update WHERE singleton=1')
                    return {'phase': 'restart'}
                photo_events_simple_replay.start(cache, catalog, today=today)
                return {'phase': 'start_replay'}
            return photo_events_simple_update.step(cache, catalog, cancelled=cancelled, limit=limit)
        if photo_events_simple_update.start(cache, catalog):
            return {'phase': 'start_update'}
        setting = read_setting(catalog)
        applied = cache.execute('SELECT revision FROM simple_home_applied WHERE singleton=1').fetchone()
        baseline = cache.execute('SELECT 1 FROM simple_baseline WHERE singleton=1').fetchone()
        if (applied[0] if applied else 0) != setting['revision'] and not baseline:
            photo_events_simple_replay.start(cache, catalog, today=today)
            return {'phase': 'start_replay'}
        if cache.execute('SELECT 1 FROM simple_calendar WHERE singleton=1 AND needs_replay=1').fetchone():
            photo_events_simple_replay.start(cache, catalog, today=today)
            return {'phase': 'start_replay'}
        _, current = photo_events_simple_store.read(cache, catalog)
        if current is not None and self._time_refresh(cache, current, today):
            photo_events_simple_replay.start(cache, catalog, today=today)
            return {'phase': 'start_replay'}
        if (not cache.execute('SELECT 1 FROM simple_snapshot').fetchone()
                and not cache.execute('SELECT 1 FROM simple_baseline').fetchone()):
            photo_events_simple_replay.start(cache, catalog, today=today)
            return {'phase': 'start_replay'}
        return {'phase': 'current'}

    @staticmethod
    def _time_refresh(cache: sqlite3.Connection, current: dict[str, Any], today: dt.date) -> bool:
        high = current.get('high')
        if type(high) is not int or high < 0 or high % DAY_MS:
            raise DayStoreError('invalid event snapshot range')
        return bool(cache.execute('SELECT 1 FROM event_day_build WHERE day>=? AND day<? AND complete=1 LIMIT 1',
                                  (high // DAY_MS, today.toordinal())).fetchone())

    def _view(self, cache: sqlite3.Connection, catalog: sqlite3.Connection, *, today: dt.date,
              published_state: dict[str, Any] | None = None) -> dict[str, Any]:
        from photo_search.api import photo_events_ignored
        from photo_search.api.photo_events import _display, _new_state, _valid_state

        baseline_status, baseline = photo_events_simple_store.read_baseline(cache, catalog)
        if baseline is not None and not _valid_state(baseline, today):
            raise DayStoreError('cached event state is invalid')
        if published_state is None:
            current_status, current = photo_events_simple_store.read(cache, catalog)
            if current is not None and not _valid_state(current, today):
                raise DayStoreError('cached event state is invalid')
        else:
            # Already validated and published under these same two transactions.
            current_status, current = 'current', published_state
        if current is not None:
            self._check_snapshot_anchor(cache, current)
        hidden, kept = photo_events_ignored.decisions(catalog)
        binding = snapshot_binding(catalog, self.database, self.data_root)
        job = cache.execute('SELECT phase FROM simple_update WHERE singleton=1').fetchone()
        history = cache.execute('SELECT 1 FROM simple_history WHERE singleton=1').fetchone()
        replay_table = cache.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='simple_replay'").fetchone()
        replay = replay_table and cache.execute('SELECT 1 FROM simple_replay WHERE singleton=1').fetchone()
        full = cache.execute('SELECT 1 FROM simple_full WHERE singleton=1').fetchone()
        time_refresh = current is not None and self._time_refresh(cache, current, today)
        calendar = cache.execute('SELECT needs_replay FROM simple_calendar WHERE singleton=1').fetchone()
        setting = read_setting(catalog)
        applied = cache.execute('SELECT revision FROM simple_home_applied WHERE singleton=1').fetchone()
        home_pending = (applied[0] if applied else 0) != setting['revision']
        home_rebuild = bool(baseline is not None and setting['enabled'] and not
                            (full or history or job or replay or time_refresh or (calendar and calendar[0])
                             or baseline_status == 'pending' or current_status == 'pending'))
        pending = bool(full or history or job or replay or time_refresh or (calendar and calendar[0])
                       or baseline_status == 'pending' or current_status == 'pending'
                       or (home_pending and baseline is None))
        if baseline is None and current is None:
            result = _display(_new_state(today), binding, frozenset(kept))
        else:
            result = photo_events_simple_display.render(baseline, current, binding=binding,
                                                        kept=frozenset(kept), pending=pending)
        for field in ('events', 'suppressed_events'):
            result[field] = [event for event in result[field] if not photo_events_ignored.identities(event).intersection(hidden)]
        result['updating'] = pending
        result['simple_mode'] = True
        result['home_base_revision'] = setting['revision']
        result['home_base_pending'] = bool(home_pending and (baseline is None or setting['enabled']))
        result['home_base_requires_rebuild'] = home_rebuild
        result['has_saved_result'] = baseline is not None or current is not None
        if pending:
            incomplete = cache.execute('SELECT day,payload FROM event_day_build WHERE complete=0 '
                                       'ORDER BY day DESC LIMIT 1').fetchone()
            if incomplete is not None:
                try:
                    checked = json.loads(incomplete[1])['scanned']
                    if type(checked) is not int or checked < 0:
                        raise ValueError('invalid scan count')
                    result['update_progress'] = {'phase': 'scan', 'day': int(incomplete[0]),
                                                 'checked': checked}
                except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
                    # A damaged progress-only record must not prevent a
                    # confirmed rebuild from clearing it in bounded batches.
                    result['update_progress'] = {'phase': 'prepare', 'checked': 0}
            elif replay:
                row = cache.execute('SELECT phase,checked FROM simple_replay WHERE singleton=1').fetchone()
                result['update_progress'] = {'phase': 'replay', 'checked': int(row[1])}
            else:
                result['update_progress'] = {'phase': 'prepare', 'checked': 0}
        result['paused'] = bool(cache.execute('SELECT 1 FROM simple_pause WHERE singleton=1').fetchone())
        result['requires_rebuild'] = bool((job and job[0] == 'historical') or home_rebuild)
        if pending:
            result['complete'] = bool(result['requires_rebuild'])
            result['can_scan_older'] = False
        result['paused_reason'] = None
        return result

    def start_full(self, catalog: Any, *, today: dt.date, confirmed: bool) -> None:
        if confirmed is not True:
            raise DayStoreError('full event rebuild requires confirmation')
        try:
            self._start_full(catalog, today=today)
        except (DayStoreError, sqlite3.DatabaseError) as error:
            invalid_binding = isinstance(error, DayStoreError) and str(error) in {
                'simple event cache identity mismatch', 'event tracking identity changed or regressed',
                'simple event cache is corrupt', 'invalid event snapshot', 'invalid legacy baseline',
                'invalid window anchor',
            }
            corrupt = isinstance(error, sqlite3.DatabaseError) and getattr(error, 'sqlite_errorcode', None) in {
                sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB,
            }
            if not (invalid_binding or corrupt) or not self.path.is_file():
                raise
            # SQLite sidecars might contain committed data; refuse to separate
            # them from a damaged cache. The old database is otherwise retained.
            if any(Path(str(self.path) + suffix).exists() for suffix in ('-wal', '-shm', '-journal')):
                raise DayStoreError('event cache recovery requires closed database sidecars') from error
            preserved = self.path.with_name(f'{self.path.stem}.preserved-{uuid.uuid4().hex}.db')
            os.replace(self.path, preserved)
            self._memo = None
            self._start_full(catalog, today=today)

    def _start_full(self, catalog: Any, *, today: dt.date) -> None:
        with catalog.read_snapshot() as source, self._cache() as cache:
            photo_events_simple_store.initialize(cache, binding=incremental_binding(source, self.database, self.data_root))
            photo_events_simple_update.initialize(cache, head=revision_head(source), history_complete=False)
            from photo_search.api.photo_events import _valid_state

            # A syntactically valid snapshot can still belong to another
            # tracking generation or a regressed database history.
            photo_events_simple_store.read(cache, source)
            photo_events_simple_store.read_baseline(cache, source)
            verified = {}
            for table in ('simple_snapshot', 'simple_baseline'):
                row = cache.execute(f'SELECT payload FROM {table} WHERE singleton=1').fetchone()
                if row is not None:
                    try:
                        state = json.loads(row[0])
                    except (ValueError, TypeError, UnicodeError, RecursionError) as error:
                        raise DayStoreError('simple event cache is corrupt') from error
                    if not _valid_state(state, today):
                        raise DayStoreError('simple event cache is corrupt')
                    verified[table] = state
            if not verified:
                legacy = EventCacheFile(self.data_root)
                if legacy.path.exists():
                    previous = legacy.load(snapshot_binding(source, self.database, self.data_root))
                    if _valid_state(previous, today):
                        head = revision_head(source)
                        photo_events_simple_store.publish(cache, source, head=head, state=previous)
                        verified['simple_snapshot'] = previous
            # A confirmed rebuild may recover the anchor from a verified
            # published snapshot. Ordinary reads never alter a damaged anchor.
            anchor = cache.execute('SELECT anchor FROM event_cache_meta WHERE singleton=1').fetchone()[0]
            repaired = False
            authoritative = verified.get('simple_snapshot') or verified.get('simple_baseline')
            if authoritative is not None and anchor is not None:
                expected = authoritative.get('routine_anchor_day', authoritative['high'] // DAY_MS)
                if type(anchor) is not int or not 1 <= anchor <= 3_652_059 or (anchor - expected) % 90:
                    cache.execute('UPDATE event_cache_meta SET anchor=? WHERE singleton=1', (expected,))
                    repaired = True
            self._ensure_anchor(cache, today=today)
            if cache.execute('SELECT 1 FROM simple_full').fetchone():
                if not repaired:
                    raise DayStoreError('full event rebuild is already active')
            else:
                cache.execute("INSERT INTO simple_full VALUES(1,'clear',?)", (today.toordinal(),))
            cache.execute('DELETE FROM simple_pause WHERE singleton=1')
        self._memo = None

    def set_paused(self, catalog: Any, *, today: dt.date, paused: bool) -> None:
        if type(paused) is not bool:
            raise DayStoreError('invalid event pause state')
        with catalog.read_snapshot() as source, self._cache() as cache:
            self._prepare(cache, source, today=today)
            self._discover_calendar(cache, source, today=today)
            if paused:
                cache.execute('INSERT OR IGNORE INTO simple_pause VALUES(1)')
            else:
                cache.execute('DELETE FROM simple_pause WHERE singleton=1')
        self._memo = None

    def run(self, catalog: Any, *, today: dt.date, scan: bool = False) -> dict[str, Any]:
        before = self._identity()
        memo_key = None
        memo_hit = False
        with catalog.read_snapshot() as source, self._cache() as cache:
            self._prepare(cache, source, today=today)
            self._discover_calendar(cache, source, today=today)
            binding = snapshot_binding(source, self.database, self.data_root)
            memo_key = (binding, revision_head(source), decision_revision(source), today, before, read_setting(source)['revision'])
            blocked = False
            published_state = None
            cancelled = getattr(catalog, '_catalog_cancel_event', None) if scan else None
            if scan and not cache.execute('SELECT 1 FROM simple_pause WHERE singleton=1').fetchone():
                self._memo = None
                remaining = 400
                deadline = time.monotonic() + 0.2
                for _ in range(100):
                    if cancelled is not None and cancelled.is_set():
                        raise EventScanInterrupted()
                    step = self._step(cache, source, today=today,
                                      cancelled=cancelled, limit=remaining)
                    if step['phase'] == 'publish':
                        published_state = step['published_state']
                        break
                    remaining -= step.get('processed', 0)
                    blocked = bool(step.get('blocked'))
                    if (remaining <= 0 or blocked or step['phase'] in {'current', 'historical_update_required'}
                            or time.monotonic() >= deadline):
                        break
                if cancelled is not None and cancelled.is_set():
                    raise EventScanInterrupted()
            if (not scan and before is not None and self._memo is not None and self._memo[0] == memo_key
                    and not self._pending_work(cache)):
                result = copy.deepcopy(self._memo[1])
                memo_hit = True
            else:
                result = self._view(cache, source, today=today, published_state=published_state)
            if cancelled is not None and cancelled.is_set():
                raise EventScanInterrupted()
            if blocked:
                result['paused_reason'] = 'budget'
            source_binding = binding
        # Do not return an authoritative snapshot if the Catalog changed after
        # the source transaction was released.
        with catalog.read_snapshot() as source:
            if (snapshot_binding(source, self.database, self.data_root) != source_binding
                    or revision_head(source) != memo_key[1] or decision_revision(source) != memo_key[2]
                    or read_setting(source)['revision'] != memo_key[5]):
                result['updating'] = True
                result['complete'] = False
                self._memo = None
                return result
        after = self._identity()
        if not scan and before is not None and after != before:
            result['updating'] = True
            result['complete'] = False
            self._memo = None
        elif after is not None and not result.get('updating') and not memo_hit:
            encoded = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            if len(encoded) <= 4 * 1_048_576:
                self._memo = ((memo_key[0], memo_key[1], memo_key[2], memo_key[3], after, memo_key[5]), copy.deepcopy(result))
            else:
                self._memo = None
        return result

    def current_display(self, catalog: sqlite3.Connection, *, today: dt.date) -> dict[str, Any]:
        """Recheck a display in an existing Catalog read or write transaction."""
        if not catalog.in_transaction:
            raise DayStoreError('event validity requires a Catalog transaction')
        before = self._identity()
        with self._cache() as cache:
            self._prepare(cache, catalog, today=today)
            calendar = cache.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='simple_calendar'").fetchone()
            clock = cache.execute('SELECT checked_until FROM simple_calendar WHERE singleton=1').fetchone() if calendar else None
            clock_changed = clock is None or clock[0] < today.toordinal()
            self._discover_calendar(cache, catalog, today=today)
            key = (snapshot_binding(catalog, self.database, self.data_root), revision_head(catalog),
                   decision_revision(catalog), today, before, read_setting(catalog)['revision'])
            memo_hit = (not clock_changed and before is not None and self._memo is not None and self._memo[0] == key
                        and not self._pending_work(cache))
            if memo_hit:
                result = copy.deepcopy(self._memo[1])
            else:
                result = self._view(cache, catalog, today=today)
        if result['updating']:
            raise DayStoreError('event results are being updated')
        after = self._identity()
        if before is not None and before != after and not clock_changed:
            self._memo = None
            raise DayStoreError('event results changed while checking')
        if memo_hit:
            return result
        if before is not None and before == after:
            encoded = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            if len(encoded) <= 4 * 1_048_576:
                self._memo = (key, copy.deepcopy(result))
        return result

    def prepare_write(self, catalog: Any, *, today: dt.date) -> dict[str, Any]:
        """Compute the display before acquiring the Catalog write lock."""
        with catalog.read_snapshot() as source:
            result = self.current_display(source, today=today)
            return {'display': result, 'head': revision_head(source), 'decisions': decision_revision(source),
                    'binding': snapshot_binding(source, self.database, self.data_root),
                    'home_revision': read_setting(source)['revision']}

    def validate_write(self, connection: sqlite3.Connection, proof: dict[str, Any]) -> None:
        """Reject intervening input or human-decision writes in the transaction."""
        if (not connection.in_transaction or revision_head(connection) != proof['head']
                or decision_revision(connection) != proof['decisions']
                or read_setting(connection)['revision'] != proof['home_revision']
                or snapshot_binding(connection, self.database, self.data_root) != proof['binding']):
            raise DayStoreError('event results changed before the write')
