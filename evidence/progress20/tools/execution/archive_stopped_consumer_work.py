"""Preserve stopped consumer and completed native inputs on disk, byte for byte."""
from pathlib import Path
import hashlib
import json
import shutil
import stat
import zipfile

BASE = Path('/home/agent/imaginery-5e2d')
TARGETS = [BASE / 'portrait/delivery-split/source']
for view in ('after-elevated', 'baseline-front'):
    root = BASE / 'portrait/current-comparison-b' / view / view
    TARGETS += [root / name for name in ('project', 'snapshot.json', 'inspection-source.json')]
OUT = Path('/workspace/library-files/imaginery-task-5e2d/retained-archives/stopped-consumer-and-completed-native-inputs.zip')

def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

rows, objects = [], {}
for target in TARGETS:
    assert target.is_relative_to(BASE) and target.exists() and not target.is_symlink()
    paths = [target, *sorted(target.rglob('*'))] if target.is_dir() else [target]
    for path in paths:
        assert not path.is_symlink()
        status = path.stat()
        row = {'path': path.relative_to(BASE).as_posix(), 'mode': stat.S_IMODE(status.st_mode)}
        if path.is_dir():
            row['type'] = 'directory'
        else:
            digest = sha(path)
            row.update(type='file', bytes=status.st_size, sha256=digest)
            objects.setdefault(digest, path)
        rows.append(row)
manifest = {'schema': 'imaginery.retained-consumer-inputs.v1', 'original_root': str(BASE), 'entries': rows}
with zipfile.ZipFile(OUT, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as archive:
    for digest, path in objects.items():
        archive.write(path, 'objects/' + digest)
    archive.writestr('manifest.json', json.dumps(manifest, separators=(',', ':')) + '\n')
with zipfile.ZipFile(OUT) as archive:
    assert set(archive.namelist()) == {'manifest.json', *('objects/' + h for h in objects)}
    assert json.loads(archive.read('manifest.json')) == manifest
    for digest in objects:
        with archive.open('objects/' + digest) as stream:
            assert hashlib.file_digest(stream, 'sha256').hexdigest() == digest
for row in rows:
    path = BASE / row['path']
    assert stat.S_IMODE(path.stat().st_mode) == row['mode']
    if row['type'] == 'file':
        assert path.stat().st_size == row['bytes'] and sha(path) == row['sha256']
    else:
        assert path.is_dir()
current = {p.relative_to(BASE).as_posix() for t in TARGETS for p in ([t, *t.rglob('*')] if t.is_dir() else [t])}
assert current == {r['path'] for r in rows}
receipt = {'archive': str(OUT), 'sha256': sha(OUT), 'bytes': OUT.stat().st_size,
           'files': sum(r['type'] == 'file' for r in rows), 'unique_payloads': len(objects),
           'source_logical_bytes': sum(r.get('bytes', 0) for r in rows),
           'all_bytes_paths_modes_sizes_verified_before_removal': True,
           'removed_only_stopped_consumer_or_completed_native_inputs': [str(p) for p in TARGETS],
           'images_reviews_reports_and_authored_original_source_preserved_direct': True}
for path in TARGETS:
    shutil.rmtree(path) if path.is_dir() else path.unlink()
with (BASE / 'final-evidence/stopped-consumer-input-archive-receipt.json').open('x') as sink:
    json.dump(receipt, sink, indent=2); sink.write('\n')
print(json.dumps(receipt), flush=True)
