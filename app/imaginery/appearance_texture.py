"""Declared periocular skin extension for newly authored eyelid tissue.

The input photographic atlas remains immutable. A separate lid atlas preserves
every exterior texel and reflects the surrounding skin into each source socket.
This is texture authorship, not a measurement of the newly created tissue.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
from PIL import Image


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _sample(linear, uv):
    height, width = linear.shape[:2]
    p = np.clip(uv * [width, height] - .5, [0, 0], [width - 1, height - 1])
    low = np.floor(p).astype(int)
    high = np.minimum(low + 1, [width - 1, height - 1])
    fraction = p - low
    x, y = fraction[:, 0, None], fraction[:, 1, None]
    return ((1 - y) * ((1 - x) * linear[low[:, 1], low[:, 0]] + x * linear[low[:, 1], high[:, 0]])
            + y * ((1 - x) * linear[high[:, 1], low[:, 0]] + x * linear[high[:, 1], high[:, 0]]))


def extend_periocular_texture(source_path, expected_sha256, adapter_report, destination):
    """Write one separate RGB lid atlas from exact retained socket boundaries."""
    source_path, destination = Path(source_path), Path(destination)
    if not source_path.is_file() or _sha(source_path) != expected_sha256:
        raise ValueError('Periocular source image is absent or changed')
    if destination.exists():
        raise ValueError('Keep the existing authored atlas and use a new destination')
    if adapter_report.get('schema') != 'imaginery.makehuman-appearance-coordinates.v1':
        raise ValueError('Periocular extension needs its retained coordinate recipe')
    with Image.open(source_path) as image:
        if image.mode != 'RGB':
            raise ValueError('Periocular extension currently admits opaque RGB source atlases')
        original = np.asarray(image).copy()
    height, width = original.shape[:2]
    encoded = original.astype(float) / 255
    linear = np.where(encoded <= .04045, encoded / 12.92, ((encoded + .055) / 1.055) ** 2.4)
    output = original.copy()
    coverage = np.zeros((height, width), dtype=bool)
    seen, receipts = set(), []
    for part in adapter_report.get('parts', []):
        extension = part.get('extension')
        if not extension:
            continue
        centre = np.asarray(extension['kernel_centre_uv'], dtype=float)
        polygon = np.asarray(extension['source_boundary_uv'], dtype=float)
        ratio = float(extension['inner_scale'])
        if (centre.shape != (2,) or polygon.ndim != 2 or polygon.shape[1] != 2 or len(polygon) < 3
                or not np.isfinite(polygon).all() or not np.isfinite(centre).all()
                or np.any(polygon < 0) or np.any(polygon > 1) or not 0 < ratio < 1):
            raise ValueError('Periocular texture recipe has invalid socket bounds')
        edges = np.roll(polygon, -1, axis=0) - polygon
        cross = lambda a, b: a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]
        signed_area = float(np.sum(cross(polygon, np.roll(polygon, -1, axis=0))))
        orientation = np.sign(signed_area)
        if (not orientation or np.any(np.linalg.norm(edges, axis=1) <= .000000000001)
                or np.any(orientation * cross(edges, centre - polygon) <= .000000000001)):
            raise ValueError('Periocular texture centre must lie strictly inside the socket visibility kernel')
        for index, (first, edge) in enumerate(zip(polygon, edges)):
            for other in range(index + 2, len(polygon)):
                if index == 0 and other == len(polygon) - 1:
                    continue
                second, other_edge = polygon[other], edges[other]
                denominator = cross(edge, other_edge)
                if abs(denominator) > .000000000001:
                    a = cross(second - first, other_edge) / denominator
                    b = cross(second - first, edge) / denominator
                    if 0 <= a <= 1 and 0 <= b <= 1:
                        raise ValueError('Periocular texture requires a simple socket boundary')
        identity = (tuple(centre), tuple(map(tuple, polygon)), ratio)
        if identity in seen:
            continue
        seen.add(identity)
        before_count = int(coverage.sum())
        sampled_min, sampled_max = np.ones(2), np.zeros(2)
        for first, second in zip(polygon, np.roll(polygon, -1, axis=0)):
            triangle = np.array([centre, first, second])
            pixels = triangle * [width, height] - .5
            basis = np.column_stack((pixels[1] - pixels[0], pixels[2] - pixels[0]))
            if abs(np.linalg.det(basis)) < .000000001:
                raise ValueError('Periocular socket cannot be rasterized as a nondegenerate fan')
            lo = np.maximum(np.ceil(pixels.min(0) - .000001).astype(int), 0)
            hi = np.minimum(np.floor(pixels.max(0) + .000001).astype(int), [width - 1, height - 1])
            if np.any(hi < lo):
                continue
            y, x = np.mgrid[lo[1]:hi[1] + 1, lo[0]:hi[0] + 1]
            weights = np.stack((x - pixels[0, 0], y - pixels[0, 1]), axis=-1) @ np.linalg.inv(basis).T
            inside = (weights >= -.000001).all(-1) & (weights.sum(-1) <= 1.000001)
            if not inside.any():
                continue
            xx, yy = x[inside], y[inside]
            side = weights[inside]
            sum_side = side.sum(1)
            boundary = (side[:, :1] * first + side[:, 1:] * second) / np.maximum(sum_side[:, None], .000000000001)
            boundary[sum_side <= .000000000001] = (first + second) / 2
            # The consumed sleeve only reaches 1-ratio inward. An additional
            # four source texels cover its bilinear footprint. Interior pixels
            # beyond that ring use the bounded same skin sample as a gutter.
            radius_pixels = np.linalg.norm((boundary - centre) * [width, height], axis=1)
            radial = np.minimum(1 - sum_side, 1 - ratio + 4 / np.maximum(radius_pixels, 1))
            sample_uv = boundary + radial[:, None] * (boundary - centre)
            if np.any(sample_uv < 0) or np.any(sample_uv > 1):
                raise ValueError('Authored periocular reflection exceeds the retained source atlas')
            sampled_min = np.minimum(sampled_min, sample_uv.min(0))
            sampled_max = np.maximum(sampled_max, sample_uv.max(0))
            values = _sample(linear, sample_uv)
            # Every bilinear sample on the exact boundary must retain the
            # original four texels. Preserve a 1.5 px Euclidean band (larger
            # than the square filter's diagonal), then blend over another 2 px.
            sample_pixels = np.column_stack((xx, yy)).astype(float)
            distance2 = np.full(len(xx), np.inf)
            boundary_pixels = polygon * [width, height] - .5
            for a, b in zip(boundary_pixels, np.roll(boundary_pixels, -1, axis=0)):
                delta = b - a
                t = np.clip((sample_pixels - a) @ delta / float(delta @ delta), 0, 1)
                distance2 = np.minimum(distance2, ((sample_pixels - a - t[:, None] * delta) ** 2).sum(1))
            blend = np.clip((np.sqrt(distance2) - 1.5) / 2., 0, 1)
            blend = (blend * blend * (3 - 2 * blend))[:, None]
            values = linear[yy, xx] * (1 - blend) + values * blend
            values = np.where(values <= .0031308, values * 12.92, 1.055 * values ** (1 / 2.4) - .055)
            output[yy, xx] = np.clip(np.rint(values * 255), 0, 255).astype(np.uint8)
            coverage[yy, xx] = True
        receipts.append({'kernel_centre_uv': centre.tolist(), 'inner_scale': ratio,
                         'filled_texels': int(coverage.sum()) - before_count,
                         'sampled_uv_bounds': [sampled_min.tolist(), sampled_max.tolist()]})
    if not receipts or not coverage.any():
        raise ValueError('Periocular texture recipe has no authored socket interior')
    if not np.array_equal(output[~coverage], original[~coverage]) or _sha(source_path) != expected_sha256:
        raise ValueError('Periocular extension changed its retained exterior or source image')
    destination.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(output, mode='RGB').save(destination, format='PNG')
    return {'schema': 'imaginery.authored-periocular-texture.v1',
            'implementation_sha256': _sha(__file__), 'source_sha256': expected_sha256,
            'output_sha256': _sha(destination), 'dimensions': [width, height],
            'method': 'radial reflection of surrounding source skin, in linear RGB, into each source socket',
            'authorship': 'Synthesized appearance for new lid tissue; not an observed photograph of that tissue',
            'source_image_unchanged': True, 'outside_socket_texels_exact': True,
            'boundary_filter_samples_exact': True, 'unchanged_boundary_band_pixels': 1.5,
            'boundary_blend_width_pixels': 2.,
            'filled_texels': int(coverage.sum()), 'changed_texels': int(np.any(output != original, axis=2).sum()),
            'sockets': receipts}
