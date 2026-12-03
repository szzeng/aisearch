from __future__ import annotations

import subprocess


def test_delayed_map_initialization_survives_sort_change():
    result = subprocess.run(["node", "tests/unit/fixtures/p4_map_init_race_probe.js"],
                            capture_output=True, text=True, encoding="utf-8", check=True)
    assert result.stdout == "ok"
