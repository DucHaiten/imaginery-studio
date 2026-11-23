"""Pixel copies and distinct metric charts in the material atlas producer."""
import hashlib
import json

import numpy as np
from PIL import Image
import pytest

from imaginery.material_atlas import pack_material_atlas


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def quad(low, high):
    a, c = np.asarray(low, float), np.asarray(high, float)
    b, d = np.array([c[0], a[1]]), np.array([a[0], c[1]])
    return np.array([[a, b, c], [a, c, d]], np.float32)


def sample(image, point):
    # Independent clamp/bilinear sampler, used at arbitrary interior UVs.
    height, width = image.shape[:2]
    x, y = np.clip(np.asarray(point) * [width, height] - .5, [0, 0], [width - 1, height - 1])
    left, top = int(np.floor(x)), int(np.floor(y))
    right, bottom = min(left + 1, width - 1), min(top + 1, height - 1)
    fx, fy = x - left, y - top
    return ((1 - fy) * ((1 - fx) * image[top, left] + fx * image[top, right])
            + fy * ((1 - fx) * image[bottom, left] + fx * image[bottom, right]))


def test_exact_crops_sampling_and_distinct_metric_seam(tmp_path):
    y, x = np.mgrid[:24, :32]
    rgb = np.stack(((17 * x) % 256, (19 * y) % 256, (3 * x + 7 * y) % 256), -1).astype(np.uint8)
    source, destination = tmp_path / 'source.png', tmp_path / 'atlas.png'
    Image.fromarray(rgb).save(source)
    uv = np.concatenate((quad([0, 0], [.4, .7]), quad([.4, 0], [1, .7]), quad([.7, .8], [.95, .95])))
    metric = np.concatenate((quad([0, 0], [1, 1]), quad([2, 0], [3, 1]), quad([4, 0], [5, 1])))
    before_uv, before_metric, source_sha = uv.copy(), metric.copy(), sha(source)
    mapped, report = pack_material_atlas(source, source_sha, uv, metric, destination)
    atlas = np.asarray(Image.open(destination))
    assert report['atlas_dimensions'] == [2048, 2048]
    assert report['component_count'] == 3
    assert report['padding_pixels'] == 16
    assert report['minimum_chart_to_crop_edge_pixels_float32'] >= 15.999
    assert sha(source) == source_sha
    np.testing.assert_array_equal(uv, before_uv)
    np.testing.assert_array_equal(metric, before_metric)
    rectangles = []
    for record in report['components']:
        lo = np.asarray(record['source_crop_origin_px'])
        size = np.asarray(record['source_crop_size_px'])
        target = np.asarray(record['destination_origin_px'])
        expected = rgb[np.clip(np.arange(lo[1], lo[1] + size[1]), 0, 23)[:, None],
                       np.clip(np.arange(lo[0], lo[0] + size[0]), 0, 31)[None, :]]
        actual = atlas[target[1]:target[1] + size[1], target[0]:target[0] + size[0]]
        np.testing.assert_array_equal(actual, expected)
        rectangles.append((target, target + size))
        for triangle in record['triangle_indices']:
            for weights in [[.2, .3, .5], [.1, .8, .1], [.5, .5, 0]]:
                old_point = np.asarray(weights) @ uv[triangle]
                new_point = np.asarray(weights) @ mapped[triangle]
                np.testing.assert_allclose(sample(rgb.astype(float), old_point),
                                           sample(atlas.astype(float), new_point), atol=.01, rtol=0)
    for index, (low, high) in enumerate(rectangles):
        for other_low, other_high in rectangles[index + 1:]:
            assert np.any(high <= other_low) or np.any(other_high <= low)
    # Original material UVs share this complete edge. Their metric values
    # differ, so their output coordinates must no longer share the edge.
    np.testing.assert_array_equal(uv[0, 1:], uv[3, [0, 2]])
    assert not np.array_equal(mapped[0, 1:], mapped[3, [0, 2]])
    json.dumps(report, allow_nan=False)


def test_full_border_padding_is_clamped_and_existing_output_immutable(tmp_path):
    original = np.arange(8 * 8 * 3, dtype=np.uint8).reshape(8, 8, 3)
    source, target = tmp_path / 'source.png', tmp_path / 'atlas.png'
    Image.fromarray(original).save(source)
    uv = quad([0, 0], [1, 1])
    _, report = pack_material_atlas(source, sha(source), uv, uv, target)
    part = report['components'][0]
    assert part['source_crop_origin_px'] == [-16, -16]
    assert part['source_crop_size_px'] == [40, 40]
    assert part['source_border_clamped_texels'] == 40 * 40 - 8 * 8
    atlas = np.asarray(Image.open(target))
    expected = original[np.clip(np.arange(-16, 24), 0, 7)[:, None], np.clip(np.arange(-16, 24), 0, 7)[None, :]]
    np.testing.assert_array_equal(atlas[:40, :40], expected)
    before = target.read_bytes()
    with pytest.raises(ValueError, match='existing atlas'):
        pack_material_atlas(source, sha(source), uv, uv, target)
    assert target.read_bytes() == before


def test_oversize_and_changed_source_reject_before_destination_write(tmp_path):
    source = tmp_path / 'source.png'
    Image.fromarray(np.full((64, 64, 3), 127, np.uint8)).save(source)
    destination = tmp_path / 'uncreated' / 'atlas.png'
    with pytest.raises(ValueError, match='4096-pixel'):
        pack_material_atlas(source, sha(source), quad([0, 0], [65, 65]),
                            quad([0, 0], [1, 1]), destination)
    assert not destination.parent.exists()
    with pytest.raises(ValueError, match='absent or changed'):
        pack_material_atlas(source, '0' * 64, quad([0, 0], [1, 1]),
                            quad([0, 0], [1, 1]), destination)
    assert not destination.parent.exists()
