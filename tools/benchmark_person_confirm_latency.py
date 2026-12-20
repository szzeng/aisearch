"""Small isolated HTTP/worker timing probe; pass a new path below .tmp."""
import asyncio
import json
import sqlite3
import sys
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path('tests').resolve()))
from conftest import ApiEnv
from p3_persons_page_fixtures import add_person, seed_library
from photo_search.face import contract
from photo_search.face.processor import generation_id_for

root = Path(sys.argv[1]).resolve()
if not root.is_relative_to(Path('.tmp').resolve()) or root.exists():
    raise SystemExit('Choose a new path under .tmp')
env = ApiEnv.build(root)
try:
    seeded = seed_library(env, {f'{name}.jpg': [(20, 20, 90, 90)] for name in 'abcd'})
    person = add_person(env.service.catalog, name='Test')
    worker = env.context._person_write_worker
    factory = worker._service_factory
    timings = {}

    def timed_factory():
        started = perf_counter()
        try:
            return factory()
        finally:
            timings['service_initialization_ms'] = (perf_counter() - started) * 1000

    worker._service_factory = timed_factory

    async def scenario(client):
        csrf = await env.authenticate(client)
        for index, photo in enumerate(seeded.values()):
            if index == 2:
                face_id = photo['faces'][0]
                generation = generation_id_for(contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID, spec_revision=contract.FACE_SPEC_REVISION)
                with env.service.catalog.write() as db:
                    db.execute("INSERT INTO face_index_generations(generation_id,space_id,processor_id,spec_revision,dimension,metric,normalization,state,is_active,created_at,updated_at) VALUES (?,?,?,?,512,'cosine','L2','READY',1,1,1)", (generation, contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID, contract.FACE_SPEC_REVISION))
                    db.execute("INSERT INTO face_index_entries(generation_id,face_id,artifact_id,confirmation_revision,confirmed_at,state) VALUES (?,?,'artifact',1,1,'CONFIRMED')", (generation, face_id))
                    db.executemany("INSERT INTO face_index_outbox(event_id,event_type,face_id,space_id,generation_id,projection_revision,payload_json,payload_checksum,state,created_at,updated_at) VALUES (?,'UPSERT_FACE',?,?,?,1,'{}',?,'CONFIRMED',1,1)", ((f'history-{n}', f'{n:064x}', contract.FACE_SPACE_ID, generation, '0'*64) for n in range(100000)))
                sql = 'SELECT face_id, generation_id, MAX(projection_revision) FROM face_index_outbox WHERE space_id=? AND face_id IN (?) GROUP BY face_id,generation_id'
                db = env.service.catalog.connection
                timings['history_query_plan'] = [row[3] for row in db.execute('EXPLAIN QUERY PLAN ' + sql, (contract.FACE_SPACE_ID, face_id))]
                started = perf_counter()
                db.execute(sql, (contract.FACE_SPACE_ID, face_id)).fetchall()
                timings['history_sql_ms'] = (perf_counter()-started)*1000
            lock = None
            if index == 3:
                lock = sqlite3.connect(env.service.catalog.db_path, isolation_level=None)
                lock.execute('BEGIN IMMEDIATE')
                async def release():
                    await asyncio.sleep(.25)
                    lock.execute('ROLLBACK')
                release_task = asyncio.create_task(release())
            started = perf_counter()
            response = await client.put(
                '/api/v1/faces/' + photo['faces'][0] + '/assignment',
                headers=env.post_headers(csrf),
                json={'contract_version': 'p3-face-correction-contracts.v1',
                      'request_id': 'timing-' + str(index), 'action': 'assign',
                      'target_person_id': person, 'expected_revision': 0},
            )
            timings[['first_api_ms', 'second_api_ms', 'history_api_ms', 'lock_api_ms'][index]] = (perf_counter() - started) * 1000
            assert response.status_code == 200, response.text
            if index == 2:
                started = perf_counter()
                db.execute('CREATE INDEX diagnostic_outbox_face ON face_index_outbox(space_id,face_id,generation_id,projection_revision)')
                timings['diagnostic_index_create_ms'] = (perf_counter() - started)*1000
                timings['indexed_query_plan'] = [row[3] for row in db.execute('EXPLAIN QUERY PLAN ' + sql, (contract.FACE_SPACE_ID, face_id))]
                started = perf_counter()
                db.execute(sql, (contract.FACE_SPACE_ID, face_id)).fetchall()
                timings['indexed_sql_ms'] = (perf_counter()-started)*1000
            if lock:
                await release_task
                lock.close()
        with env.service.catalog.write() as db:
            db.executemany("INSERT INTO assets(sha256,byte_size,width,height,format,created_at) VALUES (?,1,100,100,'JPEG',1)", [(f'{n+200000:064x}',) for n in range(600)])
            assets = [row[0] for row in db.execute('SELECT asset_id FROM assets ORDER BY asset_id DESC LIMIT 600')]
            batch_ids = [f'{n+200000:064x}' for n in range(600)]
            db.executemany("INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,quality_reason,artifact_id,face_revision,created_at,updated_at) VALUES (?,?,?,?,0,?,'[1,2,3,4]','[]',0.9,4000,200,'OK',NULL,'artifact',1,1,1)", [(face, asset, contract.FACE_SPEC_REVISION, contract.FACE_DETECTOR_ID, face) for face, asset in zip(batch_ids, assets, strict=True)])
        for offset, count in ((0, 100), (100, 500)):
            started = perf_counter()
            response = await client.post('/api/v1/face-assignments/batch', headers=env.post_headers(csrf), json={
                'contract_version': 'p3-face-correction-contracts.v1', 'request_id': f'batch-{count}',
                'items': [{'face_id': face, 'action': 'assign', 'target_person_id': person, 'expected_revision': 0}
                          for face in batch_ids[offset:offset+count]],
            })
            timings[f'batch_{count}_api_ms'] = (perf_counter()-started)*1000
            assert response.status_code == 200, response.text

    env.scenario(scenario)
    print(json.dumps(timings, ensure_ascii=False))
finally:
    env.close()
