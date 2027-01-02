"""Repeated source-detail builds, using real persisted synthetic face results."""
from dataclasses import replace
from time import perf_counter

import pytest
from p3_persons_page_fixtures import add_link, add_person, seed_library, set_control

from integration.test_p4_person_detail_b import publish, record, settle
from photo_search.face import contract, detail_policy
from photo_search.face.index import FaceIndexCoordinator, _InjectedCrash, queue_candidate
from photo_search.refresh import pipeline
from photo_search.refresh.pipeline import _photo_face_stage
from photo_search.refresh.state import RefreshStatus


def _repeat(db, assets, monkeypatch, **kwargs):
    monkeypatch.setattr("photo_search.face.weights.resolve_and_verify", lambda *a: None)
    monkeypatch.setattr("photo_search.face.service.run_queue",
                        lambda *a, **kw: pytest.fail("published result sent for inference"))
    return _photo_face_stage(db, db.data_root, set(assets), **kwargs)


def test_repeat_build_avoids_republishing_and_reloading_representatives(api_env, monkeypatch):
    db = api_env.service.catalog
    assets = [row["asset_id"] for row in seed_library(
        api_env, {f"img{i}.jpg": [] for i in range(24)}
    ).values()]
    for i, asset in enumerate(assets):
        publish(db, asset, [record()] if i % 2 else [], source=True, automatic=True)
        assert settle(db, asset)["processed"] == 1
    before = db.read_one("SELECT COUNT(*) FROM face_index_outbox")[0]
    calls = []
    original = FaceIndexCoordinator.candidates

    def counted(index):
        calls.append(1)
        return original(index)

    monkeypatch.setattr(FaceIndexCoordinator, "candidates", counted)
    start = perf_counter()
    result = _repeat(db, assets, monkeypatch)
    elapsed = perf_counter() - start
    extra = db.read_one("SELECT COUNT(*) FROM face_index_outbox")[0] - before
    print(f"repeat {len(assets)} assets, {result['steps']} tasks, {extra} events, "
          f"{len(calls)} representative reads, {elapsed:.4f}s")
    assert result["steps"] == 0
    assert (extra, len(calls)) == (0, 0)
    assert db.read_one("SELECT COUNT(*) FROM face_detail_association_queue")[0] == 0
    assert db.read_one("SELECT COUNT(*) FROM face_person_links WHERE decision='CONFIRMED'")[0] == 12


def _settled_face(api_env):
    db = api_env.service.catalog
    asset = seed_library(api_env, {"photo.jpg": []})["photo.jpg"]["asset_id"]
    face = publish(db, asset, [record()], source=True, automatic=True)[0]
    assert settle(db, asset)["processed"] == 1
    return db, asset, face


@pytest.mark.parametrize("damage", ["entry", "candidate", "vector", "policy", "not_ready", "orphan"])
def test_repeat_repairs_incomplete_detail_projection(api_env, monkeypatch, damage):
    db, asset, face = _settled_face(api_env)
    with db.write() as conn:
        conn.execute({
            "entry": "DELETE FROM face_index_entries",
            "candidate": "DELETE FROM face_candidates",
            "vector": "UPDATE face_candidates SET vector_blob=x'00'",
            "policy": "UPDATE face_detail_auto_assets SET policy_revision='old'",
            "not_ready": "UPDATE face_detail_auto_assets SET ready=0",
            "orphan": "UPDATE face_index_entries SET state='PENDING_REPAIR',confirmed_at=NULL",
        }[damage])
    revision = db.read_one("SELECT sha256 FROM assets WHERE asset_id=?", (asset,))[0]
    assert detail_policy.restore(db, asset_id=asset, input_revision=revision, reuse_ready=True)
    assert db.read_one("SELECT ready FROM face_detail_auto_assets")[0] == 0
    events = db.read_one("SELECT COUNT(*) FROM face_index_outbox")[0]
    result = _repeat(db, [asset], monkeypatch)
    assert db.read_one("SELECT COUNT(*) FROM face_index_outbox")[0] == events
    assert result["steps"] == 0 and result["association"] == 1
    index = FaceIndexCoordinator(db, spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
    assert [candidate.face_id for candidate in index.candidates()] == [face]
    assert db.read_one("SELECT ready FROM face_detail_auto_assets")[0] == 1
    assert db.read_one("SELECT COUNT(*) FROM face_detail_association_queue")[0] == 0


@pytest.mark.parametrize("crash", [False, True])
def test_repeat_resumes_exact_pending_publication_and_reports_real_work(api_env, monkeypatch, crash):
    db, asset, face = _settled_face(api_env)
    index = FaceIndexCoordinator(db, spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
    with db.write() as conn:
        queue_candidate(conn, face_id=face, generation_id=index.generation_id,
                        artifact_id=conn.execute("SELECT artifact_id FROM faces").fetchone()[0], now_ms=8)
    if crash:
        with pytest.raises(_InjectedCrash):
            index.process_next(now_ms=9, failpoint="after_publish")
    before = db.read_one("SELECT COUNT(*) FROM face_index_outbox")[0]
    status = RefreshStatus(refresh_id="build", source_ids=[1], batch_size=128, started_at_ms=1, mode="build")
    observed = []
    original = status.set_activity

    def capture(**fields):
        original(**fields)
        observed.append(status.snapshot()["activity"])

    monkeypatch.setattr(status, "set_activity", capture)
    result = _repeat(db, [asset], monkeypatch, status=status)
    assert result["steps"] == 0 and result["association"] == 1
    assert db.read_one("SELECT COUNT(*) FROM face_index_outbox")[0] == before
    assert db.read_one("SELECT COUNT(*) FROM face_index_outbox WHERE state<>'CONFIRMED'")[0] == 0
    assert db.read_one("SELECT state FROM face_index_entries")[0] == "CONFIRMED"
    assert [(a["work_state"], a["completed"], a.get("metric")) for a in observed if a.get("work_state")] == [
        ("checking_faces", 1, "visited"), ("publishing_faces", 1, None), ("associating_faces", 1, "visited"),
    ]


def test_repeat_keeps_queued_work_and_late_manual_anchor(api_env, monkeypatch):
    db, asset, face = _settled_face(api_env)
    with db.write() as conn:
        conn.execute("INSERT INTO face_detail_association_queue VALUES(?,?,1,1)",
                     (asset, contract.FACE_DETAIL_SPEC_REVISION))
    assert _repeat(db, [asset], monkeypatch)["association"] == 1
    old = publish(db, asset, [record()])[0]
    for _ in range(2):
        assert _repeat(db, [asset], monkeypatch)["association"] == 0
    person = add_person(db, name="人工保留")
    add_link(db, old, person, assignment_kind="MANUAL")
    set_control(db, old, "MANUAL_ASSIGNED")
    assert _repeat(db, [asset], monkeypatch)["association"] == 1
    assert db.read_one("SELECT person_id FROM face_person_links WHERE face_id=? AND assignment_kind='MANUAL'",
                       (old,))[0] == person
    assert db.read_one("SELECT 1 FROM face_redetection_groups WHERE old_face_id=?", (old,))
    assert db.read_one("SELECT 1 FROM face_person_links WHERE face_id=?", (face,))


@pytest.mark.parametrize("busy", [False, True])
def test_deferred_build_keeps_settled_and_interrupted_results(api_env, monkeypatch, busy):
    db, asset, face = _settled_face(api_env)

    def unavailable(*args, **kwargs):
        raise (pipeline._BackgroundModelSlotBusy if busy else pipeline._BackgroundModelSlotCancelled)()

    monkeypatch.setattr(pipeline, "_background_model_slot", unavailable)
    index = FaceIndexCoordinator(db, spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
    for pending in (False, True):
        if pending:
            with db.write() as conn:
                queue_candidate(conn, face_id=face, generation_id=index.generation_id,
                                artifact_id=conn.execute("SELECT artifact_id FROM faces").fetchone()[0], now_ms=8)
        before = db.read_one("SELECT COUNT(*) FROM face_index_outbox")[0]
        result = _repeat(db, [asset], monkeypatch)
        assert result["reason"] == ("MODEL_RESOURCE_BUSY" if busy else "CANCELLED")
        assert db.read_one("SELECT COUNT(*) FROM face_index_outbox")[0] == before
        assert db.read_one("SELECT COUNT(*) FROM face_detail_association_queue")[0] == int(pending)


@pytest.mark.parametrize("seed", [10, 0])
def test_mixed_queue_reuses_snapshot_and_skips_identical_suggestions(api_env, monkeypatch, seed):
    db = api_env.service.catalog
    assets = [row["asset_id"] for row in seed_library(
        api_env, {f"mix{i}.jpg": [] for i in range(9)}
    ).values()]
    low = replace(record(seed=seed), quality_state="LOW", quality_reason=contract.QUALITY_SMALL)
    for i, asset in enumerate(assets):
        publish(db, asset, ([low], [], [record()])[i % 3], source=True, automatic=True)
        assert settle(db, asset)["processed"] == 1
    with db.write() as conn:
        conn.executemany("INSERT INTO face_detail_association_queue VALUES(?,?,1,?)",
                         [(a, contract.FACE_DETAIL_SPEC_REVISION, i) for i, a in enumerate(assets)])
    calls = []
    original = FaceIndexCoordinator.candidates

    def counted(index):
        calls.append(1)
        return original(index)

    monkeypatch.setattr(FaceIndexCoordinator, "candidates", counted)
    assert _repeat(db, assets, monkeypatch)["association"] == len(assets)
    assert len(calls) == 1
    sql = "SELECT * FROM face_person_links WHERE decision='SUGGESTED' ORDER BY face_id"
    suggestions = db.read_all(sql)
    assert len(suggestions) == (3 if seed == 0 else 0)
    assert _repeat(db, assets, monkeypatch)["association"] == 3
    assert len(calls) == 2
    assert db.read_all(sql) == suggestions  # Includes the revision and update timestamp.


def _add_confirmed_faces(conn, generation):
    """Populate one current, grouped face per synthetic detail document."""
    import hashlib
    import struct

    vector = struct.pack("<512f", *record().embedding)
    conn.execute(
        "INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,bbox_json,"
        "landmarks_json,det_score,face_pixels,blur_variance,quality_state,artifact_id,face_revision,created_at,updated_at) "
        "SELECT input_revision,asset_id,?,'synthetic',0,input_revision,'[1,1,100,100]','[]',1,100,200,'OK',"
        "artifact_id,1,1,1 FROM face_detail_auto_assets", (contract.FACE_DETAIL_SPEC_REVISION,),
    )
    conn.execute("INSERT INTO face_detail_coordinate_frames SELECT artifact_id,input_revision,640,480 FROM faces")
    conn.execute(
        "INSERT INTO face_embeddings SELECT face_id,?,?,512,'cosine','L2',?,?,1,1 FROM faces",
        (contract.FACE_PROCESSOR_ID, contract.FACE_SPACE_ID, vector, hashlib.sha256(vector).hexdigest()),
    )
    conn.execute("INSERT INTO face_index_entries SELECT ?,face_id,artifact_id,1,1,'CONFIRMED' FROM faces",
                 (generation,))
    conn.execute("INSERT INTO face_candidates SELECT ?,face_id,1,'OK',vector_blob,vector_sha256,1 FROM face_embeddings",
                 (generation,))
    conn.execute("INSERT INTO persons(person_id,created_at,updated_at) SELECT asset_id,1,1 FROM faces")
    conn.execute(
        "INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,revision,created_at,updated_at) "
        "SELECT face_id,asset_id,'AUTO','CONFIRMED',1,1,1,1 FROM faces"
    )


@pytest.mark.parametrize("grouped", [False, True])
def test_repeat_large_page_uses_indexed_lookups_and_no_new_work(tmp_path, monkeypatch, grouped):
    """Exercise a full 4,683-photo page with 21,085 unrelated published artifacts."""
    from integration.test_semantic_backlog_cost import _seed
    from photo_search.catalog.db import Catalog
    from photo_search.face.processor import _ensure_generation

    size = 4683
    with Catalog.open(data_root=tmp_path) as db:
        _seed(db, 23761, 21085)
        with db.write() as conn:
            conn.execute("UPDATE file_locations SET relative_path=relative_path||'.jpg',path_key=path_key||'.jpg'")
            generation = _ensure_generation(conn, now_ms=1, spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
            conn.execute("UPDATE face_index_generations SET state='READY' WHERE generation_id=?", (generation,))
            conn.execute(
                "INSERT INTO jobs(job_id,subject_type,subject_id,input_revision,task_type,processor_id,state,"
                "run_after,created_at,updated_at) SELECT asset_id+30000,'asset',CAST(asset_id AS TEXT),sha256,"
                "?,?,'SUCCEEDED',1,1,1 FROM assets WHERE asset_id<=?",
                (contract.FACE_DETAIL_AUTO_TASK_TYPE, contract.FACE_PROCESSOR_ID, size),
            )
            conn.execute(
                "INSERT INTO artifacts(artifact_id,processor_id,input_revision,artifact_type,artifact_revision,"
                "media_type,checksum_sha256,byte_size,storage_uri,job_id,lifecycle_state,created_at,updated_at) "
                "SELECT 'face-'||sha256,?,sha256,'structured',?,'test',sha256,1,'face-'||sha256,"
                "asset_id+30000,'PUBLISHED',1,1 FROM assets WHERE asset_id<=?",
                (contract.FACE_PROCESSOR_ID, contract.FACE_DETAIL_ARTIFACT_REVISION, size),
            )
            conn.execute(
                "INSERT INTO face_detail_auto_assets(asset_id,input_revision,artifact_id,policy_revision,ready,updated_at) "
                "SELECT asset_id,sha256,'face-'||sha256,?,1,1 FROM assets WHERE asset_id<=?",
                (detail_policy.POLICY_REVISION, size),
            )
            conn.execute(
                "INSERT INTO face_index_outbox(event_id,event_type,face_id,space_id,generation_id,projection_revision,"
                "payload_json,payload_checksum,state,created_at,updated_at) "
                "SELECT sha256,'UPSERT_FACE',sha256,?,?,1,'{}',sha256,'CONFIRMED',1,1 FROM assets",
                (contract.FACE_SPACE_ID, generation),
            )
            if grouped:
                _add_confirmed_faces(conn, generation)
        # Stop well before a regression can do 4,683 scans of the artifact/event history.
        ticks = 0

        def tick():
            nonlocal ticks
            ticks += 1
            return int(ticks > 15000)

        db.connection.set_progress_handler(tick, 1000)
        start = perf_counter()
        try:
            index = FaceIndexCoordinator(db, spec_revision=contract.FACE_DETAIL_SPEC_REVISION)
            with db.write() as conn:
                for i in range(64):
                    index._make_generation_ready(conn, now_ms=2)
                    assert detail_policy.published(db, i + 1, f"{i + 1:064x}")
                    assert not detail_policy.published(db, 10000 + i, f"{10000 + i:064x}")
            assert ticks < 100
            status = RefreshStatus(refresh_id="large", source_ids=[17], batch_size=128, started_at_ms=1, mode="build")
            result = _repeat(db, range(1, size + 1), monkeypatch, status=status)
        finally:
            db.connection.set_progress_handler(None, 0)
        print(f"repeat {size} synthetic results, grouped={grouped}, {ticks * 1000} VM steps, {perf_counter() - start:.4f}s")
        activity = status.snapshot()["activity"]
        assert activity["work_state"] == "checking_faces"
        assert activity["completed"] == activity["total"] == size
        assert result["targets"] == 0  # No new inference targets.
        assert result["steps"] == result["association"] == 0
        assert db.read_one("SELECT COUNT(*) FROM face_index_outbox")[0] == 23761
        assert db.read_one("SELECT COUNT(*) FROM face_person_links")[0] == (size if grouped else 0)
        assert db.read_one("SELECT COUNT(*) FROM face_detail_association_queue")[0] == 0
