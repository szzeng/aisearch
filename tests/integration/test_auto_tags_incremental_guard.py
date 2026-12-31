"""C2 work bounds, physical execution ownership and failure isolation."""

import lance
import pytest

from photo_search.catalog.db import Catalog
from photo_search.indexing.store import LanceVectorIndex, _table_name
from photo_search.tags import coverage_status, members
from photo_search.tags.incremental import IncrementalRunner, SparseLanceReader
from photo_search.tags.runs import Rule
from tests.integration.test_auto_tags_incremental import drain, publish
from tests.integration.test_auto_tags_runs import SPACE, finish, runner, seed, tag_id


def pending(catalog, identity):
    with catalog.write() as db:
        db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id IN (1,2)")
    publish(catalog, identity)
    job = IncrementalRunner(catalog, batch_size=2, should_yield=lambda: False)
    job.configure(enabled=True)
    drain(job)
    with catalog.write() as db:
        db.execute("UPDATE file_locations SET availability='PRESENT' WHERE asset_id IN (1,2)")
    return job


def append(root, records):
    _, pa = LanceVectorIndex._dependencies()
    data = pa.Table.from_pylist(records, schema=LanceVectorIndex._schema(pa, SPACE.dimension))
    lance.write_dataset(
        data, str(root / "vectors" / (_table_name("gen") + ".lance")), mode="append"
    )


def test_manual_start_during_incremental_read_cannot_compute_until_reader_returns(tmp_path):
    identity, _ = seed(tmp_path)
    with Catalog.open(data_root=tmp_path) as cat, Catalog.open(data_root=tmp_path) as other:
        job = pending(cat, identity)
        manual = runner(other, identity)
        observed = []

        class Race(SparseLanceReader):
            def read(self, expected):
                run = manual.start(SPACE, [Rule("T099", ("new",), 0.5)])
                observed.append((run, manual.step(run)["phase"]))
                return super().read(expected)

        job.reader_factory = Race
        assert not job.run_once()
        [(run, phase)] = observed
        assert phase == "PREPARE"
        assert not cat.read_one("SELECT 1 FROM tag_text_cache WHERE prompt='new'")
        assert cat.read_one("SELECT count(*) FROM tag_incremental_queue")[0] == 2
        manual.pause(run)
        job.reader_factory = SparseLanceReader
        drain(job)
        tag = tag_id(cat, "T099")
        assert members(cat.connection, identity, tag) == [1]
        manual.resume(run)
        assert finish(manual, run)["state"] == "PUBLISHED"
        assert members(cat.connection, identity, tag) == [1, 2]


def test_foreground_entering_during_read_defers_scoring_and_releases_claim(tmp_path, monkeypatch):
    from photo_search.tags import incremental

    identity, _ = seed(tmp_path)
    with Catalog.open(data_root=tmp_path) as catalog:
        job = pending(catalog, identity)

        class Foreground(SparseLanceReader):
            def read(self, expected):
                job.should_yield = lambda: True
                return super().read(expected)

        job.reader_factory = Foreground
        with monkeypatch.context() as guard:
            guard.setattr(incremental, "score", lambda *_: pytest.fail("foreground must win"))
            assert not job.run_once()
        assert catalog.read_one("SELECT lease_token FROM tag_incremental_state")[0] is None
        assert [r[0] for r in catalog.read_all("SELECT attempts FROM tag_incremental_queue")] == [
            0,
            0,
        ]
        job.should_yield = lambda: False
        job.reader_factory = SparseLanceReader
        drain(job)
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1]


def test_duplicate_flood_isolated_from_healthy_peer(tmp_path):
    identity, records = seed(tmp_path)
    with Catalog.open(data_root=tmp_path) as catalog:
        job = pending(catalog, identity)
        append(tmp_path, [records[1]] * 8)
        assert job.run_once()
        [(asset, error)] = catalog.read_all("SELECT asset_id,error FROM tag_incremental_queue")
        assert (asset, error) == (1, "DUPLICATE")
        tag = tag_id(catalog, "T099")
        assert coverage_status(catalog.connection, identity, tag, [2]) == {2: "COMPLETE"}
        job.close()


@pytest.mark.parametrize("partial", [False, True])
def test_large_unindexed_metadata_uses_bounded_pages_then_releases(tmp_path, partial):
    identity, records = seed(tmp_path)
    with Catalog.open(data_root=tmp_path) as catalog:
        job = pending(catalog, identity)
        index = LanceVectorIndex(tmp_path / "vectors")
        if partial:
            assert (
                index.ensure_scalar_index(generation_id="gen", dimension=512)["state"] == "created"
            )
        append(
            tmp_path,
            [records[1] | {"asset_id": i, "record_id": f"gen:{i}"} for i in range(4, 4104)],
        )
        assert job.run_once()
        locator = job._locator
        assert locator is not None and locator._offset == 4096 and not locator._ready
        if partial:
            assert locator.dataset.stats.index_stats("asset_id_idx")["num_unindexed_rows"] == 4100
        else:
            assert not locator.dataset.describe_indices()
        assert catalog.read_one("SELECT lease_token FROM tag_incremental_state")[0] is None
        assert catalog.read_one("SELECT SUM(attempts) FROM tag_incremental_queue")[0] == 0
        assert job.run_once()
        assert locator._offset == 4103 and locator._ready
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1]
        assert not job.run_once()
        assert locator._closed and not list((tmp_path / "cache").glob("auto-tags-vector-pos-*"))
        assert index.ensure_scalar_index(generation_id="gen", dimension=512)["state"] in (
            "created",
            "refreshed",
        )
        reader = SparseLanceReader(tmp_path, SPACE)
        try:
            plan = reader.dataset.scanner(
                columns=["asset_id"], filter="asset_id IN (1,2)"
            ).explain_plan()
            assert "ScalarIndexQuery" in plan
            assert reader.read({1: 1})[1] == records[1]["vector"]
            assert not reader.paged
        finally:
            reader.close()


def test_unrelated_snapshot_change_does_not_spend_failure_budget(tmp_path, monkeypatch):
    identity, records = seed(tmp_path)
    with Catalog.open(data_root=tmp_path) as catalog:
        job = pending(catalog, identity)
        original = lance.LanceDataset.to_batches
        changes = []

        def race(dataset, *args, **kwargs):
            yield from original(dataset, *args, **kwargs)
            if kwargs.get("filter"):
                number = 4 + len(changes)
                append(tmp_path, [records[1] | {"asset_id": number, "record_id": f"gen:{number}"}])
                changes.append(number)

        with monkeypatch.context() as guard:
            guard.setattr(lance.LanceDataset, "to_batches", race)
            for _ in range(4):
                assert not job.run_once()
        assert changes == [4, 5, 6, 7]
        assert catalog.read_one("SELECT SUM(attempts) FROM tag_incremental_queue")[0] == 0
        assert catalog.read_one("SELECT lease_token FROM tag_incremental_state")[0] is None
        drain(job)
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1]


def test_blocked_recalculation_keeps_old_published_rules_live(tmp_path):
    identity, _ = seed(tmp_path)
    with Catalog.open(data_root=tmp_path) as catalog:
        job = pending(catalog, identity)
        manual = runner(catalog, identity)
        run = manual.start(SPACE, [Rule("T099", ("broken",), 0.5)])
        with catalog.write() as db:
            db.execute("UPDATE tag_runs SET state='BLOCKED' WHERE batch_id=?", (run,))
        drain(job)
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1]
        assert manual.status(run)["state"] == "BLOCKED"
        assert not catalog.read_all("SELECT 1 FROM tag_incremental_queue")
