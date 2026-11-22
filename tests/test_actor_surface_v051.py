"""Native rest surfaces reach posed packets and independently decoded skin GLB."""
import copy
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from imaginery.actors import deform_mesh, sample_motion
from imaginery.assets import export_glb, _read_gltf, _accessor, _world_matrices
from imaginery.authoring_geometry import _read
from imaginery.authoring_surface_domain import apply_surface_domains
from imaginery.authoring_surface_paint import apply_surface_strokes
from imaginery.meshes import active_geometry_parts, effective_material_id, write_ply
from imaginery.provenance import file_sha256, freeze_source
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, empty_project
from imaginery.surface_domain import read_surface_domain


def ribbon_scene(root, *, multipart=False):
    root.mkdir(parents=True, exist_ok=True)
    vertices = [[x, 0, z] for z in np.linspace(0, 1.2, 9) for x in (-.08, 0, .08)]
    uv = [[(x + .08) / .16, z / 1.2] for x, _, z in vertices]
    faces = []
    for row in range(8):
        for column in range(2):
            a = row * 3 + column
            faces.extend([[a, a + 1, a + 4], [a, a + 4, a + 3]])
    normal = [[0, -1, 0]] * len(vertices)
    parts = []
    for name, offset in [('fabric', 0), *([('unpainted-trim', .01)] if multipart else [])]:
        v = np.asarray(vertices).copy(); v[:, 1] += offset
        path = root / (name + '.ply')
        write_ply(path, v, faces, normal, uv)
        parts.append({'id': name, 'material': 'cloth', 'path': path.name,
                      'artifact_sha256': file_sha256(path), 'format': 'ply'})
    source = empty_project('Articulated painted ribbon')
    source['entities'] = [{'id': 'ribbon', 'kind': 'mesh', 'name': 'Ribbon',
        'material': 'cloth', 'params': {}, 'position': [0, 0, 0], 'rotation': [0, 0, 0],
        'scale': [1, 1, 1], 'geometry': {'parts': parts, 'render_parts': True} if multipart else parts[0]}]
    source['materials']['cloth'] = {'id': 'cloth', 'type': 'principled', 'base_color': [.7] * 3,
        'roughness': .5, 'metallic': 0, 'textures': {}, 'fields': {}, 'native': {'two_sided': True}}
    for channel, color in [('base_color', (170, 190, 205)), ('roughness', 100), ('normal', (128, 128, 255))]:
        mode = 'L' if channel == 'roughness' else 'RGB'
        path = root / (channel + '.png')
        Image.new(mode, (96, 128), color).save(path)
        source['materials']['cloth']['textures'][channel] = {'path': path.name,
            'sha256': file_sha256(path), 'uv_scale': [6.25, 1 / 1.2], 'wrap': 'clamp', 'filter': 'bilinear',
            'color_space': 'sRGB' if channel == 'base_color' else 'linear'}
    source = apply_surface_domains(source, root, [{'entity_id': 'ribbon', 'part_id': 'fabric',
        'expected_mesh_sha256': parts[0]['artifact_sha256'], 'uv_units': 'scaled',
        'metre_scale': [.16, 1.2]}])['source']
    # An unrelated source reuses the same original material and shape.
    other = copy.deepcopy(source['entities'][0]); other['id'] = 'unrelated'; other['position'] = [.4, 0, 0]
    for part in active_geometry_parts(other):
        part.pop('surface_domain', None)
    source['entities'].append(other)
    return source


def stroke_request(source, root, *, op='add'):
    part = active_geometry_parts(source['entities'][0])[0]
    domain = read_surface_domain(root, part['surface_domain'], entity_id='ribbon', part_id='fabric')
    request = {'entity_id': 'ribbon', 'part_id': 'fabric', 'domain_id': domain['domain_id'],
               'expected_domain_sha256': part['surface_domain']['sha256'], 'op': op}
    if op == 'remove':
        request['stroke_id'] = 'red-stripe'
    else:
        request['stroke'] = {'stroke_id': 'red-stripe', 'uv_path_m': [[.03, .42], [.12, .72]],
            'radius_m': .025, 'base_color': [.75, .02, .01], 'roughness': .85}
    return request


def rigged(root, *, multipart=False, painted_before=False):
    source = ribbon_scene(root, multipart=multipart)
    if painted_before:
        source = apply_surface_strokes(source, root, [stroke_request(source, root)])['source']
    service = StudioService(ProjectStore.create(root, source=source))
    result = service.call('actor.rig', {'entity_id': 'ribbon', 'actor_id': 'ribbon-actor',
                                      'body_plan': 'chain', 'joint_count': 4})
    return service, result


def paint(service, *, op='add', action='paint'):
    source = service.store.snapshot()
    state = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['ribbon'],
        'action_id': action + '-session', 'base_revision': source['revision']})
    return service.call('authoring.edit', {'session_id': state['session_id'],
        'expected_checkpoint': state['checkpoint_id'], 'base_revision': state['base_revision'],
        'action_id': action, 'surface_strokes': [stroke_request(source, service.store.project_dir, op=op)]})


@pytest.mark.parametrize('multipart', [False, True])
def test_native_owner_adopts_rest_then_owned_paint_tracks_exact_posed_corners(tmp_path, multipart):
    service, result = rigged(tmp_path, multipart=multipart)
    try:
        assert result['surface_binding']['schema'] == 'imaginery.native-actor-surface.v051'
        rest_source = service.store.snapshot()
        rest = copy.deepcopy(rest_source['actors']['ribbon-actor']['rest_mesh'])
        paint(service)
        source = service.store.snapshot()
        assert source['entities'][0]['geometry'] == rest_source['entities'][0]['geometry']
        assert source['entities'][1] == rest_source['entities'][1]
        assert source['materials'] == rest_source['materials']
        assert source['actors']['ribbon-actor']['rest_mesh'] == rest
        service.call('actor.pose', {'actor_id': 'ribbon-actor', 'pose': {'joint_1': {'euler_deg': [0, 0, 35]}}})
        posed_source = service.store.snapshot(); original = copy.deepcopy(posed_source)
        snapshot = prepare_snapshot(posed_source, tmp_path)
        parts = active_geometry_parts(snapshot['entities'][0])
        assert [p['id'] for p in parts] == ['fabric', *(['unpainted-trim'] if multipart else [])]
        metric = read_surface_domain(tmp_path, active_geometry_parts(posed_source['entities'][0])[0]['surface_domain'],
                                     entity_id='ribbon', part_id='fabric')['uv_m']
        corners = np.asarray(rest['faces'])[:32].reshape(-1)
        actual = _read(parts[0], tmp_path)
        assert np.array_equal(actual['uv'], np.asarray(metric, dtype=np.float32)[corners])
        assert len(actual['vertices']) == 96 and len(rest['vertices']) < len(actual['vertices'])
        expected = deform_mesh(rest['vertices'], rest['faces'], posed_source['actors']['ribbon-actor']['rig'],
            posed_source['actors']['ribbon-actor']['skin'], posed_source['actors']['ribbon-actor']['pose'], normals=rest['normals'])
        assert np.array_equal(actual['vertices'], np.asarray(expected['vertices'], dtype=np.float32)[corners])
        assert np.max(np.abs(actual['vertices'] - np.asarray(rest['vertices'])[corners])) > .1
        assert effective_material_id(snapshot['entities'][0], parts[0]) != 'cloth'
        if multipart:
            assert effective_material_id(snapshot['entities'][0], parts[1]) == 'cloth'
        assert snapshot['entities'][1] == posed_source['entities'][1]
        assert snapshot['materials']['cloth'] == posed_source['materials']['cloth']
        assert posed_source == original
    finally:
        service.manager.close()


@pytest.mark.parametrize('tamper', ['missing_binding', 'skin', 'part_range', 'rest_uv', 'source_uv', 'second_owner'])
def test_native_surface_binding_mismatch_is_not_treated_as_rigid(tmp_path, tamper):
    service, _ = rigged(tmp_path)
    try:
        source = service.store.snapshot(); actor = source['actors']['ribbon-actor']
        if tamper == 'missing_binding':
            actor.pop('surface_binding')
        elif tamper == 'skin':
            indices = actor['skin']['joint_indices'][0]
            indices[0], indices[1] = indices[1], indices[0]
        elif tamper == 'part_range':
            actor['rest_mesh']['parts'][0]['face_start'] = 1
        elif tamper == 'rest_uv':
            actor['rest_mesh']['uv'][0][0] += .1
        elif tamper == 'source_uv':
            part = source['entities'][0]['geometry']; arrays = _read(part, tmp_path)
            arrays['uv'][0, 0] += .1
            write_ply(tmp_path / 'edited.ply', arrays['vertices'], arrays['faces'], arrays['normals'], arrays['uv'])
            part['path'] = 'edited.ply'; part['artifact_sha256'] = file_sha256(tmp_path / 'edited.ply')
        else:
            source['actors']['second-owner'] = copy.deepcopy(actor)
        with pytest.raises(ValueError, match='binding|rest|owner|range|correspondence'):
            prepare_snapshot(source, tmp_path)
    finally:
        service.manager.close()


def test_animated_glb_uses_metric_rest_uv_private_material_and_real_skin(tmp_path):
    service, _ = rigged(tmp_path, multipart=True, painted_before=True)
    try:
        service.call('actor.pose', {'actor_id': 'ribbon-actor', 'pose': {'joint_1': {'euler_deg': [0, 0, 35]}}})
        source = service.store.snapshot(); snapshot = prepare_snapshot(source, tmp_path)
        actor = source['actors']['ribbon-actor']; rest = actor['rest_mesh']
        path = tmp_path / 'painted-actor.glb'
        export_glb(snapshot, tmp_path, path, export_mode='animated', source_snapshot=source)
        doc, buffers, _ = _read_gltf(path)
        node = next(node for node in doc['nodes'] if node.get('extras', {}).get('imaginery_entity_id') == 'ribbon')
        primitives = doc['meshes'][node['mesh']]['primitives']
        primitive = primitives[0]
        domain = read_surface_domain(tmp_path, active_geometry_parts(source['entities'][0])[0]['surface_domain'],
                                     entity_id='ribbon', part_id='fabric')
        assert np.array_equal(_accessor(doc, buffers, primitive['attributes']['TEXCOORD_0']), np.asarray(domain['uv_m'], dtype=np.float32))
        mid = doc['materials'][primitive['material']]['extras']['imaginery_material_id']
        assert mid == effective_material_id(snapshot['entities'][0], active_geometry_parts(snapshot['entities'][0])[0])
        assert doc['materials'][primitives[1]['material']]['extras']['imaginery_material_id'] == 'cloth'
        weights = _accessor(doc, buffers, primitive['attributes']['WEIGHTS_0'])
        joints = _accessor(doc, buffers, primitive['attributes']['JOINTS_0'])
        positions = _accessor(doc, buffers, primitive['attributes']['POSITION'])
        skin = doc['skins'][node['skin']]; worlds = _world_matrices(doc)
        inverse = _accessor(doc, buffers, skin['inverseBindMatrices']).reshape(-1, 4, 4).transpose(0, 2, 1)
        matrices = np.array([worlds[index] @ inverse[i] for i, index in enumerate(skin['joints'])])
        independently_posed = np.einsum('nk,nkij,nj->ni', weights, matrices[joints], np.column_stack([positions, np.ones(len(positions))]))[:, :3]
        expected = np.asarray(deform_mesh(rest['vertices'], rest['faces'], actor['rig'], actor['skin'], actor['pose'])['vertices'])[:len(positions)]
        expected = expected[:, [0, 2, 1]] * [1, 1, -1]
        assert np.allclose(independently_posed, expected, rtol=0, atol=.000001)
        assert len(doc['skins']) == 1
    finally:
        service.manager.close()


def test_motion_time_samples_and_relocated_reopen_keep_the_same_material_chart(tmp_path):
    root = tmp_path / 'project'
    service, _ = rigged(root, multipart=True)
    try:
        paint(service)
        service.call('actor.retarget', {'actor_id': 'ribbon-actor', 'source_actor_id': 'ribbon-actor',
            'motion_id': 'bend', 'frames': [{'time': 0, 'pose': {}},
                {'time': 1, 'pose': {'joint_1': {'euler_deg': [0, 0, 35]}}},
                {'time': 2, 'pose': {'joint_1': {'euler_deg': [0, 0, -25]}}}]})
        samples = []
        for time in (0, .37, 1, 1.7):
            service.call('actor.pose', {'actor_id': 'ribbon-actor', 'motion_id': 'bend', 'time': time})
            source = service.store.snapshot()
            snapshot = prepare_snapshot(source, root)
            part = active_geometry_parts(snapshot['entities'][0])[0]
            arrays = _read(part, root)
            samples.append((arrays, part['material']))
        assert all(np.array_equal(samples[0][0]['uv'], arrays['uv']) for arrays, _ in samples)
        assert len({material for _, material in samples}) == 1
        assert all(np.max(np.abs(arrays['vertices'] - samples[0][0]['vertices'])) > .05 for arrays, _ in samples[1:])
        frozen = freeze_source(source, root, tmp_path / 'retained')
        retained_root = Path(frozen['manifest_path']).parent
        reopened = prepare_snapshot(frozen['source'], retained_root)
        part = active_geometry_parts(reopened['entities'][0])[0]
        arrays = _read(part, retained_root)
        assert np.array_equal(arrays['vertices'], samples[-1][0]['vertices'])
        assert np.array_equal(arrays['uv'], samples[-1][0]['uv'])
        assert (reopened['actors']['ribbon-actor']['surface_binding']['identity'] ==
                source['actors']['ribbon-actor']['surface_binding']['identity'])
        for name in ('base_color', 'roughness'):
            a = snapshot['materials'][samples[-1][1]]['textures'][name]
            b = reopened['materials'][part['material']]['textures'][name]
            assert file_sha256(root / a['path']) == file_sha256(retained_root / b['path'])
        export_glb(reopened, retained_root, tmp_path / 'reopened.glb', export_mode='animated', source_snapshot=frozen['source'])
        doc, _, _ = _read_gltf(tmp_path / 'reopened.glb')
        assert len(doc['skins']) == 1 and len(doc['animations']) == 1
    finally:
        service.manager.close()


@pytest.mark.parametrize('tamper', ['uv', 'transport', 'material'])
def test_actor_glb_does_not_accept_a_different_posed_surface_or_material(tmp_path, tamper):
    service, _ = rigged(tmp_path, painted_before=True)
    try:
        source = service.store.snapshot(); snapshot = prepare_snapshot(source, tmp_path)
        part = active_geometry_parts(snapshot['entities'][0])[0]
        if tamper == 'uv':
            arrays = _read(part, tmp_path); arrays['uv'][0, 0] += .01
            path = tmp_path / 'tampered.ply'
            write_ply(path, arrays['vertices'], arrays['faces'], arrays['normals'], arrays['uv'])
            part['path'] = path.name; part['artifact_sha256'] = file_sha256(path)
        elif tamper == 'transport':
            part['actor_surface']['rest_vertex_indices'][0] = 1
        else:
            part['material'] = 'cloth'
        output = tmp_path / 'should-not-export.glb'
        with pytest.raises(ValueError, match='packet|transport|paint|manifest'):
            export_glb(snapshot, tmp_path, output, export_mode='source', source_snapshot=source)
        assert not output.exists()
    finally:
        service.manager.close()


@pytest.mark.parametrize('mode', ['static_snapshot', 'animated'])
@pytest.mark.parametrize('changed', ['pose', 'base_material', 'unpainted_material'])
def test_actor_export_rejects_stale_packets_against_authoritative_source(tmp_path, mode, changed):
    service, _ = rigged(tmp_path, multipart=True, painted_before=True)
    try:
        source = service.store.snapshot(); snapshot = prepare_snapshot(source, tmp_path)
        if changed == 'pose':
            source['actors']['ribbon-actor']['pose'] = {'joint_1': {'euler_deg': [0, 0, 35]}}
        elif changed == 'base_material':
            source['materials']['cloth']['textures']['base_color']['uv_scale'] = [5, 1 / 1.2]
        else:
            # Keep the painted material unchanged while editing the other
            # retained part's original material through an explicit rebind.
            part = active_geometry_parts(source['entities'][0])[1]
            source['materials']['trim'] = dict(copy.deepcopy(source['materials']['cloth']), id='trim')
            part['material'] = 'trim'
            actor = source['actors']['ribbon-actor']; actor['rest_mesh']['parts'][1]['material'] = 'trim'
            from imaginery.actor_surface import attach_binding
            attach_binding(source, tmp_path, 'ribbon-actor')
            snapshot = prepare_snapshot(source, tmp_path)
            source['materials']['trim']['roughness'] = .12
        path = tmp_path / 'stale.glb'
        with pytest.raises(ValueError, match='posed packet|authoritative|material'):
            export_glb(snapshot, tmp_path, path, export_mode=mode, source_snapshot=source)
        assert not path.exists()
    finally:
        service.manager.close()


def test_native_surface_field_material_uses_authoritative_field_and_paint_on_export(tmp_path):
    source = ribbon_scene(tmp_path, multipart=True)
    source['materials']['cloth'].update(textures={}, fields={'grain': {'amount': .2, 'scale': .01}},
        field_resolution=64, field_domain={'size_m': [.16, 1.2], 'origin': [0, 0, 0]})
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        service.call('actor.rig', {'entity_id': 'ribbon', 'actor_id': 'ribbon-actor',
                                 'body_plan': 'chain', 'joint_count': 4})
        paint(service)
        current = service.store.snapshot(); snapshot = prepare_snapshot(current, tmp_path)
        retained = service.call('export.glb', {'path': str(tmp_path / 'field-actor.glb'),
            'export_mode': 'animated', 'candidate_only': True})
        assert Path(retained['path']).is_file()
        changed = copy.deepcopy(current); changed['materials']['cloth']['fields']['grain']['amount'] = .6
        with pytest.raises(ValueError, match='authoritative'):
            export_glb(snapshot, tmp_path, tmp_path / 'stale-field.glb', export_mode='animated', source_snapshot=changed)
        assert not (tmp_path / 'stale-field.glb').exists()
        assert service.store.snapshot() == current
    finally:
        service.manager.close()


def test_static_surface_export_checks_source_ancestry_at_declared_timeline_sample(tmp_path):
    service, _ = rigged(tmp_path, painted_before=True)
    try:
        source = service.store.snapshot(); source['entities'][0]['parent'] = 'unrelated'
        snapshot = prepare_snapshot(source, tmp_path)
        source['entities'][1]['position'] = [1, 0, 0]
        with pytest.raises(ValueError, match='placement'):
            export_glb(snapshot, tmp_path, tmp_path / 'stale-placement.glb',
                       export_mode='static_snapshot', source_snapshot=source)
        assert not (tmp_path / 'stale-placement.glb').exists()
        source['timeline']['tracks'] = [{'target': 'unrelated', 'property': 'position',
            'keyframes': [{'time': 0, 'value': [1, 0, 0]}, {'time': 2, 'value': [2, 0, 0]}]}]
        for active in (False, True):
            source['timeline']['evaluate'] = active
            snapshot = prepare_snapshot(source, tmp_path, time=1)
            path = tmp_path / ('sampled-' + str(active) + '.glb')
            export_glb(snapshot, tmp_path, path, export_mode='static_snapshot', source_snapshot=source)
            assert path.is_file()
    finally:
        service.manager.close()


def test_geometry_normal_policy_has_exact_static_surface_and_explicit_animated_limit(tmp_path):
    service, _ = rigged(tmp_path, painted_before=True)
    try:
        source = service.store.snapshot(); actor = source['actors']['ribbon-actor']
        actor['deformation'] = {'backend': 'cpu', 'normal_policy': 'geometry'}
        actor['pose'] = {'joint_1': {'euler_deg': [25, 15, 35]}, 'joint_2': {'euler_deg': [0, 0, -20]}}
        snapshot = prepare_snapshot(source, tmp_path)
        for mode in ('source', 'animated'):
            output = tmp_path / (mode + '.glb')
            with pytest.raises(ValueError, match='skin normals'):
                export_glb(snapshot, tmp_path, output, export_mode=mode, source_snapshot=source)
            assert not output.exists()
        output = tmp_path / 'posed-normals.glb'
        export_glb(snapshot, tmp_path, output, export_mode='static_snapshot', source_snapshot=source)
        doc, buffers, _ = _read_gltf(output)
        node = next(n for n in doc['nodes'] if n.get('extras', {}).get('imaginery_entity_id') == 'ribbon')
        primitive = doc['meshes'][node['mesh']]['primitives'][0]
        expected = _read(active_geometry_parts(snapshot['entities'][0])[0], tmp_path)['normals'][:, [0, 2, 1]] * [1, 1, -1]
        assert np.allclose(_accessor(doc, buffers, primitive['attributes']['NORMAL']), expected, rtol=0, atol=.0000001)
    finally:
        service.manager.close()


def test_normal_service_export_retains_native_surface_across_both_captures(tmp_path):
    service, _ = rigged(tmp_path, painted_before=True)
    try:
        outcome = service.call('export.glb', {'path': str(tmp_path / 'actor.glb'),
                                             'export_mode': 'source', 'candidate_only': True})
        doc, _, _ = _read_gltf(Path(outcome['path']))
        assert doc['skins']
        node = next(n for n in doc['nodes'] if n.get('extras', {}).get('imaginery_entity_id') == 'ribbon')
        primitive = doc['meshes'][node['mesh']]['primitives'][0]
        material = doc['materials'][primitive['material']]
        assert '-paint-' in material['extras']['imaginery_material_id']
    finally:
        service.manager.close()


def test_shared_timeline_morph_before_skin_keeps_metric_paint_and_posed_static_export(tmp_path):
    from imaginery.face_body_composition import author_actor_face_clip, compose_actor_rest
    service, _ = rigged(tmp_path, painted_before=True)
    try:
        service.call('actor.retarget', {'actor_id': 'ribbon-actor', 'source_actor_id': 'ribbon-actor',
            'motion_id': 'bend', 'frames': [{'time': 0, 'pose': {}},
                {'time': 1, 'pose': {'joint_1': {'euler_deg': [0, 0, 35]}}},
                {'time': 2, 'pose': {}}]})
        source = service.store.snapshot(); actor = source['actors']['ribbon-actor']
        rest = actor['rest_mesh']; v = np.asarray(rest['vertices']); faces = np.asarray(rest['faces'])
        active = v[:, 2] > .3
        basis = np.zeros((1, len(v), 3)); basis[0, active, 1] = .018
        target = {'entity_id': 'ribbon', 'vertices': v, 'faces': faces, 'active': active,
                  'parts': rest['parts'], 'world_transform': np.eye(4), 'inferred_anchors': []}
        outcome = author_actor_face_clip(source, target, np.array([0., 1., 2.]), basis,
            np.array([[0.], [1.], [0.]]), ['local-flex'], tmp_path,
            {'kind': 'authored-ribbon-local-offset'}, {'actor_id': 'ribbon-actor', 'body_motion_id': 'bend'})
        composed = outcome['source']; actor = composed['actors']['ribbon-actor']
        original = copy.deepcopy(composed); snapshots = []
        for time in (0, .43, 1, 1.67):
            snapshot = prepare_snapshot(composed, tmp_path, time=time)
            part = active_geometry_parts(snapshot['entities'][0])[0]
            arrays = _read(part, tmp_path)
            posed_rest, receipt = compose_actor_rest(actor, snapshot, tmp_path)
            sample = receipt['body_sample']
            expected = deform_mesh(rest['vertices'], rest['faces'], actor['rig'], actor['skin'], sample['pose'],
                normals=posed_rest['normals'], morph_offsets=np.asarray(posed_rest['vertices']) - v,
                root_translation=sample['root_translation'])
            assert np.array_equal(arrays['vertices'], np.asarray(expected['vertices'], dtype=np.float32)[faces.reshape(-1)])
            snapshots.append((snapshot, arrays))
        assert composed == original
        assert all(np.array_equal(arrays['uv'], snapshots[0][1]['uv']) for _, arrays in snapshots)
        assert np.max(np.abs(snapshots[2][1]['vertices'] - snapshots[0][1]['vertices'])) > .1
        for mode in ('source', 'animated'):
            with pytest.raises(ValueError, match='facial normals'):
                export_glb(snapshots[2][0], tmp_path, tmp_path / (mode + '.glb'),
                           export_mode=mode, source_snapshot=composed)
            assert not (tmp_path / (mode + '.glb')).exists()
        output = tmp_path / 'morph-skin-paint.glb'
        export_glb(snapshots[1][0], tmp_path, output, export_mode='static_snapshot', source_snapshot=composed)
        doc, buffers, _ = _read_gltf(output)
        node = next(n for n in doc['nodes'] if n.get('extras', {}).get('imaginery_entity_id') == 'ribbon')
        primitive = doc['meshes'][node['mesh']]['primitives'][0]
        assert not primitive.get('targets') and 'skin' not in node
        arrays = snapshots[1][1]
        for key, field in [('POSITION', 'vertices'), ('NORMAL', 'normals')]:
            expected = arrays[field][:, [0, 2, 1]] * [1, 1, -1]
            assert np.allclose(_accessor(doc, buffers, primitive['attributes'][key]), expected, rtol=0, atol=.0000001)
    finally:
        service.manager.close()
