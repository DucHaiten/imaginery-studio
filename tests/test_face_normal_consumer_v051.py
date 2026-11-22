"""Actual continuous morph/skin GLB bytes are checked against native packets."""
import copy
import importlib.util
import io
from pathlib import Path

import numpy as np
from PIL import Image
import pytest
from pygltflib import Accessor, BufferView, GLTF2

from imaginery.assets import export_glb
from imaginery.face_body_composition import author_actor_face_clip
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore
from test_actor_surface_v051 import ribbon_scene, paint


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('continuous_face_normal_consumer', ROOT / 'tools/consume_face_normal_v051.py')
consumer = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(consumer)


@pytest.fixture(scope='module')
def composed(tmp_path_factory):
    root = tmp_path_factory.mktemp('continuous-face-normal')
    service = StudioService(ProjectStore.create(root, source=ribbon_scene(root, multipart=True)))
    try:
        service.call('actor.rig', {'entity_id': 'ribbon', 'actor_id': 'ribbon-actor',
            'body_plan': 'chain', 'joint_count': 2})
        paint(service)
        service.call('actor.retarget', {'actor_id': 'ribbon-actor', 'source_actor_id': 'ribbon-actor',
            'motion_id': 'bend-return', 'frames': [{'time': 0., 'pose': {}},
                {'time': 1.3, 'pose': {'joint_0': {'euler_deg': [0, 0, -10]},
                                    'joint_1': {'euler_deg': [20, 10, 40]}}},
                {'time': 2.6, 'pose': {}}]})
        source = service.store.snapshot(); rest = source['actors']['ribbon-actor']['rest_mesh']
        vertices = np.asarray(rest['vertices']); faces = np.asarray(rest['faces'])
        active = (np.arange(len(vertices)) < rest['parts'][0]['vertex_count']) & (vertices[:, 2] > .25) & (vertices[:, 2] < 1.05)
        basis = np.zeros((2, len(vertices), 3))
        height = np.sin(np.clip((vertices[:, 2] - .25) / .8, 0, 1) * np.pi)
        basis[0, active, 1] = .045 * height[active] * (1 + .4 * vertices[active, 0] / .08)
        basis[1, active, 0] = .012 * height[active] * (1 - (vertices[active, 0] / .08) ** 2)
        target = {'entity_id': 'ribbon', 'vertices': vertices, 'faces': faces, 'active': active,
                  'parts': rest['parts'], 'world_transform': np.eye(4), 'inferred_anchors': []}
        result = author_actor_face_clip(source, target, np.array([0., 1.3, 2.6]), basis,
            np.array([[0., 0.], [1., .6], [0., 0.]]), ['local-bulge', 'local-slide'], root,
            {'kind': 'authored-continuous-consumer-fixture'},
            {'actor_id': 'ribbon-actor', 'body_motion_id': 'bend-return', 'normal_policy': 'target_linear'})
        source = result['source']
        samples = [{'time_seconds': time, 'snapshot': prepare_snapshot(source, root, time=time)}
                   for time in (0., .17, .43, .79, 1.3, 1.69, 2.171, 2.6)]
        path = root / 'continuous.glb'
        export_glb(samples[4]['snapshot'], root, path, export_mode='animated', source_snapshot=source)
        return {'root': root, 'source': source, 'samples': samples, 'path': path, 'active': active}
    finally:
        service.manager.close()


def _actor(gltf):
    node = next(node for node in gltf.nodes if (node.extras or {}).get('imaginery_entity_id') == 'ribbon')
    return node, gltf.meshes[node.mesh].primitives[0]


def _replace_accessor(gltf, index, values):
    value = gltf.accessors[index]; view = gltf.bufferViews[value.bufferView]
    dimensions = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}[value.type]
    assert value.componentType == 5126
    binary = bytearray(gltf.binary_blob())
    array = np.ndarray((value.count, dimensions), dtype='<f4', buffer=binary,
        offset=(view.byteOffset or 0) + (value.byteOffset or 0), strides=(view.byteStride or dimensions * 4, 4))
    array[:] = np.asarray(values).reshape(array.shape)
    gltf.set_binary_blob(bytes(binary))


def _append_float(gltf, values, kind):
    values = np.asarray(values, dtype='<f4'); components = 1 if kind == 'SCALAR' else 4
    values = values.reshape(-1, components)
    binary = bytearray(gltf.binary_blob()); binary += b'\0' * ((-len(binary)) % 4)
    gltf.bufferViews.append(BufferView(buffer=0, byteOffset=len(binary), byteLength=values.nbytes))
    binary += values.tobytes(); gltf.buffers[0].byteLength = len(binary)
    gltf.accessors.append(Accessor(bufferView=len(gltf.bufferViews) - 1, byteOffset=0,
        componentType=5126, count=len(values), type=kind))
    gltf.set_binary_blob(bytes(binary))
    return len(gltf.accessors) - 1


def _report(composed, gltf, path):
    gltf.save_binary(str(path))
    return consumer.compare_glb(composed['source'], composed['samples'], composed['root'], path)


def test_continuous_actual_glb_matches_native_morph_skin_normals_and_metric_uv(composed):
    report = consumer.compare_glb(composed['source'], composed['samples'], composed['root'], composed['path'])
    assert report['passed'], report
    assert report['checks']['endpoint_samples'] and report['checks']['off_key_samples']
    assert report['checks']['protected_morph_deltas_exact'] and report['checks']['exact_part_ownership']
    assert len(report['samples']) == 8
    assert {p['part_id'] for row in report['samples'] for p in row['parts']} == {'fabric', 'unpainted-trim'}
    assert all(p['uv_exact'] for row in report['samples'] for p in row['parts'])
    assert max(p['position_max_m'] for row in report['samples'] for p in row['parts']) <= .000001
    assert max(p['normal_component_max'] for row in report['samples'] for p in row['parts']) <= .000002


def test_changed_morph_normal_bytes_fail_at_actual_fractional_samples(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path'])); _, primitive = _actor(gltf)
    index = consumer._attribute(primitive.targets[0], 'NORMAL')
    normals = consumer._accessor(gltf, index)
    vertex = int(np.flatnonzero(composed['active'])[0]); normals[vertex, 0] += .25
    _replace_accessor(gltf, index, normals)
    report = _report(composed, gltf, tmp_path / 'wrong-morph-normal.glb')
    assert not report['passed']
    assert any(not p['checks']['normal'] for row in report['samples'] if row['time_seconds'] == .43 for p in row['parts'])
    assert all(p['checks']['position'] for row in report['samples'] for p in row['parts'])


def test_off_key_joint_rotation_corruption_fails_while_original_keys_match(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path'])); animation = gltf.animations[0]
    channel = next(c for c in animation.channels if c.target.path == 'rotation')
    sampler = animation.samplers[channel.sampler]
    times = consumer._accessor(gltf, sampler.input).ravel()
    rotations = consumer._accessor(gltf, sampler.output)
    assert np.array_equal(times, np.asarray([0, 1.3, 2.6], dtype=np.float32))
    # Add a separate off-key rotation without changing any authored key value.
    rotations = np.vstack([rotations[0], [np.sin(.32), 0, 0, np.cos(.32)], rotations[1:]])
    sampler.input = _append_float(gltf, [0, .43, 1.3, 2.6], 'SCALAR')
    sampler.output = _append_float(gltf, rotations, 'VEC4')
    report = _report(composed, gltf, tmp_path / 'wrong-off-key-joint.glb')
    assert not report['passed']
    assert all(all(p['checks'].values()) for row in report['samples'] if row['time_seconds'] in (0, 1.3, 2.6) for p in row['parts'])
    assert any(not p['checks']['position'] for row in report['samples'] if row['time_seconds'] == .43 for p in row['parts'])


def test_changed_metric_uv_is_not_hidden_by_correct_morph_normals(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path'])); _, primitive = _actor(gltf)
    index = primitive.attributes.TEXCOORD_0; uv = consumer._accessor(gltf, index)
    uv[0, 0] += .01; _replace_accessor(gltf, index, uv)
    report = _report(composed, gltf, tmp_path / 'wrong-metric-uv.glb')
    assert not report['passed']
    assert any(not p['uv_exact'] for row in report['samples'] for p in row['parts'])
    assert all(p['checks']['normal'] and p['checks']['position'] for row in report['samples'] for p in row['parts'])


@pytest.mark.parametrize('unsupported', ['interpolation', 'target_form'])
def test_unsupported_animation_or_morph_forms_fail_closed(composed, tmp_path, unsupported):
    gltf = GLTF2().load(str(composed['path'])); _, primitive = _actor(gltf)
    if unsupported == 'interpolation':
        gltf.animations[0].samplers[0].interpolation = 'CUBICSPLINE'
    else:
        target = primitive.targets[0]
        if isinstance(target, dict):
            target['TANGENT'] = target['NORMAL']
        else:
            target.TANGENT = target.NORMAL
    report = _report(composed, gltf, tmp_path / (unsupported + '.glb'))
    assert not report['passed']
    assert any('Unsupported animation interpolation' in f['reason'] or 'morph POSITION/NORMAL only' in f['reason'] for f in report['failures'])


def test_protected_normal_delta_fails_before_any_sample_can_accept_it(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path'])); _, primitive = _actor(gltf)
    index = consumer._attribute(primitive.targets[0], 'NORMAL'); normals = consumer._accessor(gltf, index)
    normals[0, 0] = .05; _replace_accessor(gltf, index, normals)
    report = _report(composed, gltf, tmp_path / 'changed-protected-normal.glb')
    assert not report['passed'] and not report['samples']
    assert any('protected' in failure['reason'] for failure in report['failures'])


def test_an_extra_node_cannot_duplicate_the_owned_actor_mesh(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path'])); node, _ = _actor(gltf)
    duplicate = copy.deepcopy(node); duplicate.extras = {'imaginery_entity_id': 'foreign'}
    duplicate.children = []; duplicate.skin = None
    gltf.nodes.append(duplicate); gltf.scenes[0].nodes.append(len(gltf.nodes) - 1)
    report = _report(composed, gltf, tmp_path / 'duplicate-actor.glb')
    assert not report['passed']
    assert any('duplicates the owned native actor mesh' in failure['reason'] for failure in report['failures'])


def _material_report(composed, path):
    return consumer.compare_materials(composed['source'], composed['samples'][4]['snapshot'],
                                      composed['root'], path)


def test_painted_channels_and_all_original_material_assignments_are_consumed(composed):
    report = _material_report(composed, composed['path'])
    assert report['passed'], report
    assert report['painted_part'] == {'entity_id': 'ribbon', 'part_id': 'fabric',
                                      'stroke_ids': ['red-stripe']}
    assert len(report['assignments']) == 4
    assert sum(row['painted'] for row in report['assignments']) == 1
    assert report['channels']['base_color']['affected_texels'] > 0
    assert report['channels']['roughness']['affected_texels'] > 0
    assert report['checks']['normal_native_bytes']
    assert report['checks']['normal_glb_dimensions_and_texels']


def test_private_export_material_identity_can_differ_with_identical_owned_channels(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path'])); _, primitive = _actor(gltf)
    gltf.materials[primitive.material].extras['imaginery_material_id'] = 'cloth-paint-abcdef0123456789abcd'
    path = tmp_path / 'different-captured-cache-key.glb'; gltf.save_binary(str(path))
    report = _material_report(composed, path)
    assert report['passed'], report
    row = next(row for row in report['assignments'] if row['painted'])
    assert row['compiled_material_id'] != row['glb_material_id']


def test_tampered_packed_roughness_green_channel_fails_material_equation(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path'])); _, primitive = _actor(gltf)
    info = gltf.materials[primitive.material].pbrMetallicRoughness.metallicRoughnessTexture
    image = gltf.images[gltf.textures[info.index].source]
    view = gltf.bufferViews[image.bufferView]
    payload = gltf.binary_blob()[view.byteOffset or 0:(view.byteOffset or 0) + view.byteLength]
    pixels = np.asarray(Image.open(io.BytesIO(payload)).convert('RGB')).copy()
    pixels[0, 0, 1] = 255
    output = io.BytesIO(); Image.fromarray(pixels).save(output, format='PNG')
    changed = output.getvalue(); binary = bytearray(gltf.binary_blob())
    binary += b'\0' * ((-len(binary)) % 4)
    gltf.bufferViews.append(BufferView(buffer=0, byteOffset=len(binary), byteLength=len(changed)))
    binary += changed; gltf.buffers[0].byteLength = len(binary)
    image.bufferView = len(gltf.bufferViews) - 1; gltf.set_binary_blob(bytes(binary))
    path = tmp_path / 'changed-roughness-channel.glb'; gltf.save_binary(str(path))
    report = _material_report(composed, path)
    assert not report['passed']
    assert not report['checks']['roughness_glb_equation_and_factor']
    assert report['checks']['base_color_glb_equation_and_factor']
    assert report['checks']['normal_glb_dimensions_and_texels']
    assert all(row['passed'] for row in report['assignments'])


def test_unpainted_part_cannot_take_the_painted_material_assignment(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path'])); node, primitive = _actor(gltf)
    trim = gltf.meshes[node.mesh].primitives[1]; trim.material = primitive.material
    path = tmp_path / 'paint-leaked-to-trim.glb'; gltf.save_binary(str(path))
    report = _material_report(composed, path)
    assert not report['passed']
    assert not next(row for row in report['assignments']
                    if row['entity_id'] == 'ribbon' and row['part_id'] == 'unpainted-trim')['passed']
    assert all(report['checks'][name] for name in ('base_color_glb_equation_and_factor',
                                                  'roughness_glb_equation_and_factor'))
