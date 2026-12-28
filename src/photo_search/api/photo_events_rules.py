"""Deterministic, bounded aggregates for trusted photo-event candidates."""
from __future__ import annotations

import math
from typing import Any

DAY_MS = 86_400_000
BUCKET_MS = 600_000
BUCKETS_PER_DAY = DAY_MS // BUCKET_MS
ACTIVITY_WINDOW_BUCKETS = 24
ACTIVITY_WINDOW_MS = 4 * 3_600_000
ACTIVITY_MIN_PHOTOS = 20
ACTIVITY_MIN_BUCKETS = 3
ACTIVITY_MIN_DURATION_MS = 20 * 60_000
TRAVEL_MIN_GPS = 8
TRAVEL_MIN_DAYS = 2
TRAVEL_MIN_GPS_PER_DAY = 4
GPS_SAMPLE_LIMIT = 15
TRAVEL_DISPLACEMENT_KM = 15.0
GPS_CLUSTER_RADIUS_KM = 2.0
MIN_CLUSTER_GPS = 3
MAX_EVENT_GAP_MS = 36 * 3_600_000
MAX_MULTIDAY_DAYS = 14
MAX_PREVIEW = 24


def new_day(day: int) -> dict[str, Any]:
    if day < 0:
        raise ValueError('invalid civil day')
    return {'day': int(day), 'count': 0, 'first': None, 'last': None,
            'buckets': {}, 'gps_count': 0, 'gps_anchor': None,
            'gps_far': None, 'gps_sample': [], 'gps_sample_refs': [], 'gps_buckets': {}, 'gps_bucket_refs': {}, 'preview': [], 'preview_refs': []}


def distance_km(a: list[float], b: list[float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    hav = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 12_742.0 * math.asin(min(1.0, math.sqrt(max(0.0, hav))))


def gps_center(day: dict[str, Any]) -> list[float] | None:
    """A bounded medoid resists an isolated GPS outlier in a day's photos."""
    sample = day['gps_sample']
    if day['gps_count'] < TRAVEL_MIN_GPS_PER_DAY or len(sample) < TRAVEL_MIN_GPS_PER_DAY:
        return None
    return min(sample, key=lambda point: sum(distance_km(point, other) for other in sample))


def add_photo(day: dict[str, Any], asset_id: int, sort_key: int,
              latitude: float | None, longitude: float | None) -> None:
    if asset_id <= 0 or sort_key // DAY_MS != day['day']:
        raise ValueError('photo is outside day')
    if latitude is not None and longitude is not None:
        lat, lon = float(latitude), float(longitude)
        if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError('invalid GPS coordinate')
    day['count'] += 1
    day['first'] = sort_key if day['first'] is None else min(day['first'], sort_key)
    day['last'] = sort_key if day['last'] is None else max(day['last'], sort_key)
    bucket = str((sort_key % DAY_MS) // BUCKET_MS)
    entry = day['buckets'].get(bucket)
    if entry is None:
        # One representative per bucket; never persist all event members.
        day['buckets'][bucket] = [1, sort_key, sort_key, asset_id]
    else:
        entry[0] += 1
        entry[1] = min(entry[1], sort_key)
        entry[2] = max(entry[2], sort_key)
    if len(day['preview']) < MAX_PREVIEW:
        day['preview'].append(asset_id)
        day['preview_refs'].append([sort_key, asset_id])
    if latitude is not None and longitude is not None:
        point = [lat, lon]
        day['gps_count'] += 1
        geo_bucket = day['gps_buckets'].get(bucket)
        if geo_bucket is None:
            day['gps_buckets'][bucket] = [1, point, point]
            day['gps_bucket_refs'][bucket] = [sort_key, asset_id]
        else:
            geo_bucket[0] += 1
            if distance_km(geo_bucket[1], point) > distance_km(geo_bucket[1], geo_bucket[2]):
                geo_bucket[2] = point
        if len(day['gps_sample']) < GPS_SAMPLE_LIMIT:
            day['gps_sample'].append(point)
            day['gps_sample_refs'].append([sort_key, asset_id])
        if day['gps_anchor'] is None:
            day['gps_anchor'] = day['gps_far'] = point
        elif distance_km(day['gps_anchor'], point) > distance_km(day['gps_anchor'], day['gps_far']):
            day['gps_far'] = point


def _activity_window(pairs: list[tuple[int, list[int], int]], *, cross_midnight: bool) -> dict[str, Any] | None:
    """Pick a conservative exact interval formed by complete ten-minute buckets."""
    pairs.sort(key=lambda item: item[0])
    best = None
    for index, (start, first_bucket, _) in enumerate(pairs):
        count = 0
        days = set()
        preview = []
        first = first_bucket[1]
        for bucket, value, day in pairs[index:]:
            if bucket > start + ACTIVITY_WINDOW_BUCKETS or value[2] - first > ACTIVITY_WINDOW_MS:
                break
            count += value[0]
            days.add(day)
            preview.append(value[3])
            last = value[2]
            if (len(preview) < ACTIVITY_MIN_BUCKETS or count < ACTIVITY_MIN_PHOTOS
                    or last - first < ACTIVITY_MIN_DURATION_MS or (cross_midnight and len(days) != 2)):
                continue
            representatives = list(reversed(preview))
            if len(representatives) > MAX_PREVIEW:
                representatives = representatives[:MAX_PREVIEW // 2] + representatives[-(MAX_PREVIEW // 2):]
            candidate = {'start': first, 'end': last + 1, 'count': count,
                         'preview': representatives}
            if best is None or (count, last, -first) > (best['count'], best['end'] - 1, -best['start']):
                best = candidate
    return best


def _pairs(day: dict[str, Any]) -> list[tuple[int, list[int], int]]:
    return [(day['day'] * BUCKETS_PER_DAY + int(bucket), value, day['day'])
            for bucket, value in day['buckets'].items()]


def is_dense_activity(day: dict[str, Any]) -> bool:
    return day['count'] >= ACTIVITY_MIN_PHOTOS and _activity_window(_pairs(day), cross_midnight=False) is not None


def activity_event(day: dict[str, Any]) -> dict[str, Any] | None:
    window = _activity_window(_pairs(day), cross_midnight=False) if day['count'] >= ACTIVITY_MIN_PHOTOS else None
    if window is None:
        return None
    first = (window['start'] % DAY_MS) // BUCKET_MS
    last = ((window['end'] - 1) % DAY_MS) // BUCKET_MS
    points = [value for key, value in day['gps_buckets'].items() if first <= int(key) <= last]
    anchor = points[0][1] if points else None
    # Triangle-inequality upper bound keeps a cluster claim conservative.
    clustered = (sum(value[0] for value in points) >= MIN_CLUSTER_GPS and anchor is not None
                 and all(distance_km(anchor, value[1]) + distance_km(value[1], value[2]) <= GPS_CLUSTER_RADIUS_KM
                         for value in points))
    return {'kind': 'activity', 'gps_clustered': clustered, **window}


def midnight_activity_event(older: dict[str, Any], newer: dict[str, Any]) -> dict[str, Any] | None:
    if newer['day'] != older['day'] + 1:
        return None
    pairs = [item for item in _pairs(older) if item[0] % BUCKETS_PER_DAY >= BUCKETS_PER_DAY - 25]
    pairs += [item for item in _pairs(newer) if item[0] % BUCKETS_PER_DAY < 25]
    window = _activity_window(pairs, cross_midnight=True)
    if window is None:
        return None
    by_day = {older['day']: older, newer['day']: newer}
    selected = []
    for bucket, value, day_number in sorted(pairs):
        if value[1] < window['start'] or value[2] >= window['end']:
            continue
        day = by_day[day_number]
        ref = day['gps_bucket_refs'].get(str(bucket % BUCKETS_PER_DAY))
        selected.append((ref[0], ref[1], True) if ref else (value[2], value[3], False))
    selected.reverse()
    while len(selected) > MAX_PREVIEW:
        middle = len(selected) // 2
        candidates = [index for index in range(1, len(selected) - 1) if not selected[index][2]]
        remove = min(candidates, key=lambda index: (abs(index - middle), index)) if candidates else middle
        selected.pop(remove)
    window['preview'] = [item[1] for item in selected]
    location_preview = []
    for day_number in sorted(by_day):
        day_items = [item for item in selected if item[0] // DAY_MS == day_number]
        if day_items:
            location_preview.append(next((item[1] for item in day_items if item[2]), day_items[-1][1]))
    return {'kind': 'multiday', **window, 'location_preview': location_preview}


def multiday_event(days: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Reference rule over day aggregates, used for bounded correctness checks."""
    if len(days) < TRAVEL_MIN_DAYS:
        return None
    ordered = sorted(days, key=lambda item: item['day'])
    if any(right['day'] != left['day'] + 1 for left, right in zip(ordered, ordered[1:])):
        return None
    centers = [center for day in ordered if (center := gps_center(day)) is not None]
    travel = (len(centers) >= TRAVEL_MIN_DAYS and sum(day['gps_count'] for day in ordered) >= TRAVEL_MIN_GPS
              and any(distance_km(left, right) >= TRAVEL_DISPLACEMENT_KM
                      for index, left in enumerate(centers) for right in centers[index + 1:]))
    if not travel and not all(is_dense_activity(day) for day in ordered):
        return None
    return {'kind': 'travel' if travel else 'multiday', 'start': ordered[0]['first'],
            'end': ordered[-1]['last'] + 1, 'count': sum(day['count'] for day in ordered),
            'preview': [item for day in reversed(ordered) for item in day['preview']][:MAX_PREVIEW]}


def routine_window(day: int, anchor: int) -> tuple[int, int]:
    """Return the fixed, half-open 90-day civil-day window containing day."""
    low = anchor + ((day - anchor) // 90) * 90
    return low, low + 90
