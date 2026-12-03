from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from photo_search.api.settings import ApiSettings
from photo_search.app import create_app
from photo_search.map_engine_preferences import read


@pytest.mark.parametrize("legacy", [False, True])
def test_lifespan_freezes_default_before_first_catalog_open(tmp_path, monkeypatch, legacy):
    root = tmp_path / "data"
    catalog = root / "catalog" / "catalog.db"
    if legacy:
        import sqlite3

        from photo_search.catalog.migrate import migrate_database
        migrate_database(catalog, data_root=root)
        with sqlite3.connect(catalog) as conn:
            conn.execute("DELETE FROM metadata WHERE key='catalog_bootstrap_generation'")
    app = create_app(settings=ApiSettings.create(data_root=root, session_token="synthetic"))
    api = app.state.api
    monkeypatch.setattr(api, "embedding_candidate_manager", lambda: SimpleNamespace(recover_after_lock=lambda: None))
    def create_catalog():
        catalog.parent.mkdir(parents=True, exist_ok=True)
        catalog.touch(exist_ok=True)
    monkeypatch.setattr(api, "recover_clock_rollback_after_lock", create_catalog)
    monkeypatch.setattr(api, "recover_smart_refreshes_after_lock", lambda: None)
    monkeypatch.setattr(api, "resume_retention_cleanup_after_lock", lambda: None)
    monkeypatch.setattr(api, "start_automatic_retention_cleanup", lambda: None)
    monkeypatch.setattr(api, "start_place_cover_warming", lambda: None)
    if not legacy:
        assert not root.exists(), "create_app must remain free of disk I/O"
    async def run():
        async with app.router.lifespan_context(app):
            assert read(root)["engine"] == ("baidu" if legacy else "maplibre")
        assert read(root)["engine"] == ("baidu" if legacy else "maplibre")
    asyncio.run(run())


def test_startup_preference_write_failure_keeps_app_available(tmp_path, monkeypatch):
    from photo_search import map_engine_preferences

    root = tmp_path / "data"
    app = create_app(settings=ApiSettings.create(data_root=root, session_token="synthetic"))
    api = app.state.api
    monkeypatch.setattr(map_engine_preferences, "initialize", lambda *_: (_ for _ in ()).throw(OSError("failure")))
    monkeypatch.setattr(api, "embedding_candidate_manager", lambda: SimpleNamespace(recover_after_lock=lambda: None))
    def create_catalog():
        path = root / "catalog" / "catalog.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    monkeypatch.setattr(api, "recover_clock_rollback_after_lock", create_catalog)
    monkeypatch.setattr(api, "recover_smart_refreshes_after_lock", lambda: None)
    monkeypatch.setattr(api, "resume_retention_cleanup_after_lock", lambda: None)
    monkeypatch.setattr(api, "start_automatic_retention_cleanup", lambda: None)
    monkeypatch.setattr(api, "start_place_cover_warming", lambda: None)
    async def run():
        async with app.router.lifespan_context(app):
            assert api.map_preferences_init_failed
            assert (root / "catalog" / "catalog.db").exists()
    asyncio.run(run())


def test_first_start_preference_write_failure_then_restart_recovers_new_identity(tmp_path, monkeypatch):
    from photo_search import map_engine_preferences
    from photo_search.catalog.migrate import migrate_database

    root = tmp_path / "data"
    def make_app():
        app = create_app(settings=ApiSettings.create(data_root=root, session_token="synthetic"))
        api = app.state.api
        monkeypatch.setattr(api, "embedding_candidate_manager", lambda: SimpleNamespace(recover_after_lock=lambda: None))
        monkeypatch.setattr(api, "recover_clock_rollback_after_lock", lambda: migrate_database(data_root=root))
        monkeypatch.setattr(api, "recover_smart_refreshes_after_lock", lambda: None)
        monkeypatch.setattr(api, "resume_retention_cleanup_after_lock", lambda: None)
        monkeypatch.setattr(api, "start_automatic_retention_cleanup", lambda: None)
        monkeypatch.setattr(api, "start_place_cover_warming", lambda: None)
        return app
    first = make_app()
    original = map_engine_preferences.os.replace
    def fail_preference(src, dst):
        if str(dst).endswith("map-engine.json"):
            raise OSError("synthetic preference failure")
        return original(src, dst)
    monkeypatch.setattr(map_engine_preferences.os, "replace", fail_preference)
    async def run_first():
        async with first.router.lifespan_context(first):
            assert first.state.api.map_preferences_init_failed
    asyncio.run(run_first())
    assert not (root / "settings" / "map-engine.json").exists()
    monkeypatch.setattr(map_engine_preferences.os, "replace", original)
    second = make_app()
    async def run_second():
        async with second.router.lifespan_context(second):
            assert not second.state.api.map_preferences_init_failed
            assert read(root)["engine"] == "maplibre"
    asyncio.run(run_second())
