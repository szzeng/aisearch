"""Live, bounded place labels for event previews; called in the caller's snapshot."""

from typing import Any

from photo_search.places import albums, cn_facets


def summaries(catalog: Any, data_root: Any, events: list[dict[str, Any]]) -> None:
    samples = []
    for event in events:
        preview = event["preview"]
        samples.append(event["location_preview"] if "location_preview" in event else
                       list(dict.fromkeys((preview[-1], preview[len(preview) // 2], preview[0]))))
    ids = sorted({asset_id for group in samples for asset_id in group})
    if not ids:
        for event in events:
            event['location_summary'] = None
        return
    # Reuse the album eligibility rules including package verification and exclusions.
    rows, _ = albums._album_rows(catalog, data_root, suppress_cn=False, asset_ids=ids)
    labels: dict[int, dict[str, str]] = {}
    for row in rows:
        if row["origin"] == "MANUAL" and row["place_lifecycle"] == "ACTIVE" and row["name"]:
            labels[row["asset_id"]] = {"label": row["name"], "source": "MANUAL"}

    parts: dict[int, dict[str, str]] = {}
    for kind in ("province", "city", "district"):
        sql, params = cn_facets.members_sql(kind, asset_ids=ids)
        for row in catalog.read_all(
            f"SELECT m.asset_id, m.origin, r.name FROM ({sql}) m "
            "JOIN active_geo_dataset active ON active.singleton=1 "
            "JOIN cn_dataset_regions r ON r.dataset_id=active.dataset_id AND r.admin_id=m.admin_id",
            params,
        ):
            if row["origin"] == "GPS_ADMIN":
                parts.setdefault(int(row["asset_id"]), {})[kind] = str(row["name"])
    for asset_id, names in parts.items():
        if asset_id not in labels:
            label = " · ".join(dict.fromkeys(names[k] for k in ("province", "city", "district") if k in names))
            if label:
                labels[asset_id] = {"label": label, "source": "GPS_ADMIN"}
    for row in rows:
        if (row["asset_id"] not in labels and row["origin"] == "GPS_NEARBY_CITY"
                and row["kind"] == "city" and not row["cn_suppressed"] and row["name"]):
            labels[row["asset_id"]] = {"label": row["name"], "source": "GPS_NEARBY_CITY"}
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
