"""Synthetic API coverage for on-demand event and annual theme suggestions."""

import datetime as dt

from p3_persons_page_fixtures import seed_library
from tag_search_fixtures import personal

from photo_search.api import memories
from photo_search.tags import decide, library_identity
from photo_search.taken_time import contract

BASE = "/api/v1/memories"


def test_theme_smoke_on_empty_catalog_keeps_ordinary_memory_cache_cold(api_env, monkeypatch):
    async def scenario(client):
        await api_env.authenticate(client)
        for enabled in (True, False):
            monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "1" if enabled else "0")
            shell = await client.get("/")
            assert ('data-tags-preview="1"' in shell.text) == enabled
            assert 'id="memories-themes"' in shell.text
            assert 'id="photo-events-themes"' in shell.text
            assert "themePanel" in (await client.get("/web/memories.js")).text
            themes = await client.get(BASE + "/themes")
            assert themes.status_code == (200 if enabled else 404), themes.text
            if enabled:
                assert themes.json() == {
                    "library_id": library_identity(api_env.service.catalog.connection),
                    "items": [],
                }
            event = await client.get(BASE + "/events/packaged-smoke/themes")
            assert event.status_code == (409 if enabled else 404), event.text
            assert api_env.context._memories_cache is None

    api_env.scenario(scenario)


def _gps(db, asset):
    digest = db.execute("SELECT sha256 FROM assets WHERE asset_id=?", (asset,)).fetchone()[0]
    db.execute(
        "INSERT INTO asset_geo_facts(asset_id,geo_fact_id,input_revision,fact_revision,status,source,processor_id,raw_fields_checksum_sha256,raw_gps_json,latitude,longitude,datum_status,created_at,updated_at) VALUES(?,?,?,1,'VALID','EXIF_GPS','test',?,'{}',30,120,'WGS84',1,1)",
        (asset, f"event-{asset}", digest, digest),
    )


def test_event_themes_real_discovery_manual_cover_and_ignore(api_env, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "1")
    seeded = seed_library(api_env, {f"event-{i}.jpg": [] for i in range(25)})
    cat = api_env.service.catalog
    ids = [item["asset_id"] for item in seeded.values()]
    day = dt.date.today() - dt.timedelta(days=1)
    with cat.write() as db:
        db.execute(
            "INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)),
        )
        db.execute(
            "INSERT INTO effective_time_backfill VALUES(1,1,0,0,1) ON CONFLICT(singleton) DO UPDATE SET rules_version=1,complete=1"
        )
        for i, asset in enumerate(ids):
            _gps(db, asset)
            db.execute(
                "INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE') ON CONFLICT(asset_id) DO UPDATE SET effective_time_sort=excluded.effective_time_sort,effective_time_source='CAPTURE'",
                (
                    asset,
                    contract.civil_key(day.year, day.month, day.day, 12 + i // 12, (i % 12) * 5),
                ),
            )
    tag = personal(cat, "节日", ids)

    async def scenario(client):
        assert (await client.get(BASE + "/events/missing/themes")).status_code == 401
        csrf = await api_env.authenticate(client)
        headers = api_env.post_headers(csrf)
        scan = await client.post(BASE + "/events/scan", headers=headers)
        assert scan.status_code == 200, scan.text
        event = scan.json()["events"][0]
        short_tag = personal(cat, "短时", event["preview"][:2])
        path = BASE + "/events/" + event["event_id"]
        response = await client.get(path + "/themes")
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["event_id"] == event["event_id"]
        assert {x["tag_id"] for x in result["items"]} == {tag}
        decide(
            cat,
            library_identity(cat.connection),
            tag_id=short_tag,
            asset_ids=event["preview"][3:4],
            action="INCLUDE",
            expected_version=1,
            request_id="event-second-period",
        )
        later = await client.get(path + "/themes")
        assert later.status_code == 200, later.text
        assert {x["tag_id"] for x in later.json()["items"]} == {tag, short_tag}
        assert result["suggested_cover"]["asset_id"] in ids
        assert result["suggested_cover"]["thumbnail_url"].endswith("/cached-thumbnail")
        assert "value" in result["suggested_cover"]["display_time"]
        chosen = ids[0]
        cover = await client.put(path + "/cover", params={"asset_id": chosen}, headers=headers)
        assert cover.status_code == 200, cover.text
        updated = await client.get(path + "/themes")
        assert updated.status_code == 200, updated.text
        assert updated.json()["suggested_cover"] is None
        assert (await client.delete(path, headers=headers)).status_code == 200
        stale = await client.get(path + "/themes")
        assert stale.status_code == 409 and stale.json()["code"] == "PHOTO_EVENTS_STALE"
        monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
        assert (await client.get(path + "/themes")).status_code == 404
        assert (await client.get(BASE + "/themes")).status_code == 404

    api_env.scenario(scenario)


def test_annual_themes_auth_and_fresh_personal_changes(api_env, monkeypatch):
    monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "1")
    seeded = seed_library(api_env, {f"year-{i}.jpg": [] for i in range(3)})
    cat = api_env.service.catalog
    ids = [item["asset_id"] for item in seeded.values()]
    year = memories._service_day().year
    with cat.write() as db:
        db.execute(
            "INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (contract.RULES_VERSION_KEY, str(contract.RULES_VERSION)),
        )
        db.execute(
            "INSERT INTO effective_time_backfill VALUES(1,1,0,0,1) ON CONFLICT(singleton) DO UPDATE SET rules_version=1,complete=1"
        )
        for i, asset in enumerate(ids):
            db.execute(
                "INSERT INTO asset_effective_times VALUES(?,?,'CAPTURE') ON CONFLICT(asset_id) DO UPDATE SET effective_time_sort=excluded.effective_time_sort,effective_time_source='CAPTURE'",
                (asset, contract.civil_key(year - i - 1, 6, 15, 12)),
            )
    tag = personal(cat, "海边", ids)

    async def scenario(client):
        assert (await client.get(BASE + "/themes")).status_code == 401
        await api_env.authenticate(client)
        response = await client.get(BASE + "/themes")
        assert response.status_code == 200, response.text
        item = next(x for x in response.json()["items"] if x["tag_id"] == tag)
        assert {a["asset_id"] for a in item["assets"]} == set(ids)
        assert len({a["year"] for a in item["assets"]}) == 3
        assert all(a["thumbnail_url"].endswith("/cached-thumbnail") for a in item["assets"])
        decide(
            cat,
            library_identity(cat.connection),
            tag_id=tag,
            asset_ids=ids[:2],
            action="RESTORE",
            expected_version=1,
            request_id="annual-remove",
        )
        changed = await client.get(BASE + "/themes")
        assert changed.status_code == 200, changed.text
        assert not changed.json()["items"]

    api_env.scenario(scenario)
