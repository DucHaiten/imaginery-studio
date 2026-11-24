#!/usr/bin/env python3
"""Plan, or explicitly package, this workspace's immutable cloth evidence.

The default is a read-only selection plan. Run --execute only after every
producer and review has finished. Archive payloads restore beneath a unique
closure-snapshot prefix; inherited attempts keep a separate namespace.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import time
import zipfile


SOURCE = Path(__file__).resolve().parent
REPOSITORY = SOURCE.parents[1]
HELPER = SOURCE / 'package-evidence-closure.py'
PREFIX = 'evidence/cloth-surface-v051/closure-snapshot'
PART_SIZE = 4 * 1024 * 1024
CURRENT_DIRECTORIES = ('attempt_c', 'attempt_d', 'p1-current', 'ink-current')
INHERITED_DIRECTORIES = ('attempt_a', 'attempt_b', 'p1-revalidation', 'ink-revalidation')
OUTPUT_FILES = frozenset({'evidence-archive-manifest-closure.json',
                          'archive-roundtrip-closure.json'})
OUTPUT_DIRECTORIES = frozenset({'archive-closure', 'closure-current'})
COMPLETE_RECEIPTS = {
    'attempt_d/qualification-summary.json': 'results',
    'attempt_d/portable-reopen-summary.json': 'passed',
    'attempt_d/diagnosis/repair-summary.json': 'passed',
    'p1-current/attempt_a/qualification-summary.json': 'checks',
    'ink-current/execution-receipt.json': 'results',
    'tests/current-regression-summary.json': 'passed',
}


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def safe_relative(value):
    path = PurePosixPath(value)
    if (not value or path.is_absolute() or path.as_posix() != value
            or any(part in {'.', '..', ''} for part in value.split('/'))
            or '\\' in value or ':' in value or '\0' in value):
        raise ValueError('Invalid selection path: ' + repr(value))
    return path


def selection(extra):
    entries = []
    consumed = {'tests', *CURRENT_DIRECTORIES, *INHERITED_DIRECTORIES}
    for name in CURRENT_DIRECTORIES:
        entries.append({'source': name, 'destination': name, 'role': 'current_attempt'})
    for name in INHERITED_DIRECTORIES:
        entries.append({'source': name, 'destination': 'inherited-snapshot/' + name,
                        'role': 'inherited_attempt'})
    tests = SOURCE / 'tests'
    if tests.is_dir():
        for path in sorted(tests.iterdir()):
            name = path.relative_to(SOURCE).as_posix()
            current = path.name.startswith(('current-', 'closure-'))
            entries.append({'source': name,
                            'destination': name if current else 'inherited-snapshot/' + name,
                            'role': 'current_test' if current else 'inherited_test'})
    for value in extra:
        safe_relative(value)
        if any(value == row['source'] or value.startswith(row['source'] + '/') for row in entries):
            raise ValueError('Extra selection overlaps a default source: ' + value)
        consumed.add(value.split('/')[0])
        entries.append({'source': value, 'destination': value, 'role': 'explicit_extra'})
    for path in sorted(SOURCE.iterdir()):
        if path.name in consumed or path.name in OUTPUT_FILES or path.name in OUTPUT_DIRECTORIES:
            continue
        if path.is_dir():
            raise ValueError('Unclassified evidence directory; use --extra explicitly: ' + path.name)
        entries.append({'source': path.name, 'destination': path.name, 'role': 'supporting_record'})
    destinations = [row['destination'] for row in entries]
    for index, name in enumerate(destinations):
        safe_relative(name)
        if any(other == name or other.startswith(name + '/') or name.startswith(other + '/')
               for other in destinations[:index]):
            raise ValueError('Overlapping archive destinations: ' + name)
    return sorted(entries, key=lambda row: row['destination'])


def walk(path):
    if not path.exists():
        raise FileNotFoundError(path)
    return [path, *sorted(path.rglob('*'))] if path.is_dir() else [path]


def inventory(entries, *, hash_files):
    records = []
    for entry in entries:
        origin = SOURCE / entry['source']
        for path in walk(origin):
            metadata = path.lstat()
            if path.is_symlink() or not (stat.S_ISREG(metadata.st_mode) or stat.S_ISDIR(metadata.st_mode)):
                raise ValueError('A selected symlink or special file cannot be preserved: ' + str(path))
            if not path.resolve().is_relative_to(SOURCE):
                raise ValueError('Selected evidence escapes its source root: ' + str(path))
            suffix = '' if path == origin else '/' + path.relative_to(origin).as_posix()
            row = {'source': path.relative_to(SOURCE).as_posix(),
                   'destination': entry['destination'] + suffix,
                   'kind': 'directory' if path.is_dir() else 'file',
                   'mode': stat.S_IMODE(metadata.st_mode)}
            if row['kind'] == 'file':
                row['size'] = metadata.st_size
                if hash_files:
                    row['sha256'] = sha256(path)
                    after = path.lstat()
                    fields = ('st_dev', 'st_ino', 'st_mode', 'st_size', 'st_mtime_ns')
                    if any(getattr(metadata, key) != getattr(after, key) for key in fields):
                        raise ValueError('Selected evidence changed while hashing: ' + str(path))
            records.append(row)
    return sorted(records, key=lambda row: row['destination'])


def check_completion(expected):
    sys.path.insert(0, str(REPOSITORY / 'app'))
    from imaginery.provenance import implementation_hash
    if implementation_hash() != expected:
        raise ValueError('Current application differs from --expected-implementation')
    receipts = []
    for name, field in COMPLETE_RECEIPTS.items():
        path = SOURCE / name
        document = json.loads(path.read_text())
        value = document.get(field)
        passed = value is True or (isinstance(value, dict) and bool(value)
                                   and all(item is True for item in value.values()))
        if not passed:
            raise ValueError('Required completion receipt is not passing: ' + name)
        if document.get('implementation_hash', expected) != expected:
            raise ValueError('Completion receipt belongs to another implementation: ' + name)
        receipts.append({'path': name, 'sha256': sha256(path), 'checked_field': field})
    return receipts


def run_helper(output, label, *arguments):
    command = [sys.executable, str(HELPER), *map(str, arguments)]
    started = time.monotonic()
    process = subprocess.run(command, capture_output=True, text=True, cwd=REPOSITORY)
    record = {'command': command, 'exit_code': process.returncode,
              'elapsed_seconds': time.monotonic() - started,
              'stdout': process.stdout, 'stderr': process.stderr}
    (output / (label + '-process.json')).write_bytes(encoded(record))
    if process.returncode != 0:
        raise RuntimeError('Evidence helper failed at ' + label + ': ' + process.stderr)
    return json.loads(process.stdout), record


def compare_restore(stage, restored, content, originals):
    required_files = {row['path'] for row in content['files']}
    required_directories = {row['path'] for row in content['directories']}
    prefix = PurePosixPath(PREFIX)
    original_files = {row['destination']: row for row in originals if row['kind'] == 'file'}
    for row in content['files']:
        relative = PurePosixPath(row['path']).relative_to(prefix)
        original = stage.joinpath(*relative.parts)
        actual = restored.joinpath(*PurePosixPath(row['path']).parts)
        paths = [original, actual]
        source_row = original_files.get(relative.as_posix())
        if source_row is not None:
            paths.append(SOURCE / source_row['source'])
            if any(source_row[key] != row[key] for key in ('sha256', 'size', 'mode')):
                raise ValueError('Archive manifest differs from the original source inventory: ' + row['path'])
        elif relative.as_posix() != 'archive-selection-closure.json':
            raise ValueError('Archive contains an undeclared generated file: ' + row['path'])
        for path in paths:
            if (not path.is_file() or path.is_symlink() or path.stat().st_size != row['size']
                    or stat.S_IMODE(path.stat().st_mode) != row['mode'] or sha256(path) != row['sha256']):
                raise ValueError('Round-trip bytes or mode differ: ' + str(path))
    subtree = restored.joinpath(*prefix.parts)
    actual_files = {path.relative_to(restored).as_posix() for path in subtree.rglob('*') if path.is_file()}
    actual_directories = {path.relative_to(restored).as_posix()
                          for path in [subtree, *subtree.rglob('*')] if path.is_dir()}
    if actual_files != required_files or actual_directories != required_directories:
        raise ValueError('Round-trip file/directory set differs from the full content manifest')
    for row in content['directories']:
        path = restored.joinpath(*PurePosixPath(row['path']).parts)
        if stat.S_IMODE(path.stat().st_mode) != row['mode']:
            raise ValueError('Round-trip directory mode differs: ' + row['path'])
    return {'files_verified': len(required_files), 'directories_verified': len(required_directories),
            'original_source_files_verified': len(original_files), 'generated_manifest_files_verified': 1,
            'every_file_sha256_size_and_mode_exact': True, 'complete_path_sets_exact': True}


def write_new(path, payload):
    with path.open('xb') as stream:
        stream.write(payload)


def execute(args, entries):
    if not args.expected_implementation or len(args.expected_implementation) != 64:
        raise ValueError('--execute requires the exact --expected-implementation SHA256')
    output = args.output_dir.resolve()
    if output.is_relative_to(REPOSITORY) or REPOSITORY.is_relative_to(output):
        raise ValueError('Output directory must be outside and separate from the source repository')
    if output.exists() or any((SOURCE / name).exists() for name in OUTPUT_FILES | {'archive-closure'}):
        raise FileExistsError('A closure package output already exists; retain it and choose a fresh attempt')
    if HELPER.read_bytes() != (SOURCE / 'package-evidence.py').read_bytes():
        raise ValueError('The pinned helper is not an exact copy of unchanged package-evidence.py')
    if (SOURCE / 'p2-next-frontier-closure.json').read_bytes() != (SOURCE / 'p2-next-frontier.json').read_bytes():
        raise ValueError('Unique frontier copy differs from the selected source record')
    receipts = check_completion(args.expected_implementation)
    before = inventory(entries, hash_files=True)
    output.mkdir(parents=True, exist_ok=False)
    stage = output / 'selected-evidence'
    stage.mkdir()
    stage.chmod(stat.S_IMODE(SOURCE.stat().st_mode))
    for row in before:
        original, destination = SOURCE / row['source'], stage / row['destination']
        if row['kind'] == 'directory':
            destination.mkdir(parents=True, exist_ok=True)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, destination)
    for row in sorted(before, key=lambda value: len(PurePosixPath(value['destination']).parts), reverse=True):
        (stage / row['destination']).chmod(row['mode'])
    selection_record = {'schema': 'imaginery.closure-evidence-selection.v1',
        'source_root': str(SOURCE), 'archive_prefix': PREFIX, 'selections': entries,
        'source_inventory_sha256': hashlib.sha256(encoded(before)).hexdigest(),
        'source_file_count': sum(row['kind'] == 'file' for row in before),
        'implementation_hash': args.expected_implementation,
        'completion_receipts': receipts,
        'nonselected_generated_outputs': sorted(OUTPUT_FILES | OUTPUT_DIRECTORIES),
        'scope': 'Complete selected current and inherited files; no payload exclusions within a selection.'}
    write_new(stage / 'archive-selection-closure.json', encoded(selection_record))
    archive = output / 'cloth-surface-closure-evidence.zip'
    summary, pack_process = run_helper(output, 'pack', 'pack', stage, archive, '--prefix', PREFIX)
    with zipfile.ZipFile(archive) as packaged:
        content_bytes = packaged.read('manifest.json')
        content = json.loads(content_bytes)
    if content['excluded_paths']:
        raise ValueError('Selected evidence archive unexpectedly excluded payloads')
    temporary_parts = output / 'parts'
    temporary_parts.mkdir()
    parts = []
    with archive.open('rb') as stream:
        index = 1
        while chunk := stream.read(PART_SIZE):
            name = 'part-' + str(index).zfill(3) + '.bin'
            write_new(temporary_parts / name, chunk)
            parts.append({'path': 'archive-closure/' + name, 'size': len(chunk),
                          'sha256': hashlib.sha256(chunk).hexdigest()})
            index += 1
    reconstructed = output / 'rejoined-cloth-surface-closure-evidence.zip'
    with reconstructed.open('xb') as sink:
        for part in parts:
            path = temporary_parts / PurePosixPath(part['path']).name
            if path.stat().st_size != part['size'] or sha256(path) != part['sha256']:
                raise ValueError('Split part differs before reassembly: ' + part['path'])
            with path.open('rb') as stream:
                shutil.copyfileobj(stream, sink, 1024 * 1024)
    if reconstructed.stat().st_size != archive.stat().st_size or sha256(reconstructed) != summary['archive_sha256']:
        raise ValueError('Rejoined archive differs from the packed archive')
    verified, verify_process = run_helper(output, 'verify-rejoined', 'verify', reconstructed)
    restored = output / 'fresh-roundtrip'
    if restored.exists():
        raise FileExistsError(restored)
    restored_result, restore_process = run_helper(output, 'restore-rejoined', 'restore', reconstructed, restored)
    comparison = compare_restore(stage, restored, content, before)
    if inventory(entries, hash_files=True) != before or selection(args.extra) != entries:
        raise ValueError('Source evidence changed during packaging; retain this incomplete attempt')
    check_completion(args.expected_implementation)
    verification = {'schema': 'imaginery.closure-evidence-verification.v1',
        'implementation_hash': args.expected_implementation, 'helper_sha256': sha256(HELPER),
        'archive_sha256': summary['archive_sha256'], 'content_manifest_sha256': summary['manifest_sha256'],
        'file_count': summary['file_count'], 'directory_count': summary['directory_count'],
        'unique_payloads': summary['unique_payloads'],
        'every_original_and_restored_file_matches_archive': True,
        'archive_outside_repository': str(archive), 'split_part_bytes': PART_SIZE,
        'rejoined_sha256': sha256(reconstructed), 'fresh_process_verify': verified,
        'fresh_process_restore': restored_result, 'roundtrip': comparison,
        'source_inventory_sha256': selection_record['source_inventory_sha256'],
        'source_unchanged_after_pack_and_roundtrip': True, 'part_count': len(parts),
        'processes': [pack_process, verify_process, restore_process], 'passed': True}
    verification_bytes = encoded(verification)
    manifest = {'schema': 'imaginery.evidence-archive-parts.v1',
        'archive': {'name': archive.name, 'size': archive.stat().st_size, 'sha256': summary['archive_sha256']},
        'part_count': len(parts), 'parts': parts, 'part_size_bytes': PART_SIZE,
        'content_manifest_sha256': summary['manifest_sha256'],
        'content_file_count': summary['file_count'], 'content_unique_payloads': summary['unique_payloads'],
        'source_bytes': summary['source_bytes'], 'unique_payload_bytes': summary['unique_payload_bytes'],
        'excluded_paths': [], 'archive_virtual_prefix': PREFIX, 'selection': selection_record,
        'verification': {'path': 'archive-roundtrip-closure.json',
                         'sha256': hashlib.sha256(verification_bytes).hexdigest(), 'passed': True},
        'restore_helper': {'path': HELPER.name, 'sha256': sha256(HELPER)},
        'scope': 'Full selected current raw/source/history evidence with inherited snapshots in their own namespace. Later publication wrappers are retained separately.'}
    destination_parts = SOURCE / 'archive-closure'
    destination_parts.mkdir()
    for part in parts:
        name = PurePosixPath(part['path']).name
        with (temporary_parts / name).open('rb') as stream, (destination_parts / name).open('xb') as sink:
            shutil.copyfileobj(stream, sink, 1024 * 1024)
        if sha256(destination_parts / name) != part['sha256']:
            raise ValueError('Publication part differs after copy: ' + name)
    write_new(SOURCE / 'archive-roundtrip-closure.json', verification_bytes)
    write_new(SOURCE / 'evidence-archive-manifest-closure.json', encoded(manifest))
    return {'status': 'packaged_and_freshly_restored', 'archive': str(archive),
            'manifest': str(SOURCE / 'evidence-archive-manifest-closure.json'),
            'verification': str(SOURCE / 'archive-roundtrip-closure.json'),
            'part_count': len(parts), 'archive_bytes': archive.stat().st_size,
            'archive_sha256': summary['archive_sha256'], 'verified_files': comparison['files_verified']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--expected-implementation')
    parser.add_argument('--extra', action='append', default=[], help='Additional exact source-relative file or directory')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--plan', action='store_true', help='Read-only selection and size plan (default)')
    mode.add_argument('--execute', action='store_true', help='Package only after all runs and reviews have finished')
    args = parser.parse_args()
    entries = selection(args.extra)
    if args.execute:
        result = execute(args, entries)
    else:
        rows = inventory(entries, hash_files=False)
        result = {'status': 'read_only_plan', 'source_root': str(SOURCE),
            'archive_prefix': PREFIX, 'output_directory': str(args.output_dir.resolve()),
            'selections': entries, 'file_count': sum(row['kind'] == 'file' for row in rows),
            'selected_bytes': sum(row.get('size', 0) for row in rows), 'split_part_bytes': PART_SIZE,
            'missing_completion_receipts': [name for name in COMPLETE_RECEIPTS if not (SOURCE / name).is_file()],
            'archive_created': False, 'source_modified': False}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
