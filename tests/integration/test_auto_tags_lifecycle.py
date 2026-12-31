"""C2 app lifecycle using a real isolated catalog and synthetic Lance rows."""

from __future__ import annotations

import asyncio
import threading

from photo_search.api.settings import ApiSettings
from photo_search.app import create_app
from photo_search.catalog.db import Catalog
from photo_search.tags import create_personal, members
from photo_search.tags.incremental import IncrementalRunner, SparseLanceReader
from photo_search.tags.runs import Rule
from tests.integration.test_auto_tags_runs import SPACE, finish, runner, seed, tag_id


async def until(condition):
    async with asyncio.timeout(12):
        while not condition():
            await asyncio.sleep(0.02)


def prepare(root):
    identity, _ = seed(root)
    with Catalog.open(data_root=root) as catalog:
        with catalog.write() as db:
            db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=1")
        manual = runner(catalog, identity)
        run = manual.start(SPACE, [Rule("T099", ("sun",), 0.8)])
        assert finish(manual, run)["state"] == "PUBLISHED"
        tag = tag_id(catalog, "T099")
        assert members(catalog.connection, identity, tag) == []
        IncrementalRunner(catalog).configure(enabled=True)
        # This existing low ID becomes visible after the original pass, before restart.
        with catalog.write() as db:
            db.execute("UPDATE file_locations SET availability='PRESENT' WHERE asset_id=1")
            assert db.execute("SELECT asset_id FROM tag_incremental_queue").fetchone()[0] == 1
    return identity, tag


def test_disabled_default_does_not_start_tag_worker(tmp_path):
    app = create_app(settings=ApiSettings.create(data_root=tmp_path, session_token="fixture"))
    api = app.state.api
    api.start_tag_incremental_after_lock()
    assert api._service is None

    async def check():
        async with app.router.lifespan_context(app):
            assert api.data_root_lease_held
            assert api._tag_worker is None
        await until(lambda: not api.data_root_lease_held)

    asyncio.run(check())


def test_restart_advances_while_foreground_can_read_and_write(tmp_path, monkeypatch):
    identity, tag = prepare(tmp_path)
    app = create_app(settings=ApiSettings.create(data_root=tmp_path, session_token="fixture"))
    api = app.state.api
    entered, release = threading.Event(), threading.Event()
    original = SparseLanceReader.read
    calls = []

    def hold(self, expected):
        calls.append(expected)
        entered.set()
        assert release.wait(12)
        return original(self, expected)

    monkeypatch.setattr(SparseLanceReader, "read", hold)

    async def check():
        async with app.router.lifespan_context(app):
            try:
                await until(entered.is_set)
                worker = api._tag_worker
                api.start_tag_incremental_after_lock()
                assert worker is not None and worker is api._tag_worker
                catalog = api.service().catalog
                assert members(catalog.connection, identity, tag) == []
                assert create_personal(catalog, identity, "前台", request_id="during-read")
            finally:
                release.set()
            await until(lambda: members(catalog.connection, identity, tag) == [1])
            assert calls == [{1: 1}]
        await until(lambda: not api.data_root_lease_held)
        assert not worker._thread.is_alive()

    asyncio.run(check())


def test_shutdown_keeps_root_until_inflight_batch_exits(tmp_path, monkeypatch):
    prepare(tmp_path)
    app = create_app(settings=ApiSettings.create(data_root=tmp_path, session_token="fixture"))
    api = app.state.api
    entered, release = threading.Event(), threading.Event()

    def hold(self):
        entered.set()
        assert release.wait(12)
        return False

    monkeypatch.setattr(IncrementalRunner, "run_once", hold)

    async def check():
        try:
            async with app.router.lifespan_context(app):
                await until(entered.is_set)
            assert api.shutdown_requested.is_set()
            assert api.data_root_lease_held
        finally:
            release.set()
        await until(lambda: not api.data_root_lease_held)
        assert api._shutdown_complete.is_set()

    asyncio.run(check())
