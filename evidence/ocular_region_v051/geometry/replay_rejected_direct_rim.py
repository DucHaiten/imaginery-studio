"""Replay the retained rejected geometry without rebuilding or changing it."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'app'))


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    identities = json.loads((HERE / 'source-identities.json').read_text())
    checker = identities['implementation']['app/imaginery/ocular_geometry.py']
    if sha256(ROOT / checker['repository_path']) != checker['sha256']:
        raise ValueError('The retained checker implementation has changed')
    manifest = json.loads((HERE / 'manifest.json').read_text())
    for name, record in manifest['files'].items():
        if name.startswith('rejected-direct-rim/') and sha256(HERE / name) != record['sha256']:
            raise ValueError('Retained rejected evidence changed: ' + name)

    import numpy as np
    from imaginery.ocular_geometry import measure_lid_self_intersections

    reports = {}
    for eye in ('left', 'right'):
        parts = {}
        for lid in ('upper', 'lower'):
            path = HERE / 'rejected-direct-rim' / (eye + '-' + lid + '-sleeve.npz')
            with np.load(path, allow_pickle=False) as arrays:
                parts[lid] = {name: arrays[name].copy() for name in arrays.files}
        observed = measure_lid_self_intersections(parts)
        recorded = json.loads((HERE / 'rejected-direct-rim' /
            (eye + '-retrospective-self-intersections.json')).read_text())
        if observed != recorded:
            raise AssertionError('Retrospective geometry measurement differs: ' + eye)
        reports[eye] = observed
    print(json.dumps({'matches_retained_measurements': True, 'eyes': reports}, indent=2))


if __name__ == '__main__':
    main()
