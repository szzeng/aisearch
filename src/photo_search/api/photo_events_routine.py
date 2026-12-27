"""Conservative, bounded primitives for a future routine-event baseline.

Not connected to event publication; incomplete evidence must never hide events.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date
from statistics import median
from typing import Any

from photo_search.api.photo_events_rules import BUCKET_MS, distance_km

MAX_POINTS = 24
MAX_ROUTES = 4
MIN_DAYS = 8
MIN_WEEKS = 4
MAX_COMPARISONS = 5000
NEAR_KM = 0.4


def _sample(values: list[Any], limit: int) -> list[Any]:
    if len(values) <= limit:
        return values
    return [values[i * (len(values) - 1) // (limit - 1)] for i in range(limit)]


def _segments(points: list[list[Any]]) -> list[list[list[Any]]]:
    groups: list[list[list[Any]]] = []
    group: list[list[Any]] = []
    previous = None
    for point in points:
        if previous is not None and (point[0] - previous) * BUCKET_MS > 60 * 60_000:
            if group:
                groups.append(group)
            group = []
        group.append(point)
        previous = point[0]
    if group:
        groups.append(group)
    return groups


def summarize_day(day: dict[str, Any]) -> dict[str, Any]:
    """Split original ten-minute buckets before compressing; preserve uncertainty."""
    points = [[int(key), value[1], value[0], distance_km(value[1], value[2])]
              for key, value in sorted(day['gps_buckets'].items(), key=lambda item: int(item[0]))]
    groups = _segments(points)
    # Merge only adjacent buckets in the same continuous segment.  The stored
    # radius is an upper bound for every original GPS fix in that aggregate;
    # therefore an unobserved destination cannot vanish through sampling.
    segments = [[[*point, 1, point[0]] for point in group] for group in groups]
    distance_cache = {}
    while len(segments) <= MAX_ROUTES and sum(map(len, segments)) > MAX_POINTS:
        best = None
        for group_index, group in enumerate(segments):
            for i in range(len(group) - 1):
                left, right = group[i], group[i + 1]
                pair = (tuple(left[1]), tuple(right[1]))
                if pair not in distance_cache:
                    distance_cache[pair] = distance_km(left[1], right[1])
                radius = max(left[3], distance_cache[pair] + right[3])
                endpoint_penalty = int(i == 0 or i + 1 == len(group) - 1)
                option = (radius, endpoint_penalty, group_index, i)
                if best is None or option < best:
                    best = option
        if best is None or best[0] > NEAR_KM:
            break
        radius, _, group_index, i = best
        left, right = segments[group_index][i:i + 2]
        segments[group_index][i:i + 2] = [[left[0], left[1], left[2] + right[2], radius, left[4] + right[4], right[5]]]
    complete = len(segments) <= MAX_ROUTES and sum(map(len, segments)) <= MAX_POINTS
    # If compression cannot certify the bound, discard evidence rather than
    # letting a truncated set trigger a decision.
    if not complete:
        selected = sorted(sorted(range(len(groups)), key=lambda i: (-len(groups[i]), i))[:MAX_ROUTES])
        selected_groups = [[[*point, 1, point[0]] for point in groups[i]] for i in selected]
        quotas = [0] * len(selected_groups)
        for _ in range(min(MAX_POINTS, sum(map(len, selected_groups)))):
            choices = [i for i, group in enumerate(selected_groups) if quotas[i] < len(group)]
            i = max(choices, key=lambda j: (len(selected_groups[j]) / (quotas[j] + 1), -j))
            quotas[i] += 1
        segments = [group if quota == len(group) else ([group[0]] if quota == 1 else _sample(group, quota))
                    for group, quota in zip(selected_groups, quotas)]
    sampled = [point for group in segments for point in group]
    segment_indexes = []
    offset = 0
    for group in segments:
        segment_indexes.append(list(range(offset, offset + len(group))))
        offset += len(group)
    return {'day': day['day'], 'count': day['count'], 'gps_count': day['gps_count'],
            'points': sampled, 'complete': complete, 'first': day['first'], 'last': day['last'],
            'segments': segment_indexes, 'segments_complete': complete}


def routes(summary: dict[str, Any]) -> list[list[list[float]]]:
    segments = summary.get('segments')
    if segments is None:
        segments = [list(range(len(summary['points'])))]
    result = []
    for indices in segments:
        segment = [summary['points'][i] for i in indices]
        # Large uncertainty cannot certify a route through the bucket anchor.
        if any(point[3] > NEAR_KM for point in segment):
            continue
        current = []
        for point in segment:
            position = [*point[1], point[3]]
            if not current or distance_km(current[-1], position) > 0.25:
                current.append(position)
        distinct: list[list[float]] = []
        for point in current:
            if all(distance_km(point, other) > 0.25 for other in distinct):
                distinct.append(point)
        if len(distinct) >= 3:
            result.append(_sample(current, MAX_POINTS))
    return result[:MAX_ROUTES]


def route_similarity(left: list[list[float]], right: list[list[float]]) -> float:
    if not 3 <= len(left) <= MAX_POINTS or not 3 <= len(right) <= MAX_POINTS:
        return 0.0
    def bound(a: list[float], b: list[float]) -> float:
        return distance_km(a, b) + (a[2] if len(a) > 2 else 0) + (b[2] if len(b) > 2 else 0)
    def compare(other: list[list[float]]) -> float:
        if bound(left[0], other[0]) > NEAR_KM or bound(left[-1], other[-1]) > NEAR_KM:
            return 0.0
        row = [0] * (len(other) + 1)
        for point in left:
            next_row = [0]
            for j, candidate in enumerate(other, 1):
                next_row.append(max(row[j], next_row[-1], row[j - 1] + (bound(point, candidate) <= NEAR_KM)))
            row = next_row
        return row[-1] / max(len(left), len(other))
    return max(compare(right), compare(list(reversed(right))))


def _week(day: int) -> tuple[int, int]:
    value = date.fromordinal(day + 1).isocalendar()
    return value.year, value.week


def _place_cell(point: list[float]) -> tuple[int, int, int]:
    latitude, longitude = map(math.radians, point[:2])
    radius = 6371.0
    x = radius * math.cos(latitude) * math.cos(longitude)
    y = radius * math.cos(latitude) * math.sin(longitude)
    z = radius * math.sin(latitude)
    return tuple(math.floor(value / NEAR_KM) for value in (x, y, z))


def place_index(days: list[dict[str, Any]]) -> dict[tuple[int, int, int], set[int]]:
    index: dict[tuple[int, int, int], set[int]] = defaultdict(set)
    for day in days:
        if day.get('complete'):
            for point in day['points']:
                index[_place_cell(point[1])].add(day['day'])
    return index


def frequent_place(candidate: dict[str, Any], days: list[dict[str, Any]], *,
                   index: dict[tuple[int, int, int], set[int]] | None = None) -> bool:
    """Use only complete samples; never dismiss a distinct three-bucket destination."""
    points = candidate['points']
    weight = lambda point: point[4] if len(point) > 4 else 1
    if (not candidate.get('complete', False) or candidate['gps_count'] < 5
            or candidate['gps_count'] * 4 < candidate['count'] or sum(map(weight, points)) < 3):
        return False
    checked_anchors = set()
    by_day = {day['day']: day for day in days}
    for point in points:
        anchor = point[1]
        identity = tuple(anchor)
        if identity in checked_anchors:
            continue
        checked_anchors.add(identity)
        possible_days = None
        if index is not None:
            x, y, z = _place_cell(anchor)
            possible_days = set()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        possible_days.update(index.get((x + dx, y + dy, z + dz), ()))
            if len(possible_days) < MIN_DAYS:
                continue
        # Triangle inequality bounds every photo in a bucket, not just its anchor.
        nearby = [p for p in points if distance_km(anchor, p[1]) + p[3] <= NEAR_KM]
        outside = [p for p in points if distance_km(anchor, p[1]) - p[3] > NEAR_KM]
        outside_buckets = sum(weight(p) for p in outside)
        ambiguous_buckets = sum(weight(p) for p in points if p not in nearby)
        total_buckets = sum(weight(p) for p in points)
        if outside_buckets >= 3 or ambiguous_buckets >= 3 or sum(weight(p) for p in nearby) * 5 < total_buckets * 4:
            continue
        if sum(p[2] for p in nearby) * 5 < candidate['gps_count'] * 4:
            continue
        visits: dict[int, int] = defaultdict(int)
        for day in (days if possible_days is None else (by_day[d] for d in possible_days)):
            if not day.get('complete', False):
                continue
            close = [p for p in day['points'] if distance_km(anchor, p[1]) + p[3] <= NEAR_KM]
            if sum(map(weight, close)) >= 3:
                visits[day['day']] = max(visits[day['day']], sum(p[2] for p in close))
        if len(visits) < MIN_DAYS or len({_week(d) for d in visits}) < MIN_WEEKS:
            continue
        history = [n for d, n in visits.items() if d != candidate['day']]
        if history and candidate['gps_count'] < max(median(history) * 2.5, median(history) + 10):
            return True
    return False


def _endpoint_cell(point: list[float]) -> tuple[int, int] | None:
    # Wide longitude cells near poles make the neighbor index conservative.
    lat, lon = point[:2]
    if abs(lat) >= 85 or abs(lon) >= 179.95:
        return None
    lat_step = 0.4 / 111.32
    lon_step = 0.4 / (111.32 * math.cos(math.radians(85)))
    return math.floor((lat + 90) / lat_step), math.floor((lon + 180) / lon_step)


def recurring_routes(days: list[dict[str, Any]], budget: int = MAX_COMPARISONS, *, counter: list[int] | None = None) -> tuple[list[list[list[float]]], bool]:
    candidates = [(day['day'], route) for day in days if day.get('segments_complete', False) for route in routes(day)]
    index: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, (_, route) in enumerate(candidates):
        for point in (route[0], route[-1]):
            cell = _endpoint_cell(point)
            if cell is None:
                return [], False
            index[cell].append(i)
    found = []
    counter = counter if counter is not None else [0]
    covered: set[int] = set()
    for i, (_, route) in enumerate(candidates):
        if i in covered:
            continue
        cell = _endpoint_cell(route[0])
        assert cell is not None
        possible: set[int] = set()
        for x in range(cell[0] - 2, cell[0] + 3):
            for y in range(cell[1] - 2, cell[1] + 3):
                possible.update(index.get((x, y), ()))
        matches = {candidates[i][0]}
        matched_indices = {i}
        for j in sorted(possible):
            if j == i:
                continue
            day, other = candidates[j]
            if not ((distance_km(route[0], other[0]) <= NEAR_KM and distance_km(route[-1], other[-1]) <= NEAR_KM)
                    or (distance_km(route[0], other[-1]) <= NEAR_KM and distance_km(route[-1], other[0]) <= NEAR_KM)):
                continue
            if counter[0] >= budget:
                return [], False
            counter[0] += 1
            if route_similarity(route, other) >= 0.8:
                matches.add(day)
                matched_indices.add(j)
        if len(matches) >= MIN_DAYS and len({_week(day) for day in matches}) >= MIN_WEEKS:
            found.append(route)
            covered.update(matched_indices)
    return found, True


def activity_quality(event: dict[str, Any], day: dict[str, Any]) -> str | None:
    """Return a quality reason for an exact same-day candidate, or None."""
    from photo_search.api.photo_events_rules import DAY_MS
    if event['kind'] != 'activity' or event['start'] // DAY_MS != (event['end'] - 1) // DAY_MS:
        return None
    first = (event['start'] % DAY_MS) // BUCKET_MS
    last = ((event['end'] - 1) % DAY_MS) // BUCKET_MS
    buckets = [v for key, v in day['buckets'].items() if first <= int(key) <= last]
    gps = [v for key, v in day['gps_buckets'].items() if first <= int(key) <= last]
    gps_count = sum(v[0] for v in gps)
    duration = event['end'] - event['start'] - 1
    if gps_count < 5 or gps_count * 4 < event['count'] or len(gps) < 3:
        if event['count'] < 30 or len(buckets) < 4 or duration < 45 * 60_000:
            return 'gps_insufficient'
    elif not event.get('gps_clustered', False):
        if event['count'] < 40 or len(buckets) < 5 or duration < 60 * 60_000:
            return 'gps_dispersed'
    return None


def routine_route(candidate: dict[str, Any], days: list[dict[str, Any]],
                  confirmed: list[list[list[float]]], *, counter: list[int] | None = None,
                  budget: int = MAX_COMPARISONS,
                  history_cache: dict[Any, Any] | None = None) -> bool:
    """Only suppress complete samples matching a frequent route without a density spike."""
    counter = counter if counter is not None else [0]
    def similar(left: list[list[float]], right: list[list[float]]) -> bool:
        counter[0] += 1
        return counter[0] <= budget and route_similarity(left, right) >= 0.8
    points = candidate['points']
    if (not candidate.get('complete') or not candidate.get('segments_complete')
            or candidate['gps_count'] < 5 or candidate['gps_count'] * 4 < candidate['count']
            or len(points) < 3):
        return False
    for route in routes(candidate):
        for reference in confirmed:
            if not similar(route, reference):
                continue
            covered = [p for p in points if min(distance_km(p[1], q) for q in reference) + p[3] <= NEAR_KM]
            # Any definite off-route bucket is a reason to retain the candidate.
            if len(covered) != len(points) or sum(p[2] for p in covered) * 5 < candidate['gps_count'] * 4:
                continue
            cache_key = tuple(tuple(point) for point in reference)
            history = history_cache.get(cache_key) if history_cache is not None else None
            if history is None:
                visits = {}
                supported = {}
                for day in days:
                    if not day.get('segments_complete') or not day.get('complete'):
                        continue
                    counts = []
                    matching_points = []
                    for indices in day['segments']:
                        part = {**day, 'points': [day['points'][i] for i in indices],
                                'segments': [list(range(len(indices)))]}
                        if any(similar(item, reference) for item in routes(part)):
                            close = [p for p in part['points']
                                     if min(distance_km(p[1], q) for q in reference) + p[3] <= NEAR_KM]
                            counts.append(sum(p[2] for p in close))
                            matching_points.extend(part['points'])
                    if counts:
                        visits[day['day']] = max(counts)
                        supported[day['day']] = matching_points
                history = (visits, supported)
                if history_cache is not None:
                    history_cache[cache_key] = history
            visits, supported = history
            if len(visits) < MIN_DAYS or len({_week(day) for day in visits}) < MIN_WEEKS:
                continue
            prior = [count for day, count in visits.items() if day != candidate['day']]
            if not prior or candidate['gps_count'] >= max(median(prior) * 2.5, median(prior) + 10):
                continue
            def independently_supported(point: list[Any]) -> bool:
                dates = {day for day, samples in supported.items() if day != candidate['day'] and any(
                    distance_km(point[1], other[1]) + point[3] <= NEAR_KM
                    for other in samples)}
                return len(dates) >= MIN_DAYS - 1 and len({_week(day) for day in dates | {candidate['day']}}) >= MIN_WEEKS
            if all(independently_supported(point) for point in points):
                return True
    return False


def has_new_destination(candidate: dict[str, Any], references: list[list[list[float]]],
                        days: list[dict[str, Any]], *, cache: dict[Any, Any],
                        counter: list[int], budget: int) -> bool:
    """Protect repeated off-route buckets even if candidate became the reference."""
    points = candidate['points']
    if not candidate.get('complete') or candidate['gps_count'] < 5 or candidate['gps_count'] * 4 < candidate['count']:
        return False
    for route in references:
        key = tuple(tuple(p) for p in route)
        support = cache.get(key)
        if support is None:
            support = {}
            for day in days:
                if not day.get('complete') or not day.get('segments_complete'):
                    continue
                matching = []
                for indices in day['segments']:
                    segment = [day['points'][i] for i in indices]
                    part = {**day, 'points': segment, 'segments': [list(range(len(segment)))]}
                    for other in routes(part):
                        if not ((distance_km(route[0], other[0]) <= NEAR_KM and distance_km(route[-1], other[-1]) <= NEAR_KM)
                                or (distance_km(route[0], other[-1]) <= NEAR_KM and distance_km(route[-1], other[0]) <= NEAR_KM)):
                            continue
                        counter[0] += 1
                        if counter[0] > budget:
                            return False
                        if route_similarity(route, other) >= 0.8:
                            matching.extend(segment)
                            break
                if matching:
                    support[day['day']] = matching
            cache[key] = support
        prior = [(day, values) for day, values in support.items() if day != candidate['day']]
        if len(prior) < MIN_DAYS - 1:
            continue
        inside = 0
        novel = 0
        for point in points:
            count = 0
            for _, samples in prior:
                if any(distance_km(point[1], other[1]) + point[3] <= NEAR_KM for other in samples):
                    count += 1
                    if count >= MIN_DAYS - 1:
                        break
            weight = point[4] if len(point) > 4 else 1
            if count >= MIN_DAYS - 1:
                inside += weight
            else:
                novel += weight
        if inside >= 3 and novel >= 3:
            return True
    return False


def has_density_spike(candidate: dict[str, Any], days: list[dict[str, Any]],
                      route_history: dict[Any, Any], *, counter: list[int], budget: int,
                      index: dict[tuple[int, int, int], set[int]] | None = None) -> bool:
    """Protect a candidate above a repeated location or matched route's baseline."""
    candidate_routes = routes(candidate)
    for key, (visits, _points) in route_history.items():
        reference = [list(point) for point in key]
        if not all(min(distance_km(point[1], p) for p in reference) + point[3] <= NEAR_KM for point in candidate['points']):
            continue
        matched = False
        for route in candidate_routes:
            counter[0] += 1
            if counter[0] > budget:
                return False
            if route_similarity(route, reference) >= 0.8:
                matched = True
                break
        if not matched:
            continue
        if candidate['day'] not in visits or len(visits) < MIN_DAYS or len({_week(day) for day in visits}) < MIN_WEEKS:
            continue
        prior = [count for day, count in visits.items() if day != candidate['day']]
        if prior and candidate['gps_count'] >= max(median(prior) * 2.5, median(prior) + 10):
            return True
    points = candidate['points']
    by_day = {day['day']: day for day in days}
    checked = set()
    for point in points:
        anchor = point[1]
        identity = tuple(anchor)
        if identity in checked:
            continue
        checked.add(identity)
        possible = None
        if index is not None:
            x, y, z = _place_cell(anchor)
            possible = set()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        possible.update(index.get((x + dx, y + dy, z + dz), ()))
            if len(possible) < MIN_DAYS:
                continue
        near = [p for p in points if distance_km(anchor, p[1]) + p[3] <= NEAR_KM]
        if sum(p[2] for p in near) * 5 < candidate['gps_count'] * 4:
            continue
        visits = {}
        for day in (days if possible is None else (by_day[d] for d in possible)):
            if not day.get('complete'):
                continue
            close = [p for p in day['points'] if distance_km(anchor, p[1]) + p[3] <= NEAR_KM]
            if sum(p[4] if len(p) > 4 else 1 for p in close) >= 3:
                visits[day['day']] = sum(p[2] for p in close)
        prior = [count for day, count in visits.items() if day != candidate['day']]
        if len(visits) >= MIN_DAYS and len({_week(day) for day in visits}) >= MIN_WEEKS and prior:
            if candidate['gps_count'] >= max(median(prior) * 2.5, median(prior) + 10):
                return True
    return False


def candidate_summary(day: dict[str, Any], event: dict[str, Any]) -> dict[str, Any] | None:
    """Restrict compressed day evidence to an event without guessing split buckets."""
    from photo_search.api.photo_events_rules import DAY_MS
    if not day.get('complete') or event['start'] // DAY_MS != (event['end'] - 1) // DAY_MS:
        return None
    first = (event['start'] % DAY_MS) // BUCKET_MS
    last = ((event['end'] - 1) % DAY_MS) // BUCKET_MS
    selected = []
    segments = []
    for indices in day['segments']:
        current = []
        for index in indices:
            point = day['points'][index]
            end_bucket = point[5] if len(point) > 5 else point[0]
            if point[0] > last or end_bucket < first:
                continue
            if point[0] < first or end_bucket > last:
                return None
            current.append(len(selected))
            selected.append(point)
        if current:
            segments.append(current)
    gps_count = sum(p[2] for p in selected)
    if gps_count > event['count']:
        return None
    return {'day': day['day'], 'count': event['count'], 'gps_count': gps_count,
            'points': selected, 'complete': True, 'segments': segments, 'segments_complete': True,
            'first': event['start'], 'last': event['end'] - 1}


def evaluate_window(days: list[dict[str, Any]], events: list[dict[str, Any]], *,
                    low_day: int, complete: bool, budget: int = MAX_COMPARISONS) -> tuple[dict[tuple[int, int], str], bool]:
    """Build an isolated 90-day baseline and evaluate exact whole-day activities.

    On incomplete scan or exhausted comparison budget the entire window has no
    automatic decisions.  The caller must apply manual decisions before dedup.
    """
    from photo_search.api.photo_events_rules import DAY_MS

    if not complete or len(days) > 90 or len({d['day'] for d in days}) != len(days):
        return {}, False
    if any(not low_day <= day['day'] < low_day + 90 for day in days):
        return {}, False
    counter = [0]
    references, ready = recurring_routes(days, budget, counter=counter)
    if not ready:
        return {}, False
    by_day = {day['day']: day for day in days}
    decisions = {}
    places = place_index(days)
    history_cache: dict[Any, Any] = {}
    destination_cache: dict[Any, Any] = {}
    for event in events:
        day = by_day.get(event['start'] // DAY_MS)
        if event['kind'] != 'activity' or day is None:
            continue
        candidate = candidate_summary(day, event)
        if candidate is None:
            continue
        key = (event['start'], event['end'])
        if has_new_destination(candidate, references, days, cache=destination_cache, counter=counter, budget=budget):
            decisions[key] = 'new_destination'
        elif frequent_place(candidate, days, index=places):
            decisions[key] = 'frequent_place'
        elif routine_route(candidate, days, references, counter=counter, budget=budget, history_cache=history_cache):
            decisions[key] = 'routine_route'
        elif (has_density_spike(candidate, days, history_cache, counter=counter, budget=budget, index=places) or
              (event.get('gps_clustered') and candidate['gps_count'] >= 5
               and candidate['gps_count'] * 4 >= candidate['count'])):
            decisions[key] = 'special_activity'
        if counter[0] > budget:
            return {}, False
    return decisions, True
