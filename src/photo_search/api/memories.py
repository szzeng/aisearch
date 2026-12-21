"""Bounded, read-only photo memory discovery and deterministic previews."""

from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import os
import sqlite3
import threading
import time
from collections import OrderedDict
from typing import Any

from photo_search.api.errors import ApiError
from photo_search.catalog.db import Catalog
from photo_search.catalog.image_policy import image_location_sql
from photo_search.catalog.video import photo_asset_sql
from photo_search.favorites import _revision as favorites_revision
from photo_search.places.revision import read_filter_revision
from photo_search.taken_time import contract, effective_catalog
from photo_search.taken_time import read as taken_time_read

logger = logging.getLogger("photo_search.api.memories")

ALGORITHM_VERSION = "memories-v2-effective"
MAX_CACHE_ENTRIES = 32
PERSIST_LIMIT_BYTES = 65536
MAX_PREVIEW = 24
DAY_CANDIDATE_LIMIT = 240
DAY_TIME_BUCKETS = 4
DAY_TIME_BUCKET_LIMIT = DAY_CANDIDATE_LIMIT // DAY_TIME_BUCKETS
CURSOR_PREFIX = "mem1"


class MemoriesCancelled(Exception):
    pass


class MemoriesBudgetExceeded(Exception):
    pass


def _service_day() -> dt.date:
    return dt.date.today()


def _day_range(year: int, month: int, day: int) -> tuple[int, int] | None:
    try:
        start = contract.civil_key(year, month, day)
        end_date = dt.date(year, month, day) + dt.timedelta(days=1)
    except ValueError:
        return None
    return start, contract.civil_key(end_date.year, end_date.month, end_date.day)


def _month_range(year: int, month: int) -> tuple[int, int]:
    start = contract.civil_key(year, month, 1)
    end = contract.civil_key(year + (month == 12), 1 if month == 12 else month + 1, 1)
    return start, end


def _revision(connection: sqlite3.Connection) -> tuple[int, int, int, int]:
    return (
        read_filter_revision(connection),
        favorites_revision(connection),
        int(taken_time_read.rules_version(connection) or 0),
        int(taken_time_read.rules_version_matches(connection)),
    )


def _check_trusted(connection: sqlite3.Connection) -> None:
    # Unlike the generic projection helper, a busy database is a retryable read
    # failure, not evidence that the stored capture-time rules are stale.
    row = connection.execute("SELECT value FROM metadata WHERE key = ?", (contract.RULES_VERSION_KEY,)).fetchone()
    try:
        version = int(str(row[0]).strip()) if row is not None and row[0] is not None else None
    except (TypeError, ValueError):
        version = None
    if version != contract.RULES_VERSION:
        raise ApiError("TAKEN_TIME_RULES_STALE", "拍摄日期规则版本不匹配，请先更新拍摄日期", status=409)


def _cursor_encode(day: dt.date, next_year: int, revision: tuple[int, ...], kind: str) -> str:
    raw = json.dumps([CURSOR_PREFIX, day.isoformat(), int(next_year), *revision, kind], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _cursor_decode(value: str | None, day: dt.date, revision: tuple[int, ...], kind: str) -> int:
    if not value:
        return day.year - 1
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        decoded = json.loads(raw)
        if (not isinstance(decoded, list) or len(decoded) != 8 or decoded[0] != CURSOR_PREFIX or decoded[1] != day.isoformat()
                or tuple(int(x) for x in decoded[3:7]) != revision or decoded[7] != kind):
            raise ValueError("stale cursor")
        year = int(decoded[2])
        if year < 1 or year >= day.year:
            raise ValueError("invalid cursor year")
        return year
    except (ValueError, TypeError, json.JSONDecodeError, base64.binascii.Error) as error:
        raise ApiError("MEMORIES_CURSOR_STALE", "图库或本地日期已变化，请刷新回忆", status=409) from error


def _range_rows(connection: sqlite3.Connection, low: int, high: int, limit: int, *,
                cancelled: threading.Event | None = None) -> list[sqlite3.Row]:
    photo_sql, photo_params = photo_asset_sql(asset_alias="a")
    if effective_catalog.is_ready(connection):
        deadline = time.perf_counter() + 0.075
        timed_out = threading.Event()

        def stop_effective_range() -> int:
            if cancelled is not None and cancelled.is_set():
                return 1
            if time.perf_counter() >= deadline:
                timed_out.set()
                return 1
            return 0

        connection.set_progress_handler(stop_effective_range, 1000)
        try:
            return connection.execute(
                "SELECT e.asset_id,e.effective_time_sort AS taken_at_sort FROM asset_effective_times e "
                "INDEXED BY idx_effective_time_sort CROSS JOIN assets a ON a.asset_id=e.asset_id "
                "WHERE e.effective_time_sort>=? AND e.effective_time_sort<? AND a.state='ACTIVE' "
                "AND EXISTS (SELECT 1 FROM file_locations p INDEXED BY idx_file_locations_present_asset "
                "WHERE p.asset_id=a.asset_id AND p.availability='PRESENT' AND " + image_location_sql("p") + ") AND "
                + photo_sql + " ORDER BY e.effective_time_sort,e.asset_id LIMIT ?",
                (low, high, *photo_params, int(limit)),
            ).fetchall()
        except sqlite3.OperationalError as error:
            if cancelled is not None and cancelled.is_set():
                raise MemoriesCancelled() from error
            if timed_out.is_set():
                raise MemoriesBudgetExceeded() from error
            raise
        finally:
            connection.set_progress_handler(None, 0)
    rows: list[sqlite3.Row] = []
    for source in contract.CAPTURE_SOURCES:
        if cancelled is not None and cancelled.is_set():
            raise MemoriesCancelled()
        deadline = time.perf_counter() + 0.075
        budget_exceeded = threading.Event()

        def stop_after_batch_budget() -> int:
            if cancelled is not None and cancelled.is_set():
                return 1
            if time.perf_counter() >= deadline:
                budget_exceeded.set()
                return 1
            return 0

        connection.set_progress_handler(stop_after_batch_budget, 1000)
        sql = (
            "SELECT m.asset_id,m.taken_at_sort FROM asset_metadata AS m "
            "INDEXED BY idx_asset_metadata_capture CROSS JOIN assets AS a ON a.asset_id=m.asset_id "
            "WHERE m.time_source=? AND m.taken_at_sort>=? AND m.taken_at_sort<? "
            "AND a.state='ACTIVE' AND EXISTS (SELECT 1 FROM file_locations AS p "
            "INDEXED BY idx_file_locations_present_asset WHERE p.asset_id=a.asset_id "
            "AND p.availability='PRESENT' AND " + image_location_sql("p") + ") AND " + photo_sql +
            " ORDER BY m.taken_at_sort,m.asset_id LIMIT ?"
        )
        try:
            rows.extend(connection.execute(sql, (source, low, high, *photo_params, int(limit))).fetchall())
        except sqlite3.OperationalError as error:
            if cancelled is not None and cancelled.is_set():
                raise MemoriesCancelled() from error
            if budget_exceeded.is_set():
                raise MemoriesBudgetExceeded() from error
            raise
        finally:
            connection.set_progress_handler(None, 0)
    rows.sort(key=lambda r: (int(r["taken_at_sort"]), int(r["asset_id"])))
    # Keep the candidate work fixed across both trusted EXIF streams.
    return rows[: int(limit)]


def _month_candidates(connection: sqlite3.Connection, year: int, month: int, *,
                      cancelled: threading.Event | None = None) -> list[sqlite3.Row]:
    low, high = _month_range(year, month)
    days = (dt.date(year + (month == 12), 1 if month == 12 else month + 1, 1) - dt.date(year, month, 1)).days
    photo_sql, photo_params = photo_asset_sql(asset_alias="a")
    rows: dict[int, sqlite3.Row] = {}
    if effective_catalog.is_ready(connection):
        ctes, params = [], []
        for day in range(1, days + 1):
            start = contract.civil_key(year, month, day)
            end = high if day == days else contract.civil_key(year, month, day + 1)
            ctes.append(
                f"d{day} AS (SELECT e.asset_id,e.effective_time_sort AS taken_at_sort FROM asset_effective_times e "
                "INDEXED BY idx_effective_time_sort CROSS JOIN assets a ON a.asset_id=e.asset_id "
                "WHERE e.effective_time_sort>=? AND e.effective_time_sort<? AND a.state='ACTIVE' "
                "AND EXISTS (SELECT 1 FROM file_locations p INDEXED BY idx_file_locations_present_asset "
                "WHERE p.asset_id=a.asset_id AND p.availability='PRESENT' AND " + image_location_sql("p") + ") AND "
                + photo_sql + " ORDER BY e.effective_time_sort,e.asset_id LIMIT 1)"
            )
            params.extend((start, end, *photo_params))
        union = " UNION ALL ".join(f"SELECT * FROM d{day}" for day in range(1, days + 1))
        deadline = time.perf_counter() + 0.075
        timed_out = threading.Event()

        def stop_effective_month() -> int:
            if cancelled is not None and cancelled.is_set():
                return 1
            if time.perf_counter() >= deadline:
                timed_out.set()
                return 1
            return 0

        connection.set_progress_handler(stop_effective_month, 1000)
        try:
            return connection.execute(f"WITH {','.join(ctes)} {union} ORDER BY taken_at_sort,asset_id", params).fetchall()
        except sqlite3.OperationalError as error:
            if cancelled is not None and cancelled.is_set():
                raise MemoriesCancelled() from error
            if timed_out.is_set():
                raise MemoriesBudgetExceeded() from error
            raise
        finally:
            connection.set_progress_handler(None, 0)
    # One indexed, limited range seek per civil day and trusted source. This keeps
    # a burst on one date from consuming the month's candidate budget.
    for source in contract.CAPTURE_SOURCES:
        if cancelled is not None and cancelled.is_set():
            raise MemoriesCancelled()
        ctes: list[str] = []
        params: list[Any] = []
        for day in range(1, days + 1):
            start = contract.civil_key(year, month, day)
            end = high if day == days else contract.civil_key(year, month, day + 1)
            ctes.append(
                f"d{day} AS (SELECT m.asset_id,m.taken_at_sort FROM asset_metadata AS m "
                "INDEXED BY idx_asset_metadata_capture CROSS JOIN assets AS a ON a.asset_id=m.asset_id "
                "WHERE m.time_source=? AND m.taken_at_sort>=? AND m.taken_at_sort<? "
                "AND a.state='ACTIVE' AND EXISTS (SELECT 1 FROM file_locations AS p "
                "INDEXED BY idx_file_locations_present_asset WHERE p.asset_id=a.asset_id "
                "AND p.availability='PRESENT' AND " + image_location_sql("p") + ") AND " + photo_sql +
                " ORDER BY m.taken_at_sort,m.asset_id LIMIT 1)"
            )
            params.extend((source, max(low, start), min(high, end), *photo_params))
        union = " UNION ALL ".join(f"SELECT * FROM d{day}" for day in range(1, days + 1))
        deadline = time.perf_counter() + 0.075
        budget_exceeded = threading.Event()

        def stop_after_batch_budget() -> int:
            if cancelled is not None and cancelled.is_set():
                return 1
            if time.perf_counter() >= deadline:
                budget_exceeded.set()
                return 1
            return 0

        connection.set_progress_handler(stop_after_batch_budget, 1000)
        try:
            for row in connection.execute(f"WITH {','.join(ctes)} {union} ORDER BY taken_at_sort,asset_id", params):
                rows[int(row["asset_id"])] = row
        except sqlite3.OperationalError as error:
            if cancelled is not None and cancelled.is_set():
                raise MemoriesCancelled() from error
            if budget_exceeded.is_set():
                raise MemoriesBudgetExceeded() from error
            raise
        finally:
            connection.set_progress_handler(None, 0)
    return sorted(rows.values(), key=lambda r: (int(r["taken_at_sort"]), int(r["asset_id"])))


def _day_candidates(connection: sqlite3.Connection, year: int, month: int, day: int, *,
                    cancelled: threading.Event | None = None) -> list[sqlite3.Row]:
    span = _day_range(year, month, day)
    if span is None:
        return []
    low, high = span
    rows: dict[int, sqlite3.Row] = {}
    bucket_width = 86_400_000 // DAY_TIME_BUCKETS
    for bucket in range(DAY_TIME_BUCKETS):
        start = low + bucket * bucket_width
        end = high if bucket + 1 == DAY_TIME_BUCKETS else low + (bucket + 1) * bucket_width
        for row in _range_rows(connection, start, end, DAY_TIME_BUCKET_LIMIT,
                               cancelled=cancelled):
            rows[int(row["asset_id"])] = row
    return sorted(rows.values(), key=lambda row: (int(row["taken_at_sort"]), int(row["asset_id"])))


def _spread(rows: list[sqlite3.Row], limit: int = MAX_PREVIEW) -> list[int]:
    if len(rows) <= limit:
        return [int(row["asset_id"]) for row in rows]
    # Month memories first cover distinct civil dates, then fill with stable time samples.
    chosen: list[sqlite3.Row] = []
    by_day: OrderedDict[int, list[sqlite3.Row]] = OrderedDict()
    for row in rows:
        by_day.setdefault(int(row["taken_at_sort"]) // 86_400_000, []).append(row)
    day_groups = list(by_day.values())
    if len(day_groups) > 1:
        day_count = min(limit, len(day_groups))
        slots = ([len(day_groups) // 2] if day_count == 1 else
                 [round(index * (len(day_groups) - 1) / (day_count - 1)) for index in range(day_count)])
        for day_index in slots:
            group = day_groups[day_index]
            chosen.append(group[len(group) // 2])
    chosen_ids = {int(item["asset_id"]) for item in chosen}
    for index in range(limit):
        slot = rows[round(index * (len(rows) - 1) / (limit - 1))]
        minute = int(slot["taken_at_sort"]) // 60_000
        if (int(slot["asset_id"]) not in chosen_ids and
                not any(int(item["taken_at_sort"]) // 60_000 == minute for item in chosen)):
            chosen.append(slot)
            chosen_ids.add(int(slot["asset_id"]))
    if len(chosen) < limit:
        chosen.extend(row for row in rows if int(row["asset_id"]) not in chosen_ids)
    return [int(row["asset_id"]) for row in chosen[:limit]]


class MemoriesCache:
    """Bounded cache shared by ordinary, independently cancellable catalog reads."""
    def __init__(self, catalog: Catalog, *, max_years: int = 10):
        self.path = catalog.db_path
        self.data_root = catalog.data_root
        self.max_years = max(1, min(int(max_years), 10))
        self._cache_file = self.data_root / "cache" / "memories-v1.json"
        self._condition = threading.Condition()
        self._cache: OrderedDict[tuple[Any, ...], Any] = OrderedDict()
        self._revision: tuple[Any, ...] | None = None
        self._today: dt.date | None = None
        self._dirty = False

    @property
    def cache_size(self) -> int:
        with self._condition:
            return len(self._cache)

    def _remember(self, key: tuple[Any, ...], value: Any) -> None:
        with self._condition:
            self._cache[key] = value
            self._cache.move_to_end(key)
            while len(self._cache) > MAX_CACHE_ENTRIES:
                # Keep a complete active 10-year discovery window (at most 20
                # day/month cards); previews are cheaper to recompute and go first.
                preview_key = next((candidate for candidate in self._cache if len(candidate) == 8), None)
                self._cache.pop(preview_key if preview_key is not None else next(iter(self._cache)))

    def _cached(self, key: tuple[Any, ...]) -> Any | None:
        with self._condition:
            value = self._cache.get(key)
            if value is None:
                return None
            self._cache.move_to_end(key)
            return value

    @staticmethod
    def _card_key(today: dt.date, kind: str, year: int, revision: tuple[int, ...]) -> tuple[Any, ...]:
        identity = today.isoformat() if kind == "day" else today.strftime("%Y-%m")
        return (identity, kind, year, revision[0], 0, revision[2], ALGORITHM_VERSION)

    def _database_identity(self) -> list[Any] | None:
        try:
            info = self.path.stat()
            if not info.st_ino:
                return None
            return [str(self.path.resolve()), int(info.st_dev), int(info.st_ino),
                    int(getattr(info, "st_birthtime_ns", info.st_ctime_ns if os.name == "nt" else 0))]
        except OSError:
            return None

    def _load_persistent(self, today: dt.date, revision: tuple[int, ...]) -> None:
        identity = self._database_identity()
        if identity is None:
            return
        try:
            with self._cache_file.open("rb") as stream:
                raw = stream.read(PERSIST_LIMIT_BYTES + 1)
            if len(raw) > PERSIST_LIMIT_BYTES:
                return
            data = json.loads(raw)
            if (data.get("version") != ALGORITHM_VERSION or data.get("database") != identity
                    or data.get("revision") != [revision[0], revision[2]]):
                return
            entries = data.get("entries")
            if not isinstance(entries, list) or len(entries) > 20:
                return
            valid = []
            for entry in entries:
                if not isinstance(entry, dict):
                    return
                kind, year, date = entry.get("kind"), entry.get("year"), entry.get("date")
                ids = entry.get("ids")
                if (kind not in {"day", "month"} or type(year) is not int
                        or year not in range(max(1, today.year - 10), today.year)
                        or date != (today.isoformat() if kind == "day" else today.strftime("%Y-%m"))
                        or not isinstance(ids, list) or len(ids) > MAX_PREVIEW
                        or any(type(item) is not int or item <= 0 for item in ids)):
                    continue
                valid.append((kind, year, ids))
            for kind, year, ids in valid:
                self._remember(self._card_key(today, kind, year, revision),
                               self._card_item(today, kind, year, ids))
        except (OSError, ValueError, TypeError, AttributeError):
            return

    @staticmethod
    def _card_item(today: dt.date, kind: str, year: int, ids: list[int]) -> dict[str, Any]:
        return {"memory_type": kind, "year": year,
                "title": (f"{today.year-year}年前的今天" if kind == "day" else f"{year}年{today.month}月"),
                "selected_count": len(ids), "cover_asset_id": ids[0] if ids else None,
                "_ids": ids}

    def _persist(self, today: dt.date, revision: tuple[int, ...]) -> None:
        # Serialize atomic replacements when multiple catalog reads finish together.
        identity = self._database_identity()
        if identity is None:
            return
        with self._condition:
            if self._today != today or self._revision != revision or not self._dirty:
                return
            entries = []
            for year in range(today.year - 1, max(0, today.year - 11), -1):
                for kind in ("day", "month"):
                    key = self._card_key(today, kind, year, revision)
                    item = self._cache.get(key)
                    if item is not None and "_ids" in item:
                        entries.append({"date": key[0], "kind": kind, "year": year, "ids": item["_ids"]})
        raw = json.dumps({"version": ALGORITHM_VERSION, "database": identity,
                          "revision": [revision[0], revision[2]], "entries": entries},
                         separators=(",", ":")).encode("utf-8")
        if len(raw) > PERSIST_LIMIT_BYTES:
            return
        temporary = self._cache_file.with_suffix(".tmp")
        try:
            self._cache_file.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open("wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._cache_file)
            self._dirty = False
        except OSError as error:
            logger.warning("memories cache write failed: %s", error)
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def _prepare(self, today: dt.date, revision: tuple[int, ...]) -> None:
        with self._condition:
            if self._today == today and self._revision == revision:
                return
            previous_revision, previous_day = self._revision, self._today
            self._today, self._revision = today, revision
            self._dirty = False
            if previous_revision is None or (previous_revision[0], previous_revision[2:]) != (revision[0], revision[2:]):
                self._cache.clear()
            else:
                self._cache = OrderedDict((k, v) for k, v in self._cache.items()
                    if len(k) == 7 and ((k[1] == "month" and k[0] == today.strftime("%Y-%m"))
                        or (k[1] == "day" and previous_day == today and k[0] == today.isoformat())))
            self._load_persistent(today, revision)

    def _get_card(self, connection: sqlite3.Connection, today: dt.date, revision: tuple[int, ...],
                  kind: str, year: int, cancelled: threading.Event | None = None) -> dict[str, Any]:
        if cancelled is not None and cancelled.is_set():
            raise MemoriesCancelled()
        key = self._card_key(today, kind, year, revision)
        item = self._cached(key)
        if item is None:
            try:
                rows = (_day_candidates(connection, year, today.month, today.day, cancelled=cancelled) if kind == "day"
                        else _month_candidates(connection, year, today.month, cancelled=cancelled))
            except MemoriesBudgetExceeded as error:
                raise ApiError("MEMORIES_QUERY_BUDGET", "查询繁忙或达到工作预算，请重试", status=503) from error
            if cancelled is not None and cancelled.is_set():
                raise MemoriesCancelled()
            item = self._card_item(today, kind, year, _spread(rows))
            with self._condition:
                if self._today == today and self._revision == revision:
                    self._remember(key, item)
                    self._dirty = True
        return item

    def card_state(self, catalog: Any, *, memory_type: str, cursor: str | None = None,
                   now: dt.date | None = None) -> dict[str, Any]:
        if memory_type not in {"day", "month"}:
            raise ApiError("MEMORIES_INVALID_REQUEST", "回忆类型无效", status=422)
        today = now or _service_day()
        with catalog.read_snapshot() as connection:
            _check_trusted(connection)
            revision = _revision(connection)
            year = _cursor_decode(cursor, today, revision, memory_type)
            self._prepare(today, revision)
            cards = []
            cancelled = getattr(catalog, "_catalog_cancel_event", None)
            for _ in range(self.max_years):
                if cancelled is not None and cancelled.is_set():
                    raise MemoriesCancelled()
                year = _populated_year(connection, year)
                if year is None:
                    break
                item = self._get_card(connection, today, revision, memory_type, year, cancelled)
                if item["selected_count"]:
                    cards.append({k: v for k, v in item.items() if k != "_ids"})
                if cancelled is not None and cancelled.is_set():
                    raise MemoriesCancelled()
                year -= 1
                if year < 1:
                    year = None
                    break
            next_cursor = None if year is None else _cursor_encode(today, year, revision, memory_type)
        # Persistence is bounded and serialized; never retain a database transaction while writing.
        with self._condition:
            self._persist(today, revision)
        return {"today": today.isoformat(), "cards": {memory_type: cards},
                "status": "MORE" if next_cursor else "COMPLETE", "error": None,
                "cache_entries": self.cache_size, "catalog_filter_revision": revision[0],
                "favorites_revision": revision[1], "taken_time_rules_version": revision[2],
                "next_cursor": next_cursor}

    def preview_state(self, catalog: Any, *, memory_type: str, year: int,
                      now: dt.date | None = None) -> dict[str, Any]:
        today = now or _service_day()
        if memory_type not in {"day", "month"} or int(year) < 1 or int(year) >= today.year:
            raise ApiError("MEMORIES_INVALID_REQUEST", "回忆类型或年份无效", status=422)
        from photo_search.api.queries import location_summaries_by_asset
        from photo_search.taken_time.read import asset_views
        with catalog.read_snapshot() as connection:
            _check_trusted(connection)
            revision = _revision(connection)
            self._prepare(today, revision)
            card = self._get_card(connection, today, revision, memory_type, int(year),
                                  getattr(catalog, "_catalog_cancel_event", None))
            ids = card["_ids"]
            preview_key = (today.isoformat(), memory_type, int(year), *revision, ALGORITHM_VERSION)
            preview = self._cached(preview_key)
            if preview is None:
                favorites = set()
                if ids:
                    marks = ",".join("?" for _ in ids)
                    favorites = {int(row[0]) for row in connection.execute(
                        f"SELECT asset_id FROM asset_favorites WHERE asset_id IN ({marks})", tuple(ids))}
                preview = [{"asset_id": asset_id, "is_favorite": asset_id in favorites} for asset_id in ids]
                with self._condition:
                    if self._today == today and self._revision == revision:
                        self._remember(preview_key, preview)
            locations = location_summaries_by_asset(catalog, ids)
            times = asset_views(connection, ids)
            effective_ready = effective_catalog.is_ready(connection)
            effective = effective_catalog.published_views(connection, ids)
            assets = []
            for item in preview:
                asset_id = int(item["asset_id"])
                view = times.get(asset_id) or {}
                capture = view.get("taken_at") if view.get("label") == "capture" else None
                derived = effective.get(asset_id)
                display = {"source": "capture" if capture else "unknown", "value": capture}
                if derived is not None:
                    display = {"source": {"CAPTURE": "capture", "FILE_CREATION": "creation", "FILE_MTIME": "mtime",
                                          "UNKNOWN": "pending" if derived["state"] == "PENDING" else "unknown"}[derived["source"]],
                               "value": derived["value"]}
                assets.append({**item, **locations[asset_id],
                    "display_time": display})
        with self._condition:
            self._persist(today, revision)
        return {"status": "READY", "memory_type": memory_type, "year": int(year), "title": card["title"],
                "selected_count": len(ids), "assets": assets,
                "estimated_count": sum(item["display_time"]["source"] in ("creation", "mtime") for item in assets),
                "effective_time_ready": effective_ready,
                "all_range": {"capture_from": (f"{year:04d}-{today.month:02d}-{today.day:02d}" if memory_type == "day"
                    else f"{year:04d}-{today.month:02d}-01"),
                    "capture_to_exclusive": _all_range_end(today, int(year), memory_type)},
                "catalog_filter_revision": revision[0], "favorites_revision": revision[1]}


def _populated_year(connection: sqlite3.Connection, latest_year: int) -> int | None:
    """Seek the next year containing a trusted capture timestamp, without scanning empty years."""
    upper = contract.civil_key(latest_year + 1, 1, 1)
    if effective_catalog.is_ready(connection):
        row = connection.execute(
            "SELECT effective_time_sort FROM asset_effective_times INDEXED BY idx_effective_time_sort "
            "WHERE effective_time_sort<? ORDER BY effective_time_sort DESC LIMIT 1", (upper,),
        ).fetchone()
        return None if row is None else int(contract.normalize_bound(int(row[0]))[:4])
    values = []
    for source in contract.CAPTURE_SOURCES:
        row = connection.execute(
            "SELECT taken_at_sort FROM asset_metadata INDEXED BY idx_asset_metadata_capture "
            "WHERE time_source=? AND taken_at_sort<? ORDER BY taken_at_sort DESC LIMIT 1", (source, upper)).fetchone()
        if row is not None:
            values.append(int(row[0]))
    return int(contract.normalize_bound(max(values))[:4]) if values else None


def _all_range_end(today: dt.date, year: int, memory_type: str) -> str:
    if memory_type == "day":
        span = _day_range(year, today.month, today.day)
        if span is None:
            return f"{year:04d}-{today.month:02d}-{today.day:02d}"
        return contract.normalize_bound(span[1])[:10]
    _, end = _month_range(year, today.month)
    return contract.normalize_bound(end)[:10]
