"""Current-build ordinary P1 room qualification through the retained TaskDriver.

Each command is a fresh process. Host reviews are supplied only after viewing
the actual native images; this tool cannot manufacture reviewer observations.
The original task contract, goal, required checks and final views stay sealed.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import time
import uuid

import numpy as np

from imaginery.provenance import implementation_hash, source_basis
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json, digest
import qualify_room_authoring_v051 as room
from qualify_room_space_v051 import WALK, WALL_WALK, VIEWS as SPACE_VIEWS, _coverage

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_IMPLEMENTATION = '71c2e05a8524a706628354ecf3732b7dd65aa390a663b6e780b905970bd7542b'
PROCESS_INSTANCE = uuid.uuid4().hex
FINAL_SETTINGS = {'width': 960, 'height': 720, 'spp': 64, 'batch_spp': 16, 'denoise': True}
VIEWS = [
    {'id': 'interior', 'camera': room.HERO},
    {'id': 'table_detail', 'camera': room.DETAIL},
    {'id': 'doorway', 'camera': SPACE_VIEWS[0][1]},
    {'id': 'low_table', 'camera': SPACE_VIEWS[1][1]},
    {'id': 'reverse', 'camera': {'position': [-1.75, 1.65, 1.7], 'target': [.3, -.5, 1.1], 'up': [0, 0, 1], 'fov': 75}},
    {'id': 'window', 'camera': {'position': [-.3, -.85, 1.65], 'target': [.55, 2.1, 1.5], 'up': [0, 0, 1], 'fov': 65}},
    {'id': 'top', 'camera': {'position': [0, 0, 7.4], 'target': [0, 0, 0], 'up': [0, 1, 0], 'fov': 51}},
]
INTENT = ('Construct an editable room 4.8 m wide, 4.6 m deep and 2.9 m high with a door, '
          'table, chair, lamp, window and curtain. Stop at blockout, retain a 40 mm local '
          'tabletop edit through structure and detail, preserve the door swing and curtain '
          'clearances, diagnose a controlled appearance fault, pause and continue the same '
          'source in a fresh process, and deliver independently checked GLB and portable scene. '
          'Review the seven declared native views for the simple procedural room specification.')


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def require(checks):
    bad = {key: value for key, value in checks.items() if value is not True}
    if bad:
        raise AssertionError(bad)


def record(output, name, value):
    path = output / (name + '.json')
    if path.exists():
        raise FileExistsError('Retain earlier evidence: ' + str(path))
    atomic_json(path, value)
    return value


def call(service, output, label, operation, arguments=None):
    arguments = arguments or {}
    record(output, label + '-request', {'operation': operation, 'arguments': arguments})
    started = time.monotonic()
    before = digest(service.store.snapshot())
    try:
        result = service.call(operation, copy.deepcopy(arguments))
    except Exception as exc:
        record(output, label + '-error', {'type': type(exc).__name__, 'message': str(exc), 'elapsed_seconds': time.monotonic() - started})
        raise
    record(output, label + '-result', result)
    record(output, label + '-timing', {'elapsed_seconds': time.monotonic() - started,
        'source_before': before, 'source_after': digest(service.store.snapshot()), 'process_id': os.getpid()})
    return result


def task(output):
    return load(output / 'task-created-result.json')


def binding(service, output):
    original = task(output)
    current = service.call('task.status', {'task_id': original['id']})
    loop = service.call('verification.status', {'loop_id': original['verification_loop']['loop_id']})
    checks = {'original_contract_unchanged': loop['contract'] == original['production_contract'],
              'original_goal_unchanged': service.store.source['workflow']['goal'] == load(output / 'sealed-goal.json'),
              'original_intent_unchanged': current['intent'] == INTENT,
              'implementation_unchanged': implementation_hash() == EXPECTED_IMPLEMENTATION}
    require(checks)
    return current, loop, checks


def pending_session(service, loop):
    return service.call('authoring.read', loop['pending']['poll']['args'])


def create(output, **unused):
    if (output / 'project').exists():
        raise FileExistsError('Choose a new attempt, retaining the previous project')
    require({'implementation_matches_published_source': implementation_hash() == EXPECTED_IMPLEMENTATION})
    output.mkdir(parents=True, exist_ok=True)
    service = StudioService(ProjectStore.create(output / 'project', 'P1 ordinary room qualification'))
    try:
        call(service, output, 'key-light', 'light.add', {'id': 'qualification-key', 'type': 'point',
             'position': [1.1, -1.5, 2.65], 'color': [1, .95, .88], 'intensity': 55})
        created = call(service, output, 'task-created', 'task.create', {'intent': INTENT, 'profile': 'procedural',
            'args': {'recipe': 'room', 'prefix': 'room', 'room': {'width_m': 4.8, 'depth_m': 4.6, 'height_m': 2.9}},
            'goal': {'required_parts': ['room-floor', 'room-wall-front', 'room-door-leaf', 'room-table-top',
                'room-chair-seat', 'room-chair-back', 'room-lamp-base', 'room-curtain', 'room-window-sill'],
                'views': copy.deepcopy(VIEWS), 'observation_settings': FINAL_SETTINGS}})
        record(output, 'sealed-goal', service.store.source['workflow']['goal'])
        running = call(service, output, 'run-blockout', 'task.run', {'task_id': created['id'], 'workers': 1})
        _, loop, bound = binding(service, output)
        state = pending_session(service, loop)
        record(output, 'blockout', state)
        room.save_state(output, state)
        room.save_arrays(output / 'before-table.npz', room.geometry(service))
        record(output, 'blockout-geometry', room.geometry_manifest(service))
        record(output, 'blockout-source', service.store.snapshot())
        state = room.capture(service, output, state, 'before-hero')
        state = room.capture(service, output, state, 'before-detail', room.DETAIL)
        checks = {**bound, 'ordinary_task_waits_at_blockout': running['status'] == 'waiting_host' and state['stage'] == 'room:blockout',
                  'both_relations_pass': room.room_guards_pass(state),
                  'source_recipe_retained': state['producer']['recipe'] == 'room' and state['producer']['plan_id'] == 'room:room-recipe'
                      and (service.store.project_dir / state['producer']['checkpoint_path']).is_file(),
                  'seven_cameras_sealed': len(service.store.source['workflow']['goal']['views']) == 7,
                  'source_has_stable_ids': len({row['id'] for row in service.store.source['entities']}) == len(service.store.source['entities'])}
        require(checks)
        return record(output, 'create-summary', {'checks': checks, 'task_id': created['id'], 'session_id': state['session_id'],
            'process_id': os.getpid(), 'implementation_hash': implementation_hash(), 'source_basis': source_basis(service.store.snapshot(), service.store.project_dir)})
    finally:
        service.manager.close()


def legacy_phase(output, phase, review_file=None, **unused):
    return getattr(room, phase)(output, review_file=review_file)


def advance(output, **unused):
    service = room.open_service(output)
    try:
        state = room.current(service, output)
        if not state['can_advance']:
            raise ValueError('Actual host review of the current checkpoint is required')
        label = state['producer']['next_stage'].replace(':', '-') + '-' + state['checkpoint_id'][:8]
        before = room.geometry_manifest(service)
        result = call(service, output, 'run-' + label, 'task.run', {'task_id': task(output)['id'], 'workers': 1})
        state = service.call('authoring.read', {'session_id': state['session_id']})
        room.save_state(output, state)
        _, loop, bound = binding(service, output)
        checks = {**bound, **room.assert_edited_table_retained(service, output),
                  'both_relations_pass': room.room_guards_pass(state),
                  'same_authoring_session': state['session_id'] == load(output / 'create-summary.json')['session_id']}
        after = room.geometry_manifest(service)
        # A producer may legitimately rebuild its declared owned writes. Every
        # previously present entity outside that write set must retain bytes.
        chunk = next(row for row in state['producer']['chunks'] if row['id'] == state['producer']['executed_chunk_id'])
        preserved = {eid: after.get(eid) == value for eid, value in before.items() if eid not in chunk['writes']}
        checks['unaffected_geometry_preserved'] = all(preserved.values())
        if not state['producer_complete']:
            checks['task_waits_at_structure'] = result['status'] == 'waiting_host'
            state = room.capture(service, output, state, label + '-hero')
        else:
            checks['build_accepted'] = loop['gates']['build']['status'] == 'accepted'
            checks['native_views_accepted'] = loop['gates']['observe']['status'] == 'accepted'
            checks['final_visual_review_still_required'] = loop['current_gate'] == 'visual_review' and result['status'] == 'needs_repair'
            request = call(service, output, 'final-review-request', 'production.review_request')
            record(output, 'final-source', service.store.snapshot())
            record(output, 'pre-review-loop', loop)
            checks['seven_current_native_views'] = len(request['views']) == 7 and not request['missing_view_ids']
        require(checks)
        return record(output, label + '-summary', {'checks': checks, 'preserved_geometry': preserved,
            'task_status': result['status'], 'checkpoint_id': state['checkpoint_id'], 'producer_complete': state['producer_complete'],
            'process_id': os.getpid(), 'implementation_hash': implementation_hash()})
    finally:
        service.manager.close()


def space(output, **unused):
    service = room.open_service(output)
    try:
        state = room.current(service, output)
        initial = service.store.snapshot()
        # The rejected door-sweep candidate is retained by the edit phase. This
        # accepted source proposal moves the table to an explicitly clear pose.
        original_position = copy.deepcopy(room.entity(service, room.TABLE)['position'])
        safe_position = [original_position[0] + .12, original_position[1], original_position[2]]
        state = call(service, output, 'door-clearance-safe-proposal', 'authoring.edit', room.identity(state,
            'p1-safe-table-placement', patches=[{'target': 'entity:' + room.TABLE, 'patch': {'position': safe_position}}]))
        record(output, 'door-repair-rationale', {'rejected_candidate': 'blocked-door-response.json',
            'accepted_position_m': safe_position, 'reason': 'Move the table away from the measured door swing, retain its edited mesh, and remeasure both declared relations.',
            'spatial_report': state['spatial_report']})
        closed_source = service.store.snapshot()
        closed = call(service, output, 'closed-door-sweep', 'physics.sweep', WALK)
        checks = {**_coverage(closed, closed_source), 'closed_path_blocked': closed['blocked'] is True,
            'door_witness_retained': any(row['entity_id'] == room.DOOR for row in closed['hits']),
            'safe_table_relations_pass': room.room_guards_pass(state)}
        state = call(service, output, 'door-open-edit', 'authoring.edit', room.identity(state, 'p1-open-door',
            patches=[{'target': 'entity:' + room.DOOR, 'patch': {'rotation': [0, 0, 95]}}]))
        opened_source = service.store.snapshot()
        opened = call(service, output, 'open-door-sweep', 'physics.sweep', WALK)
        wall = call(service, output, 'solid-wall-sweep', 'physics.sweep', WALL_WALK)
        checks.update({'opened_path_clear': opened['blocked'] is False, 'opened_path_reaches_end': opened['position'] == WALK['end'],
            'wall_path_blocked': wall['blocked'] is True, 'wall_witness_retained': any(row['entity_id'] == 'room-wall-front' for row in wall['hits']),
            'queries_preserve_source': opened_source == service.store.snapshot(),
            'open_coverage_complete': all(_coverage(opened, opened_source).values()),
            'wall_coverage_complete': all(_coverage(wall, opened_source).values()),
            **room.assert_edited_table_retained(service, output)})
        for label, camera in SPACE_VIEWS:
            state = room.capture(service, output, state, label, camera, {**room.PREVIEW, 'width': 640, 'height': 480, 'spp': 32, 'batch_spp': 8})
        _, _, bound = binding(service, output)
        checks.update(bound)
        require(checks)
        return record(output, 'space-summary', {'checks': checks, 'source_before': digest(initial), 'source_after': digest(opened_source),
            'collider_count': len(opened['collider_coverage']['entries']), 'sample_step_m': WALK['max_step'],
            'images': ['outside-open-door.png', 'low-table.png'], 'process_id': os.getpid(), 'implementation_hash': implementation_hash()})
    finally:
        service.manager.close()


def final_review(output, review_file=None, **unused):
    if review_file is None:
        raise ValueError('Supply actual image observations from the identified host reviewer')
    service = room.open_service(output)
    try:
        supplied = load(review_file)
        label = 'review-' + supplied['reviewer'].replace('/', '-').replace(' ', '-')
        result = call(service, output, label, 'production.record_review', supplied)
        binding(service, output)
        return result
    finally:
        service.manager.close()


def finish(output, **unused):
    service = room.open_service(output)
    try:
        current, loop, bound = binding(service, output)
        review = call(service, output, 'actual-review-inspection', 'production.inspect_review')
        if review['blocker_count'] != 0:
            raise ValueError('Final host review obligations remain open')
        # An already repaired blocker stays in the loop until its affected
        # gates pass again. Do not ask the visual repair to repair it twice.
        pending_repairs = [loop['failures'][identity] for identity in loop['current_blockers']
                           if loop['failures'][identity]['requires_repair']]
        other_causes = sorted({failure['earliest_unresolved_gate'] for failure in pending_repairs
                               if failure['earliest_unresolved_gate'] != 'visual_review'})
        if other_causes:
            raise ValueError('Unresolved gates require their own repair before final review: ' + ', '.join(other_causes))
        if pending_repairs:
            from imaginery.provenance import file_sha256
            manifest = service.store.project_dir / 'history' / 'production_reviews' / 'index.json'
            repair = call(service, output, 'supply-actual-reviews', 'verification.repair', {
                'loop_id': loop['loop_id'], 'failure_ids': [failure['id'] for failure in pending_repairs],
                'cause_gate_ids': ['visual_review'], 'expected_event_hash': loop['event_hash'],
                'changed_dependencies': [{'path': str(manifest), 'sha256': file_sha256(manifest)}],
                'rationale': 'Two actual host reviewers inspected every retained native view and recorded source-bound observations. Recheck the existing visual gate and all original final checks.'})
            if repair['status'] != 'ready':
                raise ValueError('Final visual review repair was not admitted: ' + repair['status'])
        call(service, output, 'retry-verification', 'task.retry', {'task_id': current['id'], 'step_id': 'verify'})
        result = call(service, output, 'run-final', 'task.run', {'task_id': current['id'], 'workers': 1})
        _, loop, bound = binding(service, output)
        record(output, 'completed-loop', loop)
        checks = {**bound, 'task_completed': result['status'] == 'completed', 'verification_completed': loop['status'] == 'completed',
            'two_actual_reviewers': review['reviewer_count'] >= 2, **room.assert_edited_table_retained(service, output)}
        require(checks)
        record(output, 'bundle-result', result['results']['publish_portable'])
        record(output, 'model-result', result['results']['publish_model'])
        return record(output, 'finish-summary', {'checks': checks, 'task_id': current['id'], 'process_id': os.getpid(),
            'implementation_hash': implementation_hash(), 'task_status': result['status'], 'reviewer_count': review['reviewer_count']})
    finally:
        service.manager.close()


import copy
import json
import os
from pathlib import Path
import shutil
import time

import numpy as np

from imaginery.authoring_geometry import _read
from imaginery.physics import scene_transforms
from imaginery.provenance import file_sha256, implementation_hash, source_basis
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json, digest


P1_DIAG_SETTINGS = {
    'width': 384, 'height': 288, 'spp': 64, 'batch_spp': 16, 'seed': 173,
    'max_depth': 6, 'integrator': 'path', 'backend': 'mitsuba', 'device': 'cpu',
    'denoise': False, 'aov': False, 'transparent_background': False,
    'release_native_before_postprocess': True,
}
P1_DIAG_CAMERA = {
    'position': [1.68, -1.472, 1.65], 'target': [0, .55, 1.1],
    'up': [0, 0, 1], 'fov': 66,
}
# Pixel regions are fixed before the controlled fault, with an additional
# whole-room region. Their semantic labels describe the standard HERO camera.
P1_DIAG_ROIS = [
    ('wood', [200, 180, 100, 22]), ('wall', [60, 80, 80, 48]),
    ('cloth', [276, 32, 40, 64]), ('room', [16, 16, 352, 256]),
]
P1_DIAG_METRICS = [('red', 'mean_linear_red', 0),
                   ('green', 'mean_linear_green', 1),
                   ('blue', 'mean_linear_blue', 2)]


def _p1d_load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _p1d_require(checks):
    failed = {key: value for key, value in checks.items() if value is not True}
    if failed:
        raise AssertionError(failed)


def _p1d_call(service, folder, label, operation, arguments):
    atomic_json(folder / (label + '-request.json'),
                {'operation': operation, 'arguments': copy.deepcopy(arguments)})
    started = time.monotonic()
    before = digest(service.store.snapshot())
    try:
        result = service.call(operation, copy.deepcopy(arguments))
    except Exception as exc:
        atomic_json(folder / (label + '-error.json'), {'type': type(exc).__name__,
            'message': str(exc), 'elapsed_seconds': time.monotonic() - started,
            'process_id': os.getpid(), 'source_before': before,
            'source_after': digest(service.store.snapshot())})
        raise
    atomic_json(folder / (label + '-result.json'), result)
    atomic_json(folder / (label + '-timing.json'), {
        'elapsed_seconds': time.monotonic() - started, 'process_id': os.getpid(),
        'source_before': before, 'source_after': digest(service.store.snapshot())})
    return result


def _p1d_binding(state, action=None):
    result = {key: state[key] for key in ('session_id', 'base_revision')}
    result['expected_checkpoint'] = state['checkpoint_id']
    if action is not None:
        result['action_id'] = action
    return result


def _p1d_state(service, output):
    return service.call('authoring.read', {
        'session_id': _p1d_load(output / 'state.json')['session_id']})


def _p1d_save_state(output, state):
    atomic_json(output / 'state.json', state)


def _p1d_goal(source):
    workflow = source.get('workflow', {})
    return {key: copy.deepcopy(workflow.get(key)) for key in ('goal_id', 'goal', 'criteria')}


def _p1d_meshes(service):
    result = {}
    for entity in service.store.snapshot()['entities']:
        geometry = entity.get('geometry', {})
        parts = geometry.get('parts') or [geometry]
        for index, part in enumerate(parts):
            if part.get('path'):
                result[entity['id'] + '/' + str(part.get('id', index))] = {
                    'path': part['path'], 'sha256': file_sha256(service.store.resolve(part['path']))}
    return result


def _p1d_table(service):
    entity = next(row for row in service.store.snapshot()['entities']
                  if row['id'] == 'room-table-top')
    values = _read(entity['geometry'], service.store.project_dir)
    return {name: values[name] for name in ('vertices', 'faces', 'uv')}


def _p1d_raw(path):
    import mitsuba as mi
    values = np.array(mi.Bitmap(str(path)), dtype=np.float64, copy=True)
    if values.shape != (288, 384, 3) or not np.isfinite(values).all():
        raise ValueError('Native room evidence must be a finite complete 384x288 RGB raw film')
    return values


def _p1d_values(path):
    raw = _p1d_raw(path)
    return {name + '-' + channel: float(np.mean(raw[y:y+h, x:x+w, index], dtype=np.float64))
            for name, (x, y, w, h) in P1_DIAG_ROIS
            for channel, _, index in P1_DIAG_METRICS}


def _p1d_copy_measurement(folder, label, measurement):
    artifacts = {row['kind']: row for row in measurement['artifacts']}
    for kind, suffix in (('png', '.png'), ('linear_exr', '.exr')):
        row = artifacts[kind]
        if file_sha256(row['path']) != row['sha256']:
            raise ValueError('Retained private native evidence changed')
        shutil.copy2(row['path'], folder / (label + suffix))


def _p1d_observe(service, output, folder, state, label, camera):
    result = _p1d_call(service, folder, label, 'authoring.observe', {
        **_p1d_binding(state, 'p1-a05-observe-' + label), 'camera': camera,
        'settings': P1_DIAG_SETTINGS, 'timeout_seconds': 300})
    frame = _p1d_load(Path(service.job(result['job_id'])['output_dir']) / 'frame.json')
    shutil.copy2(result['image_path'], folder / (label + '.png'))
    shutil.copy2(frame['paths']['linear_exr'], folder / (label + '.exr'))
    atomic_json(folder / (label + '-frame.json'), frame)
    _p1d_save_state(output, result)
    return result


def _p1d_edit(service, output, folder, state, label, target, patch, reference):
    before = service.store.snapshot()
    result = _p1d_call(service, folder, label, 'authoring.edit', {
        **_p1d_binding(state, 'p1-a05-' + label),
        'patches': [{'target': target, 'patch': patch}]})
    _p1d_save_state(output, result)
    after = service.store.snapshot()
    checks = {
        'same_session': result['session_id'] == state['session_id'],
        'new_checkpoint': result['checkpoint_id'] != state['checkpoint_id'],
        'appearance_requires_new_observation': result['needs_observation'] is True,
        'old_review_invalidated': result['review'] is None,
        'source_basis_changed': source_basis(before, service.store.project_dir)['fingerprint']
                                != source_basis(after, service.store.project_dir)['fingerprint'],
        'source_entities_unchanged': after['entities'] == reference['entities'],
        'geometry_bytes_unchanged': _p1d_meshes(service) == reference['meshes'],
        'original_goal_and_criteria_retained': _p1d_goal(after) == reference['goal'],
        'relation_contract_retained': result['spatial_relations'] == reference['relations'],
        'relations_pass': result['spatial_report']['status'] == 'pass',
        'both_relations_reused': result['spatial_report']['reused_count'] == 2,
        'no_relation_remeasurement': result['spatial_report']['measured_count'] == 0,
    }
    atomic_json(folder / (label + '-checks.json'), checks)
    _p1d_require(checks)
    return result


def p1_diagnosis_prepare(output, camera=None):
    """Prepare measured alternatives; leave actual application to host review.

    Requires the same unpaused room session at structure (or complete but still
    pending build), two passing relations, room-lamp-light ownership and no
    accepted build gate yet. Does not modify task or workflow contracts.
    """
    output = Path(output).resolve()
    folder = output / 'diagnosis'
    folder.mkdir(exist_ok=False)
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = _p1d_state(service, output)
        source = service.store.snapshot()
        binding = source.get('workflow', {}).get('goal', {}).get('verification_loop') or {}
        loop = _p1d_call(service, folder, 'original-loop', 'verification.status', {
            'loop_id': binding['loop_id']})
        pending = loop.get('pending') or {}
        prerequisites = {
            'same_current_authoring_checkpoint': state['current']['matches_checkpoint'] is True,
            'unpaused': state['paused'] is False,
            'ordinary_procedural_task': source['workflow']['goal']['profile'] == 'procedural_asset',
            'build_not_accepted': loop['gates']['build']['status'] != 'accepted',
            'same_task_owned_pending_session': pending.get('spec', {}).get('operation') == 'authoring.produce'
                and pending.get('poll', {}).get('args', {}).get('session_id') == state['session_id'],
            'owned_light': 'room-lamp-light' in state['owned_light_ids'],
            'editable_wood': 'room-material-wood' in state['editable_material_ids'],
            'shade_available': any(row['id'] == 'room-lamp-shade' for row in source['entities']),
            'two_original_relations': len(state['spatial_relations']) == 2,
            'relations_pass': state['spatial_report']['status'] == 'pass',
        }
        atomic_json(folder / 'prerequisites.json', prerequisites)
        _p1d_require(prerequisites)
        camera = {**copy.deepcopy(source['camera']),
                  **copy.deepcopy(camera if camera is not None else P1_DIAG_CAMERA)}
        original = {
            'session_id': state['session_id'], 'entities': copy.deepcopy(source['entities']),
            'meshes': _p1d_meshes(service), 'goal': _p1d_goal(source),
            'relations': copy.deepcopy(state['spatial_relations']),
            'production_contract': copy.deepcopy(loop['contract']),
            'contract_hash': loop['contract_hash'], 'loop_id': loop['loop_id'],
            'implementation_hash': implementation_hash(),
            'task_files': {str(path): file_sha256(path)
                for path in sorted((service.store.project_dir / 'history' / 'tasks').glob('*.json'))
                if _p1d_load(path).get('verification_loop', {}).get('loop_id') == loop['loop_id']},
        }
        if len(original['task_files']) != 1:
            raise ValueError('Expected exactly one retained ordinary task for the bound loop')
        atomic_json(folder / 'original.json', original)
        atomic_json(folder / 'original-source.json', source)
        np.savez(folder / 'original-table.npz', **_p1d_table(service))
        state = _p1d_observe(service, output, folder, state, 'before-material', camera)
        wood = copy.deepcopy(source['materials']['room-material-wood']['base_color'])
        changed_color = [.12, .48, .24]
        if changed_color == wood:
            changed_color = [.48, .12, .08]
        state = _p1d_edit(service, output, folder, state, 'change-material',
            'material:room-material-wood', {'base_color': changed_color}, original)
        state = _p1d_observe(service, output, folder, state, 'material-change', camera)
        delta = _p1d_raw(folder / 'material-change.exr') - _p1d_raw(folder / 'before-material.exr')
        material_change = {'native_raw_rmse': float(np.sqrt(np.mean(delta * delta))),
                           'native_raw_max_abs': float(np.max(np.abs(delta)))}
        atomic_json(folder / 'material-visible-change.json', material_change)
        if not material_change['native_raw_max_abs'] > 0:
            raise AssertionError('The declared material intervention did not change the native film')
        state = _p1d_edit(service, output, folder, state, 'restore-material',
            'material:room-material-wood', {'base_color': wood}, original)
        state = _p1d_observe(service, output, folder, state, 'reference', camera)
        reference_source = service.store.snapshot()
        atomic_json(folder / 'reference-source.json', reference_source)
        measured = _p1d_values(folder / 'reference.exr')
        observations = []
        for name, roi in P1_DIAG_ROIS:
            for channel, metric, _ in P1_DIAG_METRICS:
                identity = name + '-' + channel
                value = measured[identity]
                margin = max(.002, .04 * value)
                observations.append({'id': identity, 'kind': 'image_roi', 'roi': roi,
                    'metric': metric, 'bounds': [max(0, value - margin), value + margin],
                    'role': 'reference room illumination, sealed before controlled fault'})
        transforms, _ = scene_transforms(reference_source)
        for eid in ('room-table-top', 'room-door-leaf', 'room-curtain', 'room-lamp-shade'):
            point = [.1, 0, 0]
            expected = (transforms[eid] @ np.array(point + [1]))[:3].tolist()
            observations.append({'id': 'anchor-' + eid, 'entity_id': eid,
                'local_point': point, 'expected_world': expected, 'tolerance_m': .000001,
                'role': 'protected existing geometry point'})
        light = next(row for row in reference_source['lights'] if row['id'] == 'room-lamp-light')
        fault_intensity = max(48.0, 12.0 * light['intensity'])
        shade = next(row for row in reference_source['entities'] if row['id'] == 'room-lamp-shade')
        scale = shade.get('scale', [1, 1, 1])
        alternatives = [
            {'id': 'geometry', 'patch': {'target': 'entity:room-lamp-shade', 'field': 'scale',
                'value': [1.3 * scale[0], 1.3 * scale[1], scale[2]]}},
            {'id': 'material', 'patch': {'target': 'material:room-material-wood', 'field': 'base_color',
                'value': [max(.001, .25 * value) for value in wood]}},
            {'id': 'lighting', 'patch': {'target': 'light:room-lamp-light', 'field': 'intensity',
                'value': light['intensity']}},
        ]
        contract = {'schema': 'imaginery.p1-room-diagnosis/1',
            'render': {'camera': camera, 'settings': P1_DIAG_SETTINGS,
                       'time': reference_source['timeline']['time'],
                       'evaluate': reference_source['timeline'].get('evaluate', False)},
            'observations': observations, 'reference_values': measured,
            'reference_png_sha256': file_sha256(folder / 'reference.png'),
            'reference_exr_sha256': file_sha256(folder / 'reference.exr'),
            'bounds_rule': 'reference +/- max(0.002, 0.04 * reference), lower clipped at zero',
            'controlled_fault': {'target': 'light:room-lamp-light', 'field': 'intensity',
                                'value': fault_intensity},
            'alternatives': alternatives, 'bounds_sealed_before_fault': True,
            'unique_cause_claimed': False, 'product_acceptance': False}
        atomic_json(folder / 'reference-contract.json', contract)
        atomic_json(folder / 'reference-contract-hash.json', {
            'sha256': file_sha256(folder / 'reference-contract.json')})
        state = _p1d_edit(service, output, folder, state, 'inject-light-fault',
            'light:room-lamp-light', {'intensity': fault_intensity}, original)
        fault_source = service.store.snapshot()
        fault_basis = source_basis(fault_source, service.store.project_dir)
        atomic_json(folder / 'fault-source.json', fault_source)
        diagnosis = _p1d_call(service, folder, 'diagnosis', 'diagnosis.create', {
            'authoring': _p1d_binding(state), 'observations': observations, 'render': contract['render']})
        _p1d_copy_measurement(folder, 'fault', diagnosis['baseline']['measurement'])
        trials = {}
        for case in alternatives:
            trial = _p1d_call(service, folder, 'trial-' + case['id'], 'diagnosis.probe', {
                'diagnosis_id': diagnosis['id'], 'patch': case['patch']})
            _p1d_copy_measurement(folder, 'trial-' + case['id'], trial['measurement'])
            trials[case['id']] = trial
            _p1d_require({'private_trial_kept_source': fault_source == service.store.snapshot(),
                'private_trial_kept_basis': fault_basis == source_basis(service.store.snapshot(), service.store.project_dir),
                'private_trial_kept_geometry': _p1d_meshes(service) == original['meshes']})
        checks = {
            'baseline_fault_measured': any(not row['passed'] for row in diagnosis['baseline']['checks']),
            'geometry_control_fails_original_bounds_or_anchors': trials['geometry']['passed'] is False,
            'material_control_fails_original_bounds': trials['material']['passed'] is False,
            'light_intervention_passes_complete_original_observations': trials['lighting']['passed'] is True,
            'private_trials_preserved_live_source': fault_source == service.store.snapshot(),
            'no_hypothesis_eliminated_without_prediction': all(
                trial['compatible_hypotheses'] == diagnosis['remaining_hypotheses'] for trial in trials.values()),
            'task_files_unchanged': all(file_sha256(path) == sha for path, sha in original['task_files'].items()),
            'original_goal_and_criteria_retained': _p1d_goal(service.store.snapshot()) == original['goal'],
        }
        summary = {'phase': 'measured_alternatives_need_host_review', 'checks': checks,
            'diagnosis_id': diagnosis['id'], 'trial_ids': {key: row['id'] for key, row in trials.items()},
            'baseline_values': diagnosis['baseline']['measurement']['values'],
            'trial_values': {key: row['measurement']['values'] for key, row in trials.items()},
            'material_native_change': material_change, 'session_id': state['session_id'],
            'checkpoint_id': state['checkpoint_id'], 'source_revision': state['base_revision'],
            'reference_contract_sha256': file_sha256(folder / 'reference-contract.json'),
            'review_images': [{'path': label + '.png', 'sha256': file_sha256(folder / (label + '.png'))}
                for label in ('reference', 'material-change', 'fault', 'trial-geometry', 'trial-material', 'trial-lighting')],
            'controlled_fault_not_hidden_cause_discovery': True,
            'host_review_supplied': False, 'full_P1_complete': False, 'product_accepted': False}
        atomic_json(folder / 'prepare-summary.json', summary)
        _p1d_require(checks)
        return summary
    finally:
        service.manager.close()


def p1_diagnosis_apply(output, review_file):
    """Apply the measured light repair after a real host inspects retained images.

    review_file contains reviewer, selected_trial='lighting', observations and
    images covering the exact path/SHA-256 rows in prepare-summary.review_images.
    Those are diagnostic host notes, not the later two production reviews.
    """
    output = Path(output).resolve()
    folder = output / 'diagnosis'
    summary = _p1d_load(folder / 'prepare-summary.json')
    review = _p1d_load(review_file)
    original = _p1d_load(folder / 'original.json')
    contract = _p1d_load(folder / 'reference-contract.json')
    if (not isinstance(review.get('reviewer'), str) or not review['reviewer'].strip()
            or review.get('selected_trial') != 'lighting' or not review.get('observations')):
        raise ValueError('Supply the actual host identity, observations and selected measured light trial')
    expected = {row['path']: row['sha256'] for row in summary['review_images']}
    supplied = {row['path']: row['sha256'] for row in review.get('images', [])}
    if supplied != expected or any(file_sha256(folder / path) != sha for path, sha in expected.items()):
        raise ValueError('The host review must bind every exact retained diagnostic image')
    _p1d_require({
        'reference_contract_unchanged': file_sha256(folder / 'reference-contract.json') == summary['reference_contract_sha256'],
        'reference_raw_unchanged': file_sha256(folder / 'reference.exr') == contract['reference_exr_sha256'],
        'implementation_unchanged': implementation_hash() == original['implementation_hash'],
    })
    if Path(review_file).resolve() != (folder / 'host-review.json').resolve():
        shutil.copy2(review_file, folder / 'host-review.json')
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = _p1d_state(service, output)
        _p1d_require({'same_fault_checkpoint': state['checkpoint_id'] == summary['checkpoint_id'],
                     'same_fault_source': service.store.snapshot() == _p1d_load(folder / 'fault-source.json')})
        request = {'diagnosis_id': summary['diagnosis_id'], 'trial_id': summary['trial_ids']['lighting'],
            'apply': True, 'authoring': _p1d_binding(state, 'p1-a05-apply-measured-light-repair')}
        repaired = _p1d_call(service, folder, 'apply-repair', 'diagnosis.repair', request)
        committed = service.store.snapshot()
        replay = _p1d_call(service, folder, 'replay-repair', 'diagnosis.repair', request)
        state = service.call('authoring.read', {'session_id': state['session_id']})
        _p1d_save_state(output, state)
        state = _p1d_observe(service, output, folder, state, 'repaired', contract['render']['camera'])
        reference = _p1d_load(folder / 'reference-source.json')
        values = _p1d_values(folder / 'repaired.exr')
        roi_checks = {row['id']: row['bounds'][0] <= values[row['id']] <= row['bounds'][1]
                      for row in contract['observations'] if row.get('kind') == 'image_roi'}
        with np.load(folder / 'original-table.npz') as before:
            table_checks = {key + '_bitwise_equal': bool(np.array_equal(before[key], value))
                            for key, value in _p1d_table(service).items()}
        loop_path = service.store.project_dir / 'history' / 'verification_loops' / original['loop_id'] / 'contract.json'
        current = service.store.snapshot()
        checks = {
            'repair_remeasured_complete_contract': repaired['passed'] is True and all(row['passed'] for row in repaired['checks']),
            'repair_applied_through_owned_session': repaired['applied'] is True
                and repaired['application']['session_id'] == original['session_id'],
            'idempotent_repair_replay': replay.get('idempotent') is True and committed == current,
            'all_current_native_roi_bounds_pass': all(roi_checks.values()),
            'source_entities_unchanged': current['entities'] == original['entities'],
            'all_geometry_bytes_unchanged': _p1d_meshes(service) == original['meshes'],
            'original_materials_restored': current['materials'] == reference['materials'],
            'light_matches_desired_reference': current['lights'] == reference['lights'],
            'source_camera_and_timeline_unchanged': current['camera'] == reference['camera']
                and current['timeline'] == reference['timeline'],
            'original_goal_and_criteria_retained': _p1d_goal(current) == original['goal'],
            'original_task_contract_retained': _p1d_load(loop_path) == original['production_contract'],
            'task_files_unchanged': all(file_sha256(path) == sha for path, sha in original['task_files'].items()),
            'two_original_relations_retained': state['spatial_relations'] == original['relations'],
            'relations_pass': state['spatial_report']['status'] == 'pass',
            'both_relation_measurements_reused': state['spatial_report']['reused_count'] == 2,
            'no_geometry_relation_recomputed': state['spatial_report']['measured_count'] == 0,
            'new_checkpoint_committed': state['checkpoint_id'] != summary['checkpoint_id'],
            'goal_not_auto_accepted': state['goal_status'] == 'not_assessed',
            **table_checks,
        }
        delta = _p1d_raw(folder / 'repaired.exr') - _p1d_raw(folder / 'reference.exr')
        result = {'phase': 'owned_light_repair_consumed_by_native_renderer', 'checks': checks,
            'native_roi_values': values, 'native_roi_checks': roi_checks,
            'reference_raw_rmse': float(np.sqrt(np.mean(delta * delta))),
            'reference_raw_max_abs': float(np.max(np.abs(delta))),
            'session_id': state['session_id'], 'checkpoint_id': state['checkpoint_id'],
            'source_revision': state['base_revision'], 'diagnosis_id': summary['diagnosis_id'],
            'repair_trial_id': summary['trial_ids']['lighting'],
            'host_review_sha256': file_sha256(folder / 'host-review.json'),
            'spatial_report': state['spatial_report'], 'implementation_hash': implementation_hash(),
            'hypotheses_eliminated': [], 'unique_cause_claimed': False,
            'full_P1_complete': False, 'product_accepted': False, 'final_acceptance_supplied': False}
        atomic_json(folder / 'repaired-source.json', current)
        atomic_json(folder / 'apply-summary.json', result)
        _p1d_require(checks)
        return result
    finally:
        service.manager.close()


def audit(output, **unused):
    service = room.open_service(output)
    try:
        current, loop, bound = binding(service, output)
        model = load(output / 'model-result.json')
        with np.load(output / 'edited-table.npz') as expected:
            decoded = room.compare_export(model['path'], service.store.snapshot(), expected)
        record(output, 'independent-glb-arrays', decoded)
        state = room.current(service, output)
        final_source = service.store.snapshot()
        final_open = call(service, output, 'final-open-door-sweep', 'physics.sweep', WALK)
        final_wall = call(service, output, 'final-solid-wall-sweep', 'physics.sweep', WALL_WALK)
        final_space = {'open_path_clear': final_open['blocked'] is False and final_open['position'] == WALK['end'],
            'wall_path_blocked': final_wall['blocked'] is True,
            'all_final_geometry_has_colliders': all(_coverage(final_open, final_source).values())
                and all(_coverage(final_wall, final_source).values()),
            'queries_preserve_final_source': service.store.snapshot() == final_source}
        require(final_space)
        record(output, 'final-space-summary', {'checks': final_space, 'collider_count': len(final_open['collider_coverage']['entries']),
            'source_revision': final_source['revision'], 'views': ['doorway', 'low_table']})
        diagnostic = load(output / 'diagnosis' / 'apply-summary.json')
        portable = load(output / 'portable-reopen-summary.json')
        phase_records = [load(path) for path in sorted(output.glob('process-*.json'))]
        processes = {row['phase']: {'pid': row['process_id'], 'instance': row.get('process_instance'),
                     'started_ns': row.get('process_started_ns')} for row in phase_records}
        final_request = load(output / 'final-review-request-result.json')
        review = service.call('production.inspect_review')
        frames = []
        for view in final_request['views']:
            image_path = Path(view['path'])
            job = load(image_path.parent / 'job.json')
            snapshot = load(image_path.parent / 'snapshot.json')
            rows = {'image_matches_review': room.sha(image_path) == view['sha256'],
                    'source_revision_matches': snapshot['revision'] == service.store.source['revision'],
                    'source_identity_matches': snapshot['id'] == service.store.source['id'],
                    'source_basis_matches': job['input_basis']['fingerprint'] == source_basis(service.store.snapshot(), service.store.project_dir)['fingerprint']}
            require(rows)
            frames.append({'id': view['id'], 'image_sha256': view['sha256'], 'checks': rows})
        checks = {**bound,
            'source_recipe_part_camera_identity': all(load(output / 'create-summary.json')['checks'].values()),
            'blockout_checkpoint_local_edit': all(load(output / 'edit-summary.json')['checks'].values())
                and abs(load(output / 'edit-summary.json')['max_displacement_m'] - .04) < .000001,
            'manual_edit_survives_detail': state['producer_complete'] and all(room.assert_edited_table_retained(service, output).values()),
            'door_relation_collider_paths_two_views': all(load(output / 'space-summary.json')['checks'].values()) and all(final_space.values()),
            'material_light_invalidation_diagnosis': all(diagnostic['checks'].values())
                and all(load(output / 'diagnosis' / 'prepare-summary.json')['checks'].values()),
            'fresh_process_continue_independent_exports': all(load(output / 'pause-summary.json')['checks'].values())
                and all(load(output / 'reopen-summary.json')['checks'].values()) and processes.get('pause') != processes.get('reopen')
                and all(portable['checks'].values()) and processes['portable-reopen']['instance'] != PROCESS_INSTANCE
                and all(decoded['checks'].values()),
            'same_source_continuation': state['session_id'] == load(output / 'create-summary.json')['session_id']
                and service.store.source['id'] == load(output / 'blockout-source.json')['id'],
            'ordinary_task_final_checks': current['status'] == 'completed' and loop['accepted'] is True
                and loop['contract'] == task(output)['production_contract'] and not loop['current_blockers'],
            'two_actual_host_reviews': review['blocker_count'] == 0 and review['reviewer_count'] >= 2 and len(frames) == 7,
        }
        require(checks)
        return record(output, 'qualification-summary', {'schema': 'imaginery.p1-ordinary-qualification.v1',
            'checks': checks, 'implementation_hash': implementation_hash(), 'source_id': service.store.source['id'],
            'source_revision': service.store.source['revision'], 'task_id': current['id'], 'session_id': state['session_id'],
            'loop_id': loop['loop_id'], 'original_requirement_count': len(loop['contract']['requirements']),
            'original_gate_count': len(loop['contract']['gates']), 'original_final_check_count': len(loop['contract']['final_checks']),
            'entity_count': len(service.store.source['entities']), 'material_count': len(service.store.source['materials']),
            'native_final_view_count': len(frames), 'final_settings': FINAL_SETTINGS, 'native_frames': frames,
            'reviewer_count': review['reviewer_count'], 'independent_glb': decoded,
            'portable_reopen': portable, 'processes': processes, 'process_id': os.getpid(),
            'scope': 'Original P1 ordinary room continuation and consumers on the pinned Linux CPU build; later phase and complete product acceptance remain separate.',
            'full_P1_complete': True, 'full_P2_complete': False, 'product_accepted': False})
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['create', 'edit', 'pause', 'reopen', 'review', 'advance', 'space', 'diagnosis-prepare', 'diagnosis-apply', 'final-review', 'finish', 'portable-reopen', 'audit'])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--review', type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    started = time.monotonic()
    started_ns = time.time_ns()
    fn = {'create': create, 'advance': advance, 'space': space,
          'diagnosis-prepare': lambda output, **kw: p1_diagnosis_prepare(output),
          'diagnosis-apply': p1_diagnosis_apply, 'final-review': final_review, 'finish': finish, 'audit': audit}.get(args.phase)
    try:
        result = fn(output, review_file=args.review) if fn else legacy_phase(output, args.phase.replace('-', '_'), review_file=args.review)
        record(output, 'process-' + args.phase + '-' + str(time.time_ns()), {'phase': args.phase, 'process_id': os.getpid(),
            'process_instance': PROCESS_INSTANCE, 'process_started_ns': started_ns,
            'elapsed_seconds': time.monotonic() - started, 'implementation_hash': implementation_hash(),
            'process_scope': 'One CLI invocation in its own interpreter. PID values may repeat across executor PID namespaces.'})
        print(json.dumps({'phase': args.phase, 'elapsed_seconds': time.monotonic() - started, 'result': result}, ensure_ascii=False))
    except Exception as exc:
        output.mkdir(parents=True, exist_ok=True)
        atomic_json(output / ('attempt-error-' + args.phase + '-' + str(time.time_ns()) + '.json'),
                    {'type': type(exc).__name__, 'message': str(exc), 'elapsed_seconds': time.monotonic() - started, 'process_id': os.getpid()})
        raise


if __name__ == '__main__':
    main()
