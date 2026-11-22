"""Conservative clearance along a rigid rotation of the current source mesh.

Each accepted angular interval has a real native triangle-distance query at its
midpoint and an upper bound on how far any point can move inside that interval.
Unresolved intervals return unknown, never a pass inferred from sparse samples.
The pivot is in the selected entity's local coordinates; the axis is world-space.
Angles are offsets from the current authored pose. The other endpoint is fixed.
"""
from __future__ import annotations

import copy
import math
import numpy as np


def _finite(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(name + ' must be finite')
    return float(value)


def normalize_motion(value):
    fields = {'axis_world', 'pivot_local', 'from_degrees', 'to_degrees',
              'max_step_degrees', 'max_samples'}
    if not isinstance(value, dict) or set(value) - fields or not fields.difference(
            {'max_step_degrees', 'max_samples'}).issubset(value):
        raise ValueError('Swept clearance requires a world axis, local pivot and angle interval')
    result = {}
    for key in ('axis_world', 'pivot_local'):
        vector = value[key]
        if not isinstance(vector, list) or len(vector) != 3:
            raise ValueError(key + ' must have three components')
        result[key] = [_finite(x, key) for x in vector]
    axis = np.asarray(result['axis_world'], dtype=float)
    length = float(np.linalg.norm(axis))
    if not math.isfinite(length) or length < .000000001:
        raise ValueError('Swept clearance axis must be nonzero')
    result['axis_world'] = (axis / length).tolist()
    for key in ('from_degrees', 'to_degrees'):
        result[key] = _finite(value[key], key)
        if abs(result[key]) > 360:
            raise ValueError('Swept clearance angle must be within one revolution of the authored pose')
    result['max_step_degrees'] = _finite(value.get('max_step_degrees', 10), 'max_step_degrees')
    if not 0 < result['max_step_degrees'] <= 30:
        raise ValueError('Swept clearance angular step must be positive and at most 30 degrees')
    budget = value.get('max_samples', 256)
    if type(budget) is not int or not 1 <= budget <= 4096:
        raise ValueError('Swept clearance sample budget must be between 1 and 4096')
    result['max_samples'] = budget
    return result


def _rotation(axis, angle, pivot):
    x, y, z = axis
    cross = np.array([[0., -z, y], [z, 0., -x], [-y, x, 0.]])
    radians = math.radians(angle)
    linear = np.eye(3) + math.sin(radians) * cross + (1 - math.cos(radians)) * (cross @ cross)
    transform = np.eye(4)
    transform[:3, :3] = linear
    transform[:3, 3] = pivot - linear @ pivot
    return transform


def measure_sweep(a, b, root, relation):
    from .authoring_relations import _geometry, _measure

    motion = relation['motion']
    axis = np.asarray(motion['axis_world'], dtype=float)
    local_pivot = np.asarray(motion['pivot_local'], dtype=float)
    pivot = a['transform'][:3, :3] @ local_pivot + a['transform'][:3, 3]
    vertices, _, rounding, approximation, _, native_error = _geometry(a, root)
    relative = vertices.astype(float) - pivot
    radial = relative - np.outer(relative @ axis, axis)
    radius = float(np.linalg.norm(radial, axis=1).max()) + rounding + approximation + native_error
    # Includes rounding of the composed rotation at unsampled native poses.
    scale = max(1., float(np.linalg.norm(pivot)), float(np.abs(vertices).max()), radius)
    rotation_rounding_bound = scale * float(np.finfo(np.float32).eps) * 128
    start, stop = motion['from_degrees'], motion['to_degrees']
    low, high = sorted((start, stop))
    checked = []; unresolved = []; samples = []; witness = None
    # Reject an unprovable initial partition before division or allocation.
    # A positive subnormal step is legal but may imply more intervals than the
    # entire query budget, or even overflow the quotient to infinity.
    if high - low > motion['max_step_degrees'] * motion['max_samples']:
        pending = []
        unresolved.append({'interval_degrees': [low, high],
                           'reason': 'initial_partition_exceeds_sweep_query_budget'})
    else:
        pieces = max(1, math.ceil((high - low) / motion['max_step_degrees']))
        edges = np.linspace(low, high, pieces + 1)
        pending = [(float(edges[i]), float(edges[i + 1])) for i in reversed(range(pieces))]
    limit = relation['min_m']
    ordinary = {k: copy.deepcopy(v) for k, v in relation.items() if k != 'motion'}
    ordinary['kind'] = 'clearance'
    minimum_lower = None

    while pending and len(samples) < motion['max_samples']:
        left, right = pending.pop()
        midpoint = (left + right) / 2
        moved = dict(a)
        transform = _rotation(axis, midpoint, pivot)
        moved['transform'] = transform @ a['transform']
        # Native geometry consumers retain Float32 affine matrices. Rounding
        # this matrix is accounted for by _geometry's native transform bound.
        moved['native_transform'] = (transform @ a['native_transform']).astype(np.float32).astype(float)
        measured = _measure(moved, b, root, ordinary)
        sample = {'angle_degrees': midpoint, 'status': measured['status'],
                  'reason': measured.get('reason'), 'measurement': measured['measurement']}
        samples.append(sample)
        if measured['status'] == 'fail':
            witness = {'angle_degrees': midpoint, **measured}
            break
        if measured['status'] != 'pass':
            unresolved.append({'interval_degrees': [left, right],
                               'reason': measured.get('reason') or 'midpoint_clearance_unresolved'})
            continue
        movement = 2 * radius * math.sin(math.radians(right - left) / 4)
        movement = math.nextafter(movement + rotation_rounding_bound, math.inf)
        lower = max(0., measured['measurement']['gap_interval_m'][0] - movement)
        if lower >= limit:
            checked.append({'interval_degrees': [left, right], 'sample_angle_degrees': midpoint,
                            'motion_bound_m': movement, 'clearance_lower_bound_m': lower})
            minimum_lower = lower if minimum_lower is None else min(minimum_lower, lower)
        elif right - left > .000001:
            pending.append((midpoint, right))
            pending.append((left, midpoint))
        else:
            unresolved.append({'interval_degrees': [left, right],
                               'reason': 'clearance_threshold_within_sweep_precision'})

    unresolved.extend({'interval_degrees': [left, right], 'reason': 'sweep_query_budget_exhausted'}
                      for left, right in pending)
    status = 'fail' if witness else ('unknown' if unresolved else 'pass')
    return {
        'status': status,
        'reason': 'swept_clearance_violation' if witness else ('swept_clearance_unresolved' if unresolved else None),
        'violation_margin_m': witness.get('violation_margin_m') if witness else None,
        'motion': copy.deepcopy(motion),
        'measurement': {
            'angular_interval_degrees': [start, stop], 'axis_world': axis.tolist(),
            'pivot_world_m': pivot.tolist(), 'radius_bound_m': radius,
            'native_rotation_bound_m': rotation_rounding_bound,
            'minimum_proven_clearance_m': minimum_lower if status == 'pass' else None,
            'sample_count': len(samples), 'samples': samples,
            'covered_intervals': checked, 'unresolved_intervals': unresolved,
            'collision_witness': witness,
        },
        'scope': 'continuous rigid rotation of selected current geometry against one fixed endpoint; each passing interval has a conservative movement bound',
    }
