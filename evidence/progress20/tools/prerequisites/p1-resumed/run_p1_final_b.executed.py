"""Run the unchanged original P1 contract on an explicitly frozen final build.

One invocation executes one original phase in its own interpreter. The only
probe parameter replaced is its expected implementation identity. This runner
does not create reviews or reinterpret historical qualification results.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid


ROOT = Path('/workspace/library-files/imaginery-task-565b/repo')
OUTPUT_ROOT = ROOT / 'evidence/cloth-normal-v051/current/p1-final-b'
ORIGINAL_PROBES = {
    'tools/qualify_p1_ordinary_room_v051.py': 'f1ca8152d3ee6804137853347294632a0327af86cd02f345b740147000026a07',
    'tools/qualify_room_authoring_v051.py': '8a11309be43944c20d6ece74307e8049ce83ede9a8300b55b9ad765cbaddb4bf',
    'tools/qualify_room_space_v051.py': '55a2770f9b10cd09e1600f30139a0680302e137fb2e592e6341c013e89ccb234',
    'tools/probe_spatial_authoring_v051.py': 'd4db0239327732724d30d25b4df9c51b6087c9fcb89c18e7849979ea7f91b654',
}


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    parser.add_argument('--basis', type=Path, required=True)
    parser.add_argument('--check-basis', action='store_true')
    args, original_arguments = parser.parse_known_args()
    basis_path = args.basis.resolve(strict=True)
    basis_bytes = basis_path.read_bytes()
    basis = json.loads(basis_bytes)
    expected = basis.get('implementation_hash', '')
    if basis.get('schema') != 'imaginery.p1-revalidation-basis.v1' or not re.fullmatch('[0-9a-f]{64}', expected):
        raise ValueError('A new attempt requires an explicitly frozen implementation basis')
    if basis.get('original_probe_hashes') != ORIGINAL_PROBES:
        raise ValueError('The basis must preserve every original probe identity')
    observed = {name: sha(ROOT / name) for name in ORIGINAL_PROBES}
    if observed != ORIGINAL_PROBES:
        raise ValueError('An original qualification probe changed')
    if os.environ.get('IMAGINERY_RENDER_THREADS') != '2':
        raise ValueError('Declare exactly two CPU render threads for this qualification')
    if Path(os.environ.get('IMAGINERY_ROOT', '')).resolve() != ROOT:
        raise ValueError('IMAGINERY_ROOT must select the isolated final repository')
    sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tools')]
    from imaginery.provenance import implementation_hash
    from imaginery.store import atomic_json
    import qualify_p1_ordinary_room_v051 as original

    actual = implementation_hash()
    if actual != expected:
        raise ValueError('Application differs from the frozen final build: ' + actual)
    if args.check_basis:
        if original_arguments:
            raise ValueError('--check-basis does not execute a qualification phase')
        print(json.dumps({'passed': True, 'implementation_hash': actual,
            'original_probe_hashes': observed, 'runner_sha256': sha(__file__),
            'native_execution_performed': False}))
        return
    if not original_arguments or '--output' not in original_arguments:
        raise ValueError('Supply the original phase and --output arguments')
    output = Path(original_arguments[original_arguments.index('--output') + 1]).resolve()
    if not output.is_relative_to(OUTPUT_ROOT):
        raise ValueError('This runner owns only the new current/p1 evidence root')
    os.environ['IMAGINERY_RESOURCE_STATE'] = str(output / 'resources')
    original.EXPECTED_IMPLEMENTATION = expected
    output.mkdir(parents=True, exist_ok=True)
    invocation = uuid.uuid4().hex
    receipt_path = output / ('runner-' + original_arguments[0] + '-' + invocation + '.json')
    receipt = {'schema': 'imaginery.p1-revalidation-invocation.v1',
        'invocation': invocation, 'phase': original_arguments[0],
        'arguments': original_arguments, 'python': sys.executable,
        'process_id': os.getpid(), 'started_ns': time.time_ns(),
        'repository_root': str(ROOT), 'basis_file': str(basis_path),
        'basis_sha256': hashlib.sha256(basis_bytes).hexdigest(),
        'implementation_hash': expected, 'original_probe_hashes': observed,
        'runner_sha256': sha(__file__), 'status': 'running',
        'original_qualification_contract_changed': False,
        'source_recipe': 'task.create procedural room, then ordinary task.run on the current implementation',
        'reviews_automatically_generated': False}
    atomic_json(receipt_path, receipt)
    started = time.monotonic()
    sys.argv = [str(ROOT / 'tools/qualify_p1_ordinary_room_v051.py'), *original_arguments]
    try:
        original.main()
        after = implementation_hash()
        if after != expected or basis_path.read_bytes() != basis_bytes:
            raise ValueError('The frozen application or basis changed during the phase')
        if {name: sha(ROOT / name) for name in ORIGINAL_PROBES} != ORIGINAL_PROBES:
            raise ValueError('An original qualification probe changed during the phase')
        receipt.update(status='completed', implementation_hash_after=after,
            elapsed_seconds=time.monotonic() - started)
    except BaseException as error:
        receipt.update(status='failed', error_type=type(error).__name__, error=str(error),
            elapsed_seconds=time.monotonic() - started)
        raise
    finally:
        atomic_json(receipt_path, receipt)


if __name__ == '__main__':
    main()
