from integration.test_p3_person_api import ensure_source_root, seed_person
from photo_search.api.photo_events_enrichment import people


def test_people_summary_uses_distinct_assets_and_current_confirmed_members(api_env):
    ensure_source_root(api_env)
    catalog = api_env.service.catalog
    person_id, faces = seed_person(api_env, name='Alice', faces=2)
    ids = [
        int(catalog.read_one('SELECT asset_id FROM faces WHERE face_id=?', (face,))[0]) for face in faces]
    with catalog.write() as db:
        columns = [row['name'] for row in db.execute('PRAGMA table_info(faces)')]
        original = dict(db.execute('SELECT * FROM faces WHERE face_id=?', (faces[1],)).fetchone())
        original['face_id'] = 'f' * 64
        original['ordinal'] = 1
        db.execute('INSERT INTO faces (' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')',
                   [original[column] for column in columns])
        db.execute("INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,revision,created_at,updated_at) VALUES(?,?,'AUTO','CONFIRMED',0.9,1,1,1)", ('f' * 64, person_id))
    statements = []
    catalog.connection.set_trace_callback(statements.append)
    try:
        with catalog.read_snapshot():
            assert people(catalog.connection, {'preview': ids}) == ['Alice']
    finally:
        catalog.connection.set_trace_callback(None)
    query = next(sql for sql in statements if sql.lstrip().upper().startswith('WITH RECURSIVE'))
    plan = [row[-1] for row in catalog.connection.execute('EXPLAIN QUERY PLAN ' + query)]
    assert any('idx_faces_asset' in item for item in plan)
    assert not any(item.startswith('SCAN p') for item in plan)
    with catalog.write() as db:
        db.execute("UPDATE persons SET name='Alicia', name_key='alicia' WHERE person_id=?", (person_id,))
    with catalog.read_snapshot():
        assert people(catalog.connection, {'preview': ids}) == ['Alicia']
    with catalog.write() as db:
        db.execute('UPDATE persons SET avatar_face_id=? WHERE person_id=?', (faces[0], person_id))
    with catalog.read_snapshot():
        details = people(catalog.connection, {'preview': ids}, include_details=True)
    assert details == [{'person_id': person_id, 'name': 'Alicia',
                        'thumbnail_url': f'/api/v1/faces/{faces[0]}/thumbnail'}]
    with catalog.write() as db:
        db.execute('UPDATE persons SET avatar_face_id=? WHERE person_id=?', ('f' * 64, person_id))
        db.execute("UPDATE face_person_links SET decision='SUGGESTED',reason='uncertain' WHERE face_id=?", ('f' * 64,))
    with catalog.read_snapshot():
        fallback = people(catalog.connection, {'preview': ids}, include_details=True)
    assert fallback[0]['thumbnail_url'] in [f'/api/v1/faces/{face}/thumbnail' for face in faces]
    with catalog.write() as db:
        db.execute("UPDATE faces SET input_revision=? WHERE face_id=?", ('0' * 64, faces[0]))
    with catalog.read_snapshot():
        assert people(catalog.connection, {'preview': ids}) == ['Alicia']
    with catalog.write() as db:
        db.execute("UPDATE faces SET input_revision=(SELECT sha256 FROM assets WHERE assets.asset_id=faces.asset_id) WHERE face_id=?", (faces[0],))
        db.execute("INSERT INTO face_assignment_controls(face_id,mode,revision,updated_at) VALUES(?,'MANUAL_UNASSIGNED',1,1)", (faces[0],))
    with catalog.read_snapshot():
        assert people(catalog.connection, {'preview': ids}) == ['Alicia']
    with catalog.write() as db:
        db.execute("INSERT INTO face_assignment_controls(face_id,mode,revision,updated_at) VALUES(?,'MANUAL_UNASSIGNED',1,1)", (faces[1],))
    with catalog.read_snapshot():
        assert people(catalog.connection, {'preview': ids}) == []


def test_detail_people_are_requested_only_for_current_event(api_env, monkeypatch):
    import datetime as dt

    from photo_search.api import photo_events_enrichment
    from photo_search.places import event_locations
    from photo_search.taken_time import contract

    ensure_source_root(api_env)
    catalog = api_env.service.catalog
    person_id, face_ids = seed_person(api_env, name='Event Alice', faces=25)
    ids = [int(catalog.read_one('SELECT asset_id FROM faces WHERE face_id=?', (face,))[0]) for face in face_ids]
    day = dt.date.today() - dt.timedelta(days=1)
    with catalog.write() as db:
        db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
        db.execute('INSERT INTO effective_time_backfill VALUES(1,1,0,0,1) ON CONFLICT(singleton) DO UPDATE SET rules_version=1,complete=1')
        db.execute('UPDATE persons SET avatar_face_id=? WHERE person_id=?', (face_ids[1], person_id))
        for index, asset_id in enumerate(ids):
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')", (asset_id, contract.civil_key(day.year, day.month, day.day, 12, (index % 3) * 10)))
            digest = db.execute('SELECT sha256 FROM assets WHERE asset_id=?', (asset_id,)).fetchone()[0]
            db.execute("INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(?,?,?,1,'VALID','EXIF_GPS','test',?,'{}',30,120,'WGS84',1,1)", (asset_id, f'people-geo-{asset_id}', digest, digest))
    calls = []
    original = photo_events_enrichment.people
    def track(connection, event, **kwargs):
        calls.append(tuple(event['preview']))
        return original(connection, event, **kwargs)
    monkeypatch.setattr(photo_events_enrichment, 'people', track)
    extra = []
    original_covers = photo_events_enrichment.covers
    original_locations = event_locations.summaries
    def track_covers(connection, events):
        extra.append('covers')
        return original_covers(connection, events)
    def track_locations(catalog, root, events):
        extra.append('locations')
        return original_locations(catalog, root, events)
    monkeypatch.setattr(photo_events_enrichment, 'covers', track_covers)
    monkeypatch.setattr(event_locations, 'summaries', track_locations)
    async def scenario(client):
        csrf = await api_env.authenticate(client)
        scanned = await client.post('/api/v1/memories/events/scan', headers=api_env.post_headers(csrf))
        assert scanned.status_code == 200, scanned.text
        event = scanned.json()['events'][0]
        assert calls == []
        extra.clear()
        verified = await client.get('/api/v1/memories/events', params={'verify': 'true'})
        assert verified.status_code == 200 and extra == [] and calls == []
        page = await client.get(f"/api/v1/memories/events/{event['event_id']}/assets", params={'include_people': 'true'})
        assert page.status_code == 200, page.text
        assert page.json()['event']['people_summary'] == ['Event Alice']
        assert page.json()['event']['people_details'] == [{'person_id': person_id, 'name': 'Event Alice',
            'thumbnail_url': f'/api/v1/faces/{face_ids[1]}/thumbnail'}]
        assert len(calls) == 1 and set(calls[0]) == set(ids)
        assert extra == ['locations']
        again = await client.get(f"/api/v1/memories/events/{event['event_id']}/assets")
        assert again.status_code == 200 and 'people_summary' not in again.json()['event']
        assert len(calls) == 1
    api_env.scenario(scenario)


def test_people_ranking_suggestions_merge_hidden_and_workspace_isolation(api_env):
    from photo_search.catalog.db import Catalog

    ensure_source_root(api_env)
    catalog = api_env.service.catalog
    alice, alice_faces = seed_person(api_env, name='Alice', faces=2)
    bob, bob_faces = seed_person(api_env, name='Bob', faces=2)
    carol, carol_faces = seed_person(api_env, name='Carol', faces=1)
    faces = alice_faces + bob_faces + carol_faces
    ids = [int(catalog.read_one('SELECT asset_id FROM faces WHERE face_id=?', (face,))[0]) for face in faces]
    with catalog.write() as db:
        db.execute("INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,reason,revision,created_at,updated_at) VALUES(?,?,'AUTO','SUGGESTED',.5,'uncertain',1,1,1)", (alice_faces[0], carol))
    with catalog.read_snapshot():
        assert people(catalog.connection, {'preview': ids}) == ['Alice', 'Bob', 'Carol']
    with catalog.write() as db:
        db.execute('UPDATE persons SET merged_into=? WHERE person_id=?', (bob, alice))
    with catalog.read_snapshot():
        assert people(catalog.connection, {'preview': ids}) == ['Bob', 'Carol']
    with catalog.write() as db:
        db.execute("INSERT INTO person_hidden(person_id,ignore_state) VALUES(?,'EXCLUDED')", (bob,))
    with catalog.read_snapshot():
        assert people(catalog.connection, {'preview': ids}) == ['Carol']
    with catalog.write() as db:
        db.execute("INSERT INTO person_hidden(person_id,ignore_state) VALUES(?,'TEMPORARY')", (carol,))
    with catalog.read_snapshot():
        assert people(catalog.connection, {'preview': ids}) == ['Carol']
    other = Catalog.open(data_root=api_env.tmp_path / 'other-event-workspace')
    try:
        with other.read_snapshot():
            assert people(other.connection, {'preview': ids}) == []
    finally:
        other.close()


def test_event_people_page_finds_single_occurrences_beyond_first_100(api_env):
    import datetime as dt

    from photo_search.taken_time import contract

    ensure_source_root(api_env)
    catalog = api_env.service.catalog
    alice, alice_faces = seed_person(api_env, name='Alice Many', faces=105)
    bob, bob_faces = seed_person(api_env, name='Bob Once', faces=1)
    ids = [int(catalog.read_one('SELECT asset_id FROM faces WHERE face_id=?', (face,))[0])
           for face in alice_faces + bob_faces]
    day = dt.date.today() - dt.timedelta(days=1)
    with catalog.write() as db:
        db.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)))
        db.execute('INSERT INTO effective_time_backfill VALUES(1,1,0,0,1) ON CONFLICT(singleton) DO UPDATE SET rules_version=1,complete=1')
        for index, asset_id in enumerate(ids):
            minute = (10, 20, 30, 40, 50)[index % 5] if index < 105 else 0
            db.execute("INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE')",
                       (asset_id, contract.civil_key(day.year, day.month, day.day, 12, minute)))
    async def scenario(client):
        csrf = await api_env.authenticate(client)
        scanned = await client.post('/api/v1/memories/events/scan', headers=api_env.post_headers(csrf))
        event_id = scanned.json()['events'][0]['event_id']
        first = await client.get(f'/api/v1/memories/events/{event_id}/assets', params={'include_people': 'true'})
        assert first.status_code == 200, first.text
        assert {p['person_id'] for p in first.json()['event']['people_details']} == {alice}
        cursor = first.json()['next_cursor']
        assert cursor
        second = await client.get(f'/api/v1/memories/events/{event_id}/people', params={'cursor': cursor})
        assert second.status_code == 200, second.text
        assert {p['person_id'] for p in second.json()['people']} == {alice, bob}
        assert second.json()['next_cursor'] is None
    api_env.scenario(scenario)


def test_people_includes_more_than_three_and_respects_explicit_exclusion(api_env):
    ensure_source_root(api_env)
    catalog = api_env.service.catalog
    entries = [seed_person(api_env, name=f'Person {i}', faces=1) for i in range(5)]
    ids = [int(catalog.read_one('SELECT asset_id FROM faces WHERE face_id=?', (faces[0],))[0])
           for _, faces in entries]
    with catalog.write() as db:
        db.execute("INSERT INTO person_hidden(person_id,ignore_state) VALUES(?,'EXCLUDED')", (entries[0][0],))
        db.execute("INSERT INTO person_hidden(person_id,ignore_state) VALUES(?,'TEMPORARY')", (entries[1][0],))
    with catalog.read_snapshot():
        details = people(catalog.connection, {'preview': ids}, include_details=True)
    assert {p['person_id'] for p in details} == {entry[0] for entry in entries[1:]}
