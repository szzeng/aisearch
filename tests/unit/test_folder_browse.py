import sqlite3
from contextlib import contextmanager

import pytest

from photo_search.api import folders
from photo_search.api.errors import ApiError


class Catalog:
    def __init__(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript("""
        CREATE TABLE source_roots(source_id INTEGER PRIMARY KEY, display_name TEXT);
        CREATE TABLE scan_runs(scan_id INTEGER PRIMARY KEY, source_id INTEGER, state TEXT, started_at INTEGER, finished_at INTEGER);
        CREATE TABLE assets(asset_id INTEGER PRIMARY KEY, state TEXT);
        CREATE TABLE file_locations(source_id INTEGER, path_key TEXT, relative_path TEXT,
                                    asset_id INTEGER, availability TEXT, UNIQUE(source_id,path_key));
        INSERT INTO source_roots VALUES (1,'图库');
        INSERT INTO assets VALUES (1,'ACTIVE'),(2,'ACTIVE');
        """)

    @contextmanager
    def read_snapshot(self):
        yield self.connection


def test_folder_seek_and_location_identity(monkeypatch):
    monkeypatch.setattr(folders, 'read_filter_revision', lambda _: 7)
    catalog = Catalog()
    rows = [('a/x.jpg', 1, 'PRESENT'), ('a/deep/y.jpg', 1, 'PRESENT'),
            ('ab/x.jpg', 1, 'PRESENT'), ('日本/x.jpg', 2, 'PRESENT'),
            ('missing/x.jpg', 1, 'MISSING')]
    catalog.connection.executemany('INSERT INTO file_locations VALUES (1,?,?,?,?)',
        [(folders.path_key(p), p, aid, state) for p, aid, state in rows])
    first = folders.folder_page(catalog, source_id=1, limit=1)
    assert [x['path'] for x in first['folders']] == ['a']
    second = folders.folder_page(catalog, source_id=1, limit=1, cursor=first['next_cursor'])
    assert [x['path'] for x in second['folders']] == ['ab']
    assert [x['path'] for x in folders.folder_page(catalog, source_id=1, path='A')['folders']] == ['a\\deep']
    predicate, args = folders.location_predicate('l', 1, 'a', False)
    assert catalog.connection.execute('SELECT count(*) FROM file_locations l WHERE ' + predicate, args).fetchone()[0] == 1
    predicate, args = folders.location_predicate('l', 1, 'a', True)
    assert catalog.connection.execute('SELECT count(*) FROM file_locations l WHERE ' + predicate, args).fetchone()[0] == 2
    assert {x['path'] for x in folders.asset_folders(catalog, asset_id=1)['folders']} == {'a', 'a\\deep', 'ab'}
    with pytest.raises(ApiError):
        folders.folder_page(catalog, source_id=1, path='..\\escape')
    with pytest.raises(ApiError):
        folders.folder_page(catalog, source_id=1, path='a', cursor=first['next_cursor'])

@pytest.mark.parametrize('path', [r'C:\\secret', r'\\server\share', r'..\escape',
                                  r'ok\..\escape', r'bad\a:b', 'bad\x00name', r'a\*.jpg'])
def test_rejects_unsafe_directories(path):
    with pytest.raises(ApiError):
        folders.normalize_directory(path)


def test_unicode_special_paths_pagination_and_present_media(monkeypatch):
    version = [2]
    monkeypatch.setattr(folders, 'read_filter_revision', lambda _: version[0])
    catalog = Catalog()
    rows = [('旅行 & 夏/一张.JPG', 1, 'PRESENT'),
            ('旅行 & 夏/深 层/二.mp4', 1, 'PRESENT'),
            ('旅行 & 夏/空/不支持.txt', 1, 'PRESENT'),
            ('旅行 & 夏/失效/三.jpg', 1, 'MISSING'),
            ('旅行 & 夏季/四.jpg', 2, 'PRESENT'),
            ('重复/副本.JPG', 1, 'PRESENT')]
    catalog.connection.executemany('INSERT INTO file_locations VALUES (1,?,?,?,?)',
        [(folders.path_key(p), p, aid, state) for p, aid, state in rows])
    page = folders.folder_page(catalog, source_id=1, path='旅行 & 夏', limit=1)
    assert [f['name'] for f in page['folders']] == ['深 层']
    assert page['next_cursor'] is None
    pred, args = folders.location_predicate('l', 1, '旅行 & 夏', True)
    selected = catalog.connection.execute('SELECT l.relative_path FROM file_locations l WHERE '+pred, args).fetchall()
    assert {r[0] for r in selected} == {'旅行 & 夏/一张.JPG', '旅行 & 夏/深 层/二.mp4'}
    assert {f['path'] for f in folders.asset_folders(catalog, asset_id=1)['folders']} == {
        '旅行 & 夏', '旅行 & 夏\\深 层', '重复'}
    first = folders.folder_page(catalog, source_id=1, limit=1)
    assert first['next_cursor']
    version[0] += 1
    with pytest.raises(ApiError):
        folders.folder_page(catalog, source_id=1, limit=1, cursor=first['next_cursor'])
    with pytest.raises(ApiError):
        folders.folder_page(catalog, source_id=1, cursor='@malformed')


def test_scanning_blocks_only_its_source_and_invalidates_prior_cursor(monkeypatch):
    monkeypatch.setattr(folders, 'read_filter_revision', lambda _: 7)
    catalog = Catalog()
    catalog.connection.execute("INSERT INTO source_roots VALUES (2,'另一个图库')")
    catalog.connection.executemany('INSERT INTO file_locations VALUES (?,?,?,?,?)', [
        (1, 'a\\x.jpg', 'a/x.jpg', 1, 'PRESENT'),
        (1, 'b\\x.jpg', 'b/x.jpg', 2, 'PRESENT'),
        (2, 'c\\x.jpg', 'c/x.jpg', 2, 'PRESENT'),
    ])
    first = folders.folder_page(catalog, source_id=1, limit=1)
    assert first['next_cursor']
    catalog.connection.execute("INSERT INTO scan_runs VALUES (1,1,'RUNNING',10,NULL)")
    with pytest.raises(ApiError) as error:
        folders.folder_page(catalog, source_id=1)
    assert error.value.code == 'FOLDER_SCAN_IN_PROGRESS'
    assert [item['name'] for item in folders.folder_page(catalog, source_id=2)['folders']] == ['c']
    catalog.connection.execute("UPDATE scan_runs SET state='BLOCKED' WHERE scan_id=1")
    with pytest.raises(ApiError) as blocked:
        folders.folder_page(catalog, source_id=1)
    assert '中断' in blocked.value.message
    catalog.connection.execute("UPDATE scan_runs SET state='SUCCEEDED',finished_at=20 WHERE scan_id=1")
    with pytest.raises(ApiError) as error:
        folders.folder_page(catalog, source_id=1, cursor=first['next_cursor'])
    assert error.value.code == 'INVALID_CURSOR'
    assert len(folders.folder_page(catalog, source_id=1)['folders']) == 2


def test_deep_unicode_folder_cursor_round_trips(monkeypatch):
    monkeypatch.setattr(folders, 'read_filter_revision', lambda _: 7)
    catalog = Catalog()
    parent = '\\'.join(['日本照片' * 20] * 15)
    for name, asset in [('甲', 1), ('乙', 2)]:
        path = parent + '\\' + name + '\\image.jpg'
        catalog.connection.execute('INSERT INTO file_locations VALUES (?,?,?,?,?)', (1, folders.path_key(path), path, asset, 'PRESENT'))
    first = folders.folder_page(catalog, source_id=1, path=parent, limit=1)
    assert first['next_cursor'] and len(first['next_cursor']) < 2048
    second = folders.folder_page(catalog, source_id=1, path=parent, cursor=first['next_cursor'], limit=1)
    assert {first['folders'][0]['name'], second['folders'][0]['name']} == {'甲', '乙'}
