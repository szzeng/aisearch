"""Bounded access to Catalog's transactional event-input day revisions."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

MAX_REVISION_PAGE = 400


class EventRevisionInvalid(ValueError):
    """A tracking generation or water mark cannot be trusted."""


@dataclass(frozen=True)
class RevisionHead:
    generation: str
    revision: int


def revision_head(connection: sqlite3.Connection) -> RevisionHead:
    row = connection.execute('SELECT generation,revision FROM photo_event_tracking WHERE singleton=1').fetchone()
    if (row is None or not isinstance(row[0], str) or len(row[0]) != 32
            or any(char not in '0123456789abcdef' for char in row[0])
            or type(row[1]) is not int or row[1] < 0):
        raise EventRevisionInvalid('invalid event tracking head')
    return RevisionHead(row[0], row[1])


def changed_days(connection: sqlite3.Connection, *, head: RevisionHead,
                 after: tuple[int, int], limit: int = MAX_REVISION_PAGE) -> list[tuple[int, int]]:
    """Return (revision, civil day) in indexed order, up to a captured head.

    The caller must persist work before advancing its discovery watermark and
    recheck the head before publication. Newer changes remain for the next pass.
    """
    current = revision_head(connection)
    if (current.generation != head.generation or current.revision < head.revision
            or not isinstance(after, tuple) or len(after) != 2
            or any(type(value) is not int for value in after)
            or not 0 <= after[0] <= head.revision or after[1] < -1
            or type(limit) is not int or not 1 <= limit <= MAX_REVISION_PAGE):
        raise EventRevisionInvalid('invalid event tracking cursor or generation')
    return [(int(revision), int(day)) for revision, day in connection.execute(
        'SELECT revision,day FROM photo_event_day_revision INDEXED BY idx_photo_event_day_revision '
        'WHERE (revision,day)>(?,?) AND revision<=? ORDER BY revision,day LIMIT ?',
        (*after, head.revision, limit))]


def window_is_current(connection: sqlite3.Connection, *, head: RevisionHead,
                      low_day: int, high_day: int) -> bool:
    """Check at most 90 day records against a captured publication revision."""
    if (type(low_day) is not int or type(high_day) is not int
            or low_day < 0 or not low_day < high_day <= low_day + 90):
        raise EventRevisionInvalid('invalid event dependency window')
    current = revision_head(connection)
    if current.generation != head.generation or current.revision < head.revision:
        raise EventRevisionInvalid('tracking generation changed or Catalog was rolled back')
    row = connection.execute('SELECT 1 FROM photo_event_day_revision '
                             'WHERE day>=? AND day<? AND revision>? LIMIT 1',
                             (low_day, high_day, head.revision)).fetchone()
    return row is None


def decision_revision(connection: sqlite3.Connection) -> int:
    """Read the independent human ignore/keep presentation revision."""
    row = connection.execute('SELECT revision FROM photo_event_decision_revision WHERE singleton=1').fetchone()
    if row is None or type(row[0]) is not int or row[0] < 0:
        raise EventRevisionInvalid('invalid event decision revision')
    return row[0]


def decision_window_is_current(connection: sqlite3.Connection, *, revision: int,
                               low_day: int, high_day: int) -> bool:
    """Check decision changes in one bounded dependency window."""
    if (type(revision) is not int or revision < 0 or type(low_day) is not int or type(high_day) is not int
            or low_day < 0 or not low_day < high_day <= low_day + 90):
        raise EventRevisionInvalid('invalid event decision window')
    if decision_revision(connection) < revision:
        raise EventRevisionInvalid('event decision revision regressed')
    return connection.execute('SELECT 1 FROM photo_event_decision_day_revision '
                              'WHERE day>=? AND day<? AND revision>? LIMIT 1',
                              (low_day, high_day, revision)).fetchone() is None


def changed_decision_days(connection: sqlite3.Connection, *, generation: str, target: int,
                          after: tuple[int, int], limit: int = MAX_REVISION_PAGE) -> list[tuple[int, int]]:
    """Read human decision changes by indexed sequence without scanning assets."""
    head = revision_head(connection)
    current = decision_revision(connection)
    if (head.generation != generation or type(target) is not int or not 0 <= target <= current
            or not isinstance(after, tuple) or len(after) != 2
            or any(type(value) is not int for value in after)
            or not 0 <= after[0] <= target or after[1] < -1
            or type(limit) is not int or not 1 <= limit <= MAX_REVISION_PAGE):
        raise EventRevisionInvalid('invalid human decision cursor or generation')
    return [(int(revision), int(day)) for revision, day in connection.execute(
        'SELECT revision,day FROM photo_event_decision_day_revision INDEXED BY idx_photo_event_decision_day_revision '
        'WHERE (revision,day)>(?,?) AND revision<=? ORDER BY revision,day LIMIT ?',
        (*after, target, limit))]
