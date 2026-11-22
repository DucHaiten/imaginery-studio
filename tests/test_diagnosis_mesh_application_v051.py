"""Public native mesh trials and checkpoint-owned application over actual PLYs."""
import copy
from pathlib import Path

import numpy as np
import pytest

from imaginery.authoring_geometry import _read
from imaginery.diagnosis import Diagnosis
from imaginery.meshes import write_ply
from imaginery.provenance import file_sha256
from imaginery.service import StudioService, tool_definitions
from imaginery.store import ProjectStore, empty_project


RENDER = {'camera': {'position': [0, -3, 0], 'target': [0, 0, 0],
                     'up': [0, 0, 1], 'fov': 40},
          'settings': {'width': 40, 'height': 24, 'spp': 4, 'seed': 731,
                       'backend': 'mitsuba', 'device': 'cpu', 'max_depth': 2,
                       'denoise': False}}


@pytest.fixture
def mesh_studio(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    root = tmp_path / 'project'; root.mkdir()
    vertices = [[-.4, 0, -.4], [.4, 0, -.4], [.4, 0, .4], [-.4, 0, .4]]
    faces = [[0, 1, 2], [0, 2, 3]]
    uv = [[0, 0], [1, 0], [1, 1], [0, 1]]
    source = empty_project('Native editable surface application')
    source['environment']['strength'] = 0
    source['entities'] = []
    for identity, x, level in [('subject', -.6, .4), ('neighbor', .6, .3)]:
        write_ply(root / (identity + '.ply'), vertices, faces, uv=uv)
        source['materials'][identity] = {'type': 'emissive', 'base_color': [level] * 3,
                                         'emission_strength': 1}
        source['entities'].append({'id': identity, 'name': identity, 'kind': 'mesh',
            'material': identity, 'position': [x, 0, 0], 'rotation': [0, 0, 0],
            'scale': [1, 1, 1], 'visible': True, 'parent': None, 'params': {},
            'tags': [], 'geometry': {'path': identity + '.ply'}})
    service = StudioService(ProjectStore.create(root, source=source))
    try:
        yield service
    finally:
        service.manager.close()


def capture(service, kind, *, owned=True):
    before = service.store.snapshot()
    original = _read(before['entities'][0]['geometry'], service.store.project_dir)
    state = None; binding = None
    if owned:
        state = service.call('authoring.create', {'producer': 'manual',
            'owned_entity_ids': ['subject'], 'base_revision': before['revision'],
            'action_id': 'own-surface'})
        binding = {key: state[key] for key in ('session_id', 'base_revision')}
        binding['expected_checkpoint'] = state['checkpoint_id']
    expected = [0, .001] if kind == 'vertices' else [.39, .41]
    observations = [
        {'id': 'subject_roi', 'kind': 'image_roi', 'roi': [11, 10, 4, 4],
         'metric': 'mean_linear_red', 'bounds': expected},
        {'id': 'neighbor_roi', 'kind': 'image_roi', 'roi': [25, 10, 4, 4],
         'metric': 'mean_linear_red', 'bounds': [.29, .31]},
        {'id': 'neighbor_anchor', 'entity_id': 'neighbor', 'local_point': [0, 0, 0],
         'expected_world': [.6, 0, 0], 'tolerance_m': .000001}]
    request = {'observations': observations, 'render': RENDER}
    if binding: request['authoring'] = binding
    diagnosis = service.call('diagnosis.create', request)
    value = {'expected_mesh_sha256': original['sha256']}
    if kind == 'vertices':
        value.update(vertex_indices=[0, 1, 2, 3],
                     positions_m=(original['vertices'] + [-1.6, 0, 0]).tolist())
    elif kind == 'uv':
        value.update(vertex_indices=[0, 1, 2, 3],
                     uv=[[.05, .05], [.95, .05], [.95, .95], [.05, .95]])
    else:
        value['padding'] = .08
    patch = {'target': 'entity:subject', 'field': 'geometry.' + kind, 'value': value}
    return before, original, state, binding, diagnosis, patch


@pytest.mark.parametrize('kind', ['vertices', 'uv', 'uv_atlas'])
def test_native_surface_probe_applies_only_exact_measured_owned_bytes(mesh_studio, kind):
    service = mesh_studio
    before, original, state, binding, diagnosis, patch = capture(service, kind)
    assert diagnosis['baseline']['checks'][0]['passed'] == (kind != 'vertices')
    original_payload = (service.store.project_dir / 'subject.ply').read_bytes()
    trial = service.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'], 'patch': patch})
    assert trial['passed'] and service.store.snapshot() == before
    assert (service.store.project_dir / 'subject.ply').read_bytes() == original_payload
    assert not (service.store.project_dir / 'geometry' / 'authoring').exists()
    request = {'diagnosis_id': diagnosis['id'], 'trial_id': trial['id'], 'apply': True,
               'authoring': {**binding, 'action_id': 'apply-surface'}}
    applied = service.call('diagnosis.repair', request)
    assert applied['applied'] and all(row['passed'] for row in applied['checks'])
    after = service.store.snapshot()
    assert after['entities'][1] == before['entities'][1]
    assert after['materials'] == before['materials']
    actual = _read(after['entities'][0]['geometry'], service.store.project_dir)
    measured = applied['measurement']['intervention_measurements'][0]
    assert actual['sha256'] == measured['after_sha256']
    assert applied['applied_intervention_meshes'][0]['after_sha256'] == actual['sha256']
    assert applied['application']['session_id'] == state['session_id']
    assert (service.store.project_dir / 'subject.ply').read_bytes() == original_payload
    if kind == 'vertices':
        assert np.array_equal(actual['faces'], original['faces'])
        assert np.array_equal(actual['uv'], original['uv'])
    elif kind == 'uv':
        assert np.array_equal(actual['vertices'], original['vertices'])
        assert np.array_equal(actual['faces'], original['faces'])
        assert np.array_equal(actual['normals'], original['normals'])
    else:
        correspondence = measured['face_sources']
        assert np.array_equal(actual['vertices'][actual['faces']],
                              original['vertices'][original['faces'][correspondence]])
    page = service.call('authoring.read', {'session_id': state['session_id'],
        'geometry': {'entity_id': 'subject', 'include_uv': True}})['geometry']
    assert page['uv'] == actual['uv'][page['vertex_indices']].tolist()
    replay = service.call('diagnosis.repair', request)
    assert replay['idempotent'] and service.store.snapshot() == after


def test_mesh_probe_cannot_apply_without_authoring_owner(mesh_studio):
    service = mesh_studio
    before, _, _, _, diagnosis, patch = capture(service, 'vertices', owned=False)
    trial = service.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'], 'patch': patch})
    with pytest.raises(ValueError, match='owning authoring checkpoint'):
        service.call('diagnosis.repair', {'diagnosis_id': diagnosis['id'],
            'trial_id': trial['id'], 'apply': True})
    assert service.store.snapshot() == before
    assert not (service.store.project_dir / 'geometry' / 'authoring').exists()


def test_surface_repair_recovers_same_mesh_after_publication_interruption(mesh_studio, monkeypatch):
    service = mesh_studio
    _, _, _, binding, diagnosis, patch = capture(service, 'uv')
    trial = service.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'], 'patch': patch})
    request = {'diagnosis_id': diagnosis['id'], 'trial_id': trial['id'], 'apply': True,
               'authoring': {**binding, 'action_id': 'recover-surface'}}
    original = Diagnosis._publish_repair
    def interrupt(*args, **kwargs):
        raise OSError('interrupted surface receipt publication')
    monkeypatch.setattr(Diagnosis, '_publish_repair', interrupt)
    with pytest.raises(OSError, match='interrupted surface'):
        service.call('diagnosis.repair', request)
    committed = service.store.snapshot()
    mesh_path = service.store.resolve(committed['entities'][0]['geometry']['path'])
    exact_sha = file_sha256(mesh_path)
    monkeypatch.setattr(Diagnosis, '_publish_repair', original)
    reopened = StudioService(ProjectStore.open(service.store.project_dir))
    try:
        result = reopened.call('diagnosis.repair', request)
        assert result['applied'] and result['applied_intervention_meshes'][0]['after_sha256'] == exact_sha
        assert reopened.store.snapshot() == committed
    finally:
        reopened.manager.close()


def test_uv_tools_are_discoverable_with_same_owned_action_contract():
    tools = {item['name']: item['inputSchema'] for item in tool_definitions()}
    for name in ('authoring_edit', 'authoring_step'):
        assert {'uv_edits', 'uv_atlas'} <= set(tools[name]['properties'])
        assert {'session_id', 'base_revision', 'expected_checkpoint', 'action_id'} <= set(tools[name]['required'])
    assert 'include_uv' in tools['authoring_read']['properties']['geometry']['properties']
