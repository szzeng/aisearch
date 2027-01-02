"""P4-BUILD-STABILITY-A2-C: in-memory refresh activity is honest and monotone."""

from __future__ import annotations

from photo_search.refresh.state import RefreshStatus


def test_build_log_is_bounded_and_excludes_private_status(tmp_path):
    status = RefreshStatus(refresh_id="private-id", source_ids=[123456], batch_size=1,
                           started_at_ms=0, mode="build")
    status.start_build_log(tmp_path)
    status.log_stage("scan", "START")
    status.log_stage("scan", "DONE", counts={"sources_failed": 15})
    status.log_stage("semantic", "START")
    for _ in range(15):
        status.note_error(stage="semantic", code="MODEL_UNAVAILABLE",
                          message="private/path.jpg cookie=secret", source_id=123456)
    status.set_stage("semantic", {"state": "FAILED", "code": "bad/path.jpg", "backlog_failed": 2676,
                                  "message": "private person", "blocked": "secret"})
    status.finish(state="PARTIAL_FAILED", elapsed_ms=200)
    log = tmp_path / "runtime" / "build.log"
    text = log.read_text(encoding="utf-8")
    assert text.count("code=MODEL_UNAVAILABLE") == 12
    assert "sources_failed=15" in text
    assert len(status.snapshot()["errors"]) == 15
    assert "semantic FAILED elapsed_ms=" in text and "backlog_failed=2676" in text
    assert "build PARTIAL_FAILED elapsed_ms=" in text
    assert all(word not in text for word in ("123456", "private", "path.jpg", "secret"))
    log.write_bytes(b"x" * (256 * 1024))
    status.start_build_log(tmp_path)
    assert "build START" in log.read_text(encoding="utf-8")
    assert log.with_name("build.log.1").stat().st_size == 256 * 1024


def test_daily_refresh_and_unwritable_diagnostics_do_not_affect_results(tmp_path):
    for mode in ("refresh", "build"):
        status = RefreshStatus(refresh_id="private", source_ids=None, batch_size=1,
                               started_at_ms=0, mode=mode)
        runtime = tmp_path / "runtime"
        if mode == "build":
            runtime.write_text("occupied", encoding="utf-8")
        status.start_build_log(tmp_path)
        status.set_stage("face", {"state": "OK"})
        status.finish(state="COMPLETE", elapsed_ms=10)
        assert status.snapshot()["state"] == "COMPLETE"
        if mode == "refresh":
            assert not runtime.exists()
        else:
            assert runtime.read_text(encoding="utf-8") == "occupied"


def test_activity_tracks_real_counts_and_waiting_does_not_advance_progress_time() -> None:
    moments = iter((1000, 2000, 9000, 10000))
    status = RefreshStatus(
        refresh_id="activity",
        source_ids=[1],
        batch_size=128,
        started_at_ms=1000,
        now_ms=lambda: next(moments),
    )

    status.set_activity(
        phase="semantic",
        detail="encoding_images",
        completed=2,
        total=10,
    )
    status.set_activity(
        phase="semantic",
        detail="encoding_images",
        completed=7,
        total=10,
    )
    waiting = status.snapshot()
    assert waiting["activity"]["completed"] == 7
    assert waiting["activity"]["total"] == 10
    assert waiting["progress_updated_at_ms"] == 2000

    status.set_activity(
        phase="semantic",
        detail="waiting_model",
        completed=7,
        total=10,
        waiting_reason="MODEL_RESOURCE",
        mark_progress=False,
    )
    paused = status.snapshot()
    assert paused["activity"]["waiting_reason"] == "MODEL_RESOURCE"
    assert paused["progress_updated_at_ms"] == 2000
    assert paused["updated_at_ms"] == 9000


def test_activity_counts_never_decrease_or_exceed_known_total() -> None:
    moments = iter((1000, 2000, 3000))
    status = RefreshStatus(
        refresh_id="monotone",
        source_ids=[1],
        batch_size=128,
        started_at_ms=1000,
        now_ms=lambda: next(moments),
    )

    status.set_activity(
        phase="scanning",
        detail="hashing_files",
        completed=8,
        total=10,
        source_index=2,
        source_total=3,
    )
    status.set_activity(
        phase="scanning",
        detail="hashing_files",
        completed=4,
        total=10,
        source_index=2,
        source_total=3,
    )
    snapshot = status.snapshot()
    assert snapshot["activity"]["completed"] == 8
    assert snapshot["activity"]["source_index"] == 2
    assert snapshot["activity"]["source_total"] == 3


def test_each_source_starts_with_its_own_progress_cycle() -> None:
    moments = iter((1000, 2000, 3000))
    status = RefreshStatus(
        refresh_id="multi-source",
        source_ids=[1, 2],
        batch_size=128,
        started_at_ms=1000,
        now_ms=lambda: next(moments),
    )

    status.set_activity(
        phase="scanning",
        detail="hashing_files",
        completed=5,
        total=5,
        source_index=1,
        source_total=2,
        cycle="scan:1",
    )
    status.set_activity(
        phase="scanning",
        detail="hashing_files",
        completed=0,
        total=2,
        source_index=2,
        source_total=2,
        cycle="scan:2",
    )
    snapshot = status.snapshot()
    assert snapshot["activity"]["completed"] == 0
    assert snapshot["activity"]["total"] == 2
    assert snapshot["activity"]["source_index"] == 2


def test_source_identity_is_replaced_and_cleared_between_stages() -> None:
    status = RefreshStatus(refresh_id="source", source_ids=None, batch_size=2, started_at_ms=1)
    status.set_activity(phase="scanning", detail="preparing_scan", source_id=5, source_index=1, source_total=2)
    assert status.snapshot()["activity"]["source_id"] == 5
    status.set_activity(phase="scanning", detail="preparing_scan", source_id=9, source_index=2, source_total=2)
    assert status.snapshot()["activity"]["source_id"] == 9
    status.set_activity(phase="enrichment", detail="processing_images")
    assert "source_id" not in status.snapshot()["activity"]


def test_classification_rate_uses_actual_increment_and_resets_on_pause_and_stage_change() -> None:
    moments = iter((1000, 3000, 4000, 9000, 11000, 13000))
    status = RefreshStatus(refresh_id="rate", source_ids=[1], batch_size=2, started_at_ms=1,
                           now_ms=lambda: next(moments))
    def update(count: int, detail: str = "classifying_images") -> None:
        status.set_activity(phase="semantic", detail=detail, completed=count,
                            rate_count=count, cycle="build")
    update(0)
    update(4)
    assert status.snapshot()["activity"]["rate_per_second"] == 2
    assert status.snapshot()["activity"]["started_at_ms"] == 1000
    status.reset_activity_rate()
    assert "rate_per_second" not in status.snapshot()["activity"]
    update(4)
    update(6)
    assert status.snapshot()["activity"]["rate_per_second"] == 0.4
    update(10, detail="other")
    assert "rate_per_second" not in status.snapshot()["activity"]
    assert status.snapshot()["activity"]["started_at_ms"] == 11000


def test_scope_progress_only_counts_finished_pages(monkeypatch) -> None:
    from photo_search.refresh import pipeline

    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "_scoped_asset_page",
                        lambda _catalog, *, source_id, after_asset_id, limit:
                            [1, 2] if after_asset_id == 0 else [3])
    observed = []
    def runner(page):
        return {"state": "FAILED" if 3 in page else "OK"}
    result = pipeline._drain_scope(object(), scopes=[1], runner=runner, cancel_check=None,
                                   progress_callback=observed.append)
    assert observed == [2]
    assert result["state"] == "FAILED"


def test_classification_history_does_not_move_progress_clock_or_create_rate():
    clock = [1000]
    status = RefreshStatus(refresh_id="cp", source_ids=[1], batch_size=2, started_at_ms=1,
                           mode="build", now_ms=lambda: clock[0])
    payload = {"checked_total": 12000, "checked_this_run": 0, "checked_saved": 12000}
    status.set_activity(phase="semantic", detail="classifying_images", completed=0,
                        cycle="scope-1", rate_count=0, classification_progress=payload,
                        mark_progress=False)
    assert status.snapshot()["progress_updated_at_ms"] is None
    assert "rate_per_second" not in status.snapshot()["activity"]
    clock[0] = 3000
    status.set_activity(phase="semantic", detail="classifying_images", completed=4,
                        cycle="scope-1", rate_count=4, classification_progress=payload)
    assert status.snapshot()["activity"]["rate_per_second"] == 2
    assert status.snapshot()["progress_updated_at_ms"] == 3000
    clock[0] = 6000
    status.set_activity(phase="semantic", detail="classifying_images", completed=4,
                        cycle="scope-1", rate_count=4, classification_progress=payload)
    assert status.snapshot()["progress_updated_at_ms"] == 3000
    status.reset_activity_rate()
    clock[0] = 9000
    status.set_activity(phase="semantic", detail="classifying_images", completed=4,
                        cycle="scope-1", rate_count=4, classification_progress=payload)
    assert "rate_per_second" not in status.snapshot()["activity"]
    assert status.snapshot()["progress_updated_at_ms"] == 3000


def test_classification_progress_is_scoped_to_build_classification_only():
    status = RefreshStatus(refresh_id="scope", source_ids=[1], batch_size=2, started_at_ms=1)
    status.set_activity(phase="semantic", detail="classifying_images", completed=1,
                        classification_progress={"checked_total": 99})
    assert "classification_progress" not in status.snapshot()["activity"]
    status = RefreshStatus(refresh_id="scope", source_ids=[1], batch_size=2, started_at_ms=1, mode="build")
    status.set_activity(phase="face", detail="processing_faces", completed=1, current_task=2,
                        classification_progress={"checked_total": 99})
    activity = status.snapshot()["activity"]
    assert "classification_progress" not in activity and activity["current_task"] == 2
