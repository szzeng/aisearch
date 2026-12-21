"""Pure rules for selecting an asset's effective time.

File timestamps are instants in nanoseconds; the caller supplies the library's
persisted fixed offset. Capture keys retain the existing civil-time semantics.
This module does not read files, write a catalog, or enable the new time system.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass

from photo_search.taken_time import contract

CAPTURE = "CAPTURE"
FILE_CREATION = "FILE_CREATION"
FILE_MTIME = "FILE_MTIME"
UNKNOWN = "UNKNOWN"



@dataclass(frozen=True)
class EffectiveTime:
    sort_key: int | None
    source: str
    processed: bool


def _file_key(timestamp_ns: int, offset_minutes: int) -> int | None:
    """Convert a positive Unix timestamp to the library's fixed civil-time basis."""
    if isinstance(timestamp_ns, bool) or not isinstance(timestamp_ns, int) or timestamp_ns <= 0:
        return None
    try:
        seconds, nanos = divmod(timestamp_ns, 1_000_000_000)
        value = dt.datetime(1970, 1, 1) + dt.timedelta(
            seconds=seconds, microseconds=nanos // 1000, minutes=offset_minutes
        )
    except (OverflowError, ValueError, TypeError):
        return None
    return contract.civil_key(
        value.year, value.month, value.day, value.hour, value.minute, value.second,
        value.microsecond // 1000,
    )


def select_effective_time(
    *,
    capture_source: str | None,
    capture_sort: int | None,
    capture_trusted: bool,
    metadata_processed: bool,
    locations: Iterable[tuple[int | None, int | None]],
    offset_minutes: int,
) -> EffectiveTime:
    """Select trusted capture or the earliest valid file instant across locations.

    ``locations`` must contain the catalog's confirmed locations, including those
    temporarily offline. Callers must validate metadata version, video input revision,
    probe status and recorded video capture fields before setting capture_trusted.
    On ties creation wins to make the selected source deterministic.
    """
    if (isinstance(offset_minutes, bool) or not isinstance(offset_minutes, int)
            or not contract.MIN_OFFSET_MINUTES <= offset_minutes <= contract.MAX_OFFSET_MINUTES):
        raise ValueError("fixed time offset is outside the supported range")
    if (capture_trusted and capture_source in (*contract.CAPTURE_SOURCES, "VIDEO_CONTAINER")
            and isinstance(capture_sort, int) and not isinstance(capture_sort, bool)
            and 0 <= capture_sort <= contract.MAX_SORT_KEY):
        return EffectiveTime(capture_sort, CAPTURE, metadata_processed)

    best: tuple[int, int, int, str] | None = None
    for created_ns, mtime_ns in locations:
        for instant, rank, source in ((created_ns, 0, FILE_CREATION), (mtime_ns, 1, FILE_MTIME)):
            key = _file_key(instant, offset_minutes)
            if key is not None:
                candidate = (instant, rank, key, source)
                if best is None or candidate[:2] < best[:2]:
                    best = candidate
    if best is not None:
        return EffectiveTime(best[2], best[3], metadata_processed)
    return EffectiveTime(None, UNKNOWN, metadata_processed)
