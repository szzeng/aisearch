from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from photo_search.face import contract, processor, service
from photo_search.face.engine import FaceDocument
from photo_search.media.cache import MediaCache
from photo_search.media.video_processing import POSTER_SPEC
from photo_search.scheduler.contracts import RuntimeCapabilities


def synthetic_runtime(scheduler, spec, cache, *, now_ms, **kwargs):
    provider = {
        "name": "CPUExecutionProvider",
        "device": "cpu",
        "available": True,
        "health": "healthy",
        "precisions": ["FP32"],
        "health_checked_at": now_ms,
        "evidence_id": None,
    }
    snapshot = RuntimeCapabilities.seal(
        {
            "runtime_package_id": spec.runtime_package_id,
            "runtime_backend": "onnxruntime",
            "runtime_package_name": "onnxruntime-gpu",
            "runtime_package_version": spec.runtime_package_id.split("@")[1],
            "python_version": "3.12.10",
            "platform": "windows-x86_64",
            "driver_version": None,
            "providers": [provider],
            "health_status": "healthy",
            "health_checked_at": now_ms,
            "measured_at": now_ms,
            "evidence_ids": [],
            "failure_code": None,
        }
    )
    scheduler.record_capability(snapshot, now_ms=now_ms)
    scheduler.record_qualification(
        processor_id=spec.processor_id,
        spec_revision=spec.spec_revision,
        device="cpu",
        precision="FP32",
        provider_name="CPUExecutionProvider",
        runtime_package_id=spec.runtime_package_id,
        now_ms=now_ms,
    )
    return {"synthetic_runtime": True, "capability_revision": snapshot.capability_revision}


def test_video_poster_face_job_is_idempotent_for_empty_result(api_env, monkeypatch):
    (api_env.library / "clip.mp4").write_bytes(b"synthetic video")
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT a.asset_id,a.sha256,l.location_id FROM assets a JOIN file_locations l ON l.asset_id=a.asset_id")
    asset, digest, location = row["asset_id"], row["sha256"], row["location_id"]
    with catalog.write() as db:
        db.execute(
            "INSERT INTO asset_video_metadata(asset_id,input_revision,location_id,probe_status,time_source,time_confidence,"
            "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,poster_time_ms,processor_id,updated_at) "
            "VALUES(?,?,?,'READY','FILE_MTIME','LOW','ABSENT','ABSENT',?,'geo-test',1,1000,?,1)",
            (asset, digest, location, 'a'*64, POSTER_SPEC.processor_id),
        )
    cache = MediaCache.open(catalog.data_root)
    target = cache.artifact_path(spec=POSTER_SPEC, sha256=digest)
    payload = io.BytesIO()
    Image.new("RGB", (320, 240), (80, 90, 100)).save(payload, format="JPEG")
    calls = []
    unavailable = service.detect(catalog, data_root=catalog.data_root, asset_ids=[asset], video_poster=True, device="cpu")
    assert unavailable["enqueue"]["targets"] == 0
    assert catalog.read_one("SELECT 1 FROM jobs WHERE task_type=?", (contract.video_face_task_type(1000),)) is None
    from photo_search.refresh.pipeline import _video_face_backlog
    assert _video_face_backlog(catalog, scopes=[source["source_id"]], limit=1) == {asset}
    cache.publish(target, payload.getvalue())
    def analyze(engine, image, **kwargs):
        calls.append(image.size)
        return FaceDocument(image.size, image.size, 1.0, (), 1)
    monkeypatch.setattr(processor, "analyze_image", analyze)
    monkeypatch.setattr(service, "record_runtime_evidence", synthetic_runtime)
    fake_cache = SimpleNamespace(engine=lambda root, device: object())
    first = service.detect(catalog, data_root=catalog.data_root, asset_ids=[asset], video_poster=True,
                           engine_cache=fake_cache, device="cpu")
    second = service.detect(catalog, data_root=catalog.data_root, asset_ids=[asset], video_poster=True,
                            engine_cache=fake_cache, device="cpu")
    assert first["run"]["steps"] == 1
    assert second["run"]["steps"] == 0
    assert calls == [(320, 240)]
    assert _video_face_backlog(catalog, scopes=[source["source_id"]], limit=1) == set()
    from photo_search.refresh.progress import source_progress
    progress = source_progress(catalog, source_id=source["source_id"], binding=None, available={"face": True})["stages"]["face"]
    assert progress["total"] == 1 and progress["handled"] == 1
    job = catalog.read_one("SELECT task_type,state FROM jobs WHERE subject_id=? AND task_type=?", (str(asset), contract.video_face_task_type(1000)))
    assert (job["task_type"], job["state"]) == (contract.video_face_task_type(1000), "SUCCEEDED")
    assert catalog.read_one("SELECT artifact_revision FROM artifacts WHERE input_revision=?", (digest,))[0] == contract.video_face_artifact_revision(1000)
    # Durable pending video work resumes even when the next refresh has no content delta.
    from photo_search.refresh.pipeline import _face_stage
    with catalog.write() as db:
        db.execute("UPDATE jobs SET state='QUEUED' WHERE task_type=? AND subject_id=?", (contract.video_face_task_type(1000), str(asset)))
    fake_cache.verified_weights = lambda root: None
    resumed = _face_stage(catalog, catalog.data_root, set(), source_detail=False, engine_cache=fake_cache,
                          source_ids=[source["source_id"]], resume_pending=True)
    assert resumed["steps"] == 1
    # A late result for a changed poster must roll back without replacing facts.
    document = FaceDocument((320, 240), (320, 240), 1.0, (), 1)
    stale = processor.build_payload(input_revision=digest, location_id=location, document=document,
                                    decode_format="JPEG", video_poster_time=1000)
    with catalog.write() as db:
        db.execute("UPDATE asset_video_metadata SET poster_time_ms=2000 WHERE asset_id=?", (asset,))
    prepared = SimpleNamespace(ref=SimpleNamespace(artifact_type="structured", artifact_id="face-document:stale"),
                               payload=json.dumps(stale).encode())
    from photo_search.catalog.errors import CatalogError
    with pytest.raises(CatalogError):
        with catalog.write() as db:
            processor.persist_face_document(db, job=SimpleNamespace(subject_id=asset, task_type=contract.video_face_task_type(1000)),
                                            result=SimpleNamespace(input_revision=digest), prepared=[prepared], now_ms=1)
    assert catalog.read_one("SELECT COUNT(*) FROM faces WHERE asset_id=?", (asset,))[0] == 0
    # A successful empty frame must be restored if the poster returns to it.
    service.detect(catalog, data_root=catalog.data_root, asset_ids=[asset], video_poster=True, engine_cache=fake_cache, device="cpu")
    with catalog.write() as db:
        db.execute("UPDATE asset_video_metadata SET poster_time_ms=1000 WHERE asset_id=?", (asset,))
    before = len(calls)
    restored = service.detect(catalog, data_root=catalog.data_root, asset_ids=[asset], video_poster=True,
                              engine_cache=fake_cache, device="cpu")
    assert restored["run"]["steps"] == 1 and len(calls) == before
    assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (f"video_face_current:{asset}",))[0].endswith(":1000")
    assert catalog.read_one("SELECT COUNT(*) FROM faces WHERE asset_id=?", (asset,))[0] == 0
    # Missing/corrupt historical documents are blocked, never claimed complete;
    # restoration of the exact immutable bytes permits a later automatic retry.
    from photo_search.artifacts.store import ArtifactStore
    store = ArtifactStore.open(catalog.data_root)
    prior = catalog.read_one("SELECT * FROM artifacts WHERE artifact_revision=?", (contract.video_face_artifact_revision(2000),))
    path = store.resolve_uri(prior["storage_uri"])
    original = path.read_bytes()
    path.write_bytes(b"corrupted")
    with catalog.write() as db:
        db.execute("UPDATE asset_video_metadata SET poster_time_ms=2000 WHERE asset_id=?", (asset,))
    progress = source_progress(catalog, source_id=source["source_id"], binding=None, available={"face": True})["stages"]["face"]
    assert progress["handled"] == 0
    service.detect(catalog, data_root=catalog.data_root, asset_ids=[asset], video_poster=True, engine_cache=fake_cache, device="cpu")
    blocked = catalog.read_one("SELECT state,last_error_code FROM jobs WHERE task_type=? AND subject_id=?", (contract.video_face_task_type(2000), str(asset)))
    assert tuple(blocked) == ("BLOCKED", "ARTIFACT_MISSING")
    failed_stage = _face_stage(catalog, catalog.data_root, {asset}, source_detail=False, engine_cache=fake_cache)
    assert failed_stage["state"] == "FAILED" and failed_stage["reason"] == "ARTIFACT_MISSING"
    progress = source_progress(catalog, source_id=source["source_id"], binding=None, available={"face": True})["stages"]["face"]
    assert progress["handled"] == 0
    path.write_bytes(original)
    service.detect(catalog, data_root=catalog.data_root, asset_ids=[asset], video_poster=True, engine_cache=fake_cache, device="cpu")
    assert catalog.read_one("SELECT state FROM jobs WHERE task_type=? AND subject_id=?", (contract.video_face_task_type(2000), str(asset)))[0] == "SUCCEEDED"
    previous = catalog.read_one("SELECT * FROM artifacts WHERE artifact_revision=?", (contract.video_face_artifact_revision(1000),))
    previous_payload = json.loads(store.read(previous))
    assert store.reclaim(catalog, artifact_id=previous["artifact_id"], now_ms=catalog.now_ms())
    with catalog.write() as db:
        db.execute("UPDATE asset_video_metadata SET poster_time_ms=1000 WHERE asset_id=?", (asset,))
    service.detect(catalog, data_root=catalog.data_root, asset_ids=[asset], video_poster=True, engine_cache=fake_cache, device="cpu")
    assert catalog.read_one("SELECT state,last_error_code FROM jobs WHERE task_type=? AND subject_id=?", (contract.video_face_task_type(1000), str(asset)))[:] == ("BLOCKED", "ARTIFACT_MISSING")
    store.republish_reclaimed(catalog, artifact_id=previous["artifact_id"], payload=previous_payload, now_ms=catalog.now_ms())
    service.detect(catalog, data_root=catalog.data_root, asset_ids=[asset], video_poster=True, engine_cache=fake_cache, device="cpu")
    assert catalog.read_one("SELECT state FROM jobs WHERE task_type=? AND subject_id=?", (contract.video_face_task_type(1000), str(asset)))[0] == "SUCCEEDED"


def test_poster_matches_photo_and_preserves_human_assignment(api_env, monkeypatch):
    from p3_redetection_fixtures import make_record, shifted_bbox, shifted_landmarks

    from photo_search.media.cache import MediaCache
    from photo_search.persons import albums

    Image.new("RGB", (320, 240), (80, 90, 100)).save(api_env.library / "photo.jpg")
    (api_env.library / "clip.mp4").write_bytes(b"synthetic video for matching")
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    rows = catalog.read_all("SELECT a.asset_id,a.sha256,l.location_id,l.relative_path FROM assets a JOIN file_locations l ON l.asset_id=a.asset_id")
    photo = next(row for row in rows if row["relative_path"].endswith("photo.jpg"))
    video = next(row for row in rows if row["relative_path"].endswith("clip.mp4"))
    with catalog.write() as db:
        db.execute(
            "INSERT INTO asset_video_metadata(asset_id,input_revision,location_id,probe_status,time_source,time_confidence,"
            "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,poster_time_ms,processor_id,updated_at) "
            "VALUES(?,?,?,'READY','FILE_MTIME','LOW','ABSENT','ABSENT',?,'geo-match',1,1000,?,1)",
            (video["asset_id"], video["sha256"], video["location_id"], 'b'*64, POSTER_SPEC.processor_id),
        )
    cache = MediaCache.open(catalog.data_root)
    data = io.BytesIO()
    Image.new("RGB", (320, 240), (80, 90, 100)).save(data, format="JPEG")
    cache.publish(cache.artifact_path(spec=POSTER_SPEC, sha256=video["sha256"]), data.getvalue())
    face = make_record(ordinal=0, bbox=shifted_bbox(0), landmarks=shifted_landmarks(0), seed=0)
    document = FaceDocument((320, 240), (320, 240), 1.0, (face,), 1)
    monkeypatch.setattr(processor, "extract_for_asset", lambda catalog, **kw: processor.build_payload(
        input_revision=kw["input_revision"], location_id=photo["location_id"], document=document, decode_format="JPEG"))
    stopped = [False]
    def analyze_and_stop(engine, image, **kw):
        stopped[0] = True
        return document
    monkeypatch.setattr(processor, "analyze_image", analyze_and_stop)
    monkeypatch.setattr(service, "record_runtime_evidence", synthetic_runtime)
    fake_cache = SimpleNamespace(engine=lambda root, device: object())
    opts = dict(data_root=catalog.data_root, engine_cache=fake_cache, device="cpu")
    service.detect(catalog, asset_ids=[photo["asset_id"]], **opts)
    interrupted = service.detect(catalog, asset_ids=[video["asset_id"]], video_poster=True,
                                 claim_check=lambda: not stopped[0], **opts)
    assert interrupted["run"]["steps"] == 1
    assert catalog.read_one("SELECT 1 FROM face_association_queue WHERE asset_id=?", (video["asset_id"],))
    stopped[0] = False
    monkeypatch.setattr(processor, "analyze_image", lambda engine, image, **kw: document)
    from photo_search.refresh.pipeline import _face_stage
    fake_cache.verified_weights = lambda root: None
    result = _face_stage(catalog, catalog.data_root, set(), source_detail=True, engine_cache=fake_cache,
                         source_ids=[source["source_id"]], resume_pending=True)
    assert result["steps"] == 0
    assert catalog.read_one("SELECT 1 FROM face_association_queue WHERE asset_id=?", (video["asset_id"],)) is None
    result = _face_stage(catalog, catalog.data_root, {video["asset_id"]}, source_detail=True, engine_cache=fake_cache)
    assert result["steps"] == 0
    links = catalog.read_all("SELECT f.asset_id,l.person_id FROM faces f JOIN face_person_links l ON l.face_id=f.face_id WHERE l.decision='CONFIRMED'")
    assert len(links) == 2 and links[0]["person_id"] == links[1]["person_id"]
    page = albums.photo_page(catalog, cache, person_id=links[0]["person_id"], limit=10, cursor=None)
    assert {x["asset_id"] for x in page["assets"]} == {photo["asset_id"], video["asset_id"]}
    assert next(x for x in page["assets"] if x["asset_id"] == video["asset_id"])["media_type"] == "video"
    video_face = catalog.read_one("SELECT face_id FROM faces WHERE asset_id=?", (video["asset_id"],))[0]
    person_id = links[0]["person_id"]
    with catalog.write() as db:
        db.execute("UPDATE face_person_links SET assignment_kind='MANUAL' WHERE face_id=?", (video_face,))
    service.detect(catalog, asset_ids=[video["asset_id"]], video_poster=True, force=True, **opts)
    assert catalog.read_one("SELECT person_id,assignment_kind FROM face_person_links WHERE face_id=?", (video_face,))[:] == (person_id, "MANUAL")

    import asyncio
    face_id = catalog.read_one("SELECT face_id FROM faces WHERE asset_id=?", (video["asset_id"],))[0]
    async def crop():
        async with api_env.client() as client:
            await api_env.authenticate(client)
            response = await client.get(f"/api/v1/faces/{face_id}/thumbnail")
            assert response.status_code == 200, response.text
            assert Image.open(io.BytesIO(response.content)).format == "JPEG"
    asyncio.run(crop())
    from photo_search.catalog.errors import CatalogError
    from photo_search.media.face_crop import parse_bbox, recorded_face_frame
    video_row = catalog.read_one("SELECT * FROM faces WHERE face_id=?", (face_id,))
    artifact = catalog.read_one("SELECT * FROM artifacts WHERE artifact_id=?", (video_row["artifact_id"],))
    with pytest.raises(CatalogError):
        recorded_face_frame(catalog.data_root, dict(video_row), dict(artifact),
                            box=parse_bbox(video_row["bbox_json"]), sha256=video["sha256"], poster_time_ms=2000)

    with catalog.write() as db:
        db.execute("INSERT INTO face_assignment_controls(face_id,mode,revision,updated_at) VALUES(?,'MANUAL_UNASSIGNED',1,1)", (face_id,))
        db.execute("INSERT INTO face_exclusions(face_id,person_id,active,created_at) VALUES(?,?,1,1)", (face_id, person_id))
        db.execute("UPDATE asset_video_metadata SET poster_time_ms=2000 WHERE asset_id=?", (video["asset_id"],))
    async def stale_crop():
        async with api_env.client() as client:
            await api_env.authenticate(client)
            response = await client.get(f"/api/v1/faces/{face_id}/thumbnail")
            assert response.status_code == 409
    asyncio.run(stale_crop())
    from photo_search.refresh.pipeline import _video_face_backlog
    from photo_search.refresh.progress import source_progress
    progress = source_progress(catalog, source_id=source["source_id"], binding=None, available={"face": True})["stages"]["face"]
    assert progress["total"] == 2 and progress["handled"] == 1
    assert video["asset_id"] in _video_face_backlog(catalog, scopes=[source["source_id"]], limit=20)
    changed = service.detect(catalog, asset_ids=[video["asset_id"]], video_poster=True, **opts)
    assert changed["run"]["steps"] == 1
    assert catalog.read_one("SELECT state FROM jobs WHERE task_type=? AND subject_id=?", (contract.video_face_task_type(2000), str(video["asset_id"])))[0] == "SUCCEEDED"
    ids = {r["face_id"] for r in catalog.read_all("SELECT face_id FROM faces WHERE asset_id=?", (video["asset_id"],))}
    assert face_id in ids and len(ids) == 2
    new_face = next(value for value in ids if value != face_id)
    from photo_search.persons.mapping import hold_face_ids
    assert new_face in hold_face_ids(catalog.connection, asset_id=video["asset_id"])
    assert catalog.read_one("SELECT 1 FROM face_person_links WHERE face_id=? AND decision='CONFIRMED'", (new_face,)) is None
    assert catalog.read_one("SELECT person_id,assignment_kind FROM face_person_links WHERE face_id=?", (face_id,))[:] == (person_id, "MANUAL")
    assert catalog.read_one("SELECT 1 FROM artifacts WHERE artifact_revision=?", (contract.video_face_artifact_revision(2000),)) is not None

    class PauseProbe:
        pending = False
        waits = 0
        def requested(self):
            return self.pending
        def checkpoint(self):
            if self.pending:
                self.pending = False
                self.waits += 1
    pause = PauseProbe()
    fake_cache.release_sessions = lambda: None
    calls = []
    def pause_after_inference(engine, image, **kw):
        calls.append(True)
        pause.pending = True
        return document
    monkeypatch.setattr(processor, "analyze_image", pause_after_inference)
    with catalog.write() as db:
        db.execute("UPDATE asset_video_metadata SET poster_time_ms=3000 WHERE asset_id=?", (video["asset_id"],))
    paused = _face_stage(catalog, catalog.data_root, {video["asset_id"]}, source_detail=True,
                         engine_cache=fake_cache, pause_control=pause)
    assert pause.waits == 1 and len(calls) == 1 and paused["steps"] == 1
    # The queue stays pending while an older frame carries unresolved human controls.
    assert catalog.read_one("SELECT 1 FROM face_association_queue WHERE asset_id=?", (video["asset_id"],))
    current = catalog.read_one("SELECT face_id FROM faces WHERE asset_id=? AND artifact_id LIKE '%:3000'", (video["asset_id"],))[0]
    assert current in hold_face_ids(catalog.connection, asset_id=video["asset_id"])
    assert catalog.read_one("SELECT 1 FROM face_person_links WHERE face_id=? AND decision='CONFIRMED'", (current,)) is None

    # Returning to an earlier frame restores its immutable document without inference.
    with catalog.write() as db:
        db.execute("UPDATE asset_video_metadata SET poster_time_ms=2000 WHERE asset_id=?", (video["asset_id"],))
    monkeypatch.setattr(processor, "analyze_image", lambda *a, **kw: pytest.fail("existing frame must not infer again"))
    restored = service.detect(catalog, asset_ids=[video["asset_id"]], video_poster=True, **opts)
    assert restored["run"]["steps"] == 1
    assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (f"video_face_current:{video['asset_id']}",))[0].endswith(":2000")
    assert catalog.read_one("SELECT 1 FROM faces WHERE face_id=?", (new_face,))
    assert catalog.read_one("SELECT 1 FROM face_exclusions WHERE face_id=? AND active=1", (face_id,))
    with catalog.write() as db:
        db.execute("INSERT INTO face_assignment_controls(face_id,mode,revision,updated_at) VALUES(?,'MANUAL_UNASSIGNED',1,1)", (new_face,))
    assert new_face not in hold_face_ids(catalog.connection, asset_id=video["asset_id"])
    service.detect(catalog, asset_ids=[video["asset_id"]], video_poster=True, **opts)
    assert catalog.read_one("SELECT 1 FROM face_association_queue WHERE asset_id=?", (video["asset_id"],)) is None


def test_daily_enrichment_passes_pause_control_to_face_stage(api_env, monkeypatch):
    from photo_search.refresh import pipeline
    from photo_search.refresh.state import RefreshStatus

    pause = SimpleNamespace(requested=lambda: False, checkpoint=lambda: None)
    seen = []
    monkeypatch.setattr(pipeline, "_video_face_backlog", lambda *a, **kw: set())
    def face(*args, **kwargs):
        seen.append(kwargs.get("pause_control"))
        return {"state": pipeline.STAGE_OK}
    monkeypatch.setattr(pipeline, "_face_stage", face)
    monkeypatch.setattr(pipeline, "_stage", lambda status, name, runner: runner() if name == "face" else {"state": pipeline.STAGE_OK})
    status = RefreshStatus(refresh_id="daily-pause", source_ids=[1], batch_size=2, started_at_ms=0)
    pipeline._enrichment_stages(api_env.service, status, mode=pipeline.REFRESH_MODE_DAILY,
        scopes=[1], content_delta=set(), location_delta=set(), delta_overflow=False,
        encoder_factory=None, manifest_path=None, device="cpu", device_policy="cpu_allowed",
        cancel_check=None, pause_control=pause)
    assert seen == [pause]


@pytest.mark.parametrize("mode", ["unassigned", "assigned", "excluded"])
def test_changed_poster_holds_new_face_for_each_human_control(tmp_path, mode):
    from p3_person_fixtures import PersonHarness

    from photo_search.persons.mapping import hold_face_ids

    harness = PersonHarness(tmp_path)
    try:
        asset = harness.add_asset("clip.mp4")
        old = harness.add_face(asset, ordinal=0)
        new = harness.add_face(asset, ordinal=1)
        person = harness.add_person(name="人工人物")
        digest = harness.catalog.read_one("SELECT sha256 FROM assets WHERE asset_id=?", (asset,))[0]
        current_artifact = processor.artifact_id_for(digest) + ":video-poster-1:2000"
        with harness.catalog.write() as db:
            db.execute("UPDATE faces SET artifact_id='older-frame' WHERE face_id=?", (old,))
            db.execute("UPDATE faces SET artifact_id=? WHERE face_id=?", (current_artifact, new))
            db.execute("INSERT INTO asset_video_metadata(asset_id,input_revision,probe_status,time_source,time_confidence,"
                       "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,poster_time_ms,processor_id,updated_at) "
                       "VALUES(?,?,'READY','FILE_MTIME','LOW','ABSENT','ABSENT',?,'geo-control',1,2000,?,1)",
                       (asset, digest, 'c'*64, POSTER_SPEC.processor_id))
            if mode == "excluded":
                db.execute("INSERT INTO face_exclusions(face_id,person_id,active,created_at) VALUES(?,?,1,1)", (old, person))
            else:
                control = "MANUAL_UNASSIGNED" if mode == "unassigned" else "MANUAL_ASSIGNED"
                db.execute("INSERT INTO face_assignment_controls(face_id,mode,revision,updated_at) VALUES(?,?,1,1)", (old, control))
        assert new in hold_face_ids(harness.catalog.connection, asset_id=asset)
        with harness.catalog.write() as db:
            db.execute("INSERT INTO face_assignment_controls(face_id,mode,revision,updated_at) VALUES(?,'MANUAL_UNASSIGNED',1,1)", (new,))
        assert new not in hold_face_ids(harness.catalog.connection, asset_id=asset)
    finally:
        harness.close()
