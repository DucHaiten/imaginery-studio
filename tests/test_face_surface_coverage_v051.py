"""Rendered-face replay distinguishes retained source-only mesh rows."""
import copy

import numpy as np
import pytest

from imaginery.authoring_geometry import _read
from imaginery.authoring_surface_domain import apply_surface_domains
from imaginery.face_body_composition import author_actor_face_clip, evaluate_composed_performance
from imaginery.meshes import active_geometry_parts, write_ply
from imaginery.provenance import file_sha256
from imaginery.reference import _asset
from imaginery.service import StudioService
from imaginery.store import ProjectStore
from test_actor_surface_v051 import ribbon_scene


@pytest.fixture
def source_only_scene(tmp_path):
    source = ribbon_scene(tmp_path, multipart=True)
    part = active_geometry_parts(source['entities'][0])[0]; arrays = _read(part, tmp_path)
    source_only = len(arrays['vertices'])
    vertices = np.vstack([arrays['vertices'], [3., 2., 5.]])
    normals = np.vstack([arrays['normals'], [0., -1., 0.]])
    uv = np.vstack([arrays['uv'], [.5, .5]])
    path = tmp_path / 'retained-source-only.ply'
    write_ply(path, vertices, arrays['faces'], normals, uv)
    part.update(path=path.name, artifact_sha256=file_sha256(path)); part.pop('surface_domain')
    source = apply_surface_domains(source, tmp_path, [{'entity_id': 'ribbon', 'part_id': 'fabric',
        'expected_mesh_sha256': part['artifact_sha256'], 'uv_units': 'scaled', 'metre_scale': [.16, 1.2]}])['source']
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        service.call('actor.rig', {'entity_id': 'ribbon', 'actor_id': 'ribbon-actor',
                                  'body_plan': 'chain', 'joint_count': 2})
        source = service.store.snapshot(); actor = source['actors']['ribbon-actor']; rest = actor['rest_mesh']
        vertices = np.asarray(rest['vertices']); active = np.arange(len(vertices)) < source_only
        active &= vertices[:, 2] > .35
        basis = np.zeros((1, len(vertices), 3)); basis[0, active, 1] = .005
        target = {'entity_id': actor['entity_id'], 'vertices': vertices, 'faces': np.asarray(rest['faces']),
            'active': active, 'parts': rest['parts'], 'world_transform': np.eye(4), 'inferred_anchors': []}
        result = author_actor_face_clip(source, target, np.array([0., .5, 1.]), basis,
            np.array([[0.], [1.], [0.]]), ['local-bend'], tmp_path,
            {'method': 'retained unused source row fixture'}, {'actor_id': 'ribbon-actor', 'normal_policy': 'target_linear'})
        yield tmp_path, result['source'], source_only, result['result']['evaluation']
    finally:
        service.manager.close()


def test_far_unreferenced_source_row_is_retained_and_reported_without_false_surface_error(source_only_scene):
    root, source, source_only, evaluation = source_only_scene
    actor = source['actors']['ribbon-actor']
    assert actor['rest_mesh']['vertices'][source_only] == [3., 2., 5.]
    assert source_only not in np.asarray(actor['rest_mesh']['faces'])
    assert evaluation['status'] == 'PASS'
    assert evaluation['source_coverage']['source_only_vertices'] == 1
    assert evaluation['source_coverage']['source_only_protected_vertices'] == 1
    assert evaluation['source_coverage']['source_surface_vertices'] == len(actor['rest_mesh']['vertices']) - 1
    assert evaluation['max_roundtrip_error_m'] < .00002
    assert evaluation['max_protected_displacement_m'] == 0.
    assert all(row['source_only_protected_facial_displacement_m'] == 0. for row in evaluation['sampled_times'])
    assert all(row['native_source_only_vertices'] == 0 for row in evaluation['sampled_times'])
    assert evaluate_composed_performance(source, root)['status'] == 'PASS'


def test_rendered_surface_corruption_is_still_detected_with_source_only_rows(source_only_scene, monkeypatch):
    root, source, _, _ = source_only_scene
    import imaginery.reference as reference
    original = reference._target_mesh
    def corrupt_surface(*args, **kwargs):
        vertices, faces, metadata = original(*args, **kwargs)
        vertices = vertices.copy(); vertices[int(faces[0, 0]), 0] += .01
        return vertices, faces, metadata
    monkeypatch.setattr(reference, '_target_mesh', corrupt_surface)
    result = evaluate_composed_performance(source, root)
    assert result['status'] == 'FAIL'
    assert result['max_roundtrip_error_m'] > .001


def test_source_only_protected_morph_cannot_hide_outside_rendered_faces(source_only_scene):
    root, original, source_only, _ = source_only_scene
    source = copy.deepcopy(original); actor = source['actors']['ribbon-actor']; binding = actor['facial_composition']
    with np.load(root / binding['deformation']['path'], allow_pickle=False) as current:
        arrays = {key: current[key].copy() for key in current.files}
    arrays['basis'][0, source_only, 0] = .1
    path = root / 'unauthorized-source-only-morph.npz'; np.savez_compressed(path, **arrays)
    binding['deformation'] = _asset(path, root)
    source['face_performances'][binding['performance_id']]['deformation'] = copy.deepcopy(binding['deformation'])
    result = evaluate_composed_performance(source, root)
    assert result['status'] == 'FAIL' and 'protected displacement' in result['reason']


def test_source_only_rest_identity_remains_required(source_only_scene):
    root, original, source_only, _ = source_only_scene
    source = copy.deepcopy(original)
    source['actors']['ribbon-actor']['rest_mesh']['vertices'][source_only][0] += .1
    result = evaluate_composed_performance(source, root)
    assert result['status'] == 'FAIL' and 'rest vertex correspondence' in result['reason']
