"""Source crop continuation through the public service and real consumers."""
import copy
import hashlib
import io
import json
import zipfile

import numpy as np
import pytest

from imaginery.actor_normal_correction import bake, read as read_normals
from imaginery.actor_region_extension import _appearance, _mesh, validate_extension
from imaginery.assets import export_glb
from imaginery.face_body_composition import _read as read_face
from imaginery.meshes import active_geometry_parts
from imaginery.oral_region import _store_arrays, _identity
from imaginery.portability import bundle_project, verify_bundle
from imaginery.provenance import freeze_source
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, RevisionConflict
from test_actor_normal_correction_v051 import _posed, _angular
from test_face_normal_v051 import composed_scene


def full_source(root, actor):
    part = actor['rest_mesh']['parts'][0]
    count = part['vertex_count']; old = np.asarray(actor['rest_mesh']['vertices'][:count])
    vertices = old.tolist(); faces = copy.deepcopy(actor['rest_mesh']['faces'][:part['face_count']])
    above = 0
    for z in (-.2, -.4, -.6):
        below = len(vertices)
        vertices += [[x, .06 * (z / .6) ** 2, z] for x in (-.08, 0, .08)]
        for column in range(2):
            faces += [[below + column, below + column + 1, above + column + 1],
                      [below + column, above + column + 1, above + column]]
        above = below
    vertices = np.asarray(vertices, '<f4'); faces = np.asarray(faces, np.int64)
    uv = np.c_[(vertices[:, 0] + .08) / .16, vertices[:, 2] / 1.2].astype('<f4')
    return _store_arrays(root, 'full-ribbon-source', {'vertices': vertices, 'faces': faces,
        'uv_corners': uv[faces], 'original_triangle_indices': np.arange(part['face_count'], dtype=np.int64),
        'part_vertex_indices': np.arange(count, dtype=np.int64)})


@pytest.fixture
def extension_scene(tmp_path):
    service, source, _, _ = composed_scene(tmp_path, policy='target_linear')
    source['timeline']['evaluate'] = False
    service.store.execute('source.replace', {'source': source}, service.store.source['revision'])
    source = service.store.snapshot()
    reference = full_source(tmp_path, source['actors']['ribbon-actor'])
    args = {'actor_id': 'ribbon-actor', 'source_part_id': 'fabric', 'part_id': 'continuation',
        'profile': 'explicit', 'definition': {'source': reference}, 'bottom_z_m': -.61,
        'base_joint_id': 'joint_0', 'rebind_existing_performance': True,
        'expected_rest_mesh_identity': source['actors']['ribbon-actor']['skin']['mesh_identity'],
        'expected_revision': source['revision']}
    try:
        yield service, source, args, tmp_path
    finally:
        service.manager.close()


def test_public_extension_preserves_source_and_paint_in_one_undo_revision(extension_scene):
    service, before, args, root = extension_scene
    old = before['actors']['ribbon-actor']; result = service.call('actor.extend_region', args)
    after = service.store.snapshot(); actor = after['actors']['ribbon-actor']; n = len(old['rest_mesh']['vertices'])
    assert result['revision'] == before['revision'] + 1
    assert result['added_triangles'] == 12 and result['joined_source_edges'] == 2
    assert result['source_boundary_vertices'] == 3
    assert after['materials'] == before['materials'] and after['entities'][1:] == before['entities'][1:]
    assert after['timeline'] == before['timeline']
    assert active_geometry_parts(after['entities'][0])[:-1] == active_geometry_parts(before['entities'][0])
    for name in ('vertices', 'normals', 'uv'):
        assert np.asarray(actor['rest_mesh'][name][:n]).tobytes() == np.asarray(old['rest_mesh'][name]).tobytes()
    assert actor['rest_mesh']['faces'][:len(old['rest_mesh']['faces'])] == old['rest_mesh']['faces']
    assert actor['rest_mesh']['parts'][:-1] == old['rest_mesh']['parts']
    for name in ('joint_indices', 'weights'):
        assert actor['skin'][name][:n] == old['skin'][name]
    assert all(actor[key] == old[key] for key in ('rig', 'motions', 'pose', 'root_translation'))
    _, old_arrays = read_face(old, root); _, arrays = read_face(actor, root)
    assert arrays['basis'][:, :n].tobytes() == old_arrays['basis'].tobytes()
    assert arrays['active'][:n].tobytes() == old_arrays['active'].tobytes()
    assert arrays['times'].tobytes() == old_arrays['times'].tobytes()
    assert arrays['weights'].tobytes() == old_arrays['weights'].tobytes()
    validate_extension(actor, root)
    service.call('undo')
    undone = service.store.snapshot(); undone['revision'] = before['revision']
    assert undone == before


def test_native_seam_positions_and_normals_match_at_independent_times(extension_scene):
    service, before, args, root = extension_scene
    service.call('actor.extend_region', args); after = service.store.snapshot()
    actor = after['actors']['ribbon-actor']; groups = validate_extension(actor, root)
    for time in (.0, .173, .437, .789, 1., 1.277, 1.669, 2.4):
        _, _, posed = _posed(after, root, time)
        _, _, prior = _posed(before, root, time)
        n = len(before['actors']['ribbon-actor']['rest_mesh']['vertices'])
        assert np.array_equal(np.asarray(posed['vertices'])[:n], prior['vertices'])
        vertices, normals = np.asarray(posed['vertices']), np.asarray(posed['normals'])
        for group in groups:
            assert np.max(np.linalg.norm(vertices[group] - vertices[group[0]], axis=1)) == 0
            assert _angular(normals[group], np.broadcast_to(normals[group[0]], (len(group), 3))).max() < .001
        faces = np.asarray(posed['faces']); triangles = vertices[faces]
        vectors = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        for group in groups:
            incident = np.any(np.isin(faces, group), axis=1)
            expected = vectors[incident].sum(axis=0); expected /= np.linalg.norm(expected)
            assert _angular(normals[group], np.broadcast_to(expected, (len(group), 3))).max() <= .501
        # Exercise native packet preparation, including the painted old part.
        snapshot = prepare_snapshot(after, root, time=time)
        assert len(active_geometry_parts(snapshot['entities'][0])) == 3


def test_relocated_source_and_animated_glb_consume_the_owned_seam(extension_scene):
    service, _, args, root = extension_scene
    service.call('actor.extend_region', args); source = service.store.snapshot()
    destination = root / 'relocated'
    result = freeze_source(source, root, destination / 'input')
    relocated = result['source']; actor = relocated['actors']['ribbon-actor']
    validate_extension(actor, destination)
    read_normals(actor, destination)
    snapshot = prepare_snapshot(relocated, destination, time=.437)
    report = export_glb(snapshot, destination, destination / 'continued.glb',
                        export_mode='animated', source_snapshot=relocated)
    assert (destination / 'continued.glb').is_file()
    assert report['path'].endswith('continued.glb')


def test_stale_source_and_nonboundary_source_fail_without_committing(extension_scene):
    service, source, args, root = extension_scene
    with pytest.raises(RevisionConflict):
        service.call('actor.extend_region', {**args, 'expected_revision': source['revision'] - 1})
    with pytest.raises(ValueError, match='below the retained crop'):
        service.call('actor.extend_region', {**args, 'bottom_z_m': .1})
    assert service.store.snapshot() == source


def test_relabelled_seam_and_partial_normal_ownership_are_rejected(extension_scene):
    service, _, args, root = extension_scene
    service.call('actor.extend_region', args); source = service.store.snapshot()
    actor = source['actors']['ribbon-actor']
    with pytest.raises(ValueError, match='every side'):
        bake(actor, source, root, {'part_ids': ['fabric']})
    broken = copy.deepcopy(actor)
    broken['region_extension']['seam_groups'][0].append(4)
    broken['region_extension']['id'] = _identity(broken['region_extension'])
    with pytest.raises(ValueError, match='physical source correspondence'):
        validate_extension(broken, root)
    broken = copy.deepcopy(actor); broken['rest_mesh']['vertices'][0][1] += .01
    with pytest.raises(ValueError, match='retained source vertices'):
        validate_extension(broken, root)


def test_discoverable_mcp_route_runs_the_same_public_transaction(extension_scene):
    from imaginery.service import serve_mcp, tool_definitions
    service, before, args, root = extension_scene
    schema = next(row['inputSchema'] for row in tool_definitions() if row['name'] == 'actor_extend_region')
    assert schema['properties']['profile']['enum'] == ['explicit', 'makehuman_hm08']
    assert schema['properties']['definition']['properties']['source']['required'] == ['path', 'sha256']
    requests = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}},
        {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
         'params': {'name': 'actor_extend_region', 'arguments': args}}]
    output = io.StringIO()
    serve_mcp(service, io.StringIO('\n'.join(json.dumps(request) for request in requests) + '\n'), output)
    result = json.loads(output.getvalue().splitlines()[-1])['result']
    assert not result['isError']
    result = json.loads(result['content'][0]['text'])
    assert result['revision'] == before['revision'] + 1
    validate_extension(service.store.snapshot()['actors']['ribbon-actor'], root)


def test_changed_full_source_bytes_reject_before_commit(extension_scene):
    service, before, args, root = extension_scene
    path = root / args['definition']['source']['path']
    path.write_bytes(path.read_bytes() + b'changed-source')
    with pytest.raises(ValueError, match='absent, altered'):
        service.call('actor.extend_region', args)
    assert service.store.snapshot() == before


def test_pinned_source_references_survive_capture_and_portable_reopen(extension_scene):
    service, _, args, root = extension_scene
    dependency = root / 'retained-source-provenance.txt'
    dependency.write_bytes(b'original source correspondence provenance')
    reference = {'path': dependency.name, 'sha256': hashlib.sha256(dependency.read_bytes()).hexdigest(),
                 'immutable': True}
    request = {**args, 'definition': {**args['definition'], 'source_references': [reference]}}
    service.call('actor.extend_region', request)
    source = service.store.snapshot()
    destination = root / 'source-reference-capture'
    relocated = freeze_source(source, root, destination / 'input')['source']
    actor = relocated['actors']['ribbon-actor']
    retained = actor['region_extension']['definition']['source_references'][0]
    assert retained['sha256'] == reference['sha256']
    assert (destination / retained['path']).resolve().is_relative_to(destination)
    assert (destination / retained['path']).read_bytes() == dependency.read_bytes()
    validate_extension(actor, destination)

    archive = root / 'continued-project.zip'
    report = bundle_project(service.store, archive)
    assert report['reopen_verified'] is True and report['dependency_closure_verified'] is True
    manifest = verify_bundle(archive)
    assert any(item['path'] == dependency.name and item['sha256'] == reference['sha256']
               for item in manifest['files'])
    portable = root / 'portable-reopened'
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(portable)
    reopened = ProjectStore.open(portable)
    restored = reopened.snapshot()
    validate_extension(restored['actors']['ribbon-actor'], portable)
    read_normals(restored['actors']['ribbon-actor'], portable)
    for time in (0., .437, 1.277):
        _, _, original_pose = _posed(source, root, time)
        _, _, reopened_pose = _posed(restored, portable, time)
        assert np.array_equal(original_pose['vertices'], reopened_pose['vertices'])
        assert np.array_equal(original_pose['normals'], reopened_pose['normals'])
    dependency.write_bytes(b'changed source correspondence provenance')
    with pytest.raises(ValueError, match='absent, altered'):
        validate_extension(source['actors']['ribbon-actor'], root)


def test_legacy_region_dependency_records_still_authenticate_bytes(extension_scene):
    service, _, args, root = extension_scene
    dependency = root / 'retained-legacy-provenance.txt'
    dependency.write_bytes(b'original legacy source correspondence')
    reference = {'path': dependency.name, 'sha256': hashlib.sha256(dependency.read_bytes()).hexdigest()}
    service.call('actor.extend_region', {**args,
        'definition': {**args['definition'], 'dependencies': [reference]}})
    actor = service.store.snapshot()['actors']['ribbon-actor']
    validate_extension(actor, root)
    dependency.write_bytes(b'altered legacy source correspondence')
    with pytest.raises(ValueError, match='absent, altered'):
        validate_extension(actor, root)


@pytest.mark.parametrize('damage', [
    'nonfinite_position', 'complex_position', 'floating_faces', 'reversed_retained_face',
    'duplicate_triangle', 'mapping_outside', 'nonfinite_uv', 'complex_uv', 'collapsed_triangle',
])
def test_malformed_full_source_rejects_without_source_commit(extension_scene, damage):
    service, before, args, root = extension_scene
    with np.load(root / args['definition']['source']['path'], allow_pickle=False) as archive:
        data = {key: archive[key].copy() for key in archive.files}
    if damage == 'nonfinite_position':
        data['vertices'][-1, 0] = np.inf
    elif damage == 'complex_position':
        data['vertices'] = data['vertices'].astype(np.complex128)
        data['vertices'][-1, 0] += .01j
    elif damage == 'floating_faces':
        data['faces'] = data['faces'].astype(float)
    elif damage == 'reversed_retained_face':
        data['faces'][0] = data['faces'][0, ::-1]
    elif damage == 'duplicate_triangle':
        data['faces'][-1] = data['faces'][-2]
    elif damage == 'mapping_outside':
        data['part_vertex_indices'][0] = len(data['vertices'])
    elif damage == 'nonfinite_uv':
        data['uv_corners'][-1, 0, 0] = np.nan
    elif damage == 'complex_uv':
        data['uv_corners'] = data['uv_corners'].astype(np.complex128)
        data['uv_corners'][-1, 0, 0] += .01j
    else:
        last = data['faces'][-1]
        data['vertices'][last[0]] = data['vertices'][last[1]]
    reference = _store_arrays(root, 'invalid-region-' + damage, data)
    with pytest.raises(ValueError):
        service.call('actor.extend_region', {**args, 'definition': {'source': reference}})
    assert service.store.snapshot() == before


@pytest.mark.parametrize(('damage', 'message'), [
    ('missing_reservation', 'reserve the complete original crop'),
    ('adjacent_winding', 'inconsistent adjacent triangle winding'),
    ('nonmanifold_edge', 'nonmanifold edge'),
    ('point_only_contact', 'unowned point-only seam'),
])
def test_invalid_boundary_topology_rejects_before_source_commit(extension_scene, damage, message):
    service, before, args, root = extension_scene
    with np.load(root / args['definition']['source']['path'], allow_pickle=False) as archive:
        data = {key: archive[key].copy() for key in archive.files}
    if damage == 'missing_reservation':
        data['original_triangle_indices'] = data['original_triangle_indices'][1:]
    elif damage == 'adjacent_winding':
        data['faces'][-1] = data['faces'][-1, ::-1]
        data['uv_corners'][-1] = data['uv_corners'][-1, ::-1]
    else:
        first_new = len(data['part_vertex_indices'])
        # The existing ribbon continuation has three rows of three vertices.
        # Join an already paired edge, or touch old vertex 3 off the real seam.
        triangle = ([first_new, first_new + 1, first_new + 8]
                    if damage == 'nonmanifold_edge' else [first_new + 6, first_new + 3, 3])
        data['faces'] = np.vstack((data['faces'], triangle))
        data['uv_corners'] = np.concatenate((data['uv_corners'], np.zeros((1, 3, 2))))
    reference = _store_arrays(root, 'invalid-region-' + damage, data)
    with pytest.raises(ValueError, match=message):
        service.call('actor.extend_region', {**args, 'definition': {'source': reference}})
    assert service.store.snapshot() == before


def test_unsigned_source_coordinates_keep_oriented_surface_directions():
    data = {'vertices': np.array([[0, 0, 0], [0, 1, 0], [1, 0, 0]], dtype=np.uint32),
        'faces': np.array([[0, 1, 2]], dtype=np.int64),
        'uv_corners': np.zeros((1, 3, 2), dtype=np.float32)}
    geometry, _, _ = _mesh(data, np.array([0]), np.arange(3))
    assert np.array_equal(geometry['normals'], np.tile([0., 0., -1.], (3, 1)))


def _makehuman_material_source(root):
    """Only the retained mapping proof is needed for this appearance admission."""
    def write(name, content):
        path = root / name
        path.write_bytes(content)
        return {'path': name, 'sha256': hashlib.sha256(content).hexdigest()}
    diffuse = write('full-diffuse.png', b'retained-full-source-diffuse')
    packed = write('packed-diffuse.png', b'retained-packed-diffuse')
    packing = write('packing.json', json.dumps({'source_sha256': diffuse['sha256'],
        'output_sha256': packed['sha256'], 'source_rgb_crops_exact': True}).encode())
    material = {'id': 'skin', 'type': 'principled', 'base_color': [1., 1., 1.],
        'roughness': .48, 'metallic': 0., 'fields': {}, 'native': {},
        'textures': {'base_color': {**packed, 'uv_scale': [1., 1.], 'uv_offset': [0., 0.],
                                    'wrap': 'clamp', 'filter': 'bilinear', 'color_space': 'sRGB'},
                     'roughness': None, 'normal': None}}
    source = {'materials': {'skin': material}, 'entities': [{'id': 'actor-entity',
        'params': {'appearance_source': {'inputs': {
            'skin_diffuse': diffuse, 'skin_atlas': packed, 'atlas_packing': packing}}}}]}
    return source, diffuse


@pytest.mark.parametrize('channel', ['roughness', 'normal', 'opacity', 'emission',
                                    'fields', 'uv_scale', 'uv_offset'])
def test_makehuman_appearance_refuses_unmapped_atlas_channels(tmp_path, channel):
    source, diffuse = _makehuman_material_source(tmp_path)
    material = source['materials']['skin']
    if channel == 'fields':
        material['fields'] = {'roughness': {'type': 'checker', 'scale': .01}}
    elif channel in ('uv_scale', 'uv_offset'):
        material['textures']['base_color'][channel] = [2., 1.] if channel == 'uv_scale' else [.2, 0.]
    else:
        material['textures'][channel] = diffuse
    before = copy.deepcopy(source)
    with pytest.raises(ValueError, match='cannot remap'):
        _appearance(source, tmp_path, {'entity_id': 'actor-entity'}, {'material': 'skin'},
                    'extension', {'profile': 'makehuman_hm08'})
    assert source == before


def test_makehuman_appearance_retains_scalar_channels_and_original_material(tmp_path):
    source, diffuse = _makehuman_material_source(tmp_path)
    before = copy.deepcopy(source)
    material_id, report = _appearance(source, tmp_path, {'entity_id': 'actor-entity'},
        {'material': 'skin'}, 'extension', {'profile': 'makehuman_hm08'})
    assert source['materials']['skin'] == before['materials']['skin']
    assert source['entities'] == before['entities']
    material = source['materials'][material_id]
    expected = copy.deepcopy(before['materials']['skin'])
    expected.update(id=material_id, name='Retained upper torso skin')
    expected['textures']['base_color'].update(diffuse)
    assert material == expected
    assert report['previous_material_and_paint_unchanged'] is True


def test_valid_region_consumers_do_not_require_a_normal_correction_track(extension_scene):
    service, _, args, root = extension_scene
    service.call('actor.extend_region', args)
    source = service.store.snapshot()
    source['actors']['ribbon-actor'].pop('normal_correction')
    for time in (0., .437, 1.277):
        snapshot = prepare_snapshot(source, root, time=time)
        assert len(active_geometry_parts(snapshot['entities'][0])) == 3
    for mode in ('static_snapshot', 'animated'):
        path = root / (mode + '-without-correction.glb')
        export_glb(snapshot, root, path, export_mode=mode, source_snapshot=source)
        assert path.is_file()


@pytest.mark.parametrize('damage', ['binding_identity', 'dependency_hash', 'dependency_bytes', 'seam'])
def test_region_ownership_is_checked_without_optional_normal_correction(extension_scene, damage):
    service, _, args, root = extension_scene
    service.call('actor.extend_region', args)
    source = service.store.snapshot()
    source['actors']['ribbon-actor'].pop('normal_correction')
    # Retain a valid compiled packet to prove export consults the current
    # authoritative extension, rather than accepting its already valid PLY.
    snapshot = prepare_snapshot(source, root, time=.437)
    actor = source['actors']['ribbon-actor']
    binding = actor['region_extension']
    if damage == 'binding_identity':
        binding['id'] = '0' * 64
    elif damage == 'dependency_hash':
        binding['definition']['source']['sha256'] = '0' * 64
        binding['id'] = _identity(binding)
    elif damage == 'dependency_bytes':
        path = root / binding['definition']['source']['path']
        path.write_bytes(path.read_bytes() + b'changed-source')
    else:
        binding['seam_groups'][0].append(4)
        binding['id'] = _identity(binding)
    with pytest.raises(ValueError):
        prepare_snapshot(source, root, time=.437)
    for mode in ('static_snapshot', 'animated'):
        path = root / (mode + '-invalid-region.glb')
        with pytest.raises(ValueError):
            export_glb(snapshot, root, path, export_mode=mode, source_snapshot=source)
        assert not path.exists()
