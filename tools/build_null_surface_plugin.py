#!/usr/bin/env python3
"""Build the retained Mitsuba null-surface transport patch.

Retained source identities are checked before and after compilation. Native
dependency ABI versions are checked before compilation; their installed header
and library bytes are not independently certified by this build helper.
The new plugin never replaces upstream Mitsuba files. Installation is explicit.
Linux LLVM is exercised by the accompanying regression suite; other platform
and device qualifications require their own actual execution records.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
RELATIVE = Path('app/imaginery/native/null_surface_transport')
PLUGIN = 'imaginery_null_volpath'
VARIANTS = ['llvm_ad_rgb', 'cuda_ad_rgb']


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def source_inputs(root):
    folder = root/RELATIVE
    manifest = json.loads((folder/'SOURCES.json').read_text())
    rows = []
    for row in manifest['files']:
        path = (folder/row['path']).resolve()
        if not path.is_relative_to(folder.resolve()) or not path.is_file():
            raise ValueError('Missing native source: '+row['path'])
        if path.stat().st_size != row['bytes'] or sha(path) != row['sha256']:
            raise ValueError('Native source identity changed: '+row['path'])
        rows.append(dict(row))
    return rows


def build(root, destination, install=False, compiler=None):
    root, destination = Path(root).resolve(), Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=False)
    folder = root/RELATIVE
    sources = source_inputs(root)
    packages = root/'runtime/python'
    if not (packages/'mitsuba').is_dir():
        packages = Path(importlib.metadata.distribution('mitsuba').locate_file(''))
    versions = {name: next(dist.version for dist in importlib.metadata.distributions(path=[str(packages)])
                          if dist.metadata['Name'].lower() == name)
                for name in ('mitsuba', 'drjit')}
    if versions != {'mitsuba': '3.9.1', 'drjit': '1.5.0'}:
        raise RuntimeError('Native ABI dependency mismatch: '+json.dumps(versions))
    compiler = compiler or ('cl' if os.name == 'nt' else 'g++')
    executable = shutil.which(compiler)
    if not executable:
        raise FileNotFoundError('Native compiler not available: '+compiler)
    support = root/'runtime/sources/imaginery-bsplinecurve'
    includes = [packages/'mitsuba/include', packages/'drjit/include',
                support/'nanobind/include', support/'robin-map/include']
    defines = ['MI_ENABLE_EMBREE=1', 'MI_ENABLE_LLVM=1', 'MI_ENABLE_CUDA=1', 'MI_ENABLE_AUTODIFF=1']
    binary = destination/(PLUGIN+('.dll' if os.name == 'nt' else '.so'))
    source = folder/(PLUGIN+'.cpp')
    if os.name == 'nt':
        from build_native_curve_portable import windows_import_library
        libraries = [windows_import_library(packages/'mitsuba', 'mitsuba', destination),
                     windows_import_library(packages/'drjit', 'drjit-extra', destination),
                     windows_import_library(packages/'drjit', 'drjit-core', destination)]
        command = [executable, '/nologo', '/std:c++17', '/O2', '/MD', '/EHsc', '/bigobj', '/arch:AVX2', '/LD',
                   '/DNOMINMAX', '/D_CRT_SECURE_NO_WARNINGS', *['/D'+x for x in defines],
                   *['/I'+str(x) for x in includes], str(source), '/Fo'+str(destination)+os.sep,
                   '/link', '/OUT:'+str(binary), *map(str, libraries)]
    else:
        command = [executable, '-std=c++17', '-O2', '-march=haswell', '-fno-strict-aliasing', '-fPIC', '-shared',
                   *['-D'+x for x in defines], *['-I'+str(x) for x in includes], str(source),
                   '-L'+str(packages/'mitsuba'), '-L'+str(packages/'drjit'),
                   '-lmitsuba', '-ldrjit-extra', '-ldrjit-core', '-o', str(binary)]
    report = {'schema_version': 1, 'plugin': PLUGIN, 'source_inputs': sources,
              'upstream': 'Mitsuba 3.9.1', 'drjit': '1.5.0', 'platform': platform.system(),
              'architecture': platform.machine(), 'variants': VARIANTS,
              'surface_offset_unit_roundoffs': 16, 'upstream_surface_offset_unit_roundoffs': 1500,
              'cpu_baseline': 'Haswell AVX2/FMA3', 'build_command': command,
              'built_at_utc': datetime.now(timezone.utc).isoformat(),
              'source_manifest_sha256': sha(folder/'SOURCES.json'),
              'build_tool_sha256': sha(__file__), 'installed': False,
              'execution_qualification': 'Not established by compiling; see actual consumer records'}
    log = destination/'build.log'
    with log.open('wb') as stream:
        completed = subprocess.run(command, cwd=destination, stdout=stream, stderr=subprocess.STDOUT, timeout=900)
    report['compiler_exit_code'] = completed.returncode
    if completed.returncode:
        (destination/'build.json').write_text(json.dumps(report, indent=2)+'\n')
        raise RuntimeError('Native compilation failed; see '+str(log))
    if source_inputs(root) != sources:
        raise RuntimeError('Native source changed during compilation')
    magic = binary.read_bytes()[:4]
    if (os.name == 'nt' and not magic.startswith(b'MZ')) or (os.name != 'nt' and magic != b'\x7fELF'):
        raise RuntimeError('Compiler output is not a native plugin')
    report.update(binary='plugins/'+binary.name, sha256=sha(binary), bytes=binary.stat().st_size)
    if install:
        target = folder/'plugins'/binary.name
        target.parent.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.null-plugin-', delete=False) as tmp:
            temporary = Path(tmp.name)
        try:
            shutil.copyfile(binary, temporary)
            if sha(temporary) != report['sha256']:
                raise RuntimeError('Installation copy differs from the compiled candidate')
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        report['installed'] = True
        (folder/'PLUGIN.json').write_text(json.dumps(report, indent=2)+'\n')
    (destination/'build.json').write_text(json.dumps(report, indent=2)+'\n')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package-root', type=Path, default=ROOT)
    parser.add_argument('--build-dir', type=Path, required=True)
    parser.add_argument('--install', action='store_true')
    parser.add_argument('--cxx')
    args = parser.parse_args()
    print(json.dumps(build(args.package_root, args.build_dir, args.install, args.cxx), indent=2))


if __name__ == '__main__':
    main()
