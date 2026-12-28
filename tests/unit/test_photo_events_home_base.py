import sqlite3

import pytest

from photo_search.api.photo_events_accumulator import add_day_snapshot, finish, initial_state
from photo_search.api.photo_events_home_base import day_location, retained_days
from photo_search.api.photo_events_rules import DAY_MS, add_photo, distance_km, new_day


def day(*buckets, count=None):
    total = sum(bucket[0] for bucket in buckets)
    return {'count': total if count is None else count, 'gps_count': total,
            'gps_buckets': {str(i): bucket for i, bucket in enumerate(buckets)}}


def bucket(point, far=None, count=2):
    return [count, point, point if far is None else far]


def test_home_away_mixed_and_uncertain():
    home, away = [0.0, 0.0], [0.0, 1.0]
    assert day_location(day(bucket(home), bucket(home)), home, 20) == 'HOME'
    assert day_location(day(bucket(away), bucket(away)), home, 20) == 'AWAY'
    assert day_location(day(bucket(home), bucket(away)), home, 20) == 'MIXED'
    assert day_location(day(bucket(home, away), bucket(home)), home, 20) == 'UNKNOWN'
    assert day_location(day(bucket(home, count=4)), home, 20) == 'UNKNOWN'
    assert day_location(day(bucket(home, count=1), bucket(home, count=2)), home, 20) == 'UNKNOWN'
    assert day_location(day(bucket(home), bucket(home), count=100), home, 20) == 'UNKNOWN'


def test_radius_boundary_and_invalid_coordinates():
    home, point = [0.0, 0.0], [0.0, 0.1]
    radius = distance_km(home, point)
    assert day_location(day(bucket(point), bucket(point)), home, radius) == 'HOME'
    assert day_location(day(bucket(point), bucket(point)), home, 5) == 'AWAY'
    assert day_location(day(bucket([float('nan'), 0]), bucket(point)), home, 20) == 'UNKNOWN'
    with pytest.raises(ValueError):
        day_location(day(bucket(point), bucket(point)), [91, 0], 20)


def test_evidence_validation_and_coverage_threshold():
    home, away = [0.0, 0.0], [0.0, 1.0]
    assert day_location(day(bucket(home, count=3), bucket(home, count=3), count=10), home, 20) == 'HOME'
    assert day_location(day(bucket(home, count=3), bucket(home, count=3), count=11), home, 20) == 'UNKNOWN'
    assert day_location(day(bucket(home), bucket(away), bucket(home, away)), home, 20) == 'UNKNOWN'
    corrupt = day(bucket(home), bucket(home))
    corrupt['gps_count'] += 1
    assert day_location(corrupt, home, 20) == 'UNKNOWN'
    corrupt = day(bucket(home), bucket(home))
    corrupt['gps_buckets']['144'] = corrupt['gps_buckets'].pop('0')
    assert day_location(corrupt, home, 20) == 'UNKNOWN'
    assert day_location({}, home, 20) == 'UNKNOWN'


@pytest.mark.parametrize(('locations', 'expected'), [
    (['HOME', 'HOME', 'AWAY', 'AWAY', 'AWAY', 'HOME', 'HOME'], ['AWAY'] * 3),
    (['HOME', 'AWAY', 'HOME'], ['AWAY']),
    (['AWAY', 'HOME', 'AWAY', 'HOME'], ['AWAY', 'HOME', 'AWAY']),
    (['MIXED', 'AWAY', 'UNKNOWN'], ['MIXED', 'AWAY', 'UNKNOWN']),
    (['HOME', 'HOME'], []),
])
def test_only_trim_consecutive_home_days(locations, expected):
    days = [{'location': location} for location in locations]
    assert [item['location'] for item in retained_days(days)] == expected


def test_replay_travel_classifies_before_trimming_home_days():
    state = initial_state()
    home = {'latitude': 0.0, 'longitude': 0.0, 'radius_km': 20}
    for day_number, longitude in [(102, 0.0), (101, 1.0), (100, 0.0)]:
        aggregate = new_day(day_number)
        rows = [(day_number * 10 + i, day_number * DAY_MS + 12 * 3600000 + i * 600000, 0.0, longitude)
                for i in range(4)]
        for asset_id, key, lat, lon in reversed(rows):
            add_photo(aggregate, asset_id, key, lat, lon)
        add_day_snapshot(state, aggregate, [rows[0][1], rows[0][0]], home=home)
    finish(state)
    trip = next(event for event in state['events'] if event['kind'] == 'travel')
    assert trip['start'] == 101 * DAY_MS + 12 * 3600000
    assert trip['end'] == 101 * DAY_MS + 12 * 3600000 + 3 * 600000 + 1
    assert trip['count'] == 4
    assert set(trip['preview']) <= set(range(1010, 1014))
    assert set(trip['location_preview']) <= set(range(1010, 1014))


def test_trimmed_manual_identity_survives_changed_boundary():
    from photo_search.api import photo_events_ignored as ignored
    from photo_search.api.photo_events_enrichment import cover_key

    trip = {'kind': 'travel', 'start': 200, 'end': 300, 'count': 1, 'preview': [5],
            'origin_start': 100, 'origin_end': 400}
    original = {'kind': 'travel', 'start': 100, 'end': 400, 'count': 3, 'preview': [5]}
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.execute('CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT)')
    identity = ignored.ignore_id(trip)
    conn.execute('INSERT INTO metadata VALUES (?,?)', (ignored.key_for_id(identity), ignored.snapshot(trip)))
    assert identity == ignored.ignore_id(original) == '100:400'
    assert ignored.is_ignored(conn, trip) and ignored.is_ignored(conn, original)
    restored = ignored.get(conn, identity)
    assert restored['start'] == 200 and restored['end'] == 300 and restored['ignore_id'] == identity
    assert cover_key(trip) == cover_key(original)
    conn.execute('DELETE FROM metadata')
    conn.execute('INSERT INTO metadata VALUES (?,?)', (ignored.key_for_id('200:300'), ignored.snapshot(
        {'kind': 'activity', 'start': 200, 'end': 300, 'count': 1, 'preview': [5]})))
    assert not ignored.is_ignored(conn, trip)


def test_trimmed_unknown_day_without_gps_has_no_location_fallback():
    from photo_search.places.event_locations import summaries

    state = initial_state()
    home = {'latitude': 0.0, 'longitude': 0.0, 'radius_km': 50}
    for number, longitude in [(102, 0.2), (101, None), (100, -0.2)]:
        aggregate = new_day(number)
        rows = [(number * 10 + i, number * DAY_MS + 12 * 3600000 + i * 600000,
                 None if longitude is None else 0.0, longitude) for i in range(4)]
        for row in reversed(rows):
            add_photo(aggregate, *row)
        add_day_snapshot(state, aggregate, [rows[0][1], rows[0][0]], home=home)
    finish(state)
    trip = next(event for event in state['events'] if event['kind'] == 'travel')
    assert trip['count'] == 4 and trip['location_preview'] == []
    summaries(None, None, [trip])
    assert trip['location_summary'] is None

@pytest.fixture
def home_catalog():
    from contextlib import contextmanager

    conn = sqlite3.connect(':memory:')
    conn.executescript('''
        CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE writes(kind TEXT);
        CREATE TRIGGER metadata_insert AFTER INSERT ON metadata BEGIN INSERT INTO writes VALUES ('insert'); END;
        CREATE TRIGGER metadata_update AFTER UPDATE ON metadata BEGIN INSERT INTO writes VALUES ('update'); END;
        CREATE TABLE assets(asset_id INTEGER PRIMARY KEY, sha256 TEXT, state TEXT);
        CREATE TABLE file_locations(asset_id INTEGER, availability TEXT);
        CREATE TABLE asset_video_metadata(asset_id INTEGER, input_revision TEXT, probe_status TEXT, geo_status TEXT, datum_status TEXT, latitude REAL, longitude REAL);
        CREATE TABLE asset_geo_facts(asset_id INTEGER, input_revision TEXT, status TEXT, datum_status TEXT, latitude REAL, longitude REAL);
        INSERT INTO assets VALUES (1,'a','ACTIVE'),(2,'b','ACTIVE'),(3,'c','ACTIVE'),(4,'d','ACTIVE'),(5,'e','INACTIVE');
        INSERT INTO file_locations VALUES (1,'PRESENT'),(2,'PRESENT'),(3,'PRESENT'),(4,'PRESENT'),(5,'PRESENT');
        INSERT INTO asset_geo_facts VALUES (1,'a','VALID','WGS84',30,0),(2,'b','VALID','WGS84',30.0,-0.0),(3,'c','VALID','WGS84',30.00000001,0),(5,'e','VALID','WGS84',30,0);
    ''')
    class Catalog:
        @contextmanager
        def write(self):
            with conn:
                yield conn
    yield Catalog(), conn
    conn.close()


def test_update_setting_idempotency_and_actual_writes(home_catalog):
    from photo_search.api.photo_events_home_base import SETTING_KEY, update_setting

    catalog, conn = home_catalog
    default = update_setting(catalog, clear=True)
    assert default['revision'] == 0
    assert conn.execute('SELECT * FROM metadata').fetchall() == []
    first = update_setting(catalog, asset_id=1)
    assert first['revision'] == 1
    raw = conn.execute('SELECT value FROM metadata WHERE key=?', (SETTING_KEY,)).fetchone()[0]
    for args in ({'asset_id': 1}, {'asset_id': 2}, {'radius_km': 20}, {'asset_id': 2, 'radius_km': 20}):
        assert update_setting(catalog, **args) == first
    assert conn.execute('SELECT value FROM metadata WHERE key=?', (SETTING_KEY,)).fetchone()[0] == raw
    assert conn.execute('SELECT kind FROM writes').fetchall() == [('insert',)]
    assert update_setting(catalog, asset_id=3)['revision'] == 2
    assert update_setting(catalog, radius_km=30)['revision'] == 3
    assert update_setting(catalog, asset_id=1, radius_km=25)['revision'] == 4
    cleared = update_setting(catalog, clear=True)
    assert cleared['revision'] == 5 and cleared['radius_km'] == 25
    assert update_setting(catalog, clear=True) == cleared
    assert update_setting(catalog, asset_id=1)['revision'] == 6
    assert conn.execute('SELECT kind FROM writes').fetchall() == [('insert',)] + [('update',)] * 5


def test_noop_still_validates_asset_radius_and_disabled_setting(home_catalog):
    from photo_search.api.errors import ApiError
    from photo_search.api.photo_events_home_base import update_setting

    catalog, conn = home_catalog
    with pytest.raises(ApiError):
        update_setting(catalog, radius_km=20)
    first = update_setting(catalog, asset_id=1)
    for kwargs in ({'asset_id': 999}, {'asset_id': 4}, {'asset_id': 5}, {'radius_km': 4}, {'radius_km': 51}):
        with pytest.raises(ApiError):
            update_setting(catalog, **kwargs)
    conn.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
    with pytest.raises(ApiError):
        update_setting(catalog, asset_id=1)
    assert update_setting(catalog, asset_id=2) == first
    assert conn.execute('SELECT kind FROM writes').fetchall() == [('insert',)]



def test_two_catalogs_keep_home_settings_independent(home_catalog):
    from contextlib import contextmanager
    from photo_search.api.photo_events_home_base import read_setting, update_setting

    catalog_a, conn_a = home_catalog
    conn_b = sqlite3.connect(':memory:')
    conn_a.backup(conn_b)
    class SecondCatalog:
        @contextmanager
        def write(self):
            with conn_b:
                yield conn_b
    try:
        update_setting(catalog_a, asset_id=1)
        update_setting(SecondCatalog(), asset_id=3)
        before = read_setting(conn_b)
        update_setting(catalog_a, asset_id=2)
        assert read_setting(conn_b) == before
        assert conn_b.execute('SELECT count(*) FROM writes').fetchone()[0] == 1
        assert read_setting(conn_a)['latitude'] != before['latitude']
    finally:
        conn_b.close()
