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


def test_poster_targets_batch_metadata_and_recheck_frames_before_enqueue(api_env, monkeypatch):
    for i in range(10):
        (api_env.library / f"{i}.mp4").write_bytes(f"synthetic video {i}".encode())
    api_env.scan(api_env.register_source()["source_id"])
    catalog = api_env.service.catalog
    rows = catalog.read_all(
        "SELECT a.asset_id,a.sha256,l.location_id FROM assets a JOIN file_locations l "
        "ON l.asset_id=a.asset_id ORDER BY a.asset_id"
    )
    with catalog.write() as db:
        db.executemany(
            "INSERT INTO asset_video_metadata(asset_id,input_revision,location_id,probe_status,time_source,time_confidence,"
            "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,poster_time_ms,processor_id,updated_at) "
            "VALUES(?,?,?,'READY','FILE_MTIME','LOW','ABSENT','ABSENT',?,?,1,0,?,1)",
            [(row["asset_id"], "b" * 64 if i == 0 else row["sha256"], row["location_id"],
              "a" * 64, f"geo-{i}", "old" if i == 1 else POSTER_SPEC.processor_id)
             for i, row in enumerate(rows)],
        )

    def change_frame():
        with catalog.write() as db:
            db.execute("UPDATE asset_video_metadata SET poster_time_ms=999 WHERE asset_id=?",
                       (rows[2]["asset_id"],))
        return True

    class EnqueueReached(Exception):
        pass

    def capture(catalog, targets, **kwargs):
        assert kwargs["task_type"] == contract.video_face_task_type(0)
        assert targets == [{"asset_id": row["asset_id"], "input_revision": row["sha256"]}
                           for row in rows[3:9]]
        raise EnqueueReached

    monkeypatch.setattr(MediaCache, "is_published", lambda *args: True)
    monkeypatch.setattr(service, "enqueue_targets", capture)
    statements = []
    catalog.connection.set_trace_callback(statements.append)
    try:
        with pytest.raises(EnqueueReached):
            service.detect(catalog, video_poster=True, limit=9, claim_check=change_frame)
    finally:
        catalog.connection.set_trace_callback(None)
    reads = [s for s in statements if s.startswith("SELECT") and "asset_video_metadata" in s]
    assert len(reads) == 2


def test_video_hd_frame_uses_verified_current_location_and_detects_stale_fact(api_env, monkeypatch):
    from photo_search.catalog.errors import CatalogError
    from photo_search.media import video_processing

    (api_env.library / "frame.mp4").write_bytes(b"synthetic video")
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT a.asset_id,a.sha256,l.location_id FROM assets a JOIN file_locations l ON l.asset_id=a.asset_id")
    with catalog.write() as db:
        db.execute(
            "INSERT INTO asset_video_metadata(asset_id,input_revision,location_id,probe_status,time_source,time_confidence,"
            "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,poster_time_ms,processor_id,updated_at) "
            "VALUES(?,?,?,'READY','FILE_MTIME','LOW','ABSENT','ABSENT',?,'geo-hd',1,2000,?,1)",
            (row["asset_id"], row["sha256"], row["location_id"], "a" * 64, POSTER_SPEC.processor_id),
        )
    monkeypatch.setattr(video_processing, "_is_local_path", lambda path: True)
    monkeypatch.setattr(video_processing, "probe_video", lambda *a, **kw: SimpleNamespace(supported_codec=True, stream_index=3))
    calls = []
    def extract(path, **kwargs):
        calls.append((path, kwargs["poster_time_ms"], kwargs["stream_index"]))
        return b"ephemeral jpeg"
    monkeypatch.setattr(video_processing, "extract_face_frame", extract)
    payload, location_id = video_processing.read_face_frame(
        catalog, row["asset_id"], row["sha256"], 2000, cancelled=lambda: False,
    )
    assert payload == b"ephemeral jpeg" and location_id == row["location_id"]
    assert calls == [(api_env.library / "frame.mp4", 2000, 3)]
    with pytest.raises(CatalogError):
        video_processing.read_face_frame(catalog, row["asset_id"], row["sha256"], 2000,
                                         cancelled=lambda: False, source_ids=[source["source_id"] + 100])
    assert len(calls) == 1
    def stale_during_extract(path, **kwargs):
        with catalog.write() as db:
            db.execute("UPDATE asset_video_metadata SET poster_time_ms=1000 WHERE asset_id=?", (row["asset_id"],))
        return b"stale jpeg"
    monkeypatch.setattr(video_processing, "extract_face_frame", stale_during_extract)
    with pytest.raises(CatalogError):
        video_processing.read_face_frame(catalog, row["asset_id"], row["sha256"], 2000, cancelled=lambda: False)
    with catalog.write() as db:
        db.execute("UPDATE asset_video_metadata SET poster_time_ms=1000 WHERE asset_id=?", (row["asset_id"],))
    with pytest.raises(CatalogError):
        video_processing.read_face_frame(catalog, row["asset_id"], row["sha256"], 2000, cancelled=lambda: False)
    assert len(calls) == 1


def test_video_hd_detection_builds_all_avatars_from_one_frame(api_env, monkeypatch):
    from p3_redetection_fixtures import make_record, shifted_bbox, shifted_landmarks

    from photo_search.media import video_processing
    from photo_search.media.face_crop import crop_key, parse_bbox

    image = Image.new("RGB", (1280, 720), "red")
    encoded = io.BytesIO()
    image.save(encoded, format="JPEG")
    calls = []
    def read_frame(*args, **kwargs):
        calls.append(args)
        return encoded.getvalue(), 1
    monkeypatch.setattr(video_processing, "read_face_frame", read_frame)
    records = tuple(make_record(ordinal=i, bbox=shifted_bbox(i * 200),
                                landmarks=shifted_landmarks(i * 200)) for i in range(2))
    monkeypatch.setattr(processor, "analyze_image", lambda *args, **kwargs:
                        FaceDocument((1280, 720), (1280, 720), 1.0, records, 1))
    digest = "a" * 64
    payload = processor.extract_for_video_hd(
        api_env.service.catalog, asset_id=1, input_revision=digest, poster_time_ms=2000,
        device="cpu", data_root=api_env.data_root, engine_cache=SimpleNamespace(engine=lambda *a, **k: object()),
    )
    assert len(calls) == 1 and len(payload["faces"]) == 2
    cache = MediaCache.open(api_env.data_root)
    for face in payload["faces"]:
        path = cache.face_crop_path(key=crop_key(face_id=face["face_id"], box=parse_bbox(face["bbox"]), sha256=digest))
        with Image.open(path) as crop:
            assert max(crop.size) <= 256
    assert not list((api_env.data_root / "previews").rglob("*.jpg"))


def test_video_hd_avatar_rebuild_verifies_frame_dimensions(api_env, monkeypatch):
    from photo_search.api.routes import _crop_from_video_hd
    from photo_search.catalog.db import Catalog
    from photo_search.catalog.errors import CatalogError
    from photo_search.media import video_processing
    from photo_search.media.face_crop import parse_bbox

    encoded = io.BytesIO()
    Image.new("RGB", (1280, 720), "red").save(encoded, "JPEG")
    monkeypatch.setattr(video_processing, "read_face_frame", lambda *a, **kw: (encoded.getvalue(), 1))
    class Context:
        def __enter__(self): return object()
        def __exit__(self, *args): return None
    monkeypatch.setattr(Catalog, "open", lambda **kw: Context())
    box = parse_bbox([40, 40, 200, 200])
    crop = _crop_from_video_hd(api_env.data_root, 1, "a" * 64, 2000, box, (1280, 720))
    with Image.open(io.BytesIO(crop)) as image:
        assert max(image.size) <= 256
    with pytest.raises(CatalogError):
        _crop_from_video_hd(api_env.data_root, 1, "a" * 64, 2000, box, (720, 1280))


def test_video_hd_empty_publication_preserves_old_face_and_rejects_changed_frame(api_env):
    from p3_persons_page_fixtures import insert_face

    from photo_search.catalog.errors import CatalogError

    (api_env.library / "old.mp4").write_bytes(b"synthetic video")
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT a.asset_id,a.sha256,l.location_id FROM assets a JOIN file_locations l ON l.asset_id=a.asset_id")
    with catalog.write() as db:
        db.execute(
            "INSERT INTO asset_video_metadata(asset_id,input_revision,location_id,probe_status,time_source,time_confidence,"
            "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,poster_time_ms,processor_id,updated_at) "
            "VALUES(?,?,?,'READY','FILE_MTIME','LOW','ABSENT','ABSENT',?,'geo-publish',1,2000,?,1)",
            (row["asset_id"], row["sha256"], row["location_id"], "a" * 64, POSTER_SPEC.processor_id),
        )
    old_face = insert_face(catalog, asset_id=row["asset_id"], sha256=row["sha256"],
                           bbox=(10, 10, 50, 50), ordinal=0, location_id=row["location_id"])
    payload = processor.build_payload(input_revision=row["sha256"], location_id=row["location_id"],
                                      document=FaceDocument((1280, 720), (1280, 720), 1.0, (), 1),
                                      decode_format="JPEG", video_poster_time=2000, video_hd=True)
    ref = processor.artifact_ref(payload)
    prepared = SimpleNamespace(ref=SimpleNamespace(artifact_type="structured", artifact_id=ref["artifact_id"]),
                               payload=json.dumps(payload).encode())
    job = SimpleNamespace(subject_id=row["asset_id"], task_type=contract.FACE_VIDEO_HD_TASK_TYPE + "_2000")
    with catalog.write() as db:
        db.execute("UPDATE asset_video_metadata SET poster_time_ms=1000 WHERE asset_id=?", (row["asset_id"],))
    with pytest.raises(CatalogError):
        with catalog.write() as db:
            processor.persist_face_document(db, job=job, result=SimpleNamespace(input_revision=row["sha256"]),
                                            prepared=[prepared], now_ms=1)
    assert catalog.read_one("SELECT 1 FROM faces WHERE face_id=?", (old_face,))
    assert catalog.read_one("SELECT 1 FROM metadata WHERE key=?", (f"video_face_current:{row['asset_id']}",)) is None
    with catalog.write() as db:
        db.execute("UPDATE asset_video_metadata SET poster_time_ms=2000 WHERE asset_id=?", (row["asset_id"],))
        assert processor.persist_face_document(db, job=job, result=SimpleNamespace(input_revision=row["sha256"]),
                                               prepared=[prepared], now_ms=2)
    assert catalog.read_one("SELECT 1 FROM faces WHERE face_id=?", (old_face,))
    assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (f"video_face_current:{row['asset_id']}",))[0].endswith(":video-face@2:2000")
    from photo_search.persons import albums
    assert old_face in {face["face_id"] for face in albums.asset_faces(catalog, row["asset_id"])["faces"]}
    with catalog.write() as db:
        db.execute("DELETE FROM face_association_queue WHERE asset_id=?", (row["asset_id"],))
    assert old_face not in {face["face_id"] for face in albums.asset_faces(catalog, row["asset_id"])["faces"]}


@pytest.mark.parametrize("has_face", [False, True])
def test_video_hd_scheduler_is_idempotent_and_recovers_avatar(api_env, monkeypatch, has_face):
    from p3_redetection_fixtures import make_record, shifted_bbox, shifted_landmarks

    from photo_search.media import video_processing

    (api_env.library / "zero.mp4").write_bytes(b"synthetic video")
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT a.asset_id,a.sha256,l.location_id FROM assets a JOIN file_locations l ON l.asset_id=a.asset_id")
    with catalog.write() as db:
        db.execute(
            "INSERT INTO asset_video_metadata(asset_id,input_revision,location_id,probe_status,time_source,time_confidence,"
            "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,poster_time_ms,processor_id,updated_at) "
            "VALUES(?,?,?,'READY','FILE_MTIME','LOW','ABSENT','ABSENT',?,'geo-zero',1,2000,?,1)",
            (row["asset_id"], row["sha256"], row["location_id"], "a" * 64, POSTER_SPEC.processor_id),
        )
    cache = MediaCache.open(catalog.data_root)
    image = io.BytesIO()
    Image.new("RGB", (1280, 720), "white").save(image, "JPEG")
    cache.publish(cache.artifact_path(spec=POSTER_SPEC, sha256=row["sha256"]), image.getvalue())
    calls = []
    monkeypatch.setattr(video_processing, "read_face_frame", lambda *a, **k: (calls.append(1) or image.getvalue(), row["location_id"]))
    records = ((make_record(ordinal=0, bbox=shifted_bbox(0), landmarks=shifted_landmarks(0)),)
               if has_face else ())
    monkeypatch.setattr(processor, "analyze_image", lambda engine, image, **kw: FaceDocument(image.size, image.size, 1.0, records, 1))
    monkeypatch.setattr(service, "record_runtime_evidence", synthetic_runtime)
    engine_cache = SimpleNamespace(engine=lambda *a, **kw: object())
    options = dict(data_root=catalog.data_root, asset_ids=[row["asset_id"]], video_poster=True,
                   video_hd=True, engine_cache=engine_cache, device="cpu")
    first = service.detect(catalog, **options)
    second = service.detect(catalog, **options)
    assert first["run"]["steps"] == 1 and second["run"]["steps"] == 0
    assert len(calls) == 1
    job = catalog.read_one("SELECT state FROM jobs WHERE task_type=?", (contract.FACE_VIDEO_HD_TASK_TYPE + "_2000",))
    assert job["state"] == "SUCCEEDED"
    assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (f"video_face_current:{row['asset_id']}",))[0].endswith(":video-face@2:2000")
    if has_face:
        from photo_search.api import routes
        from photo_search.media.face_crop import crop_key, parse_bbox
        from photo_search.persons import albums

        face = catalog.read_one("SELECT face_id,bbox_json FROM faces WHERE asset_id=? AND spec_revision=?",
                                (row["asset_id"], contract.FACE_VIDEO_HD_SPEC_REVISION))
        assert face["face_id"] in {item["face_id"] for item in albums.asset_faces(catalog, row["asset_id"])["faces"]}
        path = cache.face_crop_path(key=crop_key(face_id=face["face_id"], box=parse_bbox(face["bbox_json"]), sha256=row["sha256"]))
        original = path.read_bytes()
        path.unlink()
        restored = []
        monkeypatch.setattr(routes, "_crop_from_video_hd", lambda *args: restored.append(args) or original)
        async def scenario(client):
            await api_env.authenticate(client)
            return await client.get(f"/api/v1/faces/{face['face_id']}/thumbnail")
        response = api_env.scenario(scenario)
        assert response.status_code == 200, response.text
        assert response.content == original and len(restored) == 1
        assert restored[0][4:] == (parse_bbox(face["bbox_json"]), (1280, 720))
        cache.artifact_path(spec=POSTER_SPEC, sha256=row["sha256"]).unlink()
        assert api_env.scenario(scenario).status_code == 200
        with catalog.write() as db:
            db.execute("DELETE FROM asset_video_metadata WHERE asset_id=?", (row["asset_id"],))
        assert api_env.scenario(scenario).status_code == 200


@pytest.mark.parametrize("new_has_face", [True, False])
def test_hd_frame_change_keeps_old_until_new_association_completes(api_env, monkeypatch, new_has_face):
    from p3_redetection_fixtures import make_record, shifted_bbox, shifted_landmarks

    from photo_search.media import video_processing
    from photo_search.persons import albums

    (api_env.library / "change.mp4").write_bytes(b"synthetic video")
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT a.asset_id,a.sha256,l.location_id FROM assets a JOIN file_locations l ON l.asset_id=a.asset_id")
    with catalog.write() as db:
        db.execute(
            "INSERT INTO asset_video_metadata(asset_id,input_revision,location_id,probe_status,time_source,time_confidence,"
            "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,poster_time_ms,processor_id,updated_at) "
            "VALUES(?,?,?,'READY','FILE_MTIME','LOW','ABSENT','ABSENT',?,'geo-change',1,1000,?,1)",
            (row["asset_id"], row["sha256"], row["location_id"], "a" * 64, POSTER_SPEC.processor_id),
        )
    data = io.BytesIO()
    Image.new("RGB", (1280, 720), "red").save(data, "JPEG")
    cache = MediaCache.open(catalog.data_root)
    cache.publish(cache.artifact_path(spec=POSTER_SPEC, sha256=row["sha256"]), data.getvalue())
    record = make_record(ordinal=0, bbox=shifted_bbox(0), landmarks=shifted_landmarks(0))
    detections = []
    def analyze(engine, image, **kwargs):
        detections.append(True)
        records = (record,) if len(detections) == 1 or new_has_face else ()
        return FaceDocument(image.size, image.size, 1.0, records, 1)
    monkeypatch.setattr(processor, "analyze_image", analyze)
    monkeypatch.setattr(service, "record_runtime_evidence", synthetic_runtime)
    monkeypatch.setattr(video_processing, "read_face_frame", lambda *a, **kw: (data.getvalue(), row["location_id"]))
    options = dict(data_root=catalog.data_root, asset_ids=[row["asset_id"]], video_poster=True,
                   video_hd=True, engine_cache=SimpleNamespace(engine=lambda *a, **kw: object()), device="cpu")
    service.detect(catalog, **options)
    old = catalog.read_one("SELECT face_id FROM faces WHERE asset_id=?", (row["asset_id"],))[0]
    with catalog.write() as db:
        db.execute("UPDATE face_person_links SET assignment_kind='MANUAL' WHERE face_id=?", (old,))
        db.execute("INSERT INTO face_assignment_controls(face_id,mode,revision,updated_at) VALUES(?,'MANUAL_ASSIGNED',1,1)", (old,))
        db.execute("UPDATE asset_video_metadata SET poster_time_ms=2000 WHERE asset_id=?", (row["asset_id"],))
    with monkeypatch.context() as interrupted:
        interrupted.setattr(service, "catch_up_index", lambda *a, **kw: {})
        interrupted.setattr(service, "reconcile", lambda *a, **kw: {"processed": 0})
        service.detect(catalog, **options)
    assert catalog.read_one("SELECT 1 FROM faces WHERE face_id=?", (old,))
    assert catalog.read_one("SELECT 1 FROM face_association_queue WHERE asset_id=?", (row["asset_id"],))
    assert old in {item["face_id"] for item in albums.asset_faces(catalog, row["asset_id"])["faces"]}

    async def cached_avatar(client):
        await api_env.authenticate(client)
        return await client.get(f"/api/v1/faces/{old}/thumbnail")
    assert api_env.scenario(cached_avatar).status_code == 200
    service.detect(catalog, **options)
    visible = {item["face_id"] for item in albums.asset_faces(catalog, row["asset_id"])["faces"]}
    assert old not in visible and len(visible) == int(new_has_face)
    assert catalog.read_one("SELECT 1 FROM faces WHERE face_id=?", (old,))


@pytest.mark.parametrize("first_error", ["SOURCE_FILE_MISSING", "DECODE_FAILED"])
def test_daily_backfill_replaces_old_video_results_after_success(api_env, monkeypatch, first_error):
    from p3_redetection_fixtures import make_record, shifted_bbox, shifted_landmarks

    from photo_search.media import video_processing
    from photo_search.persons import albums
    from photo_search.refresh.pipeline import _face_stage, _video_face_backlog
    from photo_search.refresh.progress import source_progress

    (api_env.library / "upgrade.mp4").write_bytes(b"synthetic video")
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT a.asset_id,a.sha256,l.location_id FROM assets a JOIN file_locations l ON l.asset_id=a.asset_id")
    with catalog.write() as db:
        db.execute(
            "INSERT INTO asset_video_metadata(asset_id,input_revision,location_id,probe_status,time_source,time_confidence,"
            "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,poster_time_ms,processor_id,updated_at) "
            "VALUES(?,?,?,'READY','FILE_MTIME','LOW','ABSENT','ABSENT',?,'geo-upgrade',1,2000,?,1)",
            (row["asset_id"], row["sha256"], row["location_id"], "a" * 64, POSTER_SPEC.processor_id),
        )
    cache = MediaCache.open(catalog.data_root)
    old_image, hd_image = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (320, 180), "white").save(old_image, "JPEG")
    Image.new("RGB", (1280, 720), "white").save(hd_image, "JPEG")
    cache.publish(cache.artifact_path(spec=POSTER_SPEC, sha256=row["sha256"]), old_image.getvalue())
    old_record = make_record(ordinal=0, bbox=shifted_bbox(0), landmarks=shifted_landmarks(0))
    hd_record = make_record(ordinal=0, bbox=[x * 4 for x in shifted_bbox(0)],
                            landmarks=[[x * 4, y * 4] for x, y in shifted_landmarks(0)])
    monkeypatch.setattr(processor, "analyze_image", lambda engine, image, **kw:
                        FaceDocument(image.size, image.size, 1.0, (hd_record if image.width == 1280 else old_record,), 1))
    monkeypatch.setattr(service, "record_runtime_evidence", synthetic_runtime)
    from photo_search.catalog.errors import CatalogError
    attempts = []
    def read_frame(*args, **kwargs):
        attempts.append(True)
        if len(attempts) == 1:
            raise CatalogError(first_error, "synthetic transient failure")
        return hd_image.getvalue(), row["location_id"]
    monkeypatch.setattr(video_processing, "read_face_frame", read_frame)
    engine = SimpleNamespace(engine=lambda *a, **kw: object(), verified_weights=lambda *a: None)
    service.detect(catalog, data_root=catalog.data_root, asset_ids=[row["asset_id"]],
                   video_poster=True, engine_cache=engine, device="cpu")
    old = catalog.read_one("SELECT face_id FROM faces WHERE asset_id=?", (row["asset_id"],))[0]
    person = catalog.read_one("SELECT person_id FROM face_person_links WHERE face_id=? AND decision='CONFIRMED'", (old,))[0]
    with catalog.write() as db:
        db.execute("UPDATE face_person_links SET assignment_kind='MANUAL' WHERE face_id=?", (old,))
        db.execute("INSERT INTO face_assignment_controls(face_id,mode,revision,updated_at) VALUES(?,'MANUAL_ASSIGNED',1,1)", (old,))
    assert row["asset_id"] in _video_face_backlog(catalog, scopes=[source["source_id"]], limit=10)
    failed = _face_stage(catalog, catalog.data_root, set(), source_detail=False, engine_cache=engine,
                         source_ids=[source["source_id"]], resume_pending=True)
    assert failed["steps"] == 1
    assert catalog.read_one("SELECT state FROM jobs WHERE task_type=?", (contract.FACE_VIDEO_HD_TASK_TYPE + "_2000",))[0] == ("BLOCKED" if first_error == "SOURCE_FILE_MISSING" else "FAILED")
    assert catalog.read_one("SELECT 1 FROM face_person_links WHERE face_id=? AND assignment_kind='MANUAL'", (old,))
    assert source_progress(catalog, source_id=source["source_id"], binding=None, available={"face": True})["stages"]["face"]["handled"] == 0
    assert row["asset_id"] in _video_face_backlog(catalog, scopes=[source["source_id"]], limit=10)
    result = _face_stage(catalog, catalog.data_root, set(), source_detail=False, engine_cache=engine,
                         source_ids=[source["source_id"]], resume_pending=True)
    assert result["steps"] == 1
    new = catalog.read_one("SELECT face_id FROM faces WHERE asset_id=? AND spec_revision=?",
                           (row["asset_id"], contract.FACE_VIDEO_HD_SPEC_REVISION))[0]
    new_person = catalog.read_one("SELECT person_id FROM face_person_links WHERE face_id=? AND decision='CONFIRMED'", (new,))[0]
    assert catalog.read_one("SELECT person_id FROM face_person_links WHERE face_id=? AND assignment_kind='MANUAL'", (old,))[0] == person
    page = albums.photo_page(catalog, cache, person_id=new_person, limit=10, cursor=None)
    assert [entry["asset_id"] for entry in page["assets"]] == [row["asset_id"]]
    assert source_progress(catalog, source_id=source["source_id"], binding=None, available={"face": True})["stages"]["face"]["handled"] == 1
    assert _video_face_backlog(catalog, scopes=[source["source_id"]], limit=10) == set()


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
    with monkeypatch.context() as replay:
        replay.setattr(service.FaceIndexCoordinator, "index_state",
                       lambda *_: pytest.fail("unused per-frame index scan"))
        replay.setattr(service, "job_counts", lambda *a, **kw: pytest.fail("unused per-frame job scan"))
        second = service.detect(catalog, data_root=catalog.data_root, asset_ids=[asset], video_poster=True,
                                engine_cache=fake_cache, device="cpu")
    assert first["run"]["steps"] == 1
    assert second["run"]["steps"] == 0
    assert calls == [(320, 240)]
    assert _video_face_backlog(catalog, scopes=[source["source_id"]], limit=1) == {asset}
    from photo_search.refresh.progress import source_progress
    progress = source_progress(catalog, source_id=source["source_id"], binding=None, available={"face": True})["stages"]["face"]
    assert progress["total"] == 1 and progress["handled"] == 0
    job = catalog.read_one("SELECT task_type,state FROM jobs WHERE subject_id=? AND task_type=?", (str(asset), contract.video_face_task_type(1000)))
    assert (job["task_type"], job["state"]) == (contract.video_face_task_type(1000), "SUCCEEDED")
    assert catalog.read_one("SELECT artifact_revision FROM artifacts WHERE input_revision=?", (digest,))[0] == contract.video_face_artifact_revision(1000)
    # Durable pending video work resumes even when the next refresh has no content delta.
    from photo_search.media import video_processing
    from photo_search.refresh.pipeline import _face_stage
    monkeypatch.setattr(video_processing, "read_face_frame", lambda *a, **kw: (payload.getvalue(), location))
    fake_cache.verified_weights = lambda root: None
    resumed = _face_stage(catalog, catalog.data_root, set(), source_detail=False, engine_cache=fake_cache,
                          source_ids=[source["source_id"]], resume_pending=True)
    assert resumed["steps"] == 1
    assert catalog.read_one("SELECT state FROM jobs WHERE task_type=?", (contract.FACE_VIDEO_HD_TASK_TYPE + "_1000",))[0] == "SUCCEEDED"
    assert _video_face_backlog(catalog, scopes=[source["source_id"]], limit=1) == set()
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
    result = service.detect(catalog, asset_ids=[video["asset_id"]], video_poster=True, **opts)
    assert result["run"]["steps"] == 0
    assert catalog.read_one("SELECT 1 FROM face_association_queue WHERE asset_id=?", (video["asset_id"],)) is None
    result = service.detect(catalog, asset_ids=[video["asset_id"]], video_poster=True, **opts)
    assert result["run"]["steps"] == 0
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
            assert response.status_code == 200
    asyncio.run(stale_crop())
    from photo_search.media.face_crop import crop_key
    crop_path = cache.face_crop_path(key=crop_key(face_id=face_id, box=parse_bbox(video_row["bbox_json"]), sha256=video["sha256"]))
    crop_path.unlink()
    async def missing_stale_crop():
        async with api_env.client() as client:
            await api_env.authenticate(client)
            return await client.get(f"/api/v1/faces/{face_id}/thumbnail")
    assert asyncio.run(missing_stale_crop()).status_code == 409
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
        if len(calls) == 1:
            pause.pending = True
        return document
    monkeypatch.setattr(processor, "analyze_image", pause_after_inference)
    from photo_search.media import video_processing
    monkeypatch.setattr(video_processing, "read_face_frame", lambda *a, **kw: (data.getvalue(), video["location_id"]))
    with catalog.write() as db:
        db.execute("UPDATE asset_video_metadata SET poster_time_ms=3000 WHERE asset_id=?", (video["asset_id"],))
    paused = _face_stage(catalog, catalog.data_root, {video["asset_id"]}, source_detail=True,
                         engine_cache=fake_cache, pause_control=pause)
    assert pause.waits == 1 and len(calls) == 2 and paused["steps"] == 2
    # User chose to replace old video results; new HD grouping may complete independently.
    assert catalog.read_one("SELECT 1 FROM face_association_queue WHERE asset_id=?", (video["asset_id"],)) is None
    current = catalog.read_one("SELECT face_id FROM faces WHERE asset_id=? AND artifact_id LIKE '%:3000'", (video["asset_id"],))[0]
    assert catalog.read_one("SELECT 1 FROM face_person_links WHERE face_id=? AND decision='CONFIRMED'", (current,)) is not None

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


@pytest.mark.parametrize("include_index_state", [True, False])
def test_rematch_recovers_interrupted_video_hd_without_redetection(api_env, monkeypatch, include_index_state):
    from p3_redetection_fixtures import make_record, shifted_bbox, shifted_landmarks

    from photo_search.media import video_processing

    (api_env.library / "recover-video.mp4").write_bytes(b"synthetic video")
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT a.asset_id,a.sha256,l.location_id FROM assets a JOIN file_locations l ON l.asset_id=a.asset_id")
    with catalog.write() as connection:
        connection.execute(
            "INSERT INTO asset_video_metadata(asset_id,input_revision,location_id,probe_status,time_source,time_confidence,"
            "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,poster_time_ms,processor_id,updated_at) "
            "VALUES(?,?,?,'READY','FILE_MTIME','LOW','ABSENT','ABSENT',?,'geo-retry',1,2000,?,1)",
            (row["asset_id"], row["sha256"], row["location_id"], "a" * 64, POSTER_SPEC.processor_id),
        )
    data = io.BytesIO()
    Image.new("RGB", (1280, 720), "white").save(data, "JPEG")
    cache = MediaCache.open(catalog.data_root)
    cache.publish(cache.artifact_path(spec=POSTER_SPEC, sha256=row["sha256"]), data.getvalue())
    calls = []
    monkeypatch.setattr(video_processing, "read_face_frame", lambda *args, **kwargs: (calls.append(1) or data.getvalue(), row["location_id"]))
    def analyze(engine, image, **kwargs):
        face = make_record(ordinal=0, bbox=shifted_bbox(0), landmarks=shifted_landmarks(0))
        return FaceDocument(image.size, image.size, 1.0, (face,), 1)
    monkeypatch.setattr(processor, "analyze_image", analyze)
    monkeypatch.setattr(service, "record_runtime_evidence", synthetic_runtime)
    result = service.detect(catalog, data_root=catalog.data_root, asset_ids=[row["asset_id"]],
        video_poster=True, video_hd=True, engine_cache=SimpleNamespace(engine=lambda *args, **kwargs: object()),
        device="cpu")
    assert result["run"]["steps"] == 1 and len(calls) == 1
    from photo_search.catalog.errors import ARTIFACT_MISSING, CatalogError
    from photo_search.face.index import FaceIndexCoordinator
    from photo_search.face.processor import generation_id_for, queue_candidate
    face = catalog.read_one("SELECT face_id,artifact_id FROM faces WHERE asset_id=? AND spec_revision=?", (row["asset_id"], contract.FACE_VIDEO_HD_SPEC_REVISION))
    with catalog.write() as db:
        db.execute("INSERT INTO face_assignment_controls(face_id,mode,revision,updated_at) VALUES(?,'MANUAL_UNASSIGNED',1,1)", (face["face_id"],))
        queue_candidate(db, face_id=face["face_id"], artifact_id=face["artifact_id"], generation_id=generation_id_for(contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID, spec_revision=contract.FACE_VIDEO_HD_SPEC_REVISION), now_ms=1)
        db.execute("INSERT INTO face_association_queue(asset_id,spec_revision,face_revision,queued_at) VALUES(?,?,1,1)", (row["asset_id"], contract.FACE_VIDEO_HD_SPEC_REVISION))
    original_publish = FaceIndexCoordinator._publish
    def failed_publish(*args, **kwargs):
        raise CatalogError(ARTIFACT_MISSING, "synthetic missing vector")
    monkeypatch.setattr(FaceIndexCoordinator, "_publish", failed_publish)
    with pytest.raises(CatalogError):
        service.rematch_unassigned(catalog, limit=20, publication_limit=400, include_index_state=include_index_state)
    assert catalog.read_one("SELECT 1 FROM face_association_queue WHERE asset_id=?", (row["asset_id"],))
    monkeypatch.setattr(FaceIndexCoordinator, "_publish", original_publish)
    before = len(calls)
    recovered = service.rematch_unassigned(catalog, limit=20, publication_limit=400, include_index_state=include_index_state)
    assert len(calls) == before
    assert recovered["association"][contract.FACE_VIDEO_HD_SPEC_REVISION]["processed"] == 1
    assert catalog.read_one("SELECT 1 FROM face_association_queue WHERE asset_id=?", (row["asset_id"],)) is None
    assert catalog.read_one("SELECT mode FROM face_assignment_controls WHERE face_id=?", (face["face_id"],))[0] == "MANUAL_UNASSIGNED"
    assert recovered["recovery_pending"] is False
