"""Owner-scoped catalog workers: read-only queries and explicit FTS preparation."""
from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from typing import Any

from photo_search.api.errors import ApiError
from photo_search.catalog.db import Catalog
from photo_search.catalog.errors import CATALOG_UNREADABLE, CatalogError
from photo_search.catalog.sqlite_io import connect_rw, open_readonly
from photo_search.runtime.background_slot import cancel_foreground_waits_when
from photo_search.search import perf_diagnostics

_CACHE_INIT_LOCK = threading.Lock()
_POOL_INIT_LOCK = threading.Lock()
CATALOG_WORKERS = 2
SEARCH_WORKERS = 2
MAP_COUNT_CACHE_SIZE = 64
# Effective source, processed flag, civil YYYY-MM (absent for unknown), count.
CalendarRows = tuple[tuple[str, int, str | None, int], ...]


class MapCountCache:
    """Exact counts and bounded date summaries owned by one live Catalog object.

    Keys include the map revision read inside the query's SQLite snapshot, not a
    wall-clock lifetime. Concurrent old snapshots may retain their own totals;
    they cannot replace a different snapshot's answer or retain member records.
    """

    def __init__(self) -> None:
        self._values: OrderedDict[tuple[Any, ...], int] = OrderedDict()
        self._position_summaries: OrderedDict[tuple[Any, ...], tuple[tuple[str, int], ...]] = OrderedDict()
        self._position_days: OrderedDict[tuple[Any, ...], tuple[int, ...]] = OrderedDict()
        self._calendars: OrderedDict[tuple[Any, ...], CalendarRows] = OrderedDict()
        self._building: dict[tuple[Any, ...], threading.Event] = {}
        self._lock = threading.Lock()

    def calendar_rows(self, key: tuple[Any, ...], build: Callable[[], CalendarRows] | None,
                      cancelled: threading.Event | None) -> CalendarRows | None:
        """Periods and navigation can arrive together on different reader connections."""
        while True:
            if cancelled is not None and cancelled.is_set():
                raise CancelledError()
            with self._lock:
                if key in self._calendars:
                    self._calendars.move_to_end(key)
                    return self._calendars[key]
                if build is None:
                    return None
                ready = self._building.get(key)
                if ready is None:
                    ready = self._building[key] = threading.Event()
                    break
            # Never wait with the cache lock held. Retry on our own snapshot if
            # the other reader failed or was disconnected during aggregation.
            ready.wait(0.05)
        try:
            rows = build()
            if len(rows) <= 3602:  # three dated sources per month plus two unknown states
                with self._lock:
                    self._calendars[key] = rows
                    while len(self._calendars) > 8:
                        self._calendars.popitem(last=False)
            return rows
        finally:
            with self._lock:
                self._building.pop(key).set()

    def get(self, key: tuple[Any, ...]) -> int | None:
        with self._lock:
            value = self._values.get(key)
            if value is not None:
                self._values.move_to_end(key)
            return value

    def put(self, key: tuple[Any, ...], total: int) -> None:
        with self._lock:
            self._values[key] = int(total)
            self._values.move_to_end(key)
            while len(self._values) > MAP_COUNT_CACHE_SIZE:
                self._values.popitem(last=False)

    def position_summary(self, key: tuple[Any, ...]) -> tuple[tuple[str, int], ...] | None:
        with self._lock:
            value = self._position_summaries.get(key)
            if value is not None:
                self._position_summaries.move_to_end(key)
            return value

    def put_position_summary(self, key: tuple[Any, ...], value: tuple[tuple[str, int], ...]) -> None:
        if len(value) > 1200:
            return
        with self._lock:
            self._position_summaries[key] = value
            self._position_summaries.move_to_end(key)
            while len(self._position_summaries) > 8:
                self._position_summaries.popitem(last=False)

    def position_days(self, key: tuple[Any, ...]) -> tuple[int, ...] | None:
        with self._lock:
            value = self._position_days.get(key)
            if value is not None:
                self._position_days.move_to_end(key)
            return value

    def put_position_days(self, key: tuple[Any, ...], value: tuple[int, ...]) -> None:
        with self._lock:
            self._position_days[key] = value
            self._position_days.move_to_end(key)
            while len(self._position_days) > 8:
                self._position_days.popitem(last=False)


def map_count_cache(catalog: Catalog) -> MapCountCache:
    # No path-keyed/process-global cache: another Catalog at the same revision,
    # even after restoring a different DB at the same path, starts independently.
    with _CACHE_INIT_LOCK:
        cache = getattr(catalog, "_map_count_cache", None)
        if cache is None:
            cache = MapCountCache()
            catalog._map_count_cache = cache
        return cache


class _Request:
    def __init__(self) -> None:
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.connection: sqlite3.Connection | None = None

    def cancel(self) -> None:
        self.cancelled.set()
        # SQLite explicitly permits interrupt from another thread. The lock keeps
        # interruption from racing connection.close on its owning worker thread.
        with self.lock:
            if self.connection is not None:
                self.connection.interrupt()


class _CatalogWorkers:
    def __init__(self, owner: Catalog) -> None:
        self.path, self.data_root = owner.db_path, owner.data_root
        self.clock, self.lease_seconds = owner.clock, owner.lease_seconds
        self.count_cache = map_count_cache(owner)
        self._executor = ThreadPoolExecutor(
            max_workers=CATALOG_WORKERS, thread_name_prefix="catalog-worker",
        )
        # Encoding and index calls can outlive the request that started them.
        # They must not occupy the threads used for paging and progress reads.
        self._search_executor = ThreadPoolExecutor(
            max_workers=SEARCH_WORKERS, thread_name_prefix="catalog-search",
        )
        self._lock = threading.RLock()
        self._closed = False
        self._requests: dict[Future[Any], _Request] = {}

    def submit(self, query: Callable[..., Any], args: tuple[Any, ...],
               kwargs: dict[str, Any], *, projection: bool, search: bool = False) -> tuple[Future[Any], _Request]:
        request = _Request()
        with self._lock:
            if self._closed:
                raise CatalogError(CATALOG_UNREADABLE, "catalog workers are closed")
            metrics = kwargs.get("perf_metrics")
            submitted_at = time.perf_counter() if isinstance(metrics, dict) else None
            executor = self._search_executor if search else self._executor
            future = executor.submit(
                self._run, request, query, args, kwargs, projection, submitted_at,
            )
            self._requests[future] = request
        # A finished Future calls back inline, so never register while holding the pool lock.
        future.add_done_callback(self._finished)
        return future, request

    def _finished(self, future: Future[Any]) -> None:
        with self._lock:
            self._requests.pop(future, None)

    def _run(self, request: _Request, query: Callable[..., Any], args: tuple[Any, ...],
             kwargs: dict[str, Any], projection: bool,
             submitted_at: float | None = None) -> Any:
        if request.cancelled.is_set():
            raise CancelledError()
        metrics = kwargs.get("perf_metrics")
        if isinstance(metrics, dict) and submitted_at is not None:
            perf_diagnostics.add_duration(
                metrics, "catalog_queue_ms", (time.perf_counter() - submitted_at) * 1000,
            )
        # No migration or journal-mode change in a request worker. Live readers
        # must observe WAL commits even if no WAL existed at submission time.
        connection = None
        worker = None
        open_started = time.perf_counter() if isinstance(metrics, dict) else 0.0
        try:
            connection = (connect_rw(self.path, create=False) if projection
                          else open_readonly(self.path, immutable=False))
            with request.lock:
                request.connection = connection
                if request.cancelled.is_set():
                    raise CancelledError()
            connection.isolation_level = None
            connection.set_progress_handler(lambda: int(request.cancelled.is_set()), 10_000)
            worker = Catalog(
                connection, db_path=self.path, data_root=self.data_root,
                clock=self.clock, lease_seconds=self.lease_seconds,
            )
            worker._map_count_cache = self.count_cache
            worker._catalog_cancel_event = request.cancelled
            if isinstance(metrics, dict):
                connection.set_trace_callback(perf_diagnostics.sql_trace_callback(metrics))
                perf_diagnostics.add_duration(
                    metrics, "catalog_open_ms", (time.perf_counter() - open_started) * 1000,
                )
            with cancel_foreground_waits_when(request.cancelled.is_set):
                return query(worker, *args, **kwargs)
        finally:
            if isinstance(metrics, dict):
                if connection is not None:
                    metrics["catalog_connection_count"] = int(
                        metrics.get("catalog_connection_count", 0)
                    ) + 1
            close_started = time.perf_counter() if isinstance(metrics, dict) else 0.0
            with request.lock:
                try:
                    # Closing also rolls back an unfinished projection transaction.
                    if worker is None and connection is not None:
                        connection.close()
                    elif worker is not None:
                        worker.close()
                finally:
                    request.connection = None
            if isinstance(metrics, dict):
                perf_diagnostics.add_duration(
                    metrics, "catalog_close_ms", (time.perf_counter() - close_started) * 1000,
                )

    def close(self) -> None:
        with self._lock:
            self._closed = True
            pending = list(self._requests.items())
        for future, request in pending:
            request.cancel()
            future.cancel()
        # This must finish before Catalog.close returns and the app releases its
        # data-root lease. It does not shut down another Catalog's worker pool.
        self._executor.shutdown(wait=True, cancel_futures=True)
        self._search_executor.shutdown(wait=True, cancel_futures=True)


def _workers(catalog: Catalog) -> _CatalogWorkers:
    with _POOL_INIT_LOCK:
        pool = getattr(catalog, "_catalog_workers", None)
        if pool is None:
            pool = _CatalogWorkers(catalog)
            try:
                catalog.add_close_callback(pool.close)
            except BaseException:
                pool.close()
                raise
            catalog._catalog_workers = pool
        return pool


class SourceDetailReads:
    """One app's source detail admission, owned by its API event loop.

    Permit one detail to occupy the shared pool and queue the next two outside it.
    The slot follows the executor Future, including cleanup after an HTTP abort.
    """

    _MAX_WAITING = 2

    def __init__(self) -> None:
        self._active = False
        self._closed = False
        self._waiting: deque[asyncio.Future[bool]] = deque()

    async def read(self, catalog: Catalog, query: Callable[..., Any], *args: Any,
                   **kwargs: Any) -> Any:
        if self._closed:
            raise CatalogError(CATALOG_UNREADABLE, "source detail reads are closed")
        loop = asyncio.get_running_loop()
        if self._active:
            if len(self._waiting) >= self._MAX_WAITING:
                raise ApiError(
                    "SOURCE_DETAIL_BUSY", "图库明细请求较多，请稍后重试。",
                    status=503, details={"retryable": True},
                )
            ticket = loop.create_future()
            self._waiting.append(ticket)
            try:
                granted = await ticket
            except asyncio.CancelledError:
                if ticket in self._waiting:
                    self._waiting.remove(ticket)
                elif not ticket.cancelled() and ticket.result():
                    self._advance()
                raise
            if granted and self._closed:
                self._advance()
            if not granted or self._closed:
                raise CatalogError(CATALOG_UNREADABLE, "source detail reads are closed")
        else:
            self._active = True

        try:
            future, request = _workers(catalog).submit(query, args, kwargs, projection=False)
        except BaseException:
            self._advance()
            raise

        def finished(_future: Future[Any]) -> None:
            try:
                loop.call_soon_threadsafe(self._advance)
            except RuntimeError:
                if not loop.is_closed():
                    raise

        future.add_done_callback(finished)
        try:
            return await _await_catalog_future(future, request)
        except sqlite3.OperationalError as error:
            if self._closed and getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                raise CatalogError(CATALOG_UNREADABLE, "source detail reads are closed") from error
            raise

    def _advance(self) -> None:
        while self._waiting:
            ticket = self._waiting.popleft()
            if not ticket.cancelled():
                ticket.set_result(True)
                return
        self._active = False

    def close(self) -> None:
        self._closed = True
        while self._waiting:
            ticket = self._waiting.popleft()
            if not ticket.cancelled():
                ticket.set_result(False)


async def _await_catalog_future(future: Future[Any], request: _Request) -> Any:
    try:
        return await asyncio.wrap_future(future)
    except asyncio.CancelledError:
        request.cancel()
        future.cancel()
        raise


async def _run_catalog_work(catalog: Catalog, query: Callable[..., Any], args: tuple[Any, ...],
                            kwargs: dict[str, Any], *, projection: bool) -> Any:
    future, request = _workers(catalog).submit(
        query, args, kwargs, projection=projection)
    return await _await_catalog_future(future, request)


async def run_catalog_read(catalog: Catalog, query: Callable[..., Any], *args: Any,
                           **kwargs: Any) -> Any:
    """Run a query on a thread-owned, genuinely read-only connection."""
    return await _run_catalog_work(catalog, query, args, kwargs, projection=False)


async def run_catalog_projection(catalog: Catalog, prepare: Callable[..., Any], *args: Any,
                                 **kwargs: Any) -> Any:
    """Run controlled FTS catch-up on an existing DB, separate from read queries.

    The callable must validate before writing and use explicit short Catalog.write
    transactions. A subsequent run_catalog_read opens a fresh validated snapshot.
    """
    return await _run_catalog_work(catalog, prepare, args, kwargs, projection=True)


async def run_catalog_search(catalog: Catalog, query: Callable[..., Any], *args: Any,
                             **kwargs: Any) -> Any:
    """Run a search with its own connection, bounded workers and shutdown ownership.

    Search services may catch up FTS in short Catalog.write transactions before their
    own read snapshots. They never share the request thread's SQLite connection. The
    owner drains running model calls and closes this connection before releasing its lease.
    """
    future, request = _workers(catalog).submit(query, args, kwargs, projection=True, search=True)
    return await _await_catalog_future(future, request)
