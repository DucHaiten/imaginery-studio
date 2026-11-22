"""Retain public surface-domain evidence without publishing workflow signing keys.

The existing exact-byte archive format and restore tool remain authoritative.
This wrapper only narrows inventory selection for history/workflow/receipt.key,
records each omission by path/size/SHA256, and adds a complete roundtrip proof.
It never rewrites source evidence or claims to relocate an active session.
Use estimate while an attempt is live; run roundtrip only after writers stop.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
from pathlib import Path, PurePosixPath
import time
import zipfile
import zlib


REPOSITORY = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = REPOSITORY / 'evidence/surface_domain_v051'
CORE = Path(__file__).with_name('retain_native_diagnosis_evidence.py')
KEY_REASON = ('local workflow HMAC signing material; only path, size and SHA256 are '
              'public; original key remains untouched outside the public archive')
POLICY = {
    'id': 'imaginery.surface-domain-public-retention.v1',
    'excluded_signing_key_suffix': 'history/workflow/receipt.key',
    'receipt_json_rewritten': False,
    'original_keys_modified': False,
    'public_archive_can_reverify_workflow_hmac': False,
    'live_session_relocation_qualified': False,
    'scope': 'Exact stable public evidence bytes; local signing keys and ordinary transient exclusions are enumerated.',
}


def is_receipt_key(relative):
    return PurePosixPath(relative).parts[-3:] == ('history', 'workflow', 'receipt.key')


def check_zip(stream, label, key_hashes, depth=0):
    if depth > 8:
        raise ValueError('Nested archive needs explicit review: ' + label)
    with zipfile.ZipFile(stream) as archive:
        for item in archive.infolist():
            if item.is_dir():
                continue
            name = label + '!' + item.filename
            if PurePosixPath(item.filename).suffix.lower() == '.key':
                raise ValueError('Signing-key-like archive member must be reviewed without rewriting evidence: ' + name)
            if item.file_size == 32 and hashlib.sha256(archive.read(item)).hexdigest() in key_hashes:
                raise ValueError('An archive member duplicates omitted signing material: ' + name)
            if PurePosixPath(item.filename).suffix.lower() in {'.zip', '.npz'}:
                check_zip(io.BytesIO(archive.read(item)), name, key_hashes, depth + 1)


def load_core():
    spec = importlib.util.spec_from_file_location('_surface_domain_retention_core', CORE)
    core = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)
    ordinary_inventory = core.inventory

    def public_inventory(root):
        files, omitted = ordinary_inventory(root)
        keys = [row for row in files if is_receipt_key(row['path'])]
        public = [row for row in files if not is_receipt_key(row['path'])]
        key_hashes = {row['sha256'] for row in keys}
        for row in public:
            if PurePosixPath(row['path']).suffix.lower() == '.key':
                raise ValueError('Unclassified key file needs explicit review: ' + row['path'])
            if row['sha256'] in key_hashes:
                raise ValueError('A public file duplicates omitted signing material: ' + row['path'])
            path = core.safe_path(root, row['path'])
            if zipfile.is_zipfile(path):
                check_zip(path, row['path'], key_hashes)
        omitted += [{**row, 'kind': 'file', 'reason': KEY_REASON} for row in keys]
        return public, sorted(omitted, key=lambda row: row['path'])

    core.inventory = public_inventory
    return core


def record(core, path):
    path = Path(path)
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': core.file_hash(path)}


def outside_root(core, root, path, *, fresh=False):
    path = Path(path).absolute()
    if path.resolve().is_relative_to(root):
        raise ValueError('The proof/output must be outside the retained evidence root')
    core.root_path(path.parent, must_exist=False)
    if path.is_symlink() or (fresh and path.exists()):
        raise ValueError('Refusing an existing or symlink output: ' + str(path))
    return path


def deflated_size(path):
    compressor = zlib.compressobj(6, zlib.DEFLATED, -15)
    count = 0
    with Path(path).open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            count += len(compressor.compress(chunk))
    return count + len(compressor.flush())


def estimate(root):
    core = load_core()
    root = core.root_path(root)
    files, omitted = core.inventory(root)
    unique = {row['sha256']: row for row in files}
    compressed = sum(deflated_size(root / row['path']) for row in unique.values())
    final_files, final_omitted = core.inventory(root)
    return {
        'schema': 'imaginery.surface-domain-retention-estimate.v1',
        'root': str(root), 'policy': POLICY,
        'read_only': True, 'archive_created': False,
        'stable_during_estimate': files == final_files and omitted == final_omitted,
        'retained_files': len(files), 'unique_objects': len(unique),
        'logical_bytes': sum(row['bytes'] for row in files),
        'unique_bytes': sum(row['bytes'] for row in unique.values()),
        'deflated_unique_object_bytes': compressed,
        'archive_estimate_excludes': 'ZIP entry headers, compressed index and end-of-directory records',
        'raw_exr_files': sum(row['path'].lower().endswith('.exr') for row in files),
        'source_zip_files': sum(row['path'].lower().endswith('.zip') for row in files),
        'signing_key_omissions': [row for row in omitted if is_receipt_key(row['path'])],
        'ordinary_omitted_count': sum(not is_receipt_key(row['path']) for row in omitted),
        'scope_counts': {name: sum(row['path'].split('/')[0] == name for row in files)
                         for name in sorted({row['path'].split('/')[0] for row in files})},
    }


def roundtrip(root, destination, proof):
    core = load_core()
    root = core.root_path(root)
    destination = outside_root(core, root, destination, fresh=True)
    proof = outside_root(core, root, proof, fresh=True)
    if proof.is_relative_to(destination):
        raise ValueError('The proof must be outside the restored tree')
    files, omitted = core.inventory(root)
    receipt = {
        'schema': 'imaginery.surface-domain-retention-roundtrip.v1',
        'status': 'running', 'passed': False, 'started_at': time.time(),
        'original_root': str(root), 'destination': str(destination), 'policy': POLICY,
        'helper': record(core, __file__), 'core': record(core, CORE),
        'scope': POLICY['scope'], 'qualification_reexecuted': False,
    }
    def write():
        core.atomic_bytes(proof, core.json_bytes(receipt))
    write()
    try:
        prior_manifest = root / core.MANIFEST_NAME
        if prior_manifest.is_file():
            receipt['previous_manifest'] = {**record(core, prior_manifest),
                                             'contents': json.loads(prior_manifest.read_bytes())}
        receipt['pack'] = core.pack(root)
        manifest_path = root / core.MANIFEST_NAME
        manifest = json.loads(manifest_path.read_bytes())
        receipt['manifest'] = record(core, manifest_path)
        receipt['manifest_contents'] = manifest
        receipt['verify'] = core.verify(manifest_path)
        write()
        receipt['restore'] = core.verify(manifest_path, destination=destination)
        files_after, omitted_after = core.inventory(root)
        compared = []
        for row in files:
            restored = core.safe_path(destination, row['path'])
            actual = record(core, restored)
            compared.append({**row, 'restored_bytes': actual['bytes'],
                             'restored_sha256': actual['sha256'],
                             'passed': row['bytes'] == actual['bytes'] and row['sha256'] == actual['sha256']})
        actual_paths = sorted(p.relative_to(destination).as_posix()
                              for p in destination.rglob('*') if p.is_file())
        key_rows = [row for row in omitted if is_receipt_key(row['path'])]
        checks = {
            'source_inventory_unchanged': files == files_after and omitted == omitted_after,
            'every_retained_file_size_and_hash_matches': all(row['passed'] for row in compared),
            'exact_restored_file_set': actual_paths == sorted(row['path'] for row in files),
            'manifest_file_count_matches': len(files) == manifest['retained_file_count'],
            'all_raw_exr_files_restored': sum(row['path'].lower().endswith('.exr') for row in files)
                                        == receipt['restore']['raw_exr_files'],
            'signing_keys_excluded_from_restore': all(not (destination / row['path']).exists() for row in key_rows),
            'retention_core_unchanged': record(core, CORE) == receipt['core'],
            'retention_helper_unchanged': record(core, __file__) == receipt['helper'],
        }
        receipt.update(status='passed' if all(checks.values()) else 'failed',
                       passed=all(checks.values()), checks=checks, files=compared,
                       omitted=omitted, finished_at=time.time())
        write()
        if not receipt['passed']:
            raise ValueError('Evidence roundtrip failed its recorded checks')
        return {key: receipt[key] for key in ('status', 'passed', 'checks', 'manifest', 'restore')}
    except Exception as exc:
        receipt.update(status='failed', passed=False, finished_at=time.time(),
                       error={'type': type(exc).__name__, 'detail': str(exc)})
        write()
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    inspect = commands.add_parser('estimate', help='Read-only inventory and compressed unique-object estimate')
    inspect.add_argument('--root', type=Path, default=DEFAULT_ROOT)
    inspect.add_argument('--output', type=Path)
    retain = commands.add_parser('roundtrip', help='After writers stop: pack, verify and restore all public evidence')
    retain.add_argument('--root', type=Path, default=DEFAULT_ROOT)
    retain.add_argument('--destination', type=Path, required=True)
    retain.add_argument('--proof', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'estimate':
        value = estimate(args.root)
        if args.output is not None:
            core = load_core()
            output = outside_root(core, core.root_path(args.root), args.output, fresh=True)
            core.atomic_bytes(output, core.json_bytes(value))
    else:
        value = roundtrip(args.root, args.destination, args.proof)
    print(json.dumps(value, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
