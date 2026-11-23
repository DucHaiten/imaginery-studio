"""Continuous skin transfer, live ownership and native/export consumers."""
import copy
import json
from pathlib import Path

import numpy as np
import pytest
from pygltflib import GLTF2

from imaginery.appearance_hair import resolve_attachments
from imaginery.appearance_surface_attachment import bind_coordinates, skin_rows, validate_coordinates
from imaginery.assets import export_glb
from imaginery.authoring_geometry import _read
from imaginery.meshes import write_ply
from imaginery.provenance import file_sha256, freeze_source
from imaginery.snapshot import prepare_snapshot
from test_appearance_hair_v051 import add_cards, _card_part, decoded_child
from test_face_normal_v051 import composed_scene


def test_closest_surface_is_continuous_across_triangle_boundary():
    parent = np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]])
    faces = np.array([[0, 1, 2], [1, 3, 2]])
    points = np.array([[.49, .49, .1], [.51, .51, .1], [1.2, .3, .1]])
    data, distances = bind_coordinates(points, parent, faces, np.ones(4, bool))
    np.testing.assert_allclose(data['anchor_rest_positions'], [[.49, .49, 0], [.51, .51, 0], [1, .3, 0]], atol=.000000000001)
    np.testing.assert_allclose(distances, [.1, .1, np.sqrt(.05)])
    # A scalar skin field equal to x must cross the shared edge continuously.
    sampled = (data['anchor_barycentric_weights'] * parent[data['anchor_vertex_indices'], 0]).sum(axis=1)
    np.testing.assert_allclose(sampled, [.49, .51, 1.])
    validate_coordinates(data, len(points), parent, faces)


def test_excluded_corner_removes_whole_triangle_from_support():
    parent = np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]])
    faces = np.array([[0, 1, 2], [1, 3, 2]])
    data, _ = bind_coordinates(np.array([[.7, .7, .1]]), parent, faces, np.array([True, True, True, False]))
    np.testing.assert_array_equal(data['anchor_face_indices'], [0])
    np.testing.assert_allclose(data['anchor_rest_positions'], [[.5, .5, 0]])


def test_fifth_positive_skin_influence_is_rejected_without_truncation():
    parent = {'rest_mesh': {'vertices': [[0, 0, 0]] * 3},
        'rig': {'joints': [{'id': 'j' + str(i)} for i in range(5)], 'identity': 'rig'},
        'skin': {'joint_indices': [[0, 1, 0, 0], [2, 3, 0, 0], [4, 0, 0, 0]],
            'weights': [[.5, .5, 0, 0], [.5, .5, 0, 0], [1., 0, 0, 0]],
            'joint_order': ['j' + str(i) for i in range(5)], 'rig_identity': 'rig'}}
    with pytest.raises(ValueError, match='more than four'):
        skin_rows(parent, np.array([[0, 1, 2]]), np.array([[.25, .25, .5]]))


@pytest.fixture(scope='module')
def bound(tmp_path_factory):
    root = tmp_path_factory.mktemp('surface-attachment')
    service, source, target, basis = composed_scene(root, policy='target_linear')
    try:
        source, args, _ = add_cards(root, source)
        args.pop('anchor_vertex_indices')
        part = _card_part(source); arrays = _read(part, root)
        arrays['vertices'] += [.011, 0, .023]
        write_ply(root / part['path'], arrays['vertices'], arrays['faces'], arrays['normals'], arrays['uv'])
        part['artifact_sha256'] = file_sha256(root / part['path'])
        service.store.execute('source.replace', {'source': source})
        before = service.store.snapshot()
        args['deformation_profile'] = 'surface_weight_lbs'
        result = service.call('actor.attach_surface', {**args, 'expected_revision': before['revision']})
        source = service.store.snapshot()
        document = json.loads((root / result['binding']['path']).read_text())
        with np.load(root / document['coordinates']['path'], allow_pickle=False) as archive:
            coordinates = {k: archive[k].copy() for k in archive.files}
        times = [0., .317, 1., 1.371, 2.]
        samples = [prepare_snapshot(source, root, time=t) for t in times]
        path = root / 'surface-attachment.glb'
        export_glb(samples[1], root, path, export_mode='animated', source_snapshot=source)
        yield locals()
    finally:
        service.manager.close()


def test_public_binding_preserves_all_parent_and_source_fields(bound):
    after = copy.deepcopy(bound['source']); after.pop('actor_attachments')
    after['revision'] = bound['before']['revision']
    assert after == bound['before']
    assert bound['result']['profile'] == 'surface_weight_lbs'
    assert bound['document']['schema'] == 'imaginery.actor-surface-weight-attachment.v1'
    assert np.any(np.count_nonzero(bound['coordinates']['anchor_barycentric_weights'], axis=1) > 1)


def test_actual_glb_matches_native_at_offkey_times(bound):
    gltf = GLTF2().load(str(bound['path']))
    conversion = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]])
    for seconds, snapshot in zip(bound['times'], bound['samples']):
        p, n, primitive, _ = decoded_child(gltf, 'source-cards', seconds)
        actual = _read(_card_part(snapshot), bound['root'])
        from test_face_normal_consumer_v051 import consumer
        corners = consumer._accessor(gltf, primitive.indices).ravel()
        native_corners = actual['faces'].ravel()
        np.testing.assert_allclose(p[corners], actual['vertices'][native_corners] @ conversion.T, rtol=0, atol=.000001)
        np.testing.assert_allclose(n[corners], actual['normals'][native_corners] @ conversion.T, rtol=0, atol=.000002)


def test_live_parent_skin_changes_are_interpolated_without_rebinding(bound):
    source = copy.deepcopy(bound['source']); parent = source['actors']['ribbon-actor']
    parent['skin']['joint_indices'] = [[0, 1, 0, 0]] * len(parent['rest_mesh']['vertices'])
    parent['skin']['weights'] = [[.3, .7, 0, 0]] * len(parent['rest_mesh']['vertices'])
    expanded = resolve_attachments(source, bound['root'])
    child = expanded['actors']['attachment:source-cards']
    np.testing.assert_allclose(child['skin']['weights'], [[.7, .3, 0, 0]] * 4)
    np.testing.assert_array_equal(child['skin']['joint_indices'], [[1, 0, 0, 0]] * 4)
    assert expanded['actors']['ribbon-actor'] == parent


def test_relocated_capture_consumes_surface_coordinates(bound, tmp_path):
    captured = freeze_source(bound['source'], bound['root'], tmp_path / 'input')
    original = prepare_snapshot(bound['source'], bound['root'], time=.317)
    reopened = prepare_snapshot(captured['source'], tmp_path, time=.317)
    a, b = [_read(_card_part(s), r) for s, r in [(original, bound['root']), (reopened, tmp_path)]]
    for name in ('vertices', 'faces', 'normals', 'uv'):
        np.testing.assert_array_equal(a[name], b[name])


def test_failed_rebind_retains_public_source_revision(bound):
    service = bound['service']; before = service.store.snapshot()
    with pytest.raises(ValueError, match='triangle coordinates'):
        service.call('actor.attach_surface', {**bound['args'],
            'anchor_vertex_indices': [0] * 4, 'replace_identity': bound['document']['identity'],
            'expected_revision': before['revision']})
    assert service.store.snapshot() == before
