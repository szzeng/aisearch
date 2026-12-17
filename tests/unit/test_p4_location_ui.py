"""Ensure location projections reach existing page renderers without changing their scopes."""
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "src" / "photo_search" / "web"


def test_search_location_projection_keeps_ranked_and_time_result_fields():
    search = (WEB / "search.js").read_text(encoding="utf-8")
    assert '"/search/by-asset?include_locations=true"' in search
    assert '"/search/place-aware?include_locations=true"' in search
    assert '"/search/image?include_locations=true"' in search
    assert 'include_locations: "true"' in search
    assert 'current_location: asset.current_location' in search
    assert 'location_count: asset.location_count' in search
    assert 'window.PhotoTimeline.locationLabel(hit)' in search
    assert 'hit.hit_reason' in search and 'matched_text:asset.matched_text' in search


def test_map_and_finite_memory_keep_their_existing_identity_and_show_location():
    map_script = (WEB / "map.js").read_text(encoding="utf-8")
    app = (WEB / "app.js").read_text(encoding="utf-8")
    memories = (WEB / "memories.js").read_text(encoding="utf-8")
    assert 'current_location: a.current_location, location_count: a.location_count' in map_script
    assert 'window.PhotoTimeline.locationLabel(a)' in map_script
    assert 'cellPaging === scope.selection' in map_script
    assert 'window.PhotoTimeline.locationLabel(asset)' in memories
    assert 'window.PhotoTimeline.locationLabel(asset)' in app
    assert 'asset.smart_rank' in app and 'collection-asset-remove' in app
