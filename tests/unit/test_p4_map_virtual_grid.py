import json
import subprocess


def test_virtual_grid_bounds_and_recycles_in_both_directions():
    result = subprocess.run(
        ["node", "tests/unit/fixtures/p4_map_virtual_grid_probe.js"],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    observed = json.loads(result.stdout)
    assert observed["count"] == 2400
    assert all(item["tiles"] <= 30 for item in observed["rows"])
    assert observed["removed"]
    assert observed["focusMigrated"]
    assert observed["forward"]["prevented"]
    assert observed["forward"]["to"] == observed["forward"]["from"] + 1
    assert observed["backward"]["prevented"]
    assert observed["backward"]["to"] == observed["backward"]["from"] - 1
    assert max(observed["bottom"]) == 2399
    assert min(observed["top"]) == 0
    assert observed["bottom"] == sorted(observed["bottom"])
    assert observed["top"] == sorted(observed["top"])
