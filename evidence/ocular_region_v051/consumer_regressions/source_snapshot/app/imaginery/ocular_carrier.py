"""Rigid ocular frames derived from the retained source eye skin.

The original body keys and joint poses remain authored inputs. Only the new
carrier's corrective local pose is fitted at those keys. Between keys the
existing native motion sampler and GLB consumer use the same translation and
quaternion interpolation; no continuously evaluated fit or second clock is
introduced.
"""
from __future__ import annotations

import copy

import numpy as np
from scipy.spatial.transform import Rotation

from .actors import _hash, forward_kinematics, validate_rig
from .store import digest

SCHEMA = 'imaginery.ocular-source-carrier.v1'
METHOD = 'proper least-squares rigid fit of original eye vertices after original skin and body pose'


def _context(actor):
    rig = actor['rig']
    validate_rig(rig)
    vertices = np.asarray(actor['rest_mesh']['vertices'], dtype=float)
    indices = np.asarray(actor['skin']['joint_indices'])
    weights = np.asarray(actor['skin']['weights'], dtype=float)
    order = [joint['id'] for joint in rig['joints']]
    if (vertices.ndim != 2 or vertices.shape[1] != 3 or not np.isfinite(vertices).all()
            or indices.shape != (len(vertices), 4) or indices.dtype.kind not in 'iu'
            or weights.shape != indices.shape or not np.isfinite(weights).all()
            or np.any(indices < 0) or np.any(indices >= len(order)) or np.any(weights < 0)
            or not np.allclose(weights.sum(1), 1., rtol=0, atol=.000001)
            or actor['skin']['joint_order'] != order
            or actor['skin']['rig_identity'] != rig['identity']):
        raise ValueError('Ocular source carrier requires the original valid body skin')
    parts = {part['id']: part for part in actor['rest_mesh']['parts']}
    if len(parts) != len(actor['rest_mesh']['parts']):
        raise ValueError('Ocular source carrier has ambiguous source part ownership')
    return {'actor': actor, 'rig': rig, 'vertices': vertices, 'indices': indices,
            'weights': weights, 'parts': parts, 'order': order,
            'rest_sha256': digest(actor['rest_mesh']), 'skin_sha256': digest(actor['skin'])}


def _eye_rows(context, identity):
    part = context['parts'].get(identity)
    if part is None:
        raise ValueError('Ocular source carrier cannot find its original eye part')
    start, count = part['vertex_start'], part['vertex_count']
    if (type(start) is not int or type(count) is not int or count < 4
            or start < 0 or start + count > len(context['vertices'])):
        raise ValueError('Ocular source carrier has invalid original eye rows')
    rows = np.arange(start, start + count)
    points = context['vertices'][rows]
    centred = points - points.mean(0)
    if np.linalg.matrix_rank(centred) != 3:
        raise ValueError('Ocular source eye must define a three-dimensional rigid frame')
    solution, _, rank, _ = np.linalg.lstsq(
        np.c_[2 * centred, np.ones(len(points))], np.einsum('ij,ij->i', centred, centred), rcond=None)
    if rank != 4:
        raise ValueError('Ocular source eye has no measurable source centre')
    return rows, points, points.mean(0) + solution[:3]


def _record(context, *, part_id, centre, parent_id, joint_id):
    rows, points, fitted_centre = _eye_rows(context, part_id)
    centre = np.asarray(centre, dtype=float)
    if (centre.shape != (3,) or not np.isfinite(centre).all()
            or np.linalg.norm(centre - fitted_centre) > .0000001):
        raise ValueError('Ocular source carrier centre differs from its original eye')
    if parent_id not in context['order'] or not isinstance(joint_id, str) or not joint_id:
        raise ValueError('Ocular source carrier needs an original body parent and a new joint identity')
    return {'schema': SCHEMA, 'method': METHOD, 'joint_id': joint_id,
            'parent_joint_id': parent_id, 'source_eye_part_id': part_id,
            'source_vertex_start': int(rows[0]), 'source_vertex_count': len(rows),
            'centre_m': centre.tolist(), 'source_rig_identity': context['rig']['identity'],
            'source_rest_sha256': context['rest_sha256'], 'source_skin_sha256': context['skin_sha256'],
            'fit_vertex_rule': 'all original source eye part rows, including authored duplicates',
            'rest_frame': 'native XYZ world axes at the original fitted eye centre',
            'motion_rule': 'corrective local quaternion and translation only at each original body frame'}


def _carrier_joint(rig, record):
    known = {joint['id']: joint for joint in rig['joints']}
    parent = known.get(record['parent_joint_id'])
    if parent is None:
        raise ValueError('Ocular source carrier parent is missing')
    world = np.eye(4)
    world[:3, 3] = record['centre_m']
    local = np.linalg.inv(parent['rest_world_matrix']) @ world
    return {'id': record['joint_id'], 'parent': record['parent_joint_id'],
            'role': 'ocular_source_carrier', 'rest_position': record['centre_m'][:],
            'rest_local_translation': local[:3, 3].tolist(),
            'rest_local_rotation': Rotation.from_matrix(local[:3, :3]).as_quat().tolist(),
            'rest_world_matrix': world.tolist(), 'inverse_bind_matrix': np.linalg.inv(world).tolist(),
            'limits_deg': {'min': [-180., -180., -180.], 'max': [180., 180., 180.]}}


def _preserved_rig(rig, previous):
    validate_rig(rig)
    old = previous['joints']
    if rig['joints'][:len(old)] != old:
        raise ValueError('Ocular source carrier changed an original body joint')


def append_source_carrier(rig, old_actor, eye, parent_id, joint_id):
    """Append one source-owned rigid carrier without changing existing joints."""
    context = _context(old_actor)
    _preserved_rig(rig, context['rig'])
    if joint_id in {joint['id'] for joint in rig['joints']}:
        raise ValueError('Ocular source carrier joint identity already exists')
    record = _record(context, part_id=eye['source_eye_part_id'], centre=eye['centre_m'],
                     parent_id=parent_id, joint_id=joint_id)
    result = copy.deepcopy(rig)
    result['joints'].append(_carrier_joint(result, record))
    result['identity'] = _hash({key: value for key, value in result.items() if key != 'identity'})
    validate_rig(result)
    return result, record


def _checked_records(old_actor, new_rig, records):
    context = _context(old_actor)
    _preserved_rig(new_rig, context['rig'])
    if not isinstance(records, (list, tuple)) or not records:
        raise ValueError('Ocular source carrier migration needs its retained source records')
    joints = {joint['id']: joint for joint in new_rig['joints']}
    seen_joints, seen_parts, checked = set(), set(), []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError('Ocular source carrier record must be an object')
        try:
            expected = _record(context, part_id=record['source_eye_part_id'], centre=record['centre_m'],
                               parent_id=record['parent_joint_id'], joint_id=record['joint_id'])
        except KeyError as error:
            raise ValueError('Ocular source carrier record is incomplete') from error
        if record != expected:
            raise ValueError('Ocular source carrier record differs from the retained source')
        identity, part_id = record['joint_id'], record['source_eye_part_id']
        if (identity in context['order'] or identity in seen_joints or part_id in seen_parts
                or joints.get(identity) != _carrier_joint(new_rig, record)):
            raise ValueError('Ocular source carrier joint differs from its declared source frame')
        seen_joints.add(identity)
        seen_parts.add(part_id)
        rows, points, _ = _eye_rows(context, part_id)
        checked.append({'record': record, 'joint': joints[identity], 'rows': rows, 'points': points})
    return context, checked


def _rigid_fit(original, posed):
    source_centre, target_centre = original.mean(0), posed.mean(0)
    u, singular, vh = np.linalg.svd((original - source_centre).T @ (posed - target_centre))
    if singular[-1] <= max(singular[0] * .0000000001, .000000000000000001):
        raise ValueError('Original eye skin pose collapsed its rigid carrier fit')
    rotation = u @ vh
    if np.linalg.det(rotation) < 0:
        u[:, -1] *= -1
        rotation = u @ vh
    translation = target_centre - source_centre @ rotation
    affine = np.eye(4)
    affine[:3, :3] = rotation.T
    affine[:3, 3] = translation
    residual = float(np.linalg.norm(original @ rotation + translation - posed, axis=1).max())
    return affine, residual


def _extra_pose(context, checked, pose, root_translation):
    pose = pose or {}
    fk = forward_kinematics(context['rig'], pose, root_translation=root_translation)
    worlds = {identity: np.asarray(matrix) for identity, matrix in fk['world_matrices'].items()}
    palette = np.asarray([worlds[joint['id']] @ joint['inverse_bind_matrix'] for joint in context['rig']['joints']])
    result, diagnostics = {}, {}
    for item in checked:
        record, joint, rows, points = item['record'], item['joint'], item['rows'], item['points']
        posed = np.einsum('nk,nkij,nj->ni', context['weights'][rows],
                         palette[context['indices'][rows]], np.c_[points, np.ones(len(points))])[:, :3]
        fit, residual = _rigid_fit(points, posed)
        desired_world = fit @ joint['rest_world_matrix']
        local = np.linalg.inv(worlds[record['parent_joint_id']]) @ desired_world
        rest_rotation = Rotation.from_quat(joint['rest_local_rotation']).as_matrix()
        result[record['joint_id']] = {
            'rotation': Rotation.from_matrix(rest_rotation.T @ local[:3, :3]).as_quat().tolist(),
            'translation': (local[:3, 3] - joint['rest_local_translation']).tolist()}
        diagnostics[record['joint_id']] = {'source_eye_rigid_fit_max_m': residual,
            'fitted_centre_m': desired_world[:3, 3].tolist(),
            'proper_rotation_determinant': float(np.linalg.det(fit[:3, :3]))}
    return result, diagnostics


def _migrate(context, checked, new_rig):
    actor = context['actor']
    pose = copy.deepcopy(actor.get('pose') or {})
    extra, static_report = _extra_pose(context, checked, pose, actor.get('root_translation', [0., 0., 0.]))
    pose.update(extra)
    motions = copy.deepcopy(actor.get('motions', {}))
    reports = {}
    for identity, clip in motions.items():
        if clip.get('target_rig_identity', context['rig']['identity']) != context['rig']['identity']:
            raise ValueError('Ocular source carrier motion has a stale original rig identity')
        frames = clip.get('frames', [])
        times = np.asarray([frame.get('time') for frame in frames], dtype=float)
        if not len(frames) or not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
            raise ValueError('Ocular source carrier motion needs its ordered original body clock')
        frame_reports = []
        for frame in frames:
            original_pose = frame.get('pose') or {}
            extra, diagnostic = _extra_pose(context, checked, original_pose,
                                            frame.get('root_translation', [0., 0., 0.]))
            frame['pose'] = {**original_pose, **extra}
            frame_reports.append({'time': frame['time'], 'carriers': diagnostic})
        clip['target_rig_identity'] = new_rig['identity']
        reports[identity] = {'source_keys': len(frames), 'frames': frame_reports}
    report = {'method': METHOD, 'source_joint_pose_entries_preserved': True,
              'source_frame_clocks_preserved': True, 'source_root_translations_preserved': True,
              'interpolation': 'existing native SLERP and linear local translation on original body frames',
              'scope': 'source-derived body-key carrier migration; posed geometry and exported consumers are separate checks',
              'static_pose': static_report, 'motions': reports}
    return {'pose': pose, 'motions': motions, 'report': report}


def migrate_source_carriers(old_actor, new_rig, records):
    """Add corrective carrier entries to the original static pose and motions."""
    context, checked = _checked_records(old_actor, new_rig, records)
    return _migrate(context, checked, new_rig)


def _same_pose(actual, expected, original, carrier_ids):
    if not isinstance(actual, dict) or set(actual) != set(expected):
        raise ValueError('Ocular source carrier pose lost or added an undeclared joint')
    if {key: value for key, value in actual.items() if key not in carrier_ids} != (original or {}):
        raise ValueError('Ocular source carrier migration changed an original joint pose')
    for identity in carrier_ids:
        observed, wanted = actual[identity], expected[identity]
        if not isinstance(observed, dict) or set(observed) != {'rotation', 'translation'}:
            raise ValueError('Ocular source carrier needs its derived quaternion and translation')
        rotation = np.asarray(observed['rotation'], dtype=float)
        translation = np.asarray(observed['translation'], dtype=float)
        if (rotation.shape != (4,) or translation.shape != (3,)
                or not np.isfinite(rotation).all() or not np.isfinite(translation).all()
                or abs(np.linalg.norm(rotation) - 1) > .00000001
                or np.max(np.abs(translation - wanted['translation'])) > .000000001
                or np.max(np.abs(Rotation.from_quat(rotation).as_matrix() -
                                 Rotation.from_quat(wanted['rotation']).as_matrix())) > .0000000001):
            raise ValueError('Ocular source carrier pose differs from the original eye rigid fit')


def validate_source_carriers(actor, previous, records):
    """Rederive every added pose from immutable original geometry and body keys.

    Source identity hashes alone never admit changed carrier poses. Existing
    joint poses, clocks, root translations and unrelated clip fields are also
    compared directly with their original values.
    """
    context, checked = _checked_records(previous, actor['rig'], records)
    expected = _migrate(context, checked, actor['rig'])
    identities = {item['record']['joint_id'] for item in checked}
    if actor.get('root_translation', [0., 0., 0.]) != previous.get('root_translation', [0., 0., 0.]):
        raise ValueError('Ocular source carrier changed the original actor root translation')
    _same_pose(actor.get('pose'), expected['pose'], previous.get('pose'), identities)
    actual_motions = actor.get('motions', {})
    if set(actual_motions) != set(expected['motions']):
        raise ValueError('Ocular source carrier changed the original motion ownership')
    for identity, wanted in expected['motions'].items():
        actual = actual_motions[identity]
        if ({key: value for key, value in actual.items() if key != 'frames'} !=
                {key: value for key, value in wanted.items() if key != 'frames'}
                or len(actual.get('frames', [])) != len(wanted['frames'])):
            raise ValueError('Ocular source carrier changed unrelated motion metadata or frame count')
        original = previous['motions'][identity]
        for observed, target, source in zip(actual['frames'], wanted['frames'], original['frames']):
            if ({key: value for key, value in observed.items() if key != 'pose'} !=
                    {key: value for key, value in source.items() if key != 'pose'}):
                raise ValueError('Ocular source carrier changed an original frame clock or root motion')
            _same_pose(observed.get('pose'), target['pose'], source.get('pose'), identities)
    return {'passed': True, 'carriers': sorted(identities),
            'checked_static_pose': True,
            'checked_motion_frames': sum(len(clip['frames']) for clip in actual_motions.values()),
            'independently_rederived_from_previous_actor': True,
            'source_joint_pose_entries_exact': True, 'source_frame_metadata_exact': True}
