"""Thread-owned media generation shared by on-demand requests and cover warming."""

from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable

from photo_search.api.errors import ApiError
from photo_search.catalog.db import Catalog
from photo_search.catalog.errors import CatalogError
from photo_search.catalog.sqlite_io import open_readonly
from photo_search.ingestion.service import CatalogService
from photo_search.media.pipeline import MediaInterrupted

_MEDIA_GENERATION_SLOTS = threading.BoundedSemaphore(2)
_BACKGROUND_MEDIA_GENERATION_SLOTS = threading.BoundedSemaphore(2)
_RAW_MEDIA_GENERATION_SLOTS = threading.BoundedSemaphore(2)
_MEDIA_GENERATION_CONDITION = threading.Condition()


class _GenerationTask:
    def __init__(self, foreground: bool, raw_lane: bool | None) -> None:
        self.promoted = threading.Event()
        if foreground:
            self.promoted.set()
        self.raw_lane = raw_lane
        self.state = "waiting_media"
        self.done = False
        self.succeeded = False


_MEDIA_GENERATION_INFLIGHT: dict[tuple[str, str, str, int], _GenerationTask] = {}


def _generation_key(service: Any, asset_id: int, kind: str) -> tuple[str, str, str, int]:
    return (os.path.normcase(os.path.abspath(service.catalog.db_path)),
            os.path.normcase(os.path.abspath(service.data_root)), str(kind), int(asset_id))


class _MediaCatalogReader:
    """Minimal thread-owned catalog view used by read-only media generation."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def read_all(self, sql: str, parameters: tuple = ()) -> list[sqlite3.Row]:
        return list(self.connection.execute(sql, parameters).fetchall())

    def read_one(self, sql: str, parameters: tuple = ()) -> sqlite3.Row | None:
        return self.connection.execute(sql, parameters).fetchone()


def check_media_source(db_path: Path, check: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run media checks on a worker-owned read-only catalog, including snapshots."""
    connection = open_readonly(db_path, immutable=False)
    try:
        catalog = Catalog(connection, db_path=db_path)
    except BaseException:
        connection.close()
        raise
    with catalog:
        return check(catalog, *args, **kwargs)


def generate_one(service: Any, asset_id: int, kind: str) -> bool:
    """Run the frozen P1-03 single-asset pipeline; per-asset failures become 409s."""
    try:
        summary = service.generate_media(kind, asset_ids=[int(asset_id)], limit=1)
        return bool(summary["generated"] or summary["already_published"])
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
    generator: Callable[[Any, int, str], bool | None] = generate_one,
    stop: threading.Event | None = None,
    foreground: bool = True,
    raw_lane: bool | None = None,
) -> None:
    """Generate with a thread-owned RO catalog connection and bounded single-flight."""
    key = _generation_key(service, asset_id, kind)

    def check_stop() -> None:
        if stop is not None and stop.is_set():
            raise ApiError("MEDIA_INTERRUPTED", "media generation stopped during shutdown")

    with _MEDIA_GENERATION_CONDITION:
        while (task := _MEDIA_GENERATION_INFLIGHT.get(key)) is not None:
            check_stop()
            if foreground:
                if raw_lane is True:
                    task.raw_lane = True
                from photo_search.media.raw_cr2 import wake_scheduler

                wake_scheduler(task.promoted)
            while not task.done:
                check_stop()
                _MEDIA_GENERATION_CONDITION.wait(timeout=0.1 if stop is not None else None)
            check_stop()
            if task.succeeded:
                return  # The caller rechecks the published artifact state.
        check_stop()
        task = _GenerationTask(foreground, raw_lane)
        _MEDIA_GENERATION_INFLIGHT[key] = task
    try:
        def desired_slots() -> threading.BoundedSemaphore:
            if task.promoted.is_set():
                return _RAW_MEDIA_GENERATION_SLOTS if task.raw_lane is True else _MEDIA_GENERATION_SLOTS
            return _BACKGROUND_MEDIA_GENERATION_SLOTS

        while True:
            with _MEDIA_GENERATION_CONDITION:
                slots = desired_slots()
            if slots.acquire(timeout=0.1):
                # Promotion and this decision are serialized with single-flight
                # registration. Do not retain a slot from an obsolete lane
                # when promotion was already registered.
                with _MEDIA_GENERATION_CONDITION:
                    retry = slots is not desired_slots()
                if not retry:
                    break
                slots.release()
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

                task.state = "generating"
                with scheduling_context(FOREGROUND if foreground else BACKGROUND, check_raw_stop,
                                        allow_raw=raw_lane is not False or not foreground,
                                        promotion=task.promoted, state_change=lambda value: setattr(task, "state", value)):
                    result = generator(worker_service, int(asset_id), str(kind))
            finally:
                connection.close()
        finally:
            slots.release()
        # The real pipeline returns False when no artifact was published. None
        # preserves the existing contract for injected generators and wrappers.
        task.succeeded = result is not False
    finally:
        with _MEDIA_GENERATION_CONDITION:
            task.state = "finished"
            task.done = True
            if _MEDIA_GENERATION_INFLIGHT.get(key) is task:
                del _MEDIA_GENERATION_INFLIGHT[key]
            _MEDIA_GENERATION_CONDITION.notify_all()
