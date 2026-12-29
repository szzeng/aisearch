"""Location-scoped incremental Google discovery against an isolated catalog."""
import hashlib
from pathlib import Path

import pytest

from photo_search.catalog.db import Catalog
from photo_search.catalog.paths import path_key
from photo_search.refresh import live_photo


def test_discovery_reuses_result_and_invalidates_changed_location(tmp_path: Path, monkeypatch):
    root = tmp_path / 'source'
    root.mkdir()
    still = root / 'photo.jpg'
    still.write_bytes(b'first')
    stat = still.stat()
    catalog = Catalog.open(data_root=tmp_path / 'data')
    try:
        with catalog.write() as conn:
            conn.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'synthetic',?,'ONLINE')", (str(root),))
            conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,5,1,'ACTIVE')", (hashlib.sha256(b'first').hexdigest(),))
            conn.execute("INSERT INTO file_locations(location_id,source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,1,'photo.jpg',?,1,?,?,'PRESENT')", (path_key('photo.jpg'), stat.st_size, stat.st_mtime_ns))
        calls = []
        monkeypatch.setattr(live_photo, 'jpeg_motion_candidate', lambda path: calls.append(path) or None)
        args = dict(scopes=[1], build=False, cancel_check=None, pause_control=None)
        checked = []
        first = live_photo.discover_google_jpegs(catalog, progress_callback=checked.append, **args)
        second = live_photo.discover_google_jpegs(catalog, progress_callback=checked.append, **args)
        assert checked == [1, 1]  # reused locations are still actually checked
        assert (first['processed'], second['processed'], len(calls)) == (1, 0, 1)
        still.write_bytes(b'second')
        stat = still.stat()
        with catalog.write() as conn:
            conn.execute('UPDATE file_locations SET size=?,mtime_ns=? WHERE location_id=1', (stat.st_size, stat.st_mtime_ns))
        assert live_photo.discover_google_jpegs(catalog, **args)['processed'] == 1
        assert len(calls) == 2
    finally:
        catalog.close()


def test_live_video_logical_range_and_stale_rejection(api_env, monkeypatch):
    import threading

    from photo_search.api import files

    still = api_env.library / 'motion.jpg'
    still.write_bytes(b'JPEG-prefix' + b'0123456789')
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
    asset_id, location_id = int(row['asset_id']), int(row['location_id'])
    check = files._reject_reparse_points
    threads = []

    def observed(*args, **kwargs):
        threads.append(threading.get_ident())
        return check(*args, **kwargs)

    monkeypatch.setattr(files, "_reject_reparse_points", observed)

    async def scenario(client):
        await api_env.authenticate(client)
        detail = await client.get(f'/api/v1/assets/{asset_id}')
        assert detail.json()['live_photo']['location_id'] == location_id
        assert threads and threading.get_ident() not in threads
        threads.clear()
        url = f'/api/v1/assets/{asset_id}/live-photo-video?location_id={location_id}'
        response = await client.get(url, headers={'Range': 'bytes=2-5'})
        assert threads and threading.get_ident() not in threads
        assert response.status_code == 206 and response.content == b'2345'
        assert response.headers['content-range'] == 'bytes 2-5/10'
        assert response.headers['cache-control'] == 'no-store'
        badges = await client.get('/api/v1/assets/live-photo-states', params={'asset_ids': str(asset_id)})
        assert badges.status_code == 200 and badges.json()['asset_ids'] == [asset_id]
        assert (await client.get('/api/v1/assets/live-photo-states', params={'asset_ids': ','.join(['1'] * 101)})).status_code == 422
        head = await client.head(url, headers={'Range': 'bytes=0-2'})
        assert head.status_code == 206 and head.headers['content-length'] == '3'
        assert head.headers['etag'] == response.headers['etag']
        refused = await client.get(url, headers={'Range': 'bytes=10-'})
        assert refused.status_code == 416 and refused.headers['content-range'] == 'bytes */10'
        wrong_location = await client.get(f'/api/v1/assets/{asset_id}/live-photo-video?location_id={location_id + 1}')
        assert wrong_location.status_code == 404
        still.write_bytes(b'changed')
        assert (await client.get(url)).status_code != 200

    api_env.scenario(scenario)


def test_apple_pair_location_identity_and_change(api_env, monkeypatch, tmp_path: Path):
    from photo_search.media import live_photo as media_live
    from photo_search.refresh.live_photo import discover_apple_pairs

    still = api_env.library / 'apple.jpg'
    motion = api_env.library / 'apple.MOV'
    still.write_bytes(b'still image')
    motion.write_bytes(b'motion clip')
    source_id = api_env.register_source()['source_id']
    api_env.scan(source_id)
    catalog = api_env.service.catalog
    row = catalog.read_one('SELECT l.*, a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id')
    runtime = tmp_path / 'ffmpeg'
    runtime.mkdir()
    (runtime / 'ffprobe.exe').touch()
    monkeypatch.setattr(live_photo, 'runtime_directory', lambda: runtime)
    monkeypatch.setattr(media_live, 'apple_still_identifier', lambda path: 'match-id')
    monkeypatch.setattr(media_live, 'probe_apple_motion_identifier', lambda *args, **kwargs: 'match-id')
    args = dict(scopes=[source_id], build=True, cancel_check=None, pause_control=None)
    assert discover_apple_pairs(catalog, **args)['ready'] == 1
    pair = catalog.read_one('SELECT * FROM asset_live_photo_pairs')
    assert pair['pair_format'] == 'APPLE' and pair['content_identifier'] == 'match-id'
    assert catalog.read_one("SELECT 1 FROM file_locations WHERE lower(relative_path) LIKE '%.mov'") is None
    assert discover_apple_pairs(catalog, **args)['ready'] == 0
    asset_id, location_id = int(row['asset_id']), int(row['location_id'])

    async def scenario(client):
        await api_env.authenticate(client)
        url = f'/api/v1/assets/{asset_id}/live-photo-video?location_id={location_id}'
        response = await client.get(url, headers={'Range': 'bytes=1-3'})
        assert response.status_code == 206 and response.content == b'oti'
        motion.write_bytes(b'changed file')
        assert (await client.get(url)).status_code != 200

    api_env.scenario(scenario)
    monkeypatch.setattr(media_live, 'probe_apple_motion_identifier', lambda *args, **kwargs: 'different')
    assert discover_apple_pairs(catalog, **args)['ready'] == 0
    assert catalog.read_one('SELECT status FROM asset_live_photo_pairs')[0] == 'ABSENT'


def test_equal_size_and_timestamp_replacement_is_not_playable(api_env):
    import os

    still = api_env.library / 'motion.jpg'
    original = b'JPEG-prefix' + b'0123456789'
    still.write_bytes(original)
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
    still.write_bytes(b'JPEG-prefix' + b'xxxxxxxxxx')
    os.utime(still, ns=(row['mtime_ns'], row['mtime_ns']))

    async def scenario(client):
        await api_env.authenticate(client)
        url = f"/api/v1/assets/{row['asset_id']}/live-photo-video?location_id={row['location_id']}"
        assert (await client.get(url)).status_code == 404

    api_env.scenario(scenario)


def test_apple_pair_is_per_location_and_recovers_new_or_removed_mov(tmp_path: Path, monkeypatch):
    from photo_search.media import live_photo as media_live
    from photo_search.refresh.live_photo import discover_apple_pairs

    roots = [tmp_path / 'first', tmp_path / 'second']
    for root in roots:
        root.mkdir()
        (root / 'photo.jpg').write_bytes(b'identical still')
    catalog = Catalog.open(data_root=tmp_path / 'data')
    runtime = tmp_path / 'runtime'
    runtime.mkdir()
    (runtime / 'ffprobe.exe').touch()
    monkeypatch.setattr(live_photo, 'runtime_directory', lambda: runtime)
    monkeypatch.setattr(media_live, 'apple_still_identifier', lambda path: 'matching')
    monkeypatch.setattr(media_live, 'probe_apple_motion_identifier', lambda *args, **kwargs: 'matching')
    try:
        with catalog.write() as conn:
            conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,15,1,'ACTIVE')", (hashlib.sha256(b'identical still').hexdigest(),))
            for number, root in enumerate(roots, 1):
                conn.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(?,?,?,'ONLINE')", (number, str(number), str(root)))
                stat = (root / 'photo.jpg').stat()
                conn.execute("INSERT INTO file_locations(location_id,source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,?, 'photo.jpg', ?,1,?,?,'PRESENT')", (number, number, path_key('photo.jpg'), stat.st_size, stat.st_mtime_ns))
        args = dict(scopes=[1, 2], build=True, cancel_check=None, pause_control=None)
        assert discover_apple_pairs(catalog, **args)['ready'] == 0
        (roots[1] / 'photo.MOV').write_bytes(b'motion')
        assert discover_apple_pairs(catalog, **args)['ready'] == 1
        pairs = catalog.read_all('SELECT still_location_id,status FROM asset_live_photo_pairs ORDER BY still_location_id')
        assert [(row[0], row[1]) for row in pairs] == [(1, 'ABSENT'), (2, 'READY')]
        (roots[1] / 'photo.MOV').unlink()
        assert discover_apple_pairs(catalog, **args)['ready'] == 0
        assert catalog.read_one('SELECT status FROM asset_live_photo_pairs WHERE still_location_id=2')[0] == 'ABSENT'
    finally:
        catalog.close()


def test_live_video_rejects_offline_missing_and_parser_version(api_env):
    still = api_env.library / 'photo.jpg'
    still.write_bytes(b'JPEG-prefix' + b'0123456789')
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
        await api_env.authenticate(client)
        url = f"/api/v1/assets/{row['asset_id']}/live-photo-video?location_id={row['location_id']}"
        assert (await client.get(url)).status_code == 200
        with catalog.write() as conn:
            conn.execute('UPDATE asset_live_photo_pairs SET parser_version=99')
        assert (await client.get(url)).status_code == 404
        with catalog.write() as conn:
            conn.execute('UPDATE asset_live_photo_pairs SET parser_version=2')
            conn.execute("UPDATE source_roots SET status='OFFLINE' WHERE source_id=?", (source_id,))
        assert (await client.get(url)).status_code == 404
        with catalog.write() as conn:
            conn.execute("UPDATE source_roots SET status='ONLINE' WHERE source_id=?", (source_id,))
        still.unlink()
        assert (await client.get(url)).status_code != 200
    api_env.scenario(scenario)


def test_daily_budget_cannot_starve_later_sources(tmp_path: Path, monkeypatch):
    roots = [tmp_path / 'first', tmp_path / 'second']
    for root in roots:
        root.mkdir()
        (root / 'photo.jpg').write_bytes(b'photo')
    catalog = Catalog.open(data_root=tmp_path / 'data')
    try:
        with catalog.write() as conn:
            conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,5,1,'ACTIVE')", (hashlib.sha256(b'photo').hexdigest(),))
            for number, root in enumerate(roots, 1):
                conn.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(?,?,?,'ONLINE')", (number, str(number), str(root)))
                stat = (root / 'photo.jpg').stat()
                conn.execute("INSERT INTO file_locations(location_id,source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,?, 'photo.jpg', ?,1,?,?,'PRESENT')", (number, number, path_key('photo.jpg'), stat.st_size, stat.st_mtime_ns))
        monkeypatch.setattr(live_photo, 'DAILY_LIMIT', 1)
        monkeypatch.setattr(live_photo, 'jpeg_motion_candidate', lambda path: None)
        args = dict(scopes=[1, 2], build=False, cancel_check=None, pause_control=None)
        assert live_photo.discover_google_jpegs(catalog, **args)['processed'] == 2
        assert len(catalog.read_all('SELECT still_location_id FROM asset_live_photo_pairs')) == 2
    finally:
        catalog.close()


def test_cancelled_discovery_is_retryable(tmp_path: Path, monkeypatch):
    root = tmp_path / 'source'
    root.mkdir()
    still = root / 'photo.jpg'
    still.write_bytes(b'first')
    stat = still.stat()
    catalog = Catalog.open(data_root=tmp_path / 'data')
    try:
        with catalog.write() as conn:
            conn.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'synthetic',?,'ONLINE')", (str(root),))
            conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,5,1,'ACTIVE')", (hashlib.sha256(b'first').hexdigest(),))
            conn.execute("INSERT INTO file_locations(location_id,source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,1,'photo.jpg',?,1,?,?,'PRESENT')", (path_key('photo.jpg'), stat.st_size, stat.st_mtime_ns))
        monkeypatch.setattr(live_photo, 'jpeg_motion_candidate', lambda path: None)
        cancelled = live_photo.discover_google_jpegs(catalog, scopes=[1], build=False, cancel_check=lambda: True, pause_control=None)
        assert cancelled['state'] == 'FAILED' and cancelled['reason'] == 'CANCELLED'
        assert catalog.read_one('SELECT 1 FROM asset_live_photo_pairs') is None
        resumed = live_photo.discover_google_jpegs(catalog, scopes=[1], build=False, cancel_check=lambda: False, pause_control=None)
        assert resumed['processed'] == 1 and resumed['state'] == 'OK'
    finally:
        catalog.close()


@pytest.mark.parametrize("change", ["pair", "path", "cancel"])
def test_live_video_rechecks_pair_after_async_identity_read(api_env, monkeypatch, change):
    import asyncio
    import os
    import threading

    from photo_search.api import routes

    still = api_env.library / 'photo.jpg'
    content = b'JPEG-prefix' + b'0123456789'
    still.write_bytes(content)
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
    entered, release = threading.Event(), threading.Event()
    digest = routes._live_identity_digest
    streams = []

    def changing_digest(stream, stop):
        streams.append(stream)
        value = digest(stream, stop)
        entered.set()
        assert release.wait(5)
        return value

    monkeypatch.setattr(routes, '_live_identity_digest', changing_digest)
    async def scenario(client):
        await api_env.authenticate(client)
        url = f"/api/v1/assets/{row['asset_id']}/live-photo-video?location_id={row['location_id']}"
        slots = routes._LIVE_IDENTITY_READ_SLOTS
        available = slots._value
        task = asyncio.create_task(client.get(url))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            assert (await client.get("/api/v1/health")).status_code == 200
            if change == "pair":
                with catalog.write() as conn:
                    conn.execute('UPDATE asset_live_photo_pairs SET parser_version=99')
            elif change == "path":
                still.rename(still.with_suffix(".saved"))
                still.write_bytes(b"X" * len(content))
                os.utime(still, ns=(row["mtime_ns"], row["mtime_ns"]))
            else:
                for _ in range(2):
                    task.cancel()
                    await asyncio.sleep(0.03)
                assert slots._value == available - 1 and not task.done()
        finally:
            release.set()
        if change == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await task
        elif change == "pair":
            assert (await task).status_code == 404
        else:
            response = await task
            assert response.status_code == 200 and response.content == content[11:]
            assert (await client.get(url)).status_code == 404
        assert all(stream.closed for stream in streams) and slots._value == available
    api_env.scenario(scenario)


def test_derived_pairs_cascade_only_with_own_location_and_do_not_block_retention(tmp_path: Path):
    from photo_search.library_retention import _tables, _unknown_asset_reference_schema

    catalog = Catalog.open(data_root=tmp_path / 'data')
    try:
        with catalog.write() as conn:
            conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,5,1,'ACTIVE')", ('a' * 64,))
            for number in (1, 2):
                root = tmp_path / str(number)
                root.mkdir()
                conn.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(?,?,?,'ONLINE')", (number, str(number), str(root)))
                conn.execute("INSERT INTO file_locations(location_id,source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,?, 'photo.jpg','photo.jpg',1,5,1,'MISSING')", (number, number))
                conn.execute("INSERT INTO asset_live_photo_pairs(still_location_id,still_asset_id,still_revision,still_size,still_mtime_ns,parser_version,status) VALUES(?,1,?,5,1,1,'ABSENT')", (number, 'a' * 64))
            assert not _unknown_asset_reference_schema(conn, _tables(conn))
            conn.execute('DELETE FROM file_locations WHERE location_id=1')
            assert [row[0] for row in conn.execute('SELECT still_location_id FROM asset_live_photo_pairs')] == [2]
    finally:
        catalog.close()


def test_source_page_uses_ordered_location_index(tmp_path: Path):
    catalog = Catalog.open(data_root=tmp_path / 'data')
    try:
        plan = catalog.read_all(
            "EXPLAIN QUERY PLAN SELECT l.location_id FROM file_locations l INDEXED BY idx_live_location_source_page "
            "WHERE l.source_id=? AND l.location_id>? AND l.availability='PRESENT' ORDER BY l.location_id LIMIT ?",
            (1, 0, 250),
        )
        detail = ' '.join(str(row[3]) for row in plan)
        assert 'idx_live_location_source_page' in detail
        assert 'TEMP B-TREE' not in detail
    finally:
        catalog.close()


def test_priority_targets_are_processed_without_waiting_for_audit_cursor(tmp_path: Path, monkeypatch):
    root = tmp_path / 'source'
    root.mkdir()
    catalog = Catalog.open(data_root=tmp_path / 'data')
    try:
        with catalog.write() as conn:
            conn.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'synthetic',?,'ONLINE')", (str(root),))
            for number in (1, 2):
                path = root / f'{number}.jpg'
                data = str(number).encode()
                path.write_bytes(data)
                stat = path.stat()
                conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (number, hashlib.sha256(data).hexdigest()))
                conn.execute("INSERT INTO file_locations(location_id,source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,1,?,?,?,1,?,'PRESENT')", (number, path.name, path_key(path.name), number, stat.st_mtime_ns))
        monkeypatch.setattr(live_photo, 'jpeg_motion_candidate', lambda path: None)
        result = live_photo.discover_google_jpegs(catalog, scopes=[1], build=True, target_ids=[2], cancel_check=None, pause_control=None)
        assert result['processed'] == 1
        assert [row[0] for row in catalog.read_all('SELECT still_asset_id FROM asset_live_photo_pairs')] == [2]
        apple = live_photo.discover_apple_pairs(catalog, scopes=[1], build=True, target_ids=[2], cancel_check=None, pause_control=None)
        assert apple['processed'] == 1
        assert catalog.read_one('SELECT candidate_signature FROM asset_live_photo_pairs WHERE still_asset_id=2')[0]
    finally:
        catalog.close()


def test_apple_same_stat_replacement_revalidates_positive_and_negative(tmp_path: Path, monkeypatch):
    import os

    from photo_search.media import live_photo as media_live
    from photo_search.refresh.live_photo import discover_apple_pairs

    root = tmp_path / 'source'
    root.mkdir()
    still, motion = root / 'photo.jpg', root / 'photo.MOV'
    still.write_bytes(b'still')
    motion.write_bytes(b'match')
    catalog = Catalog.open(data_root=tmp_path / 'data')
    runtime = tmp_path / 'runtime'
    runtime.mkdir()
    (runtime / 'ffprobe.exe').touch()
    monkeypatch.setattr(live_photo, 'runtime_directory', lambda: runtime)
    monkeypatch.setattr(media_live, 'apple_still_identifier', lambda path: 'id')
    probes = []
    def probe(path, **kwargs):
        probes.append(1)
        return 'id' if path.read_bytes() == b'match' else 'other'
    monkeypatch.setattr(media_live, 'probe_apple_motion_identifier', probe)
    try:
        with catalog.write() as conn:
            conn.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'synthetic',?,'ONLINE')", (str(root),))
            conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,5,1,'ACTIVE')", (hashlib.sha256(b'still').hexdigest(),))
            st = still.stat()
            conn.execute("INSERT INTO file_locations(location_id,source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,1,'photo.jpg',?,1,?,?,'PRESENT')", (path_key('photo.jpg'), st.st_size, st.st_mtime_ns))
        args = dict(scopes=[1], build=True, cancel_check=None, pause_control=None)
        assert discover_apple_pairs(catalog, **args)['ready'] == 1
        old_mtime = motion.stat().st_mtime_ns
        motion.write_bytes(b'other')
        os.utime(motion, ns=(old_mtime, old_mtime))
        discover_apple_pairs(catalog, **args)
        assert catalog.read_one('SELECT status FROM asset_live_photo_pairs')[0] == 'ABSENT'
        motion.write_bytes(b'match')
        os.utime(motion, ns=(old_mtime, old_mtime))
        assert discover_apple_pairs(catalog, **args)['ready'] == 1
        discover_apple_pairs(catalog, **args)
        assert len(probes) == 3
    finally:
        catalog.close()


def test_google_probe_failure_is_not_masked_by_apple_absent(tmp_path: Path, monkeypatch):
    from photo_search.media import live_photo as media_live
    from photo_search.media.video import VideoProcessError

    root = tmp_path / 'source'
    root.mkdir()
    still = root / 'photo.jpg'
    still.write_bytes(b'pixel')
    catalog = Catalog.open(data_root=tmp_path / 'data')
    runtime = tmp_path / 'runtime'
    runtime.mkdir()
    (runtime / 'ffprobe.exe').touch()
    monkeypatch.setattr(live_photo, 'runtime_directory', lambda: runtime)
    monkeypatch.setattr(live_photo, 'jpeg_motion_candidate', lambda path: media_live.MotionCandidate(1, 4, 'video/mp4', 'google-1.0', None))
    monkeypatch.setattr(live_photo, 'probe_motion_segment', lambda *args, **kwargs: (_ for _ in ()).throw(VideoProcessError('temporary')))
    try:
        with catalog.write() as conn:
            conn.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'synthetic',?,'ONLINE')", (str(root),))
            conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(1,?,5,1,'ACTIVE')", (hashlib.sha256(b'pixel').hexdigest(),))
            st = still.stat()
            conn.execute("INSERT INTO file_locations(location_id,source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(1,1,'photo.jpg',?,1,?,?,'PRESENT')", (path_key('photo.jpg'), st.st_size, st.st_mtime_ns))
        args = dict(scopes=[1], build=True, cancel_check=None, pause_control=None)
        live_photo.discover_google_jpegs(catalog, **args)
        live_photo.discover_apple_pairs(catalog, **args)
        assert catalog.read_one('SELECT google_checked FROM asset_live_photo_pairs')[0] == 0
        monkeypatch.setattr(live_photo, 'probe_motion_segment', lambda *args, **kwargs: True)
        assert live_photo.discover_google_jpegs(catalog, **args)['ready'] == 1
        assert tuple(catalog.read_one('SELECT status,pair_format,google_checked FROM asset_live_photo_pairs')) == ('READY', 'GOOGLE_1', 1)
    finally:
        catalog.close()


def test_live_badge_matches_first_readable_location(api_env, tmp_path: Path):
    first = api_env.library / 'one.jpg'
    first.write_bytes(b'JPEG-prefix' + b'0123456789')
    source1 = api_env.register_source()['source_id']
    api_env.scan(source1)
    second_root = tmp_path / 'another-source'
    second_root.mkdir()
    second = second_root / 'two.jpg'
    second.write_bytes(first.read_bytes())
    from conftest import stamp
    stamp(second)
    source2 = api_env.register_source('second', second_root)['source_id']
    api_env.scan(source2)
    catalog = api_env.service.catalog
    row = catalog.read_one('SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id WHERE l.source_id=?', (source2,))
    with catalog.write() as conn:
        conn.execute("INSERT INTO asset_live_photo_pairs(still_location_id,still_asset_id,still_revision,still_size,still_mtime_ns,parser_version,status,pair_format,motion_source_id,motion_relative_path,motion_size,motion_mtime_ns,motion_offset,motion_length,motion_mime) VALUES(?,?,?,?,?,2,'READY','GOOGLE_1',?,?,?,?,11,10,'video/mp4')", (row['location_id'],row['asset_id'],row['sha256'],row['size'],row['mtime_ns'],row['source_id'],row['relative_path'],row['size'],row['mtime_ns']))
    async def scenario(client):
        await api_env.authenticate(client)
        detail = await client.get(f"/api/v1/assets/{row['asset_id']}")
        states = await client.get('/api/v1/assets/live-photo-states', params={'asset_ids': str(row['asset_id'])})
        assert detail.json()['live_photo'] is None
        assert states.json()['asset_ids'] == []
        first.unlink()
        detail = await client.get(f"/api/v1/assets/{row['asset_id']}")
        states = await client.get('/api/v1/assets/live-photo-states', params={'asset_ids': str(row['asset_id'])})
        assert detail.json()['live_photo']['location_id'] == row['location_id']
        assert states.json()['asset_ids'] == [row['asset_id']]
    api_env.scenario(scenario)


def test_old_negative_cache_is_reparsed_and_gap_video_serves_logical_range(api_env, monkeypatch):
    import io

    from conftest import stamp
    from PIL import Image

    output = io.BytesIO()
    Image.new('RGB', (8, 8), 'red').save(output, 'JPEG')
    still = output.getvalue()
    video = b'0123456789'
    xml = b'''<x xmlns:c="http://ns.google.com/photos/1.0/camera/" xmlns:co="http://ns.google.com/photos/1.0/container/" xmlns:i="http://ns.google.com/photos/1.0/container/item/" xmlns:r="http://www.w3.org/1999/02/22-rdf-syntax-ns#" c:MotionPhoto="1" c:MotionPhotoVersion="1"><co:Directory><r:Seq><r:li><co:Item i:Mime="image/jpeg" i:Semantic="Primary" i:Padding="0"/></r:li><r:li><co:Item i:Mime="video/mp4" i:Semantic="MotionPhoto" i:Length="10"/></r:li></r:Seq></co:Directory></x>'''
    packet = b'http://ns.adobe.com/xap/1.0/\x00' + xml
    payload = still[:2] + b'\xff\xe1' + (len(packet) + 2).to_bytes(2, 'big') + packet + still[2:] + b'opaque-gap' + video
    path = api_env.library / 'photo.jpg'
    path.write_bytes(payload)
    stamp(path)
    source_id = api_env.register_source()['source_id']
    api_env.scan(source_id)
    catalog = api_env.service.catalog
    row = catalog.read_one('SELECT l.*, a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id')
    with catalog.write() as conn:
        conn.execute("INSERT INTO asset_live_photo_pairs(still_location_id,still_asset_id,still_revision,still_size,still_mtime_ns,parser_version,google_checked,status) VALUES(?,?,?,?,?,1,1,'ABSENT')", (row['location_id'],row['asset_id'],row['sha256'],row['size'],row['mtime_ns']))
    monkeypatch.setattr(live_photo, 'probe_motion_segment', lambda *args, **kwargs: True)
    assert live_photo.discover_google_jpegs(catalog, scopes=[source_id], build=True, cancel_check=None, pause_control=None)['ready'] == 1
    result = catalog.read_one('SELECT parser_version,motion_offset,motion_length FROM asset_live_photo_pairs')
    assert tuple(result) == (2, len(payload) - len(video), len(video))
    async def scenario(client):
        await api_env.authenticate(client)
        url = f"/api/v1/assets/{row['asset_id']}/live-photo-video?location_id={row['location_id']}"
        response = await client.get(url, headers={'Range': 'bytes=2-5'})
        assert response.status_code == 206 and response.content == b'2345'
        assert response.headers['content-range'] == 'bytes 2-5/10'
    api_env.scenario(scenario)


def test_badge_skips_assets_without_current_candidate(monkeypatch):
    from photo_search.api import routes

    calls = []
    monkeypatch.setattr(routes, "resolve_observed_location_row", lambda row: calls.append(row))
    base = dict(asset_id=1, location_id=1, source_id=1, relative_path="a.jpg", root_path="root",
                size=10, mtime_ns=20, source_status="ONLINE", sha256="digest",
                still_asset_id=1, still_revision="digest", still_size=10, still_mtime_ns=20,
                pair_status="READY", parser_version=1, pair_format="GOOGLE_1", motion_source_id=1,
                motion_relative_path="a.jpg", motion_size=10, motion_mtime_ns=20)
    assert routes._validated_live_badges([base], 2) == []
    assert calls == []
    valid = dict(base, parser_version=2, location_id=2)
    first = dict(base, pair_status=None)
    assert routes._validated_live_badges([first, valid], 2) == []
    assert [row["location_id"] for row in calls] == [1]


def test_asset_detail_skips_source_resolution_without_current_live_candidate(api_env, monkeypatch):
    from photo_search.api import routes

    api_env.add_photo("ordinary.jpg", size=(20, 20))
    api_env.scan(api_env.register_source()["source_id"])
    asset_id = api_env.first_asset_id()
    original = routes.resolve_present_location
    original_read = routes._disconnectable_catalog_read
    calls = []
    worker_reads = []

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    async def counted_read(*args, **kwargs):
        worker_reads.append(1)
        return await original_read(*args, **kwargs)

    monkeypatch.setattr(routes, "resolve_present_location", counted)
    monkeypatch.setattr(routes, "_disconnectable_catalog_read", counted_read)
    async def scenario(client):
        await api_env.authenticate(client)
        response = await client.get(f"/api/v1/assets/{asset_id}")
        assert response.status_code == 200 and response.json()["live_photo"] is None
        assert "_has_live_candidate" not in response.json()
        assert calls == [] and worker_reads == []
    api_env.scenario(scenario)


def test_asset_detail_keeps_working_when_optional_live_read_fails(api_env, monkeypatch):
    from photo_search.api import routes
    from photo_search.catalog.errors import CatalogError

    api_env.add_photo("ordinary.jpg", size=(20, 20))
    api_env.scan(api_env.register_source()["source_id"])
    asset_id = api_env.first_asset_id()

    async def unavailable(request, query, *args):
        raise CatalogError("CATALOG_UNREADABLE", "synthetic read failure")

    original_detail = routes.asset_detail
    def detail_with_candidate(*args, **kwargs):
        detail = original_detail(*args, **kwargs)
        detail["_has_live_candidate"] = True
        return detail

    monkeypatch.setattr(routes, "asset_detail", detail_with_candidate)
    monkeypatch.setattr(routes, "_disconnectable_catalog_read", unavailable)
    async def scenario(client):
        await api_env.authenticate(client)
        response = await client.get(f"/api/v1/assets/{asset_id}")
        assert response.status_code == 200 and response.json()["live_photo"] is None
    api_env.scenario(scenario)


def test_asset_detail_optional_live_query_busy_falls_back(api_env, monkeypatch):
    import sqlite3

    from photo_search.api import routes

    api_env.add_photo("ordinary.jpg", size=(20, 20))
    api_env.scan(api_env.register_source()["source_id"])
    asset_id = api_env.first_asset_id()

    async def busy(request, query, *args):
        error = sqlite3.OperationalError("database is locked")
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        raise error

    original_detail = routes.asset_detail
    def detail_with_candidate(*args, **kwargs):
        detail = original_detail(*args, **kwargs)
        detail["_has_live_candidate"] = True
        return detail

    monkeypatch.setattr(routes, "asset_detail", detail_with_candidate)
    monkeypatch.setattr(routes, "_disconnectable_catalog_read", busy)
    async def scenario(client):
        await api_env.authenticate(client)
        response = await client.get(f"/api/v1/assets/{asset_id}")
        assert response.status_code == 200 and response.json()["live_photo"] is None
    api_env.scenario(scenario)
