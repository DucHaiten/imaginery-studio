"""Articulated motion driven by verified accepted native root trajectories."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import re

import numpy as np
from scipy.spatial.transform import Rotation

from .store import atomic_json, digest
from .actors import generate_gait


def _body_transform(body):
    matrix = np.eye(4); matrix[:3, :3] = Rotation.from_quat(body['orientation_xyzw']).as_matrix(); matrix[:3, 3] = body['position']; return matrix


def _native_support(host, world_id, entity_id):
    """Use the same declared collider geometry and initial world transform."""
    from .physics import entity_meshes, scene_transforms
    from .snapshot import prepare_snapshot
    config = json.loads((host._folder(world_id) / 'config.json').read_text()); source = config['source']
    entities = copy.deepcopy(config['settings'].get('bodies', source['entities'])); lookup = {e['id']: e for e in entities}
    if entity_id not in lookup:
        raise ValueError('Support body does not exist in the pinned native world')
    entity = lookup[entity_id]; entity.setdefault('params', {})
    for key in ('size', 'radius', 'height', 'length'):
        if key in entity and key not in entity['params']: entity['params'][key] = entity[key]
    transforms, _ = scene_transforms({'entities': entities}); transform = transforms[entity_id]
    meshes, missing = entity_meshes(entity, host.store.project_dir)
    if missing:
        compiled = prepare_snapshot(source, host.store.project_dir)
        native = next((e for e in compiled['entities'] if e['id'] == entity_id), None)
        if native is None:
            raise ValueError('Custom native support has no reproducible source triangles')
        meshes, missing = entity_meshes(native, host.store.project_dir)
    if missing or not meshes:
        raise ValueError('Native support has no usable triangle geometry')
    scale = np.linalg.norm(transform[:3, :3], axis=0); rotation = transform[:3, :3] / scale
    shear = not np.allclose(rotation.T @ rotation, np.eye(3), atol=.00000001)
    if np.linalg.det(rotation) < 0: scale[0] *= -1; rotation[:, 0] *= -1
    vertices = []; faces = []
    for mesh in meshes:
        points = np.asarray(mesh['vertices']) @ transform[:3, :3].T if shear else np.asarray(mesh['vertices']) * scale
        offset = len(vertices); vertices.extend(points.tolist()); faces.extend((mesh['faces'] + offset).tolist())
    return {'vertices': vertices, 'faces': faces, 'entity_id': entity_id,
        'source_revision': source['revision'], 'geometry_basis': 'same source triangles/scale used by native collider construction'}


def accepted_root_path(host, world_id, entity_id, *, commands=None, event_ids=None,
                       support_entity_id=None, actor_matrix=None, run_id='gait', sample_seconds=.05):
    """Execute velocity control/steps or read signed accepted journal outcomes.

    Physics and collision remain owned by EngineHost. This adapter only samples
    its accepted readback; it never substitutes an intended route for motion.
    """
    if bool(commands) == bool(event_ids):
        raise ValueError('World motion requires commands or existing accepted event IDs')
    transform = np.eye(4) if actor_matrix is None else np.asarray(actor_matrix, dtype=float)
    if transform.shape != (4, 4) or not np.isfinite(transform).all() or not np.allclose(transform[3], [0, 0, 0, 1]) or not np.allclose(transform[:3, :3].T @ transform[:3, :3], np.eye(3), atol=.000001) or np.linalg.det(transform[:3, :3]) < .999999:
        raise ValueError('World-driven articulated motion requires a proper metre-scale actor transform; bake source scaling before binding')
    inverse = np.linalg.inv(transform); events = []; cache = None; reused = False
    if commands:
        if not isinstance(run_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,100}', run_id):
            raise ValueError('World motion run_id must be a stable alphanumeric event name')
        if not math.isfinite(sample_seconds) or not .001 <= sample_seconds <= 1 or len(commands) > 100:
            raise ValueError('World motion sample interval/count exceeds the declared execution budget')
        total = 0
        for command in commands:
            duration = float(command.get('seconds', command.get('duration_seconds', 0)))
            linear = np.asarray(command.get('linear_velocity', command.get('linear', [0, 0, 0])), dtype=float)
            angular = np.asarray(command.get('angular_velocity', command.get('angular', [0, 0, 0])), dtype=float)
            if duration <= 0 or duration > 60 or not math.isfinite(duration) or linear.shape != (3,) or angular.shape != (3,) or not np.isfinite(linear).all() or not np.isfinite(angular).all():
                raise ValueError('Native root command requires finite velocities and a duration in (0,60]')
            total += int(math.ceil(duration / sample_seconds))
        if total > 2000:
            raise ValueError('World motion plan exceeds 2000 accepted samples')
        plan = {'world_id': world_id, 'entity_id': entity_id, 'commands': commands, 'sample_seconds': sample_seconds,
                'support_entity_id': support_entity_id, 'actor_matrix': transform.tolist()}
        plan_hash = digest(plan); folder = host.store.project_dir / 'history' / 'world_motion'; folder.mkdir(parents=True, exist_ok=True)
        cache = folder / (hashlib.sha256((world_id + ':' + run_id).encode()).hexdigest()[:24] + '.json')
        execute = True
        if cache.is_file():
            receipt = json.loads(cache.read_text())
            if receipt['plan_hash'] != plan_hash:
                raise ValueError('World motion run_id was already bound to a different command plan')
            if receipt.get('complete'):
                events = [host.verify_outcome(world_id, eid) for eid in receipt['sample_event_ids']]; reused = True; execute = False
        if execute:
            current = host.dispatch('world.state', {'world_id': world_id})
            if entity_id not in current['bodies']:
                raise ValueError('Native root body does not exist')
            if current['bodies'][entity_id]['mass_kg'] <= 0:
                raise ValueError('Velocity-controlled accepted root execution requires a dynamic proxy body')
            prefix = 'gait_' + hashlib.sha256((run_id + ':' + entity_id).encode()).hexdigest()[:16]; sample_ids = []; accepted_ids = []; total = 0
            # Persist each accepted step so a retry resumes verification rather
            # than duplicating already accepted native motion.
            receipt = {'plan_hash': plan_hash, 'plan': plan, 'sample_event_ids': sample_ids, 'accepted_event_ids': accepted_ids,
                'complete': False, 'world_id': world_id, 'run_id': run_id}
            atomic_json(cache, receipt)
            def accept(name, request):
                event_file = host._folder(world_id) / 'outcomes' / (request['event_id'] + '.json')
                if not event_file.exists():
                    host.dispatch(name, request)
                return host.verify_outcome(world_id, request['event_id'])
            for index, command in enumerate(commands):
                duration = float(command.get('seconds', command.get('duration_seconds', 0)))
                linear = np.asarray(command.get('linear_velocity', command.get('linear', [0, 0, 0])), dtype=float)
                angular = np.asarray(command.get('angular_velocity', command.get('angular', [0, 0, 0])), dtype=float)
                if duration <= 0 or duration > 60 or not math.isfinite(duration) or linear.shape != (3,) or angular.shape != (3,) or not np.isfinite(linear).all() or not np.isfinite(angular).all():
                    raise ValueError('Native root command requires finite velocities and a duration in (0,60]')
                count = int(math.ceil(duration / sample_seconds)); total += count
                if total > 2000:
                    raise ValueError('World motion plan exceeds 2000 accepted samples')
                eid = prefix + '_control_' + str(index)
                verified = accept('world.action', {'world_id': world_id, 'entity_id': entity_id, 'action': 'velocity',
                    'linear': linear.tolist(), 'angular': angular.tolist(), 'expected_sequence': current['sequence'], 'event_id': eid})
                accepted_ids.append(eid); current = verified['state']
                if not events:
                    events.append(verified); sample_ids.append(eid)
                atomic_json(cache, receipt)
                for step in range(count):
                    eid = prefix + '_step_' + str(index) + '_' + str(step)
                    verified = accept('world.step', {'world_id': world_id, 'seconds': duration / count,
                        'expected_sequence': current['sequence'], 'event_id': eid})
                    current = verified['state']; events.append(verified)
                    accepted_ids.append(eid); sample_ids.append(eid); atomic_json(cache, receipt)
            receipt['complete'] = True; atomic_json(cache, receipt)
    else:
        events = [host.verify_outcome(world_id, eid) for eid in event_ids]
    if len(events) < 2:
        raise ValueError('World motion needs at least two accepted states at distinct times')
    times = np.asarray([e['state']['time_seconds'] for e in events]); sequence = [e['accepted_sequence'] for e in events]
    if not np.isfinite(times).all() or np.any(np.diff(times) <= 0) or any(a >= b for a, b in zip(sequence, sequence[1:])):
        raise ValueError('World motion states must follow a strictly increasing accepted native clock and sequence')
    first = events[0]['state']['bodies'].get(entity_id)
    if first is None:
        raise ValueError('Accepted event does not contain the selected root body')
    initial = _body_transform(first); path = []; previous = None
    for event in events:
        state = event['state']; body = state['bodies'].get(entity_id)
        if body is None:
            raise ValueError('Root body identity is missing from an accepted event')
        world = _body_transform(body); translation = inverse[:3, :3] @ (world[:3, 3] - initial[:3, 3])
        relative_rotation = inverse[:3, :3] @ world[:3, :3] @ initial[:3, :3].T @ transform[:3, :3]
        row = {'time': state['time_seconds'], 'translation': translation.tolist(),
            'root_rotation': Rotation.from_matrix(relative_rotation).as_quat().tolist(),
            'accepted_event_id': event['event_id'], 'accepted_sequence': event['accepted_sequence'], 'state_hash': state['state_hash']}
        if support_entity_id:
            support = state['bodies'].get(support_entity_id)
            if support is None:
                raise ValueError('Support identity is missing from an accepted native event')
            row['support_transform'] = (inverse @ _body_transform(support)).tolist()
        if previous is not None:
            row['achieved_velocity_mps'] = ((translation - np.asarray(previous['translation'])) / (row['time'] - previous['time'])).tolist()
        else:
            row['achieved_velocity_mps'] = [0, 0, 0]
        path.append(row); previous = row
    return {'path': path, 'world_id': world_id, 'root_body_id': entity_id, 'support_entity_id': support_entity_id,
        'support': _native_support(host, world_id, support_entity_id) if support_entity_id else None,
        'accepted_event_ids': [e['event_id'] for e in events], 'accepted_state_hashes': [e['state']['state_hash'] for e in events],
        'contacts': [{'event_id': e['event_id'], 'time': e['time_seconds'], 'contacts': e['details'].get('contacts', [])} for e in events],
        'clock': 'accepted EngineHost seconds', 'root_path_kind': 'verified_native_dynamic_proxy_readback',
        'articulation_semantics': 'target limbs use kinematic gait/IK; root proxy collision is native physics; no claim of per-joint dynamic motors',
        'reused': reused, 'receipt_path': str(cache) if cache else None}


def gait_from_world(service, actor_id, args):
    from .enginehost import EngineHost
    from .physics import scene_transforms
    source = service.store.snapshot(); actor = source.get('actors', {}).get(actor_id)
    if actor is None:
        raise ValueError('World-driven gait requires an authored target actor')
    transforms, _ = scene_transforms(source); matrix = transforms[actor['entity_id']]
    accepted = accepted_root_path(EngineHost(service.store), args['world_id'], args.get('root_entity_id', actor['entity_id']),
        commands=args.get('commands'), event_ids=args.get('event_ids'), support_entity_id=args.get('support_entity_id'),
        actor_matrix=matrix, run_id=args.get('run_id', 'gait_' + actor_id), sample_seconds=args.get('sample_seconds', .05))
    support = accepted['support'] or args.get('support')
    clip = generate_gait(actor['rig'], accepted['path'], support=support, foot_joints=args.get('foot_joints'),
        stride_m=args.get('stride_m', .6), lift_m=args.get('lift_m', .08), stance_fraction=args.get('stance_fraction', .6),
        tolerance_m=args.get('tolerance_m', .005), root_path_kind=accepted['root_path_kind'])
    clip['native_root_receipt'] = {k: v for k, v in accepted.items() if k != 'support'}
    return clip
