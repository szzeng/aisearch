"""Focused homepage timeline entry and basic cursor-browse smoke tests."""

from __future__ import annotations

import asyncio

from conftest import ApiEnv
from p2_search_fixtures import assign_place, install_source_places
from p4_time_fixtures import write_exif_jpeg


def test_homepage_timeline_assets_and_basic_browse(api_env: ApiEnv) -> None:
    for number in range(3):
        write_exif_jpeg(
            api_env.library / f"timeline-{number}.jpg",
            original=f"2022:01:0{number + 1} 12:00:00",
            color=(30 + number * 60, 50, 80),
        )
    source = api_env.register_source()
    api_env.scan(int(source["source_id"]))
    from photo_search.taken_time.effective_catalog import (
        backfill_batch,
        initialize_state,
        video_migration_batch,
    )
    with api_env.service.catalog.write() as db:
        initialize_state(db, offset_minutes=0)
        while not backfill_batch(db, now_ms=1)["complete"]:
            pass
        while not video_migration_batch(db, now_ms=1)["complete"]:
            pass

    async def scenario() -> None:
        async with api_env.client() as client:
            await api_env.authenticate(client)

            page = await client.get("/")
            assert page.status_code == 200
            assert 'id="browse-show-timeline"' in page.text
            assert 'id="browse-timeline"' in page.text
            assert 'id="browse-show-list"' not in page.text
            assert 'id="browse-filter-apply"' not in page.text
            assert 'id="browse-filter-clear"' in page.text
            assert "/web/photo-timeline.js?v=p4-video-viewer-startup-a-1-browse-consistency-1-browse-simplify-a-1-closeout-a-1" in page.text
            assert "/web/photo-timeline.css?v=p4-auto-restore-a-1" in page.text

            script = await client.get("/web/photo-timeline.js")
            stylesheet = await client.get("/web/photo-timeline.css")
            date_script = await client.get("/web/photo-date-navigation.js")
            date_styles = await client.get("/web/photo-date-navigation.css")
            assert script.status_code == 200 and "PhotoTimeline" in script.text
            assert stylesheet.status_code == 200 and ".photo-timeline__page" in stylesheet.text
            assert date_script.status_code == 200 and "PhotoDateNavigation" in date_script.text
            assert date_styles.status_code == 200 and ".photo-date-navigation" in date_styles.text

            first = await client.get(
                "/api/v1/timeline/assets",
                params={"kind": "source", "source_id": source["source_id"], "time_basis": "library", "limit": 2},
            )
            assert first.status_code == 200, first.text
            first_body = first.json()
            assert len(first_body["assets"]) == 2
            assert first_body["next_cursor"]
            assert all(item["thumbnail_url"].startswith("/api/v1/assets/") for item in first_body["assets"])
            assert all(item["location_count"] == 1 for item in first_body["assets"])
            assert all(item["current_location"]["availability"] == "PRESENT" for item in first_body["assets"])
            assert all(item["current_location"]["source_id"] == int(source["source_id"]) for item in first_body["assets"])
            assert all("source_display_name" in item["current_location"] for item in first_body["assets"])

            second = await client.get(
                "/api/v1/timeline/assets",
                params={
                    "kind": "source",
                    "source_id": source["source_id"],
                    "time_basis": "library",
                    "limit": 2,
                    "cursor": first_body["next_cursor"],
                },
            )
            assert second.status_code == 200, second.text
            assert len(second.json()["assets"]) == 1
            assert first_body["assets"][0]["asset_id"] != second.json()["assets"][0]["asset_id"]

            reverse = await client.get(
                "/api/v1/timeline/assets",
                params={"kind": "source", "source_id": source["source_id"], "time_basis": "library",
                        "limit": 2, "before_cursor": second.json()["assets"][0]["anchor"]},
            )
            assert reverse.status_code == 200, reverse.text
            assert [item["asset_id"] for item in reverse.json()["assets"]] == [
                item["asset_id"] for item in first_body["assets"]
            ]
            inclusive_reverse = await client.get(
                "/api/v1/timeline/assets",
                params={"kind": "source", "source_id": source["source_id"], "time_basis": "library",
                        "limit": 2, "before_anchor": second.json()["assets"][0]["anchor"]},
            )
            assert inclusive_reverse.status_code == 200, inclusive_reverse.text
            assert [item["asset_id"] for item in inclusive_reverse.json()["assets"]] == [
                first_body["assets"][-1]["asset_id"], second.json()["assets"][0]["asset_id"]]
            assert inclusive_reverse.json()["previous_cursor"]
            invalid_inclusive = await client.get(
                "/api/v1/timeline/assets", params={"kind": "source", "source_id": source["source_id"],
                    "time_basis": "library", "before_anchor": ""})
            assert invalid_inclusive.status_code == 409
            conflict = await client.get(
                "/api/v1/timeline/assets",
                params={"kind": "source", "source_id": source["source_id"], "time_basis": "library",
                        "before_cursor": second.json()["assets"][0]["anchor"], "cursor": first_body["next_cursor"]},
            )
            assert conflict.status_code == 422

            periods = await client.get(
                "/api/v1/timeline/periods",
                params={"kind": "source", "source_id": source["source_id"], "time_basis": "library"},
            )
            assert periods.status_code == 200, periods.text
            assert periods.json()["counts"]["effective_total"] == 3
            position_scope = {"kind": "source", "source_id": source["source_id"], "time_basis": "effective"}
            summary = await client.get("/api/v1/timeline/assets", params={**position_scope, "navigation_range": "true", "position_summary": "true"})
            assert summary.status_code == 200, summary.text
            info = summary.json()
            assert info["position_total"] == 3
            located = await client.get("/api/v1/timeline/assets", params={**position_scope, "seek_position": 1,
                "position_revision": info["position_revision"], "position_read_version": info["read_version"]})
            assert located.status_code == 200, located.text
            assert located.json()["seek_asset_id"] == located.json()["assets"][1]["asset_id"]
            stale = await client.get("/api/v1/timeline/assets", params={**position_scope, "seek_position": 1,
                "position_revision": "999999", "position_read_version": info["read_version"]})
            assert stale.status_code == 409

    asyncio.run(scenario())


def test_place_timeline_api_keeps_place_identity_and_shared_date_queries(api_env: ApiEnv) -> None:
    for number in range(3):
        write_exif_jpeg(
            api_env.library / f"place-api-{number}.jpg",
            original=f"2020:01:0{number + 1} 12:00:00",
            color=(40 + number * 50, 80, 110),
        )
    source = api_env.register_source()
    api_env.scan(int(source["source_id"]))
    places = install_source_places(api_env.service.catalog)
    assets = {
        str(row["relative_path"]): int(row["asset_id"])
        for row in api_env.service.catalog.read_all(
            "SELECT a.asset_id,l.relative_path FROM assets a JOIN file_locations l USING(asset_id)"
        )
    }
    city_id = places["tokyo"]
    for number in range(3):
        assign_place(
            api_env.service.catalog,
            asset_id=assets[f"place-api-{number}.jpg"],
            place_id=city_id,
            request_id=f"place-api-assign-{number}",
        )

    async def scenario() -> None:
        async with api_env.client() as client:
            await api_env.authenticate(client)
            places_page = await client.get("/places")
            assert places_page.status_code == 200
            assert "/web/photo-timeline.js?v=p4-video-viewer-startup-a-1-browse-consistency-1-browse-simplify-a-1" in places_page.text
            assert "/web/photo-timeline.css?v=p4-auto-restore-a-1" in places_page.text
            first = await client.get(
                "/api/v1/timeline/assets",
                params={"kind": "place", "place_kind": "city", "place_key": str(city_id),
                        "time_basis": "library", "limit": 2},
            )
            assert first.status_code == 200, first.text
            first_body = first.json()
            assert first_body["scope"]["place_kind"] == "city"
            assert first_body["scope"]["place_key"] == str(city_id)
            assert len(first_body["assets"]) == 2 and first_body["next_cursor"]
            second = await client.get(
                "/api/v1/timeline/assets",
                params={"kind": "place", "place_kind": "city", "place_key": str(city_id),
                        "time_basis": "library", "limit": 2,
                        "cursor": first_body["next_cursor"]},
            )
            assert second.status_code == 200, second.text
            assert len(second.json()["assets"]) == 1
            periods = await client.get(
                "/api/v1/timeline/periods",
                params={"kind": "place", "place_kind": "city", "place_key": str(city_id),
                        "time_basis": "library"},
            )
            assert periods.status_code == 200, periods.text
            assert periods.json()["counts"]["effective_total"] == 3

    asyncio.run(scenario())
