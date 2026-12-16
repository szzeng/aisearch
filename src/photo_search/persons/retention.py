"""Read compatibility receipts written by older snapshot cleanup versions."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any


def _expired_projection(summary: Mapping[str, Any]) -> dict[str, Any]:
    return {**dict(summary), "expired": True}




def replay_receipt(connection: sqlite3.Connection, operation_id: str) -> list[dict[str, Any]] | None:
    row = connection.execute(
        "SELECT replay_json FROM person_operation_retention WHERE operation_id = ?",
        (str(operation_id),),
    ).fetchone()
    if row is None:
        return None
    value = json.loads(str(row["replay_json"]))
    return [dict(item) for item in value]


def history_projection(
    connection: sqlite3.Connection, operation_id: str, operation: Any | None = None
) -> dict[str, Any] | None:
    row = connection.execute(
        "SELECT summary_json FROM person_operation_retention WHERE operation_id = ?",
        (str(operation_id),),
    ).fetchone()
    if row is None:
        return None
    if operation is None:
        operation = connection.execute(
            "SELECT operation_id, type, operation_revision, state, undo_of_operation_id, undone_by, "
            "target_person_id, catalog_filter_revision, created_at, committed_at "
            "FROM person_operations WHERE operation_id = ?",
            (str(operation_id),),
        ).fetchone()
    compact = json.loads(str(row["summary_json"]))
    summary = {
        "operation_id": str(operation["operation_id"]),
        "operation_type": str(operation["type"]),
        "operation_revision": int(operation["operation_revision"]),
        "status": "UNDONE" if str(operation["state"]) == "UNDONE" else "COMMITTED",
        "undo_of_operation_id": (
            None if operation["undo_of_operation_id"] is None else str(operation["undo_of_operation_id"])
        ),
        "undone_by_operation_id": (
            None if operation["undone_by"] is None else str(operation["undone_by"])
        ),
        "target_person_id": (
            None if operation["target_person_id"] is None else int(operation["target_person_id"])
        ),
        "changed": bool(compact["c"]),
        "item_count": int(compact["n"]),
        "person_ids": [int(value) for value in compact["p"]],
        "face_ids": [str(value) for value in compact["f"]],
        "catalog_filter_revision": int(operation["catalog_filter_revision"]),
        "created_at": int(operation["created_at"]),
        "committed_at": int(operation["committed_at"]),
    }
    return _expired_projection(summary)






def mapping_asset_id(connection: sqlite3.Connection, operation_id: str) -> int | None:
    projection = history_projection(connection, operation_id)
    if projection is None:
        return None
    face_ids = projection.get("face_ids") or []
    if not face_ids:
        return None
    row = connection.execute(
        "SELECT MIN(asset_id) FROM faces WHERE face_id IN ("
        + ",".join("?" for _ in face_ids)
        + ")",
        tuple(str(face_id) for face_id in face_ids),
    ).fetchone()
    return None if row is None or row[0] is None else int(row[0])






__all__ = [
    "history_projection",
    "mapping_asset_id",
    "replay_receipt",
]
