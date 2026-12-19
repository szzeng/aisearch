import shutil
import subprocess
from pathlib import Path


def test_map_loading_delays_failures_cancellation_and_conflicts():
    result = subprocess.run([shutil.which("node"), "tests/unit/fixtures/p4_map_stall_probe.js"], cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
