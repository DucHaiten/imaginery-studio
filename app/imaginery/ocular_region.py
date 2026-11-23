"""Source-owned eyelid sleeves and fixed-axis gaze on the native actor clock.

The source socket face subset is explicit. Original vertex numbering survives,
new eyelids retain rim-edge ancestry, and the previous actor is an immutable
input to the rebind. Blink endpoints are spherical, piecewise linear targets;
gaze uses two serial one-axis joints so native interpolation matches glTF.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from .store import digest
from .oral_region import (_identity, _reference, _json_reference, _checked_reference, _store_arrays,
                          _save_component, _store_skin, VISEMES)

SCHEMA = 'imaginery.ocular-region.v1'
CONTROL_SCHEMA = 'imaginery.ocular-control.v1'
LOOK_NAMES = ('look_left', 'look_right', 'look_up', 'look_down')


def _plain(value):
    if isinstance(value, np.ndarray): return value.tolist()
    if isinstance(value, np.generic): return value.item()
    if isinstance(value, dict): return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)): return [_plain(item) for item in value]
    return value


def _json_input(root, label, value):
    payload = (json.dumps(_plain(value), ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()
    sha = hashlib.sha256(payload).hexdigest()
    path = Path(root) / 'geometry' / 'ocular_region' / sha / (label + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_bytes() != payload:
        raise ValueError('Immutable ocular input has changed')
    if not path.exists(): path.write_bytes(payload)
    return _json_reference(path, root)


def _append_axis(rig, *, joint_id, parent_id, centre, axis, forward, limits, role):
    from .actors import validate_rig, _hash, _frame
    validate_rig(rig)
    result = copy.deepcopy(rig); known = {j['id']: j for j in result['joints']}
    if joint_id in known or parent_id not in known:
        raise ValueError('Ocular joint needs a new identity and an existing parent')
    world = np.eye(4); world[:3, :3] = _frame(np.asarray(forward), np.asarray(axis)); world[:3, 3] = centre
    local = np.linalg.inv(known[parent_id]['rest_world_matrix']) @ world
    result['joints'].append({'id': joint_id, 'parent': parent_id, 'role': role,
        'rest_position': np.asarray(centre).tolist(), 'rest_local_translation': local[:3, 3].tolist(),
        'rest_local_rotation': Rotation.from_matrix(local[:3, :3]).as_quat().tolist(),
        'rest_world_matrix': world.tolist(), 'inverse_bind_matrix': np.linalg.inv(world).tolist(),
        'limits_deg': {'min': [float(limits[0]), 0., 0.], 'max': [float(limits[1]), 0., 0.]}})
    result['identity'] = _hash({k: v for k, v in result.items() if k != 'identity'})
    validate_rig(result)
    return result


def _skin_for_sleeve(old_skin, ancestry, offset, parent):
    old_indices = np.asarray(old_skin['joint_indices']); old_weights = np.asarray(old_skin['weights'])
    if 'source_indices' in ancestry or 'source_weights' in ancestry:
        source_indices = np.asarray(ancestry['source_indices'])
        source_weights = np.asarray(ancestry['source_weights'], dtype=float)
        if source_indices.ndim != 2 or source_indices.shape[1] != 3 or source_indices.dtype.kind not in 'iu':
            raise ValueError('Ocular barycentric ancestry requires three integer source indices per vertex')
    else:
        source_indices = np.asarray(ancestry['source_edge'])
        t = np.asarray(ancestry['source_t'], dtype=float)
        source_weights = np.column_stack([1 - t, t])
        if source_indices.ndim != 2 or source_indices.shape[1] != 2 or source_indices.dtype.kind not in 'iu':
            raise ValueError('Ocular edge ancestry requires two integer source indices per vertex')
    source_indices = source_indices.astype(np.int64) + offset
    radial = np.asarray(ancestry['radial_fraction'], dtype=float)
    if (source_weights.shape != source_indices.shape or radial.shape != (len(source_indices),)
            or not np.isfinite(source_weights).all() or not np.isfinite(radial).all()
            or np.any(source_weights < 0) or np.any(radial < 0) or np.any(radial > 1)
            or not np.allclose(source_weights.sum(axis=1), 1., rtol=0, atol=.000000000001)
            or np.any(source_indices < 0) or np.any(source_indices >= len(old_indices))):
        raise ValueError('Ocular source ancestry is outside its declared barycentric domain')
    indices = np.zeros((len(source_indices), 4), dtype=int); weights = np.zeros((len(source_indices), 4))
    for i, (vertices, shares, inward) in enumerate(zip(source_indices, source_weights, radial)):
        influences = {}
        for vertex, share in zip(vertices, shares):
            for jid, weight in zip(old_indices[vertex], old_weights[vertex]):
                if weight and share:
                    influences[int(jid)] = influences.get(int(jid), 0.) + float(weight * share * (1 - inward))
        influences[parent] = influences.get(parent, 0.) + float(inward)
        influences = [(jid, w) for jid, w in influences.items() if w != 0]
        if len(influences) > 4:
            raise ValueError('Source ocular sleeve would exceed four skin influences; explicit reduction is required')
        for k, (jid, w) in enumerate(influences): indices[i, k] = jid; weights[i, k] = w
    return indices, weights


def _extend_oral(actor, old_actor, root, eye_skin_rows, previous_actor):
    """Explicit ocular migration, preserving the prior oral record as an input."""
    from .oral_region import validate_oral_binding
    if not old_actor.get('oral_region'): return
    old, support = validate_oral_binding(old_actor, root)
    binding = copy.deepcopy(old)
    previous = json.loads(_checked_reference(old['rebind']['previous_skin'], root).read_text())
    old_previous = copy.deepcopy(previous)
    # Source-total jaw transfer and every positive oral-support row are retained.
    # Only the declared, disjoint spherical eye rows get explicit gaze ownership.
    for indices in eye_skin_rows:
        if np.any(support['jaw_fraction'][indices] != 0):
            raise ValueError('Ocular sphere skin overlaps retained jaw support')
        for i in indices:
            previous['joint_indices'][int(i)] = actor['skin']['joint_indices'][int(i)]
            previous['weights'][int(i)] = actor['skin']['weights'][int(i)]
    previous['joint_order'] = actor['skin']['joint_order'][:]
    previous['rig_identity'] = actor['rig']['identity']
    binding['rebind']['previous_skin'] = _store_skin(root, previous)
    binding['rebind']['previous_skin_sha256'] = digest(previous)
    binding['rebind']['ocular_extension'] = {'previous_actor': previous_actor,
        'previous_oral_binding_id': old['id'], 'previous_preoral_skin': _store_skin(root, old_previous),
        'changed_preoral_rows': np.concatenate(eye_skin_rows).tolist(),
        'rule': 'rigid gaze ownership only on zero-jaw-support source eye spheres; all other prior skin rows retained',
        'original_oral_components_and_rims_preserved': True}
    count = len(actor['rest_mesh']['vertices']) - len(old_actor['rest_mesh']['vertices'])
    support['soft_weights'] = np.pad(support['soft_weights'], (0, count))
    binding['support'] = _store_arrays(root, 'ocular-extended-oral-support', support)
    from .actors import mesh_identity
    binding.update(rest_mesh_identity=mesh_identity(actor['rest_mesh']['vertices'], actor['rest_mesh']['faces']),
        rest_mesh_sha256=digest(actor['rest_mesh']), rig_identity=actor['rig']['identity'], skin_sha256=digest(actor['skin']))
    binding['id'] = _identity(binding); actor['oral_region'] = binding
    validate_oral_binding(actor, root)


def bind_ocular_region(source, root, args):
    from .actor_surface import native_owner, _source_parts, attach_binding, validate_binding
    from .actors import mesh_identity, _rest_from_entity, deform_mesh
    from .authoring_geometry import _read
    from .surface_domain import subset_surface_domain
    from .geometry_v050 import _normals
    from .ocular_geometry import build_lid_sleeves
    from .ocular_carrier import append_source_carrier, migrate_source_carriers
    from .portrait_detail import build_eye_components
    from .meshes import effective_material_id, active_geometry_parts
    actor_id = args['actor_id']; actor = source.get('actors', {}).get(actor_id)
    owner = native_owner(source, actor['entity_id']) if actor is not None else None
    if actor is None or owner is None or owner[0] != actor_id:
        raise ValueError('Ocular binding requires one authored native actor owner')
    if actor.get('ocular_region'): raise ValueError('This actor already owns an ocular region')
    current = _rest_from_entity(source, root, actor['entity_id'])
    if current != actor['rest_mesh']: raise ValueError('Ocular binding requires unchanged actor rest correspondence')
    if args.get('expected_rest_mesh_identity', mesh_identity(current['vertices'], current['faces'])) != mesh_identity(current['vertices'], current['faces']):
        raise ValueError('Ocular binding has a stale expected rest identity')
    if actor.get('surface_binding'): validate_binding(source, root, actor['entity_id'])
    if actor.get('oral_region'):
        from .oral_region import validate_oral_binding
        validate_oral_binding(actor, root)
    old_face = actor.get('facial_composition'); old_arrays = old_record = None
    if old_face:
        if args.get('rebind_existing_performance') is not True:
            raise ValueError('Ocular source changes require explicit rebind_existing_performance=true')
        from .face_body_composition import _read as read_face
        _, old_arrays = read_face(actor, root)
        old_record = copy.deepcopy(source['face_performances'][old_face['performance_id']])
    profile = args.get('profile', 'makehuman_hm08')
    if profile == 'makehuman_hm08':
        from .ocular_makehuman import makehuman_definition
        definition = makehuman_definition(source, root, args)
    elif profile == 'explicit': definition = copy.deepcopy(args['definition'])
    else: raise ValueError('Unknown ocular source profile')
    steps = args.get('blink_steps', 16)
    if isinstance(steps, bool) or not isinstance(steps, int) or not 4 <= steps <= 32:
        raise ValueError('Ocular blink_steps must be an integer from 4 to 32')
    parent = args.get('eye_parent_joint_id') or actor.get('oral_region', {}).get('jaw', {}).get('parent_joint_id')
    if parent not in actor['skin']['joint_order']: raise ValueError('Ocular binding needs its explicit existing head parent')
    proposal = copy.deepcopy(source); updated = proposal['actors'][actor_id]; updated.pop('facial_composition', None)
    entity, parts = _source_parts(proposal, root, actor['entity_id'])
    skin_part_id = definition['skin_part_id']
    selected = [(p, a) for p, a in parts if p.get('id') == skin_part_id]
    if len(selected) != 1: raise ValueError('Ocular anatomy part is missing or ambiguous')
    skin_part, skin_arrays = selected[0]
    skin_row = next(p for p in current['parts'] if p['id'] == skin_part_id)
    eyes = definition['eyes']
    if len(eyes) != 2 or {e['id'] for e in eyes} != {'left', 'right'}:
        raise ValueError('This ocular control profile requires distinct left and right source eyes')
    removal_rows = [np.asarray(e['socket_face_indices']) for e in eyes]
    if any(row.ndim != 1 or row.dtype.kind not in 'iu' for row in removal_rows):
        raise ValueError('Ocular socket faces must contain one-dimensional integer indices')
    removed = np.concatenate(removal_rows).astype(np.int64)
    if len(np.unique(removed)) != len(removed) or np.any(removed < 0) or np.any(removed >= len(skin_arrays['faces'])):
        raise ValueError('Ocular sockets need distinct valid source face indices')
    keep = np.setdiff1d(np.arange(len(skin_arrays['faces'])), removed)
    if not len(keep): raise ValueError('Ocular sockets cannot remove the complete skin part')
    old_vertices = np.asarray(skin_arrays['vertices']); old_faces = np.asarray(skin_arrays['faces'])
    normals = np.asarray(skin_arrays['normals']).copy()
    # Recompute only source corners incident to the declared removed faces.
    affected = np.unique(old_faces[removed]); calculated = _normals(old_vertices, old_faces[keep])
    used = np.unique(old_faces[keep]); normal_rows = np.intersect1d(affected, used)
    normals[normal_rows] = calculated[normal_rows]
    component = {'part_id': skin_part_id, 'material_id': effective_material_id(entity, skin_part),
        'geometry': {'vertices': old_vertices, 'faces': old_faces[keep], 'normals': normals, 'uv': skin_arrays['uv']}}
    new_part, _ = _save_component(component, root)
    if skin_part.get('surface_domain'):
        new_domain = subset_surface_domain(root, skin_part['surface_domain'],
            {'path': skin_arrays['path'], 'sha256': skin_arrays['sha256']}, new_part,
            entity_id=actor['entity_id'], part_id=skin_part_id, face_sources=keep, removed_faces=removed)
    else: new_domain = None
    skin_part.update(new_part)
    if new_domain: skin_part['surface_domain'] = new_domain
    previous_actor = _json_input(root, 'previous-actor', actor)
    new_rig = copy.deepcopy(actor['rig'])
    indices = np.asarray(actor['skin']['joint_indices'], dtype=int).copy()
    weights = np.asarray(actor['skin']['weights'], dtype=float).copy()
    extras_i = []; extras_w = []; new_parts = []; channels = []; basis_blocks = []; eye_records = []; gaze = []; eye_skin_rows = []; carriers = []
    running = len(current['vertices'])
    all_part_ids = {p.get('id') for p, _ in parts}
    skin_material = effective_material_id(entity, skin_part)
    lid_material_id = actor_id + '-ocular-lid-skin'
    lid_material = copy.deepcopy(proposal['materials'][skin_material])
    lid_material['id'] = lid_material_id
    lid_material.setdefault('native', {})['two_sided'] = True
    if lid_material_id in proposal['materials'] and proposal['materials'][lid_material_id] != lid_material:
        raise ValueError('Ocular lid material identity already has unrelated content')
    proposal['materials'][lid_material_id] = lid_material
    for eye in eyes:
        side = eye['id']; frame = eye['frame']; centre = np.asarray(eye['centre_m']); radius = float(eye['radius_m'])
        if side not in ('left', 'right'): raise ValueError('This ocular control profile declares left/right anatomical eye roles')
        carrier_id = actor_id + '/ocular/' + side + '/carrier'
        new_rig, carrier = append_source_carrier(new_rig, actor, eye, parent, carrier_id)
        carriers.append(carrier); carrier_index = len(new_rig['joints']) - 1
        yaw = actor_id + '/ocular/' + side + '/yaw'; pitch = actor_id + '/ocular/' + side + '/pitch'
        new_rig = _append_axis(new_rig, joint_id=yaw, parent_id=carrier_id, centre=centre,
            axis=frame['up'], forward=frame['forward'], limits=[-25., 25.], role='ocular_yaw_' + side)
        new_rig = _append_axis(new_rig, joint_id=pitch, parent_id=yaw, centre=centre,
            axis=frame['right'], forward=frame['forward'], limits=[-18., 18.], role='ocular_pitch_' + side)
        pitch_index = len(new_rig['joints']) - 1
        gaze += [{'joint_id': yaw, 'side': side, 'axis': 'yaw', 'coefficients': {'look_left': 20., 'look_right': -20.}, 'limits_deg': [-25., 25.]},
                 {'joint_id': pitch, 'side': side, 'axis': 'pitch', 'coefficients': {'look_up': -12., 'look_down': 12.}, 'limits_deg': [-18., 18.]}]
        sphere_part, sphere_arrays = next((p, a) for p, a in parts if p.get('id') == eye['source_eye_part_id'])
        sclera_material = {'id': 'ocular-sclera', 'type': 'principled', 'base_color': [.63, .62, .55],
            'roughness': .2, 'metallic': 0., 'textures': {}, 'fields': {}, 'native': {}}
        if 'ocular-sclera' in proposal['materials'] and proposal['materials']['ocular-sclera'] != sclera_material:
            raise ValueError('Ocular sclera material identity already has unrelated content')
        proposal['materials']['ocular-sclera'] = sclera_material
        sphere_part['material'] = 'ocular-sclera'
        sphere_row = next(p for p in current['parts'] if p['id'] == eye['source_eye_part_id'])
        sphere_indices = np.arange(sphere_row['vertex_start'], sphere_row['vertex_start'] + sphere_row['vertex_count'])
        indices[sphere_indices] = 0; weights[sphere_indices] = 0; indices[sphere_indices, 0] = pitch_index; weights[sphere_indices, 0] = 1.
        eye_skin_rows.append(sphere_indices)
        sleeves = build_lid_sleeves(skin_arrays, eye, steps=steps)
        if sleeves['report'].get('passed') is not True:
            raise ValueError('Ocular source geometry failed its measured clearance, area or self-intersection admission: ' + side)
        side_channels = ['blink_' + side + '_' + str(i).zfill(2) for i in range(1, steps + 1)]
        channels.extend(side_channels); lids = []
        for kind, piece in sleeves['parts'].items():
            pid = 'ocular-' + side + '-' + kind + '-lid'
            if pid in all_part_ids: raise ValueError('Ocular generated part identity already exists')
            stored, packed = _save_component({'part_id': pid, 'material_id': lid_material_id,
                'geometry': {k: piece[k] for k in ('vertices', 'faces', 'normals', 'uv')}}, root)
            new_parts.append(stored)
            i, w = _skin_for_sleeve(actor['skin'], piece['ancestry'], skin_row['vertex_start'], carrier_index)
            extras_i.append(i); extras_w.append(w)
            basis_blocks.append((side_channels, running, np.asarray(piece['targets'])))
            ancestry_arrays = {}
            for key, value in piece['ancestry'].items():
                if isinstance(value, dict):
                    ancestry_arrays.update({key + '_' + subkey: np.asarray(item) for subkey, item in value.items()})
                else: ancestry_arrays[key] = np.asarray(value)
            if any(value.dtype.kind == 'O' for value in ancestry_arrays.values()):
                raise ValueError('Ocular source ancestry must contain numeric arrays')
            ancestry = _store_arrays(root, pid + '-ancestry', ancestry_arrays)
            lids.append({'part_id': pid, 'kind': kind, 'vertex_start': running, 'vertex_count': len(packed['vertices']),
                'inner_vertices': (np.asarray(piece['inner_vertices']) + running).tolist(),
                'outer_vertices': (np.asarray(piece['outer_vertices']) + running).tolist(),
                'attachment_vertices': (np.asarray(piece.get('attachment_vertices', piece['outer_vertices'])) + running).tolist(),
                'fixed_collar_vertex_count': int(piece.get('fixed_collar_vertex_count', 0)),
                'fixed_collar_triangle_count': int(piece.get('fixed_collar_triangle_count', 0)), 'ancestry': ancestry})
            running += len(packed['vertices'])
        detail = build_eye_components(sphere_arrays, frame={'right': frame['right'], 'up': frame['up'], 'front': frame['forward']}, sectors=48)
        caps = []
        for kind in ('iris', 'pupil'):
            piece = detail['parts'][kind]; pid = 'ocular-' + side + '-' + kind
            vertices = centre + (np.asarray(piece['vertices']) - centre) * (1 + .00006 / radius)
            material_id = 'ocular-' + kind
            material = {'id': material_id, 'type': 'principled', 'base_color': [.105, .18, .09] if kind == 'iris' else [.005, .004, .003],
                'roughness': .23 if kind == 'iris' else .12, 'metallic': 0., 'textures': {}, 'fields': {}, 'native': {}}
            if material_id in proposal['materials'] and proposal['materials'][material_id] != material:
                raise ValueError('Ocular material identity already has unrelated content')
            proposal['materials'][material_id] = material
            stored, packed = _save_component({'part_id': pid, 'material_id': material_id,
                'geometry': {'vertices': vertices, 'faces': piece['faces'], 'normals': piece['normals'], 'uv': piece['uv']}}, root)
            new_parts.append(stored); n = len(packed['vertices']); i = np.zeros((n, 4), int); w = np.zeros((n, 4)); i[:, 0] = pitch_index; w[:, 0] = 1.
            extras_i.append(i); extras_w.append(w)
            caps.append({'part_id': pid, 'vertex_start': running, 'vertex_count': n, 'radius_m': radius + .00006})
            running += n
        eye_records.append({'id': side, 'sphere_part_id': eye['source_eye_part_id'], 'centre_m': centre.tolist(),
            'radius_m': radius, 'frame': _plain(frame), 'yaw_joint_id': yaw, 'pitch_joint_id': pitch,
            'parent_joint_id': carrier_id, 'carrier_joint_id': carrier_id, 'source_head_parent_joint_id': parent,
            'lids': lids, 'caps': caps, 'source_frames': _plain(eye['source_frames']),
            'source_diagnostics': _plain(eye['diagnostics']), 'geometry': _plain(sleeves['report']), 'eye_detail': detail['report']})
    # Native parts stay in their prior order; all new ocular vertices follow oral.
    entity['geometry']['parts'].extend(new_parts)
    rest = _rest_from_entity(proposal, root, actor['entity_id'])
    updated['rest_mesh'] = rest; updated['rig'] = new_rig
    updated['skin'] = {**copy.deepcopy(actor['skin']), 'mesh_identity': mesh_identity(rest['vertices'], rest['faces']),
        'rig_identity': new_rig['identity'], 'joint_order': [j['id'] for j in new_rig['joints']],
        'joint_indices': np.concatenate([indices, *extras_i]).tolist(), 'weights': np.concatenate([weights, *extras_w]).tolist()}
    migration = migrate_source_carriers(actor, new_rig, carriers)
    updated['pose'] = migration['pose']; updated['motions'] = migration['motions']
    deform_mesh(rest['vertices'], rest['faces'], new_rig, updated['skin'])
    channels.extend(LOOK_NAMES)
    basis = np.zeros((len(channels), len(rest['vertices']), 3)); active = np.zeros(len(rest['vertices']), bool)
    for names, start, offsets in basis_blocks:
        active[start:start + offsets.shape[1]] = True
        for name, delta in zip(names, offsets): basis[channels.index(name), start:start + len(delta)] = delta
    support = _store_arrays(root, 'ocular-control-basis', {'basis': basis, 'active': active,
        'kept_skin_faces': keep, 'removed_skin_faces': removed, 'previous_eye_rows': np.concatenate(eye_skin_rows)})
    _extend_oral(updated, actor, root, eye_skin_rows, previous_actor)
    binding = {'schema': SCHEMA, 'actor_id': actor_id, 'entity_id': actor['entity_id'], 'profile': profile,
        'rest_mesh_identity': mesh_identity(rest['vertices'], rest['faces']), 'rest_mesh_sha256': digest(rest),
        'rig_identity': new_rig['identity'], 'skin_sha256': digest(updated['skin']),
        'skin_part_id': skin_part_id, 'blink_steps': steps, 'channel_names': channels, 'support': support,
        'lid_surface_material': {'source_material_id': skin_material, 'material_id': lid_material_id,
            'model': 'two-sided thin surface; existing skin material inputs retained on a separate ocular material'},
        'eyes': eye_records, 'gaze_joints': gaze, 'carriers': carriers, 'carrier_motion_migration': migration['report'],
        'sources': _plain(definition['sources']),
        'source_provenance': _plain(definition['provenance']),
        'rebind': {'previous_actor': previous_actor, 'old_vertex_count': len(current['vertices']),
            'old_positions_preserved': True, 'old_uv_preserved': True, 'changed_old_skin_rows': np.concatenate(eye_skin_rows).tolist(),
            'changed_skin_normal_rows': (normal_rows + skin_row['vertex_start']).tolist(),
            'old_joint_frames_preserved': True, 'oral_component_geometry_preserved': True,
            'surface_domain_subset': ({**copy.deepcopy(new_domain),
                **_json_reference(Path(root) / new_domain['path'], root)} if new_domain else None), 'source_face_partition': support,
            'eyeball_skin_rule': 'explicit rigid serial gaze joints; original eye skin remains in the previous actor input',
            'new_lid_skin_rule': 'source triangle barycentric skin interpolation blending to the source-eye rigid carrier at the spherical contact edge'}}
    binding['id'] = _identity(binding); updated['ocular_region'] = binding
    if any(p.get('surface_domain') for p in active_geometry_parts(entity)): attach_binding(proposal, root, actor_id)
    rebound = None
    if old_face:
        from .face_body_composition import author_actor_face_clip
        extra = len(rest['vertices']) - len(current['vertices'])
        padded = np.pad(old_arrays['basis'], ((0, 0), (0, extra), (0, 0)))
        rig = {'entity_id': actor['entity_id'], 'vertices': np.asarray(rest['vertices']), 'faces': np.asarray(rest['faces']),
            'active': np.pad(old_arrays['active'], (0, extra)), 'parts': copy.deepcopy(rest['parts']),
            'world_transform': np.asarray(old_record['world_transform']), 'inferred_anchors': copy.deepcopy(old_record.get('inferred_anchors', [])),
            'ocular_region': validate_ocular_binding(updated, root)}
        if updated.get('oral_region'):
            from .oral_region import validate_oral_binding
            rig['oral_region'] = validate_oral_binding(updated, root)
        result = author_actor_face_clip(proposal, rig, old_arrays['times'], padded, old_arrays['weights'], old_record['names'], root,
            {'method': 'explicit ocular topology extension preserving original speech deltas, coefficients and keys',
             'origin_performance_id': old_face['performance_id'], 'prior_producer': old_record['producer'], 'ocular_binding_id': binding['id']},
            {'actor_id': actor_id, **{k: old_face[k] for k in ('body_motion_id', 'normal_policy', 'start_seconds', 'loop') if k in old_face}})
        proposal = result['source']; rebound = result['result']['id']
    validate_ocular_binding(proposal['actors'][actor_id], root)
    return {'source': proposal, 'result': {'actor_id': actor_id, 'ocular_region': binding,
        'rebound_performance_id': rebound, 'added_parts': [p['id'] for p in new_parts],
        'removed_socket_faces': len(removed), 'old_vertices_preserved': len(current['vertices'])}}


def validate_ocular_binding(actor, root):
    from .actors import mesh_identity, validate_rig
    binding = actor.get('ocular_region'); rest = actor['rest_mesh']
    if not binding or binding.get('schema') != SCHEMA or binding.get('id') != _identity(binding):
        raise ValueError('Retained ocular binding is absent, stale or altered')
    if (binding['entity_id'] != actor['entity_id'] or binding['rest_mesh_identity'] != mesh_identity(rest['vertices'], rest['faces'])
            or binding['rest_mesh_sha256'] != digest(rest) or binding['rig_identity'] != actor['rig']['identity']
            or binding['skin_sha256'] != digest(actor['skin'])):
        raise ValueError('Ocular rest, rig or skin ownership changed; explicitly rebind')
    validate_rig(actor['rig'])
    def check(value):
        if isinstance(value, dict):
            if 'path' in value and 'sha256' in value: _checked_reference(value, root)
            for v in value.values(): check(v)
        elif isinstance(value, list):
            for v in value: check(v)
    check(binding)
    with np.load(_checked_reference(binding['support'], root), allow_pickle=False) as data:
        arrays = {k: data[k].copy() for k in data.files}
    basis, active = arrays['basis'], arrays['active']
    if basis.shape != (len(binding['channel_names']), len(rest['vertices']), 3) or active.shape != (len(rest['vertices']),) or active.dtype != bool:
        raise ValueError('Ocular source arrays lost their rest correspondence')
    if not np.isfinite(basis).all() or np.any(basis[:, ~active] != 0):
        raise ValueError('Ocular source changes protected geometry')
    previous = json.loads(_checked_reference(binding['rebind']['previous_actor'], root).read_text())
    count = binding['rebind']['old_vertex_count']
    if count != len(previous['rest_mesh']['vertices']) or not np.array_equal(rest['vertices'][:count], previous['rest_mesh']['vertices']):
        raise ValueError('Ocular binding changed protected original rest positions')
    old_parts = {p['id']: p for p in previous['rest_mesh']['parts']}
    current_parts = {p['id']: p for p in rest['parts']}
    if ([p['id'] for p in rest['parts'][:len(old_parts)]] != list(old_parts)
            or len(current_parts) != len(rest['parts'])):
        raise ValueError('Ocular binding changed original part order or introduced duplicate part ownership')
    owned_active = np.zeros(len(rest['vertices']), dtype=bool)
    lid_ids = set()
    if len(binding['eyes']) != 2 or {eye['id'] for eye in binding['eyes']} != {'left', 'right'}:
        raise ValueError('Ocular binding lost its distinct left and right source eyes')
    carrier_records = binding.get('carriers', [])
    if not isinstance(carrier_records, list) or len(carrier_records) != len(binding['eyes']):
        raise ValueError('Ocular binding requires exactly one source carrier per eye')
    by_carrier = {record['joint_id']: record for record in carrier_records}
    joints = {joint['id']: joint for joint in actor['rig']['joints']}
    if len(by_carrier) != len(carrier_records): raise ValueError('Ocular source carrier identities overlap')
    seen_carriers = set()
    for eye in binding['eyes']:
        identity = eye.get('carrier_joint_id'); record = by_carrier.get(identity)
        if (record is None or identity in seen_carriers or eye['parent_joint_id'] != identity
                or record['source_eye_part_id'] != eye['sphere_part_id']
                or record['parent_joint_id'] != eye.get('source_head_parent_joint_id')
                or record['centre_m'] != eye['centre_m']
                or joints[eye['yaw_joint_id']]['parent'] != identity):
            raise ValueError('Ocular eye ownership differs from its exact source carrier')
        seen_carriers.add(identity)
    expected_channels = []
    for eye in binding['eyes']:
        expected_channels += ['blink_' + eye['id'] + '_' + str(i).zfill(2) for i in range(1, binding['blink_steps'] + 1)]
        for lid in eye['lids']:
            part = current_parts.get(lid['part_id'])
            if (part is None or part['id'] in old_parts or part['id'] in lid_ids
                    or any(part[k] != lid[k] for k in ('vertex_start', 'vertex_count'))
                    or part['vertex_start'] < count):
                raise ValueError('Ocular lid support no longer names distinct new source part ranges')
            lid_ids.add(part['id'])
            owned_active[part['vertex_start']:part['vertex_start'] + part['vertex_count']] = True
    if binding['channel_names'] != expected_channels + list(LOOK_NAMES) or not np.array_equal(active, owned_active):
        raise ValueError('Ocular channels or support differ from the exact retained lid part ranges')
    sphere_rows = []
    for eye in binding['eyes']:
        part = old_parts.get(eye['sphere_part_id'])
        if part is None: raise ValueError('Ocular source eye no longer names a previous sphere part')
        sphere_rows.extend(range(part['vertex_start'], part['vertex_start'] + part['vertex_count']))
    changed = np.asarray(binding['rebind']['changed_old_skin_rows'], int)
    if len(changed) != len(set(sphere_rows)) or not np.array_equal(np.sort(changed), np.sort(sphere_rows)):
        raise ValueError('Ocular changed-skin witness differs from the exact previous eye part ranges')
    if not np.array_equal(np.sort(arrays['previous_eye_rows']), np.sort(changed)):
        raise ValueError('Ocular retained eye-row arrays disagree with source parts')
    if not np.array_equal(rest['uv'][:count], previous['rest_mesh']['uv']):
        raise ValueError('Ocular binding changed previous source UV coordinates')
    before_faces = np.asarray(previous['rest_mesh']['faces'])
    after_faces = np.asarray(rest['faces'])
    derived_normal_rows = np.asarray([], dtype=int)
    for part in rest['parts'][:len(old_parts)]:
        prior = old_parts.get(part['id'])
        if prior is None or any(part[k] != prior[k] for k in ('vertex_start', 'vertex_count')):
            raise ValueError('Ocular topology changed previous part or vertex ownership')
        expected = before_faces[prior['face_start']:prior['face_start'] + prior['face_count']]
        if part['id'] == binding['skin_part_id']:
            kept, removed = arrays['kept_skin_faces'], arrays['removed_skin_faces']
            if (kept.dtype.kind not in 'iu' or removed.dtype.kind not in 'iu' or
                    not np.array_equal(np.sort(np.r_[kept, removed]), np.arange(len(expected)))):
                raise ValueError('Ocular source faces lost their complete kept/removed partition')
            derived_normal_rows = np.intersect1d(expected[removed].reshape(-1), expected[kept].reshape(-1))
            expected = expected[kept]
        actual = after_faces[part['face_start']:part['face_start'] + part['face_count']]
        if not np.array_equal(actual, expected): raise ValueError('Ocular source face ancestry no longer reconstructs current parts')
    if not np.array_equal(np.sort(binding['rebind']['changed_skin_normal_rows']), derived_normal_rows):
        raise ValueError('Ocular normal-change witness differs from the retained face boundary')
    normal_protected = np.ones(count, dtype=bool); normal_protected[derived_normal_rows] = False
    if not np.array_equal(np.asarray(rest['normals'])[:count][normal_protected], np.asarray(previous['rest_mesh']['normals'])[normal_protected]):
        raise ValueError('Ocular binding changed original source normals outside the socket boundary')
    protected = np.ones(count, bool); protected[changed] = False
    for key in ('joint_indices', 'weights'):
        if not np.array_equal(np.asarray(actor['skin'][key])[:count][protected], np.asarray(previous['skin'][key])[protected]):
            raise ValueError('Ocular rebind changed skin outside declared source eye rows')
    if actor['rig']['joints'][:len(previous['rig']['joints'])] != previous['rig']['joints']:
        raise ValueError('Ocular binding changed a previous joint frame')
    from .ocular_carrier import validate_source_carriers
    validate_source_carriers(actor, previous, carrier_records)
    return binding, arrays


def control_binding(actor, root, names, basis):
    binding, arrays = validate_ocular_binding(actor, root)
    owned = set(binding['channel_names']); present = [n for n in names if n in owned]
    if len(names) != len(set(names)) or any(n not in owned and n not in VISEMES for n in names):
        raise ValueError('Facial ocular channels require distinct explicit regional owners')
    if not present: return None
    for i, name in enumerate(names):
        if name in owned:
            if not np.array_equal(np.asarray(basis)[i], arrays['basis'][binding['channel_names'].index(name)]):
                raise ValueError('Facial ocular basis differs from its retained source')
        elif np.any(np.asarray(basis)[i, arrays['active']] != 0):
            raise ValueError('Oral channels cannot deform source-owned ocular sleeves')
    return {'schema': CONTROL_SCHEMA, 'ocular_binding_id': binding['id'], 'names': list(names),
        'channel_owners': {n: 'ocular' if n in owned else 'oral' for n in names},
        'joints': [{'joint_id': j['joint_id'], 'coefficients_deg': [float(j['coefficients'].get(n, 0.)) for n in names],
                    'limits_deg': j['limits_deg']} for j in binding['gaze_joints']]}


def validate_control(actor, root, control, arrays):
    expected = control_binding(actor, root, control.get('names', []), arrays['basis'])
    if expected is None or control != expected or arrays['weights'].shape[1] != len(control['names']):
        raise ValueError('Ocular controller no longer matches its retained source')
    weights = np.asarray(arrays['weights'])
    for side in ('left', 'right'):
        columns = [i for i, name in enumerate(control['names']) if name.startswith('blink_' + side + '_')]
        if columns and (np.any(weights[:, columns] < 0) or np.any(weights[:, columns].sum(1) > 1.00000001)):
            raise ValueError('Ocular blink channels must be a convex piecewise interpolation')
        if columns:
            levels = np.asarray([0] + [int(control['names'][i].rsplit('_', 1)[1]) for i in columns])
            dense = np.column_stack([1 - weights[:, columns].sum(1), weights[:, columns]])
            supports = [set(levels[row > .0000000001].tolist()) for row in dense]
            for i, support in enumerate(supports):
                union = support | (supports[i - 1] if i else set())
                if union and max(union) - min(union) > 1:
                    raise ValueError('Ocular blink interval skips adjacent spherical target endpoints')
    if actor.get('facial_composition', {}).get('start_seconds', 0) > 0 and np.any(weights[0] != 0):
        raise ValueError('Delayed ocular control requires zero initial weights for continuous native/GLB onset')
    from .actors import _delta_pose
    poses = [actor.get('pose', {})]
    mid = actor.get('facial_composition', {}).get('body_motion_id')
    if mid: poses.extend(f.get('pose', {}) for f in actor['motions'][mid]['frames'])
    for joint in control['joints']:
        angle = weights @ np.asarray(joint['coefficients_deg'])
        if np.any(angle < joint['limits_deg'][0]) or np.any(angle > joint['limits_deg'][1]):
            raise ValueError('Ocular gaze exceeds its declared joint interval')
        for pose in poses:
            rotation, translation = _delta_pose(pose.get(joint['joint_id'], {}))
            if not np.allclose(rotation.as_matrix(), np.eye(3), rtol=0, atol=.000000000001) or np.any(translation != 0):
                raise ValueError('Facial gaze owns its joints; manual or body gaze motion conflicts')
    return expected


def apply_control(actor, control, weights, body_sample=None):
    sample = copy.deepcopy(body_sample or {'pose': actor.get('pose', {}), 'root_translation': actor.get('root_translation', [0, 0, 0])})
    angles = {}
    for joint in control['joints']:
        angle = float(np.dot(weights, joint['coefficients_deg']))
        sample.setdefault('pose', {})[joint['joint_id']] = {'euler_deg': [angle, 0., 0.]}
        angles[joint['joint_id']] = angle
    return sample, angles


def export_control(builder, actor, animation, mesh_node_index, conversion, times, weights):
    exported_times = np.asarray(times, dtype=np.float32)
    if (exported_times.ndim != 1 or len(exported_times) < 2 or not np.isfinite(exported_times).all()
            or np.any(np.diff(exported_times) <= 0)):
        raise ValueError('Ocular GLB clock must remain strictly increasing after Float32 conversion')
    control = actor['facial_composition']['ocular_control']
    skin_nodes = builder.doc['skins'][builder.doc['nodes'][mesh_node_index]['skin']]['joints']
    for row in control['joints']:
        jid = row['joint_id']; joint = next(j for j in actor['rig']['joints'] if j['id'] == jid)
        matches = [i for i in skin_nodes if builder.doc['nodes'][i].get('extras', {}).get('imaginery_joint_id') == jid]
        if len(matches) != 1: raise ValueError('Ocular export lost its joint correspondence')
        ni = matches[0]
        animation['channels'] = [c for c in animation['channels'] if not (c['target']['node'] == ni and c['target']['path'] == 'rotation')]
        rest = Rotation.from_quat(joint['rest_local_rotation']).as_matrix()
        angles = np.asarray(weights) @ np.asarray(row['coefficients_deg'])
        values = np.array([Rotation.from_matrix(conversion @ rest @ Rotation.from_euler('x', a, degrees=True).as_matrix() @ conversion.T).as_quat() for a in angles])
        for i in range(1, len(values)):
            if np.dot(values[i - 1], values[i]) < 0: values[i] *= -1
        si = len(animation['samplers']); animation['samplers'].append({'input': builder.accessor(times, 'SCALAR', bounds=True),
            'output': builder.accessor(values, 'VEC4'), 'interpolation': 'LINEAR'})
        animation['channels'].append({'sampler': si, 'target': {'node': ni, 'path': 'rotation'}})
    animation.setdefault('extras', {})['imaginery_ocular_control'] = copy.deepcopy(control)


def _merge_clock(retained, controls, crossings):
    """One representable GLB time per sample, preferring original speech keys."""
    retained = np.asarray(retained, dtype=float)
    packed = retained.astype(np.float32)
    if (retained.ndim != 1 or not np.isfinite(packed).all() or np.any(np.diff(packed) <= 0)):
        raise ValueError('Retained speech keys collapse after Float32 clock conversion')
    control_clock = np.asarray(controls, dtype=np.float32)
    if (control_clock.ndim != 1 or not np.isfinite(control_clock).all()
            or np.any(np.diff(control_clock) <= 0)):
        raise ValueError('Authored ocular keys collapse after Float32 clock conversion')
    by_float32 = {float(key): float(value) for key, value in zip(packed, retained)}
    for candidates in (controls, crossings):
        for value in candidates:
            key = float(np.float32(value))
            if not np.isfinite(key): raise ValueError('Ocular sample time is not a finite Float32 value')
            by_float32.setdefault(key, float(value))
    return np.asarray([by_float32[key] for key in sorted(by_float32)], dtype=float)


def animate_ocular(source, root, args):
    """Compose editable blink/look curves with an existing retained performance."""
    from .face_body_composition import _read, author_actor_face_clip
    actor_id = args['actor_id']; actor = source.get('actors', {}).get(actor_id)
    if actor is None or not actor.get('facial_composition'):
        raise ValueError('Ocular animation requires an existing native facial performance')
    ocular, ocular_arrays = validate_ocular_binding(actor, root)
    old, arrays = _read(actor, root)
    if old.get('ocular_control'): raise ValueError('Recompose from the retained oral performance before replacing an ocular clock')
    old_record = source['face_performances'][old['performance_id']]
    curves = args.get('frames')
    if not isinstance(curves, list) or len(curves) < 2:
        raise ValueError('Ocular animation needs at least two explicit control frames')
    allowed = {'time', 'blink_left', 'blink_right', 'look_yaw', 'look_pitch'}
    if any(not isinstance(row, dict) or set(row) - allowed or 'time' not in row
           or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in row.values()) for row in curves):
        raise ValueError('Ocular frames require declared numeric time, blink and look controls')
    times = np.asarray([f['time'] for f in curves], float)
    if not np.isfinite(times).all() or times[0] != 0 or np.any(np.diff(times) <= 0) or times[-1] != arrays['times'][-1]:
        raise ValueError('Ocular controls must span the existing facial clock from zero to its exact duration')
    controls = np.asarray([[f.get('blink_left', 0), f.get('blink_right', 0), f.get('look_yaw', 0), f.get('look_pitch', 0)] for f in curves], float)
    if not np.isfinite(controls).all() or np.any(controls[:, :2] < 0) or np.any(controls[:, :2] > 1) or np.any(np.abs(controls[:, 2:]) > 1):
        raise ValueError('Blink is in 0..1 and signed look controls are in -1..1')
    if old.get('loop') and not np.array_equal(controls[0], controls[-1]):
        raise ValueError('Looping ocular controls require identical endpoint values')
    # Retain every old sample, and add exact crossings of the spherical target
    # intervals. This makes the authored blink curve linear in each target span.
    crossings = []; steps = ocular['blink_steps']
    for i in range(len(times) - 1):
        for column in range(4):
            a, b = controls[i:i + 2, column]
            boundaries = np.arange(steps + 1) / steps if column < 2 else [0.]
            if a != b:
                for boundary in boundaries:
                    fraction = (boundary - a) / (b - a)
                    if 0 < fraction < 1: crossings.append(float(times[i] + fraction * (times[i + 1] - times[i])))
    clock = _merge_clock(arrays['times'], times, crossings)
    values = np.stack([np.interp(clock, times, controls[:, c]) for c in range(4)], axis=1)
    names = list(old_record['names']) + ocular['channel_names']
    basis = np.concatenate([arrays['basis'], ocular_arrays['basis']]); weights = np.zeros((len(clock), len(names)))
    for c in range(len(old_record['names'])): weights[:, c] = np.interp(clock, arrays['times'], arrays['weights'][:, c])
    for side, column in [('left', 0), ('right', 1)]:
        index = values[:, column] * steps
        near = np.abs(index - np.rint(index)) <= .0000000001
        index[near] = np.rint(index[near])
        for j in range(1, steps + 1): weights[:, names.index('blink_' + side + '_' + str(j).zfill(2))] = np.maximum(0., 1 - np.abs(index - j))
    for name, value in [('look_left', np.maximum(values[:, 2], 0)), ('look_right', np.maximum(-values[:, 2], 0)),
                        ('look_up', np.maximum(values[:, 3], 0)), ('look_down', np.maximum(-values[:, 3], 0))]: weights[:, names.index(name)] = value
    rig = {'entity_id': actor['entity_id'], 'vertices': np.asarray(actor['rest_mesh']['vertices']), 'faces': np.asarray(actor['rest_mesh']['faces']),
        'parts': copy.deepcopy(actor['rest_mesh']['parts']), 'active': arrays['active'] | ocular_arrays['active'],
        'world_transform': np.asarray(old_record['world_transform']), 'inferred_anchors': old_record.get('inferred_anchors', []),
        'ocular_region': (ocular, ocular_arrays)}
    if actor.get('oral_region'):
        from .oral_region import validate_oral_binding
        rig['oral_region'] = validate_oral_binding(actor, root)
    original_columns = weights[np.searchsorted(clock, arrays['times']), :len(old_record['names'])]
    if not np.array_equal(original_columns, arrays['weights']): raise ValueError('Ocular clock failed to preserve original speech keys exactly')
    receipt = {'method': 'source-owned ocular curves on the retained speech/body clock', 'origin_performance_id': old['performance_id'],
        'prior_producer': old_record['producer'], 'ocular_binding_id': ocular['id'], 'ocular_frames': _plain(curves),
        'original_speech_keys_exact': True, 'added_piecewise_keys': len(clock) - len(arrays['times']),
        'blink_interpolation': 'convex adjacent spherical endpoints; same Float32 GLB timeline',
        'gaze_interpolation': 'serial fixed-axis rotations with glTF shortest-path SLERP'}
    return author_actor_face_clip(source, rig, clock, basis, weights, names, root, receipt,
        {'actor_id': actor_id, **{k: old[k] for k in ('body_motion_id', 'normal_policy', 'start_seconds', 'loop') if k in old}})
