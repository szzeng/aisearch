"""Windows destination primitives for native, no-replacement exports.

The picker supplies the root; no HTTP client supplies filesystem paths. Directory
handles deny delete sharing while the operation is live, so checked components
cannot be replaced by junctions between verification and publication.
"""
from __future__ import annotations

import ctypes
import msvcrt
import os
import secrets
import stat
from contextlib import ExitStack
from ctypes import wintypes
from pathlib import Path

from photo_search.photo_export import validate_output_path

_KERNEL = ctypes.WinDLL('kernel32', use_last_error=True)
_CREATE = _KERNEL.CreateFileW
_CREATE.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_CREATE.restype = wintypes.HANDLE
_CLOSE = _KERNEL.CloseHandle
_CLOSE.argtypes = [wintypes.HANDLE]
_CLOSE.restype = wintypes.BOOL
_INFO = _KERNEL.GetFileInformationByHandleEx
_INFO.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
_INFO.restype = wintypes.BOOL
_SET = _KERNEL.SetFileInformationByHandle
_SET.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
_SET.restype = wintypes.BOOL
_INVALID = wintypes.HANDLE(-1).value
_DIRECTORY = 0x10
_REPARSE = 0x400
_SHARE_READ_WRITE = 0x3
_BACKUP_AND_OPEN_REPARSE = 0x02000000 | 0x00200000


def _error(message: str) -> OSError:
    return ctypes.WinError(ctypes.get_last_error(), message)


def _directory_handle(path: Path) -> int:
    handle = _CREATE(str(path), 0x81, _SHARE_READ_WRITE, None, 3, _BACKUP_AND_OPEN_REPARSE, None)
    if handle == _INVALID:
        raise _error('cannot open export directory')
    try:
        info = (wintypes.DWORD * 2)()
        if not _INFO(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise _error('cannot inspect export directory')
        if not info[0] & _DIRECTORY or info[0] & _REPARSE:
            raise ValueError('export directory is not a regular directory')
        return handle
    except BaseException:
        _CLOSE(handle)
        raise


def _open_relative(parent: int, name: str, *, access: int, share: int, disposition: int,
                   options: int, attributes: int) -> int:
    """Resolve one component from an open directory; reject every reparse traversal."""
    if not name or '/' in name or '\\' in name or name in ('.', '..'):
        raise ValueError('invalid relative component')
    ntdll = ctypes.WinDLL('ntdll', use_last_error=True)

    class UnicodeString(ctypes.Structure):
        _fields_ = [('Length', wintypes.USHORT), ('MaximumLength', wintypes.USHORT), ('Buffer', wintypes.LPWSTR)]

    class ObjectAttributes(ctypes.Structure):
        _fields_ = [('Length', wintypes.ULONG), ('RootDirectory', wintypes.HANDLE),
                    ('ObjectName', ctypes.POINTER(UnicodeString)), ('Attributes', wintypes.ULONG),
                    ('SecurityDescriptor', wintypes.LPVOID), ('SecurityQualityOfService', wintypes.LPVOID)]

    class IoStatus(ctypes.Structure):
        _fields_ = [('Status', ctypes.c_void_p), ('Information', ctypes.c_size_t)]

    buffer = ctypes.create_unicode_buffer(name)
    length = len(name.encode('utf-16-le'))
    if length > 65532:
        raise ValueError('relative component is too long')
    text = UnicodeString(length, length + 2, ctypes.cast(buffer, wintypes.LPWSTR))
    # OBJ_DONT_REPARSE applies even to reparse points set after a parent was opened.
    attrs = ObjectAttributes(ctypes.sizeof(ObjectAttributes), parent, ctypes.pointer(text), 0x1040, None, None)
    io = IoStatus()
    output = wintypes.HANDLE()
    call = ntdll.NtCreateFile
    call.argtypes = [ctypes.POINTER(wintypes.HANDLE), wintypes.ULONG, ctypes.POINTER(ObjectAttributes),
                     ctypes.POINTER(IoStatus), wintypes.LPVOID, wintypes.ULONG, wintypes.ULONG,
                     wintypes.ULONG, wintypes.ULONG, wintypes.LPVOID, wintypes.ULONG]
    call.restype = ctypes.c_long
    status = call(ctypes.byref(output), access, ctypes.byref(attrs), ctypes.byref(io), None,
                  attributes, share, disposition, options, None, 0)
    if status < 0:
        ntdll.RtlNtStatusToDosError.argtypes = [ctypes.c_long]
        ntdll.RtlNtStatusToDosError.restype = wintypes.ULONG
        raise ctypes.WinError(ntdll.RtlNtStatusToDosError(status), 'cannot open export item')
    return output.value


def _directory_relative(parent: int, name: str, *, disposition: int) -> int:
    handle = _open_relative(parent, name, access=0x00100081, share=_SHARE_READ_WRITE,
                            disposition=disposition, options=0x00200021, attributes=0x10)
    try:
        info = (wintypes.DWORD * 2)()
        if not _INFO(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise _error('cannot inspect export directory')
        if not info[0] & _DIRECTORY or info[0] & _REPARSE:
            raise ValueError('export directory is not a regular directory')
        return handle
    except BaseException:
        _CLOSE(handle)
        raise


def _identity_handle(handle: int) -> tuple[int, str]:
    class FileIdInfo(ctypes.Structure):
        _fields_ = [('VolumeSerialNumber', ctypes.c_ulonglong), ('FileId', ctypes.c_ubyte * 16)]
    info = FileIdInfo()
    if not _INFO(handle, 18, ctypes.byref(info), ctypes.sizeof(info)):
        raise _error('cannot verify export directory identity')
    identifier = bytes(info.FileId).hex()
    if identifier == '0' * 32:
        raise ValueError('cannot verify export directory identity')
    return int(info.VolumeSerialNumber), identifier


def _directories(root: Path, subdirs: tuple[str, ...], stack: ExitStack, *, create: bool = True, root_identity=None) -> tuple[Path, int]:
    """Hold every ancestor against rename/reparse replacement until publication."""
    root = Path(os.path.abspath(root))
    if not root.is_absolute() or not root.anchor:
        raise ValueError('invalid export root')
    anchor = Path(root.anchor)
    path = anchor
    handle = _directory_handle(path)
    stack.callback(_CLOSE, handle)
    for name in root.parts[1:]:
        path = path / name
        handle = _directory_relative(handle, name, disposition=1)
        stack.callback(_CLOSE, handle)
    if root_identity is not None and _identity_handle(handle) != tuple(root_identity):
        raise ValueError('export directory identity changed')
    for name in subdirs:
        path = path / name
        handle = _directory_relative(handle, name, disposition=3 if create else 1)
        stack.callback(_CLOSE, handle)
    return path, handle


def _rename_new(handle: int, name: str, *, directory: int, replace: bool = False) -> None:
    """Rename by directory handle, refusing an existing target unless explicitly owned."""
    if '/' in name or '\\' in name:
        raise ValueError('rename requires a single filename')
    name_units = len(name.encode('utf-16-le')) // 2
    class RenameInfo(ctypes.Structure):
        _fields_ = [('ReplaceIfExists', ctypes.c_ubyte), ('RootDirectory', wintypes.HANDLE),
                    ('FileNameLength', wintypes.DWORD), ('FileName', wintypes.WCHAR * (name_units + 1))]
    class IoStatus(ctypes.Structure):
        _fields_ = [('Status', ctypes.c_void_p), ('Information', ctypes.c_size_t)]
    info = RenameInfo()
    info.ReplaceIfExists = bool(replace)
    info.RootDirectory = directory
    info.FileNameLength = len(name.encode('utf-16-le'))
    info.FileName = name
    io = IoStatus()
    ntdll = ctypes.WinDLL('ntdll', use_last_error=True)
    call = ntdll.NtSetInformationFile
    call.argtypes = [wintypes.HANDLE, ctypes.POINTER(IoStatus), wintypes.LPVOID, wintypes.ULONG, wintypes.ULONG]
    call.restype = ctypes.c_long
    status = call(handle, ctypes.byref(io), ctypes.byref(info), ctypes.sizeof(info), 10)
    if status < 0:
        ntdll.RtlNtStatusToDosError.argtypes = [ctypes.c_long]
        ntdll.RtlNtStatusToDosError.restype = wintypes.ULONG
        raise ctypes.WinError(ntdll.RtlNtStatusToDosError(status), 'cannot publish export file')


def _delete_open_handle(handle: int, delete: bool = True) -> None:
    """Delete only our still-open unpublished temporary file, never a path occupant."""
    disposition = ctypes.c_ubyte(bool(delete))
    if not _SET(handle, 4, ctypes.byref(disposition), ctypes.sizeof(disposition)):
        raise _error('cannot discard export temporary file')


def publish_new(root: Path, relative: str, chunks, *, cancel_check=None, root_identity=None) -> os.stat_result:
    """Write a fresh file and atomically publish without replacing any target."""
    return _publish(root, relative, chunks, cancel_check=cancel_check, replace=False, root_identity=root_identity)


def _publish(root: Path, relative: str, chunks, *, cancel_check=None, replace=False, root_identity=None) -> os.stat_result:
    parts = validate_output_path(relative)
    with ExitStack() as stack:
        _, directory_handle = _directories(root, parts[:-1], stack, root_identity=root_identity)
        temp_name = '.photo-export-' + secrets.token_hex(24) + '.partial'
        handle = _open_relative(directory_handle, temp_name, access=0x40110080, share=0,
                                disposition=2, options=0x00200060, attributes=0x80)
        fd = None
        published = False
        try:
            _delete_open_handle(handle)
            fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
            handle = None
            with os.fdopen(fd, 'wb', closefd=True) as output:
                fd = None
                try:
                    for chunk in chunks:
                        if cancel_check is not None and cancel_check():
                            raise InterruptedError('export cancelled')
                        output.write(chunk)
                    if cancel_check is not None and cancel_check():
                        raise InterruptedError('export cancelled')
                    output.flush()
                    os.fsync(output.fileno())
                    _delete_open_handle(msvcrt.get_osfhandle(output.fileno()), delete=False)
                    _rename_new(msvcrt.get_osfhandle(output.fileno()), parts[-1], directory=directory_handle, replace=replace)
                    published = True
                    return os.fstat(output.fileno())
                finally:
                    if not published:
                        _delete_open_handle(msvcrt.get_osfhandle(output.fileno()))
        finally:
            if fd is not None:
                _delete_open_handle(msvcrt.get_osfhandle(fd))
                os.close(fd)
            if handle is not None:
                _delete_open_handle(handle)
                _CLOSE(handle)


class DirectoryGrant:
    """A selected directory and all its protected ancestors, held until task end."""

    def __init__(self, path: Path, handle: int, stack: ExitStack):
        self.path = Path(path)
        self.handle = handle
        self.identity = _identity_handle(handle)
        self._stack = stack

    def close(self):
        self._stack.close()


def acquire_directory(path: str | Path) -> DirectoryGrant:
    stack = ExitStack()
    try:
        absolute = Path(os.path.abspath(path))
        _, handle = _directories(absolute, (), stack, create=False)
        return DirectoryGrant(absolute, handle, stack)
    except BaseException:
        stack.close()
        raise


def make_export_directory(parent: DirectoryGrant) -> DirectoryGrant:
    """Atomically create the task directory relative to the held selected directory."""
    from datetime import datetime

    date = datetime.now().strftime('%Y-%m-%d')
    for number in range(1, 10001):
        name = date if number == 1 else f'{date} ({number})'
        try:
            handle = _directory_relative(parent.handle, name, disposition=2)
            break
        except OSError as error:
            if getattr(error, 'winerror', None) not in (80, 183):
                raise
    else:
        raise FileExistsError('too many export directories for this date')
    stack = ExitStack()
    stack.callback(parent.close)
    stack.callback(_CLOSE, handle)
    try:
        return DirectoryGrant(parent.path / name, handle, stack)
    except BaseException:
        stack.close()
        raise


def target_exists(root: Path, relative: str, *, root_identity=None) -> bool:
    """Inspect a target by guarded handles without following links or modifying it."""
    parts = validate_output_path(relative)
    with ExitStack() as stack:
        try:
            _, directory_handle = _directories(root, parts[:-1], stack, create=False, root_identity=root_identity)
        except FileNotFoundError:
            return False
        try:
            handle = _open_relative(directory_handle, parts[-1], access=0x00100080, share=7,
                                    disposition=1, options=0x00200020, attributes=0x80)
        except FileNotFoundError:
            return False
        except OSError as error:
            if getattr(error, 'winerror', None) in (5, 32, 33, 1921, 4390):
                return True
            raise
        _CLOSE(handle)
        return True


def write_manifest(root: Path, payload: bytes, *, root_identity=None, expected=None):
    """Publish task state without replacing an unverified file at the manifest path."""
    name = 'photo-export-manifest.json'
    if expected is None:
        return publish_new(root, name, (payload,), root_identity=root_identity)
    stack, old = open_existing(root, name, root_identity=root_identity, exclusive_delete=True)
    with stack:
        before = os.fstat(old.fileno())
        content = old.read(4 * 1024 * 1024 + 1)
        if (content != expected[0] or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != expected[1:]):
            raise ValueError('export manifest was changed externally')
        handle = msvcrt.get_osfhandle(old.fileno())
        backup = '.photo-export-manifest-' + secrets.token_hex(16) + '.previous.json'
        _, directory_handle = _directories(root, (), stack, create=False, root_identity=root_identity)
        _rename_new(handle, backup, directory=directory_handle)
        try:
            result = publish_new(root, name, (payload,), root_identity=root_identity)
        except BaseException:
            try:
                _rename_new(handle, name, directory=directory_handle)
            except OSError:
                pass  # Preserve the original under its backup name if another file appeared.
            raise
        try:
            _delete_open_handle(handle)
        except OSError:
            pass  # The previous app-owned manifest remains recoverable; never delete by path.
        return result


def manifest_backups(root: Path, *, root_identity=None) -> list[str]:
    """Enumerate bounded recovery candidates through the held directory handle."""
    import re
    import struct

    class UnicodeString(ctypes.Structure):
        _fields_ = [('Length', wintypes.USHORT), ('MaximumLength', wintypes.USHORT), ('Buffer', wintypes.LPWSTR)]
    class IoStatus(ctypes.Structure):
        _fields_ = [('Status', ctypes.c_void_p), ('Information', ctypes.c_size_t)]

    pattern = '.photo-export-manifest-*.previous.json'
    chars = ctypes.create_unicode_buffer(pattern)
    size = len(pattern.encode('utf-16-le'))
    query = UnicodeString(size, size + 2, ctypes.cast(chars, wintypes.LPWSTR))
    ntdll = ctypes.WinDLL('ntdll', use_last_error=True)
    call = ntdll.NtQueryDirectoryFile
    call.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.LPVOID, wintypes.LPVOID,
                     ctypes.POINTER(IoStatus), wintypes.LPVOID, wintypes.ULONG, wintypes.ULONG,
                     ctypes.c_ubyte, ctypes.POINTER(UnicodeString), ctypes.c_ubyte]
    call.restype = ctypes.c_long
    names = []
    with ExitStack() as stack:
        _, handle = _directories(root, (), stack, create=False, root_identity=root_identity)
        first = True
        while True:
            buffer = ctypes.create_string_buffer(65536)
            io = IoStatus()
            status = call(handle, None, None, None, ctypes.byref(io), buffer, len(buffer), 1,
                          0, ctypes.byref(query) if first else None, 1 if first else 0)
            first = False
            code = status & 0xffffffff
            if code in (0x80000006, 0xC000000F):  # no more matches / no matches
                break
            if status < 0:
                ntdll.RtlNtStatusToDosError.argtypes = [ctypes.c_long]
                ntdll.RtlNtStatusToDosError.restype = wintypes.ULONG
                raise ctypes.WinError(ntdll.RtlNtStatusToDosError(status), 'cannot inspect export manifest backups')
            raw = buffer.raw[:io.Information]
            offset = 0
            while True:
                if offset + 64 > len(raw):
                    raise ValueError('invalid directory listing')
                next_offset = struct.unpack_from('<I', raw, offset)[0]
                name_size = struct.unpack_from('<I', raw, offset + 60)[0]
                if name_size % 2 or offset + 64 + name_size > len(raw):
                    raise ValueError('invalid directory listing')
                name = raw[offset + 64:offset + 64 + name_size].decode('utf-16-le')
                if re.fullmatch(r'\.photo-export-manifest-[0-9a-f]{32}\.previous\.json', name):
                    names.append(name)
                    if len(names) > 1000:
                        raise ValueError('too many manifest backups')
                if not next_offset:
                    break
                if next_offset < 64 or offset + next_offset >= len(raw):
                    raise ValueError('invalid directory listing')
                offset += next_offset
    return sorted(names)


def open_existing(root: Path, relative: str, *, root_identity=None, exclusive_delete=False):
    """Open an existing regular target without following a final reparse point."""
    parts = validate_output_path(relative)
    stack = ExitStack()
    try:
        _, directory_handle = _directories(root, parts[:-1], stack, create=False, root_identity=root_identity)
        handle = _open_relative(directory_handle, parts[-1], access=0x80100000 | (0x00010000 if exclusive_delete else 0),
                                share=0 if exclusive_delete else 0x1, disposition=1, options=0x00200060, attributes=0x80)
        try:
            info = (wintypes.DWORD * 2)()
            if not _INFO(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
                raise _error('cannot inspect export target')
            if info[0] & (_DIRECTORY | _REPARSE):
                raise ValueError('export target is not a regular file')
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            handle = None
        finally:
            if handle is not None:
                _CLOSE(handle)
        try:
            file = os.fdopen(descriptor, 'rb')
        except BaseException:
            os.close(descriptor)
            raise
        stack.callback(file.close)
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError('export target is not a regular file')
        return stack, file
    except BaseException:
        stack.close()
        raise
