"""Application worker lifecycle over an isolated catalog and synthetic vectors."""

import asyncio
import threading

from photo_search.api.settings import ApiSettings
from photo_search.app import create_app
from photo_search.catalog.db import Catalog
from photo_search.tags import recognition
from photo_search.tags.runs import Rule, TagRunner
from photo_search.tags.scoring import LanceReader
from tests.integration.test_auto_tags_lifecycle import until
from tests.integration.test_auto_tags_runs import SPACE, FakeEncoder, seed

RULE = Rule("T099", ("sun",), 0.8)


def prepare(root):
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        run = TagRunner(catalog, identity).start(SPACE, [RULE])
    return identity, run


def fake_encoder(monkeypatch):
    original = TagRunner.__init__

    def init(self, *args, **kwargs):
        kwargs["encoder_factory"] = FakeEncoder
        original(self, *args, **kwargs)

    monkeypatch.setattr(TagRunner, "__init__", init)


def test_unapproved_is_not_started_and_approved_run_completes(tmp_path, monkeypatch):
    identity, batch = prepare(tmp_path)
    fake_encoder(monkeypatch)
    app = create_app(settings=ApiSettings.create(data_root=tmp_path, session_token="fixture"))
    api = app.state.api

    async def check():
        async with app.router.lifespan_context(app):
            assert api._tag_worker is None
            assert (
                api.service().catalog.read_one(
                    "SELECT state FROM tag_runs WHERE batch_id=?", (batch,)
                )[0]
                == "READY"
            )
            monkeypatch.setattr(recognition, "approved_rules", lambda space, db: (RULE,))
            with monkeypatch.context() as gate:
                gate.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
                api.start_tag_incremental_after_lock()
                assert api._tag_worker is None
            api.start_tag_incremental_after_lock()
            worker = api._tag_worker
            assert worker is not None
            await until(
                lambda: (
                    api.service().catalog.read_one(
                        "SELECT state FROM tag_runs WHERE batch_id=?", (batch,)
                    )[0]
                    == "PUBLISHED"
                )
            )
            await until(lambda: api._tag_worker is None)
            assert FakeEncoder.calls
        await until(lambda: not api.data_root_lease_held)
        assert not worker._thread.is_alive()

    asyncio.run(check())


def test_pause_during_batch_releases_worker_and_resume_wakes(tmp_path, monkeypatch):
    identity, batch = prepare(tmp_path)
    fake_encoder(monkeypatch)
    monkeypatch.setattr(recognition, "approved_rules", lambda space, db: (RULE,))
    entered, release = threading.Event(), threading.Event()
    original = FakeEncoder.encode

    def hold(self, texts):
        entered.set()
        assert release.wait(12)
        return original(self, texts)

    monkeypatch.setattr(FakeEncoder, "encode", hold)
    app = create_app(settings=ApiSettings.create(data_root=tmp_path, session_token="fixture"))
    api = app.state.api

    async def check():
        try:
            async with app.router.lifespan_context(app):
                await until(entered.is_set)
                catalog = api.service().catalog
                TagRunner(catalog, identity).pause(batch)
                api.start_tag_incremental_after_lock()
                release.set()
                await until(lambda: api._tag_worker is None)
                assert (
                    catalog.read_one("SELECT state FROM tag_runs WHERE batch_id=?", (batch,))[0]
                    == "PAUSED"
                )
                TagRunner(catalog, identity).resume(batch)
                api.start_tag_incremental_after_lock()
                await until(
                    lambda: (
                        catalog.read_one("SELECT state FROM tag_runs WHERE batch_id=?", (batch,))[0]
                        == "PUBLISHED"
                    )
                )
        finally:
            release.set()
        await until(lambda: not api.data_root_lease_held)

    asyncio.run(check())


def test_reader_preparation_survives_unchanged_durable_state(tmp_path, monkeypatch):
    _, batch = prepare(tmp_path)
    monkeypatch.setattr(recognition, "approved_rules", lambda space, db: (RULE,))
    original = TagRunner.__init__
    created = []

    class PagedReader(LanceReader):
        def __init__(self, *args):
            super().__init__(*args)
            self.pages = 0
            created.append(self)

        def prepare_page(self):
            self.pages += 1
            return self.pages >= 3 and super().prepare_page()

    def init(self, *args, **kwargs):
        kwargs.update(encoder_factory=FakeEncoder, reader_factory=PagedReader)
        original(self, *args, **kwargs)

    monkeypatch.setattr(TagRunner, "__init__", init)
    app = create_app(settings=ApiSettings.create(data_root=tmp_path, session_token="fixture"))
    api = app.state.api

    async def check():
        async with app.router.lifespan_context(app):
            catalog = api.service().catalog
            await until(
                lambda: (
                    catalog.read_one("SELECT state FROM tag_runs WHERE batch_id=?", (batch,))[0]
                    == "PUBLISHED"
                )
            )
            assert len(created) == 1
            assert created[0].pages >= 3
        await until(lambda: not api.data_root_lease_held)

    asyncio.run(check())


def test_resume_while_worker_is_retiring_preserves_wakeup(tmp_path, monkeypatch):
    identity, batch = prepare(tmp_path)
    fake_encoder(monkeypatch)
    monkeypatch.setattr(recognition, "approved_rules", lambda space, db: (RULE,))
    entered, release, retiring, finish_retire = (threading.Event() for _ in range(4))
    original_encode = FakeEncoder.encode

    def hold(self, texts):
        entered.set()
        assert release.wait(12)
        return original_encode(self, texts)

    monkeypatch.setattr(FakeEncoder, "encode", hold)
    app = create_app(settings=ApiSettings.create(data_root=tmp_path, session_token="fixture"))
    api = app.state.api
    original_retire = api._retire_tag_worker

    def retire(worker):
        retiring.set()
        assert finish_retire.wait(12)
        return original_retire(worker)

    monkeypatch.setattr(api, "_retire_tag_worker", retire)

    async def check():
        try:
            async with app.router.lifespan_context(app):
                await until(entered.is_set)
                catalog = api.service().catalog
                TagRunner(catalog, identity).pause(batch)
                release.set()
                await until(retiring.is_set)
                worker = api._tag_worker
                TagRunner(catalog, identity).resume(batch)
                api.start_tag_incremental_after_lock()
                assert api._tag_worker is worker
                finish_retire.set()
                await until(
                    lambda: (
                        catalog.read_one("SELECT state FROM tag_runs WHERE batch_id=?", (batch,))[0]
                        == "PUBLISHED"
                    )
                )
        finally:
            release.set()
            finish_retire.set()
        await until(lambda: not api.data_root_lease_held)

    asyncio.run(check())
