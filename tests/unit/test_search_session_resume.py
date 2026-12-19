import shutil
import subprocess
from pathlib import Path


def test_search_session_resume_lifecycle():
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, "tests/unit/search_session_resume_probe.cjs"],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr
