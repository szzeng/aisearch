"""Context timeline positioning and reverse paging in the shared UI."""
import shutil
import subprocess
from pathlib import Path


def test_context_window_and_reverse_paging():
    node = shutil.which("node")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run([node, "tests/unit/photo_timeline_context_probe.js"], cwd=root,
                            capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr
