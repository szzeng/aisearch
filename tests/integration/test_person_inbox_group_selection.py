"""Bounded selection preserves group identity and face-level limits."""
import asyncio
import threading
import pytest
from time import perf_counter

from p3_persons_page_fixtures import add_link, add_person, seed_library
from photo_search.face.contract import FACE_DETECTOR_ID, FACE_SPEC_REVISION
from photo_search.persons import albums


@pytest.mark.parametrize("count", [30, 100, 500, 501, 5000])
def test_selection_matches_browse_and_rejects_overflow(api_env, count):
    seed_library(api_env, {"seed.jpg": [(20, 20, 90, 90)]})
    catalog = api_env.service.catalog
    person = add_person(catalog, name="selection")
    with catalog.write() as db:
        db.executemany("INSERT INTO assets(sha256,byte_size,width,height,format,created_at) VALUES (?,1,100,100,'JPEG',1)", [(f'{i+100000:064x}',) for i in range(count)])
        assets = [row[0] for row in db.execute("SELECT asset_id FROM assets ORDER BY asset_id DESC LIMIT ?", (count,))]
        ids = [f'{i+100000:064x}' for i in range(count)]
        db.executemany("INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,quality_reason,artifact_id,face_revision,created_at,updated_at) VALUES (?,?,?,?,0,?,'[1,2,3,4]','[]',0.9,4000,200,'OK',NULL,'artifact',1,1,1)", [(face, asset, FACE_SPEC_REVISION, FACE_DETECTOR_ID, face) for face, asset in zip(ids, assets, strict=True)])
        db.executemany("INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,reason,revision,created_at,updated_at) VALUES (?,?,'AUTO','SUGGESTED',0.9,'BORDERLINE',1,1,1)", [(face, person) for face in ids])
        if count == 500:
            db.execute("INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,reason,revision,created_at,updated_at) VALUES (?,?,'MANUAL','SUGGESTED',0.8,'BORDERLINE',1,1,1)", (ids[0], person))

    async def scenario(client):
        await api_env.authenticate(client)
        path = f'/api/v1/faces/inbox/groups/candidate:{person}'
        started = perf_counter()
        response = await client.get(path + '/selection')
        selection_ms = (perf_counter() - started) * 1000
        assert response.status_code == 200
        result = response.json()
        assert result['overflow'] == (count > 500)
        if count > 500:
            assert result['faces'] == []
            ticks = [0]
            def progress():
                ticks[0] += 1
                return 0
            catalog.connection.set_progress_handler(progress, 1000)
            try:
                assert albums.inbox_group_selection(catalog, group_key=f'candidate:{person}')['overflow']
            finally:
                catalog.connection.set_progress_handler(None, 0)
            assert ticks[0] < 1000, f'bounded query executed over one million SQLite instructions: {ticks[0]}'
            if count == 501:
                with catalog.write() as db:
                    db.executemany('UPDATE faces SET asset_id=?, ordinal=? WHERE face_id=?',
                                   [(assets[0], index + 1, face) for index, face in enumerate(ids)])
                one_photo = (await client.get(path + '/selection')).json()
                assert not one_photo['overflow'] and one_photo['faces'] == []
            return
        old = []
        started = perf_counter()
        requests = 0
        cursor = None
        while True:
            page = (await client.get(path, params={'limit': 30, **({'cursor': cursor} if cursor else {})})).json()
            requests += 1
            old.extend({'face_id': face['face_id'], 'control_revision': face['control_revision']} for face in page['faces'])
            if not page['has_more']:
                break
            cursor = page['next_cursor']
        assert sorted(result['faces'], key=lambda face: face['face_id']) == sorted(old, key=lambda face: face['face_id'])
        assert len(old) == count
        print(f'selection count={count} pages={requests} old_ms={(perf_counter()-started)*1000:.2f} new_ms={selection_ms:.2f}')

    api_env.scenario(scenario)


def test_single_photo_overflow_qualification_uses_one_snapshot(api_env):
    from photo_search.api.catalog_reads import run_catalog_read
    from photo_search.api.routes import _inbox_snapshot

    seeded = seed_library(api_env, {'first.jpg': [(20, 20, 90, 90)], 'second.jpg': [(20, 20, 90, 90)]})
    catalog = api_env.service.catalog
    person = add_person(catalog, name='snapshot candidate')
    first = seeded['first.jpg']['faces'][0]
    second = seeded['second.jpg']['faces'][0]
    extra = [f'{n+500000:064x}' for n in range(500)]
    with catalog.write() as db:
        db.executemany(
            'INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,location_id,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,quality_reason,artifact_id,face_revision,created_at,updated_at) '
            'SELECT ?,asset_id,spec_revision,detector_id,?,input_revision,location_id,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,quality_reason,artifact_id,face_revision,created_at,updated_at FROM faces WHERE face_id=?',
            [(face, index+1, first) for index, face in enumerate(extra)],
        )
        db.executemany("INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,reason,revision,created_at,updated_at) VALUES (?,?,'AUTO','SUGGESTED',0.9,'BORDERLINE',1,1,1)", [(face, person) for face in [first, *extra, second]])
    ready, resume = threading.Event(), threading.Event()

    def query(read_catalog):
        class Intercept:
            def read_all(self, sql, parameters):
                result = read_catalog.read_all(sql, parameters)
                ready.set()
                assert resume.wait(10)
                return result

            def read_one(self, sql, parameters):
                return read_catalog.read_one(sql, parameters)

        return albums.inbox_group_selection(Intercept(), group_key=f'candidate:{person}')

    async def scenario():
        task = asyncio.create_task(run_catalog_read(catalog, _inbox_snapshot, query))
        try:
            assert await asyncio.to_thread(ready.wait, 10)
            with catalog.write() as db:
                db.execute('DELETE FROM face_person_links WHERE face_id=? AND person_id=?', (second, person))
        finally:
            resume.set()
        result = await task
        assert result['overflow'] and result['faces'] == []
        after = albums.inbox_group_selection(catalog, group_key=f'candidate:{person}')
        assert not after['overflow'] and after['faces'] == []

    asyncio.run(scenario())


@pytest.mark.parametrize('operation', ['confirm_candidate', 'assign_other', 'hide_restore', 'collection'])
def test_selection_members_work_with_existing_batch_operations(api_env, operation):
    seeded = seed_library(api_env, {f'{i}.jpg': [(20, 20, 90, 90)] for i in range(3)})
    catalog = api_env.service.catalog
    candidate = add_person(catalog, name='candidate')
    other = add_person(catalog, name='other')
    face_ids = [item['faces'][0] for item in seeded.values()]
    for face_id in face_ids:
        add_link(catalog, face_id, candidate, decision='SUGGESTED')

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        path = f'/api/v1/faces/inbox/groups/candidate:{candidate}/selection'
        selection = (await client.get(path)).json()
        assert not selection['overflow']
        assert {face['face_id'] for face in selection['faces']} == set(face_ids)
        if operation in ('confirm_candidate', 'assign_other'):
            target = candidate if operation == 'confirm_candidate' else other
            body = {'contract_version': 'p3-face-correction-contracts.v1', 'request_id': 'selection-batch',
                    'items': [{'face_id': face['face_id'], 'action': 'assign', 'target_person_id': target,
                               'expected_revision': face['control_revision']} for face in selection['faces']]}
            stale = {**body, 'request_id': 'selection-stale', 'items': [dict(item) for item in body['items']]}
            stale['items'][-1]['expected_revision'] += 1
            rejected = await client.post('/api/v1/face-assignments/batch', headers=headers, json=stale)
            assert rejected.status_code == 409
            assert catalog.read_one("SELECT COUNT(*) AS n FROM face_person_links WHERE decision='CONFIRMED'")['n'] == 0
            result = await client.post('/api/v1/face-assignments/batch', headers=headers, json=body)
            assert result.status_code == 200, result.text
            assert len(result.json()['items']) == 3
            replay = await client.post('/api/v1/face-assignments/batch', headers=headers, json=body)
            assert replay.status_code == 200 and replay.json()['replayed']
            for face_id in face_ids:
                row = catalog.read_one("SELECT person_id FROM face_person_links WHERE face_id=? AND decision='CONFIRMED'", (face_id,))
                assert row is not None and row['person_id'] == target
        elif operation == 'hide_restore':
            hidden = await client.post('/api/v1/faces/inbox/visibility', headers=headers,
                                       json={'face_ids': face_ids, 'hidden': True, 'ignore_state': 'TEMPORARY'})
            assert hidden.status_code == 200 and hidden.json()['changed'] == 3
            ignored = await client.get(f'/api/v1/faces/inbox/hidden/groups/candidate:{candidate}/selection',
                                       params={'ignore_state': 'TEMPORARY'})
            assert ignored.status_code == 200
            ignored_ids = [face['face_id'] for face in ignored.json()['faces']]
            assert set(ignored_ids) == set(face_ids)
            restored = await client.post('/api/v1/faces/inbox/visibility', headers=headers,
                                         json={'face_ids': ignored_ids, 'hidden': False})
            assert restored.status_code == 200 and restored.json()['changed'] == 3
        else:
            created = await client.post('/api/v1/persons/collections', headers=headers, json={'name': 'selection'})
            assert created.status_code == 200
            collection = created.json()['collection']
            path = f"/api/v1/persons/collections/{collection['collection_id']}/{collection['instance_token']}/faces"
            added = await client.post(path, headers=headers,
                                      json={'action': 'add', 'face_ids': face_ids, 'expected_revision': collection['revision']})
            assert added.status_code == 200, added.text
            assert added.json()['changed'] == 3
            page = await client.get(path)
            assert page.status_code == 200
            assert {face['face_id'] for face in page.json()['faces']} == set(face_ids)

    api_env.scenario(scenario)
