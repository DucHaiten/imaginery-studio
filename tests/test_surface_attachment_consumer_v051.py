"""Independent surface-field reconstruction and corrupted-delivery rejection."""
import copy
import json

import numpy as np
import pytest
from pygltflib import GLTF2

from imaginery.appearance_hair import _binding_identity
from imaginery.oral_region import _json_reference
from imaginery.provenance import file_sha256
from test_appearance_hair_v051 import attachment_consumer, bound as vertex_bound
from test_face_normal_consumer_v051 import _replace_accessor
from test_surface_weight_attachment_v051 import bound as surface_bound


def _samples(bound):
    return [{'time_seconds': time, 'snapshot': snapshot}
            for time, snapshot in zip(bound['times'], bound['samples'])]


def _report(bound, *, source=None, path=None):
    return attachment_consumer.compare_attachments(
        bound['source'] if source is None else source, _samples(bound),
        bound['root'], bound['path'] if path is None else path)


def _fields_fixture():
    # The selected part has both a nonzero vertex and face offset. All expected
    # convex shares below are hand-computed, without the attachment producer.
    vertices = np.array([[8., 8, 8], [9., 9, 9], [0., 0, 0], [2., 0, 0], [0., 2, 0]])
    actor = {'rest_mesh': {'vertices': vertices.tolist(), 'faces': [[0, 1, 2], [2, 3, 4]]},
        'rig': {'joints': [{'id': 'a'}, {'id': 'b'}, {'id': 'c'}]},
        'skin': {'joint_indices': [[0, 0, 0, 0], [0, 0, 0, 0],
                                  [0, 0, 0, 0], [1, 0, 0, 0], [2, 0, 0, 0]],
                 'weights': [[1., 0, 0, 0]] * 5}}
    part = {'vertex_start': 2, 'vertex_count': 3, 'face_start': 1, 'face_count': 1}
    bary = np.array([[.25, .25, .5]])
    triangle = vertices[[[2, 3, 4]]]
    point = np.array([[.5, 1., 0.]])
    child = point + [0, 0, .125]
    data = {'anchor_vertex_indices': np.array([[0, 1, 2]]),
        'anchor_face_indices': np.array([0]), 'anchor_barycentric_weights': bary,
        'anchor_triangle_rest_positions': triangle, 'anchor_rest_positions': point,
        'child_rest_positions': child, 'rest_offsets': child - point,
        'eligible_parent_vertices': np.ones(3, bool)}
    document = {'schema': 'imaginery.actor-surface-weight-attachment.v1',
                'profile': 'surface_weight_lbs'}
    return document, data, actor, part


def test_surface_consumer_reads_actual_offkey_native_and_glb_outputs(surface_bound):
    report = _report(surface_bound)
    assert report['passed'], report
    assert report['checks']['off_key_sample_present']
    assert report['checks']['current_source_unchanged']
    assert report['checks']['dependency_bytes_unchanged']
    assert report['attachments'][0]['profile'] == 'surface_weight_lbs'
    assert len(report['samples']) == len(surface_bound['times'])


def test_legacy_vertex_consumer_keeps_exact_existing_skin_payload(vertex_bound):
    report = _report(vertex_bound)
    assert report['passed'], report
    assert report['attachments'][0]['profile'] == 'vertex_lbs'
    doc = json.loads((vertex_bound['root'] / vertex_bound['result']['binding']['path']).read_text())
    actor = copy.deepcopy(vertex_bound['source']['actors'][doc['parent_actor_id']])
    part = next(p for p in actor['rest_mesh']['parts'] if p['id'] == doc['parent_part_id'])
    with np.load(vertex_bound['root'] / doc['coordinates']['path'], allow_pickle=False) as archive:
        data = {key: archive[key].copy() for key in archive.files}
    # Legacy mode must retain ordering and zero-weight joint IDs exactly.
    actor['skin']['joint_indices'] = [[1, 0, 1, 1]] * len(actor['rest_mesh']['vertices'])
    actor['skin']['weights'] = [[.25, .75, 0, 0]] * len(actor['rest_mesh']['vertices'])
    anchors, bary, old, current, indices, weights = attachment_consumer._source_fields(
        doc, data, actor, part, len(data['anchor_vertex_indices']))
    assert bary is None
    np.testing.assert_array_equal(anchors, data['anchor_vertex_indices'] + part['vertex_start'])
    np.testing.assert_array_equal(old, data['anchor_rest_positions'])
    np.testing.assert_array_equal(current, np.asarray(actor['rest_mesh']['vertices'])[anchors])
    np.testing.assert_array_equal(indices, [[1, 0, 1, 1]] * len(anchors))
    np.testing.assert_array_equal(weights, [[.25, .75, 0, 0]] * len(anchors))


def test_surface_consumer_resolves_part_offsets_and_live_parent_rest():
    doc, data, actor, part = _fields_fixture()
    original = copy.deepcopy(data)
    actor['rest_mesh']['vertices'][3][2] = .5
    anchors, bary, old, current, indices, weights = attachment_consumer._source_fields(doc, data, actor, part, 1)
    np.testing.assert_array_equal(anchors, [[2, 3, 4]])
    np.testing.assert_array_equal(bary, [[.25, .25, .5]])
    np.testing.assert_array_equal(old, [[.5, 1., 0.]])
    np.testing.assert_array_equal(current, [[.5, 1., .125]])
    # Equal shares retain original rig order. The fourth zero slot is joint0.
    np.testing.assert_array_equal(indices, [[2, 0, 1, 0]])
    np.testing.assert_array_equal(weights, [[.5, .25, .25, 0]])
    for key in data:
        np.testing.assert_array_equal(data[key], original[key])


@pytest.mark.parametrize('corruption', ['barycentric', 'triangle', 'rest_triangle'])
def test_surface_consumer_rejects_changed_coordinate_proof(corruption):
    doc, data, actor, part = _fields_fixture()
    if corruption == 'barycentric':
        data['anchor_barycentric_weights'][0] = [.5, .25, .25]
    elif corruption == 'triangle':
        data['anchor_vertex_indices'][0] = [1, 0, 2]
    else:
        data['anchor_triangle_rest_positions'][0, 0, 2] = .125
    with pytest.raises(ValueError, match='surface attachment coordinates'):
        attachment_consumer._source_fields(doc, data, actor, part, 1)


def test_surface_consumer_rejects_fifth_exact_joint_instead_of_dropping_support():
    doc, data, actor, part = _fields_fixture()
    actor['rig']['joints'] = [{'id': str(i)} for i in range(5)]
    actor['skin']['joint_indices'][2:] = [[0, 1, 0, 0], [2, 3, 0, 0], [4, 0, 0, 0]]
    actor['skin']['weights'][2:] = [[.5, .5, 0, 0], [.5, .5, 0, 0], [1., 0, 0, 0]]
    with pytest.raises(ValueError, match='four exact influences'):
        attachment_consumer._source_fields(doc, data, actor, part, 1)


@pytest.mark.parametrize('corruption', ['barycentric', 'triangle'])
def test_rehashed_consistent_source_change_cannot_reuse_previous_glb(surface_bound, tmp_path, corruption):
    source = copy.deepcopy(surface_bound['source'])
    doc = copy.deepcopy(surface_bound['document'])
    data = copy.deepcopy(surface_bound['coordinates'])
    actor = source['actors'][doc['parent_actor_id']]
    part = next(p for p in actor['rest_mesh']['parts'] if p['id'] == doc['parent_part_id'])
    if corruption == 'barycentric':
        # Keep convex sums, historical rest points and offsets consistent; only
        # the reconstructed current skin/morph fields expose the stale export.
        data['anchor_barycentric_weights'] = np.roll(data['anchor_barycentric_weights'], 1, axis=1)
    else:
        first = part['face_start']; faces = np.asarray(actor['rest_mesh']['faces'])[first:first + part['face_count']]
        data['anchor_face_indices'][:] = 0
        data['anchor_vertex_indices'][:] = faces[0] - part['vertex_start']
        data['anchor_triangle_rest_positions'][:] = np.asarray(actor['rest_mesh']['vertices'])[faces[0]]
    data['anchor_rest_positions'] = np.einsum('ni,nij->nj', data['anchor_barycentric_weights'], data['anchor_triangle_rest_positions'])
    data['rest_offsets'] = data['child_rest_positions'] - data['anchor_rest_positions']
    directory = surface_bound['root'] / 'consumer-changed-inputs' / tmp_path.name
    directory.mkdir(parents=True)
    coordinates_path = directory / 'coordinates.npz'
    np.savez_compressed(coordinates_path, **data)
    doc['coordinates'] = {**doc['coordinates'], 'path': coordinates_path.relative_to(surface_bound['root']).as_posix(),
                          'sha256': file_sha256(coordinates_path)}
    doc['identity'] = _binding_identity(doc)
    document_path = directory / 'attachment.json'
    document_path.write_text(json.dumps(doc, indent=2) + '\n')
    source['actor_attachments'][doc['attachment_id']] = _json_reference(document_path, surface_bound['root'])
    report = _report(surface_bound, source=source)
    assert not report['passed'] and report['failures'], report
    assert any(word in report['failures'][0]['reason'] for word in ('skin', 'morph')), report


@pytest.mark.parametrize('corruption', ['weights', 'joint_indices'])
def test_surface_consumer_rejects_changed_actual_glb_skin(surface_bound, tmp_path, corruption):
    gltf = GLTF2().load(str(surface_bound['path']))
    node = next(node for node in gltf.nodes if (node.extras or {}).get('imaginery_entity_id') == 'source-cards')
    primitive = gltf.meshes[node.mesh].primitives[0]
    decoder = attachment_consumer._decoder()
    if corruption == 'weights':
        index = primitive.attributes.WEIGHTS_0
        values = decoder._accessor(gltf, index)
        values[0, :2] = [.125, .875]
        values[0, 2:] = 0
        _replace_accessor(gltf, index, values)
    else:
        accessor = gltf.accessors[primitive.attributes.JOINTS_0]
        view = gltf.bufferViews[accessor.bufferView]
        dtype = {5121: np.dtype('u1'), 5123: np.dtype('<u2')}[accessor.componentType]
        binary = bytearray(gltf.binary_blob())
        values = np.ndarray((accessor.count, 4), dtype=dtype, buffer=binary,
            offset=(view.byteOffset or 0) + (accessor.byteOffset or 0),
            strides=(view.byteStride or 4 * dtype.itemsize, dtype.itemsize))
        values[0, 0] = 1 - values[0, 0]
        gltf.set_binary_blob(bytes(binary))
    path = tmp_path / (corruption + '.glb')
    gltf.save_binary(str(path))
    report = _report(surface_bound, path=path)
    assert not report['passed'] and report['failures'], report
    assert 'skin' in report['failures'][0]['reason'], report
