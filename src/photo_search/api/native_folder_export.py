"""One native folder export worker; task state is stored in the chosen folder."""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import secrets
import threading
from datetime import datetime, timezone

from photo_search.api.errors import ApiError
from photo_search.catalog.db import Catalog
from photo_search.catalog.errors import CatalogError
from photo_search.catalog.sqlite_io import open_readonly
from photo_search.photo_export import (
    OutputNames,
    SourceUnavailableError,
    create_plan,
    current_file,
    validate_asset_ids,
    validate_output_path,
    verified_controlled_chunks,
)

MANIFEST = 'photo-export-manifest.json'
STATES = frozenset(('PENDING', 'WRITING', 'COMPLETE', 'FAILED', 'SKIPPED', 'CONFLICT'))
PUBLIC_KEYS = ('asset_id', 'kind', 'relative_path', 'size', 'sha256', 'pair_identity')


def _aggregate_skipped(items):
    """Keep at most one stable reason per selected asset, including companions."""
    by_asset = {}
    for item in items:
        asset_id = item['asset_id']
        if asset_id not in by_asset:
            by_asset[asset_id] = {'asset_id': asset_id, 'reason': item['reason']}
    return list(by_asset.values())


def _public_file(item):
    return {key: item[key] for key in PUBLIC_KEYS if key in item} | {'state': 'PENDING'}


def _identity(file, fresh):
    if any(file.get(key) != fresh.get(key) for key in ('asset_id', 'kind', 'size', 'sha256', 'pair_identity')):
        return False
    canonical = validate_output_path(fresh['relative_path'])
    candidate = validate_output_path(file['relative_path'])
    base = file.get('base_relative_path')
    original = validate_output_path(base) if base is not None else candidate
    # Only the first output component is derived from the mutable source name.
    if len(canonical) < 2 or len(original) != len(canonical) or original[1:] != canonical[1:]:
        return False
    if base is None:
        return True
    if len(original) != len(candidate):
        return False
    number = r' \((?:[2-9]|[1-9][0-9]+)\)'
    for old, new in zip(original[:-1], candidate[:-1], strict=True):
        if old != new and not re.fullmatch(re.escape(old) + number, new):
            return False
    stem, extension = os.path.splitext(original[-1])
    return (candidate[-1] == original[-1] or
            bool(re.fullmatch(re.escape(stem) + number + re.escape(extension), candidate[-1])))


class _RestoreSourceError(Exception):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def _source_reason(error):
    if isinstance(error, SourceUnavailableError):
        return 'SOURCE_UNAVAILABLE'
    if isinstance(error, ValueError):
        return 'IDENTITY_CHANGED'
    code = getattr(error, 'code', None)
    if code in ('INPUT_UNSTABLE', 'ASSET_SIZE_MISMATCH', 'STALE_INPUT_REVISION'):
        return 'IDENTITY_CHANGED'
    return 'SOURCE_UNAVAILABLE'


def _restore_source_chunks(chunks):
    try:
        yield from chunks
    except InterruptedError:
        raise
    except (ApiError, CatalogError, ValueError, OSError) as error:
        raise _RestoreSourceError(_source_reason(error)) from error


def _manifest_read(root, root_identity):
    from photo_search.native_export_files import manifest_backups, open_existing, write_manifest

    recovered = False
    try:
        stack, stream = open_existing(root, MANIFEST, root_identity=root_identity)
    except FileNotFoundError:
        backups = manifest_backups(root, root_identity=root_identity)
        if len(backups) > 1000:
            raise ValueError('导出清单备份过多') from None
        candidates = []
        for name in backups:
            try:
                previous_stack, previous_stream = open_existing(root, name, root_identity=root_identity)
                with previous_stack:
                    previous_content = previous_stream.read(4 * 1024 * 1024 + 1)
                if len(previous_content) > 4 * 1024 * 1024:
                    continue
                previous = json.loads(previous_content)
                generation = previous.get('generation', 0) if isinstance(previous, dict) else None
                if type(generation) is int and 0 <= generation < 2**63:
                    candidates.append((generation, name))
            except (OSError, ValueError, UnicodeError):
                continue
        candidates.sort(reverse=True)
        if not candidates or (len(candidates) > 1 and candidates[0][0] == candidates[1][0]):
            raise ValueError('找不到唯一可恢复的导出清单') from None
        stack, stream = open_existing(root, candidates[0][1], root_identity=root_identity)
        recovered = True
    with stack:
        info = os.fstat(stream.fileno())
        content = stream.read(4 * 1024 * 1024 + 1)
    if len(content) > 4 * 1024 * 1024:
        raise ValueError('导出清单过大')
    manifest = json.loads(content)
    if (not isinstance(manifest, dict) or type(manifest.get('format_version')) is not int
            or manifest.get('format_version') != 1
            or manifest.get('state') not in ('RUNNING', 'PAUSED', 'PARTIAL', 'COMPLETED', 'CANCELLED')):
        raise ValueError('导出清单版本无效')
    generation = manifest.get('generation', 0)
    if type(generation) is not int or not 0 <= generation < 2**63 - 1:
        raise ValueError('导出清单版本序号无效')
    ids = validate_asset_ids(manifest.get('asset_ids'))
    export_id = manifest.get('export_id')
    files = manifest.get('files')
    if not isinstance(export_id, str) or not re.fullmatch(r'[a-zA-Z0-9-]{16,100}', export_id):
        raise ValueError('导出清单身份无效')
    if not isinstance(files, list) or len(files) > 1000 or not isinstance(manifest.get('skipped'), list):
        raise ValueError('导出清单文件列表无效')
    if len(manifest['skipped']) > len(ids) or any(
        not isinstance(item, dict) or type(item.get('asset_id')) is not int
        or item['asset_id'] not in ids or not isinstance(item.get('reason'), str)
        or len(item['reason']) > 100 for item in manifest['skipped']
    ):
        raise ValueError('导出清单跳过项目无效')
    if len({item['asset_id'] for item in manifest['skipped']}) != len(manifest['skipped']):
        raise ValueError('导出清单跳过项目重复')
    used, directories, identities = set(), set(), set()
    for file in files:
        if not isinstance(file, dict) or type(file.get('asset_id')) is not int or file['asset_id'] not in ids:
            raise ValueError('导出清单资产无效')
        if file.get('kind') not in ('original', 'apple_motion') or file.get('state') not in STATES:
            raise ValueError('导出清单状态无效')
        if type(file.get('size')) is not int or file['size'] < 0 or not isinstance(file.get('sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', file['sha256']):
            raise ValueError('导出清单文件身份无效')
        if 'restore_missing' in file and type(file['restore_missing']) is not bool:
            raise ValueError('导出清单恢复状态无效')
        if file['kind'] == 'apple_motion' and (
            not isinstance(file.get('pair_identity'), str) or not re.fullmatch(r'[0-9a-f]{64}', file['pair_identity'])
        ):
            raise ValueError('导出清单配对身份无效')
        parts = validate_output_path(file.get('relative_path'))
        if 'base_relative_path' in file:
            validate_output_path(file['base_relative_path'])
        key = '/'.join(parts).casefold()
        identity = (file['asset_id'], file['kind'])
        if key in used or key in directories or identity in identities or key == MANIFEST.casefold():
            raise ValueError('导出清单目标重复')
        for index in range(1, len(parts)):
            prefix = '/'.join(parts[:index]).casefold()
            if prefix in used:
                raise ValueError('导出清单目录冲突')
            directories.add(prefix)
        used.add(key)
        identities.add(identity)
        if file['state'] == 'COMPLETE' and (file.get('target_size') != file['size'] or type(file.get('target_mtime_ns')) is not int):
            raise ValueError('导出清单完成状态无效')
    if recovered:
        info = write_manifest(root, content, root_identity=root_identity)
    snapshot = (content, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    return manifest, snapshot


def _save(root, identity, manifest, job):
    from photo_search.native_export_files import write_manifest

    generation = manifest.get('generation', 0)
    if type(generation) is not int or not 0 <= generation < 2**63 - 2:
        raise ValueError('导出清单版本序号无效')
    manifest['generation'] = generation + 1
    payload = json.dumps(manifest, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    info = write_manifest(root, payload, root_identity=identity, expected=job.get('_manifest_snapshot'))
    job['_manifest_snapshot'] = (payload, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _observed(root, identity, file, *, digest=False, cancel_check=None):
    from photo_search.native_export_files import open_existing

    stack, stream = open_existing(root, file['relative_path'], root_identity=identity)
    with stack:
        before = os.fstat(stream.fileno())
        if digest:
            hasher = hashlib.sha256()
            for chunk in iter(lambda: stream.read(256 * 1024), b''):
                if cancel_check is not None and cancel_check():
                    raise InterruptedError('export cancelled')
                hasher.update(chunk)
            if hasher.hexdigest() != file['sha256']:
                raise ValueError('目标内容与原文件不一致')
        after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('目标文件已改变')
        return after


def _copy_name(file, occupied, root, identity):
    from photo_search.native_export_files import target_exists
    base = file.get('base_relative_path') or file['relative_path']
    directory, _, _ = file['relative_path'].rpartition('/')
    _, _, name = base.rpartition('/')
    stem, extension = os.path.splitext(name)
    serial = 2
    while serial <= 1000:
        candidate = (directory + '/' if directory else '') + f'{stem} ({serial}){extension}'
        key = candidate.casefold()
        conflicts = any(key == existing or key.startswith(existing + '/') or existing.startswith(key + '/')
                        for existing in occupied)
        if not conflicts and not target_exists(root, candidate, root_identity=identity):
            file['base_relative_path'] = base
            file['relative_path'] = candidate
            occupied.add(candidate.casefold())
            return
        serial += 1
    raise ValueError('无法找到可用的副本名称')


class NativeFolderManager:
    def __init__(self, exports):
        self.exports = exports
        self.lock = threading.RLock()
        self.jobs = {}
        self.thread = None
        self.closed = False

    def start(self, owner, token, selected, plan=None, *, resume=False, copy_conflicts=False, request_id="", preview_id=None):
        with self.lock:
            if self.closed or (self.thread is not None and self.thread.is_alive()):
                raise ApiError('EXPORT_BUSY', 'Another folder export is active', status=409)
            if len(self.jobs) >= 32:
                finished = next((key for key, item in self.jobs.items() if item['state'] != 'RUNNING'), None)
                if finished is None:
                    raise ApiError('EXPORT_BUSY', 'Too many active folder tasks', status=429)
                del self.jobs[finished]
            key = secrets.token_urlsafe(24)
            job = {'export_id': key, 'owner': owner, 'request_id': request_id, 'resume': resume, 'preview_id': preview_id, 'copy_conflicts': copy_conflicts, 'state': 'RUNNING', 'completed_files': 0,
                   'total_files': 0, 'completed_bytes': 0, 'total_bytes': 0, 'current_file': '',
                   'error': '', 'issues': [], 'stop': threading.Event(), 'cancelled': False}
            self.jobs[key] = job
            self.thread = threading.Thread(target=self._run, args=(job, token, selected, plan, resume, copy_conflicts),
                                           name='photo-export-folder', daemon=True)
            self.thread.start()
            return job

    def find_request(self, owner, request_id, resume, preview_id, copy_conflicts):
        with self.lock:
            for job in self.jobs.values():
                if job['owner'] == owner and job['request_id'] == request_id:
                    if job['resume'] != resume or job['preview_id'] != preview_id or job['copy_conflicts'] != copy_conflicts:
                        raise ApiError('EXPORT_CONFLICT', 'Request id already used', status=409)
                    return job
            return None

    def get(self, owner, key):
        with self.lock:
            job = self.jobs.get(key)
            if job is None or job['owner'] != owner:
                raise ApiError('EXPORT_NOT_FOUND', 'Folder export task is unavailable', status=404)
            return job

    def stop(self, owner, key, cancelled=False):
        with self.lock:
            job = self.get(owner, key)
            job['cancelled'] = bool(cancelled)
            job['stop'].set()
            return job

    def close(self, timeout=5.0):
        with self.lock:
            self.closed = True
            for job in self.jobs.values():
                job['stop'].set()
            thread = self.thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)
            if thread.is_alive():
                return False
        return True

    def _progress(self, job, manifest, current=''):
        complete = [file for file in manifest['files'] if file['state'] == 'COMPLETE']
        with self.lock:
            job['total_files'] = len(manifest['files'])
            job['completed_files'] = len(complete)
            job['total_bytes'] = sum(file['size'] for file in manifest['files'])
            job['completed_bytes'] = sum(file['size'] for file in complete)
            job['current_file'] = current
            job['issues'] = [{'relative_path': file['relative_path'], 'reason': file.get('reason', file['state'])}
                             for file in manifest['files'] if file['state'] in ('FAILED', 'SKIPPED', 'CONFLICT')]
            job['issues'] += list(manifest['skipped'])

    def _run(self, job, token, selected, plan, resume, copy_conflicts):
        from photo_search.native_export_files import make_export_directory, publish_new

        connection = None
        worker = None
        manifest = None
        root = None
        identity = None
        try:
            grant = selected if resume else make_export_directory(selected)
            root, identity = grant.path, grant.identity
            connection = open_readonly(self.exports.db_path, immutable=False)
            connection.isolation_level = None
            worker = Catalog(connection, db_path=self.exports.db_path, data_root=self.exports.data_root)
            with self.lock:
                job['directory_name'] = root.name
            if resume:
                manifest, job['_manifest_snapshot'] = _manifest_read(root, identity)
                plan = create_plan(worker, manifest['asset_ids'], allow_missing=True, cancel_check=job['stop'].is_set)
            else:
                manifest = {'format_version': 1, 'export_id': secrets.token_hex(24),
                            'created_at': datetime.now(timezone.utc).isoformat(), 'state': 'RUNNING',
                            'asset_ids': plan['asset_ids'], 'skipped': _aggregate_skipped(plan['skipped']),
                            'files': [_public_file(file) for file in plan['files']]}
                _save(root, identity, manifest, job)
            fresh = {(item['asset_id'], item['kind']): item for item in plan['files']}
            occupied = {file['relative_path'].casefold() for file in manifest['files']}
            unresolved = []
            for file in manifest['files']:
                if job['stop'].is_set():
                    raise InterruptedError('export cancelled')
                current = fresh.get((file['asset_id'], file['kind']))
                matches = current is not None and _identity(file, current)
                if file['state'] == 'COMPLETE':
                    try:
                        observation = _observed(root, identity, file)
                        if observation.st_size != file['size'] or observation.st_mtime_ns != file['target_mtime_ns']:
                            raise ValueError('目标文件已被修改')
                        if current is not None and not matches:
                            raise ValueError('原始身份或目标路径已变化')
                        if current is None:
                            unresolved.append({'asset_id': file['asset_id'], 'reason': 'SOURCE_UNAVAILABLE'})
                        continue
                    except FileNotFoundError:
                        file['restore_missing'] = True
                        file['state'] = 'PENDING'
                        for key in ('target_size', 'target_mtime_ns', 'reason'):
                            file.pop(key, None)
                    except (OSError, ValueError) as error:
                        file['state'], file['reason'] = 'CONFLICT', str(error) if isinstance(error, ValueError) else '已完成文件不可读取'
                if file['state'] == 'WRITING':
                    try:
                        observation = _observed(root, identity, file, digest=True, cancel_check=job['stop'].is_set)
                        if observation.st_size == file['size']:
                            if current is not None and not matches:
                                raise ValueError('原始身份或目标路径已变化')
                            file.update(state='COMPLETE', target_size=observation.st_size, target_mtime_ns=observation.st_mtime_ns)
                            file.pop('reason', None)
                            file.pop('restore_missing', None)
                            if current is None:
                                unresolved.append({'asset_id': file['asset_id'], 'reason': 'SOURCE_UNAVAILABLE'})
                            continue
                    except InterruptedError:
                        raise
                    except FileNotFoundError:
                        pass
                    except (OSError, ValueError):
                        file['state'], file['reason'] = 'CONFLICT', '未完成目标已存在或发生变化'
                if not matches:
                    if file['state'] != 'CONFLICT':
                        file['state'], file['reason'] = 'SKIPPED', '原始文件或配对身份已变化或不可用'
                    unresolved.append({'asset_id': file['asset_id'],
                                       'reason': 'SOURCE_UNAVAILABLE' if current is None else 'IDENTITY_CHANGED'})
                    continue
                if file['state'] == 'CONFLICT' and copy_conflicts:
                    _copy_name(file, occupied, root, identity)
                    file['state'] = 'PENDING'
                elif file['state'] not in ('COMPLETE', 'CONFLICT'):
                    file['state'] = 'PENDING'
            known = {(item['asset_id'], item['kind']) for item in manifest['files']}
            allocator = OutputNames()
            for existing in manifest['files']:
                if allocator.reserve(existing['relative_path']) != existing['relative_path']:
                    raise ValueError('导出清单目标冲突')
            for item in plan['files']:
                if (item['asset_id'], item['kind']) not in known:
                    file = _public_file(item)
                    allocated = allocator.reserve(file['relative_path'])
                    if allocated != file['relative_path']:
                        file['base_relative_path'] = file['relative_path']
                        file['relative_path'] = allocated
                    occupied.add(file['relative_path'].casefold())
                    manifest['files'].append(file)
            manifest['skipped'] = _aggregate_skipped(list(plan['skipped']) + unresolved)
            manifest['state'] = 'RUNNING'
            _save(root, identity, manifest, job)
            self._progress(job, manifest)
            for file in manifest['files']:
                if job['stop'].is_set():
                    break
                if file['state'] != 'PENDING':
                    continue
                planned = fresh.get((file['asset_id'], file['kind']))
                if planned is None or not _identity(file, planned):
                    file['state'], file['reason'] = 'SKIPPED', '原始身份已变化'
                    _save(root, identity, manifest, job)
                    continue
                file['state'] = 'WRITING'
                file.pop('reason', None)
                _save(root, identity, manifest, job)
                self._progress(job, manifest, file['relative_path'])
                try:
                    try:
                        current = current_file(worker, planned, job['stop'].is_set)
                    except InterruptedError:
                        raise
                    except (ApiError, CatalogError, ValueError, OSError) as error:
                        if file.get('restore_missing') is True:
                            raise _RestoreSourceError(_source_reason(error)) from error
                        raise
                    chunks = verified_controlled_chunks(current['location'], current['sha256'], job['stop'].is_set)
                    if file.get('restore_missing') is True:
                        chunks = _restore_source_chunks(chunks)
                    complete_bytes = sum(item['size'] for item in manifest['files'] if item['state'] == 'COMPLETE')
                    def progress_chunks():
                        count = 0
                        for chunk in chunks:
                            count += len(chunk)
                            with self.lock:
                                job['completed_bytes'] = complete_bytes + count
                            yield chunk
                    result = publish_new(root, file['relative_path'], progress_chunks(),
                                         cancel_check=job['stop'].is_set, root_identity=identity)
                    file.update(state='COMPLETE', target_size=result.st_size, target_mtime_ns=result.st_mtime_ns)
                    file.pop('restore_missing', None)
                except InterruptedError:
                    file['state'], file['reason'] = 'PENDING', '已暂停'
                    break
                except _RestoreSourceError as error:
                    file['state'], file['reason'] = 'SKIPPED', '原文件或配对身份不可用或已变化'
                    manifest['skipped'] = _aggregate_skipped(
                        manifest['skipped'] + [{'asset_id': file['asset_id'], 'reason': error.reason}])
                except (ApiError, CatalogError, ValueError) as error:
                    file['state'] = 'FAILED'
                    file['reason'] = ('目标目录身份或目标路径已变化'
                                      if file.get('restore_missing') is True and isinstance(error, ValueError)
                                      else '原文件或配对身份不可用或已变化')
                except OSError as error:
                    if getattr(error, 'winerror', None) in (80, 183):
                        file['state'], file['reason'] = 'CONFLICT', '目标已存在，未覆盖'
                    else:
                        if getattr(error, 'winerror', None) in (1, 17, 50, 87):
                            reason = '目标文件系统不支持安全提交，未覆盖原文件'
                        else:
                            reason = '目标写入失败，请检查空间或权限'
                        file['state'], file['reason'] = 'FAILED', reason
                        job['stop'].set()
                _save(root, identity, manifest, job)
                self._progress(job, manifest)
            if job['stop'].is_set():
                manifest['state'] = 'CANCELLED' if job['cancelled'] else 'PAUSED'
            elif all(file['state'] == 'COMPLETE' for file in manifest['files']) and not manifest['skipped']:
                manifest['state'] = 'COMPLETED'
            else:
                manifest['state'] = 'PARTIAL'
            _save(root, identity, manifest, job)
            self._progress(job, manifest)
            with self.lock:
                job['state'] = manifest['state']
        except InterruptedError:
            try:
                if manifest is not None and root is not None and '_manifest_snapshot' in job:
                    manifest['state'] = 'CANCELLED' if job['cancelled'] else 'PAUSED'
                    _save(root, identity, manifest, job)
                    self._progress(job, manifest)
                with self.lock:
                    job['state'] = 'CANCELLED' if job['cancelled'] else 'PAUSED'
            except Exception:
                with self.lock:
                    job['state'] = 'FAILED'
                    job['error'] = '无法保存暂停状态；已有文件已保留。'
        except Exception as error:
            with self.lock:
                job['state'] = 'FAILED'
                if isinstance(error, PermissionError):
                    reason = '目标目录不可写或权限已撤销'
                elif isinstance(error, OSError) and (error.errno == errno.ENOSPC or getattr(error, 'winerror', None) == 112):
                    reason = '目标磁盘空间不足'
                elif isinstance(error, ValueError):
                    reason = '清单无效或目标目录身份已变化'
                else:
                    reason = '目录不可用或文件操作失败'
                job['error'] = '导出暂停：' + reason + '；已有文件已保留。'
        finally:
            try:
                if worker is not None:
                    worker.close()
                elif connection is not None:
                    connection.close()
            finally:
                if 'grant' in locals():
                    grant.close()
                else:
                    selected.close()
                self.exports.end_file(token)
