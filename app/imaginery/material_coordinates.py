"""Independent shader coordinates on a retained geometric surface.

The actor keeps its original indexed rest mesh, rig and deformation owners.
This layer owns only one UV pair per original triangle corner. Metric paint
continues to read its retained domain, and is pulled back onto the chosen
material chart. Native packets and exported seams use the same correspondence.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
from pathlib import Path
import re
import threading
from collections import OrderedDict

import numpy as np

from .authoring_geometry import AuthoringMeshError, _read, _target
from .meshes import active_geometry_parts, write_ply
from .store import atomic_json, digest


SCHEMA = 'imaginery.material-coordinates.v051'
TRANSPORT_SCHEMA = 'imaginery.material-coordinate-transport.v051'
MAX_TRIANGLES = 2000000
MAX_MASK_VALUES = 16777216
_MASK_CACHE = OrderedDict()
_MASK_CACHE_BYTES = 134217728
_MASK_LOCK = threading.RLock()


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _checked_reference(root, reference):
    if (not isinstance(reference, dict) or not isinstance(reference.get('path'), str)
            or not re.fullmatch('[0-9a-f]{64}', str(reference.get('sha256', '')))):
        raise AuthoringMeshError('Material coordinates require a pinned file reference')
    root = Path(root).resolve()
    path = (root / reference['path']).resolve()
    if not path.is_relative_to(root) or not path.is_file() or _hash(path) != reference['sha256']:
        raise AuthoringMeshError('Material-coordinate dependency is absent, altered or outside the project')
    return path


def _corners(values, face_count):
    array = np.asarray(values)
    if (array.dtype.kind not in 'fi' or not 1 <= face_count <= MAX_TRIANGLES
            or array.shape != (face_count, 3, 2) or not np.isfinite(array).all()
            or np.max(np.abs(array)) > 1000000000):
        raise AuthoringMeshError('Material coordinates need finite UVs for every retained triangle corner')
    result = np.asarray(array, dtype='<f4')
    if not np.isfinite(result).all():
        raise AuthoringMeshError('Material coordinates overflow the Float32 consumer')
    return result


def _uv_hash(values):
    return hashlib.sha256(np.asarray(values, dtype='<f4').tobytes()).hexdigest()


def _coordinate_file(root, reference, face_count):
    path = _checked_reference(root, reference)
    payload = path.read_bytes()
    with np.load(io.BytesIO(payload), allow_pickle=False) as data:
        if set(data.files) != {'uv_corners'}:
            raise AuthoringMeshError('Coordinate NPZ must contain only uv_corners')
        result = _corners(data['uv_corners'], face_count)
    if hashlib.sha256(payload).hexdigest() != reference['sha256'] or _hash(path) != reference['sha256']:
        raise AuthoringMeshError('Material-coordinate input changed while being read')
    return result


def _identity(owner, mesh_sha, uv):
    return digest({'schema': SCHEMA, 'owner': owner, 'source_mesh_sha256': mesh_sha,
                   'triangle_count': len(uv), 'corner_uv_sha256': _uv_hash(uv)})


def validate_requests(requests):
    if not isinstance(requests, list) or not 1 <= len(requests) <= 128:
        raise AuthoringMeshError('material_coordinates requires 1 to 128 bindings')
    required = {'entity_id', 'expected_mesh_sha256', 'coordinate_file'}
    result = copy.deepcopy(requests)
    seen = set()
    for item in result:
        if not isinstance(item, dict) or not required <= set(item) or set(item) - (required | {'part_id'}):
            raise AuthoringMeshError('Material-coordinate binding needs entity, retained mesh SHA and coordinate_file')
        if not isinstance(item['entity_id'], str) or not item['entity_id']:
            raise AuthoringMeshError('Material-coordinate entity identity is required')
        if item.get('part_id') is not None and (not isinstance(item['part_id'], str) or not item['part_id']):
            raise AuthoringMeshError('Material-coordinate part identity must be nonempty')
        if not re.fullmatch('[0-9a-f]{64}', str(item['expected_mesh_sha256'])):
            raise AuthoringMeshError('Material-coordinate expected mesh SHA is invalid')
        ref = item['coordinate_file']
        if (not isinstance(ref, dict) or set(ref) - {'path', 'sha256', 'immutable'}
                or not isinstance(ref.get('path'), str) or not ref['path']
                or not re.fullmatch('[0-9a-f]{64}', str(ref.get('sha256', '')))):
            raise AuthoringMeshError('Coordinate input needs its path and SHA256')
        key = (item['entity_id'], item.get('part_id'))
        if key in seen:
            raise AuthoringMeshError('A coordinate transaction may bind each part only once')
        seen.add(key)
    return result


def _retained_owner(source, root, entity_id, part_id=None, expected_mesh_sha256=None):
    from .actor_surface import native_owner, retained_surface as actor_surface
    from .authoring_uv import retained_surface
    from .authoring_surface_domain import _surface_owner_check
    if native_owner(source, entity_id) is not None:
        return actor_surface(source, root, entity_id, part_id,
                             expected_mesh_sha256=expected_mesh_sha256)
    result = retained_surface(source, root, entity_id, part_id,
                              expected_mesh_sha256=expected_mesh_sha256)
    _surface_owner_check(source, result[0], root)
    return result


def apply_material_coordinates(source, root, requests):
    """Publish no source changes until the complete requested binding set passes."""
    from .authoring_uv import _stable_input
    requests = validate_requests(requests)
    proposal = copy.deepcopy(source)
    jobs = []
    for item in requests:
        entity, part, mesh = _retained_owner(proposal, root, item['entity_id'], item.get('part_id'),
                                             expected_mesh_sha256=item['expected_mesh_sha256'])
        uv = _coordinate_file(root, item['coordinate_file'], len(mesh['faces']))
        jobs.append((item, entity, part, mesh, uv))
    measurements = []
    for item, entity, part, mesh, uv in jobs:
        _stable_input(root, mesh)
        owner = {'entity_id': entity['id'], 'part_id': part.get('id')}
        identity = _identity(owner, mesh['sha256'], uv)
        document = {'schema': SCHEMA, 'identity': identity, 'owner': owner,
            'source_mesh': {'path': mesh['path'], 'sha256': mesh['sha256'], 'immutable': True},
            'coordinate_file': dict(item['coordinate_file'], immutable=True),
            'triangle_count': len(uv), 'corner_uv_sha256': _uv_hash(uv),
            'coordinate_space': 'shader_uv', 'source_vertices_and_metric_domain_unchanged': True}
        payload = (json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
        document_sha = hashlib.sha256(payload).hexdigest()
        path = Path(root) / 'geometry' / 'material_coordinates' / (document_sha + '.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.read_bytes() != payload:
            raise AuthoringMeshError('Immutable material-coordinate document has been altered')
        if not path.exists():
            path.write_bytes(payload)
        part['material_coordinates'] = {'path': path.relative_to(root).as_posix(),
                                         'sha256': document_sha, 'immutable': True}
        measurements.append({'entity_id': entity['id'], 'part_id': part.get('id'),
            'identity': identity, 'source_mesh_sha256': mesh['sha256'],
            'triangle_count': len(uv), 'corner_uv_sha256': _uv_hash(uv),
            'geometry_rig_skin_domain_and_paint_unchanged': True})
    return {'source': proposal, 'measurements': measurements,
            'changed_entity_ids': list(dict.fromkeys(row['entity_id'] for row in measurements))}


def part_coordinates(source, root, entity_id, part_id=None):
    """Read and validate the CURRENT source overlay; never infer one from output."""
    entity, part = _target(source, entity_id, part_id)
    reference = part.get('material_coordinates')
    if reference is None:
        return None
    entity, part, mesh = _retained_owner(source, root, entity_id, part_id)
    path = _checked_reference(root, reference)
    document = json.loads(path.read_text())
    owner = {'entity_id': entity['id'], 'part_id': part.get('id')}
    if (document.get('schema') != SCHEMA or document.get('owner') != owner
            or document.get('coordinate_space') != 'shader_uv'
            or document.get('triangle_count') != len(mesh['faces'])
            or document.get('source_mesh', {}).get('sha256') != mesh['sha256']):
        raise AuthoringMeshError('Material-coordinate binding no longer matches its retained source part')
    _checked_reference(root, document['source_mesh'])
    uv = _coordinate_file(root, document['coordinate_file'], len(mesh['faces']))
    identity = _identity(owner, mesh['sha256'], uv)
    if document.get('identity') != identity or document.get('corner_uv_sha256') != _uv_hash(uv):
        raise AuthoringMeshError('Material-coordinate identity differs from its actual corner arrays')
    return {'identity': identity, 'uv_corners': uv, 'mesh': mesh, 'document': document,
            'reference': copy.deepcopy(reference)}


def paint_coordinate_map(source, root, entity_id, part_id=None):
    """Associate two independent charts by the same original triangle corners."""
    from .surface_domain import read_surface_domain
    data = part_coordinates(source, root, entity_id, part_id)
    if data is None:
        return None
    _, part = _target(source, entity_id, part_id)
    reference = part.get('surface_domain')
    if not reference:
        raise AuthoringMeshError('Mapped metric paint requires its retained surface domain')
    domain = read_surface_domain(root, reference, entity_id=entity_id, part_id=part_id,
        mesh_ref={'path': data['mesh']['path'], 'sha256': data['mesh']['sha256'], 'immutable': True})
    domain_uv = np.asarray(domain['uv_m'], dtype='<f4')[data['mesh']['faces']]
    identity = digest({'coordinates': data['identity'], 'domain_id': domain['domain_id'],
                       'domain_corner_uv_sha256': _uv_hash(domain_uv)})
    dependencies = {'material_coordinates': data['reference'],
                    'source_mesh': data['document']['source_mesh'],
                    'coordinate_file': data['document']['coordinate_file'],
                    'surface_domain': reference}
    return {'identity': identity, 'uv_corners': data['uv_corners'],
            'domain_uv_corners': domain_uv, 'domain_id': domain['domain_id'],
            'provenance': {'identity': identity, 'implementation_sha256': _SOURCE_HASH,
                           'coordinate_binding_identity': data['identity'],
                           'domain_id': domain['domain_id'], 'dependencies': copy.deepcopy(dependencies)}}


def compile_material_coordinates(snapshot, source, root):
    """Derive shader UVs after geometric posing, without editing the source mesh."""
    from .actor_surface import native_owner
    reports = []
    compiled = {entity['id']: entity for entity in snapshot.get('entities', [])}
    for authored in source.get('entities', []):
        for original_part in active_geometry_parts(authored):
            if original_part.get('material_coordinates') is None:
                continue
            data = part_coordinates(source, root, authored['id'], original_part.get('id'))
            entity = compiled.get(authored['id'])
            if entity is None:
                raise AuthoringMeshError('Material-coordinate compiler lost its entity')
            parts = active_geometry_parts(entity)
            matches = (parts if len(active_geometry_parts(authored)) == len(parts) == 1
                       else [p for p in parts if p.get('id') == original_part.get('id')])
            if len(matches) != 1:
                raise AuthoringMeshError('Material-coordinate compiler lost its stable part')
            part = matches[0]
            current = _read(part, root)
            if len(current['faces']) != len(data['uv_corners']):
                raise AuthoringMeshError('Material-coordinate source and consumer triangle counts differ')
            corners = current['faces'].reshape(-1)
            vertices = current['vertices'][corners]
            normals = current['normals'][corners] if current['normals'] is not None else None
            if native_owner(source, authored['id']) is None:
                retained = data['mesh']
                original_corners = retained['faces'].reshape(-1)
                original_normals = (retained['normals'][original_corners]
                                    if retained['normals'] is not None else None)
                normals_equal = ((normals is None and original_normals is None) or
                    normals is not None and original_normals is not None and
                    np.array_equal(normals, original_normals))
                if not np.array_equal(vertices, retained['vertices'][original_corners]) or not normals_equal:
                    raise AuthoringMeshError('Compiled rigid surface differs from its authoritative geometric corners')
            faces = np.arange(len(corners), dtype=np.int32).reshape(-1, 3)
            uv = data['uv_corners'].reshape(-1, 2)
            key = digest({'schema': TRANSPORT_SCHEMA, 'implementation': _SOURCE_HASH,
                          'input_mesh_sha256': current['sha256'], 'binding_identity': data['identity']})
            path = Path(root) / 'geometry' / 'material_coordinates' / (key + '.ply')
            path.parent.mkdir(parents=True, exist_ok=True)
            # The exact arrays, including the normal basis already produced by
            # the actor, are the cache admission witness.
            expected = {'vertices': vertices, 'faces': faces, 'normals': normals, 'uv': uv}
            if path.is_file():
                cached = _read({'path': str(path), 'format': 'ply'}, root)
                valid = all((cached[k] is None and v is None) or
                            cached[k] is not None and v is not None and np.array_equal(cached[k], v)
                            for k, v in expected.items())
                if not valid:
                    path.unlink()
            if not path.exists():
                write_ply(path, vertices, faces, normals, uv)
            output_sha = _hash(path)
            actual = _read({'path': str(path), 'format': 'ply', 'artifact_sha256': output_sha}, root)
            if any(not ((actual[k] is None and v is None) or actual[k] is not None and v is not None
                        and np.array_equal(actual[k], v)) for k, v in expected.items()):
                raise AuthoringMeshError('Shader-coordinate compilation changed geometric corner arrays')
            transport = {'schema': TRANSPORT_SCHEMA, 'binding_identity': data['identity'],
                         'source_mesh_sha256': data['mesh']['sha256'],
                         'source_triangle_count': len(faces), 'compiled_mesh_sha256': output_sha}
            part.update(path=path.relative_to(root).as_posix(), format='ply', artifact_sha256=output_sha,
                        material_coordinates=data['reference'], material_coordinate_transport=transport,
                        vertices=len(vertices), triangles=len(faces), bounds=actual['report']['bounds'],
                        mesh_validation=actual['report'])
            if 'sha256' in part:
                part['sha256'] = output_sha
            if original_part.get('id') is not None:
                part['id'] = original_part['id']
            if 'actor_surface' in part:
                part['actor_surface']['posed_mesh_sha256'] = output_sha
                part['actor_surface']['material_coordinates_identity'] = data['identity']
            reports.append({'type': 'material_coordinates', 'status': 'pass', 'entity_id': authored['id'],
                            'part_id': original_part.get('id'), **transport,
                            'geometric_corners_and_normals_exact': True})
    return reports


def _stroke_intersects_triangle(stroke, triangle):
    """Test the complete brush support, including strokes wholly in the interior."""
    if stroke['opacity'] <= 0:
        return False
    path = np.asarray(stroke['uv_path_m'], dtype=float)
    radius2 = float(stroke['radius_m']) ** 2
    def cross(a, b):
        return a[0] * b[1] - a[1] * b[0]
    def distance2(p, a, b):
        delta = b - a
        length = float(delta @ delta)
        nearest = a if length == 0 else a + np.clip((p - a) @ delta / length, 0, 1) * delta
        return float((p - nearest) @ (p - nearest))
    edges = list(zip(triangle, np.roll(triangle, -1, axis=0)))
    area = cross(triangle[1] - triangle[0], triangle[2] - triangle[0])
    for p in path:
        sides = [cross(b - a, p - a) for a, b in edges]
        if area != 0 and (min(sides) >= 0 or max(sides) <= 0):
            return True
        if min(distance2(p, a, b) for a, b in edges) < radius2:
            return True
    for a, b in zip(path[:-1], path[1:]):
        for c, d in edges:
            # Proper intersections and all near/end/collinear cases.
            if (cross(b - a, c - a) * cross(b - a, d - a) < 0 and
                    cross(d - c, a - c) * cross(d - c, b - c) < 0):
                return True
            if min(distance2(c, a, b), distance2(d, a, b),
                   distance2(a, c, d), distance2(b, c, d)) < radius2:
                return True
    return False


def _chart_components(uv, metric):
    """Only shared edges continuous in both charts connect surface islands."""
    parents = list(range(len(uv)))
    def find(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index
    edges = {}
    for index, corners in enumerate(np.concatenate((uv, metric), axis=2)):
        keys = [tuple(row) for row in corners]
        for a, b in zip(keys, keys[1:] + keys[:1]):
            edge = tuple(sorted((a, b)))
            if edge in edges:
                parents[find(index)] = find(edges[edge])
            else:
                edges[edge] = index
    return np.asarray([find(index) for index in range(len(uv))], dtype=np.int32)


def _filter_padding_check(pixels, components, owners, masks, filtering):
    """Reject paint whose sampling footprint reaches a distinct chart island."""
    from .surface_paint import SurfacePaintError
    active = np.zeros(owners.shape, dtype=bool)
    for values in masks.values():
        active |= values > 0
    if not active.any():
        return
    height, width = owners.shape
    radius = 1. if filtering == 'bilinear' else .5
    for tri, component in zip(pixels, components):
        lo = np.maximum(np.ceil(tri.min(0) - radius).astype(int), 0)
        hi = np.minimum(np.floor(tri.max(0) + radius).astype(int), [width - 1, height - 1])
        if np.any(hi < lo):
            continue
        patch = active[lo[1]:hi[1] + 1, lo[0]:hi[0] + 1]
        different = owners[lo[1]:hi[1] + 1, lo[0]:hi[0] + 1] != component
        y, x = np.nonzero(patch & different)
        if not len(x):
            continue
        points = np.column_stack((x + lo[0], y + lo[1]))
        intersects = ((points > tri.min(0) - radius) & (points < tri.max(0) + radius)).all(1)
        for edge in np.roll(tri, -1, axis=0) - tri:
            normal = np.array([-edge[1], edge[0]])
            if not np.any(normal):
                continue
            projection = tri @ normal
            extent = radius * np.abs(normal).sum()
            sampled = points @ normal
            intersects &= (sampled + extent > projection.min()) & (sampled - extent < projection.max())
        if intersects.any():
            raise SurfacePaintError('Active paint has a filter footprint collision between distinct material charts')


def raster_stroke_masks(coordinate_map, mapping, dimensions, strokes):
    """Pull metric brush masks into a material atlas, rejecting actual aliasing.

    Shared triangle edges may be sampled twice. Different surface locations
    sharing a texel must agree on every requested stroke. The admitted profile
    additionally requires active paint and its filter footprint to be padded
    from distinct chart islands. Shared edges remain continuous. Nearest boundary
    extension supplies gutters without changing texels far from the chart.
    """
    from .surface_paint import SurfacePaintError, stroke_mask
    width, height = map(int, dimensions)
    uv = np.asarray(coordinate_map['uv_corners'], dtype='<f4').astype(float)
    metric = np.asarray(coordinate_map['domain_uv_corners'], dtype='<f4').astype(float)
    if (uv.shape != metric.shape or uv.ndim != 3 or uv.shape[1:] != (3, 2)
            or not np.isfinite(uv).all() or not np.isfinite(metric).all()):
        raise SurfacePaintError('Mapped paint lost its common triangle-corner correspondence')
    if width < 1 or height < 1 or width * height * max(1, len(strokes)) > MAX_MASK_VALUES:
        raise SurfacePaintError('Mapped paint exceeds its 16 megapixel-mask allocation profile')
    cache_key = digest({'implementation': _SOURCE_HASH, 'uv': _uv_hash(uv), 'domain_uv': _uv_hash(metric),
                        'mapping': mapping, 'dimensions': [width, height], 'strokes': strokes})
    with _MASK_LOCK:
        if cache_key in _MASK_CACHE:
            result = _MASK_CACHE.pop(cache_key)
            _MASK_CACHE[cache_key] = result
            return result
    matrix = np.asarray(mapping['matrix'], dtype=float)
    atlas = uv @ matrix.T + np.asarray(mapping['offset']) - np.asarray(mapping['tile'])
    if mapping['wrap'] == 'mirror':
        for axis in range(2):
            if mapping['tile'][axis] % 2:
                atlas[..., axis] = 1 - atlas[..., axis]
    if np.any(atlas < -.000001) or np.any(atlas > 1.000001):
        raise SurfacePaintError('Mapped paint requires the complete source chart in one material tile')
    pixels = atlas * np.array([width, height]) - .5
    components = _chart_components(uv, metric)
    count = np.zeros((height, width), dtype=np.uint16)
    owners = np.full((height, width), -1, dtype=np.int32)
    masks = {stroke['stroke_id']: np.zeros((height, width), dtype=np.float32) for stroke in strokes}
    for tri, chart, component in zip(pixels, metric, components):
        basis = np.column_stack((tri[1] - tri[0], tri[2] - tri[0]))
        determinant = float(np.linalg.det(basis))
        if abs(determinant) < .0000000001:
            for stroke in strokes:
                if _stroke_intersects_triangle(stroke, chart):
                    raise SurfacePaintError('An active metric stroke crosses a collapsed material chart')
            continue
        lo = np.maximum(np.ceil(tri.min(0) - .000001).astype(int), 0)
        hi = np.minimum(np.floor(tri.max(0) + .000001).astype(int), [width - 1, height - 1])
        if np.any(hi < lo):
            continue
        y, x = np.mgrid[lo[1]:hi[1] + 1, lo[0]:hi[0] + 1]
        relative = np.stack((x - tri[0, 0], y - tri[0, 1]), axis=-1)
        bary = relative @ np.linalg.inv(basis).T
        inside = (bary[..., 0] >= -.000001) & (bary[..., 1] >= -.000001) & (bary.sum(-1) <= 1.000001)
        if not inside.any():
            continue
        xx, yy = x[inside], y[inside]
        weights = np.column_stack((1 - bary[inside].sum(-1), bary[inside]))
        positions = weights @ chart
        covered = count[yy, xx] > 0
        owners[yy[~covered], xx[~covered]] = component
        for stroke in strokes:
            alpha = stroke_mask(stroke, positions[:, 0], positions[:, 1]).astype(np.float32)
            previous = masks[stroke['stroke_id']][yy, xx]
            if np.any(covered & (np.abs(previous - alpha) > .00002)):
                raise SurfacePaintError('Distinct material-chart surfaces require conflicting paint at one texel')
            masks[stroke['stroke_id']][yy, xx] = alpha
        count[yy, xx] = np.minimum(count[yy, xx].astype(np.uint32) + 1, 65535)
    covered = count > 0
    if covered.any():
        from scipy.ndimage import distance_transform_edt
        distance, nearest = distance_transform_edt(~covered, return_indices=True)
        gutter = (~covered) & (distance <= 1.5)
        owners[gutter] = owners[tuple(nearest[:, gutter])]
        for values in masks.values():
            values[gutter] = values[tuple(nearest[:, gutter])]
    _filter_padding_check(pixels, components, owners, masks, mapping.get('filter', 'bilinear'))
    result = {'masks': masks, 'covered_texels': int(covered.sum()),
              'multiply_covered_texels': int((count > 1).sum()),
              'chart_gutter_pixels': 1.5, 'conflicting_active_paint': False,
              'active_filter_footprints_padded_between_charts': True}
    for values in masks.values():
        values.setflags(write=False)
    with _MASK_LOCK:
        _MASK_CACHE[cache_key] = result
        while sum(sum(a.nbytes for a in item['masks'].values()) for item in _MASK_CACHE.values()) > _MASK_CACHE_BYTES:
            _MASK_CACHE.popitem(last=False)
    return result


_SOURCE_HASH = _hash(Path(__file__))
