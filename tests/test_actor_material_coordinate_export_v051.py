"""Material seams preserve the native actor's indexed deformation owners."""
import copy

import numpy as np
import pytest
from pygltflib import GLTF2

from imaginery.assets import export_glb
from imaginery.authoring_geometry import _read
from imaginery.material_coordinates import apply_material_coordinates, part_coordinates
from imaginery.meshes import active_geometry_parts, write_ply
from imaginery.provenance import file_sha256
from imaginery.snapshot import prepare_snapshot
from test_face_normal_consumer_v051 import consumer
from test_face_normal_v051 import composed_scene


def _part(scene, part_id='fabric'):
    entity = next(row for row in scene['entities'] if row['id'] == 'ribbon')
    return next(part for part in active_geometry_parts(entity) if part['id'] == part_id)


def _mesh(gltf):
    index = next(i for i, node in enumerate(gltf.nodes)
                 if (node.extras or {}).get('imaginery_entity_id') == 'ribbon')
    return index, gltf.meshes[gltf.nodes[index].mesh]


def _values(gltf, attributes, name):
    return consumer._accessor(gltf, consumer._attribute(attributes, name))


def _request(root, source, uv, name):
    path = root / (name + '.npz')
    np.savez_compressed(path, uv_corners=np.asarray(uv, dtype='<f4'))
    return {'entity_id': 'ribbon', 'part_id': 'fabric',
            'expected_mesh_sha256': _part(source)['artifact_sha256'],
            'coordinate_file': {'path': path.name, 'sha256': file_sha256(path)}}


@pytest.fixture(scope='module')
def seamed(tmp_path_factory):
    from imaginery.actor_normal_correction import bake
    root = tmp_path_factory.mktemp('actor-material-coordinate-export')
    service, source, _, _ = composed_scene(root, policy='target_linear')
    try:
        actor = source['actors']['ribbon-actor']
        binding, _ = bake(actor, source, root,
            {'part_ids': ['fabric'], 'max_angle_error_degrees': .25, 'max_samples': 128})
        actor['normal_correction'] = binding
        service.store.execute('source.replace', {'source': source})
        before = service.store.snapshot()
        original = _read(_part(before), root)
        corners = np.asarray(original['uv'])[original['faces']]
        uv = np.empty_like(corners, dtype='<f4')
        # Two disjoint material islands split the shared middle column. The
        # existing texture transform is kept; no material or metric paint edit
        # is needed to exercise the independent shader chart.
        left = corners[:, :, 0].mean(axis=1) < .5
        uv[left, :, 0] = (.05 + .7 * corners[left, :, 0]) / 6.25
        uv[~left, :, 0] = (.25 + .7 * corners[~left, :, 0]) / 6.25
        uv[:, :, 1] = (.05 + .9 * corners[:, :, 1]) * 1.2
        operation = _request(root, before, uv, 'split-material-islands')
        state = service.call('authoring.create', {'producer': 'manual',
            'owned_entity_ids': ['ribbon'], 'base_revision': before['revision'],
            'action_id': 'material-coordinate-owner'})
        result = service.call('authoring.edit', {'session_id': state['session_id'],
            'expected_checkpoint': state['checkpoint_id'], 'base_revision': state['base_revision'],
            'action_id': 'bind-material-islands', 'material_coordinates': [operation]})
        source = service.store.snapshot()
        times = (0., .317, 1., 1.37, 2.)
        originals = [prepare_snapshot(before, root, time=time) for time in times]
        snapshots = [prepare_snapshot(source, root, time=time) for time in times]
        files, original_files = {}, {}
        for mode in ('source', 'animated', 'static_snapshot'):
            files[mode] = root / (mode + '.glb')
            original_files[mode] = root / ('original-' + mode + '.glb')
            export_glb(snapshots[1], root, files[mode], export_mode=mode, source_snapshot=source)
            export_glb(originals[1], root, original_files[mode], export_mode=mode, source_snapshot=before)
        return {'root': root, 'before': before, 'source': source, 'uv': uv,
                'result': result, 'times': times, 'originals': originals,
                'snapshots': snapshots, 'files': files, 'original_files': original_files}
    finally:
        service.manager.close()


def test_public_actor_binding_preserves_all_geometric_and_performance_owners(seamed):
    before, after = seamed['before'], copy.deepcopy(seamed['source'])
    reference = _part(after).pop('material_coordinates')
    after['revision'] = before['revision']
    assert after == before
    assert reference['sha256'] == _part(seamed['source'])['material_coordinates']['sha256']
    assert seamed['result']['material_coordinate_measurements'][0]['geometry_rig_skin_domain_and_paint_unchanged']
    for old, new in zip(seamed['originals'], seamed['snapshots']):
        for part_id in ('fabric', 'unpainted-trim'):
            a, b = [_read(_part(scene, part_id), seamed['root']) for scene in (old, new)]
            for key in ('vertices', 'faces', 'normals'):
                assert np.array_equal(a[key], b[key])
            if part_id == 'fabric':
                assert np.array_equal(b['uv'], seamed['uv'].reshape(-1, 2))
                assert not np.array_equal(a['uv'], b['uv'])
            else:
                assert a['sha256'] == b['sha256']


@pytest.mark.parametrize('mode', ['source', 'animated'])
def test_decoded_seams_gather_original_skin_normals_morphs_and_correction(seamed, mode):
    before, after = [GLTF2().load(str(paths[mode])) for paths in
                     (seamed['original_files'], seamed['files'])]
    _, old_mesh = _mesh(before); _, mesh = _mesh(after)
    actor = seamed['source']['actors']['ribbon-actor']; rest = actor['rest_mesh']
    identity = part_coordinates(seamed['source'], seamed['root'], 'ribbon', 'fabric')['identity']
    assert mesh.weights == old_mesh.weights and mesh.extras == old_mesh.extras
    for old, current, part in zip(old_mesh.primitives, mesh.primitives, rest['parts']):
        old_faces = consumer._accessor(before, old.indices).ravel()
        faces = consumer._accessor(after, current.indices).ravel()
        if part['id'] == 'fabric':
            mapping = np.asarray(current.extras['imaginery_actor_vertex_indices'])
            uv = _values(after, current.attributes, 'TEXCOORD_0')
            assert current.extras['imaginery_material_coordinates_identity'] == identity
            assert current.extras['imaginery_actor_vertex_start'] == part['vertex_start']
            assert len(mapping) == part['vertex_count'] + 9
            assert np.array_equal(mapping[faces], old_faces + part['vertex_start'])
            assert np.array_equal(uv[faces], seamed['uv'].reshape(-1, 2))
            keys = {(int(index), row.tobytes()) for index, row in zip(mapping, uv)}
            assert len(keys) == len(mapping)
            local = mapping - part['vertex_start']
        else:
            assert current.extras == old.extras
            assert np.array_equal(faces, old_faces)
            local = np.arange(part['vertex_count'])
            assert np.array_equal(_values(after, current.attributes, 'TEXCOORD_0'),
                                  _values(before, old.attributes, 'TEXCOORD_0'))
        for name in ('POSITION', 'NORMAL', 'JOINTS_0', 'WEIGHTS_0'):
            assert np.array_equal(_values(after, current.attributes, name),
                                  _values(before, old.attributes, name)[local])
        assert len(current.targets) == len(old.targets) > 2
        for old_target, target in zip(old.targets, current.targets):
            assert set(target) == set(old_target)
            for name in target:
                assert np.array_equal(_values(after, target, name),
                                      _values(before, old_target, name)[local])
        assert all(set(target) == {'NORMAL'} for target in current.targets[2:])
    # Existing skin hierarchy, inverse binds and every joint/morph clock are
    # independently decoded rather than inferred from source declarations.
    assert before.nodes == after.nodes and before.skins == after.skins
    for old_skin, skin in zip(before.skins, after.skins):
        assert np.array_equal(consumer._accessor(before, old_skin.inverseBindMatrices),
                              consumer._accessor(after, skin.inverseBindMatrices))
    assert len(before.animations) == len(after.animations)
    for old_animation, animation in zip(before.animations, after.animations):
        assert old_animation.channels == animation.channels
        for old, sampler in zip(old_animation.samplers, animation.samplers):
            assert sampler.interpolation == old.interpolation
            assert np.array_equal(consumer._accessor(before, old.input), consumer._accessor(after, sampler.input))
            assert np.array_equal(consumer._accessor(before, old.output), consumer._accessor(after, sampler.output))


def test_decoded_animation_matches_actual_native_corners_at_keys_and_interiors(seamed):
    gltf = GLTF2().load(str(seamed['files']['animated']))
    node_index, mesh = _mesh(gltf)
    channels = consumer._channels(gltf, node_index, len(mesh.weights))
    skin = gltf.skins[gltf.nodes[node_index].skin]
    inverse = consumer._accessor(gltf, skin.inverseBindMatrices).reshape(-1, 4, 4).transpose(0, 2, 1)
    for time, snapshot in zip(seamed['times'], seamed['snapshots']):
        nodes = consumer._sample_nodes(gltf, channels, time)
        worlds = consumer._worlds(gltf, nodes)
        mesh_world = worlds[node_index]
        palette = np.asarray([np.linalg.inv(mesh_world) @ worlds[joint] @ inverse[i]
                              for i, joint in enumerate(skin.joints)])
        morph_weights = np.asarray(nodes[node_index].weights)
        for primitive in mesh.primitives:
            position = _values(gltf, primitive.attributes, 'POSITION').astype(float)
            normal = _values(gltf, primitive.attributes, 'NORMAL').astype(float)
            for weight, target in zip(morph_weights, primitive.targets):
                if 'POSITION' in target:
                    position += weight * _values(gltf, target, 'POSITION')
                normal += weight * _values(gltf, target, 'NORMAL')
            joints = _values(gltf, primitive.attributes, 'JOINTS_0')
            weights = _values(gltf, primitive.attributes, 'WEIGHTS_0')
            posed = np.einsum('nk,nkij,nj->ni', weights, palette[joints],
                              np.column_stack((position, np.ones(len(position)))))[:, :3]
            posed_normal = np.einsum('nk,nkij,nj->ni', weights, palette[joints, :3, :3], normal)
            posed_normal /= np.linalg.norm(posed_normal, axis=1, keepdims=True)
            indices = consumer._accessor(gltf, primitive.indices).ravel()
            native = _read(_part(snapshot, primitive.extras['source_part_id']), seamed['root'])
            corners = native['faces'].ravel()
            assert np.max(np.linalg.norm(posed[indices] - native['vertices'][corners] @ consumer.CONVERSION.T, axis=1)) < .000001
            assert np.max(np.abs(posed_normal[indices] - native['normals'][corners] @ consumer.CONVERSION.T)) < .000002
            assert np.array_equal(_values(gltf, primitive.attributes, 'TEXCOORD_0')[indices], native['uv'][corners])


def test_static_export_uses_same_posed_corners_and_shader_uv(seamed):
    gltf = GLTF2().load(str(seamed['files']['static_snapshot']))
    _, mesh = _mesh(gltf)
    assert not gltf.skins and not gltf.animations
    for primitive in mesh.primitives:
        native = _read(_part(seamed['snapshots'][1], primitive.extras['source_part_id']), seamed['root'])
        indices = consumer._accessor(gltf, primitive.indices).ravel()
        corners = native['faces'].ravel()
        assert np.array_equal(_values(gltf, primitive.attributes, 'POSITION')[indices],
                              native['vertices'][corners] @ consumer.CONVERSION.T)
        assert np.max(np.abs(_values(gltf, primitive.attributes, 'NORMAL')[indices] -
                             native['normals'][corners] @ consumer.CONVERSION.T)) < .0000002
        assert np.array_equal(_values(gltf, primitive.attributes, 'TEXCOORD_0')[indices], native['uv'][corners])


@pytest.mark.parametrize('mode', ['source', 'animated', 'static_snapshot'])
def test_export_rejects_old_packet_against_new_or_removed_coordinate_source(seamed, tmp_path, mode):
    shifted = seamed['uv'].copy(); shifted[:, :, 0] += .001
    request = _request(seamed['root'], seamed['source'], shifted, 'changed-material-islands-' + mode)
    newer = apply_material_coordinates(seamed['source'], seamed['root'], [request])['source']
    target = tmp_path / (mode + '.glb')
    for snapshot, source in ((seamed['snapshots'][1], newer),
                             (seamed['snapshots'][1], seamed['before']),
                             (seamed['originals'][1], seamed['source'])):
        with pytest.raises(ValueError, match='correspondence|material coordinates'):
            export_glb(snapshot, seamed['root'], target, export_mode=mode, source_snapshot=source)
        assert not target.exists()


@pytest.mark.parametrize('corruption', ['uv', 'transport', 'reference'])
def test_export_reconstructs_coordinates_instead_of_trusting_packet_metadata(seamed, tmp_path, corruption):
    snapshot = copy.deepcopy(seamed['snapshots'][1]); part = _part(snapshot)
    if corruption == 'uv':
        mesh = _read(part, seamed['root']); mesh['uv'][0, 0] += .01
        path = seamed['root'] / 'corrupt-coordinate-packet.ply'
        write_ply(path, mesh['vertices'], mesh['faces'], mesh['normals'], mesh['uv'])
        sha = file_sha256(path)
        part.update(path=path.name, artifact_sha256=sha)
        part['actor_surface']['posed_mesh_sha256'] = sha
        part['material_coordinate_transport']['compiled_mesh_sha256'] = sha
    elif corruption == 'transport':
        part['material_coordinate_transport']['binding_identity'] = '0' * 64
    else:
        part['material_coordinates']['sha256'] = '0' * 64
    path = tmp_path / (corruption + '.glb')
    with pytest.raises(ValueError, match='correspondence|material coordinates'):
        export_glb(snapshot, seamed['root'], path, export_mode='animated', source_snapshot=seamed['source'])
    assert not path.exists()
