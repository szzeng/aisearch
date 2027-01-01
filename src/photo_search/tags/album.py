"""On-demand tag summaries inside an authoritative person or place album."""

from __future__ import annotations

import hashlib
import heapq
import json

from photo_search.tags import _PUBLISHED_RULE, library_identity, preview_enabled
from photo_search.tags.browse import _COMPATIBLE_BATCH, _decode, _encode, _error, _membership_rows


def _digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _check(binding):
    if not preview_enabled():
        raise _error("标签功能已关闭，请重新启用")
    if binding.get("kind") not in ("person", "place") or binding.get("media_type") != "all":
        raise _error("无效的相册范围", 422)


def _summaries(db, where, params):
    # Drive both branches from the album rather than every tagged photo in the library.
    members = _membership_rows(
        "album CROSS JOIN asset_tags candidate INDEXED BY idx_asset_tags_asset "
        "ON candidate.asset_id=album.asset_id CROSS JOIN assets a ON a.asset_id=album.asset_id",
        "t.kind='PERSONAL' OR t.tag_id IN (SELECT tag_id FROM compatible)",
        asset_first=True,
    )
    sql = f"""WITH album AS MATERIALIZED (SELECT a.asset_id FROM assets a WHERE {where}),
    compatible AS MATERIALIZED (
      SELECT r.tag_id FROM (SELECT 1) {_PUBLISHED_RULE} WHERE {_COMPATIBLE_BATCH}
    ), members AS ({members})
    SELECT DISTINCT tag_id,asset_id FROM members ORDER BY tag_id,asset_id"""
    top = []
    current, count, digest = None, 0, None

    def finish():
        if current is not None:
            item = (count, -current, digest.hexdigest())
            if len(top) < 12:
                heapq.heappush(top, item)
            elif item > top[0]:
                heapq.heapreplace(top, item)

    for tag, asset in db.execute(sql, params):
        if tag != current:
            finish()
            current, count, digest = tag, 0, hashlib.blake2b(digest_size=16)
        count += 1
        digest.update(asset.to_bytes(8, "big"))
    finish()
    return [(-neg_tag, count, digest) for count, neg_tag, digest in sorted(top, reverse=True)]


def _items(db, where, params, binding, cache, before):
    identity = library_identity(db)
    cache_key = _digest([identity, where, list(params), binding])

    def calculate():
        return _summaries(db, where, params)

    summaries = cache.read_album(cache_key, before, calculate) if cache else calculate()
    if not summaries:
        return identity, []
    ids = [entry[0] for entry in summaries]
    marks = ",".join("?" for _ in ids)
    rows = {
        row["tag_id"]: row
        for row in db.execute(f"SELECT * FROM tags WHERE tag_id IN ({marks}) AND active=1", ids)
    }
    items = []
    for tag, count, digest in summaries:
        row = rows[tag]
        token = _encode(
            [
                "a1",
                identity,
                _digest(binding),
                tag,
                row["definition_version"],
                row["member_version"],
                digest,
            ]
        )
        items.append(
            {
                "tag_id": tag,
                "name": row["name"],
                "kind": row["kind"],
                "count": count,
                "album_tag_key": token,
            }
        )
    return identity, items


def options(db, where, params, binding, *, cache=None, before=None):
    _check(binding)
    identity, items = _items(db, where, params, binding, cache, before)
    return {"library_id": identity, "items": items}


def scope(db, token, where, params, binding, *, cache=None, before=None):
    _check(binding)
    value = _decode(token)
    if len(value) != 7 or value[0] != "a1" or type(value[3]) is not int or value[3] < 1:
        raise _error("无效的相册主题参数", 422)
    if value[1] != library_identity(db) or value[2] != _digest(binding):
        raise _error("相册已变化，请重新选择主题")
    _, items = _items(db, where, params, binding, cache, before)
    if not any(item["album_tag_key"] == token for item in items):
        raise _error("主题或相册成员已变化，请重新选择主题")
    # The outer timeline supplies a. Probe just this asset and tag, including
    # the machine receipt and manual override, without a library-wide IN list.
    sql = _membership_rows(
        "asset_tags candidate INDEXED BY idx_asset_tags_asset",
        "candidate.asset_id=a.asset_id AND candidate.tag_id=?",
        asset_first=True,
    )
    return f"EXISTS ({sql})", [value[3], value[3]], {"album_tag_key": token}
