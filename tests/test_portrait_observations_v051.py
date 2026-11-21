"""Pixel/gauge regressions only, not acceptance of a reconstructed portrait."""
import copy
import hashlib
import json
from pathlib import Path
import pickle

import numpy as np
from PIL import Image
import pytest

from imaginery.portrait_observations import prepare_appearance_observations
from imaginery.reconstruction import camera_model, project_points
from imaginery.reconstruction_appearance import (
    _bilinear, appearance_context, fuse_samples, fused_projective_texture,
    semantic_observation_confidence,
)


def observation(root, name, original_size, working_size, *, projection='orthographic', rms=.25, rgb=None):
    width, height = original_size
    if rgb is None:
        y, x = np.indices((height, width))
        rgb = np.stack([(17 * x + 3 * y) % 256, (5 * x + 13 * y) % 256, (x + y) % 256], axis=2).astype(np.uint8)
    path = root / (name + '.png')
    Image.fromarray(rgb).save(path)
    working = np.asarray(Image.fromarray(rgb).resize(working_size, Image.Resampling.LANCZOS)).copy()
    w, h = working_size
    camera = camera_model({'projection': projection, 'width': w, 'height': h,
        'fx': 30.7, 'fy': 29.3, 'cx': (w - 1) / 2 + .17, 'cy': (h - 1) / 2 - .23,
        'world_to_camera': np.eye(4).tolist(), 'near_m': .001,
        'distortion_coefficients': [.02, -.004, .001, -.002, .0003] if projection == 'perspective' else [0.] * 5,
        'calibration': 'test_measured_camera', 'scale_status': 'metric_fixture'})
    view = {'id': name, 'role': 'fit', 'camera': camera, 'mask': np.ones((h, w), bool),
            'original_image': {'path': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()},
            'original_size': list(original_size),
            'landmarks': [{'vertex': 0, 'xy': [1.25, 2.75], 'weight': .8}],
            'quality_criteria': {'max_landmark_rms_px': 5., 'min_silhouette_iou': .85},
            'semantic_labels': {'path': 'working-semantic.npy'}, 'image': {'path': 'working.png'}}
    if rms is not None:
        view['camera_estimation_after'] = {'rms_px': rms, 'measured': 'test calibration residual'}
    return view, working, np.full((h, w), 3, np.uint8), rgb


@pytest.mark.parametrize('projection', ['orthographic', 'perspective'])
@pytest.mark.parametrize('original_size,working_size,cap,expected_size', [
    ((31, 19), (11, 7), 2048, (31, 19)),
    ((101, 57), (32, 18), 64, (64, 36)),
    ((1672, 941), (640, 360), 2048, (1672, 941)),
])
def test_projected_coordinates_follow_actual_pixel_centres_without_changing_world_gauge(
        tmp_path, projection, original_size, working_size, cap, expected_size):
    view, working, labels, original = observation(tmp_path, 'camera', original_size, working_size, projection=projection)
    result = prepare_appearance_observations([view], [working], [labels], root=tmp_path, max_dimension=cap)
    camera = result['views'][0]['camera']
    assert (camera['width'], camera['height']) == expected_size
    points = np.array([[-.13, -.21, 1.6], [.17, .08, 2.3], [.01, .19, 3.1]])
    before, old_depth = project_points(points, view['camera'])
    after, new_depth = project_points(points, camera)
    scale = np.array(expected_size) / working_size
    np.testing.assert_allclose(after, (before + .5) * scale - .5, atol=1e-12)
    np.testing.assert_array_equal(old_depth, new_depth)
    for key in ('world_to_camera', 'distortion_coefficients', 'projection', 'near_m', 'scale_status', 'calibration'):
        assert camera[key] == view['camera'][key]
    mapping = np.asarray(result['pixel_maps'][0]['working_to_appearance'])
    inverse = np.asarray(result['pixel_maps'][0]['appearance_to_working'])
    np.testing.assert_allclose(mapping @ inverse, np.eye(3), atol=1e-12)
    np.testing.assert_allclose(np.column_stack([before, np.ones(len(points))]) @ mapping.T,
                               np.column_stack([after, np.ones(len(points))]), atol=1e-12)
    record = result['receipt']['views'][0]
    assert record['original_size'] == list(original_size)
    assert record['working_size'] == list(working_size)
    assert record['appearance_size'] == list(expected_size)
    assert record['original_image']['sha256'] == hashlib.sha256((tmp_path/'camera.png').read_bytes()).hexdigest()
    assert all(new <= old for new, old in zip(expected_size, original_size))
    if expected_size == original_size:
        np.testing.assert_array_equal(result['images'][0], original)


def test_working_fit_inputs_and_landmarks_are_unchanged_and_share_no_mutable_output_arrays(tmp_path):
    view, working, labels, _ = observation(tmp_path, 'immutable', (39, 25), (13, 8))
    view['camera_estimation'] = {'rms_px': 4., 'camera': copy.deepcopy(view['camera'])}
    inputs = ([view], [working], [labels])
    frozen = pickle.dumps(inputs, protocol=5)
    result = prepare_appearance_observations(*inputs, root=tmp_path)
    assert pickle.dumps(inputs, protocol=5) == frozen
    for key in ('landmarks', 'quality_criteria', 'semantic_labels', 'image'):
        assert key not in result['views'][0]
    result['views'][0]['camera']['world_to_camera'][0][0] = 99.
    result['views'][0]['mask'][:] = False
    result['images'][0][:] = 0
    result['categories'][0][:] = 0
    assert pickle.dumps(inputs, protocol=5) == frozen
    json.dumps(result['receipt'], allow_nan=False)


@pytest.mark.parametrize('working_size,original_size,columns,rows', [
    ((5, 3), (9, 7), [0, 0, 1, 1, 2, 3, 3, 4, 4], [0, 0, 1, 1, 1, 2, 2]),
    ((2, 2), (3, 3), [0, 1, 1], [0, 1, 1]),
])
def test_odd_dimension_masks_and_categories_use_the_same_nearest_pixel_mapping(
        tmp_path, working_size, original_size, columns, rows):
    view, working, _, _ = observation(tmp_path, 'labels', original_size, working_size)
    width, height = working_size
    labels = np.arange(width * height, dtype=np.uint16).reshape(height, width)
    view['mask'] = labels % 2 == 0
    result = prepare_appearance_observations([view], [working], [labels], root=tmp_path)
    expected = labels[np.ix_(rows, columns)]
    np.testing.assert_array_equal(result['categories'][0], expected)
    np.testing.assert_array_equal(result['views'][0]['mask'], expected % 2 == 0)
    assert result['categories'][0].dtype == labels.dtype


def test_heldout_pixels_paths_and_residuals_are_not_read_or_used(tmp_path):
    view, working, labels, _ = observation(tmp_path, 'training', (41, 27), (13, 9), rms=.3)
    heldout = {'id': 'reserved_evaluation', 'role': 'heldout', 'original_image': str(tmp_path/'must-not-be-read.png'),
               'camera': {'width': 99999, 'height': 99999}, 'camera_estimation_after': {'rms_px': 1e9}}
    alone = prepare_appearance_observations([view], [working], [labels], root=tmp_path)
    with_heldout = prepare_appearance_observations([heldout, view], [None, working], [None, labels], root=tmp_path)
    assert with_heldout['source_indices'] == [1]
    assert with_heldout['receipt']['shared_working_uncertainty_prior_px'] == .3
    assert with_heldout['receipt']['excluded_views'] == [{'source_index': 0, 'view_id': 'reserved_evaluation',
                                                        'reason': 'heldout_not_read_or_used'}]
    np.testing.assert_array_equal(with_heldout['images'][0], alone['images'][0])
    np.testing.assert_array_equal(with_heldout['categories'][0], alone['categories'][0])
    assert with_heldout['views'][0]['camera'] == alone['views'][0]['camera']
    assert with_heldout['views'][0]['appearance_observation'] == alone['views'][0]['appearance_observation']
    with pytest.raises(ValueError, match='training observation'):
        prepare_appearance_observations([heldout], [None], [None], root=tmp_path)


def test_registration_residual_and_prior_share_appearance_gauge_without_reordering_quality(tmp_path):
    source = [observation(tmp_path, 'measured', (40, 24), (10, 6), rms=2.),
              observation(tmp_path, 'prior', (60, 54), (10, 9), rms=None),
              observation(tmp_path, 'precise', (80, 48), (10, 6), rms=.5)]
    result = prepare_appearance_observations([row[0] for row in source], [row[1] for row in source],
                                            [row[2] for row in source], root=tmp_path)
    assert result['receipt']['shared_working_uncertainty_prior_px'] == 2.
    measured, prior, precise = result['views']
    assert measured['camera_estimation_after']['rms_px'] == 8.
    assert 'camera_estimation_after' not in prior and 'camera_estimation' not in prior
    assert prior['appearance_observation']['unregistered_uncertainty_prior_px'] == 12.
    assert precise['camera_estimation_after']['rms_px'] == 4.
    observations = [semantic_observation_confidence(view, labels, unregistered_prior_px=8.)
                    for view, labels in zip(result['views'], result['categories'])]
    np.testing.assert_allclose([row[1] for row in observations], [1 / 5, 1 / 5, 1 / 1.25])
    assert observations[1][2]['registration_rms_px'] is None
    assert observations[1][2]['unregistered_uncertainty_prior_px'] == 12.
    assert observations[2][1] > observations[0][1]


def test_unequal_axis_resize_retains_rms_bounds_without_claiming_new_measurements(tmp_path):
    view, working, labels, _ = observation(tmp_path, 'anisotropic', (31, 19), (11, 7), rms=2.)
    result = prepare_appearance_observations([view], [working], [labels], root=tmp_path)
    observation_record = result['views'][0]['appearance_observation']
    expected = [2 * min(31 / 11, 19 / 7), 2 * max(31 / 11, 19 / 7)]
    assert observation_record['working_registration_rms_px'] == 2.
    np.testing.assert_allclose(observation_record['registration_rms_bounds_px'], expected)
    assert observation_record['registration_basis'] == 'measured_working_rms_rescaled_upper_bound'
    assert result['views'][0]['camera_estimation_after']['rms_px'] == expected[1]
    assert view['camera_estimation_after']['rms_px'] == 2.


def test_native_source_detail_reaches_the_actual_sampler_and_baked_texture(tmp_path):
    width, height = 128, 96
    stripes = np.broadcast_to((np.arange(width) % 2 * 255).astype(np.uint8)[None, :, None], (height, width, 3)).copy()
    view, working, labels, _ = observation(tmp_path, 'fine_detail', (width, height), (32, 24), rms=0., rgb=stripes)
    prepared = prepare_appearance_observations([view], [working], [labels], root=tmp_path)
    vertices = np.array([[-.6, -.4, 2.], [-.6, .4, 2.], [.6, .4, 2.], [.6, -.4, 2.]])
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    parts = {'surface': {'vertices': vertices, 'faces': faces}}
    context = appearance_context(parts, prepared['views'], prepared['images'], prepared['categories'])
    old_context = appearance_context(parts, [view], [working], [labels])
    camera = prepared['views'][0]['camera']
    pixels = np.array([[60., 48.], [61., 48.]])
    points = np.column_stack([(pixels[:, 0] - camera['cx']) / camera['fx'],
                              (pixels[:, 1] - camera['cy']) / camera['fy'], np.full(2, 2.)])
    normals = np.tile([0., 0., -1.], (2, 1))
    color, present = fuse_samples(points, normals, context, (3,), (128, 128, 128))
    blurred, _ = fuse_samples(points, normals, old_context, (3,), (128, 128, 128))
    assert present.all()
    np.testing.assert_allclose(color, [[0., 0., 0.], [255., 255., 255.]], atol=1e-8)
    assert np.max(np.abs(blurred[0] - blurred[1])) < 3
    baked = fused_projective_texture(vertices, faces, prepared['views'], prepared['images'], tmp_path, 'native_detail',
        context=context, allowed_labels=(3,), default_color=(128, 128, 128))
    old_baked = fused_projective_texture(vertices, faces, [view], [working], tmp_path, 'working_detail',
        context=old_context, allowed_labels=(3,), default_color=(128, 128, 128))
    barycentric = np.array([[a, b, 1 - a - b] for a in np.linspace(.1, .7, 13)
                            for b in np.linspace(.1, .7 - a, 11) if 1 - a - b > .1])
    sampled = []
    for atlas_data in (baked, old_baked):
        with Image.open(tmp_path / atlas_data['texture']['path']) as image:
            atlas = np.asarray(image)
        uv = barycentric @ atlas_data['uv'][atlas_data['faces'][0]]
        sampled.append(_bilinear(atlas, uv * [atlas.shape[1], atlas.shape[0]] - .5))
    assert np.std(sampled[0][:, 0]) > 15
    assert np.std(sampled[1][:, 0]) < 3


def test_changed_original_bytes_cannot_replace_the_observed_source_under_its_old_hash(tmp_path):
    view, working, labels, _ = observation(tmp_path, 'retained', (31, 19), (11, 7))
    Image.fromarray(np.full((19, 31, 3), 77, np.uint8)).save(tmp_path/'retained.png')
    with pytest.raises(ValueError, match='bytes changed'):
        prepare_appearance_observations([view], [working], [labels], root=tmp_path)


def test_camera_grid_mismatch_cannot_silently_reproject_the_original_pixels(tmp_path):
    view, working, labels, _ = observation(tmp_path, 'mismatch', (31, 19), (11, 7))
    view['camera']['width'] += 1
    with pytest.raises(ValueError, match='camera dimensions'):
        prepare_appearance_observations([view], [working], [labels], root=tmp_path)
