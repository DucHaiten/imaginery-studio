"""Exercise public diagnosis/authoring tools on the retained edited room.

The desired raw luminance bands are declared before any intervention. This is
a measured lighting correction with explicit alternative trials, not a claim
that scalar readings uniquely identify every possible visual cause.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import shutil

import numpy as np

from imaginery.authoring_geometry import _read
from imaginery.physics import scene_transforms
from imaginery.provenance import file_sha256, freeze_source, implementation_hash, source_basis
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json, digest

from qualify_room_authoring_v051 import compare_export


ROOT = Path(__file__).resolve().parents[1]
OLD = ROOT / 'evidence/continuous_room_v051/native_probe_attempt_b'
TABLE = 'room-table-top'
SETTINGS = {'width': 384, 'height': 288, 'spp': 64, 'seed': 173, 'max_depth': 6,
            'batch_spp': 16, 'backend': 'mitsuba', 'device': 'cpu', 'denoise': False}
# These are the previously observed tabletop, wall and cloth regions, mapped
# from the 960x720 native view to a new, explicitly declared 384x288 raster.
IMAGE_CONTRACT = [
    {'id': 'wood', 'kind': 'image_roi', 'roi': [200, 180, 100, 22],
     'metric': 'mean_linear_luminance', 'bounds': [.12, .42], 'role': 'required wood illumination'},
    {'id': 'wall', 'kind': 'image_roi', 'roi': [60, 80, 80, 48],
     'metric': 'mean_linear_luminance', 'bounds': [.30, .95], 'role': 'required wall illumination'},
    {'id': 'cloth', 'kind': 'image_roi', 'roi': [276, 32, 40, 64],
     'metric': 'mean_linear_luminance', 'bounds': [.12, .60], 'role': 'required cloth illumination'},
]
ALTERNATIVES = [
    {'id': 'material', 'patch': {'target': 'material:room-material-wood', 'field': 'base_color',
                                'value': [.12, .055, .02]}},
    {'id': 'geometry', 'patch': {'target': 'entity:room-lamp-shade', 'field': 'scale', 'value': [1.3, 1.3, 1]}},
    {'id': 'lighting', 'patch': {'target': 'light:qualification-key', 'field': 'intensity', 'value': 24}},
]


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def store_record(output, name, value):
    atomic_json(output / (name + '.json'), value)
    return value


def identity(state, action=None):
    result = {'session_id': state['session_id'], 'base_revision': state['base_revision'],
              'expected_checkpoint': state['checkpoint_id']}
    if action is not None:result['action_id'] = action
    return result


def meshes(service):
    return {e['id']: file_sha256(service.store.resolve(e['geometry']['path']))
            for e in service.store.snapshot()['entities'] if e.get('geometry', {}).get('path')}


def table(service):
    entity = next(e for e in service.store.snapshot()['entities'] if e['id'] == TABLE)
    return _read(entity['geometry'], service.store.project_dir)


def setup(output):
    output.mkdir(parents=True, exist_ok=False)
    original = ProjectStore.open(OLD / 'project')
    before = original.snapshot()
    old_state = load(OLD / 'state.json')
    session = load(OLD / 'project/history/authoring' / old_state['session_id'] / 'session.json')
    # Retain the exact scene and edit. A fresh manual session declares its
    # ownership; no old live-session relocation is asserted.
    retained = freeze_source(before, original.project_dir, output / 'project/retained')
    service = StudioService(ProjectStore.create(output / 'project', source=retained['source']))
    try:
        state = service.call('authoring.create', {'producer': 'manual',
            'owned_entity_ids': [e['id'] for e in before['entities']],
            'owned_light_ids': [l['id'] for l in before['lights']],
            'editable_material_ids': list(before['materials']),
            'spatial_relations': copy.deepcopy(session['spatial_relations']),
            'base_revision': before['revision'], 'action_id': 'retained-room-diagnosis'})
        values = table(service)
        np.savez(output / 'retained-table.npz', **{k: values[k] for k in ('vertices', 'faces', 'uv')})
        store_record(output, 'initial-state', state)
        store_record(output, 'initial-meshes', meshes(service))
        contract = {'schema': 'imaginery.room-diagnosis-qualification.v051',
            'goal_id': 'IS-MASTER-2026-11-22-R1', 'input_source': str(OLD / 'project/project.json'),
            'input_source_sha256': file_sha256(OLD / 'project/project.json'),
            'original_session': old_state['session_id'], 'original_checkpoint': old_state['checkpoint_id'],
            'input_revision': before['revision'], 'implementation_hash': implementation_hash(),
            'render': {'camera': copy.deepcopy(before['camera']), 'settings': SETTINGS},
            'image_contract': IMAGE_CONTRACT, 'alternatives': ALTERNATIVES,
            'interpretation': 'Host-selected illumination bands declared before trials. Each alternative is a private controlled intervention.',
            'active_session_relocated': False, 'product_accepted': False}
        store_record(output, 'qualification-contract', contract)
        return {'status': 'prepared', 'session_id': state['session_id'], 'spatial_status': state['spatial_report']['status']}
    finally:
        service.manager.close()


def diagnose(output):
    contract = load(output / 'qualification-contract.json')
    if implementation_hash() != contract['implementation_hash']:
        raise ValueError('Implementation changed; keep this attempt and start a new basis')
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = load(output / 'initial-state.json');source = service.store.snapshot();before = source_basis(source, service.store.project_dir)
        transforms, _ = scene_transforms(source)
        observations = copy.deepcopy(contract['image_contract'])
        for eid in (TABLE, 'room-door-leaf', 'room-curtain'):
            observations.append({'id': 'anchor-' + eid, 'entity_id': eid, 'local_point': [0, 0, 0],
                'expected_world': transforms[eid][:3, 3].tolist(), 'tolerance_m': .000001, 'role': 'protected geometry anchor'})
        request = {'observations': observations, 'render': contract['render'], 'authoring': identity(state)}
        store_record(output, 'diagnosis-request', request)
        diagnosis = service.call('diagnosis.create', request);store_record(output, 'diagnosis', diagnosis)
        shutil.copy2(diagnosis['baseline']['measurement']['image_path'], output / 'before.png')
        rows = []
        for case in contract['alternatives']:
            result = service.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'], 'patch': case['patch']})
            store_record(output, 'trial-' + case['id'], result)
            shutil.copy2(result['measurement']['image_path'], output / ('trial-' + case['id'] + '.png'))
            rows.append({'id': case['id'], 'trial_id': result['id'], 'passed': result['passed'],
                         'values': result['measurement']['values'], 'checks': result['checks']})
        checks = {'source_unchanged_by_private_trials': before == source_basis(service.store.snapshot(), service.store.project_dir),
                  'mesh_bytes_unchanged': meshes(service) == load(output / 'initial-meshes.json'),
                  'original_image_failure_present': not all(c['passed'] for c in diagnosis['baseline']['checks']),
                  'wrong_material_does_not_pass': not rows[0]['passed'],
                  'wrong_geometry_does_not_pass': not rows[1]['passed'], 'lighting_trial_passes': rows[2]['passed']}
        result = {'phase': 'measured_alternatives', 'checks': checks, 'baseline': diagnosis['baseline']['measurement']['values'],
                  'trials': rows, 'hypotheses_eliminated': [], 'unique_cause_claimed': False, 'product_accepted': False}
        store_record(output, 'probe-summary', result)
        if not all(checks.values()):raise AssertionError(checks)
        return result
    finally:
        service.manager.close()


def apply(output):
    review = load(output / 'host-probe-review.json')
    if review.get('selected_trial') != 'lighting' or not review.get('observations'):
        raise ValueError('A real host inspection of the native alternatives is required')
    for row in review['images']:
        if file_sha256(output / row['path']) != row['sha256']:
            raise ValueError('Host reviewed different image bytes')
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        diagnosis = load(output / 'diagnosis.json');trial = load(output / 'trial-lighting.json')
        state = load(output / 'initial-state.json')
        request = {'diagnosis_id': diagnosis['id'], 'trial_id': trial['id'], 'apply': True,
                   'authoring': identity(state, 'apply-measured-lighting')}
        result = service.call('diagnosis.repair', request);store_record(output, 'repair', result)
        state = result['application'];store_record(output, 'repaired-state', state)
        values = table(service)
        with np.load(output / 'retained-table.npz') as old:
            checks = {key + '_bitwise_equal': bool(np.array_equal(old[key], values[key])) for key in ('vertices', 'faces', 'uv')}
        checks.update(mesh_bytes_unchanged=meshes(service) == load(output / 'initial-meshes.json'),
            original_relations_pass=state['spatial_report']['status'] == 'pass',
            both_relation_measurements_reused=state['spatial_report']['reused_count'] == 2,
            no_geometry_relation_recomputed=state['spatial_report']['measured_count'] == 0,
            complete_diagnostic_contract_passed=all(c['passed'] for c in result['checks']))
        store_record(output, 'repair-summary', {'checks': checks, 'revision': service.store.source['revision'],
            'checkpoint_id': state['checkpoint_id'], 'spatial_report': state['spatial_report'], 'product_accepted': False})
        if not all(checks.values()):raise AssertionError(checks)
        return {'phase': 'applied_through_authoring', 'checks': checks}
    finally:
        service.manager.close()


def consumer(output):
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = service.call('authoring.read', {'session_id': load(output / 'repaired-state.json')['session_id']})
        before = source_basis(service.store.snapshot(), service.store.project_dir)
        observed = service.call('authoring.observe', {**identity(state, 'current-consumer'),
            'settings': SETTINGS, 'camera': load(output / 'qualification-contract.json')['render']['camera'], 'timeout_seconds': 240})
        store_record(output, 'consumer-observation', observed)
        shutil.copy2(observed['image_path'], output / 'after.png')
        import mitsuba as mi
        raw = np.asarray(mi.Bitmap(str(Path(observed['image_path']).parent / 'linear.exr')), dtype=np.float64)
        values = {};checks = {}
        for item in IMAGE_CONTRACT:
            x, y, w, h = item['roi'];v = float(np.mean(raw[y:y+h, x:x+w] @ np.array([.2126, .7152, .0722])))
            values[item['id']] = v;checks[item['id'] + '_current_consumer_pass'] = item['bounds'][0] <= v <= item['bounds'][1]
        checks['render_did_not_change_source'] = before == source_basis(service.store.snapshot(), service.store.project_dir)
        checks['mesh_bytes_unchanged_after_reopen'] = meshes(service) == load(output / 'initial-meshes.json')
        exported = service.call('export.glb', {'path': str(output / 'corrected-room.glb'), 'candidate_only': True})
        store_record(output, 'export', exported)
        independent = compare_export(exported['path'], service.store.snapshot(), table(service))
        store_record(output, 'independent-export-consumer', independent)
        checks['independent_glb_preserves_table'] = all(independent['checks'].values())
        store_record(output, 'current-source', service.store.snapshot())
        result = {'phase': 'current_consumer_and_reopen_verified', 'checks': checks, 'values': values,
            'native_job_id': observed['job_id'], 'checkpoint_id': observed['checkpoint_id'],
            'source_revision': service.store.source['revision'], 'glb': exported['path'],
            'implementation_hash': implementation_hash(), 'original_goal_and_checks_retained': True,
            'full_P1_accepted': False, 'product_accepted': False}
        store_record(output, 'consumer-summary', result)
        if not all(checks.values()):raise AssertionError(checks)
        return result
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['setup', 'diagnose', 'apply', 'consumer'])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = globals()[args.action](args.output.resolve())
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':main()
