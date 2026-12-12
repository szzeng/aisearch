"""Bounded location projections preserve stable selection and database-only reads."""

from photo_search.api.queries import location_summaries_by_asset


def test_location_summaries_batch_selection_and_missing_values():
    class Catalog:
        calls = 0

        def read_all(self, sql, params):
            self.calls += 1
            assert "file_locations" in sql and "source_roots" in sql
            assert params == (1, 2, 3, 4)
            def location(asset, location_id, source, name, path, status):
                return {"asset_id": asset, "location_id": location_id, "source_id": source,
                        "display_name": name, "relative_path": path, "availability": status,
                        "size": 1, "mtime_ns": 1}
            return [
                location(1, 1, 1, "旧库", "旧/照片.jpg", "MISSING"),
                location(1, 5, 2, "家庭照片", r"2024\春节\IMG.JPG", "PRESENT"),
                location(1, 9, 3, "备份", "备份/IMG.JPG", "PRESENT"),
                location(2, 4, 1, "旧库", "已离线.jpg", "MISSING"),
                location(3, 3, 2, "家庭照片", "单张.jpg", "PRESENT"),
            ]

    catalog = Catalog()
    result = location_summaries_by_asset(catalog, [1, 2, 3, 4])
    assert catalog.calls == 1
    assert result[1] == {"location_count": 3, "current_location": {
        "source_id": 2, "source_display_name": "家庭照片",
        "relative_path": r"2024\春节\IMG.JPG", "availability": "PRESENT"}}
    assert result[2]["current_location"]["availability"] == "MISSING"
    assert result[3]["location_count"] == 1
    assert result[4] == {"location_count": 0, "current_location": None}
    assert location_summaries_by_asset(catalog, []) == {}
    assert catalog.calls == 1


def test_search_location_projection_rejects_revision_drift(api_env):
    import pytest

    from photo_search.api.errors import ApiError
    from photo_search.api.routes import _search_page_locations

    api_env.add_photo("位置/照片.jpg", noise=3)
    api_env.scan(api_env.register_source("搜索图库")["source_id"])
    catalog = api_env.service.catalog
    asset_id = int(catalog.read_one("SELECT asset_id FROM assets LIMIT 1")[0])
    revision = int(catalog.read_one("SELECT revision FROM catalog_filter_revision WHERE revision_id=1")[0])
    original = {"catalog_filter_revision": revision, "hits": [{"asset_id": asset_id, "rank": 1}]}
    result = _search_page_locations(catalog, original)
    assert result["hits"][0]["current_location"]["source_display_name"] == "搜索图库"
    assert result["hits"][0]["rank"] == 1
    assert "current_location" not in original["hits"][0]
    with catalog.write() as connection:
        connection.execute("UPDATE catalog_filter_revision SET revision=revision+1 WHERE revision_id=1")
    with pytest.raises(ApiError) as caught:
        _search_page_locations(catalog, original)
    assert caught.value.code == "CATALOG_FILTER_REVISION_STALE"
