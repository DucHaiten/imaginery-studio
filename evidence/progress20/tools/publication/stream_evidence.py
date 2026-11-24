#!/usr/bin/env python3
"""Lossless multi-root evidence inventory and multipart content-addressed ZIP.

No implicit exclusions. Symlinks are recorded without following them. Pack
streams directly into bounded parts; verify reads those parts without joining
them. Source plans are local records; archive manifests contain virtual paths,
exact modes, hashes and sizes. Existing outputs are never overwritten.
"""
from __future__ import annotations

import argparse
import bisect
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import zipfile

SCHEMA = 'imaginery.content-addressed-evidence.v2'
CHUNK = 1024 * 1024


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n').encode()


def write_json(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(canonical(value))


def logical(name):
    p = PurePosixPath(name)
    if (not isinstance(name, str) or not name or '\\' in name or '\0' in name or ':' in name
            or p.is_absolute() or str(p) != name or any(x in ('', '.', '..') for x in name.split('/'))):
        raise ValueError('Unsafe virtual path: ' + repr(name))
    return name


def stamp(path):
    s = Path(path).lstat()
    return {key: getattr(s, key) for key in ('st_dev', 'st_ino', 'st_mode', 'st_size', 'st_mtime_ns', 'st_ctime_ns')}


@contextlib.contextmanager
def source_stream(source):
    if source['type'] == 'file':
        with Path(source['path']).open('rb') as stream:
            yield stream
    elif source['type'] == 'git_blob':
        if not re.fullmatch('[0-9a-f]{40}', source['git_sha']):
            raise ValueError('Invalid Git object identity')
        env = os.environ.copy(); env['GIT_NO_LAZY_FETCH'] = '1'; env['GIT_TERMINAL_PROMPT'] = '0'
        process = subprocess.Popen(['git', '-C', source['repo'], 'cat-file', 'blob', source['git_sha']],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        try:
            yield process.stdout
        finally:
            process.stdout.close()
            error = process.stderr.read(); code = process.wait(); process.stderr.close()
            if code:
                raise ValueError('Unavailable local Git blob: ' + source['git_sha'] + ': ' + error.decode(errors='replace'))
    else:
        raise ValueError('Unsupported source type')


def hashed(source, sink=None):
    digest = hashlib.sha256(); count = 0
    with source_stream(source) as stream:
        while data := stream.read(CHUNK):
            digest.update(data); count += len(data)
            if sink is not None:
                sink.write(data)
    return digest.hexdigest(), count


def root_rows(root, prefix):
    root = Path(root).absolute(); logical(prefix)
    if not root.is_dir() or root.is_symlink():
        raise ValueError('Root must be an ordinary directory: ' + str(root))
    yield root, prefix
    for directory, dirs, names in os.walk(root, followlinks=False):
        for name in sorted(dirs + names):
            p = Path(directory) / name
            yield p, logical(prefix + '/' + p.relative_to(root).as_posix())


def inventory(selection):
    entries, objects, seen, cache, root_members = [], {}, set(), {}, []

    def add(path, virtual):
        virtual = logical(virtual)
        if virtual in seen:
            raise ValueError('Duplicate virtual path: ' + virtual)
        seen.add(virtual); before = stamp(path)
        row = {'path': virtual, 'mode': stat.S_IMODE(before['st_mode']), 'source_path': str(path), 'stamp': before}
        if stat.S_ISDIR(before['st_mode']):
            row['type'] = 'directory'
        elif stat.S_ISLNK(before['st_mode']):
            row.update(type='symlink', target=os.readlink(path))
        elif stat.S_ISREG(before['st_mode']):
            source = {'type': 'file', 'path': str(path)}
            key = tuple(before.values())
            if key not in cache:
                cache[key] = hashed(source)
            sha, size = cache[key]
            if stamp(path) != before:
                raise ValueError('Source changed during inventory: ' + str(path))
            row.update(type='file', sha256=sha, size=size, source=source)
            objects.setdefault(sha, {'size': size, 'source': source})
        else:
            raise ValueError('Cannot preserve special file: ' + str(path))
        entries.append(row)

    for root in selection.get('roots', []):
        membership = []
        for path, virtual in root_rows(root['source'], root['prefix']):
            add(path, virtual); membership.append(virtual)
        root_members.append({**root, 'members': sorted(membership)})
    for item in selection.get('files', []):
        virtual = logical(item['path']); source = item['source']
        if source['type'] == 'file':
            add(Path(source['path']).absolute(), virtual)
            row = entries[-1]
        else:
            if virtual in seen:
                raise ValueError('Duplicate virtual path: ' + virtual)
            seen.add(virtual); sha, size = hashed(source)
            row = {'path': virtual, 'type': 'file', 'mode': int(item.get('mode', 0o644)),
                   'sha256': sha, 'size': size, 'source': source}
            entries.append(row); objects.setdefault(sha, {'size': size, 'source': source})
        if 'sha256' in item and item['sha256'] != row.get('sha256'):
            raise ValueError('Pinned source SHA-256 mismatch: ' + virtual)
        if 'size' in item and item['size'] != row.get('size'):
            raise ValueError('Pinned source size mismatch: ' + virtual)
    entries.sort(key=lambda r: r['path'])
    plan = {'schema': SCHEMA, 'selection': selection, 'root_members': root_members, 'entries': entries,
            'objects': objects, 'summary': {'entries': len(entries), 'files': sum(r['type'] == 'file' for r in entries),
            'symlinks': sum(r['type'] == 'symlink' for r in entries), 'unique_payloads': len(objects),
            'source_bytes': sum(r.get('size', 0) for r in entries),
            'unique_payload_bytes': sum(r['size'] for r in objects.values())}}
    validate_manifest(manifest_from_plan(plan))
    return plan


def manifest_from_plan(plan):
    keys = ('path', 'type', 'mode', 'size', 'sha256', 'target')
    return {'schema': SCHEMA, 'entries': [{k: row[k] for k in keys if k in row} for row in plan['entries']]}


def validate_manifest(manifest):
    if manifest.get('schema') != SCHEMA:
        raise ValueError('Unexpected evidence schema')
    seen, objects, nondirs = set(), {}, set()
    for row in manifest['entries']:
        name = logical(row['path'])
        if name in seen or type(row['mode']) is not int or not 0 <= row['mode'] <= 0o7777:
            raise ValueError('Duplicate path or invalid mode: ' + name)
        seen.add(name)
        if row['type'] != 'directory':
            nondirs.add(name)
        if row['type'] == 'file':
            sha, size = row['sha256'], row['size']
            if not re.fullmatch('[0-9a-f]{64}', sha) or type(size) is not int or size < 0:
                raise ValueError('Invalid payload record')
            if sha in objects and objects[sha] != size:
                raise ValueError('Conflicting payload sizes')
            objects[sha] = size
        elif row['type'] == 'symlink':
            if not isinstance(row['target'], str) or '\0' in row['target']:
                raise ValueError('Invalid symlink target')
        elif row['type'] != 'directory':
            raise ValueError('Unsupported entry type')
    if any(str(parent) in nondirs for name in seen for parent in PurePosixPath(name).parents):
        raise ValueError('A file or symlink is used as a parent directory')
    return objects


def unchanged(plan):
    for row in plan['entries']:
        if 'stamp' in row and stamp(row['source_path']) != row['stamp']:
            raise ValueError('Source changed after inventory: ' + row['source_path'])
    for root in plan['root_members']:
        if sorted(v for _, v in root_rows(root['source'], root['prefix'])) != root['members']:
            raise ValueError('Source tree membership changed: ' + root['source'])


class PartWriter:
    def __init__(self, directory, limit):
        self.directory = Path(directory); self.directory.mkdir(parents=True, exist_ok=False)
        if not 1024 <= limit <= 32 * CHUNK:
            raise ValueError('Part limit must be between 1 KiB and 32 MiB')
        self.limit, self.position, self.parts, self.stream = limit, 0, [], None
        self.whole = hashlib.sha256()

    def tell(self):
        return self.position

    def seek(self, *_):
        raise io.UnsupportedOperation('Sequential multipart writer')

    def flush(self):
        if self.stream is not None:
            self.stream.flush()

    def close_part(self):
        if self.stream is None:
            return
        self.stream.close()
        p = self.directory / self.name
        git = hashlib.sha1(b'blob ' + str(self.count).encode() + b'\0')
        with p.open('rb') as stream:
            while data := stream.read(CHUNK):
                git.update(data)
        self.parts.append({'name': self.name, 'size': self.count, 'sha256': self.part_hash.hexdigest(), 'git_blob_sha': git.hexdigest()})
        self.stream = None

    def write(self, data):
        data = memoryview(data); total = len(data)
        while data:
            if self.stream is None:
                self.name = 'part-%05d.bin' % (len(self.parts) + 1)
                self.stream = (self.directory / self.name).open('xb')
                self.count = 0; self.part_hash = hashlib.sha256()
            take = min(len(data), self.limit - self.count); portion = data[:take]
            self.stream.write(portion); self.part_hash.update(portion); self.whole.update(portion)
            self.count += take; self.position += take; data = data[take:]
            if self.count == self.limit:
                self.close_part()
        return total

    def finish(self, manifest_sha):
        self.close_part()
        index = {'schema': 'imaginery.multipart-zip.v1', 'size': self.position, 'sha256': self.whole.hexdigest(),
                 'manifest_sha256': manifest_sha, 'part_limit': self.limit, 'parts': self.parts}
        write_json(self.directory / 'index.json', index)
        return index


class PartReader(io.RawIOBase):
    def __init__(self, index_path):
        self.index_path = Path(index_path); self.index = json.loads(self.index_path.read_text())
        if self.index.get('schema') != 'imaginery.multipart-zip.v1':
            raise ValueError('Unexpected multipart schema')
        self.position = 0; self.offsets = [0]
        for i, part in enumerate(self.index['parts'], 1):
            if part['name'] != 'part-%05d.bin' % i or type(part['size']) is not int or part['size'] <= 0:
                raise ValueError('Invalid multipart ordering or size')
            self.offsets.append(self.offsets[-1] + part['size'])
        if self.offsets[-1] != self.index['size']:
            raise ValueError('Multipart size sum mismatch')

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        position = offset + (0 if whence == 0 else self.position if whence == 1 else self.offsets[-1] if whence == 2 else -10**30)
        if position < 0:
            raise ValueError('Invalid stream seek')
        self.position = position; return position

    def read(self, size=-1):
        remaining = self.offsets[-1] - self.position
        if remaining <= 0:
            return b''
        size = remaining if size < 0 else min(size, remaining)
        chunks = []
        while size:
            i = bisect.bisect_right(self.offsets, self.position) - 1
            part = self.index['parts'][i]; take = min(size, self.offsets[i + 1] - self.position)
            with (self.index_path.parent / part['name']).open('rb') as stream:
                stream.seek(self.position - self.offsets[i]); data = stream.read(take)
            if len(data) != take:
                raise ValueError('Truncated multipart file')
            chunks.append(data); self.position += take; size -= take
        return b''.join(chunks)

    def authenticate(self):
        expected = {'index.json', *(p['name'] for p in self.index['parts'])}
        if {p.name for p in self.index_path.parent.iterdir()} != expected:
            raise ValueError('Missing or undeclared multipart file')
        whole = hashlib.sha256()
        for part in self.index['parts']:
            p = self.index_path.parent / part['name']
            if p.is_symlink() or not p.is_file() or p.stat().st_size != part['size']:
                raise ValueError('Invalid multipart file')
            sha = hashlib.sha256(); git = hashlib.sha1(b'blob ' + str(part['size']).encode() + b'\0')
            with p.open('rb') as stream:
                while data := stream.read(CHUNK):
                    sha.update(data); git.update(data); whole.update(data)
            if sha.hexdigest() != part['sha256'] or git.hexdigest() != part['git_blob_sha']:
                raise ValueError('Multipart file hash mismatch')
        if whole.hexdigest() != self.index['sha256']:
            raise ValueError('Full archive hash mismatch')


def zipinfo(name, level):
    row = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0)); row.create_system = 3
    row.compress_type = zipfile.ZIP_DEFLATED; row._compresslevel = level
    row.external_attr = (stat.S_IFREG | 0o444) << 16
    return row


def pack(plan, directory, part_bytes=4 * CHUNK, level=6):
    unchanged(plan); manifest = canonical(manifest_from_plan(plan)); writer = PartWriter(directory, part_bytes)
    try:
        with zipfile.ZipFile(writer, 'w', allowZip64=True) as archive:
            archive.writestr(zipinfo('manifest.json', level), manifest)
            for sha, obj in sorted(plan['objects'].items()):
                with archive.open(zipinfo('blobs/' + sha, level), 'w', force_zip64=True) as sink:
                    actual, size = hashed(obj['source'], sink)
                if actual != sha or size != obj['size']:
                    raise ValueError('Payload changed while packing: ' + sha)
        unchanged(plan)
        return writer.finish(hashlib.sha256(manifest).hexdigest())
    finally:
        writer.close_part()


def verify(index_path):
    reader = PartReader(index_path); reader.authenticate()
    with zipfile.ZipFile(reader) as archive:
        encoded = archive.read('manifest.json')
        if hashlib.sha256(encoded).hexdigest() != reader.index['manifest_sha256']:
            raise ValueError('Manifest hash mismatch')
        manifest = json.loads(encoded); objects = validate_manifest(manifest)
        names = archive.namelist()
        if len(names) != len(set(names)) or set(names) != {'manifest.json', *('blobs/' + sha for sha in objects)}:
            raise ValueError('Missing, duplicate or undeclared ZIP member')
        for sha, size in objects.items():
            if archive.getinfo('blobs/' + sha).file_size != size:
                raise ValueError('Payload size mismatch')
            with archive.open('blobs/' + sha) as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != sha:
                    raise ValueError('Payload hash mismatch')
    return manifest


def restore(index_path, destination):
    manifest = verify(index_path); root = Path(destination).absolute()
    if root.exists():
        raise ValueError('Restore destination must not exist')
    root.mkdir(parents=True)
    with zipfile.ZipFile(PartReader(index_path)) as archive:
        for row in manifest['entries']:
            path = root / logical(row['path'])
            if row['type'] == 'directory':
                path.mkdir(parents=True, exist_ok=True)
            elif row['type'] == 'file':
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open('blobs/' + row['sha256']) as stream, path.open('xb') as sink:
                    while data := stream.read(CHUNK):
                        sink.write(data)
                path.chmod(row['mode'])
        # Links are created after every ordinary file, so archive extraction
        # never follows them. Their exact target text remains historical data.
        for row in manifest['entries']:
            path = root / row['path']
            if row['type'] == 'symlink':
                path.parent.mkdir(parents=True, exist_ok=True); path.symlink_to(row['target'])
        for row in sorted(manifest['entries'], key=lambda r: len(PurePosixPath(r['path']).parts), reverse=True):
            if row['type'] == 'directory':
                (root / row['path']).chmod(row['mode'])
    checked = 0
    for row in manifest['entries']:
        p = root / row['path']; s = p.lstat()
        if stat.S_IMODE(s.st_mode) != row['mode']:
            raise ValueError('Restored mode mismatch')
        if row['type'] == 'file':
            sha, size = hashed({'type': 'file', 'path': str(p)})
            if sha != row['sha256'] or size != row['size']:
                raise ValueError('Restored bytes mismatch')
            checked += 1
        elif row['type'] == 'symlink' and os.readlink(p) != row['target']:
            raise ValueError('Restored symlink mismatch')
    return {'restored_files': checked, 'restored_entries': len(manifest['entries']), 'destination': str(root)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('inventory', 'pack', 'verify', 'restore'))
    p.add_argument('source'); p.add_argument('output', nargs='?')
    p.add_argument('--part-bytes', type=int, default=4 * CHUNK); p.add_argument('--compression-level', type=int, default=6)
    a = p.parse_args()
    if a.action == 'inventory':
        result = inventory(json.loads(Path(a.source).read_text())); write_json(a.output, result)
        print(json.dumps(result['summary']))
    elif a.action == 'pack':
        result = pack(json.loads(Path(a.source).read_text()), a.output, a.part_bytes, a.compression_level)
        print(json.dumps({k: v for k, v in result.items() if k != 'parts'} | {'part_count': len(result['parts'])}))
    elif a.action == 'verify':
        result = verify(a.source); print(json.dumps({'verified_entries': len(result['entries']), 'verified': True}))
    else:
        print(json.dumps(restore(a.source, a.output)))


if __name__ == '__main__':
    main()
