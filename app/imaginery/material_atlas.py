"""Separate exact material-plus-metric charts with unchanged source RGB texels.

The output is an appearance atlas and per-corner shader coordinates. Source
geometry, its metric domain and its paint operations are never changed.
"""
from __future__ import annotations

import hashlib
import io
from pathlib import Path

import numpy as np
from PIL import Image

from .material_coordinates import MAX_TRIANGLES, _chart_components


PADDING_PIXELS = 16
MIN_ATLAS_SIZE = 2048
MAX_ATLAS_SIZE = 4096


def _sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _corners(values, label):
    array = np.asarray(values)
    if (array.dtype.kind not in 'fi' or array.ndim != 3 or array.shape[1:] != (3, 2)
            or not 1 <= len(array) <= MAX_TRIANGLES or not np.isfinite(array).all()
            or np.max(np.abs(array)) > 1000000000):
        raise ValueError('Material atlas requires finite triangle-corner ' + label)
    result = np.asarray(array, '<f4')
    if not np.isfinite(result).all():
        raise ValueError('Material atlas corners overflow Float32')
    return result


def _place(rectangles, size):
    """Deterministic descending-height shelves, without rotation or scaling."""
    x = y = row_height = 0
    placements = {}
    for row in sorted(rectangles, key=lambda item: (-item['size'][1], -item['size'][0], item['component'])):
        width, height = row['size']
        if width > size or height > size:
            return None
        if x + width > size:
            x = 0
            y += row_height
            row_height = 0
        if y + height > size:
            return None
        placements[row['component']] = np.array([x, y], np.int64)
        x += width
        row_height = max(row_height, height)
    return placements


def _area(corners):
    edges = corners[:, 1:].astype(float) - corners[:, :1].astype(float)
    return edges[:, 0, 0] * edges[:, 1, 1] - edges[:, 0, 1] * edges[:, 1, 0]


def pack_material_atlas(source_image, expected_sha256, uv_corners, metric_uv_corners, destination):
    """Return separated Float32 UV corners and a JSON report; write one PNG.

    UVs use top-origin image coordinates. Components share complete edges in
    BOTH source shader and metric coordinates; no tolerance joins a metric
    seam. Integer source crops include 16 pixels on every side, with source
    image borders clamped. All copied RGB values remain byte-exact.
    """
    source_image, destination = Path(source_image), Path(destination)
    if destination.exists():
        raise ValueError('Keep the existing atlas and use a new destination')
    if not source_image.is_file():
        raise ValueError('Material atlas source image is absent or changed')
    payload = source_image.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError('Material atlas source image is absent or changed')
    uv = _corners(uv_corners, 'shader UVs')
    metric = _corners(metric_uv_corners, 'metric UVs')
    if metric.shape != uv.shape:
        raise ValueError('Material atlas charts need one common triangle-corner correspondence')
    with Image.open(io.BytesIO(payload)) as image:
        if image.mode != 'RGB':
            raise ValueError('Material atlas currently admits opaque RGB source images')
        original = np.asarray(image).copy()
    height, width = original.shape[:2]
    source_dims = np.array([width, height], np.int64)
    components = _chart_components(uv, metric)
    rectangles = []
    for component in np.unique(components):
        selected = np.flatnonzero(components == component)
        corners = uv[selected].astype(float)
        low = np.floor(corners.min((0, 1)) * source_dims).astype(np.int64) - PADDING_PIXELS
        high = np.ceil(corners.max((0, 1)) * source_dims).astype(np.int64) + PADDING_PIXELS
        rectangles.append({'component': int(component), 'triangles': selected,
                           'low': low, 'size': high - low})
    atlas_size, placements = MIN_ATLAS_SIZE, None
    while atlas_size <= MAX_ATLAS_SIZE:
        placements = _place(rectangles, atlas_size)
        if placements is not None:
            break
        atlas_size *= 2
    if placements is None:
        raise ValueError('Material atlas exceeds its 4096-pixel square shelf-packing profile')
    output = np.zeros((atlas_size, atlas_size, 3), np.uint8)
    mapped = np.empty_like(uv)
    records = []
    max_error, minimum_clearance = 0., float('inf')
    for row in rectangles:
        component, selected = row['component'], row['triangles']
        low, extent, target = row['low'], row['size'], placements[component]
        x = np.arange(low[0], low[0] + extent[0])
        y = np.arange(low[1], low[1] + extent[1])
        crop = original[np.clip(y, 0, height - 1)[:, None], np.clip(x, 0, width - 1)[None, :]]
        region = (slice(target[1], target[1] + extent[1]), slice(target[0], target[0] + extent[0]))
        output[region] = crop
        exact_pixels = uv[selected].astype(float) * source_dims - low + target
        mapped[selected] = exact_pixels / atlas_size
        final_pixels = mapped[selected].astype(float) * atlas_size
        error = float(np.max(np.abs(final_pixels - exact_pixels)))
        clearance = np.minimum(final_pixels.min((0, 1)) - target,
                               target + extent - final_pixels.max((0, 1)))
        max_error = max(max_error, error)
        minimum_clearance = min(minimum_clearance, float(clearance.min()))
        clamped = (int(((x < 0) | (x >= width)).sum()) * len(y)
                   + int(((y < 0) | (y >= height)).sum()) * int(((x >= 0) & (x < width)).sum()))
        records.append({'component_id': component, 'triangle_count': len(selected),
            'triangle_indices': selected.tolist(),
            'source_crop_origin_px': low.tolist(), 'source_crop_size_px': extent.tolist(),
            'destination_origin_px': target.tolist(),
            'source_uv_bounds': [uv[selected].min((0, 1)).tolist(), uv[selected].max((0, 1)).tolist()],
            'source_border_clamped_texels': clamped, 'copied_rgb_texels_exact': True,
            'minimum_chart_to_crop_edge_pixels_float32': float(clearance.min()),
            'maximum_float32_pixel_correspondence_error': error})
    before_area, after_area = _area(uv), _area(mapped)
    if (not np.isfinite(mapped).all() or np.any(mapped < 0) or np.any(mapped > 1)
            or np.any((before_area != 0) & (np.sign(before_area) != np.sign(after_area)))):
        raise ValueError('Material atlas Float32 storage collapsed or flipped a source chart')
    if _sha(source_image) != expected_sha256:
        raise ValueError('Material atlas source image changed while packing')
    destination.parent.mkdir(parents=True, exist_ok=True)
    created = False
    try:
        with destination.open('xb') as stream:
            created = True
            Image.fromarray(output).save(stream, format='PNG')
        with Image.open(destination) as encoded:
            if encoded.mode != 'RGB' or not np.array_equal(np.asarray(encoded), output):
                raise ValueError('Written material atlas differs from its unchanged RGB crops')
        if _sha(source_image) != expected_sha256:
            raise ValueError('Material atlas source image changed while writing')
    except BaseException:
        if created:
            destination.unlink(missing_ok=True)
        raise
    return mapped, {'schema': 'imaginery.material-atlas.v1',
        'implementation_sha256': _sha(__file__),
        'component_implementation_sha256': _sha(Path(__file__).with_name('material_coordinates.py')),
        'source_sha256': expected_sha256, 'output_sha256': _sha(destination),
        'source_rgb_sha256': hashlib.sha256(original.tobytes()).hexdigest(),
        'output_rgb_sha256': hashlib.sha256(output.tobytes()).hexdigest(),
        'source_uv_sha256': hashlib.sha256(uv.tobytes()).hexdigest(),
        'metric_uv_sha256': hashlib.sha256(metric.tobytes()).hexdigest(),
        'output_uv_sha256': hashlib.sha256(mapped.tobytes()).hexdigest(),
        'source_dimensions': source_dims.tolist(), 'atlas_dimensions': [atlas_size, atlas_size],
        'uv_convention': 'top-origin image coordinates', 'padding_pixels': PADDING_PIXELS,
        'component_count': len(records), 'components': records,
        'packing': 'descending height, descending width, component ID; integer shelves; no rotation or rescaling',
        'maximum_float32_pixel_correspondence_error': max_error,
        'minimum_chart_to_crop_edge_pixels_float32': minimum_clearance,
        'source_image_unchanged': True, 'source_rgb_crops_exact': True,
        'source_geometry_metric_domain_and_paint_unchanged': True,
        'component_continuity': 'exact complete edge agreement in both shader UV and metric UV; no merging across a metric seam'}
