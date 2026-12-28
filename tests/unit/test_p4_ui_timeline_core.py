"""Focused P4 UI timeline query and cursor contract tests using isolated catalogs."""

from __future__ import annotations

from datetime import datetime

import pytest
from conftest import ApiEnv
from p2_search_fixtures import assign_place, install_source_places
from p3_persons_page_fixtures import add_link, add_person, seed_library
from p4_time_fixtures import assets_by_basename, run_extraction, write_exif_jpeg, write_plain_jpeg

from photo_search.api.errors import ApiError
from photo_search.api.timeline import timeline_page, timeline_periods
from photo_search.catalog import store as catalog_store
from photo_search.persons.collections import create_collection, delete_collection, edit_members
from photo_search.persons.service import PersonService
from photo_search.places import revision
from photo_search.places.albums import album_member_ids
from photo_search.places.timeline import _in_ids


def seed_timeline(env: ApiEnv) -> tuple[int, dict[str, int]]:
    write_exif_jpeg(env.library / "同日A.jpg", original="2022:02:28 23:59:59", color=(20, 30, 40))
    write_exif_jpeg(env.library / "同日B.jpg", original="2022:02:28 23:59:59", color=(60, 70, 80))
    write_exif_jpeg(env.library / "仅根时间.jpg", root="2019:01:02 03:04:05", color=(90, 100, 110))
    write_plain_jpeg(env.library / "已抽取无日期.jpg")
    write_exif_jpeg(env.library / "待抽取.jpg", original="2023:03:04 05:06:07", color=(130, 140, 150))
    source = env.register_source()
    env.scan(source["source_id"])
    ids = assets_by_basename(env.service.catalog)
    run_extraction(env.service.catalog, asset_ids=[ids[name] for name in ids if name != "待抽取.jpg"])
    return int(source["source_id"]), ids


def test_timeline_buckets_keyset_periods_and_direct_year_seek(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    page1 = timeline_page(catalog, kind="all", limit=2)
    page2 = timeline_page(catalog, kind="all", cursor=page1["next_cursor"], limit=2)
    page3 = timeline_page(catalog, kind="all", cursor=page2["next_cursor"], limit=2)
    found = [item["asset_id"] for page in (page1, page2, page3) for item in page["assets"]]
    assert found == [ids["同日B.jpg"], ids["同日A.jpg"], ids["已抽取无日期.jpg"], ids["仅根时间.jpg"], ids["待抽取.jpg"]]
    assert len(found) == len(set(found)) == 5
    reverse_inclusive = timeline_page(catalog, before_anchor=page3["assets"][0]["anchor"], limit=3)
    assert [item["asset_id"] for item in reverse_inclusive["assets"]] == found[2:5]
    reverse_exclusive = timeline_page(catalog, before_cursor=reverse_inclusive["assets"][0]["anchor"], limit=2)
    assert [item["asset_id"] for item in reverse_exclusive["assets"]] == found[:2]
    assert page1["assets"][0]["display_time"] == "2022-02-28T23:59:59.000"
    assert page1["assets"][0]["group_key"] == "2022-02-28"
    assert page2["assets"][0]["date_state"] == "unknown"
    assert page3["assets"][0]["date_state"] == "pending"
    assert all(item["thumbnail_url"].endswith(f"/{item['asset_id']}/thumbnail") for page in (page1, page2, page3) for item in page["assets"])

    periods = timeline_periods(catalog, kind="all", time_basis="capture")
    assert periods["counts"] == {"effective_total": 5, "trusted": 2, "unknown": 2, "pending": 1}
    assert periods["counts_conserve"] is True
    assert periods["years"] == [{"year": 2022, "count": 2}]
    months = timeline_periods(catalog, kind="source", source_id=source_id, year=2022)
    assert months["months"] == [{"month": 2, "count": 2}]
    assert [item["asset_id"] for item in timeline_page(catalog, year=2022, month=2)["assets"]] == [ids["同日B.jpg"], ids["同日A.jpg"]]
    assert {item["date_state"] for item in timeline_page(catalog, bucket="unknown")["assets"]} == {"unknown"}
    assert {item["date_state"] for item in timeline_page(catalog, bucket="pending")["assets"]} == {"pending"}


def test_timeline_uses_present_registered_path_and_preserves_pagination(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    asset_id = ids["同日A.jpg"]
    other_root = api_env.tmp_path / "旅行图库"
    other_root.mkdir()
    other_source = api_env.register_source("other", other_root)
    catalog = api_env.service.catalog
    with catalog.write() as connection:
        connection.execute(
            "UPDATE file_locations SET availability='MISSING' WHERE asset_id=? AND source_id=?",
            (asset_id, source_id),
        )
        connection.execute(
            "INSERT INTO file_locations(source_id, relative_path, path_key, asset_id, size, mtime_ns, availability) "
            "VALUES (?, ?, ?, ?, 0, 0, 'PRESENT')",
            (other_source["source_id"], "深圳/IMG_20261014_102530.CR2", "深圳\\img_20261014_102530.cr2", asset_id),
        )
        missing_path_id = int(connection.execute(
            "INSERT INTO assets(sha256, byte_size, created_at) VALUES (?, 0, ?) RETURNING asset_id",
            ("f" * 64, api_env.clock()),
        ).fetchone()[0])

    first = timeline_page(catalog, limit=1)
    second = timeline_page(catalog, cursor=first["next_cursor"], limit=1)
    item = next(value for page in (first, second) for value in page["assets"] if value["asset_id"] == asset_id)
    expected_root = str(other_root).replace("/", "\\")
    assert item["current_location"] == {
        "source_id": other_source["source_id"], "source_display_name": "other",
        "relative_path": "深圳/IMG_20261014_102530.CR2", "availability": "PRESENT",
    }
    assert item["location_count"] == 2
    assert item["filename"] == "IMG_20261014_102530.CR2"
    assert item["directory_path"] == expected_root + "\\深圳\\"
    assert item["directory_path"] + item["filename"] == expected_root + "\\深圳\\IMG_20261014_102530.CR2"
    assert first["next_cursor"] and len(first["assets"]) == len(second["assets"]) == 1
    without_location = next(
        value for value in timeline_page(catalog, time_basis="library", limit=20)["assets"]
        if value["asset_id"] == missing_path_id
    )
    assert without_location["filename"] == without_location["directory_path"] == ""
    assert without_location["current_location"] is None
    assert without_location["location_count"] == 0
    with catalog.write() as connection:
        connection.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (asset_id,))
    missing = next(value for value in timeline_page(catalog, time_basis="library", limit=20)["assets"]
                   if value["asset_id"] == asset_id)
    assert missing["location_count"] == 2
    assert missing["current_location"]["source_id"] == source_id
    assert missing["current_location"]["availability"] == "MISSING"


def test_place_timeline_matches_legacy_members_and_invalidates_changed_cursor(api_env: ApiEnv) -> None:
    for number in range(4):
        write_exif_jpeg(
            api_env.library / f"place-timeline-{number}.jpg",
            original=f"2021:0{number + 1}:10 12:00:00",
            color=(20 + number * 20, 60, 90),
        )
    source = api_env.register_source()
    api_env.scan(int(source["source_id"]))
    ids = assets_by_basename(api_env.service.catalog)
    places = install_source_places(api_env.service.catalog)
    city_id = places["tokyo"]
    for number in range(3):
        assign_place(
            api_env.service.catalog,
            asset_id=ids[f"place-timeline-{number}.jpg"],
            place_id=city_id,
            request_id=f"place-timeline-assign-{number}",
        )

    catalog = api_env.service.catalog
    old_ids, old_scope = album_member_ids(
        catalog, api_env.service.data_root, kind="city", key=str(city_id)
    )
    expected = sorted(ids[f"place-timeline-{number}.jpg"] for number in range(3))
    assert old_ids == expected

    first = timeline_page(
        catalog, kind="place", place_kind="city", place_key=str(city_id),
        data_root=api_env.service.data_root, time_basis="library", limit=2,
    )
    second = timeline_page(
        catalog, kind="place", place_kind="city", place_key=str(city_id),
        data_root=api_env.service.data_root, time_basis="library",
        cursor=first["next_cursor"], limit=2,
    )
    actual = [item["asset_id"] for page in (first, second) for item in page["assets"]]
    assert set(actual) == set(old_ids)
    assert len(actual) == len(set(actual)) == len(old_ids) == 3
    assert first["place_revisions"]["catalog_filter_revision"] == old_scope["catalog_filter_revision"]

    periods = timeline_periods(
        catalog, kind="place", place_kind="city", place_key=str(city_id),
        data_root=api_env.service.data_root, time_basis="library",
    )
    assert periods["counts"]["effective_total"] == len(old_ids)
    assert periods["counts_conserve"] is True

    assign_place(
        catalog, asset_id=ids["place-timeline-3.jpg"], place_id=city_id,
        request_id="place-timeline-assign-revision",
    )
    with pytest.raises(ApiError) as stale:
        timeline_page(
            catalog, kind="place", place_kind="city", place_key=str(city_id),
            data_root=api_env.service.data_root, time_basis="library",
            cursor=first["next_cursor"], limit=2,
        )
    assert stale.value.code == "CATALOG_FILTER_REVISION_STALE"


def test_province_place_id_predicate_does_not_consume_sqlite_bind_slots(api_env: ApiEnv) -> None:
    sql, params = _in_ids("p.place_id", list(range(1, 1201)))
    assert params == []
    assert len(sql) > 4500
    matched = api_env.service.catalog.read_all(
        f"WITH p(place_id) AS (SELECT 1) SELECT p.place_id FROM p WHERE {sql}"
    )
    assert [int(row["place_id"]) for row in matched] == [1]


def test_library_timeline_cursor_and_direct_year_month_seek(api_env: ApiEnv) -> None:
    _, _ = seed_timeline(api_env)
    catalog = api_env.service.catalog
    all_page = timeline_page(catalog, time_basis="library", limit=2)
    next_page = timeline_page(catalog, time_basis="library", cursor=all_page["next_cursor"], limit=2)
    assert [item["created_at"] for item in all_page["assets"] + next_page["assets"]] == sorted(
        [item["created_at"] for item in all_page["assets"] + next_page["assets"]], reverse=True
    )
    first = all_page["assets"][0]
    local = datetime.fromtimestamp(first["created_at"] / 1000).astimezone()
    sought = timeline_page(catalog, time_basis="library", seek_year=local.year,
                           seek_month=local.month, limit=2)
    assert sought["assets"]
    assert all(item["date_state"] == "library" for item in sought["assets"])


def test_timeline_cursor_stales_on_catalog_revision_and_rules_mismatch_is_pending(api_env: ApiEnv) -> None:
    _, _ = seed_timeline(api_env)
    catalog = api_env.service.catalog
    page = timeline_page(catalog, limit=1)
    with catalog.write() as connection:
        revision.bump_filter_revision(connection, cause="TEST_TIMELINE_CHANGE", now_ms=catalog.now_ms())
    with pytest.raises(ApiError) as stale:
        timeline_page(catalog, cursor=page["next_cursor"], limit=1)
    assert stale.value.code == "CATALOG_FILTER_REVISION_STALE"
    assert stale.value.status == 409
    with pytest.raises(ApiError) as stale_reverse:
        timeline_page(catalog, before_anchor=page["assets"][0]["anchor"], limit=1)
    assert stale_reverse.value.code == "CATALOG_FILTER_REVISION_STALE"
    repositioned = timeline_page(catalog, anchor=page["assets"][0]["anchor"], limit=1)
    assert repositioned["assets"][0]["asset_id"] == page["assets"][0]["asset_id"]

    with catalog.write() as connection:
        connection.execute("UPDATE metadata SET value='999' WHERE key='taken_time_rules_version'")
    periods = timeline_periods(catalog)
    assert periods["counts"] == {"effective_total": 5, "trusted": 0, "unknown": 0, "pending": 5}
    page = timeline_page(catalog, limit=10)
    assert {item["date_state"] for item in page["assets"]} == {"pending"}
    assert all(item["time_source"] is None and item["group_key"] is None for item in page["assets"])


def test_timeline_cursor_stales_after_real_capture_extraction_change(api_env: ApiEnv) -> None:
    _, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    first = timeline_page(catalog, limit=1)
    before = revision.read_filter_revision(catalog.connection)
    run_extraction(catalog, asset_ids=[ids["待抽取.jpg"]])
    after_change = revision.read_filter_revision(catalog.connection)
    assert after_change == before + 1
    with pytest.raises(ApiError) as stale:
        timeline_page(catalog, cursor=first["next_cursor"], limit=1)
    assert stale.value.code == "CATALOG_FILTER_REVISION_STALE"
    assert stale.value.status == 409
    run_extraction(catalog, asset_ids=[ids["待抽取.jpg"]])
    assert revision.read_filter_revision(catalog.connection) == after_change


def test_timeline_cursor_stales_after_scanned_new_photo(api_env: ApiEnv) -> None:
    source_id, _ = seed_timeline(api_env)
    catalog = api_env.service.catalog
    first = timeline_page(catalog, limit=1)
    before = revision.read_filter_revision(catalog.connection)

    for index, color in enumerate(((220, 20, 180), (25, 210, 40), (40, 80, 230))):
        write_exif_jpeg(
            api_env.library / f"扫描新增{index}.jpg",
            original=f"2024:05:0{index + 6} 07:08:09",
            color=color,
        )
    api_env.scan(source_id)

    after = revision.read_filter_revision(catalog.connection)
    assert after == before + 3
    events = catalog.read_all(
        "SELECT cause, changed_count FROM catalog_filter_revision_events "
        "WHERE revision > ? AND revision <= ? ORDER BY revision", (before, after)
    )
    assert [(str(row["cause"]), int(row["changed_count"])) for row in events] == [
        (revision.CAUSE_ASSET_ADDED, 1),
        (revision.CAUSE_ASSET_ADDED, 1),
        (revision.CAUSE_ASSET_ADDED, 1),
    ]
    with pytest.raises(ApiError) as stale:
        timeline_page(catalog, cursor=first["next_cursor"], limit=1)
    assert stale.value.code == "CATALOG_FILTER_REVISION_STALE"
    assert stale.value.status == 409


def test_changed_file_detachment_bumps_revision_in_observation_transaction(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    first = timeline_page(catalog, kind="source", source_id=source_id, limit=1)
    location = catalog.read_one(
        "SELECT location_id, relative_path, path_key, size, mtime_ns "
        "FROM file_locations WHERE source_id = ? AND asset_id = ?",
        (source_id, ids["同日A.jpg"]),
    )
    scan = catalog.read_one(
        "SELECT scan_id FROM scan_runs WHERE source_id = ? ORDER BY scan_id DESC LIMIT 1",
        (source_id,),
    )
    assert location is not None and scan is not None
    before = revision.read_filter_revision(catalog.connection)

    with catalog.write() as connection:
        catalog_store.observe_location_detailed(
            connection,
            source_id=source_id,
            scan_id=int(scan["scan_id"]),
            relative_path=str(location["relative_path"]),
            path_key=str(location["path_key"]),
            size=int(location["size"]) + 1,
            mtime_ns=int(location["mtime_ns"]) + 1,
            now_ms=catalog.now_ms(),
        )

    after = revision.read_filter_revision(catalog.connection)
    assert after == before + 1
    event = catalog.read_one(
        "SELECT cause FROM catalog_filter_revision_events WHERE revision = ?", (after,)
    )
    assert event is not None and event["cause"] == revision.CAUSE_ASSET_CONTENT_DETACHED
    with pytest.raises(ApiError) as stale:
        timeline_page(
            catalog, kind="source", source_id=source_id, cursor=first["next_cursor"], limit=1
        )
    assert stale.value.code == "CATALOG_FILTER_REVISION_STALE"


def test_mp4_detach_invalidates_source_position_snapshot(api_env: ApiEnv) -> None:
    source_id, _ = seed_timeline(api_env)
    catalog = api_env.service.catalog
    scan = catalog.read_one("SELECT scan_id FROM scan_runs WHERE source_id=? ORDER BY scan_id DESC LIMIT 1", (source_id,))
    with catalog.write() as db:
        asset_id = db.execute("SELECT COALESCE(MAX(asset_id),0)+1 FROM assets").fetchone()[0]
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1700000000000,'ACTIVE')", (asset_id, f"{asset_id + 100000:064x}"))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?, 'position-test.mp4','position-test.mp4',?,1,1,'PRESENT')", (source_id, asset_id))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?, 'missing-copy.mp4','missing-copy.mp4',?,1,1,'MISSING')", (source_id, asset_id))
    params = {"kind": "source", "source_id": source_id, "time_basis": "library", "media_type": "video"}
    old = timeline_page(catalog, navigation_range=True, position_summary=True, **params)
    assert old["position_total"] == 1
    with catalog.write() as db:
        catalog_store.observe_location_detailed(db, source_id=source_id, scan_id=int(scan["scan_id"]),
            relative_path="position-test.mp4", path_key="position-test.mp4", size=2, mtime_ns=2, now_ms=catalog.now_ms())
    with pytest.raises(ApiError) as stale:
        timeline_page(catalog, seek_position=0, position_revision=old["position_revision"],
                      position_read_version=old["read_version"], **params)
    assert stale.value.code == "CATALOG_FILTER_REVISION_STALE"
    # The source still contains a MISSING registered copy; present-only search does not.
    assert timeline_page(catalog, navigation_range=True, position_summary=True, **params)["position_total"] == 1
    from photo_search.search.retrieval import SearchScope, scope_condition
    where, values = scope_condition(catalog.connection, SearchScope.build(source_id=source_id, availability="present", media_type="video"))
    assert catalog.connection.execute(f"SELECT count(*) FROM assets a WHERE {where}", values).fetchone()[0] == 0


def test_detaching_last_present_image_with_missing_duplicate_bumps_filter_revision(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    asset_id = ids["同日A.jpg"]
    location = catalog.read_one("SELECT relative_path,path_key,size,mtime_ns FROM file_locations WHERE source_id=? AND asset_id=?", (source_id, asset_id))
    scan = catalog.read_one("SELECT scan_id FROM scan_runs WHERE source_id=? ORDER BY scan_id DESC LIMIT 1", (source_id,))
    with catalog.write() as db:
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,'missing-image.jpg','missing-image.jpg',?,1,1,'MISSING')", (source_id, asset_id))
    before = revision.read_filter_revision(catalog.connection)
    with catalog.write() as db:
        catalog_store.observe_location_detailed(db, source_id=source_id, scan_id=int(scan['scan_id']),
            relative_path=str(location['relative_path']), path_key=str(location['path_key']),
            size=int(location['size'])+1, mtime_ns=int(location['mtime_ns'])+1, now_ms=catalog.now_ms())
    assert revision.read_filter_revision(catalog.connection) == before + 1


def test_restoring_last_present_location_invalidates_filter_positions(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    asset_id = ids["同日A.jpg"]
    location = catalog.read_one("SELECT relative_path,path_key,size,mtime_ns FROM file_locations WHERE source_id=? AND asset_id=?", (source_id, asset_id))
    scan = catalog.read_one("SELECT scan_id FROM scan_runs WHERE source_id=? ORDER BY scan_id DESC LIMIT 1", (source_id,))
    with catalog.write() as db:
        db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (asset_id,))
    before = revision.read_filter_revision(catalog.connection)
    with catalog.write() as db:
        catalog_store.observe_location_detailed(db, source_id=source_id, scan_id=int(scan['scan_id']),
            relative_path=str(location['relative_path']), path_key=str(location['path_key']),
            size=int(location['size']), mtime_ns=int(location['mtime_ns']), now_ms=catalog.now_ms())
    assert revision.read_filter_revision(catalog.connection) == before + 1
    assert catalog.read_one("SELECT count(*) FROM file_locations WHERE asset_id=? AND availability='PRESENT'", (asset_id,))[0] == 1


def test_binding_present_duplicate_to_missing_asset_invalidates_filter_positions(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    asset_id = ids["同日A.jpg"]
    asset = catalog.read_one("SELECT sha256,byte_size FROM assets WHERE asset_id=?", (asset_id,))
    scan = catalog.read_one("SELECT scan_id FROM scan_runs WHERE source_id=? ORDER BY scan_id DESC LIMIT 1", (source_id,))
    with catalog.write() as db:
        db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (asset_id,))
        observed = catalog_store.observe_location_detailed(db, source_id=source_id, scan_id=int(scan['scan_id']),
            relative_path='return-copy.jpg', path_key='return-copy.jpg', size=int(asset['byte_size']), mtime_ns=1, now_ms=catalog.now_ms())
    before = revision.read_filter_revision(catalog.connection)
    with catalog.write() as db:
        assert catalog_store.bind_location_content(db, location_id=observed.location_id,
            observed_size=int(asset['byte_size']), observed_mtime_ns=1, sha256=str(asset['sha256']),
            byte_size=int(asset['byte_size']), now_ms=catalog.now_ms())
    assert revision.read_filter_revision(catalog.connection) == before + 1


def test_completed_scan_losing_last_present_location_invalidates_filter_revision(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    asset_id = ids['同日A.jpg']
    before = revision.read_filter_revision(catalog.connection)
    (api_env.library / '同日A.jpg').unlink()
    api_env.scan(source_id)
    after = revision.read_filter_revision(catalog.connection)
    assert after > before
    assert catalog.read_one("SELECT availability FROM file_locations WHERE asset_id=?", (asset_id,))[0] == 'MISSING'
    event = catalog.read_one("SELECT cause FROM catalog_filter_revision_events WHERE revision=?", (after,))
    assert event['cause'] == 'ASSET_AVAILABILITY_CHANGED'


def test_deleting_mp4_only_source_invalidates_video_position_snapshot(api_env: ApiEnv) -> None:
    catalog = api_env.service.catalog
    with catalog.write() as db:
        source_id = db.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES('video','synthetic://position-video','ONLINE')").lastrowid
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(100001,?,1,1700000000000,'ACTIVE')", ("a" * 64,))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,'only.mp4','only.mp4',100001,1,1,'PRESENT')", (source_id,))
    params = {"time_basis": "library", "media_type": "video"}
    old = timeline_page(catalog, navigation_range=True, position_summary=True, **params)
    assert old["position_total"] == 1
    api_env.service.delete_source(source_id)
    with pytest.raises(ApiError) as stale:
        timeline_page(catalog, seek_position=0, position_revision=old["position_revision"],
                      position_read_version=old["read_version"], **params)
    assert stale.value.code == "CATALOG_FILTER_REVISION_STALE"
    assert timeline_page(catalog, navigation_range=True, position_summary=True, **params)["position_total"] == 0


def test_deleting_legacy_nonmedia_source_invalidates_position_snapshot(api_env: ApiEnv) -> None:
    catalog = api_env.service.catalog
    with catalog.write() as db:
        source_id = db.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES('legacy','synthetic://legacy-position','ONLINE')").lastrowid
        db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(100002,?,1,1700000000000,'ACTIVE')", ("b" * 64,))
        db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES(?,'legacy.bin','legacy.bin',100002,1,1,'PRESENT')", (source_id,))
    old = timeline_page(catalog, navigation_range=True, position_summary=True, time_basis="library")
    assert old["position_total"] == 0
    api_env.service.delete_source(source_id)
    with pytest.raises(ApiError) as stale:
        timeline_page(catalog, seek_position=0, position_revision=old["position_revision"],
                      position_read_version=old["read_version"], time_basis="library")
    assert stale.value.code == "CATALOG_FILTER_REVISION_STALE"
    assert timeline_page(catalog, navigation_range=True, position_summary=True, time_basis="library")["position_total"] == 1


def test_detaching_one_of_multiple_same_source_locations_does_not_bump(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    location = catalog.read_one(
        "SELECT location_id, relative_path, path_key, size, mtime_ns FROM file_locations "
        "WHERE source_id = ? AND asset_id = ?",
        (source_id, ids["同日A.jpg"]),
    )
    asset = catalog.read_one(
        "SELECT sha256, byte_size FROM assets WHERE asset_id = ?", (ids["同日A.jpg"],)
    )
    scan = catalog.read_one(
        "SELECT scan_id FROM scan_runs WHERE source_id = ? ORDER BY scan_id DESC LIMIT 1",
        (source_id,),
    )
    assert location is not None and asset is not None and scan is not None

    with catalog.write() as connection:
        duplicate = catalog_store.observe_location_detailed(
            connection,
            source_id=source_id,
            scan_id=int(scan["scan_id"]),
            relative_path="duplicate-detach-same-source.jpg",
            path_key="duplicate-detach-same-source.jpg",
            size=int(location["size"]),
            mtime_ns=int(location["mtime_ns"]) + 1,
            now_ms=catalog.now_ms(),
        )
        assert catalog_store.bind_location_content(
            connection,
            location_id=duplicate.location_id,
            observed_size=int(location["size"]),
            observed_mtime_ns=int(location["mtime_ns"]) + 1,
            sha256=str(asset["sha256"]),
            byte_size=int(asset["byte_size"]),
            now_ms=catalog.now_ms(),
        )

    before_detach = revision.read_filter_revision(catalog.connection)
    with catalog.write() as connection:
        catalog_store.observe_location_detailed(
            connection,
            source_id=source_id,
            scan_id=int(scan["scan_id"]),
            relative_path=str(location["relative_path"]),
            path_key=str(location["path_key"]),
            size=int(location["size"]) + 1,
            mtime_ns=int(location["mtime_ns"]) + 2,
            now_ms=catalog.now_ms(),
        )

    assert revision.read_filter_revision(catalog.connection) == before_detach


def test_existing_asset_bound_into_new_source_bumps_revision(api_env: ApiEnv) -> None:
    source_id, _ = seed_timeline(api_env)
    catalog = api_env.service.catalog
    second_root = api_env.tmp_path / "library-second"
    second_root.mkdir()
    write_exif_jpeg(second_root / "第二源A.jpg", original="2020:01:02 03:04:05", color=(15, 25, 35))
    write_exif_jpeg(second_root / "第二源B.jpg", original="2021:02:03 04:05:06", color=(45, 55, 65))
    second_source_id = int(
        api_env.register_source("second", second_root)["source_id"]
    )
    api_env.scan(second_source_id)
    first = timeline_page(catalog, kind="source", source_id=second_source_id, limit=1)
    before = revision.read_filter_revision(catalog.connection)

    (second_root / "existing-sha.jpg").write_bytes(
        (api_env.library / "同日A.jpg").read_bytes()
    )
    api_env.scan(second_source_id)

    after = revision.read_filter_revision(catalog.connection)
    assert after == before + 1
    event = catalog.read_one(
        "SELECT cause FROM catalog_filter_revision_events WHERE revision = ?", (after,)
    )
    assert event is not None and event["cause"] == revision.CAUSE_ASSET_LOCATION_BOUND
    with pytest.raises(ApiError) as stale:
        timeline_page(
            catalog,
            kind="source",
            source_id=second_source_id,
            cursor=first["next_cursor"],
            limit=1,
        )
    assert stale.value.code == "CATALOG_FILTER_REVISION_STALE"


def test_duplicate_content_in_same_source_does_not_bump_revision(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    location = catalog.read_one(
        "SELECT size, mtime_ns FROM file_locations WHERE source_id = ? AND asset_id = ?",
        (source_id, ids["同日A.jpg"]),
    )
    asset = catalog.read_one(
        "SELECT sha256, byte_size FROM assets WHERE asset_id = ?", (ids["同日A.jpg"],)
    )
    scan = catalog.read_one(
        "SELECT scan_id FROM scan_runs WHERE source_id = ? ORDER BY scan_id DESC LIMIT 1",
        (source_id,),
    )
    assert location is not None and asset is not None and scan is not None
    before = revision.read_filter_revision(catalog.connection)

    with catalog.write() as connection:
        observed = catalog_store.observe_location_detailed(
            connection,
            source_id=source_id,
            scan_id=int(scan["scan_id"]),
            relative_path="duplicate-same-source.jpg",
            path_key="duplicate-same-source.jpg",
            size=int(location["size"]),
            mtime_ns=int(location["mtime_ns"]) + 1,
            now_ms=catalog.now_ms(),
        )
        assert catalog_store.bind_location_content(
            connection,
            location_id=observed.location_id,
            observed_size=int(location["size"]),
            observed_mtime_ns=int(location["mtime_ns"]) + 1,
            sha256=str(asset["sha256"]),
            byte_size=int(asset["byte_size"]),
            now_ms=catalog.now_ms(),
        )

    assert revision.read_filter_revision(catalog.connection) == before


def test_source_removal_bumps_shared_revision_in_its_write(api_env: ApiEnv) -> None:
    source_id, _ = seed_timeline(api_env)
    catalog = api_env.service.catalog
    before = revision.read_filter_revision(catalog.connection)

    api_env.service.delete_source(source_id)

    after = revision.read_filter_revision(catalog.connection)
    assert after == before + 1
    event = catalog.read_one(
        "SELECT cause, changed_count FROM catalog_filter_revision_events WHERE revision = ?",
        (after,),
    )
    assert event is not None
    assert event["cause"] == revision.CAUSE_SOURCE_PHOTOS_REMOVED
    assert int(event["changed_count"]) == 5


def test_timeline_scope_validation_is_explicit_and_source_is_authoritative(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    page = timeline_page(catalog, kind="source", source_id=source_id)
    assert {item["asset_id"] for item in page["assets"]} == set(ids.values())
    with pytest.raises(ApiError) as missing:
        timeline_page(catalog, kind="source", source_id=999999)
    assert missing.value.code == "SOURCE_NOT_FOUND"
    with pytest.raises(ApiError) as no_collection:
        timeline_page(catalog, kind="collection", collection_id=999999)
    assert no_collection.value.code == "PERSON_COLLECTION_NOT_FOUND"
    with pytest.raises(ApiError) as missing_place_scope:
        timeline_page(catalog, kind="place")
    assert missing_place_scope.value.code == "VALIDATION_ERROR"


def test_person_and_collection_scopes_use_effective_unique_photo_members(api_env: ApiEnv) -> None:
    photos = seed_library(api_env, {
        "同一合照.jpg": [(20, 20, 90, 90), (120, 20, 190, 90), (210, 20, 280, 90)],
        "人物单照.jpg": [(30, 30, 100, 100)],
        "无归属照片.jpg": [],
    })
    catalog = api_env.service.catalog
    first_person = add_person(catalog, name="人物甲")
    second_person = add_person(catalog, name="人物乙")
    add_link(catalog, photos["同一合照.jpg"]["faces"][0], first_person)
    add_link(catalog, photos["同一合照.jpg"]["faces"][1], first_person)
    add_link(catalog, photos["人物单照.jpg"]["faces"][0], first_person)
    add_link(catalog, photos["同一合照.jpg"]["faces"][2], second_person)
    person_ids = {photos["同一合照.jpg"]["asset_id"], photos["人物单照.jpg"]["asset_id"]}
    assert {item["asset_id"] for item in timeline_page(catalog, kind="person", person_id=first_person)["assets"]} == person_ids

    collection = create_collection(catalog, "测试合集")["collection"]
    edit_members(catalog, collection["collection_id"], action="add", person_ids=[first_person, second_person],
                 instance_token=collection["instance_token"])
    first = timeline_page(catalog, kind="collection", collection_id=collection["collection_id"], limit=1)
    collected = timeline_page(catalog, kind="collection", collection_id=collection["collection_id"],
                              cursor=first["next_cursor"], limit=2)
    all_collection_assets = [item["asset_id"] for item in first["assets"] + collected["assets"]]
    assert set(all_collection_assets) == person_ids
    assert len(all_collection_assets) == len(set(all_collection_assets))
    for scope in ({"kind":"person", "person_id":first_person},
                  {"kind":"collection", "collection_id":collection["collection_id"]}):
        summary = timeline_page(catalog, time_basis="library", navigation_range=True, position_summary=True, **scope)
        expected = timeline_page(catalog, time_basis="library", limit=10, **scope)["assets"]
        assert summary["position_total"] == len(expected)
        for index, item in enumerate(expected):
            found = timeline_page(catalog, time_basis="library", seek_position=index,
                                  position_revision=summary["position_revision"],
                                  position_read_version=summary["read_version"], **scope)
            assert found["seek_asset_id"] == item["asset_id"]

    edit_members(catalog, collection["collection_id"], action="remove", person_ids=[second_person],
                 instance_token=collection["instance_token"])
    assert revision.read_filter_revision(catalog.connection) == first["catalog_filter_revision"] + 1
    with pytest.raises(ApiError) as changed:
        timeline_page(catalog, kind="collection", collection_id=collection["collection_id"],
                      cursor=first["next_cursor"], limit=1)
    assert changed.value.status == 409

    before_delete = revision.read_filter_revision(catalog.connection)
    delete_collection(catalog, collection["collection_id"], instance_token=collection["instance_token"])
    assert revision.read_filter_revision(catalog.connection) == before_delete + 1


def test_person_merge_bumps_shared_revision_and_stales_timeline_cursor(api_env: ApiEnv) -> None:
    photos = seed_library(api_env, {
        "人物甲照片.jpg": [(20, 20, 90, 90)],
        "人物乙照片.jpg": [(30, 30, 100, 100)],
        "人物甲照片2.jpg": [(35, 35, 105, 105)],
    })
    catalog = api_env.service.catalog
    target = add_person(catalog, name="保留人物")
    source = add_person(catalog, name="合并人物")
    add_link(catalog, photos["人物甲照片.jpg"]["faces"][0], target)
    add_link(catalog, photos["人物甲照片2.jpg"]["faces"][0], target)
    add_link(catalog, photos["人物乙照片.jpg"]["faces"][0], source)
    first = timeline_page(catalog, kind="person", person_id=target, limit=1)
    before = revision.read_filter_revision(catalog.connection)

    PersonService.open(catalog).merge(
        target_person_id=target,
        target_expected_revision=1,
        sources=[{"person_id": source, "expected_revision": 1}],
        request_id="timeline-person-merge",
    )

    assert revision.read_filter_revision(catalog.connection) == before + 1
    with pytest.raises(ApiError) as stale:
        timeline_page(catalog, kind="person", person_id=target, cursor=first["next_cursor"], limit=1)
    assert stale.value.code == "CATALOG_FILTER_REVISION_STALE"

    visible_page = timeline_page(catalog, kind="person", person_id=target, limit=1)
    before_hide = revision.read_filter_revision(catalog.connection)
    people = PersonService.open(catalog)
    assert people.set_visibility(person_ids=[target], hidden=True)["changed"] == 1
    assert revision.read_filter_revision(catalog.connection) == before_hide + 1
    assert people.set_visibility(person_ids=[target], hidden=True)["changed"] == 0
    assert revision.read_filter_revision(catalog.connection) == before_hide + 1
    with pytest.raises(ApiError) as hidden_stale:
        timeline_page(
            catalog,
            kind="person",
            person_id=target,
            cursor=visible_page["next_cursor"],
            limit=1,
        )
    assert hidden_stale.value.code == "CATALOG_FILTER_REVISION_STALE"


def test_timeline_http_routes_are_session_protected_and_readable(api_env: ApiEnv) -> None:
    seed_timeline(api_env)

    async def scenario(client):
        denied = await client.get("/api/v1/timeline/assets")
        assert denied.status_code == 401
        await api_env.authenticate(client)
        first = await client.get("/api/v1/timeline/assets", params={"limit": 2})
        periods = await client.get("/api/v1/timeline/periods")
        assert first.status_code == 200, first.text
        assert periods.status_code == 200, periods.text
        body = first.json()
        assert len(body["assets"]) == 2 and body["next_cursor"]
        assert all("display_time" in item and "thumbnail_url" in item for item in body["assets"])
        assert all("filename" in item and "directory_path" in item for item in body["assets"])
        next_page = await client.get("/api/v1/timeline/assets", params={"limit": 2, "cursor": body["next_cursor"]})
        assert next_page.status_code == 200, next_page.text
        return periods.json()

    periods = api_env.scenario(scenario)
    assert periods["counts_conserve"]


def test_timeline_media_filter_applies_to_pages_periods_and_cursor(api_env: ApiEnv) -> None:
    (api_env.library / "clip.mp4").write_bytes(b"synthetic video identity")
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    video_id = ids["clip.mp4"]
    videos = timeline_page(catalog, kind="source", source_id=source_id, media_type="video", limit=1)
    assert [item["asset_id"] for item in videos["assets"]] == [video_id]
    assert timeline_periods(catalog, kind="source", source_id=source_id, media_type="video")["counts"]["effective_total"] == 1
    photos = timeline_page(catalog, media_type="photo", limit=2)
    assert all(item["asset_id"] != video_id for item in photos["assets"])
    assert timeline_periods(catalog, media_type="photo")["counts"]["effective_total"] == 5
    with pytest.raises(ApiError):
        timeline_page(catalog, media_type="video", cursor=photos["next_cursor"])


def test_target_window_is_exact_and_scope_bound(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    ordered = timeline_page(catalog, limit=20)["assets"]
    expected = [item["asset_id"] for item in ordered]
    for index, asset_id in enumerate(expected):
        result = timeline_page(catalog, target_asset_id=asset_id, limit=3)
        actual = [item["asset_id"] for item in result["assets"]]
        assert result["target_status"] == "found"
        assert asset_id in actual
        assert actual == expected[max(0, index - 1):max(0, index - 1) + 3]
        if result["previous_cursor"]:
            before = timeline_page(catalog, before_cursor=result["previous_cursor"], limit=3)
            assert [x["asset_id"] for x in before["assets"]] == expected[max(0, index - 4):index - 1]
        if result["next_cursor"]:
            after = timeline_page(catalog, cursor=result["next_cursor"], limit=3)
            next_index = expected.index(actual[-1]) + 1
            assert [x["asset_id"] for x in after["assets"]] == expected[next_index:next_index + 3]
    target = ids["同日A.jpg"]
    excluded = timeline_page(catalog, target_asset_id=target, capture_from="2023-01-01", capture_to_exclusive="2024-01-01")
    assert excluded["target_status"] == "excluded"
    assert timeline_page(catalog, target_asset_id=999999)["target_status"] == "invalid"
    with pytest.raises(ApiError):
        timeline_page(catalog, target_asset_id=target, cursor=ordered[0]["anchor"])


def test_folder_timeline_filters_before_page_and_projects_matching_location(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    target = ids["同日A.jpg"]
    with catalog.write() as connection:
        connection.execute("UPDATE file_locations SET relative_path=?,path_key=? WHERE asset_id=? AND source_id=?",
                           ("2019/日本/目标.jpg", "2019\\日本\\目标.jpg", target, source_id))
        connection.execute("UPDATE file_locations SET relative_path=?,path_key=? WHERE asset_id=? AND source_id=?",
                           ("2019/日本旅行/其他.jpg", "2019\\日本旅行\\其他.jpg", ids["同日B.jpg"], source_id))
        connection.execute("UPDATE file_locations SET relative_path=?,path_key=? WHERE asset_id=? AND source_id=?",
                           ("2019/日本/深层/未知.jpg", "2019\\日本\\深层\\未知.jpg", ids["已抽取无日期.jpg"], source_id))
    scope = dict(kind="source", source_id=source_id, directory_path="2019/日本")
    direct = timeline_page(catalog, **scope, target_asset_id=target, limit=1)
    assert direct["target_status"] == "found"
    assert [x["asset_id"] for x in direct["assets"]] == [target]
    assert direct["assets"][0]["current_location"]["relative_path"] == "2019/日本/目标.jpg"
    assert direct["assets"][0]["filename"] == "目标.jpg"
    recursive = timeline_page(catalog, **scope, include_descendants=True, limit=20)
    assert {x["asset_id"] for x in recursive["assets"]} == {target, ids["已抽取无日期.jpg"]}
    assert timeline_periods(catalog, **scope)['counts']['effective_total'] == 1
    assert timeline_periods(catalog, **scope, include_descendants=True)['counts']['effective_total'] == 2
    assert timeline_page(catalog, **scope, target_asset_id=ids["同日B.jpg"])["target_status"] == "excluded"
    with pytest.raises(ApiError):
        timeline_page(catalog, **scope, include_descendants=True, anchor=direct["assets"][0]["anchor"])
    with catalog.write() as connection:
        connection.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                           "VALUES (?,?,?,?,0,0,'PRESENT')", (source_id, '其他/副本.jpg', '其他\\副本.jpg', target))
        connection.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=? AND path_key=?",
                           (target, '2019\\日本\\目标.jpg'))
    excluded = timeline_page(catalog, **scope, target_asset_id=target)
    assert excluded['target_status'] == 'excluded'
    assert target not in [item['asset_id'] for item in excluded['assets']]


def test_folder_cursor_refuses_restored_location(api_env: ApiEnv) -> None:
    source_id, ids = seed_timeline(api_env)
    catalog = api_env.service.catalog
    with catalog.write() as connection:
        connection.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (ids['同日A.jpg'],))
        location = dict(connection.execute("SELECT * FROM file_locations WHERE asset_id=?", (ids['同日A.jpg'],)).fetchone())
    scope = dict(kind='source', source_id=source_id, directory_path='')
    page = timeline_page(catalog, **scope, limit=1)
    assert page['next_cursor']
    with pytest.raises(RuntimeError):
        with catalog.write() as connection:
            aborted = catalog_store.insert_scan_run(connection, source_id=source_id)
            catalog_store.set_scan_state(connection, scan_id=aborted, state='RUNNING', now_ms=9)
            catalog_store.observe_location_detailed(connection, source_id=source_id, scan_id=aborted,
                relative_path=location['relative_path'], path_key=location['path_key'], size=location['size'],
                mtime_ns=location['mtime_ns'])
            raise RuntimeError('injected rollback')
    assert timeline_page(catalog, **scope, cursor=page['next_cursor'], limit=1)['assets']
    with catalog.write() as connection:
        scan_id = catalog_store.insert_scan_run(connection, source_id=source_id)
        catalog_store.set_scan_state(connection, scan_id=scan_id, state='RUNNING', now_ms=10)
        catalog_store.observe_location_detailed(connection, source_id=source_id, scan_id=scan_id,
            relative_path=location['relative_path'], path_key=location['path_key'], size=location['size'],
            mtime_ns=location['mtime_ns'])
    with pytest.raises(ApiError) as error:
        timeline_page(catalog, **scope, cursor=page['next_cursor'], limit=1)
    assert error.value.code == 'FOLDER_SCAN_IN_PROGRESS'
    with catalog.write() as connection:
        catalog_store.set_scan_state(connection, scan_id=scan_id, state='SUCCEEDED', now_ms=20)
    with pytest.raises(ApiError) as error:
        timeline_page(catalog, **scope, cursor=page['next_cursor'], limit=1)
    assert error.value.code in ('INVALID_CURSOR', 'CATALOG_FILTER_REVISION_STALE')
    assert ids['同日A.jpg'] in [item['asset_id'] for item in timeline_page(catalog, **scope)['assets']]
