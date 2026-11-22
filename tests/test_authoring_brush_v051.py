"""Radial edits preserve source correspondence in real Float32 PLY geometry."""
import copy
import hashlib

import numpy as np
import pytest

from imaginery.authoring_geometry import (
    AuthoringMeshError, _read, apply_mesh_edits, expand_mesh_brushes,
)
from imaginery.meshes import write_ply
from imaginery.physics import scene_transforms
from imaginery.store import empty_project


def source_plane(root, side=9):
    axis = np.linspace(-1., 1., side)
    vertices = np.array([[x, 0., z] for z in axis for x in axis])
    faces = []
    for row in range(side - 1):
        for col in range(side - 1):
            i = row * side + col
            faces.extend([[i, i + 1, i + side + 1], [i, i + side + 1, i + side]])
    uv = (vertices[:, [0, 2]] + 1.) / 2.
    write_ply(root / 'surface.ply', vertices, faces, uv=uv)
    source = empty_project('World-space authoring brush')
    source['entities'] = [{
        'id': 'surface', 'kind': 'mesh', 'name': 'Surface', 'material': 'default',
        'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
        'visible': True, 'parent': None, 'params': {}, 'tags': [],
        'geometry': {'parts': [{'id': 'sheet', 'path': 'surface.ply'}], 'render_parts': True},
    }]
    return source


def brush(**changes):
    return {'entity_id': 'surface', 'part_id': 'sheet', 'center_m': [0, 0, 0],
            'radius_m': 1., 'displacement_m': [0, -.08, 0], **changes}


def arrays(source, root):
    return _read(source['entities'][0]['geometry']['parts'][0], root)


def vertex_at(vertices, x, z):
    return int(np.flatnonzero((vertices[:, 0] == x) & (vertices[:, 2] == z))[0])


@pytest.mark.parametrize('falloff,quarter,three_quarters', [
    ('smoothstep', -.0675, -.0125),
    ('linear', -.06, -.02),
])
def test_native_brush_changes_weighted_positions_and_keeps_boundary_uv_faces_and_input_bytes(
        tmp_path, falloff, quarter, three_quarters):
    source = source_plane(tmp_path)
    original_source, original_payload = copy.deepcopy(source), (tmp_path / 'surface.ply').read_bytes()
    before = arrays(source, tmp_path)
    expanded = expand_mesh_brushes(source, tmp_path, [brush(falloff=falloff)])
    assert source == original_source and not (tmp_path / 'geometry').exists()
    edited = apply_mesh_edits(source, tmp_path, expanded['edits'])
    after = arrays(edited['source'], tmp_path)
    vertices = before['vertices']
    assert after['vertices'][vertex_at(vertices, 0, 0), 1] == pytest.approx(-.08)
    assert after['vertices'][vertex_at(vertices, .25, 0), 1] == pytest.approx(quarter)
    assert after['vertices'][vertex_at(vertices, .75, 0), 1] == pytest.approx(three_quarters)
    changed = np.flatnonzero(np.any(before['vertices'] != after['vertices'], axis=1))
    assert changed.tolist() == expanded['edits'][0]['vertex_indices']
    assert vertex_at(vertices, 1, 0) not in changed
    assert vertex_at(vertices, 0, 1) not in changed
    outside = np.setdiff1d(np.arange(len(vertices)), changed)
    assert np.array_equal(before['vertices'][outside], after['vertices'][outside])
    assert np.array_equal(before['faces'], after['faces'])
    assert np.array_equal(before['uv'], after['uv'])
    assert (tmp_path / 'surface.ply').read_bytes() == original_payload
    assert source == original_source
    receipt = expanded['measurements'][0]
    expected_sha = hashlib.sha256(original_payload).hexdigest()
    assert receipt['input_mesh_sha256'] == expanded['edits'][0]['expected_mesh_sha256'] == expected_sha
    assert receipt['selected_vertices'] == len(changed)
    assert receipt['max_displacement_world_m'] == pytest.approx(.08)
    assert receipt['weighted_displacement_bounds_m'][0] == pytest.approx([0, -.08, 0])


def test_world_sphere_and_displacement_honor_nonuniform_scale_and_parent_rotation(tmp_path):
    source = source_plane(tmp_path)
    source['entities'][0].update(parent='parent', scale=[2, 1, 1], position=[.2, 0, .1])
    source['entities'].append({
        'id': 'parent', 'kind': 'box', 'name': 'Parent', 'material': 'default',
        'position': [3, -1, .5], 'rotation': [0, 0, 90], 'scale': [1, 2, 3],
        'visible': True, 'parent': None, 'params': {}, 'tags': [],
    })
    before = arrays(source, tmp_path)
    transform = scene_transforms(source)[0]['surface']
    world = before['vertices'].astype(float) @ transform[:3, :3].T + transform[:3, 3]
    center_index = vertex_at(before['vertices'], 0, 0)
    center = world[center_index]
    delta = np.array([.04, .03, .06])
    expanded = expand_mesh_brushes(source, tmp_path, [brush(
        center_m=center.tolist(), radius_m=.6, displacement_m=delta.tolist())])
    edit = expanded['edits'][0]
    # Local X at +/- 0.25 is 0.5 m away in world; local Z at +/- 0.25
    # is 0.75 m away and therefore outside this actual spherical brush.
    expected = [vertex_at(before['vertices'], x, 0) for x in (-.25, 0, .25)]
    assert edit['vertex_indices'] == expected
    edited = apply_mesh_edits(source, tmp_path, [edit])
    after = arrays(edited['source'], tmp_path)
    world_after = after['vertices'].astype(float) @ transform[:3, :3].T + transform[:3, 3]
    assert world_after[center_index] - world[center_index] == pytest.approx(delta, abs=1e-8)
    left = expected[0]
    # This point is rounded at local X near 0.25 m then scaled by two. Its
    # Float32 quantization can contribute about 30 nm in world coordinates.
    assert world_after[left] - world[left] == pytest.approx(delta * (2. / 27.), abs=4e-8)
    outside = np.setdiff1d(np.arange(len(world)), expected)
    assert np.array_equal(before['vertices'][outside], after['vertices'][outside])
    # In local space the same radius legitimately selects a different region.
    local = expand_mesh_brushes(source, tmp_path, [brush(radius_m=.6, space='entity_local')])
    assert vertex_at(before['vertices'], 0, .25) in local['edits'][0]['vertex_indices']
    assert local['measurements'][0]['space'] == 'entity_local'


def test_protected_indices_are_a_mask_and_remain_unchanged(tmp_path):
    source = source_plane(tmp_path)
    before = arrays(source, tmp_path)
    center = vertex_at(before['vertices'], 0, 0)
    protected = [center, vertex_at(before['vertices'], .25, 0)]
    expanded = expand_mesh_brushes(source, tmp_path, [brush(protected_vertex_indices=protected)])
    assert set(protected).isdisjoint(expanded['edits'][0]['vertex_indices'])
    after = arrays(apply_mesh_edits(source, tmp_path, expanded['edits'])['source'], tmp_path)
    assert np.array_equal(before['vertices'][protected], after['vertices'][protected])
    assert expanded['measurements'][0]['protected_inside_vertices'] == 2
    assert expanded['edits'][0]['protected_vertex_indices'] == protected


def test_brush_input_hash_is_bound_before_application(tmp_path):
    source = source_plane(tmp_path)
    original = arrays(source, tmp_path)
    expanded = expand_mesh_brushes(source, tmp_path, [brush()])
    write_ply(tmp_path / 'surface.ply', original['vertices'] + [0, 0, .01], original['faces'], uv=original['uv'])
    with pytest.raises(AuthoringMeshError, match='stale expected_mesh_sha256'):
        apply_mesh_edits(source, tmp_path, expanded['edits'])
    with pytest.raises(AuthoringMeshError, match='stale expected_mesh_sha256'):
        expand_mesh_brushes(source, tmp_path, [brush(expected_mesh_sha256=expanded['edits'][0]['expected_mesh_sha256'])])
    assert not (tmp_path / 'geometry').exists()


def test_disjoint_brushes_share_original_basis_and_overlap_is_rejected(tmp_path):
    source = source_plane(tmp_path)
    commands = [brush(center_m=[-.5, 0, 0], radius_m=.3), brush(center_m=[.5, 0, 0], radius_m=.3)]
    expanded = expand_mesh_brushes(source, tmp_path, commands)
    assert expanded['edits'][0]['expected_mesh_sha256'] == expanded['edits'][1]['expected_mesh_sha256']
    assert set(expanded['edits'][0]['vertex_indices']).isdisjoint(expanded['edits'][1]['vertex_indices'])
    result = apply_mesh_edits(source, tmp_path, expanded['edits'])
    assert len(result['measurements']) == 1
    assert len(result['measurements'][0]['changed_vertex_indices']) == sum(m['selected_vertices'] for m in expanded['measurements'])
    with pytest.raises(AuthoringMeshError, match='Overlapping effective'):
        expand_mesh_brushes(source, tmp_path, [brush(), brush()])


@pytest.mark.parametrize('change,match', [
    ({'center_m': [0, 0]}, 'finite numeric XYZ'),
    ({'center_m': [True, 0, 0]}, 'finite numeric XYZ'),
    ({'center_m': [0, float('nan'), 0]}, 'finite numeric XYZ'),
    ({'displacement_m': [0, 'x', 0]}, 'finite numeric XYZ'),
    ({'radius_m': 0}, 'positive finite'),
    ({'radius_m': True}, 'positive finite'),
    ({'radius_m': float('inf')}, 'positive finite'),
    ({'space': 'camera'}, 'space'),
    ({'falloff': 'gaussian'}, 'falloff'),
    ({'displacement_m': [0, 0, 0]}, 'must change'),
    ({'displacement_m': [0, 1e-50, 0]}, 'Float32 conversion'),
    ({'center_m': [10, 10, 10]}, 'contains no vertices'),
    ({'protected_vertex_indices': None}, 'list'),
    ({'protected_vertex_indices': [0, 0]}, 'duplicates'),
    ({'protected_vertex_indices': [81]}, 'range'),
    ({'protected_vertex_indices': [True]}, 'integer'),
    ({'expected_mesh_sha256': '0' * 64}, 'stale'),
    ({'unexpected': True}, 'Unknown mesh brush'),
])
def test_invalid_brush_does_not_create_candidate_assets(tmp_path, change, match):
    source = source_plane(tmp_path)
    original = (tmp_path / 'surface.ply').read_bytes()
    with pytest.raises(AuthoringMeshError, match=match):
        expand_mesh_brushes(source, tmp_path, [brush(**change)])
    assert (tmp_path / 'surface.ply').read_bytes() == original
    assert not (tmp_path / 'geometry').exists()


def test_wholly_protected_region_and_excessive_selection_are_rejected(tmp_path):
    source = source_plane(tmp_path)
    with pytest.raises(AuthoringMeshError, match='no unprotected vertices'):
        expand_mesh_brushes(source, tmp_path, [brush(protected_vertex_indices=list(range(81)))])
    source = source_plane(tmp_path, side=65)
    with pytest.raises(AuthoringMeshError, match='4096 effective vertices'):
        expand_mesh_brushes(source, tmp_path, [brush(radius_m=10)])
    assert not (tmp_path / 'geometry').exists()


def test_existing_generator_ownership_cannot_be_bypassed_by_brush(tmp_path):
    source = source_plane(tmp_path)
    source['entities'][0]['params']['geometry_operations'] = [{'operation': 'bevel'}]
    with pytest.raises(AuthoringMeshError, match='active generator'):
        expand_mesh_brushes(source, tmp_path, [brush()])


def test_brush_topology_is_still_validated_by_existing_edit_path(tmp_path):
    source = source_plane(tmp_path)
    before = arrays(source, tmp_path)
    # Move one interior vertex across its incident fan. Expansion is only a
    # selection/weight operation and must not bypass the actual edit validator.
    expanded = expand_mesh_brushes(source, tmp_path, [brush(radius_m=.1, displacement_m=[1, 0, 0])])
    with pytest.raises((AuthoringMeshError, ValueError), match='orientation|zero-area|self-intersects'):
        apply_mesh_edits(source, tmp_path, expanded['edits'])
    assert np.array_equal(arrays(source, tmp_path)['vertices'], before['vertices'])
    assert not (tmp_path / 'geometry').exists()


@pytest.mark.parametrize('change,match', [
    ({'vertex_indices': [True, 2]}, 'integer indices'),
    ({'vertex_indices': [1, False]}, 'integer indices'),
    ({'protected_vertex_indices': [0, True]}, 'integer indices'),
    ({'protected_vertex_indices': None}, 'list'),
    ({'displacement_m': [0, True, 0]}, 'finite numeric metre'),
    ({'positions_m': [[0, False, 0]]}, 'finite numeric metre'),
])
def test_explicit_edits_do_not_coerce_booleans_or_ignore_invalid_protection(tmp_path, change, match):
    source = source_plane(tmp_path)
    original_source = copy.deepcopy(source)
    original_payload = (tmp_path / 'surface.ply').read_bytes()
    edit = {'entity_id': 'surface', 'part_id': 'sheet',
            'vertex_indices': [40], 'displacement_m': [0, -.01, 0]}
    if 'positions_m' in change:
        edit.pop('displacement_m')
    edit.update(change)
    with pytest.raises(AuthoringMeshError, match=match):
        apply_mesh_edits(source, tmp_path, [edit])
    assert source == original_source
    assert (tmp_path / 'surface.ply').read_bytes() == original_payload
    assert not (tmp_path / 'geometry').exists()


def test_brush_protection_does_not_coerce_a_mixed_boolean_index(tmp_path):
    source = source_plane(tmp_path)
    with pytest.raises(AuthoringMeshError, match='integer indices'):
        expand_mesh_brushes(source, tmp_path, [brush(protected_vertex_indices=[0, True])])
    assert not (tmp_path / 'geometry').exists()


@pytest.mark.parametrize('source_uv', ['changed', 'removed'])
def test_brush_cannot_overwrite_authoritative_uv_from_stale_ply(tmp_path, source_uv):
    from imaginery.snapshot import prepare_snapshot
    source = source_plane(tmp_path)
    original = arrays(source, tmp_path)
    authored = {name: None if original[name] is None else original[name].tolist()
                for name in ('vertices', 'faces', 'normals', 'uv')}
    if source_uv == 'changed':
        authored['uv'][0] = [.333, .666]
    else:
        authored['uv'] = None
    source['entities'][0]['params']['source_mesh'] = authored
    original_source = copy.deepcopy(source)
    original_payload = (tmp_path / 'surface.ply').read_bytes()
    expanded = expand_mesh_brushes(source, tmp_path, [brush()])
    with pytest.raises(AuthoringMeshError, match='authoritative source_mesh'):
        apply_mesh_edits(source, tmp_path, expanded['edits'])
    assert source == original_source
    assert (tmp_path / 'surface.ply').read_bytes() == original_payload
    assert not (tmp_path / 'geometry').exists()
    # Compiling the actual current source resolves the stale cache. The same
    # brush then preserves its UV instead of resurrecting the old PLY values.
    source = prepare_snapshot(source, tmp_path)
    expanded = expand_mesh_brushes(source, tmp_path, [brush(part_id=None)])
    edited = apply_mesh_edits(source, tmp_path, expanded['edits'])
    retained = _read(edited['source']['entities'][0]['geometry'], tmp_path)
    if source_uv == 'changed':
        assert retained['uv'][0] == pytest.approx([.333, .666])
        assert edited['source']['entities'][0]['params']['source_mesh']['uv'][0] == retained['uv'][0].tolist()
    else:
        assert np.array_equal(retained['uv'], np.zeros_like(retained['uv']))
        assert edited['source']['entities'][0]['params']['source_mesh']['uv'] is None
