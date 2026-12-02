import random
import sqlite3
import struct
from types import SimpleNamespace

import pytest

from photo_search.catalog.errors import CatalogError
from photo_search.face import index as face_index
from photo_search.face.index import (
    Candidate,
    _canonical_person_map,
    blob_to_vector,
    blocked_face_links,
    candidate_vector,
    cosine,
    decide_for_face,
)
from photo_search.persons.identity import resolve_canonical_person_id, resolve_canonical_person_ids


def database():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE persons(person_id INTEGER PRIMARY KEY, name TEXT, name_key TEXT, "
               "avatar_face_id TEXT, merged_into INTEGER, revision INTEGER, created_at INTEGER, updated_at INTEGER)")
    return db


def test_batch_resolves_identically_with_one_query():
    db = database()
    db.executemany("INSERT INTO persons(person_id,merged_into) VALUES(?,?)", [(1, 2), (2, 3), (3, None), (4, None)])
    expected = {i: resolve_canonical_person_id(db, i) for i in (1, 2, 3, 4)}
    statements = []
    db.set_trace_callback(statements.append)
    assert resolve_canonical_person_ids(db, [4, 1, 2, 3, 1]) == expected
    assert len(statements) == 1
    statements.clear()
    assert _canonical_person_map(db, [1, 2, 3, 4]) == expected
    assert len(statements) == 1


@pytest.mark.parametrize("rows,requested", [([(1, 2), (2, 1)], 1), ([(1, 3)], 1), ([(1, None)], 9)])
def test_batch_preserves_single_resolver_refusals(rows, requested):
    db = database()
    db.executemany("INSERT INTO persons(person_id,merged_into) VALUES(?,?)", rows)
    with pytest.raises(CatalogError) as before:
        resolve_canonical_person_id(db, requested)
    with pytest.raises(CatalogError) as after:
        resolve_canonical_person_ids(db, [requested])
    assert (after.value.code, after.value.details) == (before.value.code, before.value.details)
    with pytest.raises(CatalogError) as transaction_error:
        _canonical_person_map(db, [requested])
    assert (transaction_error.value.code, transaction_error.value.details) == (
        before.value.code, before.value.details
    )


def test_compact_candidate_vectors_preserve_scalar_similarity_and_refusal():
    blob = struct.pack("<512f", *(i / 512 for i in range(512)))
    old = blob_to_vector(blob, dimension=512)
    compact = candidate_vector(blob, dimension=512)
    assert [float(value) for value in compact] == list(old)
    assert cosine(compact, old) == cosine(old, old)
    assert compact.readonly
    with pytest.raises(TypeError):
        compact[0] = 1.0
    with pytest.raises(CatalogError) as old_error:
        blob_to_vector(blob[:-1], dimension=512)
    with pytest.raises(CatalogError) as new_error:
        candidate_vector(blob[:-1], dimension=512)
    assert (new_error.value.code, new_error.value.details) == (old_error.value.code, old_error.value.details)


def test_candidate_vector_owns_mutable_input_and_handles_big_endian(monkeypatch):
    blob = bytearray(struct.pack("<3f", -1.5, 0.25, 4.0))
    compact = candidate_vector(blob, dimension=3)
    blob[:] = bytes(len(blob))
    assert list(compact) == [-1.5, 0.25, 4.0]
    with monkeypatch.context() as other_platform:
        other_platform.setattr(face_index.sys, "byteorder", "big")
        assert candidate_vector(struct.pack("<3f", -1.5, 0.25, 4.0), dimension=3) == (-1.5, 0.25, 4.0)


@pytest.mark.parametrize("quality,occupied", [("OK", set()), ("LOW", set()), ("OK", {1})])
def test_compact_candidates_match_decisions_at_tie_and_thresholds(quality, occupied):
    query = (1.0,) + (0.0,) * 511
    for first, second in [(0.4999, 0.0), (0.5, 0.0), (0.8, 0.7999), (0.8, 0.0)]:
        blobs = [struct.pack("<512f", value, *([0.0] * 511)) for value in (first, second)]
        old = [Candidate(str(i), i, i, blob_to_vector(blob, dimension=512)) for i, blob in enumerate(blobs, 1)]
        new = [Candidate(str(i), i, i, candidate_vector(blob, dimension=512)) for i, blob in enumerate(blobs, 1)]
        kwargs = {"quality_state": quality, "vector": query, "person_in_asset": occupied}
        assert decide_for_face(candidates=old, **kwargs) == decide_for_face(candidates=new, **kwargs)


def test_compact_candidates_match_full_dimension_scoring_and_selection():
    rng = random.Random(84712)
    for _ in range(12):
        query = tuple(rng.uniform(-0.05, 0.05) for _ in range(512))
        blobs = [struct.pack("<512f", *(rng.uniform(-0.05, 0.05) for _ in range(512)))
                 for _ in range(8)]
        old = [Candidate(str(i), i // 2, i, blob_to_vector(blob, dimension=512))
               for i, blob in enumerate(blobs, 1)]
        compact = [Candidate(str(i), i // 2, i, candidate_vector(blob, dimension=512))
                   for i, blob in enumerate(blobs, 1)]
        assert [cosine(query, item.vector) for item in old] == [
            cosine(query, item.vector) for item in compact
        ]
        for quality in ("OK", "LOW"):
            kwargs = {"quality_state": quality, "vector": query, "person_in_asset": {1}}
            assert decide_for_face(candidates=old, **kwargs) == decide_for_face(candidates=compact, **kwargs)
        assert [item.face_id for item in face_index.diverse_representatives(old)] == [
            item.face_id for item in face_index.diverse_representatives(compact)
        ]


def test_face_scoped_control_reads_match_filtered_global_results_across_chunks():
    db = database()
    db.executescript("CREATE TABLE face_assignment_controls(face_id TEXT PRIMARY KEY,mode TEXT);"
                     "CREATE TABLE face_exclusions(face_id TEXT,person_id INTEGER,active INTEGER,"
                     "PRIMARY KEY(face_id,person_id));")
    db.executemany("INSERT INTO face_assignment_controls VALUES(?,?)",
                   [(f"f{i}", "MANUAL_UNASSIGNED" if i % 2 else "AUTO_ALLOWED") for i in range(500)])
    db.executemany("INSERT INTO face_exclusions VALUES(?,?,?)",
                   [(f"f{i}", i, i % 2) for i in range(500)])
    selected = {f"f{i}" for i in range(450)}
    locked, excluded = blocked_face_links(db)
    filtered = blocked_face_links(db, face_ids=list(selected))
    assert filtered == (locked & selected, {item for item in excluded if item[0] in selected})
    assert blocked_face_links(db, face_ids=[]) == (set(), set())


def test_optional_batch_details_keep_identical_counters(monkeypatch):
    actions = ["NEW_GROUP", "MERGE", "SUGGESTED", "LOW_QUALITY_UNASSIGNED",
               "HUMAN_CONTROLLED", "LATE_CONTROL_CONFLICT", "PROVISIONAL_HOLD"]
    rows = [{"asset_id": i} for i in range(len(actions))]
    monkeypatch.setattr(face_index, "queued_assets", lambda *args, **kwargs: rows)
    monkeypatch.setattr(face_index, "_index_complete", lambda *args, **kwargs: True)
    monkeypatch.setattr(face_index, "_reconcile_asset", lambda *args, asset_id, **kwargs: [
        {"face_id": str(asset_id), "action": actions[asset_id]}
    ])
    coordinator = SimpleNamespace(active_generation=lambda: True, process_all=lambda **_: None)
    catalog = SimpleNamespace(now_ms=lambda: 1)
    detailed = face_index.reconcile(catalog, coordinator=coordinator)
    compact = face_index.reconcile(catalog, coordinator=coordinator, include_decisions=False)
    assert len(detailed["decisions"]) == len(actions)
    assert compact["decisions"] == []
    assert {k: v for k, v in detailed.items() if k != "decisions"} == {
        k: v for k, v in compact.items() if k != "decisions"
    }
    assert [compact[key] for key in ("new_groups", "merged", "suggested", "unassigned",
                                     "human_controlled", "late_control_conflicts")] == [1] * 6
