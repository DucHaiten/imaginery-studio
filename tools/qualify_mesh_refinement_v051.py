"""Public authoring refinement, native observations and portable correspondence.

Stage advancement requires a separately supplied review of retained images.
This harness records numerical mechanism checks and never creates a final
product acceptance. Every project mutation uses an ordinary Studio operation.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import shutil
import sys

import numpy as np

from imaginery.authoring_geometry import _read
from imaginery.authoring_topology import refinement_history
from imaginery.provenance import file_sha256, implementation_hash
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json


ROOT = Path(__file__).resolve().parents[1]
PANEL = 'refinement-panel'
CAMERA = {'position': [1.1, -1.4, 1.15], 'target': [0, 0, .09], 'up': [0, 0, 1], 'fov': 43}
SETTINGS = {'width': 384, 'height': 288, 'spp': 64, 'batch_spp': 16, 'seed': 173,
            'backend': 'mitsuba', 'device': 'cpu', 'max_depth': 4, 'denoise': False,
            'aov': False, 'threads': 2, 'memory_budget_bytes': 1500000000}
LIMITS = {'surface_error_entity_local_m': .000001,
          'split_raw_mean_absolute_error': .00001, 'split_raw_maximum_absolute_error': .001,
          'sculpt_minimum_changed_pixels': 100, 'sculpt_pixel_radiance_threshold': .01,
          'export_position_m': .000002, 'export_uv': .0000001}


def load(path):
    return json.loads(Path(path).read_text())


def identity(state, action, **values):
    return {'session_id': state['session_id'], 'base_revision': state['base_revision'],
            'expected_checkpoint': state['checkpoint_id'], 'action_id': action, **values}


def target(source):
    return next(entity for entity in source['entities'] if entity['id'] == PANEL)


def arrays(service):
    return _read(target(service.store.snapshot())['geometry'], service.store.project_dir)


def save_arrays(path, value):
    np.savez(path, **{key: value[key] for key in ('vertices', 'faces', 'normals', 'uv')})


def save_state(output, state):
    atomic_json(output / 'state.json', state)


def current(service, output):
    return service.call('authoring.read', {'session_id': load(output / 'state.json')['session_id']})


def capture(service, output, state, label):
    observed = service.call('authoring.observe', identity(state, 'observe-' + label,
        camera=CAMERA, settings=SETTINGS, timeout_seconds=300))
    job = service.manager.status(observed['job_id'])
    raw = Path(job['output_dir']) / 'linear.exr'
    if not raw.is_file():
        raise AssertionError('Native observation did not retain raw linear radiance')
    shutil.copy2(observed['image_path'], output / (label + '.png'))
    shutil.copy2(raw, output / (label + '.exr'))
    atomic_json(output / (label + '.json'), observed)
    atomic_json(output / (label + '-source.json'), service.store.snapshot())
    atomic_json(output / (label + '-job.json'), job)
    save_arrays(output / (label + '-panel.npz'), arrays(service))
    save_state(output, observed)
    return observed


def read_film(path):
    import mitsuba as mi
    mi.set_variant('llvm_ad_rgb')
    value = np.array(mi.Bitmap(str(path))).astype(float)
    if value.ndim != 3 or value.shape[-1] < 3 or not np.isfinite(value).all():
        raise AssertionError('Native raw film is not finite RGB radiance')
    return value[..., :3]


def difference(first, second):
    delta = np.abs(read_film(first) - read_film(second))
    return {'mean_absolute_error': float(delta.mean()), 'maximum_absolute_error': float(delta.max()),
            'changed_pixels_over_threshold': int(np.count_nonzero(delta.max(axis=2) > LIMITS['sculpt_pixel_radiance_threshold']))}


def edit(service, output, state, label, **values):
    request = identity(state, label, **values)
    atomic_json(output / (label + '-request.json'), request)
    result = service.call('authoring.edit', request)
    atomic_json(output / (label + '-result.json'), result)
    save_state(output, result)
    return result


def refine(service, output, state, label, face):
    value = arrays(service); part = target(service.store.snapshot())['geometry']
    return edit(service, output, state, label, topology_refinements=[{
        'entity_id': PANEL, 'part_id': part['id'], 'expected_mesh_sha256': value['sha256'],
        'face_indices': [int(face)], 'max_surface_error_m': LIMITS['surface_error_entity_local_m']}])


def sculpt(service, output, state, label, vertex, amount):
    value = arrays(service); part = target(service.store.snapshot())['geometry']
    return edit(service, output, state, label, geometry_edits=[{
        'entity_id': PANEL, 'part_id': part['id'], 'expected_mesh_sha256': value['sha256'],
        'vertex_indices': [int(vertex)], 'displacement_m': [0, 0, amount]}])


def start(output):
    output.mkdir(parents=True, exist_ok=False)
    spec = {'recipe': 'asset', 'prefix': 'refinement',
        'materials': {'blue': {'base_color': [.08, .26, .55], 'roughness': .45},
                      'metal': {'base_color': [.55, .6, .65], 'metallic': .6, 'roughness': .3}},
        'parts': [
            {'id': 'panel', 'stage': 'blockout', 'shape': {'kind': 'box', 'size_m': [.9, .6, .06]},
             'position_m': [0, 0, .03], 'material': 'blue'},
            {'id': 'post', 'stage': 'structure', 'shape': {'kind': 'box', 'size_m': [.2, .2, .12]},
             'material': 'metal', 'attach': {'part': 'panel', 'anchor': [0, 0, -1], 'self_anchor': [0, 0, 1]}},
            {'id': 'cap', 'stage': 'detail', 'shape': {'kind': 'cylinder', 'radius_m': .18, 'length_m': .03, 'segments': 24},
             'material': 'metal', 'attach': {'part': 'post', 'anchor': [0, 0, -1], 'self_anchor': [0, 0, 1]}},
            {'id': 'stop', 'stage': 'detail', 'shape': {'kind': 'box', 'size_m': [.12, .12, .06]},
             'position_m': [.72, .2, .03], 'material': 'metal'}],
        'lights': [{'id': 'key', 'type': 'point', 'position_m': [.4, -.8, 1.6], 'intensity': 18}],
        'spatial_relations': [{'id': 'panel-stop-clearance', 'kind': 'clearance',
            'a': {'entity_id': PANEL}, 'b': {'entity_id': 'refinement-stop'}, 'min_m': .02}]}
    atomic_json(output / 'contract.json', {'schema': 'imaginery.mesh-refinement-native-qualification.v051',
        'goal_id': 'IS-MASTER-2026-11-22-R1', 'implementation_hash': implementation_hash(),
        'script_sha256': file_sha256(__file__), 'camera': CAMERA, 'settings': SETTINGS, 'limits': LIMITS,
        'source_spec': spec, 'final_product_acceptance': False,
        'review_policy': 'A host who inspected actual retained images supplies each stage review separately.',
        'scope': 'Local topology, owned sculpt/UV edits, procedural replay, native observations and independent static consumers.'})
    atomic_json(output / 'consumer-camera.json', CAMERA)
    atomic_json(output / 'consumer-settings.json', SETTINGS)
    service = StudioService(ProjectStore.create(output / 'project', 'Native local refinement'))
    try:
        service.call('environment.set', {'patch': {'type': 'constant', 'color': [.3, .3, .3], 'strength': .4}})
        state = service.call('authoring.produce', {'producer': 'procedural', 'producer_args': spec})['authoring']
        before = arrays(service); save_arrays(output / 'original-panel.npz', before)
        candidates = np.flatnonzero(np.all(before['vertices'][before['faces'], 2] == before['vertices'][:, 2].max(), axis=1))
        selected = int(candidates[0])
        state = capture(service, output, state, 'before')
        state = refine(service, output, state, 'split-first', selected)
        state = capture(service, output, state, 'split')
        compared = difference(output / 'before.exr', output / 'split.exr')
        compared['passed'] = compared['mean_absolute_error'] <= LIMITS['split_raw_mean_absolute_error'] and compared['maximum_absolute_error'] <= LIMITS['split_raw_maximum_absolute_error']
        atomic_json(output / 'split-native-comparison.json', compared)
        if not compared['passed']:
            raise AssertionError('Same-surface native comparison exceeded its predeclared tolerance')
        first = len(before['vertices'])
        state = sculpt(service, output, state, 'sculpt-first', first, .06)
        value = arrays(service); part = target(service.store.snapshot())['geometry']
        state = edit(service, output, state, 'uv-first', uv_edits=[{'entity_id': PANEL, 'part_id': part['id'],
            'expected_mesh_sha256': value['sha256'], 'vertex_indices': [first],
            'uv': (value['uv'][[first]] + [.02, .01]).tolist()}])
        state = refine(service, output, state, 'split-second', len(before['faces']))
        state = sculpt(service, output, state, 'sculpt-second', first + 1, .025)
        state = capture(service, output, state, 'sculpt')
        changed = difference(output / 'before.exr', output / 'sculpt.exr')
        changed['passed'] = changed['changed_pixels_over_threshold'] >= LIMITS['sculpt_minimum_changed_pixels']
        atomic_json(output / 'sculpt-native-comparison.json', changed)
        if not changed['passed']:
            raise AssertionError('Inserted-vertex sculpt did not produce the declared visible native change')
        history = refinement_history(target(service.store.snapshot())['geometry'], service.store.project_dir, entity_id=PANEL)
        atomic_json(output / 'refinement-selection.json', {'face_indices': [selected, len(before['faces'])],
            'new_vertex_indices': [first, first + 1], 'validated_history_depth': len(history)})
        return {'status': 'needs_actual_stage_review', 'state': state['status'], 'image': str(output / 'sculpt.png'),
                'observation_id': state['observation']['id'], 'split_comparison': compared, 'sculpt_comparison': changed}
    finally:
        service.manager.close()


def replay_values(value, face_indices):
    positions, uv, faces = value['vertices'].copy(), value['uv'].copy(), value['faces'].copy()
    for index in face_indices:
        corners = faces[index].copy(); new = len(positions)
        positions = np.vstack((positions, positions[corners].astype(float).mean(axis=0).astype(np.float32)))
        uv = np.vstack((uv, uv[corners].astype(float).mean(axis=0).astype(np.float32)))
        a, b, c = corners; faces[index] = [a, b, new]
        faces = np.vstack((faces, [b, c, new], [c, a, new]))
    return positions, uv, faces


def verify_regeneration(service, output):
    before = dict(np.load(output / 'regeneration-edited.npz'))
    old = dict(np.load(output / 'regeneration-baseline.npz'))
    part = target(service.store.snapshot())
    fresh = _read(part['params']['asset_authoring']['baseline_geometry'], service.store.project_dir)
    current_values = arrays(service)
    indices = load(output / 'refinement-selection.json')['face_indices']
    old_v, old_uv, old_f = replay_values(old, indices)
    fresh_v, fresh_uv, fresh_f = replay_values(fresh, indices)
    expected_v = (fresh_v.astype(float) + before['vertices'].astype(float) - old_v.astype(float)).astype(np.float32)
    expected_uv = (fresh_uv.astype(float) + before['uv'].astype(float) - old_uv.astype(float)).astype(np.float32)
    checks = {'positions_equal_transferred_delta': bool(np.array_equal(current_values['vertices'], expected_v)),
              'uv_equal_transferred_delta': bool(np.array_equal(current_values['uv'], expected_uv)),
              'refined_topology_retained': bool(np.array_equal(current_values['faces'], fresh_f)),
              'unrelated_stop_unchanged': next(row for row in service.store.snapshot()['entities'] if row['id'] == 'refinement-stop') == load(output / 'regeneration-stop.json'),
              'nested_correspondence_valid': len(refinement_history(part['geometry'], service.store.project_dir, entity_id=PANEL)) == 2}
    atomic_json(output / 'regeneration-checks.json', {'passed': all(checks.values()), 'checks': checks})
    if not all(checks.values()):
        raise AssertionError(checks)


def execute(output, phase, review=None):
    contract = load(output / 'contract.json')
    if implementation_hash() != contract['implementation_hash']:
        raise ValueError('Application changed; preserve this attempt and use a new qualification basis')
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = current(service, output)
        if phase == 'review-advance':
            value = load(review)
            if set(value) != {'reviewer', 'notes', 'observation_ids'} or not value['notes'] or not value['reviewer']:
                raise ValueError('Supply an actual identified image review with exact observation IDs')
            label = Path(review).stem
            reviewed = service.call('authoring.review', identity(state, 'review-' + label, decision='advance', **value))
            state = service.call('authoring.advance', identity(reviewed, 'advance-' + label))
            atomic_json(output / ('advanced-' + label + '.json'), state)
            state = capture(service, output, state, 'advanced-' + label)
            if (output / 'regeneration-baseline.npz').is_file():
                verify_regeneration(service, output)
        elif phase == 'regenerate':
            part = target(service.store.snapshot()); baseline = _read(part['params']['asset_authoring']['baseline_geometry'], service.store.project_dir)
            save_arrays(output / 'regeneration-baseline.npz', baseline)
            save_arrays(output / 'regeneration-edited.npz', arrays(service))
            atomic_json(output / 'regeneration-stop.json', next(row for row in service.store.snapshot()['entities'] if row['id'] == 'refinement-stop'))
            state = edit(service, output, state, 'change-panel-parameters', patches=[{'target': 'entity:' + PANEL,
                'patch': {'params': {'asset_authoring': {'shape': {'kind': 'box', 'size_m': [1.05, .66, .08]}}}}}])
            state = capture(service, output, state, 'regeneration-request')
        elif phase == 'reopen-export':
            if not state['producer_complete']:
                raise ValueError('Finish actual dirty producer chunks before consumer qualification')
            verify_regeneration(service, output)
            state = capture(service, output, state, 'reopened-final')
            source = service.store.snapshot(); atomic_json(output / 'final-source.json', source)
            result = service.call('export.glb', {'path': str(output / 'refined-asset.glb'), 'candidate_only': True})
            atomic_json(output / 'export-result.json', result)
            bundle = service.call('project.bundle', {'path': str(output / 'refined-asset.imaginery.zip'), 'candidate_only': True})
            atomic_json(output / 'bundle-result.json', bundle)
            if service.store.snapshot() != source:
                raise AssertionError('Static consumer exports changed their authoritative source')
        else:
            raise ValueError(phase)
        save_state(output, state)
        return {'status': state['status'], 'stage': state['stage'], 'producer_complete': state['producer_complete'],
                'observation_id': state.get('observation', {}).get('id'), 'image': state.get('image_path'),
                'checkpoint_id': state['checkpoint_id'], 'source_revision': state['base_revision']}
    finally:
        service.manager.close()


def validate_relocated(output, project):
    source = ProjectStore.open(project).snapshot(); part = target(source)['geometry']
    history = refinement_history(part, project, entity_id=PANEL)
    value = {'passed': len(history) == 2, 'project': str(project), 'history_depth': len(history),
             'witnesses': [item['reference'] for item in history],
             'mesh_sha256': _read(part, project)['sha256'], 'implementation_hash': implementation_hash()}
    atomic_json(output / 'relocated-correspondence.json', value)
    if not value['passed']:
        raise AssertionError('Portable consumer did not retain the nested editable correspondence')
    return value


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('phase', choices=['start', 'review-advance', 'regenerate', 'reopen-export', 'validate-relocated'])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--review', type=Path)
    parser.add_argument('--project', type=Path)
    args = parser.parse_args(); output = args.output.resolve()
    try:
        result = start(output) if args.phase == 'start' else validate_relocated(output, args.project.resolve()) if args.phase == 'validate-relocated' else execute(output, args.phase, args.review)
        atomic_json(output / ('phase-' + args.phase + '-last.json'), result)
        print(json.dumps(result))
    except Exception as exc:
        atomic_json(output / ('failure-' + args.phase + '.json'), {'type': type(exc).__name__, 'detail': str(exc),
            'implementation_hash': implementation_hash(), 'phase': args.phase})
        raise


if __name__ == '__main__':
    main()
