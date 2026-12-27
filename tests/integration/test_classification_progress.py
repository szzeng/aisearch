"""Classification progress projects persisted and in-flight work without changing it."""

from __future__ import annotations

import pytest

from integration.test_p4_02y_library_refresh import MANIFEST, RefreshEnv, StubPinnedAdapter
from photo_search.indexing import semantic
from photo_search.refresh import classification_checkpoint, pipeline
from photo_search.refresh.state import RefreshStatus


class CapturingStatus(RefreshStatus):
    def __init__(self, sources=(1,), *, now_ms=None):
        super().__init__(
            refresh_id="progress",
            source_ids=list(sources),
            batch_size=2,
            started_at_ms=1,
            mode="build",
            now_ms=now_ms,
        )
        self.activities = []

    def set_activity(self, **kwargs):
        super().set_activity(**kwargs)
        activity = self.snapshot()["activity"]
        if activity and "classification_progress" in activity:
            self.activities.append(activity)


def execute(catalog, adapter, status, scopes=(1,), **kwargs):
    return pipeline._semantic_build_stage(
        catalog,
        status,
        scopes=list(scopes),
        content_delta=set(),
        delta_overflow=False,
        encoder_factory=lambda: adapter,
        manifest_path=MANIFEST,
        device="auto",
        device_policy="cpu_allowed",
        cancel_check=None,
        **kwargs,
    )


def test_checkpoint_restart_counts_and_saved_commit_boundaries(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=6, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 1)
    try:
        first = CapturingStatus()
        assert execute(service.catalog, env.adapter, first)["reason"] == "CLASSIFICATION_INCOMPLETE"
        assert any(a["classification_progress"]["checked_saved"] == 2 for a in first.activities)
        service.close()
        service = env.factory()
        monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 100)
        second = CapturingStatus()
        report = execute(service.catalog, env.adapter, second)
        values = [a["classification_progress"] for a in second.activities]
        assert (
            values[0]["checked_total"],
            values[0]["checked_this_run"],
            values[0]["checked_saved"],
        ) == (2, 0, 2)
        assert values[0]["resumed"] is True
        assert any(
            (
                v["checked_total"],
                v["checked_this_run"],
                v["checked_saved"],
                v["pending_registration"],
            )
            == (4, 2, 2, 2)
            for v in values
        )
        assert any(
            (v["checked_total"], v["checked_saved"], v["registered_total"]) == (4, 2, 4)
            for v in values
        )
        assert any((v["checked_total"], v["checked_saved"]) == (4, 4) for v in values)
        assert values[-1]["checked_total"] == values[-1]["checked_saved"] == 6
        assert report["checked"] == 4 and report["classified"] == 4
    finally:
        service.close()
        env.close()


def test_registration_and_cas_failure_do_not_publish_false_saved_progress(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    calls = []

    def rejected(*args, **kwargs):
        calls.append(True)
        return None

    monkeypatch.setattr(classification_checkpoint, "commit", rejected)
    try:
        status = CapturingStatus()
        result = execute(service.catalog, env.adapter, status)
        assert result["reason"] == "CLASSIFICATION_INCOMPLETE"
        assert result["classification_invalidated"] is True
        values = [a["classification_progress"] for a in status.activities]
        assert any(v.get("registered_total") == 2 and v.get("checked_saved") == 0 for v in values)
        assert values[-1] == {"invalidated": True}
        assert len(calls) == 1
        assert classification_checkpoint.summary(service.catalog.connection, 1)["checked"] == 0
    finally:
        service.close()
        env.close()


def test_enqueue_failure_does_not_count_registration_or_save(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)

    def failure(*args, **kwargs):
        raise RuntimeError("enqueue fault")

    monkeypatch.setattr(semantic, "enqueue_targets", failure)
    try:
        status = CapturingStatus()
        with pytest.raises(RuntimeError, match="enqueue fault"):
            execute(service.catalog, env.adapter, status)
        last = status.activities[-1]["classification_progress"]
        assert last["registered_total"] == last["checked_saved"] == 0
        assert last["pending_registration"] == 2
    finally:
        service.close()
        env.close()


def test_checked_excluded_and_scope_cycle_do_not_merge(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=4, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 4)
    monkeypatch.setattr(semantic, "image_eligibility", lambda path: (False, "UNSUPPORTED"))
    try:
        status = CapturingStatus()
        report = execute(service.catalog, env.adapter, status)
        progress = [a["classification_progress"] for a in status.activities]
        assert progress[-1]["checked_total"] == progress[-1]["excluded_total"] == 4
        assert progress[-1]["registered_total"] == progress[-1]["pending_registration"] == 0
        assert report["classification_excluded"] == 4
    finally:
        service.close()
        env.close()


def test_recheck_uses_reset_counts_and_marks_reason(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=4, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 1)
    try:
        first = CapturingStatus()
        execute(service.catalog, env.adapter, first)
        with service.catalog.write() as conn:
            classification_checkpoint.invalidate(conn, 1, 2, now_ms=service.catalog.now_ms())
        second = CapturingStatus()
        execute(service.catalog, env.adapter, second)
        value = second.activities[0]["classification_progress"]
        assert value["recheck_required"] is True and value["resumed"] is False
        assert value["checked_total"] == value["checked_saved"] == 0
    finally:
        service.close()
        env.close()


def test_multiple_scopes_use_independent_checkpoints_and_rate_cycles(tmp_path, monkeypatch):
    from conftest import write_jpeg

    env = RefreshEnv.build(tmp_path, photos=6, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    try:
        other = tmp_path / "second-library"
        for index in range(6):
            write_jpeg(other / f"other-{index}.jpg", noise=index + 100)
        second_id = int(
            service.register_source(display_name="second", root_path=other)["source_id"]
        )
        service.run_scan(second_id)
        monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 1)
        execute(service.catalog, env.adapter, CapturingStatus(), scopes=(1,))
        monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 2)
        execute(service.catalog, env.adapter, CapturingStatus(), scopes=(second_id,))
        monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 100)
        status = CapturingStatus(sources=(1, second_id))
        report = execute(service.catalog, env.adapter, status, scopes=(1, second_id))
        first = next(a for a in status.activities if a.get("source_id") == 1)
        second = next(a for a in status.activities if a.get("source_id") == second_id)
        assert first["classification_progress"]["checked_saved"] == 2
        assert second["classification_progress"]["checked_saved"] == 4
        assert second["classification_progress"]["checked_this_run"] == 0
        assert (first["source_index"], second["source_index"], second["source_total"]) == (1, 2, 2)
        assert first["cycle"] != second["cycle"]
        assert "rate_per_second" not in second
        assert report["checked"] == 6
    finally:
        service.close()
        env.close()


def test_commit_exception_marks_saved_progress_unavailable(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)

    def failure(*args, **kwargs):
        raise RuntimeError("commit fault")

    monkeypatch.setattr(classification_checkpoint, "commit", failure)
    try:
        status = CapturingStatus()
        with pytest.raises(RuntimeError, match="commit fault"):
            execute(service.catalog, env.adapter, status)
        assert status.activities[-1]["classification_progress"] == {
            "invalidated": True,
            "save_failed": True,
        }
        assert "rate_per_second" not in status.activities[-1]
        assert classification_checkpoint.summary(service.catalog.connection, 1)["checked"] == 0
    finally:
        service.close()
        env.close()


def test_global_resume_uses_only_global_checkpoint(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=6, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 1)
    try:
        execute(service.catalog, env.adapter, CapturingStatus(), scopes=(None,))
        assert classification_checkpoint.summary(service.catalog.connection, None)["checked"] == 2
        assert (
            classification_checkpoint.summary(service.catalog.connection, 1)["state"]
            == "NOT_STARTED"
        )
        status = CapturingStatus()
        execute(service.catalog, env.adapter, status, scopes=(None,))
        first = status.activities[0]["classification_progress"]
        assert first["checked_total"] == first["checked_saved"] == 2
        assert first["checked_this_run"] == 0 and first["resumed"] is True
        assert "source_id" not in status.activities[0]
    finally:
        service.close()
        env.close()


def test_registered_count_uses_successful_job_ids_not_selected_targets(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    original = semantic.enqueue_targets
    calls = []

    def fewer(catalog, targets, **kwargs):
        calls.append(True)
        return original(catalog, targets[:1] if len(calls) == 1 else targets, **kwargs)

    monkeypatch.setattr(semantic, "enqueue_targets", fewer)
    try:
        status = CapturingStatus()
        execute(service.catalog, env.adapter, status)
        values = [a["classification_progress"] for a in status.activities]
        assert any(
            v.get("checked_total") == 2
            and v.get("registered_total") == 1
            and v.get("checked_saved") == 2
            for v in values
        )
        assert not any(v.get("registered_total", 0) > 1 for v in values)
    finally:
        service.close()
        env.close()


def test_partial_page_cancel_never_claims_saved_candidates(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=4, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 4)
    cancelled = [False]
    calls = []
    original = semantic.image_eligibility

    def eligibility(path):
        calls.append(True)
        result = original(path)
        if len(calls) == 2:
            cancelled[0] = True
        return result

    monkeypatch.setattr(semantic, "image_eligibility", eligibility)
    status = CapturingStatus()
    try:
        result = pipeline._semantic_build_stage(
            service.catalog,
            status,
            scopes=[1],
            content_delta=set(),
            delta_overflow=False,
            encoder_factory=lambda: env.adapter,
            manifest_path=MANIFEST,
            device="auto",
            device_policy="cpu_allowed",
            cancel_check=lambda: cancelled[0],
        )
        assert result["reason"] == "CANCELLED"
        value = status.activities[-1]["classification_progress"]
        assert value["checked_total"] == 1 and value["checked_saved"] == 0
        assert value["pending_registration"] == 1 and value["registered_total"] == 0
        assert classification_checkpoint.summary(service.catalog.connection, 1)["checked"] == 0
    finally:
        service.close()
        env.close()


def test_pause_then_cancel_preserves_only_committed_checkpoint(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=4, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 4)
    cancelled = [False]

    class Pause:
        pending = False

        def requested(self):
            return self.pending

        def checkpoint(self):
            self.pending = False
            cancelled[0] = True

    pause = Pause()
    original = semantic.semantic_selection

    def selection(*args, **kwargs):
        result = original(*args, **kwargs)
        pause.pending = True
        return result

    monkeypatch.setattr(semantic, "semantic_selection", selection)
    try:
        status = CapturingStatus()
        result = pipeline._semantic_build_stage(
            service.catalog,
            status,
            scopes=[1],
            content_delta=set(),
            delta_overflow=False,
            encoder_factory=lambda: env.adapter,
            manifest_path=MANIFEST,
            device="auto",
            device_policy="cpu_allowed",
            cancel_check=lambda: cancelled[0],
            pause_control=pause,
        )
        assert result["reason"] == "CANCELLED"
        value = status.activities[-1]["classification_progress"]
        assert value["checked_total"] == 2 and value["checked_saved"] == 0
        assert value["registered_total"] == 2 and value["pending_registration"] == 0
        assert classification_checkpoint.summary(service.catalog.connection, 1)["checked"] == 0
    finally:
        service.close()
        env.close()


def test_global_scope_counts_shared_asset_once_and_ignores_source_checkpoint(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    try:
        other = tmp_path / "shared"
        other.mkdir()
        (other / "shared.jpg").write_bytes((env.library / "photo-000.jpg").read_bytes())
        second = int(service.register_source(display_name="shared", root_path=other)["source_id"])
        service.run_scan(second)
        monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 1)
        monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 1)
        execute(service.catalog, env.adapter, CapturingStatus(), scopes=(1,))
        monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
        monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 100)
        status = CapturingStatus()
        result = execute(service.catalog, env.adapter, status, scopes=(None,))
        first = status.activities[0]["classification_progress"]
        assert first["checked_saved"] == 0 and first["resumed"] is False
        assert status.activities[-1]["classification_progress"]["checked_total"] == 2
        assert result["checked"] == 2
    finally:
        service.close()
        env.close()


def test_global_scope_changed_before_classification_reports_invalidated(tmp_path):
    env = RefreshEnv.build(tmp_path, photos=1, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    try:
        old_fingerprint = classification_checkpoint.identity(
            service.catalog.connection, None, "", "", ""
        )["root_fingerprint"]
        other = tmp_path / "new-root"
        other.mkdir()
        service.register_source(display_name="new", root_path=other)
        status = CapturingStatus()
        result = execute(
            service.catalog,
            env.adapter,
            status,
            scopes=(None,),
            global_root_fingerprint=old_fingerprint,
        )
        assert result["reason"] == "CLASSIFICATION_INCOMPLETE"
        assert status.activities[-1]["classification_progress"] == {"invalidated": True}
        assert "rate_per_second" not in status.activities[-1]
    finally:
        service.close()
        env.close()


def test_progress_publications_issue_no_sql(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=4, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 4)
    events = []
    in_publication = [False]

    class TracedStatus(CapturingStatus):
        def set_activity(self, **kwargs):
            in_publication[0] = True
            try:
                super().set_activity(**kwargs)
            finally:
                in_publication[0] = False

    service.catalog.connection.set_trace_callback(
        lambda sql: events.append(sql) if in_publication[0] else None
    )
    try:
        status = TracedStatus()
        execute(service.catalog, env.adapter, status)
        assert status.activities and events == []
    finally:
        service.catalog.connection.set_trace_callback(None)
        service.close()
        env.close()


def test_cas_rejection_remains_visible_after_full_refresh_finishes(tmp_path, monkeypatch):
    from integration.test_p4_02y_i_source_build import run

    env = RefreshEnv.build(tmp_path, photos=2, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    monkeypatch.setattr(classification_checkpoint, "commit", lambda *args, **kwargs: None)
    try:
        status = run(env, mode="build", source_ids=[1])
        assert status["running"] is False
        assert status["stages"]["semantic"]["reason"] == "CLASSIFICATION_INCOMPLETE"
        assert status["stages"]["semantic"]["classification_invalidated"] is True
        assert status["activity"]["detail"] == "final_checks"
    finally:
        env.close()
