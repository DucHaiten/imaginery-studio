"""Build the small application-owned OpenEXR dispatch provider against its runtime."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess


def record(path):
    path = Path(path)
    return {'name': path.name, 'bytes': path.stat().st_size,
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--application-root', type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    import mitsuba as mi
    import drjit as dr
    if platform.system() != 'Linux':
        raise SystemExit('This build recipe is qualified for Linux. No Windows build is claimed.')
    compiler = shutil.which('g++')
    if not compiler:
        raise SystemExit('A C++17 compiler is required')
    root = args.application_root.resolve() / 'app/imaginery/native/exr_threadpool'
    mi_root = Path(mi.__file__).resolve().parent
    dr_root = Path(dr.__file__).resolve().parent
    binary = root / 'imaginery_exr_threadpool.so'
    command = [compiler, '-std=c++17', '-O2', '-fPIC', '-shared',
               '-I' + str(mi_root / 'include/OpenEXR'), '-I' + str(dr_root / 'include'),
               str(root / 'imaginery_exr_threadpool.cpp'),
               '-L' + str(mi_root), '-L' + str(dr_root),
               '-lIlmThread-mitsuba', '-lnanothread', '-ldrjit-core', '-o', str(binary)]
    result = subprocess.run(command, capture_output=True, text=True)
    (root / 'build.log').write_text(result.stdout + result.stderr)
    if result.returncode:
        raise RuntimeError('Native EXR build failed; inspect build.log')
    dependencies = [{'module': name, **record(path)} for name, path in [
        ('mitsuba', mi_root / 'libIlmThread-mitsuba.so'),
        ('drjit', dr_root / 'libnanothread.so'),
        ('drjit', dr_root / 'libdrjit-core.so')]]
    receipt = {'schema': 'imaginery.native-exr-threadpool.v1',
               'platform': platform.system(), 'architecture': platform.machine(),
               'mitsuba': mi.__version__, 'drjit': dr.__version__, 'command': command,
               'sources': [record(root / name) for name in
                           ['imaginery_exr_threadpool.cpp', 'MITSUBA-LICENSE.txt']],
               'dependencies': dependencies, 'binary': record(binary),
               'read_only_queries': ['imaginery_llvm_packet_width'],
               'producer_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               'runtime_qualification': 'Build only; actual tests and render consumers establish runtime behavior.'}
    (root / 'BUILD.json').write_text(json.dumps(receipt, indent=2, allow_nan=False) + '\n')
    print(json.dumps({'built': True, 'binary': receipt['binary']}))


if __name__ == '__main__':
    main()
