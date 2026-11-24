#!/usr/bin/env python3
"""Read-only source/remote comparison and explicit raw-evidence selection."""
from pathlib import Path
import hashlib
import json
import os
import stat
import sys
import time

ROOT = Path('/home/agent/imaginery-5e2d/repo')
OUT = Path('/home/agent/imaginery-5e2d/publication-prep')
OLD_PREP = Path('/workspace/library-files/imaginery-task-565b/publication-prep')
PARENT_META = Path('/workspace/scratch/e8855f2a97a5/publication-base-19/remote-tree.json')
PARENT = 'a3360a525353b00891a6d2c6f08073fb36c01880'
EXPECTED = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'


def save(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def identities(path):
    p = Path(path); before = p.stat(); sha = hashlib.sha256()
    git = hashlib.sha1(b'blob ' + str(before.st_size).encode() + b'\0')
    with p.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            sha.update(chunk); git.update(chunk)
    after = p.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        raise ValueError('Input changed while inventorying: ' + str(p))
    return {'bytes': before.st_size, 'sha256': sha.hexdigest(), 'git_blob_sha': git.hexdigest(),
            'mode': '100755' if before.st_mode & 0o111 else '100644'}


def main():
    OUT.mkdir(parents=True, exist_ok=True); os.environ['IMAGINERY_ROOT'] = str(ROOT)
    sys.path.insert(0, str(ROOT / 'app'))
    from imaginery.provenance import implementation_hash, _native_implementation_files
    actual = implementation_hash(); assert actual == EXPECTED, actual
    metadata = json.loads(PARENT_META.read_text()); assert metadata['truncated'] is False
    parent = {r['path']: r for r in metadata['tree'] if r['type'] == 'blob'}
    parent_shas = {r['sha'] for r in parent.values()}
    candidates = set()
    for prefix in ('app', 'tools', 'tests', 'docs', '.github', 'governance'):
        candidates.update(p for p in (ROOT / prefix).rglob('*') if p.is_file()
                          and '__pycache__' not in p.parts and '.pytest_cache' not in p.parts
                          and p.suffix not in ('.pyc', '.pyo'))
    candidates.update(p for p in ROOT.iterdir() if p.is_file())
    candidates.add(ROOT / 'examples/structured_assets/surface_survey_compass.json')
    rows = []
    for p in sorted(candidates):
        if p.is_symlink():
            raise ValueError('Unexpected source symlink: ' + str(p))
        relative = p.relative_to(ROOT).as_posix(); measured = identities(p); original = parent.get(relative)
        change = ('unchanged' if original['mode'] == measured['mode'] else 'mode_only') if original and original['sha'] == measured['git_blob_sha'] else 'modified' if original else 'added'
        rows.append({'path': relative, 'local_path': str(p), **measured, 'status': change,
                     'upstream_git_blob_sha': original['sha'] if original else None,
                     'upstream_mode': original['mode'] if original else None,
                     'payload_already_in_parent': measured['git_blob_sha'] in parent_shas})
    changed = [r for r in rows if r['status'] in ('modified', 'added')]
    mode_only = [r for r in rows if r['status'] == 'mode_only']
    code = [r for r in changed if r['path'].startswith(('app/', 'tools/', 'tests/', '.github/'))]
    document = [r for r in changed if r not in code]
    selected_prefixes = ('app/', 'tools/', 'tests/', 'docs/', '.github/', 'governance/')
    absent = sorted(path for path in parent if path.startswith(selected_prefixes) and not (ROOT / path).exists())
    overlay = {'schema': 'imaginery.publication-overlay-inventory.v1', 'generated_ns': time.time_ns(),
               'parent_commit': PARENT, 'parent_tree': metadata['sha'], 'parent_metadata': {'path': str(PARENT_META), **identities(PARENT_META)},
               'application_hash': actual, 'candidate_paths': len(rows), 'code_deltas': code, 'metadata_deltas_pending_root_finalization': document,
               'all_present_paths': rows, 'mode_only_differences_not_proposed': mode_only, 'not_present_in_sparse_copy': absent, 'inferred_deletions': [],
               'rule': 'Base overlay on complete upstream parent tree. Sparse absence never denotes deletion.',
               'summary': {'code_deltas': len(code), 'code_delta_bytes': sum(r['bytes'] for r in code),
                           'metadata_deltas': len(document), 'metadata_delta_bytes': sum(r['bytes'] for r in document),
                           'unchanged_present_paths': sum(r['status'] == 'unchanged' for r in rows),
                           'mode_only_differences_not_proposed': len(mode_only), 'absent_paths': len(absent)}}
    save('overlay-inventory.json', overlay)

    old_path = Path('/workspace/scratch/a1067d3f27f4/normal-publication/retained-old-files.json')
    old_rows = json.loads(old_path.read_text()); unique = {}
    for row in old_rows:
        measured = identities(row['local_path'])
        assert all(measured[k] == row[k] for k in ('bytes', 'sha256', 'git_blob_sha')), row['path']
        unique.setdefault(row['git_blob_sha'], row)
    receipts = []
    for ledger in (Path('/workspace/scratch/a1067d3f27f4/normal-publication/uploaded-blobs.json'),
                   OLD_PREP / 'uploaded-old-blobs.json'):
        for row in json.loads(ledger.read_text()):
            expected = row['git_blob_sha']; returned = row.get('uploaded_sha') or row.get('result', {}).get('structuredContent', {}).get('sha')
            if returned and returned != expected:
                raise ValueError('Upload receipt does not match local Git SHA')
            receipts.append({**row, 'ledger_path': str(ledger), 'evidence_kind': 'returned_sha' if returned else 'retained_verified_upload_ledger'})
    latest_ledgers = list(Path('/workspace/library-files/imaginery-task-96bb/uploads').glob('*.json'))
    latest_ledgers += list(Path('/home/agent/imaginery-5e2d/upload-receipts').glob('*.json'))
    for ledger in sorted(latest_ledgers):
        row = json.loads(ledger.read_text())
        if 'git_blob_sha' in row and (row.get('uploaded_sha') or row.get('returned_sha')) == row['git_blob_sha']:
            receipts.append({**row, 'ledger_path': str(ledger), 'evidence_kind': 'returned_sha'})
    uploaded = {}
    for row in receipts:
        sha = row['git_blob_sha']
        if sha not in unique:
            continue
        assert row['bytes'] == unique[sha]['bytes']
        uploaded.setdefault(sha, {'git_blob_sha': sha, 'path': unique[sha]['path'], 'bytes': unique[sha]['bytes'], 'receipts': []})['receipts'].append(row)
    queue = [r for sha, r in unique.items() if sha not in parent_shas and sha not in uploaded]
    save('old-closure-verified.json', {'parent_commit': PARENT, 'parent_tree': metadata['sha'],
        'source_inventory': {'path': str(old_path), **identities(old_path)}, 'all_source_bytes_reverified': True,
        'rows': old_rows, 'summary': {'paths': len(old_rows), 'source_bytes': sum(r['bytes'] for r in old_rows),
        'unique_git_blobs': len(unique), 'unique_bytes': sum(r['bytes'] for r in unique.values()),
        'already_in_parent_blobs': sum(sha in parent_shas for sha in unique), 'recorded_uploaded_blobs': len(uploaded),
        'recorded_uploaded_bytes': sum(r['bytes'] for r in uploaded.values()), 'remaining_upload_blobs': len(queue),
        'remaining_upload_bytes': sum(r['bytes'] for r in queue)}})
    save('recorded-upload-ledgers.json', {'remote_existence_requeried': False, 'note': 'Previously returned or verified upload receipts, merged by Git blob SHA. This read-only preparation did not upload or query each remote blob.', 'blobs': sorted(uploaded.values(), key=lambda r: r['path'])})
    save('remaining-old-upload-queue.json', queue)

    selection = {'schema': 'imaginery.evidence-selection.v1', 'status': 'provisional_inventory_reseal_after_all_runs_stop',
                 'application_hash': actual, 'implicit_exclusions': [], 'roots': [], 'files': []}
    def root(source, prefix):
        p = Path(source)
        if p.is_dir():
            selection['roots'].append({'source': str(p), 'prefix': prefix})
    def file(source, virtual):
        p = Path(source)
        if p.is_file():
            measured = identities(p)
            selection['files'].append({'path': virtual, 'source': {'type': 'file', 'path': str(p)},
                                       'size': measured['bytes'], 'sha256': measured['sha256']})
    original = Path('/workspace/library-files/imaginery-task-565b')
    for name in ('cloth-normal-v051', 'portrait-surface-v051', 'cpu-render-replay-v051'):
        root(original / 'repo/evidence' / name, 'evidence/' + name)
    for name in ('cloth-diagnosis', 'retained-a106-proof', 'region-source-reference-probe'):
        root(original / name, 'evidence/cloth-normal-v051/retained-execution/' + name)
    for name in ('audit', 'cloth-audit', 'final-basis', 'region-fix'):
        root(Path('/workspace/library-files/imaginery-task-96bb') / name, 'evidence/cloth-normal-v051/retained-execution/task96bb/' + name)
    for name in ('portrait', 'prerequisites', 'fixture-validation'):
        root(Path('/home/agent/imaginery-5e2d') / name, 'evidence/cloth-normal-v051/final-continuation/' + name)
    for base, virtual in ((original, 'task565b'), (Path('/workspace/library-files/imaginery-task-96bb'), 'task96bb'), (ROOT.parent, 'task5e2d')):
        for p in sorted(base.iterdir()):
            if p.is_file() and p.suffix in ('.py', '.json', '.xml', '.log'):
                file(p, 'evidence/cloth-normal-v051/retained-execution/' + virtual + '/' + p.name)
    # Failed 356-case run's partially generated compass source is retained in
    # addition to its unmodified log/XML/result already inside current evidence.
    root('/workspace/library-files/imaginery-task-96bb/regression-temp/test_actual_compass_original_r0',
         'evidence/cloth-normal-v051/retained-execution/failed-compass-fixture')
    bases = json.loads((OLD_PREP / 'code-bases.json').read_text())
    file(OLD_PREP / 'code-bases.json', 'evidence/cloth-normal-v051/code-bases/retained-bases.json')
    for basis in bases['basis']:
        for row in basis['implementation_files']:
            virtual = 'evidence/cloth-normal-v051/code-bases/' + basis['implementation_hash'] + '/' + row['path']
            if row['byte_source'] == 'local_git_object':
                source = {'type': 'git_blob', 'repo': str(ROOT), 'git_sha': row['git_sha']}
            else:
                source = {'type': 'file', 'path': row['retained_path']}
            selection['files'].append({'path': virtual, 'mode': int(row['mode'], 8) & 0o7777,
                                      'source': source, 'size': row['bytes'], 'sha256': row['sha256']})
    module = ROOT / 'app/imaginery'
    impl = [(p.name, p) for p in sorted(module.glob('*.py'))]
    impl += [(p.name, p) for p in sorted(module.glob('*.cjs'))]
    impl.append(('worker.cjs', ROOT / 'vendor/ink/worker.cjs')); impl += _native_implementation_files(module)
    final_basis = {'implementation_hash': actual, 'implementation_files': []}
    for label, p in impl:
        measured = identities(p); rel = p.relative_to(ROOT).as_posix()
        final_basis['implementation_files'].append({'label': label, 'path': rel, **measured})
        file(p, 'evidence/cloth-normal-v051/code-bases/' + actual + '/' + rel)
    save('final-code-basis.json', final_basis)
    file(OUT / 'final-code-basis.json', 'evidence/cloth-normal-v051/code-bases/final-basis.json')
    save('raw-selection.json', selection)
    control = json.loads((ROOT / 'docs/development/development_control.json').read_text())
    required = {r['path'] for r in control['contracts']}
    for evidence in control['evidence']:
        required.add(evidence['path']); required.update(r['path'] for r in evidence['inputs'])
    direct = []
    old_map = {r['path']: r for r in old_rows}
    changed_map = {r['path']: r for r in changed}
    for path in sorted(required):
        source = ROOT / path
        row = {'path': path, 'kind': 'existing_control_input_not_final_claim'}
        if path in changed_map:
            row['provision'] = 'current overlay file; old receipt identity may require historical snapshot'
        elif path in old_map:
            row['provision'] = 'immutable old-closure direct overlay'
        elif path in parent:
            row['provision'] = 'existing full parent tree'
        elif source.exists():
            row['provision'] = 'local explicit input requires direct overlay'
        else:
            row['provision'] = 'missing; final metadata must reconcile'
        direct.append(row)
    save('guard-direct-input-map.json', {'scope': 'Current inherited control only. Root must recompute the exact set from final wrappers and control.',
        'inputs': direct, 'future_minimum': ['Final control, execution index, version, README and exact source contracts',
        'Current qualification wrappers, actual review JSONs and every explicit wrapper input path',
        'Archive index and all bounded parts, lossless content manifest and restore/verify helper',
        'Direct measured consumer summaries and selected PNGs necessary for review',
        'Every inherited immutable closure path not already in the parent tree']})
    assert implementation_hash() == actual
    print(json.dumps({'overlay': overlay['summary'], 'old_closure': json.loads((OUT / 'old-closure-verified.json').read_text())['summary'],
                      'selection_roots': len(selection['roots']), 'selection_files': len(selection['files']), 'final_basis_files': len(impl)}))


if __name__ == '__main__':
    main()
