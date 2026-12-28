"""Bounded catalog reads for the effective-time calculation.

This module does not publish time facts or initiate catalog work. A caller must run
reads and writes in the same writer transaction when publishing derived results.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence

from photo_search.catalog.image_policy import image_location_sql
from photo_search.media.video import _time, legacy_capture_time_valid, recorded_capture_time_valid
from photo_search.taken_time import contract
from photo_search.taken_time.effective import EffectiveTime, select_effective_time

MAX_BATCH_SIZE = 400
EFFECTIVE_RULES_VERSION = 1
VIDEO_RULES_VERSION = "1"
VIDEO_VERSION_KEY = "video_beijing_time_rules_version"
VIDEO_CURSOR_KEY = "video_beijing_time_migration_cursor"


def is_ready(connection: sqlite3.Connection) -> bool:
    """Publish only after backfill and while the underlying capture rules are trusted."""
    row = connection.execute(
        "SELECT b.rules_version,b.complete,m.value FROM effective_time_backfill b "
        "LEFT JOIN metadata m ON m.key=? WHERE b.singleton=1", (contract.RULES_VERSION_KEY,),
    ).fetchone()
    return (row is not None and int(row[0]) == EFFECTIVE_RULES_VERSION and int(row[1]) == 1
            and row[2] is not None and str(row[2]).strip() == str(contract.RULES_VERSION))


def video_migration_complete(connection: sqlite3.Connection) -> bool:
    row = connection.execute("SELECT value FROM metadata WHERE key=?", (VIDEO_VERSION_KEY,)).fetchone()
    return row is not None and str(row[0]).strip() == VIDEO_RULES_VERSION


def published_relation(connection: sqlite3.Connection, alias: str = "e") -> str:
    """SQL relation with the same migration-time rules as published_views.

    The completed case retains the original indexed table. The transition case
    applies the common video classification and validator before ordering/limits.
    """
    if video_migration_complete(connection):
        return f"asset_effective_times {alias}"
    from photo_search.taken_time.read import install_video_time_validator
    install_video_time_validator(connection)
    video = video_asset_sql("va")
    trusted = ("vv.asset_id IS NOT NULL AND vv.probe_status IN ('READY','UNSUPPORTED') "
               "AND vv.time_source='VIDEO_CONTAINER' AND "
               "timeline_video_time_valid(vv.capture_time_raw,vv.capture_time_sort,vv.timezone_offset)")
    complete = f"(SELECT value FROM metadata WHERE key='{VIDEO_VERSION_KEY}')='{VIDEO_RULES_VERSION}'"
    key = f"CASE WHEN {complete} THEN et.effective_time_sort WHEN {video} THEN CASE WHEN {trusted} THEN vv.capture_time_sort END ELSE et.effective_time_sort END"
    source = f"CASE WHEN {complete} THEN et.effective_time_source WHEN {video} THEN CASE WHEN {trusted} THEN 'CAPTURE' ELSE 'UNKNOWN' END ELSE et.effective_time_source END"
    return (f"(SELECT et.asset_id,({key}) AS effective_time_sort,({source}) AS effective_time_source, "
            f"CASE WHEN NOT COALESCE(({complete}),0) AND {video} AND NOT COALESCE(({trusted}),0) THEN 1 ELSE 0 END AS video_pending "
            "FROM asset_effective_times et JOIN assets va ON va.asset_id=et.asset_id "
            "LEFT JOIN asset_video_metadata vv ON vv.asset_id=va.asset_id AND vv.input_revision=va.sha256) " + alias)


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
        "SELECT value,(SELECT value FROM metadata WHERE key=?) FROM metadata WHERE key=?",
        (VIDEO_VERSION_KEY, contract.RULES_VERSION_KEY),
    ).fetchone()
    version_matches = rule is not None and str(rule[0]).strip() == str(contract.RULES_VERSION)
    video_migration_pending = rule is not None and rule[1] is None
    rows = connection.execute(
        "SELECT a.asset_id,m.asset_id,m.time_source,m.taken_at_sort,"
        "v.asset_id,v.input_revision,v.probe_status,v.time_source,v.capture_time_raw,"
        "v.capture_time_sort,v.timezone_offset,a.sha256, "
        "(v.asset_id IS NOT NULL AND v.input_revision=a.sha256) OR "
        "((EXISTS(SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id "
        "AND LOWER(SUBSTR(l.relative_path,-4))='.mp4') OR EXISTS "
        "(SELECT 1 FROM effective_time_pending_locations p JOIN file_locations l ON l.location_id=p.location_id "
        "WHERE p.asset_id=a.asset_id AND LOWER(SUBSTR(l.relative_path,-4))='.mp4')) AND NOT "
        f"(EXISTS(SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id AND {image_location_sql('l')}) "
        "OR EXISTS(SELECT 1 FROM effective_time_pending_locations p JOIN file_locations l "
        f"ON l.location_id=p.location_id WHERE p.asset_id=a.asset_id AND {image_location_sql('l')}))) "
        "FROM assets a LEFT JOIN asset_metadata m ON m.asset_id=a.asset_id "
        "LEFT JOIN asset_video_metadata v ON v.asset_id=a.asset_id "
        f"WHERE a.asset_id IN ({marks})", ids,
    ).fetchall()
    result: dict[int, EffectiveTime] = {}
    fallback: dict[int, tuple[bool, bool]] = {}
    for row in rows:
        (asset_id, photo_id, photo_source, photo_sort, video_id, video_revision,
         video_status, video_source, video_raw, video_sort, video_zone, sha256, is_video) = tuple(row)
        video_current = (video_id is not None and video_revision == sha256
                         and video_status in ("READY", "UNSUPPORTED"))
        if video_current:
            source, sort = video_source, video_sort
            capture_trusted = (version_matches and source == "VIDEO_CONTAINER"
                               and recorded_capture_time_valid(video_raw, sort, video_zone))
            if (not capture_trusted and version_matches and video_migration_pending
                    and source == "VIDEO_CONTAINER" and legacy_capture_time_valid(video_raw, sort, video_zone)):
                # Keep the old value consistent across capture/effective views
                # until the historical transaction switches both together.
                capture_trusted = True
            processed = version_matches
        elif is_video:
            source, sort = None, None
            capture_trusted = False
            processed = False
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
            fallback[int(asset_id)] = (processed, bool(is_video))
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
                metadata_processed=fallback[asset_id][0], locations=locations[asset_id],
                offset_minutes=480 if fallback[asset_id][1] else offset_minutes,
            )
    return result



def video_asset_sql(asset_alias: str = "a") -> str:
    """Classify current videos from prepared facts or their registered MP4 path."""
    from photo_search.catalog.image_policy import image_location_sql

    image = image_location_sql("video_image")
    return (
        f"(EXISTS (SELECT 1 FROM asset_video_metadata v WHERE v.asset_id={asset_alias}.asset_id "
        f"AND v.input_revision={asset_alias}.sha256) OR ("
        f"(EXISTS (SELECT 1 FROM file_locations video_path WHERE video_path.asset_id={asset_alias}.asset_id "
        "AND LOWER(SUBSTR(video_path.relative_path,-4))='.mp4') OR EXISTS "
        "(SELECT 1 FROM effective_time_pending_locations vp JOIN file_locations video_path ON video_path.location_id=vp.location_id "
        f"WHERE vp.asset_id={asset_alias}.asset_id AND LOWER(SUBSTR(video_path.relative_path,-4))='.mp4')) AND NOT ("
        f"EXISTS (SELECT 1 FROM file_locations video_image WHERE video_image.asset_id={asset_alias}.asset_id AND {image}) "
        "OR EXISTS (SELECT 1 FROM effective_time_pending_locations vp JOIN file_locations video_image "
        f"ON video_image.location_id=vp.location_id WHERE vp.asset_id={asset_alias}.asset_id AND {image}))))"
    )

def video_display_context(connection: sqlite3.Connection, asset_ids: Sequence[int]) -> dict[int, int | None]:
    """Map video IDs to trusted capture keys, using bounded set-based reads.

    A missing key denotes a photo. A video mapped to None has no currently
    trusted container time and must wait for its effective time instead of using
    a computer-local file timestamp. Pending and offline locations follow the
    same media classification as the effective-time calculation.
    """
    ids = sorted({int(value) for value in asset_ids})
    result: dict[int, int | None] = {}
    for start in range(0, len(ids), MAX_BATCH_SIZE):
        batch = ids[start:start + MAX_BATCH_SIZE]
        marks = ",".join("?" for _ in batch)
        rows = connection.execute(
            "SELECT a.asset_id,v.asset_id,v.probe_status,v.time_source,v.capture_time_raw,"
            "v.capture_time_sort,v.timezone_offset,"
            "(SELECT value FROM metadata WHERE key=?), "
            "(SELECT value FROM metadata WHERE key=?), "
            "(v.asset_id IS NOT NULL OR ((EXISTS(SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id "
            "AND LOWER(SUBSTR(l.relative_path,-4))='.mp4') OR EXISTS "
            "(SELECT 1 FROM effective_time_pending_locations p JOIN file_locations l ON l.location_id=p.location_id "
            "WHERE p.asset_id=a.asset_id AND LOWER(SUBSTR(l.relative_path,-4))='.mp4')) AND NOT "
            f"(EXISTS(SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id AND {image_location_sql('l')}) "
            "OR EXISTS(SELECT 1 FROM effective_time_pending_locations p JOIN file_locations l "
            f"ON l.location_id=p.location_id WHERE p.asset_id=a.asset_id AND {image_location_sql('l')})))) "
            "FROM assets a LEFT JOIN asset_video_metadata v ON v.asset_id=a.asset_id AND v.input_revision=a.sha256 "
            f"WHERE a.asset_id IN ({marks})", (VIDEO_VERSION_KEY, contract.RULES_VERSION_KEY, *batch),
        )
        for asset_id, video_id, status, source, raw, sort, zone, video_version, time_version, is_video in rows:
            if not is_video:
                continue
            trusted = False
            if (video_id is not None and status in ("READY", "UNSUPPORTED") and source == "VIDEO_CONTAINER"
                    and time_version is not None and str(time_version).strip() == str(contract.RULES_VERSION)):
                trusted = recorded_capture_time_valid(raw, sort, zone)
                if not trusted and video_version is None:
                    trusted = legacy_capture_time_valid(raw, sort, zone)
            result[int(asset_id)] = int(sort) if trusted else None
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


def video_migration_batch(connection: sqlite3.Connection, *, limit: int = 300, now_ms: int) -> dict:
    """Repair one keyset page of stored video facts in the caller's transaction."""
    if not connection.in_transaction:
        raise ValueError("video migration requires a writer transaction")
    if not 1 <= limit <= MAX_BATCH_SIZE:
        raise ValueError("invalid video migration batch size")
    version = connection.execute("SELECT value FROM metadata WHERE key=?", (VIDEO_VERSION_KEY,)).fetchone()
    if version is not None:
        if version[0] == VIDEO_RULES_VERSION:
            return {"processed": 0, "complete": True, "changed": 0}
        raise ValueError("unsupported video time rules version")
    cursor_row = connection.execute("SELECT value FROM metadata WHERE key=?", (VIDEO_CURSOR_KEY,)).fetchone()
    saved = str(cursor_row[0]) if cursor_row else "metadata:0"
    # An older experimental cursor used bare asset IDs. Restart safely so that
    # neither location-only videos nor pending positions can be skipped.
    if saved.isdecimal():
        saved = "metadata:0"
    phase, separator, position = saved.partition(":")
    if not separator or phase not in ("metadata", "locations") or not position.isdecimal():
        raise ValueError("invalid video migration cursor")
    cursor = int(position)
    ids: list[int] = []
    if phase == "metadata":
        ids = [int(row[0]) for row in connection.execute(
            "SELECT asset_id FROM asset_video_metadata WHERE asset_id>? ORDER BY asset_id LIMIT ?",
            (cursor, limit),
        )]
        next_cursor = f"metadata:{ids[-1]}" if ids else "locations:0"
    else:
        # The primary-key scan visits at most 200 location rows, including photos.
        # One location can refer to both a current and an awaiting-confirmation
        # asset, so 200 rows also bounds the affected set to 400 assets.
        rows = connection.execute(
            "SELECT l.location_id,l.relative_path,l.asset_id,p.asset_id "
            "FROM file_locations l LEFT JOIN effective_time_pending_locations p ON p.location_id=l.location_id "
            "WHERE l.location_id>? ORDER BY l.location_id LIMIT ?", (cursor, min(limit, 200)),
        ).fetchall()
        if not rows:
            from photo_search.places.revision import bump_filter_revision
            from photo_search.source_statistics import invalidate_for_business_operation

            connection.execute("INSERT INTO metadata(key,value) VALUES(?,?) "
                               "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                               (VIDEO_VERSION_KEY, VIDEO_RULES_VERSION))
            bump_filter_revision(connection, cause="VIDEO_TIME_READY", now_ms=now_ms, all_assets=True)
            if not invalidate_for_business_operation(connection):
                raise RuntimeError("video time completion could not invalidate source statistics")
            return {"processed": 0, "complete": True, "changed": 0}
        from photo_search.catalog.video import is_supported_video_path
        ids = sorted({int(asset_id) for _, path, bound, pending in rows
                      if is_supported_video_path(path) for asset_id in (bound, pending) if asset_id is not None})
        next_cursor = f"locations:{int(rows[-1][0])}"
    changed_facts: list[int] = []
    if ids:
        marks = ",".join("?" for _ in ids)
        for asset_id, raw, zone, old in connection.execute(
            "SELECT v.asset_id,v.capture_time_raw,v.timezone_offset,v.capture_time_sort "
            "FROM asset_video_metadata v JOIN assets a ON a.asset_id=v.asset_id AND a.sha256=v.input_revision "
            f"WHERE v.asset_id IN ({marks}) AND v.probe_status IN ('READY','UNSUPPORTED') "
            "AND v.time_source='VIDEO_CONTAINER'", ids,
        ).fetchall():
            parsed_raw, new, parsed_zone = _time(raw)
            if parsed_raw is None or new is None or parsed_zone != zone:
                # The existing CHECK requires NULL offset for untrusted time. The
                # unchanged raw string retains the original time and offset.
                connection.execute(
                    "UPDATE asset_video_metadata SET time_source='FILE_MTIME',time_confidence='LOW',"
                    "capture_time_sort=NULL,timezone_offset=NULL WHERE asset_id=?", (asset_id,),
                )
                changed_facts.append(int(asset_id))
            elif new != old:
                connection.execute("UPDATE asset_video_metadata SET capture_time_sort=? WHERE asset_id=?", (new, asset_id))
                changed_facts.append(int(asset_id))
        changed_time = refresh_assets_in_transaction(connection, ids, now_ms=now_ms, already_notified=True)
        changed = sorted(set(changed_facts) | set(changed_time))
        if changed:
            from photo_search.places.revision import bump_filter_revision
            bump_filter_revision(connection, cause="EFFECTIVE_TIME_CHANGED", now_ms=now_ms, asset_ids=changed)
    else:
        changed = []
    connection.execute("INSERT INTO metadata(key,value) VALUES(?,?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (VIDEO_CURSOR_KEY, next_cursor))
    return {"processed": len(ids), "complete": False, "changed": len(changed)}


def run_background_batch(catalog, *, limit: int = 300) -> dict:
    """Run one short optional batch on the existing prioritized catalog worker."""
    connection = catalog.connection
    previous_timeout = int(connection.execute("PRAGMA busy_timeout").fetchone()[0])
    try:
        connection.execute("PRAGMA busy_timeout=100")
        with catalog.write() as writer:
            state = writer.execute("SELECT complete FROM effective_time_backfill WHERE singleton=1").fetchone()
            if state is None or not state[0]:
                result = backfill_batch(writer, limit=limit, now_ms=catalog.now_ms())
                # Completion itself publishes a revision; repair starts in the next transaction.
                return {**result, "complete": False}
            return video_migration_batch(writer, limit=limit, now_ms=catalog.now_ms())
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


def published_views(connection: sqlite3.Connection, asset_ids: Sequence[int], *,
                    video_context: dict[int, int | None] | None = None) -> dict[int, dict]:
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
    migrating = not video_migration_complete(connection)
    if migrating and video_context is None:
        video_context = video_display_context(connection, ids)
    for asset_id, sort_key, source, processed in rows:
        if migrating and int(asset_id) in video_context:
            sort_key = video_context[int(asset_id)]
            source = "CAPTURE" if sort_key is not None else "UNKNOWN"
            processed = sort_key is not None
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
