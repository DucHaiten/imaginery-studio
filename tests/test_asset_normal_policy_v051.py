"""Native face-normal policy survives rigid GLB delivery and real consumers."""
import copy
import hashlib

import numpy as np
import pytest
from pygltflib import GLTF2
from scipy.spatial.transform import Rotation

from imaginery.assets import AssetError, export_glb
from imaginery.meshes import write_ply
from imaginery.production_check import inspect_export
from imaginery.store import ProjectStore, empty_project
import consume_asset_exports_v051 as consumer


CONVERSION = np.array([[1., 0., 0.], [0., 0., 1.], [0., -1., 0.]])


def project(tmp_path, *, flat=True, scale=(1.4, .6, 2.), multipart=False):
    root = tmp_path / 'project'
    root.mkdir()
    vertices = np.array([[0., 0., 0.], [.7, 0., 0.], [0., .8, 0.], [.7, .8, .4]], dtype='<f4')
    faces = np.array([[0, 1, 2], [1, 3, 2]], dtype=np.int32)
    normals = np.array([[0., 0., 1.], [-.2, -.2, 1.], [-.2, -.2, 1.], [-.4, -.4, 1.]])
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    normals = normals.astype('<f4')
    uv = np.array([[.05, .11], [.81, .13], [.14, .91], [.91, .85]], dtype='<f4')
    mesh = root / 'fold.ply'
    write_ply(mesh, vertices, faces, normals=normals, uv=uv)
    part = {'path': mesh.name, 'face_normals': flat,
            'artifact_sha256': hashlib.sha256(mesh.read_bytes()).hexdigest()}
    geometry = part
    if multipart:
        part['id'] = 'fold-part'
        # An inactive aggregate flag must not override the active part's flag.
        geometry = {'parts': [part], 'face_normals': not flat}
    source = empty_project('Owned rigid normal policy')
    source['materials']['default'] = {'id': 'default', 'name': 'Neutral fold', 'type': 'principled',
        'base_color': [.3, .4, .5], 'roughness': .6, 'metallic': 0, 'textures': {}, 'fields': {}}
    source['entities'] = [{'id': 'fold', 'name': 'Fold', 'kind': 'mesh', 'material': 'default',
        'position': [.13, -.2, .07], 'rotation': [12., -7., 33.], 'scale': list(scale),
        'parent': None, 'visible': True, 'params': {}, 'geometry': geometry}]
    return root, source, vertices, faces, normals, uv


def matrix(entity):
    result = np.eye(4)
    result[:3, :3] = Rotation.from_euler('xyz', entity['rotation'], degrees=True).as_matrix() @ np.diag(entity['scale'])
    result[:3, 3] = entity['position']
    return result


def normalized(values):
    return values / np.linalg.norm(values, axis=-1, keepdims=True)


@pytest.mark.parametrize('mode', ['source', 'static_snapshot', 'animated'])
@pytest.mark.parametrize('scale', [(1.4, .6, 2.), (-1.4, .6, 2.)])
@pytest.mark.parametrize('flat', [False, True])
def test_rigid_normals_uv_and_winding_match_source_through_two_glb_decoders(tmp_path, mode, scale, flat):
    root, source, vertices, faces, normals, uv = project(tmp_path, flat=flat, scale=scale)
    before = copy.deepcopy(source)
    ply_before = (root / 'fold.ply').read_bytes()
    output = tmp_path / 'fold.glb'
    if mode == 'animated' and scale[0] < 0:
        # Retain the existing explicit reflected-animation restriction. Native
        # rendering also rejects negative scale; static export has its own
        # supported reflected-winding representation, exercised below.
        with pytest.raises(AssetError, match='requires positive, nonsingular scale'):
            export_glb(source, root, output, export_mode=mode, source_snapshot=source)
        assert not output.exists() and not output.with_suffix('.export.json').exists()
        assert source == before and (root / 'fold.ply').read_bytes() == ply_before
        return
    export_glb(source, root, output, export_mode=mode, source_snapshot=source)
    report = consumer.compare_glb(source, root, output)
    assert report['passed'], report
    assert report['parts'][0]['checks']['raw_world_normals']
    assert report['parts'][0]['checks']['independent_trimesh_instance']
    assert source == before and (root / 'fold.ply').read_bytes() == ply_before

    gltf = GLTF2().load(output)
    node_row = next(row for row in consumer.gltf_nodes(gltf).values() if row['node'].mesh is not None)
    primitive = gltf.meshes[node_row['node'].mesh].primitives[0]
    positions = consumer.accessor(gltf, primitive.attributes.POSITION)
    actual_normals = consumer.accessor(gltf, primitive.attributes.NORMAL)
    actual_uv = consumer.accessor(gltf, primitive.attributes.TEXCOORD_0)
    actual_faces = consumer.accessor(gltf, primitive.indices).reshape(-1, 3)
    assert len(positions) == (len(faces) * 3 if flat else len(vertices))
    corners = faces[:, [0, 2, 1]] if mode != 'animated' and scale[0] < 0 else faces
    world = matrix(source['entities'][0])
    expected_positions = (vertices @ world[:3, :3].T + world[:3, 3]) @ CONVERSION.T
    delivered_positions = positions @ node_row['world'][:3, :3].T + node_row['world'][:3, 3]
    np.testing.assert_allclose(delivered_positions[actual_faces], expected_positions[corners], rtol=0, atol=.000001)
    np.testing.assert_array_equal(actual_uv[actual_faces], uv[corners])
    if flat:
        triangles = vertices[faces].astype(float)
        geometric = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        expected_normals = np.repeat(normalized(geometric @ np.linalg.inv(world[:3, :3]) @ CONVERSION.T)[:, None, :], 3, axis=1)
        assert primitive.extras['imaginery_normal_policy'] == 'geometric_face_corners'
    else:
        expected_normals = normalized(normals @ np.linalg.inv(world[:3, :3]) @ CONVERSION.T)[corners]
        assert 'imaginery_normal_policy' not in primitive.extras
    delivered_normals = normalized(actual_normals @ np.linalg.inv(node_row['world'][:3, :3]))
    np.testing.assert_allclose(delivered_normals[actual_faces], expected_normals, rtol=0, atol=.000001)


@pytest.mark.parametrize('flat', [False, True])
@pytest.mark.parametrize('scale', [(1.4, .6, 2.), (-1.4, .6, 2.)])
def test_active_part_normal_policy_overrides_inactive_aggregate_and_production_consumer_agrees(tmp_path, flat, scale):
    root, source, *_ = project(tmp_path, flat=flat, multipart=True, scale=scale)
    if scale[0] < 0:
        with pytest.raises(ValueError, match='Entity scale must be positive'):
            ProjectStore.create(root, source=source)
        assert not (root / 'project.json').exists()
        return
    store = ProjectStore.create(root, source=source)
    output = root / 'fold.glb'
    export_glb(store.snapshot(), root, output, export_mode='static_snapshot', source_snapshot=store.snapshot())
    report = inspect_export(store, {'path': str(output)})
    assert report['passed'], report
    assert consumer.compare_glb(store.snapshot(), root, output)['passed']


def test_actual_native_flat_normals_match_delivered_glb_under_nonuniform_scale(tmp_path):
    from imaginery import renderer
    root, source, vertices, faces, *_ = project(tmp_path)
    output = root / 'fold.glb'
    export_glb(source, root, output, export_mode='static_snapshot', source_snapshot=source)
    gltf = GLTF2().load(output)
    primitive = gltf.meshes[0].primitives[0]
    delivered = consumer.accessor(gltf, primitive.attributes.NORMAL)
    delivered_faces = consumer.accessor(gltf, primitive.indices).reshape(-1, 3)
    scene, _, _ = renderer._build(source, root, {'width': 32, 'height': 32, 'spp': 1, 'threads': 2})
    mi, _ = renderer._runtime()
    world = matrix(source['entities'][0])
    world_vertices = vertices @ world[:3, :3].T + world[:3, 3]
    triangles = vertices[faces].astype(float)
    expected = normalized(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]) @ np.linalg.inv(world[:3, :3]))
    for index, face in enumerate(faces):
        center = world_vertices[face].mean(0)
        ray = mi.Ray3f(mi.Point3f(center + expected[index] * .2), mi.Vector3f(-expected[index]))
        hit = scene.ray_intersect(ray)
        assert np.asarray(hit.is_valid()).all() and int(np.asarray(hit.prim_index)[0]) == index
        native = np.asarray(hit.sh_frame.n).ravel() @ CONVERSION.T
        np.testing.assert_allclose(delivered[delivered_faces[index]], np.tile(native, (3, 1)), rtol=0, atol=.000001)


def corrupt_normals(gltf):
    primitive = gltf.meshes[0].primitives[0]
    accessor = gltf.accessors[primitive.attributes.NORMAL]
    view = gltf.bufferViews[accessor.bufferView]
    payload = bytearray(gltf.binary_blob())
    values = np.ndarray((accessor.count, 3), dtype='<f4', buffer=payload,
                        offset=(view.byteOffset or 0) + (accessor.byteOffset or 0))
    values[-1] *= -1
    gltf.set_binary_blob(bytes(payload))


@pytest.mark.parametrize('flat', [False, True])
def test_consumers_reject_a_valid_length_but_wrong_normal_without_geometry_change(tmp_path, flat):
    root, source, *_ = project(tmp_path, flat=flat)
    store = ProjectStore.create(root, source=source)
    output = root / 'fold.glb'
    export_glb(store.snapshot(), root, output, export_mode='static_snapshot', source_snapshot=store.snapshot())
    gltf = GLTF2().load(output)
    corrupt_normals(gltf)
    gltf.save_binary(output)
    report = consumer.compare_glb(store.snapshot(), root, output)
    assert not report['passed'] and not report['parts'][0]['checks']['raw_world_normals']
    assert report['parts'][0]['checks']['raw_world_positions'] and report['parts'][0]['checks']['faces_exact']
    production = inspect_export(store, {'path': str(output)})
    assert not production['passed']
    assert any(row['code'] == 'export_normal_values_changed' for row in production['blockers'])


def test_portable_consumer_rejects_normal_policy_change_with_identical_ply_bytes(tmp_path):
    root, source, *_ = project(tmp_path, flat=True)
    changed = copy.deepcopy(source)
    changed['entities'][0]['geometry']['face_normals'] = False
    report = consumer.compare_relocated_source(source, root, changed, root)
    assert not report['passed']
    assert report['parts'][0]['checks']['ply_bytes_exact']
    assert not report['parts'][0]['checks']['normal_policy_exact']


def test_native_actor_flat_policy_fails_before_overwriting_an_export(tmp_path):
    root, source, vertices, faces, normals, uv = project(tmp_path)
    source['actors'] = {'actor': {'entity_id': 'fold', 'rest_mesh': {
        'vertices': vertices.tolist(), 'faces': faces.tolist(), 'normals': normals.tolist(), 'uv': uv.tolist()}}}
    output = root / 'previous.glb'
    output.write_bytes(b'previous-reviewed-export')
    with pytest.raises(AssetError, match='actor face_normals'):
        export_glb(source, root, output, export_mode='source', source_snapshot=source)
    assert output.read_bytes() == b'previous-reviewed-export'
    assert not output.with_suffix('.export.json').exists()


def test_imported_deformation_flat_policy_requires_explicit_static_snapshot(tmp_path):
    from imaginery.assets import import_model
    from test_assets import fixture
    input_path = tmp_path / 'animated.glb'
    fixture(input_path, animated=True)
    root = tmp_path / 'imported'
    imported = import_model(input_path, root, asset_id='deforming')
    source = empty_project('Imported deformation normal policy')
    source.update(revision=1, entities=imported['entities'], materials=imported['materials'])
    source['entities'][0]['geometry']['face_normals'] = True
    output = tmp_path / 'rejected.glb'
    with pytest.raises(AssetError, match='deformation with face_normals'):
        export_glb(source, root, output, export_mode='source', source_snapshot=source)
    assert not output.exists() and not output.with_suffix('.export.json').exists()
    export_glb(source, root, output, export_mode='static_snapshot', source_snapshot=source)
    assert consumer.compare_glb(source, root, output)['passed']


def test_nonmesh_face_policy_is_explicitly_rejected_before_output(tmp_path):
    source = empty_project('Unsupported analytic normal policy')
    source['entities'] = [{'id': 'sphere', 'kind': 'sphere', 'position': [0, 0, 0],
        'scale': [1, 1, 1], 'rotation': [0, 0, 0], 'material': 'default',
        'params': {'radius': 1}, 'geometry': {'face_normals': True}}]
    output = tmp_path / 'sphere.glb'
    with pytest.raises(AssetError, match='explicit rigid PLY or OBJ'):
        export_glb(source, tmp_path, output, export_mode='static_snapshot')
    assert not output.exists()
