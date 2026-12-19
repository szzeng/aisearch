"""Selected map markers use current identity and reject late conversion results."""
import subprocess


def test_selected_map_marker_race_and_reuse():
    subprocess.run(["node", "tests/unit/fixtures/p4_map_selected_probe.js"], check=True, timeout=10)
