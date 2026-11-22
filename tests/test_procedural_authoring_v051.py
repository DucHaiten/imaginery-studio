"""Publication, dirty reads and retry contracts with actual editable geometry.

This small recipe isolates the generic producer from room-specific geometry.
Its first chunk really invokes Ink; session observations use the native CPU
renderer. These tests do not claim visual acceptance of the room product.
"""
import copy
import json
from pathlib import Path

import pytest

from imaginery import procedural_progress
from imaginery.authoring_session import AuthoringSession
from imaginery.geometry import compile_entity
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.store import ProjectStore, digest


class GeometryRecipe:
    __file__ = __file__

    def __init__(self):
        self.calls = []
        self.fail = False
        self.escape = False

    def build_plan(self, args, source):
        return {'id': 'geometry-fixture', 'version': 1,
                'owned_entity_ids': ['subject', 'trim', 'stone'], 'owned_light_ids': ['fixture-light'],
                'chunks': [
                    {'id': 'fixture:wall', 'depends_on': [], 'reads': [], 'writes': ['subject'],
                     'light_writes': ['fixture-light']},
                    {'id': 'fixture:trim', 'depends_on': ['fixture:wall'],
                     'reads': ['/entities/subject/position', '/entities/subject/geometry/path'], 'writes': ['trim']},
                    {'id': 'fixture:stone', 'depends_on': ['fixture:wall'], 'reads': [], 'writes': ['stone']}]}

    def execute_chunk(self, chunk, source, root):
        self.calls.append(chunk['id'])
        proposal = copy.deepcopy(source)
        if self.fail:
            raise ValueError('Injected failure before source publication')
        if chunk['id'] == 'fixture:wall':
            entity = {'id': 'subject', 'kind': 'wall', 'name': 'Editable compiled wall', 'visible': True,
                      'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'parent': None,
                      'material': 'default', 'params': {'width': 1.0, 'height': 1.0, 'thickness': .2}, 'tags': []}
            entity['geometry'] = compile_entity(entity, root, proposal['seed'])
            entity['kind'] = 'mesh'
            proposal['entities'].append(entity)
            proposal['lights'].append({'id': 'fixture-light', 'type': 'point', 'enabled': True,
                                       'position': [0, -2, 2], 'color': [1, 1, 1], 'intensity': 2})
        else:
            from imaginery.reference import _write_mesh_entity
            from imaginery.meshes import primitive_mesh_arrays
            identity = 'trim' if chunk['id'] == 'fixture:trim' else 'stone'
            vertices, faces, _, uv = primitive_mesh_arrays('box', {'size': [.1, .1, .1]})
            found = next((row for row in proposal['entities'] if row['id'] == identity), None)
            entity = copy.deepcopy(found) if found else _write_mesh_entity(vertices, faces, root, identity, uv=uv)
            if identity == 'trim':
                subject = next(row for row in proposal['entities'] if row['id'] == 'subject')
                original = entity.get('params', {}).get('generated_position', entity['position'])
                desired = [subject['position'][0] + .55, subject['position'][1], subject['position'][2] + .5]
                entity['position'] = [a + b - c for a, b, c in zip(desired, entity['position'], original)]
                entity['params']['generated_position'] = desired
            else:
                entity['position'] = [-.8, 0, .1]
            if found:
                proposal['entities'][proposal['entities'].index(found)] = entity
            else:
                proposal['entities'].append(entity)
        if self.escape:
            next(row for row in proposal['entities'] if row['id'] == 'protected')['position'] = [9, 0, 0]
        return {'source': proposal, 'material_ids': [], 'owned_light_ids': ['fixture-light'],
                'measurements': {'executed_chunk_id': chunk['id']}}


@pytest.fixture
def recipe(monkeypatch):
    recipe = GeometryRecipe()
    original = procedural_progress._recipe
    monkeypatch.setattr(procedural_progress, '_recipe', lambda name: recipe if name == 'fixture' else original(name))
    return recipe


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    result = StudioService(ProjectStore.create(tmp_path / 'project'))
    result.call('workflow.configure', {'goal': {'intent': 'Retain editable geometry and resume only affected work'}})
    result.call('entity.add', {'id': 'protected', 'kind': 'box', 'position': [3, 0, 0]})
    try:
        yield result
    finally:
        result.manager.close()


def _request(state, action, **extra):
    return {'session_id': state['session_id'], 'base_revision': state['base_revision'],
            'expected_checkpoint': state['checkpoint_id'], 'action_id': action, **extra}


def _create(service):
    return service.call('authoring.create', {'producer': 'procedural', 'producer_args': {'recipe': 'fixture'},
                        'base_revision': service.store.source['revision'], 'action_id': 'create-procedural'})


def _review(service, state, action):
    seen = service.call('authoring.observe', _request(state, action + '-observe', settings={
        'width': 24, 'height': 24, 'spp': 2, 'backend': 'mitsuba', 'device': 'cpu',
        'max_depth': 2, 'denoise': False}, camera={
        'position': [2, -4, 2], 'target': [0, 0, .5], 'up': [0, 0, 1], 'fov': 45}, timeout_seconds=120))
    return service.call('authoring.review', _request(seen, action + '-review',
        observation_ids=[seen['observations'][-1]['id']], decision='advance', reviewer='procedural-contract-test',
        notes='The real native fixture image is retained for this exact checkpoint; authorize one bounded stage only.'))


def _finish(service, state):
    for index in range(3):
        if state['has_geometry']:
            state = _review(service, state, 'stage-' + str(index))
        state = service.call('authoring.advance', _request(state, 'advance-' + str(index)))
        assert state['status'] != 'stage_failed', state.get('stage_error')
    assert state['producer_complete']
    return state


def test_plan_rejects_cycles_and_outside_writes_before_any_chunk(service, recipe, monkeypatch):
    original = recipe.build_plan
    before = service.store.snapshot()
    for defect in ('cycle', 'outside'):
        def invalid(args, source):
            plan = original(args, source)
            if defect == 'cycle':
                plan['chunks'][0]['depends_on'] = ['fixture:trim']
            else:
                plan['chunks'][1]['writes'] = ['protected']
            return plan
        monkeypatch.setattr(recipe, 'build_plan', invalid)
        with pytest.raises(ValueError):
            _create(service)
        assert service.store.snapshot() == before
        assert recipe.calls == []


def test_complete_session_reopens_only_dirty_chunk_and_keeps_hand_edits(service, recipe):
    state = _create(service)
    assert state['stage'] == 'planned' and state['next_stage'] == 'fixture:wall'
    assert not state['has_geometry'] and not recipe.calls
    state = _finish(service, state)
    assert recipe.calls == ['fixture:wall', 'fixture:trim', 'fixture:stone']
    original_goal = copy.deepcopy(service.store.source['workflow'])
    protected = copy.deepcopy(next(row for row in service.store.source['entities'] if row['id'] == 'protected'))
    stone = copy.deepcopy(next(row for row in service.store.source['entities'] if row['id'] == 'stone'))
    stone_sha = file_sha256(service.store.project_dir / stone['geometry']['path'])
    original_receipt = copy.deepcopy(state['producer'])
    receipt_path = service.store.project_dir / original_receipt['checkpoint_path']
    receipt_sha = file_sha256(receipt_path)

    # Camera and light edits are absent from this geometry plan's read sets.
    state = service.call('authoring.edit', _request(state, 'camera-light', patches=[
        {'target': 'camera', 'patch': {'position': [3, -5, 2]}},
        {'target': 'light:fixture-light', 'patch': {'intensity': 3}}]))
    assert state['producer_complete'] and state['producer']['dirty_chunk_ids'] == []
    # Move both an input and the dependent generated part. The recipe receives
    # both current edits when it updates the dependent position.
    trim_before = next(row for row in service.store.source['entities'] if row['id'] == 'trim')['position']
    state = service.call('authoring.edit', _request(state, 'move-input', patches=[
        {'target': 'entity:subject', 'patch': {'position': [.2, 0, .1]}},
        {'target': 'entity:trim', 'patch': {'position': [trim_before[0], .07, trim_before[2]]}}]))
    assert not state['producer_complete']
    assert state['producer']['dirty_chunk_ids'] == ['fixture:trim']
    assert state['producer']['reused_chunk_ids'] == ['fixture:wall', 'fixture:stone']
    edited_subject = copy.deepcopy(next(row for row in service.store.source['entities'] if row['id'] == 'subject'))
    state = _review(service, state, 'edited')
    state = service.call('authoring.advance', _request(state, 'rebuild-trim'))
    assert state['producer_complete'] and state['producer']['executed_chunk_id'] == 'fixture:trim'
    assert recipe.calls == ['fixture:wall', 'fixture:trim', 'fixture:stone', 'fixture:trim']
    assert next(row for row in service.store.source['entities'] if row['id'] == 'subject') == edited_subject
    assert next(row for row in service.store.source['entities'] if row['id'] == 'trim')['position'] == pytest.approx([.75, .07, .6])
    assert next(row for row in service.store.source['entities'] if row['id'] == 'stone') == stone
    assert file_sha256(service.store.project_dir / stone['geometry']['path']) == stone_sha
    assert next(row for row in service.store.source['entities'] if row['id'] == 'protected') == protected
    assert service.store.source['workflow'] == original_goal
    assert file_sha256(receipt_path) == receipt_sha
    assert procedural_progress.inspect(original_receipt['progress_id'], service.store.project_dir,
                                       checkpoint_id=original_receipt['checkpoint_id']) == original_receipt
    assert state['goal_status'] == 'not_assessed'


def test_pause_reopen_failed_chunk_retry_and_action_replay_do_not_duplicate(service, recipe):
    state = _create(service)
    revision, checkpoint = state['base_revision'], state['checkpoint_id']
    pause_request = _request(state, 'pause', reason='Stop at the retained producer boundary')
    paused = service.call('authoring.pause', pause_request)
    assert paused['status'] == 'paused' and not paused['can_advance']
    assert paused['base_revision'] == revision and paused['checkpoint_id'] == checkpoint
    with pytest.raises(ValueError, match='paused'):
        service.call('authoring.advance', _request(paused, 'cannot-advance'))
    assert service.call('authoring.pause', pause_request)['replayed']
    reopened = StudioService(ProjectStore.open(service.store.project_dir))
    try:
        state = reopened.call('authoring.read', {'session_id': state['session_id']})
        assert state['paused'] and state['checkpoint_id'] == checkpoint
        state = reopened.call('authoring.continue', _request(state, 'continue'))
        assert state['can_advance'] and not recipe.calls
        recipe.fail = True
        failed_request = _request(state, 'first-attempt')
        state = reopened.call('authoring.advance', failed_request)
        assert state['status'] == 'stage_failed'
        assert state['base_revision'] == revision and state['checkpoint_id'] == checkpoint
        assert state['producer']['executed_chunk_id'] is None
        assert Path(state['stage_error']['failure_path']).is_file()
        assert reopened.call('authoring.advance', failed_request)['replayed']
        assert len(recipe.calls) == 1
        recipe.fail = False
        retry = _request(state, 'retry')
        state = reopened.call('authoring.advance', retry)
        assert state['stage'] == 'fixture:wall' and state['has_geometry']
        assert state['base_revision'] == revision + 1
        assert reopened.call('authoring.advance', retry)['replayed']
        assert len(recipe.calls) == 2
        assert [row['id'] for row in reopened.store.source['entities']].count('subject') == 1
    finally:
        reopened.manager.close()


def test_chunk_cannot_expand_its_declared_writes(service, recipe):
    state = _create(service)
    before = service.store.snapshot()
    recipe.escape = True
    failed = service.call('authoring.advance', _request(state, 'outside-write'))
    assert failed['status'] == 'stage_failed'
    assert 'undeclared entities target: protected' in failed['stage_error']['message']
    assert service.store.snapshot() == before
    assert failed['checkpoint_id'] == state['checkpoint_id']


def test_path_leaf_reads_hash_bytes_and_receipt_tampering_is_rejected(service, recipe):
    root = service.store.project_dir
    outcome = procedural_progress.begin({'recipe': 'fixture'}, service.store.snapshot(), root)
    for _ in range(3):
        previous = outcome['result']
        outcome = procedural_progress.advance(previous['progress_id'], outcome['source'], root,
                                                expected_checkpoint=previous['checkpoint_id'])
    assert outcome['result']['complete']
    previous = outcome['result']
    subject = next(row for row in outcome['source']['entities'] if row['id'] == 'subject')
    path = root / subject['geometry']['path']
    original = path.read_bytes()
    try:
        path.write_bytes(original + b'\n')
        changed = procedural_progress.reconcile(previous['progress_id'], outcome['source'], root,
                                                   expected_checkpoint=previous['checkpoint_id'])
        assert changed['result']['dirty_chunk_ids'] == ['fixture:trim']
    finally:
        path.write_bytes(original)
    manifest = root / previous['checkpoint_path']
    value = json.loads(manifest.read_text())
    value['state']['complete'] = False
    manifest.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='identity changed'):
        procedural_progress.inspect(previous['progress_id'], root, checkpoint_id=previous['checkpoint_id'])
