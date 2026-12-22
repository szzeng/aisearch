"""Native folder picker thread, cancellation and Windows GUI lifecycle checks."""
from __future__ import annotations

import sys
import threading

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows native picker')


def _selected_worker(connection, resume, parent_pid, ready_event):
    import os

    from photo_search.native_export_files import acquire_directory

    grant = acquire_directory(os.environ['PHOTO_TEST_PICKER_PATH'])
    try:
        connection.send(('selected', str(grant.path), grant.identity))
        connection.recv()
    finally:
        grant.close()
        connection.close()


def _mismatch_worker(connection, resume, parent_pid, ready_event):
    import os

    from photo_search.native_export_files import acquire_directory

    grant = acquire_directory(os.environ['PHOTO_TEST_PICKER_PATH'])
    try:
        connection.send(('selected', str(grant.path), (0, 'wrong')))
        connection.recv()
    except EOFError:
        pass
    finally:
        grant.close()
        connection.close()


def _blocked_worker(connection, resume, parent_pid, ready_event):
    import time
    ready_event.set()
    time.sleep(60)


def _error_worker(connection, resume, parent_pid, ready_event):
    connection.send(('error', 'synthetic failure'))
    connection.close()


def test_picker_transfers_held_directory(monkeypatch, tmp_path):
    from photo_search import native_export_picker

    monkeypatch.setenv('PHOTO_TEST_PICKER_PATH', str(tmp_path))
    grant = native_export_picker._choose_directory(resume=True, worker=_selected_worker)
    try:
        assert grant.path == tmp_path
        assert grant.identity
    finally:
        grant.close()


def test_picker_rejects_changed_identity(monkeypatch, tmp_path):
    from photo_search import native_export_picker

    monkeypatch.setenv('PHOTO_TEST_PICKER_PATH', str(tmp_path))
    with pytest.raises(ValueError, match='identity changed'):
        native_export_picker._choose_directory(worker=_mismatch_worker)


def test_cleanup_error_releases_directory(monkeypatch):
    from photo_search import native_export_files, native_export_picker

    class Grant:
        identity = (1, 'id')
        closed = False
        def close(self):
            self.closed = True

    class Pipe:
        def close(self):
            pass
        def poll(self, timeout):
            return True
        def recv(self):
            return ('selected', 'synthetic', (1, 'id'))
        def send(self, value):
            pass

    class Process:
        def start(self):
            pass
        def join(self, timeout):
            pass
        def is_alive(self):
            return False
        def close(self):
            raise OSError('synthetic cleanup failure')

    class Context:
        def Pipe(self, duplex):
            return Pipe(), Pipe()
        def Process(self, **kwargs):
            return Process()

    grant = Grant()
    monkeypatch.setattr(native_export_picker.multiprocessing, 'get_context', lambda method: Context())
    monkeypatch.setattr(native_export_files, 'acquire_directory', lambda path: grant)
    with pytest.raises(OSError, match='synthetic cleanup failure'):
        native_export_picker.choose_directory()
    assert grant.closed


def test_picker_already_cancelled_never_opens_window():
    from photo_search import native_export_picker

    event = threading.Event()
    event.set()
    assert native_export_picker.choose_directory(cancel_event=event) is None


def test_picker_terminates_blocked_process():
    import multiprocessing
    import time

    from photo_search import native_export_picker

    ready = multiprocessing.get_context('spawn').Event()
    cancel = threading.Event()
    def stop():
        assert ready.wait(10)
        cancel.set()
    thread = threading.Thread(target=stop)
    thread.start()
    started = time.monotonic()
    assert native_export_picker._choose_directory(cancel_event=cancel, ready_event=ready, worker=_blocked_worker) is None
    thread.join()
    assert time.monotonic() - started < 10


def test_picker_propagates_worker_error():
    from photo_search import native_export_picker

    with pytest.raises(OSError, match='synthetic failure'):
        native_export_picker._choose_directory(worker=_error_worker)


def test_watcher_exits_when_parent_exits(tmp_path):
    import ctypes
    import os
    import subprocess
    from ctypes import wintypes
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2]
    pid_file = tmp_path / 'watcher.pid'
    env = os.environ.copy()
    env['PYTHONPATH'] = str(repo / 'src')
    process = subprocess.run([sys.executable, str(repo / 'tests/fixtures/photo_export/native_picker_parent_exit.py'),
                              str(pid_file)], cwd=repo, env=env, capture_output=True, timeout=20, check=False)
    assert process.returncode == 0, process.stderr
    pid = int(pid_file.read_text(encoding='ascii'))
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if handle:
        try:
            assert kernel.WaitForSingleObject(handle, 5000) == 0
        finally:
            kernel.CloseHandle(handle)


def test_native_dialog_cancel_and_gc_in_hidden_desktop(tmp_path):
    import ctypes
    import os
    import subprocess
    import uuid
    from ctypes import wintypes
    from pathlib import Path

    user = ctypes.WinDLL('user32', use_last_error=True)
    user.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPVOID,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID]
    user.CreateDesktopW.restype = wintypes.HANDLE
    user.CloseDesktop.argtypes = [wintypes.HANDLE]
    user.CloseDesktop.restype = wintypes.BOOL
    name = 'PhotoExportTest_' + uuid.uuid4().hex
    desktop = user.CreateDesktopW(name, None, None, 0, 0x000F01FF, None)
    if not desktop:
        pytest.skip(f'Cannot create isolated Windows desktop: {ctypes.get_last_error()}')
    try:
        repo = Path(__file__).resolve().parents[2]
        env = os.environ.copy()
        env['PYTHONPATH'] = str(repo / 'src')
        env['PYTHONUTF8'] = '1'
        startup = subprocess.STARTUPINFO()
        startup.lpDesktop = name
        process = subprocess.run([sys.executable, str(repo / 'tests/fixtures/photo_export/native_picker_child.py')],
                                 cwd=repo, env=env, capture_output=True, text=True, timeout=60,
                                 startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW, check=False)
        assert process.returncode == 0, f'exit={process.returncode}: {process.stderr}'
        assert 'three native picker cancellations survived' in process.stdout
    finally:
        user.CloseDesktop(desktop)
