"""Actual native diagnostics, protected observations and authoring repairs."""
import copy
import json
from pathlib import Path

import pytest

from imaginery.diagnosis import Diagnosis
from imaginery.diagnosis_interventions import apply_intervention, normalize_patch, patch_operation
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.store import ProjectStore


RENDER = {'camera': {'position': [0, -3, 0], 'target': [0, 0, 0], 'up': [0, 0, 1], 'fov': 40},
          'settings': {'width': 40, 'height': 24, 'spp': 4, 'seed': 319,
                       'backend': 'mitsuba', 'device': 'cpu', 'max_depth': 2, 'denoise': False}}


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    service.call('environment.set', {'strength': 0})
    for identity, x, color in [('subject', -.6, [.1, .2, .2]), ('neighbor', .6, [.3, .3, .3])]:
        service.call('material.add', {'id': identity, 'material': {
            'type': 'emissive', 'base_color': color, 'emission_strength': 1}})
        service.call('entity.add', {'id': identity, 'kind': 'box', 'params': {'size': [.8, .1, .8]},
            'position': [x, 0, 0], 'material': identity})
    try:
        yield service
    finally:
        service.manager.close()


def observations():
    return [
        {'id': 'red', 'kind': 'image_roi', 'roi': [11, 10, 4, 4],
         'metric': 'mean_linear_red', 'bounds': [.59, .61], 'role': 'original_failure'},
        {'id': 'neighbor', 'kind': 'image_roi', 'roi': [25, 10, 4, 4],
         'metric': 'mean_linear_red', 'bounds': [.29, .31], 'role': 'protected_region'},
        {'id': 'neighbor_center', 'entity_id': 'neighbor', 'local_point': [0, 0, 0],
         'expected_world': [.6, 0, 0], 'tolerance_m': .000001, 'role': 'protected_geometry'},
    ]


def patch(value=None):
    return {'target': 'material:subject', 'field': 'base_color', 'value': value or [.6, .2, .2]}


def capture(studio, **extra):
    return studio.call('diagnosis.create', {'observations': observations(), 'render': RENDER, **extra})


def test_native_repair_preserves_source_until_all_observations_pass_then_uses_authoring(studio):
    state = studio.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['subject'],
        'editable_material_ids': ['subject'], 'base_revision': studio.store.source['revision'], 'action_id': 'create'})
    binding = {'session_id': state['session_id'], 'base_revision': state['base_revision'],
               'expected_checkpoint': state['checkpoint_id']}
    diagnosis = capture(studio, authoring=binding)
    assert not diagnosis['baseline']['checks'][0]['passed']
    assert all(row['passed'] for row in diagnosis['baseline']['checks'][1:])
    before = studio.store.snapshot()
    trial = studio.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'], 'patch': patch()})
    assert studio.store.snapshot() == before
    assert trial['passed'] and trial['delta_values']['red'] > .49
    assert trial['compatible_hypotheses'] == diagnosis['remaining_hypotheses']
    assert 'unknown-H' in trial['compatible_hypotheses']
    assert trial['measurement']['prediction_or_target_received'] is False
    with pytest.raises(ValueError, match='belongs to an authoring checkpoint'):
        studio.call('diagnosis.repair', {'diagnosis_id': diagnosis['id'], 'trial_id': trial['id'], 'apply': True})
    request = {'diagnosis_id': diagnosis['id'], 'trial_id': trial['id'], 'apply': True,
               'authoring': {**binding, 'action_id': 'measured-material-repair'}}
    result = studio.call('diagnosis.repair', request)
    assert result['applied'] and all(row['passed'] for row in result['checks'])
    after = studio.store.snapshot()
    assert after['entities'] == before['entities']
    assert after['materials']['neighbor'] == before['materials']['neighbor']
    assert after['materials']['subject']['base_color'] == [.6, .2, .2]
    assert result['application']['checkpoint_id'] != state['checkpoint_id']
    assert result['application']['goal_status'] == 'not_assessed'
    retry = studio.call('diagnosis.repair', request)
    assert retry['idempotent'] and studio.store.snapshot() == after


def test_partial_repair_cannot_hide_a_failed_protected_region(studio):
    # A shared material genuinely affects two surfaces. Fixing the first must
    # not silently drop the second from the original observation universe.
    studio.call('entity.update', {'id': 'neighbor', 'patch': {'material': 'subject'}})
    expected = observations();expected[1]['bounds'] = [.09, .11]
    diagnosis = studio.call('diagnosis.create', {'observations': expected, 'render': RENDER})
    before = studio.store.snapshot()
    trial = studio.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'], 'patch': patch()})
    assert trial['checks'][0]['passed'] and not trial['checks'][1]['passed']
    with pytest.raises(ValueError, match='every original observation'):
        studio.call('diagnosis.repair', {'diagnosis_id': diagnosis['id'], 'trial_id': trial['id'], 'apply': True})
    assert studio.store.snapshot() == before


def test_native_measurement_bytes_and_actual_worker_output_are_bound(studio):
    diagnosis = capture(studio)
    trial = studio.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'], 'patch': patch()})
    raw = next(row for row in trial['measurement']['artifacts'] if row['kind'] == 'linear_exr')
    assert file_sha256(raw['path']) == raw['sha256']
    Path(raw['path']).write_bytes(b'corrupted raw film')
    with pytest.raises(ValueError, match='artifact changed'):
        studio.call('diagnosis.repair', {'diagnosis_id': diagnosis['id'], 'trial_id': trial['id']})


def test_stale_scene_cannot_apply_retained_native_repair(studio):
    diagnosis = capture(studio)
    trial = studio.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'], 'patch': patch()})
    studio.call('material.update', {'id': 'neighbor', 'patch': {'base_color': [.4, .4, .4]}})
    before = studio.store.snapshot()
    with pytest.raises(ValueError, match='Current scene differs'):
        studio.call('diagnosis.repair', {'diagnosis_id': diagnosis['id'], 'trial_id': trial['id'], 'apply': True})
    assert studio.store.snapshot() == before


def test_intervention_domains_protect_edited_meshes_and_match_store_operation(studio):
    source = studio.store.snapshot()
    changed = copy.deepcopy(source)
    candidate = {'target': 'entity:subject', 'field': 'params.size', 'value': [.9, .1, .8]}
    op = patch_operation(source, candidate)
    assert op == {'operation': 'entity.update', 'args': {'id': 'subject', 'patch': {'params': {'size': [.9, .1, .8]}}}}
    apply_intervention(changed, candidate)
    studio.call(op['operation'], op['args'])
    actual = studio.store.snapshot();actual['revision'] = changed['revision']
    assert actual == changed
    for invalid in [
        {'target': 'entity:subject', 'field': 'params.size', 'value': [0, 1, 1]},
        {'target': 'material:subject', 'field': 'base_color', 'value': [float('nan'), 0, 0]},
        {'target': 'entity:subject', 'field': 'id', 'value': 'other'},
        {**candidate, 'true_cause': 'geometry'},
    ]:
        with pytest.raises(ValueError):normalize_patch(source, invalid)
    source['entities'][0]['geometry'] = {'path': 'retained-edit.ply'}
    with pytest.raises(ValueError, match='retained mesh owns'):
        normalize_patch(source, candidate)


def test_legacy_authoring_binding_cannot_be_silently_bypassed(studio):
    state = studio.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['subject'],
        'base_revision': studio.store.source['revision'], 'action_id': 'legacy-owned'})
    binding = {'session_id': state['session_id'], 'base_revision': state['base_revision'],
               'expected_checkpoint': state['checkpoint_id']}
    diagnosis = studio.call('diagnosis.create', {'observations': [
        {'id': 'center', 'entity_id': 'subject', 'local_point': [0, 0, 0],
         'expected_world': [-.7, 0, 0], 'tolerance_m': .000001}], 'authoring': binding})
    trial = studio.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'],
        'patch': {'entity_id': 'subject', 'field': 'position', 'value': [-.7, 0, 0]}})
    with pytest.raises(ValueError, match='belongs to an authoring checkpoint'):
        studio.call('diagnosis.repair', {'diagnosis_id': diagnosis['id'], 'trial_id': trial['id'], 'apply': True})


@pytest.mark.parametrize('owned', [False, True])
def test_committed_repair_recovers_after_receipt_write_interruption(studio, monkeypatch, owned):
    binding = None
    if owned:
        state = studio.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['subject'],
            'base_revision': studio.store.source['revision'], 'action_id': 'crash-owned'})
        binding = {'session_id': state['session_id'], 'base_revision': state['base_revision'],
                   'expected_checkpoint': state['checkpoint_id']}
    request = {'observations': [{'id': 'center', 'entity_id': 'subject', 'local_point': [0, 0, 0],
        'expected_world': [-.7, 0, 0], 'tolerance_m': .000001}]}
    if binding:request['authoring'] = binding
    diagnosis = studio.call('diagnosis.create', request)
    trial = studio.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'],
        'patch': {'entity_id': 'subject', 'field': 'position', 'value': [-.7, 0, 0]}})
    request = {'diagnosis_id': diagnosis['id'], 'trial_id': trial['id'], 'apply': True}
    if binding:request['authoring'] = {**binding, 'action_id': 'crash-repair'}
    original = Diagnosis._publish_repair
    def fail_after_commit(*args, **kwargs):
        raise OSError('simulated interrupted receipt publication')
    monkeypatch.setattr(Diagnosis, '_publish_repair', fail_after_commit)
    with pytest.raises(OSError, match='interrupted receipt'):
        studio.call('diagnosis.repair', request)
    after = studio.store.snapshot()
    assert next(e for e in after['entities'] if e['id'] == 'subject')['position'] == [-.7, 0, 0]
    monkeypatch.setattr(Diagnosis, '_publish_repair', original)
    reopened = StudioService(ProjectStore.open(studio.store.project_dir))
    try:
        result = reopened.call('diagnosis.repair', request)
        assert result['applied'] and result['status'] == 'completed'
        assert reopened.store.snapshot() == after
        assert result['application'].get('recovered') or result['application']['checkpoint_id'] != binding['expected_checkpoint']
        record = json.loads((reopened.store.project_dir / 'history' / 'diagnoses' / diagnosis['id'] / 'record.json').read_text())
        assert 'pending_repair' not in record and len(record['repairs']) == 1
    finally:
        reopened.manager.close()


def test_presented_native_context_binds_camera_time_and_raster(studio):
    studio.call('timeline.key', {'target': 'subject', 'property': 'position', 'time': 0, 'value': [-.6, 0, 0]})
    studio.call('timeline.key', {'target': 'subject', 'property': 'position', 'time': 1, 'value': [-.3, 0, 0]})
    job_id = studio.manager.submit(studio.store.snapshot(), studio.store.project_dir, RENDER['settings'],
        detached=False, camera_override=RENDER['camera'], timeline_override={'time': 1, 'evaluate': True})
    job = studio.manager.wait(job_id, timeout=60)
    assert job['status'] == 'completed'
    expected = [{'id': 'native', 'kind': 'image_roi', 'roi': [0, 0, 40, 24],
                 'metric': 'mean_linear_red', 'bounds': [0, 10]},
                {'id': 'animated', 'entity_id': 'subject', 'local_point': [0, 0, 0],
                 'expected_world': [-.3, 0, 0], 'tolerance_m': .000001}]
    diagnosis = studio.call('diagnosis.create', {'observations': expected, 'context': {'job_id': job_id}})
    assert diagnosis['contract']['render']['camera']['position'] == RENDER['camera']['position']
    assert diagnosis['contract']['render']['time'] == 1
    assert diagnosis['baseline']['measurement']['points']['animated'] == [-.3, 0, 0]
    assert diagnosis['contract']['presented']['raster'] == [40, 24]
    for changed in [{'camera': {'position': [9, 9, 9]}}, {'time': 0}, {'settings': {'width': 20}}]:
        with pytest.raises(ValueError, match='differs from the presented frame'):
            studio.call('diagnosis.create', {'observations': expected, 'context': {'job_id': job_id}, 'render': changed})


def test_same_experiment_cannot_be_relabeled_between_probe_and_plan(studio):
    diagnosis = studio.call('diagnosis.create', {'observations': [
        {'id': 'center', 'entity_id': 'subject', 'local_point': [0, 0, 0],
         'expected_world': [-.7, 0, 0], 'tolerance_m': .000001}]})
    studio.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'],
        'patch': {'entity_id': 'subject', 'field': 'position', 'value': [-.7, 0, 0]}})
    with pytest.raises(ValueError, match='cannot be repeated'):
        studio.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'],
            'patch': {'target': 'entity:subject', 'field': 'position', 'value': [-.7, 0, 0]}})
    planned = studio.call('diagnosis.plan', {'diagnosis_id': diagnosis['id'], 'interventions': [
        {'id': 'renamed', 'patch': {'entity_id': 'subject', 'field': 'position', 'value': [-.7, 0, 0]},
         'measurement_id': 'center', 'axis': 1}]})
    assert planned['selected'] is None and planned['evaluated'][0]['admissible'] is False


def test_legacy_retained_source_cannot_be_replaced_after_capture(studio):
    diagnosis = studio.call('diagnosis.create', {'observations': [
        {'id': 'center', 'entity_id': 'subject', 'local_point': [0, 0, 0],
         'expected_world': [-.7, 0, 0], 'tolerance_m': .000001}]})
    path = studio.store.project_dir / 'history/diagnoses' / diagnosis['id'] / 'source.json'
    changed = json.loads(path.read_text());changed['entities'][0]['position'] = [50, 0, 0]
    path.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match='source bytes changed'):
        studio.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'],
            'patch': {'entity_id': 'subject', 'field': 'position', 'value': [-.7, 0, 0]}})


def test_presented_frame_with_animation_disabled_keeps_authored_pose(studio):
    studio.call('timeline.key', {'target': 'subject', 'property': 'position', 'time': 0, 'value': [-.6, 0, 0]})
    studio.call('timeline.key', {'target': 'subject', 'property': 'position', 'time': 1, 'value': [-.3, 0, 0]})
    studio.call('entity.update', {'id': 'subject', 'patch': {'position': [-.8, 0, 0]}})
    job_id = studio.manager.submit(studio.store.snapshot(), studio.store.project_dir, RENDER['settings'],
        detached=False, camera_override=RENDER['camera'], timeline_override={'time': 1, 'evaluate': False})
    assert studio.manager.wait(job_id, timeout=60)['status'] == 'completed'
    diagnosis = studio.call('diagnosis.create', {'context': {'job_id': job_id}, 'observations': [
        {'id': 'native', 'kind': 'image_roi', 'roi': [0, 0, 40, 24], 'metric': 'mean_linear_red', 'bounds': [0, 10]},
        {'id': 'authored', 'entity_id': 'subject', 'local_point': [0, 0, 0],
         'expected_world': [-.8, 0, 0], 'tolerance_m': .000001}]})
    assert diagnosis['contract']['render']['evaluate'] is False
    assert diagnosis['baseline']['measurement']['points']['authored'] == [-.8, 0, 0]
    assert all(c['passed'] for c in diagnosis['baseline']['checks'])


def required_view(studio, *, time=None):
    view = {'id': 'required_front', 'camera': copy.deepcopy(RENDER['camera'])}
    if time is not None:
        view['time'] = time
    studio.call('render.set', {'patch': RENDER['settings']})
    studio.call('workflow.configure', {'new_goal': True, 'goal': {
        'intent': 'Repair the required subject observation while preserving the neighboring plate',
        'profile': 'generic', 'required_parts': ['subject', 'neighbor'], 'views': [view],
        'observation_settings': {key: RENDER['settings'][key] for key in
                                 ('width', 'height', 'spp', 'denoise')}},
        'criteria': [{'id': 'required.native-view', 'kind': 'views', 'required': True}]})
    state = studio.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['subject'],
        'editable_material_ids': ['subject'], 'base_revision': studio.store.source['revision'],
        'action_id': 'own-required-view-source'})
    binding = {'session_id': state['session_id'], 'base_revision': state['base_revision'],
               'expected_checkpoint': state['checkpoint_id']}
    return state, binding


def test_workflow_native_view_binds_owned_diagnosis_and_repairs_original_source(studio):
    state, binding = required_view(studio)
    before = studio.store.snapshot()
    observed = studio.call('workflow.observe')
    assert observed['status'] == 'completed' and len(observed['job_ids']) == 1
    job = studio.job(observed['job_ids'][0])
    output = Path(job['output_dir'])
    requested = json.loads((output / 'requested_source.json').read_text())
    frame = json.loads((output / 'frame.json').read_text())
    assert requested == before and studio.store.snapshot() == before
    assert job['input_basis'] == state['checkpoint']['basis']
    assert 'timeline_override' not in job
    assert requested['camera'] == before['camera'] != frame['camera']
    assert frame['camera']['position'] == RENDER['camera']['position']
    assert studio.call('workflow.observe')['job_ids'] == []

    diagnosis = studio.call('diagnosis.create', {'context': {'job_id': job['id'],
        'image_sha256': file_sha256(output / 'frame.png')}, 'observations': observations(),
        'authoring': binding})
    assert diagnosis['contract']['original_current_basis'] == state['checkpoint']['basis']
    assert diagnosis['contract']['render']['camera'] == frame['camera']
    assert not diagnosis['baseline']['checks'][0]['passed']
    assert all(row['passed'] for row in diagnosis['baseline']['checks'][1:])
    trial = studio.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'], 'patch': patch()})
    assert trial['passed'] and studio.store.snapshot() == before
    assert trial['measurement']['prediction_or_target_received'] is False

    # Reopen the ordinary service before application, consuming only the
    # retained job, diagnosis and authoring ledger from the first service.
    studio.manager.close()
    reopened = StudioService(ProjectStore.open(studio.store.project_dir))
    try:
        result = reopened.call('diagnosis.repair', {'diagnosis_id': diagnosis['id'],
            'trial_id': trial['id'], 'apply': True,
            'authoring': {**binding, 'action_id': 'repair-required-view'}})
        assert result['applied'] and all(row['passed'] for row in result['checks'])
        after = reopened.store.snapshot()
        assert after['camera'] == before['camera']
        assert after['timeline'] == before['timeline']
        assert after['workflow'] == before['workflow']
        assert after['entities'] == before['entities']
        assert after['materials']['neighbor'] == before['materials']['neighbor']
        assert after['materials']['subject']['base_color'] == [.6, .2, .2]
        assert result['application']['checkpoint_id'] != state['checkpoint_id']
        assert result['application']['goal_status'] == 'not_assessed'
        refreshed = reopened.call('workflow.observe')
        assert len(refreshed['job_ids']) == 1 and refreshed['job_ids'] != observed['job_ids']
        assert reopened.store.snapshot() == after
    finally:
        reopened.manager.close()


@pytest.mark.parametrize('view_time, expected_position', [(0, [-.6, 0, 0]), (1, [-.3, 0, 0])])
def test_workflow_explicit_view_time_preserves_authored_checkpoint_and_pose(studio, view_time, expected_position):
    studio.call('timeline.key', {'target': 'subject', 'property': 'position', 'time': 0, 'value': [-.6, 0, 0]})
    studio.call('timeline.key', {'target': 'subject', 'property': 'position', 'time': 1, 'value': [-.3, 0, 0]})
    studio.call('entity.update', {'id': 'subject', 'patch': {'position': [-.8, 0, 0]}})
    studio.call('timeline.set', {'time': .25, 'evaluate': False})
    state, binding = required_view(studio, time=view_time)
    before = studio.store.snapshot()
    observed = studio.call('workflow.observe')
    assert len(observed['job_ids']) == 1
    job = studio.job(observed['job_ids'][0]);output = Path(job['output_dir'])
    requested = json.loads((output / 'requested_source.json').read_text())
    snapshot = json.loads((output / 'snapshot.json').read_text())
    assert requested == before and studio.store.snapshot() == before
    assert job['input_basis'] == state['checkpoint']['basis']
    assert job['timeline_override'] == {'time': view_time, 'evaluate': True}
    assert requested['timeline']['time'] == .25 and requested['timeline']['evaluate'] is False
    assert snapshot['timeline']['time'] == view_time and snapshot['timeline']['evaluate'] is True
    assert next(entity for entity in snapshot['entities'] if entity['id'] == 'subject')['position'] == expected_position
    expected = [{'id': 'native', 'kind': 'image_roi', 'roi': [0, 0, 40, 24],
                 'metric': 'mean_linear_red', 'bounds': [0, 10]},
                {'id': 'evaluated_subject', 'entity_id': 'subject', 'local_point': [0, 0, 0],
                 'expected_world': expected_position, 'tolerance_m': .000001}]
    diagnosis = studio.call('diagnosis.create', {'context': {'job_id': job['id'],
        'image_sha256': file_sha256(output / 'frame.png')}, 'observations': expected, 'authoring': binding})
    assert diagnosis['contract']['original_current_basis'] == state['checkpoint']['basis']
    assert diagnosis['contract']['render']['time'] == view_time
    assert diagnosis['contract']['render']['evaluate'] is True
    assert diagnosis['baseline']['measurement']['points']['evaluated_subject'] == expected_position
    assert all(row['passed'] for row in diagnosis['baseline']['checks'])
    assert studio.call('workflow.observe')['job_ids'] == []
    assert studio.store.snapshot() == before
