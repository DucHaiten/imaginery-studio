"""Topology correspondence across actual registered producer regeneration."""
import copy

import numpy as np
import pytest

from imaginery import asset_authoring, procedural_progress
from imaginery.authoring_geometry import _read, apply_mesh_edits
from imaginery.authoring_topology import apply_topology_refinements, refinement_history
from imaginery.authoring_uv import apply_uv_edits
from imaginery.store import empty_project


def spec():
    return {'recipe': 'asset', 'prefix': 'fixture', 'parts': [
        {'id': 'base', 'stage': 'blockout', 'shape': {'kind': 'box', 'size_m': [1, 1, .2]}},
        {'id': 'post', 'stage': 'structure', 'shape': {'kind': 'box', 'size_m': [.1, .1, .3]},
         'attach': {'part': 'base', 'anchor': [1, 0, 1], 'self_anchor': [0, 0, -1]}},
        {'id': 'other', 'stage': 'detail', 'shape': {'kind': 'box', 'size_m': [.2, .2, .1]},
         'position_m': [0, 2, 0]}]}


def target(source, name='fixture-base'):
    return next(entity for entity in source['entities'] if entity['id'] == name)


def advance(result, root):
    state = result['result']
    return procedural_progress.advance(state['progress_id'], result['source'], root,
                                       expected_checkpoint=state['checkpoint_id'])


def complete(root):
    result = procedural_progress.begin(spec(), empty_project(), root)
    while not result['result']['complete']:
        result = advance(result, root)
    return result


def regenerate(result, source, root):
    state = result['result']
    result = procedural_progress.reconcile(state['progress_id'], source, root,
                                          expected_checkpoint=state['checkpoint_id'])
    while not result['result']['complete']:
        result = advance(result, root)
    return result


def split(source, root, face):
    entity = target(source)
    return apply_topology_refinements(source, root, [{'entity_id': entity['id'], 'part_id': entity['geometry']['id'],
        'expected_mesh_sha256': entity['geometry']['artifact_sha256'], 'face_indices': [face],
        'max_surface_error_m': .000001}])['source']


def independent_refined_values(arrays, stages):
    vertices, uv, faces = arrays['vertices'].copy(), arrays['uv'].copy(), arrays['faces'].copy()
    for face in stages:
        a, b, c = faces[face]; index = len(vertices)
        vertices = np.vstack((vertices, ((vertices[a].astype(float) + vertices[b] + vertices[c]) / 3).astype(np.float32)))
        uv = np.vstack((uv, ((uv[a].astype(float) + uv[b] + uv[c]) / 3).astype(np.float32)))
        faces[face] = [a, b, index]
        faces = np.vstack((faces, [b, c, index], [c, a, index]))
    return vertices, uv, faces


def test_two_refinements_and_two_regenerations_preserve_manual_positions_and_uv(tmp_path):
    result = complete(tmp_path); source = result['source']; base = target(source)
    baseline = _read(base['params']['asset_authoring']['baseline_geometry'], tmp_path)
    upper = np.flatnonzero(np.all(baseline['vertices'][baseline['faces'], 2] == baseline['vertices'][:, 2].max(), axis=1))
    first_face = int(upper[0]); source = split(source, tmp_path, first_face)
    first_insert = len(baseline['vertices'])
    part = target(source)['geometry']
    source = apply_mesh_edits(source, tmp_path, [{'entity_id': 'fixture-base', 'part_id': part['id'],
        'expected_mesh_sha256': part['artifact_sha256'], 'vertex_indices': [first_insert],
        'displacement_m': [0, 0, .02]}])['source']
    part = target(source)['geometry']; current = _read(part, tmp_path)
    source = apply_uv_edits(source, tmp_path, [{'entity_id': 'fixture-base', 'part_id': part['id'],
        'expected_mesh_sha256': part['artifact_sha256'], 'vertex_indices': [first_insert],
        'uv': (current['uv'][[first_insert]] + [.02, .01]).tolist()}])['source']
    second_face = len(baseline['faces']); source = split(source, tmp_path, second_face)
    part = target(source)['geometry']; second_insert = first_insert + 1
    source = apply_mesh_edits(source, tmp_path, [{'entity_id': 'fixture-base', 'part_id': part['id'],
        'expected_mesh_sha256': part['artifact_sha256'], 'vertex_indices': [second_insert],
        'displacement_m': [0, 0, .01]}])['source']
    stages = [first_face, second_face]
    unrelated = copy.deepcopy(target(source, 'fixture-other'))
    for dimensions in ([1.2, 1.1, .3], [.9, 1.3, .25]):
        old = _read(target(source)['params']['asset_authoring']['baseline_geometry'], tmp_path)
        edited = _read(target(source)['geometry'], tmp_path)
        old_vertices, old_uv, old_faces = independent_refined_values(old, stages)
        retained_delta = edited['vertices'].astype(float) - old_vertices.astype(float)
        retained_uv_delta = edited['uv'].astype(float) - old_uv.astype(float)
        target(source)['params']['asset_authoring']['shape']['size_m'] = list(dimensions)
        result = regenerate(result, source, tmp_path); source = result['source']
        fresh = _read(target(source)['params']['asset_authoring']['baseline_geometry'], tmp_path)
        current = _read(target(source)['geometry'], tmp_path)
        new_vertices, new_uv, new_faces = independent_refined_values(fresh, stages)
        assert np.array_equal(current['vertices'], (new_vertices.astype(float) + retained_delta).astype(np.float32))
        assert np.array_equal(current['uv'], (new_uv.astype(float) + retained_uv_delta).astype(np.float32))
        assert np.array_equal(current['faces'], new_faces)
        assert np.array_equal(old_faces, new_faces)
        assert len(refinement_history(target(source)['geometry'], tmp_path, entity_id='fixture-base')) == 2
        assert target(source, 'fixture-other') == unrelated
        replay = target(source)['geometry']['authoring']['topology_replay']
        assert replay['steps'] == 2 and replay['self_intersections'] == 0
        assert replay['output_mesh']['sha256'] == target(source)['geometry']['artifact_sha256']
    assert result['result']['complete']


def test_incompatible_generator_topology_is_explicit_and_preserves_source(tmp_path):
    args = spec(); args['parts'][0]['shape'] = {'kind': 'sphere', 'radius_m': .5, 'segments': 8, 'rings': 4}
    result = procedural_progress.begin(args, empty_project(), tmp_path)
    while not result['result']['complete']:
        result = advance(result, tmp_path)
    source = split(result['source'], tmp_path, 0)
    target(source)['params']['asset_authoring']['shape']['segments'] = 12
    before = copy.deepcopy(source)
    state = result['result']
    reconciled = procedural_progress.reconcile(state['progress_id'], source, tmp_path,
                                              expected_checkpoint=state['checkpoint_id'])
    with pytest.raises(ValueError, match='baseline topology is incompatible'):
        advance(reconciled, tmp_path)
    assert source == before


def test_registered_recipe_identity_contains_actual_refinement_and_replay_bodies():
    paths = procedural_progress.recipe_implementation_paths('asset')
    assert any(path.endswith('/authoring_topology.py') for path in paths)
    assert any(path.endswith('/authoring_uv.py') for path in paths)
    assert any(path.endswith('/geometry_v050.py') for path in paths)
