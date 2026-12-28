"""Bounded video preparation using existing content-addressed media storage."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from photo_search.catalog.errors import CatalogError
from photo_search.catalog.video import is_supported_video_path
from photo_search.media.cache import MediaCache
from photo_search.media.contract import THUMBNAIL, MediaSpec
from photo_search.media.pipeline import _location_query, _require_unchanged
from photo_search.media.video import (
    POSTER_PROCESSOR_ID,
    VideoProcessCancelled,
    VideoProcessError,
    extract_face_frame,
    extract_poster,
    probe_video,
    recorded_capture_time_valid,
)
from photo_search.media.video_store import publish_video_facts

POSTER_SPEC = MediaSpec(kind=THUMBNAIL, processor_id=POSTER_PROCESSOR_ID,
                        long_edge=320, jpeg_quality=85)


def read_face_frame(
    catalog: Any, asset_id: int, input_revision: str, poster_time_ms: int, *,
    cancelled: Callable[[], bool], runtime: Path | None = None,
    source_ids: Sequence[int | None] | None = None,
) -> tuple[bytes, int]:
    """Read an ephemeral HD frame through the same local-source and identity boundary."""
    from photo_search.api.errors import ApiError
    from photo_search.api.files import resolve_present_locations, resolve_registered_location
    from photo_search.catalog.errors import SOURCE_FILE_MISSING

    fact = catalog.read_one(
        "SELECT v.poster_time_ms FROM asset_video_metadata v JOIN assets a ON a.asset_id=v.asset_id "
        "AND a.sha256=v.input_revision WHERE v.asset_id=? AND v.input_revision=? "
        "AND v.processor_id=? AND v.probe_status='READY' AND v.poster_time_ms=?",
        (int(asset_id), str(input_revision), POSTER_PROCESSOR_ID, int(poster_time_ms)),
    )
    if fact is None:
        raise CatalogError(SOURCE_FILE_MISSING, "video poster identity is no longer available")
    binary = runtime or runtime_directory()
    ffmpeg, ffprobe = binary / "ffmpeg.exe", binary / "ffprobe.exe"
    if not ffmpeg.is_file() or not ffprobe.is_file():
        raise CatalogError(SOURCE_FILE_MISSING, "video decoding runtime is unavailable")
    scratch = Path(catalog.data_root) / "cache/video-tmp"
    allowed_sources = None if source_ids is None or None in source_ids else {int(value) for value in source_ids}
    for location in resolve_present_locations(catalog, int(asset_id)):
        if allowed_sources is not None and location.source_id not in allowed_sources:
            continue
        if not _is_local_path(location.absolute_path) or not is_supported_video_path(location.relative_path):
            continue
        try:
            facts = probe_video(location.absolute_path, ffprobe=ffprobe, scratch_dir=scratch, cancelled=cancelled)
            if not facts.supported_codec:
                continue
            payload = extract_face_frame(location.absolute_path, ffmpeg=ffmpeg, scratch_dir=scratch,
                                         poster_time_ms=int(poster_time_ms), stream_index=facts.stream_index,
                                         cancelled=cancelled)
            if resolve_registered_location(catalog, int(asset_id), location.location_id) != location:
                continue
            current = catalog.read_one(
                "SELECT 1 FROM asset_video_metadata v JOIN assets a ON a.asset_id=v.asset_id "
                "AND a.sha256=v.input_revision WHERE v.asset_id=? AND v.input_revision=? "
                "AND v.processor_id=? AND v.probe_status='READY' AND v.poster_time_ms=?",
                (int(asset_id), str(input_revision), POSTER_PROCESSOR_ID, int(poster_time_ms)),
            )
            if current is None:
                raise CatalogError(SOURCE_FILE_MISSING, "video poster identity changed during decode")
            return payload, location.location_id
        except VideoProcessCancelled:
            raise
        except (ApiError, VideoProcessError, OSError):
            continue
    raise CatalogError(SOURCE_FILE_MISSING, "no usable video source for face frame")


def _is_local_path(path: Path) -> bool:
    text = str(path)
    if text.startswith(("\\\\", "//")):
        return False
    if os.name == "nt":
        import ctypes

        drive = path.drive
        if not drive:
            return False
        # DRIVE_REMOTE == 4, DRIVE_UNKNOWN == 0, DRIVE_NO_ROOT_DIR == 1.
        return int(ctypes.windll.kernel32.GetDriveTypeW(drive + "\\")) in (2, 3, 5, 6)
    return True


def runtime_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "ffmpeg"  # type: ignore[attr-defined]
    return Path(__file__).resolve().parents[3] / "runtime" / "ffmpeg"


def prepare_asset(
    catalog: Any, asset_id: int, *, source_ids: Sequence[int | None] | None,
    cancelled: Callable[[], bool], runtime: Path | None = None,
) -> str:
    """Prepare one asset; the caller owns scheduling and pause/cancel checkpoints."""
    asset = catalog.read_one("SELECT sha256 FROM assets WHERE asset_id=?", (asset_id,))
    if asset is None:
        return "SKIPPED"
    digest = str(asset["sha256"])
    query, parameters = _location_query(asset_id, source_ids)
    locations = [row for row in catalog.read_all(query, parameters)
                 if row["availability"] == "PRESENT" and is_supported_video_path(row["relative_path"])]
    if not locations:
        return "SKIPPED"
    cache = MediaCache.open(catalog.data_root)
    poster = cache.artifact_path(spec=POSTER_SPEC, sha256=digest)
    poster_cached = cache.is_published(poster)
    previous = catalog.read_one(
        "SELECT input_revision,processor_id,probe_status,poster_time_ms,capture_time_raw,"
        "capture_time_sort,timezone_offset,time_source, "
        "(SELECT value FROM metadata WHERE key=?) AS video_rules_version FROM asset_video_metadata "
        "WHERE asset_id=?", ("video_beijing_time_rules_version", asset_id),
    )
    time_valid = previous is None or previous["time_source"] != "VIDEO_CONTAINER"
    if previous is not None and not time_valid:
        args = (previous["capture_time_raw"], previous["capture_time_sort"], previous["timezone_offset"])
        time_valid = recorded_capture_time_valid(*args)
        # Until the historical pass completes, it owns every old invalid time:
        # reusing a current poster must not re-probe media merely for that time.
        if not time_valid and previous["video_rules_version"] is None:
            time_valid = True
    if (previous is not None and previous["input_revision"] == digest
            and previous["processor_id"] == POSTER_PROCESSOR_ID
            and time_valid
            and (previous["probe_status"] == "UNSUPPORTED"
                 or (previous["probe_status"] == "READY" and previous["poster_time_ms"] is not None
                     and poster_cached))):
        return "REUSED"
    # A recovered poster must represent the same frame as any confirmed vector.
    # Changing positions requires a new vector identity, which this phase does not have.
    preferred_time = (int(previous["poster_time_ms"]) if previous is not None
                      and previous["input_revision"] == digest
                      and previous["processor_id"] == POSTER_PROCESSOR_ID
                      and previous["probe_status"] == "READY"
                      and previous["poster_time_ms"] is not None else None)
    recovery_failed = False
    runtime = runtime or runtime_directory()
    ffmpeg, ffprobe = runtime / "ffmpeg.exe", runtime / "ffprobe.exe"
    if not ffmpeg.is_file() or not ffprobe.is_file():
        return "RUNTIME_MISSING"
    from photo_search.api.errors import ApiError
    from photo_search.api.files import resolve_registered_location

    for row in locations:
        try:
            if cancelled():
                raise VideoProcessCancelled("video process cancelled")
            path = resolve_registered_location(catalog, asset_id, int(row["location_id"])).absolute_path
            if not _is_local_path(path):
                continue  # FFmpeg is restricted to local inputs in this phase.
            _require_unchanged(path, row)
            facts = probe_video(path, ffprobe=ffprobe, scratch_dir=catalog.data_root / "cache/video-tmp",
                                cancelled=cancelled)
            poster_time = None
            payload = None
            if facts.supported_codec:
                if preferred_time is not None and poster_cached:
                    # A metadata-only correction keeps the published image and its vector.
                    poster_time = preferred_time
                else:
                    try:
                        payload, poster_time = extract_poster(
                            path, ffmpeg=ffmpeg, scratch_dir=catalog.data_root / "cache/video-tmp",
                            cancelled=cancelled, stream_index=facts.stream_index, preferred_time_ms=preferred_time,
                            duration_ms=facts.duration_ms,
                        )
                    except VideoProcessCancelled:
                        raise
                    except VideoProcessError:
                        if preferred_time is not None:
                            recovery_failed = True
                            # Publish refreshed facts without changing the established frame.
                            # A later source copy may still restore the missing poster.
                            poster_time = preferred_time
                        # Metadata and original playback remain useful without a poster.
            resolved_after = resolve_registered_location(catalog, asset_id, int(row["location_id"]))
            if resolved_after.absolute_path != path:
                continue
            if cancelled():
                raise VideoProcessCancelled("video process cancelled")
            eligibility_changed = poster_time is not None and (
                payload is not None or previous is None or previous["input_revision"] != digest
                or previous["processor_id"] != POSTER_PROCESSOR_ID
                or previous["probe_status"] != "READY" or previous["poster_time_ms"] is None
            )
            if eligibility_changed:
                # Persist the rewind before publishing a file: a crash after cache
                # publication must not leave an old completed selector cursor behind.
                from photo_search.refresh.classification_checkpoint import invalidate_asset

                with catalog.write() as connection:
                    invalidate_asset(connection, asset_id, now_ms=catalog.now_ms())
            if payload is not None:
                cache.publish(poster, payload)
            with catalog.write() as connection:
                if cancelled():
                    raise VideoProcessCancelled("video process cancelled")
                accepted = publish_video_facts(
                    connection, asset_id=asset_id, location_id=int(row["location_id"]),
                    input_revision=digest, observed_size=int(row["size"]),
                    observed_mtime_ns=int(row["mtime_ns"]), facts=facts,
                    poster_time_ms=poster_time, now_ms=catalog.now_ms(),
                )
                if accepted and eligibility_changed:
                    invalidate_asset(connection, asset_id, now_ms=catalog.now_ms())
            if accepted:
                if not facts.supported_codec:
                    return "UNSUPPORTED"
                if preferred_time is not None and payload is None and not poster_cached:
                    continue
                return "READY" if poster_time is not None else "NO_POSTER"
        except VideoProcessCancelled:
            raise
        except (ApiError, CatalogError, VideoProcessError, OSError):
            continue
    return "NO_POSTER" if recovery_failed else "FAILED"
