"""Windows-native no-replacement output primitives on isolated test directories."""
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows file-handle semantics')
if sys.platform == 'win32':
    from photo_search.native_export_files import publish_new


def test_publish_no_replacement_and_temp_cleanup(tmp_path):
    root = tmp_path / 'output'
    root.mkdir()
    item = root / 'child' / 'image.jpg'
    result = publish_new(root, 'child/image.jpg', iter([b'abc', b'def']))
    assert item.read_bytes() == b'abcdef' and result.st_size == 6
    with pytest.raises(OSError):
        publish_new(root, 'child/image.jpg', iter([b'replace']))
    assert item.read_bytes() == b'abcdef'
    assert list(root.rglob('*.partial')) == []


def test_cancel_does_not_publish_or_leave_partial(tmp_path):
    root = tmp_path / 'output'
    root.mkdir()
    with pytest.raises(InterruptedError):
        publish_new(root, 'image.jpg', iter([b'bytes']), cancel_check=lambda: True)
    assert not (root / 'image.jpg').exists()
    assert list(root.rglob('*.partial')) == []


def test_publication_conflict_during_transfer_keeps_other_file(tmp_path):
    root = tmp_path / 'output'
    root.mkdir()
    def chunks():
        yield b'first'
        (root / 'image.jpg').write_bytes(b'user')
        yield b'second'
    with pytest.raises(OSError):
        publish_new(root, 'image.jpg', chunks())
    assert (root / 'image.jpg').read_bytes() == b'user'
    assert list(root.rglob('*.partial')) == []


def test_manifest_update_and_secure_observation(tmp_path):
    import json

    from photo_search.native_export_files import open_existing, write_manifest

    root = tmp_path / 'output'
    root.mkdir()
    first = b'{"version":1}'
    info = write_manifest(root, first)
    snapshot = (first, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    write_manifest(root, b'{"version":2}', expected=snapshot)
    stack, stream = open_existing(root, 'photo-export-manifest.json')
    with stack:
        assert json.load(stream) == {'version': 2}
    assert not (root / 'absent').exists()
    with pytest.raises(OSError):
        open_existing(root, 'absent/missing.jpg')
    assert not (root / 'absent').exists()


def test_result_observation_matches_closed_file(tmp_path):
    root = tmp_path / 'output'
    root.mkdir()
    info = publish_new(root, 'a.jpg', iter([b'data']))
    after = (root / 'a.jpg').stat()
    assert (info.st_size, info.st_mtime_ns) == (after.st_size, after.st_mtime_ns)


def test_root_identity_change_is_refused(tmp_path):
    root = tmp_path / 'root'
    root.mkdir()
    from photo_search.native_export_files import acquire_directory

    grant = acquire_directory(root)
    identity = grant.identity
    grant.close()
    publish_new(root, 'known.jpg', [b'known'], root_identity=identity)
    root.rename(tmp_path / 'old-root')
    root.mkdir()
    with pytest.raises(ValueError, match='identity changed'):
        publish_new(root, 'file.jpg', [b'data'], root_identity=identity)
    assert not (root / 'file.jpg').exists()


def test_parent_directory_cannot_be_renamed_while_publishing(tmp_path):
    root = tmp_path / 'root'
    child = root / 'album'
    child.mkdir(parents=True)
    def chunks():
        with pytest.raises(OSError):
            child.rename(root / 'moved')
        yield b'data'
    publish_new(root, 'album/file.jpg', chunks())
    assert (child / 'file.jpg').read_bytes() == b'data'


def test_destination_junction_is_rejected(tmp_path):
    import subprocess

    root, outside = tmp_path / 'root', tmp_path / 'outside'
    root.mkdir()
    outside.mkdir()
    result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(root / 'linked'), str(outside)],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        pytest.skip('Windows junction creation unavailable in this environment')
    with pytest.raises(ValueError, match='regular directory'):
        publish_new(root, 'linked/file.jpg', [b'data'])
    assert not (outside / 'file.jpg').exists()


def test_abrupt_process_exit_discards_open_temp_file(tmp_path):
    import os
    import subprocess
    import time
    from pathlib import Path

    root = tmp_path / 'output'
    root.mkdir()
    repo = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env['PYTHONPATH'] = str(repo / 'src')
    process = subprocess.Popen([sys.executable, str(repo / 'tests/fixtures/photo_export/native_crash_child.py'), str(root)],
                               cwd=repo, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline = time.monotonic() + 10
        while not (root / 'child-started').exists() and time.monotonic() < deadline:
            assert process.poll() is None
            time.sleep(.02)
        assert (root / 'child-started').exists()
        process.kill()
        process.wait(timeout=10)
        assert not (root / 'photo.jpg').exists()
        deadline = time.monotonic() + 5
        while list(root.rglob('*.partial')) and time.monotonic() < deadline:
            time.sleep(.02)
        assert list(root.rglob('*.partial')) == []
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


def test_unicode_supplementary_characters_in_output_name(tmp_path):
    root = tmp_path / '相册😀'
    root.mkdir()
    publish_new(root, '家庭/旅行😀.jpg', [b'photo'])
    assert (root / '家庭/旅行😀.jpg').read_bytes() == b'photo'


def test_manifest_update_refuses_external_replacement(tmp_path):
    from photo_search.native_export_files import write_manifest

    root = tmp_path / 'output'
    root.mkdir()
    payload = b'{"format":1}'
    info = write_manifest(root, payload)
    snapshot = (payload, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    original = root / 'photo-export-manifest.json'
    original.rename(root / 'original-manifest')
    original.write_bytes(payload)
    with pytest.raises(ValueError, match='manifest was changed'):
        write_manifest(root, b'new', expected=snapshot)
    assert original.read_bytes() == payload
    assert (root / 'original-manifest').read_bytes() == payload


def test_manifest_update_does_not_overwrite_racing_file(tmp_path, monkeypatch):
    from photo_search import native_export_files

    root = tmp_path / 'output'
    root.mkdir()
    payload = b'{"format":1}'
    info = native_export_files.write_manifest(root, payload)
    snapshot = (payload, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    original_publish = native_export_files.publish_new
    def race(directory, relative, chunks, **kwargs):
        if relative == 'photo-export-manifest.json':
            (root / relative).write_bytes(b'user file')
        return original_publish(directory, relative, chunks, **kwargs)
    monkeypatch.setattr(native_export_files, 'publish_new', race)
    with pytest.raises(OSError):
        native_export_files.write_manifest(root, b'new', expected=snapshot)
    assert (root / 'photo-export-manifest.json').read_bytes() == b'user file'
    backups = native_export_files.manifest_backups(root)
    assert len(backups) == 1 and (root / backups[0]).read_bytes() == payload


def test_held_directory_grant_prevents_replacement(tmp_path):
    from photo_search.native_export_files import acquire_directory, make_export_directory

    parent = tmp_path / 'selected'
    parent.mkdir()
    grant = acquire_directory(parent)
    try:
        with pytest.raises(OSError):
            parent.rename(tmp_path / 'moved')
        child = make_export_directory(grant)
        try:
            assert child.path.is_dir()
            with pytest.raises(OSError):
                child.path.rename(parent / 'replaced')
        finally:
            child.close()
    finally:
        grant.close()


def test_export_directories_use_date_and_preserve_existing_names(tmp_path, monkeypatch):
    import datetime

    from photo_search.native_export_files import acquire_directory, make_export_directory

    class ExportDay(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 22)

    monkeypatch.setattr(datetime, 'datetime', ExportDay)
    date = '2026-12-22'
    (tmp_path / date).mkdir()
    (tmp_path / date / 'keep').write_text('original')
    (tmp_path / f'{date} (2)').write_text('existing file')
    parent = acquire_directory(tmp_path)
    try:
        child = make_export_directory(parent)
        try:
            assert child.path.name == f'{date} (3)'
            assert (tmp_path / date / 'keep').read_text() == 'original'
            assert (tmp_path / f'{date} (2)').read_text() == 'existing file'
        finally:
            child.close()
    finally:
        parent.close()


def test_in_place_reparse_after_grant_is_rejected(tmp_path):
    import ctypes
    import struct
    from ctypes import wintypes

    from photo_search.native_export_files import acquire_directory

    root, outside = tmp_path / 'selected', tmp_path / 'outside'
    root.mkdir()
    outside.mkdir()
    grant = acquire_directory(root)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                       wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    kernel.DeviceIoControl.restype = wintypes.BOOL
    handle = kernel.CreateFileW(str(root), 0x40000000, 7, None, 3, 0x02200000, None)
    if handle == wintypes.HANDLE(-1).value:
        grant.close()
        pytest.skip('cannot open directory for reparse mutation')
    try:
        substitute = ('\\??\\' + str(outside)).encode('utf-16-le')
        printed = str(outside).encode('utf-16-le')
        body = struct.pack('<HHHH', 0, len(substitute), len(substitute) + 2, len(printed)) + substitute + b'\0\0' + printed + b'\0\0'
        data = struct.pack('<IHH', 0xA0000003, len(body), 0) + body
        buffer = ctypes.create_string_buffer(data)
        returned = wintypes.DWORD()
        if not kernel.DeviceIoControl(handle, 0x000900A4, buffer, len(data), None, 0, ctypes.byref(returned), None):
            pytest.skip('filesystem or permissions do not allow in-place reparse mutation')
    finally:
        kernel.CloseHandle(handle)
    try:
        with pytest.raises((OSError, ValueError)):
            publish_new(root, 'file.jpg', [b'data'], root_identity=grant.identity)
        assert not (outside / 'file.jpg').exists()
    finally:
        grant.close()


def test_resume_digest_checks_cancel_between_chunks(tmp_path):
    import hashlib

    from photo_search.api.native_folder_export import _observed
    from photo_search.native_export_files import acquire_directory

    root = tmp_path / 'large-resume'
    root.mkdir()
    content = b'x' * (3 * 256 * 1024)
    (root / 'video.mp4').write_bytes(content)
    grant = acquire_directory(root)
    calls = []
    def cancelled():
        calls.append(1)
        return len(calls) >= 2
    try:
        with pytest.raises(InterruptedError):
            _observed(root, grant.identity, {'relative_path':'video.mp4', 'sha256':hashlib.sha256(content).hexdigest()},
                      digest=True, cancel_check=cancelled)
        assert len(calls) == 2 and (root / 'video.mp4').read_bytes() == content
    finally:
        grant.close()


def test_500_live_photo_offline_reasons_produce_readable_manifest(tmp_path):
    import json

    from photo_search.api.native_folder_export import _aggregate_skipped, _manifest_read
    from photo_search.native_export_files import acquire_directory, write_manifest

    root = tmp_path / 'full-live-photo-export'
    root.mkdir()
    ids = list(range(1, 501))
    reasons = [{'asset_id': asset, 'reason':'SOURCE_UNAVAILABLE'} for asset in ids]
    reasons += [{'asset_id': asset, 'reason':'IDENTITY_CHANGED'} for asset in ids]
    reasons += [{'asset_id': asset, 'reason':'LIVE_PHOTO_UNAVAILABLE'} for asset in ids]
    skipped = _aggregate_skipped(reasons)
    files = []
    for asset in ids:
        files.extend([
            {'asset_id':asset, 'kind':'original', 'relative_path':f'library/{asset}.jpg', 'size':1,
             'sha256':'a' * 64, 'state':'COMPLETE', 'target_size':1, 'target_mtime_ns':1},
            {'asset_id':asset, 'kind':'apple_motion', 'relative_path':f'library/{asset}.MOV', 'size':1,
             'sha256':'b' * 64, 'pair_identity':'c' * 64, 'state':'COMPLETE', 'target_size':1, 'target_mtime_ns':1},
        ])
    manifest = {'format_version':1, 'export_id':'full-limit-test-123456', 'state':'PARTIAL',
                'asset_ids':ids, 'skipped':skipped, 'files':files}
    write_manifest(root, json.dumps(manifest).encode('utf-8'))
    grant = acquire_directory(root)
    try:
        parsed, _ = _manifest_read(root, grant.identity)
        assert len(parsed['skipped']) == 500 and len(parsed['files']) == 1000
        assert all(item['reason'] == 'SOURCE_UNAVAILABLE' for item in parsed['skipped'])
    finally:
        grant.close()
