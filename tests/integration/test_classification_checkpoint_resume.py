"""Recovery and atomic invalidation of semantic classification checkpoints."""

from __future__ import annotations

import pytest

from integration.test_p4_02y_library_refresh import MANIFEST, RefreshEnv, StubPinnedAdapter
from photo_search.indexing import semantic
from photo_search.refresh import classification_checkpoint as checkpoints
from photo_search.refresh import pipeline
from photo_search.refresh.state import RefreshStatus


def build(catalog, adapter, scope=1):
    status = RefreshStatus(refresh_id="resume-test", source_ids=[1], batch_size=2, started_at_ms=0)
    return pipeline._semantic_build_stage(
        catalog,
        status,
        scopes=[scope],
        content_delta=set(),
        delta_overflow=False,
        encoder_factory=lambda: adapter,
        manifest_path=MANIFEST,
        device="auto",
        device_policy="cpu_allowed",
        cancel_check=None,
    )


def test_resume_after_catalog_reopen_and_round_cap(tmp_path, monkeypatch):
    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=6, adapter=adapter, manifest=MANIFEST)
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 1)
    service = env.factory()
    try:
        first = build(service.catalog, adapter)
        assert first["reason"] == "CLASSIFICATION_INCOMPLETE"
        assert checkpoints.summary(service.catalog.connection, 1)["checked"] == 2
        service.close()
        service = env.factory()
        calls = []
        original = semantic.semantic_selection

        def selection(*args, **kwargs):
            calls.append(kwargs["after_asset_id"])
            return original(*args, **kwargs)

        monkeypatch.setattr(semantic, "semantic_selection", selection)
        monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 100)
        second = build(service.catalog, adapter)
        assert calls[0] == 2
        assert second["backlog_confirmed"] == 6
        assert len(adapter.image_calls) == 6
        assert checkpoints.summary(service.catalog.connection, 1)["state"] == "COMPLETE"
    finally:
        service.close()
        env.close()


def test_registration_before_checkpoint_crash_replays_without_duplicates(tmp_path, monkeypatch):
    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=4, adapter=adapter, manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    original = checkpoints.commit

    def crash(*args, **kwargs):
        raise RuntimeError("injected crash after enqueue")

    monkeypatch.setattr(checkpoints, "commit", crash)
    try:
        with pytest.raises(RuntimeError, match="injected"):
            build(service.catalog, adapter)
        assert checkpoints.summary(service.catalog.connection, 1)["checked"] == 0
        assert (
            service.catalog.read_one("SELECT COUNT(*) FROM jobs WHERE task_type='image_embedding'")[
                0
            ]
            == 2
        )
        service.close()
        service = env.factory()
        monkeypatch.setattr(checkpoints, "commit", original)
        result = build(service.catalog, adapter)
        assert result["backlog_confirmed"] == 4
        assert len(adapter.image_calls) == 4
        assert (
            service.catalog.read_one("SELECT COUNT(*) FROM jobs WHERE task_type='image_embedding'")[
                0
            ]
            == 4
        )
    finally:
        service.close()
        env.close()


def test_atomic_rewind_append_and_concurrent_commit_refusal(tmp_path):
    env = RefreshEnv.build(tmp_path, photos=3, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    try:
        catalog = service.catalog
        value, raw = checkpoints.begin(
            catalog, 1, space_id="s", processor_id="p", generation_id="g"
        )
        value.update(last_asset_id=3, checked=3, classified=2, excluded=1, state="COMPLETE")
        raw = checkpoints.commit(catalog, 1, raw, value)
        assert raw
        with pytest.raises(RuntimeError):
            with catalog.write() as conn:
                checkpoints.invalidate(conn, 1, 2, now_ms=1)
                raise RuntimeError("rollback")
        assert checkpoints.raw_value(catalog.connection, 1) == raw
        with catalog.write() as conn:
            checkpoints.invalidate(conn, 1, 5, now_ms=2)
        assert checkpoints.summary(catalog.connection, 1)["state"] == "PARTIAL"
        assert checkpoints.commit(catalog, 1, raw, value) is None
        with catalog.write() as conn:
            checkpoints.invalidate(conn, 1, 2, now_ms=3)
        item = checkpoints.parse(checkpoints.raw_value(catalog.connection, 1))
        assert item["last_asset_id"] == 1
        assert item["state"] == "RECHECK_REQUIRED" and item["checked"] == 0
    finally:
        service.close()
        env.close()


def test_global_and_source_identity_corruption_and_selector_version(tmp_path, monkeypatch):
    env = RefreshEnv.build(tmp_path, photos=1, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    try:
        catalog = service.catalog
        source, raw = checkpoints.begin(
            catalog, 1, space_id="s", processor_id="p", generation_id="g"
        )
        source.update(last_asset_id=9, checked=9, state="COMPLETE")
        checkpoints.commit(catalog, 1, raw, source)
        global_value, global_raw = checkpoints.begin(
            catalog, None, space_id="s", processor_id="p", generation_id="g"
        )
        global_value.update(last_asset_id=7, checked=7, state="COMPLETE")
        checkpoints.commit(catalog, None, global_raw, global_value)
        with catalog.write() as conn:
            checkpoints.invalidate(conn, 1, 5, now_ms=5)
        assert checkpoints.parse(checkpoints.raw_value(catalog.connection, 1))["last_asset_id"] == 4
        assert (
            checkpoints.parse(checkpoints.raw_value(catalog.connection, None))["last_asset_id"] == 4
        )
        reset, _ = checkpoints.begin(
            catalog, 1, space_id="changed", processor_id="p", generation_id="g"
        )
        assert reset["last_asset_id"] == 0
        with catalog.write() as conn:
            conn.execute("UPDATE metadata SET value='broken' WHERE key=?", (checkpoints.key(None),))
        reset, _ = checkpoints.begin(
            catalog, None, space_id="s", processor_id="p", generation_id="g"
        )
        assert reset["last_asset_id"] == 0
        monkeypatch.setattr(checkpoints, "SELECTOR_VERSION", 2)
        reset, _ = checkpoints.begin(
            catalog, 1, space_id="changed", processor_id="p", generation_id="g"
        )
        assert reset["last_asset_id"] == 0
    finally:
        service.close()
        env.close()


def test_scan_shared_binding_append_missing_restore_and_delete(tmp_path):
    from conftest import write_jpeg

    env = RefreshEnv.build(tmp_path, photos=3, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    try:
        catalog = service.catalog
        for scope in (1, None):
            value, raw = checkpoints.begin(
                catalog, scope, space_id="s", processor_id="p", generation_id="g"
            )
            value.update(last_asset_id=3, checked=3, classified=3, state="COMPLETE")
            assert checkpoints.commit(catalog, scope, raw, value)
        # A new position can bind to an existing older asset, not an appended ID.
        (env.library / "duplicate.jpg").write_bytes((env.library / "photo-000.jpg").read_bytes())
        service.run_scan(1)
        for scope in (1, None):
            item = checkpoints.parse(checkpoints.raw_value(catalog.connection, scope))
            assert item["last_asset_id"] == 0 and item["state"] == "RECHECK_REQUIRED"
        for scope in (1, None):
            value, raw = checkpoints.begin(
                catalog, scope, space_id="s", processor_id="p", generation_id="g"
            )
            value.update(last_asset_id=3, checked=3, classified=3, state="COMPLETE")
            assert checkpoints.commit(catalog, scope, raw, value)
        write_jpeg(env.library / "new.jpg", noise=973)
        service.run_scan(1)
        item = checkpoints.parse(checkpoints.raw_value(catalog.connection, 1))
        assert item["last_asset_id"] == 3 and item["state"] == "PARTIAL"
        (env.library / "photo-001.jpg").unlink()
        service.run_scan(1)
        item = checkpoints.parse(checkpoints.raw_value(catalog.connection, 1))
        assert item["last_asset_id"] == 1 and item["state"] == "RECHECK_REQUIRED"
        # Re-register the same file and then delete its source: both scope cursors remain safe.
        write_jpeg(env.library / "photo-001.jpg", noise=2)
        service.run_scan(1)
        service.delete_source(1)
        assert checkpoints.raw_value(catalog.connection, 1) is None
        assert (
            checkpoints.parse(checkpoints.raw_value(catalog.connection, None))["last_asset_id"] == 0
        )
    finally:
        service.close()
        env.close()


def test_global_request_uses_its_own_cursor(tmp_path):
    from integration.test_p4_02y_i_source_build import run

    env = RefreshEnv.build(tmp_path, photos=3, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    try:
        result = run(env, mode="build")
        assert result["stages"]["semantic"]["scopes"] == [None]
        assert checkpoints.summary(env.service().catalog.connection, None)["state"] == "COMPLETE"
        assert checkpoints.summary(env.service().catalog.connection, 1)["state"] == "NOT_STARTED"
        run(env, mode="build", source_ids=[1])
        assert checkpoints.summary(env.service().catalog.connection, 1)["state"] == "COMPLETE"
        assert checkpoints.summary(env.service().catalog.connection, None)["state"] == "COMPLETE"
        assert len(env.adapter.image_calls) == 3
    finally:
        env.close()


def test_missing_sample_overflow_resets_source_and_global(tmp_path):
    from photo_search.catalog import store

    env = RefreshEnv.build(tmp_path, photos=3, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    try:
        catalog = service.catalog
        for scope in (1, None):
            value, raw = checkpoints.begin(
                catalog, scope, space_id="s", processor_id="p", generation_id="g"
            )
            value.update(last_asset_id=3, checked=3, classified=3, state="COMPLETE")
            checkpoints.commit(catalog, scope, raw, value)
        scan = service.start_scan(1)["scan_id"]
        with catalog.write() as conn:
            result = store.reconcile_missing_detail(
                conn, source_id=1, scan_id=int(scan), sample_limit=1
            )
        assert result["truncated"]
        assert checkpoints.parse(checkpoints.raw_value(catalog.connection, 1))["last_asset_id"] == 0
        assert (
            checkpoints.parse(checkpoints.raw_value(catalog.connection, None))["last_asset_id"] == 0
        )
    finally:
        service.close()
        env.close()


def test_all_excluded_checkpoint_survives_reopen(tmp_path, monkeypatch):
    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=5, adapter=adapter, manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 1)
    monkeypatch.setattr(semantic, "image_eligibility", lambda path: (False, "UNSUPPORTED"))
    try:
        assert build(service.catalog, adapter)["reason"] == "CLASSIFICATION_INCOMPLETE"
        assert checkpoints.summary(service.catalog.connection, 1)["excluded"] == 2
        service.close()
        service = env.factory()
        monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 100)
        result = build(service.catalog, adapter)
        info = checkpoints.summary(service.catalog.connection, 1)
        assert info["state"] == "COMPLETE" and info["excluded"] == 5
        assert result["checked"] == 3 and not adapter.image_calls
    finally:
        service.close()
        env.close()


def test_recovered_video_poster_rewinds_classification(tmp_path, monkeypatch):
    from photo_search.media import video_processing
    from photo_search.media.video import parse_probe

    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=1, adapter=adapter, manifest=MANIFEST)
    service = env.factory()
    try:
        (env.library / "clip.mp4").write_bytes(b"synthetic video")
        service.run_scan(1)
        row = service.catalog.read_one(
            "SELECT asset_id FROM file_locations WHERE relative_path='clip.mp4'"
        )
        asset_id = int(row[0])
        first = build(service.catalog, adapter)
        assert first["classification_excluded"] == 1
        before = checkpoints.parse(checkpoints.raw_value(service.catalog.connection, 1))
        assert before["state"] == "COMPLETE" and before["last_asset_id"] == asset_id
        runtime = tmp_path / "runtime"
        runtime.mkdir()
        (runtime / "ffmpeg.exe").touch()
        (runtime / "ffprobe.exe").touch()
        monkeypatch.setattr(
            video_processing,
            "probe_video",
            lambda *a, **k: parse_probe(
                {"streams": [{"codec_type": "video", "codec_name": "h264"}]}
            ),
        )
        monkeypatch.setattr(
            video_processing, "extract_poster", lambda *a, **k: (b"synthetic poster", 1000)
        )
        assert (
            video_processing.prepare_asset(
                service.catalog, asset_id, source_ids=[1], cancelled=lambda: False, runtime=runtime
            )
            == "READY"
        )
        after = checkpoints.parse(checkpoints.raw_value(service.catalog.connection, 1))
        assert after["state"] == "RECHECK_REQUIRED" and after["last_asset_id"] == asset_id - 1
        result = build(service.catalog, adapter)
        assert result["backlog_confirmed"] == 2
        assert len(adapter.image_calls) == 2
    finally:
        service.close()
        env.close()


def test_full_restart_scan_change_restart_then_complete(tmp_path, monkeypatch):
    from conftest import write_jpeg

    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=5, adapter=adapter, manifest=MANIFEST)
    service = env.factory()
    monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
    monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 1)
    try:
        assert build(service.catalog, adapter)["reason"] == "CLASSIFICATION_INCOMPLETE"
        assert checkpoints.summary(service.catalog.connection, 1)["checked"] == 2
        service.close()
        service = env.factory()
        write_jpeg(env.library / "photo-000.jpg", noise=777)
        service.run_scan(1)
        item = checkpoints.parse(checkpoints.raw_value(service.catalog.connection, 1))
        assert item["state"] == "RECHECK_REQUIRED" and item["last_asset_id"] == 0
        service.close()
        service = env.factory()
        monkeypatch.setattr(pipeline, "BUILD_ROUND_CAP", 100)
        result = build(service.catalog, adapter)
        assert result["backlog_confirmed"] == 5
        assert len(adapter.image_calls) == 5
        assert checkpoints.summary(service.catalog.connection, 1)["state"] == "COMPLETE"
    finally:
        service.close()
        env.close()


def test_global_marker_refuses_new_source_between_completion_and_mark(tmp_path, monkeypatch):
    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=1, adapter=adapter, manifest=MANIFEST)
    service = env.factory()
    original_commit = checkpoints.commit
    injected = []
    try:
        other = tmp_path / "new-source"
        other.mkdir()

        def commit_then_register(catalog, scope, raw, value):
            result = original_commit(catalog, scope, raw, value)
            if scope is None and value["state"] == "COMPLETE" and not injected:
                injected.append(True)
                service.register_source(display_name="new", root_path=other)
            return result

        monkeypatch.setattr(checkpoints, "commit", commit_then_register)
        result = build(service.catalog, adapter, scope=None)
        assert result["reason"] == "CLASSIFICATION_INCOMPLETE"
        assert (
            service.catalog.read_one("SELECT value FROM metadata WHERE key='source_build:2'")
            is None
        )
    finally:
        service.close()
        env.close()


def test_global_rejects_source_registered_before_classification(tmp_path):
    adapter = StubPinnedAdapter()
    env = RefreshEnv.build(tmp_path, photos=1, adapter=adapter, manifest=MANIFEST)
    service = env.factory()
    try:
        expected = checkpoints.identity(service.catalog.connection, None, "", "", "")[
            "root_fingerprint"
        ]
        other = tmp_path / "new-source"
        other.mkdir()
        service.register_source(display_name="new", root_path=other)
        status = RefreshStatus(
            refresh_id="new-root", source_ids=None, batch_size=2, started_at_ms=0
        )
        result = pipeline._semantic_build_stage(
            service.catalog,
            status,
            scopes=[None],
            content_delta=set(),
            delta_overflow=False,
            encoder_factory=lambda: adapter,
            manifest_path=MANIFEST,
            device="auto",
            device_policy="cpu_allowed",
            cancel_check=None,
            global_root_fingerprint=expected,
        )
        assert result["reason"] == "CLASSIFICATION_INCOMPLETE"
        assert (
            service.catalog.read_one("SELECT value FROM metadata WHERE key='source_build:2'")
            is None
        )
    finally:
        service.close()
        env.close()


def test_lightweight_summaries_validate_model_and_read_metadata_once(tmp_path):
    env = RefreshEnv.build(tmp_path, photos=1, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    try:
        catalog = service.catalog
        for scope in (1, None):
            value, raw = checkpoints.begin(
                catalog, scope, space_id="s", processor_id="p", generation_id="g"
            )
            value.update(last_asset_id=1, checked=1, classified=1, state="COMPLETE")
            checkpoints.commit(catalog, scope, raw, value)
        traces = []
        catalog.connection.set_trace_callback(traces.append)
        sources = service.list_sources()
        global_value, per_source = checkpoints.summaries(
            catalog.connection,
            sources,
            {"space_id": "other", "processor_id": "p", "generation_id": "g"},
        )
        catalog.connection.set_trace_callback(None)
        assert global_value["state"] == "RECHECK_REQUIRED"
        assert per_source["1"]["state"] == "RECHECK_REQUIRED"
        assert len([sql for sql in traces if "FROM metadata" in sql]) == 1
        missing, per_source = checkpoints.summaries(catalog.connection, sources, None)
        assert missing["state"] == per_source["1"]["state"] == "UNAVAILABLE"
        assert checkpoints.summary(catalog.connection, 1, binding=None)["state"] == "UNAVAILABLE"
        assert checkpoints.summary(catalog.connection, 1)["state"] == "COMPLETE"
    finally:
        service.close()
        env.close()


def test_live_photo_repeat_work_is_measured_on_synthetic_stills(tmp_path, monkeypatch):
    from photo_search.refresh import live_photo

    env = RefreshEnv.build(tmp_path, photos=3, adapter=StubPinnedAdapter(), manifest=MANIFEST)
    service = env.factory()
    try:
        import builtins

        calls = []
        real_open = builtins.open

        def observed_open(path, *args, **kwargs):
            if str(path).lower().endswith(".jpg"):
                calls.append(str(path))
            return real_open(path, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", observed_open)
        google_checked = []
        apple_checked = []
        results = []
        for _ in range(2):
            google = []
            apple = []
            g = live_photo.discover_google_jpegs(
                service.catalog,
                scopes=[1],
                build=True,
                progress_callback=google.append,
                cancel_check=None,
                pause_control=None,
            )
            a = live_photo.discover_apple_pairs(
                service.catalog,
                scopes=[1],
                build=True,
                progress_callback=apple.append,
                cancel_check=None,
                pause_control=None,
            )
            results.append((g["processed"], a["processed"]))
            google_checked.append(google[-1])
            apple_checked.append(apple[-1])
        assert google_checked == apple_checked == [3, 3]
        assert results == [(3, 3), (0, 3)]
        assert len(calls) == 3
    finally:
        service.close()
        env.close()
