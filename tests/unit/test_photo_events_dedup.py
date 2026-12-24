import copy
import json
import random

import pytest

from photo_search.api.errors import ApiError
from photo_search.api.photo_events import deduplicate_events
from photo_search.api.photo_events_accumulator import add_rows, finish, initial_state
from photo_search.api.photo_events_rules import DAY_MS


def event(kind, start, end, count=20):
    return {"kind": kind, "start": start, "end": end, "count": count, "preview": [1]}


def test_priority_containment_partial_overlap_and_adjacent_are_order_independent():
    events = [event("travel", 10, 100, 90), event("multiday", 20, 80, 40),
              event("activity", 25, 30), event("activity", 10, 100, 90),
              event("activity", 90, 110), event("activity", 110, 120),
              event("activity", 110, 120), event("activity", 112, 118)]
    original = copy.deepcopy(events)
    expected = [events[0], events[4], events[5]]
    for seed in range(20):
        shuffled = events[:]
        random.Random(seed).shuffle(shuffled)
        assert deduplicate_events(shuffled) == expected
    assert events == original


def test_equal_ranges_inconsistent_counts_fail_closed():
    with pytest.raises(ApiError) as exc:
        deduplicate_events([event("travel", 1, 3, 21), event("activity", 1, 3, 20)])
    assert exc.value.code == "PHOTO_EVENTS_STALE"


@pytest.mark.parametrize("travel", [False, True])
def test_real_three_day_aggregates_are_deduplicated_after_resume(travel):
    rows = []
    for day in range(100, 103):
        for i in range(30):
            rows.append((day * 100 + i + 1, day * DAY_MS + (12 * 60 + (i % 3) * 10) * 60000,
                         0.0 if travel else None, float(day - 100) if travel else None))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    state = initial_state()
    add_rows(state, tuple(rows[:45]))
    state = json.loads(json.dumps(state))
    add_rows(state, tuple(rows[45:]))
    finish(state)
    assert len(state["events"]) >= 4
    result = deduplicate_events(state["events"])
    assert [(e["kind"], e["count"], e["start"], e["end"]) for e in result] == [
        ("travel" if travel else "multiday", 90, 100 * DAY_MS + 12 * 3600000,
         102 * DAY_MS + (12 * 60 + 20) * 60000 + 1)]


def test_fourteen_day_boundary_keeps_distinct_trips_without_daily_duplicates():
    rows = [(day * 100 + i + 1, day * DAY_MS + (12 * 60 + (i % 3) * 10) * 60000,
             0.0, float(day - 100)) for day in range(100, 116) for i in range(20)]
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    state = initial_state()
    add_rows(state, tuple(rows))
    finish(state)
    result = deduplicate_events(state['events'])
    assert [(e['kind'], e['count'], e['start'], e['end']) for e in result] == [
        ('travel', 40, 100 * DAY_MS + 12 * 3600000, 101 * DAY_MS + (12 * 60 + 20) * 60000 + 1),
        ('travel', 280, 102 * DAY_MS + 12 * 3600000, 115 * DAY_MS + (12 * 60 + 20) * 60000 + 1)]
