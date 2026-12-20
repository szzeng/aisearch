import shutil
import subprocess
from pathlib import Path


def test_source_statistics_cache_storage_and_identity() -> None:
    node = shutil.which("node")
    assert node
    result = subprocess.run(
        [node, "tests/unit/source_statistics_cache_test.js"],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_source_statistics_manual_refresh_behavior() -> None:
    node = shutil.which("node")
    assert node
    result = subprocess.run(
        [node, "tests/unit/source_statistics_behavior_test.js"],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_source_statistics_full_scan_invalidates_shared_snapshots() -> None:
    node = shutil.which("node")
    assert node
    result = subprocess.run(
        [node, "tests/unit/source_statistics_scan_test.js"],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_source_statistics_list_identity_and_degraded_storage() -> None:
    node = shutil.which("node")
    assert node
    result = subprocess.run(
        [node, "tests/unit/source_statistics_identity_test.js"],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_source_statistics_overview_batch_and_recovery() -> None:
    node = shutil.which("node")
    assert node
    result = subprocess.run(
        [node, "tests/unit/source_statistics_overview_test.js"],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_source_statistics_preserves_rename_during_refresh() -> None:
    node = shutil.which("node")
    assert node
    result = subprocess.run(
        [node, "tests/unit/source_statistics_rename_test.js"],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_scan_poll_identity_and_stale_response():
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    assert node is not None
    result = subprocess.run([node, "tests/unit/scan_poll_responsiveness_test.js"],
                            cwd=Path(__file__).resolve().parents[2], capture_output=True,
                            text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
