#!/usr/bin/env python3
"""Create a lossless Linux v0.2 source/runtime overlay for the existing bundle."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
NAME = 'Imaginery_Studio_Linux_GPU_Update_v0.2.0.zip'


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def copy_file(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def copy_tree(source, destination):
    for file in sorted(source.rglob('*')):
        if not file.is_file() or '__pycache__' in file.parts or file.suffix in {'.pyc', '.pyo'}:
            continue
        copy_file(file, destination / file.relative_to(source))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, default=ROOT)
    parser.add_argument('--native-root', type=Path, required=True)
    parser.add_argument('--luxcore-root', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    source, native, lux, output = (p.resolve() for p in (args.source_root, args.native_root, args.luxcore_root, args.output_dir))
    output.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='linux-update-', dir=output))
    payload = stage / 'payload'
    for folder in ('app', 'tools', 'tests', 'docs', 'media'):
        copy_tree(source / folder, payload / folder)
    for filename in ('launch.py', 'run-studio.sh', 'start-agent-mcp.sh', 'README.md', 'requirements-runtime.txt'):
        copy_file(source / filename, payload / filename)
    copy_tree(source / 'runtime/sources/imaginery-bsplinecurve', payload / 'runtime/sources/imaginery-bsplinecurve')

    plugin = native / 'runtime/native/plugins/imaginery_bsplinecurve.so'
    native_manifest = native / 'runtime/native/CURVE_PLUGIN.json'
    curve = json.loads(native_manifest.read_text())
    if (plugin.read_bytes()[:4] != b'\x7fELF' or sha256(plugin) != curve['sha256'] or
            not {'llvm_ad_rgb', 'cuda_ad_rgb'} <= set(curve['variants'])):
        raise RuntimeError('Expected verified dual-variant Linux curve plugin.')
    copy_file(plugin, payload / 'runtime/native/plugins/imaginery_bsplinecurve.so')
    copy_file(native_manifest, payload / 'runtime/native/CURVE_PLUGIN.json')
    for filename in ('CURVE_PLUGIN_TESTS.json', 'native-curve-build.log'):
        if (native / 'runtime/native' / filename).is_file():
            copy_file(native / 'runtime/native' / filename, payload / 'runtime/native' / filename)

    required = ['pyluxcore', 'pyluxcore.libs', 'pyluxcore-2.11.2.dist-info',
                'nvidia', 'nvidia_cuda_nvrtc_cu12-12.8.93.dist-info']
    for folder in required:
        if not (lux / folder).is_dir():
            raise FileNotFoundError('Required pinned runtime dependency is missing: ' + folder)
        copy_tree(lux / folder, payload / 'runtime/python' / folder)
    if (lux / 'pyluxcore.oidn').is_dir():
        copy_tree(lux / 'pyluxcore.oidn', payload / 'runtime/python/pyluxcore.oidn')

    copy_file(source / 'tools/install_linux_update.py', stage / 'install_linux_update.py')
    copy_file(source / 'tools/install-linux-update.sh', stage / 'install-update.sh')
    (stage / 'install-update.sh').chmod(0o755)
    copy_file(source / 'docs/LINUX_GPU_UPDATE.md', stage / 'README_UPDATE.md')
    files = []
    for path in sorted(payload.rglob('*')):
        if path.is_file():
            relative = path.relative_to(payload).as_posix()
            mode = stat.S_IMODE(path.stat().st_mode)
            if relative.endswith('.sh'):
                mode |= 0o111
                path.chmod(mode)
            files.append({'path': relative, 'bytes': path.stat().st_size, 'mode': mode, 'sha256': sha256(path)})
    manifest = {'schema_version': 1, 'version': '0.2.0', 'platform': 'linux-x86_64-cpython312',
                'base': 'Existing Imaginery Linux CPU portable bundle, Mitsuba 3.9.1 / Dr.Jit 1.5.0',
                'contents': {'pyluxcore': '2.11.2', 'nvidia_cuda_nvrtc_cu12': '12.8.93',
                             'native_curve_variants': curve['variants']},
                'gpu_vendor_driver_bundled': False, 'source_quality_changes': [],
                'project_and_asset_files_replaced': 0, 'files': files}
    (stage / 'UPDATE_MANIFEST.json').write_text(json.dumps(manifest, indent=2) + '\n')
    final = output / NAME
    with zipfile.ZipFile(final, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=3, allowZip64=True) as archive:
        for path in sorted(stage.rglob('*')):
            if path.is_file():
                archive.write(path, path.relative_to(stage).as_posix())
    with zipfile.ZipFile(final) as archive:
        if archive.testzip() is not None:
            raise RuntimeError('Linux update ZIP integrity verification failed.')
    digest = sha256(final)
    (output / (NAME + '.sha256')).write_text(digest + '  ' + NAME + '\n')
    report = {'archive': str(final), 'bytes': final.stat().st_size, 'sha256': digest,
              'staging_directory': str(stage), 'payload_files': len(files),
              'payload_bytes': sum(v['bytes'] for v in files), 'archive_crc_verified': True}
    (output / 'linux-update-package.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
