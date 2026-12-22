"""Bounded, read-only building blocks for selected original exports.

Output names are derived from catalog facts; they are never used to resolve input files.
"""
from __future__ import annotations

import ntpath
import re

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = re.compile(r'^(CON|PRN|AUX|NUL|CLOCK\$|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])$', re.I)


class SourceUnavailableError(ValueError):
    "A selected source is no longer available during export."


def safe_component(value: str) -> str:
    """Make a single portable output component without changing its extension."""
    name = _INVALID.sub('_', value).rstrip(' .')
    if not name or name in ('.', '..'):
        name = '_'
    if _RESERVED.fullmatch(name.partition('.')[0].rstrip(' ')):
        name = '_' + name
    return name


def validate_output_path(value: str) -> tuple[str, ...]:
    """Reject every unsafe manifest path instead of normalizing untrusted input."""
    if not isinstance(value, str) or not value or '\\' in value or ntpath.isabs(value) or ntpath.splitdrive(value)[0]:
        raise ValueError('invalid export path')
    parts = value.split('/')
    if any(not part or part in ('.', '..') or safe_component(part) != part for part in parts):
        raise ValueError('invalid export path')
    return tuple(parts)


def output_path(source_name: str, relative_path: str) -> str:
    """Create a portable relative output name from a trusted catalog location."""
    raw_parts = relative_path.replace('\\', '/').split('/')
    if not raw_parts or any(part in ('', '.', '..') for part in raw_parts):
        raise ValueError('invalid catalog path')
    if ntpath.isabs(relative_path) or ntpath.splitdrive(relative_path)[0]:
        raise ValueError('invalid catalog path')
    result = '/'.join(safe_component(part) for part in [source_name, *raw_parts])
    validate_output_path(result)
    return result


class OutputNames:
    """Reserve unique paths on case-insensitive filesystems, including directory collisions."""

    def __init__(self) -> None:
        self.files: set[str] = set()
        self.directories: set[str] = set()
        self.directory_aliases: dict[str, str] = {}

    def reserve(self, desired: str) -> str:
        parts = list(validate_output_path(desired))
        original_parts = parts.copy()
        for index in range(len(parts) - 1):
            original_key = '/'.join(original_parts[:index + 1]).casefold()
            alias = self.directory_aliases.get(original_key)
            if alias is None:
                base = parts[index]
                alias = base
                serial = 1
                while ('/'.join([*parts[:index], alias]).casefold() in self.files
                       or '/'.join([*parts[:index], alias]).casefold() in self.directories):
                    serial += 1
                    alias = f'{base} ({serial})'
                self.directory_aliases[original_key] = alias
            parts[index] = alias
        stem, suffix = ntpath.splitext(parts[-1])
        number = 1
        while True:
            candidate = '/'.join([*parts[:-1], parts[-1]])
            key = candidate.casefold()
            if key not in self.files and key not in self.directories:
                break
            number += 1
            parts[-1] = f'{stem} ({number}){suffix}'
        self.files.add(key)
        for index in range(len(parts) - 1):
            self.directories.add('/'.join(parts[:index + 1]).casefold())
        return candidate


def validate_asset_ids(ids: object) -> list[int]:
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 500
            or any(type(item) is not int or not 0 < item <= 2**63 - 1 for item in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('asset_ids must contain 1 to 500 distinct positive integers')
    return ids.copy()


def read_selection(catalog, ids: list[int], *, allow_missing: bool = False):
    """Capture selected asset/location/pair facts from one short read snapshot."""
    ids = validate_asset_ids(ids)
    marks = ','.join('?' for _ in ids)
    with catalog.read_snapshot() as connection:
        assets = connection.execute(
            f'SELECT asset_id, sha256, byte_size FROM assets WHERE asset_id IN ({marks})', ids
        ).fetchall()
        if len(assets) != len(ids) and not allow_missing:
            raise ValueError('one or more assets do not exist')
        locations = connection.execute(
            f'''SELECT l.asset_id,l.location_id,l.source_id,l.relative_path,l.path_key,l.size,
                       l.mtime_ns,l.availability,s.root_path,s.status AS source_status,s.display_name
                  FROM file_locations l JOIN source_roots s ON s.source_id=l.source_id
                 WHERE l.asset_id IN ({marks})
                 ORDER BY l.asset_id,CASE l.availability WHEN 'PRESENT' THEN 0 ELSE 1 END,l.location_id''', ids
        ).fetchall()
        pairs = connection.execute(
            f'''SELECT p.* FROM asset_live_photo_pairs p
                JOIN file_locations l ON l.location_id=p.still_location_id
                WHERE l.asset_id IN ({marks})''', ids
        ).fetchall()
        sources = connection.execute('SELECT source_id,display_name FROM source_roots').fetchall()
    return assets, locations, pairs, sources


def verified_chunks(path, *, size: int, sha256: str, mtime_ns: int):
    """Yield at most 256 KiB at a time, withholding the last chunk until verified.

    Withholding ensures an HTTP response with Content-Length cannot appear complete
    when the content hash or final file observation does not match.
    """
    import hashlib
    import os

    from photo_search.api.files import READ_CHUNK_BYTES

    expected = (int(size), int(mtime_ns))
    digest = hashlib.sha256()
    count = 0
    with open(path, 'rb') as stream:
        before = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns) != expected:
            raise ValueError('source observation changed')
        remaining = size
        pending = b''
        while remaining:
            chunk = stream.read(min(READ_CHUNK_BYTES, remaining))
            if not chunk:
                raise ValueError('source content truncated')
            digest.update(chunk)
            count += len(chunk)
            remaining -= len(chunk)
            if pending:
                yield pending
            pending = chunk
        extra = stream.read(1)
        after = os.fstat(stream.fileno())
        current = os.stat(path)
        if (extra or (after.st_size, after.st_mtime_ns) != expected
                or (current.st_size, current.st_mtime_ns) != expected
                or (after.st_dev, after.st_ino) != (current.st_dev, current.st_ino)
                or count != size or digest.hexdigest() != sha256):
            raise ValueError('source content changed')
        if pending:
            yield pending


def pair_identity(still, asset_sha: str, pair, motion) -> str:
    import hashlib
    import json

    return hashlib.sha256(json.dumps([
        still.location_id, still.source_id, asset_sha, still.size, still.mtime_ns,
        motion.source_id, motion.relative_path, str(pair['motion_revision']),
        motion.size, motion.mtime_ns, pair['parser_version'], pair['content_identifier'],
    ], ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def create_plan(catalog, ids: list[int], *, allow_missing: bool = False, cancel_check=None) -> dict:
    """Build a read-only plan using a single selected-assets database snapshot.

    The returned private location records are not suitable for a browser response.
    """
    import secrets
    from collections import Counter, defaultdict

    from photo_search.api.errors import ApiError
    from photo_search.api.files import resolve_observed_location_row
    from photo_search.catalog.errors import CatalogError
    from photo_search.refresh.live_photo import PARSER_VERSION

    ids = validate_asset_ids(ids)
    event = getattr(catalog, '_catalog_cancel_event', None)
    if cancel_check is None and event is not None:
        cancel_check = event.is_set
    assets, locations, pairs, sources = read_selection(catalog, ids, allow_missing=allow_missing)
    assets = {int(a['asset_id']): a for a in assets}
    by_asset = defaultdict(list)
    for row in locations:
        by_asset[int(row['asset_id'])].append(row)
    by_location = {int(pair['still_location_id']): pair for pair in pairs}
    source_map = {int(source['source_id']): str(source['display_name']) for source in sources}
    source_names = Counter(safe_component(name).casefold() for name in source_map.values())
    output_sources = {}
    reserved_sources = set()
    for source_id, name in sorted(source_map.items()):
        base = safe_component(name)
        desired = f'{base} ({source_id})' if source_names[base.casefold()] > 1 else base
        candidate = desired
        serial = 1
        while candidate.casefold() in reserved_sources:
            serial += 1
            candidate = f'{desired} ({serial})'
        reserved_sources.add(candidate.casefold())
        output_sources[source_id] = candidate
    names = OutputNames()
    files, skipped = [], []
    for asset_id in ids:
        if cancel_check is not None and cancel_check():
            raise InterruptedError('export cancelled')
        if asset_id not in assets:
            skipped.append({'asset_id': asset_id, 'reason': 'ASSET_NOT_FOUND'})
            continue
        asset = assets[asset_id]
        candidates = by_asset[asset_id]
        chosen = None
        for row in candidates:
            if row['availability'] != 'PRESENT' or row['source_status'] != 'ONLINE':
                continue
            if int(row['size']) != int(asset['byte_size']):
                continue
            try:
                chosen = resolve_observed_location_row(row)
                break
            except (ApiError, CatalogError, OSError):
                continue
        if chosen is None:
            skipped.append({'asset_id': asset_id, 'reason': 'SOURCE_UNAVAILABLE'})
            continue
        source_name = output_sources[chosen.source_id]
        try:
            desired_name = output_path(source_name, chosen.relative_path)
            name = names.reserve(desired_name)
        except ValueError:
            skipped.append({'asset_id': asset_id, 'reason': 'INVALID_OUTPUT_PATH'})
            continue
        entry = {'file_id': secrets.token_urlsafe(24), 'asset_id': asset_id,
                 'kind': 'original', 'relative_path': name, 'size': chosen.size,
                 'sha256': str(asset['sha256']), 'location': chosen}
        files.append(entry)
        pair = by_location.get(chosen.location_id)
        if pair is None or pair['status'] != 'READY' or pair['pair_format'] != 'APPLE':
            continue
        valid_pair = (int(pair['still_asset_id']) == asset_id
                      and int(pair['parser_version']) == PARSER_VERSION
                      and pair['still_revision'] == asset['sha256']
                      and int(pair['still_size']) == chosen.size
                      and int(pair['still_mtime_ns']) == chosen.mtime_ns
                      and pair['motion_source_id'] == chosen.source_id
                      and isinstance(pair['motion_revision'], str)
                      and bool(re.fullmatch(r'[0-9a-f]{64}', pair['motion_revision'])))
        if not valid_pair:
            skipped.append({'asset_id': asset_id, 'reason': 'LIVE_PHOTO_STALE'})
            continue
        # Resolve from the captured source facts without another per-asset catalog query.
        motion = {'location_id': chosen.location_id, 'source_id': chosen.source_id,
                  'relative_path': pair['motion_relative_path'], 'root_path': chosen.root_path,
                  'size': pair['motion_size'], 'mtime_ns': pair['motion_mtime_ns']}
        try:
            observed = resolve_observed_location_row(motion)
            # MOV remains alongside the still even when source names need sanitizing.
            filename = safe_component(ntpath.basename(observed.relative_path.replace('/', '\\')))
            motion_name = names.reserve('/'.join([*desired_name.split('/')[:-1], filename]))
        except (ApiError, CatalogError, OSError, ValueError, TypeError):
            skipped.append({'asset_id': asset_id, 'reason': 'LIVE_PHOTO_UNAVAILABLE'})
            continue
        identity = pair_identity(chosen, str(asset['sha256']), pair, observed)
        files.append({'file_id': secrets.token_urlsafe(24), 'asset_id': asset_id,
                      'kind': 'apple_motion', 'relative_path': motion_name,
                      'size': observed.size, 'sha256': str(pair['motion_revision']),
                      'location': observed, 'still_location_id': chosen.location_id,
                      'still_sha256': str(asset['sha256']), 'still_size': chosen.size,
                      'still_mtime_ns': chosen.mtime_ns, 'pair_identity': identity})
    return {'asset_ids': ids, 'files': files, 'skipped': skipped}


def open_controlled(location):
    """Open one catalog-resolved regular file, validating the actual opened target.

    Fail closed when the platform cannot identify the opened handle. No byte is read
    until the handle and the catalog observation have been checked.
    """
    import os
    import stat

    from photo_search.api.files import _reject_reparse_points, _relative_parts

    parts = _relative_parts(location.relative_path)
    _reject_reparse_points(location.root_path, parts, location_id=location.location_id)
    root = os.path.normcase(os.path.realpath(location.root_path))
    expected = os.path.normcase(os.path.normpath(os.path.join(root, *parts)))
    if os.path.commonpath((root, expected)) != root or expected == root:
        raise ValueError('source path outside root')
    if os.name == 'nt':
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                           wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        create.restype = wintypes.HANDLE
        handle = create(str(location.absolute_path), 0x80000000, 0x7, None, 3,
                        0x00200000 | 0x08000000, None)
        if handle == wintypes.HANDLE(-1).value:
            raise OSError(ctypes.get_last_error(), 'cannot open controlled file')
        try:
            info = (wintypes.DWORD * 2)()
            get_info = kernel.GetFileInformationByHandleEx
            get_info.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
            get_info.restype = wintypes.BOOL
            if not get_info(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
                raise OSError(ctypes.get_last_error(), 'cannot inspect controlled handle')
            if info[0] & 0x400:
                raise ValueError('source file is a reparse point')
            final_name = kernel.GetFinalPathNameByHandleW
            final_name.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
            final_name.restype = wintypes.DWORD
            length = final_name(handle, None, 0, 0)
            if not length:
                raise OSError(ctypes.get_last_error(), 'cannot resolve controlled handle')
            buffer = ctypes.create_unicode_buffer(length + 1)
            written = final_name(handle, buffer, len(buffer), 0)
            if not written or written >= len(buffer):
                raise OSError(ctypes.get_last_error(), 'cannot resolve controlled handle')
            actual = buffer.value
            if actual.startswith('\\\\?\\UNC\\'):
                actual = '\\\\' + actual[8:]
            elif actual.startswith('\\\\?\\'):
                actual = actual[4:]
            actual = os.path.normcase(os.path.normpath(actual))
            if actual != expected:
                raise ValueError('opened file differs from controlled path')
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            handle = None
        finally:
            if handle is not None:
                kernel.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel.CloseHandle(handle)
    else:
        if not hasattr(os, 'O_NOFOLLOW') or not os.path.isdir('/proc/self/fd'):
            raise ValueError('safe handle verification is unavailable')
        descriptor = os.open(location.absolute_path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            actual = os.path.normcase(os.path.realpath(f'/proc/self/fd/{descriptor}'))
            if actual != expected:
                raise ValueError('opened file differs from controlled path')
        except BaseException:
            os.close(descriptor)
            raise
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or (info.st_size, info.st_mtime_ns) != (location.size, location.mtime_ns):
            raise ValueError('opened file observation changed')
        _reject_reparse_points(location.root_path, parts, location_id=location.location_id)
        return os.fdopen(descriptor, 'rb')
    except BaseException:
        os.close(descriptor)
        raise


def verified_controlled_chunks(location, sha256: str, cancel_check=None):
    """Read an already-authorized location, holding the final chunk until checked."""
    import hashlib
    import os

    from photo_search.api.files import READ_CHUNK_BYTES

    with open_controlled(location) as stream:
        digest = hashlib.sha256()
        remaining = location.size
        pending = b''
        while remaining:
            if cancel_check is not None and cancel_check():
                raise InterruptedError('export cancelled')
            chunk = stream.read(min(remaining, READ_CHUNK_BYTES))
            if not chunk:
                raise ValueError('source truncated')
            digest.update(chunk)
            remaining -= len(chunk)
            if pending:
                yield pending
            pending = chunk
        if (stream.read(1) or digest.hexdigest() != sha256
                or (os.fstat(stream.fileno()).st_size, os.fstat(stream.fileno()).st_mtime_ns)
                != (location.size, location.mtime_ns)):
            raise ValueError('source content changed')
        if pending:
            yield pending


def current_file(catalog, planned: dict, cancel_check=None) -> dict:
    """Recheck exactly the selected physical location and its current pair."""
    from photo_search.api.files import resolve_observed_location_row
    from photo_search.refresh.live_photo import PARSER_VERSION

    event = getattr(catalog, '_catalog_cancel_event', None)
    if cancel_check is None and event is not None:
        cancel_check = event.is_set
    if cancel_check is not None and cancel_check():
        raise InterruptedError('export cancelled')
    old = planned['location']
    row = catalog.read_one(
        """SELECT l.location_id,l.asset_id,l.source_id,l.relative_path,l.path_key,l.size,l.mtime_ns,
                  l.availability,s.root_path,s.status AS source_status,a.sha256 AS asset_sha,a.byte_size,
                  p.still_asset_id,p.still_revision,p.still_size,p.still_mtime_ns,p.parser_version,
                  p.status,p.pair_format,p.motion_source_id,p.motion_relative_path,p.motion_revision,
                  p.motion_size,p.motion_mtime_ns,p.content_identifier
             FROM file_locations l JOIN source_roots s ON s.source_id=l.source_id
             JOIN assets a ON a.asset_id=l.asset_id
             LEFT JOIN asset_live_photo_pairs p ON p.still_location_id=l.location_id
            WHERE l.location_id=? AND l.asset_id=?""",
        (old.location_id, planned['asset_id']),
    )
    if row is None or row['availability'] != 'PRESENT' or row['source_status'] != 'ONLINE':
        raise SourceUnavailableError('source unavailable')
    if int(row['size']) != int(row['byte_size']):
        raise ValueError('source identity or pairing changed')
    still = resolve_observed_location_row(row)
    if planned['kind'] == 'original':
        location = still
        revision = str(row['asset_sha'])
    else:
        if (row['status'] != 'READY' or row['pair_format'] != 'APPLE'
                or row['still_asset_id'] != planned['asset_id'] or row['parser_version'] != PARSER_VERSION
                or row['still_revision'] != row['asset_sha'] or row['still_size'] != still.size
                or row['still_mtime_ns'] != still.mtime_ns or row['motion_source_id'] != still.source_id
                or not isinstance(row['motion_revision'], str)
                or not re.fullmatch(r'[0-9a-f]{64}', row['motion_revision'])):
            raise ValueError('source identity or pairing changed')
        location = resolve_observed_location_row({
            'location_id': still.location_id, 'source_id': still.source_id,
            'relative_path': row['motion_relative_path'], 'root_path': still.root_path,
            'size': row['motion_size'], 'mtime_ns': row['motion_mtime_ns'],
        })
        revision = str(row['motion_revision'])
        if pair_identity(still, str(row['asset_sha']), row, location) != planned['pair_identity']:
            raise ValueError('source pairing changed')
        for _ in verified_controlled_chunks(still, str(row['asset_sha']), cancel_check):
            pass
    fields = ('source_id', 'relative_path', 'root_path', 'size', 'mtime_ns')
    if (any(getattr(old, field) != getattr(location, field) for field in fields)
            or revision != planned['sha256'] or location.size != planned['size']):
        raise ValueError('source identity changed')
    return {**planned, 'location': location}
