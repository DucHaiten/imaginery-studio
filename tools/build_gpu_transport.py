#!/usr/bin/env python3
"""Build the owned finite Direct3D12 queue worker with the Windows SDK."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(); root = args.root.resolve(); compiler = shutil.which('cl')
    if platform.system() != 'Windows' or not compiler:
        raise RuntimeError('An initialized MSVC and Windows SDK are required')
    source = root / 'app/imaginery/gpu_transport_native.cpp'
    shader = root / 'app/imaginery/shaders/transport_queue.hlsl'
    host = root / 'app/imaginery/gpu_transport.py'
    output = root / 'runtime/bin/imaginery-gpu-transport.exe'
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='imaginery-native-queue-') as folder:
        command = [compiler, '/nologo', '/std:c++17', '/EHsc', '/O2', '/W4', str(source),
                   '/Fe:' + str(output), 'd3d12.lib', 'dxgi.lib', 'd3dcompiler.lib']
        result = subprocess.run(command, cwd=folder, capture_output=True, text=True)
        if result.returncode: raise RuntimeError(result.stdout + '\n' + result.stderr)
    manifest = {'schema': 'imaginery.native-queue-build.v1', 'compiler': compiler,
                'executable_sha256': sha(output),
                'source_files': {p.relative_to(root).as_posix(): sha(p) for p in (source, shader, host)},
                'compiler_output': result.stdout, 'shader_target': 'cs_5_1', 'native_api': 'Direct3D12',
                'physical_gpu_qualification': 'not_established_by_build'}
    output.with_suffix('.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'status': 'built', 'path': str(output), 'sha256': manifest['executable_sha256']}))


if __name__ == '__main__': main()
