"""Bounded person album projections stay equivalent while avoiding row-wise SQL."""

from __future__ import annotations

from p3_person_fixtures import PersonHarness

from photo_search.persons.albums import (
    _album_summary,
    _photo_page_facts,
    _photo_person_faces,
    people_page,
)
from photo_search.taken_time.read import asset_view


def test_people_page_batches_only_the_selected_forty_people(tmp_path) -> None:
    harness = PersonHarness(tmp_path)
    try:
        catalog = harness.catalog
        for index in range(42):
            person_id = harness.add_person(name=f"人物 {index}" if index % 2 else None)
            # Everyday lists now exclude empty identities before pagination.
            asset_id = harness.add_asset(f"person-{index}.jpg")
            face_id = harness.add_face(asset_id)
            harness.add_link(face_id, person_id)
            if index % 5 == 0:
                with catalog.write() as connection:
                    connection.execute(
                        "UPDATE persons SET avatar_face_id = ? WHERE person_id = ?",
                        (face_id, person_id),
                    )

        selected = catalog.read_all(
            "SELECT p.* FROM persons AS p WHERE p.merged_into IS NULL "
            "ORDER BY p.person_id LIMIT 41"
        )
        statements: list[str] = []
        catalog.connection.set_trace_callback(statements.append)
        page = people_page(catalog, kind="all", q="", limit=40, cursor=None)
        catalog.connection.set_trace_callback(None)

        assert len(page["persons"]) == 40 and page["has_more"]
        assert page["next_cursor"]
        assert statements[0] == "BEGIN DEFERRED" and statements[-1] == "COMMIT"
        assert len(statements[1:-1]) == 8  # same bounded reads inside one snapshot
        expected = [_album_summary(catalog.connection, row) for row in selected[:40]]
        for summary in expected:
            summary["collections"] = []
        assert page["persons"] == expected
    finally:
        harness.close()


def test_photo_page_facts_match_scalar_projections_for_sixty_one_photos(tmp_path) -> None:
    harness = PersonHarness(tmp_path)
    try:
        catalog = harness.catalog
        person_id = harness.add_person(name="同一个人")
        asset_ids: list[int] = []
        for index in range(61):
            asset_id = harness.add_asset(f"album-{index}.jpg")
            asset_ids.append(asset_id)
            faces = 9 if index == 0 else 1
            for ordinal in range(faces):
                face_id = harness.add_face(asset_id, ordinal=ordinal, face_pixels=100 + ordinal)
                harness.add_link(face_id, person_id)
            with catalog.write() as connection:
                connection.execute(
                    "INSERT INTO asset_metadata(asset_id, taken_at_raw, taken_at_sort, "
                    "time_source, time_confidence, timezone_offset, camera) "
                    "VALUES (?, ?, ?, 'EXIF_ORIGINAL', 'HIGH', 480, 'Fixture Camera')",
                    (asset_id, f"fixture-{index}", 63800000000000 + index),
                )

        statements: list[str] = []
        catalog.connection.set_trace_callback(statements.append)
        times, faces = _photo_page_facts(catalog.connection, asset_ids=asset_ids, person_id=person_id)
        catalog.connection.set_trace_callback(None)
        assert len(statements) == 3  # rule gate, batch time facts, batch face projections
        for asset_id in asset_ids:
            assert times[asset_id] == asset_view(catalog.connection, asset_id)
            assert faces.get(asset_id, {"person_faces": [], "person_faces_has_more": False}) == (
                _photo_person_faces(catalog.connection, asset_id=asset_id, person_id=person_id)
            )
        assert len(faces[asset_ids[0]]["person_faces"]) == 8
        assert faces[asset_ids[0]]["person_faces_has_more"] is True
    finally:
        harness.close()


def test_inbox_flat_anchor_and_bidirectional_cursor(tmp_path) -> None:
    from p3_person_fixtures import PersonHarness

    from photo_search.persons.albums import inbox_hidden_page, inbox_page, set_inbox_visibility

    harness = PersonHarness(tmp_path)
    try:
        ids = sorted(harness.add_face(harness.add_asset(f"window-{i}.jpg")) for i in range(15))
        catalog = harness.catalog
        page = inbox_page(catalog, limit=6, cursor=None, anchor=ids[7])
        assert page["anchor_found"]
        current = [face["face_id"] for face in page["faces"]]
        assert current == ids[4:10]
        previous = inbox_page(catalog, limit=6, cursor=None, before_cursor=page["previous_cursor"])
        assert [face["face_id"] for face in previous["faces"]] == ids[:4]
        following = inbox_page(catalog, limit=6, cursor=page["next_cursor"])
        assert [face["face_id"] for face in following["faces"]] == ids[10:]
        set_inbox_visibility(catalog, face_ids=ids, hidden=True)
        hidden = inbox_hidden_page(catalog, limit=6, cursor=None, ignore_state="TEMPORARY", anchor=ids[7])
        assert [face["face_id"] for face in hidden["faces"]] == ids[4:10]
        missing = inbox_page(catalog, limit=6, cursor=None, anchor=ids[7])
        assert not missing["anchor_found"] and missing["faces"] == []
    finally:
        harness.close()


def test_inbox_candidate_anchor_windows(tmp_path) -> None:
    from photo_search.persons.albums import inbox_group_faces, inbox_group_page

    harness = PersonHarness(tmp_path)
    try:
        person = harness.add_person(name="candidate")
        ids = sorted(harness.add_face(harness.add_asset(f"candidate-{i}.jpg")) for i in range(15))
        for face in ids:
            harness.add_link(face, person, decision="SUGGESTED")
        key = f"candidate:{person}"
        catalog = harness.catalog
        page = inbox_group_page(catalog, limit=6, cursor=None, anchor=key)
        assert page["anchor_found"] and page["cards"][0]["group_key"] == key
        page = inbox_group_faces(catalog, group_key=key, limit=6, cursor=None, anchor=ids[7])
        assert page["anchor_found"] and [face["face_id"] for face in page["faces"]] == ids[4:10]
        previous = inbox_group_faces(catalog, group_key=key, limit=6, cursor=None, before_cursor=page["previous_cursor"])
        following = inbox_group_faces(catalog, group_key=key, limit=6, cursor=page["next_cursor"])
        assert [face["face_id"] for face in previous["faces"]] == ids[:4]
        assert [face["face_id"] for face in following["faces"]] == ids[10:]
    finally:
        harness.close()


def test_candidate_window_tracks_current_sort_and_fallback(tmp_path) -> None:
    import json

    from photo_search.persons.albums import (
        inbox_group_faces,
        inbox_group_page,
        set_inbox_visibility,
    )

    harness = PersonHarness(tmp_path)
    try:
        groups = []
        for size in (3, 4, 5):
            person = harness.add_person(name=f"candidate-{size}")
            faces = sorted(harness.add_face(harness.add_asset(f"g{size}-{i}.jpg")) for i in range(size))
            for face in faces:
                harness.add_link(face, person, decision="SUGGESTED")
            groups.append((f"candidate:{person}", faces))
        catalog = harness.catalog
        statements = []
        catalog.connection.set_trace_callback(statements.append)
        page = inbox_group_page(catalog, limit=1, cursor=None, anchor=groups[1][0])
        catalog.connection.set_trace_callback(None)
        assert page["cards"][0]["group_key"] == groups[1][0]
        assert sum("group_counts AS" in statement for statement in statements) == 1
        assert inbox_group_page(catalog, limit=1, cursor=None, before_cursor=page["previous_cursor"])["cards"][0]["group_key"] == groups[2][0]
        assert inbox_group_page(catalog, limit=1, cursor=page["next_cursor"])["cards"][0]["group_key"] == groups[0][0]
        set_inbox_visibility(catalog, face_ids=groups[1][1][:2], hidden=True)
        page = inbox_group_page(catalog, limit=1, cursor=None, anchor=groups[1][0])
        assert page["cards"][0]["group_key"] == groups[1][0] and page["previous_cursor"]
        set_inbox_visibility(catalog, face_ids=groups[1][1][2:3], hidden=True)
        page = inbox_group_page(catalog, limit=1, cursor=None, anchor=json.dumps([groups[1][0], groups[0][0]]))
        assert page["anchor_found"] and page["cards"][0]["group_key"] == groups[0][0]
        members = groups[2][1]
        set_inbox_visibility(catalog, face_ids=[members[2]], hidden=True)
        page = inbox_group_faces(catalog, group_key=groups[2][0], limit=2, cursor=None, anchor=json.dumps([members[2], members[3]]))
        assert page["anchor_found"] and members[3] in [face["face_id"] for face in page["faces"]]
    finally:
        harness.close()


def test_hidden_candidate_and_excluded_windows_stay_separate(tmp_path) -> None:
    from photo_search.api.errors import ApiError
    from photo_search.persons.albums import (
        inbox_hidden_group_faces,
        inbox_hidden_group_page,
        inbox_hidden_page,
        set_inbox_visibility,
    )

    harness = PersonHarness(tmp_path)
    try:
        person = harness.add_person(name="hidden candidate")
        ids = sorted(harness.add_face(harness.add_asset(f"hidden-{i}.jpg")) for i in range(8))
        for face in ids:
            harness.add_link(face, person, decision="SUGGESTED")
        catalog = harness.catalog
        set_inbox_visibility(catalog, face_ids=ids[:6], hidden=True)
        set_inbox_visibility(catalog, face_ids=ids[6:], hidden=True, ignore_state="EXCLUDED")
        key = f"candidate:{person}"
        page = inbox_hidden_group_page(catalog, limit=2, cursor=None, ignore_state="TEMPORARY", anchor=key)
        assert page["anchor_found"] and page["cards"][0]["group_key"] == key
        page = inbox_hidden_group_faces(catalog, group_key=key, limit=2, cursor=None, ignore_state="TEMPORARY", anchor=ids[3])
        assert [face["face_id"] for face in page["faces"]] == ids[2:4]
        before = inbox_hidden_group_faces(catalog, group_key=key, limit=2, cursor=None, ignore_state="TEMPORARY", before_cursor=page["previous_cursor"])
        assert [face["face_id"] for face in before["faces"]] == ids[:2]
        excluded = inbox_hidden_page(catalog, limit=2, cursor=None, ignore_state="EXCLUDED", anchor=ids[6])
        assert [face["face_id"] for face in excluded["faces"]] == ids[6:]
        try:
            inbox_hidden_page(catalog, limit=2, cursor=page["next_cursor"], ignore_state="EXCLUDED")
        except ApiError as error:
            assert error.status in (409, 422)
        else:
            raise AssertionError("a group cursor must not cross into excluded faces")
    finally:
        harness.close()


def test_group_window_rejects_malformed_reverse_cursor_and_unicode_anchor(tmp_path) -> None:
    import pytest

    from photo_search.api.errors import ApiError
    from photo_search.persons.albums import _encode, inbox_group_page
    from photo_search.places.revision import read_filter_revision

    harness = PersonHarness(tmp_path)
    try:
        catalog = harness.catalog
        binding = ["faceinboxgroups1", read_filter_revision(catalog.connection), "all"]
        with pytest.raises(ApiError):
            inbox_group_page(catalog, limit=5, cursor=None, before_cursor=_encode(binding, None))
        with pytest.raises(ApiError):
            inbox_group_page(catalog, limit=5, cursor=None, anchor="candidate:²")
    finally:
        harness.close()
