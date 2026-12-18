"""Bounded, read-only name lookup for structured search place identities."""

from __future__ import annotations

from typing import Any

from photo_search.api.errors import ApiError
from photo_search.catalog.errors import CATALOG_FILTER_REVISION_STALE
from photo_search.places import albums, cn_facets
from photo_search.places.contracts import normalize_name


def identity_revision(catalog: Any) -> str | None:
    """Bind picker identity to the active package, not photo/member updates."""
    row = catalog.read_one(
        "SELECT a.dataset_id,a.revision,g.content_sha256 FROM active_geo_dataset a "
        "LEFT JOIN geo_datasets g ON g.dataset_id=a.dataset_id WHERE a.singleton=1"
    )
    if row["dataset_id"] is None:
        return None
    return f"{row['dataset_id']}:{row['content_sha256']}:{row['revision']}"


def search_page(catalog: Any, *, name: str, source: str, kind: str | None,
                limit: int, cursor: str | None) -> dict[str, Any]:
    name = name.strip()
    if not name or source not in {"cn", "geo"} or kind not in {None, "country", "province", "city", "district"}:
        raise ApiError("VALIDATION_ERROR", "请选择地点来源并输入名称", status=422)
    limit = max(1, min(int(limit), 30))
    before = cn_facets.revisions(catalog)
    selection_revision = identity_revision(catalog)
    revision = ("search-picker-v1", source, name, kind, *before)
    after = albums._decode(cursor, revision)
    escaped = name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    needle = f"%{escaped}%"
    if source == "cn":
        rows = catalog.read_all(
            """SELECT r.admin_id AS id,r.kind,r.name,p.name AS province,c.name AS city
                 FROM cn_dataset_regions r
                 JOIN active_geo_dataset a ON a.singleton=1 AND a.dataset_id=r.dataset_id
                 LEFT JOIN cn_dataset_regions p ON p.dataset_id=r.dataset_id AND p.admin_id=r.province_id
                 LEFT JOIN cn_dataset_regions c ON c.dataset_id=r.dataset_id AND c.admin_id=r.city_id
                WHERE r.admin_id>? AND (? IS NULL OR r.kind=?)
                  AND (r.name LIKE ? ESCAPE '\\' OR r.aliases_json LIKE ? ESCAPE '\\')
                ORDER BY r.admin_id LIMIT ?""",
            (after, kind, kind, needle, needle, limit + 1),
        )
        items = [{"kind": str(row["kind"]), "key": f"cn:{row['id']}", "name": str(row["name"]),
                  "parent": " · ".join(str(row[k]) for k in ("province", "city") if row[k]), "source": "OSM"}
                 for row in rows[:limit]]
    else:
        normalized = normalize_name(name, field="name")
        escaped_normalized = normalized.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped_normalized}%"
        rows = catalog.read_all(
            """SELECT p.place_id AS id,p.kind,p.canonical_name AS name,parent.canonical_name AS parent
                 FROM geo_dataset_place_refs x
                 JOIN active_geo_dataset a ON a.singleton=1 AND a.dataset_id=x.dataset_id
                 JOIN geo_datasets d ON d.dataset_id=a.dataset_id AND d.provider=x.provider
                 JOIN places p ON p.place_id=x.place_id AND p.lifecycle='ACTIVE'
                 LEFT JOIN places parent ON parent.place_id=p.parent_place_id
                WHERE p.place_id>? AND p.kind IN ('city','country') AND (? IS NULL OR p.kind=?)
                  AND NOT EXISTS (SELECT 1 FROM cn_legacy_links l WHERE l.dataset_id=x.dataset_id AND l.place_id=p.place_id)
                  AND (p.normalized_name LIKE ? ESCAPE '\\' OR EXISTS
                      (SELECT 1 FROM place_aliases pa WHERE pa.place_id=p.place_id AND pa.lifecycle='ACTIVE'
                         AND pa.normalized LIKE ? ESCAPE '\\'))
                ORDER BY p.place_id LIMIT ?""",
            (after, kind, kind, pattern, pattern, limit + 1),
        )
        items = [{"kind": str(row["kind"]), "key": str(row["id"]), "name": str(row["name"]),
                  "parent": str(row["parent"] or ""), "source": "GeoNames"}
                 for row in rows[:limit]]
    if cn_facets.revisions(catalog) != before:
        raise ApiError(CATALOG_FILTER_REVISION_STALE, "地点目录已变化，请重新查询", status=409)
    return {"places": items, "selection_revision": selection_revision, "next_cursor": albums._token(int(rows[limit - 1]["id"]), revision)
            if len(rows) > limit else None, "has_more": len(rows) > limit}
