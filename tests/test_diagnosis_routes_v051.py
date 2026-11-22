"""Measured diagnosis evidence through existing verification and task routes.

Native image ranges here check finite consumer output, not visual quality.
The original final source predicates independently decide each routing case.
"""
import copy
import json
import sys

import pytest

from imaginery.service import StudioService, tool_definitions
from imaginery.store import ProjectStore
from imaginery.task_continuation import TaskContinuation
from test_verification_continuation_v051 import late_failure_task
from test_authoring_task_v051 import staged_task, create_task, current_session


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    service.call('entity.add', {'entity': {'id': 'subject', 'kind': 'box',
        'params': {'size': [1, 1, 1], 'source_label': 'preserved sibling'}}})
    service.call('entity.add', {'id': 'heldout', 'kind': 'box', 'position': [3, 0, 0]})
    service.call('light.add', {'light': {'id': 'key', 'type': 'point',
        'position': [1, -3, 4], 'intensity': 20, 'color': [1, .8, .6]}})
    yield service
    service.manager.close()


def nested(field, value):
    for key in reversed(field.split('.')):
        value = {key: value}
    return value


def failed_source_loop(service, operation, identity, field, before, after, *, missing=False):
    kind = operation.split('.')[0]
    scope = {'entity': 'entities', 'material': 'materials', 'light': 'lights'}[kind]
    path = scope + '.' + identity
    if kind == 'entity':
        sibling = {'params': {'source_label': 'preserved sibling'}, 'name': 'subject'}
        assertion = {'path': path + '.params.source_label', 'equals': 'preserved sibling'}
    elif kind == 'material':
        sibling = {'base_color': [.65, .64, .59]}
        assertion = {'path': path + '.base_color', 'equals': [.65, .64, .59]}
    else:
        sibling = {'color': [1, .8, .6]}
        assertion = {'path': path + '.color', 'equals': [1, .8, .6]}
    patch = copy.deepcopy(sibling)
    from imaginery.store import merge_dict
    if not missing:
        merge_dict(patch, nested(field, before))
    check = {'id': 'source.sibling', 'operation': 'scene.read', 'args': {'scope': scope},
             'reads': [path], 'requirement_ids': ['R_SOURCE'], 'assertions': [assertion]}
    heldout = {'id': 'final.heldout', 'operation': 'scene.read', 'args': {'scope': 'entities'},
               'reads': ['entities.heldout'], 'requirement_ids': ['R_SOURCE'],
               'assertions': [{'path': 'entities.heldout.position', 'equals': [3, 0, 0]}]}
    dependency = service.store.project_dir / 'original-input.json'
    dependency.write_text(json.dumps({'scope': 'retained routing input'}))
    plan = {'intent': 'Repair one declared source field and preserve its siblings and heldout entity',
        'requirements': [{'id': 'R_SOURCE', 'text': 'Keep the independently checked final source value',
                          'source_ref': 'fixture:diagnosis-routing'}],
        'gates': [{'id': 'source', 'requirement_ids': ['R_SOURCE'], 'reads': [path], 'effects': [path],
            'work': [{'operation': operation, 'args': {'id': identity, 'patch': patch},
                      'dependencies': [str(dependency)]}], 'checks': [check]}],
        'final_checks': [{**copy.deepcopy(check), 'id': 'final.value',
                          'assertions': [assertion, {'path': path + '.' + field, 'equals': after}]}, heldout]}
    created = service.call('verification.create', plan)
    failed = service.call('verification.run', {'loop_id': created['loop_id']})
    assert failed['status'] == 'needs_repair', failed
    return created, failed


def native_diagnosis(service):
    return service.call('diagnosis.create', {'observations': [
        {'id': 'retained-origin', 'entity_id': 'subject', 'local_point': [0, 0, 0],
         'expected_world': [0, 0, 0], 'tolerance_m': .000001, 'role': 'unchanged geometry anchor'},
        {'id': 'native-roi', 'kind': 'image_roi', 'roi': [8, 8, 16, 16],
         'metric': 'mean_linear_luminance', 'bounds': [0, 1000], 'role': 'finite native consumer output'}],
        'render': {'camera': {'position': [3, -4, 2], 'target': [0, 0, 0], 'up': [0, 0, 1], 'fov': 45},
                   'settings': {'width': 32, 'height': 32, 'spp': 4, 'seed': 17,
                                'max_depth': 4, 'backend': 'mitsuba', 'device': 'cpu', 'denoise': False}}})


@pytest.mark.parametrize('operation,identity,field,before,after', [
    ('material.update', 'default', 'roughness', .65, .3),
    ('light.update', 'key', 'intensity', 20, 40),
    ('entity.update', 'subject', 'params.size', [1, 1, 1], [1.5, 1, 1]),
])
def test_native_trial_maps_one_declared_source_field_then_rechecks_original_contract(
        studio, operation, identity, field, before, after):
    created, failed = failed_source_loop(studio, operation, identity, field, before, after)
    diagnosis = native_diagnosis(studio)
    source_before = studio.store.snapshot()
    patch = {'target': operation.split('.')[0] + ':' + identity, 'field': field, 'value': after}
    measured = studio.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'], 'patch': patch})
    assert measured['measurement']['points']['retained-origin'] == [0, 0, 0]
    assert 0 <= measured['measurement']['values']['native-roi'] <= 1000
    assert measured['compatible_hypotheses'] == diagnosis['remaining_hypotheses']
    repaired = studio.call('verification.repair_from_diagnosis', {
        'loop_id': created['loop_id'], 'failure_ids': failed['current_blockers'],
        'cause_gate_id': 'source', 'diagnosis_id': diagnosis['id'], 'trial_id': measured['id']})
    assert repaired['status'] == 'ready', repaired
    assert repaired['contract'] == created['contract']
    assert studio.store.snapshot() == source_before
    previous = failed['effective_work']['source'][0]
    current = repaired['effective_work']['source'][0]
    assert current['operation'] == previous['operation'] == operation
    assert current['args']['id'] == previous['args']['id'] == identity
    expected = copy.deepcopy(previous['args']['patch'])
    from imaginery.store import merge_dict
    merge_dict(expected, nested(field, after))
    assert current['args']['patch'] == expected
    assert set(previous['dependencies']) <= set(current['dependencies'])
    assert len(current['dependencies']) > len(previous['dependencies']) + 3
    native_artifacts = measured['measurement']['artifacts']
    assert all(row['path'] in current['dependencies'] for row in native_artifacts)
    assert all(row['passed'] for row in repaired['diagnosis_mapping']['diagnosis_checks'])
    assert repaired['diagnosis_mapping']['target'] == patch['target']
    assert repaired['diagnosis_mapping']['field'] == field
    done = studio.call('verification.run', {'loop_id': created['loop_id']})
    assert done['status'] == 'completed', done
    assert done['contract']['final_checks'] == created['contract']['final_checks']
    assert all(row['status'] == 'resolved_by_final_recheck' for row in done['failures'].values())
    if operation == 'material.update':
        from pathlib import Path
        artifact = Path(next(row['path'] for row in native_artifacts if row['kind'] == 'png'))
        original = artifact.read_bytes()
        try:
            artifact.write_bytes(original + b'changed-evidence')
            reopened = studio.call('verification.status', {'loop_id': created['loop_id']})
            assert reopened['status'] != 'completed'
            assert reopened['current_blockers']
        finally:
            artifact.write_bytes(original)


def test_native_trial_cannot_add_a_missing_nested_field_to_causal_work(studio):
    created, failed = failed_source_loop(studio, 'entity.update', 'subject', 'params.size',
                                        [1, 1, 1], [1.5, 1, 1], missing=True)
    diagnosis = native_diagnosis(studio)
    measured = studio.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'],
        'patch': {'target': 'entity:subject', 'field': 'params.size', 'value': [1.5, 1, 1]}})
    before = studio.store.snapshot()
    refused = studio.call('verification.repair_from_diagnosis', {
        'loop_id': created['loop_id'], 'failure_ids': failed['current_blockers'],
        'cause_gate_id': 'source', 'diagnosis_id': diagnosis['id'], 'trial_id': measured['id']})
    assert refused['status'] == 'requires_inquiry'
    assert 'No unique existing entity.update' in refused['reason']
    state = studio.call('verification.status', {'loop_id': created['loop_id']})
    assert state['effective_work'] == failed['effective_work']
    assert state['contract'] == created['contract']
    assert studio.store.snapshot() == before


ADAPTER = '''import json,sys
request=json.load(sys.stdin)
response={"protocol":request["protocol"],"request_id":request["request_id"]}
if request["kind"]=="describe":response["capabilities"]=["task.propose"]
else:
    context=request["context"];loop=context["verification"]
    previous=context.get("previous_action_results",[])
    last=previous[-1] if previous else {}
    op=last.get("operation")
    owned=context.get("owned_diagnosis_ids",[])
    if op=="diagnosis.create":
        actions=[{"operation":"diagnosis.probe","arguments":{"diagnosis_id":owned[-1],
            "patch":{"entity_id":"triangle","field":"position","value":[1,2,3]}}}]
    elif op=="diagnosis.probe":
        actions=[{"operation":"diagnosis.repair","arguments":{"diagnosis_id":owned[-1],
            "trial_id":last["result"]["id"],"apply":False}}]
    elif op=="diagnosis.repair":
        failure=loop["blockers"][0]
        actions=[] if sys.argv[1]=="observe_only" else [{"operation":"verification.repair_from_diagnosis",
            "arguments":{"diagnosis_id":owned[-1],"trial_id":last["result"]["trial_id"],
                "failure_ids":[failure["failure_id"]],"cause_gate_id":failure["earliest_unresolved_gate"]}}]
    elif loop["status"]=="needs_repair":
        actions=[{"operation":"diagnosis.create","arguments":{"observations":[{
            "id":"position","entity_id":"triangle","local_point":[0,0,0],
            "expected_world":[1,2,3],"tolerance_m":.000001}]}}]
    else:actions=[{"operation":"task.run","arguments":{"task_id":context["task_id"]}}]
    response["actions"]=actions
print(json.dumps(response))
'''


@pytest.mark.parametrize('mode', ['repair', 'observe_only'])
def test_actual_host_uses_owned_diagnosis_without_treating_candidate_as_task_acceptance(studio, tmp_path, mode):
    task = late_failure_task(studio)
    controller = TaskContinuation(studio)
    script = tmp_path / 'diagnosis-host.py'
    script.write_text(ADAPTER)
    controller.configure({'profile': 'owner_configured_local_process',
        'argv': [sys.executable, str(script), mode], 'adapter_id': 'diagnosis-route-test',
        'timeout_seconds': 10})
    result = controller.run({'task_id': task['id'], 'max_turns': 9, 'max_elapsed_seconds': 120})
    actions = [action['operation'] for turn in result['turns'] for action in turn.get('actions', [])]
    assert actions[:4] == ['task.run', 'diagnosis.create', 'diagnosis.probe', 'diagnosis.repair']
    owned = controller._diagnosis_ids(task['id'])
    assert len(owned) == 1
    _, capture, _ = controller._capture(task['id'])
    assert capture['owned_diagnosis_ids'] == owned
    state = studio.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})
    if mode == 'repair':
        assert result['status'] == 'completed', result
        assert actions[-2:] == ['verification.repair_from_diagnosis', 'task.run']
        assert state['status'] == 'completed'
        assert state['effective_work']['position'][0]['args']['patch']['position'] == [1, 2, 3]
    else:
        assert result['status'] == 'requires_implementation', result
        assert state['status'] == 'needs_repair'
        assert state['effective_work']['position'][0]['args']['patch']['position'] == [7, 2, 3]
        assert studio.call('task.status', {'task_id': task['id']})['status'] == 'needs_repair'
    assert state['contract_hash'] == task['verification_loop']['contract_hash']


def test_continuation_rejects_foreign_diagnosis_and_unowned_direct_application(studio):
    task = late_failure_task(studio)
    studio.call('task.run', {'task_id': task['id']})
    controller = TaskContinuation(studio)
    _, capture, _ = controller._capture(task['id'])
    create = {'operation': 'diagnosis.create', 'arguments': {'observations': [
        {'id': 'position', 'entity_id': 'triangle', 'local_point': [0, 0, 0],
         'expected_world': [1, 2, 3], 'tolerance_m': .000001}]}}
    foreign = studio.call(create['operation'], create['arguments'])
    with pytest.raises(ValueError, match='foreign diagnosis'):
        controller._owned_action({'operation': 'diagnosis.probe', 'arguments': {
            'diagnosis_id': foreign['id'], 'patch': {'entity_id': 'triangle', 'field': 'position', 'value': [1, 2, 3]}}},
            task['id'], capture)
    operation, arguments = controller._owned_action(create, task['id'], capture)
    owned = controller._dispatch_owned_action(operation, arguments, task['id'], capture)
    with pytest.raises(ValueError, match='owned authoring session'):
        controller._owned_action({'operation': 'diagnosis.repair', 'arguments': {
            'diagnosis_id': owned['id'], 'trial_id': 'a' * 32, 'apply': True}}, task['id'], capture)
    with pytest.raises(ValueError, match='foreign diagnosis'):
        controller._owned_action({'operation': 'verification.repair_from_diagnosis', 'arguments': {
            'diagnosis_id': foreign['id'], 'trial_id': 'a' * 32}}, task['id'], capture)


def test_authoring_diagnosis_application_uses_owned_checkpoint_and_keeps_production_open(staged_task):
    service, _, image_path = staged_task
    task = create_task(service, image_path)
    service.call('task.run', {'task_id': task['id']})
    before, _ = current_session(service, task)
    controller = TaskContinuation(service)
    _, capture, _ = controller._capture(task['id'])
    operation, arguments = controller._owned_action({'operation': 'diagnosis.create', 'arguments': {
        'observations': [{'id': 'origin', 'entity_id': 'subject', 'local_point': [0, 0, 0],
                          'expected_world': [0, 0, .1], 'tolerance_m': .000001}]}}, task['id'], capture)
    assert arguments['authoring'] == {'session_id': before['session_id'],
        'base_revision': before['base_revision'], 'expected_checkpoint': before['checkpoint_id']}
    diagnosis = controller._dispatch_owned_action(operation, arguments, task['id'], capture)
    measured = service.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'],
        'patch': {'entity_id': 'subject', 'field': 'position', 'value': [0, 0, .1]}})
    operation, arguments = controller._owned_action({'operation': 'diagnosis.repair', 'arguments': {
        'diagnosis_id': diagnosis['id'], 'trial_id': measured['id'], 'apply': True}}, task['id'], capture)
    assert arguments['authoring']['session_id'] == before['session_id']
    assert arguments['authoring']['action_id'].startswith('diagnosis-')
    applied = controller._dispatch_owned_action(operation, arguments, task['id'], capture)
    assert applied['applied'] is True
    after = service.call('authoring.read', {'session_id': before['session_id']})
    assert after['checkpoint_id'] != before['checkpoint_id']
    assert after['goal_status'] == 'not_assessed'
    assert service.call('task.status', {'task_id': task['id']})['status'] != 'completed'
    assert service.store.entity('subject')['position'] == [0, 0, .1]
    assert service.store.entity('protected')['position'] == [3, 0, 0]


def test_probe_and_authoring_bindings_are_discoverable_through_public_tool_schema():
    definitions = {row['name']: row for row in tool_definitions()}
    schema = definitions['diagnosis_probe']['inputSchema']
    assert set(schema['required']) == {'diagnosis_id', 'patch'}
    create = definitions['diagnosis_create']['inputSchema']['properties']
    assert {'render', 'authoring'} <= set(create)
    assert set(create['authoring']['required']) == {'session_id', 'base_revision', 'expected_checkpoint'}
    repair = definitions['diagnosis_repair']['inputSchema']['properties']['authoring']
    assert set(repair['required']) == {'session_id', 'base_revision', 'expected_checkpoint', 'action_id'}
