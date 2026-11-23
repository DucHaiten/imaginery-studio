"""Pinned OpenEXR dispatch correction for a native pool with only its caller."""
from __future__ import annotations
import copy
import ctypes
import hashlib
import json
from pathlib import Path
import platform
import threading

_LOCK = threading.Lock()
_INSTALLED = None
_HANDLE = None


def _sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def ensure_exr_threadpool(mi, dr):
    """Install before bitmap I/O; never enlarge the configured worker pool.

    A two-or-more-thread process keeps its upstream provider unless a previous
    one-thread operation installed this provider. Once installed, parallel
    dispatch remains the original upstream path at larger thread counts.
    """
    global _INSTALLED, _HANDLE
    with _LOCK:
        threads = int(dr.thread_count())
        if _INSTALLED is None and threads > 1:
            return {'installed': False, 'observed_native_threads': threads,
                    'dispatch': 'upstream_with_available_workers'}
        root = Path(__file__).resolve().parent / 'native/exr_threadpool'
        receipt_path = root / 'BUILD.json'
        if not receipt_path.is_file():
            raise RuntimeError('One-thread native EXR requires the verified exr_threadpool build; run tools/build_native_exr_threadpool.py with this runtime')
        receipt = json.loads(receipt_path.read_text())
        if (receipt.get('schema') != 'imaginery.native-exr-threadpool.v1' or
                receipt.get('platform') != platform.system() or
                receipt.get('architecture') != platform.machine() or
                receipt.get('mitsuba') != mi.__version__ or receipt.get('drjit') != dr.__version__):
            raise RuntimeError('Native EXR dispatch build does not match this runtime/platform')
        module_roots = {'mitsuba': Path(mi.__file__).resolve().parent,
                        'drjit': Path(dr.__file__).resolve().parent}
        for row in receipt['dependencies']:
            filename = row['name']
            if Path(filename).name != filename:
                raise RuntimeError('Invalid native EXR dependency name')
            path = module_roots[row['module']] / filename
            if not path.is_file() or path.stat().st_size != row['bytes'] or _sha(path) != row['sha256']:
                raise RuntimeError('Native EXR dispatch dependency differs: ' + filename)
        for row in receipt['sources'] + [receipt['binary']]:
            name = row['name']
            if Path(name).name != name:
                raise RuntimeError('Invalid native EXR build path')
            path = root / name
            if path.is_symlink() or not path.is_file() or path.stat().st_size != row['bytes'] or _sha(path) != row['sha256']:
                raise RuntimeError('Native EXR dispatch build input differs: ' + name)
        build_sha = _sha(receipt_path)
        if _INSTALLED is not None:
            if (build_sha != _INSTALLED['build_sha256'] or
                    receipt['binary']['sha256'] != _INSTALLED['binary_sha256']):
                raise RuntimeError('Native EXR build changed after provider installation; restart with a consistent implementation')
            return {**copy.deepcopy(_INSTALLED), 'observed_native_threads': threads}
        handle = ctypes.CDLL(str(root / receipt['binary']['name']))
        install = handle.imaginery_install_exr_threadpool
        install.argtypes = []
        install.restype = ctypes.c_int
        if install() != 1 or int(dr.thread_count()) != threads:
            raise RuntimeError('Native EXR dispatch installation failed or changed thread count')
        _HANDLE = handle
        _INSTALLED = {'installed': True, 'dispatch': 'caller_executes_when_no_background_worker',
                      'build_sha256': build_sha, 'binary_sha256': receipt['binary']['sha256'],
                      'render_sampling_changed': False, 'codec_changed': False,
                      'additional_threads_created': 0}
        return {**copy.deepcopy(_INSTALLED), 'observed_native_threads': threads}
