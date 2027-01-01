import shutil
import subprocess
from pathlib import Path


def test_search_tag_filter_requests():
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, "tests/unit/search_tag_filter_probe.cjs"],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert "tag search request checks passed" in result.stdout


def test_search_tag_picker_race():
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, "tests/unit/search_tag_picker_probe.cjs"],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert "tag picker race checks passed" in result.stdout


def test_search_tag_entry():
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, "tests/unit/search_tag_entry_probe.cjs"],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert "tag entry checks passed" in result.stdout


def test_search_tag_replay_and_stale_window():
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, "tests/unit/search_tag_replay_probe.cjs"],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert "tag replay and stale-window checks passed" in result.stdout
