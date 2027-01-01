"""Read-only theme directory and member snapshots shared by both timeline routes."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import threading
import unicodedata
from collections import OrderedDict
from typing import Any

from photo_search.api.errors import ApiError
from photo_search.catalog.image_policy import image_location_sql
from photo_search.catalog.sqlite_io import _readonly_uri
from photo_search.tags import _MACHINE_MATCH, _PUBLISHED_RULE, _VISIBLE, library_identity, pins

# Search hints only. The canonical keys and display order live in the catalog.
_ALIASES = {
    "T075": ("单车", "單車", "自行車"),
    "T027": ("海岸", "沙滩", "沙灘", "海邊"),
    "T046": ("花",),
    "T054": ("犬",),
    "T053": ("貓",),
    "T082": ("爬山", "登山", "徒步"),
    "T042": ("晚霞", "朝霞"),
    "T036": ("夕阳", "夕陽", "落日"),
    "T121": ("云朵", "雲彩"),
    "T100": ("博物馆", "美术馆", "博物館", "美術館"),
    "T156": ("舞台", "音乐会", "演唱会"),
    "T144": ("二次元", "动画"),
    "T099": ("樂器",),
    "T160": ("办公室", "辦公室"),
    "T152": ("人像摄影", "肖像"),
    "T083": ("骑车", "騎行"),
    "T016": ("食物", "餐饮"),
}

_MAX_ID = 2**63 - 1
_INIT = threading.Lock()


class SummaryCache:
    """One optional read-only change observer per open library.

    Worker connections are short-lived. Compare data_version only on this one
    observer, bracketing acquisition of each worker's pinned SQLite snapshot.
    No transaction is held open between requests. Never cache membership lists.
    """

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.db = None
        self.closed = False
        self.entries = OrderedDict()
        self.album_entries = OrderedDict()

    def close(self):
        with self.lock:
            if self.db is not None:
                self.db.close()
            self.closed = True
            self.entries.clear()
            self.album_entries.clear()

    def _version(self):
        if self.closed:
            return None
        if self.db is None:
            self.db = sqlite3.connect(
                _readonly_uri(self.path, immutable=False),
                uri=True,
                check_same_thread=False,
                isolation_level=None,
            )
        return self.db.execute("PRAGMA data_version").fetchone()[0]

    def before_snapshot(self):
        with self.lock:
            return self._version()

    def read_album(self, key, before, calculate):
        """Cache only bounded album summaries against a bracketed snapshot."""
        with self.lock:
            stable = before is not None and before == self._version()
            cache_key = (before, key)
            if stable and cache_key in self.album_entries:
                self.album_entries.move_to_end(cache_key)
                return self.album_entries[cache_key]
        result = calculate()
        with self.lock:
            if stable and before == self._version():
                self.album_entries[cache_key] = result
                self.album_entries.move_to_end(cache_key)
                while len(self.album_entries) > 64:
                    self.album_entries.popitem(last=False)
        return result

    def read(self, db, rows, manual, before):
        with self.lock:
            stable = before is not None and before == self._version()
            result = {
                r["tag_id"]: self.entries[before, manual, r["tag_id"]]
                for r in rows
                if stable and (before, manual, r["tag_id"]) in self.entries
            }
        missing = [r for r in rows if r["tag_id"] not in result]
        if missing:
            fresh = _summaries(db, missing, manual)
            result.update(fresh)
            with self.lock:
                if stable and before == self._version():
                    for tag, value in fresh.items():
                        self.entries[before, manual, tag] = value
                    while len(self.entries) > 256:
                        self.entries.popitem(last=False)
        return result


def cache_for(catalog):
    with _INIT:
        cache = getattr(catalog, "_tag_summary_cache", None)
        if cache is None:
            cache = SummaryCache(catalog.db_path)
            catalog.add_close_callback(cache.close)
            catalog._tag_summary_cache = cache
        return cache


def _error(message: str, status: int = 409) -> ApiError:
    return ApiError(
        "TAG_SCOPE_STALE" if status == 409 else "VALIDATION_ERROR", message, status=status
    )


def _encode(value: list) -> str:
    raw = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode(value: str) -> list:
    try:
        if not value or len(value) > 2048:
            raise ValueError
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        result = json.loads(raw)
        if not isinstance(result, list) or _encode(result) != value:
            raise ValueError
        return result
    except (ValueError, UnicodeError, TypeError, RecursionError) as exc:
        raise _error("无效的主题范围", 422) from exc


def _membership_rows(source, restriction, *, manual=False, asset_first=False):
    """Shared effective membership rules; callers supply only internal SQL fragments."""
    user = f"""SELECT candidate.tag_id, candidate.asset_id FROM {source}
      JOIN tags t ON t.tag_id=candidate.tag_id
      WHERE ({restriction}) AND t.active=1 AND candidate.source='USER'
      AND candidate.batch_id IS NULL AND candidate.decision='INCLUDE' AND {_VISIBLE}"""
    if manual:
        return user
    # An album already supplies the assets. Do not drive this branch from
    # all COMPLETE coverage rows in a published batch.
    coverage_join = "CROSS JOIN" if asset_first else "JOIN"
    machine = f"""SELECT candidate.tag_id, candidate.asset_id FROM {source}
      {_PUBLISHED_RULE}
      {coverage_join} tag_coverage c ON c.asset_id=a.asset_id AND c.package_id=p.package_id
        AND c.batch_id=b.batch_id AND c.status='COMPLETE'
      WHERE ({restriction}) AND candidate.tag_id=r.tag_id AND candidate.source='MACHINE'
      AND candidate.batch_id=b.batch_id AND {_VISIBLE} AND {_MACHINE_MATCH}"""
    # A manual decision masks every machine row.
    return user + " UNION ALL " + machine


def _members(ids, manual):
    marks = ",".join("?" for _ in ids)
    sql = _membership_rows(
        "asset_tags candidate JOIN assets a ON a.asset_id=candidate.asset_id",
        f"candidate.tag_id IN ({marks})",
        manual=manual,
    )
    return sql, ids if manual else ids + ids


def _summaries(db, rows, manual):
    """One ordered query for the visible page of tags. No per-photo SQL.

    OCR withdrawal, offline locations and replacement receipts can remove effective
    members without moving member_version. Bind the exact ordered IDs as well.
    Keep only one counter, a cover and a streaming digest per requested tag.
    """
    if not rows:
        return {}
    desired = {r["tag_id"]: r["cover_asset_id"] for r in rows}
    result = {i: [0, None, hashlib.blake2b(digest_size=16)] for i in desired}
    sql, params = _members(list(desired), manual)
    for tag, asset in db.execute(sql + " ORDER BY 1,2", params):
        info = result[tag]
        info[0] += 1
        if info[1] is None or asset == desired[tag]:
            info[1] = asset
        info[2].update(asset.to_bytes(8, "big"))
    return {tag: (n, cover, digest.hexdigest()) for tag, (n, cover, digest) in result.items()}


def _key(identity, row, manual, digest):
    return _encode(
        [
            "t1",
            identity,
            row["tag_id"],
            row["definition_version"],
            row["member_version"],
            manual,
            digest,
        ]
    )


def scope(db: Any, token: str, cache=None, before=None) -> tuple[str, list[Any], dict[str, Any]]:
    value = _decode(token)
    if (
        len(value) != 7
        or value[0] != "t1"
        or type(value[2]) is not int
        or not 1 <= value[2] <= _MAX_ID
        or type(value[5]) is not bool
    ):
        raise _error("无效的主题参数", 422)
    identity = library_identity(db)
    tag, manual = value[2], value[5]
    row = db.execute("SELECT * FROM tags WHERE tag_id=? AND active=1", (tag,)).fetchone()
    if row is None or identity != value[1]:
        raise _error("主题已变化，请刷新范围")
    summary = cache.read(db, [row], manual, before) if cache else _summaries(db, [row], manual)
    if token != _key(identity, row, manual, summary[tag][2]):
        raise _error("主题已变化，请刷新范围")
    sql, params = _members([tag], manual)
    return f"a.asset_id IN (SELECT asset_id FROM ({sql}))", params, {"tag_key": token}


def _normalize(value):
    return unicodedata.normalize("NFKC", value).strip().casefold()


_COMPATIBLE_BATCH = """EXISTS (SELECT 1 FROM active_search_profile ap
            JOIN search_profiles sp ON sp.profile_id=ap.profile_id
            JOIN index_generations g ON g.generation_id=sp.image_generation_id AND g.space_id=sp.space_id
              AND g.processor_id=sp.embedding_processor_id
            WHERE ap.state_id=1 AND g.state='READY' AND g.is_active=1
              AND g.generation_id=b.generation_id AND g.space_id=b.space_id AND g.processor_id=b.processor_id)"""


def publication_state(db, ids=None):
    """Read active rule metadata only. Never inspect photo membership for picker eligibility."""
    restriction = "" if ids is None else " WHERE r.tag_id IN (" + ",".join("?" for _ in ids) + ")"
    rows = db.execute(
        f"""
        SELECT r.tag_id, b.batch_id, p.package_id, b.generation_id, b.space_id, b.processor_id,
          {_COMPATIBLE_BATCH}
        FROM (SELECT 1) {_PUBLISHED_RULE} {restriction}
    """,
        tuple(ids or ()),
    )
    published, incompatible = {}, set()
    for row in rows:
        if row[-1]:
            published[row[0]] = list(row[1:-1])
        else:
            incompatible.add(row[0])
    return published, incompatible


def _progress(db, identity, details):
    state = db.execute(
        "SELECT enabled,paused FROM tag_incremental_state WHERE singleton=1"
    ).fetchone()
    run = db.execute(
        "SELECT processed,missing,failed,state FROM tag_runs WHERE library_id=? "
        "ORDER BY rowid DESC LIMIT 1",
        (identity,),
    ).fetchone()
    from photo_search.tags import TagConflict
    from photo_search.tags.runs import _space

    try:
        current = _space(db)
        active = (current.generation_id, current.space_id, current.processor_id, current.dimension)
    except TagConflict:
        active = None
    info = {
        "enabled": bool(state[0]),
        "paused": bool(state[1]),
        "indexed": active is not None,
        "state": run[3] if run else "NOT_STARTED",
        "processed": int(run[0]) if run else 0,
        "run_missing": int(run[1]) if run else 0,
        "run_failed": int(run[2]) if run else 0,
    }
    if details:
        info["waiting"], info["failed"] = db.execute(
            "SELECT count(*) FILTER(WHERE attempts < 3), count(*) FILTER(WHERE attempts >= 3) "
            "FROM tag_incremental_queue"
        ).fetchone()
        generation, space, processor, dimension = tuple(active) if active else (None,) * 4
        # A photo counts as processed when at least one current published rule
        # has valid coverage, including zero hits. Pending OCR is separate.
        from photo_search.tags import _CURRENT_CONTEXT, _CURRENT_VECTOR

        info["total"], info["confirmed"], info["covered"] = db.execute(
            f"""
          SELECT count(*),count(ar.artifact_id),count(*) FILTER(WHERE ar.artifact_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM tag_coverage c {_PUBLISHED_RULE}
            WHERE c.asset_id=a.asset_id AND c.batch_id=b.batch_id AND c.package_id=p.package_id
            AND c.status='COMPLETE' AND {_CURRENT_CONTEXT} AND {_CURRENT_VECTOR}
            AND (NOT EXISTS (SELECT 1 FROM tag_run_rules tr WHERE tr.batch_id=b.batch_id AND tr.tag_id=t.tag_id
                AND json_extract(tr.rule_json,'$.ocr_mode') IN ('optional','required'))
              OR EXISTS (SELECT 1 FROM tag_ocr_evidence oe WHERE oe.asset_id=a.asset_id AND oe.batch_id=b.batch_id
                AND oe.tag_id=t.tag_id AND oe.state='READY'))))
          FROM assets a LEFT JOIN index_entries e ON e.asset_id=a.asset_id AND e.generation_id=?
            AND e.space_id=? AND e.state='CONFIRMED'
          LEFT JOIN artifacts ar ON ar.artifact_id=e.artifact_id AND ar.processor_id=? AND ar.dimension=?
            AND ar.input_revision=a.sha256 AND ar.lifecycle_state='PUBLISHED' AND ar.space_id=e.space_id
            AND ar.artifact_type='embedding' AND ar.artifact_revision='embedding.v1'
            AND EXISTS (SELECT 1 FROM jobs j WHERE j.job_id=ar.job_id AND j.subject_type='asset'
                        AND j.subject_id=CAST(a.asset_id AS TEXT))
          WHERE a.state='ACTIVE' AND NOT EXISTS (SELECT 1 FROM asset_retention_barriers z WHERE z.asset_id=a.asset_id)
            AND EXISTS (SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id
                       AND l.availability='PRESENT' AND {image_location_sql("l")})""",
            (generation, space, processor, dimension),
        ).fetchone()
    return info


def directory(
    catalog: Any,
    *,
    search: str = "",
    cursor: str | None = None,
    limit: int = 50,
    manual_only: bool = False,
    tag_id: int | None = None,
    progress_only: bool = False,
    tag_cache: SummaryCache | None = None,
) -> dict[str, Any]:
    if len(search) > 100 or not 1 <= limit <= 100 or (cursor and (tag_id or progress_only)):
        raise _error("无效的主题目录查询", 422)
    query = _normalize(search)
    before = tag_cache.before_snapshot() if tag_cache and not progress_only else None
    with catalog.read_snapshot() as db:
        identity = library_identity(db)
        progress = _progress(db, identity, progress_only)
        if progress_only:
            return {"library_id": identity, "progress": progress}
        after = 0
        if cursor is not None:
            state = _decode(cursor)
            if (
                len(state) != 5
                or state[:4] != ["d1", identity, query, manual_only]
                or type(state[-1]) is not int
                or not 1 <= state[-1] <= _MAX_ID
            ):
                raise _error("无效的主题目录游标", 422)
            after = state[-1]
        next_cursor = None
        if tag_id is not None:
            rows = db.execute(
                "SELECT * FROM tags WHERE active=1 AND tag_id=?", (tag_id,)
            ).fetchall()
            if not rows:
                raise _error("主题已停用或不可用")
        else:
            system = (
                []
                if cursor
                else db.execute(
                    "SELECT * FROM tags WHERE active=1 AND kind='SYSTEM' ORDER BY sort_order,tag_id"
                ).fetchall()
            )
            personal = db.execute(
                "SELECT * FROM tags WHERE active=1 AND kind='PERSONAL' AND tag_id>? "
                "AND instr(normalized_name,?)>0 ORDER BY tag_id LIMIT ?",
                (after, query, limit + 1),
            ).fetchall()
            if len(personal) > limit:
                next_cursor = _encode(
                    ["d1", identity, query, manual_only, personal[limit - 1]["tag_id"]]
                )
            rows = [
                r
                for r in system
                if not query
                or query in _normalize(r["name"])
                or any(query in _normalize(a) for a in _ALIASES.get(r["system_key"], ()))
            ] + personal[:limit]
        pinned = pins(db)
        pinned_rows = []
        if tag_id is None and cursor is None and not query and pinned:
            marks = ",".join("?" for _ in pinned)
            by_id = {
                r["tag_id"]: r
                for r in db.execute(
                    f"SELECT * FROM tags WHERE active=1 AND tag_id IN ({marks})", pinned
                )
            }
            pinned_rows = [by_id[x] for x in pinned if x in by_id]
        all_rows = list({r["tag_id"]: r for r in rows + pinned_rows}.values())
        summaries = (
            tag_cache.read(db, all_rows, manual_only, before)
            if tag_cache
            else _summaries(db, all_rows, manual_only)
        )
        published, incompatible = publication_state(db)
        items_by_id = {}
        for row in all_rows:
            count, cover, digest = summaries[row["tag_id"]]
            items_by_id[row["tag_id"]] = {
                "tag_id": row["tag_id"],
                "name": row["name"],
                "kind": row["kind"],
                "active": bool(row["active"]),
                "member_version": row["member_version"],
                "pinned": row["tag_id"] in pinned,
                "automatic_unavailable": row["tag_id"] in incompatible,
                "searchable": not manual_only
                and (row["kind"] == "PERSONAL" or row["tag_id"] in published),
                "category": row["category"],
                "count": count,
                "cover_asset_id": None if row["category"] == "截图与资料" else cover,
                "tag_key": _key(identity, row, manual_only, digest),
                "manual_only": manual_only,
            }
        return {
            "library_id": identity,
            "items": [items_by_id[r["tag_id"]] for r in rows],
            **(
                {"pinned_items": [items_by_id[r["tag_id"]] for r in pinned_rows]}
                if tag_id is None and cursor is None and not query
                else {}
            ),
            "next_cursor": next_cursor,
            "progress": progress,
        }
