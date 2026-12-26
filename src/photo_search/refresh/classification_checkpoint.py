"""Durable, conservative classification cursors (not index completion evidence)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

PREFIX = "source_build_checkpoint:v1:"
SELECTOR_VERSION = 1
_UNSPECIFIED = object()


def key(scope: int | None) -> str:
    return PREFIX + ("all" if scope is None else str(int(scope)))


def fingerprint_roots(roots: list[list[Any]]) -> str:
    return hashlib.sha256(
        json.dumps(roots, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def identity(
    connection: Any, scope: int | None, space_id: str, processor_id: str, generation_id: str
) -> dict[str, Any]:
    if scope is None:
        roots = connection.execute(
            "SELECT source_id,root_path FROM source_roots ORDER BY source_id"
        ).fetchall()
    else:
        roots = connection.execute(
            "SELECT source_id,root_path FROM source_roots WHERE source_id=?", (scope,)
        ).fetchall()
    fingerprint = fingerprint_roots([list(row) for row in roots])
    return {
        "version": 1,
        "selector_version": SELECTOR_VERSION,
        "scope": "all" if scope is None else "source",
        "source_id": scope,
        "root_fingerprint": fingerprint,
        "space_id": space_id,
        "processor_id": processor_id,
        "generation_id": generation_id,
    }


def parse(raw: str | None) -> dict[str, Any] | None:
    try:
        value = json.loads(raw) if raw is not None else None
        if (
            not isinstance(value, dict)
            or value.get("version") != 1
            or value.get("selector_version") != SELECTOR_VERSION
        ):
            return None
        if value.get("state") not in ("PARTIAL", "RECHECK_REQUIRED", "COMPLETE"):
            return None
        if value.get("scope") not in ("source", "all") or any(
            not isinstance(value.get(name), str)
            for name in ("root_fingerprint", "space_id", "processor_id", "generation_id")
        ):
            return None
        if type(value.get("revision", 0)) is not int or value.get("revision", 0) < 0:
            return None
        for name in ("last_asset_id", "checked", "classified", "excluded", "updated_at_ms"):
            if type(value.get(name)) is not int or value[name] < 0:
                return None
        return value
    except (ValueError, TypeError, RecursionError):
        return None


def raw_value(connection: Any, scope: int | None) -> str | None:
    row = connection.execute("SELECT value FROM metadata WHERE key=?", (key(scope),)).fetchone()
    return None if row is None else str(row[0])


def put(connection: Any, scope: int | None, value: dict[str, Any]) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    connection.execute(
        "INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key(scope), raw),
    )
    return raw


def begin(
    catalog: Any, scope: int | None, *, space_id: str, processor_id: str, generation_id: str
) -> tuple[dict[str, Any], str]:
    with catalog.write() as connection:
        expected = identity(connection, scope, space_id, processor_id, generation_id)
        value = parse(raw_value(connection, scope))
        if value is None or any(value.get(k) != v for k, v in expected.items()):
            value = {
                **expected,
                "last_asset_id": 0,
                "checked": 0,
                "classified": 0,
                "excluded": 0,
                "state": "PARTIAL",
                "updated_at_ms": catalog.now_ms(),
            }
        raw = put(connection, scope, value)
    return value, raw


def commit(catalog: Any, scope: int | None, expected_raw: str, value: dict[str, Any]) -> str | None:
    with catalog.write() as connection:
        if raw_value(connection, scope) != expected_raw:
            return None
        current_identity = identity(
            connection, scope, value["space_id"], value["processor_id"], value["generation_id"]
        )
        if any(value.get(k) != v for k, v in current_identity.items()):
            return None
        value["updated_at_ms"] = catalog.now_ms()
        return put(connection, scope, value)


def invalidate(
    connection: Any, source_id: int | None, affected: int | None, *, now_ms: int
) -> None:
    """Atomically invalidate existing cursors alongside the location mutation."""
    scopes = (None,) if source_id is None else (source_id, None)
    _invalidate_scopes(connection, scopes, affected, now_ms=now_ms)


def invalidate_asset(connection: Any, asset_id: int, *, now_ms: int) -> None:
    """A derived eligibility change affects all present source copies and the global scope."""
    rows = connection.execute(
        "SELECT DISTINCT source_id FROM file_locations WHERE asset_id=? AND availability='PRESENT'",
        (int(asset_id),),
    ).fetchall()
    _invalidate_scopes(
        connection, [*(int(row[0]) for row in rows), None], int(asset_id), now_ms=now_ms
    )


def _invalidate_scopes(connection: Any, scopes: Any, affected: int | None, *, now_ms: int) -> None:
    for scope in scopes:
        raw = raw_value(connection, scope)
        if raw is None:
            continue
        value = parse(raw)
        if value is None:
            connection.execute("DELETE FROM metadata WHERE key=?", (key(scope),))
            continue
        cursor = value["last_asset_id"]
        if affected is None or affected <= cursor:
            value.update(
                last_asset_id=0 if affected is None else max(0, affected - 1),
                checked=0,
                classified=0,
                excluded=0,
                state="RECHECK_REQUIRED",
            )
        elif value["state"] == "COMPLETE":
            value["state"] = "PARTIAL"
        value["revision"] = int(value.get("revision", 0)) + 1
        value["updated_at_ms"] = int(now_ms)
        put(connection, scope, value)


def summary(connection: Any, scope: int | None, *, binding: Any = _UNSPECIFIED) -> dict[str, Any]:
    value = parse(raw_value(connection, scope))
    if value is None:
        return {
            "state": "NOT_STARTED",
            "checked": 0,
            "classified": 0,
            "excluded": 0,
            "updated_at_ms": None,
        }
    if binding is None:
        return {
            "state": "UNAVAILABLE",
            "checked": 0,
            "classified": 0,
            "excluded": 0,
            "updated_at_ms": value["updated_at_ms"],
        }
    expected = identity(
        connection, scope, value["space_id"], value["processor_id"], value["generation_id"]
    )
    stale = any(value.get(k) != v for k, v in expected.items())
    if binding is not _UNSPECIFIED:
        stale = stale or any(
            str(value.get(k)) != str(binding.get(k))
            for k in ("space_id", "processor_id", "generation_id")
        )
    if stale:
        return {
            "state": "RECHECK_REQUIRED",
            "checked": 0,
            "classified": 0,
            "excluded": 0,
            "updated_at_ms": value["updated_at_ms"],
        }
    return {
        name: value[name]
        for name in ("state", "checked", "classified", "excluded", "updated_at_ms")
    }


def summaries(
    connection: Any, sources: list[dict[str, Any]], binding: Any
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Read all checkpoint values once; compare root and model identity without N+1 SQL."""
    rows = connection.execute(
        "SELECT key,value FROM metadata WHERE key>=? AND key<?", (PREFIX, PREFIX + "\uffff")
    ).fetchall()
    values = {str(row[0]): parse(str(row[1])) for row in rows}
    roots = sorted([[int(row["source_id"]), str(row["root_path"])] for row in sources])

    roots_by_id = {row[0]: row for row in roots}

    def project(scope: int | None) -> dict[str, Any]:
        value = values.get(key(scope))
        if value is None:
            return {
                "state": "NOT_STARTED",
                "checked": 0,
                "classified": 0,
                "excluded": 0,
                "updated_at_ms": None,
            }
        selected = (
            roots if scope is None else ([roots_by_id[scope]] if scope in roots_by_id else [])
        )
        stale = (
            value.get("scope") != ("all" if scope is None else "source")
            or value.get("source_id") != scope
            or value.get("root_fingerprint") != fingerprint_roots(selected)
        )
        if binding is None:
            return {
                "state": "UNAVAILABLE",
                "checked": 0,
                "classified": 0,
                "excluded": 0,
                "updated_at_ms": value["updated_at_ms"],
            }
        stale = stale or any(
            str(value.get(k)) != str(binding.get(k))
            for k in ("space_id", "processor_id", "generation_id")
        )
        if stale:
            return {
                "state": "RECHECK_REQUIRED",
                "checked": 0,
                "classified": 0,
                "excluded": 0,
                "updated_at_ms": value["updated_at_ms"],
            }
        return {
            name: value[name]
            for name in ("state", "checked", "classified", "excluded", "updated_at_ms")
        }

    return project(None), {str(row[0]): project(row[0]) for row in roots}
