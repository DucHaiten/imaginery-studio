"""Retain a lower native view of an existing refinement qualification source.

This observer changes only the authoring observation ledger. It retains the
original comparison views and records actual unedited-edge and peak heights.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil

import numpy as np

from imaginery.authoring_geometry import _read
from imaginery.provenance import file_sha256, implementation_hash
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json


CAMERA = {'position': [1.15, -1.4, .23], 'target': [.05, 0, .045], 'up': [0, 0, 1], 'fov': 42}


def load(path):
    return json.loads(Path(path).read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    contract = load(output / 'contract.json')
    if implementation_hash() != contract['implementation_hash']:
        raise ValueError('Application changed; preserve this native attempt')
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        source = service.store.snapshot()
        part = next(row for row in source['entities'] if row['id'] == 'refinement-panel')
        if part.get('parent') or part['scale'] != [1, 1, 1] or part['rotation'] != [0, 0, 0]:
            raise ValueError('This specimen observer expects the retained unscaled, unrotated root panel')
        current = _read(part['geometry'], service.store.project_dir)
        baseline = _read(part['params']['asset_authoring']['baseline_geometry'], service.store.project_dir)
        count = len(baseline['vertices'])
        if not np.array_equal(current['vertices'][:count], baseline['vertices']):
            raise ValueError('Original corner rows changed; they are no longer the unedited reference edges')
        edge_ids = np.flatnonzero(baseline['vertices'][:, 2] == baseline['vertices'][:, 2].max())
        edge_local = float(current['vertices'][edge_ids, 2].max())
        peak_id = int(np.argmax(current['vertices'][:, 2]))
        peak_local = float(current['vertices'][peak_id, 2])
        translation = np.asarray(part['position'], dtype=float)
        inserted = load(output / 'refinement-selection.json')['new_vertex_indices']
        heights = {'coordinate_space': 'entity_local_m_and_world_m',
            'entity_position_m': translation.tolist(), 'entity_rotation_deg': part['rotation'],
            'entity_scale': part['scale'], 'unedited_top_edge_vertex_indices': edge_ids.tolist(),
            'all_original_vertex_positions_equal_current_producer_baseline': True,
            'unedited_top_edge_local_z_m': edge_local, 'unedited_top_edge_world_z_m': edge_local + translation[2],
            'peak_vertex_index': peak_id, 'peak_local_z_m': peak_local,
            'peak_world_z_m': peak_local + translation[2], 'peak_above_unedited_edge_m': peak_local - edge_local,
            'inserted_vertices': [{'index': int(index), 'local_position_m': current['vertices'][index].tolist(),
                'world_position_m': (current['vertices'][index].astype(float) + translation).tolist(),
                'height_above_unedited_top_edge_m': float(current['vertices'][index, 2]) - edge_local}
                for index in inserted]}
        atomic_json(output / 'profile-contract.json', {'implementation_hash': implementation_hash(),
            'script_sha256': file_sha256(__file__), 'camera': CAMERA, 'settings': contract['settings'],
            'source_mesh_sha256': current['sha256'], 'geometry': heights,
            'scope': 'Additional low-oblique observability of the current regenerated sculpt; the original fixed-camera comparison is unchanged.'})
        state = service.call('authoring.read', {'session_id': load(output / 'state.json')['session_id']})
        observed = service.call('authoring.observe', {'session_id': state['session_id'],
            'base_revision': state['base_revision'], 'expected_checkpoint': state['checkpoint_id'],
            'action_id': 'observe-profile-relief', 'camera': CAMERA, 'settings': contract['settings'],
            'timeout_seconds': 300})
        job = service.manager.status(observed['job_id'])
        shutil.copy2(observed['image_path'], output / 'profile-relief.png')
        shutil.copy2(Path(job['output_dir']) / 'linear.exr', output / 'profile-relief.exr')
        if service.store.snapshot() != source:
            raise AssertionError('Additional camera observation changed source')
        if implementation_hash() != contract['implementation_hash']:
            raise AssertionError('Application changed during the profile observation')
        atomic_json(output / 'profile-relief-observation.json', observed)
        atomic_json(output / 'profile-relief-source.json', source)
        atomic_json(output / 'profile-relief-job.json', job)
        result = {'passed': True, 'source_unchanged': True, 'implementation_unchanged': True,
            'image': str(output / 'profile-relief.png'), 'observation_id': observed['observation']['id'],
            'geometry': heights}
        atomic_json(output / 'profile-result.json', result)
        print(json.dumps(result))
        return 0
    finally:
        service.manager.close()


if __name__ == '__main__':
    raise SystemExit(main())
