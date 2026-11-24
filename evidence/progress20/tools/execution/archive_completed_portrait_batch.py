"""Losslessly retain completed/stopped owned observations before releasing RAM."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import stat
import zipfile

BASE = Path('/home/agent/imaginery-5e2d/portrait')
ROOT = BASE / 'current-comparison'
TARGETS = [ROOT / 'after-back', ROOT / 'after-elevated']
ARCHIVE = BASE / 'retained-observation-batch-a.zip'

def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

assert not ARCHIVE.exists()
retained = BASE / 'completed-back'
retained.mkdir(exist_ok=False)
back = ROOT / 'after-back/after-back'
copies = [(back / 'native/frame.png', 'frame.png'),
          (back / 'native/linear.exr', 'linear.exr'),
          (back / 'native/frame.json', 'frame.json'),
          (back / 'receipt.json', 'receipt.json'),
          (back / 'prepare.json', 'prepare.json'),
          (ROOT / 'after-back/result.json', 'result.json')]
direct = []
for source, name in copies:
    destination = retained / name
    os.link(source, destination)
    direct.append({'original_path': str(source), 'path': str(destination),
                   'sha256': sha(destination), 'bytes': destination.stat().st_size})

entries, payloads = [], {}
for target in TARGETS:
    assert target.parent == ROOT and target.is_dir() and not target.is_symlink()
    for path in [target, *sorted(target.rglob('*'))]:
        status = path.lstat()
        row = {'path': path.relative_to(ROOT).as_posix(), 'mode': stat.S_IMODE(status.st_mode)}
        if path.is_symlink():
            row.update(type='symlink', target=os.readlink(path))
        elif path.is_dir():
            row['type'] = 'directory'
        else:
            digest = sha(path)
            row.update(type='file', bytes=status.st_size, sha256=digest)
            payloads.setdefault(digest, path)
        entries.append(row)
manifest = {'schema': 'imaginery.lossless-stopped-observations.v1',
            'original_root': str(ROOT), 'entries': entries}
with zipfile.ZipFile(ARCHIVE, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as archive:
    for digest, source in payloads.items():
        archive.write(source, 'objects/' + digest)
    archive.writestr('manifest.json', json.dumps(manifest, separators=(',', ':')) + '\n')

with zipfile.ZipFile(ARCHIVE) as archive:
    assert set(archive.namelist()) == {'manifest.json', *('objects/' + digest for digest in payloads)}
    for digest in payloads:
        with archive.open('objects/' + digest) as stream:
            assert hashlib.file_digest(stream, 'sha256').hexdigest() == digest
    assert json.loads(archive.read('manifest.json')) == manifest
for row in entries:
    path = ROOT / row['path']; status = path.lstat()
    assert stat.S_IMODE(status.st_mode) == row['mode']
    if row['type'] == 'file':
        assert status.st_size == row['bytes'] and sha(path) == row['sha256']
    elif row['type'] == 'symlink':
        assert os.readlink(path) == row['target']
    else:
        assert path.is_dir() and not path.is_symlink()
current_paths = {p.relative_to(ROOT).as_posix() for target in TARGETS for p in [target, *target.rglob('*')]}
assert current_paths == {row['path'] for row in entries}
receipt = {'archive': str(ARCHIVE), 'sha256': sha(ARCHIVE), 'bytes': ARCHIVE.stat().st_size,
           'files': sum(row['type'] == 'file' for row in entries), 'entries': len(entries),
           'unique_payloads': len(payloads), 'original_logical_bytes': sum(row.get('bytes', 0) for row in entries),
           'all_payloads_and_original_paths_modes_sizes_hashes_verified': True,
           'direct_review_files': direct, 'removed_only_completed_or_stopped_directories': [str(p) for p in TARGETS],
           'failed_elevated_preparation_retained': True, 'original_source_or_application_modified': False}
for target in TARGETS:
    shutil.rmtree(target)
with (BASE / 'retained-observation-batch-a-receipt.json').open('x') as sink:
    json.dump(receipt, sink, indent=2); sink.write('\n')
print(json.dumps(receipt), flush=True)
