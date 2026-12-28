"""Incremental event aggregates whose unfinished state is JSON-serializable."""
from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from photo_search.api.photo_events_routine import activity_quality, summarize_day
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
    return {'day': None, 'group': None, 'edge': None, 'events': [], 'last_key': None, 'routine_days': []}


def _day_samples(day: dict[str, Any], center: list[float] | None) -> list[list[Any]]:
    """A small, deterministic set of real photos spanning this civil day."""
    buckets = sorted(day['buckets'].values(), key=lambda value: value[1])
    candidates = [[value[2], value[3], False] for value in buckets]
    primary = None
    if center is not None:
        index = min(range(len(day['gps_sample'])),
                    key=lambda i: (distance_km(day['gps_sample'][i], center), day['gps_sample_refs'][i]))
        key, asset_id = day['gps_sample_refs'][index]
        primary = [key, asset_id, True]
    if primary is None:
        primary = candidates[len(candidates) // 2]
    others = candidates + [[key, asset_id, False] for key, asset_id in day['preview_refs']]
    unique: dict[int, list[Any]] = {}
    for item in [primary, *others]:
        unique.setdefault(item[1], item)
    return list(unique.values())


def _spread(items: list[list[Any]]) -> list[list[Any]]:
    """Visit both ends, the middle and then progressively smaller intervals."""
    if not items:
        return []
    indexes = [0, len(items) - 1]
    intervals = [(0, len(items) - 1)]
    while intervals:
        left, right = intervals.pop(0)
        if right - left <= 1:
            continue
        middle = (left + right) // 2
        indexes.append(middle)
        intervals.extend(((left, middle), (middle, right)))
    return [items[index] for index in dict.fromkeys(indexes)]


def _allocate_samples(records: list[list[Any]]) -> list[list[Any]]:
    by_day: dict[int, list[list[Any]]] = {}
    for record in records:
        by_day.setdefault(record[0] // DAY_MS, []).append(record)
    days = sorted(by_day)
    ranked: dict[int, list[list[Any]]] = {}
    for day in days:
        options = sorted(by_day[day], key=lambda item: (item[0], item[1]))
        primary = next((item for item in options if item[2]), options[len(options) // 2])
        buckets: dict[int, list[Any]] = {}
        for item in options:
            buckets.setdefault(item[0] // 600_000, item)
        spaced = _spread(list(buckets.values()))
        ranked[day] = [primary] + [item for item in spaced if item != primary]
        ranked[day] += [item for item in options if item not in ranked[day]]
    selected = [ranked[day][0] for day in days]
    for rank in range(1, MAX_PREVIEW):
        for day in days:
            if rank < len(ranked[day]) and len(selected) < MAX_PREVIEW:
                selected.append(ranked[day][rank])
    return sorted(selected, key=lambda item: (item[0], item[1]))


def _location_samples(records: list[list[Any]]) -> list[int]:
    by_day: dict[int, list[list[Any]]] = {}
    for record in records:
        by_day.setdefault(record[0] // DAY_MS, []).append(record)
    days = sorted(by_day)
    if not days:
        return []
    gps_days = [day for day in days if any(item[2] for item in by_day[day])]
    ordered_days = gps_days if len(gps_days) >= 3 else days
    spread = list(dict.fromkeys((ordered_days[0], ordered_days[len(ordered_days) // 2], ordered_days[-1])))
    selected = list(gps_days) if len(gps_days) < 3 else spread
    for day in spread + days:
        if day not in selected and len(selected) < 3:
            selected.append(day)
    return [next((item for item in by_day[day] if item[2]), by_day[day][0])[1] for day in sorted(selected)]



def _finish_group(state: dict[str, Any], remove_event: Callable[[int, int], None] | None = None) -> None:
    group = state['group']
    if group is None:
        return
    travel = (group['gps_days'] >= TRAVEL_MIN_DAYS and group['gps_count'] >= TRAVEL_MIN_GPS
              and group['gps_displacement_km'] >= TRAVEL_DISPLACEMENT_KM)
    if group['days'] >= TRAVEL_MIN_DAYS and (travel or group['all_dense']):
        start, end = group['earliest_key'], group['latest_key'] + 1
        count, preview, samples = group['count'], group['preview'], group['sample_records']
        if travel and 'home_days' in group:
            from photo_search.api.photo_events_home_base import retained_days
            kept = retained_days(group['home_days'])
            if not kept:
                state['group'] = None
                return
            if len(kept) != len(group['home_days']):
                start = min(day['first'] for day in kept)
                end = max(day['last'] for day in kept) + 1
                count = sum(day['count'] for day in kept)
                samples = _allocate_samples([item for day in kept for item in day['samples']])
                preview = [item[1] for item in samples]
        if remove_event is not None:
            remove_event(start, end)
            if (start, end) != (group['earliest_key'], group['latest_key'] + 1):
                remove_event(group['earliest_key'], group['latest_key'] + 1)
        state['events'] = [event for event in state['events'] if not (
            event['kind'] == 'multiday' and (event['start'], event['end']) in {
                (start, end), (group['earliest_key'], group['latest_key'] + 1)})]
        cropped = travel and (start != group['earliest_key'] or end != group['latest_key'] + 1)
        location_samples = _location_samples([item for item in samples if item[2]]) if cropped else _location_samples(samples)
        event = {'kind': 'travel' if travel else 'multiday',
                 'start': start, 'end': end, 'count': count, 'preview': preview,
                 'location_preview': location_samples}
        if cropped:
            event['origin_start'], event['origin_end'] = group['earliest_key'], group['latest_key'] + 1
        state['events'].append(event)
    state['group'] = None


def _finish_day(state: dict[str, Any], remove_event: Callable[[int, int], None] | None = None,
                home: dict[str, Any] | None = None) -> None:
    day = state['day']
    if day is None:
        return
    event = activity_event(day)
    quality = activity_quality(event, day) if event is not None else None
    summary = summarize_day(day)
    summary['quality'] = quality
    state['routine_days'].append(summary)
    if event is not None:
        event['quality_reason'] = quality
        state['events'].append(event)
    # Midnight candidates are independent of the 14-day multi-day grouping boundary.
    if state['edge'] is not None:
        midnight = midnight_activity_event(day, state['edge'])
        if midnight is not None:
            state['events'].append(midnight)
    state['edge'] = {'day': day['day'],
                     'buckets': {key: value for key, value in day['buckets'].items() if int(key) < 25},
                     'gps_bucket_refs': {key: value for key, value in day['gps_bucket_refs'].items() if int(key) < 25}}
    group = state['group']
    if group is not None and (day['day'] != group['low_day'] - 1
            or group['earliest_key'] - day['last'] > MAX_EVENT_GAP_MS
            or group['days'] >= MAX_MULTIDAY_DAYS):
        _finish_group(state, remove_event)
        group = None
    if group is None:
        group = {'low_day': day['day'], 'high_day': day['day'], 'days': 0,
                 'count': 0, 'gps_count': 0, 'gps_days': 0, 'gps_centers': [],
                 'gps_displacement_km': 0.0, 'all_dense': True, 'preview': [], 'sample_records': [],
                 'earliest_key': day['first'], 'latest_key': day['last']}
        if home is not None:
            group['home_days'] = []
        state['group'] = group
    group['low_day'] = day['day']
    group['earliest_key'] = day['first']
    group['days'] += 1
    group['count'] += day['count']
    group['all_dense'] = group['all_dense'] and is_dense_activity(day)
    group['gps_count'] += day['gps_count']
    center = gps_center(day)
    day_samples = _day_samples(day, center)
    if home is not None:
        from photo_search.api.photo_events_home_base import day_location
        if 'home_days' not in group:
            raise ValueError('home configuration changed during group replay')
        group['home_days'].append({'location': day_location(day, [home['latitude'], home['longitude']], home['radius_km']),
                                   'first': day['first'], 'last': day['last'], 'count': day['count'],
                                   'samples': _allocate_samples(day_samples)})
    group['sample_records'] = _allocate_samples(group['sample_records'] + day_samples)
    group['preview'] = [item[1] for item in group['sample_records']]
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


def add_day_snapshot(state: dict[str, Any], day: dict[str, Any], last_key: list[int], *,
                     remove_event: Callable[[int, int], None] | None = None,
                     home: dict[str, Any] | None = None) -> None:
    """Replay one complete day through the same rules as a raw-row scan.

    The producer must retain the uncompressed ``new_day`` aggregate and its actual
    final row key. A routine summary alone cannot reproduce travel and midnight
    rules. Callers must validate persisted data and input revisions before replay.
    """
    if state['day'] is not None:
        raise ValueError('cannot replay while a day is unfinished')
    if (not isinstance(day, dict) or type(day.get('day')) is not int
            or type(day.get('count')) is not int or day['count'] <= 0
            or type(day.get('first')) is not int or type(day.get('last')) is not int
            or not day['day'] * DAY_MS <= day['first'] <= day['last'] < (day['day'] + 1) * DAY_MS
            or not isinstance(last_key, list) or len(last_key) != 2
            or type(last_key[0]) is not int or type(last_key[1]) is not int
            or last_key[0] != day['first'] or not 1 <= last_key[1] <= 2**63 - 1):
        raise ValueError('invalid complete day snapshot')
    previous = state['last_key']
    if previous is not None and day['day'] >= previous[0] // DAY_MS:
        raise ValueError('event days must be strictly descending')
    state['day'] = copy.deepcopy(day)
    state['last_key'] = list(last_key)
    _finish_day(state, remove_event, home)


def finish(state: dict[str, Any], *, remove_event: Callable[[int, int], None] | None = None) -> None:
    _finish_day(state, remove_event)
    _finish_group(state, remove_event)
