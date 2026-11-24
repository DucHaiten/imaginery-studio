"""Verified EXR dispatch and read-only LLVM packet geometry."""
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
_HANDLE_BUILD_SHA = None


def _sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _verified_build(mi, dr, *, allow_unavailable=False):
    root = Path(__file__).resolve().parent / 'native/exr_threadpool'
    receipt_path = root / 'BUILD.json'
    if not receipt_path.is_file():
        if allow_unavailable:
            return None, 'verified_native_query_unavailable'
        raise RuntimeError('One-thread native EXR requires the verified exr_threadpool build; run tools/build_native_exr_threadpool.py with this runtime')
    receipt = json.loads(receipt_path.read_text())
    if (receipt.get('schema') != 'imaginery.native-exr-threadpool.v1' or
            receipt.get('platform') != platform.system() or
            receipt.get('architecture') != platform.machine() or
            receipt.get('mitsuba') != mi.__version__ or receipt.get('drjit') != dr.__version__):
        if allow_unavailable:
            return None, 'native_query_runtime_or_platform_unqualified'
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
    return (root, receipt, _sha(receipt_path)), None


def _verified_handle(root, receipt, build_sha):
    global _HANDLE, _HANDLE_BUILD_SHA
    if _HANDLE is not None:
        if _HANDLE_BUILD_SHA != build_sha:
            raise RuntimeError('Native EXR build changed after native handle loading; restart with a consistent implementation')
        return _HANDLE
    _HANDLE = ctypes.CDLL(str(root / receipt['binary']['name']))
    _HANDLE_BUILD_SHA = build_sha
    return _HANDLE


def llvm_packet_width(mi, dr):
    """Measure the active CPU packet width without installing an EXR provider.

    A missing or unqualified query uses one sample per pixel per native batch.
    A matching build with altered bytes still fails its identity checks.
    """
    with _LOCK:
        build, unavailable = _verified_build(mi, dr, allow_unavailable=True)
        fallback = {'width': 1, 'measured': False, 'fallback': True,
                    'scope': 'one sample per pixel per CPU native batch'}
        if build is None:
            return {**fallback, 'reason': unavailable}
        root, receipt, build_sha = build
        core = next((row for row in receipt['dependencies']
                     if row['module'] == 'drjit' and row['name'] == 'libdrjit-core.so'), None)
        if core is None or 'imaginery_llvm_packet_width' not in receipt.get('read_only_queries', []):
            return {**fallback, 'reason': 'verified_core_packet_query_unavailable'}
        try:
            handle = _verified_handle(root, receipt, build_sha)
        except OSError as exc:
            return {**fallback, 'reason': 'verified_native_query_load_unavailable', 'detail': str(exc)}
        try:
            query = handle.imaginery_llvm_packet_width
        except AttributeError:
            return {**fallback, 'reason': 'native_packet_query_symbol_unavailable'}
        query.argtypes = []
        query.restype = ctypes.c_uint32
        threads = int(dr.thread_count())
        width = int(query())
        if int(dr.thread_count()) != threads:
            raise RuntimeError('Native packet query changed the configured thread count')
        if width < 1 or width > 16384 or width & (width - 1):
            return {**fallback, 'reason': 'native_packet_width_unusable', 'observed_width': width}
        return {'width': width, 'measured': True, 'fallback': False,
                'query': 'imaginery_llvm_packet_width', 'build_sha256': build_sha,
                'binary_sha256': receipt['binary']['sha256'], 'core_sha256': core['sha256'],
                'thread_count_unchanged': True, 'scope': 'active verified LLVM CPU packet width'}


def ensure_exr_threadpool(mi, dr):
    """Install before bitmap I/O; never enlarge the configured worker pool.

    A two-or-more-thread process keeps its upstream provider unless a previous
    one-thread operation installed this provider. Once installed, parallel
    dispatch remains the original upstream path at larger thread counts.
    """
    global _INSTALLED
    with _LOCK:
        threads = int(dr.thread_count())
        if _INSTALLED is None and threads > 1:
            return {'installed': False, 'observed_native_threads': threads,
                    'dispatch': 'upstream_with_available_workers'}
        (root, receipt, build_sha), _ = _verified_build(mi, dr)
        if _INSTALLED is not None:
            if (build_sha != _INSTALLED['build_sha256'] or
                    receipt['binary']['sha256'] != _INSTALLED['binary_sha256']):
                raise RuntimeError('Native EXR build changed after provider installation; restart with a consistent implementation')
            return {**copy.deepcopy(_INSTALLED), 'observed_native_threads': threads}
        handle = _verified_handle(root, receipt, build_sha)
        install = handle.imaginery_install_exr_threadpool
        install.argtypes = []
        install.restype = ctypes.c_int
        if install() != 1 or int(dr.thread_count()) != threads:
            raise RuntimeError('Native EXR dispatch installation failed or changed thread count')
        _INSTALLED = {'installed': True, 'dispatch': 'caller_executes_when_no_background_worker',
                      'build_sha256': build_sha, 'binary_sha256': receipt['binary']['sha256'],
                      'render_sampling_changed': False, 'codec_changed': False,
                      'additional_threads_created': 0}
        return {**copy.deepcopy(_INSTALLED), 'observed_native_threads': threads}
