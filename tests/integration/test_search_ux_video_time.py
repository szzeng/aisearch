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
