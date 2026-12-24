from __future__ import annotations

import base64
import datetime as dt
import json

from httpx import AsyncClient
from p3_persons_page_fixtures import seed_library

from photo_search.taken_time import contract


def test_event_discover_members_and_save_idempotently(api_env, monkeypatch):
    from photo_search.places import event_locations

    calls = []
    original_summaries = event_locations.summaries

    def track(catalog, root, events):
        calls.append([event['event_id'] for event in events])
        return original_summaries(catalog, root, events)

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
