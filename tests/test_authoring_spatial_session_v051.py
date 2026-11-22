"""Native relation checks protect the scene before authoring publishes a change."""
import copy
import json

import numpy as np
import pytest

from imaginery.authoring_session import AuthoringRelationViolation, AuthoringSession
from imaginery.store import digest
from test_authoring_session_v051 import authoring_service, manual, observe, request, review, VERTICES, FACES


def clearance():
    return {'id': 'subject-protected', 'kind': 'clearance',
            'a': {'entity_id': 'subject'}, 'b': {'entity_id': 'protected'}, 'min_m': .2}


def test_spatial_rejection_preserves_source_checkpoint_review_and_geometry(authoring_service):
    service = authoring_service
    state = manual(service, spatial_relations=[clearance()])
    state = review(service, observe(service, state))
    before = service.store.snapshot()
    saved = copy.deepcopy(AuthoringSession(service)._load(state['session_id']))
    with pytest.raises(AuthoringRelationViolation) as failure:
        service.call('authoring.edit', request(state, 'overlap', patches=[{
            'target': 'entity:subject', 'patch': {'position': [2.4, 0, 0]}}]))
    assert failure.value.report['status'] == 'fail'
    assert service.store.snapshot() == before
    current = AuthoringSession(service)._load(state['session_id'])
    assert current == saved
    assert current['review']['decision'] == 'advance'
    assert current['checkpoint']['id'] == state['checkpoint_id']


def test_valid_edit_measures_relations_and_reopen_preserves_contract(authoring_service):
    service = authoring_service
    state = manual(service, spatial_relations=[clearance()])
    edited = service.call('authoring.edit', request(state, 'within-space', patches=[{
        'target': 'entity:subject', 'patch': {'position': [.3, 0, 0]}}]))
    assert edited['spatial_report']['status'] == 'pass'
    assert edited['spatial_report_current']
    assert edited['spatial_relations'] == state['spatial_relations']
    read = AuthoringSession(service).read({'session_id': edited['session_id']})
    assert read['spatial_report'] == edited['spatial_report']
    assert read['checkpoint']['id'] != state['checkpoint']['id']
    assert service.store.source['revision'] == state['base_revision'] + 1


def test_invalid_initial_scene_can_be_repaired_atomically(authoring_service):
    service = authoring_service
    service.call('mesh.create', {'id': 'subject', 'vertices': VERTICES, 'faces': FACES})
    service.call('entity.update', {'id': 'subject', 'patch': {'position': [2.5, 0, 0]}})
    state = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['subject'],
        'base_revision': service.store.source['revision'], 'action_id': 'bad-initial',
        'spatial_relations': [clearance()]})
    assert state['spatial_report']['status'] == 'fail'
    repaired = service.call('authoring.edit', request(state, 'repair-separation', patches=[{
        'target': 'entity:subject', 'patch': {'position': [0, 0, 0]}}]))
    assert repaired['spatial_report']['status'] == 'pass'


def test_spatial_contract_cannot_be_replaced_or_removed(authoring_service):
    service = authoring_service
    state = manual(service, spatial_relations=[clearance()])
    with pytest.raises(ValueError, match='cannot be weakened'):
        service.call('authoring.edit', request(state, 'weaken', spatial_relations=[], patches=[{
            'target': 'entity:subject', 'patch': {'position': [3, 0, 0]}}]))
    path = service.store.project_dir / 'history' / 'authoring' / state['session_id'] / 'session.json'
    saved = json.loads(path.read_text())
    saved['spatial_relations'] = []
    path.write_text(json.dumps(saved))
    with pytest.raises(ValueError, match='contract changed'):
        service.call('authoring.read', {'session_id': state['session_id']})


@pytest.mark.parametrize('patch', [{'position': [1, 0, 0]}, {'rotation': [0, 0, 30]},
                                 {'scale': [2, 1, 1]}, {'visible': False}])
def test_unowned_child_world_state_is_protected(authoring_service, patch):
    service = authoring_service
    service.call('mesh.create', {'id': 'subject', 'vertices': VERTICES, 'faces': FACES})
    service.call('entity.update', {'id': 'protected', 'patch': {'parent': 'subject'}})
    state = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['subject'],
        'base_revision': service.store.source['revision'], 'action_id': 'parent-owner'})
    before = digest(service.store.snapshot())
    with pytest.raises(ValueError, match='unrelated entity in world space'):
        service.call('authoring.edit', request(state, 'move-parent', patches=[{
            'target': 'entity:subject', 'patch': patch}]))
    assert digest(service.store.snapshot()) == before


def test_owned_parent_and_child_can_move_together(authoring_service):
    service = authoring_service
    service.call('mesh.create', {'id': 'subject', 'vertices': VERTICES, 'faces': FACES})
    service.call('entity.update', {'id': 'protected', 'patch': {'parent': 'subject'}})
    state = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['subject', 'protected'],
        'base_revision': service.store.source['revision'], 'action_id': 'whole-group'})
    edited = service.call('authoring.edit', request(state, 'move-group', patches=[{
        'target': 'entity:subject', 'patch': {'position': [1, 0, 0]}}]))
    assert edited['status'] == 'needs_observation'
    from imaginery.physics import scene_transforms
    transforms, _ = scene_transforms(service.store.snapshot())
    np.testing.assert_array_equal(transforms['protected'][:3, 3], [4, 0, 0])


def test_public_brush_keeps_unselected_vertices_and_spatial_contract(authoring_service):
    service = authoring_service
    state = manual(service, spatial_relations=[clearance()])
    before = service.call('authoring.read', {'session_id': state['session_id'],
        'geometry': {'entity_id': 'subject', 'limit': 16}})['geometry']
    edited = service.call('authoring.edit', request(state, 'corner-brush', geometry_brushes=[{
        'entity_id': 'subject', 'center_m': [.5, .5, .5], 'radius_m': .2,
        'displacement_m': [0, 0, .08], 'expected_mesh_sha256': before['sha256']}]))
    after = service.call('authoring.read', {'session_id': state['session_id'],
        'geometry': {'entity_id': 'subject', 'limit': 16}})['geometry']
    old = np.asarray(before['vertices']); new = np.asarray(after['vertices'])
    changed = np.flatnonzero(np.any(old != new, axis=1))
    assert changed.tolist() == [6]
    assert edited['brush_measurements'][0]['selected_vertices'] == 1
    assert edited['spatial_report']['status'] == 'pass'
    assert edited['measurements'][0]['faces_unchanged']


def test_camera_only_edit_reuses_relation_measurement(authoring_service, monkeypatch):
    service = authoring_service
    state = manual(service, spatial_relations=[clearance()])
    import imaginery.geometry_v050 as geometry
    def unexpected(*args, **kwargs):
        raise AssertionError('Unchanged geometry should reuse the retained measurement')
    monkeypatch.setattr(geometry, 'contact_measurement', unexpected)
    edited = service.call('authoring.edit', request(state, 'camera-only', patches=[{
        'target': 'camera', 'patch': {'position': [2, -5, 2]}}]))
    assert edited['spatial_report']['status'] == 'pass'


def test_unknown_relation_geometry_cannot_publish_a_guarded_edit(authoring_service):
    service = authoring_service
    state = manual(service, spatial_relations=[clearance()])
    before = service.store.snapshot()
    with pytest.raises(AuthoringRelationViolation) as failure:
        service.call('authoring.edit', request(state, 'unsupported-kind', patches=[{
            'target': 'entity:subject', 'patch': {'kind': 'curves', 'params': {}}}]))
    assert failure.value.report['status'] == 'unknown'
    assert service.store.snapshot() == before


def test_combined_opening_patch_and_world_brush_use_the_resolved_descendant_transform(authoring_service):
    service = authoring_service
    opening = {'id': 'opening', 'width': 1, 'height': 1, 'x': 0, 'z': -.5}
    service.call('entity.add', {'id': 'host', 'kind': 'box', 'params': {'openings': [opening]}})
    service.call('entity.add', {'id': 'mount', 'kind': 'box', 'params': {'opening_binding': {
        'wall_id': 'host', 'opening_id': 'opening', 'role': 'glass_pane', 'offset_y': 0}}})
    service.call('mesh.create', {'id': 'subject', 'vertices': VERTICES, 'faces': FACES})
    service.call('entity.update', {'id': 'subject', 'patch': {'parent': 'mount'}})
    state = service.call('authoring.create', {'producer': 'manual',
        'owned_entity_ids': ['host', 'mount', 'subject'],
        'base_revision': service.store.source['revision'], 'action_id': 'bound-descendant'})
    before = service.call('authoring.read', {'session_id': state['session_id'],
        'geometry': {'entity_id': 'subject', 'limit': 16}})['geometry']
    edited = service.call('authoring.edit', request(state, 'move-opening-and-brush',
        patches=[{'target': 'entity:host', 'patch': {'params': {'openings': [{**opening, 'x': 1}]}}}],
        geometry_brushes=[{'entity_id': 'subject', 'space': 'world',
            'center_m': [.5, .5, .5], 'radius_m': .1, 'displacement_m': [0, 0, .02]}]))
    after = service.call('authoring.read', {'session_id': state['session_id'],
        'geometry': {'entity_id': 'subject', 'limit': 16}})['geometry']
    old = np.asarray(before['vertices']); new = np.asarray(after['vertices'])
    # The opening moves the child +1 m in X. The brush now covers the child's
    # local -X corner (index 7), not its previous +X corner (index 6).
    assert np.flatnonzero(np.any(old != new, axis=1)).tolist() == [7]
    assert new[7] - old[7] == pytest.approx([0, 0, .02], abs=.000001)
    np.testing.assert_array_equal(new[6], old[6])
    assert np.asarray(after['world_transform'])[:3, 3] == pytest.approx([1, 0, 0])
    assert edited['brush_measurements'][0]['world_transform'] == after['world_transform']
    assert edited['base_revision'] == state['base_revision'] + 1


def test_combined_binding_patch_cannot_overwrite_a_generated_mesh_with_a_brush(authoring_service):
    service = authoring_service
    opening = {'id': 'opening', 'width': 1, 'height': 1, 'x': 0, 'z': -.5}
    service.call('entity.add', {'id': 'host', 'kind': 'box', 'params': {'openings': [opening]}})
    state = manual(service)
    before = service.store.snapshot()
    retained = copy.deepcopy(AuthoringSession(service)._load(state['session_id']))
    with pytest.raises(ValueError, match='active generator'):
        service.call('authoring.edit', request(state, 'bind-and-brush',
            patches=[{'target': 'entity:subject', 'patch': {'params': {'opening_binding': {
                'wall_id': 'host', 'opening_id': 'opening', 'role': 'door_leaf', 'offset_y': 0}}}}],
            geometry_brushes=[{'entity_id': 'subject', 'space': 'world',
                'center_m': [.5, .5, .5], 'radius_m': .1, 'displacement_m': [0, 0, .02]}]))
    assert service.store.snapshot() == before
    assert AuthoringSession(service)._load(state['session_id']) == retained
    assert not (service.store.project_dir / 'geometry' / 'authoring').exists()
