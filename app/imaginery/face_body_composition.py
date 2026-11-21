"""One rest-vertex owner for target facial morphs followed by native skinning."""
from __future__ import annotations

import copy
import hashlib
import math
from pathlib import Path

import numpy as np

from .store import atomic_json, digest


def _read(actor, root):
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
    binding, arrays = _read(actor, project_dir)
    record = snapshot.get('face_performances', {}).get(binding['performance_id'])
    if record is None or record.get('owner') != 'native_actor' or any(record.get(k) != v for k, v in binding.items()):
        raise ValueError('Facial composition lost its source performance record')
    time = snapshot.get('timeline', {}).get('time', 0)
    weights, local = _sample(binding, arrays, time)
    delta = np.einsum('k,knj->nj', weights, arrays['basis'])
    rest = copy.deepcopy(actor['rest_mesh']); v = np.asarray(rest['vertices']) + delta
    rest['vertices'] = v.tolist(); rest['normals'] = _normals(v, np.asarray(rest['faces'])).tolist()
    receipt = {'performance_id': binding['performance_id'], 'owner': 'native_actor',
               'deformation_sha256': binding['deformation']['sha256'],
               'implementation_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               'rest_mesh_identity': binding['rest_mesh_identity'], 'rig_identity': binding['rig_identity'],
               'time_seconds': float(time), 'local_time_seconds': float(local), 'weights': weights.tolist(),
               'max_facial_displacement_m': float(np.linalg.norm(delta, axis=1).max()),
               'protected_facial_displacement_m': float(np.linalg.norm(delta[~arrays['active']], axis=1).max()) if (~arrays['active']).any() else 0.,
               'order': 'target-local facial morph then native actor skin'}
    if binding.get('body_motion_id') and local >= arrays['times'][0]:
        motion_id = binding['body_motion_id']
        if motion_id not in actor['motions']: raise ValueError('Composed body motion no longer exists')
        receipt['body_motion_id'] = motion_id
        receipt['body_sample'] = sample_motion(actor['motions'][motion_id], actor['rig'], local, loop=binding.get('loop', False))
    return rest, receipt


def _attach(source, root, record, args):
    from .actors import mesh_identity, _rest_from_entity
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
    actor['facial_composition'] = binding
    _read(actor, root)
    record = {**copy.deepcopy(record), **binding, 'owner': 'native_actor',
              'entity_id': actor['entity_id'], 'entity_ids': [actor['entity_id']],
              'composition_order': 'target-local facial morph then native actor skin'}
    proposal.setdefault('face_performances', {})[record['id']] = record
    proposal['timeline']['evaluate'] = True
    duration = max(record['duration_seconds'], actor['motions'][body_motion]['frames'][-1]['time'] if body_motion else 0)
    proposal['timeline']['duration'] = max(float(proposal['timeline'].get('duration', 0)), start + duration)
    return proposal, record


def author_actor_face_clip(source, rig, times, basis, weights, names, root, receipt, args):
    from .reference import _asset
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
    identity = digest({'actor_id': actor_id, 'rig': actor['rig']['identity'], 'rest': rest,
                       'basis': hashlib.sha256(np.ascontiguousarray(basis).tobytes()).hexdigest(),
                       'weights': np.asarray(weights).tolist(), 'times': np.asarray(times).tolist(), 'producer': receipt,
                       'active': np.asarray(rig['active']).tolist(), 'names': list(names),
                       'binding': {k: args.get(k) for k in ('start_seconds', 'loop', 'body_motion_id')},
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
        checks = []; error = protected = motion = 0.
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
            distance = max(float(cKDTree(vertices).query(actual)[0].max()), float(cKDTree(actual).query(vertices)[0].max()))
            centers = vertices[np.asarray(expected['faces'])].mean(1); actual_centers = actual[faces].mean(1)
            distance = max(distance, float(cKDTree(centers).query(actual_centers)[0].max()), float(cKDTree(actual_centers).query(centers)[0].max()))
            error = max(error, distance); protected = max(protected, receipt['protected_facial_displacement_m']); motion = max(motion, receipt['max_facial_displacement_m'])
            checks.append({'time_seconds': t, 'roundtrip_max_error_m': distance, 'protected_facial_displacement_m': receipt['protected_facial_displacement_m']})
        tolerance = float(args.get('max_roundtrip_error_m', .00002))
        if not math.isfinite(tolerance) or tolerance <= 0: raise ValueError('Composition tolerance must be positive and finite')
        return {'status': 'PASS' if error <= tolerance and protected == 0 else 'FAIL', 'sampled_times': checks,
                'max_roundtrip_error_m': error, 'max_protected_displacement_m': protected,
                'max_expression_displacement_m': motion, 'owner': 'native_actor',
                'scope': 'Native snapshot morph-before-skin replay and protected facial deltas; body motion may move protected vertices'}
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
    original_normals = np.asarray(actor['rest_mesh'].get('normals')) if actor['rest_mesh'].get('normals') is not None else _vertex_normals(rest, faces)
    normal_deltas = [_vertex_normals(rest + delta, faces) - original_normals for delta in basis]
    for primitive in mesh['primitives']:
        start = primitive['extras']['imaginery_actor_vertex_start']; count = builder.doc['accessors'][primitive['attributes']['POSITION']]['count']
        if start < 0 or start + count > len(rest): raise ValueError('Composed export vertex range changed')
        primitive['targets'] = [{'POSITION': builder.accessor(delta[start:start + count] @ conversion.T, 'VEC3', target=34962),
                                 'NORMAL': builder.accessor(nd[start:start + count] @ conversion.T, 'VEC3', target=34962)} for delta, nd in zip(basis, normal_deltas)]
    mesh['weights'] = [0.] * len(basis)
    mesh.setdefault('extras', {})['targetNames'] = ['face_' + str(i) for i in range(len(basis))]
    times = arrays['times'] + binding['start_seconds']; weights = arrays['weights']
    if times[0] > 0:
        # A pose is held up to the onset, including when the first facial key is
        # nonzero. Adjacent representable float32 keys preserve this boundary.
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
    sampler = len(animation['samplers'])
    animation['samplers'].append({'input': builder.accessor(times, 'SCALAR', bounds=True),
                                 'output': builder.accessor(weights.reshape(-1), 'SCALAR'), 'interpolation': 'LINEAR'})
    animation['channels'].append({'sampler': sampler, 'target': {'node': mesh_node_index, 'path': 'weights'}})
    animation.setdefault('extras', {})['imaginery_facial_composition'] = copy.deepcopy(binding)
    return {'performance_id': binding['performance_id'], 'morph_targets': len(basis), 'keyframes': len(times),
            'rest_mesh_identity': binding['rest_mesh_identity'], 'deformation_sha256': binding['deformation']['sha256'],
            'composition_order': 'glTF morph targets before skin', 'body_motion_id': binding.get('body_motion_id'),
            'clock_scope': 'one composed clip cycle; player selects loop playback',
            'loop': binding.get('loop', False), 'start_seconds': binding['start_seconds']}
