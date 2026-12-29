"""Manual place control: one current row per asset, a lock, exclusions and compensations.

ADR-0005 §5/§6 in one place: ``AUTO_ALLOWED`` / ``MANUAL_ASSIGNED`` / ``MANUAL_UNASSIGNED``
are the only modes, only an ACTIVE ``MANUAL_ASSIGNED`` row is an effective place, and an
automatic result can never reach this table. Every write is one operation with a
``request_id``, a canonical payload hash and expected revisions, so a replay is provably
the same request and a batch is all-or-nothing inside one short transaction.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any

from photo_search.catalog.errors import (
    MAX_PLACE_BATCH_SIZE,
    PLACE_ASSIGNMENT_CONFLICT,
    PLACE_BATCH_TOO_LARGE,
    PLACE_IDEMPOTENCY_CONFLICT,
    PLACE_NOT_FOUND,
    PLACE_REFERENCED,
    PLACE_SUGGESTION_REVISION_STALE,
)
from photo_search.places import revision as revision_module
from photo_search.places import suggestions as suggestion_module
from photo_search.places.choices import is_source_backed_place
from photo_search.places.contracts import (
    ASSIGNMENT_ACTIONS,
    OPERATION_BY_ACTION,
    assignment_id_for,
    assignment_view,
    check_choice,
    check_expected_revision,
    check_request_id,
    fail,
    operation_id_for,
    payload_sha256,
)

ASSIGNMENT_FIELDS = (
    "asset_id",
    "assignment_id",
    "place_id",
    "mode",
    "origin",
    "manual_lock",
    "resolution_id",
    "revision",
    "record_state",
    "actor",
    "operation_id",
    "created_at",
    "updated_at",
)

OPERATION_FIELDS = (
    "operation_id",
    "request_id",
    "payload_sha256",
    "operation_type",
    "operation_revision",
    "actor",
    "atomic",
    "status",
    "undo_of_operation_id",
    "catalog_filter_revision",
    "created_at",
    "committed_at",
)

ITEM_FIELDS = (
    "operation_id",
    "item_index",
    "asset_id",
    "place_id",
    "action",
    "target_place_id",
    "expected_revision",
    "before_assignment_json",
    "after_assignment_json",
    "exclusion_deltas_json",
)


def current_row(connection: sqlite3.Connection, asset_id: int) -> sqlite3.Row | None:
    return connection.execute(
        f"SELECT {', '.join(ASSIGNMENT_FIELDS)} FROM asset_place_assignments WHERE asset_id = ?",
        (int(asset_id),),
    ).fetchone()


def read_current_view(connection: sqlite3.Connection, asset_id: int) -> dict[str, Any] | None:
    return assignment_view(current_row(connection, asset_id))


def _require_asset(connection: sqlite3.Connection, asset_id: int) -> None:
    row = connection.execute("SELECT 1 FROM assets WHERE asset_id = ?", (int(asset_id),)).fetchone()
    if row is None:
        raise fail(
            PLACE_NOT_FOUND,
            f"asset {int(asset_id)} does not exist",
            asset_ids=[int(asset_id)],
        )


def _require_active_place(connection: sqlite3.Connection, place_id: int) -> sqlite3.Row:
    row = connection.execute(
        "SELECT place_id, kind, lifecycle FROM places WHERE place_id = ?", (int(place_id),)
    ).fetchone()
    if row is None:
        raise fail(PLACE_NOT_FOUND, f"place {int(place_id)} does not exist", place_id=int(place_id))
    if str(row["lifecycle"]) != "ACTIVE":
        raise fail(
            PLACE_REFERENCED,
            "this place is retired and cannot receive new assignments",
            place_id=int(place_id),
        )
    return row


def _exclusion_row(
    connection: sqlite3.Connection, *, asset_id: int, place_id: int
) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT active, revision FROM asset_place_exclusions WHERE asset_id = ? AND place_id = ?",
        (int(asset_id), int(place_id)),
    ).fetchone()


ACTIVE_EXCLUSIONS_SQL = """
SELECT e.place_id, p.canonical_name, e.revision, e.updated_at
  FROM asset_place_exclusions AS e
  JOIN places AS p ON p.place_id = e.place_id
 WHERE e.asset_id = ? AND e.active = 1
 ORDER BY e.place_id
"""


def exclusion_summary(connection: sqlite3.Connection, asset_id: int) -> list[dict[str, Any]]:
    return [
        {
            "place_id": int(row["place_id"]),
            "canonical_name": str(row["canonical_name"]),
            "revision": int(row["revision"]),
            "updated_at": int(row["updated_at"]),
        }
        for row in connection.execute(ACTIVE_EXCLUSIONS_SQL, (int(asset_id),)).fetchall()
    ]


# ------------------------------------------------------------------ request payloads
def _normalized_item(item: Mapping[str, Any], *, index: int) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        raise fail("VALIDATION_ERROR", "each batch item must be an object", index=index)
    asset_id = item.get("asset_id")
    if isinstance(asset_id, bool) or not isinstance(asset_id, int) or int(asset_id) < 1:
        raise fail("VALIDATION_ERROR", "asset_id must be a positive integer", index=index)
    action = check_choice(item.get("action"), ASSIGNMENT_ACTIONS, field="action")
    target = item.get("target_place_id")
    if target is not None and (isinstance(target, bool) or not isinstance(target, int)):
        raise fail("VALIDATION_ERROR", "target_place_id must be an integer or null", index=index)
    if action == "ASSIGN" and target is None:
        raise fail("VALIDATION_ERROR", "ASSIGN requires target_place_id", index=index)
    if action != "ASSIGN" and target is not None:
        raise fail("VALIDATION_ERROR", f"{action} must not carry target_place_id", index=index)
    # ADR-0005 §5: the only alternative origin is a confirmed machine suggestion. It is
    # optional, it is only meaningful for ASSIGN, and a manual edit always wins.
    origin = item.get("origin")
    if origin is not None and origin != "CONFIRMED_SUGGESTION":
        raise fail(
            "VALIDATION_ERROR",
            "origin must be CONFIRMED_SUGGESTION when it is supplied",
            index=index,
        )
    if origin is not None and action != "ASSIGN":
        raise fail("VALIDATION_ERROR", "only ASSIGN may confirm a suggestion", index=index)
    return {
        "asset_id": int(asset_id),
        "action": action,
        "target_place_id": None if target is None else int(target),
        "expected_revision": check_expected_revision(item.get("expected_revision")),
        "origin": None if origin is None else str(origin),
    }


def _check_batch_size(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not items:
        raise fail("VALIDATION_ERROR", "a place operation needs at least one item")
    if len(items) > MAX_PLACE_BATCH_SIZE:
        raise fail(
            PLACE_BATCH_TOO_LARGE,
            f"a place batch carries at most {MAX_PLACE_BATCH_SIZE} items",
            max_batch_size=MAX_PLACE_BATCH_SIZE,
        )
    normalized = [_normalized_item(item, index=index) for index, item in enumerate(items)]
    seen: set[int] = set()
    duplicates: list[int] = []
    for item in normalized:
        if item["asset_id"] in seen:
            duplicates.append(item["asset_id"])
        seen.add(item["asset_id"])
    if duplicates:
        raise fail(
            "VALIDATION_ERROR",
            "a batch must not name the same asset twice",
            asset_ids=sorted(set(duplicates)),
        )
    return sorted(normalized, key=lambda value: value["asset_id"])


def _request_payload(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "items": [
            {
                "asset_id": int(item["asset_id"]),
                "action": str(item["action"]),
                "target_place_id": item["target_place_id"],
                "expected_revision": int(item["expected_revision"]),
                "origin": item.get("origin"),
            }
            for item in items
        ]
    }


# ----------------------------------------------------------------------- operations
def _next_operation_revision(connection: sqlite3.Connection) -> int:
    row = connection.execute("SELECT COALESCE(MAX(operation_revision), 0) + 1 FROM place_operations").fetchone()
    return int(row[0])


def _existing_operation(connection: sqlite3.Connection, request_id: str) -> sqlite3.Row | None:
    return connection.execute(
        f"SELECT {', '.join(OPERATION_FIELDS)} FROM place_operations WHERE request_id = ?",
        (str(request_id),),
    ).fetchone()


def _operation_items(connection: sqlite3.Connection, operation_id: str) -> list[sqlite3.Row]:
    return list(
        connection.execute(
            f"SELECT {', '.join(ITEM_FIELDS)} FROM place_operation_items "
            "WHERE operation_id = ? ORDER BY item_index",
            (str(operation_id),),
        ).fetchall()
    )


def _snapshot(value: Mapping[str, Any] | None) -> str | None:
    return None if value is None else json.dumps(dict(value), sort_keys=True, separators=(",", ":"))


def _snapshot_load(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    return json.loads(str(raw))


def _exclusion_deltas(raw: Any) -> list[dict[str, int]]:
    if raw is None:
        return []
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    return [dict(item) for item in json.loads(str(raw))]


def _mode_key(view: Mapping[str, Any] | None) -> tuple[Any, Any, Any]:
    """The effective control triple; "no control row" is exactly ``AUTO_ALLOWED``."""
    if view is None:
        return ("AUTO_ALLOWED", None, "NONE")
    return (
        str(view["mode"]),
        None if view["place_id"] is None else int(view["place_id"]),
        str(view["origin"]),
    )


def _revision_state_key(view: Mapping[str, Any] | None) -> tuple[Any, Any, Any, Any]:
    """Revision plus effective state - what "still equals the recorded after" means."""
    revision = 0 if view is None else int(view["revision"])
    return (revision, *_mode_key(view))


def operation_result(connection: sqlite3.Connection, operation: sqlite3.Row) -> dict[str, Any]:
    """Rebuild the documented response of an already committed operation (replay)."""
    receipt = connection.execute("SELECT result_json FROM place_retention_receipts WHERE operation_id=?", (str(operation["operation_id"]),)).fetchone()
    if receipt is not None:
        return json.loads(str(receipt[0]))
    items = _operation_items(connection, str(operation["operation_id"]))
    rendered: list[dict[str, Any]] = []
    changed = False
    for row in items:
        before = _snapshot_load(row["before_assignment_json"])
        after = _snapshot_load(row["after_assignment_json"])
        deltas = _exclusion_deltas(row["exclusion_deltas_json"])
        cleared = [
            int(delta["place_id"])
            for delta in deltas
            if int(delta["before"]) == 1 and int(delta["after"]) == 0
        ]
        item_changed = (
            _revision_state_key(before) != _revision_state_key(after)
            or bool(deltas)
        )
        changed = changed or item_changed
        rendered.append(
            {
                "asset_id": None if row["asset_id"] is None else int(row["asset_id"]),
                "action": str(row["action"]),
                "assignment": after,
                "changed": item_changed,
                "cleared_exclusions": cleared,
            }
        )
    return {
        "operation_id": str(operation["operation_id"]),
        "operation_type": str(operation["operation_type"]),
        "operation_revision": int(operation["operation_revision"]),
        "status": str(operation["status"]),
        "undo_of_operation_id": (
            None
            if operation["undo_of_operation_id"] is None
            else str(operation["undo_of_operation_id"])
        ),
        "changed": changed,
        "catalog_filter_revision": int(operation["catalog_filter_revision"]),
        "replayed": True,
        "items": rendered,
    }


def _target_state(
    action: str, target_place_id: int | None, origin: str | None = None
) -> dict[str, Any]:
    if action == "ASSIGN":
        return {
            "mode": "MANUAL_ASSIGNED",
            "place_id": int(target_place_id),
            "origin": "CONFIRMED_SUGGESTION" if origin == "CONFIRMED_SUGGESTION" else "MANUAL",
            "manual_lock": True,
            "resolution_id": None,
        }
    if action == "UNASSIGN":
        return {
            "mode": "MANUAL_UNASSIGNED",
            "place_id": None,
            "origin": "MANUAL",
            "manual_lock": True,
            "resolution_id": None,
        }
    return {
        "mode": "AUTO_ALLOWED",
        "place_id": None,
        "origin": "NONE",
        "manual_lock": False,
        "resolution_id": None,
    }


def _write_assignment(
    connection: sqlite3.Connection,
    *,
    asset_id: int,
    state: Mapping[str, Any],
    revision: int,
    operation_id: str,
    now_ms: int,
    created_at: int,
) -> dict[str, Any]:
    connection.execute(
        "INSERT INTO asset_place_assignments(asset_id, assignment_id, place_id, mode, origin, "
        "manual_lock, resolution_id, revision, record_state, actor, operation_id, created_at, "
        "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', 'LOCAL_USER', ?, ?, ?) "
        "ON CONFLICT(asset_id) DO UPDATE SET assignment_id = excluded.assignment_id, "
        "place_id = excluded.place_id, mode = excluded.mode, origin = excluded.origin, "
        "manual_lock = excluded.manual_lock, resolution_id = excluded.resolution_id, "
        "revision = excluded.revision, record_state = 'ACTIVE', operation_id = excluded.operation_id, "
        "updated_at = excluded.updated_at",
        (
            int(asset_id),
            assignment_id_for(asset_id, revision),
            state["place_id"],
            str(state["mode"]),
            str(state["origin"]),
            1 if state["manual_lock"] else 0,
            state["resolution_id"],
            int(revision),
            str(operation_id),
            int(created_at),
            int(now_ms),
        ),
    )
    connection.execute(
        # Superseding is the one legal history update (ADR-0005 §5): a row that is already
        # SUPERSEDED is left untouched so the append-only guard never fires on a no-op.
        "UPDATE asset_place_assignment_history SET record_state = 'SUPERSEDED' "
        "WHERE asset_id = ? AND revision < ? AND record_state = 'ACTIVE'",
        (int(asset_id), int(revision)),
    )
    connection.execute(
        "INSERT INTO asset_place_assignment_history(asset_id, revision, assignment_id, place_id, "
        "mode, origin, manual_lock, resolution_id, record_state, actor, operation_id, created_at, "
        "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', 'LOCAL_USER', ?, ?, ?)",
        (
            int(asset_id),
            int(revision),
            assignment_id_for(asset_id, revision),
            state["place_id"],
            str(state["mode"]),
            str(state["origin"]),
            1 if state["manual_lock"] else 0,
            state["resolution_id"],
            str(operation_id),
            int(created_at),
            int(now_ms),
        ),
    )
    return {
        "contract_version": "p2-place-contracts.v1",
        "assignment_id": assignment_id_for(asset_id, revision),
        "asset_id": int(asset_id),
        "place_id": state["place_id"],
        "mode": str(state["mode"]),
        "origin": str(state["origin"]),
        "manual_lock": bool(state["manual_lock"]),
        "resolution_id": state["resolution_id"],
        "revision": int(revision),
        "record_state": "ACTIVE",
        "actor": "LOCAL_USER",
        "operation_id": str(operation_id),
        "updated_at": int(now_ms),
    }


def _set_exclusion(
    connection: sqlite3.Connection,
    *,
    asset_id: int,
    place_id: int,
    active: bool,
    operation_id: str,
    now_ms: int,
) -> bool:
    """Set the exclusion state; returns True when the stored state actually changed."""
    row = _exclusion_row(connection, asset_id=asset_id, place_id=place_id)
    wanted = 1 if active else 0
    if row is None:
        connection.execute(
            "INSERT INTO asset_place_exclusions(asset_id, place_id, active, revision, "
            "operation_id, created_at, updated_at) VALUES (?, ?, ?, 1, ?, ?, ?)",
            (int(asset_id), int(place_id), wanted, str(operation_id), int(now_ms), int(now_ms)),
        )
        return True
    if int(row["active"]) == wanted:
        return False
    connection.execute(
        "UPDATE asset_place_exclusions SET active = ?, revision = revision + 1, operation_id = ?, "
        "updated_at = ? WHERE asset_id = ? AND place_id = ?",
        (wanted, str(operation_id), int(now_ms), int(asset_id), int(place_id)),
    )
    return True


def apply_request(
    connection: sqlite3.Connection,
    *,
    items: Sequence[Mapping[str, Any]],
    request_id: str,
    now_ms: int,
    refresh: revision_module.ProjectionRefresh | None = None,
    batch: bool = False,
    verified_geo_ids: set[str] | None = None,
    suggestion_token: str | None = None,
) -> dict[str, Any]:
    """One ASSIGN/UNASSIGN/RESTORE_AUTO request (single item or one atomic batch)."""
    request_id = check_request_id(request_id)
    normalized = _check_batch_size(items)
    payload = _request_payload(normalized)
    if suggestion_token is not None:
        if batch or len(normalized) != 1 or normalized[0]["origin"] != "CONFIRMED_SUGGESTION":
            raise fail("VALIDATION_ERROR", "a suggestion preview requires one confirmation")
        payload["suggestion_token"] = suggestion_token
    digest = payload_sha256(payload)
    existing = _existing_operation(connection, request_id)
    if existing is not None:
        if str(existing["payload_sha256"]) != digest:
            raise fail(
                PLACE_IDEMPOTENCY_CONFLICT,
                "this request_id is already bound to a different payload",
                operation_id=str(existing["operation_id"]),
            )
        return operation_result(connection, existing)

    actions = {item["action"] for item in normalized}
    if len(actions) != 1:
        raise fail("VALIDATION_ERROR", "one operation must use a single action", actions=sorted(actions))
    action = next(iter(actions))
    operation_type = (
        f"BATCH_{action}" if batch else OPERATION_BY_ACTION[action]
    )

    prepared: list[dict[str, Any]] = []
    for item in normalized:
        asset_id = int(item["asset_id"])
        _require_asset(connection, asset_id)
        row = current_row(connection, asset_id)
        current_revision = 0 if row is None else int(row["revision"])
        if current_revision != int(item["expected_revision"]):
            raise fail(
                PLACE_ASSIGNMENT_CONFLICT,
                "the current assignment revision is not the expected one",
                asset_ids=[asset_id],
                expected_revision=int(item["expected_revision"]),
                current_revision=current_revision,
            )
        target = item["target_place_id"]
        if suggestion_token is not None:
            preview = suggestion_module.suggestion_previews(
                connection, [asset_id], legacy_ids=lambda: verified_geo_ids or set()
            ).get(asset_id)
            if (not preview or preview["suggestion_token"] != suggestion_token
                    or preview["target_place_id"] != target):
                raise fail(PLACE_SUGGESTION_REVISION_STALE, "the displayed suggestion has changed")
        if action == "ASSIGN":
            _require_active_place(connection, int(target))
            if not is_source_backed_place(
                connection, int(target), verified_geo_ids=verified_geo_ids
            ):
                raise fail(
                    PLACE_NOT_FOUND,
                    "new manual assignments require a place from the active validated source directory",
                    place_id=int(target),
                )
        before = assignment_view(row)
        previous_place = None if before is None or before["place_id"] is None else int(before["place_id"])
        # ADR-0005 §5: assign A->B excludes A, and an explicit assign of B also clears B's
        # own exclusion. Both may happen in one item, so the item carries a bounded list.
        wanted_exclusions: dict[int, bool] = {}
        if action == "ASSIGN":
            if previous_place is not None and previous_place != int(target):
                wanted_exclusions[previous_place] = True
            row_exclusion = _exclusion_row(connection, asset_id=asset_id, place_id=int(target))
            if row_exclusion is not None and int(row_exclusion["active"]) == 1:
                wanted_exclusions[int(target)] = False
        elif action == "UNASSIGN" and previous_place is not None:
            wanted_exclusions[previous_place] = True
        deltas: list[dict[str, int]] = []
        for place_id, wanted in sorted(wanted_exclusions.items()):
            row_exclusion = _exclusion_row(connection, asset_id=asset_id, place_id=place_id)
            current_active = 0 if row_exclusion is None else int(row_exclusion["active"])
            if current_active != (1 if wanted else 0):
                deltas.append(
                    {"place_id": place_id, "before": current_active, "after": 1 if wanted else 0}
                )
        prepared.append(
            {
                "asset_id": asset_id,
                "action": action,
                "target_place_id": target,
                "expected_revision": current_revision,
                "previous_place": previous_place,
                "before": before,
                "after_state": _target_state(action, target, item.get("origin")),
                "exclusion_deltas": deltas,
                "cleared": [
                    delta["place_id"]
                    for delta in deltas
                    if delta["before"] == 1 and delta["after"] == 0
                ],
                "changed": _mode_key(before)
                != _mode_key(_target_state(action, target, item.get("origin"))),
            }
        )

    # ADR-0005 §11: a lock or an exclusion change can change which machine candidates are
    # still visible, so the independent suggestion revision is reconciled in the same
    # transaction. Assets whose effective state cannot move are not even inspected.
    affected = sorted(
        {
            int(item["asset_id"])
            for item in prepared
            if item["changed"] or item["exclusion_deltas"]
        }
    )
    suggestion_before = {
        asset_id: suggestion_module.visible_signature(connection, asset_id)
        for asset_id in affected
    }

    operation_id = operation_id_for(request_id)
    operation_revision = _next_operation_revision(connection)
    connection.execute(
        "INSERT INTO place_operations(operation_id, request_id, payload_sha256, operation_type, "
        "operation_revision, actor, atomic, status, undo_of_operation_id, "
        "catalog_filter_revision, created_at, committed_at) "
        "VALUES (?, ?, ?, ?, ?, 'LOCAL_USER', 1, 'COMMITTED', NULL, 0, ?, ?)",
        (
            operation_id,
            request_id,
            digest,
            operation_type,
            operation_revision,
            int(now_ms),
            int(now_ms),
        ),
    )

    rendered: list[dict[str, Any]] = []
    changed_assets: list[int] = []
    for index, item in enumerate(prepared):
        asset_id = int(item["asset_id"])
        changed = bool(item["changed"])
        if changed:
            after_view = _write_assignment(
                connection,
                asset_id=asset_id,
                state=item["after_state"],
                revision=int(item["expected_revision"]) + 1,
                operation_id=operation_id,
                now_ms=int(now_ms),
                created_at=int(now_ms),
            )
            changed_assets.append(asset_id)
        else:
            after_view = item["before"]
        for delta in item["exclusion_deltas"]:
            _set_exclusion(
                connection,
                asset_id=asset_id,
                place_id=int(delta["place_id"]),
                active=bool(delta["after"]),
                operation_id=operation_id,
                now_ms=int(now_ms),
            )
            if asset_id not in changed_assets:
                changed_assets.append(asset_id)
        connection.execute(
            "INSERT INTO place_operation_items(operation_id, item_index, asset_id, place_id, "
            "action, target_place_id, expected_revision, before_assignment_json, "
            "after_assignment_json, exclusion_deltas_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                operation_id,
                index,
                asset_id,
                item["previous_place"],
                str(item["action"]),
                item["target_place_id"],
                int(item["expected_revision"]),
                _snapshot(
                    None if item["before"] is None else {
                        key: item["before"][key]
                        for key in ("revision", "mode", "place_id", "origin")
                    }
                ),
                _snapshot(after_view),
                json.dumps(item["exclusion_deltas"], separators=(",", ":")),
            ),
        )
        rendered.append(
            {
                "asset_id": asset_id,
                "action": str(item["action"]),
                "assignment": after_view,
                "changed": changed or bool(item["exclusion_deltas"]),
                "cleared_exclusions": list(item["cleared"]),
            }
        )

    filter_revision = (
        revision_module.bump_filter_revision(
            connection,
            cause=revision_module.CAUSE_EFFECTIVE_ASSIGNMENT_CHANGED,
            now_ms=int(now_ms),
            asset_ids=sorted(set(changed_assets)),
            refresh=refresh,
        )
        if changed_assets
        else revision_module.read_filter_revision(connection)
    )
    if affected:
        suggestion_module.reconcile_suggestion_visibility(
            connection,
            before=suggestion_before,
            asset_ids=affected,
            now_ms=int(now_ms),
        )
    connection.execute(
        "UPDATE place_operations SET catalog_filter_revision = ? WHERE operation_id = ?",
        (int(filter_revision), operation_id),
    )
    return {
        "operation_id": operation_id,
        "operation_type": operation_type,
        "operation_revision": int(operation_revision),
        "status": "COMMITTED",
        "undo_of_operation_id": None,
        "changed": bool(changed_assets),
        "catalog_filter_revision": int(filter_revision),
        "replayed": False,
        "items": rendered,
    }
