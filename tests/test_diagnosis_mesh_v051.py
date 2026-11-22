"""Real native retained-surface interventions and content-bound repair writers."""
import copy
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from imaginery.authoring_geometry import _read
from imaginery.capabilities import ToolFactory
from imaginery.diagnosis_interventions import (
    apply_intervention, canonical_intervention_source_hash, normalize_patch, patch_operation)
from imaginery.meshes import write_ply
from imaginery.provenance import file_sha256, freeze_source
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json, digest, empty_project


CAMERA = {'position': [0, -3, 0], 'target': [0, 0, 0], 'up': [0, 0, 1], 'fov': 40}
RENDER = {'camera': CAMERA, 'settings': {'width': 32, 'height': 32, 'spp': 4,
    'seed': 173, 'max_depth': 2, 'batch_spp': 4, 'backend': 'mitsuba', 'device': 'cpu', 'denoise': False}}


def source_scene(root):
    root.mkdir(parents=True, exist_ok=True)
    vertices = [[-.7, 0, -.7], [.7, 0, -.7], [.7, 0, .7], [-.7, 0, .7]]
    faces = [[0, 1, 2], [0, 2, 3]]
    uv = [[.05, .05], [.45, .05], [.45, .95], [.05, .95]]
    write_ply(root / 'surface.ply', vertices, faces, [[0, -1, 0]] * 4, uv)
    texture = np.zeros((16, 32, 3), dtype=np.uint8); texture[:, :16, 0] = 255; texture[:, 16:, 1] = 255
    Image.fromarray(texture).save(root / 'texture.png')
    source = empty_project('Native retained surface diagnosis')
    source['materials']['default'].update(type='emissive', base_color=[0, 0, 0],
        textures={'emission': {'path': 'texture.png', 'filter': 'nearest', 'wrap': 'clamp', 'color_space': 'linear'}})
    source['entities'] = [{'id': 'surface', 'kind': 'mesh', 'name': 'Surface', 'material': 'default',
        'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'visible': True, 'params': {},
        'geometry': {'path': 'surface.ply', 'artifact_sha256': file_sha256(root / 'surface.ply')}}]
    source['environment'].update(type='constant', color=[0, 0, 0], strength=0)
    source['lights'] = []; source['camera'].update(CAMERA)
    return source


def edits(source, root):
    arrays = _read(source['entities'][0]['geometry'], root)
    common = {'expected_mesh_sha256': arrays['sha256'], 'vertex_indices': [0, 1, 2, 3]}
    return {
        'vertices': {'target': 'entity:surface', 'field': 'geometry.vertices',
                     'value': {**common, 'positions_m': (arrays['vertices'] + [1.8, 0, 0]).tolist()}},
        'uv': {'target': 'entity:surface', 'field': 'geometry.uv',
               'value': {**common, 'uv': (arrays['uv'] + [.5, 0]).tolist()}},
        'atlas': {'target': 'entity:surface', 'field': 'geometry.uv_atlas',
                  'value': {'expected_mesh_sha256': arrays['sha256'], 'padding': .02}},
    }


def test_normalization_neither_writes_nor_relabels_equivalent_mesh_edits(tmp_path):
    source = source_scene(tmp_path)
    patch = edits(source, tmp_path)['vertices']
    canonical = normalize_patch(source, patch, root=tmp_path)
    permuted = copy.deepcopy(patch)
    permuted['value']['vertex_indices'] = [3, 1, 0, 2]
    permuted['value']['positions_m'] = [patch['value']['positions_m'][i] for i in [3, 1, 0, 2]]
    assert normalize_patch(source, permuted, root=tmp_path) == canonical
    sparse = copy.deepcopy(patch)
    sparse['value']['vertex_indices'] = [0, 1]
    sparse['value']['positions_m'] = [patch['value']['positions_m'][0], [.7, 0, -.7]]
    sparse['value']['protected_vertex_indices'] = [1, 2, 3]
    bare = copy.deepcopy(sparse); bare['value']['vertex_indices'] = [0]
    bare['value']['positions_m'] = [patch['value']['positions_m'][0]]
    bare['value'].pop('protected_vertex_indices')
    assert normalize_patch(source, sparse, root=tmp_path) == normalize_patch(source, bare, root=tmp_path)
    assert not (tmp_path / 'geometry' / 'authoring').exists()
    with pytest.raises(ValueError, match='retained project root'):
        normalize_patch(source, patch)


@pytest.mark.parametrize('field,key', [('vertices', 'geometry_edits'), ('uv', 'uv_edits'), ('atlas', 'uv_atlas')])
def test_mesh_dispatch_is_an_ordinary_authoring_operation(tmp_path, field, key):
    source = source_scene(tmp_path)
    patch = edits(source, tmp_path)[field]
    operation = patch_operation(source, patch, root=tmp_path)
    assert operation['operation'] == 'authoring.edit'
    assert set(operation['args']) == {key}
    assert operation['args'][key][0]['entity_id'] == 'surface'
    assert operation['args'][key][0]['expected_mesh_sha256'] == file_sha256(tmp_path / 'surface.ply')


@pytest.mark.parametrize('mutation,match', [
    ({'expected_mesh_sha256': '0' * 64}, 'stale'),
    ({'vertex_indices': [0, 0]}, 'duplicates'),
    ({'vertex_indices': [True]}, 'integer'),
    ({'positions_m': [[0, 0, float('inf')]] * 4}, 'finite'),
    ({'protected_vertex_indices': [1]}, 'protected'),
])
def test_invalid_retained_intervention_leaves_mesh_and_source_intact(tmp_path, mutation, match):
    source = source_scene(tmp_path); before = copy.deepcopy(source)
    patch = edits(source, tmp_path)['vertices']; patch['value'].update(mutation)
    payload = (tmp_path / 'surface.ply').read_bytes()
    with pytest.raises(ValueError, match=match):
        apply_intervention(source, patch, root=tmp_path)
    assert source == before and (tmp_path / 'surface.ply').read_bytes() == payload
    assert not (tmp_path / 'geometry' / 'authoring').exists()


@pytest.mark.parametrize('name', ['vertices', 'uv', 'atlas'])
def test_canonical_candidate_identity_binds_complete_source_and_payloads_across_private_roots(tmp_path, name):
    origin = tmp_path / 'origin'; source = source_scene(origin)
    patch = edits(source, origin)[name]
    identities = []
    for folder in [tmp_path / 'private-a', tmp_path / 'private-b']:
        retained = freeze_source(source, origin, folder)
        candidate = retained['source']
        apply_intervention(candidate, patch, root=folder)
        identities.append(canonical_intervention_source_hash(candidate, folder))
        altered = copy.deepcopy(candidate); altered['entities'][0]['name'] = 'undeclared change'
        assert canonical_intervention_source_hash(altered, folder) != identities[-1]
    assert identities[0] == identities[1]
    files = sorted(p.relative_to(origin).as_posix() for p in origin.rglob('*') if p.is_file())
    assert files == ['surface.ply', 'texture.png']
    texture = candidate['materials']['default']['textures']['emission']['path']
    Path(texture).write_bytes(Path(texture).read_bytes() + b'changed')
    assert canonical_intervention_source_hash(candidate, folder) != identities[-1]


def test_canonical_identity_covers_nested_dependency_relationships_and_aliases(tmp_path):
    origin = tmp_path / 'origin'; source = source_scene(origin)
    atomic_json(origin / 'nested.json', {'path': 'texture.png', 'note': 'keep every unrelated field',
        'sha256': file_sha256(origin / 'texture.png'), 'bytes': (origin / 'texture.png').stat().st_size})
    source['annotations'] = [{'path': 'nested.json'}]
    first = freeze_source(source, origin, tmp_path / 'first')
    second = freeze_source(first['source'], tmp_path / 'first', tmp_path / 'second')
    a = canonical_intervention_source_hash(first['source'], tmp_path / 'first')
    b = canonical_intervention_source_hash(second['source'], tmp_path / 'second')
    assert a == b
    nested = Path(second['source']['annotations'][0]['path'])
    value = json.loads(nested.read_text()); value['note'] = 'changed unrelated field'; atomic_json(nested, value)
    assert canonical_intervention_source_hash(second['source'], tmp_path / 'second') != b


@pytest.fixture(scope='module')
def native_mesh_probes(tmp_path_factory):
    folder = tmp_path_factory.mktemp('native-mesh-diagnosis'); root = folder / 'project'
    source = source_scene(root); store = ProjectStore.create(root, source=source)
    path = folder / 'source.json'; atomic_json(path, store.snapshot())
    before = {str(p): file_sha256(p) for p in root.rglob('*') if p.is_file()}
    request = {'source': str(path), 'project_dir': str(root), 'patch': None,
        'points': [{'id': 'origin', 'entity_id': 'surface', 'local_point': [0, 0, 0]}],
        'measurements': [{'id': 'red', 'roi': [14, 14, 4, 4], 'metric': 'mean_linear_red'},
                         {'id': 'green', 'roi': [14, 14, 4, 4], 'metric': 'mean_linear_green'}],
        'render': RENDER, 'output_dir': str(folder / 'baseline')}
    factory = ToolFactory(store); worker = Path(__file__).resolve().parents[1] / 'app/imaginery/diagnosis_render_worker.py'
    results = {}
    for name, patch in [('baseline', None), *edits(source, root).items()]:
        current = {**request, 'patch': patch, 'output_dir': str(folder / name)}
        output, receipt = factory._run(worker, current, timeout=120, resources={'cpu': 2, 'ram_bytes': 1500000000})
        results[name] = {'output': output, 'receipt': receipt, 'request': current}
    return {'folder': folder, 'store': store, 'source': source, 'before': before, 'results': results}


def test_actual_native_mesh_shape_and_uv_change_rendered_observations(native_mesh_probes):
    results = native_mesh_probes['results']; original = results['baseline']['output']['values']
    assert original['red'] > .99 and original['green'] < .001
    assert results['vertices']['output']['values']['red'] < .001
    assert results['uv']['output']['values']['green'] > .99
    assert results['uv']['output']['values']['red'] < .001
    assert results['atlas']['output']['intervention_measurements'][0]['source_faces_covered_once']
    assert all(row['output']['points']['origin'] == [0, 0, 0] for row in results.values())


def test_native_candidate_assets_never_touch_live_or_retained_input(native_mesh_probes):
    data = native_mesh_probes
    for path, sha in data['before'].items():
        assert file_sha256(path) == sha
    assert not (data['store'].project_dir / 'geometry' / 'authoring').exists()
    for name in ('vertices', 'uv', 'atlas'):
        result = data['results'][name]; output = result['output']; directory = Path(result['request']['output_dir'])
        assert output['intervention_measurements'][0]['after_sha256'] != output['intervention_measurements'][0]['before_sha256']
        assert any('geometry/authoring' in row['path'] for row in output['artifacts'])
        for row in output['artifacts']:
            assert Path(row['path']).is_relative_to(directory)
            assert file_sha256(row['path']) == row['sha256']
        candidate = json.loads((directory / 'source.json').read_text())
        assert digest(candidate) == output['intervened_source_sha256']


def test_worker_candidate_can_be_verified_independently_with_actual_payload_bytes(native_mesh_probes):
    data = native_mesh_probes
    for name in ('vertices', 'uv', 'atlas'):
        result = data['results'][name]
        verification = data['folder'] / 'verification' / name
        retained = freeze_source(data['store'].snapshot(), data['store'].project_dir, verification)
        apply_intervention(retained['source'], result['request']['patch'], root=verification)
        expected = canonical_intervention_source_hash(retained['source'], verification)
        assert expected == result['output']['intervened_canonical_sha256']


def test_public_diagnosis_uv_repair_uses_the_owned_writer_and_exact_measured_mesh(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    root = tmp_path / 'project'; source = source_scene(root)
    service = StudioService(ProjectStore.create(root, source=source))
    try:
        state = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['surface'],
            'base_revision': service.store.source['revision'], 'action_id': 'native-uv-owner'})
        binding = {'session_id': state['session_id'], 'base_revision': state['base_revision'],
                   'expected_checkpoint': state['checkpoint_id']}
        diagnosis = service.call('diagnosis.create', {'render': RENDER, 'authoring': binding, 'observations': [
            {'id': 'green', 'kind': 'image_roi', 'roi': [14, 14, 4, 4], 'metric': 'mean_linear_green', 'bounds': [.99, 1.01]},
            {'id': 'origin', 'entity_id': 'surface', 'local_point': [0, 0, 0], 'expected_world': [0, 0, 0], 'tolerance_m': .000001}]})
        before = service.store.snapshot(); patch = edits(before, root)['uv']
        trial = service.call('diagnosis.probe', {'diagnosis_id': diagnosis['id'], 'patch': patch})
        assert trial['passed'] and service.store.snapshot() == before
        request = {'diagnosis_id': diagnosis['id'], 'trial_id': trial['id'], 'apply': True,
                   'authoring': {**binding, 'action_id': 'native-uv-apply'}}
        result = service.call('diagnosis.repair', request)
        actual = _read(service.store.snapshot()['entities'][0]['geometry'], root)
        assert result['applied']
        assert actual['sha256'] == result['measurement']['intervention_measurements'][0]['after_sha256']
        assert result['application']['uv_measurements'][0]['positions_unchanged']
        assert service.store.snapshot()['materials'] == before['materials']
        assert service.call('diagnosis.repair', request)['idempotent']
    finally:
        service.manager.close()
