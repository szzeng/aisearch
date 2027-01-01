"""On-demand, bounded theme suggestions for event and annual memory samples."""

from __future__ import annotations

import sqlite3
import time
from collections import defaultdict

from photo_search.api import memories
from photo_search.api.errors import ApiError
from photo_search.api.photo_events_cache import EventTimeNotReady
from photo_search.api.photo_events_enrichment import manual_covers
from photo_search.api.photo_events_rules import BUCKET_MS, MAX_MULTIDAY_DAYS, MAX_PREVIEW
from photo_search.catalog.image_policy import image_location_sql
from photo_search.catalog.video import photo_asset_sql
from photo_search.tags import _PUBLISHED_RULE, library_identity, preview_enabled
from photo_search.tags.browse import _COMPATIBLE_BATCH, _membership_rows
from photo_search.taken_time import contract, effective_catalog
from photo_search.taken_time.read import asset_views


def _check():
    if not preview_enabled():
        raise ApiError("TAG_SCOPE_STALE", "标签功能已关闭，请重新启用", status=409)


def _members(db, ids, cancelled):
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    members = _membership_rows(
        "sample CROSS JOIN asset_tags candidate INDEXED BY idx_asset_tags_asset "
        "ON candidate.asset_id=sample.asset_id CROSS JOIN assets a ON a.asset_id=sample.asset_id",
        "t.kind='PERSONAL' OR t.tag_id IN (SELECT tag_id FROM compatible)",
        asset_first=True,
    )
    sql = f"""WITH sample AS MATERIALIZED (SELECT asset_id FROM assets WHERE asset_id IN ({marks})),
        compatible AS MATERIALIZED (SELECT r.tag_id FROM (SELECT 1) {_PUBLISHED_RULE}
                                      WHERE {_COMPATIBLE_BATCH}),
        members AS ({members})
        SELECT DISTINCT m.tag_id,m.asset_id,t.name FROM members m JOIN tags t ON t.tag_id=m.tag_id"""
    deadline = time.monotonic() + 1.0
    timed_out = False

    def stop():
        nonlocal timed_out
        timed_out = time.monotonic() >= deadline
        return int(timed_out or (cancelled is not None and cancelled.is_set()))

    db.set_progress_handler(stop, 1000)
    try:
        result = defaultdict(lambda: {"name": "", "ids": set()})
        for tag, asset, name in db.execute(sql, ids):
            result[int(tag)]["name"] = name
            result[int(tag)]["ids"].add(int(asset))
        return result
    except sqlite3.OperationalError as exc:
        if timed_out:
            raise ApiError("MEMORIES_BUSY", "主题统计繁忙，请稍后重试", status=503) from exc
        raise
    finally:
        if cancelled is None:
            db.set_progress_handler(None, 0)
        else:
            db.set_progress_handler(lambda: int(cancelled.is_set()), 10000)


def _assets(db, rows):
    ids = list(rows)
    times = asset_views(db, ids)
    derived = effective_catalog.published_views_batched(db, ids)
    result = {}
    for asset, stamp in rows.items():
        view = times.get(asset) or {}
        capture = view.get("taken_at") if view.get("label") == "capture" else None
        display = {"source": "capture" if capture else "unknown", "value": capture}
        if asset in derived:
            value = derived[asset]
            source = {
                "CAPTURE": "capture",
                "FILE_CREATION": "creation",
                "FILE_MTIME": "mtime",
                "UNKNOWN": "pending" if value["state"] == "PENDING" else "unknown",
            }[value["source"]]
            display = {"source": source, "value": value["value"]}
        result[asset] = {
            "asset_id": asset,
            "year": int(contract.normalize_bound(stamp)[:4]),
            "thumbnail_url": f"/api/v1/storage/library-retention/assets/{asset}/cached-thumbnail",
            "display_time": display,
        }
    return result


def _event_rows(db, event):
    ids = list(dict.fromkeys(x for x in event["preview"][:MAX_PREVIEW] if type(x) is int and x > 0))
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    photo, params = photo_asset_sql(asset_alias="a")
    if effective_catalog.is_ready(db):
        table, column = "asset_effective_times", "effective_time_sort"
        source, source_params = " AND m.effective_time_source='CAPTURE'", ()
    else:
        table, column = "asset_metadata", "taken_at_sort"
        source = " AND m.time_source IN (?,?)"
        source_params = contract.CAPTURE_SOURCES
    sql = (
        f"SELECT a.asset_id,m.{column} FROM assets a JOIN {table} m ON m.asset_id=a.asset_id "
        f"WHERE a.asset_id IN ({marks}) AND a.state='ACTIVE' AND m.{column}>=? AND m.{column}<?"
        f"{source} AND {photo} AND EXISTS (SELECT 1 FROM file_locations p "
        "INDEXED BY idx_file_locations_present_asset WHERE p.asset_id=a.asset_id "
        "AND p.availability='PRESENT' AND " + image_location_sql("p") + ")"
    )
    return {
        int(row[0]): int(row[1])
        for row in db.execute(sql, (*ids, event["start"], event["end"], *source_params, *params))
    }


def event_themes(catalog, *, discovery, event_id):
    _check()
    listing = discovery.run(
        catalog,
        action="read",
        target_event_id=event_id,
        include_covers=False,
        include_locations=False,
    )
    if listing.get("updating") or not listing["events"]:
        raise ApiError("PHOTO_EVENTS_STALE", "事件已变化，请重新整理", status=409)
    event = dict(listing["events"][0])
    cancelled = getattr(catalog, "_catalog_cancel_event", None)
    with catalog.read_snapshot() as db:
        memories._check_trusted(db)
        try:
            discovery._assert_event_current(db, event_id, event, None)
        except EventTimeNotReady as exc:
            raise ApiError("PHOTO_EVENTS_TIME_PENDING", "拍摄时间尚未整理完成", status=409) from exc
        rows = _event_rows(db, event)
        members = _members(db, list(rows), cancelled)
        # Count separated observations, so a long burst cannot outrank a
        # theme seen throughout the event or straddle an arbitrary clock edge.
        selected = []
        for tag, value in members.items():
            separated = []
            for asset in sorted(value["ids"], key=lambda a: (rows[a], a)):
                if not separated or rows[asset] - rows[separated[-1]] >= BUCKET_MS:
                    separated.append(asset)
            if len(separated) >= 2:
                selected.append((tag, separated))
        selected.sort(key=lambda item: (-len(item[1]), item[0]))
        selected = selected[:3]
        manual_covers(db, [event])
        suggestion = None
        if selected and not event.get("manual_cover"):
            representatives = selected[0][1]
            asset = representatives[len(representatives) // 2]
            suggestion = _assets(db, {asset: rows[asset]})[asset]
        return {
            "event_id": event_id,
            "library_id": library_identity(db),
            "items": [{"tag_id": tag, "name": members[tag]["name"]} for tag, _ in selected],
            "suggested_cover": suggestion,
        }


def memory_themes(catalog):
    _check()
    today = memories._service_day()
    cancelled = getattr(catalog, "_catalog_cancel_event", None)
    with catalog.read_snapshot() as db:
        memories._check_trusted(db)
        rows = {}
        for year in range(today.year, max(0, today.year - 12), -1):
            ranges = []
            for month in range(1, 13):
                low, high = memories._month_range(year, month)
                high = min(
                    high, contract.civil_key(today.year, today.month, today.day) + memories.DAY_MS
                )
                if high <= low:
                    continue
                # Four calendar segments spread dense bursts without scanning the month.
                for i in range(4):
                    start = low + (high - low) * i // 4
                    end = low + (high - low) * (i + 1) // 4
                    if start < end:
                        ranges.append((start, end))
            try:
                batches = memories._range_batches(db, ranges, 1, cancelled=cancelled)
            except memories.MemoriesBudgetExceeded as exc:
                raise ApiError("MEMORIES_BUSY", "主题抽样繁忙，请稍后重试", status=503) from exc
            for batch in batches:
                for row in batch:
                    rows[int(row["asset_id"])] = int(row["taken_at_sort"])
        members = _members(db, list(rows), cancelled)
        sample_year = {a: int(contract.normalize_bound(stamp)[:4]) for a, stamp in rows.items()}
        ranked = sorted(
            members.items(),
            key=lambda x: (
                -len({sample_year[a] for a in x[1]["ids"]}),
                -len(x[1]["ids"]),
                x[0],
            ),
        )
        used, items = set(), []
        for tag, value in ranked:
            picked = []
            years = set()
            for asset in sorted(value["ids"], key=lambda a: (-rows[a], a)):
                year = sample_year[asset]
                if asset in used or year in years:
                    continue
                # A continuous New Year trip is one occurrence, not two independent years.
                if any(
                    abs(rows[asset] - rows[other]) < MAX_MULTIDAY_DAYS * memories.DAY_MS
                    for other in picked
                ):
                    continue
                picked.append(asset)
                years.add(year)
            if len(years) < 2:
                continue
            used.update(picked)
            items.append({"tag_id": tag, "name": value["name"], "assets": picked})
            if len(items) == 3:
                break
        projected = _assets(db, {asset: rows[asset] for asset in used})
        for item in items:
            item["assets"] = [projected[asset] for asset in item["assets"]]
        return {"library_id": library_identity(db), "items": items}
