"""Editable, ordered material strokes in a retained metric surface domain.

Stroke radius and path coordinates belong to the material chart, not geodesic
or world space. All faces of the named part using the same chart coordinates
sample the same paint. Colour targets are linear texture-channel values before
the existing material texture factors; roughness is linear. Normal maps and
other material channels remain unchanged.

An existing texture is painted at its original dimensions and with its original
sampling transform. Repeated domains must fit one image tile. A clamped domain
may extend beyond its image when every stroke has continuous support inside the
image's half-texel border, leaving the clamped exterior unchanged. Independently
painting aliased samples requires a common-chart bake. Source images and source
materials are never overwritten.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import tempfile

import numpy as np
from PIL import Image


SCHEMA = 'imaginery.surface-paint-material.v051'
VERSION = 1
MAX_STROKES = 256
MAX_PATH_POINTS = 1024
MAX_TOTAL_POINTS = 8192
MAX_PIXELS = 16777216
UV_TILE_TOLERANCE = 8 * float(np.finfo(np.float32).eps)
CHANNELS = ('base_color', 'roughness')
_TEXTURE_KEYS = {'path', 'uv_scale', 'uv_offset', 'uv_rotation', 'filter', 'wrap',
                 'color_space', 'sha256', 'normal_convention', 'normal_source_sha256'}
_KEY_FIELDS = ('schema', 'version', 'implementation_sha256', 'source_material',
               'strokes', 'domain_id', 'domain_bounds_m', 'source_images', 'plans', 'parents')


class SurfacePaintError(ValueError):
    """A stroke or material cannot satisfy the retained chart contract."""


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                      allow_nan=False).encode('utf-8')


def _digest(value):
    return hashlib.sha256(_json(value)).hexdigest()


def _hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _number(value, name, *, lower=None, upper=None):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise SurfacePaintError(name + ' must be a finite number')
    value = float(value)
    if not math.isfinite(value) or lower is not None and value < lower or upper is not None and value > upper:
        raise SurfacePaintError(name + ' is outside its finite range')
    return value


def _vector(value, name, count=2, *, lower=None, upper=None):
    if not isinstance(value, (list, tuple)) or len(value) != count:
        raise SurfacePaintError(name + ' requires ' + str(count) + ' coordinates')
    return [_number(v, name, lower=lower, upper=upper) for v in value]


def _identifier(value, name, maximum=128):
    if not isinstance(value, str) or not value or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise SurfacePaintError(name + ' requires a bounded nonempty string')
    return value


def validate_strokes(strokes):
    """Validate and normalize a stack without changing any input or file."""
    if not isinstance(strokes, list) or len(strokes) > MAX_STROKES:
        raise SurfacePaintError('strokes must be a list of at most 256 entries')
    result, seen, count = [], set(), 0
    allowed = {'stroke_id', 'uv_path_m', 'radius_m', 'opacity', 'falloff', *CHANNELS}
    for stroke in strokes:
        if not isinstance(stroke, dict) or set(stroke) - allowed:
            raise SurfacePaintError('Unknown surface stroke fields')
        identity = _identifier(stroke.get('stroke_id'), 'stroke_id')
        if identity in seen:
            raise SurfacePaintError('Surface stroke IDs must be unique')
        seen.add(identity)
        path = stroke.get('uv_path_m')
        if not isinstance(path, list) or not 1 <= len(path) <= MAX_PATH_POINTS:
            raise SurfacePaintError('uv_path_m requires one to 1024 chart points')
        path = [_vector(p, 'uv_path_m', lower=-1000000, upper=1000000) for p in path]
        count += len(path)
        if count > MAX_TOTAL_POINTS:
            raise SurfacePaintError('The stroke stack exceeds 8192 path points')
        radius = _number(stroke.get('radius_m'), 'radius_m', lower=0, upper=1000000)
        if radius == 0:
            raise SurfacePaintError('radius_m must be positive')
        opacity = _number(stroke.get('opacity', 1), 'opacity', lower=0, upper=1)
        if stroke.get('falloff', 'smoothstep') != 'smoothstep':
            raise SurfacePaintError('Surface strokes require smoothstep falloff')
        row = {'stroke_id': identity, 'uv_path_m': path, 'radius_m': radius,
               'opacity': opacity, 'falloff': 'smoothstep'}
        if 'base_color' in stroke:
            row['base_color'] = _vector(stroke['base_color'], 'base_color', 3, lower=0, upper=1)
        if 'roughness' in stroke:
            row['roughness'] = _number(stroke['roughness'], 'roughness', lower=0, upper=1)
        if not set(CHANNELS).intersection(row):
            raise SurfacePaintError('A stroke requires base_color or roughness')
        result.append(row)
    return result


def apply_stroke_operations(existing, operations):
    """Apply ordered add/replace/remove requests to a private validated copy."""
    result = validate_strokes(existing)
    if not isinstance(operations, list) or not 1 <= len(operations) <= MAX_STROKES:
        raise SurfacePaintError('operations requires one to 256 entries')
    for operation in operations:
        if not isinstance(operation, dict):
            raise SurfacePaintError('Surface stroke operation must be an object')
        op = operation.get('op')
        if op in {'add', 'replace'}:
            if set(operation) != {'op', 'stroke'}:
                raise SurfacePaintError('Add/replace requires exactly op and stroke')
            stroke = validate_strokes([operation['stroke']])[0]
            indices = [i for i, row in enumerate(result) if row['stroke_id'] == stroke['stroke_id']]
            if op == 'add':
                if indices:
                    raise SurfacePaintError('Cannot add an existing stroke ID')
                result.append(stroke)
            else:
                if not indices:
                    raise SurfacePaintError('Cannot replace a missing stroke ID')
                result[indices[0]] = stroke
        elif op == 'remove':
            if set(operation) != {'op', 'stroke_id'}:
                raise SurfacePaintError('Remove requires exactly op and stroke_id')
            identity = _identifier(operation['stroke_id'], 'stroke_id')
            indices = [i for i, row in enumerate(result) if row['stroke_id'] == identity]
            if not indices:
                raise SurfacePaintError('Cannot remove a missing stroke ID')
            del result[indices[0]]
        else:
            raise SurfacePaintError('Unknown surface stroke operation')
        result = validate_strokes(result)
    return result


def stroke_mask(stroke, u, v):
    """Evaluate the compact analytic mask at arbitrary material coordinates."""
    stroke = validate_strokes([stroke])[0]
    u, v = np.broadcast_arrays(np.asarray(u, dtype=np.float64), np.asarray(v, dtype=np.float64))
    if not np.isfinite(u).all() or not np.isfinite(v).all():
        raise SurfacePaintError('Mask samples must be finite')
    path = np.asarray(stroke['uv_path_m'], dtype=float)
    distances = np.hypot(u - path[0, 0], v - path[0, 1])
    for a, b in zip(path[:-1], path[1:]):
        delta = b - a
        length2 = float(delta @ delta)
        if length2 == 0:
            d = np.hypot(u - a[0], v - a[1])
        else:
            t = np.clip(((u - a[0]) * delta[0] + (v - a[1]) * delta[1]) / length2, 0, 1)
            d = np.hypot(u - a[0] - t * delta[0], v - a[1] - t * delta[1])
        distances = np.minimum(distances, d)
    t = np.zeros_like(distances)
    inside = distances < stroke['radius_m']
    t[inside] = 1 - distances[inside] / stroke['radius_m']
    return stroke['opacity'] * t * t * (3 - 2 * t)


def _bounds(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise SurfacePaintError('domain_bounds_m requires lower and upper UV pairs')
    result = [_vector(row, 'domain_bounds_m', lower=-1000000, upper=1000000) for row in value]
    if any(result[1][i] <= result[0][i] for i in range(2)):
        raise SurfacePaintError('Surface paint requires a nondegenerate 2D domain')
    return result


def _dimensions(value):
    value = [value, value] if type(value) is int else value
    if not isinstance(value, (list, tuple)) or len(value) != 2 or any(type(v) is not int or v < 8 or v > 16384 for v in value):
        raise SurfacePaintError('Paint resolution requires two integers between 8 and 16384')
    if value[0] * value[1] > MAX_PIXELS:
        raise SurfacePaintError('Surface paint exceeds the 16 megapixel allocation profile')
    return list(value)


def _texture_spec(value):
    result = {'path': value} if isinstance(value, str) else copy.deepcopy(value)
    if not isinstance(result, dict) or set(result) - _TEXTURE_KEYS or not isinstance(result.get('path'), str) or not result['path']:
        raise SurfacePaintError('Texture needs a path and supported native texture properties')
    return result


def _decode(path):
    if path.suffix.lower() in {'.exr', '.hdr', '.pfm'}:
        import mitsuba as mi
        bitmap = mi.Bitmap(str(path))
        values = np.asarray(bitmap.convert(bitmap.pixel_format(), mi.Struct.Type.Float32, False)).copy()
        if values.ndim == 3 and values.shape[2] == 1:
            values = values[..., 0]
        mode, maximum = 'float', 1.
    else:
        with Image.open(path) as image:
            if image.width * image.height > MAX_PIXELS:
                raise SurfacePaintError('Texture exceeds the bounded pixel allocation profile')
            if image.mode in {'P', 'LA'}:
                image = image.convert('RGBA')
            elif image.mode not in {'L', 'RGB', 'RGBA', 'I', 'I;16', 'I;16L', 'I;16B', 'F'}:
                image = image.convert('RGB')
            values = np.asarray(image).copy()
        if values.dtype.kind == 'f':
            values = values.astype('<f4'); mode, maximum = 'float', 1.
        elif values.dtype.itemsize > 1:
            if values.min(initial=0) < 0 or values.max(initial=0) > 65535:
                raise SurfacePaintError('Integer texture values must fit unsigned 16-bit channels')
            values = values.astype('<u2'); mode, maximum = 'uint16', 65535.
        else:
            values = values.astype('uint8'); mode, maximum = 'uint8', 255.
    if values.ndim not in (2, 3) or values.ndim == 3 and values.shape[2] not in (3, 4):
        raise SurfacePaintError('Paint textures require scalar, RGB or RGBA channels')
    if values.shape[0] * values.shape[1] > MAX_PIXELS or not np.isfinite(values).all() or values.min(initial=0) < 0:
        raise SurfacePaintError('Texture exceeds the finite nonnegative bounded pixel profile')
    if mode == 'uint16' and values.ndim != 2:
        raise SurfacePaintError('16-bit multichannel paint requires a linear float texture')
    return {'pixels': values, 'dimensions': [values.shape[1], values.shape[0]], 'mode': mode, 'maximum': maximum}


def _mapping(material, spec, bounds, *, strokes, dimensions):
    scale = _vector(spec.get('uv_scale', material.get('texture_scale', [1, 1])), 'uv_scale')
    offset = _vector(spec.get('uv_offset', material.get('texture_offset', [0, 0])), 'uv_offset')
    if 0 in scale:
        raise SurfacePaintError('Painting requires an invertible texture UV scale')
    degrees = _number(spec.get('uv_rotation', 0), 'uv_rotation')
    angle = math.radians(degrees % 360)
    rotation = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
    matrix = rotation @ np.diag(scale)
    corners = np.array([[u, v] for u in [bounds[0][0], bounds[1][0]] for v in [bounds[0][1], bounds[1][1]]])
    mapped = corners @ matrix.T + offset
    if not np.isfinite(mapped).all():
        raise SurfacePaintError('Texture transform overflows the surface domain')
    wrap, filtering = spec.get('wrap', 'repeat'), spec.get('filter', 'bilinear')
    if wrap not in {'repeat', 'mirror', 'clamp'} or filtering not in {'nearest', 'bilinear'}:
        raise SurfacePaintError('Unsupported native texture wrap or filter')
    lower, upper = mapped.min(axis=0), mapped.max(axis=0)
    # Authored PLY/domain coordinates are Float32 metres. A boundary such as
    # 0.3 m can therefore map a few Float32 ULPs above its intended image edge.
    # This sub-texel tolerance is independent of the particular asset's units.
    tile = np.zeros(2) if wrap == 'clamp' else np.floor(lower + UV_TILE_TOLERANCE)
    if np.any(np.abs(tile) > 1000000000):
        raise SurfacePaintError('Texture tile exceeds the finite mapping profile')
    outside = np.any(lower < tile - UV_TILE_TOLERANCE) or np.any(upper > tile + 1 + UV_TILE_TOLERANCE)
    clamped_exterior = None
    if outside:
        if wrap != 'clamp':
            raise SurfacePaintError('Local paint requires the bounded domain in one texture tile; use an explicit common-chart bake for repeated aliasing')
        # Coordinates outside a clamped image sample its border texels. An
        # interior stroke remains representable without rebaking that domain
        # only when its full transformed support cannot affect those texels.
        # A circular radius maps to an ellipse: each row's norm gives the
        # exact axis-aligned support extent, including rotation/negative scale.
        margin = .5 / np.asarray(dimensions, dtype=float)
        extents = np.linalg.norm(matrix, axis=1)
        witnesses = []
        for stroke in strokes:
            path = np.asarray(stroke['uv_path_m'], dtype=float) @ matrix.T + offset
            radius = stroke['radius_m'] * extents
            support_min, support_max = path.min(axis=0) - radius, path.max(axis=0) + radius
            if (not np.isfinite(support_min).all() or not np.isfinite(support_max).all()
                    or np.any(support_min < margin) or np.any(support_max > 1 - margin)):
                raise SurfacePaintError('A stroke on an extended clamped domain must stay inside the image half-texel border; use an explicit common-chart bake for boundary aliasing')
            witnesses.append({'stroke_id': stroke['stroke_id'],
                              'support_min_uv': support_min.tolist(), 'support_max_uv': support_max.tolist()})
        clamped_exterior = {'policy': 'interior_continuous_support',
                            'half_texel_margin_uv': margin.tolist(), 'strokes': witnesses}
    try:
        inverse = np.linalg.inv(matrix)
    except np.linalg.LinAlgError as exc:
        raise SurfacePaintError('Painting requires an invertible texture mapping') from exc
    if not np.isfinite(inverse).all():
        raise SurfacePaintError('Texture inverse transform overflows the finite mapping profile')
    result = {'scale': scale, 'offset': offset, 'rotation': degrees, 'wrap': wrap,
            'filter': filtering, 'tile': tile.astype(int).tolist(),
            'tile_boundary_tolerance': UV_TILE_TOLERANCE,
            'matrix': matrix.tolist(), 'inverse': inverse.tolist()}
    if clamped_exterior is not None:
        result['clamped_exterior'] = clamped_exterior
    return result


def _prepare(material, root, strokes, domain_id, domain_bounds_m, resolution, *, fields_allowed, coordinate_map=None):
    if not isinstance(material, dict):
        raise SurfacePaintError('A source material object is required')
    try:
        _json(material)
    except (ValueError, TypeError, OverflowError) as exc:
        raise SurfacePaintError('Material must contain finite JSON values') from exc
    strokes = validate_strokes(strokes)
    domain_id = _identifier(domain_id, 'domain_id', 256)
    bounds, dimensions = _bounds(domain_bounds_m), _dimensions(resolution)
    mapping_bounds = bounds
    if coordinate_map is not None:
        if coordinate_map.get('domain_id') != domain_id:
            raise SurfacePaintError('Material-coordinate paint belongs to a different retained domain')
        coordinates = np.asarray(coordinate_map['uv_corners'], dtype=float).reshape(-1, 2)
        mapping_bounds = _bounds([coordinates.min(0).tolist(), coordinates.max(0).tolist()])
    root = Path(root).resolve()
    fields = bool(material.get('fields'))
    if fields and not isinstance(material['fields'], dict):
        raise SurfacePaintError('Procedural fields must be an object')
    if fields and not fields_allowed:
        raise SurfacePaintError('Compile procedural fields before baking surface paint')
    textures = material.get('textures', {})
    if not isinstance(textures, dict):
        raise SurfacePaintError('Material textures must be an object')
    inputs, decoded = {}, {}
    for channel, value in textures.items():
        if not value:
            continue
        spec = _texture_spec(value)
        path = (root / spec['path']).resolve()
        if not path.is_file():
            raise SurfacePaintError('Paint source texture is missing: ' + spec['path'])
        sha = _hash(path)
        if 'sha256' in spec and spec['sha256'] != sha:
            raise SurfacePaintError('Paint source texture SHA256 does not match its declaration')
        inputs[channel] = {'path': spec['path'], 'sha256': sha, 'immutable': True,
                           'bytes': path.stat().st_size, 'spec': spec}
        if channel in CHANNELS or fields:
            decoded[channel] = _decode(path)
            inputs[channel]['dimensions'] = decoded[channel]['dimensions']
        if _hash(path) != sha:
            raise SurfacePaintError('Source texture changed while being read')
    active_channels = [c for c in CHANNELS if any(c in stroke for stroke in strokes)]
    factors = material.get('texture_factors', {})
    if not isinstance(factors, dict):
        raise SurfacePaintError('texture_factors must be an object')
    for channel in active_channels:
        value = factors.get(channel, 1)
        if channel == 'base_color' and isinstance(value, (list, tuple)):
            _vector(value, 'base_color texture factor', 3, lower=0)
        else:
            _number(value, channel + ' texture factor', lower=0)
    plans = {}
    effective = copy.deepcopy(material)
    if fields:
        mapping = material['fields'].get('mapping', {})
        size = _vector(mapping.get('size_m', material.get('field_domain', {}).get('size_m', [2, 2])), 'field chart size_m')
        if min(size) <= 0:
            raise SurfacePaintError('Field chart size must be positive')
        origin_raw = mapping.get('origin', material.get('field_domain', {}).get('origin', [0, 0, 0]))
        if not isinstance(origin_raw, (list, tuple)) or len(origin_raw) not in (2, 3):
            raise SurfacePaintError('Field chart origin requires two or three coordinates')
        origin = [_number(v, 'field origin') for v in origin_raw]
        effective['texture_scale'] = material.get('texture_scale', [1, 1] if textures else [1 / size[0], 1 / size[1]])
        effective['texture_offset'] = material.get('texture_offset', [0, 0] if textures else [-origin[0] / size[0], -origin[1] / size[1]])
        dimensions = _dimensions(material.get('field_resolution', 1024))
        for name, data in decoded.items():
            if name in {'base_color', 'roughness', 'normal', 'bump', 'metallic', 'opacity'}:
                dimensions = [max(a, b) for a, b in zip(dimensions, data['dimensions'])]
        _dimensions(dimensions)
    for channel in active_channels:
        channel_strokes = [stroke for stroke in strokes if channel in stroke]
        if channel in inputs or fields:
            spec = copy.deepcopy(inputs[channel]['spec']) if channel in inputs else {}
            data = decoded.get(channel)
            dims = dimensions if fields else data['dimensions']
            plan = {'spec': spec, 'dimensions': dims,
                    'mapping': _mapping(effective, spec, mapping_bounds,
                        strokes=channel_strokes if coordinate_map is None else [], dimensions=dims),
                    'existing': channel in inputs, 'generated_field': fields}
        else:
            span = np.subtract(mapping_bounds[1], mapping_bounds[0])
            spec = {'uv_scale': (1 / span).tolist(), 'uv_offset': (-np.asarray(mapping_bounds[0]) / span).tolist(),
                    'wrap': 'clamp', 'filter': 'bilinear'}
            if coordinate_map is not None:
                # A new channel follows the same material chart as the base
                # image, not the old metric domain's rectangular bounds.
                base_spec = _texture_spec(textures['base_color']) if textures.get('base_color') else {}
                spec = {key: copy.deepcopy(value) for key, value in base_spec.items()
                        if key in {'uv_scale', 'uv_offset', 'uv_rotation', 'wrap', 'filter'}}
                spec.setdefault('uv_scale', [1., 1.])
                spec.setdefault('uv_offset', [0., 0.])
                spec.setdefault('wrap', 'clamp')
                spec.setdefault('filter', 'bilinear')
            # Match the existing channel that ordinary GLB export packs into
            # the same image. Creating a colour or roughness map must preserve
            # the source opacity/metallic grid and its native sampling contract.
            companion = {'base_color': 'opacity', 'roughness': 'metallic'}[channel]
            if companion in inputs:
                spec = {key: copy.deepcopy(value) for key, value in inputs[companion]['spec'].items()
                        if key in {'uv_scale', 'uv_offset', 'uv_rotation', 'wrap', 'filter'}}
                dims = _decode((root / inputs[companion]['path']).resolve())['dimensions']
            else:
                dims = dimensions
            plan = {'spec': spec, 'dimensions': dims,
                    'mapping': _mapping(material, spec, mapping_bounds,
                        strokes=channel_strokes if coordinate_map is None else [], dimensions=dims),
                    'existing': False, 'generated_field': False}
            fallback = material.get(channel, [.5, .5, .5] if channel == 'base_color' else .4)
            plan['fallback'] = (_vector(fallback, channel, 3, lower=0, upper=1) if channel == 'base_color'
                                else _number(fallback, channel, lower=0, upper=1))
        default_space = ('linear' if channel != 'base_color' or not plan['existing'] and not fields
                         or channel in decoded and decoded[channel]['mode'] == 'float' else 'sRGB')
        space = str(plan['spec'].get('color_space', default_space)).lower()
        if space not in {'linear', 'srgb'} or channel == 'roughness' and space != 'linear':
            raise SurfacePaintError('Paint texture color space is invalid')
        plan['color_space'] = space
        if channel == 'base_color' and channel in decoded and decoded[channel]['mode'] == 'uint16':
            raise SurfacePaintError('16-bit grayscale colour paint requires an explicit RGB or float source')
        plans[channel] = plan
    parents = {}
    if material.get('field_manifest'):
        name = material['field_manifest']; path = (root / name).resolve()
        if not path.is_file():
            raise SurfacePaintError('Parent field manifest is missing')
        from .fields import validate_baked_field_material
        validate_baked_field_material(material, root)
        parents['field_manifest'] = {'path': name, 'sha256': _hash(path), 'immutable': True}
    return {'material': copy.deepcopy(material), 'root': root, 'strokes': strokes, 'domain_id': domain_id,
            'bounds': bounds, 'inputs': inputs, 'decoded': decoded, 'plans': plans,
            'pending_field_compilation': fields, 'parents': parents, 'coordinate_map': coordinate_map}


def preflight_surface_paint_material(material, root, strokes, domain_id, domain_bounds_m, *, resolution=1024, coordinate_map=None):
    """Inspect complete input/mapping admissibility without creating any files.

    Uncompiled fields are allowed here. Their effective mapping and dimensions
    are predicted from the existing field compiler's declared input contract.
    """
    prepared = _prepare(material, root, strokes, domain_id, domain_bounds_m, resolution, fields_allowed=True, coordinate_map=coordinate_map)
    if coordinate_map is not None:
        from .material_coordinates import raster_stroke_masks
        for channel, plan in prepared['plans'].items():
            raster_stroke_masks(coordinate_map, plan['mapping'], plan['dimensions'],
                               [stroke for stroke in prepared['strokes'] if channel in stroke])
    return {'domain_id': prepared['domain_id'], 'stroke_count': len(prepared['strokes']),
            'domain_bounds_m': prepared['bounds'], 'channels': copy.deepcopy(prepared['plans']),
            'pending_field_compilation': prepared['pending_field_compilation'],
            'source_images': copy.deepcopy(prepared['inputs']), 'writes': False}


def _linear(values):
    return np.where(values <= .04045, values / 12.92, ((values + .055) / 1.055) ** 2.4)


def _srgb(values):
    return np.where(values <= .0031308, values * 12.92, 1.055 * np.maximum(values, 0) ** (1 / 2.4) - .055)


def _sample_coordinates(plan, start, end):
    width, height = plan['dimensions']
    x = (np.arange(width, dtype=float)[None, :] + .5) / width
    y = (np.arange(start, end, dtype=float)[:, None] + .5) / height
    tile = plan['mapping']['tile']
    if plan['mapping']['wrap'] == 'mirror':
        x = 1 - x if tile[0] % 2 else x
        y = 1 - y if tile[1] % 2 else y
    x = x + tile[0] - plan['mapping']['offset'][0]
    y = y + tile[1] - plan['mapping']['offset'][1]
    inverse = np.asarray(plan['mapping']['inverse'])
    return inverse[0, 0] * x + inverse[0, 1] * y, inverse[1, 0] * x + inverse[1, 1] * y


def _write_channel(prepared, channel, directory):
    plan = prepared['plans'][channel]
    width, height = plan['dimensions']
    if plan['existing']:
        data = prepared['decoded'][channel]
        original = data['pixels']
        if channel == 'base_color' and original.ndim == 2:
            original = np.repeat(original[..., None], 3, axis=2)
        mode, maximum = data['mode'], data['maximum']
        pixels = original.copy()
    else:
        # Float output retains a scalar source material exactly, including
        # non-8-bit base/roughness values outside every stroke footprint.
        mode, maximum = 'float', 1.
        shape = (height, width, 3) if channel == 'base_color' else (height, width)
        original = np.broadcast_to(np.asarray(plan['fallback'], dtype='<f4'), shape).copy()
        pixels = original.copy()
    changed = 0
    mask_positive = 0
    mapped = None
    if prepared.get('coordinate_map') is not None:
        from .material_coordinates import raster_stroke_masks
        mapped = raster_stroke_masks(prepared['coordinate_map'], plan['mapping'], plan['dimensions'],
                                     [stroke for stroke in prepared['strokes'] if channel in stroke])
    for start in range(0, height, 64):
        end = min(height, start + 64)
        u, v = _sample_coordinates(plan, start, end)
        bounds = prepared['bounds']
        inside_domain = (u >= bounds[0][0]) & (u <= bounds[1][0]) & (v >= bounds[0][1]) & (v <= bounds[1][1])
        values = pixels[start:end].astype(float) / maximum
        channels = values[..., :3] if values.ndim == 3 else values
        if channel == 'base_color' and plan['color_space'] == 'srgb':
            channels = _linear(channels)
        any_mask = np.zeros((end - start, width), dtype=bool)
        for stroke in prepared['strokes']:
            if channel not in stroke:
                continue
            alpha = (stroke_mask(stroke, u, v) * inside_domain if mapped is None
                     else mapped['masks'][stroke['stroke_id']][start:end])
            any_mask |= alpha > 0
            weight = alpha[..., None] if channels.ndim == 3 else alpha
            target = np.asarray(stroke[channel])
            channels = channels * (1 - weight) + target * weight
        if channel == 'base_color' and plan['color_space'] == 'srgb':
            channels = _srgb(channels)
        if mode == 'float':
            encoded = channels.astype('<f4')
        else:
            encoded = np.clip(np.rint(channels * maximum), 0, maximum).astype(pixels.dtype)
        dest = pixels[start:end, :, :3] if pixels.ndim == 3 else pixels[start:end]
        before = dest.copy()
        dest[any_mask] = encoded[any_mask]
        difference = np.any(dest != before, axis=2) if dest.ndim == 3 else dest != before
        changed += int(np.count_nonzero(difference))
        mask_positive += int(np.count_nonzero(any_mask))
        if not np.array_equal(dest[~any_mask], before[~any_mask]):
            raise SurfacePaintError('Unpainted source texels changed during composition')
    border_exact = None
    if plan['mapping'].get('clamped_exterior') is not None:
        border_exact = (np.array_equal(pixels[0], original[0])
                        and np.array_equal(pixels[-1], original[-1])
                        and np.array_equal(pixels[:, 0], original[:, 0])
                        and np.array_equal(pixels[:, -1], original[:, -1]))
        if not border_exact:
            raise SurfacePaintError('A stroke changed texels sampled by the clamped exterior')
    suffix = '.exr' if mode == 'float' else '.png'
    output = directory / (channel + suffix)
    if mode == 'float':
        import mitsuba as mi
        mi.Bitmap(pixels).write(str(output))
    else:
        Image.fromarray(pixels).save(output)
    decoded = _decode(output)['pixels']
    if not np.array_equal(decoded, pixels):
        raise SurfacePaintError('Paint image encoding changed decoded channel values')
    report = {'filename': output.name, 'dimensions': [width, height], 'mode': mode,
            'source_dimensions_preserved': True, 'positive_mask_texels': mask_positive,
            'changed_texels': changed, 'outside_mask_decoded_texels_exact': True,
            'alpha_unchanged': bool(pixels.ndim != 3 or pixels.shape[2] != 4 or np.array_equal(pixels[..., 3], original[..., 3])),
            'color_space': 'sRGB' if plan['color_space'] == 'srgb' else 'linear',
            'mapping': copy.deepcopy(plan['mapping'])}
    if border_exact is not None:
        report['clamped_exterior_border_texels_exact'] = border_exact
    if mapped is not None:
        report['material_coordinate_mapping'] = {key: value for key, value in mapped.items() if key != 'masks'}
    return report


def _stable(prepared):
    if prepared.get('coordinate_map') is not None:
        from .material_coordinates import _checked_reference
        for reference in prepared['coordinate_map']['provenance']['dependencies'].values():
            _checked_reference(prepared['root'], reference)
    for item in [*prepared['inputs'].values(), *prepared['parents'].values()]:
        path = (prepared['root'] / item['path']).resolve()
        if not path.is_file() or _hash(path) != item['sha256']:
            raise SurfacePaintError('A paint input changed during compilation')


def validate_baked_surface_paint_material(material, root):
    """Verify material association, implementation, source bytes and outputs."""
    root = Path(root).resolve()
    record = material.get('surface_paint', {})
    name = record.get('manifest') if isinstance(record, dict) else None
    if not isinstance(name, str):
        raise SurfacePaintError('Paint material has no manifest')
    path = (root / name).resolve()
    if not path.is_relative_to(root / 'textures' / 'surface_paint') or not path.is_file():
        raise SurfacePaintError('Paint manifest is outside or missing from its owned directory')
    manifest = json.loads(path.read_text())
    if manifest.get('schema') != SCHEMA or manifest.get('version') != VERSION or manifest.get('implementation_sha256') != _SOURCE_HASH:
        raise SurfacePaintError('Paint cache uses a different implementation')
    try:
        key_data = {key: manifest[key] for key in _KEY_FIELDS}
        if 'material_coordinate_map' in manifest:
            key_data['material_coordinate_map'] = manifest['material_coordinate_map']
        cache_key = _digest(key_data)
    except (KeyError, TypeError, ValueError) as exc:
        raise SurfacePaintError('Paint cache has incomplete input witnesses') from exc
    if manifest.get('cache_key') != cache_key or path.parent.name != cache_key:
        raise SurfacePaintError('Paint manifest inputs differ from its content-addressed cache')
    if manifest.get('compiled_material_sha256') != _digest(material):
        raise SurfacePaintError('Paint material differs from its manifest association')
    if not manifest.get('outputs'):
        raise SurfacePaintError('Paint cache has no output witnesses')
    if 'material_coordinate_map' in manifest:
        from .material_coordinates import _checked_reference, _SOURCE_HASH as coordinate_implementation
        mapped = manifest['material_coordinate_map']
        if mapped.get('implementation_sha256') != coordinate_implementation:
            raise SurfacePaintError('Mapped paint uses a different coordinate implementation')
        for reference in mapped['dependencies'].values():
            _checked_reference(root, reference)
    for source in [*manifest.get('source_images', {}).values(), *manifest.get('parents', {}).values()]:
        dependency = (root / source['path']).resolve()
        if not dependency.is_file() or _hash(dependency) != source.get('sha256'):
            raise SurfacePaintError('Paint source bytes differ from the retained input')
    for channel, output in manifest['outputs'].items():
        dependency = (root / output['path']).resolve()
        if not dependency.is_relative_to(path.parent) or not dependency.is_file() or _hash(dependency) != output.get('sha256'):
            raise SurfacePaintError('Paint output is missing or changed')
        spec = _texture_spec(material['textures'][channel])
        if spec['path'] != output['path'] or spec.get('sha256') != output['sha256']:
            raise SurfacePaintError('Paint material channel differs from the verified output')
    return manifest


def bake_surface_paint_material(material, root, strokes, domain_id, domain_bounds_m, *, resolution=1024, coordinate_map=None):
    """Return material, manifest, manifest_ref and cache_hit for a derived layer.

    Call after procedural field compilation. The returned material already has
    its content-derived ID. Callers should assign that ID to the compiled part
    without modifying the returned material, preserving its manifest witness.
    """
    prepared = _prepare(material, root, strokes, domain_id, domain_bounds_m, resolution, fields_allowed=False, coordinate_map=coordinate_map)
    if not prepared['strokes']:
        raise SurfacePaintError('A surface paint bake requires at least one stroke')
    root = prepared['root']
    key_data = {'schema': SCHEMA, 'version': VERSION, 'implementation_sha256': _SOURCE_HASH,
                'source_material': material, 'strokes': prepared['strokes'], 'domain_id': domain_id,
                'domain_bounds_m': prepared['bounds'], 'source_images': prepared['inputs'],
                'plans': prepared['plans'], 'parents': prepared['parents']}
    if coordinate_map is not None:
        key_data['material_coordinate_map'] = copy.deepcopy(coordinate_map['provenance'])
    key = _digest(key_data)
    directory = root / 'textures' / 'surface_paint' / key
    cached = directory / 'material.json'
    if cached.is_file():
        try:
            result = json.loads(cached.read_text())
            manifest = validate_baked_surface_paint_material(result, root)
            if manifest.get('cache_key') != key:
                raise SurfacePaintError('Paint cache key differs from its inputs')
            _stable(prepared)
            manifest_path = directory / 'manifest.json'
            return {'material': result, 'manifest': manifest, 'cache_hit': True,
                    'manifest_ref': {'path': manifest_path.relative_to(root).as_posix(), 'sha256': _hash(manifest_path), 'immutable': True}}
        except (ValueError, OSError, KeyError, TypeError):
            # Generated derivatives are reconstructible. Source images and all
            # other cache directories remain untouched.
            shutil.rmtree(directory)
    elif directory.exists():
        shutil.rmtree(directory)
    directory.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix='.paint-', dir=directory.parent))
    try:
        result = copy.deepcopy(material)
        result.pop('field_manifest', None)
        result.pop('surface_paint', None)
        label = re.sub('[^A-Za-z0-9_.-]', '_', str(material.get('id', 'material')))[:48] or 'material'
        result['id'] = label + '-paint-' + key[:20]
        result.setdefault('textures', {})
        reports, outputs = {}, {}
        for channel in prepared['plans']:
            report = _write_channel(prepared, channel, temporary)
            report['output'] = (directory / report.pop('filename')).relative_to(root).as_posix()
            spec = copy.deepcopy(prepared['plans'][channel]['spec'])
            spec.update(path=report['output'], color_space=report['color_space'])
            spec['sha256'] = _hash(temporary / Path(report['output']).name)
            result['textures'][channel] = spec
            # An absent source texture used a scalar fallback without a texture
            # factor. Preserve that observable value when creating its map.
            if not prepared['plans'][channel]['existing'] and channel in result.get('texture_factors', {}):
                result['texture_factors'][channel] = 1
            reports[channel] = report
            outputs[channel] = {'path': spec['path'], 'sha256': spec['sha256'], 'immutable': True}
        result['surface_paint'] = {'manifest': (directory / 'manifest.json').relative_to(root).as_posix(),
                                   'domain_id': domain_id, 'stroke_count': len(prepared['strokes'])}
        manifest = {**key_data, 'cache_key': key, 'channels': reports, 'outputs': outputs,
                    'scope': 'Ordered metric material-coordinate strokes; all faces sharing those coordinates sample the same layer',
                    'channel_values': 'Linear texture channels before existing texture factors',
                    'normal_and_other_source_maps_unchanged': True,
                    'compiled_material_sha256': _digest(result)}
        _stable(prepared)
        (temporary / 'manifest.json').write_bytes(_json(manifest) + b'\n')
        (temporary / 'material.json').write_bytes(_json(result) + b'\n')
        try:
            temporary.rename(directory)
        except OSError:
            if not cached.is_file():
                raise
            result = json.loads(cached.read_text())
        manifest = validate_baked_surface_paint_material(result, root)
        _stable(prepared)
        manifest_path = directory / 'manifest.json'
        return {'material': result, 'manifest': manifest, 'cache_hit': False,
                'manifest_ref': {'path': manifest_path.relative_to(root).as_posix(), 'sha256': _hash(manifest_path), 'immutable': True}}
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


_SOURCE_HASH = _hash(Path(__file__))
