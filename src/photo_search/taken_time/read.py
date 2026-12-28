"""Read-only taken-time projections: the per-asset detail and the honesty block.

Everything here is a pure read of the catalog; no path writes anything, and no response ever
carries ``taken_at_raw`` (ADR-0011 §8.4). Two rules of the contract live here because they
are read-side decisions:

* ``filter_active`` - the capture *range* condition only applies while the library's stored
  ``taken_time_rules_version`` equals this build's. When it does not, existing rows must not
  be trusted and must not participate in filtering (ADR-0011 §2), so the predicate becomes
  unsatisfiable and the honesty block reports ``PENDING`` with zero trusted counts.
* ``asset_view`` - the same gate applies to the per-asset object: an untrusted derived row is
  not published as if it were a fact. The row stays in the catalog; the caller sees ``null``
  (and the honesty block explains why), never a stale value dressed up as a fresh one.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from photo_search.taken_time import contract

#: The six stored columns, in the order the detail object needs them.
COLUMNS = (
    "taken_at_raw",
    "taken_at_sort",
    "time_source",
    "time_confidence",
    "timezone_offset",
    "camera",
)


def rules_version(connection: sqlite3.Connection) -> int | None:
    """The stored library-level rule version, or ``None`` when it is absent/unreadable."""
    try:
        row = connection.execute(
            "SELECT value FROM metadata WHERE key = ?", (contract.RULES_VERSION_KEY,)
        ).fetchone()
    except sqlite3.Error:
        return None
    if row is None or row[0] is None:
        return None
    try:
        return int(str(row[0]).strip())
    except (TypeError, ValueError):
        return None


def rules_version_matches(connection: sqlite3.Connection) -> bool:
    """Whether the stored rows may be trusted (and therefore filtered) by this build."""
    return rules_version(connection) == contract.RULES_VERSION


def filter_active(connection: sqlite3.Connection) -> bool:
    """ADR-0011 §2: a capture condition may only run on trusted rows."""
    return rules_version_matches(connection)


def install_video_time_validator(connection: sqlite3.Connection) -> None:
    """Install the snapshot's transition-aware container time check for SQL filters."""
    from photo_search.media.video import legacy_capture_time_valid, recorded_capture_time_valid
    from photo_search.taken_time.effective_catalog import VIDEO_VERSION_KEY

    row = connection.execute("SELECT value FROM metadata WHERE key=?", (VIDEO_VERSION_KEY,)).fetchone()
    legacy_allowed = row is None

    def valid(raw: Any, sort: Any, zone: Any) -> int:
        return int(recorded_capture_time_valid(raw, sort, zone) or
                   (legacy_allowed and legacy_capture_time_valid(raw, sort, zone)))

    connection.create_function("timeline_video_time_valid", 3, valid, deterministic=True)


def capture_predicate(
    connection: sqlite3.Connection,
    capture: contract.CaptureRange | None,
    *,
    alias: str = "a",
) -> tuple[str, list[Any]]:
    """ADR-0011 §6.4: the one capture range predicate over ``<alias>.asset_id``.

    Both surfaces that may carry a capture condition - ``GET /api/v1/assets`` and the search
    scope every retrieval channel is restricted by - use this single fragment, so no surface
    can drift into a second interpretation of the same condition:

    * only ``label = capture`` rows (``EXIF_ORIGINAL``/``EXIF_DIGITIZED``) can match, so
      ``EXIF_ROOT``/``FILE_MTIME``/a missing row never satisfies a time condition;
    * the comparison is civil-to-civil (bounds and ``taken_at_sort`` are wall-clock keys), so
      no timezone conversion happens anywhere;
    * while the stored ``taken_time_rules_version`` differs from this build's the predicate is
      unsatisfiable (``0``), because ADR-0011 §2 forbids filtering on untrusted rows.
    """
    if capture is None or not capture.is_set:
        return "1", []
    if not filter_active(connection):
        return "0", []
    install_video_time_validator(connection)
    places = ", ".join("?" for _ in (*contract.CAPTURE_SOURCES, "VIDEO_CONTAINER"))
    pieces = [
        "EXISTS (SELECT 1 FROM asset_media_time_facts AS m WHERE m.asset_id = "
        f"{alias}.asset_id AND m.time_source IN ({places}) AND m.taken_at_sort IS NOT NULL"
    ]
    from photo_search.taken_time.effective_catalog import video_asset_sql
    pieces.append(" AND ((m.time_source='VIDEO_CONTAINER' AND EXISTS (SELECT 1 FROM asset_video_metadata tv "
                  "WHERE tv.asset_id=m.asset_id AND timeline_video_time_valid(tv.capture_time_raw,tv.capture_time_sort,tv.timezone_offset))) "
                  f"OR (m.time_source!='VIDEO_CONTAINER' AND NOT {video_asset_sql(alias)}))")
    parameters: list[Any] = [*contract.CAPTURE_SOURCES, "VIDEO_CONTAINER"]
    if capture.from_key is not None:
        pieces.append(" AND m.taken_at_sort >= ?")
        parameters.append(int(capture.from_key))
    if capture.to_key is not None:
        pieces.append(" AND m.taken_at_sort < ?")
        parameters.append(int(capture.to_key))
    pieces.append(")")
    return "".join(pieces), parameters


def counts(connection: sqlite3.Connection) -> tuple[int, int, int]:
    """``(assets_total, extracted_assets, capture_time_assets)`` as stored, ungated."""
    assets_total = int(
        connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
    )
    extracted = int(
        connection.execute("SELECT COUNT(*) FROM asset_media_time_facts").fetchone()[0]
    )
    install_video_time_validator(connection)
    from photo_search.taken_time.effective_catalog import video_asset_sql
    captured = int(
        connection.execute(
            "SELECT COUNT(*) FROM asset_media_time_facts m JOIN assets a ON a.asset_id=m.asset_id "
            "LEFT JOIN asset_video_metadata v ON v.asset_id=m.asset_id "
            "WHERE m.time_source IN ('EXIF_ORIGINAL', 'EXIF_DIGITIZED', 'VIDEO_CONTAINER') "
            "AND ((m.time_source='VIDEO_CONTAINER' AND timeline_video_time_valid(v.capture_time_raw,v.capture_time_sort,v.timezone_offset)) "
            f"OR (m.time_source!='VIDEO_CONTAINER' AND NOT {video_asset_sql('a')}))"
        ).fetchone()[0]
    )
    return assets_total, extracted, captured


def state_block(connection: sqlite3.Connection) -> dict[str, Any]:
    """ADR-0011 §8.1: the four-key honesty block, rule-version gate applied."""
    assets_total, extracted, captured = counts(connection)
    return contract.taken_time_block(
        assets_total=assets_total,
        extracted_assets=extracted,
        capture_time_assets=captured,
        rules_version_matches=rules_version_matches(connection),
    )


def asset_view(connection: sqlite3.Connection, asset_id: int) -> dict[str, Any] | None:
    """ADR-0011 §8.1 item 3: the closed per-asset object, or ``None`` when unavailable."""
    if not rules_version_matches(connection):
        return None
    row = connection.execute(
        f"SELECT {', '.join(COLUMNS)} FROM asset_media_time_facts WHERE asset_id = ?",
        (int(asset_id),),
    ).fetchone()
    if row is None:
        return None
    from photo_search.taken_time.effective_catalog import video_display_context
    video = video_display_context(connection, [asset_id])
    if int(asset_id) in video and video[int(asset_id)] is None:
        return None
    return _row_view(row)


def _row_view(row: sqlite3.Row) -> dict[str, Any]:
    sort_key = None if row["taken_at_sort"] is None else int(row["taken_at_sort"])
    source = str(row["time_source"])
    return {
        "taken_at": None if sort_key is None else contract.normalize_bound(sort_key),
        "taken_at_sort": sort_key,
        "time_source": source,
        "time_confidence": str(row["time_confidence"]),
        "timezone_offset_minutes": (
            None if row["timezone_offset"] is None else int(row["timezone_offset"])
        ),
        "label": contract.label_for(source),
        "camera": None if row["camera"] is None else str(row["camera"]),
    }


def asset_views(connection: sqlite3.Connection, asset_ids: list[int], *,
                video_context: dict[int, int | None] | None = None) -> dict[int, dict[str, Any]]:
    """Project one bounded page with the same trust gate as the detail endpoint."""
    if not asset_ids or not rules_version_matches(connection):
        return {}
    marks = ", ".join("?" for _ in asset_ids)
    rows = connection.execute(
        f"SELECT asset_id, {', '.join(COLUMNS)} FROM asset_media_time_facts "
        f"WHERE asset_id IN ({marks})", tuple(int(value) for value in asset_ids),
    ).fetchall()
    video_ids = [int(row["asset_id"]) for row in rows]
    if video_ids:
        if video_context is None:
            from photo_search.taken_time.effective_catalog import video_display_context
            videos = video_display_context(connection, video_ids)
        else:
            videos = video_context
    else:
        videos = {}
    return {int(row["asset_id"]): _row_view(row) for row in rows
            if int(row["asset_id"]) not in videos or videos[int(row["asset_id"])] is not None}


def asset_label(connection: sqlite3.Connection, asset_id: int) -> str | None:
    """The ``capture``/``file_time`` label of one asset, or ``None`` when unpublished."""
    view = asset_view(connection, asset_id)
    return None if view is None else str(view["label"])


__all__ = [
    "COLUMNS",
    "asset_label",
    "asset_view",
    "capture_predicate",
    "counts",
    "filter_active",
    "rules_version",
    "rules_version_matches",
    "state_block",
]
