"""Resolve explicit tag filters against a pinned catalog snapshot."""

from __future__ import annotations

import hashlib
import json
import re

from photo_search.api.errors import ApiError
from photo_search.tags import library_identity, preview_enabled
from photo_search.tags.browse import _members, _summaries, publication_state

_MAX_ID = 2**63 - 1
_FIELDS = {"library_id", "include_ids", "exclude_ids", "match", "fixed_id", "fingerprint"}


def _invalid(message):
    return ApiError("TAG_FILTER_INVALID", message, status=422)


def _stale(message):
    return ApiError("TAG_FILTER_STALE", message, status=409)


def _describe(ids, rows):
    names = {r["tag_id"]: r["name"] for r in rows}
    return "、".join(
        f"{names[tag][:40]!r}（编号 {tag}）" if tag in names else f"编号 {tag}"
        for tag in sorted(ids)
    )


def verify_source(db, value):
    """Recheck the exact search snapshot inside the collection write transaction."""
    if value is None:
        return
    if not isinstance(value, dict) or not value.get("fingerprint"):
        raise _stale("标签筛选缺少确认版本，请重新搜索")
    resolve(db, value)


def resolve(db, value, *, cache=None, before=None, dependency=False):
    """Return an asset-alias predicate, its parameters, and normalized filter echo.

    The caller owns the snapshot and brackets it with cache.before_snapshot().
    """
    if not isinstance(value, dict) or set(value) - _FIELDS:
        raise _invalid("标签筛选参数无效，请重新选择")
    identity = value.get("library_id")
    if not isinstance(identity, str) or not identity or len(identity) > 256:
        raise _invalid("图库标识无效，请重新选择标签")
    if not preview_enabled():
        raise _stale("标签功能已关闭，请移除标签条件或重新启用")
    if library_identity(db) != identity:
        raise _stale("图库已切换，请重新选择标签")
    groups = []
    for field in ("include_ids", "exclude_ids"):
        group = value.get(field, [])
        if not isinstance(group, list) or any(
            type(x) is not int or not 1 <= x <= _MAX_ID for x in group
        ):
            raise _invalid("标签编号无效，请重新选择")
        groups.append(sorted(set(group)))
    include, exclude = groups
    fixed = value.get("fixed_id")
    if fixed is not None and (type(fixed) is not int or not 1 <= fixed <= _MAX_ID):
        raise _invalid("固定主题无效，请重新选择")
    match = value.get("match", "any")
    if match not in ("any", "all"):
        raise _invalid("标签匹配方式无效，请重新选择")
    if len(include) + len(exclude) > 20 or set(include) & set(exclude) or fixed in exclude:
        raise _invalid("标签条件过多或相互冲突，请调整选择")
    fingerprint = value.get("fingerprint")
    if fingerprint is not None and (
        not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", fingerprint)
    ):
        raise _invalid("标签条件版本无效，请重新选择")
    ids = sorted(set(include + exclude + ([] if fixed is None else [fixed])))
    if not ids:
        raise _invalid("请选择至少一个标签")
    marks = ",".join("?" for _ in ids)
    rows = db.execute(
        f"SELECT * FROM tags WHERE tag_id IN ({marks}) ORDER BY tag_id", ids
    ).fetchall()
    unavailable = set(ids) - {r["tag_id"] for r in rows if r["active"]}
    if unavailable:
        raise _stale(f"标签已停用或不存在：{_describe(unavailable, rows)}；请移除后重新选择")
    systems = {r["tag_id"] for r in rows if r["kind"] == "SYSTEM"}
    published = {}
    if systems:
        published, _ = publication_state(db, systems)
        unavailable = systems - published.keys()
        if unavailable:
            raise _stale(
                f"主题尚无兼容的已发布结果：{_describe(unavailable, rows)}；"
                "请移除该主题或完成识别后重试"
            )
    summaries = cache.read(db, rows, False, before) if cache else _summaries(db, rows, False)
    normalized = {
        "library_id": identity,
        "include_ids": include,
        "exclude_ids": exclude,
        "match": match,
        "fixed_id": fixed,
    }

    def digest(*, membership_only):
        versions = [
            [
                r["tag_id"],
                r["kind"],
                None if membership_only else r["name"],
                r["definition_version"],
                None if membership_only else r["member_version"],
                summaries[r["tag_id"]][2],
                published.get(r["tag_id"]),
            ]
            for r in rows
        ]
        raw = json.dumps([normalized, versions], ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    current = digest(membership_only=False)
    if fingerprint is not None and fingerprint != current:
        raise _stale("标签或成员已变化，请刷新后重试")
    clauses, params = [], []

    def add(group, negate=False):
        sql, args = _members(group, False)
        clauses.append(f"a.asset_id {'NOT IN' if negate else 'IN'} (SELECT asset_id FROM ({sql}))")
        params.extend(args)

    if fixed is not None:
        add([fixed])
    if include:
        if match == "all":
            for tag in include:
                add([tag])
        else:
            add(include)
    if exclude:
        add(exclude, True)
    echo = {
        **normalized,
        "fingerprint": current,
        "items": [{"tag_id": r["tag_id"], "name": r["name"], "kind": r["kind"]} for r in rows],
    }
    if dependency:
        # Reuse a published cache across renames, but bind in-flight publication
        # to the exact snapshot that produced the candidate IDs.
        echo["source_fingerprint"] = current
        echo["fingerprint"] = digest(membership_only=True)
    return " AND ".join(clauses), tuple(params), echo
