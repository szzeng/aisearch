"""Conservative home-base evidence derived from existing daily GPS buckets."""
from __future__ import annotations

import json
import math
from typing import Any

from photo_search.api.photo_events_rules import distance_km

MIN_GPS = 4
MIN_BUCKETS = 2
MIN_COVERAGE = 0.60
SETTING_KEY = 'photo_events_home_base_v1'


def _point(value: Any) -> bool:
    return (isinstance(value, (list, tuple)) and len(value) == 2
            and all(type(item) in (int, float) for item in value)
            and -90 <= value[0] <= 90 and -180 <= value[1] <= 180
            and all(math.isfinite(item) for item in value))


def day_location(day: dict[str, Any], home: list[float], radius_km: float) -> str:
    """Classify only when all GPS bucket bounds and coverage are reliable."""
    if (not _point(home) or type(radius_km) not in (int, float)
            or not 5 <= radius_km <= 50 or not math.isfinite(radius_km)):
        raise ValueError('invalid home base')
    count, gps_count, buckets = day.get('count'), day.get('gps_count'), day.get('gps_buckets')
    if (type(count) is not int or count <= 0 or type(gps_count) is not int
            or gps_count < MIN_GPS or gps_count > count or gps_count / count < MIN_COVERAGE
            or not isinstance(buckets, dict) or not MIN_BUCKETS <= len(buckets) <= 144):
        return 'UNKNOWN'
    positions: set[str] = set()
    total = 0
    for key, bucket in buckets.items():
        if (not isinstance(key, str) or len(key) > 3 or not key.isascii() or not key.isdecimal()
                or str(int(key)) != key or not 0 <= int(key) < 144):
            return 'UNKNOWN'
        if (not isinstance(bucket, (list, tuple)) or len(bucket) != 3
                or type(bucket[0]) is not int or bucket[0] <= 0
                or not _point(bucket[1]) or not _point(bucket[2])):
            return 'UNKNOWN'
        total += bucket[0]
        d = distance_km(home, bucket[1])
        spread = distance_km(bucket[1], bucket[2])
        if d + spread <= radius_km:
            positions.add('HOME')
        elif max(0.0, d - spread) > radius_km:
            positions.add('AWAY')
        else:
            return 'UNKNOWN'
    if total != gps_count:
        return 'UNKNOWN'
    return 'MIXED' if len(positions) == 2 else next(iter(positions))


def retained_days(days: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Trim consecutive confirmed home days, retaining uncertain/mixed days.

    The caller must first establish that the untrimmed group qualifies as travel.
    The order of the input, whether ascending or descending, is preserved.
    """
    if len(days) > 14:
        raise ValueError('too many event days')
    if any(day.get('location') not in {'HOME', 'AWAY', 'MIXED', 'UNKNOWN'} for day in days):
        raise ValueError('invalid location evidence')
    left, right = 0, len(days)
    while left < right and days[left]['location'] == 'HOME':
        left += 1
    while right > left and days[right - 1]['location'] == 'HOME':
        right -= 1
    return days[left:right]


def read_setting(connection: Any) -> dict[str, Any]:
    row = connection.execute('SELECT value FROM metadata WHERE key=?', (SETTING_KEY,)).fetchone()
    if row is None:
        return {'enabled': False, 'latitude': None, 'longitude': None, 'radius_km': 20, 'revision': 0}
    try:
        setting = json.loads(row[0])
        if (not isinstance(setting, dict) or set(setting) != {'enabled', 'latitude', 'longitude', 'radius_km', 'revision'}
                or type(setting['enabled']) is not bool or type(setting['revision']) is not int
                or setting['revision'] < 0 or type(setting['radius_km']) is not int
                or not 5 <= setting['radius_km'] <= 50
                or (setting['enabled'] and not _point([setting['latitude'], setting['longitude']]))
                or (not setting['enabled'] and (setting['latitude'] is not None or setting['longitude'] is not None))):
            raise ValueError('invalid setting')
        return setting
    except (ValueError, TypeError, KeyError) as error:
        raise ValueError('invalid home base setting') from error


def get_setting(catalog: Any) -> dict[str, Any]:
    with catalog.read_snapshot() as connection:
        return read_setting(connection)


def update_setting(catalog: Any, *, asset_id: int | None = None,
                   radius_km: int | None = None, clear: bool = False) -> dict[str, Any]:
    from photo_search.api.errors import ApiError

    if (type(clear) is not bool or (asset_id is not None and (type(asset_id) is not int or not 1 <= asset_id <= 2**63 - 1))
            or (radius_km is not None and (type(radius_km) is not int or not 5 <= radius_km <= 50))
            or (clear and (asset_id is not None or radius_km is not None))):
        raise ApiError('PHOTO_EVENTS_INVALID', '常住地设置无效', status=422)
    with catalog.write() as connection:
        setting = read_setting(connection)
        previous = setting.copy()
        if clear:
            setting.update(enabled=False, latitude=None, longitude=None)
        else:
            if asset_id is not None:
                row = connection.execute(
                    "SELECT CASE WHEN v.asset_id IS NOT NULL THEN CASE WHEN v.geo_status='VALID' AND v.datum_status='ASSUMED_WGS84' THEN v.latitude END ELSE g.latitude END, "
                    "CASE WHEN v.asset_id IS NOT NULL THEN CASE WHEN v.geo_status='VALID' AND v.datum_status='ASSUMED_WGS84' THEN v.longitude END ELSE g.longitude END "
                    "FROM assets a LEFT JOIN asset_video_metadata v ON v.asset_id=a.asset_id AND v.input_revision=a.sha256 AND v.probe_status IN ('READY','UNSUPPORTED') "
                    "LEFT JOIN asset_geo_facts g ON g.asset_id=a.asset_id AND g.status='VALID' AND g.datum_status IN ('WGS84','ASSUMED_WGS84') AND g.input_revision=a.sha256 "
                    "WHERE a.asset_id=? AND a.state='ACTIVE' AND EXISTS (SELECT 1 FROM file_locations p WHERE p.asset_id=a.asset_id AND p.availability='PRESENT')", (asset_id,)).fetchone()
                if row is None or not _point(list(row)):
                    raise ApiError('PHOTO_EVENTS_INVALID', '照片没有有效的 GPS 坐标', status=422)
                setting.update(enabled=True, latitude=row[0], longitude=row[1])
            if not setting['enabled']:
                raise ApiError('PHOTO_EVENTS_INVALID', '请先选择有 GPS 的照片', status=422)
            if radius_km is not None:
                setting['radius_km'] = radius_km
        if all(setting[key] == previous[key] for key in ('enabled', 'latitude', 'longitude', 'radius_km')):
            return previous
        setting['revision'] += 1
        connection.execute('INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                           (SETTING_KEY, json.dumps(setting, separators=(',', ':'), allow_nan=False)))
        return setting
