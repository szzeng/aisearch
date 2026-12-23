import datetime as dt

from photo_search.api.photo_events_rules import (
    DAY_MS,
    activity_event,
    add_photo,
    is_dense_activity,
    multiday_event,
    new_day,
)


def key(date, minute=0):
    return (date.toordinal() - 1) * DAY_MS + minute * 60_000


def build_day(date, minutes, points=None):
    aggregate = new_day(date.toordinal() - 1)
    for index, minute in enumerate(minutes):
        point = points[index] if points else (None, None)
        add_photo(aggregate, index + 1, key(date, minute), *point)
    return aggregate


def test_burst_is_not_activity_but_spread_is():
    date = dt.date(2024, 2, 29)
    burst = build_day(date, [10] * 30)
    spread = build_day(date, [0] * 7 + [10] * 7 + [20] * 6)
    assert not is_dense_activity(burst)
    assert is_dense_activity(spread)
    event = activity_event(spread)
    assert event['count'] == 20
    assert (event['start'], event['end']) == (key(date), key(date, 20) + 1)


def test_travel_needs_gps_across_days_and_displacement():
    first = dt.date(2023, 12, 31)
    second = dt.date(2024, 1, 1)
    a = build_day(first, [1, 2, 3, 4], [(0, 0)] * 4)
    same = build_day(second, [1, 2, 3, 4], [(0, 0)] * 4)
    moved = build_day(second, [1, 2, 3, 4], [(0, 1)] * 4)
    assert multiday_event([a, same]) is None
    result = multiday_event([a, moved])
    assert result['kind'] == 'travel' and result['count'] == 8
    assert len(result['preview']) == 8
    assert multiday_event([a, build_day(second + dt.timedelta(days=1), [1] * 4, [(0, 1)] * 4)]) is None


def test_multiday_dense_without_gps_is_never_called_travel():
    date = dt.date(2024, 2, 28)
    minutes = [0] * 7 + [10] * 7 + [20] * 6
    result = multiday_event([build_day(date, minutes), build_day(date + dt.timedelta(days=1), minutes)])
    assert result['kind'] == 'multiday'
    assert result['count'] == 40


def test_activity_duration_must_be_inside_dense_window():
    date = dt.date(2024, 5, 1)
    # Three adjacent bucket IDs can still cover only seconds at their boundaries.
    day = new_day(date.toordinal() - 1)
    for index in range(20):
        seconds = (599_999 if index < 7 else 600_000 if index < 14 else 1_200_000)
        add_photo(day, index + 1, key(date) + seconds, None, None)
    add_photo(day, 21, key(date, 600), None, None)
    assert not is_dense_activity(day)


def test_clustered_gps_is_recorded_for_activity_priority():
    date = dt.date(2024, 5, 1)
    minutes = [0] * 7 + [10] * 7 + [20] * 6
    nearby = build_day(date, minutes, [(0.0, 0.0)] * 20)
    scattered = build_day(date, minutes, [(0.0, 0.0)] * 19 + [(1.0, 1.0)])
    assert activity_event(nearby)['gps_clustered'] is True
    assert activity_event(scattered)['gps_clustered'] is False


def test_activity_excludes_unrelated_photos_outside_dense_window():
    date = dt.date(2024, 5, 1)
    day = build_day(date, [8 * 60] + [18 * 60] * 7 + [18 * 60 + 10] * 7 + [18 * 60 + 30] * 6)
    event = activity_event(day)
    assert event['count'] == 20
    assert event['start'] == key(date, 18 * 60)
    assert event['end'] == key(date, 18 * 60 + 30) + 1
    assert 1 not in event['preview']


def test_four_hour_window_can_touch_twenty_five_buckets():
    date = dt.date(2024, 5, 1)
    day = build_day(date, [8 * 60 + 9, 8 * 60 + 20] + [12 * 60] * 18)
    event = activity_event(day)
    assert event and event['count'] == 20
    assert event['end'] - event['start'] == 231 * 60_000 + 1


def test_activity_gps_priority_uses_only_the_selected_window():
    date = dt.date(2024, 5, 1)
    minutes = [8 * 60] * 3 + [18 * 60] * 7 + [18 * 60 + 10] * 7 + [18 * 60 + 30] * 6
    points = [(0.0, 0.0)] * 3 + [(None, None)] * 20
    day = build_day(date, minutes, points)
    event = activity_event(day)
    assert event['count'] == 20 and event['gps_clustered'] is False
