"""Record the completed archive restore and dispose only its fresh reconstruction."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

BASE = Path('/workspace/scratch/fd1dccedd6db')
WORK = BASE / 'oral_region_work'
ROOT = WORK / 'evidence/oral_region_v051'
NATIVE = BASE / 'oral_region_native'
PROOF = NATIVE / 'retention-roundtrip-original.json'
DEST = NATIVE / 'retention-restore-final'


def identity(path: Path):
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': digest}


def write(path: Path, value):
    assert not path.exists(), path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def main():
    data = json.loads(PROOF.read_text())
    assert data['passed'] is True and all(v is True for v in data['checks'].values())
    assert Path(data['destination']) == DEST and DEST.resolve() == DEST
    assert DEST.is_dir() and not DEST.is_symlink()
    assert Path(data['original_root']) == ROOT
    original_proof = identity(PROOF)
    manifest = identity(ROOT / 'retained-data-manifest.json')
    assert manifest == data['manifest']
    rows = data['files']
    assert len(rows) == data['restore']['retained_files'] == 25063
    inode_rows = ROOT / 'retention-independent-files.jsonl'
    assert not inode_rows.exists()
    same = []
    restored_bytes = 0
    with inode_rows.open('w') as stream:
        for row in rows:
            rel = Path(row['path'])
            assert not rel.is_absolute() and '..' not in rel.parts
            source, restored = ROOT / rel, DEST / rel
            assert not source.is_symlink() and not restored.is_symlink()
            a, b = source.stat(), restored.stat()
            assert source.is_file() and restored.is_file()
            assert row['passed'] is True and row['sha256'] == row['restored_sha256']
            assert a.st_size == b.st_size == row['bytes'] == row['restored_bytes']
            different = (a.st_dev, a.st_ino) != (b.st_dev, b.st_ino)
            if not different:
                same.append(row['path'])
            restored_bytes += b.st_size
            record = {'path': row['path'], 'bytes': row['bytes'], 'sha256': row['sha256'],
                      'source_device': a.st_dev, 'source_inode': a.st_ino,
                      'restored_device': b.st_dev, 'restored_inode': b.st_ino,
                      'independent_inode': different}
            stream.write(json.dumps(record, separators=(',', ':')) + '\n')
    assert not same
    independent = {'schema': 'imaginery.oral-retention-independent-files.v051',
                   'passed': True, 'files_checked': len(rows),
                   'logical_bytes_checked': restored_bytes, 'shared_source_inodes': same,
                   'original_full_roundtrip_proof': original_proof,
                   'per_file_records': identity(inode_rows),
                   'restoration_method': 'The unchanged retention helper reconstructs from archive objects and verifies every restored byte hash. This separate check compares every staged-source and restored device/inode pair.',
                   'system_call_trace_claimed': False,
                   'source_and_archive_modified': False}
    write(ROOT / 'retention-independence.json', independent)

    # Full proof exceeds the safe per-request publication size. Preserve it verbatim.
    part_dir = ROOT / 'retained-data/roundtrip'
    assert not part_dir.exists()
    part_dir.mkdir(parents=True)
    parts = []
    with PROOF.open('rb') as stream:
        for number in range(1, 100):
            block = stream.read(8_000_000)
            if not block:
                break
            name = PROOF.name + f'.part{number:03d}'
            (part_dir / name).write_bytes(block)
            parts.append({'filename': name, 'bytes': len(block),
                          'sha256': hashlib.sha256(block).hexdigest()})
    parts_manifest = part_dir / (PROOF.name + '.parts.json')
    write(parts_manifest, {'schema': 'imaginery.binary-parts.v1',
                           'filename': PROOF.name, 'bytes': original_proof['bytes'],
                           'sha256': original_proof['sha256'], 'parts': parts})
    reconstructed = NATIVE / 'retention-proof-binary-roundtrip' / PROOF.name
    assert not reconstructed.exists()
    command = [sys.executable, str(WORK / 'tools/reconstruct_binary_parts.py'),
               str(parts_manifest), '--output', str(reconstructed)]
    process = subprocess.run(command, text=True, capture_output=True, check=True)
    result = json.loads(process.stdout)
    assert result['existing_output_verified'] is False
    assert result['verified_parts'] == len(parts)
    assert result['sha256'] == original_proof['sha256']
    assert result['bytes'] == original_proof['bytes']
    assert json.loads(reconstructed.read_text()) == data

    # Retain archived wrapper text before the requested public-only wording repair.
    old_readme = ROOT / 'README.md'
    archived_readme = next(row for row in rows if row['path'] == 'README.md')
    assert identity(old_readme)['sha256'] == archived_readme['sha256']
    wrapper_dir = ROOT / 'post-retention-wrapper'
    wrapper_dir.mkdir()
    saved_readme = wrapper_dir / 'README.archived.md'
    shutil.copyfile(old_readme, saved_readme)
    original_text = old_readme.read_text()
    old_wording = 'partly occluded; the short opening peak is visible at frames 119 and 120.'
    new_wording = ('partly occluded; the largest sampled opening is visible at frame 119,\n'
                   'followed by closure at frame 120.')
    assert original_text.count(old_wording) == 1
    corrected = original_text.replace(old_wording, new_wording)
    corrected += ('\nThe archive roundtrip restored all 25,063 retained files, including 248 raw\n'
                  'EXRs, and verified every size and byte hash. The compact proof links the\n'
                  'complete per-file proof through three transport parts. The requested\n'
                  'frame-119/closure-120 wording correction was made only to this public\n'
                  'wrapper after capture; [its receipt](post-retention-wrapper/update.json)\n'
                  'preserves both identities and the archived text. No native artifact or\n'
                  'historical attempt was rewritten.\n')
    replacement = wrapper_dir / 'README.corrected.tmp'
    replacement.write_text(corrected)
    os.replace(replacement, old_readme)
    write(wrapper_dir / 'update.json', {
        'schema': 'imaginery.oral-post-retention-wrapper-update.v051',
        'scope': 'Public evidence wrapper prose and completed packaging facts only',
        'reason': 'Actual reviewed sequence is largest sampled opening at frame 119 followed by closure at frame 120.',
        'archive_manifest': manifest,
        'archived_wrapper': {'path_in_archive': 'README.md', 'bytes': archived_readme['bytes'],
                             'sha256': archived_readme['sha256'], 'saved_copy': identity(saved_readme)},
        'published_wrapper': identity(old_readme), 'archive_repacked': False,
        'native_artifacts_modified': False, 'historical_receipts_modified': False,
        'post_archive_metadata': True})

    # Parent explicitly authorized disposal of only this newly generated restore.
    free_before = shutil.disk_usage(BASE).free
    assert DEST == Path('/workspace/scratch/fd1dccedd6db/oral_region_native/retention-restore-final')
    assert DEST.is_dir() and not DEST.is_symlink()
    shutil.rmtree(DEST)
    assert not DEST.exists()
    cleanup = {'schema': 'imaginery.oral-retention-disposable-restore-cleanup.v051',
               'passed': True, 'path_removed': str(DEST), 'removed_after_verified_roundtrip': True,
               'removed_after_all_inode_comparisons': True, 'files_removed': len(rows),
               'logical_bytes_removed': restored_bytes, 'free_bytes_before': free_before,
               'free_bytes_after': shutil.disk_usage(BASE).free,
               'source_tree_removed': False, 'staging_tree_removed': False,
               'archive_parts_removed': False, 'full_proof': original_proof,
               'independence': identity(ROOT / 'retention-independence.json'),
               'authorization': 'Root explicitly authorized disposal of this fresh reconstruction after durable proof and independent-inode verification.'}
    write(ROOT / 'retention-cleanup.json', cleanup)
    compact = {'schema': 'imaginery.oral-retention-roundtrip-summary.v051',
               'scope': 'Compact post-archive report of the actual unchanged-helper roundtrip; full original proof is retained verbatim in reconstructable parts.',
               'passed': True, 'checks': data['checks'],
               'full_proof': original_proof, 'full_proof_parts_manifest': identity(parts_manifest),
               'full_proof_reconstruction': {'command': command, 'result': result,
                                             'reconstructed': identity(reconstructed),
                                             'exact_json_content_equal': True},
               'manifest': manifest, 'pack': data['pack'], 'verify': data['verify'],
               'restore': data['restore'], 'policy': data['policy'],
               'retained_file_count': len(rows), 'retained_logical_bytes': restored_bytes,
               'raw_exr_files': data['restore']['raw_exr_files'],
               'independence': identity(ROOT / 'retention-independence.json'),
               'cleanup': identity(ROOT / 'retention-cleanup.json'),
               'post_retention_wrapper_update': identity(wrapper_dir / 'update.json'),
               'recorded_after_archive_capture': True, 'qualification_reexecuted': False,
               'script': identity(Path(__file__)), 'finished_at': time.time()}
    write(ROOT / 'retention-roundtrip.json', compact)
    print(json.dumps({'passed': True, 'compact_proof': identity(ROOT / 'retention-roundtrip.json'),
                      'archive_sha256': data['pack']['archive_sha256'],
                      'archive_parts': data['pack']['published_part_count'],
                      'full_proof_transport_parts': len(parts),
                      'independent_files': len(rows), 'free_bytes': shutil.disk_usage(BASE).free}, indent=2))


if __name__ == '__main__':
    main()
