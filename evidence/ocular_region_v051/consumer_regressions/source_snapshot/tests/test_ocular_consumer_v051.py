"""Actual off-key gaze/lid bytes are consumed independently of export metadata."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
import pytest
from pygltflib import Accessor, BufferView, GLTF2
import trimesh

from imaginery.assets import export_glb
from imaginery.actor_surface import attach_binding
from imaginery.authoring_surface_domain import apply_surface_domains
from imaginery.face_body_composition import author_actor_face_clip
from imaginery.face_performance import viseme_basis
from imaginery.geometry_v050 import _normals
from imaginery.meshes import write_ply
from imaginery.oral_region import validate_oral_binding
from imaginery.portability import bundle_project
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, empty_project


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('independent_ocular_consumer', ROOT / 'tools/consume_ocular_region_v051.py')
consumer = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(consumer)


def _source(root):
    """Explicit source eye owners and socket faces, not an anatomy qualification."""
    vertices, faces, eyes = [], [], []
    theta = np.linspace(0, 2 * np.pi, 16, endpoint=False)
    for side, x in [('left', -.027), ('right', .027)]:
        centre = np.array([x, 0., 0.]); start = len(vertices)
        for scale in (1., 1.4):
            vertices.extend(np.column_stack((x + .014 * scale * np.cos(theta),
                            np.full(16, -.015), .0045 * scale * np.sin(theta))).tolist())
        vertices.append([x, .012, 0.]); back = start + 32
        for index in range(16):
            a = start + index; b = start + (index + 1) % 16
            faces.extend([[a, b + 16, b], [a, a + 16, b + 16]])
        socket = []
        for index in range(16):
            socket.append(len(faces)); faces.append([start + index, start + (index + 1) % 16, back])
        eyes.append({'id': side, 'source_eye_part_id': 'eye-' + side,
            'centre_m': centre.tolist(), 'radius_m': .01,
            'frame': {'right': [1., 0., 0.], 'up': [0., 0., 1.], 'forward': [0., -1., 0.]},
            'socket_face_indices': socket,
            'upper_rim': (start + np.arange(8, -1, -1)).tolist(),
            'lower_rim': (start + np.r_[np.arange(8, 16), 0]).tolist(),
            'source_frames': {}, 'diagnostics': {}})
    mouth = len(vertices)
    vertices.extend([[-.013, -.014, -.052], [.013, -.014, -.052],
                     [-.013, -.014, -.04], [.013, -.014, -.04]])
    faces.extend([[mouth, mouth + 1, mouth + 2], [mouth + 1, mouth + 3, mouth + 2]])
    vertices = np.asarray(vertices); faces = np.asarray(faces)
    for eye in eyes:
        for role in ('upper', 'lower'):
            support = np.zeros(len(vertices)); support[eye[role + '_rim']] = 1.
            eye[role + '_support'] = support.tolist()
    parts = []

    def store(identity, points, triangles, normals, uv):
        path = root / (identity + '.ply'); write_ply(path, points, triangles, normals, uv)
        parts.append({'id': identity, 'material': 'default', 'path': path.name,
                      'artifact_sha256': file_sha256(path), 'format': 'ply'})

    store('skin', vertices, faces, _normals(vertices, faces), vertices[:, [0, 2]] + .1)
    for eye in eyes:
        sphere = trimesh.creation.icosphere(subdivisions=2, radius=.01)
        points = np.asarray(sphere.vertices) + eye['centre_m']; normals = np.asarray(sphere.vertex_normals)
        uv = np.column_stack((np.arctan2(normals[:, 1], normals[:, 0]) / (2 * np.pi) + .5,
                              np.arccos(np.clip(normals[:, 2], -1, 1)) / np.pi))
        store(eye['source_eye_part_id'], points, sphere.faces, normals, uv)
    source = empty_project('Explicit ocular consumer fixture')
    source['entities'] = [{'id': 'face', 'kind': 'mesh', 'name': 'Source face', 'material': 'default',
        'params': {}, 'position': [.02, .01, .03], 'rotation': [3., 0., 6.], 'scale': [1., 1., 1.],
        'geometry': {'parts': parts, 'render_parts': True}}]
    source = apply_surface_domains(source, root, [{'entity_id': 'face', 'part_id': 'skin',
        'expected_mesh_sha256': parts[0]['artifact_sha256'], 'uv_units': 'metres', 'metre_scale': [1., 1.]}])['source']
    definition = {'skin_part_id': 'skin', 'eyes': eyes, 'sources': [],
                  'provenance': {'kind': 'small explicit numerical fixture'}}
    return source, definition, mouth


def _oral_definition(actor, mouth):
    count = actor['rest_mesh']['parts'][0]['vertex_count']
    jaw = np.zeros(count); jaw[mouth:mouth + 2] = 1.
    soft = np.zeros(count); soft[mouth:mouth + 4] = 1.
    components = []
    for name, role, z, fraction in [('upper', 'upper_teeth', -.043, 0.),
                                   ('lower', 'lower_teeth', -.049, 1.),
                                   ('tongue', 'tongue', -.05, 1.),
                                   ('lining', 'lining', -.046, .5)]:
        components.append({'part_id': 'oral-' + name, 'role': role, 'material_id': 'default',
            'geometry': {'vertices': [[-.011, -.01, z], [.011, -.01, z], [.009, .005, z - .003], [-.009, .005, z - .003]],
                         'faces': [[0, 1, 2], [0, 2, 3]], 'uv': [[0, 0], [1, 0], [1, 1], [0, 1]]},
            'jaw_weights': [fraction] * 4, 'source': {'kind': 'explicit numerical fixture'}})
    return {'skin_part_id': 'skin', 'jaw_weights': jaw.tolist(), 'soft_weights': soft.tolist(),
        'lip_rims': {'lower': [mouth, mouth + 1], 'upper': [mouth + 2, mouth + 3]},
        'jaw': {'joint_id': 'test-jaw', 'parent_joint_id': 'joint_1', 'pivot_m': [0., .015, -.025],
            'axis': [1., 0., 0.], 'direction': [0., -1., -1.], 'angle_limits_deg': [0., 30.],
            'viseme_angles_deg': {'open': 18., 'round': 9., 'wide': 4., 'teeth': 3., 'closed': 0.}},
        'components': components}


@pytest.fixture(scope='module')
def composed(tmp_path_factory):
    root = tmp_path_factory.mktemp('ocular-consumer')
    source, definition, mouth = _source(root)
    service = StudioService(ProjectStore.create(root, source=source))
    try:
        service.call('actor.rig', {'entity_id': 'face', 'actor_id': 'face-actor', 'body_plan': 'chain', 'joint_count': 2})
        source = service.store.snapshot(); actor = source['actors']['face-actor']; count = len(actor['rest_mesh']['vertices'])
        # Source eyes and rims share an original two-bone body blend. Their
        # rigid source-derived carrier must differ from the head-only frame.
        actor['skin']['joint_indices'] = [[0, 1, 0, 0] for _ in range(count)]
        actor['skin']['weights'] = [[.6, .4, 0., 0.] for _ in range(count)]
        attach_binding(source, root, 'face-actor')
        service.call('source.replace', {'source': source})
        service.call('actor.retarget', {'actor_id': 'face-actor', 'source_actor_id': 'face-actor', 'motion_id': 'head-turn',
            'frames': [{'time': 0., 'pose': {}}, {'time': 1., 'pose': {'joint_0': {'euler_deg': [0., 8., 5.]},
                                                                               'joint_1': {'euler_deg': [0., -7., 5.]}}},
                       {'time': 2., 'pose': {}}]})
        service.call('face.bind_oral_region', {'actor_id': 'face-actor', 'profile': 'explicit',
                     'definition': _oral_definition(service.store.snapshot()['actors']['face-actor'], mouth)})
        source = service.store.snapshot(); actor = source['actors']['face-actor']; rest = actor['rest_mesh']
        active = np.zeros(len(rest['vertices']), bool); active[mouth:mouth + 4] = True
        target = {'entity_id': 'face', 'vertices': np.asarray(rest['vertices']), 'faces': np.asarray(rest['faces']),
                  'parts': rest['parts'], 'active': active, 'world_transform': np.eye(4), 'inferred_anchors': [],
                  'up': np.array([0., 0., 1.]), 'back': np.array([0., 1., 0.]),
                  'oral_region': validate_oral_binding(actor, root)}
        fields = viseme_basis(target); names = ['open', 'round']
        authored = author_actor_face_clip(source, target, np.array([0., .7, 1.3, 2.]),
            np.array([fields[name] for name in names]), np.array([[0., 0.], [1., 0.], [.1, 1.], [0., 0.]]), names, root,
            {'method': 'explicit source speech signal for numeric consumer tests'},
            {'actor_id': 'face-actor', 'body_motion_id': 'head-turn', 'normal_policy': 'target_linear'})
        service.call('source.replace', {'source': authored['source']})
        service.call('face.bind_ocular_region', {'actor_id': 'face-actor', 'profile': 'explicit', 'definition': definition,
            'eye_parent_joint_id': 'joint_1', 'blink_steps': 8, 'rebind_existing_performance': True})
        service.call('face.animate_ocular', {'actor_id': 'face-actor', 'frames': [
            {'time': 0., 'blink_left': 0., 'blink_right': 0., 'look_yaw': 0., 'look_pitch': 0.},
            {'time': .5, 'blink_left': 1., 'blink_right': 1., 'look_yaw': .8, 'look_pitch': .3},
            {'time': 1., 'blink_left': 0., 'blink_right': 0., 'look_yaw': -.6, 'look_pitch': -.25},
            {'time': 1.5, 'blink_left': .4, 'blink_right': .7, 'look_yaw': -.2, 'look_pitch': .2},
            {'time': 2., 'blink_left': 0., 'blink_right': 0., 'look_yaw': 0., 'look_pitch': 0.}]})
        source = service.store.snapshot(); times = [0., .13, .5, .75, 1., 1.5, 2.]
        samples = [{'time_seconds': time, 'snapshot': prepare_snapshot(source, root, time=time)} for time in times]
        path = root / 'ocular.glb'; export_glb(samples[0]['snapshot'], root, path, export_mode='animated', source_snapshot=source)
        return {'root': root, 'source': source, 'samples': samples, 'path': path, 'times': times}
    finally:
        service.manager.close()


def _append_float(gltf, values, kind):
    columns = {'SCALAR': 1, 'VEC3': 3, 'VEC4': 4}[kind]
    values = np.asarray(values, dtype='<f4').reshape(-1, columns)
    binary = bytearray(gltf.binary_blob()); binary += b'\0' * ((-len(binary)) % 4)
    gltf.bufferViews.append(BufferView(buffer=0, byteOffset=len(binary), byteLength=values.nbytes))
    binary += values.tobytes(); gltf.buffers[0].byteLength = len(binary)
    gltf.accessors.append(Accessor(bufferView=len(gltf.bufferViews) - 1, byteOffset=0,
        componentType=5126, count=len(values), type=kind))
    gltf.set_binary_blob(bytes(binary))
    return len(gltf.accessors) - 1


def _insert_off_key(gltf, channel, value, *, time=.13, target_count=None):
    sampler = gltf.animations[0].samplers[channel.sampler]
    times = consumer.face._accessor(gltf, sampler.input).ravel()
    original = consumer.face._accessor(gltf, sampler.output)
    components = target_count if target_count is not None else (4 if channel.target.path == 'rotation' else 3)
    values = original.reshape(len(times), components)
    index = int(np.searchsorted(times, time)); assert times[index - 1] < time < times[index]
    assert not np.any(times == np.float32(time))
    sampler.input = _append_float(gltf, np.insert(times, index, time), 'SCALAR')
    kind = 'SCALAR' if target_count is not None else ('VEC4' if channel.target.path == 'rotation' else 'VEC3')
    sampler.output = _append_float(gltf, np.insert(values, index, value, axis=0), kind)
    # Every original authored key is byte-exact after the mutation.
    assert np.array_equal(np.delete(consumer.face._accessor(gltf, sampler.output).reshape(len(times) + 1, -1), index, axis=0), values)


def _consume_changed(composed, gltf, path):
    gltf.save_binary(str(path))
    return consumer.compare_glb(composed['source'], composed['samples'], composed['root'], path)


def test_actual_eye_lid_jaw_body_and_normal_packets_match(composed, tmp_path):
    path = tmp_path / 'report.json'
    result = consumer.consume(composed['root'], composed['path'], composed['times'], path)
    assert result['passed'], result
    assert json.loads(path.read_text()) == result
    assert result['source_ownership']['source_vertices_unreferenced_by_current_triangles'] == 2
    assert result['retained_performance']['ancestors']
    assert all(row['checks']['original_jaw_signal_preserved'] for row in result['retained_performance']['ancestors'])
    assert {row['role'] for row in result['joint_equations']['joints']} == {'gaze', 'oral_jaw'}
    assert all(row['source_clock_exact'] for row in result['joint_equations']['joints'])
    assert not result['visual_acceptance_claimed']
    assert not result['complete_animation_collision_acceptance_claimed']
    assert not result['lid_self_intersection_acceptance_claimed']
    assert result['morph_equations']['passed']
    assert result['carrier_equations']['applicable'] and result['carrier_equations']['passed']
    assert result['lid_material']['applicable'] and result['lid_material']['passed']
    assert all(row['double_sided'] for row in result['lid_material']['parts'])
    assert all(row['passed'] for row in result['source_ownership']['lid_ancestry'])
    for sample in result['samples']:
        for eye in sample['eyes']:
            assert all(lid[backend]['minimum_triangle_clearance_m'] > 0 for lid in eye['lids'] for backend in ('native', 'glb'))
            assert all(eye['original_boundary'][backend]['passed'] for backend in ('native', 'glb'))
            if sample['time_seconds'] == .5:
                assert eye['source_blink'] == 1.
                assert max(eye['inner_edge_max_gap_m'].values()) < .000001
            if sample['time_seconds'] in (0., 1., 2.):
                assert eye['source_blink'] == 0.
                assert min(eye['inner_edge_max_gap_m'].values()) > .005


def test_intermediate_gaze_corruption_is_detected_with_original_keys_intact(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path']))
    joint = next(i for i, node in enumerate(gltf.nodes) if (node.extras or {}).get('imaginery_joint_id') == 'face-actor/ocular/left/yaw')
    channel = next(row for row in gltf.animations[0].channels if row.target.node == joint and row.target.path == 'rotation')
    _insert_off_key(gltf, channel, [np.sin(.2), 0., 0., np.cos(.2)])
    result = _consume_changed(composed, gltf, tmp_path / 'off-key-gaze.glb')
    assert not result['passed']
    assert not result['joint_equations']['passed']
    bad = [row for row in result['joint_equations']['joints'] if not row['passed']]
    assert len(bad) == 1 and bad[0]['joint_id'].endswith('/left/yaw')
    assert all(part['checks']['position'] for sample in result['native_glb']['samples'] if sample['time_seconds'] in (0., .5, 1., 1.5, 2.) for part in sample['parts'])
    middle = next(row for row in result['native_glb']['samples'] if row['time_seconds'] == .13)
    assert any(not part['checks']['position'] and part['part_id'] == 'eye-left' for part in middle['parts'])


def test_intermediate_blink_data_corruption_is_detected_without_changed_metadata(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path'])); animation = gltf.animations[0]
    control_before = json.dumps(animation.extras, sort_keys=True)
    channel = next(row for row in animation.channels if row.target.path == 'weights')
    actor = composed['source']['actors']['face-actor']; names = composed['source']['face_performances'][actor['facial_composition']['performance_id']]['names']
    sampler = animation.samplers[channel.sampler]
    times = consumer.face._accessor(gltf, sampler.input).ravel()
    values = consumer.face._accessor(gltf, sampler.output).reshape(len(times), len(names))
    off_key = np.array([np.interp(.13, times, column) for column in values.T])
    for column, name in enumerate(names):
        if name.startswith('blink_left_'): off_key[column] = float(name == 'blink_left_08')
    _insert_off_key(gltf, channel, off_key, target_count=len(names))
    assert json.dumps(animation.extras, sort_keys=True) == control_before
    result = _consume_changed(composed, gltf, tmp_path / 'off-key-blink.glb')
    assert not result['passed'] and result['joint_equations']['passed']
    assert not result['morph_equations']['passed']
    assert result['retained_performance']['passed']
    middle = next(row for row in result['native_glb']['samples'] if row['time_seconds'] == .13)
    assert any(not part['checks']['position'] and part['part_id'].startswith('ocular-left-') for part in middle['parts'])
    assert all(part['checks']['position'] for sample in result['native_glb']['samples'] if sample['time_seconds'] in (0., .5, 1., 1.5, 2.) for part in sample['parts'])


def test_actual_off_key_carrier_translation_fails_independent_source_fit(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path'])); binding = composed['source']['actors']['face-actor']['ocular_region']
    left = next(eye for eye in binding['eyes'] if eye['id'] == 'left')
    index = next(i for i, node in enumerate(gltf.nodes) if (node.extras or {}).get('imaginery_joint_id') == left['carrier_joint_id'])
    channel = next(row for row in gltf.animations[0].channels if row.target.node == index and row.target.path == 'translation')
    sampler = gltf.animations[0].samplers[channel.sampler]
    times = consumer.face._accessor(gltf, sampler.input).ravel(); values = consumer.face._accessor(gltf, sampler.output)
    changed = np.array([np.interp(.13, times, column) for column in values.T]); changed[0] += .003
    _insert_off_key(gltf, channel, changed)
    path = tmp_path / 'off-key-carrier.glb'; gltf.save_binary(str(path))
    # The caller supplies no body key or midpoint. The public consumer must
    # add those observations before comparing the independently derived fit.
    result = consumer.consume(composed['root'], path, [0., .13, 2.])
    assert not result['passed'] and not result['carrier_equations']['passed']
    assert {0., .5, 1., 1.5, 2.} <= set(result['evaluated_sample_times_seconds'])
    assert result['checks']['body_keys_and_midpoints_observed']
    left_result = next(row for row in result['carrier_equations']['eyes'] if row['eye'] == 'left')
    assert left_result['maximum_local_translation_error_m'] > .002
    assert not left_result['checks']['actual_globe_follows_source_carrier_and_gaze']


def test_actual_glb_single_sided_lid_material_fails_without_geometry_changes(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path']))
    primitive = next(p for mesh in gltf.meshes for p in mesh.primitives if (p.extras or {}).get('source_part_id') == 'ocular-left-upper-lid')
    gltf.materials[primitive.material].doubleSided = False
    result = _consume_changed(composed, gltf, tmp_path / 'one-sided-lids.glb')
    assert not result['passed'] and not result['lid_material']['passed']
    assert result['native_glb']['passed'] and result['carrier_equations']['passed']


def test_inward_actual_lid_target_is_measured_as_sphere_intrusion(composed, tmp_path):
    gltf = GLTF2().load(str(composed['path']))
    actor = composed['source']['actors']['face-actor']; record = composed['source']['face_performances'][actor['facial_composition']['performance_id']]
    primitive = next(p for mesh in gltf.meshes for p in mesh.primitives if (p.extras or {}).get('source_part_id') == 'ocular-left-upper-lid')
    index = consumer.face._attribute(primitive.targets[record['names'].index('blink_left_08')], 'POSITION')
    accessor = gltf.accessors[index]; view = gltf.bufferViews[accessor.bufferView]
    binary = bytearray(gltf.binary_blob())
    target = np.ndarray((accessor.count, 3), dtype='<f4', buffer=binary,
                        offset=(view.byteOffset or 0) + (accessor.byteOffset or 0), strides=(view.byteStride or 12, 4))
    eye = next(eye for eye in actor['ocular_region']['eyes'] if eye['id'] == 'left')
    lid = next(lid for lid in eye['lids'] if lid['kind'] == 'upper'); local = np.asarray(lid['inner_vertices']) - lid['vertex_start']
    base = consumer.face._accessor(gltf, primitive.attributes.POSITION)
    centre = np.asarray(eye['centre_m']) @ consumer.face.CONVERSION.T
    # Force the actual fully closed inner edge inside the rigid eyeball.
    target[local] = centre + (base[local] + target[local] - centre) * .85 - base[local]
    gltf.set_binary_blob(bytes(binary))
    result = _consume_changed(composed, gltf, tmp_path / 'intersecting-lid.glb')
    assert not result['passed']
    closed = next(row for row in result['samples'] if row['time_seconds'] == .5)
    left = next(eye for eye in closed['eyes'] if eye['id'] == 'left')
    assert not left['checks']['triangles_clear_eye_glb']
    assert left['checks']['triangles_clear_eye_native']
    assert min(lid['glb']['minimum_triangle_clearance_m'] for lid in left['lids']) < 0.


def test_portable_bundle_replays_consumer_in_fresh_process_without_original_project(composed, tmp_path):
    spec = importlib.util.spec_from_file_location('ocular_archive_consumer', ROOT / 'tools/consume_asset_exports_v051.py')
    archive = importlib.util.module_from_spec(spec); spec.loader.exec_module(archive)
    bundle = tmp_path / 'ocular.imgstudio'
    bundle_project(ProjectStore.open(composed['root']), bundle)
    restored = tmp_path / 'restored-project'
    assert archive.restore_archive(bundle, restored)['passed']
    copied_glb = tmp_path / 'export.glb'; shutil.copyfile(composed['path'], copied_glb)
    output = tmp_path / 'fresh-report.json'; offline = composed['root'].with_name(composed['root'].name + '-offline')
    composed['root'].rename(offline)
    try:
        process = subprocess.run([sys.executable, str(ROOT / 'tools/consume_ocular_region_v051.py'),
            str(restored), str(copied_glb), '--times', *map(str, composed['times']), '--output', str(output)],
            env=os.environ.copy(), cwd=tmp_path, capture_output=True, text=True, timeout=120)
    finally:
        offline.rename(composed['root'])
    report = json.loads(output.read_text()) if output.exists() else {'stdout': process.stdout, 'stderr': process.stderr}
    assert process.returncode == 0, report
    assert report['passed'] and report['retained_performance']['passed'] and report['source_ownership']['passed']
    assert report['retained_performance']['original_producer']['method'] == 'explicit source speech signal for numeric consumer tests'


@pytest.mark.parametrize('times', [[0., True, 2.], [0., float('nan'), 2.], [0., .5, .5, 2.], [0., 2.]])
def test_invalid_sample_clock_fails_closed(composed, times):
    result = consumer.consume(composed['root'], composed['path'], times)
    assert not result['passed']
    assert result['failures'][0]['scope'] == 'native_observation'
