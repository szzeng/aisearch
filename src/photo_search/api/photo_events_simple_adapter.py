"""Compatibility adapter for the simplified photo event workflow.

This adapter is exercised in isolation until the existing service contract and
manual operations have been reconciled.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Any

from photo_search.api import photo_events_ignored as ignored
from photo_search.api.errors import ApiError
from photo_search.api.photo_events import EventDiscovery, _event_id, _valid_state
from photo_search.api.photo_events_cache import EventTimeNotReady, snapshot_binding
from photo_search.api.photo_events_day_store import DayStoreError
from photo_search.api.photo_events_scan import (
    EventScanBudgetExceeded,
    EventScanInterrupted,
    has_present_image,
)
from photo_search.api.photo_events_simple_service import SimpleEventService


class SimpleEventDiscovery(EventDiscovery):
    def __init__(self, database: Path, data_root: Path):
        super().__init__(database, data_root)
        self.simple = SimpleEventService(database, data_root)

    def set_paused(self, catalog: Any, *, paused: bool) -> dict[str, bool]:
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            self.simple.set_paused(catalog, today=dt.date.today(), paused=paused)
            return {'paused': paused}
        except EventTimeNotReady as error:
            raise ApiError('PHOTO_EVENTS_TIME_PENDING', '拍摄时间尚未整理完成', status=409) from error
        except DayStoreError as error:
            raise ApiError('PHOTO_EVENTS_STALE', '事件状态已变化，请刷新后重试', status=409) from error
        finally:
            self.lock.release()

    def start_full(self, catalog: Any, *, confirmed: bool) -> dict[str, bool]:
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            self.simple.start_full(catalog, today=dt.date.today(), confirmed=confirmed)
            return {'started': True}
        except EventTimeNotReady as error:
            raise ApiError('PHOTO_EVENTS_TIME_PENDING', '拍摄时间尚未整理完成', status=409) from error
        except DayStoreError as error:
            raise ApiError('PHOTO_EVENTS_INVALID', '请确认后重新整理', status=409) from error
        finally:
            self.lock.release()

    def run(self, catalog: Any, *, action: str = 'read', today: dt.date | None = None,
            include_locations: bool = True, location_event_id: str | None = None,
            include_covers: bool = True, target_event_id: str | None = None) -> dict[str, Any]:
        if action not in {'read', 'scan', 'older'}:
            raise ApiError('PHOTO_EVENTS_INVALID', '整理请求无效', status=422)
        # Keep a valid unfinished legacy scan resumable using the same engine
        # that created it. Import only when it has complete historical coverage.
        if not self.simple.path.exists() and self.cache.path.exists():
            with catalog.read_snapshot() as source:
                from photo_search.api.photo_events_home_base import read_setting
                binding = snapshot_binding(source, self.database, self.data_root)
                state = self.cache.load(binding)
                legacy_pending = (_valid_state(state, today or dt.date.today())
                                  and (not state['complete'] or state.get('history_exhausted') is not True))
                home_rebuild = read_setting(source)['enabled']
            if legacy_pending:
                result = super().run(catalog, action='read' if home_rebuild else action, today=today, include_locations=include_locations,
                                     location_event_id=location_event_id, include_covers=include_covers,
                                     target_event_id=target_event_id)
                result['legacy_pending'] = True
                if home_rebuild:
                    result['home_base_pending'] = True
                    result['home_base_requires_rebuild'] = True
                    result['requires_rebuild'] = True
                return result
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            if action == 'older':
                previous = self.simple.run(catalog, today=today or dt.date.today())
                if not previous['complete']:
                    raise ApiError('PHOTO_EVENTS_INCOMPLETE', '请先完成当前范围整理', status=409)
            result = self.simple.run(catalog, today=today or dt.date.today(), scan=action != 'read')
            if target_event_id is not None:
                if result['updating']:
                    raise ApiError('PHOTO_EVENTS_STALE', '事件正在更新，请稍后重试', status=409)
                result['events'] = [item for item in result['events'] if item['event_id'] == target_event_id]
            if not result['updating'] and (include_locations or include_covers):
                with catalog.read_snapshot() as connection:
                    binding = snapshot_binding(connection, self.database, self.data_root)
                    if any(_event_id(binding, item) != item['event_id'] for item in result['events']):
                        raise ApiError('PHOTO_EVENTS_STALE', '图库已变化，请重新整理', status=409)
                    if include_locations:
                        from photo_search.places.event_locations import summaries

                        events = result['events'] if location_event_id is None else [
                            item for item in result['events'] if item['event_id'] == location_event_id]
                        summaries(catalog, self.data_root, events)
                    if include_covers:
                        from photo_search.api.photo_events_enrichment import covers, manual_covers

                        covers(connection, result['events'])
                        manual_covers(connection, result['events'])
                with catalog.read_snapshot() as connection:
                    from photo_search.api.photo_events_home_base import read_setting
                    if (snapshot_binding(connection, self.database, self.data_root) != binding
                            or read_setting(connection)['revision'] != result['home_base_revision']):
                        raise ApiError('PHOTO_EVENTS_STALE', '图库已变化，请重新整理', status=409)
            return result
        except DayStoreError as error:
            if ('legacy event cache' in str(error) or str(error) in {
                    'simple event cache identity mismatch', 'event tracking identity changed or regressed',
                    'invalid event snapshot', 'invalid legacy baseline', 'cached event state is invalid',
                    'simple event cache is corrupt', 'invalid window anchor',
                    'event window anchor incompatible with snapshot',
                    'invalid day scan checkpoint', 'invalid stored day payload', 'invalid stored day record',
            }) and target_event_id is None:
                from photo_search.api.photo_events import _display, _new_state

                with catalog.read_snapshot() as connection:
                    binding = snapshot_binding(connection, self.database, self.data_root)
                result = _display(_new_state(today or dt.date.today()), binding)
                result.update(complete=True, updating=True, requires_rebuild=True, simple_mode=True,
                              paused=False, paused_reason=None, can_scan_older=False)
                return result
            raise ApiError('PHOTO_EVENTS_STALE', '事件缓存需要重新整理，请确认后重试', status=409) from error
        except EventTimeNotReady as error:
            raise ApiError('PHOTO_EVENTS_TIME_PENDING', '拍摄时间尚未整理完成', status=409) from error
        except EventScanInterrupted as error:
            raise ApiError('PHOTO_EVENTS_CANCELLED', '整理已取消', status=499) from error
        except sqlite3.DatabaseError as error:
            if getattr(error, 'sqlite_errorcode', None) in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:
                if target_event_id is not None:
                    raise ApiError('PHOTO_EVENTS_STALE', '事件缓存损坏，请确认重新整理', status=409) from error
                from photo_search.api.photo_events import _display, _new_state

                with catalog.read_snapshot() as connection:
                    binding = snapshot_binding(connection, self.database, self.data_root)
                result = _display(_new_state(today or dt.date.today()), binding)
                result.update(complete=True, updating=True, requires_rebuild=True, simple_mode=True,
                              paused=False, paused_reason=None, can_scan_older=False)
                return result
            if 'busy' in str(error).lower() or 'locked' in str(error).lower():
                raise ApiError('PHOTO_EVENTS_BUSY', '数据库繁忙，请稍后重试', status=503) from error
            raise
        except EventScanBudgetExceeded as error:
            raise ApiError('PHOTO_EVENTS_BUSY', '数据库繁忙，请稍后重试', status=503) from error
        finally:
            self.lock.release()

    def _assert_event_current(self, connection: sqlite3.Connection, event_id: str,
                              event: dict[str, Any], ignored_identity: str | None,
                              today: dt.date | None = None, *, suppressed: bool = False) -> None:
        if not self.simple.path.exists() and self.cache.path.exists():
            return super()._assert_event_current(connection, event_id, event, ignored_identity, today, suppressed=suppressed)
        if ignored_identity is not None:
            if ignored.ignore_id(event) != ignored_identity or not ignored.is_ignored(connection, event):
                raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
            return
        try:
            result = self.simple.current_display(connection, today=today or dt.date.today())
        except DayStoreError as error:
            raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409) from error
        if (ignored.is_ignored(connection, event)
                or _event_id(snapshot_binding(connection, self.database, self.data_root), event) != event_id
                or not any(item['event_id'] == event_id for item in result['suppressed_events' if suppressed else 'events'])):
            raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)

    def _proof(self, catalog: Any) -> dict[str, Any]:
        try:
            return self.simple.prepare_write(catalog, today=dt.date.today())
        except EventTimeNotReady as error:
            raise ApiError('PHOTO_EVENTS_TIME_PENDING', '拍摄时间尚未整理完成', status=409) from error
        except DayStoreError as error:
            raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409) from error

    def _validate_proof(self, connection: sqlite3.Connection, proof: dict[str, Any]) -> None:
        try:
            self.simple.validate_write(connection, proof)
        except EventTimeNotReady as error:
            raise ApiError('PHOTO_EVENTS_TIME_PENDING', '拍摄时间尚未整理完成', status=409) from error
        except DayStoreError as error:
            raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409) from error

    def commit_save(self, catalog: Any, *, event_id: str, prepared: dict[str, Any], name: str,
                    request_id: str, request_payload_hash: str, auth_session_hash: str) -> dict[str, Any]:
        from photo_search import photo_collections

        if not self.simple.path.exists() and self.cache.path.exists():
            return super().commit_save(catalog, event_id=event_id, prepared=prepared, name=name,
                                       request_id=request_id, request_payload_hash=request_payload_hash,
                                       auth_session_hash=auth_session_hash)
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            proof = self._proof(catalog)
            event = next((item for item in proof['display']['events'] if item['event_id'] == event_id), None)
            if event is None:
                raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)

            def guard() -> None:
                self._validate_proof(catalog.connection, proof)
                if ignored.is_ignored(catalog.connection, event):
                    raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)

            return photo_collections.create_collection(
                catalog, name, request_id, asset_ids=prepared['asset_ids'], require_present=True,
                request_payload_hash=request_payload_hash, auth_session_hash=auth_session_hash,
                expected_event_binding=prepared['binding'], event_validity_check=guard, include_event_videos=True)
        finally:
            self.lock.release()

    def hide(self, catalog: Any, event_id: str) -> dict[str, Any]:
        if not self.simple.path.exists() and self.cache.path.exists():
            return super().hide(catalog, event_id)
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            proof = self._proof(catalog)
            event = next((item for item in proof['display']['events'] if item['event_id'] == event_id), None)
            if event is None:
                raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
            with catalog.write() as connection:
                self._validate_proof(connection, proof)
                if ignored.is_ignored(connection, event):
                    raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
                cancelled = getattr(catalog, '_catalog_cancel_event', None)
                if cancelled is not None and cancelled.is_set():
                    raise EventScanInterrupted()
                identity = ignored.ignore_id(event)
                connection.execute('DELETE FROM metadata WHERE key=?', (ignored.kept_key(identity),))
                connection.execute('INSERT INTO metadata(key,value) VALUES(?,?)',
                                   (ignored.key_for_id(identity), ignored.snapshot(event)))
            return {'hidden': True}
        except EventScanInterrupted as error:
            raise ApiError('PHOTO_EVENTS_CANCELLED', '操作已取消', status=499) from error
        finally:
            self.lock.release()

    def restore_suppressed(self, catalog: Any, event_id: str) -> dict[str, Any]:
        if not self.simple.path.exists() and self.cache.path.exists():
            return super().restore_suppressed(catalog, event_id)
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            proof = self._proof(catalog)
            item = next((event for event in proof['display']['suppressed_events'] if event['event_id'] == event_id), None)
            if item is None:
                raise ApiError('PHOTO_EVENTS_STALE', '候选已变化，请重新整理', status=409)
            with catalog.write() as connection:
                self._validate_proof(connection, proof)
                if ignored.is_ignored(connection, item):
                    raise ApiError('PHOTO_EVENTS_STALE', '候选已变化，请重新整理', status=409)
                identity = ignored.ignore_id(item)
                connection.execute('DELETE FROM metadata WHERE key=?', (ignored.key_for_id(identity),))
                connection.execute('INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) '
                                   'DO UPDATE SET value=excluded.value', (ignored.kept_key(identity), '1'))
            return {'restored': True}
        finally:
            self.lock.release()

    def set_cover(self, catalog: Any, *, event_id: str, asset_id: int) -> dict[str, Any]:
        from photo_search.api.photo_events_enrichment import cover_key

        if not self.simple.path.exists() and self.cache.path.exists():
            return super().set_cover(catalog, event_id=event_id, asset_id=asset_id)
        if type(asset_id) is not int or not 1 <= asset_id <= 2**63 - 1:
            raise ApiError('PHOTO_EVENTS_INVALID', '照片无效', status=422)
        if not self.lock.acquire(blocking=False):
            raise ApiError('PHOTO_EVENTS_BUSY', '精彩事件正在整理，请稍后重试', status=503)
        try:
            proof = self._proof(catalog)
            event = next((item for item in proof['display']['events'] if item['event_id'] == event_id), None)
            if event is None:
                raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
            with catalog.write() as connection:
                self._validate_proof(connection, proof)
                if ignored.is_ignored(connection, event):
                    raise ApiError('PHOTO_EVENTS_STALE', '事件已变化，请重新整理', status=409)
                row = connection.execute(
                    "SELECT a.sha256 FROM assets a JOIN asset_effective_times e ON e.asset_id=a.asset_id "
                    "WHERE a.asset_id=? AND a.state='ACTIVE' AND e.effective_time_source='CAPTURE' "
                    'AND e.effective_time_sort>=? AND e.effective_time_sort<?',
                    (asset_id, event['start'], event['end'])).fetchone()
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
                                   'ON CONFLICT(key) DO UPDATE SET value=excluded.value', (cover_key(event), value))
            return {'event_id': event_id, 'cover_asset_id': asset_id}
        finally:
            self.lock.release()
