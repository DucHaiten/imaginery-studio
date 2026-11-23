"""Declared MakeHuman eye surface-colour transfer to retained spherical eyes.

Only shader coordinates and a padded RGB atlas are authored. Exact source
triangle intersections provide the anterior correspondence. The source eye
mesh has an open rear: unsupported posterior faces receive an explicitly
declared fill from the prior scalar sclera colour. Pupil, geometry, controls,
rig and clock remain the caller's unchanged source. This is not corneal
anatomy, alpha, scattering or optical equivalence to the MakeHuman shader.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
from PIL import Image


EYE_OBJ_SHA256 = 'da2493215b708a344c33dc72f2a9a5b8fa985dcc5a70ad3b208995cf871da8e1'
EYE_MHCLO_SHA256 = 'b183cfe37120ab726f9b3f2ea6cd3a64c44ce7b4bd91a77c841cf70c04f83a0d'


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _radial_transfer(origin, directions, vertices, faces, source_uv):
    """First positive source-triangle intersections; no nearest vertex lookup."""
    origin, directions, vertices = map(lambda x: np.asarray(x, float), (origin, directions, vertices))
    faces, source_uv = np.asarray(faces, np.int64), np.asarray(source_uv, float)
    if (origin.shape != (3,) or directions.ndim != 2 or directions.shape[1] != 3
            or vertices.ndim != 2 or vertices.shape[1] != 3 or faces.ndim != 2 or faces.shape[1] != 3
            or source_uv.shape != (len(faces), 3, 2) or not len(faces)
            or not all(np.isfinite(x).all() for x in (origin, directions, vertices, source_uv))
            or np.any(faces < 0) or np.any(faces >= len(vertices))
            or np.any(np.linalg.norm(directions, axis=1) <= .000000000001)):
        raise ValueError('Invalid source eye radial correspondence arrays')
    triangles = vertices[faces]
    edge_a, edge_b = triangles[:, 1]-triangles[:, 0], triangles[:, 2]-triangles[:, 0]
    delta = origin-triangles[:, 0]
    normal_delta = np.cross(delta, edge_a)
    results = []
    for start in range(0, len(directions), 1024):
        rays = directions[start:start+1024]
        cross = np.cross(rays[:, None], edge_b[None])
        determinant = np.einsum('fj,nfj->nf', edge_a, cross)
        inverse = np.divide(1., determinant, out=np.zeros_like(determinant), where=np.abs(determinant)>.000000000001)
        u = np.einsum('fj,nfj->nf', delta, cross)*inverse
        v = np.einsum('nj,fj->nf', rays, normal_delta)*inverse
        distances = np.einsum('fj,fj->f', edge_b, normal_delta)[None]*inverse
        valid = ((np.abs(determinant)>.000000000001)&(u>=-.0000001)&(v>=-.0000001)
                 &(u+v<=1.0000001)&(distances>.0000001))
        distances = np.where(valid, distances, np.inf)
        chosen = np.argmin(distances, axis=1)
        row = np.arange(len(rays))
        hit = np.isfinite(distances[row, chosen])
        weights = np.column_stack((1-u[row, chosen]-v[row, chosen], u[row, chosen], v[row, chosen]))
        # A hit exactly on an edge can have a small negative coordinate from
        # floating point arithmetic. Admit only the predicate's tiny range.
        weights = np.maximum(weights, 0)
        weights /= np.maximum(weights.sum(1)[:, None], .000000000001)
        uv = np.sum(source_uv[chosen]*weights[..., None], axis=1)
        chosen[~hit] = -1; weights[~hit] = 0; uv[~hit] = 0
        results.append((hit, uv, chosen, weights))
    return tuple(np.concatenate([row[index] for row in results]) for index in range(4))


def _source_components(vertices, faces, corners, rgba):
    parent = np.arange(len(vertices))
    def root(index):
        while parent[index] != index:
            index = parent[index]
        return index
    for face in faces:
        anchor = root(face[0])
        for index in face[1:]:
            parent[root(index)] = anchor
    labels = np.array([root(index) for index in range(len(vertices))])
    height, width = rgba.shape[:2]
    components = []
    for label in np.unique(labels):
        indices = np.flatnonzero(labels[faces[:, 0]] == label)
        if not len(indices):
            continue
        uv = corners[indices].mean(1)
        pixel = np.clip((uv*[width, height]).astype(int), [0, 0], [width-1, height-1])
        alpha = rgba[pixel[:, 1], pixel[:, 0], 3]
        if np.all(alpha == 0):
            continue
        if not np.all(alpha == 255):
            raise ValueError('Eye surface transfer needs fully opaque source component samples')
        # The complete corner bounding rectangle includes all interpolation
        # footprints, so this stronger check also covers face interiors.
        low = np.maximum(np.floor(corners[indices].min((0, 1))*[width, height]-.5).astype(int), 0)
        high = np.minimum(np.ceil(corners[indices].max((0, 1))*[width, height]-.5).astype(int), [width-1, height-1])
        if not np.all(rgba[low[1]:high[1]+1, low[0]:high[0]+1, 3] == 255):
            raise ValueError('Eye source component filter footprint includes unsupported alpha')
        components.append({'label': int(label), 'faces': indices,
                           'centre': vertices[np.unique(faces[indices])].mean(0),
                           'opaque_filter_bounds_pixels': [*low.tolist(), *(high+1).tolist()]})
    if len(components) != 2:
        raise ValueError('This source eye profile requires two opaque anatomical components')
    return components


def _pack_coordinates(uv, hit, faces, previous_uv, directions, forward, source_dimensions, atlas_size,
                      *, iris=False):
    covered = np.asarray(hit)[faces].all(1)
    angles = np.degrees(np.arccos(np.clip(directions@forward, -1, 1)))
    if iris and not covered.all():
        raise ValueError('The source eye surface does not cover every retained iris triangle')
    if (~covered).any() and np.any(angles[faces[~covered]] < 90):
        raise ValueError('Uncovered anterior eye triangles cannot use the posterior fill')
    origin = np.array([16, 16])
    posterior_origin = np.array([int(source_dimensions[0])+64, 16])
    corners = np.empty((len(faces), 3, 2), dtype='<f4')
    corners[covered] = ((uv[faces[covered]]*source_dimensions+origin)/atlas_size).astype('<f4')
    if (~covered).any():
        old = np.asarray(previous_uv, float)[faces[~covered]]
        if not np.isfinite(old).all() or np.any(old < 0) or np.any(old > 1):
            raise ValueError('Posterior eye fill requires the retained normalized source UV chart')
        corners[~covered] = ((old*256+posterior_origin+.5)/atlas_size).astype('<f4')
    edge = corners[:, 1:].astype(float)-corners[:, :1].astype(float)
    area = edge[:, 0, 0]*edge[:, 1, 1]-edge[:, 0, 1]*edge[:, 1, 0]
    if (not np.isfinite(corners).all() or np.any(corners < 0) or np.any(corners > 1)
            or np.any(area == 0) or not (np.all(area[covered] > 0) or np.all(area[covered] < 0))):
        raise ValueError('Transferred eye shader coordinates collapse, fold or leave their atlas')
    pixel_error = float(np.max(np.abs(corners[covered].astype(float)*atlas_size-origin-uv[faces[covered]]*source_dimensions)))
    return corners, covered, {'minimum_abs_double_uv_area': float(np.min(np.abs(area))),
        'source_pixel_correspondence_max_error': pixel_error,
        'posterior_corner_minimum_angle_degrees': float(angles[faces[~covered]].min()) if (~covered).any() else None}


def makehuman_eye_appearance(actor, root, sources, posterior_color, destination):
    """Return four Float32 corner arrays and a source trace; write one new atlas."""
    from .appearance_makehuman import _source_context, _reference, PINNED_BASE_SHA256
    from .oral_makehuman import _obj, _proxy
    root, destination = Path(root).resolve(), Path(destination).resolve()
    destination.relative_to(root)
    if destination.exists():
        raise ValueError('Keep the earlier eye atlas and use a new destination')
    if set(sources) != {'obj', 'mhclo', 'material', 'diffuse', 'license'}:
        raise ValueError('Eye appearance needs pinned OBJ, MHCLO, material, diffuse and license sources')
    paths, references = {}, []
    for name, reference in sources.items():
        paths[name], record = _reference(reference, root, 'eye '+name)
        references.append(record)
    if _sha(paths['obj']) != EYE_OBJ_SHA256 or _sha(paths['mhclo']) != EYE_MHCLO_SHA256:
        raise ValueError('Eye appearance requires the declared retained high-poly hm08 source profile')
    if any('CC0' not in paths[name].read_text(encoding='utf-8') for name in ('obj', 'mhclo', 'material', 'license')):
        raise ValueError('Eye source profile requires its explicit CC0 declarations')
    with Image.open(paths['diffuse']) as image:
        if image.mode != 'RGBA':
            raise ValueError('Eye source profile requires its original RGBA atlas')
        rgba = np.asarray(image).copy()
    height, width = rgba.shape[:2]
    if max(width, height) > 3072 or min(width, height) < 16:
        raise ValueError('Eye source atlas dimensions are outside the supported profile')
    colour = np.asarray(posterior_color, float)
    if colour.shape != (3,) or not np.isfinite(colour).all() or np.any(colour < 0) or np.any(colour > 1):
        raise ValueError('Posterior eye colour must be three finite linear values in 0..1')
    context = _source_context(actor, root)
    references.extend(context['dependencies'])
    base_reference = next(row for row in context['dependencies'] if row['sha256'] == PINNED_BASE_SHA256)
    base = _obj(root/base_reference['path'])[0]
    raw, raw_uv, polygons, _ = _obj(paths['obj'])
    mapped, indices, coefficients, offsets, scale, header = _proxy(paths['mhclo'], base, len(raw))
    if header.get('basemesh') != ['hm08'] or not np.isfinite(mapped).all():
        raise ValueError('Eye MHCLO does not fit the retained hm08 source')
    template = context['mapping']['template_vertex_indices']
    skin = context['skin']
    positions = context['positions'][skin['vertex_start']:skin['vertex_start']+skin['vertex_count']]
    transform = np.linalg.lstsq(np.c_[base[template], np.ones(len(template))], positions, rcond=None)[0]
    fitted = np.c_[mapped, np.ones(len(mapped))]@transform
    triangles, source_corners = [], []
    for polygon in polygons:
        for index in range(1, len(polygon)-1):
            triangle = (polygon[0], polygon[index], polygon[index+1])
            if any(not 0 <= v < len(fitted) or not 0 <= t < len(raw_uv) for v, t in triangle):
                raise ValueError('Eye OBJ corner correspondence is out of range')
            triangles.append([v for v, _ in triangle])
            source_corners.append([raw_uv[t] for _, t in triangle])
    triangles, source_corners = np.asarray(triangles, np.int64), np.asarray(source_corners, float)
    source_corners[..., 1] = 1-source_corners[..., 1]
    components = _source_components(fitted, triangles, source_corners, rgba)
    eyes = actor.get('ocular_region', {}).get('eyes', [])
    if len(eyes) != 2:
        raise ValueError('Eye appearance profile requires its retained left and right ocular owners')
    midpoint = np.mean([eye['centre_m'] for eye in eyes], axis=0)
    required = max(width+64+257+16, height+32)
    atlas_size = 1 << (int(required)-1).bit_length()
    if atlas_size > 4096:
        raise ValueError('Eye source block and posterior chart exceed the 4096 atlas limit')
    original_rgb = rgba[..., :3]
    atlas = np.zeros((atlas_size, atlas_size, 3), np.uint8)
    atlas[:height+32, :width+32] = np.pad(original_rgb, ((16, 16), (16, 16), (0, 0)), mode='edge')
    encoded = np.where(colour <= .0031308, colour*12.92, 1.055*colour**(1/2.4)-.055)
    fill = np.clip(np.rint(encoded*255), 0, 255).astype(np.uint8)
    px = width+64
    atlas[:289, px-16:px+273] = fill
    decoded = fill.astype(float)/255
    decoded = np.where(decoded <= .04045, decoded/12.92, ((decoded+.055)/1.055)**2.4)
    values, reports = {}, []
    used_components = set()
    for eye in eyes:
        centre, right, forward = (np.asarray(value, float) for value in (eye['centre_m'], eye['frame']['right'], eye['frame']['forward']))
        side = np.sign((centre-midpoint)@right)
        matches = [component for component in components if np.sign((component['centre']-midpoint)@right) == side]
        if not side or len(matches) != 1 or matches[0]['label'] in used_components:
            raise ValueError('Opaque source eye components do not match the retained anatomical sides')
        component = matches[0]; used_components.add(component['label'])
        selected = component['faces']
        iris_parts = [cap['part_id'] for cap in eye['caps'] if cap['part_id'].endswith('-iris')]
        if len(iris_parts) != 1:
            raise ValueError('Eye source has no unambiguous retained iris owner')
        for identifier in [eye['sphere_part_id'], iris_parts[0]]:
            part = context['parts'][identifier]
            start, count = part['vertex_start'], part['vertex_count']
            vertices = context['positions'][start:start+count]
            directions = vertices-centre
            lengths = np.linalg.norm(directions, axis=1)
            if not np.isfinite(lengths).all() or np.any(lengths <= .000000001) or np.ptp(lengths) > .0000001:
                raise ValueError('Eye colour transfer requires the unchanged retained spherical components')
            directions /= lengths[:, None]
            hit, uv, found, weights = _radial_transfer(centre, directions, fitted, triangles[selected], source_corners[selected])
            faces = context['faces'][part['face_start']:part['face_start']+part['face_count']]-start
            previous_uv = np.asarray(actor['rest_mesh']['uv'][start:start+count], float)
            corners, covered, measurement = _pack_coordinates(uv, hit, faces, previous_uv, directions, forward,
                np.array([width, height]), atlas_size, iris=identifier == iris_parts[0])
            values[identifier] = corners
            source_ids = np.full(count, -1, np.int64); source_ids[hit] = selected[found[hit]]
            reports.append({'part_id': identifier, 'eye_id': eye['id'], 'source_component_label': component['label'],
                'vertex_count': count, 'triangle_count': len(faces), 'mapped_source_vertices': int(hit.sum()),
                'mapped_source_triangles': int(covered.sum()), 'posterior_fill_triangles': int((~covered).sum()),
                'posterior_fill_face_indices': np.flatnonzero(~covered).tolist(),
                'source_triangle_indices_per_target_vertex': source_ids.tolist(),
                'source_barycentric_weights_per_target_vertex': weights.tolist(),
                'source_uv_per_target_vertex': uv.tolist(), 'source_opaque_filter_bounds_pixels': component['opaque_filter_bounds_pixels'],
                'correspondence_scope': 'Exact source triangle/barycentric UV at target corners; target raster interpolates these corners', **measurement})
    if not np.array_equal(atlas[16:height+16, 16:width+16], original_rgb):
        raise ValueError('Eye transfer altered its source RGB pixel block')
    for reference in sources.values():
        _reference(reference, root, 'eye source after transfer')
    destination.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(atlas, 'RGB').save(destination, format='PNG')
    return values, {'schema': 'imaginery.makehuman-eye-surface-appearance.v1', 'implementation_sha256': _sha(__file__),
        'method': 'Exact MHCLO/canonical source fit, positive radial source-triangle intersections and barycentric corner UV',
        'profile': 'makehuman_hm08_high_poly_eyes', 'source_references': references,
        'canonical_transform': transform.tolist(), 'mhclo_scale': scale.tolist(),
        'canonical_affine_max_component_error_m': context['affine_max_component_error_m'],
        'source_dimensions': [width, height], 'atlas_dimensions': [atlas_size, atlas_size],
        'source_block_origin_pixels': [16, 16], 'source_block_texels_exact': True, 'source_block_rescaled': False,
        'posterior_fill': {'source_linear_rgb': colour.tolist(), 'encoded_rgb': fill.tolist(),
            'decoded_linear_rgb': decoded.tolist(), 'max_linear_rgb_quantization_error': float(np.max(np.abs(decoded-colour))),
            'origin_pixels': [px, 16], 'span_pixels': [256, 256], 'gutter_pixels': 16,
            'status': 'Declared prior-colour fill for posterior target triangles absent from the open-rear source mesh'},
        'output_sha256': _sha(destination), 'parts': reports, 'source_modified': False,
        'actor_geometry_rig_skin_controls_clock_preserved': True, 'pupil_source_unchanged': True,
        'appearance_scope': 'Opaque visible surface-colour detail only; no source shader, alpha, SSS or corneal optical equivalence'}
