"""Verify and join evidence parts without replacing an existing file."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import tempfile
def open_part(base, name):
    if not isinstance(name, str) or not name or '\\' in name or ':' in name:
        raise ValueError('Invalid relative part path')
    relative = PurePosixPath(name)
    if relative.is_absolute() or '..' in relative.parts or relative.as_posix() != name:
        raise ValueError('Part path must be a normalized relative path')
    if not relative.parts:
        raise ValueError('Empty part path')
    if os.name != 'posix':
        path = base.joinpath(*relative.parts)
        if not path.resolve(strict=True).is_relative_to(base) or any(base.joinpath(*relative.parts[:i]).is_symlink() for i in range(1, len(relative.parts) + 1)):
            raise ValueError('Part path escapes the manifest directory or traverses a symlink')
        if not path.is_file(): raise ValueError('Evidence part must be a regular file')
        return path.open('rb')
    flags = os.O_RDONLY | os.O_NOFOLLOW
    directory = os.open(base, flags | os.O_DIRECTORY)
    try:
        for component in relative.parts[:-1]:
            child = os.open(component, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
        leaf = os.open(relative.name, flags, dir_fd=directory)
    finally:
        os.close(directory)
    if not stat.S_ISREG(os.fstat(leaf).st_mode):
        os.close(leaf)
        raise ValueError('Evidence part must be a regular file')
    return os.fdopen(leaf, 'rb')
def measure(stream, destination=None, combined=None):
    size, digest = 0, hashlib.sha256()
    while block := stream.read(1024 * 1024):
        size += len(block)
        digest.update(block)
        if destination is not None: destination.write(block)
        if combined is not None: combined.update(block)
    return size, digest.hexdigest()
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--manifest', type=Path, default=Path(__file__).with_name('evidence-archive-manifest.json'))
    args = parser.parse_args()
    manifest = args.manifest.resolve(strict=True)
    data = json.loads(manifest.read_text(encoding='utf-8'))
    if data.get('schema') != 'imaginery.evidence-archive-parts.v1' or data['part_count'] != len(data['parts']):
        raise ValueError('Manifest schema or part count mismatch')
    expected = (data['archive']['size'], data['archive']['sha256'])
    output = args.output.absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix='.' + output.name + '.', suffix='.joining', dir=output.parent)
    try:
        total, combined = 0, hashlib.sha256()
        with os.fdopen(descriptor, 'wb') as destination:
            for part in data['parts']:
                with open_part(manifest.parent, part['path']) as source:
                    observed = measure(source, destination, combined)
                if observed != (part['size'], part['sha256']): raise ValueError('Part verification failed: ' + part['path'])
                total += observed[0]
            destination.flush()
            os.fsync(destination.fileno())
        if (total, combined.hexdigest()) != expected: raise ValueError('Joined archive verification failed')
        try:
            os.link(temporary, output)
            status = 'verified'
        except FileExistsError:
            with open_part(output.parent.resolve(strict=True), output.name) as existing:
                if measure(existing) != expected: raise FileExistsError('Existing output conflicts: ' + str(output))
            status = 'already_verified'
        print(json.dumps({'status': status, 'path': str(output), 'size': total, 'sha256': expected[1]}))
    finally:
        Path(temporary).unlink(missing_ok=True)

if __name__ == '__main__': main()
