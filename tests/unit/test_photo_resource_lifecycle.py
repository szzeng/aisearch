from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "probe",
    [
        "photo_timeline_auto_restore.js",
        "photo_timeline_person_resume_probe.js",
        "photo_timeline_adapter_race_probe.js",
        "photo_resource_entry_probe.js",
    ],
)
def test_photo_resource_lifecycle_probe(probe: str) -> None:
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, str(Path("tests/unit") / probe)],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
