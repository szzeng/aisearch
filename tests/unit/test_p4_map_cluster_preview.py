from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def test_map_cluster_preview_paging():
    root = Path(__file__).resolve().parents[2]
    subprocess.run([shutil.which("node"), "tests/unit/fixtures/p4_map_cluster_preview_probe.js"],
                   cwd=root, check=True, capture_output=True, text=True, timeout=20)
