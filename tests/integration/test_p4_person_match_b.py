"""Stored-vector matching, historical publication flags and real protected API batches."""

import json
import math
from dataclasses import replace
from types import SimpleNamespace

import pytest
from p3_persons_page_fixtures import add_link, add_person, seed_library, set_control
from p3_redetection_fixtures import RedetectionHarness, make_record, shifted_bbox, shifted_landmarks

from photo_search.artifacts.store import ArtifactStore
from photo_search.face import contract
from photo_search.face.engine import DetectedFace, FaceDocument
from photo_search.face.index import FaceIndexCoordinator, _InjectedCrash, reconcile_asset
from photo_search.face.processor import (
    artifact_id_for,
    build_payload,
    face_executor,
    persist_face_document,
)
from photo_search.persons.albums import inbox_summary
from photo_search.persons.operations import _repair_candidates
from photo_search.scheduler.contracts import ArtifactRef


def record(score=1, *, ordinal=0, pixels=120):
    return replace(
        make_record(
            ordinal=ordinal,
            bbox=shifted_bbox(ordinal * 150),
            landmarks=shifted_landmarks(ordinal * 150),
            seed=math.sqrt(1 / score**2 - 1),
        ),
        face_pixels=pixels,
    )


def seed_document(catalog, asset_id, records):
    revision = catalog.read_one("SELECT sha256 FROM assets WHERE asset_id = ?", (asset_id,))[
        "sha256"
    ]
    payload = build_payload(
        input_revision=revision,
        location_id=None,
        decode_format="JPEG",
        document=FaceDocument((640, 480), (640, 480), 1.0, tuple(records), 1),
    )
    with catalog.write() as connection:
        persist_face_document(
            connection,
            job=SimpleNamespace(subject_id=asset_id),
            result=SimpleNamespace(input_revision=revision),
            prepared=[
                SimpleNamespace(
                    ref=SimpleNamespace(
                        artifact_type="structured", artifact_id=artifact_id_for(revision)
                    ),
                    payload=json.dumps(payload).encode(),
                )
            ],
            now_ms=1,
        )
    return [
        row["face_id"]
        for row in catalog.read_all(
            "SELECT face_id FROM faces WHERE asset_id = ? ORDER BY ordinal",
            (asset_id,),
        )
    ]


def test_group_photo_assigns_both_people_and_never_suggests_an_excluded_local_person(tmp_path):
    harness = RedetectionHarness(tmp_path)
    try:
        index = FaceIndexCoordinator(harness.catalog)
        people = []
        for score in (0.53, 0.90):
            asset = harness.add_asset(f"known-{score}.jpg")
            harness.write_face_document(asset, [record(score)])
            face = harness.catalog.read_one(
                "SELECT face_id FROM faces WHERE asset_id = ?", (asset,)
            )["face_id"]
            person = harness.add_person()
            harness.add_link(face, person)
            people.append(person)
        target = harness.add_asset("group.jpg")
        harness.write_face_document(target, [record(0.53), record(1, ordinal=1)])
        index.process_all(now_ms=2)
        decisions = reconcile_asset(harness.catalog, asset_id=target, coordinator=index)
        assert [(d["action"], d["person_id"]) for d in decisions] == [
            ("MERGE", people[0]),
            ("MERGE", people[1]),
        ]
        denied_asset = harness.add_asset("excluded-group.jpg")
        harness.write_face_document(denied_asset, [record(0.53), record(0.53, ordinal=1)])
        faces = harness.catalog.read_all(
            "SELECT face_id FROM faces WHERE asset_id = ? ORDER BY ordinal", (denied_asset,)
        )
        denied = faces[1]["face_id"]
        harness.set_control(denied, "AUTO_ALLOWED")
        harness.set_exclusion(denied, people[0], active=True)
        index.process_all(now_ms=3)
        reconcile_asset(harness.catalog, asset_id=denied_asset, coordinator=index)
        assert all(link["person_id"] != people[0] for link in harness.face_links(denied))
        assert harness.active_exclusions(denied) == [people[0]]
    finally:
        harness.close()


def test_live_diverse_representatives_use_old_false_flags_but_refuse_unconfirmed_and_removed(
    tmp_path,
):
    harness = RedetectionHarness(tmp_path)
    try:
        person = harness.add_person()
        faces = []
        for i in range(10):
            asset = harness.add_asset(f"portrait-{i}.jpg")
            harness.write_face_document(asset, [record(1 if i < 9 else 0.65, pixels=200 - i)])
            face = harness.catalog.read_one(
                "SELECT face_id FROM faces WHERE asset_id = ?", (asset,)
            )["face_id"]
            harness.add_link(face, person)
            faces.append(face)
        index = FaceIndexCoordinator(harness.catalog)
        index.process_all(now_ms=2)
        assert (
            harness.catalog.read_one(
                "SELECT is_representative FROM face_candidates WHERE face_id = ?", (faces[-1],)
            )["is_representative"]
            == 0
        )
        assert {c.face_id for c in index.candidates()} == {faces[0], faces[-1]}
        assert index.index_state()["representatives"] == 2
        with harness.catalog.write() as connection:
            _repair_candidates(connection, [faces[-1]], now_ms=3)
        assert faces[-1] not in {c.face_id for c in index.candidates()}
        with pytest.raises(_InjectedCrash):
            index.process_next(now_ms=4, failpoint="after_publish")
        assert faces[-1] not in {c.face_id for c in index.candidates()}
        index.process_all(now_ms=5)
        assert faces[-1] in {c.face_id for c in index.candidates()}
        harness.set_control(faces[-1], "MANUAL_UNASSIGNED")
        assert faces[-1] not in {c.face_id for c in index.candidates()}
    finally:
        harness.close()


def test_explicitly_excluded_person_is_not_an_automatic_face_candidate(tmp_path):
    harness = RedetectionHarness(tmp_path)
    try:
        person = harness.add_person()
        asset = harness.add_asset("excluded-person.jpg")
        harness.write_face_document(asset, [record(1)])
        face = harness.catalog.read_one(
            "SELECT face_id FROM faces WHERE asset_id = ?", (asset,)
        )["face_id"]
        harness.add_link(face, person)
        index = FaceIndexCoordinator(harness.catalog)
        index.process_all(now_ms=2)
        assert {candidate.person_id for candidate in index.candidates()} == {person}

        with harness.catalog.write() as connection:
            connection.execute(
                "INSERT INTO person_hidden(person_id, ignore_state) VALUES (?, 'EXCLUDED')",
                (person,),
            )
        assert index.candidates() == []

        with harness.catalog.write() as connection:
            connection.execute(
                "UPDATE person_hidden SET ignore_state='TEMPORARY' WHERE person_id=?",
                (person,),
            )
        assert {candidate.person_id for candidate in index.candidates()} == {person}
    finally:
        harness.close()


def test_collection_person_match_extends_across_synthetic_sources_but_static_face_does_not(
    tmp_path,
) -> None:
    from photo_search.persons import collections

    def run_case(root, *, ignore_state=None, dynamic_member, static_face):
        harness = RedetectionHarness(root)
        try:
            source_a = harness.add_asset("source-A-anchor.jpg")
            harness.write_face_document(source_a, [record(1)])
            anchor = harness.catalog.read_one(
                "SELECT face_id FROM faces WHERE asset_id = ?", (source_a,)
            )["face_id"]
            person = harness.add_person()
            add_link(harness.catalog, anchor, person, assignment_kind="MANUAL")
            collection = collections.create_collection(harness.catalog, "来源延续") ["collection"]
            collection_id, token = int(collection["collection_id"]), str(collection["instance_token"])
            if dynamic_member:
                collections.edit_members(
                    harness.catalog, collection_id, action="add", person_ids=[person], instance_token=token
                )
            if static_face:
                collections.edit_face_members(
                    harness.catalog, collection_id, action="add", face_ids=[anchor],
                    instance_token=token, expected_revision=int(collection["revision"]),
                )
                collection = collections.collection_detail(
                    harness.catalog, collection_id, instance_token=token
                )["collection"]
            if ignore_state:
                with harness.catalog.write() as connection:
                    connection.execute(
                        "INSERT INTO person_hidden(person_id, ignore_state) VALUES (?, ?)",
                        (person, ignore_state),
                    )
            index = FaceIndexCoordinator(harness.catalog)
            index.process_all(now_ms=2)
            source_b = harness.add_asset("source-B-synthetic.jpg")
            harness.write_face_document(source_b, [record(1)])
            index.process_all(now_ms=3)
            target = harness.catalog.read_one(
                "SELECT face_id FROM faces WHERE asset_id = ?", (source_b,)
            )["face_id"]
            decisions = reconcile_asset(harness.catalog, asset_id=source_b, coordinator=index)
            assigned = harness.effective_link(target)
            summary = next(
                row for row in collections.list_collections(harness.catalog)["collections"]
                if row["collection_id"] == collection_id
            )
            return assigned, decisions, summary["photo_count"], person, harness
        except Exception:
            harness.close()
            raise

    assigned, decisions, photo_count, person, harness = run_case(
        tmp_path / "normal", dynamic_member=True, static_face=False
    )
    try:
        assert assigned is not None and int(assigned["person_id"]) == person
        assert photo_count == 2
    finally:
        harness.close()

    assigned, decisions, photo_count, person, harness = run_case(
        tmp_path / "temporary", ignore_state="TEMPORARY", dynamic_member=True, static_face=False
    )
    try:
        assert assigned is not None and int(assigned["person_id"]) == person
        assert photo_count == 2
    finally:
        harness.close()

    assigned, decisions, photo_count, person, harness = run_case(
        tmp_path / "excluded", ignore_state="EXCLUDED", dynamic_member=True, static_face=False
    )
    try:
        assert assigned is not None and int(assigned["person_id"]) != person
        assert photo_count == 1
    finally:
        harness.close()

    assigned, decisions, photo_count, person, harness = run_case(
        tmp_path / "static", dynamic_member=False, static_face=True
    )
    try:
        assert assigned is not None and int(assigned["person_id"]) == person
        assert photo_count == 1
    finally:
        harness.close()


def test_source_crop_worker_publishes_indexes_and_reconciles_into_dynamic_collection(
    api_env, monkeypatch
):
    from photo_search.face.service import enqueue_targets
    from photo_search.persons import collections

    photos = seed_library(
        api_env,
        {"source-a-confirmed.jpg": [(20, 20, 140, 140)], "source-b-new.jpg": [(30, 25, 150, 145)]},
    )
    catalog = api_env.service.catalog
    source_a = int(photos["source-a-confirmed.jpg"]["asset_id"])
    source_b = int(photos["source-b-new.jpg"]["asset_id"])
    anchor = seed_document(catalog, source_a, [record(1)])[0]
    person = add_person(catalog, name="source detail person")
    add_link(catalog, anchor, person, assignment_kind="MANUAL")
    set_control(catalog, anchor, "MANUAL_ASSIGNED")

    dynamic = collections.create_collection(catalog, "source detail dynamic")["collection"]
    collections.edit_members(
        catalog, int(dynamic["collection_id"]), action="add", person_ids=[person],
        instance_token=str(dynamic["instance_token"]),
    )
    static_only = collections.create_collection(catalog, "source detail static only")["collection"]
    collections.edit_face_members(
        catalog, int(static_only["collection_id"]), action="add", face_ids=[anchor],
        instance_token=str(static_only["instance_token"]),
        expected_revision=int(static_only["revision"]),
    )

    seed_document(catalog, source_b, [record(1)])
    revision = str(catalog.read_one(
        "SELECT sha256 FROM assets WHERE asset_id=?", (source_b,)
    )["sha256"])
    coarse_index = FaceIndexCoordinator(catalog)
    coarse_index.process_all(now_ms=2)
    queued = enqueue_targets(
        catalog,
        [{"asset_id": source_b, "input_revision": revision}],
        now_ms=3,
        device="cpu",
        task_type=contract.FACE_DETAIL_AUTO_TASK_TYPE,
    )
    assert queued["queued"] == 1

    from photo_search.face import engine as face_engine
    from photo_search.face import processor as face_processor

    class SyntheticEngine:
        def detect(self, _blob):
            return []

        def recognize(self, _aligned):
            return (1.0,) + (0.0,) * 511

    class SyntheticCache:
        def engine(self, *_args, **_kwargs):
            return SyntheticEngine()

    source_face = DetectedFace(
        ordinal=0,
        bbox=(24.0, 18.0, 142.0, 136.0),
        landmarks=((53.0, 62.0), (111.0, 62.0), (82.0, 89.0), (58.0, 111.0), (106.0, 111.0)),
        det_score=0.99,
    )
    decode_calls = []
    real_decode = face_processor._decode

    def observe_decode(path, *, preserve_source_detail=False):
        decode_calls.append(bool(preserve_source_detail))
        return real_decode(path, preserve_source_detail=preserve_source_detail)

    crop_calls = []
    real_source_crop = face_engine.warp_aligned_source_crop

    def observe_source_crop(image, *, bbox, landmarks):
        crop_calls.append(tuple(image.size))
        return real_source_crop(image, bbox=bbox, landmarks=landmarks)

    monkeypatch.setattr(face_processor, "_decode", observe_decode)
    monkeypatch.setattr(face_engine, "warp_aligned_source_crop", observe_source_crop)
    monkeypatch.setattr(
        face_engine,
        "decode_detections",
        lambda *_args, **_kwargs: [source_face],
    )
    result = face_executor(
        catalog,
        data_root=api_env.settings.data_root,
        engine_cache=SyntheticCache(),
        preserve_source_detail=True,
    )(
        {
            "job_id": 1,
            "lease_token": "synthetic-source-crop",
            "input_revision": revision,
            "task_type": contract.FACE_DETAIL_AUTO_TASK_TYPE,
            "processor_id": contract.FACE_PROCESSOR_ID,
            "subject_id": str(source_b),
            "resolved_device": "cpu",
            "runtime_provider": "CPUExecutionProvider",
            "precision": "FP32",
        }
    )
    assert result["state"] == "SUCCEEDED", result
    assert decode_calls == [True]
    assert crop_calls == [(320, 240)]
    reference = ArtifactRef.from_envelope(result["artifacts"][0])
    store = ArtifactStore.open(api_env.settings.data_root)
    prepared = store.prepare(reference)
    store._publish_file(prepared)
    with catalog.write() as connection:
        assert persist_face_document(
            connection,
            job=SimpleNamespace(
                subject_id=str(source_b), task_type=contract.FACE_DETAIL_AUTO_TASK_TYPE
            ),
            result=SimpleNamespace(input_revision=revision),
            prepared=[prepared],
            now_ms=4,
        )

    detail_face = catalog.read_one(
        "SELECT face_id FROM faces WHERE asset_id=? AND spec_revision=?",
        (source_b, contract.FACE_DETAIL_SPEC_REVISION),
    )["face_id"]
    detail_index = FaceIndexCoordinator(
        catalog, spec_revision=contract.FACE_DETAIL_SPEC_REVISION
    )
    assert detail_index.process_all(now_ms=5) >= 1
    decisions = reconcile_asset(
        catalog,
        asset_id=source_b,
        coordinator=detail_index,
        spec_revision=contract.FACE_DETAIL_SPEC_REVISION,
    )
    assert decisions
    assigned = catalog.read_one(
        "SELECT person_id FROM face_person_links WHERE face_id=? AND decision='CONFIRMED'",
        (detail_face,),
    )
    assert assigned is not None and int(assigned["person_id"]) == person
    summaries = {
        int(item["collection_id"]): item
        for item in collections.list_collections(catalog)["collections"]
    }
    dynamic_summary = summaries[int(dynamic["collection_id"])]
    static_summary = summaries[int(static_only["collection_id"])]
    assert int(dynamic_summary["photo_count"]) == 2
    assert int(static_summary["photo_count"]) == 1
    assert prepared.target.exists()
    assert catalog.read_one(
        "SELECT state FROM face_index_generations WHERE generation_id=?",
        (detail_index.generation_id,),
    )["state"] == "READY"


def test_inbox_reason_summary_filters_and_cursors_are_read_only_and_private(api_env):
    photos = seed_library(api_env, {f"{i}.jpg": [(10, 10, 110, 110)] for i in range(5)})
    catalog = api_env.service.catalog
    person = add_person(catalog, name="家人")
    faces = [photos[f"{i}.jpg"]["faces"][0] for i in range(5)]
    for face, reason in zip(faces[:2], ("BORDERLINE", "SAME_IMAGE_CONFLICT"), strict=True):
        add_link(catalog, face, person, decision="SUGGESTED", reason=reason)
    with catalog.write() as connection:
        connection.execute(
            "UPDATE faces SET quality_state = 'LOW', quality_reason = 'BLURRY' WHERE face_id = ?",
            (faces[2],),
        )
    set_control(catalog, faces[3], "MANUAL_UNASSIGNED")

    async def scenario(client):
        assert (await client.get("/api/v1/faces/inbox/summary")).status_code == 401
        await api_env.authenticate(client)
        before = tuple(catalog.connection.iterdump())
        summary = (await client.get("/api/v1/faces/inbox/summary")).json()
        assert summary == {
            "total": 5,
            "all_total": 5, "quality_hidden": 1, "quality_view": "all", "index_failed": False, "index_error": None,
            "held": 0,
            "reasons": {
                "BORDERLINE": 1,
                "SAME_IMAGE_CONFLICT": 1,
                "BLURRY": 1,
                "MANUAL_UNASSIGNED": 1,
                "WAITING_INDEX": 1,
            },
        }
        page = (
            await client.get("/api/v1/faces/inbox", params={"kind": "suggested", "limit": 1})
        ).json()
        assert page["has_more"] and page["faces"][0]["organization_reason"] in (
            "BORDERLINE",
            "SAME_IMAGE_CONFLICT",
        )
        next_page = (
            await client.get(
                "/api/v1/faces/inbox", params={"kind": "suggested", "cursor": page["next_cursor"]}
            )
        ).json()
        assert {page["faces"][0]["face_id"], next_page["faces"][0]["face_id"]} == set(faces[:2])
        changed = await client.get(
            "/api/v1/faces/inbox", params={"kind": "quality", "cursor": page["next_cursor"]}
        )
        assert changed.status_code == 409
        for kind, expected in (("quality", faces[2]), ("manual", faces[3]), ("pending", faces[4])):
            response = await client.get("/api/v1/faces/inbox", params={"kind": kind})
            assert [f["face_id"] for f in response.json()["faces"]] == [expected]
        assert (
            await client.get("/api/v1/faces/inbox", params={"kind": "invalid"})
        ).status_code == 422
        assert tuple(catalog.connection.iterdump()) == before
        assert not any(
            field in repr(page) for field in ("confidence", "similarity", "vector", "bbox", "path")
        )

    api_env.scenario(scenario)


def test_summary_separates_open_redetection_hold_from_machine_quality(tmp_path):
    harness = RedetectionHarness(tmp_path)
    try:
        asset = harness.add_asset("held.jpg")
        person = harness.add_person()
        harness.seed_anchor(asset, person_id=person)
        harness.write_face_document(asset, [record()])
        low_asset = harness.add_asset("small.jpg")
        low = replace(record(), quality_state="LOW", quality_reason="SMALL")
        harness.write_face_document(low_asset, [low])
        before = tuple(harness.catalog.connection.iterdump())
        assert inbox_summary(harness.catalog) == {
            "total": 1, "reasons": {"SMALL": 1}, "held": 1,
            "all_total": 1, "quality_hidden": 1, "quality_view": "all", "index_failed": False, "index_error": None,
        }
        assert tuple(harness.catalog.connection.iterdump()) == before
    finally:
        harness.close()


def test_summary_waits_for_ready_generation_after_one_face_is_confirmed(tmp_path):
    harness = RedetectionHarness(tmp_path)
    try:
        for label in ("first.jpg", "second.jpg"):
            asset = harness.add_asset(label)
            harness.write_face_document(asset, [record()])
        index = FaceIndexCoordinator(harness.catalog)
        index.process_next(now_ms=2)
        assert index.generation()["state"] == "PENDING"
        assert inbox_summary(harness.catalog) == {
            "total": 2, "reasons": {"WAITING_INDEX": 2}, "held": 0,
            "all_total": 2, "quality_hidden": 0, "quality_view": "all", "index_failed": False, "index_error": None,
        }
        index.process_all(now_ms=3)
        assert inbox_summary(harness.catalog) == {
            "total": 2, "reasons": {"NO_MATCH": 2}, "held": 0,
            "all_total": 2, "quality_hidden": 0, "quality_view": "all", "index_failed": False, "index_error": None,
        }
    finally:
        harness.close()


def test_api_rematch_real_batches_need_csrf_keep_manual_knowledge_and_advance(api_env, monkeypatch):
    from photo_search.face import weights

    def forbidden(*args, **kwargs):
        raise AssertionError("stored-vector API must not load or verify models")

    monkeypatch.setattr(weights, "resolve_and_verify", forbidden)
    photos = seed_library(api_env, {f"{i}.jpg": [] for i in range(5)})
    catalog = api_env.service.catalog
    faces = [
        seed_document(catalog, photos[f"{i}.jpg"]["asset_id"], [record()])[0] for i in range(5)
    ]
    known = add_person(catalog, name="家人")
    add_link(catalog, faces[0], known)
    set_control(catalog, faces[4], "MANUAL_UNASSIGNED")
    index = FaceIndexCoordinator(catalog)
    index.process_all(now_ms=2)
    candidate_calls = []
    original_candidates = FaceIndexCoordinator.candidates

    def candidates(index):
        candidate_calls.append(True)
        return original_candidates(index)

    def forbidden_statistics(index):
        raise AssertionError("rematch API does not use index statistics")

    monkeypatch.setattr(FaceIndexCoordinator, "index_state", forbidden_statistics)
    monkeypatch.setattr(FaceIndexCoordinator, "candidates", candidates)

    async def scenario(client):
        url = "/api/v1/faces/rematch"
        assert (await client.post(url, json={"limit": 1})).status_code == 401
        csrf = await api_env.authenticate(client)
        before = tuple(catalog.connection.iterdump())
        assert (await client.post(url, json={"limit": 1})).status_code == 403
        headers = api_env.post_headers(csrf)
        for body in (
            {"limit": 0},
            {"limit": 51},
            {"limit": True},
            {"after_asset_id": -1},
            {"extra": 1},
        ):
            assert (await client.post(url, headers=headers, json=body)).status_code == 422
        assert tuple(catalog.connection.iterdump()) == before
        first = (await client.post(url, headers=headers, json={"limit": 1})).json()
        assert first["selected_assets"] == first["processed"] == first["merged"] == 1
        assert candidate_calls  # Matching still reads the representatives it needs.
        assert first["has_more"] and first["next_after_asset_id"]
        assert (
            catalog.read_one(
                "SELECT COUNT(*) AS n FROM face_person_links WHERE decision = 'CONFIRMED'"
            )["n"]
            == 2
        )
        second = (
            await client.post(
                url,
                headers=headers,
                json={"limit": 1, "after_asset_id": first["next_after_asset_id"]},
            )
        ).json()
        assert second["has_more"] and second["next_after_asset_id"] > first["next_after_asset_id"]
        last = (
            await client.post(
                url,
                headers=headers,
                json={"limit": 1, "after_asset_id": second["next_after_asset_id"]},
            )
        ).json()
        assert last["merged"] == 1 and not last["has_more"] and last["next_after_asset_id"] is None
        assert (
            catalog.read_one(
                "SELECT COUNT(*) AS n FROM face_person_links WHERE decision = 'CONFIRMED'"
            )["n"]
            == 4
        )
        assert (
            catalog.read_one(
                "SELECT mode FROM face_assignment_controls WHERE face_id = ?", (faces[4],)
            )["mode"]
            == "MANUAL_UNASSIGNED"
        )
        assert (
            catalog.read_one("SELECT 1 FROM face_person_links WHERE face_id = ?", (faces[4],))
            is None
        )
        again = (await client.post(url, headers=headers, json={})).json()
        assert again["processed"] == 0
        assert not any(
            field in repr(first)
            for field in ("similarity", "vector", "face_id", "path", "decisions")
        )

    api_env.scenario(scenario)


def test_manual_detail_is_not_reported_as_queued_and_remains_pending_filter(tmp_path):
    from photo_search.face.service import rematch_unassigned
    from photo_search.persons.albums import inbox_page

    harness = RedetectionHarness(tmp_path)
    try:
        asset = harness.add_asset("manual-detail.jpg")
        harness.write_face_document(asset, [record()], spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
        assert harness.catalog.read_one("SELECT COUNT(*) FROM face_index_outbox")[0] == 0
        summary = inbox_summary(harness.catalog)
        assert summary["reasons"] == {"MANUAL_DETAIL": 1}
        assert summary["index_failed"] is False
        page = inbox_page(harness.catalog, limit=10, cursor=None, kind="pending")
        assert len(page["faces"]) == 1
        assert page["faces"][0]["organization_reason"] == "MANUAL_DETAIL"
        assert page["faces"][0]["source_detail"] and not page["faces"][0]["automatic_detail"]
        assert rematch_unassigned(harness.catalog, limit=20)["processed"] == 0
        assert inbox_summary(harness.catalog)["reasons"] == {"MANUAL_DETAIL": 1}
    finally:
        harness.close()


def test_index_failure_is_visible_until_repair_without_false_no_match(tmp_path):
    from photo_search.catalog.errors import CatalogError

    harness = RedetectionHarness(tmp_path)
    try:
        for name in ("one.jpg", "two.jpg"):
            harness.write_face_document(harness.add_asset(name), [record()])
        rows = harness.catalog.read_all("SELECT face_id FROM face_index_outbox ORDER BY created_at,event_id")
        bad = str(rows[1]["face_id"])
        embedding = dict(harness.catalog.read_one("SELECT * FROM face_embeddings WHERE face_id=?", (bad,)))
        with harness.catalog.write() as connection:
            connection.execute("DELETE FROM face_embeddings WHERE face_id=?", (bad,))
        index = FaceIndexCoordinator(harness.catalog)
        assert index.process_next(now_ms=2)
        with pytest.raises(CatalogError):
            index.process_all(now_ms=3)
        failed = inbox_summary(harness.catalog)
        plan = harness.catalog.read_all(
            "EXPLAIN QUERY PLAN SELECT 1 FROM face_index_outbox "
            "WHERE state='PENDING' AND last_error_code IS NOT NULL LIMIT 1"
        )
        assert any("idx_face_index_outbox_pending" in str(row["detail"]) for row in plan)
        assert failed["index_failed"] is True and failed["index_error"] == "ARTIFACT_MISSING"
        assert failed["reasons"] == {"WAITING_INDEX": 2}
        assert index.generation()["state"] == "PENDING"
        with harness.catalog.write() as connection:
            connection.execute("UPDATE face_index_outbox SET last_error_code='PRIVATE_INTERNAL_TEXT' WHERE face_id=?", (bad,))
        assert inbox_summary(harness.catalog)["index_error"] == "OTHER"
        from photo_search.face.service import rematch_unassigned

        with pytest.raises(CatalogError) as retry_error:
            rematch_unassigned(harness.catalog, limit=20, publication_limit=20)
        assert retry_error.value.code == "ARTIFACT_MISSING"
        assert inbox_summary(harness.catalog)["index_failed"] is True
        assert harness.catalog.read_one(
            "SELECT state FROM face_index_outbox WHERE face_id=?", (bad,)
        )["state"] == "PENDING"
        columns = list(embedding)
        with harness.catalog.write() as connection:
            connection.execute("INSERT INTO face_embeddings (" + ",".join(columns) + ") VALUES (" + ",".join("?" for _ in columns) + ")", tuple(embedding[key] for key in columns))
        result = rematch_unassigned(harness.catalog, limit=20, publication_limit=20)
        assert result["index"]["published"] == 1
        assert harness.catalog.read_one(
            "SELECT state FROM face_index_outbox WHERE face_id=?", (bad,)
        )["state"] == "CONFIRMED"
        repaired = inbox_summary(harness.catalog)
        assert repaired["index_failed"] is False and repaired["index_error"] is None
        assert "WAITING_INDEX" not in repaired["reasons"]
    finally:
        harness.close()


@pytest.mark.parametrize("include_index_state", [True, False])
def test_rematch_recovers_automatic_detail_without_promoting_manual_detail(tmp_path, include_index_state):
    from photo_search.face import detail_policy
    from photo_search.face.processor import generation_id_for, queue_candidate
    from photo_search.face.service import rematch_unassigned

    harness = RedetectionHarness(tmp_path)
    try:
        auto = harness.add_asset("automatic-detail.jpg")
        manual = harness.add_asset("manual-detail.jpg")
        for asset in (auto, manual):
            harness.write_face_document(asset, [record()], spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
        row = harness.catalog.read_one("SELECT face_id,artifact_id,input_revision FROM faces WHERE asset_id=?", (auto,))
        with harness.catalog.write() as connection:
            detail_policy.authorize(connection, asset_id=auto, input_revision=row["input_revision"], artifact_id=row["artifact_id"], now_ms=1)
            queue_candidate(connection, face_id=row["face_id"], artifact_id=row["artifact_id"],
                            generation_id=generation_id_for(contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID, spec_revision=contract.FACE_DETAIL_SPEC_REVISION), now_ms=1)
            connection.execute("INSERT INTO face_detail_association_queue(asset_id,spec_revision,face_revision,queued_at) VALUES(?,?,1,1)", (auto, contract.FACE_DETAIL_SPEC_REVISION))
        outcome = rematch_unassigned(harness.catalog, limit=20, publication_limit=20, include_index_state=include_index_state)
        assert outcome["recovery_indices"][contract.FACE_DETAIL_SPEC_REVISION]["published"] == 1
        assert outcome["association"][contract.FACE_DETAIL_SPEC_REVISION]["processed"] == 1
        assert harness.catalog.read_one("SELECT 1 FROM face_detail_association_queue WHERE asset_id=?", (auto,)) is None
        assert harness.catalog.read_one("SELECT 1 FROM face_index_outbox o JOIN faces f ON f.face_id=o.face_id WHERE f.asset_id=?", (manual,)) is None
        assert inbox_summary(harness.catalog)["reasons"].get("MANUAL_DETAIL") == 1
    finally:
        harness.close()



@pytest.mark.parametrize("include_index_state", [True, False])
def test_detail_recovery_respects_shared_publication_budget_and_resumes(tmp_path, include_index_state):
    from photo_search.face import detail_policy
    from photo_search.face.processor import generation_id_for, queue_candidate
    from photo_search.face.service import rematch_unassigned

    harness = RedetectionHarness(tmp_path)
    try:
        for name in ("budget-a.jpg", "budget-b.jpg"):
            asset = harness.add_asset(name)
            harness.write_face_document(asset, [record()], spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
            face = harness.catalog.read_one("SELECT face_id,artifact_id,input_revision FROM faces WHERE asset_id=?", (asset,))
            with harness.catalog.write() as db:
                detail_policy.authorize(db, asset_id=asset, input_revision=face["input_revision"], artifact_id=face["artifact_id"], now_ms=1)
                queue_candidate(db, face_id=face["face_id"], artifact_id=face["artifact_id"], generation_id=generation_id_for(contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID, spec_revision=contract.FACE_DETAIL_SPEC_REVISION), now_ms=1)
                db.execute("INSERT INTO face_detail_association_queue(asset_id,spec_revision,face_revision,queued_at) VALUES(?,?,1,1)", (asset, contract.FACE_DETAIL_SPEC_REVISION))
        for attempt in range(10):
            before = harness.catalog.read_one("SELECT COALESCE(SUM(attempts),0) FROM face_index_outbox")[0]
            result = rematch_unassigned(harness.catalog, limit=20, publication_limit=1, include_index_state=include_index_state)
            after = harness.catalog.read_one("SELECT COALESCE(SUM(attempts),0) FROM face_index_outbox")[0]
            assert after - before <= 1
            if not result["recovery_pending"]:
                break
        assert not result["recovery_pending"]
        assert harness.catalog.read_one("SELECT COUNT(*) FROM face_detail_association_queue")[0] == 0
    finally:
        harness.close()

def test_face_index_publication_is_serialized_and_replays_interrupted_event(tmp_path, monkeypatch):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    from photo_search.catalog.db import Catalog

    harness = RedetectionHarness(tmp_path)
    try:
        for name in ("lock-a.jpg", "lock-b.jpg"):
            harness.write_face_document(harness.add_asset(name), [record()])
        active = 0
        maximum = 0
        gate = threading.Lock()
        original = FaceIndexCoordinator._publish
        def observed(self, event, *, now_ms):
            nonlocal active, maximum
            with gate:
                active += 1
                maximum = max(maximum, active)
            try:
                time.sleep(0.03)
                return original(self, event, now_ms=now_ms)
            finally:
                with gate:
                    active -= 1
        monkeypatch.setattr(FaceIndexCoordinator, "_publish", observed)
        def process():
            catalog = Catalog.open(harness.catalog.db_path, data_root=harness.data_root)
            try:
                return FaceIndexCoordinator(catalog).process_next(now_ms=2)
            finally:
                catalog.close()
        with ThreadPoolExecutor(max_workers=2) as executor:
            assert list(executor.map(lambda _: process(), range(2))) == [True, True]
        assert maximum == 1
        assert harness.catalog.read_one("SELECT COUNT(*) FROM face_index_outbox WHERE state='CONFIRMED'")[0] == 2
        third = harness.add_asset("crash.jpg")
        harness.write_face_document(third, [record()])
        index = FaceIndexCoordinator(harness.catalog)
        with pytest.raises(_InjectedCrash):
            index.process_next(now_ms=3, failpoint="after_publish")
        assert harness.catalog.read_one("SELECT COUNT(*) FROM face_index_outbox WHERE state='IN_FLIGHT'")[0] == 1
        assert process()
        assert harness.catalog.read_one("SELECT COUNT(*) FROM face_index_outbox WHERE state='IN_FLIGHT'")[0] == 0
    finally:
        harness.close()


def test_older_publication_does_not_confirm_a_newer_revision(tmp_path, monkeypatch):
    from photo_search.face.processor import queue_candidate

    harness = RedetectionHarness(tmp_path)
    try:
        asset = harness.add_asset("publication-race.jpg")
        harness.write_face_document(asset, [record()])
        index = FaceIndexCoordinator(harness.catalog)
        original = index._publish
        def publish_and_requeue(event, *, now_ms):
            face = original(event, now_ms=now_ms)
            with harness.catalog.write() as connection:
                queue_candidate(connection, face_id=event["face_id"], generation_id=event["generation_id"],
                                artifact_id=face["artifact_id"], now_ms=now_ms + 1)
            return face
        monkeypatch.setattr(index, "_publish", publish_and_requeue)
        assert index.process_next(now_ms=2)
        entry = harness.catalog.read_one("SELECT state,confirmation_revision FROM face_index_entries")
        assert entry["state"] == "PENDING_REPAIR" and entry["confirmation_revision"] == 2
        assert harness.catalog.read_one("SELECT COUNT(*) FROM face_index_outbox WHERE state='PENDING'")[0] == 1
        monkeypatch.setattr(index, "_publish", original)
        assert index.process_next(now_ms=4)
        entry = harness.catalog.read_one("SELECT state,confirmation_revision FROM face_index_entries")
        assert entry["state"] == "CONFIRMED" and entry["confirmation_revision"] == 2
    finally:
        harness.close()


def test_index_gate_is_cross_process_and_released_after_process_exit(tmp_path):
    import subprocess
    import sys
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from photo_search.catalog.db import Catalog

    harness = RedetectionHarness(tmp_path)
    child = None
    try:
        harness.write_face_document(harness.add_asset("cross-process.jpg"), [record()])
        child = subprocess.Popen(
            [sys.executable, "-c", "from photo_search.face.index import _FACE_INDEX_PUBLICATION_SLOT as s; "
             "s.acquire(); print('locked', flush=True); input()"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert child.stdout.readline().strip() == "locked"
        started = threading.Event()
        def process():
            catalog = Catalog.open(harness.catalog.db_path, data_root=harness.data_root)
            try:
                started.set()
                return FaceIndexCoordinator(catalog).process_next(now_ms=2)
            finally:
                catalog.close()
        with ThreadPoolExecutor(max_workers=1) as executor:
            running = executor.submit(process)
            assert started.wait(5)
            # The parent must not claim while the other process owns the gate.
            with pytest.raises(TimeoutError):
                running.result(timeout=0.3)
            assert harness.catalog.read_one("SELECT state FROM face_index_outbox")[0] == "PENDING"
            child.kill()
            child.wait(timeout=5)
            assert running.result(timeout=5) is True
        assert harness.catalog.read_one("SELECT state FROM face_index_outbox")[0] == "CONFIRMED"
    finally:
        if child is not None and child.poll() is None:
            child.kill()
            child.wait()
        harness.close()


def test_rematch_reports_pending_ordinary_publication_even_without_targets(tmp_path):
    from photo_search.face.service import rematch_unassigned

    harness = RedetectionHarness(tmp_path)
    try:
        for name in ("controlled-a.jpg", "controlled-b.jpg"):
            asset = harness.add_asset(name)
            harness.write_face_document(asset, [record()])
            face = harness.catalog.read_one("SELECT face_id FROM faces WHERE asset_id=?", (asset,))[0]
            harness.set_control(face, "MANUAL_UNASSIGNED")
        result = rematch_unassigned(harness.catalog, limit=20, publication_limit=1)
        assert result["selected_assets"] == 0 and not result["has_more"]
        assert result["recovery_pending"] is True
        assert rematch_unassigned(harness.catalog, limit=20, publication_limit=1)["recovery_pending"] is False
    finally:
        harness.close()


def test_detail_deferred_batch_rotates_without_losing_human_facts(tmp_path):
    from photo_search.face import detail_policy
    from photo_search.face.processor import generation_id_for, queue_candidate
    from photo_search.face.service import rematch_unassigned

    harness = RedetectionHarness(tmp_path)
    try:
        generation = generation_id_for(contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID, spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
        locked = []
        for i in range(21):
            asset = harness.add_asset(f"detail-queue-{i}.jpg")
            if i < 20:
                harness.write_face_document(asset, [record()], spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
                old = harness.catalog.read_one("SELECT face_id FROM faces WHERE asset_id=?", (asset,))[0]
                harness.set_control(old, "MANUAL_UNASSIGNED")
                locked.append(old)
                shifted = replace(record(), bbox=shifted_bbox(150), landmarks=shifted_landmarks(150))
                harness.write_face_document(asset, [shifted], spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
                face = harness.catalog.read_one("SELECT face_id,artifact_id,input_revision,face_revision FROM faces WHERE asset_id=? AND face_id<>?", (asset, old))
            else:
                harness.write_face_document(asset, [record()], spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
                face = harness.catalog.read_one("SELECT face_id,artifact_id,input_revision,face_revision FROM faces WHERE asset_id=?", (asset,))
            with harness.catalog.write() as db:
                detail_policy.authorize(db, asset_id=asset, input_revision=face["input_revision"], artifact_id=face["artifact_id"], now_ms=1)
                queue_candidate(db, face_id=face["face_id"], artifact_id=face["artifact_id"], generation_id=generation, now_ms=1)
                db.execute("INSERT INTO face_detail_association_queue(asset_id,spec_revision,face_revision,queued_at) VALUES(?,?,?,1)", (asset, contract.FACE_DETAIL_SPEC_REVISION, face["face_revision"]))
        first = rematch_unassigned(harness.catalog, limit=20, publication_limit=400)
        assert first["association"][contract.FACE_DETAIL_SPEC_REVISION]["deferred"] == 20
        assert first["recovery_pending"] is True
        second = rematch_unassigned(harness.catalog, limit=20, publication_limit=400)
        assert second["association"][contract.FACE_DETAIL_SPEC_REVISION]["processed"] == 1
        assert second["recovery_pending"] is True
        assert harness.catalog.read_one("SELECT COUNT(*) FROM face_detail_association_queue")[0] == 20
        assert harness.catalog.read_one("SELECT COUNT(*) FROM face_assignment_controls WHERE mode='MANUAL_UNASSIGNED'")[0] == 20
        assert all(harness.catalog.read_one("SELECT 1 FROM face_index_entries WHERE face_id=?", (face,)) is None for face in locked)
    finally:
        harness.close()


def test_deferred_rotation_does_not_overwrite_newer_queue_revision(tmp_path, monkeypatch):
    from photo_search.face import detail_policy
    from photo_search.face import index as face_index
    from photo_search.face.processor import generation_id_for, queue_candidate
    from photo_search.face.service import rematch_unassigned

    harness = RedetectionHarness(tmp_path)
    try:
        asset = harness.add_asset("concurrent-detail.jpg")
        harness.write_face_document(asset, [record()], spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
        face = harness.catalog.read_one("SELECT face_id,artifact_id,input_revision FROM faces WHERE asset_id=?", (asset,))
        with harness.catalog.write() as db:
            detail_policy.authorize(db, asset_id=asset, input_revision=face["input_revision"], artifact_id=face["artifact_id"], now_ms=1)
            queue_candidate(db, face_id=face["face_id"], artifact_id=face["artifact_id"], generation_id=generation_id_for(contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID, spec_revision=contract.FACE_DETAIL_SPEC_REVISION), now_ms=1)
            db.execute("INSERT INTO face_detail_association_queue(asset_id,spec_revision,face_revision,queued_at) VALUES(?,?,1,1)", (asset, contract.FACE_DETAIL_SPEC_REVISION))
        def changed_queue(catalog, index, *, asset_id):
            with catalog.write() as db:
                db.execute("UPDATE face_detail_association_queue SET face_revision=2,queued_at=7777 WHERE asset_id=?", (asset_id,))
            return False
        monkeypatch.setattr(face_index, "_index_complete", changed_queue)
        result = rematch_unassigned(harness.catalog, limit=20, publication_limit=20)
        assert result["recovery_pending"]
        row = harness.catalog.read_one("SELECT face_revision,queued_at FROM face_detail_association_queue WHERE asset_id=?", (asset,))
        assert tuple(row) == (2, 7777)
    finally:
        harness.close()


def test_stale_detail_authorization_rotates_without_reporting_processed(tmp_path):
    from photo_search.face import detail_policy
    from photo_search.face.processor import generation_id_for, queue_candidate
    from photo_search.face.service import rematch_unassigned

    harness = RedetectionHarness(tmp_path)
    try:
        assets = []
        for i in range(2):
            asset = harness.add_asset(f"stale-policy-{i}.jpg")
            assets.append(asset)
            harness.write_face_document(asset, [record()], spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
            face = harness.catalog.read_one("SELECT face_id,artifact_id,input_revision FROM faces WHERE asset_id=?", (asset,))
            with harness.catalog.write() as db:
                detail_policy.authorize(db, asset_id=asset, input_revision=face["input_revision"], artifact_id=face["artifact_id"], now_ms=1)
                queue_candidate(db, face_id=face["face_id"], artifact_id=face["artifact_id"], generation_id=generation_id_for(contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID, spec_revision=contract.FACE_DETAIL_SPEC_REVISION), now_ms=1)
                db.execute("INSERT INTO face_detail_association_queue(asset_id,spec_revision,face_revision,queued_at) VALUES(?,?,1,1)", (asset, contract.FACE_DETAIL_SPEC_REVISION))
        with harness.catalog.write() as db:
            db.execute("UPDATE face_detail_auto_assets SET policy_revision='obsolete' WHERE asset_id=?", (assets[0],))
        first = rematch_unassigned(harness.catalog, limit=1, publication_limit=20)
        assert first["processed"] == 0 and first["deferred"] == 1 and first["recovery_pending"]
        second = rematch_unassigned(harness.catalog, limit=1, publication_limit=20)
        assert second["processed"] == 1 and second["recovery_pending"]
        assert harness.catalog.read_one("SELECT 1 FROM face_detail_association_queue WHERE asset_id=?", (assets[0],))
        assert not harness.catalog.read_one("SELECT 1 FROM face_detail_association_queue WHERE asset_id=?", (assets[1],))
    finally:
        harness.close()


def test_detail_authorization_changed_after_check_refuses_association(tmp_path, monkeypatch):
    from photo_search.catalog.db import Catalog
    from photo_search.face import detail_policy
    from photo_search.face.processor import generation_id_for, queue_candidate
    from photo_search.face.service import rematch_unassigned

    harness = RedetectionHarness(tmp_path)
    other = None
    try:
        asset = harness.add_asset("authorization-race.jpg")
        harness.write_face_document(asset, [record()], spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
        face = harness.catalog.read_one("SELECT face_id,artifact_id,input_revision FROM faces WHERE asset_id=?", (asset,))
        with harness.catalog.write() as db:
            detail_policy.authorize(db, asset_id=asset, input_revision=face["input_revision"], artifact_id=face["artifact_id"], now_ms=1)
            queue_candidate(db, face_id=face["face_id"], artifact_id=face["artifact_id"], generation_id=generation_id_for(contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID, spec_revision=contract.FACE_DETAIL_SPEC_REVISION), now_ms=1)
            db.execute("INSERT INTO face_detail_association_queue(asset_id,spec_revision,face_revision,queued_at) VALUES(?,?,1,1)", (asset, contract.FACE_DETAIL_SPEC_REVISION))
        other = Catalog.open(harness.catalog.db_path, data_root=harness.data_root)
        original = harness.catalog.read_one
        changed = []
        def read_then_revoke(query, params=()):
            row = original(query, params)
            if not changed and "SELECT d.input_revision,d.artifact_id,d.policy_revision" in query:
                with other.write() as db:
                    db.execute("UPDATE face_detail_auto_assets SET policy_revision='obsolete' WHERE asset_id=?", (asset,))
                changed.append(True)
            return row
        monkeypatch.setattr(harness.catalog, "read_one", read_then_revoke)
        result = rematch_unassigned(harness.catalog, limit=20, publication_limit=20)
        assert changed and result["processed"] == 0 and result["recovery_pending"]
        assert original("SELECT 1 FROM face_detail_association_queue WHERE asset_id=?", (asset,))
        assert original("SELECT ready FROM face_detail_auto_assets WHERE asset_id=?", (asset,))[0] == 0
        assert original("SELECT 1 FROM face_person_links WHERE face_id=?", (face["face_id"],)) is None
    finally:
        if other is not None:
            other.close()
        harness.close()


def test_rename_repair_event_replays_into_candidate_index(tmp_path):
    from photo_search.persons.service import PersonService

    harness = RedetectionHarness(tmp_path)
    try:
        asset = harness.add_asset("rename-replay.jpg")
        harness.write_face_document(asset, [record()])
        coordinator = FaceIndexCoordinator(harness.catalog)
        assert coordinator.process_next(now_ms=2)
        face = harness.catalog.read_one("SELECT face_id FROM faces WHERE asset_id=?", (asset,))[0]
        with harness.catalog.write() as db:
            person = db.execute(
                "INSERT INTO persons(name,name_key,revision,created_at,updated_at) "
                "VALUES ('Before','before',1,1,1)"
            ).lastrowid
            db.execute(
                "INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,"
                "confidence,reason,revision,last_operation_id,created_at,updated_at) "
                "VALUES (?,?,'AUTO','CONFIRMED',0.9,NULL,1,NULL,1,1)", (face, person)
            )
        PersonService(harness.catalog).rename(
            person_id=person, name="After", request_id="rename-face-replay", expected_revision=1
        )
        assert harness.catalog.read_one(
            "SELECT state FROM face_index_entries WHERE face_id=?", (face,)
        )[0] == "PENDING_REPAIR"
        assert coordinator.process_next(now_ms=4)
        assert harness.catalog.read_one(
            "SELECT state,confirmation_revision FROM face_index_entries WHERE face_id=?", (face,)
        )[:] == ("CONFIRMED", 2)
        assert harness.catalog.read_one(
            "SELECT COUNT(*) FROM face_index_outbox WHERE face_id=? AND state='PENDING'", (face,)
        )[0] == 0
    finally:
        harness.close()
