"""Actual explicit ocular binding and retained oral/skin/clock ownership.

The small source is an engineering fixture with two spherical eyes and two
source socket fans. It does not represent anatomical or visual qualification.
"""
import copy
import importlib.util
from pathlib import Path

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from imaginery.actors import deform_mesh, forward_kinematics, mesh_identity
from imaginery.assets import export_glb
from imaginery.authoring_geometry import _read as read_mesh
from imaginery.authoring_surface_domain import apply_surface_domains
from imaginery.face_body_composition import _read as read_composition, author_actor_face_clip, compose_actor_rest
from imaginery.face_performance import viseme_basis
from imaginery.meshes import active_geometry_parts, write_ply
from imaginery.ocular_region import bind_ocular_region, animate_ocular, validate_ocular_binding, control_binding, validate_control
from imaginery.oral_region import validate_oral_binding, _identity
from imaginery.provenance import file_sha256, freeze_source
from imaginery.reference import _asset
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, digest
from test_actor_surface_v051 import ribbon_scene, paint
from test_oral_region_v051 import explicit_definition


def explicit_ocular_source(root):
    source = ribbon_scene(root, multipart=True)
    entity = source['entities'][0]; part = active_geometry_parts(entity)[0]
    original = read_mesh(part, root)
    vertices = original['vertices'].tolist(); normals = original['normals'].tolist()
    faces = original['faces'].tolist(); uv = original['uv'].tolist(); eye_defs = []
    radius = .012
    for side, x in [('left', -.04), ('right', .04)]:
        centre = np.array([x, 0., 1.05]); begin = len(vertices); face_begin = len(faces)
        theta = np.arange(16) * np.pi / 8
        ring = centre + np.column_stack((np.cos(theta) * radius * 1.3,
            np.full(16, -radius * 1.4), np.sin(theta) * radius * .45))
        vertices.extend(ring.tolist()); vertices.append((centre + [0., -radius * 1.4, 0.]).tolist())
        normals.extend([[0., -1., 0.]] * 17)
        uv.extend([[(point[0] + .08) / .16, point[2] / 1.2] for point in vertices[begin:]])
        faces.extend([[begin + 16, begin + index, begin + (index + 1) % 16] for index in range(16)])
        upper = (begin + np.arange(8, -1, -1)).tolist()
        lower = (begin + np.r_[np.arange(8, 16), 0]).tolist()
        sphere = trimesh.creation.icosphere(subdivisions=1, radius=radius)
        sphere_vertices = sphere.vertices + centre
        directions = sphere.vertices / radius
        sphere_uv = np.column_stack((np.arctan2(directions[:, 1], directions[:, 0]) / (2 * np.pi) + .5,
                                     np.arccos(np.clip(directions[:, 2], -1., 1.)) / np.pi))
        path = root / ('fixture-eye-' + side + '.ply')
        write_ply(path, sphere_vertices, sphere.faces, directions, sphere_uv)
        pid = 'eye-' + side
        entity['geometry']['parts'].append({'id': pid, 'material': 'eye-neutral', 'path': path.name,
            'artifact_sha256': file_sha256(path), 'format': 'ply'})
        eye_defs.append({'id': side, 'source_eye_part_id': pid, 'centre_m': centre.tolist(), 'radius_m': radius,
            'frame': {'right': [1., 0., 0.], 'up': [0., 0., 1.], 'forward': [0., -1., 0.]},
            'upper_rim': upper, 'lower_rim': lower,
            'socket_face_indices': list(range(face_begin, face_begin + 16)),
            'source_frames': {'kind': 'explicit source fixture frame'},
            'diagnostics': {'kind': 'small test source; no anatomical qualification'}})
    path = root / 'fabric-with-eye-sockets.ply'
    write_ply(path, vertices, faces, normals, uv)
    part.update(path=path.name, artifact_sha256=file_sha256(path)); part.pop('surface_domain')
    source['materials']['eye-neutral'] = {'id': 'eye-neutral', 'type': 'principled', 'base_color': [.8, .8, .75],
        'roughness': .2, 'metallic': 0., 'textures': {}, 'fields': {}, 'native': {}}
    source = apply_surface_domains(source, root, [{'entity_id': 'ribbon', 'part_id': 'fabric',
        'expected_mesh_sha256': part['artifact_sha256'], 'uv_units': 'scaled', 'metre_scale': [.16, 1.2]}])['source']
    for eye in eye_defs:
        for role in ('upper', 'lower'):
            support = np.zeros(len(vertices)); support[eye[role + '_rim']] = 1.
            eye[role + '_support'] = support.tolist()
    definition = {'skin_part_id': 'fabric', 'eyes': eye_defs, 'sources': [],
                  'provenance': {'kind': 'deterministic explicit engineering fixture'}}
    service = StudioService(ProjectStore.create(root, source=source))
    service.call('actor.rig', {'entity_id': 'ribbon', 'actor_id': 'ribbon-actor', 'body_plan': 'chain', 'joint_count': 2})
    paint(service)
    service.call('actor.retarget', {'actor_id': 'ribbon-actor', 'source_actor_id': 'ribbon-actor',
        'motion_id': 'bend', 'frames': [{'time': 0., 'pose': {}},
            {'time': 1., 'pose': {'joint_0': {'euler_deg': [5., 3., -8.]}, 'joint_1': {'euler_deg': [12., 7., 25.]}},
             'root_translation': [.025, -.015, .01]},
            {'time': 1.5, 'pose': {'joint_0': {'euler_deg': [-3., 2., 1.]}, 'joint_1': {'euler_deg': [-6., 2., -15.]}},
             'root_translation': [.006, .003, -.002]},
            {'time': 2., 'pose': {}}]})
    source = service.store.snapshot()
    service.call('face.bind_oral_region', {'actor_id': 'ribbon-actor', 'definition': explicit_definition(source),
        'expected_revision': source['revision']})
    source = service.store.snapshot(); actor = source['actors']['ribbon-actor']; rest = actor['rest_mesh']
    binding, support = validate_oral_binding(actor, root)
    active = np.arange(len(rest['vertices'])) < rest['parts'][0]['vertex_count']
    active &= np.asarray(rest['vertices'])[:, 2] > .35
    rig = {'entity_id': actor['entity_id'], 'vertices': np.asarray(rest['vertices']), 'faces': np.asarray(rest['faces']),
        'active': active, 'parts': rest['parts'], 'world_transform': np.eye(4), 'inferred_anchors': [],
        'up': np.array([0., 0., 1.]), 'back': np.array([0., 1., 0.]), 'oral_region': (binding, support)}
    names = ['open', 'round']; fields = viseme_basis(rig); basis = np.asarray([fields[name] for name in names])
    authored = author_actor_face_clip(source, rig, np.array([0., .7, 1.3, 2.]), basis,
        np.array([[0., 0.], [1., 0.], [.1, 1.], [0., 0.]]), names, root,
        {'method': 'explicit source oral test clock'},
        {'actor_id': 'ribbon-actor', 'body_motion_id': 'bend', 'normal_policy': 'target_linear'})
    service.call('source.replace', {'source': authored['source']})
    return service, service.store.snapshot(), definition


@pytest.fixture(scope='module')
def ocular_fixture(tmp_path_factory):
    root = tmp_path_factory.mktemp('ocular-source')
    service, source, definition = explicit_ocular_source(root)
    try:
        result = bind_ocular_region(source, root, {'actor_id': 'ribbon-actor', 'profile': 'explicit',
            'definition': definition, 'rebind_existing_performance': True, 'blink_steps': 16})
        yield root, service, source, definition, result['source']
    finally:
        service.manager.close()


def ocular_motion(source, root):
    return animate_ocular(source, root, {'actor_id': 'ribbon-actor', 'frames': [
        {'time': 0.}, {'time': .4, 'blink_left': 1., 'blink_right': 1., 'look_yaw': .5},
        {'time': .8, 'look_yaw': -.5, 'look_pitch': .3}, {'time': 2.}]})['source']


def test_binding_preserves_original_geometry_skin_oral_motion_and_unrelated_source(ocular_fixture):
    root, service, before, _, source = ocular_fixture
    old = before['actors']['ribbon-actor']; actor = source['actors']['ribbon-actor']
    binding, support = validate_ocular_binding(actor, root)
    count = len(old['rest_mesh']['vertices'])
    for key in ('vertices', 'uv'):
        assert np.array_equal(actor['rest_mesh'][key][:count], old['rest_mesh'][key])
    changed = support['previous_eye_rows']; protected = np.ones(count, bool); protected[changed] = False
    for key in ('joint_indices', 'weights'):
        assert np.array_equal(np.asarray(actor['skin'][key])[:count][protected], np.asarray(old['skin'][key])[protected])
    _, old_oral_support = validate_oral_binding(old, root)
    positive = np.flatnonzero(old_oral_support['jaw_fraction'])
    for key in ('joint_indices', 'weights'):
        assert np.array_equal(np.asarray(actor['skin'][key])[positive], np.asarray(old['skin'][key])[positive])
    assert actor['rig']['joints'][:len(old['rig']['joints'])] == old['rig']['joints']
    for component in old['oral_region']['components']:
        a = next(row for row in old['rest_mesh']['parts'] if row['id'] == component['part_id'])
        b = next(row for row in actor['rest_mesh']['parts'] if row['id'] == component['part_id'])
        assert a['vertex_start'] == b['vertex_start'] and a['vertex_count'] == b['vertex_count']
        assert old['rest_mesh']['faces'][a['face_start']:a['face_start'] + a['face_count']] == \
            actor['rest_mesh']['faces'][b['face_start']:b['face_start'] + b['face_count']]
    _, previous = read_composition(old, root); _, current = read_composition(actor, root)
    assert np.array_equal(previous['times'], current['times'])
    assert np.array_equal(previous['weights'], current['weights'])
    assert np.array_equal(previous['basis'], current['basis'][:, :count])
    assert np.all(current['basis'][:, count:] == 0)
    assert actor['facial_composition']['oral_control']['angles_deg'] == old['facial_composition']['oral_control']['angles_deg']
    assert source['entities'][1] == before['entities'][1]
    for key, value in before['materials'].items():
        assert source['materials'][key] == value
    assert service.store.snapshot() == before
    for eye in binding['eyes']:
        for lid in eye['lids']:
            with np.load(root / lid['ancestry']['path'], allow_pickle=False) as ancestry:
                assert all(ancestry[key].dtype.kind != 'O' for key in ancestry.files)


def test_source_carrier_migration_preserves_each_original_pose_and_motion_field(ocular_fixture):
    from imaginery.ocular_carrier import migrate_source_carriers, validate_source_carriers
    root, _, before, _, source = ocular_fixture
    previous = before['actors']['ribbon-actor']; actor = source['actors']['ribbon-actor']
    binding, _ = validate_ocular_binding(actor, root)
    records = binding['carriers']
    carrier_ids = {record['joint_id'] for record in records}
    assert len(records) == len(carrier_ids) == 2
    assert carrier_ids == {eye['carrier_joint_id'] for eye in binding['eyes']}
    assert carrier_ids == {joint['id'] for joint in actor['rig']['joints'] if joint['role'] == 'ocular_source_carrier'}
    assert actor.get('root_translation') == previous.get('root_translation')
    assert {key: value for key, value in actor['pose'].items() if key not in carrier_ids} == previous['pose']
    assert set(actor['motions']) == set(previous['motions'])
    for motion_id, original in previous['motions'].items():
        migrated = copy.deepcopy(actor['motions'][motion_id])
        assert migrated['target_rig_identity'] == actor['rig']['identity']
        assert [frame['time'] for frame in migrated['frames']] == [frame['time'] for frame in original['frames']]
        for old_frame, frame in zip(original['frames'], migrated['frames']):
            assert set(frame['pose']) - set(old_frame['pose']) == carrier_ids
            frame['pose'] = {key: value for key, value in frame['pose'].items() if key not in carrier_ids}
            assert digest(frame) == digest(old_frame)
        migrated['target_rig_identity'] = original['target_rig_identity']
        assert digest(migrated) == digest(original)
    rebuilt = migrate_source_carriers(previous, actor['rig'], records)
    assert rebuilt['pose'] == actor['pose']
    assert rebuilt['motions'] == actor['motions']
    validate_source_carriers(actor, previous, records)


def test_carriers_fit_the_old_skinned_eyes_at_existing_keys_with_root_translation(ocular_fixture):
    root, _, before, _, source = ocular_fixture
    previous = before['actors']['ribbon-actor']; actor = source['actors']['ribbon-actor']
    binding, _ = validate_ocular_binding(actor, root)
    old_vertices = np.asarray(previous['rest_mesh']['vertices'])
    old_parts = {part['id']: part for part in previous['rest_mesh']['parts']}
    old_joints = {joint['id']: joint for joint in previous['rig']['joints']}
    old_indices = np.asarray(previous['skin']['joint_indices'])
    old_weights = np.asarray(previous['skin']['weights'])
    joints = {joint['id']: joint for joint in actor['rig']['joints']}
    frames = list(zip(previous['motions']['bend']['frames'], actor['motions']['bend']['frames']))
    frames.append(({'pose': previous['pose'], 'root_translation': previous['root_translation']},
                   {'pose': actor['pose'], 'root_translation': actor['root_translation']}))
    maximum_head_only_difference = 0.
    assert any(np.any(frame['root_translation']) for frame, _ in frames)
    def assert_float32_packet(native, exact):
        # The native mesh validator writes Float32 positions. One ULP at the
        # eye's coordinate scale covers that final packet conversion only.
        spacing = float(abs(np.spacing(np.float32(np.max(np.abs(exact))))))
        assert np.max(np.abs(np.asarray(native) - exact)) <= spacing
    for original_frame, migrated_frame in frames:
        original_deformation = deform_mesh(previous['rest_mesh']['vertices'], previous['rest_mesh']['faces'],
            previous['rig'], previous['skin'], original_frame['pose'],
            root_translation=original_frame['root_translation'])
        old_world = original_deformation['kinematics']['world_matrices']
        palette = [np.asarray(old_world[joint['id']]) @ np.asarray(joint['inverse_bind_matrix'])
                   for joint in previous['rig']['joints']]
        world = forward_kinematics(actor['rig'], migrated_frame['pose'],
            root_translation=migrated_frame['root_translation'])['world_matrices']
        current_deformation = deform_mesh(actor['rest_mesh']['vertices'], actor['rest_mesh']['faces'],
            actor['rig'], actor['skin'], migrated_frame['pose'],
            root_translation=migrated_frame['root_translation'])
        for eye in binding['eyes']:
            part = old_parts[eye['sphere_part_id']]
            selection = slice(part['vertex_start'], part['vertex_start'] + part['vertex_count'])
            rest_eye = old_vertices[selection]
            deformed_eye = np.zeros_like(rest_eye)
            for slot in range(4):
                for joint_index, matrix in enumerate(palette):
                    selected = old_indices[selection, slot] == joint_index
                    transformed = rest_eye[selected] @ matrix[:3, :3].T + matrix[:3, 3]
                    deformed_eye[selected] += old_weights[selection, slot][selected, None] * transformed
            assert_float32_packet(np.asarray(original_deformation['vertices'])[selection], deformed_eye)
            # Independent rigid-alignment oracle: the carrier must follow the
            # unrounded source skin equation, including root motion, at keys.
            rotation, _ = Rotation.align_vectors(deformed_eye - deformed_eye.mean(0), rest_eye - rest_eye.mean(0))
            fitted_eye = rotation.apply(rest_eye - rest_eye.mean(0)) + deformed_eye.mean(0)
            carrier = joints[eye['carrier_joint_id']]
            matrix = np.asarray(world[carrier['id']]) @ np.asarray(carrier['inverse_bind_matrix'])
            actual_eye = (np.column_stack((rest_eye, np.ones(len(rest_eye)))) @ matrix.T)[:, :3]
            assert np.max(np.linalg.norm(actual_eye - fitted_eye, axis=1)) < .000000000005
            assert np.linalg.det(matrix[:3, :3]) == pytest.approx(1., abs=.000000000001)
            assert_float32_packet(np.asarray(current_deformation['vertices'])[selection], actual_eye)
            head = old_joints[eye['source_head_parent_joint_id']]
            head_matrix = np.asarray(old_world[head['id']]) @ np.asarray(head['inverse_bind_matrix'])
            head_only = (np.column_stack((rest_eye, np.ones(len(rest_eye)))) @ head_matrix.T)[:, :3]
            maximum_head_only_difference = max(maximum_head_only_difference,
                float(np.linalg.norm(actual_eye.mean(0) - head_only.mean(0))))
    # The fixture must expose the original head-only ownership error.
    assert maximum_head_only_difference > .001


@pytest.mark.parametrize('mutation', ['old_pose', 'old_time', 'old_metadata', 'carrier_translation',
                                     'carrier_rotation', 'missing_carrier_pose', 'static_carrier_pose'])
def test_carrier_rederivation_rejects_motion_changes_with_refreshed_binding_id(ocular_fixture, mutation):
    from imaginery.ocular_carrier import validate_source_carriers
    root, _, before, _, source = ocular_fixture
    previous = before['actors']['ribbon-actor']; actor = copy.deepcopy(source['actors']['ribbon-actor'])
    binding = actor['ocular_region']; carrier_id = binding['carriers'][0]['joint_id']
    motion = actor['motions']['bend']; frame = motion['frames'][1]
    if mutation == 'old_pose':
        frame['pose']['joint_0']['euler_deg'][0] += .25
    elif mutation == 'old_time':
        frame['time'] += .01
    elif mutation == 'old_metadata':
        motion['root_scale'] += .01
    elif mutation == 'carrier_translation':
        frame['pose'][carrier_id]['translation'][0] += .001
    elif mutation == 'carrier_rotation':
        old_rotation = Rotation.from_quat(frame['pose'][carrier_id]['rotation'])
        frame['pose'][carrier_id]['rotation'] = (Rotation.from_euler('x', .25, degrees=True) * old_rotation).as_quat().tolist()
    elif mutation == 'missing_carrier_pose':
        frame['pose'].pop(carrier_id)
    else:
        actor['pose'][carrier_id]['translation'][1] += .001
    binding['id'] = _identity(binding)
    with pytest.raises(ValueError, match='(?i)(carrier|migration|retained|source|motion|pose)'):
        validate_source_carriers(actor, previous, binding['carriers'])
    with pytest.raises(ValueError, match='(?i)(carrier|migration|retained|source|motion|pose)'):
        validate_ocular_binding(actor, root)


@pytest.mark.parametrize('mutation', ['source_range', 'source_skin_identity', 'duplicate_record', 'omitted_record_and_pose'])
def test_carrier_declarations_remain_owned_by_both_original_eye_parts(ocular_fixture, mutation):
    root, _, _, _, source = ocular_fixture
    actor = copy.deepcopy(source['actors']['ribbon-actor']); binding = actor['ocular_region']
    records = binding['carriers']
    if mutation == 'source_range':
        records[0]['source_vertex_start'] += 1
    elif mutation == 'source_skin_identity':
        records[0]['source_skin_sha256'] = '0' * 64
    elif mutation == 'duplicate_record':
        records[1] = copy.deepcopy(records[0])
    else:
        removed = records.pop()['joint_id']
        actor['pose'].pop(removed)
        for motion in actor['motions'].values():
            for frame in motion['frames']:
                frame['pose'].pop(removed)
    binding['id'] = _identity(binding)
    with pytest.raises(ValueError, match='(?i)(carrier|migration|retained|source|eye|joint)'):
        validate_ocular_binding(actor, root)


def test_lids_use_only_their_explicit_two_sided_material_clone(ocular_fixture):
    root, _, before, _, source = ocular_fixture
    actor = source['actors']['ribbon-actor']; binding, _ = validate_ocular_binding(actor, root)
    material = binding['lid_surface_material']
    expected = copy.deepcopy(before['materials'][material['source_material_id']])
    expected['id'] = material['material_id']; expected.setdefault('native', {})['two_sided'] = True
    assert source['materials'][material['material_id']] == expected
    assert source['materials'][material['material_id']]['native']['two_sided'] is True
    for material_id, original in before['materials'].items():
        assert source['materials'][material_id] == original
    lid_ids = {lid['part_id'] for eye in binding['eyes'] for lid in eye['lids']}
    entity = next(entity for entity in source['entities'] if entity['id'] == actor['entity_id'])
    assert {part['id'] for part in active_geometry_parts(entity) if part['material'] == material['material_id']} == lid_ids


def test_mixed_ocular_clock_keeps_speech_keys_and_native_glb_geometry(ocular_fixture):
    root, _, _, _, before = ocular_fixture
    source = ocular_motion(before, root); actor = source['actors']['ribbon-actor']
    _, old = read_composition(before['actors']['ribbon-actor'], root)
    binding, current = read_composition(actor, root)
    assert np.array_equal(current['weights'][np.searchsorted(current['times'], old['times']), :2], old['weights'])
    assert np.all(np.diff(current['times'].astype(np.float32)) > 0)
    times = [0., .113, .4, .613, .8, 1., 1.3, 1.5, 1.677, 2.]
    samples = [{'time_seconds': time, 'snapshot': prepare_snapshot(source, root, time=time)} for time in times]
    for sample in samples:
        staged = copy.deepcopy(source); staged['timeline']['time'] = sample['time_seconds']
        _, receipt = compose_actor_rest(actor, staged, root)
        expected = np.array([np.interp(sample['time_seconds'], old['times'], old['weights'][:, c]) for c in range(2)])
        assert receipt['oral_control']['angle_deg'] == pytest.approx(float(expected @ [18., 9.]), abs=.000000000001)
    output = root / 'explicit-ocular.glb'
    export_glb(samples[2]['snapshot'], root, output, export_mode='animated', source_snapshot=source)
    path = Path(__file__).resolve().parents[1] / 'tools' / 'consume_face_normal_v051.py'
    spec = importlib.util.spec_from_file_location('ocular_normal_consumer', path)
    consumer = importlib.util.module_from_spec(spec); spec.loader.exec_module(consumer)
    result = consumer.compare_glb(source, samples, root, output)
    assert result['passed'], result


def test_mixed_actor_and_retained_owners_survive_real_dependency_relocation(ocular_fixture):
    root, _, _, _, before = ocular_fixture
    source = ocular_motion(before, root)
    retained = freeze_source(source, root, root / 'frozen-regional-source')['source']
    actor = source['actors']['ribbon-actor']; relocated = retained['actors']['ribbon-actor']
    for region in ('oral_region', 'ocular_region'):
        assert relocated[region]['id'] == actor[region]['id']
        assert _identity(relocated[region]) == actor[region]['id']
    previous = actor['ocular_region']['rebind']['previous_actor']
    moved = relocated['ocular_region']['rebind']['previous_actor']
    assert moved['sha256'] != previous['sha256']
    assert moved['content_identity'] == previous['content_identity']
    for control in ('oral_control', 'ocular_control'):
        assert relocated['facial_composition'][control] == actor['facial_composition'][control]
    _, original_arrays = read_composition(actor, root)
    _, moved_arrays = read_composition(relocated, root)
    def assert_same_values(original, moved):
        if isinstance(original, dict):
            assert set(original) == set(moved)
            for key in original:
                assert_same_values(original[key], moved[key])
        elif isinstance(original, np.ndarray):
            assert np.array_equal(original, moved)
        else:
            assert original == moved
    assert_same_values(original_arrays, moved_arrays)
    for time in (.113, .4, .613):
        original_frame = copy.deepcopy(source); original_frame['timeline']['time'] = time
        moved_frame = copy.deepcopy(retained); moved_frame['timeline']['time'] = time
        original_rest, original_receipt = compose_actor_rest(actor, original_frame, root)
        moved_rest, moved_receipt = compose_actor_rest(relocated, moved_frame, root)
        for key in ('vertices', 'normals'):
            assert np.array_equal(original_rest[key], moved_rest[key])
        for control in ('oral_control', 'ocular_control'):
            assert original_receipt[control] == moved_receipt[control]
    # The ordinary native snapshot path also validates retained surface owners.
    assert prepare_snapshot(retained, root, time=.613)['actors']['ribbon-actor']['ocular_region']['id'] == actor['ocular_region']['id']


@pytest.mark.parametrize('case', ['neutral_to_far', 'nonadjacent_pair', 'nonadjacent_interval'])
def test_blink_rejects_mixtures_outside_adjacent_spherical_intervals(ocular_fixture, case):
    root, _, _, _, before = ocular_fixture
    source = ocular_motion(before, root); actor = source['actors']['ribbon-actor']
    binding, arrays = read_composition(actor, root); control = binding['ocular_control']
    changed = {key: value.copy() if isinstance(value, np.ndarray) else value for key, value in arrays.items()}
    columns = [i for i, name in enumerate(control['names']) if name.startswith('blink_left_')]
    changed['weights'][:, columns] = 0.
    if case == 'neutral_to_far':
        changed['weights'][1, columns[-1]] = .5
    elif case == 'nonadjacent_pair':
        changed['weights'][1, [columns[0], columns[-1]]] = .5
    else:
        changed['weights'][1, columns[0]] = 1.
        changed['weights'][2, columns[-1]] = 1.
    with pytest.raises(ValueError, match='(?i)(adjacent|piecewise|blink)'):
        validate_control(actor, root, control, changed)


def test_unknown_blink_name_cannot_disable_both_regional_controllers(ocular_fixture):
    root, _, _, _, source = ocular_fixture
    actor = source['actors']['ribbon-actor']; _, arrays = read_composition(actor, root)
    basis = np.concatenate([arrays['basis'], np.zeros_like(arrays['basis'][:1])])
    with pytest.raises(ValueError, match='(?i)(channel|owner|unknown)'):
        control_binding(actor, root, ['open', 'round', 'blink_left_typo'], basis)


@pytest.mark.parametrize('mutation', ['old_uv', 'old_normal', 'widened_skin_exemption', 'old_blink_support'])
def test_binding_rejects_changed_protected_source_even_with_refreshed_outer_hashes(ocular_fixture, mutation):
    root, _, _, _, source = ocular_fixture
    actor = copy.deepcopy(source['actors']['ribbon-actor']); binding = actor['ocular_region']
    if mutation == 'old_uv':
        actor['rest_mesh']['uv'][0][0] += .125
        binding['rest_mesh_sha256'] = digest(actor['rest_mesh'])
    elif mutation == 'old_normal':
        actor['rest_mesh']['normals'][0] = [1., 0., 0.]
        binding['rest_mesh_sha256'] = digest(actor['rest_mesh'])
    elif mutation == 'widened_skin_exemption':
        actor['skin']['weights'][0] = [1., 0., 0., 0.]
        actor['skin']['joint_indices'][0] = [len(actor['skin']['joint_order']) - 1, 0, 0, 0]
        binding['rebind']['changed_old_skin_rows'].append(0)
        binding['skin_sha256'] = digest(actor['skin'])
    else:
        with np.load(root / binding['support']['path'], allow_pickle=False) as original:
            arrays = {key: original[key].copy() for key in original.files}
        arrays['active'][0] = True
        arrays['basis'][0, 0, 0] = .001
        path = root / 'invalid-ocular-source-support.npz'; np.savez_compressed(path, **arrays)
        binding['support'] = _asset(path, root)
    binding['id'] = _identity(binding)
    with pytest.raises(ValueError, match='(?i)(protected|source|skin|uv|row|normal|support)'):
        validate_ocular_binding(actor, root)


@pytest.mark.parametrize('change', ['unknown_name', 'boolean', 'repeated_time', 'collapsed_time', 'outside_clock'])
def test_ordinary_ocular_curves_reject_malformed_inputs_without_source_change(ocular_fixture, change):
    root, _, _, _, original = ocular_fixture
    source = copy.deepcopy(original)
    frames = [{'time': 0.}, {'time': .4, 'blink_left': 1.}, {'time': 2.}]
    if change == 'unknown_name':
        frames[1]['blink_left_typo'] = 1.
    elif change == 'boolean':
        frames[1]['blink_left'] = True
    elif change == 'repeated_time':
        frames[1]['time'] = 0.
    elif change == 'collapsed_time':
        frames = [{'time': 0.}, {'time': .5, 'blink_left': 1.}, {'time': .500000001}, {'time': 2.}]
    else:
        frames[-1]['time'] = 3.
    with pytest.raises(ValueError, match='(?i)(control|clock|frame|time|numeric)'):
        animate_ocular(source, root, {'actor_id': 'ribbon-actor', 'frames': frames})
    assert source == original
