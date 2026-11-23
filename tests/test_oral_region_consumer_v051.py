"""Actual oral GLB bytes, source controls and native packets are independently read."""
import copy
import importlib.util
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from pygltflib import GLTF2

from imaginery.assets import export_glb
from imaginery.face_body_composition import author_actor_face_clip
from imaginery.snapshot import prepare_snapshot
from test_oral_region_v051 import oral_scene
from test_face_normal_consumer_v051 import _replace_accessor, _append_float


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('independent_oral_consumer', ROOT / 'tools/consume_oral_region_v051.py')
consumer = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(consumer)
TIMES = (0., .17, .43, .7, .91, 1.3, 1.69, 2.)


def _capture(root, source, times=TIMES, name='oral.glb'):
    samples = [{'time_seconds': t, 'snapshot': prepare_snapshot(source, root, time=t)} for t in times]
    path = root / name
    export_glb(samples[len(samples) // 2]['snapshot'], root, path, export_mode='animated', source_snapshot=source)
    return {'root': root, 'source': source, 'samples': samples, 'path': path}


@pytest.fixture(scope='module')
def oral(tmp_path_factory):
    root = tmp_path_factory.mktemp('oral-consumer')
    service, _, source, _ = oral_scene(root)
    try:
        return _capture(root, source)
    finally:
        service.manager.close()


def _primitive(gltf, part_id):
    actor = next(node for node in gltf.nodes if (node.extras or {}).get('imaginery_entity_id') == 'ribbon')
    return next(p for p in gltf.meshes[actor.mesh].primitives if p.extras['source_part_id'] == part_id)


def _check(fixture, gltf=None, output=None):
    path = fixture['path']
    if gltf is not None:
        path = output; gltf.save_binary(str(path))
    return consumer.compare_glb(fixture['source'], fixture['samples'], fixture['root'], path)


def test_actual_native_and_glb_oral_parts_follow_source_jaw_and_remain_rigid(oral):
    report = _check(oral)
    assert report['passed'], report
    assert all(report['checks'].values())
    assert {row['role'] for row in report['materials']} == {'upper_teeth', 'lower_teeth', 'lining', 'tongue'}
    assert all(row['passed'] for row in report['jaw_clock'])
    assert len(report['samples']) == len(TIMES)
    assert all(row['glb']['passed'] and row['native']['passed'] for sample in report['samples'] for row in sample['rigid_parts'])
    assert all(not row['native_rim_measurements']['visible_aperture_claimed'] for row in report['samples'])
    assert not report['visual_acceptance_claimed']


def test_interior_wrong_jaw_rotation_fails_with_all_authored_keys_unchanged(oral, tmp_path):
    gltf = GLTF2().load(str(oral['path'])); animation = gltf.animations[0]
    jaw = next(i for i, node in enumerate(gltf.nodes) if (node.extras or {}).get('imaginery_joint_id') == 'test-jaw')
    channel = next(row for row in animation.channels if row.target.node == jaw and row.target.path == 'rotation')
    sampler = animation.samplers[channel.sampler]
    original_times = consumer.face._accessor(gltf, sampler.input).ravel()
    original_values = consumer.face._accessor(gltf, sampler.output)
    assert np.array_equal(original_times, np.asarray([0., .7, 1.3, 2.], dtype=np.float32))
    # Preserve every authored quaternion, including both endpoints. Insert a
    # wrong rest quaternion at an originally unkeyed interior observation.
    sampler.input = _append_float(gltf, np.r_[original_times[0], .43, original_times[1:]], 'SCALAR')
    sampler.output = _append_float(gltf, np.vstack([original_values[0], original_values[0], original_values[1:]]), 'VEC4')
    report = _check(oral, gltf, tmp_path / 'wrong-interior-jaw.glb')
    assert not report['passed']
    assert not report['checks']['jaw_clock_keys']
    assert not report['checks']['jaw_rotation_source_equation']
    assert report['checks']['dental_rigidity_native_and_glb']  # Wrong motion is still rigid.
    original_keys = {0., .7, 1.3, 2.}
    native = report['native_glb_geometry']
    assert all(all(part['checks'].values()) for sample in native['samples'] if sample['time_seconds'] in original_keys for part in sample['parts'])
    assert any(not part['checks']['position'] for sample in native['samples'] if sample['time_seconds'] == .43 for part in sample['parts'] if part['part_id'] == 'oral-lower')


def _delayed_source(source, root, initial=None):
    actor = source['actors']['ribbon-actor']; prior = actor['facial_composition']
    with np.load(root / prior['deformation']['path'], allow_pickle=False) as data:
        arrays = {key: data[key].copy() for key in data.files}
    record = source['face_performances'][prior['performance_id']]
    weights = arrays['weights'].copy()
    if initial is not None:
        weights[0] = initial
    target = {'entity_id': actor['entity_id'], 'vertices': np.asarray(actor['rest_mesh']['vertices']),
              'faces': np.asarray(actor['rest_mesh']['faces']), 'active': arrays['active'],
              'parts': actor['rest_mesh']['parts'], 'world_transform': np.asarray(record['world_transform']),
              'inferred_anchors': [],
              'oral_region': (actor['oral_region'], consumer._arrays(actor['oral_region']['support'], root))}
    result = author_actor_face_clip(source, target, arrays['times'], arrays['basis'], weights,
        record['names'], root, {'method': 'delayed consumer fixture'},
        {'actor_id': 'ribbon-actor', 'body_motion_id': 'bend', 'normal_policy': 'target_linear',
         'start_seconds': .6, 'loop': False})
    return result['source']


def test_delayed_zero_onset_keeps_prestart_jaw_neutral_on_the_face_clock(tmp_path):
    service, _, source, _ = oral_scene(tmp_path)
    try:
        source = _delayed_source(source, tmp_path)
        rounded = np.float32(.6)
        before = float(np.nextafter(rounded, np.float32(-np.inf)))
        after = float(np.nextafter(rounded, np.float32(np.inf)))
        midpoint = (before + float(rounded)) / 2
        times = sorted(set([0., .3, .59, before, midpoint, .6, float(rounded), after, .83, 1.3, 1.9, 2.6]))
        fixture = _capture(tmp_path, source, times, 'delayed.glb')
        report = _check(fixture)
        assert report['passed'], report
        assert report['checks']['source_morph_clock_and_values']
        assert report['checks']['jaw_rotation_source_equation']
        sampled = {row['time_seconds']: row for row in report['jaw_clock']}
        assert all(sampled[t]['source_angle_deg'] == 0 for t in (0., .3, .59, before, midpoint, .6))
        assert sampled[1.3]['source_angle_deg'] == pytest.approx(18.)
        # An early jaw channel is rejected independently of the face weights.
        gltf = GLTF2().load(str(fixture['path'])); animation = gltf.animations[0]
        jaw = next(i for i, node in enumerate(gltf.nodes) if (node.extras or {}).get('imaginery_joint_id') == 'test-jaw')
        channel = next(c for c in animation.channels if c.target.node == jaw and c.target.path == 'rotation')
        sampler = animation.samplers[channel.sampler]
        clock = consumer.face._accessor(gltf, sampler.input).ravel()
        rotations = consumer.face._accessor(gltf, sampler.output)
        keep = clock >= np.float32(.6)
        sampler.input = _append_float(gltf, clock[keep] - np.float32(.6), 'SCALAR')
        sampler.output = _append_float(gltf, rotations[keep], 'VEC4')
        wrong = _check(fixture, gltf, tmp_path / 'early-jaw.glb')
        assert not wrong['passed']
        assert any(not row['passed'] for row in wrong['jaw_clock'] if row['time_seconds'] in (0., .3, .59))
    finally:
        service.manager.close()


def test_delayed_nonzero_onset_is_rejected_and_authoritative_source_is_unchanged(tmp_path):
    service, _, source, _ = oral_scene(tmp_path)
    try:
        before = service.store.snapshot()
        with pytest.raises(ValueError, match='(?i)(delayed.*zero|zero.*delayed)'):
            _delayed_source(source, tmp_path, [.45, 0.])
        assert service.store.snapshot() == before
        assert source == before
    finally:
        service.manager.close()


@pytest.mark.parametrize('part_id', ['oral-upper', 'oral-lower'])
def test_rigid_dental_morph_offsets_are_rejected(oral, tmp_path, part_id):
    gltf = GLTF2().load(str(oral['path'])); primitive = _primitive(gltf, part_id)
    index = consumer.face._attribute(primitive.targets[0], 'POSITION')
    values = consumer.face._accessor(gltf, index); values[0, 0] = .001
    _replace_accessor(gltf, index, values)
    report = _check(oral, gltf, tmp_path / (part_id + '-morph.glb'))
    assert not report['passed']
    assert any('rigid dental shell contains a morph offset' in row.get('reason', '') for row in report['failures'])


def test_nonrigid_dental_skin_transform_fails_shape_measurement(oral, tmp_path):
    gltf = GLTF2().load(str(oral['path'])); skin = gltf.skins[0]
    index = next(i for i, node in enumerate(skin.joints) if (gltf.nodes[node].extras or {}).get('imaginery_joint_id') == 'test-jaw')
    values = consumer.face._accessor(gltf, skin.inverseBindMatrices).copy()
    matrix = values[index].reshape(4, 4, order='F').copy(); matrix[0, :3] *= 1.04
    values[index] = matrix.reshape(16, order='F')
    _replace_accessor(gltf, skin.inverseBindMatrices, values)
    report = _check(oral, gltf, tmp_path / 'stretched-dental-bind.glb')
    assert not report['passed']
    assert not report['checks']['dental_rigidity_native_and_glb']
    assert all(part['native']['passed'] for sample in report['samples'] for part in sample['rigid_parts'])
    assert any(not part['glb']['passed'] for sample in report['samples'] for part in sample['rigid_parts'] if part['part_id'] == 'oral-lower')


def test_wrong_oral_material_assignment_is_not_hidden_by_correct_geometry(oral, tmp_path):
    gltf = GLTF2().load(str(oral['path']))
    _primitive(gltf, 'oral-tongue').material = _primitive(gltf, 'fabric').material
    report = _check(oral, gltf, tmp_path / 'wrong-tongue-material.glb')
    assert not report['passed'] and report['checks']['native_glb_geometry']
    assert not report['checks']['oral_materials']
    assert not next(row for row in report['materials'] if row['role'] == 'tongue')['checks']['actual_assignment']


def test_duplicate_oral_part_binding_is_rejected(oral, tmp_path):
    gltf = GLTF2().load(str(oral['path']))
    _primitive(gltf, 'oral-tongue').extras['source_part_id'] = 'oral-lower'
    report = _check(oral, gltf, tmp_path / 'duplicate-part.glb')
    assert not report['passed']
    assert any('repeats or changes oral part ownership' in row.get('reason', '') for row in report['failures'])


def test_retained_diffuse_pixels_and_sampling_are_decoded_from_the_actual_glb(tmp_path):
    service, _, source, _ = oral_scene(tmp_path)
    try:
        image = np.array([[[201, 111, 93, 0], [178, 144, 129, 255]],
                          [[230, 218, 185, 255], [137, 60, 71, 100]]], dtype=np.uint8)
        path = tmp_path / 'oral-diffuse.png'; Image.fromarray(image).save(path)
        source['materials']['oral-test']['textures']['base_color'] = {
            'path': path.name, 'sha256': consumer.face._sha(path), 'color_space': 'sRGB',
            'wrap': 'clamp', 'filter': 'bilinear', 'uv_scale': [1., 1.], 'uv_offset': [0., 0.]}
        fixture = _capture(tmp_path, source, name='textured-oral.glb')
        report = _check(fixture)
        assert report['passed'], report
        assert all(row['checks']['diffuse_pixels'] and row['checks']['opaque_map'] for row in report['materials'])
        gltf = GLTF2().load(str(fixture['path'])); material = gltf.materials[_primitive(gltf, 'oral-tongue').material]
        texture = gltf.textures[material.pbrMetallicRoughness.baseColorTexture.index]
        gltf.samplers[texture.sampler].wrapS = 10497
        wrong = _check(fixture, gltf, tmp_path / 'repeated-oral-texture.glb')
        assert not wrong['passed'] and wrong['checks']['native_glb_geometry']
        assert all(row['checks']['diffuse_pixels'] for row in wrong['materials'])
        assert any(not row['checks']['texture_sampling'] for row in wrong['materials'])
    finally:
        service.manager.close()


def test_original_obj_correspondence_rejects_consistent_unconverted_uvs_with_unchanged_texture(tmp_path):
    # Both retained native and exported GLB UVs may agree with each other while
    # missing the OBJ conversion. Exercise the original-source comparison
    # directly, so a generic native/GLB mismatch is not the reason for failure.
    obj = tmp_path / 'asymmetric-tooth-corners.obj'
    obj.write_text('v 0 0 0\nv 1 0 0\nv 1 0 1\nv 0 0 1\n'
                   'vt 0.11 0.17\nvt 0.37 0.19\nvt 0.39 0.43\nvt 0.13 0.47\n'
                   'f 1/1 2/2 3/3 4/4\n')
    texture = tmp_path / 'tooth-diffuse.png'
    Image.fromarray(np.array([[[201, 195, 188], [210, 205, 201]],
                             [[134, 41, 48], [115, 31, 39]]], dtype=np.uint8)).save(texture)
    raw_obj = obj.read_bytes(); raw_texture = texture.read_bytes()
    _, uv, faces, charts, _ = consumer._obj(obj)
    indices = np.arange(len(faces))
    trace = {'source_uv': uv.copy(), 'source_uv_indices': np.arange(len(uv)),
             'source_triangle_uv_indices': charts.copy()}
    declaration = {'source_convention': 'OBJ bottom-origin V',
                   'retained_convention': 'native bitmap/PLY and glTF top-origin V',
                   'operation': 'v = 1 - source_v', 'source_uv_preserved': True}
    converted = uv.copy(); converted[:, 1] = 1 - converted[:, 1]
    correct = {'faces': faces, 'uv': converted.astype(np.float32)}
    report = consumer._original_corner_uvs(correct, uv, charts, indices, trace, declaration)
    assert report['passed'], report
    wrong_native = {'faces': faces.copy(), 'uv': uv.astype(np.float32)}
    wrong_export = copy.deepcopy(wrong_native)
    assert np.array_equal(wrong_native['uv'][faces], wrong_export['uv'][faces])
    wrong = consumer._original_corner_uvs(wrong_export, uv, charts, indices, trace, declaration)
    assert not wrong['passed'] and not wrong['corner_uv_exact']
    assert wrong['source_uv_trace_exact'] and wrong['uv_conversion_declared']
    assert obj.read_bytes() == raw_obj and texture.read_bytes() == raw_texture


def test_converted_retained_uvs_do_not_hide_an_altered_original_uv_trace():
    raw_uv = np.array([[.1, .13], [.23, .17], [.31, .38]])
    charts = np.array([[0, 1, 2]]); indices = np.array([0])
    retained = raw_uv.copy(); retained[:, 1] = 1 - retained[:, 1]
    primitive = {'faces': charts, 'uv': retained.astype(np.float32)}
    trace = {'source_uv': retained.copy(), 'source_uv_indices': np.arange(3),
             'source_triangle_uv_indices': charts.copy()}
    declaration = {'source_convention': 'OBJ bottom-origin V',
                   'retained_convention': 'native bitmap/PLY and glTF top-origin V',
                   'operation': 'v = 1 - source_v', 'source_uv_preserved': True}
    report = consumer._original_corner_uvs(primitive, raw_uv, charts, indices, trace, declaration)
    assert report['corner_uv_exact'] and report['uv_conversion_declared']
    assert not report['source_uv_trace_exact'] and not report['passed']


def test_source_total_transfer_is_consumed_from_prior_skin_and_actual_glb(tmp_path):
    service, _, source, _ = oral_scene(tmp_path, skin_transfer='source_total_fraction')
    try:
        fixture = _capture(tmp_path, source, name='source-total-oral.glb')
        report = _check(fixture)
        assert report['passed'], report
        assert report['skin_transfer']['mode'] == 'source_total_fraction'
        assert all(report['skin_transfer']['checks'].values())
        assert report['skin_transfer']['positive_source_support_vertices'] > 0
        assert report['skin_transfer']['zero_source_support_vertices'] > 0
        assert report['checks']['exported_prior_skin_matches_source']
        assert report['checks']['dental_rigidity_native_and_glb']
        assert report['checks']['jaw_rotation_source_equation']
    finally:
        service.manager.close()


def test_relabelled_parent_split_fails_the_total_source_equation(oral):
    actor = copy.deepcopy(oral['source']['actors']['ribbon-actor'])
    binding = actor['oral_region']; support = consumer._arrays(binding['support'], oral['root'])
    assert binding['skin_transfer'] == 'parent_fraction'
    binding['skin_transfer'] = 'source_total_fraction'
    binding['rebind']['body_motion_inside_jaw_support_rebound'] = True
    report = consumer._skin_transfer(actor, binding, support, oral['root'])
    assert not report['passed']
    assert report['checks']['zero_support_rows_exact']
    assert report['checks']['prior_skin_semantic_digest']
    assert report['checks']['neutral_body_rebind_declared']
    assert not report['checks']['jaw_share_matches_policy']
    assert not report['checks']['old_influence_transfer_matches_policy']


def test_zero_source_support_requires_exact_prior_skin_rows(oral):
    actor = copy.deepcopy(oral['source']['actors']['ribbon-actor'])
    binding = actor['oral_region']; support = consumer._arrays(binding['support'], oral['root'])
    protected = int(np.flatnonzero(support['jaw_fraction'] == 0)[0])
    before = np.asarray(actor['skin']['weights'][protected]).copy()
    largest = int(np.argmax(before)); target = (largest + 1) % 4
    actor['skin']['weights'][protected][largest] -= .01
    actor['skin']['weights'][protected][target] += .01
    actor['skin']['joint_indices'][protected][target] = 1 - actor['skin']['joint_indices'][protected][largest]
    report = consumer._skin_transfer(actor, binding, support, oral['root'])
    assert not report['passed'] and not report['checks']['zero_support_rows_exact']
    assert report['checks']['jaw_share_matches_policy']


def test_actual_glb_old_skin_rows_cannot_change_behind_correct_source_policy(oral, tmp_path):
    gltf = GLTF2().load(str(oral['path'])); primitive = _primitive(gltf, 'fabric')
    weights = consumer.face._accessor(gltf, primitive.attributes.WEIGHTS_0)
    indices = consumer.face._accessor(gltf, primitive.attributes.JOINTS_0)
    row = next(i for i in range(len(weights)) if np.count_nonzero(weights[i]) == 2
               and indices[i, 0] != indices[i, 1])
    first, second = np.flatnonzero(weights[row])
    amount = min(.01, float(weights[row, first]) / 2)
    weights[row, first] -= amount; weights[row, second] += amount
    _replace_accessor(gltf, primitive.attributes.WEIGHTS_0, weights)
    report = _check(oral, gltf, tmp_path / 'wrong-old-skin.glb')
    assert not report['passed']
    assert report['checks']['prior_skin_transfer_policy']
    assert not report['checks']['exported_prior_skin_matches_source']
    assert not report['exported_prior_skin']['fabric']['float32_weights_exact']
    assert report['checks']['dental_rigidity_native_and_glb']
