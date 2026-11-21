"""Atomic file publication across native workers and interactive readers."""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
import os
from os import path as _path
from pathlib import Path
import tempfile
import time


def _retry_windows_sharing(operation, *, timeout=2.0):
    """Retry only Windows access/share/lock errors, preserving other failures.

    A Windows reader can briefly open a file without FILE_SHARE_DELETE. An
    atomic rename then reports access denied even though the writer owns its
    directory. A permanent ACL denial still raises after the bounded deadline.
    """
    deadline = time.monotonic() + timeout
    delay = .005
    while True:
        try:
            return operation()
        except OSError as exc:
            remaining = deadline - time.monotonic()
            if getattr(exc, 'winerror', None) not in {5, 32, 33} or remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(.1, delay * 2)


def replace_file(source, target, *, timeout=2.0):
    """Replace the target atomically or raise with its prior bytes intact."""
    return _retry_windows_sharing(lambda: _replace_once(source, target), timeout=timeout)


def _replace_once(source, target):
    if os.name == 'nt':
        return _windows_replace_file(source, target)
    return os.replace(source, target)


@lru_cache(maxsize=1)
def _windows_file_api():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int,
        ctypes.c_void_p, wintypes.DWORD]
    kernel.SetFileInformationByHandle.restype = wintypes.BOOL
    return kernel


def _windows_filename(path):
    filename = os.fsdecode(os.path.abspath(os.fspath(path)))
    if not filename.startswith('\\\\?\\'):
        filename = ('\\\\?\\UNC\\' + filename[2:] if filename.startswith('\\\\')
                    else '\\\\?\\' + filename)
    return filename


def _windows_replace_file(source, target):
    """Atomic name replacement retaining open, delete-sharing old readers.

    FILE_SHARE_DELETE alone does not make MoveFileEx/os.replace equivalent to
    POSIX replacement. FileRenameInfoEx with REPLACE_IF_EXISTS|POSIX_SEMANTICS
    explicitly retains old handles and makes later opens see the new file.
    https://learn.microsoft.com/windows-hardware/drivers/ddi/ntifs/ns-ntifs-_file_rename_information
    No delete-then-rename or in-place overwrite is used as a fallback.
    """
    import ctypes
    from ctypes import wintypes

    class RenameInfo(ctypes.Structure):
        _fields_ = [('Flags', wintypes.DWORD), ('RootDirectory', wintypes.HANDLE),
                    ('FileNameLength', wintypes.DWORD), ('FileName', wintypes.WCHAR * 1)]

    name = _windows_filename(target).encode('utf-16-le', errors='surrogatepass')
    # FileNameLength is bytes, not Python code points; astral characters take
    # two WCHARs. Native alignment puts FileName at offset 20 on Windows x64.
    size = max(ctypes.sizeof(RenameInfo), RenameInfo.FileName.offset + len(name) + 2)
    storage = ctypes.create_string_buffer(size)
    info = RenameInfo.from_buffer(storage)
    info.Flags = 0x00000001 | 0x00000002
    info.RootDirectory = None
    info.FileNameLength = len(name)
    ctypes.memmove(ctypes.addressof(storage) + RenameInfo.FileName.offset, name, len(name))
    kernel = _windows_file_api()
    # DELETE is the documented rename access. OPEN_REPARSE_POINT preserves
    # rename semantics for a link itself rather than opening its referent.
    handle = kernel.CreateFileW(_windows_filename(source), 0x00010000, 1 | 2 | 4,
                                None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        error = ctypes.WinError(ctypes.get_last_error())
        error.filename, error.filename2 = os.fspath(source), os.fspath(target)
        raise error
    try:
        if not kernel.SetFileInformationByHandle(handle, 22, storage, size):
            error = ctypes.WinError(ctypes.get_last_error())
            error.filename, error.filename2 = os.fspath(source), os.fspath(target)
            raise error
    finally:
        kernel.CloseHandle(handle)


def _windows_read_descriptor(path):
    import ctypes
    import msvcrt

    kernel = _windows_file_api()
    filename = _windows_filename(path)
    # CRT open() does not include FILE_SHARE_DELETE. A continuously polling
    # reader can therefore starve atomic replacement, and opening a new CRT
    # reader can itself fail while a rename holds DELETE access. Declare the
    # read/write/delete sharing required by immutable snapshot publication.
    handle = kernel.CreateFileW(filename, 0x80000000, 1 | 2 | 4, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        error = ctypes.WinError(ctypes.get_last_error())
        error.filename = os.fspath(path)
        raise error
    try:
        # open_osfhandle transfers ownership to the descriptor. Its final file
        # object closes both descriptor and native handle on every exit path.
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise


def open_shared(path, mode='rb', *, encoding=None, errors=None, newline=None):
    """Open a live publication for reading without preventing atomic replace.

    An open reader retains its original complete file while subsequent opens
    see the newest publication. Callers must publish through atomic_output;
    sharing cannot make an unrelated in-place writer atomic.
    """
    if mode not in {'r', 'rt', 'rb'}:
        raise ValueError('Shared snapshot access is read-only')
    if os.name != 'nt':
        return open(path, mode, encoding=encoding, errors=errors, newline=newline)
    descriptor = _retry_windows_sharing(lambda: _windows_read_descriptor(path))
    try:
        return os.fdopen(descriptor, mode, encoding=encoding, errors=errors, newline=newline)
    except BaseException:
        os.close(descriptor)
        raise


def read_bytes(path):
    """Read exactly one published byte snapshot with Windows delete sharing."""
    with open_shared(path, 'rb') as stream:
        return stream.read()


def read_text(path, *, encoding='utf-8', errors=None):
    """Decode one live text publication while allowing concurrent replacement."""
    with open_shared(path, 'r', encoding=encoding, errors=errors) as stream:
        return stream.read()


@contextmanager
def atomic_output(path):
    """Give each writer a unique file beside its target and publish on success.

    The writer must close its stream before leaving the context. Readers see
    either the previous complete file or the new complete file. Failed encodes
    and failed publication do not remove or truncate the previous target.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=path.name + '.tmp-', dir=path.parent)
    os.close(descriptor)
    temporary = Path(name)
    failure = None
    try:
        yield temporary
        replace_file(temporary, path)
    except BaseException as exc:
        failure = exc
        raise
    finally:
        try:
            _retry_windows_sharing(lambda: temporary.unlink(missing_ok=True))
        except OSError as exc:
            if failure is None:
                raise
            failure.add_note('Temporary file cleanup failed for ' + str(temporary) + ': ' + str(exc))


def relative_or_absolute_path(path, root):
    """Keep relative project references, retaining absolute cross-drive inputs."""
    try:
        return _path.relpath(path, root)
    except ValueError:
        # Windows cannot express a relative path across drive letters or UNC
        # shares. Keep the actual input location; dependency retention copies
        # and hashes its bytes through the same path used on a single drive.
        if (_path.isabs(path) and
                _path.splitdrive(path)[0].casefold() != _path.splitdrive(root)[0].casefold()):
            return os.fspath(path)
        raise
