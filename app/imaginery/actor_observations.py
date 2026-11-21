"""Raw video body inference, camera recovery and editable target motion fitting."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from .actors import (_frame, _euler, _delta_pose, validate_rig, forward_kinematics,
    inverse_kinematics, _ground_height)
from .video_observations import decode_video_frames


def detect_motion(video, *, package=None, frame_indices=None, frame_count=90,
                  person_index=None, min_visibility=.45, output_directory=None):
    """Run the pinned native body detector on actual decoded source pixels."""
    import mediapipe as mp
    package = Path(package) if package else Path(__file__).resolve().parents[2] / 'runtime' / 'models' / 'pose-landmarker'
    manifest = json.loads((package / 'manifest.json').read_text()); filename = 'pose_landmarker_lite.task'
    model = package / filename; model_hash = hashlib.sha256(model.read_bytes()).hexdigest()
    if model_hash != manifest['files'][filename]['sha256']:
        raise ValueError('Body detector model checksum does not match its package')
    if not 0 <= min_visibility <= 1:
        raise ValueError('Motion visibility threshold must be in 0..1')
    cache = None; cache_key = None
    if output_directory is not None:
        from .store import atomic_json
        configuration = {'source_sha256': hashlib.sha256(Path(video).read_bytes()).hexdigest(), 'model_sha256': model_hash,
            'runtime_version': mp.__version__, 'frame_indices': frame_indices, 'frame_count': frame_count,
            'person_index': person_index, 'min_visibility': min_visibility,
            'implementation_sha256': hashlib.sha256(Path(__file__).read_bytes() + Path(__file__).with_name('video_observations.py').read_bytes()).hexdigest()}
        cache_key = hashlib.sha256(json.dumps(configuration, sort_keys=True).encode()).hexdigest()
        cache = Path(output_directory) / ('observations-' + cache_key[:24] + '.json')
        if cache.is_file():
            try:
                value = json.loads(cache.read_text()); payload = value['payload']
                if value['identity'] != cache_key or hashlib.sha256(json.dumps(payload, sort_keys=True, allow_nan=False).encode()).hexdigest() != value['payload_sha256']:
                    raise ValueError('Motion observation cache payload changed')
                from PIL import Image
                for item in payload['observations']:
                    if item.get('path'):
                        rgb = np.asarray(Image.open(item['path']).convert('RGB'))
                        if hashlib.sha256(rgb.tobytes()).hexdigest() != item['pixel_sha256']:
                            raise ValueError('Motion observation pixels changed')
                return {**payload, 'cache_hit': True, 'cache_identity': cache_key}
            except (OSError, ValueError, KeyError):
                pass
    decoded = decode_video_frames(video, frame_indices=frame_indices,
        frame_count=None if frame_indices is not None else frame_count, output_directory=output_directory)
    start = decoded['frames'][0]['time_seconds']; observations = []; previous = None; last_timestamp = -1
    options = mp.tasks.vision.PoseLandmarkerOptions(base_options=mp.tasks.BaseOptions(model_asset_path=str(model)),
        running_mode=mp.tasks.vision.RunningMode.VIDEO, num_poses=4,
        min_pose_detection_confidence=.5, min_pose_presence_confidence=.5, min_tracking_confidence=.5)
    with mp.tasks.vision.PoseLandmarker.create_from_options(options) as detector:
        for frame in decoded['frames']:
            timestamp = int(round((frame['time_seconds'] - start) * 1000))
            if timestamp <= last_timestamp:
                raise ValueError('Source PTS resolution exceeds the body provider millisecond clock; no silent clock quantization')
            last_timestamp = timestamp
            output = detector.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=frame['rgb']), timestamp)
            record = {k: value for k, value in frame.items() if k != 'rgb'}; record['detector_timestamp_ms'] = timestamp
            candidates = output.pose_landmarks; record['candidate_count'] = len(candidates)
            if not candidates:
                record['status'] = 'unobserved'; observations.append(record); continue
            centers = np.array([[(p[23].x + p[24].x) / 2, (p[23].y + p[24].y) / 2] for p in candidates])
            if previous is None:
                if len(candidates) > 1 and person_index is None:
                    raise ValueError('Multiple observed bodies require an initial person_index selection')
                selected = int(person_index or 0)
                if not 0 <= selected < len(candidates):
                    raise ValueError('Requested initial body candidate does not exist')
            else:
                distances = np.linalg.norm(centers - previous, axis=1); order = np.argsort(distances); selected = int(order[0])
                if distances[selected] > .35 or len(order) > 1 and distances[order[1]] - distances[selected] < .05:
                    record['status'] = 'association_ambiguous'; observations.append(record); continue
            previous = centers[selected]; points = candidates[selected]; world = output.pose_world_landmarks[selected]
            confidence = np.array([min(float(p.visibility or 0), float(p.presence or 0)) for p in points])
            record.update(status='observed_candidate', selected_candidate=selected,
                image_points=[[p.x * frame['width'], p.y * frame['height']] for p in points],
                body_points=[[p.x, p.y, p.z] for p in world], confidence=confidence.tolist(),
                visible_landmarks=np.flatnonzero(confidence >= min_visibility).tolist())
            observations.append(record)
    payload = {k: v for k, v in decoded.items() if k != 'frames'} | {'observations': observations,
        'provider': 'mediapipe_pose_landmarker_lite', 'runtime_version': mp.__version__,
        'model_sha256': model_hash, 'model_version': manifest['model_version'],
        'world_semantics': 'learned hip-relative body coordinates with inferred scale; never measured metric truth',
        'min_visibility': min_visibility, 'model_manifest': manifest}
    if cache is not None:
        atomic_json(cache, {'identity': cache_key, 'payload': payload,
            'payload_sha256': hashlib.sha256(json.dumps(payload, sort_keys=True, allow_nan=False).encode()).hexdigest()})
    return {**payload, 'cache_hit': False, 'cache_identity': cache_key}


def recover_camera(body_points, image_points, confidence, width, height, *, intrinsics=None,
                   min_visibility=.45, prior=None):
    """Recover a perspective camera against inferred body geometry and source pixels."""
    import cv2
    world = np.asarray(body_points, dtype=float); pixels = np.asarray(image_points, dtype=float); confidence = np.asarray(confidence, dtype=float)
    if world.shape != (33, 3) or pixels.shape != (33, 2) or confidence.shape != (33,) or not np.isfinite(world).all() or not np.isfinite(pixels).all():
        raise ValueError('Body camera fit requires 33 finite world/image landmark candidates')
    valid = confidence >= min_visibility
    if valid.sum() < 6:
        raise ValueError('Body camera fit has fewer than six visible candidates')
    if intrinsics is None:
        focal = float(max(width, height)); k = np.array([[focal, 0, width / 2], [0, focal, height / 2], [0, 0, 1.]])
        basis = {'kind': 'prior', 'assumed_focal_pixels': focal, 'assumed_principal_point': [width / 2, height / 2]}
    else:
        k = np.asarray(intrinsics, dtype=float)
        if k.shape != (3, 3) or not np.isfinite(k).all() or min(k[0, 0], k[1, 1]) <= 0 or not np.allclose(k[2], [0, 0, 1]):
            raise ValueError('Camera intrinsics require a finite calibrated 3x3 pinhole matrix')
        basis = {'kind': 'supplied_calibration'}
    good, rvec, tvec = cv2.solvePnP(world[valid], pixels[valid], k, None, flags=cv2.SOLVEPNP_SQPNP)
    if not good:
        raise ValueError('Perspective body camera initialization did not converge')
    initial = np.r_[rvec.ravel(), tvec.ravel()]
    if prior is not None:
        previous = np.r_[prior['rotation_vector'], prior['translation']]
        if np.isfinite(previous).all():
            def error(x):
                projected = cv2.projectPoints(world[valid], x[:3], x[3:], k, None)[0].reshape(-1, 2)
                return float(np.median(np.linalg.norm(projected - pixels[valid], axis=1)))
            if error(previous) < error(initial):
                initial = previous
    def residual(x):
        projected = cv2.projectPoints(world[valid], x[:3], x[3:], k, None)[0].reshape(-1, 2)
        return ((projected - pixels[valid]) * np.sqrt(confidence[valid, None])).ravel()
    solved = least_squares(residual, initial, loss='soft_l1', f_scale=3, max_nfev=80)
    rotation = Rotation.from_rotvec(solved.x[:3]).as_matrix(); camera_points = world @ rotation.T + solved.x[3:]
    if np.min(camera_points[valid, 2]) <= 0:
        raise ValueError('Body camera fit puts visible body geometry behind the lens')
    projected = cv2.projectPoints(world, solved.x[:3], solved.x[3:], k, None)[0].reshape(-1, 2)
    errors = np.linalg.norm(projected - pixels, axis=1)
    return {'rotation_vector': solved.x[:3].tolist(), 'translation': solved.x[3:].tolist(), 'rotation_matrix': rotation.tolist(),
        'intrinsics': k.tolist(), 'intrinsic_basis': basis, 'camera_points': camera_points.tolist(),
        'reprojection_rms_px': float(np.sqrt(np.mean(errors[valid] ** 2))), 'reprojection_max_px': float(errors[valid].max()),
        'visible_count': int(valid.sum()), 'projected_pixels': projected.tolist(),
        'scale_basis': 'source inferred body candidate scale', 'status': 'fitted' if solved.success else 'budget'}


def _body_roles(points):
    p = np.asarray(points); pelvis = (p[23] + p[24]) / 2; chest = (p[11] + p[12]) / 2
    head = (p[7] + p[8]) / 2; neck = chest * .65 + head * .35
    result = {'pelvis': pelvis, 'root': pelvis, 'spine': pelvis * .5 + chest * .5,
              'chest': chest, 'neck': neck, 'head': head}
    for side, ids in [('left', [11, 13, 15, 23, 25, 27]), ('right', [12, 14, 16, 24, 26, 28])]:
        result.update({side + '_' + role: p[index] for role, index in zip(('shoulder', 'elbow', 'wrist', 'hip', 'knee', 'ankle'), ids)})
    return result


def _bounded_observed_pose(rig, positions, prior=None):
    joints = rig['joints']; lookup = {j['id']: j for j in joints}; worlds = {}; pose = {}; clipped = []
    right = positions.get('right_shoulder', np.array([1., 0, 0])) - positions.get('left_shoulder', np.zeros(3))
    if np.linalg.norm(right) < .00001:
        right = np.array([1., 0, 0])
    for joint in joints:
        jid = joint['id']; parent = joint.get('parent'); role = joint.get('role', jid)
        children = [j for j in joints if j.get('parent') == jid and j.get('role', j['id']) in positions]
        if role in positions and children:
            direction = positions[children[0].get('role', children[0]['id'])] - positions[role]
            desired = _frame(direction, right)
        elif parent is not None:
            desired = worlds[parent] @ Rotation.from_quat(joint['rest_local_rotation']).as_matrix()
        else:
            desired = np.asarray(joint['rest_world_matrix'])[:3, :3]
        local = worlds[parent].T @ desired if parent else desired
        delta = Rotation.from_quat(joint['rest_local_rotation']).as_matrix().T @ local
        angles = _euler(Rotation.from_matrix(delta).as_quat()); bounded = np.clip(angles, joint['limits_deg']['min'], joint['limits_deg']['max'])
        if not np.allclose(angles, bounded):
            clipped.append(jid)
        pose[jid] = {'euler_deg': bounded.tolist()}
        local = Rotation.from_quat(joint['rest_local_rotation']).as_matrix() @ Rotation.from_euler('xyz', bounded, degrees=True).as_matrix()
        worlds[jid] = worlds[parent] @ local if parent else local
    return pose, clipped


def fit_observed_motion(rig, observations, *, intrinsics=None, body_scale=None, camera_world=None,
                        min_visibility=.45, temporal_seconds=.04, support=None,
                        contact_speed_mps=.12, contact_height_m=.04, tolerance_m=.025):
    """Fit target proportions and temporal rotations with explicit camera/scale gauge.

    camera_world is an optional list of world-from-camera matrices in Studio's
    Z-up frame. Without it, a fixed camera is an explicit scene prior.
    """
    validate_rig(rig)
    if temporal_seconds < 0 or tolerance_m <= 0:
        raise ValueError('Motion fit requires nonnegative temporal duration and positive metric tolerance')
    records = observations['observations'] if isinstance(observations, dict) else observations
    times = np.asarray([r['time_seconds'] for r in records], dtype=float)
    if not len(times) or not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
        raise ValueError('Observed motion must retain a strictly increasing source seconds clock')
    role_joints = {j.get('role', j['id']): j for j in rig['joints']}; lookup = {j['id']: j for j in rig['joints']}
    if not {'left_hip', 'right_hip', 'left_shoulder', 'right_shoulder'} <= set(role_joints):
        raise ValueError('Observed body motion requires a target humanoid role mapping')
    if camera_world is not None and len(camera_world) != len(records):
        raise ValueError('Calibrated camera poses must align one-to-one with decoded observations')
    if body_scale is None:
        ratios = []
        for record in records:
            if record.get('status') != 'observed_candidate':
                continue
            roles = _body_roles(record['body_points'])
            for joint in rig['joints']:
                parent = lookup.get(joint.get('parent')); role = joint.get('role', joint['id']); parent_role = parent.get('role', parent['id']) if parent else None
                if role in roles and parent_role in roles:
                    length = np.linalg.norm(roles[role] - roles[parent_role])
                    if length > .03:
                        ratios.append(np.linalg.norm(joint['rest_local_translation']) / length)
        if not ratios:
            raise ValueError('Observed bodies provide no target-corresponding segment length')
        body_scale = float(np.median(ratios)); scale_basis = 'constant fitted ratio of inferred body segments to target rest segments'
    else:
        body_scale = float(body_scale); scale_basis = 'supplied body scale prior'
    if not math.isfinite(body_scale) or body_scale <= 0:
        raise ValueError('Observed body scale must be positive and finite')
    conversion = np.array([[1., 0, 0], [0, 0, 1], [0, -1, 0]])
    frames = []; reports = []; camera_prior = None; first_root = None; previous_pose = None; previous_time = None; previous_feet = {}; latched = {}
    rest_root = np.asarray(lookup[rig['root_id']]['rest_position']); gaps = []
    for index, record in enumerate(records):
        time = float(record['time_seconds'])
        if record.get('status') != 'observed_candidate':
            gaps.append({'time': time, 'status': record.get('status', 'unobserved')}); continue
        try:
            camera = recover_camera(record['body_points'], record['image_points'], record['confidence'], record['width'], record['height'],
                intrinsics=intrinsics, min_visibility=min_visibility, prior=camera_prior)
        except ValueError as exc:
            gaps.append({'time': time, 'status': 'camera_unresolved', 'reason': str(exc)}); continue
        camera_prior = camera; points = np.asarray(camera['camera_points']) * body_scale
        if camera_world is None:
            points = points @ conversion.T
        else:
            transform = np.asarray(camera_world[index], dtype=float)
            if transform.shape != (4, 4) or not np.isfinite(transform).all() or not np.allclose(transform[3], [0, 0, 0, 1]):
                raise ValueError('Calibrated world-from-camera must be a finite affine matrix')
            points = points @ transform[:3, :3].T + transform[:3, 3]
        roles = _body_roles(points); root = roles['pelvis']
        if first_root is None:
            first_root = root.copy()
        translation = root - first_root; pose, clipped = _bounded_observed_pose(rig, roles)
        dt = time - previous_time if previous_time is not None else None
        if previous_pose is not None and temporal_seconds:
            alpha = 1 - math.exp(-dt / temporal_seconds)
            for joint in rig['joints']:
                jid = joint['id']; qa = _delta_pose(previous_pose[jid])[0]; qb = _delta_pose(pose[jid])[0]
                rotation = qa * Rotation.from_rotvec((qa.inv() * qb).as_rotvec() * alpha)
                angle = np.clip(_euler(rotation.as_quat()), joint['limits_deg']['min'], joint['limits_deg']['max'])
                pose[jid] = {'euler_deg': angle.tolist()}
        fk = forward_kinematics(rig, pose, root_translation=translation); targets = []; foot_state = {}
        if support is not None:
            for role in ('left_ankle', 'right_ankle'):
                jid = role_joints[role]['id']; observed = roles[role] - root + rest_root + translation
                old = previous_feet.get(role); speed = float(np.linalg.norm(observed - old) / dt) if old is not None and dt else 0.
                previous_feet[role] = observed.copy()
                try:
                    ground = _ground_height(observed, support)
                except ValueError:
                    foot_state[role] = {'status': 'support_absent', 'speed_mps': speed}; latched.pop(role, None); continue
                clearance = max(0., role_joints[role]['rest_position'][2] - _ground_height(role_joints[role]['rest_position'], support))
                contact = speed <= contact_speed_mps and abs(observed[2] - ground - clearance) <= contact_height_m
                if contact:
                    if role not in latched:
                        target = observed.copy(); target[2] = ground + clearance; latched[role] = target
                    targets.append({'joint_id': jid, 'position': latched[role].tolist()})
                else:
                    latched.pop(role, None)
                foot_state[role] = {'status': 'candidate_contact' if contact else 'free', 'speed_mps': speed, 'support_height_m': ground}
        if targets:
            solved = inverse_kinematics(rig, targets, initial_pose=pose, root_translation=translation, tolerance_m=tolerance_m, max_evaluations=60)
            pose = solved['pose']; contact_report = {k: solved[k] for k in ('status', 'targets', 'evaluations')}
        else:
            contact_report = {'status': 'not_requested' if support is None else 'no_candidate_contacts'}
        fk = forward_kinematics(rig, pose, root_translation=translation)
        observed_errors = {role: float(np.linalg.norm(np.asarray(fk['positions'][joint['id']]) - (roles[role] - root + rest_root + translation)))
                           for role, joint in role_joints.items() if role in roles}
        velocity = translation * 0 if not frames else (translation - np.asarray(frames[-1]['root_translation'])) / dt
        frames.append({'time': time, 'pose': pose, 'root_translation': translation.tolist(), 'root_velocity_mps': velocity.tolist(),
                       'source_pts': record.get('pts'), 'source_time_base': record.get('time_base'), 'feet': foot_state})
        reports.append({'time': time, 'camera': camera, 'clamped_joints': clipped, 'target_fit_residual_m': observed_errors,
                        'contact': contact_report, 'visible_landmarks': record.get('visible_landmarks', [])})
        previous_pose = pose; previous_time = time
    if not frames:
        raise ValueError('No usable raw body observation could produce a target motion candidate')
    return {'schema': 'imaginery.motion.v1', 'frames': frames, 'target_rig_identity': rig['identity'], 'clock': 'source seconds',
        'status': 'inferred_candidate_with_gaps' if gaps else 'inferred_candidate', 'gaps': gaps, 'fit_reports': reports,
        'body_scale': body_scale, 'scale_basis': scale_basis,
        'camera_basis': 'supplied calibrated world-from-camera poses' if camera_world is not None else 'fixed camera scene prior; camera and root global gauge remains inferred',
        'depth_semantics': 'inferred learned body shape and perspective camera fit; hidden motion is not measured',
        'temporal_seconds': temporal_seconds, 'temporal_method': 'time-aware SO3 exponential least-squares smoothing with target Euler limit projection',
        'root_velocity_basis': 'difference of fitted world displacement divided by actual source seconds',
        'gap_semantics': 'missing observations retained explicitly; interpolation between usable keys is inferred',
        'provider': 'native_mediapipe_camera_target_fit'}


def motion_from_video(rig, video, **args):
    detected = detect_motion(video, **{k: args[k] for k in ('package', 'frame_indices', 'frame_count', 'person_index', 'min_visibility', 'output_directory') if k in args})
    clip = fit_observed_motion(rig, detected, **{k: args[k] for k in ('intrinsics', 'body_scale', 'camera_world', 'min_visibility', 'temporal_seconds', 'support', 'contact_speed_mps', 'contact_height_m', 'tolerance_m') if k in args})
    clip['observation_receipt'] = detected
    return clip
