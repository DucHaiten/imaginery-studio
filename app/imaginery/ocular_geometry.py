"""Source-anchored eyelid sleeves with measured piecewise spherical closure.

The original skin rim never moves. New radial strips connect every original
rim edge to an inner edge on a declared clearance sphere. The inner edges use
one shared horizontal parameter and close onto one shared seam. Consumers use
the returned linear targets and the recorded source-edge ancestry.
"""
from __future__ import annotations

import copy
import math

import numpy as np


def _unit_rows(value):
    length = np.linalg.norm(value, axis=-1, keepdims=True)
    if not np.isfinite(length).all() or np.any(length <= .000000000001):
        raise ValueError('Ocular sleeve interpolation lost its nonzero radial direction')
    return value / length


def _integer(value, label, minimum, maximum):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)) or not minimum <= value <= maximum:
        raise ValueError(label + ' must be an integer in ' + str(minimum) + '..' + str(maximum))
    return int(value)


def _arc(vertices, indices):
    indices = np.asarray(indices)
    if (indices.ndim != 1 or indices.dtype.kind not in 'iu' or len(indices) < 3 or
            len(np.unique(indices)) != len(indices) or np.any(indices < 0) or np.any(indices >= len(vertices))):
        raise ValueError('An ocular sleeve needs one ordered simple source lid arc')
    points = np.asarray(vertices)[indices]
    length = np.linalg.norm(np.diff(points, axis=0), axis=1)
    if np.any(length <= .000000001):
        raise ValueError('Source eyelid arc has a collapsed edge')
    parameter = np.r_[0., np.cumsum(length)]
    parameter /= parameter[-1]
    return {'indices': indices.astype(np.int64), 'points': points, 'parameter': parameter}


def _sample_arc(arc, parameter):
    edge = np.clip(np.searchsorted(arc['parameter'], parameter, side='right') - 1,
                   0, len(arc['parameter']) - 2)
    fraction = ((parameter - arc['parameter'][edge]) /
                (arc['parameter'][edge + 1] - arc['parameter'][edge]))
    fraction = np.clip(fraction, 0., 1.)
    pairs = np.column_stack((arc['indices'][edge], arc['indices'][edge + 1]))
    points = ((1. - fraction[:, None]) * arc['points'][edge] +
              fraction[:, None] * arc['points'][edge + 1])
    return points, pairs, fraction


def _shared_parameters(arcs, samples):
    """Coalesce cross-arc samples that cannot form distinct Float32 strips.

    An authored breakpoint is still sampled at its exact own-arc parameter.
    Only the common interior curve uses the grouped parameter. This preserves
    every original corner without creating sub-ULP triangles in another arc.
    """
    points = np.concatenate([arc['points'] for arc in arcs.values()])
    ulp = float(np.max(np.abs(np.spacing(np.asarray(points, dtype=np.float32)))))
    length = min(float(np.linalg.norm(np.diff(arc['points'], axis=0), axis=1).sum()) for arc in arcs.values())
    tolerance = max(.000000000001, 16 * ulp / length)
    candidates = [(float(value), None) for value in np.linspace(0., 1., samples)]
    candidates += [(float(value), name) for name, arc in arcs.items() for value in arc['parameter']]
    candidates.sort(key=lambda item: item[0])
    groups = []
    for value, owner in candidates:
        if (groups and value - groups[-1][0][0] <= tolerance and
                (owner is None or not any(tag == owner for _, tag in groups[-1]))):
            groups[-1].append((value, owner))
        else:
            groups.append([(value, owner)])
    common = []
    per_arc = {name: [] for name in arcs}
    for group in groups:
        authored = [value for value, tag in group if tag is not None]
        value = float(np.mean(authored or [item[0] for item in group]))
        common.append(value)
        for name in arcs:
            owned = [entry for entry, tag in group if tag == name]
            per_arc[name].append(owned[0] if owned else value)
    common = np.asarray(common)
    return common, {name: np.asarray(values) for name, values in per_arc.items()}, tolerance


def _opening_envelope(arcs, parameter, centre, right, up):
    """Anterior opening envelope of the complete, possibly folded source rim.

    Source lacrimal folds may reverse horizontal direction. Their attachment
    stays ordered on those exact edges, while the inner spherical edge uses
    the top/bottom boundary envelope at common horizontal coordinates.
    """
    points = [arc['points'] for arc in arcs.values()]
    endpoints = [np.column_stack(((value - centre) @ right, (value - centre) @ up)) for value in points]
    left = min(float(value[:, 0].min()) for value in endpoints)
    rightmost = max(float(value[:, 0].max()) for value in endpoints)
    if rightmost - left <= .000000001:
        raise ValueError('Source ocular rim has no horizontal opening')
    lower, upper = [], []
    for horizontal in left + parameter * (rightmost - left):
        intersections = []
        for line in endpoints:
            for first, last in zip(line[:-1], line[1:]):
                delta = last[0] - first[0]
                if abs(delta) <= .000000000001:
                    if abs(horizontal - first[0]) <= .000000000001:
                        intersections.extend((first[1], last[1]))
                elif min(first[0], last[0]) - .000000000001 <= horizontal <= max(first[0], last[0]) + .000000000001:
                    fraction = np.clip((horizontal - first[0]) / delta, 0., 1.)
                    intersections.append(first[1] * (1. - fraction) + last[1] * fraction)
        if not intersections:
            raise ValueError('Source ocular rim envelope lost a horizontal sample')
        lower.append(min(intersections))
        upper.append(max(intersections))
    return {'lower': np.asarray(lower), 'upper': np.asarray(upper)}


def measure_lid_sleeves(parts, centre_m, radius_m, *, interior_fractions=(.25, .5, .75)):
    """Measure actual triangle clearance and face orientation through each target interval.

    All keys and three independent interior fractions per interval are measured.
    A conservative distance bound covers all remaining positions. Each moving
    triangle's cross product is quadratic in time; its projection on the
    interval-start normal is checked analytically over the complete interval.
    """
    from trimesh.triangles import closest_point
    centre = np.asarray(centre_m, dtype=float)
    radius = float(radius_m)
    report = {'parts': {}, 'sample_fractions': list(interior_fractions),
              'scope': 'actual sleeve triangles at every key and quarter/mid/three-quarter intervals; conservative motion bound for the complete linear intervals'}
    for name, part in parts.items():
        base = np.asarray(part['vertices'], dtype=float)
        faces = np.asarray(part['faces'], dtype=np.int64)
        states = np.concatenate((base[None], base[None] + np.asarray(part['targets'])), axis=0)
        first = base[faces]
        initial_cross = np.cross(first[:, 1] - first[:, 0], first[:, 2] - first[:, 0])
        initial_length = np.linalg.norm(initial_cross, axis=1)
        if np.any(initial_length <= .000000000000000001):
            raise ValueError('Open ocular sleeve contains a degenerate triangle')
        initial_normal = initial_cross / initial_length[:, None]
        minimum_clearance = math.inf
        minimum_area = math.inf
        minimum_direction_dot = math.inf
        max_motion = 0.
        minimum_oriented_area = math.inf
        minimum_wire_area = math.inf
        wire_degenerate = 0
        checked = 0
        worst = None
        # At any unsampled point, distance to a moving triangle is 1-Lipschitz
        # in the largest vertex displacement. Quarter-sample gaps bound that
        # displacement by one eighth of the complete interval movement.
        for index in range(len(states) - 1):
            movement = float(np.linalg.norm(states[index + 1] - states[index], axis=1).max())
            max_motion = max(max_motion, movement)
            at_start, at_end = states[index][faces], states[index + 1][faces]
            first_edge, second_edge = at_start[:, 1] - at_start[:, 0], at_start[:, 2] - at_start[:, 0]
            first_change = at_end[:, 1] - at_end[:, 0] - first_edge
            second_change = at_end[:, 2] - at_end[:, 0] - second_edge
            constant = np.cross(first_edge, second_edge)
            linear = np.cross(first_change, second_edge) + np.cross(first_edge, second_change)
            quadratic = np.cross(first_change, second_change)
            direction = _unit_rows(constant)
            a = np.einsum('ij,ij->i', quadratic, direction)
            b = np.einsum('ij,ij->i', linear, direction)
            c = np.linalg.norm(constant, axis=1)
            minimum = np.minimum(c, a + b + c)
            stationary = np.zeros_like(a)
            convex = a > 0
            stationary[convex] = -b[convex] / (2 * a[convex])
            inside = convex & (stationary > 0) & (stationary < 1)
            minimum[inside] = np.minimum(minimum[inside],
                (a[inside] * stationary[inside] + b[inside]) * stationary[inside] + c[inside])
            minimum_oriented_area = min(minimum_oriented_area, float(minimum.min()) / 2)
            for fraction in (0., *interior_fractions, 1.):
                points = (1. - fraction) * states[index] + fraction * states[index + 1]
                triangles = points[faces]
                closest = closest_point(triangles, np.broadcast_to(centre, (len(triangles), 3)))
                clearance = np.linalg.norm(closest - centre, axis=1) - radius
                cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
                length = np.linalg.norm(cross, axis=1)
                directions = np.einsum('ij,ij->i', cross, initial_normal) / np.maximum(length, .000000000000000001)
                location = int(np.argmin(clearance))
                if clearance[location] < minimum_clearance:
                    minimum_clearance = float(clearance[location])
                    worst = {'interval': index, 'fraction': float(fraction), 'triangle': location}
                minimum_area = min(minimum_area, float(length.min()) / 2)
                minimum_direction_dot = min(minimum_direction_dot, float(directions.min()))
                wire = np.asarray(points, dtype=np.float32).astype(float)[faces]
                wire_area = np.linalg.norm(np.cross(wire[:, 1] - wire[:, 0], wire[:, 2] - wire[:, 0]), axis=1) / 2
                minimum_wire_area = min(minimum_wire_area, float(wire_area.min()))
                wire_degenerate += int(np.count_nonzero(wire_area == 0))
                checked += 1
        fractions = sorted(set([0., 1., *interior_fractions]))
        max_gap = max(b - a for a, b in zip(fractions[:-1], fractions[1:]))
        complete_bound = minimum_clearance - max_motion * max_gap / 2
        report['parts'][name] = {'sampled_states': checked,
            'minimum_triangle_clearance_m': minimum_clearance,
            'minimum_triangle_area_m2': minimum_area,
            'minimum_normal_dot_open': minimum_direction_dot,
            'neutral_normal_dot_is_rotation_diagnostic_only': True,
            'complete_linear_interval_oriented_area_lower_bound_m2': minimum_oriented_area,
            'minimum_float32_triangle_area_m2': minimum_wire_area,
            'float32_zero_area_triangles': wire_degenerate,
            'maximum_interval_vertex_displacement_m': max_motion,
            'complete_linear_interval_clearance_lower_bound_m': complete_bound,
            'worst_clearance_sample': worst,
            'sampled_triangles_clear_globe': minimum_clearance > 0.,
            'complete_linear_intervals_clear_globe': complete_bound > 0.,
            'complete_linear_intervals_keep_oriented_area': minimum_oriented_area > 0.}
    report['minimum_triangle_clearance_m'] = min(row['minimum_triangle_clearance_m'] for row in report['parts'].values())
    report['complete_linear_interval_clearance_lower_bound_m'] = min(
        row['complete_linear_interval_clearance_lower_bound_m'] for row in report['parts'].values())
    report['passed'] = all(row['sampled_triangles_clear_globe'] and row['complete_linear_intervals_clear_globe'] and
        row['complete_linear_intervals_keep_oriented_area'] and row['minimum_triangle_area_m2'] > 0. and
        row['float32_zero_area_triangles'] == 0 for row in report['parts'].values())
    return report


def _build_radial_sleeves(skin_arrays, eye, *, steps=16, samples=48, radial_samples=8, clearance_m=.00025):
    """Build source-rim sleeves and explicit linear morph deltas for 0..1 blink.

    ``targets[k]`` is the displacement from open at blink ``(k+1)/steps``.
    A caller must interpolate adjacent targets, not add overlapping blink poses.
    All ancestry indices refer to the supplied skin part's original vertices.
    """
    from .geometry_v050 import _normals
    steps = _integer(steps, 'steps', 2, 128)
    samples = _integer(samples, 'samples', 8, 512)
    radial_samples = _integer(radial_samples, 'radial_samples', 2, 64)
    if isinstance(clearance_m, (bool, np.bool_)) or not isinstance(clearance_m, (int, float, np.number)):
        raise ValueError('Ocular clearance_m must be a finite positive distance')
    clearance = float(clearance_m)
    vertices = np.asarray(skin_arrays['vertices'], dtype=float)
    if vertices.ndim != 2 or vertices.shape[1] != 3 or not np.isfinite(vertices).all():
        raise ValueError('Ocular sleeves require finite original skin vertices')
    centre = np.asarray(eye['centre_m'], dtype=float)
    radius = float(eye['radius_m'])
    if centre.shape != (3,) or not np.isfinite(centre).all() or not math.isfinite(radius) or radius <= 0:
        raise ValueError('Ocular sleeves require a finite globe centre and positive radius')
    if not math.isfinite(clearance) or not 0 < clearance < radius * .1:
        raise ValueError('Ocular clearance must be positive and less than one tenth globe radius')
    frame = {name: np.asarray(eye['frame'][name], dtype=float) for name in ('right', 'up', 'forward')}
    matrix = np.asarray(list(frame.values()))
    if matrix.shape != (3, 3) or not np.isfinite(matrix).all() or not np.allclose(matrix @ matrix.T, np.eye(3), atol=.000001, rtol=0):
        raise ValueError('Ocular sleeves require an orthonormal source frame')
    arcs = {name: _arc(vertices, eye[name + '_rim']) for name in ('upper', 'lower')}
    if not np.array_equal(arcs['upper']['indices'][[0, -1]], arcs['lower']['indices'][[0, -1]]):
        raise ValueError('Upper and lower source arcs must share ordered canthi')
    parameter, source_parameters, parameter_tolerance = _shared_parameters(arcs, samples)
    count = len(parameter)
    sampled = {name: _sample_arc(arc, source_parameters[name]) for name, arc in arcs.items()}
    contact_radius = radius + clearance
    x = (parameter * 2 - 1) * contact_radius * .86
    yz_radius = np.sqrt(contact_radius * contact_radius - x * x)
    height = _opening_envelope(arcs, parameter, centre, frame['right'], frame['up'])
    # Keep a strictly anterior spherical branch. The explicit clipping bound
    # is recorded; no source boundary point is changed by this inner edge fit.
    unclipped_height = copy.deepcopy(height)
    height = {name: np.clip(value, -yz_radius * .92, yz_radius * .92) for name, value in height.items()}
    if np.any(height['upper'][1:-1] <= height['lower'][1:-1]):
        raise ValueError('Ordered source rim arcs do not define a positive anterior eyelid opening')
    seam = height['lower'] + .25 * (height['upper'] - height['lower'])
    seam_angle = np.arcsin(seam / yz_radius)
    radial = np.linspace(0., 1., radial_samples + 1)
    # The source rim includes the anatomical lacrimal fold. Its outer collar
    # stays fixed; otherwise a moving interior edge can invert that folded
    # attachment even though every vertex remains outside the globe.
    moving = np.clip((radial - .75) / .25, 0., 1.)
    radial_blink = moving * moving * (3. - 2. * moving)
    fractions = np.arange(steps + 1, dtype=float) / steps
    parts = {}
    for name, arc in arcs.items():
        outer, source_edge, source_t = sampled[name]
        outer_vector = outer - centre
        outer_radius = np.linalg.norm(outer_vector, axis=1)
        if np.any(outer_radius <= contact_radius):
            raise ValueError('Original eyelid rim must lie outside the declared contact sphere')
        outer_direction = outer_vector / outer_radius[:, None]
        initial_angle = np.arcsin(height[name] / yz_radius)
        states = []
        for fraction in fractions:
            influence = fraction * radial_blink[:, None]
            angle = initial_angle[None] * (1. - influence) + seam_angle[None] * influence
            inner_vector = (x[None, :, None] * frame['right'] +
                (yz_radius[None] * np.sin(angle))[:, :, None] * frame['up'] +
                (yz_radius[None] * np.cos(angle))[:, :, None] * frame['forward'])
            inner_direction = inner_vector / contact_radius
            directions = _unit_rows((1. - radial[:, None, None]) * outer_direction[None] +
                                    radial[:, None, None] * inner_direction)
            radii = ((1. - radial[:, None]) * outer_radius[None] + radial[:, None] * contact_radius)
            points = centre + directions * radii[:, :, None]
            points[0] = outer
            # Preserve the exact shared spherical seam at full closure and
            # exact canthus radial borders between separately owned parts.
            points[-1] = centre + inner_vector[-1]
            states.append(points.reshape(-1, 3))
        states = np.asarray(states)
        faces = []
        for row in range(radial_samples):
            for column in range(count - 1):
                a = row * count + column
                b = a + 1
                c = a + count
                d = c + 1
                faces.extend(([a, b, c], [b, d, c]))
        faces = np.asarray(faces, dtype=np.int64)
        triangles = states[0, faces]
        cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        outward = triangles.mean(1) - centre
        if np.sum(np.einsum('ij,ij->i', cross, outward)) < 0:
            faces = faces[:, [0, 2, 1]]
        base = states[0]
        ancestry = {'source_edge': np.tile(source_edge, (radial_samples + 1, 1)),
            'source_t': np.tile(source_t, radial_samples + 1),
            'radial_fraction': np.repeat(radial, count),
            'outer_source_edge': source_edge, 'outer_source_t': source_t,
            'source_support': {}}
        for role in ('upper', 'lower'):
            support = np.asarray(eye[role + '_support'], dtype=float)
            if support.shape != (len(vertices),) or not np.isfinite(support).all() or np.any(support < 0):
                raise ValueError('Ocular source support must supply finite nonnegative values per skin vertex')
            value = (1 - source_t) * support[source_edge[:, 0]] + source_t * support[source_edge[:, 1]]
            ancestry['source_support'][role] = np.tile(value, radial_samples + 1)
        if skin_arrays.get('uv') is not None:
            source_uv = np.asarray(skin_arrays['uv'], dtype=float)
            if source_uv.shape != (len(vertices), 2) or not np.isfinite(source_uv).all():
                raise ValueError('Ocular source UV must supply finite coordinates per original skin vertex')
            outer_uv = ((1 - source_t[:, None]) * source_uv[source_edge[:, 0]] +
                        source_t[:, None] * source_uv[source_edge[:, 1]])
            ancestry['source_uv'] = np.tile(outer_uv, (radial_samples + 1, 1))
        uv = np.column_stack((np.tile(parameter, radial_samples + 1), np.repeat(radial, count)))
        parts[name] = {'vertices': base, 'faces': faces, 'normals': _normals(base, faces), 'uv': uv,
            'targets': states[1:] - base, 'inner_vertices': np.arange(radial_samples * count, (radial_samples + 1) * count),
            'outer_vertices': np.arange(count), 'ancestry': ancestry,
            'blink_values': fractions[1:], 'parameter': parameter.copy()}
    inner = {name: part['vertices'][part['inner_vertices']] for name, part in parts.items()}
    closed = {name: (part['vertices'] + part['targets'][-1])[part['inner_vertices']] for name, part in parts.items()}
    measurement = measure_lid_sleeves(parts, centre, radius)
    report = {'method': 'source-edge-anchored radial sleeves; piecewise spherical angular lid closure',
        'source_parameter': 'union of cumulative source arc-length parameters and uniform samples; every ordered source edge retained',
        'inner_opening_height': 'top/bottom projected envelope of the complete original rim at common horizontal coordinates',
        'source_horizontal_folds': {name: int(np.count_nonzero(np.diff(arc['points'] @ frame['right']) < 0)) for name, arc in arcs.items()},
        'frame': {name: value.tolist() for name, value in frame.items()},
        'centre_m': centre.tolist(), 'globe_radius_m': radius, 'contact_radius_m': contact_radius,
        'declared_vertex_clearance_m': clearance, 'blink_segments': steps,
        'horizontal_samples': count, 'radial_segments': radial_samples,
        'float32_parameter_coalescing_tolerance': parameter_tolerance,
        'blink_radial_influence': radial_blink.tolist(),
        'inner_horizontal_span_fraction': .86,
        'height_clip_count': {name: int(np.count_nonzero(height[name] != unclipped_height[name])) for name in arcs},
        'closed_inner_edge_max_gap_m': float(np.linalg.norm(closed['upper'] - closed['lower'], axis=1).max()),
        'open_inner_edge_max_gap_m': float(np.linalg.norm(inner['upper'] - inner['lower'], axis=1).max()),
        'outer_boundary_target_displacement_m': max(float(np.max(np.abs(part['targets'][:, part['outer_vertices']]))) for part in parts.values()),
        'source_rim_preserved': True,
        'source_uv_semantics': 'interpolated original UV is retained as ancestry; standalone nondegenerate sleeve UV uses common arc parameter and radial fraction',
        'geometry_measurement': measurement,
        'passed': measurement['passed'] and float(np.linalg.norm(closed['upper'] - closed['lower'], axis=1).max()) <= .0000000001}
    return {'parts': parts, 'report': report}


def _source_collar(skin_arrays, eye, clearance_m):
    """Retain the actual folded source collar and cut its inner boundary.

    Clipped corners remain affine points on declared original source edges.
    The enclosing cut sphere is a topology guide outside the actual globe.
    Actual triangle/globe clearance is measured independently afterwards.
    """
    import trimesh
    from .reconstruction_surface import boundary_loops
    vertices = np.asarray(skin_arrays['vertices'], dtype=float)
    all_faces = np.asarray(skin_arrays['faces'], dtype=np.int64)
    ids = np.asarray(eye['socket_face_indices'], dtype=np.int64)
    faces = all_faces[ids]
    original_rim = np.asarray(eye['rim_vertices'], dtype=np.int64)
    centre = np.asarray(eye['centre_m'], dtype=float)
    original_count = len(vertices)
    minimum_rim_radius = float(np.linalg.norm(vertices[original_rim] - centre, axis=1).min())
    cut_radius = minimum_rim_radius * .975
    if cut_radius <= float(eye['radius_m']) + float(clearance_m):
        raise ValueError('Source ocular fold has no exterior collar before the contact sphere')
    distances = np.linalg.norm(vertices - centre, axis=1) - cut_radius
    rows = vertices.tolist()
    indices = [[i, i, i] for i in range(original_count)]
    weights = [[1., 0., 0.] for _ in range(original_count)]
    crossings = {}
    def intersection(first, last):
        key = tuple(sorted((int(first), int(last))))
        if key not in crossings:
            delta = vertices[last] - vertices[first]
            relative = vertices[first] - centre
            a = float(delta @ delta)
            b = float(2 * (relative @ delta))
            c = float(relative @ relative - cut_radius * cut_radius)
            discriminant = max(b * b - 4 * a * c, 0.)
            roots = [value for value in ((-b - math.sqrt(discriminant)) / (2 * a),
                                        (-b + math.sqrt(discriminant)) / (2 * a)) if -.0000000001 <= value <= 1.0000000001]
            if not roots:
                raise ValueError('Source ocular collar edge lost its exact cut-sphere intersection')
            estimate = distances[first] / (distances[first] - distances[last])
            fraction = float(np.clip(min(roots, key=lambda value: abs(value - estimate)), 0., 1.))
            crossings[key] = len(rows)
            rows.append((vertices[first] * (1 - fraction) + vertices[last] * fraction).tolist())
            indices.append([int(first), int(last), int(first)])
            weights.append([1 - fraction, fraction, 0.])
        return crossings[key]
    clipped, parents = [], []
    for parent, face in zip(ids, faces):
        polygon = []
        for first, last in zip(face, np.roll(face, -1)):
            if distances[first] >= 0:
                polygon.append(int(first))
            if (distances[first] < 0) != (distances[last] < 0):
                polygon.append(intersection(first, last))
        polygon = list(dict.fromkeys(polygon))
        for index in range(1, len(polygon) - 1):
            clipped.append([polygon[0], polygon[index], polygon[index + 1]])
            parents.append(int(parent))
    rows, clipped = np.asarray(rows), np.asarray(clipped, dtype=np.int64)
    if not len(clipped):
        raise ValueError('Source ocular collar clipping removed its complete attachment')
    mesh = trimesh.Trimesh(rows, clipped, process=False)
    components = trimesh.graph.connected_components(mesh.face_adjacency,
        nodes=np.arange(len(clipped)), min_len=1)
    selected = [component for component in components if np.isin(clipped[component], original_rim).any()]
    if len(selected) != 1:
        raise ValueError('Source ocular collar does not retain one connected original attachment')
    selected = selected[0]
    clipped = clipped[selected]
    rings = boundary_loops(clipped)
    outer = [ring for ring in rings if set(ring) == set(original_rim)]
    inner = [ring for ring in rings if not np.isin(ring, original_rim).any()]
    if len(rings) != 2 or len(outer) != 1 or len(inner) != 1:
        raise ValueError('Source ocular collar needs exactly its original rim and one new inner boundary')
    return {'vertices': rows, 'faces': clipped, 'source_indices': np.asarray(indices, dtype=np.int64),
        'source_weights': np.asarray(weights), 'source_face_indices': np.asarray(parents, dtype=np.int64)[selected],
        'inner_rim': np.asarray(inner[0], dtype=np.int64), 'cut_radius_m': cut_radius,
        'original_vertex_count': original_count}


def _combine_ancestry(source_indices, source_weights, edges, fractions):
    result_indices, result_weights = [], []
    for edge, fraction in zip(np.asarray(edges), np.asarray(fractions)):
        combined = {}
        for ancestor, share in zip(edge, (1 - fraction, fraction)):
            for vertex, weight in zip(source_indices[ancestor], source_weights[ancestor]):
                if share * weight:
                    combined[int(vertex)] = combined.get(int(vertex), 0.) + float(share * weight)
        combined = {vertex: weight for vertex, weight in combined.items() if weight > .000000000000001}
        if not combined or len(combined) > 3:
            raise ValueError('Ocular collar resampling must stay on one original source triangle')
        values = list(combined)
        weights = [combined[value] for value in values]
        total = sum(weights)
        weights = [weight / total for weight in weights]
        result_indices.append(values + [values[0]] * (3 - len(values)))
        result_weights.append(weights + [0.] * (3 - len(weights)))
    return np.asarray(result_indices, dtype=np.int64), np.asarray(result_weights)


def _with_source_collar(skin_arrays, eye, options):
    from .ocular_makehuman import _split_rim
    from .geometry_v050 import _normals
    collar = _source_collar(skin_arrays, eye, options['clearance_m'])
    source_indices, source_weights = collar['source_indices'], collar['source_weights']
    def extend(values):
        values = np.asarray(values)
        return np.einsum('ni,ni...->n...', source_weights, values[source_indices])
    extended = {'vertices': collar['vertices']}
    if skin_arrays.get('uv') is not None:
        extended['uv'] = extend(skin_arrays['uv'])
    upper, lower = _split_rim(collar['inner_rim'], collar['vertices'],
        np.asarray(eye['frame']['right']), np.asarray(eye['frame']['up']))
    controls = {**copy.deepcopy(eye), 'upper_rim': upper, 'lower_rim': lower,
        'upper_support': extend(eye['upper_support']), 'lower_support': extend(eye['lower_support'])}
    result = _build_radial_sleeves(extended, controls, **options)
    upper_share = controls['upper_support'][collar['faces']].mean(1)
    lower_share = controls['lower_support'][collar['faces']].mean(1)
    upper_faces = upper_share >= lower_share
    original_rim = set(map(int, eye['rim_vertices']))
    for name, part in result['parts'].items():
        selected = np.flatnonzero(upper_faces if name == 'upper' else ~upper_faces)
        original_faces = collar['faces'][selected]
        used = np.unique(original_faces)
        remap = np.full(len(collar['vertices']), -1, dtype=np.int64)
        remap[used] = np.arange(len(used))
        count = len(used)
        sleeve_ancestry = part['ancestry']
        sleeve_indices, sleeve_weights = _combine_ancestry(source_indices, source_weights,
            sleeve_ancestry['source_edge'], sleeve_ancestry['source_t'])
        ancestry = {'source_indices': np.vstack((source_indices[used], sleeve_indices)),
            'source_weights': np.vstack((source_weights[used], sleeve_weights)),
            'radial_fraction': np.r_[np.zeros(count), sleeve_ancestry['radial_fraction']],
            'source_support': {},
            'collar_source_face_indices': collar['source_face_indices'][selected]}
        for role in ('upper', 'lower'):
            ancestry['source_support'][role] = np.einsum('ni,ni->n', ancestry['source_weights'],
                np.asarray(eye[role + '_support'])[ancestry['source_indices']])
        if skin_arrays.get('uv') is not None:
            ancestry['source_uv'] = np.einsum('ni,nij->nj', ancestry['source_weights'],
                np.asarray(skin_arrays['uv'])[ancestry['source_indices']])
            collar_uv = ancestry['source_uv'][:count]
        else:
            points = collar['vertices'][used] - eye['centre_m']
            collar_uv = np.column_stack((points @ eye['frame']['right'], points @ eye['frame']['up']))
        base = np.vstack((collar['vertices'][used], part['vertices']))
        faces = np.vstack((remap[original_faces], part['faces'] + count))
        normals = _normals(base, faces)
        if skin_arrays.get('normals') is not None:
            normals[:count] = _unit_rows(extend(skin_arrays['normals'])[used])
        old_outer = part['outer_vertices'].copy()
        part.update(vertices=base, faces=faces, normals=normals,
            uv=np.vstack((collar_uv, part['uv'])),
            targets=np.pad(part['targets'], ((0, 0), (count, 0), (0, 0))),
            inner_vertices=part['inner_vertices'] + count,
            outer_vertices=np.asarray([index for index, vertex in enumerate(used) if int(vertex) in original_rim], dtype=np.int64),
            attachment_vertices=old_outer + count, ancestry=ancestry,
            fixed_collar_vertex_count=count, fixed_collar_triangle_count=len(selected))
    result['report'].update(source_collar={
        'method': 'actual original socket triangles clipped against one enclosing sphere; connected original outer collar retained',
        'cut_radius_m': collar['cut_radius_m'], 'cut_radius_rule': '97.5 percent of the minimum original rim radius',
        'triangles': len(collar['faces']), 'inner_rim_vertices': len(collar['inner_rim']),
        'source_indices_arity': 3, 'fixed_during_blink': True,
        'partition': 'each retained triangle belongs to upper/lower by mean original orbicularis support; shared positions and ancestry are identical',
        'original_outer_rim_vertices': len(original_rim)},
        source_parameter='exact original source collar; union of its inner upper/lower arc parameters and uniform samples',
        source_horizontal_folds={name: int(np.count_nonzero(np.diff(np.asarray(skin_arrays['vertices'])[eye[name + '_rim']] @ eye['frame']['right']) < 0))
            for name in ('upper', 'lower')})
    return result


def _coplanar_overlap(first, second, normal, tolerance):
    drop = int(np.argmax(np.abs(normal)))
    a = np.delete(first, drop, axis=1)
    b = np.delete(second, drop, axis=1)
    def cross(x, y):
        return float(x[0] * y[1] - x[1] * y[0])
    sign = 1. if cross(b[1] - b[0], b[2] - b[0]) >= 0 else -1.
    polygon = list(a)
    for start, end in zip(b, np.roll(b, -1, axis=0)):
        if not polygon:
            return False
        output = []
        for before, after in zip(polygon, polygon[1:] + polygon[:1]):
            d0 = sign * cross(end - start, before - start)
            d1 = sign * cross(end - start, after - start)
            if d0 >= 0:
                output.append(before)
            if (d0 < 0) != (d1 < 0):
                output.append(before + (after - before) * d0 / (d0 - d1))
        polygon = output
    if len(polygon) < 3:
        return False
    polygon = np.asarray(polygon)
    area = abs(sum(cross(polygon[index], polygon[(index + 1) % len(polygon)]) for index in range(len(polygon)))) / 2
    return area > tolerance * tolerance


def _proper_crossings(first, second, tolerance):
    """Exclude exact shared boundaries and Float32 contact uncertainty."""
    if not len(first):
        return np.zeros(0, dtype=bool)
    normal_a = _unit_rows(np.cross(first[:, 1] - first[:, 0], first[:, 2] - first[:, 0]))
    normal_b = _unit_rows(np.cross(second[:, 1] - second[:, 0], second[:, 2] - second[:, 0]))
    a_in_b = np.einsum('nij,nj->ni', first - second[:, :1], normal_b)
    b_in_a = np.einsum('nij,nj->ni', second - first[:, :1], normal_a)
    result = np.zeros(len(first), dtype=bool)
    proper = ((a_in_b.min(1) < -tolerance) & (a_in_b.max(1) > tolerance) &
              (b_in_a.min(1) < -tolerance) & (b_in_a.max(1) > tolerance))
    indices = np.flatnonzero(proper)
    for origin_triangles, target_triangles in ((first[indices], second[indices]), (second[indices], first[indices])):
        e1 = target_triangles[:, 1] - target_triangles[:, 0]
        e2 = target_triangles[:, 2] - target_triangles[:, 0]
        for edge in range(3):
            origin = origin_triangles[:, edge]
            direction = origin_triangles[:, (edge + 1) % 3] - origin
            h = np.cross(direction, e2)
            determinant = np.einsum('ij,ij->i', e1, h)
            usable = abs(determinant) > .000000000001 * np.linalg.norm(direction, axis=1) * np.linalg.norm(e1, axis=1) * np.linalg.norm(e2, axis=1)
            inverse = np.zeros(len(determinant)); inverse[usable] = 1 / determinant[usable]
            relative = origin - target_triangles[:, 0]
            u = inverse * np.einsum('ij,ij->i', relative, h)
            q = np.cross(relative, e1)
            v = inverse * np.einsum('ij,ij->i', direction, q)
            t = inverse * np.einsum('ij,ij->i', e2, q)
            hit = usable & (u >= -.0000000001) & (v >= -.0000000001) & (u + v <= 1.0000000001) & (t > 0) & (t < 1)
            result[indices[hit]] = True
    coplanar = ((np.max(abs(a_in_b), axis=1) <= tolerance) &
                (np.max(abs(b_in_a), axis=1) <= tolerance))
    for index in np.flatnonzero(coplanar):
        result[index] = _coplanar_overlap(first[index], second[index], normal_a[index], tolerance)
    return result


def measure_lid_self_intersections(parts):
    """Independent FCL broad phase plus proper triangle crossing checks.

    Shared edges, T junctions on the source collar and exact closed lid contact
    are admitted. Nonadjacent proper crossings and coplanar area overlaps are
    checked at every authored blink key and every interval midpoint.
    """
    import fcl
    vertices, faces, targets = [], [], []
    offset = 0
    for part in parts.values():
        vertices.append(np.asarray(part['vertices']))
        faces.append(np.asarray(part['faces'], dtype=np.int64) + offset)
        targets.append(np.asarray(part['targets']))
        offset += len(part['vertices'])
    base = np.vstack(vertices)
    faces = np.vstack(faces)
    targets = np.concatenate(targets, axis=1)
    states = np.concatenate((base[None], base[None] + targets), axis=0)
    moving_vertices = np.any(targets != 0, axis=(0, 2))
    moving_faces = np.flatnonzero(np.any(moving_vertices[faces], axis=1))
    samples = [(index, 0.) for index in range(len(states))] + [(index, .5) for index in range(len(states) - 1)]
    tolerance = max(.0000000001, 4 * float(np.max(abs(np.spacing(np.asarray(states, dtype=np.float32))))))
    maximum = 0; bad = []; candidate_count = 0; truncated = False
    for sample_index, (index, fraction) in enumerate(samples):
        values = states[index] if fraction == 0 else (states[index] + states[index + 1]) / 2
        values = np.asarray(values, dtype=np.float32).astype(float)
        selected = np.arange(len(faces)) if sample_index == 0 else moving_faces
        if not len(selected):
            continue
        first = fcl.BVHModel(); first.beginModel(len(values), len(selected)); first.addSubModel(values, faces[selected]); first.endModel()
        second = fcl.BVHModel(); second.beginModel(len(values), len(faces)); second.addSubModel(values, faces); second.endModel()
        contact_limit = max(100000, len(faces) * 64)
        result = fcl.CollisionResult()
        fcl.collide(fcl.CollisionObject(first), fcl.CollisionObject(second),
            fcl.CollisionRequest(num_max_contacts=contact_limit, enable_contact=True), result)
        if len(result.contacts) >= contact_limit:
            truncated = True
            break
        pairs = np.asarray([(int(selected[contact.b1]), int(contact.b2)) for contact in result.contacts], dtype=np.int64)
        if not len(pairs):
            continue
        pairs.sort(axis=1)
        pairs = np.unique(pairs[pairs[:, 0] != pairs[:, 1]], axis=0)
        _, welded = np.unique(np.asarray(values, dtype=np.float32), axis=0, return_inverse=True)
        shared = np.any(welded[faces[pairs[:, 0]]][:, :, None] == welded[faces[pairs[:, 1]]][:, None, :], axis=(1, 2))
        pairs = pairs[~shared]
        candidate_count += len(pairs)
        hits = _proper_crossings(values[faces[pairs[:, 0]]], values[faces[pairs[:, 1]]], tolerance)
        count = int(np.count_nonzero(hits))
        maximum = max(maximum, count)
        if count:
            bad.append({'blink_interval': int(index), 'fraction': float(fraction),
                        'triangle_pairs': pairs[hits][:16].tolist(), 'count': count})
    return {'method': 'FCL surface broad phase, geometric adjacency, proper nonadjacent triangle crossing and coplanar overlap',
        'states_checked': sample_index + 1, 'candidate_pairs_checked': candidate_count,
        'contact_tolerance_m': tolerance, 'maximum_nonadjacent_crossings': maximum,
        'sample_failures': bad, 'truncated': truncated,
        'scope': 'Float32 geometry at each key and midpoint; shared source boundaries and closed seam contact admitted',
        'passed': maximum == 0 and not truncated}


def build_lid_sleeves(skin_arrays, eye, *, steps=16, samples=48, radial_samples=8, clearance_m=.00025):
    """Build and measure blink sleeves, preserving folded anatomical collars.

    ``parts`` always contains upper/lower. A source collar is fixed geometry
    within those two parts. Its ancestry and source UV are barycentric over
    original skin vertices; its morph targets are exactly zero.
    """
    options = dict(steps=steps, samples=samples, radial_samples=radial_samples, clearance_m=clearance_m)
    right = np.asarray(eye['frame']['right'])
    vertices = np.asarray(skin_arrays['vertices'])
    folded = any(np.any(np.diff(vertices[eye[name + '_rim']] @ right) < -.000000001)
                 for name in ('upper', 'lower'))
    if folded and 'socket_face_indices' in eye and len(eye['socket_face_indices']):
        result = _with_source_collar(skin_arrays, eye, options)
    else:
        result = _build_radial_sleeves(skin_arrays, eye, **options)
    result['report']['geometry_measurement'] = measure_lid_sleeves(result['parts'], eye['centre_m'], eye['radius_m'])
    result['report']['self_intersection_measurement'] = measure_lid_self_intersections(result['parts'])
    result['report']['passed'] = (result['report']['geometry_measurement']['passed'] and
        result['report']['self_intersection_measurement']['passed'])
    return result
