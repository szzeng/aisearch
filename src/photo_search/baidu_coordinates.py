"""Bounded storage primitives for unverified Baidu-derived coordinate candidates.

The coordinate contract and storage permission remain unverified. The map
uses these candidates only in its explicitly approximate browsing mode.
"""
from __future__ import annotations

import math
from typing import Any

PROCESSOR_VERSION = "baidu-jsapi-convertor-1-to-5-unverified-v1"
MAX_BATCH = 100
_VALID = """g.status='VALID' AND g.datum_status IN ('WGS84','ASSUMED_WGS84')
    AND g.latitude IS NOT NULL AND g.longitude IS NOT NULL
    AND g.input_revision=a.sha256 AND a.state='ACTIVE'
    AND EXISTS (SELECT 1 FROM file_locations l
                WHERE l.asset_id=a.asset_id AND l.availability='PRESENT')"""
_CURRENT = """b.geo_fact_id=g.geo_fact_id AND b.input_revision=g.input_revision
    AND b.fact_revision=g.fact_revision AND b.processor_version=?
    AND b.datum='BAIDU_JSAPI_UNVERIFIED'"""


def progress(catalog: Any) -> dict[str, Any]:
    """Count active GPS members and current candidates in one read snapshot."""
    with catalog.read_snapshot() as conn:
        row = conn.execute(
            f"""SELECT COUNT(*), COALESCE(SUM(CASE WHEN {_CURRENT} THEN 1 ELSE 0 END),0)
                FROM assets a JOIN asset_media_geo_facts g USING(asset_id)
                LEFT JOIN asset_geo_baidu_coordinates b USING(asset_id)
                WHERE {_VALID}""", (PROCESSOR_VERSION,),
        ).fetchone()
        setting = conn.execute("SELECT value FROM metadata WHERE key='baidu_coordinates_auto'").fetchone()
    total, ready = int(row[0]), int(row[1])
    return {"total": total, "ready": ready, "pending": total - ready,
            "automatic": bool(setting and setting[0] == "1")}


def revisions(catalog: Any) -> dict[str, Any]:
    """Read cheap revision signals without scanning GPS members."""
    with catalog.read_snapshot() as conn:
        member = conn.execute("SELECT revision FROM map_member_revision WHERE singleton=1").fetchone()
        derived = conn.execute("SELECT revision FROM baidu_coordinate_revision WHERE singleton=1").fetchone()
        setting = conn.execute("SELECT value FROM metadata WHERE key='baidu_coordinates_auto'").fetchone()
    return {"member": int(member[0]), "derived": int(derived[0]),
            "automatic": bool(setting and setting[0] == "1")}


def set_automatic(catalog: Any, enabled: bool) -> None:
    """Persist the user preference for automatic preparation."""
    if type(enabled) is not bool:
        raise ValueError("invalid automatic setting")
    with catalog.write() as conn:
        conn.execute("INSERT INTO metadata(key,value) VALUES('baidu_coordinates_auto',?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", ("1" if enabled else "0",))


def pending_batch(catalog: Any, *, after_asset_id: int = 0) -> list[dict[str, Any]]:
    """Return at most 100 candidates, with enough identity to reject stale writes."""
    if isinstance(after_asset_id, bool) or not isinstance(after_asset_id, int) or not 0 <= after_asset_id <= 2**63 - 1:
        raise ValueError("invalid cursor")
    with catalog.read_snapshot() as conn:
        rows = conn.execute(
            f"""SELECT a.asset_id, g.geo_fact_id, g.input_revision, g.fact_revision,
                       g.longitude, g.latitude
                FROM assets a JOIN asset_media_geo_facts g USING(asset_id)
                LEFT JOIN asset_geo_baidu_coordinates b USING(asset_id)
                WHERE {_VALID} AND a.asset_id > ? AND NOT COALESCE(({_CURRENT}), 0)
                ORDER BY a.asset_id LIMIT ?""",
            (after_asset_id, PROCESSOR_VERSION, MAX_BATCH),
        ).fetchall()
    return [{"asset_id": int(row[0]), "geo_fact_id": row[1], "input_revision": row[2],
             "fact_revision": int(row[3]), "longitude": float(row[4]),
             "latitude": float(row[5])} for row in rows]


def save_batch(catalog: Any, candidates: list[dict[str, Any]]) -> int:
    """Persist valid candidates after rechecking the entire source identity in the write transaction."""
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= MAX_BATCH:
        raise ValueError("invalid batch size")
    checked = []
    ids = set()
    for item in candidates:
        if not isinstance(item, dict):
            raise ValueError("invalid candidate")
        asset_id, fact_revision = item.get("asset_id"), item.get("fact_revision")
        if (isinstance(asset_id, bool) or not isinstance(asset_id, int) or not 0 < asset_id <= 2**63 - 1
                or isinstance(fact_revision, bool) or not isinstance(fact_revision, int) or not 1 <= fact_revision <= 2**63 - 1
                or asset_id in ids):
            raise ValueError("invalid candidate identity")
        fact_id, input_revision = item.get("geo_fact_id"), item.get("input_revision")
        if (not isinstance(fact_id, str) or not 1 <= len(fact_id) <= 256
                or not isinstance(input_revision, str) or len(input_revision) != 64):
            raise ValueError("invalid candidate identity")
        values = [item.get(k) for k in ("source_longitude", "source_latitude", "longitude", "latitude")]
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not -360 <= v <= 360 for v in values):
            raise ValueError("invalid coordinates")
        if any(not math.isfinite(v) for v in values):
            raise ValueError("invalid coordinates")
        slon, slat, lon, lat = values
        if not (-180 <= slon <= 180 and -90 <= slat <= 90 and -180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError("invalid coordinates")
        ids.add(asset_id)
        checked.append((asset_id, fact_id, input_revision, fact_revision, slon, slat, lon, lat))
    updated = 0
    now = int(catalog.now_ms())
    with catalog.write() as conn:
        for asset_id, fact_id, revision, fact_rev, slon, slat, lon, lat in checked:
            cursor = conn.execute(
                f"""INSERT INTO asset_geo_baidu_coordinates
                    (asset_id, geo_fact_id, input_revision, fact_revision, latitude, longitude,
                     datum, processor_version, updated_at)
                    SELECT a.asset_id, g.geo_fact_id, g.input_revision, g.fact_revision, ?, ?,
                           'BAIDU_JSAPI_UNVERIFIED', ?, ?
                    FROM assets a JOIN asset_media_geo_facts g USING(asset_id)
                    WHERE {_VALID} AND a.asset_id=? AND g.geo_fact_id=? AND g.input_revision=?
                      AND g.fact_revision=? AND g.longitude=? AND g.latitude=?
                    ON CONFLICT(asset_id) DO UPDATE SET geo_fact_id=excluded.geo_fact_id,
                       input_revision=excluded.input_revision, fact_revision=excluded.fact_revision,
                       latitude=excluded.latitude, longitude=excluded.longitude, datum=excluded.datum,
                       processor_version=excluded.processor_version, updated_at=excluded.updated_at
                    WHERE asset_geo_baidu_coordinates.geo_fact_id != excluded.geo_fact_id
                       OR asset_geo_baidu_coordinates.input_revision != excluded.input_revision
                       OR asset_geo_baidu_coordinates.fact_revision != excluded.fact_revision
                       OR asset_geo_baidu_coordinates.processor_version != excluded.processor_version""",
                (lat, lon, PROCESSOR_VERSION, now, asset_id, fact_id, revision, fact_rev, slon, slat),
            )
            updated += cursor.rowcount
    return updated
