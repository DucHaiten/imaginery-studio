"""Verify or restore the content-addressed room evidence archive.

This restores retained bytes and their original relative paths. It does not
migrate absolute session paths or qualify a relocated live authoring session.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import zipfile


def safe_path(root, value):
    relative = PurePosixPath(value)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('Archive path must remain inside the destination')
    path = root.joinpath(*relative.parts).resolve()
    if not path.is_relative_to(root):
        raise ValueError('Archive destination resolves outside the selected root')
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, default=Path(__file__).resolve().parents[1] /
                        'evidence/continuous_room_v051/retained-data-manifest.json')
    parser.add_argument('--destination', type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    chunks = []
    root = args.manifest.resolve().parent
    for item in manifest['parts']:
        data = safe_path(root, item['path']).read_bytes()
        if len(data) != item['bytes'] or hashlib.sha256(data).hexdigest() != item['sha256']:
            raise ValueError('Archive part differs from its retained identity: ' + item['path'])
        chunks.append(data)
    payload = b''.join(chunks)
    if hashlib.sha256(payload).hexdigest() != manifest['archive_sha256']:
        raise ValueError('Reassembled archive identity differs')
    target = args.destination.resolve() if args.destination else None
    verified = {}
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        index = json.loads(archive.read('index.json'))
        for item in index['files']:
            identity = item['sha256']
            if identity not in verified:
                data = archive.read('objects/' + identity)
                if hashlib.sha256(data).hexdigest() != identity:
                    raise ValueError('Retained object identity differs')
                verified[identity] = data
            data = verified[identity]
            if len(data) != item['bytes']:
                raise ValueError('Retained object length differs')
            if target:
                destination = safe_path(target, item['path'])
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.exists():
                    if destination.read_bytes() != data:
                        raise ValueError('Refusing to replace different existing evidence: ' + str(destination))
                else:
                    with destination.open('xb') as stream:
                        stream.write(data)
    print(json.dumps({'status': 'verified', 'retained_files': len(index['files']),
                      'unique_objects': len(verified), 'omitted_intermediates': len(index['omitted']),
                      'destination': str(target) if target else None,
                      'live_session_relocation_qualified': False}))


if __name__ == '__main__':
    main()
