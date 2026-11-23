"""Independently consume source-owned eye, lid and retained speech animation.

The native evaluator is used only by ``consume`` to obtain observed PLY packets.
GLB vertices, morphs, skin palettes, quaternions and triangle distances are then
decoded independently. Clearance is measured against the enclosing sphere of
the actual posed eyeball, in actor-local metres, at the requested times. This
bounded numeric result makes no visual or complete-animation collision claim.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
from pathlib import Path

import numpy as np


HELPER_PATH = Path(__file__).with_name('consume_oral_region_v051.py')
_SPEC = importlib.util.spec_from_file_location('_ocular_independent_oral_consumer', HELPER_PATH)
oral = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(oral)
face = oral.face
SCHEMA = 'imaginery.independent-ocular-region-consumer.v051'
LIMITS = {'position_m': .000001, 'normal_component': .000002,
          'rotation_component': .000002, 'rigidity_m': .000001,
          'morph_weight_component': .0000002,
          'closed_edge_gap_m': .000001, 'minimum_triangle_clearance_m': 0.}


def _report(path):
    return {'schema': SCHEMA, 'passed': False, 'artifact': {'path': str(path)},
            'limits': dict(LIMITS), 'checks': {}, 'samples': [], 'failures': [],
            'visual_acceptance_claimed': False,
            'complete_animation_collision_acceptance_claimed': False,
            'lid_self_intersection_acceptance_claimed': False,
            'scope': 'Actual native and decoded GLB corners, normals, UV, source ownership, '
                     'retained speech coefficients, gaze equations and sampled lid triangle clearance',
            'clearance_frame': 'actor-local metres before scene placement'}


def _failure(report, scope, reason, **details):
    report['failures'].append({'scope': scope, 'reason': reason, **details})


def _body_times(actor):
    binding = actor['facial_composition']; identity = binding.get('body_motion_id')
    if not identity: return np.array([float(binding.get('start_seconds', 0.))])
    times = np.asarray([frame['time'] for frame in actor['motions'][identity]['frames']], dtype=float)
    if not len(times) or not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
        raise ValueError('The retained body clock is not finite and strictly ordered')
    return times + float(binding.get('start_seconds', 0.))


def _required_sample_times(actor, requested):
    keys = _body_times(actor)
    return np.unique(np.r_[requested, keys, (keys[:-1] + keys[1:]) / 2]).tolist()


def _matrix_quaternion(matrix):
    """Convert a proper rotation without calling the native pose evaluator."""
    m = np.asarray(matrix, dtype=float); trace = float(np.trace(m))
    if trace > 0:
        scale = np.sqrt(1 + trace) * 2
        q = [(m[2, 1] - m[1, 2]) / scale, (m[0, 2] - m[2, 0]) / scale,
             (m[1, 0] - m[0, 1]) / scale, scale / 4]
    else:
        index = int(np.argmax(np.diag(m))); j = (index + 1) % 3; k = (index + 2) % 3
        scale = np.sqrt(1 + m[index, index] - m[j, j] - m[k, k]) * 2
        q = np.zeros(4); q[index] = scale / 4
        q[j] = (m[j, index] + m[index, j]) / scale
        q[k] = (m[k, index] + m[index, k]) / scale
        q[3] = (m[k, j] - m[j, k]) / scale
    return face._unit(q)


def _rigid_fit(original, observed):
    first, second = original.mean(0), observed.mean(0)
    u, _, vt = np.linalg.svd((original - first).T @ (observed - second))
    correction = np.eye(3); correction[2, 2] = np.linalg.det(u @ vt)
    rotation = (u @ correction @ vt).T
    matrix = np.eye(4); matrix[:3, :3] = rotation; matrix[:3, 3] = second - rotation @ first
    return matrix


def _interpolate_matrix(times, matrices, seconds):
    if seconds <= times[0]: return matrices[0].copy()
    if seconds >= times[-1]: return matrices[-1].copy()
    end = int(np.searchsorted(times, seconds, side='right')); begin = end - 1
    fraction = float((seconds - times[begin]) / (times[end] - times[begin]))
    matrix = np.eye(4)
    matrix[:3, :3] = face._rotation(face._slerp(_matrix_quaternion(matrices[begin, :3, :3]),
                                              _matrix_quaternion(matrices[end, :3, :3]), fraction))
    matrix[:3, 3] = matrices[begin, :3, 3] * (1 - fraction) + matrices[end, :3, 3] * fraction
    return matrix


def _carrier_equations(gltf, channels, actor, binding, project, actor_node, sample_times, primitives, inverse_bind):
    """Fit original source-eye skin at body keys, then interpolate local poses."""
    previous = json.loads(oral._dependency(binding['rebind']['previous_actor'], project).read_text())
    declared = {row['joint_id']: row for row in binding.get('carriers', [])}
    carrier_rows = [eye.get('carrier') or declared.get(eye.get('carrier_joint_id')) for eye in binding['eyes']]
    if not any(carrier_rows):
        return {'applicable': False, 'passed': True, 'scope': 'Legacy source has no declared rigid source-eye carrier', 'eyes': []}
    if not all(carrier_rows): raise ValueError('Source-eye carrier ownership must cover both eyes')
    nodes_by_id = {}
    for index, node in enumerate(gltf.nodes):
        identity = (node.extras or {}).get('imaginery_joint_id')
        if identity is not None:
            if identity in nodes_by_id: raise ValueError('Source-eye carrier has duplicate GLB joint identities')
            nodes_by_id[identity] = index
    rest_parts = {part['id']: part for part in previous['rest_mesh']['parts']}
    current_joints = {joint['id']: joint for joint in actor['rig']['joints']}
    conversion = np.eye(4); conversion[:3, :3] = face.CONVERSION
    prior_joints = previous['rig']['joints']
    skin = gltf.skins[gltf.nodes[actor_node].skin]
    skin_ids = [(gltf.nodes[index].extras or {})['imaginery_joint_id'] for index in skin.joints]
    native_inverse = np.asarray([conversion.T @ matrix @ conversion for matrix in inverse_bind])
    times = _body_times(actor).astype(np.float32).astype(float)
    carrier_ids = {row['joint_id'] for row in carrier_rows}
    checks = {'original_static_pose_entries_exact': all(actor.get('pose', {}).get(key) == value for key, value in previous.get('pose', {}).items()),
              'original_root_translation_exact': actor.get('root_translation') == previous.get('root_translation')}
    motion_id = actor['facial_composition'].get('body_motion_id')
    if motion_id:
        before = previous['motions'][motion_id]['frames']; after = actor['motions'][motion_id]['frames']
        checks['original_body_key_times_exact'] = [frame['time'] for frame in after] == [frame['time'] for frame in before]
        checks['original_body_key_entries_exact'] = bool(len(before) == len(after) and all(
            all(current.get(key) == value for key, value in original.items() if key != 'pose') and
            all(current.get('pose', {}).get(joint) == value for joint, value in original.get('pose', {}).items()) and
            set(current.get('pose', {})) - set(original.get('pose', {})) <= carrier_ids
            for original, current in zip(before, after)))

    def old_state(seconds):
        nodes = face._sample_nodes(gltf, channels, float(seconds)); worlds = face._worlds(gltf, nodes)
        inverse_mesh = np.linalg.inv(worlds[actor_node])
        native = {identity: conversion.T @ inverse_mesh @ worlds[index] @ conversion for identity, index in nodes_by_id.items()}
        palette = np.asarray([native[joint['id']] @ np.asarray(joint['inverse_bind_matrix']) for joint in prior_joints])
        return nodes, native, palette

    def original_eye(part, palette):
        start = part['vertex_start']; end = start + part['vertex_count']
        points = np.asarray(previous['rest_mesh']['vertices'])[start:end]
        indices = np.asarray(previous['skin']['joint_indices'])[start:end]
        weights = np.asarray(previous['skin']['weights'])[start:end]
        observed = np.einsum('nk,nkij,nj->ni', weights, palette[indices], np.column_stack((points, np.ones(len(points)))))[:, :3]
        return points, observed

    states = {float(seconds): old_state(seconds) for seconds in times}
    rows = []
    for eye, spec in zip(binding['eyes'], carrier_rows):
        joint_id = spec['joint_id']; parent_id = spec['parent_joint_id']
        part = rest_parts[eye['sphere_part_id']]; rest_carrier = np.asarray(current_joints[joint_id]['rest_world_matrix'])
        expected_rest = np.eye(4); expected_rest[:3, 3] = eye['centre_m']
        eye_checks = {'carrier_source_part': spec['source_eye_part_id'] == eye['sphere_part_id'],
                      'carrier_source_vertex_range': all(spec['source_' + name] == part[name] for name in ('vertex_start', 'vertex_count')),
                      'carrier_source_rig_identity': spec['source_rig_identity'] == previous['rig']['identity'],
                      'carrier_source_rest_digest': spec['source_rest_sha256'] == oral._semantic_hash(previous['rest_mesh']),
                      'carrier_source_skin_digest': spec['source_skin_sha256'] == oral._semantic_hash(previous['skin']),
                      'carrier_source_centre': spec['centre_m'] == eye['centre_m'],
                      'carrier_rest_frame': bool(np.allclose(rest_carrier, expected_rest, atol=.000000000001, rtol=0)),
                      'unchanged_head_parent': parent_id in {joint['id'] for joint in prior_joints}}
        yaw, pitch = eye['yaw_joint_id'], eye['pitch_joint_id']
        eye_checks['carrier_drives_source_gaze_hierarchy'] = bool(current_joints[yaw]['parent'] == joint_id and current_joints[pitch]['parent'] == yaw
            and nodes_by_id[yaw] in (gltf.nodes[nodes_by_id[joint_id]].children or [])
            and nodes_by_id[pitch] in (gltf.nodes[nodes_by_id[yaw]].children or []))
        globe = primitives[eye['sphere_part_id']]
        eye_checks['rigid_globe_has_zero_morph_deltas'] = bool(np.all(globe['deltas'] == 0))
        local_keys = []
        for seconds in times:
            _, worlds, palette = states[float(seconds)]; original, observed = original_eye(part, palette)
            wanted = _rigid_fit(original, observed) @ rest_carrier
            local_keys.append(np.linalg.inv(worlds[parent_id]) @ wanted)
        local_keys = np.asarray(local_keys)
        index = nodes_by_id[joint_id]; relevant = [row for row in channels if row[0] == index]
        if len(times) > 1:
            eye_checks['carrier_key_clock_exact'] = bool({row[1] for row in relevant} == {'rotation', 'translation'}
                and all(np.array_equal(row[2], times) for row in relevant))
        combined = np.unique(np.r_[times, sample_times, *[row[2] for row in relevant]])
        measured = np.unique(np.r_[combined, (combined[:-1] + combined[1:]) / 2])
        samples = []; maximum_position = maximum_rotation = maximum_globe = 0.
        for seconds in measured:
            nodes, worlds, palette = old_state(float(seconds))
            expected_local = _interpolate_matrix(times, local_keys, float(seconds))
            actual_local = conversion.T @ face._matrix(nodes[index]) @ conversion
            position_error = float(np.linalg.norm(actual_local[:3, 3] - expected_local[:3, 3]))
            rotation_error = float(np.max(np.abs(actual_local[:3, :3] - expected_local[:3, :3])))
            maximum_position = max(maximum_position, position_error); maximum_rotation = max(maximum_rotation, rotation_error)
            original, observed = original_eye(part, palette)
            instantaneous = _rigid_fit(original, observed)
            expected_world = worlds[parent_id] @ expected_local
            interpolated = expected_world @ np.linalg.inv(rest_carrier)
            from_keys = original @ interpolated[:3, :3].T + interpolated[:3, 3]
            fitted_now = original @ instantaneous[:3, :3].T + instantaneous[:3, 3]
            yaw_local = conversion.T @ face._matrix(nodes[nodes_by_id[yaw]]) @ conversion
            pitch_local = conversion.T @ face._matrix(nodes[nodes_by_id[pitch]]) @ conversion
            expected_eye = expected_world @ yaw_local @ pitch_local @ np.asarray(current_joints[pitch]['inverse_bind_matrix'])
            wanted_globe = original @ expected_eye[:3, :3].T + expected_eye[:3, 3]
            actual_palette = np.asarray([worlds[identity] @ native_inverse[i] for i, identity in enumerate(skin_ids)])
            morph = np.asarray(nodes[actor_node].weights, dtype=float)
            actual_positions = (globe['positions'] + np.einsum('k,knj->nj', morph, globe['deltas'])) @ face.CONVERSION
            actual_globe = np.einsum('nk,nkij,nj->ni', globe['weights'], actual_palette[globe['joints']],
                                    np.column_stack((actual_positions, np.ones(len(actual_positions)))))[:, :3]
            globe_error = float(np.linalg.norm(actual_globe - wanted_globe, axis=1).max()); maximum_globe = max(maximum_globe, globe_error)
            samples.append({'time_seconds': float(seconds), 'original_body_key': bool(np.any(times == seconds)),
                'local_translation_error_m': position_error, 'local_rotation_component_error': rotation_error,
                'actual_globe_vs_source_carrier_and_gaze_max_m': globe_error,
                'instantaneous_source_skin_rigid_fit_residual_max_m': float(np.linalg.norm(fitted_now - observed, axis=1).max()),
                'interpolated_carrier_vs_instantaneous_source_fit_max_m': float(np.linalg.norm(from_keys - fitted_now, axis=1).max())})
        eye_checks['actual_local_translation_equation'] = maximum_position <= LIMITS['position_m']
        eye_checks['actual_local_rotation_equation'] = maximum_rotation <= LIMITS['rotation_component']
        eye_checks['actual_globe_follows_source_carrier_and_gaze'] = maximum_globe <= LIMITS['position_m']
        rows.append({'eye': eye['id'], 'joint_id': joint_id, 'parent_joint_id': parent_id,
            'original_body_key_times_seconds': times.tolist(), 'checked_times': len(measured), 'samples': samples,
            'maximum_local_translation_error_m': maximum_position,
            'maximum_local_rotation_component_error': maximum_rotation,
            'maximum_globe_error_m': maximum_globe,
            'checks': eye_checks, 'passed': bool(all(eye_checks.values()))})
    return {'applicable': True, 'checks': checks, 'eyes': rows,
            'passed': bool(all(checks.values()) and all(row['passed'] for row in rows)),
            'scope': 'proper rigid fits of archived source-eye skin at original body keys; local corrective translation/SLERP interpolation under unchanged head; instantaneous-fit deviation is diagnostic'}


def _source_faces(rest, part):
    start = part['vertex_start']
    return np.asarray(rest['faces'], dtype=np.int64)[part['face_start']:part['face_start'] + part['face_count']] - start


def _native_part(rest, part, observed, project):
    """Recover source indices from observed corners, including deindexed PLY."""
    points, triangles, _, _ = face._native_arrays(observed, project)
    expected = _source_faces(rest, part)
    if triangles.shape != expected.shape:
        raise ValueError('Observed ocular triangle count differs from its source part')
    positions = np.full((part['vertex_count'], 3), np.nan)
    positions[expected.ravel()] = points[triangles.ravel()]
    if not np.array_equal(positions[expected.ravel()], points[triangles.ravel()]):
        raise ValueError('Observed corners disagree about their original ocular vertex')
    return positions, points[triangles]


def _sphere(points):
    """Fit in centered coordinates and enclose every actual observed vertex."""
    points = np.asarray(points, dtype=float)
    if points.ndim != 2 or points.shape[1] != 3 or len(points) < 4 or not np.isfinite(points).all():
        raise ValueError('The actual eye needs at least four finite sphere vertices')
    origin = points.mean(0); local = points - origin
    solution, _, rank, _ = np.linalg.lstsq(np.column_stack((2 * local, np.ones(len(local)))),
                                         np.einsum('ij,ij->i', local, local), rcond=None)
    if rank != 4:
        raise ValueError('The actual source eye cannot define a three-dimensional sphere')
    centre = origin + solution[:3]; radii = np.linalg.norm(points - centre, axis=1)
    median = float(np.median(radii)); envelope = float(radii.max())
    if median <= 0 or not np.isfinite(np.r_[centre, radii]).all():
        raise ValueError('The actual source eye has no finite positive radius')
    return {'centre': centre, 'radius_m': median, 'enclosing_radius_m': envelope,
            'sphere_fit_max_m': float(np.max(np.abs(radii - median)))}


def _clearance(triangles, sphere):
    from trimesh.triangles import closest_point
    triangles = np.asarray(triangles, dtype=float)
    if not np.isfinite(triangles).all() or not len(triangles):
        raise ValueError('Lid clearance requires finite actual triangles')
    centre = sphere['centre']
    radius = sphere['enclosing_radius_m']
    # Use eye-radius coordinates so the library's absolute Voronoi tolerance
    # is not applied to dimensionally different micron-scale determinants.
    closest = closest_point((triangles - centre) / radius, np.zeros((len(triangles), 3)))
    distances = (np.linalg.norm(closest, axis=1) - 1) * radius
    areas = np.linalg.norm(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]), axis=1) / 2
    if not np.isfinite(distances).all():
        raise ValueError('An actual lid triangle has no finite sphere distance')
    return {'minimum_triangle_clearance_m': float(distances.min()),
            'minimum_triangle_area_m2': float(areas.min()),
            'worst_triangle': int(np.argmin(distances)), 'triangles': len(triangles),
            'passed': bool(distances.min() > LIMITS['minimum_triangle_clearance_m'] and areas.min() > 0)}


def _original_boundaries(actor, binding, project):
    rest = actor['rest_mesh']; skin = next(part for part in rest['parts'] if part['id'] == binding['skin_part_id'])
    faces = _source_faces(rest, skin); support = oral._arrays(binding['support'], project)
    provenance = binding.get('source_provenance', {}).get('derived_source_arrays')
    source = oral._arrays(provenance, project) if provenance else None
    rows = {}
    for eye in binding['eyes']:
        if source is not None:
            rim = np.flatnonzero(np.isin(source['source_vertex_indices'], source[eye['id'] + '_source_rim']))
        else:
            original = []
            for lid in eye['lids']:
                ancestry = oral._arrays(lid['ancestry'], project)
                outside = np.asarray(lid['outer_vertices']) - lid['vertex_start']
                if not len(outside): continue
                if 'source_indices' in ancestry:
                    indices, shares = ancestry['source_indices'][outside], ancestry['source_weights'][outside]
                else:
                    indices = ancestry['source_edge'][outside]; t = ancestry['source_t'][outside]
                    shares = np.column_stack((1 - t, t))
                original.extend(indices[shares > 0].tolist())
            rim = np.unique(np.asarray(original, dtype=np.int64))
        if len(rim) < 3 or rim.min() < 0 or rim.max() >= skin['vertex_count']:
            raise ValueError('The original eye boundary lost its retained source vertex correspondence')
        adjacent = np.flatnonzero(np.isin(faces, rim).any(axis=1))
        if not len(adjacent): raise ValueError('Original eye boundary has no retained neighboring source triangles')
        rows[eye['id']] = {'rim': rim, 'faces': faces[adjacent], 'current_faces': adjacent,
                           'original_faces': support['kept_skin_faces'][adjacent]}
    return skin, rows


def _boundary_measure(positions, boundary, sphere, skin_start):
    rim = boundary['rim']; points = positions[rim]
    if not np.isfinite(points).all(): raise ValueError('Original outer rim is absent from actual retained triangle corners')
    signed = np.linalg.norm(points - sphere['centre'], axis=1) - sphere['enclosing_radius_m']
    triangles = _clearance(positions[boundary['faces']], sphere)
    return {'source_rim_vertices': len(rim), 'rim_vertex_minimum_clearance_m': float(signed.min()),
            'inside_rim_vertices': (rim[signed < 0] + skin_start).tolist(),
            'worst_source_rim_vertex': int(rim[np.argmin(signed)] + skin_start),
            'adjacent_kept_triangles': triangles,
            'worst_original_kept_face': int(boundary['original_faces'][triangles['worst_triangle']]),
            'passed': bool(signed.min() > 0 and triangles['passed'])}


def _ownership(actor, binding, project):
    """Reconstruct deletion and rigid source-eye ownership from retained inputs."""
    previous = json.loads(oral._dependency(binding['rebind']['previous_actor'], project).read_text())
    before, rest = previous['rest_mesh'], actor['rest_mesh']
    count = len(before['vertices']); arrays = oral._arrays(binding['support'], project)
    old = {part['id']: part for part in before['parts']}; current = {part['id']: part for part in rest['parts']}
    if len(old) != len(before['parts']) or len(current) != len(rest['parts']):
        raise ValueError('Source actor has ambiguous part ranges')
    sphere_ids = {eye['sphere_part_id'] for eye in binding['eyes']}
    if len(binding['eyes']) != 2 or {eye['id'] for eye in binding['eyes']} != {'left', 'right'} or len(sphere_ids) != 2:
        raise ValueError('Ocular source must retain two distinct original eye owners')
    eye_rows = np.concatenate([np.arange(old[part]['vertex_start'], old[part]['vertex_start'] + old[part]['vertex_count'])
                               for part in sorted(sphere_ids)])
    protected = np.ones(count, bool); protected[eye_rows] = False
    kept, removed = arrays['kept_skin_faces'], arrays['removed_skin_faces']
    skin = old[binding['skin_part_id']]
    checks = {
        'all_previous_positions_exact': np.array_equal(np.asarray(rest['vertices'])[:count], before['vertices']),
        'all_previous_uv_exact': np.array_equal(np.asarray(rest['uv'])[:count], before['uv']),
        'original_joint_frames_exact': actor['rig']['joints'][:len(previous['rig']['joints'])] == previous['rig']['joints'],
        'old_vertex_count_exact': binding['rebind']['old_vertex_count'] == count,
        'only_original_eye_skin_rows_declared': np.array_equal(np.sort(eye_rows), np.sort(binding['rebind']['changed_old_skin_rows'])),
        'old_skin_indices_outside_eyes_exact': np.array_equal(np.asarray(actor['skin']['joint_indices'])[:count][protected], np.asarray(previous['skin']['joint_indices'])[protected]),
        'old_skin_weights_outside_eyes_exact': np.array_equal(np.asarray(actor['skin']['weights'])[:count][protected], np.asarray(previous['skin']['weights'])[protected]),
        'socket_faces_complete_partition': bool(kept.ndim == removed.ndim == 1 and kept.dtype.kind in 'iu' and removed.dtype.kind in 'iu'
            and len(kept) > 0 and len(removed) > 0 and np.array_equal(np.sort(np.r_[kept, removed]), np.arange(skin['face_count']))),
    }
    if not checks['socket_faces_complete_partition']:
        raise ValueError('Retained ocular deletion is not a complete distinct source-face partition')
    normal_affected = np.zeros(count, bool)
    normal_affected[skin['vertex_start'] + np.unique(_source_faces(before, skin)[removed])] = True
    checks['old_normals_outside_removed_face_incidence_exact'] = np.array_equal(
        np.asarray(rest['normals'])[:count][~normal_affected], np.asarray(before['normals'])[~normal_affected])
    for part_id, prior in old.items():
        part = current[part_id]
        checks['source_range:' + part_id] = all(part[key] == prior[key] for key in ('vertex_start', 'vertex_count'))
        wanted = _source_faces(before, prior)
        if part_id == binding['skin_part_id']: wanted = wanted[kept]
        checks['source_faces:' + part_id] = np.array_equal(_source_faces(rest, part), wanted)
        if part_id not in sphere_ids:
            checks['old_material_owner:' + part_id] = part.get('material') == prior.get('material')
    lid_ancestry = []
    joint_count = len(actor['skin']['joint_order'])
    previous_dense = np.zeros((count, joint_count))
    for column in range(4):
        np.add.at(previous_dense, (np.arange(count), np.asarray(previous['skin']['joint_indices'])[:, column]),
                  np.asarray(previous['skin']['weights'])[:, column])
    for eye in binding['eyes']:
        pitch = actor['skin']['joint_order'].index(eye['pitch_joint_id'])
        for part_id in [eye['sphere_part_id'], *[cap['part_id'] for cap in eye['caps']]]:
            part = current[part_id]; start = part['vertex_start']; end = start + part['vertex_count']
            indices = np.asarray(actor['skin']['joint_indices'])[start:end]
            weights = np.asarray(actor['skin']['weights'])[start:end]
            checks['rigid_gaze_owner:' + part_id] = bool(np.all(indices[:, 0] == pitch) and np.all(weights[:, 0] == 1) and np.all(weights[:, 1:] == 0))
        for lid in eye['lids']:
            part = current[lid['part_id']]; start = part['vertex_start']; end = start + part['vertex_count']
            ancestry = oral._arrays(lid['ancestry'], project)
            if 'source_indices' in ancestry:
                indices, shares = ancestry['source_indices'], ancestry['source_weights']
            else:
                indices = ancestry['source_edge']; t = ancestry['source_t']
                shares = np.column_stack((1 - t, t))
            radial = ancestry['radial_fraction']
            if (indices.ndim != 2 or indices.shape != shares.shape or len(indices) != part['vertex_count']
                    or indices.dtype.kind not in 'iu' or indices.min() < 0 or indices.max() >= skin['vertex_count']
                    or radial.shape != (len(indices),) or not np.isfinite(shares).all() or not np.isfinite(radial).all()
                    or np.any(shares < 0) or np.any(radial < 0) or np.any(radial > 1)
                    or not np.allclose(shares.sum(1), 1., rtol=0, atol=.000000000001)):
                raise ValueError('Lid source ancestry has invalid convex source coordinates')
            original = indices + skin['vertex_start']
            mapped = np.einsum('nk,nkj->nj', shares, np.asarray(before['vertices'])[original])
            fixed = radial == 0
            if not fixed.any(): raise ValueError('Lid source ancestry has no fixed source attachment')
            attachment_error = float(np.linalg.norm(np.asarray(rest['vertices'])[start:end][fixed] - mapped[fixed], axis=1).max())
            mapped_uv = np.einsum('nk,nkj->nj', shares, np.asarray(before['uv'])[original])
            expected_skin = np.einsum('nk,nkj->nj', shares, previous_dense[original]) * (1 - radial[:, None])
            expected_skin[:, actor['skin']['joint_order'].index(eye['parent_joint_id'])] += radial
            actual_skin = np.zeros_like(expected_skin)
            for column in range(4):
                np.add.at(actual_skin, (np.arange(len(indices)), np.asarray(actor['skin']['joint_indices'])[start:end, column]),
                          np.asarray(actor['skin']['weights'])[start:end, column])
            skin_error = float(np.max(np.abs(actual_skin - expected_skin)))
            lid_checks = {'source_attachment_position': attachment_error <= .0000001,
                          'source_uv_ancestry': bool(np.allclose(ancestry['source_uv'], mapped_uv, rtol=0, atol=.000000000001)),
                          'fixed_source_attachment_has_zero_blink_delta': bool(np.all(arrays['basis'][:, start:end][:, fixed] == 0)),
                          'source_skin_interpolation': bool(skin_error <= 128 * np.finfo(float).eps)}
            attachment = np.asarray(lid.get('attachment_vertices', lid['outer_vertices'])) - start
            if (attachment.ndim != 1 or not len(attachment) or attachment.dtype.kind not in 'iu'
                    or attachment.min() < 0 or attachment.max() >= len(indices)):
                raise ValueError('Lid attachment rows do not belong to their source part')
            lid_checks['declared_attachment_has_fixed_source_ancestry'] = bool(fixed[attachment].all())
            collar_count = lid.get('fixed_collar_vertex_count', 0)
            collar_faces = lid.get('fixed_collar_triangle_count', 0)
            if (type(collar_count) is not int or type(collar_faces) is not int
                    or not 0 <= collar_count < part['vertex_count'] or not 0 <= collar_faces < part['face_count']):
                raise ValueError('Declared fixed source collar counts are outside their actual part')
            if 'collar_source_face_indices' in ancestry:
                source_faces = ancestry['collar_source_face_indices']
                if (source_faces.ndim != 1 or source_faces.dtype.kind not in 'iu'
                        or (len(source_faces) and (source_faces.min() < 0 or source_faces.max() >= skin['face_count']))
                        or len(source_faces) != collar_faces or not collar_count):
                    raise ValueError('Fixed source collar has invalid original triangle ancestry')
                collar = _source_faces(rest, part)[:len(source_faces)]
                parent_faces = _source_faces(before, skin)[source_faces]
                belongs = np.any(indices[collar][..., None] == parent_faces[:, None, None, :], axis=-1)
                lid_checks['fixed_collar_declared_source_faces'] = bool(np.all(belongs | (shares[collar] == 0)))
                lid_checks['fixed_collar_only_uses_removed_faces'] = bool(np.isin(source_faces, removed).all())
                lid_checks['fixed_collar_prefix_exact_uv'] = np.array_equal(np.asarray(rest['uv'])[start:start + collar_count], mapped_uv[:collar_count].astype(np.float32))
                lid_checks['fixed_collar_prefix_zero_blink'] = bool(np.all(arrays['basis'][:, start:start + collar_count] == 0) and fixed[:collar_count].all())
                lid_checks['fixed_collar_prefix_positions'] = bool(np.max(np.linalg.norm(np.asarray(rest['vertices'])[start:start + collar_count] - mapped[:collar_count], axis=1)) <= .0000001)
                lid_checks['fixed_collar_face_ranges'] = bool(np.all(collar < collar_count) and np.all(_source_faces(rest, part)[collar_faces:] >= collar_count))
            elif collar_count or collar_faces:
                raise ValueError('Declared fixed source collar has no triangle ancestry')
            for key, value in lid_checks.items(): checks[key + ':' + lid['part_id']] = value
            lid_ancestry.append({'part_id': lid['part_id'], 'source_coordinates_per_vertex': indices.shape[1],
                'fixed_attachment_vertices': int(fixed.sum()), 'attachment_max_m': attachment_error,
                'fixed_collar_vertex_count': collar_count, 'fixed_collar_triangle_count': collar_faces,
                'skin_weight_component_max': skin_error, 'checks': lid_checks, 'passed': bool(all(lid_checks.values()))})
    return {'checks': checks, 'passed': bool(all(checks.values())), 'old_vertices': count,
            'removed_socket_faces': len(removed), 'kept_skin_faces': len(kept),
            'previous_actor_sha256': binding['rebind']['previous_actor']['sha256'], 'lid_ancestry': lid_ancestry,
            'source_vertices_unreferenced_by_current_triangles': int(len(rest['vertices']) - len(np.unique(rest['faces']))),
            'triangle_comparison_scope': 'used source corners; unused retained source rows are verified by exact source equality'}


def _retained_performance(source, actor, data, project):
    binding = actor['facial_composition']; records = source['face_performances']
    latest = records[binding['performance_id']]; names = latest['names']
    if len(names) != len(set(names)) or len(names) != len(data['basis']):
        raise ValueError('Current ocular performance has ambiguous source channel ownership')
    seen = {latest['id']}; current = latest; rows = []
    while current.get('producer', {}).get('origin_performance_id') is not None:
        identity = current['producer']['origin_performance_id']
        if identity in seen or identity not in records:
            raise ValueError('Retained facial performance ancestry is cyclic or missing')
        seen.add(identity); original = records[identity]; prior = oral._arrays(original['deformation'], project)
        old_names = original['names']
        if len(old_names) != len(set(old_names)) or any(name not in names for name in old_names):
            raise ValueError('An original facial channel was dropped or aliased')
        columns = [names.index(name) for name in old_names]; old_count = prior['basis'].shape[1]
        if prior['basis'].shape != (len(columns), old_count, 3) or old_count > data['basis'].shape[1]:
            raise ValueError('Retained facial basis has incompatible source dimensions')
        interpolated = np.column_stack([np.interp(data['times'], prior['times'], values) for values in prior['weights'].T])
        locations = np.searchsorted(data['times'], prior['times'])
        keys_present = bool(np.all(locations < len(data['times'])) and np.array_equal(data['times'][locations], prior['times']))
        checks = {
            'original_channels_retained_in_order': columns == sorted(columns),
            'original_basis_exact': np.array_equal(data['basis'][columns, :old_count], prior['basis']),
            'original_basis_zero_on_added_vertices': bool(np.all(data['basis'][columns, old_count:] == 0)),
            'original_keys_retained': keys_present,
            'original_key_weights_exact': bool(keys_present and np.array_equal(data['weights'][locations][:, columns], prior['weights'])),
            'intermediate_weights_reconstruct_original': bool(np.max(np.abs(data['weights'][:, columns] - interpolated)) <= 32 * np.finfo(float).eps),
            'shared_start_loop_body_clock': all(binding.get(key) == original.get(key) for key in ('start_seconds', 'loop', 'body_motion_id')),
        }
        old_control = original.get('oral_control'); current_control = binding.get('oral_control')
        if old_control:
            checks['oral_joint_retained'] = bool(current_control and current_control['joint_id'] == old_control['joint_id'])
            if current_control:
                old_angles = dict(zip(old_control['names'], old_control['angles_deg']))
                expected = np.array([old_angles.get(name, 0.) for name in names])
                checks['oral_coefficients_exact'] = np.array_equal(current_control['angles_deg'], expected)
                source_angle = interpolated @ np.asarray([old_angles[name] for name in old_names])
                actual_angle = data['weights'] @ np.asarray(current_control['angles_deg'])
                checks['original_jaw_signal_preserved'] = bool(np.max(np.abs(source_angle - actual_angle)) <= 128 * np.finfo(float).eps)
        rows.append({'performance_id': identity, 'deformation_sha256': original['deformation']['sha256'],
                     'producer_method': original.get('producer', {}).get('method'),
                     'producer_sha256': oral._semantic_hash(original.get('producer', {})),
                     'has_oral_control': bool(old_control), 'checks': checks, 'passed': bool(all(checks.values()))})
        current = original
    return {'ancestors': rows, 'passed': bool(rows and all(row['passed'] for row in rows)),
            'original_producer': {'performance_id': current['id'],
                'method': current.get('producer', {}).get('method'),
                'sha256': oral._semantic_hash(current.get('producer', {}))}}


def _joint_equations(gltf, channels, actor, ocular, record, data, sample_times):
    binding = actor['facial_composition']; names = record['names']
    expected_times, expected_weights = oral._export_clock(binding, data)
    controls = binding['ocular_control']; entries = []
    expected = []
    for joint in ocular['gaze_joints']:
        coefficients = [joint['coefficients'].get(name, 0.) for name in names]
        actual = [row for row in controls['joints'] if row['joint_id'] == joint['joint_id']]
        if len(actual) != 1 or actual[0]['coefficients_deg'] != coefficients:
            raise ValueError('Retained ocular controller differs from source gaze equations')
        expected.append((joint['joint_id'], coefficients, 'gaze'))
    if actor.get('oral_region'):
        jaw = actor['oral_region']['jaw']; declared = jaw['viseme_angles_deg']
        coefficients = [declared.get(name, 0.) for name in names]
        oral_control = binding.get('oral_control')
        if not oral_control or oral_control['joint_id'] != jaw['joint_id'] or oral_control['angles_deg'] != coefficients:
            raise ValueError('Retained oral controller differs from original jaw equations')
        expected.append((jaw['joint_id'], coefficients, 'oral_jaw'))
    rig_joints = {joint['id']: joint for joint in actor['rig']['joints']}
    for identity, coefficients, role in expected:
        nodes = [i for i, node in enumerate(gltf.nodes) if (node.extras or {}).get('imaginery_joint_id') == identity]
        if len(nodes) != 1:
            raise ValueError('An actual gaze or jaw joint has missing or duplicate ownership')
        index = nodes[0]; matches = [(times, values) for node, path, times, values in channels if node == index and path == 'rotation']
        if len(matches) != 1:
            raise ValueError('An actual gaze or jaw joint lost its animation channel')
        times, _ = matches[0]
        combined = np.unique(np.r_[expected_times, times, sample_times])
        measured = np.unique(np.r_[combined, (combined[:-1] + combined[1:]) / 2])
        angles = expected_weights @ np.asarray(coefficients)
        rest = face._rotation(rig_joints[identity]['rest_local_rotation']); maximum = 0.; worst = None
        # Fixed-axis source angles interpolate linearly. Their exported
        # quaternion channel must obey the same equation at keys and interiors.
        for seconds in measured:
            angle = float(np.interp(seconds, expected_times, angles))
            wanted = face.CONVERSION @ rest @ oral._axis_rotation([1., 0., 0.], angle) @ face.CONVERSION.T
            actual = face._rotation(face._sample_nodes(gltf, [row for row in channels if row[0] == index], float(seconds))[index].rotation)
            error = float(np.max(np.abs(actual - wanted)))
            if error > maximum: maximum, worst = error, float(seconds)
        entries.append({'joint_id': identity, 'role': role, 'checked_times': len(measured),
                        'maximum_rotation_component_error': maximum, 'worst_time_seconds': worst,
                        'source_clock_exact': bool(np.array_equal(times, expected_times)),
                        'passed': maximum <= LIMITS['rotation_component']})
    return {'joints': entries, 'passed': bool(entries and all(row['passed'] for row in entries))}


def _morph_equations(channels, actor, data, primitives):
    expected_times, expected_weights = oral._export_clock(actor['facial_composition'], data)
    _, _, times, values = next(row for row in channels if row[1] == 'weights')
    combined = np.unique(np.r_[expected_times, times])
    measured = np.unique(np.r_[combined, (combined[:-1] + combined[1:]) / 2])
    wanted = np.column_stack([np.interp(measured, expected_times, column) for column in expected_weights.T])
    actual = np.column_stack([np.interp(measured, times, column) for column in values.T])
    maximum = float(np.max(np.abs(wanted - actual)))
    targets = {}
    for part in actor['rest_mesh']['parts']:
        start = part['vertex_start']; end = start + part['vertex_count']
        expected = (data['basis'][:, start:end] @ face.CONVERSION.T).astype(np.float32)
        targets[part['id']] = bool(np.array_equal(primitives[part['id']]['deltas'], expected))
    return {'checked_times': len(measured), 'maximum_weight_component_error': maximum,
            'source_clock_exact': bool(np.array_equal(times, expected_times)),
            'position_targets_exact': targets,
            'passed': bool(maximum <= LIMITS['morph_weight_component'] and all(targets.values())),
            'scope': 'actual Float32 POSITION targets and piecewise linear coefficients on the union of source and GLB clocks'}


def _decoded_parts(gltf, actor, actor_node):
    primitives = {}
    for primitive in gltf.meshes[gltf.nodes[actor_node].mesh].primitives:
        part_id = (primitive.extras or {}).get('source_part_id')
        if part_id in primitives: raise ValueError('GLB duplicates an ocular actor part')
        attributes = primitive.attributes
        primitives[part_id] = {'primitive': primitive,
            'positions': face._float_array(gltf, face._attribute(attributes, 'POSITION'), 'VEC3'),
            'faces': face._accessor(gltf, primitive.indices, 'SCALAR').reshape(-1, 3),
            'joints': face._accessor(gltf, face._attribute(attributes, 'JOINTS_0'), 'VEC4'),
            'weights': face._float_array(gltf, face._attribute(attributes, 'WEIGHTS_0'), 'VEC4'),
            'deltas': np.asarray([face._float_array(gltf, face._attribute(target, 'POSITION'), 'VEC3') for target in primitive.targets])}
    if set(primitives) != {part['id'] for part in actor['rest_mesh']['parts']}:
        raise ValueError('GLB lost exact source ocular part ownership')
    return primitives


def _posed_parts(gltf, channels, primitives, actor_node, inverse_bind, seconds):
    nodes = face._sample_nodes(gltf, channels, seconds); worlds = face._worlds(gltf, nodes)
    inverse_mesh = np.linalg.inv(worlds[actor_node]); skin = gltf.skins[gltf.nodes[actor_node].skin]
    palette = np.asarray([inverse_mesh @ worlds[index] @ inverse_bind[i] for i, index in enumerate(skin.joints)])
    weights = np.asarray(nodes[actor_node].weights, dtype=float); posed = {}
    for identity, part in primitives.items():
        positions = part['positions'] + np.einsum('k,knj->nj', weights, part['deltas'])
        posed[identity] = np.einsum('nk,nkij,nj->ni', part['weights'], palette[part['joints']],
                                  np.column_stack((positions, np.ones(len(positions)))))[:, :3] @ face.CONVERSION
    return posed


def _material_owners(source, samples, actor, gltf, primitives):
    entity = next(row for row in source['entities'] if row['id'] == actor['entity_id'])
    paint_ids = {row['part_id'] for row in entity.get('params', {}).get('surface_paint', {}).get('parts', []) if row.get('strokes')}
    rows = []
    for part in face._parts(entity):
        part_id = part['id']; source_id = part.get('material') or entity.get('material') or 'default'
        primitive = primitives[part_id]['primitive']
        if primitive.material is None or not 0 <= primitive.material < len(gltf.materials):
            raise ValueError('An actual ocular actor part has no material owner')
        actual = (gltf.materials[primitive.material].extras or {}).get('imaginery_material_id')
        native_ids = []
        for sample in samples:
            native = next(row for row in sample['snapshot']['entities'] if row['id'] == actor['entity_id'])
            observed = next(row for row in face._parts(native) if row['id'] == part_id)
            native_ids.append(observed.get('material') or native.get('material') or 'default')
        painted = part_id in paint_ids
        okay = (bool(actual) and actual != source_id and all(value != source_id for value in native_ids)
                if painted else actual == source_id and all(value == source_id for value in native_ids))
        rows.append({'part_id': part_id, 'source_material_id': source_id, 'glb_material_id': actual,
                     'native_material_ids': sorted(set(native_ids)), 'painted': painted, 'passed': bool(okay)})
    return {'assignments': rows, 'passed': bool(all(row['passed'] for row in rows)),
            'scope': 'part assignment ownership only; compiled paint IDs are independent artifact identities'}


def _lid_material(source, actor, gltf, primitives):
    declared = actor['ocular_region'].get('lid_surface_material')
    if not declared:
        return {'applicable': False, 'passed': True, 'scope': 'Legacy source has no separate thin-lid material witness'}
    original = source['materials'][declared['source_material_id']]
    expected = copy.deepcopy(original); expected['id'] = declared['material_id']
    expected.setdefault('native', {})['two_sided'] = True
    clone = source['materials'][declared['material_id']]
    skin = next(part for part in actor['rest_mesh']['parts'] if part['id'] == actor['ocular_region']['skin_part_id'])
    checks = {'source_skin_material_owner': skin['material'] == declared['source_material_id'],
              'separate_lid_material_identity': declared['material_id'] != declared['source_material_id'],
              'source_inputs_cloned_exactly': clone == expected}
    rows = []
    for eye in actor['ocular_region']['eyes']:
        for lid in eye['lids']:
            primitive = primitives[lid['part_id']]['primitive']; material = gltf.materials[primitive.material]
            correct = bool(material.doubleSided is True and (material.extras or {}).get('imaginery_material_id') == declared['material_id'])
            rows.append({'part_id': lid['part_id'], 'actual_material_index': primitive.material,
                         'double_sided': bool(material.doubleSided), 'passed': correct})
    return {'applicable': True, 'source_material_id': declared['source_material_id'],
            'material_id': declared['material_id'], 'checks': checks, 'parts': rows,
            'passed': bool(all(checks.values()) and all(row['passed'] for row in rows)),
            'scope': 'exact native source input clone with separate identity and two-sided flag; actual GLB primitive material sidedness'}


def compare_glb(source, samples, project_dir, glb_path):
    """Compare an existing source and observed PLY snapshots to actual GLB bytes."""
    from pygltflib import GLTF2
    project = Path(project_dir).resolve(); path = Path(glb_path).resolve(); report = _report(path)
    try:
        report['artifact'].update(sha256=face._sha(path), bytes=path.stat().st_size)
        report['helpers'] = [{'path': str(p), 'sha256': face._sha(p)} for p in (Path(__file__), HELPER_PATH, oral.HELPER_PATH)]
        if len(source.get('actors', {})) != 1 or not samples:
            raise ValueError('This ocular profile requires one native actor and declared native samples')
        actor_id, actor = next(iter(source['actors'].items())); ocular = actor['ocular_region']
        binding = actor['facial_composition']; data = oral._arrays(binding['deformation'], project)
        record = source['face_performances'][binding['performance_id']]
        if not binding.get('ocular_control'):
            raise ValueError('Ocular source has no composed gaze and blink controller')
        report.update(actor_id=actor_id, entity_id=actor['entity_id'], ocular_binding_id=ocular['id'])
        report['source_ownership'] = _ownership(actor, ocular, project)
        report['retained_performance'] = _retained_performance(source, actor, data, project)
        report['native_glb'] = face.compare_glb(source, samples, project, path)
        gltf = GLTF2().load(str(path))
        actor_nodes = [i for i, node in enumerate(gltf.nodes) if (node.extras or {}).get('imaginery_entity_id') == actor['entity_id']]
        if len(actor_nodes) != 1 or gltf.nodes[actor_nodes[0]].skin is None:
            raise ValueError('Actual GLB has no unique ocular actor and skin owner')
        actor_node = actor_nodes[0]; skin = gltf.skins[gltf.nodes[actor_node].skin]
        inverse = face._float_array(gltf, skin.inverseBindMatrices, 'MAT4').reshape(-1, 4, 4).transpose(0, 2, 1)
        channels = face._channels(gltf, actor_node, len(data['basis']))
        primitives = _decoded_parts(gltf, actor, actor_node)
        report['morph_equations'] = _morph_equations(channels, actor, data, primitives)
        report['joint_equations'] = _joint_equations(gltf, channels, actor, ocular, record, data,
                                                     [row['time_seconds'] for row in samples])
        report['carrier_equations'] = _carrier_equations(gltf, channels, actor, ocular, project, actor_node,
            [row['time_seconds'] for row in samples], primitives, inverse)
        report['material_owners'] = _material_owners(source, samples, actor, gltf, primitives)
        report['lid_material'] = _lid_material(source, actor, gltf, primitives)
        rest = actor['rest_mesh']; parts = {part['id']: part for part in rest['parts']}
        skin_part, boundaries = _original_boundaries(actor, ocular, project)
        body_keys = _body_times(actor); required = np.r_[body_keys, (body_keys[:-1] + body_keys[1:]) / 2].astype(np.float32)
        sampled = np.asarray([sample['time_seconds'] for sample in samples], dtype=np.float32)
        report['checks']['body_keys_and_midpoints_observed'] = bool(np.isin(required, sampled).all())
        names = record['names']
        for sample in samples:
            seconds = float(sample['time_seconds'])
            native = next(row for row in sample['snapshot']['entities'] if row['id'] == actor['entity_id'])
            observed = {part['id']: part for part in face._parts(native)}
            actual = _posed_parts(gltf, channels, primitives, actor_node, inverse, seconds)
            original_skin, _ = _native_part(rest, skin_part, observed[skin_part['id']], project)
            weights = oral._source_weights(binding, data, seconds)
            row = {'time_seconds': seconds, 'eyes': []}; report['samples'].append(row)
            for eye in ocular['eyes']:
                identity = eye['sphere_part_id']; part = parts[identity]
                native_positions, _ = _native_part(rest, part, observed[identity], project)
                used = np.unique(_source_faces(rest, part)); source_positions = np.asarray(rest['vertices'])[part['vertex_start']:part['vertex_start'] + part['vertex_count']]
                native_sphere = _sphere(native_positions[used]); glb_sphere = _sphere(actual[identity][used]); original_sphere = _sphere(source_positions[used])
                geometry = {'native': native_sphere, 'glb': glb_sphere}
                eye_row = {'id': eye['id'], 'sphere_part_id': identity, 'spheres': {}, 'lids': []}
                row['eyes'].append(eye_row)
                for label, sphere in geometry.items():
                    eye_row['spheres'][label] = {key: value.tolist() if isinstance(value, np.ndarray) else value for key, value in sphere.items()}
                    eye_row['spheres'][label]['source_radius_error_m'] = abs(sphere['radius_m'] - original_sphere['radius_m'])
                triangles = _source_faces(rest, part)
                eye_row['glb_eye_rigidity'] = oral._rigidity(source_positions, actual[identity], triangles)
                eye_row['native_eye_rigidity'] = oral._rigidity(source_positions[used], native_positions[used], np.searchsorted(used, triangles))
                inner = {'native': {}, 'glb': {}}
                for lid in eye['lids']:
                    lid_id = lid['part_id']; lid_part = parts[lid_id]
                    native_positions, native_triangles = _native_part(rest, lid_part, observed[lid_id], project)
                    local = np.asarray(lid['inner_vertices']) - lid_part['vertex_start']
                    if local.dtype.kind not in 'iu' or local.min() < 0 or local.max() >= len(native_positions):
                        raise ValueError('Source lid inner edge does not belong to its actual part')
                    inner['native'][lid['kind']] = native_positions[local]; inner['glb'][lid['kind']] = actual[lid_id][local]
                    eye_row['lids'].append({'part_id': lid_id,
                        'native': _clearance(native_triangles, native_sphere),
                        'glb': _clearance(actual[lid_id][primitives[lid_id]['faces']], glb_sphere)})
                blink = sum(weights[names.index('blink_' + eye['id'] + '_' + str(i).zfill(2))] * i / ocular['blink_steps']
                            for i in range(1, ocular['blink_steps'] + 1))
                eye_row['source_blink'] = float(blink)
                eye_row['inner_edge_max_gap_m'] = {label: float(np.linalg.norm(edges['upper'] - edges['lower'], axis=1).max()) for label, edges in inner.items()}
                eye_row['original_boundary'] = {
                    'native': _boundary_measure(original_skin, boundaries[eye['id']], native_sphere, skin_part['vertex_start']),
                    'glb': _boundary_measure(actual[skin_part['id']], boundaries[eye['id']], glb_sphere, skin_part['vertex_start'])}
                checks = {'source_sphere_radius': abs(original_sphere['radius_m'] - eye['radius_m']) <= LIMITS['position_m'],
                          'rigid_eye_native': eye_row['native_eye_rigidity']['passed'],
                          'rigid_eye_glb': eye_row['glb_eye_rigidity']['passed'],
                          'triangles_clear_eye_native': all(lid['native']['passed'] for lid in eye_row['lids']),
                          'triangles_clear_eye_glb': all(lid['glb']['passed'] for lid in eye_row['lids']),
                          'original_boundary_clear_eye_native': eye_row['original_boundary']['native']['passed'],
                          'original_boundary_clear_eye_glb': eye_row['original_boundary']['glb']['passed'],
                          'closed_inner_edges': bool(blink < 1. - .000000001 or all(gap <= LIMITS['closed_edge_gap_m'] for gap in eye_row['inner_edge_max_gap_m'].values()))}
                eye_row['checks'] = checks; eye_row['passed'] = bool(all(checks.values()))
                if not eye_row['passed']:
                    _failure(report, {'time_seconds': seconds, 'eye': eye['id']}, 'Actual eye or lid geometry failed its measured source relation', checks=checks)
        for key in ('source_ownership', 'retained_performance', 'native_glb', 'joint_equations', 'morph_equations',
                    'carrier_equations', 'material_owners', 'lid_material'):
            report['checks'][key] = bool(report[key]['passed'])
            if not report[key]['passed']: _failure(report, key, 'Independent ' + key + ' checks failed')
        report['checks']['sampled_ocular_geometry'] = bool(report['samples'] and all(eye['passed'] for row in report['samples'] for eye in row['eyes']))
        report['passed'] = bool(all(report['checks'].values()) and not report['failures'])
    except (ValueError, TypeError, KeyError, IndexError, OSError, StopIteration, np.linalg.LinAlgError) as error:
        _failure(report, 'preflight_or_sample', str(error), type=type(error).__name__)
    return report


def consume(project_dir, glb_path, sample_times, output_path=None):
    """Read the current project, observe native packets and consume actual GLB."""
    from imaginery.store import ProjectStore
    from imaginery.snapshot import prepare_snapshot
    project = Path(project_dir).resolve(); path = Path(glb_path).resolve()
    try:
        times = list(sample_times)
        if (len(times) < 3 or any(isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.number))
                                or not np.isfinite(value) or value < 0 for value in times)
                or len(set(times)) != len(times)):
            raise ValueError('Ocular consumer needs distinct finite nonnegative endpoint and interior times')
        source = ProjectStore.open(project).snapshot()
        if len(source.get('actors', {})) != 1: raise ValueError('Ocular consumer requires one native actor owner')
        evaluated = _required_sample_times(next(iter(source['actors'].values())), times)
        samples = [{'time_seconds': float(seconds), 'snapshot': prepare_snapshot(source, project, time=float(seconds))} for seconds in evaluated]
        report = compare_glb(source, samples, project, path)
        report['requested_sample_times_seconds'] = [float(seconds) for seconds in times]
        report['evaluated_sample_times_seconds'] = evaluated
        report['source_revision'] = source['revision']
        report['source_sha256'] = oral._semantic_hash(source)
    except (ValueError, TypeError, KeyError, IndexError, OSError, StopIteration, np.linalg.LinAlgError) as error:
        report = _report(path); _failure(report, 'native_observation', str(error), type=type(error).__name__)
    if output_path is not None:
        output = Path(output_path); output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project_dir', type=Path); parser.add_argument('glb_path', type=Path)
    parser.add_argument('--times', nargs='+', type=float, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = consume(args.project_dir, args.glb_path, args.times, args.output)
    if args.output is None: print(json.dumps(result, indent=2, allow_nan=False))
    raise SystemExit(0 if result['passed'] else 1)
