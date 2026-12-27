from datetime import date

from photo_search.api.photo_events_routine import (
    frequent_place,
    recurring_routes,
    route_similarity,
    summarize_day,
)
from photo_search.api.photo_events_rules import DAY_MS, add_photo, new_day


def summary(day, coords, photos_per_bucket=3):
    value = new_day(day)
    for bucket, point in enumerate(coords):
        for number in range(photos_per_bucket):
            add_photo(value, 1 + bucket * photos_per_bucket + number,
                      day * DAY_MS + bucket * 600_000 + number, *point)
    return summarize_day(value)


def test_repeated_place_dates_weeks_and_spike():
    start = date(2026, 1, 1).toordinal() - 1
    days = [summary(start + n * 4, [(30, 120)] * 3) for n in range(8)]
    assert frequent_place(days[0], days)
    assert not frequent_place(days[0], days[:7])
    spike = summary(start, [(30, 120)] * 3, photos_per_bucket=12)
    assert not frequent_place(spike, [spike, *days[1:]])
    one_week = [summary(start + n, [(30, 120)] * 3) for n in range(8)]
    assert not frequent_place(one_week[0], one_week)


def test_route_order_reverse_drift_and_budget():
    points = [(30, 120 + n * 0.006) for n in range(5)]
    drift = [(lat + 0.0001, lon) for lat, lon in points]
    assert route_similarity(points, list(reversed(drift))) >= 0.8
    assert route_similarity(points, [points[0], points[3], points[2], points[1], points[4]]) < 0.8
    start = date(2026, 1, 1).toordinal() - 1
    days = [summary(start + n * 4, points if n % 2 else list(reversed(drift))) for n in range(8)]
    confirmed, complete = recurring_routes(days)
    assert complete and confirmed
    assert recurring_routes(days, budget=1) == ([], False)
    assert recurring_routes(days[:3])[0] == []


def test_summary_limits_and_skips_ambiguous_bucket():
    day = new_day(date(2026, 1, 1).toordinal() - 1)
    for i in range(100):
        add_photo(day, i + 1, day['day'] * DAY_MS + i * 600_000, 30, 120)
    add_photo(day, 200, day['day'] * DAY_MS, 31, 121)
    value = summarize_day(day)
    assert len(value['points']) <= 24
    assert next(p for p in value['points'] if p[0] == 0)[3] > 100


def test_new_destination_and_uncertain_bucket_protect_event():
    start = date(2026, 1, 1).toordinal() - 1
    history = [summary(start + n * 4, [(0, 120)] * 15) for n in range(8)]
    candidate = summary(start, [(0, 120)] * 12 + [(0, 120.0105)] * 3)
    assert not frequent_place(candidate, [candidate, *history[1:]])
    days = []
    for n in range(8):
        day_num = start + n * 4
        day = new_day(day_num)
        for b in range(3):
            add_photo(day, b * 10 + 1, day_num * DAY_MS + b * 600_000, 0, 120.003)
            for i in range(9):
                add_photo(day, b * 10 + i + 2, day_num * DAY_MS + b * 600_000 + i + 1, 0, 120.006)
        days.append(summarize_day(day))
    candidate = summary(start, [(0, 120)] * 3, photos_per_bucket=5)
    assert not frequent_place(candidate, [candidate, *days[1:]])


def test_segments_before_sampling_and_distinct_locations():
    from photo_search.api.photo_events_routine import routes
    day = date(2026, 1, 1).toordinal() - 1
    full = summary(day, [(0, 120 + n * 0.003) for n in range(144)], 1)
    assert len(full['segments']) == 1
    assert not full['segments_complete']
    two_points = summary(day, [(0, 120), (0, 120.01), (0, 120)], 3)
    assert routes(two_points) == []


def test_ninety_identical_routes_do_not_exhaust_budget():
    start = date(2026, 1, 1).toordinal() - 1
    points = [(30, 120 + n * 0.006) for n in range(5)]
    days = [summary(start + n, points) for n in range(90)]
    found, complete = recurring_routes(days)
    assert complete and found


def test_routine_route_new_destination_and_density_protection():
    from photo_search.api.photo_events_routine import routine_route
    start = date(2026, 1, 1).toordinal() - 1
    points = [(30, 120 + n * 0.006) for n in range(5)]
    days = [summary(start + n * 4, points) for n in range(8)]
    confirmed, complete = recurring_routes(days)
    assert complete and routine_route(days[0], days, confirmed)
    detour = summary(start, points + [(30.02, 120.03)] * 3)
    assert not routine_route(detour, [detour, *days[1:]], confirmed)
    spike = summary(start, points, 20)
    assert not routine_route(spike, [spike, *days[1:]], confirmed)


def test_quality_rules_use_candidate_buckets():
    from photo_search.api.photo_events_routine import activity_quality
    from photo_search.api.photo_events_rules import activity_event
    day_num = date(2026, 1, 1).toordinal() - 1
    day = new_day(day_num)
    for b in range(3):
        for i in range(8):
            add_photo(day, 1 + b * 8 + i, day_num * DAY_MS + b * 600_000 + i, None, None)
    event = activity_event(day)
    assert event is not None and activity_quality(event, day) == 'gps_insufficient'


def test_window_baseline_isolated_complete_and_atomic():
    from photo_search.api.photo_events_routine import evaluate_window
    start = date(2026, 1, 1).toordinal() - 1
    points = [(30, 120 + n * 0.006) for n in range(5)]
    days = [summary(start + n * 4, points) for n in range(8)]
    day = days[0]
    event = {'kind': 'activity', 'start': day['first'], 'end': day['last'] + 1, 'count': day['count']}
    decisions, complete = evaluate_window(days, [event], low_day=start, complete=True)
    assert complete and decisions == {(event['start'], event['end']): 'routine_route'}
    assert evaluate_window(days, [event], low_day=start, complete=False) == ({}, False)
    assert evaluate_window(days, [event], low_day=start, complete=True, budget=1) == ({}, False)
    assert evaluate_window(days, [event], low_day=start + 1, complete=True) == ({}, False)
    event['count'] -= 1
    assert evaluate_window(days, [event], low_day=start, complete=True)[0] == {}


def test_place_requires_eight_distinct_dates_and_four_weeks():
    start = date(2026, 1, 1).toordinal() - 1
    days = [summary(start + n * 4, [(30 + 0.00005 * (n % 2), 120)] * 3) for n in range(8)]
    assert frequent_place(days[0], days)
    assert not frequent_place(days[0], [days[0]] * 8)
    assert not frequent_place(days[0], days[:7])
    compact = [summary(start + n, [(30, 120)] * 3) for n in range(8)]
    assert not frequent_place(compact[0], compact)


def test_missing_intermediate_route_point_and_partial_overlap():
    points = [(30, 120 + n * 0.006) for n in range(6)]
    assert route_similarity(points, points[:2] + points[3:]) >= 0.8
    different_end = points[:4] + [(30.02, 120.03), (30.03, 120.03)]
    assert route_similarity(points, different_end) == 0


def test_candidate_with_missing_gps_evidence_is_never_routine():
    from photo_search.api.photo_events_routine import routine_route
    start = date(2026, 1, 1).toordinal() - 1
    points = [(30, 120 + n * 0.006) for n in range(5)]
    days = [summary(start + n * 4, points) for n in range(8)]
    references, ready = recurring_routes(days)
    assert ready
    sparse = {**days[0], 'count': days[0]['gps_count'] * 5}
    assert not routine_route(sparse, days, references)
    assert not frequent_place(sparse, days)


def test_many_activities_share_one_route_history_budget():
    from photo_search.api.photo_events_routine import evaluate_window
    start = date(2026, 1, 1).toordinal() - 1
    points = [(30, 120 + n * 0.006) for n in range(5)]
    days = [summary(start + n, points, 5) for n in range(90)]
    events = [{'kind': 'activity', 'start': d['first'], 'end': d['last'] + 1, 'count': d['count']} for d in days]
    decisions, ready = evaluate_window(days, events, low_day=start, complete=True)
    assert ready and len(decisions) == 90


def test_uncertain_route_history_and_dateline_are_conservative():
    start = date(2026, 1, 1).toordinal() - 1
    points = [(30, 120 + n * 0.006) for n in range(5)]
    days = [summary(start + n * 4, points) for n in range(8)]
    for day in days[1:]:
        for point in day['points']:
            point[3] = 100
    assert recurring_routes(days) == ([], True)
    dateline = [summary(start + n * 4, [(0, 179.99), (0, 179.995), (0, 179.9999)]) for n in range(8)]
    assert recurring_routes(dateline) == ([], False)


def test_route_history_uses_route_count_not_entire_day():
    from photo_search.api.photo_events_routine import routine_route
    start = date(2026, 1, 1).toordinal() - 1
    points = [(30, 120 + n * 0.006) for n in range(5)]
    days = [summary(start + n * 4, points, 5) for n in range(8)]
    for day in days[1:]:
        day['points'].append([12, (31, 121), 5, 0])
        day['segments'].append([5])
        day['gps_count'] += 5
        day['count'] += 5
    spike = summary(start, points, 14)
    refs, ready = recurring_routes([spike, *days[1:]])
    assert ready and not routine_route(spike, [spike, *days[1:]], refs)


def test_three_ambiguous_buckets_preserve_possible_new_destination():
    start = date(2026, 1, 1).toordinal() - 1
    history = [summary(start + n * 4, [(0, 120)] * 15, 5) for n in range(8)]
    day = new_day(start)
    for bucket in range(15):
        for i in range(5):
            lon = 120.01 if bucket >= 12 and i else 120
            add_photo(day, bucket * 5 + i + 1, start * DAY_MS + bucket * 600_000 + i, 0, lon)
    candidate = summarize_day(day)
    assert not frequent_place(candidate, [candidate, *history[1:]])


def test_route_density_excludes_separate_time_segment_at_route_endpoint():
    from photo_search.api.photo_events_routine import routine_route
    start = date(2026, 1, 1).toordinal() - 1
    points = [(30, 120 + n * 0.006) for n in range(5)]
    history = [summary(start + n * 4, points, 5) for n in range(8)]
    for day in history[1:]:
        day['points'].append([20, points[-1], 10, 0])
        day['segments'].append([5])
        day['gps_count'] += 10
        day['count'] += 10
    spike = summary(start, points, 14)
    days = [spike, *history[1:]]
    refs, ready = recurring_routes(days)
    assert ready and not routine_route(spike, days, refs)


def test_high_frequency_route_and_place_can_build_complete_baselines():
    from photo_search.api.photo_events_routine import routine_route
    start = date(2026, 1, 1).toordinal() - 1
    points = [(30, 120 + (n // 5) * 0.006) for n in range(30)]
    days = [summary(start + n * 4, points, 2) for n in range(8)]
    assert all(day['complete'] and len(day['points']) <= 24 and sum(p[2] for p in day['points']) == 60 for day in days)
    references, ready = recurring_routes(days)
    assert ready and references and routine_route(days[0], days, references)
    places = [summary(start + n * 4, [(30, 120)] * 30, 2) for n in range(8)]
    assert frequent_place(places[0], places)


def test_high_frequency_new_destination_does_not_disappear_during_compression():
    start = date(2026, 1, 1).toordinal() - 1
    places = [summary(start + n * 4, [(30, 120)] * 30, 2) for n in range(8)]
    candidate = summary(start, [(30, 120)] * 27 + [(30, 120.02)] * 3, 2)
    assert candidate['complete']
    assert not frequent_place(candidate, [candidate, *places[1:]])


def test_twenty_five_moving_buckets_keep_bounded_route_baseline():
    from photo_search.api.photo_events_routine import routine_route
    start = date(2026, 1, 1).toordinal() - 1
    points = [(0, 120 + n * 0.003) for n in range(25)]
    days = [summary(start + n * 4, points, 2) for n in range(8)]
    assert all(day['complete'] and len(day['points']) == 24 for day in days)
    references, ready = recurring_routes(days)
    assert ready and references and routine_route(days[0], days, references)


def test_high_frequency_summaries_persist_through_resume():
    start = date(2026, 1, 1).toordinal() - 1
    import json

    from photo_search.api.photo_events_accumulator import add_rows, finish, initial_state
    rows = []
    for offset in range(8):
        day = start + offset * 4
        for bucket in range(30):
            rows.append((offset * 100 + bucket + 1, day * DAY_MS + bucket * 600_000,
                         30, 120 + (bucket // 5) * 0.006))
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    state = initial_state()
    add_rows(state, tuple(rows[:100]))
    state = json.loads(json.dumps(state))
    add_rows(state, tuple(rows[100:]))
    finish(state)
    assert len(state['routine_days']) == 8
    references, ready = recurring_routes(state['routine_days'])
    assert ready and references


def test_high_frequency_compression_retains_three_distinct_destination_buckets():
    start = date(2026, 1, 1).toordinal() - 1
    normal = [(0, 120 + n * 0.00001) for n in range(27)]
    days = [summary(start + n * 4, normal + [(0, 120)] * 3, 2) for n in range(8)]
    candidate = summary(start, normal + [(0, 120.02)] * 3, 2)
    assert candidate['complete'] and not frequent_place(candidate, [candidate, *days[1:]])


def test_candidate_cannot_introduce_its_own_destination_into_route_baseline():
    from photo_search.api.photo_events_routine import routine_route
    start = date(2026, 1, 1).toordinal() - 1
    route = [(0, 120 + n * 0.006) for n in range(5)]
    candidate = summary(start, route[:2] + [(0.005, 120.009)] + route[2:])
    days = [candidate] + [summary(start + n * 4, route) for n in range(1, 8)]
    references, ready = recurring_routes(days)
    assert ready and references and not routine_route(candidate, days, references)


def test_independent_support_must_belong_to_matched_route_segment():
    from photo_search.api.photo_events_routine import evaluate_window
    start = date(2026, 1, 1).toordinal() - 1
    route = [(30, 120 + n * 0.006) for n in range(5)]
    detour = (30.0045, 120.009)
    candidate = summary(start, route[:2] + [detour] * 3 + route[2:], 5)
    days = [candidate]
    for n in range(1, 8):
        day = summary(start + n * 4, route, 5)
        day['points'].append([15, detour, 5, 0, 1])
        day['segments'].append([5])
        day['gps_count'] += 5
        day['count'] += 5
        days.append(day)
    event = {'kind': 'activity', 'start': candidate['first'], 'end': candidate['last'] + 1, 'count': candidate['count']}
    decisions, ready = evaluate_window(days, [event], low_day=start, complete=True)
    assert ready and set(decisions.values()) == {'new_destination'}


def test_frequent_place_counts_original_buckets_after_compression():
    start = date(2026, 1, 1).toordinal() - 1
    days = []
    for n in range(8):
        points = [(0, 120)] * 3 + [(0, 121 + i * 0.01) for i in range(22)]
        days.append(summary(start + n * 4, points, 7))
    candidate = summary(start, [(0, 120)] * 3, 7)
    assert frequent_place(candidate, [candidate, *days[1:]])


def test_place_index_preserves_nearby_visits_across_cell_and_dateline_boundaries():
    from photo_search.api.photo_events_routine import place_index
    start = date(2026, 1, 1).toordinal() - 1
    for longitude in (120, 179.9999, -179.9999):
        days = [summary(start + n * 4, [(0, longitude + (0.00001 if n % 2 else 0))] * 3) for n in range(8)]
        assert frequent_place(days[0], days) == frequent_place(days[0], days, index=place_index(days))
        assert frequent_place(days[0], days, index=place_index(days))


def test_completed_window_baselines_are_isolated_and_persisted():
    from photo_search.api.photo_events import _complete_routine_windows, _new_state
    start = date(2026, 1, 1).toordinal() - 1
    day_ms = DAY_MS
    state = _new_state(date(2026, 3, 31))
    days = [summary(start + n * 4, [(30, 120)] * 3, 8) for n in range(8)]
    state['accumulator']['routine_days'] = sorted(days, key=lambda d: d['day'], reverse=True)
    event = {'kind': 'activity', 'start': days[0]['first'], 'end': days[0]['last'] + 1,
             'count': days[0]['count'], 'preview': [1]}
    state['accumulator']['events'] = [event]
    state['complete'] = False
    _complete_routine_windows(state)
    assert state['routine_windows'] == {}
    state['complete'] = True
    _complete_routine_windows(state)
    baseline = state['routine_windows'][str(state['low'])]
    assert baseline['complete'] and baseline['decisions'] == [[event['start'], event['end'], 'frequent_place']]
    assert state['high'] - state['low'] == 90 * day_ms


def test_new_destination_protects_quality_filtered_candidate():
    from photo_search.api.photo_events import (
        _complete_routine_windows,
        _display,
        _new_state,
        _prepare_progress,
    )
    start = date(2026, 1, 1).toordinal() - 1
    base = [(30, 120 + n * 0.006) for n in range(5)]
    days = [summary(start + n * 4, base, 5) for n in range(8)]
    detour = summary(start + 32, base + [(30.02, 120.03)] * 3, 5)
    all_days = days + [detour]
    for day in all_days:
        day['quality'] = None
    detour['quality'] = 'gps_dispersed'
    event = {'kind': 'activity', 'start': detour['first'], 'end': detour['last'] + 1,
             'count': detour['count'], 'preview': [1], 'quality_reason': 'gps_dispersed'}
    state = _new_state(date(2026, 3, 31))
    state['complete'] = True
    state['accumulator']['routine_days'] = sorted(all_days, key=lambda day: day['day'], reverse=True)
    state['accumulator']['events'] = [event]
    _prepare_progress(state)
    _complete_routine_windows(state)
    result = _display(state, {'test': 'binding'})
    assert len(result['events']) == 1 and not result['suppressed_events']


def test_hidden_candidate_capacity_keeps_excess_visible_and_manual_keep_wins():
    from photo_search.api.photo_events import _display, _new_state, _prepare_progress
    state = _new_state(date(2026, 3, 31))
    state['complete'] = True
    low = state['low']
    state['routine_windows'][str(low)] = {'complete': True, 'decisions': []}
    events = [{'kind': 'activity', 'start': low + 1000 + n * 100, 'end': low + 1050 + n * 100,
               'count': 20, 'preview': [n + 1], 'quality_reason': 'gps_insufficient'} for n in range(210)]
    state['accumulator']['events'] = events
    _prepare_progress(state)
    result = _display(state, {'test': 'binding'})
    assert len(result['suppressed_events']) == 200 and len(result['events']) == 10
    chosen = result['suppressed_events'][0]
    kept = frozenset({f"{chosen['start']}:{chosen['end']}"})
    result = _display(state, {'test': 'binding'}, kept)
    assert any(event['start'] == chosen['start'] for event in result['events'])
    assert all(event['start'] != chosen['start'] for event in result['suppressed_events'])


def test_incomplete_baseline_does_not_filter_low_quality_candidate():
    from photo_search.api.photo_events import _display, _new_state, _prepare_progress
    state = _new_state(date(2026, 3, 31))
    low = state['low']
    state['routine_windows'][str(low)] = {'complete': False, 'decisions': []}
    state['accumulator']['events'] = [{'kind': 'activity', 'start': low + 1000, 'end': low + 2000,
                                      'count': 20, 'preview': [1], 'quality_reason': 'gps_insufficient'}]
    _prepare_progress(state)
    result = _display(state, {'test': 'binding'})
    assert len(result['events']) == 1 and not result['suppressed_events']


def test_repeated_route_can_filter_activity_covering_only_part_of_day():
    from photo_search.api.photo_events_routine import evaluate_window
    from photo_search.api.photo_events_rules import activity_event
    start = date(2026, 1, 1).toordinal() - 1
    route = [(30, 120), (30, 120.005), (30, 120.01)]
    days, events = [], []
    for n in range(8):
        day_num = start + n * 4
        day = new_day(day_num)
        for group in (0, 50):
            for bucket, point in enumerate(route):
                for i in range(10):
                    add_photo(day, n * 1000 + group * 10 + bucket * 10 + i + 1,
                              day_num * DAY_MS + (group + bucket) * 600_000 + i, *point)
        days.append(summarize_day(day))
        events.append(activity_event(day))
    decisions, ready = evaluate_window(days, events, low_day=start, complete=True)
    assert ready and len(decisions) == 8 and set(decisions.values()) == {'routine_route'}


def test_routine_travel_is_filtered_before_dedup_but_special_multiday_is_preserved():
    from photo_search.api.photo_events import _display, _new_state, _prepare_progress
    state = _new_state(date(2026, 3, 31))
    state['complete'] = True
    low = state['low']
    first, second = low + DAY_MS, low + 2 * DAY_MS
    daily = [[first // DAY_MS, first + 1000, first + 2000, None],
             [second // DAY_MS, second + 1000, second + 2000, 'gps_insufficient']]
    decisions = [[first + 1000, first + 2001, 'routine_route'], [second + 1000, second + 2001, 'routine_route']]
    state['routine_windows'][str(low)] = {'complete': True, 'decisions': decisions, 'daily': daily}
    travel = {'kind': 'travel', 'start': first + 1000, 'end': second + 2001, 'count': 80, 'preview': [1]}
    inner = {'kind': 'activity', 'start': first + 1200, 'end': first + 1800, 'count': 20, 'preview': [2]}
    state['accumulator']['events'] = [travel, inner]
    _prepare_progress(state)
    result = _display(state, {'test': 'binding'})
    assert any(event['kind'] == 'travel' for event in result['suppressed_events'])
    assert any(event['kind'] == 'activity' for event in result['events'])
    state['accumulator']['events'] = [{**travel, 'kind': 'multiday'}]
    state['routine_windows'][str(low)]['decisions'][0][2] = 'special_activity'
    result = _display(state, {'test': 'binding'})
    assert any(event['kind'] == 'multiday' for event in result['events'])
    assert not result['suppressed_events']


def test_high_route_density_protects_scattered_event_from_quality_filter():
    from photo_search.api.photo_events import (
        _complete_routine_windows,
        _display,
        _new_state,
        _prepare_progress,
    )
    from photo_search.api.photo_events_rules import activity_event
    start = date(2026, 1, 1).toordinal() - 1
    points = [(30, 120 + n * 0.006) for n in range(6)]
    days = [summary(start + n * 4, points, 1) for n in range(7)]
    target_day = start + 28
    raw = new_day(target_day)
    for bucket, point in enumerate(points):
        for i in range(5):
            add_photo(raw, 1000 + bucket * 5 + i, target_day * DAY_MS + bucket * 600_000 + i, *point)
    target = summarize_day(raw)
    event = activity_event(raw)
    assert event is not None and not event['gps_clustered']
    event['quality_reason'] = 'gps_dispersed'
    days.append(target)
    for day in days:
        day['quality'] = None
    state = _new_state(date(2026, 3, 31))
    state['complete'] = True
    state['accumulator']['routine_days'] = sorted(days, key=lambda value: value['day'], reverse=True)
    state['accumulator']['events'] = [event]
    _prepare_progress(state)
    _complete_routine_windows(state)
    result = _display(state, {'test': 'binding'})
    assert len(result['events']) == 1 and not result['suppressed_events']


def test_route_density_history_cannot_protect_an_unrelated_location():
    from photo_search.api.photo_events_routine import evaluate_window
    from photo_search.api.photo_events_rules import activity_event
    start = date(2026, 1, 1).toordinal() - 1
    route = [(30, 120 + n * 0.006) for n in range(6)]
    days = [summary(start + n * 4, route, 1) for n in range(8)]
    high = summary(start + 28, route, 5)
    days[7] = high
    raw = new_day(start + 24)
    for bucket, point in enumerate(route):
        add_photo(raw, 100 + bucket, raw['day'] * DAY_MS + bucket * 600_000, *point)
    for bucket in range(6):
        for i in range(5):
            add_photo(raw, 1000 + bucket * 5 + i, raw['day'] * DAY_MS + (30 + bucket) * 600_000 + i,
                      31, 121 + bucket * 0.006)
    days[6] = summarize_day(raw)
    remote = activity_event(raw)
    assert remote is not None and remote['count'] == 30
    spike = {'kind': 'activity', 'start': high['first'], 'end': high['last'] + 1, 'count': high['count']}
    decisions, complete = evaluate_window(days, [spike, remote], low_day=start, complete=True)
    assert complete and decisions[(spike['start'], spike['end'])] == 'special_activity'
    assert (remote['start'], remote['end']) not in decisions
