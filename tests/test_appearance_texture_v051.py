"""Pixel equations and source ownership of the authored periocular atlas."""
import copy
import hashlib

import numpy as np
from PIL import Image
import pytest

from imaginery.appearance_texture import extend_periocular_texture


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _linear(pixels):
    values = np.asarray(pixels, dtype=float) / 255
    return np.where(values <= .04045, values / 12.92, ((values + .055) / 1.055) ** 2.4)


def _sample(pixels, uv):
    """Independent image decode and four-weight linear RGB sample."""
    height, width = pixels.shape[:2]
    x = np.clip(uv[:, 0] * width - .5, 0, width - 1)
    y = np.clip(uv[:, 1] * height - .5, 0, height - 1)
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    x1, y1 = np.minimum(x0 + 1, width - 1), np.minimum(y0 + 1, height - 1)
    a, b = (x - x0)[:, None], (y - y0)[:, None]
    values = _linear(pixels)
    return ((1 - a) * (1 - b) * values[y0, x0] + a * (1 - b) * values[y0, x1]
            + (1 - a) * b * values[y1, x0] + a * b * values[y1, x1])


def _encode(linear):
    encoded = np.where(linear <= .0031308, linear * 12.92,
                       1.055 * linear ** (1 / 2.4) - .055)
    return np.clip(np.rint(encoded * 255), 0, 255).astype(np.uint8)


def _input(root):
    y, x = np.mgrid[:48, :64]
    pixels = np.stack((20 + 2 * x + y, 200 - 2 * x + y,
                       10 + (17 * x + 11 * y) % 230), axis=-1).astype(np.uint8)
    path = root / 'retained-skin.png'
    Image.fromarray(pixels).save(path)
    extension = {'kernel_centre_uv': [.5, .5], 'inner_scale': .55,
                 'source_boundary_uv': [[.33, .3], [.67, .3], [.67, .7], [.33, .7]]}
    # Upper/lower sleeves share one socket; duplicate recipe rows must not
    # compound synthesis or change the claimed socket count.
    report = {'schema': 'imaginery.makehuman-appearance-coordinates.v1',
              'parts': [{'extension': copy.deepcopy(extension)}, {'extension': copy.deepcopy(extension)}]}
    return path, pixels, report


def test_reflected_pixel_equation_exterior_and_retained_source_are_exact(tmp_path):
    path, original, report = _input(tmp_path)
    source_bytes = path.read_bytes(); before = copy.deepcopy(report)
    destination = tmp_path / 'authored-lids.png'
    receipt = extend_periocular_texture(path, _sha(path), report, destination)
    actual = np.asarray(Image.open(destination))
    height, width = original.shape[:2]
    y, x = np.mgrid[:height, :width]
    uv = np.stack(((x + .5) / width, (y + .5) / height), axis=-1)
    centre = np.array([.5, .5]); half_extent = np.array([.17, .2])
    delta = uv - centre
    radius = np.max(np.abs(delta) / half_extent, axis=-1)
    covered = radius <= 1
    # Analytic rectangle-ray intersection, independent of the fan rasterizer.
    boundary = centre + delta[covered] / radius[covered, None]
    radius_pixels = np.linalg.norm((boundary - centre) * [width, height], axis=1)
    reflection = np.minimum(1 - radius[covered], 1 - .55 + 4 / np.maximum(radius_pixels, 1))
    sampled = boundary + reflection[:, None] * (boundary - centre)
    # The exact boundary-footprint band retains original texels. Its next two
    # pixel widths blend into the authored reflection in linear RGB.
    inside_uv = uv[covered]
    distance = np.min(np.column_stack(((inside_uv[:, 0] - .33) * width,
        (.67 - inside_uv[:, 0]) * width, (inside_uv[:, 1] - .3) * height,
        (.7 - inside_uv[:, 1]) * height)), axis=1)
    fraction = np.clip((distance - 1.5) / 2, 0, 1)
    alpha = (fraction * fraction * (3 - 2 * fraction))[:, None]
    reflected = _sample(original, sampled)
    expected = original.copy()
    expected[covered] = _encode(_linear(original)[covered] * (1 - alpha) + reflected * alpha)
    assert np.array_equal(actual, expected)
    assert np.any(distance > 3.5)
    assert np.array_equal(actual[covered][distance > 3.5], _encode(reflected[distance > 3.5]))
    assert np.array_equal(actual[covered][distance <= 1.5], original[covered][distance <= 1.5])
    assert np.any(actual[covered] != original[covered])
    assert np.array_equal(actual[~covered], original[~covered])
    assert path.read_bytes() == source_bytes and report == before
    assert receipt['filled_texels'] == int(covered.sum())
    assert receipt['changed_texels'] == int(np.any(actual != original, axis=-1).sum())
    assert receipt['output_sha256'] == _sha(destination)
    assert receipt['source_image_unchanged'] and receipt['outside_socket_texels_exact']
    assert len(receipt['sockets']) == 1


def test_boundary_bilinear_samples_match_the_retained_exterior_texture(tmp_path):
    path, original, report = _input(tmp_path)
    destination = tmp_path / 'authored-lids.png'
    extend_periocular_texture(path, _sha(path), report, destination)
    actual = np.asarray(Image.open(destination))
    polygon = np.asarray(report['parts'][0]['extension']['source_boundary_uv'])
    t = np.linspace(.01, .99, 71)[:, None]
    boundary = np.concatenate([a + t * (b - a) for a, b in zip(polygon, np.roll(polygon, -1, axis=0))])
    error = np.max(np.abs(_sample(actual, boundary) - _sample(original, boundary)))
    assert error == 0, 'Distinct lid and exterior atlases disagree at their common bilinear boundary: ' + str(error)


@pytest.mark.parametrize('change', [
    'centre_shape', 'polygon_shape', 'outside_image', 'outside_kernel',
    'self_intersection', 'degenerate_edge', 'zero_scale', 'nan_scale',
])
def test_malformed_socket_bounds_fail_without_creating_or_changing_images(tmp_path, change):
    path, _, report = _input(tmp_path)
    extension = report['parts'][0]['extension']
    report['parts'] = [report['parts'][0]]
    if change == 'centre_shape':
        extension['kernel_centre_uv'] = [.5]
    elif change == 'polygon_shape':
        extension['source_boundary_uv'] = [.3, .4, .5]
    elif change == 'outside_image':
        extension['source_boundary_uv'][0][0] = -.1
    elif change == 'outside_kernel':
        extension['kernel_centre_uv'] = [.8, .5]
        extension['inner_scale'] = .9
    elif change == 'self_intersection':
        angles = np.arange(5) * (2 * np.pi / 5)
        vertices = .5 + .13 * np.column_stack((np.cos(angles), np.sin(angles)))
        extension['source_boundary_uv'] = vertices[[0, 2, 4, 1, 3]].tolist()
    elif change == 'degenerate_edge':
        extension['source_boundary_uv'][1] = extension['source_boundary_uv'][0]
    elif change == 'zero_scale':
        extension['inner_scale'] = 0
    else:
        extension['inner_scale'] = float('nan')
    before = path.read_bytes(); destination = tmp_path / 'rejected.png'
    with pytest.raises(ValueError, match='bounds|socket|polygon|fan|kernel|simple'):
        extend_periocular_texture(path, _sha(path), report, destination)
    assert path.read_bytes() == before and not destination.exists()


def _rectangular_input(root):
    y, x = np.mgrid[:128, :128]
    pixels = np.stack((120+x//2, 80+y//3, 60+(x+y)//6), axis=-1).astype(np.uint8)
    inside_eye = (((x+.5)/128-.5)/.12)**2 + (((y+.5)/128-.5)/.06)**2 < .7**2
    pixels[inside_eye] = [4, 8, 12]
    path = root/'retained-photo.png'
    Image.fromarray(pixels).save(path)
    parameter = np.linspace(0, 1, 17)
    upper = np.column_stack((.38+.24*parameter, .5-.06*np.sin(parameter*np.pi)))
    lower = np.column_stack((.38+.24*parameter, .5+.06*np.sin(parameter*np.pi)))
    upper[[0, -1], 1] = lower[[0, -1], 1] = .5
    polygon = np.vstack((upper, lower[-2:0:-1]))
    charts, parts = [], []
    for number, (kind, curve) in enumerate((('upper', upper), ('lower', lower))):
        chart = {'part_id': kind, 'eye_id': 'left', 'lid_kind': kind,
                 'origin_pixels': [176, 16+number*65], 'span_pixels': [256, 32], 'gutter_pixels': 4}
        charts.append(chart)
        parts.append({'part_id': kind, 'eye_id': 'left', 'lid_kind': kind,
                      'extension': {'kernel_centre_uv': [.5, .5], 'source_boundary_uv': polygon.tolist()},
                      'texture_recipe': {'attachment_uv': curve.tolist(), 'coordinate_packing': copy.deepcopy(chart),
                                         'source_collar': {'retained_collar_uv_corners_float32': [[[.125, .125], [.25, .125], [.125, .25]]]}}})
    report = {'schema': 'imaginery.makehuman-appearance-coordinates.v2', 'parts': parts,
              'lid_atlas_layout': {'schema': 'imaginery.periocular-rectangular-layout.v2',
                  'source_dimensions': [128, 128], 'atlas_dimensions': [512, 512],
                  'source_block_origin_pixels': [16, 16], 'source_block_gutter_pixels': 4,
                  'source_block_rescaled': False, 'charts': charts,
                  'donor_minimum_distance_pixels': 8., 'donor_radial_depth_pixels': 4.,
                  'boundary_transition_radial_fraction': .25, 'contact_blend_start_radial_fraction': .25},
              'donor_skin_support': {'uv_corners': [[[0., 0.], [1., 0.], [0., 1.]], [[1., 0.], [1., 1.], [0., 1.]]]}}
    return path, pixels, report


def test_rectangular_atlas_keeps_source_pixels_and_gutters_and_samples_exterior_skin(tmp_path):
    path, original, report = _rectangular_input(tmp_path)
    before = path.read_bytes(); recipe_before = copy.deepcopy(report)
    target = tmp_path/'authored.png'
    receipt = extend_periocular_texture(path, _sha(path), report, target)
    actual = np.asarray(Image.open(target))
    np.testing.assert_array_equal(actual[16:144, 16:144], original)
    np.testing.assert_array_equal(actual[12:148, 12:148], np.pad(original, ((4, 4), (4, 4), (0, 0)), mode='edge'))
    for chart in report['lid_atlas_layout']['charts']:
        x, y = chart['origin_pixels']; sx, sy = chart['span_pixels']; g = chart['gutter_pixels']
        core = actual[y:y+sy+1, x:x+sx+1]
        np.testing.assert_array_equal(actual[y-g:y+sy+g+1, x-g:x+sx+g+1],
                                      np.pad(core, ((g, g), (g, g), (0, 0)), mode='edge'))
    # At the middle of the inner contact both charts use the same average of
    # exterior source skin, twelve source texels beyond their own attachment.
    uv = np.array([[.5, .44-12/128], [.5, .56+12/128]])
    expected = _encode(_sample(original, uv).mean(0))
    for chart in report['lid_atlas_layout']['charts']:
        x, y = chart['origin_pixels']
        np.testing.assert_array_equal(actual[y+32, x+128], expected)
    assert not np.array_equal(expected, original[64, 64])
    assert receipt['source_block_texels_exact'] and receipt['source_block_rescaled'] is False
    assert receipt['donor_filter_texels_inside_socket'] == 0
    assert receipt['donor_filter_texels_supported_by_source_skin']
    assert receipt['source_sha256'] == _sha(path) and receipt['output_sha256'] == _sha(target)
    assert before == path.read_bytes() and report == recipe_before


def test_rectangular_boundary_filter_samples_and_shared_contacts_are_measured(tmp_path):
    path, original, report = _rectangular_input(tmp_path)
    target = tmp_path/'authored.png'
    receipt = extend_periocular_texture(path, _sha(path), report, target)
    actual = np.asarray(Image.open(target))
    q = np.linspace(0, 1, 2003)
    samples = {}
    for part, chart in zip(report['parts'], report['lid_atlas_layout']['charts']):
        points = np.asarray(part['texture_recipe']['attachment_uv'])
        u = q*(len(points)-1)
        low = np.minimum(np.floor(u).astype(int), len(points)-2)
        t = (u-low)[:, None]
        source_uv = points[low]*(1-t)+points[low+1]*t
        origin = np.asarray(chart['origin_pixels'])+.5
        boundary_uv = (origin+np.column_stack((q*256, np.zeros(len(q)))))/512
        error = np.max(np.abs(_sample(actual, boundary_uv)-_sample(original, source_uv)))
        assert error < .012
        samples[part['lid_kind']] = {
            'contact': _sample(actual, (origin+np.column_stack((q*256, np.full(len(q), 32))))/512),
            'left': _sample(actual, (origin+np.column_stack((np.zeros(len(q)), q*32)))/512),
            'right': _sample(actual, (origin+np.column_stack((np.full(len(q), 256), q*32)))/512)}
    for side in ('contact', 'left', 'right'):
        np.testing.assert_allclose(samples['upper'][side], samples['lower'][side], rtol=0, atol=.00000000000001)
    assert all(row['collar_corner_max_linear_rgb_error'] == 0 for row in receipt['attachment_and_collar_samples'])
    assert receipt['coupled_boundary_samples'][0]['contact_max_linear_rgb_error'] == 0
    assert receipt['coupled_boundary_samples'][0]['canthi_max_linear_rgb_error'] == 0


@pytest.mark.parametrize('change', ['source_dimensions', 'chart_overlap', 'unsupported_donor', 'socket_donor', 'unpaired_chart'])
def test_rectangular_bad_ownership_or_filter_support_rejected_without_output(tmp_path, change):
    path, _, report = _rectangular_input(tmp_path)
    layout = report['lid_atlas_layout']
    if change == 'source_dimensions':
        layout['source_dimensions'] = [64, 64]
    elif change == 'chart_overlap':
        layout['charts'][1]['origin_pixels'] = layout['charts'][0]['origin_pixels'][:]
        report['parts'][1]['texture_recipe']['coordinate_packing'] = copy.deepcopy(layout['charts'][1])
    elif change == 'unsupported_donor':
        report['donor_skin_support']['uv_corners'] = [[[0., 0.], [.1, 0.], [0., .1]]]
    elif change == 'socket_donor':
        for part in report['parts']:
            part['extension']['source_boundary_uv'] = [[0., 0.], [1., 0.], [1., 1.], [0., 1.]]
    else:
        report['parts'].pop()
        layout['charts'].pop()
    before = path.read_bytes(); destination = tmp_path/'rejected.png'
    with pytest.raises(ValueError, match='dimensions|overlap|outside retained|socket polygon|matched upper'):
        extend_periocular_texture(path, _sha(path), report, destination)
    assert path.read_bytes() == before and not destination.exists()
