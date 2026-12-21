"""Bounded catalog reads for the effective-time calculation.

This module does not publish time facts or initiate catalog work. A caller must run
reads and writes in the same writer transaction when publishing derived results.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence

from photo_search.media.video import recorded_capture_time_valid
from photo_search.taken_time import contract
from photo_search.taken_time.effective import EffectiveTime, select_effective_time

MAX_BATCH_SIZE = 400
EFFECTIVE_RULES_VERSION = 1


def is_ready(connection: sqlite3.Connection) -> bool:
    """Publish only after backfill and while the underlying capture rules are trusted."""
    row = connection.execute(
        "SELECT b.rules_version,b.complete,m.value FROM effective_time_backfill b "
        "LEFT JOIN metadata m ON m.key=? WHERE b.singleton=1", (contract.RULES_VERSION_KEY,),
    ).fetchone()
    return (row is not None and int(row[0]) == EFFECTIVE_RULES_VERSION and int(row[1]) == 1
            and row[2] is not None and str(row[2]).strip() == str(contract.RULES_VERSION))


def calculate_batch(
    connection: sqlite3.Connection, asset_ids: Sequence[int], *, offset_minutes: int
) -> dict[int, EffectiveTime]:
    """Read facts for at most 400 assets in a constant number of queries.

    The video view wins over photo metadata only when the probe is current and
    complete, exactly as in ``asset_media_time_facts``. Untrusted photo rule
    versions cannot produce capture facts. All registered positions are used,
    while offline sources retain their last confirmed PRESENT positions. A completed
    reconciliation marks deleted positions MISSING, which are no longer candidates.
    """
    ids = sorted({int(asset_id) for asset_id in asset_ids})
    if len(ids) > MAX_BATCH_SIZE:
        raise ValueError("effective-time batch exceeds 400 assets")
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    rule = connection.execute(
        "SELECT value FROM metadata WHERE key=?", (contract.RULES_VERSION_KEY,)
    ).fetchone()
    version_matches = rule is not None and str(rule[0]).strip() == str(contract.RULES_VERSION)
    rows = connection.execute(
        "SELECT a.asset_id,m.asset_id,m.time_source,m.taken_at_sort,"
        "v.asset_id,v.input_revision,v.probe_status,v.time_source,v.capture_time_raw,"
        "v.capture_time_sort,v.timezone_offset,a.sha256 "
        "FROM assets a LEFT JOIN asset_metadata m ON m.asset_id=a.asset_id "
        "LEFT JOIN asset_video_metadata v ON v.asset_id=a.asset_id "
        f"WHERE a.asset_id IN ({marks})", ids,
    ).fetchall()
    result: dict[int, EffectiveTime] = {}
    fallback: dict[int, bool] = {}
    for row in rows:
        (asset_id, photo_id, photo_source, photo_sort, video_id, video_revision,
         video_status, video_source, video_raw, video_sort, video_zone, sha256) = tuple(row)
        video_current = (video_id is not None and video_revision == sha256
                         and video_status in ("READY", "UNSUPPORTED"))
        if video_current:
            source, sort = video_source, video_sort
            capture_trusted = (version_matches and source == "VIDEO_CONTAINER"
                               and recorded_capture_time_valid(video_raw, sort, video_zone))
            processed = version_matches
        else:
            source, sort = photo_source, photo_sort
            capture_trusted = version_matches and photo_id is not None
            processed = version_matches and photo_id is not None
        selected = select_effective_time(
            capture_source=source, capture_sort=sort, capture_trusted=capture_trusted,
            metadata_processed=processed, locations=(),
            offset_minutes=offset_minutes,
        )
        if selected.source == "CAPTURE":
            result[int(asset_id)] = selected
        else:
            fallback[int(asset_id)] = processed
    if fallback:
        fallback_ids = sorted(fallback)
        locations: dict[int, list[tuple[int | None, int | None]]] = {asset_id: [] for asset_id in fallback_ids}
        marks = ",".join("?" for _ in fallback_ids)
        for asset_id, created_ns, mtime_ns in connection.execute(
            "SELECT l.asset_id,c.created_ns,l.mtime_ns FROM file_locations l "
            "LEFT JOIN file_location_creation_times c ON c.location_id=l.location_id "
            f"WHERE l.availability='PRESENT' AND l.asset_id IN ({marks}) "
            "AND NOT EXISTS(SELECT 1 FROM effective_time_pending_locations p WHERE p.location_id=l.location_id) UNION ALL "
            "SELECT asset_id,created_ns,mtime_ns FROM effective_time_pending_locations "
            f"WHERE asset_id IN ({marks})", [*fallback_ids, *fallback_ids],
        ):
            locations[int(asset_id)].append((created_ns, mtime_ns))
        for asset_id in fallback_ids:
            result[asset_id] = select_effective_time(
                capture_source=None, capture_sort=None, capture_trusted=False,
                metadata_processed=fallback[asset_id], locations=locations[asset_id],
                offset_minutes=offset_minutes,
            )
    return result


def initialize_state(connection: sqlite3.Connection, *, offset_minutes: int) -> None:
    """Persist one fixed offset on first use; subsequent restarts retain it."""
    if not connection.in_transaction:
        raise ValueError("effective-time state requires a writer transaction")
    if (isinstance(offset_minutes, bool) or not isinstance(offset_minutes, int)
            or not contract.MIN_OFFSET_MINUTES <= offset_minutes <= contract.MAX_OFFSET_MINUTES):
        raise ValueError("fixed time offset is outside the supported range")
    connection.execute(
        "INSERT OR IGNORE INTO effective_time_backfill "
        "(singleton, rules_version, offset_minutes, last_asset_id, complete) VALUES (1,1,?,0,0)",
        (offset_minutes,),
    )


def store_batch(connection: sqlite3.Connection, values: dict[int, EffectiveTime]) -> list[int]:
    """Persist changed time/source pairs inside the caller's transaction."""
    if not connection.in_transaction:
        raise ValueError("effective-time writes require a writer transaction")
    if len(values) > MAX_BATCH_SIZE:
        raise ValueError("effective-time batch exceeds 400 assets")
    if not values:
        return []
    ids = sorted(values)
    marks = ",".join("?" for _ in ids)
    current = {int(row[0]): (row[1], row[2]) for row in connection.execute(
        "SELECT asset_id,effective_time_sort,effective_time_source "
        f"FROM asset_effective_times WHERE asset_id IN ({marks})", ids,
    )}
    changed = [asset_id for asset_id in ids if current.get(asset_id) != (
        values[asset_id].sort_key, values[asset_id].source)]
    connection.executemany(
        "INSERT INTO asset_effective_times(asset_id,effective_time_sort,effective_time_source) "
        "VALUES (?,?,?) ON CONFLICT(asset_id) DO UPDATE SET "
        "effective_time_sort=excluded.effective_time_sort,"
        "effective_time_source=excluded.effective_time_source",
        [(asset_id, values[asset_id].sort_key, values[asset_id].source) for asset_id in changed],
    )
    return changed


def backfill_batch(connection: sqlite3.Connection, *, limit: int = 300, now_ms: int) -> dict:
    """Process one stable ID range atomically and publish once the range is exhausted.

    The owning worker handles pause, stop, and low-priority scheduling. Existing
    fact writes must also maintain affected rows in their own transaction; this
    routine deliberately does not assume this integration has been completed.
    """
    if not connection.in_transaction:
        raise ValueError("effective-time backfill requires a writer transaction")
    if not 1 <= limit <= MAX_BATCH_SIZE:
        raise ValueError("invalid effective-time batch size")
    state = connection.execute(
        "SELECT rules_version,offset_minutes,last_asset_id,complete "
        "FROM effective_time_backfill WHERE singleton=1"
    ).fetchone()
    if state is None or int(state[0]) != 1:
        raise ValueError("effective-time backfill is not initialized for this rules version")
    if state[3]:
        return {"processed": 0, "complete": True, "changed": 0}
    ids = [int(row[0]) for row in connection.execute(
        "SELECT asset_id FROM assets WHERE asset_id>? ORDER BY asset_id LIMIT ?",
        (int(state[2]), int(limit)),
    )]
    if ids:
        changed = store_batch(connection, calculate_batch(connection, ids, offset_minutes=int(state[1])))
        connection.execute("UPDATE effective_time_backfill SET last_asset_id=? WHERE singleton=1", (ids[-1],))
        return {"processed": len(ids), "complete": False, "changed": len(changed)}
    from photo_search.places.revision import bump_filter_revision

    connection.execute("UPDATE effective_time_backfill SET complete=1 WHERE singleton=1")
    from photo_search.source_statistics import invalidate_for_business_operation
    invalidate_for_business_operation(connection)
    bump_filter_revision(connection, cause="EFFECTIVE_TIME_READY", now_ms=now_ms, all_assets=True)
    return {"processed": 0, "complete": True, "changed": 0}


def refresh_assets_in_transaction(
    connection: sqlite3.Connection, asset_ids: Sequence[int], *, now_ms: int,
    already_notified: bool = False,
) -> list[int]:
    """Refresh a bounded affected set; notification shares the caller transaction.

    No work is performed until a backfill state has been initialized. While the
    initial backfill is incomplete the values are not visible and do not cause
    revision events. A caller that already moves the catalog revision for the
    same facts can set ``already_notified`` to avoid a second revision event.
    """
    if not connection.in_transaction:
        raise ValueError("effective-time refresh requires a writer transaction")
    ids = sorted({int(value) for value in asset_ids})
    if not ids:
        return []
    state = connection.execute(
        "SELECT rules_version,offset_minutes,complete FROM effective_time_backfill WHERE singleton=1"
    ).fetchone()
    if state is None:
        return []
    if int(state[0]) != 1:
        raise ValueError("effective-time rules version mismatch")
    changed = []
    coverage_changed = False
    for start in range(0, len(ids), MAX_BATCH_SIZE):
        batch = ids[start:start + MAX_BATCH_SIZE]
        calculated = calculate_batch(connection, batch, offset_minutes=int(state[1]))
        marks = ",".join("?" for _ in batch)
        previous = {int(row[0]): row[1] for row in connection.execute(
            f"SELECT asset_id,effective_time_source FROM asset_effective_times WHERE asset_id IN ({marks})", batch)}
        def category(source: str | None) -> str | None:
            return "estimated" if source in ("FILE_CREATION", "FILE_MTIME") else source
        coverage_changed |= any(category(previous.get(asset_id)) != category(value.source)
                                for asset_id, value in calculated.items())
        changed.extend(store_batch(connection, calculated))
    if changed and state[2] and not already_notified:
        from photo_search.places.revision import bump_filter_revision

        bump_filter_revision(connection, cause="EFFECTIVE_TIME_CHANGED", now_ms=now_ms, asset_ids=changed)
    if coverage_changed and state[2]:
        from photo_search.source_statistics import invalidate_for_business_operation
        invalidate_for_business_operation(connection)
    return changed


def run_background_batch(catalog, *, limit: int = 300) -> dict:
    """Run one short optional batch on the existing prioritized catalog worker."""
    connection = catalog.connection
    previous_timeout = int(connection.execute("PRAGMA busy_timeout").fetchone()[0])
    try:
        connection.execute("PRAGMA busy_timeout=100")
        with catalog.write() as writer:
            return backfill_batch(writer, limit=limit, now_ms=catalog.now_ms())
    finally:
        connection.execute(f"PRAGMA busy_timeout={previous_timeout}")


def initialize_catalog(catalog) -> None:
    """Capture the local UTC offset once, before background or scan workers run."""
    import datetime as dt

    connection = catalog.connection
    if connection.execute("SELECT 1 FROM effective_time_backfill WHERE singleton=1").fetchone():
        return
    offset = dt.datetime.now().astimezone().utcoffset()
    seconds = 0 if offset is None else int(offset.total_seconds())
    if seconds % 60:
        raise ValueError("the library timezone offset must be an integral minute")
    with catalog.write() as writer:
        initialize_state(writer, offset_minutes=seconds // 60)


def published_views(connection: sqlite3.Connection, asset_ids: Sequence[int]) -> dict[int, dict]:
    """Project a bounded page only after historical backfill is fully published."""
    ids = sorted({int(value) for value in asset_ids})
    if not ids:
        return {}
    if len(ids) > MAX_BATCH_SIZE:
        raise ValueError("effective-time projection exceeds 400 assets")
    if not is_ready(connection):
        return {}
    marks = ",".join("?" for _ in ids)
    rows = connection.execute(
        "SELECT e.asset_id,e.effective_time_sort,e.effective_time_source,"
        "EXISTS(SELECT 1 FROM asset_media_time_facts m WHERE m.asset_id=e.asset_id) "
        "FROM asset_effective_times e "
        f"WHERE e.asset_id IN ({marks})", ids,
    )
    result = {}
    for asset_id, sort_key, source, processed in rows:
        # A missing/untrusted original metadata fact is pending only when there
        # is no usable derived time; a file estimate remains an estimate.
        pending = source == "UNKNOWN" and not bool(processed)
        result[int(asset_id)] = {
            "value": None if sort_key is None else contract.normalize_bound(int(sort_key)),
            "sort_key": None if sort_key is None else int(sort_key),
            "source": str(source),
            "state": "PENDING" if pending else "READY",
        }
    return result


def published_views_batched(connection: sqlite3.Connection, asset_ids: Sequence[int]) -> dict[int, dict]:
    """Project an existing bounded candidate set in SQLite-safe chunks."""
    result: dict[int, dict] = {}
    for start in range(0, len(asset_ids), MAX_BATCH_SIZE):
        result.update(published_views(connection, asset_ids[start:start + MAX_BATCH_SIZE]))
    return result
