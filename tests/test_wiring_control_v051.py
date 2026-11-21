"""Public-route witnesses for the bounded control wiring in v0.5.1.

Adapters are real configured processes. The review fixture checks byte transport
only; neither the fixture process nor this test claims visual judgement.
"""
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import sys

import pytest

from imaginery.builtin_semantics import signature
from imaginery.capability_planner import CapabilityPlanner
from imaginery.service import StudioService
from imaginery.store import ProjectStore, empty_project
from test_verification_continuation_v051 import ADAPTER, late_failure_task
from test_diagnosis_v050 import create as create_diagnosis, intervention, trial


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    yield service
    service.manager.close()


def configure_host(service, tmp_path, *, turns=8, code=ADAPTER, extra_args=('repair',)):
    script = tmp_path / 'owned-control-adapter.py'
    script.write_text(code)
    configured = service.call('task.configure_host', {
        'profile': 'owner_configured_local_process',
        'argv': [sys.executable, str(script), *extra_args],
        'adapter_id': 'wiring-control-process', 'timeout_seconds': 10,
        'auto_continue': True,
        'continuation_budget': {'max_turns': turns, 'max_elapsed_seconds': 90}})
    assert configured['status'] == 'configured'
    assert configured['actual_probe']['worker']['pid'] != os.getpid()


def owned_contract(value, *, subject='native-fixture'):
    value = copy.deepcopy(value)
    for key, item in value.items():
        if item == '?observation_set': value[key] = subject
        elif item == '?world_frame': value[key] = 'Z_UP'
    return value


def native_plan(service, operation, values, output):
    spec = signature(operation)
    return service.call('capability.plan', {
        'goals': [owned_contract(spec['outputs'][output]['contract'])],
        'facts': [{'id': name, 'contract': owned_contract(contract), 'value': values[name]}
                  for name, contract in spec['inputs'].items()], 'allowed_effects': []})


def test_ui_edit_uses_public_service_once_and_preserves_stale_revision(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from imaginery.ui import StudioWindow
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    app = QApplication.instance() or QApplication([])
    store = ProjectStore.create(tmp_path / 'ui-project')
    window = StudioWindow(store, auto_render=False)
    try:
        window.service.call('entity.add', {'id': 'box', 'kind': 'box'})
        window.service.call('workflow.configure', {'goal': {
            'intent': 'Retain one observed UI position edit', 'required_operations': ['entity.update']}})
        window.service.call('recording.start')
        before = store.source['revision']
        journal = store.project_dir / 'history' / 'journal.ndjson'
        before_journal = len(journal.read_text().splitlines())
        value = window.command('entity.update', {'id': 'box', 'patch': {'position': [1, 2, 3]}}, before)
        assert value['revision'] == before + 1
        assert len(journal.read_text().splitlines()) == before_journal + 1
        proofs = window.service.workflow.operations.records(store.snapshot())
        assert len([row for row in proofs if row['operation'] == 'entity.update']) == 1
        recording = window.service.recording.status()
        assert recording['status'] == 'recording'
        events = Path(recording['manifest_path']).parent / 'events.jsonl'
        observed = [json.loads(line) for line in events.read_text().splitlines()]
        assert len([row for row in observed if row['event'] == 'operation.begin'
                    and row['payload']['name'] == 'entity.update']) == 1
        stale = window.command('entity.update', {'id': 'box', 'patch': {'position': [9, 9, 9]}}, before)
        assert stale['ok'] is False and 'Expected revision' in stale['error']
        assert store.source['revision'] == before + 1
        assert next(e for e in store.source['entities'] if e['id'] == 'box')['position'] == [1, 2, 3]
    finally:
        window.preview_timer.stop()
        window.close()
        app.processEvents()


def test_builtin_semantic_mesh_measurement_executes_as_a_normal_task(studio):
    values = {'vertices': [[0, 0, 0], [1, 0, 0], [0, 1, 0]], 'faces': [[0, 1, 2]]}
    plan = native_plan(studio, 'geometry.intersections', values, 'intersection_count')
    assert plan['status'] == 'planned', plan
    assert [step['operation'] for step in plan['steps']] == ['geometry.intersections']
    assert CapabilityPlanner(studio.store).revalidate(plan)['valid_for_dispatch']
    task = studio.call('task.create', {'intent': 'Measure the supplied triangle intersections', 'semantic_plan': plan})
    done = studio.call('task.run', {'task_id': task['id']})
    assert done['status'] == 'completed', done
    actual = done['results'][plan['steps'][0]['id']]
    assert actual['intersections'] == 0 and actual['complete'] is True
    assert signature('geometry.contact') is None
    with pytest.raises(ValueError, match='integer elements'):
        native_plan(studio, 'geometry.intersections', {**values, 'faces': [[0, .5, 2]]}, 'intersection_count')
    with pytest.raises(ValueError, match='shape'):
        native_plan(studio, 'geometry.intersections', {**values, 'vertices': [[0, 0], [1, 0], [0, 1]]}, 'intersection_count')


def test_calibration_semantics_use_actual_result_path_without_scene_mutation(studio):
    from imaginery.reconstruction import camera_model, project_points
    camera = {'position': [2, -4, 3], 'target': [0, 0, 0], 'up': [0, 0, 1],
              'fov': 45, 'width': 640, 'height': 480}
    points = [[-.5, -.5, 0], [.5, -.5, 0], [-.5, .5, 0], [.5, .5, 0], [0, 0, 1], [.3, .2, .7]]
    pixels = project_points(points, camera_model(camera))[0].tolist()
    plan = native_plan(studio, 'reference.calibrate',
        {'camera': camera, 'world_points': points, 'image_points': pixels}, 'rms_px')
    assert plan['status'] == 'planned', plan
    task = studio.call('task.create', {'intent': 'Measure camera fit on supplied controls', 'semantic_plan': plan})
    before = studio.store.snapshot()
    done = studio.call('task.run', {'task_id': task['id']})
    assert done['status'] == 'completed', done
    measured = done['results'][plan['steps'][0]['id']]
    assert measured['rms_px'] < .000001 and measured['camera']['width'] == 640
    assert studio.store.snapshot() == before


def test_existing_task_run_automatically_repairs_after_releasing_its_lock(studio, tmp_path):
    task = late_failure_task(studio)
    configure_host(studio, tmp_path)
    result = studio.call('task.run', {'task_id': task['id']})
    assert result['status'] == 'completed', result
    assert result['continuation']['status'] == 'completed'
    state = studio.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})
    assert state['contract']['gates'][0]['work'][0]['args']['patch']['position'] == [7, 2, 3]
    assert state['effective_work']['position'][0]['args']['patch']['position'] == [1, 2, 3]
    assert len(state['gates']['position']['attempts']) == 2
    run_id = result['continuation']['run_id']
    receipt = studio.call('task.continuation_status', {'run_id': run_id})
    operations = [action['operation'] for turn in receipt['turns'] for action in turn['actions']]
    assert operations == ['verification.read', 'verification.read', 'verification.repair', 'task.run']
    repeated = studio.call('task.run', {'task_id': task['id']})
    assert repeated['continuation']['run_id'] == run_id
    assert repeated['continuation']['budget'] == result['continuation']['budget']
    current = studio.call('verification.status', {'loop_id': state['loop_id']})
    assert len(current['gates']['position']['attempts']) == 2


def test_repeated_task_run_cannot_reset_exhausted_continuation_budget(studio, tmp_path):
    task = late_failure_task(studio)
    configure_host(studio, tmp_path, turns=1)
    first = studio.call('task.run', {'task_id': task['id']})
    assert first['status'] == 'needs_repair'
    assert first['continuation']['status'] == 'budget_exhausted'
    second = studio.call('task.run', {'task_id': task['id'], 'max_steps': 10})
    assert second['continuation'] == first['continuation']
    state = studio.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})
    assert len(state['gates']['position']['attempts']) == 1
    assert state['effective_work']['position'][0]['args']['patch']['position'] == [7, 2, 3]


def test_causal_repair_compare_and_set_preserves_newer_work_and_original_checks(studio):
    task = late_failure_task(studio)
    failed_task = studio.call('task.run', {'task_id': task['id']})
    assert failed_task['status'] == 'needs_repair'
    failed = studio.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})
    work = copy.deepcopy(failed['effective_work']['position'])
    work[0]['args']['patch']['position'] = [1, 2, 3]
    request = {'loop_id': failed['loop_id'], 'failure_ids': failed['current_blockers'],
               'cause_gate_ids': ['position'], 'work_updates': {'position': work},
               'expected_event_hash': failed['event_hash']}
    updated = studio.call('verification.repair', request)
    assert updated['status'] == 'ready'
    stale = copy.deepcopy(request)
    stale['work_updates']['position'][0]['args']['patch']['position'] = [100, 2, 3]
    refused = studio.call('verification.repair', stale)
    assert refused['status'] == 'requires_reassessment'
    assert refused['observed_event_hash'] == updated['event_hash']
    current = studio.call('verification.status', {'loop_id': failed['loop_id']})
    assert current['event_hash'] == updated['event_hash']
    assert current['effective_work'] == updated['effective_work']
    assert current['contract']['final_checks'] == failed['contract']['final_checks']


BYTE_ADAPTER = '''import base64,hashlib,json,sys
from pathlib import Path
request=json.load(sys.stdin)
response={"protocol":request["protocol"],"request_id":request["request_id"]}
if request["kind"]=="describe":
    response["capabilities"]=["task.propose"]
else:
    context=request["context"];review=context["visual_review"]
    previous=context.get("previous_action_results",[])
    data=Path(sys.argv[1]);receipt=Path(sys.argv[2]);offset=0
    if previous:
        page=previous[0]["result"]
        with data.open("ab") as file:file.write(base64.b64decode(page["data"]))
        offset=page["next_offset"]
    if offset is None:
        payload=data.read_bytes()
        receipt.write_text(json.dumps({"sha256":hashlib.sha256(payload).hexdigest(),"bytes":len(payload),"request_id":review["request_id"]}))
        response["actions"]=[]
    else:
        arguments=dict(review["images"][0]["read_arguments"]);arguments["offset"]=offset
        response["actions"]=[{"operation":"production.review_image","arguments":arguments}]
print(json.dumps(response))
'''


def test_native_review_bytes_reach_configured_host_and_keep_visual_obligation_open(studio, tmp_path):
    studio.call('entity.add', {'id': 'box', 'kind': 'box'})
    intent = 'Read exact native image evidence through the configured host'
    studio.call('workflow.configure', {'goal': {'intent': intent,
        'observation_settings': {'width': 64, 'height': 64, 'spp': 2},
        'views': [{'id': 'front', 'camera': {'position': [2, -3, 2], 'target': [0, 0, 0], 'up': [0, 0, 1], 'fov': 45}}]}})
    check = {'id': 'visual', 'operation': 'production.inspect_review', 'args': {},
             'reads': ['entities.box'], 'requirement_ids': ['R_IMAGE'],
             'assertions': [{'path': 'blocker_count', 'max': 0}]}
    plan = {'intent': intent, 'requirements': [{'id': 'R_IMAGE', 'text': intent, 'source_ref': 'fixture:byte-transport'}],
        'gates': [{'id': 'images', 'requirement_ids': ['R_IMAGE'], 'reads': ['entities.box'],
                  'work': [{'operation': 'production.review_request', 'args': {}}], 'checks': [check]}],
        'final_checks': [{**copy.deepcopy(check), 'id': 'final.visual'}]}
    task = studio.call('task.create', {'intent': intent, 'verification_plan': plan})
    studio.call('workflow.observe')
    context = studio.call('production.review_context')
    assert context['status'] == 'ready_for_visual_review'
    assert context['image_coverage']['complete'] and len(context['images']) == 1
    entry = context['images'][0]
    data = bytearray();offset = 0
    while offset is not None:
        page = studio.call('production.review_image', {**entry['read_arguments'], 'offset': offset, 'max_bytes': 113})
        data.extend(base64.b64decode(page['data']))
        offset = page['next_offset']
    assert bytes(data) == Path(entry['path']).read_bytes()
    assert hashlib.sha256(data).hexdigest() == entry['sha256']
    with pytest.raises(ValueError, match='belong'):
        studio.call('production.review_image', {**entry['read_arguments'], 'image_id': 'view:foreign'})
    output = tmp_path / 'host-image.bin';receipt = tmp_path / 'host-image.json'
    configure_host(studio, tmp_path, turns=16, code=BYTE_ADAPTER, extra_args=(str(output), str(receipt)))
    result = studio.call('task.run', {'task_id': task['id']})
    assert result['status'] == 'needs_repair', result
    assert result['continuation']['status'] == 'requires_implementation', result['continuation']
    actual = json.loads(receipt.read_text())
    assert actual['sha256'] == entry['sha256'] and actual['bytes'] == len(data)
    review = studio.call('production.inspect_review')
    assert review['reviewer_count'] == 0 and review['blocker_count'] > 0
    studio.call('entity.update', {'id': 'box', 'patch': {'position': [0, 0, .2]}})
    with pytest.raises(ValueError, match='no longer current'):
        studio.call('production.review_image', entry['read_arguments'])


def test_retained_diagnosis_maps_only_existing_causal_transform_and_rechecks(studio):
    for entity in [
        {'id': 'frame', 'kind': 'box', 'position': [2, 0, 0]},
        {'id': 'a', 'kind': 'box', 'parent': 'frame', 'position': [1, 0, 0]},
        {'id': 'b', 'kind': 'box', 'parent': 'frame', 'position': [-1, 0, 0]}]:
        studio.call('entity.add', {'entity': entity})
    check = {'id': 'editable', 'operation': 'scene.read', 'args': {'scope': 'entities'},
             'reads': ['entities.frame'], 'requirement_ids': ['R_FRAME'],
             'assertions': [{'path': 'entities.frame.kind', 'equals': 'box'}]}
    plan = {'intent': 'Repair the shared parent transform while retaining both observation points',
        'requirements': [{'id': 'R_FRAME', 'text': 'Shared parent origin is zero', 'source_ref': 'fixture:parent'}],
        'gates': [{'id': 'frame', 'requirement_ids': ['R_FRAME'], 'reads': ['entities.frame'], 'effects': ['entities.frame'],
                  'work': [{'operation': 'entity.update', 'args': {'id': 'frame', 'patch': {'position': [2, 0, 0]}}}],
                  'checks': [check]}],
        'final_checks': [{**copy.deepcopy(check), 'id': 'final.frame',
                          'assertions': [{'path': 'entities.frame.position', 'equals': [0, 0, 0]}]}]}
    created = studio.call('verification.create', plan)
    failed = studio.call('verification.run', {'loop_id': created['loop_id']})
    assert failed['status'] == 'needs_repair'
    unsupported = create_diagnosis(studio)
    different_field_owner = trial(studio, unsupported, intervention(studio, parent=False))
    refused = studio.call('verification.repair_from_diagnosis', {
        'loop_id': created['loop_id'], 'failure_ids': failed['current_blockers'],
        'cause_gate_id': 'frame', 'diagnosis_id': unsupported['id'], 'trial_id': different_field_owner['id']})
    assert refused['status'] == 'requires_inquiry'
    assert 'No unique existing entity.update' in refused['reason']
    current = studio.call('verification.status', {'loop_id': created['loop_id']})
    assert current['effective_work'] == failed['effective_work']
    diagnosis = create_diagnosis(studio)
    measured = trial(studio, diagnosis, intervention(studio))
    before = studio.store.snapshot()
    binding = {'loop_id': created['loop_id'], 'failure_ids': failed['current_blockers'],
               'cause_gate_id': 'frame', 'diagnosis_id': diagnosis['id'], 'trial_id': measured['id']}
    repaired = studio.call('verification.repair_from_diagnosis', binding)
    assert repaired['status'] == 'ready', repaired
    assert repaired['diagnosis_mapping']['new_value'] == [0, 0, 0]
    assert all(row['passed'] for row in repaired['diagnosis_mapping']['diagnosis_checks'])
    assert studio.store.snapshot() == before
    assert repaired['contract']['gates'][0]['work'][0]['args']['patch']['position'] == [2, 0, 0]
    assert repaired['contract']['final_checks'] == created['contract']['final_checks']
    done = studio.call('verification.run', {'loop_id': created['loop_id']})
    assert done['status'] == 'completed', done
    assert next(row for row in studio.store.source['entities'] if row['id'] == 'frame')['position'] == [0, 0, 0]
    assert all(row['status'] == 'resolved_by_final_recheck' for row in done['failures'].values())
