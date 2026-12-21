"""Thread-owned media generation shared by on-demand requests and cover warming."""

from __future__ import annotations

import sqlite3
import threading
from typing import Any, Callable

from photo_search.api.errors import ApiError
from photo_search.catalog.errors import CatalogError
from photo_search.catalog.sqlite_io import open_readonly
from photo_search.ingestion.service import CatalogService
from photo_search.media.pipeline import MediaInterrupted

_MEDIA_GENERATION_SLOTS = threading.BoundedSemaphore(2)
_BACKGROUND_MEDIA_GENERATION_SLOTS = threading.BoundedSemaphore(2)
_RAW_MEDIA_GENERATION_SLOTS = threading.BoundedSemaphore(2)
_MEDIA_GENERATION_CONDITION = threading.Condition()
_MEDIA_GENERATION_INFLIGHT: set[tuple[str, int]] = set()


class _MediaCatalogReader:
    """Minimal thread-owned catalog view used by read-only media generation."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def read_all(self, sql: str, parameters: tuple = ()) -> list[sqlite3.Row]:
        return list(self.connection.execute(sql, parameters).fetchall())


def generate_one(service: Any, asset_id: int, kind: str) -> None:
    """Run the frozen P1-03 single-asset pipeline; per-asset failures become 409s."""
    try:
        service.generate_media(kind, asset_ids=[int(asset_id)], limit=1)
    except MediaInterrupted as interrupted:
        code = "MEDIA_RAW_LANE_REQUIRED" if str(interrupted) == "RAW_LANE_REQUIRED" else "MEDIA_INTERRUPTED"
        raise ApiError(code, str(interrupted)) from interrupted
    except CatalogError as error:
        raise ApiError(error.code, error.message, details=error.details) from error


def generate_one_in_worker(
    service: Any,
    asset_id: int,
    kind: str,
    *,
    generator: Callable[[Any, int, str], None] = generate_one,
    stop: threading.Event | None = None,
    foreground: bool = True,
    raw_lane: bool | None = None,
) -> None:
    """Generate with a thread-owned RO catalog connection and bounded single-flight."""
    key = (str(kind), int(asset_id))
    def check_stop() -> None:
        if stop is not None and stop.is_set():
            raise ApiError("MEDIA_INTERRUPTED", "media generation stopped during shutdown")

    with _MEDIA_GENERATION_CONDITION:
        while key in _MEDIA_GENERATION_INFLIGHT:
            check_stop()
            _MEDIA_GENERATION_CONDITION.wait(timeout=0.1 if stop is not None else None)
        check_stop()
        _MEDIA_GENERATION_INFLIGHT.add(key)
    try:
        if foreground:
            slots = _RAW_MEDIA_GENERATION_SLOTS if raw_lane is True else _MEDIA_GENERATION_SLOTS
        else:
            slots = _BACKGROUND_MEDIA_GENERATION_SLOTS
        while not slots.acquire(timeout=0.1):
            check_stop()
        try:
            check_stop()
            try:
                connection = open_readonly(service.catalog.db_path)
            except CatalogError as error:
                raise ApiError(error.code, error.message, details=error.details) from error
            try:
                reader = _MediaCatalogReader(connection)
                worker_service = CatalogService(
                    reader,  # type: ignore[arg-type] -- media generation only reads this view
                    data_root=service.data_root,
                    disk_usage=service.disk_usage,
                    wall_clock_ms=service.wall_clock_ms,
                )
                from photo_search.media.raw_cr2 import BACKGROUND, FOREGROUND, scheduling_context

                def check_raw_stop() -> None:
                    if stop is not None and stop.is_set():
                        raise MediaInterrupted("media generation stopped during shutdown")

                with scheduling_context(FOREGROUND if foreground else BACKGROUND, check_raw_stop,
                                        allow_raw=raw_lane is not False or not foreground):
                    generator(worker_service, int(asset_id), str(kind))
            finally:
                connection.close()
        finally:
            slots.release()
    finally:
        with _MEDIA_GENERATION_CONDITION:
            _MEDIA_GENERATION_INFLIGHT.discard(key)
            _MEDIA_GENERATION_CONDITION.notify_all()
