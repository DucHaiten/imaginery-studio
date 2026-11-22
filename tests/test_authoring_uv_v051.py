"""Actual retained UV edits, seam correspondence and ordinary ownership gates."""
import copy
import json
from pathlib import Path

import numpy as np
import pytest

from imaginery.authoring_geometry import _read
from imaginery.authoring_uv import apply_uv_atlas, apply_uv_edits
from imaginery.meshes import write_ply
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.store import ProjectStore, RevisionConflict, empty_project


def surface_source(root, *, multipart=False, inline=False):
    root.mkdir(parents=True, exist_ok=True)
    vertices = [[-.7, 0, -.7], [.7, 0, -.7], [.7, 0, .7], [-.7, 0, .7]]
    faces = [[0, 1, 2], [0, 2, 3]]
    normals = [[0, -1, 0]] * 4
    uv = [[.05, .05], [.45, .05], [.45, .95], [.05, .95]]
    write_ply(root / 'surface.ply', vertices, faces, normals, uv)
    write_ply(root / 'other.ply', [[3, 0, 0], [4, 0, 0], [3, 0, 1]], [[0, 1, 2]])
    source = empty_project('Editable UV source')
    part = {'path': 'surface.ply', 'artifact_sha256': file_sha256(root / 'surface.ply')}
    geometry = {'parts': [{**part, 'id': 'front'}, {'id': 'other', 'path': 'other.ply'}], 'render_parts': True} if multipart else part
    source['entities'] = [{'id': 'surface', 'kind': 'mesh', 'name': 'Surface', 'material': 'default',
        'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'visible': True,
        'params': {'source_mesh': {'vertices': vertices, 'faces': faces, 'normals': normals, 'uv': uv}} if inline else {},
        'geometry': geometry}]
    source['camera'].update(position=[0, -3, 0], target=[0, 0, 0], up=[0, 0, 1], fov=40)
    return source


def uv_edit(source, root, *, multipart=False):
    part = source['entities'][0]['geometry']['parts'][0] if multipart else source['entities'][0]['geometry']
    original = _read(part, root)
    return {'entity_id': 'surface', 'part_id': 'front' if multipart else None,
            'vertex_indices': [0, 1, 2, 3], 'uv': (original['uv'] + [.5, 0]).tolist(),
            'expected_mesh_sha256': original['sha256']}


def test_uv_edit_preserves_exact_geometry_and_unselected_parts(tmp_path):
    source = surface_source(tmp_path, multipart=True)
    before = copy.deepcopy(source); payload = (tmp_path / 'surface.ply').read_bytes()
    original = _read(source['entities'][0]['geometry']['parts'][0], tmp_path)
    result = apply_uv_edits(source, tmp_path, [uv_edit(source, tmp_path, multipart=True)])
    after = _read(result['source']['entities'][0]['geometry']['parts'][0], tmp_path)
    assert source == before and (tmp_path / 'surface.ply').read_bytes() == payload
    for key in ('vertices', 'faces', 'normals'):
        assert np.array_equal(after[key], original[key])
    assert not np.array_equal(after['uv'], original['uv'])
    assert result['source']['entities'][0]['geometry']['parts'][1] == source['entities'][0]['geometry']['parts'][1]
    assert result['measurements'][0]['validation']['affected_uv']['status'] == 'pass'


def test_uv_edit_preserves_protected_and_unselected_coordinates(tmp_path):
    source = surface_source(tmp_path)
    original = _read(source['entities'][0]['geometry'], tmp_path)
    edit = {'entity_id': 'surface', 'vertex_indices': [2], 'uv': [[.4, .8]], 'protected_vertex_indices': [0, 1, 3]}
    result = apply_uv_edits(source, tmp_path, [edit])
    after = _read(result['source']['entities'][0]['geometry'], tmp_path)
    assert np.array_equal(after['uv'][[0, 1, 3]], original['uv'][[0, 1, 3]])
    assert result['measurements'][0]['changed_vertex_indices'] == [2]


@pytest.mark.parametrize('change,match', [
    ({'vertex_indices': [0, 0]}, 'duplicates'),
    ({'vertex_indices': [True]}, 'integer'),
    ({'vertex_indices': [4]}, 'range'),
    ({'uv': [[0, float('inf')]] * 4}, 'finite'),
    ({'uv': [[0, True]] * 4}, 'numeric'),
    ({'expected_mesh_sha256': '0' * 64}, 'stale'),
    ({'protected_vertex_indices': [0]}, 'protected'),
    ({'uv': [[0, 0]] * 4}, 'degenerate'),
])
def test_invalid_uv_edit_writes_no_candidate(tmp_path, change, match):
    source = surface_source(tmp_path)
    with pytest.raises(ValueError, match=match):
        apply_uv_edits(source, tmp_path, [{**uv_edit(source, tmp_path), **change}])
    assert not (tmp_path / 'geometry' / 'authoring').exists()


def test_uv_edit_updates_authoritative_inline_source_and_rejects_stale_cache(tmp_path):
    source = surface_source(tmp_path, inline=True)
    original_mesh = copy.deepcopy(source['entities'][0]['params']['source_mesh'])
    result = apply_uv_edits(source, tmp_path, [uv_edit(source, tmp_path)])
    mesh = result['source']['entities'][0]['params']['source_mesh']
    assert np.array_equal(mesh['vertices'], np.asarray(original_mesh['vertices'], dtype=np.float32))
    assert mesh['faces'] == original_mesh['faces']
    assert np.array_equal(mesh['uv'], _read(result['source']['entities'][0]['geometry'], tmp_path)['uv'])
    stale = copy.deepcopy(source); stale['entities'][0]['params']['source_mesh']['uv'][0] = [.2, .2]
    with pytest.raises(ValueError, match='authoritative source_mesh UV'):
        apply_uv_edits(stale, tmp_path, [uv_edit(source, tmp_path)])


def test_uv_atlas_seams_keep_each_geometric_source_face_and_normals_exact(tmp_path):
    import trimesh
    source = surface_source(tmp_path)
    mesh = trimesh.creation.box(extents=[1, 1, 1])
    write_ply(tmp_path / 'cube.ply', mesh.vertices, mesh.faces, mesh.vertex_normals)
    source['entities'][0]['geometry'] = {'path': 'cube.ply'}
    original = _read(source['entities'][0]['geometry'], tmp_path)
    result = apply_uv_atlas(source, tmp_path, [{'entity_id': 'surface', 'expected_mesh_sha256': original['sha256'], 'padding': .02}])
    after = _read(result['source']['entities'][0]['geometry'], tmp_path)
    receipt = result['measurements'][0]; correspondence = receipt['face_sources']
    assert len(after['vertices']) > len(original['vertices'])
    assert np.array_equal(np.sort(correspondence), np.arange(len(original['faces'])))
    assert np.array_equal(after['vertices'][after['faces']], original['vertices'][original['faces'][correspondence]])
    assert np.array_equal(after['normals'][after['faces']], original['normals'][original['faces'][correspondence]])
    assert receipt['validation']['uv']['degenerate_triangles'] == 0
    assert receipt['source_faces_covered_once'] and receipt['surface_positions_unchanged']
    again = apply_uv_atlas(source, tmp_path, [{'entity_id': 'surface', 'padding': .02}])
    assert again['geometry_basis'] == result['geometry_basis']


def test_atlas_error_in_second_target_publishes_no_first_candidate(tmp_path):
    source = surface_source(tmp_path)
    second = copy.deepcopy(source['entities'][0]); second['id'] = 'second'; source['entities'].append(second)
    with pytest.raises(ValueError, match='padding'):
        apply_uv_atlas(source, tmp_path, [{'entity_id': 'surface'}, {'entity_id': 'second', 'padding': .2}])
    assert not (tmp_path / 'geometry' / 'authoring').exists()


def test_atlas_without_authored_normals_records_generation_and_keeps_source_surface(tmp_path):
    path = tmp_path / 'plain.ply'
    path.write_text('ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\n'
        'property float z\nelement face 1\nproperty list uchar int vertex_indices\nend_header\n'
        '0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n')
    source = empty_project('No authored normals')
    source['entities'] = [{'id': 'plain', 'kind': 'mesh', 'params': {}, 'geometry': {'path': path.name}}]
    original = _read(source['entities'][0]['geometry'], tmp_path)
    assert original['normals'] is None and original['uv'] is None
    result = apply_uv_atlas(source, tmp_path, [{'entity_id': 'plain'}])
    after = _read(result['source']['entities'][0]['geometry'], tmp_path)
    assert np.array_equal(after['vertices'][after['faces']], original['vertices'][original['faces']])
    assert np.isfinite(after['normals']).all() and np.isfinite(after['uv']).all()
    assert result['measurements'][0]['normals_generated']
    assert not result['measurements'][0]['surface_normals_unchanged']


def test_public_authoring_uv_keeps_owner_and_checkpoint_guards(tmp_path):
    root = tmp_path / 'project'; source = surface_source(root)
    other = copy.deepcopy(source['entities'][0]); other['id'] = 'other'; source['entities'].append(other)
    service = StudioService(ProjectStore.create(root, source=source))
    try:
        state = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['surface'],
            'base_revision': service.store.source['revision'], 'action_id': 'uv-owner'})
        binding = {'session_id': state['session_id'], 'base_revision': state['base_revision'],
                   'expected_checkpoint': state['checkpoint_id']}
        edit = uv_edit(service.store.snapshot(), root)
        with pytest.raises(ValueError, match='unrelated'):
            service.call('authoring.edit', {**binding, 'action_id': 'wrong-owner', 'uv_edits': [{**edit, 'entity_id': 'other'}]})
        result = service.call('authoring.edit', {**binding, 'action_id': 'uv-apply', 'uv_edits': [edit]})
        assert result['checkpoint_id'] != state['checkpoint_id']
        assert result['uv_measurements'][0]['positions_unchanged']
        replay = service.call('authoring.edit', {**binding, 'action_id': 'uv-apply', 'uv_edits': [edit]})
        assert replay['checkpoint_id'] == result['checkpoint_id']
        current = service.store.snapshot()
        with pytest.raises(RevisionConflict, match='checkpoint|revision|stale'):
            service.call('authoring.edit', {**binding, 'action_id': 'stale', 'uv_edits': [edit]})
        assert service.store.snapshot() == current
    finally:
        service.manager.close()
