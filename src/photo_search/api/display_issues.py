"""On-demand, bounded inspection of existing media failure records."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from photo_search.api.errors import INVALID_CURSOR, ApiError
from photo_search.catalog.video import is_video_asset
from photo_search.media.cache import MediaCache, require_sha256
from photo_search.media.contract import PREVIEW_SPEC, RAW_PREVIEW_SPEC, THUMBNAIL_SPEC

_SPECS = (THUMBNAIL_SPEC, PREVIEW_SPEC, RAW_PREVIEW_SPEC)
_BUDGET = 128
_MAX_SCANS = 4
_MAX_AGE = 600
_MAX_IDENTITIES = 100_000
_MAX_RECORD_BYTES = 65_536


def _read_failure(cache: MediaCache, spec: Any, digest: str) -> dict[str, Any] | None:
    """Treat malformed or oversized rebuildable cache records as unconfirmed."""
    try:
        with cache.failure_path(spec=spec, sha256=digest).open('rb') as stream:
            data = stream.read(_MAX_RECORD_BYTES + 1)
        if len(data) > _MAX_RECORD_BYTES:
            return None
        value = json.loads(data)
        return value if isinstance(value, dict) else None
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None


@dataclass
class _Scan:
    paths: Iterator[Path | None]
    source_id: int | None
    seen: set[str] = field(default_factory=set)
    touched: float = field(default_factory=time.monotonic)
    incomplete: bool = False


class DisplayIssueScans:
    """Short-lived scan cursors, created only when this view is opened."""

    def __init__(self, data_root: Path) -> None:
        self.cache = MediaCache.open(data_root)
        self._scans: dict[str, _Scan] = {}
        self._lock = threading.Lock()

    def _entries(self, scan: _Scan) -> Iterator[Path | None]:
        for spec in _SPECS:
            root = self.cache.failures_root / spec.processor_id
            if not root.exists():
                continue
            stack = [(root, 0)]
            while stack:
                directory, depth = stack.pop()
                try:
                    with os.scandir(directory) as entries:
                        for entry in entries:
                            yield None  # count each directory entry against the request budget
                            try:
                                if depth < 2 and entry.is_dir(follow_symlinks=False):
                                    stack.append((Path(entry.path), depth + 1))
                                elif depth == 2 and entry.is_file(follow_symlinks=False) and entry.name.endswith('.json'):
                                    yield Path(entry.path)
                            except OSError:
                                scan.incomplete = True
                except OSError:
                    scan.incomplete = True

    def _new_scan(self, source_id: int | None) -> tuple[str, _Scan]:
        scan = _Scan(iter(()), source_id)
        scan.paths = self._entries(scan)
        token = secrets.token_urlsafe(18)
        self._scans[token] = scan
        return token, scan

    def page(self, catalog: Any, *, cursor: str | None, source_id: int | None) -> dict[str, Any]:
        with self._lock:
            now = time.monotonic()
            for key, value in list(self._scans.items()):
                if now - value.touched > _MAX_AGE:
                    value.paths.close()
                    del self._scans[key]
            if cursor is None:
                while len(self._scans) >= _MAX_SCANS:
                    key = min(self._scans, key=lambda item: self._scans[item].touched)
                    self._scans.pop(key).paths.close()
                cursor, scan = self._new_scan(source_id)
            else:
                scan = self._scans.get(cursor)
                if scan is None or scan.source_id != source_id:
                    raise ApiError(INVALID_CURSOR, '检查已过期，请重新打开', status=409)
            scan.touched = now
            items: list[dict[str, Any]] = []
            complete = False
            for _ in range(_BUDGET):
                try:
                    path = next(scan.paths)
                except StopIteration:
                    complete = True
                    break
                if path is None:
                    continue
                try:
                    digest = require_sha256(path.stem)
                except ValueError:
                    continue
                if digest in scan.seen:
                    continue
                if len(scan.seen) >= _MAX_IDENTITIES:
                    scan.incomplete = True
                    complete = True
                    break
                scan.seen.add(digest)
                item = self._item(catalog, digest, source_id)
                if item is not None:
                    items.append(item)
                if len(items) >= 30:
                    break
            if complete:
                self._scans.pop(cursor, None)
                scan.paths.close()
            return {'items': items, 'cursor': None if complete else cursor,
                    'complete': complete, 'incomplete': scan.incomplete,
                    'checked_assets': len(scan.seen)}

    def _item(self, catalog: Any, digest: str, source_id: int | None) -> dict[str, Any] | None:
        row = catalog.read_one('SELECT asset_id FROM assets WHERE sha256=?', (digest,))
        if row is None or is_video_asset(catalog.connection, int(row['asset_id'])):
            return None
        asset_id = int(row['asset_id'])
        locations = catalog.read_all(
            'SELECT l.source_id,l.relative_path,l.availability,l.size,l.mtime_ns,s.display_name '
            'FROM file_locations l JOIN source_roots s ON s.source_id=l.source_id '
            'WHERE l.asset_id=? ORDER BY l.availability=\'PRESENT\' DESC,l.location_id', (asset_id,),
        )
        visible = [value for value in locations if source_id is None or value['source_id'] == source_id]
        if not visible:
            return None
        if any(self.cache.is_published(self.cache.artifact_path(spec=spec, sha256=digest)) for spec in _SPECS):
            return None
        failed: set[str] = set()
        evidence: list[tuple[Any, ...]] = []
        matches: dict[str, set[tuple[Any, ...]]] = {}
        for spec in _SPECS:
            record = _read_failure(self.cache, spec, digest)
            if (not isinstance(record, dict) or record.get('sha256') != digest
                    or record.get('processor_id') != spec.processor_id or record.get('kind') != spec.kind):
                continue
            if record.get('code') not in ('DECODE_FAILED', 'FORMAT_UNSUPPORTED'):
                continue
            retry = record.get('cr2_format_retry')
            if isinstance(retry, dict) and retry.get('succeeded') is True:
                continue
            matching = {(loc['source_id'], loc['size'], loc['mtime_ns']) for loc in visible
                        if record.get('input_size') == loc['size'] and record.get('input_mtime_ns') == loc['mtime_ns']
                        and record.get('source_id') == loc['source_id']}
            if not matching:
                continue
            failed.add(spec.kind)
            matches.setdefault(spec.kind, set()).update(matching)
            evidence.append((spec.processor_id, record.get('code'), record.get('created_at')))
        if failed != {'thumbnail', 'preview'} or not (matches['thumbnail'] & matches['preview']):
            return None
        location = visible[0]
        detail = '缩略图和预览生成失败 · 待确认'
        identity = [str(Path(catalog.data_root).resolve()), digest, [tuple(value) for value in visible], evidence]
        key = hashlib.sha256(json.dumps(identity, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()
        return {'asset_id': asset_id, 'verification_key': key, 'display_issue': True,
                'time_label': detail, 'location_count': len(locations),
                'current_location': {'source_id': location['source_id'],
                    'source_display_name': location['display_name'], 'relative_path': location['relative_path'],
                    'availability': location['availability']}}

    def close(self) -> None:
        with self._lock:
            for scan in self._scans.values():
                scan.paths.close()
            self._scans.clear()
