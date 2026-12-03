"""Bounded adapter, stale selection, and cleanup regression."""
import subprocess


def test_maplibre_engine_lifecycle_and_bounds():
    result = subprocess.run(
        ["node", "tests/unit/fixtures/p4_maplibre_engine_probe.js"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    assert result.stdout == "ok"
