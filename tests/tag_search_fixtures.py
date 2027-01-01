"""Shared helpers for synthetic tag searches."""

from photo_search.tags import create_personal, decide, library_identity

SEARCH = "/api/v1/search/place-aware"
WINDOW = "/api/v1/search/filter-window"


def personal(catalog, name, assets):
    lib = library_identity(catalog.connection)
    tag = create_personal(catalog, lib, name, request_id=f"create-{name}")
    if assets:
        decide(
            catalog,
            lib,
            tag_id=tag,
            asset_ids=assets,
            action="INCLUDE",
            expected_version=0,
            request_id=f"include-{name}",
        )
    return tag


def request(catalog, tag, **extra):
    return {
        "request_id": "tag-search",
        "original_query": "",
        "tag_filter": {"library_id": library_identity(catalog.connection), "include_ids": [tag]},
        **extra,
    }
