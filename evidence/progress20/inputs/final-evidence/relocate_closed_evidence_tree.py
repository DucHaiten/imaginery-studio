#!/usr/bin/env python3
"""Losslessly relocate the specifically authorized, closed prior restoration.

This evidence-only operation never opens an application repository for writing.
Only a fully reverified renamed source tree may be removed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import time
import traceback
import uuid


AUTHORIZED = {
    '/tmp/imaginery-cloth-surface-v051-packaging-8b9be3f0635d': 'prior-cloth-packaging',
    '/tmp/imaginery-e8855f2a97a5-closure-current-full': 'prior-current-closure',
    '/home/agent/imaginery-5e2d/prerequisites': 'completed-prerequisites',
    '/home/agent/imaginery-5e2d/fixture-validation': 'completed-fixture-validation',
}
_parser = argparse.ArgumentParser(description=__doc__)
_parser.add_argument('--source', required=True, choices=sorted(AUTHORIZED))
_args = _parser.parse_args()
SOURCE = Path(_args.source)
DESTINATION = Path('/workspace/library-files/imaginery-task-5e2d/ram-evidence-offload') / AUTHORIZED[_args.source]
EVIDENCE = Path('/home/agent/imaginery-5e2d/final-evidence/ram-evidence-offload') / AUTHORIZED[_args.source]
TOKEN = uuid.uuid4().hex
STAGE = DESTINATION.with_name(DESTINATION.name + '.copying-' + TOKEN)
RENAMED = SOURCE.with_name(SOURCE.name + '.verified-ram-copy-' + TOKEN)


def need(condition, message):
    if not condition:
        raise RuntimeError(message)


def now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def progress(phase):
    print(json.dumps({'at': now(), 'phase': phase}), flush=True)


def sha(path):
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(path, flags | getattr(os, 'O_NOATIME', 0))
    except PermissionError:
        fd = os.open(path, flags)
    with os.fdopen(fd, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n').encode()


def dump(name, value):
    target = EVIDENCE / name
    payload = encoded(value)
    with target.open('xb') as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return {'path': str(target), 'bytes': len(payload), 'sha256': hashlib.sha256(payload).hexdigest()}


def stable_stat(value):
    # Access timestamps can advance when the source is read. They are recorded
    # but are not a content mutation and do not participate in source stability.
    return (value.st_mode, value.st_size, value.st_uid, value.st_gid,
            value.st_mtime_ns, value.st_ctime_ns, value.st_dev, value.st_ino,
            value.st_nlink)


def inventory(root):
    entries = []
    todo = [(Path(root), '.')]
    while todo:
        path, relative = todo.pop()
        before = path.lstat()
        if stat.S_ISREG(before.st_mode):
            kind, digest, target = 'file', sha(path), None
        elif stat.S_ISDIR(before.st_mode):
            kind, digest, target = 'directory', None, None
        elif stat.S_ISLNK(before.st_mode):
            kind, target = 'symlink', os.readlink(path)
            digest = hashlib.sha256(os.fsencode(target)).hexdigest()
        else:
            raise RuntimeError('Unsupported special entry: ' + str(path))
        xattrs = {name: os.getxattr(path, name, follow_symlinks=False).hex()
                  for name in sorted(os.listxattr(path, follow_symlinks=False))}
        children = []
        if kind == 'directory':
            with os.scandir(path) as iterator:
                children = sorted(entry.name for entry in iterator)
            digest = hashlib.sha256(encoded(children)).hexdigest()
            for name in reversed(children):
                todo.append((path / name, name if relative == '.' else relative + '/' + name))
        after = path.lstat()
        need(stable_stat(before) == stable_stat(after), 'Entry changed during inventory: ' + str(path))
        entries.append({'path': relative, 'type': kind, 'mode': stat.S_IMODE(before.st_mode),
            'size': before.st_size, 'sha256': digest,
            'sha256_kind': 'payload' if kind == 'file' else 'symlink_target' if kind == 'symlink' else 'ordered_child_names',
            'symlink_target': target, 'uid': before.st_uid, 'gid': before.st_gid,
            'mtime_ns': before.st_mtime_ns, 'atime_ns': before.st_atime_ns,
            'ctime_ns': before.st_ctime_ns, 'device': before.st_dev,
            'inode': before.st_ino, 'nlink': before.st_nlink,
            'allocated_bytes': before.st_blocks * 512, 'xattrs': xattrs})
    entries.sort(key=lambda row: row['path'])
    return {'schema': 'imaginery.lossless-tree-inventory.v1', 'root': str(root), 'recorded_at': now(),
            'entry_count': len(entries),
            'counts': {kind: sum(e['type'] == kind for e in entries) for kind in ('file', 'directory', 'symlink')},
            'regular_file_logical_bytes': sum(e['size'] for e in entries if e['type'] == 'file'),
            'allocated_bytes': sum(e['allocated_bytes'] for e in entries), 'entries': entries}


def compare(original, observed, *, source_identity=False, root_was_renamed=False):
    left = {e['path']: e for e in original['entries']}
    right = {e['path']: e for e in observed['entries']}
    need(set(left) == set(right), 'Path membership differs: ' + observed['root'])
    for path, a in left.items():
        b = right[path]
        keys = ['type', 'mode', 'sha256', 'sha256_kind', 'symlink_target', 'uid', 'gid', 'mtime_ns', 'xattrs']
        # A directory's stat size/allocation is filesystem-specific. Its full
        # membership is checked by exact relative paths and child-name digest.
        if a['type'] != 'directory' or source_identity:
            keys.append('size')
        if source_identity:
            keys.extend(['device', 'inode', 'nlink'])
            if not (root_was_renamed and path == '.'):
                keys.append('ctime_ns')
        for key in keys:
            need(a[key] == b[key], 'Inventory mismatch at ' + path + ' field ' + key)
    return {'passed': True, 'identical_path_membership': True, 'every_entry_verified': len(left),
            'all_regular_payload_sizes_and_sha256_equal': True, 'all_symlink_targets_equal': True,
            'all_modes_owners_mtime_xattrs_equal': True,
            'source_device_inode_nlink_ctime_unchanged': source_identity,
            'root_ctime_change_from_authorized_rename_permitted': root_was_renamed,
            'directory_stat_size_policy': 'Recorded for each filesystem; membership and ordered-child digest must match.',
            'atime_policy': 'Recorded, excluded from mutation comparison because reads may advance access times.'}


def disk_free(path):
    value = os.statvfs(path)
    return value.f_bavail * value.f_frsize


def main():
    need(SOURCE.is_dir() and not SOURCE.is_symlink(), 'Authorized source must be an existing real directory')
    need(not DESTINATION.exists() and not DESTINATION.is_symlink(), 'Destination already exists')
    need(not STAGE.exists() and not RENAMED.exists() and not EVIDENCE.exists(), 'Fresh working paths required')
    EVIDENCE.mkdir(parents=True)
    DESTINATION.parent.mkdir(parents=True, exist_ok=True)
    initial_source_stat = SOURCE.lstat()
    need(initial_source_stat.st_dev != DESTINATION.parent.stat().st_dev, 'Expected a cross-filesystem relocation')
    before_free = {'source_filesystem_available_bytes': disk_free(SOURCE),
                   'destination_filesystem_available_bytes': disk_free(DESTINATION.parent)}
    progress('inventory_original_before_copy')
    before = inventory(SOURCE)
    records = {'source_before': dump('source-before.json', before)}
    need(before_free['destination_filesystem_available_bytes'] > before['regular_file_logical_bytes'] + 128 * 1024 * 1024,
         'Insufficient disk space for a direct uncompressed copy')
    # cp -a preserves modes, timestamps, ownership, xattrs, symlinks and any
    # internal hard-link relationships without following links into other trees.
    progress('copy_preserving_metadata_to_disk')
    result = subprocess.run(['cp', '-a', '--', str(SOURCE), str(STAGE)],
                            capture_output=True, text=True, check=False)
    records['copy_command'] = dump('copy-command.json', {'argv': ['cp', '-a', '--', str(SOURCE), str(STAGE)],
        'returncode': result.returncode, 'stdout': result.stdout, 'stderr': result.stderr})
    need(result.returncode == 0, 'Metadata-preserving copy failed: ' + result.stderr)
    progress('verify_every_disk_entry_and_reverify_original')
    copied = inventory(STAGE)
    after_copy = inventory(SOURCE)
    checks = {'copied_destination': compare(before, copied),
              'original_unchanged_during_copy': compare(before, after_copy, source_identity=True)}
    records['destination_after_copy'] = dump('destination-after-copy.json', copied)
    records['source_after_copy'] = dump('source-after-copy.json', after_copy)
    del copied, after_copy
    need(stable_stat(SOURCE.lstat()) == stable_stat(initial_source_stat), 'Source root changed before cutover')
    need(not DESTINATION.exists() and not DESTINATION.is_symlink(), 'Final destination appeared during copy')
    STAGE.rename(DESTINATION)
    progress('atomic_source_rename_and_absolute_path_symlink')
    SOURCE.rename(RENAMED)
    try:
        os.symlink(str(DESTINATION), SOURCE, target_is_directory=True)
    except BaseException:
        RENAMED.rename(SOURCE)
        raise
    need(SOURCE.is_symlink() and os.readlink(SOURCE) == str(DESTINATION), 'Replacement link differs')
    need(SOURCE.resolve() == DESTINATION.resolve(), 'Original absolute path does not resolve to destination')
    progress('reverify_renamed_ram_copy_before_removal')
    renamed_inventory = inventory(RENAMED)
    checks['renamed_original_before_removal'] = compare(before, renamed_inventory, source_identity=True, root_was_renamed=True)
    records['renamed_source_before_removal'] = dump('renamed-source-before-removal.json', renamed_inventory)
    del renamed_inventory
    checks['all_old_absolute_paths_resolve_to_copied_entries'] = all(
        (SOURCE / row['path']).resolve() == (DESTINATION / row['path']).resolve() for row in before['entries'])
    need(checks['all_old_absolute_paths_resolve_to_copied_entries'], 'An old absolute path no longer resolves correctly')
    authorization = {'schema': 'imaginery.lossless-relocation-pre-removal.v1', 'recorded_at': now(),
        'source': str(SOURCE), 'destination': str(DESTINATION), 'renamed_ram_copy': str(RENAMED),
        'original_root_identity': {'device': initial_source_stat.st_dev, 'inode': initial_source_stat.st_ino},
        'inventories': records.copy(), 'verification': checks.copy(),
        'only_authorized_renamed_ram_tree_may_be_removed': True, 'compression_used': False}
    records['pre_removal_verification'] = dump('pre-removal-verification.json', authorization)
    current_renamed = RENAMED.lstat()
    need((current_renamed.st_dev, current_renamed.st_ino) ==
         (initial_source_stat.st_dev, initial_source_stat.st_ino), 'Removal candidate identity differs')
    need(str(SOURCE) in AUTHORIZED and RENAMED.parent == SOURCE.parent and RENAMED.name.startswith(SOURCE.name + '.verified-ram-copy-'), 'Removal path outside the four explicitly authorized trees')
    progress('remove_only_fully_verified_renamed_ram_copy')
    shutil.rmtree(RENAMED)
    need(not RENAMED.exists(), 'Renamed RAM tree removal did not finish')
    progress('verify_final_disk_tree_after_ram_removal')
    final = inventory(DESTINATION)
    checks['final_destination_after_ram_removal'] = compare(before, final)
    records['final_destination'] = dump('destination-final.json', final)
    need(SOURCE.is_symlink() and os.readlink(SOURCE) == str(DESTINATION), 'Final absolute-path link changed')
    after_free = {'source_filesystem_available_bytes': disk_free(SOURCE.parent),
                  'destination_filesystem_available_bytes': disk_free(DESTINATION.parent)}
    receipt = {'schema': 'imaginery.lossless-closed-restoration-relocation.v1', 'completed_at': now(), 'passed': True,
        'source_original_absolute_path': str(SOURCE), 'destination_directory': str(DESTINATION),
        'replacement_symlink_target': os.readlink(SOURCE), 'removed_renamed_ram_directory': str(RENAMED),
        'original_root_identity': {'device': initial_source_stat.st_dev, 'inode': initial_source_stat.st_ino,
                                   'mode': stat.S_IMODE(initial_source_stat.st_mode)},
        'destination_root_identity': {'device': DESTINATION.lstat().st_dev, 'inode': DESTINATION.lstat().st_ino,
                                      'mode': stat.S_IMODE(DESTINATION.lstat().st_mode)},
        'inventories_and_receipts': records, 'verification': checks,
        'entry_count': before['entry_count'], 'counts': before['counts'],
        'retained_regular_file_logical_bytes': before['regular_file_logical_bytes'],
        'original_allocated_bytes': before['allocated_bytes'], 'space_before': before_free, 'space_after': after_free,
        'source_filesystem_available_bytes_increase': after_free['source_filesystem_available_bytes'] - before_free['source_filesystem_available_bytes'],
        'all_original_absolute_paths_preserved': True, 'compression_used': False,
        'application_or_original_565b_96bb_source_modified': False,
        'scope': 'Only the named closed restoration was copied, fully verified, replaced by a top-level symlink and removed from RAM.'}
    receipt_record = dump('relocation-receipt.json', receipt)
    print(json.dumps({'completed': True, 'receipt': receipt_record, 'logical_bytes': before['regular_file_logical_bytes'],
                      'source_filesystem_available_bytes_increase': receipt['source_filesystem_available_bytes_increase']}), flush=True)


if __name__ == '__main__':
    try:
        main()
    except BaseException as exc:
        if EVIDENCE.exists():
            path = EVIDENCE / ('failure-' + uuid.uuid4().hex + '.json')
            payload = {'at': now(), 'error': str(exc), 'traceback': traceback.format_exc(),
                       'source': str(SOURCE), 'source_is_symlink': SOURCE.is_symlink(),
                       'destination': str(DESTINATION), 'renamed_copy': str(RENAMED),
                       'renamed_copy_exists': RENAMED.exists(), 'stage': str(STAGE)}
            with path.open('x') as stream:
                json.dump(payload, stream, indent=2)
        raise
