"""Folder API reads registered synthetic paths without consulting the disk tree."""
import asyncio
import threading

from conftest import ApiEnv
from p4_time_fixtures import write_exif_jpeg

from photo_search.ingestion import scanner
from photo_search.ingestion.service import CatalogService


def test_folder_endpoints(api_env: ApiEnv) -> None:
    directory = api_env.library / '日本 & 旅行'
    directory.mkdir()
    write_exif_jpeg(directory / 'x.jpg', original='2022:01:01 12:00:00')
    source = api_env.register_source()
    api_env.scan(int(source['source_id']))
    asset_id = api_env.service.catalog.read_all('SELECT asset_id FROM assets')[0]['asset_id']

    async def check():
        async with api_env.client() as client:
            await api_env.authenticate(client)
            response = await client.get('/api/v1/folders', params={'source_id': source['source_id']})
            assert response.status_code == 200, response.text
            assert response.json()['folders'][0]['name'] == '日本 & 旅行'
            choices = await client.get(f'/api/v1/assets/{asset_id}/folders')
            assert choices.status_code == 200, choices.text
            assert choices.json()['folders'][0]['path'] == '日本 & 旅行'
            refused = await client.get('/api/v1/folders', params={'source_id': source['source_id'], 'path': '../x'})
            assert refused.status_code == 422
            assert (await client.get('/api/v1/folders', params={'source_id': 9223372036854775808})).status_code == 422
            assert (await client.get('/api/v1/assets/9223372036854775808/folders')).status_code == 422
    asyncio.run(check())


def test_real_scan_pauses_only_matching_folder_scope(api_env: ApiEnv, monkeypatch) -> None:
    folder = api_env.library / '子目录'
    folder.mkdir()
    write_exif_jpeg(folder / 'a.jpg', original='2022:01:01 12:00:00', color=(20, 30, 40))
    write_exif_jpeg(folder / 'b.jpg', original='2022:01:02 12:00:00', color=(50, 60, 70))
    source = int(api_env.register_source()['source_id'])
    api_env.scan(source)
    other_root = api_env.tmp_path / 'other-library'
    other_root.mkdir()
    write_exif_jpeg(other_root / 'other.jpg', original='2022:01:03 12:00:00')
    other = int(api_env.register_source('other', other_root)['source_id'])
    api_env.scan(other)
    entered, resume = threading.Event(), threading.Event()
    original = scanner._ScanRun.process

    def paused(self, *, root, total):
        entered.set()
        if not resume.wait(10):
            raise RuntimeError('scan fixture was not released')
        return original(self, root=root, total=total)

    monkeypatch.setattr(scanner._ScanRun, 'process', paused)
    errors = []
    def run():
        try:
            service = CatalogService.open(data_root=api_env.data_root, clock=api_env.clock, lease_seconds=60,
                disk_usage=api_env.disk_usage, wall_clock_ms=api_env.wall, stability_sleep=api_env.wall.advance)
            try:
                service.run_scan(source)
            finally:
                service.close()
        except Exception as exc:
            errors.append(exc)

    async def check():
        async with api_env.client() as client:
            await api_env.authenticate(client)
            scope = {'kind': 'source', 'source_id': source, 'directory_path': '子目录', 'limit': 1}
            first = await client.get('/api/v1/timeline/assets', params=scope)
            assert first.status_code == 200 and first.json()['next_cursor']
            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            try:
                assert await asyncio.to_thread(entered.wait, 3), errors
                blocked = await client.get('/api/v1/timeline/assets', params=scope)
                assert blocked.status_code == 409 and blocked.json()['code'] == 'FOLDER_SCAN_IN_PROGRESS'
                blocked_dirs = await client.get('/api/v1/folders', params={'source_id': source})
                assert blocked_dirs.status_code == 409
                allowed = await client.get('/api/v1/timeline/assets', params={
                    'kind':'source', 'source_id':other, 'directory_path':''})
                assert allowed.status_code == 200
            finally:
                resume.set()
                await asyncio.to_thread(thread.join, 10)
            assert not thread.is_alive() and not errors
            stale = await client.get('/api/v1/timeline/assets', params={**scope, 'cursor':first.json()['next_cursor']})
            assert stale.status_code == 409
            assert (await client.get('/api/v1/timeline/assets', params=scope)).status_code == 200
    asyncio.run(check())
