"""Actual lid geometry, wire precision and independently detected crossings."""
import copy

import numpy as np
import pytest

from imaginery.ocular_geometry import (
    _source_collar, build_lid_sleeves, measure_lid_self_intersections, measure_lid_sleeves,
)


def ellipse_source(height=0.):
    radius = .0115
    centre = np.array([0., 0., height])
    upper_angle = np.linspace(np.pi, 0., 17)
    lower_angle = np.linspace(np.pi, 2 * np.pi, 17)
    def points(angle):
        return centre + np.column_stack((1.3 * radius * np.cos(angle),
            np.full(len(angle), -1.4 * radius), .45 * radius * np.sin(angle)))
    upper, lower = points(upper_angle), points(lower_angle)
    vertices = np.vstack((upper, lower[1:-1]))
    upper_ids = np.arange(17)
    lower_ids = np.r_[0, np.arange(17, 32), 16]
    upper_support = np.zeros(len(vertices)); upper_support[upper_ids] = 1.
    lower_support = np.zeros(len(vertices)); lower_support[lower_ids] = 1.
    vertices = vertices.astype(np.float32).astype(float)
    uv = np.column_stack((vertices[:, 0] / radius, (vertices[:, 2] - height) / radius))
    eye = {'id': 'test', 'centre_m': centre, 'radius_m': radius,
        'frame': {'right': np.array([1., 0., 0.]), 'up': np.array([0., 0., 1.]),
                  'forward': np.array([0., -1., 0.])},
        'upper_rim': upper_ids, 'lower_rim': lower_ids,
        'rim_vertices': np.r_[upper_ids, lower_ids[-2:0:-1]],
        'upper_support': upper_support, 'lower_support': lower_support}
    return {'vertices': vertices, 'uv': uv}, eye


@pytest.fixture(scope='module')
def lids():
    source, eye = ellipse_source()
    return source, eye, build_lid_sleeves(source, eye)


def test_actual_lids_close_share_one_seam_and_keep_exact_source_edge_attachment(lids):
    source, eye, result = lids
    assert result['report']['passed'], result['report']
    assert result['report']['closed_inner_edge_max_gap_m'] <= .0000000001
    assert result['report']['open_inner_edge_max_gap_m'] > .005
    assert result['report']['geometry_measurement']['complete_linear_interval_clearance_lower_bound_m'] > 0
    assert result['report']['self_intersection_measurement']['maximum_nonadjacent_crossings'] == 0
    for part in result['parts'].values():
        indices = part['outer_vertices']
        assert np.array_equal(part['targets'][:, indices], np.zeros_like(part['targets'][:, indices]))
        ancestry = part['ancestry']; edges = ancestry['source_edge'][indices]; fraction = ancestry['source_t'][indices]
        expected = ((1 - fraction[:, None]) * source['vertices'][edges[:, 0]] +
                    fraction[:, None] * source['vertices'][edges[:, 1]])
        assert np.array_equal(part['vertices'][indices], expected)
        for row in result['report']['geometry_measurement']['parts'].values():
            assert row['complete_linear_interval_oriented_area_lower_bound_m2'] > 0
            assert row['float32_zero_area_triangles'] == 0


def test_intermediate_target_that_penetrates_globe_is_detected(lids):
    _, eye, original = lids
    parts = copy.deepcopy(original['parts'])
    part = parts['upper']; vertex = part['inner_vertices'][len(part['inner_vertices']) // 2]
    old = part['vertices'][vertex] + part['targets'][7, vertex]
    corrupted = eye['centre_m'] + (old - eye['centre_m']) * .8
    part['targets'][7, vertex] = corrupted - part['vertices'][vertex]
    measured = measure_lid_sleeves(parts, eye['centre_m'], eye['radius_m'])
    assert measured['passed'] is False
    assert measured['minimum_triangle_clearance_m'] < 0


def test_near_equal_arc_parameters_stay_nondegenerate_at_float32_head_height():
    source, eye = ellipse_source(1.05)
    result = build_lid_sleeves(source, eye)
    assert result['report']['passed'], result['report']
    assert result['report']['float32_parameter_coalescing_tolerance'] > .000001
    for part in result['parts'].values():
        base = part['vertices']; targets = np.concatenate((np.zeros_like(base)[None], part['targets']))
        for first, second in zip(targets[:-1], targets[1:]):
            for fraction in (0., .19, .5, .83, 1.):
                values = np.asarray(base + (1 - fraction) * first + fraction * second, dtype=np.float32).astype(float)
                triangles = values[part['faces']]
                assert np.all(np.linalg.norm(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]), axis=1) > 0)


@pytest.mark.parametrize('second', [
    np.array([[0., -.008, -.01], [0., .005, .01], [0., .008, -.01]]),
    np.array([[-.004, -.004, 0.], [.004, -.004, 0.], [0., .004, 0.]]),
])
def test_nonadjacent_crossing_or_coplanar_overlap_is_independently_detected(second):
    first = np.array([[-.01, -.01, 0.], [.01, -.01, 0.], [0., .01, 0.]])
    vertices = np.vstack((first, second))
    measured = measure_lid_self_intersections({'test': {'vertices': vertices,
        'faces': np.array([[0, 1, 2], [3, 4, 5]]), 'targets': np.zeros((2, 6, 3))}})
    assert measured['passed'] is False
    assert measured['maximum_nonadjacent_crossings'] == 1


def test_source_collar_is_original_triangle_geometry_with_barycentric_cut_corners():
    source, eye = ellipse_source()
    rim = eye['rim_vertices']
    centre_vertex = np.array([[0., -.0161, 0.]])
    source['vertices'] = np.vstack((source['vertices'], centre_vertex))
    source['faces'] = np.asarray([[int(a), int(b), len(source['vertices']) - 1]
                                 for a, b in zip(rim, np.roll(rim, -1))])
    eye['socket_face_indices'] = np.arange(len(source['faces']))
    collar = _source_collar(source, eye, .00025)
    represented = np.einsum('ni,nij->nj', collar['source_weights'], source['vertices'][collar['source_indices']])
    assert np.allclose(represented, collar['vertices'], rtol=0, atol=.000000000000001)
    assert np.array_equal(collar['vertices'][:len(source['vertices'])], source['vertices'])
    assert set(rim) <= set(collar['faces'].ravel())
    assert len(collar['inner_rim']) >= 8
    assert np.all(collar['source_weights'] >= 0)
    assert np.allclose(collar['source_weights'].sum(1), 1., rtol=0, atol=.000000000000001)
