"""The viewer handles reverse geocoder results and stale callbacks."""
import subprocess


def test_viewer_baidu_address_results():
    subprocess.run(["node", "tests/unit/fixtures/p4_viewer_address_probe.js"], check=True, timeout=10)
