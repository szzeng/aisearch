"""Isolated tests of export path and file-integrity building blocks."""
from __future__ import annotations

import hashlib
import os

import pytest

from photo_search.photo_export import (
    OutputNames,
    output_path,
    validate_asset_ids,
    validate_output_path,
    verified_chunks,
)


@pytest.mark.parametrize('value', ['', '../x', 'a/../b', '/absolute', 'C:/x', 'a//b',
                                   'a\\b', 'dir/CON.txt', 'a/trailing.', 'dir/bad:name', 'dir/COM¹.txt', 'dir/CONIN$', 'dir/CON .txt'])
def test_manifest_paths_are_untrusted(value):
    with pytest.raises(ValueError):
        validate_output_path(value)


def test_names_preserve_directories_extensions_and_avoid_collisions():
    names = OutputNames()
    assert names.reserve(output_path('家庭', '2026/CON.jpg')) == '家庭/2026/_CON.jpg'
    assert names.reserve(output_path('家庭', '2026/con.jpg')) == '家庭/2026/_con (2).jpg'
    assert names.reserve(output_path('家庭', '2026/a?.mov')) == '家庭/2026/a_.mov'
    assert names.reserve(output_path('家庭', '2026/a*.mov')) == '家庭/2026/a_ (2).mov'


@pytest.mark.parametrize('ids', [[], [True], [1, 1], [0], ['1'], [2**63], list(range(1, 502))])
def test_selection_is_bounded_and_strict(ids):
    with pytest.raises(ValueError):
        validate_asset_ids(ids)


def test_verified_chunks_withhold_completion_on_digest_mismatch(tmp_path):
    path = tmp_path / 'original.jpg'
    content = b'a' * (256 * 1024 + 7)
    path.write_bytes(content)
    stat = path.stat()
    chunks = verified_chunks(path, size=len(content), mtime_ns=stat.st_mtime_ns,
                             sha256=hashlib.sha256(content).hexdigest())
    assert b''.join(chunks) == content
    chunks = verified_chunks(path, size=len(content), mtime_ns=stat.st_mtime_ns, sha256='0' * 64)
    assert next(chunks) == content[:256 * 1024]
    with pytest.raises(ValueError):
        next(chunks)


def test_verified_chunks_reject_changed_observation(tmp_path):
    path = tmp_path / 'original.mov'
    path.write_bytes(b'abc')
    old = path.stat()
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns + 1_000_000_000))
    with pytest.raises(ValueError):
        list(verified_chunks(path, size=3, mtime_ns=old.st_mtime_ns,
                             sha256=hashlib.sha256(b'abc').hexdigest()))


def test_plan_only_reads_selected_assets_and_keeps_live_pair_physical(tmp_path):
    import sqlite3
    from contextlib import contextmanager

    from photo_search.photo_export import create_plan

    root = tmp_path / 'library'
    root.mkdir()
    still = root / 'IMG.jpg'
    movie = root / 'IMG.MOV'
    still.write_bytes(b'still')
    movie.write_bytes(b'motion')
    con = sqlite3.connect(':memory:')
    con.row_factory = sqlite3.Row
    con.executescript('''
      CREATE TABLE assets(asset_id INTEGER,sha256 TEXT,byte_size INTEGER);
      CREATE TABLE source_roots(source_id INTEGER,display_name TEXT,root_path TEXT,status TEXT);
      CREATE TABLE file_locations(location_id INTEGER,asset_id INTEGER,source_id INTEGER,
        relative_path TEXT,path_key TEXT,size INTEGER,mtime_ns INTEGER,availability TEXT);
      CREATE TABLE asset_live_photo_pairs(still_location_id INTEGER,still_asset_id INTEGER,
        still_revision TEXT,still_size INTEGER,still_mtime_ns INTEGER,parser_version INTEGER,
        status TEXT,pair_format TEXT,motion_source_id INTEGER,motion_relative_path TEXT,
        motion_revision TEXT,motion_size INTEGER,motion_mtime_ns INTEGER,content_identifier TEXT);
    ''')
    sha = hashlib.sha256(b'still').hexdigest()
    motion_sha = hashlib.sha256(b'motion').hexdigest()
    con.execute('INSERT INTO assets VALUES (1,?,5)', (sha,))
    con.execute('INSERT INTO source_roots VALUES (1,?,?,?)', ('图库', str(root), 'ONLINE'))
    con.execute('INSERT INTO file_locations VALUES (10,1,1,?,?,?,?,?)',
                ('IMG.jpg', 'img.jpg', 5, still.stat().st_mtime_ns, 'PRESENT'))
    con.execute('INSERT INTO asset_live_photo_pairs VALUES (10,1,?,?,?,?,?,?,?,?,?,?,?,?)',
                (sha, 5, still.stat().st_mtime_ns, 2, 'READY', 'APPLE', 1, 'IMG.MOV',
                 motion_sha, 6, movie.stat().st_mtime_ns, 'pair-1'))
    class Catalog:
        @contextmanager
        def read_snapshot(self):
            yield con
    plan = create_plan(Catalog(), [1])
    assert [(item['kind'], item['relative_path']) for item in plan['files']] == [
        ('original', '图库/IMG.jpg'), ('apple_motion', '图库/IMG.MOV')]
    con.execute('UPDATE asset_live_photo_pairs SET still_location_id=20')
    plan = create_plan(Catalog(), [1])
    assert [item['kind'] for item in plan['files']] == ['original']
    con.close()


def test_file_directory_conflict_keeps_both_paths():
    names = OutputNames()
    assert names.reserve('图库/folder') == '图库/folder'
    assert names.reserve('图库/folder/a.jpg') == '图库/folder (2)/a.jpg'
    assert names.reserve('图库/folder/b.jpg') == '图库/folder (2)/b.jpg'
    assert names.reserve('图库/folder (2)') == '图库/folder (2) (2)'


def test_growth_after_first_chunk_never_yields_the_expected_last_chunk(tmp_path):
    path = tmp_path / 'growing.mov'
    content = b'x' * (256 * 1024 + 3)
    path.write_bytes(content)
    observation = path.stat()
    chunks = verified_chunks(path, size=len(content), mtime_ns=observation.st_mtime_ns,
                             sha256=hashlib.sha256(content).hexdigest())
    assert next(chunks) == content[:256 * 1024]
    with path.open('ab') as stream:
        stream.write(b'new')
    with pytest.raises(ValueError):
        next(chunks)


def test_renamed_directory_does_not_merge_existing_directory():
    names = OutputNames()
    assert names.reserve('图库/folder') == '图库/folder'
    assert names.reserve('图库/folder (2)/b.jpg') == '图库/folder (2)/b.jpg'
    assert names.reserve('图库/folder/a.jpg') == '图库/folder (3)/a.jpg'
    assert names.reserve('图库/folder/c.jpg') == '图库/folder (3)/c.jpg'


def test_existing_directory_does_not_merge_earlier_renamed_directory():
    names = OutputNames()
    assert names.reserve('图库/folder') == '图库/folder'
    assert names.reserve('图库/folder/a.jpg') == '图库/folder (2)/a.jpg'
    assert names.reserve('图库/folder (2)/b.jpg') == '图库/folder (2) (2)/b.jpg'


def test_controlled_handle_reads_only_current_observed_file(tmp_path):
    from photo_search.api.files import ControlledLocation
    from photo_search.photo_export import open_controlled, verified_controlled_chunks

    root = tmp_path / 'root'
    root.mkdir()
    path = root / 'original.jpg'
    path.write_bytes(b'original')
    info = path.stat()
    location = ControlledLocation(1, 1, 'original.jpg', str(root), path, info.st_size, info.st_mtime_ns)
    with open_controlled(location) as handle:
        assert handle.read() == b'original'
    assert b''.join(verified_controlled_chunks(location, hashlib.sha256(b'original').hexdigest())) == b'original'
    path.write_bytes(b'changed!')
    with pytest.raises(ValueError):
        list(verified_controlled_chunks(location, hashlib.sha256(b'original').hexdigest()))


def test_controlled_open_refuses_changed_target(tmp_path):
    from photo_search.api.files import ControlledLocation
    from photo_search.photo_export import open_controlled

    root = tmp_path / 'root'
    root.mkdir()
    outside = tmp_path / 'elsewhere.jpg'
    outside.write_bytes(b'data')
    info = outside.stat()
    location = ControlledLocation(1, 1, '../elsewhere.jpg', str(root), outside, info.st_size, info.st_mtime_ns)
    with pytest.raises(Exception):
        open_controlled(location)


def test_500_asset_snapshot_uses_bounded_queries():
    import sqlite3
    from contextlib import contextmanager

    from photo_search.photo_export import read_selection

    con = sqlite3.connect(':memory:')
    con.row_factory = sqlite3.Row
    con.executescript('''
      CREATE TABLE assets(asset_id INTEGER,sha256 TEXT,byte_size INTEGER);
      CREATE TABLE source_roots(source_id INTEGER,display_name TEXT,root_path TEXT,status TEXT);
      CREATE TABLE file_locations(location_id INTEGER,asset_id INTEGER,source_id INTEGER,
        relative_path TEXT,path_key TEXT,size INTEGER,mtime_ns INTEGER,availability TEXT);
      CREATE TABLE asset_live_photo_pairs(still_location_id INTEGER);
    ''')
    con.executemany('INSERT INTO assets VALUES (?,?,0)', [(i, f'{i:064x}') for i in range(1, 501)])
    statements = []
    con.set_trace_callback(statements.append)

    class Catalog:
        @contextmanager
        def read_snapshot(self):
            yield con

    assets, locations, pairs, sources = read_selection(Catalog(), list(range(1, 501)))
    assert len(assets) == 500
    assert (locations, pairs, sources) == ([], [], [])
    assert len(statements) == 4
    con.close()


def test_live_companion_reuses_directory_alias():
    names = OutputNames()
    assert names.reserve('library/folder') == 'library/folder'
    assert names.reserve('library/folder/photo.jpg') == 'library/folder (2)/photo.jpg'
    assert names.reserve('library/folder/photo.MOV') == 'library/folder (2)/photo.MOV'
