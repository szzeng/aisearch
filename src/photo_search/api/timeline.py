"""Read-only, scope-bound photo timeline queries.

The module composes the catalog's existing photo, person and collection predicates. A
timeline request is a short SQLite read snapshot: page rows, date summaries, and the one
shared catalog revision are never assembled from different catalog states.
"""

from __future__ import annotations

import base64
import binascii
import calendar
import hashlib
import json
import ntpath
import re
import sqlite3
import time
from datetime import date, datetime, timedelta
from typing import Any

from photo_search.api.catalog_reads import CalendarRows, map_count_cache
from photo_search.api.errors import INVALID_CURSOR, VALIDATION_ERROR, ApiError
from photo_search.api.folders import location_predicate, normalize_directory, scan_fence
from photo_search.api.queries import location_summaries_by_asset
from photo_search.catalog.errors import CATALOG_FILTER_REVISION_STALE
from photo_search.catalog.image_policy import image_location_sql, photo_asset_sql
from photo_search.catalog.video import (
    media_asset_sql,
    media_filter_sql,
)
from photo_search.persons.collection_sql import collection_condition
from photo_search.persons.identity import resolve_canonical_person_id
from photo_search.places import revision
from photo_search.places import timeline as place_timeline
from photo_search.search.retrieval import SearchScope, person_condition
from photo_search.taken_time import contract as time_contract
from photo_search.taken_time import effective_catalog
from photo_search.taken_time import read as time_read

CURSOR_PREFIX = "tl1"
DEFAULT_LIMIT = 50
MAX_LIMIT = 60
CAPTURE_SOURCES = ("EXIF_ORIGINAL", "EXIF_DIGITIZED", "VIDEO_CONTAINER")
UNKNOWN_SOURCES = ("EXIF_ROOT", "FILE_MTIME")
# For tiny collections, walking their ordered members avoids probing the entire
# catalog capture index. Above this measured crossover, start from capture time.
PHOTO_COLLECTION_MEMBER_DRIVEN_MAX = 1_000
BUCKETS = ("all", "capture", "estimated", "unknown", "pending")
BASES = ("capture", "effective", "library")
GROUPS = ("day", "month", "year")
SCOPES = ("all", "source", "person", "collection", "photo_collection", "place", "tag")


def _fail(message: str, *, field: str | None = None) -> ApiError:
    details = {} if field is None else {"field": field}
    return ApiError(VALIDATION_ERROR, message, status=422, details=details)


def _limit(value: int | None) -> int:
    if value is None:
        return DEFAULT_LIMIT
    if int(value) < 1:
        raise _fail("limit must be at least 1", field="limit")
    return min(int(value), MAX_LIMIT)


def _scope(catalog: Any, kind: str, source_id: int | None,
           person_id: int | None, collection_id: int | None,
           photo_collection_id: int | None = None, photo_collection_instance: str | None = None,
           photo_collection_revision: int | None = None,
           place_kind: str | None = None, place_key: str | None = None,
           data_root: Any = None, member_joined: bool = False, media_type: str = "all",
           video_codec: str = "all", duration_min_ms: int | None = None,
           duration_max_ms: int | None = None, resolution: str = "all",
           directory_path: str | None = None, include_descendants: bool = False,
           tag_key: str | None = None, album_tag_key: str | None = None, tag_cache: Any = None, tag_before: int | None = None) -> tuple[str, list[Any], dict[str, Any]]:
    if kind not in SCOPES:
        if kind == "place":
            raise ApiError("TIMELINE_SCOPE_DEFERRED", "地点时间轴由 P4-UI-PLACES-E 提供", status=501)
        raise _fail("unsupported timeline scope", field="kind")
    expected = {"source": source_id, "person": person_id, "collection": collection_id,
                "photo_collection": photo_collection_id}
    for required_kind, value in expected.items():
        if kind == required_kind and (value is None or int(value) < 1):
            raise _fail(f"{required_kind}_id is required and must be positive", field=f"{required_kind}_id")
    if kind != "source" and source_id is not None:
        raise _fail("source_id is only valid for source scope", field="source_id")
    if directory_path is not None and kind != "source":
        raise _fail("directory_path requires source scope", field="directory_path")
    if include_descendants and directory_path is None:
        raise _fail("include_descendants requires directory_path", field="include_descendants")
    if kind != "person" and person_id is not None:
        raise _fail("person_id is only valid for person scope", field="person_id")
    if kind != "collection" and collection_id is not None:
        raise _fail("collection_id is only valid for collection scope", field="collection_id")
    if kind != "photo_collection" and any(value is not None for value in
            (photo_collection_id, photo_collection_instance, photo_collection_revision)):
        raise _fail("photo collection identity is only valid for photo_collection scope", field="photo_collection_id")
    if kind == "photo_collection" and (not photo_collection_instance or photo_collection_revision is None):
        raise _fail("photo collection scope requires instance and revision", field="photo_collection_instance")
    if kind == "place" and (not place_kind or not place_key):
        raise _fail("place_kind and place_key are required for place scope", field="place_key")
    if kind != "place" and (place_kind is not None or place_key is not None):
        raise _fail("place_kind and place_key are only valid for place scope", field="place_key")

    if album_tag_key is not None:
        if kind not in ("person", "place") or media_type != "all":
            raise _fail("album_tag_key requires a person or place album", field="album_tag_key")
        from photo_search.tags import preview_enabled

        if not preview_enabled():
            raise ApiError("TAG_PREVIEW_DISABLED", "主题功能未启用", status=404)
    if kind == "tag" and not tag_key:
        raise _fail("tag_key is required", field="tag_key")
    if kind != "tag" and tag_key is not None:
        raise _fail("tag_key is only valid for tag scope", field="tag_key")

    photo_sql, photo_params = media_asset_sql(
        source_id=int(source_id) if kind == "source" else None
    )
    try:
        media_sql, media_params = media_filter_sql(media_type=media_type, codec=video_codec,
            duration_min_ms=duration_min_ms, duration_max_ms=duration_max_ms, resolution=resolution)
    except ValueError as error:
        raise _fail(str(error), field="media_type") from error
    # A directory's own PRESENT location predicate below already enforces the
    # supported-media rule. Rechecking another arbitrary location per candidate
    # adds work and cannot strengthen membership in this directory.
    clauses = ["a.state = 'ACTIVE'", media_sql]
    params: list[Any] = [*media_params]
    if directory_path is None:
        clauses.append(photo_sql)
        params.extend(photo_params)
    binding: dict[str, Any] = {"kind": kind, "media_type": media_type, "source_id": None, "person_id": None,
                               "collection_id": None, "collection_instance": None,
                               "collection_revision": None,
                               "photo_collection_id": None, "photo_collection_instance": None,
                               "photo_collection_revision": None}
    if video_codec != "all" or duration_min_ms is not None or duration_max_ms is not None or resolution != "all":
        binding.update(video_codec=video_codec, duration_min_ms=duration_min_ms,
                       duration_max_ms=duration_max_ms, resolution=resolution)
    if kind == "source":
        row = catalog.connection.execute(
            "SELECT source_id FROM source_roots WHERE source_id = ?", (int(source_id),)
        ).fetchone()
        if row is None:
            raise ApiError("SOURCE_NOT_FOUND", "图库不存在", status=404)
        binding["source_id"] = int(source_id)
        if directory_path is not None:
            folder_scan = scan_fence(catalog.connection, int(source_id))
            directory_path = normalize_directory(directory_path)
            folder_sql, folder_params = location_predicate("folder_location", int(source_id), directory_path, include_descendants)
            clauses.append("EXISTS (SELECT 1 FROM file_locations AS folder_location WHERE folder_location.asset_id=a.asset_id AND " + folder_sql + ")")
            params.extend(folder_params)
            binding.update(directory_path=directory_path, include_descendants=include_descendants, folder_scan=folder_scan)
    elif kind == "person":
        canonical = resolve_canonical_person_id(catalog.connection, int(person_id))
        sql, values = person_condition(SearchScope.build(person_ids=(canonical,)))
        clauses.append(sql)
        params.extend(values)
        binding["person_id"] = int(canonical)
    elif kind == "collection":
        row = catalog.connection.execute(
            "SELECT instance_token, revision FROM person_collections WHERE collection_id = ?",
            (int(collection_id),),
        ).fetchone()
        if row is None:
            raise ApiError("PERSON_COLLECTION_NOT_FOUND", "人物合集不存在", status=404)
        sql, values = collection_condition(int(collection_id))
        clauses.append(sql)
        params.extend(values)
        binding.update({"collection_id": int(collection_id),
                        "collection_instance": str(row["instance_token"]),
                        "collection_revision": int(row["revision"])})
    elif kind == "photo_collection":
        row = catalog.connection.execute(
            "SELECT instance_token,revision,member_count FROM photo_collections WHERE collection_id=?",
            (int(photo_collection_id),),
        ).fetchone()
        if row is None:
            raise ApiError("PHOTO_COLLECTION_NOT_FOUND", "照片合集不存在", status=404)
        current_instance, current_revision = str(row["instance_token"]), int(row["revision"])
        if current_instance != str(photo_collection_instance) or current_revision != int(photo_collection_revision):
            raise ApiError("PHOTO_COLLECTION_REVISION_STALE", "照片合集已变化，请重新搜索", status=409,
                           details={"photo_collection_id": int(photo_collection_id),
                                    "expected_revision": int(photo_collection_revision),
                                    "current_revision": current_revision})
        if not member_joined:
            clauses.append("EXISTS (SELECT 1 FROM photo_collection_members pcm WHERE pcm.collection_id=? AND pcm.asset_id=a.asset_id)")
            params.append(int(photo_collection_id))
        binding.update({"photo_collection_id": int(photo_collection_id),
                        "photo_collection_instance": current_instance,
                        "photo_collection_revision": current_revision,
                        "photo_collection_member_count": int(row["member_count"])})
    elif kind == "tag":
        from photo_search.tags import preview_enabled
        from photo_search.tags.browse import scope as tag_scope
        if not preview_enabled():
            raise ApiError("TAG_PREVIEW_DISABLED", "主题预览未启用", status=404)
        tag_sql, values, tag_binding = tag_scope(catalog.connection, str(tag_key), tag_cache, tag_before)
        clauses.append(tag_sql)
        params.extend(values)
        binding.update(tag_binding)
    elif kind == "place":
        place_sql, values, place_revisions = place_timeline.selected_members_sql(
            catalog, data_root, kind=str(place_kind), key=str(place_key)
        )
        clauses.append(place_sql)
        params.extend(values)
        binding.update({"place_kind": str(place_kind), "place_key": str(place_key)})
        binding["place_revisions"] = place_revisions
    where = " AND ".join(f"({item})" for item in clauses)
    if album_tag_key is not None:
        from photo_search.tags.album import scope as album_scope

        tag_sql, tag_params, tag_binding = album_scope(
            catalog.connection, album_tag_key, where, params, binding, cache=tag_cache, before=tag_before)
        where += f" AND ({tag_sql})"
        params.extend(tag_params)
        binding.update(tag_binding)
    return where, params, binding


def album_tags(catalog: Any, *, kind: str, person_id: int | None, place_kind: str | None,
               place_key: str | None, data_root: Any, tag_cache: Any) -> dict[str, Any]:
    """Count tags against the same canonical album predicate as pages and date facets."""
    from photo_search.tags.album import options

    if kind not in ("person", "place"):
        raise _fail("expected a person or place album", field="kind")
    before = tag_cache.before_snapshot()
    with catalog.read_snapshot() as connection:
        where, params, binding = _scope(catalog, kind, None, person_id, None, place_kind=place_kind,
                                        place_key=place_key, data_root=data_root)
        return options(connection, where, params, binding, cache=tag_cache, before=before)


def _cursor_scope(scope: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in scope.items()
            if key not in ("place_revisions", "photo_collection_member_count")}


def _params(*, kind: str, scope: dict[str, Any], time_basis: str, group_by: str,
            bucket: str, year: int | None, month: int | None,
            rules_version: int | None) -> dict[str, Any]:
    return {"kind": kind, **_cursor_scope(scope), "time_basis": time_basis, "group_by": group_by,
            "bucket": bucket, "year": year, "month": month,
            "rules_version": rules_version,
            "calendar_timezone": "library-fixed" if time_basis == "effective" else "system-local"}


def _fingerprint(parameters: dict[str, Any]) -> str:
    raw = json.dumps(parameters, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def _capture_filter(where: str, values: list[Any], capture: Any, rules_match: bool) -> tuple[str, list[Any]]:
    if capture is None:
        return where, values
    clauses = [where]
    params = list(values)
    if not rules_match:
        clauses.append("0")
    else:
        clauses.append("m.time_source IN ('EXIF_ORIGINAL','EXIF_DIGITIZED','VIDEO_CONTAINER')")
        if capture.from_key is not None:
            clauses.append("m.taken_at_sort >= ?")
            params.append(capture.from_key)
        if capture.to_key is not None:
            clauses.append("m.taken_at_sort < ?")
            params.append(capture.to_key)
    return " AND ".join(f"({clause})" for clause in clauses), params


def _encode_cursor(binding: str, revision_value: int, position: list[int]) -> str:
    raw = json.dumps([CURSOR_PREFIX, binding, int(revision_value), position], separators=(",", ":"), ensure_ascii=True)
    return base64.urlsafe_b64encode(raw.encode("ascii")).decode("ascii").rstrip("=")


def _decode_cursor(value: str | None, binding: str, revision_value: int,
                   *, allow_stale: bool = False, allow_zero_id: bool = False,
                   allow_negative_sort: bool = False) -> list[int] | None:
    if not value:
        return None
    try:
        if len(value) > 2048:
            raise ValueError
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode("ascii")
        parsed = json.loads(raw)
        if not isinstance(parsed, list) or len(parsed) != 4 or parsed[:2] != [CURSOR_PREFIX, binding]:
            raise ValueError
        if not isinstance(parsed[2], int):
            raise ValueError
        if int(parsed[2]) != int(revision_value) and not allow_stale:
            raise ApiError(CATALOG_FILTER_REVISION_STALE,
                           "照片日期或成员已更新，请重新定位时间轴", status=409,
                           details={"current_catalog_filter_revision": int(revision_value)})
        position = parsed[3]
        if not isinstance(position, list) or len(position) != 3:
            raise ValueError
        rank, sort_value, asset_id = position
        if (not isinstance(rank, int) or rank not in (0, 1, 2)
                or not isinstance(sort_value, int) or (sort_value < 0 and not allow_negative_sort)
                or not isinstance(asset_id, int) or asset_id < (0 if allow_zero_id else 1)):
            raise ValueError
        return [rank, sort_value, asset_id]
    except (ValueError, TypeError, UnicodeError, binascii.Error) as error:
        raise ApiError(INVALID_CURSOR, "时间轴游标无效或与当前筛选不匹配", status=409) from error


def _date_parts(sort_value: int, group_by: str) -> tuple[str, str]:
    # ADR-0011 stores a civil key, not an instant. Normalize through its fixed-width wall time.
    value = time_contract.normalize_bound(int(sort_value))
    day = value[:10]
    return day, {"day": day, "month": day[:7], "year": day[:4]}[group_by]


def _library_day(created_at: int) -> str:
    row = datetime.fromtimestamp(int(created_at) / 1000).date()
    return row.isoformat()


def _where_for_bucket(where: str, params: list[Any], *, bucket: str,
                      time_basis: str, rules_match: bool, year: int | None,
                      month: int | None, capture_source_scoped: bool = False,
                      video_migrating: bool = False) -> tuple[str, list[Any]]:
    clauses = [where]
    values = list(params)
    if time_basis == "capture":
        if bucket == "capture":
            if rules_match:
                if not capture_source_scoped:
                    marks = ",".join("?" for _ in CAPTURE_SOURCES)
                    clauses.append(f"m.time_source IN ({marks}) AND m.taken_at_sort IS NOT NULL")
                    values.extend(CAPTURE_SOURCES)
            else:
                clauses.append("0")
            if year is not None:
                low = (date(int(year), 1, 1) - date(1, 1, 1)).days * 86_400_000
                high = low + (366 if int(year) % 4 == 0 and (int(year) % 100 != 0 or int(year) % 400 == 0) else 365) * 86_400_000
                clauses.append("m.taken_at_sort >= ? AND m.taken_at_sort < ?")
                values.extend([int(low), int(high)])
                if month is not None:
                    next_year, next_month = (int(year) + 1, 1) if int(month) == 12 else (int(year), int(month) + 1)
                    start = (date(int(year), int(month), 1) - date(1, 1, 1)).days * 86_400_000
                    end = ((date(next_year, next_month, 1) - date(1, 1, 1)).days * 86_400_000
                           if next_year <= 9999 else 315_537_897_600_000)
                    values[-2:] = [int(start), int(end)]
        elif bucket == "unknown":
            if rules_match:
                marks = ",".join("?" for _ in UNKNOWN_SOURCES)
                clauses.append(f"m.time_source IN ({marks})")
                values.extend(UNKNOWN_SOURCES)
            else:
                clauses.append("0")
        elif bucket == "pending":
            clauses.append("(m.asset_id IS NULL OR ? = 0)")
            values.append(1 if rules_match else 0)
        elif bucket not in ("all",):
            clauses.append("0")
    elif time_basis == "effective":
        processed = "EXISTS (SELECT 1 FROM asset_media_time_facts tm WHERE tm.asset_id=a.asset_id)"
        if video_migrating:
            processed = "(e.video_pending=0 AND " + processed + ")"
        if bucket == "capture":
            clauses.append("e.effective_time_source='CAPTURE'")
        elif bucket == "estimated":
            clauses.append("e.effective_time_source IN ('FILE_CREATION','FILE_MTIME')")
        elif bucket in ("unknown", "pending"):
            clauses.append("e.effective_time_source='UNKNOWN'")
            clauses.append(processed if bucket == "unknown" else "NOT " + processed)
        if year is not None:
            low = time_contract.civil_key(int(year), int(month or 1), 1)
            next_year = int(year) + (month is None or int(month) == 12)
            next_month = 1 if month is None or int(month) == 12 else int(month) + 1
            high = (time_contract.civil_key(next_year, next_month, 1)
                    if next_year <= 9999 else time_contract.MAX_SORT_KEY + 1)
            clauses.append("e.effective_time_sort>=? AND e.effective_time_sort<?")
            values.extend([low, high])
    elif bucket != "all":
        raise _fail("bucket is only valid for capture time", field="bucket")
    if year is not None and time_basis == "library":
        clauses.append("strftime('%Y', a.created_at / 1000, 'unixepoch', 'localtime') = ?")
        values.append(f"{year:04d}")
        if month is not None:
            clauses.append("strftime('%m', a.created_at / 1000, 'unixepoch', 'localtime') = ?")
            values.append(f"{month:02d}")
    return " AND ".join(f"({clause})" for clause in clauses), values


def _validate(time_basis: str, group_by: str, bucket: str,
              year: int | None, month: int | None) -> None:
    if time_basis not in BASES:
        raise _fail("time_basis must be capture or library", field="time_basis")
    if group_by not in GROUPS:
        raise _fail("group_by must be day, month or year", field="group_by")
    if bucket not in BUCKETS:
        raise _fail("invalid timeline bucket", field="bucket")
    if year is not None and not 1 <= int(year) <= 9999:
        raise _fail("year is outside 0001..9999", field="year")
    if month is not None and (year is None or not 1 <= int(month) <= 12):
        raise _fail("month requires a year and must be 1..12", field="month")
    if time_basis == "library" and bucket != "all":
        raise _fail("date buckets are only available for capture time", field="bucket")
    if time_basis in ("capture", "effective") and bucket in ("unknown", "pending") and (year is not None or month is not None):
        raise _fail("unknown and pending buckets cannot be filtered by year or month", field="year")
    if time_basis == "capture" and bucket == "estimated":
        raise _fail("estimated bucket requires effective time", field="bucket")


def _seek_position(time_basis: str, year: int | None, month: int | None) -> list[int] | None:
    if year is None:
        if month is not None:
            raise _fail("seek_month requires seek_year", field="seek_month")
        return None
    if not 1 <= int(year) <= 9999 or (month is not None and not 1 <= int(month) <= 12):
        raise _fail("invalid seek year or month", field="seek_year")
    if time_basis in ("capture", "effective"):
        if month is None:
            next_year, next_month = int(year) + 1, 1
        else:
            next_year, next_month = ((int(year) + 1, 1) if int(month) == 12 else (int(year), int(month) + 1))
        if next_year > 9999:
            end_key = 315_537_897_600_000
        else:
            end_key = (date(next_year, next_month, 1) - date(1, 1, 1)).days * 86_400_000
        # The next period's first millisecond is exclusive, including every ID at that key.
        return [0, int(end_key), 0]
    if month is None:
        next_year, next_month = int(year) + 1, 1
    else:
        next_year, next_month = ((int(year) + 1, 1) if int(month) == 12 else (int(year), int(month) + 1))
    if next_year > 9999:
        end_ms = 253_402_300_800_000
    else:
        end_ms = int(datetime(next_year, next_month, 1).astimezone().timestamp() * 1000)
    return [0, int(end_ms), 0]


def _navigation_date(connection: Any, value: str, time_basis: str) -> tuple[date, int]:
    try:
        day = date.fromisoformat(value)
        if day.isoformat() != value:
            raise ValueError("date must use YYYY-MM-DD")
    except (ValueError, TypeError) as error:
        raise _fail("invalid navigation date", field="seek_date") from error
    if day == date.max:
        return day, 315_537_897_600_000 if time_basis != "library" else 253_402_300_800_000
    tomorrow = day + timedelta(days=1)
    if time_basis != "library":
        return day, (tomorrow - date(1, 1, 1)).days * 86_400_000
    # SQLite implements the same localtime interpretation as the library grouping
    # and supports pre-1970 dates on Windows, unlike datetime.timestamp().
    result = connection.execute("SELECT strftime('%s', ?, 'utc')", (tomorrow.isoformat() + " 00:00:00",)).fetchone()[0]
    if result is None:
        raise _fail("unsupported local date", field="seek_date")
    return day, int(result) * 1000


def _timeline_rows(connection: Any, where: str, params: list[Any], *, time_basis: str,
                   bucket: str, rules_match: bool, after: list[int] | None,
                   inclusive: bool, size: int, before: bool = False, photo_collection_id: int | None = None,
                   photo_collection_member_count: int | None = None,
                   memory_only: bool = False, folder_scope: tuple[int, str, bool] | None = None,
                   dated_only: bool = False) -> list[dict[str, Any]]:
    """Seek each ordered bucket, then merge only the bounded capture-source candidates.

    The metadata index starts with time_source. Two equality seeks preserve the global
    capture order without sorting all capture rows across both sources. Unknown/pending
    buckets use the asset creation index and are visited only if earlier buckets run out.
    """
    if time_basis == "capture":
        time_read.install_video_time_validator(connection)
    if time_basis == "effective":
        return _effective_timeline_rows(
            connection, where, params, after=after, inclusive=inclusive, size=size,
            before=before, photo_collection_id=photo_collection_id, folder_scope=folder_scope, dated_only=dated_only,
        )
    if time_basis == "library":
        ranks = [0]
    elif not rules_match:
        ranks = [2] if bucket in ("all", "pending") else []
    else:
        ranks = [0, 1, 2] if bucket == "all" else [{"capture": 0, "unknown": 1, "pending": 2}[bucket]]
    if before:
        ranks.reverse()
    result: list[dict[str, Any]] = []
    for rank in ranks:
        if after is not None and (rank > after[0] if before else rank < after[0]):
            continue
        capture = time_basis == "capture" and rules_match and rank == 0
        sort_key = "m.taken_at_sort" if capture else "a.created_at"
        id_key = "m.asset_id" if capture else "a.asset_id"
        if photo_collection_id is not None:
            if capture and (photo_collection_member_count is None or
                            photo_collection_member_count > PHOTO_COLLECTION_MEMBER_DRIVEN_MAX):
                # Start with the existing time-order index, then probe membership before
                # applying asset/path eligibility. Dense collections avoid sorting every
                # member; sparse collections still use bounded reverse-index probes.
                source = "asset_metadata AS m CROSS JOIN photo_collection_members AS pcm CROSS JOIN assets AS a"
            elif capture:
                # Keep the bounded small member set outermost; a LEFT JOIN plus
                # capture predicates can be reordered into a catalog-wide index walk.
                source = "photo_collection_members AS pcm CROSS JOIN assets AS a CROSS JOIN asset_metadata AS m"
            else:
                source = "photo_collection_members AS pcm CROSS JOIN assets AS a LEFT JOIN asset_metadata AS m ON m.asset_id=a.asset_id"
        elif capture:
            source = "asset_metadata AS m JOIN assets AS a ON a.asset_id=m.asset_id"
        else:
            source = "assets AS a"
            if time_basis == "capture":
                # Unknown rows require metadata. Keep assets as the outer ordered
                # scan, otherwise SQLite scans both metadata sources and sorts
                # every unknown row before returning this small page.
                join = "LEFT JOIN"
                source += f" {join} asset_metadata AS m ON m.asset_id=a.asset_id"
        if folder_scope is not None:
            # Start with the indexed directory range, rather than walking the
            # entire library's chronological index for a sparse folder. A
            # content identity may have several qualifying positions; DISTINCT
            # below keeps de-duplication before ordering and LIMIT.
            source = ("file_locations AS folder_outer INDEXED BY sqlite_autoindex_file_locations_1 "
                      "CROSS JOIN assets AS a ON a.asset_id=folder_outer.asset_id")
            if time_basis == "capture":
                source += (" CROSS JOIN asset_metadata AS m ON m.asset_id=a.asset_id" if capture else
                           " LEFT JOIN asset_metadata AS m ON m.asset_id=a.asset_id")
        valid_video = "v.time_source='VIDEO_CONTAINER' AND timeline_video_time_valid(v.capture_time_raw,v.capture_time_sort,v.timezone_offset)"
        processed_video = ("v.time_source IN ('EXIF_ROOT','FILE_MTIME') AND EXISTS "
                           "(SELECT 1 FROM asset_effective_times ev WHERE ev.asset_id=v.asset_id)"
                           if effective_catalog.is_ready(connection) else "0")
        video_source = f"CASE WHEN {valid_video} OR ({processed_video}) THEN v.time_source END"
        unprobed_video = effective_catalog.video_asset_sql("a")
        effective_source = f"CASE WHEN v.asset_id IS NOT NULL THEN {video_source} WHEN {unprobed_video} THEN NULL ELSE m.time_source END"
        effective_id = f"CASE WHEN v.asset_id IS NOT NULL THEN CASE WHEN ({video_source}) IS NOT NULL THEN v.asset_id END WHEN {unprobed_video} THEN NULL ELSE m.asset_id END"
        effective_sort = f"CASE WHEN v.asset_id IS NOT NULL THEN CASE WHEN {valid_video} THEN v.capture_time_sort END WHEN {unprobed_video} THEN NULL ELSE m.taken_at_sort END"
        effective_confidence = "CASE WHEN v.asset_id IS NOT NULL THEN v.time_confidence ELSE m.time_confidence END"
        effective_offset = "CASE WHEN v.asset_id IS NOT NULL THEN v.timezone_offset ELSE m.timezone_offset END"
        if time_basis == "capture" and not capture:
            source += (" LEFT JOIN asset_video_metadata AS v ON v.asset_id=a.asset_id "
                       "AND v.input_revision=a.sha256 AND v.probe_status IN ('READY','UNSUPPORTED')")
        fields = (
            "m.taken_at_sort AS sort_value,m.time_source,m.time_confidence,m.timezone_offset"
            if time_basis == "capture" else
            "a.created_at AS sort_value,NULL AS time_source,NULL AS time_confidence,NULL AS timezone_offset"
        )
        if time_basis == "capture" and not capture:
            fields = (f"{effective_sort} AS sort_value,{effective_source} AS time_source,"
                      f"{effective_confidence} AS time_confidence,{effective_offset} AS timezone_offset")
        remaining = size - len(result)
        candidates: list[dict[str, Any]] = []
        for capture_source in (time_contract.CAPTURE_SOURCES if memory_only else CAPTURE_SOURCES) if capture else (None,):
            source_for_query = source
            condition_where = where
            conditions, values = [condition_where], list(params)
            if folder_scope is not None:
                folder_condition, folder_values = location_predicate("folder_outer", *folder_scope)
                conditions.append(folder_condition)
                values.extend(folder_values)
            if capture and capture_source == "VIDEO_CONTAINER":
                video_table = ("(SELECT asset_id,input_revision,capture_time_sort AS taken_at_sort,"
                               "time_source,time_confidence,timezone_offset,capture_time_raw FROM asset_video_metadata "
                               "WHERE probe_status IN ('READY','UNSUPPORTED')) AS m")
                source_for_query = source.replace("asset_metadata AS m", video_table)
                conditions.append("m.input_revision=a.sha256 AND timeline_video_time_valid(m.capture_time_raw,m.taken_at_sort,m.timezone_offset)")
            elif capture and not memory_only:
                conditions.append("NOT " + effective_catalog.video_asset_sql("a"))
            elif time_basis == "capture" and not capture:
                conditions[0] = re.sub(
                    r"(?<![A-Za-z0-9_])m\.(time_source|asset_id|taken_at_sort)\b",
                    lambda match: {"time_source": f"({effective_source})", "asset_id": effective_id,
                                   "taken_at_sort": f"({effective_sort})"}[match.group(1)],
                    condition_where,
                )
            if photo_collection_id is not None:
                conditions.extend(("pcm.collection_id=?", "a.asset_id=pcm.asset_id"))
                if capture:
                    conditions.append("m.asset_id=a.asset_id")
                values.append(int(photo_collection_id))
            if capture:
                conditions.append("m.time_source=? AND m.taken_at_sort IS NOT NULL")
                values.append(capture_source)
            elif time_basis == "capture" and rules_match:
                conditions.append(f"({effective_source}) IN ('EXIF_ROOT','FILE_MTIME')" if rank == 1
                                  else f"{effective_id} IS NULL")
            if after is not None and rank == after[0]:
                operator = (">=" if inclusive else ">") if before else ("<=" if inclusive else "<")
                conditions.append(f"({sort_key},{id_key}) {operator} (?,?)")
                values.extend(after[1:])
            direction = "ASC" if before else "DESC"
            sql = (
                f"SELECT {'DISTINCT ' if folder_scope is not None else ''}a.asset_id,a.sha256,a.created_at,{fields},"
                f"{rank} AS timeline_rank,{sort_key} AS timeline_sort FROM {source_for_query} "
                f"WHERE {' AND '.join(f'({condition})' for condition in conditions)} "
                f"ORDER BY {sort_key} {direction},{id_key} {direction} LIMIT ?"
            )
            candidates.extend(dict(row) for row in connection.execute(sql, (*values, remaining)))
        if capture:
            candidates.sort(key=lambda row: (row["timeline_sort"], row["asset_id"]), reverse=not before)
        result.extend(candidates[:remaining])
        if len(result) == size:
            break
    return _project_timeline_rows(connection, result, folder_scope=folder_scope)


def _effective_timeline_rows(
    connection: Any, where: str, params: list[Any], *, after: list[int] | None,
    inclusive: bool, size: int, before: bool, photo_collection_id: int | None,
    folder_scope: tuple[int, str, bool] | None, dated_only: bool = False,
) -> list[dict[str, Any]]:
    """Seek known dates and then unknown dates; never sort only the loaded page."""
    ranks = [0] if dated_only else [1, 0] if before else [0, 1]
    result: list[dict[str, Any]] = []
    for rank in ranks:
        if after is not None and (rank > after[0] if before else rank < after[0]):
            continue
        conditions = [where, "e.effective_time_sort IS NOT NULL" if rank == 0
                      else "e.effective_time_sort IS NULL"]
        values = list(params)
        if photo_collection_id is not None:
            conditions.append("EXISTS (SELECT 1 FROM photo_collection_members pcm "
                              "WHERE pcm.asset_id=a.asset_id AND pcm.collection_id=?)")
            values.append(int(photo_collection_id))
        if after is not None and rank == after[0]:
            operator = (">=" if inclusive else ">") if before else ("<=" if inclusive else "<")
            if rank == 0:
                conditions.append(f"(e.effective_time_sort,e.asset_id) {operator} (?,?)")
                values.extend(after[1:])
            else:
                conditions.append(f"e.asset_id {operator} ?")
                values.append(after[2])
        direction = "ASC" if before else "DESC"
        order = f"e.effective_time_sort {direction},e.asset_id {direction}" if rank == 0 else f"e.asset_id {direction}"
        sql = ("SELECT a.asset_id,a.sha256,a.created_at,e.effective_time_sort AS sort_value,"
               "e.effective_time_source AS time_source,NULL AS time_confidence,NULL AS timezone_offset,"
               f"{rank} AS timeline_rank,COALESCE(e.effective_time_sort,0) AS timeline_sort "
               f"FROM {effective_catalog.published_relation(connection)} JOIN assets a ON a.asset_id=e.asset_id "
               f"WHERE {' AND '.join(f'({condition})' for condition in conditions)} "
               f"ORDER BY {order} LIMIT ?")
        result.extend(dict(row) for row in connection.execute(sql, (*values, size - len(result))))
        if len(result) >= size:
            break
    return _project_timeline_rows(connection, result, folder_scope=folder_scope)


def _position_relation(connection: Any, where: str, params: list[Any],
                       photo_collection_id: int | None, time_basis: str) -> tuple[str, list[Any]]:
    """Use the same published relation and eligibility predicate as effective paging."""
    condition = (re.sub(r"(?<![A-Za-z0-9_])m\.", "e.", where) if time_basis == "capture" else where)
    condition += " AND e.effective_time_sort IS NOT NULL"
    values = list(params)
    if photo_collection_id is not None:
        condition += " AND EXISTS (SELECT 1 FROM photo_collection_members pcm WHERE pcm.asset_id=a.asset_id AND pcm.collection_id=?)"
        values.append(photo_collection_id)
    if time_basis == "capture":
        time_read.install_video_time_validator(connection)
        source = ("(SELECT asset_id,taken_at_sort AS effective_time_sort,taken_at_sort,time_source,"
                  "NULL AS input_revision FROM asset_metadata WHERE time_source IN ('EXIF_ORIGINAL','EXIF_DIGITIZED') "
                  "AND taken_at_sort IS NOT NULL UNION ALL "
                  "SELECT asset_id,capture_time_sort,capture_time_sort,time_source,input_revision FROM asset_video_metadata "
                  "WHERE probe_status IN ('READY','UNSUPPORTED') AND time_source='VIDEO_CONTAINER' "
                  "AND timeline_video_time_valid(capture_time_raw,capture_time_sort,timezone_offset)) e")
        condition += (" AND ((e.time_source='VIDEO_CONTAINER' AND e.input_revision=a.sha256) OR "
                      "(e.time_source<>'VIDEO_CONTAINER' AND NOT " + effective_catalog.video_asset_sql("a") + "))")
    elif time_basis == "library":
        source = "(SELECT asset_id,created_at AS effective_time_sort FROM assets) e"
    else:
        source = effective_catalog.published_relation(connection)
    return (f" FROM {source} JOIN assets a ON a.asset_id=e.asset_id WHERE {condition}", values)


def _shared_calendar(catalog: Any, connection: Any, where: str, params: list[Any],
                     scope: dict[str, Any], revision_value: int, *, build: bool) -> CalendarRows | None:
    """Only called for fully published effective time, before any calendar narrowing."""
    if scope["kind"] not in ("all", "source") or "directory_path" in scope or scope.get("memory_range"):
        return None
    key = (revision_value, _fingerprint(scope))

    def aggregate() -> CalendarRows:
        # Integer day offsets avoid parsing a date modifier per asset, including
        # the last millisecond of a month. Keep pending distinct from unknown.
        rows = connection.execute(
            "SELECT e.effective_time_source, CASE WHEN e.effective_time_source='UNKNOWN' THEN "
            "EXISTS(SELECT 1 FROM asset_media_time_facts tm WHERE tm.asset_id=a.asset_id) ELSE 1 END, "
            "strftime('%Y-%m',julianday('0001-01-01') + e.effective_time_sort / 86400000), count(*) "
            "FROM assets a JOIN asset_effective_times e ON e.asset_id=a.asset_id "
            f"WHERE {where} GROUP BY 1,2,3", params)
        return tuple((source, processed, period, count) for source, processed, period, count in rows)

    return map_count_cache(catalog).calendar_rows(
        key, aggregate if build else None, getattr(catalog, "_catalog_cancel_event", None))


def _calendar_months(rows: CalendarRows) -> list[dict[str, Any]]:
    totals: dict[str, int] = {}
    for _, _, month, count in rows:
        if month is not None:
            totals[month] = totals.get(month, 0) + count
    return [{"month": month, "count": totals[month]} for month in sorted(totals, reverse=True)]


def _dated_start(connection: Any, relation: str, values: list[Any], first: dict[str, Any],
                 months: list[dict[str, Any]] | None) -> int:
    sort = int(first["timeline_sort"])
    newer = 0
    if months is not None:
        # Full newer months are already counted. Resolve the partial month
        # with the same tie-breaker as paging, including groups of equal times.
        month = _date_parts(sort, "month")[1]
        newer = sum(item["count"] for item in months if item["month"] > month)
        year, number = map(int, month.split("-"))
        upper = (time_contract.MAX_SORT_KEY + 1 if month == "9999-12" else
                 time_contract.civil_key(year + (number == 12), number % 12 + 1, 1))
        relation += " AND e.effective_time_sort<?"
        values = [*values, upper]
    row = connection.execute(
        f"SELECT count(*) {relation} AND (e.effective_time_sort,e.asset_id) > (?,?)",
        [*values, sort, int(first["asset_id"])]).fetchone()
    return newer + int(row[0])


def _position_months(connection: Any, relation: str, values: list[Any], catalog: Any,
                     cache_key: tuple[Any, ...], time_basis: str) -> list[dict[str, Any]]:
    cache = map_count_cache(catalog)
    cached = cache.position_summary(cache_key)
    if cached is not None:
        return [{"month": month, "count": count} for month, count in cached]
    day = ("date(e.effective_time_sort / 1000.0, 'unixepoch', 'localtime')" if time_basis == "library" else
           "date('0001-01-01', '+' || CAST(e.effective_time_sort / 86400000 AS INTEGER) || ' days')")
    rows = connection.execute(f"SELECT strftime('%Y-%m', {day}) AS period, count(*) AS n {relation} GROUP BY period ORDER BY period DESC", values)
    months = tuple((str(row[0]), int(row[1])) for row in rows if row[0] is not None)
    cache.put_position_summary(cache_key, months)
    return [{"month": month, "count": count} for month, count in months]


def _position_target(connection: Any, relation: str, values: list[Any], position: int,
                     months: list[dict[str, Any]], catalog: Any, cache_key: tuple[Any, ...],
                     time_basis: str) -> tuple[int, int] | None:
    remaining = position
    selected = None
    for month in months:
        if remaining < month["count"]:
            selected = month["month"]
            break
        remaining -= month["count"]
    if selected is None:
        return None
    year, month_number = (int(part) for part in selected.split('-'))
    def day_start(day: date) -> int:
        if time_basis != "library":
            return time_contract.civil_key(day.year, day.month, day.day)
        value = connection.execute("SELECT strftime('%s', ?, 'utc')", (day.isoformat() + " 00:00:00",)).fetchone()[0]
        if value is None:
            raise _fail("unsupported local date", field="seek_position")
        return int(value) * 1000
    first_date = date(year, month_number, 1)
    next_month = date(year + 1, 1, 1) if month_number == 12 and year < 9999 else (
        date(year, month_number + 1, 1) if month_number < 12 else None)
    lower = day_start(first_date)
    upper = day_start(next_month) if next_month else (253_402_300_800_000 if time_basis == "library" else time_contract.MAX_SORT_KEY + 1)
    day_expression = ("date(e.effective_time_sort / 1000.0, 'unixepoch', 'localtime')" if time_basis == "library" else
                      "date('0001-01-01', '+' || CAST(e.effective_time_sort / 86400000 AS INTEGER) || ' days')")
    cache = map_count_cache(catalog)
    last_day = calendar.monthrange(year, month_number)[1]
    days_in_month = [(first_date + timedelta(days=i)).isoformat() for i in range(last_day)]
    days_cache_key = (*cache_key, selected)
    counts = cache.position_days(days_cache_key)
    if counts is None:
        rows = connection.execute(f"SELECT {day_expression}, count(*) {relation} AND e.effective_time_sort>=? AND e.effective_time_sort<? GROUP BY 1", [*values, lower, upper])
        observed = {str(row[0]): int(row[1]) for row in rows}
        counts = tuple(observed.get(day, 0) for day in days_in_month)
        cache.put_position_days(days_cache_key, counts)
    days = reversed(list(zip(days_in_month, counts, strict=True)))
    selected_day = None
    for current_day, day_count in days:
        if remaining < int(day_count):
            selected_day = date.fromisoformat(current_day)
            break
        remaining -= int(day_count)
    if selected_day is None:
        return None
    start_key = day_start(selected_day)
    end_key = day_start(selected_day + timedelta(days=1)) if selected_day < date.max else upper
    def count(extra: str, arguments: list[int]) -> int:
        row = connection.execute(f"SELECT count(*) {relation} AND e.effective_time_sort>=? AND e.effective_time_sort<? AND {extra}", [*values, start_key, end_key, *arguments]).fetchone()
        return int(row[0])
    # Binary searches use indexed range counts, not an OFFSET through the library.
    extremes = connection.execute(f"SELECT min(e.effective_time_sort), max(e.effective_time_sort) {relation} AND e.effective_time_sort>=? AND e.effective_time_sort<?", [*values, start_key, end_key]).fetchone()
    low, high = int(extremes[0]), int(extremes[1])
    sort_value = None
    if low < high and int(day_count) > 1:
        estimate = high - ((high - low) * remaining // (int(day_count) - 1))
        candidate = connection.execute(f"SELECT min(e.effective_time_sort) {relation} AND e.effective_time_sort>=? AND e.effective_time_sort<?",
                                       [*values, estimate, end_key]).fetchone()[0]
        if candidate is not None:
            newer = count("e.effective_time_sort>?", [int(candidate)])
            same_or_newer = count("e.effective_time_sort>=?", [int(candidate)])
            if newer <= remaining < same_or_newer:
                sort_value = int(candidate)
                remaining -= newer
    if sort_value is None:
        while low < high:
            middle = (low + high + 1) // 2
            if count("e.effective_time_sort>=?", [middle]) > remaining:
                low = middle
            else:
                high = middle - 1
        sort_value = low
        remaining -= count("e.effective_time_sort>?", [sort_value])
    extremes = connection.execute(f"SELECT min(e.asset_id), max(e.asset_id) {relation} AND e.effective_time_sort=?", [*values, sort_value]).fetchone()
    low, high = int(extremes[0]), int(extremes[1])
    equal_count = count("e.effective_time_sort=?", [sort_value])
    if equal_count > 1:
        # Dense IDs are common for batches taken at exactly the same instant.
        # Verify the estimate against the authoritative filtered count; unusual
        # distributions continue through the exact bounded binary search below.
        estimate = high - ((high - low) * remaining // (equal_count - 1))
        candidate = connection.execute(f"SELECT min(e.asset_id) {relation} AND e.effective_time_sort=? AND e.asset_id>=?",
                                       [*values, sort_value, estimate]).fetchone()[0]
        if candidate is not None and count("e.effective_time_sort=? AND e.asset_id>=?", [sort_value, int(candidate)]) == remaining + 1:
            return sort_value, int(candidate)
    while low < high:
        middle = (low + high + 1) // 2
        if count("e.effective_time_sort=? AND e.asset_id>=?", [sort_value, middle]) > remaining:
            low = middle
        else:
            high = middle - 1
    return sort_value, low


def _project_timeline_rows(connection: Any, result: list[dict[str, Any]], *,
                           folder_scope: tuple[int, str, bool] | None) -> list[dict[str, Any]]:
    if result:
        # Resolve the preferred file only for the selected page, not for every asset
        # considered by an ordered SQL scan. The PRESENT/lowest-location-id rule is unchanged.
        marks = ",".join("?" for _ in result)
        folder_condition, folder_params = (location_predicate("candidate", *folder_scope) if folder_scope is not None else ("1", []))
        locations = {
            int(row["asset_id"]): row for row in connection.execute(
                "SELECT a.asset_id,location.relative_path,source.root_path FROM assets AS a "
                "LEFT JOIN file_locations AS location ON location.location_id=("
                "SELECT candidate.location_id FROM file_locations AS candidate "
                "WHERE candidate.asset_id=a.asset_id AND " + folder_condition + " "
                "ORDER BY CASE candidate.availability WHEN 'PRESENT' THEN 0 ELSE 1 END,"
                "candidate.location_id LIMIT 1) "
                "LEFT JOIN source_roots AS source ON source.source_id=location.source_id "
                f"WHERE a.asset_id IN ({marks})", [*folder_params, *[row["asset_id"] for row in result]]
            )
        }
        videos = {int(row["asset_id"]): row for row in connection.execute(
            "SELECT v.asset_id,v.duration_ms FROM asset_video_metadata v "
            "JOIN assets a ON a.asset_id=v.asset_id AND a.sha256=v.input_revision "
            f"WHERE v.asset_id IN ({marks})", [row["asset_id"] for row in result],
        )}
        video_context = effective_catalog.video_display_context(connection, [row["asset_id"] for row in result])
        for row in result:
            location = locations[row["asset_id"]]
            row.update(relative_path=location["relative_path"], root_path=location["root_path"])
            item = videos.get(int(row["asset_id"]))
            is_video = int(row["asset_id"]) in video_context
            row.update(media_type="video" if is_video else "photo",
                       duration_ms=item["duration_ms"] if item is not None else None)
    return result


def _memory_eligibility(where: str, params: list[Any]) -> tuple[str, list[Any]]:
    photo, photo_params = photo_asset_sql(asset_alias="a")
    return (where + " AND " + photo + " AND EXISTS (SELECT 1 FROM file_locations AS p "
            "INDEXED BY idx_file_locations_present_asset WHERE p.asset_id=a.asset_id "
            "AND p.availability='PRESENT' AND " + image_location_sql("p") + ")",
            [*params, *photo_params])


def _memory_timeline_rows(connection: Any, where: str, params: list[Any], *, today: date,
                          memory_type: str, after: list[int] | None, inclusive: bool,
                          size: int, before: bool, effective: bool = False) -> tuple[list[dict[str, Any]], int | None]:
    """Seek populated years with the capture index, then read only each matching range."""
    from photo_search.api import memories

    upper = time_contract.civil_key(today.year, 1, 1)
    if after is None:
        boundary = 0 if before else upper - 1
    else:
        boundary = min(int(after[1]), upper - 1)
    rows: list[dict[str, Any]] = []
    sources = time_contract.CAPTURE_SOURCES
    years_visited = 0
    while len(rows) < size and 0 <= boundary < upper and years_visited < 10:
        op, direction = (">=", "ASC") if before else ("<=", "DESC")
        candidates = []
        if effective:
            row = connection.execute(
                "SELECT effective_time_sort FROM asset_effective_times INDEXED BY idx_effective_time_sort "
                f"WHERE effective_time_sort {op} ? AND effective_time_sort < ? "
                f"ORDER BY effective_time_sort {direction} LIMIT 1", (boundary, upper),
            ).fetchone()
            if row is not None:
                candidates.append(int(row[0]))
        else:
            for source in sources:
                row = connection.execute(
                    "SELECT taken_at_sort FROM asset_metadata INDEXED BY idx_asset_metadata_capture "
                    f"WHERE time_source=? AND taken_at_sort {op} ? AND taken_at_sort < ? "
                    f"ORDER BY taken_at_sort {direction} LIMIT 1", (source, boundary, upper)).fetchone()
                if row is not None:
                    candidates.append(int(row[0]))
        if not candidates:
            boundary = upper if before else -1
            break
        key = min(candidates) if before else max(candidates)
        year = int(time_contract.normalize_bound(key)[:4])
        years_visited += 1
        span = memories._day_range(year, today.month, today.day) if memory_type == "day" else memories._month_range(year, today.month)
        if span is not None:
            low, high = span
            time_column = "e.effective_time_sort" if effective else "m.taken_at_sort"
            rows.extend(_timeline_rows(connection, where + f" AND {time_column}>=? AND {time_column}<?",
                [*params, low, high], time_basis="effective" if effective else "capture", bucket="all" if effective else "capture", rules_match=True,
                after=after, inclusive=inclusive, size=size-len(rows), before=before, memory_only=True))
        if before:
            if year >= today.year - 1:
                boundary = upper
                break
            boundary = time_contract.civil_key(year + 1, 1, 1)
        else:
            if year <= 1:
                boundary = -1
                break
            boundary = time_contract.civil_key(year, 1, 1) - 1
    continuation = boundary if len(rows) < size and years_visited >= 10 and 0 <= boundary < upper else None
    return rows, continuation


def timeline_page(catalog: Any, *, kind: str = "all", source_id: int | None = None,
                  person_id: int | None = None, collection_id: int | None = None,
                  photo_collection_id: int | None = None, photo_collection_instance: str | None = None,
                  photo_collection_revision: int | None = None,
                  place_kind: str | None = None, place_key: str | None = None,
                  tag_key: str | None = None, album_tag_key: str | None = None, tag_cache: Any = None,
                  data_root: Any = None,
                  time_basis: str = "capture", group_by: str = "day", bucket: str = "all",
                  year: int | None = None, month: int | None = None,
                  seek_year: int | None = None, seek_month: int | None = None, seek_date: str | None = None,
                  navigation_range: bool = False,
                  position_summary: bool = False, position_metadata: bool = False,
                  seek_position: int | None = None, position_read_version: str | None = None,
                  position_revision: str | int | None = None,
                  cursor: str | None = None, anchor: str | None = None,
                  before_cursor: str | None = None, before_anchor: str | None = None, limit: int | None = None,
                  media_type: str = "all", capture_from: str | None = None,
                  capture_to_exclusive: str | None = None, effective_from: str | None = None,
                  effective_to_exclusive: str | None = None, video_codec: str = "all",
                  duration_min_ms: int | None = None, duration_max_ms: int | None = None,
                  resolution: str = "all", memory_type: str | None = None,
                  memory_range: bool = False, target_asset_id: int | None = None,
                  directory_path: str | None = None, include_descendants: bool = False) -> dict[str, Any]:
    """Return one read-snapshot page with date projections and a scope-bound continuation."""
    requested_basis = time_basis
    _validate(time_basis, group_by, bucket, year, month)
    if memory_type is not None and (
        memory_type not in ("day", "month") or kind != "all" or time_basis != "capture"
        or group_by != "day" or year is not None or month is not None
        or seek_year is not None or seek_month is not None
        or capture_from is not None or capture_to_exclusive is not None
        or media_type != "all" or video_codec != "all" or duration_min_ms is not None
        or duration_max_ms is not None or resolution != "all"
    ):
        raise _fail("invalid memories timeline scope", field="memory_type")
    if memory_type is not None:
        bucket = "capture"
    capture = time_contract.parse_capture_range(capture_from, capture_to_exclusive)
    effective_range = time_contract.parse_capture_range(effective_from, effective_to_exclusive)
    if effective_range is not None and requested_basis != "effective":
        raise _fail("effective range requires effective time", field="effective_from")
    if bucket in ("unknown", "pending"):
        effective_range = None
    if memory_range and (memory_type is not None or kind not in ("all", "source") or
                         not ((time_basis == "capture" and capture is not None) or
                              (time_basis == "effective" and effective_range is not None))):
        raise _fail("memory range requires a photo capture range", field="memory_range")
    advanced = capture is not None or video_codec != "all" or duration_min_ms is not None or duration_max_ms is not None or resolution != "all"
    if advanced and kind not in ("all", "source"):
        raise _fail("advanced filters require all or source scope", field="kind")
    if capture is not None:
        if time_basis not in ("capture", "effective") or bucket in ("unknown", "pending", "estimated"):
            raise _fail("capture range requires trusted capture dates", field="capture_from")
        bucket = "capture"
    if time_basis == "capture" and bucket == "all" and year is not None:
        bucket = "capture"
    page_limit = _limit(limit)
    if seek_position is not None and (seek_position < 0 or position_revision is None or not position_read_version or
            any(value is not None for value in (cursor, before_cursor, anchor, before_anchor, seek_year, seek_month, seek_date, target_asset_id)) or navigation_range):
        raise _fail("position requires a range version and no other position", field="seek_position")
    if navigation_range and any(value is not None for value in
            (cursor, before_cursor, anchor, before_anchor, seek_year, seek_month, seek_date, target_asset_id)):
        raise _fail("navigation_range cannot be combined with a position", field="navigation_range")
    if seek_date is not None and (bucket in ("unknown", "pending") or any(value is not None for value in
            (cursor, before_cursor, anchor, before_anchor, seek_year, seek_month, target_asset_id))):
        raise _fail("seek_date requires a dated scope and cannot be combined with another position", field="seek_date")
    if target_asset_id is not None and (target_asset_id < 1 or memory_type is not None or
            any(value is not None for value in (cursor, before_cursor, anchor, before_anchor, seek_year, seek_month))):
        raise _fail("target_asset_id cannot be combined with cursor or seek", field="target_asset_id")
    tag_before = tag_cache.before_snapshot() if tag_cache else None
    with catalog.read_snapshot() as connection:
        where, params, scope = _scope(catalog, kind, source_id, person_id, collection_id,
                                      photo_collection_id, photo_collection_instance, photo_collection_revision,
                                      place_kind, place_key, data_root,
                                      member_joined=kind == "photo_collection", media_type=media_type,
                                      video_codec=video_codec, duration_min_ms=duration_min_ms,
                                      duration_max_ms=duration_max_ms, resolution=resolution,
                                      directory_path=directory_path, include_descendants=include_descendants, tag_key=tag_key,
                                     album_tag_key=album_tag_key, tag_cache=tag_cache, tag_before=tag_before)
        folder_scope = ((int(source_id), scope["directory_path"], include_descendants)
                        if directory_path is not None else None)
        revision_value = revision.read_filter_revision(connection)
        cursor_revision = (place_timeline.cursor_revision(revision_value, scope["place_revisions"])
                           if kind == "place" else revision_value)
        rules = time_read.rules_version(connection)
        rules_match = rules == time_contract.RULES_VERSION
        effective_ready = effective_catalog.is_ready(connection) if requested_basis == "effective" else False
        memory_effective = memory_type is not None and effective_catalog.is_ready(connection)
        if memory_effective:
            time_basis = "effective"
            bucket = "all"
        if requested_basis == "effective" and not effective_ready:
            if bucket in ("estimated", "unknown"):
                raise ApiError("EFFECTIVE_TIME_PENDING", "正在整理照片时间，请稍后再筛选", status=409)
            time_basis = "capture"
            if effective_range is not None and capture is None:
                capture = effective_range
                bucket = "capture"
        if memory_type is not None:
            from photo_search.api import memories
            memories._check_trusted(connection)
            today = memories._service_day()
            scope.update(memory_type=memory_type, memory_date=(today.isoformat() if memory_type == "day" else today.isoformat()[:7]))
            if memory_effective:
                scope["effective_rules_version"] = effective_catalog.EFFECTIVE_RULES_VERSION
            where, params = _memory_eligibility(where, params)
        if memory_range:
            from photo_search.api import memories
            memories._check_trusted(connection)
            where, params = _memory_eligibility(where, params)
            if time_basis == "capture":
                where += " AND m.time_source IN ('EXIF_ORIGINAL','EXIF_DIGITIZED')"
            scope.update(memory_range=True)
        if capture is not None:
            scope.update(capture_from=capture.from_text, capture_to_exclusive=capture.to_text)
        if effective_range is not None:
            scope.update(effective_from=effective_range.from_text, effective_to_exclusive=effective_range.to_text)
        binding_parameters = _params(kind=kind, scope=scope, time_basis=time_basis,
                                     group_by=group_by, bucket=bucket, year=year, month=month,
                                      rules_version=rules)
        if requested_basis == "effective":
            binding_parameters.update(requested_time_basis="effective", effective_rules_version=1,
                                      effective_ready=effective_ready,
                                      video_publication_rules=effective_catalog.VIDEO_RULES_VERSION,
                                      video_migration_complete=effective_catalog.video_migration_complete(connection))
        fingerprint = _fingerprint(binding_parameters)
        position_supported = ((position_summary or position_metadata or seek_position is not None)
                              and (time_basis == "library" or (time_basis == "capture" and requested_basis == "capture" and rules_match)
                              or (time_basis == "effective" and requested_basis == "effective" and effective_ready
                              and effective_catalog.video_migration_complete(connection)))
                              and memory_type is None and not memory_range and bucket not in ("unknown", "pending"))
        if seek_position is not None:
            if not position_supported:
                raise ApiError("POSITION_UNSUPPORTED", "此照片范围暂不支持按位置定位", status=409)
            if position_read_version != fingerprint or str(position_revision) != str(cursor_revision):
                raise ApiError(CATALOG_FILTER_REVISION_STALE, "照片范围已变化，请重新定位", status=409)
        if before_cursor == "" or before_anchor == "":
            raise ApiError(INVALID_CURSOR, "时间轴游标无效或与当前筛选不匹配", status=409)
        if sum(value is not None for value in (cursor, before_cursor, anchor, before_anchor)) > 1:
            raise _fail("cursor, before_cursor, anchor and before_anchor are mutually exclusive", field="cursor")
        if (cursor is not None or before_cursor is not None or anchor is not None or before_anchor is not None) and (seek_year is not None or seek_month is not None):
            raise _fail("seek parameters only apply when opening a timeline", field="seek_year")
        after = _decode_cursor(cursor or before_cursor or anchor or before_anchor, fingerprint, cursor_revision,
                               allow_stale=anchor is not None and memory_type is None, allow_zero_id=memory_type is not None,
                               allow_negative_sort=time_basis == "library")
        if after is None:
            after = _seek_position(time_basis, seek_year, seek_month)
        where, params = _where_for_bucket(where, params, bucket=bucket, time_basis=time_basis,
                                         rules_match=rules_match, year=year, month=month,
                                         capture_source_scoped=kind == "photo_collection",
                                         video_migrating=(time_basis == "effective" and not effective_catalog.video_migration_complete(connection)))
        if time_basis == "effective" and effective_range is not None:
            if effective_range.from_key is not None:
                where += " AND e.effective_time_sort>=?"
                params.append(effective_range.from_key)
            if effective_range.to_key is not None:
                where += " AND e.effective_time_sort<?"
                params.append(effective_range.to_key)
        if time_basis == "effective" and capture is not None:
            strict, strict_params = time_read.capture_predicate(connection, capture, alias="a")
            where += " AND (" + strict + ")"
            params.extend(strict_params)
        else:
            where, params = _capture_filter(where, params, capture, rules_match)
        position_relation = None
        position_values: list[Any] = []
        position_cache_key = ("timeline-position", fingerprint, cursor_revision)
        months = None
        if position_supported and (position_summary or position_metadata or seek_position is not None):
            position_relation, position_values = _position_relation(connection, where, params,
                int(photo_collection_id) if kind == "photo_collection" else None, time_basis)
            if time_basis == "effective" and bucket == "all" and year is None:
                calendar_rows = _shared_calendar(catalog, connection, where, params, scope, revision_value,
                    build=(navigation_range and position_summary) or seek_position is not None)
                if calendar_rows is not None:
                    months = _calendar_months(calendar_rows)
        def memory_navigation_rows(position: list[int] | None, size: int, before: bool,
                                   inclusive: bool = False) -> list[dict[str, Any]]:
            result: list[dict[str, Any]] = []
            batches = 0
            while len(result) < size:
                batches += 1
                if batches > 8:
                    raise ApiError("MEMORY_NAVIGATION_BUSY", "回忆日期范围过于稀疏，请缩小范围后重试", status=503)
                cancelled = getattr(catalog, "_catalog_cancel_event", None)
                if cancelled is not None and cancelled.is_set():
                    from photo_search.api.memories import MemoriesCancelled
                    raise MemoriesCancelled()
                batch, boundary = _memory_timeline_rows(connection, where, params, today=today,
                    memory_type=memory_type, after=position, inclusive=inclusive,
                    size=size - len(result), before=before, effective=memory_effective)
                result.extend(batch)
                if boundary is None:
                    break
                next_position = [0, boundary, 0 if before else 9_223_372_036_854_775_807]
                if position == next_position:
                    raise ApiError("MEMORY_NAVIGATION_STALLED", "回忆日期定位暂未推进", status=503)
                position = next_position
                inclusive = False
            return result
        if navigation_range:
            if bucket in ("unknown", "pending"):
                oldest = newest = []
            else:
                dated_where = where + (" AND e.effective_time_sort IS NOT NULL" if time_basis == "effective" else "")
                dated_bucket = "capture" if time_basis == "capture" else bucket
                range_args = dict(time_basis=time_basis, bucket=dated_bucket, rules_match=rules_match,
                    inclusive=False, size=1, photo_collection_id=int(photo_collection_id) if kind == "photo_collection" else None,
                    photo_collection_member_count=(int(scope["photo_collection_member_count"]) if kind == "photo_collection" else None),
                    memory_only=memory_range, folder_scope=folder_scope, dated_only=True)
                if memory_type is not None:
                    newest = memory_navigation_rows(None, 1, False)
                    oldest = memory_navigation_rows(None, 1, True)
                else:
                    upper = [0, time_contract.MAX_SORT_KEY + 1, 0] if time_basis == "effective" else None
                    newest = _timeline_rows(connection, dated_where, params, after=upper, **range_args)
                    oldest = _timeline_rows(connection, dated_where, params, after=[0, -9_223_372_036_854_775_808,
                        0], before=True, **range_args)
            def range_date(rows: list[dict[str, Any]]) -> str | None:
                if not rows or int(rows[0]["timeline_rank"]) != 0:
                    return None
                key = int(rows[0]["timeline_sort"])
                if time_basis == "library":
                    return connection.execute("SELECT date(? / 1000.0, 'unixepoch', 'localtime')", (key,)).fetchone()[0]
                return _date_parts(key, "day")[0]
            position_extra: dict[str, Any] = {}
            if position_summary and position_relation is not None:
                if months is None:
                    months = _position_months(connection, position_relation, position_values, catalog, position_cache_key, time_basis)
                position_extra = {"position_months": months, "position_total": sum(x["count"] for x in months),
                                  "position_revision": str(cursor_revision)}
            return {"earliest": range_date(oldest), "latest": range_date(newest), **position_extra,
                "scope": binding_parameters, "catalog_filter_revision": revision_value,
                "read_version": fingerprint, "rules_version": rules,
                **({"place_revisions": scope["place_revisions"]} if kind == "place" else {})}
        reverse = before_cursor is not None or before_anchor is not None
        continuation = None
        target_status = None
        previous_rows: list[dict[str, Any]] = []
        previous_has_more = False
        target_rows: list[dict[str, Any]] = []
        if seek_position is not None and position_relation is not None:
            if months is None:
                months = _position_months(connection, position_relation, position_values, catalog, position_cache_key, time_basis)
            target_key = _position_target(connection, position_relation, position_values, seek_position, months,
                                          catalog, ("timeline-position-day", fingerprint, cursor_revision), time_basis)
            if target_key is None:
                raise ApiError("POSITION_OUT_OF_RANGE", "照片位置超出当前范围", status=409)
            target_rows = _timeline_rows(connection, where, params, time_basis=time_basis, bucket=bucket,
                rules_match=rules_match, after=[0, *target_key], inclusive=True, size=1,
                photo_collection_id=int(photo_collection_id) if kind == "photo_collection" else None,
                folder_scope=folder_scope, dated_only=True)
            if not target_rows or (int(target_rows[0]["timeline_sort"]), int(target_rows[0]["asset_id"])) != target_key:
                raise ApiError(CATALOG_FILTER_REVISION_STALE, "照片范围已变化，请重新定位", status=409)
        elif seek_date is not None:
            wanted, end_key = _navigation_date(connection, seek_date, time_basis)
            dated_where = where + (" AND e.effective_time_sort IS NOT NULL" if time_basis == "effective" else "")
            dated_bucket = "capture" if time_basis == "capture" else bucket
            boundary = [0, end_key, 0]
            candidate_args = dict(time_basis=time_basis, bucket=dated_bucket, rules_match=rules_match,
                after=boundary, inclusive=False, size=1,
                photo_collection_id=int(photo_collection_id) if kind == "photo_collection" else None,
                photo_collection_member_count=(int(scope["photo_collection_member_count"]) if kind == "photo_collection" else None),
                memory_only=memory_range, folder_scope=folder_scope, dated_only=True)
            if memory_type is not None:
                older = memory_navigation_rows(boundary, 1, False)
                newer = memory_navigation_rows(boundary, 1, True)
            else:
                older = _timeline_rows(connection, dated_where, params, **candidate_args)
                newer = _timeline_rows(connection, dated_where, params, before=True, **candidate_args)
            candidates = [row for row in older + newer if int(row["timeline_rank"]) == 0]
            def distance(row: dict[str, Any]) -> tuple[int, int, int]:
                if time_basis == "library":
                    day_text = connection.execute("SELECT date(? / 1000, 'unixepoch', 'localtime')", (row["timeline_sort"],)).fetchone()[0]
                else:
                    day_text = _date_parts(int(row["timeline_sort"]), "day")[0]
                candidate_day = date.fromisoformat(day_text)
                return abs((candidate_day - wanted).days), -int(row["timeline_sort"]), -int(row["asset_id"])
            if candidates:
                target_rows = [min(candidates, key=distance)]
                target_status = "found"
            else:
                target_status = "no_dated_assets"
        elif target_asset_id is not None:
            target_rows = _timeline_rows(connection, where + " AND a.asset_id=? AND EXISTS (SELECT 1 FROM file_locations valid_location WHERE valid_location.asset_id=a.asset_id AND valid_location.availability='PRESENT')", [*params, target_asset_id],
                time_basis=time_basis, bucket=bucket, rules_match=rules_match, after=None,
                inclusive=False, size=1, photo_collection_id=int(photo_collection_id) if kind == "photo_collection" else None,
                photo_collection_member_count=(int(scope["photo_collection_member_count"]) if kind == "photo_collection" else None),
                memory_only=memory_range)
        if target_asset_id is not None or seek_date is not None or seek_position is not None:
            if target_rows:
                target_status = "found"
                target = target_rows[0]
                after = [int(target["timeline_rank"]), int(target["timeline_sort"]), int(target["asset_id"])]
                previous_size = page_limit // 2
                previous_rows = (memory_navigation_rows(after, previous_size + 1, True) if memory_type is not None else
                    _timeline_rows(connection, where, params, time_basis=time_basis, bucket=bucket,
                        rules_match=rules_match, after=after, inclusive=False, size=previous_size + 1, before=True,
                        photo_collection_id=int(photo_collection_id) if kind == "photo_collection" else None,
                        photo_collection_member_count=(int(scope["photo_collection_member_count"]) if kind == "photo_collection" else None),
                        memory_only=memory_range, folder_scope=folder_scope))
                previous_has_more = len(previous_rows) > previous_size
                previous_rows = list(reversed(previous_rows[:previous_size]))
            elif target_asset_id is not None:
                valid = connection.execute("SELECT 1 FROM assets a WHERE a.asset_id=? AND a.state='ACTIVE' "
                    "AND EXISTS (SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id AND l.availability='PRESENT')",
                    (target_asset_id,)).fetchone()
                target_status = "excluded" if valid else "invalid"
        if seek_date is not None and not target_rows:
            rows = []
        elif memory_type is not None and seek_date is not None:
            rows = memory_navigation_rows(after, page_limit - len(previous_rows) + 1, False, True)
        elif memory_type is not None:
            rows, continuation = _memory_timeline_rows(connection, where, params, today=today, memory_type=memory_type,
                after=after, inclusive=anchor is not None or before_anchor is not None,
                size=page_limit + 1, before=reverse, effective=memory_effective)
        else:
            # A real upper range lets SQLite seek idx_effective_time_sort on
            # the first page too. Do not change the public cursor/position.
            page_after = after
            if (after is None and not reverse and time_basis == "effective" and kind == "all"
                    and bucket == "all" and year is None and media_type == "all" and not advanced
                    and effective_range is None and effective_catalog.video_migration_complete(connection)):
                page_after = [0, time_contract.MAX_SORT_KEY + 1, 0]
            rows = _timeline_rows(connection, where, params, time_basis=time_basis, bucket=bucket,
                                  rules_match=rules_match, after=page_after, inclusive=anchor is not None or before_anchor is not None or target_status == "found",
                                  size=page_limit - len(previous_rows) + 1, before=reverse,
                                  photo_collection_id=int(photo_collection_id) if kind == "photo_collection" else None,
                                  photo_collection_member_count=(int(scope["photo_collection_member_count"])
                                      if kind == "photo_collection" else None), memory_only=memory_range, folder_scope=folder_scope)
        forward_size = page_limit - len(previous_rows)
        page = previous_rows + list(rows[:forward_size])
        has_more = len(rows) > forward_size or continuation is not None
        if before_cursor is not None or before_anchor is not None:
            page.reverse()
        assets: list[dict[str, Any]] = []
        effective_views = (effective_catalog.published_views(connection, [int(row["asset_id"]) for row in page])
                           if time_basis == "effective" else {})
        # Capture mode can be used directly or as the temporary effective-time
        # fallback. Validate only the bounded video page, preserving photo rules.
        video_ids = [int(row["asset_id"]) for row in page if row["media_type"] == "video"] if time_basis == "capture" else []
        capture_videos = effective_catalog.video_display_context(connection, video_ids) if video_ids else {}
        page_ids = [int(row["asset_id"]) for row in page]
        location_summaries = location_summaries_by_asset(catalog, page_ids)
        card_facts: dict[int, dict[str, Any]] = {}
        if kind == "person":
            from photo_search.persons.albums import photo_page_faces

            card_facts = photo_page_faces(
                connection, asset_ids=page_ids, person_id=scope["person_id"], groups_only=True
            )
        elif kind == "collection":
            from photo_search.persons.collections import _collection_photo_faces

            card_facts = _collection_photo_faces(connection, scope["collection_id"], page_ids)
        elif kind == "place" and page_ids:
            from photo_search.places.event_locations import card_labels

            card_facts = {key: {"card_place": label}
                          for key, label in card_labels(catalog, data_root, page_ids).items()}
        if folder_scope is not None and page:
            marks = ",".join("?" for _ in page)
            predicate, values = location_predicate("l", *folder_scope)
            matching = connection.execute(
                "SELECT l.asset_id,l.source_id,s.display_name,l.relative_path,l.availability FROM file_locations l "
                "JOIN source_roots s ON s.source_id=l.source_id WHERE " + predicate +
                f" AND l.asset_id IN ({marks}) ORDER BY l.location_id", [*values, *[row["asset_id"] for row in page]]).fetchall()
            selected = {}
            for item in matching:
                selected.setdefault(int(item["asset_id"]), {"source_id": int(item["source_id"]),
                    "source_display_name": str(item["display_name"]), "relative_path": str(item["relative_path"]),
                    "availability": str(item["availability"])})
            for asset_id, item in selected.items():
                location_summaries[asset_id]["current_location"] = item
        for row in page:
            asset_id = int(row["asset_id"])
            source = None if row["time_source"] is None or not rules_match else str(row["time_source"])
            sort_value = None if row["sort_value"] is None else int(row["sort_value"])
            is_capture = time_basis == "capture" and rules_match and source in CAPTURE_SOURCES
            video_untrusted = asset_id in capture_videos and capture_videos[asset_id] is None
            video_pending = False
            if video_untrusted:
                # Missing or invalid container facts cannot be presented as capture.
                is_capture = False
                video_pending = (int(row["timeline_rank"]) != 1)
                if video_pending:
                    source = None
            state = ("capture" if is_capture else "unknown" if rules_match and source in UNKNOWN_SOURCES else "pending") if time_basis == "capture" else "library"
            if video_untrusted and not video_pending:
                state = "unknown"
            if time_basis == "library":
                try:
                    day_key = _library_day(int(row["created_at"]))
                    display_time = datetime.fromtimestamp(int(row["created_at"]) / 1000).astimezone().isoformat(timespec="milliseconds")
                except (OSError, OverflowError, ValueError):
                    display_time = connection.execute("SELECT strftime('%Y-%m-%dT%H:%M:%f', ? / 1000.0, 'unixepoch', 'localtime')",
                        (int(row["created_at"]),)).fetchone()[0]
                    day_key = display_time[:10] if display_time else None
                sort_value = int(row["created_at"])
            elif time_basis == "effective":
                view = effective_views.get(asset_id)
                state = ("pending" if view is None or view["state"] == "PENDING" else
                         "capture" if source == "CAPTURE" else "estimated" if source in ("FILE_CREATION", "FILE_MTIME") else "unknown")
                if sort_value is not None:
                    day_key, _ = _date_parts(sort_value, group_by)
                    display_time = time_contract.normalize_bound(sort_value)
                else:
                    day_key, display_time = None, None
            elif is_capture and sort_value is not None:
                day_key, _ = _date_parts(sort_value, group_by)
                display_time = time_contract.normalize_bound(sort_value)
                offset = row["timezone_offset"]
                # Video sort keys are Beijing civil time; the recorded offset is
                # original metadata and must not be attached to this converted value.
                if offset is not None and source != "VIDEO_CONTAINER":
                    minutes = int(offset)
                    sign = "+" if minutes >= 0 else "-"
                    hours, rest = divmod(abs(minutes), 60)
                    display_time += f"{sign}{hours:02d}:{rest:02d}"
            else:
                day_key = None
                display_time = None
                sort_value = int(row["created_at"])
            group_key = None if day_key is None else {"day": day_key, "month": day_key[:7], "year": day_key[:4]}[group_by]
            relative_path = str(row["relative_path"] or "")
            filename = ntpath.basename(relative_path.replace("/", "\\")) if relative_path else ""
            root_path = str(row["root_path"] or "")
            full_path = ntpath.normpath(ntpath.join(root_path, relative_path)) if root_path and relative_path else ""
            directory_path = ntpath.dirname(full_path) + "\\" if full_path else ""
            item_position = [int(row["timeline_rank"]), int(row["timeline_sort"]), asset_id]
            assets.append({
                "asset_id": asset_id,
                **location_summaries[asset_id],
                **card_facts.get(asset_id, {}),
                "media_type": "photo" if memory_type is not None or memory_range else row["media_type"],
                "duration_ms": None if memory_type is not None or memory_range else row["duration_ms"],
                "thumbnail_url": (f"/api/v1/storage/library-retention/assets/{asset_id}/cached-thumbnail"
                                  if kind == "tag" or album_tag_key is not None else f"/api/v1/assets/{asset_id}/thumbnail"),
                "filename": filename,
                "directory_path": directory_path,
                "display_time": display_time,
                "time_basis": time_basis,
                "time_source": source if time_basis in ("capture", "effective") else "LIBRARY_ADDED",
                "time_confidence": None if video_pending or row["time_confidence"] is None or not rules_match else str(row["time_confidence"]),
                "time_label": ({"capture": "拍摄时间", "estimated": "推定时间", "unknown": "时间未知", "pending": "时间待处理"}[state]
                               if time_basis == "effective" else "时间待处理" if video_pending else
                               "时间未知" if video_untrusted else time_contract.label_for(source) if source else
                               ("日期待就绪" if time_basis == "capture" else "加入图库时间")),
                "date_state": state,
                "group_key": group_key,
                "created_at": int(row["created_at"]),
                "anchor": _encode_cursor(fingerprint, cursor_revision, item_position),
            })
        next_cursor = None
        if len(rows) > forward_size and page:
            last = page[0] if before_cursor is not None or before_anchor is not None else page[-1]
            next_cursor = _encode_cursor(fingerprint, cursor_revision, [int(last["timeline_rank"]), int(last["timeline_sort"]), int(last["asset_id"])])
        elif continuation is not None:
            next_cursor = _encode_cursor(fingerprint, cursor_revision,
                [0, continuation, 0 if reverse else 9_223_372_036_854_775_807])
        previous_cursor = (next_cursor if before_cursor is not None or before_anchor is not None else
            _encode_cursor(fingerprint, cursor_revision, [int(page[0]["timeline_rank"]), int(page[0]["timeline_sort"]), int(page[0]["asset_id"])])
            if previous_has_more and page else None)
        position_extra = {}
        if position_relation is not None and (position_metadata or seek_position is not None):
            total = (sum(month["count"] for month in months) if months is not None else
                     int(connection.execute(f"SELECT count(*) {position_relation}", position_values).fetchone()[0]))
            dated = [row for row in page if int(row["timeline_rank"]) == 0]
            start = None
            if dated:
                first = dated[0]
                opening_first = (seek_position is None and target_asset_id is None and seek_date is None and
                                 after is None and not reverse)
                start = (0 if opening_first else seek_position - len(previous_rows) if seek_position is not None else
                    _dated_start(connection, position_relation, position_values, first, months))
            position_extra = {"position_start": start, "position_count": len(dated), "position_total": total,
                              "position_revision": str(cursor_revision)}
        return {
            "assets": assets, "limit": page_limit, "next_cursor": next_cursor if before_cursor is None and before_anchor is None else None,
            "previous_cursor": previous_cursor,
            **({"target_asset_id": target_asset_id, "target_status": target_status} if target_asset_id is not None else {}),
            **({"seek_date": seek_date, "target_status": target_status,
                "seek_asset_id": int(target_rows[0]["asset_id"]) if target_rows else None} if seek_date is not None else {}),
            **({"seek_position": seek_position, "target_status": target_status,
                "seek_asset_id": int(target_rows[0]["asset_id"]) if target_rows else None} if seek_position is not None else {}),
            **position_extra,
            "has_more": has_more, "scope": binding_parameters,
            "catalog_filter_revision": revision_value, "rules_version": rules,
            "rules_version_matches": rules_match, "read_version": fingerprint,
            **({"time_organizing": not effective_ready} if requested_basis == "effective" else {}),
            "calendar_timezone": "library-fixed" if time_basis == "effective" else "system-local",
            **({"place_revisions": scope["place_revisions"]} if kind == "place" else {}),
        }


def timeline_periods(catalog: Any, *, kind: str = "all", source_id: int | None = None,
                     person_id: int | None = None, collection_id: int | None = None,
                     photo_collection_id: int | None = None, photo_collection_instance: str | None = None,
                     photo_collection_revision: int | None = None,
                     place_kind: str | None = None, place_key: str | None = None,
                     tag_key: str | None = None, album_tag_key: str | None = None, tag_cache: Any = None,
                     data_root: Any = None,
                     time_basis: str = "capture", year: int | None = None,
                     media_type: str = "all", capture_from: str | None = None,
                     capture_to_exclusive: str | None = None, effective_from: str | None = None,
                     effective_to_exclusive: str | None = None, video_codec: str = "all",
                     duration_min_ms: int | None = None, duration_max_ms: int | None = None,
                     resolution: str = "all", memory_range: bool = False,
                     directory_path: str | None = None, include_descendants: bool = False) -> dict[str, Any]:
    """Exact scoped date facets and mutually exclusive capture-time readiness counts."""
    if time_basis not in BASES:
        raise _fail("time_basis must be capture or library", field="time_basis")
    if year is not None and not 1 <= int(year) <= 9999:
        raise _fail("year is outside 0001..9999", field="year")
    capture = time_contract.parse_capture_range(capture_from, capture_to_exclusive)
    effective_range = time_contract.parse_capture_range(effective_from, effective_to_exclusive)
    if effective_range is not None and time_basis != "effective":
        raise _fail("effective range requires effective time", field="effective_from")
    if memory_range and (kind not in ("all", "source") or
                         not ((time_basis == "capture" and capture is not None) or
                              (time_basis == "effective" and effective_range is not None))):
        raise _fail("memory range requires a photo capture range", field="memory_range")
    advanced = capture is not None or video_codec != "all" or duration_min_ms is not None or duration_max_ms is not None or resolution != "all"
    if advanced and kind not in ("all", "source"):
        raise _fail("advanced filters require all or source scope", field="kind")
    if capture is not None and time_basis not in ("capture", "effective"):
        raise _fail("capture range requires capture time", field="capture_from")
    tag_before = tag_cache.before_snapshot() if tag_cache else None
    with catalog.read_snapshot() as connection:
        base, params, scope = _scope(catalog, kind, source_id, person_id, collection_id,
                                     photo_collection_id, photo_collection_instance, photo_collection_revision,
                                     place_kind, place_key, data_root, media_type=media_type,
                                     video_codec=video_codec, duration_min_ms=duration_min_ms,
                                     duration_max_ms=duration_max_ms, resolution=resolution,
                                     directory_path=directory_path, include_descendants=include_descendants, tag_key=tag_key,
                                     album_tag_key=album_tag_key, tag_cache=tag_cache, tag_before=tag_before)
        if memory_range:
            from photo_search.api import memories
            memories._check_trusted(connection)
            base, params = _memory_eligibility(base, params)
            if time_basis == "capture":
                base += " AND m.time_source IN ('EXIF_ORIGINAL','EXIF_DIGITIZED')"
            scope.update(memory_range=True)
        revision_value = revision.read_filter_revision(connection)
        rules = time_read.rules_version(connection)
        rules_match = rules == time_contract.RULES_VERSION
        if time_basis == "effective" and effective_catalog.is_ready(connection):
            if effective_range is not None:
                if effective_range.from_key is not None:
                    base += " AND e.effective_time_sort>=?"
                    params.append(effective_range.from_key)
                if effective_range.to_key is not None:
                    base += " AND e.effective_time_sort<?"
                    params.append(effective_range.to_key)
                scope.update(effective_from=effective_range.from_text, effective_to_exclusive=effective_range.to_text)
            if capture is not None:
                strict, strict_params = time_read.capture_predicate(connection, capture, alias="a")
                base += " AND (" + strict + ")"
                params.extend(strict_params)
                scope.update(capture_from=capture.from_text, capture_to_exclusive=capture.to_text)
            return _effective_timeline_periods(catalog, connection, base, params, scope=scope, kind=kind,
                                               year=year, revision_value=revision_value, rules=rules)
        organizing = time_basis == "effective"
        if organizing:
            time_basis = "capture"
            if effective_range is not None and capture is None:
                capture = effective_range
        time_read.install_video_time_validator(connection)
        trusted_sql = "m.time_source IN ('EXIF_ORIGINAL','EXIF_DIGITIZED','VIDEO_CONTAINER') AND m.taken_at_sort IS NOT NULL"
        rank_sql = (f"CASE WHEN {trusted_sql} THEN 0 WHEN m.time_source IN ('EXIF_ROOT','FILE_MTIME') "
                    "THEN 1 ELSE 2 END") if rules_match else "2"
        period_params: list[Any] = []
        if time_basis == "capture" and rules_match:
            day_offset = "CAST(m.taken_at_sort / 86400000 AS INTEGER)"
            civil = "date('0001-01-01', '+' || " + day_offset + " || ' days')"
            if year is None:
                period_sql = f"CASE WHEN {trusted_sql} THEN strftime('%Y', {civil}) END"
            else:
                low = (date(int(year), 1, 1) - date(1, 1, 1)).days * 86_400_000
                high = ((date(int(year) + 1, 1, 1) - date(1, 1, 1)).days * 86_400_000
                        if int(year) < 9999 else 315_537_897_600_000)
                period_sql = (f"CASE WHEN {trusted_sql} AND m.taken_at_sort>=? AND m.taken_at_sort<? "
                              f"THEN strftime('%m', {civil}) END")
                period_params = [low, high]
        elif time_basis == "capture":
            period_sql = "NULL"
        elif year is None:
            period_sql = "strftime('%Y', a.created_at / 1000, 'unixepoch', 'localtime')"
        else:
            period_sql = ("CASE WHEN strftime('%Y', a.created_at / 1000, 'unixepoch', 'localtime')=? "
                          "THEN strftime('%m', a.created_at / 1000, 'unixepoch', 'localtime') END")
            period_params = [f"{int(year):04d}"]
        # Counts and requested date facets share exactly one qualified membership scan.
        # NULL periods retain other years and untrusted rows in the global readiness counts.
        source_params: list[Any] = []
        if directory_path is not None:
            folder_condition, source_params = location_predicate("summary_location", int(source_id),
                scope["directory_path"], include_descendants)
            source = ("(SELECT DISTINCT summary_location.asset_id FROM file_locations AS summary_location "
                      "INDEXED BY sqlite_autoindex_file_locations_1 WHERE " + folder_condition + ") AS folder_members "
                      "JOIN assets AS a ON a.asset_id=folder_members.asset_id "
                      "LEFT JOIN asset_metadata AS m ON m.asset_id=a.asset_id")
            member_filter = ""
            member_params: list[Any] = []
        elif kind == "photo_collection":
            source = "photo_collection_members AS pcm JOIN assets AS a ON a.asset_id=pcm.asset_id LEFT JOIN asset_metadata AS m ON m.asset_id=a.asset_id"
            member_filter = " AND pcm.collection_id=?"
            member_params = [int(photo_collection_id)]
        else:
            source = ("asset_metadata AS m INDEXED BY idx_asset_metadata_capture CROSS JOIN assets AS a ON a.asset_id=m.asset_id"
                      if memory_range else "assets AS a LEFT JOIN asset_metadata AS m ON m.asset_id=a.asset_id")
            member_filter = ""
            member_params = []
        source += (" LEFT JOIN asset_video_metadata AS v ON v.asset_id=a.asset_id "
                   "AND v.input_revision=a.sha256 AND v.probe_status IN ('READY','UNSUPPORTED')")
        valid_video = "v.time_source='VIDEO_CONTAINER' AND timeline_video_time_valid(v.capture_time_raw,v.capture_time_sort,v.timezone_offset)"
        processed_video = ("v.time_source IN ('EXIF_ROOT','FILE_MTIME') AND EXISTS "
                           "(SELECT 1 FROM asset_effective_times ev WHERE ev.asset_id=v.asset_id)"
                           if effective_catalog.is_ready(connection) else "0")
        video_source = f"CASE WHEN {valid_video} OR ({processed_video}) THEN v.time_source END"
        unprobed_video = effective_catalog.video_asset_sql("a")
        effective_source = ("m.time_source" if memory_range else
                            f"(CASE WHEN v.asset_id IS NOT NULL THEN {video_source} WHEN {unprobed_video} THEN NULL ELSE m.time_source END)")
        effective_sort = ("m.taken_at_sort" if memory_range else
                          f"(CASE WHEN v.asset_id IS NOT NULL THEN CASE WHEN {valid_video} THEN v.capture_time_sort END WHEN {unprobed_video} THEN NULL ELSE m.taken_at_sort END)")
        if capture is not None:
            scope.update(capture_from=capture.from_text, capture_to_exclusive=capture.to_text)
            base, params = _capture_filter(base, params, capture, rules_match)
            base = base.replace("m.time_source", effective_source).replace("m.taken_at_sort", effective_sort)
        rank_sql = rank_sql.replace("m.time_source", effective_source).replace("m.taken_at_sort", effective_sort)
        period_sql = period_sql.replace("m.time_source", effective_source).replace("m.taken_at_sort", effective_sort)
        cancelled = getattr(catalog, "_catalog_cancel_event", None)
        timed_out = False
        deadline = time.perf_counter() + 0.075
        def stop_memory_summary() -> int:
            nonlocal timed_out
            timed_out = time.perf_counter() >= deadline
            return int(timed_out or (cancelled is not None and cancelled.is_set()))
        if memory_range:
            connection.set_progress_handler(stop_memory_summary, 1000)
        try:
            rows = connection.execute(
                f"SELECT {rank_sql} AS date_rank,{period_sql} AS period,COUNT(*) AS count "
                f"FROM {source} WHERE ({base}){member_filter} GROUP BY date_rank,period",
                (*period_params, *source_params, *params, *member_params)
            ).fetchall()
        except sqlite3.OperationalError as error:
            if memory_range and timed_out:
                raise ApiError("MEMORIES_QUERY_BUDGET", "回忆日期摘要繁忙，请重试", status=503) from error
            raise
        finally:
            if memory_range:
                connection.set_progress_handler((lambda: int(cancelled.is_set())) if cancelled is not None else None, 10000)

        totals = [0, 0, 0]
        periods: dict[int, int] = {}
        for row in rows:
            count = int(row["count"])
            totals[int(row["date_rank"])] += count
            if row["period"] is not None:
                key = int(row["period"])
                periods[key] = periods.get(key, 0) + count
        trusted, unknown, pending = totals
        base_count = sum(totals)
        entries = [{"year" if year is None else "month": key, "count": periods[key]}
                   for key in sorted(periods, reverse=True)]
        years, months = (entries, []) if year is None else ([], entries)
        return {
            "scope": {"kind": kind, **scope}, "time_basis": time_basis,
            "calendar_timezone": "system-local", "years": years, "months": months,
            "counts": {"effective_total": base_count, "trusted": trusted,
                       "unknown": unknown, "pending": pending},
            "counts_conserve": base_count == trusted + unknown + pending,
            "catalog_filter_revision": revision_value, "rules_version": rules,
            "rules_version_matches": rules_match,
            **({"time_organizing": True} if organizing else {}),
            **({"place_revisions": scope["place_revisions"]} if kind == "place" else {}),
        }


def _effective_period_rows(connection: Any, base: str, params: list[Any], year: int | None) -> list[Any]:
    day = "date('0001-01-01', '+' || CAST(e.effective_time_sort / 86400000 AS INTEGER) || ' days')"
    if year is None:
        period = f"strftime('%Y', {day})"
        period_params: list[Any] = []
    else:
        low = time_contract.civil_key(int(year), 1, 1)
        high = time_contract.civil_key(int(year) + 1, 1, 1) if year < 9999 else time_contract.MAX_SORT_KEY + 1
        period = f"CASE WHEN e.effective_time_sort>=? AND e.effective_time_sort<? THEN strftime('%m', {day}) END"
        period_params = [low, high]
    relation = effective_catalog.published_relation(connection)
    processed = "EXISTS(SELECT 1 FROM asset_media_time_facts tm WHERE tm.asset_id=a.asset_id)"
    if not effective_catalog.video_migration_complete(connection):
        processed = "(e.video_pending=0 AND " + processed + ")"
    return connection.execute(
        "SELECT e.effective_time_source AS source,"
        f"CASE WHEN e.effective_time_source='UNKNOWN' THEN {processed} ELSE 1 END AS processed,"
        f"{period} AS period, COUNT(*) AS count "
        f"FROM assets a JOIN {relation} ON e.asset_id=a.asset_id "
        f"WHERE {base} GROUP BY source,processed,period", (*period_params, *params),
    ).fetchall()


def _effective_timeline_periods(catalog: Any, connection: Any, base: str, params: list[Any], *,
                                scope: dict[str, Any], kind: str, year: int | None,
                                revision_value: int, rules: int | None) -> dict[str, Any]:
    calendar_rows = (_shared_calendar(catalog, connection, base, params, scope, revision_value, build=year is None)
                     if effective_catalog.video_migration_complete(connection) else None)
    rows = (calendar_rows if calendar_rows is not None else
            _effective_period_rows(connection, base, params, year))
    counts = {"trusted": 0, "estimated": 0, "unknown": 0, "pending": 0}
    periods: dict[int, int] = {}
    for row in rows:
        source, processed, key, count = tuple(row)
        category = ("trusted" if source == "CAPTURE" else "estimated" if source in ("FILE_CREATION", "FILE_MTIME")
                    else "unknown" if processed else "pending")
        counts[category] += int(count)
        if key is not None:
            if calendar_rows is not None:
                if year is not None and int(key[:4]) != year:
                    continue
                key = key[:4] if year is None else key[5:]
            periods[int(key)] = periods.get(int(key), 0) + int(count)
    entries = [{"year" if year is None else "month": key, "count": periods[key]}
               for key in sorted(periods, reverse=True)]
    total = sum(counts.values())
    return {"scope": {"kind": kind, **scope}, "time_basis": "effective", "calendar_timezone": "library-fixed",
            "years": entries if year is None else [], "months": [] if year is None else entries,
            "counts": {"effective_total": total, **counts}, "counts_conserve": True,
            "catalog_filter_revision": revision_value, "rules_version": rules,
            "rules_version_matches": True, "time_organizing": False,
            **({"place_revisions": scope["place_revisions"]} if kind == "place" else {})}


__all__ = ["album_tags", "timeline_page", "timeline_periods"]
