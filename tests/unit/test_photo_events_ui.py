import subprocess
from pathlib import Path


def test_event_ui_limits_scans_and_stops_in_background():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_ui_probe.js'], cwd=root, check=True, timeout=15)


def test_event_ui_detail_viewer_save_and_bounded_paging():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_flow_probe.js'], cwd=root, check=True, timeout=15)


def test_event_switch_clears_stale_photos_even_when_new_request_fails():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_stale_probe.js'], cwd=root, check=True, timeout=15)


def test_open_event_viewer_is_disabled_until_revalidated_after_background():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_viewer_probe.js'], cwd=root, check=True, timeout=15)


def test_event_scan_progress_and_legacy_wording():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_progress_probe.js'], cwd=root, check=True, timeout=15)


def test_stale_completed_scan_reloads_current_range_without_rescanning():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_progress_stale_probe.js'], cwd=root, check=True, timeout=15)
