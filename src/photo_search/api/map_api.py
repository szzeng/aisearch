"""Bounded, read-only map membership and point queries (P4-PLACE-MAP-A)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import math
import time
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from photo_search.api.catalog_reads import map_count_cache, run_catalog_read
from photo_search.api.queries import location_summaries_by_asset
from photo_search.api.routes import (
    _read_bounded_body,
    context_of,
    read_place_index_files,
    service_of,
)
from photo_search.places import cn_facets
from photo_search.places.event_locations import nearby_cards
from photo_search.taken_time import contract as time_contract
from photo_search.taken_time import effective_catalog
from photo_search.taken_time import read as time_read

router = APIRouter(prefix="/api/v1/map", tags=["map"])
MAX_PHOTO_POINTS = 5000
MAX_GRID_CELLS = 1000
ASSET_PAGE_PROBE_SIZE = 4096
_LOG = logging.getLogger(__name__)
_MAP_SLOW_SECONDS = 1.0


def _admin_labels(conn: Any, asset_ids: list[int], *,
                  origins: dict[int, str] | None = None) -> dict[int, list[str]]:
    """Read current, authoritative administrative membership for one map page."""
    labels: dict[int, list[str]] = {asset_id: [] for asset_id in asset_ids}
    if not asset_ids:
        return labels
    marks = ",".join("?" for _ in asset_ids)
    for kind in cn_facets.COLS:
        membership, params = cn_facets.members_sql(kind, asset_ids=asset_ids)
        rows = conn.execute(
            f"SELECT m.asset_id,r.name,m.origin FROM ({membership}) m "
            "JOIN active_geo_dataset active ON active.singleton=1 "
            "JOIN cn_dataset_regions r ON r.dataset_id=active.dataset_id AND r.admin_id=m.admin_id "
            f"WHERE m.asset_id IN ({marks}) ORDER BY m.asset_id,r.name",
            (*params, *asset_ids),
        ).fetchall()
        for row in rows:
            names = labels[int(row[0])]
            if row[1] and row[1] not in names:
                names.append(str(row[1]))
                if origins is not None:
                    origins[int(row[0])] = str(row[2])
    # Only explicit manual city/country membership is authoritative here.
    # Nearby-city suggestions must never be presented as exact GPS facets.
    rows = conn.execute(
        "SELECT ap.asset_id,p.kind,p.canonical_name,parent.canonical_name "
        "FROM asset_place_assignments ap JOIN places p ON p.place_id=ap.place_id "
        "LEFT JOIN places parent ON parent.place_id=p.parent_place_id "
        "AND parent.kind='country' AND parent.lifecycle='ACTIVE' "
        "WHERE ap.record_state='ACTIVE' AND ap.mode='MANUAL_ASSIGNED' "
        "AND p.lifecycle='ACTIVE' AND p.kind IN ('country','city') "
        f"AND ap.asset_id IN ({marks})", asset_ids,
    ).fetchall()
    for row in rows:
        names = labels[int(row[0])]
        if names:
            continue
        for name in ((row[3], row[2]) if row[1] == "city" else (row[2],)):
            if name and name not in names:
                names.append(str(name))
                if origins is not None:
                    origins[int(row[0])] = "MANUAL"
    return labels


def _display_time_value(taken_at_sort: Any, time_source: Any, file_creation_time: str | None) -> str | None:
    """Prefer a trusted capture time, then the current filesystem creation time."""
    if taken_at_sort is not None and time_source in {"EXIF_ORIGINAL", "EXIF_DIGITIZED", "VIDEO_CONTAINER"}:
        return time_contract.normalize_bound(int(taken_at_sort))
    return file_creation_time


def _creation_times(conn: Any, asset_ids: list[int], *, video_assets: set[int] | None = None) -> dict[int, str]:
    if not asset_ids:
        return {}
    if video_assets is None:
        video_assets = set(effective_catalog.video_display_context(conn, asset_ids))
    asset_ids = [asset_id for asset_id in asset_ids if int(asset_id) not in video_assets]
    if not asset_ids:
        return {}
    rows = conn.execute(
        "SELECT l.asset_id,t.created_ns FROM file_locations l "
        "JOIN file_location_creation_times t ON t.location_id=l.location_id "
        "JOIN source_roots s ON s.source_id=l.source_id "
        "WHERE s.status='ONLINE' AND l.availability='PRESENT' AND l.asset_id IN (SELECT value FROM json_each(?)) "
        "ORDER BY l.asset_id,l.location_id", (json.dumps(asset_ids),),
    )
    result: dict[int, str] = {}
    for asset_id, created_ns in rows:
        if int(asset_id) not in result:
            try:
                result[int(asset_id)] = datetime.fromtimestamp(int(created_ns) / 1_000_000_000).isoformat(timespec="seconds")
            except (OSError, OverflowError, ValueError):
                pass
    return result


async def _disconnectable_read(request: Request, query: Any, **kwargs: Any) -> Any:
    async def wait_for_disconnect() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass

    submitted = time.perf_counter()
    started = False

    def measured(db: Any, **query_kwargs: Any) -> Any:
        nonlocal started
        started = True
        begin = time.perf_counter()
        outcome = "ok"
        try:
            return query(db, **query_kwargs)
        except Exception as exc:
            outcome = f"http_{exc.status_code}" if isinstance(exc, HTTPException) else type(exc).__name__
            raise
        finally:
            end = time.perf_counter()
            queue_ms = (begin - submitted) * 1000
            execute_ms = (end - begin) * 1000
            if queue_ms >= _MAP_SLOW_SECONDS * 1000 or execute_ms >= _MAP_SLOW_SECONDS * 1000 or outcome != "ok":
                _LOG.warning("map_read operation=%s queue_ms=%.1f execution_ms=%.1f outcome=%s",
                             query.__name__, queue_ms, execute_ms, outcome)

    async def load() -> Any:
        db = _read(request)
        if query not in (_map_assets, _map_location_summaries):
            return await run_catalog_read(db, measured, **kwargs)

        cold_indexes: list[dict[str, Any]] = []
        page = await run_catalog_read(db, measured, cold_indexes=cold_indexes, **kwargs)
        if not cold_indexes:
            return page
        facts = cold_indexes[0]
        # Only a cold, potentially useful package reaches the file worker. A
        # fresh page after verification rechecks the map cursor and active dataset.
        context = context_of(request)
        key = (facts["dataset_id"], facts["content_sha256"], facts["pointer_revision"])
        async with context.place_index_read_lock:
            retry = context.map_index_retry
            if retry and retry[0] == key and time.monotonic() < retry[1]:
                return page
            if not (await read_place_index_files(facts, db.data_root))[3]:
                context.map_index_retry = (key, time.monotonic() + 60)
                return page
            context.map_index_retry = None
        return await run_catalog_read(db, measured, **kwargs)

    work = asyncio.create_task(load())
    disconnected = asyncio.create_task(wait_for_disconnect())
    try:
        await asyncio.wait((work, disconnected), return_when=asyncio.FIRST_COMPLETED)
        if work.done():
            return work.result()
        disconnected.result()
        if not started:
            _LOG.info("map_read operation=%s outcome=disconnected_while_queued", query.__name__)
        return Response(status_code=499)
    finally:
        disconnected.cancel()
        work.cancel()
        await asyncio.gather(disconnected, work, return_exceptions=True)


def _video_asset_sql(asset_alias: str = "a") -> str:
    return effective_catalog.video_asset_sql(asset_alias)

def _private_response(body: dict[str, Any]) -> JSONResponse:
    return JSONResponse(body, headers={"Cache-Control": "no-store, private"})


@router.get("/baidu/coordinate-progress")
async def baidu_coordinate_progress(request: Request) -> JSONResponse:
    from photo_search.baidu_coordinates import progress

    result = await run_catalog_read(_read(request), progress)
    return _private_response({**result, "contract": "UNVERIFIED"})


@router.get("/baidu/coordinate-revisions")
async def baidu_coordinate_revisions(request: Request) -> JSONResponse:
    from photo_search.baidu_coordinates import revisions

    return _private_response(await run_catalog_read(_read(request), revisions))


@router.put("/baidu/coordinate-automatic")
async def baidu_coordinate_automatic(request: Request) -> JSONResponse:
    try:
        body = json.loads(await _read_bounded_body(request, limit=65536))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=422, detail="invalid automatic setting") from exc
    if not isinstance(body, dict) or set(body) != {"enabled"} or type(body["enabled"]) is not bool:
        raise HTTPException(status_code=422, detail="invalid automatic setting")
    await request.app.state.api.run_foreground_write("baidu_coordinate_automatic", enabled=body["enabled"])
    return _private_response({"automatic": body["enabled"]})


@router.post("/baidu/coordinate-batch")
async def baidu_coordinate_batch(request: Request) -> JSONResponse:
    from photo_search.baidu_coordinates import pending_batch

    try:
        body = json.loads(await _read_bounded_body(request, limit=65536))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=422, detail="invalid coordinate cursor") from exc
    if not isinstance(body, dict) or set(body) != {"after_asset_id"}:
        raise HTTPException(status_code=422, detail="invalid coordinate cursor")
    try:
        result = await run_catalog_read(_read(request), pending_batch, after_asset_id=body["after_asset_id"])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="invalid coordinate cursor") from exc
    return _private_response({"items": result})


@router.post("/baidu/coordinate-candidates")
async def baidu_coordinate_candidates(request: Request) -> JSONResponse:
    try:
        body = json.loads(await _read_bounded_body(request, limit=65536))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=422, detail="invalid coordinate batch") from exc
    if not isinstance(body, dict) or set(body) != {"items"}:
        raise HTTPException(status_code=422, detail="invalid coordinate batch")
    try:
        count = await request.app.state.api.run_foreground_write("baidu_coordinate_save", candidates=body["items"])
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail="invalid coordinate batch") from exc
    return _private_response({"saved": count, "contract": "UNVERIFIED"})


@router.get("/engine-preferences")
async def engine_preferences(request: Request) -> JSONResponse:
    from photo_search.map_engine_preferences import read
    from photo_search.map_provider_config import MapProviderConfigError

    if request.app.state.api.map_preferences_init_failed:
        raise HTTPException(status_code=503, detail="map preferences unavailable")
    try:
        return _private_response(read(request.app.state.api.settings.data_root))
    except MapProviderConfigError as exc:
        raise HTTPException(status_code=500, detail="map preferences unavailable") from exc


@router.put("/engine-preferences")
async def update_engine_preferences(request: Request) -> JSONResponse:
    from photo_search.map_engine_preferences import write
    from photo_search.map_provider_config import MapProviderConfigError

    try:
        body = await request.json()
        if (not isinstance(body, dict) or not body or set(body) - {"engine", "view_engine", "view"}
                or ("view_engine" in body) != ("view" in body)
                or ("engine" in body and body["engine"] is None)
                or ("view_engine" in body and body["view_engine"] is None)):
            raise MapProviderConfigError("invalid map preferences")
        if request.app.state.api.map_preferences_init_failed and "engine" not in body:
            raise MapProviderConfigError("select a map engine to restore preferences")
        result = write(request.app.state.api.settings.data_root, engine=body.get("engine"),
                       view_engine=body.get("view_engine"), view=body.get("view"))
    except MapProviderConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="map preferences could not be saved") from exc
    request.app.state.api.map_preferences_init_failed = False
    return _private_response(result)


def _baidu_provider_config(request: Request):
    from photo_search.baidu_map_provider_config import MapProviderConfigError, read

    try:
        return read(request.app.state.api.settings.data_root), None
    except MapProviderConfigError:
        return None, "CONFIG_UNREADABLE"


@router.get("/baidu/provider-settings")
async def baidu_provider_settings(request: Request) -> JSONResponse:
    config, error = _baidu_provider_config(request)
    if error:
        return _private_response({"configured": False, "provider": "baidu", "default_layer": "normal", "status": error})
    return _private_response({"configured": bool(config["ak"]), "provider": "baidu",
                              "default_layer": config["default_layer"],
                              "status": "CONFIGURED" if config["ak"] else "NOT_CONFIGURED"})


@router.get("/baidu/provider-runtime")
async def baidu_provider_runtime(request: Request) -> JSONResponse:
    config, error = _baidu_provider_config(request)
    if error:
        return _private_response({"status": error})
    if not config["ak"]:
        return _private_response({"status": "NOT_CONFIGURED", "provider": "baidu",
                                  "default_layer": config["default_layer"]})
    return _private_response({"status": "CONFIGURED", "provider": "baidu", "ak": config["ak"],
                              "default_layer": config["default_layer"]})


@router.put("/baidu/provider-settings")
async def update_baidu_provider_settings(request: Request) -> JSONResponse:
    from photo_search.baidu_map_provider_config import MapProviderConfigError, write

    try:
        body = await request.json()
        if not isinstance(body, dict) or set(body) - {"ak", "default_layer"} or not body:
            raise MapProviderConfigError("invalid settings fields")
        ak = body.get("ak")
        if "ak" in body and (not isinstance(ak, str) or not ak):
            raise MapProviderConfigError("empty Key cannot replace a saved Key")
        layer = body.get("default_layer")
        config = write(request.app.state.api.settings.data_root, ak=ak,
                       default_layer=layer if layer is not None else None)
    except MapProviderConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        # Do not echo request values or filesystem details; the Key is sensitive.
        raise HTTPException(status_code=500, detail="map settings could not be saved") from exc
    return _private_response({"configured": bool(config["ak"]), "provider": "baidu",
                              "default_layer": config["default_layer"],
                              "status": "CONFIGURED" if config["ak"] else "NOT_CONFIGURED"})


@router.delete("/baidu/provider-settings/ak")
async def clear_baidu_provider_key(request: Request) -> JSONResponse:
    from photo_search.baidu_map_provider_config import MapProviderConfigError, write

    try:
        config = write(request.app.state.api.settings.data_root, clear_key=True)
    except MapProviderConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="map settings could not be saved") from exc
    return _private_response({"configured": False, "provider": "baidu",
                              "default_layer": config["default_layer"], "status": "NOT_CONFIGURED"})


def _revision(db: Any) -> int:
    row = db.execute("SELECT revision FROM map_member_revision WHERE singleton=1").fetchone()
    return int(row[0]) if row else 1


def _valid_bbox(
    west: float | None, south: float | None, east: float | None, north: float | None
) -> tuple[float, float, float, float] | None:
    if all(value is None for value in (west, south, east, north)):
        return None
    values = (west, south, east, north)
    if any(value is None or not math.isfinite(float(value)) for value in values):
        raise HTTPException(status_code=422, detail="bbox requires four finite coordinates")
    w, s, e, n = (float(value) for value in values)
    if not (-180 <= w <= 180 and -180 <= e <= 180 and -90 <= s <= 90 and -90 <= n <= 90 and s <= n):
        raise HTTPException(status_code=422, detail="bbox coordinates are out of range")
    if (w, s, e, n) == (-180.0, -90.0, 180.0, 90.0):
        return None
    return w, s, e, n


def _where(bbox: tuple[float, float, float, float] | None) -> tuple[str, list[Any]]:
    from photo_search.catalog.video import media_asset_sql

    parts = [
        "g.status='VALID'",
        "g.datum_status IN ('WGS84','ASSUMED_WGS84')",
        "g.latitude IS NOT NULL",
        "g.longitude IS NOT NULL",
        "g.input_revision=a.sha256",
        "a.state='ACTIVE'",
        "EXISTS (SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id AND l.availability='PRESENT')",
    ]
    media, _ = media_asset_sql(require_location=True)
    parts.append(media)
    args: list[Any] = []
    if bbox:
        w, s, e, n = bbox
        parts.extend(["g.latitude>=?", "g.latitude<=?"])
        args.extend([s, n])
        if w <= e:
            parts.extend(["g.longitude>=?", "g.longitude<=?"])
            args.extend([w, e])
        else:
            parts.append("(g.longitude>=? OR g.longitude<=?)")
            args.extend([w, e])
    return " AND ".join(parts), args


def _coordinate_scope(db: Any, conn: Any, bbox: tuple[float, float, float, float] | None,
                      mode: str) -> tuple[str, list[Any], str, int | None]:
    if mode not in {"wgs84", "baidu"}:
        raise HTTPException(status_code=422, detail="unsupported coordinate mode")
    if mode == "wgs84":
        where, args = _where(bbox)
        return where, args, _from_sql(bbox), None
    from photo_search.baidu_coordinates import PROCESSOR_VERSION

    if bbox is None or bbox[0] > bbox[2]:
        raise HTTPException(status_code=409, detail="baidu viewport unsupported")
    member = _revision(conn)
    derived = int(conn.execute("SELECT revision FROM baidu_coordinate_revision WHERE singleton=1").fetchone()[0])
    cache = map_count_cache(db)
    key = ("baidu-ready", member, derived, PROCESSOR_VERSION)
    missing = cache.get(key)
    if missing is None:
        valid, valid_args = _where(None)
        missing = int(conn.execute(
            "SELECT COUNT(*) FROM assets a JOIN asset_media_geo_facts g USING(asset_id) "
            "LEFT JOIN asset_geo_baidu_coordinates b USING(asset_id) "
            f"WHERE {valid} AND NOT COALESCE((b.geo_fact_id=g.geo_fact_id "
            "AND b.input_revision=g.input_revision AND b.fact_revision=g.fact_revision "
            "AND b.datum='BAIDU_JSAPI_UNVERIFIED' AND b.processor_version=?),0)",
            [*valid_args, PROCESSOR_VERSION],
        ).fetchone()[0])
        cache.put(key, missing)
    if missing:
        raise HTTPException(status_code=409, detail="baidu coordinates incomplete")
    where, args = _where(None)
    where += (" AND b.geo_fact_id=g.geo_fact_id AND b.input_revision=g.input_revision"
              " AND b.fact_revision=g.fact_revision AND b.datum='BAIDU_JSAPI_UNVERIFIED'"
              " AND b.processor_version=? AND b.latitude>=? AND b.latitude<=?"
              " AND b.longitude>=? AND b.longitude<=?")
    w, south, east, north = bbox
    args.extend([PROCESSOR_VERSION, south, north, w, east])
    source = "assets a JOIN asset_media_geo_facts g USING(asset_id) JOIN asset_geo_baidu_coordinates b USING(asset_id)"
    return where, args, source, derived


def _grid_expression(
    bbox: tuple[float, float, float, float] | None, level: int
) -> tuple[str, list[Any], str, list[Any]]:
    west, south, east, north = bbox or (-180.0, -90.0, 180.0, 90.0)
    width = (east + 360.0 - west) if west > east else east - west
    height = north - south
    scale = 2 ** int(level)
    xexpr = (
        "CASE WHEN ?=0 THEN 0 ELSE MIN(?,CAST(((CASE WHEN ? > ? AND g.longitude < ? "
        "THEN g.longitude+360.0 ELSE g.longitude END - ?)/?)*? AS INTEGER)) END"
    )
    xargs = [width, scale - 1, west, east, west, west, width or 1.0, scale]
    yexpr = "CASE WHEN ?=0 THEN 0 ELSE MIN(?,CAST(((g.latitude-?)/?)*? AS INTEGER)) END"
    yargs = [height, scale - 1, south, height or 1.0, scale]
    return xexpr, xargs, yexpr, yargs


def _world_grid_expression(level: int) -> tuple[str, list[Any], str, list[Any]]:
    # Fixed geographic cells: unlike viewport-relative cells these do not move
    # when the map is panned. Clamp the inclusive world edges to the last cell.
    scale = 2 ** int(level)
    xexpr = "MIN(?, MAX(0, CAST(((g.longitude+180.0)/360.0)*? AS INTEGER)))"
    yexpr = "MIN(?, MAX(0, CAST(((g.latitude+90.0)/180.0)*? AS INTEGER)))"
    return xexpr, [scale - 1, scale], yexpr, [scale - 1, scale]


def _bounded_grid(rows: Iterable[Any], level: int) -> tuple[list[list[Any]], int]:
    """Fold fine cells into exact parents, retaining at most 1001 cells.

    Both viewport and world grid levels divide their extent by powers of two. Parent indices are
    therefore integer shifts, including the clamped east/north boundary cells.
    Once occupied parents exceed the cap, adding rows can never reduce that
    number, so it is safe to coarsen while streaming the single SQL aggregation.
    """
    original_level = level
    cells: dict[tuple[int, int], list[Any]] = {}

    def add(target: dict, key: tuple[int, int], row: Any) -> None:
        current = target.get(key)
        if current is None:
            target[key] = [*key, int(row[2]), *row[3:]]
        else:
            current[2] += int(row[2])
            current[3] = min(current[3], row[3])
            current[4] = max(current[4], row[4])
            current[5] = min(current[5], row[5])
            current[6] = max(current[6], row[6])
            if len(current) > 7:
                current[7] = min(current[7], row[7])
            if len(current) > 9:
                current[8] += row[8]
                current[9] += row[9]
            if len(current) > 15:
                current[10] += row[10]
                current[11] += row[11]
                current[12] += row[12]
                if row[13] is not None:
                    current[13] = row[13] if current[13] is None else min(current[13], row[13])
                    current[14] = row[14] if current[14] is None else max(current[14], row[14])
                current[15] += row[15]

    for row in rows:
        shift = original_level - level
        add(cells, (int(row[0]) >> shift, int(row[1]) >> shift), row)
        while len(cells) > MAX_GRID_CELLS and level > 0:
            parents: dict[tuple[int, int], list[Any]] = {}
            for cell in cells.values():
                add(parents, (cell[0] >> 1, cell[1] >> 1), cell)
            cells = parents
            level -= 1
    return [cells[key] for key in sorted(cells)], level


def _grid_center_longitude(west: float, east: float, bbox: tuple[float, float, float, float] | None) -> float:
    # A cell can straddle the antimeridian. Its extrema are then on opposite
    # sides of +/-180, so their ordinary arithmetic midpoint is misleading.
    if bbox and bbox[0] > bbox[2] and west < 0 <= east:
        return ((west + 360.0 + east) / 2.0 + 180.0) % 360.0 - 180.0
    return (west + east) / 2.0


def _read(request: Request):
    return service_of(request).catalog


def _from_sql(bbox: tuple[float, float, float, float] | None) -> str:
    return "assets a JOIN asset_media_geo_facts AS g USING(asset_id)"


def _exact_total(db: Any, connection: Any, *, version: Any, source: str,
                 where: str, args: list[Any]) -> int:
    # The caller has already read `version` inside this same read_snapshot.
    # Migration 0017 bumps it for all geo changes, asset sha/state/delete and
    # location insert/delete/asset/availability changes used by these predicates.
    # Cursor/limit/order only alter paging, not membership, and stay outside key.
    cache = map_count_cache(db)
    key = (version, source, where, tuple(args))
    total = cache.get(key)
    if total is None:
        total = int(connection.execute(
            f"SELECT COUNT(*) FROM {source} WHERE {where}", args
        ).fetchone()[0])
        cache.put(key, total)
    return total


def _asset_id_page(conn: Any, *, source: str, where: str, args: list[Any],
                   total: int, before: int, size: int, probe_dense: bool = True) -> list[Any]:
    """Seek dense viewports without sorting every matching GPS row.

    Probe only the next bounded window of raw asset IDs. If it contains a full
    page, these are necessarily the globally first matches. Otherwise use the
    spatial plan, so a sparse viewport cannot cause an unbounded ID scan.
    """
    if total == 0:
        return []
    columns = "a.asset_id,a.created_at,g.latitude,g.longitude"
    if probe_dense and total > MAX_PHOTO_POINTS and "b." not in where:
        floor = conn.execute(
            "SELECT MIN(asset_id) FROM (SELECT asset_id FROM assets "
            "WHERE asset_id<? ORDER BY asset_id DESC LIMIT ?)",
            (before, ASSET_PAGE_PROBE_SIZE),
        ).fetchone()[0]
        if floor is None:
            return []
        photo = "assets a CROSS JOIN asset_geo_facts g USING(asset_id)"
        video = ("assets a CROSS JOIN (SELECT asset_id,input_revision,geo_status AS status,"
                 "datum_status,latitude,longitude FROM asset_video_metadata "
                 "WHERE probe_status IN ('READY','UNSUPPORTED')) g USING(asset_id)")
        photo_guard = (" AND NOT EXISTS (SELECT 1 FROM asset_video_metadata v "
                       "WHERE v.asset_id=a.asset_id AND v.input_revision=a.sha256 "
                       "AND v.probe_status IN ('READY','UNSUPPORTED'))")
        rows = []
        for branch, extra in ((photo, photo_guard), (video, "")):
            rows.extend(conn.execute(
                f"SELECT {columns} FROM {branch} WHERE {where}{extra} "
                "AND a.asset_id<? AND a.asset_id>=? ORDER BY a.asset_id DESC LIMIT ?",
                [*args, before, floor, size],
            ).fetchall())
        rows.sort(key=lambda row: int(row[0]), reverse=True)
        rows = rows[:size]
        if len(rows) == size:
            return rows
    return conn.execute(
        f"SELECT {columns} FROM {source} WHERE {where} AND a.asset_id<? "
        "ORDER BY a.asset_id DESC LIMIT ?", [*args, before, size],
    ).fetchall()


@router.get("/summary")
async def map_summary(request: Request) -> dict[str, Any]:
    return await _disconnectable_read(request, _map_summary)


def _map_summary(db: Any) -> dict[str, Any]:
    with db.read_snapshot() as conn:
        where, args = _where(None)
        source = _from_sql(None)
        row = conn.execute(
            f"SELECT COUNT(*) n, MIN(g.longitude) west, MAX(g.longitude) east, MIN(g.latitude) south, MAX(g.latitude) north FROM {source} WHERE {where}",
            args,
        ).fetchone()
        longitude_bounds = None
        if row[0]:
            longitude_bounds = conn.execute(
                f"""WITH p AS (
                    SELECT DISTINCT CASE WHEN g.longitude=180.0 THEN -180.0 ELSE g.longitude END AS x
                    FROM {source} WHERE {where}
                ), gaps AS (
                    SELECT x, LEAD(x,1,(SELECT MIN(x) FROM p)+360.0) OVER (ORDER BY x) AS nx FROM p
                ) SELECT nx,x FROM gaps ORDER BY nx-x DESC LIMIT 1""",
                args,
            ).fetchone()
        return {
            "total": int(row[0]),
            "bounds": None
            if not row[0]
            else {
                "west": float(longitude_bounds[0]),
                "south": float(row[3]),
                "east": float(longitude_bounds[1]),
                "north": float(row[4]),
            },
            "member_version": _revision(conn),
        }


@router.get("/assets")
async def map_assets(
    request: Request,
    west: float | None = None,
    south: float | None = None,
    east: float | None = None,
    north: float | None = None,
    limit: int = 48,
    cursor: str | None = None,
    before_cursor: str | None = None,
    anchor: str | None = None,
    before_anchor: str | None = None,
    asset_id: int | None = None,
    focus_asset_id: int | None = None,
    cell_id: str | None = None,
    grid_zoom: int | None = None,
    order: str = "asset_id_desc",
    coordinate_mode: str = "wgs84",
) -> dict[str, Any]:
    return await _disconnectable_read(
        request, _map_assets, west=west, south=south, east=east, north=north,
        limit=limit, cursor=cursor, before_cursor=before_cursor, anchor=anchor, before_anchor=before_anchor,
        asset_id=asset_id, focus_asset_id=focus_asset_id, cell_id=cell_id,
        grid_zoom=grid_zoom, order=order, coordinate_mode=coordinate_mode,
    )


@router.post("/assets/location-summaries")
async def map_asset_location_summaries(request: Request) -> dict[str, Any]:
    """Project only the requested cluster leaves after revalidating viewport membership."""
    try:
        body = json.loads(await _read_bounded_body(request, limit=8192))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise HTTPException(status_code=422, detail="invalid location summary request") from exc
    allowed = {"asset_ids", "member_version", "west", "south", "east", "north",
               "catalog_filter_revision", "time_rules_version"}
    if not isinstance(body, dict) or not set(body) <= allowed or not {"asset_ids", "member_version"} <= set(body):
        raise HTTPException(status_code=422, detail="invalid location summary request")
    ids = body.pop("asset_ids")
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 48 or
            any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in ids) or
            len(set(ids)) != len(ids)):
        raise HTTPException(status_code=422, detail="invalid asset ids")
    for key in ("member_version", "catalog_filter_revision", "time_rules_version"):
        if key in body and (isinstance(body[key], bool) or not isinstance(body[key], int) or body[key] < 0):
            raise HTTPException(status_code=422, detail="invalid version")
    for key in ("west", "south", "east", "north"):
        if key in body and (isinstance(body[key], bool) or not isinstance(body[key], (int, float))):
            raise HTTPException(status_code=422, detail="invalid bbox")
    return await _disconnectable_read(request, _map_location_summaries, asset_ids=ids, **body)


def _map_location_summaries(db: Any, *, asset_ids: list[int], member_version: int,
                            cold_indexes: list[dict[str, Any]] | None = None,
                            west: float | None = None, south: float | None = None,
                            east: float | None = None, north: float | None = None,
                            catalog_filter_revision: int | None = None,
                            time_rules_version: int | None = None) -> dict[str, Any]:
    bbox = _valid_bbox(west, south, east, north)
    with db.read_snapshot() as conn:
        if _revision(conn) != member_version:
            raise HTTPException(status_code=422, detail="map members changed")
        if catalog_filter_revision is not None:
            current = int(conn.execute("SELECT revision FROM catalog_filter_revision WHERE revision_id=1").fetchone()[0])
            if current != catalog_filter_revision:
                raise HTTPException(status_code=422, detail="catalog changed")
        if time_rules_version is not None and time_read.rules_version(conn) != time_rules_version:
            raise HTTPException(status_code=422, detail="time rules changed")
        where, args = _where(bbox)
        marks = ",".join("?" for _ in asset_ids)
        rows = conn.execute(
            f"SELECT a.asset_id,v.duration_ms FROM {_from_sql(bbox)} "
            "LEFT JOIN asset_video_metadata v ON v.asset_id=a.asset_id AND v.input_revision=a.sha256 "
            f"WHERE {where} AND a.asset_id IN ({marks})", (*args, *asset_ids),
        ).fetchall()
        if {int(row[0]) for row in rows} != set(asset_ids):
            raise HTTPException(status_code=422, detail="cluster member changed")
        durations = {int(row[0]): row[1] for row in rows}
        summaries = location_summaries_by_asset(db, asset_ids)
        origins: dict[int, str] = {}
        admin = _admin_labels(conn, asset_ids, origins=origins)
        nearby = nearby_cards(db, [i for i in asset_ids if not admin[i]], cold_indexes)
        return {"member_version": member_version,
                "assets": [{"asset_id": asset_id, **summaries[asset_id], "admin_names": admin[asset_id],
                            **({"card_place": nearby[asset_id]} if asset_id in nearby else {}),
                            "admin_source": origins.get(asset_id), "duration_ms": durations[asset_id]}
                           for asset_id in asset_ids]}


@router.post("/assets/cells")
async def map_assets_cells(request: Request) -> dict[str, Any]:
    try:
        body = json.loads(await _read_bounded_body(request, limit=65536))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise HTTPException(status_code=422, detail="invalid cells request") from exc
    allowed = {"west", "south", "east", "north", "grid_zoom", "cell_ids", "member_version",
               "baidu_coordinate_revision", "coordinate_mode", "limit", "cursor", "before_cursor", "anchor", "before_anchor", "order", "focus_asset_id"}
    if not isinstance(body, dict) or not set(body) <= allowed or not {"west", "south", "east", "north", "grid_zoom", "cell_ids", "member_version"} <= set(body):
        raise HTTPException(status_code=422, detail="invalid cells request")
    if not isinstance(body["cell_ids"], list) or not 2 <= len(body["cell_ids"]) <= MAX_GRID_CELLS:
        raise HTTPException(status_code=422, detail="invalid grid cells")
    for key in ("west", "south", "east", "north"):
        value = body[key]
        bound = 180 if key in ("west", "east") else 90
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not -bound <= value <= bound:
            raise HTTPException(status_code=422, detail="invalid cells request")
    for key in ("grid_zoom", "limit", "focus_asset_id"):
        if key in body and (isinstance(body[key], bool) or not isinstance(body[key], int)):
            raise HTTPException(status_code=422, detail="invalid cells request")
    if any(key in body and (not isinstance(body[key], str) or len(body[key]) > 4096)
           for key in ("cursor", "before_cursor", "anchor", "before_anchor")) or (
            "order" in body and not isinstance(body["order"], str)) or (
            "coordinate_mode" in body and not isinstance(body["coordinate_mode"], str)):
        raise HTTPException(status_code=422, detail="invalid cells request")
    cells = body.pop("cell_ids")
    expected = body.pop("member_version")
    derived = body.pop("baidu_coordinate_revision", None)
    if isinstance(expected, bool) or not isinstance(expected, int) or expected < 1:
        raise HTTPException(status_code=422, detail="invalid member version")
    if derived is not None and (isinstance(derived, bool) or not isinstance(derived, int) or derived < 1):
        raise HTTPException(status_code=422, detail="invalid coordinate version")
    if body.get("coordinate_mode", "wgs84") == "baidu" and derived is None:
        raise HTTPException(status_code=422, detail="coordinate version required")
    return await _disconnectable_read(request, _map_assets, cell_ids=cells,
                                  expected_version=expected, expected_derived_revision=derived, **body)


def _map_assets(
    db: Any, *, cold_indexes: list[dict[str, Any]] | None = None,
    west: float | None = None, south: float | None = None,
    east: float | None = None, north: float | None = None, limit: int = 48,
    cursor: str | None = None, asset_id: int | None = None, cell_id: str | None = None,
    before_cursor: str | None = None, anchor: str | None = None, before_anchor: str | None = None,
    grid_zoom: int | None = None, order: str = "asset_id_desc", coordinate_mode: str = "wgs84",
    cell_ids: list[str] | None = None, focus_asset_id: int | None = None, expected_version: int | None = None,
    expected_derived_revision: int | None = None,
) -> dict[str, Any]:
    if focus_asset_id is not None and ((focus_asset_id < 1 or focus_asset_id > 9223372036854775807) or asset_id is not None or
            any(value is not None for value in (cursor, before_cursor, anchor, before_anchor))):
        raise HTTPException(status_code=422, detail="invalid focus asset")
    time_orders = {"capture_time_desc", "capture_time_asc", "effective_time_desc", "effective_time_asc"}
    effective_order = order in {"effective_time_desc", "effective_time_asc"}
    if order not in {"asset_id_desc", *time_orders}:
        raise HTTPException(status_code=422, detail="unsupported map asset order")
    if order in time_orders and asset_id is not None:
        raise HTTPException(
            status_code=422,
            detail="capture-time browsing is unavailable for a single asset",
        )
    bbox = _valid_bbox(west, south, east, north)
    explicit_world = (west, south, east, north) == (-180.0, -90.0, 180.0, 90.0)
    size = max(1, min(100, int(limit)))
    with db.read_snapshot() as conn:
        where, args, source, derived_revision = _coordinate_scope(db, conn, bbox, coordinate_mode)
        if asset_id is not None:
            where += " AND a.asset_id=?"
            args.append(int(asset_id))
        if cell_id is not None:
            cell_parts = cell_id.split(":")
            world_grid = len(cell_parts) == 3 and cell_parts[0] == "w"
            indices = cell_parts[1:] if world_grid else cell_parts
            if (
                (bbox is None and not explicit_world)
                or grid_zoom is None
                or not 0 <= int(grid_zoom) <= 20
                or len(indices) != 2
                or not all(part.isdigit() for part in indices)
                or (world_grid and any(int(part) >= 2 ** int(grid_zoom or 0) for part in indices))
            ):
                raise HTTPException(status_code=422, detail="cell_id requires valid grid_zoom")
            gx, gy = map(int, indices)
            xexpr, xargs, yexpr, yargs = (
                _world_grid_expression(int(grid_zoom)) if world_grid
                else _grid_expression(bbox, int(grid_zoom))
            )
            where += f" AND ({xexpr})=? AND ({yexpr})=?"
            args.extend([*xargs, gx, *yargs, gy])
        cells_digest = None
        if cell_ids is not None:
            if (cell_id is not None or asset_id is not None or not isinstance(cell_ids, list)
                    or not 2 <= len(cell_ids) <= MAX_GRID_CELLS or grid_zoom is None
                    or isinstance(grid_zoom, bool) or not isinstance(grid_zoom, int)
                    or not 0 <= grid_zoom <= 20 or (bbox is None and not explicit_world)):
                raise HTTPException(status_code=422, detail="invalid grid cells")
            scale = 2 ** grid_zoom
            parsed = []
            for value in cell_ids:
                if not isinstance(value, str):
                    raise HTTPException(status_code=422, detail="invalid grid cells")
                parts = value.split(":")
                if len(parts) != 3 or parts[0] != "w" or not all(x.isascii() and x.isdigit() and len(x) <= 7 for x in parts[1:]):
                    raise HTTPException(status_code=422, detail="invalid grid cells")
                gx, gy = map(int, parts[1:])
                if gx >= scale or gy >= scale or value != f"w:{gx}:{gy}":
                    raise HTTPException(status_code=422, detail="invalid grid cells")
                parsed.append((gx, gy))
            if len(set(parsed)) != len(parsed):
                raise HTTPException(status_code=422, detail="duplicate grid cells")
            parsed.sort()
            cells_digest = hashlib.sha256(json.dumps(parsed, separators=(",", ":")).encode()).hexdigest()
            xexpr, xargs, yexpr, yargs = _world_grid_expression(grid_zoom)
            where += f" AND (({xexpr})*?+({yexpr})) IN (SELECT value FROM json_each(?))"
            args.extend([*xargs, scale, *yargs, json.dumps([x * scale + y for x, y in parsed])])
        version = _revision(conn)
        if expected_version is not None and (version != expected_version or derived_revision != expected_derived_revision):
            raise HTTPException(status_code=409, detail="map snapshot changed")
        catalog_revision_row = conn.execute(
            "SELECT revision FROM catalog_filter_revision WHERE revision_id=1"
        ).fetchone()
        catalog_revision = int(catalog_revision_row[0]) if catalog_revision_row else 0
        time_rules_version = time_read.rules_version(conn)
        effective_ready = effective_catalog.is_ready(conn) if effective_order else False
        fingerprint = json.dumps(
            ([bbox, asset_id, cell_id, grid_zoom, size, version] if order == "asset_id_desc"
             else [bbox, asset_id, cell_id, grid_zoom, size, version, order, "effective-time-v3",
                   catalog_revision, time_rules_version, effective_ready,
                   effective_catalog.VIDEO_RULES_VERSION,
                   effective_catalog.video_migration_complete(conn) if effective_order else None])
            + ([coordinate_mode, derived_revision] if coordinate_mode == "baidu" else [])
            + (["cells", cells_digest] if cells_digest is not None else []),
            separators=(",", ":"),
        )
        supplied = [value for value in (cursor, before_cursor, anchor, before_anchor) if value is not None]
        if len(supplied) > 1 or (supplied and not supplied[0]):
            raise HTTPException(status_code=422, detail="invalid map cursor")
        token_value = supplied[0] if supplied else None
        reverse = before_cursor is not None or before_anchor is not None
        inclusive = anchor is not None or before_anchor is not None
        after = 0
        after_time: int | None = None
        after_rank = 0
        if token_value:
            try:
                token = json.loads(base64.urlsafe_b64decode(token_value + "=="))
                if token["q"] != fingerprint or int(token["v"]) != version:
                    raise ValueError("stale cursor")
                if order in time_orders:
                    if (int(token["cv"]) != catalog_revision
                            or token.get("tr") != time_rules_version):
                        raise ValueError("stale capture-time cursor")
                    if isinstance(token.get("t"), bool) or not isinstance(token.get("t"), int):
                        raise ValueError("invalid time cursor")
                    after_time = token["t"]
                    if effective_order:
                        if type(token.get("k")) is not int or token["k"] not in (0, 1):
                            raise ValueError("invalid effective-time cursor")
                        after_rank = token["k"]
                    if after_time < -9223372036854775808 or after_time > 9223372036854775807:
                        raise ValueError("invalid time cursor")
                if isinstance(token.get("a"), bool) or not isinstance(token.get("a"), int):
                    raise ValueError("invalid asset cursor")
                after = token["a"]
                if after < 1 or after > 9223372036854775807:
                    raise ValueError("invalid asset cursor")
            except Exception as exc:
                raise HTTPException(
                    status_code=422, detail="invalid or expired map cursor"
                ) from exc
        total = _exact_total(db, conn, version=(version, derived_revision), source=source, where=where, args=args)
        if focus_asset_id is not None and order == "asset_id_desc":
            found = conn.execute(f"SELECT a.asset_id FROM {source} WHERE {where} AND a.asset_id=?",
                                 [*args, focus_asset_id]).fetchone()
            if found is None:
                raise HTTPException(status_code=404, detail="focus asset outside map scope")
            after = int(found[0])
            inclusive = True
        if effective_order and effective_ready:
            source_with_time = source + " JOIN " + effective_catalog.published_relation(conn, "et") + " ON et.asset_id=a.asset_id"
            rank_sql = "CASE WHEN et.effective_time_sort IS NULL THEN 1 ELSE 0 END"
            time_sort = "COALESCE(et.effective_time_sort,0)"
            if focus_asset_id is not None:
                found = conn.execute(
                    f"SELECT a.asset_id,{time_sort},{rank_sql} FROM {source_with_time} WHERE {where} AND a.asset_id=?",
                    [*args, focus_asset_id],
                ).fetchone()
                if found is None:
                    raise HTTPException(status_code=404, detail="focus asset outside map scope")
                after, after_time, after_rank, inclusive = int(found[0]), int(found[1]), int(found[2]), True
            ascending = (order == "effective_time_asc") != reverse
            time_direction = "ASC" if ascending else "DESC"
            rank_direction = "DESC" if reverse else "ASC"
            rank_operator = "<" if reverse else ">"
            strict = ">" if ascending else "<"
            id_operator = (">=" if inclusive else ">") if ascending else ("<=" if inclusive else "<")
            time_where, time_args = where, list(args)
            if (token_value or focus_asset_id is not None) and after_time is not None:
                time_where += (f" AND ({rank_sql}{rank_operator}? OR ({rank_sql}=? AND "
                               f"({time_sort}{strict}? OR ({time_sort}=? AND a.asset_id{id_operator}?))))")
                time_args.extend([after_rank, after_rank, after_time, after_time, after])
            rows = conn.execute(
                f"SELECT a.asset_id,a.created_at,g.latitude,g.longitude,{time_sort} AS time_sort,{rank_sql} AS time_rank "
                f"FROM {source_with_time} WHERE {time_where} ORDER BY time_rank {rank_direction},"
                f"time_sort {time_direction},a.asset_id {time_direction} LIMIT ?", [*time_args, size + 1],
            ).fetchall()
        elif order in time_orders:
            trusted_time = time_read.rules_version_matches(conn)
            if trusted_time:
                time_read.install_video_time_validator(conn)
                # Match asset_media_time_facts: a current READY/UNSUPPORTED video
                # suppresses the photo fact even when its own time is untrusted.
                source_with_time = (
                    source + " LEFT JOIN asset_video_metadata AS sort_video"
                    " ON sort_video.asset_id=a.asset_id AND sort_video.input_revision=a.sha256"
                    " AND sort_video.probe_status IN ('READY','UNSUPPORTED')"
                    " LEFT JOIN asset_metadata AS sort_photo ON sort_photo.asset_id=a.asset_id"
                )
                capture_sort_sql = (
                    "CASE WHEN sort_video.asset_id IS NOT NULL THEN "
                    "CASE WHEN sort_video.time_source='VIDEO_CONTAINER' "
                    "AND sort_video.capture_time_sort IS NOT NULL "
                    "AND timeline_video_time_valid(sort_video.capture_time_raw,sort_video.capture_time_sort,sort_video.timezone_offset) THEN sort_video.capture_time_sort "
                    "ELSE a.created_at END "
                    f"WHEN NOT {effective_catalog.video_asset_sql('a')} AND sort_photo.time_source IN ('EXIF_ORIGINAL','EXIF_DIGITIZED') "
                    "AND sort_photo.taken_at_sort IS NOT NULL THEN sort_photo.taken_at_sort "
                    "ELSE a.created_at END"
                )
            else:
                source_with_time = source
                capture_sort_sql = "a.created_at"
            if focus_asset_id is not None:
                found = conn.execute(
                    f"SELECT a.asset_id,{capture_sort_sql} FROM {source_with_time} WHERE {where} AND a.asset_id=?",
                    [*args, focus_asset_id],
                ).fetchone()
                if found is None:
                    raise HTTPException(status_code=404, detail="focus asset outside map scope")
                after, after_time, inclusive = int(found[0]), int(found[1]), True
            time_where = where
            time_args = list(args)
            ascending = (order in {"capture_time_asc", "effective_time_asc"}) != reverse
            direction = "ASC" if ascending else "DESC"
            comparison = (">=" if inclusive else ">") if ascending else ("<=" if inclusive else "<")
            if (token_value or focus_asset_id is not None) and after_time is not None:
                strict = ">" if ascending else "<"
                time_where += f" AND ({capture_sort_sql}{strict}? OR ({capture_sort_sql}=? AND a.asset_id{comparison}?))"
                time_args.extend([after_time, after_time, after])
            rows = conn.execute(
                f"SELECT a.asset_id,a.created_at,g.latitude,g.longitude,{capture_sort_sql} AS time_sort FROM {source_with_time} WHERE {time_where} ORDER BY time_sort {direction},a.asset_id {direction} LIMIT ?",
                [*time_args, size + 1],
            ).fetchall()
        else:
            if reverse or inclusive:
                operator = (">=" if inclusive else ">") if reverse else "<="
                direction = "ASC" if reverse else "DESC"
                rows = conn.execute(f"SELECT a.asset_id,a.created_at,g.latitude,g.longitude FROM {source} "
                    f"WHERE {where} AND a.asset_id{operator}? ORDER BY a.asset_id {direction} LIMIT ?",
                    [*args, after, size + 1]).fetchall()
            else:
                rows = _asset_id_page(
                    conn, source=source, where=where, args=args, total=total,
                    before=after or 9223372036854775807, size=size + 1,
                    probe_dense=coordinate_mode != "baidu",
                )
        has_more = len(rows) > size
        rows = rows[:size]
        if reverse:
            rows.reverse()
        page_ids = [int(r[0]) for r in rows]
        videos = {}
        video_assets: set[int] = set()
        display_times: dict[int, str] = {}
        display_time_sources: dict[int, str] = {}
        capture_times: dict[int, Any] = {}
        if page_ids:
            marks = ",".join("?" for _ in page_ids)
            trusted_time = time_read.rules_version_matches(conn)
            time_join = " LEFT JOIN asset_media_time_facts m USING(asset_id)" if trusted_time else ""
            time_projection = ",m.taken_at_sort,m.time_source,m.time_confidence,m.timezone_offset,m.camera" if trusted_time else ",NULL,NULL,NULL,NULL,NULL"
            media_rows = conn.execute(
                "SELECT a.asset_id,v.asset_id,v.duration_ms" + time_projection + ", "
                f"CASE WHEN {_video_asset_sql()} THEN 1 ELSE 0 END AS is_video "
                "FROM assets a "
                "LEFT JOIN asset_video_metadata v ON v.asset_id=a.asset_id AND v.input_revision=a.sha256" + time_join +
                f" WHERE a.asset_id IN ({marks}) GROUP BY a.asset_id,v.asset_id,v.duration_ms"
                + (",m.taken_at_sort,m.time_source,m.time_confidence,m.timezone_offset,m.camera" if trusted_time else ""), page_ids,
            )
            video_context = effective_catalog.video_display_context(
                conn, page_ids
            )
            effective_views = effective_catalog.published_views(conn, page_ids, video_context=video_context)
            needs_creation_time: list[int] = []
            for row in media_rows:
                asset_id_value = int(row[0])
                if row[1] is not None:
                    videos[asset_id_value] = row[2]
                if bool(row[-1]):
                    video_assets.add(asset_id_value)
                if row[4] is not None:
                    sort_key = None if row[3] is None else int(row[3])
                    source = str(row[4])
                    capture_times[asset_id_value] = {"taken_at": None if sort_key is None else time_contract.normalize_bound(sort_key), "taken_at_sort": sort_key, "time_source": source, "time_confidence": str(row[5]), "timezone_offset_minutes": None if row[6] is None else int(row[6]), "label": time_contract.label_for(source), "camera": None if row[7] is None else str(row[7])}
                if asset_id_value in video_context:
                    video_assets.add(asset_id_value)
                    key = video_context[asset_id_value]
                    display_time = time_contract.normalize_bound(key) if key is not None else None
                    if display_time is None:
                        display_time_sources[asset_id_value] = "pending"
                        capture_times.pop(asset_id_value, None)
                else:
                    display_time = _display_time_value(row[3], row[4], None)
                if display_time:
                    display_times[asset_id_value] = display_time
                    display_time_sources[asset_id_value] = "capture"
                elif asset_id_value not in video_context:
                    needs_creation_time.append(asset_id_value)
            creation_times = _creation_times(conn, [value for value in needs_creation_time if value not in effective_views],
                                             video_assets=set(video_context))
            display_times.update(creation_times)
            display_time_sources.update({asset_id: "creation" for asset_id in creation_times})
            for current_id, view in effective_views.items():
                if view["value"] is None:
                    display_times.pop(current_id, None)
                    display_time_sources[current_id] = "pending" if view["state"] == "PENDING" else "unknown"
                else:
                    display_times[current_id] = view["value"]
                    display_time_sources[current_id] = {"CAPTURE": "capture", "FILE_CREATION": "creation", "FILE_MTIME": "mtime"}[view["source"]]
        location_summaries = location_summaries_by_asset(db, page_ids)
        origins: dict[int, str] = {}
        admin = _admin_labels(conn, page_ids, origins=origins)
        nearby = nearby_cards(db, [i for i in page_ids if not admin[i]], cold_indexes)
        assets = [
            {
                "asset_id": int(r[0]),
                **location_summaries[int(r[0])],
                "admin_names": admin[int(r[0])],
                "admin_source": origins.get(int(r[0])),
                **({"card_place": nearby[int(r[0])]} if int(r[0]) in nearby else {}),
                "thumbnail": f"/api/v1/assets/{int(r[0])}/thumbnail",
                "media_type": "video" if int(r[0]) in video_assets else "photo",
                "duration_ms": videos.get(int(r[0])),
                "detail": f"/#/asset/{int(r[0])}",
                "latitude": float(r[2]),
                "longitude": float(r[3]),
                **({"display_time": display_times.get(int(r[0])), "display_time_source": display_time_sources[int(r[0])]}
                   if int(r[0]) in display_time_sources else {}),
                **(
                    {"time_order": order,
                     "capture_time": capture_times.get(int(r[0]))}
                    if order in time_orders else {}
                ),
            }
            for r in rows
        ]
        def row_cursor(row: Any) -> str | None:
            if row is None:
                return None
            token_body = {"q": fingerprint, "v": version, "a": int(row[0])}
            if order in time_orders:
                token_body.update({"cv": catalog_revision, "tr": time_rules_version, "t": int(row[4])})
                if effective_order:
                    token_body["k"] = int(row[5]) if effective_ready else 0
            return base64.urlsafe_b64encode(json.dumps(token_body, separators=(",", ":")).encode()).decode().rstrip("=")
        first = rows[0] if rows else None
        last = rows[-1] if rows else None
        next_cursor = row_cursor(last) if last and (reverse or has_more) else None
        return {
            "assets": assets,
            "total": int(total),
            "next_cursor": next_cursor,
            "start_cursor": row_cursor(first), "end_cursor": row_cursor(last),
            "has_more": bool(last) if reverse else has_more,
            "member_version": version,
            "catalog_filter_revision": catalog_revision,
            "time_rules_version": time_rules_version,
            **({"time_organizing": not effective_ready} if effective_order else {}),
            **({"baidu_coordinate_revision": derived_revision, "coordinate_mode": coordinate_mode} if coordinate_mode == "baidu" else {}),
            **(
                {"order": order,
                 "candidate_scope": "grid_cell" if cell_id is not None else "complete_current_viewport"}
                if order in time_orders else {}
            ),
        }


@router.get("/points")
async def map_points(
    request: Request,
    west: float | None = None,
    south: float | None = None,
    east: float | None = None,
    north: float | None = None,
    zoom: int = 3,
    grid: bool = False,
    include_capture: bool = False,
    include_display_time: bool = False,
    baidu_candidates: bool = False,
    coordinate_mode: str = "wgs84",
) -> dict[str, Any]:
    return await _disconnectable_read(
        request, _map_points, west=west, south=south, east=east, north=north, zoom=zoom, grid=grid, include_capture=include_capture, include_display_time=include_display_time, baidu_candidates=baidu_candidates, coordinate_mode=coordinate_mode,
    )


def _map_points(
    db: Any, *, west: float | None = None, south: float | None = None,
    east: float | None = None, north: float | None = None, zoom: int = 3, grid: bool = False,
    include_capture: bool = False, include_display_time: bool = False,
    baidu_candidates: bool = False, coordinate_mode: str = "wgs84",
) -> dict[str, Any]:
    from photo_search.baidu_coordinates import PROCESSOR_VERSION

    bbox = _valid_bbox(west, south, east, north)
    if coordinate_mode == "baidu":
        grid = True
        baidu_candidates = True
    if not 0 <= int(zoom) <= 22:
        raise HTTPException(status_code=422, detail="zoom must be between 0 and 22")
    with db.read_snapshot() as conn:
        where, args, source, derived_revision = _coordinate_scope(db, conn, bbox, coordinate_mode)
        version = _revision(conn)
        total = _exact_total(db, conn, version=(version, derived_revision), source=source, where=where, args=args)
        if total <= MAX_PHOTO_POINTS and not grid:
            trusted = (include_capture or include_display_time) and time_read.rules_version_matches(conn)
            fields = (", CASE WHEN m.time_source IN ('EXIF_ORIGINAL','EXIF_DIGITIZED','VIDEO_CONTAINER') "
                      "AND m.taken_at_sort IS NOT NULL THEN m.taken_at_sort ELSE NULL END"
                      if trusted else ", NULL")
            joined = source + (" LEFT JOIN asset_media_time_facts AS m USING(asset_id)" if trusted else "")
            if baidu_candidates and coordinate_mode != "baidu":
                joined += (" LEFT JOIN asset_geo_baidu_coordinates b ON b.asset_id=a.asset_id"
                           " AND b.geo_fact_id=g.geo_fact_id AND b.input_revision=g.input_revision"
                           " AND b.fact_revision=g.fact_revision AND b.datum='BAIDU_JSAPI_UNVERIFIED'"
                           " AND b.processor_version=?")
            if baidu_candidates:
                fields += ", b.longitude, b.latitude"
            if include_display_time:
                fields += ", m.taken_at_sort, m.time_source" if trusted else ", NULL, NULL"
            rows = conn.execute(
                f"SELECT a.asset_id,g.longitude,g.latitude,a.created_at{fields}, "
                f"{_video_asset_sql()} AS is_video "
                f"FROM {joined} WHERE {where} ORDER BY a.asset_id",
                ([PROCESSOR_VERSION] if baidu_candidates and coordinate_mode != "baidu" else []) + args,
            ).fetchall()
            point_display_times: dict[int, str] = {}
            point_display_sources: dict[int, str] = {}
            point_ids = [int(row[0]) for row in rows]
            point_video = effective_catalog.video_display_context(conn, point_ids) if (include_capture or include_display_time) else {}
            point_capture = {}
            if include_capture or include_display_time:
                for row in rows:
                    asset_id_value = int(row[0])
                    value = point_video[asset_id_value] if asset_id_value in point_video else row[4]
                    point_capture[asset_id_value] = None if value is None else int(value)
            if include_display_time:
                point_effective: dict[int, dict] = {}
                for start in range(0, len(point_ids), effective_catalog.MAX_BATCH_SIZE):
                    point_effective.update(effective_catalog.published_views(
                        conn, point_ids[start:start + effective_catalog.MAX_BATCH_SIZE], video_context=point_video,
                    ))
                sort_index = 7 if baidu_candidates else 5
                needs_creation_time = [
                    int(row[0]) for row in rows
                    if int(row[0]) not in point_effective and int(row[0]) not in point_video
                    and _display_time_value(row[sort_index], row[sort_index + 1], None) is None
                ]
                file_creation_times = _creation_times(conn, needs_creation_time, video_assets=set(point_video))
                for row in rows:
                    asset_id_value = int(row[0])
                    effective = point_effective.get(asset_id_value)
                    if effective is not None:
                        if effective["value"] is not None:
                            point_display_times[asset_id_value] = effective["value"]
                            point_display_sources[asset_id_value] = {"CAPTURE": "capture", "FILE_CREATION": "creation", "FILE_MTIME": "mtime"}[effective["source"]]
                        else:
                            point_display_sources[asset_id_value] = "pending" if effective["state"] == "PENDING" else "unknown"
                        continue
                    if asset_id_value in point_video:
                        key = point_video[asset_id_value]
                        display_time = time_contract.normalize_bound(key) if key is not None else None
                        if display_time is None:
                            point_display_sources[asset_id_value] = "pending"
                    else:
                        display_time = _display_time_value(
                            row[sort_index], row[sort_index + 1], file_creation_times.get(asset_id_value)
                        )
                    if display_time:
                        point_display_times[asset_id_value] = display_time
                        point_display_sources[asset_id_value] = (
                            "capture" if _display_time_value(row[sort_index], row[sort_index + 1], None) else "creation"
                        )
            features = [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [float(r[1]), float(r[2])]},
                    "properties": {
                        "asset_id": int(r[0]), "cover_asset_id": int(r[0]),
                        "created_sort": int(r[3]),
                        **({"cover_video_asset_id": int(r[0])} if bool(r[-1]) else {}),
                        **({"baidu_candidate": [float(r[4]), float(r[5])]} if baidu_candidates and r[4] is not None else {}),
                        **({"capture_sort": point_capture[int(r[0])],
                            "capture_time": (None if point_capture[int(r[0])] is None else
                                             time_contract.normalize_bound(point_capture[int(r[0])]))}
                           if include_capture or include_display_time else {}),
                        **({"display_time": point_display_times.get(int(r[0])),
                            "display_time_source": point_display_sources[int(r[0])]}
                           if int(r[0]) in point_display_sources else {}),
                    },
                }
                for r in rows
            ]
            response = {"type": "FeatureCollection", "features": features, "mode": "photos",
                        "total": total, "member_version": version}
            if coordinate_mode == "baidu":
                response.update(baidu_coordinate_revision=derived_revision, coordinate_mode=coordinate_mode)
            if include_capture or include_display_time:
                revision_row = conn.execute("SELECT revision FROM catalog_filter_revision WHERE revision_id=1").fetchone()
                response["catalog_filter_revision"] = int(revision_row[0]) if revision_row else 0
                response["time_rules_version"] = time_read.rules_version(conn)
            return response
        # Forced Baidu grids are anchored to the world, not the moving viewport.
        # The legacy grid keeps its existing viewport-relative contract.
        # Baidu thumbnail markers render at 40 CSS pixels. Coarser world cells
        # reduce overlap while their membership stays tied to the returned level.
        level = max(1 if grid else 0, min(20, int(zoom) + (0 if grid else 2)))
        xexpr, xargs, yexpr, yargs = (
            _world_grid_expression(level) if grid else _grid_expression(bbox, level)
        )
        candidate_fields = ""
        candidate_args: list[Any] = []
        if baidu_candidates:
            if coordinate_mode != "baidu":
                source += (" LEFT JOIN asset_geo_baidu_coordinates b ON b.asset_id=a.asset_id"
                       " AND b.geo_fact_id=g.geo_fact_id AND b.input_revision=g.input_revision"
                       " AND b.fact_revision=g.fact_revision AND b.datum='BAIDU_JSAPI_UNVERIFIED'"
                       " AND b.processor_version=?")
            if coordinate_mode != "baidu":
                candidate_args.append(PROCESSOR_VERSION)
            candidate_fields = (", COUNT(b.asset_id), COALESCE(SUM(b.longitude),0), "
                                "COALESCE(SUM(CASE WHEN b.longitude < 0 THEN b.longitude+360 "
                                "ELSE b.longitude END),0), MIN(b.longitude), MAX(b.longitude), "
                                "COALESCE(SUM(b.latitude),0)")
        rows, level = _bounded_grid(conn.execute(
            f"SELECT ({xexpr}) gx, ({yexpr}) gy, COUNT(*) n, MIN(g.longitude),MAX(g.longitude),MIN(g.latitude),MAX(g.latitude),MIN(a.asset_id),SUM(g.longitude),SUM(g.latitude){candidate_fields} FROM {source} WHERE {where} GROUP BY gx,gy ORDER BY gx,gy",
            [*xargs, *yargs, *candidate_args, *args],
        ), level)
        cover_ids = [int(row[7]) for row in rows]
        video_cover_ids: set[int] = set()
        if cover_ids:
            marks = ",".join("?" for _ in cover_ids)
            video_cover_ids = {
                int(row[0]) for row in conn.execute(
                    f"SELECT a.asset_id FROM assets a WHERE a.asset_id IN ({marks}) AND {_video_asset_sql()}", cover_ids,
                )
            }
        features = [
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [
                        float(r[8]) / int(r[2]) if grid else _grid_center_longitude(float(r[3]), float(r[4]), bbox),
                        float(r[9]) / int(r[2]) if grid else (float(r[5]) + float(r[6])) / 2,
                    ],
                },
                "properties": {
                    "cell_id": f"{'w:' if grid else ''}{int(r[0])}:{int(r[1])}",
                    **({"baidu_candidate": [((float(r[12] if r[14] - r[13] > 180 else r[11])
                                              / int(r[2]) + 180) % 360) - 180,
                                             float(r[15]) / int(r[2])]}
                       if baidu_candidates and int(r[10]) == int(r[2]) else {}),
                    "asset_count": int(r[2]),
                    "cover_asset_id": int(r[7]),
                    **({"cover_video_asset_id": int(r[7])} if int(r[7]) in video_cover_ids else {}),
                    "cell_bounds": {
                        "west": float(r[3]),
                        "east": float(r[4]),
                        "south": float(r[5]),
                        "north": float(r[6]),
                    },
                    "grid_zoom": level,
                    **({"asset_id": int(r[7])} if grid and int(r[2]) == 1 else {}),
                },
            }
            for r in rows
        ]
        return {
            "type": "FeatureCollection",
            "features": features,
            "mode": "grid",
            "total": total,
            "grid_zoom": level,
            "member_version": version,
            **({"baidu_coordinate_revision": derived_revision, "coordinate_mode": coordinate_mode} if coordinate_mode == "baidu" else {}),
        }
