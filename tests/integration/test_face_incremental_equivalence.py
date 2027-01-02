"""Synthetic source-detail batch versus per-asset fresh representative reads."""

import sqlite3
from dataclasses import replace

import pytest
from p3_persons_page_fixtures import add_link, add_person, seed_library, set_control

from integration.test_p4_person_detail_b import publish, record, settle
from photo_search.catalog.db import Catalog
from photo_search.face import contract
from photo_search.face.index import FaceIndexCoordinator, _suggest, reconcile

REV = contract.FACE_DETAIL_SPEC_REVISION


def _clone(db, path):
    with sqlite3.connect(path) as dest:
        db.connection.backup(dest)
    return Catalog.open(path, data_root=db.data_root)


def _run(db, index, assets, *, individually):
    results = []
    for batch in ([asset] for asset in assets) if individually else [assets]:
        result = reconcile(db, coordinator=index, spec_revision=REV, asset_ids=batch)
        assert result["processed"] == len(batch)
        assert result["deferred"] == 0
        results.extend(result["decisions"])
    index.process_all(now_ms=8)
    return results


def _state(db):
    return [
        tuple(row)
        for row in db.read_all(
            "SELECT face_id, person_id, assignment_kind, decision, confidence, reason, revision "
            "FROM face_person_links ORDER BY face_id, person_id, decision"
        )
    ]


def _candidates(index):
    return sorted(
        index.candidates(), key=lambda candidate: (candidate.person_id, candidate.face_id)
    )


def test_detail_batch_matches_fresh_reads_and_replay(api_env, tmp_path):
    db = api_env.service.catalog
    rows = seed_library(api_env, {f"eq{i:03}.jpg": [] for i in range(52)})
    assets = [row["asset_id"] for row in rows.values()]
    # More than the 32-face representative pool, plus a separate person.
    for i, asset in enumerate(assets[:38]):
        publish(db, asset, [record(seed=0 if i < 35 else 10)], source=True, automatic=True)
        assert settle(db, asset)["processed"] == 1
    assert (
        db.read_one(
            "SELECT MAX(n) FROM (SELECT COUNT(*) AS n FROM face_person_links WHERE decision='CONFIRMED' GROUP BY person_id)"
        )[0]
        > 32
    )
    assert (
        db.read_one(
            "SELECT COUNT(DISTINCT person_id) FROM face_person_links WHERE decision='CONFIRMED'"
        )[0]
        >= 2
    )
    low = replace(record(seed=-10), quality_state="LOW", quality_reason=contract.QUALITY_SMALL)
    new = assets[38:]
    manual_face = None
    for i, asset in enumerate(new):
        records = [low] if i == 3 else [record(seed=10 if i % 4 == 0 else 0)]
        if i == 5:
            records = [record(0, seed=0), record(1, seed=0)]  # same photo
        faces = publish(db, asset, records, source=True, automatic=True)
        if i == 8:
            manual_face = faces[0]
    person = add_person(db, name="manual")
    add_link(db, manual_face, person, assignment_kind="MANUAL")
    set_control(db, manual_face, "MANUAL_ASSIGNED")
    index = FaceIndexCoordinator(db, spec_revision=REV)
    index.process_all(now_ms=5)
    reference = _clone(db, tmp_path / "reference.db")
    try:
        ref_index = FaceIndexCoordinator(reference, spec_revision=REV)
        expected = _run(reference, ref_index, new, individually=True)
        actual = _run(db, index, new, individually=False)
        assert actual == expected
        assert {"MERGE", "SUGGESTED", "LOW_QUALITY_UNASSIGNED", "HUMAN_CONTROLLED"} <= {
            item["action"] for item in actual
        }
        assert _state(db) == _state(reference)
        assert _candidates(index) == _candidates(ref_index)
        assert any(row[0] == manual_face and row[2] == "MANUAL" for row in _state(db))
        # Requeue the identical assets; both modes must preserve their decisions and state.
        for catalog in (db, reference):
            with catalog.write() as conn:
                conn.executemany(
                    "INSERT INTO face_detail_association_queue VALUES(?,?,1,?)",
                    [(asset, REV, i) for i, asset in enumerate(new)],
                )
        expected = _run(reference, ref_index, new, individually=True)
        actual = _run(db, index, new, individually=False)
        assert actual == expected
        assert _state(db) == _state(reference)
        assert _candidates(index) == _candidates(ref_index)
    finally:
        reference.close()


@pytest.mark.parametrize("batch", [12, 128])
def test_detail_batch_reads_full_representatives_once_for_continuous_additions(
    api_env, monkeypatch, batch
):
    db = api_env.service.catalog
    rows = seed_library(api_env, {f"work{i:03}.jpg": [] for i in range(36 + batch)})
    assets = [row["asset_id"] for row in rows.values()]
    for asset in assets[:36]:
        publish(db, asset, [record()], source=True, automatic=True)
        assert settle(db, asset)["processed"] == 1
    for asset in assets[36:]:
        publish(db, asset, [record()], source=True, automatic=True)
    index = FaceIndexCoordinator(db, spec_revision=REV)
    index.process_all(now_ms=5)
    calls = []
    original = FaceIndexCoordinator.candidates

    def counted(self):
        calls.append(1)
        return original(self)

    monkeypatch.setattr(FaceIndexCoordinator, "candidates", counted)
    decisions = _run(db, index, assets[36:], individually=False)
    assert len(decisions) == batch
    assert {d["action"] for d in decisions} == {"MERGE"}
    assert len({d["person_id"] for d in decisions}) == 1
    assert len(calls) == 1


def _new_batch(api_env, seeds):
    db = api_env.service.catalog
    rows = seed_library(api_env, {f"new{i}.jpg": [] for i in range(len(seeds))})
    assets = sorted(row["asset_id"] for row in rows.values())
    faces = [
        publish(db, asset, [record(seed=seed)], source=True, automatic=True)[0]
        for asset, seed in zip(assets, seeds, strict=True)
    ]
    index = FaceIndexCoordinator(db, spec_revision=REV)
    index.process_all(now_ms=2)
    with db.write() as conn:
        conn.execute("UPDATE face_detail_association_queue SET queued_at=asset_id")
    return db, index, assets, faces


def test_new_group_and_changed_representative_are_visible_to_next_photo(api_env, monkeypatch):
    # Only the middle face can connect the two outer faces at the frozen threshold.
    db, index, assets, _ = _new_batch(api_env, [-1.2, 0, 1.2])
    reads = []
    original = index._read_candidates

    def observe(people=()):
        reads.append(tuple(people))
        return original(people)

    monkeypatch.setattr(index, "_read_candidates", observe)
    decisions = _run(db, index, assets, individually=False)
    person = decisions[0]["person_id"]
    assert [d["action"] for d in decisions] == ["NEW_GROUP", "MERGE", "MERGE"]
    assert {d["person_id"] for d in decisions} == {person}
    assert reads == [(), (person,), (person,)]


@pytest.mark.parametrize("mode", ["local", "external", "redirect", "paused", "extra_event"])
def test_publication_never_carries_uncertain_snapshot(api_env, monkeypatch, mode):
    db, index, assets, faces = _new_batch(api_env, [0, 0])
    reads = []
    original = index.candidates
    monkeypatch.setattr(index, "candidates", lambda: reads.append(1) or original())

    def intervene(count, total):
        if count != 1 or mode in ("paused", "extra_event"):
            return
        context = sqlite3.connect(db.db_path) if mode == "external" else db.write()
        with context as conn:
            if mode == "redirect":
                target = conn.execute("SELECT person_id FROM persons").fetchone()[0]
                conn.execute(
                    "INSERT INTO persons(merged_into,created_at,updated_at) VALUES(?,1,1)",
                    (target,),
                )
            else:
                conn.execute(
                    "INSERT INTO face_assignment_controls VALUES(?,'MANUAL_UNASSIGNED',1,'op',1)",
                    (faces[0],),
                )
        if mode == "external":
            context.close()

    if mode == "extra_event":
        # Earlier work from a previous run is published instead of this photo.
        from photo_search.face.index import queue_candidate

        with db.write() as conn:
            artifact = conn.execute(
                "SELECT artifact_id FROM faces WHERE face_id=?", (faces[1],)
            ).fetchone()[0]
            queue_candidate(
                conn,
                face_id=faces[1],
                artifact_id=artifact,
                generation_id=index.generation_id,
                now_ms=0,
            )
    result = reconcile(
        db,
        coordinator=index,
        spec_revision=REV,
        asset_ids=assets,
        on_visited=intervene,
        publication_limit={"paused": 0, "extra_event": 1}.get(mode, 100),
    )
    assert len(reads) == 2
    assert result["new_groups"] == (1 if mode == "redirect" else 2)
    assert result["merged"] == int(mode == "redirect")
    if mode == "paused":
        assert index.process_all(now_ms=6) == 2
    elif mode == "extra_event":
        assert index.process_all(now_ms=6) == 1
    else:
        assert index.process_all(now_ms=6) == 0


def test_only_exact_suggestion_is_a_noop(api_env):
    db, index, assets, faces = _new_batch(api_env, [0, 0])
    person = _run(db, index, assets[:1], individually=True)[0]["person_id"]
    with db.write() as conn:

        def suggest(score, reason, timestamp):
            return _suggest(
                conn,
                face_id=faces[1],
                person_id=person,
                similarity=score,
                reason=reason,
                now_ms=timestamp,
                skip_identical=True,
            )

        assert suggest(0.4, "BORDERLINE", 10) == 1
        before = conn.total_changes
        assert suggest(0.4, "BORDERLINE", 11) == 0
        assert conn.total_changes == before
        assert suggest(0.4000000000001, "BORDERLINE", 12) == 1
        assert suggest(0.4000000000001, "NEAR_TIE", 13) == 1
        assert tuple(
            conn.execute(
                "SELECT revision,updated_at FROM face_person_links WHERE face_id=?", (faces[1],)
            ).fetchone()
        ) == (3, 13)
