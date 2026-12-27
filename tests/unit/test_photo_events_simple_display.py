import datetime as dt

import pytest

from photo_search.api.photo_events import _new_state
from photo_search.api.photo_events_day_store import DayStoreError
from photo_search.api.photo_events_simple_display import render


def _state(today):
    state = _new_state(today)
    state['complete'] = True
    state['history_exhausted'] = True
    return state


def test_render_combines_old_and_new_without_rewriting_legacy():
    baseline = _state(dt.date(2026, 1, 1))
    current = _state(dt.date(2026, 1, 2))
    start = baseline['high'] + 1
    event = {'kind': 'activity', 'start': start, 'end': start + 120_000,
             'count': 20, 'preview': [1]}
    current['accumulator']['events'] = [event]
    kept = frozenset({f"{event['start']}:{event['end']}"})
    result = render(baseline, current, binding={'library': 'x'}, kept=kept, pending=True)
    assert result['updating'] and len(result['events']) == 1
    assert result['events'][0]['count'] == 20 and baseline['accumulator']['events'] == []
    current['accumulator']['events'] = [{**event, 'start': baseline['high'] - 1}]
    with pytest.raises(DayStoreError, match='overlaps'):
        render(baseline, current, binding={'library': 'x'}, kept=frozenset(), pending=False)
