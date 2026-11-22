"""Canonical periocular correspondence, independent of any subject photograph."""
import json

import numpy as np
import pytest
from scipy.spatial import Delaunay

from imaginery.reconstruction import camera_model, project_points
from imaginery.reconstruction_portrait import (
    _anatomical_eye_correspondence, _anatomical_subdivision_polygons,
    load_anatomy, portrait_package,
)
from imaginery.reconstruction_surface import catmull_clark_operator


def _template_correspondence(anatomy):
    package, _ = portrait_package()
    mapping = json.loads((package / 'face_map.json').read_text())
    original = np.searchsorted(anatomy['template_vertex_indices'], mapping['vertex'])
    assert np.array_equal(anatomy['template_vertex_indices'][original], mapping['vertex'])
    return original, np.asarray(mapping['reference']).reshape(-1, 3)


@pytest.mark.parametrize('face_height', [.09, .14605, .22])
def test_periocular_controls_keep_distinct_surface_support_and_aperture_order(face_height):
    anatomy = load_anatomy(face_height_m=face_height)
    vertices = anatomy['vertices']; anchors = anatomy['landmark_vertices']
    original, reference = _template_correspondence(anatomy)
    polygons, _ = _anatomical_subdivision_polygons(anatomy)
    operator, _ = catmull_clark_operator(polygons, len(vertices), levels=2)
    owners = {}
    for index, anchor in enumerate(anchors):
        support = operator.getrow(anchor)
        key = (tuple(support.indices), support.data.tobytes())
        owners.setdefault(key, []).append(index)

    for region in anatomy['eye_regions']:
        contour = region['contour_landmarks']
        affected = np.union1d(contour, np.flatnonzero(np.isin(
            original, np.union1d(region['interior_vertices'], region['rim']))))
        noncontour = np.setdiff1d(affected, contour)
        assert np.isin(anchors[contour], region['rim']).all()
        assert not np.isin(anchors, region['interior_vertices']).any()
        for index in affected:
            support = operator.getrow(anchors[index])
            assert owners[(tuple(support.indices), support.data.tobytes())] == [index]

        # Canonical observations outside the eye opening must remain outside
        # its projected aperture. This catches old brow controls left on a
        # lower eyelid after the contour alone was rebound.
        source_aperture = Delaunay(reference[contour, :2])
        outer_controls = noncontour[source_aperture.find_simplex(reference[noncontour, :2]) < 0]
        assert len(outer_controls) > 0
        actual_aperture = Delaunay(vertices[region['rim']][:, [0, 2]])
        assert (actual_aperture.find_simplex(vertices[anchors[outer_controls]][:, [0, 2]]) < 0).all()

    # These semantic pairs are vertically ordered in the canonical face map.
    # Previously each pair shared one support despite distinct observed pixels.
    camera = camera_model({'projection': 'orthographic', 'width': 640, 'height': 480,
                           'position': [0, -1, 0], 'target': [0, 0, 0],
                           'fx': 1500, 'fy': 1500, 'cx': 320, 'cy': 240})
    projected, _ = project_points(operator @ vertices, camera)
    for upper, lower in [(27, 153), (257, 380), (224, 159), (444, 386)]:
        assert reference[upper, 1] > reference[lower, 1]
        assert projected[anchors[upper], 1] < projected[anchors[lower], 1]


def test_periocular_rebinding_preserves_the_complete_input_geometry_and_other_controls():
    anatomy = load_anatomy()
    original, reference = _template_correspondence(anatomy)
    vertices = anatomy['vertices'].copy(); faces = anatomy['faces'].copy()
    anchors = original.copy(); centres = anatomy['eye_centres'].copy()
    rebound, regions, receipt = _anatomical_eye_correspondence(
        vertices, faces, anchors, reference, centres, anatomy['face_height_m'])
    assert np.array_equal(vertices, anatomy['vertices'])
    assert np.array_equal(faces, anatomy['faces'])
    assert np.array_equal(anchors, original)
    assert np.array_equal(centres, anatomy['eye_centres'])
    assert np.array_equal(rebound, anatomy['landmark_vertices'])
    assert receipt['subject_images_used'] is False
    assert receipt['socket_interior_landmarks'] == 0
    affected = np.unique(np.concatenate([
        np.union1d(region['contour_landmarks'], np.flatnonzero(np.isin(
            original, np.union1d(region['interior_vertices'], region['rim']))))
        for region in regions
    ]))
    untouched = np.setdiff1d(np.arange(len(anchors)), affected)
    assert np.array_equal(rebound[untouched], original[untouched])
