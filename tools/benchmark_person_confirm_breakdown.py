"""Isolated real HTTP/worker timing; args: NEW_PATH EVENT_COUNT baseline|index.

Only synthetic data are created under the project .tmp directory. The optional
index is diagnostic and does not alter the application's schema or real data.
"""
import asyncio
import json
import sqlite3
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter_ns

sys.path.insert(0, str(Path('tests').resolve()))
from conftest import ApiEnv
from p3_persons_page_fixtures import add_person, seed_library
from photo_search.api import person_writes
from photo_search.catalog.db import Catalog
from photo_search.face import contract
from photo_search.face.processor import generation_id_for
from photo_search.persons import face_correction, operations

root = Path(sys.argv[1]).resolve()
count = int(sys.argv[2])
mode = sys.argv[3]
if not root.is_relative_to(Path('.tmp').resolve()) or root.exists() or mode not in ('baseline', 'index'):
    raise SystemExit('Use a new path under .tmp, an event count, and baseline|index')
env = ApiEnv.build(root)
clock = perf_counter_ns
local = threading.local()
samples = {}
original_submit = person_writes.PersonWriteWorker.submit
original_dispatch = person_writes._dispatch
original_write = Catalog.write
original_functions = {}


def submit(worker, operation, **kwargs):
    sample = samples.get(kwargs.get('request_id'))
    if sample is not None:
        sample['submit'] = clock()
    return original_submit(worker, operation, **kwargs)


def dispatch(service, operation, parameters):
    sample = samples.get(parameters.get('request_id'))
    if sample is None:
        return original_dispatch(service, operation, parameters)
    local.sample = sample
    sample['dispatch'] = clock()
    def trace(statement):
        if statement == 'BEGIN IMMEDIATE':
            sample['begin'] = clock()
        elif statement == 'COMMIT':
            sample['commit_start'] = clock()
    service.catalog.connection.set_trace_callback(trace)
    try:
        return original_dispatch(service, operation, parameters)
    finally:
        sample['dispatch_end'] = clock()
        service.catalog.connection.set_trace_callback(None)
        local.sample = None


@contextmanager
def write(catalog):
    sample = getattr(local, 'sample', None)
    with original_write(catalog) as connection:
        if sample is not None:
            sample['acquired'] = clock()
        yield connection
    if sample is not None:
        sample['committed'] = clock()


def timed(module, name):
    original = getattr(module, name)
    original_functions[(module, name)] = original
    def wrapped(*args, **kwargs):
        sample = getattr(local, 'sample', None)
        started = clock()
        try:
            return original(*args, **kwargs)
        finally:
            if sample is not None:
                sample[name + '_ns'] = sample.get(name + '_ns', 0) + clock() - started
    setattr(module, name, wrapped)


try:
    seeded = seed_library(env, {f'{name}.jpg': [(20, 20, 90, 90)] for name in 'abc'})
    person = add_person(env.service.catalog, name='Synthetic')
    generation = generation_id_for(contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID, spec_revision=contract.FACE_SPEC_REVISION)
    faces = [photo['faces'][0] for photo in seeded.values()]
    with env.service.catalog.write() as db:
        db.execute("INSERT INTO face_index_generations(generation_id,space_id,processor_id,spec_revision,dimension,metric,normalization,state,is_active,created_at,updated_at) VALUES (?,?,?,?,512,'cosine','L2','READY',1,1,1)", (generation, contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID, contract.FACE_SPEC_REVISION))
        db.executemany("INSERT INTO face_index_entries(generation_id,face_id,artifact_id,confirmation_revision,confirmed_at,state) VALUES (?,?,'artifact',1,1,'CONFIRMED')", [(generation, face) for face in faces])
        db.executemany("INSERT INTO face_index_outbox(event_id,event_type,face_id,space_id,generation_id,projection_revision,payload_json,payload_checksum,state,created_at,updated_at) VALUES (?,'UPSERT_FACE',?,?,?,1,'{}',?,'CONFIRMED',1,1)", ((f'history-{n}', f'{n+100000:064x}', contract.FACE_SPACE_ID, generation, '0'*64) for n in range(count)))
    person_writes.PersonWriteWorker.submit = submit
    person_writes._dispatch = dispatch
    Catalog.write = write
    for module, name in [(face_correction, '_open_operation'), (operations, 'publish_derived'),
                         (operations, '_repair_candidates'), (operations, '_queue_assets')]:
        timed(module, name)
    worker = env.context._person_write_worker
    factory = worker._service_factory
    initialization = {}
    def timed_factory():
        started = clock()
        try:
            return factory()
        finally:
            initialization['ms'] = (clock()-started)/1e6
    worker._service_factory = timed_factory

    async def scenario(client):
        csrf = await env.authenticate(client)
        for index, face in enumerate(faces):
            if index == 1 and mode == 'index':
                started = clock()
                env.service.catalog.connection.execute('CREATE INDEX diagnostic_outbox_face ON face_index_outbox(space_id,face_id,generation_id,projection_revision)')
                initialization['index_create_ms'] = (clock()-started)/1e6
            request = f'confirm-{index}'
            sample = samples[request] = {}
            lock = None
            if index == 2:
                lock = sqlite3.connect(env.service.catalog.db_path, isolation_level=None)
                lock.execute('BEGIN IMMEDIATE')
                async def release():
                    await asyncio.sleep(.25)
                    lock.execute('ROLLBACK')
                release_task = asyncio.create_task(release())
            started = clock()
            response = await client.put('/api/v1/faces/' + face + '/assignment', headers=env.post_headers(csrf), json={
                'contract_version': 'p3-face-correction-contracts.v1', 'request_id': request,
                'action': 'assign', 'target_person_id': person, 'expected_revision': 0,
            })
            sample['api_ns'] = clock() - started
            assert response.status_code == 200, response.text
            if lock:
                await release_task
                lock.close()
        await env.context.drain_person_writes()
        assert worker._thread is not None and not worker._thread.is_alive(), 'worker did not stop after draining accepted writes'

    env.scenario(scenario)
    result = {'events': count, 'mode': mode, 'service_initialization_ms': initialization.get('ms'), 'index_create_ms': initialization.get('index_create_ms'), 'worker_stopped': not worker._thread.is_alive(), 'samples': {}}
    for request, s in samples.items():
        result['samples'][request] = {
            'api_ms': s['api_ns']/1e6,
            'queue_and_initialization_ms': (s['dispatch']-s['submit'])/1e6,
            'sqlite_lock_wait_ms': (s['acquired']-s['begin'])/1e6,
            'transaction_and_commit_ms': (s['committed']-s['acquired'])/1e6,
            'commit_ms': (s['committed']-s['commit_start'])/1e6,
            **{key.removesuffix('_ns') + '_ms': value/1e6 for key, value in s.items() if key.endswith('_ns') and key != 'api_ns'},
        }
    print(json.dumps(result, ensure_ascii=False))
finally:
    env.close()
    person_writes.PersonWriteWorker.submit = original_submit
    person_writes._dispatch = original_dispatch
    Catalog.write = original_write
    for (module, name), original in original_functions.items():
        setattr(module, name, original)
