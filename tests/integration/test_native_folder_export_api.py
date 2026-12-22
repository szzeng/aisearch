"""Native-folder API exercised with a mocked picker and real Windows file handles."""
from __future__ import annotations

import asyncio
import json
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows native folder export')


def test_native_folder_export_resume_and_conflict(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_picker

    parent = tmp_path / 'destination'
    parent.mkdir()
    photo = api_env.add_photo('album/photo.jpg')
    expected = photo.read_bytes()
    video = api_env.library / 'video.mp4'
    video.write_bytes(b'synthetic video')
    api_env.scan(api_env.register_source('照片库')['source_id'])
    ids = [int(row[0]) for row in api_env.service.catalog.read_all('SELECT asset_id FROM assets ORDER BY asset_id')]
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory', lambda *, resume=False, cancel_event=None: str(picked['path']))

    async def wait_job(client, export_id):
        for _ in range(500):
            response = await client.get(f'/api/v1/photo-exports/folder/status/{export_id}')
            assert response.status_code == 200, response.text
            state = response.json()
            if state['state'] != 'RUNNING':
                return state
            await asyncio.sleep(.01)
        raise AssertionError('folder export did not finish')

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        response = await client.post('/api/v1/photo-exports/preview', json={'asset_ids':ids}, headers=headers)
        assert response.status_code == 200
        preview = response.json()
        started = await client.post('/api/v1/photo-exports/folder/start',
                                    json={'preview_id':preview['preview_id'], 'request_id':'start-native'}, headers=headers)
        assert started.status_code == 200, started.text
        status = await wait_job(client, started.json()['export_id'])
        assert status['state'] == 'COMPLETED', status
        assert str(parent) not in json.dumps(status, ensure_ascii=False)
        roots = list(parent.iterdir())
        assert len(roots) == 1
        root = roots[0]
        assert (root / '照片库/album/photo.jpg').read_bytes() == expected
        assert (root / '照片库/video.mp4').read_bytes() == b'synthetic video'
        manifest = json.loads((root / 'photo-export-manifest.json').read_text(encoding='utf-8'))
        assert manifest['state'] == 'COMPLETED'
        assert str(parent) not in json.dumps(manifest, ensure_ascii=False)
        target = root / '照片库/album/photo.jpg'
        completed_mtime = target.stat().st_mtime_ns
        # Simulate a crash between preserving the old manifest and publishing its replacement.
        backup = root / ('.photo-export-manifest-' + 'a' * 32 + '.previous.json')
        older = json.loads((root / 'photo-export-manifest.json').read_text(encoding='utf-8'))
        older['generation'] -= 1
        older_backup = root / ('.photo-export-manifest-' + 'b' * 32 + '.previous.json')
        older_backup.write_text(json.dumps(older), encoding='utf-8')
        (root / 'photo-export-manifest.json').rename(backup)
        # Discard every in-memory export plan and worker, as after an application restart.
        old_manager = api_env.context._photo_export_manager
        assert old_manager.close()
        api_env.context._photo_export_manager = None
        picked['path'] = root
        recovered = await client.post('/api/v1/photo-exports/folder/resume', json={'request_id':'restart-native'}, headers=headers)
        recovered_status = await wait_job(client, recovered.json()['export_id'])
        assert recovered_status['state'] == 'COMPLETED', recovered_status
        assert backup.exists() and (root / 'photo-export-manifest.json').exists()
        assert target.stat().st_mtime_ns == completed_mtime
        target.write_bytes(b'user edit')
        resumed = await client.post('/api/v1/photo-exports/folder/resume', json={'request_id':'resume-native'}, headers=headers)
        assert resumed.status_code == 200
        status = await wait_job(client, resumed.json()['export_id'])
        assert status['state'] == 'PARTIAL', status
        assert target.read_bytes() == b'user edit'
        again = await client.post('/api/v1/photo-exports/folder/resume',
                                  json={'request_id':'copy-native', 'copy_conflicts':True}, headers=headers)
        status = await wait_job(client, again.json()['export_id'])
        assert status['state'] == 'COMPLETED', status
        assert target.read_bytes() == b'user edit'
        assert (root / '照片库/album/photo (2).jpg').read_bytes() == expected
    api_env.scenario(scenario)


def test_native_picker_cancel_does_not_create_task(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_picker

    api_env.add_photo('photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    asset = api_env.first_asset_id()
    monkeypatch.setattr(native_export_picker, 'choose_directory', lambda *, resume=False, cancel_event=None: None)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset]}, headers=headers)).json()
        response = await client.post('/api/v1/photo-exports/folder/start',
                                     json={'preview_id':plan['preview_id'], 'request_id':'cancel-selection'}, headers=headers)
        assert response.status_code == 200 and response.json()['state'] == 'CANCELLED_SELECTION'
        assert not api_env.context._photo_export_manager.folder().jobs
    api_env.scenario(scenario)


def test_native_pause_cleans_temp_and_resume(api_env, monkeypatch, tmp_path):
    import threading

    from photo_search import native_export_files, native_export_picker

    parent = tmp_path / 'pause-destination'
    parent.mkdir()
    photo = api_env.add_photo('pause.jpg')
    expected = photo.read_bytes()
    api_env.scan(api_env.register_source()['source_id'])
    asset = api_env.first_asset_id()
    picked = {'path':parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory', lambda *, resume=False, cancel_event=None: str(picked['path']))
    entered, release = threading.Event(), threading.Event()
    real_publish = native_export_files.publish_new
    def paused(*args, **kwargs):
        entered.set()
        release.wait(5)
        return real_publish(*args, **kwargs)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset]}, headers=headers)).json()
        with monkeypatch.context() as patch:
            patch.setattr(native_export_files, 'publish_new', paused)
            response = await client.post('/api/v1/photo-exports/folder/start', json={'preview_id':plan['preview_id'], 'request_id':'pause-start'}, headers=headers)
            export_id = response.json()['export_id']
            assert await asyncio.to_thread(entered.wait, 5)
            stopped = await client.post(f'/api/v1/photo-exports/folder/status/{export_id}/stop', json={'cancel':False}, headers=headers)
            assert stopped.status_code == 200
            release.set()
            for _ in range(500):
                status = (await client.get(f'/api/v1/photo-exports/folder/status/{export_id}')).json()
                if status['state'] != 'RUNNING':
                    break
                await asyncio.sleep(.01)
            assert status['state'] == 'PAUSED', status
        root = next(parent.iterdir())
        assert not (root / 'library/pause.jpg').exists()
        assert list(root.rglob('*.partial')) == []
        manifest = json.loads((root / 'photo-export-manifest.json').read_text(encoding='utf-8'))
        assert manifest['files'][0]['state'] == 'PENDING'
        picked['path'] = root
        resumed = await client.post('/api/v1/photo-exports/folder/resume', json={'request_id':'pause-resume'}, headers=headers)
        for _ in range(500):
            status = (await client.get(f"/api/v1/photo-exports/folder/status/{resumed.json()['export_id']}")).json()
            if status['state'] != 'RUNNING':
                break
            await asyncio.sleep(.01)
        assert status['state'] == 'COMPLETED', status
        assert (root / 'library/pause.jpg').read_bytes() == expected
    try:
        api_env.scenario(scenario)
    finally:
        release.set()


def test_native_live_photo_resumes_only_failed_companion(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_files, native_export_picker
    from photo_search.media import live_photo as media_live
    from photo_search.refresh import live_photo

    parent = tmp_path / 'live-destination'
    parent.mkdir()
    (api_env.library / 'live.jpg').write_bytes(b'still image')
    (api_env.library / 'live.MOV').write_bytes(b'motion clip')
    source_id = api_env.register_source()['source_id']
    api_env.scan(source_id)
    runtime = tmp_path / 'ffmpeg'
    runtime.mkdir()
    (runtime / 'ffprobe.exe').touch()
    monkeypatch.setattr(live_photo, 'runtime_directory', lambda: runtime)
    monkeypatch.setattr(media_live, 'apple_still_identifier', lambda path: 'match-id')
    monkeypatch.setattr(media_live, 'probe_apple_motion_identifier', lambda *args, **kwargs: 'match-id')
    assert live_photo.discover_apple_pairs(api_env.service.catalog, scopes=[source_id], build=True, cancel_check=None, pause_control=None)['ready'] == 1
    asset_id = api_env.first_asset_id()
    picked = {'path':parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory', lambda *, resume=False, cancel_event=None: str(picked['path']))
    real_publish = native_export_files.publish_new
    def fail_movie(root, relative, chunks, **kwargs):
        if relative.endswith('.MOV'):
            raise PermissionError('synthetic disk failure')
        return real_publish(root, relative, chunks, **kwargs)

    async def wait(client, key):
        for _ in range(500):
            status = (await client.get(f'/api/v1/photo-exports/folder/status/{key}')).json()
            if status['state'] != 'RUNNING':
                return status
            await asyncio.sleep(.01)
        raise AssertionError('folder task did not finish')

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset_id]}, headers=headers)).json()
        with monkeypatch.context() as patch:
            patch.setattr(native_export_files, 'publish_new', fail_movie)
            response = await client.post('/api/v1/photo-exports/folder/start', json={'preview_id':plan['preview_id'], 'request_id':'live-start'}, headers=headers)
            status = await wait(client, response.json()['export_id'])
            assert status['state'] == 'PAUSED', status
        root = next(parent.iterdir())
        still = root / 'library/live.jpg'
        assert still.read_bytes() == b'still image'
        prior_mtime = still.stat().st_mtime_ns
        picked['path'] = root
        response = await client.post('/api/v1/photo-exports/folder/resume', json={'request_id':'live-resume'}, headers=headers)
        status = await wait(client, response.json()['export_id'])
        assert status['state'] == 'COMPLETED', status
        assert still.stat().st_mtime_ns == prior_mtime
        assert (root / 'library/live.MOV').read_bytes() == b'motion clip'
    api_env.scenario(scenario)


def test_native_task_session_isolation_and_idempotency(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_picker
    from photo_search.api.session import Session

    parent = tmp_path / 'isolated-destination'
    parent.mkdir()
    api_env.add_photo('photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    asset = api_env.first_asset_id()
    picked = []
    def pick(*, resume=False, cancel_event=None):
        picked.append(resume)
        return str(parent)
    monkeypatch.setattr(native_export_picker, 'choose_directory', pick)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset]}, headers=headers)).json()
        body = {'preview_id':plan['preview_id'], 'request_id':'stable-request', 'path':str(api_env.library)}
        first = await client.post('/api/v1/photo-exports/folder/start', json=body, headers=headers)
        again = await client.post('/api/v1/photo-exports/folder/start', json=body, headers=headers)
        assert first.status_code == again.status_code == 200
        assert first.json()['export_id'] == again.json()['export_id'] and len(picked) == 1
        foreign = Session('foreign-folder-session', 'foreign-folder-csrf', 1)
        api_env.context.sessions._sessions[foreign.session_id] = foreign
        async with api_env.client() as other:
            other.cookies.set('ps_session', foreign.session_id, domain='127.0.0.1')
            status = await other.get(f"/api/v1/photo-exports/folder/status/{first.json()['export_id']}")
            assert status.status_code == 404
        # The browser-supplied path field was ignored; the system picker selected parent.
        for _ in range(500):
            status = (await client.get(f"/api/v1/photo-exports/folder/status/{first.json()['export_id']}")).json()
            if status['state'] != 'RUNNING':
                break
            await asyncio.sleep(.01)
        assert status['state'] == 'COMPLETED', status
        assert len(list(parent.iterdir())) == 1
        assert not (api_env.library / status['directory_name']).exists()
    api_env.scenario(scenario)


def test_native_picker_is_cancelled_on_shutdown(api_env, monkeypatch):
    import threading

    from photo_search import native_export_picker

    api_env.add_photo('photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    asset = api_env.first_asset_id()
    entered = threading.Event()
    def picker(*, resume=False, cancel_event=None):
        entered.set()
        assert cancel_event.wait(5)
        return None
    monkeypatch.setattr(native_export_picker, 'choose_directory', picker)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset]}, headers=headers)).json()
        operation = asyncio.create_task(client.post('/api/v1/photo-exports/folder/start',
                                        json={'preview_id':plan['preview_id'], 'request_id':'shutdown-picker'}, headers=headers))
        assert await asyncio.to_thread(entered.wait, 5)
        assert await asyncio.to_thread(api_env.context._photo_export_manager.close)
        result = await operation
        assert result.status_code == 200 and result.json()['state'] == 'CANCELLED_SELECTION'
    api_env.scenario(scenario)


def test_native_resume_retains_completed_file_when_source_offline(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_picker

    parent = tmp_path / 'offline-destination'
    parent.mkdir()
    api_env.add_photo('photo.jpg')
    source = api_env.register_source()['source_id']
    api_env.scan(source)
    asset = api_env.first_asset_id()
    picked = {'path':parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory', lambda *, resume=False, cancel_event=None: str(picked['path']))

    async def wait(client, key):
        for _ in range(500):
            status = (await client.get(f'/api/v1/photo-exports/folder/status/{key}')).json()
            if status['state'] != 'RUNNING':
                return status
            await asyncio.sleep(.01)
        raise AssertionError('folder task did not finish')

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset]}, headers=headers)).json()
        start = await client.post('/api/v1/photo-exports/folder/start', json={'preview_id':plan['preview_id'], 'request_id':'offline-start'}, headers=headers)
        assert (await wait(client, start.json()['export_id']))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        target = root / 'library/photo.jpg'
        before = target.stat().st_mtime_ns
        picked['path'] = root
        with api_env.service.catalog.write() as connection:
            connection.execute("UPDATE source_roots SET status='OFFLINE' WHERE source_id=?", (source,))
        response = await client.post('/api/v1/photo-exports/folder/resume', json={'request_id':'offline-resume'}, headers=headers)
        result = await wait(client, response.json()['export_id'])
        assert result['state'] == 'PARTIAL' and result['completed_files'] == 1
        assert target.stat().st_mtime_ns == before
        with api_env.service.catalog.write() as connection:
            connection.execute("UPDATE source_roots SET status='ONLINE' WHERE source_id=?", (source,))
        response = await client.post('/api/v1/photo-exports/folder/resume', json={'request_id':'online-resume'}, headers=headers)
        assert (await wait(client, response.json()['export_id']))['state'] == 'COMPLETED'
        assert target.stat().st_mtime_ns == before
    api_env.scenario(scenario)


def test_native_resume_rejects_traversal_manifest(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_picker

    destination = tmp_path / 'malicious-manifest'
    destination.mkdir()
    (destination / 'photo-export-manifest.json').write_text(json.dumps({
        'format_version':1, 'export_id':'invalid-test-123456789', 'state':'PAUSED',
        'asset_ids':[1], 'skipped':[], 'files':[{'asset_id':1, 'kind':'original', 'size':1,
        'sha256':'a' * 64, 'state':'PENDING', 'relative_path':'../outside.jpg'}],
    }), encoding='utf-8')
    sentinel = tmp_path / 'outside.jpg'
    sentinel.write_bytes(b'keep me')
    monkeypatch.setattr(native_export_picker, 'choose_directory', lambda *, resume=False, cancel_event=None: str(destination))

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        response = await client.post('/api/v1/photo-exports/folder/resume', json={'request_id':'tampered'}, headers=api_env.post_headers(csrf))
        for _ in range(500):
            status = (await client.get(f"/api/v1/photo-exports/folder/status/{response.json()['export_id']}")).json()
            if status['state'] != 'RUNNING':
                break
            await asyncio.sleep(.01)
        assert status['state'] == 'FAILED'
        assert sentinel.read_bytes() == b'keep me'
    api_env.scenario(scenario)


def test_native_shutdown_waits_for_writer_and_keeps_resumable_manifest(api_env, monkeypatch, tmp_path):
    import threading

    from photo_search import native_export_files, native_export_picker

    parent = tmp_path / 'shutdown-destination'
    parent.mkdir()
    api_env.add_photo('photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    asset = api_env.first_asset_id()
    monkeypatch.setattr(native_export_picker, 'choose_directory', lambda *, resume=False, cancel_event=None: str(parent))
    entered, release = threading.Event(), threading.Event()
    real_publish = native_export_files.publish_new
    def hold(*args, **kwargs):
        entered.set()
        release.wait(5)
        return real_publish(*args, **kwargs)
    monkeypatch.setattr(native_export_files, 'publish_new', hold)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset]}, headers=headers)).json()
        started = await client.post('/api/v1/photo-exports/folder/start', json={'preview_id':plan['preview_id'], 'request_id':'shutdown-running'}, headers=headers)
        assert started.status_code == 200
        assert await asyncio.to_thread(entered.wait, 5)
        manager = api_env.context._photo_export_manager
        assert not await asyncio.to_thread(manager.close, .01)
        release.set()
        for _ in range(500):
            if await asyncio.to_thread(manager.close, .01):
                break
            await asyncio.sleep(.01)
        else:
            raise AssertionError('native worker did not release')
        root = next(parent.iterdir())
        manifest = json.loads((root / 'photo-export-manifest.json').read_text(encoding='utf-8'))
        assert manifest['state'] == 'PAUSED'
        assert manifest['files'][0]['state'] == 'PENDING'
        assert list(root.rglob('*.partial')) == []
    try:
        api_env.scenario(scenario)
    finally:
        release.set()


def test_native_manifest_external_edit_is_never_overwritten(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_files, native_export_picker

    parent = tmp_path / 'manifest-edit-destination'
    parent.mkdir()
    api_env.add_photo('photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    asset = api_env.first_asset_id()
    monkeypatch.setattr(native_export_picker, 'choose_directory', lambda *, resume=False, cancel_event=None: str(parent))
    real_publish = native_export_files.publish_new
    def edit_manifest(root, relative, chunks, **kwargs):
        if relative != 'photo-export-manifest.json':
            (root / 'photo-export-manifest.json').write_text('user changed this', encoding='utf-8')
        return real_publish(root, relative, chunks, **kwargs)
    monkeypatch.setattr(native_export_files, 'publish_new', edit_manifest)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset]}, headers=headers)).json()
        response = await client.post('/api/v1/photo-exports/folder/start', json={'preview_id':plan['preview_id'], 'request_id':'edit-manifest'}, headers=headers)
        for _ in range(500):
            status = (await client.get(f"/api/v1/photo-exports/folder/status/{response.json()['export_id']}")).json()
            if status['state'] != 'RUNNING':
                break
            await asyncio.sleep(.01)
        assert status['state'] == 'FAILED'
        root = next(parent.iterdir())
        assert (root / 'photo-export-manifest.json').read_text(encoding='utf-8') == 'user changed this'
        assert (root / 'library/photo.jpg').is_file()
    api_env.scenario(scenario)


def test_copy_name_skips_all_existing_conflict_names(tmp_path):
    from photo_search.api.native_folder_export import _copy_name
    from photo_search.native_export_files import acquire_directory

    root = tmp_path / 'copy-conflicts'
    folder = root / 'library'
    folder.mkdir(parents=True)
    for name in ('photo.jpg', 'photo (2).jpg', 'photo (3).jpg'):
        (folder / name).write_bytes(b'user')
    grant = acquire_directory(root)
    try:
        file = {'relative_path':'library/photo (3).jpg', 'base_relative_path':'library/photo.jpg'}
        occupied = {'library/photo (3).jpg'.casefold()}
        _copy_name(file, occupied, root, grant.identity)
        assert file['relative_path'] == 'library/photo (4).jpg'
        assert all((folder / name).read_bytes() == b'user' for name in ('photo.jpg','photo (2).jpg','photo (3).jpg'))
    finally:
        grant.close()


@pytest.mark.parametrize(('first_path', 'second_path', 'expected_path'), [
    ('library/first.jpg', 'library/first.jpg', 'library/first (2).jpg'),
    ('library/collision', 'library/collision/folder.jpg', 'library/collision (2)/folder.jpg'),
    ('library/collision/folder.jpg', 'library/collision', 'library/collision (2)'),
])
def test_newly_available_asset_with_existing_target_keeps_manifest_valid(api_env, monkeypatch, tmp_path, first_path, second_path, expected_path):
    from photo_search import native_export_picker
    from photo_search.api import native_folder_export
    from photo_search.native_export_files import publish_new, write_manifest
    from photo_search.photo_export import create_plan

    api_env.add_photo('first.jpg', color=(255, 0, 0))
    api_env.add_photo('second.jpg', color=(0, 0, 255))
    api_env.scan(api_env.register_source()['source_id'])
    ids = [int(row[0]) for row in api_env.service.catalog.read_all('SELECT asset_id FROM assets ORDER BY asset_id')]
    plan = create_plan(api_env.service.catalog, ids)
    first = dict(plan['files'][0], relative_path=first_path)
    second = plan['files'][1]
    root = tmp_path / 'resumed'
    root.mkdir()
    stat = publish_new(root, first['relative_path'], [first['location'].absolute_path.read_bytes()])
    saved = {key:first[key] for key in ('asset_id', 'kind', 'relative_path', 'size', 'sha256')}
    saved.update(state='COMPLETE', target_size=stat.st_size, target_mtime_ns=stat.st_mtime_ns)
    manifest = {'format_version':1, 'export_id':'duplicate-test-123456789', 'state':'PARTIAL',
                'asset_ids':ids, 'skipped':[{'asset_id':second['asset_id'], 'reason':'SOURCE_UNAVAILABLE'}],
                'files':[saved]}
    write_manifest(root, json.dumps(manifest).encode('utf-8'))
    newer = dict(second, relative_path=second_path)
    recovered_plan = {'asset_ids':ids, 'files':[newer], 'skipped':[{'asset_id':first['asset_id'], 'reason':'SOURCE_UNAVAILABLE'}]}
    monkeypatch.setattr(native_folder_export, 'create_plan', lambda *args, **kwargs: recovered_plan)
    monkeypatch.setattr(native_export_picker, 'choose_directory', lambda *, resume=False, cancel_event=None: str(root))

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        response = await client.post('/api/v1/photo-exports/folder/resume', json={'request_id':'duplicate-recovery'}, headers=api_env.post_headers(csrf))
        for _ in range(500):
            status = (await client.get(f"/api/v1/photo-exports/folder/status/{response.json()['export_id']}")).json()
            if status['state'] != 'RUNNING':
                break
            await asyncio.sleep(.01)
        assert status['state'] == 'PARTIAL', status
        saved_manifest = json.loads((root / 'photo-export-manifest.json').read_text(encoding='utf-8'))
        paths = [item['relative_path'] for item in saved_manifest['files']]
        assert len(paths) == len(set(path.casefold() for path in paths)) == 2
        assert saved_manifest['files'][1]['state'] == 'COMPLETE'
        assert paths[1] == expected_path
        from photo_search.native_export_files import acquire_directory
        grant = acquire_directory(root)
        try:
            parsed, _ = native_folder_export._manifest_read(root, grant.identity)
            assert len(parsed['files']) == 2
        finally:
            grant.close()
        assert (root / paths[1]).is_file()
    api_env.scenario(scenario)


def test_copy_keeps_allocated_directory_and_avoids_reserved_prefix(tmp_path):
    from photo_search.api.native_folder_export import _copy_name
    from photo_search.native_export_files import acquire_directory

    root = tmp_path / 'copy-parent-alias'
    folder = root / 'library' / 'collision (2)'
    folder.mkdir(parents=True)
    (root / 'library/collision').write_bytes(b'user')
    (folder / 'folder.jpg').write_bytes(b'edited')
    grant = acquire_directory(root)
    try:
        file = {'relative_path':'library/collision (2)/folder.jpg', 'base_relative_path':'library/collision/folder.jpg'}
        occupied = {'library/collision', 'library/collision (2)/folder.jpg', 'library/collision (2)/folder (2).jpg/child'}
        _copy_name(file, occupied, root, grant.identity)
        assert file['relative_path'] == 'library/collision (2)/folder (3).jpg'
        assert (folder / 'folder.jpg').read_bytes() == b'edited'
    finally:
        grant.close()


def test_identity_accepts_numbered_parent_and_leaf_without_path_escape():
    from photo_search.api.native_folder_export import _identity

    fresh = {'asset_id':1, 'kind':'original', 'size':4, 'sha256':'a' * 64,
             'relative_path':'library/collision/folder.jpg'}
    saved = dict(fresh, base_relative_path=fresh['relative_path'],
                 relative_path='library/collision (2)/folder (3).jpg')
    assert _identity(saved, fresh)
    saved['relative_path'] = 'library/unrelated/folder (3).jpg'
    assert not _identity(saved, fresh)



def _picker_test_worker(connection, resume, parent_pid, ready_event):
    import os

    from photo_search.native_export_files import acquire_directory

    if os.environ['PHOTO_TEST_PICKER_CANCEL'] == '1':
        connection.send(('cancelled',))
        return
    grant = acquire_directory(os.environ['PHOTO_TEST_PICKER_PATH'])
    try:
        connection.send(('selected', str(grant.path), grant.identity))
        connection.recv()
    finally:
        grant.close()
        connection.close()


@pytest.mark.parametrize('cancel', [True, False])
def test_picker_thread_gc_does_not_break_following_requests(api_env, monkeypatch, tmp_path, cancel):
    import gc

    from photo_search import native_export_picker

    parent = tmp_path / 'selected'
    parent.mkdir()
    photo = api_env.add_photo('photo.jpg')
    expected = photo.read_bytes()
    api_env.scan(api_env.register_source()['source_id'])
    asset = api_env.first_asset_id()
    monkeypatch.setenv('PHOTO_TEST_PICKER_PATH', str(parent))
    monkeypatch.setenv('PHOTO_TEST_PICKER_CANCEL', '1' if cancel else '0')
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: native_export_picker._choose_directory(
                            resume=resume, cancel_event=cancel_event, worker=_picker_test_worker))

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids': [asset]}, headers=headers)).json()
        started = await client.post('/api/v1/photo-exports/folder/start',
                                    json={'preview_id': plan['preview_id'], 'request_id': 'picker-lifetime'}, headers=headers)
        assert started.status_code == 200, started.text
        if cancel:
            assert started.json()['state'] == 'CANCELLED_SELECTION'
        else:
            for _ in range(500):
                response = await client.get(f"/api/v1/photo-exports/folder/status/{started.json()['export_id']}")
                status = response.json()
                if status['state'] != 'RUNNING':
                    break
                await asyncio.sleep(.01)
            assert status['state'] == 'COMPLETED', status
            assert (next(parent.iterdir()) / 'library/photo.jpg').read_bytes() == expected
        await asyncio.to_thread(gc.collect)
        assert (await client.get('/search?q=test')).status_code == 200
    api_env.scenario(scenario)
