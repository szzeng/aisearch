"""Map-point lookup remains scoped to the latest viewer and user drag."""
import subprocess


def test_map_point_viewer_lookup_races():
    subprocess.run(["node", "tests/unit/fixtures/p4_map_open_race_probe.js"], check=True, timeout=10)
