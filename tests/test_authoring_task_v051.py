"""Task/VerificationLoop integration with a finite staged fixture and native pixels.

These tests exercise the real production bridge, source ownership and unchanged
final predicates. The fixture does not assert portrait or visual acceptance.
"""
import copy
import json
from pathlib import Path

from PIL import Image
import pytest

from imaginery.service import StudioService
from imaginery.store import ProjectStore, digest
from imaginery.task_continuation import TaskContinuation
from test_authoring_session_v051 import TinyStagedFixture, observe, request, review


@pytest.fixture
def staged_task(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    provider = TinyStagedFixture()
    monkeypatch.setattr('imaginery.authoring_session._provider', lambda: provider)
    from imaginery import reconstruction_images
    monkeypatch.setattr(reconstruction_images, 'select_image_provider', lambda args, root: 'portrait', raising=False)
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    service.call('entity.add', {'id': 'protected', 'kind': 'box', 'position': [3, 0, 0]})
    path = tmp_path / 'declared-fixture-input.png'
    Image.new('RGB', (8, 8), '#8090a0').save(path)
    try:
        yield service, provider, path
    finally:
        service.manager.close()


def create_task(service, image_path, *, expected_position=(0, 0, .125)):
    intent = 'Retain and edit one intermediate cube, then verify the original final position and untouched neighbour'
    requirements = [{'id': 'R_SHAPE', 'text': intent, 'source_ref': 'user:bounded-authoring-task-test'}]
    local = {'id': 'source.editable', 'operation': 'scene.read', 'args': {'scope': 'entities'},
             'reads': ['entities.subject', 'entities.protected'], 'requirement_ids': ['R_SHAPE'],
             'assertions': [{'path': 'entities.subject.kind', 'equals': 'mesh'},
                            {'path': 'entities.protected.position', 'equals': [3, 0, 0]}]}
    final = {**copy.deepcopy(local), 'id': 'final.original_position',
             'assertions': copy.deepcopy(local['assertions']) + [
                 {'path': 'entities.subject.position', 'equals': list(expected_position)}]}
    plan = {'intent': intent, 'source_goal_ref': 'user:bounded-authoring-task-test',
            'requirements': requirements,
            'gates': [{'id': 'author', 'requirement_ids': ['R_SHAPE'], 'reads': [],
                       'effects': ['entities.subject'],
                       'work': [{'operation': 'authoring.produce', 'args': {'entity_id': 'subject',
                           'images': [{'id': 'fixture', 'path': str(image_path)}], 'provider': 'portrait'}}],
                       'checks': [local]}], 'final_checks': [final]}
    return service.call('task.create', {'intent': intent, 'verification_plan': plan,
        'goal': {'required_parts': ['subject', 'protected']}})


def current_session(service, task):
    loop = service.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})
    pending = loop['pending']
    assert pending['spec']['operation'] == 'authoring.produce'
    assert pending['poll']['operation'] == 'authoring.resume'
    return service.call('authoring.read', pending['poll']['args']), loop


def test_owned_task_pauses_observes_edits_and_resumes_one_shared_scene(staged_task):
    service, provider, image_path = staged_task
    task = create_task(service, image_path)
    goal = copy.deepcopy(service.store.source['workflow']['goal'])
    criteria = copy.deepcopy(service.store.source['workflow']['criteria'])
    original = copy.deepcopy(task['production_contract'])
    started = service.call('task.run', {'task_id': task['id'], 'workers': 1})
    assert started['status'] == 'waiting_host'
    current, loop = current_session(service, task)
    assert current['stage'] == 'fit' and current['has_geometry'] and not current['can_advance']
    assert len(provider.calls) == 1
    session_id, checkpoint = current['session_id'], current['checkpoint_id']
    revision = service.store.source['revision']
    waiting = service.call('task.run', {'task_id': task['id'], 'workers': 1})
    assert waiting['status'] == 'waiting_host'
    polled, _ = current_session(service, task)
    assert polled['session_id'] == session_id and polled['checkpoint_id'] == checkpoint
    assert len(provider.calls) == 1 and service.store.source['revision'] == revision

    controller = TaskContinuation(service)
    identity_before, capture, _ = controller._capture(task['id'])
    assert capture['authoring']['session_id'] == session_id
    assert capture['authoring']['current']['entities'][0]['id'] == 'subject'
    assert 'source' not in capture['authoring']['current']
    with pytest.raises(ValueError, match='foreign authoring session'):
        controller._owned_action({'operation': 'authoring.edit', 'arguments': {
            'session_id': 'f' * 32, 'base_revision': revision, 'expected_checkpoint': checkpoint,
            'action_id': 'foreign', 'patches': []}}, task['id'], capture)
    observed = observe(service, current)
    identity_observed, observed_capture, _ = controller._capture(task['id'])
    assert identity_observed != identity_before
    assert service.store.source['revision'] == revision
    handle = observed_capture['authoring']['observations'][0]['read_operation']
    operation, arguments = controller._owned_action(handle, task['id'], observed_capture)
    pixels = controller._dispatch_owned_action(operation, arguments, task['id'], observed_capture)
    assert pixels['sha256'] == observed['observation']['image_sha256']

    approved = review(service, observed)
    service.call('workflow.check', {'observe': False})
    assert len(provider.calls) == 1
    assert service.call('authoring.read', {'session_id': session_id})['checkpoint_id'] == checkpoint
    provider.fail = True
    failed_task = service.call('task.run', {'task_id': task['id'], 'workers': 1})
    assert failed_task['status'] == 'waiting_host'
    failed, _ = current_session(service, task)
    assert failed['last_error'] and failed['checkpoint_id'] == checkpoint
    assert len(provider.calls) == 2
    # A fresh decision on the same source authorizes a new attempt; ordinary
    # polling of a failed grant must not replay the producer.
    service.call('task.run', {'task_id': task['id'], 'workers': 1})
    assert len(provider.calls) == 2
    review(service, failed, 'fresh-decision-same-checkpoint')
    service.call('task.run', {'task_id': task['id'], 'workers': 1})
    failed, _ = current_session(service, task)
    assert failed['checkpoint_id'] == checkpoint and len(provider.calls) == 3
    edited = service.call('authoring.edit', request(failed, 'owned-position-edit',
        patches=[{'target': 'entity:subject', 'patch': {'position': [0, 0, .125]}}]))
    approved_edit = review(service, observe(service, edited, 'edited-observation'), 'edited-review')
    provider.fail = False
    completed = service.call('task.run', {'task_id': task['id'], 'workers': 1})
    assert completed['status'] == 'completed', completed.get('verification_summary', completed)
    assert len(provider.calls) == 4
    retained = service.call('authoring.read', {'session_id': session_id})
    assert retained['producer_complete'] and retained['producer']['measurements']['position_consumed'] == [0, 0, .125]
    assert retained['goal_status'] == 'not_assessed'
    final_loop = service.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})
    assert final_loop['status'] == 'completed'
    assert final_loop['contract'] == original
    assert service.store.source['workflow']['goal'] == goal
    assert service.store.source['workflow']['criteria'] == criteria


def test_backend_completion_does_not_replace_original_final_predicate(staged_task):
    service, provider, image_path = staged_task
    task = create_task(service, image_path, expected_position=(0, 0, .5))
    original = copy.deepcopy(task['production_contract'])
    service.call('task.run', {'task_id': task['id'], 'workers': 1})
    current, _ = current_session(service, task)
    edited = service.call('authoring.edit', request(current, 'position-under-original-target',
        patches=[{'target': 'entity:subject', 'patch': {'position': [0, 0, .125]}}]))
    review(service, observe(service, edited), 'fixture-review')
    result = service.call('task.run', {'task_id': task['id'], 'workers': 1})
    assert result['status'] != 'completed'
    loop = service.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})
    assert loop['status'] == 'needs_repair' and loop['contract'] == original
    retained = service.call('authoring.read', {'session_id': current['session_id']})
    assert retained['producer_complete']
    service.call('entity.update', {'id': 'subject', 'patch': {'position': [0, 0, .2]}})
    revision = service.store.source['revision']
    replay = service.call('authoring.resume', {'session_id': current['session_id']})
    assert replay['status'] == 'waiting_host'
    assert replay['authoring']['status'] == 'requires_adoption'
    assert service.store.source['revision'] == revision


CONTEXT_ADAPTER = '''import json,sys
from pathlib import Path
request=json.load(sys.stdin)
response={"protocol":request["protocol"],"request_id":request["request_id"]}
if request["kind"]=="describe":
    response["capabilities"]=["task.propose"]
else:
    context=request["context"]
    Path(sys.argv[1]).write_text(json.dumps({"authoring":context["authoring"],
        "final_visual_review_present":"visual_review" in context,
        "allowed_actions":request["allowed_actions"]}))
    response["actions"]=[]
print(json.dumps(response))
'''


def test_configured_host_receives_pending_authoring_when_final_review_is_unavailable(staged_task, tmp_path):
    from test_wiring_control_v051 import configure_host
    service, provider, image_path = staged_task
    # No visible scene exists yet, so the original required front observation
    # cannot be constructed. The failed first fit must still reach the host.
    service.call('entity.update', {'id': 'protected', 'patch': {'visible': False}})
    provider.fail = True
    intent = 'Complete the intermediate geometry and retain the original final front-view review'
    visual = {'id': 'front_surface', 'text': 'Review the original requested front surface',
              'view_ids': ['front'], 'source_ref': 'fixture:original-front-view'}
    check = {'id': 'visual.actual', 'operation': 'production.inspect_review', 'args': {},
             'reads': ['$source'], 'requirement_ids': ['R_VISUAL'],
             'assertions': [{'path': 'blocker_count', 'equals': 0}]}
    plan = {'intent': intent, 'source_goal_ref': 'fixture:pending-before-final-review',
            'requirements': [{'id': 'R_VISUAL', 'text': intent, 'source_ref': 'fixture:original-front-view'}],
            'gates': [{'id': 'author', 'requirement_ids': ['R_VISUAL'], 'reads': [],
                       'effects': ['entities.subject'],
                       'work': [{'operation': 'authoring.produce', 'args': {'entity_id': 'subject',
                           'images': [{'id': 'fixture', 'path': str(image_path)}], 'provider': 'portrait'}}],
                       'checks': [check]}],
            'final_checks': [{**copy.deepcopy(check), 'id': 'final.visual'}]}
    task = service.call('task.create', {'intent': intent, 'verification_plan': plan,
        'goal': {'profile': 'reference_asset', 'visual_requirements': [visual]}})
    original = copy.deepcopy(task['production_contract'])
    with pytest.raises(ValueError, match='no required native observation view'):
        service.call('production.review_context')
    receipt = tmp_path / 'received-authoring-context.json'
    configure_host(service, tmp_path, turns=1, code=CONTEXT_ADAPTER, extra_args=(str(receipt),))
    result = service.call('task.run', {'task_id': task['id'], 'workers': 1})
    assert result['status'] == 'waiting_host'
    assert result['continuation']['status'] == 'requires_implementation'
    received = json.loads(receipt.read_text())
    assert received['authoring']['stage'] == 'observations'
    assert not received['authoring']['has_geometry']
    assert received['authoring']['last_error']['type'] == 'ValueError'
    assert received['final_visual_review_present'] is False
    assert 'authoring.read' in received['allowed_actions'] and 'authoring.advance' in received['allowed_actions']
    assert len(provider.calls) == 1
    loop = service.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})
    assert loop['status'] == 'incomplete' and loop['contract'] == original
    assert service.store.source['workflow']['goal']['visual_requirements'] == [visual]
