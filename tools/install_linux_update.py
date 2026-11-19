#!/usr/bin/env python3
"""Install or roll back a verified Imaginery Linux runtime overlay."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import platform
import shutil
import sys
import tempfile
import uuid


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def destination(root, relative):
    value = PurePosixPath(relative)
    if value.is_absolute() or not value.parts or any(part in {'..', ''} for part in value.parts):
        raise ValueError('Invalid update path: ' + relative)
    if value.parts[0] in {'assets', 'projects', '.imaginery-updates'}:
        raise ValueError('Update must not replace project/content/state paths: ' + relative)
    path = root.joinpath(*value.parts)
    cursor = path
    while cursor != root:
        if cursor.is_symlink():
            raise ValueError('Update path contains a symbolic link: ' + str(cursor))
        cursor = cursor.parent
    if path.exists() and not path.is_file():
        raise ValueError('Update destination is not a regular file: ' + str(path))
    return path


def atomic_copy(source, target, mode):
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.imaginery-update-', dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'wb') as output, Path(source).open('rb') as stream:
            shutil.copyfileobj(stream, output, 1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
        temporary.chmod(mode & 0o777)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.receipt-', dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, indent=2, ensure_ascii=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def validate_base(root):
    if not sys.platform.startswith('linux') or platform.machine().lower() not in {'x86_64', 'amd64'}:
        raise RuntimeError('This update requires Linux x86-64.')
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError('Run the installer with the studio bundled Python 3.12, using install-update.sh.')
    libc_name, libc_version = platform.libc_ver()
    if libc_name != 'glibc' or tuple(int(part) for part in libc_version.split('.')[:2]) < (2, 28):
        raise RuntimeError('The packaged LuxCore Linux wheel requires glibc 2.28 or newer.')
    required = ['launch.py', 'runtime/cpython/bin/python3.12', 'runtime/lib/libLLVM.so.19.1']
    for name in required:
        if not (root / name).is_file():
            raise RuntimeError('Existing Linux studio bundle is incomplete: ' + name)
    versions = {d.metadata['Name'].lower(): d.version for d in importlib.metadata.distributions(path=[str(root / 'runtime/python')])}
    for package, expected in {'mitsuba': '3.9.1', 'drjit': '1.5.0'}.items():
        if versions.get(package) != expected:
            raise RuntimeError(f'This overlay requires {package} {expected}, found {versions.get(package)}.')


def restore(root, backup, records, check_current):
    # Validate the complete rollback before modifying any file.
    for record in records:
        target = destination(root, record['path'])
        if check_current and (not target.is_file() or sha256(target) != record['installed_sha256']):
            raise RuntimeError('File changed after installation; rollback stopped: ' + record['path'])
        if record['existed'] and sha256(backup / 'files' / record['path']) != record['previous_sha256']:
            raise RuntimeError('Backup checksum failed: ' + record['path'])
    for record in reversed(records):
        target = destination(root, record['path'])
        if record['existed']:
            atomic_copy(backup / 'files' / record['path'], target, record['previous_mode'])
        else:
            target.unlink(missing_ok=True)


def install(root, package):
    manifest_path = package / 'UPDATE_MANIFEST.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('schema_version') != 1 or manifest.get('platform') != 'linux-x86_64-cpython312':
        raise RuntimeError('Unexpected update manifest format/platform.')
    payload = package / 'payload'
    entries = manifest['files']
    paths = [item['path'] for item in entries]
    if len(paths) != len(set(paths)):
        raise RuntimeError('Update manifest has duplicate paths.')
    # All bytes and target paths are checked before any installation begins.
    required_space = 0
    for item in entries:
        source = destination(payload, item['path'])
        target = destination(root, item['path'])
        if not source.is_file() or source.stat().st_size != item['bytes'] or sha256(source) != item['sha256']:
            raise RuntimeError('Update payload checksum failed: ' + item['path'])
        required_space += item['bytes'] + (target.stat().st_size if target.is_file() else 0)
    if shutil.disk_usage(root).free < required_space + 64 * 1024 * 1024:
        raise RuntimeError('Insufficient free space for verified installation and backups.')
    state = root / '.imaginery-updates'
    if state.is_symlink():
        raise RuntimeError('Update state directory must not be a symbolic link.')
    current = state / 'current.json'
    previous_current = json.loads(current.read_text()) if current.is_file() else None
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    identifier = manifest['version'] + '-' + stamp + '-' + uuid.uuid4().hex[:8]
    backup = state / 'backups' / identifier
    backup.mkdir(parents=True)
    receipt = {'schema_version': 1, 'id': identifier, 'version': manifest['version'],
               'manifest_sha256': sha256(manifest_path), 'status': 'installing',
               'previous_current': previous_current, 'files': []}
    atomic_json(backup / 'receipt.json', receipt)
    installed = []
    try:
        for item in entries:
            target = destination(root, item['path'])
            record = {'path': item['path'], 'installed_sha256': item['sha256'], 'existed': target.is_file()}
            if record['existed']:
                record.update(previous_sha256=sha256(target), previous_mode=target.stat().st_mode & 0o777)
                atomic_copy(target, backup / 'files' / item['path'], record['previous_mode'])
            # Persist the rollback journal and retain the old file before replacement.
            receipt['files'].append(record)
            atomic_json(backup / 'receipt.json', receipt)
            installed.append(record)
            atomic_copy(payload / item['path'], target, item['mode'])
        receipt['status'] = 'installed'
        atomic_json(backup / 'receipt.json', receipt)
        atomic_json(current, {'id': identifier, 'version': manifest['version']})
    except BaseException:
        restore(root, backup, installed, check_current=False)
        receipt['status'] = 'installation_failed_and_restored'
        atomic_json(backup / 'receipt.json', receipt)
        raise
    return {'status': 'installed', 'version': manifest['version'], 'files': len(entries),
            'backup': str(backup), 'project_and_asset_files_changed': 0}


def rollback(root):
    state = root / '.imaginery-updates'
    current = state / 'current.json'
    if not current.is_file():
        raise RuntimeError('No installed update receipt was found.')
    pointer = json.loads(current.read_text())
    identifier = pointer['id']
    if Path(identifier).name != identifier:
        raise RuntimeError('Invalid rollback receipt identifier.')
    backup = state / 'backups' / identifier
    receipt = json.loads((backup / 'receipt.json').read_text())
    restore(root, backup, receipt['files'], check_current=True)
    receipt['status'] = 'rolled_back'
    atomic_json(backup / 'receipt.json', receipt)
    if receipt['previous_current'] is None:
        current.unlink()
    else:
        atomic_json(current, receipt['previous_current'])
    return {'status': 'rolled_back', 'id': identifier, 'files': len(receipt['files']),
            'project_and_asset_files_changed': 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('studio', type=Path, help='Existing extracted Linux studio directory')
    parser.add_argument('--package', type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument('--rollback', action='store_true')
    args = parser.parse_args()
    root, package = args.studio.resolve(), args.package.resolve()
    validate_base(root)
    result = rollback(root) if args.rollback else install(root, package)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'Imaginery update: {error}', file=sys.stderr)
        raise SystemExit(1)
