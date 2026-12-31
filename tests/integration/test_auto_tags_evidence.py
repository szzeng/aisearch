"""C2 OCR evidence on isolated synthetic catalogs and vectors."""

import json

import pytest

from photo_search.catalog.db import Catalog
from photo_search.tags import coverage_status, members
from photo_search.tags.evidence import evaluate, read_ocr
from photo_search.tags.runs import Rule
from tests.integration.test_auto_tags_runs import SPACE, finish, runner, seed, tag_id


def put_ocr(db, asset, text):
    db.execute(
        """INSERT INTO asset_ocr_text
        (asset_id,ocr_document_id,input_revision,text_revision,processor_id,spec_revision,
         model_fingerprint,artifact_id,region_count,search_text,tokenizer_version,created_at,updated_at)
        VALUES (?,?,?,1,'ocr','v1',?,'ocr-artifact',0,?,1,1,1)
        ON CONFLICT(asset_id) DO UPDATE SET search_text=excluded.search_text,text_revision=text_revision+1""",
        (asset, f"doc{asset}", f"{asset:064x}", "a" * 64, text),
    )


def test_rule_validation_and_legacy_encoding():
    visual = json.loads(Rule("T099", ("x",), 0.5).serialize())
    assert "ocr_mode" not in visual
    with pytest.raises(ValueError):
        Rule("T099", ("x",), 0.5, ocr_mode="optional", ocr_terms=("ticket",)).serialize()
    assert evaluate(visual, 0.5, None) == (False, "READY")
    required = json.loads(
        Rule("T099", ("x",), 0.5, ocr_mode="required", ocr_terms=("ticket",)).serialize()
    )
    optional = json.loads(
        Rule(
            "T099", ("x",), 0.5, ocr_mode="optional", ocr_terms=("ticket",), visual_threshold=0.9
        ).serialize()
    )
    assert evaluate(required, 1, None) == (False, "WAITING")
    assert evaluate(optional, 0.8, None) == (False, "READY")
    assert evaluate(optional, 0.95, None) == (True, "READY")
    assert evaluate(required, 0.7, ("TICKET", 1)) == (True, "READY")


def test_ocr_invalidation_is_per_tag_and_manual_survives(tmp_path):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        with catalog.write() as db:
            put_ocr(db, 1, "ticket")
        job = runner(catalog, identity)
        run = job.start(
            SPACE,
            [
                Rule("T099", ("x",), 0.5, ocr_mode="required", ocr_terms=("ticket",)),
                Rule("T053", ("x",), 0.5),
            ],
        )
        assert finish(job, run)["state"] == "PUBLISHED"
        dependent, visual = tag_id(catalog, "T099"), tag_id(catalog, "T053")
        db = catalog.connection
        assert members(db, identity, dependent) == [1]
        assert members(db, identity, visual) == [1, 2]
        assert coverage_status(db, identity, dependent, [1, 2]) == {1: "COMPLETE", 2: "WAITING"}
        with catalog.write() as db:
            put_ocr(db, 1, "other")
        assert members(db, identity, dependent) == []
        assert members(db, identity, visual) == [1, 2]
        assert coverage_status(db, identity, dependent, [1])[1] == "STALE"
        with catalog.write() as db:
            db.execute("UPDATE asset_ocr_text SET input_revision=? WHERE asset_id=1", ("f" * 64,))
            assert read_ocr(db, [1, 2]) == {1: None, 2: None}


def test_c1_reconciles_ocr_arriving_after_scan(tmp_path):
    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        job = runner(catalog, identity)
        run = job.start(
            SPACE, [Rule("T099", ("x",), 0.5, ocr_mode="required", ocr_terms=("ticket",))]
        )
        for _ in range(30):
            status = job.step(run)
            if status["phase"] == "VERIFY":
                break
        assert status["phase"] == "VERIFY"
        with catalog.write() as db:
            put_ocr(db, 1, "ticket")
        assert finish(job, run)["state"] == "PUBLISHED"
        assert members(catalog.connection, identity, tag_id(catalog, "T099")) == [1]


def test_ocr_change_during_scoring_does_not_commit_stale_result(tmp_path):
    from tests.integration.test_auto_tags_runs import CountingReader

    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        with catalog.write() as db:
            put_ocr(db, 1, "ticket")
        job = runner(catalog, identity)

        class ChangingReader(CountingReader):
            def read(self, expected):
                result = super().read(expected)
                with catalog.write() as db:
                    put_ocr(db, 1, "changed")
                return result

        job.reader_factory = ChangingReader
        run = job.start(
            SPACE,
            [Rule("T099", ("x",), 0.5, ocr_mode="required", ocr_terms=("ticket",))],
        )
        for _ in range(20):
            status = job.step(run)
            if status["state"] == "RETRY":
                break
        assert status["state"] == "RETRY"
        assert (
            catalog.read_one("SELECT count(*) FROM tag_coverage WHERE batch_id=?", (run,))[0] == 0
        )
        assert (
            catalog.read_one("SELECT count(*) FROM tag_ocr_evidence WHERE batch_id=?", (run,))[0]
            == 0
        )


def test_incremental_ocr_arrival_change_and_withdrawal_only_recompute_dependents(tmp_path):
    from photo_search.tags.incremental import IncrementalRunner, SparseLanceReader
    from tests.integration.test_auto_tags_incremental import drain

    root = tmp_path / "data"
    identity, _ = seed(root)
    reads = []

    class RecordingReader(SparseLanceReader):
        def read(self, expected):
            reads.append(dict(expected))
            return super().read(expected)

    with Catalog.open(data_root=root) as catalog:
        job = runner(catalog, identity)
        run = job.start(
            SPACE,
            [
                Rule("T099", ("x",), 0.5, ocr_mode="required", ocr_terms=("ticket",)),
                Rule("T053", ("x",), 0.5),
            ],
        )
        assert finish(job, run)["state"] == "PUBLISHED"
        dependent, visual = tag_id(catalog, "T099"), tag_id(catalog, "T053")
        incremental = IncrementalRunner(
            catalog, batch_size=2, reader_factory=RecordingReader, should_yield=lambda: False
        )
        incremental.configure(enabled=True)
        drain(incremental)
        db = catalog.connection
        assert coverage_status(db, identity, dependent, [1])[1] == "WAITING"
        visual_row = tuple(
            db.execute(
                "SELECT rowid,score FROM asset_tags WHERE asset_id=1 AND tag_id=? AND source='MACHINE'",
                (visual,),
            ).fetchone()
        )
        visual_version = db.execute(
            "SELECT member_version FROM tags WHERE tag_id=?", (visual,)
        ).fetchone()[0]
        reads.clear()
        for action, expected_members, expected_state in [
            ("ticket", [1], "COMPLETE"),
            ("other", [], "COMPLETE"),
            ("ticket", [1], "COMPLETE"),
            (None, [], "WAITING"),
        ]:
            with catalog.write() as db:
                if action is None:
                    db.execute("DELETE FROM asset_ocr_text WHERE asset_id=1")
                else:
                    put_ocr(db, 1, action)
            assert coverage_status(db, identity, dependent, [1])[1] == "STALE"
            drain(incremental)
            assert members(db, identity, dependent) == expected_members
            assert coverage_status(db, identity, dependent, [1])[1] == expected_state
            assert members(db, identity, visual) == [1, 2]
            assert (
                tuple(
                    db.execute(
                        "SELECT rowid,score FROM asset_tags WHERE asset_id=1 AND tag_id=? AND source='MACHINE'",
                        (visual,),
                    ).fetchone()
                )
                == visual_row
            )
            assert (
                db.execute("SELECT member_version FROM tags WHERE tag_id=?", (visual,)).fetchone()[
                    0
                ]
                == visual_version
            )
        assert reads == [{1: 1}, {1: 1}, {1: 1}, {1: 1}]


def test_incremental_matches_clean_recompute_with_manual_override(tmp_path):
    from photo_search.tags import decide
    from photo_search.tags.incremental import IncrementalRunner
    from tests.integration.test_auto_tags_incremental import drain

    root = tmp_path / "data"
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        rules = [
            Rule("T099", ("x",), 0.5, ocr_mode="required", ocr_terms=("ticket",)),
            Rule(
                "T053",
                ("x",),
                0.5,
                ocr_mode="optional",
                ocr_terms=("ticket",),
                visual_threshold=0.9,
            ),
        ]
        job = runner(catalog, identity)
        assert finish(job, job.start(SPACE, rules))["state"] == "PUBLISHED"
        ids = [tag_id(catalog, rule.system_key) for rule in rules]
        decide(
            catalog,
            identity,
            request_id="manual-include",
            tag_id=ids[0],
            asset_ids=[3],
            action="INCLUDE",
            expected_version=catalog.read_one(
                "SELECT member_version FROM tags WHERE tag_id=?", (ids[0],)
            )[0],
        )
        incremental = IncrementalRunner(catalog, should_yield=lambda: False)
        incremental.configure(enabled=True)
        drain(incremental)
        with catalog.write() as db:
            put_ocr(db, 1, "ticket")
            put_ocr(db, 2, "ticket")
        drain(incremental)
        db = catalog.connection
        before = [
            (members(db, identity, tag), coverage_status(db, identity, tag, [1, 2, 3]))
            for tag in ids
        ]
        assert before[0][0] == [1, 2, 3]
        assert finish(job, job.start(SPACE, rules, force=True))["state"] == "PUBLISHED"
        after = [
            (members(db, identity, tag), coverage_status(db, identity, tag, [1, 2, 3]))
            for tag in ids
        ]
        assert before == after


def test_chinese_rules_match_actual_tokenized_ocr_and_preserve_word_boundaries(tmp_path):
    from photo_search.search.tokens import index_text
    from photo_search.tags.incremental import IncrementalRunner
    from tests.integration.test_auto_tags_incremental import drain

    identity, _ = seed(tmp_path)
    with Catalog.open(data_root=tmp_path) as catalog:
        with catalog.write() as db:
            put_ocr(db, 1, index_text("博物馆门票"))
            put_ocr(db, 2, index_text("artist"))
        job = runner(catalog, identity)
        rule = Rule("T099", ("x",), 0.5, ocr_mode="required", ocr_terms=("门票", "ART"))
        assert finish(job, job.start(SPACE, [rule]))["state"] == "PUBLISHED"
        tag = tag_id(catalog, "T099")
        assert members(db, identity, tag) == [1]
        incremental = IncrementalRunner(catalog, should_yield=lambda: False)
        incremental.configure(enabled=True)
        drain(incremental)
        with catalog.write() as db:
            put_ocr(db, 2, index_text("ＡＲＴ 展览"))
        drain(incremental)
        assert members(db, identity, tag) == [1, 2]
        with catalog.write() as db:
            db.execute("UPDATE asset_ocr_text SET tokenizer_version=999 WHERE asset_id=1")
        drain(incremental)
        assert coverage_status(db, identity, tag, [1]) == {1: "WAITING"}
        with pytest.raises(ValueError):
            Rule("T099", ("x",), 0.5, ocr_mode="required", ocr_terms=("!!!",)).serialize()
