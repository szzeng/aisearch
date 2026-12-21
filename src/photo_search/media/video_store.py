"""Transactional publication of already-validated video facts."""

from __future__ import annotations

import hashlib
import json
import sqlite3

from photo_search.media.cache import require_sha256
from photo_search.media.video import POSTER_PROCESSOR_ID, VideoFacts
from photo_search.places import revision


def publish_video_facts(
    connection: sqlite3.Connection, *, asset_id: int, location_id: int,
    input_revision: str, observed_size: int, observed_mtime_ns: int,
    facts: VideoFacts, poster_time_ms: int | None, now_ms: int,
) -> bool:
    """Publish inside the caller's writer transaction after its process/lease checks.

    Return false if the catalog no longer owns the observed input. This check does
    not replace the caller's before/after file stat, cancellation or lease checks.
    """
    if not connection.in_transaction:
        raise ValueError("video facts require an existing writer transaction")
    require_sha256(input_revision)
    current = connection.execute(
        "SELECT a.sha256,l.asset_id,l.availability,l.size,l.mtime_ns "
        "FROM assets a JOIN file_locations l ON l.asset_id=a.asset_id "
        "WHERE a.asset_id=? AND l.location_id=?", (asset_id, location_id),
    ).fetchone()
    if current is None or tuple(current) != (
        input_revision, asset_id, "PRESENT", observed_size, observed_mtime_ns,
    ):
        return False
    gps_json = None if facts.gps_raw is None else json.dumps(
        {"iso6709": facts.gps_raw}, ensure_ascii=False, separators=(",", ":"),
    )
    geo_status = "ABSENT" if gps_json is None else (
        "VALID" if facts.latitude is not None and facts.longitude is not None else "INVALID"
    )
    datum = "ASSUMED_WGS84" if geo_status == "VALID" else "ABSENT"
    raw_fields = json.dumps(
        {"gps": facts.gps_raw, "capture_time": facts.capture_time_raw, "camera": facts.camera},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    checksum = hashlib.sha256(raw_fields).hexdigest()
    previous = connection.execute(
        "SELECT * FROM asset_video_metadata WHERE asset_id=?", (asset_id,),
    ).fetchone()
    # Connection rows in the catalog use sqlite3.Row; avoid requiring it in callers.
    if previous is not None:
        names = [column[1] for column in connection.execute("PRAGMA table_info(asset_video_metadata)")]
        previous = dict(zip(names, previous, strict=True))
    old_geo = None if previous is None else (
        previous["input_revision"], previous["geo_status"], previous["raw_gps_json"],
        previous["latitude"], previous["longitude"], previous["datum_status"],
    )
    new_geo = (input_revision, geo_status, gps_json, facts.latitude, facts.longitude, datum)
    fact_revision = 1 if previous is None else int(previous["fact_revision"]) + int(old_geo != new_geo)
    has_time = facts.capture_time_sort is not None and facts.timezone_offset is not None
    values = {
        "input_revision": input_revision, "location_id": location_id,
        "probe_status": "READY" if facts.supported_codec else "UNSUPPORTED",
        "video_codec": facts.codec, "duration_ms": facts.duration_ms,
        "width": facts.width, "height": facts.height, "fps_num": facts.fps_num,
        "fps_den": facts.fps_den, "rotation": facts.rotation,
        "capture_time_raw": facts.capture_time_raw, "capture_time_sort": facts.capture_time_sort,
        "time_source": "VIDEO_CONTAINER" if has_time else "FILE_MTIME",
        "time_confidence": "HIGH" if has_time else "LOW", "timezone_offset": facts.timezone_offset,
        "camera": facts.camera[:128] if facts.camera else None,
        "geo_status": geo_status, "latitude": facts.latitude, "longitude": facts.longitude,
        "datum_status": datum, "raw_gps_json": gps_json,
        "raw_fields_checksum_sha256": checksum,
        "geo_fact_id": f"video-geofact-{input_revision[:24]}-{fact_revision}", "fact_revision": fact_revision,
        "poster_time_ms": poster_time_ms, "processor_id": POSTER_PROCESSOR_ID,
    }
    if previous is not None and all(previous[name] == value for name, value in values.items()):
        return True
    from photo_search.places import suggestions

    previous_suggestions = suggestions.visible_signature(connection, asset_id)
    old_time = None if previous is None else tuple(previous[name] for name in (
        "input_revision", "capture_time_sort", "time_source", "time_confidence", "timezone_offset",
        "processor_id", "poster_time_ms", "probe_status",
    ))
    new_time = tuple(values[name] for name in (
        "input_revision", "capture_time_sort", "time_source", "time_confidence", "timezone_offset",
        "processor_id", "poster_time_ms", "probe_status",
    ))
    filter_fields = ("input_revision", "video_codec", "duration_ms", "width", "height")
    old_filter = None if previous is None else tuple(previous[name] for name in filter_fields)
    new_filter = tuple(values[name] for name in filter_fields)
    columns = ["asset_id", *values, "updated_at"]
    parameters = [asset_id, *values.values(), now_ms]
    assignments = ",".join(f"{name}=excluded.{name}" for name in columns if name != "asset_id")
    connection.execute(
        f"INSERT INTO asset_video_metadata ({','.join(columns)}) VALUES "
        f"({','.join('?' for _ in columns)}) ON CONFLICT(asset_id) DO UPDATE SET {assignments}",
        parameters,
    )
    suggestions.reconcile_suggestion_visibility(
        connection, before={asset_id: previous_suggestions}, asset_ids=[asset_id], now_ms=now_ms,
    )
    if old_time != new_time:
        from photo_search.taken_time.effective_catalog import refresh_assets_in_transaction

        refresh_assets_in_transaction(connection, [asset_id], now_ms=now_ms, already_notified=True)
    if old_time != new_time or old_filter != new_filter:
        cause = "CAPTURE_TIME_CHANGED" if old_time != new_time else "VIDEO_METADATA_CHANGED"
        revision.bump_filter_revision(connection, cause=cause,
                                      now_ms=now_ms, asset_ids=[asset_id])
    return True
