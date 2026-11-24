#!/usr/bin/env python3
"""Build an exact-parent publication overlay from applied, sealed metadata.

This script writes new manifests only. It never edits the application, applies
metadata, copies archive payloads, invokes a guard, uploads a blob, or changes a
Git ref. A final guard manifest is emitted only when every changed Git blob is
in the authenticated parent or has an explicit successful returned-SHA receipt.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tempfile
import time


BASE = 'a3360a525353b00891a6d2c6f08073fb36c01880'
BASE_TREE = 'de5665ebc16cbc42d8743e332090d5cff3b0536a'
APPLICATION = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'
PREFIX = 'evidence/progress20/'
CONTROL = 'docs/development/development_control.json'
R2 = 'app/imaginery/_r2_filter_linux.so'
TASKS = {'P1-QUALIFY-01', 'INK-SOURCE-01', 'P2-CLOTH-SURFACE-01',
         'P2-CLOTH-NORMAL-01', 'RENDER-CPU-REPLAY-01', 'P2-PORTRAIT-SURFACE-01'}
MUTABLE_METADATA = {
    'README.md', 'REPOSITORY_VERSION.json', 'docs/development/MASTER_GOAL.md',
    CONTROL, 'docs/development/execution_index.json',
    *('docs/development/' + name + '_work_index.json' for name in
      ('ink_surface', 'cloth_surface', 'cloth_normal', 'cpu_render_replay', 'portrait_surface', 'portrait_hair')),
}
DEFAULT_INPUTS = Path(__file__).with_name('builder-inputs.json')
DEFAULT_RECEIPT_DIRS = (
    '/home/agent/imaginery-5e2d/upload-receipts',
    '/workspace/library-files/imaginery-task-96bb/uploads',
)
DEFAULT_STAGE = '/workspace/library-files/imaginery-task-5e2d/final-exact-base-guard-stage'
GIT_ENV = dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', PYTHONDONTWRITEBYTECODE='1')


def need(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(value):
    need(isinstance(value, str) and value, 'Empty repository path')
    path = PurePosixPath(value)
    need(not path.is_absolute() and str(path) == value and
         all(part not in ('.', '..', '.git') for part in path.parts) and
         not any(c in value for c in '\\*?[]\x00\n\r\t'), 'Unsafe repository path: ' + value)
    return value


def unique_pairs(items):
    result = {}
    for key, value in items:
        need(key not in result, 'Duplicate JSON key: ' + key)
        result[key] = value
    return result


def read_json(path):
    return json.loads(Path(path).read_text(), object_pairs_hook=unique_pairs)


def digest_object(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def stat_identity(value):
    return (value.st_dev, value.st_ino, value.st_size, value.st_mode, value.st_mtime_ns, value.st_ctime_ns)


class Sources:
    def __init__(self):
        self.cache = {}

    def identities(self, value):
        path = Path(value).resolve(strict=True)
        before = path.stat()
        need(stat.S_ISREG(before.st_mode), 'Input must resolve to a regular file: ' + str(value))
        if path in self.cache:
            previous, measured = self.cache[path]
            need(previous == stat_identity(before), 'Previously read input changed: ' + str(path))
            return dict(measured)
        h256 = hashlib.sha256()
        hgit = hashlib.sha1(('blob ' + str(before.st_size) + '\0').encode())
        size = 0
        with path.open('rb') as stream:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                h256.update(chunk)
                hgit.update(chunk)
        need(size == before.st_size and stat_identity(path.stat()) == stat_identity(before),
             'Input changed while hashing: ' + str(path))
        measured = {'bytes': size, 'sha256': h256.hexdigest(), 'git_blob_sha': hgit.hexdigest(),
                    'local_mode': stat.S_IMODE(before.st_mode)}
        self.cache[path] = (stat_identity(before), measured)
        return dict(measured)

    def verify(self, path, expected):
        measured = self.identities(path)
        for key in ('bytes', 'sha256', 'git_blob_sha'):
            if key in expected:
                need(measured[key] == expected[key], 'Source ' + key + ' differs: ' + str(path))
        return measured

    def final_stability_check(self):
        for path, (observed, _) in self.cache.items():
            need(stat_identity(path.stat()) == observed, 'Source changed before manifest completion: ' + str(path))


def tree_identity(rows):
    """Derive a Git tree solely from complete path/mode/blob identities."""
    root = {}
    for path, pair in sorted(rows.items()):
        parts = canonical(path).split('/')
        node = root
        for name in parts[:-1]:
            child = node.setdefault(name, {})
            need(isinstance(child, dict), 'File/directory collision: ' + path)
            node = child
        need(parts[-1] not in node, 'Duplicate or colliding tree entry: ' + path)
        mode, sha = pair
        need(mode in ('100644', '100755') and re.fullmatch('[0-9a-f]{40}', sha), 'Invalid blob entry: ' + path)
        node[parts[-1]] = (mode, sha)
    directories = {}

    def descend(node, prefix):
        chunks = []
        for name, value in sorted(node.items(), key=lambda item: item[0].encode() + (b'/' if isinstance(item[1], dict) else b'')):
            if isinstance(value, dict):
                mode, sha = '40000', descend(value, prefix + name + '/')
            else:
                mode, sha = value
            chunks.append(mode.encode() + b' ' + name.encode() + b'\0' + bytes.fromhex(sha))
        body = b''.join(chunks)
        sha = hashlib.sha1(('tree ' + str(len(body)) + '\0').encode() + body).hexdigest()
        directories[prefix.rstrip('/')] = sha
        return sha

    return descend(root, ''), directories


def indexed_rows(rows, name):
    result = {}
    for row in rows:
        path = canonical(row['path'])
        need(path not in result, 'Duplicate ' + name + ' path: ' + path)
        result[path] = row
    return result


def load_helper(path):
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location('unchanged_sparse_guard_preparation', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def mount_for(path):
    path = Path(path).resolve()
    matches = []
    for line in Path('/proc/mounts').read_text().splitlines():
        fields = line.split()
        mount = Path(fields[1].replace('\\040', ' '))
        if path == mount or path.is_relative_to(mount):
            matches.append((len(mount.parts), {'mount': str(mount), 'filesystem': fields[2], 'device_name': fields[0]}))
    need(matches, 'Cannot identify filesystem: ' + str(path))
    return max(matches, key=lambda item: item[0])[1]


def stage_device(stage):
    anchor = Path(stage)
    while not anchor.exists():
        anchor = anchor.parent
    info = mount_for(anchor)
    need(info['filesystem'] not in ('tmpfs', 'ramfs'), 'Guard staging must be on disk: ' + str(stage))
    return anchor.stat().st_dev, info


def returned_receipt(row):
    expected = row.get('git_blob_sha')
    need(isinstance(expected, str) and re.fullmatch('[0-9a-f]{40}', expected), 'Receipt has invalid Git SHA')
    result = row.get('result', {})
    returned = [value for value in (row.get('uploaded_sha'), row.get('returned_sha'),
                result.get('structuredContent', {}).get('sha')) if value is not None]
    if not returned:
        return None
    need(all(value == expected for value in returned), 'Returned upload SHA differs from expected blob: ' + expected)
    need(row.get('verified') is not False and row.get('isError') is not True and result.get('isError') is not True,
         'An explicitly failed upload receipt cannot prove a blob: ' + expected)
    size = row.get('bytes', row.get('size'))
    need(type(size) is int and size >= 0, 'Successful receipt lacks exact byte size: ' + expected)
    sha256 = row.get('sha256')
    need(sha256 is None or re.fullmatch('[0-9a-f]{64}', sha256), 'Invalid receipt SHA256')
    return {'git_blob_sha': expected, 'bytes': size, 'sha256': sha256, 'returned_sha': expected}


def receipt_rows(document):
    if isinstance(document, list):
        yield from document
    elif isinstance(document, dict) and isinstance(document.get('blobs'), list):
        for blob in document['blobs']:
            yield from blob['receipts']
    elif isinstance(document, dict) and 'git_blob_sha' in document:
        yield document
    else:
        raise ValueError('Unsupported upload-receipt schema')


def collect_receipts(paths, sources):
    result, history, files = {}, [], []
    for value in sorted({str(Path(p).resolve()) for p in paths}):
        measured = sources.identities(value)
        record = {'path': value, **{k: measured[k] for k in ('bytes', 'sha256')}}
        files.append(record)
        for index, row in enumerate(receipt_rows(read_json(value))):
            returned = returned_receipt(row)
            origin = {'file': record, 'row_index': index}
            if returned is None:
                history.append({'git_blob_sha': row['git_blob_sha'], 'origin': origin,
                                'status': 'retained_history_not_accepted_as_returned_sha_receipt'})
                continue
            result.setdefault(returned['git_blob_sha'], []).append({**returned, 'origin': origin})
    return result, history, files


def write_json(root, name, data):
    path = root / name
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode()
    with path.open('xb') as stream:
        stream.write(payload)
    return {'path': str(path), 'bytes': len(payload), 'sha256': hashlib.sha256(payload).hexdigest()}


def build(args):
    sources = Sources()
    config_path = Path(args.inputs).resolve(strict=True)
    config_record = sources.identities(config_path)
    config = read_json(config_path)
    need(config['schema'] == 'imaginery.progress20-overlay-builder-inputs.v1', 'Wrong builder inputs schema')
    need((config['base_commit'], config['base_tree'], config['application_hash']) == (BASE, BASE_TREE, APPLICATION),
         'Builder inputs have another publication basis')
    pins = config['pins']
    for entry in pins.values():
        sources.verify(entry['path'], entry)
    parent = read_json(pins['parent_tree']['path'])
    commit = read_json(pins['parent_commit']['path'])
    need(parent.get('truncated') is False and parent['sha'] == BASE_TREE, 'Incomplete or different parent tree')
    need(commit['sha'] == BASE and commit['tree']['sha'] == BASE_TREE, 'Parent commit/tree binding differs')
    need(all(row['type'] in ('tree', 'blob') for row in parent['tree']), 'Unsupported parent object type')
    parent_blobs = indexed_rows([row for row in parent['tree'] if row['type'] == 'blob'], 'parent')
    need(len(parent_blobs) == 7352, 'Expected all 7,352 parent blob paths')
    base_rows = {path: (row['mode'], row['sha']) for path, row in parent_blobs.items()}
    measured_parent, directories = tree_identity(base_rows)
    need(measured_parent == BASE_TREE, 'Complete parent tree does not reconstruct its Git identity')
    for row in parent['tree']:
        if row['type'] == 'tree':
            need(row['mode'] == '040000' and directories.get(row['path']) == row['sha'], 'Parent subtree identity differs: ' + row['path'])
    inventory = read_json(pins['overlay_inventory']['path'])
    old = read_json(pins['old_closure']['path'])
    basis = read_json(pins['final_code_basis']['path'])
    for document in (inventory, old):
        need((document['parent_commit'], document['parent_tree']) == (BASE, BASE_TREE), 'Inherited overlay has another parent')
    need(inventory['application_hash'] == APPLICATION and not inventory['inferred_deletions'], 'Invalid frozen overlay basis')
    need(len(inventory['code_deltas']) == 31 and len(old['rows']) == 719 and old['all_source_bytes_reverified'] is True,
         'Original frozen code/closure counts differ')
    preserve = inventory['not_present_in_sparse_copy']
    need(len(preserve) == len(set(preserve)) == 132 and all(p in base_rows for p in preserve), 'Sparse parent preservation set differs')
    need(basis['implementation_hash'] == APPLICATION and
         digest_object([(row['label'], row['sha256']) for row in basis['implementation_files']]) == APPLICATION,
         'Final implementation manifest digest differs')

    apply_path = Path(args.apply_report).resolve(strict=True)
    apply_identity = sources.identities(apply_path)
    applied = read_json(apply_path)
    need(applied.get('schema') == 'imaginery.progress20-metadata-plan.v1' and applied.get('applied') is True,
         'Final applied metadata report is required; an unexecuted plan cannot stand in for it')
    need(applied['base_commit'] == BASE and applied['implementation_hash'] == APPLICATION,
         'Applied metadata report has another source basis')
    need(applied.get('no_application_changes') is True and applied.get('historical_evidence_rewritten') is False,
         'Applied metadata changed an unauthorized scope')
    need(set(applied['completed_tasks']) == TASKS and applied['selected_next'] == 'P2-PORTRAIT-HAIR-01', 'Final task selection differs')
    need(applied.get('full_P1_complete') is True and applied.get('full_P2_complete') is False and
         applied.get('product_accepted') is False, 'Final bounded claims differ')
    repo = Path(applied['repo_root']).resolve(strict=True)
    publication = Path(applied['publication_root']).resolve(strict=True)
    stage = Path(args.stage).absolute()
    output = Path(args.output_dir).absolute()
    need(stage.resolve() == stage and output.resolve() == output, 'Output/stage paths may not cross a symlink')
    need(not stage.exists() and not output.exists(), 'Output and proposed stage must be fresh paths')
    need(not output.is_relative_to(repo) and not stage.is_relative_to(repo) and
         not output.is_relative_to(publication) and not stage.is_relative_to(publication), 'Do not write inside frozen/apply roots')
    need(not output.is_relative_to(stage) and not stage.is_relative_to(output), 'Report and stage must be separate directories')
    device, disk = stage_device(stage)
    stage_device(output)
    helper = load_helper(pins['guard_helper']['path'])
    generated = indexed_rows(applied['generated_files'], 'generated metadata')
    origins = indexed_rows(applied['direct_input_origins'], 'direct input')
    immutable = indexed_rows(applied['immutable_guard_input_origins'], 'immutable guard input')
    need(len(immutable) == 20 and len(origins) == applied['input_count'], 'Apply-report input membership/count differs')
    need(sum(row['bytes'] for row in origins.values()) == applied['input_bytes'], 'Apply-report input byte sum differs')
    need(set(generated).isdisjoint(origins), 'A generated output is also an input')
    need(all(path in MUTABLE_METADATA or path.startswith(PREFIX) for path in generated), 'Out-of-scope generated metadata')

    selected, source_rows, roles = {}, {}, {}
    old_paths = set()
    code_paths = set()

    def local_row(path, local_path, expected, fallback_mode=None):
        path = canonical(path)
        measured = sources.verify(local_path, expected)
        mode = base_rows[path][0] if path in base_rows else fallback_mode or expected.get('mode') or '100644'
        need(mode in ('100644', '100755'), 'Unsupported final mode: ' + path)
        return {'path': path, 'local_path': str(Path(local_path).resolve()), 'mode': mode,
                **{key: measured[key] for key in ('bytes', 'sha256', 'git_blob_sha')}}

    def add(row, role, *, allow_new=True):
        path = row['path']
        if path in selected:
            previous = selected[path]
            need(all(row[k] == previous[k] for k in ('mode', 'bytes', 'sha256', 'git_blob_sha')),
                 'Two publication sources disagree: ' + path)
        elif allow_new:
            selected[path] = row
        else:
            need(base_rows.get(path) == (row['mode'], row['git_blob_sha']), 'Input would add an undeclared code/source change: ' + path)
        source_rows[path] = row
        roles.setdefault(path, []).append(role)

    for expected in old['rows']:
        path = canonical(expected['path'])
        need(path.startswith('evidence/cloth-surface-v051/'), 'Unexpected historical closure namespace')
        need(path not in old_paths, 'Duplicate retained closure path: ' + path)
        old_paths.add(path)
        add(local_row(path, expected['local_path'], expected), 'retained_old_closure')
    for expected in inventory['code_deltas']:
        path = canonical(expected['path'])
        need(path not in old_paths, 'Code overlaps historical evidence')
        code_paths.add(path)
        add(local_row(path, expected['local_path'], expected), 'frozen_code_delta')
    superseded_metadata = []
    for expected in inventory['metadata_deltas_pending_root_finalization']:
        if expected['path'] in generated:
            superseded_metadata.append(expected)
        else:
            add(local_row(expected['path'], expected['local_path'], expected), 'frozen_documentation_delta')
    for path, expected in generated.items():
        need(path not in old_paths and path not in code_paths, 'Generated metadata overlaps preserved evidence or frozen code: ' + path)
        add(local_row(path, publication / path, expected), 'applied_final_metadata')
    for label, mapping in (('direct_input', origins), ('immutable_guard_input', immutable)):
        for path, expected in mapping.items():
            row = local_row(path, expected['materialized_source'], expected)
            add(row, label, allow_new=path.startswith(PREFIX))
    target_rows = dict(base_rows)
    target_rows.update({path: (row['mode'], row['git_blob_sha']) for path, row in selected.items()})
    overlay = {path: row for path, row in selected.items() if base_rows.get(path) != (row['mode'], row['git_blob_sha'])}
    need(not set(preserve).intersection(overlay), 'An absent parent path would be changed')
    need(base_rows[R2] == target_rows[R2] and target_rows[R2][0] == '100755', 'Original R2 blob or executable mode would change')
    for path, pair in base_rows.items():
        need(path in target_rows and target_rows[path][0] == pair[0], 'Parent path or original mode was lost: ' + path)
    for expected in old['rows']:
        need(target_rows[expected['path']][1] == expected['git_blob_sha'], 'Historical closure bytes would be overridden')
    for expected in basis['implementation_files']:
        row = local_row(expected['path'], repo / expected['path'], expected)
        need(target_rows.get(row['path']) == (row['mode'], row['git_blob_sha']), 'Final target differs from frozen application: ' + row['path'])
        source_rows.setdefault(row['path'], row)

    need(CONTROL in generated, 'Final control is missing from applied metadata')
    control = read_json(source_rows[CONTROL]['local_path'])
    need(control['implementation_hash'] == APPLICATION, 'Final control is not on the frozen application')
    evidence = {row['id']: row for row in control['evidence']}
    for expected in config['immutable_evidence']:
        need(evidence.get(expected['id']) == expected, 'Input-based P1 audit or guard evidence was modified')
    expected_immutable = set()
    for item in config['immutable_evidence']:
        expected_immutable.add(item['path'])
        expected_immutable.update(row['path'] for row in item['inputs'])
    need(set(immutable) == expected_immutable, 'Immutable guard origins differ from the original two proofs')
    required = helper.required_paths(control, base_rows)
    attribute_path = 'preflight/sources/RTXPT-Assets/.gitattributes'
    materialize = {}
    for path in required:
        if path in source_rows:
            row = source_rows[path]
        else:
            source = pins['missing_parent_attributes']['path'] if path == attribute_path else repo / path
            row = local_row(path, source, {})
        need(target_rows.get(path) == (row['mode'], row['git_blob_sha']), 'Direct guard file differs from target: ' + path)
        materialize[path] = row
    parent_rules = sorted(path for path in base_rows if PurePosixPath(path).name in ('.gitignore', '.gitattributes'))
    need(len(parent_rules) == 4 and set(parent_rules) <= materialize.keys(), 'All four parent Git rule files must be direct')
    need(set(immutable) <= materialize.keys(), 'An immutable guard input would remain unavailable')

    archive_parts = set()
    archive_indices = set()
    for item in control['evidence']:
        if item['basis_kind'] != 'application':
            continue
        wrapper = read_json(materialize[item['path']]['local_path'])
        index_path = wrapper['complete_raw_archive']['index']['path']
        archive_indices.add(index_path)
        index = read_json(materialize[index_path]['local_path'])
        need(index['schema'] == 'imaginery.multipart-zip.v1', 'Unexpected final archive format')
        for part in index['parts']:
            path = canonical(str(PurePosixPath(index_path).parent / part['name']))
            row = materialize[path]
            need(row['bytes'] == part['size'] and row['sha256'] == part['sha256'], 'Final archive part differs: ' + path)
            source = Path(row['local_path'])
            mode = 0o755 if row['mode'] == '100755' else 0o644
            need(source.stat().st_dev == device and stat.S_IMODE(source.stat().st_mode) == mode,
                 'Final archive part must be hardlinkable onto the proposed disk stage: ' + path)
            archive_parts.add(path)
    need(len(archive_indices) == 1 and archive_parts, 'Current wrappers must share the sealed final archive')

    receipt_paths = [pins['recorded_upload_ledgers']['path'], *args.receipt_ledger]
    for directory in (*DEFAULT_RECEIPT_DIRS, *args.receipt_dir):
        path = Path(directory)
        if path.is_dir():
            receipt_paths.extend(path.glob('*.json'))
    receipts, weaker_history, receipt_files = collect_receipts(receipt_paths, sources)
    parent_by_blob = {}
    for path, (_, sha) in base_rows.items():
        parent_by_blob.setdefault(sha, []).append(path)
    coverage, pending = [], {}
    for path, row in sorted(overlay.items()):
        sha = row['git_blob_sha']
        if sha in parent_by_blob:
            coverage.append({'path': path, 'git_blob_sha': sha, 'status': 'authenticated_parent_object',
                             'parent_paths': parent_by_blob[sha]})
        elif sha in receipts:
            for receipt in receipts[sha]:
                need(receipt['bytes'] == row['bytes'] and
                     (receipt['sha256'] is None or receipt['sha256'] == row['sha256']),
                     'Successful upload receipt disagrees with measured source: ' + path)
            coverage.append({'path': path, 'git_blob_sha': sha, 'status': 'explicit_returned_sha_receipt', 'receipts': receipts[sha]})
        else:
            entry = pending.setdefault(sha, {**row, 'all_repository_paths': []})
            entry['all_repository_paths'].append(path)
            coverage.append({'path': path, 'git_blob_sha': sha, 'status': 'pending_explicit_upload_receipt'})

    target_sha, _ = tree_identity(target_rows)
    copy_bytes = 0
    hardlink_bytes = 0
    for row in materialize.values():
        source = Path(row['local_path'])
        mode = 0o755 if row['mode'] == '100755' else 0o644
        if row['bytes'] >= 1 and source.stat().st_dev == device and stat.S_IMODE(source.stat().st_mode) == mode:
            hardlink_bytes += row['bytes']
        else:
            copy_bytes += row['bytes']
    need(copy_bytes <= args.copy_budget_bytes, 'Proposed sparse stage exceeds the bounded copy budget')
    sources.final_stability_check()
    output.mkdir(parents=True)
    provenance = {'builder_inputs': {'path': str(config_path), **{k: config_record[k] for k in ('bytes', 'sha256')}},
        'apply_report': {'path': str(apply_path), **{k: apply_identity[k] for k in ('bytes', 'sha256')}}, 'pinned_inputs': pins}
    manifest = {'schema': 'imaginery.progress20-publication-guard-manifest.v1', 'base_commit': BASE,
        'parent_tree': BASE_TREE, 'implementation_hash': APPLICATION, 'expected_target_tree': target_sha,
        'intended_disk_stage': str(stage), 'overlay': [overlay[p] for p in sorted(overlay)],
        'materialize': [materialize[p] for p in sorted(materialize)],
        'preserve_absent_paths': sorted(preserve), 'deletions': [], 'provenance': provenance}
    reports = {}
    reports['overlay'] = write_json(output, 'overlay.json', {'base_commit': BASE, 'base_tree': BASE_TREE,
        'expected_target_tree': target_sha, 'entries': manifest['overlay'], 'deletions': []})
    reports['upload_queue'] = write_json(output, 'pending-upload-queue.json', list(pending.values()))
    reports['upload_coverage'] = write_json(output, 'upload-coverage.json', {'all_changed_blobs_proved': not pending,
        'strict_returned_sha_gate': True, 'rows': coverage, 'receipt_files': receipt_files,
        'weaker_ledger_history_not_used_as_upload_proof': weaker_history})
    audit = {'schema': 'imaginery.progress20-overlay-build-audit.v1', 'recorded_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'base_commit': BASE, 'base_tree_reconstructed': measured_parent, 'expected_target_tree': target_sha,
        'application_hash': APPLICATION, 'parent_blob_paths': len(base_rows), 'target_blob_paths': len(target_rows),
        'overlay_paths': len(overlay), 'old_closure_paths_preserved': len(old_paths),
        'old_closure_paths_index_only': len(old_paths - materialize.keys()),
        'old_closure_paths_required_direct': sorted(old_paths & materialize.keys()),
        'frozen_code_deltas': len(code_paths), 'superseded_frozen_metadata': superseded_metadata,
        'preserved_absent_parent_paths': sorted(preserve), 'preserved_absent_count': len(preserve),
        'original_R2_mode': target_rows[R2][0], 'original_R2_git_blob_sha': target_rows[R2][1],
        'immutable_guard_origins': [immutable[p] for p in sorted(immutable)], 'parent_git_rule_paths': parent_rules,
        'all_parent_paths_and_modes_preserved': True, 'no_sparse_deletions_inferred': True,
        'all_final_implementation_files_match_frozen_basis': True, 'all_measured_sources_still_unchanged': True,
        'all_final_metadata_bytes_match_applied_report': True, 'all_required_guard_files_resolved': True,
        'all_changed_blobs_proved': not pending, 'pending_upload_blob_count': len(pending),
        'pending_upload_bytes': sum(row['bytes'] for row in pending.values()),
        'materialize_files': len(materialize), 'materialize_copy_bytes_estimate': copy_bytes,
        'materialize_hardlink_bytes_estimate': hardlink_bytes, 'final_archive_parts_hardlinkable': len(archive_parts),
        'intended_stage': str(stage), 'stage_filesystem': disk, 'provenance': provenance,
        'guard_or_tests_executed': False, 'remote_mutations': False, 'application_or_metadata_written': False,
        'ready_for_guard_stage': not pending, 'publication_ready': False,
        'pending_owner_gates': ['Run the unchanged exact-base guard on the emitted stage.',
                               'Recheck the live remote parent before any commit or expected-SHA ref update.'],
        'reports': reports}
    if not pending:
        reports['guard_manifest'] = write_json(output, 'guard-manifest.json', manifest)
        reports['guard_invocation'] = write_json(output, 'guard-invocation.json', {
            'execute_now': False, 'argv': [sys.executable, pins['guard_helper']['path'], '--base-repo', str(repo),
                '--parent-tree-json', pins['parent_tree']['path'], '--manifest', reports['guard_manifest']['path'],
                '--stage', str(stage), '--report', str(output / 'actual-guard-report.json'), '--large-files', 'auto',
                '--link-threshold-bytes', '1', '--copy-budget-bytes', str(args.copy_budget_bytes), '--run-guard'],
            'expected_target_tree': target_sha, 'guard_acceptance_logic_modified': False})
    audit_record = write_json(output, 'build-audit.json', audit)
    print(json.dumps({'audit': audit_record, 'overlay_paths': len(overlay), 'expected_target_tree': target_sha,
        'pending_upload_blob_count': len(pending), 'ready_for_guard_stage': not pending,
        'guard_manifest': reports.get('guard_manifest')}))
    return 0 if not pending else 2


def self_test(args):
    """Small independent Git and rejection fixtures, never a product proof."""
    config = read_json(args.inputs)
    sources = Sources()
    parent_pin = config['pins']['parent_tree']
    sources.verify(parent_pin['path'], parent_pin)
    parent = read_json(parent_pin['path'])
    rows = {r['path']: (r['mode'], r['sha']) for r in parent['tree'] if r['type'] == 'blob'}
    real_parent, _ = tree_identity(rows)
    need(real_parent == BASE_TREE and len(rows) == 7352, 'Actual retained parent reconstruction failed')
    output = Path(args.output_dir).resolve()
    need(not output.exists(), 'Fixture report directory must be fresh')
    stage_device(output)
    output.mkdir(parents=True)
    checks = {'actual_7352_blob_parent_tree_reconstructed': True}
    with tempfile.TemporaryDirectory(prefix='overlay-builder-fixture-', dir=output) as directory:
        root = Path(directory)
        subprocess.run(['git', 'init', '--quiet', str(root)], env=GIT_ENV, check=True)
        files = {'alpha': b'fixture alpha\n', 'foo.txt': b'binary\x00fixture\xff', 'foo/child': b'child\n',
                 'nested/exec.sh': b'#!/bin/sh\nexit 0\n'}
        fixture_rows = {}
        for path, payload in files.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
            mode = '100755' if path.endswith('.sh') else '100644'
            target.chmod(0o755 if mode == '100755' else 0o644)
            measured = sources.identities(target)
            fixture_rows[path] = (mode, measured['git_blob_sha'])
            git_sha = subprocess.run(['git', '-C', str(root), 'hash-object', '--no-filters', '--', path],
                                     env=GIT_ENV, capture_output=True, text=True, check=True).stdout.strip()
            need(git_sha == measured['git_blob_sha'], 'Independent Git blob fixture differs')
        subprocess.run(['git', '-C', str(root), 'add', '--', '.'], env=GIT_ENV, check=True)
        git_tree = subprocess.run(['git', '-C', str(root), 'write-tree'], env=GIT_ENV, capture_output=True,
                                  text=True, check=True).stdout.strip()
        need(tree_identity(fixture_rows)[0] == git_tree, 'Independent Git tree fixture differs')
        checks['blob_sha_matches_real_git_for_text_and_binary'] = True
        checks['nested_tree_sorting_and_executable_mode_match_real_git'] = True
    for name, call in [
        ('path_escape_rejected', lambda: canonical('../escape')),
        ('tree_file_directory_collision_rejected', lambda: tree_identity({'a': ('100644', 'a'*40), 'a/b': ('100644', 'b'*40)})),
        ('mismatched_returned_sha_rejected', lambda: returned_receipt({'git_blob_sha':'a'*40, 'returned_sha':'b'*40, 'bytes':1})),
        ('failed_receipt_rejected', lambda: returned_receipt({'git_blob_sha':'a'*40, 'returned_sha':'a'*40, 'bytes':1, 'verified':False})),
    ]:
        try:
            call()
        except ValueError:
            checks[name] = True
        else:
            raise AssertionError(name)
    need(returned_receipt({'git_blob_sha':'a'*40, 'bytes':1, 'source':'root_verified_old_closure_upload'}) is None,
         'Historical attestation incorrectly passed strict returned-SHA gate')
    checks['legacy_attestation_does_not_close_returned_sha_gate'] = True
    need(returned_receipt({'git_blob_sha':'a'*40, 'bytes':1,
                          'result': {'isError':False, 'structuredContent': {'sha':'a'*40}}})['returned_sha'] == 'a'*40,
         'Explicit tool return was not recognized')
    checks['explicit_tool_structured_return_accepted'] = True
    receipt_paths = [config['pins']['recorded_upload_ledgers']['path']]
    for directory in DEFAULT_RECEIPT_DIRS:
        receipt_paths.extend(Path(directory).glob('*.json'))
    receipts, history, _ = collect_receipts(receipt_paths, Sources())
    old = read_json(config['pins']['old_closure']['path'])['rows']
    available = {sha for _, sha in rows.values()} | receipts.keys()
    need(all(row['git_blob_sha'] in available for row in old), 'An old closure path still lacks a parent object or explicit receipt')
    checks['all_719_old_paths_have_parent_or_explicit_returned_sha_receipt'] = True
    need(rows[R2][0] == '100755', 'Actual parent R2 mode differs')
    checks['actual_parent_R2_executable_mode_retained'] = True
    result = {'schema': 'imaginery.overlay-builder-lightweight-fixtures.v1', 'passed': True, 'checks': checks,
        'real_parent_tree': real_parent, 'old_paths_examined': len(old), 'legacy_records_retained_but_not_counted': len(history),
        'native_or_export_started': False, 'application_tests_run': False, 'final_apply_report_supplied': False,
        'final_guard_manifest_created': False, 'remote_mutations': False,
        'scope': 'Only lightweight Git/hash/path/receipt fixtures and retained metadata were inspected; no final proof was fabricated.'}
    record = write_json(output, 'fixture-result.json', result)
    print(json.dumps({'passed': True, 'checks': len(checks), 'report': record}))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', default=str(DEFAULT_INPUTS))
    parser.add_argument('--apply-report', help='Future actual applied metadata report; required except for --self-test')
    parser.add_argument('--output-dir', required=True, help='Fresh disk directory for manifests only')
    parser.add_argument('--stage', default=DEFAULT_STAGE, help='Fresh future disk stage; this script does not create it')
    parser.add_argument('--receipt-dir', action='append', default=[])
    parser.add_argument('--receipt-ledger', action='append', default=[])
    parser.add_argument('--copy-budget-bytes', type=int, default=128 * 1024 * 1024)
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    try:
        need(args.copy_budget_bytes >= 0, 'Invalid copy budget')
        need(args.self_test or args.apply_report, 'Final --apply-report is explicitly pending')
        return self_test(args) if args.self_test else build(args)
    except Exception as error:
        print(json.dumps({'passed': False, 'error': str(error), 'remote_mutations': False}), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
