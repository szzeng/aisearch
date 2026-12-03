from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from photo_search.api.map_api import _bounded_grid


def test_parent_grid_retains_minimum_cover(monkeypatch):
    import photo_search.api.map_api as map_api

    monkeypatch.setattr(map_api, "MAX_GRID_CELLS", 1)
    rows = [(0, 0, 2, 1., 1., 1., 1., 9, 2., 2.),
            (1, 0, 1, 2., 2., 2., 2., 4, 2., 2.)]
    merged, level = _bounded_grid(rows, 1)
    assert level == 0
    assert merged[0][2] == 3 and merged[0][7] == 4


def test_thumbnail_queue_and_layer_behavior():
    root = Path(__file__).resolve().parents[2]
    subprocess.run([shutil.which("node"), "tests/unit/fixtures/p4_map_thumbnail_probe.js"],
                   cwd=root, check=True, capture_output=True, text=True, timeout=20)


def test_baidu_uses_persisted_coordinates_without_reconversion():
    subprocess.run([shutil.which("node"), "tests/unit/fixtures/p4_baidu_persisted_coordinates_probe.js"],
                   check=True, capture_output=True, text=True, encoding="utf-8")


def test_baidu_automatic_preparation_does_not_start_after_page_hide():
    subprocess.run([shutil.which("node"), "tests/unit/fixtures/p4_baidu_preparation_race_probe.js"],
                   check=True, capture_output=True, text=True, encoding="utf-8", timeout=15)

def test_baidu_preparation_pauses_and_resumes_saved_batches():
    subprocess.run([shutil.which("node"), "tests/unit/fixtures/p4_baidu_pause_resume_probe.js"],
                   check=True, capture_output=True, text=True, encoding="utf-8", timeout=15)

def test_baidu_automatic_preparation_starts_without_opening_settings():
    subprocess.run([shutil.which("node"), "tests/unit/fixtures/p4_baidu_auto_prepare_probe.js"],
                   check=True, capture_output=True, text=True, encoding="utf-8", timeout=15)
