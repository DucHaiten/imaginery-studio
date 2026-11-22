"""Real public recipe entry and owned task wiring, without final visual approval.

Small native frames exercise intermediate observation/review boundaries. They
are control-path evidence, not a claim that the room meets a visual product
brief. The task must still wait for its existing final review obligations.
"""
import copy
import json

import jsonschema
import pytest

from imaginery.provenance import file_sha256
from imaginery.service import StudioService, tool_definitions
from imaginery.store import ProjectStore
from imaginery.task_continuation import AUTHORING_ACTIONS, AUTHORING_QUERIES, TaskContinuation
from imaginery.workflow import ProjectWorkflow


SETTINGS = {'width': 24, 'height': 24, 'spp': 2, 'batch_spp': 2,
            'backend': 'mitsuba', 'device': 'cpu', 'max_depth': 2, 'denoise': False}


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    try:
        yield service
    finally:
        service.manager.close()


def _request(state, identity, **extra):
    return {'session_id': state['session_id'], 'base_revision': state['base_revision'],
            'expected_checkpoint': state['checkpoint_id'], 'action_id': identity, **extra}


def _review_intermediate(studio, state, identity):
    camera = state['producer']['measurements'].get('suggested_camera')
    seen = studio.call('authoring.observe', _request(state, identity + '-observe',
                       settings=SETTINGS, camera=camera, timeout_seconds=120))
    assert seen['status'] == 'needs_review'
    assert seen['observations'][-1]['sha256'] == file_sha256(seen['observations'][-1]['image_path'])
    return studio.call('authoring.review', _request(seen, identity + '-review',
        observation_ids=[seen['observations'][-1]['id']], decision='advance',
        reviewer='procedural-wiring-contract-test',
        notes='The retained native image covers this exact intermediate checkpoint. Authorize one bounded chunk for the control-path test; final visual acceptance is still pending.'))


def _loop(studio, task):
    return studio.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})


def _pending_session(studio, task):
    loop = _loop(studio, task)
    pending = loop['pending']
    assert pending['spec']['operation'] == 'authoring.produce'
    assert pending['poll']['operation'] == 'authoring.resume'
    return studio.call('authoring.read', pending['poll']['args'])


def test_public_produce_builds_real_geometry_and_pause_resume_keeps_one_session(studio):
    # Unrelated existing geometry must not suppress deferred owned relations.
    studio.call('entity.add', {'id': 'unrelated', 'kind': 'box', 'position': [8, 0, 0]})
    unrelated = copy.deepcopy(studio.store.source['entities'][0])
    request = {'producer': 'procedural', 'producer_args': {'recipe': 'room', 'prefix': 'public'},
               'authoring': {'request_id': 'public-real-recipe'}}
    first = studio.call('authoring.produce', request)
    state = first['authoring']
    assert first['status'] == 'waiting_host' and state['stage'] == 'public:blockout'
    assert state['status'] == 'needs_observation' and not state['can_advance']
    assert state['producer']['executed_chunk_id'] == 'public:blockout'
    assert state['spatial_relations'][0]['id'] == 'public-door-table'
    assert state['spatial_report']['status'] == 'pass'
    assert state['owned_light_ids'] == ['public-lamp-light']
    source = studio.store.snapshot()
    for identity in ('public-wall-front', 'public-table-top', 'public-curtain'):
        entity = next(row for row in source['entities'] if row['id'] == identity)
        path = studio.store.project_dir / entity['geometry']['path']
        assert path.is_file() and path.stat().st_size > 100
    assert next(row for row in source['entities'] if row['id'] == 'public-wall-front')['geometry']['pixel_bake'] is False
    assert next(row for row in source['entities'] if row['id'] == 'unrelated') == unrelated
    revision, checkpoint = state['base_revision'], state['checkpoint_id']
    replay = studio.call('authoring.produce', request)
    assert replay['session_id'] == state['session_id'] and replay['checkpoint_id'] == checkpoint
    assert studio.store.source['revision'] == revision
    assert studio.call('authoring.inspect', {'session_id': state['session_id']})['status'] == 'FAIL'

    paused = studio.call('authoring.pause', _request(state, 'public-pause', reason='Retain this first editable boundary'))
    resumed = studio.call('authoring.resume', {'session_id': state['session_id']})
    assert paused['status'] == resumed['authoring']['status'] == 'paused'
    assert resumed['status'] == 'waiting_host' and resumed['paused']
    assert resumed['checkpoint_id'] == checkpoint and studio.store.source['revision'] == revision
    state = studio.call('authoring.continue', _request(paused, 'public-continue'))
    assert state['status'] == 'needs_observation' and not state['can_advance']
    state = _review_intermediate(studio, state, 'public-blockout')
    structure = studio.call('authoring.resume', {'session_id': state['session_id']})
    assert structure['stage'] == 'public:structure'
    assert structure['authoring']['producer']['executed_chunk_id'] == 'public:structure'
    assert structure['status'] == 'waiting_host' and not structure['producer_complete']
    again = studio.call('authoring.resume', {'session_id': state['session_id']})
    assert again['checkpoint_id'] == structure['checkpoint_id']
    assert again['authoring']['base_revision'] == revision + 1


def test_procedural_task_uses_native_views_and_verified_inspector_then_waits_for_final_review(studio):
    intent = 'Construct one editable room, retain the door clearance and wait for final visual review'
    task = studio.call('task.create', {'intent': intent, 'profile': 'procedural',
        'args': {'recipe': 'room', 'prefix': 'taskroom'},
        'goal': {'required_parts': ['taskroom-floor', 'taskroom-door-leaf', 'taskroom-table-top'],
                 'observation_settings': {'width': 64, 'height': 64, 'spp': 2, 'batch_spp': 2, 'denoise': False}}})
    contract = copy.deepcopy(task['production_contract'])
    goal = copy.deepcopy(studio.store.source['workflow']['goal'])
    assert goal['profile'] == 'procedural_asset'
    assert goal['intent'] == intent and goal['verify_exported_artifacts']
    assert any(row['kind'] == 'views' for row in studio.store.source['workflow']['criteria'])
    build = next(row for row in contract['gates'] if row['id'] == 'build')
    assert build['work'][0]['operation'] == 'authoring.produce'
    assert build['work'][0]['args'] == {'producer': 'procedural', 'producer_args': {'recipe': 'room', 'prefix': 'taskroom'}}
    assert next(row for row in build['checks'] if row['id'] == 'session.actual')['operation'] == 'authoring.inspect'
    assert any(row['operation'] == 'workflow.check' for row in contract['final_checks'])
    assert {row['operation'] for row in contract['final_checks']} >= {
        'authoring.inspect', 'production.inspect_review', 'production.inspect_export', 'production.inspect_portable'}

    running = studio.call('task.run', {'task_id': task['id'], 'workers': 1})
    assert running['status'] == 'waiting_host', running
    state = _pending_session(studio, task)
    assert state['stage'] == 'taskroom:blockout'
    views = ProjectWorkflow(studio.store).views()
    assert len(views) == 7 and {row['id'] for row in views} == {
        'front', 'back', 'left', 'right', 'top', 'bottom', 'three_quarter'}
    controller = TaskContinuation(studio)
    _, capture, _ = controller._capture(task['id'])
    assert capture['authoring']['session_id'] == state['session_id']
    assert {'authoring.inspect', 'authoring.pause', 'authoring.continue'} <= AUTHORING_ACTIONS
    assert 'authoring.inspect' in AUTHORING_QUERIES
    for operation in ('authoring.pause', 'authoring.continue', 'authoring.inspect'):
        with pytest.raises(ValueError, match='foreign authoring session'):
            controller._owned_action({'operation': operation, 'arguments': {'session_id': 'f' * 32}}, task['id'], capture)

    # Two actual intermediate frames authorize exactly the two remaining
    # recipe chunks. The seven final frames do not create host reviews.
    for index in range(2):
        state = _review_intermediate(studio, state, 'task-stage-' + str(index))
        running = studio.call('task.run', {'task_id': task['id'], 'workers': 1})
        if index == 0:
            assert running['status'] == 'waiting_host', running.get('verification_summary', running)
            state = _pending_session(studio, task)
            assert state['stage'] == 'taskroom:structure'
        else:
            assert running['status'] == 'needs_repair', running.get('verification_summary', running)
    loop = _loop(studio, task)
    assert loop['contract'] == contract
    assert loop['gates']['build']['status'] == 'accepted', loop.get('failure')
    assert loop['gates']['observe']['status'] == 'accepted', loop.get('failure')
    assert loop['current_gate'] == 'visual_review' and loop['pending'] is None
    review_request = studio.call('production.review_request')
    assert len(review_request['views']) == 7 and not review_request['missing_view_ids']
    review_check = studio.call('production.inspect_review')
    assert review_check['reviewer_count'] == 0
    assert any(row['kind'] == 'missing_visual_reviewers' for row in review_check['blockers'])
    assert loop['status'] != 'completed'
    current = studio.call('authoring.read', {'session_id': state['session_id']})
    assert current['producer_complete'] and current['goal_status'] == 'not_assessed'
    inspection = studio.call('authoring.inspect', {'session_id': state['session_id']})
    assert inspection['status'] == 'PASS' and inspection['blocker_count'] == 0
    assert inspection['producer_complete'] and inspection['current']['matches_checkpoint']
    assert inspection['spatial_report']['status'] == 'pass'
    assert inspection['goal_status'] == 'not_assessed'
    assert studio.store.source['workflow']['goal'] == goal
    # The public envelope must retain a stop even after the producer is done.
    paused = studio.call('authoring.pause', _request(current, 'completed-pause'))
    envelope = studio.call('authoring.resume', {'session_id': current['session_id']})
    assert envelope['status'] == 'waiting_host' and envelope['paused'] and envelope['producer_complete']
    assert studio.call('authoring.inspect', {'session_id': current['session_id']})['status'] == 'FAIL'
    studio.call('authoring.continue', _request(paused, 'completed-continue'))
    studio.call('entity.update', {'id': 'taskroom-table-top', 'patch': {'name': 'External source edit'}})
    stale = studio.call('authoring.inspect', {'session_id': current['session_id']})
    assert stale['status'] == 'FAIL' and not stale['current']['matches_checkpoint']


def test_public_contract_schemas_cover_new_routes_and_preserve_portrait_entry():
    definitions = {row['name']: row for row in tool_definitions()}
    schemas = {key: row['inputSchema'] for key, row in definitions.items()}
    assert {'manual', 'portrait', 'procedural'} == set(schemas['authoring_create']['properties']['producer']['enum'])
    for name in ('authoring_pause', 'authoring_continue'):
        assert {'session_id', 'base_revision', 'expected_checkpoint', 'action_id'} <= set(schemas[name]['required'])
        assert not definitions[name]['annotations']['readOnlyHint']
    assert schemas['authoring_inspect']['required'] == ['session_id']
    assert definitions['authoring_inspect']['annotations']['readOnlyHint']
    assert schemas['authoring_resume']['required'] == ['session_id']
    assert 'procedural' in schemas['production_inspect_project']['properties']['profile']['enum']
    requests = {
        'authoring_produce': {'producer': 'procedural', 'producer_args': {'recipe': 'room', 'prefix': 'schema'}},
        'authoring_create': {'producer': 'procedural', 'producer_args': {'recipe': 'room'}, 'base_revision': 0, 'action_id': 'create'},
        'authoring_inspect': {'session_id': 'a' * 32},
        'authoring_resume': {'session_id': 'a' * 32},
        'production_inspect_project': {'profile': 'procedural'},
        'task_create': {'intent': 'Make an editable room', 'profile': 'procedural', 'args': {'recipe': 'room'}},
    }
    for operation, arguments in requests.items():
        jsonschema.Draft202012Validator.check_schema(schemas[operation])
        jsonschema.Draft202012Validator(schemas[operation]).validate(arguments)
    jsonschema.Draft202012Validator(schemas['authoring_produce']).validate(
        {'images': [{'path': 'reference.png'}], 'entity_id': 'portrait', 'provider': 'portrait'})
    for name in ('authoring_pause', 'authoring_continue'):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.Draft202012Validator(schemas[name]).validate({'session_id': 'a' * 32})


@pytest.mark.parametrize('arguments', [
    {'producer': 'procedural', 'producer_args': {'recipe': 'room'}, 'images': []},
    {'producer_args': {'recipe': 'room'}},
    {'producer': 'portrait', 'provider': 'object', 'images': []},
    {'producer': 'procedural', 'producer_args': {'recipe': 'unknown'}},
])
def test_production_rejects_ambiguous_provider_requests_without_scene_changes(studio, arguments):
    before = studio.store.snapshot()
    with pytest.raises(ValueError):
        studio.call('authoring.produce', arguments)
    assert studio.store.snapshot() == before
