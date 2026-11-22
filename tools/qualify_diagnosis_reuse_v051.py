"""Independent ordinary-route reuse witness for native diagnosis and repair.

Prepare the desired reference and sealed metric bounds before injecting a
controlled light defect. The fixture's known fault is evaluator setup, not a
claim of autonomous hidden-cause discovery. All source changes use StudioService.
Run prepare, inspect reference.png, diagnose, then reopen in a new interpreter.
This script does not supply a visual review or product acceptance.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil

import numpy as np

from imaginery.authoring_geometry import _read
from imaginery.provenance import file_sha256, implementation_hash
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json, digest
from probe_spatial_authoring_v051 import _glb_accessor, _glb_instances, _source_world


CAMERA = {'position': [2.9, -4, 2.7], 'target': [0, 0, .25], 'up': [0, 0, 1], 'fov': 42}
SETTINGS = {'width': 384, 'height': 288, 'spp': 64, 'batch_spp': 8, 'seed': 23,
            'max_depth': 4, 'backend': 'mitsuba', 'device': 'cpu', 'denoise': False,
            'aov': False}
ROIS = [('block', [148, 117, 27, 27]), ('sphere', [210, 134, 27, 27]),
        ('panel', [158, 166, 36, 18])]
METRICS = [('green', 'mean_linear_green', 1), ('blue', 'mean_linear_blue', 2)]
ENTITY_IDS = ['desk-panel', 'white-block', 'blue-sphere']
LIGHT = 'independent-key'


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def call(service, output, label, operation, arguments):
    atomic_json(output / (label + '-request.json'), {'operation': operation, 'arguments': arguments})
    result = service.call(operation, copy.deepcopy(arguments))
    atomic_json(output / (label + '-result.json'), result)
    return result


def application_sources():
    root = Path(__file__).resolve().parents[1]
    return {str(path.relative_to(root)): file_sha256(path)
            for path in sorted((root / 'app' / 'imaginery').iterdir())
            if path.is_file() and path.suffix in {'.py', '.cpp'}}


def binding(state, action_id=None):
    result = {'session_id': state['session_id'], 'base_revision': state['base_revision'],
              'expected_checkpoint': state['checkpoint_id']}
    if action_id is not None:
        result['action_id'] = action_id
    return result


def current(service, output):
    return service.call('authoring.read', {'session_id': load(output / 'state.json')['session_id']})


def require(checks):
    if not all(checks.values()):
        raise AssertionError({key: value for key, value in checks.items() if not value})


def fixed_panel():
    """Explicit six-quad UV fixture submitted to the existing mesh.create API."""
    x, y, z = 1.15, .75, .04
    quads = [
        [(-x, -y, z), (x, -y, z), (x, y, z), (-x, y, z)],
        [(-x, y, -z), (x, y, -z), (x, -y, -z), (-x, -y, -z)],
        [(-x, -y, -z), (x, -y, -z), (x, -y, z), (-x, -y, z)],
        [(x, y, -z), (-x, y, -z), (-x, y, z), (x, y, z)],
        [(-x, y, -z), (-x, -y, -z), (-x, -y, z), (-x, y, z)],
        [(x, -y, -z), (x, y, -z), (x, y, z), (x, -y, z)],
    ]
    vertices = [list(point) for quad in quads for point in quad]
    faces = [[4 * i, 4 * i + 1, 4 * i + 2] for i in range(6)]
    faces += [[4 * i, 4 * i + 2, 4 * i + 3] for i in range(6)]
    uv = [[0, 0], [1, 0], [1, 1], [0, 1]] * 6
    return vertices, faces, uv


def mesh_witness(service):
    source = service.store.snapshot()
    panel = next(row for row in source['entities'] if row['id'] == 'desk-panel')
    values = _read(panel['geometry'], service.store.project_dir)
    return {'entities_sha256': digest(source['entities']), 'materials_sha256': digest(source['materials']),
            'geometry_path': str(service.store.resolve(panel['geometry']['path'])),
            'geometry_sha256': file_sha256(service.store.resolve(panel['geometry']['path'])),
            'vertices_sha256': hashlib.sha256(values['vertices'].tobytes()).hexdigest(),
            'faces_sha256': hashlib.sha256(values['faces'].tobytes()).hexdigest(),
            'uv_sha256': hashlib.sha256(values['uv'].tobytes()).hexdigest(),
            'vertices': len(values['vertices']), 'triangles': len(values['faces'])}


def raw(path):
    import mitsuba as mi
    values = np.array(mi.Bitmap(str(path)), dtype=np.float64, copy=True)
    if values.shape != (SETTINGS['height'], SETTINGS['width'], 3) or not np.isfinite(values).all():
        raise ValueError('The actual native raw film is incomplete or nonfinite')
    return values


def image_values(path):
    values = raw(path)
    return {name + '-' + channel: float(np.mean(values[y:y+h, x:x+w, index], dtype=np.float64))
            for name, (x, y, w, h) in ROIS for channel, _, index in METRICS}


def copy_native(output, label, measurement):
    artifacts = {row['kind']: row for row in measurement['artifacts']}
    for kind, suffix in [('png', '.png'), ('linear_exr', '.exr')]:
        row = artifacts[kind]
        if file_sha256(row['path']) != row['sha256']:
            raise ValueError('Native evidence bytes changed before retention')
        shutil.copy2(row['path'], output / (label + suffix))


def observe(service, output, state, label):
    result = call(service, output, label, 'authoring.observe', {
        **binding(state, 'observe-' + label), 'camera': CAMERA, 'settings': SETTINGS,
        'timeout_seconds': 180})
    job = service.job(result['job_id'])
    folder = Path(job['output_dir'])
    frame = load(folder / 'frame.json')
    shutil.copy2(result['image_path'], output / (label + '.png'))
    shutil.copy2(frame['paths']['linear_exr'], output / (label + '.exr'))
    atomic_json(output / (label + '-frame.json'), frame)
    atomic_json(output / 'state.json', result)
    return result, frame


def stable(output):
    intent = load(output / 'sealed-intent.json')
    if (intent['implementation_hash'] != implementation_hash()
            or intent['application_sources'] != application_sources()
            or intent['script_sha256'] != file_sha256(__file__)):
        raise ValueError('Implementation or qualification script changed; retain this attempt and start a new one')
    return intent


def prepare(output):
    if (output / 'project').exists() or (output / 'sealed-intent.json').exists():
        raise ValueError('A qualification attempt must have a fresh destination')
    output.mkdir(parents=True, exist_ok=True)
    intent = {'schema': 'imaginery.independent-diagnosis-intent.v051',
        'purpose': 'Independent use of existing diagnosis and authoring tools on a distinct small object scene',
        'fixture': '24-vertex UV desk panel, white block, blue sphere, one neutral point light',
        'roi_provenance': 'Fixed bounds chosen around analytically projected fixture centres before any diagnosis measurement',
        'rois': [{'id': name, 'roi': roi} for name, roi in ROIS],
        'metrics': [metric for _, metric, _ in METRICS],
        'bounds_rule': 'Reference value plus/minus max(0.002, 0.04 * reference value), lower clipped at zero',
        'reference_rule': 'Capture desired native source before injecting the controlled defect',
        'negative_control': 'Change only white-block material; preserve all reference ranges for sphere and panel',
        'repair_rule': 'Apply a demonstrated single source field through the owned authoring checkpoint',
        'geometry_rule': 'Keep source entity data and PLY vertices/faces/UV bytes unchanged',
        'acceptance_scope': 'Reusable measured route; not autonomous cause discovery or product visual acceptance',
        'camera': CAMERA, 'settings': SETTINGS, 'timeline': {'time': 0, 'evaluate': False},
        'script_sha256': file_sha256(__file__), 'implementation_hash': implementation_hash(),
        'application_sources': application_sources()}
    atomic_json(output / 'sealed-intent.json', intent)
    service = StudioService(ProjectStore.create(output / 'project', name='Independent desk diagnosis witness'))
    try:
        materials = {'panel': ([.18, .22, .24], .7), 'ceramic': ([.68, .68, .68], .48),
                     'blue': ([.08, .28, .55], .32)}
        for identity, (color, roughness) in materials.items():
            material = copy.deepcopy(service.store.source['materials']['default'])
            material.update(id=identity, name=identity, base_color=color, roughness=roughness)
            call(service, output, 'create-material-' + identity, 'material.add', {'id': identity, 'material': material})
        vertices, faces, uv = fixed_panel()
        call(service, output, 'create-panel', 'mesh.create', {'id': 'desk-panel',
            'vertices': vertices, 'faces': faces, 'uv': uv, 'material': 'panel'})
        call(service, output, 'create-block', 'entity.add', {'entity': {'id': 'white-block', 'kind': 'box',
            'position': [-.55, 0, .315], 'params': {'size': [.48, .48, .55]}, 'material': 'ceramic'}})
        call(service, output, 'create-sphere', 'entity.add', {'entity': {'id': 'blue-sphere', 'kind': 'sphere',
            'position': [.5, .08, .32], 'params': {'radius': .28}, 'material': 'blue'}})
        call(service, output, 'create-light', 'light.add', {'light': {'id': LIGHT, 'type': 'point',
            'position': [-1.2, -2.2, 3.1], 'color': [1, 1, 1], 'intensity': 90}})
        call(service, output, 'environment', 'environment.set', {'patch': {
            'type': 'constant', 'color': [.5, .5, .5], 'strength': .015}})
        call(service, output, 'camera', 'camera.set', {'patch': CAMERA})
        call(service, output, 'settings', 'render.set', {'patch': SETTINGS})
        call(service, output, 'timeline', 'timeline.set', {'patch': {'time': 0, 'evaluate': False}})
        call(service, output, 'goal', 'workflow.configure', {'goal': {
            'intent': 'Restore the desired desk illumination while preserving editable geometry and every reference region',
            'required_parts': ENTITY_IDS}})
        state = call(service, output, 'session', 'authoring.create', {'producer': 'manual',
            'owned_entity_ids': ENTITY_IDS, 'owned_light_ids': [LIGHT], 'editable_material_ids': ['ceramic'],
            'base_revision': service.store.source['revision'], 'action_id': 'create-independent-desk-session'})
        state, _ = observe(service, output, state, 'reference')
        source = service.store.snapshot()
        atomic_json(output / 'reference-source.json', source)
        witness = mesh_witness(service)
        atomic_json(output / 'reference-geometry.json', witness)
        measured = image_values(output / 'reference.exr')
        observations = []
        for name, roi in ROIS:
            for channel, metric, _ in METRICS:
                identity = name + '-' + channel
                value = measured[identity]
                margin = max(.002, .04 * value)
                observations.append({'id': identity, 'kind': 'image_roi', 'roi': roi, 'metric': metric,
                    'bounds': [max(0, value - margin), value + margin],
                    'role': 'reference target' if name == 'block' else 'protected reference region'})
        for entity in source['entities']:
            observations.append({'id': entity['id'] + '-origin', 'entity_id': entity['id'],
                'local_point': [0, 0, 0], 'expected_world': entity['position'], 'tolerance_m': .000001,
                'role': 'protected world point'})
        contract = {'schema': 'imaginery.independent-reference-contract.v051',
            'reference_source_sha256': file_sha256(output / 'reference-source.json'),
            'reference_exr_sha256': file_sha256(output / 'reference.exr'),
            'reference_png_sha256': file_sha256(output / 'reference.png'),
            'reference_values': measured, 'observations': observations,
            'render': {'camera': source['camera'], 'settings': SETTINGS, 'time': 0, 'evaluate': False},
            'bounds_sealed_before_fault_injection': True, 'product_acceptance': False}
        atomic_json(output / 'reference-contract.json', contract)
        summary = {'phase': 'desired_reference_captured_before_fault', 'source_revision': source['revision'],
            'session_id': state['session_id'], 'checkpoint_id': state['checkpoint_id'],
            'reference_contract_sha256': file_sha256(output / 'reference-contract.json'),
            'geometry': witness, 'final_acceptance_supplied': False}
        atomic_json(output / 'prepare-summary.json', summary)
        stable(output)
        return summary
    finally:
        service.manager.close()


def diagnose(output):
    stable(output)
    if (output / 'diagnosis-create-result.json').exists():
        raise ValueError('This attempt already has diagnosis evidence; use a new attempt for another basis')
    contract = load(output / 'reference-contract.json')
    prepared = load(output / 'prepare-summary.json')
    require({'contract_is_still_sealed': file_sha256(output / 'reference-contract.json') == prepared['reference_contract_sha256'],
             'reference_exr_unchanged': file_sha256(output / 'reference.exr') == contract['reference_exr_sha256']})
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = current(service, output)
        defect = call(service, output, 'inject-fixture-fault', 'authoring.edit', {
            **binding(state, 'inject-controlled-light-color'),
            'patches': [{'target': 'light:' + LIGHT, 'patch': {'color': [1, .12, .08]}}]})
        atomic_json(output / 'state.json', defect)
        fault_source = service.store.snapshot()
        atomic_json(output / 'fault-source.json', fault_source)
        diagnosis = call(service, output, 'diagnosis-create', 'diagnosis.create', {
            'authoring': binding(defect), 'observations': contract['observations'], 'render': contract['render']})
        copy_native(output, 'fault', diagnosis['baseline']['measurement'])
        wrong = call(service, output, 'wrong-material-probe', 'diagnosis.probe', {'diagnosis_id': diagnosis['id'],
            'patch': {'target': 'material:ceramic', 'field': 'base_color', 'value': [.2, 1, 1]}})
        copy_native(output, 'wrong-material', wrong['measurement'])
        rejected = call(service, output, 'wrong-material-recheck', 'diagnosis.repair', {
            'diagnosis_id': diagnosis['id'], 'trial_id': wrong['id'], 'apply': False})
        require({'wrong_class_fails_original_observations': rejected['passed'] is False,
                 'wrong_class_does_not_publish': rejected['applied'] is False,
                 'trial_did_not_change_source': fault_source == service.store.snapshot()})
        corrected = call(service, output, 'light-probe', 'diagnosis.probe', {'diagnosis_id': diagnosis['id'],
            'patch': {'target': 'light:' + LIGHT, 'field': 'color', 'value': [1, 1, 1]}})
        copy_native(output, 'light-candidate', corrected['measurement'])
        require({'demonstrated_candidate_passes_original_observations': corrected['passed'] is True,
                 'exploration_retains_hypotheses': corrected['compatible_hypotheses'] == diagnosis['remaining_hypotheses']})
        request = {'diagnosis_id': diagnosis['id'], 'trial_id': corrected['id'], 'apply': True,
                   'authoring': binding(defect, 'apply-demonstrated-light-repair')}
        applied = call(service, output, 'apply-repair', 'diagnosis.repair', request)
        after_apply = service.store.snapshot()
        replay = call(service, output, 'replay-repair', 'diagnosis.repair', request)
        require({'repair_applied': applied['applied'] is True, 'idempotent_replay': replay.get('idempotent') is True,
                 'replay_does_not_reapply_source': after_apply == service.store.snapshot()})
        state = service.call('authoring.read', {'session_id': defect['session_id']})
        observed, frame = observe(service, output, state, 'repaired')
        actual_values = image_values(output / 'repaired.exr')
        image_checks = {row['id']: row['bounds'][0] <= actual_values[row['id']] <= row['bounds'][1]
                        for row in contract['observations'] if row.get('kind') == 'image_roi'}
        witness = mesh_witness(service)
        expected_geometry = load(output / 'reference-geometry.json')
        reference_source = load(output / 'reference-source.json')
        checks = {'wrong_intervention_retained_as_failure': rejected['passed'] is False,
            'correct_intervention_remeasured_before_application': applied['passed'] is True,
            'all_current_native_roi_bounds_pass': all(image_checks.values()),
            'geometry_and_uv_bytes_preserved': witness == expected_geometry,
            'source_entities_preserved': service.store.source['entities'] == reference_source['entities'],
            'materials_preserved': service.store.source['materials'] == reference_source['materials'],
            'light_matches_reference': service.store.source['lights'] == reference_source['lights'],
            'original_camera_preserved': service.store.source['camera'] == reference_source['camera'],
            'original_timeline_preserved': service.store.source['timeline'] == reference_source['timeline'],
            'same_authoring_session': observed['session_id'] == prepared['session_id'],
            'new_checkpoint_committed': observed['checkpoint_id'] != defect['checkpoint_id'],
            'authoring_goal_not_auto_accepted': observed['goal_status'] == 'not_assessed',
            'contract_bytes_unchanged': file_sha256(output / 'reference-contract.json') == prepared['reference_contract_sha256']}
        require(checks)
        atomic_json(output / 'repaired-source.json', service.store.snapshot())
        atomic_json(output / 'repaired-geometry.json', witness)
        delta = raw(output / 'repaired.exr') - raw(output / 'reference.exr')
        summary = {'phase': 'independent_repair_consumed_by_current_native_renderer', 'checks': checks,
            'diagnosis_id': diagnosis['id'], 'negative_trial_id': wrong['id'], 'repair_trial_id': corrected['id'],
            'negative_failed_observation_ids': [row['id'] for row in rejected['checks'] if not row['passed']],
            'current_roi_values': actual_values, 'current_roi_checks': image_checks,
            'raw_rmse': float(np.sqrt(np.mean(delta * delta))), 'raw_max_absolute_difference': float(np.max(np.abs(delta))),
            'source_revision': service.store.source['revision'], 'checkpoint_id': observed['checkpoint_id'],
            'native_renderer': frame['renderer'], 'geometry': witness,
            'remaining_hypotheses': corrected['compatible_hypotheses'],
            'scope': 'Independently parameterized ordinary-route reuse; controlled fault, not hidden-cause discovery',
            'product_accepted': False, 'full_P1_complete': False, 'final_acceptance_supplied': False}
        stable(output)
        summary['implementation_hash'] = implementation_hash()
        summary['application_sources_unchanged'] = True
        atomic_json(output / 'diagnose-summary.json', summary)
        return summary
    finally:
        service.manager.close()


def inspect_glb(path, service):
    from pygltflib import GLTF2
    import trimesh
    source = service.store.snapshot()
    panel = next(row for row in source['entities'] if row['id'] == 'desk-panel')
    expected = _read(panel['geometry'], service.store.project_dir)
    gltf = GLTF2().load(str(path))
    selected = [(node, matrix, primitive) for node, mesh, matrix in _glb_instances(gltf)
                for primitive in gltf.meshes[mesh].primitives
                if (primitive.extras or {}).get('source_entity_id') == 'desk-panel']
    if len(selected) != 1:
        raise AssertionError('GLB must contain exactly one active desk-panel primitive')
    node, matrix, primitive = selected[0]
    positions = _glb_accessor(gltf, primitive.attributes.POSITION)
    faces = _glb_accessor(gltf, primitive.indices).reshape(-1, 3)
    uv = _glb_accessor(gltf, primitive.attributes.TEXCOORD_0)
    world = _source_world(source, 'desk-panel')
    conversion = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], dtype=float)
    expected_world = (expected['vertices'] @ world[:3, :3].T + world[:3, 3]) @ conversion.T
    actual_world = positions @ matrix[:3, :3].T + matrix[:3, 3]
    error = float(np.max(np.linalg.norm(actual_world - expected_world, axis=1)))
    independent = trimesh.load(str(path), force='scene', process=False)
    checks = {'finite_vertices': bool(np.isfinite(actual_world).all()), 'world_positions_within_2_um': error <= .000002,
              'faces_bitwise_equal': bool(np.array_equal(faces, expected['faces'])),
              'uv_bitwise_equal': bool(np.array_equal(uv, expected['uv'])),
              'three_scene_meshes': len(independent.geometry) == 3,
              'all_meshes_finite': all(np.isfinite(mesh.vertices).all() for mesh in independent.geometry.values())}
    require(checks)
    return {'consumer': 'pygltflib independent accessors and Trimesh scene decoder', 'checks': checks,
            'max_world_error_m': error, 'vertices': len(positions), 'triangles': len(faces), 'node': node,
            'sha256': file_sha256(path), 'scope': 'Static geometry and UV; material fidelity not certified'}


def reopen(output):
    stable(output)
    prior = load(output / 'diagnose-summary.json')
    contract = load(output / 'reference-contract.json')
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = current(service, output)
        checks = {'same_committed_checkpoint': state['checkpoint_id'] == prior['checkpoint_id'],
                  'same_source_revision': state['base_revision'] == prior['source_revision'],
                  'same_geometry_and_uv': mesh_witness(service) == load(output / 'reference-geometry.json')}
        _, frame = observe(service, output, state, 'reopened')
        values = image_values(output / 'reopened.exr')
        checks['reopened_native_matches_reference_bounds'] = all(
            row['bounds'][0] <= values[row['id']] <= row['bounds'][1]
            for row in contract['observations'] if row.get('kind') == 'image_roi')
        before = service.store.snapshot()
        exported = call(service, output, 'export', 'export.glb', {
            'path': str(output / 'independent-desk.glb'), 'candidate_only': True})
        consumer = inspect_glb(exported['path'], service)
        atomic_json(output / 'independent-export-check.json', consumer)
        checks['export_did_not_change_source'] = before == service.store.snapshot()
        checks['independent_glb_consumer_passed'] = all(consumer['checks'].values())
        checks['geometry_remains_unchanged'] = mesh_witness(service) == load(output / 'reference-geometry.json')
        require(checks)
        stable(output)
        summary = {'phase': 'independent_process_reopen_and_glb_consumer', 'process_id': os.getpid(),
            'checks': checks, 'native_renderer': frame['renderer'], 'current_roi_values': values,
            'export_path': exported['path'], 'consumer': consumer,
            'implementation_hash': implementation_hash(), 'application_sources_unchanged': True,
            'product_accepted': False, 'full_P1_complete': False, 'final_acceptance_supplied': False}
        atomic_json(output / 'reopen-summary.json', summary)
        return summary
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('phase', choices=['prepare', 'diagnose', 'reopen'])
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    os.environ.setdefault('IMAGINERY_RESOURCE_STATE', str(output / 'resources'))
    os.environ.setdefault('IMAGINERY_RENDER_THREADS', '2')
    result = {'prepare': prepare, 'diagnose': diagnose, 'reopen': reopen}[args.phase](output)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
