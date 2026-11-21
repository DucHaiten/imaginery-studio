"""Producer, seek and independent-consumer witnesses for native actor authoring."""
import copy
import json
from types import SimpleNamespace

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from imaginery.actors import (autorig, make_rig, validate_rig, skin_weights,
    forward_kinematics, deform_mesh, inverse_kinematics, retarget_motion,
    sample_motion, generate_actor, generate_gait, dispatch_actor, export_binding)
from imaginery.assets import _GLB, _read_gltf, _accessor, _world_matrices
from imaginery.store import empty_project, ProjectStore, RevisionConflict
from imaginery.snapshot import prepare_snapshot


def chain(scale=1., rotation=None):
    matrix = np.eye(3) if rotation is None else rotation
    return make_rig([{'id': name, 'parent': parent, 'role': name,
                      'position': (matrix @ np.array([0., y * scale, 0.])).tolist()}
                     for name, parent, y in [('root', None, 0), ('middle', 'root', 1), ('tip', 'middle', 2)]])


def test_raw_axis_rig_uses_heldout_geometry_and_rejects_ambiguous_axis():
    mesh = trimesh.creation.capsule(height=2.5, radius=.1, count=[8, 8])
    rotation = Rotation.from_euler('xyz', [31, 23, 17], degrees=True).as_matrix()
    mesh.vertices = mesh.vertices @ rotation.T + [1, -2, .3]
    rig = autorig(mesh.vertices, mesh.faces, joint_count=5, up_axis=rotation[:, 2])
    validate_rig(rig)
    axis = np.array(rig['joints'][-1]['rest_position']) - rig['joints'][0]['rest_position']
    assert np.dot(axis / np.linalg.norm(axis), rotation[:, 2]) > .999
    assert len(rig['joints']) == 5 and rig['provenance']['input'] == 'raw_unrigged_mesh'
    sphere = trimesh.creation.icosphere(subdivisions=1)
    with pytest.raises(ValueError, match='ambiguous'):
        autorig(sphere.vertices, sphere.faces)


def test_skin_is_normalized_continuous_at_seams_and_rest_is_identity():
    generated = generate_actor(height_m=2, radius_m=.1, joint_count=4)
    vertices = np.array(generated['vertices']); faces = np.array(generated['faces'])
    split = vertices[faces].reshape(-1, 3); split_faces = np.arange(len(split)).reshape(-1, 3)
    skin = skin_weights(split, split_faces, generated['rig'])
    weights = np.array(skin['weights']); indices = np.array(skin['joint_indices'])
    assert np.allclose(weights.sum(axis=1), 1) and np.all(weights >= 0)
    _, inverse = np.unique(split, axis=0, return_inverse=True)
    for point in np.unique(inverse):
        aliases = np.flatnonzero(inverse == point)
        assert np.allclose(weights[aliases], weights[aliases[0]])
        assert np.array_equal(indices[aliases], np.repeat(indices[aliases[:1]], len(aliases), axis=0))
    rest = deform_mesh(split, split_faces, generated['rig'], skin)
    assert np.allclose(rest['vertices'], split, atol=.000001)
    posed = deform_mesh(split, split_faces, generated['rig'], skin, {'joint_1': {'euler_deg': [0, 0, 40]}})
    assert np.max(np.linalg.norm(np.array(posed['vertices']) - split, axis=1)) > .2
    with pytest.raises(ValueError, match='stale'):
        deform_mesh(split + [0, 0, .01], split_faces, generated['rig'], skin)


def test_ik_measures_solution_and_unreachable_target_without_claiming_success():
    rig = chain()
    solved = inverse_kinematics(rig, [{'joint_id': 'tip', 'position': [1, 1, 0]}])
    assert solved['status'] == 'solved' and solved['targets'][0]['error_m'] < .0001
    independent = forward_kinematics(rig, solved['pose'])
    assert np.allclose(independent['positions']['tip'], [1, 1, 0], atol=.0001)
    failed = inverse_kinematics(rig, [{'joint_id': 'tip', 'position': [4, 4, 0]}], max_evaluations=30)
    assert failed['status'] == 'not_converged' and not failed['targets'][0]['geometrically_within_chain_reach']
    limited = make_rig([{'id': 'root', 'parent': None, 'position': [0, 0, 0], 'limits_deg': {'min': [0, 0, 0], 'max': [0, 0, 20]}},
                        {'id': 'tip', 'parent': 'root', 'position': [0, 1, 0]}])
    with pytest.raises(ValueError, match='limits'):
        forward_kinematics(limited, {'root': {'euler_deg': [0, 0, 30]}})
    constrained = inverse_kinematics(limited, [{'joint_id': 'tip', 'position': [-1, 0, 0]}])
    assert constrained['status'] == 'not_converged' and not constrained['limit_violations']


def test_retarget_different_rest_frame_proportions_and_seek_are_pure():
    source = chain(); target = chain(1.6, Rotation.from_euler('x', 47, degrees=True).as_matrix())
    frames = [{'time': 0, 'pose': {}}, {'time': 1, 'pose': {'root': {'euler_deg': [0, 0, 40]}, 'middle': {'euler_deg': [10, 0, 30]}}, 'root_translation': [.2, 0, 0]}]
    clip = retarget_motion(source, target, frames)
    assert clip['root_scale'] == pytest.approx(1.6)
    assert clip['frames'][-1]['root_translation'] == pytest.approx([.32, 0, 0])
    rest_s, rest_t = validate_rig(source), validate_rig(target)
    fk_s = forward_kinematics(source, frames[-1]['pose']); fk_t = forward_kinematics(target, clip['frames'][-1]['pose'])
    for jid in ('root', 'middle', 'tip'):
        delta_s = np.array(fk_s['world_matrices'][jid])[:3, :3] @ rest_s[jid][:3, :3].T
        delta_t = np.array(fk_t['world_matrices'][jid])[:3, :3] @ rest_t[jid][:3, :3].T
        assert np.allclose(delta_s, delta_t, atol=.000001)
    first = sample_motion(clip, target, .37)
    sample_motion(clip, target, .9); sample_motion(clip, target, .1)
    assert sample_motion(clip, target, .37) == first
    looped = sample_motion(clip, target, 1.37, loop=True)
    for joint in first['pose']:
        assert np.allclose(looped['pose'][joint]['rotation'], first['pose'][joint]['rotation'], atol=.000000001)


def test_gait_uses_measured_support_and_preserves_stance_when_stopped():
    joints = [{'id': 'pelvis', 'parent': None, 'position': [0, 0, 1]}]
    for side, x in [('left', -.2), ('right', .2)]:
        joints.extend([{'id': side + '_hip', 'parent': 'pelvis', 'position': [x, 0, 1]},
                       {'id': side + '_knee', 'parent': side + '_hip', 'position': [x, .2, .5]},
                       {'id': side + '_ankle', 'parent': side + '_knee', 'role': side + '_ankle', 'position': [x, 0, 0]}])
    rig = make_rig(joints)
    ground = {'vertices': [[-2, -2, 0], [2, -2, 0], [2, 2, 0], [-2, 2, 0]], 'faces': [[0, 1, 2], [0, 2, 3]]}
    clip = generate_gait(rig, [{'time': 0, 'translation': [0, 0, 0]}, {'time': .1, 'translation': [0, .02, 0]},
                              {'time': .2, 'translation': [0, .02, 0]}], support=ground)
    assert clip['status'] == 'generated'
    for foot in ('left_ankle', 'right_ankle'):
        assert clip['frames'][1]['feet'][foot]['target'] == clip['frames'][2]['feet'][foot]['target']
        assert clip['frames'][1]['feet'][foot]['phase'] == clip['frames'][2]['feet'][foot]['phase']
        assert max(c['targets'][0]['error_m'] for c in clip['contact_checks']) <= .005
    with pytest.raises(ValueError, match='No support'):
        generate_gait(rig, [{'time': 0, 'translation': [10, 0, 0]}], support=ground)
    rotation = Rotation.from_euler('z', 25, degrees=True); platform = np.eye(4); platform[:3, :3] = rotation.as_matrix(); platform[:3, 3] = [.3, .2, 0]
    carried = generate_gait(rig, [{'time': 0, 'translation': [0, 0, 0]},
        {'time': .1, 'translation': [.3, .2, 0], 'support_transform': platform.tolist(), 'root_rotation': rotation.as_quat().tolist()}], support=ground)
    assert carried['status'] == 'generated' and carried['state']['distance_m'] == pytest.approx(0, abs=.000000001)
    for foot in ('left_ankle', 'right_ankle'):
        assert carried['frames'][0]['feet'][foot]['phase'] == pytest.approx(carried['frames'][1]['feet'][foot]['phase'], abs=.000000001)
        assert np.allclose(carried['frames'][0]['feet'][foot]['support_local_target'], carried['frames'][1]['feet'][foot]['support_local_target'])


def test_actor_source_transaction_and_normal_route_retain_rest_mesh(tmp_path):
    store = ProjectStore(tmp_path, empty_project('actor')); store.save(); service = SimpleNamespace(store=store)
    made = dispatch_actor(service, 'actor.rig', {'actor_id': 'chain', 'height_m': 2, 'radius_m': .1, 'joint_count': 4})
    source_rest = copy.deepcopy(store.source['entities'][0]['params']['source_mesh'])
    baseline = prepare_snapshot(store.source, tmp_path)
    assert baseline['actor_geometry_results'][0]['cache_hit'] is False
    assert prepare_snapshot(store.source, tmp_path)['actor_geometry_results'][0]['cache_hit'] is True
    motion_only = store.snapshot(); motion_only['actors']['chain']['motions']['extra'] = {'frames': [{'time': 0, 'pose': {}}]}
    assert prepare_snapshot(motion_only, tmp_path)['actor_geometry_results'][0]['cache_hit'] is True
    result = dispatch_actor(service, 'actor.pose', {'actor_id': 'chain', 'pose': {'joint_1': {'euler_deg': [0, 0, 40]}}})
    assert result['revision'] == made['revision'] + 1
    compiled = prepare_snapshot(store.source, tmp_path)
    assert compiled['entities'][0]['geometry']['path'] != baseline['entities'][0]['geometry']['path']
    assert store.source['entities'][0]['params']['source_mesh'] == source_rest
    with pytest.raises(RevisionConflict):
        dispatch_actor(service, 'actor.pose', {'actor_id': 'chain', 'expected_revision': made['revision']})
    store.undo(); assert store.source['actors']['chain']['pose'] == {}
    source = store.snapshot(); source['entities'][0]['params']['source_mesh']['vertices'][0][0] += .01
    store.execute('source.replace', {'source': source, 'script': 'test edit'}, store.source['revision'])
    with pytest.raises(ValueError, match='geometry changed'):
        prepare_snapshot(store.source, tmp_path)
    dispatch_actor(service, 'actor.skin', {'actor_id': 'chain'})
    assert prepare_snapshot(store.source, tmp_path)['actor_geometry_results']


def test_exported_skin_binds_rest_and_reproduces_independent_pose(tmp_path):
    generated = generate_actor(height_m=2, radius_m=.1, joint_count=4)
    actor = {'entity_id': 'chain', 'rig': generated['rig'], 'skin': generated['skin'],
             'rest_mesh': {k: generated[k] for k in ('vertices', 'faces', 'normals')},
             'pose': {'joint_1': {'euler_deg': [0, 0, 35]}}, 'motions': {}}
    clip = {'frames': [{'time': 0, 'pose': {}}, {'time': 1, 'pose': actor['pose']}], 'target_rig_identity': generated['rig']['identity']}
    actor['motions']['bend'] = clip
    c = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], dtype=float)
    builder = _GLB(); v = np.array(generated['vertices']); f = np.array(generated['faces'])
    primitive = {'attributes': {'POSITION': builder.accessor(v @ c[:3, :3].T, 'VEC3')},
                 'indices': builder.accessor(f.reshape(-1), 'SCALAR', component=5125)}
    builder.doc['meshes'].append({'primitives': [primitive]}); builder.doc['nodes'].append({'mesh': 0}); builder.doc['scenes'][0]['nodes'].append(0)
    report = export_binding(builder, actor, 0, c)
    assert report['binding_preserved'] and report['animations'] == ['chain:bend']
    path = tmp_path / 'skin.glb'; builder.save(path)
    doc, buffers, _ = _read_gltf(path)
    worlds = _world_matrices(doc); skin = doc['skins'][0]
    ibm = _accessor(doc, buffers, skin['inverseBindMatrices']).reshape(-1, 4, 4).transpose(0, 2, 1)
    joints = _accessor(doc, buffers, primitive['attributes']['JOINTS_0']); weights = _accessor(doc, buffers, primitive['attributes']['WEIGHTS_0'])
    matrices = np.array([worlds[n] @ ibm[i] for i, n in enumerate(skin['joints'])])
    coords = np.column_stack((v @ c[:3, :3].T, np.ones(len(v))))
    independently_skinned = np.einsum('nk,nkij,nj->ni', weights, matrices[joints], coords)[:, :3]
    expected = np.array(deform_mesh(v, f, actor['rig'], actor['skin'], actor['pose'])['vertices']) @ c[:3, :3].T
    assert np.allclose(independently_skinned, expected, atol=.000001)
