"""A rejected envelope is recoverable; an unknown executed effect is not."""
import copy
import json
from pathlib import Path
import sys

import pytest

from imaginery.authoring_requests import AuthoringRequestRejected, validate_edit_request
from imaginery.provenance import file_sha256
from imaginery.service import tool_definitions
from imaginery.store import digest
from imaginery.task_continuation import TaskContinuation
from test_authoring_task_v051 import staged_task, create_task, current_session


ADAPTER = '''import copy,json,sys
from pathlib import Path
request=json.load(sys.stdin)
response={"protocol":request["protocol"],"request_id":request["request_id"]}
if request["kind"]=="describe":response["capabilities"]=["task.propose"]
else:
    command=json.loads((Path(sys.argv[1])/"command.json").read_text())
    action=copy.deepcopy(command["action"])
    owned=request["context"]["authoring"]
    args=action.setdefault("arguments",{})
    args.update(session_id=owned["session_id"],base_revision=owned["base_revision"],
        expected_checkpoint=owned["checkpoint_id"],action_id=command["action_id"])
    response["actions"]=[action]
print(json.dumps(response))
'''


def setup_owned(staged_task, tmp_path):
    service, provider, image = staged_task
    task = create_task(service, image)
    assert service.call('task.run', {'task_id': task['id'], 'workers': 1})['status'] == 'waiting_host'
    current, _ = current_session(service, task)
    script = tmp_path / 'configured-host.py'
    script.write_text(ADAPTER)
    queue = tmp_path / 'commands'
    queue.mkdir()
    service.call('task.configure_host', {'profile': 'owner_configured_local_process',
        'argv': [sys.executable, str(script), str(queue)], 'adapter_id': 'actual-rejection-host',
        'timeout_seconds': 10, 'max_context_bytes': 1000000, 'auto_continue': False})
    return service, task, current, queue


def propose(service, task, queue, *, malformed=True, action_id='rejected-action'):
    patch = ({'target': 'entity', 'id': 'subject', 'patch': {'position': [0, 0, .5]}} if malformed else
             {'target': 'entity:subject', 'patch': {'position': [0, 0, .5]}})
    (queue / 'command.json').write_text(json.dumps({'action_id': action_id,
        'action': {'operation': 'authoring.edit', 'arguments': {'patches': [patch]}}}))
    return service.call('task.continue', {'task_id': task['id'], 'new_budget': True,
                                        'max_turns': 1, 'max_elapsed_seconds': 120})


def legacy_failure(staged_task, tmp_path, monkeypatch):
    service, task, current, queue = setup_owned(staged_task, tmp_path)
    # Reproduce the old dispatch ordering through the actual host and actual
    # authoring rejection. No success/receipt or source mutation is fabricated.
    with monkeypatch.context() as local:
        local.setattr('imaginery.task_continuation.validate_edit_request', lambda request: None)
        failed = propose(service, task, queue)
    assert failed['status'] == 'requires_reconciliation'
    assert failed['turns'][-1]['status'] == 'failed'
    assert failed['turns'][-1]['error'] == 'Authoring patch needs one target and object patch'
    active = failed['active_action']
    request = {'task_id': task['id'], 'run_id': failed['id'],
               'request_id': active['request_id'], 'arguments_sha256': active['arguments_sha256']}
    return service, task, current, queue, failed, request


def test_actual_host_rejects_shape_before_dispatch_and_next_proposal_continues(staged_task, tmp_path):
    service, task, current, queue = setup_owned(staged_task, tmp_path)
    source = service.store.snapshot()
    geometry = service.store.resolve(service.store.entity('subject')['geometry']['path'])
    geometry_sha = file_sha256(geometry)
    rejected = propose(service, task, queue)
    assert rejected['status'] == 'requires_inquiry' and 'active_action' not in rejected
    turn = rejected['turns'][-1]
    assert turn['status'] == 'rejected'
    result = turn['execution_results'][-1]['result']
    assert result['status'] == 'rejected' and not result['dispatched'] and not result['source_changed']
    receipt = turn['execution_results'][-1]['rejection_receipt']
    assert file_sha256(receipt['path']) == receipt['sha256']
    assert json.loads(Path(receipt['path']).read_text()) == result
    assert service.store.snapshot() == source and file_sha256(geometry) == geometry_sha
    state = service.call('authoring.read', {'session_id': current['session_id']})
    assert state['checkpoint_id'] == current['checkpoint_id']
    accepted = propose(service, task, queue, malformed=False, action_id='corrected-action')
    assert accepted['id'] != rejected['id'] and 'active_action' not in accepted
    assert service.store.entity('subject')['position'] == [0, 0, .5]
    assert service.store.source['revision'] == source['revision'] + 1
    assert file_sha256(geometry) == geometry_sha
    assert service.store.source['workflow']['goal'] == source['workflow']['goal']


@pytest.mark.parametrize('arguments', [
    {'patches': []},
    {'patches': [{'target': 'entity:subject', 'patch': {'position': [0, 0, .5]}}],
     'protect_fields': ['/camera']},
    {'patches': [{'target': 'entity:subject', 'patch': {'position': [0, 0, .5]}}],
     'observation': {'session_id': 'foreign-session'}},
    {'patches': [{'target': 'entity:subject', 'patch': {'position': [0, 0, .5]}}],
     'observation': {'settings': []}},
    {'patches': [{'target': 'entity:subject', 'patch': {'position': [0, 0, .5]}}],
     'observation': {'camera': []}},
])
def test_actual_host_checks_step_envelope_before_active_action(staged_task, tmp_path, arguments):
    service, task, current, queue = setup_owned(staged_task, tmp_path)
    source = service.store.snapshot()
    (queue / 'command.json').write_text(json.dumps({'action_id': 'invalid-step-envelope',
        'action': {'operation': 'authoring.step', 'arguments': arguments}}))
    rejected = service.call('task.continue', {'task_id': task['id'], 'new_budget': True,
                                             'max_turns': 1, 'max_elapsed_seconds': 120})
    assert rejected['status'] == 'requires_inquiry' and 'active_action' not in rejected
    result = rejected['turns'][-1]['execution_results'][-1]['result']
    assert result['code'] == 'step_envelope' and result['dispatched'] is False
    assert service.store.snapshot() == source
    assert not list((service.store.project_dir / 'history' / 'authoring' / current['session_id'] / 'steps').glob('*.json'))
    corrected = propose(service, task, queue, malformed=False, action_id='after-rejected-step')
    assert corrected['id'] != rejected['id'] and 'active_action' not in corrected
    assert service.store.source['revision'] == source['revision'] + 1


def test_public_exact_reconciliation_preserves_old_turn_and_replays_nothing(staged_task, tmp_path, monkeypatch):
    service, task, current, queue, failed, request = legacy_failure(staged_task, tmp_path, monkeypatch)
    source = service.store.snapshot()
    path = TaskContinuation(service)._run_path(failed['id'])
    original_bytes = path.read_bytes()
    original_turns = copy.deepcopy(failed['turns'])
    result = service.call('task.reconcile_continuation', request)
    assert result['status'] == 'reconciled' and result['outcome'] == 'rejected_before_source_mutation'
    assert not result['replayed'] and not result['source_changed']
    receipt = json.loads(Path(result['receipt_path']).read_text())
    assert all(receipt['proof'].values())
    retained = next(row for row in receipt['evidence'] if row['original_path'] == str(path.resolve()))
    assert Path(retained['retained_path']).read_bytes() == original_bytes
    after = json.loads(path.read_text())
    assert after['turns'] == original_turns and 'active_action' not in after
    assert after['closed_actions'][0]['action'] == failed['active_action']
    assert service.store.snapshot() == source
    assert service.call('authoring.read', {'session_id': current['session_id']})['checkpoint_id'] == current['checkpoint_id']
    again = service.call('task.reconcile_continuation', request)
    assert again['idempotent'] and again['receipt_sha256'] == result['receipt_sha256']
    corrected = propose(service, task, queue, malformed=False, action_id='corrected-after-reconciliation')
    assert corrected['id'] != failed['id'] and service.store.entity('subject')['position'] == [0, 0, .5]
    assert service.store.source['revision'] == source['revision'] + 1


@pytest.mark.parametrize('tamper', ['argument_hash', 'adapter_output', 'origin_receipt', 'source', 'pending', 'response', 'running_turn'])
def test_reconciliation_refuses_changed_or_incomplete_authoritative_evidence(staged_task, tmp_path, monkeypatch, tamper):
    service, task, current, queue, failed, request = legacy_failure(staged_task, tmp_path, monkeypatch)
    controller = TaskContinuation(service)
    run_path = controller._run_path(failed['id'])
    state_path = service.store.project_dir / 'history' / 'authoring' / current['session_id'] / 'session.json'
    if tamper == 'argument_hash':
        request['arguments_sha256'] = 'f' * 64
    elif tamper == 'adapter_output':
        path = Path(failed['turns'][-1]['adapter_receipt']['output_path'])
        path.write_bytes(path.read_bytes() + b' ')
    elif tamper == 'origin_receipt':
        message = json.loads(Path(failed['turns'][-1]['adapter_receipt']['input_path']).read_text())
        path = Path(message['context']['authoring_ownership']['receipt_path'])
        value = json.loads(path.read_text());value['result']['session_id'] = 'f' * 32
        path.write_text(json.dumps(value))
    elif tamper == 'source':
        service.call('authoring.edit', {'session_id': current['session_id'], 'base_revision': current['base_revision'],
            'expected_checkpoint': current['checkpoint_id'], 'action_id': 'separate-legitimate-edit',
            'patches': [{'target': 'entity:subject', 'patch': {'position': [0, 0, .25]}}]})
    elif tamper == 'pending':
        state = json.loads(state_path.read_text())
        state['pending'] = {'phase': 'prepared', 'action_id': 'unknown-owned-commit'}
        state_path.write_text(json.dumps(state))
    elif tamper == 'response':
        (state_path.parent / 'action-rejected-action.json').write_text(json.dumps({'unindexed_response': True}))
    elif tamper == 'running_turn':
        record = json.loads(run_path.read_text());record['turns'][-1]['status'] = 'running'
        run_path.write_text(json.dumps(record))
    source_before = service.store.snapshot()
    run_before = run_path.read_bytes()
    with pytest.raises(ValueError):
        service.call('task.reconcile_continuation', request)
    assert run_path.read_bytes() == run_before
    assert service.store.snapshot() == source_before
    assert json.loads(run_path.read_text()).get('active_action')
    assert not (controller.folder / 'reconciliations' / digest(request) / 'receipt.json').exists()


def test_reconciliation_receipt_survives_ack_interruption_without_replaying_edit(staged_task, tmp_path, monkeypatch):
    service, task, current, queue, failed, request = legacy_failure(staged_task, tmp_path, monkeypatch)
    source = service.store.snapshot()
    original = TaskContinuation._append_event
    def interrupted(self, task_id, kind, payload, **kwargs):
        if kind == 'acknowledged_rejected_authoring_action':
            raise RuntimeError('Interruption after immutable reconciliation receipt')
        return original(self, task_id, kind, payload, **kwargs)
    with monkeypatch.context() as local:
        local.setattr(TaskContinuation, '_append_event', interrupted)
        with pytest.raises(RuntimeError, match='immutable reconciliation receipt'):
            service.call('task.reconcile_continuation', request)
    controller = TaskContinuation(service)
    receipt_path = controller.folder / 'reconciliations' / digest(request) / 'receipt.json'
    assert receipt_path.is_file()
    receipt_sha = file_sha256(receipt_path)
    assert json.loads(controller._run_path(failed['id']).read_text())['active_action']
    result = service.call('task.reconcile_continuation', request)
    assert result['status'] == 'reconciled' and result['receipt_sha256'] == receipt_sha
    assert service.store.snapshot() == source


def test_completed_effect_with_lost_ack_cannot_be_reclassified_as_rejection(staged_task, tmp_path, monkeypatch):
    service, task, current, queue = setup_owned(staged_task, tmp_path)
    original = TaskContinuation._dispatch_owned_action
    def lost_ack(self, operation, arguments, task_id, capture):
        result = original(self, operation, arguments, task_id, capture)
        if operation == 'authoring.edit':
            raise RuntimeError('Lost acknowledgement after actual source commit')
        return result
    with monkeypatch.context() as local:
        local.setattr(TaskContinuation, '_dispatch_owned_action', lost_ack)
        failed = propose(service, task, queue, malformed=False, action_id='committed-with-lost-ack')
    assert failed['active_action'] and service.store.entity('subject')['position'] == [0, 0, .5]
    source = service.store.snapshot()
    active = failed['active_action']
    with pytest.raises(ValueError, match='not structurally rejected'):
        service.call('task.reconcile_continuation', {'task_id': task['id'], 'run_id': failed['id'],
            'request_id': active['request_id'], 'arguments_sha256': active['arguments_sha256']})
    resumed = service.call('task.continue', {'task_id': task['id'], 'new_budget': True})
    assert resumed['status'] == 'requires_reconciliation' and resumed['id'] == failed['id']
    assert service.store.snapshot() == source


def test_structural_preflight_admits_topology_without_reading_a_mesh():
    request = {'session_id': 'not-a-real-session', 'base_revision': 3,
               'expected_checkpoint': 'not-a-real-checkpoint', 'action_id': 'pure-envelope',
               'topology_refinements': [{'entity_id': 'unread-mesh', 'face_indices': [0],
                    'expected_mesh_sha256': 'a' * 64, 'max_surface_error_m': .000002}]}
    assert validate_edit_request(request) is None
    request['uv_edits'] = [{'entity_id': 'unread-mesh'}]
    with pytest.raises(AuthoringRequestRejected, match='Choose one'):
        validate_edit_request(request)
    definitions = {row['name']: row for row in tool_definitions()}
    assert 'task_reconcile_continuation' in definitions
    for operation in ('authoring_edit', 'authoring_step'):
        properties = definitions[operation]['inputSchema']['properties']
        assert 'topology_refinements' in properties
        assert properties['patches']['items']['additionalProperties'] is False
