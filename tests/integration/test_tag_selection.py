import sqlite3
from contextlib import closing

import pytest

from photo_search.api.errors import ApiError
from photo_search.catalog.db import Catalog
from photo_search.tags import TagConflict, decide, members, recognition
from photo_search.tags.incremental import IncrementalRunner
from photo_search.tags.runs import TagRunner
from photo_search.tags.search import resolve
from tests.integration.test_auto_tags_incremental import drain
from tests.integration.test_auto_tags_runs import finish, seed, tag_id
from tests.integration.test_tag_personal_trial import SPACE, Encoder, evening


def command(cat, action, request, *, state=None, **kwargs):
    state = state or recognition.status(cat)
    return recognition.control(
        cat,
        library_id=state["library_id"],
        revision=state["revision"],
        request_id=request,
        action=action,
        **kwargs,
    )


def test_trial_switch_pauses_inflight_work_and_isolated_per_library(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_TRIAL", "1")
    first, other = tmp_path / "first", tmp_path / "other"
    identity, _ = seed(first, space=SPACE)
    seed(other, space=SPACE)
    with Catalog.open(data_root=first) as cat:
        with cat.write() as db:
            evening(db)
        command(cat, "select", "choose", selected_keys=["T161"])
        command(cat, "start", "start")
        initial = recognition.status(cat)
        with closing(TagRunner(cat, identity, encoder_factory=Encoder)) as job:
            assert finish(job, initial["run"]["batch_id"])["state"] == "PUBLISHED"
            command(cat, "enable", "daily")
            command(cat, "rebuild", "rebuild")
            running = recognition.status(cat)
            batch = running["run"]["batch_id"]
            with cat.write() as db:
                db.execute(
                    "UPDATE tag_runs SET state='RUNNING',lease_token='work',lease_until=9999999999999 "
                    "WHERE batch_id=?",
                    (batch,),
                )
                db.execute(
                    "UPDATE tag_incremental_state SET lease_token='day',lease_until=9999999999999"
                )
            command(cat, "disable_trial", "off", state=running)
            stopped = recognition.status(cat)
            assert (stopped["trial_enabled"], stopped["enabled"]) == (False, False)
            assert stopped["run"]["state"] == "PAUSED" and "resume" not in stopped["actions"]
            assert not recognition.can_drive(cat.connection, batch)
            assert (
                cat.read_one("SELECT lease_token FROM tag_runs WHERE batch_id=?", (batch,))[0]
                is None
            )
            assert cat.read_one("SELECT lease_token FROM tag_incremental_state")[0] is None
            assert members(cat.connection, identity, tag_id(cat, "T161")) == [1, 2]
            command(cat, "disable_trial", "off", state=running)
    with Catalog.open(data_root=other) as cat:
        assert recognition.status(cat)["trial_enabled"]
        with pytest.raises(TagConflict, match="wrong library"):
            command(cat, "enable_trial", "cross-library", state=stopped)
    with Catalog.open(data_root=first) as cat:
        assert not recognition.status(cat)["trial_enabled"]
        monkeypatch.delenv("PHOTO_SEARCH_TAGS_TRIAL", raising=False)
        command(cat, "enable_trial", "on")
        resumed = recognition.status(cat)
        assert resumed["trial_enabled"] and not resumed["enabled"]
        assert resumed["run"]["state"] == "PAUSED" and "resume" in resumed["actions"]
        command(cat, "disable_trial", "off", state=running)
        assert recognition.status(cat) == resumed
        with pytest.raises(TagConflict, match="state changed"):
            command(cat, "disable_trial", "old-revision", state=running)


def test_four_trial_themes_publish_with_one_unindexed_photo(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_TRIAL", "1")
    identity, _ = seed(tmp_path, space=SPACE)
    with Catalog.open(data_root=tmp_path) as cat:
        with cat.write() as db:
            evening(db)
            db.execute("DELETE FROM index_entries WHERE asset_id=3")
        keys = ["T036", "T121", "T083", "T161"]
        command(cat, "select", "scope", selected_keys=keys)
        command(cat, "start", "start")
        batch = recognition.status(cat)["run"]["batch_id"]
        with closing(TagRunner(cat, identity, encoder_factory=Encoder)) as job:
            run = finish(job, batch)
        assert (run["state"], run["processed"], run["missing"], run["failed"]) == (
            "PUBLISHED",
            3,
            1,
            0,
        )
        after = recognition.status(cat)
        assert not after["enabled"] and after["run"] is None
        assert {i["key"] for i in after["selection"]["items"] if i["published"]} == set(keys)
        assert members(cat.connection, identity, tag_id(cat, "T161")) == [1, 2]


def test_selection_validation_replay_and_rollback(tmp_path, monkeypatch):
    seed(tmp_path, space=SPACE)
    monkeypatch.delenv("PHOTO_SEARCH_TAGS_TRIAL", raising=False)
    with Catalog.open(data_root=tmp_path) as cat:
        state = recognition.status(cat)
        items = state["selection"]["items"]
        assert len(items) == 66 and sum(x["available"] for x in items) == 56
        assert sum(x["selected"] for x in items) == 56
        assert next(x for x in items if x["key"] == "T161")["selected"]
        for value in (None, "T161", ["T161", "T161"], ["T032"], ["unknown"], [1]):
            with pytest.raises(ValueError):
                command(cat, "select", "bad", state=state, selected_keys=value)
        command(cat, "select", "empty", state=state, selected_keys=[])
        command(cat, "select", "empty", state=state, selected_keys=[])
        with pytest.raises(TagConflict):
            command(cat, "select", "empty", state=state, selected_keys=["T161"])
        with pytest.raises(TagConflict):
            command(cat, "select", "stale", state=state, selected_keys=["T161"])
        assert not any(x["selected"] for x in recognition.status(cat)["selection"]["items"])
        with cat.write() as db:
            db.execute(
                "CREATE TRIGGER fail_selection BEFORE INSERT ON tag_requests BEGIN SELECT RAISE(ABORT,'injected'); END"
            )
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            command(cat, "select", "rollback", selected_keys=["T161"])
        assert not any(x["selected"] for x in recognition.status(cat)["selection"]["items"])
        assert "选择" in recognition.status(cat)["reason"]


def test_selection_is_local_and_never_reads_photo_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_TRIAL", "1")
    root = tmp_path / "first"
    seed(root, space=SPACE)
    seed(tmp_path / "other", space=SPACE)
    reads = set()

    def record_reads(action, table, column, database, source):
        if action == sqlite3.SQLITE_READ:
            reads.add(table)
        return sqlite3.SQLITE_OK

    with Catalog.open(data_root=root) as cat:
        cat.connection.set_authorizer(record_reads)
        try:
            command(cat, "select", "save", selected_keys=["T161"])
            saved = recognition.status(cat)
        finally:
            cat.connection.set_authorizer(None)
        assert saved["approved_count"] == 1
        assert "tags" in reads
        assert not reads.intersection(
            {"assets", "artifacts", "asset_tags", "tag_coverage", "faces"}
        )
    with Catalog.open(data_root=tmp_path / "other") as other:
        with pytest.raises(TagConflict, match="wrong library"):
            command(other, "select", "cross", state=saved, selected_keys=[])
        assert recognition.status(other)["approved_count"] == 56


def test_corrupt_selection_and_unfiltered_rule_guard(tmp_path, monkeypatch):
    seed(tmp_path, space=SPACE)
    with Catalog.open(data_root=tmp_path) as cat:
        with cat.write() as db:
            db.execute("INSERT INTO metadata VALUES('tag_trial_selected_keys', '[\"T032\"]')")
        with pytest.raises(TagConflict, match="invalid trial selection"):
            recognition.status(cat)
        with cat.write() as db:
            db.execute("DELETE FROM metadata WHERE key='tag_trial_selected_keys'")
        monkeypatch.setattr(recognition, "approved_rules", lambda space, db: [])
        assert recognition.status(cat)["approved_count"] == 0
        with pytest.raises(TagConflict, match="invalid approved rules"):
            recognition._selected_rules(cat.connection, SPACE)


def test_subset_publication_disable_reselect_and_daily(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_TRIAL", "1")
    identity, _ = seed(tmp_path, space=SPACE)
    with Catalog.open(data_root=tmp_path) as cat:
        with cat.write() as db:
            evening(db)
        command(cat, "select", "choose", selected_keys=["T161", "T036"])
        assert recognition.status(cat)["approved_count"] == 2
        command(cat, "start", "start")
        state = recognition.status(cat)
        batch = state["run"]["batch_id"]
        assert not state["selection"]["editable"]
        with pytest.raises(TagConflict):
            command(cat, "select", "during", state=state, selected_keys=[])
        with closing(TagRunner(cat, identity, encoder_factory=Encoder)) as job:
            assert finish(job, batch)["state"] == "PUBLISHED"
        beauty, sunset = tag_id(cat, "T161"), tag_id(cat, "T036")
        assert recognition.status(cat)["published_count"] == 2
        assert members(cat.connection, identity, beauty) == [1, 2]
        decide(
            cat,
            identity,
            request_id="manual",
            tag_id=beauty,
            asset_ids=[3],
            action="INCLUDE",
            expected_version=cat.read_one(
                "SELECT member_version FROM tags WHERE tag_id=?", (beauty,)
            )[0],
        )
        command(cat, "enable", "enable")
        assert recognition.incremental_allowed(cat.connection)
        with closing(IncrementalRunner(cat, should_yield=lambda: False)) as daily:
            drain(daily)
        with cat.write() as db:
            db.execute(
                "UPDATE tag_incremental_state SET lease_token='inflight', lease_until=9999999999"
            )
        command(cat, "select", "same", selected_keys=["T036", "T161"])
        assert cat.read_one("SELECT enabled,lease_token FROM tag_incremental_state")[:] == (
            1,
            "inflight",
        )
        query = {"library_id": identity, "fixed_id": beauty}
        before = resolve(cat.connection, query)[2]["fingerprint"]
        with cat.write() as db:
            db.execute("""CREATE TRIGGER fail_save BEFORE INSERT ON tag_requests
                          BEGIN SELECT RAISE(ABORT,'injected'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            command(cat, "select", "remove", selected_keys=["T036"])
        assert cat.read_one("SELECT enabled,lease_token FROM tag_incremental_state")[:] == (
            1,
            "inflight",
        )
        assert resolve(cat.connection, query)[2]["fingerprint"] == before
        with cat.write() as db:
            db.execute("DROP TRIGGER fail_save")
        command(cat, "select", "remove", selected_keys=["T036"])
        assert cat.read_one("SELECT enabled,lease_token FROM tag_incremental_state")[:] == (0, None)
        assert "enable" in recognition.status(cat)["actions"]
        with pytest.raises(ApiError) as unavailable:
            resolve(cat.connection, query)
        assert unavailable.value.code == "TAG_FILTER_STALE"
        assert members(cat.connection, identity, beauty) == [3]
        assert members(cat.connection, identity, sunset) == [1]
        assert (
            cat.read_one(
                "SELECT count(*) FROM asset_tags WHERE tag_id=? AND batch_id=?", (beauty, batch)
            )[0]
            > 0
        )
        command(cat, "select", "restore", selected_keys=["T036", "T161"])
        assert members(cat.connection, identity, beauty) == [3]
        assert "start" in recognition.status(cat)["actions"]
        command(cat, "start", "republish")
        run = recognition.status(cat)["run"]
        assert run["rule_count"] == 1
        new_batch = run["batch_id"]
        assert new_batch != batch
        with closing(TagRunner(cat, identity, encoder_factory=Encoder)) as job:
            assert finish(job, new_batch)["state"] == "PUBLISHED"
        assert members(cat.connection, identity, beauty) == [1, 2, 3]
        assert "enable" in recognition.status(cat)["actions"]
        assert resolve(cat.connection, query)[2]["fingerprint"] != before
        with pytest.raises(ApiError):
            resolve(cat.connection, {**query, "fingerprint": before})
    with Catalog.open(data_root=tmp_path) as reopened:
        assert recognition.status(reopened)["approved_count"] == 2
        assert not recognition.status(reopened)["enabled"]
