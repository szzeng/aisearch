"""Combine a verified old result with newly computed event state."""
from __future__ import annotations

from typing import Any

from photo_search.api.photo_events_day_store import DayStoreError


def render(baseline: dict[str, Any] | None, current: dict[str, Any] | None, *,
           binding: dict[str, Any], kept: frozenset[str], pending: bool) -> dict[str, Any]:
    from photo_search.api.photo_events import _display

    if baseline is None and current is None:
        raise DayStoreError('event display is unavailable')
    older = _display(baseline, binding, kept) if baseline is not None else None
    newer = _display(current, binding, kept) if current is not None else None
    if older is None or newer is None:
        result = older or newer
    else:
        # A legacy baseline is only reused for subsequently captured dates.
        # Refuse accidental overlaps rather than silently merging events.
        cutoff = baseline['high']
        new_items = newer['events'] + newer['suppressed_events']
        if any(item['start'] < cutoff for item in new_items):
            raise DayStoreError('new event overlaps the legacy baseline')
        result = dict(newer)
        for key in ('events', 'suppressed_events'):
            result[key] = sorted(older[key] + newer[key],
                                 key=lambda item: (item['start'], item['end'], item['kind']), reverse=True)
        result['range_start'] = older['range_start']
        result['full_history'] = older['full_history']
        result['can_scan_older'] = older['can_scan_older']
        result['progress'] = dict(newer['progress'])
        for key in ('checked_assets', 'eligible_photos'):
            result['progress'][key] = older['progress'][key] + newer['progress'][key]
        result['progress']['earlier_unknown'] = (older['progress']['earlier_unknown']
                                                 or newer['progress']['earlier_unknown'])
    result['updating'] = bool(pending)
    return result
