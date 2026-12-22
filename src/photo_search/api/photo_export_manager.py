"""Process-local, session-scoped state for selected-original exports."""
from __future__ import annotations

import errno
import secrets
import shutil
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

from photo_search.api.errors import ApiError
from photo_search.catalog.db import Catalog
from photo_search.catalog.sqlite_io import open_readonly
from photo_search.photo_export import current_file, verified_controlled_chunks

TTL = 30 * 60
MAX_PLANS = 32
ZIP_RESERVE = 1024 * 1024 * 1024


class ExportManager:
    def __init__(self, data_root: Path, db_path: Path):
        self.data_root = Path(data_root)
        self.db_path = Path(db_path)
        self.directory = self.data_root / 'runtime' / 'photo-exports'
        self.lock = threading.RLock()
        self.plans: dict[str, dict] = {}
        self.jobs: dict[str, dict] = {}
        self._thread: threading.Thread | None = None
        self._active_file: str | None = None
        self._closed = False
        self._prepared = False
        self._folder = None
        self._picker_stop = None

    def _prune(self):
        now = time.monotonic()
        for key, plan in list(self.plans.items()):
            if now - plan['last_used'] >= TTL:
                del self.plans[key]
        for key, job in list(self.jobs.items()):
            if job['state'] in ('READY', 'FAILED', 'CANCELLED', 'EXPIRED') and now - job['updated'] >= TTL:
                if job['state'] == 'READY':
                    job['state'] = 'EXPIRED'
                if self._dispose(job):
                    del self.jobs[key]

    def _dispose(self, job: dict) -> bool:
        job['cleanup_pending'] = True
        if job.get('downloads', 0):
            return False
        try:
            job['path'].unlink(missing_ok=True)
        except OSError:
            if not self._closed and not job.get('cleanup_timer'):
                timer = threading.Timer(5.0, self._retry_cleanup, args=(job['export_id'],))
                timer.daemon = True
                job['cleanup_timer'] = timer
                timer.start()
            return False
        job['cleanup_pending'] = False
        return True

    def _retry_cleanup(self, key: str) -> None:
        with self.lock:
            job = self.jobs.get(key)
            if job is not None:
                job.pop('cleanup_timer', None)
                if job.get('cleanup_pending') and self._dispose(job) and job['state'] == 'EXPIRED':
                    self.jobs.pop(key, None)

    def add(self, owner: str, plan: dict) -> tuple[str, dict]:
        with self.lock:
            if self._closed:
                raise ApiError('EXPORT_UNAVAILABLE', 'Export service is closed', status=503)
            self._prune()
            if len(self.plans) >= MAX_PLANS:
                raise ApiError('EXPORT_BUSY', 'Too many active export plans', status=429)
            key = secrets.token_urlsafe(24)
            self.plans[key] = {'owner': owner, 'plan': plan, 'last_used': time.monotonic()}
            return key, plan

    def plan(self, owner: str, key: str) -> dict:
        with self.lock:
            self._prune()
            item = self.plans.get(key)
            if item is None or item['owner'] != owner:
                raise ApiError('EXPORT_NOT_FOUND', 'Export plan is unavailable', status=404)
            item['last_used'] = time.monotonic()
            return item['plan']

    def touch_plan(self, owner: str, key: str) -> None:
        with self.lock:
            item = self.plans.get(key)
            if item is not None and item['owner'] == owner:
                item['last_used'] = time.monotonic()

    def job(self, owner: str, key: str) -> dict:
        with self.lock:
            self._prune()
            job = self.jobs.get(key)
            if job is None or job['owner'] != owner:
                raise ApiError('EXPORT_NOT_FOUND', 'Export task is unavailable', status=404)
            return job

    def folder(self):
        with self.lock:
            if self._closed:
                raise ApiError('EXPORT_UNAVAILABLE', 'Export service is closed', status=503)
            if self._folder is None:
                from photo_search.api.native_folder_export import NativeFolderManager
                self._folder = NativeFolderManager(self)
            return self._folder

    def begin_picker(self):
        with self.lock:
            event = threading.Event()
            self._picker_stop = event
            return event

    def end_picker(self, event):
        with self.lock:
            if self._picker_stop is event:
                self._picker_stop = None

    def begin_file(self) -> str:
        with self.lock:
            if self._closed or self._active_file is not None or (self._thread is not None and self._thread.is_alive()):
                raise ApiError('EXPORT_BUSY', 'Another export is active', status=409)
            self._active_file = secrets.token_urlsafe(24)
            return self._active_file

    def end_file(self, token: str) -> None:
        with self.lock:
            if self._active_file == token:
                self._active_file = None

    def start_zip(self, owner: str, preview_id: str, request_id: str) -> dict:
        if not request_id or len(request_id) > 128:
            raise ApiError('VALIDATION_ERROR', 'A request id is required', status=422)
        with self.lock:
            self._prune()
            for job in self.jobs.values():
                if job['owner'] == owner and job['request_id'] == request_id:
                    if job['preview_id'] != preview_id:
                        raise ApiError('EXPORT_CONFLICT', 'Request id already used', status=409)
                    return job
            plan = self.plan(owner, preview_id)
            if self._closed or self._active_file is not None or (self._thread is not None and self._thread.is_alive()):
                raise ApiError('EXPORT_BUSY', 'Another export is active', status=409)
            if not plan['files']:
                raise ApiError('EXPORT_EMPTY', 'No files are available', status=409)
            self.directory.mkdir(parents=True, exist_ok=True)
            if not self._prepared:
                for stale in self.directory.glob('ps-export-*.zip'):
                    if stale.is_file() and not stale.is_symlink():
                        stale.unlink(missing_ok=True)
                self._prepared = True
            required = sum(item['size'] for item in plan['files']) + ZIP_RESERVE
            if shutil.disk_usage(self.directory).free < required:
                raise ApiError('DISK_SPACE_INSUFFICIENT', 'Not enough temporary space', status=409)
            key = secrets.token_urlsafe(24)
            job = {'export_id': key, 'owner': owner, 'request_id': request_id,
                   'preview_id': preview_id, 'state': 'RUNNING', 'completed_files': 0,
                   'total_files': len(plan['files']), 'completed_bytes': 0,
                   'total_bytes': sum(item['size'] for item in plan['files']),
                   'current_file': '', 'error': '', 'updated': time.monotonic(),
                   'download_name': datetime.now().strftime('%Y-%m-%d.zip'),
                   'path': self.directory / ('ps-export-' + secrets.token_hex(20) + '.zip'),
                   'cancel': threading.Event(), 'downloads': 0, 'cleanup_pending': False}
            self.jobs[key] = job
            self._thread = threading.Thread(target=self._run_zip, args=(job, plan),
                                            name='photo-export-zip', daemon=True)
            self._thread.start()
            return job

    def _run_zip(self, job: dict, plan: dict):
        connection = None
        worker = None
        try:
            connection = open_readonly(self.db_path, immutable=False)
            connection.isolation_level = None
            worker = Catalog(connection, db_path=self.db_path, data_root=self.data_root)
            with zipfile.ZipFile(job['path'], 'x', compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
                for planned in plan['files']:
                    if job['cancel'].is_set():
                        raise InterruptedError('cancelled')
                    current = current_file(worker, planned, job['cancel'].is_set)
                    with self.lock:
                        job['current_file'] = planned['relative_path']
                    with archive.open(planned['relative_path'], 'w', force_zip64=True) as target:
                        for chunk in verified_controlled_chunks(current['location'], current['sha256'], job['cancel'].is_set):
                            if job['cancel'].is_set():
                                raise InterruptedError('cancelled')
                            target.write(chunk)
                            with self.lock:
                                job['completed_bytes'] += len(chunk)
                    with self.lock:
                        job['completed_files'] += 1
            with self.lock:
                if job['cancel'].is_set():
                    raise InterruptedError('cancelled')
                job['state'] = 'READY'
                job['updated'] = time.monotonic()
                timer = threading.Timer(TTL, self._expire, args=(job['export_id'],))
                timer.daemon = True
                job['timer'] = timer
                timer.start()
        except Exception as error:  # failure must never leave a downloadable partial archive
            with self.lock:
                job['state'] = 'CANCELLED' if job['cancel'].is_set() else 'FAILED'
                if isinstance(error, OSError) and error.errno == errno.ENOSPC:
                    job['error'] = '临时磁盘空间不足'
                elif isinstance(error, ValueError):
                    job['error'] = '原文件或配对身份已变化'
                else:
                    job['error'] = '原文件读取或临时文件写入失败'
                job['updated'] = time.monotonic()
                self._dispose(job)
        finally:
            if worker is not None:
                worker.close()
            elif connection is not None:
                connection.close()

    def _expire(self, key: str):
        with self.lock:
            job = self.jobs.get(key)
            if job is not None and job['state'] == 'READY':
                job['state'] = 'EXPIRED'
                if self._dispose(job):
                    self.jobs.pop(key, None)

    def acquire_download(self, owner: str, key: str) -> Path:
        with self.lock:
            job = self.job(owner, key)
            if job['state'] != 'READY':
                raise ApiError('EXPORT_NOT_READY', 'ZIP is not ready', status=409)
            job['downloads'] += 1
            return job['path']

    def release_download(self, key: str) -> None:
        with self.lock:
            job = self.jobs.get(key)
            if job is None:
                return
            job['downloads'] = max(0, job['downloads'] - 1)
            if job['cleanup_pending'] and self._dispose(job) and job['state'] == 'EXPIRED':
                self.jobs.pop(key, None)

    def cancel(self, owner: str, key: str):
        with self.lock:
            job = self.job(owner, key)
            job['cancel'].set()
            if job['state'] == 'READY':
                job['state'] = 'CANCELLED'
                job['updated'] = time.monotonic()
                self._dispose(job)

    def close(self, timeout: float = 5.0) -> bool:
        with self.lock:
            self._closed = True
            if self._picker_stop is not None:
                self._picker_stop.set()
            for job in self.jobs.values():
                job['cancel'].set()
                if 'timer' in job:
                    job['timer'].cancel()
                if 'cleanup_timer' in job:
                    job['cleanup_timer'].cancel()
            thread = self._thread
            folder = self._folder
        if folder is not None and not folder.close(timeout):
            return False
        if thread is not None and thread.is_alive():
            thread.join(timeout)
            if thread.is_alive():
                return False
        with self.lock:
            if not all(self._dispose(job) for job in self.jobs.values()):
                return False
            self.jobs.clear()
            self.plans.clear()
        return True
