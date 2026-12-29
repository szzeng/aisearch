"""On-demand, revision-bound photo-event scanning; no background work."""
from __future__ import annotations

import base64
import copy
import datetime as dt
import hashlib
import json
import math
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from photo_search.api import photo_events_accumulator as accumulator
from photo_search.api import photo_events_ignored as ignored
from photo_search.api import photo_events_routine as routine
from photo_search.api.errors import ApiError
from photo_search.api.photo_events_cache import EventCacheFile, EventTimeNotReady, snapshot_binding
from photo_search.api.photo_events_filter import suppression_reason
from photo_search.api.photo_events_rules import DAY_MS, routine_window
from photo_search.api.photo_events_scan import (
    EventScanBudgetExceeded,
    EventScanInterrupted,
    classify_video_ids,
    has_present_image,
    next_scan_candidate,
    read_location_chunk,
    read_people_page,
    read_scan_batch,
)
from photo_search.taken_time import contract

WINDOW_DAYS = 90


def _travel_places(catalog: Any, data_root: Any, event: dict[str, Any], rows: Any) -> dict[int, dict[str, str]]:
    if event["kind"] != "travel" or not rows:
        return {}
    from photo_search.places.event_locations import card_labels

    return card_labels(catalog, data_root, [item[0] for item in rows])


@contextmanager
def _member_read_budget(connection: sqlite3.Connection):
    previous = int(connection.execute('PRAGMA busy_timeout').fetchone()[0])
    connection.execute('PRAGMA busy_timeout=75')
    try:
        yield
    except EventTimeNotReady as error:
        raise ApiError('PHOTO_EVENTS_TIME_PENDING', '拍摄时间尚未整理完成', status=409) from error
    except EventScanInterrupted as error:
        raise ApiError('PHOTO_EVENTS_CANCELLED', '读取已取消', status=499) from error
    except sqlite3.OperationalError as error:
        if 'busy' in str(error).lower() or 'locked' in str(error).lower():
            raise ApiError('PHOTO_EVENTS_BUSY', '数据库繁忙，请稍后重试', status=503) from error
        raise
    finally:
        connection.execute(f'PRAGMA busy_timeout={previous}')


def _civil(date: dt.date) -> int:
    return contract.civil_key(date.year, date.month, date.day)


def _new_state(today: dt.date) -> dict[str, Any]:
    high_date = today + dt.timedelta(days=1)
    return {'format': 2, 'today': today.isoformat(), 'low': _civil(high_date - dt.timedelta(days=WINDOW_DAYS)),
            'high': _civil(high_date), 'cursor': None, 'fallback': None, 'complete': False,
            'progress': {'checked_assets': 0, 'eligible_photos': 0, 'earlier_unknown': False},
            'accumulator': accumulator.initial_state(), 'routine_windows': {}, 'history_exhausted': None}


def _valid_state(state: Any, today: dt.date) -> bool:
    """Reject malformed derived data without discarding valid progress at midnight."""
    try:
        if not isinstance(state, dict) or state.get('format') != 2:
            return False
        if state.get('history_exhausted') is not None and type(state['history_exhausted']) is not bool:
            return False
        if state.get('history_exhausted') is True and state.get('complete') is not True:
            return False
        anchored_day = dt.date.fromisoformat(state['today'])
        if anchored_day > today:
            return False
        high = _civil(anchored_day + dt.timedelta(days=1))
        low = state['low']
        if type(low) is not int or not 0 <= low < high or state['high'] != high or type(state['complete']) is not bool:
            return False
        def key_ok(key: Any) -> bool:
            return (isinstance(key, list) and len(key) == 2 and all(type(v) is int for v in key)
                    and low <= key[0] < high and 0 < key[1] <= 2**63 - 1)
        def preview_ok(value: Any) -> bool:
            return (isinstance(value, list) and len(value) <= 24
                    and all(type(v) is int and 0 < v <= 2**63 - 1 for v in value)
                    and len(value) == len(set(value)))
        def gps_ok(value: Any) -> bool:
            return (value is None or (isinstance(value, list) and len(value) == 2
                    and all(type(v) in (int, float) and math.isfinite(v) for v in value)
                    and -90 <= value[0] <= 90 and -180 <= value[1] <= 180))
        def buckets_ok(day_number: int, buckets: Any, limit: int) -> bool:
            if not isinstance(buckets, dict) or len(buckets) > limit:
                return False
            for bucket, value in buckets.items():
                if (not isinstance(bucket, str) or not bucket.isdecimal() or str(int(bucket)) != bucket
                        or not 0 <= int(bucket) < limit or not isinstance(value, list) or len(value) != 4
                        or any(type(v) is not int for v in value) or value[0] <= 0
                        or not day_number * 86_400_000 <= value[1] <= value[2] < (day_number + 1) * 86_400_000
                        or (value[1] % 86_400_000) // 600_000 != int(bucket)
                        or (value[2] % 86_400_000) // 600_000 != int(bucket)
                        or not 0 < value[3] <= 2**63 - 1):
                    return False
            return True
        if state['cursor'] is not None and not key_ok(state['cursor']):
            return False
        fallback = state['fallback']
        if fallback is not None and (not isinstance(fallback, dict) or set(fallback) != {'after_location_id'}
                                     or type(fallback['after_location_id']) is not int
                                     or not 0 <= fallback['after_location_id'] <= 2**63 - 1):
            return False
        anchor = state.get('routine_anchor_day', high // DAY_MS)
        if type(anchor) is not int or not 1 <= anchor <= 3_652_059:
            return False
        windows = state.get('routine_windows', {})
        if not isinstance(windows, dict) or len(windows) > 40579:
            return False
        for key, entry in windows.items():
            if (not isinstance(key, str) or not key.isdecimal() or str(int(key)) != key
                    or not isinstance(entry, dict) or set(entry) != {'complete', 'decisions', 'daily'}
                    or type(entry['complete']) is not bool or not isinstance(entry['decisions'], list)
                    or len(entry['decisions']) > WINDOW_DAYS or not isinstance(entry['daily'], list)
                    or len(entry['daily']) > WINDOW_DAYS):
                return False
            window_low = int(key)
            if (not low <= window_low < high or window_low % DAY_MS
                    or routine_window(window_low // DAY_MS, anchor)[0] != window_low // DAY_MS):
                return False
            for decision in entry['decisions']:
                if (not isinstance(decision, list) or len(decision) != 3
                        or type(decision[0]) is not int or type(decision[1]) is not int
                        or not window_low <= decision[0] < decision[1] <= min(high, window_low + WINDOW_DAYS * DAY_MS)
                        or decision[2] not in {'frequent_place', 'routine_route', 'new_destination', 'special_activity'}):
                    return False
            if not entry['complete'] and entry['decisions']:
                return False
            for day in entry['daily']:
                if (not isinstance(day, list) or len(day) != 4 or any(type(x) is not int for x in day[:3])
                        or not window_low <= day[0] * DAY_MS < min(high, window_low + WINDOW_DAYS * DAY_MS)
                        or not day[0] * 86_400_000 <= day[1] <= day[2] < (day[0] + 1) * 86_400_000
                        or day[3] not in (None, 'gps_insufficient', 'gps_dispersed')):
                    return False
        accum = state['accumulator']
        if not isinstance(accum, dict) or set(accum) != {'day', 'group', 'edge', 'events', 'last_key', 'routine_days'}:
            return False
        if accum['last_key'] is not None and not key_ok(accum['last_key']):
            return False
        routine_days = accum['routine_days']
        if not isinstance(routine_days, list) or len(routine_days) > 3652059:
            return False
        previous_day = None
        for summary in routine_days:
            if (not isinstance(summary, dict) or set(summary) != {'day', 'count', 'gps_count', 'points',
                    'first', 'last', 'complete', 'segments', 'segments_complete', 'quality'}
                    or any(type(summary[k]) is not int for k in ('day', 'count', 'gps_count', 'first', 'last'))
                    or not low <= summary['day'] * 86_400_000 < high
                    or not summary['day'] * 86_400_000 <= summary['first'] <= summary['last'] < (summary['day'] + 1) * 86_400_000
                    or summary['count'] < 1 or not 0 <= summary['gps_count'] <= summary['count']
                    or (previous_day is not None and summary['day'] >= previous_day)
                    or summary['quality'] not in (None, 'gps_insufficient', 'gps_dispersed')
                    or type(summary['complete']) is not bool or type(summary['segments_complete']) is not bool
                    or not isinstance(summary['points'], list) or len(summary['points']) > 24
                    or not isinstance(summary['segments'], list) or len(summary['segments']) > 4):
                return False
            previous_day = summary['day']
            indexes = []
            previous_bucket = -1
            for point in summary['points']:
                if (not isinstance(point, list) or len(point) != 6 or type(point[0]) is not int
                        or not previous_bucket < point[0] < 144 or not gps_ok(point[1]) or point[1] is None
                        or type(point[2]) is not int or point[2] <= 0
                        or type(point[3]) not in (int, float) or not math.isfinite(point[3]) or point[3] < 0
                        or type(point[4]) is not int or not 1 <= point[4] <= 144
                        or type(point[5]) is not int or not point[0] <= point[5] < 144):
                    return False
                previous_bucket = point[5]
            if sum(point[2] for point in summary['points']) > summary['gps_count']:
                return False
            for segment in summary['segments']:
                if not isinstance(segment, list) or any(type(i) is not int for i in segment):
                    return False
                indexes.extend(segment)
            if indexes != list(range(len(summary['points']))) or summary['complete'] != summary['segments_complete']:
                return False
            if summary['complete'] and sum(point[2] for point in summary['points']) != summary['gps_count']:
                return False
        events = accum['events']
        if not isinstance(events, list):
            return False
        for event in events:
            if (not isinstance(event, dict) or event.get('kind') not in {'activity', 'travel', 'multiday'}
                    or type(event.get('start')) is not int or type(event.get('end')) is not int
                    or not low <= event['start'] < event['end'] <= high
                    or (('origin_start' in event or 'origin_end' in event)
                        and (event['kind'] != 'travel' or type(event.get('origin_start')) is not int
                             or type(event.get('origin_end')) is not int
                             or not low <= event['origin_start'] <= event['start'] < event['end'] <= event['origin_end'] <= high))
                    or ('gps_clustered' in event and type(event['gps_clustered']) is not bool)
                    or event.get('quality_reason') not in (None, 'gps_insufficient', 'gps_dispersed')
                    or type(event.get('count')) is not int or event['count'] <= 0
                    or not preview_ok(event.get('preview')) or not event['preview']
                    or ('location_preview' in event and (not preview_ok(event['location_preview'])
                        or len(event['location_preview']) > 3
                        or not set(event['location_preview']).issubset(event['preview'])))):
                return False
        day = accum['day']
        if day is not None:
            if (not isinstance(day, dict) or set(day) != {'day', 'count', 'first', 'last', 'buckets',
                    'gps_count', 'gps_anchor', 'gps_far', 'gps_sample', 'gps_sample_refs', 'gps_buckets', 'gps_bucket_refs', 'preview', 'preview_refs'} or type(day['day']) is not int
                    or not low <= day['day'] * 86_400_000 < high
                    or type(day['count']) is not int or day['count'] <= 0
                    or type(day['first']) is not int or type(day['last']) is not int
                    or not day['day'] * 86_400_000 <= day['first'] <= day['last'] < (day['day'] + 1) * 86_400_000
                    or type(day['gps_count']) is not int or not 0 <= day['gps_count'] <= day['count']
                    or not gps_ok(day['gps_anchor']) or not gps_ok(day['gps_far'])
                    or (day['gps_count'] > 0) != (day['gps_anchor'] is not None and day['gps_far'] is not None)
                    or not isinstance(day['gps_sample'], list) or len(day['gps_sample']) > 15
                    or len(day['gps_sample']) != min(day['gps_count'], 15)
                    or any(point is None or not gps_ok(point) for point in day['gps_sample'])
                    or not isinstance(day['gps_sample_refs'], list)
                    or len(day['gps_sample_refs']) != len(day['gps_sample'])
                    or any(not key_ok(ref) or ref[0] // 86_400_000 != day['day'] for ref in day['gps_sample_refs'])
                    or not preview_ok(day['preview']) or not day['preview']
                    or not isinstance(day['preview_refs'], list)
                    or any(not key_ok(ref) or ref[0] // 86_400_000 != day['day'] for ref in day['preview_refs'])
                    or [ref[1] for ref in day['preview_refs']] != day['preview']
                    or not buckets_ok(day['day'], day['buckets'], 144)
                    or sum(value[0] for value in day['buckets'].values()) != day['count']):
                return False
            gps_buckets = day['gps_buckets']
            if not isinstance(gps_buckets, dict) or len(gps_buckets) > 144:
                return False
            gps_total = 0
            for bucket, value in gps_buckets.items():
                if (bucket not in day['buckets'] or not isinstance(value, list) or len(value) != 3
                        or type(value[0]) is not int or not 0 < value[0] <= day['buckets'][bucket][0]
                        or value[1] is None or value[2] is None or not gps_ok(value[1]) or not gps_ok(value[2])):
                    return False
                gps_total += value[0]
            if gps_total != day['gps_count']:
                return False
            refs = day['gps_bucket_refs']
            if (not isinstance(refs, dict) or set(refs) != set(gps_buckets)
                    or any(not key_ok(ref) or ref[0] // 86_400_000 != day['day']
                           or (ref[0] % 86_400_000) // 600_000 != int(bucket)
                           or not day['buckets'][bucket][1] <= ref[0] <= day['buckets'][bucket][2]
                           for bucket, ref in refs.items())):
                return False
        group = accum['group']
        if group is not None:
            if (not isinstance(group, dict) or set(group) != {'low_day', 'high_day', 'days', 'count',
                    'gps_count', 'gps_days', 'gps_centers', 'gps_displacement_km', 'all_dense', 'preview', 'sample_records',
                    'earliest_key', 'latest_key'}
                    or any(type(group[k]) is not int for k in ('low_day', 'high_day', 'days', 'count', 'gps_count', 'gps_days'))
                    or not low <= group['low_day'] * 86_400_000 <= group['high_day'] * 86_400_000 < high
                    or type(group['earliest_key']) is not int or type(group['latest_key']) is not int
                    or not group['low_day'] * 86_400_000 <= group['earliest_key'] < (group['low_day'] + 1) * 86_400_000
                    or not group['high_day'] * 86_400_000 <= group['latest_key'] < (group['high_day'] + 1) * 86_400_000
                    or group['days'] != group['high_day'] - group['low_day'] + 1
                    or group['count'] < group['days'] or not 0 <= group['gps_days'] <= group['days']
                    or not 0 <= group['gps_count'] <= group['count']
                    or not isinstance(group['gps_centers'], list) or len(group['gps_centers']) != group['gps_days']
                    or len(group['gps_centers']) > 14
                    or any(point is None or not gps_ok(point) for point in group['gps_centers'])
                    or type(group['gps_displacement_km']) not in (int, float)
                    or not math.isfinite(group['gps_displacement_km']) or group['gps_displacement_km'] < 0
                    or type(group['all_dense']) is not bool or not preview_ok(group['preview']) or not group['preview']
                    or not isinstance(group['sample_records'], list) or len(group['sample_records']) > 24
                    or any(not isinstance(item, list) or len(item) != 3 or not key_ok(item[:2])
                           or type(item[2]) is not bool for item in group['sample_records'])
                    or [item[1] for item in group['sample_records']] != group['preview']
                    or any(not group['earliest_key'] <= item[0] <= group['latest_key']
                           for item in group['sample_records'])
                    or group['sample_records'] != sorted(group['sample_records'], key=lambda item: (item[0], item[1]))
                    or len({item[0] // 86_400_000 for item in group['sample_records']}) != group['days']):
                return False
        edge = accum['edge']
        if edge is not None and (not isinstance(edge, dict) or set(edge) != {'day', 'buckets', 'gps_bucket_refs'}
                                 or type(edge['day']) is not int or not low <= edge['day'] * 86_400_000 < high
                                 or not buckets_ok(edge['day'], edge['buckets'], 25)
                                 or not isinstance(edge['gps_bucket_refs'], dict)
                                 or not set(edge['gps_bucket_refs']).issubset(edge['buckets'])
                                 or any(not key_ok(ref) or ref[0] // 86_400_000 != edge['day']
                                        or (ref[0] % 86_400_000) // 600_000 != int(bucket)
                                        or not edge['buckets'][bucket][1] <= ref[0] <= edge['buckets'][bucket][2]
                                        for bucket, ref in edge['gps_bucket_refs'].items())):
            return False
        return True
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def _prepare_progress(state: dict[str, Any]) -> None:
    """Keep legacy scan state without inventing counts for work already completed."""
    progress = state.get('progress')
    valid = (isinstance(progress, dict)
             and set(progress) == {'checked_assets', 'eligible_photos', 'earlier_unknown'}
             and type(progress['checked_assets']) is int and 0 <= progress['checked_assets'] <= 2**63 - 1
             and type(progress['eligible_photos']) is int
             and 0 <= progress['eligible_photos'] <= progress['checked_assets']
             and type(progress['earlier_unknown']) is bool)
    if not valid:
        state['progress'] = {'checked_assets': 0, 'eligible_photos': 0,
                             'earlier_unknown': progress is not None or state['cursor'] is not None}


def _progress_view(state: dict[str, Any]) -> dict[str, Any]:
    progress = state['progress']
    position = state['low'] if state['complete'] else state['cursor'][0] if state['cursor'] else None
    return {**progress, 'position_date': None if position is None else contract.normalize_bound(position)[:10],
            'range_start_date': contract.normalize_bound(state['low'])[:10],
            'range_end_date': contract.normalize_bound(state['high'] - 1)[:10]}


def _event_id(binding: dict[str, Any], event: dict[str, Any]) -> str:
    raw = json.dumps([binding, event['kind'], event['start'], event['end'], event['count']],
                     sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def deduplicate_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Suppress only intervals contained by an equal or higher priority interval."""
    priority = {'travel': 0, 'multiday': 1, 'activity': 2}
    # Equal ranges describe exactly the same eligible members under the shared
    # time predicate. A disagreement is a broken aggregate, not a merge hint.
    counts: dict[tuple[int, int], int] = {}
    for event in events:
        interval = (event['start'], event['end'])
        if interval in counts and counts[interval] != event['count']:
            raise ApiError('PHOTO_EVENTS_STALE', '事件统计不一致，请重新整理', status=409)
        counts[interval] = event['count']
    ordered = sorted(events, key=lambda item: (
        item['start'], -item['end'], priority[item['kind']],
        json.dumps(item, sort_keys=True, ensure_ascii=True, separators=(',', ':'))))
    max_end = [-1, -1, -1]
    result = []
    for event in ordered:
        rank = priority[event['kind']]
        if max(max_end[:rank + 1]) >= event['end']:
            continue
        result.append(event)
        max_end[rank] = max(max_end[rank], event['end'])
    return result


def _complete_routine_windows(state: dict[str, Any]) -> None:
    """Publish only finished, fixed 90-day window evidence in the derived cache."""
    windows = state.setdefault('routine_windows', {})
    span = WINDOW_DAYS * 86_400_000
    upper = state['high']
    pending = []
    while upper - span >= state['low']:
        low = upper - span
        passed = state['complete'] or (state['cursor'] is not None and state['cursor'][0] < low)
        if str(low) not in windows and passed:
            pending.append((low, upper))
        upper = low
    if pending:
        visible = copy.deepcopy(state['accumulator']) if state['complete'] else state['accumulator']
        if state['complete']:
            accumulator.finish(visible)
        for low, upper in pending:
            days = [day for day in visible['routine_days'] if low <= day['day'] * 86_400_000 < upper]
            events = [event for event in visible['events'] if low <= event['start'] < event['end'] <= upper]
            decisions, complete = routine.evaluate_window(days, events, low_day=low // 86_400_000, complete=True)
            windows[str(low)] = {'complete': complete,
                                 'decisions': [[start, end, reason] for (start, end), reason in decisions.items()],
                                 'daily': [[day['day'], day['first'], day['last'], day.get('quality')] for day in days]}
    # Completed window summaries are reduced to daily facts; no GPS trace is
    # needed once the window decisions are frozen under the same revisions.
    finished = [(int(key), int(key) + span) for key in windows]
    state['accumulator']['routine_days'] = [day for day in state['accumulator']['routine_days']
        if not any(low <= day['day'] * 86_400_000 < high for low, high in finished)]


def _display(state: dict[str, Any], binding: dict[str, Any], kept: frozenset[str] = frozenset()) -> dict[str, Any]:
    visible = copy.deepcopy(state['accumulator']) if state['complete'] else state['accumulator']
    if state['complete']:
        accumulator.finish(visible)
    windows = state.get('routine_windows', {})
    by_day = {day['day']: day for day in visible['routine_days']}
    for entry in windows.values():
        for day, first, last, quality in entry.get('daily', []):
            by_day[day] = {'day': day, 'first': first, 'last': last, 'quality': quality}
    span = WINDOW_DAYS * 86_400_000
    selected = []
    suppressed = []
    counts: dict[str, int] = {}
    window_reasons = {key: {(start, end): reason for start, end, reason in entry['decisions']}
                      for key, entry in windows.items()}
    for item in sorted(visible['events'], key=lambda event: (event['start'], event['end'], event['kind']), reverse=True):
        midpoint = (item['start'] + item['end'] - 1) // 2
        anchor = state.get('routine_anchor_day', state['high'] // DAY_MS)
        low = routine_window(midpoint // DAY_MS, anchor)[0] * DAY_MS
        key = str(low)
        window = windows.get(key)
        reason = suppression_reason(item, low=low, high=low + span, window=window, by_day=by_day,
                                    reasons=window_reasons.get(key))
        identity = ignored.ignore_id(item)
        # Never hide a candidate unless it is kept in the bounded recovery list.
        if reason and not ignored.identities(item).intersection(kept) and counts.get(key, 0) < 200:
            counts[key] = counts.get(key, 0) + 1
            suppressed.append({**item, 'suppression_reason': reason})
        else:
            selected.append(item)
    ordered = deduplicate_events(selected)
    present = {(item['kind'], item['start'], item['end']) for item in ordered}
    for item in selected:
        identity = (item['kind'], item['start'], item['end'])
        if ignored.identities(item).intersection(kept) and identity not in present:
            ordered.append(item)
            present.add(identity)
    ordered.sort(key=lambda item: (item['start'], item['end'], item['kind']), reverse=True)
    def decorate(item: dict[str, Any]) -> dict[str, Any]:
        start_civil = contract.normalize_bound(item['start'])
        end_civil = contract.normalize_bound(item['end'] - 1)
        return {**item, 'event_id': _event_id(binding, item),
                'start_date': start_civil[:10], 'end_date': end_civil[:10],
                'start_civil': start_civil, 'end_civil': end_civil}
    return {'events': [decorate(item) for item in ordered],
            'suppressed_events': [decorate(item) for item in suppressed],
            'complete': state['complete'], 'progress': _progress_view(state),
            'range_start': contract.normalize_bound(state['low']),
            'range_end': contract.normalize_bound(state['high']),
            'can_scan_older': state['low'] > 0 and state.get('history_exhausted') is not True,
            'full_history': state['low'] == 0 or state.get('history_exhausted') is True,
            'fallback': state['fallback'] is not None}


class EventDiscovery:
    """One instance per workspace, serialized without creating a worker or queue."""

    def __init__(self, database: Path, data_root: Path):
        self.database = Path(database)
        self.data_root = Path(data_root)
        self.cache = EventCacheFile(self.data_root)
        self.lock = threading.Lock()
        self._display_snapshot = None

    def _read_display(self, binding: dict[str, Any], today: dt.date, kept: frozenset[str] = frozenset()) -> dict[str, Any]:
        def identity():
            try:
                info = self.cache.path.stat()
                if not info.st_ino:
                    return None
                return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            except OSError:
                return None

        before = identity()
        key = (binding, today, before, kept)
        if before is not None and self._display_snapshot and self._display_snapshot[0] == key:
            return self._display_snapshot[1]
        self._display_snapshot = None
        state = self.cache.load(binding)
        valid = _valid_state(state, today)
        if not valid:
            state = _new_state(today)
        _prepare_progress(state)
        result = _display(state, binding, kept)
        if valid and before is not None and identity() == before and len(result['events']) <= 20000:
            size = len(json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
            if size <= 4 * 1_048_576:
                self._display_snapshot = (key, result, {event['event_id']: event for event in result['events']})
        return result

    def _assert_event_current(self, connection: sqlite3.Connection, event_id: str,
                              event: dict[str, Any], ignored_identity: str | None,
                              today: dt.date | None = None, *, suppressed: bool = False) -> None:
        hidden, kept = ignored.decisions(connection)
        if ignored_identity is not None:
            if ignored_identity not in hidden:
                raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
            return
        binding = snapshot_binding(connection, self.database, self.data_root)
        if ignored.ignore_id(event) in hidden or _event_id(binding, event) != event_id:
            raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
        display = self._read_display(binding, today or dt.date.today(), frozenset(kept))
        index = self._display_snapshot[2] if self._display_snapshot else None
        current = (any(item['event_id'] == event_id for item in display['suppressed_events']) if suppressed else
                   event_id in index if index is not None else any(item['event_id'] == event_id for item in display['events']))
        if not current:
            raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)

    def run(self, catalog: Any, *, action: str = 'read', today: dt.date | None = None,
            include_locations: bool = True, location_event_id: str | None = None,
            include_covers: bool = True, target_event_id: str | None = None) -> dict[str, Any]:
        if action not in {'read', 'scan', 'older'}:
            raise ApiError('PHOTO_EVENTS_INVALID', '整理请求无效', status=422)
        today = today or dt.date.today()
        cancelled = getattr(catalog, '_catalog_cancel_event', None)
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            connection = catalog.connection
            previous_busy = int(connection.execute('PRAGMA busy_timeout').fetchone()[0])
            connection.execute('PRAGMA busy_timeout=75')
            try:
                with catalog.read_snapshot() as connection:
                    binding = snapshot_binding(connection, self.database, self.data_root)
                    hidden_ids, kept_ids = ignored.decisions(connection)
                    kept = frozenset(kept_ids)
                    state = None
                    if action != 'read':
                        state = self.cache.load(binding)
                        if not _valid_state(state, today):
                            state = _new_state(today)
                        _prepare_progress(state)
                    paused = False
                    if action == 'older':
                        if not state['complete']:
                            raise ApiError('PHOTO_EVENTS_INCOMPLETE', '请先完成当前范围整理', status=409)
                        if state['low'] > 0 and state.get('history_exhausted') is None:
                            try:
                                state['history_exhausted'] = next_scan_candidate(
                                    connection, 0, state['low'], cancelled=cancelled) is None
                            except EventScanBudgetExceeded:
                                paused = True
                        if not paused and state['low'] > 0 and not state.get('history_exhausted'):
                            state['low'] = max(0, state['low'] - WINDOW_DAYS * 86_400_000)
                            state['complete'] = False
                            state['history_exhausted'] = None
                    if action in {'scan', 'older'} and not state['complete'] and not paused:
                        paused = self._step(connection, state, cancelled)
                    if action in {'scan', 'older'} and not paused and state['complete'] and state['low'] > 0 and state.get('history_exhausted') is None:
                        try:
                            state['history_exhausted'] = next_scan_candidate(
                                connection, 0, state['low'], cancelled=cancelled) is None
                        except EventScanBudgetExceeded:
                            paused = True
                    if action != 'read':
                        _complete_routine_windows(state)
                    if action == 'read':
                        base = self._read_display(binding, today, kept)
                        if target_event_id is not None:
                            index = self._display_snapshot[2] if self._display_snapshot else None
                            event = index.get(target_event_id) if index is not None else next(
                                (item for item in base['events'] if item['event_id'] == target_event_id), None)
                            result = {**base, 'events': [copy.deepcopy(event)] if event else []}
                        else:
                            result = copy.deepcopy(base)
                    else:
                        result = _display(state, binding, kept)
                    if hidden_ids:
                        result['events'] = [event for event in result['events']
                                            if ignored.ignore_id(event) not in hidden_ids]
                        result['suppressed_events'] = [event for event in result['suppressed_events']
                                                       if ignored.ignore_id(event) not in hidden_ids]
                    if include_locations:
                        from photo_search.places.event_locations import summaries
                        events = result['events'] if location_event_id is None else [
                            event for event in result['events'] if event['event_id'] == location_event_id]
                        try:
                            summaries(catalog, self.data_root, events)
                        except sqlite3.OperationalError as error:
                            if cancelled is not None and cancelled.is_set():
                                raise EventScanInterrupted() from error
                            if 'interrupt' in str(error).lower():
                                raise
                    if include_covers:
                        from photo_search.api.photo_events_enrichment import covers
                        try:
                            covers(connection, result['events'])
                            from photo_search.api.photo_events_enrichment import manual_covers
                            manual_covers(connection, result['events'])
                        except sqlite3.OperationalError as error:
                            if cancelled is not None and cancelled.is_set():
                                raise EventScanInterrupted() from error
                            if 'interrupt' in str(error).lower():
                                raise
                if cancelled is not None and cancelled.is_set():
                    raise EventScanInterrupted()
                # A new transaction checks revisions after the batch snapshot is released.
                with catalog.read_snapshot() as connection:
                    if snapshot_binding(connection, self.database, self.data_root) != binding:
                        raise ApiError('PHOTO_EVENTS_STALE', '图库已变化，请重新整理', status=409)
                if action != 'read':
                    self._display_snapshot = None
                    if not self.cache.save(binding, state):
                        message = ('事件缓存已达到容量上限，进度保留在上一批' if self.cache.last_save_too_large
                                   else '整理进度无法保存，请重试')
                        raise ApiError('PHOTO_EVENTS_CACHE_WRITE', message, status=503)
                result['paused_reason'] = 'budget' if paused else None
                return result
            finally:
                connection.execute(f'PRAGMA busy_timeout={previous_busy}')
        except EventTimeNotReady as error:
            raise ApiError('PHOTO_EVENTS_TIME_PENDING', '拍摄时间尚未整理完成', status=409) from error
        except EventScanInterrupted as error:
            raise ApiError('PHOTO_EVENTS_CANCELLED', '整理已取消', status=499) from error
        except sqlite3.OperationalError as error:
            if 'busy' in str(error).lower() or 'locked' in str(error).lower():
                raise ApiError('PHOTO_EVENTS_BUSY', '数据库繁忙，请稍后重试', status=503) from error
            raise
        finally:
            self.lock.release()

    def detail(self, catalog: Any, event_id: str) -> dict[str, Any]:
        listing = self.run(catalog, action='read', target_event_id=event_id, include_covers=False)
        if not listing['events']:
            raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
        return {'event': listing['events'][0]}

    def members(self, catalog: Any, event_id: str, *, cursor: str | None = None,
                today: dt.date | None = None, include_locations: bool = True,
                include_people: bool = False, include_media_types: bool = True,
                ignored_identity: str | None = None, suppressed: bool = False) -> dict[str, Any]:
        if suppressed and ignored_identity is not None:
            raise ApiError('PHOTO_EVENTS_INVALID', '事件请求无效', status=422)
        if suppressed:
            listing = self.run(catalog, action='read', today=today, include_locations=False, include_covers=False)
            if listing.get('updating'):
                raise ApiError('PHOTO_EVENTS_STALE', '事件正在更新，请稍后重试', status=409)
            event = next((item for item in listing['suppressed_events'] if item['event_id'] == event_id), None)
        elif ignored_identity is None:
            listing = self.run(catalog, action='read', today=today, include_locations=include_locations,
                               location_event_id=event_id, include_covers=False, target_event_id=event_id)
            event = next((item for item in listing['events'] if item['event_id'] == event_id), None)
        else:
            with catalog.read_snapshot() as connection:
                event = ignored.get(connection, ignored_identity)
                if event is not None:
                    binding = snapshot_binding(connection, self.database, self.data_root)
                    event_id = _event_id(binding, event)
                    event['event_id'] = event_id
        if event is None:
            raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
        position = None
        path_after = -1
        if cursor is not None:
            try:
                raw = base64.urlsafe_b64decode(cursor + '=' * (-len(cursor) % 4))
                decoded = json.loads(raw)
                if (not isinstance(decoded, list) or len(decoded) != 3 or decoded[0] != event_id
                        or type(decoded[2]) is not int or not -1 <= decoded[2] <= 2**63 - 1):
                    raise ValueError('invalid cursor')
                path_after = decoded[2]
                if decoded[1] is not None:
                    if (not isinstance(decoded[1], list) or len(decoded[1]) != 2
                            or any(type(v) is not int for v in decoded[1])
                            or not event['start'] <= decoded[1][0] < event['end']
                            or not 1 <= decoded[1][1] <= 2**63 - 1):
                        raise ValueError('invalid position')
                    position = tuple(decoded[1])
            except (ValueError, TypeError, UnicodeError, json.JSONDecodeError) as error:
                raise ApiError('PHOTO_EVENTS_CURSOR_STALE', '事件分页已失效，请重新打开', status=409) from error
        cancelled = getattr(catalog, '_catalog_cancel_event', None)
        result_rows = ()
        video_ids: set[int] = set()
        next_position = position
        more = True
        with _member_read_budget(catalog.connection), catalog.read_snapshot() as connection:
            binding = snapshot_binding(connection, self.database, self.data_root)
            if _event_id(binding, event) != event_id:
                raise ApiError('PHOTO_EVENTS_STALE', '图库已变化，请重新整理', status=409)
            if path_after < 0:
                try:
                    batch = read_scan_batch(connection, event['start'], event['end'], cursor=position,
                                            limit=100, cancelled=cancelled)
                    result_rows, next_position, more = batch.eligible, batch.cursor, not batch.exhausted
                except EventScanBudgetExceeded:
                    # Preserve the time cursor; resume the first candidate's paths in bounded pages.
                    path_after = 0
            else:
                try:
                    row = next_scan_candidate(connection, event['start'], event['end'], position, cancelled=cancelled)
                except EventScanBudgetExceeded as error:
                    raise ApiError('PHOTO_EVENTS_BUSY', '读取照片超时，请重试', status=503) from error
                if row is None:
                    more = False
                else:
                    asset_id, sort_key, source, asset_state, latitude, longitude = tuple(row)
                    done = source != 'CAPTURE' or asset_state != 'ACTIVE'
                    eligible = False
                    if not done:
                        try:
                            chunk = read_location_chunk(connection, int(asset_id), path_after, cancelled=cancelled)
                        except EventScanBudgetExceeded as error:
                            raise ApiError('PHOTO_EVENTS_BUSY', '读取照片超时，请重试', status=503) from error
                        eligible, done = chunk.has_present_image, chunk.has_present_image or chunk.exhausted
                        if not done:
                            path_after = chunk.next_location_id
                    if done:
                        if eligible:
                            result_rows = ((int(asset_id), int(sort_key), latitude, longitude),)
                        next_position, path_after = (int(sort_key), int(asset_id)), -1
            if result_rows and include_media_types:
                try:
                    video_ids = classify_video_ids(connection, [item[0] for item in result_rows], cancelled=cancelled)
                except EventScanBudgetExceeded as error:
                    raise ApiError('PHOTO_EVENTS_BUSY', '读取媒体类型超时，请重试', status=503) from error
            places = _travel_places(catalog, self.data_root, event, result_rows) if include_media_types else {}
            if include_people:
                try:
                    details = read_people_page(connection, [item[0] for item in result_rows], cancelled=cancelled)
                except EventScanBudgetExceeded as error:
                    raise ApiError('PHOTO_EVENTS_BUSY', '读取人物超时，请重试', status=503) from error
                event['people_summary'] = [person['name'] for person in details]
                event['people_details'] = details
        next_cursor = None
        if more:
            raw = json.dumps([event_id, next_position, path_after], separators=(',', ':')).encode()
            next_cursor = base64.urlsafe_b64encode(raw).decode().rstrip('=')
        # The event may have been hidden while its member page was being read.
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            with catalog.read_snapshot() as connection:
                self._assert_event_current(connection, event_id, event, ignored_identity, today, suppressed=suppressed)
        finally:
            self.lock.release()
        return {'event': event, 'assets': [
            {'asset_id': asset_id, 'media_type': 'video' if asset_id in video_ids else 'photo',
             **({'card_place': places[asset_id]} if asset_id in places else {}),
             'display_time': {'source': 'capture', 'value': contract.normalize_bound(sort_key)}}
            for asset_id, sort_key, _lat, _lon in result_rows], 'next_cursor': next_cursor}

    def timeline_page(self, catalog: Any, event_id: str, *, ignored_identity: str | None = None,
                      cursor: str | None = None, anchor: str | None = None,
                      before_cursor: str | None = None, before_anchor: str | None = None,
                      seek_date: str | None = None, navigation_range: bool = False, limit: int = 50,
                      position_summary: bool = False, position_metadata: bool = False,
                      seek_position: int | None = None, position_read_version: str | None = None,
                      position_revision: str | None = None) -> dict[str, Any]:
        limit = max(1, min(int(limit), 50))
        supplied = [item for item in (cursor, anchor, before_cursor, before_anchor) if item is not None]
        if len(supplied) > 1:
            raise ApiError('PHOTO_EVENTS_CURSOR_STALE', '事件时间轴位置无效', status=409)
        if (seek_date is not None or navigation_range) and (supplied or (seek_date is not None and navigation_range)):
            raise ApiError('VALIDATION_ERROR', '日期导航不能与其他位置同时使用', status=422)
        if seek_position is not None and (seek_position < 0 or supplied or seek_date is not None or navigation_range or
                                          not position_read_version or not position_revision):
            raise ApiError('VALIDATION_ERROR', '事件位置参数无效', status=422)
        if ignored_identity is None:
            listing = self.run(catalog, action='read', include_locations=False, include_covers=False, target_event_id=event_id)
            event = next((item for item in listing['events'] if item['event_id'] == event_id), None)
        else:
            with catalog.read_snapshot() as connection:
                event = ignored.get(connection, ignored_identity)
                if event is not None:
                    event_id = _event_id(snapshot_binding(connection, self.database, self.data_root), event)
        if event is None:
            raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
        if seek_position is not None and (position_read_version != event_id or position_revision != event_id):
            raise ApiError('PHOTO_EVENTS_STALE', '事件范围已变化，请重新整理', status=409)
        if seek_date is not None or navigation_range or seek_position is not None:
            return self._timeline_navigation(catalog, event_id, event, ignored_identity=ignored_identity,
                                             seek_date=seek_date, navigation_range=navigation_range, limit=limit,
                                             position_summary=position_summary, position_metadata=position_metadata,
                                             seek_position=seek_position)
        position = None
        path_after = None
        include_position = anchor is not None or before_anchor is not None
        if supplied:
            try:
                raw = base64.urlsafe_b64decode(supplied[0] + '=' * (-len(supplied[0]) % 4))
                decoded = json.loads(raw)
                if (not isinstance(decoded, list) or len(decoded) not in (3, 5) or decoded[0] != event_id
                        or (len(decoded) == 5 and (type(decoded[3]) is not int or not 0 <= decoded[3] <= 2**63 - 1 or type(decoded[4]) is not bool))):
                    raise ValueError('invalid anchor')
                if decoded[1] is not None or decoded[2] is not None:
                    if (type(decoded[1]) is not int or type(decoded[2]) is not int
                            or not event['start'] <= decoded[1] < event['end'] or not 1 <= decoded[2] <= 2**63 - 1):
                        raise ValueError('invalid position')
                    position = (decoded[1], decoded[2])
                elif len(decoded) != 5:
                    raise ValueError('invalid empty anchor')
                path_after = decoded[3] if len(decoded) == 5 else None
                if len(decoded) == 5:
                    include_position = decoded[4]
            except (ValueError, TypeError, UnicodeError, json.JSONDecodeError) as error:
                raise ApiError('PHOTO_EVENTS_CURSOR_STALE', '事件时间轴位置已失效', status=409) from error
        def encode(key: tuple[int, int] | None, path: int | None = None) -> str:
            raw = json.dumps([event_id, *(key or (None, None)), *([] if path is None else [path, include_position])], separators=(',', ':')).encode()
            return base64.urlsafe_b64encode(raw).decode().rstrip('=')
        backwards = before_cursor is not None or before_anchor is not None
        cancelled = getattr(catalog, '_catalog_cancel_event', None)
        with _member_read_budget(catalog.connection), catalog.read_snapshot() as connection:
            binding = snapshot_binding(connection, self.database, self.data_root)
            if _event_id(binding, event) != event_id or ignored.is_ignored(connection, event) != (ignored_identity is not None):
                raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
            fallback = path_after is not None
            if not fallback:
                try:
                    batch = read_scan_batch(connection, event['start'], event['end'], cursor=position, limit=50,
                                            cancelled=cancelled, backwards=backwards,
                                            inclusive=include_position)
                except EventScanBudgetExceeded:
                    fallback = True
                    path_after = 0
            fallback_cursor = None
            if fallback:
                from photo_search.api.photo_events_scan import ScanBatch
                try:
                    candidate = next_scan_candidate(connection, event['start'], event['end'], position,
                        cancelled=cancelled, backwards=backwards, inclusive=include_position)
                    rows = ()
                    if candidate is None:
                        batch = ScanBatch((), 0, position, True)
                    else:
                        asset_id, sort_key, source, asset_state, latitude, longitude = tuple(candidate)
                        done = source != 'CAPTURE' or asset_state != 'ACTIVE'
                        if not done:
                            chunk = read_location_chunk(connection, int(asset_id), path_after or 0, cancelled=cancelled)
                            done = chunk.has_present_image or chunk.exhausted
                            if chunk.has_present_image:
                                rows = ((int(asset_id), int(sort_key), latitude, longitude),)
                            if not done:
                                fallback_cursor = encode(position, chunk.next_location_id)
                        if done:
                            fallback_cursor = encode((int(sort_key), int(asset_id)))
                        batch = ScanBatch(rows, 1 if done else 0, position, False)
                except EventScanBudgetExceeded as error:
                    raise ApiError('PHOTO_EVENTS_BUSY', '读取事件时间轴超时，请重试', status=503) from error
            eligible = batch.eligible
            truncated = len(eligible) > limit
            if truncated:
                eligible = eligible[-limit:] if backwards else eligible[:limit]
            try:
                videos = classify_video_ids(connection, [item[0] for item in eligible], cancelled=cancelled)
            except EventScanBudgetExceeded as error:
                raise ApiError('PHOTO_EVENTS_BUSY', '读取媒体类型超时，请重试', status=503) from error
            places = _travel_places(catalog, self.data_root, event, eligible)
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            with catalog.read_snapshot() as connection:
                self._assert_event_current(connection, event_id, event, ignored_identity)
        finally:
            self.lock.release()
        assets = []
        for asset_id, sort_key, _lat, _lon in eligible:
            value = contract.normalize_bound(sort_key)
            assets.append({'asset_id': asset_id, 'media_type': 'video' if asset_id in videos else 'photo',
                           **({'card_place': places[asset_id]} if asset_id in places else {}),
                           'display_time': {'source': 'capture', 'value': value}, 'group_key': value[:10],
                           'anchor': encode((sort_key, asset_id)), 'thumbnail_url': f'/api/v1/assets/{asset_id}/thumbnail'})
        continuation = fallback_cursor or (encode(batch.cursor) if batch.cursor and not batch.exhausted else None)
        if truncated:
            continuation = assets[0 if backwards else -1]['anchor']
        result = {'assets': assets, 'catalog_filter_revision': event_id, 'read_version': event_id,
                'next_cursor': (assets[-1]['anchor'] if assets else None) if backwards else continuation,
                'previous_cursor': continuation if backwards else None}
        if position_metadata:
            result.update(self._position_data(catalog, event_id, event, ignored_identity,
                                               first=assets[0] if assets else None, include_months=False))
            result.setdefault('position_start', None)
            result['position_count'] = len(assets)
        return result

    def _position_data(self, catalog: Any, event_id: str, event: dict[str, Any], ignored_identity: str | None,
                       *, first: dict[str, Any] | None = None, include_months: bool = False,
                       seek_position: int | None = None) -> dict[str, Any]:
        from photo_search.api.timeline import _position_months, _position_target
        from photo_search.catalog.video import media_location_sql
        relation = (" FROM asset_effective_times e JOIN assets a ON a.asset_id=e.asset_id WHERE "
                    "e.effective_time_sort>=? AND e.effective_time_sort<? AND e.effective_time_source='CAPTURE' "
                    "AND a.state='ACTIVE' AND EXISTS (SELECT 1 FROM file_locations p INDEXED BY idx_file_locations_present_asset "
                    "WHERE p.asset_id=a.asset_id AND p.availability='PRESENT' AND " + media_location_sql('p') + ")")
        values = [int(event['start']), int(event['end'])]
        with _member_read_budget(catalog.connection), catalog.read_snapshot() as connection:
            if (_event_id(snapshot_binding(connection, self.database, self.data_root), event) != event_id or
                    ignored.is_ignored(connection, event) != (ignored_identity is not None)):
                raise ApiError('PHOTO_EVENTS_STALE', '事件范围已变化，请重新整理', status=409)
            months = _position_months(connection, relation, values, catalog, ('event-position', event_id), 'effective')
            total = sum(item['count'] for item in months)
            if ignored_identity is None and total != int(event['count']):
                raise ApiError('PHOTO_EVENTS_STALE', '事件照片已变化，请重新整理', status=409)
            result: dict[str, Any] = {'position_total': total, 'position_revision': event_id}
            if include_months:
                result['position_months'] = months
                bounds = connection.execute(f"SELECT MIN(e.effective_time_sort), MAX(e.effective_time_sort) {relation}", values).fetchone()
                result['earliest'] = contract.normalize_bound(int(bounds[0]))[:10] if bounds[0] is not None else None
                result['latest'] = contract.normalize_bound(int(bounds[1]))[:10] if bounds[1] is not None else None
            if seek_position is not None:
                key = _position_target(connection, relation, values, seek_position, months, catalog,
                                       ('event-position-day', event_id), 'effective')
                if key is None:
                    raise ApiError('POSITION_OUT_OF_RANGE', '事件照片位置超出范围', status=409)
                result['_target_key'] = key
            if first is not None:
                key = contract.parse_bound(first['display_time']['value'])
                result['position_start'] = int(connection.execute(
                    f"SELECT count(*) {relation} AND (e.effective_time_sort,e.asset_id) > (?,?)",
                    [*values, key, int(first['asset_id'])]).fetchone()[0])
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            with catalog.read_snapshot() as connection:
                if _event_id(snapshot_binding(connection, self.database, self.data_root), event) != event_id:
                    raise ApiError('PHOTO_EVENTS_STALE', '事件范围已变化，请重新整理', status=409)
                self._assert_event_current(connection, event_id, event, ignored_identity)
        finally:
            self.lock.release()
        return result

    def _timeline_navigation(self, catalog: Any, event_id: str, event: dict[str, Any], *,
                             ignored_identity: str | None, seek_date: str | None,
                             navigation_range: bool, limit: int, position_summary: bool = False,
                             position_metadata: bool = False, seek_position: int | None = None) -> dict[str, Any]:
        """Reuse event-bound pages, preserving scan budgets and rejecting stale identities."""
        from photo_search.api.timeline import _navigation_date
        limit = max(1, min(int(limit), 50))
        def token(key: int, asset_id: int) -> str:
            return base64.urlsafe_b64encode(json.dumps([event_id, key, asset_id], separators=(',', ':')).encode()).decode().rstrip('=')
        def read(position: str | None, backwards: bool, inclusive: bool = False) -> dict[str, Any]:
            argument = ('before_anchor' if inclusive else 'before_cursor') if backwards else ('anchor' if inclusive else 'cursor')
            for _ in range(4):
                cancelled = getattr(catalog, '_catalog_cancel_event', None)
                if cancelled is not None and cancelled.is_set():
                    raise ApiError('PHOTO_EVENTS_CANCELLED', '读取已取消', status=499)
                page = self.timeline_page(catalog, event_id, ignored_identity=ignored_identity,
                                          **({argument: position} if position else {}))
                if page['catalog_filter_revision'] != event_id:
                    raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
                continuation = page['previous_cursor'] if backwards else page['next_cursor']
                if page['assets'] or not continuation:
                    return page
                position, argument = continuation, 'before_cursor' if backwards else 'cursor'
            raise ApiError('PHOTO_EVENTS_BUSY', '日期定位暂未完成，请重试', status=503)
        if navigation_range:
            if position_summary:
                extra = self._position_data(catalog, event_id, event, ignored_identity, include_months=True)
                return {'catalog_filter_revision': event_id, 'read_version': event_id, **extra}
            newest = read(None, False)
            oldest = read(token(int(event['start']), 1), True, True)
            return {'earliest': oldest['assets'][-1]['group_key'] if oldest['assets'] else None,
                    'latest': newest['assets'][0]['group_key'] if newest['assets'] else None,
                    'catalog_filter_revision': event_id, 'read_version': event_id}
        if seek_position is not None:
            position_data = self._position_data(catalog, event_id, event, ignored_identity, seek_position=seek_position)
            key, asset_id = position_data.pop('_target_key')
            forward = read(token(key, asset_id), False, True)
            if not forward['assets'] or int(forward['assets'][0]['asset_id']) != asset_id or contract.parse_bound(forward['assets'][0]['display_time']['value']) != key:
                raise ApiError('PHOTO_EVENTS_STALE', '事件照片已变化，请重新整理', status=409)
            assets = forward['assets'][:limit]
            position_data.update(position_start=seek_position, position_count=len(assets))
            return {'assets': assets, 'seek_asset_id': asset_id, 'target_status': 'found',
                    'catalog_filter_revision': event_id, 'read_version': event_id, **position_data,
                    'previous_cursor': assets[0]['anchor'] if assets and seek_position > 0 else None,
                    'next_cursor': assets[-1]['anchor'] if assets and (len(forward['assets']) > limit or forward['next_cursor']) else None}
        wanted, end = _navigation_date(catalog.connection, seek_date, 'capture')
        start, stop = int(event['start']), int(event['end'])
        older = read(token(min(end - 1, stop - 1), 2**63 - 1), False, True) if end > start else {'assets': []}
        if end <= start:
            newer = read(token(start, 1), True, True)
        else:
            newer = read(token(end - 1, 2**63 - 1), True) if end < stop else {'assets': []}
        candidates = older['assets'][:1] + newer['assets'][-1:]
        if not candidates:
            return {'assets': [], 'seek_asset_id': None, 'target_status': 'no_dated_assets', 'catalog_filter_revision': event_id}
        target = min(candidates, key=lambda row: (abs((dt.date.fromisoformat(row['group_key']) - wanted).days),
                                                  -contract.parse_bound(row['display_time']['value']), -int(row['asset_id'])))
        forward = read(target['anchor'], False, True)
        backward = read(target['anchor'], True)
        previous_count = min(limit // 2, len(backward['assets']))
        preceding = backward['assets'][-previous_count:] if previous_count else []
        remaining = limit - len(preceding)
        assets = preceding + forward['assets'][:remaining]
        previous_more = len(backward['assets']) > previous_count or bool(backward['previous_cursor'])
        next_more = len(forward['assets']) > remaining or bool(forward['next_cursor'])
        extra = self._position_data(catalog, event_id, event, ignored_identity, first=assets[0]) if position_metadata and assets else {}
        if extra:
            extra['position_count'] = len(assets)
        return {'assets': assets, 'seek_asset_id': target['asset_id'], 'target_status': 'found',
                'catalog_filter_revision': event_id, 'read_version': event_id, **extra,
                'previous_cursor': assets[0]['anchor'] if assets and previous_more else None,
                'next_cursor': assets[-1]['anchor'] if assets and next_more else None}

    def ignored_members(self, catalog: Any, ignore_id: str, *, cursor: str | None = None) -> dict[str, Any]:
        return self.members(catalog, '', cursor=cursor, include_locations=False, ignored_identity=ignore_id)

    def people_page(self, catalog: Any, event_id: str, *, cursor: str | None = None) -> dict[str, Any]:
        page = self.members(catalog, event_id, cursor=cursor, include_locations=False,
                            include_people=True, include_media_types=False)
        return {'people': page['event']['people_details'], 'next_cursor': page['next_cursor']}

    def prepare_save(self, catalog: Any, event_id: str) -> dict[str, Any]:
        """Re-read complete event membership in bounded, revision-checked pages."""
        listing = self.run(catalog, action='read', include_locations=False, include_covers=False)
        event = next((item for item in listing['events'] if item['event_id'] == event_id), None)
        if event is None:
            raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
        if event['count'] > 5000:
            raise ApiError('PHOTO_EVENTS_TOO_LARGE', '事件超过 5000 张，暂不支持一次保存', status=409)
        ids = []
        cursor = None
        for _ in range(10_000):
            page = self.members(catalog, event_id, cursor=cursor, include_locations=False, include_media_types=False)
            ids.extend(item['asset_id'] for item in page['assets'])
            if len(ids) > 5000:
                raise ApiError('PHOTO_EVENTS_TOO_LARGE', '事件超过 5000 张，暂不支持一次保存', status=409)
            cursor = page['next_cursor']
            if cursor is None:
                break
        else:
            raise ApiError('PHOTO_EVENTS_BUSY', '事件成员过多，请稍后重试', status=503)
        if len(ids) != event['count'] or len(set(ids)) != len(ids):
            raise ApiError('PHOTO_EVENTS_STALE', '事件照片已变化，请重新整理', status=409)
        with catalog.read_snapshot() as connection:
            binding = snapshot_binding(connection, self.database, self.data_root)
            if _event_id(binding, event) != event_id:
                raise ApiError('PHOTO_EVENTS_STALE', '图库已变化，请重新整理', status=409)
        return {'asset_ids': ids, 'binding': binding}

    def commit_save(self, catalog: Any, *, event_id: str, prepared: dict[str, Any],
                    name: str, request_id: str, request_payload_hash: str,
                    auth_session_hash: str) -> dict[str, Any]:
        """Serialize the final candidate check and write with scan publication."""
        from photo_search import photo_collections

        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            binding = prepared['binding']
            def check_event() -> None:
                state = self.cache.load(binding)
                if not _valid_state(state, dt.date.today()):
                    raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
                _prepare_progress(state)
                event = next((item for item in _display(state, binding, frozenset(ignored.decisions(catalog.connection)[1]))['events'] if item['event_id'] == event_id), None)
                if event is None or ignored.is_ignored(catalog.connection, event):
                    raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
            return photo_collections.create_collection(
                catalog, name, request_id, asset_ids=prepared['asset_ids'], require_present=True,
                request_payload_hash=request_payload_hash, auth_session_hash=auth_session_hash,
                expected_event_binding=binding, event_validity_check=check_event, include_event_videos=True)
        finally:
            self.lock.release()

    def ignored_page(self, catalog: Any, *, cursor: str | None = None) -> dict[str, Any]:
        """List human decisions independently from the derived event cache."""
        with catalog.read_snapshot() as connection:
            return ignored.page(connection, cursor)

    def ignored_detail(self, catalog: Any, ignore_id: str) -> dict[str, Any]:
        with catalog.read_snapshot() as connection:
            event = ignored.get(connection, ignore_id)
        if event is None:
            raise ApiError('PHOTO_EVENTS_STALE', '已忽略事件不存在或已恢复', status=409)
        return {'event': event}

    def hide(self, catalog: Any, event_id: str) -> dict[str, Any]:
        """Persist an exact event-range decision in the catalog transaction."""
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            with catalog.write() as connection:
                binding = snapshot_binding(connection, self.database, self.data_root)
                state = self.cache.load(binding)
                if not _valid_state(state, dt.date.today()):
                    raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
                _prepare_progress(state)
                event = next((item for item in _display(state, binding, frozenset(ignored.decisions(catalog.connection)[1]))['events'] if item['event_id'] == event_id), None)
                if event is None or ignored.is_ignored(connection, event):
                    raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
                cancelled = getattr(catalog, '_catalog_cancel_event', None)
                if cancelled is not None and cancelled.is_set():
                    raise EventScanInterrupted()
                identity = ignored.ignore_id(event)
                connection.execute('DELETE FROM metadata WHERE key=?', (ignored.kept_key(identity),))
                connection.execute('INSERT INTO metadata(key,value) VALUES(?,?)',
                                   (ignored.key_for_id(identity), ignored.snapshot(event)))
                self._display_snapshot = None
            return {'hidden': True}
        except EventTimeNotReady as error:
            raise ApiError('PHOTO_EVENTS_TIME_PENDING', '拍摄时间尚未整理完成', status=409) from error
        except EventScanInterrupted as error:
            raise ApiError('PHOTO_EVENTS_CANCELLED', '操作已取消', status=499) from error
        finally:
            self.lock.release()

    def restore_ignored(self, catalog: Any, ignore_id: str) -> dict[str, Any]:
        """Restore an ignored range even when it is absent from the current scan."""
        key = ignored.key_for_id(ignore_id)
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            with catalog.write() as connection:
                cursor = connection.execute('DELETE FROM metadata WHERE key=?', (key,))
                restored = bool(cursor.rowcount)
                if restored:
                    connection.execute('INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                                       (ignored.kept_key(ignore_id), '1'))
                    self._display_snapshot = None
            return {'restored': restored}
        finally:
            self.lock.release()

    def restore_suppressed(self, catalog: Any, event_id: str) -> dict[str, Any]:
        """Keep a currently suppressed candidate using an atomic human decision."""
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            with catalog.write() as connection:
                binding = snapshot_binding(connection, self.database, self.data_root)
                state = self.cache.load(binding)
                if not _valid_state(state, dt.date.today()):
                    raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
                _prepare_progress(state)
                hidden, kept = ignored.decisions(connection)
                item = next((event for event in _display(state, binding, frozenset(kept))['suppressed_events']
                             if event['event_id'] == event_id and ignored.ignore_id(event) not in hidden), None)
                if item is None:
                    raise ApiError('PHOTO_EVENTS_STALE', '候选已变化，请重新整理', status=409)
                identity = ignored.ignore_id(item)
                connection.execute('DELETE FROM metadata WHERE key=?', (ignored.key_for_id(identity),))
                connection.execute('INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                                   (ignored.kept_key(identity), '1'))
                self._display_snapshot = None
            return {'restored': True}
        except EventTimeNotReady as error:
            raise ApiError('PHOTO_EVENTS_TIME_PENDING', '拍摄时间尚未整理完成', status=409) from error
        finally:
            self.lock.release()

    def set_cover(self, catalog: Any, *, event_id: str, asset_id: int) -> dict[str, Any]:
        """Persist a validated human choice without binding it to derived scan revisions."""
        from photo_search.api.photo_events_enrichment import cover_key

        if type(asset_id) is not int or not 1 <= asset_id <= 2**63 - 1:
            raise ApiError('PHOTO_EVENTS_INVALID', '照片无效', status=422)
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            with catalog.write() as connection:
                binding = snapshot_binding(connection, self.database, self.data_root)
                state = self.cache.load(binding)
                if not _valid_state(state, dt.date.today()):
                    raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
                _prepare_progress(state)
                event = next((item for item in _display(state, binding, frozenset(ignored.decisions(catalog.connection)[1]))['events']
                              if item['event_id'] == event_id), None)
                if event is None or ignored.is_ignored(connection, event):
                    raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
                row = connection.execute(
                    "SELECT a.sha256 FROM assets a JOIN asset_effective_times e ON e.asset_id=a.asset_id "
                    "WHERE a.asset_id=? AND a.state='ACTIVE' AND e.effective_time_source='CAPTURE' "
                    "AND e.effective_time_sort>=? AND e.effective_time_sort<?",
                    (asset_id, event['start'], event['end']),
                ).fetchone()
                if row is None:
                    raise ApiError('PHOTO_EVENTS_INVALID', '请选择事件中的照片', status=422)
                try:
                    present = has_present_image(connection, asset_id)
                except EventScanBudgetExceeded as error:
                    raise ApiError('PHOTO_EVENTS_BUSY', '读取照片位置超时，请重试', status=503) from error
                if not present:
                    raise ApiError('PHOTO_EVENTS_INVALID', '请选择事件中可用的照片', status=422)
                value = json.dumps([asset_id, str(row['sha256'])], separators=(',', ':'))
                connection.execute('INSERT INTO metadata(key,value) VALUES(?,?) '
                                   'ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                                   (cover_key(event), value))
            return {'event_id': event_id, 'cover_asset_id': asset_id}
        except EventTimeNotReady as error:
            raise ApiError('PHOTO_EVENTS_TIME_PENDING', '拍摄时间尚未整理完成', status=409) from error
        finally:
            self.lock.release()

    @staticmethod
    def _step(connection: sqlite3.Connection, state: dict[str, Any], cancelled: Any) -> bool:
        cursor = tuple(state['cursor']) if state['cursor'] is not None else None
        if state['fallback'] is None:
            try:
                batch = read_scan_batch(connection, state['low'], state['high'], cursor=cursor, cancelled=cancelled)
            except EventScanBudgetExceeded:
                # No cursor advances on the unfinished batch. Retry through bounded path pages.
                state['fallback'] = {'after_location_id': 0}
                return True
            accumulator.add_rows(state['accumulator'], batch.eligible)
            state['progress']['checked_assets'] += batch.scanned
            state['progress']['eligible_photos'] += len(batch.eligible)
            state['cursor'] = list(batch.cursor) if batch.cursor is not None else None
            state['complete'] = batch.exhausted
            return False
        try:
            row = next_scan_candidate(connection, state['low'], state['high'], cursor, cancelled=cancelled)
        except EventScanBudgetExceeded:
            return True
        if row is None:
            state['complete'] = True
            state['fallback'] = None
            return False
        asset_id, sort_key, source, asset_state, latitude, longitude = tuple(row)
        eligible = False
        done = source != 'CAPTURE' or asset_state != 'ACTIVE'
        if not done:
            try:
                chunk = read_location_chunk(connection, int(asset_id),
                                            int(state['fallback']['after_location_id']), cancelled=cancelled)
            except EventScanBudgetExceeded:
                return True
            eligible = chunk.has_present_image
            done = eligible or chunk.exhausted
            if not done:
                state['fallback']['after_location_id'] = chunk.next_location_id
        if done:
            if eligible:
                accumulator.add_rows(state['accumulator'], ((int(asset_id), int(sort_key), latitude, longitude),))
            state['progress']['checked_assets'] += 1
            state['progress']['eligible_photos'] += int(eligible)
            state['cursor'] = [int(sort_key), int(asset_id)]
            state['fallback'] = None
        return False
