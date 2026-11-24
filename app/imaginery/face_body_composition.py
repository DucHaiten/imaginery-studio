"""One rest-vertex owner for target facial morphs followed by native skinning."""
from __future__ import annotations

import copy
import hashlib
import math
from pathlib import Path

import numpy as np

from .store import atomic_json, digest


NORMAL_POLICIES = {'geometry', 'target_linear'}
# A normalized direction cannot be recovered reliably from a Float32 vector
# this close to zero. This bound applies to the entire authored linear clock,
# including its interval interiors, and is independent of a specimen.
MIN_TARGET_NORMAL_LENGTH = .000001
NORMAL_SCHEMA = 'imaginery.face-target-normals.v1'
_FACE_ADMISSION_KEY = object()


def _admission_arrays(value):
    """Fingerprint validated in-memory arrays without rerunning producers."""
    if isinstance(value, np.ndarray):
        return {'array_sha256': hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest(),
                'dtype': value.dtype.str, 'shape': list(value.shape), 'object': id(value)}
    if isinstance(value, dict):
        return {'object': id(value), 'values': {key: _admission_arrays(item) for key, item in value.items()}}
    if isinstance(value, (list, tuple)):
        return [_admission_arrays(item) for item in value]
    return value


class _FaceReadAdmission:
    """One synchronous compose call may reuse its exact completed face read."""
    __slots__ = ('actor', 'binding', 'arrays', 'root', 'actor_identity', 'array_identity', 'used')

    def __init__(self, key, actor, binding, arrays, root):
        if key is not _FACE_ADMISSION_KEY:
            raise ValueError('Facial admission can only be issued by the validated face reader')
        self.actor, self.binding, self.arrays = actor, binding, arrays
        self.root = Path(root).resolve()
        self.actor_identity = digest(actor)
        self.array_identity = digest(_admission_arrays(arrays))
        self.used = False


def _consume_face_admission(admission, actor, binding, arrays, root):
    """Reject reused, foreign or changed data; this is not a cross-call cache."""
    if type(admission) is not _FaceReadAdmission or admission.used:
        raise ValueError('Facial admission is absent, invalid or already consumed')
    admission.used = True
    if (admission.actor is not actor or admission.binding is not binding
            or admission.arrays is not arrays or actor.get('facial_composition') is not binding
            or admission.root != Path(root).resolve()
            or admission.actor_identity != digest(actor)
            or admission.array_identity != digest(_admission_arrays(arrays))):
        raise ValueError('Facial admission differs from the current actor, composition or validated arrays')
    # The original face read verified this dependency before exposing arrays.
    # Check its exact bytes again, without reconstructing regional ownership or
    # normal bases, before reusing that one synchronous admission.
    from .reference import _resolve, _sha
    dependency = binding['deformation']
    if _sha(_resolve(dependency['path'], root)) != dependency['sha256']:
        raise ValueError('Facial admission deformation bytes changed')


def normal_policy(value=None):
    policy = 'geometry' if value is None else value
    if not isinstance(policy, str) or policy not in NORMAL_POLICIES:
        raise ValueError('Facial normal_policy must be geometry or target_linear')
    return policy


def _normal_blend_minimum(base, deltas, weights, *, include_lead_in=False):
    """Check every linear normal segment, not only its weight keys."""
    base = np.asarray(base, dtype=np.float64); deltas = np.asarray(deltas, dtype=np.float64)
    weights = np.asarray(weights, dtype=np.float64)
    minimum = float(np.linalg.norm(base, axis=1).min())
    # Export represents a delayed nonzero onset with adjacent Float32 clock
    # keys. Its very short LINEAR transition must also remain nonsingular.
    previous = base if include_lead_in else None
    for weight in weights:
        current = base + np.einsum('k,knj->nj', weight, deltas)
        if not np.isfinite(current).all():
            raise ValueError('Facial target normal blend is nonfinite')
        minimum = min(minimum, float(np.linalg.norm(current, axis=1).min()))
        if previous is not None:
            difference = current - previous
            squared = np.einsum('nj,nj->n', difference, difference)
            fraction = np.zeros(len(base), dtype=np.float64)
            moving = squared > 0
            fraction[moving] = np.clip(-np.einsum('nj,nj->n', previous[moving], difference[moving]) / squared[moving], 0, 1)
            closest = previous + fraction[:, None] * difference
            minimum = min(minimum, float(np.linalg.norm(closest, axis=1).min()))
        previous = current
    if minimum <= MIN_TARGET_NORMAL_LENGTH:
        raise ValueError('Facial target normal blend is singular or below the Float32 direction bound within its linear clock')
    return minimum


def target_normal_basis(actor, arrays):
    """Canonical authored base and locally owned Float32 endpoint deltas.

    An endpoint recalculates normals only on active vertices incident to faces
    touched by that target. Protected and remote vertices retain their authored
    normal direction exactly. These are explicitly interpolated shading normals,
    not recalculated normals of the intermediate morphed geometry.
    """
    from .geometry_v050 import _normals
    rest = np.asarray(arrays['rest'], dtype=np.float64)
    faces = np.asarray(arrays['faces'], dtype=np.int64)
    basis = np.asarray(arrays['basis'], dtype=np.float64)
    active = np.asarray(arrays['active'], dtype=bool)
    authored = actor['rest_mesh'].get('normals')
    raw = _normals(rest, faces) if authored is None else np.asarray(authored, dtype=np.float64)
    length = np.linalg.norm(raw, axis=1)
    if raw.shape != rest.shape or not np.isfinite(raw).all() or np.any(length == 0):
        raise ValueError('Facial target normal base must contain finite nonzero rest directions')
    base = np.asarray(raw / length[:, None], dtype='<f4')
    deltas = np.zeros(basis.shape, dtype='<f4'); support = np.zeros(basis.shape[:2], dtype=bool)
    for index, delta in enumerate(basis):
        moved = np.any(delta != 0, axis=1)
        changed_faces = np.any(moved[faces], axis=1)
        support[index, faces[changed_faces].reshape(-1)] = True
        support[index] &= active
        endpoint = np.asarray(_normals(rest + delta, faces), dtype='<f4')
        owned = support[index]
        deltas[index, owned] = np.asarray(endpoint[owned].astype(np.float64) - base[owned].astype(np.float64), dtype='<f4')
    minimum = _normal_blend_minimum(base, deltas, arrays['weights'],
        include_lead_in=actor.get('facial_composition', {}).get('start_seconds', 0) > 0)
    def array_sha(value):
        return hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest()
    identity = {'schema': NORMAL_SCHEMA, 'policy': 'target_linear',
        'base_sha256': array_sha(base), 'target_deltas_sha256': array_sha(deltas),
        'active_sha256': array_sha(active), 'support_sha256': array_sha(support),
        'vertices': len(base), 'targets': len(deltas), 'component_type': 'Float32',
        'support': 'active vertices incident to faces containing a displaced vertex of that target',
        'minimum_direction_length': MIN_TARGET_NORMAL_LENGTH}
    return {'base': base, 'deltas': deltas, 'support': support, 'identity': identity,
            'minimum_blend_length': minimum}


def _read(actor, root, *, _capture_admission=False):
    from .reference import _resolve, _sha
    from .actors import mesh_identity
    binding = actor['facial_composition']; rest = actor['rest_mesh']
    if binding['entity_id'] != actor['entity_id'] or binding['rig_identity'] != actor['rig']['identity']:
        raise ValueError('Facial composition target or rig identity changed')
    if binding['rest_mesh_identity'] != mesh_identity(rest['vertices'], rest['faces']):
        raise ValueError('Facial composition rest vertex correspondence changed')
    asset = binding['deformation']; path = _resolve(asset['path'], root)
    if _sha(path) != asset['sha256']:
        raise ValueError('Facial composition deformation bytes changed')
    with np.load(path, allow_pickle=False) as data:
        arrays = {k: data[k].copy() for k in ('rest', 'faces', 'basis', 'weights', 'times', 'active')}
    v = np.asarray(rest['vertices']); f = np.asarray(rest['faces'])
    if arrays['rest'].shape != v.shape or not np.allclose(arrays['rest'], v, rtol=0, atol=.0000001) or not np.array_equal(arrays['faces'], f):
        raise ValueError('Facial composition arrays no longer bind the actor rest mesh')
    basis, weights, times, active = (arrays[k] for k in ('basis', 'weights', 'times', 'active'))
    if (basis.ndim != 3 or basis.shape[1:] != v.shape or weights.shape != (len(times), len(basis))
            or times.ndim != 1 or len(times) < 2 or times[0] != 0 or np.any(np.diff(times) <= 0)
            or active.shape != (len(v),) or active.dtype != bool
            or not all(np.isfinite(x).all() for x in (basis, weights, times))
            or np.any(basis[:, ~active] != 0)):
        raise ValueError('Facial composition has invalid clock, dimensions or protected displacement')
    if binding.get('loop') and not np.allclose(weights[0], weights[-1], rtol=0, atol=.0000001):
        raise ValueError('Looping composed facial clips require matching endpoint weights')
    if binding.get('oral_control', {}).get('ocular_binding_id') and not binding.get('ocular_control'):
        raise ValueError('Regional facial composition lost its retained ocular control')
    if binding.get('ocular_control') and actor.get('oral_region'):
        from .oral_region import VISEMES
        if any(name in VISEMES for name in binding['ocular_control'].get('names', [])) and not binding.get('oral_control'):
            raise ValueError('Regional facial composition lost its retained oral control')
    if actor.get('ocular_region'):
        from .ocular_region import validate_ocular_binding, validate_control as validate_ocular_control
        validate_ocular_binding(actor, root)
        if binding.get('ocular_control'):
            validate_ocular_control(actor, root, binding['ocular_control'], arrays)
    elif binding.get('ocular_control'):
        raise ValueError('Facial ocular control lost its retained ocular owner')
    if actor.get('oral_region'):
        from .oral_region import validate_oral_binding, validate_control
        validate_oral_binding(actor, root)
        if binding.get('oral_control'):
            validate_control(actor, root, binding['oral_control'], arrays)
    elif binding.get('oral_control'):
        raise ValueError('Facial oral control lost its retained oral owner')
    if binding.get('body_motion_id'):
        from .actors import sample_motion, forward_kinematics
        motion = actor.get('motions', {}).get(binding['body_motion_id'])
        if motion is None: raise ValueError('Composed body motion no longer exists')
        frames = motion.get('frames', [])
        if not frames or frames[0]['time'] != 0:
            raise ValueError('Composed body motion must begin at local time zero')
        first = sample_motion(motion, actor['rig'], 0)
        last = sample_motion(motion, actor['rig'], frames[-1]['time'])
        if binding.get('loop'):
            if frames[-1]['time'] != times[-1]:
                raise ValueError('Looping facial and body motion must share one duration')
            transforms = [forward_kinematics(actor['rig'], frame.get('pose'),
                          root_translation=frame.get('root_translation', [0, 0, 0]))['world_matrices'] for frame in (first, last)]
            if any(not np.allclose(transforms[0][key], transforms[1][key], rtol=0, atol=.0000001) for key in transforms[0]):
                raise ValueError('Looping composed body motion requires matching endpoint transforms')
    policy = normal_policy(binding.get('normal_policy'))
    if policy == 'target_linear':
        from .gpu_actor_adapter import deformation_options
        options = deformation_options(actor.get('deformation'))
        if options['backend'] != 'cpu' or options['normal_policy'] != 'skin':
            raise ValueError('Facial target_linear normals require native CPU deformation with skin normal policy')
        normals = target_normal_basis(actor, arrays)
        if binding.get('normal_basis') != normals['identity']:
            raise ValueError('Facial target normal basis is absent, stale or altered')
        arrays['target_normals'] = normals
    if actor.get('region_extension'):
        # Region ownership remains authoritative when a normal-correction
        # track is absent. Native composition and animated export share this
        # read; pass the admitted arrays so region validation need not reread
        # this facial composition recursively.
        from .actor_region_extension import validate_extension
        validate_extension(actor, root, arrays)
    if _capture_admission:
        return binding, arrays, _FaceReadAdmission(_FACE_ADMISSION_KEY, actor, binding, arrays, root)
    return binding, arrays


def _sample(binding, arrays, time):
    t = float(time) - binding['start_seconds']; times = arrays['times']; weights = arrays['weights']
    if not math.isfinite(t): raise ValueError('Facial composition sample time must be finite')
    if t < times[0]: return np.zeros(weights.shape[1]), t
    if binding.get('loop'):
        t = times[0] + (t - times[0]) % (times[-1] - times[0])
    return np.array([np.interp(t, times, weights[:, i]) for i in range(weights.shape[1])]), t


def compose_actor_rest(actor, snapshot, project_dir):
    if not actor.get('facial_composition'): return actor['rest_mesh'], None
    if sum(a['entity_id'] == actor['entity_id'] for a in snapshot.get('actors', {}).values()) != 1:
        raise ValueError('Composed facial target requires exactly one native actor owner')
    from .actors import sample_motion
    from .geometry_v050 import _normals
    admission = None
    if actor.get('normal_correction'):
        binding, arrays, admission = _read(actor, project_dir, _capture_admission=True)
    else:
        binding, arrays = _read(actor, project_dir)
    record = snapshot.get('face_performances', {}).get(binding['performance_id'])
    if record is None or record.get('owner') != 'native_actor' or any(record.get(k) != v for k, v in binding.items()):
        raise ValueError('Facial composition lost its source performance record')
    time = snapshot.get('timeline', {}).get('time', 0)
    weights, local = _sample(binding, arrays, time)
    delta = np.einsum('k,knj->nj', weights, arrays['basis'])
    rest = copy.deepcopy(actor['rest_mesh']); v = np.asarray(rest['vertices']) + delta
    rest['vertices'] = v.tolist()
    policy = normal_policy(binding.get('normal_policy'))
    if policy == 'target_linear':
        normals = arrays['target_normals']
        # Keep the weighted vector unnormalized until the existing skin path
        # transforms and normalizes it, matching glTF morph-before-skin order.
        blended = normals['base'].astype(np.float64) + np.einsum('k,knj->nj', weights, normals['deltas'].astype(np.float64))
        if np.any(np.linalg.norm(blended, axis=1) <= MIN_TARGET_NORMAL_LENGTH):
            raise ValueError('Sampled facial target normal blend is singular')
        rest['normals'] = blended.tolist()
    else:
        rest['normals'] = _normals(v, np.asarray(rest['faces'])).tolist()
    receipt = {'performance_id': binding['performance_id'], 'owner': 'native_actor',
               'deformation_sha256': binding['deformation']['sha256'],
               'implementation_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               'rest_mesh_identity': binding['rest_mesh_identity'], 'rig_identity': binding['rig_identity'],
               'time_seconds': float(time), 'local_time_seconds': float(local), 'weights': weights.tolist(),
               'max_facial_displacement_m': float(np.linalg.norm(delta, axis=1).max()),
               'protected_facial_displacement_m': float(np.linalg.norm(delta[~arrays['active']], axis=1).max()) if (~arrays['active']).any() else 0.,
               'order': 'target-local facial morph then native actor skin', 'normal_policy': policy}
    if policy == 'target_linear':
        receipt.update(normal_basis=copy.deepcopy(normals['identity']),
            minimum_normal_blend_length=normals['minimum_blend_length'],
            protected_facial_normal_delta_max=0.,
            normal_semantics='interpolated endpoint shading directions, then skin and normalization')
    if binding.get('body_motion_id') and local >= arrays['times'][0]:
        motion_id = binding['body_motion_id']
        if motion_id not in actor['motions']: raise ValueError('Composed body motion no longer exists')
        receipt['body_motion_id'] = motion_id
        receipt['body_sample'] = sample_motion(actor['motions'][motion_id], actor['rig'], local, loop=binding.get('loop', False))
    if binding.get('oral_control'):
        from .oral_region import apply_control
        receipt['body_sample'], angle = apply_control(actor, binding['oral_control'], weights, receipt.get('body_sample'))
        receipt['oral_control'] = {**copy.deepcopy(binding['oral_control']), 'angle_deg': angle,
            'interpolation': 'linear fixed-axis angle; native joint rotation, exported as glTF SLERP'}
    if binding.get('ocular_control'):
        from .ocular_region import apply_control as apply_ocular_control
        receipt['body_sample'], angles = apply_ocular_control(actor, binding['ocular_control'], weights,
                                                             receipt.get('body_sample'))
        receipt['ocular_control'] = {**copy.deepcopy(binding['ocular_control']), 'angles_deg': angles}
    if actor.get('normal_correction'):
        from .actor_normal_correction import _apply_admitted
        rest, correction = _apply_admitted(actor, rest, snapshot, project_dir, binding, arrays, admission)
        receipt['normal_correction'] = correction
        receipt['normal_semantics'] = 'retained facial normal targets plus owned correction, then skin and normalization'
    return rest, receipt


def _attach(source, root, record, args):
    from .actors import mesh_identity, _rest_from_entity
    policy = normal_policy(args.get('normal_policy', record.get('normal_policy')))
    proposal = copy.deepcopy(source); actor_id = args['actor_id']
    actor = proposal.get('actors', {}).get(actor_id)
    if actor is None: raise ValueError('Facial composition requires an authored native actor')
    if sum(a['entity_id'] == actor['entity_id'] for a in proposal['actors'].values()) != 1:
        raise ValueError('Composed facial target requires exactly one native actor owner')
    # Current entity buffers, not just a retained array, must still be the rest.
    current = _rest_from_entity(proposal, root, actor['entity_id'])
    if mesh_identity(current['vertices'], current['faces']) != actor['skin']['mesh_identity']:
        raise ValueError('Current actor source no longer has the retained rest correspondence')
    start = float(args.get('start_seconds', record.get('start_seconds', 0)))
    if not math.isfinite(start) or start < 0: raise ValueError('Composed facial start must be a finite nonnegative time')
    body_motion = args.get('body_motion_id')
    if body_motion is not None and body_motion not in actor.get('motions', {}):
        raise ValueError('Selected composed body motion does not exist')
    for clip in proposal.get('timeline', {}).get('clips', []):
        if clip.get('enabled', True) and actor['entity_id'] in clip.get('entity_ids', []):
            if clip['id'] == record.get('clip_id') and record.get('entity_ids') == [actor['entity_id']]:
                clip['enabled'] = False
            else: raise ValueError('Composed actor already has a different imported deformation owner')
    binding = {'performance_id': record['id'], 'entity_id': actor['entity_id'], 'actor_id': actor_id,
               'deformation': copy.deepcopy(record['deformation']),
               'rest_mesh_identity': mesh_identity(actor['rest_mesh']['vertices'], actor['rest_mesh']['faces']),
               'rig_identity': actor['rig']['identity'], 'start_seconds': start,
               'loop': bool(args.get('loop', record.get('loop', False))), 'body_motion_id': body_motion}
    if record.get('oral_control'):
        binding['oral_control'] = copy.deepcopy(record['oral_control'])
    if record.get('ocular_control'):
        binding['ocular_control'] = copy.deepcopy(record['ocular_control'])
    actor['facial_composition'] = binding
    # Validate the existing rest/rig/clock contract before attaching the new
    # explicitly requested normal representation to this unpublished proposal.
    _, arrays = _read(actor, root)
    if policy == 'target_linear':
        binding.update(normal_policy=policy, normal_basis=target_normal_basis(actor, arrays)['identity'])
        _read(actor, root)
    elif 'normal_policy' in args or 'normal_policy' in record:
        binding['normal_policy'] = policy
    record = copy.deepcopy(record)
    if policy != 'target_linear':
        record.pop('normal_basis', None)
    record = {**record, **binding, 'owner': 'native_actor',
              'entity_id': actor['entity_id'], 'entity_ids': [actor['entity_id']],
              'composition_order': 'target-local facial morph then native actor skin'}
    proposal.setdefault('face_performances', {})[record['id']] = record
    proposal['timeline']['evaluate'] = True
    duration = max(record['duration_seconds'], actor['motions'][body_motion]['frames'][-1]['time'] if body_motion else 0)
    proposal['timeline']['duration'] = max(float(proposal['timeline'].get('duration', 0)), start + duration)
    return proposal, record


def author_actor_face_clip(source, rig, times, basis, weights, names, root, receipt, args):
    from .reference import _asset
    policy = normal_policy(args.get('normal_policy'))
    actor_id = args.get('actor_id')
    matches = [key for key, actor in source.get('actors', {}).items() if actor['entity_id'] == rig['entity_id']]
    if actor_id is None:
        if len(matches) != 1: raise ValueError('Select exactly one native actor owner for the facial target')
        actor_id = matches[0]
    if actor_id not in matches: raise ValueError('Facial target differs from the selected actor entity')
    actor = source['actors'][actor_id]; rest = actor['rest_mesh']
    if (rig['vertices'].shape != np.shape(rest['vertices']) or not np.allclose(rig['vertices'], rest['vertices'], rtol=0, atol=.0000001)
            or not np.array_equal(rig['faces'], rest['faces'])):
        raise ValueError('Facial target and native actor do not share exact rest vertex/triangle correspondence')
    controls = {}
    if rig.get('ocular_region'):
        from .ocular_region import control_binding as ocular_control_binding
        control = ocular_control_binding(actor, root, names, basis)
        if control is not None:
            controls['ocular_control'] = control
    if rig.get('oral_region'):
        from .oral_region import VISEMES, control_binding
        owners = ({name: 'oral' if name in VISEMES else 'ocular' for name in names}
                  if controls.get('ocular_control') else None)
        control = control_binding(actor, root, names, basis, channel_owners=owners)
        if control is not None:
            controls['oral_control'] = control
    if policy == 'target_linear':
        target_normal_basis(actor, {'rest': np.asarray(rest['vertices']), 'faces': np.asarray(rest['faces']),
            'basis': np.asarray(basis), 'weights': np.asarray(weights), 'active': np.asarray(rig['active'])})
    identity = digest({'actor_id': actor_id, 'rig': actor['rig']['identity'], 'rest': rest,
                       'basis': hashlib.sha256(np.ascontiguousarray(basis).tobytes()).hexdigest(),
                       'weights': np.asarray(weights).tolist(), 'times': np.asarray(times).tolist(), 'producer': receipt,
                       'active': np.asarray(rig['active']).tolist(), 'names': list(names),
                       'binding': {k: args.get(k) for k in ('start_seconds', 'loop', 'body_motion_id', 'normal_policy')},
                       **({'regional_controls': controls} if controls.get('ocular_control') else {}),
                       'implementation': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    folder = Path(root) / 'geometry' / 'face_body_composition' / identity[:24]; folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'deformation.npz'
    intended = dict(rest=np.asarray(rest['vertices']), faces=np.asarray(rest['faces']),
                    basis=basis, weights=weights, times=times, active=rig['active'])
    if path.exists():
        with np.load(path, allow_pickle=False) as data:
            if set(data.files) != set(intended) or any(not np.array_equal(data[key], value) for key, value in intended.items()):
                raise ValueError('Content-addressed facial deformation already has different bytes')
    else:
        np.savez_compressed(path, **intended)
    record = {'id': identity[:24], 'entity_id': rig['entity_id'], 'entity_ids': [rig['entity_id']],
              'deformation': _asset(path, root), 'parts': copy.deepcopy(rig['parts']),
              'world_transform': rig['world_transform'].tolist(), 'names': list(names),
              'duration_seconds': float(times[-1] - times[0]), 'morph_targets': len(basis), 'keyframes': len(times),
              'producer': copy.deepcopy(receipt), 'rest_identity_preserved': True,
              'protected_vertices': int((~rig['active']).sum()), 'inferred_anchors': rig['inferred_anchors']}
    record.update(controls)
    proposal, record = _attach(source, root, record, {**args, 'actor_id': actor_id})
    record['evaluation'] = evaluate_composed_performance(proposal, root, {'performance_id': record['id']})
    if record['evaluation']['status'] != 'PASS':
        raise ValueError('Composed facial replay failed: ' + str(record['evaluation']))
    atomic_json(folder / 'receipt.json', record)
    return {'source': proposal, 'result': record}


def bind_existing_performance(source, root, args):
    record = source.get('face_performances', {}).get(args['performance_id'])
    if record is None: raise ValueError('Facial performance does not exist')
    # New identity retains the original performance when transferring ownership.
    record = copy.deepcopy(record)
    record['origin_performance_id'] = args['performance_id']
    record['id'] = digest({'origin': record, 'binding': args})[:24]
    proposal, record = _attach(source, root, record, args)
    record['evaluation'] = evaluate_composed_performance(proposal, root, {'performance_id': record['id']})
    if record['evaluation']['status'] != 'PASS':
        raise ValueError('Composed facial replay failed: ' + str(record['evaluation']))
    return proposal, record


def evaluate_composed_performance(source, root, args=None):
    from .actors import deform_mesh
    from .reference import _target_mesh
    from .snapshot import prepare_snapshot
    from .physics import scene_transforms
    from scipy.spatial import cKDTree
    args = args or {}; records = source.get('face_performances', {})
    key = args.get('performance_id') or next(reversed(records), None)
    if key not in records: return {'status': 'UNKNOWN', 'reason': 'No facial performance is configured'}
    record = records[key]
    try:
        actor = source['actors'][record['actor_id']]
        binding, arrays = _read(actor, root)
        if binding['performance_id'] != key: raise ValueError('Performance is not the active native actor composition')
        sample_times = [float(arrays['times'][0] + f * (arrays['times'][-1] - arrays['times'][0])) for f in args.get('sample_fractions', [.17, .43, .79])]
        if len(arrays['weights']) > 1:
            strength = np.linalg.norm(arrays['weights'][:-1] + arrays['weights'][1:], axis=1)
            i = int(np.argmax(strength)); sample_times.append(float(.63 * arrays['times'][i] + .37 * arrays['times'][i + 1]))
        checks = []; error = protected = motion = 0.; coverage = None
        for local in sorted(set(sample_times)):
            t = local + binding['start_seconds']; staged = copy.deepcopy(source); staged['timeline']['time'] = t
            rest, receipt = compose_actor_rest(actor, staged, root)
            effective = receipt.get('body_sample', {})
            delta = np.asarray(rest['vertices']) - np.asarray(actor['rest_mesh']['vertices'])
            expected = deform_mesh(actor['rest_mesh']['vertices'], actor['rest_mesh']['faces'], actor['rig'], actor['skin'],
                                   effective.get('pose', actor.get('pose')), normals=rest['normals'], morph_offsets=delta,
                                   root_translation=effective.get('root_translation', actor.get('root_translation', [0, 0, 0])))
            matrix = scene_transforms(source)[0][actor['entity_id']]
            vertices = np.asarray(expected['vertices']) @ matrix[:3, :3].T + matrix[:3, 3]
            snapshot = prepare_snapshot(source, root, time=t); actual, faces, _ = _target_mesh(snapshot, root, [actor['entity_id']])
            if len(faces) != len(expected['faces']): raise ValueError('Composed snapshot changed triangle count')
            expected_faces = np.asarray(expected['faces']); referenced = np.unique(expected_faces)
            actual_referenced = np.unique(faces)
            if not len(referenced) or not len(actual_referenced): raise ValueError('Composed snapshot has no rendered surface')
            # Retained source rows can intentionally lose their final triangle
            # during a source-traceable socket cut. Native packets deindex the
            # rendered triangles, so those source-only rows have no consumer
            # vertex to compare. They remain covered by _read and the complete
            # protected-displacement check; no source geometry is discarded.
            source_only = np.setdiff1d(np.arange(len(vertices)), referenced)
            source_only_protected = source_only[~arrays['active'][source_only]]
            surface = vertices[referenced]; actual_surface = actual[actual_referenced]
            distance = max(float(cKDTree(surface).query(actual_surface)[0].max()),
                           float(cKDTree(actual_surface).query(surface)[0].max()))
            centers = vertices[expected_faces].mean(1); actual_centers = actual[faces].mean(1)
            distance = max(distance, float(cKDTree(centers).query(actual_centers)[0].max()), float(cKDTree(actual_centers).query(centers)[0].max()))
            error = max(error, distance); protected = max(protected, receipt['protected_facial_displacement_m']); motion = max(motion, receipt['max_facial_displacement_m'])
            coverage = {'source_vertices': len(vertices), 'source_surface_vertices': len(referenced),
                'source_only_vertices': len(source_only), 'source_only_protected_vertices': len(source_only_protected),
                'source_only_scope': 'retained source identity and complete protected facial displacement; absent from rendered triangle comparison'}
            checks.append({'time_seconds': t, 'roundtrip_max_error_m': distance,
                'protected_facial_displacement_m': receipt['protected_facial_displacement_m'],
                'native_surface_vertices': len(actual_referenced), 'native_source_only_vertices': len(actual) - len(actual_referenced),
                'source_only_facial_displacement_m': float(np.linalg.norm(delta[source_only], axis=1).max()) if len(source_only) else 0.,
                'source_only_protected_facial_displacement_m': float(np.linalg.norm(delta[source_only_protected], axis=1).max()) if len(source_only_protected) else 0.})
        tolerance = float(args.get('max_roundtrip_error_m', .00002))
        if not math.isfinite(tolerance) or tolerance <= 0: raise ValueError('Composition tolerance must be positive and finite')
        return {'status': 'PASS' if error <= tolerance and protected == 0 else 'FAIL', 'sampled_times': checks,
                'max_roundtrip_error_m': error, 'max_protected_displacement_m': protected,
                'max_expression_displacement_m': motion, 'owner': 'native_actor',
                'source_coverage': coverage,
                'scope': 'Native rendered-triangle morph-before-skin replay and all protected source facial deltas; body motion may move protected vertices'}
    except (ValueError, KeyError, OSError) as exc:
        return {'status': 'FAIL', 'reason': str(exc), 'owner': 'native_actor'}


def export_actor_face_binding(builder, actor, mesh_node_index, conversion_matrix, project_dir):
    """Attach the same target-local offsets to the already exported skin."""
    from .assets import _vertex_normals
    if project_dir is None: raise ValueError('Composed actor export needs its dependency root')
    binding, arrays = _read(actor, project_dir)
    if binding.get('loop') and binding['start_seconds'] != 0:
        raise ValueError('Animated composed loop export requires start_seconds=0; a lead-in is not a repeating glTF clip')
    node = builder.doc['nodes'][mesh_node_index]; mesh = builder.doc['meshes'][node['mesh']]
    conversion = np.asarray(conversion_matrix)[:3, :3]
    rest, faces, basis = arrays['rest'], arrays['faces'], arrays['basis']
    policy = normal_policy(binding.get('normal_policy'))
    if policy == 'target_linear':
        original_normals = arrays['target_normals']['base']
        normal_deltas = arrays['target_normals']['deltas']
    else:
        original_normals = np.asarray(actor['rest_mesh'].get('normals')) if actor['rest_mesh'].get('normals') is not None else _vertex_normals(rest, faces)
        normal_deltas = [_vertex_normals(rest + delta, faces) - original_normals for delta in basis]
    correction = correction_arrays = None
    if actor.get('normal_correction'):
        from .actor_normal_correction import read as read_normal_correction
        correction, correction_arrays = read_normal_correction(actor, project_dir)
        if policy != 'target_linear' or binding.get('loop') or binding['start_seconds'] != 0:
            raise ValueError('Normal correction export requires an undelayed nonlooping target_linear clip')
    from .actors import _export_vertex_indices
    for primitive in mesh['primitives']:
        source_indices = _export_vertex_indices(builder, actor, primitive)
        if policy == 'target_linear':
            primitive['attributes']['NORMAL'] = builder.accessor(original_normals[source_indices] @ conversion.T, 'VEC3', target=34962)
        primitive['targets'] = [{'POSITION': builder.accessor(delta[source_indices] @ conversion.T, 'VEC3', target=34962),
                                 'NORMAL': builder.accessor(nd[source_indices] @ conversion.T, 'VEC3', target=34962)} for delta, nd in zip(basis, normal_deltas)]
        if correction_arrays is not None:
            # Retain the original position/normal target values and append a
            # separately owned, standard glTF NORMAL-only correction basis.
            primitive['targets'].extend({'NORMAL': builder.accessor(
                delta[source_indices] @ conversion.T, 'VEC3', target=34962)}
                for delta in correction_arrays['deltas'])
    correction_count = 0 if correction_arrays is None else len(correction_arrays['times'])
    mesh['weights'] = [0.] * (len(basis) + correction_count)
    mesh.setdefault('extras', {})['targetNames'] = ['face_' + str(i) for i in range(len(basis))]
    if correction is not None:
        mesh['extras']['targetNames'].extend('normal_correction_' + str(i) for i in range(correction_count))
        mesh['extras']['imaginery_normal_correction'] = copy.deepcopy(correction)
    times = arrays['times'] + binding['start_seconds']; weights = arrays['weights']
    if times[0] > 0:
        # The existing non-oral path represents an onset by adjacent Float32
        # keys; an arbitrary Float64 discontinuity cannot be exact inside that
        # tiny interval. Oral controls require zero initial weights for delayed
        # starts, so their native and GLB onset remains continuous.
        before = float(np.nextafter(np.float32(times[0]), np.float32(-np.inf)))
        head = [0., before] if before > 0 else [0.]
        times = np.r_[head, times]; weights = np.vstack([np.zeros((len(head), weights.shape[1])), weights])
    animation = None
    if binding.get('body_motion_id'):
        joint_nodes = set(builder.doc['skins'][node['skin']]['joints'])
        candidates = [a for a in builder.doc.get('animations', [])
                      if a.get('extras', {}).get('imaginery_motion_id') == binding['body_motion_id']
                      and a.get('extras', {}).get('rig_identity') == actor['rig']['identity']
                      and {c['target']['node'] for c in a['channels']}.issubset(joint_nodes)]
        if len(candidates) != 1: raise ValueError('Selected composed body clip is unavailable for export')
        animation = candidates[0]
        if binding['start_seconds'] != 0:
            from .assets import _accessor
            for channel in animation['channels']:
                sampler = animation['samplers'][channel['sampler']]
                input_times = _accessor(builder.doc, [bytes(builder.binary)], sampler['input']).ravel()
                values = _accessor(builder.doc, [bytes(builder.binary)], sampler['output'])
                target = channel['target']; initial = builder.doc['nodes'][target['node']][target['path']]
                shifted = input_times + binding['start_seconds']
                sampler['input'] = builder.accessor(np.r_[head, shifted], 'SCALAR', bounds=True)
                sampler['output'] = builder.accessor(np.vstack([np.tile(initial, (len(head), 1)), values]),
                                                     'VEC4' if target['path'] == 'rotation' else 'VEC3')
        builder.doc['animations'].remove(animation); builder.doc['animations'].insert(0, animation)
    if animation is None:
        animation = {'name': actor['entity_id'] + ':facial_composition', 'samplers': [], 'channels': []}
        builder.doc.setdefault('animations', []).insert(0, animation)
    morph_times, morph_weights = times, weights
    if correction_arrays is not None:
        # The exported facial sampler already has Float32 clock/value
        # semantics. Subdivide that same piecewise-linear function without
        # changing any original key. Joint/speech clocks below keep the exact
        # original facial inputs; correction keys do not rewrite them.
        face_clock = np.asarray(times, dtype='<f4').astype(np.float64)
        face_values = np.asarray(weights, dtype='<f4').astype(np.float64)
        correction_clock = correction_arrays['times'].astype(np.float64)
        if np.any(np.diff(face_clock) <= 0):
            raise ValueError('Normal correction export cannot merge colliding Float32 facial clock keys')
        if correction_clock[0] != face_clock[0] or correction_clock[-1] < face_clock[-1]:
            raise ValueError('Normal correction clock must cover the original facial clip')
        morph_times = np.union1d(face_clock, correction_clock)
        facial_weights = np.column_stack([np.interp(morph_times, face_clock, face_values[:, i])
                                          for i in range(len(basis))])
        hats = np.eye(correction_count, dtype=np.float64)
        correction_weights = np.column_stack([np.interp(morph_times, correction_clock, hats[:, i])
                                              for i in range(correction_count)])
        morph_weights = np.column_stack((facial_weights, correction_weights))
    sampler = len(animation['samplers'])
    animation['samplers'].append({'input': builder.accessor(morph_times, 'SCALAR', bounds=True),
                                 'output': builder.accessor(morph_weights.reshape(-1), 'SCALAR'), 'interpolation': 'LINEAR'})
    animation['channels'].append({'sampler': sampler, 'target': {'node': mesh_node_index, 'path': 'weights'}})
    if binding.get('oral_control'):
        from .oral_region import export_control
        export_control(builder, actor, animation, mesh_node_index, conversion, times, weights)
    if binding.get('ocular_control'):
        from .ocular_region import export_control as export_ocular_control
        export_ocular_control(builder, actor, animation, mesh_node_index, conversion, times, weights)
    animation.setdefault('extras', {})['imaginery_facial_composition'] = copy.deepcopy(binding)
    result = {'performance_id': binding['performance_id'], 'morph_targets': len(basis) + correction_count, 'keyframes': len(morph_times),
            'rest_mesh_identity': binding['rest_mesh_identity'], 'deformation_sha256': binding['deformation']['sha256'],
            'composition_order': 'glTF morph targets before skin', 'body_motion_id': binding.get('body_motion_id'),
            'clock_scope': 'one composed clip cycle; player selects loop playback',
            'loop': binding.get('loop', False), 'start_seconds': binding['start_seconds'],
            'normal_policy': policy, 'normal_basis': copy.deepcopy(binding.get('normal_basis'))}
    if correction is not None:
        result['normal_correction'] = {'identity': correction['identity'], 'method': correction['method'],
            'part_ids': copy.deepcopy(correction['part_ids']), 'normal_only_targets': correction_count,
            'facial_targets_preserved': len(basis), 'source_normals_rewritten': False,
            'joint_control_clock_rewritten': False}
    return result
