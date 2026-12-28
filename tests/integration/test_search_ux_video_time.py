"""Video and photo time-state parity for explicit search filters."""

from p3_persons_page_fixtures import seed_library


def test_manual_date_status_uses_current_video_fact_before_photo_fact(api_env):
    seeded = seed_library(api_env, {"unknown.jpg": [], "known.jpg": [], "pending.jpg": []})
    unknown = int(seeded["unknown.jpg"]["asset_id"])
    known = int(seeded["known.jpg"]["asset_id"])
    pending = int(seeded["pending.jpg"]["asset_id"])
    with api_env.service.catalog.write() as db:
        db.execute("DELETE FROM asset_metadata WHERE asset_id IN (?,?,?)", (unknown, known, pending))
        db.execute(
            "INSERT INTO asset_video_metadata(asset_id,input_revision,probe_status,time_source,time_confidence,"
            "geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,processor_id,updated_at) "
            "SELECT asset_id,sha256,'READY','FILE_MTIME','LOW','ABSENT','ABSENT',?,'unknown',1,'test',1 FROM assets WHERE asset_id=?",
            ("0" * 64, unknown),
        )
        db.execute(
            "INSERT INTO asset_video_metadata(asset_id,input_revision,probe_status,time_source,time_confidence,"
            "capture_time_sort,timezone_offset,geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,processor_id,updated_at) "
            "SELECT asset_id,sha256,'READY','VIDEO_CONTAINER','HIGH',63850161600000,0,'ABSENT','ABSENT',?,'known',1,'test',1 FROM assets WHERE asset_id=?",
            ("0" * 64, known),
        )

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        results = {}
        for status in ("unknown", "pending"):
            response = await client.post("/api/v1/search/place-aware", headers=api_env.post_headers(csrf), json={
                "request_id": "video-date-" + status, "original_query": "", "retrieval_mode": "text",
                "manual_time_override": True, "manual_capture_status": status,
            })
            assert response.status_code == 200, response.text
            results[status] = [hit["asset_id"] for hit in response.json()["hits"]]
        return results

    result = api_env.scenario(scenario)
    assert result["unknown"] == [unknown]
    assert result["pending"] == [pending]
    assert known not in result["unknown"] + result["pending"]


def test_video_time_repair_switches_capture_and_effective_search_together(api_env):
    from photo_search.media.video import parse_probe
    from photo_search.media.video_store import publish_video_facts
    from photo_search.taken_time.contract import civil_key
    from photo_search.taken_time.effective_catalog import (
        backfill_batch,
        initialize_state,
        run_background_batch,
    )

    (api_env.library / "repair.mp4").write_bytes(b"synthetic video")
    source_id = int(api_env.register_source()["source_id"])
    api_env.scan(source_id)
    catalog = api_env.service.catalog
    location = catalog.read_one("SELECT l.*,a.sha256 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id WHERE l.relative_path='repair.mp4'")
    asset_id = int(location["asset_id"])
    with catalog.write() as db:
        facts = parse_probe({"streams":[{"codec_type":"video","codec_name":"h264"}],"format":{"tags":{"creation_time":"2024-12-31T23:00:00Z"}}})
        assert publish_video_facts(db, asset_id=asset_id, location_id=int(location["location_id"]), input_revision=str(location["sha256"]), observed_size=int(location["size"]), observed_mtime_ns=int(location["mtime_ns"]), facts=facts, poster_time_ms=1000, now_ms=1)
        db.execute("UPDATE asset_video_metadata SET capture_time_sort=? WHERE asset_id=?", (civil_key(2024,12,31,23),asset_id))
        initialize_state(db, offset_minutes=0)
        backfill_batch(db, now_ms=1)
        backfill_batch(db, now_ms=1)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        async def search(basis, start, end):
            prefix = "capture" if basis == "capture" else "effective"
            body = {"request_id":"video-repair-search", "original_query":"", "retrieval_mode":"text", "manual_time_override":True, "manual_time_basis":basis, prefix+"_from":start, prefix+"_to_exclusive":end}
            response = await client.post("/api/v1/search/place-aware", headers=api_env.post_headers(csrf), json=body)
            assert response.status_code == 200, response.text
            return [hit["asset_id"] for hit in response.json()["hits"]]
        for basis in ("capture","effective"):
            assert await search(basis,"2024-12-31","2025-01-01") == [asset_id]
            assert await search(basis,"2025-01-01","2025-01-02") == []
        assert run_background_batch(catalog, limit=1)["processed"] == 1
        for basis in ("capture","effective"):
            assert await search(basis,"2024-12-31","2025-01-01") == []
            assert await search(basis,"2025-01-01","2025-01-02") == [asset_id]
    api_env.scenario(scenario)
