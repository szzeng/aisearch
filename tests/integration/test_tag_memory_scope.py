from __future__ import annotations

import datetime as dt

import pytest

from photo_search.api.errors import ApiError
from photo_search.catalog.db import Catalog
from photo_search.tags import create_personal, decide, library_identity
from photo_search.tags import memories as subject
from photo_search.taken_time import contract


@pytest.fixture
def catalog(tmp_path):
    instance = Catalog.open(data_root=tmp_path / "data")
    with instance.write() as db:
        db.execute(
            "INSERT INTO source_roots(display_name,root_path,status) VALUES('x','x','ONLINE')"
        )
    yield instance
    instance.close()


def _asset(cat, name, date):
    import hashlib

    with cat.write() as db:
        cursor = db.execute(
            "INSERT INTO assets(sha256,byte_size,created_at,state) VALUES(?,1,1,'ACTIVE')",
            (hashlib.sha256(name.encode()).hexdigest(),),
        )
        asset = cursor.lastrowid
        stamp = contract.civil_key(date.year, date.month, date.day, date.hour, date.minute)
        db.execute(
            "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) "
            "VALUES(?,?,'EXIF_ORIGINAL','HIGH')",
            (asset, stamp),
        )
        db.execute(
            "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
            "VALUES(1,?,?,?,1,1,'PRESENT')",
            (name + ".jpg", name, asset),
        )
    return asset


def _tag(cat, name, ids):
    identity = library_identity(cat.connection)
    tag = create_personal(cat, identity, name, request_id="create-" + name)
    decide(
        cat,
        identity,
        tag_id=tag,
        asset_ids=ids,
        action="INCLUDE",
        expected_version=0,
        request_id="include-" + name,
    )
    return tag


def test_annual_samples_bound_future_exclusion_and_card_dedup(catalog, monkeypatch):
    monkeypatch.setattr(subject.memories, "_service_day", lambda: dt.date(2026, 6, 15))
    ids = [_asset(catalog, str(y), dt.datetime(y, 2, 12, 12)) for y in (2023, 2024, 2025, 2026)]
    future = _asset(catalog, "future", dt.datetime(2026, 10, 1))
    a = _tag(catalog, "a", ids + [future])
    _tag(catalog, "b", ids)
    out = subject.memory_themes(catalog)
    assert [i["tag_id"] for i in out["items"]] == [a]
    assets = out["items"][0]["assets"]
    assert {i["year"] for i in assets} == {2023, 2024, 2025, 2026}
    assert future not in [i["asset_id"] for i in assets]
    assert all("cached-thumbnail" in i["thumbnail_url"] for i in assets)


def test_cross_year_burst_does_not_count_as_two_years(catalog, monkeypatch):
    monkeypatch.setattr(subject.memories, "_service_day", lambda: dt.date(2026, 6, 15))
    ids = [_asset(catalog, str(d), d) for d in (dt.datetime(2024, 12, 31), dt.datetime(2025, 1, 1))]
    _tag(catalog, "trip", ids)
    assert subject.memory_themes(catalog)["items"] == []


class Discovery:
    def __init__(self, event):
        self.event = event
        self.rechecked = False

    def run(self, catalog, **kwargs):
        assert kwargs == dict(
            action="read", target_event_id="e", include_covers=False, include_locations=False
        )
        return {"events": [self.event], "updating": False}

    def _assert_event_current(self, db, event_id, event, ignored):
        assert event_id == "e" and ignored is None
        self.rechecked = True


def test_event_scope_times_manual_cover_and_disabling(catalog, monkeypatch):
    dates = [
        dt.datetime(2025, 3, 1, 10, 0),
        dt.datetime(2025, 3, 1, 10, 20),
        dt.datetime(2025, 3, 2, 10, 0),
    ]
    ids = [_asset(catalog, str(i), date) for i, date in enumerate(dates)]
    tag = _tag(catalog, "event", ids)
    event = {
        "event_id": "e",
        "start": contract.civil_key(2025, 3, 1),
        "end": contract.civil_key(2025, 3, 2),
        "preview": ids,
    }
    discovery = Discovery(event)
    out = subject.event_themes(catalog, discovery=discovery, event_id="e")
    assert discovery.rechecked and out["items"] == [{"tag_id": tag, "name": "event"}]
    assert out["suggested_cover"]["asset_id"] in ids[:2]
    monkeypatch.setattr(
        subject, "manual_covers", lambda db, events: events[0].update(manual_cover=True)
    )
    assert (
        subject.event_themes(catalog, discovery=discovery, event_id="e")["suggested_cover"] is None
    )
    with catalog.write() as db:
        db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (ids[1],))
    assert subject.event_themes(catalog, discovery=discovery, event_id="e")["items"] == []
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
    with pytest.raises(ApiError):
        subject.memory_themes(catalog)


def test_event_adjacent_bucket_boundary_is_not_two_periods(catalog):
    dates = [dt.datetime(2025, 3, 1, 10, 9, 59), dt.datetime(2025, 3, 1, 10, 10)]
    ids = [_asset(catalog, f"boundary-{i}", date) for i, date in enumerate(dates)]
    _tag(catalog, "burst", ids)
    event = {
        "event_id": "e",
        "start": contract.civil_key(2025, 3, 1),
        "end": contract.civil_key(2025, 3, 2),
        "preview": ids,
    }
    assert subject.event_themes(catalog, discovery=Discovery(event), event_id="e")["items"] == []


def test_event_theme_ranking_counts_separated_periods_not_burst_size(catalog):
    start = dt.datetime(2025, 3, 1, 10)
    offsets = [0, 1, 2, 3, 4, 600, 1200]
    ids = [_asset(catalog, f"rank-{i}", start + dt.timedelta(seconds=i)) for i in offsets]
    burst = _tag(catalog, "burst", ids[:6])
    spread = _tag(catalog, "spread", [ids[0], ids[5], ids[6]])
    event = {
        "event_id": "e",
        "start": contract.civil_key(2025, 3, 1),
        "end": contract.civil_key(2025, 3, 2),
        "preview": ids,
    }
    result = subject.event_themes(catalog, discovery=Discovery(event), event_id="e")
    assert [item["tag_id"] for item in result["items"]] == [spread, burst]


def test_sample_limits_index_plan_and_cancellation(catalog, monkeypatch):
    import threading

    monkeypatch.setattr(subject.memories, "_service_day", lambda: dt.date(2026, 6, 15))
    original = subject.memories._range_batches
    calls = []

    def track(db, ranges, limit, **kwargs):
        calls.append((len(ranges), limit))
        return original(db, ranges, limit, **kwargs)

    monkeypatch.setattr(subject.memories, "_range_batches", track)
    subject.memory_themes(catalog)
    assert len(calls) == 12 and all(n <= 48 and limit == 1 for n, limit in calls)
    plan = catalog.connection.execute(
        "EXPLAIN QUERY PLAN SELECT asset_id FROM asset_metadata INDEXED BY idx_asset_metadata_capture "
        "WHERE time_source=? AND taken_at_sort>=? AND taken_at_sort<? "
        "ORDER BY taken_at_sort,asset_id LIMIT 1",
        ("EXIF_ORIGINAL", 0, 100),
    ).fetchall()
    assert any("idx_asset_metadata_capture" in row[3] and "SEARCH" in row[3] for row in plan)
    cancelled = threading.Event()
    cancelled.set()
    catalog._catalog_cancel_event = cancelled
    with pytest.raises(subject.memories.MemoriesCancelled):
        subject.memory_themes(catalog)


def test_budget_failure_is_retryable_and_members_use_asset_index(catalog, monkeypatch):
    asset = _asset(catalog, "indexed", dt.datetime(2025, 1, 1))
    _tag(catalog, "indexed", [asset])
    sql = []
    catalog.connection.set_trace_callback(sql.append)
    with catalog.read_snapshot() as db:
        assert subject._members(db, [asset], None)
    catalog.connection.set_trace_callback(None)
    query = next(q for q in sql if q.lstrip().startswith("WITH sample AS MATERIALIZED"))
    plan = catalog.connection.execute("EXPLAIN QUERY PLAN " + query).fetchall()
    assert any("idx_asset_tags_asset" in row[3] and "SEARCH" in row[3] for row in plan)

    def exceed(*args, **kwargs):
        raise subject.memories.MemoriesBudgetExceeded()

    monkeypatch.setattr(subject.memories, "_range_batches", exceed)
    with pytest.raises(ApiError) as exc:
        subject.memory_themes(catalog)
    assert exc.value.status == 503


def test_compatible_machine_members_and_manual_exclusion(tmp_path):
    from photo_search.tags.runs import Rule
    from tests.integration import test_auto_tags_runs as fixture

    root = tmp_path / "machine"
    identity, _ = fixture.seed(root)
    with Catalog.open(data_root=root) as cat:
        tag = fixture.tag_id(cat, "T099")
        with cat.read_snapshot() as db:
            assert tag not in subject._members(db, [1, 2, 3], None)
        job = fixture.runner(cat, identity)
        assert (
            fixture.finish(job, job.start(fixture.SPACE, [Rule("T099", ("x",), 0.5)]))["state"]
            == "PUBLISHED"
        )
        with cat.read_snapshot() as db:
            assert subject._members(db, [1, 2, 3], None)[tag]["ids"] == {1, 2}
        decide(
            cat,
            identity,
            tag_id=tag,
            asset_ids=[1],
            action="EXCLUDE",
            expected_version=cat.connection.execute(
                "SELECT member_version FROM tags WHERE tag_id=?", (tag,)
            ).fetchone()[0],
            request_id="exclude-machine",
        )
        with cat.read_snapshot() as db:
            assert subject._members(db, [1, 2, 3], None)[tag]["ids"] == {2}
        with cat.write() as db:
            db.execute("UPDATE index_generations SET is_active=0")
        with cat.read_snapshot() as db:
            assert tag not in subject._members(db, [1, 2, 3], None)


def test_event_time_change_during_recheck_maps_to_pending(catalog):
    event = {"event_id": "e", "start": 0, "end": 1, "preview": []}
    discovery = Discovery(event)

    def stale(*args):
        raise subject.EventTimeNotReady()

    discovery._assert_event_current = stale
    with pytest.raises(ApiError) as exc:
        subject.event_themes(catalog, discovery=discovery, event_id="e")
    assert exc.value.status == 409
    assert exc.value.code == "PHOTO_EVENTS_TIME_PENDING"


def _seed_dense(cat, name):
    lib = library_identity(cat.connection)
    tags = [create_personal(cat, lib, name + str(i), request_id="tag" + str(i)) for i in range(4)]
    slots = [(y, m, d) for y in range(2015, 2027) for m in range(1, 13) for d in (2, 10, 18, 26)]
    with cat.write() as db:
        db.execute(
            "INSERT INTO source_roots(display_name,root_path,status) VALUES('synthetic','/none','ONLINE')"
        )
        db.executemany(
            "INSERT INTO assets(sha256,byte_size,created_at,state) VALUES(?,1,1,'ACTIVE')",
            ((f"{i:064x}",) for i in range(6576)),
        )
        db.executemany(
            "INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence) VALUES(?,?,'EXIF_ORIGINAL','HIGH')",
            ((i, contract.civil_key(*slot)) for i, slot in enumerate(slots, 1)),
        )
        db.execute(
            "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) SELECT 1,asset_id||'.jpg',asset_id||'.jpg',asset_id,1,1,'PRESENT' FROM assets"
        )
        for tag in tags:
            db.execute(
                "INSERT INTO asset_tags(asset_id,tag_id,source,decision) SELECT asset_id,?,'USER','INCLUDE' FROM assets",
                (tag,),
            )
    return lib


def test_dense_two_libraries(tmp_path, monkeypatch):
    monkeypatch.setattr(subject.memories, "_service_day", lambda: dt.date(2026, 12, 31))
    with (
        Catalog.open(data_root=tmp_path / "one") as a,
        Catalog.open(data_root=tmp_path / "two") as b,
    ):
        ia, ib = _seed_dense(a, "AAA"), _seed_dense(b, "BBB")
        assert ia != ib
        for cat, lib, label in [(a, ia, "AAA"), (b, ib, "BBB"), (a, ia, "AAA")]:
            db = cat.connection
            initial = db.total_changes
            calls = []
            db.set_trace_callback(calls.append)
            try:
                data = subject.memory_themes(cat)
            finally:
                db.set_trace_callback(None)
            assert data["library_id"] == lib and len(data["items"]) == 3
            assert db.total_changes == initial
            assets = []
            for item in data["items"]:
                assert item["name"].startswith(label)
                assert {row["year"] for row in item["assets"]} == set(range(2015, 2027))
                assets.extend(row["asset_id"] for row in item["assets"])
            assert len(set(assets)) == len(assets) == 36 and max(assets) <= 576
            plans = [q for q in calls if "idx_asset_tags_asset" in q]
            assert len(plans) == 1
            details = [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + plans[0])]
            assert sum("idx_asset_tags_asset (asset_id=?)" in line for line in details) == 2, (
                details
            )
            assert not any("SCAN candidate" in line for line in details)
        with a.write() as db:
            db.execute("UPDATE file_locations SET availability='MISSING'")
        assert subject.memory_themes(a)["items"] == []
        assert len(subject.memory_themes(b)["items"]) == 3
