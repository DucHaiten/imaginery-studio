"""Actual configured process reads a late failure and repairs its causal work.

The deterministic adapter tests the owned control protocol, not language-model
reasoning or portrait appearance. It obtains the target from the immutable
contract through the public API, rather than an answer supplied in its body.
"""
import copy
import json
import os
from pathlib import Path
import sys

import pytest

from imaginery.service import StudioService
from imaginery.store import ProjectStore
from imaginery.task_continuation import TaskContinuation
from imaginery.verification_loop import acceptance


ADAPTER = '''import copy,json,sys
request=json.load(sys.stdin)
response={"protocol":request["protocol"],"request_id":request["request_id"]}
if request["kind"]=="describe":
    response["capabilities"]=["task.propose"]
else:
    context=request["context"];loop=context["verification"]
    previous=context.get("previous_action_results",[])
    if sys.argv[1]=="foreign":
        actions=[{"operation":"verification.read","arguments":{"loop_id":"f"*32,"selector":"contract"}}]
    elif loop["status"]=="needs_repair":
        if len(previous)==2 and all(row["operation"]=="verification.read" for row in previous):
            work=json.loads(previous[0]["result"]["text"])
            checks=json.loads(previous[1]["result"]["text"])
            target=next(item["equals"] for check in checks for item in check["assertions"] if item["path"].endswith(".position"))
            failure=loop["blockers"][0];cause=failure["earliest_unresolved_gate"]
            repaired=copy.deepcopy(work[cause])
            next(item for item in repaired if item["operation"]=="entity.update")["args"]["patch"]["position"]=target
            actions=[{"operation":"verification.repair","arguments":{"loop_id":loop["loop_id"],
                "failure_ids":[failure["failure_id"]],"cause_gate_ids":[cause],"work_updates":{cause:repaired},
                "rationale":"Repair the original positioning operation using the retained final position predicate."}}]
        else:
            actions=[{"operation":"verification.read","arguments":{"loop_id":loop["loop_id"],"selector":selector,"max_bytes":8000}}
                for selector in ("effective_work","contract.final_checks")]
    else:
        actions=[{"operation":"task.run","arguments":{"task_id":context["task_id"],"max_steps":1,"workers":1}}]
    response["actions"]=actions
print(json.dumps(response))
'''


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resource-pool'))
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    yield service
    service.manager.close()


def late_failure_task(service):
    service.call('mesh.create', {'id': 'triangle', 'vertices': [[0, 0, 0], [1, 0, 0], [0, 1, 0]], 'faces': [[0, 1, 2]]})
    requirement = {'id': 'R_POSITION', 'text': 'Preserve the editable triangle and place it at the requested final position',
                   'source_ref': 'user:original-test-request'}
    local = {'id': 'source.editable', 'operation': 'scene.read', 'args': {'scope': 'entities'},
             'reads': ['entities.triangle'], 'requirement_ids': ['R_POSITION'],
             'assertions': [{'path': 'entities.triangle.params.source_mesh.faces', 'equals': [[0, 1, 2]]}]}
    final = {**copy.deepcopy(local), 'id': 'consumer.position',
             'assertions': local['assertions'] + [{'path': 'entities.triangle.position', 'equals': [1, 2, 3]}]}
    plan = {'intent': requirement['text'], 'source_goal_ref': 'user:original-test-request',
            'requirements': [requirement], 'gates': [{'id': 'position', 'requirement_ids': ['R_POSITION'],
                'reads': ['entities.triangle'], 'effects': ['entities.triangle'],
                'work': [{'operation': 'entity.update', 'args': {'id': 'triangle', 'patch': {'position': [7, 2, 3]}}}],
                'checks': [local]}], 'final_checks': [final]}
    return service.call('task.create', {'intent': plan['intent'], 'verification_plan': plan})


def configure(controller, tmp_path, mode='repair'):
    script = tmp_path / ('verification-adapter-' + mode + '.py')
    script.write_text(ADAPTER)
    configured = controller.configure({'profile': 'owner_configured_local_process',
        'argv': [sys.executable, str(script), mode], 'adapter_id': 'causal-repair-control-test', 'timeout_seconds': 10})
    assert configured['status'] == 'configured'
    assert configured['actual_probe']['worker']['pid'] != os.getpid()


def test_actual_host_reads_original_contract_repairs_earliest_failure_and_finishes_same_owned_loop(studio, tmp_path):
    task = late_failure_task(studio)
    controller = TaskContinuation(studio)
    configure(controller, tmp_path)
    view = controller.view({'task_id': task['id'], 'section': 'requirements'})
    assert not view['required_unplanned_operations']
    assert any(row['id'] == 'verification:R_POSITION' for row in view['items'])
    result = controller.run({'task_id': task['id'], 'max_turns': 8})
    assert result['status'] == 'completed', result
    assert result['budget']['turns_started'] == 4
    operations = [action['operation'] for turn in result['turns'] for action in turn['actions']]
    assert operations == ['task.run', 'verification.read', 'verification.read', 'verification.repair', 'task.run']
    binding = task['verification_loop']
    state = studio.call('verification.status', {'loop_id': binding['loop_id']})
    assert state['status'] == 'completed'
    assert state['contract_hash'] == binding['contract_hash']
    assert state['contract']['gates'][0]['work'][0]['args']['patch']['position'] == [7, 2, 3]
    assert state['effective_work']['position'][0]['args']['patch']['position'] == [1, 2, 3]
    assert len(state['gates']['position']['attempts']) == 2
    failure = next(iter(state['failures'].values()))
    assert failure['status'] == 'resolved_by_final_recheck'
    assert failure['trace']['all_gate_ids_reviewed'] == ['position']
    assert acceptance(studio.store, **binding)['passed']
    assert next(row for row in studio.store.source['entities'] if row['id'] == 'triangle')['position'] == [1, 2, 3]
    assert studio.call('task.status', {'task_id': task['id']})['status'] == 'completed'
    for turn in result['turns']:
        receipt = turn['adapter_receipt']
        assert receipt['process_exit_code'] == 0 and receipt['worker']['pid'] != os.getpid()
        sent = json.loads(Path(receipt['input_path']).read_text())
        assert sent['context']['original_intent'] == task['intent']
        assert 'verification.read' in sent['allowed_actions']


def test_configured_host_cannot_read_or_repair_a_foreign_loop(studio, tmp_path):
    task = late_failure_task(studio)
    controller = TaskContinuation(studio)
    configure(controller, tmp_path, 'foreign')
    result = controller.run({'task_id': task['id'], 'max_turns': 3})
    assert result['status'] == 'failed'
    assert 'foreign verification loop' in result['turns'][0]['error']
    current = studio.call('task.status', {'task_id': task['id']})
    assert not current['items']['verify']['attempts']
    assert next(row for row in studio.store.source['entities'] if row['id'] == 'triangle')['position'] == [0, 0, 0]
