"""The place service: one object the transport layer can call without owning a transaction.

Reads go straight through the catalog connection; every write runs inside
``Catalog.write()`` and is handed the injected P2-03 projection refresh, so an authority
change and its outbox event share one ``BEGIN IMMEDIATE`` transaction.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping, Sequence
from typing import Any

from photo_search.catalog.db import Catalog
from photo_search.places import assignments as assignment_module
from photo_search.places import choices as choice_module
from photo_search.places import datasets as dataset_module
from photo_search.places import directory
from photo_search.places import filter as filter_module
from photo_search.places import revision as revision_module
from photo_search.places.contracts import fail, place_view

#: Place-list cursor prefix; the token carries the directory revision it was minted under.
PLACE_CURSOR_PREFIX = "pl1"
DEFAULT_PLACE_PAGE_LIMIT = 50
MAX_PLACE_PAGE_LIMIT = 200


def encode_place_cursor(*, revision: int, place_id: int) -> str:
    payload = f"{PLACE_CURSOR_PREFIX}:{int(revision)}:{int(place_id)}"
    return base64.urlsafe_b64encode(payload.encode("ascii")).decode("ascii").rstrip("=")


def decode_place_cursor(text: str | None, *, current_revision: int) -> int:
    """Decode a directory cursor; a stale revision is a structured 409, not a silent page."""
    if text is None or str(text).strip() == "":
        return 0
    raw = str(text).strip()
    try:
        decoded = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("ascii")
    except (binascii.Error, UnicodeDecodeError, ValueError) as error:
        raise fail("INVALID_CURSOR", "the pagination cursor is not valid") from error
    parts = decoded.split(":")
    if len(parts) != 3 or parts[0] != PLACE_CURSOR_PREFIX:
        raise fail("INVALID_CURSOR", "the pagination cursor is not valid")
    try:
        revision = int(parts[1])
        place_id = int(parts[2])
    except ValueError as error:
        raise fail("INVALID_CURSOR", "the pagination cursor is not valid") from error
    if revision != int(current_revision):
        raise fail(
            "CATALOG_FILTER_REVISION_STALE",
            "the place directory changed since this cursor was issued",
            current_revision=int(current_revision),
        )
    return place_id


def clamp_place_limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_PLACE_PAGE_LIMIT
    if int(limit) < 1:
        raise fail("VALIDATION_ERROR", "limit must be at least 1")
    return min(int(limit), MAX_PLACE_PAGE_LIMIT)


class PlaceService:
    """Thin facade over the catalog plus the place modules."""

    def __init__(
        self,
        catalog: Catalog,
        *,
        refresh: revision_module.ProjectionRefresh | None = None,
        clock: Any | None = None,
    ) -> None:
        self.catalog = catalog
        self.refresh = (
            refresh if refresh is not None else revision_module.projection_refresher(catalog)
        )
        self.clock = clock or catalog.now_ms

    @classmethod
    def open(cls, catalog: Catalog, **options: Any) -> PlaceService:
        return cls(catalog, **options)

    # ------------------------------------------------------------------- reads
    def list_places(
        self,
        *,
        limit: int,
        cursor: str | None = None,
        name: str | None = None,
        kind: str | None = None,
        parent_place_id: int | None = None,
        ancestor_place_id: int | None = None,
        lifecycle: str | None = None,
    ) -> dict[str, Any]:
        connection = self.catalog.connection
        revision = revision_module.read_filter_revision(connection)
        after = decode_place_cursor(cursor, current_revision=revision)
        rows = directory.list_places(
            connection,
            limit=int(limit) + 1,
            after_place_id=after,
            name=name,
            kind=kind,
            parent_place_id=parent_place_id,
            ancestor_place_id=ancestor_place_id,
            lifecycle=lifecycle,
        )
        has_more = len(rows) > int(limit)
        rows = rows[: int(limit)]
        places = [
            place_view(
                row,
                aliases=directory.active_alias_rows(connection, int(row["place_id"])),
                external_refs=directory.external_ref_rows(connection, int(row["place_id"])),
            )
            for row in rows
        ]
        next_cursor = None
        if has_more and rows:
            next_cursor = encode_place_cursor(
                revision=revision, place_id=int(rows[-1]["place_id"])
            )
        return {
            "places": places,
            "limit": int(limit),
            "next_cursor": next_cursor,
            "has_more": has_more,
            "catalog_filter_revision": revision,
        }

    def get_place(self, place_id: int) -> dict[str, Any]:
        return directory.get_place_view(self.catalog.connection, int(place_id))

    def coverage(self) -> dict[str, Any]:
        return filter_module.coverage(self.catalog.connection)

    def datasets(self) -> dict[str, Any]:
        """The read-only dataset projection; never fabricates an active package."""
        return dataset_module.dataset_status(
            self.catalog.connection, data_root=self.catalog.data_root
        )

    def asset_place(self, asset_id: int) -> dict[str, Any]:
        self._require_asset(int(asset_id))
        return filter_module.asset_place_view(self.catalog.connection, int(asset_id))

    def asset_geo(self, asset_id: int) -> dict[str, Any] | None:
        self._require_asset(int(asset_id))
        return filter_module.geo_fact_view(self.catalog.connection, int(asset_id))


    # ------------------------------------------------------------------ writes
    def create_place(
        self,
        *,
        kind: str,
        canonical_name: str,
        parent_place_id: int | None = None,
        aliases: Sequence[Mapping[str, Any]] = (),
        origin: str = "USER",
    ) -> dict[str, Any]:
        now_ms = int(self.clock())
        with self.catalog.write() as connection:
            place_id = directory.create_place(
                connection,
                kind=str(kind),
                canonical_name=canonical_name,
                parent_place_id=parent_place_id,
                origin=str(origin),
                aliases=aliases,
                now_ms=now_ms,
            )
            return directory.get_place_view(connection, place_id)

    def patch_place(
        self,
        *,
        place_id: int,
        expected_revision: int,
        canonical_name: str | None = None,
        aliases: Sequence[Mapping[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        now_ms = int(self.clock())
        with self.catalog.write() as connection:
            return directory.patch_place(
                connection,
                place_id=int(place_id),
                expected_revision=int(expected_revision),
                canonical_name=canonical_name,
                aliases=aliases,
                now_ms=now_ms,
                refresh=self.refresh,
            )

    def retire_place(self, *, place_id: int) -> dict[str, Any]:
        now_ms = int(self.clock())
        with self.catalog.write() as connection:
            return directory.retire_place(
                connection, place_id=int(place_id), now_ms=now_ms, refresh=self.refresh
            )

    def write_assignment(
        self,
        *,
        asset_id: int,
        action: str,
        target_place_id: int | None,
        target_place_ref: str | None = None,
        request_id: str,
        expected_revision: int,
        batch: bool = False,
        origin: str | None = None,
        suggestion_token: str | None = None,
    ) -> dict[str, Any]:
        now_ms = int(self.clock())
        verified_geo_ids = choice_module.verified_geo_source_ids(
            self.catalog, self.catalog.data_root
        )
        with self.catalog.write() as connection:
            if suggestion_token is not None and (origin != "CONFIRMED_SUGGESTION" or target_place_ref is not None):
                raise fail("VALIDATION_ERROR", "a suggestion preview requires a confirmed local target")
            if target_place_ref is not None:
                if target_place_id is not None or action != "ASSIGN":
                    raise fail("VALIDATION_ERROR", "target_place_ref is only valid for ASSIGN")
                target_place_id = choice_module.resolve_selection_ref(
                    connection, target_place_ref, now_ms=now_ms,
                    verified_geo_ids=verified_geo_ids,
                )
            items = [
                {
                    "asset_id": int(asset_id),
                    "action": str(action),
                    "target_place_id": target_place_id,
                    "expected_revision": expected_revision,
                    "origin": origin,
                }
            ]
            return assignment_module.apply_request(
                connection,
                items=items,
                request_id=request_id,
                now_ms=now_ms,
                refresh=self.refresh,
                batch=batch,
                verified_geo_ids=verified_geo_ids,
                suggestion_token=suggestion_token,
            )

    def write_batch(
        self,
        *,
        items: Sequence[Mapping[str, Any]],
        request_id: str,
    ) -> dict[str, Any]:
        now_ms = int(self.clock())
        verified_geo_ids = choice_module.verified_geo_source_ids(
            self.catalog, self.catalog.data_root
        )
        with self.catalog.write() as connection:
            resolved_items = []
            for item in items:
                normalized = dict(item)
                source_ref = normalized.pop("target_place_ref", None)
                if source_ref is not None:
                    if normalized.get("target_place_id") is not None or normalized.get("action") != "ASSIGN":
                        raise fail("VALIDATION_ERROR", "target_place_ref is only valid for ASSIGN")
                    normalized["target_place_id"] = choice_module.resolve_selection_ref(
                        connection, source_ref, now_ms=now_ms,
                        verified_geo_ids=verified_geo_ids,
                    )
                resolved_items.append(normalized)
            return assignment_module.apply_request(
                connection,
                items=resolved_items,
                request_id=request_id,
                now_ms=now_ms,
                refresh=self.refresh,
                batch=True,
                verified_geo_ids=verified_geo_ids,
            )


    # ---------------------------------------------------------------- internals
    def _require_asset(self, asset_id: int) -> None:
        row = self.catalog.read_one("SELECT 1 FROM assets WHERE asset_id = ?", (int(asset_id),))
        if row is None:
            raise fail(
                "PLACE_NOT_FOUND",
                f"asset {int(asset_id)} does not exist",
                asset_ids=[int(asset_id)],
            )
