"""Crash, shared writer and stale-input boundaries for the manual tag runner."""

from __future__ import annotations

import sqlite3
from dataclasses import replace

import pytest

from photo_search.catalog.db import Catalog
from photo_search.runtime.background_slot import BackgroundSlotBusy
from photo_search.tags import TagConflict, coverage_status, decide, manual_decisions, members
from photo_search.tags.runs import Rule, TagRunner

from .test_auto_tags_runs import SPACE, FakeEncoder, finish, seed, tag_id, vector

RULE = Rule("T099", ("instrument",), 0.8)


class Reader:
    def __init__(self, root, space):
        assert space == SPACE
        self.calls = []
        self.hook = None

    def read(self, expected):
        self.calls.append(expected.copy())
        if self.hook:
            hook, self.hook = self.hook, None
            hook()
        return {
            i: vector(1, 0) if rev == 1 and i != 3 else vector(0, 1) for i, rev in expected.items()
        }


@pytest.fixture
def setup(tmp_path):
    root = tmp_path / "data"
    # A managed app shares one clock high-water mark across connections to
    # this root. Mixing wall time with a synthetic lease expires it immediately.
    now = [1000]
    identity, _ = seed(root, clock=lambda: now[0])
    with Catalog.open(data_root=root, clock=lambda: now[0], lease_seconds=2) as catalog:
        reader = Reader(root, SPACE)

        def create(cat=catalog, **kwargs):
            return TagRunner(
                cat,
                identity,
                reader_factory=lambda *args: reader,
                encoder_factory=FakeEncoder,
                batch_size=2,
                should_yield=kwargs.get("should_yield", lambda: False),
            )

        yield catalog, identity, reader, create, now, tag_id(catalog, "T099")


def test_pinned_space_identity_and_preflight(setup, tmp_path):
    cat, identity, reader, create, now, tag = setup
    job = create()
    assert job.preview() == {"space": SPACE, "upper_id": 3, "batch_size": 2}
    with pytest.raises(TagConflict):
        TagRunner(cat, "other").start(SPACE, [RULE])
    with pytest.raises(TagConflict):
        job.start(replace(SPACE, dimension=1024), [RULE])
    with pytest.raises(TagConflict):
        job.start(SPACE, [replace(RULE, system_key="unknown")])
    for bad in (
        replace(RULE, system_key="T036"),
        replace(RULE, threshold=float("nan")),
        replace(RULE, prompts=()),
    ):
        with pytest.raises(ValueError):
            job.start(SPACE, [bad])
    assert job.active() is None
    batch = job.start(SPACE, [RULE])
    assert job.active() == batch
    with pytest.raises(TagConflict):
        create().start(SPACE, [RULE])
    with pytest.raises(TagConflict):
        job.prune(batch)
    assert create(should_yield=lambda: True).step(batch) == job.status(batch)
    assert job.status(batch)["phase"] == "PREPARE"
    assert not reader.calls
    with Catalog.open(data_root=tmp_path / "other") as other:
        with pytest.raises(TagConflict):
            create(other).status(batch)
    job.cancel(batch)
    assert job.active() is None
    assert job.prune(batch)


def test_expired_owner_late_result_and_reopen_after_crash(setup):
    cat, identity, reader, create, now, tag = setup
    worker = create()
    run = worker.start(SPACE, [RULE])
    worker.step(run)
    with Catalog.open(data_root=cat.data_root, clock=lambda: now[0], lease_seconds=2) as other:
        takeover = create(other)

        def concurrent():
            assert not cat.connection.in_transaction
            assert takeover.step(run)["state"] == "RUNNING"
            now[0] += 2001
            # Expiry fences the old write but cannot interrupt its physical read.
            assert takeover.step(run)["cursor_id"] == 0
            assert len(reader.calls) == 1

        reader.hook = concurrent
        assert worker.step(run)["cursor_id"] == 0
        assert cat.read_one("SELECT COUNT(*) FROM tag_coverage")[0] == 0
        assert takeover.step(run)["cursor_id"] == 2
        assert len(reader.calls) == 2
        assert worker.status(run)["cursor_id"] == 2
        assert cat.read_one("SELECT COUNT(*) FROM tag_coverage")[0] == 2

        def crash():
            raise SystemExit("worker interrupted before commit")

        reader.hook = crash
        with pytest.raises(SystemExit):
            takeover.step(run)
    assert worker.status(run)["state"] == "RUNNING"
    now[0] += 2001
    with Catalog.open(data_root=cat.data_root, clock=lambda: now[0]) as reopened:
        resumed = create(reopened)
        assert resumed.active() == run
        assert finish(resumed, run)["state"] == "PUBLISHED"
        assert resumed.step(run)["state"] == "PUBLISHED"
    assert members(cat.connection, identity, tag) == [1, 2]
    assert cat.read_one("SELECT count(*) FROM tag_coverage")[0] == 3
    assert cat.read_one("SELECT member_version FROM tags WHERE tag_id=?", (tag,))[0] == 1


def test_lease_loss_cancel_and_pause_in_flight_leave_old_members(setup):
    cat, identity, reader, create, now, tag = setup
    job = create()
    old = job.start(SPACE, [RULE])
    assert finish(job, old)["state"] == "PUBLISHED"
    run = job.start(SPACE, [replace(RULE, prompts=("other-x",))])
    job.step(run)
    reader.hook = lambda: create().pause(run)
    paused = job.step(run)
    assert paused["state"] == "PAUSED" and paused["cursor_id"] == 0
    assert not cat.read_one("SELECT 1 FROM tag_coverage WHERE batch_id=?", (run,))
    job.resume(run)
    assert job.step(run)["cursor_id"] == 2
    reader.hook = lambda: create().cancel(run)
    assert job.step(run)["state"] == "CANCELLED"
    assert members(cat.connection, identity, tag) == [1, 2]
    assert job.step(run)["state"] == "CANCELLED"
    assert job.prune(run, limit=1) is False
    assert job.prune(run, limit=1) is False
    assert job.prune(run, limit=1)
    with pytest.raises(TagConflict):
        job.prune(old)


def test_publication_failure_rolls_back_pointers_concurrent_user_wins(setup):
    cat, identity, reader, create, now, tag = setup
    job = create()
    old = job.start(SPACE, [RULE])
    assert finish(job, old)["state"] == "PUBLISHED"
    run = job.start(SPACE, [replace(RULE, prompts=("other-y",))])
    job.step(run)
    with Catalog.open(data_root=cat.data_root, clock=cat.clock) as other:
        reader.hook = lambda: decide(
            other,
            identity,
            request_id="exclude",
            tag_id=tag,
            asset_ids=[3],
            action="EXCLUDE",
            expected_version=1,
        )
        job.step(run)
    assert job.step(run)["phase"] == "VERIFY"
    assert job.step(run)["cursor_id"] == 2
    assert members(cat.connection, identity, tag) == [1, 2]
    cat.connection.execute("""CREATE TEMP TRIGGER fail_publish BEFORE UPDATE ON tag_rules
        BEGIN SELECT RAISE(ABORT,'injected disk failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        job.step(run)
    assert cat.read_one("SELECT published_batch_id FROM tag_rules")[0] == old
    assert job.status(run)["batch_state"] == "STAGING"
    assert members(cat.connection, identity, tag) == [1, 2]
    cat.connection.execute("DROP TRIGGER fail_publish")
    assert finish(job, run)["state"] == "PUBLISHED"
    assert members(cat.connection, identity, tag) == []
    assert manual_decisions(cat.connection, identity, [3]) == {3: {tag: "EXCLUDE"}}
    assert coverage_status(cat.connection, identity, tag, [1, 2, 3]) == dict.fromkeys(
        [1, 2, 3], "COMPLETE"
    )
    assert cat.read_one("SELECT member_version FROM tags WHERE tag_id=?", (tag,))[0] == 3
    while not job.prune(old, limit=1):
        pass
    assert manual_decisions(cat.connection, identity, [3]) == {3: {tag: "EXCLUDE"}}
    assert not cat.read_all("PRAGMA foreign_key_check")


def test_changes_during_scan_and_verify_reconcile_only_changed_vectors(setup):
    cat, identity, reader, create, now, tag = setup
    job = create()
    run = job.start(SPACE, [RULE])
    job.step(run)
    with Catalog.open(data_root=cat.data_root, clock=cat.clock) as other:

        def change_first():
            with other.write() as tx:
                tx.execute("UPDATE index_entries SET confirmation_revision=2 WHERE asset_id=1")

        reader.hook = change_first
        assert job.step(run)["state"] == "RETRY"
        assert not cat.read_one("SELECT 1 FROM tag_coverage")
        now[0] += 10000
        assert job.step(run)["cursor_id"] == 2
        assert job.step(run)["phase"] == "VERIFY"
        assert job.step(run)["cursor_id"] == 2
        # Mutate a previously verified page via another connection, and add a
        # late asset above the original high-water mark before the final switch.
        with other.write() as tx:
            tx.execute("UPDATE index_entries SET confirmation_revision=2 WHERE asset_id=2")
            sha = "e" * 64
            tx.execute(
                "INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(4,?,1,1)", (sha,)
            )
            tx.execute(
                "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) VALUES (1,'4.jpg','4',4,1,1,'PRESENT')"
            )
            jid = tx.execute(
                """INSERT INTO jobs(subject_type,subject_id,input_revision,task_type,processor_id,state,run_after,created_at,updated_at)
                              VALUES ('asset','4',?,'embedding','proc','SUCCEEDED',1,1,1)""",
                (sha,),
            ).lastrowid
            tx.execute(
                """INSERT INTO artifacts VALUES ('a4','proc',?,'embedding','embedding.v1','application/x-test',?,1,'a4',?,512,?,'PUBLISHED',1,1)""",
                (sha, "a" * 64, SPACE.space_id, jid),
            )
            tx.execute(
                "INSERT INTO index_entries VALUES (?,4,'gen','a4',1,1,'CONFIRMED')",
                (SPACE.space_id,),
            )
        result = finish(job, run)
        assert result["state"] == "PUBLISHED" and result["processed"] == 4
        assert members(cat.connection, identity, tag) == [4]
        assert reader.calls == [{1: 1, 2: 1}, {1: 2, 2: 1}, {3: 1}, {2: 2}, {4: 1}]


@pytest.mark.parametrize("change", ["index", "definition", "rule"])
def test_invalidated_binding_never_publishes(setup, change):
    cat, identity, reader, create, now, tag = setup
    job = create()
    run = job.start(SPACE, [RULE])
    job.step(run)

    def invalidate():
        with cat.write() as tx:
            if change == "index":
                tx.execute("UPDATE active_search_profile SET profile_id=NULL")
            elif change == "definition":
                tx.execute("UPDATE tags SET definition_version=2 WHERE tag_id=?", (tag,))
            else:
                tx.execute("UPDATE tag_run_rules SET rule_json='{}'")

    reader.hook = invalidate
    status = job.step(run)
    assert status["state"] == "BLOCKED" and "TagConflict" in status["error"]
    assert not cat.read_one("SELECT 1 FROM tag_coverage")
    assert not cat.read_one("SELECT 1 FROM tag_rules")
    assert members(cat.connection, identity, tag) == []


def test_error_budget_and_incomplete_coverage(setup):
    cat, identity, reader, create, now, tag = setup
    job = create()
    run = job.start(SPACE, [RULE])
    job.step(run)

    def busy():
        raise BackgroundSlotBusy("foreground")

    def error():
        raise OSError("temporary read failure")

    reader.hook = busy
    status = job.step(run)
    assert status["state"] == "RETRY" and status["attempts"] == 0
    for i in range(3):
        reader.hook = error
        now[0] += 10000
        status = job.step(run)
        assert status["attempts"] == i + 1
    assert status["state"] == "BLOCKED"
    job.retry(run)
    original = reader.read

    def broken(expected):
        return {i: "DUPLICATE" if i == 2 else v for i, v in original(expected).items()}

    reader.read = broken
    with cat.write() as db:
        db.execute("UPDATE index_entries SET state='STALE',confirmed_at=NULL WHERE asset_id=1")
    status = finish(job, run)
    assert status["state"] == "BLOCKED"
    assert (status["failed"], status["missing"]) == (2, 0)
    assert not cat.read_one("SELECT 1 FROM tag_rules")
    assert [
        tuple(r) for r in cat.read_all("SELECT status,error FROM tag_coverage ORDER BY asset_id")
    ] == [
        ("FAILED", "INVALID_INDEX_BINDING"),
        ("FAILED", "DUPLICATE"),
        ("COMPLETE", None),
    ]
    reader.read = original
    reader.calls.clear()
    with cat.write() as db:
        db.execute("UPDATE index_entries SET state='CONFIRMED',confirmed_at=1 WHERE asset_id=1")
    job.retry(run)
    assert finish(job, run)["state"] == "PUBLISHED"
    assert reader.calls == [{1: 1, 2: 1}]
    assert members(cat.connection, identity, tag) == [1, 2]


def test_mean_max_threshold_equality_and_visibility(setup):
    cat, identity, reader, create, now, tag = setup
    job = create()
    rules = [
        replace(RULE, prompts=("one", "other-two")),
        Rule("T053", ("one", "other-two"), 0.8, "max"),
        Rule("T054", ("one",), 1.0),
    ]
    with cat.write() as db:
        db.execute("UPDATE file_locations SET relative_path='video.mp4' WHERE asset_id=3")
    run = job.start(SPACE, rules)
    status = finish(job, run)
    assert status["state"] == "PUBLISHED" and status["processed"] == 2
    assert members(cat.connection, identity, tag) == []
    assert members(cat.connection, identity, tag_id(cat, "T053")) == [1, 2]
    assert members(cat.connection, identity, tag_id(cat, "T054")) == []
    assert reader.calls == [{1: 1, 2: 1}]
    assert cat.read_one("SELECT COUNT(*) FROM tag_coverage")[0] == 2
    with cat.write() as db:
        db.execute("UPDATE tags SET name='分类改名' WHERE tag_id=?", (tag,))
    assert job.start(SPACE, rules) == ""
    assert reader.calls == [{1: 1, 2: 1}]


def test_independent_rule_failure_preserves_old_pointer_and_publishes_peer(setup):
    cat, identity, reader, create, now, tag = setup
    job = create()
    old = job.start(SPACE, [RULE])
    assert finish(job, old)["state"] == "PUBLISHED"

    class Opposite(FakeEncoder):
        def encode(self, texts):
            return {p: vector(-1, 0) if p == "inverse" else vector(1, 0) for p in texts}

    job.encoder_factory = Opposite
    peer = Rule("T053", ("peer",), 0.4)
    new = job.start(SPACE, [replace(RULE, prompts=("instrument", "inverse")), peer])
    assert finish(job, new)["state"] == "PUBLISHED"
    actual = job.rule_status(new)
    cat_tag = tag_id(cat, "T053")
    assert actual[tag]["state"] == "FAILED" and not actual[tag]["current"]
    assert actual[cat_tag]["state"] == "PUBLISHED" and actual[cat_tag]["current"]
    assert job.rule_status(old)[tag]["current"]
    assert members(cat.connection, identity, cat_tag) == [1, 2]
    assert members(cat.connection, identity, tag) == [1, 2]
    with pytest.raises(TagConflict):
        job.prune(old)
    fixed = job.start(SPACE, [replace(RULE, threshold=0.9), peer])
    assert set(job.rule_status(fixed)) == {tag}
    assert finish(job, fixed)["state"] == "PUBLISHED"
    assert job.rule_status(new)[cat_tag]["current"]


def test_continuous_writes_and_expired_encoder_do_not_spin(setup):
    cat, identity, reader, create, now, tag = setup
    job = create()

    class Slow(FakeEncoder):
        def encode(self, texts):
            now[0] += 2500
            return super().encode(texts)

    job.encoder_factory = Slow
    run = job.start(SPACE, [RULE])
    assert finish(job, run)["state"] == "BLOCKED"
    assert job.status(run)["attempts"] == 3
    assert not cat.read_one("SELECT 1 FROM tag_text_cache")
    job.encoder_factory = FakeEncoder
    job.retry(run)
    for _ in range(10):
        if job.step(run)["phase"] == "VERIFY":
            break
    with Catalog.open(data_root=cat.data_root, clock=cat.clock) as other:
        for i in range(7):
            create_other = other.connection
            create_other.execute("UPDATE tags SET sort_order=? WHERE tag_id=?", (200 + i, tag))
            if job.step(run)["state"] == "BLOCKED":
                break
    assert "kept changing" in job.status(run)["error"]
    assert not cat.read_one("SELECT 1 FROM tag_rules")
    before = list(reader.calls)
    job.retry(run)
    assert finish(job, run)["state"] == "PUBLISHED"
    assert reader.calls == before


@pytest.mark.parametrize("obsolete_prompt", ["one", "other-two"])
def test_definition_change_inside_scoring_does_not_block_peer(setup, obsolete_prompt):
    cat, identity, reader, create, now, tag = setup
    job = create()
    peer = tag_id(cat, "T053")
    run = job.start(SPACE, [replace(RULE, prompts=(obsolete_prompt,)), Rule("T053", ("one",), 0.8)])
    job.step(run)

    def invalidate_definition():
        with cat.write() as db:
            db.execute("UPDATE tags SET definition_version=2 WHERE tag_id=?", (tag,))

    reader.hook = invalidate_definition
    status = finish(job, run)
    assert status["state"] == "PUBLISHED" and set(status["rule_errors"]) == {tag}
    assert job.rule_status(run)[peer]["current"]
    assert not cat.read_one("SELECT 1 FROM asset_tags WHERE tag_id=?", (tag,))
    assert members(cat.connection, identity, peer) == [1, 2]


def test_prompt_error_is_isolated_and_not_cached(setup):
    cat, identity, reader, create, now, tag = setup
    job = create()

    class Invalid(FakeEncoder):
        def encode(self, texts):
            return {p: vector(0, 0) if p == "bad" else vector(1, 0) for p in texts}

    job.encoder_factory = Invalid
    run = job.start(SPACE, [replace(RULE, prompts=("bad",)), Rule("T053", ("ok",), 0.4)])
    assert finish(job, run)["state"] == "PUBLISHED"
    assert job.rule_status(run)[tag]["error"] == "invalid text vector"
    assert cat.read_one("SELECT COUNT(*) FROM tag_text_cache")[0] == 1
    assert members(cat.connection, identity, tag_id(cat, "T053")) == [1, 2]


def test_continuous_locator_rebuild_or_new_confirmations_have_a_bound(setup):
    cat, identity, reader, create, now, tag = setup
    job = create()
    run = job.start(SPACE, [RULE])
    reader.invalidations = 0

    def interrupted():
        reader.invalidations += 1
        return False

    reader.prepare_page = interrupted
    assert finish(job, run)["state"] == "BLOCKED"
    assert reader.invalidations == 4 and not reader.calls
    del reader.prepare_page
    job.retry(run)
    for i in range(40):
        status = job.step(run)
        if status["state"] == "BLOCKED":
            break
        if status["phase"] == "VERIFY" and status["cursor_id"] == 0:
            with cat.write() as db:
                db.execute(
                    "UPDATE index_entries SET confirmation_revision=confirmation_revision+1 WHERE asset_id=1"
                )
    assert status["state"] == "BLOCKED" and "reconciliation" in status["error"]
    assert not cat.read_one("SELECT 1 FROM tag_rules")
    job.retry(run)
    assert finish(job, run)["state"] == "PUBLISHED"
    assert members(cat.connection, identity, tag) == [2]


def test_observer_respects_durable_pause_between_prompts(setup, monkeypatch):
    from photo_search.tags.scoring import QwenTextEncoder

    cat, identity, reader, create, now, tag = setup
    job = create()
    job.encoder_factory = QwenTextEncoder
    run = job.start(SPACE, [RULE])
    observed = []

    def interrupt(encoder, texts):
        observed.append(encoder.cancelled())
        with Catalog.open(data_root=cat.data_root, clock=cat.clock) as other:
            create(other).pause(run)
        observed.append(encoder.cancelled())
        raise BackgroundSlotBusy("interrupted")

    monkeypatch.setattr(QwenTextEncoder, "encode", interrupt)
    assert job.step(run)["state"] == "PAUSED"
    assert observed == [False, True]
    assert not cat.read_one("SELECT 1 FROM tag_text_cache")


def test_repaired_text_encoder_can_retry_and_run(setup):
    cat, identity, reader, create, now, tag = setup
    job = create()

    class Invalid(FakeEncoder):
        def encode(self, texts):
            return {p: None for p in texts}

    job.encoder_factory = Invalid
    run = job.start(SPACE, [RULE])
    assert finish(job, run)["state"] == "BLOCKED"
    assert not cat.read_one("SELECT 1 FROM tag_text_cache")
    job.encoder_factory = FakeEncoder
    job.retry(run)
    assert finish(job, run)["state"] == "PUBLISHED"
    assert members(cat.connection, identity, tag) == [1, 2]
