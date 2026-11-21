#!/usr/bin/env python3
"""Extend a copied, verified Windows baseline with the exact v0.5 closure.

The released Mitsuba/DrJit/LLVM/curve ABI remains byte-identical. New Python
wheels, Bullet source, Cairo DLLs, FFmpeg and model payloads have pinned hashes.
Run with the build host CPython3.12 after enabling the x64 MSVC environment.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as metadata
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import time
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ICU_SYSTEM_ALIASES = {'icudt.dll', 'icuin.dll', 'icuio.dll', 'icutest.dll', 'icutu.dll', 'icuuc.dll'}


def retained_cairo_dll(name):
    # Qt6Core uses the Windows ICU ABI (ucnv_open, not ucnv_open_75).
    # Conda's unversioned aliases contain the versioned ICU75 exports and would
    # shadow the OS DLL through AddDllDirectory. Conda consumers import the
    # versioned names directly, so retain those binaries and omit the aliases.
    return name.lower().endswith('.dll') and name.lower() not in ICU_SYSTEM_ALIASES


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def normalized(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def download(item, cache):
    path = cache / item['url'].rsplit('/', 1)[1]
    if not (path.is_file() and path.stat().st_size == item['bytes'] and sha(path) == item['sha256']):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.download')
        with urlopen(Request(item['url'], headers={'User-Agent': 'Imaginery-Studio/0.5.0'}), timeout=120) as response:
            with temporary.open('wb') as stream:
                shutil.copyfileobj(response, stream)
        if temporary.stat().st_size != item['bytes'] or sha(temporary) != item['sha256']:
            raise RuntimeError('Pinned download identity mismatch: ' + item['url'])
        temporary.replace(path)
    return path


def copy_tree(source, target):
    if source.is_dir():
        shutil.copytree(source, target, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'node_modules', '.git'))


def runtime_core(root):
    paths = [root/'runtime/lib/LLVM-C.dll']
    for relative in ('runtime/python/drjit', 'runtime/python/mitsuba', 'runtime/native'):
        paths.extend(path for path in (root/relative).rglob('*') if path.is_file() and path.suffix != '.pyc' and '__pycache__' not in path.parts)
    if not paths[0].is_file() or not any(path.name == 'drjit-core.dll' for path in paths):
        raise RuntimeError('A verified native Windows baseline must be copied before extending it')
    return {path.relative_to(root).as_posix(): sha(path) for path in paths}


def command(arguments, log):
    with log.open('a', encoding='utf-8') as stream:
        stream.write('\nCOMMAND ' + json.dumps(list(map(str, arguments))) + '\n'); stream.flush()
        result = subprocess.run(list(map(str, arguments)), stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        print(log.read_text(encoding='utf-8', errors='replace')[-20000:], flush=True)
        raise RuntimeError('Runtime build command failed: ' + str(arguments[0]))


def remove_distribution(dist, target):
    for relative in dist.files or []:
        path = (target/str(relative)).resolve()
        if path.is_relative_to(target) and path.is_file():
            path.unlink()
    for folder in sorted(target.rglob('*'), key=lambda p:len(p.parts), reverse=True):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def install_python(root, cache, receipts, log):
    target = root/'runtime/python'
    lock = ROOT/'requirements-runtime-v050-windows.lock'
    expected = {normalized(name):version for name,version in
                (line.split('==') for line in lock.read_text().splitlines() if line and not line.startswith('#'))}
    installed = {normalized(dist.metadata['Name']):dist for dist in metadata.distributions(path=[str(target)])}
    changed = {name for name,version in expected.items() if name not in installed or installed[name].version != version}
    protected = {'mitsuba', 'drjit', 'pyside6-essentials', 'shiboken6', 'python-fcl', 'pyluxcore', 'pyoidn'}
    if changed & protected:
        raise RuntimeError('The released native baseline differs from required ABI pins: ' + str(sorted(changed & protected)))
    wheels = json.loads((ROOT/'tools/windows_python_v050_wheels.json').read_text())['packages']
    payload = [download(item, cache/'wheels') for item in wheels if normalized(item['name']) in changed]
    for name in sorted(changed & set(installed)):
        remove_distribution(installed[name], target)
    if payload:
        command([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-deps', '--no-compile',
                 '--upgrade', '--target', target, '--report', receipts/'python-wheel-install.json', *payload], log)
    if 'pybullet' in changed:
        source = json.loads((ROOT/'tools/windows_runtime_v050_sources.json').read_text())['pybullet']
        archive = download(source, cache/'sources')
        wheel_dir = cache/'bullet-wheel'; wheel_dir.mkdir(exist_ok=True)
        build_basis = {'source_sha256':source['sha256'], 'python':sys.version,
                       'compiler_toolset':os.environ.get('VCToolsVersion'),
                       'build_packages':{name:metadata.version(name) for name in ('setuptools','wheel','Cython','numpy')}}
        cached_receipt = wheel_dir/'BULLET_WINDOWS_WHEEL.json'
        built = list(wheel_dir.glob('pybullet-3.2.7-cp312-cp312-win_amd64.whl'))
        retained = json.loads(cached_receipt.read_text()) if cached_receipt.is_file() else {}
        reuse = (len(built) == 1 and retained.get('build_basis') == build_basis and
                 retained.get('sha256') == sha(built[0]) and retained.get('bytes') == built[0].stat().st_size)
        if not reuse:
            for path in built:
                path.unlink()
            command([sys.executable, '-m', 'pip', 'wheel', '--no-cache-dir', '--no-deps', '--no-build-isolation', '--wheel-dir', wheel_dir, archive], log)
            built = list(wheel_dir.glob('pybullet-3.2.7-cp312-cp312-win_amd64.whl'))
        if len(built) != 1:
            raise RuntimeError('Bullet build did not produce the required CPython3.12 x64 wheel')
        cached_receipt.write_text(json.dumps({'build_basis':build_basis, 'sha256':sha(built[0]),
                                             'bytes':built[0].stat().st_size}, indent=2))
        command([sys.executable, '-m', 'pip', 'install', '--no-deps', '--no-compile', '--upgrade', '--target', target,
                 '--report', receipts/'bullet-install.json', built[0]], log)
        source_dir = root/'runtime/sources/native-python'; source_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(archive, source_dir/archive.name)
        (source_dir/'BULLET_WINDOWS_BUILD.json').write_text(json.dumps({'source':source, 'compiler':'MSVC x64',
            'python':sys.version, 'wheel':built[0].name, 'wheel_sha256':sha(built[0]), 'bytes':built[0].stat().st_size,
            'build_basis':build_basis, 'verified_cached_wheel_reused':reuse}, indent=2))
        shutil.copy2(log, source_dir/'build.log')
    actual = {normalized(dist.metadata['Name']):dist for dist in metadata.distributions(path=[str(target)])}
    from packaging.requirements import Requirement
    audit = []
    for name,version in expected.items():
        if name not in actual or actual[name].version != version:
            raise RuntimeError('Runtime dependency not installed exactly: ' + name + '==' + version)
        for expression in actual[name].requires or []:
            dependency = Requirement(expression)
            if dependency.marker and not dependency.marker.evaluate({'extra':''}):
                continue
            resolved = actual.get(normalized(dependency.name))
            if resolved is None or (dependency.specifier and resolved.version not in dependency.specifier):
                raise RuntimeError(name + ' has an unresolved runtime requirement: ' + expression)
            audit.append({'package':name, 'requires':expression, 'version':resolved.version})
    shutil.copy2(lock, root/'runtime/requirements.lock')
    shutil.copy2(ROOT/'tools/windows_python_v050_wheels.json', receipts/'python-wheel-sources.json')
    return actual, audit


def extract_conda(archive):
    streams = []
    if archive.suffix == '.conda':
        import zstandard
        with zipfile.ZipFile(archive) as container:
            for member in container.namelist():
                if member.endswith('.tar.zst'):
                    with zstandard.ZstdDecompressor().stream_reader(io.BytesIO(container.read(member))) as stream:
                        streams.append(stream.read())
    else:
        with tarfile.open(archive, 'r:*') as container:
            for member in container:
                if member.isfile():
                    yield member.name, container.extractfile(member).read()
        return
    for data in streams:
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as container:
            for member in container:
                if member.isfile():
                    yield member.name, container.extractfile(member).read()


def install_native_tools(root, cache, receipts):
    sources = json.loads((ROOT/'tools/windows_runtime_v050_sources.json').read_text())
    extracted, omitted = [], []
    cairo_bin = root/'runtime/cairo/bin'
    if cairo_bin.is_dir():
        for path in cairo_bin.iterdir():
            if path.name.lower() in ICU_SYSTEM_ALIASES:
                path.unlink()
    for package in sources['cairo']['packages']:
        archive = download(package, cache/'cairo')
        for relative,data in extract_conda(archive):
            path = Path(relative)
            if path.is_absolute() or '..' in path.parts:
                raise ValueError('Native archive path escapes its package')
            target = None
            if relative.startswith('Library/bin/') and path.suffix.lower() == '.dll':
                if not retained_cairo_dll(path.name):
                    omitted.append({'path':relative, 'package':package['name'],
                                    'reason':'versioned ICU alias would shadow the Windows ICU ABI used by Qt'})
                    continue
                target = root/'runtime/cairo/bin'/path.name
            elif relative.startswith('info/'):
                target = root/'runtime/licenses/cairo'/package['name']/relative
            elif path.suffix.lower() in {'.ttf', '.otf'}:
                target = root/'assets/fonts'/path.name
            if target:
                target.parent.mkdir(parents=True, exist_ok=True); target.write_bytes(data)
                extracted.append({'path':target.relative_to(root).as_posix(), 'sha256':sha(target), 'package':package['name']})
    (root/'runtime/cairo/fonts.conf').write_text('<?xml version="1.0"?>\n<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n'
        '<fontconfig><dir prefix="relative">../../assets/fonts</dir><cachedir prefix="xdg">fontconfig</cachedir></fontconfig>\n',encoding='utf-8')
    ffmpeg = download(sources['ffmpeg'], cache/'ffmpeg')
    binaries = root/'runtime/bin'; binaries.mkdir(exist_ok=True)
    notices = root/'runtime/licenses/ffmpeg-v050'; notices.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ffmpeg) as archive:
        for member in archive.namelist():
            name = Path(member).name
            if name in {'ffmpeg.exe', 'ffprobe.exe'}:
                (binaries/name).write_bytes(archive.read(member))
            elif name and any(word in name.lower() for word in ('license', 'readme')) and not member.endswith('/'):
                (notices/name).write_bytes(archive.read(member))
    if not (binaries/'ffprobe.exe').is_file():
        raise RuntimeError('FFmpeg source archive did not contain ffprobe')
    (receipts/'native-sources.json').write_text(json.dumps(sources, indent=2))
    (receipts/'cairo-files.json').write_text(json.dumps(extracted, indent=2))
    (receipts/'cairo-omitted-aliases.json').write_text(json.dumps(omitted, indent=2))


def assemble(root, cache, commit):
    if sys.platform != 'win32' or sys.version_info[:2] != (3,12):
        raise RuntimeError('Windows v0.5 assembly requires Windows CPython3.12 x64')
    started = time.monotonic(); before = runtime_core(root)
    receipts = root/'runtime/v050-build'; receipts.mkdir(exist_ok=True)
    log = cache/'build.log'; cache.mkdir(parents=True, exist_ok=True)
    for name in ('app','tools','tests','docs','vendor'):
        target = root/name
        if target.is_dir():shutil.rmtree(target)
        copy_tree(ROOT/name, target)
    copy_tree(ROOT/'assets', root/'assets')
    from package_v050 import copy_release_evidence
    copy_release_evidence(ROOT, root)
    from fetch_asset_library import restore as restore_assets
    assets = restore_assets(root,cache=cache/'assets')
    (receipts/'offline-assets.json').write_text(json.dumps(assets,indent=2)+'\n')
    for pattern in ('launch.py','run-studio*','requirements*.txt','requirements*.lock','README*','LICENSE*','NOTICE*'):
        for source in ROOT.glob(pattern):
            if source.is_file():shutil.copy2(source, root/source.name)
    installed, audit = install_python(root, cache, receipts, log)
    install_native_tools(root, cache, receipts)
    # Only declared source manifests are needed in Git; large weights are fetched
    # by immutable URLs and verified before becoming part of the full package.
    for source in (ROOT/'runtime/models').rglob('*'):
        if source.is_file() and source.suffix.lower() in {'.json','.md','.txt','.ts'}:
            target = root/'runtime/models'/source.relative_to(ROOT/'runtime/models')
            target.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(source, target)
    from fetch_models_v050 import fetch
    models = fetch(root/'runtime/models')
    after = runtime_core(root)
    if before != after:
        raise RuntimeError('The preserved Mitsuba/DrJit/LLVM/curve baseline changed')
    from package_application_update import application_native_core
    core = application_native_core(root)
    if not core:
        raise RuntimeError('Windows v0.5 requires the verified owned-context DrJit overlay')
    from install_application_update import app_version
    if app_version(root) != '0.5.0':
        raise RuntimeError('Full v0.5 packaging requires application version0.5.0')
    release = {'schema_version':2, 'application_version':'0.5.0', 'kind':'complete-application-and-runtime',
        'source_commit':commit, 'application_native_core':core, 'runtime_baseline':'0.2.0',
        'baseline_native_core_preserved':True, 'runtime_extended':True, 'gpu_hardware_revalidated':False}
    (root/'APPLICATION_RELEASE.json').write_text(json.dumps(release, indent=2))
    distributions = [{'name':dist.metadata['Name'], 'version':dist.version,
                      'license':dist.metadata.get('License-Expression') or dist.metadata.get('License')}
                     for dist in installed.values()]
    (receipts/'BUILD.json').write_text(json.dumps({'status':'built', 'seconds':time.monotonic()-started,
        'preserved_core_files':before, 'dependency_resolution':audit, 'models':models, 'offline_assets':assets,
        'source_commit':commit, 'python_distributions':distributions}, indent=2))
    from package_v050 import runtime_manifest
    command([sys.executable,str(ROOT/'tools/build_gpu_deform.py'),'--root',str(root)],receipts/'gpu-deformation-build.log')
    command([sys.executable,str(ROOT/'tools/build_gpu_raster.py'),'--root',str(root)],receipts/'gpu-raster-build.log')
    command([sys.executable,str(ROOT/'tools/build_gpu_transport.py'),'--root',str(root)],receipts/'gpu-queue-build.log')
    runtime_manifest(root, distributions=distributions, dependency_resolution=audit)
    print(json.dumps({'status':'assembled', 'root':str(root), 'packages':len(distributions),
                      'preserved_core_files':len(before), 'seconds':time.monotonic()-started}), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--source-commit', required=True)
    args = parser.parse_args(); assemble(args.root.resolve(), args.cache.resolve(), args.source_commit)
