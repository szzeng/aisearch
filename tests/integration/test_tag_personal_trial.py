"""Run the G2 recipe through the public controls on synthetic SQLite and Lance data."""

import asyncio
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from photo_search.api.settings import ApiSettings
from photo_search.app import create_app
from photo_search.catalog.db import Catalog
from photo_search.face import contract as face
from photo_search.geo.extract import GPS_PROCESSOR_ID
from photo_search.models.embedding.base import identity_of, read_manifest
from photo_search.search.service import _semantic_query_text
from photo_search.tags import TagConflict, coverage_status, decide, members, recognition
from photo_search.tags.browse import directory
from photo_search.tags.incremental import IncrementalRunner
from photo_search.tags.runs import TagRunner
from photo_search.tags.scoring import LanceReader, Space
from photo_search.tags.trial_context import read_context
from photo_search.tags.trial_rules import PROCESSOR_ID, SPACE_ID, rules_for
from photo_search.taken_time.contract import RULES_VERSION, RULES_VERSION_KEY
from tests.integration.test_auto_tags_evidence import put_ocr
from tests.integration.test_auto_tags_incremental import drain
from tests.integration.test_auto_tags_lifecycle import until
from tests.integration.test_auto_tags_runs import finish, seed, tag_id

SPACE = Space("gen", SPACE_ID, PROCESSOR_ID, 1024)
FLAG = "PHOTO_SEARCH_TAGS_TRIAL"


@pytest.fixture(params=["qwen3-vl-embedding-2b", "qwen3-vl-embedding-2b-exif-v2"])
def trial_512_space(request):
    manifest = Path("tools/prepare_models/manifests") / f"{request.param}.json"
    info = identity_of(read_manifest(manifest))
    return Space("gen", info.space_id, info.processor_id, info.dimension)


class Encoder:
    def __init__(self, root, space):
        assert space == SPACE

    def encode(self, prompts):
        assert 1 <= len(prompts) <= 32
        return {prompt: [1.0] + [0.0] * 1023 for prompt in prompts}


def evening(db):
    db.execute(
        "INSERT OR REPLACE INTO metadata VALUES(?,?)", (RULES_VERSION_KEY, str(RULES_VERSION))
    )
    db.execute(
        """INSERT INTO asset_metadata(asset_id,taken_at_sort,time_source,time_confidence,timezone_offset)
        VALUES(1,64800000,'EXIF_ORIGINAL','HIGH',480)"""
    )
    db.execute(
        """INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,
           processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at)
           VALUES(1,'g',?,1,'VALID','EXIF_GPS',?,?,'{}',30,120,'WGS84',1,1)""",
        (f"{1:064x}", GPS_PROCESSOR_ID, "c" * 64),
    )


def control(cat, action):
    state = recognition.status(cat)
    recognition.control(
        cat,
        library_id=state["library_id"],
        revision=state["revision"],
        action=action,
        request_id="test-" + action,
    )


def test_trial_bindings_and_default_off(monkeypatch):
    manifest = Path("tools/prepare_models/manifests/qwen3-vl-embedding-2b-1024d-exif-v2.json")
    identity = identity_of(read_manifest(manifest))
    assert (identity.space_id, identity.processor_id, identity.dimension) == (
        SPACE_ID,
        PROCESSOR_ID,
        1024,
    )
    monkeypatch.delenv(FLAG, raising=False)
    assert recognition.approved_rules(SPACE) == ()
    monkeypatch.setenv(FLAG, "1")
    for bad in [dict(space_id=SPACE_ID + "x"), dict(processor_id="other"), dict(dimension=512)]:
        assert recognition.approved_rules(replace(SPACE, **bad)) == ()
    rules = recognition.approved_rules(SPACE)
    by_key = {r.system_key: r for r in rules}
    assert len(rules) == len(by_key) == 56
    assert sum(len(r.prompts) for r in rules) == 211
    assert len(set(p for r in rules for p in r.prompts)) == 187
    assert by_key["T161"].prompts == (_semantic_query_text("美女", SPACE_ID),)
    assert by_key["T161"].threshold == 0.31779
    assert by_key["T083"].trial["old_cut"] == 0.42617
    assert by_key["T083"].threshold == 0.37617
    assert by_key["T030"].trial["cues"][1] == 0.36579
    assert by_key["T027"].threshold == 0.31579
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
    assert not recognition.approved_rules(SPACE)


def test_512_manual_trial_reuses_index_and_frozen_cutoffs(tmp_path, monkeypatch, trial_512_space):
    space = trial_512_space
    rules = rules_for(space)
    assert rules == rules_for(SPACE)
    expected = {rule.system_key for rule in rules}
    assert len(expected) == 56
    for bad in (
        replace(space, space_id=space.space_id + "-other"),
        replace(space, processor_id=PROCESSOR_ID),
        replace(space, dimension=1024),
    ):
        assert rules_for(bad) == ()
    identity, _ = seed(tmp_path, space=space)
    monkeypatch.delenv(FLAG, raising=False)
    pages = []
    encoded = []

    class Reader(LanceReader):
        def read(self, expected):
            pages.append(dict(expected))
            return super().read(expected)

    class Encoder512:
        def __init__(self, _root, space_in_use):
            assert space_in_use == space

        def encode(self, texts):
            assert 1 <= len(texts) <= 32
            encoded.extend(texts)
            return {text: [1.0] + [0.0] * 511 for text in texts}

    with Catalog.open(data_root=tmp_path) as cat:
        with cat.write() as db:
            db.execute("DELETE FROM metadata WHERE key=?", (RULES_VERSION_KEY,))
        initial = recognition.status(cat)
        assert initial["manual_trial_512"] and initial["indexed"]
        assert initial["approved_count"] == 0 and initial["actions"] == ["enable_trial"]
        assert {i["key"] for i in initial["selection"]["items"] if i["selected"]} == expected
        control(cat, "enable_trial")
        assert recognition.status(cat)["reason"] == "当前拍摄时间规则尚未就绪"
        with cat.write() as db:
            evening(db)
            db.execute("DELETE FROM index_entries WHERE asset_id=3")
            # An old daily setting from a previous search profile cannot run here.
            db.execute("UPDATE tag_incremental_state SET enabled=1")
        beauty = tag_id(cat, "T161")
        decide(
            cat,
            identity,
            request_id="manual-exclude-512",
            tag_id=beauty,
            asset_ids=[2],
            action="EXCLUDE",
            expected_version=0,
        )
        ready = recognition.status(cat)
        assert ready["approved_count"] == 56 and "start" in ready["actions"]
        assert "pause_incremental" not in ready["actions"]
        assert not recognition.incremental_allowed(cat.connection)
        with pytest.raises(ValueError, match="invalid trial selection"):
            recognition.control(
                cat,
                library_id=identity,
                revision=ready["revision"],
                request_id="outside-512",
                action="select",
                selected_keys=["T123"],
            )
        before = cat.read_all("SELECT * FROM index_entries ORDER BY asset_id")
        control(cat, "start")
        active = recognition.status(cat)
        batch = active["run"]["batch_id"]
        assert not active["enabled"] and active["run"]["rule_count"] == 56
        with closing(
            TagRunner(cat, identity, encoder_factory=Encoder512, reader_factory=Reader)
        ) as job:
            done = finish(job, batch)
        assert (done["state"], done["processed"], done["missing"], done["failed"]) == (
            "PUBLISHED",
            3,
            1,
            0,
        )
        assert pages == [{1: 1, 2: 1}]
        assert len(encoded) == len(set(encoded)) == 187
        assert cat.read_all("SELECT * FROM index_entries ORDER BY asset_id") == before
        ready = recognition.status(cat)
        assert ready["published_count"] == 56 and not ready["enabled"]
        assert {i["key"] for i in ready["selection"]["items"] if i["published"]} == expected
        assert "enable" not in ready["actions"] and "start" not in ready["actions"]
        assert members(cat.connection, identity, beauty) == [1]
        assert (
            cat.read_one(
                "SELECT decision FROM asset_tags WHERE tag_id=? AND asset_id=2 AND source='USER'",
                (beauty,),
            )[0]
            == "EXCLUDE"
        )
        assert members(cat.connection, identity, tag_id(cat, "T036")) == [1]
        with pytest.raises(TagConflict):
            control(cat, "enable")
        assert not recognition.incremental_allowed(cat.connection)
        with closing(IncrementalRunner(cat, should_yield=lambda: False)) as daily:
            with pytest.raises(TagConflict, match="manual recognition only"):
                daily.configure(enabled=True)
            with cat.write() as db:
                db.execute("UPDATE tag_incremental_state SET enabled=1")
            assert daily.run_once() is False
            daily.configure(enabled=False)
        fresh = recognition.status(cat)
        recognition.control(
            cat,
            library_id=identity,
            revision=fresh["revision"],
            request_id="select-512",
            action="select",
            selected_keys=["T036", "T121", "T083", "T161"],
        )
        reduced = recognition.status(cat)
        assert reduced["approved_count"] == reduced["published_count"] == 4
        assert {i["key"] for i in reduced["selection"]["items"] if i["selected"]} == {
            "T036",
            "T121",
            "T083",
            "T161",
        }


def test_all_56_rules_publication_and_retraction(tmp_path, monkeypatch):
    identity, _ = seed(tmp_path, space=SPACE)
    monkeypatch.delenv(FLAG, raising=False)
    pages = []

    class Reader(LanceReader):
        def read(self, expected):
            pages.append(sorted(expected))
            return super().read(expected)

    with Catalog.open(data_root=tmp_path) as cat:
        db = cat.connection
        with cat.write():
            evening(db)
        assert recognition.status(cat)["actions"] == ["enable_trial"]
        with pytest.raises(TagConflict):
            control(cat, "start")
        monkeypatch.setenv(FLAG, "1")
        state = recognition.status(cat)
        assert not state["enabled"] and state["run"] is None and state["approved_count"] == 56
        control(cat, "start")
        batch = recognition.status(cat)["run"]["batch_id"]
        assert recognition.can_drive(db, batch)
        monkeypatch.delenv(FLAG)
        assert not recognition.can_drive(db, batch)
        monkeypatch.setenv(FLAG, "1")
        beauty = tag_id(cat, "T161")
        sunset = tag_id(cat, "T036")
        decide(
            cat,
            identity,
            request_id="exclude",
            tag_id=beauty,
            asset_ids=[1],
            action="EXCLUDE",
            expected_version=0,
        )
        with closing(
            TagRunner(cat, identity, encoder_factory=Encoder, reader_factory=Reader)
        ) as job:
            result = finish(job, batch)
            assert result["state"] == "PUBLISHED", result
        assert pages == [[1, 2, 3]]
        assert cat.read_one("SELECT count(*) FROM tag_text_cache")[0] == 187
        assert directory(cat, progress_only=True)["progress"]["covered"] == 3
        state = recognition.status(cat)
        assert not state["enabled"] and state["published_count"] == 56
        held = {
            row[0]
            for row in cat.read_all("""SELECT t.system_key FROM tags t LEFT JOIN tag_rules r
            USING(tag_id) WHERE t.kind='SYSTEM' AND r.published_batch_id IS NULL""")
        }
        assert held == set("T032 T123 T040 T081 T145 T089 T090 T111 T114 T115".split())
        assert members(db, identity, beauty) == [2]
        assert members(db, identity, sunset) == [1]
        with cat.write():
            put_ocr(db, 1, "test")
        assert members(db, identity, sunset) == [1]
        control(cat, "enable")
        assert recognition.incremental_allowed(db)
        with cat.write():
            db.execute("DELETE FROM metadata WHERE key=?", (RULES_VERSION_KEY,))
        assert not recognition.incremental_allowed(db)
        assert members(db, identity, sunset) == []
        assert coverage_status(db, identity, sunset, [1]) == {1: "STALE"}
        assert not directory(cat, tag_id=sunset)["items"][0]["searchable"]
        assert members(db, identity, beauty) == [2]
        with cat.write():
            db.execute("INSERT INTO metadata VALUES(?,?)", (RULES_VERSION_KEY, str(RULES_VERSION)))
        assert members(db, identity, sunset) == [1]
        monkeypatch.delenv(FLAG)
        assert not recognition.incremental_allowed(db)
        with closing(IncrementalRunner(cat)) as disabled:
            assert not disabled.run_once()
        monkeypatch.setenv(FLAG, "1")
        with closing(IncrementalRunner(cat)) as daily:
            drain(daily)
            with cat.write():
                db.execute("UPDATE asset_metadata SET taken_at_sort=28800000 WHERE asset_id=1")
            assert members(db, identity, sunset) == []
            assert coverage_status(db, identity, sunset, [1]) == {1: "STALE"}
            assert coverage_status(db, identity, beauty, [1]) == {1: "COMPLETE"}
            assert cat.read_one("SELECT count(*) FROM tag_incremental_queue")[0] == 1
            drain(daily)
            assert coverage_status(db, identity, sunset, [1]) == {1: "COMPLETE"}
            assert members(db, identity, sunset) == []
            with cat.write():
                db.execute("UPDATE asset_metadata SET taken_at_sort=64800000 WHERE asset_id=1")
            drain(daily)
            assert members(db, identity, sunset) == [1]
        control(cat, "disable")
        with cat.write():
            db.execute("DELETE FROM asset_geo_facts WHERE asset_id=1")
        assert not recognition.status(cat)["enabled"]
        assert members(db, identity, sunset) == []
        assert members(db, identity, beauty) == [2]
        assert cat.read_one("SELECT count(*) FROM tag_incremental_queue")[0] == 0


def test_sunset_changed_between_scan_and_verify(tmp_path, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    identity, _ = seed(tmp_path, space=SPACE)
    sunset = next(rule for rule in rules_for(SPACE) if rule.system_key == "T036")
    with (
        Catalog.open(data_root=tmp_path) as cat,
        closing(TagRunner(cat, identity, encoder_factory=Encoder)) as job,
    ):
        db = cat.connection
        with cat.write():
            evening(db)
        assert read_context(db, [1, 2], {"T036"}) == {1: (False, True), 2: (False, False)}
        batch = job.start(SPACE, [sunset])
        for _ in range(12):
            if job.step(batch)["phase"] == "VERIFY":
                break
        assert cat.read_one("SELECT count(*) FROM asset_tags WHERE batch_id=?", (batch,))[0] == 1
        with cat.write():
            db.execute("UPDATE asset_geo_facts SET longitude=0 WHERE asset_id=1")
        assert finish(job, batch)["state"] == "PUBLISHED"
        assert members(db, identity, tag_id(cat, "T036")) == []


def test_trial_pack_cannot_publish_partial_rebuild(tmp_path, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    identity, _ = seed(tmp_path, space=SPACE)
    prompt = _semantic_query_text("美女", SPACE.space_id)

    class MissingOne(Encoder):
        def encode(self, prompts):
            output = super().encode(prompts)
            output.pop(prompt, None)
            return output

    with Catalog.open(data_root=tmp_path) as cat:
        control(cat, "start")
        first = recognition.status(cat)["run"]["batch_id"]
        with closing(TagRunner(cat, identity, encoder_factory=Encoder)) as job:
            assert finish(job, first)["state"] == "PUBLISHED"
        with cat.write() as db:
            db.execute("DELETE FROM tag_text_cache WHERE prompt=?", (prompt,))
        control(cat, "rebuild")
        second = recognition.status(cat)["run"]["batch_id"]
        with closing(TagRunner(cat, identity, encoder_factory=MissingOne)) as job:
            assert finish(job, second)["state"] == "BLOCKED"
        assert (
            cat.read_one("SELECT count(*) FROM tag_rules WHERE published_batch_id=?", (first,))[0]
            == 56
        )
        assert members(cat.connection, identity, tag_id(cat, "T161")) == [1, 2]
        with closing(TagRunner(cat, identity, encoder_factory=Encoder)) as job:
            job.retry(second)
            assert finish(job, second)["state"] == "PUBLISHED"
        assert (
            cat.read_one("SELECT count(*) FROM tag_rules WHERE published_batch_id=?", (second,))[0]
            == 56
        )


def test_portrait_context_changes_and_worker_restart(tmp_path, monkeypatch):
    identity, _ = seed(tmp_path, space=SPACE)
    monkeypatch.setenv(FLAG, "1")
    with Catalog.open(data_root=tmp_path) as cat:
        control(cat, "start")
        portrait = tag_id(cat, "T152")
        beauty = tag_id(cat, "T161")
    init = TagRunner.__init__

    def use_fake_encoder(self, *args, **kwargs):
        init(self, *args, encoder_factory=Encoder, **kwargs)

    monkeypatch.setattr(TagRunner, "__init__", use_fake_encoder)

    async def restart(allow):
        app = create_app(settings=ApiSettings.create(data_root=tmp_path, session_token="fixture"))
        api = app.state.api
        async with app.router.lifespan_context(app):
            cat = api.service().catalog
            if not allow:
                assert api._tag_worker is None
                assert not recognition.status(cat)["approved_count"]
                return
            await until(lambda: recognition.status(cat)["published_count"] == 56)
            await until(lambda: api._tag_worker is None)
            assert not recognition.status(cat)["enabled"]
        await until(lambda: not api.data_root_lease_held)

    with monkeypatch.context() as gate:
        gate.delenv(FLAG)
        asyncio.run(restart(False))
    asyncio.run(restart(True))
    with Catalog.open(data_root=tmp_path) as cat, closing(IncrementalRunner(cat)) as daily:
        db = cat.connection
        control(cat, "enable")
        drain(daily)
        with cat.write():
            db.execute(
                """INSERT INTO artifacts SELECT 'face',?,input_revision,'structured',?,
                media_type,checksum_sha256,byte_size,'face',NULL,NULL,job_id,'PUBLISHED',1,1
                FROM artifacts WHERE artifact_id='a1'""",
                (face.FACE_PROCESSOR_ID, face.FACE_ARTIFACT_REVISION),
            )
            db.execute(
                """INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,
                bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,
                artifact_id,face_revision,created_at,updated_at)
                VALUES(?,1,?,'fixture',0,?,'[]','[]',0.8,48,1,'OK','face',1,1,1)""",
                ("d" * 64, face.FACE_SPEC_REVISION, f"{1:064x}"),
            )
        assert read_context(db, [1], {"T152"})[1][0]
        for update in (
            None,
            "UPDATE faces SET face_pixels=47 WHERE asset_id=1",
            "UPDATE faces SET face_pixels=48 WHERE asset_id=1",
            "UPDATE artifacts SET lifecycle_state='RECLAIMED' WHERE artifact_id='face'",
        ):
            if update:
                with cat.write():
                    db.execute(update)
            assert 1 not in members(db, identity, portrait)
            assert 1 in members(db, identity, beauty)
            assert coverage_status(db, identity, portrait, [1])[1] == "STALE"
            drain(daily)
            assert 1 in members(db, identity, portrait)
        assert not read_context(db, [1], {"T152"})[1][0]
        with monkeypatch.context() as gate:
            gate.delenv(FLAG)
            asyncio.run(restart(False))
        control(cat, "disable")
