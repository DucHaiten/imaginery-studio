"""Retain, verify and restore native diagnosis evidence with exact byte identities.

All stable source, native EXR/PNG, geometry, worker receipts and test records
are included. The archive deduplicates identical files without rewriting their
contents. Restoring historical absolute strings does not migrate a live session.
Only generated retention output, runtime/python and transient lock paths are
omitted; the index names every omitted path and its reason.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import zipfile


DEFAULT_ROOT = Path(__file__).resolve().parents[1] / 'evidence/native_diagnosis_v051'
MANIFEST_NAME = 'retained-data-manifest.json'
PART_LIMIT = 1_000_000
SCHEMA = 'imaginery.native-diagnosis-retention.v1'
HEX = re.compile(r'[a-f0-9]{64}')


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2,
                       allow_nan=False) + '\n').encode('utf-8')


def file_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def safe_relative(value):
    if not isinstance(value, str) or not value or '\\' in value or '\x00' in value:
        raise ValueError('A retained path must be a nonempty portable relative path')
    path = PurePosixPath(value)
    if not path.parts or path.is_absolute() or path.as_posix() != value or any(
            part in {'.', '..'} or ':' in part for part in path.parts):
        raise ValueError('A retained path may not escape or change its spelling: ' + value)
    return path


def safe_path(root, relative):
    path = safe_relative(relative)
    current = Path(root)
    if current.is_symlink():
        raise ValueError('A retention root may not be a symlink')
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError('A retained path may not traverse a symlink: ' + relative)
    if not current.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError('A retained path escapes its selected root')
    return current


def root_path(path, *, must_exist=True):
    path = Path(path).absolute()
    # Refuse symlink components, including a symlink supplied as the root.
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        if current.is_symlink():
            raise ValueError('Retention roots may not traverse symlinks')
    if must_exist and not path.is_dir():
        raise ValueError('Evidence root must be an existing directory')
    return path.resolve()


def omitted_reason(relative):
    path = safe_relative(relative)
    parts = path.parts
    if parts[0] == 'retained-data' or relative == MANIFEST_NAME:
        return 'generated retention output; excluded to prevent recursive packaging'
    if any(a == 'runtime' and b == 'python' for a, b in zip(parts, parts[1:])):
        return 'runtime interpreter is an external dependency, not diagnostic evidence'
    if '.locks' in parts or path.name.endswith('.lock'):
        return 'transient process coordination lock; contents are not evidence'
    return None


def inventory(root):
    files, omitted = [], []
    for parent, directories, names in os.walk(root, followlinks=False):
        parent = Path(parent)
        directories.sort()
        names.sort()
        kept = []
        for name in directories:
            path = parent / name
            relative = path.relative_to(root).as_posix()
            reason = omitted_reason(relative)
            if reason:
                if PurePosixPath(relative).parts[0] != 'retained-data':
                    omitted.append({'path': relative, 'kind': 'directory', 'recursive': True, 'reason': reason})
            elif path.is_symlink():
                raise ValueError('Evidence contains a symlink: ' + relative)
            else:
                kept.append(name)
        directories[:] = kept
        for name in names:
            path = parent / name
            relative = path.relative_to(root).as_posix()
            reason = omitted_reason(relative)
            if relative == MANIFEST_NAME:
                continue
            if path.is_symlink():
                if not reason:
                    raise ValueError('Evidence contains a symlink: ' + relative)
                omitted.append({'path': relative, 'kind': 'symlink',
                                'link_target': os.readlink(path), 'reason': reason})
                continue
            if not stat.S_ISREG(path.stat().st_mode):
                raise ValueError('Evidence contains a non-regular file: ' + relative)
            row = {'path': relative, 'original_path': str(path),
                   'bytes': path.stat().st_size, 'sha256': file_hash(path)}
            if reason:
                omitted.append({**row, 'kind': 'file', 'reason': reason})
            else:
                safe_path(root, relative)
                files.append(row)
    return sorted(files, key=lambda row: row['path']), sorted(omitted, key=lambda row: row['path'])


def write_zip_entry(archive, name, data):
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)


def atomic_bytes(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + '.', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def pack(root=DEFAULT_ROOT, *, part_bytes=PART_LIMIT):
    root = root_path(root)
    if type(part_bytes) is not int or not 1 <= part_bytes <= PART_LIMIT:
        raise ValueError('Each archive part must contain one to 1000000 bytes')
    files, omitted = inventory(root)
    if not files:
        raise ValueError('There is no stable evidence to retain')
    index = {'schema': SCHEMA, 'original_root': str(root), 'files': files, 'omitted': omitted,
             'generated_outputs_excluded': ['retained-data/**', MANIFEST_NAME],
             'raw_exr_included': True, 'contents_rewritten': False,
             'live_session_relocation_qualified': False,
             'scope': 'Exact stable evidence bytes and original relative paths; absolute strings remain historical provenance.'}
    index_data = json_bytes(index)
    with tempfile.TemporaryDirectory(prefix='imaginery-diagnosis-retain-') as temp:
        archive_path = Path(temp) / 'native-diagnosis-evidence.zip'
        unique = {}
        for row in files:
            unique.setdefault(row['sha256'], row)
        with zipfile.ZipFile(archive_path, 'w', allowZip64=True) as archive:
            write_zip_entry(archive, 'index.json', index_data)
            for identity, row in sorted(unique.items()):
                payload = safe_path(root, row['path']).read_bytes()
                if len(payload) != row['bytes'] or hashlib.sha256(payload).hexdigest() != identity:
                    raise ValueError('Evidence changed while packaging: ' + row['path'])
                write_zip_entry(archive, 'objects/' + identity, payload)
        # Catch changed duplicate files and additions/removals during capture.
        final_files, _ = inventory(root)
        if final_files != files:
            raise ValueError('Evidence tree changed during packaging; retain a settled snapshot')
        archive_sha = file_hash(archive_path)
        relative_dir = 'retained-data/' + archive_sha
        generation = safe_path(root, relative_dir)
        generation.mkdir(parents=True, exist_ok=True)
        parts = []
        with archive_path.open('rb') as stream:
            number = 1
            while payload := stream.read(part_bytes):
                relative = relative_dir + '/native-diagnosis-evidence.zip.part' + str(number).zfill(3)
                path = safe_path(root, relative)
                if path.exists():
                    if path.read_bytes() != payload:
                        raise ValueError('An existing retained part has different bytes')
                else:
                    with path.open('xb') as target:
                        target.write(payload)
                parts.append({'path': relative, 'bytes': len(payload),
                              'sha256': hashlib.sha256(payload).hexdigest()})
                number += 1
        manifest = {'schema': SCHEMA, 'archive_sha256': archive_sha,
                    'archive_bytes': archive_path.stat().st_size,
                    'index_sha256': hashlib.sha256(index_data).hexdigest(),
                    'parts': parts, 'part_limit_bytes': part_bytes,
                    'retained_file_count': len(files), 'unique_object_count': len(unique),
                    'retained_logical_bytes': sum(row['bytes'] for row in files),
                    'omitted_count': len(omitted), 'raw_exr_included': True,
                    'restore_tool': 'tools/retain_native_diagnosis_evidence.py',
                    'live_session_relocation_qualified': False,
                    'scope': index['scope']}
        # A generation keeps its own manifest. The root pointer is published
        # only after verification; older generations are never deleted.
        generation_manifest = generation / 'manifest.json'
        generation_record = {**manifest, 'parts': [{**row, 'path': PurePosixPath(row['path']).name}
                                                  for row in parts]}
        generation_payload = json_bytes(generation_record)
        if generation_manifest.exists() and generation_manifest.read_bytes() != generation_payload:
            raise ValueError('An existing retained generation has a different manifest')
        atomic_bytes(generation_manifest, generation_payload)
        result = verify_manifest(manifest, root)
        atomic_bytes(safe_path(root, MANIFEST_NAME), json_bytes(manifest))
        return {**result, 'manifest': str(root / MANIFEST_NAME),
                'published_part_count': len(parts)}


def validate_file_rows(index):
    if index.get('schema') != SCHEMA or not isinstance(index.get('files'), list):
        raise ValueError('Unrecognized evidence archive index')
    files, seen, objects = [], set(), {}
    for row in index['files']:
        path = safe_relative(row['path']).as_posix()
        if path in seen:
            raise ValueError('Duplicate retained destination: ' + path)
        if type(row['bytes']) is not int or row['bytes'] < 0 or not HEX.fullmatch(row['sha256']):
            raise ValueError('Invalid retained object identity or size')
        if row['sha256'] in objects and objects[row['sha256']] != row['bytes']:
            raise ValueError('One retained object declares conflicting lengths')
        seen.add(path)
        objects[row['sha256']] = row['bytes']
        files.append(row)
    for path in seen:
        if any(parent.as_posix() in seen for parent in PurePosixPath(path).parents if str(parent) != '.'):
            raise ValueError('A retained file is also the parent of another file')
    return files, objects


def verify_manifest(manifest, archive_root, *, destination=None):
    archive_root = root_path(archive_root)
    if manifest.get('schema') != SCHEMA or not HEX.fullmatch(manifest.get('archive_sha256', '')):
        raise ValueError('Unrecognized retention manifest')
    target = root_path(destination, must_exist=False) if destination is not None else None
    parts = manifest.get('parts')
    if not isinstance(parts, list) or not parts:
        raise ValueError('Retention manifest needs ordered archive parts')
    seen_parts, total, digest = set(), 0, hashlib.sha256()
    with tempfile.TemporaryFile() as assembled:
        for row in parts:
            relative = row['path']
            if relative in seen_parts or type(row['bytes']) is not int or not 1 <= row['bytes'] <= PART_LIMIT:
                raise ValueError('Invalid or duplicate archive part')
            seen_parts.add(relative)
            path = safe_path(archive_root, relative)
            payload = path.read_bytes()
            if len(payload) != row['bytes'] or hashlib.sha256(payload).hexdigest() != row['sha256']:
                raise ValueError('Archive part differs from its retained identity: ' + relative)
            assembled.write(payload)
            digest.update(payload)
            total += len(payload)
        if total != manifest['archive_bytes'] or digest.hexdigest() != manifest['archive_sha256']:
            raise ValueError('Assembled archive identity differs')
        assembled.seek(0)
        with zipfile.ZipFile(assembled) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ValueError('The evidence archive contains duplicate entries')
            index_data = archive.read('index.json')
            if hashlib.sha256(index_data).hexdigest() != manifest['index_sha256']:
                raise ValueError('Retained evidence index differs')
            index = json.loads(index_data)
            files, objects = validate_file_rows(index)
            if set(names) != {'index.json'} | {'objects/' + identity for identity in objects}:
                raise ValueError('Archive entries differ from the exact retained object set')
            if (len(files) != manifest['retained_file_count'] or len(objects) != manifest['unique_object_count']
                    or len(index.get('omitted', [])) != manifest['omitted_count']
                    or sum(row['bytes'] for row in files) != manifest['retained_logical_bytes']):
                raise ValueError('Retention manifest counts differ from its archive')
            # Validate every object and every existing destination before any
            # restoration write, so a late conflict cannot cause a partial copy.
            for identity, size in objects.items():
                if archive.getinfo('objects/' + identity).file_size != size:
                    raise ValueError('Retained object length differs')
                payload = archive.read('objects/' + identity)
                if len(payload) != size or hashlib.sha256(payload).hexdigest() != identity:
                    raise ValueError('Retained object bytes differ')
            if target is not None:
                for row in files:
                    path = safe_path(target, row['path'])
                    if path.exists() and (not path.is_file() or path.stat().st_size != row['bytes']
                                          or file_hash(path) != row['sha256']):
                        raise ValueError('Refusing to replace different existing evidence: ' + row['path'])
                    for parent in path.parents:
                        if parent == target.parent:
                            break
                        if parent.exists() and not parent.is_dir():
                            raise ValueError('A destination parent is not a directory')
                for row in files:
                    path = safe_path(target, row['path'])
                    if not path.exists():
                        path.parent.mkdir(parents=True, exist_ok=True)
                        safe_path(target, row['path'])
                        with path.open('xb') as stream, archive.open('objects/' + row['sha256']) as source:
                            shutil.copyfileobj(source, stream)
                    if file_hash(path) != row['sha256']:
                        raise ValueError('Restored evidence identity differs: ' + row['path'])
            return {'status': 'verified' if target is None else 'restored_and_verified',
                    'archive_sha256': manifest['archive_sha256'], 'archive_bytes': total,
                    'retained_files': len(files), 'unique_objects': len(objects),
                    'omitted_paths': len(index.get('omitted', [])),
                    'raw_exr_files': sum(row['path'].lower().endswith('.exr') for row in files),
                    'destination': str(target) if target is not None else None,
                    'live_session_relocation_qualified': False}


def verify(manifest_path, *, destination=None):
    manifest_path = Path(manifest_path).absolute()
    root = root_path(manifest_path.parent)
    manifest = json.loads(safe_path(root, manifest_path.name).read_bytes())
    return verify_manifest(manifest, root, destination=destination)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    capture = sub.add_parser('pack', help='Retain all stable evidence, including raw native EXRs')
    capture.add_argument('--root', type=Path, default=DEFAULT_ROOT)
    capture.add_argument('--part-bytes', type=int, default=PART_LIMIT)
    for name in ('verify', 'restore'):
        command = sub.add_parser(name)
        command.add_argument('--manifest', type=Path, default=DEFAULT_ROOT / MANIFEST_NAME)
        if name == 'restore':
            command.add_argument('--destination', type=Path, required=True)
    args = parser.parse_args(argv)
    result = (pack(args.root, part_bytes=args.part_bytes) if args.command == 'pack'
              else verify(args.manifest, destination=getattr(args, 'destination', None)))
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
