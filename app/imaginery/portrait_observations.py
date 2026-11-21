"""Native source pixels for appearance without changing the fitting observations.

The caller keeps its working views, landmarks and quality criteria for fitting
and evaluation.  These separate views only sample appearance.  Their semantic
labels and masks remain resized estimates from the working images, not new
measurements.  Heldout images are excluded before any of their pixels are read.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image

from .reconstruction import camera_model
from .reconstruction_appearance import registration_uncertainty_prior


SCHEMA = 'imaginery.portrait-appearance-observations/1'


def _array_sha256(value):
    value = np.ascontiguousarray(value)
    identity = hashlib.sha256()
    identity.update(value.dtype.str.encode('ascii'))
    identity.update(json.dumps(list(value.shape), separators=(',', ':')).encode('ascii'))
    identity.update(value.tobytes())
    return identity.hexdigest()


def _nearest_labels(value, size):
    """Map output pixel centres to the same working grid, with half-up ties."""
    width, height = size
    old_height, old_width = value.shape
    x = ((2 * np.arange(width, dtype=np.int64) + 1) * old_width) // (2 * width)
    y = ((2 * np.arange(height, dtype=np.int64) + 1) * old_height) // (2 * height)
    return value[np.ix_(y, x)].copy()


def _measured_registration(view):
    measured = {}
    for key in ('camera_estimation_after', 'camera_estimation'):
        record = view.get(key)
        if record is None:
            continue
        if not isinstance(record, dict):
            raise ValueError('Camera registration evidence must be an object')
        value = record.get('rms_px')
        if value is None:
            continue
        if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.number)) or not np.isfinite(value) or value < 0:
            raise ValueError('Measured registration RMS must be finite and nonnegative')
        measured[key] = float(value)
    return measured


def prepare_appearance_observations(views, images, categories, *, root, max_dimension=2048):
    """Return separate views/RGB/categories, source indices, pixel maps and receipt.

    ``view.original_image`` names the original file (a path or path/SHA asset).
    All input arrays and camera/landmark records stay in their working gauge.
    The result contains training views only and no fitting landmarks or quality
    criteria.  ``pixel_maps`` maps any separately supplied detector XY with
    ``xy * scale_xy + offset_xy``; nonpixel columns are outside that mapping.

    RGB comes from one hash-bound read of the original bytes, capped with
    Lanczos and never enlarged.  Categories/masks use exact centre-mapped
    nearest labels.  Intrinsics follow x'=(x+.5)*sx-.5 and the corresponding Y
    mapping; the world transform, lens distortion and metric gauge stay fixed.

    A scalar RMS cannot recover anisotropic residual vectors.  It supplies the
    conservative upper bound max(sx,sy)*RMS, with both bounds retained below.
    Sampling variance and unmeasured priors use that same conservative gauge.
    ``registration_precision_scale`` lets the appearance consumer retain the
    original working-view quality ordering while boundary distances use the
    appearance grid.  No value here certifies model or image quality.
    """
    if not (len(views) == len(images) == len(categories)):
        raise ValueError('Appearance requires matching working views, RGB and categories')
    if type(max_dimension) is not int or max_dimension < 2:
        raise ValueError('Appearance image cap must be an integer of at least two pixels')
    root = Path(root).resolve()
    included = [index for index, view in enumerate(views) if view.get('role', 'fit') != 'heldout']
    excluded = [{'source_index': index, 'view_id': view.get('id'), 'reason': 'heldout_not_read_or_used'}
                for index, view in enumerate(views) if view.get('role', 'fit') == 'heldout']
    if not included:
        raise ValueError('Appearance needs at least one training observation')
    registrations = {index: _measured_registration(views[index]) for index in included}
    working_prior = float(registration_uncertainty_prior([views[index] for index in included]))
    measured_prior = any(registrations.values())
    result_views, result_images, result_categories, mappings, records = [], [], [], [], []
    for index in included:
        source = views[index]
        rgb, labels = np.asarray(images[index]), np.asarray(categories[index]).squeeze()
        if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8:
            raise ValueError('Working appearance pixels must be unchanged uint8 RGB')
        height, width = rgb.shape[:2]
        if labels.shape != (height, width) or labels.dtype.kind not in 'biu':
            raise ValueError('Working semantic labels must be integer categories matching RGB dimensions')
        mask = np.asarray(source.get('mask'))
        if mask.shape != (height, width) or mask.dtype.kind not in 'bifu' or not np.isfinite(mask).all():
            raise ValueError('Working foreground mask must contain finite pixels matching RGB dimensions')
        mask = mask.astype(bool)
        camera = camera_model(source['camera'])
        if (camera['width'], camera['height']) != (width, height):
            raise ValueError('Working camera dimensions must match RGB and label pixels')
        asset = source.get('original_image')
        path_value = asset.get('path') if isinstance(asset, dict) else asset
        if not isinstance(path_value, (str, Path)) or not str(path_value):
            raise ValueError('Appearance requires the actual original image path')
        path = Path(path_value)
        path = (path if path.is_absolute() else root / path).resolve()
        encoded = path.read_bytes()
        file_hash = hashlib.sha256(encoded).hexdigest()
        if isinstance(asset, dict) and asset.get('sha256') and asset['sha256'] != file_hash:
            raise ValueError('Original appearance image bytes changed since the working observation')
        with Image.open(io.BytesIO(encoded)) as opened:
            original = opened.convert('RGB')
        original_size = original.size
        if min(original_size) < 2:
            raise ValueError('Original appearance image needs at least two pixels in each dimension')
        if source.get('original_size') is not None and tuple(source['original_size']) != original_size:
            raise ValueError('Original appearance dimensions differ from the retained observation')
        original_rgb_hash = _array_sha256(np.asarray(original))
        if max(original_size) > max_dimension:
            original.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS, reducing_gap=None)
        appearance_size = original.size
        if min(appearance_size) < 2:
            raise ValueError('Appearance cap leaves fewer than two pixels in one camera dimension')
        appearance_rgb = np.asarray(original).copy()
        sx, sy = appearance_size[0] / width, appearance_size[1] / height
        scale = max(sx, sy)
        offsets = [(sx - 1) / 2, (sy - 1) / 2]
        mapping = {'source_index': index, 'view_id': source.get('id', str(index)),
                   'scale_xy': [sx, sy], 'offset_xy': offsets,
                   'working_to_appearance': [[sx, 0., offsets[0]], [0., sy, offsets[1]], [0., 0., 1.]],
                   'appearance_to_working': [[1 / sx, 0., -offsets[0] / sx], [0., 1 / sy, -offsets[1] / sy], [0., 0., 1.]]}
        appearance_camera = copy.deepcopy(camera)
        appearance_camera.update(width=appearance_size[0], height=appearance_size[1],
            fx=camera['fx'] * sx, fy=camera['fy'] * sy,
            cx=(camera['cx'] + .5) * sx - .5, cy=(camera['cy'] + .5) * sy - .5)
        appearance_camera = camera_model(appearance_camera)
        chosen = next(iter(registrations[index]), None)
        source_rms = registrations[index].get(chosen)
        registration_basis = ('measured_working_rms_rescaled_upper_bound' if sx != sy else 'measured_working_rms_rescaled_exact') if chosen else 'unmeasured_working_registration_prior_rescaled'
        observation = {'pixel_gauge': 'appearance', 'working_size': [width, height],
                       'appearance_size': list(appearance_size), 'scale_xy': [sx, sy],
                       'sampling_baseline_px': scale, 'registration_precision_scale': scale * scale,
                       'unregistered_uncertainty_prior_px': working_prior * scale if chosen is None else None,
                       'registration_basis': registration_basis, 'working_registration_record': chosen,
                       'working_registration_rms_px': source_rms,
                       'registration_rms_bounds_px': [source_rms * min(sx, sy), source_rms * scale] if chosen else None,
                       'anisotropic_policy': 'conservative maximum axis scale; original residual directions are unavailable'}
        # Do not mix working pixel landmarks or stored label/image paths with a
        # different camera grid. Callers receive the exact detector XY mapping.
        view = {key: copy.deepcopy(source[key]) for key in
                ('id', 'role', 'camera_source', 'mask_producer', 'cropped_edges', 'crop_semantics',
                 'framing_assumption', 'camera_from_silhouette_only') if key in source}
        view.setdefault('id', str(index)); view.setdefault('role', 'fit')
        view.update(camera=appearance_camera, mask=_nearest_labels(mask, appearance_size),
                    appearance_observation=copy.deepcopy(observation))
        for key, rms in registrations[index].items():
            view[key] = {'rms_px': rms * scale, 'pixel_gauge': 'appearance',
                         'derivation': registration_basis,
                         'working_rms_px': rms, 'rms_bounds_px': [rms * min(sx, sy), rms * scale]}
        appearance_labels = _nearest_labels(labels, appearance_size)
        records.append({'source_index': index, 'view_id': view['id'],
                        'original_image': {'path': str(path), 'sha256': file_hash, 'bytes': len(encoded)},
                        'original_size': list(original_size), 'working_size': [width, height],
                        'appearance_size': list(appearance_size), 'original_rgb_sha256': original_rgb_hash,
                        'working_rgb_sha256': _array_sha256(rgb), 'appearance_rgb_sha256': _array_sha256(appearance_rgb),
                        'working_mask_sha256': _array_sha256(mask), 'appearance_mask_sha256': _array_sha256(view['mask']),
                        'working_categories_sha256': _array_sha256(labels), 'appearance_categories_sha256': _array_sha256(appearance_labels),
                        'working_camera': camera, 'appearance_camera': copy.deepcopy(appearance_camera),
                        'pixel_map': copy.deepcopy(mapping), 'registration': copy.deepcopy(observation),
                        'rgb_resampling': 'none' if appearance_size == original_size else 'Lanczos downsample of original bytes',
                        'semantic_resampling': 'nearest working-label pixel centre, half-up ties; no new segmentation measurement'})
        result_views.append(view); result_images.append(appearance_rgb); result_categories.append(appearance_labels); mappings.append(mapping)
    receipt = {'schema': SCHEMA, 'max_dimension': max_dimension, 'views': records, 'excluded_views': excluded,
               'shared_working_uncertainty_prior_px': working_prior,
               'shared_working_prior_basis': 'maximum measured training-view RMS' if measured_prior else 'unregistered prior: max(1 px, 0.5 percent of working training-image extent)',
               'scope': 'Appearance source pixels and coordinate conversion only; working fit/evaluation observations and criteria remain separate'}
    json.dumps(receipt, allow_nan=False)
    return {'views': result_views, 'images': result_images, 'categories': result_categories,
            'source_indices': included, 'pixel_maps': mappings, 'receipt': receipt}
