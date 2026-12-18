"""Isolated ASGI rename diagnostics; output path must be a new directory under .tmp."""

import hashlib
import json
import statistics
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
from conftest import ApiEnv

from photo_search.api import person_writes
from photo_search.catalog.db import Catalog
from photo_search.face.contract import (
    FACE_DIMENSION,
    FACE_PROCESSOR_ID,
    FACE_SPACE_ID,
    FACE_SPEC_REVISION,
)
from photo_search.face.processor import event_id_for, generation_id_for
from photo_search.indexing.store import IndexCoordinator
from photo_search.persons import bundle, operations

backlog = int(sys.argv[2]) if len(sys.argv) > 2 else 0
backlog_state = sys.argv[3] if len(sys.argv) > 3 else "CONFIRMED"
if backlog_state not in ("PENDING", "CONFIRMED"):
    raise SystemExit("backlog state must be PENDING or CONFIRMED")
root = Path(sys.argv[1]).resolve()
if not root.is_relative_to(Path(".tmp").resolve()) or root.exists():
    raise SystemExit("Choose a new directory under project .tmp")
root.mkdir(parents=True)
local = threading.local()
now = time.perf_counter_ns


def wrap(module, name, key):
    original = getattr(module, name)

    def instrument(*args, **kwargs):
        state = getattr(local, "state", None)
        if state is None:
            return original(*args, **kwargs)
        start = now()
        try:
            return original(*args, **kwargs)
        finally:
            state[key] = state.get(key, 0) + now() - start

    setattr(module, name, instrument)
    return original


original_read = wrap(bundle, "read_bundle", "snapshot_ns")
wrap(bundle, "bundle_json", "serialization_ns")
wrap(operations, "_queue_assets", "search_queue_ns")
wrap(operations, "_repair_candidates", "face_queue_ns")
wrap(IndexCoordinator, "schedule_projection_refresh", "image_projection_ns")
original_apply = operations._apply_rename
new_repair = operations._repair_candidates
new_projection = IndexCoordinator.schedule_projection_refresh


def baseline_projection(self, connection, *, asset_ids, projection_revision, now_ms):
    from photo_search.retention import asset_retention_barrier

    started = now()
    created = 0
    try:
        for asset_id in sorted(set(int(value) for value in asset_ids)):
            if asset_retention_barrier(connection, asset_id=asset_id) is not None:
                continue
            rows = connection.execute(
                "SELECT a.*, g.generation_id, g.dimension AS generation_dimension, "
                "g.space_id AS generation_space_id, g.processor_id AS generation_processor_id, "
                "g.state AS generation_state, g.is_active AS generation_is_active, "
                "g.created_at AS generation_created_at, g.updated_at AS generation_updated_at "
                "FROM index_entries e JOIN artifacts a ON a.artifact_id = e.artifact_id "
                "JOIN index_generations g ON g.generation_id = e.generation_id "
                "WHERE e.asset_id = ? AND e.state = 'CONFIRMED'",
                (asset_id,),
            ).fetchall()
            for row in rows:
                generation = {
                    "generation_id": row["generation_id"],
                    "space_id": row["generation_space_id"],
                    "processor_id": row["generation_processor_id"],
                    "dimension": row["generation_dimension"],
                    "state": row["generation_state"],
                    "is_active": row["generation_is_active"],
                    "created_at": row["generation_created_at"],
                    "updated_at": row["generation_updated_at"],
                }
                created += int(
                    self._schedule_existing(
                        connection,
                        artifact=row,
                        generation=generation,
                        asset_id=asset_id,
                        now_ms=now_ms,
                        projection_revision=int(projection_revision),
                    )
                )
        return created
    finally:
        local.state["image_projection_ns"] = now() - started


original_submit = person_writes.PersonWriteWorker.submit


def measured_submit(worker, operation, **parameters):
    state = timings.get(parameters.get("request_id"))
    if state is not None:
        state["submitted_ns"] = now()
    return original_submit(worker, operation, **parameters)


person_writes.PersonWriteWorker.submit = measured_submit


def baseline_repair(connection, face_ids, *, now_ms):
    state = local.state
    started = now()
    try:
        for face_id in sorted({str(value) for value in face_ids}):
            face = connection.execute(
                "SELECT artifact_id, spec_revision FROM faces WHERE face_id = ?", (face_id,)
            ).fetchone()
            if face is None:
                continue
            generation = generation_id_for(
                FACE_SPACE_ID, FACE_PROCESSOR_ID, spec_revision=str(face["spec_revision"])
            )
            entry = connection.execute(
                "SELECT 1 FROM face_index_entries WHERE generation_id = ? AND face_id = ?",
                (generation, face_id),
            ).fetchone()
            if entry is not None:
                operations.queue_candidate(
                    connection,
                    face_id=face_id,
                    generation_id=generation,
                    artifact_id=str(face["artifact_id"]),
                    now_ms=now_ms,
                )
    finally:
        state["face_queue_ns"] = now() - started


def baseline_apply(connection, *, person_id, display_name, name_key, now_ms):
    before = {int(person_id): bundle.read_bundle(connection, int(person_id))}
    connection.execute(
        "UPDATE persons SET name = ?, name_key = ?, revision = revision + 1, updated_at = ? WHERE person_id = ?",
        (str(display_name), str(name_key), int(now_ms), int(person_id)),
    )
    return before, {int(person_id): bundle.read_bundle(connection, int(person_id))}


original_write = Catalog.write


@contextmanager
def measured_write(catalog):
    state = getattr(local, "state", None)
    if state is None:
        with original_write(catalog) as connection:
            yield connection
        return
    start = now()
    with original_write(catalog) as connection:
        acquired = now()
        state["write_entry_ns"] = acquired - start
        state["sqlite_begin_wait_ns"] = acquired - state.get("begin_ns", acquired)
        yield connection
        state["work_end_ns"] = now()
    end = now()
    state["transaction_ns"] = end - acquired
    state["commit_ns"] = end - state.get("commit_start_ns", end)


Catalog.write = measured_write
original_dispatch = person_writes._dispatch


def measured_dispatch(service, operation, parameters):
    if operation != "rename" or not parameters.get("request_id", "").startswith("bench-"):
        return original_dispatch(service, operation, parameters)
    state = timings[parameters["request_id"]]
    local.state = state
    state["worker_start_ns"] = now()
    connection = service.catalog.connection

    def trace(sql):
        state["sql_count"] = state.get("sql_count", 0) + 1
        if sql == "BEGIN IMMEDIATE":
            state["begin_ns"] = now()
        elif sql == "COMMIT":
            state["commit_start_ns"] = now()

    connection.set_trace_callback(trace)
    try:
        return original_dispatch(service, operation, parameters)
    finally:
        state["worker_done_ns"] = now()
        connection.set_trace_callback(None)
        local.state = None


person_writes._dispatch = measured_dispatch


def seed(env, mode):
    db = env.service.catalog
    with db.write() as c:
        c.executemany(
            "INSERT INTO assets(sha256,byte_size,width,height,format,created_at,state) VALUES (?,1,1,1,'PNG',1,'ACTIVE')",
            [(f"{i:064x}",) for i in range(1, 10001)],
        )
        people = []
        start = 1
        for count in (10, 100, 1000, 5000):
            p = c.execute(
                "INSERT INTO persons(name,name_key,revision,created_at,updated_at) VALUES (?,?,1,1,1)",
                (f"Person {count}", f"person {count}"),
            ).lastrowid
            people.append((count, p, start))
            faces = [
                (f"{i:064x}", i, str(FACE_SPEC_REVISION), f"{i:064x}")
                for i in range(start, start + count)
            ]
            c.executemany(
                "INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,location_id,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,quality_reason,artifact_id,face_revision,created_at,updated_at) VALUES (?,?,?,'det',0,?,NULL,'[]','[]',0.9,120,200,'OK',NULL,'artifact',1,1,1)",
                faces,
            )
            c.executemany(
                "INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,reason,revision,last_operation_id,created_at,updated_at) VALUES (?,?,'AUTO','CONFIRMED',0.9,NULL,1,NULL,1,1)",
                [(r[0], p) for r in faces],
            )
            start += count
        generation = generation_id_for(FACE_SPACE_ID, FACE_PROCESSOR_ID)
        c.execute(
            "INSERT INTO face_index_generations(generation_id,space_id,processor_id,spec_revision,dimension,metric,normalization,state,is_active,created_at,updated_at) VALUES (?,?,?,?,?,'cosine','L2','READY',1,1,1)",
            (generation, FACE_SPACE_ID, FACE_PROCESSOR_ID, FACE_SPEC_REVISION, FACE_DIMENSION),
        )
        c.execute(
            "INSERT INTO index_generations(generation_id,space_id,processor_id,dimension,state,is_active,created_at,updated_at) VALUES('img-gen','img-space','img@1',2,'READY',1,1,1)"
        )
        ids = [
            i
            for count, p, start in people
            for i in range(start, start + count)
            if mode == "all" or (mode == "partial" and i % 2 == 0)
        ]
        c.executemany(
            "INSERT INTO face_index_entries(generation_id,face_id,artifact_id,confirmation_revision,confirmed_at,state) VALUES(?,?,'artifact',1,1,'CONFIRMED')",
            [(generation, f"{i:064x}") for i in ids],
        )
        c.executemany(
            "INSERT INTO jobs(subject_type,subject_id,input_revision,task_type,processor_id,state,run_after,created_at,updated_at) VALUES('asset',?,'r1','embedding','img@1','SUCCEEDED',1,1,1)",
            [(str(i),) for i in ids],
        )
        jobs = {
            int(row["subject_id"]): int(row["job_id"])
            for row in c.execute("SELECT job_id,subject_id FROM jobs WHERE processor_id='img@1'")
        }
        c.executemany(
            "INSERT INTO artifacts(artifact_id,processor_id,input_revision,artifact_type,artifact_revision,media_type,checksum_sha256,byte_size,storage_uri,space_id,dimension,job_id,lifecycle_state,created_at,updated_at) VALUES(?,'img@1',?,'embedding','a1','application/octet-stream',?,8,?,'img-space',2,?,'PUBLISHED',1,1)",
            [(f"art-{i}", f"rev-{i}", "a" * 64, f"artifacts/{i}", jobs[i]) for i in ids],
        )
        c.executemany(
            "INSERT INTO index_entries(space_id,asset_id,generation_id,artifact_id,confirmation_revision,confirmed_at,state) VALUES('img-space',?,'img-gen',?,1,1,'CONFIRMED')",
            [(i, f"art-{i}") for i in ids],
        )
    return people, generation, set(ids)


def reset(env):
    with env.service.catalog.write() as c:
        c.execute("DELETE FROM face_index_outbox WHERE event_id NOT LIKE 'bench-backlog-%'")
        c.execute("DELETE FROM index_outbox")
        c.execute("DELETE FROM search_projection_queue")
        c.execute(
            "UPDATE face_index_entries SET state='CONFIRMED',confirmed_at=1,confirmation_revision=1"
        )
        c.execute(
            "UPDATE index_entries SET state='CONFIRMED',confirmed_at=1,confirmation_revision=1"
        )


def verify(env, first, count, ids, generation, revision):
    c = env.service.catalog.connection
    expected = {i for i in range(first, first + count) if i in ids}
    assert {r[0] for r in c.execute("SELECT asset_id FROM search_projection_queue")} == set(
        range(first, first + count)
    )
    rows = list(
        c.execute("SELECT * FROM face_index_outbox WHERE event_id NOT LIKE 'bench-backlog-%'")
    )
    assert {int(r["face_id"], 16) for r in rows} == expected
    for row in rows:
        assert row["event_id"] == event_id_for(
            face_id=row["face_id"], generation_id=generation, revision=1
        )
        assert row["payload_checksum"] == hashlib.sha256(row["payload_json"].encode()).hexdigest()
        assert row["projection_revision"] == 1 and row["state"] == "PENDING"
    events = list(c.execute("SELECT * FROM index_outbox"))
    assert {int(row["asset_id"]) for row in events} == expected
    for row in events:
        assert row["projection_revision"] == revision and row["state"] == "PENDING"
        assert row["payload_checksum"] == hashlib.sha256(row["payload_json"].encode()).hexdigest()
    assert c.execute(
        "SELECT COUNT(*) FROM face_index_entries WHERE state='PENDING_REPAIR'"
    ).fetchone()[0] == len(expected)
    assert c.execute("SELECT COUNT(*) FROM index_entries WHERE state='PENDING_REPAIR'").fetchone()[
        0
    ] == len(expected)
    rev = c.execute("SELECT revision,cause FROM catalog_filter_revision").fetchone()
    assert rev["revision"] == revision and rev["cause"] == "PERSON_CHANGED"


results = []
for mode in ("all",) if backlog else ("none", "partial", "all"):
    env = ApiEnv.build(root / mode)
    people, generation, ids = seed(env, mode)
    if backlog:
        with env.service.catalog.write() as c:
            c.executemany(
                "INSERT INTO face_index_outbox(event_id,event_type,face_id,space_id,generation_id,projection_revision,payload_json,payload_checksum,state,attempts,created_at,updated_at) VALUES(?,'UPSERT_FACE',?,? ,?,1,'{}',?,?,0,1,1)",
                [
                    (
                        f"bench-backlog-{i}",
                        f"{100000 + i:064x}",
                        FACE_SPACE_ID,
                        generation,
                        hashlib.sha256(b"{}").hexdigest(),
                        backlog_state,
                    )
                    for i in range(backlog)
                ],
            )
    timings = {}

    async def run(client):
        csrf = await env.authenticate(client)
        headers = env.post_headers(csrf)
        # Warm worker without mutating an affected person.
        warm = await client.put(
            f"/api/v1/persons/{people[0][1]}/label",
            json={"request_id": "warm", "name": "Person 10", "expected_revision": 1},
            headers=headers,
        )
        assert warm.status_code == 200, warm.text
        for count, p, first in people:
            if backlog and count not in (1000, 5000):
                continue
            revision = int(
                env.service.catalog.read_one(
                    "SELECT revision FROM persons WHERE person_id = ?", (p,)
                )[0]
            )
            for sample in range(6):
                reset(env)
                kind = ("old", "new")[sample % 2]
                operations._apply_rename = baseline_apply if kind == "old" else original_apply
                operations._repair_candidates = baseline_repair if kind == "old" else new_repair
                IndexCoordinator.schedule_projection_refresh = (
                    baseline_projection if kind == "old" else new_projection
                )
                req = f"bench-{mode}-{count}-{sample}"
                timings[req] = {}
                queue_before = len(env.context._person_write_worker._pending)
                t = now()
                response = await client.put(
                    f"/api/v1/persons/{p}/label",
                    json={
                        "request_id": req,
                        "name": f"Name {mode} {count} {sample}",
                        "expected_revision": revision,
                    },
                    headers=headers,
                )
                end = now()
                assert response.status_code == 200, response.text
                data = response.json()
                revision += 1
                state = timings[req]
                state.update(
                    mode=mode,
                    faces=count,
                    kind=kind,
                    api_ns=end - t,
                    worker_queue_ns=state["worker_start_ns"] - state["submitted_ns"],
                    queue_before=queue_before,
                    assets=10000,
                    published=sum(i in ids for i in range(first, first + count)),
                    confirmed_vectors=sum(i in ids for i in range(first, first + count)),
                    prior_face_events=backlog,
                    prior_face_event_state=backlog_state,
                )
                verify(env, first, count, ids, generation, data["catalog_filter_revision"])
                results.append(state)
            print(mode, count, "ok", flush=True)

    try:
        env.scenario(run)
    finally:
        env.close()
operations._apply_rename = original_apply
operations._repair_candidates = new_repair
IndexCoordinator.schedule_projection_refresh = new_projection
(root / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
for mode in ("all",) if backlog else ("none", "partial", "all"):
    for count in (1000, 5000) if backlog else (10, 100, 1000, 5000):
        selected = [x for x in results if x["mode"] == mode and x["faces"] == count]

        def med(kind, key):
            values = [x.get(key, 0) / 1e6 for x in selected if x["kind"] == kind]
            return round(statistics.median(values), 2)

        print(
            mode,
            count,
            "api old/new",
            med("old", "api_ns"),
            med("new", "api_ns"),
            "new(ms): queue",
            med("new", "worker_queue_ns"),
            "lock",
            med("new", "sqlite_begin_wait_ns"),
            "txn",
            med("new", "transaction_ns"),
            "snapshot",
            med("new", "snapshot_ns"),
            "serialization",
            med("new", "serialization_ns"),
            "image",
            med("new", "image_projection_ns"),
            "face",
            med("new", "face_queue_ns"),
            "sql",
            int(statistics.median(x["sql_count"] for x in selected if x["kind"] == "new")),
            flush=True,
        )
