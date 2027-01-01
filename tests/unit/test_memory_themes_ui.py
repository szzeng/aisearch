import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("probe", ["ui", "event_host", "route"])
def test_memory_themes(probe):
    root = Path(__file__).resolve().parents[2]
    node = shutil.which("node")
    assert node, "Node is required for the UI probe"
    result = subprocess.run(
        [node, f"tests/unit/memory_themes_{probe}_probe.js"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_missing_theme_contract_blocks_packaged_smoke():
    from tools.diagnostics.packaged_api_smoke import summarize

    problem = "memory and event theme contracts"
    assert problem in summarize({"checks": {"tag_memory_api_contract": False}})
    assert problem not in summarize({"checks": {"tag_memory_api_contract": True}})
