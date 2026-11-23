"""One explicit oral rest transaction and the existing native/GLB face clock."""
import copy
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from imaginery.actor_surface import evaluate_actor
from imaginery.actors import mesh_identity
from imaginery.assets import export_glb
from imaginery.face_body_composition import _read as read_composition, author_actor_face_clip, compose_actor_rest
from imaginery.face_performance import viseme_basis
from imaginery.meshes import active_geometry_parts
from imaginery.oral_region import validate_oral_binding
from imaginery.service import tool_definitions
from imaginery.snapshot import prepare_snapshot
from imaginery.store import RevisionConflict, digest
from test_face_normal_v051 import composed_scene


def test_source_receipt_metadata_is_not_forwarded_as_renderer_texture_properties(tmp_path):
    from PIL import Image
    from imaginery.oral_makehuman import _pbr_material
    from imaginery.provenance import file_sha256
    from imaginery.renderer import _texture
    path = tmp_path / 'actual-diffuse.png'; Image.new('RGB', (4, 4), (180, 160, 150)).save(path)
    reference = {'path': path.name, 'sha256': file_sha256(path), 'bytes': path.stat().st_size,
                 'source_id': 'input-asset', 'license': 'CC0'}
    before = copy.deepcopy(reference); material = _pbr_material('teeth', reference)
    assert reference == before
    assert set(material['textures']['base_color']) == {'path', 'sha256', 'uv_scale', 'uv_offset', 'wrap', 'filter', 'color_space'}
    assert _texture(material, 'base_color', tmp_path, None, cache={}) is not None


def test_obj_oral_corners_sample_original_texture_with_native_v_origin(tmp_path):
    from PIL import Image
    from imaginery.oral_makehuman import _part, _pbr_material
    from imaginery.provenance import file_sha256
    from imaginery.renderer import _runtime, _texture
    pixels = np.full((4, 4, 3), 255, dtype=np.uint8)
    pixels[:2, :, 1:] = 0
    path = tmp_path / 'asymmetric-original.png'; Image.fromarray(pixels).save(path)
    reference = {'path': path.name, 'sha256': file_sha256(path)}
    vertices = np.array([[0., 0., 0.], [1., 0., 0.], [1., 1., 0.], [0., 1., 0.]])
    normals = np.tile([0., 0., 1.], (4, 1))
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    # One original vertex has two UV corners. Both chart islands refer to the
    # white lower half of the original image in OBJ's bottom-origin convention.
    source_uv = np.array([[.125, .125], [.375, .125], [.375, .375], [.625, .125], [.625, .375]])
    before = source_uv.copy(); corners = np.array([[0, 1, 2], [3, 2, 4]])
    material = _pbr_material('teeth', reference)
    part = _part('oral-upper-teeth', 'upper_teeth', vertices, normals, source_uv,
        faces, corners, np.ones(2, dtype=bool), np.zeros(4), material, tmp_path, {})
    with np.load(tmp_path / part['source']['correspondence']['path'], allow_pickle=False) as trace:
        assert np.array_equal(trace['source_uv'], before[trace['source_uv_indices']])
        assert np.array_equal(trace['source_triangle_vertices'], faces)
        assert np.array_equal(trace['source_triangle_uv_indices'], corners)
        assert np.array_equal(part['geometry']['vertices'], vertices[trace['source_vertex_indices']])
        assert np.array_equal(part['geometry']['normals'], normals[trace['source_vertex_indices']])
        assert len(trace['source_vertex_indices']) == 5
        original_corners = trace['source_uv'].copy()
    assert np.array_equal(source_uv, before)
    assert file_sha256(path) == reference['sha256']
    assert part['source']['uv_conversion']['source_uv_preserved'] is True
    mi, _ = _runtime(); interaction = mi.SurfaceInteraction3f()
    texture = _texture(material, 'base_color', tmp_path, None, cache={})
    uv = part['geometry']['uv']; interaction.uv = mi.Point2f(uv[:, 0], uv[:, 1])
    assert np.array_equal(np.asarray(texture.eval_3(interaction)), np.ones((3, 5)))
    # Omitting the convention conversion samples red with these exact bytes.
    interaction.uv = mi.Point2f(original_corners[:, 0], original_corners[:, 1])
    assert np.array_equal(np.asarray(texture.eval_3(interaction)), np.tile([[1.], [0.], [0.]], (1, 5)))


def explicit_definition(source):
    rest = source['actors']['ribbon-actor']['rest_mesh']; count = rest['parts'][0]['vertex_count']
    vertices = np.asarray(rest['vertices'])[:count]; jaw = np.zeros(count); soft = np.zeros(count)
    lower = np.flatnonzero(np.isclose(vertices[:, 2], .6)); upper = np.flatnonzero(np.isclose(vertices[:, 2], .75))
    jaw[lower] = .9; jaw[np.isclose(vertices[:, 2], .45)] = .5
    soft[np.r_[upper, lower]] = 1.
    components = []
    for name, role, z, fraction in [('upper', 'upper_teeth', .71, 0.), ('lower', 'lower_teeth', .64, 1.),
                                  ('tongue', 'tongue', .62, 1.), ('lining', 'lining', .69, .5)]:
        v = np.array([[-.04, .01, z], [.04, .01, z], [.03, .05, z - .02], [-.03, .05, z - .02]])
        weights = [0., 0., 1., 1.] if role == 'lining' else [fraction] * 4
        components.append({'part_id': 'oral-' + name, 'role': role, 'material_id': 'oral-test',
            'material': {'id': 'oral-test', 'type': 'principled', 'base_color': [.8, .7, .6],
                         'roughness': .4, 'metallic': 0., 'textures': {}, 'fields': {}, 'native': {}},
            'geometry': {'vertices': v.tolist(), 'faces': [[0, 1, 2], [0, 2, 3]],
                         'uv': [[0, 0], [1, 0], [1, 1], [0, 1]]}, 'jaw_weights': weights,
            'source': {'kind': 'small explicit topology fixture; not anatomical qualification'}})
    return {'skin_part_id': 'fabric', 'jaw_weights': jaw.tolist(), 'soft_weights': soft.tolist(),
        'lip_rims': {'upper': upper.tolist(), 'lower': lower.tolist()},
        'jaw': {'joint_id': 'test-jaw', 'parent_joint_id': 'joint_1', 'pivot_m': [0., .08, .8],
            'axis': [1., 0., 0.], 'direction': [0., -1., -1.], 'angle_limits_deg': [0., 30.],
            'viseme_angles_deg': {'open': 18., 'round': 9., 'wide': 4., 'teeth': 3., 'closed': 0.}},
        'components': components}


def oral_scene(root, *, author=True, skin_transfer=None):
    service, source, target, _ = composed_scene(root, policy='target_linear')
    service.call('source.replace', {'source': source}); before = service.store.snapshot()
    definition = explicit_definition(before)
    if skin_transfer is not None:
        definition['skin_transfer'] = skin_transfer
    response = service.call('face.bind_oral_region', {'actor_id': 'ribbon-actor', 'definition': definition,
        'rebind_existing_performance': True, 'expected_revision': before['revision'],
        'expected_rest_mesh_identity': mesh_identity(before['actors']['ribbon-actor']['rest_mesh']['vertices'],
                                                   before['actors']['ribbon-actor']['rest_mesh']['faces'])})
    source = service.store.snapshot()
    if author:
        actor = source['actors']['ribbon-actor']; rest = actor['rest_mesh']
        binding, support = validate_oral_binding(actor, root)
        active = np.r_[target['active'], np.zeros(len(rest['vertices']) - len(target['active']), dtype=bool)]
        rig = {'entity_id': 'ribbon', 'vertices': np.asarray(rest['vertices']), 'faces': np.asarray(rest['faces']),
            'active': active, 'parts': rest['parts'], 'world_transform': np.eye(4), 'inferred_anchors': [],
            'up': np.array([0., 0., 1.]), 'back': np.array([0., 1., 0.]),
            'oral_region': (binding, support)}
        names = ['open', 'round']; fields = viseme_basis(rig); basis = np.array([fields[name] for name in names])
        result = author_actor_face_clip(source, rig, np.array([0., .7, 1.3, 2.]), basis,
            np.array([[0., 0.], [1., 0.], [.1, 1.], [0., 0.]]), names, root,
            {'method': 'explicit test control; real speech is separately qualified'},
            {'actor_id': 'ribbon-actor', 'body_motion_id': 'bend', 'normal_policy': 'target_linear'})
        service.call('source.replace', {'source': result['source']}); source = service.store.snapshot()
    return service, before, source, response


def test_public_bind_rebinds_rest_normals_without_changing_old_parts_frames_strokes_or_protected_skin(tmp_path):
    service, before, source, response = oral_scene(tmp_path, author=False)
    try:
        old = before['actors']['ribbon-actor']; actor = source['actors']['ribbon-actor']
        old_parts = active_geometry_parts(before['entities'][0]); parts = active_geometry_parts(source['entities'][0])
        assert parts[:len(old_parts)] == old_parts
        assert actor['rig']['joints'][:-1] == old['rig']['joints']
        assert source['entities'][1] == before['entities'][1]
        assert source['materials']['cloth'] == before['materials']['cloth']
        n = len(old['rest_mesh']['vertices']); f = len(old['rest_mesh']['faces'])
        for key in ('vertices', 'normals', 'uv'):
            assert actor['rest_mesh'][key][:n] == old['rest_mesh'][key]
        assert actor['rest_mesh']['faces'][:f] == old['rest_mesh']['faces']
        _, support = validate_oral_binding(actor, tmp_path); protected = support['jaw_fraction'] == 0
        assert actor['oral_region']['skin_transfer'] == 'parent_fraction'
        assert actor['oral_region']['rebind']['body_motion_inside_jaw_support_rebound'] is False
        prior = actor['oral_region']['rebind']['previous_skin']
        assert json.loads((tmp_path / prior['path']).read_text()) == old['skin']
        for key in ('joint_indices', 'weights'):
            assert np.array_equal(np.asarray(actor['skin'][key])[:n][protected], np.asarray(old['skin'][key])[protected])
        assert actor['motions']['bend']['frames'] == old['motions']['bend']['frames']
        assert actor['surface_binding']['identity'] != old['surface_binding']['identity']
        previous = old['facial_composition']['performance_id']
        assert source['face_performances'][previous] == before['face_performances'][previous]
        assert response['rebound_performance_id'] != previous
        _, arrays = read_composition(actor, tmp_path); _, old_arrays = read_composition(old, tmp_path)
        assert np.array_equal(arrays['basis'][:, :n], old_arrays['basis'])
        assert np.all(arrays['basis'][:, n:] == 0)
        assert np.array_equal(arrays['weights'], old_arrays['weights'])
        assert actor['facial_composition']['normal_basis'] != old['facial_composition']['normal_basis']
        assert 'oral_control' not in actor['facial_composition']
        assert next(row for row in actor['oral_region']['components'] if row['role'] == 'lining')['transition_faces'] == [0, 1]
        tools = {row['name']: row for row in tool_definitions()}
        assert 'face_bind_oral_region' in tools
        assert tools['face_bind_oral_region']['inputSchema']['properties']['profile']['enum'] == ['explicit', 'makehuman_hm08']
    finally:
        service.manager.close()


def test_source_total_policy_rebinds_neutral_body_motion_only_inside_owned_support(tmp_path):
    from imaginery.actors import deform_mesh, sample_motion
    service, before, source, _ = oral_scene(tmp_path, author=False, skin_transfer='source_total_fraction')
    try:
        old = before['actors']['ribbon-actor']; actor = source['actors']['ribbon-actor']
        binding, support = validate_oral_binding(actor, tmp_path)
        assert binding['skin_transfer'] == 'source_total_fraction'
        assert binding['rebind']['body_motion_inside_jaw_support_rebound'] is True
        assert json.loads((tmp_path / binding['rebind']['previous_skin']['path']).read_text()) == old['skin']
        count = len(old['rest_mesh']['vertices']); fractions = support['jaw_fraction']
        old_indices = np.asarray(old['skin']['joint_indices']); old_weights = np.asarray(old['skin']['weights'])
        indices = np.asarray(actor['skin']['joint_indices'])[:count]; weights = np.asarray(actor['skin']['weights'])[:count]
        jaw = actor['skin']['joint_order'].index(binding['jaw']['joint_id'])
        joint_weight = np.where(indices == jaw, weights, 0).sum(1)
        assert np.array_equal(joint_weight, fractions * old_weights.sum(1))
        protected = fractions == 0
        assert np.array_equal(indices[protected], old_indices[protected])
        assert np.array_equal(weights[protected], old_weights[protected])
        for joint in range(jaw):
            prior_share = np.where(old_indices == joint, old_weights, 0).sum(1)
            new_share = np.where(indices == joint, weights, 0).sum(1)
            assert np.array_equal(new_share, prior_share * (1 - fractions))
        for key in ('vertices', 'normals', 'uv'):
            assert actor['rest_mesh'][key][:count] == old['rest_mesh'][key]
        assert actor['rig']['joints'][:-1] == old['rig']['joints']
        assert actor['motions']['bend']['frames'] == old['motions']['bend']['frames']
        sample = sample_motion(old['motions']['bend'], old['rig'], .73)
        previous = deform_mesh(old['rest_mesh']['vertices'], old['rest_mesh']['faces'], old['rig'], old['skin'],
            sample['pose'], normals=old['rest_mesh']['normals'], root_translation=sample['root_translation'])
        rebound = deform_mesh(actor['rest_mesh']['vertices'], actor['rest_mesh']['faces'], actor['rig'], actor['skin'],
            sample['pose'], normals=actor['rest_mesh']['normals'], root_translation=sample['root_translation'])
        delta = np.asarray(rebound['vertices'])[:count] - previous['vertices']
        assert np.all(delta[protected] == 0)
        assert np.any(delta[~protected] != 0)
        assert source['entities'][1] == before['entities'][1]
        # The existing actor's held rest remains exact; this change concerns
        # only supported vertices under articulated body transforms.
        resting = deform_mesh(actor['rest_mesh']['vertices'], actor['rest_mesh']['faces'], actor['rig'], actor['skin'])
        assert np.allclose(resting['vertices'], actor['rest_mesh']['vertices'], rtol=0, atol=.000000000001)
    finally:
        service.manager.close()


@pytest.mark.parametrize('tamper', ['policy', 'neutral_body_declaration', 'missing_previous_skin'])
def test_total_transfer_requires_its_actual_policy_and_retained_prior_skin(tmp_path, tamper):
    from imaginery.oral_region import _identity
    service, _, source, _ = oral_scene(tmp_path, author=False, skin_transfer='source_total_fraction')
    try:
        actor = copy.deepcopy(source['actors']['ribbon-actor'])
        if tamper == 'policy':
            actor['oral_region']['skin_transfer'] = 'parent_fraction'
        elif tamper == 'neutral_body_declaration':
            actor['oral_region']['rebind']['body_motion_inside_jaw_support_rebound'] = False
        else:
            actor['oral_region']['rebind'].pop('previous_skin')
        actor['oral_region']['id'] = _identity(actor['oral_region'])
        with pytest.raises(ValueError, match='transfer policy'):
            validate_oral_binding(actor, tmp_path)
    finally:
        service.manager.close()


@pytest.mark.parametrize('failure', ['stale_revision', 'stale_rest', 'missing_rebind', 'part_collision', 'rigid_teeth', 'unknown_parent', 'unknown_skin_policy'])
def test_rejected_binding_keeps_the_authoritative_source_unchanged(tmp_path, failure):
    service, source, _, _ = composed_scene(tmp_path, policy='target_linear')
    try:
        service.call('source.replace', {'source': source}); before = service.store.snapshot()
        args = {'actor_id': 'ribbon-actor', 'definition': explicit_definition(before),
                'rebind_existing_performance': True, 'expected_revision': before['revision']}
        if failure == 'stale_revision': args['expected_revision'] -= 1
        elif failure == 'stale_rest': args['expected_rest_mesh_identity'] = '0' * 64
        elif failure == 'missing_rebind': args.pop('rebind_existing_performance')
        elif failure == 'part_collision': args['definition']['components'][0]['part_id'] = 'fabric'
        elif failure == 'rigid_teeth': args['definition']['components'][0]['jaw_weights'][0] = .5
        elif failure == 'unknown_parent': args['definition']['jaw']['parent_joint_id'] = 'absent'
        elif failure == 'unknown_skin_policy': args['definition']['skin_transfer'] = 'undeclared'
        with pytest.raises((ValueError, RevisionConflict)):
            service.call('face.bind_oral_region', args)
        assert service.store.snapshot() == before
    finally:
        service.manager.close()


def test_native_and_independent_glb_use_the_same_continuous_rigid_jaw(tmp_path):
    service, before, source, _ = oral_scene(tmp_path)
    try:
        times = [0., .17, .43, .7, .91, 1.3, 1.69, 2.]
        samples = [{'time_seconds': t, 'snapshot': prepare_snapshot(source, tmp_path, time=t)} for t in times]
        path = tmp_path / 'oral.glb'
        export_glb(samples[3]['snapshot'], tmp_path, path, export_mode='animated', source_snapshot=source)
        spec = importlib.util.spec_from_file_location('oral_base_consumer', Path(__file__).resolve().parents[1] / 'tools/consume_face_normal_v051.py')
        consumer = importlib.util.module_from_spec(spec); spec.loader.exec_module(consumer)
        report = consumer.compare_glb(source, samples, tmp_path, path)
        assert report['passed'], report
        actor = source['actors']['ribbon-actor']; binding, arrays = read_composition(actor, tmp_path)
        assert binding['oral_control']['angles_deg'] == [18., 9.]
        for sample in samples:
            staged = copy.deepcopy(source); staged['timeline']['time'] = sample['time_seconds']
            _, receipt = compose_actor_rest(actor, staged, tmp_path)
            assert receipt['oral_control']['angle_deg'] == pytest.approx(np.dot(receipt['weights'], [18., 9.]))
            evaluated = evaluate_actor(actor, staged, tmp_path)
            for row in actor['oral_region']['components']:
                part = next(part for part in actor['rest_mesh']['parts'] if part['id'] == row['part_id'])
                selection = slice(part['vertex_start'], part['vertex_start'] + part['vertex_count'])
                if row['rigid']:
                    assert np.all(arrays['basis'][:, selection] == 0)
                    actual = np.asarray(evaluated['vertices'])[selection]
                    original = np.asarray(actor['rest_mesh']['vertices'])[selection]
                    # The native mesh packet is packed Float32. Two endpoint
                    # coordinate roundings bound each measured edge length.
                    packed_spacing = np.spacing(np.max(np.abs(actual), axis=0).astype(np.float32)).astype(float)
                    packing_bound = 2 * np.linalg.norm(packed_spacing)
                    assert np.max(np.abs(np.linalg.norm(actual[:, None] - actual[None], axis=2) -
                                        np.linalg.norm(original[:, None] - original[None], axis=2))) <= packing_bound
        assert np.array_equal(np.asarray(evaluate_actor(actor, {**source, 'timeline': {**source['timeline'], 'time': 0.}}, tmp_path)['vertices']),
                              np.asarray(evaluate_actor(actor, {**source, 'timeline': {**source['timeline'], 'time': 2.}}, tmp_path)['vertices']))
    finally:
        service.manager.close()


def test_public_delayed_nonzero_oral_onset_rejects_without_source_commit(tmp_path):
    service, _, source, _ = oral_scene(tmp_path)
    try:
        actor = source['actors']['ribbon-actor']; binding, arrays = read_composition(actor, tmp_path)
        old = source['face_performances'][binding['performance_id']]
        weights = arrays['weights'].copy(); weights[0] = [.45, 0.]
        rig = {'entity_id': actor['entity_id'], 'vertices': arrays['rest'], 'faces': arrays['faces'],
            'active': arrays['active'], 'parts': actor['rest_mesh']['parts'],
            'world_transform': np.eye(4), 'inferred_anchors': [],
            'oral_region': validate_oral_binding(actor, tmp_path)}
        result = author_actor_face_clip(source, rig, arrays['times'], arrays['basis'], weights, old['names'], tmp_path,
            {'method': 'nonzero initial test fixture'}, {'actor_id': 'ribbon-actor',
            'body_motion_id': 'bend', 'normal_policy': 'target_linear', 'start_seconds': 0.})
        service.call('source.replace', {'source': result['source']})
        before = service.store.snapshot()
        with pytest.raises(ValueError, match='zero initial weights'):
            service.call('face.compose_body', {'actor_id': 'ribbon-actor', 'performance_id': result['result']['id'],
                'body_motion_id': 'bend', 'normal_policy': 'target_linear', 'start_seconds': .6,
                'expected_revision': before['revision']})
        assert service.store.snapshot() == before
    finally:
        service.manager.close()


@pytest.mark.parametrize('change', ['root_translation', 'rotation'])
def test_public_delayed_oral_body_onset_requires_actual_held_transforms(tmp_path, change):
    service, _, source, _ = oral_scene(tmp_path)
    try:
        actor = source['actors']['ribbon-actor']; motion = actor['motions']['bend']
        if change == 'root_translation':
            motion['frames'][0]['root_translation'] = [.01, 0., 0.]
        else:
            motion['frames'][0]['pose']['joint_1'] = {'euler_deg': [5., 0., 0.]}
        service.call('source.replace', {'source': source}); before = service.store.snapshot()
        with pytest.raises(ValueError, match='held actor transforms'):
            service.call('face.compose_body', {'actor_id': 'ribbon-actor',
                'performance_id': actor['facial_composition']['performance_id'],
                'body_motion_id': 'bend', 'normal_policy': 'target_linear', 'start_seconds': .6,
                'expected_revision': before['revision']})
        assert service.store.snapshot() == before
    finally:
        service.manager.close()


@pytest.mark.parametrize('tamper', ['binding', 'support', 'skin', 'control', 'dental_morph', 'jaw_owner'])
def test_native_consumers_reject_changed_or_conflicting_oral_ownership(tmp_path, tamper):
    service, _, source, _ = oral_scene(tmp_path)
    try:
        actor = source['actors']['ribbon-actor']; binding = actor['facial_composition']
        if tamper == 'binding': actor['oral_region']['jaw']['pivot_m'][1] += .01
        elif tamper == 'support':
            path = tmp_path / actor['oral_region']['support']['path']; path.write_bytes(path.read_bytes() + b'changed')
        elif tamper == 'skin': actor['skin']['weights'][-1] = [.5, .5, 0., 0.]
        elif tamper == 'control':
            binding['oral_control']['angles_deg'][0] = 22.
            source['face_performances'][binding['performance_id']]['oral_control'] = copy.deepcopy(binding['oral_control'])
        elif tamper == 'dental_morph':
            from imaginery.reference import _asset
            path = tmp_path / binding['deformation']['path']
            with np.load(path, allow_pickle=False) as data: arrays = {key: data[key].copy() for key in data.files}
            part = next(part for part in actor['rest_mesh']['parts'] if part['id'] == 'oral-upper')
            arrays['basis'][0, part['vertex_start'], 0] = .01
            arrays['active'][part['vertex_start']] = True
            altered = tmp_path / 'changed-face.npz'; np.savez_compressed(altered, **arrays)
            binding['deformation'] = _asset(altered, tmp_path)
            source['face_performances'][binding['performance_id']]['deformation'] = copy.deepcopy(binding['deformation'])
        else:
            actor['pose']['test-jaw'] = {'euler_deg': [1., 0., 0.]}
        with pytest.raises(ValueError):
            prepare_snapshot(source, tmp_path, time=.43)
    finally:
        service.manager.close()
