"""Synthetic cross-document returns to the album from global and scoped search."""

import shutil
import subprocess
from pathlib import Path


def test_search_browse_return() -> None:
    node = shutil.which("node")
    assert node
    result = subprocess.run(
        [node, "tests/unit/search_browse_return_probe.cjs"],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        encoding="utf-8",
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
