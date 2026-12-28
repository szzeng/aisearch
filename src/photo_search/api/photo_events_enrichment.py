"""Bounded live projections for event display; never persisted in event cache."""
from __future__ import annotations

import json
from typing import Any

from photo_search.catalog.video import media_location_sql
from photo_search.persons.members import MEMBER_PREDICATE


def covers(connection: Any, events: list[dict[str, Any]]) -> None:
    """Prefer a favorite among at most three existing representatives per event."""
    choices = []
    for event in events:
        preview = event['preview']
        choices.append(list(dict.fromkeys((preview[0], preview[len(preview) // 2], preview[-1]))))
    ids = sorted({item for group in choices for item in group})
    favorites: set[int] = set()
    for offset in range(0, len(ids), 900):
        chunk = ids[offset:offset + 900]
        marks = ','.join('?' for _ in chunk)
        favorites.update(int(row[0]) for row in connection.execute(
            f'SELECT asset_id FROM asset_favorites WHERE asset_id IN ({marks})', chunk))
    for event, candidates in zip(events, choices, strict=True):
        event['cover_asset_id'] = next((item for item in candidates if item in favorites), event['preview'][0])


def cover_key(event: dict[str, Any]) -> str:
    """Human cover choice follows the exact civil interval, independent of scan revision."""
    return f"photo_event_cover_v1:{event.get('origin_start', event['start'])}:{event.get('origin_end', event['end'])}"


def manual_covers(connection: Any, events: list[dict[str, Any]]) -> None:
    if not events:
        return
    def keys_for(event: dict[str, Any]) -> list[str]:
        return [cover_key(event)]

    keys = list(dict.fromkeys(key for event in events for key in keys_for(event)))
    saved: dict[str, tuple[int, str]] = {}
    for offset in range(0, len(keys), 900):
        chunk = keys[offset:offset + 900]
        marks = ','.join('?' for _ in chunk)
        for row in connection.execute(f'SELECT key,value FROM metadata WHERE key IN ({marks})', chunk):
            try:
                value = json.loads(row['value'])
                if (not isinstance(value, list) or len(value) != 2 or type(value[0]) is not int
                        or not 0 < value[0] <= 2**63 - 1 or not isinstance(value[1], str)
                        or len(value[1]) != 64 or any(char not in '0123456789abcdef' for char in value[1])):
                    continue
                saved[str(row['key'])] = (value[0], value[1])
            except (ValueError, TypeError):
                continue
    ids = sorted({asset for asset, _sha in saved.values()})
    eligible: dict[int, tuple[str, int]] = {}
    image = media_location_sql('loc')
    for offset in range(0, len(ids), 900):
        chunk = ids[offset:offset + 900]
        marks = ','.join('?' for _ in chunk)
        sql = (f"SELECT a.asset_id,a.sha256,e.effective_time_sort FROM assets a "
               f"JOIN asset_effective_times e ON e.asset_id=a.asset_id "
               f"WHERE a.asset_id IN ({marks}) AND a.state='ACTIVE' AND e.effective_time_source='CAPTURE' "
               "AND EXISTS (SELECT 1 FROM file_locations loc INDEXED BY idx_file_locations_present_asset "
               "WHERE loc.asset_id=a.asset_id AND loc.availability='PRESENT' AND " + image + ")")
        for row in connection.execute(sql, chunk):
            eligible[int(row['asset_id'])] = (str(row['sha256']), int(row['effective_time_sort']))
    for event in events:
        record = next((saved[key] for key in keys_for(event) if key in saved), None)
        if record is None:
            continue
        current = eligible.get(record[0])
        if current and current[0] == record[1] and event['start'] <= current[1] < event['end']:
            event['cover_asset_id'] = record[0]
            event['manual_cover'] = True


def people(connection: Any, event: dict[str, Any], *, include_details: bool = False) -> list[Any]:
    """Find effective people in this bounded page of event assets."""
    ids = event['preview']
    if not ids:
        return []
    marks = ','.join('?' for _ in ids)
    sql = f"""WITH RECURSIVE members(asset_id, person_id, sample_face) AS (
        SELECT f.asset_id, l.person_id, MIN(f.face_id) FROM faces AS f INDEXED BY idx_faces_asset
        JOIN assets AS a ON a.asset_id=f.asset_id AND a.state='ACTIVE' AND a.sha256=f.input_revision
        JOIN face_person_links AS l ON l.face_id=f.face_id
        WHERE f.asset_id IN ({marks}) AND {MEMBER_PREDICATE}
        GROUP BY f.asset_id, l.person_id
    ), canonical(asset_id, person_id, sample_face, depth, path) AS (
        SELECT asset_id, person_id, sample_face, 0, printf('/%d/', person_id) FROM members
        UNION ALL
        SELECT c.asset_id, p.merged_into, c.sample_face, c.depth+1, c.path || printf('%d/',p.merged_into)
        FROM canonical c JOIN persons p ON p.person_id=c.person_id
        WHERE p.merged_into IS NOT NULL
        AND instr(c.path, printf('/%d/',p.merged_into)) = 0
    )
    SELECT p.name, p.person_id, MIN(c.sample_face) AS sample_face, COUNT(DISTINCT c.asset_id) AS photo_count
    FROM canonical c CROSS JOIN persons p ON p.person_id=c.person_id
    WHERE p.merged_into IS NULL
      AND NOT EXISTS (SELECT 1 FROM person_hidden h WHERE h.person_id=p.person_id AND h.ignore_state='EXCLUDED')
    GROUP BY p.person_id, p.name
    ORDER BY photo_count DESC, p.person_id ASC"""
    rows = list(connection.execute(sql, ids))
    if not include_details:
        return [str(row['name'] or '未命名人物') for row in rows]
    if not rows:
        return []
    person_ids = [int(row['person_id']) for row in rows]
    valid: dict[int, str] = {}
    for offset in range(0, len(person_ids), 400):
        chunk = person_ids[offset:offset + 400]
        slots = ','.join('?' for _ in chunk)
        avatars = connection.execute(
            f"SELECT p.person_id,f.face_id FROM persons p "
            "JOIN faces f ON f.face_id=p.avatar_face_id "
            "JOIN assets a ON a.asset_id=f.asset_id AND a.state='ACTIVE' AND a.sha256=f.input_revision "
            "JOIN face_person_links l ON l.face_id=f.face_id AND l.person_id=p.person_id "
            f"WHERE p.person_id IN ({slots}) AND p.merged_into IS NULL AND " + MEMBER_PREDICATE,
            chunk,
        )
        valid.update({int(row['person_id']): str(row['face_id']) for row in avatars})
    return [{'person_id': int(row['person_id']), 'name': str(row['name'] or '未命名人物'),
             'thumbnail_url': '/api/v1/faces/' + valid.get(int(row['person_id']), str(row['sample_face'])) + '/thumbnail'}
            for row in rows]
