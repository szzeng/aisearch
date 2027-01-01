import shutil
import subprocess
from pathlib import Path


def test_album_tag_filter_ui_probe():
    root = Path(__file__).resolve().parents[2]
    node = shutil.which("node")
    assert node, "Node is required for the UI probe"
    result = subprocess.run([node, "tests/unit/album_tag_filter_ui_probe.js"], cwd=root, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
