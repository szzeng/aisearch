"""Resumable, location-scoped discovery of Google JPEG motion candidates."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from photo_search.api.errors import ApiError
from photo_search.api.files import resolve_registered_location
from photo_search.catalog.errors import CatalogError
from photo_search.media.live_photo import (
    heic_motion_candidate,
    jpeg_motion_candidate,
    probe_motion_segment,
)
from photo_search.media.video import VideoProcessCancelled, VideoProcessError
from photo_search.media.video_processing import runtime_directory

PARSER_VERSION = 2
PAGE_SIZE = 250
DAILY_LIMIT = 5000


def discover_google_jpegs(
    catalog: Any, *, scopes: Sequence[int | None], build: bool,
    cancel_check: Callable[[], bool] | None, pause_control: Any | None,
    target_ids: Sequence[int] | None = None,
    progress_callback: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """Scan only stale/unprocessed location rows, publishing each fact with CAS.

    This stage does not yet handle Apple or HEIF. Unavailable probes do not become
    negative cached results; failed work remains discoverable on a later refresh.
    """
    processed = ready = failed = checked = 0
    for scope in scopes:
        key = f"live_google_cursor:{scope if scope is not None else 'all'}"
        saved = catalog.read_one("SELECT value FROM metadata WHERE key=?", (key,))
        try:
            cursor = 0 if build or saved is None else max(0, int(saved["value"]))
        except (TypeError, ValueError):
            cursor = 0
        wrapped = False
        scope_processed = 0
        while build or scope_processed < DAILY_LIMIT:
            limit = PAGE_SIZE if build else min(PAGE_SIZE, DAILY_LIMIT - scope_processed)
            source_filter = " AND l.source_id=?" if scope is not None else ""
            location_table = ("file_locations l INDEXED BY idx_file_locations_asset" if target_ids is not None
                              else "file_locations l INDEXED BY idx_live_location_source_page" if scope is not None
                              else "file_locations l")
            target_filter = " AND l.asset_id IN (" + ",".join("?" for _ in target_ids) + ")" if target_ids else ""
            parameters = (cursor,) + (() if scope is None else (int(scope),)) + tuple(target_ids or ()) + (limit,)
            rows = catalog.read_all(
                "SELECT l.location_id,l.asset_id,l.source_id,l.relative_path,l.size,l.mtime_ns,a.sha256,"
                "p.still_asset_id AS saved_asset_id,p.still_revision,p.still_size,p.still_mtime_ns,p.parser_version,p.google_checked "
                f"FROM {location_table} JOIN assets a ON a.asset_id=l.asset_id "
                "JOIN source_roots s ON s.source_id=l.source_id "
                "LEFT JOIN asset_live_photo_pairs p ON p.still_location_id=l.location_id "
                "WHERE l.location_id>? AND l.availability='PRESENT' AND s.status='ONLINE' "
                "AND (lower(l.relative_path) LIKE '%.jpg' OR lower(l.relative_path) LIKE '%.jpeg' "
                "OR lower(l.relative_path) LIKE '%.heic') "
                f"{source_filter}{target_filter} ORDER BY l.location_id LIMIT ?", parameters,
            )
            if not rows:
                if not build and cursor and not wrapped:
                    cursor, wrapped = 0, True
                    continue
                break
            for row in rows:
                if cancel_check and cancel_check():
                    return {"state": "FAILED", "reason": "CANCELLED", "processed": processed, "ready": ready, "failed": failed}
                if pause_control is not None:
                    pause_control.checkpoint()
                cursor = int(row["location_id"])
                scope_processed += 1
                checked += 1
                if (row["saved_asset_id"] == row["asset_id"] and row["still_revision"] == row["sha256"]
                        and row["still_size"] == row["size"] and row["still_mtime_ns"] == row["mtime_ns"]
                        and row["parser_version"] == PARSER_VERSION and row["google_checked"] == 1):
                    continue
                processed += 1
                try:
                    location = resolve_registered_location(catalog, int(row["asset_id"]), cursor)
                    if str(row["relative_path"]).lower().endswith(".heic"):
                        from photo_search.media.heif import heif_available
                        if not heif_available():
                            continue
                        candidate = heic_motion_candidate(location.absolute_path)
                    else:
                        candidate = jpeg_motion_candidate(location.absolute_path)
                    if candidate is not None:
                        ffprobe = runtime_directory() / "ffprobe.exe"
                        if not ffprobe.is_file():
                            failed += 1
                            continue
                        def interrupted() -> bool:
                            return bool((cancel_check and cancel_check()) or (pause_control and pause_control.requested()))
                        from photo_search.media.video_processing import _is_local_path
                        if not _is_local_path(location.absolute_path):
                            continue
                        try:
                            playable = probe_motion_segment(location.absolute_path, candidate, ffprobe=ffprobe,
                                                            scratch_dir=catalog.data_root / 'cache/video-tmp',
                                                            cancelled=interrupted)
                        except VideoProcessCancelled:
                            raise
                        except VideoProcessError:
                            # A corrupt or temporarily unreadable candidate is retried later;
                            # it must not prevent ordinary still-photo use.
                            continue
                        if not playable:
                            candidate = None
                    # Recheck identity and source immediately before the transaction.
                    resolve_registered_location(catalog, int(row["asset_id"]), cursor)
                    values = (cursor, int(row["asset_id"]), str(row["sha256"]), int(row["size"]),
                              int(row["mtime_ns"]), PARSER_VERSION,
                              "READY" if candidate else "ABSENT",
                              ("GOOGLE_1" if candidate.format == "google-1.0" else "GOOGLE_V1") if candidate else None,
                              int(row["source_id"]) if candidate else None,
                              str(row["relative_path"]) if candidate else None,
                              int(row["size"]) if candidate else None,
                              int(row["mtime_ns"]) if candidate else None,
                              candidate.offset if candidate else None, candidate.length if candidate else None,
                              candidate.mime if candidate else None,
                              candidate.presentation_timestamp_us if candidate else None)
                    with catalog.write() as connection:
                        current = connection.execute(
                            "SELECT 1 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id "
                            "JOIN source_roots s ON s.source_id=l.source_id WHERE l.location_id=? "
                            "AND l.asset_id=? AND l.size=? AND l.mtime_ns=? AND a.sha256=? "
                            "AND l.availability='PRESENT' AND s.status='ONLINE'",
                            (cursor, row["asset_id"], row["size"], row["mtime_ns"], row["sha256"]),
                        ).fetchone()
                        if current is None:
                            failed += 1
                            continue
                        connection.execute(
                            "INSERT INTO asset_live_photo_pairs(still_location_id,still_asset_id,still_revision,"
                            "still_size,still_mtime_ns,parser_version,google_checked,status,pair_format,motion_source_id,"
                            "motion_relative_path,motion_size,motion_mtime_ns,motion_offset,motion_length,"
                            "motion_mime,presentation_timestamp_us) VALUES(?,?,?,?,?,?,1,?,?,?,?,?,?,?,?,?,?) "
                            "ON CONFLICT(still_location_id) DO UPDATE SET still_asset_id=excluded.still_asset_id,"
                            "still_revision=excluded.still_revision,still_size=excluded.still_size,"
                            "still_mtime_ns=excluded.still_mtime_ns,parser_version=excluded.parser_version,google_checked=1,"
                            "status=excluded.status,pair_format=excluded.pair_format,"
                            "motion_source_id=excluded.motion_source_id,motion_relative_path=excluded.motion_relative_path,"
                            "motion_size=excluded.motion_size,motion_mtime_ns=excluded.motion_mtime_ns,"
                            "motion_offset=excluded.motion_offset,motion_length=excluded.motion_length,"
                            "motion_mime=excluded.motion_mime,motion_revision=NULL,candidate_signature=NULL,candidate_revision=NULL,content_identifier=NULL,"
                            "presentation_timestamp_us=excluded.presentation_timestamp_us", values,
                        )
                    ready += int(candidate is not None)
                except VideoProcessCancelled:
                    if cancel_check and cancel_check():
                        return {"state": "FAILED", "reason": "CANCELLED", "processed": processed, "ready": ready, "failed": failed}
                    # A pause interrupted the probe; leave the row uncommitted and retry next refresh.
                    failed += 1
                    if pause_control is not None:
                        pause_control.checkpoint()
                except (ApiError, CatalogError, OSError, VideoProcessError):
                    failed += 1
            if progress_callback is not None:
                progress_callback(checked)
            if not build:
                with catalog.write() as conn:
                    conn.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(cursor)))
            if len(rows) < limit:
                break
    return {"state": "FAILED" if failed else "OK", "processed": processed, "ready": ready, "failed": failed}


def discover_apple_pairs(
    catalog: Any, *, scopes: Sequence[int | None], build: bool,
    cancel_check: Callable[[], bool] | None, pause_control: Any | None,
    target_ids: Sequence[int] | None = None,
    progress_callback: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """Audit same-directory, same-name MOV candidates in bounded location pages."""
    import hashlib
    import os
    from pathlib import PurePosixPath

    from photo_search.api.files import resolve_source_relative_location
    from photo_search.ingestion.scanner import sha256_file
    from photo_search.media.live_photo import apple_still_identifier, probe_apple_motion_identifier
    from photo_search.media.video_processing import _is_local_path

    processed = ready = failed = checked = 0
    for scope in scopes:
        key = f"live_apple_cursor:{scope if scope is not None else 'all'}"
        saved = catalog.read_one('SELECT value FROM metadata WHERE key=?', (key,))
        try:
            cursor = 0 if build or saved is None else max(0, int(saved['value']))
        except (TypeError, ValueError):
            cursor = 0
        wrapped = False
        scope_processed = 0
        while build or scope_processed < DAILY_LIMIT:
            limit = PAGE_SIZE if build else min(PAGE_SIZE, DAILY_LIMIT - scope_processed)
            source_filter = ' AND l.source_id=?' if scope is not None else ''
            location_table = ('file_locations l INDEXED BY idx_file_locations_asset' if target_ids is not None
                              else 'file_locations l INDEXED BY idx_live_location_source_page' if scope is not None
                              else 'file_locations l')
            target_filter = ' AND l.asset_id IN (' + ','.join('?' for _ in target_ids) + ')' if target_ids else ''
            params = (cursor,) + (() if scope is None else (int(scope),)) + tuple(target_ids or ()) + (limit,)
            rows = catalog.read_all(
                "SELECT l.*,a.sha256,p.status AS pair_status,p.pair_format,p.still_revision,"
                "p.still_size,p.still_mtime_ns,p.parser_version,p.candidate_signature,p.candidate_revision "
                f"FROM {location_table} JOIN assets a ON a.asset_id=l.asset_id "
                "JOIN source_roots s ON s.source_id=l.source_id "
                "LEFT JOIN asset_live_photo_pairs p ON p.still_location_id=l.location_id "
                "WHERE l.location_id>? AND l.availability='PRESENT' AND s.status='ONLINE' "
                "AND (lower(l.relative_path) LIKE '%.jpg' OR lower(l.relative_path) LIKE '%.jpeg' "
                "OR lower(l.relative_path) LIKE '%.heic') "
                f"{source_filter}{target_filter} ORDER BY l.location_id LIMIT ?", params,
            )
            if not rows:
                if not build and cursor and not wrapped:
                    cursor, wrapped = 0, True
                    continue
                break
            for row in rows:
                if cancel_check and cancel_check():
                    return {'state': 'FAILED', 'reason': 'CANCELLED', 'processed': processed, 'ready': ready, 'failed': failed}
                if pause_control is not None:
                    pause_control.checkpoint()
                cursor = int(row['location_id'])
                processed += 1
                scope_processed += 1
                checked += 1
                if row['pair_format'] in ('GOOGLE_1', 'GOOGLE_V1'):
                    continue
                if str(row['relative_path']).lower().endswith('.heic'):
                    from photo_search.media.heif import heif_available
                    if not heif_available():
                        continue
                try:
                    still = resolve_registered_location(catalog, int(row['asset_id']), cursor)
                    relative = PurePosixPath(str(row['relative_path']).replace('\\', '/'))
                    names = [str(relative.with_suffix('.MOV')), str(relative.with_suffix('.mov'))]
                    candidates = []
                    seen = set()
                    for name in names:
                        name_key = os.path.normcase(name)
                        if name_key in seen:
                            continue
                        seen.add(name_key)
                        try:
                            candidate = resolve_source_relative_location(catalog, int(row['source_id']), name, location_id=cursor)
                            candidates.append(candidate)
                        except ApiError as error:
                            if error.code != 'SOURCE_FILE_MISSING':
                                raise
                    signature = hashlib.sha256(repr([(c.relative_path, c.size, c.mtime_ns) for c in candidates]).encode()).hexdigest()
                    def interrupted() -> bool:
                        return bool((cancel_check and cancel_check()) or (pause_control and pause_control.requested()))
                    def hash_checkpoint() -> None:
                        if interrupted():
                            raise VideoProcessCancelled('Apple identity check interrupted')
                    cached = (row['parser_version'] == PARSER_VERSION and row['still_revision'] == row['sha256']
                              and row['still_size'] == row['size'] and row['still_mtime_ns'] == row['mtime_ns']
                              and row['candidate_signature'] == signature)
                    digest = None
                    if cached and row['candidate_revision'] is not None and len(candidates) == 1:
                        digest = sha256_file(candidates[0].absolute_path, on_chunk=hash_checkpoint)
                        resolve_source_relative_location(catalog, int(row['source_id']), candidates[0].relative_path,
                                                         location_id=cursor, size=candidates[0].size, mtime_ns=candidates[0].mtime_ns)
                    if cached and digest == row['candidate_revision']:
                        continue
                    match = None
                    identifier = None
                    if len(candidates) == 1 and _is_local_path(candidates[0].absolute_path):
                        identifier = apple_still_identifier(still.absolute_path)
                        if identifier:
                            ffprobe = runtime_directory() / 'ffprobe.exe'
                            if not ffprobe.is_file():
                                failed += 1
                                continue
                            if digest is None:
                                digest = sha256_file(candidates[0].absolute_path, on_chunk=hash_checkpoint)
                            motion_id = probe_apple_motion_identifier(
                                candidates[0].absolute_path, ffprobe=ffprobe, scratch_dir=catalog.data_root / 'cache/video-tmp', cancelled=interrupted,
                            )
                            resolve_source_relative_location(catalog, int(row['source_id']), candidates[0].relative_path,
                                                             location_id=cursor, size=candidates[0].size, mtime_ns=candidates[0].mtime_ns)
                            if motion_id == identifier:
                                match = candidates[0]
                    resolve_registered_location(catalog, int(row['asset_id']), cursor)
                    values = (cursor, row['asset_id'], row['sha256'], row['size'], row['mtime_ns'], PARSER_VERSION,
                              signature, digest, 'READY' if match else 'ABSENT', 'APPLE' if match else None,
                              row['source_id'] if match else None, match.relative_path if match else None,
                              digest if match else None, match.size if match else None, match.mtime_ns if match else None,
                              0 if match else None, match.size if match else None,
                              'video/quicktime' if match else None, identifier if match else None)
                    with catalog.write() as conn:
                        current = conn.execute(
                            "SELECT 1 FROM file_locations l JOIN assets a ON a.asset_id=l.asset_id "
                            "JOIN source_roots s ON s.source_id=l.source_id WHERE l.location_id=? AND l.asset_id=? "
                            "AND l.size=? AND l.mtime_ns=? AND a.sha256=? AND l.availability='PRESENT' AND s.status='ONLINE'",
                            (cursor, row['asset_id'], row['size'], row['mtime_ns'], row['sha256']),
                        ).fetchone()
                        if current is None:
                            failed += 1
                            continue
                        conn.execute(
                            'INSERT INTO asset_live_photo_pairs(still_location_id,still_asset_id,still_revision,still_size,still_mtime_ns,'
                            'parser_version,candidate_signature,candidate_revision,status,pair_format,motion_source_id,motion_relative_path,motion_revision,'
                            'motion_size,motion_mtime_ns,motion_offset,motion_length,motion_mime,content_identifier) '
                            'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(still_location_id) DO UPDATE SET '
                            'google_checked=CASE WHEN asset_live_photo_pairs.still_asset_id=excluded.still_asset_id '
                            'AND asset_live_photo_pairs.still_revision=excluded.still_revision AND asset_live_photo_pairs.still_size=excluded.still_size '
                            'AND asset_live_photo_pairs.still_mtime_ns=excluded.still_mtime_ns AND asset_live_photo_pairs.parser_version=excluded.parser_version '
                            'THEN asset_live_photo_pairs.google_checked ELSE 0 END,'
                            'still_asset_id=excluded.still_asset_id,still_revision=excluded.still_revision,still_size=excluded.still_size,'
                            'still_mtime_ns=excluded.still_mtime_ns,parser_version=excluded.parser_version,candidate_signature=excluded.candidate_signature,candidate_revision=excluded.candidate_revision,'
                            'status=excluded.status,pair_format=excluded.pair_format,motion_source_id=excluded.motion_source_id,'
                            'motion_relative_path=excluded.motion_relative_path,motion_revision=excluded.motion_revision,motion_size=excluded.motion_size,'
                            'motion_mtime_ns=excluded.motion_mtime_ns,motion_offset=excluded.motion_offset,motion_length=excluded.motion_length,'
                            'motion_mime=excluded.motion_mime,content_identifier=excluded.content_identifier,presentation_timestamp_us=NULL', values,
                        )
                    ready += int(match is not None)
                except VideoProcessCancelled:
                    if cancel_check and cancel_check():
                        return {'state': 'FAILED', 'reason': 'CANCELLED', 'processed': processed, 'ready': ready, 'failed': failed}
                    failed += 1
                    if pause_control is not None:
                        pause_control.checkpoint()
                except (ApiError, CatalogError, OSError, VideoProcessError):
                    failed += 1
            if progress_callback is not None:
                progress_callback(checked)
            if not build:
                with catalog.write() as conn:
                    conn.execute("INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(cursor)))
            if len(rows) < limit:
                break
    return {'state': 'FAILED' if failed else 'OK', 'processed': processed, 'ready': ready, 'failed': failed}
