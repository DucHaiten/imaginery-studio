"""Pinned native rest-surface ownership and exact posed-corner transport.

This adapter is deliberately distinct from rigid mesh editing. The native
actor owns the retained rest vertices, skin and rig. Surface paint owns only
material-chart strokes. Native triangle deindexing is reconstructed from the
rest face ranges, and source/animated export reads the same metric rest UVs.
Imported glTF deformation remains outside this adapter.
"""
from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import numpy as np

from .authoring_geometry import AuthoringMeshError, _read, _target
from .meshes import active_geometry_parts, effective_material_id, validate_mesh_arrays
from .store import digest


SCHEMA = 'imaginery.native-actor-surface.v051'


def native_owner(source, entity_id):
    owners = [(key, actor) for key, actor in source.get('actors', {}).items()
              if actor.get('entity_id') == entity_id]
    if len(owners) > 1:
        raise AuthoringMeshError('A retained actor surface requires exactly one native rest owner')
    return owners[0] if owners else None


def _without_paths(value):
    if isinstance(value, dict):
        return {key: _without_paths(item) for key, item in value.items()
                if key != 'path' or 'sha256' not in value}
    if isinstance(value, list):
        return [_without_paths(item) for item in value]
    return value


def _binding_identity(binding):
    # A relocated domain JSON has different dependency paths and therefore a
    # different file hash. Pin its reconstructible coordinates and stable ID
    # here; validate_binding separately checks every retained file reference.
    value = copy.deepcopy(binding)
    for part in value['parts']:
        part.pop('surface_domain', None)
    return digest(_without_paths(value))


def _source_parts(source, root, entity_id):
    found = [row for row in source.get('entities', []) if row.get('id') == entity_id]
    if len(found) != 1 or found[0].get('kind') != 'mesh':
        raise AuthoringMeshError('Native actor surfaces require one retained mesh entity')
    entity = found[0]
    params = entity.get('params', {})
    if params.get('source_mesh') or params.get('source_rounded_box') or params.get('geometry_operations'):
        raise AuthoringMeshError('Actor surfaces require explicit retained rest PLY parts, not an active mesh generator')
    parts = active_geometry_parts(entity)
    if params.get('import') or any(part.get('import_record') for part in [entity.get('geometry', {}), *parts]):
        raise AuthoringMeshError('Imported deformation needs its own rest-surface adapter')
    if any(clip.get('enabled', True) and entity_id in clip.get('entity_ids', [])
           for clip in source.get('timeline', {}).get('clips', [])):
        raise AuthoringMeshError('An imported clip cannot share a native actor surface owner')
    ids = [part.get('id') for part in parts]
    if len(set(ids)) != len(ids) or len(parts) > 1 and any(part_id is None for part_id in ids):
        raise AuthoringMeshError('Native actor surface parts require unique stable identities')
    return entity, [(part, _read(part, root)) for part in parts]


def rest_for_rig(source, root, entity_id):
    """Capture authored PLY, not an already painted/deformed render derivative."""
    from .actors import _rest_from_entity
    from .authoring_surface_domain import _surface_owner_check
    entity, parts = _source_parts(source, root, entity_id)
    _surface_owner_check(source, entity, root)
    rest = _rest_from_entity(source, root, entity_id)
    for row, (part, _) in zip(rest['parts'], parts):
        row['material'] = effective_material_id(entity, part)
    return rest


def _capture_inputs(source, entity_id):
    """All in-memory inputs read by the retained rest reconstruction below."""
    return {
        'actors': [(key, actor) for key, actor in source.get('actors', {}).items()
                   if actor.get('entity_id') == entity_id],
        'entities': [row for row in source.get('entities', []) if row.get('id') == entity_id],
        'clips': source.get('timeline', {}).get('clips', []),
        'material_ids': list(source['materials']),
    }


def _capture(source, root, entity_id):
    from .operation_reads import (current_validation_reads, capture_validation_reads,
                                  validation_reads_current, replay_validation_reads)
    scope = current_validation_reads()
    if scope is None:
        return _capture_full(source, root, entity_id)
    root = Path(root).resolve()
    key = ('native_actor_surface_capture', str(root), entity_id)
    inputs = _capture_inputs(source, entity_id)
    previous = scope.get(key)
    if (previous is not None and inputs == previous['inputs'] and
            validation_reads_current(previous['reads'])):
        # File reads may release execution to another source owner. Recheck
        # the in-memory inputs after those reads and use their current objects.
        inputs = _capture_inputs(source, entity_id)
        if inputs == previous['inputs']:
            replay_validation_reads(previous['reads'])
            # Copies prevent a consumer from altering another consumer's arrays.
            return (inputs['actors'][0][1], inputs['entities'][0],
                    copy.deepcopy(previous['arrays']), copy.deepcopy(previous['uv']),
                    copy.deepcopy(previous['binding']))
    retained_inputs = copy.deepcopy(_capture_inputs(source, entity_id))
    with capture_validation_reads() as reads:
        actor, entity, arrays, uv, binding = _capture_full(source, root, entity_id)
    files_current = validation_reads_current(reads)
    inputs = _capture_inputs(source, entity_id)
    if not files_current or inputs != retained_inputs:
        raise AuthoringMeshError('Native actor rest inputs changed during surface reconstruction')
    scope[key] = {'inputs': retained_inputs, 'reads': reads,
                  'arrays': copy.deepcopy(arrays), 'uv': copy.deepcopy(uv),
                  'binding': copy.deepcopy(binding)}
    return inputs['actors'][0][1], inputs['entities'][0], arrays, uv, binding


def _capture_full(source, root, entity_id):
    from .actors import mesh_identity, validate_rig, deform_mesh
    from .surface_domain import read_surface_domain
    owner = native_owner(source, entity_id)
    if owner is None:
        raise AuthoringMeshError('Retained actor surface has no native rest owner')
    actor_id, actor = owner
    if actor.get('schema') != 'imaginery.actor.v1':
        raise AuthoringMeshError('Unsupported native actor schema')
    entity, parts = _source_parts(source, root, entity_id)
    rest = actor['rest_mesh']
    arrays = validate_mesh_arrays(rest['vertices'], rest['faces'], rest.get('normals'), rest.get('uv'))
    validate_rig(actor['rig'])
    # This validates exact skin-to-rest and skin-to-rig correspondence, weight
    # dimensions, joint order and normalization without accepting a pose as rest.
    deform_mesh(rest['vertices'], rest['faces'], actor['rig'], actor['skin'], normals=rest.get('normals'))
    ranges = rest.get('parts')
    if not isinstance(ranges, list) or len(ranges) != len(parts):
        raise AuthoringMeshError('Native actor rest surface lost its complete part ranges')
    records, uv = [], None if arrays['uv'] is None else arrays['uv'].copy()
    vertex_start = face_start = 0
    for row, (part, current) in zip(ranges, parts):
        expected = {'id': part.get('id', entity_id), 'vertex_start': vertex_start,
                    'vertex_count': len(current['vertices']), 'face_start': face_start,
                    'face_count': len(current['faces'])}
        if any(row.get(key) != value for key, value in expected.items()):
            raise AuthoringMeshError('Native actor rest part ranges or identity changed')
        end, face_end = vertex_start + len(current['vertices']), face_start + len(current['faces'])
        if (not np.array_equal(arrays['vertices'][vertex_start:end], current['vertices']) or
                not np.array_equal(arrays['faces'][face_start:face_end] - vertex_start, current['faces'])):
            raise AuthoringMeshError('Native actor retained source no longer matches its rest vertices and faces')
        for name in ('normals', 'uv'):
            a, b = arrays[name], current[name]
            if (a is None) != (b is None) or a is not None and not np.array_equal(a[vertex_start:end], b):
                raise AuthoringMeshError('Native actor retained source no longer matches its rest ' + name)
        material_id = effective_material_id(entity, part)
        if row.get('material') != material_id or material_id not in source['materials']:
            raise AuthoringMeshError('Native actor rest material assignment changed; explicitly rebind the actor')
        record = {**expected, 'part_id': part.get('id'), 'material_id': material_id,
                  'source_mesh': {'path': current['path'], 'sha256': current['sha256'], 'immutable': True}}
        reference = part.get('surface_domain')
        if reference is not None:
            document = read_surface_domain(root, reference, entity_id=entity_id, part_id=part.get('id'),
                                           mesh_ref=record['source_mesh'])
            if uv is None:
                raise AuthoringMeshError('Native actor material domain needs retained rest UVs')
            uv[vertex_start:end] = np.asarray(document['uv_m'], dtype=np.float32)
            record.update(surface_domain=copy.deepcopy(reference), domain_id=document['domain_id'],
                          domain_coordinates_sha256=digest({key: document[key] for key in
                              ('uv_m', 'face_chart_ids', 'chart_ids')}))
        records.append(record)
        vertex_start, face_start = end, face_end
    if vertex_start != len(arrays['vertices']) or face_start != len(arrays['faces']):
        raise AuthoringMeshError('Native actor part ranges do not cover the whole rest mesh')
    if not any('surface_domain' in row for row in records):
        raise AuthoringMeshError('Native actor surface binding has no retained material domain')
    binding = {'schema': SCHEMA, 'actor_id': actor_id, 'entity_id': entity_id,
               'rest_mesh_identity': mesh_identity(rest['vertices'], rest['faces']),
               'rest_mesh_sha256': digest(rest), 'rig_identity': actor['rig']['identity'],
               'skin_sha256': digest(actor['skin']), 'parts': records}
    binding['identity'] = _binding_identity(binding)
    return actor, entity, arrays, uv, binding


def attach_binding(source, root, actor_id):
    """Adopt already authored domains at the explicit actor.rig/actor.skin boundary."""
    actor = source['actors'][actor_id]
    _, _, _, _, binding = _capture(source, root, actor['entity_id'])
    actor['surface_binding'] = binding
    return copy.deepcopy(binding)


def validate_binding(source, root, entity_id):
    actor, entity, arrays, uv, expected = _capture(source, root, entity_id)
    retained = actor.get('surface_binding')
    if not isinstance(retained, dict) or _without_paths(retained) != _without_paths(expected):
        raise AuthoringMeshError('Native actor surface binding is absent, stale or altered; explicitly rebind its rest owner')
    # Path relocation is admitted only while every separately retained file
    # still resolves to its recorded bytes inside this project.
    root = Path(root).resolve()
    for part in retained['parts']:
        for key in ('source_mesh', 'surface_domain'):
            reference = part.get(key)
            if reference is None:
                continue
            path = (root / reference['path']).resolve()
            if (not path.is_relative_to(root) or not path.is_file() or
                    hashlib.sha256(path.read_bytes()).hexdigest() != reference['sha256']):
                raise AuthoringMeshError('Native actor surface dependency changed or escaped its project')
    return {'actor': actor, 'entity': entity, 'rest_arrays': arrays, 'material_uv': uv,
            'binding': expected}


def retained_surface(source, root, entity_id, part_id=None, expected_mesh_sha256=None):
    """Resolve material-only edits against the validated native rest owner."""
    validate_binding(source, root, entity_id)
    entity, part = _target(source, entity_id, part_id)
    original = _read(part, root)
    if expected_mesh_sha256 is not None and original['sha256'] != expected_mesh_sha256:
        raise AuthoringMeshError('Native actor surface has a stale expected rest mesh SHA256')
    return entity, part, original


def evaluate_actor(actor, snapshot, root):
    """Reuse the native morph-before-skin clock and exact normal policy."""
    from .actors import deform_mesh
    from .gpu_actor_adapter import deformation_options
    original = actor['rest_mesh']
    if actor.get('facial_composition'):
        from .face_body_composition import compose_actor_rest
        rest, receipt = compose_actor_rest(actor, snapshot, root)
    else:
        rest, receipt = original, None
    sample = receipt.get('body_sample', {}) if receipt else {}
    options = deformation_options(actor.get('deformation'))
    if options['backend'] != 'cpu':
        raise AuthoringMeshError('This native actor surface adapter requires its measured CPU deformation path')
    return deform_mesh(original['vertices'], original['faces'], actor['rig'], actor['skin'],
        sample.get('pose', actor.get('pose')), normals=rest.get('normals'),
        root_translation=sample.get('root_translation', actor.get('root_translation', [0, 0, 0])),
        morph_offsets=np.asarray(rest['vertices']) - np.asarray(original['vertices']) if receipt else None,
        normal_policy=options['normal_policy'])


def compile_surface(snapshot, source, root, entity_id, *, validate_only=False):
    """Reconstruct each posed packet from actual rest-face corner indices."""
    data = validate_binding(source, root, entity_id)
    binding, rest = data['binding'], data['rest_arrays']
    compiled_actor = snapshot['actors'][binding['actor_id']]
    if compiled_actor['surface_binding']['identity'] != binding['identity']:
        raise AuthoringMeshError('Compiled actor surface uses a different rest binding')
    # The supplied authoritative source owns the pose, motion and facial
    # performance. Only the explicit compiled sample time comes from the
    # snapshot. Otherwise an old packet could validate itself against its old
    # copied actor while export received a newer pose or performance source.
    context = dict(source, timeline=dict(source.get('timeline', {}),
        time=snapshot.get('timeline', {}).get('time', 0)))
    deformed = evaluate_actor(data['actor'], context, root)
    entity = next(row for row in snapshot['entities'] if row['id'] == entity_id)
    parts = active_geometry_parts(entity)
    if len(parts) != len(binding['parts']):
        raise AuthoringMeshError('Native actor compilation changed its retained part partition')
    reports = []
    used = set()
    from .material_coordinates import part_coordinates
    for record in binding['parts']:
        matches = [p for p in parts if p.get('name') == record['id']]
        if len(matches) != 1 or id(matches[0]) in used:
            raise AuthoringMeshError('Native actor deindexing lost a stable rest-part identity')
        part = matches[0]; used.add(id(part))
        arrays = _read(part, root)
        start, end = record['face_start'], record['face_start'] + record['face_count']
        corners = rest['faces'][start:end].reshape(-1)
        faces = np.arange(len(corners), dtype=np.int32).reshape(-1, 3)
        coordinates = part_coordinates(source, root, entity_id, record['part_id']) if validate_only else None
        expected_uv = (np.asarray(coordinates['uv_corners'], dtype=np.float32).reshape(-1, 2)
                       if coordinates is not None else data['material_uv'][corners])
        expected = {'vertices': np.asarray(deformed['vertices'], dtype=np.float32)[corners],
                    'normals': np.asarray(deformed['normals'], dtype=np.float32)[corners],
                    'faces': faces, 'uv': expected_uv}
        if any(not np.array_equal(arrays[key], value) for key, value in expected.items()):
            raise AuthoringMeshError('Native actor posed packet does not reconstruct its pinned rest-corner correspondence')
        transport = {'schema': SCHEMA, 'actor_id': binding['actor_id'], 'binding_identity': binding['identity'],
                     'rest_part_id': record['part_id'], 'rest_vertex_indices': corners.tolist(),
                     'rest_face_indices': list(range(start, end)), 'posed_mesh_sha256': arrays['sha256'],
                     'domain_id': record.get('domain_id'), 'source_material_id': record['material_id']}
        if coordinates is not None:
            transport['material_coordinates_identity'] = coordinates['identity']
            coordinate_transport = {
                'schema': 'imaginery.material-coordinate-transport.v051',
                'binding_identity': coordinates['identity'],
                'source_mesh_sha256': coordinates['mesh']['sha256'],
                'source_triangle_count': len(coordinates['mesh']['faces']),
                'compiled_mesh_sha256': arrays['sha256']}
            if (part.get('material_coordinate_transport') != coordinate_transport or
                    _without_paths(part.get('material_coordinates')) != _without_paths(coordinates['reference'])):
                raise AuthoringMeshError('Compiled native actor material coordinates differ from their current source binding')
        elif validate_only and (part.get('material_coordinate_transport') is not None or
                                part.get('material_coordinates') is not None):
            raise AuthoringMeshError('Compiled native actor retained stale material coordinates')
        if validate_only:
            if part.get('actor_surface') != transport or part.get('id') != record['part_id']:
                raise AuthoringMeshError('Compiled native actor surface transport was changed')
        else:
            part['id'] = record['part_id']
            part['actor_surface'] = transport
        reports.append({'type': 'native_actor_surface', 'status': 'pass', 'entity_id': entity_id,
                        'part_id': record['part_id'], 'domain_id': record.get('domain_id'),
                        'binding_identity': binding['identity'], 'posed_mesh_sha256': arrays['sha256'],
                        'corners': len(corners), 'geometry_and_metric_uv_exact': coordinates is None,
                        **({'material_coordinates_identity': coordinates['identity'],
                            'geometry_and_material_uv_exact': True} if coordinates is not None else {})})
    return reports


def _placement(source, entity_id):
    entities = {row['id']: row for row in source['entities']}
    result, visited = [], set()
    while entity_id:
        if entity_id not in entities or entity_id in visited:
            raise AuthoringMeshError('Native actor source placement has an invalid parent chain')
        visited.add(entity_id); entity = entities[entity_id]
        result.append({key: entity.get(key, default) for key, default in
            (('id', None), ('position', [0, 0, 0]), ('rotation', [0, 0, 0]),
             ('scale', [1, 1, 1]), ('parent', None), ('visible', True))})
        entity_id = entity.get('parent')
    return result


def export_rest(snapshot, source, root, entity_id, *, export_mode='animated'):
    """Rest positions/weights stay indexed; UVs/materials match posed consumers."""
    compile_surface(snapshot, source, root, entity_id, validate_only=True)
    data = validate_binding(source, root, entity_id)
    if export_mode == 'static_snapshot':
        from .store import evaluate_timeline
        seconds = snapshot.get('timeline', {}).get('time', 0)
        candidates = [evaluate_timeline(source, seconds)]
        if not source.get('timeline', {}).get('evaluate') and seconds == source.get('timeline', {}).get('time', 0):
            # A non-evaluating render keeps source placement; an explicit
            # static export at that same time evaluates its tracks. Both
            # existing routes are valid and retain their declared sample.
            candidates.append(source)
        if not any(_placement(snapshot, entity_id) == _placement(value, entity_id) for value in candidates):
            raise AuthoringMeshError('Native actor static placement differs from its authoritative source sample')
    else:
        from .gpu_actor_adapter import deformation_options
        if deformation_options(data['actor'].get('deformation'))['normal_policy'] != 'skin':
            raise AuthoringMeshError('Native actor source/animated surface export requires skin normals; geometry normals need static_snapshot')
        if data['actor'].get('facial_composition'):
            from .face_body_composition import _read as read_composition, normal_policy
            binding, _ = read_composition(data['actor'], root)
            if normal_policy(binding.get('normal_policy')) != 'target_linear':
                raise AuthoringMeshError('Native actor source/animated surface export cannot preserve recomputed facial normals between morph keys; use static_snapshot or explicitly bind target_linear')
    result = copy.deepcopy(data['actor']['rest_mesh'])
    result['uv'] = data['material_uv'].tolist()
    entity = next(row for row in snapshot['entities'] if row['id'] == entity_id)
    parts = active_geometry_parts(entity)
    from .authoring_surface_paint import _bindings
    from .material_coordinates import part_coordinates, paint_coordinate_map
    strokes = {row['part_id']: row for row in _bindings(data['entity'])}
    originals = {}
    for rest_part, record in zip(result['parts'], data['binding']['parts']):
        part = next(row for row in parts if row.get('id') == record['part_id'])
        material_id = effective_material_id(entity, part)
        material = snapshot['materials'].get(material_id)
        original_id = record['material_id']
        if original_id not in originals:
            original = copy.deepcopy(source['materials'][original_id])
            if original.get('fields'):
                from .fields import bake_field_material
                domain = original.get('field_domain', {})
                original = bake_field_material(original, root, seed=source.get('seed', 0),
                    resolution=int(original.get('field_resolution', 1024)),
                    size_m=tuple(domain.get('size_m', [2, 2])), origin=tuple(domain.get('origin', [0, 0, 0])))
            originals[original_id] = original
        if record['part_id'] in strokes:
            from .surface_paint import bake_surface_paint_material
            if material is None:
                raise AuthoringMeshError('Native actor export lost its painted part material')
            # Service export relocates authored and compiled dependencies a
            # second time. A relocated derivative is not a live cache entry.
            # Reconstruct its material from current authoritative inputs and
            # compare actual channel bytes/properties, rather than weakening
            # the live cache's directory and manifest-association validation.
            start, end = record['vertex_start'], record['vertex_start'] + record['vertex_count']
            coordinates = data['material_uv'][start:end]
            expected = bake_surface_paint_material(originals[original_id], root,
                strokes[record['part_id']]['strokes'], record['domain_id'],
                [coordinates.min(axis=0).tolist(), coordinates.max(axis=0).tolist()],
                coordinate_map=paint_coordinate_map(source, root, entity_id, record['part_id']))['material']
            if (_material_content(material, root) != _material_content(expected, root) or
                    material.get('surface_paint', {}).get('domain_id') != record['domain_id']):
                raise AuthoringMeshError('Native actor exported paint differs from its authoritative rest strokes')
        elif (material_id != original_id or material is None or
                _material_content(material, root) != _material_content(originals[original_id], root)):
            raise AuthoringMeshError('Native actor export changed an authoritative unpainted part material')
        rest_part['material'] = material_id
        rest_part['id'] = record['part_id']
        coordinates = part_coordinates(source, root, entity_id, record['part_id'])
        if coordinates is not None:
            rest_part['material_uv_corners'] = np.asarray(coordinates['uv_corners'], dtype=np.float32).tolist()
            rest_part['material_coordinates_identity'] = coordinates['identity']
    return result


def _material_content(material, root):
    result = copy.deepcopy(material)
    for key in ('id', 'surface_paint', 'field_manifest'):
        result.pop(key, None)
    root = Path(root).resolve()
    for channel, item in result.get('textures', {}).items():
        if not item:
            continue
        spec = {'path': item} if isinstance(item, str) else copy.deepcopy(item)
        path = (root / spec.pop('path')).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise AuthoringMeshError('Native actor paint export has an unresolved channel')
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if 'sha256' in spec and spec['sha256'] != actual:
            raise AuthoringMeshError('Native actor paint export channel bytes changed')
        spec['sha256'] = actual
        result['textures'][channel] = spec
    return result
