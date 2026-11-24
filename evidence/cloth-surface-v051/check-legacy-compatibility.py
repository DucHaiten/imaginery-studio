"""Compare the published v2 cloth continuation to the retained compatibility path.

Run with PYTHONPATH=app:tools and the declared native dependency environment.
The legacy source is pinned to the module published in progress.19; no network
or other checkout is modified. An isolated temporary project holds all outputs.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import platform
import sys
import tempfile

import numpy as np

from imaginery.authoring_geometry import _read
from imaginery.provenance import implementation_hash
from imaginery.room_authoring import execute_chunk
from imaginery.store import digest, empty_project


PINNED_LEGACY_SHA256 = 'c9e1a82f01c615b70b3de10c1b585c492e353f6235fee0e0548ef6b0312bf2e3'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--legacy-module', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    legacy_path = args.legacy_module.resolve()
    observed = hashlib.sha256(legacy_path.read_bytes()).hexdigest()
    if observed != PINNED_LEGACY_SHA256:
        raise ValueError('Legacy producer bytes differ from published progress.19')
    spec = importlib.util.spec_from_file_location('imaginery._retained_v2_room', legacy_path)
    legacy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(legacy)
    with tempfile.TemporaryDirectory(prefix='imaginery-cloth-v2-') as temporary:
        root = Path(temporary)
        source = empty_project('Legacy closure')
        plan = legacy.build_plan({}, source)
        for chunk in plan['chunks'][:2]:
            source = legacy.execute_chunk(chunk, source, root)['source']
        before = copy.deepcopy(source)
        old = legacy.execute_chunk(plan['chunks'][2], source, root)['source']
        new = execute_chunk(plan['chunks'][2], source, root)['source']
        a = next(e for e in old['entities'] if e['id'] == 'room-curtain')
        b = next(e for e in new['entities'] if e['id'] == 'room-curtain')
        ma, mb = _read(a['geometry'], root), _read(b['geometry'], root)
        channels = {key: bool(np.array_equal(ma[key], mb[key]))
                    for key in ('vertices', 'faces', 'normals', 'uv')}
        results = {'curtain_entity_exact': a == b, 'channels_exact': channels,
                   'cloth_ply_sha256_exact': ma['sha256'] == mb['sha256'],
                   'input_source_unmodified': source == before,
                   'retained_recipe_version': b['params']['room_authoring']['version'],
                   'retained_vertices': len(mb['vertices']), 'retained_triangles': len(mb['faces'])}
        passed = (results['curtain_entity_exact'] and all(channels.values()) and
                  results['cloth_ply_sha256_exact'] and results['input_source_unmodified'] and
                  results['retained_recipe_version'] == 2)
        report = {'schema': 'imaginery.cloth-legacy-compatibility.v1',
            'implementation_hash': implementation_hash(),
            'legacy_publication_commit': 'a3360a525353b00891a6d2c6f08073fb36c01880',
            'legacy_source_path': 'app/imaginery/room_authoring.py',
            'legacy_source_sha256': observed,
            'runner_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'runtime': {'python': sys.version, 'executable': sys.executable,
                        'platform': platform.platform(), 'numpy': np.__version__},
            'recipe_arguments': {}, 'configuration': plan['chunks'][0]['payload']['config'],
            'input_source': source, 'input_source_sha256': digest(source),
            'original_result_source_sha256': digest(old), 'current_result_source_sha256': digest(new),
            'original_curtain_mesh_sha256': ma['sha256'], 'current_curtain_mesh_sha256': mb['sha256'],
            'results': results, 'passed': bool(passed),
            'scope': 'Actual retained v2 curtain continuation only. New separately generated entities can record the current recipe version; no whole-scene byte-equivalence claim.'}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'passed': report['passed'], 'implementation_hash': report['implementation_hash'],
                      'results': results}))
    if not passed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
