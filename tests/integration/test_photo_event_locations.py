"""Event place labels use current place authority and bounded preview samples."""

import asyncio

from p4_cn_fixtures import install, resolve_batch

from integration.test_p4_place_auto_flow import install_fixture, seed_current_geo_and_resolution
from integration.test_p4_place_cn import seed
from photo_search.api.photo_events import _travel_places
from photo_search.places import albums, cn_facets
from photo_search.places.event_locations import summaries


def view(api_env, *previews):
    events = [{"preview": list(p)} for p in previews]
    with api_env.service.catalog.read_snapshot():
        summaries(api_env.service.catalog, api_env.data_root, events)
    return [event.get("location_summary") for event in events]


def test_cn_manual_exclusion_and_live_input(api_env):
    catalog = api_env.service.catalog
    install(catalog, api_env.tmp_path)
    ids = seed(api_env, count=5)
    resolve_batch(catalog, api_env.data_root)
    expected = {"locations": [{"label": "浙江省 · 杭州市 · 西湖区", "source": "GPS_ADMIN"}]}
    assert view(api_env, ids, [ids[0], ids[1]]) == [expected, expected]
    async def changes(client):
        csrf = await api_env.authenticate(client)
        city = catalog.read_one("SELECT place_id FROM place_external_refs WHERE external_id='city-shanghai'")[0]
        for asset, action, target in [(ids[0], "unassign", None), (ids[2], "assign", city)]:
            response = await client.put(f"/api/v1/assets/{asset}/place-assignment", json={
                "action": action, "target_place_id": target, "expected_revision": 0,
                "request_id": f"event-place-{asset}"}, headers=api_env.post_headers(csrf))
            assert response.status_code == 200, response.text
        assert view(api_env, ids)[0] == {"locations": [
            {"label": "浙江省 · 杭州市 · 西湖区", "source": "GPS_ADMIN"},
            {"label": "上海", "source": "MANUAL"}]}
        with catalog.write() as connection:
            operation = connection.execute("SELECT operation_id FROM place_operations LIMIT 1").fetchone()[0]
            connection.execute("INSERT INTO asset_place_exclusions VALUES (?,?,1,1,?,1,1)",
                               (ids[4], city, operation))
        assert view(api_env, [ids[0], ids[4]]) == [None]
        with catalog.read_snapshot():
            rows = [(i,) for i in ids]
            cards = _travel_places(catalog, api_env.data_root, {"kind": "travel"}, rows)
            assert cards == {ids[1]: expected["locations"][0], ids[3]: expected["locations"][0],
                             ids[2]: {"label": "上海市", "source": "MANUAL"}}
            assert not _travel_places(catalog, api_env.data_root, {"kind": "activity"}, rows)
        with catalog.write() as connection:
            connection.execute("UPDATE asset_place_exclusions SET active=0 WHERE asset_id=?", (ids[4],))
            connection.execute("UPDATE cn_dataset_regions SET name='新西湖区' WHERE name='西湖区'")
        assert view(api_env, [ids[4]])[0]["locations"][0]["label"].endswith("新西湖区")
        with catalog.write() as connection:
            connection.execute("UPDATE places SET canonical_name=? WHERE place_id=?",
                               ("浙江省 · 杭州市 · 新西湖区", city))
        for group in ([ids[2], ids[4]], [ids[4], ids[2]]):
            assert view(api_env, group)[0]["locations"] == [
                {"label": "浙江省 · 杭州市 · 新西湖区", "source": "MANUAL"}]
        with catalog.write() as connection:
            connection.execute("UPDATE asset_geo_facts SET input_revision=? WHERE asset_id=?", ("0" * 64, ids[4]))
        assert view(api_env, [ids[0], ids[4]]) == [None]
        assert view(api_env, [ids[1]])[0] is not None
        package_root = api_env.tmp_path / "replacement-package"
        package_root.mkdir()
        install(catalog, package_root, legacy_jinan=True)
        assert view(api_env, [ids[1]]) == [None]
    api_env.scenario(changes)


def test_nearby_distance_tie_invalid_and_unassigned(api_env, monkeypatch):
    city = install_fixture(api_env)
    ids = seed(api_env, count=4)
    # seed() creates GPS facts; replace those so the album fixture can build resolutions.
    with api_env.service.catalog.write() as connection:
        connection.execute("DELETE FROM asset_geo_facts")
    for i, asset_id in enumerate(ids):
        seed_current_geo_and_resolution(api_env, asset_id, first_distance=50001 if i == 1 else None, tie=i == 2)
    # This fixture's nearest city is Chinese; simulate a non-CN dataset city for the display eligibility check.
    with api_env.service.catalog.write() as connection:
        connection.execute("DELETE FROM cn_base_china_places WHERE place_id=?", (city,))
    async def map_rows(client):
        await api_env.authenticate(client)
        page = await client.get("/api/v1/map/assets", params={"limit": 48})
        assert page.status_code == 200, page.text
        return {a["asset_id"]: a for a in page.json()["assets"]}

    with monkeypatch.context() as patch:
        patch.setattr(albums, "_INDEX_CACHE", {})
        reads = []
        patch.setattr(albums.dataset_module, "read_manifest", lambda *args: reads.append(args))
        cold = api_env.scenario(map_rows)
        assert not cold[ids[0]].get("card_place")
        assert not api_env.scenario(map_rows)[ids[0]].get("card_place")
        with api_env.service.catalog.read_snapshot():
            assert not _travel_places(api_env.service.catalog, api_env.data_root, {"kind": "travel"}, [(ids[0],)])
        assert len(reads) == 1
    # Simulate a fresh process. No visit to the event or place page is needed.
    api_env.context.map_index_retry = None
    monkeypatch.setattr(albums, "_INDEX_CACHE", {})
    async def concurrent_first_pages(client):
        await api_env.authenticate(client)
        pages = await asyncio.gather(*(client.get("/api/v1/map/assets") for _ in range(2)))
        for page in pages:
            assert page.status_code == 200, page.text
            direct = {a["asset_id"]: a for a in page.json()["assets"]}
            assert direct[ids[0]]["card_place"]["source"] == "GPS_NEARBY_CITY"
            assert not direct[ids[0]]["admin_names"]

    with monkeypatch.context() as patch:
        verify = albums.dataset_module.verify_files
        calls = []

        def verify_once(*args):
            calls.append(1)
            return verify(*args)

        patch.setattr(albums.dataset_module, "verify_files", verify_once)
        api_env.scenario(concurrent_first_pages)
        assert calls == [1]
    results = view(api_env, [ids[0]], [ids[1]], [ids[2]])
    assert results[0]["locations"][0]["source"] == "GPS_NEARBY_CITY"
    assert results[1:] == [None, None]
    warm = api_env.scenario(map_rows)
    assert warm[ids[0]]["admin_names"] == []
    assert warm[ids[0]]["card_place"] == results[0]["locations"][0]
    assert all("card_place" not in warm[i] for i in ids[1:3])
    with api_env.service.catalog.read_snapshot():
        assert _travel_places(api_env.service.catalog, api_env.data_root, {"kind": "travel"},
                              [(i,) for i in ids[:3]]) == {ids[0]: results[0]["locations"][0]}
    with api_env.service.catalog.write() as connection:
        connection.execute("UPDATE asset_geo_facts SET status='INVALID', latitude=NULL, longitude=NULL, datum_status='UNSUPPORTED' WHERE asset_id=?", (ids[0],))
        connection.execute("INSERT INTO place_operations(operation_id,request_id,payload_sha256,operation_type,operation_revision,actor,atomic,status,created_at,committed_at) VALUES('exclude-test','exclude-test',?,'ASSIGN',1,'LOCAL_USER',1,'COMMITTED',1,1)", ('0' * 64,))
        connection.execute("INSERT INTO asset_place_exclusions VALUES (?,?,1,1,'exclude-test',1,1)", (ids[3], city))
    assert view(api_env, [ids[0]], [ids[3]]) == [None, None]
    assert "card_place" not in api_env.scenario(map_rows)[ids[3]]


def test_sampled_location_queries_use_asset_indexes(api_env):
    catalog = api_env.service.catalog
    install(catalog, api_env.tmp_path)
    ids = seed(api_env, count=3)
    resolve_batch(catalog, api_env.data_root)
    statements = []
    catalog.connection.set_trace_callback(statements.append)
    try:
        view(api_env, ids)
    finally:
        catalog.connection.set_trace_callback(None)
    selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 8  # fixed per source, independent of sample count
    album_sql = next(sql for sql in selects if "SELECT a.asset_id, a.sha256" in sql)
    album_plan = [row[-1] for row in catalog.connection.execute("EXPLAIN QUERY PLAN " + album_sql)]
    assert not any(line in {"SCAN g", "SCAN v"} for line in album_plan)
    for kind in ("province", "city", "district"):
        sql, params = cn_facets.members_sql(kind, asset_ids=ids)
        plan = [row[-1] for row in catalog.connection.execute("EXPLAIN QUERY PLAN " + sql, params)]
        assert not any(line.startswith(("SCAN g", "SCAN ap")) for line in plan)
