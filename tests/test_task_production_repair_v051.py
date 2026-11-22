"""A completed producer remains the task's owner during original final repair.

The staged fixture only exercises checkpoint/control behavior. Its native frame
is an intermediate observation; no product appearance acceptance is supplied.
"""
import copy
import json
from pathlib import Path

import pytest

from imaginery.provenance import file_sha256
from imaginery.task_continuation import TaskContinuation
from test_authoring_task_v051 import staged_task, create_task, current_session
from test_authoring_session_v051 import observe, review


def completed_producer_with_final_failure(service, image_path):
    task = create_task(service, image_path, expected_position=(0, 0, .5))
    service.call('task.run', {'task_id': task['id'], 'workers': 1})
    state, _ = current_session(service, task)
    review(service, observe(service, state), 'control-path-intermediate-only')
    result = service.call('task.run', {'task_id': task['id'], 'workers': 1})
    assert result['status'] == 'needs_repair'
    loop = service.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})
    assert loop['pending'] is None
    current = service.call('authoring.read', {'session_id': state['session_id']})
    assert current['producer_complete']
    return task, current, loop


def owned_dispatch(controller, task, operation, arguments):
    _, capture, _ = controller._capture(task['id'])
    operation, arguments = controller._owned_action({'operation': operation, 'arguments': arguments}, task['id'], capture)
    return controller._dispatch_owned_action(operation, arguments, task['id'], capture)


def test_final_repair_retains_owner_and_rechecks_same_producer_without_regeneration(staged_task):
    service, provider, image_path = staged_task
    task, current, failed = completed_producer_with_final_failure(service, image_path)
    contract = copy.deepcopy(failed['contract'])
    goal = copy.deepcopy(service.store.source['workflow']['goal'])
    calls = len(provider.calls)
    mesh_path = service.store.resolve(service.store.entity('subject')['geometry']['path'])
    mesh_sha = file_sha256(mesh_path)
    controller = TaskContinuation(service)
    _, capture, _ = controller._capture(task['id'])
    assert capture['authoring']['session_id'] == current['session_id']
    assert capture['authoring_ownership']['gate_id'] == 'author'
    assert capture['authoring_ownership']['loop_id'] == task['verification_loop']['loop_id']
    original_args = copy.deepcopy(failed['effective_work']['author'][0]['args'])

    diagnosis = owned_dispatch(controller, task, 'diagnosis.create', {'observations': [
        {'id': 'subject-position', 'entity_id': 'subject', 'local_point': [0, 0, 0],
         'expected_world': [0, 0, .5], 'tolerance_m': .000001},
        {'id': 'heldout', 'entity_id': 'protected', 'local_point': [0, 0, 0],
         'expected_world': [3, 0, 0], 'tolerance_m': .000001}]})
    trial = owned_dispatch(controller, task, 'diagnosis.probe', {'diagnosis_id': diagnosis['id'],
        'patch': {'entity_id': 'subject', 'field': 'position', 'value': [0, 0, .5]}})
    result = owned_dispatch(controller, task, 'diagnosis.repair', {
        'diagnosis_id': diagnosis['id'], 'trial_id': trial['id'], 'apply': True})
    assert result['applied'] is True
    assert result['verification_resume']['status'] == 'ready'
    reopened = service.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})
    assert reopened['contract'] == contract
    assert reopened['effective_work']['author'][0]['args'] == original_args
    assert len(reopened['effective_work']['author'][0]['dependencies']) >= 5
    assert file_sha256(mesh_path) == mesh_sha
    done = service.call('task.run', {'task_id': task['id'], 'workers': 1})
    assert done['status'] == 'completed', done.get('verification_summary', done)
    assert len(provider.calls) == calls
    assert service.store.source['workflow']['goal'] == goal
    assert service.store.entity('subject')['position'] == [0, 0, .5]
    assert file_sha256(mesh_path) == mesh_sha
    retained = service.call('authoring.read', {'session_id': current['session_id']})
    assert retained['producer_complete'] and retained['goal_status'] == 'not_assessed'
    _, after, _ = controller._capture(task['id'])
    assert after['authoring']['session_id'] == current['session_id']

    # A changed supporting measurement invalidates final success, even when
    # the source still contains the repaired value.
    output = Path(result['actual_receipt']['run_path']) / 'output.json'
    output.write_bytes(output.read_bytes() + b' ')
    stale = service.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})
    assert stale['status'] == 'needs_repair' and stale['current_blockers']


def test_final_owner_cannot_be_replaced_by_a_foreign_session_or_changed_receipt(staged_task):
    service, _, image_path = staged_task
    task, current, _ = completed_producer_with_final_failure(service, image_path)
    controller = TaskContinuation(service)
    _, capture, _ = controller._capture(task['id'])
    with pytest.raises(ValueError, match='foreign authoring session'):
        controller._owned_action({'operation': 'authoring.inspect', 'arguments': {'session_id': 'f' * 32}}, task['id'], capture)
    path = Path(capture['authoring_ownership']['receipt_path'])
    payload = json.loads(path.read_text())
    payload['result']['session_id'] = 'f' * 32
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match='evidence changed'):
        controller._capture(task['id'])
    assert service.call('authoring.read', {'session_id': current['session_id']})['producer_complete']
