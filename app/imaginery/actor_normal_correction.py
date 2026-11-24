"""Explicit, sampled posed-surface normal corrections before ordinary skinning.

The actor's original rest mesh, facial targets and joint weights stay authored
inputs. A correction owns shading directions for complete named mesh parts.
It adds a Float32 direction track before the existing skin matrix and final
normalization, so native and animated GLB consumers can use the same data.

Quarter/mid/three-quarter adaptive observations bound the *sampled* error.
They are not a proof about unsampled time, visibility or final image quality.
"""
from __future__ import annotations

import copy
import hashlib
import io
import math
from pathlib import Path

import numpy as np

from .store import digest


SCHEMA = 'imaginery.actor-normal-correction.v1'
METHOD = 'posed_area_pre_skin'
MIN_DIRECTION_LENGTH = .000001
MIN_MATRIX_SINGULAR_VALUE = .000001
MAX_MATRIX_CONDITION = 1000000.
MAX_SAMPLES = 512
IMPLEMENTATION_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def _semantic(value):
    """Ignore relocated reference paths, retain their actual content identity."""
    if isinstance(value, dict):
        if isinstance(value.get('content_identity'), dict) and 'path' in value:
            return {'content_identity': _semantic(value['content_identity'])}
        return {key: _semantic(item) for key, item in value.items()
                if key not in {'path', 'original_path'}}
    if isinstance(value, (list, tuple)):
        return [_semantic(item) for item in value]
    return value


def _binding_identity(binding):
    return digest(_semantic({key: value for key, value in binding.items() if key != 'identity'}))


def _input_identity(actor):
    # Regional bindings are consumed by the face-control validators. Their
    # semantic JSON identities survive portable path rewriting; raw NPZ hashes
    # and every physical rig/skin/control input remain part of this identity.
    keys = ('entity_id', 'rest_mesh', 'rig', 'skin', 'pose', 'root_translation',
            'motions', 'deformation', 'facial_composition', 'oral_region', 'ocular_region')
    inputs = {key: actor.get(key) for key in keys}
    # Existing actors retain their previous identity byte for byte. An owned
    # source continuation is an additional physical input only when present.
    if actor.get('region_extension'):
        inputs['region_extension'] = actor['region_extension']
    return digest(_semantic(inputs))


def _admit_profile(actor):
    from .gpu_actor_adapter import deformation_options
    binding = actor.get('facial_composition')
    if not isinstance(binding, dict) or binding.get('normal_policy') != 'target_linear':
        raise ValueError('Normal correction requires an existing target_linear facial composition')
    if binding.get('start_seconds', 0) != 0:
        raise ValueError('Normal correction v1 requires start_seconds zero; delayed clips are unsupported')
    if binding.get('loop'):
        raise ValueError('Normal correction v1 does not support looping clips')
    options = deformation_options(actor.get('deformation'))
    if options != {'backend': 'cpu', 'normal_policy': 'skin'}:
        raise ValueError('Normal correction requires native CPU skin normal policy')
    motion = actor.get('motions', {}).get(binding.get('body_motion_id'))
    if motion and motion.get('loop'):
        raise ValueError('Normal correction v1 does not support looping body motion')


def _admit(actor, root):
    from .face_body_composition import _read as read_face
    _admit_profile(actor)
    # This validates the actual face NPZ and any retained oral/ocular control
    # dependencies, in addition to matching the current source normal basis.
    return read_face(actor, root)


def _ownership(actor, part_ids):
    if (not isinstance(part_ids, list) or not part_ids
            or any(not isinstance(key, str) or not key for key in part_ids)
            or len(set(part_ids)) != len(part_ids)):
        raise ValueError('Normal correction part_ids must name distinct complete mesh parts')
    rest = actor['rest_mesh']; count = len(rest['vertices'])
    faces = np.asarray(rest['faces'], dtype=np.int64)
    parts = rest.get('parts', [])
    if len({part['id'] for part in parts}) != len(parts):
        raise ValueError('Normal correction requires unique source part identities')
    selected = set(part_ids)
    if not selected <= {part['id'] for part in parts}:
        raise ValueError('Normal correction part_ids contains an unknown source part')
    owned = np.zeros(count, dtype=bool); other = np.zeros(count, dtype=bool)
    for part in parts:
        first, size = part['face_start'], part['face_count']
        start, vertices = part['vertex_start'], part['vertex_count']
        if (type(first) is not int or type(size) is not int or type(start) is not int
                or type(vertices) is not int or first < 0 or size < 0
                or first + size > len(faces) or start < 0 or start + vertices > count):
            raise ValueError('Normal correction source part range is invalid')
        rows = np.unique(faces[first:first + size])
        if np.any(rows < start) or np.any(rows >= start + vertices):
            raise ValueError('Normal correction part faces exceed their retained vertex ownership')
        if part['id'] in selected:
            if not len(rows):
                raise ValueError('Normal correction selected part has no referenced surface vertices')
            owned[rows] = True
        else:
            other[rows] = True
    if np.any(owned & other):
        raise ValueError('Normal correction cannot change vertices shared by unselected parts')
    return sorted(selected), owned


def _unit(value, label):
    value = np.asarray(value, dtype=np.float64)
    length = np.linalg.norm(value, axis=-1)
    if not np.isfinite(value).all() or np.any(length <= MIN_DIRECTION_LENGTH):
        raise ValueError('Normal correction encountered a nonfinite or zero ' + label)
    return value / length[..., None]


def _area_directions(vertices, faces, owned, seam_groups=()):
    triangles = vertices[faces]
    area = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    result = np.zeros_like(vertices, dtype=np.float64)
    for corner in range(3):
        np.add.at(result, faces[:, corner], area)
    # Area has units of square metres. Detect genuine cancellation/degeneracy
    # relative to the incident area, rather than imposing a specimen scale.
    mass = np.zeros(len(vertices), dtype=np.float64)
    for corner in range(3):
        np.add.at(mass, faces[:, corner], np.linalg.norm(area, axis=1))
    for group in seam_groups:
        # Groups were admitted from exact retained source correspondence, skin
        # and morph rows. Summing physical incident areas bridges part and UV
        # aliases without changing either part's original normal array.
        if np.any(owned[group]) and not np.all(owned[group]):
            raise ValueError('Normal correction must own every side of a declared region seam')
        result[group] = result[group].sum(axis=0)
        mass[group] = mass[group].sum()
    selected = result[owned]
    length = np.linalg.norm(selected, axis=1)
    if (not np.isfinite(selected).all() or np.any(mass[owned] == 0)
            or np.any(length <= np.finfo(float).eps * mass[owned] * 32)):
        raise ValueError('Normal correction posed surface has degenerate or cancelling normal support')
    return selected / length[:, None]


def _solve(matrix, normals, target):
    if not all(np.isfinite(value).all() for value in (matrix, normals, target)):
        raise ValueError('Normal correction solve inputs must be finite')
    singular = np.linalg.svd(matrix, compute_uv=False)
    least = singular[:, -1]; greatest = singular[:, 0]
    if (not np.isfinite(singular).all() or np.any(least <= MIN_MATRIX_SINGULAR_VALUE)
            or np.any(greatest / least >= MAX_MATRIX_CONDITION)):
        raise ValueError('Normal correction encountered a singular or near-singular skin transform')
    solved = np.linalg.solve(matrix, target[..., None])[..., 0]
    correction = np.asarray(solved - normals, dtype='<f4')
    _unit(normals + correction, 'pre-skin direction')
    _unit(np.einsum('nij,nj->ni', matrix, normals + correction), 'skinned direction')
    if not np.isfinite(correction).all():
        raise ValueError('Normal correction Float32 track overflowed')
    return correction, float(least.min()), float((greatest / least).max())


def _evaluator(actor, face_binding, face_arrays, owned, seam_groups=()):
    """Cache validated inputs once; evaluate the same face/control/FK order."""
    from .actors import forward_kinematics, sample_motion
    from .face_body_composition import _sample
    base = np.asarray(actor['rest_mesh']['vertices'], dtype=np.float64)
    faces = np.asarray(actor['rest_mesh']['faces'], dtype=np.int64)
    indices = np.asarray(actor['skin']['joint_indices'], dtype=np.int64)
    shares = np.asarray(actor['skin']['weights'], dtype=np.float64)
    if (indices.shape != (len(base), 4) or shares.shape != indices.shape
            or np.any(indices < 0) or np.any(indices >= len(actor['rig']['joints']))
            or not np.isfinite(shares).all() or np.any(shares < 0)
            or not np.allclose(shares.sum(axis=1), 1, rtol=0, atol=.000001)):
        raise ValueError('Normal correction requires complete normalized source skin influences')
    if actor['skin']['joint_order'] != [joint['id'] for joint in actor['rig']['joints']]:
        raise ValueError('Normal correction skin joint order differs from the rig')
    inverse = np.asarray([joint['inverse_bind_matrix'] for joint in actor['rig']['joints']])
    normals = face_arrays['target_normals']
    cache = {}

    def evaluate(seconds):
        key = float(seconds)
        if key in cache:
            return cache[key]
        weights, local = _sample(face_binding, face_arrays, key)
        positions = base + np.einsum('k,knj->nj', weights, face_arrays['basis'])
        pre = (normals['base'].astype(np.float64)
               + np.einsum('k,knj->nj', weights, normals['deltas'].astype(np.float64)))
        _unit(pre, 'authored pre-skin direction')
        body = None
        if face_binding.get('body_motion_id'):
            body = sample_motion(actor['motions'][face_binding['body_motion_id']], actor['rig'], local)
        if face_binding.get('oral_control'):
            from .oral_region import apply_control
            body, _ = apply_control(actor, face_binding['oral_control'], weights, body)
        if face_binding.get('ocular_control'):
            from .ocular_region import apply_control
            body, _ = apply_control(actor, face_binding['ocular_control'], weights, body)
        body = body or {}
        fk = forward_kinematics(actor['rig'], body.get('pose', actor.get('pose')),
            root_translation=body.get('root_translation', actor.get('root_translation', [0, 0, 0])))
        worlds = np.asarray([fk['world_matrices'][joint['id']] for joint in actor['rig']['joints']])
        palette = worlds @ inverse
        homogeneous = np.column_stack((positions, np.ones(len(base))))
        posed = np.einsum('nk,nkij,nj->ni', shares, palette[indices], homogeneous)[:, :3]
        matrix = np.einsum('nk,nkij->nij', shares[owned], palette[indices[owned], :3, :3])
        target = _area_directions(posed, faces, owned, seam_groups)
        pre = pre[owned]
        correction, minimum, condition = _solve(matrix, pre, target)
        value = {'matrix': matrix, 'normal': pre, 'target': target, 'delta': correction,
                 'minimum_singular_value': minimum, 'maximum_condition': condition}
        cache[key] = value
        return value

    return evaluate, cache


def _error(state, correction):
    pre = state['normal'] + np.asarray(correction, dtype=np.float64)
    _unit(pre, 'interpolated pre-skin direction')
    observed = _unit(np.einsum('nij,nj->ni', state['matrix'], pre), 'interpolated skinned direction')
    # atan2 is stable near zero, unlike acos of a rounded near-one dot product.
    cosine = np.einsum('ni,ni->n', observed, state['target'])
    sine = np.linalg.norm(np.cross(observed, state['target']), axis=1)
    return float(np.degrees(np.arctan2(sine, cosine)).max())


def _clock(face_binding, face_arrays, actor):
    original = [float(t) for t in face_arrays['times']]
    if face_binding.get('body_motion_id'):
        original += [float(frame['time']) for frame in actor['motions'][face_binding['body_motion_id']]['frames']]
    original = sorted(set(original))
    times = np.asarray(original, dtype='<f4')
    if (not np.isfinite(times).all() or len(times) < 2 or times[0] != 0
            or np.any(np.diff(times) <= 0)):
        raise ValueError('Normal correction source keys cannot form a strictly increasing Float32 clock')
    return original, [float(t) for t in times]


def bake(actor, snapshot, root, args):
    """Return a new immutable binding and report, without changing the scene."""
    args = args or {}
    bound = args.get('max_angle_error_degrees', .5); cap = args.get('max_samples', 256)
    if (isinstance(bound, bool) or not isinstance(bound, (int, float))
            or not math.isfinite(bound) or not 0 < bound <= 15):
        raise ValueError('Normal correction max_angle_error_degrees must be finite in (0, 15]')
    if type(cap) is not int or not 2 <= cap <= MAX_SAMPLES:
        raise ValueError('Normal correction max_samples must be an integer in 2..512')
    original = copy.deepcopy(actor)
    original.pop('normal_correction', None)
    face_binding, face_arrays = _admit(original, root)
    record = snapshot.get('face_performances', {}).get(face_binding['performance_id'])
    if (record is None or record.get('owner') != 'native_actor'
            or any(record.get(key) != value for key, value in face_binding.items())
            or sum(item['entity_id'] == actor['entity_id'] for item in snapshot.get('actors', {}).values()) != 1):
        raise ValueError('Normal correction requires the authoritative facial performance and unique actor owner')
    part_ids, owned = _ownership(original, args.get('part_ids'))
    original_times, times = _clock(face_binding, face_arrays, original)
    if len(times) > cap:
        raise ValueError('Normal correction source clock exceeds max_samples before adaptive refinement')
    seam_groups = ()
    if original.get('region_extension'):
        from .actor_region_extension import validate_extension
        seam_groups = validate_extension(original, root, face_arrays)
    evaluate, cache = _evaluator(original, face_binding, face_arrays, owned, seam_groups)
    samples = {seconds: evaluate(seconds)['delta'] for seconds in times}
    intervals = list(zip(times[:-1], times[1:])); validated = []
    while intervals:
        left, right = intervals.pop()
        probes = []
        for fraction in (.25, .5, .75):
            seconds = float(np.float32(left + fraction * (right - left)))
            if not left < seconds < right:
                raise ValueError('Normal correction cannot refine below Float32 clock precision')
            mix = (seconds - left) / (right - left)
            delta = (1 - mix) * samples[left].astype(np.float64) + mix * samples[right].astype(np.float64)
            error = _error(evaluate(seconds), delta)
            probes.append({'time_seconds': seconds, 'angle_error_degrees': error})
        if max(row['angle_error_degrees'] for row in probes) <= bound:
            validated.append({'start_seconds': left, 'end_seconds': right, 'probes': probes})
            continue
        middle = probes[1]['time_seconds']
        if len(samples) >= cap:
            raise ValueError('Normal correction max_samples reached before the requested sampled angular bound')
        samples[middle] = evaluate(middle)['delta']
        intervals.extend([(left, middle), (middle, right)])
    times = np.asarray(sorted(samples), dtype='<f4')
    deltas = np.zeros((len(times), len(owned), 3), dtype='<f4')
    key_errors = []
    for index, seconds in enumerate(times):
        key = float(seconds); deltas[index, owned] = samples[key]
        key_errors.append(_error(evaluate(key), samples[key]))
    maximum = max([*key_errors, *[probe['angle_error_degrees'] for row in validated for probe in row['probes']]])
    if maximum > bound:
        raise ValueError('Normal correction Float32 keys exceed the requested angular bound')
    # No payload is written until all admission and adaptive checks pass.
    arrays = {'times': times, 'deltas': deltas, 'owned': owned}
    content = {key: {'dtype': value.dtype.str, 'shape': list(value.shape),
                    'sha256': hashlib.sha256(value.tobytes()).hexdigest()} for key, value in arrays.items()}
    folder = Path(root).resolve() / 'geometry' / 'actor_normal_correction' / digest(content)
    path = folder / 'correction.npz'
    if path.exists():
        with np.load(path, allow_pickle=False) as archive:
            if set(archive.files) != set(arrays) or any(not np.array_equal(archive[key], value) for key, value in arrays.items()):
                raise ValueError('Immutable normal correction payload already contains different bytes')
    else:
        folder.mkdir(parents=True, exist_ok=True)
        buffer = io.BytesIO(); np.savez_compressed(buffer, **arrays)
        # Exclusive creation preserves content-addressed prior attempts.
        with path.open('xb') as stream:
            stream.write(buffer.getvalue())
    payload_sha = hashlib.sha256(path.read_bytes()).hexdigest()
    binding = {'schema': SCHEMA, 'method': METHOD, 'part_ids': part_ids,
        'source_input_identity': _input_identity(original),
        'deformation': {'path': str(path.relative_to(Path(root).resolve())), 'sha256': payload_sha},
        'vertex_count': len(owned), 'owned_vertex_count': int(owned.sum()), 'sample_count': len(times),
        'start_seconds': 0., 'end_seconds': float(times[-1]), 'loop': False,
        'max_angle_error_degrees': float(bound),
        'sampled_validation': {'quarter_mid_threequarter': True,
            'max_observed_angle_degrees': maximum, 'intervals': len(validated),
            'continuous_time_proven': False},
        'semantics': 'interpolated Float32 pre-skin direction correction; posed area normals on owned referenced rows',
        'outside_range': 'nonnegative time clamps to endpoint; negative time unsupported'}
    binding['identity'] = _binding_identity(binding)
    report = {'schema': 'imaginery.actor-normal-correction-bake.v1', 'binding_identity': binding['identity'],
        'source_input_identity': binding['source_input_identity'], 'part_ids': part_ids,
        'owned_vertices': int(owned.sum()), 'source_clock_seconds': original_times,
        'stored_clock_seconds': times.tolist(), 'sample_count': len(times), 'max_samples': cap,
        'evaluated_states': len(cache), 'max_angle_error_degrees': float(bound),
        'max_observed_angle_degrees': maximum, 'key_angle_errors_degrees': key_errors,
        'validated_intervals': sorted(validated, key=lambda row: row['start_seconds']),
        'minimum_skin_singular_value': min(value['minimum_singular_value'] for value in cache.values()),
        'maximum_skin_condition': max(value['maximum_condition'] for value in cache.values()),
        'source_mutated': False, 'continuous_time_proven': False,
        'source_rest_vertices_faces_normals_uv_rig_skin_morph_controls_preserved': True,
        'scope': 'sampled direction approximation, not continuous-time or image-quality acceptance'}
    return binding, report


def _read_checked(actor, root, admitted_face=None):
    binding = actor.get('normal_correction')
    if not isinstance(binding, dict) or binding.get('schema') != SCHEMA or binding.get('method') != METHOD:
        raise ValueError('Actor has no supported normal correction binding')
    if binding.get('identity') != _binding_identity(binding):
        raise ValueError('Normal correction binding identity changed')
    if admitted_face is None:
        face_binding, face_arrays = _admit(actor, root)
    else:
        from .face_body_composition import _consume_face_admission
        _admit_profile(actor)
        face_binding, face_arrays, admission = admitted_face
        _consume_face_admission(admission, actor, face_binding, face_arrays, root)
    if binding.get('source_input_identity') != _input_identity(actor):
        raise ValueError('Normal correction source inputs changed; explicitly bake a new correction')
    names, owned = _ownership(actor, binding.get('part_ids'))
    if actor.get('region_extension'):
        from .actor_region_extension import validate_extension
        for group in validate_extension(actor, root, face_arrays):
            if np.any(owned[group]) and not np.all(owned[group]):
                raise ValueError('Normal correction must own every side of a declared region seam')
    if names != binding['part_ids']:
        raise ValueError('Normal correction part ownership order is not canonical')
    reference = binding.get('deformation', {}); path = (Path(root) / reference.get('path', '')).resolve()
    # Frozen render captures use absolute retained paths. The capture/portable
    # closure owns path permission; this reader always checks exact bytes.
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != reference.get('sha256'):
        raise ValueError('Normal correction payload is missing or its bytes changed')
    with np.load(path, allow_pickle=False) as archive:
        if set(archive.files) != {'times', 'deltas', 'owned'}:
            raise ValueError('Normal correction payload has unknown or missing arrays')
        arrays = {key: archive[key].copy() for key in archive.files}
    times, deltas, retained = arrays['times'], arrays['deltas'], arrays['owned']
    if (times.dtype != np.dtype('<f4') or times.ndim != 1 or len(times) < 2
            or len(times) > MAX_SAMPLES or not np.isfinite(times).all() or times[0] != 0
            or np.any(np.diff(times) <= 0) or deltas.dtype != np.dtype('<f4')
            or deltas.shape != (len(times), len(owned), 3) or not np.isfinite(deltas).all()
            or retained.dtype != bool or retained.shape != owned.shape or not np.array_equal(retained, owned)
            or np.any(deltas[:, ~owned] != 0)):
        raise ValueError('Normal correction payload has invalid clock, dimensions or protected ownership')
    if (binding.get('vertex_count') != len(owned) or binding.get('owned_vertex_count') != int(owned.sum())
            or binding.get('sample_count') != len(times) or binding.get('start_seconds') != 0
            or binding.get('end_seconds') != float(times[-1]) or binding.get('loop') is not False):
        raise ValueError('Normal correction payload differs from its declared clock or ownership')
    return binding, arrays


def read(actor, root):
    """Standalone reading always performs full facial and regional admission."""
    return _read_checked(actor, root)


def apply(actor, rest, snapshot, root):
    """Change only composed pre-skin normals; original source arrays stay intact."""
    binding, arrays = read(actor, root)
    return _apply_arrays(rest, snapshot, binding, arrays)


def _apply_admitted(actor, rest, snapshot, root, face_binding, face_arrays, admission):
    """Reuse only the validated face read from this same compose invocation."""
    binding, arrays = _read_checked(actor, root, (face_binding, face_arrays, admission))
    return _apply_arrays(rest, snapshot, binding, arrays)


def _apply_arrays(rest, snapshot, binding, arrays):
    seconds = snapshot.get('timeline', {}).get('time', 0.)
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError('Normal correction requires a finite nonnegative scene time')
    times = arrays['times'].astype(np.float64); t = float(np.clip(seconds, times[0], times[-1]))
    right = int(np.searchsorted(times, t, side='right'))
    if right == len(times):
        delta = arrays['deltas'][-1].astype(np.float64); left = right - 1; mix = 0.
    else:
        left = max(0, right - 1); mix = (t - times[left]) / (times[right] - times[left])
        delta = ((1 - mix) * arrays['deltas'][left].astype(np.float64)
                 + mix * arrays['deltas'][right].astype(np.float64))
    normals = np.asarray(rest.get('normals'), dtype=np.float64)
    if normals.shape != delta.shape or not np.isfinite(normals).all():
        raise ValueError('Normal correction composed normal array is incompatible')
    corrected = normals.copy(); owned = arrays['owned']
    corrected[owned] += delta[owned]
    _unit(corrected, 'applied pre-skin direction')
    result = copy.deepcopy(rest); result['normals'] = corrected.tolist()
    return result, {'schema': SCHEMA, 'identity': binding['identity'], 'method': METHOD,
        'implementation_sha256': IMPLEMENTATION_SHA256,
        'part_ids': list(binding['part_ids']), 'owned_vertices': int(owned.sum()),
        'time_seconds': float(seconds), 'sampled_time_seconds': t,
        'left_sample': left, 'right_sample': min(right, len(times) - 1), 'interpolation_fraction': float(mix),
        'deformation_sha256': binding['deformation']['sha256'], 'protected_normal_delta_max': 0.,
        'continuous_time_proven': False, 'max_sampled_angle_error_degrees': binding['sampled_validation']['max_observed_angle_degrees']}
