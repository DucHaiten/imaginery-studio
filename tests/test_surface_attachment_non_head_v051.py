"""Independent planar fin input through ordinary rig, bind and export routes."""
import copy
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
from pygltflib import GLTF2

from imaginery.face_body_composition import author_actor_face_clip
from imaginery.meshes import write_ply
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, empty_project


PACKAGE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('independent_fin_gltf_reader',
    PACKAGE / 'tools/consume_face_normal_v051.py')
reader = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reader)
CONVERSION = np.array([[1., 0, 0], [0, 0, 1], [0, -1, 0]])


def fixture(root, *, joints=3):
    root.mkdir(parents=True, exist_ok=True)
    parent = np.array([[0., 0, 0], [1., 0, 0], [1., 0, 2.], [0., 0, 2.]])
    child = np.array([[.2, -.04, .3], [.6, -.04, .3],
                      [.6, -.04, 1.4], [.2, -.04, 1.4]])
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    source = empty_project('Independent articulated fin and attached membrane')
    source['entities'] = []
    for name, positions, part_id, ancestor in [('fin', parent, 'plate', None),
                                               ('membrane', child, 'patch', 'fin')]:
        path = root / (name + '.ply')
        write_ply(path, positions, faces, np.tile([0., -1, 0], (4, 1)), positions[:, [0, 2]])
        entity = {'id': name, 'name': name, 'kind': 'mesh', 'material': 'default',
            'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
            'params': {}, 'geometry': {'parts': [{'id': part_id, 'path': path.name,
                'format': 'ply', 'artifact_sha256': file_sha256(path), 'material': 'default'}]}}
        if ancestor:
            entity['parent'] = ancestor
        source['entities'].append(entity)
    service = StudioService(ProjectStore.create(root, source=source))
    service.call('actor.rig', {'entity_id': 'fin', 'actor_id': 'fin-actor',
                             'body_plan': 'chain', 'joint_count': joints})
    source = service.store.snapshot()
    actor = source['actors']['fin-actor']
    actor['skin']['joint_indices'] = [[0, 0, 0, 0], [1, 0, 0, 0], [2, 0, 0, 0], [0, 0, 0, 0]]
    actor['skin']['weights'] = [[1., 0, 0, 0]] * 4
    service.call('source.replace', {'source': source})
    return service, child, faces


def analytical_coordinates(vertices):
    faces, weights = [], []
    for x, _, z in vertices:
        z = z / 2
        if x >= z:
            faces.append([0, 1, 2]); weights.append([1 - x, x - z, z])
        else:
            faces.append([0, 2, 3]); weights.append([1 - z, x, z - x])
    return np.array(faces), np.array(weights)


def decoded_child(gltf, seconds):
    node_index = next(i for i, node in enumerate(gltf.nodes)
        if (node.extras or {}).get('imaginery_entity_id') == 'membrane')
    node = gltf.nodes[node_index]; mesh = gltf.meshes[node.mesh]
    selected = copy.deepcopy(gltf)
    selected.animations[0].channels = [c for c in selected.animations[0].channels
        if c.target.path != 'weights' or c.target.node == node_index]
    channels = reader._channels(selected, node_index, len(mesh.weights))
    nodes = reader._sample_nodes(gltf, channels, seconds)
    worlds = reader._worlds(gltf, nodes)
    skin = gltf.skins[node.skin]
    inverse = reader._accessor(gltf, skin.inverseBindMatrices).reshape(-1, 4, 4).transpose(0, 2, 1)
    palette = np.array([np.linalg.inv(worlds[node_index]) @ worlds[joint] @ inverse[i]
                        for i, joint in enumerate(skin.joints)])
    primitive = mesh.primitives[0]; attributes = primitive.attributes
    positions = reader._accessor(gltf, attributes.POSITION)
    normals = reader._accessor(gltf, attributes.NORMAL)
    for weight, target in zip(nodes[node_index].weights, primitive.targets):
        positions += weight * reader._accessor(gltf, reader._attribute(target, 'POSITION'))
        normals += weight * reader._accessor(gltf, reader._attribute(target, 'NORMAL'))
    indices = reader._accessor(gltf, attributes.JOINTS_0)
    weights = reader._accessor(gltf, attributes.WEIGHTS_0)
    positions = np.einsum('nk,nkij,nj->ni', weights, palette[indices],
                          np.c_[positions, np.ones(len(positions))])[:, :3]
    normals = np.einsum('nk,nkij,nj->ni', weights, palette[indices, :3, :3], normals)
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    return positions, normals, primitive


def test_independent_fin_public_route_has_analytical_skin_morph_and_export(tmp_path):
    service, _, _ = fixture(tmp_path)
    try:
        service.call('actor.retarget', {'actor_id': 'fin-actor', 'source_actor_id': 'fin-actor',
            'motion_id': 'fin-flex', 'frames': [{'time': 0., 'pose': {}},
                {'time': 1., 'pose': {'joint_0': {'euler_deg': [4, 0, -8]},
                                     'joint_1': {'euler_deg': [12, 7, 18]},
                                     'joint_2': {'euler_deg': [-5, 11, 22]}}},
                {'time': 2., 'pose': {}}]})
        source = service.store.snapshot(); rest = source['actors']['fin-actor']['rest_mesh']
        vertices, faces = np.array(rest['vertices']), np.array(rest['faces'])
        basis = np.zeros((2, 4, 3))
        basis[0, :, 1] = .08 * vertices[:, 2]
        basis[1, :, 0] = .03 * vertices[:, 0] * vertices[:, 2]
        target = {'entity_id': 'fin', 'vertices': vertices, 'faces': faces, 'active': np.ones(4, bool),
            'parts': rest['parts'], 'world_transform': np.eye(4), 'inferred_anchors': []}
        source = author_actor_face_clip(source, target, np.array([0., 1., 2.]), basis,
            np.array([[0., 0.], [1., .4], [0., .2]]), ['fin-bulge', 'fin-stretch'], tmp_path,
            {'kind': 'independent-planar-fin'}, {'actor_id': 'fin-actor', 'body_motion_id': 'fin-flex',
                'normal_policy': 'target_linear'})['source']
        service.call('source.replace', {'source': source})
        before = service.store.snapshot()
        bound = service.call('actor.attach_surface', {'actor_id': 'fin-actor', 'parent_part_id': 'plate',
            'entity_id': 'membrane', 'profile': 'explicit', 'deformation_profile': 'surface_weight_lbs',
            'expected_revision': before['revision']})
        source = service.store.snapshot()
        preserved = copy.deepcopy(source); preserved.pop('actor_attachments'); preserved['revision'] = before['revision']
        assert preserved == before
        document = json.loads((tmp_path / bound['binding']['path']).read_text())
        with np.load(tmp_path / document['coordinates']['path'], allow_pickle=False) as arrays:
            child_rest = arrays['child_rest_positions'].copy()
            analytic_faces, analytic_bary = analytical_coordinates(child_rest)
            np.testing.assert_array_equal(arrays['anchor_vertex_indices'], analytic_faces)
            np.testing.assert_allclose(arrays['anchor_barycentric_weights'], analytic_bary, rtol=0, atol=.000000000001)
        exported = service.call('export.glb', {'path': str(tmp_path / 'fin.glb'),
            'export_mode': 'animated', 'candidate_only': True})
        gltf = GLTF2().load(exported['path'])
        primitive = decoded_child(gltf, .37)[2]
        exact_parent_joint = np.array([0, 1, 2, 0])
        expected_skin = np.zeros((4, 3))
        for vertex in range(4):
            for corner in range(3):
                expected_skin[vertex, exact_parent_joint[analytic_faces[vertex, corner]]] += analytic_bary[vertex, corner]
        joints = reader._accessor(gltf, primitive.attributes.JOINTS_0)
        weights = reader._accessor(gltf, primitive.attributes.WEIGHTS_0)
        delivered_skin = np.zeros_like(expected_skin)
        for vertex in range(4):
            for slot in range(4):
                delivered_skin[vertex, joints[vertex, slot]] += weights[vertex, slot]
        np.testing.assert_allclose(delivered_skin, expected_skin, rtol=0, atol=.0000001)
        for k, target in enumerate(primitive.targets):
            expected = np.sum(analytic_bary[:, :, None] * basis[k, analytic_faces], axis=1) @ CONVERSION.T
            actual = reader._accessor(gltf, reader._attribute(target, 'POSITION'))
            np.testing.assert_allclose(actual, expected.astype('<f4'), rtol=0, atol=.00000001)
        positions = []
        for seconds in [0., .37, 1., 1.63, 2.]:
            snapshot = prepare_snapshot(source, tmp_path, time=seconds)
            entity = next(e for e in snapshot['entities'] if e['id'] == 'membrane')
            actual_v, actual_f, actual_n, actual_uv = reader._native_arrays(entity['geometry']['parts'][0], tmp_path)
            p, n, primitive = decoded_child(gltf, seconds)
            corners = reader._accessor(gltf, primitive.indices).ravel()
            np.testing.assert_allclose(p[corners], actual_v[actual_f.ravel()] @ CONVERSION.T, rtol=0, atol=.000001)
            np.testing.assert_allclose(n[corners], actual_n[actual_f.ravel()] @ CONVERSION.T, rtol=0, atol=.000002)
            np.testing.assert_array_equal(reader._accessor(gltf, primitive.attributes.TEXCOORD_0), child_rest[:, [0, 2]].astype('<f4'))
            positions.append(p)
        assert np.max(np.abs(positions[2] - positions[0])) > .05
        assert service.store.snapshot() == source
    finally:
        service.manager.close()


def test_public_fifth_support_rejection_preserves_source(tmp_path):
    service, _, _ = fixture(tmp_path, joints=5)
    try:
        source = service.store.snapshot(); parent = source['actors']['fin-actor']
        parent['skin']['joint_indices'] = [[0, 1, 0, 0], [2, 3, 0, 0], [4, 0, 0, 0], [0, 0, 0, 0]]
        parent['skin']['weights'] = [[.5, .5, 0, 0], [.5, .5, 0, 0], [1., 0, 0, 0], [1., 0, 0, 0]]
        service.call('source.replace', {'source': source})
        before = service.store.snapshot()
        with pytest.raises(ValueError, match='more than four'):
            service.call('actor.attach_surface', {'actor_id': 'fin-actor', 'parent_part_id': 'plate',
                'entity_id': 'membrane', 'profile': 'explicit', 'deformation_profile': 'surface_weight_lbs',
                'expected_revision': before['revision']})
        assert service.store.snapshot() == before
    finally:
        service.manager.close()
