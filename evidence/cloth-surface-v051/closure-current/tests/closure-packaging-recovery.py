#!/usr/bin/env python3
"""Finish the sealed closure archive after a capacity-only restore failure."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import time
import zipfile


REPOSITORY = Path('/workspace/scratch/e8855f2a97a5/imaginery-studio')
SOURCE = REPOSITORY / 'evidence/cloth-surface-v051'
OUTPUT = Path('/workspace/scratch/e8855f2a97a5/cloth-closure-package')
RECOVERY = Path('/tmp/imaginery-cloth-closure-recovery-e8855f2a97a5')
EXPECTED = 'e502311fa9d81f98ed3a0068b83e620ea0337852cd39269575e9da056f2cff55'


def main():
    started = time.monotonic()
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location('sealed_closure_archiver', SOURCE / 'prepare-closure-archive.py')
    p = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(p)
    entries = p.selection([])
    before = p.inventory(entries, hash_files=True)
    stage = OUTPUT / 'selected-evidence'
    selection_record = json.loads((stage / 'archive-selection-closure.json').read_text())
    if hashlib.sha256(p.encoded(before)).hexdigest() != selection_record['source_inventory_sha256']:
        raise ValueError('Original evidence changed since the sealed package inventory')
    if selection_record['selections'] != entries:
        raise ValueError('Selected evidence paths changed since packing')
    p.check_completion(EXPECTED)
    if any((SOURCE / name).exists() for name in p.OUTPUT_FILES | {'archive-closure'}):
        raise FileExistsError('Publication outputs already exist')
    failed_path = OUTPUT / 'restore-rejoined-process.json'
    failed_bytes = failed_path.read_bytes()
    failed = json.loads(failed_bytes)
    if failed['exit_code'] != 1 or 'OSError: [Errno 28] No space left on device' not in failed['stderr']:
        raise ValueError('This recovery is only for the retained capacity failure')
    packed = json.loads((OUTPUT / 'pack-process.json').read_text())
    verified_before = json.loads((OUTPUT / 'verify-rejoined-process.json').read_text())
    if packed['exit_code'] != 0 or verified_before['exit_code'] != 0:
        raise ValueError('Original pack and verification must already have passed')
    summary = json.loads(packed['stdout'])
    archive = OUTPUT / 'cloth-surface-closure-evidence.zip'
    reconstructed = OUTPUT / 'rejoined-cloth-surface-closure-evidence.zip'
    for path in (archive, reconstructed):
        if path.stat().st_size != summary['archive_bytes'] or p.sha256(path) != summary['archive_sha256']:
            raise ValueError('A retained archive no longer matches its original successful pack')
    with zipfile.ZipFile(archive) as packaged:
        content_bytes = packaged.read('manifest.json')
        content = json.loads(content_bytes)
    if hashlib.sha256(content_bytes).hexdigest() != summary['manifest_sha256'] or content['excluded_paths']:
        raise ValueError('Retained content manifest no longer matches the original pack')
    moves = []
    for original, destination in (
        (stage, RECOVERY / 'selected-evidence'),
        (OUTPUT / 'fresh-roundtrip', RECOVERY / 'failed-partial-roundtrip'),
    ):
        if not original.is_dir() or original.is_symlink() or destination.exists():
            raise ValueError('Unexpected temporary recovery path state: ' + str(original))
        shutil.move(str(original), str(destination))
        moves.append({'original_path': str(original), 'preserved_at': str(destination),
                      'action': 'cross_device_move_of_our_temporary_output_only'})
        print(json.dumps({'temporary_output_preserved_at': str(destination)}), flush=True)
    stage = RECOVERY / 'selected-evidence'
    parts = []
    combined, combined_bytes = hashlib.sha256(), 0
    paths = sorted((OUTPUT / 'parts').glob('part-*.bin'))
    for index, path in enumerate(paths, 1):
        if path.name != 'part-' + str(index).zfill(3) + '.bin':
            raise ValueError('Split part sequence is incomplete')
        size = path.stat().st_size
        if size > p.PART_SIZE or (index < len(paths) and size != p.PART_SIZE):
            raise ValueError('Split part has unexpected byte length')
        parts.append({'path': 'archive-closure/' + path.name, 'size': size, 'sha256': p.sha256(path)})
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                combined.update(block)
                combined_bytes += len(block)
    if not parts or combined.hexdigest() != summary['archive_sha256'] or combined_bytes != archive.stat().st_size:
        raise ValueError('Existing split parts differ from the packed and verified archive')
    verified, verify_process = p.run_helper(OUTPUT, 'verify-rejoined-recovery', 'verify', reconstructed)
    restored = OUTPUT / 'fresh-roundtrip-recovered'
    if restored.exists():
        raise FileExistsError(restored)
    restored_result, restore_process = p.run_helper(OUTPUT, 'restore-rejoined-recovery', 'restore', reconstructed, restored)
    comparison = p.compare_restore(stage, restored, content, before)
    if p.inventory(entries, hash_files=True) != before or p.selection([]) != entries:
        raise ValueError('Original source evidence changed during recovery')
    p.check_completion(EXPECTED)
    if failed_path.read_bytes() != failed_bytes:
        raise ValueError('Original failed restore receipt changed')
    recovery = {'schema': 'imaginery.closure-packaging-recovery.v1',
        'reason': 'Original fresh restore exhausted the workspace filesystem after packing and independent verification passed.',
        'original_failed_process': {'path': str(failed_path), 'sha256': hashlib.sha256(failed_bytes).hexdigest(),
                                    'receipt': failed},
        'preserved_temporary_outputs': moves,
        'new_fresh_restore_destination': str(restored),
        'script_path': str(Path(__file__).resolve()), 'script_sha256': p.sha256(__file__),
        'script_source': Path(__file__).read_text(),
        'original_archive_and_content_manifest_unchanged': True,
        'original_packaging_helper_unchanged': p.HELPER.read_bytes() == (SOURCE / 'package-evidence.py').read_bytes(),
        'original_source_inventory_unchanged': True,
        'elapsed_seconds': time.monotonic() - started, 'passed': True}
    if not recovery['original_packaging_helper_unchanged']:
        raise ValueError('Pinned content-addressed packaging helper changed')
    verification = {'schema': 'imaginery.closure-evidence-verification.v1',
        'implementation_hash': EXPECTED, 'helper_sha256': p.sha256(p.HELPER),
        'archive_sha256': summary['archive_sha256'], 'content_manifest_sha256': summary['manifest_sha256'],
        'file_count': summary['file_count'], 'directory_count': summary['directory_count'],
        'unique_payloads': summary['unique_payloads'],
        'every_original_and_restored_file_matches_archive': True,
        'archive_outside_repository': str(archive), 'split_part_bytes': p.PART_SIZE,
        'rejoined_sha256': p.sha256(reconstructed), 'fresh_process_verify': verified,
        'fresh_process_restore': restored_result, 'roundtrip': comparison,
        'source_inventory_sha256': selection_record['source_inventory_sha256'],
        'source_unchanged_after_pack_and_roundtrip': True, 'part_count': len(parts),
        'processes': [packed, verified_before, failed, verify_process, restore_process],
        'storage_recovery': recovery, 'passed': True}
    verification_bytes = p.encoded(verification)
    manifest = {'schema': 'imaginery.evidence-archive-parts.v1',
        'archive': {'name': archive.name, 'size': archive.stat().st_size, 'sha256': summary['archive_sha256']},
        'part_count': len(parts), 'parts': parts, 'part_size_bytes': p.PART_SIZE,
        'content_manifest_sha256': summary['manifest_sha256'],
        'content_file_count': summary['file_count'], 'content_unique_payloads': summary['unique_payloads'],
        'source_bytes': summary['source_bytes'], 'unique_payload_bytes': summary['unique_payload_bytes'],
        'excluded_paths': [], 'archive_virtual_prefix': p.PREFIX, 'selection': selection_record,
        'verification': {'path': 'archive-roundtrip-closure.json',
                         'sha256': hashlib.sha256(verification_bytes).hexdigest(), 'passed': True},
        'restore_helper': {'path': p.HELPER.name, 'sha256': p.sha256(p.HELPER)},
        'scope': 'Full selected current raw/source/history evidence with inherited snapshots in their own namespace. Later publication wrappers and storage recovery receipts are retained separately.'}
    destination_parts = SOURCE / 'archive-closure'
    destination_parts.mkdir()
    for row in parts:
        name = Path(row['path']).name
        with (OUTPUT / 'parts' / name).open('rb') as stream, (destination_parts / name).open('xb') as sink:
            shutil.copyfileobj(stream, sink, 1024 * 1024)
        if p.sha256(destination_parts / name) != row['sha256']:
            raise ValueError('Copied publication part differs from its verified split part')
    p.write_new(SOURCE / 'archive-roundtrip-closure.json', verification_bytes)
    p.write_new(SOURCE / 'evidence-archive-manifest-closure.json', p.encoded(manifest))
    direct = SOURCE / 'closure-current/tests'
    direct.mkdir(parents=True, exist_ok=True)
    p.write_new(direct / 'closure-packaging-failed-restore.json', failed_bytes)
    p.write_new(direct / 'closure-packaging-recovery.py', Path(__file__).read_bytes())
    p.write_new(direct / 'closure-packaging-recovery.json', p.encoded(recovery))
    print(json.dumps({'status': 'recovered_packaged_and_freshly_restored',
        'archive_sha256': summary['archive_sha256'], 'archive_bytes': archive.stat().st_size,
        'part_count': len(parts), 'file_count': summary['file_count'],
        'unique_payloads': summary['unique_payloads'], 'roundtrip': comparison,
        'manifest_sha256': p.sha256(SOURCE / 'evidence-archive-manifest-closure.json'),
        'roundtrip_sha256': p.sha256(SOURCE / 'archive-roundtrip-closure.json'),
        'original_source_unchanged': True, 'recovery_failure_retained': True}, indent=2), flush=True)


if __name__ == '__main__':
    main()
