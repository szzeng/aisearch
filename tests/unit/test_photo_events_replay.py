import json
import sqlite3

import pytest

from photo_search.api import photo_events_accumulator as accumulator
from photo_search.api.photo_events_day_store import DayStoreError, bind, initialize, save_day
from photo_search.api.photo_events_replay import finish_replay, replay_day
from photo_search.api.photo_events_routine import evaluate_window
from photo_search.api.photo_events_rules import DAY_MS


def test_replay_matches_v8_across_batches_and_fourteen_day_boundary(tmp_path):
    rows = []
    for day in range(100, 117):
        for i in range(20):
            minute = (23 * 60 + 30 + (i % 3) * 10) if day == 100 else (i % 3) * 10
            rows.append((day * 100 + i + 1, day * DAY_MS + minute * 60_000,
                         0.0, 1.0 if day % 2 else 0.0))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    direct = accumulator.initial_state()
    accumulator.add_rows(direct, tuple(rows))
    accumulator.finish(direct)
    path = tmp_path / 'cache.db'
    with sqlite3.connect(path) as cache:
        initialize(cache)
        bind(cache, {'catalog': 'test'})
        for day in range(116, 99, -1):
            state = accumulator.initial_state()
            accumulator.add_rows(state, tuple(row for row in rows if row[1] // DAY_MS == day))
            save_day(cache, day=day, revision=1, complete=True,
                     payload={'day': state['day'], 'last_key': state['last_key'], 'cursor': state['last_key'],
                      'scanned': state['day']['count'], 'complete': True, 'fallback': None})
    for day in range(116, 99, -1):
        with sqlite3.connect(path) as cache:
            cache.execute('BEGIN')
            replay_day(cache, day=day, revision=1)
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        finish_replay(cache)
        events = [json.loads(row[0]) for row in cache.execute('SELECT payload FROM event_raw_candidate')]
        daily = [json.loads(row[0]) for row in cache.execute('SELECT payload FROM event_routine_day ORDER BY day DESC')]
        sort = lambda event: json.dumps(event, sort_keys=True)
        assert sorted(events, key=sort) == sorted(direct['events'], key=sort)
        assert daily == direct['routine_days']
        assert evaluate_window(daily, events, low_day=100, complete=True) == evaluate_window(
            direct['routine_days'], direct['events'], low_day=100, complete=True)
        assert cache.execute('SELECT count(*) FROM event_replay_checkpoint').fetchone()[0] == 17
        assert any(event['kind'] == 'travel' for event in events)
        with pytest.raises(DayStoreError):
            replay_day(cache, day=100, revision=1)


def test_replay_rolls_back_candidate_and_checkpoint_together():
    with sqlite3.connect(':memory:') as cache:
        initialize(cache)
        bind(cache, {'catalog': 'test'})
        state = accumulator.initial_state()
        accumulator.add_rows(state, ((1, DAY_MS + 1, None, None),))
        save_day(cache, day=1, revision=1, complete=True,
                 payload={'day': state['day'], 'last_key': state['last_key'], 'cursor': state['last_key'],
                      'scanned': state['day']['count'], 'complete': True, 'fallback': None})
        cache.commit()
        with pytest.raises(DayStoreError):
            replay_day(cache, day=1, revision=1)
        cache.execute('BEGIN')
        replay_day(cache, day=1, revision=1)
        assert cache.execute('SELECT count(*) FROM event_routine_day').fetchone()[0] == 1
        cache.rollback()
        assert cache.execute('SELECT count(*) FROM event_routine_day').fetchone()[0] == 0
        assert cache.execute('SELECT count(*) FROM event_replay_state').fetchone()[0] == 0
        assert cache.execute('SELECT count(*) FROM event_replay_checkpoint').fetchone()[0] == 0


def test_replay_failure_rolls_back_raw_candidates_and_checkpoint(monkeypatch):
    from photo_search.api import photo_events_replay

    with sqlite3.connect(':memory:') as cache:
        initialize(cache)
        bind(cache, {'catalog': 'test'})
        state = accumulator.initial_state()
        rows = tuple((i + 1, DAY_MS + (i % 3) * 600_000, None, None) for i in range(20))
        rows = tuple(sorted(rows, key=lambda row: (row[1], row[0]), reverse=True))
        accumulator.add_rows(state, rows)
        save_day(cache, day=1, revision=1, complete=True,
                 payload={'day': state['day'], 'last_key': state['last_key'], 'cursor': state['last_key'],
                      'scanned': state['day']['count'], 'complete': True, 'fallback': None})
        cache.commit()
        original = photo_events_replay._drain

        def fail_after_drain(*args):
            original(*args)
            raise sqlite3.OperationalError('injected full disk')

        monkeypatch.setattr(photo_events_replay, '_drain', fail_after_drain)
        cache.execute('BEGIN')
        with pytest.raises(sqlite3.OperationalError, match='injected'):
            replay_day(cache, day=1, revision=1)
        assert cache.execute('SELECT count(*) FROM event_raw_candidate').fetchone()[0] == 0
        assert cache.execute('SELECT count(*) FROM event_routine_day').fetchone()[0] == 0
        assert cache.execute('SELECT count(*) FROM event_replay_state').fetchone()[0] == 0
        cache.commit()
