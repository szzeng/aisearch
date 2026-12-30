"""Bounded, read-only photo memory discovery and deterministic previews."""

from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import os
import sqlite3
import tempfile
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor, wait
from pathlib import Path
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

ALGORITHM_VERSION = "memories-v3-spread"
MAX_CACHE_ENTRIES = 32
PERSIST_LIMIT_BYTES = 65536
MAX_PREVIEW = 24
DAY_CANDIDATE_LIMIT = 240
DAY_MS = 86_400_000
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


def _range_batches(connection: sqlite3.Connection, ranges: list[tuple[int, int]], limit: int, *,
                   cancelled: threading.Event | None, newest: bool = False) -> list[list[sqlite3.Row]]:
    """Batch independent index seeks. Merge trusted sources before applying each slot limit."""
    if cancelled is not None and cancelled.is_set():
        raise MemoriesCancelled()
    effective = effective_catalog.is_ready(connection)
    direction = "DESC" if newest else "ASC"
    photo_sql, photo_params = photo_asset_sql(asset_alias="a")
    table, column, index = (("asset_effective_times", "effective_time_sort", "idx_effective_time_sort")
                            if effective else ("asset_metadata", "taken_at_sort", "idx_asset_metadata_capture"))
    source_filter = "" if effective else "m.time_source=? AND "
    scope = (f"FROM {table} AS m INDEXED BY {index} CROSS JOIN assets a ON a.asset_id=m.asset_id "
             f"WHERE {source_filter}m.{column}>=? AND m.{column}<? AND a.state='ACTIVE' "
             "AND EXISTS (SELECT 1 FROM file_locations p INDEXED BY idx_file_locations_present_asset "
             "WHERE p.asset_id=a.asset_id AND p.availability='PRESENT' AND " + image_location_sql("p") + ") AND "
             + photo_sql + f" ORDER BY m.{column} {direction},m.asset_id {direction} LIMIT ?")
    batches: list[list[sqlite3.Row]] = [[] for _ in ranges]
    for source in ([None] if effective else contract.CAPTURE_SOURCES):
        if cancelled is not None and cancelled.is_set():
            raise MemoriesCancelled()
        ctes, params = [], []
        for slot, (low, high) in enumerate(ranges):
            ctes.append(f"s{slot} AS (SELECT {slot} AS slot,m.asset_id,m.{column} AS taken_at_sort {scope})")
            if not effective:
                params.append(source)
            params.extend((low, high, *photo_params, limit))
        union = " UNION ALL ".join(f"SELECT * FROM s{i}" for i in range(len(ctes)))
        deadline = time.perf_counter() + 0.075
        timed_out = False

        def stop() -> int:
            nonlocal timed_out
            timed_out = time.perf_counter() >= deadline
            return int(timed_out or (cancelled is not None and cancelled.is_set()))

        connection.set_progress_handler(stop, 1000)
        try:
            for row in connection.execute(f"WITH {','.join(ctes)} {union}", params):
                batches[row["slot"]].append(row)
        except sqlite3.OperationalError as error:
            if cancelled is not None and cancelled.is_set():
                raise MemoriesCancelled() from error
            if timed_out:
                raise MemoriesBudgetExceeded() from error
            raise
        finally:
            connection.set_progress_handler(None, 0)
    return [sorted(batch, key=lambda r: (r["taken_at_sort"], r["asset_id"]), reverse=newest)[:limit]
            for batch in batches]


def _range_rows(connection: sqlite3.Connection, low: int, high: int, limit: int, *,
                cancelled: threading.Event | None = None) -> list[sqlite3.Row]:
    return _range_batches(connection, [(low, high)], limit, cancelled=cancelled)[0]


def _month_candidates(connection: sqlite3.Connection, year: int, month: int, *,
                      cancelled: threading.Event | None = None) -> list[sqlite3.Row]:
    low, high = _month_range(year, month)
    ranges = [(start, start + DAY_MS) for start in range(low, high, DAY_MS)]
    return [row for batch in _range_batches(connection, ranges, 1, cancelled=cancelled) for row in batch]


def _sample_days(connection: sqlite3.Connection, starts: list[int],
                 cancelled: threading.Event | None) -> list[sqlite3.Row]:
    """Use at most 62 indexed slots and 240 candidates, even for a 31-day month."""
    if not starts:
        return []
    buckets = 8 if len(starts) <= 7 else 4 if len(starts) <= 15 else 2
    width = DAY_MS // buckets
    ranges = [(low, low + width) for start in starts for low in range(start, start + DAY_MS, width)]
    limit = DAY_CANDIDATE_LIMIT // len(ranges)
    head = (limit + 1) // 2
    batches = _range_batches(connection, ranges, head, cancelled=cancelled)
    # Seek backwards only where the forward seek filled its quota.
    full = [i for i, batch in enumerate(batches) if len(batch) == head]
    if full:
        tails = _range_batches(connection, [ranges[i] for i in full], limit - head,
                               newest=True, cancelled=cancelled)
        gaps = {}
        for i, tail in zip(full, tails):
            left = batches[i][-1]["taken_at_sort"] // 60_000 + 1
            right = tail[-1]["taken_at_sort"] // 60_000
            batches[i].extend(tail)
            if left < right and len({r["taken_at_sort"] // 60_000 for r in batches[i]}) <= 2:
                # Two bursts can otherwise hide every minute between them.
                gaps[i] = (left * 60_000, right * 60_000)
        if gaps:
            middle = _range_batches(connection, list(gaps.values()), limit - 2, cancelled=cancelled)
            for i, extra in zip(gaps, middle):
                if extra:
                    # Preserve both ends even when the gap fills every spare slot.
                    batch = batches[i]
                    keep = limit - len(extra)
                    batches[i] = batch[:(keep + 1) // 2] + extra + batch[head:head + keep // 2]
    rows = {row["asset_id"]: row for batch in batches for row in batch}
    return sorted(rows.values(), key=lambda row: (row["taken_at_sort"], row["asset_id"]))


def _day_candidates(connection: sqlite3.Connection, year: int, month: int, day: int, *,
                    cancelled: threading.Event | None = None) -> list[sqlite3.Row]:
    span = _day_range(year, month, day)
    return _sample_days(connection, [span[0]] if span else [], cancelled)


def _month_samples(connection: sqlite3.Connection, year: int, month: int,
                   cancelled: threading.Event | None) -> list[sqlite3.Row]:
    # The first-per-day index seeks discover dates only, not representatives.
    seeds = _month_candidates(connection, year, month, cancelled=cancelled)
    starts = sorted({int(row["taken_at_sort"]) // DAY_MS * DAY_MS for row in seeds})
    return _sample_days(connection, starts, cancelled)


def _spread(rows: list[sqlite3.Row], limit: int = MAX_PREVIEW, *,
            favorites: set[int] | None = None) -> list[int]:
    """Cover dates first. Across rounds prefer new minutes, stars and time slots."""
    if limit <= 0:
        return []
    favorites = favorites or set()
    by_day: dict[int, list[tuple[int, int]]] = {}
    for row in rows:
        stamp = int(row["taken_at_sort"])
        by_day.setdefault(stamp // DAY_MS, []).append((stamp // 60_000, int(row["asset_id"])))
    if len(by_day) > limit:
        starred = [day for day, items in by_day.items() if any(asset in favorites for _, asset in items)]
        pool = starred if len(starred) >= limit else [day for day in by_day if day not in starred]
        kept = set() if len(starred) >= limit else set(starred)
        count = limit - len(kept)
        kept.update(pool[round(i * (len(pool) - 1) / max(1, count - 1))] for i in range(count))
        by_day = {day: items for day, items in by_day.items() if day in kept}

    chosen: list[tuple[int, int]] = []
    minutes: set[int] = set()
    slots: set[int] = set()
    counts = dict.fromkeys(by_day, 0)
    distances: dict[int, int] = {}
    remaining = [item for items in by_day.values() for item in items]

    def priority(item: tuple[int, int]) -> tuple[int, ...]:
        minute, asset = item
        day = minute // 1440
        return (minute in minutes, counts[day], minute // 360 in slots, asset not in favorites,
                -distances.get(minute, 0), abs(minute % 1440 - 720), minute, asset)

    while remaining and len(chosen) < limit:
        item = min(remaining, key=priority)
        remaining.remove(item)
        chosen.append(item)
        minute = item[0]
        counts[minute // 1440] += 1
        slots.add(minute // 360)
        minutes.add(minute)
        for other, _ in remaining:
            if other // 1440 == minute // 1440:
                distances[other] = min(distances.get(other, 1440), abs(other - minute))
    # Use a favorite for the cover when available, then show the rest in time order.
    return [asset for _, asset in chosen[:1] + sorted(chosen[1:])]


class MemoriesCache:
    """Bounded cache shared by ordinary, independently cancellable catalog reads."""
    def __init__(self, catalog: Catalog, *, max_years: int = 10):
        self.path = catalog.db_path
        self.data_root = catalog.data_root
        self.max_years = max(1, min(int(max_years), 10))
        self._cache_file = self.data_root / "cache" / "memories-v1.json"
        self._lock = threading.RLock()
        self._cache: OrderedDict[tuple[Any, ...], Any] = OrderedDict()
        self._revision: tuple[Any, ...] | None = None
        self._today: dt.date | None = None
        self._dirty = False
        self._epoch = 0
        self._closed = False
        self._disk = ThreadPoolExecutor(max_workers=1, thread_name_prefix="memories-cache")
        self._load: Future[None] | None = None
        self._writer: Future[None] | None = None
        self._pending: tuple[int, tuple[int, ...], list[dict[str, Any]]] | None = None
        self._loaded: dict[str, Any] | None = None
        self._disk_identity: list[Any] | None = None

    @property
    def _shutdown_futures(self) -> tuple[Future[None], ...]:
        with self._lock:
            return tuple(future for future in (self._load, self._writer) if future is not None)

    def close(self, *, timeout: float = 0.0) -> bool:
        with self._lock:
            self._closed = True
            self._disk.shutdown(wait=False)
            futures = self._shutdown_futures
        if timeout > 0:
            wait(futures, timeout=timeout)
        return all(future.done() for future in futures)

    def start_loading(self) -> Future[None] | None:
        with self._lock:
            if not self._closed and self._load is None:
                self._load = self._disk.submit(self._load_persistent)
            return self._load

    @property
    def cache_size(self) -> int:
        with self._lock:
            return len(self._cache)

    def _remember(self, key: tuple[Any, ...], value: Any) -> None:
        with self._lock:
            self._cache[key] = value
            self._cache.move_to_end(key)
            while len(self._cache) > MAX_CACHE_ENTRIES:
                # Keep a complete active 10-year discovery window (at most 20
                # day/month cards); previews are cheaper to recompute and go first.
                preview_key = next((candidate for candidate in self._cache if len(candidate) == 8), None)
                self._cache.pop(preview_key if preview_key is not None else next(iter(self._cache)))

    def _cached(self, key: tuple[Any, ...]) -> Any | None:
        with self._lock:
            value = self._cache.get(key)
            if value is None:
                return None
            self._cache.move_to_end(key)
            return value

    @staticmethod
    def _card_key(today: dt.date, kind: str, year: int, revision: tuple[int, ...]) -> tuple[Any, ...]:
        identity = today.isoformat() if kind == "day" else today.strftime("%Y-%m")
        return (identity, kind, year, *revision[:3], ALGORITHM_VERSION)

    def _database_identity(self) -> list[Any] | None:
        try:
            info = self.path.stat()
            if not info.st_ino:
                return None
            return [str(self.path.resolve()), int(info.st_dev), int(info.st_ino),
                    int(getattr(info, "st_birthtime_ns", info.st_ctime_ns if os.name == "nt" else 0))]
        except OSError:
            return None

    def _load_persistent(self) -> None:
        self._disk_identity = self._database_identity()
        if self._disk_identity is None:
            return
        try:
            with self._cache_file.open("rb") as stream:
                raw = stream.read(PERSIST_LIMIT_BYTES + 1)
            if len(raw) > PERSIST_LIMIT_BYTES:
                return
            data = json.loads(raw)
            if (not isinstance(data, dict) or data.get("version") != ALGORITHM_VERSION
                    or data.get("database") != self._disk_identity):
                return
            entries = data.get("entries")
            if not isinstance(entries, list) or len(entries) > MAX_CACHE_ENTRIES:
                return
            if all(isinstance(entry, dict) for entry in entries):
                with self._lock:
                    self._loaded = data
        except (OSError, ValueError, TypeError, AttributeError):
            return

    @staticmethod
    def _card_item(today: dt.date, kind: str, year: int, ids: list[int]) -> dict[str, Any]:
        return {"memory_type": kind, "year": year,
                "title": (f"{today.year-year}年前的今天" if kind == "day" else f"{year}年{today.month}月"),
                "selected_count": len(ids), "cover_asset_id": ids[0] if ids else None,
                "_ids": ids}

    def _queue_persist(self, today: dt.date, revision: tuple[int, ...]) -> None:
        with self._lock:
            if self._closed or self._today != today or self._revision != revision or not self._dirty:
                return
            entries = [{"date": key[0], "kind": key[1], "year": key[2], "ids": list(item["_ids"])}
                       for key, item in self._cache.items() if len(key) == 7 and "_ids" in item]
            self._pending = (self._epoch, revision, entries)
            self._dirty = False
            self.start_loading()
            if self._writer is None:
                self._writer = self._disk.submit(self._write_pending)

    def _write_pending(self) -> None:
        while True:
            with self._lock:
                pending, self._pending = self._pending, None
                if pending is None:
                    self._writer = None
                    return
            epoch, revision, entries = pending
            try:
                self._persist(epoch, revision, entries)
            except OSError as error:
                logger.warning("memories cache write failed: %s", error)
                with self._lock:
                    if epoch == self._epoch and self._pending is None:
                        self._dirty = True

    def _persist(self, epoch: int, revision: tuple[int, ...], entries: list[dict[str, Any]]) -> None:
        if self._disk_identity is None or self._database_identity() != self._disk_identity:
            return
        data = {"version": ALGORITHM_VERSION, "database": self._disk_identity,
                "revision": list(revision[:3]), "entries": entries}
        raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
        if len(raw) > PERSIST_LIMIT_BYTES:
            return
        temporary = None
        try:
            self._cache_file.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=self._cache_file.parent, prefix="memories-v1-", suffix=".tmp", delete=False,
            ) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            if self._database_identity() != self._disk_identity:
                return
            with self._lock:
                if epoch != self._epoch:
                    return
            # Only this worker can replace the file. Readers reject stale revisions
            # even if a revision change races the OS replacement.
            os.replace(temporary, self._cache_file)
            temporary = None
            with self._lock:
                self._loaded = data
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def _prepare(self, today: dt.date, revision: tuple[int, ...]) -> None:
        with self._lock:
            if self._closed or (self._today == today and self._revision == revision):
                return
            if self._revision is not None and revision[:2] < self._revision[:2]:
                return
            previous_revision, previous_day = self._revision, self._today
            self._today, self._revision = today, revision
            self._dirty = False
            self._epoch += 1
            self._pending = None
            if previous_revision != revision:
                self._cache.clear()
            else:
                self._cache = OrderedDict((k, v) for k, v in self._cache.items()
                    if len(k) == 7 and ((k[1] == "month" and k[0] == today.strftime("%Y-%m"))
                        or (k[1] == "day" and previous_day == today and k[0] == today.isoformat())))
                self._dirty = bool(self._cache)
            self._restore_cards(today, revision)

    def _restore_cards(self, today: dt.date, revision: tuple[int, ...]) -> None:
        if self._loaded is None or self._loaded.get("revision") != list(revision[:3]):
            return
        for entry in self._loaded["entries"]:
            kind, year, date = entry.get("kind"), entry.get("year"), entry.get("date")
            ids = entry.get("ids")
            if (kind not in ("day", "month") or type(year) is not int or not 1 <= year < today.year
                    or date != (today.isoformat() if kind == "day" else today.strftime("%Y-%m"))
                    or not isinstance(ids, list) or len(ids) > MAX_PREVIEW
                    or any(type(item) is not int or item <= 0 for item in ids)):
                continue
            key = self._card_key(today, kind, year, revision)
            if key not in self._cache:
                self._remember(key, self._card_item(today, kind, year, ids))

    def _get_card(self, connection: sqlite3.Connection, today: dt.date, revision: tuple[int, ...],
                  kind: str, year: int, cancelled: threading.Event | None = None) -> dict[str, Any]:
        if cancelled is not None and cancelled.is_set():
            raise MemoriesCancelled()
        key = self._card_key(today, kind, year, revision)
        item = self._cached(key)
        if item is None:
            try:
                rows = (_day_candidates(connection, year, today.month, today.day, cancelled=cancelled) if kind == "day"
                        else _month_samples(connection, year, today.month, cancelled))
            except MemoriesBudgetExceeded as error:
                raise ApiError("MEMORIES_QUERY_BUDGET", "查询繁忙或达到工作预算，请重试", status=503) from error
            if cancelled is not None and cancelled.is_set():
                raise MemoriesCancelled()
            ids = [int(row["asset_id"]) for row in rows]
            favorites = set()
            if ids:
                marks = ",".join("?" for _ in ids)
                favorites = {int(row[0]) for row in connection.execute(
                    f"SELECT asset_id FROM asset_favorites WHERE asset_id IN ({marks})", ids)}
            item = self._card_item(today, kind, year, _spread(rows, favorites=favorites))
            if cancelled is not None and cancelled.is_set():
                raise MemoriesCancelled()
            with self._lock:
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
        self._queue_persist(today, revision)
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
                with self._lock:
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
        self._queue_persist(today, revision)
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
