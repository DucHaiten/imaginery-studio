"""Exact hm08 appearance corners and an explicit authored eyelid chart extension.

This input adapter returns shader coordinates only. It never changes an actor,
rest mesh, metric paint domain, source image, rig, skin or facial control. The
new sleeve chart describes authored tissue and requires its own authored skin
appearance; original dark eye-hole pixels are not observed eyelid skin.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np


PINNED_BASE_SHA256 = '8e761e6624b8f54536409135d1636da63b32486a90d4897f84e121d144f6fb4c'
MAPPING_KEYS = {'template_vertex_indices', 'crop_vertices', 'crop_faces',
                'seam_source_vertices', 'semantic_vertices'}


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _reference(reference, root, label):
    if not isinstance(reference, dict) or not isinstance(reference.get('path'), str):
        raise ValueError('Missing retained MakeHuman ' + label + ' reference')
    project_root = Path(root).resolve()
    path = (project_root / reference['path']).resolve()
    try:
        relative = path.relative_to(project_root)
    except ValueError as error:
        raise ValueError('Retained MakeHuman ' + label + ' must be inside the project') from error
    if not path.is_file() or _sha(path) != reference.get('sha256'):
        raise ValueError('Retained MakeHuman ' + label + ' bytes changed or are absent')
    return path, {'path': relative.as_posix(), 'sha256': reference['sha256'],
                  'bytes': path.stat().st_size, 'immutable': True}


def _obj_corners(path):
    vertices, uv, triangles, corners = [], [], [], []
    group = ''
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == 'v':
            vertices.append([float(v) for v in fields[1:4]])
        elif fields[0] == 'vt':
            uv.append([float(fields[1]), 1. - float(fields[2])])
        elif fields[0] == 'g':
            group = ' '.join(fields[1:])
        elif fields[0] == 'f' and group == 'body':
            polygon = []
            for item in fields[1:]:
                indices = item.split('/')
                if len(indices) < 2 or not indices[0] or not indices[1]:
                    raise ValueError('Pinned MakeHuman body needs explicit OBJ corner UVs')
                position, texture = int(indices[0]) - 1, int(indices[1]) - 1
                if position < 0 or texture < 0:
                    raise ValueError('Pinned MakeHuman OBJ requires positive absolute indices')
                polygon.append((position, texture))
            for index in range(1, len(polygon) - 1):
                face = [polygon[0], polygon[index], polygon[index + 1]]
                triangles.append([v[0] for v in face])
                corners.append([v[1] for v in face])
    vertices = np.asarray(vertices, float)
    uv = np.asarray(uv, float)
    triangles = np.asarray(triangles, np.int64)
    corners = np.asarray(corners, np.int64)
    if (vertices.ndim != 2 or vertices.shape[1] != 3 or uv.ndim != 2 or uv.shape[1] != 2
            or triangles.ndim != 2 or triangles.shape[1] != 3 or corners.shape != triangles.shape
            or not np.isfinite(vertices).all() or not np.isfinite(uv).all()
            or np.any(triangles >= len(vertices)) or np.any(corners >= len(uv))):
        raise ValueError('Malformed pinned MakeHuman body corner data')
    lookup = {}
    for index, triangle in enumerate(triangles):
        key = tuple(sorted(map(int, triangle)))
        if len(set(key)) != 3 or key in lookup:
            raise ValueError('Pinned MakeHuman body has ambiguous triangle correspondence')
        lookup[key] = index
    return vertices, uv, triangles, corners, lookup


def _match_corners(template_faces, body, label):
    _, source_uv, triangles, texture_indices, lookup = body
    output, sources = [], []
    for face in np.asarray(template_faces):
        source_id = lookup.get(tuple(sorted(map(int, face))))
        if source_id is None:
            raise ValueError(label + ' has no exact pinned OBJ triangle correspondence')
        triangle = triangles[source_id]
        order = [int(np.flatnonzero(triangle == vertex)[0]) for vertex in face]
        output.append(source_uv[texture_indices[source_id, order]])
        sources.append(source_id)
    return np.asarray(output, float), np.asarray(sources, np.int64)


def _cross(first, second):
    return first[..., 0] * second[..., 1] - first[..., 1] * second[..., 0]


def _signed_double_area(corners):
    corners = np.asarray(corners, float)
    return _cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])


def _kernel_centre(polygon):
    """Intersect the oriented edge half planes of an exact source UV ring."""
    polygon = np.asarray(polygon, float)
    area = float(np.sum(_cross(polygon, np.roll(polygon, -1, axis=0))))
    if abs(area) <= .000000000001:
        raise ValueError('Source socket UV ring has no oriented area')
    orientation = 1. if area > 0 else -1.
    low, high = polygon.min(0), polygon.max(0)
    current = np.array([[low[0], low[1]], [high[0], low[1]],
                        [high[0], high[1]], [low[0], high[1]]])
    for first, second in zip(polygon, np.roll(polygon, -1, axis=0)):
        edge = second - first
        if np.linalg.norm(edge) <= .0000000000001:
            raise ValueError('Source socket UV ring has a collapsed edge')
        clipped = []
        for a, b in zip(current, np.roll(current, -1, axis=0)):
            da = orientation * float(_cross(edge, a - first))
            db = orientation * float(_cross(edge, b - first))
            if da >= -.000000000000000001:
                clipped.append(a)
            if (da < 0) != (db < 0):
                clipped.append(a + (b - a) * (da / (da - db)))
        current = np.asarray(clipped)
        if len(current) < 3:
            raise ValueError('Source socket UV ring has no injective radial continuation kernel')
    centre = current.mean(0)
    distances = orientation * _cross(np.roll(polygon, -1, axis=0) - polygon, centre - polygon)
    if np.any(distances <= 0):
        raise ValueError('Source socket UV kernel is not strictly interior')
    return centre, current


def _lens_rows(upper, lower, radial, ratio):
    """An authored annulus inside the source socket; it is not observed texture."""
    upper, lower, radial = np.asarray(upper, float), np.asarray(lower, float), np.asarray(radial, float)
    if (upper.shape != lower.shape or upper.ndim != 2 or upper.shape[1] != 2 or len(upper) < 3
            or not np.isfinite(upper).all() or not np.isfinite(lower).all()
            or not np.allclose(upper[[0, -1]], lower[[0, -1]], rtol=0, atol=.0000001)
            or radial.ndim != 1 or len(radial) < 2 or radial[0] != 0 or radial[-1] != 1
            or not np.isfinite(radial).all() or np.any(np.diff(radial) <= 0)
            or not np.isfinite(ratio) or not 0 < ratio < 1):
        raise ValueError('Invalid source socket arcs or bounded radial extension')
    # Use one exact UV value at each common canthus. Differences above one
    # source-coordinate tolerance are rejected, not averaged across charts.
    lower = lower.copy()
    lower[[0, -1]] = upper[[0, -1]]
    polygon = np.vstack((upper, lower[-2:0:-1]))
    centre, kernel = _kernel_centre(polygon)
    scale = 1. - (1. - ratio) * radial[:, None, None]
    result = {name: centre + (curve[None] - centre) * scale
              for name, curve in [('upper', upper), ('lower', lower)]}
    for name, curve in [('upper', upper), ('lower', lower)]:
        result[name][0] = curve
    return result, {'kernel_centre_uv': centre.tolist(), 'kernel_vertices_uv': kernel.tolist(),
                    'inner_scale': float(ratio), 'source_boundary_uv': polygon.tolist(),
                    'source_boundary_pinned': True}


def _source_context(actor, root):
    regions = [actor.get(name) for name in ('ocular_region', 'oral_region')]
    region = next((value for value in regions if isinstance(value, dict) and value.get('profile') == 'makehuman_hm08'), None)
    if region is None:
        raise ValueError('MakeHuman appearance requires retained makehuman_hm08 correspondence')
    references = [ref for value in regions if isinstance(value, dict) for ref in value.get('sources', [])]
    base = next((ref for ref in references if ref.get('sha256') == PINNED_BASE_SHA256), None)
    base_path, base_record = _reference(base, root, 'base OBJ')
    mappings, discovery_records, seen = {}, [], set()
    for reference in references:
        if not str(reference.get('path', '')).endswith('.npz'):
            continue
        path, receipt = _reference(reference, root, 'source mapping candidate')
        if receipt['sha256'] in seen:
            continue
        seen.add(receipt['sha256'])
        discovery_records.append(receipt)
        with np.load(path, allow_pickle=False) as archive:
            if set(archive.files) == MAPPING_KEYS:
                mappings[receipt['sha256']] = ({key: archive[key].copy() for key in archive.files}, receipt)
    if len(mappings) != 1:
        raise ValueError('MakeHuman appearance requires one exact retained source mapping')
    mapping, mapping_record = next(iter(mappings.values()))
    rest = actor['rest_mesh']
    positions = np.asarray(rest['vertices'], float)
    faces = np.asarray(rest['faces'])
    parts = {part['id']: part for part in rest['parts']}
    skin_id = region['skin_part_id']
    skin = parts[skin_id]
    start, count = skin['vertex_start'], skin['vertex_count']
    skin_positions = positions[start:start + count]
    template = mapping['template_vertex_indices']
    seam = mapping['seam_source_vertices']
    original = mapping['crop_vertices']
    old_faces = mapping['crop_faces']
    if (template.dtype.kind not in 'iu' or template.shape != (count,)
            or seam.dtype.kind not in 'iu' or seam.shape != (count,)
            or original.ndim != 2 or original.shape[1] != 3 or not np.isfinite(original).all()
            or np.any(seam < 0) or np.any(seam >= len(original))
            or old_faces.dtype.kind not in 'iu' or old_faces.ndim != 2 or old_faces.shape[1] != 3
            or np.any(old_faces < 0) or np.any(old_faces >= len(original))
            or not np.array_equal(skin_positions.astype(np.float32), original[seam].astype(np.float32))):
        raise ValueError('MakeHuman source mapping differs from retained anatomy positions or topology')
    body = _obj_corners(base_path)
    base_positions = body[0]
    if np.any(template < 0) or np.any(template >= len(base_positions)):
        raise ValueError('MakeHuman template vertex correspondence is out of range')
    transform = np.linalg.lstsq(np.c_[base_positions[template], np.ones(count)], skin_positions, rcond=None)[0]
    residual = float(np.max(np.abs(np.c_[base_positions[template], np.ones(count)] @ transform - skin_positions)))
    if residual > .0000001 or np.linalg.det(transform[:3]) <= 0:
        raise ValueError('MakeHuman appearance requires exact canonical affine correspondence')
    old_template = np.full(len(original), -1, np.int64)
    for index, previous in enumerate(seam):
        if old_template[previous] not in (-1, template[index]):
            raise ValueError('Seam duplicates disagree on their original template vertex')
        old_template[previous] = template[index]
    if np.any(old_template < 0):
        raise ValueError('Retained correspondence omitted an original crop vertex')
    old_uv, old_ids = _match_corners(old_template[old_faces], body, 'Original crop')
    selected_faces = faces[skin['face_start']:skin['face_start'] + skin['face_count']] - start
    if (faces.dtype.kind not in 'iu' or np.any(selected_faces < 0) or np.any(selected_faces >= count)):
        raise ValueError('Retained anatomy faces exceed their source part')
    current_uv, current_ids = _match_corners(template[selected_faces], body, 'Retained anatomy')
    if not set(map(int, current_ids)) <= set(map(int, old_ids)):
        raise ValueError('Retained anatomy faces are not a subset of the source crop')
    return {'positions': positions, 'faces': faces.astype(np.int64), 'parts': parts, 'skin_id': skin_id,
            'skin': skin, 'mapping': mapping, 'old_uv': old_uv, 'old_source_ids': old_ids,
            'current_uv': current_uv, 'current_source_ids': current_ids,
            'dependencies': [base_record] + discovery_records,
            'source_mapping': mapping_record, 'affine_max_component_error_m': residual}


def _collar_uv(face_index, indices, weights, context):
    old_faces, seam = context['mapping']['crop_faces'], context['mapping']['seam_source_vertices']
    if not 0 <= face_index < len(old_faces):
        raise ValueError('Ocular collar source face is out of range')
    value = np.zeros(2)
    for vertex, weight in zip(seam[indices], weights):
        if weight:
            match = np.flatnonzero(old_faces[face_index] == vertex)
            if len(match) != 1:
                raise ValueError('Ocular collar ancestry crosses its retained source face')
            value += context['old_uv'][face_index, match[0]] * weight
    return value


def _lid_coordinates(actor, root, context):
    ocular = actor.get('ocular_region')
    if not isinstance(ocular, dict) or ocular.get('profile') != 'makehuman_hm08':
        raise ValueError('Lid appearance requires the retained MakeHuman ocular owner')
    entries, parents, receipts = [], set(), []
    seam = context['mapping']['seam_source_vertices']
    old_faces = context['mapping']['crop_faces']
    for eye in ocular['eyes']:
        for lid in eye['lids']:
            part = context['parts'][lid['part_id']]
            path, receipt = _reference(lid['ancestry'], root, 'ocular ancestry')
            with np.load(path, allow_pickle=False) as archive:
                data = {key: archive[key].copy() for key in archive.files}
            indices, weights = data.get('source_indices'), data.get('source_weights')
            fixed = lid['fixed_collar_vertex_count']
            count = len(lid['attachment_vertices'])
            n = part['vertex_count']
            face_count = lid['fixed_collar_triangle_count']
            parent_faces = data.get('collar_source_face_indices', np.empty(0))
            if (indices is None or weights is None or indices.dtype.kind not in 'iu'
                    or indices.shape != (n, 3) or weights.shape != indices.shape
                    or np.any(indices < 0) or np.any(indices >= len(seam))
                    or not np.isfinite(weights).all() or np.any(weights < 0)
                    or not np.allclose(weights.sum(1), 1., rtol=0, atol=.0000000001)
                    or fixed < 0 or fixed >= n or count < 3 or (n - fixed) % count
                    or face_count < 1 or face_count >= part['face_count']
                    or parent_faces.dtype.kind not in 'iu' or parent_faces.shape != (face_count,)
                    or data.get('radial_fraction', np.empty(0)).shape != (n,)):
                raise ValueError('Invalid retained ocular source correspondence')
            if not np.array_equal(np.asarray(lid['attachment_vertices']), part['vertex_start'] + fixed + np.arange(count)):
                raise ValueError('Ocular sleeve attachment no longer matches the retained radial grid')
            radial = np.asarray(data['radial_fraction'][fixed:]).reshape(-1, count)
            if not np.array_equal(radial, np.broadcast_to(radial[:, :1], radial.shape)):
                raise ValueError('Ocular radial rows have inconsistent source parameters')
            row_indices = indices[fixed:].reshape(-1, count, 3)
            row_weights = weights[fixed:].reshape(-1, count, 3)
            if (not np.array_equal(row_indices, np.broadcast_to(row_indices[0], row_indices.shape))
                    or not np.array_equal(row_weights, np.broadcast_to(row_weights[0], row_weights.shape))):
                raise ValueError('Ocular radial rows no longer share their retained source ancestry')
            retained = context['positions'][part['vertex_start']:part['vertex_start'] + fixed + count]
            ancestor_positions = context['positions'][indices[:fixed + count]]
            reconstructed = np.sum(ancestor_positions * weights[:fixed + count, :, None], axis=1)
            source_error = float(np.max(np.abs(retained - reconstructed)))
            if source_error > .0000001:
                raise ValueError('Ocular collar/attachment geometry differs from retained source ancestry')
            entries.append({'eye': eye, 'lid': lid, 'part': part, 'data': data,
                            'fixed': fixed, 'count': count, 'radial': radial[:, 0],
                            'source_ancestry_max_component_error_m': source_error})
            parents.update(map(int, data['collar_source_face_indices']))
            receipts.append(receipt)
    if any(index < 0 or index >= len(old_faces) for index in parents):
        raise ValueError('Ocular collar parent face is outside the source crop')
    incidence = [set() for _ in context['mapping']['crop_vertices']]
    for face in parents:
        for vertex in old_faces[face]:
            incidence[vertex].add(face)

    def anchor(indices, weights):
        used = set(map(int, seam[indices[weights > .0000000000001]]))
        candidates = set.intersection(*(incidence[index] for index in used)) if used else set()
        if not candidates:
            raise ValueError('Ocular attachment has no exact original collar triangle')
        choices = np.array([_collar_uv(face, indices, weights, context) for face in sorted(candidates)])
        if np.ptp(choices, axis=0).max() > .0000001:
            raise ValueError('Ocular attachment crosses an unresolved original UV seam')
        return choices[0]

    for entry in entries:
        fixed, count, data = entry['fixed'], entry['count'], entry['data']
        entry['attachment_uv'] = np.asarray([anchor(data['source_indices'][fixed + i], data['source_weights'][fixed + i]) for i in range(count)])
    eye_lenses = {}
    for eye in ocular['eyes']:
        pair = {entry['lid']['kind']: entry for entry in entries if entry['eye']['id'] == eye['id']}
        if set(pair) != {'upper', 'lower'} or not np.array_equal(pair['upper']['radial'], pair['lower']['radial']):
            raise ValueError('Ocular source needs matched upper and lower radial strips')
        cut_radius = eye['geometry']['source_collar']['cut_radius_m']
        # The contact radius is measured from actual retained inner vertices,
        # so this extension does not import a camera- or image-specific value.
        inner = context['positions'][np.asarray(pair['upper']['lid']['inner_vertices']
                                               + pair['lower']['lid']['inner_vertices'])]
        radius_rows = np.linalg.norm(inner - np.asarray(eye['centre_m']), axis=1)
        contact_radius = float(radius_rows.mean())
        if float(np.ptp(radius_rows)) > .0000001 or not np.isfinite(cut_radius) or cut_radius <= contact_radius:
            raise ValueError('Ocular contact/collar radii cannot define a bounded source UV extension')
        lens, receipt = _lens_rows(pair['upper']['attachment_uv'], pair['lower']['attachment_uv'],
                                   pair['upper']['radial'], contact_radius / cut_radius)
        receipt.update(contact_radius_m=contact_radius, source_collar_radius_m=float(cut_radius))
        eye_lenses[eye['id']] = (lens, receipt)
    outputs, reports = {}, []
    for entry in entries:
        lid, part, data = entry['lid'], entry['part'], entry['data']
        fixed, count = entry['fixed'], entry['count']
        start = part['vertex_start']
        faces = context['faces'][part['face_start']:part['face_start'] + part['face_count']] - start
        if np.any(faces < 0) or np.any(faces >= part['vertex_count']):
            raise ValueError('Ocular faces exceed their retained part')
        lens, lens_receipt = eye_lenses[entry['eye']['id']]
        vertices_uv = np.zeros((part['vertex_count'], 2), float)
        vertices_uv[fixed:] = lens[lid['kind']].reshape(-1, 2)
        collar_corners = []
        for face, original in zip(faces, data['collar_source_face_indices']):
            values = [_collar_uv(int(original), data['source_indices'][vertex], data['source_weights'][vertex], context) for vertex in face]
            collar_corners.append(values)
            vertices_uv[face] = values
        corners = vertices_uv[faces]
        corners[:len(collar_corners)] = np.asarray(collar_corners)
        corners = corners.astype('<f4')
        signed = _signed_double_area(corners)
        sleeve = signed[len(collar_corners):]
        if (not np.isfinite(corners).all() or np.any(corners < 0) or np.any(corners > 1)
                or np.any(signed == 0) or not (np.all(sleeve > 0) or np.all(sleeve < 0))):
            raise ValueError('Authored ocular extension has collapsed, flipped or out-of-chart corners')
        attachment = lens[lid['kind']][0].astype('<f4')
        error = float(np.max(np.abs(attachment - entry['attachment_uv'].astype('<f4'))))
        if error > np.finfo(np.float32).eps:
            raise ValueError('Authored ocular extension changed its source attachment')
        outputs[part['id']] = corners
        reports.append({'part_id': part['id'], 'eye_id': entry['eye']['id'], 'lid_kind': lid['kind'],
            'triangles': len(faces), 'fixed_collar_triangles': len(collar_corners),
            'sleeve_triangles': len(sleeve), 'sleeve_collapsed_triangles': 0, 'sleeve_flipped_triangles': 0,
            'minimum_abs_double_uv_area': float(np.min(np.abs(signed))),
            'attachment_uv_max_error_float32': error,
            'source_ancestry_max_component_error_m': entry['source_ancestry_max_component_error_m'],
            'method': 'exact source collar corners plus authored radial source-socket UV lens',
            'extension': lens_receipt,
            'texture_recipe': {'status': 'authored_lid_appearance_required',
                'original_eye_hole_is_not_observed_skin': True,
                'fixed_collar': 'exact original OBJ corner sampling',
                'new_sleeve': 'synthesize from surrounding periocular skin and preserve the attachment boundary; do not copy the original dark socket image',
                'attachment_uv': entry['attachment_uv'].tolist(),
                'radial_rows': entry['radial'].tolist(),
                'source_collar': {
                    'mapping': context['source_mapping'],
                    'parent_crop_triangle_indices': data['collar_source_face_indices'].tolist(),
                    'parent_body_triangle_indices': context['old_source_ids'][data['collar_source_face_indices']].tolist(),
                    'parent_uv_corners': context['old_uv'][data['collar_source_face_indices']].tolist(),
                    'retained_collar_uv_corners_float32': corners[:len(collar_corners)].tolist()},
                'coordinate_packing': 'An optional per-part affine atlas packing must transform both this corner array and its authored texture recipe.'}})
    canthi_error = 0.
    for lens, _ in eye_lenses.values():
        canthi_error = max(canthi_error, float(np.max(np.abs(lens['upper'][:, [0, -1]].astype('<f4') - lens['lower'][:, [0, -1]].astype('<f4')))))
    if canthi_error:
        raise ValueError('Upper/lower authored source charts disagree at their shared canthi')
    return outputs, reports, receipts, canthi_error


def _rectangular_lid_layout(source_dimensions, reports):
    """A source pixel block and separate, adequately sampled tissue strips."""
    dimensions = np.asarray(source_dimensions)
    if (dimensions.shape != (2,) or dimensions.dtype.kind not in 'iu'
            or np.any(dimensions < 2) or np.any(dimensions > 3072)):
        raise ValueError('Rectangular lid charts require integer source image dimensions between 2 and 3072')
    width, height = map(int, dimensions)
    gutter, arc_span, radial_span = 16, 1024, 256
    origin_x = width + 4 * gutter
    charts = []
    for index, part in enumerate(reports):
        origin_y = gutter + index * (radial_span + 1 + 2 * gutter)
        charts.append({'part_id': part['part_id'], 'eye_id': part['eye_id'],
                       'lid_kind': part['lid_kind'], 'origin_pixels': [origin_x, origin_y],
                       'span_pixels': [arc_span, radial_span], 'gutter_pixels': gutter})
    required = max(origin_x + arc_span + 1 + gutter, height + 2 * gutter,
                   len(charts) * (radial_span + 1 + 2 * gutter))
    size = 1 << (int(required) - 1).bit_length()
    if not charts or size > 4096:
        raise ValueError('Rectangular lid source block and padded charts exceed the 4096 atlas limit')
    return {'schema': 'imaginery.periocular-rectangular-layout.v2',
            'source_dimensions': [width, height], 'atlas_dimensions': [size, size],
            'source_block_origin_pixels': [gutter, gutter], 'source_block_gutter_pixels': gutter,
            'source_block_rescaled': False, 'charts': charts,
            'chart_mapping': 'pixel centres at origin + 0.5 + [arc_parameter, radial_fraction] * span',
            'donor_minimum_distance_pixels': 8., 'donor_radial_depth_pixels': 4.,
            'boundary_transition_radial_fraction': .25, 'contact_blend_start_radial_fraction': .25}


def _rectangular_lid_coordinates(actor, values, reports, layout):
    """Split only shader coordinates; the retained actor is never rewritten."""
    result, output_reports = {}, []
    sizes = np.asarray(layout['source_dimensions'], float)
    atlas = np.asarray(layout['atlas_dimensions'], float)
    source_origin = np.asarray(layout['source_block_origin_pixels'], float)
    parts = {part['id']: part for part in actor['rest_mesh']['parts']}
    owners = {lid['part_id']: lid for eye in actor['ocular_region']['eyes'] for lid in eye['lids']}
    charts = {chart['part_id']: chart for chart in layout['charts']}
    for report in reports:
        identifier = report['part_id']
        part, lid, chart = parts[identifier], owners[identifier], charts[identifier]
        faces = np.asarray(actor['rest_mesh']['faces'][part['face_start']:part['face_start'] + part['face_count']], np.int64)
        faces = faces - part['vertex_start']
        collar_count = report['fixed_collar_triangles']
        fixed = lid['fixed_collar_vertex_count']
        count = len(lid['attachment_vertices'])
        radial = np.asarray(report['texture_recipe']['radial_rows'], float)
        sleeve = faces[collar_count:] - fixed
        if (np.any(sleeve < 0) or np.any(sleeve >= len(radial) * count)
                or part['vertex_count'] != fixed + len(radial) * count):
            raise ValueError('Rectangular tissue charts require the retained complete radial grid')
        coordinates = np.column_stack((np.tile(np.arange(count) / (count - 1), len(radial)),
                                       np.repeat(radial, count)))
        pixel_coordinates = (np.asarray(chart['origin_pixels']) + .5
                             + coordinates * np.asarray(chart['span_pixels']))
        corners = np.empty_like(values[identifier])
        corners[:collar_count] = ((values[identifier][:collar_count].astype(float) * sizes
                                   + source_origin) / atlas).astype('<f4')
        corners[collar_count:] = (pixel_coordinates[sleeve] / atlas).astype('<f4')
        areas = _signed_double_area(corners)
        moving_areas = areas[collar_count:]
        if (not np.isfinite(corners).all() or np.any(corners < 0) or np.any(corners > 1)
                or np.any(areas == 0) or not (np.all(moving_areas > 0) or np.all(moving_areas < 0))):
            raise ValueError('Rectangular tissue chart folds, collapses or leaves its atlas')
        # These UV seams are intentional: source collar pixels and authored
        # tissue are distinct charts, with a measured colour seam obligation.
        entry = dict(report)
        entry.pop('attachment_uv_max_error_float32', None)
        entry.update(method='exact source collar pixel coordinates plus independent rectangular radial tissue chart',
                     minimum_abs_double_uv_area=float(np.min(np.abs(areas))),
                     attachment_source_uv_retained=True,
                     collar_pixel_correspondence_max_error=float(np.max(np.abs(
                         corners[:collar_count].astype(float) * atlas - source_origin
                         - values[identifier][:collar_count].astype(float) * sizes))))
        recipe = dict(report['texture_recipe'])
        recipe.update(coordinate_packing=chart,
                      new_sleeve='authored linear-RGB blend of supported exterior skin donors; coupled canthus and contact boundaries',
                      source_socket_uv_is_not_used_by_moving_tissue=True)
        entry['texture_recipe'] = recipe
        result[identifier], output_reports = corners, output_reports + [entry]
    return result, output_reports


def makehuman_coordinates(actor, root, part_ids=None, *, lid_chart_layout='source_socket_v1',
                          source_image_dimensions=None):
    """Return {part_id: Float32[F,3,2]} plus dependency and authorship evidence.

    Anatomy/collar corners come from exact template topology and source corner
    UVs. Newly created sleeve tissue uses a declared bounded chart extension.
    The caller owns immutable payload storage, material assignment and texture
    authorship. This adapter makes no source or filesystem writes.
    """
    if lid_chart_layout not in {'source_socket_v1', 'rectangular_v2'}:
        raise ValueError('Unknown authored lid chart layout')
    if lid_chart_layout == 'rectangular_v2' and source_image_dimensions is None:
        raise ValueError('Rectangular lid charts require their retained source image dimensions')
    context = _source_context(actor, root)
    lids = [lid['part_id'] for eye in actor.get('ocular_region', {}).get('eyes', []) for lid in eye['lids']]
    allowed = [context['skin_id']] + lids
    if isinstance(part_ids, str):
        raise ValueError('MakeHuman appearance part selection must be a list of part IDs')
    selected = allowed if part_ids is None else list(part_ids)
    if (not selected or any(not isinstance(value, str) for value in selected)
            or len(set(selected)) != len(selected) or not set(selected) <= set(allowed)):
        raise ValueError('MakeHuman appearance part selection is absent, repeated or unsupported')
    if lid_chart_layout == 'rectangular_v2' and (not lids or not set(lids) <= set(selected)):
        raise ValueError('Rectangular lid texture ownership requires every retained upper and lower lid')
    outputs, part_reports = {}, []
    if context['skin_id'] in selected:
        value = context['current_uv'].astype('<f4')
        if not np.isfinite(value).all() or np.any(_signed_double_area(value) == 0):
            raise ValueError('Pinned anatomy appearance has invalid source UV triangles')
        outputs[context['skin_id']] = value
        part_reports.append({'part_id': context['skin_id'], 'triangles': len(value),
            'method': 'exact retained template vertex IDs and pinned original OBJ corner UVs',
            'source_body_triangle_indices': context['current_source_ids'].tolist(),
            'source_corner_uv_exact_float32': True, 'nearest_lookup_used': False})
    dependencies = list(context['dependencies'])
    canthi_error, layout, support = None, None, None
    if any(part in lids for part in selected):
        lid_values, reports, references, canthi_error = _lid_coordinates(actor, root, context)
        if lid_chart_layout == 'rectangular_v2':
            layout = _rectangular_lid_layout(source_image_dimensions, reports)
            lid_values, reports = _rectangular_lid_coordinates(actor, lid_values, reports, layout)
            # Retain the exact local OBJ triangles that can support the donor
            # footprints. The texture producer verifies actual sampled texels
            # against these triangles and excludes both source socket holes.
            local = np.zeros(len(context['old_uv']), dtype=bool)
            source_size = np.asarray(layout['source_dimensions'], float)
            margin = (layout['donor_minimum_distance_pixels'] + layout['donor_radial_depth_pixels'] + 2) / source_size
            for row in reports:
                boundary = np.asarray(row['extension']['source_boundary_uv'])
                low, high = boundary.min(0) - margin, boundary.max(0) + margin
                local |= ((context['old_uv'].min(1) <= high).all(1)
                          & (context['old_uv'].max(1) >= low).all(1))
            support = {'source_body_triangle_indices': context['old_source_ids'][local].tolist(),
                       'uv_corners': context['old_uv'][local].tolist(),
                       'role': 'Exact source skin UV support for exterior donor filter footprints; socket interiors are excluded separately'}
            canthi_error = None
        outputs.update({key: value for key, value in lid_values.items() if key in selected})
        part_reports.extend(row for row in reports if row['part_id'] in selected)
        dependencies.extend(references)
    result = {'schema': 'imaginery.makehuman-appearance-coordinates.v2' if layout else 'imaginery.makehuman-appearance-coordinates.v1',
        'profile': 'makehuman_hm08', 'uv_convention': 'top-origin image coordinates; v=1-original_OBJ_v',
        'source_references': dependencies, 'part_ids': selected, 'parts': part_reports,
        'canonical_affine_max_component_error_m': context['affine_max_component_error_m'],
        'shared_canthi_uv_max_error_float32': canthi_error,
        'original_actor_rest_mesh_metric_domain_rig_skin_controls_preserved': True,
        'source_modified': False, 'files_written': False,
        'appearance_scope': 'Original anatomy/collar source coordinates; explicit authored extension for newly created eyelid tissue. No texture, visual or final product acceptance.'}
    if layout:
        result.update(lid_atlas_layout=layout, donor_skin_support=support,
                      shared_canthi_sampling='Separate charts require coupled source sampling and a measured texture seam receipt')
    return outputs, result
