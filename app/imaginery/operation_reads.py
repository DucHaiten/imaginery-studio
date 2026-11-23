"""Private validation memo storage for exactly one synchronous compiler call.

Readers own the byte and ownership checks that admit any entry. This module
only bounds its lifetime. Every nested operation receives an independent
store, and exit or failure restores the enclosing operation's store.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
from pathlib import Path


_VALIDATION_READS = ContextVar('imaginery_operation_validation_reads', default=None)
_READ_CAPTURES = ContextVar('imaginery_operation_read_captures', default=())


@contextmanager
def validation_read_scope():
    token = _VALIDATION_READS.set({})
    captures_token = _READ_CAPTURES.set(())
    try:
        yield
    finally:
        _READ_CAPTURES.reset(captures_token)
        _VALIDATION_READS.reset(token)


def current_validation_reads():
    return _VALIDATION_READS.get()


@contextmanager
def capture_validation_reads():
    """Collect the byte reads actually admitted by an existing validator."""
    reads = {}
    token = _READ_CAPTURES.set((*_READ_CAPTURES.get(), reads))
    try:
        yield reads
    finally:
        _READ_CAPTURES.reset(token)


def note_validation_read(root, requested_path, resolved_path, sha256):
    captures = _READ_CAPTURES.get()
    if not captures:
        return
    record = (str(root), str(requested_path), str(resolved_path), sha256)
    for reads in captures:
        reads[record] = record


def validation_reads_current(reads):
    """Read every dependency again; timestamps and cached bytes never admit a hit."""
    for root, requested, resolved, expected in reads.values():
        try:
            project = Path(root)
            path = (project / requested).resolve()
            if (str(path) != resolved or not path.is_relative_to(project) or not path.is_file() or
                    hashlib.sha256(path.read_bytes()).hexdigest() != expected):
                return False
        except OSError:
            return False
    return True


def replay_validation_reads(reads):
    """An enclosing capture must retain dependencies of an admitted inner hit."""
    for record in reads.values():
        note_validation_read(*record)
