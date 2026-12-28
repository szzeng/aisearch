"""Persistent, workspace-local user decisions for exact event ranges."""
from __future__ import annotations

import json
import re
from typing import Any

from photo_search.api.errors import ApiError
from photo_search.taken_time import contract

PREFIX = 'photo_event_ignored_v1:'
KEPT_PREFIX = 'photo_event_kept_v1:'
_ID = re.compile(r'^(0|[1-9][0-9]{0,14}):(0|[1-9][0-9]{0,14})$')


def ignore_id(event: dict[str, Any]) -> str:
    return f"{event.get('origin_start', event['start'])}:{event.get('origin_end', event['end'])}"


def identities(event: dict[str, Any]) -> set[str]:
    return {ignore_id(event)}


def key_for_id(value: str) -> str:
    match = _ID.fullmatch(value) if isinstance(value, str) else None
    if not match or not 0 <= int(match[1]) < int(match[2]) <= contract.MAX_SORT_KEY + 1:
        raise ApiError('PHOTO_EVENTS_INVALID', '忽略事件标识无效', status=422)
    return PREFIX + value



def kept_key(value: str) -> str:
    key_for_id(value)
    return KEPT_PREFIX + value


def decisions(connection: Any) -> tuple[set[str], set[str]]:
    """Read both kinds of human decision with one indexed metadata query."""
    rows = connection.execute(
        'SELECT key FROM metadata WHERE (key>=? AND key<?) OR (key>=? AND key<?)',
        (PREFIX, PREFIX + '\uffff', KEPT_PREFIX, KEPT_PREFIX + '\uffff'))
    hidden, kept = set(), set()
    for row in rows:
        key = str(row[0])
        if key.startswith(PREFIX):
            hidden.add(key[len(PREFIX):])
        elif key.startswith(KEPT_PREFIX):
            kept.add(key[len(KEPT_PREFIX):])
    return hidden, kept

def ignored_keys(connection: Any, events: list[dict[str, Any]]) -> set[str]:
    keys = list(dict.fromkeys(PREFIX + ignore_id(event) for event in events))
    found: set[str] = set()
    for offset in range(0, len(keys), 900):
        chunk = keys[offset:offset + 900]
        marks = ','.join('?' for _ in chunk)
        found.update(str(row[0]) for row in connection.execute(
            f'SELECT key FROM metadata WHERE key IN ({marks})', chunk))
    return found


def is_ignored(connection: Any, event: dict[str, Any]) -> bool:
    return any(connection.execute('SELECT 1 FROM metadata WHERE key=?',
                                  (PREFIX + identity,)).fetchone() is not None
               for identity in identities(event))


def snapshot(event: dict[str, Any]) -> str:
    fields = ('kind', 'start', 'end', 'count', 'preview')
    result = {field: event[field] for field in fields}
    if 'origin_start' in event and 'origin_end' in event:
        result.update(origin_start=event['origin_start'], origin_end=event['origin_end'])
    return json.dumps(result, ensure_ascii=False, separators=(',', ':'))


def page(connection: Any, cursor: str | None) -> dict[str, Any]:
    after = key_for_id(cursor) if cursor is not None else PREFIX
    rows = connection.execute('SELECT key,value FROM metadata WHERE key>? AND key<? ORDER BY key LIMIT 51',
                              (after, PREFIX + '\uffff')).fetchall()
    items = [_decode(row) for row in rows[:50]]
    return {'events': items, 'next_cursor': str(rows[49]['key'])[len(PREFIX):] if len(rows) > 50 else None}


def _decode(row: Any) -> dict[str, Any]:
    try:
        identity = str(row['key'])[len(PREFIX):]
        key_for_id(identity)
        value = json.loads(row['value'])
        if (not isinstance(value, dict) or set(value) not in ({'kind', 'start', 'end', 'count', 'preview'},
                {'kind', 'start', 'end', 'count', 'preview', 'origin_start', 'origin_end'})
                or value['kind'] not in {'activity', 'multiday', 'travel'}
                or type(value['start']) is not int or type(value['end']) is not int
                or ('origin_start' in value and (value['kind'] != 'travel'
                    or type(value['origin_start']) is not int or type(value['origin_end']) is not int
                    or not value['origin_start'] <= value['start'] < value['end'] <= value['origin_end']))
                or ignore_id(value) != identity or type(value['count']) is not int or value['count'] <= 0
                or not isinstance(value['preview'], list) or not 1 <= len(value['preview']) <= 24
                or any(type(item) is not int or not 0 < item <= 2**63 - 1 for item in value['preview'])):
            raise ValueError('invalid ignored event')
        start = contract.normalize_bound(value['start'])
        end = contract.normalize_bound(value['end'] - 1)
        return {**value, 'ignore_id': identity, 'start_date': start[:10], 'end_date': end[:10],
                      'start_civil': start, 'end_civil': end}
    except (ValueError, TypeError, KeyError, OverflowError) as error:
        raise ApiError('PHOTO_EVENTS_IGNORED_INVALID', '已忽略事件数据无法读取，请保留数据并检查', status=500) from error


def get(connection: Any, identity: str) -> dict[str, Any] | None:
    row = connection.execute('SELECT key,value FROM metadata WHERE key=?', (key_for_id(identity),)).fetchone()
    return _decode(row) if row is not None else None
