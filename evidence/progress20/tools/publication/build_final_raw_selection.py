#!/usr/bin/env python3
"""Seal finite raw-evidence roots after the owner stops all source writers.

This helper stats source entries and hashes only small control files. It never
packs, hashes bulk payloads, runs Git, edits application code or writes source
trees. The unchanged stream_evidence.py performs full payload inventory later.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys


HOME_ROOT = Path('/home/agent/imaginery-5e2d')
DISK_ROOT = Path('/workspace/library-files/imaginery-task-5e2d')
APPLICATION = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'
RAW = 'evidence/progress20/raw'
STAMP_FIELDS = ('st_dev', 'st_ino', 'st_mode', 'st_size', 'st_mtime_ns', 'st_ctime_ns')
CONTROL_SIZE_LIMIT = 4 * 1024 * 1024
AUTHORIZED_ROOT_LINKS = {
    HOME_ROOT / 'prerequisites', HOME_ROOT / 'fixture-validation',
    Path('/tmp/imaginery-cloth-surface-v051-packaging-8b9be3f0635d'),
    Path('/tmp/imaginery-e8855f2a97a5-closure-current-full'),
}
EXCLUDED_ROOT_NAMES = {
    'publication-files', 'archive-build', 'raw-archive', 'final-archive',
    'prior-closure-restore-on-disk', 'repo', 'guard-stage', 'final-guard-stage',
    'publication-upload-receipts', 'publication-overlay', 'final-publication-overlay',
}
PUBLICATION_OUTPUT_FILES = {
    'raw-selection-final.json', 'raw-inventory-final.json', 'raw-scope-final.json',
    'final-selection.json', 'final-inventory.json', 'final-archive-verification.json',
}


def need(condition, message):
    if not condition:
        raise ValueError(message)


def logical(value):
    need(isinstance(value, str) and value and '\\' not in value and '\0' not in value and ':' not in value,
         'Invalid virtual path: ' + repr(value))
    path = PurePosixPath(value)
    need(not path.is_absolute() and str(path) == value and all(x not in ('', '.', '..') for x in value.split('/')),
         'Unsafe virtual path: ' + value)
    return value


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n').encode()


def small_record(path):
    path = Path(path)
    size = path.stat().st_size
    need(size <= CONTROL_SIZE_LIMIT, 'Only lightweight control files may be hashed by the selection builder: ' + str(path))
    return {'path': str(path), 'bytes': size, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def read(path):
    return json.loads(Path(path).read_text())


def write_new(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(canonical(value))


def projection(path, virtual):
    path = Path(path).absolute(); info = path.lstat()
    row = {'path': logical(virtual), 'mode': stat.S_IMODE(info.st_mode), 'source_path': str(path),
           'stamp': {name: getattr(info, name) for name in STAMP_FIELDS}}
    if stat.S_ISDIR(info.st_mode):
        row['type'] = 'directory'
    elif stat.S_ISLNK(info.st_mode):
        row.update(type='symlink', target=os.readlink(path))
    elif stat.S_ISREG(info.st_mode):
        row.update(type='file', size=info.st_size)
    else:
        raise ValueError('Unsupported source entry: ' + str(path))
    return row


def projected_inventory_entry(row):
    keys = ('path', 'type', 'mode', 'source_path', 'stamp', 'size', 'target') if 'stamp' in row else ('path', 'type', 'mode', 'size', 'source')
    return {key: row[key] for key in keys if key in row}


def layout_digest(rows):
    digest = hashlib.sha256()
    for row in sorted(rows, key=lambda r: r['path']):
        digest.update(canonical(projected_inventory_entry(row)))
    return digest.hexdigest()


def root_members(source, prefix):
    source = Path(source).absolute()
    need(source.is_dir() and not source.is_symlink(), 'Resolved root must be an ordinary directory: ' + str(source))
    yield projection(source, prefix)
    for directory, dirs, names in os.walk(source, followlinks=False):
        dirs.sort(); names.sort()
        for name in sorted(dirs + names):
            path = Path(directory) / name
            yield projection(path, prefix + '/' + path.relative_to(source).as_posix())


class SelectionBuilder:
    def __init__(self, args):
        self.args = args
        need(args.runs_stopped and args.freeze_note.strip(), 'Owner must explicitly attest all source writers have stopped')
        self.base_path = args.base_selection.resolve(); self.base = read(self.base_path)
        need(self.base.get('application_hash') == APPLICATION, 'Unexpected base selection application')
        self.output = args.output_dir.absolute()
        need(not self.output.exists(), 'Final selection output directory must be new')
        need(self.output.resolve().is_relative_to((DISK_ROOT / 'archive-build').resolve()),
             'Selection outputs must stay under the excluded disk archive-build directory')
        self.rows, self.roots, self.files = {}, [], []
        self.aliases, self.collisions, self.exclusions, self.group_stats = [], [], [], []
        self.explicit_paths = set()
        self.extra_excludes = [Path(p).absolute() for p in args.exclude_path]
        self.relocation_path = args.archive_relocations.resolve()
        self.relocations = read(self.relocation_path)
        self.archive_moves = {r['original_path']: r for r in self.relocations['files']}
        self.generated_at = datetime.now(timezone.utc).isoformat()
        self.source_groups = []
        self.refreshed_controls = []

    def excluded(self, source):
        source = Path(source).absolute()
        if any(source == p or source.is_relative_to(p) for p in self.extra_excludes):
            return 'explicit owner exclusion'
        resolved = source.resolve()
        old_restore = DISK_ROOT / 'prior-closure-restore-on-disk'
        if resolved == old_restore or resolved.is_relative_to(old_restore):
            return 'old closure already retained by the existing 114-part archive'
        for root in (HOME_ROOT, DISK_ROOT):
            if source.is_relative_to(root):
                relative = source.relative_to(root)
                if relative.parts:
                    first = relative.parts[0]
                    if first in EXCLUDED_ROOT_NAMES or first.startswith(('guard-stage', 'final-guard-stage')):
                        return 'publication, archive output, guard stage or repository mirror'
        return None

    def same_source(self, first, second):
        if first.get('source_path') and second.get('source_path'):
            return (first['source_path'] == second['source_path'] and first['type'] == second['type']
                    and first['mode'] == second['mode'] and first.get('size') == second.get('size')
                    and first.get('target') == second.get('target'))
        return first == second

    def add_rows(self, rows):
        for row in rows:
            need(row['path'] not in self.rows, 'Unresolved virtual collision: ' + row['path'])
            self.rows[row['path']] = row

    def add_root(self, original_source, requested_prefix, group, *, inherited=False):
        original = Path(original_source).absolute(); requested_prefix = logical(requested_prefix)
        reason = self.excluded(original)
        if reason:
            self.exclusions.append({'source': str(original), 'reason': reason}); return
        need(original.exists(), 'Missing required raw root: ' + str(original))
        source = original.resolve()
        if original.is_symlink():
            need(original in AUTHORIZED_ROOT_LINKS, 'Undeclared top-level root symlink: ' + str(original))
            self.aliases.append({'kind': 'authorized_root_relocation', 'original_source': str(original),
                'resolved_source': str(source), 'virtual_prefix': requested_prefix, 'symlink_target': os.readlink(original),
                'source_payload_paths_unchanged': True})
        need(source.is_dir(), 'Raw root is not a directory: ' + str(source))
        for selected in self.roots:
            parent = Path(selected['source'])
            if source == parent or source.is_relative_to(parent):
                covered = selected['prefix'] + (('/' + source.relative_to(parent).as_posix()) if source != parent else '')
                self.aliases.append({'kind': 'nested_root_already_covered', 'original_source': str(original),
                    'resolved_source': str(source), 'requested_prefix': requested_prefix, 'covered_prefix': covered})
                return
        members = list(root_members(source, requested_prefix))
        clashes = [row for row in members if row['path'] in self.rows]
        if clashes:
            if len(clashes) == len(members) and all(self.same_source(row, self.rows[row['path']]) for row in clashes):
                self.aliases.append({'kind': 'duplicate_root_already_covered', 'source': str(source), 'prefix': requested_prefix})
                return
            need(not inherited, 'Inherited selection now has a virtual collision: ' + requested_prefix)
            suffix = hashlib.sha256(str(source).encode()).hexdigest()[:12]
            safe_name = re.sub(r'[^A-Za-z0-9_.-]+', '-', source.name)
            prefix = RAW + '/additional-roots/' + safe_name + '-' + suffix
            self.collisions.append({'kind': 'root_prefix_disambiguated', 'source': str(source),
                                    'requested_prefix': requested_prefix, 'retained_prefix': prefix,
                                    'colliding_entry_count': len(clashes)})
            for row in members:
                row['path'] = prefix + row['path'][len(requested_prefix):]
        else:
            prefix = requested_prefix
        self.add_rows(members)
        self.roots.append({'source': str(source), 'prefix': prefix, 'original_source': str(original)})
        self.group_stats.append({'group': group, 'source': str(source), 'original_source': str(original), 'prefix': prefix,
            'entries': len(members), 'files': sum(r['type'] == 'file' for r in members),
            'logical_bytes': sum(r.get('size', 0) for r in members),
            'root_source_was_resolved': source != original})

    def add_file(self, item, group, *, inherited=False, layout_receipt=False):
        item = json.loads(json.dumps(item)); virtual = logical(item['path']); source = item['source']
        if source['type'] == 'file':
            original = Path(source['path']).absolute()
            if not original.exists() and str(original) in self.archive_moves:
                move = self.archive_moves[str(original)]
                original = Path(move['retained_path']).absolute()
                item.update(sha256=move['sha256'], size=move['bytes'])
                source['path'] = str(original)
            reason = self.excluded(original)
            # Frozen code-basis entries are explicit pinned files, not a copy of
            # the repository tree or its historical evidence symlink mirrors.
            if (inherited and original.is_relative_to(HOME_ROOT / 'repo')
                    and reason == 'publication, archive output, guard stage or repository mirror'):
                reason = None
            # This one acyclic receipt describes the selected sources before it
            # is added. Selection, inventory, index and verification stay out.
            if layout_receipt:
                need(original == self.output / 'source-layout.json' and virtual == RAW + '/source-layout.json',
                     'Only the exact source layout receipt may cross the output exclusion')
                reason = None
            if reason:
                need(not inherited, 'An inherited explicit source is now excluded: ' + str(original))
                self.exclusions.append({'source': str(original), 'reason': reason}); return
            need(original.exists() or original.is_symlink(), 'Missing raw explicit source: ' + str(original))
            # Preserve a leaf symlink as a symlink. Resolve only parent aliases.
            actual = original.parent.resolve() / original.name
            source['path'] = str(actual)
            row = projection(actual, virtual)
            if 'size' in item:
                need(item['size'] == row.get('size'), 'Pinned source size changed: ' + virtual)
        else:
            need(source['type'] == 'git_blob' and re.fullmatch('[0-9a-f]{40}', source['git_sha']) is not None,
                 'Unsupported explicit source')
            need(type(item.get('size')) is int and item['size'] >= 0 and re.fullmatch('[0-9a-f]{64}', item.get('sha256', '')) is not None,
                 'Git source needs its preserved exact size and payload SHA')
            row = {'path': virtual, 'type': 'file', 'mode': int(item.get('mode', 0o644)), 'size': item['size'], 'source': source}
        if virtual in self.rows:
            if self.same_source(row, self.rows[virtual]):
                self.aliases.append({'kind': 'explicit_path_already_covered', 'requested_path': virtual, 'source': source})
                return
            need(not inherited, 'Inherited explicit source has a virtual collision: ' + virtual)
            suffix = hashlib.sha256(canonical(source)).hexdigest()[:12]
            new = RAW + '/additional-files/' + suffix + '-' + PurePosixPath(virtual).name
            self.collisions.append({'kind': 'file_path_disambiguated', 'source': source,
                                    'requested_path': virtual, 'retained_path': new})
            virtual = new; item['path'] = new; row['path'] = new
        self.add_rows([row]); self.files.append(item); self.explicit_paths.add(virtual)
        self.group_stats.append({'group': group, 'source': source, 'path': virtual, 'entries': 1,
            'files': int(row['type'] == 'file'), 'logical_bytes': row.get('size', 0)})

    def new_file(self, source, virtual, group):
        source = Path(source)
        item = {'path': logical(virtual), 'source': {'type': 'file', 'path': str(source.absolute())}}
        if source.is_file() and not source.is_symlink():
            item['size'] = source.stat().st_size
        self.add_file(item, group)

    def selected_helper_directory(self, source, virtual, group, allowed_subdirs=()):
        source = Path(source)
        need(source.is_dir(), 'Missing helper directory: ' + str(source))
        for child in sorted(source.iterdir()):
            if child.name == '__pycache__':
                self.exclusions.append({'source': str(child), 'reason': 'reproducible bytecode cache; helper source is selected'})
            elif child.name in PUBLICATION_OUTPUT_FILES or child.name.startswith(('final-archive-part-', 'archive-part-')):
                self.exclusions.append({'source': str(child), 'reason': 'final archive or selection output; avoids self-reference'})
            elif child.is_dir() and not child.is_symlink():
                if child.name in allowed_subdirs:
                    self.add_root(child, virtual + '/' + child.name, group)
                elif 'stage' in child.name or child.name in ('archive', 'parts', 'raw-archive', 'final-archive'):
                    self.exclusions.append({'source': str(child), 'reason': 'guard/probe stage or final archive output; reports and helpers are selected'})
                else:
                    raise ValueError('Unclassified helper subdirectory: ' + str(child))
            else:
                self.new_file(child, virtual + '/' + child.name, group)

    def discover(self):
        for root in self.base['roots']:
            self.add_root(root['source'], root['prefix'], 'inherited-raw-roots', inherited=True)
        for item in self.base['files']:
            if item['source'].get('path') == str(HOME_ROOT / 'work-plan.json'):
                current = small_record(HOME_ROOT / 'work-plan.json')
                if (item.get('sha256'), item.get('size')) != (current['sha256'], current['bytes']):
                    self.refreshed_controls.append({'path': item['path'], 'source': item['source'],
                        'inherited_pin': {'sha256': item.get('sha256'), 'bytes': item.get('size')},
                        'closed_current_pin': current,
                        'reason': 'The owner updated this mutable work plan after the provisional selection. The inherited selection itself remains retained unchanged; no immutable proof or code pin is refreshed.'})
                    item = {**item, 'sha256': current['sha256'], 'size': current['bytes']}
            self.add_file(item, 'inherited-explicit-sources', inherited=True)
        # Preserve the former virtual archive locations as real content-addressed
        # aliases, even though their actual files now live on disk.
        for move in self.relocations['files']:
            need(move.get('copied_and_verified_before_original_removal') is True, 'Unverified retained archive relocation')
            old = Path(move['original_path'])
            matches = [r for r in self.base['roots'] if old.is_relative_to(Path(r['source']))]
            need(matches, 'Relocated archive is outside the inherited source roots: ' + str(old))
            root = max(matches, key=lambda r: len(Path(r['source']).parts))
            virtual = root['prefix'] + '/' + old.relative_to(Path(root['source'])).as_posix()
            self.add_file({'path': virtual, 'source': {'type': 'file', 'path': move['retained_path']},
                           'sha256': move['sha256'], 'size': move['bytes']}, 'retained-archive-original-paths')
        for name in ('final-evidence', 'metadata-reconciliation'):
            self.add_root(HOME_ROOT / name, RAW + '/' + name, 'final-proof-and-helper-roots')
        # All top-level execution helpers and logs are retained, including every
        # failed driver version. Existing pinned files keep their original path.
        pinned_sources = {r.get('source_path') for r in self.rows.values()}
        for child in sorted(HOME_ROOT.iterdir()):
            if child.is_file() and not child.is_symlink() and str(child.absolute()) not in pinned_sources:
                self.new_file(child, RAW + '/root-helpers/' + child.name, 'root-execution-helpers')
        self.selected_helper_directory(HOME_ROOT / 'publication-prep', RAW + '/publication-prep',
            'publication-helper-and-history', ('helper-self-test', 'helper-git-self-test'))
        self.selected_helper_directory(HOME_ROOT / 'guard-preparation', RAW + '/guard-preparation', 'guard-helper-and-reports')
        self.add_root(HOME_ROOT / 'upload-receipts', RAW + '/prior-upload-receipts', 'prior-publication-receipts')
        for child in sorted(DISK_ROOT.iterdir()):
            if not child.is_dir() or child.is_symlink():
                continue
            if child.name in ('retained-archives', 'portrait-critical-pair') or child.name.startswith(('native-baselines', 'portrait-delivery')):
                self.add_root(child, RAW + '/disk/' + child.name, 'current-disk-consumers-and-retained-archives')
            elif child.name == 'publication-overlay-preparation':
                self.selected_helper_directory(child, RAW + '/publication-overlay-preparation',
                    'final-overlay-builder-and-closed-fixtures', ('fixtures-a',))
            elif child.name == 'ram-evidence-offload':
                self.exclusions.append({'source': str(child), 'reason': 'not selected wholesale: relocated prerequisites/fixture roots are already selected with original prefixes; historical closure copies are retained by the existing closure archive'})
            elif self.excluded(child):
                self.exclusions.append({'source': str(child), 'reason': self.excluded(child)})
            elif any(child.resolve() == Path(source).resolve() or child.resolve().is_relative_to(Path(source).resolve())
                     for source, prefix in self.args.extra_root):
                continue
            else:
                raise ValueError('Unclassified disk directory; add an explicit root or exclusion: ' + str(child))
        for source, prefix in self.args.extra_root:
            self.add_root(source, prefix, 'owner-declared-extra-root')
        # These final documents prevent a closed-state seal while the current
        # portrait qualification or its actual final review is still pending.
        required = [HOME_ROOT / 'final-evidence/portrait-current.json',
                    HOME_ROOT / 'portrait/independent-visual-review-final.json',
                    DISK_ROOT / 'portrait-delivery-final', DISK_ROOT / 'native-baselines',
                    DISK_ROOT / 'portrait-critical-pair/original/front-critical/native/frame.png',
                    DISK_ROOT / 'portrait-critical-pair/portable/front-critical/native/frame.png',
                    HOME_ROOT / 'prerequisites/cloth-fresh/qualification-summary.json',
                    HOME_ROOT / 'final-evidence/compact/p1/qualification-summary.json',
                    HOME_ROOT / 'final-evidence/compact/ink/qualification-summary.json',
                    HOME_ROOT / 'final-evidence/cloth-normal-current.json',
                    HOME_ROOT / 'final-evidence/cpu-replay-current.json',
                    HOME_ROOT / 'final-evidence/ram-evidence-offload/batch-receipt.json']
        required += [Path(p) for p in self.args.require_path]
        for path in required:
            need(path.exists(), 'Final closed source is not present: ' + str(path))
            actual = str(path.resolve())
            need(any(row.get('source_path') == actual or (row.get('type') == 'directory' and actual == row.get('source_path'))
                     for row in self.rows.values()), 'Required final source is not covered: ' + str(path))
        self.required = [str(p) for p in required]
        self.validate_tree()

    def validate_tree(self):
        nondirs = {name for name, row in self.rows.items() if row['type'] != 'directory'}
        for name in self.rows:
            need(not any(str(p) in nondirs for p in PurePosixPath(name).parents), 'Virtual file used as a directory: ' + name)

    def seal(self):
        self.discover()
        for root in self.roots:
            need(not self.output.resolve().is_relative_to(Path(root['source']).resolve()), 'Selection output would enter a selected source root')
        coverage = {'schema': 'imaginery.final-raw-source-layout.v1', 'application_hash': APPLICATION,
            'created_at_utc': self.generated_at, 'owner_stopped_runs_attestation': self.args.freeze_note,
            'source_writers_must_remain_stopped_until_pack_finishes': True,
            'base_selection': small_record(self.base_path), 'builder': small_record(__file__),
            'archive_relocations': small_record(self.relocation_path), 'roots': self.roots,
            'aliases': self.aliases, 'virtual_collision_resolutions': self.collisions,
            'explicitly_refreshed_mutable_control_pins': self.refreshed_controls,
            'explicit_exclusions': self.exclusions, 'required_final_paths': self.required,
            'old_closure_policy': 'The prior closure restoration and historical closure staging copies are not repacked. The existing 114 archive parts and their preserved verification retain that history.',
            'selection_policy': 'All members of the finite selected source roots are retained without following internal symlinks. Every inherited explicit source and Git code-basis blob remains selected. Missing, colliding or changed pinned data is never silently dropped.',
            'future_outputs_policy': 'Publication staging, final archive outputs, selection/inventory outputs and guard stages stay outside the selected raw roots.',
            'freeze_boundary': 'All selected raw sources, final-evidence, metadata-reconciliation, preparation helpers and HOME/upload-receipts are frozen from sealing until packing finishes. Final assembler outputs, reconciliation reports and publication overlay reports must go under excluded DISK/archive-build; later upload receipts must go under excluded DISK/publication-upload-receipts.'}
        self.output.mkdir(parents=True, exist_ok=False)
        layout_path = self.output / 'source-layout.json'
        write_new(layout_path, coverage)
        self.add_file({'path': RAW + '/source-layout.json', 'source': {'type': 'file', 'path': str(layout_path)},
                       'size': layout_path.stat().st_size, 'sha256': hashlib.sha256(layout_path.read_bytes()).hexdigest()},
                      'frozen-source-layout-receipt', layout_receipt=True)
        self.validate_tree()
        frozen = {'entry_count': len(self.rows), 'sha256': layout_digest(list(self.rows.values())),
            'projection': 'Sorted per-entry path, type, mode, source_path, stat stamp, size and symlink target; Git entries use their exact source descriptor and pinned size.'}
        selection = {'schema': 'imaginery.evidence-selection.v1', 'status': 'closed_source_layout_sealed_payload_inventory_pending',
            'application_hash': APPLICATION, 'implicit_exclusions': [], 'roots': self.roots, 'files': self.files,
            'frozen_layout': frozen, 'source_layout_receipt': small_record(layout_path),
            'owner_stopped_runs_attestation': self.args.freeze_note}
        selection_path = self.output / 'selection.json'
        write_new(selection_path, selection)
        fs_unique, git_unique, by_fs = {}, {}, defaultdict(int)
        for row in self.rows.values():
            if row['type'] != 'file':
                continue
            if 'stamp' in row:
                stamp = row['stamp']; key = (stamp['st_dev'], stamp['st_ino'])
                need(key not in fs_unique or fs_unique[key] == row['size'], 'One source inode changed size during sealing')
                fs_unique.setdefault(key, row['size'])
            else:
                source = row['source']
                need(source['git_sha'] not in git_unique or git_unique[source['git_sha']] == row['size'], 'One pinned Git blob has inconsistent sizes')
                git_unique.setdefault(source['git_sha'], row['size'])
        for (device, inode), size in fs_unique.items():
            by_fs[str(device)] += size
        counts = Counter(r['type'] for r in self.rows.values())
        space = os.statvfs(self.output)
        report = {'schema': 'imaginery.final-raw-selection-report.v1', 'generated_at_utc': self.generated_at,
            'selection': small_record(selection_path), 'source_layout': small_record(layout_path),
            'root_count': len(self.roots), 'explicit_source_count': len(self.files), 'entry_counts': dict(counts),
            'logical_file_bytes': sum(r.get('size', 0) for r in self.rows.values()),
            'distinct_filesystem_inode_bytes': sum(fs_unique.values()), 'distinct_pinned_git_blob_bytes': sum(git_unique.values()),
            'payload_bytes_upper_bound_before_content_deduplication': sum(fs_unique.values()) + sum(git_unique.values()),
            'filesystem_inode_bytes_by_device': dict(by_fs),
            'archive_output_filesystem_available_bytes': space.f_bavail * space.f_frsize,
            'exact_content_unique_bytes': None, 'compressed_archive_size': None,
            'measurement_scope': 'Filesystem metadata only, plus inherited pinned Git blob sizes. Exact content deduplication and compression remain for the original full inventory/packer.',
            'frozen_layout': frozen, 'coverage_groups': self.group_stats,
            'top_20_logical_files': [{k: row[k] for k in ('path', 'source_path', 'source', 'size') if k in row}
                for row in sorted((r for r in self.rows.values() if r['type'] == 'file'), key=lambda r: r['size'], reverse=True)[:20]],
            'root_alias_count': len(self.aliases), 'resolved_collision_count': len(self.collisions),
            'explicit_exclusions': self.exclusions, 'bulk_payloads_hashed': False, 'packed': False,
            'source_or_application_modified': False,
            'required_followup': 'Run unchanged stream_evidence.py inventory, then this helper check-layout against that exact inventory before packing.'}
        write_new(self.output / 'selection-report.json', report)
        return report


def check_layout(args):
    selection = read(args.selection); inventory = read(args.inventory)
    need(inventory.get('schema') == 'imaginery.content-addressed-evidence.v2', 'Wrong full inventory schema')
    need(inventory.get('selection') == selection, 'Full inventory used another selection')
    expected = selection['frozen_layout']; actual = layout_digest(inventory['entries'])
    need(len(inventory['entries']) == expected['entry_count'] and actual == expected['sha256'],
         'Source membership or metadata changed between seal and full payload inventory')
    result = {'schema': 'imaginery.final-raw-frozen-layout-check.v1', 'passed': True,
        'selection_sha256': hashlib.sha256(Path(args.selection).read_bytes()).hexdigest(),
        'inventory_path': str(Path(args.inventory).resolve()), 'frozen_layout': expected,
        'inventory_summary': inventory['summary'], 'payload_hashes_computed_by': 'unchanged stream_evidence.py inventory',
        'packed': False, 'source_or_application_modified': False}
    write_new(args.report, result)
    return result


def main():
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    seal = sub.add_parser('seal')
    seal.add_argument('--runs-stopped', action='store_true', required=True)
    seal.add_argument('--freeze-note', required=True)
    seal.add_argument('--base-selection', type=Path, default=HOME_ROOT / 'publication-prep/raw-selection.json')
    seal.add_argument('--archive-relocations', type=Path, default=HOME_ROOT / 'final-evidence/retained-archive-relocations.json')
    seal.add_argument('--output-dir', type=Path, required=True)
    seal.add_argument('--extra-root', nargs=2, action='append', default=[], metavar=('SOURCE', 'VIRTUAL_PREFIX'))
    seal.add_argument('--exclude-path', action='append', default=[])
    seal.add_argument('--require-path', action='append', default=[])
    check = sub.add_parser('check-layout')
    check.add_argument('--selection', type=Path, required=True)
    check.add_argument('--inventory', type=Path, required=True)
    check.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    report = SelectionBuilder(args).seal() if args.action == 'seal' else check_layout(args)
    omit = {'coverage_groups', 'top_20_logical_files', 'explicit_exclusions'}
    print(json.dumps({k: v for k, v in report.items() if k not in omit}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
