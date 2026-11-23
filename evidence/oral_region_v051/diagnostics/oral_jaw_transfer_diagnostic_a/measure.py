"""Read-only counterfactual over the exact retained native attempt A.

No Studio deformation, sampling or binding operation is called. This independently
samples source body quaternions and applies source inverse-bind matrices, then
compares the reconstruction with actual saved PLY triangle corners.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation, Slerp

ATTEMPT = Path('/workspace/scratch/fd1dccedd6db/oral_region_native/attempt_a')
PROJECT = ATTEMPT / 'project'
OUTPUT = Path(__file__).resolve().parent
INPUTS = {}


def file(path):
    path = path.resolve()
    INPUTS[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return path


def read_json(path):
    return json.loads(file(path).read_text())


def arrays(ref):
    with np.load(file(PROJECT / ref['path']), allow_pickle=False) as archive:
        return {key: archive[key].copy() for key in archive.files}


def rotation(pose):
    if pose is None:
        return Rotation.identity(), np.zeros(3)
    if isinstance(pose, dict):
        translation = np.asarray(pose.get('translation', [0, 0, 0]), dtype=float)
        if 'euler_deg' in pose:
            return Rotation.from_euler('xyz', pose['euler_deg'], degrees=True), translation
        pose = pose.get('rotation', [0, 0, 0, 1])
    else:
        translation = np.zeros(3)
    return Rotation.from_quat(pose), translation


def body_sample(actor, seconds):
    clip = actor['motions'][actor['facial_composition']['body_motion_id']]
    frames = clip['frames']
    times = np.asarray([row['time'] for row in frames])
    seconds = float(np.clip(seconds, times[0], times[-1]))
    index = int(np.searchsorted(times, seconds, side='right'))
    if index == len(frames):
        return frames[-1]['pose'], np.asarray(frames[-1].get('root_translation', [0, 0, 0]))
    left, right = frames[index - 1], frames[index]
    fraction = (seconds - times[index - 1]) / (times[index] - times[index - 1])
    pose = {}
    for joint in actor['rig']['joints']:
        r0, t0 = rotation(left.get('pose', {}).get(joint['id']))
        r1, t1 = rotation(right.get('pose', {}).get(joint['id']))
        quaternion = Slerp([0, 1], Rotation.from_quat([r0.as_quat(), r1.as_quat()]))([fraction])[0]
        pose[joint['id']] = {'rotation': quaternion.as_quat().tolist(),
                             'translation': ((1 - fraction) * t0 + fraction * t1).tolist()}
    translation = ((1 - fraction) * np.asarray(left.get('root_translation', [0, 0, 0]))
                   + fraction * np.asarray(right.get('root_translation', [0, 0, 0])))
    return pose, translation


def palette(actor, seconds, angle):
    pose, root_translation = body_sample(actor, seconds)
    pose = dict(pose)
    pose[actor['oral_region']['jaw']['joint_id']] = {'euler_deg': [angle, 0, 0]}
    worlds = {}
    result = []
    for joint in actor['rig']['joints']:
        delta, translation = rotation(pose.get(joint['id']))
        local = np.eye(4)
        local[:3, :3] = Rotation.from_quat(joint['rest_local_rotation']).as_matrix() @ delta.as_matrix()
        local[:3, 3] = np.asarray(joint['rest_local_translation']) + translation
        world = worlds[joint['parent']] @ local if joint.get('parent') else local
        if not joint.get('parent'):
            world[:3, 3] += root_translation
        worlds[joint['id']] = world
        result.append(world @ np.asarray(joint['inverse_bind_matrix']))
    return np.asarray(result)


def dense_skin(actor):
    indices = np.asarray(actor['skin']['joint_indices'])
    weights = np.asarray(actor['skin']['weights'])
    result = np.zeros((len(weights), len(actor['rig']['joints'])))
    for column in range(indices.shape[1]):
        result[np.arange(len(weights)), indices[:, column]] += weights[:, column]
    return result


def deform(vertices, dense_weights, matrices):
    return np.einsum('nk,kij,nj->ni', dense_weights, matrices,
                     np.column_stack((vertices, np.ones(len(vertices)))))[:, :3]


def stats(values):
    values = np.asarray(values)
    return {'min': float(values.min()), 'mean': float(values.mean()), 'max': float(values.max())}


def displacement(opened, neutral, selected):
    delta = opened[selected] - neutral[selected]
    return {'vertex_distance_mm': stats(np.linalg.norm(delta, axis=1) * 1000),
            'centroid_vector_mm': (delta.mean(axis=0) * 1000).tolist(),
            'centroid_distance_mm': float(np.linalg.norm(delta.mean(axis=0)) * 1000)}


def main():
    source = read_json(ATTEMPT / 'authored-source.json')
    before = read_json(ATTEMPT / 'before-bind-source.json')
    clock = read_json(ATTEMPT / 'clock.json')
    original_measurements = read_json(ATTEMPT / 'sample-measurements.json')
    failure = read_json(ATTEMPT / 'failure.json')
    actor = source['actors']['face-actor']
    previous = before['actors']['face-actor']
    binding = actor['oral_region']
    support = arrays(binding['support'])
    deformation = arrays(actor['facial_composition']['deformation'])
    mapping = arrays({'path': 'references/anatomical_source/source-mapping.npz'})
    original_vertices = np.asarray(actor['rest_mesh']['vertices'], dtype=float)
    vertices = original_vertices.astype(np.float32).astype(np.float64)
    faces = np.asarray(actor['rest_mesh']['faces'])
    parts = {part['id']: part for part in actor['rest_mesh']['parts']}
    joints = [joint['id'] for joint in actor['rig']['joints']]
    head = joints.index(binding['jaw']['parent_joint_id'])
    jaw = joints.index(binding['jaw']['joint_id'])
    count = binding['old_vertex_count']
    fraction = support['jaw_fraction']
    current = dense_skin(actor)
    old = dense_skin(previous)
    proposed = current.copy()
    selected = np.flatnonzero(fraction > 0)
    proposed[selected] = 0
    proposed[selected, :old.shape[1]] = old[selected] * (1 - fraction[selected, None])
    proposed[selected, jaw] = fraction[selected]
    parent_only_expected = np.zeros((count, len(joints)))
    parent_only_expected[:, :old.shape[1]] = old
    parent_only_expected[:, head] = old[:, head] * (1 - fraction)
    parent_only_expected[:, jaw] = old[:, head] * fraction
    upper, lower = support['upper_rim'], support['lower_rim']
    original_ids = mapping['template_vertex_indices']
    centre = int(np.flatnonzero(original_ids == 493)[0])
    upper_centre = int(np.flatnonzero(original_ids == 474)[0])
    dental = parts[next(row['part_id'] for row in binding['components'] if row['role'] == 'lower_teeth')]
    dental_indices = np.arange(dental['vertex_start'], dental['vertex_start'] + dental['vertex_count'])
    helper_path = file(ATTEMPT / 'qualification-code/tools/consume_face_normal_v051.py')
    module_spec = importlib.util.spec_from_file_location('retained_face_decoder', helper_path)
    face = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(face)

    sample_results = []
    retained_arrays = {}
    for sample_number, seconds in enumerate(clock['sample_times_seconds']):
        weights = np.array([np.interp(seconds, deformation['times'], deformation['weights'][:, i])
                            for i in range(deformation['weights'].shape[1])])
        angle = float(weights @ np.asarray(actor['facial_composition']['oral_control']['angles_deg']))
        delta = np.einsum('k,knj->nj', weights, deformation['basis'])
        # The actual path computes offsets by subtracting its original retained
        # vertices again before adding them to the Float32 validated rest mesh.
        delta = original_vertices + delta - original_vertices
        posed_rest = vertices + delta
        open_palette = palette(actor, seconds, angle)
        neutral_palette = palette(actor, seconds, 0)
        current_open = deform(posed_rest, current, open_palette)
        current_neutral = deform(posed_rest, current, neutral_palette)
        alternative_open = deform(posed_rest, proposed, open_palette)
        alternative_neutral = deform(posed_rest, proposed, neutral_palette)
        # Same body pose without any facial morph is a separate baseline.
        current_closed = deform(vertices, current, neutral_palette)
        alternative_closed = deform(vertices, proposed, neutral_palette)
        snapshot = read_json(ATTEMPT / f'sample-{sample_number}-snapshot.json')
        native_entity = next(row for row in snapshot['entities'] if row['id'] == actor['entity_id'])
        native_parts = {row['id']: row for row in face._parts(native_entity)}
        maximum_error = 0.0
        maximum_float32_error = 0.0
        native_vertices = np.full_like(vertices, np.nan)
        for part_id, part in parts.items():
            file(PROJECT / native_parts[part_id]['path'])
            observed, native_faces, _, _ = face._native_arrays(native_parts[part_id], PROJECT)
            first, end = part['face_start'], part['face_start'] + part['face_count']
            source_corner_ids = faces[first:end].ravel()
            corners = observed[native_faces.ravel()]
            native_vertices[source_corner_ids] = corners
            maximum_error = max(maximum_error, float(np.abs(current_open[source_corner_ids] - corners).max()))
            packed = current_open[source_corner_ids].astype(np.float32).astype(np.float64)
            maximum_float32_error = max(maximum_float32_error, float(np.abs(packed - corners).max()))
        unchanged = np.flatnonzero(fraction == 0)
        result = {
            'time_seconds': seconds, 'jaw_angle_deg': angle, 'facial_weights': weights.tolist(),
            'current_reconstruction_vs_actual_ply_max_component_error_m': maximum_error,
            'float32_current_reconstruction_vs_actual_ply_max_component_error_m': maximum_float32_error,
            'lower_rim': {
                'current_jaw_only': displacement(current_open, current_neutral, lower),
                'total_transfer_jaw_only': displacement(alternative_open, alternative_neutral, lower),
                'total_transfer_neutral_rebase': displacement(alternative_neutral, current_neutral, lower),
                'current_all_facial_motion': displacement(current_open, current_closed, lower),
                'total_transfer_all_facial_motion': displacement(alternative_open, alternative_closed, lower),
            },
            'centre_lower_493': {
                'current_jaw_only': displacement(current_open, current_neutral, [centre]),
                'total_transfer_jaw_only': displacement(alternative_open, alternative_neutral, [centre]),
                'total_transfer_neutral_rebase': displacement(alternative_neutral, current_neutral, [centre]),
                'current_all_facial_motion': displacement(current_open, current_closed, [centre]),
                'total_transfer_all_facial_motion': displacement(alternative_open, alternative_closed, [centre]),
            },
            'lower_teeth': {
                'current_jaw_only': displacement(current_open, current_neutral, dental_indices),
                'total_transfer_jaw_only': displacement(alternative_open, alternative_neutral, dental_indices),
                'current_vs_proposed_positions_exact': np.array_equal(current_open[dental_indices], alternative_open[dental_indices]),
            },
            'rim_centroid_separation_mm': {
                'actual_native': float(np.linalg.norm(native_vertices[upper].mean(0) - native_vertices[lower].mean(0)) * 1000),
                'current_closed_no_facial_morph': float(np.linalg.norm(current_closed[upper].mean(0) - current_closed[lower].mean(0)) * 1000),
                'current_same_morph_jaw_zero': float(np.linalg.norm(current_neutral[upper].mean(0) - current_neutral[lower].mean(0)) * 1000),
                'total_transfer_open': float(np.linalg.norm(alternative_open[upper].mean(0) - alternative_open[lower].mean(0)) * 1000),
                'total_transfer_closed_no_facial_morph': float(np.linalg.norm(alternative_closed[upper].mean(0) - alternative_closed[lower].mean(0)) * 1000),
                'total_transfer_same_morph_jaw_zero': float(np.linalg.norm(alternative_neutral[upper].mean(0) - alternative_neutral[lower].mean(0)) * 1000),
            },
            'centre_rim_474_to_493_distance_mm': {
                'current_open': float(np.linalg.norm(current_open[upper_centre] - current_open[centre]) * 1000),
                'total_transfer_open': float(np.linalg.norm(alternative_open[upper_centre] - alternative_open[centre]) * 1000),
                'current_closed': float(np.linalg.norm(current_closed[upper_centre] - current_closed[centre]) * 1000),
                'total_transfer_closed': float(np.linalg.norm(alternative_closed[upper_centre] - alternative_closed[centre]) * 1000),
            },
            'outside_source_jaw_support': {
                'old_vertex_count': len(unchanged),
                'current_vs_proposed_positions_exact': np.array_equal(current_open[unchanged], alternative_open[unchanged]),
                'max_component_difference_m': float(np.abs(current_open[unchanged] - alternative_open[unchanged]).max()),
            },
        }
        assert result['float32_current_reconstruction_vs_actual_ply_max_component_error_m'] < .0000001
        assert result['outside_source_jaw_support']['current_vs_proposed_positions_exact']
        assert result['lower_teeth']['current_vs_proposed_positions_exact']
        sample_results.append(result)
        if seconds == clock['open_seconds']:
            retained_arrays.update(current_open=current_open, current_same_morph_neutral=current_neutral,
                                   total_transfer_open=alternative_open, total_transfer_same_morph_neutral=alternative_neutral,
                                   lower_rim=lower, upper_rim=upper, dental_indices=dental_indices,
                                   source_jaw_fraction=fraction, old_dense_weights=old,
                                   current_dense_weights=current, total_transfer_dense_weights=proposed,
                                   actual_native_vertices=native_vertices)

    before_after = {path: digest == hashlib.sha256(Path(path).read_bytes()).hexdigest()
                    for path, digest in INPUTS.items()}
    assert all(before_after.values())
    report = {
        'schema': 'imaginery.read-only-jaw-transfer-diagnostic.v051',
        'scope': 'Retained failed native A geometry; independent source FK and linear blend reconstruction against saved PLY. Proposed transfer is numeric only, never rendered or committed.',
        'native_failure': failure,
        'visual_acceptance': None,
        'current_policy': 'Only retained head-parent weight h is split: jaw h*f; head h*(1-f); all other prior influences unchanged.',
        'diagnostic_policy': 'For old vertices with source jaw fraction f>0, all prior influences are multiplied by (1-f) and jaw receives f. All old f=0 rows and all appended oral part rows remain byte-for-byte identical.',
        'comparison': 'Each jaw-only pair uses the same source body pose and identical facial morph offsets; neutral rebase is alternative jaw-zero minus current jaw-zero at that body pose. All-facial motion additionally includes the current authored soft viseme morph.',
        'warning_scope': 'Centroid separation and point movement do not establish visible aperture, collision absence, or visual acceptance. A contains no native images.',
        'current_weight_reconstruction_max_error': float(np.abs(current[:count] - parent_only_expected).max()),
        'lower_rim_summary': {
            'count': len(lower),
            'retained_head_parent_weight': stats(old[lower, head]),
            'source_jaw_fraction': stats(fraction[lower]),
            'current_effective_jaw_weight': stats(current[lower, jaw]),
            'total_transfer_jaw_weight': stats(proposed[lower, jaw]),
            'current_fraction_of_total_transfer_jaw_only_movement': stats(old[lower, head]),
            'total_transfer_multiplier': stats(1 / old[lower, head]),
        },
        'lower_rim_vertices': [
            {'rest_vertex': int(i), 'source_vertex': int(original_ids[i]),
             'retained_head_parent_weight': float(old[i, head]), 'source_jaw_fraction': float(fraction[i]),
             'current_effective_jaw_weight': float(current[i, jaw]), 'total_transfer_jaw_weight': float(proposed[i, jaw])}
            for i in lower],
        'centre_lower_493': {'rest_vertex': centre, 'retained_head_parent_weight': float(old[centre, head]),
                             'source_jaw_fraction': float(fraction[centre]),
                             'current_effective_jaw_weight': float(current[centre, jaw])},
        'support_counts': {'old_vertices': count, 'source_jaw_positive_vertices': len(selected),
                           'source_jaw_zero_vertices': int(np.count_nonzero(fraction == 0)),
                           'upper_rim': len(upper), 'lower_rim': len(lower), 'rigid_lower_dental_vertices_with_uv_copies': len(dental_indices)},
        'source_identity_checks': {'read_inputs_unchanged': all(before_after.values()), 'input_count': len(INPUTS)},
        'samples': sample_results,
    }
    np.savez_compressed(OUTPUT / 'open-sample-comparison.npz', **retained_arrays)
    (OUTPUT / 'measurements.json').write_text(json.dumps(report, indent=2) + '\n')
    (OUTPUT / 'input-identities.json').write_text(json.dumps({'files': INPUTS, 'unchanged_after': before_after}, indent=2) + '\n')
    open_row = next(row for row in sample_results if row['time_seconds'] == clock['open_seconds'])
    print(json.dumps({'weights': report['lower_rim_summary'], 'centre': report['centre_lower_493'],
                      'support': report['support_counts'], 'open': open_row,
                      'max_native_reconstruction_error_m': max(row['float32_current_reconstruction_vs_actual_ply_max_component_error_m'] for row in sample_results)}, indent=2))


if __name__ == '__main__':
    main()
