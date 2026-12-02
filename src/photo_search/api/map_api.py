"""Bounded, read-only map membership and point queries (P4-PLACE-MAP-A)."""

from __future__ import annotations

import base64
import json
import math
from collections.abc import Iterable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from photo_search.api.catalog_reads import map_count_cache, run_catalog_read
from photo_search.api.routes import service_of
from photo_search.taken_time import read as time_read

router = APIRouter(prefix="/api/v1/map", tags=["map"])
MAX_PHOTO_POINTS = 5000
MAX_GRID_CELLS = 1000
ASSET_PAGE_PROBE_SIZE = 4096


def _provider_config(request: Request):
    from photo_search.map_provider_config import MapProviderConfigError, read

    try:
        return read(request.app.state.api.settings.data_root), None
    except MapProviderConfigError:
        return None, "CONFIG_UNREADABLE"


def _private_response(body: dict[str, Any]) -> JSONResponse:
    return JSONResponse(body, headers={"Cache-Control": "no-store, private"})


@router.get("/provider-settings")
async def provider_settings(request: Request) -> JSONResponse:
    config, error = _provider_config(request)
    if error:
        return _private_response({"configured": False, "provider": "tianditu", "default_layer": "vector", "status": error})
    return _private_response({"configured": bool(config["key"]), "provider": "tianditu",
                              "default_layer": config["default_layer"],
                              "status": "CONFIGURED" if config["key"] else "NOT_CONFIGURED"})


@router.get("/provider-runtime")
async def provider_runtime(request: Request) -> JSONResponse:
    config, error = _provider_config(request)
    if error:
        return _private_response({"status": error})
    if not config["key"]:
        return _private_response({"status": "NOT_CONFIGURED", "provider": "tianditu",
                                  "default_layer": config["default_layer"]})
    return _private_response({"status": "CONFIGURED", "provider": "tianditu", "key": config["key"],
                              "default_layer": config["default_layer"]})


@router.put("/provider-settings")
async def update_provider_settings(request: Request) -> JSONResponse:
    from photo_search.map_provider_config import MapProviderConfigError, write

    try:
        body = await request.json()
        if not isinstance(body, dict) or set(body) - {"key", "default_layer"} or not body:
            raise MapProviderConfigError("invalid settings fields")
        key = body.get("key")
        if "key" in body and (not isinstance(key, str) or not key):
            raise MapProviderConfigError("empty Key cannot replace a saved Key")
        layer = body.get("default_layer")
        config = write(request.app.state.api.settings.data_root, key=key,
                       default_layer=layer if layer is not None else None)
    except MapProviderConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        # Do not echo request values or filesystem details; the Key is sensitive.
        raise HTTPException(status_code=500, detail="map settings could not be saved") from exc
    return _private_response({"configured": bool(config["key"]), "provider": "tianditu",
                              "default_layer": config["default_layer"],
                              "status": "CONFIGURED" if config["key"] else "NOT_CONFIGURED"})


@router.delete("/provider-settings/key")
async def clear_provider_key(request: Request) -> JSONResponse:
    from photo_search.map_provider_config import MapProviderConfigError, write

    try:
        config = write(request.app.state.api.settings.data_root, clear_key=True)
    except MapProviderConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="map settings could not be saved") from exc
    return _private_response({"configured": False, "provider": "tianditu",
                              "default_layer": config["default_layer"], "status": "NOT_CONFIGURED"})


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
    parts = [
        "g.status='VALID'",
        "g.datum_status IN ('WGS84','ASSUMED_WGS84')",
        "g.latitude IS NOT NULL",
        "g.longitude IS NOT NULL",
        "g.input_revision=a.sha256",
        "a.state='ACTIVE'",
        "EXISTS (SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id AND l.availability='PRESENT')",
    ]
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
    if bbox is None:
        return "assets a JOIN asset_geo_facts AS g INDEXED BY idx_asset_geo_facts_status USING(asset_id)"
    return "assets a JOIN asset_geo_facts AS g USING(asset_id)"


def _exact_total(db: Any, connection: Any, *, version: int, source: str,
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
                   total: int, before: int, size: int) -> list[Any]:
    """Seek dense viewports without sorting every matching GPS row.

    Probe only the next bounded window of raw asset IDs. If it contains a full
    page, these are necessarily the globally first matches. Otherwise use the
    spatial plan, so a sparse viewport cannot cause an unbounded ID scan.
    """
    if total == 0:
        return []
    columns = "a.asset_id,a.created_at,g.latitude,g.longitude"
    if total > MAX_PHOTO_POINTS:
        floor = conn.execute(
            "SELECT MIN(asset_id) FROM (SELECT asset_id FROM assets "
            "WHERE asset_id<? ORDER BY asset_id DESC LIMIT ?)",
            (before, ASSET_PAGE_PROBE_SIZE),
        ).fetchone()[0]
        if floor is None:
            return []
        rows = conn.execute(
            f"SELECT {columns} FROM assets a CROSS JOIN asset_geo_facts g USING(asset_id) "
            f"WHERE {where} AND a.asset_id<? AND a.asset_id>=? "
            "ORDER BY a.asset_id DESC LIMIT ?", [*args, before, floor, size],
        ).fetchall()
        if len(rows) == size:
            return rows
    return conn.execute(
        f"SELECT {columns} FROM {source} WHERE {where} AND a.asset_id<? "
        "ORDER BY a.asset_id DESC LIMIT ?", [*args, before, size],
    ).fetchall()


@router.get("/summary")
async def map_summary(request: Request) -> dict[str, Any]:
    return await run_catalog_read(_read(request), _map_summary)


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
    asset_id: int | None = None,
    cell_id: str | None = None,
    grid_zoom: int | None = None,
    order: str = "asset_id_desc",
) -> dict[str, Any]:
    return await run_catalog_read(
        _read(request), _map_assets, west=west, south=south, east=east, north=north,
        limit=limit, cursor=cursor, asset_id=asset_id, cell_id=cell_id,
        grid_zoom=grid_zoom, order=order,
    )


def _map_assets(
    db: Any, *, west: float | None = None, south: float | None = None,
    east: float | None = None, north: float | None = None, limit: int = 48,
    cursor: str | None = None, asset_id: int | None = None, cell_id: str | None = None,
    grid_zoom: int | None = None, order: str = "asset_id_desc",
) -> dict[str, Any]:
    if order not in {"asset_id_desc", "capture_time_desc"}:
        raise HTTPException(status_code=422, detail="unsupported map asset order")
    if order == "capture_time_desc" and (asset_id is not None or cell_id is not None):
        raise HTTPException(
            status_code=422,
            detail="capture-time browsing is available for the complete viewport only",
        )
    bbox = _valid_bbox(west, south, east, north)
    explicit_world = (west, south, east, north) == (-180.0, -90.0, 180.0, 90.0)
    size = max(1, min(100, int(limit)))
    with db.read_snapshot() as conn:
        where, args = _where(bbox)
        source = _from_sql(bbox)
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
        version = _revision(conn)
        catalog_revision_row = conn.execute(
            "SELECT revision FROM catalog_filter_revision WHERE revision_id=1"
        ).fetchone()
        catalog_revision = int(catalog_revision_row[0]) if catalog_revision_row else 0
        time_rules_version = time_read.rules_version(conn)
        fingerprint = json.dumps(
            [bbox, asset_id, cell_id, grid_zoom, size, version]
            if order == "asset_id_desc"
            else [bbox, asset_id, cell_id, grid_zoom, size, version, order,
                  catalog_revision, time_rules_version],
            separators=(",", ":"),
        )
        after = 0
        after_bucket = 1
        after_time: int | None = None
        if cursor:
            try:
                token = json.loads(base64.urlsafe_b64decode(cursor + "=="))
                if token["q"] != fingerprint or int(token["v"]) != version:
                    raise ValueError("stale cursor")
                if order == "capture_time_desc":
                    if (int(token["cv"]) != catalog_revision
                            or token.get("tr") != time_rules_version):
                        raise ValueError("stale capture-time cursor")
                    after_bucket = int(token["b"])
                    after_time = None if token["t"] is None else int(token["t"])
                    after = int(token["a"])
                else:
                    after = int(token["a"])
            except Exception as exc:
                raise HTTPException(
                    status_code=422, detail="invalid or expired map cursor"
                ) from exc
        total = _exact_total(db, conn, version=version, source=source, where=where, args=args)
        if order == "capture_time_desc":
            trusted_time = time_read.rules_version_matches(conn)
            source_with_time = source + " LEFT JOIN asset_metadata AS m USING(asset_id)"
            bucket_sql = (
                "CASE WHEN m.time_source IN ('EXIF_ORIGINAL','EXIF_DIGITIZED') "
                "AND m.taken_at_sort IS NOT NULL THEN 0 ELSE 1 END"
                if trusted_time else "1"
            )
            sort_key_sql = "m.taken_at_sort" if trusted_time else "NULL"
            time_where = where
            time_args = list(args)
            if cursor:
                if after_bucket == 0 and after_time is not None:
                    time_where += (
                        f" AND ({bucket_sql}>0 OR ({bucket_sql}=0 AND "
                        f"({sort_key_sql}<? OR ({sort_key_sql}=? AND a.asset_id<?))))"
                    )
                    time_args.extend([after_time, after_time, after])
                else:
                    time_where += f" AND {bucket_sql}=1 AND a.asset_id<?"
                    time_args.append(after)
            rows = conn.execute(
                f"SELECT a.asset_id,a.created_at,g.latitude,g.longitude,{bucket_sql} AS time_bucket,{sort_key_sql} AS time_sort FROM {source_with_time} WHERE {time_where} ORDER BY time_bucket ASC,time_sort DESC,a.asset_id DESC LIMIT ?",
                [*time_args, size + 1],
            ).fetchall()
        else:
            rows = _asset_id_page(
                conn, source=source, where=where, args=args, total=total,
                before=after or 9223372036854775807, size=size + 1,
            )
        has_more = len(rows) > size
        rows = rows[:size]
        assets = [
            {
                "asset_id": int(r[0]),
                "thumbnail": f"/api/v1/assets/{int(r[0])}/thumbnail",
                "detail": f"/#/asset/{int(r[0])}",
                "latitude": float(r[2]),
                "longitude": float(r[3]),
                **(
                    {"time_order": "capture_time_desc",
                     "capture_time": time_read.asset_view(conn, int(r[0]))}
                    if order == "capture_time_desc" else {}
                ),
            }
            for r in rows
        ]
        next_cursor = None
        if has_more and rows:
            token_body = {"q": fingerprint, "v": version, "a": int(rows[-1][0])}
            if order == "capture_time_desc":
                token_body.update({
                    "cv": catalog_revision,
                    "tr": time_rules_version,
                    "b": int(rows[-1][4]),
                    "t": None if rows[-1][5] is None else int(rows[-1][5]),
                })
            next_cursor = base64.urlsafe_b64encode(
                json.dumps(token_body, separators=(",", ":")).encode()
            ).decode().rstrip("=")
        return {
            "assets": assets,
            "total": int(total),
            "next_cursor": next_cursor,
            "member_version": version,
            **(
                {"order": order, "catalog_filter_revision": catalog_revision,
                 "candidate_scope": "complete_current_viewport"}
                if order == "capture_time_desc" else {}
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
) -> dict[str, Any]:
    return await run_catalog_read(
        _read(request), _map_points, west=west, south=south, east=east, north=north, zoom=zoom, grid=grid,
    )


def _map_points(
    db: Any, *, west: float | None = None, south: float | None = None,
    east: float | None = None, north: float | None = None, zoom: int = 3, grid: bool = False,
) -> dict[str, Any]:
    bbox = _valid_bbox(west, south, east, north)
    if not 0 <= int(zoom) <= 22:
        raise HTTPException(status_code=422, detail="zoom must be between 0 and 22")
    with db.read_snapshot() as conn:
        where, args = _where(bbox)
        source = _from_sql(bbox)
        version = _revision(conn)
        total = _exact_total(db, conn, version=version, source=source, where=where, args=args)
        if total <= MAX_PHOTO_POINTS and not grid:
            rows = conn.execute(
                f"SELECT a.asset_id,g.longitude,g.latitude FROM {source} WHERE {where} ORDER BY a.asset_id",
                args,
            ).fetchall()
            features = [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [float(r[1]), float(r[2])]},
                    "properties": {"asset_id": int(r[0]), "cover_asset_id": int(r[0])},
                }
                for r in rows
            ]
            return {
                "type": "FeatureCollection",
                "features": features,
                "mode": "photos",
                "total": total,
                "member_version": version,
            }
        # Forced Baidu grids are anchored to the world, not the moving viewport.
        # The legacy grid keeps its existing viewport-relative contract.
        # Thumbnail markers are 48 CSS pixels wide; use coarser world cells so
        # nearby markers are more likely to cluster before they overlap.
        level = max(0, min(20, int(zoom) + (1 if grid else 2)))
        xexpr, xargs, yexpr, yargs = (
            _world_grid_expression(level) if grid else _grid_expression(bbox, level)
        )
        rows, level = _bounded_grid(conn.execute(
            f"SELECT ({xexpr}) gx, ({yexpr}) gy, COUNT(*) n, MIN(g.longitude),MAX(g.longitude),MIN(g.latitude),MAX(g.latitude),MIN(a.asset_id),SUM(g.longitude),SUM(g.latitude) FROM {source} WHERE {where} GROUP BY gx,gy ORDER BY gx,gy",
            [*xargs, *yargs, *args],
        ), level)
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
                    "asset_count": int(r[2]),
                    "cover_asset_id": int(r[7]),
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
        }
