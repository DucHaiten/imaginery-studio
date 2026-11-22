"""Public room continuation with retained edits and actual geometry consumers.

The review helper is an explicitly labelled state-machine fixture. It is never
used as a visual or product acceptance receipt. Native product observations and
actual host reviews are retained separately by qualify_room_authoring_v051.py.
"""
from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import numpy as np
import pytest

from imaginery.authoring_geometry import _read
from imaginery.authoring_session import AuthoringRelationViolation, AuthoringSession
from imaginery.service import StudioService
from imaginery.store import ProjectStore


PREFIX = 'room'
TABLE = PREFIX + '-table-top'
DOOR = PREFIX + '-door-leaf'
LIGHT = PREFIX + '-lamp-light'
RELATION_IDS = {PREFIX + '-door-table', PREFIX + '-curtain-window-sill'}
RELATION = {
    'id': PREFIX + '-door-table', 'kind': 'swept_clearance',
    'a': {'entity_id': DOOR}, 'b': {'entity_id': TABLE}, 'min_m': .01,
    'motion': {'axis_world': [0, 0, 1], 'pivot_local': [0, 0, 0],
               'from_degrees': 0, 'to_degrees': 95,
               'max_step_degrees': 10, 'max_samples': 256},
}


def action(state, identity, **extra):
    return dict(session_id=state['session_id'], base_revision=state['base_revision'],
                expected_checkpoint=state['checkpoint_id'], action_id=identity, **extra)


@pytest.fixture
def room_service(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    service.call('workflow.configure', {'goal': {
        'intent': 'Continue the same editable room while retaining the table edit and door opening.',
        'required_parts': [TABLE, DOOR, PREFIX + '-chair-seat', PREFIX + '-curtain'],
    }})
    service.call('light.add', {'id': 'qualification-key', 'type': 'point', 'position': [0, -1, 3],
                               'color': [1, .95, .86], 'intensity': 35})
    service.call('entity.add', {'id': 'unrelated-object', 'kind': 'box', 'position': [8, 8, 0]})
    try:
        yield service
    finally:
        service.manager.close()


def planned_room(service):
    return service.call('authoring.create', {
        'producer': 'procedural', 'producer_args': {'recipe': 'room', 'prefix': PREFIX},
        'base_revision': service.store.source['revision'], 'action_id': 'room-create',
    })


def blockout(service):
    planned = planned_room(service)
    assert planned['stage'] == 'planned' and not planned['has_geometry']
    state = service.call('authoring.advance', action(planned, 'room-blockout'))
    assert state['stage'].endswith('blockout'), state.get('last_error', state)
    assert state['spatial_report']['status'] == 'pass'
    assert {row['id'] for row in state['spatial_report']['checks']} == RELATION_IDS
    assert state['has_geometry'] and not state['producer_complete']
    return state


def entity(service, identity):
    return next(row for row in service.store.snapshot()['entities'] if row['id'] == identity)


def arrays(service, identity=TABLE):
    return _read(entity(service, identity)['geometry'], service.store.project_dir)


def mesh_fingerprints(service):
    result = {}
    for row in service.store.snapshot()['entities']:
        geometry = row.get('geometry', {})
        if geometry.get('path'):
            path = service.store.resolve(geometry['path'])
            result[row['id']] = {'geometry': copy.deepcopy(geometry),
                                 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
    return result


def fixture_review(service, state, name):
    """Exercise the real native observation and review gates, not aesthetics."""
    observed = service.call('authoring.observe', action(state, name + '-observe',
        settings={'width': 24, 'height': 24, 'spp': 2, 'backend': 'mitsuba',
                  'device': 'cpu', 'max_depth': 2, 'denoise': False},
        timeout_seconds=90))
    assert Path(observed['image_path']).is_file()
    return service.call('authoring.review', action(observed, name + '-review',
        observation_ids=[observed['observation']['id']], decision='advance',
        reviewer='state-machine-fixture-only',
        notes='Fixture authorization for one transition; no human visual review or product acceptance is asserted.'))


def table_corner_edit(service, state, identity='table-corner'):
    before = arrays(service)
    vertices = before['vertices']
    upper = np.flatnonzero(np.isclose(vertices[:, 2], vertices[:, 2].max()))
    corner = int(upper[np.argmax(vertices[upper, 0] + vertices[upper, 1])])
    # UV seams may duplicate a geometric corner. Move its complete coordinate
    # class so an edit does not tear a closed surface at a texture seam.
    selected = np.flatnonzero(np.all(vertices == vertices[corner], axis=1)).tolist()
    args = action(state, identity, geometry_edits=[{
        'entity_id': TABLE, 'vertex_indices': selected, 'displacement_m': [0, 0, .02],
    }])
    changed = service.call('authoring.edit', args)
    return changed, args, selected, before


def test_room_planned_relation_defers_only_until_real_geometry_is_created(room_service):
    service = room_service
    source = service.store.snapshot()
    planned = planned_room(service)
    assert planned['stage'] == 'planned' and not planned['has_geometry']
    assert planned['spatial_report']['status'] == 'deferred'
    assert {row['id'] for row in planned['spatial_relations']} == RELATION_IDS
    assert {row['id'] for row in planned['spatial_report']['checks']} == RELATION_IDS
    assert service.store.snapshot() == source
    state = service.call('authoring.advance', action(planned, 'first-room-chunk'))
    assert state['spatial_report']['status'] == 'pass', state.get('last_error', state)
    assert state['spatial_report']['measured_count'] == 2
    assert {row['id'] for row in state['spatial_report']['checks']} == RELATION_IDS
    assert state['spatial_relations'] == planned['spatial_relations']
    assert state['stage'].endswith('blockout')
    assert not state['can_advance'] and state['review'] is None
    assert service.store.snapshot()['workflow'] == source['workflow']
    assert entity(service, 'unrelated-object') == source['entities'][0]


def test_room_mid_producer_edit_survives_both_later_chunks(room_service):
    service = room_service
    state = blockout(service)
    before_meshes = mesh_fingerprints(service)
    changed, _, selected, before = table_corner_edit(service, state)
    edited = arrays(service)
    other = np.setdiff1d(np.arange(len(before['vertices'])), selected)
    np.testing.assert_array_equal(edited['vertices'][other], before['vertices'][other])
    np.testing.assert_array_equal(edited['faces'], before['faces'])
    np.testing.assert_array_equal(edited['uv'], before['uv'])
    assert edited['vertices'][selected, 2] - before['vertices'][selected, 2] == pytest.approx([.02] * len(selected), abs=.0000001)
    edited_fingerprint = mesh_fingerprints(service)[TABLE]
    for index in range(2):
        ready = fixture_review(service, changed, 'continue-' + str(index))
        changed = service.call('authoring.advance', action(ready, 'room-next-' + str(index)))
        assert changed['status'] != 'stage_failed', changed.get('last_error', changed)
        assert mesh_fingerprints(service)[TABLE] == edited_fingerprint
        np.testing.assert_array_equal(arrays(service)['vertices'], edited['vertices'])
        assert changed['spatial_report']['status'] == 'pass'
        assert changed['producer']['reused_chunk_ids']
    after_meshes = mesh_fingerprints(service)
    for identity, fingerprint in before_meshes.items():
        if identity not in {TABLE, PREFIX + '-curtain', PREFIX + '-lamp-base'}:
            assert after_meshes[identity] == fingerprint
    assert changed['producer_complete']
    assert changed['goal_status'] == 'not_assessed'
    assert service.call('workflow.status')['status'] != 'accepted'


def test_room_material_light_and_camera_edits_reuse_geometry_and_spatial_measurement(room_service, monkeypatch):
    service = room_service
    state = blockout(service)
    fingerprints = mesh_fingerprints(service)
    identities = {row['id']: row['measurement_identity'] for row in state['spatial_report']['checks']}
    assert set(identities) == RELATION_IDS
    import imaginery.authoring_sweep as sweep
    import imaginery.authoring_relations as relations
    def unexpected_measurement(*args, **kwargs):
        raise AssertionError('Unchanged endpoint geometry must reuse both retained room measurements')
    monkeypatch.setattr(sweep, 'measure_sweep', unexpected_measurement)
    monkeypatch.setattr(relations, '_measure', unexpected_measurement)
    material_id = entity(service, TABLE)['material']
    for name, patch in [
        ('material', {'target': 'material:' + material_id, 'patch': {'roughness': .61}}),
        ('light', {'target': 'light:' + LIGHT, 'patch': {'intensity': 42}}),
        ('camera', {'target': 'camera', 'patch': {'fov': 52}}),
    ]:
        state = service.call('authoring.edit', action(state, 'change-' + name, patches=[patch]))
        assert mesh_fingerprints(service) == fingerprints
        assert state['spatial_report']['status'] == 'pass'
        assert state['spatial_report']['measured_count'] == 0
        assert state['spatial_report']['reused_count'] == 2
        assert {row['id']: row['measurement_identity'] for row in state['spatial_report']['checks']} == identities


def test_room_pause_reopen_continue_and_edit_replay_are_idempotent(room_service):
    service = room_service
    state, edit_args, _, _ = table_corner_edit(service, blockout(service))
    source = service.store.snapshot()
    fingerprints = mesh_fingerprints(service)
    pause_args = action(state, 'pause-room')
    paused = service.call('authoring.pause', pause_args)
    assert paused['checkpoint_id'] == state['checkpoint_id']
    assert service.store.snapshot() == source
    with pytest.raises(ValueError, match='paus'):
        service.call('authoring.advance', action(paused, 'blocked-while-paused'))
    reopened = StudioService(ProjectStore.open(service.store.project_dir))
    try:
        retained = reopened.call('authoring.read', {'session_id': state['session_id']})
        assert retained['checkpoint_id'] == state['checkpoint_id']
        assert not retained['can_advance']
        assert reopened.call('authoring.pause', pause_args)['replayed']
        continued = reopened.call('authoring.continue', action(retained, 'continue-room'))
        assert continued['checkpoint_id'] == state['checkpoint_id']
        replayed = reopened.call('authoring.edit', edit_args)
        assert replayed['replayed'] and replayed['checkpoint_id'] == state['checkpoint_id']
        assert reopened.store.snapshot() == source
        assert mesh_fingerprints(reopened) == fingerprints
        assert continued['review'] is None and not continued['can_advance']
    finally:
        reopened.manager.close()


def test_room_edit_commit_recovers_after_publication_interruption(room_service, monkeypatch):
    service = room_service
    state = blockout(service)
    original = AuthoringSession._publish
    interrupted = []
    def fail_once(self, record, head, protected_fields=None):
        if not interrupted:
            interrupted.append(copy.deepcopy(head))
            raise RuntimeError('room fixture interruption after durable commit')
        return original(self, record, head, protected_fields)
    monkeypatch.setattr(AuthoringSession, '_publish', fail_once)
    vertices = arrays(service)['vertices']
    seam_indices = np.flatnonzero(np.all(vertices == vertices[0], axis=1)).tolist()
    args = action(state, 'interrupted-room-edit', geometry_edits=[{
        'entity_id': TABLE, 'vertex_indices': seam_indices, 'displacement_m': [.005, 0, 0],
    }])
    with pytest.raises(RuntimeError, match='room fixture interruption'):
        service.call('authoring.edit', args)
    reopened = StudioService(ProjectStore.open(service.store.project_dir))
    try:
        recovered = reopened.call('authoring.read', {'session_id': state['session_id']})
        source = reopened.store.snapshot()
        geometry = mesh_fingerprints(reopened)
        assert recovered['base_revision'] == state['base_revision'] + 1
        assert recovered['checkpoint_id'] == interrupted[0]['id']
        replayed = reopened.call('authoring.edit', args)
        assert replayed['replayed'] and replayed['recovered']
        assert reopened.store.snapshot() == source
        assert mesh_fingerprints(reopened) == geometry
        assert recovered['producer']['checkpoint_id'] == interrupted[0]['producer']['checkpoint_id']
    finally:
        reopened.manager.close()


def test_room_door_motion_obstruction_cannot_publish_or_weaken_the_contract(room_service):
    service = room_service
    state = blockout(service)
    from imaginery.physics import scene_transforms
    source = service.store.snapshot()
    transform, _ = scene_transforms(source)
    hinge = transform[DOOR][:3, 3]
    tabletop = entity(service, TABLE)
    # Move the actual authored tabletop into the quarter-turn swept by the leaf.
    # Keep its vertical position so the test uses real overlapping surfaces.
    bad_position = [float(hinge[0] + .9), float(hinge[1] + .6), tabletop['position'][2]]
    # The closed and fully open poses are clear. Only checking endpoints would
    # miss the obstruction partway through the requested continuous motion.
    from imaginery.authoring_relations import evaluate_relations
    static_rule = {'id': 'endpoint', 'kind': 'clearance', 'a': {'entity_id': DOOR},
                   'b': {'entity_id': TABLE}, 'min_m': .01}
    for angle in (0, 95):
        candidate = copy.deepcopy(source)
        next(row for row in candidate['entities'] if row['id'] == TABLE)['position'] = bad_position
        leaf = next(row for row in candidate['entities'] if row['id'] == DOOR)
        leaf['rotation'][2] += angle
        assert evaluate_relations(candidate, service.store.project_dir, [static_rule])['status'] == 'pass'
    saved = copy.deepcopy(AuthoringSession(service)._load(state['session_id']))
    with pytest.raises(AuthoringRelationViolation) as failure:
        service.call('authoring.edit', action(state, 'block-door-motion', patches=[{
            'target': 'entity:' + TABLE, 'patch': {'position': bad_position},
        }]))
    check = next(row for row in failure.value.report['checks'] if row['id'] == PREFIX + '-door-table')
    assert check['status'] == 'fail'
    assert check['kind'] == 'swept_clearance'
    assert service.store.snapshot() == source
    assert AuthoringSession(service)._load(state['session_id']) == saved
    with pytest.raises(ValueError, match='cannot be weakened'):
        service.call('authoring.edit', action(state, 'remove-door-rule', spatial_relations=[], patches=[{
            'target': 'entity:' + TABLE, 'patch': {'position': bad_position},
        }]))
    assert service.store.snapshot() == source
