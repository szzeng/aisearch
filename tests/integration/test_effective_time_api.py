from __future__ import annotations

from photo_search.taken_time.effective_catalog import backfill_batch, initialize_state


def test_detail_effective_time_published_only_after_backfill(api_env):
    api_env.add_photo("one.jpg")
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    asset_id = api_env.first_asset_id()
    with api_env.service.catalog.write() as connection:
        initialize_state(connection, offset_minutes=0)
        backfill_batch(connection, now_ms=1)

    async def scenario(client):
        await api_env.authenticate(client)
        before = await client.get(f"/api/v1/assets/{asset_id}")
        assert before.status_code == 200
        assert before.json()["effective_time"] is None
        with api_env.service.catalog.write() as connection:
            backfill_batch(connection, now_ms=2)
        after = await client.get(f"/api/v1/assets/{asset_id}")
        assert after.status_code == 200
        value = after.json()["effective_time"]
        assert value["source"] in ("FILE_CREATION", "FILE_MTIME")
        assert value["value"] is not None
        assert after.json()["taken_time"] is None

    api_env.scenario(scenario)


def test_natural_date_search_defaults_to_effective_time(api_env):
    from photo_search.taken_time.contract import civil_key

    api_env.add_photo("natural.jpg")
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    asset_id = api_env.first_asset_id()
    with api_env.service.catalog.write() as connection:
        initialize_state(connection, offset_minutes=0)
        backfill_batch(connection, now_ms=1)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        before = await client.post("/api/v1/search/place-aware", headers=api_env.post_headers(csrf), json={
            "request_id": "natural-pending", "original_query": "2021年", "text": "2021年",
        })
        assert before.status_code == 200, before.text
        assert before.json()["time_organizing"] is True
        with api_env.service.catalog.write() as connection:
            backfill_batch(connection, now_ms=2)
            connection.execute("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='FILE_MTIME' WHERE asset_id=?", (civil_key(2021, 2, 3), asset_id))
        response = await client.post("/api/v1/search/place-aware", headers=api_env.post_headers(csrf), json={
            "request_id": "natural-effective", "original_query": "2021年", "text": "2021年",
        })
        assert response.status_code == 200, response.text
        assert response.json()["time_organizing"] is False
        assert [hit["asset_id"] for hit in response.json()["hits"]] == [asset_id]
        assert response.json()["intent_plan"]["time_basis"] == "effective"
        plan = response.json()["intent_plan"]
        bad = await client.post("/api/v1/search/place-aware", headers=api_env.post_headers(csrf), json={
            "request_id": "conflicting-effective", "original_query": "2021年", "text": "2021年",
            "intent_plan": {**plan, "effective_from": "2020-01-01", "effective_to_exclusive": "2021-01-01"},
        })
        assert bad.status_code in (409, 422), bad.text
        legacy = await client.post("/api/v1/search/place-aware", headers=api_env.post_headers(csrf), json={
            "request_id": "legacy-capture", "original_query": "2021年", "text": "2021年",
            "intent_plan": {**plan, "time_basis": "capture"},
        })
        assert legacy.status_code == 200, legacy.text
        assert legacy.json()["hits"] == []  # A strict historical plan does not include the estimate.
        saved = await client.post("/api/v1/photo-smart-collections/from-search", headers=api_env.post_headers(csrf), json={
            "name": "历史严格日期", "create_request_id": "legacy-capture-smart",
            "source_token": legacy.json()["photo_collection_source_token"],
        })
        assert saved.status_code == 200, saved.text
        smart = saved.json()["collection"]
        page = await client.get(f"/api/v1/photo-smart-collections/{smart['smart_id']}/assets",
                                params={"instance_token": smart["instance_token"], "order": "effective_desc"})
        assert page.status_code == 200, page.text
        assert page.json()["assets"] == []
    api_env.scenario(scenario)


def test_effective_timeline_mixes_capture_and_estimates_with_stable_paging(api_env):
    from photo_search.api.timeline import timeline_page, timeline_periods
    from photo_search.taken_time.contract import civil_key

    for number in range(4):
        api_env.add_photo(f"photo-{number}.jpg", color=(number * 40, 50, 60))
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    ids = [int(row[0]) for row in catalog.read_all("SELECT asset_id FROM assets ORDER BY asset_id")]
    assert len(ids) == 4
    with catalog.write() as connection:
        initialize_state(connection, offset_minutes=0)
        backfill_batch(connection, now_ms=1)
        backfill_batch(connection, now_ms=2)
        connection.execute("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='CAPTURE' WHERE asset_id=?", (civil_key(2020,1,1), ids[0]))
        connection.execute("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='FILE_MTIME' WHERE asset_id=?", (civil_key(2021,1,1), ids[1]))
        connection.execute("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='FILE_CREATION' WHERE asset_id=?", (civil_key(2021,1,1), ids[2]))
        connection.execute("UPDATE asset_effective_times SET effective_time_sort=NULL,effective_time_source='UNKNOWN' WHERE asset_id=?", (ids[3],))
    first = timeline_page(catalog, time_basis="effective", limit=2)
    second = timeline_page(catalog, time_basis="effective", limit=2, cursor=first["next_cursor"])
    assert [x["asset_id"] for x in first["assets"] + second["assets"]] == [ids[2], ids[1], ids[0], ids[3]]
    assert [x["date_state"] for x in first["assets"]] == ["estimated", "estimated"]
    assert second["assets"][-1]["date_state"] == "pending"
    assert [x["asset_id"] for x in timeline_page(catalog, time_basis="effective", year=2020)["assets"]] == [ids[0]]
    assert [x["asset_id"] for x in timeline_page(catalog, time_basis="effective", bucket="estimated")["assets"]] == [ids[2], ids[1]]
    assert [x["asset_id"] for x in timeline_page(catalog, time_basis="effective", effective_from="2021-01-01")["assets"]] == [ids[2], ids[1]]
    assert [x["asset_id"] for x in timeline_page(catalog, time_basis="effective", bucket="pending", effective_from="2021-01-01")["assets"]] == [ids[3]]
    assert [x["asset_id"] for x in timeline_page(catalog, time_basis="capture", capture_from="2019-01-01")["assets"]] == []
    counts = timeline_periods(catalog, time_basis="effective")
    assert counts["counts"] == {"effective_total": 4, "trusted": 1, "estimated": 2, "unknown": 0, "pending": 1}
    assert counts["years"] == [{"year": 2021, "count": 2}, {"year": 2020, "count": 1}]


def test_source_coverage_is_persisted_after_requested_refresh(api_env):
    from photo_search.source_statistics import effective_time_coverage

    api_env.add_photo("coverage.jpg")
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    assert effective_time_coverage(catalog.connection, source["source_id"]) == {"complete": False}
    with catalog.write() as connection:
        initialize_state(connection, offset_minutes=0)
        backfill_batch(connection, now_ms=1)
        backfill_batch(connection, now_ms=2)
        connection.execute("INSERT INTO metadata(key,value) VALUES('video_beijing_time_rules_version','1')")
    coverage = effective_time_coverage(catalog.connection, source["source_id"])
    assert coverage == {"complete": True, "capture": 0, "estimated": 1, "unknown": 0, "pending": 0}

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        response = await client.post(f"/api/v1/source-statistics/{source['source_id']}", headers=api_env.post_headers(csrf))
        assert response.status_code == 200, response.text
        assert response.json()["detail"]["counts"]["effective_time"] == coverage

    api_env.scenario(scenario)


def test_personal_search_effective_time_types_and_date_range(api_env):
    from photo_search.taken_time.contract import civil_key
    from photo_search.taken_time.effective_catalog import video_migration_batch

    for number in range(4):
        api_env.add_photo(f"search-{number}.jpg", color=(number * 40, 70, 90))
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    catalog = api_env.service.catalog
    ids = [int(row[0]) for row in catalog.read_all("SELECT asset_id FROM assets ORDER BY asset_id")]
    with catalog.write() as connection:
        initialize_state(connection, offset_minutes=0)
        backfill_batch(connection, now_ms=1)
        backfill_batch(connection, now_ms=2)
        while not video_migration_batch(connection, now_ms=3)['complete']:
            pass
        connection.execute("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='CAPTURE' WHERE asset_id=?", (civil_key(2020,1,1), ids[0]))
        connection.execute("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='FILE_MTIME' WHERE asset_id=?", (civil_key(2021,1,1), ids[1]))
        connection.execute("UPDATE asset_effective_times SET effective_time_sort=NULL,effective_time_source='UNKNOWN' WHERE asset_id IN (?,?)", ids[2:])
        connection.execute("INSERT INTO asset_metadata(asset_id,taken_at_raw,taken_at_sort,time_source,time_confidence) VALUES (?,'x',NULL,'FILE_MTIME','LOW')", (ids[2],))

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        async def search(**params):
            body = {"request_id":"effective-search", "original_query":"", "retrieval_mode":"text",
                    "manual_time_override":True, "manual_time_basis":"effective", **params}
            response = await client.post("/api/v1/search/place-aware", headers=api_env.post_headers(csrf), json=body)
            assert response.status_code == 200, response.text
            return [hit["asset_id"] for hit in response.json()["hits"]]
        assert await search() == ids
        assert await search(manual_capture_status="capture") == [ids[0]]
        assert await search(manual_capture_status="estimated") == [ids[1]]
        assert await search(manual_capture_status="unknown", effective_from="2021-01-01") == [ids[2]]
        assert await search(manual_capture_status="pending") == [ids[3]]
        assert await search(effective_from="2020-06-01", effective_to_exclusive="2022-01-01") == [ids[1]]
        window_body = {"request_id":"effective-window", "original_query":"", "retrieval_mode":"text"}
        first = await client.post("/api/v1/search/filter-window?order=effective_desc&limit=2",
                                  headers=api_env.post_headers(csrf), json=window_body)
        assert first.status_code == 200, first.text
        second = await client.post("/api/v1/search/filter-window?order=effective_desc&limit=2&cursor=" + first.json()["next_cursor"],
                                   headers=api_env.post_headers(csrf), json=window_body)
        assert second.status_code == 200, second.text
        assert [hit["asset_id"] for body in (first, second) for hit in body.json()["assets"]] == [ids[1], ids[0], ids[3], ids[2]]
        metadata_first = await client.post('/api/v1/search/filter-window', params={'order':'effective_desc','limit':1,'position_metadata':'true'}, headers=api_env.post_headers(csrf), json=window_body)
        assert metadata_first.status_code == 200, metadata_first.text
        assert metadata_first.json()['assets'][0]['asset_id'] == ids[1]
        assert metadata_first.json()['position_start'] == 0 and metadata_first.json()['position_total'] == 2
        metadata_second = await client.post('/api/v1/search/filter-window', params={'order':'effective_desc','limit':1,'cursor':metadata_first.json()['next_cursor'],'position_metadata':'true'}, headers=api_env.post_headers(csrf), json=window_body)
        assert metadata_second.status_code == 200, metadata_second.text
        assert metadata_second.json()['assets'][0]['asset_id'] == ids[0] and metadata_second.json()['position_start'] == 1
        incompatible = await client.post('/api/v1/search/filter-window', params={'order':'capture_desc','position_metadata':'true'}, headers=api_env.post_headers(csrf), json=window_body)
        assert incompatible.status_code == 422
        span = await client.post("/api/v1/search/filter-window?order=effective_desc&navigation_range=true",
                                 headers=api_env.post_headers(csrf), json=window_body)
        assert span.status_code == 200, span.text
        assert (span.json()["earliest"], span.json()["latest"]) == ("2020-01-01", "2021-01-01")
        position_summary = await client.post('/api/v1/search/filter-window', params={'order':'effective_desc','navigation_range':'true','position_summary':'true'}, headers=api_env.post_headers(csrf), json=window_body)
        assert position_summary.status_code == 200, position_summary.text
        position_info = position_summary.json()
        assert position_info['position_total'] == 2
        for index, asset_id in enumerate((ids[1], ids[0])):
            located = await client.post('/api/v1/search/filter-window', params={'order':'effective_desc','seek_position':index,'limit':1,'position_revision':position_info['position_revision']}, headers=api_env.post_headers(csrf), json=window_body)
            assert located.status_code == 200, located.text
            assert located.json()['seek_asset_id'] == asset_id
            assert located.json()['position_start'] == index
        invalid = await client.post('/api/v1/search/filter-window', params={'order':'effective_desc','seek_position':0,'position_revision':'invalid'}, headers=api_env.post_headers(csrf), json=window_body)
        assert invalid.status_code == 409
        changed_scope = await client.post('/api/v1/search/filter-window', params={'order':'effective_desc','seek_position':0,'position_revision':position_info['position_revision']}, headers=api_env.post_headers(csrf), json={**window_body,'manual_time_override':True,'manual_time_basis':'effective','effective_from':'2021-01-01'})
        assert changed_scope.status_code == 409
        sought = await client.post("/api/v1/search/filter-window?order=effective_desc&seek_date=1960-01-01&limit=1",
                                   headers=api_env.post_headers(csrf), json=window_body)
        assert sought.status_code == 200, sought.text
        assert sought.json()["seek_asset_id"] == sought.json()["assets"][0]["asset_id"] == ids[0]
        assert sought.json()["previous_cursor"]
        previous = await client.post("/api/v1/search/filter-window", params={"order":"effective_desc", "limit":1,
                                     "before_cursor":sought.json()["previous_cursor"]},
                                     headers=api_env.post_headers(csrf), json=window_body)
        assert previous.status_code == 200 and previous.json()["assets"][0]["asset_id"] == ids[1]
    api_env.scenario(scenario)


def test_memories_include_estimated_dates_and_label_preview(api_env, monkeypatch):
    from datetime import date

    from photo_search.api.memories import MemoriesCache
    from photo_search.taken_time.contract import civil_key

    api_env.add_photo("memory.jpg")
    source = api_env.register_source()
    api_env.scan(source["source_id"])
    asset_id = api_env.first_asset_id()
    catalog = api_env.service.catalog
    with catalog.write() as connection:
        initialize_state(connection, offset_minutes=0)
        backfill_batch(connection, now_ms=1)
        backfill_batch(connection, now_ms=2)
        connection.execute("UPDATE asset_effective_times SET effective_time_sort=?,effective_time_source='FILE_MTIME' WHERE asset_id=?", (civil_key(2020, 4, 15, 10), asset_id))
    cache = MemoriesCache(catalog)
    result = cache.card_state(catalog, memory_type="day", now=date(2026, 4, 15))
    assert result["cards"]["day"][0]["year"] == 2020
    preview = cache.preview_state(catalog, memory_type="day", year=2020, now=date(2026, 4, 15))
    assert preview["estimated_count"] == 1
    assert preview["assets"][0]["display_time"] == {"source": "mtime", "value": "2020-04-15T10:00:00.000"}
    from photo_search.api import memories
    from photo_search.api.timeline import timeline_page

    monkeypatch.setattr(memories, "_service_day", lambda: date(2026, 4, 15))
    timeline = timeline_page(catalog, memory_type="day")
    assert [item["asset_id"] for item in timeline["assets"]] == [asset_id]
    assert timeline["assets"][0]["date_state"] == "estimated"
    all_results = timeline_page(catalog, time_basis="effective", memory_range=True,
                                effective_from="2020-04-15", effective_to_exclusive="2020-04-16")
    assert [item["asset_id"] for item in all_results["assets"]] == [asset_id]
    from photo_search.api.timeline import timeline_periods

    all_periods = timeline_periods(catalog, time_basis="effective", memory_range=True,
                                   effective_from="2020-04-15", effective_to_exclusive="2020-04-16")
    assert all_periods["counts"]["estimated"] == 1
