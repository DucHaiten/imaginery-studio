"""Pinned anatomical eye and eyelid ownership for the retained hm08 head.

This adapter reads source joints, weights and the existing UV seam ancestry.
It does not change topology, create a second actor or infer new skin weights.
The ocular binder owns any socket-face removal and its explicit rebind.
"""
from __future__ import annotations

import copy
import json

import numpy as np

from .oral_makehuman import PINNED, _normalised_source_weights, _obj
from .oral_region import _checked_reference, _store_arrays


def _unit(value, label):
    value = np.asarray(value, dtype=float)
    if value.shape != (3,) or not np.isfinite(value).all() or np.linalg.norm(value) <= .000000001:
        raise ValueError(label + ' must be a finite nonzero direction')
    return value / np.linalg.norm(value)


def _split_rim(rim, vertices, right, up):
    """Two source arcs, both from lateral minimum to maximum, sharing canthi."""
    rim = np.asarray(rim, dtype=np.int64)
    if rim.ndim != 1 or len(rim) < 4 or len(np.unique(rim)) != len(rim):
        raise ValueError('An ocular rim must be a simple source cycle')
    points = np.asarray(vertices)[rim]
    lateral = points @ np.asarray(right)
    first, last = int(np.argmin(lateral)), int(np.argmax(lateral))
    if first == last or lateral[last] - lateral[first] <= .000000001:
        raise ValueError('An ocular rim needs measurable canthus separation')
    ordered = np.roll(rim, -first)
    end = int(np.flatnonzero(ordered == rim[last])[0])
    a = ordered[:end + 1]
    b = np.r_[ordered[0], ordered[:end - 1:-1]]
    if len(a) < 3 or len(b) < 3:
        raise ValueError('Both ocular lid arcs must include an interior vertex')
    height_a = float(np.mean(np.asarray(vertices)[a[1:-1]] @ up))
    height_b = float(np.mean(np.asarray(vertices)[b[1:-1]] @ up))
    if abs(height_a - height_b) <= .000000001:
        raise ValueError('Source ocular upper and lower arcs have no vertical separation')
    upper, lower = (a, b) if height_a > height_b else (b, a)
    return upper, lower


def _retained_faces(source_faces, source_indices, current_faces):
    """Resolve source triangle identities through every current UV corner."""
    source_faces = np.asarray(source_faces, dtype=np.int64)
    source_indices = np.asarray(source_indices, dtype=np.int64)
    current_faces = np.asarray(current_faces, dtype=np.int64)
    wanted = {tuple(sorted(map(int, row))) for row in source_faces}
    if len(wanted) != len(source_faces):
        raise ValueError('Source ocular socket contains repeated triangle identities')
    observed = [tuple(sorted(map(int, row))) for row in source_indices[current_faces]]
    retained = np.asarray([index for index, key in enumerate(observed) if key in wanted], dtype=np.int64)
    if len(retained) != len(wanted) or len({observed[index] for index in retained}) != len(wanted):
        raise ValueError('Retained anatomy must preserve every source socket triangle exactly once')
    return retained


def _socket(vertices, faces, centre, face_height):
    """The source's connected inward-facing bag and its one outer rim."""
    import trimesh
    from .reconstruction_surface import boundary_loops
    mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
    relative = np.asarray(mesh.triangles_center) - centre
    selected = ((np.einsum('ij,ij->i', np.asarray(mesh.face_normals), relative) < 0) &
                (np.linalg.norm(relative, axis=1) < face_height * .22))
    indices = np.flatnonzero(selected)
    if not len(indices):
        raise ValueError('Pinned eye joint has no inward-facing source socket')
    partial = trimesh.Trimesh(vertices=vertices, faces=np.asarray(faces)[selected], process=False)
    components = trimesh.graph.connected_components(partial.face_adjacency,
        nodes=np.arange(len(indices)), min_len=1)
    if not components:
        raise ValueError('Pinned ocular socket has no connected source region')
    component = max(components, key=lambda row: np.asarray(partial.area_faces)[row].sum())
    triangles = np.asarray(faces)[indices[component]]
    rings = boundary_loops(triangles)
    if len(rings) != 1:
        raise ValueError('Pinned ocular socket must retain one complete source rim')
    return triangles, np.asarray(rings[0], dtype=np.int64)


def _rim_correspondence(rim, source_indices):
    groups = [np.flatnonzero(source_indices == vertex).astype(np.int64) for vertex in rim]
    if any(not len(group) for group in groups):
        raise ValueError('Retained anatomy omits a source ocular rim vertex')
    # UV duplicates have equal positions, but are separate authored corners.
    # Consumers receive all of them; the representative cycle is for ordering.
    return np.asarray([group[0] for group in groups], dtype=np.int64), groups


def makehuman_definition(source, root, args):
    """Describe left/right ocular regions without modifying retained source.

    All geometry indices and support arrays are local to ``skin_part_id``.
    ``rim_vertex_groups`` includes each UV seam duplicate for its ordered source
    rim vertex. Upper and lower arcs share only their two source canthi.
    """
    from .authoring_geometry import _read, _target
    from .portrait_detail import _fit_sphere
    actor = source['actors'][args['actor_id']]
    inputs = copy.deepcopy(args['source'])
    references, paths = {}, {}
    for key in ('base', 'rig', 'weights'):
        reference = inputs[key]
        path = _checked_reference(reference, root)
        if reference['sha256'] != PINNED[key]:
            raise ValueError('MakeHuman ocular profile requires its pinned CC0 ' + key + ' source')
        references[key] = copy.deepcopy(reference)
        paths[key] = path
    paths['mapping'] = _checked_reference(inputs['mapping'], root)
    references['mapping'] = copy.deepcopy(inputs['mapping'])
    skin_part = args.get('skin_part_id', 'anatomy')
    entity, part = _target(source, actor['entity_id'], skin_part)
    target = _read(part, root)
    base, _, polygons, groups = _obj(paths['base'])
    with np.load(paths['mapping'], allow_pickle=False) as mapping:
        source_indices = mapping['template_vertex_indices'].copy()
        semantic = mapping['semantic_vertices'].copy()
    count = len(target['vertices'])
    if (source_indices.dtype.kind not in 'iu' or source_indices.shape != (count,) or
            np.any(source_indices < 0) or np.any(source_indices >= len(base))):
        raise ValueError('MakeHuman ocular mapping lost its retained anatomy vertices')
    if (semantic.dtype.kind not in 'iu' or semantic.ndim != 1 or len(semantic) <= 152 or
            np.any(semantic < 0) or np.any(semantic >= count)):
        raise ValueError('MakeHuman ocular mapping lost its retained semantic vertices')
    original = base[source_indices]
    affine = np.linalg.lstsq(np.c_[original, np.ones(count)], target['vertices'], rcond=None)[0]
    residual = float(np.max(np.abs(np.c_[original, np.ones(count)] @ affine - target['vertices'])))
    if residual > .0000001 or np.linalg.det(affine[:3]) <= 0:
        raise ValueError('MakeHuman ocular adapter requires retained canonical affine correspondence')
    def local(points):
        points = np.asarray(points, dtype=float)
        return np.c_[points, np.ones(len(points))] @ affine
    frame = {'right': _unit(affine[0], 'source right'),
             'up': _unit(affine[1], 'source up'),
             'forward': _unit(affine[2], 'source forward')}
    # The current profile is a scaled rigid canonical frame, not a deformed
    # head approximation. Source sphere radii and bone directions use that frame.
    gram = np.asarray(list(frame.values())) @ np.asarray(list(frame.values())).T
    scales = np.linalg.norm(affine[:3], axis=1)
    if not np.allclose(gram, np.eye(3), rtol=0, atol=.000001) or np.ptp(scales) > scales.mean() * .000001:
        raise ValueError('MakeHuman ocular profile requires a canonical uniform metric frame')
    face_height = float((target['vertices'][semantic[10]] - target['vertices'][semantic[152]]) @ frame['up'])
    if not .05 <= face_height <= .4:
        raise ValueError('Retained ocular face height must lie between 50 and 400 mm')
    rig = json.loads(paths['rig'].read_text())
    weights = json.loads(paths['weights'].read_text())
    if rig['license'] != 'CC0' or weights['license'] != 'CC0':
        raise ValueError('Pinned MakeHuman ocular source license changed')
    names, normalized, raw_total = _normalised_source_weights(weights, len(base))
    body_faces = np.asarray([[polygon[0][0], polygon[index][0], polygon[index + 1][0]]
        for polygon, group in zip(polygons, groups) if group == 'body'
        for index in range(1, len(polygon) - 1)], dtype=np.int64)
    canonical = local(base)
    def joint(name):
        return local([base[rig['joints'][name]].mean(0)])[0]
    def bone(name):
        record = rig['bones'][name]
        pivot, tip = joint(record['head']), joint(record['tail'])
        plane = np.asarray([joint(value) for value in rig['planes'][record['rotation_plane']]])
        axis = _unit(np.cross(plane[1] - plane[0], plane[2] - plane[0]), 'source lid hinge')
        if np.dot(axis, frame['right']) < 0:
            axis = -axis
        return {'source_bone': name, 'pivot_m': pivot, 'tip_m': tip,
                'direction': _unit(tip - pivot, 'source bone direction'), 'axis': axis,
                'source_head_vertices': list(rig['joints'][record['head']]),
                'source_tail_vertices': list(rig['joints'][record['tail']]),
                'source_rotation_plane': record['rotation_plane']}
    source_frames = {side: {role: bone(name + '.' + suffix)
        for role, name in [('eye', 'eye'), ('upper_lid', 'orbicularis03'), ('lower_lid', 'orbicularis04')]}
        for side, suffix in [('left', 'L'), ('right', 'R')]}
    from .meshes import active_geometry_parts
    candidates = []
    specified = args.get('eye_part_ids')
    if specified is not None and (not isinstance(specified, dict) or set(specified) != {'left', 'right'} or
                                  any(not isinstance(value, str) or not value for value in specified.values()) or
                                  len(set(specified.values())) != 2):
        raise ValueError('Ocular eye_part_ids must name distinct left and right source parts')
    for eye_part in active_geometry_parts(entity):
        identifier = eye_part.get('id')
        if (specified is not None and identifier in specified.values()) or (
                specified is None and isinstance(identifier, str) and identifier.startswith(('eye-', 'eye_'))):
            arrays = _read(eye_part, root)
            centre, radius, sphere_error = _fit_sphere(arrays['vertices'])
            candidates.append({'part_id': identifier, 'centre_m': centre, 'radius_m': radius,
                'sphere_fit_max_error_m': sphere_error, 'source_mesh': {'path': arrays['path'], 'sha256': arrays['sha256']}})
    if len(candidates) != 2:
        raise ValueError('MakeHuman ocular profile requires two declared retained spherical eye parts')
    if specified is None:
        from scipy.optimize import linear_sum_assignment
        distances = np.asarray([[np.linalg.norm(record['centre_m'] - source_frames[side]['eye']['pivot_m'])
            for record in candidates] for side in ('left', 'right')])
        rows, columns = linear_sum_assignment(distances)
        chosen = {('left', 'right')[row]: candidates[column] for row, column in zip(rows, columns)}
    else:
        chosen = {side: next(row for row in candidates if row['part_id'] == identifier)
                  for side, identifier in specified.items()}
    source_trace = {'source_vertex_indices': source_indices, 'source_to_local_affine': affine,
        'normalized_bone_weights_float32': normalized, 'raw_weight_total_float32': raw_total}
    eyes = []
    seen_faces = set()
    for side, suffix in [('left', 'L'), ('right', 'R')]:
        frames = source_frames[side]
        sphere = chosen[side]
        if np.linalg.norm(sphere['centre_m'] - frames['eye']['pivot_m']) > sphere['radius_m']:
            raise ValueError('Declared spherical eye part does not cover its source anatomical pivot')
        socket, source_rim = _socket(canonical, body_faces, frames['eye']['pivot_m'], face_height)
        face_indices = _retained_faces(socket, source_indices, target['faces'])
        if seen_faces & set(face_indices.tolist()):
            raise ValueError('The two source ocular regions overlap')
        seen_faces.update(face_indices.tolist())
        rim, rim_groups = _rim_correspondence(source_rim, source_indices)
        upper_source, lower_source = _split_rim(source_rim, canonical, frame['right'], frame['up'])
        upper, upper_groups = _rim_correspondence(upper_source, source_indices)
        lower, lower_groups = _rim_correspondence(lower_source, source_indices)
        upper_support = normalized[names.index('orbicularis03.' + suffix), source_indices].astype(float)
        lower_support = normalized[names.index('orbicularis04.' + suffix), source_indices].astype(float)
        if not np.any(upper_support) or not np.any(lower_support):
            raise ValueError('Retained ocular region has no upper or lower source skin support')
        signed = np.linalg.norm(target['vertices'][rim] - sphere['centre_m'], axis=1) - sphere['radius_m']
        source_trace.update({side + '_source_socket_faces': socket, side + '_source_rim': source_rim,
            side + '_socket_face_indices': face_indices, side + '_upper_support': upper_support,
            side + '_lower_support': lower_support, side + '_rim_representatives': rim})
        eyes.append({'id': side, 'source_side': suffix, 'source_eye_part_id': sphere['part_id'],
            'centre_m': sphere['centre_m'], 'radius_m': sphere['radius_m'],
            'source_pivot_m': frames['eye']['pivot_m'], 'source_frames': frames,
            'source_mesh': sphere['source_mesh'], 'frame': copy.deepcopy(frame),
            'socket_face_indices': face_indices, 'rim_vertices': rim,
            'rim_vertex_groups': rim_groups, 'source_rim_vertices': source_rim,
            'upper_rim': upper, 'lower_rim': lower,
            'upper_rim_vertex_groups': upper_groups, 'lower_rim_vertex_groups': lower_groups,
            'canthus_vertices': np.asarray([upper[0], upper[-1]], dtype=np.int64),
            'upper_support': upper_support, 'lower_support': lower_support,
            'diagnostics': {'source_socket_triangles': len(socket), 'retained_socket_triangles': len(face_indices),
                'source_socket_vertices': len(np.unique(socket)), 'source_rim_vertices': len(source_rim),
                'retained_rim_corners': sum(len(group) for group in rim_groups),
                'upper_supported_vertices': int(np.count_nonzero(upper_support)),
                'lower_supported_vertices': int(np.count_nonzero(lower_support)),
                'rim_signed_sphere_clearance_min_m': float(signed.min()),
                'rim_signed_sphere_clearance_max_m': float(signed.max()),
                'sphere_fit_max_error_m': float(sphere['sphere_fit_max_error_m']),
                'source_pivot_to_retained_centre_m': float(np.linalg.norm(sphere['centre_m'] - frames['eye']['pivot_m']))}})
    trace = _store_arrays(root, 'ocular-makehuman-source', source_trace)
    return {'skin_part_id': skin_part, 'frame': frame, 'eyes': eyes,
        'sources': [*references.values(), *[copy.deepcopy(chosen[side]['source_mesh']) for side in ('left', 'right')], trace],
        'provenance': {'profile': 'MakeHuman hm08 retained canonical affine', 'license': 'CC0',
            'affine_max_component_error_m': residual, 'face_height_m': face_height, 'bone_order': names,
            'source_side_map': {'left': 'L', 'right': 'R'},
            'source_weight_rule': 'official Float32 normalization and threshold; exact upper/lower orbicularis source rows at every retained UV corner',
            'source_socket_rule': 'connected inward-facing source triangles within 0.22 face heights of the source eye joint',
            'topology_change': 'none in adapter; socket_face_indices declare the only removable source faces',
            'derived_source_arrays': trace}}
