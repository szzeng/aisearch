"""Video registration and preparation with isolated files and a fake decoder."""

from pathlib import Path

from p2_search_fixtures import build_library

from photo_search.ingestion.scanner import SCAN_MODE_FAST, execute_scan
from photo_search.media import video_processing
from photo_search.media.video import parse_probe
from photo_search.media.video_store import publish_video_facts
from photo_search.refresh.pipeline import _photo_enrichment_ids, _resolver_stage, _video_stage
from photo_search.refresh.progress import _photo_scope


def test_scan_registers_mp4_and_preparation_reuses_poster(tmp_path: Path, monkeypatch):
    library = build_library(tmp_path, ("photo.jpg",))
    try:
        video = library.root / "clip.MP4"
        original = b"synthetic video bytes"
        video.write_bytes(original)
        (library.root / "clip.mov").write_bytes(b"ignored")
        library.clock.advance(61_000)
        execute_scan(library.service, library.source_id, mode=SCAN_MODE_FAST)
        row = library.catalog.read_one("SELECT asset_id FROM file_locations WHERE relative_path='clip.MP4'")
        assert row is not None
        assert library.catalog.read_one("SELECT 1 FROM file_locations WHERE relative_path='clip.mov'") is None
        runtime = tmp_path / "runtime"
        runtime.mkdir()
        (runtime / "ffmpeg.exe").touch()
        (runtime / "ffprobe.exe").touch()
        calls = []
        def probe(*args, **kwargs):
            calls.append("probe")
            return parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}]})
        def poster(*args, **kwargs):
            calls.append("poster")
            return b"test jpeg", 1000
        monkeypatch.setattr(video_processing, "probe_video", probe)
        monkeypatch.setattr(video_processing, "extract_poster", poster)
        args = dict(source_ids=[library.source_id], cancelled=lambda: False, runtime=runtime)
        assert video_processing.prepare_asset(library.catalog, int(row[0]), **args) == "READY"
        assert video_processing.prepare_asset(library.catalog, int(row[0]), **args) == "REUSED"
        assert calls == ["probe", "poster"]
        assert video.read_bytes() == original
        photo_id = library.assets["photo.jpg"]
        assert _photo_enrichment_ids(library.catalog, {int(row[0]), photo_id}) == {photo_id}
        sql, parameters = _photo_scope(library.source_id)
        assert [int(item[0]) for item in library.catalog.read_all(sql, parameters)] == [photo_id]
    finally:
        library.close()


def test_mp4_original_range_head_and_placeholder(api_env):
    video = api_env.library / "movie.mp4"
    video.write_bytes(b"0123456789synthetic-video")
    api_env.scan(api_env.register_source()["source_id"])
    asset_id = api_env.first_asset_id()

    async def scenario(client):
        await api_env.authenticate(client)
        original = f"/api/v1/assets/{asset_id}/original"
        response = await client.get(original, headers={"Range": "bytes=2-5"})
        assert response.status_code == 206 and response.content == b"2345"
        assert response.headers["content-type"] == "video/mp4"
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["content-range"] == "bytes 2-5/25"
        head = await client.head(original)
        assert head.status_code == 200 and head.headers["etag"] == response.headers["etag"]
        assert head.headers["cache-control"] == "no-store"
        detail = await client.get(f"/api/v1/assets/{asset_id}")
        assert detail.status_code == 200 and detail.json()["media_type"] == "video"
        poster = await client.get(f"/api/v1/assets/{asset_id}/thumbnail")
        assert poster.status_code == 200 and poster.headers["content-type"].startswith("image/svg+xml")
        assert poster.headers["cache-control"] == "no-store"

    api_env.scenario(scenario)


def test_published_poster_head_and_304_do_not_read_bytes(api_env, monkeypatch):
    from photo_search.media.video_processing import POSTER_SPEC

    (api_env.library / "movie.mp4").write_bytes(b"synthetic video")
    api_env.scan(api_env.register_source()["source_id"])
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id")
    with catalog.write() as db:
        assert publish_video_facts(
            db, asset_id=int(row["asset_id"]), location_id=int(row["location_id"]),
            input_revision=str(row["sha256"]), observed_size=int(row["size"]),
            observed_mtime_ns=int(row["mtime_ns"]), poster_time_ms=1000, now_ms=api_env.clock(),
            facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}]}),
        )
    cache = api_env.service.media_cache()
    poster = cache.artifact_path(spec=POSTER_SPEC, sha256=str(row["sha256"]))
    cache.publish(poster, b"synthetic poster")
    original_read = Path.read_bytes
    reads = []
    def counted(path):
        if path == poster:
            reads.append(path)
        return original_read(path)
    monkeypatch.setattr(Path, "read_bytes", counted)
    async def scenario(client):
        await api_env.authenticate(client)
        url = f"/api/v1/assets/{row['asset_id']}/thumbnail"
        head = await client.head(url)
        assert head.status_code == 200 and int(head.headers["content-length"]) == len(b"synthetic poster")
        response = await client.get(url, headers={"If-None-Match": head.headers["etag"]})
        assert response.status_code == 304 and not reads
    api_env.scenario(scenario)


def test_video_capture_time_timeline_pagination_and_revision(api_env):
    for number in range(3):
        (api_env.library / f"video-{number}.mp4").write_bytes(f"movie-{number}".encode())
    source_id = int(api_env.register_source()["source_id"])
    api_env.scan(source_id)
    rows = api_env.service.catalog.read_all(
        "SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id ORDER BY l.relative_path"
    )
    def update(row, day):
        with api_env.service.catalog.write() as db:
            assert publish_video_facts(
                db, asset_id=int(row["asset_id"]), location_id=int(row["location_id"]),
                input_revision=str(row["sha256"]), observed_size=int(row["size"]),
                observed_mtime_ns=int(row["mtime_ns"]), poster_time_ms=None, now_ms=api_env.clock(),
                facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                                   "format": {"tags": {"creation_time": f"2024-01-0{day}T01:00:00+08:00"}}}),
            )
    for number, row in enumerate(rows, 1):
        update(row, number)

    async def scenario(client):
        await api_env.authenticate(client)
        params = {"kind": "source", "source_id": source_id, "time_basis": "capture", "limit": 2}
        first = await client.get("/api/v1/timeline/assets", params=params)
        assert first.status_code == 200, first.text
        assert [r["asset_id"] for r in first.json()["assets"]] == [rows[2]["asset_id"], rows[1]["asset_id"]]
        cursor = first.json()["next_cursor"]
        second = await client.get("/api/v1/timeline/assets", params={**params, "cursor": cursor})
        assert second.status_code == 200, second.text
        assert [r["asset_id"] for r in second.json()["assets"]] == [rows[0]["asset_id"]]
        periods = await client.get("/api/v1/timeline/periods", params={"kind": "source", "source_id": source_id})
        assert periods.status_code == 200, periods.text
        assert periods.json()["counts"]["trusted"] == 3
        filtered = {**params, "capture_from": "2024-01-02T00:00:00",
                    "capture_to_exclusive": "2024-01-04T00:00:00", "video_codec": "h264"}
        page = await client.get("/api/v1/timeline/assets", params=filtered)
        assert page.status_code == 200, page.text
        assert [r["asset_id"] for r in page.json()["assets"]] == [rows[2]["asset_id"], rows[1]["asset_id"]]
        facets = await client.get("/api/v1/timeline/periods", params=filtered)
        assert facets.status_code == 200, facets.text
        assert facets.json()["counts"]["trusted"] == 2
        wrong_codec = await client.get("/api/v1/timeline/assets", params={**filtered, "video_codec": "hevc"})
        assert wrong_codec.status_code == 200 and wrong_codec.json()["assets"] == []
        unknown_duration = await client.get("/api/v1/timeline/assets", params={**filtered, "duration_min_ms": 0})
        assert unknown_duration.status_code == 200 and unknown_duration.json()["assets"] == []
        invalid_range = await client.get("/api/v1/timeline/assets", params={**filtered, "duration_min_ms": 5,
                                                                            "duration_max_ms": 4})
        assert invalid_range.status_code == 422
        invalid_date = await client.get("/api/v1/timeline/periods", params={**filtered,
            "capture_from": "2024-01-04T00:00:00", "capture_to_exclusive": "2024-01-02T00:00:00"})
        assert invalid_date.status_code == 422
        mismatched = await client.get("/api/v1/timeline/assets", params={**filtered, "cursor": cursor})
        assert mismatched.status_code == 409
        update(rows[0], 4)
        stale = await client.get("/api/v1/timeline/assets", params={**params, "cursor": cursor})
        assert stale.status_code == 409
    api_env.scenario(scenario)


def test_advanced_video_filters_facets_and_revision(api_env):
    for number in range(3):
        (api_env.library / f"advanced-{number}.mp4").write_bytes(f"advanced-{number}".encode())
    source_id = int(api_env.register_source()["source_id"])
    api_env.scan(source_id)
    rows = api_env.service.catalog.read_all(
        "SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id ORDER BY l.relative_path"
    )

    def publish(row, *, codec="h264", width=1920, seconds="10", day=1):
        facts = parse_probe({"streams": [{"codec_type": "video", "codec_name": codec,
                                           "width": width, "height": 720}],
                             "format": {"duration": seconds, "tags": {
                                 "creation_time": f"2024-01-0{day}T01:00:00Z"}}})
        with api_env.service.catalog.write() as db:
            assert publish_video_facts(db, asset_id=int(row["asset_id"]), location_id=int(row["location_id"]),
                input_revision=str(row["sha256"]), observed_size=int(row["size"]),
                observed_mtime_ns=int(row["mtime_ns"]), poster_time_ms=None, now_ms=api_env.clock(), facts=facts)

    publish(rows[0])
    publish(rows[1], day=2)
    publish(rows[2], codec="hevc", width=3840, seconds="20", day=3)

    async def scenario(client):
        await api_env.authenticate(client)
        params = {"kind": "source", "source_id": source_id, "media_type": "video", "video_codec": "h264",
                  "duration_min_ms": 10000, "duration_max_ms": 10000, "resolution": "fhd", "limit": 1}
        first = await client.get("/api/v1/timeline/assets", params=params)
        assert first.status_code == 200, first.text
        assert first.json()["assets"][0]["asset_id"] == rows[1]["asset_id"]
        cursor = first.json()["next_cursor"]
        facets = await client.get("/api/v1/timeline/periods", params=params)
        assert facets.status_code == 200 and facets.json()["counts"]["effective_total"] == 2
        for field in ("duration_min_ms", "duration_max_ms"):
            oversized = {"media_type": "video", field: "9223372036854775808"}
            for endpoint in ("assets", "periods"):
                refused = await client.get(f"/api/v1/timeline/{endpoint}", params=oversized)
                assert refused.status_code == 422, refused.text
        second = await client.get("/api/v1/timeline/assets", params={**params, "cursor": cursor})
        assert second.status_code == 200 and second.json()["assets"][0]["asset_id"] == rows[0]["asset_id"]
        wrong = await client.get("/api/v1/timeline/assets", params={**params, "resolution": "hd"})
        assert wrong.status_code == 200 and not wrong.json()["assets"]
        publish(rows[0], width=1280)
        stale = await client.get("/api/v1/timeline/assets", params={**params, "cursor": cursor})
        assert stale.status_code == 409
        after = await client.get("/api/v1/timeline/periods", params=params)
        assert after.status_code == 200 and after.json()["counts"]["effective_total"] == 1

    api_env.scenario(scenario)


def test_video_gps_is_available_to_map_and_geo_detail(api_env):
    (api_env.library / "geotagged.mp4").write_bytes(b"video with coordinates")
    source_id = int(api_env.register_source()["source_id"])
    api_env.scan(source_id)
    row = api_env.service.catalog.read_one(
        "SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id"
    )
    with api_env.service.catalog.write() as db:
        assert publish_video_facts(
            db, asset_id=int(row["asset_id"]), location_id=int(row["location_id"]),
            input_revision=str(row["sha256"]), observed_size=int(row["size"]),
            observed_mtime_ns=int(row["mtime_ns"]), poster_time_ms=1000, now_ms=api_env.clock(),
            facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                               "format": {"tags": {"location": "+00.0+000.0/",
                                                    "creation_time": "2024-05-01T12:00:00Z"}}}),
        )

    async def scenario(client):
        await api_env.authenticate(client)
        geo = await client.get(f"/api/v1/assets/{row['asset_id']}/geo")
        assert geo.status_code == 200, geo.text
        assert geo.json()["source"] == "VIDEO_CONTAINER_GPS"
        assert geo.json()["datum_status"] == "ASSUMED_WGS84"
        assert geo.json()["normalized_wgs84"]["latitude"] == 0
        page = await client.get("/api/v1/map/assets", params={"limit": 5})
        assert page.status_code == 200, page.text
        assert page.json()["total"] == 1
        assert page.json()["assets"][0]["asset_id"] == row["asset_id"]
        assert page.json()["assets"][0]["media_type"] == "video"
        assert page.json()["assets"][0]["duration_ms"] is None
        points = await client.get("/api/v1/map/points", params={"include_capture": "true"})
        assert points.status_code == 200, points.text
        assert points.json()["features"][0]["properties"]["cover_video_asset_id"] == row["asset_id"]
        ordered = await client.get("/api/v1/map/assets", params={"limit": 5, "order": "capture_time_desc"})
        assert ordered.status_code == 200, ordered.text
        assert ordered.json()["assets"][0]["capture_time"]["time_source"] == "VIDEO_CONTAINER"
    api_env.scenario(scenario)


def test_media_filters_apply_before_pages_and_search(api_env):
    api_env.add_photo("still.jpg")
    for name in ("one.mp4", "two.mp4"):
        (api_env.library / name).write_bytes(name.encode())
    api_env.scan(int(api_env.register_source()["source_id"]))
    rows = api_env.service.catalog.read_all(
        "SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id "
        "WHERE l.relative_path LIKE '%.mp4' ORDER BY l.relative_path"
    )
    for index, row in enumerate(rows):
        with api_env.service.catalog.write() as db:
            assert publish_video_facts(
                db, asset_id=int(row["asset_id"]), location_id=int(row["location_id"]),
                input_revision=str(row["sha256"]), observed_size=int(row["size"]),
                observed_mtime_ns=int(row["mtime_ns"]), poster_time_ms=1000, now_ms=api_env.clock(),
                facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264" if index == 0 else "hevc",
                                                "width": 1920 if index == 0 else 3840, "height": 1080}],
                                   "format": {"duration": "4" if index == 0 else "12"}}),
            )

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        params = {"media_type": "video", "video_codec": "hevc", "duration_min_ms": 10000, "resolution": "4k"}
        page = await client.get("/api/v1/assets", params=params)
        assert page.status_code == 200, page.text
        assert [item["asset_id"] for item in page.json()["assets"]] == [rows[1]["asset_id"]]
        search = await client.post("/api/v1/search/place-aware", headers=api_env.post_headers(csrf),
                                   json={"request_id": "video-filters", "original_query": "", **params})
        assert search.status_code == 200, search.text
        assert [item["asset_id"] for item in search.json()["hits"]] == [rows[1]["asset_id"]]
        first = await client.post("/api/v1/search/place-aware", headers=api_env.post_headers(csrf),
                                  json={"request_id": "video-page", "original_query": "",
                                        "media_type": "video", "page_size": 1})
        assert first.status_code == 200 and first.json()["next_cursor"]
        changed = await client.post("/api/v1/search/place-aware", headers=api_env.post_headers(csrf),
                                    json={"request_id": "video-page-next", "original_query": "",
                                          "media_type": "video", "video_codec": "hevc", "page_size": 1,
                                          "search_session_id": first.json()["search_session_id"],
                                          "cursor": first.json()["next_cursor"]})
        assert changed.status_code in (409, 422)
        photos = await client.get("/api/v1/assets", params={"media_type": "photo"})
        assert photos.status_code == 200 and len(photos.json()["assets"]) == 1
    api_env.scenario(scenario)


def test_unchanged_failed_video_is_retried_on_next_refresh(tmp_path, monkeypatch):
    library = build_library(tmp_path, ("photo.jpg",))
    try:
        (library.root / "retry.mp4").write_bytes(b"synthetic retry")
        library.clock.advance(61_000)
        execute_scan(library.service, library.source_id, mode=SCAN_MODE_FAST)
        row = library.catalog.read_one("SELECT asset_id FROM file_locations WHERE relative_path='retry.mp4'")
        calls = []
        def prepare(_catalog, asset_id, **kwargs):
            calls.append(asset_id)
            return "FAILED" if len(calls) == 1 else "READY"
        monkeypatch.setattr(video_processing, "prepare_asset", prepare)
        args = dict(scopes=[library.source_id], full=False, cancel_check=None, pause_control=None)
        first = _video_stage(library.catalog, content_delta={int(row[0])}, **args)
        second = _video_stage(library.catalog, content_delta=set(), **args)
        assert first["failed_assets"] == 1 and second["READY"] == 1
        assert calls == [int(row[0]), int(row[0])]
    finally:
        library.close()


def test_video_gps_is_resolved_by_existing_place_scheduler(tmp_path):
    from p2_dataset_fixtures import Harness, mini_spec

    from photo_search.places import revision, suggestions
    from photo_search.refresh.pipeline import _video_resolver_backlog
    from photo_search.refresh.progress import enrichment_counts

    harness = Harness(tmp_path)
    try:
        harness.install()
        (harness.library / "place.mp4").write_bytes(b"synthetic geotagged video")
        harness.scan()
        asset_id = harness.asset_id("place.mp4")
        row = harness.catalog.read_one("SELECT l.*,a.sha256 FROM file_locations l "
                                       "JOIN assets a ON a.asset_id=l.asset_id WHERE l.asset_id=?", (asset_id,))
        with harness.catalog.write() as db:
            assert publish_video_facts(
                db, asset_id=asset_id, location_id=int(row["location_id"]),
                input_revision=str(row["sha256"]), observed_size=int(row["size"]),
                observed_mtime_ns=int(row["mtime_ns"]), poster_time_ms=1000, now_ms=harness.clock(),
                facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                                   "format": {"tags": {"location": "+30.2741+120.1551/"}}}),
            )
        assert _resolver_stage(harness.catalog, harness.data_root, {asset_id})["steps"] > 0

        def place_counts():
            return enrichment_counts(harness.catalog, task_type="place_resolve", processor_id="geo-nearby-city@1")
        assert place_counts()["handled"] == 1
        fact = harness.catalog.read_one("SELECT geo_fact_id FROM asset_media_geo_facts WHERE asset_id=?", (asset_id,))
        resolution = suggestions.latest_resolution_row(harness.catalog.connection, asset_id)
        assert resolution is not None and resolution["geo_fact_id"] == fact["geo_fact_id"]
        predicate = suggestions.SUGGESTED_PREDICATE.format(alias="a")
        def suggested():
            return bool(harness.catalog.read_one(f"SELECT 1 FROM assets a WHERE a.asset_id=? AND {predicate}", (asset_id,)))
        assert suggested() and suggestions.suggestion_counts(harness.catalog.connection) == {"place_resolved": 1, "places_suggested": 1}
        previous_revision = revision.read_suggestion_revision(harness.catalog.connection)
        assert _video_resolver_backlog(harness.catalog, scopes=[harness.source_id], limit=10) == set()
        assert harness.catalog.read_one("SELECT COUNT(*) FROM asset_place_assignments WHERE asset_id=?", (asset_id,))[0] == 0
        with harness.catalog.write() as db:
            assert publish_video_facts(
                db, asset_id=asset_id, location_id=int(row["location_id"]),
                input_revision=str(row["sha256"]), observed_size=int(row["size"]),
                observed_mtime_ns=int(row["mtime_ns"]), poster_time_ms=1000, now_ms=harness.clock(),
                facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                                   "format": {"tags": {"location": "+30.3000+120.2000/"}}}),
            )
        assert suggestions.latest_resolution_row(harness.catalog.connection, asset_id) is None
        assert not suggested() and suggestions.suggestion_counts(harness.catalog.connection) == {"place_resolved": 0, "places_suggested": 0}
        assert revision.read_suggestion_revision(harness.catalog.connection) > previous_revision
        assert place_counts()["handled"] == 0
        backlog = _video_resolver_backlog(harness.catalog, scopes=[harness.source_id], limit=10)
        assert backlog == {asset_id}
        result = _resolver_stage(harness.catalog, harness.data_root, backlog)
        assert result["steps"] > 0
        next_fact = harness.catalog.read_one("SELECT geo_fact_id FROM asset_media_geo_facts WHERE asset_id=?", (asset_id,))
        resolution = suggestions.latest_resolution_row(harness.catalog.connection, asset_id)
        assert resolution is not None and resolution["geo_fact_id"] == next_fact["geo_fact_id"] != fact["geo_fact_id"]
        assert suggested() and suggestions.suggestion_counts(harness.catalog.connection) == {"place_resolved": 1, "places_suggested": 1}
        assert _video_resolver_backlog(harness.catalog, scopes=[harness.source_id], limit=10) == set()
        assert place_counts()["handled"] == 1
        harness.install("mini-2", spec=mini_spec(dataset_id="geo-mini-cn-2", package_version="2"))
        assert place_counts()["handled"] == 0
        backlog = _video_resolver_backlog(harness.catalog, scopes=[harness.source_id], limit=10)
        assert backlog == {asset_id}
        assert _resolver_stage(harness.catalog, harness.data_root, backlog)["steps"] > 0
        assert suggestions.latest_resolution_row(harness.catalog.connection, asset_id)["dataset_id"] == "geo-mini-cn-2"
        assert place_counts()["handled"] == 1
    finally:
        harness.close()


def test_failed_video_retry_pages_rotate_instead_of_starving_later_assets(tmp_path: Path, monkeypatch):
    from photo_search.refresh import pipeline

    library = build_library(tmp_path, ("photo.jpg",))
    try:
        for i in range(4):
            (library.root / f"clip-{i}.mp4").write_bytes(f"synthetic-{i}".encode())
        library.clock.advance(61_000)
        execute_scan(library.service, library.source_id, mode=SCAN_MODE_FAST)
        ids = [int(row[0]) for row in library.catalog.read_all(
            "SELECT asset_id FROM file_locations WHERE relative_path LIKE 'clip-%.mp4' ORDER BY asset_id"
        )]
        calls = []
        monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
        monkeypatch.setattr(video_processing, "prepare_asset",
                            lambda _catalog, asset_id, **_kwargs: calls.append(asset_id) or "FAILED")
        for _ in range(5):
            _video_stage(library.catalog, scopes=[library.source_id], content_delta=set(),
                         full=False, cancel_check=None, pause_control=None)
        assert calls == ids + ids[:1]
    finally:
        library.close()


def test_video_retry_cursor_does_not_skip_cancelled_asset(tmp_path: Path, monkeypatch):
    from photo_search.refresh import pipeline

    library = build_library(tmp_path, ("photo.jpg",))
    try:
        for i in range(3):
            (library.root / f"cancel-{i}.mp4").write_bytes(f"synthetic-{i}".encode())
        library.clock.advance(61_000)
        execute_scan(library.service, library.source_id, mode=SCAN_MODE_FAST)
        ids = [int(row[0]) for row in library.catalog.read_all(
            "SELECT asset_id FROM file_locations WHERE relative_path LIKE 'cancel-%.mp4' ORDER BY asset_id"
        )]
        calls = []
        monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 4)
        monkeypatch.setattr(video_processing, "prepare_asset",
                            lambda _catalog, asset_id, **_kwargs: calls.append(asset_id) or "FAILED")
        outcome = _video_stage(library.catalog, scopes=[library.source_id], content_delta=set(),
                               full=False, cancel_check=lambda: len(calls) >= 1, pause_control=None)
        assert outcome["reason"] == "CANCELLED" and calls == ids[:1]
        _video_stage(library.catalog, scopes=[library.source_id], content_delta=set(),
                     full=False, cancel_check=None, pause_control=None)
        assert calls == ids
    finally:
        library.close()


def test_cancel_during_new_video_delta_does_not_advance_retry_cursor(tmp_path: Path, monkeypatch):
    from photo_search.refresh import pipeline

    library = build_library(tmp_path, ("photo.jpg",))
    try:
        for i in range(3):
            (library.root / f"new-{i}.mp4").write_bytes(f"synthetic-{i}".encode())
        library.clock.advance(61_000)
        execute_scan(library.service, library.source_id, mode=SCAN_MODE_FAST)
        ids = [int(row[0]) for row in library.catalog.read_all(
            "SELECT asset_id FROM file_locations WHERE relative_path LIKE 'new-%.mp4' ORDER BY asset_id"
        )]
        calls = []
        monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
        monkeypatch.setattr(video_processing, "prepare_asset",
                            lambda _catalog, asset_id, **_kwargs: calls.append(asset_id) or "FAILED")
        outcome = _video_stage(library.catalog, scopes=[library.source_id], content_delta=set(ids),
                               full=False, cancel_check=lambda: len(calls) >= 1, pause_control=None)
        assert outcome["reason"] == "CANCELLED" and calls == ids[:1]
        assert library.catalog.read_one("SELECT value FROM metadata WHERE key=?",
                                        (f"video_retry_cursor:{library.source_id}",)) is None
        calls.clear()
        for _ in range(2):
            _video_stage(library.catalog, scopes=[library.source_id], content_delta=set(),
                         full=False, cancel_check=None, pause_control=None)
        assert calls == ids[:2]
    finally:
        library.close()


def test_fast_refresh_recovers_missing_poster_and_reports_video_facts(tmp_path: Path, monkeypatch):
    from photo_search.media.cache import MediaCache
    from photo_search.refresh.progress import source_progress

    (tmp_path / "library").mkdir()
    library = build_library(tmp_path, ())
    try:
        (library.root / "video.mp4").write_bytes(b"synthetic-video")
        library.clock.advance(61_000)
        execute_scan(library.service, library.source_id, mode=SCAN_MODE_FAST)
        row = library.catalog.read_one("SELECT l.asset_id,a.sha256 FROM file_locations l "
                                       "JOIN assets a ON a.asset_id=l.asset_id WHERE l.relative_path='video.mp4'")
        asset_id = int(row["asset_id"])
        runtime = tmp_path / "runtime"
        runtime.mkdir()
        (runtime / "ffmpeg.exe").touch()
        (runtime / "ffprobe.exe").touch()
        calls = []
        def probe(*_args, **_kwargs):
            calls.append("probe")
            return parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}]})
        def poster(*_args, **_kwargs):
            calls.append("poster")
            return b"synthetic-jpeg", 1000
        monkeypatch.setattr(video_processing, "probe_video", probe)
        monkeypatch.setattr(video_processing, "extract_poster", poster)
        monkeypatch.setattr(video_processing, "runtime_directory", lambda: runtime)
        assert video_processing.prepare_asset(library.catalog, asset_id, source_ids=[library.source_id],
                                               cancelled=lambda: False) == "READY"
        stages = source_progress(library.catalog, source_id=library.source_id, binding=None)["stages"]
        for name in ("taken_time", "gps"):
            assert stages[name]["handled"] == stages[name]["total"] == 1
            assert stages[name]["state"] == "COMPLETE"
        cache = MediaCache.open(library.catalog.data_root)
        path = cache.artifact_path(spec=video_processing.POSTER_SPEC, sha256=str(row["sha256"]))
        path.unlink()
        assert not path.exists()
        result = _video_stage(library.catalog, scopes=[library.source_id], content_delta=set(),
                              full=False, cancel_check=None, pause_control=None)
        assert result["READY"] == 1 and cache.is_published(path)
        assert calls == ["probe", "poster", "probe", "poster"]
    finally:
        library.close()


def test_ready_video_cache_audit_rotates_after_cancel_and_mixed_progress(tmp_path: Path, monkeypatch):
    from photo_search.media.cache import MediaCache
    from photo_search.refresh import pipeline
    from photo_search.refresh.progress import source_progress

    library = build_library(tmp_path, ("photo.jpg",))
    try:
        for i in range(3):
            (library.root / f"audit-{i}.mp4").write_bytes(f"synthetic-{i}".encode())
        library.clock.advance(61_000)
        execute_scan(library.service, library.source_id, mode=SCAN_MODE_FAST)
        rows = library.catalog.read_all(
            "SELECT l.asset_id,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id "
            "WHERE l.relative_path LIKE 'audit-%.mp4' ORDER BY l.asset_id"
        )
        ids = [int(row["asset_id"]) for row in rows]
        runtime = tmp_path / "runtime"
        runtime.mkdir()
        (runtime / "ffmpeg.exe").touch()
        (runtime / "ffprobe.exe").touch()
        monkeypatch.setattr(video_processing, "probe_video", lambda *_a, **_k: parse_probe(
            {"streams": [{"codec_type": "video", "codec_name": "h264"}]}))
        monkeypatch.setattr(video_processing, "extract_poster", lambda *_a, **_k: (b"jpeg", 1000))
        for asset_id in ids:
            assert video_processing.prepare_asset(library.catalog, asset_id, source_ids=[library.source_id],
                                                   cancelled=lambda: False, runtime=runtime) == "READY"
        photo_id = library.assets["photo.jpg"]
        with library.catalog.write() as db:
            db.execute("INSERT INTO asset_metadata(asset_id,time_source,time_confidence) VALUES(?, 'FILE_MTIME','LOW')", (photo_id,))
        stages = source_progress(library.catalog, source_id=library.source_id, binding=None)["stages"]
        assert stages["taken_time"]["handled"] == stages["taken_time"]["total"] == 4
        assert stages["gps"]["handled"] == 3 and stages["gps"]["total"] == 4
        assert stages["gps"]["state"] == "PENDING"
        cache = MediaCache.open(library.catalog.data_root)
        posters = {int(row["asset_id"]): cache.artifact_path(spec=video_processing.POSTER_SPEC,
                                                               sha256=str(row["sha256"])) for row in rows}
        for path in posters.values():
            path.unlink()
        calls = []
        def repair(_catalog, asset_id, **_kwargs):
            calls.append(asset_id)
            cache.publish(posters[asset_id], b"jpeg")
            return "READY"
        monkeypatch.setattr(video_processing, "prepare_asset", repair)
        monkeypatch.setattr(pipeline, "BUILD_PAGE_SIZE", 2)
        outcome = _video_stage(library.catalog, scopes=[library.source_id], content_delta=set(),
                               full=False, cancel_check=lambda: len(calls) >= 1, pause_control=None)
        assert outcome["reason"] == "CANCELLED" and calls == ids[:1]
        _video_stage(library.catalog, scopes=[library.source_id], content_delta=set(),
                     full=False, cancel_check=None, pause_control=None)
        assert calls == ids and all(cache.is_published(p) for p in posters.values())
        posters[ids[0]].unlink()
        _video_stage(library.catalog, scopes=[library.source_id], content_delta=set(),
                     full=False, cancel_check=None, pause_control=None)
        assert calls == ids + ids[:1] and cache.is_published(posters[ids[0]])
    finally:
        library.close()


def test_poster_recovery_keeps_confirmed_frame_and_retries_failure(tmp_path: Path, monkeypatch):
    from photo_search.media.cache import MediaCache
    from photo_search.media.video import VideoProcessError

    library = build_library(tmp_path, ("photo.jpg",))
    try:
        (library.root / "recovery.mp4").write_bytes(b"synthetic-video")
        library.clock.advance(61_000)
        execute_scan(library.service, library.source_id, mode=SCAN_MODE_FAST)
        row = library.catalog.read_one("SELECT l.asset_id,a.sha256 FROM file_locations l "
                                       "JOIN assets a ON a.asset_id=l.asset_id WHERE l.relative_path='recovery.mp4'")
        asset_id = int(row["asset_id"])
        runtime = tmp_path / "runtime"
        runtime.mkdir()
        (runtime / "ffmpeg.exe").touch()
        (runtime / "ffprobe.exe").touch()
        monkeypatch.setattr(video_processing, "probe_video", lambda *_a, **_k: parse_probe(
            {"streams": [{"codec_type": "video", "codec_name": "h264"}]}))
        choices = []
        state = {"fail": False}
        def extract(*_args, **kwargs):
            preferred = kwargs["preferred_time_ms"]
            choices.append(preferred)
            if state["fail"]:
                raise VideoProcessError("recorded frame unavailable")
            return b"poster", 2000 if preferred is None else preferred
        monkeypatch.setattr(video_processing, "extract_poster", extract)
        args = dict(source_ids=[library.source_id], cancelled=lambda: False, runtime=runtime)
        assert video_processing.prepare_asset(library.catalog, asset_id, **args) == "READY"
        path = MediaCache.open(library.catalog.data_root).artifact_path(
            spec=video_processing.POSTER_SPEC, sha256=str(row["sha256"]))
        path.unlink()
        state["fail"] = True
        assert video_processing.prepare_asset(library.catalog, asset_id, **args) == "NO_POSTER"
        assert library.catalog.read_one("SELECT poster_time_ms FROM asset_video_metadata WHERE asset_id=?", (asset_id,))[0] == 2000
        assert not path.exists()
        state["fail"] = False
        assert video_processing.prepare_asset(library.catalog, asset_id, **args) == "READY"
        assert library.catalog.read_one("SELECT poster_time_ms FROM asset_video_metadata WHERE asset_id=?", (asset_id,))[0] == 2000
        assert choices == [None, 2000, 2000] and path.exists()
    finally:
        library.close()


def test_late_video_place_result_is_rejected_after_gps_changes(tmp_path: Path):
    import pytest
    from p2_dataset_fixtures import Harness

    from photo_search.catalog.errors import STALE_INPUT_REVISION, CatalogError
    from photo_search.geo import resolver
    from photo_search.jobs import queue as jobs
    from photo_search.places import revision
    from photo_search.scheduler.contracts import JobResult

    harness = Harness(tmp_path)
    try:
        harness.install()
        (harness.library / "late.mp4").write_bytes(b"synthetic-geotagged-video")
        harness.scan()
        asset_id = harness.asset_id("late.mp4")
        row = harness.catalog.read_one("SELECT l.*,a.sha256 FROM file_locations l "
                                       "JOIN assets a ON a.asset_id=l.asset_id WHERE l.asset_id=?", (asset_id,))
        def publish(location):
            with harness.catalog.write() as db:
                assert publish_video_facts(db, asset_id=asset_id, location_id=int(row["location_id"]),
                    input_revision=str(row["sha256"]), observed_size=int(row["size"]),
                    observed_mtime_ns=int(row["mtime_ns"]), poster_time_ms=1000, now_ms=harness.clock(),
                    facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                                       "format": {"tags": {"location": location}}}))
        publish("+30.2741+120.1551/")
        fact = harness.catalog.read_one("SELECT geo_fact_id FROM asset_video_metadata WHERE asset_id=?", (asset_id,))[0]
        scheduler = harness.scheduler()
        with harness.catalog.write() as db:
            jobs.enqueue(db, subject_type="asset", subject_id=str(asset_id),
                         input_revision=f"{row['sha256']}:{fact}", task_type=resolver.RESOLVER_TASK_TYPE,
                         processor_id=resolver.RESOLVER_PROCESSOR_ID, now_ms=1000)
        request = scheduler.claim_next(worker_id="w1", now_ms=1100)
        raw = resolver.resolver_executor(harness.catalog, data_root=harness.data_root, clock=harness.clock)(request.to_envelope())
        assert raw["state"] == "SUCCEEDED"
        publish("+30.3000+120.2000/")
        before = revision.read_suggestion_revision(harness.catalog.connection)
        with pytest.raises(CatalogError) as exc:
            scheduler.submit(JobResult.from_envelope(raw), now_ms=1200)
        assert exc.value.code == STALE_INPUT_REVISION
        assert harness.catalog.read_one("SELECT COUNT(*) FROM place_resolutions WHERE asset_id=?", (asset_id,))[0] == 0
        assert revision.read_suggestion_revision(harness.catalog.connection) == before
    finally:
        harness.close()


def test_fast_refresh_repairs_legacy_invalid_recorded_timezone(tmp_path: Path, monkeypatch):
    library = build_library(tmp_path, ("photo.jpg",))
    try:
        (library.root / "legacy.mp4").write_bytes(b"synthetic-video")
        library.clock.advance(61_000)
        execute_scan(library.service, library.source_id, mode=SCAN_MODE_FAST)
        asset_id = int(library.catalog.read_one("SELECT asset_id FROM file_locations WHERE relative_path='legacy.mp4'")[0])
        runtime = tmp_path / "runtime"
        runtime.mkdir()
        (runtime / "ffmpeg.exe").touch()
        (runtime / "ffprobe.exe").touch()
        result = {"time": "2025-01-02T03:04:05+08:00"}
        monkeypatch.setattr(video_processing, "probe_video", lambda *_a, **_k: parse_probe({
            "streams": [{"codec_type": "video", "codec_name": "h264"}],
            "format": {"tags": {"creation_time": result["time"]}}}))
        poster_calls = []
        def extract(*_args, **kwargs):
            poster_calls.append(kwargs["preferred_time_ms"])
            return b"poster", kwargs["preferred_time_ms"] or 2000
        monkeypatch.setattr(video_processing, "extract_poster", extract)
        monkeypatch.setattr(video_processing, "runtime_directory", lambda: runtime)
        assert video_processing.prepare_asset(library.catalog, asset_id, source_ids=[library.source_id],
                                               cancelled=lambda: False) == "READY"
        with library.catalog.write() as db:
            db.execute("INSERT INTO metadata(key,value) VALUES('video_beijing_time_rules_version','1')")
            db.execute("UPDATE asset_video_metadata SET capture_time_raw='2025-01-02T03:04:05+00:99' WHERE asset_id=?", (asset_id,))
        result["time"] = "2025-01-02T03:04:05+00:99"
        stage = _video_stage(library.catalog, scopes=[library.source_id], content_delta=set(),
                             full=False, cancel_check=None, pause_control=None)
        row = library.catalog.read_one("SELECT time_source,capture_time_sort,poster_time_ms FROM asset_video_metadata WHERE asset_id=?", (asset_id,))
        assert stage["READY"] == 1 and row["time_source"] == "FILE_MTIME"
        assert row["capture_time_sort"] is None and row["poster_time_ms"] == 2000
        assert poster_calls == [None]  # Metadata correction reuses the existing poster.
    finally:
        library.close()


def test_video_without_gps_can_finish_place_resolution(tmp_path: Path):
    from p2_dataset_fixtures import Harness

    from photo_search.places import suggestions

    harness = Harness(tmp_path)
    try:
        harness.install()
        for name in ("nogps.mp4", "invalidgps.mp4"):
            (harness.library / name).write_bytes(name.encode())
        harness.scan()
        for name, location in (("nogps.mp4", None), ("invalidgps.mp4", "+91.0+001.0/")):
            asset_id = harness.asset_id(name)
            row = harness.catalog.read_one("SELECT l.*,a.sha256 FROM file_locations l JOIN assets a "
                                           "ON a.asset_id=l.asset_id WHERE l.asset_id=?", (asset_id,))
            with harness.catalog.write() as db:
                assert publish_video_facts(db, asset_id=asset_id, location_id=int(row["location_id"]),
                    input_revision=str(row["sha256"]), observed_size=int(row["size"]),
                    observed_mtime_ns=int(row["mtime_ns"]), poster_time_ms=1000, now_ms=harness.clock(),
                    facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                                       "format": {"tags": {"location": location}}}))
            assert _resolver_stage(harness.catalog, harness.data_root, {asset_id})["steps"] > 0
            assert suggestions.latest_resolution_row(harness.catalog.connection, asset_id)["status"] == "NO_CANDIDATE"
    finally:
        harness.close()


def test_video_place_backlog_gives_each_source_a_bounded_share(tmp_path: Path):
    from p2_dataset_fixtures import Harness

    from photo_search.refresh.pipeline import _video_resolver_backlog

    harness = Harness(tmp_path)
    try:
        harness.install()
        with harness.catalog.write() as db:
            source2 = int(db.execute("INSERT INTO source_roots(display_name,root_path,status) "
                                     "VALUES('other','synthetic://other','ONLINE')").lastrowid)
            for asset_id, source in ((101, harness.source_id), (102, harness.source_id), (103, source2)):
                sha = f"{asset_id:064x}"
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (asset_id, sha))
                location = int(db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                                          "VALUES(?,?,?, ?,1,1,'PRESENT')", (source, f"{asset_id}.mp4", f"{asset_id}.mp4", asset_id)).lastrowid)
                assert publish_video_facts(db, asset_id=asset_id, location_id=location, input_revision=sha,
                    observed_size=1, observed_mtime_ns=1, poster_time_ms=1000, now_ms=harness.clock(),
                    facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                                       "format": {"tags": {"location": "+30.2741+120.1551/"}}}))
        first = _video_resolver_backlog(harness.catalog, scopes=[harness.source_id, source2], limit=2)
        second = _video_resolver_backlog(harness.catalog, scopes=[harness.source_id, source2], limit=2)
        assert first == {101, 103} and second == {102, 103}
        narrow1 = _video_resolver_backlog(harness.catalog, scopes=[harness.source_id, source2], limit=1)
        narrow2 = _video_resolver_backlog(harness.catalog, scopes=[harness.source_id, source2], limit=1)
        assert narrow1 == {101} and narrow2 == {103}
    finally:
        harness.close()


def test_video_place_backlog_alternating_source_groups_are_fair(tmp_path: Path):
    from p2_dataset_fixtures import Harness

    from photo_search.refresh.pipeline import _video_resolver_backlog

    harness = Harness(tmp_path)
    try:
        harness.install()
        with harness.catalog.write() as db:
            sources = [harness.source_id]
            for i in range(3):
                sources.append(int(db.execute("INSERT INTO source_roots(display_name,root_path,status) "
                    "VALUES(?,?,'ONLINE')", (f'source-{i}', f'synthetic://other-{i}')).lastrowid))
            for i, source in enumerate(sources, 1):
                sha = f"{i:064x}"
                db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at,state) VALUES(?,?,1,1,'ACTIVE')", (i, sha))
                loc = int(db.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                                     "VALUES(?,?,?,?,1,1,'PRESENT')", (source, f"{i}.mp4", f"{i}.mp4", i)).lastrowid)
                assert publish_video_facts(db, asset_id=i, location_id=loc, input_revision=sha,
                    observed_size=1, observed_mtime_ns=1, poster_time_ms=1000, now_ms=harness.clock(),
                    facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                                       "format": {"tags": {"location": "+30.2741+120.1551/"}}}))
        visited = []
        for group in (sources[:2], sources[2:], list(reversed(sources[:2])), list(reversed(sources[2:]))):
            visited.append(_video_resolver_backlog(harness.catalog, scopes=group, limit=1))
        assert visited == [{1}, {3}, {2}, {4}]
    finally:
        harness.close()


def test_stale_video_place_job_recovers_after_dataset_returns(tmp_path: Path):
    from p2_dataset_fixtures import Harness, mini_spec

    from photo_search.catalog.errors import STALE_INPUT_REVISION
    from photo_search.geo import resolver
    from photo_search.jobs import queue as jobs
    from photo_search.places import datasets, suggestions
    from photo_search.refresh.pipeline import _video_resolver_backlog

    harness = Harness(tmp_path)
    try:
        harness.install()
        (harness.library / "place-return.mp4").write_bytes(b"synthetic-geotagged-video")
        harness.scan()
        asset_id = harness.asset_id("place-return.mp4")
        row = harness.catalog.read_one("SELECT l.*,a.sha256 FROM file_locations l JOIN assets a "
                                       "ON a.asset_id=l.asset_id WHERE l.asset_id=?", (asset_id,))
        with harness.catalog.write() as db:
            assert publish_video_facts(db, asset_id=asset_id, location_id=int(row["location_id"]),
                input_revision=str(row["sha256"]), observed_size=int(row["size"]),
                observed_mtime_ns=int(row["mtime_ns"]), poster_time_ms=1000, now_ms=harness.clock(),
                facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                                   "format": {"tags": {"location": "+30.2741+120.1551/"}}}))
            fact = db.execute("SELECT geo_fact_id FROM asset_video_metadata WHERE asset_id=?", (asset_id,)).fetchone()[0]
            job_id = jobs.enqueue(db, subject_type="asset", subject_id=str(asset_id),
                input_revision=f"{row['sha256']}:{fact}:geo-mini-cn-1", task_type=resolver.RESOLVER_TASK_TYPE,
                processor_id=resolver.RESOLVER_PROCESSOR_ID, now_ms=harness.clock())
            db.execute("UPDATE jobs SET state='FAILED',last_error_code=? WHERE job_id=?", (STALE_INPUT_REVISION, job_id))
        harness.install("mini-2", spec=mini_spec(dataset_id="geo-mini-cn-2", package_version="2"))
        datasets.activate_dataset(harness.catalog, "geo-mini-cn-1")
        backlog = _video_resolver_backlog(harness.catalog, scopes=[harness.source_id], limit=1)
        assert backlog == {asset_id}
        assert _resolver_stage(harness.catalog, harness.data_root, backlog)["steps"] > 0
        assert harness.catalog.read_one("SELECT state FROM jobs WHERE job_id=?", (job_id,))[0] == "SUCCEEDED"
        assert suggestions.latest_resolution_row(harness.catalog.connection, asset_id)["dataset_id"] == "geo-mini-cn-1"
    finally:
        harness.close()


def test_map_cluster_projection_includes_current_video_duration(api_env):
    (api_env.library / "cluster-video.mp4").write_bytes(b"synthetic cluster video")
    source_id = int(api_env.register_source()["source_id"])
    api_env.scan(source_id)
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id")
    with catalog.write() as db:
        assert publish_video_facts(
            db, asset_id=int(row["asset_id"]), location_id=int(row["location_id"]),
            input_revision=str(row["sha256"]), observed_size=int(row["size"]),
            observed_mtime_ns=int(row["mtime_ns"]), poster_time_ms=1000, now_ms=api_env.clock(),
            facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}],
                               "format": {"duration": "12.5", "tags": {"location": "+00.0+000.0/"}}}),
        )

    from photo_search.api import map_api

    snapshot = map_api._map_assets(catalog, limit=5)
    statements = []
    catalog.connection.set_trace_callback(lambda sql: statements.append(sql) if "SELECT a.asset_id,v.duration_ms FROM" in sql else None)
    try:
        projected = map_api._map_location_summaries(catalog, asset_ids=[int(row["asset_id"])],
                                                     member_version=snapshot["member_version"])
    finally:
        catalog.connection.set_trace_callback(None)
    assert projected["assets"][0]["duration_ms"] == 12500
    plan = [part["detail"] for part in catalog.read_all("EXPLAIN QUERY PLAN " + statements[0])]
    assert any(" v " in part and "INTEGER PRIMARY KEY" in part for part in plan)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        page = (await client.get("/api/v1/map/assets", params={"limit": 5})).json()
        assert page["assets"][0]["duration_ms"] == 12500
        response = await client.post("/api/v1/map/assets/location-summaries",
            headers=api_env.post_headers(csrf),
            json={"asset_ids": [int(row["asset_id"])], "member_version": page["member_version"]})
        assert response.status_code == 200, response.text
        assert response.json()["assets"][0]["duration_ms"] == 12500
        with catalog.write() as db:
            db.execute("UPDATE asset_video_metadata SET input_revision=? WHERE asset_id=?",
                       ("f" * 64, int(row["asset_id"])))
        stale = await client.post("/api/v1/map/assets/location-summaries",
            headers=api_env.post_headers(csrf),
            json={"asset_ids": [int(row["asset_id"])], "member_version": page["member_version"]})
        assert stale.status_code == 422

    api_env.scenario(scenario)


def test_video_artifact_states_and_photo_only_generation(api_env):
    from PIL import Image

    from photo_search.media.contract import THUMBNAIL_SPEC
    from photo_search.media.pipeline import MediaGenerator, MediaTarget, select_targets

    Image.new("RGB", (8, 8), "red").save(api_env.library / "photo.jpg")
    (api_env.library / "broken.jpg").write_bytes(b"broken image")
    (api_env.library / "movie.mp4").write_bytes(b"synthetic video")
    source_id = api_env.register_source()["source_id"]
    api_env.scan(source_id)
    catalog = api_env.service.catalog
    rows = {row["relative_path"]: row for row in catalog.read_all(
        "SELECT l.*,a.sha256,a.byte_size FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id"
    )}
    video = rows["movie.mp4"]
    asset_id, digest = int(video["asset_id"]), str(video["sha256"])
    cache = api_env.service.media_cache()
    failure = cache.write_failure(spec=THUMBNAIL_SPEC, sha256=digest,
                                  record={"code": "DECODE_FAILED", "message": "old failure"})
    assert asset_id not in [target.asset_id for target in select_targets(catalog)]
    direct = MediaGenerator(catalog, cache=cache, data_root=api_env.service.data_root)
    target = MediaTarget(asset_id, digest, int(video["byte_size"]))
    assert direct.build(THUMBNAIL_SPEC, target, retry_failed=True).state == "SKIPPED"
    result = api_env.service.generate_thumbnail(retry_failed=True)
    assert result["generated"] == 1 and result["failed"] == 1
    report = api_env.service.media_report(include_failures=True)
    assert report["assets_total"] == 3
    assert report["kinds"]["thumbnail"]["failed"] == 1
    assert all(item["asset_id"] != asset_id for item in report["failures"])
    assert failure.exists()

    async def scenario(client):
        await api_env.authenticate(client)
        async def detail():
            response = await client.get(f"/api/v1/assets/{asset_id}")
            assert response.status_code == 200, response.text
            data = response.json()
            assert data["media_type"] == "video"
            assert set(data["media"]) == {"video_poster", "video_metadata"}
            return data["media"]
        initial = await detail()
        assert initial["video_poster"]["state"] == initial["video_metadata"]["state"] == "pending"
        with catalog.write() as db:
            assert publish_video_facts(
                db, asset_id=asset_id, location_id=int(video["location_id"]), input_revision=digest,
                observed_size=int(video["size"]), observed_mtime_ns=int(video["mtime_ns"]),
                poster_time_ms=1000, now_ms=api_env.clock(),
                facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}]}),
            )
        missing = await detail()
        assert missing["video_metadata"]["state"] == "ready"
        assert missing["video_poster"]["state"] == "pending"
        poster = cache.artifact_path(spec=video_processing.POSTER_SPEC, sha256=digest)
        cache.publish(poster, b"poster")
        with catalog.write() as db:
            db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=?", (asset_id,))
        assert (await detail())["video_poster"]["state"] == "ready"
        assert (await detail())["video_poster"]["state"] == "ready"
        with catalog.write() as db:
            db.execute("UPDATE asset_video_metadata SET processor_id='obsolete@1' WHERE asset_id=?", (asset_id,))
        assert (await detail())["video_poster"]["state"] == "pending"
        with catalog.write() as db:
            db.execute("UPDATE asset_video_metadata SET probe_status='UNSUPPORTED', poster_time_ms=NULL WHERE asset_id=?", (asset_id,))
        unsupported = await detail()
        assert unsupported["video_poster"]["state"] == "unsupported"
        assert unsupported["video_metadata"]["state"] == "ready"
        with catalog.write() as db:
            db.execute("UPDATE asset_video_metadata SET probe_status='FAILED' WHERE asset_id=?", (asset_id,))
        failed = await detail()
        assert failed["video_poster"]["state"] == "pending"
        assert failed["video_metadata"]["state"] == "failed"
        assert failed["video_poster"]["code"] is None
        assert failure.exists() and poster.read_bytes() == b"poster"
    api_env.scenario(scenario)


def test_photo_alias_and_current_video_metadata_share_classification(api_env):
    from photo_search.catalog.video import is_video_asset
    from photo_search.media.pipeline import select_targets

    payload = b"same bytes under two names"
    (api_env.library / "same.jpg").write_bytes(payload)
    (api_env.library / "same.mp4").write_bytes(payload)
    api_env.scan(api_env.register_source()["source_id"])
    catalog = api_env.service.catalog
    rows = catalog.read_all("SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id")
    assert len(rows) == 2 and rows[0]["asset_id"] == rows[1]["asset_id"]
    video = next(row for row in rows if row["relative_path"].endswith(".mp4"))
    asset_id = int(video["asset_id"])
    assert not is_video_asset(catalog.connection, asset_id)
    assert [item.asset_id for item in select_targets(catalog)] == [asset_id]
    with catalog.write() as db:
        assert publish_video_facts(
            db, asset_id=asset_id, location_id=int(video["location_id"]),
            input_revision=str(video["sha256"]), observed_size=int(video["size"]),
            observed_mtime_ns=int(video["mtime_ns"]), poster_time_ms=None, now_ms=api_env.clock(),
            facts=parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}]}),
        )
    assert is_video_asset(catalog.connection, asset_id)
    assert not select_targets(catalog)
    assert api_env.service.media_report()["kinds"]["thumbnail"]["failed"] == 0


def test_pending_beijing_migration_reuses_legacy_video_without_reprobe(tmp_path: Path, monkeypatch):
    from photo_search.taken_time.contract import civil_key
    library = build_library(tmp_path, ("photo.jpg",))
    try:
        (library.root / "legacy-beijing.mp4").write_bytes(b"synthetic-video")
        library.clock.advance(61_000)
        execute_scan(library.service, library.source_id, mode=SCAN_MODE_FAST)
        asset_id = int(library.catalog.read_one("SELECT asset_id FROM file_locations WHERE relative_path='legacy-beijing.mp4'")[0])
        row = library.catalog.read_one("SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id WHERE l.asset_id=?", (asset_id,))
        facts = parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}], "format": {"tags": {"creation_time": "2025-01-02T03:04:05Z"}}})
        with library.catalog.write() as db:
            assert publish_video_facts(db, asset_id=asset_id, location_id=row["location_id"], input_revision=row["sha256"], observed_size=row["size"], observed_mtime_ns=row["mtime_ns"], facts=facts, poster_time_ms=1000, now_ms=1)
            db.execute("UPDATE asset_video_metadata SET capture_time_sort=? WHERE asset_id=?", (civil_key(2025,1,2,3,4,5),asset_id))
        cache = video_processing.MediaCache.open(library.catalog.data_root)
        cache.publish(cache.artifact_path(spec=video_processing.POSTER_SPEC, sha256=row["sha256"]), b"poster")
        def forbidden(*args, **kwargs):
            raise AssertionError("historical time repair must not probe")
        monkeypatch.setattr(video_processing, "probe_video", forbidden)
        monkeypatch.setattr(video_processing, "extract_poster", forbidden)
        assert video_processing.prepare_asset(library.catalog, asset_id, source_ids=[library.source_id], cancelled=lambda: False) == "REUSED"
        result = _video_stage(library.catalog, scopes=[library.source_id], content_delta=set(), full=False, cancel_check=None, pause_control=None)
        assert result["READY"] == 0
        with library.catalog.write() as db:
            db.execute("UPDATE asset_video_metadata SET capture_time_raw='9999-12-31T23:00:00Z',capture_time_sort=?,timezone_offset=0 WHERE asset_id=?", (civil_key(9999,12,31,23),asset_id))
        assert video_processing.prepare_asset(library.catalog, asset_id, source_ids=[library.source_id], cancelled=lambda: False) == "REUSED"
        result = _video_stage(library.catalog, scopes=[library.source_id], content_delta=set(), full=False, cancel_check=None, pause_control=None)
        assert result["READY"] == 0
    finally:
        library.close()


def test_mp4_location_bound_after_migration_cursor_is_refreshed(tmp_path: Path):
    from photo_search.taken_time.contract import civil_key
    from photo_search.taken_time.effective_catalog import (
        VIDEO_CURSOR_KEY,
        backfill_batch,
        calculate_batch,
        initialize_state,
        run_background_batch,
    )
    library = build_library(tmp_path, ("photo.jpg",))
    try:
        first = library.root / "first.mp4"
        first.write_bytes(b"same synthetic video bytes")
        library.clock.advance(61_000)
        execute_scan(library.service, library.source_id, mode=SCAN_MODE_FAST)
        row = library.catalog.read_one("SELECT location_id,asset_id FROM file_locations WHERE relative_path='first.mp4'")
        asset_id = int(row["asset_id"])
        with library.catalog.write() as db:
            initialize_state(db, offset_minutes=0)
            backfill_batch(db, now_ms=1)
            backfill_batch(db, now_ms=1)
        assert run_background_batch(library.catalog, limit=300)["complete"] is False
        assert run_background_batch(library.catalog, limit=300)["complete"] is False
        saved = library.catalog.read_one("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,))[0]
        assert saved.startswith("locations:") and int(saved.split(":")[1]) >= int(row["location_id"])
        with library.catalog.write() as db:
            db.execute("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='FILE_MTIME' WHERE asset_id=?", (civil_key(1970,1,1),asset_id))
        (library.root / "second.mp4").write_bytes(first.read_bytes())
        library.clock.advance(61_000)
        execute_scan(library.service, library.source_id, mode=SCAN_MODE_FAST)
        new = library.catalog.read_one("SELECT location_id,asset_id FROM file_locations WHERE relative_path='second.mp4'")
        assert int(new["asset_id"]) == asset_id and int(new["location_id"]) > int(saved.split(":")[1])
        expected = calculate_batch(library.catalog.connection, [asset_id], offset_minutes=0)[asset_id]
        current = library.catalog.read_one("SELECT effective_time_sort,effective_time_source FROM asset_effective_times WHERE asset_id=?", (asset_id,))
        assert tuple(current) == (expected.sort_key, expected.source)
        assert current[0] != civil_key(1970,1,1)
    finally:
        library.close()


def test_video_capture_timeline_does_not_attach_original_offset_to_beijing_time(api_env):
    (api_env.library / "timeline-utc.mp4").write_bytes(b"synthetic video")
    source_id = int(api_env.register_source()["source_id"])
    api_env.scan(source_id)
    catalog = api_env.service.catalog
    row = catalog.read_one("SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id WHERE l.relative_path='timeline-utc.mp4'")
    facts = parse_probe({"streams":[{"codec_type":"video","codec_name":"h264"}],"format":{"tags":{"creation_time":"2024-12-31T23:00:00Z"}}})
    with catalog.write() as db:
        assert publish_video_facts(db,asset_id=int(row["asset_id"]),location_id=int(row["location_id"]),input_revision=str(row["sha256"]),observed_size=int(row["size"]),observed_mtime_ns=int(row["mtime_ns"]),facts=facts,poster_time_ms=1000,now_ms=1)
    async def scenario(client):
        await api_env.authenticate(client)
        response = await client.get("/api/v1/timeline/assets",params={"time_basis":"capture","limit":10})
        assert response.status_code == 200, response.text
        item = next(x for x in response.json()["assets"] if x["asset_id"] == row["asset_id"])
        assert item["display_time"] == "2025-01-01T07:00:00.000"
        detail = await client.get(f"/api/v1/assets/{row['asset_id']}")
        assert detail.status_code == 200
        assert detail.json()["taken_time"]["timezone_offset_minutes"] == 0
    api_env.scenario(scenario)
