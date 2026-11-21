#!/usr/bin/env python3
"""Restore the pinned offline asset library and verify every declared byte hash."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import time
import urllib.request
import zipfile


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verified(path, record):
    return (path.is_file() and path.stat().st_size == record['bytes']
            and sha256(path) == record['sha256'])


def restore(root, *, workers=6, cache=None):
    root = Path(root).resolve()
    library = root / 'assets/library'
    manifest = json.loads((library / 'manifest.json').read_text(encoding='utf-8'))
    cache = Path(cache or root / 'build/asset-downloads').resolve()
    cache.mkdir(parents=True, exist_ok=True)
    grouped = {}
    records = []
    for asset in manifest['assets'].values():
        for original in asset.get('files', []):
            record = dict(original)
            destination = (library / record['path']).resolve()
            if not destination.is_relative_to(library):
                raise ValueError('Asset path escapes library: ' + record['path'])
            records.append(record)
            if verified(destination, record):
                continue
            url = record.get('source_url')
            if not url and asset['id'] == 'car_concept':
                upstream_directory = ('LICENSES/' if destination.name in
                                      {'CC-BY-4.0.txt', 'LicenseRef-LegalMark-Khronos.txt'}
                                      else 'Models/CarConcept/')
                url = ('https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/'
                       + asset['source_revision'] + '/' + upstream_directory + destination.name)
            if not url:
                raise ValueError('Missing source URL for ' + record['path'])
            grouped.setdefault(url, []).append(record)

    def acquire(url, entries):
        downloaded = cache / hashlib.sha256(url.encode()).hexdigest()
        last_error = None
        for attempt in range(3):
            try:
                if not downloaded.is_file():
                    temporary = downloaded.with_suffix('.partial')
                    with urllib.request.urlopen(url, timeout=120) as response, temporary.open('wb') as target:
                        shutil.copyfileobj(response, target, 1024 * 1024)
                    temporary.replace(downloaded)
                archive = zipfile.ZipFile(downloaded) if zipfile.is_zipfile(downloaded) else None
                try:
                    for record in entries:
                        destination = library / record['path']
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        if verified(downloaded, record):
                            data = downloaded.read_bytes()
                        elif archive is not None:
                            matches = [name for name in archive.namelist()
                                       if Path(name).name == destination.name and not name.endswith('/')]
                            data = None
                            for name in matches:
                                candidate = archive.read(name)
                                if len(candidate) == record['bytes'] and hashlib.sha256(candidate).hexdigest() == record['sha256']:
                                    data = candidate
                                    break
                            if data is None:
                                raise ValueError('Pinned ZIP member missing: ' + record['path'])
                        else:
                            raise ValueError('Downloaded asset hash differs: ' + record['path'])
                        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as output:
                            output.write(data)
                            pending = Path(output.name)
                        pending.replace(destination)
                        if not verified(destination, record):
                            raise ValueError('Saved asset hash differs: ' + record['path'])
                    return len(entries)
                finally:
                    if archive is not None:
                        archive.close()
            except Exception as error:
                last_error = error
                downloaded.unlink(missing_ok=True)
                if attempt < 2:
                    time.sleep(attempt + 1)
        raise RuntimeError(str(last_error)) from last_error

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(acquire, url, entries): url for url, entries in grouped.items()}
        for future in as_completed(futures):
            print(json.dumps({'url': futures[future], 'verified_files': future.result()}), flush=True)
    failures = [record['path'] for record in records if not verified(library / record['path'], record)]
    if failures:
        raise RuntimeError('Offline library remains incomplete: ' + ', '.join(failures))
    return {'status': 'passed', 'assets': len(manifest['assets']), 'files': len(records),
            'bytes': sum(record['bytes'] for record in records),
            'manifest_sha256': sha256(library / 'manifest.json'), 'all_declared_hashes_verified': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    result = restore(args.root, workers=args.workers, cache=args.cache)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
