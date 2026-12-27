"""Shared V8 routine filtering for whole-cache and bounded-window processing."""
from __future__ import annotations

from typing import Any

from photo_search.api.photo_events_ignored import ignore_id
from photo_search.api.photo_events_rules import DAY_MS

MAX_SUPPRESSED = 200
MAX_FILTER_BATCH = 400


def suppression_reason(item: dict[str, Any], *, low: int, high: int,
                       window: dict[str, Any] | None, by_day: dict[int, dict[str, Any]],
                       reasons: dict[tuple[int, int], str] | None = None) -> str | None:
    if not window or not window['complete'] or not low <= item['start'] < item['end'] <= high:
        return None
    if reasons is None:
        reasons = {(start, end): reason for start, end, reason in window['decisions']}
    reason = reasons.get((item['start'], item['end']))
    protected = reason in {'new_destination', 'special_activity'}
    if protected:
        reason = None
    if item['kind'] == 'activity' and not protected:
        reason = item.get('quality_reason') or reason
    elif item['kind'] in {'multiday', 'travel'}:
        first, last = item['start'] // DAY_MS, (item['end'] - 1) // DAY_MS
        days = [by_day.get(day) for day in range(first, last + 1)]
        if all(days) and item['start'] == days[0]['first'] and item['end'] == days[-1]['last'] + 1:
            protected_days = {start // DAY_MS for (start, _end), value in reasons.items()
                              if value in {'new_destination', 'special_activity'}}
            if any(day['day'] in protected_days for day in days):
                reason = None
            elif item['kind'] == 'multiday' and any(day.get('quality') for day in days):
                reason = 'low_daily_quality'
            elif all(reasons.get((day['first'], day['last'] + 1)) in {'frequent_place', 'routine_route'}
                     for day in days):
                reason = 'repeated_daily_activity'
    return reason


def classify_window_batch(items: list[dict[str, Any]], *, low: int, high: int,
                          window: dict[str, Any] | None, by_day: dict[int, dict[str, Any]],
                          kept: frozenset[str], suppressed_count: int = 0
                          ) -> tuple[list[tuple[bool, dict[str, Any]]], int]:
    """Classify a descending page without losing the order of duplicate candidates."""
    if len(items) > MAX_FILTER_BATCH or not 0 <= suppressed_count <= MAX_SUPPRESSED:
        raise ValueError('invalid event filter batch')
    reasons = {(start, end): reason for start, end, reason in window['decisions']} if window else {}
    result = []
    for item in items:
        reason = suppression_reason(item, low=low, high=high, window=window, by_day=by_day, reasons=reasons)
        if reason and ignore_id(item) not in kept and suppressed_count < MAX_SUPPRESSED:
            suppressed_count += 1
            result.append((False, {**item, 'suppression_reason': reason}))
        else:
            result.append((True, item))
    return result, suppressed_count


def filter_window_batch(items: list[dict[str, Any]], *, low: int, high: int,
                        window: dict[str, Any] | None, by_day: dict[int, dict[str, Any]],
                        kept: frozenset[str], suppressed_count: int = 0
                        ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """Filter a page in descending V8 order, preserving the per-window recovery cap."""
    classified, count = classify_window_batch(items, low=low, high=high, window=window,
                                               by_day=by_day, kept=kept, suppressed_count=suppressed_count)
    return ([item for selected, item in classified if selected],
            [item for selected, item in classified if not selected], count)
