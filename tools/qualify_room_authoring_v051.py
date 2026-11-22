"""Retain a real room continuation, native frames and independent GLB checks.

Run create, inspect the actual images, then edit. Pause/reopen are separate
process invocations. Supply a host-written review JSON before each advance.
The probe never invents review notes or final product acceptance. The final
audit qualifies only the explicitly recorded continuation and consumer checks.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

import numpy as np

from imaginery.authoring_geometry import _read
from imaginery.authoring_session import AuthoringSession
from imaginery.provenance import implementation_hash, source_basis
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json, digest
from probe_spatial_authoring_v051 import _glb_accessor, _glb_instances, _source_world


PREFIX = 'room'
TABLE = PREFIX + '-table-top'
DOOR = PREFIX + '-door-leaf'
LIGHT = PREFIX + '-lamp-light'
RELATION_IDS = {PREFIX + '-door-table', PREFIX + '-curtain-window-sill'}
HERO = {'position': [1.68, -1.472, 1.65], 'target': [0, .55, 1.1],
        'up': [0, 0, 1], 'fov': 66}
DETAIL = {'position': [2.05, -1.35, 1.48], 'target': [.72, .4, .75],
          'up': [0, 0, 1], 'fov': 47}
PREVIEW = {'width': 384, 'height': 288, 'spp': 8, 'batch_spp': 4,
           'seed': 173, 'backend': 'mitsuba', 'device': 'cpu',
           'max_depth': 4, 'denoise': False, 'aov': False}
FINAL = {**PREVIEW, 'width': 960, 'height': 720, 'spp': 128, 'batch_spp': 32, 'max_depth': 6}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def application_sources():
    root = Path(__file__).resolve().parents[1]
    return {str(path.relative_to(root)): sha(path) for path in sorted((root / 'app' / 'imaginery').iterdir())
            if path.suffix in {'.py', '.cpp'} and path.is_file()}


def identity(state, action_id, **extra):
    return dict(session_id=state['session_id'], base_revision=state['base_revision'],
                expected_checkpoint=state['checkpoint_id'], action_id=action_id, **extra)


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def entity(service, entity_id):
    return next(row for row in service.store.snapshot()['entities'] if row['id'] == entity_id)


def geometry(service, entity_id=TABLE):
    return _read(entity(service, entity_id)['geometry'], service.store.project_dir)


def geometry_manifest(service):
    rows = {}
    for item in service.store.snapshot()['entities']:
        ref = item.get('geometry', {})
        if ref.get('path'):
            path = service.store.resolve(ref['path'])
            rows[item['id']] = {'geometry': copy.deepcopy(ref), 'sha256': sha(path)}
    return rows


def save_arrays(path, values):
    np.savez(path, **{key: value for key, value in values.items() if isinstance(value, np.ndarray)})


def open_service(output):
    return StudioService(ProjectStore.open(output / 'project'))


def current(service, output):
    saved = load(output / 'state.json')
    return service.call('authoring.read', {'session_id': saved['session_id']})


def save_state(output, state):
    atomic_json(output / 'state.json', state)


def record(output, name, result):
    result = {**result, 'probe_sha256': sha(__file__),
              'implementation_hash': implementation_hash(),
              'final_acceptance_supplied': False}
    atomic_json(output / (name + '-summary.json'), result)
    return result


def capture(service, output, state, label, camera=HERO, settings=PREVIEW):
    observed = service.call('authoring.observe', identity(state, 'capture-' + label,
        camera=copy.deepcopy(camera), settings=copy.deepcopy(settings), timeout_seconds=240))
    atomic_json(output / (label + '.json'), observed)
    shutil.copy2(observed['image_path'], output / (label + '.png'))
    atomic_json(output / (label + '-source.json'), service.store.snapshot())
    save_arrays(output / (label + '-table.npz'), geometry(service))
    if sha(output / (label + '.png')) != observed['observation']['image_sha256']:
        raise AssertionError('The delivered native image differs from its observation')
    save_state(output, observed)
    return observed


def require_checks(checks):
    if not all(checks.values()):
        raise AssertionError({key: value for key, value in checks.items() if not value})


def room_guards_pass(state):
    report = state['spatial_report']
    rows = report['checks']
    return (report['status'] == 'pass' and {row['id'] for row in rows} == RELATION_IDS
            and all(row['status'] == 'pass' for row in rows))


def assert_edited_table_retained(service, output):
    with np.load(output / 'edited-table.npz') as saved:
        now = geometry(service)
        checks = {name + '_unchanged': bool(np.array_equal(saved[name], now[name]))
                  for name in ('vertices', 'faces', 'uv')}
    expected = load(output / 'edited-table-fingerprint.json')
    checks['edited_geometry_bytes_unchanged'] = geometry_manifest(service)[TABLE] == expected
    require_checks(checks)
    return checks


def create(output, **unused):
    if (output / 'project' / 'project.json').exists():
        raise ValueError('Create requires a new directory; prior evidence is retained')
    atomic_json(output / 'application-sources-before.json', application_sources())
    service = StudioService(ProjectStore.create(output / 'project', 'Continuous room authoring'))
    try:
        service.call('workflow.configure', {'goal': {
            'intent': 'Build one editable room, retain a local tabletop edit across producer chunks, '
                      'measure the door opening and reopen/render/export the same source.',
            'required_parts': [TABLE, DOOR, PREFIX + '-chair-seat', PREFIX + '-curtain'],
        }})
        service.call('light.add', {'id': 'qualification-key', 'type': 'point',
            'position': [1.1, -1.5, 2.65], 'color': [1, .95, .88], 'intensity': 55})
        planned = service.call('authoring.create', {'producer': 'procedural',
            'producer_args': {'recipe': 'room', 'prefix': PREFIX},
            'base_revision': service.store.source['revision'], 'action_id': 'room-native-create'})
        atomic_json(output / 'planned.json', planned)
        if planned['stage'] != 'planned' or planned['has_geometry']:
            raise AssertionError('The room must start as a retained plan without fabricated geometry')
        if {row['id'] for row in planned['spatial_relations']} != RELATION_IDS:
            raise AssertionError('The planned room must retain both the door and curtain clearance rules')
        state = service.call('authoring.advance', identity(planned, 'room-native-blockout'))
        atomic_json(output / 'blockout.json', state)
        if not state['stage'].endswith('blockout') or not room_guards_pass(state):
            raise AssertionError(state.get('last_error', state))
        save_arrays(output / 'before-table.npz', geometry(service))
        atomic_json(output / 'blockout-geometry.json', geometry_manifest(service))
        state = capture(service, output, state, 'before-hero')
        state = capture(service, output, state, 'before-detail', DETAIL)
        return record(output, 'create', {'phase': 'blockout-observed',
            'state': state['status'], 'session_id': state['session_id'],
            'checkpoint_id': state['checkpoint_id'], 'spatial_report': state['spatial_report'],
            'images': ['before-hero.png', 'before-detail.png'],
            'host_review_supplied': False,
            'next': 'Inspect the actual images, then run edit. No producer advance was authorized.'})
    finally:
        service.manager.close()


def edit(output, **unused):
    if (output / 'edit-summary.json').exists():
        return load(output / 'edit-summary.json')
    service = open_service(output)
    try:
        state = current(service, output)
        source = service.store.snapshot()
        session = copy.deepcopy(AuthoringSession(service)._load(state['session_id']))
        from imaginery.physics import scene_transforms
        hinge = scene_transforms(source)[0][DOOR][:3, 3]
        tabletop = entity(service, TABLE)
        blocked = identity(state, 'room-blocked-door', patches=[{
            'target': 'entity:' + TABLE,
            'patch': {'position': [float(hinge[0] + .9), float(hinge[1] + .6), tabletop['position'][2]]}}],
            observation={'settings': PREVIEW, 'camera': HERO, 'timeout_seconds': 240})
        jobs_before = sorted((service.store.project_dir / 'renders').glob('render_*/job.json'))
        rejected = service.call('authoring.step', blocked)
        atomic_json(output / 'blocked-door-request.json', blocked)
        atomic_json(output / 'blocked-door-response.json', rejected)
        checks = {'blocked_edit_rejected': rejected.get('status') == 'edit_rejected' and not rejected.get('edit_committed'),
                  'blocked_edit_source_unchanged': service.store.snapshot() == source,
                  'blocked_edit_session_unchanged': AuthoringSession(service)._load(state['session_id']) == session,
                  'no_render_for_rejected_edit': jobs_before == sorted((service.store.project_dir / 'renders').glob('render_*/job.json'))}
        require_checks(checks)
        before = geometry(service)
        vertices = before['vertices']
        top = np.flatnonzero(np.isclose(vertices[:, 2], vertices[:, 2].max()))
        corner = vertices[top[np.argmax(vertices[top, 0] - vertices[top, 1])]]
        protected = np.flatnonzero(~np.all(vertices == corner, axis=1)).tolist()
        request = identity(state, 'room-table-edge-brush', geometry_brushes=[{
            'entity_id': TABLE, 'space': 'entity_local', 'center_m': corner.tolist(), 'radius_m': .08,
            'displacement_m': [0, 0, .04], 'falloff': 'smoothstep',
            'protected_vertex_indices': protected}],
            observation={'settings': PREVIEW, 'camera': DETAIL, 'timeout_seconds': 240})
        atomic_json(output / 'edit-request.json', request)
        state = service.call('authoring.step', request)
        atomic_json(output / 'edit-response.json', state)
        if not state.get('edit_committed') or state.get('step', {}).get('phase') != 'observed':
            raise AssertionError(state)
        atomic_json(output / 'after-detail.json', state)
        shutil.copy2(state['image_path'], output / 'after-detail.png')
        atomic_json(output / 'after-detail-source.json', service.store.snapshot())
        after = geometry(service)
        save_arrays(output / 'after-detail-table.npz', after)
        save_arrays(output / 'edited-table.npz', after)
        atomic_json(output / 'edited-table-fingerprint.json', geometry_manifest(service)[TABLE])
        changed = np.flatnonzero(np.any(vertices != after['vertices'], axis=1))
        checks.update({'some_vertices_changed': bool(len(changed)),
                       'protected_vertices_identical': bool(np.array_equal(vertices[protected], after['vertices'][protected])),
                       'faces_identical': bool(np.array_equal(before['faces'], after['faces'])),
                       'uv_identical': bool(np.array_equal(before['uv'], after['uv'])),
                       'same_workflow_contract': source['workflow'] == service.store.snapshot()['workflow'],
                       'guard_still_passes': room_guards_pass(state)})
        require_checks(checks)
        appearance = []
        unchanged_geometry = geometry_manifest(service)
        material = entity(service, TABLE)['material']
        lamp = next(row for row in service.store.snapshot()['lights'] if row['id'] == LIGHT)
        for label, patch in [
            ('material', {'target': 'material:' + material,
                          'patch': {'base_color': [.29, .14, .055], 'roughness': .48}}),
            ('light', {'target': 'light:' + LIGHT,
                       'patch': {'intensity': float(lamp['intensity']) * 1.35}}),
            ('camera', {'target': 'camera', 'patch': copy.deepcopy(HERO)}),
        ]:
            state = service.call('authoring.edit', identity(state, 'room-change-' + label, patches=[patch]))
            local_checks = {'geometry_unchanged': geometry_manifest(service) == unchanged_geometry,
                            'relations_pass': room_guards_pass(state),
                            'relations_reused': state['spatial_report']['measured_count'] == 0 and state['spatial_report']['reused_count'] == 2}
            require_checks(local_checks)
            appearance.append({'change': label, 'checks': local_checks,
                               'checkpoint_id': state['checkpoint_id'], 'spatial_report': state['spatial_report']})
            atomic_json(output / (label + '-edit.json'), state)
        atomic_json(output / 'appearance-reuse.json', appearance)
        state = capture(service, output, state, 'after-appearance')
        save_state(output, state)
        return record(output, 'edit', {'phase': 'edited-and-observed', 'checks': checks,
            'changed_vertex_indices': changed.tolist(), 'protected_vertices': len(protected),
            'max_displacement_m': float(np.linalg.norm(after['vertices'] - vertices, axis=1).max()),
            'appearance_reuse': appearance, 'images': ['after-detail.png', 'after-appearance.png'],
            'checkpoint_id': state['checkpoint_id'], 'host_review_supplied': False,
            'next': 'Inspect the native frames; pause/reopen can be tested before an actual host review authorizes advance.'})
    finally:
        service.manager.close()


def pause(output, **unused):
    service = open_service(output)
    try:
        state = current(service, output)
        before = digest(service.store.snapshot())
        request = identity(state, 'room-native-pause', reason='Qualification process boundary')
        atomic_json(output / 'pause-request.json', request)
        paused = service.call('authoring.pause', request)
        checks = {'same_source': digest(service.store.snapshot()) == before,
                  'same_checkpoint': paused['checkpoint_id'] == state['checkpoint_id'],
                  'paused': paused.get('paused') is True, 'cannot_advance': not paused['can_advance']}
        require_checks(checks)
        save_state(output, paused)
        return record(output, 'pause', {'phase': 'paused-at-editable-checkpoint', 'checks': checks,
            'source_hash': before, 'checkpoint_id': paused['checkpoint_id'], 'host_review_supplied': False})
    finally:
        service.manager.close()


def reopen(output, **unused):
    service = open_service(output)
    try:
        saved = load(output / 'state.json')
        state = current(service, output)
        before = digest(service.store.snapshot())
        jobs = sorted((service.store.project_dir / 'renders').glob('render_*/job.json'))
        replayed = service.call('authoring.step', load(output / 'edit-request.json'))
        atomic_json(output / 'edit-replay.json', replayed)
        original = load(output / 'edit-response.json')
        state = service.call('authoring.continue', identity(state, 'room-native-continue'))
        checks = {'reopened_checkpoint_retained': state['checkpoint_id'] == saved['checkpoint_id'],
                  'edit_replayed': replayed.get('replayed') is True,
                  'edit_replay_original_checkpoint': replayed['checkpoint_id'] == original['checkpoint_id'],
                  'edit_replay_original_native_image': replayed['observation']['image_sha256'] == original['observation']['image_sha256'],
                  'no_duplicate_edit': digest(service.store.snapshot()) == before,
                  'no_duplicate_native_render': jobs == sorted((service.store.project_dir / 'renders').glob('render_*/job.json')),
                  'unpaused': state.get('paused') is False,
                  **assert_edited_table_retained(service, output)}
        require_checks(checks)
        save_state(output, state)
        return record(output, 'reopen', {'phase': 'reopened-and-replayed', 'checks': checks,
            'checkpoint_id': state['checkpoint_id'], 'status': state['status'], 'host_review_supplied': False})
    finally:
        service.manager.close()


def review(output, review_file=None, **unused):
    if review_file is None:
        raise ValueError('Supply --review with the actual host-written review JSON')
    supplied = load(review_file)
    required = {'session_id', 'base_revision', 'expected_checkpoint', 'action_id',
                'observation_ids', 'decision', 'reviewer', 'notes'}
    if not required <= set(supplied):
        raise ValueError('The host review must explicitly bind session, revision, checkpoint, observations and notes')
    service = open_service(output)
    try:
        state = current(service, output)
        if supplied['session_id'] != state['session_id'] or supplied['expected_checkpoint'] != state['checkpoint_id']:
            raise ValueError('The supplied host review does not bind the current checkpoint')
        reviewed = service.call('authoring.review', supplied)
        retained_review = output / ('host-review-' + state['checkpoint_id'] + '.json')
        if Path(review_file).resolve() != retained_review.resolve():
            shutil.copy2(review_file, retained_review)
        save_state(output, reviewed)
        return record(output, 'review-' + state['checkpoint_id'], {'phase': 'actual-host-review-recorded',
            'host_review_supplied': True, 'review_file_sha256': sha(review_file),
            'review': reviewed['review'], 'status': reviewed['status']})
    finally:
        service.manager.close()


def advance(output, **unused):
    service = open_service(output)
    try:
        state = current(service, output)
        if state['producer_complete']:
            raise ValueError('The room producer is already complete; final quality remains separate')
        if not state['can_advance']:
            raise ValueError('Inspect the current native image and supply an actual host review before advancing')
        stage = state['producer']['next_stage']
        label = stage.replace(':', '-')
        old_meshes = geometry_manifest(service)
        request = identity(state, 'native-' + label)
        atomic_json(output / (label + '-request.json'), request)
        advanced = service.call('authoring.advance', request)
        atomic_json(output / (label + '-response.json'), advanced)
        if advanced['stage'] != stage or advanced['status'] == 'stage_failed':
            raise AssertionError(advanced.get('last_error', advanced))
        checks = assert_edited_table_retained(service, output)
        now = geometry_manifest(service)
        stable = [identity_ for identity_ in old_meshes
                  if identity_ not in {PREFIX + '-curtain', PREFIX + '-lamp-base'}]
        checks['unrelated_existing_meshes_reused'] = all(now.get(identity_) == old_meshes[identity_] for identity_ in stable)
        checks['retained_chunk_reuse_reported'] = bool(advanced['producer']['reused_chunk_ids'])
        checks['spatial_guard_passes'] = room_guards_pass(advanced)
        require_checks(checks)
        settings = FINAL if advanced['producer_complete'] else PREVIEW
        observed = capture(service, output, advanced, label, settings=settings)
        if advanced['producer_complete']:
            observed = capture(service, output, observed, 'final-detail', DETAIL, FINAL)
        return record(output, label, {'phase': 'advanced-one-room-chunk', 'stage': stage,
            'checks': checks, 'stable_existing_entity_ids': stable,
            'producer': advanced['producer'], 'producer_complete': advanced['producer_complete'],
            'checkpoint_id': observed['checkpoint_id'], 'image': label + '.png',
            'host_review_supplied': False,
            'next': 'Review this actual frame before another chunk, or audit the retained final consumers.'})
    finally:
        service.manager.close()


def compare_export(path, source, expected):
    """Decode actual GLB arrays without the Studio export or consumer adapter."""
    from pygltflib import GLTF2
    import trimesh
    gltf = GLTF2().load(path)
    if gltf.animations or gltf.skins:
        raise AssertionError('This finite comparison only covers the static room')
    selected = [(node, matrix, primitive)
                for node, mesh, matrix in _glb_instances(gltf)
                for primitive in gltf.meshes[mesh].primitives
                if (primitive.extras or {}).get('source_entity_id') == TABLE]
    if len(selected) != 1:
        raise AssertionError('The edited tabletop must be one unambiguous active GLB primitive')
    node, matrix, primitive = selected[0]
    positions = _glb_accessor(gltf, primitive.attributes.POSITION)
    faces = _glb_accessor(gltf, primitive.indices).reshape(-1, 3)
    uv = _glb_accessor(gltf, primitive.attributes.TEXCOORD_0)
    world = _source_world(source, TABLE)
    basis = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], dtype=float)
    target = (expected['vertices'] @ world[:3, :3].T + world[:3, 3]) @ basis.T
    actual = positions @ matrix[:3, :3].T + matrix[:3, 3]
    if actual.shape != target.shape:
        raise AssertionError('GLB changed the retained tabletop vertex count')
    error = float(np.linalg.norm(actual - target, axis=1).max())
    consumer = trimesh.load(path, force='scene', process=False)
    checks = {'finite_positions': bool(np.isfinite(actual).all()),
              'positions_match_within_2_um': error <= .000002,
              'faces_bitwise_equal': bool(np.array_equal(faces, expected['faces'])),
              'raw_uv_bitwise_equal': bool(np.array_equal(uv, expected['uv'])),
              'independent_scene_not_empty': bool(consumer.geometry),
              'independent_scene_finite': all(np.isfinite(mesh.vertices).all() for mesh in consumer.geometry.values())}
    require_checks(checks)
    return {'consumer': 'pygltflib with independent NumPy accessors and Trimesh scene decoding',
            'checks': checks, 'sha256': sha(path), 'max_world_position_error_m': error,
            'comparison_tolerance_m': .000002, 'vertices': len(positions), 'triangles': len(faces),
            'scene_meshes': len(consumer.geometry), 'node': node,
            'scope': 'Static geometry/UV correspondence; full material fidelity and final visual acceptance are not asserted.'}


def native_frames(output):
    """Bind copied images and independently decoded PLY to each retained job."""
    from trimesh.exchange.ply import load_ply
    rows = []
    for path in sorted(output.glob('*-table.npz')):
        label = path.name[:-10]
        receipt_path = output / (label + '.json')
        if not receipt_path.is_file() or not (output / (label + '.png')).is_file():
            continue
        result = load(receipt_path)
        if 'job_id' not in result:
            continue
        render = output / 'project' / 'renders' / result['job_id']
        snapshot = load(render / 'snapshot.json')
        job = load(render / 'job.json')
        table = next(row for row in snapshot['entities'] if row['id'] == TABLE)
        native_path = Path(table['geometry']['path'])
        ply = load_ply(io.BytesIO(native_path.read_bytes()), fix_texture=False, skip_materials=True)
        vertex = ply['metadata']['_ply_raw']['vertex']['data']
        uv = np.column_stack([vertex['u'], vertex['v']])
        with np.load(path) as expected:
            checks = {'vertices_identical': bool(np.array_equal(ply['vertices'], expected['vertices'])),
                      'faces_identical': bool(np.array_equal(ply['faces'], expected['faces'])),
                      'uv_identical': bool(np.array_equal(uv, expected['uv'])),
                      'native_mesh_hash_matches': sha(native_path) == table['geometry']['artifact_sha256'],
                      'image_observation_hash_matches': sha(output / (label + '.png')) == result['observation']['image_sha256'],
                      'image_render_hash_matches': sha(output / (label + '.png')) == sha(render / 'frame.png'),
                      'snapshot_revision_matches': snapshot['revision'] == result['base_revision'],
                      'job_input_basis_matches_checkpoint': job['input_basis']['fingerprint'] == result['checkpoint']['basis']['fingerprint']}
        require_checks(checks)
        rows.append({'label': label, 'checks': checks, 'job_id': result['job_id'],
                     'checkpoint_id': result['checkpoint_id'], 'image_sha256': sha(output / (label + '.png')),
                     'native_mesh_sha256': sha(native_path)})
    expected_labels = {'before-hero', 'before-detail', 'after-detail', 'after-appearance',
                       'room-structure', 'room-detail', 'final-detail'}
    if {row['label'] for row in rows} != expected_labels:
        raise AssertionError('Missing required blockout/edit/continuation native observations')
    return rows


def audit(output, **unused):
    service = open_service(output)
    try:
        state = current(service, output)
        if not state['producer_complete']:
            raise ValueError('Both remaining room chunks must finish before the final consumer audit')
        retained = assert_edited_table_retained(service, output)
        source = service.store.snapshot()
        atomic_json(output / 'final-source.json', source)
        before = source_basis(source, service.store.project_dir)
        result = service.call('export.glb', {'path': str(output / 'room-edited.glb'), 'candidate_only': True})
        atomic_json(output / 'export-result.json', result)
        receipt = load(result['receipt_path'])
        checks = {'export_source_basis_matches': receipt['basis']['fingerprint'] == before['fingerprint'],
                  'export_bytes_match_receipt': sha(result['path']) == receipt['sha256'],
                  'export_not_stale': receipt['stale'] is False,
                  'source_not_changed_by_export': source == service.store.snapshot(),
                  **retained}
        current_application = application_sources()
        atomic_json(output / 'application-sources-after.json', current_application)
        checks['application_sources_unchanged_during_native_qualification'] = (
            current_application == load(output / 'application-sources-before.json'))
        require_checks(checks)
        with np.load(output / 'edited-table.npz') as saved:
            expected = {key: saved[key] for key in saved.files}
        consumer = compare_export(result['path'], source, expected)
        atomic_json(output / 'independent-export-check.json', consumer)
        # A corrupted file is a separate temporary consumer input; the retained
        # export and project are never modified by the detection check.
        from pygltflib import GLTF2
        modified = GLTF2().load(result['path'])
        primitive = next(p for mesh in modified.meshes for p in mesh.primitives
                         if (p.extras or {}).get('source_entity_id') == TABLE)
        accessor = modified.accessors[primitive.attributes.POSITION]
        view = modified.bufferViews[accessor.bufferView]
        payload = bytearray(modified.binary_blob())
        point = np.frombuffer(payload, dtype='<f4', count=1,
                              offset=(view.byteOffset or 0) + (accessor.byteOffset or 0))
        point[0] += .01
        modified.set_binary_blob(bytes(payload))
        with tempfile.TemporaryDirectory(prefix='room-consumer-negative-') as temporary:
            changed = Path(temporary) / 'position-corrupted.glb'
            modified.save_binary(changed)
            try:
                compare_export(changed, source, expected)
            except AssertionError as exc:
                failed = exc.args[0] if exc.args else None
                if not isinstance(failed, dict) or failed.get('positions_match_within_2_um') is not False:
                    raise AssertionError('Corruption did not fail the intended geometry comparison') from exc
                checks['position_corruption_detected'] = True
            else:
                raise AssertionError('Independent consumer accepted 1 cm geometry corruption')
        checks['retained_export_unchanged'] = sha(result['path']) == receipt['sha256']
        frames = native_frames(output)
        atomic_json(output / 'native-consumer-check.json', frames)
        bundle = service.call('project.bundle', {'path': str(output / 'room-edited.imaginery.zip'),
                                                'candidate_only': True})
        atomic_json(output / 'bundle-result.json', bundle)
        portable = service.call('production.inspect_portable', {'path': bundle['path']})
        atomic_json(output / 'portable-consumer-check.json', portable)
        checks['portable_consumer_passes'] = portable['passed']
        checks['portable_uses_no_external_project_dependency'] = portable.get('counts', {}).get('outside_dependency_count') == 0
        checks['portable_preserves_current_data'] = (portable.get('measurements', {}).get('data_fingerprint') ==
                                                   portable.get('measurements', {}).get('source_data_fingerprint'))
        # This extra consumer is a separate interpreter, not a Store opened
        # while the original scene remains in the same Python process.
        command = [sys.executable, str(Path(__file__).resolve()), 'portable-reopen', '--output', str(output)]
        separate = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=300)
        (output / 'portable-reopen-process.log').write_text(separate.stdout, encoding='utf-8')
        checks['separate_process_reopen_passes'] = separate.returncode == 0
        if separate.returncode:
            raise AssertionError({'separate_process_returncode': separate.returncode, 'output': separate.stdout})
        reopen_result = load(output / 'portable-reopen-summary.json')
        checks['portable_render_used_relocated_source'] = all(reopen_result['checks'].values())
        require_checks(checks)
        return record(output, 'audit', {'phase': 'room-mechanism-and-consumers-checked',
            'checks': checks, 'consumer': consumer, 'native_frames': frames,
            'portable': {'path': bundle['path'], 'consumer_passed': portable['passed'],
                         'fresh_process': reopen_result, 'live_authoring_session_relocated': False},
            'producer_complete': state['producer_complete'], 'workflow_status': service.call('workflow.status')['status'],
            'export_status': result['status'], 'host_review_supplied': False,
            'full_p1_acceptance': False,
            'scope': 'One procedural room continuation on Linux CPU, retained edits, spatial motion guard, '
                     'appearance reuse, pause/reopen/replay and native/static GLB correspondence. '
                     'The broader P1 and original product quality/platform obligations remain separate.'})
    finally:
        service.manager.close()


def portable_reopen(output, **unused):
    """Open the portable source and render it in this fresh interpreter."""
    from imaginery.portability import verify_bundle
    from imaginery.provenance import DependencyClosure
    bundle = load(output / 'bundle-result.json')
    manifest = verify_bundle(bundle['path'])
    destination = output / 'portable-reopened'
    if destination.exists():
        raise ValueError('Portable reopen requires a fresh destination; prior proof is retained')
    with zipfile.ZipFile(bundle['path']) as archive:
        for entry in archive.infolist():
            member = Path(entry.filename)
            if member.is_absolute() or '..' in member.parts or '\\' in entry.filename or (entry.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError('Portable consumer requires regular relative archive paths')
        archive.extractall(destination)
    service = StudioService(ProjectStore.open(destination))
    try:
        source = service.store.snapshot()
        original = load(output / 'final-source.json')
        closure = DependencyClosure({'source': source, 'history': {
            'undo': service.store.history, 'redo': service.store.redo_stack}}, destination)
        outside = [p for p in closure.records if not Path(p).is_relative_to(destination)]
        with np.load(output / 'edited-table.npz') as expected:
            actual = geometry(service)
            checks = {key + '_identical': bool(np.array_equal(expected[key], actual[key]))
                      for key in ('vertices', 'faces', 'uv')}
        checks.update({'project_identity_preserved': source['id'] == original['id'],
                       'source_revision_preserved': source['revision'] == original['revision'],
                       'entity_ids_preserved': [e['id'] for e in source['entities']] == [e['id'] for e in original['entities']],
                       'camera_preserved': source['camera'] == original['camera'],
                       'lights_preserved': source['lights'] == original['lights'],
                       'no_external_project_dependencies': not outside})
        require_checks(checks)
        basis = source_basis(source, destination)
        job = service.call('render.start', {'settings': PREVIEW, 'wait': True, 'timeout': 240})
        if job.get('status') not in {'completed', 'completed_stale'}:
            raise AssertionError('Relocated project native render failed: ' + str(job))
        frame = service.call('frame.observe', {'job_id': job['id']})
        shutil.copy2(frame['image_path'], output / 'portable-reopened.png')
        snapshot = load(destination / 'renders' / job['id'] / 'snapshot.json')
        table = next(row for row in snapshot['entities'] if row['id'] == TABLE)
        consumed_path = Path(table['geometry']['path'])
        checks.update({'native_job_basis_matches_relocated_source': job['input_basis']['fingerprint'] == basis['fingerprint'],
                       'native_mesh_within_relocated_project': consumed_path.is_relative_to(destination),
                       'native_render_has_current_revision': snapshot['revision'] == source['revision'],
                       'native_image_delivered_exactly': sha(output / 'portable-reopened.png') == sha(frame['image_path']),
                       'native_consumed_edited_mesh': sha(consumed_path) == geometry_manifest(service)[TABLE]['sha256']})
        closure.verify_originals()
        require_checks(checks)
        return record(output, 'portable-reopen', {'phase': 'portable-source-opened-in-new-process',
            'process_id': os.getpid(), 'checks': checks, 'archive_sha256': sha(bundle['path']),
            'archive_files': len(manifest['files']), 'dependency_files': len(closure.records),
            'source_id': source['id'], 'source_revision': source['revision'],
            'job_id': job['id'], 'image': 'portable-reopened.png',
            'host_review_supplied': False, 'live_authoring_session_relocated': False,
            'scope': 'Editable project/source/assets and a native frame; the portable bundle does not claim to move an active authoring session or its reviews.'})
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['create', 'edit', 'pause', 'reopen', 'review', 'advance', 'audit', 'portable-reopen'])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--review', type=Path, dest='review_file')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    os.environ['IMAGINERY_RESOURCE_STATE'] = str(output / 'resources')
    started = time.monotonic()
    result = globals()[args.phase.replace('-', '_')](output, review_file=args.review_file)
    print(json.dumps({'phase': result['phase'], 'elapsed_seconds': time.monotonic() - started,
                      'output': str(output), 'state_file': str(output / 'state.json'),
                      'final_acceptance_supplied': False}, ensure_ascii=False))


if __name__ == '__main__':
    main()
