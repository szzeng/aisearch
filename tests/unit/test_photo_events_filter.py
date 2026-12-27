
from photo_search.api.photo_events_filter import (
    classify_window_batch,
    filter_window_batch,
    suppression_reason,
)
from photo_search.api.photo_events_ignored import ignore_id
from photo_search.api.photo_events_rules import DAY_MS


def test_window_filter_carries_recovery_cap_across_pages_and_respects_manual_keep():
    event = {'kind': 'activity', 'start': 100, 'end': 200, 'count': 20, 'preview': [1]}
    window = {'complete': True, 'decisions': [[100, 200, 'frequent_place']]}
    selected, suppressed, count = filter_window_batch([event] * 150, low=0, high=DAY_MS,
                                                      window=window, by_day={}, kept=frozenset())
    assert len(suppressed) == 150 and not selected and count == 150
    selected, suppressed, count = filter_window_batch([event] * 51, low=0, high=DAY_MS,
                                                      window=window, by_day={}, kept=frozenset(),
                                                      suppressed_count=count)
    assert len(suppressed) == 50 and len(selected) == 1 and count == 200
    selected, suppressed, count = filter_window_batch([event], low=0, high=DAY_MS, window=window,
                                                      by_day={}, kept=frozenset({ignore_id(event)}))
    assert selected == [event] and not suppressed and count == 0


def test_protection_and_cross_window_keep_existing_conservative_rules():
    event = {'kind': 'activity', 'start': 100, 'end': 200, 'count': 20,
             'preview': [1], 'quality_reason': 'gps_insufficient'}
    protected = {'complete': True, 'decisions': [[100, 200, 'special_activity']]}
    assert suppression_reason(event, low=0, high=DAY_MS, window=protected, by_day={}) is None
    incomplete = {'complete': False, 'decisions': []}
    assert suppression_reason(event, low=0, high=DAY_MS, window=incomplete, by_day={}) is None
    assert suppression_reason(event, low=150, high=DAY_MS, window=protected, by_day={}) is None


def test_duplicate_candidates_keep_original_order_at_suppression_cap():
    event = {'kind': 'activity', 'start': 100, 'end': 200, 'count': 20, 'preview': [1]}
    window = {'complete': True, 'decisions': [[100, 200, 'frequent_place']]}
    classified, count = classify_window_batch([event, event], low=0, high=DAY_MS,
                                               window=window, by_day={}, kept=frozenset(),
                                               suppressed_count=199)
    assert [selected for selected, _ in classified] == [False, True]
    assert count == 200
