"""Selected export API, authenticated and backed by an isolated synthetic library."""
from __future__ import annotations

import asyncio
import io
import zipfile


def test_export_preview_stream_and_zip(api_env, monkeypatch):
    from datetime import datetime

    from photo_search.api import photo_export_manager

    class ExportDay(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 22)

    class NextDay(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 23)

    monkeypatch.setattr(photo_export_manager, 'datetime', ExportDay)
    original = api_env.add_photo('folder/example.jpg')
    expected = original.read_bytes()
    api_env.scan(api_env.register_source()['source_id'])
    asset_id = api_env.first_asset_id()

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        payload = {'asset_ids': [asset_id]}
        denied = await client.post('/api/v1/photo-exports/preview', json=payload)
        assert denied.status_code == 403
        preview = await client.post('/api/v1/photo-exports/preview', json=payload, headers=headers)
        assert preview.status_code == 200, preview.text
        plan = preview.json()
        assert plan['selected_count'] == plan['ready_count'] == plan['total_file_count'] == 1
        assert str(api_env.library) not in preview.text
        file = plan['files'][0]
        assert file['relative_path'] == 'library/folder/example.jpg'
        path = f"/api/v1/photo-exports/{plan['preview_id']}/files/{file['file_id']}"
        response = await client.get(path)
        assert response.status_code == 200
        assert response.content == expected
        assert int(response.headers['content-length']) == len(expected)
        assert (await client.get(path + 'wrong')).status_code == 404
        started = await client.post(f"/api/v1/photo-exports/{plan['preview_id']}/zip", json={'request_id':'request-1'}, headers=headers)
        assert started.status_code == 202, started.text
        export_id = started.json()['export_id']
        duplicate = await client.post(f"/api/v1/photo-exports/{plan['preview_id']}/zip", json={'request_id':'request-1'}, headers=headers)
        assert duplicate.json()['export_id'] == export_id
        for _ in range(200):
            status = (await client.get(f'/api/v1/photo-exports/zip/{export_id}')).json()
            if status['state'] != 'RUNNING':
                break
            await asyncio.sleep(.01)
        assert status['state'] == 'READY', status
        monkeypatch.setattr(photo_export_manager, 'datetime', NextDay)
        download = await client.get(f'/api/v1/photo-exports/zip/{export_id}/download')
        assert download.status_code == 200
        assert download.headers['cache-control'] == 'no-store'
        assert download.headers['content-disposition'] == 'attachment; filename=\"2026-12-22.zip\"'
        with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
            assert archive.namelist() == ['library/folder/example.jpg']
            assert archive.read(archive.namelist()[0]) == expected
            assert archive.getinfo(archive.namelist()[0]).compress_type == zipfile.ZIP_STORED
        assert (await client.get(f'/api/v1/photo-exports/zip/{export_id}/download')).content == download.content
        cancelled = await client.post(f'/api/v1/photo-exports/zip/{export_id}/cancel', headers=headers)
        assert cancelled.json()['state'] == 'CANCELLED'
        assert (await client.get(f'/api/v1/photo-exports/zip/{export_id}/download')).status_code == 409
    api_env.scenario(scenario)


def test_invalid_ids_and_session_isolation(api_env):
    from photo_search.api.session import Session

    api_env.add_photo('x.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    asset_id = api_env.first_asset_id()

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        for ids in ([], [True], [asset_id, asset_id], [2**63], list(range(1, 502))):
            result = await client.post('/api/v1/photo-exports/preview', json={'asset_ids': ids}, headers=headers)
            assert result.status_code == 422
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset_id]}, headers=headers)).json()
        foreign = Session('foreign-session', 'foreign-csrf', 1)
        api_env.context.sessions._sessions[foreign.session_id] = foreign
        async with api_env.client() as other:
            other.cookies.set('ps_session', foreign.session_id, domain='127.0.0.1')
            file_id = plan['files'][0]['file_id']
            result = await other.get(f"/api/v1/photo-exports/{plan['preview_id']}/files/{file_id}")
            assert result.status_code == 404
    api_env.scenario(scenario)


def test_zip_changed_content_fails_and_removes_partial(api_env):
    import os

    original = api_env.add_photo('changing.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    asset_id = api_env.first_asset_id()

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        preview = await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset_id]}, headers=headers)
        assert preview.status_code == 200
        plan = preview.json()
        before = original.stat()
        payload = original.read_bytes()
        original.write_bytes(bytes([payload[0] ^ 1]) + payload[1:])
        os.utime(original, ns=(before.st_atime_ns, before.st_mtime_ns))
        started = await client.post(f"/api/v1/photo-exports/{plan['preview_id']}/zip", json={'request_id':'changed'}, headers=headers)
        assert started.status_code == 202
        export_id = started.json()['export_id']
        for _ in range(200):
            status = (await client.get(f'/api/v1/photo-exports/zip/{export_id}')).json()
            if status['state'] != 'RUNNING':
                break
            await asyncio.sleep(.01)
        assert status['state'] == 'FAILED'
        assert (await client.get(f'/api/v1/photo-exports/zip/{export_id}/download')).status_code == 409
        assert list((api_env.data_root / 'runtime' / 'photo-exports').glob('*.zip')) == []
    api_env.scenario(scenario)


def test_zip_refuses_insufficient_space(api_env, monkeypatch):
    from collections import namedtuple

    from photo_search.api import photo_export_manager

    api_env.add_photo('x.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    asset_id = api_env.first_asset_id()
    monkeypatch.setattr(photo_export_manager.shutil, 'disk_usage', lambda _: namedtuple('Usage', 'total used free')(1, 1, 0))

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset_id]}, headers=headers)).json()
        result = await client.post(f"/api/v1/photo-exports/{plan['preview_id']}/zip", json={'request_id':'no-space'}, headers=headers)
        assert result.status_code == 409
        assert list((api_env.data_root / 'runtime' / 'photo-exports').glob('*.zip')) == []
    api_env.scenario(scenario)


def test_export_apple_pair_and_reject_changed_still(api_env, monkeypatch, tmp_path):
    import os

    from photo_search.media import live_photo as media_live
    from photo_search.refresh import live_photo

    still = api_env.library / 'apple.jpg'
    motion = api_env.library / 'apple.MOV'
    still.write_bytes(b'still image')
    motion.write_bytes(b'motion clip')
    source_id = api_env.register_source()['source_id']
    api_env.scan(source_id)
    runtime = tmp_path / 'ffmpeg'
    runtime.mkdir()
    (runtime / 'ffprobe.exe').touch()
    monkeypatch.setattr(live_photo, 'runtime_directory', lambda: runtime)
    monkeypatch.setattr(media_live, 'apple_still_identifier', lambda path: 'match-id')
    monkeypatch.setattr(media_live, 'probe_apple_motion_identifier', lambda *args, **kwargs: 'match-id')
    assert live_photo.discover_apple_pairs(api_env.service.catalog, scopes=[source_id], build=True,
                                         cancel_check=None, pause_control=None)['ready'] == 1
    asset_id = api_env.first_asset_id()

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        response = await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset_id]}, headers=headers)
        plan = response.json()
        assert plan['companion_count'] == 1 and plan['total_file_count'] == 2
        assert {file['relative_path'] for file in plan['files']} == {'library/apple.jpg', 'library/apple.MOV'}
        original = next(file for file in plan['files'] if file['kind'] == 'original')
        companion = next(file for file in plan['files'] if file['kind'] == 'apple_motion')
        assert 'still_location_id' not in companion and len(companion['pair_identity']) == 64
        prefix = f"/api/v1/photo-exports/{plan['preview_id']}/files/"
        assert (await client.get(prefix + original['file_id'])).content == b'still image'
        assert (await client.get(prefix + companion['file_id'])).content == b'motion clip'
        with api_env.service.catalog.write() as connection:
            connection.execute('UPDATE asset_live_photo_pairs SET motion_revision=?', ('f' * 64,))
        assert (await client.get(prefix + companion['file_id'])).status_code == 409
        with api_env.service.catalog.write() as connection:
            import hashlib
            connection.execute('UPDATE asset_live_photo_pairs SET motion_revision=?', (hashlib.sha256(b'motion clip').hexdigest(),))
        observation = still.stat()
        still.write_bytes(b'other image')
        os.utime(still, ns=(observation.st_atime_ns, observation.st_mtime_ns))
        assert (await client.get(prefix + companion['file_id'])).status_code == 409
    api_env.scenario(scenario)


def test_export_google_motion_keeps_full_original(api_env):
    payload = b'JPEG-prefix' + b'0123456789'
    (api_env.library / 'motion.jpg').write_bytes(payload)
    source_id = api_env.register_source()['source_id']
    api_env.scan(source_id)
    catalog = api_env.service.catalog
    row = catalog.read_one('SELECT l.*, a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id')
    with catalog.write() as conn:
        conn.execute(
            "INSERT INTO asset_live_photo_pairs(still_location_id,still_asset_id,still_revision,still_size,still_mtime_ns,"
            "parser_version,status,pair_format,motion_source_id,motion_relative_path,motion_size,motion_mtime_ns,"
            "motion_offset,motion_length,motion_mime) VALUES(?,?,?,?,?,2,'READY','GOOGLE_1',?,?,?,?,11,10,'video/mp4')",
            (row['location_id'], row['asset_id'], row['sha256'], row['size'], row['mtime_ns'],
             row['source_id'], row['relative_path'], row['size'], row['mtime_ns']),
        )

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[int(row['asset_id'])]}, headers=api_env.post_headers(csrf))).json()
        assert plan['total_file_count'] == 1 and plan['companion_count'] == 0
        response = await client.get(f"/api/v1/photo-exports/{plan['preview_id']}/files/{plan['files'][0]['file_id']}")
        assert response.content == payload
    api_env.scenario(scenario)


def test_cancel_zip_removes_incomplete_archive(api_env, monkeypatch):
    import threading

    from photo_search.api import photo_export_manager

    api_env.add_photo('cancel.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    asset_id = api_env.first_asset_id()
    entered, release = threading.Event(), threading.Event()
    original = photo_export_manager.verified_controlled_chunks

    def paused(location, digest, cancel_check=None):
        entered.set()
        release.wait(5)
        yield from original(location, digest, cancel_check)

    monkeypatch.setattr(photo_export_manager, 'verified_controlled_chunks', paused)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset_id]}, headers=headers)).json()
        started = await client.post(f"/api/v1/photo-exports/{plan['preview_id']}/zip", json={'request_id':'cancel-me'}, headers=headers)
        export_id = started.json()['export_id']
        assert await asyncio.to_thread(entered.wait, 5)
        await client.post(f'/api/v1/photo-exports/zip/{export_id}/cancel', headers=headers)
        release.set()
        for _ in range(200):
            status = (await client.get(f'/api/v1/photo-exports/zip/{export_id}')).json()
            if status['state'] != 'RUNNING':
                break
            await asyncio.sleep(.01)
        assert status['state'] == 'CANCELLED'
        assert list((api_env.data_root / 'runtime' / 'photo-exports').glob('*.zip')) == []
    try:
        api_env.scenario(scenario)
    finally:
        release.set()


def test_manager_serializes_file_streams_and_zip(tmp_path):
    import pytest

    from photo_search.api.errors import ApiError
    from photo_search.api.photo_export_manager import ExportManager

    manager = ExportManager(tmp_path, tmp_path / 'unused.sqlite')
    plan_id, _ = manager.add('owner', {'files':[{'size':1}]})
    token = manager.begin_file()
    with pytest.raises(ApiError):
        manager.begin_file()
    with pytest.raises(ApiError):
        manager.start_zip('owner', plan_id, 'request')
    manager.end_file(token)
    second = manager.begin_file()
    manager.end_file(second)
    assert manager.close()


def test_mixed_originals_export_without_catalog_writes(api_env):
    api_env.add_photo('照片/one.jpg')
    (api_env.library / 'movie.mp4').write_bytes(b'original mp4 bytes')
    (api_env.library / 'sample.CR2').write_bytes(b'original raw bytes')
    api_env.scan(api_env.register_source('家庭')['source_id'])
    rows = api_env.service.catalog.read_all(
        'SELECT l.asset_id,l.relative_path FROM file_locations l ORDER BY l.asset_id'
    )
    paths = {str(row['relative_path']).replace('\\', '/'): int(row['asset_id']) for row in rows}
    assert {'照片/one.jpg', 'movie.mp4', 'sample.CR2'} <= set(paths)
    before = [tuple(row) for row in api_env.service.catalog.read_all('SELECT * FROM metadata ORDER BY key')]

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids': list(paths.values())}, headers=headers)).json()
        assert plan['ready_count'] == 3
        for file in plan['files']:
            result = await client.get(f"/api/v1/photo-exports/{plan['preview_id']}/files/{file['file_id']}")
            relative = file['relative_path'].split('/', 1)[1]
            assert result.content == (api_env.library / relative).read_bytes()
    api_env.scenario(scenario)
    after = [tuple(row) for row in api_env.service.catalog.read_all('SELECT * FROM metadata ORDER BY key')]
    assert before == after


def test_ready_zip_expires_automatically(api_env, monkeypatch):
    from photo_search.api import photo_export_manager

    monkeypatch.setattr(photo_export_manager, 'TTL', 0.08)
    api_env.add_photo('expire.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    asset_id = api_env.first_asset_id()

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset_id]}, headers=headers)).json()
        response = await client.post(f"/api/v1/photo-exports/{plan['preview_id']}/zip", json={'request_id':'expire'}, headers=headers)
        export_id = response.json()['export_id']
        for _ in range(200):
            status = await client.get(f'/api/v1/photo-exports/zip/{export_id}')
            if status.status_code == 200 and status.json()['state'] == 'READY':
                break
            await asyncio.sleep(.005)
        assert status.status_code == 200 and status.json()['state'] == 'READY'
        await asyncio.sleep(.15)
        assert (await client.get(f'/api/v1/photo-exports/zip/{export_id}/download')).status_code == 404
        assert list((api_env.data_root / 'runtime' / 'photo-exports').glob('*.zip')) == []
    api_env.scenario(scenario)


def test_transfer_refreshes_plan_idle_expiry(tmp_path, monkeypatch):
    from photo_search.api import photo_export_manager
    from photo_search.api.photo_export_manager import ExportManager

    now = [100.0]
    monkeypatch.setattr(photo_export_manager.time, 'monotonic', lambda: now[0])
    manager = ExportManager(tmp_path, tmp_path / 'unused.sqlite')
    key, _ = manager.add('owner', {'files': []})
    now[0] += photo_export_manager.TTL - 1
    manager.touch_plan('owner', key)
    now[0] += photo_export_manager.TTL - 1
    assert manager.plan('owner', key) == {'files': []}
    assert manager.close()


def test_recovery_skips_deleted_id_and_checks_each_file_with_one_query(api_env):
    from photo_search.photo_export import create_plan, current_file

    api_env.add_photo('query.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    asset_id = api_env.first_asset_id()
    catalog = api_env.service.catalog
    plan = create_plan(catalog, [asset_id])
    statements = []
    catalog.connection.set_trace_callback(statements.append)
    try:
        current_file(catalog, plan['files'][0])
    finally:
        catalog.connection.set_trace_callback(None)
    assert len(statements) == 1

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        ids = [asset_id, asset_id + 99999]
        assert (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':ids}, headers=headers)).status_code == 422
        result = await client.post('/api/v1/photo-exports/preview', json={'asset_ids':ids, 'recovery':True}, headers=headers)
        assert result.status_code == 200
        assert result.json()['ready_count'] == 1 and result.json()['skipped_count'] == 1
        assert result.json()['skipped'][0]['reason'] == 'ASSET_NOT_FOUND'
    api_env.scenario(scenario)


def test_download_lease_survives_expiry_and_cleans_on_release(tmp_path):
    import threading

    import pytest

    from photo_search.api.errors import ApiError
    from photo_search.api.photo_export_manager import ExportManager

    manager = ExportManager(tmp_path, tmp_path / 'unused.sqlite')
    archive = tmp_path / 'archive.zip'
    archive.write_bytes(b'zip')
    manager.jobs['one'] = {'export_id':'one', 'owner':'owner', 'state':'READY', 'path':archive,
                           'updated':0.0, 'downloads':0, 'cleanup_pending':False,
                           'cancel':threading.Event()}
    # Avoid idle pruning before the explicit expiry in this isolated lease test.
    manager.jobs['one']['updated'] = __import__('time').monotonic()
    assert manager.acquire_download('owner', 'one') == archive
    manager._expire('one')
    assert archive.exists()
    with pytest.raises(ApiError):
        manager.acquire_download('owner', 'one')
    manager.release_download('one')
    assert not archive.exists()
    assert manager.close()


def test_cleanup_failure_keeps_terminal_state_for_retry(tmp_path, monkeypatch):
    import threading
    import time
    from pathlib import Path

    from photo_search.api.photo_export_manager import ExportManager

    manager = ExportManager(tmp_path, tmp_path / 'unused.sqlite')
    archive = tmp_path / 'archive.zip'
    archive.write_bytes(b'zip')
    job = {'export_id':'one', 'owner':'owner', 'state':'READY', 'path':archive,
           'updated':time.monotonic(), 'downloads':0, 'cleanup_pending':False,
           'cancel':threading.Event()}
    manager.jobs['one'] = job
    real_unlink = Path.unlink
    def refuse(path, *args, **kwargs):
        if path == archive:
            raise PermissionError('locked')
        return real_unlink(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'unlink', refuse)
        manager.cancel('owner', 'one')
        assert job['state'] == 'CANCELLED' and job['cleanup_pending']
        assert archive.exists()
        if 'cleanup_timer' in job:
            job.pop('cleanup_timer').cancel()
    manager._retry_cleanup('one')
    assert not archive.exists() and not job['cleanup_pending']
    assert manager.close()


def test_failed_zip_reports_failure_even_when_cleanup_is_temporarily_blocked(api_env, monkeypatch):
    import os
    from pathlib import Path

    original = api_env.add_photo('failure.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    asset_id = api_env.first_asset_id()
    real_unlink = Path.unlink

    def blocked(path, *args, **kwargs):
        if path.name.startswith('ps-export-') and path.suffix == '.zip':
            raise PermissionError('temporarily locked')
        return real_unlink(path, *args, **kwargs)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        plan = (await client.post('/api/v1/photo-exports/preview', json={'asset_ids':[asset_id]}, headers=headers)).json()
        info = original.stat()
        data = original.read_bytes()
        original.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        os.utime(original, ns=(info.st_atime_ns, info.st_mtime_ns))
        with monkeypatch.context() as patch:
            patch.setattr(Path, 'unlink', blocked)
            response = await client.post(f"/api/v1/photo-exports/{plan['preview_id']}/zip", json={'request_id':'cleanup-failure'}, headers=headers)
            export_id = response.json()['export_id']
            for _ in range(200):
                status = (await client.get(f'/api/v1/photo-exports/zip/{export_id}')).json()
                if status['state'] != 'RUNNING':
                    break
                await asyncio.sleep(.01)
            assert status['state'] == 'FAILED'
            manager = api_env.context._photo_export_manager
            job = manager.jobs[export_id]
            assert job['cleanup_pending']
            if 'cleanup_timer' in job:
                job.pop('cleanup_timer').cancel()
        manager._retry_cleanup(export_id)
        assert not job['path'].exists()
    api_env.scenario(scenario)


def test_zip_idempotent_retry_survives_preview_expiry(tmp_path):
    import threading
    import time

    from photo_search.api.photo_export_manager import TTL, ExportManager

    manager = ExportManager(tmp_path, tmp_path / 'unused.sqlite')
    plan_id, _ = manager.add('owner', {'files': []})
    manager.plans[plan_id]['last_used'] = time.monotonic() - TTL - 1
    archive = tmp_path / 'ready.zip'
    archive.write_bytes(b'zip')
    job = {'export_id':'zip', 'owner':'owner', 'preview_id':plan_id, 'request_id':'same',
           'state':'READY', 'path':archive, 'updated':time.monotonic(), 'downloads':0,
           'cleanup_pending':False, 'cancel':threading.Event()}
    manager.jobs['zip'] = job
    assert manager.start_zip('owner', plan_id, 'same') is job
    assert manager.close()
