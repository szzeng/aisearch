import io
import sqlite3
import sys

import pytest
from PIL import Image

from photo_search.catalog.db import Catalog
from photo_search.catalog.image_policy import is_image_path
from photo_search.catalog.video import (
    is_supported_video_path,
    media_asset_sql,
    media_filter_sql,
    photo_asset_sql,
)
from photo_search.media import video
from photo_search.media.video import VideoProcessCancelled, VideoProcessError, parse_probe
from photo_search.media.video_store import publish_video_facts
from photo_search.taken_time.contract import civil_key


def test_only_mp4_is_supported_video_and_never_an_image():
    assert is_supported_video_path(r"folder\clip.MP4")
    assert not is_supported_video_path("folder.mp4/clip.mov")
    assert not is_supported_video_path("clip.m4v")
    assert not is_image_path("clip.MP4")


def test_media_membership_is_source_scoped_before_pagination():
    connection = sqlite3.connect(":memory:")
    try:
        connection.executescript("CREATE TABLE assets(asset_id INTEGER PRIMARY KEY);"
                                 "CREATE TABLE file_locations(asset_id INTEGER,source_id INTEGER,"
                                 "relative_path TEXT);"
                                 "CREATE INDEX idx_file_locations_asset ON file_locations(asset_id);")
        connection.executemany("INSERT INTO assets VALUES (?)", [(1,), (2,), (3,), (4,), (5,)])
        connection.executemany("INSERT INTO file_locations VALUES (?,?,?)", [
            (1, 1, "one.MP4"), (2, 1, "two.mov"), (3, 1, "three.jpg"),
            (1, 2, "one.mov"), (4, 2, "four.mp4"),
        ])
        predicate, params = media_asset_sql(source_id=1)
        assert connection.execute(f"SELECT asset_id FROM assets a WHERE {predicate} "
                                  "ORDER BY asset_id LIMIT 2", params).fetchall() == [(1,), (3,)]
        photo, params = photo_asset_sql(source_id=1)
        assert connection.execute(f"SELECT asset_id FROM assets a WHERE {photo}", params).fetchall() == [(3,)]
        global_predicate, params = media_asset_sql()
        assert connection.execute(f"SELECT asset_id FROM assets a WHERE {global_predicate} "
                                  "ORDER BY asset_id", params).fetchall() == [(1,), (3,), (4,), (5,)]
    finally:
        connection.close()


def test_video_filter_uses_asset_key_and_no_filter_adds_no_video_probe():
    connection = sqlite3.connect(":memory:")
    try:
        connection.executescript("CREATE TABLE assets(asset_id INTEGER PRIMARY KEY,sha256 TEXT);"
                                 "CREATE TABLE asset_video_metadata(asset_id INTEGER PRIMARY KEY,"
                                 "input_revision TEXT,video_codec TEXT,duration_ms INTEGER,width INTEGER,height INTEGER);")
        plain, plain_args = media_filter_sql()
        plain_plan = connection.execute("EXPLAIN QUERY PLAN SELECT a.asset_id FROM assets a WHERE " + plain,
                                        plain_args).fetchall()
        assert not any("vm" in str(row[3]) for row in plain_plan)
        filtered, args = media_filter_sql(codec="h264", duration_min_ms=1000, resolution="hd")
        plan = connection.execute("EXPLAIN QUERY PLAN SELECT a.asset_id FROM assets a WHERE " + filtered,
                                  args).fetchall()
        assert any("SEARCH vm USING INTEGER PRIMARY KEY" in str(row[3]) for row in plan)
    finally:
        connection.close()


def test_container_metadata_and_zero_gps():
    facts = parse_probe({
        "streams": [{"codec_type": "video", "codec_name": "hevc", "width": 1920,
                     "height": 1080, "avg_frame_rate": "30000/1001",
                     "side_data_list": [{"rotation": -90}]}],
        "format": {"duration": "1.234", "tags": {
            "com.apple.quicktime.creationdate": "2025-01-02T03:04:05+08:00",
            "com.apple.quicktime.location.ISO6709": "+00.0000+000.0000/",
            "com.apple.quicktime.model": "Camera",
        }},
    })
    assert facts.supported_codec
    assert (facts.duration_ms, facts.width, facts.height) == (1234, 1920, 1080)
    assert (facts.fps_num, facts.fps_den, facts.rotation) == (30000, 1001, 270)
    assert facts.capture_time_sort == civil_key(2025, 1, 2, 3, 4, 5)
    assert facts.timezone_offset == 480
    assert (facts.latitude, facts.longitude, facts.camera) == (0.0, 0.0, "Camera")


def test_unknown_timezone_invalid_gps_and_unsupported_codec():
    facts = parse_probe({"streams": [{"codec_type": "video", "codec_name": "vp9",
                                       "avg_frame_rate": "0/0"}],
                         "format": {"duration": "NaN", "tags": {
                             "creation_time": "2025-01-02T03:04:05",
                             "location": "+91.0+001.0/"}}})
    assert not facts.supported_codec
    assert facts.capture_time_sort is None
    assert facts.gps_raw == "+91.0+001.0/"
    assert facts.latitude is facts.longitude is None
    assert facts.duration_ms is facts.fps_num is facts.fps_den is None


def test_container_time_falls_back_to_valid_explicit_zone():
    facts = parse_probe({"format": {"tags": {
        "com.apple.quicktime.creationdate": "2025-01-02T03:04:05",
        "creation_time": "2025-01-02T03:04:05Z"}}})
    assert facts.timezone_offset == 0
    assert facts.capture_time_raw == "2025-01-02T03:04:05Z"


def test_subprocess_timeout_cancel_and_output_bound(tmp_path):
    args = [sys.executable, "-c", "import time; time.sleep(10)"]
    with pytest.raises(VideoProcessError, match="timed out"):
        video._run_bounded(args, scratch_dir=tmp_path, timeout_seconds=0.1,
                           max_output_bytes=1024, cancelled=lambda: False)
    with pytest.raises(VideoProcessCancelled):
        video._run_bounded(args, scratch_dir=tmp_path, timeout_seconds=5,
                           max_output_bytes=1024, cancelled=lambda: True)
    with pytest.raises(VideoProcessError, match="output exceeds"):
        video._run_bounded([sys.executable, "-c", "print('x'*10000)"], scratch_dir=tmp_path,
                           timeout_seconds=5, max_output_bytes=100, cancelled=lambda: False)


def test_remote_unc_is_never_submitted_to_ffmpeg():
    from pathlib import Path

    from photo_search.media.video_processing import _is_local_path

    assert not _is_local_path(Path(r"\\server\share\movie.mp4"))


def test_probe_refuses_a_non_mp4_container(tmp_path, monkeypatch):
    monkeypatch.setattr(video, "_run_bounded", lambda *args, **kwargs: b'{"format":{"format_name":"avi"}}')
    with pytest.raises(VideoProcessError, match="not an MP4"):
        video.probe_video(tmp_path / "fake.mp4", ffprobe=tmp_path / "ffprobe.exe", scratch_dir=tmp_path)


def test_poster_retries_black_frame_and_records_position(tmp_path, monkeypatch):
    def jpeg(color):
        output = io.BytesIO()
        Image.new("RGB", (16, 16), color).save(output, format="JPEG")
        return output.getvalue()

    calls = []
    def run(arguments, **kwargs):
        calls.append(arguments)
        return jpeg("black" if len(calls) == 1 else "white")
    monkeypatch.setattr(video, "_run_bounded", run)
    _, position = video.extract_poster(tmp_path / "file.mp4", ffmpeg=tmp_path / "ffmpeg.exe",
                                       scratch_dir=tmp_path)
    assert position == 2000
    assert len(calls) == 2
    assert all("file,pipe" in call and "-nostdin" in call for call in calls)


def test_poster_cancellation_is_not_retried(tmp_path, monkeypatch):
    def run(*args, **kwargs):
        raise VideoProcessCancelled("cancelled")
    monkeypatch.setattr(video, "_run_bounded", run)
    with pytest.raises(VideoProcessCancelled):
        video.extract_poster(tmp_path / "file.mp4", ffmpeg=tmp_path / "ffmpeg.exe",
                             scratch_dir=tmp_path)


def test_short_video_poster_and_face_share_recorded_frame(tmp_path, monkeypatch):
    output = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(output, format="JPEG")
    calls = []

    def run(arguments, **kwargs):
        calls.append(arguments)
        return output.getvalue()

    monkeypatch.setattr(video, "_run_bounded", run)
    _, position = video.extract_poster(tmp_path / "file.mp4", ffmpeg=tmp_path / "ffmpeg.exe",
                                       scratch_dir=tmp_path, duration_ms=598)
    assert position == 299
    video.extract_face_frame(tmp_path / "file.mp4", ffmpeg=tmp_path / "ffmpeg.exe",
                             scratch_dir=tmp_path, poster_time_ms=position)
    assert [call[call.index("-ss") + 1] for call in calls] == ["0.299", "0.299"]


def test_face_frame_reuses_recorded_poster_time_and_single_stream(tmp_path, monkeypatch):
    output = io.BytesIO()
    Image.new("RGB", (1280, 720), "white").save(output, format="JPEG")
    calls = []

    def run(arguments, **kwargs):
        calls.append(arguments)
        return output.getvalue()

    monkeypatch.setattr(video, "_run_bounded", run)
    payload = video.extract_face_frame(tmp_path / "file.mp4", ffmpeg=tmp_path / "ffmpeg.exe",
                                       scratch_dir=tmp_path, poster_time_ms=2000, stream_index=3)
    assert payload == output.getvalue()
    assert len(calls) == 1
    assert calls[0][calls[0].index("-ss") + 1] == "2"
    assert calls[0][calls[0].index("-map") + 1] == "0:3"
    assert "min(1280,iw)" in calls[0][calls[0].index("-vf") + 1]


def test_facts_are_revision_bound_idempotent_and_invalidate_cursors(tmp_path):
    facts = parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                         "format": {"tags": {"creation_time": "2025-01-02T03:04:05Z",
                                              "location": "+00.0+000.0/"}}})
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) "
                       "VALUES(1,'synthetic','synthetic://1','ONLINE')")
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) "
                       "VALUES(1,?,4,1,'ACTIVE')", ("a" * 64,))
            db.execute("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,"
                       "path_key,size,mtime_ns,availability) VALUES(1,1,1,'a.mp4','a.mp4',4,5,'PRESENT')")
        def save(*, mtime=5, video_facts=facts):
            with catalog.write() as db:
                return publish_video_facts(db, asset_id=1, location_id=1, input_revision="a" * 64,
                                           observed_size=4, observed_mtime_ns=mtime, facts=video_facts,
                                           poster_time_ms=1000, now_ms=123)
        assert not save(mtime=6)
        assert catalog.read_one("SELECT COUNT(*) FROM asset_video_metadata")[0] == 0
        before = catalog.read_one("SELECT revision FROM catalog_filter_revision")[0]
        assert save()
        after = catalog.read_one("SELECT revision FROM catalog_filter_revision")[0]
        assert after == before + 1
        geo = catalog.read_one("SELECT geo_fact_id,fact_revision,latitude,longitude,source "
                               "FROM asset_media_geo_facts WHERE asset_id=1")
        assert tuple(geo)[1:] == (1, 0.0, 0.0, "VIDEO_CONTAINER_GPS")
        assert catalog.read_one("SELECT time_source FROM asset_media_time_facts WHERE asset_id=1")[0] == "VIDEO_CONTAINER"
        map_before = catalog.read_one("SELECT revision FROM map_member_revision")[0]
        assert save()
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == after
        assert catalog.read_one("SELECT revision FROM map_member_revision")[0] == map_before
        changed = parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                               "format": {"tags": {"creation_time": "2025-01-02T03:04:05Z",
                                                    "location": "+01.0+001.0/"}}})
        assert save(video_facts=changed)
        geo2 = catalog.read_one("SELECT geo_fact_id,fact_revision FROM asset_media_geo_facts WHERE asset_id=1")
        assert geo2[0] != geo[0] and geo2[1] == 2
        assert catalog.read_one("SELECT revision FROM map_member_revision")[0] == map_before + 1
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == after
        # Changing only a technical filter must invalidate existing scoped cursors.
        technical = parse_probe({"streams": [{"codec_type": "video", "codec_name": "hevc",
                                               "width": 1920, "height": 1080}],
                                 "format": {"duration": "1.5", "tags": {
                                     "creation_time": "2025-01-02T03:04:05Z",
                                     "location": "+01.0+001.0/"}}})
        assert save(video_facts=technical)
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == after + 1
        assert catalog.read_one("SELECT cause FROM catalog_filter_revision")[0] == "VIDEO_METADATA_CHANGED"
        assert save(video_facts=technical)
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == after + 1


def test_poster_cache_gc_recognizes_only_stale_or_retired_content(tmp_path):
    from photo_search.storage import _is_media_candidate, _retention_media_candidates

    digest = "a" * 64
    current = tmp_path / "thumbnails" / "video-poster@1" / "aa" / "aa" / (digest + ".jpg")
    old = tmp_path / "thumbnails" / "video-poster@2" / "aa" / "aa" / (digest + ".jpg")
    for path in (current, old):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"cached")
    assert _is_media_candidate(current, tmp_path, 2**62) is None
    assert _is_media_candidate(old, tmp_path, 2**62) is not None
    candidates, uncertain = _retention_media_candidates(tmp_path, sha256=digest, face_crop_keys=[])
    assert not uncertain
    assert {candidate.path for candidate in candidates} == {current, old}


@pytest.mark.parametrize("zone", ["+00:99", "+08:00:00.5", "+14:01", "-12:01", "-00:00", "-0000"])
def test_invalid_or_unknown_timezone_offsets_are_not_trusted(zone):
    facts = parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                         "format": {"tags": {"creation_time": "2025-01-02T03:04:05" + zone}}})
    assert facts.capture_time_sort is None and facts.timezone_offset is None


@pytest.mark.parametrize("zone, minutes", [("Z", 0), ("+00:00", 0), ("+0800", 480), ("+08:00", 480),
                                           ("-12:00", -720), ("+14:00", 840)])
def test_valid_timezone_offsets_are_preserved(zone, minutes):
    facts = parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                         "format": {"tags": {"creation_time": "2025-01-02T03:04:05" + zone}}})
    from datetime import datetime, timedelta
    expected = datetime(2025, 1, 2, 3, 4, 5) + timedelta(minutes=480-minutes)
    assert facts.capture_time_sort == civil_key(expected.year, expected.month, expected.day, expected.hour, expected.minute, expected.second)
    assert facts.timezone_offset == minutes


def test_invalid_high_priority_time_falls_back_to_valid_tag():
    facts = parse_probe({"format": {"tags": {
        "com.apple.quicktime.creationdate": "2025-01-02T03:04:05+00:99",
        "creation_time": "2025-01-02T03:04:05Z"}}})
    assert facts.timezone_offset == 0 and facts.capture_time_raw.endswith("Z")


def test_poster_recovery_attempts_only_recorded_time(tmp_path, monkeypatch):
    output = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(output, format="JPEG")
    calls = []
    def run(arguments, **_kwargs):
        calls.append(arguments[arguments.index("-ss") + 1])
        return output.getvalue()
    monkeypatch.setattr(video, "_run_bounded", run)
    _, at = video.extract_poster(tmp_path / "file.mp4", ffmpeg=tmp_path / "ffmpeg.exe",
                                 scratch_dir=tmp_path, preferred_time_ms=2000)
    assert calls == ["2"] and at == 2000


def test_search_video_facts_use_bounded_locations_and_valid_content_identity():
    from photo_search.api.routes import _attach_video_hit_facts

    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.executescript(
        "CREATE TABLE assets(asset_id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL);"
        "CREATE TABLE asset_video_metadata(asset_id INTEGER PRIMARY KEY,input_revision TEXT,duration_ms INTEGER);"
        "CREATE TABLE file_locations(asset_id INTEGER,relative_path TEXT);"
        "CREATE INDEX idx_file_locations_asset ON file_locations(asset_id);"
    )
    try:
        connection.executemany("INSERT INTO assets VALUES(?,?)", [(i, str(i) * 64) for i in range(1, 7)])
        connection.executemany("INSERT INTO file_locations VALUES(?,?)", [
            (1, "clip.MP4"), (2, "photo.jpg"), (3, "clip.mp4"), (3, "photo.jpg"),
            (4, "stale.mp4"), (5, "no-video.jpg"),
        ])
        connection.executemany("INSERT INTO asset_video_metadata VALUES(?,?,?)", [
            (4, "old", 9999), (5, "5" * 64, 12500),
        ])
        statements = []
        connection.set_trace_callback(lambda sql: statements.append(sql) if "FROM assets a " in sql else None)

        class MiniCatalog:
            def read_all(self, sql, params):
                return connection.execute(sql, params).fetchall()

        hits = [{"asset_id": i} for i in range(1, 7)]
        _attach_video_hit_facts(MiniCatalog(), hits)
        assert (hits[0]["media_type"], hits[0]["duration_ms"]) == ("video", None)
        assert "media_type" not in hits[1] and "media_type" not in hits[2]
        assert (hits[3]["media_type"], hits[3]["duration_ms"]) == ("video", None)
        assert (hits[4]["media_type"], hits[4]["duration_ms"]) == ("video", 12500)
        assert "media_type" not in hits[5]
        assert len(statements) == 1
        plan = [row["detail"] for row in connection.execute("EXPLAIN QUERY PLAN " + statements[0])]
        assert any("idx_file_locations_asset" in part for part in plan)
        _attach_video_hit_facts(MiniCatalog(), [])
        assert len(statements) == 1
    finally:
        connection.close()


@pytest.mark.parametrize("raw,expected,zone", [
    ("2024-12-31T23:00:00.123Z", (2025, 1, 1, 7, 0, 0, 123), 0),
    ("2025-03-01T00:00:00+09:00", (2025, 2, 28, 23, 0, 0, 0), 540),
    ("2025-01-02T23:00:00-05:00", (2025, 1, 3, 12, 0, 0, 0), -300),
    ("2025-01-02T03:00:00+08:00", (2025, 1, 2, 3, 0, 0, 0), 480),
    ("0001-01-01T00:00:00+07:00", (1, 1, 1, 1, 0, 0, 0), 420),
    ("0001-01-01T00:00:00+08:00", (1, 1, 1, 0, 0, 0, 0), 480),
])
def test_beijing_container_time(raw, expected, zone):
    saved_raw, key, saved_zone = video._time(raw)
    assert (saved_raw, key, saved_zone) == (raw, civil_key(*expected), zone)
    assert video.recorded_capture_time_valid(raw, key, zone)
    assert not video.recorded_capture_time_valid(raw, key, zone + 1)


def test_unrepresentable_beijing_time_preserves_raw_but_is_not_trusted():
    raw = "9999-12-31T23:00:00Z"
    assert video._time(raw) == (raw, None, 0)
    assert not video.recorded_capture_time_valid(raw, None, 0)
    facts = parse_probe({"format": {"tags": {"creation_time": raw}}})
    assert (facts.capture_time_raw, facts.capture_time_sort, facts.timezone_offset) == (raw, None, None)
    valid = "2025-01-02T03:04:05+08:00"
    facts = parse_probe({"format": {"tags": {"com.apple.quicktime.creationdate": raw, "creation_time": valid}}})
    assert (facts.capture_time_raw, facts.capture_time_sort, facts.timezone_offset) == (valid, civil_key(2025,1,2,3,4,5), 480)
    facts = parse_probe({"format": {"tags": {"com.apple.quicktime.creationdate": raw, "creation_time": "bad"}}})
    assert (facts.capture_time_raw, facts.capture_time_sort, facts.timezone_offset) == (raw, None, None)
