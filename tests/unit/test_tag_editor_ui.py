import subprocess
from pathlib import Path


def test_tag_editor_controller():
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        ["node", "tests/unit/fixtures/tag_editor_probe.js"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "tag editor probe passed" in result.stdout
