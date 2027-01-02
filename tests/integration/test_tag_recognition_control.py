from __future__ import annotations

import pytest

from photo_search.catalog.db import Catalog
from photo_search.tags import TagConflict, recognition
from photo_search.tags.runs import Rule

from .test_auto_tags_runs import SPACE, finish, runner, seed

RULE = Rule("T099", ("one",), 0.75)


def command(catalog, action, request, *, batch_id=None, state=None):
    state = state or recognition.status(catalog)
    return recognition.control(
        catalog,
        library_id=state["library_id"],
        revision=state["revision"],
        request_id=request,
        action=action,
        batch_id=batch_id,
    )


def test_empty_rules_and_disabled_feature(tmp_path, monkeypatch):
    identity, _ = seed(tmp_path / "data")
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        statements = []
        catalog.connection.set_trace_callback(statements.append)
        try:
            state = recognition.status(catalog)
        finally:
            catalog.connection.set_trace_callback(None)
        sql = " ".join(statements).lower()
        assert "tag_runs" in sql
        assert not any(
            table in sql
            for table in ("assets", "index_entries", "file_locations", "asset_tags", "tag_coverage")
        )
        assert state["indexed"] and state["approved_count"] == 0
        assert state["actions"] == ["enable_trial"] and not state["enabled"]
        with pytest.raises(TagConflict):
            command(catalog, "start", "empty", state=state)
        with pytest.raises(TagConflict):
            recognition.control(
                catalog,
                library_id="other",
                revision=state["revision"],
                request_id="wrong",
                action="start",
            )
        monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
        with pytest.raises(TagConflict):
            recognition.status(catalog)
        with pytest.raises(TagConflict):
            recognition.control(
                catalog,
                library_id=identity,
                revision=state["revision"],
                request_id="disabled",
                action="start",
            )


def test_run_controls_replay_and_late_requests(tmp_path, monkeypatch):
    identity, _ = seed(tmp_path / "data")
    monkeypatch.setattr(recognition, "approved_rules", lambda space, db: (RULE,))
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        initial = recognition.status(catalog)
        assert command(catalog, "start", "start", state=initial) == {"ok": True}
        assert command(catalog, "start", "start", state=initial) == {"ok": True}
        state = recognition.status(catalog)
        batch = state["run"]["batch_id"]
        assert recognition.can_drive(catalog.connection, batch)
        with pytest.raises(TagConflict):
            command(catalog, "pause", "start", batch_id=batch, state=state)
        command(catalog, "pause", "pause", batch_id=batch, state=state)
        paused = recognition.status(catalog)
        command(catalog, "resume", "resume", batch_id=batch, state=paused)
        with pytest.raises(TagConflict):
            command(catalog, "pause", "late", batch_id=batch, state=state)
        monkeypatch.setattr(recognition, "approved_rules", lambda space, db: ())
        assert not recognition.can_drive(catalog.connection, batch)
        state = recognition.status(catalog)
        assert "pause" in state["actions"] and "cancel" in state["actions"]
        command(catalog, "pause", "safe-pause", batch_id=batch, state=state)
        state = recognition.status(catalog)
        assert "resume" not in state["actions"]
        command(catalog, "cancel", "cancel", batch_id=batch, state=state)
        assert not recognition.status(catalog)["run"]


def test_published_rules_gate_incremental_and_disable(tmp_path, monkeypatch):
    identity, _ = seed(tmp_path / "data")
    monkeypatch.setattr(recognition, "approved_rules", lambda space, db: (RULE,))
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        assert "enable" not in recognition.status(catalog)["actions"]
        job = runner(catalog, identity)
        batch = job.start(SPACE, [RULE])
        assert finish(job, batch)["state"] == "PUBLISHED"
        state = recognition.status(catalog)
        assert state["published_count"] == 1 and "enable" in state["actions"]
        command(catalog, "enable", "enable", state=state)
        command(catalog, "pause_incremental", "inc-pause")
        monkeypatch.setattr(recognition, "approved_rules", lambda space, db: ())
        state = recognition.status(catalog)
        assert "resume_incremental" not in state["actions"]
        assert "retry_incremental" not in state["actions"]
        command(catalog, "disable", "disable", state=state)
        assert not recognition.status(catalog)["enabled"]


def test_mismatched_publication_never_enables_and_rollback(tmp_path, monkeypatch):
    identity, _ = seed(tmp_path / "data")
    monkeypatch.setattr(recognition, "approved_rules", lambda space, db: (RULE,))
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        job = runner(catalog, identity)
        batch = job.start(SPACE, [Rule("T099", ("different",), 0.75)])
        assert finish(job, batch)["state"] == "PUBLISHED"
        state = recognition.status(catalog)
        assert "enable" not in state["actions"] and "start" in state["actions"]
        assert "不一致" in state["reason"]
        with catalog.write() as db:
            db.execute("""CREATE TRIGGER fail_request BEFORE INSERT ON tag_requests
                       BEGIN SELECT RAISE(ABORT, 'injected'); END""")
        with pytest.raises(Exception, match="injected"):
            command(catalog, "start", "rollback", state=state)
        assert recognition.status(catalog)["run"] is None
        assert (
            catalog.read_one("SELECT COUNT(*) FROM tag_requests WHERE request_id='rollback'")[0]
            == 0
        )


def test_running_progress_does_not_stale_control_revision(tmp_path, monkeypatch):
    seed(tmp_path / "data")
    monkeypatch.setattr(recognition, "approved_rules", lambda space, db: (RULE,))
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        command(catalog, "start", "start")
        state = recognition.status(catalog)
        batch = state["run"]["batch_id"]
        with catalog.write() as db:
            db.execute(
                "UPDATE tag_runs SET state='RUNNING',lease_token='x',lease_until=100,processed=1 WHERE batch_id=?",
                (batch,),
            )
        assert recognition.status(catalog)["revision"] == state["revision"]
        command(catalog, "pause", "pause", batch_id=batch, state=state)


def test_drive_requires_current_space_and_recipe(tmp_path, monkeypatch):
    seed(tmp_path / "data")
    monkeypatch.setattr(recognition, "approved_rules", lambda space, db: (RULE,))
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        command(catalog, "start", "start")
        batch = recognition.status(catalog)["run"]["batch_id"]
        assert recognition.can_drive(catalog.connection, batch)
        monkeypatch.setattr(
            recognition, "approved_rules", lambda space, db: (Rule("T099", ("changed",), 0.75),)
        )
        assert not recognition.can_drive(catalog.connection, batch)
        assert "任务规则" in recognition.status(catalog)["reason"]
        with catalog.write() as db:
            db.execute("UPDATE index_generations SET is_active=0 WHERE generation_id='gen'")
        assert not recognition.can_drive(catalog.connection, batch)
        assert "索引" in recognition.status(catalog)["reason"]


def test_rebuild_retry_cancel_keeps_publication_and_retry_clears_error(tmp_path, monkeypatch):
    identity, _ = seed(tmp_path / "data")
    monkeypatch.setattr(recognition, "approved_rules", lambda space, db: (RULE,))
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        job = runner(catalog, identity)
        original = job.start(SPACE, [RULE])
        assert finish(job, original)["state"] == "PUBLISHED"
        command(catalog, "rebuild", "replace")
        batch = recognition.status(catalog)["run"]["batch_id"]
        assert batch != original
        with catalog.write() as db:
            db.execute("UPDATE tag_runs SET state='BLOCKED' WHERE batch_id=?", (batch,))
        command(catalog, "retry", "retry", batch_id=batch)
        assert recognition.status(catalog)["run"]["state"] == "READY"
        command(catalog, "cancel", "cancel", batch_id=batch)
        assert (
            catalog.read_one(
                "SELECT published_batch_id FROM tag_rules WHERE published_batch_id=?", (original,)
            )[0]
            == original
        )
        command(catalog, "enable", "enable")
        with catalog.write() as db:
            db.execute(
                "INSERT OR REPLACE INTO tag_incremental_queue SELECT asset_id,'old',1,2,5000,'error' FROM assets LIMIT 1"
            )
        assert "retry_incremental" in recognition.status(catalog)["actions"]
        command(catalog, "retry_incremental", "retry-inc")
        assert "retry_incremental" not in recognition.status(catalog)["actions"]
        assert (
            catalog.read_one(
                "SELECT COUNT(*) FROM tag_incremental_queue WHERE token!='old' AND attempts=0 AND error IS NULL"
            )[0]
            > 0
        )
