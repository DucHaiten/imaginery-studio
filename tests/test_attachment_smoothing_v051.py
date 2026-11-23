"""Analytical quad smoothing, editable ownership and ordinary native/GLB use."""
import copy
import json

import numpy as np
import pytest
from pygltflib import GLTF2

from imaginery.appearance_hair import (_arrays, _binding_identity, _document,
    _reference, _read_binding, resolve_attachments)
from imaginery.appearance_smoothing import smooth_arrays, smooth_attachment
from imaginery.authoring_geometry import _read
from imaginery.face_body_composition import author_actor_face_clip
from imaginery.provenance import file_sha256, freeze_source
from imaginery.snapshot import prepare_snapshot
from test_surface_attachment_non_head_v051 import fixture, decoded_child, reader, CONVERSION


QUAD = {'quads': [[0, 1, 2, 3]], 'welded_vertex_indices': [0, 1, 2, 3]}


def square(uv=None):
    vertices = np.array([[0., 0, 0], [2., 0, 0], [2., 0, 2.], [0., 0, 2.]])
    current = {'vertices': vertices, 'faces': np.array([[0, 1, 2], [0, 2, 3]]),
               'uv': vertices[:, [0, 2]] / 2 if uv is None else np.asarray(uv, float)}
    return current, vertices


def test_single_quad_matches_analytical_cubic_boundary_and_source_uv():
    current, vertices = square()
    arrays, mapping, report = smooth_arrays(current, vertices, QUAD, 1)
    ids = mapping['render_welded_vertex_indices']
    # Four cubic corners, four edge midpoints and one centre, written without
    # invoking the producer's Catmull operator as a test oracle.
    expected = np.array([[.25, 0, .25], [1.75, 0, .25], [1.75, 0, 1.75],
        [.25, 0, 1.75], [1, 0, 0], [0, 0, 1], [2, 0, 1], [1, 0, 2], [1, 0, 1]])
    np.testing.assert_array_equal(arrays['vertices'], expected[ids])
    assert len(arrays['faces']) == 8
    np.testing.assert_array_equal(arrays['uv'].min(axis=0), [0, 0])
    np.testing.assert_array_equal(arrays['uv'].max(axis=0), [1, 1])
    assert report['uv_zero_area_triangles'] == report['uv_new_reversed_triangles'] == 0


@pytest.mark.parametrize('levels', [True, False, 0, 4, 1.5, '2'])
def test_invalid_level_never_becomes_an_implicit_integer(levels):
    current, vertices = square()
    with pytest.raises(ValueError, match='integer levels'):
        smooth_arrays(current, vertices, QUAD, levels)


def test_face_varying_uv_keeps_original_reversed_triangle_and_coverage():
    # Deliberately authored opposite-sign triangle pair: bilinear interpolation
    # would change it. Every child remains in its original triangle chart.
    current, vertices = square([[0, 0], [1, 0], [.3, .4], [1, 1]])
    arrays, mapping, report = smooth_arrays(current, vertices, QUAD, 2)
    faces = arrays['faces']; uv = arrays['uv'][faces]
    a, b = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
    areas = (a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / 2
    owners = mapping['triangle_source_face_indices']
    np.testing.assert_allclose(np.bincount(owners, weights=areas), [.2, -.05], atol=.00000004, rtol=0)
    assert np.all(areas[owners == 0] > 0) and np.all(areas[owners == 1] < 0)
    assert report['uv_original_opposite_sign_triangle_pairs_retained'] == 1


def two_seamed_quads():
    vertices = np.array([[0., 0, 0], [1, 0, 0], [1, 0, 1], [0, 0, 1],
                         [1., 0, 0], [2, 0, 0], [2, 0, 1], [1, 0, 1]])
    quads = np.array([[0, 1, 2, 3], [4, 5, 6, 7]])
    faces = np.stack((quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]), axis=1).reshape(-1, 3)
    current = {'vertices': vertices, 'faces': faces, 'uv': vertices[:, [0, 2]]}
    definition = {'quads': quads, 'welded_vertex_indices': [0, 1, 2, 3, 1, 4, 5, 2]}
    return current, vertices, definition


def test_numeric_equal_uv_seam_retains_distinct_authored_corner_owners():
    current, vertices, definition = two_seamed_quads()
    arrays, mapping, _ = smooth_arrays(current, vertices, definition, 1)
    # Shared geometric seam midpoint has equal UV numbers but two independently
    # editable source-stencil owners. It must remain two render vertices.
    chosen = np.flatnonzero(np.all(arrays['vertices'] == [1, 0, .5], axis=1))
    assert len(chosen) == 2
    np.testing.assert_array_equal(arrays['uv'][chosen], [[1, .5], [1, .5]])
    assert mapping['render_welded_vertex_indices'][chosen[0]] == mapping['render_welded_vertex_indices'][chosen[1]]
    assert not np.array_equal(mapping['render_uv_source_corner_indices'][chosen[0]],
                              mapping['render_uv_source_corner_indices'][chosen[1]])


def test_welding_rejects_even_a_sub_float32_differential_authored_edit():
    current, vertices, definition = two_seamed_quads()
    vertices[4, 1] = .000000000001
    with pytest.raises(ValueError, match='erase an authored edit'):
        smooth_arrays(current, vertices, definition, 1)


def test_complete_topology_is_required_instead_of_smoothing_selected_fake_faces():
    current, vertices = square()
    current['faces'] = np.array([[0, 1, 2], [0, 3, 2]])
    with pytest.raises(ValueError, match='complete explicit quad cage'):
        smooth_arrays(current, vertices, QUAD, 1)


def test_inconsistently_oriented_shared_edge_is_rejected():
    current, vertices, definition = two_seamed_quads()
    definition['quads'][1] = [7, 6, 5, 4]
    q = definition['quads']
    current['faces'] = np.stack((q[:, [0, 1, 2]], q[:, [0, 2, 3]]), axis=1).reshape(-1, 3)
    with pytest.raises(ValueError, match='oriented shared edges'):
        smooth_arrays(current, vertices, definition, 1)


def test_disconnected_vertex_fan_is_rejected_before_subdivision():
    current, vertices, definition = two_seamed_quads()
    # Two independent squares touching at only one welded corner.
    vertices[4:] += [0, 0, 1]
    definition['welded_vertex_indices'] = [0, 1, 2, 3, 2, 4, 5, 6]
    with pytest.raises(ValueError, match='connected face fan'):
        smooth_arrays(current, vertices, definition, 1)


def _bound_fin(root, profile='surface_weight_lbs'):
    service, _, _ = fixture(root)
    request = {'actor_id': 'fin-actor', 'parent_part_id': 'plate', 'entity_id': 'membrane',
               'deformation_profile': profile, 'attachment_id': 'fin-membrane'}
    result = service.call('actor.attach_surface', request)
    args = {'attachment_id': 'fin-membrane', 'expected_binding_identity': result['identity'],
            'profile': 'explicit_quads', 'levels': 2, 'cage': copy.deepcopy(QUAD)}
    return service, args


@pytest.mark.parametrize('profile', ['vertex_lbs', 'surface_weight_lbs'])
def test_public_operation_preserves_other_source_and_original_deformation_policy(tmp_path, profile):
    service, args = _bound_fin(tmp_path, profile)
    try:
        before = service.store.snapshot()
        result = service.call('actor.smooth_surface', {**args, 'expected_revision': before['revision']})
        after = service.store.snapshot()
        expected = copy.deepcopy(before)
        next(e for e in expected['entities'] if e['id'] == 'membrane')['geometry'] = copy.deepcopy(
            next(e for e in after['entities'] if e['id'] == 'membrane')['geometry'])
        expected['actor_attachments']['fin-membrane'] = after['actor_attachments']['fin-membrane']
        expected['revision'] += 1
        assert after == expected
        assert result['profile'] == profile and result['parent_source_unchanged']
        document = json.loads((tmp_path / result['smoothing']['path']).read_text())
        assert document['input_binding'] == before['actor_attachments']['fin-membrane']
        assert (tmp_path / document['input_mesh']['path']).is_file()
        assert document['report']['levels'] == 2
        assert not result['visual_quality_accepted']
        # The public store owns the operation as a single undo unit.
        service.call('undo')
        restored = service.store.snapshot(); restored['revision'] = before['revision']
        assert restored == before
    finally:
        service.manager.close()


@pytest.mark.parametrize('change', ['identity', 'revision', 'part_metadata', 'mesh_bytes', 'quad_order'])
def test_failed_public_preflight_preserves_source_and_input_files(tmp_path, change):
    service, args = _bound_fin(tmp_path)
    try:
        before = service.store.snapshot()
        part = next(e for e in before['entities'] if e['id'] == 'membrane')['geometry']['parts'][0]
        if change == 'identity': args['expected_binding_identity'] = 'wrong'
        elif change == 'revision': args['expected_revision'] = before['revision'] - 1
        elif change == 'part_metadata':
            part['surface_domain'] = {'do_not_drop': True}
            service.call('source.replace', {'source': before})
            before = service.store.snapshot()
        elif change == 'mesh_bytes':
            part['artifact_sha256'] = '0' * 64
            service.call('source.replace', {'source': before})
            before = service.store.snapshot()
        elif change == 'quad_order': args['cage']['quads'] = [[0, 3, 2, 1]]
        hashes = {str(p): file_sha256(p) for p in tmp_path.rglob('*') if p.is_file() and 'history' not in p.parts}
        with pytest.raises((ValueError, RuntimeError)):
            service.call('actor.smooth_surface', args)
        assert service.store.snapshot() == before
        assert all(file_sha256(path) == sha for path, sha in hashes.items())
    finally:
        service.manager.close()


def test_current_parent_rest_shift_is_carried_before_smoothing(tmp_path):
    service, args = _bound_fin(tmp_path)
    try:
        source = service.store.snapshot()
        source['actors']['fin-actor']['rest_mesh']['vertices'] = (
            np.asarray(source['actors']['fin-actor']['rest_mesh']['vertices']) + [.125, .25, .5]).tolist()
        old = _read_binding(source, tmp_path, source['actor_attachments']['fin-membrane'])
        original = np.asarray(old[3]['vertices'])
        proposal, result = smooth_attachment(source, tmp_path, args)
        witness = json.loads((tmp_path / result['smoothing']['path']).read_text())
        with np.load(tmp_path / witness['correspondence']['path']) as arrays:
            np.testing.assert_array_equal(arrays['source_effective_rest_positions'],
                np.asarray(original + [.125, .25, .5], '<f4').astype(float))
        assert proposal['actors'] == source['actors']
        # After rebinding, ordinary attachment resolution must not add the same
        # original parent-rest shift a second time.
        resolved = resolve_attachments(proposal, tmp_path)
        part = next(e for e in proposal['entities'] if e['id'] == 'membrane')['geometry']['parts'][0]
        actual = _read(part, tmp_path)['vertices']
        np.testing.assert_array_equal(resolved['actors']['attachment:fin-membrane']['rest_mesh']['vertices'], actual)
    finally:
        service.manager.close()


def _retained_quad_fixture(source, root, bad=None):
    reference = source['actor_attachments']['fin-membrane']
    doc, _, _, current, _, _ = _read_binding(source, root, reference)
    obj = root / 'retained-source.obj'
    lines = ['v ' + ' '.join(map(str, v)) for v in current['vertices']]
    lines += ['vt ' + str(u) + ' ' + str(1 - v) for u, v in current['uv']]
    lines += ['f 1/1 2/2 3/3 4/4']
    obj.write_text('\n'.join(lines) + '\n')
    indices = np.arange(4, dtype=np.int64)
    if bad == 'corner': indices[[0, 1]] = indices[[1, 0]]
    trace = _arrays(root, 'retained-fixture-corners', {'obj_vertex_indices': indices,
        'obj_uv_indices': np.arange(4, dtype=np.int64),
        'obj_triangle_vertices': np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64)})
    prior = copy.deepcopy(doc)
    prior['recipe'] = {'profile': 'makehuman_hm08_cards', 'sources': {'obj': _reference(obj, root)},
                       'correspondence': trace}
    if bad == 'owner': prior['parent_actor_id'] = 'unrelated-owner'
    prior['identity'] = _binding_identity(prior)
    if bad == 'identity': prior['identity'] = '0' * 64
    doc['previous_binding'] = _document(root, 'retained-fixture-origin', prior)
    doc['identity'] = _binding_identity(doc)
    proposal = copy.deepcopy(source)
    proposal['actor_attachments']['fin-membrane'] = _document(root, 'retained-fixture-current', doc)
    args = {'attachment_id': 'fin-membrane', 'expected_binding_identity': doc['identity'],
            'profile': 'retained_makehuman_quads', 'levels': 1}
    return proposal, args


def test_retained_profile_recovers_exact_original_quad_and_uses_present_uv(tmp_path):
    service, _ = _bound_fin(tmp_path)
    try:
        source, args = _retained_quad_fixture(service.store.snapshot(), tmp_path)
        part = next(e for e in source['entities'] if e['id'] == 'membrane')['geometry']['parts'][0]
        current = _read(part, tmp_path)
        # The ancestry selects connectivity only. Manual UV edits are consumed
        # from the current source, not restored from the old OBJ texture rows.
        current['uv'] += [.125, .25]
        from imaginery.meshes import write_ply
        write_ply(tmp_path / 'edited-uv.ply', current['vertices'], current['faces'], current['normals'], current['uv'])
        part['path'] = 'edited-uv.ply'; part['artifact_sha256'] = file_sha256(tmp_path / 'edited-uv.ply')
        proposal, result = smooth_attachment(source, tmp_path, args)
        output = next(e for e in proposal['entities'] if e['id'] == 'membrane')['geometry']['parts'][0]
        actual = _read(output, tmp_path)
        np.testing.assert_array_equal(actual['uv'].min(axis=0), current['uv'].astype('<f4').min(axis=0))
        np.testing.assert_array_equal(actual['uv'].max(axis=0), current['uv'].astype('<f4').max(axis=0))
        assert result['report']['source_quads'] == 1
    finally:
        service.manager.close()


@pytest.mark.parametrize('bad', ['corner', 'owner', 'identity'])
def test_rehashed_retained_ancestry_cannot_silently_change_correspondence(tmp_path, bad):
    service, _ = _bound_fin(tmp_path)
    try:
        source, args = _retained_quad_fixture(service.store.snapshot(), tmp_path, bad)
        before = copy.deepcopy(source)
        with pytest.raises(ValueError, match='correspondence|owner|identity'):
            smooth_attachment(source, tmp_path, args)
        assert source == before
    finally:
        service.manager.close()


def test_smoothed_fin_native_glb_and_relocated_source_share_live_motion(tmp_path):
    service, args = _bound_fin(tmp_path)
    try:
        service.call('actor.retarget', {'actor_id': 'fin-actor', 'source_actor_id': 'fin-actor',
            'motion_id': 'flex', 'frames': [{'time': 0., 'pose': {}},
                {'time': 1., 'pose': {'joint_1': {'euler_deg': [15, 8, 20]},
                                     'joint_2': {'euler_deg': [-4, 12, 25]}}},
                {'time': 2., 'pose': {}}]})
        source = service.store.snapshot(); rest = source['actors']['fin-actor']['rest_mesh']
        vertices, faces = np.array(rest['vertices']), np.array(rest['faces'])
        basis = np.zeros((1, 4, 3)); basis[0, :, 1] = .08 * vertices[:, 2]
        target = {'entity_id': 'fin', 'vertices': vertices, 'faces': faces, 'active': np.ones(4, bool),
            'parts': rest['parts'], 'world_transform': np.eye(4), 'inferred_anchors': []}
        source = author_actor_face_clip(source, target, np.array([0., 1., 2.]), basis,
            np.array([[0.], [1.], [.2]]), ['bulge'], tmp_path,
            {'kind': 'independent-fin-smoothing'}, {'actor_id': 'fin-actor', 'body_motion_id': 'flex',
                'normal_policy': 'target_linear'})['source']
        service.call('source.replace', {'source': source})
        service.call('actor.smooth_surface', args)
        source = service.store.snapshot()
        delivered = service.call('export.glb', {'path': str(tmp_path / 'smooth.glb'),
            'export_mode': 'animated', 'candidate_only': True})
        gltf = GLTF2().load(delivered['path'])
        moved = tmp_path / 'relocated'
        capture = freeze_source(source, tmp_path, moved / 'input')
        samples = []
        for seconds in [0., .37, 1., 1.63, 2.]:
            snapshot = prepare_snapshot(source, tmp_path, time=seconds)
            reopened = prepare_snapshot(capture['source'], moved, time=seconds)
            parts = [next(e for e in view['entities'] if e['id'] == 'membrane')['geometry']['parts'][0]
                     for view in (snapshot, reopened)]
            actual, restored = _read(parts[0], tmp_path), _read(parts[1], moved)
            for key in ('vertices', 'faces', 'normals', 'uv'):
                np.testing.assert_array_equal(actual[key], restored[key])
            positions, normals, primitive = decoded_child(gltf, seconds)
            corners = reader._accessor(gltf, primitive.indices).ravel()
            np.testing.assert_allclose(positions[corners], actual['vertices'][actual['faces'].ravel()] @ CONVERSION.T,
                                       rtol=0, atol=.000001)
            np.testing.assert_allclose(normals[corners], actual['normals'][actual['faces'].ravel()] @ CONVERSION.T,
                                       rtol=0, atol=.000002)
            samples.append(positions)
        assert np.max(np.abs(samples[2] - samples[0])) > .05
        assert service.store.snapshot() == source
    finally:
        service.manager.close()
