"""Persistent user favorites for complete photo assets."""

from __future__ import annotations

import base64
import binascii
import heapq
import sqlite3
from datetime import date
from typing import Any

from photo_search.api.errors import FAVORITES_REVISION_STALE, ApiError
from photo_search.api.queries import (
    locations_by_asset,
    summarize_asset,
    summarize_registered_locations,
)
from photo_search.catalog.errors import ASSET_NOT_FOUND, CATALOG_UNREADABLE, CatalogError
from photo_search.catalog.video import media_asset_sql
from photo_search.taken_time import effective_catalog

CURSOR_PREFIX = "fav1"
DEFAULT_LIMIT = 50
MAX_LIMIT = 50
MAX_STATE_IDS = 100
SQLITE_INT64_MAX = (1 << 63) - 1


def _revision(connection: sqlite3.Connection) -> int:
    row = connection.execute("SELECT value FROM metadata WHERE key='favorites_revision'").fetchone()
    if row is None:
        raise CatalogError(CATALOG_UNREADABLE, "favorites revision metadata is missing")
    try:
        revision = int(row[0])
    except (TypeError, ValueError) as error:
        raise CatalogError(CATALOG_UNREADABLE, "favorites revision metadata is invalid") from error
    if revision < 0:
        raise CatalogError(CATALOG_UNREADABLE, "favorites revision metadata is invalid")
    return revision


def _encode_cursor(order: str, position: tuple[int, ...], revision: int, catalog_revision: int) -> str:
    prefix = "fav2" if order == "effective_desc" else CURSOR_PREFIX
    raw = ":".join((prefix, order, *(str(value) for value in position), str(revision), str(catalog_revision))).encode("ascii")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str | None) -> tuple[str, tuple[int, ...], int, int] | None:
    if cursor is None or not str(cursor).strip():
        return None
    try:
        raw = base64.urlsafe_b64decode(str(cursor) + "=" * (-len(str(cursor)) % 4)).decode("ascii")
        parts = raw.split(":")
        if (len(parts) < 2 or parts[1] not in ("recent", "capture_desc", "effective_desc")
                or parts[0] != ("fav2" if parts[1] == "effective_desc" else CURSOR_PREFIX)):
            raise ValueError("invalid cursor mode")
        order = parts[1]
        width = 2 if order == "recent" else 3
        if len(parts) != 2 + width + 2:
            raise ValueError("invalid cursor shape")
        position = tuple(int(value) for value in parts[2:2 + width])
        revision, catalog_revision = int(parts[-2]), int(parts[-1])
    except (ValueError, UnicodeDecodeError, binascii.Error) as error:
        raise ApiError("INVALID_CURSOR", "the favorites cursor is not valid", status=422) from error
    values = (*position, revision, catalog_revision)
    if min(values) < 0 or max(values) > SQLITE_INT64_MAX or position[-1] < 1:
        raise ApiError("INVALID_CURSOR", "the favorites cursor is not valid", status=422)
    if order in ("capture_desc", "effective_desc") and position[0] not in (0, 1):
        raise ApiError("INVALID_CURSOR", "the favorites cursor is not valid", status=422)
    return order, position, revision, catalog_revision


_TRUSTED_CAPTURE_SQL = (
    "((CASE WHEN v.asset_id IS NOT NULL THEN v.time_source ELSE m.time_source END) "
    "IN ('EXIF_ORIGINAL','EXIF_DIGITIZED','VIDEO_CONTAINER') AND "
    "(CASE WHEN v.asset_id IS NOT NULL THEN v.capture_time_sort ELSE m.taken_at_sort END) IS NOT NULL)"
)


def _capture_known_query(
    source: str,
    *,
    photo_sql: str,
    photo_params: list[int],
    limit: int,
    after: tuple[int, int] | None,
    reverse: bool = False,
    inclusive: bool = False,
) -> tuple[str, tuple[Any, ...]]:
    if source == "VIDEO_CONTAINER":
        conditions = ["v.time_source=?", "v.capture_time_sort IS NOT NULL", "v.input_revision=a.sha256",
                      "v.probe_status IN ('READY','UNSUPPORTED')", "a.state='ACTIVE'", photo_sql]
        params: list[Any] = [source, *photo_params]
        if after is not None:
            operator = (">=" if inclusive else ">") if reverse else ("<=" if inclusive else "<")
            conditions.append(f"(v.capture_time_sort,v.asset_id) {operator} (?,?)")
            params.extend(after)
        sql = ("SELECT f.asset_id,f.added_at_ms,a.sha256,a.byte_size,a.created_at,"
               "v.capture_time_sort AS capture_sort "
               "FROM asset_video_metadata AS v INDEXED BY idx_video_capture "
               "CROSS JOIN asset_favorites AS f ON f.asset_id=v.asset_id "
               "CROSS JOIN assets AS a ON a.asset_id=f.asset_id WHERE "
               + " AND ".join(conditions)
               + (" ORDER BY v.capture_time_sort ASC,v.asset_id ASC LIMIT ?" if reverse else
                  " ORDER BY v.capture_time_sort DESC,v.asset_id DESC LIMIT ?"))
        return sql, (*params, limit)
    conditions = [
        "NOT EXISTS (SELECT 1 FROM asset_video_metadata v WHERE v.asset_id=a.asset_id "
        "AND v.input_revision=a.sha256 AND v.probe_status IN ('READY','UNSUPPORTED'))",
        "m.time_source=?",
        "m.taken_at_sort IS NOT NULL",
        "a.state='ACTIVE'",
        photo_sql,
    ]
    params: list[Any] = [source, *photo_params]
    if after is not None:
        operator = (">=" if inclusive else ">") if reverse else ("<=" if inclusive else "<")
        conditions.append(f"(m.taken_at_sort,m.asset_id) {operator} (?,?)")
        params.extend(after)
    sql = (
        "SELECT f.asset_id,f.added_at_ms,a.sha256,a.byte_size,a.created_at,"
        "m.taken_at_sort AS capture_sort "
        "FROM asset_metadata AS m INDEXED BY idx_asset_metadata_capture "
        "CROSS JOIN asset_favorites AS f ON f.asset_id=m.asset_id "
        "CROSS JOIN assets AS a ON a.asset_id=f.asset_id WHERE "
        + " AND ".join(conditions)
        + (" ORDER BY m.taken_at_sort ASC,m.asset_id ASC LIMIT ?" if reverse else
           " ORDER BY m.taken_at_sort DESC,m.asset_id DESC LIMIT ?")
    )
    return sql, (*params, limit)


def _capture_unknown_query(
    *,
    photo_sql: str,
    photo_params: list[int],
    limit: int,
    after_asset_id: int | None,
    reverse: bool = False,
    inclusive: bool = False,
) -> tuple[str, tuple[Any, ...]]:
    conditions = [
        "a.state='ACTIVE'",
        f"NOT {_TRUSTED_CAPTURE_SQL}",
        photo_sql,
    ]
    params: list[Any] = list(photo_params)
    if after_asset_id is not None:
        operator = (">=" if inclusive else ">") if reverse else ("<=" if inclusive else "<")
        conditions.append(f"f.asset_id {operator} ?")
        params.append(after_asset_id)
    sql = (
        "SELECT f.asset_id,f.added_at_ms,a.sha256,a.byte_size,a.created_at,"
        "NULL AS capture_sort FROM asset_favorites AS f NOT INDEXED "
        "CROSS JOIN assets AS a ON a.asset_id=f.asset_id "
        "LEFT JOIN asset_metadata AS m ON m.asset_id=f.asset_id "
        "LEFT JOIN asset_video_metadata AS v ON v.asset_id=a.asset_id AND v.input_revision=a.sha256 "
        "AND v.probe_status IN ('READY','UNSUPPORTED') WHERE "
        + " AND ".join(conditions)
        + (" ORDER BY f.asset_id ASC LIMIT ?" if reverse else " ORDER BY f.asset_id DESC LIMIT ?")
    )
    return sql, (*params, limit)


def _capture_favorite_rows(
    connection: sqlite3.Connection,
    *,
    page_limit: int,
    photo_sql: str,
    photo_params: list[int],
    position: tuple[int, ...] | None,
    inclusive: bool = False,
) -> list[sqlite3.Row]:
    """Read an ordered page from indexed EXIF streams, then the unknown-time tail."""
    known_cursor = position is None or position[0] == 1
    known_rows: list[sqlite3.Row] = []
    if known_cursor:
        after = None if position is None else (position[1], position[2])
        streams = []
        for source in ("EXIF_ORIGINAL", "EXIF_DIGITIZED", "VIDEO_CONTAINER"):
            sql, params = _capture_known_query(
                source,
                photo_sql=photo_sql,
                photo_params=photo_params,
                limit=page_limit + 1,
                after=after, inclusive=inclusive,
            )
            streams.append(connection.execute(sql, params).fetchall())
        known_rows = list(
            heapq.merge(
                *streams,
                key=lambda row: (-int(row["capture_sort"]), -int(row["asset_id"])),
            )
        )[: page_limit + 1]
        if len(known_rows) > page_limit:
            return known_rows

    unknown_after = None if position is None or known_cursor else position[2]
    unknown_limit = page_limit + 1 - len(known_rows)
    sql, params = _capture_unknown_query(
        photo_sql=photo_sql,
        photo_params=photo_params,
        limit=unknown_limit,
        after_asset_id=unknown_after, inclusive=inclusive,
    )
    unknown_rows = connection.execute(sql, params).fetchall()
    return known_rows + unknown_rows


def _capture_favorite_rows_reverse(
    connection: sqlite3.Connection, *, page_limit: int, photo_sql: str, photo_params: list[int],
    position: tuple[int, ...], inclusive: bool,
) -> list[sqlite3.Row]:
    """Read the nearest preceding rows, in reverse order, without offset scans."""
    unknown_rows: list[sqlite3.Row] = []
    if position[0] == 0:
        sql, params = _capture_unknown_query(photo_sql=photo_sql, photo_params=photo_params,
            limit=page_limit + 1, after_asset_id=position[2], reverse=True, inclusive=inclusive)
        unknown_rows = connection.execute(sql, params).fetchall()
        if len(unknown_rows) > page_limit:
            return unknown_rows
    remaining = page_limit + 1 - len(unknown_rows)
    after = (position[1], position[2]) if position[0] == 1 else None
    streams = []
    for source in ("EXIF_ORIGINAL", "EXIF_DIGITIZED", "VIDEO_CONTAINER"):
        sql, params = _capture_known_query(source, photo_sql=photo_sql, photo_params=photo_params,
            limit=remaining, after=after, reverse=True, inclusive=inclusive)
        streams.append(connection.execute(sql, params).fetchall())
    known_rows = list(heapq.merge(*streams,
        key=lambda row: (int(row["capture_sort"]), int(row["asset_id"]))))[:remaining]
    return unknown_rows + known_rows


def _effective_favorite_rows(connection: sqlite3.Connection, *, page_limit: int,
                             photo_sql: str, photo_params: list[int], position: tuple[int, ...] | None,
                             reverse: bool, inclusive: bool) -> list[sqlite3.Row]:
    """Page the complete favorites membership by published effective time."""
    result: list[sqlite3.Row] = []
    for known in ((0, 1) if reverse else (1, 0)):
        if position is not None and (known < position[0] if reverse else known > position[0]):
            continue
        terms = ["a.state='ACTIVE'", photo_sql, "e.effective_time_sort IS NOT NULL" if known else
                 "e.effective_time_sort IS NULL"]
        params: list[Any] = list(photo_params)
        if position is not None and known == position[0]:
            operator = (">=" if inclusive else ">") if reverse else ("<=" if inclusive else "<")
            if known:
                terms.append(f"(e.effective_time_sort,e.asset_id) {operator} (?,?)")
                params.extend(position[1:])
            else:
                terms.append(f"e.asset_id {operator} ?")
                params.append(position[2])
        direction = "ASC" if reverse else "DESC"
        sort = f"e.effective_time_sort {direction},e.asset_id {direction}" if known else f"e.asset_id {direction}"
        result.extend(connection.execute(
            "SELECT f.asset_id,f.added_at_ms,a.sha256,a.byte_size,a.created_at,"
            "e.effective_time_sort AS capture_sort FROM " + effective_catalog.published_relation(connection) + " "
            "JOIN asset_favorites f ON f.asset_id=e.asset_id JOIN assets a ON a.asset_id=e.asset_id WHERE "
            + " AND ".join(f"({term})" for term in terms) + f" ORDER BY {sort} LIMIT ?",
            (*params, page_limit + 1 - len(result)),
        ).fetchall())
        if len(result) > page_limit:
            break
    return result


def list_favorites(catalog: Any, cache: Any, *, limit: int = DEFAULT_LIMIT, cursor: str | None = None,
                   order: str = "recent", before_cursor: str | None = None,
                   anchor: str | None = None, before_anchor: str | None = None,
                   seek_date: str | None = None, navigation_range: bool = False,
                   position_summary: bool = False, position_metadata: bool = False,
                   seek_position: int | None = None, position_revision: str | None = None) -> dict[str, Any]:
    if order not in ("recent", "capture_desc", "effective_desc"):
        raise ApiError("VALIDATION_ERROR", "unsupported favorites order", status=422)
    page_limit = max(1, min(int(limit), MAX_LIMIT))
    supplied = [value for value in (cursor, before_cursor, anchor, before_anchor) if value is not None]
    if len(supplied) > 1 or (supplied and not supplied[0].strip()):
        raise ApiError("INVALID_CURSOR", "the favorites cursor is not valid", status=422)
    if (seek_date is not None or navigation_range) and (supplied or (seek_date is not None and navigation_range)):
        raise ApiError("VALIDATION_ERROR", "日期导航不能与分页位置同时使用", status=422)
    if seek_position is not None and (seek_position < 0 or supplied or seek_date is not None or navigation_range or not position_revision):
        raise ApiError("VALIDATION_ERROR", "照片位置参数无效", status=422)
    backwards = before_cursor is not None or before_anchor is not None
    inclusive = anchor is not None or before_anchor is not None
    position = _decode_cursor(supplied[0] if supplied else None)
    with catalog.read_snapshot() as connection:
        revision = _revision(connection)
        from photo_search.places.revision import read_filter_revision

        catalog_revision = read_filter_revision(connection)
        if position is not None and (position[0] != order or position[2] != revision
                                     or position[3] != catalog_revision):
            raise ApiError(FAVORITES_REVISION_STALE, "收藏或排序依据已变化，请刷新后从第一页重新读取。", status=409)
        photo_sql, photo_params = media_asset_sql(asset_alias="a")
        effective_ready = order == "effective_desc" and effective_catalog.is_ready(connection)
        position_supported = order == "recent" or (effective_ready and effective_catalog.video_migration_complete(connection))
        position_key = f"{order}:{revision}:{catalog_revision}"
        position_basis = "library" if order == "recent" else "effective"
        if seek_position is not None and (not position_supported or position_revision != position_key):
            raise ApiError(FAVORITES_REVISION_STALE, "收藏或排序依据已变化，请刷新后重新定位。", status=409)
        relation = None
        values: list[Any] = []
        if position_supported and (position_summary or position_metadata or seek_position is not None):
            if order == "recent":
                relation = (" FROM (SELECT asset_id,added_at_ms AS effective_time_sort FROM asset_favorites) e "
                            f"JOIN assets a ON a.asset_id=e.asset_id WHERE a.state='ACTIVE' AND ({photo_sql})")
                values = list(photo_params)
            else:
                from photo_search.api.timeline import _position_relation
                relation, values = _position_relation(connection,
                    f"a.state='ACTIVE' AND ({photo_sql}) AND EXISTS (SELECT 1 FROM asset_favorites pf WHERE pf.asset_id=a.asset_id)",
                    list(photo_params), None, "effective")
        def read_rows(key: tuple[int, ...] | None, reverse: bool, include: bool, count: int) -> list[sqlite3.Row]:
            if order == "recent":
                conditions = ["a.state='ACTIVE'", photo_sql]
                params: list[Any] = list(photo_params)
                if key is not None:
                    operator = (">=" if include else ">") if reverse else ("<=" if include else "<")
                    conditions.append(f"(f.added_at_ms, f.asset_id) {operator} (?, ?)")
                    params.extend(key)
                order_sql = "f.added_at_ms ASC, f.asset_id ASC" if reverse else "f.added_at_ms DESC, f.asset_id DESC"
                selection = "f.asset_id, f.added_at_ms, a.sha256, a.byte_size, a.created_at"
                return connection.execute(
                    f"SELECT {selection} FROM asset_favorites AS f INDEXED BY idx_asset_favorites_recent "
                    "JOIN assets AS a ON a.asset_id=f.asset_id WHERE " + " AND ".join(conditions) +
                    f" ORDER BY {order_sql} LIMIT ?", (*params, count + 1)).fetchall()
            if effective_ready:
                return _effective_favorite_rows(connection, page_limit=count, photo_sql=photo_sql,
                    photo_params=photo_params, position=key, reverse=reverse, inclusive=include)
            if reverse:
                assert key is not None
                return _capture_favorite_rows_reverse(connection, page_limit=count, photo_sql=photo_sql,
                    photo_params=photo_params, position=key, inclusive=include)
            return _capture_favorite_rows(connection, page_limit=count, photo_sql=photo_sql,
                photo_params=photo_params, position=key, inclusive=include)

        def row_key(row: sqlite3.Row) -> tuple[int, ...]:
            return ((int(row["added_at_ms"]), int(row["asset_id"])) if order == "recent" else
                    (int(row["capture_sort"] is not None), int(row["capture_sort"] or 0), int(row["asset_id"])))

        def row_day(row: sqlite3.Row) -> str | None:
            if order == "recent":
                return connection.execute("SELECT date(? / 1000.0, 'unixepoch', 'localtime')", (row["added_at_ms"],)).fetchone()[0]
            if row["capture_sort"] is None:
                return None
            from photo_search.taken_time.contract import normalize_bound
            return normalize_bound(int(row["capture_sort"]))[:10]

        if (seek_date is not None or navigation_range) and order == "effective_desc" and not effective_ready:
            raise ApiError("EFFECTIVE_TIME_PENDING", "正在整理照片时间，请稍后再定位", status=409)
        if navigation_range:
            newest = read_rows(None, False, False, 1)
            lowest = (-9_223_372_036_854_775_808, 0) if order == "recent" else (1, -1, 0)
            oldest = read_rows(lowest, True, False, 1)
            extra = {}
            if position_summary and relation is not None:
                from photo_search.api.timeline import _position_months
                months = _position_months(connection, relation, values, catalog, ("favorites", position_key), position_basis)
                extra = {"position_months": months, "position_total": sum(x["count"] for x in months), "position_revision": position_key}
            return {"assets": [], "has_more": False, "favorites_revision": revision, "catalog_filter_revision": catalog_revision, **extra,
                    "order": order, "earliest": row_day(oldest[0]) if oldest else None,
                    "latest": row_day(newest[0]) if newest else None}
        seek_id = None
        previous_page: list[sqlite3.Row] = []
        seek_has_previous = False
        if seek_position is not None and relation is not None:
            from photo_search.api.timeline import _position_months, _position_target
            months = _position_months(connection, relation, values, catalog, ("favorites", position_key), position_basis)
            target_key = _position_target(connection, relation, values, seek_position, months, catalog,
                                          ("favorites-day", position_key), position_basis)
            if target_key is None:
                raise ApiError("POSITION_OUT_OF_RANGE", "收藏位置超出当前范围", status=409)
            target_position = target_key if order == "recent" else (1, *target_key)
            candidates = read_rows(target_position, False, True, 1)
            if not candidates or row_key(candidates[0]) != target_position:
                raise ApiError(FAVORITES_REVISION_STALE, "收藏范围已变化，请重新定位", status=409)
            seek_id = int(candidates[0]["asset_id"])
            position = (order, row_key(candidates[0]), revision, catalog_revision)
            before = read_rows(position[1], True, False, page_limit // 2)
            seek_has_previous = len(before) > page_limit // 2
            previous_page = list(reversed(before[:page_limit // 2]))
            inclusive = True
        elif seek_date is not None:
            from photo_search.api.timeline import _navigation_date
            wanted, end = _navigation_date(connection, seek_date, "library" if order == "recent" else "effective")
            key = (end, 0) if order == "recent" else (1, end, 0)
            candidates = [row for row in read_rows(key, False, False, 1)[:1] + read_rows(key, True, False, 1)[:1] if row_day(row)]
            if candidates:
                target = min(candidates, key=lambda row: (abs((date.fromisoformat(row_day(row)) - wanted).days),
                                                          -row_key(row)[-2], -int(row["asset_id"])))
                seek_id = int(target["asset_id"])
                position = (order, row_key(target), revision, catalog_revision)
                before = read_rows(position[1], True, False, page_limit // 2)
                seek_has_previous = len(before) > page_limit // 2
                previous_page = list(reversed(before[:page_limit // 2]))
                inclusive = True
            else:
                return {"assets": [], "has_more": False, "favorites_revision": revision,
                        "catalog_filter_revision": catalog_revision, "order": order, "seek_asset_id": None}
        rows = read_rows(None if position is None else position[1], backwards, inclusive, page_limit - len(previous_page))

        has_more = len(rows) > page_limit - len(previous_page)
        page = previous_page + rows[:page_limit - len(previous_page)]
        if backwards:
            page.reverse()
        ids = [int(row["asset_id"]) for row in page]
        locations = locations_by_asset(catalog, ids)
        videos = {}
        if ids:
            marks = ",".join("?" for _ in ids)
            videos = {int(row["asset_id"]): row for row in connection.execute(
                "SELECT v.asset_id,v.duration_ms,v.poster_time_ms,v.processor_id FROM asset_video_metadata v "
                "JOIN assets a ON a.asset_id=v.asset_id AND a.sha256=v.input_revision "
                f"WHERE v.asset_id IN ({marks})", ids
            )}
        assets = []
        from photo_search.taken_time import read as time_read
        time_views = time_read.asset_views(connection, ids)
        effective_views = effective_catalog.published_views(connection, ids)
        time_pending = not time_read.rules_version_matches(connection)
        for row in page:
            item = summarize_asset(
                cache,
                asset_id=int(row["asset_id"]),
                sha256=str(row["sha256"]),
                byte_size=int(row["byte_size"]),
                created_at=int(row["created_at"]),
                locations=locations.get(int(row["asset_id"]), []),
                video=videos.get(int(row["asset_id"])),
            )
            item.update(summarize_registered_locations(locations.get(int(row["asset_id"]), [])))
            item["favorited_at_ms"] = int(row["added_at_ms"])
            item["taken_time"] = time_views.get(int(row["asset_id"]))
            item["effective_time"] = effective_views.get(int(row["asset_id"]))
            item["time_pending"] = time_pending
            assets.append(item)
        first = page[0] if page else None
        last = page[-1] if page else None
        def row_cursor(row: sqlite3.Row | None) -> str | None:
            if row is None:
                return None
            return _encode_cursor(order, row_key(row), revision, catalog_revision)
        extra = {}
        if relation is not None and (position_metadata or seek_position is not None):
            total = sum(x["count"] for x in months) if seek_position is not None else int(connection.execute(f"SELECT count(*) {relation}", values).fetchone()[0])
            dated = list(page) if order == "recent" else [row for row in page if row["capture_sort"] is not None]
            start = None
            if dated:
                start = (seek_position - len(previous_page) if seek_position is not None else
                         int(connection.execute(f"SELECT count(*) {relation} AND (e.effective_time_sort,e.asset_id) > (?,?)",
                             [*values, int(dated[0]["added_at_ms"] if order == "recent" else dated[0]["capture_sort"]), int(dated[0]["asset_id"])]).fetchone()[0]))
            extra = {"position_start": start, "position_count": len(dated), "position_total": total, "position_revision": position_key}
        return {
            "assets": assets, "next_cursor": row_cursor(last) if (has_more if not backwards else bool(last)) else None,
            "has_more": has_more if not backwards else bool(last),
            "previous_cursor": row_cursor(first) if (has_more if backwards else seek_has_previous if seek_date is not None or seek_position is not None else position is not None) else None,
            "start_cursor": row_cursor(first), "end_cursor": row_cursor(last),
            "favorites_revision": revision, "catalog_filter_revision": catalog_revision, "order": order,
            **({"seek_asset_id": seek_id} if seek_date is not None or seek_position is not None else {}), **extra,
        }



def favorite_states(catalog: Any, asset_ids: list[int]) -> dict[str, Any]:
    if not asset_ids or len(asset_ids) > MAX_STATE_IDS:
        raise ApiError("VALIDATION_ERROR", "asset_ids must contain between 1 and 100 ids", status=422)
    if any(isinstance(value, bool) or int(value) < 1 for value in asset_ids):
        raise ApiError("VALIDATION_ERROR", "asset_ids must be positive integers", status=422)
    ids = list(dict.fromkeys(int(value) for value in asset_ids))
    placeholders = ",".join("?" for _ in ids)
    with catalog.read_snapshot() as connection:
        revision = _revision(connection)
        rows = connection.execute(
            f"SELECT asset_id FROM asset_favorites WHERE asset_id IN ({placeholders})", ids
        ).fetchall()
        return {"favorite_asset_ids": [int(row[0]) for row in rows], "favorites_revision": revision}


def set_favorite(catalog: Any, asset_id: int, *, favorite: bool) -> dict[str, Any]:
    asset_id = int(asset_id)
    if asset_id < 1:
        raise CatalogError(ASSET_NOT_FOUND, "asset not found")
    photo_sql, photo_params = media_asset_sql(asset_alias="a")
    with catalog.write() as connection:
        asset = connection.execute(
            f"SELECT a.asset_id FROM assets AS a WHERE a.asset_id=? AND a.state='ACTIVE' AND {photo_sql}",
            (asset_id, *photo_params),
        ).fetchone()
        if asset is None:
            raise CatalogError(ASSET_NOT_FOUND, "active media asset not found")
        existing = connection.execute("SELECT 1 FROM asset_favorites WHERE asset_id=?", (asset_id,)).fetchone()
        changed = bool(favorite) != (existing is not None)
        if changed:
            if favorite:
                connection.execute(
                    "INSERT INTO asset_favorites(asset_id, added_at_ms) VALUES (?, ?)",
                    (asset_id, catalog.now_ms()),
                )
            else:
                connection.execute("DELETE FROM asset_favorites WHERE asset_id=?", (asset_id,))
            connection.execute(
                "UPDATE metadata SET value=CAST(value AS INTEGER)+1 WHERE key='favorites_revision'"
            )
        revision = _revision(connection)
        return {"asset_id": asset_id, "is_favorite": bool(favorite), "changed": changed, "favorites_revision": revision}


def set_favorites_batch(catalog: Any, asset_ids: list[int], *, favorite: bool) -> dict[str, Any]:
    ids = [int(value) for value in asset_ids]
    if not 1 <= len(ids) <= 500 or any(value <= 0 for value in ids) or len(set(ids)) != len(ids):
        raise ApiError("VALIDATION_ERROR", "asset_ids must contain 1 to 500 distinct positive integers", status=422)
    photo_sql, photo_params = media_asset_sql(asset_alias="a")
    placeholders = ",".join("?" for _ in ids)
    with catalog.write() as connection:
        rows = connection.execute(
            f"SELECT a.asset_id FROM assets AS a WHERE a.asset_id IN ({placeholders}) "
            f"AND a.state='ACTIVE' AND {photo_sql}", (*ids, *photo_params),
        ).fetchall()
        eligible = {int(row[0]) for row in rows}
        if eligible != set(ids):
            missing = [value for value in ids if value not in eligible]
            raise ApiError("INVALID_BATCH_ASSET", "批量收藏包含不存在、非媒体或非活动资产；没有执行任何更改。",
                           status=422, details={"asset_ids": missing})
        existing_rows = connection.execute(
            f"SELECT asset_id FROM asset_favorites WHERE asset_id IN ({placeholders})", ids
        ).fetchall()
        existing = {int(row[0]) for row in existing_rows}
        targets = set(ids) if favorite else set()
        changed_ids = targets - existing if favorite else existing
        if changed_ids:
            if favorite:
                now_ms = int(catalog.now_ms())
                connection.executemany(
                    "INSERT INTO asset_favorites(asset_id, added_at_ms) VALUES (?, ?)",
                    ((asset_id, now_ms) for asset_id in ids if asset_id in changed_ids),
                )
            else:
                connection.executemany(
                    "DELETE FROM asset_favorites WHERE asset_id=?",
                    ((asset_id,) for asset_id in ids if asset_id in changed_ids),
                )
            connection.execute("UPDATE metadata SET value=CAST(value AS INTEGER)+1 WHERE key='favorites_revision'")
        revision = _revision(connection)
        return {"is_favorite": bool(favorite), "requested": len(ids), "changed": len(changed_ids),
                "unchanged": len(ids) - len(changed_ids), "favorites_revision": revision}
