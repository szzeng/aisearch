"""Session-bound selected media export endpoints."""
from __future__ import annotations

import asyncio
import sys
from collections import Counter
from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import FileResponse, Response

from photo_search.api.catalog_reads import _workers, run_catalog_read
from photo_search.api.errors import ApiError
from photo_search.api.files import FileStreamingResponse, _finish_worker
from photo_search.api.photo_export_manager import ExportManager
from photo_search.photo_export import (
    create_plan,
    current_file,
    validate_asset_ids,
    verified_controlled_chunks,
)

router = APIRouter(prefix='/api/v1/photo-exports', tags=['photo-export'])


class ExportFileResponse(FileStreamingResponse):
    def __init__(self, *args, export_manager, export_token, **kwargs):
        self.export_manager = export_manager
        self.export_token = export_token
        super().__init__(*args, **kwargs)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.export_manager.end_file(self.export_token)



class ExportZipResponse(FileResponse):
    def __init__(self, *args, export_manager, export_id, **kwargs):
        self.export_manager = export_manager
        self.export_id = export_id
        super().__init__(*args, **kwargs)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.export_manager.release_download(self.export_id)


def manager(request: Request) -> ExportManager:
    context = request.app.state.api
    catalog = context.service().catalog
    with context._lifecycle_lock:
        if context._closed:
            raise ApiError('EXPORT_UNAVAILABLE', 'Application is closing', status=503)
        if context._photo_export_manager is None:
            context._photo_export_manager = ExportManager(context.settings.data_root, catalog.db_path)
        return context._photo_export_manager


def owner(request: Request) -> str:
    return request.state.session.session_id


def native_folder_available() -> bool:
    if sys.platform != 'win32':
        return False
    try:
        import ctypes
        ctypes.WinDLL('ole32')
        ctypes.WinDLL('user32')
    except OSError:
        return False
    return True


def public_plan(key: str, plan: dict) -> dict:
    files = [{name: item[name] for name in ('file_id', 'asset_id', 'kind', 'relative_path', 'size', 'sha256')}
             | ({name: item[name] for name in ('pair_identity',)}
                if item['kind'] == 'apple_motion' else {}) for item in plan['files']]
    ready = {item['asset_id'] for item in files if item['kind'] == 'original'}
    return {'native_folder_available': native_folder_available(), 'preview_id': key, 'selected_count': len(plan['asset_ids']), 'ready_count': len(ready),
            'skipped_count': len(plan['asset_ids']) - len(ready),
            'companion_count': sum(item['kind'] == 'apple_motion' for item in files),
            'total_file_count': len(files), 'estimated_bytes': sum(item['size'] for item in files),
            'files': files, 'skipped': plan['skipped'],
            'skipped_reason_counts': dict(Counter(item['reason'] for item in plan['skipped']))}


@router.post('/preview')
async def preview(request: Request, payload: dict[str, Any] = Body(...)):
    try:
        ids = validate_asset_ids(payload.get('asset_ids'))
        plan = await run_catalog_read(request.app.state.api.service().catalog, create_plan, ids,
                                      allow_missing=payload.get('recovery') is True)
    except ValueError as error:
        raise ApiError('VALIDATION_ERROR', str(error), status=422) from error
    key, plan = manager(request).add(owner(request), plan)
    return public_plan(key, plan)


def _next_chunk(iterator):
    try:
        return next(iterator)
    except StopIteration:
        return None


async def _stream(iterator, mgr, token, owner_id, preview_id):
    try:
        while True:
            task = asyncio.create_task(asyncio.to_thread(_next_chunk, iterator))
            try:
                chunk = await asyncio.shield(task)
            except asyncio.CancelledError:
                await _finish_worker(task, propagate_cancel=False)
                raise
            if chunk is None:
                break
            mgr.touch_plan(owner_id, preview_id)
            yield chunk
    finally:
        try:
            await _finish_worker(asyncio.create_task(asyncio.to_thread(iterator.close)), propagate_cancel=False)
        finally:
            mgr.end_file(token)


async def _current_with_owned_slot(catalog, item):
    future, request = _workers(catalog).submit(current_file, (item,), {}, projection=False)
    wrapped = asyncio.wrap_future(future)
    try:
        return await asyncio.shield(wrapped)
    except asyncio.CancelledError:
        request.cancel()
        future.cancel()
        try:
            await _finish_worker(wrapped, propagate_cancel=False)
        except BaseException:
            pass
        raise


@router.get('/{preview_id}/files/{file_id}')
async def file_stream(request: Request, preview_id: str, file_id: str):
    mgr = manager(request)
    plan = mgr.plan(owner(request), preview_id)
    item = next((item for item in plan['files'] if item['file_id'] == file_id), None)
    if item is None:
        raise ApiError('EXPORT_NOT_FOUND', 'Export file is unavailable', status=404)
    token = mgr.begin_file()
    try:
        current = await _current_with_owned_slot(request.app.state.api.service().catalog, item)
        chunks = verified_controlled_chunks(current['location'], current['sha256'])
        if item['size'] == 0:
            operation = asyncio.create_task(asyncio.to_thread(next, chunks, None))
            await _finish_worker(operation)
            mgr.end_file(token)
            return Response(content=b'', media_type='application/octet-stream', headers={'Cache-Control': 'no-store'})
    except (ValueError, OSError) as error:
        mgr.end_file(token)
        raise ApiError('EXPORT_STALE', 'Original file is unavailable or changed', status=409) from error
    except BaseException:
        mgr.end_file(token)
        raise
    return ExportFileResponse(_stream(chunks, mgr, token, owner(request), preview_id), export_manager=mgr, export_token=token,
                              media_type='application/octet-stream', headers={'Content-Length': str(item['size']), 'Cache-Control': 'no-store'})


def job_view(job: dict) -> dict:
    return {key: job[key] for key in ('export_id', 'state', 'completed_files', 'total_files',
                                       'completed_bytes', 'total_bytes', 'current_file', 'error')}


@router.post('/{preview_id}/zip', status_code=202)
async def create_zip(request: Request, preview_id: str, payload: dict[str, Any] = Body(...)):
    value = payload.get('request_id')
    if not isinstance(value, str):
        raise ApiError('VALIDATION_ERROR', 'A request id is required', status=422)
    return job_view(manager(request).start_zip(owner(request), preview_id, value))


@router.get('/zip/{export_id}')
async def zip_status(request: Request, export_id: str):
    mgr = manager(request)
    with mgr.lock:
        return job_view(mgr.job(owner(request), export_id))


@router.get('/zip/{export_id}/download')
async def zip_download(request: Request, export_id: str):
    mgr = manager(request)
    path = mgr.acquire_download(owner(request), export_id)
    try:
        with mgr.lock:
            filename = mgr.job(owner(request), export_id)['download_name']
        return ExportZipResponse(path, export_manager=mgr, export_id=export_id, filename=filename,
                                 media_type='application/zip', headers={'Cache-Control': 'no-store'})
    except BaseException:
        mgr.release_download(export_id)
        raise


@router.post('/zip/{export_id}/cancel')
async def cancel_zip(request: Request, export_id: str):
    mgr = manager(request)
    mgr.cancel(owner(request), export_id)
    with mgr.lock:
        return job_view(mgr.job(owner(request), export_id))


def _folder_view(job):
    keys = ('export_id', 'state', 'completed_files', 'total_files', 'completed_bytes',
            'total_bytes', 'current_file', 'error', 'issues', 'directory_name')
    return {key: job.get(key, '' if key not in ('issues',) else []) for key in keys}


@router.get('/folder/capabilities')
async def folder_capabilities():
    return {'available': native_folder_available()}


async def _folder_pick_and_start(request, payload, *, resume):
    if not native_folder_available():
        raise ApiError('EXPORT_UNAVAILABLE', 'Native folder export requires Windows and the system picker', status=409)
    request_id = payload.get('request_id')
    if not isinstance(request_id, str) or not request_id or len(request_id) > 128:
        raise ApiError('VALIDATION_ERROR', 'A request id is required', status=422)
    mgr = manager(request)
    folder = mgr.folder()
    plan_id = None if resume else payload.get('preview_id')
    if not resume and not isinstance(plan_id, str):
        raise ApiError('VALIDATION_ERROR', 'A preview id is required', status=422)
    copy_conflicts = payload.get('copy_conflicts') is True
    previous = folder.find_request(owner(request), request_id, resume, plan_id, copy_conflicts)
    if previous is not None:
        return _folder_view(previous)
    plan = None
    if not resume:
        plan = mgr.plan(owner(request), plan_id)
        if not plan['files']:
            raise ApiError('EXPORT_EMPTY', 'No files are available', status=409)
    token = mgr.begin_file()
    try:
        from photo_search.native_export_picker import choose_directory

        picker_stop = mgr.begin_picker()
        operation = asyncio.create_task(asyncio.to_thread(choose_directory, resume=resume, cancel_event=picker_stop))
        try:
            try:
                selected = await asyncio.shield(operation)
            except asyncio.CancelledError:
                picker_stop.set()
                cancelled_selection = await _finish_worker(operation, propagate_cancel=False)
                if hasattr(cancelled_selection, 'close'):
                    cancelled_selection.close()
                raise
        finally:
            mgr.end_picker(picker_stop)
        if not selected:
            mgr.end_file(token)
            return {'state': 'CANCELLED_SELECTION'}
        if isinstance(selected, str):
            from photo_search.native_export_files import acquire_directory
            selected = await asyncio.to_thread(acquire_directory, selected)
        try:
            job = folder.start(owner(request), token, selected, plan, resume=resume,
                               copy_conflicts=copy_conflicts, request_id=request_id, preview_id=plan_id)
        except BaseException:
            selected.close()
            raise
        return _folder_view(job)
    except BaseException:
        mgr.end_file(token)
        raise


@router.post('/folder/start')
async def folder_start(request: Request, payload: dict[str, Any] = Body(...)):
    return await _folder_pick_and_start(request, payload, resume=False)


@router.post('/folder/resume')
async def folder_resume(request: Request, payload: dict[str, Any] = Body(...)):
    return await _folder_pick_and_start(request, payload, resume=True)


@router.get('/folder/status/{export_id}')
async def folder_status(request: Request, export_id: str):
    folder = manager(request).folder()
    with folder.lock:
        return _folder_view(folder.get(owner(request), export_id))


@router.post('/folder/status/{export_id}/stop')
async def folder_stop(request: Request, export_id: str, payload: dict[str, Any] = Body(...)):
    folder = manager(request).folder()
    folder.stop(owner(request), export_id, cancelled=payload.get('cancel') is True)
    with folder.lock:
        return _folder_view(folder.get(owner(request), export_id))
