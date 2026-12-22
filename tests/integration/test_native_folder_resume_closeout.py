"""Windows resume compatibility on isolated synthetic photo libraries."""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows native folder export')


async def _wait(client, key):
    for _ in range(500):
        response = await client.get(f'/api/v1/photo-exports/folder/status/{key}')
        assert response.status_code == 200, response.text
        status = response.json()
        if status['state'] != 'RUNNING':
            return status
        await asyncio.sleep(.01)
    raise AssertionError('folder task did not finish')


async def _start(client, headers, ids, request_id):
    response = await client.post('/api/v1/photo-exports/preview', json={'asset_ids': ids}, headers=headers)
    assert response.status_code == 200, response.text
    response = await client.post('/api/v1/photo-exports/folder/start',
                                 json={'preview_id': response.json()['preview_id'], 'request_id': request_id},
                                 headers=headers)
    assert response.status_code == 200, response.text
    return await _wait(client, response.json()['export_id'])


async def _resume(client, headers, request_id, **extra):
    response = await client.post('/api/v1/photo-exports/folder/resume',
                                 json={'request_id': request_id} | extra, headers=headers)
    assert response.status_code == 200, response.text
    return await _wait(client, response.json()['export_id'])


def _manifest(root):
    return json.loads((root / 'photo-export-manifest.json').read_text(encoding='utf-8'))


def test_resume_after_source_rename_preserves_v1_paths_and_completed_file(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_files, native_export_picker

    parent = tmp_path / 'destination'
    parent.mkdir()
    api_env.add_photo('album/first.jpg', color=(255, 0, 0))
    api_env.add_photo('album/second.jpg', color=(0, 255, 0))
    source = api_env.register_source('原图库')['source_id']
    api_env.scan(source)
    ids = [int(row[0]) for row in api_env.service.catalog.read_all('SELECT asset_id FROM assets ORDER BY asset_id')]
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))
    original_publish = native_export_files.publish_new
    def fail_second(root, relative, chunks, **kwargs):
        if relative.endswith('second.jpg'):
            raise PermissionError('synthetic interruption')
        return original_publish(root, relative, chunks, **kwargs)

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        with monkeypatch.context() as patch:
            patch.setattr(native_export_files, 'publish_new', fail_second)
            result = await _start(client, headers, ids, 'rename-start')
            assert result['state'] == 'PAUSED', result
        root = next(parent.iterdir())
        saved = _manifest(root)
        assert saved['format_version'] == 1
        done = next(file for file in saved['files'] if file['state'] == 'COMPLETE')
        incomplete = next(file for file in saved['files'] if file['state'] != 'COMPLETE')
        previous = root / done['relative_path']
        before = previous.stat().st_mtime_ns
        with api_env.service.catalog.write() as connection:
            connection.execute('UPDATE source_roots SET display_name=? WHERE source_id=?', ('新图库', source))
        assert api_env.context._photo_export_manager.close()
        api_env.context._photo_export_manager = None
        picked['path'] = root
        result = await _resume(client, headers, 'rename-resume')
        assert result['state'] == 'COMPLETED', result
        assert previous.stat().st_mtime_ns == before
        assert (root / incomplete['relative_path']).is_file()
        assert {file['relative_path'] for file in _manifest(root)['files']} == {file['relative_path'] for file in saved['files']}
        assert not (root / '新图库').exists()
        assert not list(root.rglob('* (2).*'))
    api_env.scenario(scenario)


@pytest.mark.parametrize('missing', ['original', 'apple_motion'])
def test_resume_restores_only_missing_live_photo_part(api_env, monkeypatch, tmp_path, missing):
    from photo_search import native_export_picker
    from photo_search.api import native_folder_export
    from photo_search.media import live_photo as media_live
    from photo_search.refresh import live_photo

    parent = tmp_path / 'destination'
    parent.mkdir()
    (api_env.library / 'live.jpg').write_bytes(b'still image')
    (api_env.library / 'live.MOV').write_bytes(b'motion clip')
    source = api_env.register_source()['source_id']
    api_env.scan(source)
    runtime = tmp_path / 'ffmpeg'
    runtime.mkdir()
    (runtime / 'ffprobe.exe').touch()
    monkeypatch.setattr(live_photo, 'runtime_directory', lambda: runtime)
    monkeypatch.setattr(media_live, 'apple_still_identifier', lambda path: 'match-id')
    monkeypatch.setattr(media_live, 'probe_apple_motion_identifier', lambda *args, **kwargs: 'match-id')
    assert live_photo.discover_apple_pairs(api_env.service.catalog, scopes=[source], build=True, pause_control=None, cancel_check=None)['ready'] == 1
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'live-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        saved = _manifest(root)
        missing_file = next(file for file in saved['files'] if file['kind'] == missing)
        other_file = next(file for file in saved['files'] if file['kind'] != missing)
        target, other = root / missing_file['relative_path'], root / other_file['relative_path']
        data, before = target.read_bytes(), other.stat().st_mtime_ns
        target.unlink()
        picked['path'] = root
        actual_chunks = native_folder_export.verified_controlled_chunks
        read_hashes = []
        def track_reads(location, sha256, *args):
            read_hashes.append(sha256)
            return actual_chunks(location, sha256, *args)
        monkeypatch.setattr(native_folder_export, 'verified_controlled_chunks', track_reads)
        status = await _resume(client, headers, 'live-missing')
        assert read_hashes == [missing_file['sha256']]
        assert status['state'] == 'COMPLETED', status
        assert hashlib.sha256(target.read_bytes()).hexdigest() == hashlib.sha256(data).hexdigest() == missing_file['sha256']
        assert other.stat().st_mtime_ns == before
        assert [file['relative_path'] for file in _manifest(root)['files']] == [file['relative_path'] for file in saved['files']]
        assert not list(root.rglob('* (2).*'))
    api_env.scenario(scenario)


@pytest.mark.parametrize('failure', ['offline', 'changed'])
def test_missing_target_skips_unavailable_or_changed_source_then_recovers(api_env, monkeypatch, tmp_path, failure):
    from photo_search import native_export_picker

    parent = tmp_path / 'destination'
    parent.mkdir()
    original = api_env.add_photo('folder/photo.jpg')
    source = api_env.register_source()['source_id']
    api_env.scan(source)
    asset = api_env.first_asset_id()
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [asset], 'source-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        file = _manifest(root)['files'][0]
        target = root / file['relative_path']
        target.unlink()
        picked['path'] = root
        with api_env.service.catalog.write() as connection:
            if failure == 'offline':
                connection.execute("UPDATE source_roots SET status='OFFLINE' WHERE source_id=?", (source,))
            else:
                connection.execute('UPDATE assets SET sha256=? WHERE asset_id=?', ('a' * 64, asset))
        status = await _resume(client, headers, 'source-unavailable')
        assert status['state'] == 'PARTIAL' and status['completed_files'] == 0, status
        saved = _manifest(root)
        assert saved['files'][0]['state'] == 'SKIPPED'
        assert saved['skipped'][0]['reason'] == ('SOURCE_UNAVAILABLE' if failure == 'offline' else 'IDENTITY_CHANGED')
        assert 'target_size' not in saved['files'][0] and 'target_mtime_ns' not in saved['files'][0]
        assert not target.exists()
        with api_env.service.catalog.write() as connection:
            if failure == 'offline':
                connection.execute("UPDATE source_roots SET status='ONLINE' WHERE source_id=?", (source,))
            else:
                connection.execute('UPDATE assets SET sha256=? WHERE asset_id=?', (file['sha256'], asset))
        status = await _resume(client, headers, 'source-restored')
        assert status['state'] == 'COMPLETED', status
        assert target.read_bytes() == original.read_bytes()
    api_env.scenario(scenario)


@pytest.mark.parametrize('replacement', ['modified', 'replaced', 'directory', 'junction'])
def test_resume_never_overwrites_existing_user_target(api_env, monkeypatch, tmp_path, replacement):
    import subprocess

    from photo_search import native_export_picker

    parent = tmp_path / 'destination'
    parent.mkdir()
    original = api_env.add_photo('photo.jpg')
    source = api_env.register_source()['source_id']
    api_env.scan(source)
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'protect-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        target = root / _manifest(root)['files'][0]['relative_path']
        if replacement == 'modified':
            target.write_bytes(b'user edited original')
        elif replacement == 'replaced':
            target.unlink()
            target.write_bytes(b'user replaced original')
        else:
            target.unlink()
            if replacement == 'directory':
                target.mkdir()
                (target / 'keep.txt').write_bytes(b'keep')
            else:
                outside = tmp_path / 'outside'
                outside.mkdir()
                (outside / 'keep.txt').write_bytes(b'keep')
                result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(target), str(outside)],
                                        capture_output=True, text=True, check=False)
                assert result.returncode == 0, result.stderr
        picked['path'] = root
        status = await _resume(client, headers, 'protect-conflict')
        assert status['state'] == 'PARTIAL', status
        assert _manifest(root)['files'][0]['state'] == 'CONFLICT'
        if replacement in ('modified', 'replaced'):
            expected = b'user edited original' if replacement == 'modified' else b'user replaced original'
            assert target.read_bytes() == expected
        else:
            assert (target / 'keep.txt').read_bytes() == b'keep'
        status = await _resume(client, headers, 'protect-copy', copy_conflicts=True)
        assert status['state'] == 'COMPLETED', status
        assert (target.parent / 'photo (2).jpg').read_bytes() == original.read_bytes()
        if replacement in ('modified', 'replaced'):
            assert target.read_bytes() == expected
        else:
            assert (target / 'keep.txt').read_bytes() == b'keep'
    api_env.scenario(scenario)


def test_resume_recreates_missing_parent_directory(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_picker

    parent = tmp_path / 'destination'
    parent.mkdir()
    original = api_env.add_photo('nested/photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'parent-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        target = root / _manifest(root)['files'][0]['relative_path']
        target.unlink()
        target.parent.rmdir()
        picked['path'] = root
        status = await _resume(client, headers, 'parent-missing')
        assert status['state'] == 'COMPLETED', status
        assert target.read_bytes() == original.read_bytes()
    api_env.scenario(scenario)


def test_resume_missing_target_detects_changed_source_content(api_env, monkeypatch, tmp_path):
    import os

    from photo_search import native_export_picker

    parent = tmp_path / 'destination'
    parent.mkdir()
    original = api_env.add_photo('photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'hash-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        target = root / _manifest(root)['files'][0]['relative_path']
        target.unlink()
        old = original.read_bytes()
        before = original.stat()
        original.write_bytes(bytes([old[0] ^ 1]) + old[1:])
        os.utime(original, ns=(before.st_atime_ns, before.st_mtime_ns))
        picked['path'] = root
        status = await _resume(client, headers, 'hash-changed')
        assert status['state'] == 'PARTIAL', status
        saved = _manifest(root)
        assert saved['files'][0]['state'] == 'SKIPPED'
        assert saved['skipped'][0]['reason'] == 'IDENTITY_CHANGED'
        assert saved['files'][0]['restore_missing'] is True
        assert not target.exists()
        assert not list(root.rglob('*.partial'))
        assert api_env.context._photo_export_manager.close()
        api_env.context._photo_export_manager = None
        status = await _resume(client, headers, 'hash-changed-again')
        assert status['state'] == 'PARTIAL', status
        assert _manifest(root)['files'][0]['state'] == 'SKIPPED'
        assert _manifest(root)['skipped'][0]['reason'] == 'IDENTITY_CHANGED'
        original.write_bytes(old)
        os.utime(original, ns=(before.st_atime_ns, before.st_mtime_ns))
        status = await _resume(client, headers, 'hash-restored')
        assert status['state'] == 'COMPLETED', status
        assert target.read_bytes() == old
        assert 'restore_missing' not in _manifest(root)['files'][0]
    api_env.scenario(scenario)


def test_resume_preserves_path_after_duplicate_source_disambiguation_changes(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_picker

    parent = tmp_path / 'destination'
    parent.mkdir()
    api_env.add_photo('photo.jpg')
    source = api_env.register_source('同名图库')['source_id']
    other_root = tmp_path / 'other-source'
    other_root.mkdir()
    other = api_env.register_source('同名图库', path=other_root)['source_id']
    api_env.scan(source)
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'duplicate-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        saved = _manifest(root)['files'][0]
        assert saved['relative_path'].startswith(f'同名图库 ({source})/')
        target = root / saved['relative_path']
        before = target.stat().st_mtime_ns
        with api_env.service.catalog.write() as connection:
            connection.execute('UPDATE source_roots SET display_name=? WHERE source_id=?', ('其他图库', other))
        picked['path'] = root
        status = await _resume(client, headers, 'duplicate-resume')
        assert status['state'] == 'COMPLETED', status
        assert target.stat().st_mtime_ns == before
        assert _manifest(root)['files'][0]['relative_path'] == saved['relative_path']
        assert not (root / '同名图库').exists()
    api_env.scenario(scenario)


def test_missing_target_created_by_user_during_resume_is_never_overwritten(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_files, native_export_picker

    parent = tmp_path / 'destination'
    parent.mkdir()
    api_env.add_photo('photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))
    real_publish = native_export_files.publish_new

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'race-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        target = root / _manifest(root)['files'][0]['relative_path']
        target.unlink()
        picked['path'] = root
        def create_conflict(destination, relative, chunks, **kwargs):
            if relative.endswith('photo.jpg'):
                target.write_bytes(b'user file appeared')
            return real_publish(destination, relative, chunks, **kwargs)
        with monkeypatch.context() as patch:
            patch.setattr(native_export_files, 'publish_new', create_conflict)
            status = await _resume(client, headers, 'race-resume')
        assert status['state'] == 'PARTIAL', status
        assert _manifest(root)['files'][0]['state'] == 'CONFLICT'
        assert target.read_bytes() == b'user file appeared'
    api_env.scenario(scenario)


def test_unreadable_target_is_conflict_not_missing(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_picker
    from photo_search.api import native_folder_export

    parent = tmp_path / 'destination'
    parent.mkdir()
    api_env.add_photo('photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'denied-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        target = root / _manifest(root)['files'][0]['relative_path']
        original = target.read_bytes()
        picked['path'] = root
        with monkeypatch.context() as patch:
            patch.setattr(native_folder_export, '_observed', lambda *args, **kwargs: (_ for _ in ()).throw(PermissionError('denied')))
            status = await _resume(client, headers, 'denied-resume')
        assert status['state'] == 'PARTIAL', status
        assert _manifest(root)['files'][0]['state'] == 'CONFLICT'
        assert target.read_bytes() == original
    api_env.scenario(scenario)


def test_source_disappears_after_planning_and_retries(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_picker
    from photo_search.api import native_folder_export

    parent = tmp_path / 'destination'
    parent.mkdir()
    api_env.add_photo('photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'disappear-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        target = root / _manifest(root)['files'][0]['relative_path']
        target.unlink()
        picked['path'] = root
        def fail_source(*args, **kwargs):
            raise FileNotFoundError('synthetic source disappeared')
        with monkeypatch.context() as patch:
            patch.setattr(native_folder_export, 'current_file', fail_source)
            status = await _resume(client, headers, 'disappear-resume')
        assert status['state'] == 'PARTIAL', status
        saved = _manifest(root)
        assert saved['files'][0]['state'] == 'SKIPPED'
        assert saved['skipped'][0]['reason'] == 'SOURCE_UNAVAILABLE'
        assert not target.exists()
        assert (await _resume(client, headers, 'disappear-restored'))['state'] == 'COMPLETED'
        assert target.is_file()
    api_env.scenario(scenario)


def test_resume_written_target_when_manifest_commit_failed_and_source_offline(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_picker
    from photo_search.api import native_folder_export

    parent = tmp_path / 'destination'
    parent.mkdir()
    original = api_env.add_photo('photo.jpg')
    source = api_env.register_source()['source_id']
    api_env.scan(source)
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))
    real_save = native_folder_export._save

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'write-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        target = root / _manifest(root)['files'][0]['relative_path']
        target.unlink()
        picked['path'] = root
        def fail_completed(root_path, identity, manifest, job):
            if any(file['state'] == 'COMPLETE' for file in manifest['files']):
                raise OSError('synthetic manifest commit failure')
            return real_save(root_path, identity, manifest, job)
        with monkeypatch.context() as patch:
            patch.setattr(native_folder_export, '_save', fail_completed)
            status = await _resume(client, headers, 'write-crash')
        assert status['state'] == 'FAILED', status
        assert target.read_bytes() == original.read_bytes()
        assert _manifest(root)['files'][0]['state'] == 'WRITING'
        before = target.stat().st_mtime_ns
        assert api_env.context._photo_export_manager.close()
        api_env.context._photo_export_manager = None
        with api_env.service.catalog.write() as connection:
            connection.execute("UPDATE source_roots SET status='OFFLINE' WHERE source_id=?", (source,))
        status = await _resume(client, headers, 'write-offline')
        assert status['state'] == 'PARTIAL' and status['completed_files'] == 1, status
        assert _manifest(root)['files'][0]['state'] == 'COMPLETE'
        with api_env.service.catalog.write() as connection:
            connection.execute("UPDATE source_roots SET status='ONLINE' WHERE source_id=?", (source,))
        status = await _resume(client, headers, 'write-online')
        assert status['state'] == 'COMPLETED', status
        assert target.stat().st_mtime_ns == before
        assert not list(root.rglob('* (2).*'))
    api_env.scenario(scenario)


def test_destination_failure_is_not_reported_as_source_change(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_files, native_export_picker

    parent = tmp_path / 'destination'
    parent.mkdir()
    api_env.add_photo('photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))
    real_publish = native_export_files.publish_new

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'destination-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        target = root / _manifest(root)['files'][0]['relative_path']
        target.unlink()
        picked['path'] = root
        def fail_target(root_path, relative, chunks, **kwargs):
            if relative.endswith('photo.jpg'):
                raise ValueError('destination identity changed')
            return real_publish(root_path, relative, chunks, **kwargs)
        with monkeypatch.context() as patch:
            patch.setattr(native_export_files, 'publish_new', fail_target)
            status = await _resume(client, headers, 'destination-changed')
        assert status['state'] == 'PARTIAL', status
        saved = _manifest(root)
        assert saved['files'][0]['state'] == 'FAILED'
        assert saved['files'][0]['reason'] == '目标目录身份或目标路径已变化'
        assert not saved['skipped']
        assert not target.exists()
    api_env.scenario(scenario)


def test_missing_recovery_pause_restart_keeps_source_failure_classification(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_files, native_export_picker
    from photo_search.api import native_folder_export

    parent = tmp_path / 'destination'
    parent.mkdir()
    api_env.add_photo('photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))
    real_publish = native_export_files.publish_new

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'pause-recovery-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        target = root / _manifest(root)['files'][0]['relative_path']
        target.unlink()
        picked['path'] = root
        def interrupt(root_path, relative, chunks, **kwargs):
            if relative.endswith('photo.jpg'):
                raise InterruptedError('synthetic pause')
            return real_publish(root_path, relative, chunks, **kwargs)
        with monkeypatch.context() as patch:
            patch.setattr(native_export_files, 'publish_new', interrupt)
            await _resume(client, headers, 'pause-recovery-interrupt')
        saved = _manifest(root)
        assert saved['files'][0]['state'] == 'PENDING'
        assert saved['files'][0]['restore_missing'] is True
        assert api_env.context._photo_export_manager.close()
        api_env.context._photo_export_manager = None
        def fail_source(*args, **kwargs):
            raise ValueError('synthetic source identity changed')
        with monkeypatch.context() as patch:
            patch.setattr(native_folder_export, 'current_file', fail_source)
            status = await _resume(client, headers, 'pause-recovery-identity')
        assert status['state'] == 'PARTIAL', status
        saved = _manifest(root)
        assert saved['files'][0]['state'] == 'SKIPPED'
        assert saved['skipped'][0]['reason'] == 'IDENTITY_CHANGED'
        assert not target.exists()
        assert (await _resume(client, headers, 'pause-recovery-success'))['state'] == 'COMPLETED'
        assert target.is_file()
    api_env.scenario(scenario)


def test_source_read_error_during_copy_is_skipped_not_target_failure(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_picker
    from photo_search.api import native_folder_export

    parent = tmp_path / 'destination'
    parent.mkdir()
    api_env.add_photo('photo.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'read-error-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        target = root / _manifest(root)['files'][0]['relative_path']
        target.unlink()
        picked['path'] = root
        def broken_chunks(*args, **kwargs):
            yield b'partial bytes'
            raise OSError('synthetic source read error')
        with monkeypatch.context() as patch:
            patch.setattr(native_folder_export, 'verified_controlled_chunks', broken_chunks)
            status = await _resume(client, headers, 'read-error-resume')
        assert status['state'] == 'PARTIAL', status
        saved = _manifest(root)
        assert saved['files'][0]['state'] == 'SKIPPED'
        assert saved['skipped'][0]['reason'] == 'SOURCE_UNAVAILABLE'
        assert not target.exists()
        assert not list(root.rglob('*.partial'))
        assert (await _resume(client, headers, 'read-error-restored'))['state'] == 'COMPLETED'
    api_env.scenario(scenario)


def test_source_goes_offline_after_planning(api_env, monkeypatch, tmp_path):
    from photo_search import native_export_picker
    from photo_search.api import native_folder_export

    parent = tmp_path / 'destination'
    parent.mkdir()
    api_env.add_photo('photo.jpg')
    source = api_env.register_source()['source_id']
    api_env.scan(source)
    picked = {'path': parent}
    monkeypatch.setattr(native_export_picker, 'choose_directory',
                        lambda *, resume=False, cancel_event=None: str(picked['path']))
    real_current = native_folder_export.current_file

    async def scenario(client):
        headers = api_env.post_headers(await api_env.authenticate(client))
        assert (await _start(client, headers, [api_env.first_asset_id()], 'offline-late-start'))['state'] == 'COMPLETED'
        root = next(parent.iterdir())
        target = root / _manifest(root)['files'][0]['relative_path']
        target.unlink()
        picked['path'] = root
        def source_goes_offline(*args, **kwargs):
            with api_env.service.catalog.write() as connection:
                connection.execute("UPDATE source_roots SET status='OFFLINE' WHERE source_id=?", (source,))
            return real_current(*args, **kwargs)
        with monkeypatch.context() as patch:
            patch.setattr(native_folder_export, 'current_file', source_goes_offline)
            status = await _resume(client, headers, 'offline-late-resume')
        assert status['state'] == 'PARTIAL', status
        saved = _manifest(root)
        assert saved['files'][0]['state'] == 'SKIPPED'
        assert saved['skipped'][0]['reason'] == 'SOURCE_UNAVAILABLE'
        assert not target.exists()
        with api_env.service.catalog.write() as connection:
            connection.execute("UPDATE source_roots SET status='ONLINE' WHERE source_id=?", (source,))
        assert (await _resume(client, headers, 'offline-late-restored'))['state'] == 'COMPLETED'
        assert target.is_file()
    api_env.scenario(scenario)
