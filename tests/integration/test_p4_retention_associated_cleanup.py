import pytest

from integration.test_p4_library_retention import _seed_asset, _seed_retention_eligible


def test_missing_asset_cleanup_preserves_other_collection_members_and_replay(api_env):
    from integration.test_p4_library_retention import _run_retention_to_terminal
    from photo_search.library_retention import (
        create_library_retention_run,
        set_library_retention_automatic,
    )
    from photo_search.photo_collections import edit_members

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'associated-cleanup'
    source.mkdir()
    source_id = int(api_env.register_source('associated-cleanup', source)['source_id'])
    _seed_retention_eligible(catalog, 7101, source_id, now_ms=int(catalog.now_ms()))
    _seed_asset(catalog, 7102, locations=((source_id, 'PRESENT'),))
    with catalog.write() as connection:
        connection.executemany('INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(?,1)', [(7101,), (7102,)])
        connection.execute("INSERT INTO photo_collections(collection_id,instance_token,name,name_key,revision,member_count,create_request_id,create_request_hash,next_position,created_at_ms,updated_at_ms) VALUES(1,'token','album','album',1,2,'request','hash',3,1,1)")
        connection.executemany('INSERT INTO photo_collection_members(collection_id,asset_id,position,added_at_ms) VALUES(1,?,?,1)', [(7101,1),(7102,2)])
        connection.execute("INSERT INTO photo_collection_search_appends(request_id,collection_id,instance_token,auth_session_hash,request_payload_hash,result_json,created_at_ms) VALUES('replay',1,'token','auth','hash',?,1)", ('{"changed":2,"changed_asset_ids":[7101,7102]}',))
    set_library_retention_automatic(catalog, enabled=True)
    run = create_library_retention_run(catalog, mode='AUTOMATIC')
    assert api_env.context.retention_cleanup_runner().start(run['run_id'])
    result = _run_retention_to_terminal(api_env, run['run_id'])
    assert result['completed_assets'] == 1
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=7101') is None
    assert catalog.read_one('SELECT 1 FROM asset_favorites WHERE asset_id=7102')
    assert catalog.read_one('SELECT 1 FROM photo_collection_members WHERE asset_id=7102')
    assert catalog.read_one('SELECT member_count FROM photo_collections WHERE collection_id=1')[0] == 1
    replay = edit_members(catalog, 1, [7101, 7102], action='add', instance_token='token',
                          expected_revision=1, idempotency=('replay', 'auth', 'hash'))
    assert replay['reused'] and replay['changed_asset_ids'] == [7101, 7102]
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=7101') is None
    assert catalog.read_one('SELECT COUNT(*) FROM photo_collection_members WHERE collection_id=1')[0] == 1
    with catalog.read_snapshot() as connection:
        assert not connection.execute('PRAGMA foreign_key_check').fetchall()


def test_manual_association_cleanup_preserves_other_asset_and_replay(api_env):
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )
    from photo_search.photo_collections import edit_members

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'manual-associated'
    source.mkdir()
    source_id = int(api_env.register_source('manual-associated', source)['source_id'])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 7201, source_id, now_ms=now)
    _seed_asset(catalog, 7202, locations=((source_id, 'PRESENT'),))
    with catalog.write() as connection:
        connection.executemany('INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(?,1)', [(7201,), (7202,)])
        connection.execute("INSERT INTO photo_collections(collection_id,instance_token,name,name_key,revision,member_count,create_request_id,create_request_hash,next_position,created_at_ms,updated_at_ms) VALUES(1,'token','album','album',1,2,'request','hash',3,1,1)")
        connection.executemany('INSERT INTO photo_collection_members(collection_id,asset_id,position,added_at_ms) VALUES(1,?,?,1)', [(7201,1),(7202,2)])
        connection.execute("INSERT INTO photo_collection_search_appends(request_id,collection_id,instance_token,auth_session_hash,request_payload_hash,result_json,created_at_ms) VALUES('replay',1,'token','auth','hash',?,1)", ('{"changed":2,"changed_asset_ids":[7201,7202]}',))
    begin_asset_retention_cleanup(catalog, asset_id=7201, now_ms=now, manual_early=True)
    assert finalize_asset_retention_cleanup(catalog, asset_id=7201, now_ms=now+1)['state'] == 'COMPLETE'
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=7201') is None
    assert catalog.read_one('SELECT 1 FROM asset_favorites WHERE asset_id=7202')
    assert catalog.read_one('SELECT member_count FROM photo_collections WHERE collection_id=1')[0] == 1
    assert catalog.read_one('SELECT revision FROM photo_collections WHERE collection_id=1')[0] == 2
    assert int(catalog.read_one("SELECT value FROM metadata WHERE key='favorites_revision'")[0]) == 1
    assert int(catalog.read_one("SELECT value FROM metadata WHERE key='photo_collections_revision'")[0]) == 1
    replay = edit_members(catalog, 1, [7201,7202], action='add', instance_token='token', expected_revision=1, idempotency=('replay','auth','hash'))
    assert replay['reused'] and replay['changed_asset_ids'] == [7201,7202]
    assert catalog.read_one('SELECT COUNT(*) FROM photo_collection_members WHERE collection_id=1')[0] == 1
    with catalog.read_snapshot() as connection:
        assert not connection.execute('PRAGMA foreign_key_check').fetchall()


def test_manual_association_cleanup_rolls_back_favorite_when_collection_update_fails(api_env):
    import sqlite3

    import pytest

    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )

    catalog = api_env.service.catalog
    _seed_asset(catalog, 7301)
    with catalog.write() as connection:
        connection.execute('INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(7301,1)')
        connection.execute("INSERT INTO photo_collections(collection_id,instance_token,name,name_key,revision,member_count,create_request_id,create_request_hash,next_position,created_at_ms,updated_at_ms) VALUES(1,'token','album','album',1,1,'request','hash',2,1,1)")
        connection.execute('INSERT INTO photo_collection_members(collection_id,asset_id,position,added_at_ms) VALUES(1,7301,1,1)')
    begin_asset_retention_cleanup(catalog, asset_id=7301, now_ms=10, zero_location=True)
    with catalog.write() as connection:
        connection.execute("CREATE TEMP TRIGGER fail_collection_update BEFORE UPDATE ON main.photo_collections BEGIN SELECT RAISE(ABORT,'injected'); END")
    with pytest.raises(sqlite3.IntegrityError, match='injected'):
        finalize_asset_retention_cleanup(catalog, asset_id=7301, now_ms=11, zero_location=True)
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=7301')
    assert catalog.read_one('SELECT 1 FROM asset_favorites WHERE asset_id=7301')
    assert catalog.read_one('SELECT 1 FROM photo_collection_members WHERE asset_id=7301')
    assert catalog.read_one('SELECT member_count FROM photo_collections WHERE collection_id=1')[0] == 1
    with catalog.write() as connection:
        connection.execute('DROP TRIGGER temp.fail_collection_update')
    assert finalize_asset_retention_cleanup(catalog, asset_id=7301, now_ms=12, zero_location=True)['state'] == 'COMPLETE'


def test_manual_association_cleanup_refuses_offline_source(api_env):
    import pytest

    from photo_search.catalog.errors import CatalogError
    from photo_search.library_retention import begin_asset_retention_cleanup

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'offline-associated'
    source.mkdir()
    source_id = int(api_env.register_source('offline-associated', source)['source_id'])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 7401, source_id, now_ms=now)
    with catalog.write() as connection:
        connection.execute('INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(7401,1)')
        connection.execute("UPDATE source_roots SET status='OFFLINE' WHERE source_id=?", (source_id,))
    with pytest.raises(CatalogError):
        begin_asset_retention_cleanup(catalog, asset_id=7401, now_ms=now, manual_early=True)
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=7401')
    assert catalog.read_one('SELECT 1 FROM asset_favorites WHERE asset_id=7401')
    assert catalog.read_one('SELECT 1 FROM asset_retention_barriers WHERE asset_id=7401') is None


def test_automatic_associated_cleanup_requires_expiry_and_preserves_restored_copy(api_env):
    import pytest

    from photo_search.catalog.errors import CatalogError
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )
    from photo_search.retention import OBSERVATION_MS

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'automatic-associated'
    source.mkdir()
    source_id = int(api_env.register_source('automatic-associated', source)['source_id'])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 7501, source_id, now_ms=now)
    with catalog.write() as connection:
        connection.execute('INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(7501,1)')
        connection.execute("UPDATE asset_retention_state SET state='OBSERVING',first_missing_at_ms=? WHERE asset_id=7501", (now - OBSERVATION_MS + 1000,))
    with pytest.raises(CatalogError):
        begin_asset_retention_cleanup(catalog, asset_id=7501, now_ms=now, manual_early=False)
    assert catalog.read_one('SELECT 1 FROM asset_favorites WHERE asset_id=7501')
    with catalog.write() as connection:
        connection.execute("UPDATE asset_retention_state SET state='ELIGIBLE',first_missing_at_ms=? WHERE asset_id=7501", (now - OBSERVATION_MS - 1000,))
    begin_asset_retention_cleanup(catalog, asset_id=7501, now_ms=now+1, manual_early=False)
    with catalog.write() as connection:
        connection.execute("UPDATE file_locations SET availability='PRESENT' WHERE asset_id=7501")
    result = finalize_asset_retention_cleanup(catalog, asset_id=7501, now_ms=now+2, require_expired=True)
    assert result['state'] == 'CANCELLED_RESTORED'
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=7501')
    assert catalog.read_one('SELECT 1 FROM asset_favorites WHERE asset_id=7501')


def test_automatic_associated_cleanup_rolls_back_and_retries(api_env):
    import sqlite3

    import pytest

    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'automatic-failure'
    source.mkdir()
    source_id = int(api_env.register_source('automatic-failure', source)['source_id'])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 7601, source_id, now_ms=now)
    with catalog.write() as connection:
        connection.execute('INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(7601,1)')
        connection.execute("CREATE TEMP TRIGGER fail_favorite_cleanup BEFORE DELETE ON main.asset_favorites BEGIN SELECT RAISE(ABORT,'injected'); END")
    begin_asset_retention_cleanup(catalog, asset_id=7601, now_ms=now+1, manual_early=False)
    with pytest.raises(sqlite3.IntegrityError, match='injected'):
        finalize_asset_retention_cleanup(catalog, asset_id=7601, now_ms=now+2, require_expired=True)
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=7601')
    assert catalog.read_one('SELECT 1 FROM asset_favorites WHERE asset_id=7601')
    assert catalog.read_one("SELECT state FROM asset_retention_barriers WHERE asset_id=7601")[0] == 'ACTIVE'
    with catalog.write() as connection:
        connection.execute('DROP TRIGGER temp.fail_favorite_cleanup')
    assert finalize_asset_retention_cleanup(catalog, asset_id=7601, now_ms=now+3, require_expired=True)['state'] == 'COMPLETE'
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=7601') is None


@pytest.mark.parametrize("manual_early", [True, False])
def test_place_cleanup_preserves_other_asset_and_original_batch_replay(api_env, manual_early):
    from p2_search_fixtures import install_source_places

    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )
    from photo_search.places.assignments import apply_request

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'place-associated'
    source.mkdir()
    source_id = int(api_env.register_source('place-associated', source)['source_id'])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 7701, source_id, now_ms=now)
    _seed_asset(catalog, 7702, locations=((source_id, 'PRESENT'),))
    place_id = install_source_places(catalog)['hangzhou']
    items = [dict(asset_id=asset_id, action='ASSIGN', target_place_id=place_id, expected_revision=0)
             for asset_id in (7701, 7702)]
    with catalog.write() as connection:
        initial = apply_request(connection, items=items, request_id='place-batch-replay', now_ms=now, batch=True)
    begin_asset_retention_cleanup(catalog, asset_id=7701, now_ms=now+1, manual_early=manual_early)
    assert finalize_asset_retention_cleanup(catalog, asset_id=7701, now_ms=now+2, require_expired=not manual_early)['state'] == 'COMPLETE'
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=7701') is None
    assert catalog.read_one('SELECT place_id FROM asset_place_assignments WHERE asset_id=7702')[0] == place_id
    with catalog.write() as connection:
        replay = apply_request(connection, items=items, request_id='place-batch-replay', now_ms=now+3, batch=True)
    assert replay['replayed'] is True
    assert replay['items'] == initial['items']
    assert catalog.read_one('SELECT place_id FROM asset_place_assignments WHERE asset_id=7702')[0] == place_id
    with catalog.read_snapshot() as connection:
        assert not connection.execute('PRAGMA foreign_key_check').fetchall()


def test_place_receipt_and_items_rollback_together(api_env):
    import sqlite3

    from p2_search_fixtures import install_source_places

    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )
    from photo_search.places.assignments import apply_request

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'place-rollback'
    source.mkdir()
    source_id = int(api_env.register_source('place-rollback', source)['source_id'])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 7801, source_id, now_ms=now)
    place_id = install_source_places(catalog)['hangzhou']
    items = [dict(asset_id=7801, action='ASSIGN', target_place_id=place_id, expected_revision=0)]
    with catalog.write() as connection:
        original = apply_request(connection, items=items, request_id='place-rollback', now_ms=now, batch=True)
        connection.execute("CREATE TEMP TRIGGER fail_place_item BEFORE DELETE ON main.place_operation_items BEGIN SELECT RAISE(ABORT,'injected'); END")
    begin_asset_retention_cleanup(catalog, asset_id=7801, now_ms=now+1, manual_early=True)
    with pytest.raises(sqlite3.IntegrityError, match='injected'):
        finalize_asset_retention_cleanup(catalog, asset_id=7801, now_ms=now+2)
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=7801')
    assert catalog.read_one('SELECT 1 FROM asset_place_assignments WHERE asset_id=7801')
    assert catalog.read_one('SELECT 1 FROM place_operation_items WHERE asset_id=7801')
    assert catalog.read_one('SELECT 1 FROM place_retention_receipts WHERE operation_id=?', (original['operation_id'],)) is None
    assert catalog.read_one('SELECT 1 FROM retention_place_cleanup_guard WHERE asset_id=7801') is None
    with catalog.write() as connection:
        connection.execute('DROP TRIGGER temp.fail_place_item')
    assert finalize_asset_retention_cleanup(catalog, asset_id=7801, now_ms=now+3)['state'] == 'COMPLETE'
    with catalog.write() as connection:
        assert apply_request(connection, items=items, request_id='place-rollback', now_ms=now+4, batch=True)['items'] == original['items']


@pytest.mark.parametrize("manual_early", [True, False])
def test_person_cleanup_preserves_shared_person_and_replay(api_env, manual_early):
    import hashlib

    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )
    from photo_search.persons.collections import create_collection
    from photo_search.persons.service import PersonService

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'person-associated'
    source.mkdir()
    source_id = int(api_env.register_source('person-associated', source)['source_id'])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 7901, source_id, now_ms=now)
    _seed_asset(catalog, 7902, locations=((source_id, 'PRESENT'),))
    faces = [hashlib.sha256(f'person-associated-{asset_id}'.encode()).hexdigest() for asset_id in (7901, 7902)]
    collection_id = create_collection(catalog, 'shared')['collection']['collection_id']
    with catalog.write() as connection:
        for asset_id, face in zip((7901, 7902), faces):
            connection.execute("INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,location_id,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,artifact_id,face_revision,created_at,updated_at) VALUES(?,?,'face-v1','detector',0,?,NULL,'[0,0,10,10]','[]',0.9,100,10,'OK','derived',1,1,1)", (face, asset_id, f'{asset_id:064x}'))
        person_id = int(connection.execute("INSERT INTO persons(avatar_face_id,revision,created_at,updated_at) VALUES(?,1,1,1)", (faces[0],)).lastrowid)
        for face in faces:
            connection.execute("INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,revision,created_at,updated_at) VALUES(?,?,'MANUAL','CONFIRMED',1,1,1,1)", (face, person_id))
        for asset_id, face in zip((7901, 7902), faces):
            connection.execute("INSERT INTO person_collection_face_members(collection_id,source_face_id,asset_id,input_revision,created_at) VALUES(?,?,?,?,1)", (collection_id, face, asset_id, f'{asset_id:064x}'))
    service = PersonService(catalog)
    original = service.rename(person_id=person_id, name='Family', request_id='person-associated', expected_revision=1)
    from photo_search.persons.face_correction import CONTRACT_VERSION
    items = [dict(face_id=face, action='assign', target_person_id=person_id, expected_revision=0) for face in faces]
    batch = service.edit_face_assignments(items=items, contract_version=CONTRACT_VERSION, request_id='person-batch-associated')
    begin_asset_retention_cleanup(catalog, asset_id=7901, now_ms=now+1, manual_early=manual_early)
    import sqlite3
    with catalog.write() as connection:
        connection.execute("CREATE TEMP TRIGGER fail_person_face BEFORE DELETE ON main.faces BEGIN SELECT RAISE(ABORT,'injected'); END")
    with pytest.raises(sqlite3.IntegrityError, match='injected'):
        finalize_asset_retention_cleanup(catalog, asset_id=7901, now_ms=now+2, require_expired=not manual_early)
    assert catalog.read_one('SELECT avatar_face_id FROM persons WHERE person_id=?', (person_id,))[0] == faces[0]
    assert catalog.read_one('SELECT 1 FROM person_collection_face_members WHERE source_face_id=?', (faces[0],))
    assert catalog.read_one('SELECT 1 FROM face_person_links WHERE face_id=?', (faces[0],))
    with catalog.write() as connection:
        connection.execute('DROP TRIGGER temp.fail_person_face')
    assert finalize_asset_retention_cleanup(catalog, asset_id=7901, now_ms=now+2, require_expired=not manual_early)['state'] == 'COMPLETE'
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=7901') is None
    assert catalog.read_one('SELECT 1 FROM face_person_links WHERE face_id=? AND person_id=?', (faces[1],person_id))
    assert catalog.read_one('SELECT 1 FROM person_collection_face_members WHERE source_face_id=?', (faces[1],))
    assert catalog.read_one('SELECT 1 FROM person_collection_face_members WHERE source_face_id=?', (faces[0],)) is None
    person = catalog.read_one('SELECT name,avatar_face_id,revision FROM persons WHERE person_id=?', (person_id,))
    assert person[0] == 'Family' and person[1] is None and person[2] == 3
    replay = service.rename(person_id=person_id, name='Family', request_id='person-associated', expected_revision=1)
    assert replay['replayed'] and replay['items'] == original['items']
    batch_replay = service.edit_face_assignments(items=items, contract_version=CONTRACT_VERSION, request_id='person-batch-associated')
    assert batch_replay['replayed'] and batch_replay['items'] == batch['items']
    with catalog.read_snapshot() as connection:
        assert not connection.execute('PRAGMA foreign_key_check').fetchall()


def test_automatic_requires_fresh_confirmation_and_pauses_existing_run(api_env):
    from photo_search.library_retention import create_library_retention_run

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'automatic-consent'
    source.mkdir()
    source_id = int(api_env.register_source('automatic-consent', source)['source_id'])
    _seed_retention_eligible(catalog, 8001, source_id, now_ms=int(catalog.now_ms()))
    run = create_library_retention_run(catalog, mode='AUTOMATIC')
    api_env.context.retention_cleanup_runner()._run_one(run['run_id'])
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=8001')
    assert catalog.read_one('SELECT state FROM library_retention_runs WHERE run_id=?', (run['run_id'],))[0] == 'QUEUED'

    async def scenario(client):
        await api_env.authenticate(client)
        return await client.post('/api/v1/storage/library-retention/automatic', json={'enabled': True}, headers=api_env.post_headers(api_env.csrf_token))

    response = api_env.scenario(scenario)
    assert response.status_code == 400
    assert catalog.read_one('SELECT automatic_enabled FROM library_retention_settings')[0] == 0
    from photo_search.library_retention import set_library_retention_automatic
    set_library_retention_automatic(catalog, enabled=True)
    api_env.context.retention_cleanup_runner()._run_one(run['run_id'])
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=8001') is None
    assert catalog.read_one('SELECT state FROM library_retention_runs WHERE run_id=?', (run['run_id'],))[0] == 'COMPLETE'


@pytest.mark.parametrize("manual_early", [True, False])
def test_smart_exclusion_and_asset_notes_are_removed_only_for_target(api_env, manual_early):
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )
    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'smart-associated'
    source.mkdir()
    source_id = int(api_env.register_source('smart-associated', source)['source_id'])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 8101, source_id, now_ms=now)
    _seed_asset(catalog, 8102, locations=((source_id, 'PRESENT'),))
    with catalog.write() as connection:
        connection.execute("INSERT INTO photo_smart_collections(smart_id,instance_token,name,name_key,rule_version,rule_json,rule_hash,execution_kind,create_request_id,create_request_hash,create_auth_hash,create_source_hash,created_at_ms,updated_at_ms) VALUES(1,'token','smart','smart',1,'{}','hash','FILTER','request','hash','auth','source',1,1)")
        connection.executemany("INSERT INTO photo_smart_exclusions(smart_id,asset_id,created_at_ms) VALUES(1,?,1)", [(8101,), (8102,)])
        connection.execute("CREATE TABLE user_annotations(asset_id INTEGER PRIMARY KEY REFERENCES assets(asset_id), note TEXT)")
        connection.executemany("INSERT INTO user_annotations VALUES(?,?)", [(8101,'gone'), (8102,'keep')])
        tag = connection.execute("SELECT tag_id FROM tags WHERE system_key='T027'").fetchone()[0]
        connection.execute("INSERT INTO tag_rule_packages(package_id,rule_version) VALUES('pkg','1')")
        connection.execute("INSERT INTO tag_batches VALUES('batch','pkg','STAGING','1','space','gen','processor')")
        connection.execute("INSERT INTO tag_rules(tag_id,package_id,definition_version) VALUES(?,'pkg',1)", (tag,))
        connection.execute(
            "INSERT INTO asset_tags(asset_id,tag_id,source,decision,batch_id,score) "
            "VALUES(8101,?,'MACHINE','INCLUDE','batch',0.7)", (tag,),
        )
        connection.execute(
            "INSERT INTO asset_tags(asset_id,tag_id,source,decision) VALUES(8102,?,'USER','INCLUDE')", (tag,)
        )
    begin_asset_retention_cleanup(catalog, asset_id=8101, now_ms=now+1, manual_early=manual_early)
    assert finalize_asset_retention_cleanup(catalog, asset_id=8101, now_ms=now+2, require_expired=not manual_early)['state'] == 'COMPLETE'
    assert catalog.read_one("SELECT 1 FROM photo_smart_exclusions WHERE asset_id=8101") is None
    assert catalog.read_one("SELECT 1 FROM photo_smart_exclusions WHERE asset_id=8102")
    assert catalog.read_one("SELECT revision,exclusions_revision FROM photo_smart_collections WHERE smart_id=1")[:] == (2,1)
    assert catalog.read_one("SELECT note FROM user_annotations WHERE asset_id=8102")[0] == 'keep'
    assert catalog.read_one("SELECT tag_id,source FROM asset_tags WHERE asset_id=8102")[:] == (tag, 'USER')
    assert catalog.read_one("SELECT 1 FROM user_annotations WHERE asset_id=8101") is None
    assert catalog.read_one("SELECT 1 FROM asset_tags WHERE asset_id=8101") is None


def test_live_photo_cleanup_keeps_other_asset_and_its_pair(api_env):
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        finalize_asset_retention_cleanup,
    )
    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'live-associated'
    source.mkdir()
    original = source / 'untouched-original.jpg'
    original.write_bytes(b'synthetic original')
    motion = source / 'untouched-motion.mov'
    motion.write_bytes(b'synthetic motion')
    source_id = int(api_env.register_source('live-associated', source)['source_id'])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 8201, source_id, now_ms=now)
    _seed_asset(catalog, 8202, locations=((source_id, 'PRESENT'),))
    with catalog.write() as connection:
        for asset_id in (8201, 8202):
            location_id = int(connection.execute('SELECT location_id FROM file_locations WHERE asset_id=?', (asset_id,)).fetchone()[0])
            connection.execute("INSERT INTO asset_live_photo_pairs(still_location_id,still_asset_id,still_revision,still_size,still_mtime_ns,parser_version,status,pair_format,motion_source_id,motion_relative_path,motion_revision,motion_size,motion_mtime_ns,motion_offset,motion_length,motion_mime,content_identifier) VALUES(?,?,?,1,1,1,'READY','APPLE',?,'untouched-motion.mov',?,16,1,0,16,'video/quicktime','same-motion')", (location_id, asset_id, f'{asset_id:064x}', source_id, 'f' * 64))
    begin_asset_retention_cleanup(catalog, asset_id=8201, now_ms=now+1, manual_early=True)
    assert finalize_asset_retention_cleanup(catalog, asset_id=8201, now_ms=now+2)['state'] == 'COMPLETE'
    assert catalog.read_one('SELECT 1 FROM asset_live_photo_pairs WHERE still_asset_id=8201') is None
    assert catalog.read_one('SELECT 1 FROM asset_live_photo_pairs WHERE still_asset_id=8202')
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=8202')
    assert original.read_bytes() == b'synthetic original'
    assert motion.read_bytes() == b'synthetic motion'
    with catalog.read_snapshot() as connection:
        assert connection.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert not connection.execute('PRAGMA foreign_key_check').fetchall()


def test_unknown_cascade_from_person_collection_anchor_blocks_cleanup(api_env):
    from photo_search.catalog.errors import CatalogError
    from photo_search.library_retention import begin_asset_retention_cleanup
    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'unknown-anchor'
    source.mkdir()
    source_id = int(api_env.register_source('unknown-anchor', source)['source_id'])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 8301, source_id, now_ms=now)
    with catalog.write() as connection:
        connection.execute('CREATE TABLE unknown_face_anchor (collection_id INTEGER, source_face_id TEXT, FOREIGN KEY(collection_id,source_face_id) REFERENCES person_collection_face_members(collection_id,source_face_id) ON DELETE CASCADE)')
    with pytest.raises(CatalogError, match='not currently safe'):
        begin_asset_retention_cleanup(catalog, asset_id=8301, now_ms=now+1, manual_early=True)
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=8301')
    assert catalog.read_one('SELECT 1 FROM asset_retention_barriers WHERE asset_id=8301') is None


def test_upgraded_manual_run_keeps_its_old_protection_policy(api_env):
    from integration.test_p4_library_retention import _run_retention_to_terminal
    from photo_search.library_retention import create_library_retention_run

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'legacy-manual'
    source.mkdir()
    source_id = int(api_env.register_source('legacy-manual', source)['source_id'])
    now = int(catalog.now_ms())
    for asset_id in (8401, 8402):
        _seed_retention_eligible(catalog, asset_id, source_id, now_ms=now)
    with catalog.write() as connection:
        connection.execute('INSERT INTO asset_favorites(asset_id,added_at_ms) VALUES(8401,1)')
    run = create_library_retention_run(catalog, mode='MANUAL', authorization_key='UNIFIED')
    with catalog.write() as connection:
        connection.execute("UPDATE library_retention_runs SET authorization_key='PRE51:UNIFIED' WHERE run_id=?", (run['run_id'],))
    assert api_env.context.retention_cleanup_runner().start(run['run_id'])
    result = _run_retention_to_terminal(api_env, run['run_id'])
    assert result['completed_assets'] == 1 and result['skipped_assets'] == 1
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=8401')
    assert catalog.read_one('SELECT 1 FROM asset_favorites WHERE asset_id=8401')
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=8402') is None
    new_run = create_library_retention_run(catalog, mode='MANUAL', authorization_key='UNIFIED')
    assert api_env.context.retention_cleanup_runner().start(new_run['run_id'])
    _run_retention_to_terminal(api_env, new_run['run_id'])
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=8401') is None


def test_cross_asset_face_archive_blocks_instead_of_touching_other_photo(api_env):
    import hashlib

    from photo_search.catalog.errors import CatalogError
    from photo_search.library_retention import begin_asset_retention_cleanup
    from photo_search.persons.collections import create_collection

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'cross-face-archive'
    source.mkdir()
    source_id = int(api_env.register_source('cross-face-archive', source)['source_id'])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 8501, source_id, now_ms=now)
    _seed_asset(catalog, 8502, locations=((source_id, 'PRESENT'),))
    face_id = hashlib.sha256(b'other-photo').hexdigest()
    collection_id = create_collection(catalog, 'cross')['collection']['collection_id']
    with catalog.write() as connection:
        connection.execute("INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,location_id,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,artifact_id,face_revision,created_at,updated_at) VALUES(?,8502,'face-v1','detector',0,?,NULL,'[0,0,10,10]','[]',0.9,100,10,'OK','derived',1,1,1)", (face_id, f'{8502:064x}'))
        connection.execute("INSERT INTO person_collection_face_members(collection_id,source_face_id,asset_id,input_revision,created_at) VALUES(?,?,8501,?,1)", (collection_id, face_id, f'{8501:064x}'))
    with pytest.raises(CatalogError, match='not currently safe') as failure:
        begin_asset_retention_cleanup(catalog, asset_id=8501, now_ms=now+1, manual_early=True)
    assert '跨照片人脸合集引用' in failure.value.details['blockers']
    assert catalog.read_one('SELECT 1 FROM person_collection_face_members WHERE source_face_id=?', (face_id,))
    assert catalog.read_one('SELECT 1 FROM faces WHERE face_id=?', (face_id,))
    with catalog.read_snapshot() as connection:
        plan = ' '.join(str(row[3]) for row in connection.execute(
            'EXPLAIN QUERY PLAN SELECT 1 FROM person_collection_face_members WHERE '
            '(asset_id=? AND EXISTS (SELECT 1 FROM faces f WHERE f.face_id=source_face_id AND f.asset_id<>?)) '
            'OR (asset_id<>? AND source_face_id IN (SELECT face_id FROM faces WHERE asset_id=?))',
            (8501,8501,8501,8501)))
        assert 'idx_retention_person_collection_face_asset' in plan
        assert 'idx_retention_person_collection_face_source' in plan


def test_confirmed_manual_run_can_take_over_paused_automatic_barrier(api_env):
    from integration.test_p4_library_retention import _run_retention_to_terminal
    from photo_search.library_retention import (
        begin_asset_retention_cleanup,
        create_library_retention_run,
        finalize_asset_retention_cleanup,
        prepare_library_retention_run_batch,
        set_library_retention_automatic,
        settle_library_retention_run_batch,
    )

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'paused-auto-takeover'
    source.mkdir()
    source_id = int(api_env.register_source('paused-auto-takeover', source)['source_id'])
    now = int(catalog.now_ms())
    _seed_retention_eligible(catalog, 8601, source_id, now_ms=now)
    set_library_retention_automatic(catalog, enabled=True)
    old = create_library_retention_run(catalog, mode='AUTOMATIC')
    begin_asset_retention_cleanup(catalog, asset_id=8601, now_ms=now, automatic_authorization=True)
    set_library_retention_automatic(catalog, enabled=False)
    from photo_search.catalog.errors import CatalogError
    with pytest.raises(CatalogError, match='not authorized'):
        finalize_asset_retention_cleanup(catalog, asset_id=8601, now_ms=now, require_expired=True, automatic_authorization=True)
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=8601')
    assert catalog.read_one("SELECT state FROM asset_retention_barriers WHERE asset_id=8601")[0] == 'ACTIVE'
    manual = create_library_retention_run(catalog, mode='MANUAL', authorization_key='UNIFIED')
    assert not manual.get('conflict')
    assert catalog.read_one('SELECT state FROM library_retention_runs WHERE run_id=?', (old['run_id'],))[0] == 'FAILED'
    set_library_retention_automatic(catalog, enabled=True)
    with pytest.raises(CatalogError, match='no longer active'):
        finalize_asset_retention_cleanup(catalog, asset_id=8601, now_ms=now, require_expired=True, automatic_authorization=True, automatic_run_id=old['run_id'])
    with pytest.raises(CatalogError, match='no longer active'):
        begin_asset_retention_cleanup(catalog, asset_id=8601, now_ms=now, automatic_authorization=True, automatic_run_id=old['run_id'])
    assert prepare_library_retention_run_batch(catalog, run_id=old['run_id'])['done']
    assert not settle_library_retention_run_batch(catalog, run_id=old['run_id'])
    assert catalog.read_one('SELECT state FROM library_retention_runs WHERE run_id=?', (old['run_id'],))[0] == 'FAILED'
    assert api_env.context.retention_cleanup_runner().start(manual['run_id'])
    assert _run_retention_to_terminal(api_env, manual['run_id'])['completed_assets'] == 1
    assert catalog.read_one('SELECT 1 FROM assets WHERE asset_id=8601') is None


@pytest.mark.parametrize('pause_stage', ['begin', 'finalize'])
@pytest.mark.parametrize('target_asset', [8701, 8702])
def test_revoked_automatic_authorization_preserves_batch_for_resume(api_env, monkeypatch, pause_stage, target_asset):
    import photo_search.library_retention as retention
    from integration.test_p4_library_retention import _run_retention_to_terminal

    catalog = api_env.service.catalog
    source = api_env.tmp_path / 'automatic-pause'
    source.mkdir()
    source_id = int(api_env.register_source('automatic-pause', source)['source_id'])
    now = int(catalog.now_ms())
    for asset_id in (8701, 8702):
        _seed_retention_eligible(catalog, asset_id, source_id, now_ms=now)
    retention.set_library_retention_automatic(catalog, enabled=True)
    run = retention.create_library_retention_run(catalog, mode='AUTOMATIC')
    function_name = 'begin_asset_retention_cleanup' if pause_stage == 'begin' else 'finalize_asset_retention_cleanup'
    original = getattr(retention, function_name)
    def revoke_then_call(current_catalog, **kwargs):
        if kwargs['asset_id'] == target_asset:
            retention.set_library_retention_automatic(current_catalog, enabled=False)
        return original(current_catalog, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(retention, function_name, revoke_then_call)
        api_env.context.retention_cleanup_runner()._run_one(run['run_id'])
    assert catalog.read_one('SELECT state,selection_after_asset_id FROM library_retention_runs WHERE run_id=?', (run['run_id'],))[:] == ('RUNNING', 0)
    assert catalog.read_one('SELECT state,attempt_count FROM library_retention_run_items WHERE run_id=? AND asset_id=?', (run['run_id'], target_asset))[:] == ('QUEUED', 0)
    assert catalog.read_one('SELECT COUNT(*) FROM assets WHERE asset_id IN (8701,8702)')[0] == (2 if target_asset == 8701 else 1)
    retention.set_library_retention_automatic(catalog, enabled=True)
    assert api_env.context.retention_cleanup_runner().start(run['run_id'])
    result = _run_retention_to_terminal(api_env, run['run_id'])
    assert result['completed_assets'] == 2 and result['skipped_assets'] == 0
    assert catalog.read_one('SELECT COUNT(*) FROM assets WHERE asset_id IN (8701,8702)')[0] == 0
