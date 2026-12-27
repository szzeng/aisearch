import subprocess
from pathlib import Path


def test_event_ui_continues_until_stopped_or_page_hidden():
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


def test_event_groups_titles_collection_name_and_return_scroll():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_groups_probe.js'], cwd=root, check=True, timeout=15)


def test_event_viewer_returns_to_last_photo_without_focus_race():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_viewer_return_probe.js'], cwd=root, check=True, timeout=15)


def test_event_save_conflict_stays_in_detail_and_stale_returns_to_list():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_save_conflict_probe.js'], cwd=root, check=True, timeout=15)


def test_event_four_hour_midnight_long_candidate_and_missing_return_anchor():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_review_probe.js'], cwd=root, check=True, timeout=15)


def test_event_enrichment_cover_fallback_and_people_once():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_enrichment_probe.js'], cwd=root, check=True, timeout=15)


def test_manual_cover_and_temporary_hide_flow():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_manual_probe.js'], cwd=root, check=True, timeout=15)


def test_save_disables_cover_hide_and_paging_until_finished():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_save_mutex_probe.js'], cwd=root, check=True, timeout=15)


def test_event_people_incrementally_deduplicate_all_pages():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_people_all_probe.js'], cwd=root, check=True, timeout=15)


def test_event_people_failure_does_not_block_event_and_can_retry():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_people_failure_probe.js'], cwd=root, check=True, timeout=15)


def test_event_delete_dialog_blocks_page_and_media_actions_until_resolved():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_delete_mutex_probe.js'], cwd=root, check=True, timeout=15)


def test_ignored_event_list_and_restore_flow():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_ignored_probe.js'], cwd=root, check=True, timeout=15)


def test_ignored_list_rejects_late_scan_and_serializes_restore():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_ignored_race_probe.js'], cwd=root, check=True, timeout=15)


def test_event_uses_shared_timeline_and_cover_beyond_first_page():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_timeline_mount_probe.js'], cwd=root, check=True, timeout=15)


def test_browser_history_reopens_ignored_list_and_event_detail():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_history_probe.js'], cwd=root, check=True, timeout=15)


def test_history_reopens_ignored_timeline_after_leaving():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_history_timeline_probe.js'], cwd=root, check=True, timeout=15)


def test_event_detail_stale_races_and_direct_url_buttons():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_detail_edges_probe.js'], cwd=root, check=True, timeout=15)


def test_continuous_scan_cancellation_races_and_bounded_stall():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_continuous_race_probe.js'], cwd=root, check=True, timeout=15)


def test_continuous_scan_busy_retry_and_interrupted_older_scope():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_scan_busy_probe.js'], cwd=root, check=True, timeout=15)


def test_filtered_candidates_are_collapsed_and_restorable():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_suppressed_probe.js'], cwd=root, check=True, timeout=15)


def test_automatic_scan_preserves_filtered_panel_and_resumes_after_restore():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_auto_restore_probe.js'], cwd=root, check=True, timeout=15)


def test_stop_during_restore_does_not_interrupt_human_decision():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_auto_restore_probe.js', 'stop-during-restore'], cwd=root, check=True, timeout=15)


def test_restore_failure_remains_visible_when_scan_resumes():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_auto_restore_probe.js', 'restore-error'], cwd=root, check=True, timeout=15)


def test_event_timeline_retries_busy_and_cancels_waits():
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(['node', 'tests/unit/photo_events_timeline_busy_probe.js'], cwd=root, check=True, timeout=15, capture_output=True, text=True)
    assert 'TIMELINE_BUSY_PROBE_COMPLETE' in result.stdout


def test_suppressed_preview_pagination_and_stale_cursor():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_events_suppressed_pages_probe.js'], cwd=root, check=True, timeout=15)

def test_viewer_return_recheck_rejects_old_pending_session() -> None:
    subprocess.run(['node', 'tests/unit/photo_timeline_return_session_probe.js'], cwd=Path(__file__).resolve().parents[2], check=True, timeout=15)
