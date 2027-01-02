"""Guard the cost of the source build's repeated backlog snapshots on real indexes."""
from time import perf_counter

from photo_search.artifacts.store import generation_id_for
from photo_search.catalog.db import Catalog
from photo_search.refresh.pipeline import _backlog_report


def _seed(db, total, confirmed):
    generation = generation_id_for("s", "p")
    with db.write() as conn:
        conn.execute("INSERT INTO source_roots(source_id, display_name, root_path, status) "
                     "VALUES (17, 'synthetic', 'synthetic', 'ONLINE')")
        conn.execute(
            "WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<?) "
            "INSERT INTO assets(asset_id,sha256,byte_size,created_at) "
            "SELECT i,printf('%064x',i),1,1 FROM n", (total,),
        )
        conn.execute(
            "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
            "SELECT 17,sha256,sha256,asset_id,1,1,'PRESENT' FROM assets"
        )
        conn.execute(
            "INSERT INTO jobs(job_id,subject_type,subject_id,input_revision,task_type,processor_id,state,"
            "run_after,created_at,updated_at) SELECT asset_id,'asset',CAST(asset_id AS TEXT),sha256,"
            "'image_embedding','p',CASE WHEN asset_id<=? THEN 'SUCCEEDED' ELSE 'FAILED' END,1,1,1 "
            "FROM assets", (confirmed,),
        )
        conn.execute(
            "INSERT INTO index_generations(generation_id,space_id,processor_id,dimension,state,created_at,updated_at) "
            "VALUES (?,'s','p',1,'READY',1,1)", (generation,),
        )
        conn.execute(
            "INSERT INTO artifacts(artifact_id,processor_id,input_revision,artifact_type,artifact_revision,"
            "media_type,checksum_sha256,byte_size,storage_uri,space_id,dimension,job_id,lifecycle_state,"
            "created_at,updated_at) SELECT sha256,'p',sha256,'embedding','v1','test',sha256,1,sha256,"
            "'s',1,asset_id,'PUBLISHED',1,1 FROM assets WHERE asset_id<=?", (confirmed,),
        )
        conn.execute(
            "INSERT INTO index_entries(space_id,asset_id,generation_id,artifact_id,confirmation_revision,"
            "confirmed_at,state) SELECT 's',asset_id,?,sha256,1,1,'CONFIRMED' FROM assets WHERE asset_id<=?",
            (generation, confirmed),
        )


def _measure(db, scopes):
    ticks = 0

    def tick():
        nonlocal ticks
        ticks += 1
        return 0

    db.connection.set_progress_handler(tick, 1000)
    started = perf_counter()
    try:
        result = _backlog_report(db, "s", "p", scopes)
    finally:
        db.connection.set_progress_handler(None, 0)
    print(scopes, result, f"{ticks * 1000} VM steps, {perf_counter() - started:.4f}s")
    return result, ticks


def test_semantic_backlog_work_does_not_multiply_assets_by_jobs(tmp_path):
    work = {scope: [] for scope in ((17,), (17, 18), (None,))}
    for n in (256, 1024):
        with Catalog.open(data_root=tmp_path / str(n)) as db:
            _seed(db, n, n * 3 // 4)
            for scope, samples in work.items():
                counts, ticks = _measure(db, scope)
                assert counts == {
                    "backlog_total": n, "backlog_confirmed": n * 3 // 4, "backlog_pending": 0,
                    "backlog_failed": n // 4, "backlog_queued": 0,
                }
                samples.append(ticks)
    # Four times as many assets and jobs should not take quadratic work.
    for scope, (small, large) in work.items():
        assert 0 < large < 8 * small, (scope, small, large)


def test_backlog_matches_current_canonical_job_and_counts_shared_assets_once(tmp_path):
    with Catalog.open(data_root=tmp_path) as db:
        _seed(db, 7, 1)
        with db.write() as conn:
            conn.execute("INSERT INTO source_roots(source_id, display_name, root_path, status) "
                         "VALUES (18, 'second', 'second', 'ONLINE')")
            conn.execute(
                "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                "SELECT 18,sha256,sha256,asset_id,1,1,'PRESENT' FROM assets WHERE asset_id<=3"
            )
            conn.execute("UPDATE jobs SET state='BLOCKED' WHERE job_id IN (1,2)")
            conn.execute("UPDATE jobs SET state='RETRY_WAIT' WHERE job_id=3")
            conn.execute("UPDATE jobs SET subject_id='04' WHERE job_id=4")
            conn.execute("UPDATE jobs SET subject_id='5other' WHERE job_id=5")
            conn.execute("UPDATE jobs SET input_revision='old' WHERE job_id=6")
            conn.execute("UPDATE jobs SET processor_id='other' WHERE job_id=7")
        for scope in ([17], [18], [17, 18], [None]):
            assert _backlog_report(db, "s", "p", scope) == {
                "backlog_total": 3, "backlog_confirmed": 1, "backlog_pending": 1,
                "backlog_failed": 1, "backlog_queued": 1,
            }
