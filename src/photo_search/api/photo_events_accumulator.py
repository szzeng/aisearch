"""Incremental event aggregates whose unfinished state is JSON-serializable."""
from __future__ import annotations

from typing import Any

from photo_search.api.photo_events_rules import (
    DAY_MS,
    MAX_EVENT_GAP_MS,
    MAX_MULTIDAY_DAYS,
    MAX_PREVIEW,
    TRAVEL_DISPLACEMENT_KM,
    TRAVEL_MIN_DAYS,
    TRAVEL_MIN_GPS,
    activity_event,
    add_photo,
    distance_km,
    gps_center,
    is_dense_activity,
    midnight_activity_event,
    new_day,
)


def initial_state() -> dict[str, Any]:
    return {'day': None, 'group': None, 'edge': None, 'events': [], 'last_key': None}


def _finish_group(state: dict[str, Any]) -> None:
    group = state['group']
    if group is None:
        return
    travel = (group['gps_days'] >= TRAVEL_MIN_DAYS and group['gps_count'] >= TRAVEL_MIN_GPS
              and group['gps_displacement_km'] >= TRAVEL_DISPLACEMENT_KM)
    if group['days'] >= TRAVEL_MIN_DAYS and (travel or group['all_dense']):
        start, end = group['earliest_key'], group['latest_key'] + 1
        state['events'] = [event for event in state['events'] if not (
            event['kind'] == 'multiday' and event['start'] == start and event['end'] == end)]
        state['events'].append({'kind': 'travel' if travel else 'multiday',
                                'start': start, 'end': end,
                                'count': group['count'], 'preview': group['preview']})
    state['group'] = None


def _finish_day(state: dict[str, Any]) -> None:
    day = state['day']
    if day is None:
        return
    event = activity_event(day)
    if event is not None:
        state['events'].append(event)
    # Midnight candidates are independent of the 14-day multi-day grouping boundary.
    if state['edge'] is not None:
        midnight = midnight_activity_event(day, state['edge'])
        if midnight is not None:
            state['events'].append(midnight)
    state['edge'] = {'day': day['day'],
                     'buckets': {key: value for key, value in day['buckets'].items() if int(key) < 25}}
    group = state['group']
    if group is not None and (day['day'] != group['low_day'] - 1
            or group['earliest_key'] - day['last'] > MAX_EVENT_GAP_MS
            or group['days'] >= MAX_MULTIDAY_DAYS):
        _finish_group(state)
        group = None
    if group is None:
        group = {'low_day': day['day'], 'high_day': day['day'], 'days': 0,
                 'count': 0, 'gps_count': 0, 'gps_days': 0, 'gps_centers': [],
                 'gps_displacement_km': 0.0, 'all_dense': True, 'preview': [],
                 'earliest_key': day['first'], 'latest_key': day['last']}
        state['group'] = group
    group['low_day'] = day['day']
    group['earliest_key'] = day['first']
    group['days'] += 1
    group['count'] += day['count']
    group['all_dense'] = group['all_dense'] and is_dense_activity(day)
    group['preview'].extend(day['preview'][:MAX_PREVIEW - len(group['preview'])])
    group['gps_count'] += day['gps_count']
    center = gps_center(day)
    if center is not None:
        group['gps_days'] += 1
        for previous in group['gps_centers']:
            group['gps_displacement_km'] = max(group['gps_displacement_km'], distance_km(previous, center))
        group['gps_centers'].append(center)
    state['day'] = None


def add_rows(state: dict[str, Any], rows: tuple[tuple[int, int, float | None, float | None], ...]) -> None:
    """Consume strictly descending (civil key, asset id) rows from finished batches."""
    for asset_id, sort_key, latitude, longitude in rows:
        key = [sort_key, asset_id]
        if state['last_key'] is not None and key >= state['last_key']:
            raise ValueError('event rows must be strictly descending')
        day_number = sort_key // DAY_MS
        if state['day'] is not None and state['day']['day'] != day_number:
            _finish_day(state)
        if state['day'] is None:
            state['day'] = new_day(day_number)
        add_photo(state['day'], asset_id, sort_key, latitude, longitude)
        state['last_key'] = key


def finish(state: dict[str, Any]) -> None:
    _finish_day(state)
    _finish_group(state)
