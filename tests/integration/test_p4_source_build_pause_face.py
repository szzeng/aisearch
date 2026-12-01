import pytest
from p3_redetection_fixtures import RedetectionHarness, make_record, shifted_bbox, shifted_landmarks

from photo_search.face import index, service
from photo_search.refresh.pause import RefreshPause


@pytest.mark.parametrize("boundary", ["publication", "association"])
def test_face_durable_publication_resumes_from_the_same_page(tmp_path, monkeypatch, boundary):
    harness = RedetectionHarness(tmp_path)
    try:
        assets = [harness.add_asset(f"img-{i}.jpg") for i in range(3)]
        for asset in assets:
            harness.write_face_document(asset, [make_record(
                ordinal=0, bbox=shifted_bbox(0), landmarks=shifted_landmarks(0),
            )])
        monkeypatch.setattr(service, "run_queue", lambda *args, **kwargs: {"steps": 0})
        pause = RefreshPause()
        interrupted = False
        if boundary == "publication":
            original = index.FaceIndexCoordinator.process_next
            def wrapper(*args, **kwargs):
                nonlocal interrupted
                result = original(*args, **kwargs)
                if result and not interrupted:
                    interrupted = True
                    pause.pause()
                return result
            monkeypatch.setattr(index.FaceIndexCoordinator, "process_next", wrapper)
        else:
            original = index._reconcile_asset
            def wrapper(*args, **kwargs):
                nonlocal interrupted
                result = original(*args, **kwargs)
                if result and not interrupted:
                    interrupted = True
                    pause.pause()
                return result
            monkeypatch.setattr(index, "_reconcile_asset", wrapper)
        first = service.detect(harness.catalog, asset_ids=assets, claim_check=lambda: not pause.requested())
        assert interrupted and not harness.catalog.connection.in_transaction
        assert first["index_after_association"] == {}
        pending = harness.catalog.read_one(
            "SELECT COUNT(*) AS n FROM face_association_queue"
        )["n"]
        assert pending == (3 if boundary == "publication" else 2)
        pause.resume()
        resumed = service.detect(harness.catalog, asset_ids=assets, claim_check=lambda: not pause.requested())
        assert resumed["association"]["processed"] == pending
        assert harness.catalog.read_one("SELECT COUNT(*) AS n FROM face_association_queue")["n"] == 0
        assert harness.catalog.read_one(
            "SELECT COUNT(*) AS n FROM face_index_outbox WHERE state IN ('PENDING','IN_FLIGHT')"
        )["n"] == 0
        assert harness.catalog.read_one("SELECT COUNT(*) AS n FROM face_person_links WHERE decision='CONFIRMED'")["n"] == 3
        assert harness.catalog.read_one("SELECT COUNT(*) AS n FROM jobs")["n"] == 3
    finally:
        harness.close()
