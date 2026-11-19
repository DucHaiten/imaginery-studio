"""Numerical quality/correspondence checks of the real CPU R2 operators."""
import json
import os
from pathlib import Path
import platform
import numpy as np
import pytest

from imaginery.temporal import TemporalReconstructor, VERSION


def native_filter_or_skip():
    from imaginery import r2_filter
    if platform.machine().lower() not in ('x86_64', 'amd64') or platform.system() not in ('Windows', 'Linux'):
        pytest.skip('Optional native CPU filter has no binary for this platform')
    name = '_r2_filter_windows.dll' if os.name == 'nt' else '_r2_filter_linux.so'
    library = Path(r2_filter.__file__).with_name(name)
    if not library.exists() and not library.with_suffix('.json').exists():
        pytest.skip('Optional native CPU filter has not been built')
    details = r2_filter.availability()
    assert details['available'], details
    return r2_filter


def plane(height=28, width=40):
    y, x = np.mgrid[:height, :width].astype(np.float32)
    position = np.stack((x * .01, y * .01, np.zeros_like(x)), axis=2)
    normal = np.zeros_like(position); normal[..., 2] = 1
    return {
        'world_position': position, 'normal': normal, 'prev_normal': normal.copy(),
        'depth': np.full((height, width), 2, np.float32),
        'prev_depth': np.full((height, width), 2, np.float32),
        'object_id': np.ones((height, width), np.int64),
        'material_id': np.ones((height, width), np.int64),
        'albedo': np.full((height, width, 3), .6, np.float32),
        'prev_uv': np.stack((x + .5, y + .5), axis=2),
        'motion_valid': np.ones((height, width), bool),
    }


def test_stationary_history_reduces_noise_beyond_same_spatial_filter():
    guides = plane()
    active = TemporalReconstructor()
    spatial_only = TemporalReconstructor({'max_history_weight': 0})
    rng = np.random.default_rng(18)
    temporal_frames, spatial_frames = [], []
    for index in range(24):
        noisy = np.maximum(.6 + rng.normal(0, .15, guides['albedo'].shape), 0).astype(np.float32)
        original = noisy.copy()
        actual, meta = active.process(noisy, guides, 'fixed-light-and-material', index)
        baseline, _ = spatial_only.process(noisy, guides, 'fixed-light-and-material', index)
        assert np.array_equal(noisy, original)
        if index >= 8:
            temporal_frames.append(actual); spatial_frames.append(baseline)
    temporal, spatial = np.stack(temporal_frames), np.stack(spatial_frames)
    assert np.mean(np.var(temporal, axis=0)) < .65 * np.mean(np.var(spatial, axis=0))
    assert np.mean((temporal - .6) ** 2) < .65 * np.mean((spatial - .6) ** 2)
    assert abs(float(temporal.mean()) - .6) < .015
    assert meta['temporal']['maximum_history_weight'] <= .900001
    assert meta['temporal']['maximum_history_length'] <= 32
    assert meta['spatial']['strides'] == [1, 2, 4, 8]


def test_current_illumination_change_rejects_old_shadow_without_geometry_change():
    guides = plane()
    reconstructor = TemporalReconstructor()
    for index in range(8):
        reconstructor.process(np.full(guides['albedo'].shape, .15, np.float32), guides, 'same-scene', index)
    # An occluder outside the primary hit can change light on the same surface.
    current = np.full(guides['albedo'].shape, 1.2, np.float32)
    actual, meta = reconstructor.process(current, guides, 'same-scene', 8)
    assert np.allclose(actual, current, atol=1e-5)
    assert meta['temporal']['reactive_pixels'] == current.shape[0] * current.shape[1]
    assert meta['temporal']['maximum_history_weight'] == 0


def test_moving_object_history_follows_surface_and_rejects_disoccluded_pixels():
    guides = plane(24, 42)
    first = np.full(guides['albedo'].shape, .1, np.float32)
    first[5:19, 9:23] = .9
    guides['object_id'][5:19, 9:23] = 2
    guides['depth'][5:19, 9:23] = 1
    guides['prev_depth'][:] = guides['depth']
    reconstructor = TemporalReconstructor()
    for index in range(6):
        reconstructor.process(first, guides, 'rigid-scene', index)
    moved = plane(24, 42)
    moved['object_id'][5:19, 12:26] = 2
    moved['depth'][5:19, 12:26] = 1
    moved['prev_depth'][:] = moved['depth']
    moved['prev_uv'][5:19, 12:26, 0] -= 3
    moved['motion_length'] = np.zeros((24, 42), np.float32)
    moved['motion_length'][5:19, 12:26] = 3
    current = np.full_like(first, .1); current[5:19, 12:26] = .9
    actual, meta = reconstructor.process(current, moved, 'rigid-scene', 6)
    assert np.max(np.abs(actual - current)) < 1e-5
    assert meta['temporal']['accepted_pixels'] > 100
    assert meta['temporal']['tap_rejection']['identity_rejected_taps'] >= 42


@pytest.mark.parametrize('change,expected', [
    ('depth', 'depth_rejected_taps'), ('identity', 'identity_rejected_taps'),
    ('normal', 'normal_rejected_taps'),
])
def test_history_cannot_cross_depth_identity_or_orientation(change, expected):
    guides = plane()
    reconstructor = TemporalReconstructor({'spatial_iterations': 0})
    color = np.full(guides['albedo'].shape, .6, np.float32)
    reconstructor.process(color, guides, 'scene', 0)
    if change == 'depth': guides['prev_depth'][:] = 1
    if change == 'identity': guides['object_id'][:] = 2
    if change == 'normal': guides['prev_normal'][..., 2] = -1
    actual, meta = reconstructor.process(color, guides, 'scene', 1)
    assert np.array_equal(actual, color)
    assert meta['temporal']['accepted_pixels'] == 0
    assert meta['temporal']['tap_rejection'][expected] == color.shape[0] * color.shape[1]


def test_previous_pose_normals_allow_a_rotating_rigid_surface():
    guides = plane()
    reconstructor = TemporalReconstructor({'spatial_iterations': 0})
    color = np.full(guides['albedo'].shape, .6, np.float32)
    reconstructor.process(color, guides, 'scene', 0)
    guides['normal'] = np.zeros_like(guides['normal']); guides['normal'][..., 0] = 1
    actual, meta = reconstructor.process(color, guides, 'scene', 1)
    assert np.array_equal(actual, color)
    assert meta['temporal']['accepted_pixels'] == color.shape[0] * color.shape[1]


def test_albedo_detail_remains_registered_in_spatial_reconstruction():
    guides = plane()
    guides['albedo'][:, ::2] = .12
    guides['albedo'][:, 1::2] = .85
    guides['spatial_albedo'] = guides['albedo'].copy()
    truth = guides['albedo'] * 1.7
    actual, meta = TemporalReconstructor().process(truth, guides, 'textured', 0)
    assert np.allclose(actual, truth, atol=2e-6)
    assert meta['guides']['spatial_albedo'] == 'beauty AOV'


def test_same_object_parallel_layers_do_not_inflate_filter_footprint():
    # A folded mesh can contain parallel foreground/background layers with the
    # same object, material and normal. The depth jump is not a pixel footprint.
    guides = plane()
    guides['world_position'][:, 20:, 2] = 1
    guides['depth'][:, 20:] = 3
    guides['prev_depth'][:] = guides['depth']
    truth = np.full(guides['albedo'].shape, .1, np.float32)
    truth[:, 20:] = 2
    actual, _ = TemporalReconstructor().process(truth, guides, 'folded', 0)
    assert np.allclose(actual, truth, atol=1e-5)


def test_glossy_motion_and_dof_boundaries_reduce_history_weight():
    guides = plane()
    color = np.full(guides['albedo'].shape, .6, np.float32)
    reconstructor = TemporalReconstructor({'spatial_iterations': 0, 'shutter_fraction': .25})
    reconstructor.process(color, guides, 'scene', 0)
    _, baseline = reconstructor.process(color, guides, 'scene', 1)
    guides['reflectivity'] = np.ones(color.shape[:2], np.float32)
    guides['roughness'] = np.zeros(color.shape[:2], np.float32)
    guides['motion_length'] = np.full(color.shape[:2], 4, np.float32)
    _, glossy = reconstructor.process(color, guides, 'scene', 2)
    assert glossy['temporal']['mean_history_weight'] < baseline['temporal']['mean_history_weight']
    guides['object_id'][:, :20] = 2
    guides['coc_radius'] = np.full(color.shape[:2], 2, np.float32)
    _, blurred = reconstructor.process(color, guides, 'scene', 3)
    assert blurred['temporal']['footprint_guarded_pixels'] > 0
    assert blurred['temporal']['mean_history_weight'] < glossy['temporal']['mean_history_weight']


def test_beauty_normal_compares_with_primary_shading_normal():
    guides = plane()
    shading = np.zeros_like(guides['normal']); shading[..., 0] = .8; shading[..., 2] = .6
    guides['shading_normal'] = shading
    guides['spatial_normal'] = shading.copy()
    color = np.full(guides['albedo'].shape, .6, np.float32)
    reconstruction = TemporalReconstructor({'spatial_iterations': 0})
    reconstruction.process(color, guides, 'smooth-shaded', 0)
    _, meta = reconstruction.process(color, guides, 'smooth-shaded', 1)
    assert meta['temporal']['beauty_guide_mismatch_pixels'] == 0
    assert meta['temporal']['accepted_pixels'] == color.shape[0] * color.shape[1]


def test_premultiplied_colour_and_coverage_use_identical_filter_weights():
    guides = plane()
    guides['alpha'] = np.ones(guides['depth'].shape, np.float32)
    guides['alpha'][:, :20] = 0
    color = np.full(guides['albedo'].shape, .6, np.float32)
    color[:, :20] = 0
    reconstruction = TemporalReconstructor()
    actual, _ = reconstruction.process(color, guides, 'alpha', 0)
    alpha = reconstruction.output_alpha
    assert np.allclose(actual, .6 * alpha[..., None], atol=2e-6)
    assert not np.any(actual[alpha == 0])
    assert np.all((alpha >= 0) & (alpha <= 1))
    assert np.isfinite(actual).all()


def test_checkpoint_resume_matches_uninterrupted_numerical_history(tmp_path):
    guides = plane(12, 18)
    settings = {'spatial_iterations': 2}
    uninterrupted = TemporalReconstructor(settings)
    rng = np.random.default_rng(71)
    for index in range(5):
        current = np.maximum(.6 + rng.normal(0, .1, guides['albedo'].shape), 0).astype(np.float32)
        uninterrupted.process(current, guides, 'checkpoint-scene', index)
    checkpoint = tmp_path / 'history.npz'
    saved = uninterrupted.save_state(checkpoint)
    resumed = TemporalReconstructor(settings)
    loaded = resumed.load_state(checkpoint)
    assert loaded['sha256'] == saved['sha256'] and loaded['version'] == VERSION
    current = np.maximum(.6 + rng.normal(0, .1, guides['albedo'].shape), 0).astype(np.float32)
    expected, _ = uninterrupted.process(current, guides, 'checkpoint-scene', 5)
    actual, meta = resumed.process(current, guides, 'checkpoint-scene', 5)
    assert np.array_equal(actual, expected)
    assert meta['reset_reason'] is None
    with pytest.raises(ValueError, match='settings'):
        TemporalReconstructor({'spatial_iterations': 1}).load_state(checkpoint)
    with np.load(checkpoint, allow_pickle=False) as archive:
        corrupt = {key: archive[key].copy() for key in archive.files}
    corrupt['moments'][0, 0, 0] = np.nan
    with checkpoint.open('wb') as stream: np.savez(stream, **corrupt)
    with pytest.raises(ValueError, match='moments'):
        resumed.load_state(checkpoint)
    # A rejected checkpoint does not erase the completed frame's state.
    assert resumed._frame_index == 5


def test_context_or_time_jump_clears_history_and_invalid_input_preserves_state():
    guides = plane(10, 12)
    color = np.full(guides['albedo'].shape, .6, np.float32)
    reconstructor = TemporalReconstructor({'spatial_iterations': 0})
    reconstructor.process(color, guides, 'scene', 0)
    _, meta = reconstructor.process(color, guides, 'new-light', 1)
    assert meta['reset_reason'] == 'scene_context_changed'
    _, meta = reconstructor.process(color, guides, 'new-light', 7)
    assert meta['reset_reason'] == 'nonconsecutive_frame'
    invalid = color.copy(); invalid[0, 0, 0] = np.nan
    with pytest.raises(ValueError): reconstructor.process(invalid, guides, 'new-light', 8)
    assert reconstructor._frame_index == 7


@pytest.mark.parametrize('shape', [(1, 1), (2, 3), (37, 53)])
def test_native_cpu_filter_matches_numpy_with_edges_ids_alpha_and_hdr(monkeypatch, shape):
    native = native_filter_or_skip()
    from imaginery.temporal import _atrous, _prepare_guides, _settings
    rng = np.random.default_rng(51)
    h, w = shape
    guides = plane(h, w)
    guides['object_id'][:, w // 2:] = 2
    guides['geometry_valid'] = rng.random(shape) > .1
    guides['normal'] += rng.normal(0, .03, (h, w, 3)).astype(np.float32)
    guides['world_position'][..., 2] += rng.normal(0, .002, shape).astype(np.float32)
    guides['spatial_albedo'] = np.clip(.6 + rng.normal(0, .08, (h, w, 3)), .05, 1).astype(np.float32)
    prepared = _prepare_guides(guides, shape)
    rgba = rng.random((h, w, 4), dtype=np.float32)
    rgba[..., :3] *= 2
    rgba[0, 0, :3] = 1500
    rgba[..., :3] *= rgba[..., 3, None]
    variance = rng.random(shape, dtype=np.float32) * .2
    factor = prepared['spatial_albedo']
    pixel_size = np.full(shape, .01, np.float32)
    strength = np.ones(shape, np.float32)
    settings = _settings(None)
    actual, meta = _atrous(rgba, variance, factor, prepared, pixel_size, strength, settings)
    assert meta['accelerator']['name'] == 'C++ CPU row-parallel'
    with monkeypatch.context() as patched:
        patched.setattr(native, 'filter_atrous', lambda *args, **kwargs: None)
        reference, _ = _atrous(rgba, variance, factor, prepared, pixel_size, strength, settings)
    assert np.allclose(actual, reference, rtol=4e-6, atol=2e-6), float(np.max(np.abs(actual-reference)))
    assert np.isfinite(actual).all()


def test_native_row_thread_count_does_not_change_any_pixel():
    native = native_filter_or_skip()
    from imaginery.temporal import _prepare_guides, _settings
    guides = _prepare_guides(plane(31, 47), (31, 47))
    rng = np.random.default_rng(56)
    rgba = rng.random((31, 47, 4), dtype=np.float32)
    variance = rng.random((31, 47), dtype=np.float32)
    pixel_size = np.full((31, 47), .01, np.float32)
    one, _ = native.filter_atrous(rgba, variance, guides, pixel_size, _settings(None), threads=1)
    eight, _ = native.filter_atrous(rgba, variance, guides, pixel_size, _settings(None), threads=8)
    assert np.array_equal(one, eight)
