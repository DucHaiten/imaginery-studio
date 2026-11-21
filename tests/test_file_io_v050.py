"""Publication races retain complete frames, job records and previous bytes."""
from concurrent.futures import ThreadPoolExecutor
import errno
import json
import os
from pathlib import Path
import threading
import time

import numpy as np
from PIL import Image
import pytest

from imaginery import file_io
from imaginery.renderer import _json_write, _png_write
from imaginery.store import atomic_json


def _windows_error(code):
    error = PermissionError(errno.EACCES, 'Windows file is held by a reader')
    error.winerror = code
    return error


@pytest.mark.parametrize('code', [5, 32, 33])
def test_atomic_publication_retries_windows_reader_conflicts(tmp_path, monkeypatch, code):
    target = tmp_path / 'progress.json'
    atomic_json(target, {'generation': 1})
    original = target.read_bytes()
    actual_replace = file_io._replace_once
    attempts = []

    def conflict(source, destination):
        attempts.append(Path(source))
        if len(attempts) <= 2:
            assert target.read_bytes() == original
            assert json.loads(Path(source).read_text()) == {'generation': 2}
            raise _windows_error(code)
        return actual_replace(source, destination)

    monkeypatch.setattr(file_io, '_replace_once', conflict)
    _json_write(target, {'generation': 2})
    assert len(attempts) == 3
    assert len(set(attempts)) == 1
    assert json.loads(target.read_text()) == {'generation': 2}
    assert not list(tmp_path.glob('*.tmp-*'))


def test_permanent_windows_denial_stops_at_deadline_and_preserves_target(tmp_path, monkeypatch):
    source, target = tmp_path / 'new', tmp_path / 'old'
    source.write_bytes(b'new bytes')
    target.write_bytes(b'previous bytes')
    attempts = []

    def denied(*args):
        attempts.append(time.monotonic())
        raise _windows_error(5)

    monkeypatch.setattr(file_io, '_replace_once', denied)
    start = time.monotonic()
    with pytest.raises(PermissionError):
        file_io.replace_file(source, target, timeout=.03)
    assert 1 < len(attempts) < 20
    assert time.monotonic() - start < 1
    assert target.read_bytes() == b'previous bytes'
    assert source.read_bytes() == b'new bytes'


@pytest.mark.parametrize('writer', [atomic_json, _json_write])
def test_permission_and_encoding_errors_preserve_existing_json_and_clean_temp(tmp_path, monkeypatch, writer):
    target = tmp_path / 'job.json'
    writer(target, {'complete': True})
    original = target.read_bytes()
    with pytest.raises(ValueError):
        writer(target, {'invalid': float('nan')})
    assert target.read_bytes() == original
    assert not list(tmp_path.glob('*.tmp-*'))
    attempts = []

    def denied(*args):
        attempts.append(args)
        raise PermissionError(errno.EACCES, 'Permanent filesystem permission denied')

    monkeypatch.setattr(file_io, '_replace_once', denied)
    with pytest.raises(PermissionError):
        writer(target, {'replacement': True})
    assert len(attempts) == 1
    assert target.read_bytes() == original
    assert not list(tmp_path.glob('*.tmp-*'))


def test_competing_json_writers_and_live_reader_never_observe_partial_record(tmp_path):
    target = tmp_path / 'job.json'
    atomic_json(target, {'writer': -1, 'sequence': -1, 'payload': '-1:-1|' * 4096})
    finished = threading.Event()
    reads = []

    def reader():
        while not finished.is_set():
            with file_io.open_shared(target, 'r', encoding='utf-8') as stream:
                record = json.load(stream)
                # Hold a real read handle while another thread publishes.
                time.sleep(.0005)
            assert record['payload'] == (str(record['writer']) + ':' + str(record['sequence']) + '|') * 4096
            reads.append((record['writer'], record['sequence']))

    def writer(index):
        publish = atomic_json if index % 2 else _json_write
        for sequence in range(30):
            publish(target, {'writer': index, 'sequence': sequence,
                'payload': (str(index) + ':' + str(sequence) + '|') * 4096})

    with ThreadPoolExecutor(max_workers=5) as pool:
        observing = pool.submit(reader)
        try:
            futures = [pool.submit(writer, index) for index in range(4)]
            for future in futures:
                future.result(timeout=20)
        finally:
            finished.set()
        observing.result(timeout=5)
    assert reads
    assert json.loads(target.read_text())['sequence'] == 29
    assert not list(tmp_path.glob('*.tmp-*'))


def test_competing_png_writers_publish_complete_decodable_frames(tmp_path):
    target = tmp_path / 'preview.png'
    _png_write(target, np.zeros((24, 32, 3), dtype=np.uint8))
    finished = threading.Event()
    reads = []

    def reader():
        while not finished.is_set():
            with file_io.open_shared(target, 'rb') as stream:
                with Image.open(stream) as image:
                    pixels = np.asarray(image)
                    assert pixels.shape == (24, 32, 3)
                    assert np.all(pixels == pixels[0, 0])
                    reads.append(pixels[0, 0].tolist())

    def writer(color):
        for _ in range(30):
            _png_write(target, np.full((24, 32, 3), color, dtype=np.uint8))

    with ThreadPoolExecutor(max_workers=3) as pool:
        observing = pool.submit(reader)
        try:
            futures = [pool.submit(writer, color) for color in (31, 173)]
            for future in futures:
                future.result(timeout=20)
        finally:
            finished.set()
        observing.result(timeout=5)
    assert reads
    assert not list(tmp_path.glob('*.tmp-*'))


@pytest.mark.parametrize('writer', ['job_json', 'render_json', 'preview_png'])
def test_shared_reader_keeps_previous_bytes_without_blocking_publication(tmp_path, writer):
    target = tmp_path / ('khung_hình.png' if writer == 'preview_png' else 'tiến_độ.json')
    if writer == 'preview_png':
        _png_write(target, np.full((9, 13, 3), 17, dtype=np.uint8))
        publish = lambda: _png_write(target, np.full((9, 13, 3), 83, dtype=np.uint8))
    else:
        write = atomic_json if writer == 'job_json' else _json_write
        write(target, {'generation': 1, 'text': 'Ảnh trước'})
        publish = lambda: write(target, {'generation': 2, 'text': 'Ảnh sau'})
    previous = file_io.read_bytes(target)
    # Keep the same actual OS handle open throughout publication. On Windows
    # this proves FILE_SHARE_DELETE, rather than hoping for a gap in polling.
    with file_io.open_shared(target, 'rb') as retained:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(publish).result(timeout=2)
        assert retained.read() == previous
        current = file_io.read_bytes(target)
        assert current != previous
    assert retained.closed
    if writer == 'preview_png':
        with file_io.open_shared(target, 'rb') as stream, Image.open(stream) as image:
            assert image.size == (13, 9) and np.all(np.asarray(image) == 83)
    else:
        assert json.loads(file_io.read_text(target)) == {'generation': 2, 'text': 'Ảnh sau'}
    assert not list(tmp_path.glob('*.tmp-*'))


def test_shared_snapshot_mode_and_missing_file_preserve_normal_errors(tmp_path):
    target = tmp_path / 'source.json'
    target.write_bytes(b'accepted source')
    for mode in ('w', 'wb', 'a', 'r+'):
        with pytest.raises(ValueError, match='read-only'):
            file_io.open_shared(target, mode)
    assert target.read_bytes() == b'accepted source'
    with pytest.raises(FileNotFoundError):
        file_io.read_bytes(tmp_path / 'missing.json')


@pytest.mark.skipif(os.name != 'nt', reason='Requires a real Windows handle without FILE_SHARE_DELETE')
@pytest.mark.parametrize('writer', ['job_json', 'render_json', 'preview_png'])
def test_windows_reader_without_delete_sharing_releases_pending_publication(tmp_path, monkeypatch, writer):
    import ctypes
    from ctypes import wintypes

    target = tmp_path / ('preview.png' if writer == 'preview_png' else 'progress.json')
    target.write_bytes(b'original complete file')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateFileW(str(target), 0x80000000, 1 | 2, None, 3, 0x80, None)
    assert handle != ctypes.c_void_p(-1).value, ctypes.get_last_error()
    blocked = threading.Event()
    actual_replace = file_io._replace_once

    def observed_replace(source, destination):
        try:
            return actual_replace(source, destination)
        except PermissionError as exc:
            assert exc.winerror in {5, 32, 33}
            blocked.set()
            raise

    monkeypatch.setattr(file_io, '_replace_once', observed_replace)
    with ThreadPoolExecutor(max_workers=1) as pool:
        if writer == 'preview_png':
            future = pool.submit(_png_write, target, np.full((9, 13, 3), 71, dtype=np.uint8))
        else:
            future = pool.submit(atomic_json if writer == 'job_json' else _json_write, target, {'completed': True})
        try:
            assert blocked.wait(5), 'The actual Windows read handle must block replacement'
            assert not future.done()
            assert target.read_bytes() == b'original complete file'
        finally:
            assert kernel.CloseHandle(handle)
        future.result(timeout=5)
    if writer == 'preview_png':
        with Image.open(target) as image:
            assert image.size == (13, 9) and np.all(np.asarray(image) == 71)
    else:
        assert json.loads(target.read_text()) == {'completed': True}
    assert not list(tmp_path.glob('*.tmp-*'))
