"""Synthetic candidate-query equivalence and bounded-work regression tests."""

import sqlite3
from collections import defaultdict
from contextlib import contextmanager

import pytest

from photo_search.taken_time import service
from photo_search.taken_time.extract import input_revision_for, observation_digest


class SyntheticCatalog:
    def __init__(self, count=12, path=":memory:"):
        self.connection = sqlite3.connect(path, isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(
            "CREATE TABLE assets (asset_id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL);"
            "CREATE TABLE file_locations (location_id INTEGER PRIMARY KEY, asset_id INTEGER, "
            "source_id INTEGER, availability TEXT, size INTEGER, mtime_ns INTEGER);"
            "CREATE INDEX idx_file_locations_asset ON file_locations(asset_id);"
        )
        self.connection.executemany(
            "INSERT INTO assets VALUES (?, ?)", ((i, f"hash-{i}") for i in range(1, count + 1))
        )
        # ID 1 has no location, ID 2 has locations in both sources, including MISSING.
        self.connection.executemany(
            "INSERT INTO file_locations VALUES (?, ?, ?, ?, ?, ?)",
            [(i, i, 1 if i % 2 == 0 else 2, 'PRESENT', i * 10, i * 100)
             for i in range(2, count + 1)] + [(count + 1, 2, 2, 'MISSING', 77, 888)],
        )
        self.calls = []
        self.rows = []

    @contextmanager
    def read_snapshot(self):
        self.connection.execute("BEGIN DEFERRED")
        try:
            yield self.connection
        finally:
            self.connection.execute("COMMIT")

    def read_all(self, sql, params=()):
        rows = self.connection.execute(sql, params).fetchall()
        self.calls.append((sql, params))
        self.rows.extend(rows)
        return rows


def old_targets(catalog, ids=None, source=None, limit=None):
    """Reference: pre-change SQL and Python grouping/filtering."""
    where = ("WHERE a.asset_id IN (SELECT asset_id FROM file_locations WHERE source_id = ?) "
             if source is not None else "")
    rows = catalog.read_all(
        service._TARGET_SQL.format(target_filter=where), () if source is None else (source,)
    )
    grouped = defaultdict(list)
    hashes = {}
    for row in rows:
        asset = int(row['asset_id'])
        hashes[asset] = row['sha256']
        if row['location_id'] is not None:
            grouped[asset].append(row)
    wanted = None if ids is None else set(ids)
    result = [
        {'asset_id': asset, 'input_revision': input_revision_for(
            hashes[asset], observation_digest(grouped[asset]))}
        for asset in sorted(hashes) if wanted is None or asset in wanted
    ]
    return result if limit is None else result[:max(0, int(limit))]


@pytest.mark.parametrize('ids', [None, [], [2], [9, 2, 1, 2, 999], [1, 2**63, -(2**63)-1], [2**63], list(range(1, 13))])
@pytest.mark.parametrize('source', [None, 1, 2, 9])
@pytest.mark.parametrize('limit', [None, 0, 1, 3, -1])
def test_matches_original(ids, source, limit):
    catalog = SyntheticCatalog()
    expected = old_targets(catalog, ids, source, limit)
    catalog.calls.clear()
    catalog.rows.clear()
    assert service.taken_time_targets(catalog, asset_ids=ids, source_id=source, limit=limit) == expected
    if ids == []:
        assert not catalog.calls
    elif ids is not None:
        assert {row['asset_id'] for row in catalog.rows} <= set(ids)
        assert len(catalog.calls) == (1 if any(-(1 << 63) <= i < (1 << 63) for i in ids) else 0)


def test_chunking_order_and_variable_limit():
    catalog = SyntheticCatalog(5000)
    catalog.connection.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)
    ids = list(range(5000, 0, -1)) + [2, 2, 99999]
    expected = old_targets(catalog, ids, source=2, limit=1000)
    catalog.calls.clear()
    catalog.rows.clear()
    actual = service.taken_time_targets(catalog, asset_ids=ids, source_id=2, limit=1000)
    assert actual == expected
    assert len(catalog.calls) == 6
    assert all(len(params) <= 901 for _, params in catalog.calls)


def test_missing_and_other_source_observations_change_revision():
    catalog = SyntheticCatalog()
    original = service.taken_time_targets(catalog, asset_ids=[1, 2], source_id=1)
    assert [item['asset_id'] for item in original] == [2]
    assert service.taken_time_targets(catalog, asset_ids=[1])[0] == old_targets(catalog, [1])[0]
    catalog.connection.execute("UPDATE file_locations SET mtime_ns=999 WHERE asset_id=2 AND availability='MISSING'")
    changed = service.taken_time_targets(catalog, asset_ids=[2], source_id=1)
    assert changed != original
    assert changed == old_targets(catalog, [2], source=1)


def test_plan_uses_candidate_and_location_indexes():
    catalog = SyntheticCatalog()
    service.taken_time_targets(catalog, asset_ids=[2], source_id=1)
    sql, params = catalog.calls[0]
    plan = ' '.join(row[3] for row in catalog.connection.execute('EXPLAIN QUERY PLAN ' + sql, params))
    assert 'SEARCH a USING INTEGER PRIMARY KEY' in plan
    assert 'idx_file_locations_asset' in plan


def test_multiple_batches_share_snapshot_during_source_change(tmp_path):
    path = tmp_path / "catalog.sqlite"
    catalog = SyntheticCatalog(901, path)
    catalog.connection.execute("PRAGMA journal_mode=WAL")
    writer = sqlite3.connect(path, isolation_level=None)
    original = catalog.read_all

    def interleaved(sql, params=()):
        rows = original(sql, params)
        if len(catalog.calls) == 1:
            writer.execute("BEGIN")
            writer.execute("UPDATE file_locations SET source_id=2 WHERE asset_id=2")
            writer.execute("UPDATE file_locations SET source_id=1 WHERE asset_id=901")
            writer.execute("COMMIT")
        return rows

    catalog.read_all = interleaved
    try:
        targets = service.taken_time_targets(catalog, asset_ids=list(range(1, 902)), source_id=1)
        ids = {item["asset_id"] for item in targets}
        assert 2 in ids and 901 not in ids
        assert len(catalog.calls) == 2
    finally:
        writer.close()
        catalog.connection.close()
