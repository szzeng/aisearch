from __future__ import annotations

import base64
import datetime as dt
import json

import pytest
from httpx import AsyncClient
from p3_persons_page_fixtures import seed_library

from photo_search.taken_time import contract


def _seed_event_gps(db, asset_id):
    digest = db.execute('SELECT sha256 FROM assets WHERE asset_id=?', (asset_id,)).fetchone()[0]
    db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(?,?,?,1,'VALID','EXIF_GPS','test',?,'{}',30,120,'WGS84',1,1)", (asset_id, f'event-fixture-{asset_id}', digest, digest))


def test_home_base_replays_summaries_without_rescanning(api_env, monkeypatch):
    from photo_search.api import photo_events_day_scan

    seeded = seed_library(api_env, {f'home-{day}-{i}.jpg': [] for day in range(3) for i in range(4)})
    catalog = api_env.service.catalog
    with catalog.write() as db:
        db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
        db.execute('INSERT INTO effective_time_backfill VALUES(1,1,0,0,1) ON CONFLICT(singleton) DO UPDATE SET rules_version=1,complete=1')
        for name, item in seeded.items():
            _, day_index, suffix = name.split('-')
            day_index, index = int(day_index), int(suffix.split('.')[0])
            day = dt.date.today() - dt.timedelta(days=4-day_index)
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE') ON CONFLICT(asset_id) DO UPDATE SET effective_time_sort=excluded.effective_time_sort,effective_time_source='CAPTURE'",
                       (item['asset_id'], contract.civil_key(day.year, day.month, day.day, 12, index * 10)))
            _seed_event_gps(db, item['asset_id'])
            if day_index == 1:
                db.execute('UPDATE asset_geo_facts SET longitude=120.25 WHERE asset_id=?', (item['asset_id'],))
    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        first = await client.post('/api/v1/memories/events/scan', headers=headers)
        assert first.status_code == 200, first.text
        assert next(event for event in first.json()['events'] if event['kind'] == 'travel')['count'] == 12
        monkeypatch.setattr(photo_events_day_scan, 'read_scan_batch', lambda *args, **kwargs: pytest.fail('unexpected raw photo scan'))
        asset = seeded['home-0-0.jpg']['asset_id']
        setting = await client.put(f'/api/v1/memories/events/home-base?asset_id={asset}', headers=headers)
        assert setting.status_code == 200, setting.text
        assert setting.json()['revision'] == 1
        assert (await client.get('/api/v1/memories/events/home-base')).json()['enabled']
        for _ in range(20):
            response = await client.post('/api/v1/memories/events/scan', headers=headers)
            assert response.status_code == 200, response.text
            if response.json()['complete'] and not response.json()['updating']:
                break
        else:
            pytest.fail('home base replay did not finish')
        discovery = api_env.context.photo_events()
        for query in (f'asset_id={asset}', f"asset_id={seeded['home-0-1.jpg']['asset_id']}", 'radius_km=20'):
            repeated = await client.put(f'/api/v1/memories/events/home-base?{query}', headers=headers)
            assert repeated.status_code == 200 and repeated.json()['revision'] == 1
            with catalog.read_snapshot() as source, discovery.simple._cache() as cache:
                assert discovery.simple._step(cache, source, today=dt.date.today())['phase'] == 'current'
                assert cache.execute('SELECT * FROM simple_replay').fetchone() is None
                assert cache.execute('SELECT revision FROM simple_home_applied').fetchone()[0] == 1
        event = next(event for event in response.json()['events'] if event['kind'] == 'travel')
        assert event['count'] == 4
        place = {"label": "杭州市", "source": "GPS_ADMIN"}
        target_id = seeded['home-1-0.jpg']['asset_id']
        with monkeypatch.context() as patch:
            from photo_search.places import event_locations

            patch.setattr(event_locations, "card_labels",
                          lambda db, root, ids, **kw: {target_id: place} if target_id in ids else {})
            for suffix in ("timeline", "assets"):
                page = await client.get(f"/api/v1/memories/events/{event['event_id']}/{suffix}")
                assert page.status_code == 200, page.text
                assert {a["asset_id"]: a["card_place"] for a in page.json()["assets"]
                        if "card_place" in a} == {target_id: place}
        members = await client.get(f"/api/v1/memories/events/{event['event_id']}/assets")
        assert members.status_code == 200, members.text
        assert {a['asset_id'] for a in members.json()['assets']} == {v['asset_id'] for k, v in seeded.items() if k.startswith('home-1-')}
        saved = await client.post(f"/api/v1/memories/events/{event['event_id']}/save", headers=headers,
                                  json={'name': '旅行', 'create_request_id': 'home-base-test-save'})
        assert saved.status_code == 200, saved.text
        assert saved.json()['collection']['member_count'] == 4
        cover_id = seeded['home-1-0.jpg']['asset_id']
        cover = await client.put(f"/api/v1/memories/events/{event['event_id']}/cover?asset_id={cover_id}", headers=headers)
        assert cover.status_code == 200, cover.text
        hidden = await client.delete(f"/api/v1/memories/events/{event['event_id']}", headers=headers)
        assert hidden.status_code == 200, hidden.text
        radius = await client.put('/api/v1/memories/events/home-base?radius_km=30', headers=headers)
        assert radius.status_code == 200 and radius.json()['revision'] == 2
        discovery = api_env.context.photo_events()
        with catalog.read_snapshot() as source, discovery.simple._cache() as cache:
            assert discovery.simple._step(cache, source, today=dt.date.today())['phase'] == 'start_replay'
        with catalog.read_snapshot() as source, discovery.simple._cache() as cache:
            assert discovery.simple._step(cache, source, today=dt.date.today())['phase'] == 'clear'
        with discovery.simple._cache() as cache:
            before_replay = tuple(cache.execute('SELECT * FROM simple_replay').fetchone())
            before_job = tuple(cache.execute('SELECT * FROM simple_home_replay').fetchone())
            assert cache.execute('SELECT revision FROM simple_home_applied').fetchone()[0] == 1
        repeated = await client.put('/api/v1/memories/events/home-base?radius_km=30', headers=headers)
        assert repeated.status_code == 200 and repeated.json()['revision'] == 2
        with catalog.read_snapshot() as source, discovery.simple._cache() as cache:
            assert tuple(cache.execute('SELECT * FROM simple_replay').fetchone()) == before_replay
            assert tuple(cache.execute('SELECT * FROM simple_home_replay').fetchone()) == before_job
            assert cache.execute('SELECT revision FROM simple_home_applied').fetchone()[0] == 1
            assert discovery.simple._step(cache, source, today=dt.date.today())['phase'] == 'days'
        for _ in range(20):
            response = await client.post('/api/v1/memories/events/scan', headers=headers)
            assert response.status_code == 200, response.text
            if response.json()['complete'] and not response.json()['updating']:
                break
        else:
            pytest.fail('radius replay did not finish')
        with discovery.simple._cache() as cache:
            assert cache.execute('SELECT revision FROM simple_home_applied').fetchone()[0] == 2
            assert not any(json.loads(row[0])['kind'] == 'travel' for row in cache.execute('SELECT payload FROM event_raw_candidate'))
        changed = await client.put('/api/v1/memories/events/home-base?radius_km=25', headers=headers)
        assert changed.status_code == 200 and changed.json()['revision'] == 3
        with catalog.read_snapshot() as source, discovery.simple._cache() as cache:
            assert discovery.simple._step(cache, source, today=dt.date.today())['phase'] == 'start_replay'
        cleared = await client.delete('/api/v1/memories/events/home-base', headers=headers)
        assert cleared.status_code == 200 and cleared.json()['revision'] == 4
        with catalog.read_snapshot() as source, discovery.simple._cache() as cache:
            assert discovery.simple._step(cache, source, today=dt.date.today())['phase'] == 'restart'
            assert cache.execute('SELECT revision FROM simple_home_applied').fetchone()[0] == 2
        for _ in range(20):
            response = await client.post('/api/v1/memories/events/scan', headers=headers)
            assert response.status_code == 200, response.text
            if response.json()['complete'] and not response.json()['updating']:
                break
        else:
            pytest.fail('clear replay did not finish')
        repeated = await client.delete('/api/v1/memories/events/home-base', headers=headers)
        assert repeated.status_code == 200 and repeated.json()['revision'] == 4
        with catalog.read_snapshot() as source, discovery.simple._cache() as cache:
            assert discovery.simple._step(cache, source, today=dt.date.today())['phase'] == 'current'
            assert cache.execute('SELECT * FROM simple_replay').fetchone() is None
            assert cache.execute('SELECT revision FROM simple_home_applied').fetchone()[0] == 4
        assert not any(event['kind'] == 'travel' for event in response.json()['events'])
        ignored = await client.get('/api/v1/memories/events/ignored')
        assert ignored.status_code == 200, ignored.text
        identity = ignored.json()['events'][0]['ignore_id']
        restored = await client.delete(f'/api/v1/memories/events/ignored/{identity}', headers=headers)
        assert restored.status_code == 200, restored.text
        listing = await client.get('/api/v1/memories/events')
        assert listing.status_code == 200, listing.text
        full_trip = next(event for event in listing.json()['events'] if event['kind'] == 'travel')
        assert full_trip['count'] == 12
        assert full_trip['cover_asset_id'] == cover_id
    api_env.scenario(scenario)


def test_event_discover_members_and_save_idempotently(api_env, monkeypatch):
    from photo_search.places import event_locations

    calls = []
    original_summaries = event_locations.summaries

    def track(catalog, root, events):
        calls.append([event['event_id'] for event in events])
        original_summaries(catalog, root, events)
        for event in events:
            event['location_summary'] = {'locations': [{'label': 'Synthetic place'}]}

    monkeypatch.setattr(event_locations, 'summaries', track)
    seeded = seed_library(api_env, {**{f'event-{i}.jpg': [] for i in range(25)}, 'unrelated.jpg': []})
    today = dt.date.today()
    day = today - dt.timedelta(days=1)
    with api_env.service.catalog.write() as db:
        db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
        db.execute('INSERT INTO effective_time_backfill VALUES(1,1,0,0,1) '
                   'ON CONFLICT(singleton) DO UPDATE SET rules_version=1,complete=1')
        for index, (name, item) in enumerate(seeded.items()):
            key = (contract.civil_key(day.year, day.month, day.day, 8) if name == 'unrelated.jpg'
                   else contract.civil_key(day.year, day.month, day.day, 12, (index % 3) * 10))
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE') ON CONFLICT(asset_id) "
                       "DO UPDATE SET effective_time_sort=excluded.effective_time_sort,effective_time_source='CAPTURE'",
                       (item['asset_id'], key))
            _seed_event_gps(db, item['asset_id'])

    async def scenario(client: AsyncClient) -> None:
        csrf = await api_env.authenticate(client)
        assert api_env.context._photo_events is None
        headers = api_env.post_headers(csrf)
        home = await client.get('/')
        assert '/web/photo-events.js' in home.text
        assert (await client.get('/web/photo-events.js')).status_code == 200
        scanned = await client.post('/api/v1/memories/events/scan', headers=headers)
        assert scanned.status_code == 200, scanned.text
        body = scanned.json()
        assert body['complete'] and len(body['events']) == 1
        assert body['progress']['checked_assets'] == body['progress']['eligible_photos'] == 26
        assert body['progress']['position_date'] == body['progress']['range_start_date']
        event = body['events'][0]
        assert event['count'] == 25 and event['kind'] == 'activity'
        calls.clear()
        detail = await client.get(f"/api/v1/memories/events/{event['event_id']}")
        assert detail.status_code == 200, detail.text
        assert set(detail.json()) == {'event'} and detail.json()['event']['event_id'] == event['event_id']
        assert detail.json()['event']['location_summary']['locations'][0]['label'] == 'Synthetic place'
        assert calls == [[event['event_id']]]
        stale = await client.get('/api/v1/memories/events/not-an-event')
        assert stale.status_code == 409
        verify = await client.get('/api/v1/memories/events?verify=true')
        assert verify.status_code == 200 and verify.json()['events'][0]['event_id'] == event['event_id']
        calls.clear()
        members = await client.get(f"/api/v1/memories/events/{event['event_id']}/assets")
        assert members.status_code == 200, members.text
        assert len(members.json()['assets']) == 25
        assert calls == [[event['event_id']]]
        assert seeded['unrelated.jpg']['asset_id'] not in [item['asset_id'] for item in members.json()['assets']]
        bad_cursor = base64.urlsafe_b64encode(json.dumps([event['event_id'], [event['start'], 2**63], -1]).encode()).decode().rstrip('=')
        bad = await client.get(f"/api/v1/memories/events/{event['event_id']}/assets", params={'cursor': bad_cursor})
        assert bad.status_code == 409, bad.text
        payload = {'name': '完整精彩事件', 'create_request_id': 'event-test-idempotency'}
        calls.clear()
        saved = await client.post(f"/api/v1/memories/events/{event['event_id']}/save", headers=headers, json=payload)
        assert saved.status_code == 200, saved.text
        assert calls == []
        assert saved.json()['collection']['member_count'] == 25
        with api_env.service.catalog.write() as db:
            db.execute('UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1')
        retry = await client.post(f"/api/v1/memories/events/{event['event_id']}/save", headers=headers, json=payload)
        assert retry.status_code == 200, retry.text
        assert retry.json()['reused'] is True
        assert retry.json()['collection']['collection_id'] == saved.json()['collection']['collection_id']
    api_env.scenario(scenario)


def test_api_rejects_suppressed_cached_event_and_saves_retained_event(api_env, monkeypatch):
    from photo_search.places import event_locations

    seeded = seed_library(api_env, {f'dedup-{i}.jpg': [] for i in range(25)})
    day = dt.date.today() - dt.timedelta(days=1)
    catalog = api_env.service.catalog
    with catalog.write() as db:
        db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
        db.execute('INSERT INTO effective_time_backfill VALUES(1,1,0,0,1) ON CONFLICT(singleton) DO UPDATE SET rules_version=1,complete=1')
        for index, item in enumerate(seeded.values()):
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE') ON CONFLICT(asset_id) DO UPDATE SET effective_time_sort=excluded.effective_time_sort,effective_time_source='CAPTURE'", (item['asset_id'], contract.civil_key(day.year, day.month, day.day, 12, (index % 3) * 10)))
            _seed_event_gps(db, item['asset_id'])
    calls = []
    original = event_locations.summaries
    def track(catalog, root, events):
        calls.append([event['event_id'] for event in events])
        return original(catalog, root, events)
    monkeypatch.setattr(event_locations, 'summaries', track)
    async def scenario(client: AsyncClient) -> None:
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        scanned = (await client.post('/api/v1/memories/events/scan', headers=headers)).json()
        activity = scanned['events'][0]
        service = api_env.context.photo_events()
        with service.simple._cache() as cache:
            state = json.loads(cache.execute('SELECT payload FROM simple_snapshot WHERE singleton=1').fetchone()[0])
            state['accumulator']['events'].append({'kind':'travel', 'start':activity['start']-1, 'end':activity['end']+1, 'count':25, 'preview':activity['preview']})
            cache.execute('UPDATE simple_snapshot SET payload=? WHERE singleton=1',
                          (json.dumps(state, ensure_ascii=False, separators=(',', ':')).encode(),))
        service.simple._memo = None
        calls.clear()
        listing = await client.get('/api/v1/memories/events')
        assert listing.status_code == 200
        events = listing.json()['events']
        assert len(events) == 1 and events[0]['kind'] == 'travel' and events[0]['count'] == 25
        assert calls == [[events[0]['event_id']]]
        stale_members = await client.get(f"/api/v1/memories/events/{activity['event_id']}/assets")
        assert stale_members.status_code == 409 and stale_members.json()['code'] == 'PHOTO_EVENTS_STALE'
        payload = {'name':'去重后合集', 'create_request_id':'dedup-api-save'}
        stale_save = await client.post(f"/api/v1/memories/events/{activity['event_id']}/save", headers=headers, json=payload)
        assert stale_save.status_code == 409 and stale_save.json()['code'] == 'PHOTO_EVENTS_STALE'
        retained = events[0]['event_id']
        members = await client.get(f'/api/v1/memories/events/{retained}/assets')
        assert members.status_code == 200 and len(members.json()['assets']) == 25
        saved = await client.post(f'/api/v1/memories/events/{retained}/save', headers=headers, json=payload)
        assert saved.status_code == 200 and saved.json()['collection']['member_count'] == 25
        again = await client.post(f'/api/v1/memories/events/{retained}/save', headers=headers, json=payload)
        assert again.status_code == 200 and again.json()['reused'] is True
    api_env.scenario(scenario)


def test_event_cover_and_persistent_ignore_api(api_env):
    seeded = seed_library(api_env, {**{f'manual-{i}.jpg': [] for i in range(25)}, 'outside.jpg': []})
    day = dt.date.today() - dt.timedelta(days=1)
    catalog = api_env.service.catalog
    with catalog.write() as db:
        db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
        db.execute('INSERT INTO effective_time_backfill VALUES(1,1,0,0,1) ON CONFLICT(singleton) DO UPDATE SET rules_version=1,complete=1')
        for index, (name, item) in enumerate(seeded.items()):
            hour, minute = (8, 0) if name == 'outside.jpg' else (12, (index % 3) * 10)
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE') ON CONFLICT(asset_id) DO UPDATE SET effective_time_sort=excluded.effective_time_sort,effective_time_source='CAPTURE'", (item['asset_id'], contract.civil_key(day.year, day.month, day.day, hour, minute)))
            _seed_event_gps(db, item['asset_id'])
    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        response = await client.post('/api/v1/memories/events/scan', headers=headers)
        assert response.status_code == 200, response.text
        event = response.json()['events'][0]
        event_id = event['event_id']
        event_path = f'/api/v1/memories/events/{event_id}/timeline'
        event_rows = await client.get(event_path)
        span = await client.get(event_path, params={'navigation_range':'true', 'position_summary':'true'})
        assert span.status_code == 200, span.text
        info = span.json()
        assert info['position_total'] == len(event_rows.json()['assets']) == 25
        metadata_page = await client.get(event_path, params={'position_metadata':'true', 'limit':6})
        assert metadata_page.status_code == 200, metadata_page.text
        assert (metadata_page.json()['position_start'], metadata_page.json()['position_count'], metadata_page.json()['position_total']) == (0, 6, 25)
        for index in (0, 12, 24):
            positioned = await client.get(event_path, params={'seek_position':index, 'limit':6,
                'position_revision':info['position_revision'], 'position_read_version':info['read_version']})
            assert positioned.status_code == 200, positioned.text
            assert positioned.json()['seek_asset_id'] == event_rows.json()['assets'][index]['asset_id']
        stale_position = await client.get(event_path, params={'seek_position':0, 'position_revision':'bad', 'position_read_version':info['read_version']})
        assert stale_position.status_code == 409
        chosen = next(item['asset_id'] for name, item in seeded.items() if name != 'outside.jpg' and item['asset_id'] not in event['preview'])
        denied = await client.put(f'/api/v1/memories/events/{event_id}/cover', params={'asset_id':chosen})
        assert denied.status_code == 403
        rejected = await client.put(f'/api/v1/memories/events/{event_id}/cover', params={'asset_id':seeded['outside.jpg']['asset_id']}, headers=headers)
        assert rejected.status_code == 422
        changed = await client.put(f'/api/v1/memories/events/{event_id}/cover', params={'asset_id':chosen}, headers=headers)
        assert changed.status_code == 200, changed.text
        listing = await client.get('/api/v1/memories/events')
        assert listing.json()['events'][0]['cover_asset_id'] == chosen
        removed = await client.delete(f'/api/v1/memories/events/{event_id}', headers=headers)
        assert removed.status_code == 200, removed.text
        assert (await client.get('/api/v1/memories/events')).json()['events'] == []
        stale = await client.get(f'/api/v1/memories/events/{event_id}/assets')
        assert stale.status_code == 409 and stale.json()['code'] == 'PHOTO_EVENTS_STALE'
        stale_detail = await client.get(f'/api/v1/memories/events/{event_id}')
        assert stale_detail.status_code == 409 and stale_detail.json()['code'] == 'PHOTO_EVENTS_STALE'
        stale_timeline = await client.get(f'/api/v1/memories/events/{event_id}/timeline')
        assert stale_timeline.status_code == 409 and stale_timeline.json()['code'] == 'PHOTO_EVENTS_STALE'
        payload = {'name':'隐藏后不可新建', 'create_request_id':'hidden-event-save'}
        assert (await client.post(f'/api/v1/memories/events/{event_id}/save', headers=headers, json=payload)).status_code == 409
        assert catalog.read_one('SELECT COUNT(*) FROM photo_collections')[0] == 0
        refreshed = await client.post('/api/v1/memories/events/scan', headers=headers)
        assert refreshed.status_code == 200
        assert refreshed.json()['events'] == []
        ignored = await client.get('/api/v1/memories/events/ignored')
        assert ignored.status_code == 200 and len(ignored.json()['events']) == 1
        identity = ignored.json()['events'][0]['ignore_id']
        timeline = await client.get(f'/api/v1/memories/events/ignored/{identity}/timeline')
        assert timeline.status_code == 200, timeline.text
        assert len(timeline.json()['assets']) == 25
        ignored_path = f'/api/v1/memories/events/ignored/{identity}/timeline'
        ignored_summary = await client.get(ignored_path, params={'navigation_range':'true', 'position_summary':'true'})
        assert ignored_summary.status_code == 200, ignored_summary.text
        ignored_info = ignored_summary.json()
        ignored_target = await client.get(ignored_path, params={'seek_position':12, 'limit':6,
            'position_revision':ignored_info['position_revision'], 'position_read_version':ignored_info['read_version']})
        assert ignored_target.status_code == 200, ignored_target.text
        assert ignored_target.json()['seek_asset_id'] == timeline.json()['assets'][12]['asset_id']
        middle = timeline.json()['assets'][10]['anchor']
        later = await client.get(f'/api/v1/memories/events/ignored/{identity}/timeline', params={'cursor':middle})
        earlier = await client.get(f'/api/v1/memories/events/ignored/{identity}/timeline', params={'before_cursor':middle})
        assert len(later.json()['assets']) == 14 and len(earlier.json()['assets']) == 10
        limited_before = await client.get(f'/api/v1/memories/events/ignored/{identity}/timeline', params={'before_cursor':middle, 'limit':3})
        limited_after = await client.get(f'/api/v1/memories/events/ignored/{identity}/timeline', params={'cursor':middle, 'limit':3})
        assert [a['asset_id'] for a in limited_before.json()['assets']] == [a['asset_id'] for a in timeline.json()['assets'][7:10]]
        assert [a['asset_id'] for a in limited_after.json()['assets']] == [a['asset_id'] for a in timeline.json()['assets'][11:14]]
        assert not ({a['asset_id'] for a in later.json()['assets']} & {a['asset_id'] for a in earlier.json()['assets']})
        ignored_snapshot = await client.get(f'/api/v1/memories/events/ignored/{identity}')
        assert ignored_snapshot.status_code == 200 and ignored_snapshot.json()['event']['ignore_id'] == identity
        ignored_detail = await client.get(f'/api/v1/memories/events/ignored/{identity}/assets')
        assert ignored_detail.status_code == 200, ignored_detail.text
        assert {item['asset_id'] for item in ignored_detail.json()['assets']} == {
            item['asset_id'] for name, item in seeded.items() if name != 'outside.jpg'}
        restored = await client.delete(f'/api/v1/memories/events/ignored/{identity}', headers=headers)
        assert restored.status_code == 200 and restored.json()['restored'] is True
        assert (await client.get(f'/api/v1/memories/events/ignored/{identity}')).status_code == 409
        assert (await client.get(f'/api/v1/memories/events/ignored/{identity}/assets')).status_code == 409
        assert (await client.get('/api/v1/memories/events')).json()['events'][0]['cover_asset_id'] == chosen
    api_env.scenario(scenario)


def test_suppressed_candidate_restore_and_api_consistency(api_env):
    seeded = seed_library(api_env, {f'weak-{i}.jpg': [] for i in range(105)})
    day = dt.date.today() - dt.timedelta(days=1)
    with api_env.service.catalog.write() as db:
        db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
        db.execute('INSERT INTO effective_time_backfill VALUES(1,1,0,0,1) ON CONFLICT(singleton) DO UPDATE SET rules_version=1,complete=1')
        for index, item in enumerate(seeded.values()):
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE') ON CONFLICT(asset_id) DO UPDATE SET effective_time_sort=excluded.effective_time_sort,effective_time_source='CAPTURE'", (item['asset_id'], contract.civil_key(day.year, day.month, day.day, 12, (index % 3) * 10)))
    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        scan = await client.post('/api/v1/memories/events/scan', headers=headers)
        assert scan.status_code == 200, scan.text
        body = scan.json()
        assert not body['events'] and len(body['suppressed_events']) == 1
        event = body['suppressed_events'][0]
        path = '/api/v1/memories/events/' + event['event_id']
        assert (await client.get(path)).status_code == 409
        assert (await client.get(path + '/assets')).status_code == 409
        assert (await client.get(path + '/timeline')).status_code == 409
        assert (await client.get(path + '/people')).status_code == 409
        preview_path = '/api/v1/memories/events/suppressed/' + event['event_id'] + '/assets'
        preview = await client.get(preview_path)
        assert preview.status_code == 200, preview.text
        cursor = preview.json()['next_cursor']
        assert cursor
        second = await client.get(preview_path, params={'cursor': cursor})
        assert second.status_code == 200
        assert {item['asset_id'] for item in preview.json()['assets'] + second.json()['assets']} == {item['asset_id'] for item in seeded.values()}
        assert (await client.post(path + '/save', headers=headers, json={'name': 'x', 'create_request_id': 'weak-save'})).status_code == 409
        assert (await client.post('/api/v1/memories/events/suppressed/' + event['event_id'] + '/restore')).status_code == 403
        restored = await client.post('/api/v1/memories/events/suppressed/' + event['event_id'] + '/restore', headers=headers)
        assert restored.status_code == 200, restored.text
        assert (await client.get(preview_path)).status_code == 409
        assert (await client.get(preview_path, params={'cursor': cursor})).status_code == 409
        assert (await client.get(path)).status_code == 200
        assert len((await client.get(path + '/assets')).json()['assets']) == 100
        timeline = await client.get(path + '/timeline', params={'limit': 10})
        assert timeline.status_code == 200 and timeline.json()['assets']
        assert (await client.get(path + '/people')).status_code == 200
        selected = event['preview'][0]
        assert (await client.put(path + '/cover', params={'asset_id': selected}, headers=headers)).status_code == 200
        saved = await client.post(path + '/save', headers=headers, json={'name': '恢复活动', 'create_request_id': 'restored-save'})
        assert saved.status_code == 200 and saved.json()['collection']['member_count'] == 105
        hidden = await client.delete(path, headers=headers)
        assert hidden.status_code == 200
        assert (await client.get(path)).status_code == 409
        ignored = await client.get('/api/v1/memories/events/ignored')
        identity = ignored.json()['events'][0]['ignore_id']
        assert (await client.delete('/api/v1/memories/events/ignored/' + identity, headers=headers)).status_code == 200
        final = await client.get('/api/v1/memories/events')
        assert final.status_code == 200 and final.json()['events'][0]['cover_asset_id'] == selected
        assert (await client.get(path)).status_code == 200
    api_env.scenario(scenario)


def test_simplified_adapter_api_discovery_members_and_save(api_env, monkeypatch):
    from photo_search.api import photo_events
    from photo_search.api.photo_events_simple_adapter import SimpleEventDiscovery

    monkeypatch.setattr(photo_events, 'EventDiscovery', SimpleEventDiscovery)
    test_event_discover_members_and_save_idempotently(api_env, monkeypatch)


def test_simplified_api_pause_and_confirmed_rebuild(api_env):
    seeded = seed_library(api_env, {f'pause-{i}.jpg': [] for i in range(25)})
    day = dt.date.today() - dt.timedelta(days=1)
    catalog = api_env.service.catalog
    with catalog.write() as db:
        db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
        db.execute('INSERT INTO effective_time_backfill VALUES(1,1,0,0,1) ON CONFLICT(singleton) DO UPDATE SET rules_version=1,complete=1')
        for index, item in enumerate(seeded.values()):
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE') ON CONFLICT(asset_id) DO UPDATE SET effective_time_sort=excluded.effective_time_sort,effective_time_source='CAPTURE'", (item['asset_id'], contract.civil_key(day.year, day.month, day.day, 12, (index % 3) * 10)))
            _seed_event_gps(db, item['asset_id'])
    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        assert (await client.post('/api/v1/memories/events/scan', headers=headers)).json()['complete']
        assert (await client.post('/api/v1/memories/events/full', headers=headers)).status_code == 409
        assert (await client.post('/api/v1/memories/events/full?confirmed=true')).status_code == 403
        assert (await client.post('/api/v1/memories/events/full?confirmed=true', headers=headers)).status_code == 200
        paused = await client.post('/api/v1/memories/events/pause?paused=true', headers=headers)
        assert paused.status_code == 200 and paused.json()['paused']
        state = (await client.get('/api/v1/memories/events')).json()
        assert state['paused'] and state['updating'] and state['events']
        assert not (await client.post('/api/v1/memories/events/scan', headers=headers)).json()['complete']
        assert (await client.post('/api/v1/memories/events/pause?paused=false', headers=headers)).status_code == 200
        for _ in range(20):
            state = (await client.post('/api/v1/memories/events/scan', headers=headers)).json()
            if state['complete']:
                break
        assert state['complete'] and not state['updating'] and state['events']
    api_env.scenario(scenario)
