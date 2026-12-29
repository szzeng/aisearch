"""Live, bounded place labels for cards and previews in the caller's snapshot."""

from typing import Any

from photo_search.places import albums, cn_facets


def nearby_cards(catalog: Any, ids: list[int],
                 cold_indexes: list[dict[str, Any]] | None = None) -> dict[int, dict[str, str]]:
    """Map hints are separate from exact administrative facets and hover data."""
    if not ids:
        return {}
    facts = albums._index_facts(catalog)
    if not facts:
        return {}
    index = albums._index_from_facts(facts, catalog.data_root, cached_only=True)
    if not index[3]:
        # Return the precise cold identity with this page. Concurrent warming
        # must not leave us with a missing caption and no reason to re-read.
        marks = ",".join("?" for _ in ids)
        if cold_indexes is not None and catalog.read_one(
            "SELECT 1 FROM place_resolutions INDEXED BY idx_place_resolutions_asset "
            f"WHERE asset_id IN ({marks}) AND dataset_id=? AND status='CANDIDATES' LIMIT 1",
            (*ids, facts["dataset_id"]),
        ):
            cold_indexes.append(facts)
        return {}
    rows, _ = albums._album_rows(catalog, catalog.data_root, suppress_cn=False,
                                 asset_ids=ids, index_snapshot=index)
    return {row["asset_id"]: {"label": row["name"], "source": "GPS_NEARBY_CITY"}
            for row in rows if _nearby(row)}


def _nearby(row: dict[str, Any]) -> bool:
    return (row["origin"] == "GPS_NEARBY_CITY" and row["kind"] == "city"
            and not row["cn_suppressed"] and bool(row["name"]))


def card_labels(catalog: Any, data_root: Any, ids: list[int], *,
                event_preview: bool = False) -> dict[int, dict[str, str]]:
    """Project only the supplied assets, never an event's representative place."""
    if not ids:
        return {}
    # Reuse the album eligibility rules including package verification and exclusions.
    index = albums._index_from_facts(albums._index_facts(catalog), data_root, cached_only=not event_preview)
    rows, _ = albums._album_rows(catalog, data_root, suppress_cn=False, asset_ids=ids,
                                 index_snapshot=index)
    labels: dict[int, dict[str, str]] = {}
    for row in rows:
        if row["origin"] == "MANUAL" and row["place_lifecycle"] == "ACTIVE" and row["name"]:
            labels[row["asset_id"]] = {"label": row["name"], "source": "MANUAL"}

    parts: dict[int, dict[str, str]] = {}
    manual = set()
    for kind in ("province", "city", "district"):
        sql, params = cn_facets.members_sql(kind, asset_ids=ids)
        for row in catalog.read_all(
            f"SELECT m.asset_id, m.origin, r.name FROM ({sql}) m "
            "JOIN active_geo_dataset active ON active.singleton=1 "
            "JOIN cn_dataset_regions r ON r.dataset_id=active.dataset_id AND r.admin_id=m.admin_id",
            params,
        ):
            if not event_preview and row["origin"] == "MANUAL":
                manual.add(int(row["asset_id"]))
            if row["origin"] == "GPS_ADMIN" or not event_preview:
                parts.setdefault(int(row["asset_id"]), {})[kind] = str(row["name"])
    for asset_id, names in parts.items():
        if asset_id not in labels or asset_id in manual:
            label = " · ".join(dict.fromkeys(names[k] for k in ("province", "city", "district") if k in names))
            if label:
                labels[asset_id] = {"label": label, "source": "MANUAL" if asset_id in manual else "GPS_ADMIN"}
    for row in rows:
        if row["asset_id"] not in labels and _nearby(row):
            labels[row["asset_id"]] = {"label": row["name"], "source": "GPS_NEARBY_CITY"}
    return labels


def summaries(catalog: Any, data_root: Any, events: list[dict[str, Any]]) -> None:
    samples = []
    for event in events:
        preview = event["preview"]
        samples.append(event["location_preview"] if "location_preview" in event else
                       list(dict.fromkeys((preview[-1], preview[len(preview) // 2], preview[0]))))
    ids = sorted({asset_id for group in samples for asset_id in group})
    labels = card_labels(catalog, data_root, ids, event_preview=True)
    for event, group in zip(events, samples, strict=True):
        locations = []
        seen: dict[str, int] = {}
        priority = {"GPS_NEARBY_CITY": 0, "GPS_ADMIN": 1, "MANUAL": 2}
        for asset_id in group:
            item = labels.get(asset_id)
            if not item:
                continue
            index = seen.get(item["label"])
            if index is None:
                seen[item["label"]] = len(locations)
                locations.append(item)
            elif priority[item["source"]] > priority[locations[index]["source"]]:
                locations[index] = item
        event["location_summary"] = {"locations": locations} if locations else None
