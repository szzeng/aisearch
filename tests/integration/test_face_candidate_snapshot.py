import sqlite3
import struct
from contextlib import contextmanager
from hashlib import sha256

import pytest

from photo_search.catalog.db import Catalog
from photo_search.face import contract
from photo_search.face import index as face_index

_REAL_INDEX_COMPLETE = face_index._index_complete


@pytest.fixture
def queued_catalog(tmp_path, monkeypatch):
    catalog = Catalog.open(data_root=tmp_path)
    with catalog.write() as conn:
        for asset in (1, 2):
            conn.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(?,?,0,1)",
                         (asset, f"{asset:064x}"))
            conn.execute("INSERT INTO face_association_queue VALUES(?,?,1,?)",
                         (asset, contract.FACE_SPEC_REVISION, asset))
    coordinator = face_index.FaceIndexCoordinator(catalog)
    monkeypatch.setattr(coordinator, "active_generation", lambda: {"state": "READY"})
    monkeypatch.setattr(face_index, "_index_complete", lambda *args, **kwargs: True)
    try:
        yield catalog, coordinator
    finally:
        catalog.close()


def test_batch_reuses_snapshot_only_for_queue_deletions(queued_catalog, monkeypatch):
    catalog, coordinator = queued_catalog
    calls = []
    monkeypatch.setattr(coordinator, "candidates", lambda: calls.append(1) or [])
    result = face_index.reconcile(catalog, coordinator=coordinator)
    assert result["processed"] == 2 and result["deferred"] == 0
    assert len(calls) == 1
    assert catalog.read_one("SELECT COUNT(*) FROM face_association_queue")[0] == 0


@pytest.mark.parametrize("external", [False, True])
def test_human_change_between_assets_invalidates_snapshot(queued_catalog, monkeypatch, external):
    catalog, coordinator = queued_catalog
    calls = []
    monkeypatch.setattr(coordinator, "candidates", lambda: calls.append(1) or [])
    original = face_index._reconcile_asset

    def reconcile_one(*args, **kwargs):
        result = original(*args, **kwargs)
        if kwargs["asset_id"] == 1:
            if external:
                with sqlite3.connect(catalog.db_path) as other:
                    other.execute("INSERT INTO persons(revision,created_at,updated_at) VALUES(1,1,1)")
            else:
                with catalog.write() as conn:
                    conn.execute("INSERT INTO persons(revision,created_at,updated_at) VALUES(1,1,1)")
        return result

    monkeypatch.setattr(face_index, "_reconcile_asset", reconcile_one)
    assert face_index.reconcile(catalog, coordinator=coordinator)["processed"] == 2
    assert len(calls) == 2


@pytest.mark.parametrize("always_change", [False, True])
def test_changed_candidate_read_retries_or_defers_without_deleting_queue(queued_catalog, monkeypatch, always_change):
    catalog, coordinator = queued_catalog
    calls = []

    def candidates():
        calls.append(1)
        if always_change or len(calls) == 1:
            with sqlite3.connect(catalog.db_path) as other:
                other.execute("INSERT INTO persons(revision,created_at,updated_at) VALUES(1,1,1)")
        return []

    monkeypatch.setattr(coordinator, "candidates", candidates)
    result = face_index.reconcile(catalog, coordinator=coordinator, limit=1)
    if always_change:
        assert result["processed"] == 0 and result["deferred"] == 2
        assert catalog.read_one("SELECT COUNT(*) FROM face_association_queue")[0] == 2
        assert len(calls) == 6
    else:
        assert result["processed"] == 1 and result["deferred"] == 0
        assert catalog.read_one("SELECT COUNT(*) FROM face_association_queue")[0] == 1
        assert len(calls) == 2


def test_commit_after_candidate_read_is_rechecked_inside_write_transaction(queued_catalog, monkeypatch):
    catalog, coordinator = queued_catalog
    calls = []
    monkeypatch.setattr(coordinator, "candidates", lambda: calls.append(1) or [])
    original = face_index.asset_faces
    injected = []

    def asset_faces(*args, **kwargs):
        result = original(*args, **kwargs)
        if not injected:
            with sqlite3.connect(catalog.db_path) as other:
                other.execute("INSERT INTO persons(revision,created_at,updated_at) VALUES(1,1,1)")
            injected.append(True)
        return result

    monkeypatch.setattr(face_index, "asset_faces", asset_faces)
    result = face_index.reconcile(catalog, coordinator=coordinator, limit=1)
    assert result["processed"] == 1 and result["deferred"] == 0
    assert len(calls) == 2
    assert catalog.read_one("SELECT COUNT(*) FROM face_association_queue")[0] == 1


def test_index_incomplete_after_snapshot_retry_keeps_asset_queued(queued_catalog, monkeypatch):
    from p3_persons_page_fixtures import insert_face

    catalog, coordinator = queued_catalog
    face_id = insert_face(catalog, asset_id=1, sha256=f"{1:064x}", bbox=(0, 0, 100, 100), ordinal=0)
    with catalog.write() as conn:
        conn.execute("INSERT INTO face_index_generations VALUES(?,?,?,?,?,'cosine','L2','READY',1,1,1)",
                     (coordinator.generation_id, contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID,
                      contract.FACE_SPEC_REVISION, 512))
        artifact_id = conn.execute("SELECT artifact_id FROM faces WHERE face_id=?", (face_id,)).fetchone()[0]
        conn.execute("INSERT INTO face_index_entries VALUES(?,?,?,1,1,'CONFIRMED')",
                     (coordinator.generation_id, face_id, artifact_id))
    monkeypatch.setattr(face_index, "_index_complete", _REAL_INDEX_COMPLETE)
    reads = []

    def candidates():
        reads.append(True)
        if len(reads) == 1:
            with sqlite3.connect(catalog.db_path) as other:
                other.execute("UPDATE face_index_entries SET state='PENDING_REPAIR', confirmed_at=NULL "
                              "WHERE face_id=?", (face_id,))
        return []

    monkeypatch.setattr(coordinator, "candidates", candidates)
    result = face_index.reconcile(catalog, coordinator=coordinator, asset_ids=[1])
    assert result["processed"] == 0 and result["deferred"] == 1
    assert catalog.read_one("SELECT COUNT(*) FROM face_association_queue WHERE asset_id=1")[0] == 1
    assert catalog.read_one("SELECT COUNT(*) FROM face_person_links")[0] == 0


def test_housekeeping_before_write_body_commits_and_retries(queued_catalog, monkeypatch):
    catalog, coordinator = queued_catalog
    calls, housekeeping = [], []
    monkeypatch.setattr(coordinator, "candidates", lambda: calls.append(1) or [])
    original = catalog.write

    @contextmanager
    def write():
        with original() as conn:
            if not housekeeping:
                conn.execute("INSERT INTO persons(revision,created_at,updated_at) VALUES(1,1,1)")
                housekeeping.append(True)
            yield conn

    monkeypatch.setattr(catalog, "write", write)
    result = face_index.reconcile(catalog, coordinator=coordinator, limit=1)
    assert result["processed"] == 1 and result["deferred"] == 0
    assert len(calls) == 2
    assert catalog.read_one("SELECT COUNT(*) FROM persons")[0] == 1


def test_generation_publication_between_assets_forces_reload(queued_catalog, monkeypatch):
    catalog, coordinator = queued_catalog
    with catalog.write() as conn:
        conn.execute("INSERT INTO face_index_generations VALUES(?,?,?,?,?,'cosine','L2','PENDING',0,1,1)",
                     ("test-generation", "test-space", "test-processor", "test-spec", 512))
    calls = []
    monkeypatch.setattr(coordinator, "candidates", lambda: calls.append(1) or [])
    original = face_index._reconcile_asset

    def reconcile_one(*args, **kwargs):
        result = original(*args, **kwargs)
        if kwargs["asset_id"] == 1:
            with sqlite3.connect(catalog.db_path) as other:
                other.execute("UPDATE face_index_generations SET state='READY' WHERE generation_id='test-generation'")
        return result

    monkeypatch.setattr(face_index, "_reconcile_asset", reconcile_one)
    assert face_index.reconcile(catalog, coordinator=coordinator)["processed"] == 2
    assert len(calls) == 2


def test_published_candidate_is_used_for_next_asset(queued_catalog, monkeypatch):
    from p3_persons_page_fixtures import insert_face

    catalog, coordinator = queued_catalog
    face_id = insert_face(catalog, asset_id=2, sha256=f"{2:064x}", bbox=(0, 0, 100, 100), ordinal=0)
    blob = struct.pack("<512f", 1.0, *([0.0] * 511))
    with catalog.write() as conn:
        conn.execute("INSERT INTO persons(person_id,revision,created_at,updated_at) VALUES(1,1,1,1)")
        conn.execute("INSERT INTO face_embeddings VALUES(?,?,?,512,'cosine','L2',?,?,1,1)",
                     (face_id, contract.FACE_PROCESSOR_ID, contract.FACE_SPACE_ID, blob, sha256(blob).hexdigest()))
        conn.execute("INSERT INTO face_index_generations VALUES(?,?,?,?,?,'cosine','L2','PENDING',0,1,1)",
                     (coordinator.generation_id, contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID,
                      contract.FACE_SPEC_REVISION, 512))
    calls = []

    def candidates():
        state = catalog.read_one("SELECT state FROM face_index_generations WHERE generation_id=?",
                                 (coordinator.generation_id,))[0]
        calls.append(state)
        return [face_index.Candidate("representative", 1, 99, (1.0,) + (0.0,) * 511)] if state == "READY" else []

    monkeypatch.setattr(coordinator, "candidates", candidates)
    monkeypatch.setattr(coordinator, "process_all", lambda **_: 0)
    original = face_index._reconcile_asset

    def reconcile_one(*args, **kwargs):
        result = original(*args, **kwargs)
        if kwargs["asset_id"] == 1:
            with sqlite3.connect(catalog.db_path) as other:
                other.execute("UPDATE face_index_generations SET state='READY' WHERE generation_id=?",
                              (coordinator.generation_id,))
        return result

    monkeypatch.setattr(face_index, "_reconcile_asset", reconcile_one)
    result = face_index.reconcile(catalog, coordinator=coordinator)
    assert calls == ["PENDING", "READY"]
    assert result["merged"] == 1 and result["new_groups"] == 0
    assert catalog.read_one("SELECT person_id FROM face_person_links WHERE face_id=? AND decision='CONFIRMED'",
                            (face_id,))[0] == 1


def test_cached_batch_matches_fresh_candidate_reads_on_same_input(queued_catalog, monkeypatch, tmp_path):
    from p3_persons_page_fixtures import insert_face

    catalog, coordinator = queued_catalog
    face_id = insert_face(catalog, asset_id=2, sha256=f"{2:064x}", bbox=(0, 0, 100, 100), ordinal=0)
    blob = struct.pack("<512f", 1.0, *([0.0] * 511))
    with catalog.write() as conn:
        conn.execute("INSERT INTO persons(person_id,revision,created_at,updated_at) VALUES(1,1,1,1)")
        conn.execute("INSERT INTO face_embeddings VALUES(?,?,?,512,'cosine','L2',?,?,1,1)",
                     (face_id, contract.FACE_PROCESSOR_ID, contract.FACE_SPACE_ID, blob, sha256(blob).hexdigest()))
        conn.execute("INSERT INTO face_index_generations VALUES(?,?,?,?,?,'cosine','L2','READY',0,1,1)",
                     (coordinator.generation_id, contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID,
                      contract.FACE_SPEC_REVISION, 512))
    backup_path = tmp_path / "baseline.db"
    with sqlite3.connect(backup_path) as dest:
        catalog.connection.backup(dest)
    reference = Catalog.open(backup_path, data_root=tmp_path)
    ref_index = face_index.FaceIndexCoordinator(reference)
    reference_calls, optimized_calls = [], []
    candidate = face_index.Candidate("representative", 1, 99, (1.0,) + (0.0,) * 511)
    monkeypatch.setattr(coordinator, "candidates", lambda: optimized_calls.append(1) or [candidate])
    monkeypatch.setattr(coordinator, "process_all", lambda **_: 0)
    monkeypatch.setattr(ref_index, "candidates", lambda: reference_calls.append(1) or [candidate])
    try:
        expected = []
        for asset in (1, 2):
            expected.extend(face_index.reconcile_asset(reference, asset_id=asset, coordinator=ref_index))
        result = face_index.reconcile(catalog, coordinator=coordinator, include_decisions=False)
        assert result["decisions"] == []
        assert result["processed"] == 2 and result["merged"] == sum(d["action"] == "MERGE" for d in expected)
        assert [(r["face_id"], r["person_id"], r["decision"]) for r in catalog.read_all(
            "SELECT * FROM face_person_links ORDER BY face_id"
        )] == [(r["face_id"], r["person_id"], r["decision"]) for r in reference.read_all(
            "SELECT * FROM face_person_links ORDER BY face_id"
        )]
        assert len(reference_calls) == 2 and len(optimized_calls) == 1
    finally:
        reference.close()


def test_failed_assignment_rolls_back_and_retry_preserves_queue(queued_catalog, monkeypatch):
    from p3_persons_page_fixtures import insert_face

    catalog, coordinator = queued_catalog
    face_id = insert_face(catalog, asset_id=1, sha256=f"{1:064x}", bbox=(0, 0, 100, 100), ordinal=0)
    blob = struct.pack("<512f", 1.0, *([0.0] * 511))
    with catalog.write() as conn:
        conn.execute("INSERT INTO face_index_generations VALUES(?,?,?,?,?,'cosine','L2','READY',1,1,1)",
                     (coordinator.generation_id, contract.FACE_SPACE_ID, contract.FACE_PROCESSOR_ID,
                      contract.FACE_SPEC_REVISION, 512))
        conn.execute("INSERT INTO persons(person_id,revision,created_at,updated_at) VALUES(1,1,1,1)")
        conn.execute("INSERT INTO face_embeddings VALUES(?,?,?,512,'cosine','L2',?,?,1,1)",
                     (face_id, contract.FACE_PROCESSOR_ID, contract.FACE_SPACE_ID, blob, sha256(blob).hexdigest()))
    monkeypatch.setattr(coordinator, "candidates", lambda: [
        face_index.Candidate("representative", 1, 99, (1.0,) + (0.0,) * 511)
    ])
    monkeypatch.setattr(coordinator, "process_all", lambda **_: 0)
    confirm = face_index._confirm

    def fail_after_confirm(*args, **kwargs):
        confirm(*args, **kwargs)
        raise RuntimeError("injected after assignment")

    monkeypatch.setattr(face_index, "_confirm", fail_after_confirm)
    with pytest.raises(RuntimeError, match="injected after assignment"):
        face_index.reconcile(catalog, coordinator=coordinator, asset_ids=[1])
    assert catalog.read_one("SELECT COUNT(*) FROM face_person_links WHERE face_id=?", (face_id,))[0] == 0
    assert catalog.read_one("SELECT COUNT(*) FROM face_association_queue WHERE asset_id=1")[0] == 1

    monkeypatch.setattr(face_index, "_confirm", confirm)
    result = face_index.reconcile(catalog, coordinator=coordinator, asset_ids=[1])
    assert result["processed"] == 1 and result["merged"] == 1
    assert catalog.read_one("SELECT COUNT(*) FROM face_person_links WHERE face_id=? AND person_id=1 "
                            "AND decision='CONFIRMED'", (face_id,))[0] == 1
    assert catalog.read_one("SELECT COUNT(*) FROM face_association_queue WHERE asset_id=1")[0] == 0
