"""Workspace-bound persistent state for on-demand photo-event discovery."""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
from pathlib import Path
from typing import Any

from photo_search.api.photo_events_revisions import revision_head
from photo_search.places.revision import read_filter_revision
from photo_search.taken_time import contract, effective_catalog

ALGORITHM_VERSION = 'photo-events-v8'
MAX_CACHE_BYTES = 16 * 1_048_576


class EventTimeNotReady(Exception):
    """The effective-time index is not yet trustworthy."""


def snapshot_binding(connection: sqlite3.Connection, database: Path, data_root: Path) -> dict[str, Any]:
    """Bind state to this database, workspace, authoritative revisions and time rules."""
    if not effective_catalog.is_ready(connection):
        raise EventTimeNotReady()
    info = database.stat()
    if not info.st_ino:
        raise OSError('database file identity is unavailable')
    backfill = connection.execute(
        'SELECT rules_version,offset_minutes,last_asset_id,complete FROM effective_time_backfill WHERE singleton=1'
    ).fetchone()
    map_revision = connection.execute('SELECT revision FROM map_member_revision WHERE singleton=1').fetchone()
    if backfill is None or map_revision is None:
        raise EventTimeNotReady()
    return {
        'version': ALGORITHM_VERSION,
        'workspace': str(data_root.resolve()),
        'database': [str(database.resolve()), int(info.st_dev), int(info.st_ino),
                     int(getattr(info, 'st_birthtime_ns', info.st_ctime_ns if os.name == 'nt' else 0))],
        'catalog_filter_revision': read_filter_revision(connection),
        'map_member_revision': int(map_revision[0]),
        'capture_rules_version': contract.RULES_VERSION,
        'effective_time_backfill': list(backfill),
    }


def incremental_binding(connection: sqlite3.Connection, database: Path, data_root: Path) -> dict[str, Any]:
    """Bind incremental evidence to stable identity and rules, not global revisions.

    The caller must separately validate date and dependency versions before use.
    """
    if not effective_catalog.is_ready(connection):
        raise EventTimeNotReady()
    info = database.stat()
    if not info.st_ino:
        raise OSError('database file identity is unavailable')
    backfill = connection.execute(
        'SELECT rules_version,offset_minutes,complete FROM effective_time_backfill WHERE singleton=1'
    ).fetchone()
    if backfill is None:
        raise EventTimeNotReady()
    return {
        'algorithm': ALGORITHM_VERSION,
        'workspace': str(data_root.resolve()),
        'database': [str(database.resolve()), int(info.st_dev), int(info.st_ino),
                     int(getattr(info, 'st_birthtime_ns', info.st_ctime_ns if os.name == 'nt' else 0))],
        'tracking_generation': revision_head(connection).generation,
        'capture_rules_version': contract.RULES_VERSION,
        'effective_time_rules': list(backfill),
    }


class EventCacheFile:
    """Atomic bounded cache file; callers serialize mutations and validate contents."""

    def __init__(self, data_root: Path):
        self.path = Path(data_root) / 'cache' / 'photo-events-v1.json'
        self.last_save_too_large = False

    def load(self, binding: dict[str, Any]) -> dict[str, Any] | None:
        try:
            with self.path.open('rb') as stream:
                raw = stream.read(MAX_CACHE_BYTES + 1)
            if len(raw) > MAX_CACHE_BYTES:
                return None
            document = json.loads(raw)
            if not isinstance(document, dict) or document.get('binding') != binding:
                return None
            state = document.get('state')
            return state if isinstance(state, dict) else None
        except (OSError, ValueError, UnicodeError, RecursionError):
            return None

    def save(self, binding: dict[str, Any], state: dict[str, Any]) -> bool:
        """Return False on failure; never replace a valid file with a partial write."""
        self.last_save_too_large = False
        try:
            raw = json.dumps({'binding': binding, 'state': state}, ensure_ascii=False,
                             separators=(',', ':'), allow_nan=False).encode('utf-8')
        except (ValueError, TypeError, RecursionError):
            return False
        if len(raw) > MAX_CACHE_BYTES:
            self.last_save_too_large = True
            return False
        temporary = self.path.with_name(self.path.name + '.' + secrets.token_hex(8) + '.tmp')
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open('xb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            return True
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            return False
