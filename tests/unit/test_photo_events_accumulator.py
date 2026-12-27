import json

import pytest

from photo_search.api.photo_events_accumulator import (
    add_day_snapshot,
    add_rows,
    finish,
    initial_state,
)
from photo_search.api.photo_events_rules import DAY_MS


def test_resume_within_day_preserves_count_and_identifies_activity():
    state = initial_state()
    rows = tuple((i, 15 * DAY_MS + (20 if i <= 6 else 10 if i <= 13 else 0) * 60000, None, None)
                 for i in range(1, 21))
    rows = tuple(sorted(rows, key=lambda row: (row[1], row[0]), reverse=True))
    add_rows(state, rows[:9])
    state = json.loads(json.dumps(state))
    add_rows(state, rows[9:])
    assert state['events'] == []
    finish(state)
    assert len(state['events']) == 1
    assert state['events'][0]['kind'] == 'activity'
    assert state['events'][0]['count'] == 20


def test_travel_crosses_batches_and_keeps_bounded_previews():
    state = initial_state()
    rows = tuple([(i + 1, 11 * DAY_MS + i * 60_000, 0.0, 1.0) for i in range(10)]
                 + [(i + 11, 10 * DAY_MS + i * 60_000, 0.0, 0.0) for i in range(20)])
    rows = tuple(sorted(rows, key=lambda row: (row[1], row[0]), reverse=True))
    add_rows(state, rows[:15])
    add_rows(state, rows[15:])
    finish(state)
    travel = next(event for event in state['events'] if event['kind'] == 'travel')
    assert travel['count'] == 30 and len(travel['preview']) == 24
    assert (travel['start'], travel['end']) == (10 * DAY_MS, 11 * DAY_MS + 9 * 60_000 + 1)


def test_duplicate_or_unordered_rows_rejected():
    state = initial_state()
    row = ((1, 100, None, None),)
    add_rows(state, row)
    with pytest.raises(ValueError):
        add_rows(state, row)


def test_long_daily_sequence_is_split_into_bounded_events():
    state = initial_state()
    rows = tuple((i + 1, (100 + i // 4) * DAY_MS + 12 * 3_600_000, 0.0, float(i // 4))
                 for i in range(60))
    rows = tuple(sorted(rows, key=lambda row: (row[1], row[0]), reverse=True))
    add_rows(state, rows)
    finish(state)
    travel = [event for event in state['events'] if event['kind'] == 'travel']
    assert len(travel) == 1
    assert travel[0]['end'] - travel[0]['start'] <= 14 * DAY_MS


def test_cross_midnight_activity_without_gps_survives_batch_resume():
    state = initial_state()
    rows = []
    for i in range(20):
        day = 101 if i >= 10 else 100
        minute = (0 if i < 15 else 10) if day == 101 else (23 * 60 + (30 if i < 5 else 40))
        rows.append((i + 1, day * DAY_MS + minute * 60_000, None, None))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    add_rows(state, tuple(rows[:11]))
    state = json.loads(json.dumps(state))
    add_rows(state, tuple(rows[11:]))
    finish(state)
    event = next(item for item in state['events'] if item['kind'] == 'multiday')
    assert event['count'] == 20
    assert (event['start'], event['end']) == (100 * DAY_MS + (23 * 60 + 30) * 60_000, 101 * DAY_MS + 10 * 60_000 + 1)


def test_midnight_candidate_not_duplicated_when_it_is_also_a_trip():
    state = initial_state()
    rows = []
    for i in range(20):
        day = 101 if i >= 10 else 100
        minute = (0 if i < 15 else 10) if day == 101 else (23 * 60 + (30 if i < 5 else 40))
        rows.append((i + 1, day * DAY_MS + minute * 60_000, 0, 1 if day == 101 else 0))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    add_rows(state, tuple(rows))
    finish(state)
    candidates = [event for event in state['events'] if event['start'] == 100 * DAY_MS + (23 * 60 + 30) * 60_000 and event['end'] == 101 * DAY_MS + 10 * 60_000 + 1]
    assert len(candidates) == 1 and candidates[0]['kind'] == 'travel'


def test_one_day_gps_outlier_does_not_create_travel():
    state = initial_state()
    rows = []
    for day in (100, 101):
        for i in range(8):
            rows.append((day * 10 + i, day * DAY_MS + i * 60_000, 0, 0.2 if day == 101 and i == 7 else 0))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    add_rows(state, tuple(rows))
    finish(state)
    assert not any(event['kind'] == 'travel' for event in state['events'])


def test_midnight_detection_survives_fourteen_day_group_boundary():
    state = initial_state()
    rows = []
    for i in range(20):
        day = 101 if i >= 6 else 100
        minute = (0 if i < 14 else 10) if day == 101 else 23 * 60 + 50
        rows.append((i + 1, day * DAY_MS + minute * 60_000, None, None))
    for day in range(102, 115):
        rows.append((1000 + day, day * DAY_MS + 12 * 3_600_000, None, None))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    add_rows(state, tuple(rows))
    finish(state)
    assert any(event['kind'] == 'multiday' and event['count'] == 20 for event in state['events'])


def test_distant_single_gps_outlier_does_not_move_daily_representative():
    state = initial_state()
    rows = []
    for day in (100, 101):
        for i in range(8):
            rows.append((day * 10 + i, day * DAY_MS + i * 60_000, 0, 10 if day == 101 and i == 7 else 0))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    add_rows(state, tuple(rows))
    finish(state)
    assert not any(event['kind'] == 'travel' for event in state['events'])


def test_midnight_event_excludes_unrelated_daytime_photos():
    state = initial_state()
    rows = [(1, 100 * DAY_MS + 8 * 3_600_000, None, None),
            (2, 101 * DAY_MS + 18 * 3_600_000, None, None)]
    for i in range(20):
        day = 101 if i >= 10 else 100
        minute = (0 if i < 15 else 10) if day == 101 else (23 * 60 + (30 if i < 5 else 40))
        rows.append((i + 3, day * DAY_MS + minute * 60_000, None, None))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    add_rows(state, tuple(rows))
    finish(state)
    event = next(item for item in state['events'] if item['kind'] == 'multiday')
    assert event['count'] == 20
    assert event['start'] == 100 * DAY_MS + (23 * 60 + 30) * 60_000
    assert event['end'] == 101 * DAY_MS + 10 * 60_000 + 1
    assert 1 not in event['preview'] and 2 not in event['preview']


def test_three_day_trip_compares_all_daily_representatives():
    state = initial_state()
    rows = []
    for day, longitude in ((102, 0), (101, 0.1), (100, -0.1)):
        for i in range(4):
            rows.append((day * 10 + i, day * DAY_MS + i * 60_000, 0, longitude))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    add_rows(state, tuple(rows))
    state = json.loads(json.dumps(state))
    finish(state)
    assert any(event['kind'] == 'travel' and event['count'] == 12 for event in state['events'])


def test_day_snapshot_replay_matches_raw_rows_across_midnight_and_group_boundary():
    rows = []
    for day in range(100, 117):
        for i in range(20):
            minute = (23 * 60 + 30 + (i % 3) * 10) if day == 100 else (i % 3) * 10
            rows.append((day * 100 + i + 1, day * DAY_MS + minute * 60_000,
                         0.0, 1.0 if day % 2 else 0.0))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    direct = initial_state()
    add_rows(direct, tuple(rows))
    finish(direct)

    snapshots = []
    for day in range(116, 99, -1):
        build = initial_state()
        add_rows(build, tuple(row for row in rows if row[1] // DAY_MS == day))
        snapshots.append(json.loads(json.dumps([build['day'], build['last_key']])))
    replay = initial_state()
    for day, key in snapshots:
        add_day_snapshot(replay, day, key)
        replay = json.loads(json.dumps(replay))
    finish(replay)
    assert replay == direct
    assert any(event['kind'] == 'travel' for event in replay['events'])
    assert any(event['kind'] == 'multiday' and event['start'] // DAY_MS == 100
               for event in replay['events'])


def test_day_snapshot_rejects_duplicate_days_and_unfinished_raw_day():
    day_state = initial_state()
    add_rows(day_state, ((2, DAY_MS + 20, None, None), (1, DAY_MS + 10, None, None)))
    replay = initial_state()
    add_day_snapshot(replay, day_state['day'], day_state['last_key'])
    with pytest.raises(ValueError):
        add_day_snapshot(replay, day_state['day'], day_state['last_key'])
    with pytest.raises(ValueError):
        add_day_snapshot(day_state, day_state['day'], day_state['last_key'])
    with pytest.raises(ValueError):
        add_day_snapshot(initial_state(), day_state['day'], [DAY_MS + 11, 1])
