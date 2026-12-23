from photo_search.media.contract import PREVIEW_SPEC, THUMBNAIL_SPEC


def test_display_issues_are_on_demand_and_do_not_hide_or_change_assets(api_env):
    source = api_env.add_photo('bad.jpg', color=(10, 20, 30))
    api_env.add_photo('good.jpg', color=(60, 70, 80))
    source_id = api_env.register_source()['source_id']
    api_env.scan(source_id)
    catalog = api_env.service.catalog
    row = catalog.read_one(
        "SELECT a.asset_id,a.sha256,l.size,l.mtime_ns,l.source_id FROM assets a "
        "JOIN file_locations l ON l.asset_id=a.asset_id WHERE l.relative_path LIKE '%bad.jpg'"
    )
    cache = api_env.service.media_cache()
    for spec in (THUMBNAIL_SPEC, PREVIEW_SPEC):
        cache.write_failure(spec=spec, sha256=row['sha256'], record={
            'sha256': row['sha256'], 'processor_id': spec.processor_id, 'kind': spec.kind,
            'input_size': row['size'], 'input_mtime_ns': row['mtime_ns'], 'source_id': row['source_id'],
            'locations_tried': 1, 'code': 'DECODE_FAILED',
        })
    before = source.read_bytes()
    assets_before = [tuple(value) for value in catalog.read_all('SELECT * FROM assets')]
    locations_before = [tuple(value) for value in catalog.read_all('SELECT * FROM file_locations')]

    async def scenario(client):
        await api_env.authenticate(client)
        assert api_env.context._display_issue_scans is None
        before_page = await client.get('/api/v1/assets')
        assert any(item['asset_id'] == row['asset_id'] for item in before_page.json()['assets'])
        assert api_env.context._display_issue_scans is None
        cursor, items = None, []
        for _ in range(20):
            response = await client.get('/api/v1/media/display-issues', params={'source_id': source_id, **({'cursor': cursor} if cursor else {})})
            assert response.status_code == 200, response.text
            body = response.json()
            items.extend(body['items'])
            cursor = body['cursor']
            if body['complete']:
                break
        assert body['complete'] and not body['incomplete']
        assert [item['asset_id'] for item in items] == [row['asset_id']]
        assert items[0]['time_label'] == '缩略图和预览生成失败 · 待确认'
        again = await client.get('/api/v1/assets')
        assert any(item['asset_id'] == row['asset_id'] for item in again.json()['assets'])
        assert (await client.get('/api/v1/media/display-issues', params={'cursor': 'not-a-cursor'})).status_code == 409

    api_env.scenario(scenario)
    assert source.read_bytes() == before
    assert [tuple(value) for value in catalog.read_all('SELECT * FROM assets')] == assets_before
    assert [tuple(value) for value in catalog.read_all('SELECT * FROM file_locations')] == locations_before


def test_stale_failure_and_successful_cache_are_not_listed(api_env):
    api_env.add_photo('one.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    catalog = api_env.service.catalog
    row = catalog.read_one('SELECT a.sha256,l.size,l.mtime_ns,l.source_id FROM assets a JOIN file_locations l ON l.asset_id=a.asset_id')
    cache = api_env.service.media_cache()
    record = {'sha256': row['sha256'], 'processor_id': THUMBNAIL_SPEC.processor_id, 'kind': THUMBNAIL_SPEC.kind,
              'input_size': row['size'] + 1, 'input_mtime_ns': row['mtime_ns'], 'source_id': row['source_id'],
              'code': 'DECODE_FAILED'}
    cache.write_failure(spec=THUMBNAIL_SPEC, sha256=row['sha256'], record=record)
    preview = {**record, 'processor_id': PREVIEW_SPEC.processor_id, 'kind': PREVIEW_SPEC.kind,
               'input_size': row['size']}
    cache.write_failure(spec=PREVIEW_SPEC, sha256=row['sha256'], record=preview)
    scans = api_env.context.display_issue_scans()
    page = scans.page(catalog, cursor=None, source_id=None)
    while not page['complete']:
        assert not page['items']
        page = scans.page(catalog, cursor=page['cursor'], source_id=None)
    assert not page['items']
    record['input_size'] = row['size']
    cache.write_failure(spec=THUMBNAIL_SPEC, sha256=row['sha256'], record=record)
    assert scans._item(catalog, row['sha256'], None) is not None
    cache.publish(cache.artifact_path(spec=PREVIEW_SPEC, sha256=row['sha256']), b'preview')
    page = scans.page(catalog, cursor=None, source_id=None)
    while not page['complete']:
        assert not page['items']
        page = scans.page(catalog, cursor=page['cursor'], source_id=None)
    assert not page['items']


def test_scanning_is_bounded_and_never_opens_originals(api_env, monkeypatch):
    from pathlib import Path

    api_env.add_photo('one.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    cache = api_env.service.media_cache()
    directory = cache.failures_root / THUMBNAIL_SPEC.processor_id / '00' / '00'
    directory.mkdir(parents=True, exist_ok=True)
    for value in range(70):
        (directory / f'{value:064x}.json').write_text('{}', encoding='utf-8')
    original_open = Path.open

    def guarded_open(path, *args, **kwargs):
        assert not path.is_relative_to(api_env.library), 'the list must not open original photos'
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', guarded_open)
    scans = api_env.context.display_issue_scans()
    page = scans.page(api_env.service.catalog, cursor=None, source_id=None)
    assert not page['complete'] and page['cursor']
    first_checked = page['checked_assets']
    assert 0 < first_checked < 70
    steps = 1
    while not page['complete'] and steps < 10:
        page = scans.page(api_env.service.catalog, cursor=page['cursor'], source_id=None)
        steps += 1
    assert page['complete'] and not page['incomplete'] and steps > 1
    assert page['checked_assets'] == 70


def test_requires_both_failures_and_ignores_successful_retry(api_env):
    api_env.add_photo('one.jpg')
    api_env.scan(api_env.register_source()['source_id'])
    catalog = api_env.service.catalog
    row = catalog.read_one('SELECT a.sha256,l.size,l.mtime_ns,l.source_id FROM assets a JOIN file_locations l ON l.asset_id=a.asset_id')
    cache = api_env.service.media_cache()
    def record(spec, **extra):
        return {'sha256': row['sha256'], 'processor_id': spec.processor_id, 'kind': spec.kind,
                'input_size': row['size'], 'input_mtime_ns': row['mtime_ns'], 'source_id': row['source_id'],
                'code': 'DECODE_FAILED', **extra}
    cache.write_failure(spec=THUMBNAIL_SPEC, sha256=row['sha256'], record=record(THUMBNAIL_SPEC))
    scans = api_env.context.display_issue_scans()
    assert scans._item(catalog, row['sha256'], None) is None
    cache.write_failure(spec=PREVIEW_SPEC, sha256=row['sha256'],
                        record=record(PREVIEW_SPEC, cr2_format_retry={'succeeded': True}))
    assert scans._item(catalog, row['sha256'], None) is None
    cache.write_failure(spec=PREVIEW_SPEC, sha256=row['sha256'], record=record(PREVIEW_SPEC))
    assert scans._item(catalog, row['sha256'], None) is not None
    with catalog.write() as connection:
        connection.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                           "SELECT source_id,'copy.jpg','copy.jpg',asset_id,size+1,mtime_ns,'PRESENT' FROM file_locations LIMIT 1")
    cache.write_failure(spec=PREVIEW_SPEC, sha256=row['sha256'],
                        record={**record(PREVIEW_SPEC), 'input_size': row['size'] + 1})
    assert scans._item(catalog, row['sha256'], None) is None
