"""Map context return keeps its original cell and asset identity."""
import shutil
import subprocess
from pathlib import Path


def test_map_context_restore_probe():
    node = shutil.which("node")
    assert node
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run([node, "tests/unit/fixtures/p4_map_context_restore_probe.js"], cwd=root,
                            capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr
