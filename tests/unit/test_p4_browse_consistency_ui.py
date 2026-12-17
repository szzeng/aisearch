"""Behavior checks for shared media cards and memories navigation."""
import shutil
import subprocess
from pathlib import Path


def test_browse_consistency_behaviors():
    node = shutil.which("node")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run([node, str(root / "tests/unit/fixtures/browse_consistency_probe.js")],
                            cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
