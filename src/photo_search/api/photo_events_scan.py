"""Bounded candidate reads for photo-event discovery.

This module is a building block only: no routes or background jobs are registered here.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass

from photo_search.catalog.video import is_supported_video_path, media_location_sql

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
    backwards: bool = False,
    inclusive: bool = False,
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
    operator = ('>=' if inclusive else '>') if backwards else ('<=' if inclusive else '<')
    boundary = f" AND (e.effective_time_sort,e.asset_id) {operator} (?,?)" if cursor else ""
    direction = 'ASC' if backwards else 'DESC'
    sql = (
        "WITH candidates AS MATERIALIZED ("
        "SELECT e.asset_id,e.effective_time_sort,e.effective_time_source "
        "FROM asset_effective_times e INDEXED BY idx_effective_time_sort "
        "WHERE e.effective_time_sort>=? AND e.effective_time_sort<?" + boundary +
        f" ORDER BY e.effective_time_sort {direction},e.asset_id {direction} LIMIT ?) "
        "SELECT c.asset_id,c.effective_time_sort,"
        "(c.effective_time_source='CAPTURE' AND a.state='ACTIVE' AND "
        "EXISTS (SELECT 1 FROM file_locations p INDEXED BY idx_file_locations_present_asset "
        "WHERE p.asset_id=a.asset_id AND p.availability='PRESENT' AND " + media_location_sql("p") + ")) AS eligible,"
        "CASE WHEN v.asset_id IS NOT NULL THEN CASE WHEN v.geo_status='VALID' AND v.datum_status='ASSUMED_WGS84' THEN v.latitude END ELSE g.latitude END,"
        "CASE WHEN v.asset_id IS NOT NULL THEN CASE WHEN v.geo_status='VALID' AND v.datum_status='ASSUMED_WGS84' THEN v.longitude END ELSE g.longitude END "
        "FROM candidates c JOIN assets a ON a.asset_id=c.asset_id "
        "LEFT JOIN asset_video_metadata v ON v.asset_id=a.asset_id AND v.input_revision=a.sha256 AND v.probe_status IN ('READY','UNSUPPORTED') "
        "LEFT JOIN asset_geo_facts g ON g.asset_id=a.asset_id AND g.status='VALID' "
        "AND g.datum_status IN ('WGS84','ASSUMED_WGS84') AND g.input_revision=a.sha256 "
        f"ORDER BY c.effective_time_sort {direction},c.asset_id {direction}"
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
    if backwards:
        eligible = tuple(reversed(eligible))
    next_cursor = (int(rows[-1][1]), int(rows[-1][0])) if rows else cursor
    return ScanBatch(eligible, len(rows), next_cursor, len(rows) < limit)

@dataclass(frozen=True)
class LocationChunk:
    """Continuation for a single asset's registered media paths."""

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
    PRESENT location must be an image or a supported MP4.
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
    matched = any(row[1] == 'PRESENT' and (is_image_path(row[2]) or is_supported_video_path(row[2])) for row in rows)
    return LocationChunk(matched, int(rows[-1][0]) if rows else after_location_id, len(rows) < BATCH_SIZE)


def has_present_image(connection: sqlite3.Connection, asset_id: int, *,
                      cancelled: threading.Event | None = None) -> bool:
    """Check the existing present-image predicate with the same bounded SQL budget."""
    if not 1 <= asset_id <= 2**63 - 1:
        raise ValueError('invalid asset id')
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
        result = connection.execute(
            'SELECT EXISTS (SELECT 1 FROM file_locations p INDEXED BY idx_file_locations_present_asset '
            "WHERE p.asset_id=? AND p.availability='PRESENT' AND " + media_location_sql('p') + ')',
            (asset_id,),
        ).fetchone()
        if cancelled is not None and cancelled.is_set():
            raise EventScanInterrupted()
        if time.monotonic() >= deadline:
            raise EventScanBudgetExceeded()
        return bool(result[0])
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


def next_scan_candidate(connection: sqlite3.Connection, low: int, high: int,
                        cursor: tuple[int, int] | None = None, *,
                        cancelled: threading.Event | None = None,
                        backwards: bool = False, inclusive: bool = False) -> tuple | None:
    """Find one index candidate for the resumable exceptional path."""
    if cancelled is not None and cancelled.is_set():
        raise EventScanInterrupted()
    operator = ('>=' if inclusive else '>') if backwards else ('<=' if inclusive else '<')
    boundary = f' AND (e.effective_time_sort,e.asset_id){operator}(?,?)' if cursor else ''
    direction = 'ASC' if backwards else 'DESC'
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
            "SELECT e.asset_id,e.effective_time_sort,e.effective_time_source,a.state,"
            "CASE WHEN v.asset_id IS NOT NULL THEN CASE WHEN v.geo_status='VALID' AND v.datum_status='ASSUMED_WGS84' THEN v.latitude END ELSE g.latitude END,"
            "CASE WHEN v.asset_id IS NOT NULL THEN CASE WHEN v.geo_status='VALID' AND v.datum_status='ASSUMED_WGS84' THEN v.longitude END ELSE g.longitude END "
            'FROM asset_effective_times e INDEXED BY idx_effective_time_sort '
            'CROSS JOIN assets a ON a.asset_id=e.asset_id '
            "LEFT JOIN asset_video_metadata v ON v.asset_id=a.asset_id AND v.input_revision=a.sha256 AND v.probe_status IN ('READY','UNSUPPORTED') "
        "LEFT JOIN asset_geo_facts g ON g.asset_id=a.asset_id AND g.status='VALID' "
            "AND g.datum_status IN ('WGS84','ASSUMED_WGS84') AND g.input_revision=a.sha256 "
            'WHERE e.effective_time_sort>=? AND e.effective_time_sort<?' + boundary +
            f' ORDER BY e.effective_time_sort {direction},e.asset_id {direction} LIMIT 1',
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


def classify_video_ids(connection: sqlite3.Connection, asset_ids: list[int], *,
                       cancelled: threading.Event | None = None) -> set[int]:
    """Classify one bounded event page under the same SQL and cancellation budget."""
    from photo_search.catalog.video import media_filter_sql

    if not asset_ids:
        return set()
    if len(asset_ids) > 100:
        raise ValueError('event member page is too large')
    if cancelled is not None and cancelled.is_set():
        raise EventScanInterrupted()
    predicate, parameters = media_filter_sql(media_type='video')
    marks = ','.join('?' for _ in asset_ids)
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
            f'SELECT a.asset_id FROM assets a WHERE a.asset_id IN ({marks}) AND {predicate}',
            (*asset_ids, *parameters)).fetchall()
        if cancelled is not None and cancelled.is_set():
            raise EventScanInterrupted()
        if time.monotonic() >= deadline:
            raise EventScanBudgetExceeded()
        return {int(row[0]) for row in rows}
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


def read_people_page(connection: sqlite3.Connection, asset_ids: list[int], *,
                     cancelled: threading.Event | None = None) -> list[dict]:
    """Project people for at most one event-member page without an unbounded SQL run."""
    from photo_search.api.photo_events_enrichment import people

    if not asset_ids:
        return []
    if len(asset_ids) > 100:
        raise ValueError('event member page is too large')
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
        result = people(connection, {'preview': asset_ids}, include_details=True)
        if cancelled is not None and cancelled.is_set():
            raise EventScanInterrupted()
        if time.monotonic() >= deadline:
            raise EventScanBudgetExceeded()
        return result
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
