"""Record an actual full streaming verification without expanding a second tree."""
from pathlib import Path
import argparse
import hashlib
import importlib.util
import json
import time

HELPER = Path('/home/agent/imaginery-5e2d/publication-prep/stream_evidence.py')
EXPECTED_HELPER = 'd0fe640bd5cbc5fd8fe2c280f95e9215037be01ac113966dcd94f1d59a9b6550'


def record(path):
    path = Path(path).resolve(strict=True)
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'path': str(path), 'sha256': digest, 'bytes': path.stat().st_size}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--index', type=Path, required=True)
    parser.add_argument('--inventory', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    assert not args.output.exists()
    assert args.output.parent.resolve() != args.index.parent.resolve()
    helper_before = record(HELPER)
    assert helper_before['sha256'] == EXPECTED_HELPER
    index_before = record(args.index)
    inventory_before = record(args.inventory)
    spec = importlib.util.spec_from_file_location('final_streaming_evidence_verifier', HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    started = time.monotonic()
    manifest = module.verify(args.index)
    with args.inventory.open() as stream:
        inventory = json.load(stream)
    expected_manifest = module.manifest_from_plan(inventory)
    assert manifest == expected_manifest
    with args.index.open() as stream:
        index = json.load(stream)
    assert hashlib.sha256(module.canonical(manifest)).hexdigest() == index['manifest_sha256']
    assert record(HELPER) == helper_before and record(args.index) == index_before
    assert record(args.inventory) == inventory_before
    files = [row for row in manifest['entries'] if row['type'] == 'file']
    objects = {row['sha256']: row['size'] for row in files}
    result = {
        'schema': 'imaginery.final-multipart-archive-verification.v1',
        'verified': True, 'all_part_bytes_verified': True, 'all_payload_bytes_verified': True,
        'index': index_before, 'inventory': inventory_before,
        'manifest_sha256': index['manifest_sha256'], 'archive_sha256': index['sha256'],
        'archive_bytes': index['size'], 'part_count': len(index['parts']),
        'verified_entries': len(manifest['entries']), 'verified_files': len(files),
        'verified_unique_payloads': len(objects), 'unique_payload_bytes': sum(objects.values()),
        'logical_payload_bytes': sum(row['size'] for row in files),
        'original_manifest_matches_inventory': True,
        'part_sha256_and_git_blob_sha_verified': True,
        'whole_archive_sha256_verified': True,
        'exact_zip_membership_and_every_decompressed_payload_verified': True,
        'full_filesystem_restore_performed': False,
        'verification_scope': 'Unchanged verifier authenticates every part, the whole archive and manifest, strict ZIP member membership, and every complete decompressed payload SHA256 and size. No second full filesystem tree was created.',
        'verifier': helper_before, 'receipt_driver': record(__file__),
        'elapsed_seconds': time.monotonic() - started,
    }
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2, allow_nan=False); stream.write('\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
