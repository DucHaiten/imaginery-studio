"""Native actor authoring: geometry-derived rigs, skin, FK, IK and motion.

The supported authoring domains are principal-axis chains and upright humanoid
body plans.  Rig inference records its geometric observations and anatomical
priors.  No pretrained model or per-asset answer skeleton is substituted.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import warnings

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation, Slerp
from scipy.sparse import coo_matrix, eye
from scipy.sparse.linalg import factorized

from .meshes import validate_mesh_arrays


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def mesh_identity(vertices, faces):
    checked = validate_mesh_arrays(vertices, faces)
    return hashlib.sha256(checked['vertices'].tobytes() + checked['faces'].tobytes()).hexdigest()


def _vector(value, name):
    result = np.asarray(value, dtype=float)
    if result.shape != (3,) or not np.isfinite(result).all():
        raise ValueError(name + ' requires three finite coordinates')
    return result


def _frame(direction, roll_reference=(1, 0, 0)):
    y = _vector(direction, 'joint direction'); length = np.linalg.norm(y)
    if length == 0:
        raise ValueError('A joint frame needs a nonzero bone direction')
    y /= length; ref = _vector(roll_reference, 'roll reference')
    x = ref - np.dot(ref, y) * y
    if np.linalg.norm(x) < 1e-8:
        ref = np.eye(3)[int(np.argmin(np.abs(y)))]; x = ref - np.dot(ref, y) * y
    x /= np.linalg.norm(x); z = np.cross(x, y)
    return np.column_stack((x, y, z))


def _euler(quaternion):
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)
        return Rotation.from_quat(quaternion).as_euler('xyz', degrees=True)


def make_rig(joints, *, domain='authored', provenance=None, limits=None):
    """Create proper rest frames and inverse binds from a typed joint tree."""
    if not isinstance(joints, list) or not joints:
        raise ValueError('Rig requires a nonempty joint list')
    by_id = {}
    for joint in joints:
        jid = joint.get('id')
        if not isinstance(jid, str) or not jid or jid in by_id:
            raise ValueError('Rig joint IDs must be unique nonempty strings')
        by_id[jid] = joint
    roots = [j for j in joints if j.get('parent') is None]
    if len(roots) != 1:
        raise ValueError('A rig requires exactly one root')
    ordered = []; visiting = set(); visited = set()
    def visit(jid):
        if jid in visiting:
            raise ValueError('Rig parent cycle')
        if jid in visited:
            return
        visiting.add(jid); parent = by_id[jid].get('parent')
        if parent is not None:
            if parent not in by_id:
                raise ValueError('Rig parent is missing')
            visit(parent)
        visiting.remove(jid); visited.add(jid); ordered.append(by_id[jid])
    for jid in by_id:
        visit(jid)
    positions = {j['id']: _vector(j.get('position', j.get('rest_position')), 'joint position') for j in ordered}
    transforms = {}; output = []
    for joint in ordered:
        jid = joint['id']; parent = joint.get('parent'); children = [j['id'] for j in ordered if j.get('parent') == jid]
        direction = positions[children[0]] - positions[jid] if children else positions[jid] - positions[parent] if parent else np.array([0, 1, 0])
        if np.linalg.norm(direction) < 1e-8:
            raise ValueError('Adjacent rest joints must have distinct positions')
        world = np.eye(4); world[:3, :3] = _frame(direction, joint.get('roll_reference', [1, 0, 0])); world[:3, 3] = positions[jid]
        local = np.linalg.inv(transforms[parent]) @ world if parent else world.copy(); transforms[jid] = world
        bound = copy.deepcopy((limits or {}).get(jid, joint.get('limits_deg', {'min': [-180, -180, -180], 'max': [180, 180, 180]})))
        lower, upper = _vector(bound['min'], 'joint lower limits'), _vector(bound['max'], 'joint upper limits')
        if np.any(lower > upper) or np.any(lower < -180) or np.any(upper > 180):
            raise ValueError('Joint Euler limits must be ordered within -180..180 degrees')
        output.append({'id': jid, 'parent': parent, 'role': joint.get('role', jid), 'rest_position': positions[jid].tolist(),
            'rest_local_translation': local[:3, 3].tolist(), 'rest_local_rotation': Rotation.from_matrix(local[:3, :3]).as_quat().tolist(),
            'rest_world_matrix': world.tolist(), 'inverse_bind_matrix': np.linalg.inv(world).tolist(), 'limits_deg': bound})
    rig = {'schema': 'imaginery.rig.v1', 'units': 'm', 'up_axis': 'Z', 'quaternion_order': 'xyzw',
           'root_id': roots[0]['id'], 'joints': output, 'domain': domain, 'provenance': provenance or {}}
    rig['identity'] = _hash(rig)
    return rig


def validate_rig(rig):
    if rig.get('identity') != _hash({k: v for k, v in rig.items() if k != 'identity'}):
        raise ValueError('Rig identity no longer matches its authored body')
    joints = rig.get('joints', []); ids = set(); roots = 0; worlds = {}
    if not joints:
        raise ValueError('Rig has no joints')
    for joint in joints:
        jid = joint['id']; parent = joint.get('parent')
        if jid in ids or parent is not None and parent not in ids:
            raise ValueError('Rig joints must be unique and in parent-first order')
        ids.add(jid); roots += parent is None
        rotation = np.asarray(joint['rest_local_rotation'], dtype=float)
        if rotation.shape != (4,) or not np.isfinite(rotation).all() or abs(np.linalg.norm(rotation) - 1) > 1e-5:
            raise ValueError('Rig rest quaternions must be unit xyzw values')
        local = np.eye(4); local[:3, :3] = Rotation.from_quat(rotation).as_matrix(); local[:3, 3] = _vector(joint['rest_local_translation'], 'rest local translation')
        world = worlds[parent] @ local if parent else local; worlds[jid] = world
        inverse = np.asarray(joint['inverse_bind_matrix'], dtype=float)
        if inverse.shape != (4, 4) or not np.isfinite(inverse).all() or not np.allclose(world @ inverse, np.eye(4), atol=1e-6):
            raise ValueError('Rig inverse bind does not match its rest frame')
        declared = np.asarray(joint['rest_world_matrix'], dtype=float)
        if declared.shape != (4, 4) or not np.allclose(world, declared, atol=1e-6):
            raise ValueError('Rig rest hierarchy disagrees with recorded world frame')
    if roots != 1:
        raise ValueError('Rig requires exactly one root')
    return worlds


def _slice_center(v, z, center, axis, half_width, fallback):
    coordinates = (v - center) @ axis
    selected = v[np.abs(coordinates - z) <= half_width]
    if not len(selected):
        closest = np.argsort(np.abs(coordinates - z))[:max(3, len(v) // 50)]
        selected = v[closest]
    result = selected.mean(axis=0) if len(selected) else fallback
    return result + axis * (z - np.dot(result - center, axis))


def autorig(vertices, faces, *, body_plan='chain', joint_count=6, up_axis=(0, 0, 1),
            forward_axis=(0, -1, 0), limits=None):
    """Infer a declared body plan from unrigged mesh coordinates and proportions."""
    checked = validate_mesh_arrays(vertices, faces); v = checked['vertices'].astype(float)
    center = v.mean(axis=0); span = np.ptp(v, axis=0)
    if max(span) <= 1e-8:
        raise ValueError('Mesh has no measurable actor extent')
    provenance = {'mesh_identity': mesh_identity(vertices, faces), 'input': 'raw_unrigged_mesh', 'inferred': [], 'priors': []}
    if body_plan == 'chain':
        if type(joint_count) is not int or not 2 <= joint_count <= 64:
            raise ValueError('Chain joint_count must be 2..64')
        _, singular, basis = np.linalg.svd(v - center, full_matrices=False)
        if singular[0] < singular[1] * 1.15:
            raise ValueError('Principal chain axis is ambiguous; provide a supported body-plan orientation')
        axis = basis[0]
        reference = _vector(up_axis, 'up axis')
        if np.dot(axis, reference) < 0:
            axis = -axis
        extent = (v - center) @ axis; low, high = float(extent.min()), float(extent.max()); step = (high - low) / (joint_count - 1)
        positions = [_slice_center(v, z, center, axis, step * .3, center + axis * z) for z in np.linspace(low, high, joint_count)]
        joints = [{'id': f'joint_{i}', 'role': f'chain_{i}', 'parent': f'joint_{i-1}' if i else None, 'position': position.tolist()} for i, position in enumerate(positions)]
        provenance['inferred'] = ['principal axis', 'cross-section centers', 'metric length']; provenance['priors'] = ['serial articulation', f'{joint_count} joints']
    elif body_plan == 'humanoid':
        up = _vector(up_axis, 'up axis'); up /= np.linalg.norm(up)
        forward = _vector(forward_axis, 'forward axis'); forward -= np.dot(forward, up) * up
        if np.linalg.norm(forward) < 1e-8:
            raise ValueError('Humanoid up and forward must be independent')
        forward /= np.linalg.norm(forward); right = np.cross(forward, up); right /= np.linalg.norm(right)
        basis = np.column_stack((right, forward, up)); p = (v - center) @ basis
        low, high = float(p[:, 2].min()), float(p[:, 2].max()); height = high - low
        if height < 1e-6 or np.ptp(p[:, 0]) < height * .08:
            raise ValueError('Mesh is outside the upright two-leg humanoid body-plan domain')
        def point(frac, side=0, limb=False):
            z = low + height * frac; candidates = np.abs(p[:, 2] - z) <= height * .04
            if side:
                candidates &= p[:, 0] * side > height * (.12 if limb else .015)
            else:
                candidates &= np.abs(p[:, 0]) <= height * .12
            selected = p[candidates]
            if len(selected) < 3:
                mask = p[:, 0] * side > 0 if side else np.ones(len(p), dtype=bool)
                pool = p[mask]; selected = pool[np.argsort(np.abs(pool[:, 2] - z))[:max(3, len(pool) // 40)]]
            q = selected.mean(axis=0); q[2] = z
            if not side:
                q[0] = 0
            return center + basis @ q
        specs = [('pelvis', None, .50, 0), ('spine', 'pelvis', .62, 0), ('chest', 'spine', .74, 0), ('neck', 'chest', .84, 0), ('head', 'neck', .94, 0)]
        joints = [{'id': jid, 'parent': parent, 'role': jid, 'position': point(frac, side).tolist()} for jid, parent, frac, side in specs]
        for side, label in ((-1, 'left'), (1, 'right')):
            shoulder = point(.77, side, True)
            arm = p[(p[:, 0] * side > abs((shoulder - center) @ right) * .8) & (p[:, 2] > low + height * .45)]
            if len(arm) < 3:
                raise ValueError('Humanoid arm region is unobserved in the supplied mesh')
            extremum = np.quantile(arm[:, 0] * side, .98); wrist_samples = arm[arm[:, 0] * side >= extremum]
            wrist = center + basis @ wrist_samples.mean(axis=0)
            if np.linalg.norm(wrist - shoulder) < height * .08:
                raise ValueError('Humanoid arm segmentation is ambiguous; declared body-plan does not fit this mesh')
            elbow_target = (shoulder + wrist) / 2; arm_world = center + arm @ basis.T
            distances = np.linalg.norm(arm_world - elbow_target, axis=1); elbow = arm_world[np.argsort(distances)[:max(3, len(arm_world) // 20)]].mean(axis=0)
            for jid, parent, position in [(label + '_shoulder', 'chest', shoulder), (label + '_elbow', label + '_shoulder', elbow), (label + '_wrist', label + '_elbow', wrist),
                (label + '_hip', 'pelvis', point(.48, side)), (label + '_knee', label + '_hip', point(.26, side)), (label + '_ankle', label + '_knee', point(.025, side))]:
                joints.append({'id': jid, 'parent': parent, 'role': jid, 'position': position.tolist()})
        provenance['inferred'] = ['mesh height', 'left/right limb cross sections', 'arm endpoint regions', 'cross-section joint centers']
        provenance['priors'] = ['upright humanoid body plan', 'shoulder/head/hip/knee height bands', 'two arms and two legs', 'declared orientation']
    else:
        raise ValueError('Supported geometric rig domains are chain and humanoid')
    return make_rig(joints, domain=body_plan, provenance=provenance, limits=limits)


def skin_weights(vertices, faces, rig, *, influences=4, method='diffusion', smoothing=2.0):
    """Compute bone-distance weights and diffuse them over actual mesh edges."""
    checked = validate_mesh_arrays(vertices, faces); validate_rig(rig)
    v, f = checked['vertices'].astype(float), checked['faces']; joints = rig['joints']; count = len(joints)
    if type(influences) is not int or not 1 <= influences <= 4:
        raise ValueError('glTF skin influences must be in 1..4')
    if method not in {'distance', 'diffusion'} or not math.isfinite(smoothing) or smoothing < 0:
        raise ValueError('Skinning requires distance/diffusion and nonnegative smoothing')
    positions = {j['id']: np.asarray(j['rest_position']) for j in joints}; distances = np.empty((len(v), count)); lengths = []
    for index, joint in enumerate(joints):
        a = positions[joint['id']]; children = [positions[j['id']] for j in joints if j.get('parent') == joint['id']]
        if not children:
            distances[:, index] = np.linalg.norm(v - a, axis=1)
            continue
        candidates = []
        for b in children:
            delta = b - a; length2 = np.dot(delta, delta); lengths.append(math.sqrt(length2))
            t = np.clip((v - a) @ delta / length2, 0, 1)
            candidates.append(np.linalg.norm(v - (a + t[:, None] * delta), axis=1))
        distances[:, index] = np.min(candidates, axis=0)
    scale = max(float(np.median(lengths)) * .35, .000001)
    logits = -(distances / scale) ** 2; logits -= logits.max(axis=1, keepdims=True)
    weights = np.exp(logits); weights /= weights.sum(axis=1, keepdims=True)
    if method == 'diffusion' and smoothing:
        # Exact-position seams share one solve node, so UV splits do not leave
        # skin discontinuities on an otherwise continuous surface.
        points, aliases = np.unique(v, axis=0, return_inverse=True); indexed = aliases[f]
        edges = np.sort(np.concatenate((indexed[:, [0, 1]], indexed[:, [1, 2]], indexed[:, [2, 0]])), axis=1); edges = np.unique(edges, axis=0)
        edge_weights = 1 / np.maximum(np.linalg.norm(points[edges[:, 0]] - points[edges[:, 1]], axis=1), .00000001)
        rows = np.concatenate((edges[:, 0], edges[:, 1])); cols = np.concatenate((edges[:, 1], edges[:, 0])); vals = np.tile(edge_weights, 2)
        adjacency = coo_matrix((vals, (rows, cols)), shape=(len(points), len(points))).tocsc(); degree = np.asarray(adjacency.sum(axis=1)).ravel()
        laplacian = coo_matrix((degree, (np.arange(len(points)), np.arange(len(points)))), shape=adjacency.shape).tocsc() - adjacency
        matrix = eye(len(points), format='csc') + smoothing / max(float(degree.max()), 1) * laplacian
        seeds = np.zeros((len(points), count)); mass = np.zeros(len(points)); np.add.at(seeds, aliases, weights); np.add.at(mass, aliases, 1); seeds /= mass[:, None]
        solve = factorized(matrix); smoothed = np.column_stack([solve(seeds[:, i]) for i in range(count)])
        weights = np.maximum(smoothed[aliases], 0); weights /= weights.sum(axis=1, keepdims=True)
    k = min(influences, count); order = np.argsort(-weights, axis=1, kind='stable')[:, :k]
    selected = np.take_along_axis(weights, order, axis=1); selected /= selected.sum(axis=1, keepdims=True)
    indices = np.zeros((len(v), 4), dtype=int); values = np.zeros((len(v), 4)); indices[:, :k] = order; values[:, :k] = selected
    return {'schema': 'imaginery.skin.v1', 'joint_indices': indices.tolist(), 'weights': values.tolist(),
            'joint_order': [j['id'] for j in joints], 'mesh_identity': mesh_identity(vertices, faces), 'rig_identity': rig['identity'],
            'method': method, 'influences': k, 'smoothing': smoothing, 'normalization_max_error': float(np.max(np.abs(values.sum(axis=1) - 1)))}


def _delta_pose(value):
    if value is None:
        return Rotation.identity(), np.zeros(3)
    if isinstance(value, dict):
        translation = _vector(value.get('translation', [0, 0, 0]), 'pose translation')
        if 'euler_deg' in value:
            return Rotation.from_euler('xyz', _vector(value['euler_deg'], 'pose euler'), degrees=True), translation
        value = value.get('rotation', [0, 0, 0, 1])
    else:
        translation = np.zeros(3)
    quaternion = np.asarray(value, dtype=float)
    if quaternion.shape != (4,) or not np.isfinite(quaternion).all() or abs(np.linalg.norm(quaternion) - 1) > 1e-5:
        raise ValueError('Pose quaternion must be a unit xyzw value')
    return Rotation.from_quat(quaternion), translation


def forward_kinematics(rig, pose=None, *, root_translation=(0, 0, 0), enforce_limits=True):
    validate_rig(rig); pose = pose or {}; ids = {j['id'] for j in rig['joints']}
    if set(pose) - ids:
        raise ValueError('Pose contains an unknown joint')
    root_delta = _vector(root_translation, 'root translation'); worlds = {}; violations = []
    for joint in rig['joints']:
        delta, translation = _delta_pose(pose.get(joint['id']))
        angles = _euler(delta.as_quat()) if not isinstance(pose.get(joint['id']), dict) or 'euler_deg' not in pose[joint['id']] else np.asarray(pose[joint['id']]['euler_deg'], dtype=float)
        lower = np.asarray(joint['limits_deg']['min']); upper = np.asarray(joint['limits_deg']['max'])
        excess = np.maximum(np.maximum(lower - angles, angles - upper), 0)
        if np.max(excess) > .000001:
            violations.append({'joint_id': joint['id'], 'maximum_degrees': float(excess.max())})
        local = np.eye(4); local[:3, :3] = Rotation.from_quat(joint['rest_local_rotation']).as_matrix() @ delta.as_matrix()
        local[:3, 3] = np.asarray(joint['rest_local_translation']) + translation
        parent = joint.get('parent'); world = worlds[parent] @ local if parent else local
        if parent is None:
            world[:3, 3] += root_delta
        worlds[joint['id']] = world
    if enforce_limits and violations:
        raise ValueError('Pose exceeds joint limits: ' + json.dumps(violations))
    return {'world_matrices': {jid: m.tolist() for jid, m in worlds.items()}, 'positions': {jid: m[:3, 3].tolist() for jid, m in worlds.items()},
            'limit_violations': violations, 'root_translation': root_delta.tolist(), 'rig_identity': rig['identity']}


def deform_mesh(vertices, faces, rig, skin, pose=None, *, normals=None, root_translation=(0, 0, 0),
                morph_offsets=None, backend='cpu', normal_policy='skin', uv=None, root=None, output_dir=None):
    checked = validate_mesh_arrays(vertices, faces, normals)
    if skin.get('mesh_identity') != mesh_identity(vertices, faces) or skin.get('rig_identity') != rig['identity']:
        raise ValueError('Skin binding is stale for the current mesh or rig')
    order = [j['id'] for j in rig['joints']]
    if skin.get('joint_order') != order:
        raise ValueError('Skin joint order differs from the rig')
    indices, weights = np.asarray(skin['joint_indices']), np.asarray(skin['weights'], dtype=float)
    if indices.shape != (len(vertices), 4) or indices.dtype.kind not in 'iu' or indices.min() < 0 or indices.max() >= len(order) or weights.shape != indices.shape or not np.isfinite(weights).all() or np.any(weights < 0) or not np.allclose(weights.sum(axis=1), 1, atol=1e-6):
        raise ValueError('Skin indices/weights are invalid or unnormalized')
    fk = forward_kinematics(rig, pose, root_translation=root_translation)
    from .gpu_actor_adapter import deformation_options
    options = deformation_options({'backend': backend, 'normal_policy': normal_policy})
    delta = None if morph_offsets is None else np.asarray(morph_offsets, dtype=float)
    if delta is not None and (delta.shape != checked['vertices'].shape or not np.isfinite(delta).all()):
        raise ValueError('Actor morph offsets must be finite N by 3 in the original rest frame')
    if options['backend'] != 'cpu':
        from .gpu_actor_adapter import deform_actor
        return deform_actor(checked['vertices'], checked['faces'], rig, skin, fk, normals=checked['normals'],
            uv=uv, morph_offsets=delta, backend=options['backend'], normal_policy=options['normal_policy'],
            root=root, output_dir=output_dir)
    matrices = np.array([np.asarray(fk['world_matrices'][j['id']]) @ np.asarray(j['inverse_bind_matrix']) for j in rig['joints']])
    posed_rest = checked['vertices'] if delta is None else checked['vertices'] + delta
    homogeneous = np.column_stack((posed_rest, np.ones(len(vertices))))
    output = np.einsum('nk,nkij,nj->ni', weights, matrices[indices], homogeneous)[:, :3]
    n = None
    if checked['normals'] is not None:
        n = np.einsum('nk,nkij,nj->ni', weights, matrices[indices, :3, :3], checked['normals'])
        length = np.linalg.norm(n, axis=1)
        if np.any(length == 0):
            raise ValueError('Skin pose collapsed a normal direction')
        n /= length[:, None]
    if options['normal_policy'] == 'geometry':
        from .geometry_v050 import _normals
        n = _normals(output, checked['faces'])
    validated = validate_mesh_arrays(output, checked['faces'], n)
    return {'vertices': validated['vertices'].tolist(), 'faces': checked['faces'].tolist(), 'normals': None if n is None else n.tolist(),
            'kinematics': fk, 'method': 'linear blend skinning with explicit inverse-bind and proper rest transforms',
            'deformation': {'backend': 'cpu', 'normal_policy': options['normal_policy'], 'morph_before_skin': delta is not None}}


def inverse_kinematics(rig, targets, *, initial_pose=None, root_translation=(0, 0, 0),
                       tolerance_m=.0001, max_evaluations=250, movable_joints=None):
    """Bounded nonlinear IK with a separate FK residual and limit report."""
    validate_rig(rig)
    if not targets or not math.isfinite(tolerance_m) or tolerance_m <= 0 or type(max_evaluations) is not int or max_evaluations < 1:
        raise ValueError('IK needs targets, positive metric tolerance and an evaluation budget')
    joints = {j['id']: j for j in rig['joints']}; targets = copy.deepcopy(targets); ancestors = set()
    for target in targets:
        jid = target.get('joint_id')
        if jid not in joints:
            raise ValueError('IK target joint does not exist')
        _vector(target['position'], 'IK target'); weight = target.get('weight', 1)
        if not isinstance(weight, (int, float)) or not math.isfinite(weight) or weight <= 0:
            raise ValueError('IK target weight must be positive')
        parent = joints[jid].get('parent')
        while parent:
            ancestors.add(parent); parent = joints[parent].get('parent')
    if movable_joints is not None:
        if set(movable_joints) - set(joints):
            raise ValueError('IK movable joint does not exist')
        ancestors &= set(movable_joints)
    initial_pose = copy.deepcopy(initial_pose or {}); angles = {}; translations = {}
    for jid in joints:
        delta, offset = _delta_pose(initial_pose.get(jid)); angles[jid] = _euler(delta.as_quat()); translations[jid] = offset
    variables = []; low = []; high = []; x0 = []
    for joint in rig['joints']:
        jid = joint['id']
        if jid not in ancestors:
            continue
        for axis in range(3):
            lower, upper = joint['limits_deg']['min'][axis], joint['limits_deg']['max'][axis]
            if lower < upper:
                variables.append((jid, axis)); low.append(lower); high.append(upper); x0.append(np.clip(angles[jid][axis], lower, upper))
            else:
                angles[jid][axis] = lower
    def pose_for(x):
        current = {jid: a.copy() for jid, a in angles.items()}
        for value, (jid, axis) in zip(x, variables):
            current[jid][axis] = value
        return {jid: {'euler_deg': a.tolist(), **({'translation': translations[jid].tolist()} if np.any(translations[jid]) else {})} for jid, a in current.items()}
    def residual(x):
        fk = forward_kinematics(rig, pose_for(x), root_translation=root_translation)
        return np.concatenate([(np.asarray(fk['positions'][t['joint_id']]) - t['position']) * math.sqrt(t.get('weight', 1)) for t in targets])
    if variables:
        # A straight chain is a stationary singularity for a target on its
        # own axis. A deterministic sub-degree seed opens its bending DOF.
        seed = np.asarray(x0, dtype=float)
        if np.linalg.norm(residual(seed)) > tolerance_m:
            seed = np.clip(seed + np.array([.1 if a == 0 else -.1 if a == 2 else 0 for _, a in variables]), np.asarray(low) + 1e-9, np.asarray(high) - 1e-9)
        solved = least_squares(residual, seed, bounds=(low, high), max_nfev=max_evaluations,
                               ftol=1e-10, xtol=1e-10, gtol=1e-10, diff_step=.001)
        pose = pose_for(solved.x); evaluations = int(solved.nfev)
    else:
        pose = pose_for([]); evaluations = 0
    fk = forward_kinematics(rig, pose, root_translation=root_translation, enforce_limits=False)
    measurements = []
    root_position = np.asarray(fk['positions'][rig['root_id']])
    for target in targets:
        jid = target['joint_id']; achieved = np.asarray(fk['positions'][jid]); error = float(np.linalg.norm(achieved - target['position']))
        length = 0.0; cursor = jid
        while joints[cursor].get('parent'):
            length += float(np.linalg.norm(joints[cursor]['rest_local_translation'])); cursor = joints[cursor]['parent']
        measurements.append({'joint_id': jid, 'requested': target['position'], 'achieved': achieved.tolist(), 'error_m': error,
            'geometrically_within_chain_reach': bool(np.linalg.norm(np.asarray(target['position']) - root_position) <= length + tolerance_m), 'converged': error <= tolerance_m})
    return {'pose': pose, 'root_translation': list(root_translation), 'status': 'solved' if all(t['converged'] for t in measurements) and not fk['limit_violations'] else 'not_converged',
            'targets': measurements, 'limit_violations': fk['limit_violations'], 'evaluations': evaluations, 'tolerance_m': tolerance_m, 'rig_identity': rig['identity']}


def retarget_motion(source_rig, target_rig, frames, *, mapping=None, root_scale=None):
    """Map rest-relative world motion into independent target local frames."""
    source_rest = validate_rig(source_rig); target_rest = validate_rig(target_rig)
    source_by_role = {}
    for joint in source_rig['joints']:
        source_by_role.setdefault(joint.get('role', joint['id']), []).append(joint['id'])
    mapping = dict(mapping or {})
    for joint in target_rig['joints']:
        if joint['id'] not in mapping:
            matches = source_by_role.get(joint.get('role', joint['id']), [])
            if len(matches) != 1:
                raise ValueError('Retarget correspondence is missing or ambiguous for ' + joint['id'])
            mapping[joint['id']] = matches[0]
        if mapping[joint['id']] not in source_rest:
            raise ValueError('Retarget source joint is missing')
    if root_scale is None:
        source_joints = {j['id']: j for j in source_rig['joints']}; ratios = []
        for target in target_rig['joints']:
            origin = source_joints[mapping[target['id']]]
            slen = np.linalg.norm(origin['rest_local_translation']) if origin.get('parent') else 0
            if target.get('parent') and slen > 0:
                ratios.append(np.linalg.norm(target['rest_local_translation']) / slen)
        root_scale = float(np.median(ratios)) if ratios else 1.0
    if not math.isfinite(root_scale) or root_scale <= 0:
        raise ValueError('Retarget root scale must be positive')
    output = []; previous = -math.inf; clipped = []
    for frame in frames:
        time = float(frame['time'])
        if not math.isfinite(time) or time <= previous:
            raise ValueError('Motion frame times must be finite and strictly increasing')
        previous = time; source_fk = forward_kinematics(source_rig, frame.get('pose'), root_translation=frame.get('root_translation', [0, 0, 0]))
        target_world = {}; pose = {}
        for joint in target_rig['joints']:
            jid = joint['id']; sid = mapping[jid]; parent = joint.get('parent')
            source_delta = np.asarray(source_fk['world_matrices'][sid])[:3, :3] @ source_rest[sid][:3, :3].T
            desired = source_delta @ target_rest[jid][:3, :3]
            local = target_world[parent].T @ desired if parent else desired
            delta = Rotation.from_quat(joint['rest_local_rotation']).as_matrix().T @ local
            angles = _euler(Rotation.from_matrix(delta).as_quat()); bounded = np.clip(angles, joint['limits_deg']['min'], joint['limits_deg']['max'])
            if not np.allclose(angles, bounded, atol=1e-6):
                clipped.append({'time': time, 'joint_id': jid, 'requested_deg': angles.tolist(), 'achieved_deg': bounded.tolist()})
            pose[jid] = {'euler_deg': bounded.tolist()}
            actual_local = Rotation.from_quat(joint['rest_local_rotation']).as_matrix() @ Rotation.from_euler('xyz', bounded, degrees=True).as_matrix()
            target_world[jid] = target_world[parent] @ actual_local if parent else actual_local
        output.append({'time': time, 'pose': pose, 'root_translation': (np.asarray(frame.get('root_translation', [0, 0, 0])) * root_scale).tolist()})
    return {'schema': 'imaginery.motion.v1', 'frames': output, 'mapping': mapping, 'root_scale': root_scale,
            'clamped_joint_samples': clipped, 'status': 'limit_constrained' if clipped else 'retargeted',
            'source_rig_identity': source_rig['identity'], 'target_rig_identity': target_rig['identity'], 'clock': 'seconds'}


def sample_motion(clip, rig, time, *, loop=False):
    """Seek pure editable curves without accumulating previous-frame state."""
    if clip.get('target_rig_identity', rig['identity']) != rig['identity']:
        raise ValueError('Motion is stale for the target rig')
    frames = clip['frames']; timestamps = np.asarray([f['time'] for f in frames], dtype=float)
    if not len(frames) or not np.isfinite(timestamps).all() or np.any(np.diff(timestamps) <= 0) or not np.isfinite(time):
        raise ValueError('Motion has no valid ordered sample clock')
    if loop and len(frames) > 1:
        time = timestamps[0] + (time - timestamps[0]) % (timestamps[-1] - timestamps[0])
    time = float(np.clip(time, timestamps[0], timestamps[-1])); upper = int(np.searchsorted(timestamps, time, side='right'))
    if upper == 0 or upper >= len(frames):
        return copy.deepcopy(frames[0 if upper == 0 else -1])
    a, b = frames[upper - 1], frames[upper]; t = (time - a['time']) / (b['time'] - a['time']); pose = {}
    for joint in rig['joints']:
        qa, ta = _delta_pose(a.get('pose', {}).get(joint['id'])); qb, tb = _delta_pose(b.get('pose', {}).get(joint['id']))
        rotation = Slerp([0, 1], Rotation.from_quat([qa.as_quat(), qb.as_quat()]))([t])[0]
        pose[joint['id']] = {'rotation': rotation.as_quat().tolist(), 'translation': (ta * (1 - t) + tb * t).tolist()}
    return {'time': time, 'pose': pose, 'root_translation': (np.asarray(a.get('root_translation', [0, 0, 0])) * (1 - t) + np.asarray(b.get('root_translation', [0, 0, 0])) * t).tolist()}


def _ground_height(point, support):
    if 'plane' in support:
        normal = _vector(support['plane']['normal'], 'support plane normal'); offset = float(support['plane']['offset'])
        if not math.isfinite(offset) or abs(normal[2]) < .000001:
            raise ValueError('Support plane must have a finite nonvertical height function')
        return float(-(np.dot(normal[:2], np.asarray(point)[:2]) + offset) / normal[2])
    if 'plane_z' in support:
        z = float(support['plane_z'])
        if not math.isfinite(z):
            raise ValueError('Support plane must have finite height')
        return z
    checked = validate_mesh_arrays(support['vertices'], support['faces']); tri = checked['vertices'][checked['faces']].astype(float)
    q = np.asarray(point)[:2]; a, b, c = tri[:, 0, :2], tri[:, 1, :2], tri[:, 2, :2]
    d0, d1 = b - a, c - a; determinant = d0[:, 0] * d1[:, 1] - d0[:, 1] * d1[:, 0]
    valid = np.abs(determinant) > 1e-12; safe = np.where(valid, determinant, 1)
    diff = q - a; u = (diff[:, 0] * d1[:, 1] - diff[:, 1] * d1[:, 0]) / safe; w = (d0[:, 0] * diff[:, 1] - d0[:, 1] * diff[:, 0]) / safe
    valid &= (u >= -1e-7) & (w >= -1e-7) & (u + w <= 1 + 1e-7)
    if not np.any(valid):
        raise ValueError('No support surface under the requested foot position')
    heights = tri[:, 0, 2] * (1 - u - w) + tri[:, 1, 2] * u + tri[:, 2, 2] * w
    return float(np.max(heights[valid]))


def generate_gait(rig, path, *, foot_joints=None, support=None, stride_m=.6,
                  lift_m=.08, stance_fraction=.6, tolerance_m=.005,
                  root_path_kind='kinematic_path'):
    """Generate contact-latched gait from actual path displacement and support."""
    validate_rig(rig)
    if support is None:
        raise ValueError('Gait requires actual support triangles or an explicitly declared plane_z')
    if stride_m <= 0 or lift_m < 0 or not .1 < stance_fraction < .95:
        raise ValueError('Gait stride, lift and stance fraction are outside their declared domain')
    foot_joints = list(foot_joints or [j['id'] for j in rig['joints'] if j.get('role') in {'left_ankle', 'right_ankle'}])
    lookup = {j['id']: j for j in rig['joints']}
    if not foot_joints or any(j not in lookup for j in foot_joints):
        raise ValueError('Gait foot joints are missing')
    times = np.asarray([p['time'] for p in path], dtype=float); translations = np.asarray([p.get('translation', p.get('position')) for p in path], dtype=float)
    if not len(path) or translations.shape != (len(path), 3) or not np.isfinite(translations).all() or not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
        raise ValueError('Gait path requires ordered times and finite root translation samples')
    transforms = []; inverses = []; supports = []; root = np.asarray(lookup[rig['root_id']]['rest_position']); relative_roots = []
    for item, translation in zip(path, translations):
        transform = np.asarray(item.get('support_transform', np.eye(4)), dtype=float)
        if transform.shape != (4, 4) or not np.isfinite(transform).all() or not np.allclose(transform[3], [0, 0, 0, 1]) or not np.allclose(transform[:3, :3].T @ transform[:3, :3], np.eye(3), atol=.000001) or np.linalg.det(transform[:3, :3]) < .999999:
            raise ValueError('Gait support transforms must be proper rigid world-from-local matrices')
        inverse = np.linalg.inv(transform); transforms.append(transform); inverses.append(inverse)
        relative_roots.append((inverse @ np.r_[root + translation, 1])[:3])
        if 'plane_z' in support or 'plane' in support:
            local_normal = np.array([0., 0, 1]) if 'plane_z' in support else np.asarray(support['plane']['normal'])
            local_offset = -float(support['plane_z']) if 'plane_z' in support else float(support['plane']['offset'])
            normal = transform[:3, :3] @ local_normal; world_offset = local_offset - np.dot(normal, transform[:3, 3])
            supports.append({'plane': {'normal': normal.tolist(), 'offset': world_offset}})
        else:
            vertices = np.asarray(support['vertices']) @ transform[:3, :3].T + transform[:3, 3]
            supports.append({'vertices': vertices.tolist(), 'faces': support['faces']})
    relative_roots = np.asarray(relative_roots)
    distance = np.concatenate(([0.0], np.cumsum(np.linalg.norm(np.diff(relative_roots[:, :2], axis=0), axis=1))))
    stance = {}; prior_pose = {}; frames = []; contact_checks = []
    for index, (time, translation) in enumerate(zip(times, translations)):
        transform, inverse, current_support = transforms[index], inverses[index], supports[index]
        velocity = relative_roots[min(index + 1, len(path) - 1)] - relative_roots[max(index - 1, 0)]; velocity[2] = 0
        forward_local = velocity / np.linalg.norm(velocity) if np.linalg.norm(velocity) else np.array([0, 1, 0]); forward = transform[:3, :3] @ forward_local
        root_rotation = _delta_pose(path[index].get('root_rotation'))[0].as_matrix()
        root_rest = Rotation.from_quat(lookup[rig['root_id']]['rest_local_rotation']).as_matrix()
        prior_pose[rig['root_id']] = {'rotation': Rotation.from_matrix(root_rest.T @ root_rotation @ root_rest).as_quat().tolist()}
        targets = []; foot_states = {}
        for number, jid in enumerate(foot_joints):
            total = distance[index] / stride_m + number / len(foot_joints); cycle = math.floor(total); phase = total - cycle
            rest = np.asarray(lookup[jid]['rest_position']); offset_z = max(0.0, rest[2] - _ground_height(rest, supports[0]))
            nominal = root + translation + root_rotation @ (rest - root)
            if jid not in stance:
                planted = nominal.copy(); planted[2] = _ground_height(planted, current_support) + offset_z
                stance[jid] = {'local_point': (inverse @ np.r_[planted, 1])[:3], 'cycle': cycle}
            if phase < stance_fraction:
                if stance[jid]['cycle'] != cycle:
                    planted = nominal + forward * stride_m * .15; planted[2] = _ground_height(planted, current_support) + offset_z
                    stance[jid] = {'local_point': (inverse @ np.r_[planted, 1])[:3], 'cycle': cycle}
                target = (transform @ np.r_[stance[jid]['local_point'], 1])[:3]; mode = 'stance'
            else:
                amount = (phase - stance_fraction) / (1 - stance_fraction); blend = amount * amount * (3 - 2 * amount)
                destination = nominal + forward * stride_m * .15; destination[2] = _ground_height(destination, current_support) + offset_z
                planted = (transform @ np.r_[stance[jid]['local_point'], 1])[:3]
                target = planted * (1 - blend) + destination * blend; target[2] += lift_m * math.sin(math.pi * amount); mode = 'swing'
            targets.append({'joint_id': jid, 'position': target.tolist()}); foot_states[jid] = {'phase': phase, 'cycle': cycle, 'mode': mode, 'target': target.tolist(),
                'support_local_target': (inverse @ np.r_[target, 1])[:3].tolist(), 'support_height_m': _ground_height(target, current_support)}
        # The proxy/root path is retained. A small explicit pelvis articulation
        # lowers the leg base enough for a planted two-bone leg to remain within
        # reach, rather than fabricating forward movement when the root is blocked.
        fk = forward_kinematics(rig, prior_pose, root_translation=translation); drop = 0.
        for target in targets:
            ankle = lookup[target['joint_id']]; knee = lookup.get(ankle.get('parent')); hip = lookup.get(knee.get('parent')) if knee else None
            if knee is None or hip is None or hip['id'] == rig['root_id']:
                continue
            leg_length = np.linalg.norm(ankle['rest_local_translation']) + np.linalg.norm(knee['rest_local_translation'])
            hip_position = np.asarray(fk['positions'][hip['id']]); goal = np.asarray(target['position']); horizontal = np.linalg.norm((hip_position - goal)[:2])
            vertical_reach = math.sqrt(max(0., leg_length * leg_length - horizontal * horizontal))
            drop = max(drop, float(hip_position[2] - goal[2] - vertical_reach))
        drop = max(0., min(drop + (.001 if drop > .00001 else 0), .12))
        if drop:
            prior_pose[rig['root_id']]['translation'] = [0, 0, -drop]
        solved = inverse_kinematics(rig, targets, initial_pose=prior_pose, root_translation=translation,
                                     tolerance_m=tolerance_m, max_evaluations=120, movable_joints=[jid for jid in lookup if jid != rig['root_id']])
        prior_pose = solved['pose']; frames.append({'time': float(time), 'pose': prior_pose, 'root_translation': translation.tolist(),
            'support_transform': transform.tolist(), 'pelvis_articulation_drop_m': drop, 'feet': foot_states})
        contact_checks.append({'time': float(time), 'status': solved['status'], 'targets': solved['targets']})
    return {'schema': 'imaginery.motion.v1', 'frames': frames, 'target_rig_identity': rig['identity'], 'clock': 'seconds',
            'status': 'generated' if all(c['status'] == 'solved' for c in contact_checks) else 'contact_unresolved', 'contact_checks': contact_checks,
            'root_path_kind': root_path_kind, 'phase_basis': 'accumulated supplied root displacement in support-local coordinates; support transport subtracted; no phase advance while locally stopped',
            'state': {'distance_m': float(distance[-1]), 'support_transform': transforms[-1].tolist(),
                'stance': {jid: {'local_point': item['local_point'].tolist(), 'cycle': item['cycle']} for jid, item in stance.items()}},
            'support_identity': _hash(support), 'stride_m': stride_m, 'lift_m': lift_m}


def generate_actor(*, body_plan='chain', height_m=1.8, radius_m=.15, joint_count=6, proportions=None):
    """Build editable geometry from a generic body-plan parameter set."""
    import trimesh
    if not math.isfinite(height_m) or height_m <= 0 or not math.isfinite(radius_m) or radius_m <= 0:
        raise ValueError('Generated actor dimensions must be positive')
    if body_plan == 'chain':
        mesh = trimesh.creation.capsule(height=max(height_m - 2 * radius_m, height_m * .1), radius=radius_m, count=[16, 16])
        mesh.vertices[:, 2] -= mesh.bounds[0, 2]
    elif body_plan == 'humanoid':
        p = proportions or {}; h = height_m; shoulder = h * float(p.get('shoulder_ratio', .20)); hip = h * float(p.get('hip_ratio', .09)); arm = h * float(p.get('arm_ratio', .25))
        if not .08 * h <= shoulder <= .35 * h or not .02 * h <= hip <= .18 * h or not .1 * h <= arm <= .5 * h:
            raise ValueError('Humanoid proportions exceed this body-plan domain')
        parts = []
        def ellipsoid(center, scale):
            piece = trimesh.creation.icosphere(subdivisions=2); piece.vertices *= scale; piece.vertices += center; parts.append(piece)
        def limb(a, b, radius):
            delta = np.asarray(b) - a; piece = trimesh.creation.cylinder(radius=radius, height=float(np.linalg.norm(delta)), sections=16)
            transform = trimesh.geometry.align_vectors([0, 0, 1], delta); transform[:3, 3] = (np.asarray(a) + b) / 2; piece.apply_transform(transform); parts.append(piece)
        ellipsoid([0, 0, .64 * h], [shoulder * .65, h * .11, h * .18]); ellipsoid([0, 0, .49 * h], [hip * 1.25, h * .10, h * .08]); ellipsoid([0, 0, .92 * h], [h * .065, h * .065, h * .08])
        limb([0, 0, .77 * h], [0, 0, .87 * h], h * .04)
        for sign in (-1, 1):
            limb([sign * shoulder * .65, 0, .76 * h], [sign * (shoulder + arm), 0, .76 * h], h * .035)
            limb([sign * hip, 0, .48 * h], [sign * hip, 0, .03 * h], h * .055)
        mesh = trimesh.util.concatenate(parts)
    else:
        raise ValueError('Generated actor body_plan must be chain or humanoid')
    rig = autorig(mesh.vertices, mesh.faces, body_plan=body_plan, joint_count=joint_count)
    skin = skin_weights(mesh.vertices, mesh.faces, rig)
    return {'vertices': mesh.vertices.tolist(), 'faces': mesh.faces.tolist(), 'normals': mesh.vertex_normals.tolist(), 'rig': rig, 'skin': skin,
            'parameters': {'body_plan': body_plan, 'height_m': height_m, 'radius_m': radius_m, 'joint_count': joint_count, 'proportions': proportions or {}}}


def _export_vertex_indices(builder, actor, primitive):
    """Resolve delivered vertices to the unchanged native rest owner.

    An explicit material seam mapping must reconstruct the original part's
    triangle corners. The legacy contiguous representation stays unchanged.
    """
    rest = actor['rest_mesh']; count = len(rest['vertices'])
    local_count = builder.doc['accessors'][primitive['attributes']['POSITION']]['count']
    extras = primitive.get('extras', {})
    start = extras.get('imaginery_actor_vertex_start', 0)
    mapped = extras.get('imaginery_actor_vertex_indices')
    if mapped is None:
        if (type(start) is not int or start < 0 or start + local_count > count or
                local_count != count and 'imaginery_actor_vertex_start' not in extras):
            raise ValueError('Actor export changed vertex correspondence; skin must be rebound before export')
        return np.arange(start, start + local_count, dtype=np.int64)
    if (not isinstance(mapped, list) or len(mapped) != local_count or
            any(type(index) is not int for index in mapped)):
        raise ValueError('Actor material coordinates require one original index per delivered vertex')
    parts = [part for part in rest.get('parts', []) if part['id'] == extras.get('source_part_id')]
    if len(parts) != 1 or type(start) is not int or start != parts[0]['vertex_start']:
        raise ValueError('Actor material coordinate mapping lost its original part range')
    part = parts[0]; indices = np.asarray(mapped, dtype=np.int64)
    if np.any(indices < start) or np.any(indices >= start + part['vertex_count']):
        raise ValueError('Actor material coordinate mapping exceeds its original part ownership')
    from .assets import _accessor
    delivered_faces = _accessor(builder.doc, [bytes(builder.binary)], primitive['indices']).reshape(-1)
    if (delivered_faces.dtype.kind not in 'ui' or np.any(delivered_faces < 0) or
            np.any(delivered_faces >= local_count)):
        raise ValueError('Actor material coordinate mapping has invalid delivered triangle indices')
    first, end = part['face_start'], part['face_start'] + part['face_count']
    original_corners = np.asarray(rest['faces'], dtype=np.int64)[first:end].reshape(-1)
    if not np.array_equal(indices[delivered_faces], original_corners):
        raise ValueError('Actor material coordinate mapping changed original triangle-corner correspondence')
    return indices


def export_binding(builder, actor, mesh_node_index, conversion_matrix, *, project_dir=None):
    """Attach native authored skin, proper rest frames and clips to normal GLB."""
    rig, skin, rest = actor['rig'], actor['skin'], actor['rest_mesh']; validate_rig(rig)
    # Verify binding before writing any glTF relationships.
    deform_mesh(rest['vertices'], rest['faces'], rig, skin)
    if actor.get('oral_region'):
        if project_dir is None:
            raise ValueError('Oral actor export requires its dependency root')
        from .oral_region import validate_oral_binding
        validate_oral_binding(actor, project_dir)
    conversion = np.asarray(conversion_matrix, dtype=float)
    if conversion.shape != (4, 4) or not np.isfinite(conversion).all() or abs(np.linalg.det(conversion[:3, :3]) - 1) > 1e-6:
        raise ValueError('Actor export requires a proper unit coordinate conversion')
    inverse_conversion = np.linalg.inv(conversion); node = builder.doc['nodes'][mesh_node_index]
    primitives = builder.doc['meshes'][node['mesh']]['primitives']; count = len(rest['vertices'])
    if len(rig['joints']) > 65535:
        raise ValueError('Actor joint count exceeds the unsigned-short glTF binding')
    for primitive in primitives:
        original_indices = _export_vertex_indices(builder, actor, primitive)
        if 'imaginery_actor_vertex_indices' in primitive.get('extras', {}):
            from .assets import _accessor
            positions = _accessor(builder.doc, [bytes(builder.binary)], primitive['attributes']['POSITION'])
            expected = np.asarray(rest['vertices'], dtype=np.float32)[original_indices] @ conversion[:3, :3].T + conversion[:3, 3]
            if not np.array_equal(positions, np.asarray(expected, dtype=np.float32)):
                raise ValueError('Actor material coordinate mapping changed source rest positions')
        indices = builder.accessor(np.asarray(skin['joint_indices'])[original_indices], 'VEC4', component=5123, target=34962)
        weights = builder.accessor(np.asarray(skin['weights'])[original_indices], 'VEC4', target=34962)
        primitive['attributes']['JOINTS_0'] = indices; primitive['attributes']['WEIGHTS_0'] = weights
    def local_transform(joint, pose, root_translation):
        delta, translation = _delta_pose((pose or {}).get(joint['id']))
        local = np.eye(4); local[:3, :3] = Rotation.from_quat(joint['rest_local_rotation']).as_matrix() @ delta.as_matrix()
        local[:3, 3] = np.asarray(joint['rest_local_translation']) + translation
        if joint.get('parent') is None:
            local[:3, 3] += np.asarray(root_translation)
        return conversion @ local @ inverse_conversion
    joint_nodes = {}
    for joint in rig['joints']:
        local = local_transform(joint, actor.get('pose'), actor.get('root_translation', [0, 0, 0]))
        item = {'name': joint['id'], 'translation': local[:3, 3].tolist(), 'rotation': Rotation.from_matrix(local[:3, :3]).as_quat().tolist(),
                'extras': {'imaginery_joint_id': joint['id'], 'role': joint.get('role'), 'limits_deg': joint['limits_deg']}}
        joint_nodes[joint['id']] = len(builder.doc['nodes']); builder.doc['nodes'].append(item)
        parent_index = joint_nodes[joint['parent']] if joint.get('parent') else mesh_node_index
        builder.doc['nodes'][parent_index].setdefault('children', []).append(joint_nodes[joint['id']])
    inverse_binds = np.array([(conversion @ np.asarray(joint['inverse_bind_matrix']) @ inverse_conversion).T.reshape(16) for joint in rig['joints']])
    skin_index = len(builder.doc.setdefault('skins', [])); builder.doc['skins'].append({'name': actor['entity_id'] + '_skin',
        'joints': [joint_nodes[j['id']] for j in rig['joints']], 'skeleton': joint_nodes[rig['root_id']],
        'inverseBindMatrices': builder.accessor(inverse_binds, 'MAT4'),
        'extras': {'imaginery_rig': copy.deepcopy(rig), 'imaginery_skin_binding': {k: v for k, v in skin.items() if k not in ('weights', 'joint_indices')}}})
    node['skin'] = skin_index; animations = []
    for motion_id, clip in actor.get('motions', {}).items():
        frames = clip.get('frames', [])
        if not frames:
            continue
        if clip.get('target_rig_identity', rig['identity']) != rig['identity']:
            raise ValueError('Actor motion is stale for export')
        times = np.asarray([frame['time'] for frame in frames], dtype=float)
        if not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
            raise ValueError('Actor animation requires a strictly increasing seconds clock')
        animation = {'name': actor['entity_id'] + ':' + motion_id, 'samplers': [], 'channels': [],
                     'extras': {'imaginery_motion_id': motion_id, 'rig_identity': rig['identity'], 'clock': 'seconds'}}
        time_accessor = builder.accessor(times, 'SCALAR', bounds=True)
        for joint in rig['joints']:
            local_samples = [local_transform(joint, frame.get('pose'), frame.get('root_translation', [0, 0, 0])) for frame in frames]
            rotation_samples = np.array([Rotation.from_matrix(m[:3, :3]).as_quat() for m in local_samples])
            # Keep adjacent quaternion signs on the same hemisphere.
            for i in range(1, len(rotation_samples)):
                if np.dot(rotation_samples[i - 1], rotation_samples[i]) < 0:
                    rotation_samples[i] *= -1
            translation_samples = np.array([m[:3, 3] for m in local_samples])
            for path, values, kind in (('rotation', rotation_samples, 'VEC4'), ('translation', translation_samples, 'VEC3')):
                sampler = len(animation['samplers']); animation['samplers'].append({'input': time_accessor, 'output': builder.accessor(values, kind), 'interpolation': 'LINEAR'})
                animation['channels'].append({'sampler': sampler, 'target': {'node': joint_nodes[joint['id']], 'path': path}})
        builder.doc.setdefault('animations', []).append(animation); animations.append(animation['name'])
    result = {'entity_id': actor['entity_id'], 'skin_index': skin_index, 'joints': len(joint_nodes), 'joint_nodes': joint_nodes,
              'vertex_count': count, 'animations': animations, 'rig_identity': rig['identity'], 'binding_preserved': True}
    if actor.get('facial_composition'):
        if project_dir is None:
            raise ValueError('Composed actor export requires its project directory')
        from .face_body_composition import export_actor_face_binding
        result['facial_composition'] = export_actor_face_binding(builder, actor, mesh_node_index, conversion_matrix, project_dir)
    return result


def _rest_from_entity(snapshot, project_dir, entity_id):
    from .meshes import active_geometry_parts, primitive_mesh_arrays
    from .assets import _read_mesh_source
    from pathlib import Path
    entity = next((e for e in snapshot['entities'] if e['id'] == entity_id), None)
    if entity is None:
        raise ValueError('Actor source entity does not exist')
    vertices, faces, normals, uv, parts = [], [], [], [], []; vertex_offset = face_offset = 0; has_uv = True
    for part in active_geometry_parts(entity):
        v, f, n, tex = _read_mesh_source(Path(project_dir) / part['path']) if part.get('path') else primitive_mesh_arrays(entity['kind'], entity.get('params', {}))
        if n is None:
            from .geometry_v050 import _normals
            n = _normals(np.asarray(v), np.asarray(f))
        parts.append({'id': part.get('id', entity_id), 'material': part.get('material', entity.get('material', 'default')),
                      'vertex_start': vertex_offset, 'vertex_count': len(v), 'face_start': face_offset, 'face_count': len(f)})
        vertices.extend(v); faces.extend(np.asarray(f) + vertex_offset); normals.extend(n)
        if tex is None:
            has_uv = False; uv.extend(np.zeros((len(v), 2)))
        else:
            uv.extend(tex)
        vertex_offset += len(v); face_offset += len(f)
    return {'vertices': np.asarray(vertices).tolist(), 'faces': np.asarray(faces, dtype=int).tolist(), 'normals': np.asarray(normals).tolist(),
            'uv': np.asarray(uv).tolist() if has_uv else None, 'parts': parts}


def prepare_actor_geometry(snapshot, project_dir):
    """Evaluate native actor state into derived meshes while retaining rest input."""
    from pathlib import Path
    from .geometry_v050 import _write_compiled, _normals
    from .geometry import read_mesh_arrays
    from .store import atomic_json
    project = Path(project_dir); entities = {e['id']: e for e in snapshot.get('entities', [])}; reports = []
    for actor_id, actor in snapshot.get('actors', {}).items():
        eid = actor['entity_id']; entity = entities.get(eid)
        if entity is None:
            raise ValueError('Actor binding lost its source entity')
        original_rest = actor['rest_mesh']; rest = original_rest; current = _rest_from_entity(snapshot, project, eid)
        if mesh_identity(current['vertices'], current['faces']) != actor['skin']['mesh_identity']:
            raise ValueError('Actor geometry changed; compute a new skin binding for the edited rest mesh')
        if actor.get('oral_region'):
            from .oral_region import validate_oral_binding
            if current != original_rest:
                raise ValueError('Oral actor current rest parts or material assignments changed; explicitly rebind')
            validate_oral_binding(actor, project)
        if actor.get('ocular_region'):
            from .ocular_region import validate_ocular_binding
            if current != original_rest:
                raise ValueError('Ocular actor current rest parts changed; explicitly rebind')
            validate_ocular_binding(actor, project)
        surface = None
        if actor.get('surface_binding'):
            from .actor_surface import validate_binding
            surface = validate_binding(snapshot, project, eid)
        composition = None
        if actor.get('facial_composition'):
            from .face_body_composition import compose_actor_rest
            rest, composition = compose_actor_rest(actor, snapshot, project)
        effective = composition.get('body_sample', {}) if composition else {}
        pose = effective.get('pose', actor.get('pose'))
        root_translation = effective.get('root_translation', actor.get('root_translation', [0, 0, 0]))
        from .gpu_actor_adapter import deformation_options
        options = deformation_options(actor.get('deformation'))
        morph_offsets = (np.asarray(rest['vertices'], dtype=float) - np.asarray(original_rest['vertices'], dtype=float)
                         if composition else None)
        implementation = {'adapter': hashlib.sha256((Path(__file__).parent/'gpu_actor_adapter.py').read_bytes()).hexdigest()}
        if surface:
            if options['backend'] != 'cpu':
                raise ValueError('Native actor surfaces require the measured CPU deformation path')
            implementation['surface_adapter'] = hashlib.sha256((Path(__file__).parent/'actor_surface.py').read_bytes()).hexdigest()
        if options['backend'] != 'cpu':
            import os
            from .gpu_deform import _worker
            package = Path(os.environ.get('IMAGINERY_ROOT', Path(__file__).resolve().parents[2]))
            _, implementation['native_build'] = _worker(package)
            implementation['host'] = hashlib.sha256((Path(__file__).parent/'gpu_deform.py').read_bytes()).hexdigest()
        geometry_input = {key: actor.get(key) for key in ('rest_mesh', 'rig', 'skin', 'pose', 'root_translation')}
        geometry_input.update(deformation=options, implementation=implementation, composition=composition,
                              effective_pose=pose, effective_root_translation=root_translation)
        if surface:
            geometry_input['surface_binding'] = surface['binding']['identity']
        identity = hashlib.sha256(json.dumps(geometry_input, sort_keys=True, allow_nan=False).encode() + Path(__file__).read_bytes()).hexdigest()
        directory = project / 'geometry' / ('actor-' + identity[:24]); cache = directory / 'manifest.json'; manifest = None
        if cache.is_file():
            try:
                candidate = json.loads(cache.read_text())
                if candidate.get('actor_identity') != identity:
                    raise ValueError('Actor cache identity mismatch')
                for name, digest in candidate['artifact_hashes'].items():
                    if hashlib.sha256((directory / name).read_bytes()).hexdigest() != digest:
                        raise ValueError('Actor cache bytes changed')
                read_mesh_arrays(candidate, directory); manifest = candidate
            except (OSError, ValueError, KeyError):
                manifest = None
        cached = manifest is not None
        if manifest is None:
            deformed = deform_mesh(original_rest['vertices'], original_rest['faces'], actor['rig'], actor['skin'], pose,
                normals=rest.get('normals'), root_translation=root_translation, morph_offsets=morph_offsets,
                uv=rest.get('uv'), backend=options['backend'], normal_policy=options['normal_policy'], output_dir=directory/'native')
            groups = [{'part': 'body', 'material': entity.get('material', 'default')} for _ in rest['faces']]
            for part in rest.get('parts', []):
                for face in range(part['face_start'], part['face_start'] + part['face_count']):
                    groups[face] = {'part': part['id'], 'material': part['material']}
            vertices = np.asarray(deformed['vertices']); faces = np.asarray(deformed['faces'], dtype=int)
            normals = np.asarray(deformed['normals']) if deformed['normals'] is not None else _normals(vertices, faces)
            material_uv = surface['material_uv'] if surface else None if rest.get('uv') is None else np.asarray(rest['uv'])
            result = {'vertices': vertices, 'faces': faces, 'normals': normals, 'uv': material_uv,
                'face_groups': groups, 'report': {'operations': [{'operation': 'actor_pose', 'actor_id': actor_id, 'rig_identity': actor['rig']['identity'], 'method': deformed['method']}]}}
            manifest = _write_compiled({'schema_version': 1, 'source_entity_id': eid, 'source_kind': entity['kind'], 'source': {'material': entity.get('material', 'default')}, 'features': {}}, directory, result)
            paths = {manifest[k] for k in ('path', 'binary_path', 'glb_path')} | {p['path'] for p in manifest['parts']}
            manifest['artifact_hashes'] = {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in sorted(paths)}
            manifest['artifact_sha256'] = manifest['artifact_hashes']['mesh.ply']; manifest['actor_identity'] = identity
            manifest['deformation'] = deformed.get('deformation')
            if composition:
                manifest['facial_composition'] = composition
            atomic_json(cache, manifest)
        for key in ('path', 'binary_path', 'glb_path', 'manifest_path'):
            manifest[key] = (directory / manifest[key]).relative_to(project).as_posix()
        for part in manifest['parts']:
            part['path'] = (directory / part['path']).relative_to(project).as_posix()
        entity['geometry'] = manifest; entity['kind'] = 'mesh'
        reports.append({'actor_id': actor_id, 'entity_id': eid, 'identity': identity, 'cache_hit': cached,
                        'deformed_vertices': len(rest['vertices']), 'deformation': manifest.get('deformation'),
                        'facial_composition': composition})
    snapshot['actor_geometry_results'] = reports
    return reports


def dispatch_actor(service, name, args):
    """Persist actor authoring through exact-revision source transactions."""
    from .snapshot import prepare_snapshot
    from .geometry_v050 import _entity_arrays
    source = service.store.snapshot(); revision = source['revision']
    if args.get('expected_revision', revision) != revision:
        from .store import RevisionConflict
        raise RevisionConflict('Actor operation has a stale source revision')
    actors = source.setdefault('actors', {}); actor_id = args.get('actor_id', args.get('entity_id', 'actor'))
    if name == 'actor.rig':
        entity_id = args.get('entity_id')
        if entity_id:
            base = copy.deepcopy(source)
            base['actors'] = {key: value for key, value in actors.items() if value['entity_id'] != entity_id}
            from .meshes import active_geometry_parts
            entity = next(e for e in base['entities'] if e['id'] == entity_id)
            if any(part.get('surface_domain') for part in active_geometry_parts(entity)):
                from .actor_surface import rest_for_rig
                rest = rest_for_rig(base, service.store.project_dir, entity_id)
            else:
                snapshot = prepare_snapshot(base, service.store.project_dir)
                rest = _rest_from_entity(snapshot, service.store.project_dir, entity_id)
            v, f = rest['vertices'], rest['faces']
            rig = autorig(v, f, body_plan=args.get('body_plan', 'chain'), joint_count=args.get('joint_count', 6),
                          up_axis=args.get('up_axis', [0, 0, 1]), forward_axis=args.get('forward_axis', [0, -1, 0]), limits=args.get('limits'))
            skin = skin_weights(v, f, rig, method=args.get('skin_method', 'diffusion'))
        else:
            generated = generate_actor(**{k: args[k] for k in ('body_plan', 'height_m', 'radius_m', 'joint_count', 'proportions') if k in args})
            rig, skin = generated['rig'], generated['skin']; rest = {k: generated[k] for k in ('vertices', 'faces', 'normals')}
            entity_id = args.get('id', actor_id)
            if any(e['id'] == entity_id for e in source['entities']):
                raise ValueError('Generated actor entity ID already exists')
            source['entities'].append({'id': entity_id, 'name': actor_id, 'kind': 'mesh', 'material': args.get('material', 'default'),
                'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'visible': True, 'params': {'source_mesh': copy.deepcopy(rest)}, 'geometry': {}})
        actor = {'schema': 'imaginery.actor.v1', 'entity_id': entity_id, 'rig': rig, 'skin': skin, 'rest_mesh': rest, 'pose': {}, 'root_translation': [0, 0, 0], 'motions': {}}
        actors[actor_id] = actor; result = {'actor_id': actor_id, 'entity_id': entity_id, 'rig': rig, 'skin_summary': {k: value for k, value in skin.items() if k not in ('weights', 'joint_indices')}}
        from .meshes import active_geometry_parts
        entity = next(e for e in source['entities'] if e['id'] == entity_id)
        if any(part.get('surface_domain') for part in active_geometry_parts(entity)):
            from .actor_surface import attach_binding
            result['surface_binding'] = attach_binding(source, service.store.project_dir, actor_id)
    else:
        actor = actors.get(actor_id)
        if actor is None:
            raise ValueError('Actor has no generated/authored rig')
        rig = actor['rig']; rest = actor['rest_mesh']
        if name == 'actor.bake_normal_correction':
            from .actor_normal_correction import bake
            binding, report = bake(actor, source, service.store.project_dir, args)
            actor['normal_correction'] = binding
            result = {'actor_id': actor_id, 'status': 'baked',
                      'normal_correction': copy.deepcopy(binding), 'measurement': report}
        elif name == 'actor.deformation':
            from .gpu_actor_adapter import deformation_options
            options = deformation_options({key: args[key] for key in ('backend', 'normal_policy') if key in args})
            # Reasserting the active default must not replace an extension's
            # retained absent/default representation with a different record.
            if not actor.get('region_extension') or options != deformation_options(actor.get('deformation')):
                actor['deformation'] = options
            # This transaction configures subsequent snapshot compilation; it
            # does not claim that a device has executed a native kernel.
            result = {'actor_id': actor_id, 'status': 'configured', 'deformation': options,
                      'execution': 'deferred_until_snapshot_compilation'}
        elif name == 'actor.skin':
            if args.get('rebind_current', True):
                base = copy.deepcopy(source)
                base['actors'] = {key: value for key, value in actors.items() if value['entity_id'] != actor['entity_id']}
                if actor.get('surface_binding'):
                    from .actor_surface import rest_for_rig
                    rest = rest_for_rig(base, service.store.project_dir, actor['entity_id'])
                else:
                    snapshot = prepare_snapshot(base, service.store.project_dir)
                    rest = _rest_from_entity(snapshot, service.store.project_dir, actor['entity_id'])
                actor['rest_mesh'] = rest
            actor['skin'] = skin_weights(rest['vertices'], rest['faces'], rig, influences=args.get('influences', 4), method=args.get('method', 'diffusion'), smoothing=args.get('smoothing', 2))
            result = {'actor_id': actor_id, 'skin': actor['skin']}
            if actor.get('surface_binding'):
                from .actor_surface import attach_binding
                result['surface_binding'] = attach_binding(source, service.store.project_dir, actor_id)
        elif name in {'actor.pose', 'actor.ik'}:
            if name == 'actor.ik':
                result = inverse_kinematics(rig, args['targets'], initial_pose=args.get('initial_pose', actor.get('pose')),
                    root_translation=args.get('root_translation', actor.get('root_translation', [0, 0, 0])), tolerance_m=args.get('tolerance_m', .0001),
                    max_evaluations=args.get('max_evaluations', 250), movable_joints=args.get('movable_joints'))
                if result['status'] != 'solved' and not args.get('accept_best', False):
                    return {**result, 'revision': revision, 'committed': False}
                pose, translation = result['pose'], result['root_translation']
            else:
                pose = args.get('pose', {}); translation = args.get('root_translation', actor.get('root_translation', [0, 0, 0])); result = {}
                if args.get('motion_id'):
                    sample = sample_motion(actor['motions'][args['motion_id']], rig, args['time'], loop=args.get('loop', False)); pose, translation = sample['pose'], sample['root_translation']
            deformed = deform_mesh(rest['vertices'], rest['faces'], rig, actor['skin'], pose, normals=rest.get('normals'), root_translation=translation)
            actor['pose'] = pose; actor['root_translation'] = translation
            result = {**result, 'actor_id': actor_id, 'kinematics': deformed['kinematics'], 'deformed_vertices': len(deformed['vertices'])}
        elif name == 'actor.retarget':
            source_actor = actors.get(args.get('source_actor_id')); source_rig = args.get('source_rig', source_actor['rig'] if source_actor else None)
            if source_rig is None:
                raise ValueError('Retarget requires a source rig or source actor')
            result = retarget_motion(source_rig, rig, args['frames'], mapping=args.get('mapping'), root_scale=args.get('root_scale'))
            motion_id = args.get('motion_id', 'retargeted'); actor['motions'][motion_id] = result; result = {**result, 'motion_id': motion_id}
        elif name == 'actor.gait':
            support = copy.deepcopy(args.get('support'))
            if args.get('support_entity_id'):
                snapshot = prepare_snapshot(source, service.store.project_dir); v, f = _entity_arrays(snapshot, service.store.project_dir, args['support_entity_id'], world=True)
                support = {'vertices': v.tolist(), 'faces': f.tolist(), 'entity_id': args['support_entity_id'], 'revision': revision}
            result = generate_gait(rig, args['path'], foot_joints=args.get('foot_joints'), support=support, stride_m=args.get('stride_m', .6),
                lift_m=args.get('lift_m', .08), stance_fraction=args.get('stance_fraction', .6), tolerance_m=args.get('tolerance_m', .005), root_path_kind=args.get('root_path_kind', 'kinematic_path'))
            motion_id = args.get('motion_id', 'gait'); actor['motions'][motion_id] = result; result = {**result, 'motion_id': motion_id}
        elif name == 'actor.motion_from_video':
            from pathlib import Path
            from .actor_observations import motion_from_video
            video = Path(args['video'])
            if not video.is_absolute():
                video = service.store.project_dir / video
            options = {k: args[k] for k in ('package', 'frame_indices', 'frame_count', 'person_index', 'min_visibility',
                'intrinsics', 'body_scale', 'camera_world', 'temporal_seconds', 'support', 'contact_speed_mps', 'contact_height_m', 'tolerance_m') if k in args}
            options['output_directory'] = service.store.project_dir / 'references' / 'body_motion' / hashlib.sha256(video.read_bytes()).hexdigest()[:24]
            result = motion_from_video(rig, video, **options)
            motion_id = args.get('motion_id', 'observed'); actor['motions'][motion_id] = result; result = {**result, 'motion_id': motion_id}
        elif name == 'actor.gait_from_world':
            from .world_motion import gait_from_world
            result = gait_from_world(service, actor_id, args)
            motion_id = args.get('motion_id', 'world_gait'); actor['motions'][motion_id] = result; result = {**result, 'motion_id': motion_id}
        else:
            raise ValueError('Unknown actor operation: ' + name)
    commit = service.store.execute('source.replace', {'source': source, 'script': 'native:' + name}, revision)
    return {**result, 'revision': commit['revision'], 'effects': commit['effects']}
