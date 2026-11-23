"""Explicit retained oral ownership on the existing native actor and face clock.

The binding appends a joint without rebuilding any existing rest frame. Oral
skin support uses an explicit parent-fraction or source-total fraction policy;
all zero-support rows, old source corners and surface stroke owners survive the
transaction unchanged. Source-total ownership explicitly rebinds supported body
motion while preserving the original influence ratios in the remaining share.
Dental parts are rigid joint consumers. A separately declared lining may bridge
upper and lower ownership. Viseme morphs and a fixed-axis jaw rotation are then
consumed by the ordinary facial composition and glTF skin paths.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from .store import atomic_json, digest


SCHEMA = 'imaginery.oral-region.v1'
CONTROL_SCHEMA = 'imaginery.oral-jaw-control.v1'
VISEMES = ('open', 'round', 'wide', 'teeth', 'closed')
ROLES = {'upper_teeth', 'lower_teeth', 'lining', 'tongue'}
SKIN_TRANSFERS = ('parent_fraction', 'source_total_fraction')
JSON_REFERENCE_SCHEMA = 'imaginery.portable-json-reference.v1'


def _without_paths(value):
    if isinstance(value, dict):
        if ('path' in value and 'sha256' in value and isinstance(value.get('content_identity'), dict) and
                value.get('content_identity', {}).get('schema') == JSON_REFERENCE_SCHEMA):
            # Relocation rewrites JSON paths and then its byte hash. The pinned
            # semantic identity is checked against those exact bytes on read.
            return {key: _without_paths(item) for key, item in value.items()
                    if key not in {'path', 'sha256', 'bytes'}}
        return {key: _without_paths(item) for key, item in value.items()
                if key != 'path' or 'sha256' not in value}
    if isinstance(value, list):
        return [_without_paths(item) for item in value]
    return value


def _identity(binding):
    return digest(_without_paths({k: v for k, v in binding.items() if k != 'id'}))


def _reference(path, root):
    from .reference import _asset
    return _asset(Path(path), Path(root))


def _checked_byte_reference(reference, root):
    root = Path(root).resolve(); path = (root / reference['path']).resolve()
    if (not path.is_relative_to(root) or not path.is_file() or
            hashlib.sha256(path.read_bytes()).hexdigest() != reference.get('sha256')):
        raise ValueError('Oral dependency is absent, altered or outside the retained project')
    return path


def _json_identity_reads_current(reads, root):
    """Recheck exact bytes and resolution of the complete admitted read graph."""
    for reference in reads['references'].values():
        resolved = _checked_byte_reference(reference, root)
        if str(resolved) != reference['resolved_path']:
            return False
    for path, expected in reads['json_bytes'].items():
        if hashlib.sha256(Path(path).read_bytes()).hexdigest() != expected:
            return False
    return True


def _scoped_json_content_identity(path, root, scope):
    """Reuse normalization only after every original read is still exact.

    The source bytes and all transitive dependency bytes are read again on
    every hit. No timestamp, caller assertion or retained actor identity can
    admit changed dependencies. A changed symlink resolution forces the full
    traversal so its graph and cycle rules are checked on the new paths.
    """
    root = Path(root).resolve(); path = Path(path).resolve()
    key = ('oral_json_content_identity', str(root), str(path))
    previous = scope.get(key)
    if previous is not None:
        # A changed JSON root may legitimately declare a different graph.
        # Recompute it before checking the old graph's dependency declarations.
        root_bytes = hashlib.sha256(path.read_bytes()).hexdigest()
        if (root_bytes == previous['reads']['json_bytes'][str(path)] and
                _json_identity_reads_current(previous['reads'], root)):
            return dict(previous['identity'])
    reads = {'references': {}, 'json_bytes': {}}
    value = _json_content_identity(path, root, active=set(), cache={}, _dependency_reads=reads)
    if not _json_identity_reads_current(reads, root):
        raise ValueError('Portable oral JSON dependencies changed during identity validation')
    scope[key] = {'identity': dict(value), 'reads': reads}
    return dict(value)


def _json_content_identity(path, root, active=None, cache=None, _dependency_reads=None):
    """Hash JSON content and its typed dependencies independently of paths.

    A JSON dependency is represented by the same recursive content identity;
    every other dependency retains its exact byte hash. Byte verification is
    performed before normalization, including for nested JSON dependencies.
    """
    if active is None and cache is None and _dependency_reads is None:
        from .operation_reads import current_validation_reads
        scope = current_validation_reads()
        if scope is not None:
            return _scoped_json_content_identity(path, root, scope)
    active = set() if active is None else active
    cache = {} if cache is None else cache
    path = Path(path).resolve()
    if path in active:
        raise ValueError('Portable oral JSON dependencies cannot contain a cycle')
    if path in cache:
        return cache[path]
    active.add(path)
    try:
        def normalize(value):
            if isinstance(value, dict):
                if 'path' in value and 'sha256' in value:
                    child = _checked_byte_reference(value, root)
                    if _dependency_reads is not None:
                        record = {'path': value['path'], 'sha256': value['sha256'],
                                  'resolved_path': str(child)}
                        _dependency_reads['references'][(value['path'], value['sha256'])] = record
                    if child.suffix.lower() == '.json':
                        identity = _json_content_identity(child, root, active, cache, _dependency_reads)
                        if 'content_identity' in value and value['content_identity'] != identity:
                            raise ValueError('Retained JSON dependency semantic identity changed')
                        result = {key: normalize(item) for key, item in value.items()
                                  if key not in {'path', 'sha256', 'bytes', 'content_identity'}}
                        result['content_identity'] = identity
                        return result
                    if 'content_identity' in value:
                        raise ValueError('Portable JSON identity requires a JSON dependency')
                    return {key: normalize(item) for key, item in value.items() if key != 'path'}
                return {key: normalize(item) for key, item in value.items()}
            if isinstance(value, list):
                return [normalize(item) for item in value]
            return value
        payload = path.read_bytes()
        if _dependency_reads is not None:
            _dependency_reads['json_bytes'][str(path)] = hashlib.sha256(payload).hexdigest()
        result = {'schema': JSON_REFERENCE_SCHEMA,
                  'sha256': digest(normalize(json.loads(payload.decode('utf-8'))))}
        cache[path] = result
        return result
    finally:
        active.remove(path)


def _json_reference(path, root):
    """Retain both current JSON bytes and a portable semantic identity."""
    reference = _reference(path, root)
    path = _checked_byte_reference(reference, root)
    if path.suffix.lower() != '.json':
        raise ValueError('Portable JSON identity requires a JSON dependency')
    reference['content_identity'] = _json_content_identity(path, root)
    return reference


def _checked_reference(reference, root):
    path = _checked_byte_reference(reference, root)
    if 'content_identity' in reference:
        if (path.suffix.lower() != '.json' or
                reference['content_identity'] != _json_content_identity(path, root)):
            raise ValueError('Retained JSON dependency semantic identity changed')
    return path


def _vector(value, label):
    vector = np.asarray(value, dtype=float)
    if vector.shape != (3,) or not np.isfinite(vector).all():
        raise ValueError(label + ' requires three finite coordinates')
    return vector


def _weights(value, count, label):
    weights = np.asarray(value, dtype=float)
    if weights.shape != (count,) or not np.isfinite(weights).all() or np.any(weights < 0) or np.any(weights > 1):
        raise ValueError(label + ' must supply one finite weight in 0..1 per retained vertex')
    return weights


def _append_jaw(rig, definition):
    from .actors import validate_rig, _hash, _frame
    validate_rig(rig)
    result = copy.deepcopy(rig); by_id = {joint['id']: joint for joint in rig['joints']}
    jid, parent = definition['joint_id'], definition['parent_joint_id']
    if not isinstance(jid, str) or not jid or jid in by_id or parent not in by_id:
        raise ValueError('Oral jaw needs a new joint ID and one existing parent joint')
    pivot = _vector(definition['pivot_m'], 'jaw pivot')
    axis = _vector(definition['axis'], 'jaw axis')
    direction = _vector(definition['direction'], 'jaw direction')
    if np.linalg.norm(axis) == 0 or np.linalg.norm(direction) == 0:
        raise ValueError('Oral jaw axis and direction must be nonzero')
    axis = axis / np.linalg.norm(axis)
    direction = direction - np.dot(direction, axis) * axis
    if np.linalg.norm(direction) < .000001:
        raise ValueError('Oral jaw direction must be independent of the hinge axis')
    # _frame places the longitudinal direction on Y and the hinge on X.
    world = np.eye(4); world[:3, :3] = _frame(direction, axis); world[:3, 3] = pivot
    local = np.linalg.inv(by_id[parent]['rest_world_matrix']) @ world
    limits = np.asarray(definition.get('angle_limits_deg', [0., 30.]), dtype=float)
    if limits.shape != (2,) or not np.isfinite(limits).all() or not -90 <= limits[0] <= 0 <= limits[1] <= 90:
        raise ValueError('Oral hinge limits must be ordered, include rest and lie within -90..90 degrees')
    angles = definition.get('viseme_angles_deg')
    if not isinstance(angles, dict) or set(angles) != set(VISEMES):
        raise ValueError('Oral jaw must declare all five existing viseme angles')
    angles = {name: float(angles[name]) for name in VISEMES}
    if any(not math.isfinite(value) or not limits[0] <= value <= limits[1] for value in angles.values()):
        raise ValueError('Oral viseme angle exceeds its declared hinge limits')
    joint = {'id': jid, 'parent': parent, 'role': 'oral_jaw', 'rest_position': pivot.tolist(),
        'rest_local_translation': local[:3, 3].tolist(),
        'rest_local_rotation': Rotation.from_matrix(local[:3, :3]).as_quat().tolist(),
        'rest_world_matrix': world.tolist(), 'inverse_bind_matrix': np.linalg.inv(world).tolist(),
        'limits_deg': {'min': [float(limits[0]), 0., 0.], 'max': [float(limits[1]), 0., 0.]}}
    result['joints'].append(joint)
    result['identity'] = _hash({k: v for k, v in result.items() if k != 'identity'})
    validate_rig(result)
    return result, {'joint_id': jid, 'parent_joint_id': parent, 'pivot_m': pivot.tolist(),
        'axis': axis.tolist(), 'direction': (direction / np.linalg.norm(direction)).tolist(),
        'axis_local': [1., 0., 0.], 'angle_limits_deg': limits.tolist(), 'viseme_angles_deg': angles}


def _rebind_skin(skin, jaw_fraction, parent_index, jaw_index, policy):
    if policy not in SKIN_TRANSFERS:
        raise ValueError('Unknown oral skin-transfer policy')
    indices = np.asarray(skin['joint_indices'], dtype=int).copy()
    weights = np.asarray(skin['weights'], dtype=float).copy()
    for vertex in np.flatnonzero(jaw_fraction):
        row = {}
        for joint, weight in zip(indices[vertex], weights[vertex]):
            if weight:
                row[int(joint)] = row.get(int(joint), 0.) + float(weight)
        parent = row.get(parent_index, 0.)
        if parent == 0:
            raise ValueError('Owned oral skin has no influence from its declared jaw parent')
        fraction = jaw_fraction[vertex]
        if policy == 'parent_fraction':
            share = parent * fraction
            row[parent_index] = parent - share; row[jaw_index] = share
        else:
            share = sum(row.values()) * fraction
            row = {joint: weight * (1 - fraction) for joint, weight in row.items()}
            row[jaw_index] = share
        row = [(joint, weight) for joint, weight in row.items() if weight != 0]
        if len(row) > 4:
            raise ValueError('Oral skin would exceed four retained influences; an explicit skin rebind is required')
        indices[vertex] = 0; weights[vertex] = 0
        for column, (joint, weight) in enumerate(row):
            indices[vertex, column] = joint; weights[vertex, column] = weight
    return indices, weights


def _store_skin(root, skin):
    identity = digest(skin)
    folder = Path(root) / 'geometry' / 'oral_region' / identity[:24]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'previous-skin.json'
    if path.exists():
        if digest(json.loads(path.read_text())) != identity:
            raise ValueError('Retained pre-bind skin identity contains different bytes')
    else:
        atomic_json(path, skin)
    return _reference(path, root)


def _store_arrays(root, label, arrays):
    identity = digest({key: {'shape': list(np.shape(value)), 'dtype': str(np.asarray(value).dtype),
        'sha256': hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest()} for key, value in arrays.items()})
    folder = Path(root) / 'geometry' / 'oral_region' / identity[:24]; folder.mkdir(parents=True, exist_ok=True)
    path = folder / (label + '.npz')
    if path.exists():
        with np.load(path, allow_pickle=False) as data:
            if set(data.files) != set(arrays) or any(not np.array_equal(data[key], value) for key, value in arrays.items()):
                raise ValueError('Retained oral array identity already contains different bytes')
    else:
        np.savez_compressed(path, **arrays)
    return _reference(path, root)


def _save_component(component, root):
    from .authoring_geometry import _read
    from .geometry_v050 import _normals
    from .meshes import validate_mesh_arrays, write_ply
    geometry = component['geometry']
    if 'path' in geometry:
        arrays = _read(geometry, root)
    else:
        arrays = validate_mesh_arrays(geometry['vertices'], geometry['faces'], geometry.get('normals'), geometry.get('uv'))
    if arrays['uv'] is None:
        raise ValueError('Retained oral components require explicit source UV correspondence')
    normals = arrays['normals']
    if normals is None:
        normals = _normals(arrays['vertices'], arrays['faces'])
    identity = digest({key: np.asarray(value).tolist() for key, value in
        dict(vertices=arrays['vertices'], faces=arrays['faces'], normals=normals, uv=arrays['uv']).items()})
    folder = Path(root) / 'geometry' / 'oral_region' / identity[:24]; folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'mesh.ply'
    if not path.exists():
        write_ply(path, arrays['vertices'], arrays['faces'], normals, arrays['uv'])
    reference = _reference(path, root)
    part = {'id': component['part_id'], 'material': component['material_id'],
        'path': reference['path'], 'artifact_sha256': reference['sha256'], 'format': 'ply'}
    saved = _read(part, root)
    for key, value in dict(vertices=arrays['vertices'], faces=arrays['faces'], normals=normals, uv=arrays['uv']).items():
        expected = np.asarray(value, dtype=np.int32 if key == 'faces' else np.float32)
        if not np.array_equal(saved[key], expected):
            raise ValueError('Retained oral PLY changed its source ' + key)
    return part, saved


def bind_oral_region(source, root, args):
    """Build an unpublished proposal; the ordinary face route commits it once."""
    from .actor_surface import native_owner, _source_parts, attach_binding, validate_binding
    from .actors import mesh_identity, validate_rig, deform_mesh, _rest_from_entity
    from .authoring_geometry import _indices
    from .meshes import active_geometry_parts
    actor_id = args['actor_id']; actor = source.get('actors', {}).get(actor_id)
    if actor is None:
        raise ValueError('Oral binding requires an existing authored native actor')
    owner = native_owner(source, actor['entity_id'])
    if owner is None or owner[0] != actor_id:
        raise ValueError('Oral binding requires one native actor owner')
    if actor.get('oral_region'):
        raise ValueError('This actor already owns an oral region')
    from .gpu_actor_adapter import deformation_options
    if deformation_options(actor.get('deformation'))['backend'] != 'cpu':
        raise ValueError('Retained oral articulation requires the measured native CPU actor path')
    entity, source_parts = _source_parts(source, root, actor['entity_id'])
    current = _rest_from_entity(source, root, actor['entity_id'])
    if current != actor['rest_mesh']:
        raise ValueError('Oral binding requires the unchanged retained actor rest parts')
    expected = args.get('expected_rest_mesh_identity')
    if expected is not None and expected != mesh_identity(current['vertices'], current['faces']):
        raise ValueError('Oral binding has a stale expected rest identity')
    validate_rig(actor['rig']); deform_mesh(current['vertices'], current['faces'], actor['rig'], actor['skin'])
    if actor.get('surface_binding'):
        validate_binding(source, root, actor['entity_id'])
    profile = args.get('profile', 'explicit')
    if profile == 'makehuman_hm08':
        if 'definition' in args:
            raise ValueError('The MakeHuman profile derives its definition from the declared sources')
        from .oral_makehuman import makehuman_definition
        definition = makehuman_definition(source, root, args)
    elif profile == 'explicit':
        definition = copy.deepcopy(args['definition'])
    else:
        raise ValueError('Unknown oral source profile')
    skin_part = definition['skin_part_id']
    matching = [row for row in current['parts'] if row['id'] == skin_part]
    if len(matching) != 1:
        raise ValueError('Oral skin part must be one existing retained part')
    skin_range = matching[0]; start = skin_range['vertex_start']; count = skin_range['vertex_count']
    skin_transfer = definition.get('skin_transfer', 'parent_fraction')
    if skin_transfer not in SKIN_TRANSFERS:
        raise ValueError('Unknown oral skin-transfer policy')
    jaw_fraction = _weights(definition['jaw_weights'], count, 'Oral skin ownership fraction')
    soft = np.asarray(definition['soft_weights'], dtype=float)
    if soft.shape != (count,) or not np.isfinite(soft).all() or np.any(soft < 0):
        raise ValueError('Oral soft tissue support must supply finite nonnegative amplitudes per vertex')
    if actor.get('facial_composition'):
        from .face_body_composition import _read as read_face
        _, retained_face = read_face(actor, root)
        protected = ~retained_face['active'][start:start + count]
        if np.any(jaw_fraction[protected] != 0) or np.any(soft[protected] != 0):
            raise ValueError('Oral support changes the retained facial protected region')
    rims = {name: _indices(definition['lip_rims'][name], count, name + ' lip rim').tolist() for name in ('upper', 'lower')}
    if set(rims['upper']) & set(rims['lower']):
        raise ValueError('Upper and lower lip rim interiors must have separate retained vertices')
    if jaw_fraction[rims['lower']].mean() <= jaw_fraction[rims['upper']].mean():
        raise ValueError('Lip rims disagree with upper and lower jaw ownership')
    if np.any(soft[np.r_[rims['upper'], rims['lower']]] <= 0):
        raise ValueError('Lip rims must be included in the declared soft tissue support')
    components = definition['components']
    existing_ids = [part.get('id') for part, _ in source_parts]
    ids = [component['part_id'] for component in components]
    if (not components or any(not isinstance(name, str) or not name for name in ids) or
            len(set(ids)) != len(ids) or set(ids) & set(existing_ids)):
        raise ValueError('Oral components need new, unique retained part IDs')
    if any(component['role'] not in ROLES for component in components):
        raise ValueError('Unknown retained oral component role')
    if not {'upper_teeth', 'lower_teeth', 'tongue'} <= {component['role'] for component in components}:
        raise ValueError('Oral binding requires actual upper teeth, lower teeth and tongue components')
    for reference in definition.get('sources', []):
        _checked_reference(reference, root)
    proposal = copy.deepcopy(source); target = next(e for e in proposal['entities'] if e['id'] == actor['entity_id'])
    updated = proposal['actors'][actor_id]; old_rig = copy.deepcopy(actor['rig'])
    new_rig, jaw = _append_jaw(old_rig, definition['jaw'])
    parent_index = [joint['id'] for joint in new_rig['joints']].index(jaw['parent_joint_id'])
    jaw_index = len(new_rig['joints']) - 1
    fractions = np.zeros(len(current['vertices'])); fractions[start:start + count] = jaw_fraction
    indices, weights = _rebind_skin(actor['skin'], fractions, parent_index, jaw_index, skin_transfer)
    rows = []; new_parts = []; extra_indices = []; extra_weights = []
    for component in components:
        material_id = component['material_id']
        if 'material' in component:
            material = copy.deepcopy(component['material']); material['id'] = material_id
            if material_id in proposal['materials'] and proposal['materials'][material_id] != material:
                raise ValueError('Oral material ID collides with an existing edited material')
            proposal['materials'][material_id] = material
        if material_id not in proposal['materials']:
            raise ValueError('Oral component material does not exist')
        part, arrays = _save_component(component, root); new_parts.append(part)
        fraction = _weights(component['jaw_weights'], len(arrays['vertices']), 'Oral component joint ownership')
        role = component['role']
        if role == 'upper_teeth' and np.any(fraction != 0) or role == 'lower_teeth' and np.any(fraction != 1):
            raise ValueError('Dental shell components must bind rigidly to their declared upper or lower joint')
        joint_indices = np.zeros((len(fraction), 4), dtype=int); joint_weights = np.zeros((len(fraction), 4))
        joint_indices[:, 0] = parent_index; joint_indices[:, 1] = jaw_index
        joint_weights[:, 0] = 1 - fraction; joint_weights[:, 1] = fraction
        extra_indices.append(joint_indices); extra_weights.append(joint_weights)
        row = {'part_id': part['id'], 'role': role, 'rigid': role in {'upper_teeth', 'lower_teeth'},
            'joint_id': jaw['parent_joint_id'] if role == 'upper_teeth' else jaw['joint_id'] if role == 'lower_teeth' else None,
            'source_mesh': {'path': part['path'], 'sha256': part['artifact_sha256']},
            'source': copy.deepcopy(component.get('source', {})),
            'jaw_weights_sha256': digest(fraction.tolist()), 'vertices': len(fraction), 'triangles': len(arrays['faces'])}
        transition = np.flatnonzero(np.ptp(fraction[arrays['faces']], axis=1) > 0)
        row['transition_faces'] = transition.tolist()
        rows.append(row)
    # Preserve the existing active parts and their exact order. This operation
    # never promotes a compiled render derivative to an editable rest owner.
    target['geometry']['parts'] = [copy.deepcopy(part) for part, _ in source_parts] + new_parts
    target['geometry']['render_parts'] = True
    rest = _rest_from_entity(proposal, root, actor['entity_id'])
    updated['rest_mesh'] = rest; updated['rig'] = new_rig
    updated['skin'] = {**copy.deepcopy(actor['skin']),
        'mesh_identity': mesh_identity(rest['vertices'], rest['faces']), 'rig_identity': new_rig['identity'],
        'joint_order': [joint['id'] for joint in new_rig['joints']],
        'joint_indices': np.concatenate([indices, *extra_indices]).tolist(),
        'weights': np.concatenate([weights, *extra_weights]).tolist()}
    for motion in updated.get('motions', {}).values():
        if motion.get('target_rig_identity') != old_rig['identity']:
            raise ValueError('An existing actor motion has a stale rig identity')
        motion['target_rig_identity'] = new_rig['identity']
    deform_mesh(rest['vertices'], rest['faces'], new_rig, updated['skin'])
    support = _store_arrays(root, 'support', {'jaw_fraction': fractions,
        'soft_weights': np.r_[np.zeros(start), soft, np.zeros(len(rest['vertices']) - start - count)],
        'upper_rim': np.asarray(rims['upper'], dtype=np.int64) + start,
        'lower_rim': np.asarray(rims['lower'], dtype=np.int64) + start})
    previous_parts = [{'part_id': part.get('id'), 'source_mesh': {'path': arrays['path'], 'sha256': arrays['sha256']}}
                      for part, arrays in source_parts]
    binding = {'schema': SCHEMA, 'actor_id': actor_id, 'entity_id': actor['entity_id'], 'profile': profile,
        'rest_mesh_identity': mesh_identity(rest['vertices'], rest['faces']), 'rest_mesh_sha256': digest(rest),
        'rig_identity': new_rig['identity'], 'skin_sha256': digest(updated['skin']), 'jaw': jaw,
        'skin_part_id': skin_part, 'skin_transfer': skin_transfer,
        'support': support, 'old_vertex_count': len(current['vertices']),
        'source_parts': previous_parts, 'components': rows, 'sources': copy.deepcopy(definition.get('sources', [])),
        'source_provenance': copy.deepcopy(definition.get('provenance', {})),
        'rebind': {'previous_rest_identity': mesh_identity(current['vertices'], current['faces']),
            'previous_rig_identity': old_rig['identity'], 'previous_skin_sha256': digest(actor['skin']),
            'previous_skin': _store_skin(root, actor['skin']),
            'old_joint_frames_preserved': True, 'old_parts_preserved': True,
            'skin_rule': ('split only the existing declared parent influence inside nonzero source jaw support'
                if skin_transfer == 'parent_fraction' else
                'reserve the source fraction of total weight for jaw; scale every prior influence by its complement'),
            'body_motion_inside_jaw_support_rebound': skin_transfer == 'source_total_fraction',
            'zero_support_skin_rows_preserved': True,
            'surface_stroke_owner_preserved': True}}
    binding['id'] = _identity(binding); updated['oral_region'] = binding
    if any(part.get('surface_domain') for part in active_geometry_parts(target)):
        attach_binding(proposal, root, actor_id)
    old_face = actor.get('facial_composition')
    rebound = None
    if old_face:
        if args.get('rebind_existing_performance') is not True:
            raise ValueError('Existing facial arrays require explicit rebind_existing_performance=true when appending oral parts')
        from .face_body_composition import _read, author_actor_face_clip
        _, arrays = _read(actor, root)
        old_record = source['face_performances'][old_face['performance_id']]
        vertices = np.asarray(rest['vertices']); extra_count = len(vertices) - len(arrays['rest'])
        basis = np.pad(arrays['basis'], ((0, 0), (0, extra_count), (0, 0)))
        active = np.r_[arrays['active'], np.zeros(extra_count, dtype=bool)]
        rig = {'entity_id': actor['entity_id'], 'vertices': vertices, 'faces': np.asarray(rest['faces']),
            'active': active, 'parts': copy.deepcopy(rest['parts']),
            'world_transform': np.asarray(old_record['world_transform']), 'inferred_anchors': copy.deepcopy(old_record.get('inferred_anchors', []))}
        updated.pop('facial_composition', None)
        receipt = {'method': 'explicit oral rest extension preserving prior facial offsets and clock',
            'origin_performance_id': old_face['performance_id'], 'oral_binding_id': binding['id'],
            'prior_producer': copy.deepcopy(old_record['producer']), 'oral_jaw_control': 'not inferred for an existing performance'}
        result = author_actor_face_clip(proposal, rig, arrays['times'], basis, arrays['weights'], old_record['names'], root,
            receipt, {'actor_id': actor_id, **{key: copy.deepcopy(old_face[key]) for key in
                     ('body_motion_id', 'normal_policy', 'start_seconds', 'loop') if key in old_face}})
        proposal = result['source']; rebound = result['result']['id']
    validate_oral_binding(proposal['actors'][actor_id], root)
    return {'source': proposal, 'result': {'actor_id': actor_id, 'entity_id': actor['entity_id'],
        'oral_region': copy.deepcopy(binding), 'rebound_performance_id': rebound,
        'previous_performance_id': old_face.get('performance_id') if old_face else None,
        'added_parts': ids, 'added_joint': jaw['joint_id'],
        'consumer': 'face.from_audio uses retained rims and fixed-axis jaw on the existing native actor clock'}}


def validate_oral_binding(actor, root):
    from .actors import mesh_identity, validate_rig
    binding = actor.get('oral_region')
    if not binding or binding.get('schema') != SCHEMA or binding.get('id') != _identity(binding):
        raise ValueError('Retained oral binding is absent, stale or altered')
    rest = actor['rest_mesh']
    if (binding['entity_id'] != actor['entity_id'] or binding['rig_identity'] != actor['rig']['identity'] or
            binding['rest_mesh_identity'] != mesh_identity(rest['vertices'], rest['faces']) or
            binding['rest_mesh_sha256'] != digest(rest) or binding['skin_sha256'] != digest(actor['skin'])):
        raise ValueError('Oral rest, skin or rig ownership changed; explicitly rebind its source')
    validate_rig(actor['rig'])
    from .gpu_actor_adapter import deformation_options
    if deformation_options(actor.get('deformation'))['backend'] != 'cpu':
        raise ValueError('Retained oral articulation requires the measured native CPU actor path')
    checked = set()
    def dependencies(value):
        if isinstance(value, dict):
            if 'path' in value and 'sha256' in value:
                identity = (value['path'], value['sha256'])
                if identity not in checked:
                    _checked_reference(value, root); checked.add(identity)
            for item in value.values():
                dependencies(item)
        elif isinstance(value, list):
            for item in value:
                dependencies(item)
    dependencies(binding)
    path = _checked_reference(binding['support'], root)
    with np.load(path, allow_pickle=False) as data:
        arrays = {key: data[key].copy() for key in ('jaw_fraction', 'soft_weights', 'upper_rim', 'lower_rim')}
    if (arrays['jaw_fraction'].shape != (binding['old_vertex_count'],) or
            arrays['soft_weights'].shape != (len(rest['vertices']),)):
        raise ValueError('Oral support lost its retained vertex correspondence')
    policy = binding.get('skin_transfer', 'parent_fraction')
    if policy not in SKIN_TRANSFERS:
        raise ValueError('Unknown retained oral skin-transfer policy')
    if 'skin_transfer' in binding:
        if binding['rebind'].get('body_motion_inside_jaw_support_rebound') is not (policy == 'source_total_fraction'):
            raise ValueError('Retained neutral-body rebind disagrees with its skin-transfer policy')
        if binding['profile'] == 'makehuman_hm08' and policy != 'source_total_fraction':
            raise ValueError('The MakeHuman source skin-transfer policy requires source_total_fraction')
    # Previously retained parent-fraction bindings predate explicit policy data.
    # New bindings pin the complete previous skin for exact support verification.
    previous = binding['rebind'].get('previous_skin')
    if previous is not None:
        old_skin = json.loads(_checked_reference(previous, root).read_text())
        if digest(old_skin) != binding['rebind']['previous_skin_sha256']:
            raise ValueError('Retained pre-bind skin identity changed')
        order = actor['skin']['joint_order']
        parent = order.index(binding['jaw']['parent_joint_id']); jaw = order.index(binding['jaw']['joint_id'])
        count = binding['old_vertex_count']
        fractions = _weights(arrays['jaw_fraction'], count, 'Retained oral skin ownership fraction')
        expected_indices, expected_weights = _rebind_skin(old_skin, fractions, parent, jaw, policy)
        if (expected_indices.shape != (count, 4) or
                not np.array_equal(expected_indices, np.asarray(actor['skin']['joint_indices'])[:count]) or
                not np.array_equal(expected_weights, np.asarray(actor['skin']['weights'])[:count])):
            raise ValueError('Retained oral skin no longer follows its declared support and transfer policy')
    elif 'skin_transfer' in binding:
        raise ValueError('Explicit oral skin-transfer policy requires retained pre-bind skin')
    return binding, arrays


def viseme_basis(rig):
    """Source rim fields on soft tissue; rigid dental shells have zero offsets."""
    binding, arrays = rig['oral_region']
    vertices = rig['vertices']; upper = arrays['upper_rim']; lower = arrays['lower_rim']
    centre = (vertices[upper].mean(0) + vertices[lower].mean(0)) / 2
    right = np.asarray(binding['jaw']['axis']); up = rig['up']; back = rig['back']
    width = float(np.ptp((vertices[np.r_[upper, lower]] - centre) @ right))
    if width <= 0:
        raise ValueError('Oral rims need measurable lateral extent')
    # The source owns two rim interiors. Nearest-rim distance separates folds
    # that are spatially adjacent but anatomically upper and lower.
    from scipy.spatial import cKDTree
    upper_distance = cKDTree(vertices[upper]).query(vertices)[0]
    lower_distance = cKDTree(vertices[lower]).query(vertices)[0]
    upper_share = lower_distance / np.maximum(upper_distance + lower_distance, .000000001)
    soft = arrays['soft_weights'].copy(); soft[~rig['active']] = 0
    lateral = (vertices - centre) @ right
    output = {}
    # Jaw opening is a rigid joint rotation. These offsets only shape the lip
    # tissue; there is no rotated-mesh morph masquerading as rigid articulation.
    output['open'] = soft[:, None] * upper_share[:, None] * up * width * .022
    output['round'] = soft[:, None] * (-lateral[:, None] * right * .22 - back * width * .055)
    output['wide'] = soft[:, None] * (lateral[:, None] * right * .16 + upper_share[:, None] * up * width * .025)
    output['teeth'] = soft[:, None] * ((upper_share * 2 - 1)[:, None] * up * width * .045)
    output['closed'] = soft[:, None] * ((.5 - upper_share)[:, None] * up * width * .008)
    return output


def control_binding(actor, root, names, basis, *, channel_owners=None):
    """Bind the jaw only to its declared channels in a shared facial clock.

    The omitted ownership map preserves the original viseme-only contract.
    A mixed clip declares every channel explicitly; an ocular channel carries
    no jaw coefficient and cannot take over a retained oral viseme.
    """
    binding, _ = validate_oral_binding(actor, root)
    names = list(names)
    ocular = None
    if channel_owners is None:
        if any(name not in VISEMES for name in names):
            return None
    else:
        if (not isinstance(channel_owners, dict) or
                any(not isinstance(name, str) or not name for name in names) or
                len(names) != len(set(names)) or set(channel_owners) != set(names)):
            raise ValueError('Regional facial ownership must declare every unique channel exactly once')
        for name in names:
            owner = channel_owners[name]
            if owner not in ('oral', 'ocular'):
                raise ValueError('Facial channel has an unknown regional owner')
            if (name in VISEMES) != (owner == 'oral'):
                raise ValueError('Regional facial ownership conflicts with the retained oral visemes')
        ocular_names = [name for name in names if channel_owners[name] == 'ocular']
        if ocular_names:
            ocular = actor.get('ocular_region')
            declared = ocular.get('channel_names') if isinstance(ocular, dict) else None
            if (not isinstance(ocular, dict) or not isinstance(ocular.get('id'), str) or not ocular['id'] or
                    not isinstance(declared, list) or
                    any(not isinstance(name, str) or not name or name in VISEMES for name in declared) or
                    len(declared) != len(set(declared)) or not set(ocular_names).issubset(declared)):
                raise ValueError('Facial ocular channels have no matching retained regional owner')
    for component in binding['components']:
        if not component['rigid']:
            continue
        part = next(row for row in actor['rest_mesh']['parts'] if row['id'] == component['part_id'])
        start = part['vertex_start']; count = part['vertex_count']
        if np.any(np.asarray(basis)[:, start:start + count] != 0):
            raise ValueError('Oral dental shells cannot receive facial morph offsets')
    result = {'schema': CONTROL_SCHEMA, 'oral_binding_id': binding['id'], 'joint_id': binding['jaw']['joint_id'],
        'names': names, 'angles_deg': [binding['jaw']['viseme_angles_deg'][name]
            if name in VISEMES else 0. for name in names]}
    if channel_owners is not None:
        result['channel_owners'] = {name: channel_owners[name] for name in names}
    if ocular is not None:
        result['ocular_binding_id'] = ocular['id']
    return result


def _jaw_angles(control, weights):
    values = np.asarray(weights); angles = np.asarray(control['angles_deg'])
    if 'channel_owners' in control:
        indices = [index for index, name in enumerate(control['names'])
                   if control['channel_owners'][name] == 'oral']
        # Preserve the original arithmetic inputs, not only zero coefficients:
        # extra zero columns can otherwise alter a dot product's reduction.
        values = values[..., indices]; angles = angles[indices]
    return np.dot(values, angles) if values.ndim == 1 else values @ angles


def validate_control(actor, root, control, arrays):
    expected = control_binding(actor, root, control.get('names', []), arrays['basis'],
                               channel_owners=control.get('channel_owners'))
    if expected is None or control != expected or len(control['angles_deg']) != arrays['weights'].shape[1]:
        raise ValueError('Facial oral control no longer matches its retained oral binding')
    if actor.get('facial_composition', {}).get('start_seconds', 0) > 0 and np.any(arrays['weights'][0] != 0):
        raise ValueError('Delayed oral facial control requires exactly zero initial weights to preserve the native and Float32 GLB onset')
    binding = actor['oral_region']; lower, upper = binding['jaw']['angle_limits_deg']
    angle = _jaw_angles(control, arrays['weights'])
    if np.any(angle < lower) or np.any(angle > upper):
        raise ValueError('Facial oral control exceeds the declared hinge interval')
    jid = control['joint_id']
    poses = [actor.get('pose', {})]
    motion_id = actor.get('facial_composition', {}).get('body_motion_id')
    if motion_id:
        if motion_id not in actor.get('motions', {}):
            raise ValueError('Selected oral body motion no longer exists')
        poses += [frame.get('pose', {}) for frame in actor['motions'][motion_id]['frames']]
        if actor.get('facial_composition', {}).get('start_seconds', 0) > 0:
            from .actors import forward_kinematics, sample_motion
            initial = sample_motion(actor['motions'][motion_id], actor['rig'], 0.)
            held = forward_kinematics(actor['rig'], actor.get('pose'),
                root_translation=actor.get('root_translation', [0, 0, 0]))['world_matrices']
            onset = forward_kinematics(actor['rig'], initial.get('pose'),
                root_translation=initial.get('root_translation', [0, 0, 0]))['world_matrices']
            if any(not np.array_equal(held[key], onset[key]) for key in held):
                raise ValueError('Delayed oral body motion must begin at the held actor transforms including root translation')
    from .actors import _delta_pose
    for pose in poses:
        rotation, translation = _delta_pose(pose.get(jid, {}))
        if not np.allclose(rotation.as_matrix(), np.eye(3), rtol=0, atol=.000000000001) or np.any(translation != 0):
            raise ValueError('The selected facial oral control owns its jaw joint; body or manual jaw motion conflicts')
    return expected


def apply_control(actor, control, weights, body_sample=None):
    sample = copy.deepcopy(body_sample or {'pose': actor.get('pose', {}),
        'root_translation': actor.get('root_translation', [0, 0, 0])})
    angle = float(_jaw_angles(control, weights))
    sample.setdefault('pose', {})[control['joint_id']] = {'euler_deg': [angle, 0., 0.]}
    return sample, angle


def export_control(builder, actor, animation, mesh_node_index, conversion, times, weights):
    control = actor['facial_composition']['oral_control']; jid = control['joint_id']
    joint = next(joint for joint in actor['rig']['joints'] if joint['id'] == jid)
    skin_nodes = builder.doc['skins'][builder.doc['nodes'][mesh_node_index]['skin']]['joints']
    nodes = [index for index in skin_nodes
             if builder.doc['nodes'][index].get('extras', {}).get('imaginery_joint_id') == jid]
    if len(nodes) != 1:
        raise ValueError('Oral jaw export lost its actor joint correspondence')
    node_index = nodes[0]
    animation['channels'] = [channel for channel in animation['channels']
                             if not (channel['target']['node'] == node_index and channel['target']['path'] == 'rotation')]
    rest_rotation = Rotation.from_quat(joint['rest_local_rotation']).as_matrix()
    angles = _jaw_angles(control, weights)
    values = np.array([Rotation.from_matrix(conversion @ rest_rotation @
        Rotation.from_euler('x', angle, degrees=True).as_matrix() @ conversion.T).as_quat() for angle in angles])
    for index in range(1, len(values)):
        if np.dot(values[index - 1], values[index]) < 0:
            values[index] *= -1
    sampler = len(animation['samplers'])
    animation['samplers'].append({'input': builder.accessor(times, 'SCALAR', bounds=True),
        'output': builder.accessor(values, 'VEC4'), 'interpolation': 'LINEAR'})
    animation['channels'].append({'sampler': sampler, 'target': {'node': node_index, 'path': 'rotation'}})
    animation.setdefault('extras', {})['imaginery_oral_control'] = copy.deepcopy(control)
