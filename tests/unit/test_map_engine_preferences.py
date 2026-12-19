"""Preference isolation, compatibility, validation, and atomic replacement."""
import json

import pytest

from photo_search import baidu_map_provider_config
from photo_search import map_engine_preferences as prefs
from photo_search.map_provider_config import MapProviderConfigError


def test_legacy_engine_normalizes_and_preserves_baidu_view(tmp_path):
    assert prefs.read(tmp_path) == {"engine": "baidu", "views": {}}
    baidu_map_provider_config.write(tmp_path, default_layer="hybrid")
    target = tmp_path / "settings" / "map-engine.json"
    target.write_text(json.dumps({"engine": "maplibre", "views": {
        "baidu": {"center": [113, 22], "zoom": 12},
        "maplibre": {"center": [-179, 0], "zoom": 3}}}), encoding="utf-8")
    assert prefs.read(tmp_path) == {"engine": "baidu", "views": {"baidu": {"center": [113, 22], "zoom": 12}}}
    prefs.write(tmp_path, engine="baidu")
    assert json.loads(target.read_text(encoding="utf-8")) == prefs.read(tmp_path)
    assert baidu_map_provider_config.read(tmp_path)["default_layer"] == "hybrid"
    with pytest.raises(MapProviderConfigError):
        prefs.write(tmp_path, engine="maplibre")


@pytest.mark.parametrize("view", [None, {"center": [181, 0], "zoom": 4},
                                  {"center": [0, 0], "zoom": float("nan")},
                                  {"center": [False, 0], "zoom": 4},
                                  {"center": [0, 0], "zoom": 20}])
def test_invalid_view_does_not_write(tmp_path, view):
    prefs.write(tmp_path, engine="baidu")
    target = tmp_path / "settings" / "map-engine.json"
    before = target.read_bytes()
    with pytest.raises(MapProviderConfigError):
        prefs.write(tmp_path, view_engine="baidu", view=view)
    assert target.read_bytes() == before


def test_corruption_and_replace_failure_preserve_existing_file(tmp_path, monkeypatch):
    prefs.write(tmp_path, engine="baidu")
    target = tmp_path / "settings" / "map-engine.json"
    before = target.read_bytes()
    def fail(*_args):
        raise OSError("controlled failure")
    monkeypatch.setattr(prefs.os, "replace", fail)
    with pytest.raises(OSError):
        prefs.write(tmp_path, engine="baidu")
    assert target.read_bytes() == before
    assert not list(target.parent.glob(".map-engine-*.tmp"))
    target.write_text(json.dumps({"engine": "bad", "views": {}}), encoding="utf-8")
    before = target.read_bytes()
    with pytest.raises(MapProviderConfigError):
        prefs.write(tmp_path, engine="baidu")
    assert target.read_bytes() == before


def test_concurrent_updates_remain_valid(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    def update(zoom):
        prefs.write(tmp_path, view_engine="baidu", view={"center": [0, 0], "zoom": zoom})
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(update, range(4, 14)))
    assert prefs.read(tmp_path)["views"]["baidu"]["zoom"] in range(4, 14)


def test_first_start_freezes_defaults_before_catalog_exists(tmp_path):
    root = tmp_path / "new"
    assert prefs.initialize(root)["engine"] == "baidu"
    catalog = root / "catalog" / "catalog.db"
    catalog.parent.mkdir(parents=True)
    catalog.write_bytes(b"synthetic catalog marker")
    assert prefs.initialize(root)["engine"] == "baidu"
    prefs.write(root, engine="baidu")
    assert prefs.initialize(root)["engine"] == "baidu"


def test_existing_empty_catalog_without_baidu_key_defaults_to_baidu(tmp_path):
    catalog = tmp_path / "catalog" / "catalog.db"
    catalog.parent.mkdir()
    import sqlite3

    from photo_search.catalog.migrate import migrate_database
    migrate_database(catalog, data_root=tmp_path)
    with sqlite3.connect(catalog) as conn:
        conn.execute("DELETE FROM metadata WHERE key='catalog_bootstrap_generation'")
    assert prefs.initialize(tmp_path)["engine"] == "baidu"
    assert prefs.read(tmp_path)["engine"] == "baidu"
