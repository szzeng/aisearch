"""P4-02Y-I §6: 开始建库 / 来源级进度 / 删除来源, all through the real product entries.

The harness is the P4-02Y one (a ``%TEMP%`` library, the production scanner, the production
semantic build and the real HTTP application with one deterministic stand-in adapter for the
ADR-0003 §7 model boundary). Everything else - the refresh entry, the build mode, the durable
progress projection and the source deletion - is the shipped code path.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from conftest import write_jpeg
from httpx import AsyncClient
from pytest import MonkeyPatch

from integration.test_p4_02y_library_refresh import (
    MANIFEST,
    RefreshEnv,
    StubPinnedAdapter,
    asset_of,
    query_vector_for,
)
from photo_search.face import contract as face_contract
from photo_search.indexing import semantic
from photo_search.jobs import queue as jobs
from photo_search.refresh import pipeline
from photo_search.refresh.progress import source_progress


# ------------------------------------------------------------------------------- helpers
def register_source(env: RefreshEnv, display_name: str, root: Path) -> int:
    async def scenario(client: AsyncClient) -> dict:
        csrf = await env.authenticate(client)
        response = await client.post(
            "/api/v1/sources",
            json={"display_name": display_name, "root_path": str(root)},
            headers=env.post_headers(csrf),
        )
        assert response.status_code == 201, response.text
        return response.json()

    return int(env.scenario(scenario)["source_id"])


def start_run(env: RefreshEnv, *, mode: str, source_ids: list[int] | None = None) -> dict:
    async def scenario(client: AsyncClient) -> dict:
        csrf = await env.authenticate(client)
        body: dict[str, Any] = {"mode": mode}
        if source_ids is not None:
            body["source_ids"] = list(source_ids)
        response = await client.post(
            "/api/v1/library/refresh", json=body, headers=env.post_headers(csrf)
        )
        assert response.status_code == 202, response.text
        return response.json()

    return env.scenario(scenario)


def run(
    env: RefreshEnv,
    *,
    mode: str,
    source_ids: list[int] | None = None,
    timeout: float = 180.0,
) -> dict:
    started = start_run(env, mode=mode, source_ids=source_ids)
    refresher = env.context.refresher()
    assert refresher.wait_idle(timeout=timeout), "the run did not finish in time"
    status = refresher.status()
    assert status["refresh_id"] == started["refresh_id"]
    assert status["state"] in ("COMPLETE", "PARTIAL_FAILED", "FAILED"), status
    return status


def source_payload(env: RefreshEnv, source_id: int) -> dict:
    async def scenario(client: AsyncClient) -> dict:
        await env.authenticate(client)
        response = await client.get(f"/api/v1/sources/{source_id}")
        assert response.status_code == 200, response.text
        return response.json()

    return env.scenario(scenario)


def delete_source(env: RefreshEnv, source_id: int) -> tuple[int, dict]:
    async def scenario(client: AsyncClient) -> tuple[int, dict]:
        csrf = await env.authenticate(client)
        response = await client.delete(
            f"/api/v1/sources/{source_id}", headers=env.post_headers(csrf)
        )
        return response.status_code, response.json()

    return env.scenario(scenario)


def directory_summary(root: Path) -> dict[str, tuple[int, int]]:
    """``relative path -> (size, mtime_ns)`` of every file, for the "0 修改" acceptance."""
    summary: dict[str, tuple[int, int]] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        info = path.stat()
        summary[str(path.relative_to(root))] = (int(info.st_size), int(info.st_mtime_ns))
    return summary


def scan_rows(env: RefreshEnv) -> list[dict]:
    return [
        dict(row)
        for row in env.service().catalog.read_all(
            "SELECT scan_id, source_id, state FROM scan_runs ORDER BY scan_id"
        )
    ]


def processor_jobs(env: RefreshEnv, task_type: str) -> int:
    row = env.service().catalog.read_one(
        "SELECT COUNT(*) AS n FROM jobs WHERE task_type = ?", (str(task_type),)
    )
    return int(row["n"])


# ------------------------------------------------------------- §1/§2 one click builds a source
def test_global_build_request_builds_every_registered_synthetic_source(tmp_path: Path) -> None:
    env = RefreshEnv.build(tmp_path, photos=1, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        for source_index in (2, 3):
            root = tmp_path / f"library-{source_index}"
            write_jpeg(root / f"photo-{source_index}.jpg", noise=source_index + 40)
            register_source(env, f"library-{source_index}", root)

        # No source_ids are sent: the product executes the all-sources build scope.
        status = run(env, mode="build")

        assert status["counters"]["sources_requested"] == 3
        assert status["counters"]["sources_scanned"] == 3
        assert {item["source_id"] for item in status["sources"]} == {1, 2, 3}
    finally:
        env.close()


def test_scoped_build_does_not_scan_unselected_source(tmp_path: Path) -> None:
    env = RefreshEnv.build(tmp_path, photos=1, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        for index in (2, 3):
            root = tmp_path / f"scoped-{index}"
            write_jpeg(root / f"photo-{index}.jpg", noise=index + 200)
            register_source(env, f"scoped-{index}", root)
        before = source_payload(env, 2)["last_successful_scan"]
        status = run(env, mode="build", source_ids=[1, 3])
        assert status["source_ids"] == [1, 3]
        assert {item["source_id"] for item in status["sources"]} == {1, 3}
        assert status["counters"]["sources_requested"] == 2
        assert source_payload(env, 2)["last_successful_scan"] == before
    finally:
        env.close()


def test_one_build_click_on_a_new_source_scans_indexes_and_searches(tmp_path: Path) -> None:
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        fresh = tmp_path / "fresh-library"
        for index in range(3):
            write_jpeg(fresh / f"fresh-{index:02d}.jpg", noise=300 + index)
        source_id = register_source(env, "fresh", fresh)

        # §1: a freshly registered source shows "未建库" - no successful scan and no classified
        # image - so the page offers "开始建库" instead of a progress bar.
        before = source_payload(env, source_id)
        assert before["last_successful_scan"] is None
        assert before["progress"]["built"] is False
        assert before["progress"]["stages"]["semantic"]["state"] == "UNBUILT"
        assert before["progress"]["scan"]["files"] == 0
        assert env.service().catalog.read_one(
            "SELECT profile_id FROM active_search_profile WHERE state_id = 1"
        )["profile_id"] is None

        env.adapter.vectors["fresh-00"] = query_vector_for(fresh / "fresh-00.jpg")
        status = run(env, mode="build", source_ids=[source_id])

        # One click: the build's fast scan confirmed every file (there is no separate full scan
        # in front of it), the semantic index caught up, and the new photo is searchable.
        assert status["mode"] == "build"
        assert status["state"] == "COMPLETE"
        assert status["search_ready"] is True
        assert status["search_ready_basis"] == "semantic-backlog-empty"
        assert status["counters"]["sources_requested"] == 1
        assert status["counters"]["hash_targets"] == 3
        assert status["counters"]["new_assets"] == 3
        assert status["stages"]["semantic"]["classified"] == 3
        assert status["stages"]["semantic"]["backlog_total"] == 3
        assert status["stages"]["semantic"]["backlog_confirmed"] == 3
        assert status["stages"]["semantic"]["backlog_pending"] == 0
        active_profile = env.service().catalog.read_one(
            "SELECT p.embedding_processor_id FROM active_search_profile a "
            "JOIN search_profiles p ON p.profile_id=a.profile_id WHERE a.state_id=1"
        )
        assert active_profile["embedding_processor_id"] == semantic.semantic_spec(
            MANIFEST, {}
        ).processor_id
        per_source = [row["source_id"] for row in scan_rows(env)]
        assert per_source.count(source_id) == 1, per_source
        found = env.search("fresh-00")
        assert [int(item["asset_id"]) for item in found["hits"]][:1] == [
            asset_of(env, "fresh-00.jpg")
        ]

        after = source_payload(env, source_id)
        assert after["last_successful_scan"] is not None
        assert after["progress"]["built"] is True
        assert after["progress"]["search_ready"] is True
        assert after["progress"]["stages"]["semantic"]["state"] == "SEARCHABLE"
        assert after["progress"]["scan"] == {"files": 3, "present": 3, "missing": 0}
    finally:
        env.close()


def test_the_source_card_counts_only_images_in_the_semantic_denominator(tmp_path: Path) -> None:
    """§3: the durable denominator is the classified image set, so documents cannot stall it."""
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        notes = env.library / "notes.txt"
        notes.write_text("not a photo", encoding="utf-8")
        os.utime(notes, ns=((1_700_000_000_000 - 3_600_000) * 1_000_000,) * 2)

        status = run(env, mode="build", source_ids=[1])

        assert status["search_ready"] is True
        assert status["stages"]["semantic"]["classified"] == 2
        assert status["stages"]["semantic"]["out_of_scope"]["labels"] == {}
        card = source_payload(env, 1)["progress"]
        # The image allowlist excludes documents before scan/hash/classification.
        assert card["scan"]["files"] == 2
        assert card["stages"]["semantic"]["total"] == 2
        assert card["stages"]["semantic"]["confirmed"] == 2
        assert card["stages"]["semantic"]["pending"] == 0
        assert card["stages"]["semantic"]["state"] == "SEARCHABLE"
    finally:
        env.close()


def test_the_progress_of_an_unavailable_processor_is_reported_not_guessed(tmp_path: Path) -> None:
    """§3: a machine without face/OCR weights must say "不可用" instead of "处理中" for ever."""
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        status = run(env, mode="build", source_ids=[1])
        assert status["state"] == "COMPLETE"

        stages = source_payload(env, 1)["progress"]["stages"]
        assert stages["face"]["state"] == "UNAVAILABLE"
        assert stages["ocr"]["state"] == "UNAVAILABLE"
        assert stages["place"]["state"] == "UNAVAILABLE"
        # The two standard-library readers ran over the whole scope and finished it.
        assert stages["taken_time"]["state"] == "COMPLETE"
        assert stages["gps"]["state"] == "COMPLETE"
        assert stages["taken_time"]["handled"] == 2
    finally:
        env.close()


def test_a_new_source_never_reports_a_finished_analysis_stage(tmp_path: Path) -> None:
    """§3: a source that has run no build task must show 未开始 - never 完成.

    A freshly registered source has nothing in scope, and "0 of 0 assets handled" used to be
    rendered as ``COMPLETE``; a source that had only been scanned showed ``IN_PROGRESS`` even
    though no analysis task existed. Both are now derived from the durable evidence of what
    really ran: never started / waiting / running / finished / unavailable.
    """
    (tmp_path / "library").mkdir(parents=True, exist_ok=True)
    env = RefreshEnv.build(tmp_path, photos=0, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        fresh = tmp_path / "fresh"
        write_jpeg(fresh / "fresh-0.jpg", noise=810)
        source_id = register_source(env, "fresh", fresh)

        # 1. registered only: nothing was ever scanned, and no stage has any recorded work.
        stages = source_payload(env, source_id)["progress"]["stages"]
        assert stages["semantic"]["state"] == "UNBUILT"
        for name in ("taken_time", "gps"):
            assert stages[name]["state"] == "NOT_STARTED", (name, stages[name])
            assert stages[name]["handled"] == 0
            assert stages[name]["attempted"] == 0
        for name in ("place", "face", "ocr"):
            assert stages[name]["state"] == "UNAVAILABLE"
        assert "COMPLETE" not in {stage["state"] for stage in stages.values()}

        # 2. a complete-verification scan alone is still not analysis work.
        env.service().run_scan(source_id)
        scanned = source_payload(env, source_id)["progress"]
        assert scanned["scan"]["files"] == 1
        assert scanned["built"] is False
        assert scanned["stages"]["taken_time"]["state"] == "NOT_STARTED"
        assert scanned["stages"]["gps"]["state"] == "NOT_STARTED"
        assert scanned["stages"]["taken_time"]["total"] == 1

        # 3. one "开始建库" runs every available stage over the scope: now they may finish.
        assert run(env, mode="build", source_ids=[source_id])["search_ready"] is True
        built = source_payload(env, source_id)["progress"]["stages"]
        assert built["taken_time"]["state"] == "COMPLETE"
        assert built["gps"]["state"] == "COMPLETE"
        assert built["taken_time"]["handled"] == 1

        # 4. content added afterwards is real outstanding work: neither "处理中" (nothing is
        #    queued) nor "完成" (it has not run for this revision).
        write_jpeg(fresh / "later.jpg", noise=811)
        env.service().run_scan(source_id)
        later = source_payload(env, source_id)["progress"]["stages"]
        assert later["taken_time"]["total"] == 2
        assert later["taken_time"]["handled"] == 1
        assert later["taken_time"]["state"] == "PENDING"
        assert later["gps"]["state"] == "PENDING"
    finally:
        env.close()


def test_face_progress_includes_auto_detail_jobs_without_double_counting_assets(
    tmp_path: Path,
) -> None:
    env = RefreshEnv.build(tmp_path, photos=3, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        service = env.service()
        catalog = service.catalog
        assets = {
            int(row["asset_id"]): str(row["sha256"])
            for row in catalog.read_all(
                "SELECT a.asset_id, a.sha256 FROM assets AS a "
                "JOIN file_locations AS f ON f.asset_id=a.asset_id "
                "WHERE f.source_id=1 AND f.availability='PRESENT' ORDER BY a.asset_id"
            )
        }
        assert len(assets) == 3

        def add_job(asset_id: int, task_type: str, revision: str, state: str) -> int:
            with catalog.write() as connection:
                job_id = jobs.enqueue(
                    connection,
                    subject_type="asset",
                    subject_id=str(asset_id),
                    input_revision=revision,
                    task_type=task_type,
                    processor_id=face_contract.FACE_PROCESSOR_ID,
                    now_ms=catalog.now_ms(),
                )
                connection.execute("UPDATE jobs SET state=? WHERE job_id=?", (state, job_id))
            return job_id

        first, second, third = assets
        add_job(first, face_contract.FACE_TASK_TYPE, assets[first], "SUCCEEDED")
        first_auto = add_job(
            first, face_contract.FACE_DETAIL_AUTO_TASK_TYPE, assets[first], "QUEUED"
        )
        add_job(second, face_contract.FACE_DETAIL_AUTO_TASK_TYPE, assets[second], "SUCCEEDED")
        add_job(
            third,
            face_contract.FACE_DETAIL_AUTO_TASK_TYPE,
            assets[third] + "-old-revision",
            "SUCCEEDED",
        )

        progress = source_progress(
            catalog, source_id=1, binding=None, available={"face": True}
        )["stages"]["face"]
        assert progress == {
            "state": "IN_PROGRESS",
            "handled": 2,
            "pending": 1,
            "attempted": 3,
            "total": 3,
        }

        with catalog.write() as connection:
            connection.execute("UPDATE jobs SET state='SUCCEEDED' WHERE job_id=?", (first_auto,))
        progress = source_progress(
            catalog, source_id=1, binding=None, available={"face": True}
        )["stages"]["face"]
        assert progress["state"] == "PENDING"
        assert progress["handled"] == 2
        assert progress["attempted"] == 3

        third_auto = add_job(
            third, face_contract.FACE_DETAIL_AUTO_TASK_TYPE, assets[third], "QUEUED"
        )
        progress = source_progress(
            catalog, source_id=1, binding=None, available={"face": True}
        )["stages"]["face"]
        assert progress["state"] == "IN_PROGRESS"
        assert progress["pending"] == 1

        with catalog.write() as connection:
            connection.execute("UPDATE jobs SET state='SUCCEEDED' WHERE job_id=?", (third_auto,))
        progress = source_progress(
            catalog, source_id=1, binding=None, available={"face": True}
        )["stages"]["face"]
        assert progress["state"] == "COMPLETE"
        assert progress["handled"] == progress["total"] == 3
    finally:
        env.close()


# ------------------------------------------------------------- §2 bounded build / backlog
def test_building_only_the_later_source_indexes_its_shared_content(tmp_path: Path) -> None:
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        second = tmp_path / "later-source"
        second.mkdir()
        for index in range(2):
            path = second / f"copy-{index}.jpg"
            path.write_bytes((env.library / f"photo-{index:03d}.jpg").read_bytes())
            os.utime(path, ns=((1_700_000_000_000 - 3_600_000) * 1_000_000,) * 2)
        source_id = register_source(env, "later source", second)
        original_before = source_payload(env, 1)
        assert original_before["progress"]["stages"]["semantic"]["state"] == "UNBUILT"

        status = run(env, mode="build", source_ids=[source_id])
        assert status["state"] == "COMPLETE" and status["search_ready"] is True
        assert status["source_ids"] == [source_id]
        assert status["stages"]["semantic"]["encoded"] == 2
        assert status["stages"]["semantic"]["backlog_confirmed"] == 2
        assert len(env.adapter.image_calls) == 2
        assert asset_of(env, "copy-0.jpg") == asset_of(env, "photo-000.jpg")

        original_after = source_payload(env, 1)
        assert original_after["last_successful_scan"] == original_before["last_successful_scan"]
        assert original_after["status"] == original_before["status"]
        assert original_after["progress"]["stages"]["semantic"]["state"] == "SEARCHABLE"
        assert original_after["progress"]["stages"]["semantic"]["confirmed"] == 2
    finally:
        env.close()


def test_a_build_drains_the_backlog_beyond_the_batch_and_delta_ceilings(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """§2/§6.3: a first build must not stop at one batch, nor lose the enrichment delta.

    The ceilings are squeezed to 1-2 items so the *mechanism* is visible on a tiny fixture: the
    semantic batch, the build page and the refresh's in-memory delta bound (which overflows on
    this source and is discarded). The build still finishes the semantic index and every
    enrichment stage, exactly because it works from durable state.
    """
    env = RefreshEnv.build(tmp_path, photos=6, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        monkeypatch.setattr(pipeline, "SEMANTIC_BATCH_LIMIT", 2)
        monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
        monkeypatch.setattr(pipeline, "PROJECTION_BATCH_SIZE", 2)
        monkeypatch.setattr(pipeline, "DELTA_LIMIT", 1)

        from photo_search.taken_time import service as time_service

        original_targets = time_service.taken_time_targets
        queried_pages = []

        def track_targets(catalog, **kwargs):
            requested = set(kwargs["asset_ids"])
            original_read = catalog.read_all

            def track_read(sql, parameters=()):
                rows = original_read(sql, parameters)
                if "l.mtime_ns AS mtime_ns" in sql:
                    assert {int(row["asset_id"]) for row in rows} <= requested
                    queried_pages.append(requested)
                return rows

            with monkeypatch.context() as patch:
                patch.setattr(catalog, "read_all", track_read)
                return original_targets(catalog, **kwargs)

        monkeypatch.setattr(time_service, "taken_time_targets", track_targets)
        status = run(env, mode="build", source_ids=[1])

        assert len(queried_pages) >= 3
        assert all(len(page) <= 2 for page in queried_pages)
        assert status["state"] == "COMPLETE"
        assert status["search_ready"] is True
        assert status["stages"]["semantic"]["batches"] >= 3
        assert status["stages"]["semantic"]["encoded"] == 6
        assert status["stages"]["semantic"]["backlog_confirmed"] == 6
        assert status["stages"]["semantic"]["backlog_pending"] == 0
        # Every image was encoded exactly once, however many bounded batches that took.
        assert len(env.adapter.image_calls) == 6
        # The in-memory delta of this run really did overflow its bound and was discarded; the
        # enrichment stages still finished the whole scope from durable state.
        assert status["stages"]["taken_time"]["new_jobs"] == 6
        assert status["stages"]["taken_time"]["pages"] >= 3
        assert status["stages"]["thumbnail"]["generated"] == 6
        assert status["stages"]["gps"]["pages"] >= 3
    finally:
        env.close()


def test_an_interrupted_build_continues_without_re_encoding_confirmed_assets(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """§6.4/§6.6: bounded rounds may stop early; the next build continues and repeats nothing."""
    env = RefreshEnv.build(tmp_path, photos=6, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        monkeypatch.setattr(pipeline, "SEMANTIC_BATCH_LIMIT", 2)
        monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 2)

        first = run(env, mode="build", source_ids=[1])

        assert first["state"] == "FAILED"
        assert first["search_ready"] is False
        assert first["search_ready_basis"] == "semantic-backlog"
        assert first["failed_stages"] == ["semantic-backlog"]
        assert first["stages"]["semantic"]["backlog_confirmed"] == 4
        assert first["stages"]["semantic"]["backlog_pending"] == 2
        encoded_first = len(env.adapter.image_calls)
        assert encoded_first == 4
        card = source_payload(env, 1)["progress"]
        assert card["built"] is True
        assert card["search_ready"] is False
        assert card["stages"]["semantic"]["state"] == "BUILDING"
        assert card["stages"]["semantic"]["pending"] == 2

        monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 10_000)
        second = run(env, mode="build", source_ids=[1])

        # Only the two remaining images were encoded; the four confirmed ones were reused.
        assert second["state"] == "COMPLETE"
        assert second["search_ready"] is True
        assert second["stages"]["semantic"]["encoded"] == 2
        assert len(env.adapter.image_calls) == encoded_first + 2
        assert source_payload(env, 1)["progress"]["stages"]["semantic"]["state"] == "SEARCHABLE"
    finally:
        env.close()


def test_a_build_catches_up_the_enrichment_backlog_even_with_no_delta(tmp_path: Path) -> None:
    """§2/§6.5: the first build catches up historical stages, not only this round's changes.

    The source was already completely scanned, so the build's fast scan reports an empty content
    delta; the enrichment stages must still consume their durable scope.
    """
    env = RefreshEnv.build(tmp_path, photos=3, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        assert processor_jobs(env, "taken_time_extract") == 0
        status = run(env, mode="build", source_ids=[1])

        assert status["state"] == "COMPLETE"
        trace = (env.data_root / "runtime" / "build.log").read_text(encoding="utf-8")
        for stage in ("scan", "live_photo", "video", "search_projection", "semantic", "taken_time", "gps"):
            assert trace.count(f" {stage} START ") == 1
            assert f" {stage} {'DONE' if stage == 'scan' else status['stages'][stage]['state']} elapsed_ms=" in trace
        assert " build COMPLETE elapsed_ms=" in trace
        assert status["refresh_id"] not in trace and str(env.library) not in trace
        assert status["counters"]["content_delta_count"] == 0
        assert status["counters"]["hash_targets"] == 0
        assert status["stages"]["taken_time"]["new_jobs"] == 3
        assert status["stages"]["taken_time"]["assets"] >= 3
        assert status["stages"]["gps"]["new_jobs"] == 3
        assert processor_jobs(env, "taken_time_extract") == 3
        assert processor_jobs(env, "geo_extract") == 3

        # A second build finds nothing left to do: no new jobs, no new work.
        again = run(env, mode="build", source_ids=[1])
        assert again["stages"]["semantic"]["encoded"] == 0
        assert again["stages"]["taken_time"]["new_jobs"] == 0
        assert again["stages"]["gps"]["new_jobs"] == 0
        assert again["stages"]["thumbnail"]["generated"] == 0
    finally:
        env.close()


# ------------------------------------------------------------- §4 the daily action is unchanged
def test_the_daily_source_refresh_still_only_processes_the_change(tmp_path: Path) -> None:
    """§6.7: after the build, the daily button stays a delta pass."""
    env = RefreshEnv.build(tmp_path, photos=3, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        assert run(env, mode="build", source_ids=[1])["search_ready"] is True
        encoded_after_build = len(env.adapter.image_calls)
        write_jpeg(env.library / "one-more.jpg", noise=91)

        daily = run(env, mode="refresh", source_ids=[1])

        assert daily["mode"] == "refresh"
        assert daily["state"] == "COMPLETE"
        assert daily["search_ready"] is True
        assert daily["counters"]["hash_targets"] == 1
        assert daily["counters"]["content_delta_count"] == 1
        assert daily["stages"]["semantic"]["encoded"] == 1
        assert len(env.adapter.image_calls) == encoded_after_build + 1
        assert daily["stages"]["taken_time"]["new_jobs"] == 1
    finally:
        env.close()


def test_daily_refresh_confirms_pending_semantic_artifact_without_reencoding(
    tmp_path: Path, monkeypatch: MonkeyPatch,
) -> None:
    from photo_search.refresh.state import RefreshStatus

    adapter = StubPinnedAdapter()
    original_activity = RefreshStatus.set_activity
    snapshots = []
    def activity(status, **kwargs):
        original_activity(status, **kwargs)
        if kwargs.get("work_state") == "batch_complete":
            snapshots.append(status.snapshot()["activity"])
    env = RefreshEnv.build(tmp_path, photos=3, adapter=adapter, manifest=MANIFEST)
    try:
        assert run(env, mode="build", source_ids=[1])["search_ready"] is True
        write_jpeg(env.library / "pending.jpg", noise=91)
        with monkeypatch.context() as fault:
            fault.setattr(semantic, "drain_semantic_outbox", lambda *_args, **_kwargs: {})
            assert run(env, mode="refresh", source_ids=[1])["search_ready"] is False
        before = list(adapter.image_calls)
        assert len(before) == 4
        assert source_payload(env, 1)["progress"]["stages"]["semantic"]["pending"] == 1

        monkeypatch.setattr(RefreshStatus, "set_activity", activity)
        assert run(env, mode="refresh", source_ids=[1])["search_ready"] is True
        assert snapshots[-1]["processed"] == 0 and snapshots[-1]["run_confirmed"] == 1
        assert adapter.image_calls == before
        progress = source_payload(env, 1)["progress"]["stages"]["semantic"]
        assert (progress["confirmed"], progress["pending"]) == (4, 0)
    finally:
        env.close()


# --------------------------------------------------------------------- §5 deleting a source
def test_partial_build_source_removal_then_confirmed_orphan_cleanup(tmp_path: Path) -> None:
    import asyncio

    (tmp_path / "library").mkdir(parents=True, exist_ok=True)
    env = RefreshEnv.build(tmp_path, photos=0, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        mixed = tmp_path / "orphan-mixed"
        write_jpeg(mixed / "good.jpg", noise=97)
        write_jpeg(mixed / "broken.jpg", noise=98)
        source_id = register_source(env, "orphan mixed", mixed)
        before = directory_summary(mixed)
        status = run(env, mode="build", source_ids=[source_id])
        assert status["state"] == "PARTIAL_FAILED"
        assert source_payload(env, source_id)["progress"]["stages"]["semantic"]["confirmed"] == 1
        env.adapter.vectors["good"] = query_vector_for(mixed / "good.jpg")
        assert env.search_payload({"request_id": "orphan-before", "text": "good", "availability": "present", "page_size": 5})["hits"]
        encoded = list(env.adapter.image_calls)
        code, result = delete_source(env, source_id)
        assert code == 200 and result["assets_orphaned"] == 2
        assert not env.search_payload({"request_id": "orphan-after", "text": "good", "availability": "present", "page_size": 5})["hits"]

        async def cleanup(client: AsyncClient) -> dict:
            csrf = await env.authenticate(client)
            preview = await client.get("/api/v1/storage/library-retention")
            assert preview.json()["zero_location_preview"]["total"] == 2
            response = await client.post("/api/v1/storage/library-retention/cleanup", json={"confirmed": True, "scope": "ZERO_LOCATION"}, headers=env.post_headers(csrf))
            assert response.status_code == 200, response.text
            for _ in range(1000):
                progress = await client.get("/api/v1/storage/library-retention/runs/" + response.json()["run_id"])
                if progress.json()["run"]["state"] not in {"QUEUED", "RUNNING"}:
                    return progress.json()["run"]
                await asyncio.sleep(0.01)
            raise AssertionError("cleanup did not finish")

        result = env.scenario(cleanup)
        assert (result["checked_assets"], result["completed_assets"], result["failed_assets"]) == (2, 2, 0)
        assert list(env.adapter.image_calls) == encoded
        assert directory_summary(mixed) == before
    finally:
        env.close()


def test_an_unbuilt_and_a_built_source_can_both_be_deleted(tmp_path: Path) -> None:
    """§6.8: deletion works before and after a build, and the source disappears immediately."""
    env = RefreshEnv.build(tmp_path, photos=3, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        unbuilt_root = tmp_path / "unbuilt"
        write_jpeg(unbuilt_root / "never-built.jpg", noise=41)
        unbuilt = register_source(env, "unbuilt", unbuilt_root)
        assert run(env, mode="build", source_ids=[1])["search_ready"] is True

        status, body = delete_source(env, unbuilt)
        assert status == 200
        assert body["deleted"] is True
        assert body["originals_touched"] == 0
        assert body["locations_removed"] == 0
        assert body["scans_removed"] == 0

        async def listed(client: AsyncClient) -> list[int]:
            await env.authenticate(client)
            response = await client.get("/api/v1/sources")
            return [int(item["source_id"]) for item in response.json()["sources"]]

        assert unbuilt not in env.scenario(listed)

        status, body = delete_source(env, 1)
        assert status == 200
        assert body["locations_removed"] == 3
        # The fixture's own complete scan plus the one the build ran (there is no third one).
        assert body["scans_removed"] == 2
        assert body["assets_orphaned"] == 3
        assert body["originals_touched"] == 0
        assert env.scenario(listed) == []
        assert env.service().catalog.read_one("SELECT COUNT(*) AS n FROM file_locations")["n"] == 0
        assert env.service().catalog.read_one("SELECT COUNT(*) AS n FROM scan_runs")["n"] == 0
        # Assets, vectors and manual facts are deliberately *not* garbage-collected here.
        assert env.service().catalog.read_one("SELECT COUNT(*) AS n FROM assets")["n"] == 3
    finally:
        env.close()


def test_deleting_a_source_keeps_the_asset_shared_with_another_source(tmp_path: Path) -> None:
    """§6.9: the same content in two sources survives one of them being removed."""
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        second = tmp_path / "second-library"
        second.mkdir()
        (second / "copy-a.jpg").write_bytes((env.library / "photo-000.jpg").read_bytes())
        (second / "copy-b.jpg").write_bytes((env.library / "photo-001.jpg").read_bytes())
        for name in ("copy-a.jpg", "copy-b.jpg"):
            os.utime(second / name, ns=((1_700_000_000_000 - 3_600_000) * 1_000_000,) * 2)
        second_id = register_source(env, "second", second)
        built = run(env, mode="build", source_ids=[1, second_id])
        assert built["search_ready"] is True
        # Both sources share the same two contents: the run's backlog counts the *union*, so
        # the shared assets are not counted twice (review observation on `_backlog_report`).
        assert built["stages"]["semantic"]["backlog_total"] == 2
        assert built["stages"]["semantic"]["backlog_confirmed"] == 2
        shared_asset = asset_of(env, "photo-000.jpg")

        status, body = delete_source(env, 1)

        assert status == 200
        assert body["assets_orphaned"] == 0  # both assets still live in the second source
        location = env.service().catalog.read_one(
            "SELECT relative_path, availability, asset_id FROM file_locations WHERE asset_id = ?",
            (shared_asset,),
        )
        assert location is not None
        assert str(location["relative_path"]) == "copy-a.jpg"
        assert str(location["availability"]) == "PRESENT"
        assert int(location["asset_id"]) == shared_asset
        # The asset is still bound, still in the index and still reachable through its source.
        assert (
            env.service().catalog.read_one(
                "SELECT COUNT(*) AS n FROM index_entries "
                "WHERE asset_id = ? AND state = 'CONFIRMED'",
                (shared_asset,),
            )["n"]
            == 1
        )
        env.adapter.vectors["shared"] = query_vector_for(env.library / "photo-000.jpg")
        found = env.search_payload(
            {
                "request_id": "p4-02y-i-shared",
                "text": "shared",
                "source_id": second_id,
                "page_size": 5,
            }
        )
        assert shared_asset in [int(item["asset_id"]) for item in found["hits"]]
        from photo_search.library_retention import create_library_retention_run

        cleanup = create_library_retention_run(env.service().catalog, mode="MANUAL", cleanup_scope="ZERO_LOCATION")
        assert cleanup["state"] == "COMPLETE"
        assert env.service().catalog.read_one("SELECT 1 FROM assets WHERE asset_id=?", (shared_asset,)) is not None
    finally:
        env.close()


def test_deleting_a_source_never_touches_a_single_original_photo(tmp_path: Path) -> None:
    """§6.10: the whole deletion is records only - 0 modified, 0 deleted files."""
    env = RefreshEnv.build(tmp_path, photos=4, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        assert run(env, mode="build", source_ids=[1])["search_ready"] is True
        before = directory_summary(env.library)
        assert len(before) == 4

        status, body = delete_source(env, 1)

        assert status == 200
        assert body["originals_touched"] == 0
        assert directory_summary(env.library) == before
        assert len(list(env.library.iterdir())) == 4
    finally:
        env.close()


def test_deleting_a_source_keeps_the_derived_facts_of_its_assets(tmp_path: Path) -> None:
    """§5: the GPS/OCR/face rows keep their identity; only their provenance is cleared.

    ``file_locations`` may not simply be deleted while such a row points at one of its
    positions (``ON DELETE RESTRICT``), so the removal clears the reference instead - and this
    is the assertion that the *fact* really survives it (the review's independent probe made
    the same check by hand).
    """
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        assert run(env, mode="build", source_ids=[1])["search_ready"] is True
        catalog = env.service().catalog
        before = [
            dict(row)
            for row in catalog.read_all(
                "SELECT asset_id, status, location_id FROM asset_geo_facts ORDER BY asset_id"
            )
        ]
        assert before and all(row["location_id"] is not None for row in before)

        status, body = delete_source(env, 1)

        after = [
            dict(row)
            for row in catalog.read_all(
                "SELECT asset_id, status, location_id FROM asset_geo_facts ORDER BY asset_id"
            )
        ]
        assert status == 200
        assert body["originals_touched"] == 0
        assert [row["asset_id"] for row in after] == [row["asset_id"] for row in before]
        assert [row["status"] for row in after] == [row["status"] for row in before]
        assert all(row["location_id"] is None for row in after)
    finally:
        env.close()


def test_deleting_a_source_is_refused_while_a_run_is_active(tmp_path: Path) -> None:
    """§5: the refresh is a second writer, so a removal waits for it (structured 409)."""
    gate = threading.Event()
    entered = threading.Event()
    adapter = StubPinnedAdapter()

    def executor(service: Any, status: Any, source_ids: Any) -> dict:
        entered.set()
        assert gate.wait(timeout=60), "the test never released the refresh"
        from photo_search.refresh.pipeline import refresh_library

        return refresh_library(
            service,
            status,
            source_ids=source_ids,
            encoder_factory=lambda: adapter,
            manifest_path=MANIFEST,
            mode="build",
        )

    env = RefreshEnv.build(
        tmp_path, photos=2, adapter=adapter, manifest=MANIFEST, refresher_executor=executor
    )
    try:
        async def scenario(client: AsyncClient) -> dict:
            csrf = await env.authenticate(client)
            started = await client.post(
                "/api/v1/library/refresh",
                json={"mode": "build", "source_ids": [1]},
                headers=env.post_headers(csrf),
            )
            assert started.status_code == 202
            assert entered.wait(timeout=30), "the refresh worker never started"
            refused = await client.delete("/api/v1/sources/1", headers=env.post_headers(csrf))
            return {"refused": refused}

        result = env.scenario(scenario)
        assert result["refused"].status_code == 409
        assert result["refused"].json()["code"] == "INVALID_STATE_TRANSITION"
        assert result["refused"].json()["details"]["reason"] == "REFRESH_IN_PROGRESS"

        async def anonymous(client: AsyncClient) -> int:
            # A fresh client carries no session cookie: the removal is refused before any work.
            response = await client.delete("/api/v1/sources/1")
            return response.status_code

        assert env.scenario(anonymous) == 401
    finally:
        gate.set()
        assert env.context.refresher().wait_idle(timeout=180)
        # After the run finished the same removal succeeds: the refusal was a guard, not a
        # permanent state.
        status, body = delete_source(env, 1)
        assert status == 200
        assert body["deleted"] is True
        env.close()


def test_deleting_a_source_is_refused_while_its_scan_is_running(tmp_path: Path) -> None:
    """§5: a live scan of the source must finish first."""
    env = RefreshEnv.build(tmp_path, photos=1, adapter=None, manifest=None)
    try:
        write_jpeg(env.library / "second.jpg", noise=17)
        env.clock.advance(1000)
        env.wall.advance(1000)
        requested = env.service().start_scan(1)
        assert requested["state"] == "QUEUED"

        status, body = delete_source(env, 1)

        assert status == 409
        assert body["code"] == "INVALID_STATE_TRANSITION"
        assert body["details"]["reason"] == "SCAN_IN_PROGRESS"
        assert body["details"]["scan_id"] == requested["scan_id"]
        # Nothing was removed by the refused attempt.
        assert env.service().catalog.read_one("SELECT COUNT(*) AS n FROM source_roots")["n"] == 1
    finally:
        env.close()


def test_source_can_be_deleted_after_scan_lease_expires(tmp_path: Path) -> None:
    """An abandoned scan is not an active writer once its durable lease expires."""
    env = RefreshEnv.build(tmp_path, photos=1, adapter=None, manifest=None)
    try:
        original = env.library / "second.jpg"
        write_jpeg(original, noise=23)
        requested = env.service().start_scan(1)
        assert requested["state"] == "QUEUED"
        service = env.service()
        from photo_search.catalog.store import scan_job_id

        job_id = scan_job_id(service.catalog.connection, scan_id=requested["scan_id"])
        assert job_id is not None
        with service.catalog.write() as connection:
            connection.execute(
                "UPDATE jobs SET state='RUNNING', lease_token='orphaned-worker', "
                "worker_id='orphaned-worker', lease_expires_at=? WHERE job_id=?",
                (service.catalog.now_ms() - 1, job_id),
            )

        status, body = delete_source(env, 1)

        assert status == 200
        assert body["deleted"] is True
        assert body["originals_touched"] == 0
        assert original.is_file()
        assert service.catalog.read_one("SELECT COUNT(*) AS n FROM source_roots")["n"] == 0
    finally:
        env.close()


def test_source_can_be_deleted_while_scan_job_waits_for_retry(tmp_path: Path) -> None:
    """A durable retry with no lease owner must not strand source removal."""
    env = RefreshEnv.build(tmp_path, photos=1, adapter=None, manifest=None)
    try:
        requested = env.service().start_scan(1)
        service = env.service()
        from photo_search.catalog.store import scan_job_id

        job_id = scan_job_id(service.catalog.connection, scan_id=requested["scan_id"])
        assert job_id is not None
        with service.catalog.write() as connection:
            connection.execute(
                "UPDATE jobs SET state='RETRY_WAIT', lease_token=NULL, worker_id=NULL, "
                "lease_expires_at=NULL WHERE job_id=?",
                (job_id,),
            )

        status, body = delete_source(env, 1)

        assert status == 200
        assert body["deleted"] is True
        assert body["originals_touched"] == 0
        assert (env.library / "photo-000.jpg").is_file()
    finally:
        env.close()


def test_a_source_that_became_offline_can_still_be_deleted(tmp_path: Path) -> None:
    """§5/§6.8: an OFFLINE source (a BLOCKED scan) must be deletable, not stuck for ever."""
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        assert run(env, mode="build", source_ids=[1])["search_ready"] is True
        away = tmp_path / "library-away"
        os.rename(env.library, away)
        try:
            blocked = run(env, mode="refresh", source_ids=[1])
            assert blocked["counters"]["sources_failed"] == 1
            assert [entry["code"] for entry in blocked["errors"]] == ["SOURCE_OFFLINE"]
            row = env.service().catalog.read_one(
                "SELECT state FROM scan_runs ORDER BY scan_id DESC LIMIT 1"
            )
            assert str(row["state"]) == "BLOCKED"

            status, body = delete_source(env, 1)
        finally:
            os.rename(away, env.library)

        assert status == 200
        assert body["deleted"] is True
        # The fixture scan, the build's fast scan and the offline one (BLOCKED).
        assert body["scans_removed"] == 3
        assert body["originals_touched"] == 0
        assert env.service().catalog.read_one("SELECT COUNT(*) AS n FROM source_roots")["n"] == 0
    finally:
        env.close()


# ----------------------------------- B1/F2: nothing confirmable must be reported, never crash
def test_a_documents_only_source_builds_once_and_says_what_it_saw(tmp_path: Path) -> None:
    """B1 case A / F2: a source without a single indexable image is explained, not crashed.

    The build classifies the scope, finds nothing the image-text index is about, and therefore
    has no generation row for a search profile to point at. That used to raise an uncaught
    ``sqlite3.IntegrityError`` (the ``search_profiles.image_generation_id`` foreign key), which
    the run reported as a bare ``FAILED`` with no reason and no way forward.
    """
    # ``RefreshEnv.build(photos=0)`` needs the (empty) library root to exist already.
    (tmp_path / "library").mkdir(parents=True, exist_ok=True)
    env = RefreshEnv.build(tmp_path, photos=0, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        documents = tmp_path / "documents"
        documents.mkdir()
        (documents / "notes.txt").write_text("not a photo", encoding="utf-8")
        os.utime(documents / "notes.txt", ns=((1_700_000_000_000 - 3_600_000) * 1_000_000,) * 2)
        source_id = register_source(env, "documents", documents)

        status = run(env, mode="build", source_ids=[source_id])

        assert status["state"] == "COMPLETE"
        assert status["search_ready"] is True
        assert status["search_ready_basis"] == "semantic-nothing-to-index"
        assert status["failed_stages"] == []
        assert status["errors"] == []
        assert status["stages"]["semantic"]["state"] == "SKIPPED_NO_TARGETS"
        assert status["stages"]["semantic"]["reason"] == "NO_INDEXABLE_CONTENT"
        assert status["stages"]["semantic"]["classified"] == 0
        assert status["stages"]["semantic"]["out_of_scope"]["labels"] == {}
        # Nothing was ever published into this space, so there is no generation and no profile.
        assert env.service().catalog.read_all("SELECT generation_id FROM index_generations") == []
        assert env.service().catalog.read_all("SELECT profile_id FROM search_profiles") == []

        card = source_payload(env, source_id)["progress"]
        assert card["stages"]["semantic"]["state"] == "NO_IMAGES"
        assert card["stages"]["semantic"]["total"] == 0
        assert card["built"] is True
        assert card["search_ready"] is True
        assert card["scan"] == {"files": 0, "present": 0, "missing": 0}
        # Durable, not process-local: the marker is what tells "never looked at" from "looked
        # at, nothing to index" after a restart.
        marker = env.service().catalog.read_one(
            "SELECT value FROM metadata WHERE key = ?", (f"source_build:{source_id}",)
        )
        assert marker is not None

        # Pressing the button again is a no-op, not a second empty sweep with a new failure.
        again = run(env, mode="build", source_ids=[source_id])
        assert again["state"] == "COMPLETE"
        assert again["errors"] == []
        assert source_payload(env, source_id)["progress"]["stages"]["semantic"]["state"] == (
            "NO_IMAGES"
        )
    finally:
        env.close()


def test_a_source_whose_images_are_all_refused_is_reported_and_not_a_loop(
    tmp_path: Path,
) -> None:
    """B1 case B/D/C: refused content must not crash, must be named, and must not re-encode."""
    (tmp_path / "library").mkdir(parents=True, exist_ok=True)
    env = RefreshEnv.build(tmp_path, photos=0, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        broken = tmp_path / "broken"
        for index in range(2):
            write_jpeg(broken / f"broken-{index}.jpg", noise=500 + index)
        source_id = register_source(env, "broken", broken)

        first = run(env, mode="build", source_ids=[source_id])

        assert first["state"] == "FAILED"
        assert first["search_ready"] is False
        assert first["search_ready_basis"] == "semantic-confirmed-nothing"
        assert "semantic-confirmed-nothing" in first["failed_stages"]
        assert first["errors"] == []
        assert len(env.adapter.image_calls) == 2

        card = source_payload(env, source_id)["progress"]
        assert card["built"] is True
        assert card["search_ready"] is False
        assert card["stages"]["semantic"]["state"] == "UNINDEXABLE"
        assert card["stages"]["semantic"]["total"] == 2
        assert card["stages"]["semantic"]["confirmed"] == 0
        assert card["stages"]["semantic"]["failed"] == 2
        assert card["stages"]["semantic"]["pending"] == 0

        # "继续建库" again: same honest answer, and it does not hand anything to the encoder a
        # second time (the refused jobs are terminal; there is no confirmed content to repeat).
        second = run(env, mode="build", source_ids=[source_id])
        assert second["state"] == "FAILED"
        assert second["search_ready_basis"] == "semantic-confirmed-nothing"
        assert second["errors"] == []
        assert len(env.adapter.image_calls) == 2
        assert source_payload(env, source_id)["progress"]["stages"]["semantic"]["state"] == (
            "UNINDEXABLE"
        )

        # The P4-02Y daily entry on the same catalog is honest about having no index at all
        # instead of claiming "semantic-confirmed" for a library with no generation row.
        daily = run(env, mode="refresh", source_ids=[source_id])
        assert daily["errors"] == []
        assert daily["search_ready"] is False
        assert daily["search_ready_basis"] == "GENERATION_NOT_PUBLISHED"
        assert env.service().catalog.read_all("SELECT generation_id FROM index_generations") == []
    finally:
        env.close()


def test_a_refused_image_is_counted_on_the_card_without_hiding_the_rest(tmp_path: Path) -> None:
    """F1: "可以搜索" must carry the number of images it could not index.

    The run itself ends ``PARTIAL_FAILED`` with ``semantic-content`` (P4-02Y's frozen rule for
    content the encoder refused while the rest stays searchable); what F1 added is that the
    *card* now reports the refused count instead of a bare "✓ 可以语义搜索".
    """
    (tmp_path / "library").mkdir(parents=True, exist_ok=True)
    env = RefreshEnv.build(tmp_path, photos=0, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        mixed = tmp_path / "mixed"
        write_jpeg(mixed / "good.jpg", noise=97)
        write_jpeg(mixed / "broken.jpg", noise=98)
        source_id = register_source(env, "mixed", mixed)

        status = run(env, mode="build", source_ids=[source_id])

        assert status["state"] == "PARTIAL_FAILED"
        assert status["search_ready"] is True
        assert status["search_ready_basis"] == "semantic-backlog-empty"
        assert status["errors"] == []
        assert "semantic-content" in status["failed_stages"]
        semantic = source_payload(env, source_id)["progress"]["stages"]["semantic"]
        assert semantic["state"] == "SEARCHABLE"
        assert semantic["total"] == 2
        assert semantic["confirmed"] == 1
        assert semantic["failed"] == 1
        assert semantic["pending"] == 0

        # The one image that could be encoded is searchable; the refused one did not hide it.
        env.adapter.vectors["good"] = query_vector_for(mixed / "good.jpg")
        found = env.search_payload(
            {"request_id": "p4-02y-i-refused", "text": "good", "page_size": 5}
        )
        assert [int(item["asset_id"]) for item in found["hits"]][:1] == [
            asset_of(env, "good.jpg")
        ]

        # A second build re-encodes nothing that is already confirmed.
        again = run(env, mode="build", source_ids=[source_id])
        assert again["errors"] == []
        good_calls = [
            str(path) for path in env.adapter.image_calls if Path(path).name == "good.jpg"
        ]
        assert good_calls == [str(mixed / "good.jpg")]
    finally:
        env.close()


# --------------------------------------------------------------------------- Web wiring
def test_the_sources_page_carries_the_unified_build_and_sync_entries(tmp_path: Path) -> None:
    """§1/§3/§5 at asset level: the served shell and script really carry the new entries."""
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        async def scenario(client: AsyncClient) -> dict[str, str]:
            await env.authenticate(client)
            shell = await client.get("/")
            script = await client.get("/web/app.js")
            assert shell.status_code == 200 and script.status_code == 200
            return {"shell": shell.text, "script": script.text}

        served = env.scenario(scenario)
        for phrase in ("继续建库", "同步所有来源", "开始建库", "建库/补齐", "同步变化"):
            assert phrase in served["shell"] or phrase in served["script"], phrase
        assert 'id="build-all-library" hidden disabled' in served["shell"]
        assert 'id="build-status-retry"' in served["shell"]
        assert 'id="refresh-library" disabled' in served["shell"]
        assert "source_ids" in served["script"]
        assert "pending_all_build" in served["script"]
        assert "完整校验扫描" in served["script"]
        assert "删除来源" in served["script"]
        assert "删除来源只会移除 PhotoSearch 中的记录，不会删除文件夹中的照片" in served["script"]
        assert "可以语义搜索" in served["script"]
        assert '"build"' in served["script"]
        assert "继续建库" in served["script"]
        assert "semantic-backlog" in served["script"]
        assert "semantic-confirmed-nothing" in served["script"]
        assert "已扫描，无可索引图片" in served["script"]
        assert "无法建立画面搜索索引" in served["script"]
        assert "张当前有效照片编码失败" in served["script"]
        assert "历史失效任务" in served["script"]
        # A stage that has run no task is rendered 未开始, and outstanding-but-idle work is
        # 待处理 - the two words the review follow-up asked for.
        assert "NOT_STARTED: \"未开始\"" in served["script"]
        assert "PENDING: \"待处理\"" in served["script"]
        # A run that is not search ready names the gate it stopped at (re-review F3).
        assert "SEARCH_GATE_TEXT" in served["script"]
        assert "GENERATION_NOT_PUBLISHED: \"该向量空间还没有任何已发布的图像索引\"" in served["script"]
        assert 'method: "DELETE"' in served["script"]
    finally:
        env.close()


def test_activity_uses_confirmed_assets_not_outbox_event_delta(tmp_path: Path, monkeypatch: Any) -> None:
    from photo_search.refresh.state import RefreshStatus

    env = RefreshEnv.build(tmp_path, photos=3, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    original_build = semantic.build_index
    original_activity = RefreshStatus.set_activity
    expected = []
    observed = []
    run_counts = []

    def build_with_duplicate_events(catalog, **kwargs):
        payload = original_build(catalog, **kwargs)
        counts = pipeline._backlog_report(catalog, kwargs["expected_space_id"],
                                          kwargs["expected_processor_id"], [1])
        expected.append((counts["backlog_confirmed"], counts["backlog_total"]))
        payload["drain"]["confirmed_delta"] = 999
        return payload

    def record_activity(self, **kwargs):
        result = original_activity(self, **kwargs)
        if kwargs.get("detail") == "encoding_images" and kwargs.get("work_state") == "batch_complete" and expected:
            observed.append((self.snapshot()["activity"]["completed"],
                             self.snapshot()["activity"]["total"]))
            run_counts.append(self.snapshot()["activity"]["run_confirmed"])
        return result

    monkeypatch.setattr(pipeline, "SEMANTIC_BATCH_LIMIT", 1)
    monkeypatch.setattr(semantic, "build_index", build_with_duplicate_events)
    monkeypatch.setattr(RefreshStatus, "set_activity", record_activity)
    try:
        run(env, mode="build", source_ids=[1])
        assert len(expected) >= 2
        assert observed == expected
        assert run_counts == [1, 2, 3]  # injected outbox event delta never drives this count
        card = source_payload(env, 1)["progress"]["stages"]["semantic"]
        assert expected[-1] == (card["confirmed"], card["total"])
    finally:
        env.close()


def test_semantic_build_pause_releases_slot_and_resumes_without_reencoding(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from photo_search.face.service import BACKGROUND_MODEL_SLOT
    from photo_search.refresh.state import RefreshStatus

    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=5, adapter=adapter, manifest=MANIFEST)
    service = env.factory()
    real_build = semantic.build_index
    releases = []

    class PauseProbe:
        pending = False
        waits = 0

        def requested(self):
            return self.pending

        def checkpoint(self):
            if self.pending:
                assert not BACKGROUND_MODEL_SLOT.owned_by_current_thread()
                assert releases
                self.pending = False
                self.waits += 1

    pause = PauseProbe()

    def build(*args, **kwargs):
        result = real_build(*args, **kwargs)
        if pause.waits == 0:
            pause.pending = True
        return result

    monkeypatch.setattr(pipeline, 'SEMANTIC_BATCH_LIMIT', 2)
    monkeypatch.setattr(semantic, 'build_index', build)
    status = RefreshStatus(refresh_id='pause-test', source_ids=[1], batch_size=2, started_at_ms=0)
    try:
        result = pipeline._semantic_build_stage(
            service.catalog, status, scopes=[1], content_delta=set(), delta_overflow=False,
            encoder_factory=lambda: adapter, manifest_path=MANIFEST, device='auto',
            device_policy='cpu_allowed', cancel_check=None,
            encoder_release=lambda: releases.append(True), pause_control=pause,
        )
        assert pause.waits == 1
        assert result['backlog_pending'] == 0
        assert result['encoded'] == 5
        assert len(adapter.image_calls) == 5
        assert len(releases) == 2
    finally:
        service.close()
        env.close()


def test_single_source_pause_resume_api_keeps_worker_and_queue(tmp_path: Path, monkeypatch: Any) -> None:
    import asyncio
    import time

    from photo_search.ingestion import scanner

    env = RefreshEnv.build(tmp_path, photos=20, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    entered = threading.Event()
    proceed = threading.Event()
    original = scanner._ScanRun.enumerate

    def guarded(scan, **kwargs):
        entered.set()
        assert proceed.wait(20)
        return original(scan, **kwargs)

    try:
        initial_build = run(env, mode='build', source_ids=[1])
        assert initial_build['search_ready']
        env.adapter.vectors['fixture'] = query_vector_for(env.library / 'photo-000.jpg')
        with env.service().catalog.write() as connection:
            person_id = int(connection.execute(
                "INSERT INTO persons(name, name_key, revision, created_at, updated_at) "
                "VALUES (NULL, NULL, 1, 1, 1) RETURNING person_id"
            ).fetchone()[0])
        monkeypatch.setattr(scanner._ScanRun, 'enumerate', guarded)
        other_root = tmp_path / 'other-library'
        write_jpeg(other_root / 'other.jpg', noise=55)
        other = register_source(env, 'other', other_root)

        async def scenario(client):
            csrf = await env.authenticate(client)
            headers = env.post_headers(csrf)
            missing = await client.post('/api/v1/library/refresh/pause', json={'source_id': 1}, headers=headers)
            assert missing.status_code == 409
            start = await client.post('/api/v1/library/refresh', json={'mode': 'build', 'source_ids': [1]}, headers=headers)
            assert start.status_code == 202
            refresh_id = start.json()['refresh_id']
            assert await asyncio.to_thread(entered.wait, 10)
            conflict = await client.post('/api/v1/library/refresh/pause', json={'source_id': other}, headers=headers)
            assert conflict.status_code == 409
            paused = await client.post('/api/v1/library/refresh/pause', json={'source_id': 1}, headers=headers)
            assert paused.status_code == 200 and paused.json()['pause_state'] == 'PAUSING'
            again = await client.post('/api/v1/library/refresh/pause', json={'source_id': 1}, headers=headers)
            assert again.json()['pause_state'] == 'PAUSING'
            queued = await client.post('/api/v1/library/refresh', json={'mode': 'build', 'source_ids': [other]}, headers=headers)
            assert queued.json()['queued'] is True
            proceed.set()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                response = await client.get('/api/v1/library/refresh')
                state = response.json()
                if state['pause_state'] == 'PAUSED':
                    break
                await asyncio.sleep(0.02)
            assert state['pause_state'] == 'PAUSED'
            assert state['running'] and state['worker_alive']
            assert state['refresh_id'] == refresh_id
            assert state['pending_builds'] == [[other]]
            initial = state['counters']
            await asyncio.sleep(0.15)
            still = (await client.get('/api/v1/library/refresh')).json()
            assert still['counters'] == initial and still['refresh_id'] == refresh_id
            sources = await asyncio.wait_for(client.get('/api/v1/sources'), 3)
            assert sources.status_code == 200
            browsing = await asyncio.wait_for(client.get('/api/v1/assets'), 3)
            assert browsing.status_code == 200
            search = await asyncio.wait_for(client.post(
                '/api/v1/search', json={'request_id': 'pause-search', 'text': 'fixture', 'page_size': 10},
                headers=headers,
            ), 10)
            assert search.status_code == 200, search.text
            rename = await asyncio.wait_for(client.put(
                f'/api/v1/persons/{person_id}/name',
                json={'request_id': 'pause-rename', 'name': '合成人物', 'expected_revision': 1},
                headers=headers,
            ), 10)
            assert rename.status_code == 200, rename.text
            resumed = await client.post('/api/v1/library/refresh/resume', json={'source_id': 1}, headers=headers)
            assert resumed.status_code == 200 and resumed.json()['pause_state'] == 'RUNNING'
            await asyncio.to_thread(env.context.refresher().wait_idle, 120)
            assert env.context.refresher().is_running() is False
            return refresh_id

        env.scenario(scenario)
        rows = scan_rows(env)
        assert sum(row['source_id'] == 1 for row in rows) == 3
        assert sum(row['source_id'] == other for row in rows) == 1
    finally:
        proceed.set()
        env.close()


def test_classification_progress_crosses_empty_pages_without_losing_later_images(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = RefreshEnv.build(tmp_path, photos=6, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
        original_eligibility = semantic.image_eligibility
        original_activity = pipeline.RefreshStatus.set_activity
        snapshots = []

        def eligibility(path: Path) -> tuple[bool, str]:
            if Path(path).name in {f"photo-{index:03d}.jpg" for index in range(4)}:
                return False, "UNSUPPORTED"
            return original_eligibility(path)

        def activity(status: Any, **kwargs: Any) -> None:
            original_activity(status, **kwargs)
            if kwargs.get("detail") == "classifying_images":
                snapshots.append(status.snapshot()["activity"])

        monkeypatch.setattr(semantic, "image_eligibility", eligibility)
        monkeypatch.setattr(pipeline.RefreshStatus, "set_activity", activity)
        status = run(env, mode="build", source_ids=[1])
        stage = status["stages"]["semantic"]
        assert stage["checked"] == 6
        assert stage["classified"] == 2 and stage["classification_excluded"] == 4
        assert any(item["completed"] == 2 and item["candidates"] == 0 for item in snapshots)
        assert any(item["completed"] == 4 and item["excluded"] == 4 for item in snapshots)
        assert stage["backlog_confirmed"] == 2
        assert len(env.adapter.image_calls) == 2
    finally:
        env.close()


def test_classification_pause_and_cancel_at_page_boundary_preserve_jobs(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from photo_search.refresh.state import RefreshStatus

    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=6, adapter=adapter, manifest=MANIFEST)
    service = env.factory()
    original_selection = semantic.semantic_selection
    observed = []
    cancelled = [False]
    releases = []

    class PauseProbe:
        pending = False
        waits = 0

        def requested(self):
            return self.pending

        def checkpoint(self):
            assert releases
            assert observed == [2]
            self.waits += 1
            self.pending = False
            cancelled[0] = True

    pause = PauseProbe()

    def selection(*args, **kwargs):
        result = original_selection(*args, **kwargs)
        observed.append(result["checked"])
        if len(observed) == 1:
            pause.pending = True
        return result

    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(semantic, "semantic_selection", selection)
    status = RefreshStatus(refresh_id="classification-cancel", source_ids=[1], batch_size=2, started_at_ms=0)
    try:
        result = pipeline._semantic_build_stage(
            service.catalog, status, scopes=[1], content_delta=set(), delta_overflow=False,
            encoder_factory=lambda: adapter, manifest_path=MANIFEST, device="auto",
            device_policy="cpu_allowed", cancel_check=lambda: cancelled[0],
            encoder_release=lambda: releases.append(True), pause_control=pause,
        )
        assert result["reason"] == "CANCELLED" and result["checked"] == 2
        assert pause.waits == 1 and not adapter.image_calls
        monkeypatch.setattr(semantic, "semantic_selection", original_selection)
        resumed = pipeline._semantic_build_stage(
            service.catalog, status, scopes=[1], content_delta=set(), delta_overflow=False,
            encoder_factory=lambda: adapter, manifest_path=MANIFEST, device="auto",
            device_policy="cpu_allowed", cancel_check=None,
            encoder_release=lambda: releases.append(True),
        )
        assert resumed["backlog_confirmed"] == 6
        assert len(adapter.image_calls) == 6
    finally:
        service.close()
        env.close()


def test_classification_pause_does_not_keep_preflight_encoder_reference(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import gc
    import weakref

    from photo_search.refresh.state import RefreshStatus

    env = RefreshEnv.build(tmp_path, photos=4, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    cancelled = [False]
    references = []
    original_selection = semantic.semantic_selection

    class PauseProbe:
        pending = False
        def requested(self):
            return self.pending
        def checkpoint(self):
            gc.collect()
            assert references[0]() is None
            self.pending = False
            cancelled[0] = True

    pause = PauseProbe()
    def factory():
        encoder = StubPinnedAdapter()
        references.append(weakref.ref(encoder))
        return encoder
    def selection(*args, **kwargs):
        result = original_selection(*args, **kwargs)
        pause.pending = True
        return result

    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(semantic, "semantic_selection", selection)
    status = RefreshStatus(refresh_id="preflight-release", source_ids=[1], batch_size=2, started_at_ms=0)
    try:
        result = pipeline._semantic_build_stage(
            service.catalog, status, scopes=[1], content_delta=set(), delta_overflow=False,
            encoder_factory=factory, manifest_path=MANIFEST, device="auto", device_policy="cpu_allowed",
            cancel_check=lambda: cancelled[0], encoder_release=lambda: None, pause_control=pause,
        )
        assert result["reason"] == "CANCELLED"
    finally:
        service.close()
        env.close()


def test_taken_time_stage_uses_enqueue_count_without_extra_global_aggregates(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from photo_search.taken_time import service as taken_time

    env = RefreshEnv.build(tmp_path, photos=3, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    counts = []
    original = taken_time.job_counts
    def count(*args, **kwargs):
        counts.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(taken_time, "job_counts", count)
    try:
        assets = {int(row["asset_id"]) for row in service.catalog.read_all("SELECT asset_id FROM assets")}
        first = pipeline._taken_time_stage(service.catalog, assets)
        assert first["new_jobs"] == 3
        assert len(counts) == 2  # queue's own status reads; no before/after aggregate pair
        counts.clear()
        again = pipeline._taken_time_stage(service.catalog, assets)
        assert again["new_jobs"] == 0
        assert len(counts) <= 2
    finally:
        service.close()
        env.close()


def test_encoding_activity_distinguishes_processing_from_confirmed_targets(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from photo_search.refresh.state import RefreshStatus

    env = RefreshEnv.build(tmp_path, photos=3, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    original_activity = RefreshStatus.set_activity
    original_operation = RefreshStatus.set_current_operation
    counting = []

    def operation(status, name):
        before = status.snapshot()["progress_updated_at_ms"]
        original_operation(status, name)
        if name == "counting_backlog":
            current = status.snapshot()
            if current["activity"]["detail"] == "encoding_images":
                counting.append((current["activity"]["current_operation"], before == current["progress_updated_at_ms"]))

    monkeypatch.setattr(RefreshStatus, "set_current_operation", operation)
    snapshots = []
    def activity(status, **kwargs):
        original_activity(status, **kwargs)
        if kwargs.get("detail") == "encoding_images":
            snapshots.append(status.snapshot()["activity"])
    monkeypatch.setattr(RefreshStatus, "set_activity", activity)
    try:
        result = run(env, mode="build", source_ids=[1])
        active = [item for item in snapshots if item.get("work_state") == "processing"]
        processed = [item for item in snapshots if item.get("work_state") == "processed"]
        confirming = [item for item in snapshots if item.get("work_state") == "confirming"]
        complete = [item for item in snapshots if item.get("work_state") == "batch_complete"]
        assert [item["current_task"] for item in active] == [1, 2, 3]
        assert [item["processed"] for item in processed] == [1, 2, 3]
        assert all(item["run_confirmed"] == 0 and item["completed"] == 0 for item in processed)
        assert confirming and confirming[-1]["run_confirmed"] == 0
        assert counting and all(item == ("counting_backlog", True) for item in counting)
        assert "current_operation" not in complete[-1]
        assert complete[-1]["run_confirmed"] == complete[-1]["completed"] == 3
        assert complete[-1]["pending"] == 0 and complete[-1]["failed"] == 0
        assert result["search_ready"] is True
    finally:
        env.close()


def test_daily_refresh_reports_processed_and_confirmed_separately(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from photo_search.refresh.state import RefreshStatus

    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    original_activity = RefreshStatus.set_activity
    snapshots = []
    def activity(status, **kwargs):
        original_activity(status, **kwargs)
        if kwargs.get("detail") == "encoding_images":
            snapshots.append(status.snapshot()["activity"])
    try:
        assert run(env, mode="build", source_ids=[1])["search_ready"] is True
        write_jpeg(env.library / "daily-new.jpg", noise=98)
        monkeypatch.setattr(RefreshStatus, "set_activity", activity)
        result = run(env, mode="refresh", source_ids=[1])
        processed = [item for item in snapshots if item.get("work_state") == "processed"]
        final = [item for item in snapshots if item.get("work_state") == "batch_complete"]
        assert processed[-1]["processed"] == 1 and processed[-1]["run_confirmed"] == 0
        assert final[-1]["run_confirmed"] == 1 and final[-1]["completed"] == 3
        assert result["search_ready"] is True
    finally:
        env.close()


def test_encoding_reports_failed_jobs_without_claiming_confirmation(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from photo_search.refresh.state import RefreshStatus

    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=2, adapter=adapter, manifest=MANIFEST)
    original_activity = RefreshStatus.set_activity
    snapshots = []
    def activity(status, **kwargs):
        original_activity(status, **kwargs)
        if kwargs.get("work_state") == "batch_complete":
            snapshots.append(status.snapshot()["activity"])
    monkeypatch.setattr(adapter, "encode_image", lambda _path: [0.0, 1.0])
    monkeypatch.setattr(RefreshStatus, "set_activity", activity)
    try:
        result = run(env, mode="build", source_ids=[1])
        assert snapshots[-1]["processed"] == 2 and snapshots[-1]["run_confirmed"] == 0
        assert snapshots[-1]["completed"] == 0 and snapshots[-1]["failed"] == 2
        assert result["search_ready"] is False
    finally:
        env.close()


def test_encoding_confirmation_stat_failure_keeps_build_and_marks_partial(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import sqlite3

    from photo_search.catalog.db import Catalog
    from photo_search.refresh.state import RefreshStatus

    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    original_read = Catalog.read_one
    original_activity = RefreshStatus.set_activity
    snapshots = []
    def read(catalog, sql, parameters=()):
        if "FROM json_each(?) t" in sql:
            raise sqlite3.OperationalError("injected statistic failure")
        return original_read(catalog, sql, parameters)
    def activity(status, **kwargs):
        original_activity(status, **kwargs)
        if kwargs.get("work_state") == "batch_complete":
            snapshots.append(status.snapshot()["activity"])
    monkeypatch.setattr(Catalog, "read_one", read)
    monkeypatch.setattr(RefreshStatus, "set_activity", activity)
    try:
        result = run(env, mode="build", source_ids=[1])
        assert result["search_ready"] is True
        assert snapshots[-1]["completed"] == 2
        assert snapshots[-1]["run_confirmed"] == 0
        assert snapshots[-1]["confirmed_incomplete"] is True
    finally:
        env.close()


def test_daily_classification_can_cancel_before_model_loading(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from photo_search.refresh.state import RefreshStatus

    env = RefreshEnv.build(tmp_path, photos=5, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    status = RefreshStatus(refresh_id="daily-cancel", source_ids=[1], batch_size=2, started_at_ms=0)
    original_activity = status.set_activity
    cancelled = [False]
    loaded = []
    def activity(**kwargs):
        original_activity(**kwargs)
        if kwargs.get("detail") == "classifying_images" and kwargs.get("completed", 0) >= 2:
            cancelled[0] = True
    monkeypatch.setattr(status, "set_activity", activity)
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    try:
        result = pipeline._semantic_stage(
            service.catalog, status, content_delta=set(), delta_overflow=False,
            encoder_factory=lambda: loaded.append(True), manifest_path=MANIFEST,
            device="auto", device_policy="cpu_allowed", cancel_check=lambda: cancelled[0],
        )
        assert result["reason"] == "CANCELLED"
        assert status.snapshot()["activity"]["completed"] == 2
        assert loaded == []
        assert service.catalog.read_one("SELECT COUNT(*) AS n FROM jobs WHERE task_type='image_embedding'")["n"] == 0
    finally:
        service.close()
        env.close()


def test_classification_batches_registration_across_selection_pages(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from photo_search.refresh.state import RefreshStatus

    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=12, adapter=adapter, manifest=MANIFEST)
    service = env.factory()
    original = semantic.enqueue_targets
    batches = []
    def enqueue(catalog, targets, **kwargs):
        if "retry_failed" not in kwargs:
            batches.append(len(targets))
        return original(catalog, targets, **kwargs)
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 12)
    monkeypatch.setattr(semantic, "enqueue_targets", enqueue)
    status = RefreshStatus(refresh_id="batch-count", source_ids=[1], batch_size=2, started_at_ms=0)
    try:
        result = pipeline._semantic_build_stage(
            service.catalog, status, scopes=[1], content_delta=set(), delta_overflow=False,
            encoder_factory=lambda: adapter, manifest_path=MANIFEST, device="auto",
            device_policy="cpu_allowed", cancel_check=None,
        )
        assert result["checked"] == result["classified"] == 12
        assert result["pages"] == 6 and batches == [12]
        assert result["backlog_confirmed"] == 12
    finally:
        service.close()
        env.close()


def test_build_reselection_pauses_releases_and_resumes_without_skipping(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from photo_search.refresh.state import RefreshStatus

    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=6, adapter=adapter, manifest=MANIFEST)
    service = env.factory()
    original_activity = RefreshStatus.set_activity
    releases = []
    seen = []

    class PauseProbe:
        pending = False
        waits = 0
        def requested(self):
            return self.pending
        def checkpoint(self):
            assert not service.catalog.connection.in_transaction
            assert releases
            self.pending = False
            self.waits += 1

    pause = PauseProbe()
    def activity(status, **kwargs):
        original_activity(status, **kwargs)
        if kwargs.get("detail") == "rechecking_images" and kwargs["completed"] > 0:
            seen.append(kwargs["completed"])
            if pause.waits == 0:
                pause.pending = True
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(RefreshStatus, "set_activity", activity)
    status = RefreshStatus(refresh_id="reselection-pause", source_ids=[1], batch_size=2, started_at_ms=0)
    try:
        result = pipeline._semantic_build_stage(
            service.catalog, status, scopes=[1], content_delta=set(), delta_overflow=False,
            encoder_factory=lambda: adapter, manifest_path=MANIFEST, device="auto",
            device_policy="cpu_allowed", cancel_check=None,
            encoder_release=lambda: releases.append(True), pause_control=pause,
        )
        assert pause.waits == 1 and seen[:2] == [2, 4]
        assert result["backlog_confirmed"] == 6
        assert len(adapter.image_calls) == 6
    finally:
        service.close()
        env.close()
