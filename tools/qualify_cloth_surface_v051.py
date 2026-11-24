"""Exercise one closed room curtain through ordinary owned authoring and consumers.

Each phase retains its actual requests, source snapshots, films and receipts.
Host reviews are external inputs written only after viewing the named images.
The producer, renderer, diagnosis and exporters are the existing Studio paths.
"""
from __future__ import annotations

import argparse
import copy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

import numpy as np
from PIL import Image

from imaginery.authoring_geometry import _read
from imaginery.meshes import active_geometry_parts, effective_material_id, topology_report
from imaginery.physics import scene_transforms
from imaginery.portability import verify_bundle
from imaginery.provenance import DependencyClosure, file_sha256, implementation_hash, source_basis
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, atomic_json, digest
from imaginery.surface_domain import read_surface_domain
from consume_asset_exports_v051 import compare_glb, compare_relocated_source, restore_archive


ROOT = Path(__file__).resolve().parents[1]
ENTITY, PART, MATERIAL, LIGHT = 'room-curtain', 'curtain', 'room-material-cloth', 'room-lamp-light'
WALLS = ['room-wall-' + side for side in ('front', 'back', 'left', 'right')]
PROCESS = uuid.uuid4().hex
SETTINGS = {'width': 640, 'height': 800, 'spp': 48, 'batch_spp': 16, 'seed': 173,
    'backend': 'mitsuba', 'device': 'cpu', 'integrator': 'path', 'max_depth': 5,
    'denoise': True, 'aov': False, 'threads': 2, 'memory_budget_bytes': 2000000000}
PREVIEW = {**SETTINGS, 'width': 480, 'height': 600, 'spp': 24, 'batch_spp': 8}
DIAG_SETTINGS = {key: value for key, value in SETTINGS.items()
                 if key not in {'threads', 'memory_budget_bytes'}}
DIAG_SETTINGS.update(width=384, height=480, spp=48, denoise=False, tile_size=256,
                     transparent_background=False, release_native_before_postprocess=True)
CAMERAS = {
    'front': {'position': [.55, 5.8, 1.57], 'target': [.55, 1.99, 1.57], 'up': [0, 0, 1], 'fov': 39},
    'back': {'position': [.55, -1.8, 1.57], 'target': [.55, 1.99, 1.57], 'up': [0, 0, 1], 'fov': 39},
    'grazing': {'position': [2.7, 3.7, 1.55], 'target': [.55, 1.99, 1.55], 'up': [0, 0, 1], 'fov': 42},
    'edge': {'position': [1.64, 2.042, 1.4], 'target': [1.3868, 2.0325, 1.4], 'up': [0, 0, 1], 'fov': 12, 'near_clip': .001},
    'room': {'position': [1.68, -1.472, 1.65], 'target': [0, .55, 1.1], 'up': [0, 0, 1], 'fov': 66},
}
LIGHTS = {
    'A': {'position': [-1.8, 4.6, 3.4], 'color': [1., .95, .86], 'intensity': 95.},
    'B': {'position': [2.5, -.3, 3.1], 'color': [.88, .95, 1.], 'intensity': 95.},
}
STROKES = [
    {'stroke_id': 'front-red-stripe', 'uv_path_m': [[.2, .75], [1.45, .75]],
     'radius_m': .035, 'opacity': 1, 'falloff': 'smoothstep', 'base_color': [.72, .022, .014]},
    {'stroke_id': 'back-gold-diagonal', 'uv_path_m': [[1.95, .45], [3.1, 1.7]],
     'radius_m': .035, 'opacity': 1, 'falloff': 'smoothstep', 'base_color': [.78, .48, .045]},
    {'stroke_id': 'front-satin-patch', 'uv_path_m': [[.82, 1.42]],
     'radius_m': .24, 'opacity': 1, 'falloff': 'smoothstep', 'roughness': .065},
    {'stroke_id': 'back-satin-patch', 'uv_path_m': [[2.52, 1.42]],
     'radius_m': .24, 'opacity': 1, 'falloff': 'smoothstep', 'roughness': .065},
]
ROIS = [('cloth', [75, 70, 234, 340]), ('stripe', [85, 130, 214, 85]), ('lower', [100, 280, 184, 100])]


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def retain(path, value):
    path = Path(path)
    if path.exists():
        raise FileExistsError('Retain the earlier attempt: ' + str(path))
    atomic_json(path, value)
    return value


def require(checks):
    failed = {key: value for key, value in checks.items() if not bool(value)}
    if failed:
        raise AssertionError(failed)


def record(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': file_sha256(path), 'bytes': path.stat().st_size}


def obj(source, identity=ENTITY):
    return next(row for row in source['entities'] if row['id'] == identity)


def part(source):
    return active_geometry_parts(obj(source))[0]


def domain(source, root):
    return read_surface_domain(root, part(source)['surface_domain'], entity_id=ENTITY, part_id=PART)


def maps(source, root):
    compiled = prepare_snapshot(source, root)
    p = part(compiled)
    material = compiled['materials'][effective_material_id(obj(compiled), p)]
    return {key: record(Path(root) / value['path']) for key, value in material.get('textures', {}).items()}, material


def binding(state, action=None):
    result = {'session_id': state['session_id'], 'base_revision': state['base_revision'],
              'expected_checkpoint': state['checkpoint_id']}
    if action is not None:
        result['action_id'] = action
    return result


def call(service, output, label, operation, arguments):
    retain(output / (label + '-request.json'), {'operation': operation, 'arguments': arguments})
    started = time.monotonic()
    try:
        result = service.call(operation, copy.deepcopy(arguments))
    except Exception as exc:
        retain(output / (label + '-error.json'), {'type': type(exc).__name__, 'detail': str(exc),
            'elapsed_seconds': time.monotonic() - started, 'source_revision': service.store.source['revision']})
        raise
    retain(output / (label + '-result.json'), result)
    retain(output / (label + '-timing.json'), {'elapsed_seconds': time.monotonic() - started,
        'process_instance': PROCESS, 'pid': os.getpid()})
    return result


def save_state(output, state):
    atomic_json(output / 'state.json', state)
    return state


def current(service, output):
    return service.call('authoring.read', {'session_id': load(output / 'state.json')['session_id']})


def edit(service, output, state, label, **arguments):
    result = call(service, output, label, 'authoring.edit', {**binding(state, label), **arguments})
    retain(output / (label + '-source.json'), service.store.snapshot())
    return save_state(output, result)


def observe(service, output, state, label, camera, settings=SETTINGS):
    before = service.store.snapshot()
    result = call(service, output, label, 'authoring.observe', {
        **binding(state, label), 'camera': camera, 'settings': settings, 'timeout_seconds': 600})
    job = service.manager.status(result['job_id'])
    raw = Path(job['output_dir']) / 'linear.exr'
    require({'native_completed': job['status'] == 'completed', 'raw_exists': raw.is_file(),
             'source_unchanged': before == service.store.snapshot()})
    shutil.copy2(result['image_path'], output / (label + '.png'))
    shutil.copy2(raw, output / (label + '.exr'))
    retain(output / (label + '-job.json'), job)
    retain(output / (label + '-observation.json'), {'image': record(output / (label + '.png')),
        'raw': record(output / (label + '.exr')), 'source_basis': source_basis(before, service.store.project_dir),
        'source_revision': before['revision'], 'implementation_hash': implementation_hash(),
        'session_id': result['session_id'], 'checkpoint_id': result['checkpoint_id'],
        'observation_id': result['observation']['id'], 'camera': camera, 'settings': settings})
    return save_state(output, result)


def _consumer_continuation_inputs(output):
    export = load(output / 'export-glb-result.json')
    paths = {
        'final_source': output / 'final-source.json',
        'export_glb_result': output / 'export-glb-result.json',
        'existing_glb': Path(export['path']),
        'existing_glb_receipt': Path(export['receipt_path']),
        'retained_consumer_failure': output / 'independent-glb.json',
        'embedded_materials': output / 'embedded-materials.json',
        'final_native_image': output / 'final-room.png',
        'final_native_raw': output / 'final-room.exr',
        'final_native_observation': output / 'final-room-observation.json',
        'diagnosis_repair': output / 'diagnosis/repair-summary.json',
        'fine_charts': output / 'fine-charts.json',
        'refinement_retention': output / 'refinement-retention.json',
    }
    return {name: record(path) for name, path in paths.items()}


def _validate_consumer_continuation(output, phase):
    if phase not in {'resume-consumers', 'reopen'}:
        raise ValueError('A consumer continuation cannot rebind an earlier qualification phase')
    continuation = load(output / 'consumer-continuation.json')
    contract = load(output / 'contract.json')
    old_harness = output / 'qualify_cloth_surface_v051.executed.py'
    original = load(output / 'final-source.json')
    require({
        'explicit_consumer_continuation': continuation.get('schema') == 'imaginery.cloth-consumer-continuation.v1',
        'only_consumer_tail_allowed': continuation.get('allowed_phases') == ['resume-consumers', 'reopen'],
        'original_contract_unchanged': continuation.get('original_contract') == record(output / 'contract.json'),
        'original_executed_harness_retained': continuation.get('original_harness') == record(old_harness)
            and file_sha256(old_harness) == contract['harness']['sha256'],
        'current_consumer_harness_pinned': continuation.get('current_harness') == record(__file__),
        'current_implementation_matches_original': continuation.get('implementation_hash')
            == implementation_hash() == contract['implementation_hash'],
        'retained_consumer_inputs_unchanged': continuation.get('retained_inputs') == _consumer_continuation_inputs(output),
        'original_final_source_unchanged': load(output / 'project/project.json') == original,
        'continuation_source_identity': continuation.get('source_id') == original['id']
            and continuation.get('source_revision') == original['revision']
            and continuation.get('source_digest') == digest(original),
        'earlier_phases_not_relabelled': continuation.get('earlier_phase_requalification_claimed') is False,
        'continuation_has_no_source_write': continuation.get('source_written') is False,
    })
    return continuation


def assert_basis(output, *, phase=None):
    contract = load(output / 'contract.json')
    require({'sealed_implementation': implementation_hash() == contract['implementation_hash']})
    if file_sha256(__file__) != contract['harness']['sha256']:
        _validate_consumer_continuation(output, phase)
    return contract


def chart_report(source, root):
    geometry = _read(part(source), root)
    d = domain(source, root)
    uv = np.asarray(d['uv_m'], dtype=np.float32)
    tri = uv[geometry['faces']].astype(float)
    e1, e2 = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    area = np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]) / 2
    chart_ids = list(d['chart_ids'])
    face_ids = np.asarray(d['face_chart_ids'])
    charts = []
    for chart_index, cid in enumerate(chart_ids):
        selected = geometry['faces'][face_ids == chart_index]
        coords = uv[np.unique(selected)]
        charts.append({'id': cid, 'faces': len(selected), 'bounds_m': [coords.min(0).tolist(), coords.max(0).tolist()]})
    topology = topology_report(geometry['vertices'], geometry['faces'])
    checks = {'six_distinct_charts': len(chart_ids) == 6,
        'every_triangle_has_nonzero_metric_area': bool(np.all(area > 0)),
        'finite_coordinates': bool(np.isfinite(uv).all()), 'closed_geometry': bool(topology['closed']),
        'metre_units': d['source_uv_units'] == 'metres' and d['metre_scale'] == [1., 1.]}
    require(checks)
    return {'checks': checks, 'domain_id': d['domain_id'], 'domain': copy.deepcopy(part(source)['surface_domain']),
        'vertices': len(geometry['vertices']), 'triangles': len(geometry['faces']), 'charts': charts,
        'minimum_metric_triangle_area_square_m': float(area.min()), 'topology': topology}


def start(output):
    output.mkdir(parents=True, exist_ok=False)
    retain(output / 'contract.json', {'schema': 'imaginery.cloth-surface-qualification.v1',
        'task_id': 'P2-CLOTH-SURFACE-01', 'goal_id': 'IS-MASTER-2026-11-22-R1',
        'implementation_hash': implementation_hash(), 'harness': record(__file__), 'process_instance': PROCESS,
        'settings': SETTINGS, 'preview_settings': PREVIEW, 'diagnosis_settings': DIAG_SETTINGS,
        'cameras': CAMERAS, 'lights': LIGHTS, 'strokes': STROKES,
        'geometry_edit_m': [.014, -.008, 0],
        'inspection_visibility': 'Temporarily hide four owned walls for dedicated cloth views; restore their exact visible values before final room render and export.',
        'full_P2_complete': False, 'product_accepted': False})
    service = StudioService(ProjectStore.create(output / 'project', 'Closed cloth surface qualification'))
    try:
        state = call(service, output, 'plan', 'authoring.create', {'producer': 'procedural',
            'producer_args': {'recipe': 'room', 'prefix': 'room'},
            'base_revision': service.store.source['revision'], 'action_id': 'cloth-plan'})
        state = call(service, output, 'blockout', 'authoring.advance', binding(state, 'cloth-blockout'))
        save_state(output, state)
        source = service.store.snapshot()
        retain(output / 'initial-source.json', source)
        retain(output / 'wall-visibility.json', {identity: obj(source, identity).get('visible', True) for identity in WALLS})
        state = edit(service, output, state, 'inspection-setup', patches=[
            *[{'target': 'entity:' + identity, 'patch': {'visible': False}} for identity in WALLS],
            {'target': 'light:' + LIGHT, 'patch': LIGHTS['A']}])
        p = part(service.store.snapshot())
        state = edit(service, output, state, 'bind-domain', surface_domains=[{
            'entity_id': ENTITY, 'part_id': PART, 'expected_mesh_sha256': p['artifact_sha256'],
            'uv_units': 'metres', 'metre_scale': [1, 1]}])
        retain(output / 'coarse-charts.json', chart_report(service.store.snapshot(), service.store.project_dir))
        state = observe(service, output, state, 'coarse-unpainted-front', CAMERAS['front'], PREVIEW)
        p = part(service.store.snapshot()); d = domain(service.store.snapshot(), service.store.project_dir)
        state = edit(service, output, state, 'paint-cloth', surface_strokes=[{
            'entity_id': ENTITY, 'part_id': PART, 'domain_id': d['domain_id'],
            'expected_domain_sha256': p['surface_domain']['sha256'], 'op': 'add', 'stroke': stroke} for stroke in STROKES])
        source = service.store.snapshot(); geometry = _read(part(source), service.store.project_dir)
        nu, nv = obj(source)['params']['room_authoring']['grid']
        center = (nv // 2) * (nu + 1) + nu // 2
        n = len(geometry['vertices']) // 2
        state = edit(service, output, state, 'nudge-paired-coarse-samples', geometry_edits=[{
            'entity_id': ENTITY, 'part_id': PART, 'expected_mesh_sha256': part(source)['artifact_sha256'],
            'vertex_indices': [center, n + center], 'displacement_m': [.014, -.008, 0]}])
        source = service.store.snapshot(); geometry = _read(part(source), service.store.project_dir)
        material_maps, material = maps(source, service.store.project_dir)
        retain(output / 'coarse-painted-source.json', source)
        retain(output / 'coarse-painted-domain.json', domain(source, service.store.project_dir))
        retain(output / 'coarse-painted-maps.json', material_maps)
        retain(output / 'coarse-painted-material.json', material)
        np.savez(output / 'coarse-painted-arrays.npz', **{key: geometry[key] for key in ('vertices', 'faces', 'uv')})
        state = observe(service, output, state, 'coarse-painted-front', CAMERAS['front'], PREVIEW)
        state = observe(service, output, state, 'coarse-painted-back', CAMERAS['back'], PREVIEW)
        return {'status': 'actual_coarse_review_required', 'state': str(output / 'state.json'),
                'images': ['coarse-unpainted-front.png', 'coarse-painted-front.png', 'coarse-painted-back.png']}
    finally:
        service.manager.close()


def review(output, review_file):
    assert_basis(output)
    supplied = load(review_file)
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = current(service, output)
        require({'review_binds_current_source': supplied['expected_checkpoint'] == state['checkpoint_id']
                 and supplied['base_revision'] == state['base_revision'], 'reviewer_supplied': bool(supplied.get('reviewer')),
                 'observations_supplied': bool(supplied.get('notes'))})
        result = call(service, output, 'review-' + state['checkpoint_id'], 'authoring.review', supplied)
        retain(output / ('host-review-' + state['checkpoint_id'] + '.json'), supplied)
        return save_state(output, result)
    finally:
        service.manager.close()


def advance(output):
    assert_basis(output)
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = current(service, output)
        require({'actual_host_review_permits_advance': state['can_advance']})
        stage = state['producer']['next_stage']; label = stage.replace(':', '-')
        before = service.store.snapshot()
        state = call(service, output, label, 'authoring.advance', binding(state, 'cloth-' + label))
        require({'stage_completed': state['stage'] == stage, 'relations_pass': state['spatial_report']['status'] == 'pass'})
        save_state(output, state)
        source = service.store.snapshot(); retain(output / (label + '-source.json'), source)
        if state['producer_complete']:
            coarse = load(output / 'coarse-painted-source.json'); old_d = load(output / 'coarse-painted-domain.json')
            d = domain(source, service.store.project_dir); geometry = _read(part(source), service.store.project_dir)
            mapping = obj(source)['params']['room_authoring']['refinement']['coarse_to_fine']
            with np.load(output / 'coarse-painted-arrays.npz') as original:
                exact = bool(np.array_equal(geometry['vertices'][mapping], original['vertices']))
            material_maps, material = maps(source, service.store.project_dir)
            original_maps = load(output / 'coarse-painted-maps.json')
            chunk = next(row for row in state['producer']['chunks'] if row['id'] == state['producer']['executed_chunk_id'])
            allowed = set(chunk.get('writes', []))
            protected = [entity for entity in before['entities'] if entity['id'] not in allowed]
            n = len(geometry['vertices']) // 2
            gap = geometry['vertices'][:n] - geometry['vertices'][n:]
            checks = {'coarse_geometry_samples_exact': exact,
                'paint_stack_exact': obj(source)['params']['surface_paint'] == obj(coarse)['params']['surface_paint'],
                'domain_id_exact': d['domain_id'] == old_d['domain_id'], 'chart_ids_exact': d['chart_ids'] == old_d['chart_ids'],
                'coarse_metric_coordinates_exact': bool(np.array_equal(np.asarray(d['uv_m'], np.float32)[mapping], np.asarray(old_d['uv_m'], np.float32))),
                'compiled_paint_maps_exact': {k: v['sha256'] for k, v in material_maps.items()} == {k: v['sha256'] for k, v in original_maps.items()},
                'source_materials_exact': source['materials'] == coarse['materials'],
                'protected_entities_exact': all(obj(source, entity['id']) == entity for entity in protected),
                'thickness_3_mm': bool(np.allclose(gap[:, 1], .003, atol=.0000001) and np.max(np.abs(gap[:, [0, 2]])) == 0),
                'original_two_relations_pass': state['spatial_report']['status'] == 'pass' and len(state['spatial_relations']) == 2}
            require(checks)
            retain(output / 'refinement-retention.json', {'passed': True, 'checks': checks,
                'preserved_coarse_samples': len(mapping), 'source_revision': source['revision'],
                'protected_entity_ids': [entity['id'] for entity in protected],
                'spatial_report': state['spatial_report'], 'producer': state['producer']})
            retain(output / 'fine-charts.json', chart_report(source, service.store.project_dir))
            retain(output / 'fine-domain.json', d)
            np.savez(output / 'fine-arrays.npz', **{key: geometry[key] for key in ('vertices', 'faces', 'uv')})
            state = observe(service, output, state, 'fine-front-light-A', CAMERAS['front'])
            state = observe(service, output, state, 'fine-grazing-light-A', CAMERAS['grazing'])
            state = observe(service, output, state, 'fine-edge-light-A', CAMERAS['edge'])
            state = edit(service, output, state, 'inspection-light-B', patches=[{'target': 'light:' + LIGHT, 'patch': LIGHTS['B']}])
            state = observe(service, output, state, 'fine-back-light-B', CAMERAS['back'])
            state = observe(service, output, state, 'fine-front-light-B', CAMERAS['front'])
            state = edit(service, output, state, 'restore-inspection-light-A', patches=[{'target': 'light:' + LIGHT, 'patch': LIGHTS['A']}])
            state = observe(service, output, state, 'fine-reference', CAMERAS['front'], DIAG_SETTINGS)
            return {'status': 'detail_consumed_diagnosis_ready', 'state': str(output / 'state.json'), 'checks': checks}
        state = observe(service, output, state, label + '-front', CAMERAS['front'], PREVIEW)
        return {'status': 'actual_structure_review_required', 'state': str(output / 'state.json'), 'image': label + '-front.png'}
    finally:
        service.manager.close()


def raw(path):
    import mitsuba as mi
    values = np.array(mi.Bitmap(str(path)), dtype=np.float64, copy=True)
    require({'finite_raw_film': bool(np.isfinite(values).all())})
    return values


def roi_values(path):
    values = raw(path)
    require({'declared_raw_dimensions': values.shape == (480, 384, 3)})
    return {name + '-' + channel: float(values[y:y+h, x:x+w, index].mean(dtype=np.float64))
        for name, (x, y, w, h) in ROIS for index, channel in enumerate(('red', 'green', 'blue'))}


def copy_measurement(folder, label, measurement):
    artifacts = {row['kind']: row for row in measurement['artifacts']}
    for kind, suffix in [('png', '.png'), ('linear_exr', '.exr')]:
        item = artifacts[kind]
        require({'measurement_hash_matches': file_sha256(item['path']) == item['sha256']})
        shutil.copy2(item['path'], folder / (label + suffix))


def diagnose(output):
    assert_basis(output)
    folder = output / 'diagnosis'; folder.mkdir(exist_ok=False)
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = current(service, output); reference = service.store.snapshot()
        measured = roi_values(output / 'fine-reference.exr')
        observations = []
        for name, roi in ROIS:
            for channel in ('red', 'green', 'blue'):
                value = measured[name + '-' + channel]; margin = max(.002, abs(value) * .04)
                observations.append({'id': name + '-' + channel, 'kind': 'image_roi', 'roi': roi,
                    'metric': 'mean_linear_' + channel, 'bounds': [max(0, value - margin), value + margin],
                    'role': 'Reference cloth appearance sealed before the controlled light fault'})
        transforms, _ = scene_transforms(reference)
        for identity in (ENTITY, 'room-curtain-rod', 'room-table-top'):
            observations.append({'id': 'anchor-' + identity, 'entity_id': identity, 'local_point': [0, 0, 0],
                'expected_world': transforms[identity][:3, 3].tolist(), 'tolerance_m': .000001, 'role': 'Protected geometry anchor'})
        contract = {'render': {'camera': CAMERAS['front'], 'settings': DIAG_SETTINGS,
                    'time': reference['timeline']['time'], 'evaluate': reference['timeline'].get('evaluate', False)},
            'observations': observations, 'reference_values': measured, 'reference': record(output / 'fine-reference.exr'),
            'fault': {'target': 'light:' + LIGHT, 'field': 'intensity', 'value': 760.},
            'selected_repair': {'target': 'light:' + LIGHT, 'field': 'intensity', 'value': LIGHTS['A']['intensity']},
            'sealed_before_fault': True, 'unique_cause_claimed': False}
        retain(folder / 'contract.json', contract); retain(folder / 'reference-source.json', reference)
        state = edit(service, folder, state, 'inject-light-fault', patches=[{'target': 'light:' + LIGHT, 'patch': {'intensity': 760.}}])
        save_state(output, state); fault = service.store.snapshot()
        diagnosis = call(service, folder, 'create', 'diagnosis.create', {
            'authoring': binding(state), 'observations': observations, 'render': contract['render']})
        copy_measurement(folder, 'fault', diagnosis['baseline']['measurement'])
        trials = {}
        for name, patch in [
            ('material-control', {'target': 'material:' + MATERIAL, 'field': 'roughness', 'value': .1}),
            ('light-repair', contract['selected_repair']),
        ]:
            trial = call(service, folder, name, 'diagnosis.probe', {'diagnosis_id': diagnosis['id'], 'patch': patch})
            copy_measurement(folder, name, trial['measurement']); trials[name] = trial
            require({'private_probe_preserves_source': service.store.snapshot() == fault})
        checks = {'fault_outside_sealed_bounds': any(not row['passed'] for row in diagnosis['baseline']['checks']),
            'material_control_fails_sealed_bounds': trials['material-control']['passed'] is False,
            'light_repair_passes_sealed_bounds': trials['light-repair']['passed'] is True,
            'probes_preserve_live_source': service.store.snapshot() == fault}
        require(checks)
        return retain(folder / 'prepare-summary.json', {'checks': checks, 'diagnosis_id': diagnosis['id'],
            'trial_id': trials['light-repair']['id'], 'contract_sha256': file_sha256(folder / 'contract.json'),
            'review_images': [record(output / 'fine-reference.png'), *[record(folder / (name + '.png')) for name in ('fault', 'material-control', 'light-repair')]],
            'source_revision': state['base_revision'], 'checkpoint_id': state['checkpoint_id'], 'actual_host_review_required': True})
    finally:
        service.manager.close()


def repair(output, review_file):
    assert_basis(output)
    folder = output / 'diagnosis'; summary = load(folder / 'prepare-summary.json')
    supplied = load(review_file); contract = load(folder / 'contract.json')
    expected = {row['path']: row['sha256'] for row in summary['review_images']}
    require({'actual_reviewer': bool(supplied.get('reviewer')) and bool(supplied.get('observations')),
        'selected_measured_repair': supplied.get('selected_trial') == 'light-repair',
        'all_actual_images_bound': {row['path']: row['sha256'] for row in supplied.get('images', [])} == expected,
        'images_unchanged': all(file_sha256(path) == sha for path, sha in expected.items()),
        'original_bounds_unchanged': file_sha256(folder / 'contract.json') == summary['contract_sha256']})
    retain(folder / 'host-review.json', supplied)
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = current(service, output)
        require({'fault_checkpoint_current': state['checkpoint_id'] == summary['checkpoint_id']})
        request = {'diagnosis_id': summary['diagnosis_id'], 'trial_id': summary['trial_id'], 'apply': True,
            'authoring': binding(state, 'cloth-apply-measured-light-repair')}
        repaired = call(service, folder, 'apply', 'diagnosis.repair', request)
        source = service.store.snapshot()
        replay = call(service, folder, 'replay', 'diagnosis.repair', request)
        state = current(service, output); save_state(output, state)
        state = observe(service, output, state, 'fine-repaired', CAMERAS['front'], DIAG_SETTINGS)
        reference = load(folder / 'reference-source.json'); measured = roi_values(output / 'fine-repaired.exr')
        checks = {'applied_through_original_owned_session': repaired['applied'] is True and repaired['application']['session_id'] == state['session_id'],
            'complete_original_contract_passed': repaired['passed'] is True and all(row['passed'] for row in repaired['checks']),
            'all_current_roi_bounds_pass': all(row['bounds'][0] <= measured[row['id']] <= row['bounds'][1]
                for row in contract['observations'] if row.get('kind') == 'image_roi'),
            'geometry_and_paint_unchanged': source['entities'] == reference['entities'],
            'source_materials_unchanged': source['materials'] == reference['materials'],
            'reference_lights_restored': source['lights'] == reference['lights'],
            'replay_idempotent': replay.get('idempotent') is True and source == service.store.snapshot(),
            'raw_reference_reproduced': bool(np.array_equal(raw(output / 'fine-reference.exr'), raw(output / 'fine-repaired.exr')))}
        require(checks)
        return retain(folder / 'repair-summary.json', {'passed': True, 'checks': checks,
            'implementation_hash': implementation_hash(), 'source_revision': state['base_revision'], 'roi_values': measured,
            'host_review_sha256': file_sha256(folder / 'host-review.json'), 'unique_cause_claimed': False})
    finally:
        service.manager.close()


def embedded_materials(source, root, path):
    from pygltflib import GLTF2
    import mitsuba as mi
    document = GLTF2().load(str(path)); binary = document.binary_blob()
    material_maps, material = maps(source, root)
    primitives = [p for mesh in document.meshes for p in mesh.primitives]
    selected = [p for p in primitives if (p.extras or {}).get('source_entity_id') == ENTITY
                and (p.extras or {}).get('source_part_id') == PART]
    require({'one_owned_cloth_primitive': len(selected) == 1})
    primitive = selected[0]
    exported_material_id = (document.materials[primitive.material].extras or {}).get('imaginery_material_id')
    pbr = document.materials[primitive.material].pbrMetallicRoughness
    checks = {'private_material_isolated': sum(p.material == primitive.material for p in primitives) == 1,
        'private_material_derived': isinstance(exported_material_id, str) and exported_material_id not in source['materials'],
        'base_color_factor_is_one': pbr.baseColorFactor[:3] == [1., 1., 1.],
        'roughness_factor_is_one': pbr.roughnessFactor == 1.}
    rows = {}
    for channel, info, component in [('base_color', pbr.baseColorTexture, None), ('roughness', pbr.metallicRoughnessTexture, 1)]:
        image = document.images[document.textures[info.index].source]; view = document.bufferViews[image.bufferView]
        payload = binary[(view.byteOffset or 0):(view.byteOffset or 0) + view.byteLength]
        actual = np.asarray(Image.open(io.BytesIO(payload)).convert('RGB'))
        spec = material['textures'][channel]
        source_path = Path(material_maps[channel]['path'])
        if source_path.suffix.lower() == '.exr':
            expected = np.asarray(mi.Bitmap(str(source_path)), dtype=np.float32)
        else:
            expected = np.asarray(Image.open(source_path), dtype=np.float32) / 255
        if component is not None:
            actual = actual[:, :, component]
            if expected.ndim == 3:
                expected = expected[:, :, 0]
            # Scalar EXR is retained through the exporter's declared 16-bit
            # intermediate, followed by the glTF 8-bit scalar channel.
            expected = np.clip(np.rint(expected * 65535), 0, 65535) / 65535
        elif str(spec.get('color_space', 'linear')).lower() == 'srgb':
            expected = np.where(expected <= .04045, expected / 12.92, ((expected + .055) / 1.055) ** 2.4)
        expected = np.clip(expected.astype(float) * np.asarray(material.get('texture_factors', {}).get(channel, 1)),
                           .001 if channel == 'roughness' else 0, 1)
        if channel == 'base_color':
            expected = np.where(expected <= .0031308, expected * 12.92, 1.055 * expected ** (1 / 2.4) - .055)
        quantized = np.clip(np.rint(expected * 255), 0, 255).astype(np.uint8)
        checks[channel + '_embedded_pixels_exact'] = bool(np.array_equal(actual, quantized))
        transform = (info.extensions or {}).get('KHR_texture_transform', {})
        expected_transform = {'scale': spec.get('uv_scale', [1, 1]), 'offset': spec.get('uv_offset', [0, 0]), 'rotation': 0.}
        observed_transform = {key: transform.get(key, value) for key, value in [('scale', [1, 1]), ('offset', [0, 0]), ('rotation', 0.)]}
        checks[channel + '_texture_transform_exact'] = observed_transform == expected_transform
        sampler = document.samplers[document.textures[info.index].sampler]
        checks[channel + '_sampling_exact'] = (sampler.wrapS == sampler.wrapT == 33071
            and sampler.magFilter == 9729 and sampler.minFilter in (9729, 9985, 9987))
        rows[channel] = {'actual_shape': list(actual.shape), 'expected_shape': list(quantized.shape),
            'maximum_encoded_channel_error': int(np.abs(actual.astype(int) - quantized.astype(int)).max()),
            'texture_transform': observed_transform, 'source_map': material_maps[channel]}
    require(checks)
    return {'passed': True, 'checks': checks, 'channels': rows, 'source_material': material,
        'source_entity_id': ENTITY, 'source_part_id': PART, 'exported_material_id': exported_material_id,
        'quantization': '8-bit PNG: RGB sRGB and roughness linear; scalar EXR uses the declared 16-bit intermediate'}


def room_reader_projection(source, root):
    """Expose retained wall/frame PLYs to the existing static asset reader.

    This changes only the reader's in-memory kind labels. It does not compile,
    regenerate, exclude, or rewrite geometry or source. The original semantic
    kinds and the validated parametric source descriptors remain in the proof.
    """
    original = copy.deepcopy(source)
    projected = copy.deepcopy(source)
    root = Path(root).resolve()
    changes = []
    kinds = {entity['id']: entity['kind'] for entity in source['entities']}
    for entity in projected['entities']:
        if entity['kind'] == 'mesh':
            continue
        geometry = entity.get('geometry') or {}
        descriptor = geometry.get('source') or {}
        require({
            'bounded_parametric_room_kind': entity['kind'] in {'wall', 'frame'},
            'retained_ink_source_mesh': geometry.get('engine') == 'ink-source-mesh',
            'retained_source_kind': geometry.get('source_kind') == entity['kind']
                and descriptor.get('kind') == entity['kind'],
            'retained_source_identity': geometry.get('source_entity_id') == entity['id']
                and descriptor.get('id') == entity['id'],
            'retained_source_parameters': descriptor.get('params') == entity.get('params'),
            'active_retained_parts': bool(geometry.get('parts')) and geometry.get('render_parts') is not False,
        })
        files = []
        for retained_part in geometry['parts']:
            path = (root / str(retained_part.get('path', ''))).resolve()
            require({'retained_part_is_native_ply': path.suffix.lower() == '.ply' and path.is_file(),
                     'retained_part_is_local': path.is_relative_to(root),
                     'retained_part_owner': retained_part.get('source_entity_id') == entity['id']})
            files.append(record(path))
        changes.append({'entity_id': entity['id'], 'original_kind': entity['kind'],
                        'reader_kind': 'mesh', 'retained_parts': files,
                        'source_descriptor': copy.deepcopy(descriptor)})
        entity['kind'] = 'mesh'
    restored = copy.deepcopy(projected)
    for entity in restored['entities']:
        entity['kind'] = kinds[entity['id']]
    require({'source_argument_unchanged': source == original,
             'only_reader_kind_labels_changed': restored == original})
    return projected, {'schema': 'imaginery.room-ply-reader-projection.v1',
        'source_digest': digest(original), 'original_entity_kinds': kinds,
        'kind_changes': changes, 'source_written': False,
        'geometry_transforms_materials_and_domains_unchanged': restored == original,
        'excluded_entity_ids': [], 'consumer': 'unchanged consume_asset_exports_v051 static PLY reader'}


def room_glb_comparison(source, root, glb_path, material_proof):
    require({'embedded_material_proof_passes': material_proof.get('passed') is True
        and all(material_proof.get('checks', {}).values()),
        'embedded_material_owner_matches': material_proof.get('source_entity_id') == ENTITY
            and material_proof.get('source_part_id') == PART})
    before = copy.deepcopy(source)
    projected, projection = room_reader_projection(source, root)
    original_material = obj(projected)['material']
    obj(projected)['material'] = material_proof['exported_material_id']
    independent = compare_glb(projected, root, glb_path)
    projection['material_alias'] = {'entity_id': ENTITY, 'part_id': PART,
        'source_material_id': original_material,
        'exported_material_id': material_proof['exported_material_id'],
        'embedded_material_proof_digest': digest(material_proof)}
    obj(projected)['material'] = original_material
    for entity in projected['entities']:
        entity['kind'] = projection['original_entity_kinds'][entity['id']]
    require({'comparison_preserved_original_source': source == before == projected})
    projection['complete_source_restored_after_read'] = True
    return independent, projection


def _bundle_portable(service, output, final):
    bundle = call(service, output, 'export-portable', 'project.bundle', {
        'path': str(output / 'cloth-room.imaginery.zip'), 'candidate_only': True})
    retain(output / 'portable-bundle-verification.json', verify_bundle(bundle['path']))
    relocated = output / 'portable-project'
    require({'fresh_portable_destination': not relocated.exists()})
    restore_archive(bundle['path'], relocated)
    require({'exports_preserve_current_source': final == service.store.snapshot()})


def _complete_consumer_tail(output, final, independent, continuation=None):
    child = subprocess.run([sys.executable, str(Path(__file__).resolve()), 'reopen', '--output', str(output)],
        capture_output=True, text=True, cwd=ROOT, env=os.environ.copy(), timeout=600)
    retain(output / 'fresh-process.json', {'exit_code': child.returncode, 'stdout': child.stdout, 'stderr': child.stderr,
        'parent_process': PROCESS})
    require({'fresh_process_passes': child.returncode == 0})
    result = {'schema': 'imaginery.cloth-surface-proof.v1',
        'implementation_hash': implementation_hash(), 'source_revision': final['revision'],
        'results': {'closed_cloth_metric_charts': all(load(output / 'fine-charts.json')['checks'].values()),
            'cloth_paint_and_geometry_refinement_retention': load(output / 'refinement-retention.json')['passed'],
            'cloth_native_glb_portable_agreement': independent['passed'] and load(output / 'portable-reopen-summary.json')['passed'],
            'cloth_multiview_causal_repair': load(output / 'diagnosis/repair-summary.json')['passed']},
        'native_images': [path.name for path in sorted(output.glob('*.png'))],
        'final_visual_review_supplied': False, 'full_P2_complete': False, 'product_accepted': False,
        'scope': 'Measured one closed cloth source through owned paint, paired geometry edit, room producer refinement, current native/GLB/portable consumers and controlled illumination diagnosis. Actual dedicated image reviews are separately retained.'}
    if continuation is not None:
        result['consumer_continuation'] = record(output / 'consumer-continuation.json')
        result['independent_glb_report'] = record(output / 'independent-glb-corrected.json')
        result['original_failed_consumer_preserved'] = record(output / 'independent-glb.json')
        result['earlier_phase_harness'] = continuation['original_harness']
        result['consumer_phase_harness'] = continuation['current_harness']
    return retain(output / 'qualification-summary.json', result)


def finish(output):
    assert_basis(output)
    require({'diagnosis_repaired': load(output / 'diagnosis/repair-summary.json')['passed']})
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = current(service, output); visibility = load(output / 'wall-visibility.json')
        state = edit(service, output, state, 'restore-room-visibility', patches=[
            {'target': 'entity:' + identity, 'patch': {'visible': value}} for identity, value in visibility.items()])
        state = observe(service, output, state, 'final-room', CAMERAS['room'], {**SETTINGS, 'width': 640, 'height': 480})
        final = service.store.snapshot(); retain(output / 'final-source.json', final)
        retain(output / 'final-domain.json', domain(final, service.store.project_dir))
        material_maps, _ = maps(final, service.store.project_dir); retain(output / 'final-material-maps.json', material_maps)
        glb = call(service, output, 'export-glb', 'export.glb', {'path': str(output / 'cloth-room.glb'), 'candidate_only': True})
        material_proof = embedded_materials(final, service.store.project_dir, glb['path'])
        retain(output / 'embedded-materials.json', material_proof)
        independent, projection = room_glb_comparison(final, service.store.project_dir, glb['path'], material_proof)
        retain(output / 'room-consumer-projection.json', projection)
        retain(output / 'independent-glb.json', independent)
        require({'independent_glb_passes': independent['passed']})
        _bundle_portable(service, output, final)
    finally:
        service.manager.close()
    return _complete_consumer_tail(output, final, independent)


def resume_consumers(output):
    """Continue only the retained post-render static-reader compatibility failure."""
    contract = load(output / 'contract.json')
    final = load(output / 'final-source.json')
    failed = load(output / 'independent-glb.json')
    glb = load(output / 'export-glb-result.json')
    material_proof = load(output / 'embedded-materials.json')
    observation = load(output / 'final-room-observation.json')
    old_harness = output / 'qualify_cloth_surface_v051.executed.py'
    required_failure = {'code': 'independent_consumer_error', 'type': 'ValueError',
        'detail': 'Every visible source part must be an explicit native PLY: room-wall-front'}
    require({
        'same_original_application': implementation_hash() == contract['implementation_hash'],
        'original_executed_harness_available': file_sha256(old_harness) == contract['harness']['sha256'],
        'explicit_new_consumer_harness': file_sha256(__file__) != contract['harness']['sha256'],
        'only_known_reader_kind_failure': failed.get('passed') is False
            and failed.get('parts') == [] and failed.get('failures') == [required_failure],
        'existing_glb_matches_export_receipt': all(
            record(glb['path'])[key] == glb['result'][key] for key in ('path', 'bytes', 'sha256')),
        'existing_glb_matches_failed_consumer': record(glb['path']) == failed['artifact'],
        'export_uses_final_revision': glb['revision'] == final['revision'],
        'original_final_source_is_current': load(output / 'project/project.json') == final,
        'native_basis_is_current': observation['implementation_hash'] == implementation_hash()
            and observation['source_revision'] == final['revision']
            and observation['source_basis'] == source_basis(final, output / 'project'),
        'native_pixels_unchanged': record(output / 'final-room.png') == observation['image']
            and record(output / 'final-room.exr') == observation['raw'],
        'original_diagnosis_passed': load(output / 'diagnosis/repair-summary.json')['passed'] is True,
        'original_refinement_passed': load(output / 'refinement-retention.json')['passed'] is True,
        'original_charts_passed': all(load(output / 'fine-charts.json')['checks'].values()),
        'consumer_tail_not_previously_published': not (output / 'qualification-summary.json').exists(),
    })
    room_reader_projection(final, output / 'project')
    continuation = {
        'schema': 'imaginery.cloth-consumer-continuation.v1',
        'implementation_hash': implementation_hash(), 'allowed_phases': ['resume-consumers', 'reopen'],
        'original_contract': record(output / 'contract.json'), 'original_harness': record(old_harness),
        'current_harness': record(__file__), 'retained_inputs': _consumer_continuation_inputs(output),
        'source_id': final['id'], 'source_revision': final['revision'], 'source_digest': digest(final),
        'reason': 'The prior static asset reader requires kind=mesh even for retained native PLY parts. Read-only projections validate existing wall/frame source descriptors and expose their PLYs without changing geometry or project source. Continue only independent consumers and portable reopen.',
        'source_written': False, 'earlier_phase_requalification_claimed': False,
    }
    retain(output / 'consumer-continuation.json', continuation)
    assert_basis(output, phase='resume-consumers')
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        require({'opened_source_unchanged': service.store.snapshot() == final})
        current_material_proof = embedded_materials(final, service.store.project_dir, glb['path'])
        require({'existing_material_evidence_reproduced': current_material_proof == material_proof})
        retain(output / 'embedded-materials-revalidated.json', current_material_proof)
        independent, projection = room_glb_comparison(final, service.store.project_dir, glb['path'], material_proof)
        retain(output / 'room-consumer-projection-corrected.json', projection)
        retain(output / 'independent-glb-corrected.json', independent)
        require({'corrected_independent_glb_passes': independent['passed']})
        _bundle_portable(service, output, final)
    finally:
        service.manager.close()
    return _complete_consumer_tail(output, final, independent, continuation)


def reopen(output):
    contract = assert_basis(output, phase='reopen'); project = output / 'portable-project'
    service = StudioService(ProjectStore.open(project))
    try:
        original = load(output / 'final-source.json'); source = service.store.snapshot()
        original_reader, original_projection = room_reader_projection(original, output / 'project')
        relocated_reader, relocated_projection = room_reader_projection(source, project)
        comparison = compare_relocated_source(original_reader, output / 'project', relocated_reader, project)
        comparison['checks']['original_semantic_kinds_preserved'] = (
            original_projection['original_entity_kinds'] == relocated_projection['original_entity_kinds'])
        comparison['passed'] = comparison['passed'] and comparison['checks']['original_semantic_kinds_preserved']
        retain(output / 'portable-room-reader-projection.json', {
            'original': original_projection, 'relocated': relocated_projection,
            'semantic_kinds_preserved': comparison['checks']['original_semantic_kinds_preserved'],
            'source_written': False})
        retain(output / 'portable-source-comparison.json', comparison)
        original_maps = load(output / 'final-material-maps.json'); current_maps, _ = maps(source, project)
        closure = DependencyClosure(source, project)
        # The ordinary render job supports a read-only camera override; no live
        # authoring session is copied into the portable delivery.
        job_id = service.manager.submit(source, project, {**SETTINGS, 'width': 640, 'height': 480}, camera_override=CAMERAS['room'])
        job = service.manager.wait(job_id, timeout=600); retain(output / 'portable-native-job.json', job)
        require({'portable_native_completed': job['status'] == 'completed'})
        frame = service.call('frame.observe', {'job_id': job_id})
        shutil.copy2(frame['image_path'], output / 'portable-room.png')
        shutil.copy2(Path(job['output_dir']) / 'linear.exr', output / 'portable-room.exr')
        checks = {'independent_source_comparison': comparison['passed'],
            'paint_stack_exact': obj(source)['params']['surface_paint'] == obj(original)['params']['surface_paint'],
            'maps_rebuilt_exact': {k: v['sha256'] for k, v in current_maps.items()} == {k: v['sha256'] for k, v in original_maps.items()},
            'all_dependencies_relocated': all(Path(path).is_relative_to(project) for path in closure.records),
            'png_bytes_exact': file_sha256(output / 'portable-room.png') == file_sha256(output / 'final-room.png'),
            'raw_film_exact': bool(np.array_equal(raw(output / 'portable-room.exr'), raw(output / 'final-room.exr'))),
            'different_interpreter_instance': PROCESS != contract['process_instance'],
            'same_application': implementation_hash() == contract['implementation_hash'],
            'source_unchanged': source == service.store.snapshot()}
        require(checks)
        return retain(output / 'portable-reopen-summary.json', {'passed': True, 'checks': checks,
            'pid': os.getpid(), 'process_instance': PROCESS, 'implementation_hash': implementation_hash(),
            'active_authoring_session_relocation_tested': False})
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['start', 'review', 'advance', 'diagnose', 'repair', 'finish', 'reopen', 'resume-consumers'])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--review', type=Path)
    args = parser.parse_args(); output = args.output.resolve()
    os.environ['IMAGINERY_RESOURCE_STATE'] = str(output / 'resources')
    function = globals()[args.phase.replace('-', '_')]
    result = function(output, args.review) if args.phase in {'review', 'repair'} else function(output)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=lambda value: bool(value) if isinstance(value, np.bool_) else str(value)))


if __name__ == '__main__':
    main()
