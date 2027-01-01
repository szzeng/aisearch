"""Bounded tag editor reads and manual writes on the shared catalog lane."""

from __future__ import annotations

from photo_search.tags import (
    _MACHINE_MATCH,
    _PUBLISHED_RULE,
    _VISIBLE,
    TagConflict,
    _check_library,
    _replay,
    _request_payload,
    _save_pins,
    create_personal,
    decide,
    library_identity,
    pins,
    rule_references,
    update_personal,
)


def create(catalog, *, library_id, request_id, name):
    return {
        "tag_id": create_personal(catalog, library_id, name, request_id=request_id),
        "member_version": 0,
    }


def decision(catalog, *, library_id, request_id, tag_id, expected_version, asset_ids, action):
    if len(asset_ids) > 100 or any(type(x) is not int or not 1 <= x < 2**63 for x in asset_ids):
        raise ValueError("照片编号无效")
    version = decide(
        catalog,
        library_id,
        request_id=request_id,
        tag_id=tag_id,
        expected_version=expected_version,
        asset_ids=asset_ids,
        action=action,
    )
    return {"tag_id": tag_id, "member_version": version}


def references(catalog, *, library_id, tag_id):
    with catalog.read_snapshot() as db:
        return rule_references(db, library_id, tag_id)


def update(
    catalog,
    *,
    library_id,
    request_id,
    tag_id,
    expected_version,
    name=None,
    active=None,
    pinned=None,
    reference_version=None,
):
    if reference_version is not None and active is not False:
        raise ValueError("仅停用标签时需要确认引用")
    if sum(x is not None for x in (name, active, pinned)) != 1:
        raise ValueError("请选择一项修改")
    if pinned is None:
        version = update_personal(
            catalog,
            library_id,
            tag_id,
            expected_version=expected_version,
            request_id=request_id,
            name=name,
            active=active,
            reference_version=reference_version,
        )
        return {"tag_id": tag_id, "member_version": version}
    payload = _request_payload(request_id, ["pin", library_id, tag_id, expected_version, pinned])
    with catalog.write() as db:
        _check_library(db, library_id)
        replay = _replay(db, request_id, payload)
        if replay is not None:
            return {"tag_id": tag_id, "member_version": replay}
        row = db.execute(
            "SELECT kind,active,member_version FROM tags WHERE tag_id=?", (tag_id,)
        ).fetchone()
        if row is None or row[2] != expected_version:
            raise TagConflict("主题不存在或已发生变化，请刷新重试")
        if not row[1]:
            raise TagConflict("tag unavailable or version changed")
        values = pins(db)
        if pinned and tag_id not in values:
            if len(values) >= 6:
                raise TagConflict("pin limit")
            values.append(tag_id)
        elif not pinned:
            values = [x for x in values if x != tag_id]
        _save_pins(db, values)
        version = expected_version + 1
        db.execute("UPDATE tags SET member_version=? WHERE tag_id=?", (version, tag_id))
        db.execute("INSERT INTO tag_requests VALUES (?,?,?)", (request_id, payload, version))
        return {"tag_id": tag_id, "member_version": version}


def _item(row, pinned):
    return {
        "tag_id": row["tag_id"],
        "kind": row["kind"],
        "name": row["name"],
        "active": bool(row["active"]),
        "member_version": row["member_version"],
        "pinned": row["tag_id"] in pinned,
    }


def options(catalog, *, search="", after=0, limit=50, inactive=False, for_search=False):
    from photo_search.tags.browse import _ALIASES, _normalize, publication_state

    query = _normalize(search)
    aliases = [
        key
        for key, names in _ALIASES.items()
        if query and not inactive and any(query in _normalize(name) for name in names)
    ]
    state = "kind='PERSONAL' AND active=0" if inactive else "active=1"
    alias_sql = " OR system_key IN (" + ",".join("?" for _ in aliases) + ")" if aliases else ""
    with catalog.read_snapshot() as db:
        identity = library_identity(db)
        pinned = pins(db)
        published = ()
        if for_search:
            published = tuple(publication_state(db)[0])
            marks = ",".join("?" for _ in published)
            allowed = f" OR tag_id IN ({marks})" if published else ""
            state += f" AND (kind='PERSONAL'{allowed})"
        rows = db.execute(
            f"SELECT * FROM tags WHERE tag_id>? AND {state} "
            f"AND (instr(normalized_name,?)>0{alias_sql}) ORDER BY tag_id LIMIT ?",
            (after, *published, query, *aliases, limit + 1),
        ).fetchall()
        return {
            "library_id": identity,
            "items": [_item(r, pinned) for r in rows[:limit]],
            "next_after": rows[limit - 1]["tag_id"] if len(rows) > limit else None,
        }


def asset_tags(catalog, *, asset_id, after=0, limit=50):
    with catalog.read_snapshot() as db:
        identity = library_identity(db)
        if not db.execute(
            f"SELECT 1 FROM assets a WHERE a.asset_id=? AND {_VISIBLE}", (asset_id,)
        ).fetchone():
            raise TagConflict("照片不可用或正在清理")
        pinned = pins(db)
        rows = db.execute(
            f"""SELECT t.*, 'USER' AS source, u.decision AS decision FROM assets a
            JOIN asset_tags u ON u.asset_id=a.asset_id AND u.source='USER' AND u.batch_id IS NULL
            JOIN tags t ON t.tag_id=u.tag_id AND t.active=1
            WHERE a.asset_id=? AND t.tag_id>? AND {_VISIBLE}
            UNION ALL
            SELECT t.*, 'MACHINE' AS source, NULL AS decision FROM assets a
            {_PUBLISHED_RULE}
            CROSS JOIN asset_tags m ON m.asset_id=a.asset_id AND m.tag_id=t.tag_id AND m.source='MACHINE' AND m.batch_id=b.batch_id
            JOIN tag_coverage c ON c.asset_id=a.asset_id AND c.package_id=p.package_id AND c.batch_id=b.batch_id AND c.status='COMPLETE'
            WHERE a.asset_id=? AND t.tag_id>? AND {_VISIBLE} AND {_MACHINE_MATCH}
            ORDER BY tag_id LIMIT ?""",
            (asset_id, after, asset_id, after, limit + 1),
        ).fetchall()
        return {
            "library_id": identity,
            "items": [
                {**_item(r, pinned), "source": r["source"], "decision": r["decision"]}
                for r in rows[:limit]
            ],
            "next_after": rows[limit - 1]["tag_id"] if len(rows) > limit else None,
        }
