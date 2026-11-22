"""The native harness measures real retained material coordinates and inputs."""
import importlib.util
from pathlib import Path

import numpy as np
import pytest

from imaginery.authoring_geometry import _read
from imaginery.service import StudioService
from imaginery.store import ProjectStore


SCRIPT = Path(__file__).resolve().parents[1] / 'tools' / 'qualify_surface_domain_v051.py'
spec = importlib.util.spec_from_file_location('surface_domain_qualification', SCRIPT)
harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)


def test_actual_compass_original_region_verifier_survives_operations_and_rejects_material_change(tmp_path):
    output = tmp_path / 'proof'
    output.mkdir()
    service = StudioService(ProjectStore.create(output / 'project', 'Harness source mechanism test'))
    try:
        inputs = harness.patterns(service.store.project_dir, output)
        assert inputs['font']['sha256'] == '57f73e11f51999432bf7ab22ce55b6f945d5eca1bf824404cfa9ec2e3718c84e'
        assert Path(inputs['font']['path']).is_relative_to(service.store.project_dir)
        for row in inputs['generation_inputs']:
            assert Path(row['path']).is_file()
        state = service.call('authoring.produce', {'producer': 'procedural',
            'producer_args': harness.load(harness.SPEC)})['authoring']
        state = harness.edit(service, output, state, 'material', patches=[{
            'target': 'material:survey-material-dial', 'patch': {'textures': inputs['textures']}}])
        part = harness.target(service.store.snapshot())['geometry']
        value = _read(part, service.store.project_dir)
        top = np.flatnonzero(np.all(value['vertices'][value['faces'], 2] == value['vertices'][:, 2].max(), axis=1))
        centers = value['vertices'][value['faces'][top]].mean(axis=1)
        selected = top[np.linalg.norm(centers[:, :2] - [.035, -.03], axis=1) < .014].tolist()
        assert selected
        state = harness.edit(service, output, state, 'bind', surface_domains=[{
            'entity_id': harness.DIAL, 'part_id': part['id'], 'expected_mesh_sha256': value['sha256'],
            'uv_units': 'metres', 'metre_scale': [1, 1]}])
        harness.establish_probes(service, output, selected)
        state = harness.edit(service, output, state, 'atlas', uv_atlas=[{
            'entity_id': harness.DIAL, 'part_id': part['id'], 'expected_mesh_sha256': value['sha256']}])
        atlas = harness.measure_detail(service, output, 'atlas')
        assert atlas['passed'] and len(atlas['probes']) == 128
        assert atlas['history_depth'] == 1
        source = service.store.snapshot()
        before = _read(harness.target(source)['geometry'], service.store.project_dir)
        _, ancestry, _ = harness.domain_chain(source, service.store.project_dir,
                                               dict(np.load(output / 'bound-dial.npz')))
        state = harness.edit(service, output, state, 'refine', topology_refinements=[{
            'entity_id': harness.DIAL, 'part_id': part['id'], 'expected_mesh_sha256': before['sha256'],
            'face_indices': np.flatnonzero(np.isin(ancestry, selected)).tolist(),
            'max_surface_error_m': harness.LIMITS['surface_error_m']}])
        refined = _read(harness.target(service.store.snapshot())['geometry'], service.store.project_dir)
        state = harness.edit(service, output, state, 'brush', geometry_brushes=[{
            'entity_id': harness.DIAL, 'part_id': part['id'], 'expected_mesh_sha256': refined['sha256'],
            'space': 'entity_local', 'center_m': [.035, -.03, .0285], 'radius_m': .014,
            'displacement_m': [0, 0, .0015], 'falloff': 'smoothstep',
            'protected_vertex_indices': list(range(len(before['vertices'])))}])
        sculpted = harness.measure_detail(service, output, 'sculpted')
        assert sculpted['passed'] and sculpted['history_depth'] == 2
        assert any(not row['protected_region'] for row in sculpted['probes'])
        assert any(row['protected_region'] for row in sculpted['probes'])
        harness.edit(service, output, state, 'wrong-material-transform', patches=[{
            'target': 'material:survey-material-dial',
            'patch': {'textures': {'base_color': {'uv_scale': [3, 3]}}}}])
        with pytest.raises(AssertionError, match='pinned_material_maps_retained'):
            harness.measure_detail(service, output, 'rejected')
        assert not harness.load(output / 'rejected-detail-measurement.json')['checks']['pinned_material_maps_retained']
    finally:
        service.manager.close()
