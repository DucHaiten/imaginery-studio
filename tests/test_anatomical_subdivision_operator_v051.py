"""Subdivision landmarks must describe the surface actually delivered."""
import numpy as np
import pytest
from scipy import sparse
from scipy.spatial.transform import Rotation

from imaginery.reconstruction_surface import catmull_clark_operator, catmull_clark_surface
from imaginery.reconstruction_portrait import load_anatomy, subdivide_fitted_anatomy
from imaginery.reconstruction import camera_model, fit_mesh_multiview, project_points


def _assert_affine_weights(operator):
    assert sparse.isspmatrix_csr(operator)
    assert np.isfinite(operator.data).all()
    assert np.all(operator.data >= 0)
    np.testing.assert_allclose(np.asarray(operator.sum(axis=1)).ravel(), 1., rtol=0, atol=2e-14)


def _mesh(kind):
    if kind == 'open_mixed':
        return (np.array([[0, 0, .1], [1, 0, -.1], [2, 0, .2],
                          [0, 1, .3], [1, 1, -.2], [2, 1, .1], [1.5, 1.8, .4]]),
                [[0, 1, 4, 3], [1, 2, 5, 4], [4, 5, 6]])
    return (np.array([[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
                      [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]], float),
            [[0, 3, 2, 1], [0, 1, 5, 4], [1, 2, 6, 5],
             [2, 3, 7, 6], [3, 0, 4, 7], [4, 5, 6], [4, 6, 7]])


@pytest.mark.parametrize('kind', ['open_mixed', 'closed_mixed'])
@pytest.mark.parametrize('size,proportions,angles', [
    (.123, [1., .72, 1.31], [0, 0, 0]),
    (.19, [1.4, .9, .77], [23, -31, 17]),
])
@pytest.mark.parametrize('levels', [1, 2])
def test_operator_matches_surface_for_changed_shapes_and_rigid_frames(kind, size, proportions, angles, levels):
    raw, polygons = _mesh(kind)
    vertices = raw * np.asarray(proportions) * size
    source = vertices.copy()
    changed = vertices.copy()
    changed[:, 2] += size * .17 * np.sin(raw[:, 0] * .7 + raw[:, 1])
    changed[1] += size * np.array([.08, -.12, .19])
    rotation = Rotation.from_euler('xyz', angles, degrees=True).as_matrix()
    translation = np.array([.21, -.34, .11])
    operator, refined_polygons = catmull_clark_operator(polygons, len(vertices), levels=levels)
    _assert_affine_weights(operator)
    for positions in (vertices, changed, changed @ rotation.T + translation):
        expected, _, expected_polygons, _ = catmull_clark_surface(positions, polygons, levels=levels)
        np.testing.assert_allclose(operator @ positions, expected, rtol=0, atol=2e-14)
        assert all(np.array_equal(a, b) for a, b in zip(refined_polygons, expected_polygons))
        assert len(refined_polygons) == len(expected_polygons)
    assert np.max(abs(operator @ changed - operator @ vertices)) > size * .001
    np.testing.assert_allclose(operator @ (changed @ rotation.T + translation),
                               (operator @ changed) @ rotation.T + translation, rtol=0, atol=2e-14)
    assert np.array_equal(vertices, source)


def test_boundary_rows_have_independently_known_cubic_weights_and_keep_isolated_ids():
    polygons = [[0, 1, 2, 3]]
    operator, refined = catmull_clark_operator(polygons, 5, levels=1)
    _assert_affine_weights(operator)
    expected = np.zeros((10, 5))
    for i in range(4):
        expected[i, i] = .75
        expected[i, (i - 1) % 4] = .125
        expected[i, (i + 1) % 4] = .125
    expected[4, 4] = 1.
    for row, endpoints in zip(range(5, 9), [(0, 1), (0, 3), (1, 2), (2, 3)]):
        expected[row, list(endpoints)] = .5
    expected[9, :4] = .25
    np.testing.assert_array_equal(operator.toarray(), expected)
    assert np.array_equal(refined[0], [0, 5, 9, 6])
    second, _ = catmull_clark_operator(refined, operator.shape[0], levels=1)
    direct, _ = catmull_clark_operator(polygons, 5, levels=2)
    np.testing.assert_allclose((second @ operator - direct).toarray(), 0., rtol=0, atol=2e-14)
    np.testing.assert_array_equal(direct.getrow(4).toarray(), np.eye(5)[4:5])


def test_zero_levels_is_identity_without_reordering_or_mutating_the_cage():
    polygons = [np.array([2, 0, 1]), np.array([2, 1, 3, 4])]
    original = [face.copy() for face in polygons]
    operator, output = catmull_clark_operator(polygons, 6, levels=0)
    _assert_affine_weights(operator)
    np.testing.assert_array_equal(operator.toarray(), np.eye(6))
    assert all(np.array_equal(a, b) for a, b in zip(output, original))
    output[0][0] = 5
    assert all(np.array_equal(a, b) for a, b in zip(polygons, original))


def _socket_partitioned_polygons(anatomy):
    # The production helper splits authored quads only where socket ownership
    # differs across their two triangles. Test that exact production topology.
    membership = {tuple(sorted(face)): i + 1 for i, region in enumerate(anatomy['eye_regions'])
                  for face in region['faces']}
    output = []
    for polygon in anatomy['polygons']:
        triangles = [[polygon[0], polygon[i], polygon[i + 1]] for i in range(1, len(polygon) - 1)]
        labels = [membership.get(tuple(sorted(face)), 0) for face in triangles]
        output.extend([polygon] if len(set(labels)) == 1 else triangles)
    return output


@pytest.mark.parametrize('height,proportions,angles', [
    (.123, [1.08, .91, 1.], [0, 0, 0]),
    (.19, [.87, 1.16, 1.03], [23, -31, 17]),
])
def test_operator_binds_actual_complete_anatomy_and_all_source_changing_landmarks(height, proportions, angles):
    anatomy = load_anatomy(face_height_m=height)
    canonical = anatomy['vertices']
    fitted = canonical * np.asarray(proportions)
    fitted[:, 0] += .009 * height * np.sin(canonical[:, 2] / height * 3)
    fitted[:, 1] += .006 * height * np.cos(canonical[:, 0] / height * 5)
    rotation = Rotation.from_euler('xyz', angles, degrees=True).as_matrix()
    fitted = fitted @ rotation.T + np.array([.21, -.34, .11])
    polygons = _socket_partitioned_polygons(anatomy)
    operator, _ = catmull_clark_operator(polygons, len(canonical), levels=2)
    refined, expected, _ = subdivide_fitted_anatomy(anatomy, fitted, levels=2)
    _assert_affine_weights(operator)
    assert operator.shape == (len(expected), len(canonical))
    np.testing.assert_allclose(operator @ canonical, refined['vertices'], rtol=0, atol=2e-14)
    np.testing.assert_allclose(operator @ fitted, expected, rtol=0, atol=2e-14)
    anchors = anatomy['landmark_vertices']
    assert np.array_equal(anchors, refined['landmark_vertices'])
    np.testing.assert_allclose(operator[anchors] @ fitted, expected[anchors], rtol=0, atol=2e-14)
    assert np.max(np.linalg.norm(expected[anchors] - fitted[anchors], axis=1)) > height * .001
    # A localized change of this input must propagate through the same sparse
    # rows, without rebuilding an identity-specific operator or hiding a point.
    changed = fitted.copy()
    changed[anchors[1]] += height * np.array([.01, -.015, .02])
    _, delivered, _ = subdivide_fitted_anatomy(anatomy, changed, levels=2)
    np.testing.assert_allclose(operator @ changed, delivered, rtol=0, atol=2e-14)
    assert np.any(np.linalg.norm(delivered[anchors] - expected[anchors], axis=1) > height * .00001)


@pytest.mark.parametrize('polygons,count,message', [
    ([[0, 1, 2], [1, 0, 3], [0, 1, 4]], 5, 'manifold'),
    ([[0, 1, 2], [0, 3, 4]], 5, 'branched boundary'),
    ([[0, 1, 3]], 3, 'outside'),
    ([[0, 1, 1]], 3, 'distinct corners'),
])
def test_invalid_surface_cannot_produce_a_plausible_operator(polygons, count, message):
    with pytest.raises(ValueError, match=message):
        catmull_clark_operator(polygons, count, levels=1)


@pytest.mark.parametrize('size,angles', [(.08, [0, 0, 0]), (.19, [23, -31, 17])])
def test_weighted_landmark_fit_targets_the_actual_subdivided_surface(size, angles):
    raw, polygons = _mesh('closed_mixed')
    rotation = Rotation.from_euler('xyz', angles, degrees=True).as_matrix()
    shift = np.array([.21, -.34, .11])
    cage = raw * size @ rotation.T + shift
    desired = raw * size * np.array([1.04, .97, 1.08])
    desired[0] += size * np.array([.012, -.008, .006])
    desired = desired @ rotation.T + shift + np.array([.006, -.004, .003])
    operator, _ = catmull_clark_operator(polygons, len(cage), levels=2)
    _, faces, _, _ = catmull_clark_surface(cage, polygons, levels=0)
    observations = operator[:len(cage)] @ desired
    views = []
    for name, position in [('front', [0, -2, 0]), ('profile', [2, 0, 0])]:
        camera = camera_model({'projection': 'orthographic', 'width': 640, 'height': 480,
                               'fx': 700., 'fy': 700.,
                               'position': (np.asarray(position) @ rotation.T + shift).tolist(),
                               'target': shift.tolist(), 'up': (np.array([0, 0, 1.]) @ rotation.T).tolist()})
        pixels, _ = project_points(observations, camera)
        landmarks = []
        for i, xy in enumerate(pixels):
            support = operator.getrow(i)
            # The legacy vertex ID is intentionally also present. The support
            # row must take precedence because the delivered vertex has moved.
            landmarks.append({'vertex': i, 'support_vertices': support.indices.tolist(),
                              'support_weights': support.data.tolist(), 'xy': xy.tolist()})
        views.append({'id': name, 'role': 'fit', 'camera': camera, 'landmarks': landmarks})
    original_pixels = [[point['xy'][:] for point in view['landmarks']] for view in views]
    result = fit_mesh_multiview(cage, faces, views, iterations=8, rigidity=.0001, prior_weight=.000001,
                               robust_px=1000., max_step_m=.05, preserve_reference_orientation=True,
                               prevent_self_intersection=True)
    refined, _, _, _ = catmull_clark_surface(result['vertices'], polygons, levels=2)
    for view, unchanged in zip(views, original_pixels):
        expected = np.asarray(unchanged)
        projected, _ = project_points(refined[:len(cage)], view['camera'])
        assert np.sqrt(np.mean(np.sum((projected - expected) ** 2, axis=1))) < .001
        assert [point['xy'] for point in view['landmarks']] == unchanged
        raw_projection, _ = project_points(result['vertices'], view['camera'])
        assert np.sqrt(np.mean(np.sum((raw_projection - expected) ** 2, axis=1))) > 1.
    np.testing.assert_allclose(result['vertices'], desired, rtol=0, atol=1e-6)


@pytest.mark.parametrize('support,weights', [
    ([0, 1], [.4, .7]),
    ([0, 1], [-.1, 1.1]),
    ([0, .5], [.5, .5]),
    ([0, 1], [.5]),
])
def test_invalid_weighted_landmarks_are_rejected(support, weights):
    raw, polygons = _mesh('closed_mixed')
    _, faces, _, _ = catmull_clark_surface(raw, polygons, levels=0)
    camera = camera_model({'projection': 'orthographic', 'width': 64, 'height': 64,
                           'fx': 10., 'fy': 10., 'position': [0, -5, 0], 'target': [0, 0, 0]})
    view = {'id': 'front', 'camera': camera, 'landmarks': [
        {'support_vertices': support, 'support_weights': weights, 'xy': [32, 32]}]}
    with pytest.raises(ValueError):
        fit_mesh_multiview(raw, faces, [view], iterations=1)
