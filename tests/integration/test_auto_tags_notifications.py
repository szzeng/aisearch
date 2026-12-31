"""Durable C2 signals are committed only with the SQLite vector receipt."""

import pytest

from photo_search.catalog.db import Catalog
from photo_search.indexing.store import IndexCoordinator
from photo_search.tags.incremental import IncrementalRunner
from tests.integration.test_auto_tags_evidence import put_ocr
from tests.integration.test_auto_tags_runs import seed
from tests.integration.test_p2_index_submission import submit_embedding


@pytest.mark.parametrize("batch", [False, True])
def test_index_crash_and_replay_enqueue_once_only_after_confirmation(tmp_path, batch):
    with Catalog.open(data_root=tmp_path, lease_seconds=60) as catalog:
        IncrementalRunner(catalog).configure(enabled=True, paused=True)
        _, asset = submit_embedding(catalog)
        query = "SELECT asset_id,token,dirty FROM tag_incremental_queue"
        assert not catalog.read_all(query)

        def process(now, failpoint=None):
            index = IndexCoordinator(catalog)
            if batch:
                return index.process_batch(now_ms=now, max_events=16, failpoint=failpoint)
            return index.process_next(now_ms=now, failpoint=failpoint)

        with pytest.raises(RuntimeError, match="after_lance"):
            process(2000, "after_lance")
        assert not catalog.read_all(query)
        assert process(2100)
        [(actual, token, dirty)] = catalog.read_all(query)
        assert actual == asset and dirty == 1
        with catalog.write() as db:
            db.execute("UPDATE index_outbox SET state='PENDING'")
            db.execute("UPDATE index_entries SET state='PENDING_REPAIR',confirmed_at=NULL")
        assert process(2200)
        [(actual, replacement, dirty)] = catalog.read_all(query)
        assert actual == asset and replacement != token and dirty == 1


def test_atomic_coalescing_pause_rollback_and_barrier(tmp_path):
    seed(tmp_path)
    with Catalog.open(data_root=tmp_path) as catalog:
        job = IncrementalRunner(catalog)
        query = "SELECT asset_id,token,dirty FROM tag_incremental_queue"
        assert not catalog.read_all(query)
        job.configure(enabled=True, paused=True)
        with catalog.write() as db:
            put_ocr(db, 1, "收据")
        [(asset, first, mask)] = catalog.read_all(query)
        assert (asset, mask) == (1, 2)
        with pytest.raises(RuntimeError, match="rollback"):
            with catalog.write() as db:
                db.execute("UPDATE index_entries SET confirmed_at=2 WHERE asset_id=1")
                assert db.execute(query).fetchone()[2] == 3
                raise RuntimeError("rollback")
        assert tuple(catalog.read_one(query)) == (1, first, 2)
        with catalog.write() as db:
            db.execute("UPDATE index_entries SET confirmed_at=3 WHERE asset_id=1")
            db.execute("DELETE FROM asset_ocr_text WHERE asset_id=1")
        [(asset, newer, mask)] = catalog.read_all(query)
        assert (asset, mask) == (1, 3) and newer != first
        assert not job.run_once()
        with catalog.write() as db:
            db.execute(
                "INSERT INTO asset_retention_barriers(asset_id,barrier_id,state,created_at_ms,updated_at_ms)"
                " VALUES(2,?,'ACTIVE',4,4)",
                ("a" * 32,),
            )
            db.execute("UPDATE index_entries SET confirmed_at=5 WHERE asset_id=2")
            assert not db.execute(query + " WHERE asset_id=2").fetchone()
            db.execute("DELETE FROM asset_retention_barriers WHERE asset_id=2")
            assert db.execute(query + " WHERE asset_id=2").fetchone()[2] == 1
