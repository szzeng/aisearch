"""Focus survives a mismatched map snapshot and targets the final list."""
import subprocess


def test_map_focus_survives_snapshot_retry():
    subprocess.run(["node", "tests/unit/fixtures/p4_map_focus_retry_probe.js"], check=True, timeout=10)
