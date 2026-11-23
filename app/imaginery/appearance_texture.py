"""Declared periocular skin extension for newly authored eyelid tissue.

The input photographic atlas remains immutable. V1 reflects source skin into
its socket chart. Opt-in V2 keeps a pixel-exact source block and authors separate
rectangular tissue charts from admitted exterior skin donors. These are texture
authorship operations, not measurements of the newly created tissue.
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
    if adapter_report.get('schema') == 'imaginery.makehuman-appearance-coordinates.v2':
        return _rectangular_periocular_texture(source_path, expected_sha256, adapter_report, destination)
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


def _decode(pixels):
    encoded = np.asarray(pixels, float) / 255
    return np.where(encoded <= .04045, encoded / 12.92, ((encoded + .055) / 1.055) ** 2.4)


def _encode(values):
    values = np.where(values <= .0031308, values * 12.92, 1.055 * values ** (1 / 2.4) - .055)
    return np.clip(np.rint(values * 255), 0, 255).astype(np.uint8)


def _curve_at(curve, parameter):
    coordinate = np.asarray(parameter, float) * (len(curve) - 1)
    low = np.minimum(np.floor(coordinate).astype(int), len(curve) - 2)
    fraction = (coordinate - low)[..., None]
    return curve[low] * (1 - fraction) + curve[low + 1] * fraction


def _inside_polygon(points, polygon):
    inside = np.zeros(len(points), dtype=bool)
    x, y = points.T
    for first, second in zip(polygon, np.roll(polygon, -1, axis=0)):
        if first[1] == second[1]:
            continue
        crosses = (first[1] > y) != (second[1] > y)
        at_x = (second[0] - first[0]) * (y - first[1]) / (second[1] - first[1]) + first[0]
        inside ^= crosses & (x < at_x)
    return inside


def _supported_points(points, triangles):
    covered = np.zeros(len(points), dtype=bool)
    for triangle in triangles:
        candidates = np.flatnonzero(~covered & (points >= triangle.min(0) - .0000000001).all(1)
                                   & (points <= triangle.max(0) + .0000000001).all(1))
        if not len(candidates):
            continue
        matrix = (triangle[1:] - triangle[0]).T
        if abs(np.linalg.det(matrix)) <= .00000000000001:
            continue
        weights = (points[candidates] - triangle[0]) @ np.linalg.inv(matrix).T
        covered[candidates] = (weights >= -.0000001).all(1) & (weights.sum(1) <= 1.0000001)
    return covered


def _rectangular_periocular_texture(source_path, expected_sha256, adapter_report, destination):
    """Author declared new tissue in separate charts, never in the eye photo."""
    source_path, destination = Path(source_path), Path(destination)
    if not source_path.is_file() or _sha(source_path) != expected_sha256:
        raise ValueError('Periocular source image is absent or changed')
    if destination.exists():
        raise ValueError('Keep the existing authored atlas and use a new destination')
    with Image.open(source_path) as image:
        if image.mode != 'RGB':
            raise ValueError('Periocular extension currently admits opaque RGB source atlases')
        original = np.asarray(image).copy()
    height, width = original.shape[:2]
    layout = adapter_report.get('lid_atlas_layout', {})
    if (layout.get('schema') != 'imaginery.periocular-rectangular-layout.v2'
            or layout.get('source_dimensions') != [width, height]
            or layout.get('source_block_rescaled') is not False):
        raise ValueError('Periocular atlas recipe differs from the retained source image dimensions')
    dimensions = np.asarray(layout.get('atlas_dimensions', []))
    origin = np.asarray(layout.get('source_block_origin_pixels', []))
    gutter = layout.get('source_block_gutter_pixels')
    if (dimensions.shape != (2,) or dimensions.dtype.kind not in 'iu'
            or dimensions[0] != dimensions[1] or dimensions[0] < 2 or dimensions[0] > 4096
            or int(dimensions[0]) & (int(dimensions[0]) - 1)
            or origin.shape != (2,) or origin.dtype.kind not in 'iu'
            or type(gutter) is not int or gutter < 2):
        raise ValueError('Periocular atlas recipe has invalid dimensions or source gutter')
    size = int(dimensions[0])
    output = np.zeros((size, size, 3), np.uint8)
    occupied = np.zeros((size, size), dtype=bool)
    sx, sy = map(int, origin)
    if sx < gutter or sy < gutter or sx + width + gutter > size or sy + height + gutter > size:
        raise ValueError('Periocular source block and gutter leave the atlas')
    output[sy-gutter:sy+height+gutter, sx-gutter:sx+width+gutter] = np.pad(original, ((gutter, gutter), (gutter, gutter), (0, 0)), mode='edge')
    occupied[sy-gutter:sy+height+gutter, sx-gutter:sx+width+gutter] = True
    support = np.asarray(adapter_report.get('donor_skin_support', {}).get('uv_corners', []), float)
    if (support.ndim != 3 or support.shape[1:] != (3, 2) or not len(support)
            or not np.isfinite(support).all() or np.any(support < 0) or np.any(support > 1)):
        raise ValueError('Periocular donors need retained source skin triangle support')
    source_size = np.array([width, height], float)
    linear = _decode(original)
    parts = {part['part_id']: part for part in adapter_report.get('parts', []) if part.get('extension')}
    charts = layout.get('charts', [])
    if (not charts or len(parts) != len(charts)
            or len({chart.get('part_id') for chart in charts}) != len(charts)
            or {chart.get('part_id') for chart in charts} != set(parts)):
        raise ValueError('Periocular atlas needs every declared paired tissue chart exactly once')
    donor_distance = float(layout.get('donor_minimum_distance_pixels', 0))
    donor_depth = float(layout.get('donor_radial_depth_pixels', -1))
    boundary_fraction = float(layout.get('boundary_transition_radial_fraction', 0))
    contact_start = float(layout.get('contact_blend_start_radial_fraction', -1))
    if (not np.isfinite([donor_distance, donor_depth, boundary_fraction, contact_start]).all()
            or donor_distance < 2 or donor_depth < 0 or not 0 < boundary_fraction <= 1
            or not 0 <= contact_start < 1):
        raise ValueError('Periocular donor and tissue blend parameters are invalid')
    pairs, polygons = {}, []
    for part in parts.values():
        eye, kind = part.get('eye_id'), part.get('lid_kind')
        curve = np.asarray(part.get('texture_recipe', {}).get('attachment_uv', []), float)
        centre = np.asarray(part['extension'].get('kernel_centre_uv', []), float)
        polygon = np.asarray(part['extension'].get('source_boundary_uv', []), float)
        if (kind not in {'upper', 'lower'} or curve.ndim != 2 or curve.shape[1:] != (2,)
                or len(curve) < 3 or centre.shape != (2,) or polygon.ndim != 2 or polygon.shape[1:] != (2,) or len(polygon) < 3
                or not np.isfinite(curve).all() or not np.isfinite(centre).all() or not np.isfinite(polygon).all()
                or np.any(curve < 0) or np.any(curve > 1) or np.any(polygon < 0) or np.any(polygon > 1)
                or np.any(np.linalg.norm((curve-centre)*source_size, axis=1) <= .000001)):
            raise ValueError('Periocular paired attachment curves or source socket are invalid')
        pair = pairs.setdefault(eye, {})
        if kind in pair:
            raise ValueError('Periocular eye has duplicate tissue ownership')
        pair[kind] = {'curve': curve.copy(), 'centre': centre, 'polygon': polygon, 'part_id': part['part_id']}
        if kind == 'upper':
            polygons.append(polygon)
    for pair in pairs.values():
        if set(pair) != {'upper', 'lower'}:
            raise ValueError('Periocular texture needs matched upper and lower tissue charts')
        upper, lower = pair['upper'], pair['lower']
        if (upper['curve'].shape != lower['curve'].shape
                or not np.array_equal(upper['centre'], lower['centre'])
                or not np.array_equal(upper['polygon'], lower['polygon'])
                or not np.allclose(upper['curve'][[0, -1]], lower['curve'][[0, -1]], rtol=0, atol=.0000001)):
            raise ValueError('Periocular shared canthi or source socket correspondence differs')
        lower['curve'][[0, -1]] = upper['curve'][[0, -1]]
        expected_polygon = np.vstack((upper['curve'], lower['curve'][-2:0:-1]))
        if (upper['polygon'].shape != expected_polygon.shape
                or not np.allclose(upper['polygon'], expected_polygon, rtol=0, atol=.0000001)):
            raise ValueError('Periocular source socket polygon differs from its paired attachment curves')
        edges = np.roll(expected_polygon, -1, axis=0) - expected_polygon
        cross = lambda a, b: a[..., 0]*b[..., 1]-a[..., 1]*b[..., 0]
        orientation = np.sign(np.sum(cross(expected_polygon, np.roll(expected_polygon, -1, axis=0))))
        if not orientation or np.any(orientation*cross(edges, upper['centre']-expected_polygon) <= .000000000001):
            raise ValueError('Periocular source socket centre is outside its strict visibility kernel')

    donor_pixels = set()
    donor_bounds = [np.ones(2), np.zeros(2)]

    def donor(entry, q, radial):
        boundary = _curve_at(entry['curve'], q)
        direction = (boundary - entry['centre']) * source_size
        direction = direction / np.linalg.norm(direction, axis=-1, keepdims=True)
        uv = boundary + direction * (donor_distance + donor_depth * np.asarray(radial)[..., None]) / source_size
        if not np.isfinite(uv).all() or np.any(uv < 0) or np.any(uv > 1):
            raise ValueError('Periocular skin donor leaves the retained source atlas')
        flat = uv.reshape(-1, 2)
        donor_bounds[0] = np.minimum(donor_bounds[0], flat.min(0))
        donor_bounds[1] = np.maximum(donor_bounds[1], flat.max(0))
        pixels = flat * source_size - .5
        low = np.floor(pixels).astype(int)
        for offset in ([0, 0], [0, 1], [1, 0], [1, 1]):
            donor_pixels.update(map(tuple, np.unique(np.clip(low + offset, [0, 0], source_size.astype(int)-1), axis=0)))
        return _sample(linear, flat).reshape(uv.shape[:-1] + (3,))

    receipts = []
    for chart in charts:
        part = parts[chart['part_id']]
        if (part['eye_id'] != chart.get('eye_id') or part['lid_kind'] != chart.get('lid_kind')
                or part['texture_recipe'].get('coordinate_packing') != chart):
            raise ValueError('Periocular chart differs from its coordinate owner')
        coordinate = np.asarray(chart.get('origin_pixels', []))
        span = np.asarray(chart.get('span_pixels', []))
        padding = chart.get('gutter_pixels')
        if (coordinate.shape != (2,) or coordinate.dtype.kind not in 'iu'
                or span.shape != (2,) or span.dtype.kind not in 'iu' or np.any(span < 16)
                or type(padding) is not int or padding < 2):
            raise ValueError('Periocular tissue chart has invalid dimensions or filter gutter')
        x, y = map(int, coordinate); arc_span, radial_span = map(int, span)
        left, top = x-padding, y-padding
        right, bottom = x+arc_span+1+padding, y+radial_span+1+padding
        if (left < 0 or top < 0 or right > size or bottom > size
                or occupied[top:bottom, left:right].any()):
            raise ValueError('Periocular charts or gutters overlap or leave the atlas')
        q = np.clip(np.arange(-padding, arc_span+1+padding) / arc_span, 0, 1)
        r = np.clip(np.arange(-padding, radial_span+1+padding) / radial_span, 0, 1)
        pair = pairs[part['eye_id']]
        entry = pair[part['lid_kind']]
        attachment = _sample(linear, _curve_at(entry['curve'], q))
        own_skin = donor(entry, np.broadcast_to(q[None], (len(r), len(q))), r[:, None])
        contact = (donor(pair['upper'], q, 1.) + donor(pair['lower'], q, 1.)) * .5
        a = np.clip(r / boundary_fraction, 0, 1)
        a = (a*a*(3-2*a))[:, None, None]
        b = np.clip((r-contact_start)/(1-contact_start), 0, 1)
        b = (b*b*(3-2*b))[:, None, None]
        values = ((1-a)*attachment[None] + a*own_skin)*(1-b) + b*contact[None]
        output[top:bottom, left:right] = _encode(values)
        occupied[top:bottom, left:right] = True
        receipts.append({'part_id': part['part_id'], 'eye_id': part['eye_id'], 'lid_kind': part['lid_kind'],
                         'core_bounds_pixels': [x, y, x+arc_span+1, y+radial_span+1],
                         'padded_bounds_pixels': [left, top, right, bottom],
                         'gutter_pixels': padding, 'arc_span_pixels': arc_span, 'radial_span_pixels': radial_span})

    # Validate the actual four-texel donor footprints, not merely their centre
    # coordinates. Copying an eye-hole texel into new tissue is rejected.
    pixels = np.asarray(sorted(donor_pixels), int)
    donor_uv = (pixels+.5)/source_size
    if any(_inside_polygon(donor_uv, polygon).any() for polygon in polygons):
        raise ValueError('Periocular skin donor filter footprint enters a source eye socket')
    if not _supported_points(donor_uv, support).all():
        raise ValueError('Periocular donor filter footprint is outside retained source skin triangles')
    if not np.array_equal(output[sy:sy+height, sx:sx+width], original):
        raise ValueError('Periocular atlas changed its retained source pixel block')

    atlas_linear = _decode(output)
    seam_receipts = []
    chart_by_id = {chart['part_id']: chart for chart in charts}
    for identifier, part in parts.items():
        chart = chart_by_id[identifier]
        q = np.linspace(0, 1, 4097)
        curve = np.asarray(part['texture_recipe']['attachment_uv'], float)
        source_samples = _sample(linear, _curve_at(curve, q))
        uv = (np.asarray(chart['origin_pixels'])+.5+np.column_stack((q*chart['span_pixels'][0], np.zeros(len(q))))) / size
        error = float(np.max(np.abs(_sample(atlas_linear, uv.astype('<f4')) - source_samples)))
        if error > .012:
            raise ValueError('Periocular attachment colour sampling exceeds the declared linear RGB error bound')
        collar = np.asarray(part['texture_recipe']['source_collar']['retained_collar_uv_corners_float32'], '<f4').reshape(-1, 2)
        atlas_collar = ((collar.astype(float)*source_size+origin)/size).astype('<f4')
        collar_error = float(np.max(np.abs(_sample(atlas_linear, atlas_collar) - _sample(linear, collar))))
        seam_receipts.append({'part_id': identifier, 'attachment_probe_count': len(q),
                              'attachment_max_linear_rgb_error': error, 'attachment_linear_rgb_error_bound': .012,
                              'collar_corner_max_linear_rgb_error': collar_error})
    coupled = []
    for eye, pair in pairs.items():
        upper, lower = [chart_by_id[pair[kind]['part_id']] for kind in ('upper', 'lower')]
        q = np.linspace(0, 1, 4097)
        def chart_sample(chart, q, r):
            parameters = np.column_stack((np.broadcast_to(q, (4097,)), np.broadcast_to(r, (4097,))))
            uv = (np.asarray(chart['origin_pixels'])+.5+parameters*np.asarray(chart['span_pixels']))/size
            return _sample(atlas_linear, uv.astype('<f4'))
        contact_error = float(np.max(np.abs(chart_sample(upper, q, 1.)-chart_sample(lower, q, 1.))))
        canthi_error = max(float(np.max(np.abs(chart_sample(upper, edge, q)-chart_sample(lower, edge, q)))) for edge in (0., 1.))
        if contact_error or canthi_error:
            raise ValueError('Periocular coupled chart boundaries disagree under their stored bilinear filter')
        coupled.append({'eye_id': eye, 'contact_max_linear_rgb_error': contact_error,
                        'canthi_max_linear_rgb_error': canthi_error, 'probes_per_boundary': len(q)})
    if _sha(source_path) != expected_sha256:
        raise ValueError('Periocular source image changed during texture authorship')
    destination.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(output, mode='RGB').save(destination, format='PNG')
    return {'schema': 'imaginery.authored-periocular-texture.v2', 'implementation_sha256': _sha(__file__),
            'source_sha256': expected_sha256, 'output_sha256': _sha(destination), 'dimensions': [size, size],
            'method': 'separate rectangular tissue charts from supported exterior skin donors, coupled at canthi and inner contacts in linear RGB',
            'authorship': 'Synthesized appearance of newly authored lid tissue, not an observed photograph of that tissue',
            'source_image_unchanged': True, 'source_block_texels_exact': True, 'source_block_rescaled': False,
            'source_block_origin_pixels': origin.tolist(), 'source_dimensions': [width, height],
            'source_block_gutter_pixels': gutter, 'source_block_gutter_method': 'exact edge texel replication',
            'donor_filter_texels': len(donor_pixels), 'donor_filter_texels_supported_by_source_skin': True,
            'donor_filter_texels_inside_socket': 0, 'donor_uv_bounds': [value.tolist() for value in donor_bounds],
            'donor_minimum_distance_pixels': donor_distance, 'donor_radial_depth_pixels': donor_depth,
            'boundary_transition_radial_fraction': boundary_fraction, 'contact_blend_start_radial_fraction': contact_start,
            'boundary_equality_scope': 'Source block texels exact; collar coordinate and attachment filtering errors measured; coupled canthus/contact samples exact at retained probes',
            'charts': receipts, 'attachment_and_collar_samples': seam_receipts, 'coupled_boundary_samples': coupled}
