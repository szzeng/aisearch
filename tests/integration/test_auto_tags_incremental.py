"""Isolated integration checks for incremental tags and direct Lance filtering."""

from __future__ import annotations

from photo_search.catalog.db import Catalog
from photo_search.indexing.store import LanceVectorIndex
from photo_search.tags import members
from photo_search.tags.incremental import IncrementalRunner, SparseLanceReader
from photo_search.tags.runs import Rule

from .test_auto_tags_runs import SPACE, finish, runner, seed, tag_id, vector


def publish(catalog, identity):
    job = runner(catalog, identity)
    run_id = job.start(SPACE, [Rule("T099", ("one",), 0.75)])
    assert finish(job, run_id)["state"] == "PUBLISHED"
    return run_id


def drain(job):
    for _ in range(100):
        if not job.run_once():
            return
    raise AssertionError("incremental work did not settle")


def test_sparse_lance_reads_only_requested_id_and_checks_revision(tmp_path):
    root = tmp_path / "data"
    _, records = seed(root)
    reader = SparseLanceReader(root, SPACE)
    found = reader.read({1: 1, 3: 2, 999: 1})
    assert found[1] == records[1]["vector"]
    assert found[3] == "REVISION_MISMATCH"
    assert found[999] == "MISSING"


def test_restart_low_id_and_complete_coverage_preserved(tmp_path):
    root = tmp_path / "data"
    identity, records = seed(root)
    with Catalog.open(data_root=root) as catalog:
        publish(catalog, identity)
        job = IncrementalRunner(catalog, batch_size=2, should_yield=lambda: False)
        job.configure(enabled=True)
        drain(job)
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1]
        job.configure(enabled=True, paused=True)
        with catalog.write() as db:
            db.execute("UPDATE index_entries SET confirmation_revision=2 WHERE asset_id=2")
        assert not job.run_once()
    LanceVectorIndex(root / "vectors").upsert_batch(
        generation=dict(generation_id="gen", space_id=SPACE.space_id, dimension=512),
        records=[records[2] | {"projection_revision": 2, "vector": vector(1, 0)}],
    )
    with Catalog.open(data_root=root) as catalog:
        job = IncrementalRunner(catalog, batch_size=2, should_yield=lambda: False)
        assert not job.run_once()
        job.configure(enabled=True, paused=False)
        drain(job)
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1, 2]
        assert catalog.read_one("SELECT count(*) FROM tag_incremental_queue")[0] == 0


def test_idle_and_foreground_wait_do_not_write(tmp_path):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        publish(catalog, identity)
        job = IncrementalRunner(catalog, should_yield=lambda: False)
        job.configure(enabled=True)
        drain(job)
        statements = []
        catalog.connection.set_trace_callback(statements.append)
        before = catalog.connection.total_changes
        assert not job.run_once()
        assert catalog.connection.total_changes == before
        catalog.connection.set_trace_callback(None)
        assert not any(
            table in sql.lower()
            for sql in statements
            for table in (
                "from assets",
                "tag_coverage",
                "tag_run_rules",
                "tag_text_cache",
                "asset_ocr_text",
            )
        )
        assert (
            "idx_tag_incremental_due"
            in catalog.read_one(
                "EXPLAIN QUERY PLAN SELECT 1 FROM tag_incremental_queue WHERE run_after<=0 LIMIT 1"
            )[-1]
        )
        job.should_yield = lambda: True
        assert not job.run_once()
        assert catalog.connection.total_changes == before


def test_stale_token_does_not_overwrite_new_notification(tmp_path):
    root = tmp_path / "data"
    identity, records = seed(root)
    with Catalog.open(data_root=root) as catalog:
        publish(catalog, identity)
        job = IncrementalRunner(catalog, should_yield=lambda: False)
        job.configure(enabled=True)
        drain(job)
        with catalog.write() as db:
            db.execute("UPDATE index_entries SET confirmation_revision=2 WHERE asset_id=2")
        LanceVectorIndex(root / "vectors").upsert_batch(
            generation=dict(generation_id="gen", space_id=SPACE.space_id, dimension=512),
            records=[records[2] | {"projection_revision": 2, "vector": vector(1, 0)}],
        )

        class RacingReader(SparseLanceReader):
            def read(self, expected):
                values = super().read(expected)
                with catalog.write() as db:
                    db.execute("UPDATE tag_incremental_queue SET token='new' WHERE asset_id=2")
                return values

        job.reader_factory = RacingReader
        assert job.run_once()
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1]
        assert (
            catalog.read_one("SELECT token FROM tag_incremental_queue WHERE asset_id=2")[0] == "new"
        )
        job.reader_factory = SparseLanceReader
        drain(job)
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1, 2]


def test_failed_vector_parked_and_manual_retry_recovers(tmp_path):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        publish(catalog, identity)
        job = IncrementalRunner(catalog, should_yield=lambda: False)
        job.configure(enabled=True)
        drain(job)
        with catalog.write() as db:
            db.execute("UPDATE index_entries SET confirmation_revision=2 WHERE asset_id=2")
        for attempt in range(1, 4):
            assert job.run_once()
            row = catalog.read_one(
                "SELECT attempts,run_after,error FROM tag_incremental_queue WHERE asset_id=2"
            )
            assert row[0] == attempt and row[2] == "REVISION_MISMATCH"
            if attempt < 3:
                with catalog.write() as db:
                    db.execute("UPDATE tag_incremental_queue SET run_after=0 WHERE asset_id=2")
        assert row[1] == 9223372036854775807
        assert not job.run_once()
        with catalog.write() as db:
            db.execute("UPDATE index_entries SET confirmation_revision=1 WHERE asset_id=2")
        drain(job)
        assert catalog.read_one("SELECT count(*) FROM tag_incremental_queue")[0] == 0


def test_disabling_during_read_invalidates_lease(tmp_path):
    root = tmp_path / "data"
    identity, records = seed(root)
    with Catalog.open(data_root=root) as catalog:
        publish(catalog, identity)
        job = IncrementalRunner(catalog, should_yield=lambda: False)
        job.configure(enabled=True)
        drain(job)
        with catalog.write() as db:
            db.execute("UPDATE index_entries SET confirmation_revision=2 WHERE asset_id=2")
        LanceVectorIndex(root / "vectors").upsert_batch(
            generation=dict(generation_id="gen", space_id=SPACE.space_id, dimension=512),
            records=[records[2] | {"projection_revision": 2, "vector": vector(1, 0)}],
        )

        class DisableReader(SparseLanceReader):
            def read(self, expected):
                values = super().read(expected)
                job.configure(enabled=False)
                return values

        job.reader_factory = DisableReader
        assert not job.run_once()
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1]
        job.reader_factory = SparseLanceReader
        job.configure(enabled=True)
        drain(job)
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1, 2]


def test_multiple_published_batches_share_vector_read(tmp_path):
    root = tmp_path / "data"
    identity, records = seed(root)
    with Catalog.open(data_root=root) as catalog:
        publish(catalog, identity)
        c1 = runner(catalog, identity)
        second = c1.start(SPACE, [Rule("T053", ("other",), 0.7)])
        assert finish(c1, second)["state"] == "PUBLISHED"
        job = IncrementalRunner(catalog, should_yield=lambda: False)
        job.configure(enabled=True)
        drain(job)
        with catalog.write() as db:
            db.execute("UPDATE index_entries SET confirmation_revision=2 WHERE asset_id=2")
        LanceVectorIndex(root / "vectors").upsert_batch(
            generation=dict(generation_id="gen", space_id=SPACE.space_id, dimension=512),
            records=[records[2] | {"projection_revision": 2, "vector": vector(1, 0)}],
        )

        class CountingSparse(SparseLanceReader):
            calls = []

            def read(self, expected):
                self.calls.append(dict(expected))
                return super().read(expected)

        job.reader_factory = CountingSparse
        drain(job)
        assert CountingSparse.calls == [{2: 2}]
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1, 2]
        assert members(catalog.connection, identity, tag_id(catalog, "T053")) == [3]


def test_expired_claim_and_repeated_pause_do_not_consume_failure_budget(tmp_path):
    root = tmp_path / "data"
    identity, records = seed(root)
    with Catalog.open(data_root=root) as catalog:
        publish(catalog, identity)
        job = IncrementalRunner(catalog, should_yield=lambda: False)
        job.configure(enabled=True)
        drain(job)
        with catalog.write() as db:
            db.execute("UPDATE index_entries SET confirmation_revision=2 WHERE asset_id=2")
            db.execute("UPDATE tag_incremental_state SET lease_token='expired',lease_until=1")
        LanceVectorIndex(root / "vectors").upsert_batch(
            generation=dict(generation_id="gen", space_id=SPACE.space_id, dimension=512),
            records=[records[2] | {"projection_revision": 2, "vector": vector(1, 0)}],
        )

        class PauseReader(SparseLanceReader):
            def read(self, expected):
                values = super().read(expected)
                job.configure(enabled=True, paused=True)
                return values

        job.reader_factory = PauseReader
        for _ in range(4):
            job.configure(enabled=True, paused=False)
            assert not job.run_once()
            assert (
                catalog.read_one("SELECT attempts FROM tag_incremental_queue WHERE asset_id=2")[0]
                == 0
            )
        job.configure(enabled=True, paused=False)
        job.reader_factory = SparseLanceReader
        drain(job)
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1, 2]


def test_generation_and_rule_switch_reconciles_parked_old_work(tmp_path):
    from photo_search.tags.runs import TagRunner
    from photo_search.tags.scoring import Space

    root = tmp_path / "data"
    identity, records = seed(root)
    next_space = Space("gen2", SPACE.space_id, SPACE.processor_id, 512)

    class Encoder:
        def __init__(self, root, space):
            assert space == next_space

        def encode(self, texts):
            return {text: vector(1, 0) for text in texts}

    with Catalog.open(data_root=root) as catalog:
        publish(catalog, identity)
        job = IncrementalRunner(catalog, batch_size=2, should_yield=lambda: False)
        job.configure(enabled=True)
        drain(job)
        with catalog.write() as db:
            db.execute("UPDATE index_entries SET confirmation_revision=9 WHERE asset_id=2")
            db.execute(
                "UPDATE tag_incremental_queue SET attempts=3,run_after=9223372036854775807,error='old' WHERE asset_id=2"
            )
            db.execute("UPDATE index_generations SET is_active=0 WHERE generation_id='gen'")
            db.execute(
                "INSERT INTO index_generations VALUES ('gen2',?,?,512,'READY',1,1,1)",
                (SPACE.space_id, SPACE.processor_id),
            )
            db.execute(
                "INSERT INTO search_profiles VALUES ('profile2',?,?,'gen2','p','p','1','f',NULL,?,'runtime',1)",
                (
                    SPACE.processor_id,
                    SPACE.space_id,
                    '{"revision":"1","method":"x","parameters":{}}',
                ),
            )
            db.execute(
                "INSERT INTO index_entries SELECT space_id,asset_id,'gen2',artifact_id,1,1,'CONFIRMED' FROM index_entries WHERE generation_id='gen'"
            )
            db.execute(
                "UPDATE tag_incremental_queue SET attempts=3,run_after=9223372036854775807,error='old' WHERE asset_id=2"
            )
            db.execute("UPDATE active_search_profile SET profile_id='profile2' WHERE state_id=1")
        LanceVectorIndex(root / "vectors").upsert_batch(
            generation=dict(generation_id="gen2", space_id=SPACE.space_id, dimension=512),
            records=[
                r | {"generation_id": "gen2", "record_id": f"gen2:{i}"} for i, r in records.items()
            ],
        )
        assert not job.run_once()  # no published rule for the new generation
        c1 = TagRunner(catalog, identity, encoder_factory=Encoder, should_yield=lambda: False)
        new_run = c1.start(next_space, [Rule("T099", ("new",), 0.5)])
        assert not job.run_once()  # C1 owns its staging lifecycle
        assert finish(c1, new_run)["state"] == "PUBLISHED"
        drain(job)
        # Old parked notifications cannot hold the new space indefinitely.
        row = catalog.read_one("SELECT run_after FROM tag_incremental_queue WHERE asset_id=2")
        assert row is None or row[0] != 9223372036854775807
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1, 2]


def test_missing_cached_prompt_does_not_block_other_batch_or_mark_partial_complete(tmp_path):
    from photo_search.tags import coverage_status

    identity, _ = seed(tmp_path)
    with Catalog.open(data_root=tmp_path) as catalog:
        with catalog.write() as db:
            db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
        publish(catalog, identity)
        c1 = runner(catalog, identity)
        second = c1.start(SPACE, [Rule("T053", ("two",), 0.5)])
        assert finish(c1, second)["state"] == "PUBLISHED"
        first_tag, second_tag = (tag_id(catalog, key) for key in ("T099", "T053"))
        job = IncrementalRunner(catalog, should_yield=lambda: False)
        job.configure(enabled=True)
        drain(job)
        with catalog.write() as db:
            saved = tuple(db.execute("SELECT * FROM tag_text_cache WHERE prompt='one'").fetchone())
            db.execute("DELETE FROM tag_text_cache WHERE prompt='one'")
            db.execute("UPDATE file_locations SET availability='PRESENT' WHERE asset_id=1")
        assert job.run_once()
        assert coverage_status(db, identity, first_tag, [1]) == {1: "MISSING"}
        assert members(db, identity, first_tag) == []
        assert members(db, identity, second_tag) == [1, 2]
        assert (
            catalog.read_one("SELECT error FROM tag_incremental_queue")[0]
            == "TEXT_PROTOTYPE_UNAVAILABLE"
        )
        with catalog.write() as db:
            db.execute("INSERT INTO tag_text_cache VALUES(?,?,?,?,?)", saved)
        assert job.retry(limit=1) == 1
        drain(job)
        assert members(db, identity, first_tag) == [1]
        assert not catalog.read_all("SELECT 1 FROM tag_incremental_queue")


def test_commit_failure_rolls_back_hits_then_retries_and_duplicate_receipt_is_free(tmp_path):
    identity, _ = seed(tmp_path)
    with Catalog.open(data_root=tmp_path) as catalog:
        with catalog.write() as db:
            db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
        publish(catalog, identity)
        tag = tag_id(catalog, "T099")
        job = IncrementalRunner(catalog, should_yield=lambda: False)
        job.configure(enabled=True)
        drain(job)
        with catalog.write() as db:
            db.execute("UPDATE file_locations SET availability='PRESENT' WHERE asset_id=1")
            db.execute("""CREATE TEMP TRIGGER abort_coverage BEFORE INSERT ON tag_coverage
                BEGIN SELECT RAISE(ABORT,'injected failure'); END""")
        assert job.run_once()
        assert not catalog.read_one("SELECT 1 FROM asset_tags WHERE asset_id=1")
        assert (
            catalog.read_one("SELECT attempts FROM tag_incremental_queue WHERE asset_id=1")[0] == 1
        )
        with catalog.write() as db:
            db.execute("DROP TRIGGER abort_coverage")
        assert job.retry() == 1
        drain(job)
        assert members(db, identity, tag) == [1]
        with catalog.write() as db:
            db.execute("UPDATE index_entries SET confirmed_at=confirmed_at+1 WHERE asset_id=1")
        reads = []
        job.reader_factory = lambda *_: reads.append(True)
        drain(job)
        assert not reads
        assert not catalog.read_all("SELECT 1 FROM tag_incremental_queue")
        assert members(db, identity, tag) == [1]
