"""Atomic file publication across native workers and interactive readers."""
from __future__ import annotations

from contextlib import contextmanager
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
    return _retry_windows_sharing(lambda: os.replace(source, target), timeout=timeout)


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
