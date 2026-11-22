"""Actual source surfaces, immutable witnesses, rounding and native normals."""
import copy
from fractions import Fraction
import hashlib
import json

import numpy as np
import pytest

from imaginery.authoring_geometry import AuthoringMeshError, _persist, _read, apply_mesh_edits
from imaginery.authoring_topology import apply_topology_refinements, centroid_refine_arrays, refinement_history
from imaginery.authoring_uv import apply_uv_edits
from imaginery.meshes import validate_mesh_arrays
from imaginery.provenance import DependencyClosure, freeze_source
from imaginery.store import empty_project


def surface(root, *, inline=False, varied_normals=False):
    normals = [[0, 0, 1], [.6, 0, .8], [0, .6, .8], [0, 0, 1]] if varied_normals else [[0, 0, 1]] * 4
    arrays = validate_mesh_arrays([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]],
                                 [[0, 1, 2], [1, 3, 2]], normals, [[0, 0], [1, 0], [0, 1], [1, 1]])
    path, sha = _persist(arrays, root)
    part = {'id': 'sheet', 'path': path, 'artifact_sha256': sha, 'format': 'ply'}
    entity = {'id': 'surface', 'kind': 'mesh', 'geometry': part, 'position': [0, 0, 0],
              'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'material': 'default', 'params': {}}
    if inline:
        entity['params']['source_mesh'] = {key: arrays[key].tolist() for key in ('vertices', 'faces', 'normals', 'uv')}
    source = empty_project(); source['entities'] = [entity]
    return source, _read(part, root)


def request(source, faces=None, **extra):
    part = source['entities'][0]['geometry']
    return {'entity_id': 'surface', 'part_id': 'sheet', 'expected_mesh_sha256': part['artifact_sha256'],
            'face_indices': [0] if faces is None else faces, 'max_surface_error_m': .000001, **extra}


def records(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob('*') if path.is_file()}


def test_refinement_preserves_original_rows_unselected_faces_and_inline_source(tmp_path):
    source, original = surface(tmp_path, inline=True, varied_normals=True)
    before = copy.deepcopy(source); old_files = records(tmp_path)
    result = apply_topology_refinements(source, tmp_path, [request(source, [1])])
    part = result['source']['entities'][0]['geometry']; arrays = _read(part, tmp_path)
    assert source == before
    for name, payload in old_files.items():
        assert (tmp_path / name).read_bytes() == payload
    for key in ('vertices', 'normals', 'uv'):
        assert np.array_equal(arrays[key][:4], original[key])
        assert result['source']['entities'][0]['params']['source_mesh'][key] == arrays[key].tolist()
    assert np.array_equal(arrays['faces'][0], original['faces'][0])
    assert arrays['faces'].tolist() == [[0, 1, 2], [1, 3, 4], [3, 2, 4], [2, 1, 4]]
    history = refinement_history(part, tmp_path, entity_id='surface')
    assert len(history) == 1
    receipt = result['measurements'][0]
    assert receipt['surface_error']['source_to_output_m_upper'] < .000001
    assert receipt['old_positions_unchanged'] and receipt['unselected_faces_unchanged']


def test_exact_rational_bound_covers_both_directions_of_each_child_surface():
    original = validate_mesh_arrays([[.03, .07, .11], [1.11, .13, .23], [.19, 1.31, .41]],
                                   [[0, 1, 2]], [[0, 0, 1]] * 3, [[.02, .04], [1.03, .11], [.07, 1.09]])
    result = centroid_refine_arrays(original, [0], .000001)
    actual = result['arrays']['vertices'][-1]
    exact = [sum((Fraction.from_float(float(x)) for x in original['vertices'][:, axis]), Fraction(0)) / 3
             for axis in range(3)]
    residual = sum(abs(Fraction.from_float(float(x)) - y) for x, y in zip(actual, exact))
    bound = result['measurement']['surface_error']['source_to_output_m_upper']
    assert Fraction.from_float(bound) >= residual
    assert result['measurement']['surface_error']['output_to_source_m_upper'] == bound
    # Independently use the canonical child domains to pair every sampled point
    # in each direction. The analytic barycentric maximum in the receipt covers
    # all other points; this grid checks the construction and serialization.
    centroid = np.array([float(x) for x in exact])
    parent = original['vertices'].astype(float)
    for child, corners in zip(result['arrays']['faces'], ((0, 1), (1, 2), (2, 0))):
        ideal = np.vstack((parent[list(corners)], centroid))
        rounded = result['arrays']['vertices'][child].astype(float)
        for u in np.linspace(0, 1, 13):
            for v in np.linspace(0, 1 - u, 11):
                weights = np.array([u, v, 1 - u - v])
                assert np.linalg.norm(weights @ ideal - weights @ rounded) <= bound + .000000000000001


@pytest.mark.parametrize('mutate', [
    lambda row: row.pop('expected_mesh_sha256'),
    lambda row: row.update(expected_mesh_sha256='0' * 64),
    lambda row: row.pop('max_surface_error_m'),
    lambda row: row.update(max_surface_error_m=0),
    lambda row: row.update(max_surface_error_m=True),
    lambda row: row.update(face_indices=[0, 0]),
    lambda row: row.update(face_indices=[True]),
    lambda row: row.update(face_indices=[2]),
])
def test_invalid_refinement_has_no_source_or_asset_writes(tmp_path, mutate):
    source, _ = surface(tmp_path); before = copy.deepcopy(source); files = records(tmp_path)
    row = request(source); mutate(row)
    with pytest.raises(ValueError):
        apply_topology_refinements(source, tmp_path, [row])
    assert source == before and records(tmp_path) == files


def test_float32_collapsed_centroid_and_zero_mean_normal_are_rejected():
    tiny = validate_mesh_arrays([[100000000, 0, 0], [100000008, 0, 0], [100000000, 1, 0]],
                               [[0, 1, 2]], [[0, 0, 1]] * 3, [[0, 0], [1, 0], [0, 1]])
    with pytest.raises(ValueError, match='zero-area'):
        centroid_refine_arrays(tiny, [0], 100)
    bad = validate_mesh_arrays([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]],
                              [[1, 0, 0], [0, 1, 0], [-1, -1, 0]], [[0, 0], [1, 0], [0, 1]])
    with pytest.raises(ValueError, match='nonzero'):
        centroid_refine_arrays(bad, [0], .000001)


def test_owner_and_inline_mesh_guards_precede_refinement(tmp_path):
    source, _ = surface(tmp_path, inline=True); files = records(tmp_path)
    source['actors'] = {'actor': {'entity_id': 'surface'}}
    with pytest.raises(AuthoringMeshError, match='Actor'):
        apply_topology_refinements(source, tmp_path, [request(source)])
    source['actors'] = {}
    source['entities'][0]['params']['source_mesh']['vertices'][0][0] = .1
    with pytest.raises(AuthoringMeshError, match='authoritative'):
        apply_topology_refinements(source, tmp_path, [request(source)])
    assert records(tmp_path) == files


def test_finite_nonzero_centroid_normal_cannot_underflow_native_normalization():
    original = validate_mesh_arrays([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]],
        [[1, 0, 0], [-.5, .8660254, .000000000000000000000000000001],
         [-.5, -.8660254, .000000000000000000000000000001]], [[0, 0], [1, 0], [0, 1]])
    mean = original['normals'].astype(float).mean(axis=0).astype(np.float32)
    assert np.isfinite(mean).all() and np.linalg.norm(mean.astype(float)) > 0
    assert np.sum(mean * mean, dtype=np.float32) == 0
    with pytest.raises(AuthoringMeshError, match='native Float32 normalization'):
        centroid_refine_arrays(original, [0], .000001)


@pytest.mark.parametrize('normals', [
    [[.000000000000000000000000000001, 0, 0], [0, 0, 1], [0, 0, 1]],
    [[1000000000000000000000000000000., 0, 0], [-1000000000000000000000000000000., 0, 0], [0, 0, 1]],
])
def test_retained_normal_rows_must_also_survive_native_normalization(normals):
    original = validate_mesh_arrays([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]],
                                    normals, [[0, 0], [1, 0], [0, 1]])
    centre = original['normals'].astype(float).mean(axis=0).astype(np.float32)
    assert 0 < np.sum(centre * centre, dtype=np.float32) < float('inf')
    with pytest.raises(AuthoringMeshError, match='native Float32 normalization'):
        centroid_refine_arrays(original, [0], .000001)


def test_sequential_refinements_retain_intermediate_manual_vertex_and_uv_edits(tmp_path):
    source, _ = surface(tmp_path)
    first = apply_topology_refinements(source, tmp_path, [request(source)])['source']
    p = first['entities'][0]['geometry']
    edited = apply_mesh_edits(first, tmp_path, [{'entity_id': 'surface', 'part_id': 'sheet',
        'expected_mesh_sha256': p['artifact_sha256'], 'vertex_indices': [4], 'displacement_m': [0, 0, .02]}])['source']
    p = edited['entities'][0]['geometry']; arrays = _read(p, tmp_path)
    edited = apply_uv_edits(edited, tmp_path, [{'entity_id': 'surface', 'part_id': 'sheet',
        'expected_mesh_sha256': p['artifact_sha256'], 'vertex_indices': [4],
        'uv': (arrays['uv'][[4]] + [.02, 0]).tolist()}])['source']
    prior = _read(edited['entities'][0]['geometry'], tmp_path)
    second = apply_topology_refinements(edited, tmp_path, [request(edited, [2])])['source']
    part = second['entities'][0]['geometry']; current = _read(part, tmp_path)
    assert len(refinement_history(part, tmp_path, entity_id='surface')) == 2
    assert np.array_equal(current['vertices'][:5], prior['vertices'])
    assert np.array_equal(current['uv'][:5], prior['uv'])
    assert np.array_equal(current['faces'][1], prior['faces'][1])


def test_chained_correspondence_dependencies_survive_independent_relocation(tmp_path):
    root = tmp_path / 'source'; root.mkdir(); source, _ = surface(root)
    source = apply_topology_refinements(source, root, [request(source)])['source']
    source = apply_topology_refinements(source, root, [request(source, [2])])['source']
    closure = DependencyClosure(source, root)
    assert sum(path.endswith('.json') for path in closure.records) == 2
    frozen = freeze_source(source, root, tmp_path / 'relocated')
    moved = frozen['source']; part = moved['entities'][0]['geometry']
    history = refinement_history(part, tmp_path / 'relocated', entity_id='surface')
    assert len(history) == 2
    assert all(str(tmp_path / 'relocated') in str(item['reference']['path']) for item in history)


def test_witness_tampering_cannot_be_hidden_by_updating_its_declared_hash(tmp_path):
    source, _ = surface(tmp_path)
    source = apply_topology_refinements(source, tmp_path, [request(source)])['source']
    part = source['entities'][0]['geometry']; reference = part['authoring']['topology_refinement']['witness']
    path = tmp_path / reference['path']; value = json.loads(path.read_text())
    value['mapping']['appended_vertex_sources'][0] = [0, 1, 3]
    path.write_text(json.dumps(value)); reference['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(AuthoringMeshError, match='witness does not reproduce'):
        refinement_history(part, tmp_path, entity_id='surface')


def test_all_targets_are_validated_before_any_refined_payload_is_written(tmp_path):
    source, _ = surface(tmp_path); other = copy.deepcopy(source['entities'][0]); other['id'] = 'other'
    source['entities'].append(other); before = records(tmp_path)
    with pytest.raises(ValueError):
        apply_topology_refinements(source, tmp_path, [request(source),
            {**request(source), 'entity_id': 'other', 'face_indices': [99]}])
    assert records(tmp_path) == before


def test_native_ply_normalization_is_measured_separately_from_surface_identity(tmp_path):
    import mitsuba as mi
    mi.set_variant('llvm_ad_rgb')
    source, original = surface(tmp_path, varied_normals=True)
    result = apply_topology_refinements(source, tmp_path, [request(source)])
    new = _read(result['source']['entities'][0]['geometry'], tmp_path)
    old_mesh = mi.load_dict({'type': 'ply', 'filename': str(tmp_path / original['path'])})
    new_mesh = mi.load_dict({'type': 'ply', 'filename': str(tmp_path / new['path'])})
    old_n = np.asarray(mi.traverse(old_mesh)['vertex_normals']).reshape(-1, 3)
    new_n = np.asarray(mi.traverse(new_mesh)['vertex_normals']).reshape(-1, 3)
    assert np.array_equal(old_n, new_n[:len(old_n)])
    assert np.linalg.norm(new['normals'][-1]) < .99
    assert np.linalg.norm(new_n[-1]) == pytest.approx(1, abs=.000001)
    ray = mi.Ray3f(mi.Point3f(.2, .2, 1), mi.Vector3f(0, 0, -1))
    old_scene = mi.load_dict({'type': 'scene', 'surface': old_mesh})
    new_scene = mi.load_dict({'type': 'scene', 'surface': new_mesh})
    a, b = old_scene.ray_intersect(ray), new_scene.ray_intersect(ray)
    av = np.array([float(a.sh_frame.n[i][0]) for i in range(3)])
    bv = np.array([float(b.sh_frame.n[i][0]) for i in range(3)])
    angle = float(np.arccos(np.clip(np.dot(av, bv) / (np.linalg.norm(av) * np.linalg.norm(bv)), -1, 1)))
    normal_report = result['measurements'][0]['normal_interpolation']
    assert .00001 < angle <= normal_report['ideal_normal_field_angle_bound_rad'] + .000001
    assert normal_report['radiance_bit_identical'] is False
