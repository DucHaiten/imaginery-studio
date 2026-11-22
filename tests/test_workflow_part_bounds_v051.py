"""Automatic native observation framing honors active multipart geometry."""
import math

import numpy as np
import pytest

from imaginery.store import empty_project
from imaginery.workflow import standard_asset_views


def entity(identity, **patch):
    return {'id': identity, 'kind': 'mesh', 'position': [0, 0, 0],
            'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'parent': None,
            'visible': True, 'params': {}, 'geometry': {}, **patch}


def test_part_bounds_frame_actual_parented_scaled_rotated_asset():
    source = empty_project()
    source['entities'] = [
        entity('parent', position=[4, -2, 1], rotation=[0, 0, 90],
               scale=[2, 1, 3], geometry={'bounds': [[1, 0, 0], [1, 0, 0]]}),
        entity('portrait', parent='parent', position=[1, 0, 0], scale=[.5, 2, 1],
               geometry={'render_parts': True, 'parts': [
                   {'id': 'body', 'path': 'body.ply',
                    'bounds': [[-.2, -.1, -.1], [.2, .1, .2]]},
                   {'id': 'hair', 'path': 'hair.ply',
                    'bounds': {'min': [-.1, .3, .2], 'max': [.1, .5, .5]}}]})]
    views = standard_asset_views(source)
    # Independent world extents: x=[3,4.2], y=[-.2,.2], z=[.7,2.5].
    expected_center = np.array([3.6, 0, 1.6])
    expected_distance = np.linalg.norm([1.2, .4, 1.8]) / (2 * math.sin(math.radians(20)))
    assert len(views) == 7
    for view in views:
        camera = view['camera']
        np.testing.assert_allclose(camera['target'], expected_center, atol=1e-12)
        assert np.linalg.norm(np.asarray(camera['position']) - expected_center) == pytest.approx(expected_distance)


@pytest.mark.parametrize('aggregate,render_parts,center,extent', [
    ([[2, 3, 4], [4, 5, 6]], True, [3, 4, 5], [2, 2, 2]),
    (None, False, [0, 0, 0], [1, 1, 1]),
])
def test_explicit_bounds_and_inactive_parts_preserve_existing_framing(aggregate, render_parts, center, extent):
    source = empty_project()
    geometry = {'render_parts': render_parts, 'parts': [
        {'id': 'inactive_or_overridden', 'path': 'other.ply',
         'bounds': [[100, 100, 100], [200, 200, 200]]}]}
    if aggregate is not None:
        geometry['bounds'] = aggregate
    source['entities'] = [entity('asset', geometry=geometry)]
    camera = standard_asset_views(source)[0]['camera']
    np.testing.assert_allclose(camera['target'], center)
    expected_distance = np.linalg.norm(extent) / (2 * math.sin(math.radians(20)))
    assert np.linalg.norm(np.asarray(camera['position']) - center) == pytest.approx(expected_distance)


def test_nonfinite_declared_part_bounds_are_not_treated_as_missing():
    source = empty_project()
    source['entities'] = [entity('asset', geometry={'parts': [
        {'id': 'broken', 'path': 'broken.ply', 'bounds': [[0, 0, 0], [1, float('nan'), 1]]}]})]
    with pytest.raises(ValueError, match='Invalid geometry bounds'):
        standard_asset_views(source)
