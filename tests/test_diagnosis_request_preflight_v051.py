"""Reject malformed owned probes before dispatch without replaying unknown work.

The host is an actual configured subprocess. Successful probes still use the
ordinary retained diagnosis and worker; their measurements are control-path
evidence, not an image or product acceptance.
"""
import copy
import json
from pathlib import Path
import sys

import pytest

from imaginery.diagnosis import Diagnosis
from imaginery.diagnosis_requests import DiagnosisRequestRejected, validate_probe_request
from imaginery.provenance import file_sha256
from imaginery.store import digest
from imaginery.task_continuation import TaskContinuation
from test_authoring_task_v051 import staged_task, create_task, current_session


ADAPTER = '''import json,sys
from pathlib import Path
request=json.load(sys.stdin)
response={"protocol":request["protocol"],"request_id":request["request_id"]}
if request["kind"]=="describe":response["capabilities"]=["task.propose"]
else:response["actions"]=json.loads(Path(sys.argv[1]).read_text())["actions"]
print(json.dumps(response))
'''


def propose(service, task, queue, actions):
    queue.write_text(json.dumps({'actions': actions}))
    return service.call('task.continue', {'task_id': task['id'], 'new_budget': True,
                                        'max_turns': 1, 'max_elapsed_seconds': 120})


def setup_diagnosis(staged_task, tmp_path):
    service, _, image = staged_task
    task = create_task(service, image)
    assert service.call('task.run', {'task_id': task['id'], 'workers': 1})['status'] == 'waiting_host'
    state, _ = current_session(service, task)
    script = tmp_path / 'configured-diagnosis-host.py'
    script.write_text(ADAPTER)
    queue = tmp_path / 'probe-command.json'
    service.call('task.configure_host', {'profile': 'owner_configured_local_process',
        'argv': [sys.executable, str(script), str(queue)], 'adapter_id': 'actual-probe-envelope-host',
        'timeout_seconds': 10, 'max_context_bytes': 1000000, 'auto_continue': False})
    created = propose(service, task, queue, [{'operation': 'diagnosis.create', 'arguments': {
        'observations': [{'id': 'subject-position', 'entity_id': 'subject', 'local_point': [0, 0, 0],
            'expected_world': [0, 0, .5], 'tolerance_m': .000001},
            {'id': 'neighbor', 'entity_id': 'protected', 'local_point': [0, 0, 0],
             'expected_world': [3, 0, 0], 'tolerance_m': .000001}]}}])
    assert 'active_action' not in created
    assert created['turns'][-1]['status'] == 'executed'
    identities = TaskContinuation(service)._diagnosis_ids(task['id'])
    assert len(identities) == 1
    identity = identities[0]
    folder = service.store.project_dir / 'history' / 'diagnoses' / identity
    return service, task, state, queue, identity, folder


def valid_patch():
    return {'entity_id': 'subject', 'field': 'position', 'value': [0, 0, .5]}


@pytest.mark.parametrize('malformed, code', [
    ([{'entity_id': 'subject', 'field': 'position', 'value': [0, 0, .5]}], 'patch_object'),
    ({'entity_id': 'subject', 'field': 'position'}, 'patch_fields'),
    ({'entity_id': 'subject', 'field': 'position', 'value': [0, 0, .5], 'expected_pass': True}, 'patch_fields'),
    ({'target': 'entity:subject', 'field': ['position'], 'value': [0, 0, .5]}, 'patch_identity'),
])
def test_actual_host_rejects_probe_then_corrected_same_diagnosis_runs(staged_task, tmp_path, malformed, code):
    service, task, state, queue, identity, folder = setup_diagnosis(staged_task, tmp_path)
    source = service.store.snapshot()
    source_sha = file_sha256(service.store.project_dir / 'project.json')
    record_bytes = (folder / 'record.json').read_bytes()
    contract_bytes = (folder / 'contract.json').read_bytes()
    arguments = {'diagnosis_id': identity, 'patch': malformed}
    rejected = propose(service, task, queue, [{'operation': 'diagnosis.probe', 'arguments': arguments}])
    assert rejected['status'] == 'requires_inquiry' and 'active_action' not in rejected
    turn = rejected['turns'][-1]
    assert turn['status'] == 'rejected'
    result = turn['execution_results'][-1]['result']
    assert result['error_type'] == 'DiagnosisRequestRejected' and result['code'] == code
    assert result['arguments_sha256'] == digest(arguments)
    assert result['dispatched'] is False and result['source_changed'] is False
    receipt = turn['execution_results'][-1]['rejection_receipt']
    assert file_sha256(receipt['path']) == receipt['sha256']
    assert json.loads(Path(receipt['path']).read_text()) == result
    assert (folder / 'record.json').read_bytes() == record_bytes
    assert (folder / 'contract.json').read_bytes() == contract_bytes
    assert not list(folder.glob('*.trial.json'))
    assert file_sha256(service.store.project_dir / 'project.json') == source_sha
    assert service.call('authoring.read', {'session_id': state['session_id']})['checkpoint_id'] == state['checkpoint_id']

    accepted = propose(service, task, queue, [{'operation': 'diagnosis.probe', 'arguments': {
        'diagnosis_id': identity, 'patch': valid_patch()}}])
    assert accepted['id'] != rejected['id'] and 'active_action' not in accepted
    assert accepted['turns'][-1]['status'] == 'executed'
    record = json.loads((folder / 'record.json').read_text())
    assert len(record['trials']) == 1 and record['trials'][0]['passed']
    trial = record['trials'][0]
    assert all(row['passed'] for row in trial['checks'])
    assert trial['measurement']['prediction_or_target_received'] is False
    assert Path(trial['actual_receipt']['run_path']).is_dir()
    assert (folder / 'contract.json').read_bytes() == contract_bytes
    assert service.store.snapshot() == source
    assert file_sha256(service.store.project_dir / 'project.json') == source_sha


def test_rejected_second_probe_keeps_prior_actual_measurement(staged_task, tmp_path):
    service, task, _, queue, identity, folder = setup_diagnosis(staged_task, tmp_path)
    source = service.store.snapshot()
    rejected = propose(service, task, queue, [
        {'operation': 'diagnosis.probe', 'arguments': {'diagnosis_id': identity, 'patch': valid_patch()}},
        {'operation': 'diagnosis.probe', 'arguments': {'diagnosis_id': identity, 'patch': []}},
    ])
    assert rejected['status'] == 'requires_inquiry' and 'active_action' not in rejected
    results = rejected['turns'][-1]['execution_results']
    assert len(results) == 2
    assert results[0]['operation'] == 'diagnosis.probe' and 'rejection_receipt' not in results[0]
    assert results[1]['result']['dispatched'] is False
    record = json.loads((folder / 'record.json').read_text())
    assert len(record['trials']) == 1 and record['trials'][0]['passed']
    retained_trial = folder / (record['trials'][0]['id'] + '.trial.json')
    assert json.loads(retained_trial.read_text()) == record['trials'][0]
    assert service.store.snapshot() == source


@pytest.mark.parametrize('typed_error', [False, True])
def test_dispatched_probe_with_lost_ack_stays_unresolved_and_cannot_replay(staged_task, tmp_path, monkeypatch, typed_error):
    service, task, _, queue, identity, folder = setup_diagnosis(staged_task, tmp_path)
    original = TaskContinuation._dispatch_owned_action

    def lost_ack(self, operation, arguments, task_id, capture):
        result = original(self, operation, arguments, task_id, capture)
        if operation == 'diagnosis.probe':
            if typed_error:
                raise DiagnosisRequestRejected('late_error', 'Failure after actual retained probe', arguments)
            raise RuntimeError('Lost acknowledgement after actual retained probe')
        return result

    with monkeypatch.context() as local:
        local.setattr(TaskContinuation, '_dispatch_owned_action', lost_ack)
        failed = propose(service, task, queue, [{'operation': 'diagnosis.probe', 'arguments': {
            'diagnosis_id': identity, 'patch': valid_patch()}}])
    assert failed['active_action']['operation'] == 'diagnosis.probe'
    assert failed['turns'][-1]['status'] == 'failed'
    record_bytes = (folder / 'record.json').read_bytes()
    record = json.loads(record_bytes)
    assert len(record['trials']) == 1 and record['trials'][0]['passed']
    adapter_count = len(list((service.store.project_dir / 'history' / 'continuation' / 'runs').glob('*/*/receipt.json')))
    resumed = service.call('task.continue', {'task_id': task['id'], 'new_budget': True})
    assert resumed['status'] == 'requires_reconciliation' and resumed['id'] == failed['id']
    assert resumed['active_action'] == failed['active_action']
    assert len(list((service.store.project_dir / 'history' / 'continuation' / 'runs').glob('*/*/receipt.json'))) == adapter_count
    assert (folder / 'record.json').read_bytes() == record_bytes
    active = failed['active_action']
    with pytest.raises(ValueError, match='only a rejected owned authoring.edit'):
        service.call('task.reconcile_continuation', {'task_id': task['id'], 'run_id': failed['id'],
            'request_id': active['request_id'], 'arguments_sha256': active['arguments_sha256']})
    assert (folder / 'record.json').read_bytes() == record_bytes


def test_public_probe_checks_envelope_before_retained_source_read(monkeypatch):
    def forbidden_read(*args, **kwargs):
        raise AssertionError('Malformed request entered retained diagnostic execution')
    monkeypatch.setattr(Diagnosis, '_read', forbidden_read)
    diagnosis = Diagnosis.__new__(Diagnosis)
    with pytest.raises(DiagnosisRequestRejected, match='An intervention must be an object'):
        diagnosis.probe({'diagnosis_id': 'a' * 32, 'patch': []})
    # Pure structural admission cannot read this absent mesh or evaluate its
    # value. The ordinary normalization/worker still owns those obligations.
    request = {'diagnosis_id': 'a' * 32, 'patch': {'target': 'entity:absent',
        'field': 'geometry.vertices', 'value': {'expected_mesh_sha256': 'b' * 64,
            'vertex_indices': [1], 'positions_m': [[0, 0, 0]]}}}
    assert validate_probe_request(request) is None
