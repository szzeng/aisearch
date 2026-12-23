"""Bounded candidate reads for photo-event discovery.

This module is a building block only: no routes or background jobs are registered here.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass

from photo_search.catalog.image_policy import image_location_sql, photo_asset_sql

BATCH_SIZE = 400
SQL_BUDGET_SECONDS = 0.075


class EventScanInterrupted(Exception):
    """The request was cancelled; the caller must not persist this batch."""


class EventScanBudgetExceeded(Exception):
    """A batch exceeded its SQLite budget; the caller must not persist its cursor."""


@dataclass(frozen=True)
class ScanBatch:
    # Each tuple contains (asset_id, effective_time_sort, latitude, longitude).
    eligible: tuple[tuple[int, int, float | None, float | None], ...]
    scanned: int
    cursor: tuple[int, int] | None
    exhausted: bool


def read_scan_batch(
    connection: sqlite3.Connection,
    low: int,
    high: int,
    *,
    cursor: tuple[int, int] | None = None,
    limit: int = BATCH_SIZE,
    cancelled: threading.Event | None = None,
) -> ScanBatch:
    """Inspect at most 400 time-index entries, including ineligible entries.

    The cursor refers to the last *inspected* candidate. Filtering before LIMIT
    can scan arbitrarily many ineligible entries and retry the same timeout forever.
    The caller must pass the worker cancellation event and handle SQLite busy errors,
    revision validation, and atomic cache publication. This replaces any existing
    progress handler with the worker cancellation handler on return.
    """
    if not 1 <= limit <= BATCH_SIZE:
        raise ValueError("invalid scan limit")
    if low < 0 or high <= low:
        raise ValueError("invalid scan range")
    if cursor is not None and (len(cursor) != 2 or not low <= cursor[0] < high or not 1 <= cursor[1] <= 2**63 - 1):
        raise ValueError("invalid scan cursor")
    if cancelled is not None and cancelled.is_set():
        raise EventScanInterrupted()
    photo, params = photo_asset_sql(asset_alias="a")
    assert not params
    boundary = " AND (e.effective_time_sort,e.asset_id) < (?,?)" if cursor else ""
    sql = (
        "WITH candidates AS MATERIALIZED ("
        "SELECT e.asset_id,e.effective_time_sort,e.effective_time_source "
        "FROM asset_effective_times e INDEXED BY idx_effective_time_sort "
        "WHERE e.effective_time_sort>=? AND e.effective_time_sort<?" + boundary +
        " ORDER BY e.effective_time_sort DESC,e.asset_id DESC LIMIT ?) "
        "SELECT c.asset_id,c.effective_time_sort,"
        "(c.effective_time_source='CAPTURE' AND a.state='ACTIVE' AND "
        "EXISTS (SELECT 1 FROM file_locations p INDEXED BY idx_file_locations_present_asset "
        "WHERE p.asset_id=a.asset_id AND p.availability='PRESENT' AND " + image_location_sql("p") + ") "
        "AND " + photo + ") AS eligible,g.latitude,g.longitude "
        "FROM candidates c JOIN assets a ON a.asset_id=c.asset_id "
        "LEFT JOIN asset_geo_facts g ON g.asset_id=a.asset_id AND g.status='VALID' "
        "AND g.datum_status IN ('WGS84','ASSUMED_WGS84') AND g.input_revision=a.sha256 "
        "ORDER BY c.effective_time_sort DESC,c.asset_id DESC"
    )
    args = (low, high, *(cursor or ()), limit)
    deadline = time.monotonic() + SQL_BUDGET_SECONDS
    timed_out = False

    def progress() -> int:
        nonlocal timed_out
        if cancelled is not None and cancelled.is_set():
            return 1
        timed_out = time.monotonic() >= deadline
        return int(timed_out)

    connection.set_progress_handler(progress, 1000)
    try:
        rows = connection.execute(sql, args).fetchall()
        if cancelled is not None and cancelled.is_set():
            raise EventScanInterrupted()
        if time.monotonic() >= deadline:
            raise EventScanBudgetExceeded()
    except sqlite3.OperationalError as error:
        if cancelled is not None and cancelled.is_set():
            raise EventScanInterrupted() from error
        if timed_out:
            raise EventScanBudgetExceeded() from error
        raise
    finally:
        # run_catalog_read uses this cancellation handler on its worker connection.
        if cancelled is not None:
            connection.set_progress_handler(lambda: int(cancelled.is_set()), 10_000)
        else:
            connection.set_progress_handler(None, 0)
    eligible = tuple((int(row[0]), int(row[1]), row[3], row[4]) for row in rows if row[2])
    next_cursor = (int(rows[-1][1]), int(rows[-1][0])) if rows else cursor
    return ScanBatch(eligible, len(rows), next_cursor, len(rows) < limit)

@dataclass(frozen=True)
class LocationChunk:
    """Continuation for a single pathological asset's registered paths."""

    has_present_image: bool
    next_location_id: int
    exhausted: bool


def read_location_chunk(
    connection: sqlite3.Connection,
    asset_id: int,
    after_location_id: int = 0,
    *,
    cancelled: threading.Event | None = None,
) -> LocationChunk:
    """Inspect at most 400 paths of one asset; usable after a batch times out.

    The caller persists this path continuation as scan state, and only advances the
    time/asset cursor after finding an image or exhausting paths. An image with a
    PRESENT location implies the ordinary photo_asset_sql predicate as well.
    """
    from photo_search.catalog.image_policy import is_image_path

    if not 1 <= asset_id <= 2**63 - 1 or not 0 <= after_location_id <= 2**63 - 1:
        raise ValueError("invalid location continuation")
    if cancelled is not None and cancelled.is_set():
        raise EventScanInterrupted()
    deadline = time.monotonic() + SQL_BUDGET_SECONDS
    timed_out = False

    def progress() -> int:
        nonlocal timed_out
        if cancelled is not None and cancelled.is_set():
            return 1
        timed_out = time.monotonic() >= deadline
        return int(timed_out)

    connection.set_progress_handler(progress, 1000)
    try:
        rows = connection.execute(
            "SELECT location_id,availability,relative_path FROM file_locations "
            "INDEXED BY idx_file_locations_asset WHERE asset_id=? AND location_id>? "
            "ORDER BY location_id LIMIT ?", (asset_id, after_location_id, BATCH_SIZE),
        ).fetchall()
        if cancelled is not None and cancelled.is_set():
            raise EventScanInterrupted()
        if time.monotonic() >= deadline:
            raise EventScanBudgetExceeded()
    except sqlite3.OperationalError as error:
        if cancelled is not None and cancelled.is_set():
            raise EventScanInterrupted() from error
        if timed_out:
            raise EventScanBudgetExceeded() from error
        raise
    finally:
        if cancelled is not None:
            connection.set_progress_handler(lambda: int(cancelled.is_set()), 10_000)
        else:
            connection.set_progress_handler(None, 0)
    matched = any(row[1] == 'PRESENT' and is_image_path(row[2]) for row in rows)
    return LocationChunk(matched, int(rows[-1][0]) if rows else after_location_id, len(rows) < BATCH_SIZE)


def next_scan_candidate(connection: sqlite3.Connection, low: int, high: int,
                        cursor: tuple[int, int] | None = None, *,
                        cancelled: threading.Event | None = None) -> tuple | None:
    """Find one index candidate for the resumable exceptional path."""
    if cancelled is not None and cancelled.is_set():
        raise EventScanInterrupted()
    boundary = ' AND (e.effective_time_sort,e.asset_id)<(?,?)' if cursor else ''
    deadline = time.monotonic() + SQL_BUDGET_SECONDS
    timed_out = False

    def progress() -> int:
        nonlocal timed_out
        if cancelled is not None and cancelled.is_set():
            return 1
        timed_out = time.monotonic() >= deadline
        return int(timed_out)

    connection.set_progress_handler(progress, 1000)
    try:
        row = connection.execute(
            'SELECT e.asset_id,e.effective_time_sort,e.effective_time_source,a.state,g.latitude,g.longitude '
            'FROM asset_effective_times e INDEXED BY idx_effective_time_sort '
            'CROSS JOIN assets a ON a.asset_id=e.asset_id '
            "LEFT JOIN asset_geo_facts g ON g.asset_id=a.asset_id AND g.status='VALID' "
            "AND g.datum_status IN ('WGS84','ASSUMED_WGS84') AND g.input_revision=a.sha256 "
            'WHERE e.effective_time_sort>=? AND e.effective_time_sort<?' + boundary +
            ' ORDER BY e.effective_time_sort DESC,e.asset_id DESC LIMIT 1',
            (low, high, *(cursor or ())),
        ).fetchone()
        if cancelled is not None and cancelled.is_set():
            raise EventScanInterrupted()
        if time.monotonic() >= deadline:
            raise EventScanBudgetExceeded()
        return row
    except sqlite3.OperationalError as error:
        if cancelled is not None and cancelled.is_set():
            raise EventScanInterrupted() from error
        if timed_out:
            raise EventScanBudgetExceeded() from error
        raise
    finally:
        if cancelled is not None:
            connection.set_progress_handler(lambda: int(cancelled.is_set()), 10_000)
        else:
            connection.set_progress_handler(None, 0)
