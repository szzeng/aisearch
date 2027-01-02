"""C1 end-to-end checks using only isolated SQLite and synthetic Lance vectors."""

from __future__ import annotations

from pathlib import Path

import pytest

from photo_search.backup import create_backup, restore_backup
from photo_search.catalog.db import Catalog
from photo_search.indexing.store import LanceVectorIndex
from photo_search.tags import coverage_status, create_personal, decide, library_identity, members
from photo_search.tags.runs import Rule, TagRunner
from photo_search.tags.scoring import LanceReader, Space

SPACE = Space("gen", "qwen3-vl-embedding-2b:fixture", "proc", 512)


def vector(x: float, y: float) -> list[float]:
    return [x, y] + [0.0] * 510


class FakeEncoder:
    calls: list[list[str]] = []

    def __init__(self, data_root: Path, space: Space) -> None:
        assert space == SPACE

    def encode(self, texts: list[str]) -> dict[str, list[float]]:
        assert len(texts) <= 32
        self.calls.append(list(texts))
        return {
            text: vector(1, 0) if not text.startswith("other") else vector(0, 1) for text in texts
        }


class CountingReader(LanceReader):
    calls: list[dict[int, int]] = []

    def read(self, expected: dict[int, int]) -> dict[int, list[float] | str]:
        self.calls.append(dict(expected))
        return super().read(expected)


def seed(root: Path, *, clock=None, space=SPACE) -> tuple[str, dict[int, dict]]:
    generation = dict(
        generation_id=space.generation_id,
        space_id=space.space_id,
        processor_id=space.processor_id,
        dimension=space.dimension,
    )
    records = {}
    with Catalog.open(data_root=root, clock=clock) as catalog:
        db = catalog.connection
        identity = library_identity(db)
        db.execute(
            "INSERT INTO source_roots(display_name,root_path,status) VALUES ('x','x','ONLINE')"
        )
        db.execute(
            "INSERT INTO index_generations VALUES ('gen',?,?,?,'READY',1,1,1)",
            (space.space_id, space.processor_id, space.dimension),
        )
        db.execute(
            "INSERT INTO search_profiles VALUES ('profile',?,?,'gen','p','p','1','f',NULL,?,'runtime',1)",
            (space.processor_id, space.space_id, '{"revision":"1","method":"x","parameters":{}}'),
        )
        db.execute("UPDATE active_search_profile SET profile_id='profile' WHERE state_id=1")
        for i, values in [(1, vector(1, 0)), (2, vector(0.6, 0.8)), (3, vector(0, 1))]:
            digest = f"{i:064x}"
            db.execute(
                "INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES (?,?,1,1)",
                (i, digest),
            )
            db.execute(
                "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES (1,?,?,?,1,1,'PRESENT')",
                (f"{i}.jpg", str(i), i),
            )
            cursor = db.execute(
                "INSERT INTO jobs(subject_type,subject_id,input_revision,task_type,processor_id,state,run_after,created_at,updated_at) VALUES ('asset',?,?,'embedding',?,'SUCCEEDED',1,1,1)",
                (str(i), digest, space.processor_id),
            )
            db.execute(
                "INSERT INTO artifacts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    f"a{i}",
                    space.processor_id,
                    digest,
                    "embedding",
                    "embedding.v1",
                    "application/x-test",
                    "a" * 64,
                    1,
                    f"a{i}",
                    space.space_id,
                    space.dimension,
                    cursor.lastrowid,
                    "PUBLISHED",
                    1,
                    1,
                ),
            )
            db.execute(
                "INSERT INTO index_entries VALUES (?,?, 'gen',?,1,1,'CONFIRMED')",
                (space.space_id, i, f"a{i}"),
            )
            records[i] = dict(
                record_id=f"gen:{i}",
                asset_id=i,
                generation_id="gen",
                space_id=space.space_id,
                artifact_revision="embedding.v1",
                projection_revision=1,
                vector=values + [0.0] * (space.dimension - len(values)),
                source_ids=[1],
                visible=True,
            )
        db.commit()
    LanceVectorIndex(root / "vectors").upsert_batch(
        generation=generation, records=list(records.values())
    )
    return identity, records


def runner(catalog: Catalog, identity: str) -> TagRunner:
    return TagRunner(
        catalog, identity, reader_factory=CountingReader, encoder_factory=FakeEncoder, batch_size=2
    )


def finish(job: TagRunner, run_id: str) -> dict:
    for _ in range(100):
        status = job.step(run_id)
        if status["state"] in ("PUBLISHED", "BLOCKED", "PAUSED", "CANCELLED"):
            return status
    pytest.fail("run did not reach a terminal or blocked state in 100 steps")


def tag_id(catalog: Catalog, key: str) -> int:
    return catalog.read_one("SELECT tag_id FROM tags WHERE system_key=?", (key,))[0]


@pytest.fixture(autouse=True)
def reset_observations():
    FakeEncoder.calls.clear()
    CountingReader.calls.clear()


def test_grouped_scoring_cache_threshold_changes_and_personal(tmp_path: Path):
    root = tmp_path / "data"
    identity, _ = seed(root)
    rules = [
        Rule("T099", tuple(f"prompt-{i}" for i in range(35)), 0.8, method="max"),
        Rule("T053", ("other-cat",), 0.7),
    ]
    with Catalog.open(data_root=root) as catalog:
        personal = create_personal(catalog, identity, "乐器", request_id="personal")
        decide(
            catalog,
            identity,
            request_id="manual",
            tag_id=personal,
            asset_ids=[3],
            action="INCLUDE",
            expected_version=0,
        )
        job = runner(catalog, identity)
        run_id = job.start(SPACE, rules)
        assert finish(job, run_id)["state"] == "PUBLISHED"
        a, b = tag_id(catalog, "T099"), tag_id(catalog, "T053")
        assert members(catalog.connection, identity, a) == [1]
        assert members(catalog.connection, identity, b) == [2, 3]
        assert members(catalog.connection, identity, personal) == [3]
        assert len(CountingReader.calls) == 2
        assert sum(map(len, FakeEncoder.calls)) == 36
        assert all(len(batch) <= 32 for batch in FakeEncoder.calls)
        assert job.start(SPACE, rules) == ""
        prior = catalog.read_one("SELECT published_batch_id FROM tag_rules WHERE tag_id=?", (b,))[0]
        old_calls = len(FakeEncoder.calls)
        expanded = Rule("T099", rules[0].prompts, 0.5, method="max")
        run_id = job.start(SPACE, [expanded])
        assert members(catalog.connection, identity, a) == [1]
        assert finish(job, run_id)["state"] == "PUBLISHED"
        assert members(catalog.connection, identity, a) == [1, 2]
        assert members(catalog.connection, identity, b) == [2, 3]
        assert (
            catalog.read_one("SELECT published_batch_id FROM tag_rules WHERE tag_id=?", (b,))[0]
            == prior
        )
        assert len(FakeEncoder.calls) == old_calls
        assert members(catalog.connection, identity, personal) == [3]


def test_pause_reopen_missing_retry_and_new_system_topic(tmp_path: Path):
    root = tmp_path / "data"
    identity, records = seed(root)
    generation = dict(generation_id="gen", space_id=SPACE.space_id, dimension=512)
    LanceVectorIndex(root / "vectors").delete(generation_id="gen", dimension=512, asset_id=2)
    with Catalog.open(data_root=root) as catalog:
        with catalog.write() as db:
            db.execute(
                "INSERT INTO tags(system_key,kind,name,normalized_name,category,sort_order) VALUES ('T166','SYSTEM','新主题','新主题','测试',65)"
            )
        job = runner(catalog, identity)
        run_id = job.start(SPACE, [Rule("T166", ("new",), 0.5)])
        job.step(run_id)
        job.pause(run_id)
        assert job.status(run_id)["state"] == "PAUSED"
    with Catalog.open(data_root=root) as catalog:
        job = runner(catalog, identity)
        assert job.status(run_id)["state"] == "PAUSED"
        job.resume(run_id)
        status = finish(job, run_id)
        assert status["state"] == "BLOCKED"
        assert (status["missing"], status["failed"]) == (0, 1)
        assert members(catalog.connection, identity, tag_id(catalog, "T166")) == []
    LanceVectorIndex(root / "vectors").upsert_batch(generation=generation, records=[records[2]])
    with Catalog.open(data_root=root) as catalog:
        job = runner(catalog, identity)
        job.retry(run_id)
        assert finish(job, run_id)["state"] == "PUBLISHED"
        assert members(catalog.connection, identity, tag_id(catalog, "T166")) == [1, 2]


@pytest.mark.parametrize("confirmation_arrives_before_publish", [False, True])
def test_unindexed_photo_can_remain_uncovered(tmp_path: Path, confirmation_arrives_before_publish):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        with catalog.write() as db:
            db.execute("DELETE FROM index_entries WHERE asset_id=2")
        job = runner(catalog, identity)
        run = job.start(SPACE, [Rule("T099", ("one",), 0.5)])
        while job.status(run)["phase"] != "VERIFY":
            assert job.step(run)["state"] == "READY"
        assert CountingReader.calls == [{1: 1}, {3: 1}]
        assert catalog.read_one(
            "SELECT status,error FROM tag_coverage WHERE batch_id=? AND asset_id=2", (run,)
        )[:] == ("MISSING", "UNINDEXED")
        if confirmation_arrives_before_publish:
            with catalog.write() as db:
                db.execute(
                    "INSERT INTO index_entries VALUES (?,2,'gen','a2',1,1,'CONFIRMED')",
                    (SPACE.space_id,),
                )
        status = finish(job, run)
        assert status["state"] == "PUBLISHED" and status["failed"] == 0
        assert status["missing"] == int(not confirmation_arrives_before_publish)
        tag = tag_id(catalog, "T099")
        assert members(catalog.connection, identity, tag) == (
            [1, 2] if confirmation_arrives_before_publish else [1]
        )
        assert coverage_status(catalog.connection, identity, tag, [1, 2, 3]) == {
            1: "COMPLETE",
            2: "COMPLETE" if confirmation_arrives_before_publish else "MISSING",
            3: "COMPLETE",
        }
        if confirmation_arrives_before_publish:
            assert CountingReader.calls == [{1: 1}, {3: 1}, {2: 1}]


@pytest.mark.parametrize("problem", ["pending repair", "wrong artifact", "legacy missing"])
def test_abnormal_index_blocks_rebuild_even_with_a_separate_unindexed_photo(tmp_path, problem):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        job = runner(catalog, identity)
        rule = Rule("T099", ("one",), 0.5)
        first = job.start(SPACE, [rule])
        assert finish(job, first)["state"] == "PUBLISHED"
        with catalog.write() as db:
            db.execute("DELETE FROM index_entries WHERE asset_id=3")
            if problem == "pending repair":
                db.execute(
                    "UPDATE index_entries SET state='PENDING_REPAIR',confirmed_at=NULL WHERE asset_id=2"
                )
            elif problem == "wrong artifact":
                db.execute("UPDATE index_entries SET artifact_id='a3' WHERE asset_id=2")
        if problem == "legacy missing":
            LanceVectorIndex(root / "vectors").delete(
                generation_id="gen", dimension=512, asset_id=2
            )
        rebuild = job.start(SPACE, [rule], force=True)
        if problem == "legacy missing":
            while job.status(rebuild)["phase"] != "VERIFY":
                assert job.step(rebuild)["state"] == "READY"
            with catalog.write() as db:
                db.execute(
                    "UPDATE tag_coverage SET status='MISSING' WHERE batch_id=? AND asset_id=2",
                    (rebuild,),
                )
        status = finish(job, rebuild)
        assert status["state"] == "BLOCKED"
        assert (status["missing"], status["failed"]) == (1, 1)
        assert (
            catalog.read_one(
                "SELECT published_batch_id FROM tag_rules WHERE tag_id=?",
                (tag_id(catalog, "T099"),),
            )[0]
            == first
        )


def test_stopped_backup_restores_paused_job_and_continues(tmp_path: Path):
    root, bundle, target = tmp_path / "data", tmp_path / "backup", tmp_path / "restored"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        job = runner(catalog, identity)
        run_id = job.start(SPACE, [Rule("T099", ("backup",), 0.5)])
        job.step(run_id)
        job.pause(run_id)
        before = job.status(run_id)
        assert before["state"] == "PAUSED"
    create_backup(data_root=root, destination=bundle, stopped=True)
    restore_backup(bundle=bundle, data_root=target)
    with Catalog.open(data_root=target) as catalog:
        assert library_identity(catalog.connection) == identity
        job = runner(catalog, identity)
        after = job.status(run_id)
        assert after["state"] == "PAUSED"
        assert after["cursor_id"] == before["cursor_id"]
        job.resume(run_id)
        assert finish(job, run_id)["state"] == "PUBLISHED"
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1, 2]


def test_later_lance_page_uses_newly_confirmed_revision(tmp_path):
    root = tmp_path / "data"
    identity, records = seed(root)
    with Catalog.open(data_root=root) as cat:
        job = runner(cat, identity)
        run = job.start(SPACE, [Rule("T099", ("one",), 0.75)])
        assert job.step(run)["phase"] == "SCAN"
        assert job.step(run)["cursor_id"] == 2
        updated = records[3] | {"projection_revision": 2, "vector": vector(1, 0)}
        LanceVectorIndex(root / "vectors").upsert_batch(
            generation=dict(generation_id="gen", space_id=SPACE.space_id, dimension=512),
            records=[updated],
        )
        with cat.write() as db:
            db.execute("UPDATE index_entries SET confirmation_revision=2 WHERE asset_id=3")
        assert finish(job, run)["state"] == "PUBLISHED"
        # Asset 2 scores 0.6, below 0.75. Asset 3 now matches the new revision.
        assert members(cat.connection, identity, tag_id(cat, "T099")) == [1, 3]
        assert CountingReader.calls == [{1: 1, 2: 1}, {3: 2}]
        assert not list((root / "cache").glob("auto-tags-vector-pos-*"))


def test_dense_and_sparse_over_5000_share_one_vector_pass(tmp_path):
    """One unindexed physical generation, no filesystem photo inputs."""
    root = tmp_path / "data"
    identity, records = seed(root)
    last = 5003
    with Catalog.open(data_root=root) as cat:
        with cat.write() as db:
            db.execute(
                """WITH RECURSIVE ids(i) AS (SELECT 4 UNION ALL SELECT i+1 FROM ids WHERE i<?)
                INSERT INTO assets(asset_id,sha256,byte_size,created_at)
                SELECT i,printf('%064x',i),1,1 FROM ids""",
                (last,),
            )
            db.execute("""INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability)
                SELECT 1,asset_id||'.jpg',asset_id,asset_id,1,1,'PRESENT' FROM assets WHERE asset_id>3""")
            db.execute("""INSERT INTO jobs(subject_type,subject_id,input_revision,task_type,processor_id,state,run_after,created_at,updated_at)
                SELECT 'asset',asset_id,sha256,'embedding','proc','SUCCEEDED',1,1,1 FROM assets WHERE asset_id>3""")
            db.execute(
                """INSERT INTO artifacts
                SELECT 'a'||subject_id,'proc',input_revision,'embedding','embedding.v1','application/x-test',?,1,
                    'a'||subject_id,?,512,job_id,'PUBLISHED',1,1 FROM jobs WHERE job_id>3""",
                ("a" * 64, SPACE.space_id),
            )
            db.execute(
                """INSERT INTO index_entries
                SELECT ?,asset_id,'gen','a'||asset_id,1,1,'CONFIRMED' FROM assets WHERE asset_id>3""",
                (SPACE.space_id,),
            )
        index = LanceVectorIndex(root / "vectors")
        generation = dict(generation_id="gen", space_id=SPACE.space_id, dimension=512)
        for low in range(4, last + 1, 512):
            index.upsert_batch(
                generation=generation,
                records=[
                    records[1] | {"asset_id": i, "record_id": f"gen:{i}"}
                    for i in range(low, min(last + 1, low + 512))
                ],
            )
        job = TagRunner(
            cat,
            identity,
            reader_factory=CountingReader,
            encoder_factory=FakeEncoder,
            batch_size=256,
            should_yield=lambda: False,
        )
        run = job.start(
            SPACE,
            [
                Rule("T099", tuple(f"p-{n}" for n in range(33)), 0.8, method="max"),
                Rule("T053", ("other",), 0.7),
            ],
        )
        status = finish(job, run)
        assert status["state"] == "PUBLISHED" and status["processed"] == last
        assert [i for page in CountingReader.calls for i in page] == list(range(1, last + 1))
        assert max(map(len, CountingReader.calls)) <= 256
        assert len(CountingReader.calls) == 20
        assert cat.read_one("SELECT count(*) FROM tag_coverage")[0] == last
        dense = tag_id(cat, "T099")
        found = []
        for _ in range(6):
            found.extend(
                members(
                    cat.connection, identity, dense, after=found[-1] if found else 0, limit=1000
                )
            )
        assert found == [1, *range(4, last + 1)]
        assert members(cat.connection, identity, tag_id(cat, "T053")) == [2, 3]
        assert not list((root / "cache").glob("auto-tags-vector-pos-*"))
