"""Per-library manual tags and conservative published-member reads.

All mutation entry points own an IMMEDIATE transaction and require a library token.
Published automatic results are visible only while their inputs remain current.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import unicodedata
from collections.abc import Sequence

from photo_search.catalog.db import Catalog
from photo_search.catalog.image_policy import image_location_sql
from photo_search.catalog.video import media_location_sql
from photo_search.taken_time.contract import RULES_VERSION, RULES_VERSION_KEY


def preview_enabled() -> bool:
    """The D2 manual feature is independent of automatic recognition."""
    return os.environ.get("PHOTO_SEARCH_TAGS_PREVIEW", "1") == "1"


TRIAL_ENABLED_KEY = "tag_trial_enabled"


def trial_requested(db: sqlite3.Connection | None = None) -> bool:
    if not preview_enabled():
        return False
    if db is not None:
        row = db.execute("SELECT value FROM metadata WHERE key=?", (TRIAL_ENABLED_KEY,)).fetchone()
        if row is not None:
            return row[0] == "1"
    return os.environ.get("PHOTO_SEARCH_TAGS_TRIAL") == "1"


def trial_allowed(db: sqlite3.Connection) -> bool:
    """Check again under the claim/commit snapshot, including resumed work."""
    return trial_requested(db) and bool(db.execute(f"SELECT {_TIME_TRUST}").fetchone()[0])


_PIN_KEY = "tag_pinned_ids"


def pins(db: sqlite3.Connection) -> list[int]:
    row = db.execute("SELECT value FROM metadata WHERE key=?", (_PIN_KEY,)).fetchone()
    if row is None:
        return []
    value = json.loads(row[0])
    if (
        not isinstance(value, list)
        or len(value) > 6
        or any(type(x) is not int or not 1 <= x < 2**63 for x in value)
        or len(set(value)) != len(value)
    ):
        raise ValueError("主题置顶数据无效")
    return value


def _save_pins(db: sqlite3.Connection, value: list[int]) -> None:
    db.execute(
        "INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (_PIN_KEY, json.dumps(value)),
    )


class TagConflict(ValueError):
    """A stale version, replay mismatch, unavailable object, or wrong library."""


def library_identity(db: sqlite3.Connection) -> str:
    return str(
        db.execute("SELECT identity FROM tag_library_identity WHERE singleton=1").fetchone()[0]
    )


def _check_library(db: sqlite3.Connection, identity: str) -> None:
    if not identity or library_identity(db) != identity:
        raise TagConflict("wrong library")


def _name(name: str) -> tuple[str, str]:
    display = unicodedata.normalize("NFKC", name).strip()
    if not display or len(display) > 100:
        raise ValueError("name must have 1 to 100 characters")
    return display, display.casefold()


def create_personal(catalog: Catalog, identity: str, name: str, *, request_id: str) -> int:
    display, normalized = _name(name)
    payload = _request_payload(request_id, ["create", identity, display])
    with catalog.write() as db:
        _check_library(db, identity)
        replay = _replay(db, request_id, payload)
        if replay is not None:
            return replay
        try:
            cursor = db.execute(
                "INSERT INTO tags(kind,name,normalized_name) VALUES (?,?,?)",
                ("PERSONAL", display, normalized),
            )
        except sqlite3.IntegrityError as exc:
            raise TagConflict("personal tag name already exists") from exc
        tag_id = int(cursor.lastrowid)
        db.execute("INSERT INTO tag_requests VALUES (?,?,?)", (request_id, payload, tag_id))
        return tag_id


def rule_references(db: sqlite3.Connection, identity: str, tag_id: int) -> dict:
    """Stream the matching rules only when checking or confirming deactivation."""
    _check_library(db, identity)
    if not db.execute(
        "SELECT 1 FROM tags WHERE tag_id=? AND kind='PERSONAL' AND active=1", (tag_id,)
    ).fetchone():
        raise TagConflict("tag unavailable or version changed")
    rows = db.execute(
        """SELECT smart_id,instance_token,rule_revision,name FROM photo_smart_collections
           WHERE json_extract(rule_json,'$.request.tag_filter.library_id')=:library
             AND (json_extract(rule_json,'$.request.tag_filter.fixed_id')=:tag
                  OR EXISTS (SELECT 1 FROM json_each(rule_json,'$.request.tag_filter.include_ids')
                             WHERE value=:tag)
                  OR EXISTS (SELECT 1 FROM json_each(rule_json,'$.request.tag_filter.exclude_ids')
                             WHERE value=:tag))
           ORDER BY smart_id""",
        {"library": identity, "tag": tag_id},
    )
    digest = hashlib.sha256(json.dumps([identity, tag_id]).encode())
    count, names = 0, []
    for row in rows:
        digest.update(json.dumps(list(row), separators=(",", ":")).encode())
        if count < 3:
            names.append(row["name"])
        count += 1
    return {"count": count, "names": names, "reference_version": digest.hexdigest()}


def update_personal(
    catalog: Catalog,
    identity: str,
    tag_id: int,
    *,
    expected_version: int,
    request_id: str,
    name: str | None = None,
    active: bool | None = None,
    reference_version: str | None = None,
) -> int:
    if name is None and active is None:
        raise ValueError("no tag changes")
    values = ["update", identity, tag_id, expected_version, name, active]
    if reference_version is not None:
        values.append(reference_version)
    payload = _request_payload(request_id, values)
    with catalog.write() as db:
        _check_library(db, identity)
        replay = _replay(db, request_id, payload)
        if replay is not None:
            return replay
        row = db.execute(
            "SELECT kind,member_version FROM tags WHERE tag_id=?", (tag_id,)
        ).fetchone()
        if row is None or row[0] != "PERSONAL" or row[1] != expected_version:
            raise TagConflict("tag unavailable or version changed")
        if active is False:
            refs = rule_references(db, identity, tag_id)
            if (refs["count"] or reference_version is not None) and reference_version != refs[
                "reference_version"
            ]:
                raise TagConflict("tag references changed")
        if name is not None:
            display, normalized = _name(name)
            try:
                db.execute(
                    "UPDATE tags SET name=?,normalized_name=? WHERE tag_id=?",
                    (display, normalized, tag_id),
                )
            except sqlite3.IntegrityError as exc:
                raise TagConflict("personal tag name already exists") from exc
        if active is not None:
            db.execute("UPDATE tags SET active=? WHERE tag_id=?", (int(active), tag_id))
            if not active:
                pinned = pins(db)
                if tag_id in pinned:
                    _save_pins(db, [i for i in pinned if i != tag_id])
        db.execute("UPDATE tags SET member_version=member_version+1 WHERE tag_id=?", (tag_id,))
        result = expected_version + 1
        db.execute("INSERT INTO tag_requests VALUES (?,?,?)", (request_id, payload, result))
        return result


def _request_payload(request_id: str, values: list) -> str:
    if not isinstance(request_id, str) or not request_id or len(request_id) > 200:
        raise ValueError("invalid request id")
    return json.dumps(values, ensure_ascii=False, separators=(",", ":"))


def _replay(db: sqlite3.Connection, request_id: str, payload: str) -> int | None:
    row = db.execute(
        "SELECT payload,result_version FROM tag_requests WHERE request_id=?", (request_id,)
    ).fetchone()
    if row is None:
        return None
    if row[0] != payload:
        raise TagConflict("request id reused with different input")
    return int(row[1])


def decide(
    catalog: Catalog,
    identity: str,
    *,
    request_id: str,
    tag_id: int,
    asset_ids: Sequence[int],
    action: str,
    expected_version: int,
) -> int:
    """Apply INCLUDE, EXCLUDE or RESTORE atomically; replay returns original version."""
    ids = _page_ids(asset_ids)
    if not ids or len(ids) != len(asset_ids) or action not in ("INCLUDE", "EXCLUDE", "RESTORE"):
        raise ValueError("invalid tag decision request")
    payload = _request_payload(
        request_id, ["decide", identity, tag_id, ids, action, expected_version]
    )
    with catalog.write() as db:
        _check_library(db, identity)
        replay = _replay(db, request_id, payload)
        if replay is not None:
            return replay
        tag = db.execute(
            "SELECT kind,active,member_version FROM tags WHERE tag_id=?", (tag_id,)
        ).fetchone()
        if tag is None or not tag[1] or tag[2] != expected_version:
            raise TagConflict("tag unavailable or version changed")
        if tag[0] == "PERSONAL" and action == "EXCLUDE":
            raise ValueError("personal tags support include and remove only")
        placeholders = ",".join("?" for _ in ids)
        count = db.execute(
            f"""SELECT COUNT(*) FROM assets a WHERE a.asset_id IN ({placeholders})
            AND {_VISIBLE}""",
            ids,
        ).fetchone()[0]
        if count != len(ids):
            raise TagConflict("asset unavailable or being cleaned")
        for asset_id in ids:
            db.execute(
                "DELETE FROM asset_tags WHERE asset_id=? AND tag_id=? AND source='USER'",
                (asset_id, tag_id),
            )
            if action != "RESTORE":
                db.execute(
                    "INSERT INTO asset_tags(asset_id,tag_id,source,decision) VALUES (?,?,'USER',?)",
                    (asset_id, tag_id, action),
                )
        version = expected_version + 1
        db.execute("UPDATE tags SET member_version=? WHERE tag_id=?", (version, tag_id))
        db.execute("INSERT INTO tag_requests VALUES (?,?,?)", (request_id, payload, version))
        return version


# The machine branch requires a matching current rule and confirmed active vector entry.
# A future processor using additional evidence must extend the binding before publishing it.
# A clock rules change invalidates sunset globally. Check the single metadata
# row at read time instead of rewriting all per-photo receipts on upgrade.
_TIME_TRUST = f"""EXISTS (SELECT 1 FROM metadata WHERE key='{RULES_VERSION_KEY}'
    AND value='{RULES_VERSION}')"""
_CURRENT_CONTEXT = f"""(t.system_key<>'T036' OR {_TIME_TRUST}) AND EXISTS (
 SELECT 1 FROM index_generations g
 JOIN active_search_profile ap ON ap.state_id=1
 JOIN search_profiles sp ON sp.profile_id=ap.profile_id AND sp.space_id=g.space_id
   AND sp.image_generation_id=g.generation_id AND sp.embedding_processor_id=g.processor_id
 WHERE g.generation_id=b.generation_id AND g.space_id=b.space_id AND g.processor_id=b.processor_id
   AND g.state='READY' AND g.is_active=1 AND c.input_sha256=a.sha256
   AND EXISTS (SELECT 1 FROM file_locations pic WHERE pic.asset_id=a.asset_id
               AND pic.availability='PRESENT' AND {image_location_sql("pic")}))"""

_CURRENT_VECTOR = """EXISTS (
 SELECT 1 FROM index_generations g
 JOIN index_entries e ON e.asset_id=a.asset_id AND e.space_id=g.space_id
   AND e.generation_id=g.generation_id AND e.state='CONFIRMED'
   AND e.artifact_id=c.artifact_id AND e.confirmation_revision=c.confirmation_revision
 JOIN artifacts ar ON ar.artifact_id=e.artifact_id AND ar.processor_id=g.processor_id
   AND ar.space_id=g.space_id AND ar.dimension=g.dimension AND ar.artifact_type='embedding'
   AND ar.lifecycle_state='PUBLISHED' AND ar.input_revision=a.sha256 AND ar.artifact_revision='embedding.v1'
 JOIN jobs j ON j.job_id=ar.job_id AND j.subject_type='asset' AND j.subject_id=CAST(a.asset_id AS TEXT)
 WHERE g.generation_id=b.generation_id AND g.space_id=b.space_id AND g.processor_id=b.processor_id)"""
_PUBLISHED_RULE = """JOIN tag_rules r ON r.enabled=1
 CROSS JOIN tags t ON t.tag_id=r.tag_id AND r.definition_version=t.definition_version AND t.active=1
 JOIN tag_rule_packages p ON p.package_id=r.package_id AND p.enabled=1
 JOIN tag_batches b ON b.batch_id=r.published_batch_id AND b.package_id=p.package_id
   AND b.rule_version=p.rule_version AND b.state='PUBLISHED'"""
_NEEDS_EVIDENCE = """EXISTS (SELECT 1 FROM tag_run_rules rr
    WHERE rr.batch_id=b.batch_id AND rr.tag_id=t.tag_id
      AND (json_extract(rr.rule_json,'$.ocr_mode') IN ('required','optional')
        OR (t.system_key IN ('T036','T152') AND json_extract(rr.rule_json,'$.trial') IS NOT NULL)))"""
_MACHINE_MATCH = f"""NOT EXISTS (SELECT 1 FROM asset_tags u
 WHERE u.asset_id=a.asset_id AND u.tag_id=t.tag_id AND u.source='USER')
 AND {_CURRENT_CONTEXT} AND {_CURRENT_VECTOR}
 AND (NOT {_NEEDS_EVIDENCE}
   OR EXISTS (SELECT 1 FROM tag_ocr_evidence oe WHERE oe.asset_id=a.asset_id
      AND oe.batch_id=b.batch_id AND oe.tag_id=t.tag_id AND oe.state='READY'))"""
_VISIBLE = f"""a.state='ACTIVE' AND EXISTS (SELECT 1 FROM file_locations l
 WHERE l.asset_id=a.asset_id AND l.availability='PRESENT' AND {media_location_sql("l")})
 AND NOT EXISTS (SELECT 1 FROM asset_retention_barriers z WHERE z.asset_id=a.asset_id)"""


def members(
    db: sqlite3.Connection, identity: str, tag_id: int, *, after: int = 0, limit: int = 100
) -> list[int]:
    _check_library(db, identity)
    if not 1 <= limit <= 1000 or after < 0:
        raise ValueError("invalid page")
    tag = db.execute("SELECT active FROM tags WHERE tag_id=?", (tag_id,)).fetchone()
    if tag is None or not tag[0]:
        raise TagConflict("tag unavailable")
    # Start from the indexed member candidates, not a scan over every asset.
    rows = db.execute(
        f"""SELECT candidate.asset_id FROM asset_tags candidate
      JOIN assets a ON a.asset_id=candidate.asset_id JOIN tags t ON t.tag_id=candidate.tag_id
      WHERE t.tag_id=? AND t.active=1 AND candidate.source='USER' AND candidate.batch_id IS NULL
        AND candidate.decision='INCLUDE' AND candidate.asset_id>? AND {_VISIBLE}
      UNION
      SELECT candidate.asset_id FROM asset_tags candidate
      JOIN assets a ON a.asset_id=candidate.asset_id
      {_PUBLISHED_RULE}
      JOIN tag_coverage c ON c.asset_id=a.asset_id AND c.package_id=p.package_id
        AND c.batch_id=b.batch_id AND c.status='COMPLETE'
      WHERE r.tag_id=? AND candidate.tag_id=r.tag_id AND candidate.source='MACHINE' AND candidate.batch_id=b.batch_id
        AND candidate.asset_id>? AND {_VISIBLE} AND {_MACHINE_MATCH}
      ORDER BY 1 LIMIT ?""",
        (tag_id, after, tag_id, after, limit),
    ).fetchall()
    return [int(row[0]) for row in rows]


def _page_ids(asset_ids: Sequence[int]) -> list[int]:
    if len(asset_ids) > 100 or any(type(x) is not int or x <= 0 for x in asset_ids):
        raise ValueError("invalid asset page")
    return sorted(set(asset_ids))


def tags_for_assets(
    db: sqlite3.Connection, identity: str, asset_ids: Sequence[int]
) -> dict[int, list[int]]:
    _check_library(db, identity)
    ids = _page_ids(asset_ids)
    result: dict[int, list[int]] = {x: [] for x in ids}
    if not ids:
        return result
    placeholders = ",".join("?" for _ in ids)
    rows = db.execute(
        f"""SELECT a.asset_id,t.tag_id FROM assets a
       JOIN asset_tags u INDEXED BY idx_asset_tags_user ON u.asset_id=a.asset_id AND u.source='USER' AND u.decision='INCLUDE'
       JOIN tags t ON t.tag_id=u.tag_id AND t.active=1
       WHERE a.asset_id IN ({placeholders}) AND {_VISIBLE}
       UNION ALL
       SELECT a.asset_id,t.tag_id FROM assets a
       {_PUBLISHED_RULE}
       CROSS JOIN asset_tags m ON m.asset_id=a.asset_id AND m.tag_id=t.tag_id
         AND m.source='MACHINE' AND m.batch_id=b.batch_id
       JOIN tag_coverage c ON c.asset_id=a.asset_id AND c.package_id=p.package_id
         AND c.batch_id=b.batch_id AND c.status='COMPLETE'
       WHERE a.asset_id IN ({placeholders}) AND {_VISIBLE} AND {_MACHINE_MATCH}
       ORDER BY 1,2""",
        (*ids, *ids),
    ).fetchall()
    for asset_id, tag_id in rows:
        result[int(asset_id)].append(int(tag_id))
    return result


def list_tags(
    db: sqlite3.Connection, identity: str, *, after: int = 0, limit: int = 100
) -> list[sqlite3.Row]:
    """Page definitions by stable local ID, including disabled tags for management."""
    _check_library(db, identity)
    if not 1 <= limit <= 100 or after < 0:
        raise ValueError("invalid page")
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    return cursor.execute(
        """SELECT tag_id,system_key,kind,name,category,sort_order,active,
                  definition_version,member_version,cover_asset_id
           FROM tags WHERE tag_id>? ORDER BY tag_id LIMIT ?""",
        (after, limit),
    ).fetchall()


def manual_decisions(
    db: sqlite3.Connection, identity: str, asset_ids: Sequence[int]
) -> dict[int, dict[int, str]]:
    """Return explicit decisions separately from effective membership, including exclusions."""
    _check_library(db, identity)
    ids = _page_ids(asset_ids)
    result: dict[int, dict[int, str]] = {asset_id: {} for asset_id in ids}
    if not ids:
        return result
    placeholders = ",".join("?" for _ in ids)
    for asset_id, tag_id, decision in db.execute(
        f"""SELECT a.asset_id,u.tag_id,u.decision FROM assets a
            JOIN asset_tags u INDEXED BY idx_asset_tags_user ON u.asset_id=a.asset_id AND u.source='USER'
            WHERE a.asset_id IN ({placeholders}) AND {_VISIBLE}""",
        ids,
    ):
        result[asset_id][tag_id] = decision
    return result


def coverage_status(
    db: sqlite3.Connection, identity: str, tag_id: int, asset_ids: Sequence[int]
) -> dict[int, str]:
    """Report COMPLETE, WAITING, FAILED, MISSING or STALE for the published rule.

    COMPLETE includes a verified zero-hit outcome. No rule or row means MISSING;
    an obsolete input, generation, or vector confirmation is STALE.
    """
    _check_library(db, identity)
    ids = _page_ids(asset_ids)
    result = {asset_id: "MISSING" for asset_id in ids}
    if not ids:
        return result
    q = ",".join("?" for _ in ids)
    rows = db.execute(
        f"""SELECT a.asset_id,c.status,{_CURRENT_CONTEXT} AS current_context,
      {_CURRENT_VECTOR} AS current_vector,c.artifact_id,c.confirmation_revision,
      CASE WHEN {_NEEDS_EVIDENCE}
        THEN COALESCE((SELECT oe.state FROM tag_ocr_evidence oe WHERE oe.asset_id=a.asset_id
          AND oe.batch_id=b.batch_id AND oe.tag_id=t.tag_id),'STALE') ELSE 'READY' END AS evidence_state
      FROM assets a
      {_PUBLISHED_RULE}
      JOIN tag_coverage c ON c.asset_id=a.asset_id AND c.package_id=p.package_id AND c.batch_id=b.batch_id
      WHERE r.tag_id=? AND a.asset_id IN ({q}) AND {_VISIBLE}""",
        (tag_id, *ids),
    ).fetchall()
    for asset_id, status, context, current, artifact, revision, evidence_state in rows:
        if not context or ((artifact is not None or revision is not None) and not current):
            result[int(asset_id)] = "STALE"
        elif status == "COMPLETE":
            result[int(asset_id)] = "COMPLETE" if evidence_state == "READY" else evidence_state
        elif status in ("FAILED", "MISSING"):
            result[int(asset_id)] = str(status)
    return result
