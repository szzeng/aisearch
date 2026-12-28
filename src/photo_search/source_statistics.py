"""Display-only source statistics persisted in the existing catalog metadata store.

All mutations use the catalog write boundary. Computation happens separately on a
read-only snapshot; the reservation makes old or invalidated results fail closed.
"""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from typing import Any

PREFIX = "source_statistics:v1:"
STATE_KEY = PREFIX + "state"


def effective_time_coverage(connection: Any, source_id: int) -> dict[str, Any]:
    """Compute coverage only as part of an explicitly requested statistics refresh."""
    from photo_search.taken_time.effective_catalog import is_ready, video_migration_complete

    if not is_ready(connection) or not video_migration_complete(connection):
        return {"complete": False}
    rows = connection.execute(
        "SELECT e.effective_time_source, CASE WHEN e.effective_time_source='UNKNOWN' "
        "THEN EXISTS(SELECT 1 FROM asset_media_time_facts m WHERE m.asset_id=e.asset_id) ELSE 1 END, COUNT(*) "
        "FROM asset_effective_times e WHERE EXISTS(SELECT 1 FROM file_locations l "
        "WHERE l.asset_id=e.asset_id AND l.source_id=?) GROUP BY 1,2", (int(source_id),)
    )
    counts: dict[str, Any] = {"complete": True, "capture": 0, "estimated": 0, "unknown": 0, "pending": 0}
    for source, processed, count in rows:
        key = ("capture" if source == "CAPTURE" else "estimated" if source in ("FILE_CREATION", "FILE_MTIME")
               else "unknown" if processed else "pending")
        counts[key] += int(count)
    return counts


def _complete(detail: Any) -> bool:
    if not isinstance(detail, dict):
        return False
    counts, progress = detail.get("counts"), detail.get("progress")
    if not isinstance(counts, dict) or not all(type(counts.get(k)) is int and counts[k] >= 0
                                               for k in ("assets", "locations_present", "locations_missing")):
        return False
    stages = progress.get("stages") if isinstance(progress, dict) else None
    return isinstance(stages, dict) and all(isinstance(stages.get(k), dict) and isinstance(stages[k].get("state"), str)
                                            for k in ("semantic", "taken_time", "gps", "place", "face", "ocr"))


def _state(connection: Any) -> dict[str, Any]:
    row = connection.execute("SELECT value FROM metadata WHERE key=?", (STATE_KEY,)).fetchone()
    try:
        value = json.loads(row[0]) if row else {}
        if not isinstance(value.get("epoch"), str) or not value["epoch"]:
            return {"epoch": None, "sequence": 0}
        return {"epoch": value["epoch"], "sequence": int(value.get("sequence", 0))}
    except (ValueError, TypeError, AttributeError):
        # Corrupt metadata must never make an old reservation valid.
        return {"epoch": None, "sequence": 0}


def _set_state(connection: Any, value: dict[str, Any]) -> None:
    connection.execute("INSERT INTO metadata(key,value) VALUES(?,?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (STATE_KEY, json.dumps(value)))


def _watermarks(connection: Any) -> list[int]:
    scan = connection.execute("SELECT COALESCE(MAX(scan_id),0) FROM scan_runs").fetchone()[0]
    cleanup = connection.execute("SELECT COALESCE(MAX(rowid),0) FROM library_retention_runs").fetchone()[0]
    face = connection.execute("SELECT COALESCE(MAX(rowid),0) FROM face_detail_batches").fetchone()[0]
    return [int(scan), int(cleanup), int(face)]


def reserve(catalog: Any, *, source_id: int | None = None) -> dict[str, Any]:
    with catalog.write() as connection:
        value = _state(connection)
        if value["epoch"] is None:
            value["epoch"] = secrets.token_hex(16)
        value["sequence"] += 1
        _set_state(connection, value)
        if source_id is not None and connection.execute(
            "SELECT 1 FROM source_roots WHERE source_id=?", (int(source_id),)
        ).fetchone():
            connection.execute("INSERT INTO metadata(key,value) VALUES(?,?) "
                               "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                               (PREFIX + "pending:" + str(int(source_id)), str(value["sequence"])))
        return {**value, "source_id": source_id, "watermarks": _watermarks(connection)}


def invalidate_connection(connection: Any) -> None:
    value = _state(connection)
    value["epoch"] = secrets.token_hex(16)
    _set_state(connection, value)


def invalidate_for_business_operation(connection: Any, *, removed_source_id: int | None = None) -> bool:
    """Best effort: display metadata failure must not roll back the business operation."""
    connection.execute("SAVEPOINT source_statistics_invalidation")
    try:
        if removed_source_id is not None:
            connection.execute("DELETE FROM metadata WHERE key=?", (PREFIX + str(removed_source_id),))
            connection.execute("DELETE FROM metadata WHERE key=?", (PREFIX + "pending:" + str(removed_source_id),))
        invalidate_connection(connection)
    except Exception:  # noqa: BLE001 - the cache is non-authoritative
        connection.execute("ROLLBACK TO source_statistics_invalidation")
        connection.execute("RELEASE source_statistics_invalidation")
        return False
    connection.execute("RELEASE source_statistics_invalidation")
    return True


def invalidate(catalog: Any) -> None:
    with catalog.write() as connection:
        invalidate_connection(connection)


def invalidate_quickly(catalog: Any) -> None:
    """Bound cache invalidation's SQLite wait on the refresh worker's own connection."""
    timeout = int(catalog.connection.execute("PRAGMA busy_timeout").fetchone()[0])
    try:
        catalog.connection.execute("PRAGMA busy_timeout=100")
        invalidate(catalog)
    finally:
        catalog.connection.execute(f"PRAGMA busy_timeout={timeout}")


def active_profile(connection: Any) -> str | None:
    row = connection.execute("SELECT profile_id FROM active_search_profile WHERE state_id=1").fetchone()
    return row[0] if row else None


def load(catalog: Any, *, model_key: str | None) -> dict[str, Any]:
    """Return only identity-matching snapshots; malformed records are ignored."""
    with catalog.read_snapshot() as connection:
        from photo_search.taken_time.effective_catalog import is_ready, video_migration_complete

        effective_ready = is_ready(connection) and video_migration_complete(connection)
        state = _state(connection)
        watermarks = _watermarks(connection)
        profile = active_profile(connection)
        changing = bool(connection.execute(
            "SELECT 1 FROM scan_runs WHERE state IN ('QUEUED','RUNNING','BLOCKED') LIMIT 1"
        ).fetchone() or connection.execute(
            "SELECT 1 FROM library_retention_runs WHERE state IN ('QUEUED','RUNNING') LIMIT 1"
        ).fetchone() or connection.execute(
            "SELECT 1 FROM face_detail_batches WHERE state IN ('QUEUED','RUNNING') LIMIT 1"
        ).fetchone())
        rows = connection.execute(
            "SELECT s.source_id,s.root_path,s.last_successful_scan,m.value,p.value AS pending FROM source_roots s "
            "LEFT JOIN metadata m ON m.key=(? || CAST(s.source_id AS TEXT)) "
            "LEFT JOIN metadata p ON p.key=(? || CAST(s.source_id AS TEXT))", (PREFIX, PREFIX + "pending:")
        ).fetchall()
        snapshots = []
        for row in rows:
            try:
                value = json.loads(row["value"] or "null")
                if (not isinstance(value, dict) or value.get("version") != 1
                        or value.get("root_path") != row["root_path"]
                        or not isinstance(value.get("detail"), dict)):
                    continue
                detail = value["detail"]
                if not _complete(detail):
                    continue
                if not effective_ready:
                    detail["counts"]["effective_time"] = {"complete": False}
                model_changed = value.get("profile") != profile or value.get("model_key") != model_key
                scan_changed = detail.get("last_successful_scan") != row["last_successful_scan"]
                snapshots.append({"source_id": int(row["source_id"]), "detail": detail,
                                  "fetched_at": value.get("fetched_at"),
                                  "stale": row["pending"] is not None or changing or scan_changed or value.get("watermarks") != watermarks or state["epoch"] is None or value.get("epoch") != state["epoch"] or model_changed,
                                  "model_changed": model_changed})
            except (ValueError, TypeError, KeyError):
                continue
        return {"snapshots": snapshots}


def save(catalog: Any, *, token: dict[str, Any], items: list[dict[str, Any]], cancelled: Any = None) -> dict[str, Any]:
    """Atomically save complete results if their reservation is still applicable."""
    with catalog.write() as connection:
        if cancelled is not None and cancelled.is_set():
            return {"saved": False, "reason": "cancelled"}
        current = _state(connection)
        if (token.get("epoch") != current["epoch"]
                or token.get("watermarks") != _watermarks(connection)):
            return {"saved": False, "reason": "superseded"}
        if connection.execute("SELECT 1 FROM scan_runs WHERE state IN ('QUEUED','RUNNING','BLOCKED') LIMIT 1").fetchone():
            return {"saved": False, "reason": "scan_active"}
        if connection.execute("SELECT 1 FROM library_retention_runs WHERE state IN ('QUEUED','RUNNING') LIMIT 1").fetchone():
            return {"saved": False, "reason": "cleanup_active"}
        if connection.execute("SELECT 1 FROM face_detail_batches WHERE state IN ('QUEUED','RUNNING') LIMIT 1").fetchone():
            return {"saved": False, "reason": "face_active"}
        profile = active_profile(connection)
        for item in items:
            source_id = int(item["source_id"])
            pending = connection.execute("SELECT value FROM metadata WHERE key=?",
                                         (PREFIX + "pending:" + str(source_id),)).fetchone()
            if (token.get("source_id") != source_id or pending is None
                    or pending[0] != str(token.get("sequence"))):
                return {"saved": False, "reason": "superseded"}
            row = connection.execute("SELECT root_path FROM source_roots WHERE source_id=?", (source_id,)).fetchone()
            if row is None or row[0] != item.get("root_path") or item.get("profile") != profile:
                return {"saved": False, "reason": "identity_changed"}
            detail = item.get("detail")
            if not _complete(detail):
                return {"saved": False, "reason": "incomplete"}
        fetched_at = datetime.now(timezone.utc).isoformat()
        for item in items:
            value = {"version": 1, "root_path": item["root_path"], "profile": profile, "model_key": item.get("model_key"),
                     "epoch": current["epoch"], "sequence": token["sequence"],
                     "watermarks": token["watermarks"],
                     "fetched_at": fetched_at, "detail": item["detail"]}
            connection.execute("INSERT INTO metadata(key,value) VALUES(?,?) "
                               "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                               (PREFIX + str(item["source_id"]), json.dumps(value, ensure_ascii=False)))
            connection.execute("DELETE FROM metadata WHERE key=? AND value=?",
                               (PREFIX + "pending:" + str(item["source_id"]), str(token["sequence"])))
        if cancelled is not None and cancelled.is_set():
            raise RuntimeError("statistics request cancelled before commit")
        return {"saved": True, "fetched_at": fetched_at}
