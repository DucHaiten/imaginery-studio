"""Single-anchor source ownership, live edits and actual native/GLB consumers."""
import copy
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
from pygltflib import GLTF2

from imaginery.appearance_hair import bind_attachment, resolve_attachments
from imaginery.assets import export_glb
from imaginery.authoring_geometry import _read
from imaginery.face_body_composition import author_actor_face_clip
from imaginery.meshes import active_geometry_parts, write_ply
from imaginery.provenance import file_sha256, freeze_source
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, atomic_json
from test_face_normal_v051 import composed_scene
from test_face_normal_consumer_v051 import consumer


SPEC = importlib.util.spec_from_file_location('independent_attachment_consumer',
    Path(__file__).resolve().parents[1] / 'tools' / 'qualify_character_hair_v051.py')
attachment_consumer = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(attachment_consumer)


def add_cards(root, source, *, entity_id='source-cards'):
    actor = source['actors']['ribbon-actor']; rest = actor['rest_mesh']
    # Different exact anchors have different native skin weights and a real
    # nonzero facial target. This is deliberately not a rigid head-only fixture.
    anchors = np.array([9, 11, 17, 15], dtype=np.int64)
    vertices = np.asarray(rest['vertices'])[anchors] + [0, -.025, 0]
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    uv = np.array([[0, 0], [1, 0], [1, 1], [0, 1]])
    path = root / (entity_id + '.ply')
    write_ply(path, vertices, faces, [[0, -1, 0]] * 4, uv)
    value = copy.deepcopy(source)
    value['entities'].append({'id': entity_id, 'name': entity_id, 'kind': 'mesh',
        'material': 'card-material', 'position': [0, 0, 0], 'rotation': [0, 0, 0],
        'scale': [1, 1, 1], 'parent': 'ribbon', 'params': {},
        'geometry': {'parts': [{'id': 'cards', 'path': path.name, 'format': 'ply',
            'artifact_sha256': file_sha256(path), 'material': 'card-material'}]}})
    value['materials']['card-material'] = {'id': 'card-material', 'type': 'principled',
        'base_color': [.15, .08, .03], 'roughness': .62, 'metallic': 0.,
        'opacity': .7, 'native': {'two_sided': True}, 'textures': {}, 'fields': {}}
    args = {'actor_id': 'ribbon-actor', 'parent_part_id': 'fabric',
            'entity_id': entity_id, 'anchor_vertex_indices': anchors.tolist(), 'profile': 'explicit'}
    return value, args, anchors


def _card_part(source, entity_id='source-cards'):
    return active_geometry_parts(next(e for e in source['entities'] if e['id'] == entity_id))[0]


def decoded_child(gltf, entity_id, seconds):
    node_index = next(i for i, node in enumerate(gltf.nodes)
                      if (node.extras or {}).get('imaginery_entity_id') == entity_id)
    node = gltf.nodes[node_index]; mesh = gltf.meshes[node.mesh]; skin = gltf.skins[node.skin]
    # Reuse only the independent low-level glTF decoder/interpolator. Its
    # single-owner channel admission receives this child's weight channels.
    selected = copy.deepcopy(gltf)
    selected.animations[0].channels = [c for c in selected.animations[0].channels
        if c.target.path != 'weights' or c.target.node == node_index]
    channels = consumer._channels(selected, node_index, len(mesh.weights))
    nodes = consumer._sample_nodes(gltf, channels, seconds); worlds = consumer._worlds(gltf, nodes)
    inverse = consumer._accessor(gltf, skin.inverseBindMatrices).reshape(-1, 4, 4).transpose(0, 2, 1)
    palette = np.asarray([np.linalg.inv(worlds[node_index]) @ worlds[joint] @ inverse[i]
                          for i, joint in enumerate(skin.joints)])
    primitive = mesh.primitives[0]; a = primitive.attributes
    positions = consumer._accessor(gltf, a.POSITION); normals = consumer._accessor(gltf, a.NORMAL)
    weights = np.asarray(nodes[node_index].weights)
    for weight, target in zip(weights, primitive.targets):
        positions += weight * consumer._accessor(gltf, consumer._attribute(target, 'POSITION'))
        normals += weight * consumer._accessor(gltf, consumer._attribute(target, 'NORMAL'))
    joints = consumer._accessor(gltf, a.JOINTS_0); shares = consumer._accessor(gltf, a.WEIGHTS_0)
    positions = np.einsum('nk,nkij,nj->ni', shares, palette[joints],
        np.c_[positions, np.ones(len(positions))])[:, :3]
    normals = consumer._unit(np.einsum('nk,nkij,nj->ni', shares, palette[joints, :3, :3], normals))
    return positions, normals, primitive, node_index


@pytest.fixture(scope='module')
def bound(tmp_path_factory):
    root = tmp_path_factory.mktemp('vertex-attachment')
    service, source, target, basis = composed_scene(root, policy='target_linear')
    try:
        source, args, anchors = add_cards(root, source)
        service.store.execute('source.replace', {'source': source})
        before = service.store.snapshot()
        result = service.call('actor.attach_surface', {**args, 'expected_revision': before['revision']})
        source = service.store.snapshot()
        times = [0., .317, 1., 1.371, 2.]
        samples = [prepare_snapshot(source, root, time=t) for t in times]
        path = root / 'attachment.glb'
        export_glb(samples[1], root, path, export_mode='animated', source_snapshot=source)
        yield {'root': root, 'service': service, 'before': before, 'source': source,
               'result': result, 'anchors': anchors, 'times': times, 'samples': samples,
               'path': path, 'target': target, 'basis': basis}
    finally:
        service.manager.close()


def test_public_binding_preserves_parent_and_every_other_source_owner(bound):
    before, after = bound['before'], copy.deepcopy(bound['source'])
    assert bound['result']['parent_source_unchanged']
    assert bound['result']['profile'] == 'vertex_lbs'
    assert 'source-cards' in after.pop('actor_attachments')
    after['revision'] = before['revision']
    assert after == before
    assert len(bound['source']['actors']) == 1
    doc = json.loads((bound['root'] / bound['result']['binding']['path']).read_text())
    with np.load(bound['root'] / doc['coordinates']['path'], allow_pickle=False) as data:
        np.testing.assert_array_equal(data['anchor_vertex_indices'], bound['anchors'])
        np.testing.assert_array_equal(data['rest_offsets'], data['child_rest_positions'] - data['anchor_rest_positions'])


def test_actual_glb_preserves_exact_skin_morph_uv_and_offkey_native_geometry(bound):
    gltf = GLTF2().load(str(bound['path'])); parent = bound['source']['actors']['ribbon-actor']
    source_arrays = _read(_card_part(bound['source']), bound['root'])
    for seconds, snapshot in zip(bound['times'], bound['samples']):
        p, n, primitive, node = decoded_child(gltf, 'source-cards', seconds)
        actual = _read(_card_part(snapshot), bound['root'])
        conversion = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]])
        corners = consumer._accessor(gltf, primitive.indices).ravel()
        native_corners = actual['faces'].ravel()
        np.testing.assert_allclose(p[corners], actual['vertices'][native_corners] @ conversion.T, rtol=0, atol=.000001)
        np.testing.assert_allclose(n[corners], actual['normals'][native_corners] @ conversion.T, rtol=0, atol=.000002)
        np.testing.assert_array_equal(consumer._accessor(gltf, primitive.attributes.TEXCOORD_0), source_arrays['uv'].astype('<f4'))
        np.testing.assert_array_equal(consumer._accessor(gltf, primitive.attributes.JOINTS_0),
                                      np.asarray(parent['skin']['joint_indices'])[bound['anchors']])
        np.testing.assert_array_equal(consumer._accessor(gltf, primitive.attributes.WEIGHTS_0),
                                      np.asarray(parent['skin']['weights'], '<f4')[bound['anchors']])
        for index, target in enumerate(primitive.targets):
            np.testing.assert_array_equal(consumer._accessor(gltf, consumer._attribute(target, 'POSITION')),
                np.asarray(bound['basis'][index, bound['anchors']] @ conversion.T, '<f4'))
    assert np.max(np.abs(bound['basis'][:, bound['anchors']])) > .01
    assert np.max(np.ptp(np.asarray(parent['skin']['weights'])[bound['anchors']], axis=0)) > .01
    assert gltf.materials[primitive.material].doubleSided
    assert gltf.materials[primitive.material].alphaMode == 'BLEND'


def test_native_offset_rule_is_exact_before_packet_quantization(bound):
    from imaginery.actors import forward_kinematics
    from imaginery.face_body_composition import compose_actor_rest
    source, root = bound['source'], bound['root']; parent = source['actors']['ribbon-actor']
    for time in (.317, 1.371):
        expanded = resolve_attachments({**source, 'timeline': {**source['timeline'], 'time': time}}, root)
        child = expanded['actors']['attachment:source-cards']
        rest, receipt = compose_actor_rest(parent, expanded, root)
        child_rest, _ = compose_actor_rest(child, expanded, root)
        effective = receipt['body_sample']; fk = forward_kinematics(parent['rig'], effective['pose'], root_translation=effective['root_translation'])
        palette = np.array([np.asarray(fk['world_matrices'][joint['id']]) @ np.asarray(joint['inverse_bind_matrix']) for joint in parent['rig']['joints']])
        anchors = bound['anchors']; joints = np.asarray(parent['skin']['joint_indices'])[anchors]
        weights = np.asarray(parent['skin']['weights'])[anchors]
        anchor = np.asarray(rest['vertices'])[anchors]; vertex = np.asarray(child_rest['vertices'])
        a = np.einsum('nk,nkij,nj->ni', weights, palette[joints], np.c_[anchor, np.ones(len(anchor))])[:, :3]
        v = np.einsum('nk,nkij,nj->ni', weights, palette[joints], np.c_[vertex, np.ones(len(vertex))])[:, :3]
        offset = np.einsum('nk,nkij,nj->ni', weights, palette[joints, :3, :3], vertex - anchor)
        np.testing.assert_allclose(v - a, offset, rtol=0, atol=.000000000001)


def test_independent_attachment_consumer_reads_actual_source_and_packets(bound):
    samples = [{'time_seconds': time, 'snapshot': snapshot}
               for time, snapshot in zip(bound['times'], bound['samples'])]
    report = attachment_consumer.compare_attachments(bound['source'], samples, bound['root'], bound['path'])
    assert report['passed'], report
    assert report['checks']['off_key_sample_present']


@pytest.mark.parametrize('changed', ['skin', 'morph', 'joint'])
def test_independent_consumer_rejects_changed_raw_delivery(bound, tmp_path, changed):
    from test_face_normal_consumer_v051 import _replace_accessor
    gltf = GLTF2().load(str(bound['path']))
    node_index = next(i for i, node in enumerate(gltf.nodes)
                     if (node.extras or {}).get('imaginery_entity_id') == 'source-cards')
    node = gltf.nodes[node_index]; primitive = gltf.meshes[node.mesh].primitives[0]
    if changed == 'skin':
        index = primitive.attributes.WEIGHTS_0; values = consumer._accessor(gltf, index)
        values[0, [0, 1]] = values[0, [1, 0]]; _replace_accessor(gltf, index, values)
    elif changed == 'morph':
        index = consumer._attribute(primitive.targets[0], 'POSITION')
        values = consumer._accessor(gltf, index); values[0, 0] += .01; _replace_accessor(gltf, index, values)
    else:
        joint = gltf.skins[node.skin].joints[0]
        channel = next(c for c in gltf.animations[0].channels if c.target.node == joint and c.target.path == 'rotation')
        # Remove only the child's live joint channel. Parent bytes remain intact.
        gltf.animations[0].channels.remove(channel)
    path = tmp_path / (changed + '.glb'); gltf.save_binary(str(path))
    samples = [{'time_seconds': time, 'snapshot': snapshot}
               for time, snapshot in zip(bound['times'], bound['samples'])]
    report = attachment_consumer.compare_attachments(bound['source'], samples, bound['root'], path)
    assert not report['passed'] and report['failures'], report


def test_new_parent_face_targets_and_clock_are_consumed_without_rebinding(bound, tmp_path):
    root = bound['root']; source = copy.deepcopy(bound['source']); actor = source['actors']['ribbon-actor']
    new_basis = bound['basis'].copy(); new_basis[1, bound['anchors'], 0] = [.006, -.004, .009, -.005]
    changed = author_actor_face_clip(source, bound['target'], np.array([0., .8, 2.]), new_basis,
        np.array([[0., 0.], [.7, 1.], [.1, 0.]]), ['edited-flex', 'edited-slide'], root,
        {'kind': 'second-live-parent-input'}, {'actor_id': 'ribbon-actor', 'body_motion_id': 'bend', 'normal_policy': 'target_linear'})['source']
    assert changed['actor_attachments'] == source['actor_attachments']
    old = prepare_snapshot(source, root, time=.347)
    current = prepare_snapshot(changed, root, time=.347)
    assert not np.array_equal(_read(_card_part(old), root)['vertices'], _read(_card_part(current), root)['vertices'])
    path = tmp_path / 'updated.glb'; export_glb(current, root, path, export_mode='animated', source_snapshot=changed)
    gltf = GLTF2().load(str(path)); actual, _, primitive, _ = decoded_child(gltf, 'source-cards', .347)
    conversion = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]])
    native = _read(_card_part(current), root)
    corners = consumer._accessor(gltf, primitive.indices).ravel()
    np.testing.assert_allclose(actual[corners], native['vertices'][native['faces'].ravel()] @ conversion.T, rtol=0, atol=.000001)


def test_child_vertex_edit_keeps_anchor_and_changes_its_owned_offset(bound):
    root = bound['root']; source = copy.deepcopy(bound['source'])
    values = _read(_card_part(source), root); vertices = values['vertices'].copy(); vertices[0, 1] -= .003
    path = root / 'manual-card-edit.ply'; write_ply(path, vertices, values['faces'], values['normals'], values['uv'])
    _card_part(source).update(path=path.name, artifact_sha256=file_sha256(path))
    old = prepare_snapshot(bound['source'], root, time=.317); changed = prepare_snapshot(source, root, time=.317)
    assert source['actor_attachments'] == bound['source']['actor_attachments']
    a, b = [_read(_card_part(s), root)['vertices'] for s in (old, changed)]
    assert np.linalg.norm(b[0] - a[0]) > .002
    original_corners = values['faces'].ravel()
    np.testing.assert_array_equal(b[original_corners != 0], a[original_corners != 0])
    assert source['actors'] == bound['source']['actors']


def test_attachment_reopens_after_exact_dependency_relocation(bound, tmp_path):
    moved = tmp_path / 'moved'; moved.mkdir()
    captured = freeze_source(bound['source'], bound['root'], moved / 'input')
    atomic_json(moved / 'project.json', captured['source'])
    opened = ProjectStore.open(moved).snapshot()
    current = prepare_snapshot(opened, moved, time=.317)
    first = _read(_card_part(bound['samples'][1]), bound['root']); second = _read(_card_part(current), moved)
    for key in ('vertices', 'faces', 'normals', 'uv'):
        np.testing.assert_array_equal(first[key], second[key])


@pytest.mark.parametrize('change', ['parent_topology', 'child_topology', 'child_transform', 'second_owner', 'gpu'])
def test_unsupported_current_correspondence_or_owner_is_rejected(bound, change):
    source = copy.deepcopy(bound['source']); actor = source['actors']['ribbon-actor']
    if change == 'parent_topology':
        actor['rest_mesh']['faces'][0] = list(reversed(actor['rest_mesh']['faces'][0]))
    elif change == 'child_topology':
        part = _card_part(source); values = _read(part, bound['root']); path = bound['root'] / 'wrong-child-topology.ply'
        write_ply(path, values['vertices'], values['faces'][:, [0, 2, 1]], values['normals'], values['uv'])
        part.update(path=path.name, artifact_sha256=file_sha256(path))
    elif change == 'child_transform':
        next(e for e in source['entities'] if e['id'] == 'source-cards')['position'][0] = .01
    elif change == 'second_owner':
        source['actors']['other'] = {**copy.deepcopy(actor), 'entity_id': 'source-cards'}
    else:
        actor['deformation'] = {'backend': 'd3d12', 'normal_policy': 'skin'}
    with pytest.raises(ValueError, match='correspondence|transform|owner|CPU'):
        prepare_snapshot(source, bound['root'], time=.317)


def test_explicit_anatomy_exclusion_rejects_positive_joint_ownership(bound):
    source, args, _ = add_cards(bound['root'], bound['source'], entity_id='denied-cards')
    args['exclude_joint_ids'] = ['joint_0']
    with pytest.raises(ValueError, match='eligible|ownership'):
        bind_attachment(source, bound['root'], args)


def test_stale_public_request_does_not_change_source(bound):
    service = bound['service']; before = service.store.snapshot()
    with pytest.raises(Exception, match='stale|revision'):
        service.call('actor.attach_surface', {'actor_id': 'ribbon-actor', 'parent_part_id': 'fabric',
            'entity_id': 'source-cards', 'expected_revision': before['revision'] - 1})
    assert service.store.snapshot() == before
