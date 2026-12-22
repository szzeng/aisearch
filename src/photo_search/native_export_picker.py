"""Windows Common Item Dialog with a dedicated COM apartment per picker.

No Tcl interpreter is created in the application process. The selected path remains
private and is converted immediately to a held directory grant.
"""
from __future__ import annotations

import ctypes
import multiprocessing
import os
import threading
import uuid
from ctypes import wintypes


class _Guid(ctypes.Structure):
    _fields_ = [('Data1', ctypes.c_uint32), ('Data2', ctypes.c_uint16),
                ('Data3', ctypes.c_uint16), ('Data4', ctypes.c_ubyte * 8)]


def _guid(value: str) -> _Guid:
    return _Guid.from_buffer_copy(uuid.UUID(value).bytes_le)


def _method(interface, index, result_type, *parameter_types):
    table = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    signature = ctypes.WINFUNCTYPE(result_type, ctypes.c_void_p, *parameter_types)
    return signature(table[index])


def _check_hresult(result: int, operation: str) -> None:
    if result < 0:
        raise OSError(f'{operation} failed (HRESULT 0x{result & 0xffffffff:08X})')


def _native_path_dialog(*, resume: bool, ready_event=None):
    """Run on one fresh STA thread; release all COM resources on that thread."""
    ole = ctypes.WinDLL('ole32', use_last_error=True)
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole.CoInitializeEx.restype = ctypes.c_long
    ole.CoCreateInstance.argtypes = [ctypes.POINTER(_Guid), ctypes.c_void_p, wintypes.DWORD,
                                     ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p)]
    ole.CoCreateInstance.restype = ctypes.c_long
    ole.CoUninitialize.argtypes = []
    ole.CoUninitialize.restype = None
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole.CoTaskMemFree.restype = None
    result = ole.CoInitializeEx(None, 0x2 | 0x4)  # STA; disable legacy OLE DDE.
    _check_hresult(result, 'COM initialization')
    dialog = ctypes.c_void_p()
    item = ctypes.c_void_p()
    display_name = ctypes.c_void_p()
    try:
        clsid = _guid('dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7')
        iid = _guid('d57c7288-d4ad-4768-be02-9d969532d960')
        _check_hresult(ole.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(dialog)), 'Folder dialog creation')
        options = wintypes.DWORD()
        _check_hresult(_method(dialog, 10, ctypes.c_long, ctypes.POINTER(wintypes.DWORD))(dialog, ctypes.byref(options)), 'Folder dialog options')
        options.value |= 0x20 | 0x40 | 0x800 | 0x8  # folders, filesystem, path exists, no cwd change
        _check_hresult(_method(dialog, 9, ctypes.c_long, wintypes.DWORD)(dialog, options), 'Folder dialog options')
        title = '选择之前的导出目录' if resume else '选择导出的父目录'
        _check_hresult(_method(dialog, 17, ctypes.c_long, wintypes.LPCWSTR)(dialog, title), 'Folder dialog title')

        if ready_event is not None:
            ready_event.set()
        shown = _method(dialog, 3, ctypes.c_long, wintypes.HWND)(dialog, None)
        if shown & 0xffffffff == 0x800704C7:
            return None
        _check_hresult(shown, 'Folder dialog')
        _check_hresult(_method(dialog, 20, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(dialog, ctypes.byref(item)), 'Folder selection')
        _check_hresult(_method(item, 5, ctypes.c_long, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
            item, ctypes.c_int(0x80058000).value, ctypes.byref(display_name)), 'Folder path')
        path = ctypes.wstring_at(display_name.value)
        from photo_search.native_export_files import acquire_directory

        return acquire_directory(path)
    finally:
        if display_name.value:
            ole.CoTaskMemFree(display_name)
        if item.value:
            _method(item, 2, ctypes.c_ulong)(item)
        if dialog.value:
            _method(dialog, 2, ctypes.c_ulong)(dialog)
        ole.CoUninitialize()



def _watch_parent(parent_pid):
    """Close the dialog process if its owning application exits unexpectedly."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x00100000, False, parent_pid)
    if not handle:
        os._exit(1)
    try:
        if kernel.WaitForSingleObject(handle, 0xffffffff) == 0:
            os._exit(1)
    finally:
        kernel.CloseHandle(handle)


def _picker_process(connection, resume, parent_pid, ready_event):
    threading.Thread(target=_watch_parent, args=(parent_pid,), daemon=True).start()
    grant = None
    try:
        grant = _native_path_dialog(resume=resume, ready_event=ready_event)
        if grant is None:
            connection.send(('cancelled',))
        else:
            # Hold every ancestor until the parent has acquired and verified its own handles.
            connection.send(('selected', str(grant.path), grant.identity))
            connection.recv()
    except BaseException as error:
        try:
            connection.send(('error', str(error)))
        except (BrokenPipeError, EOFError, OSError):
            pass
    finally:
        if grant is not None:
            grant.close()
        connection.close()


def _choose_directory(*, resume=False, cancel_event=None, ready_event=None, worker=_picker_process):
    event = cancel_event if cancel_event is not None else threading.Event()
    if event.is_set():
        return None
    context = multiprocessing.get_context('spawn')
    parent, child = context.Pipe(duplex=True)
    process = context.Process(target=worker, args=(child, resume, os.getpid(), ready_event),
                              name='photo-export-folder-picker', daemon=True)
    grant = None
    started = False
    try:
        try:
            process.start()
            started = True
            child.close()
            while not event.is_set():
                if parent.poll(.1):
                    try:
                        message = parent.recv()
                    except EOFError as error:
                        raise OSError('Folder dialog exited without a result') from error
                    if message[0] == 'cancelled':
                        break
                    if message[0] != 'selected':
                        raise OSError(f'Folder dialog failed: {message[1]}')
                    from photo_search.native_export_files import acquire_directory

                    grant = acquire_directory(message[1])
                    if grant.identity != tuple(message[2]):
                        raise ValueError('selected directory identity changed')
                    if event.is_set():
                        grant.close()
                        grant = None
                        break
                    parent.send(('acquired',))
                    break
                if not process.is_alive():
                    raise OSError('Folder dialog exited without a result')
        finally:
            parent.close()
            child.close()
            if started:
                process.join(.2)
                if process.is_alive():
                    process.terminate()
                    process.join(2)
                if process.is_alive():
                    process.kill()
                    process.join(2)
                process.close()
    except BaseException:
        if grant is not None:
            grant.close()
        raise
    return grant


def choose_directory(*, resume: bool = False, cancel_event=None):
    """Run the native dialog in an isolated, cancellable process."""
    return _choose_directory(resume=resume, cancel_event=cancel_event)
