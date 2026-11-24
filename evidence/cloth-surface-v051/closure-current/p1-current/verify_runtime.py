"""Check retained runtime payloads without generating or changing app files."""
from __future__ import annotations

import hashlib
import importlib
import json
import os
from pathlib import Path
import platform
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
PRIOR = Path('/workspace/scratch/d700dbeb6130/imaginery-studio')
OUTPUT = Path(__file__).with_name('runtime-verification.json')
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tools')]


def identity(path):
    with path.open('rb') as stream:
        sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'bytes': path.stat().st_size, 'sha256': sha}


def main():
    if OUTPUT.exists():
        raise FileExistsError('Keep the retained runtime verification unchanged')
    if os.environ.get('IMAGINERY_RENDER_THREADS') != '2':
        raise ValueError('Use the declared two CPU threads')
    started = time.monotonic()
    native_paths = [
        'app/imaginery/_r2_filter_linux.so',
        'app/imaginery/_r2_filter_linux.json',
        'app/imaginery/r2_filter_native.cpp',
    ]
    for component in ['null_surface_transport', 'exr_threadpool']:
        folder = ROOT / 'app/imaginery/native' / component
        native_paths += [p.relative_to(ROOT).as_posix() for p in sorted(folder.rglob('*'))
                         if p.is_file() and p.suffix in {'.cpp', '.json', '.patch', '.txt', '.so', '.dll'}]
    before = {name: identity(ROOT / name) for name in native_paths}
    prior = {name: identity(PRIOR / name) for name in native_paths}
    if before != prior:
        raise ValueError('New worktree runtime payloads differ from retained prior bytes')
    modules = {name: importlib.import_module(name)
               for name in ['mitsuba', 'drjit', 'numpy', 'trimesh', 'scipy', 'pygltflib', 'fcl', 'PIL']}
    module_records = {name: {'path': module.__file__, 'version': getattr(module, '__version__', None)}
                      for name, module in modules.items()}
    checked = []

    def check(path, expected):
        actual = identity(path)
        wanted = {key: expected[key] for key in ('bytes', 'sha256')}
        if actual != wanted:
            raise ValueError('Runtime manifest mismatch: ' + str(path))
        checked.append({'path': str(path), **actual})

    exr_root = ROOT / 'app/imaginery/native/exr_threadpool'
    exr = json.loads((exr_root / 'BUILD.json').read_text())
    for row in exr['sources'] + [exr['binary']]:
        check(exr_root / row['name'], row)
    for row in exr['dependencies']:
        check(Path(modules[row['module']].__file__).resolve().parent / row['name'], row)
    null_root = ROOT / 'app/imaginery/native/null_surface_transport'
    null = json.loads((null_root / 'PLUGIN.json').read_text())
    check(null_root / null['binary'], null)
    for row in null['source_inputs']:
        check(null_root / row['path'], row)
    if identity(null_root / 'SOURCES.json')['sha256'] != null['source_manifest_sha256']:
        raise ValueError('Null surface source-manifest mismatch')
    from imaginery import renderer, r2_filter
    mi, dr = renderer._runtime()
    r2 = r2_filter.availability()
    if not r2['available']:
        raise ValueError('Retained R2 binary is unavailable: ' + str(r2))
    null_backend = renderer._native_null_surface_backend()
    actual_integrator = mi.load_dict({'type': null_backend['plugin'], 'max_depth': 4})
    if actual_integrator is None or dr.thread_count() != 2:
        raise ValueError('Native integrator load or actual thread count mismatch')
    renderer.release_native_resources()
    after = {name: identity(ROOT / name) for name in native_paths}
    if before != after:
        raise ValueError('Runtime initialization changed retained native payloads')
    result = {
        'schema': 'imaginery.p1-runtime-readiness.v1',
        'python': sys.executable,
        'python_version': sys.version,
        'platform': platform.platform(),
        'repo': str(ROOT),
        'prior_verified_payload_root': str(PRIOR),
        'render_threads': int(dr.thread_count()),
        'modules': module_records,
        'native_inputs': [{'path': path, **row} for path, row in sorted(before.items())],
        'manifest_checks': checked,
        'r2': r2,
        'null_surface_transport': null_backend,
        'checks': {
            'retained_native_payload_bytes_exact': True,
            'runtime_manifest_inputs_match': True,
            'native_integrator_actually_loaded': True,
            'r2_abi_and_source_loaded': True,
            'two_native_cpu_threads': True,
            'native_inputs_unchanged_after_initialization': True,
        },
        'runtime_files_copied': [],
        'runtime_rebuilt': False,
        'application_basis_sealed': False,
        'P1_execution_started': False,
        'scope': 'Native dependency and load readiness only; no render, P1 qualification or application acceptance claim.',
        'elapsed_seconds': time.monotonic() - started,
    }
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'output': str(OUTPUT), 'checks': result['checks'], 'runtime_inputs': len(before)}))


if __name__ == '__main__':
    main()
