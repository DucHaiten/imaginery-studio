"""Persistent metric strokes through the existing owned authoring path.

Source stores a small ordered stack on each entity/part/domain binding. Meshes,
presentation UVs and shared authored materials remain unchanged. Render and
export snapshots bake a private material only for the selected active part.
"""
from __future__ import annotations

import copy
import re

import numpy as np

from .authoring_geometry import AuthoringMeshError
from .authoring_surface_domain import _mesh_ref, _surface_owner_check
from .authoring_uv import retained_surface, _stable_input
from .meshes import active_geometry_parts, effective_material_id
from .store import digest


SCHEMA = 'imaginery.surface-paint.v051'
MAX_OPERATIONS = 128
MAX_PART_BINDINGS = 128


def validate_surface_stroke_requests(requests):
    """Pure complete-list structural preflight; no project or file access."""
    from .surface_paint import validate_strokes
    if not isinstance(requests, list) or not 1 <= len(requests) <= MAX_OPERATIONS:
        raise AuthoringMeshError('surface_strokes must contain 1 to 128 operations')
    values = copy.deepcopy(requests)
    required = {'entity_id', 'domain_id', 'expected_domain_sha256', 'op'}
    for value in values:
        if not isinstance(value, dict) or not required <= set(value):
            raise AuthoringMeshError('Surface stroke needs entity, domain, current domain SHA256 and operation')
        for name in ('entity_id', 'domain_id'):
            if not isinstance(value[name], str) or not 1 <= len(value[name]) <= 256:
                raise AuthoringMeshError('Surface stroke requires a stable ' + name)
        if 'part_id' in value and (not isinstance(value['part_id'], str) or not value['part_id']):
            raise AuthoringMeshError('Surface stroke part_id must be a nonempty stable identifier')
        if (not isinstance(value['expected_domain_sha256'], str) or
                re.fullmatch('[0-9a-f]{64}', value['expected_domain_sha256']) is None):
            raise AuthoringMeshError('Surface stroke requires a current SHA256 domain reference')
        if value['op'] in ('add', 'replace'):
            if set(value) - (required | {'part_id', 'stroke'}) or 'stroke' not in value:
                raise AuthoringMeshError('Adding or replacing a surface stroke needs one stroke object')
            value['stroke'] = validate_strokes([value['stroke']])[0]
        elif value['op'] == 'remove':
            if set(value) - (required | {'part_id', 'stroke_id'}) or 'stroke_id' not in value:
                raise AuthoringMeshError('Removing a surface stroke needs one stroke_id')
            # The core applies the same identifier check as it does for add and
            # replace. A valid dummy channel never reads or creates an image.
            validate_strokes([{'stroke_id': value['stroke_id'], 'uv_path_m': [[0, 0]],
                              'radius_m': .001, 'base_color': [0, 0, 0]}])
        else:
            raise AuthoringMeshError('Surface stroke operation must be add, replace or remove')
    return values


def _bindings(entity):
    from .surface_paint import validate_strokes
    value = entity.get('params', {}).get('surface_paint')
    if value is None:
        return []
    if (not isinstance(value, dict) or set(value) != {'schema', 'parts'} or value['schema'] != SCHEMA
            or not isinstance(value['parts'], list) or len(value['parts']) > MAX_PART_BINDINGS):
        raise AuthoringMeshError('Surface paint requires its bounded ordered part-binding schema')
    result, seen = [], set()
    for binding in value['parts']:
        if not isinstance(binding, dict) or set(binding) != {'part_id', 'domain_id', 'strokes'}:
            raise AuthoringMeshError('Surface paint binding requires part_id, domain_id and strokes')
        part_id, domain_id = binding['part_id'], binding['domain_id']
        if part_id is not None and (not isinstance(part_id, str) or not part_id):
            raise AuthoringMeshError('Retained surface paint has no stable part identity')
        if not isinstance(domain_id, str) or not 1 <= len(domain_id) <= 256:
            raise AuthoringMeshError('Retained surface paint has no stable domain identity')
        if part_id in seen:
            raise AuthoringMeshError('Surface paint may bind each active part only once')
        seen.add(part_id)
        strokes = validate_strokes(binding['strokes'])
        if not strokes:
            raise AuthoringMeshError('Empty surface paint bindings must be removed')
        result.append({'part_id': part_id, 'domain_id': domain_id, 'strokes': strokes})
    return result


def _domain(source, root, entity_id, part_id=None):
    from .surface_domain import read_surface_domain
    from .actor_surface import native_owner, retained_surface as retained_actor_surface
    if native_owner(source, entity_id) is not None:
        entity, part, original = retained_actor_surface(source, root, entity_id, part_id)
    else:
        entity, part, original = retained_surface(source, root, entity_id, part_id)
        _surface_owner_check(source, entity, root)
    reference = part.get('surface_domain')
    if not isinstance(reference, dict):
        raise AuthoringMeshError('Surface stroke requires a bound retained surface domain')
    document = read_surface_domain(root, reference, entity_id=entity['id'],
                                   part_id=part.get('id'), mesh_ref=_mesh_ref(original))
    coordinates = np.asarray(document['uv_m'], dtype=np.float64)
    bounds = [coordinates.min(axis=0).tolist(), coordinates.max(axis=0).tolist()]
    if np.any(np.asarray(bounds[1]) <= np.asarray(bounds[0])):
        raise AuthoringMeshError('Surface paint requires a nondegenerate metric domain')
    return entity, part, original, document, bounds


def apply_surface_strokes(source, root, requests):
    """Return one source proposal only after every stroke and target passes.

    No mesh, texture, domain, action record or other file is written here. The
    enclosing AuthoringSession remains the source/checkpoint publisher.
    """
    from .surface_paint import apply_stroke_operations, preflight_surface_paint_material
    requests = validate_surface_stroke_requests(requests)
    proposal = copy.deepcopy(source)
    groups = {}
    for request in requests:
        entity, part, original, document, bounds = _domain(
            proposal, root, request['entity_id'], request.get('part_id'))
        if (request['domain_id'] != document['domain_id'] or
                request['expected_domain_sha256'] != part['surface_domain']['sha256']):
            raise AuthoringMeshError('Surface stroke has a stale or different surface domain')
        key = (entity['id'], part.get('id'))
        if key not in groups:
            bindings = _bindings(entity)
            binding = next((value for value in bindings if value['part_id'] == part.get('id')), None)
            if binding is not None and binding['domain_id'] != document['domain_id']:
                raise AuthoringMeshError('Retained stroke stack belongs to a different surface domain')
            groups[key] = {'entity': entity, 'part': part, 'original': original,
                           'domain': document, 'bounds': bounds,
                           'before': copy.deepcopy(binding['strokes']) if binding else [],
                           'strokes': copy.deepcopy(binding['strokes']) if binding else [], 'operations': []}
        group = groups[key]
        operation = {name: copy.deepcopy(request[name]) for name in ('op', 'stroke', 'stroke_id') if name in request}
        group['strokes'] = apply_stroke_operations(group['strokes'], [operation])
        group['operations'].append(operation)
    # All lists are prepared first. Unsupported mappings or malformed later
    # targets therefore cannot partially publish even an in-memory source edit.
    measurements = []
    for (entity_id, part_id), group in groups.items():
        material_id = effective_material_id(group['entity'], group['part']) or 'default'
        material = proposal.get('materials', {}).get(material_id)
        if material is None:
            raise AuthoringMeshError('Surface paint refers to a missing effective material')
        from .material_coordinates import paint_coordinate_map
        coordinate_map = paint_coordinate_map(proposal, root, entity_id, part_id)
        preflight = (preflight_surface_paint_material(material, root, group['strokes'],
                         group['domain']['domain_id'], group['bounds'], coordinate_map=coordinate_map) if group['strokes'] else None)
        _stable_input(root, group['original'])
        measurements.append({'operation': 'surface_strokes', 'entity_id': entity_id, 'part_id': part_id,
            'domain_id': group['domain']['domain_id'], 'surface_domain': copy.deepcopy(group['part']['surface_domain']),
            'source_material_id': material_id, 'source_mesh': _mesh_ref(group['original']),
            'stroke_count_before': len(group['before']), 'stroke_count_after': len(group['strokes']),
            'operations': [operation['op'] for operation in group['operations']],
            'stack_sha256': digest(group['strokes']), 'geometry_unchanged': True,
            'source_material_unchanged': True, 'material_preflight': preflight,
            'scope': 'Retained metric chart strokes; rendered appearance is checked by the actual consumer'})
    for group in groups.values():
        entity, part = group['entity'], group['part']
        bindings = _bindings(entity)
        index = next((index for index, binding in enumerate(bindings) if binding['part_id'] == part.get('id')), None)
        if group['strokes']:
            value = {'part_id': part.get('id'), 'domain_id': group['domain']['domain_id'],
                     'strokes': copy.deepcopy(group['strokes'])}
            if index is None:
                bindings.append(value)
            else:
                bindings[index] = value
        elif index is not None:
            bindings.pop(index)
        if len(bindings) > MAX_PART_BINDINGS:
            raise AuthoringMeshError('Surface paint exceeds its bounded active part profile')
        params = entity.setdefault('params', {})
        if bindings:
            params['surface_paint'] = {'schema': SCHEMA, 'parts': bindings}
        else:
            params.pop('surface_paint', None)
    return {'source': proposal, 'measurements': measurements}


def compile_surface_paint(snapshot, source, root):
    """Compile stroke stacks after field materials and isolate each active part."""
    from .surface_paint import preflight_surface_paint_material, bake_surface_paint_material
    compiled = {entity['id']: entity for entity in snapshot.get('entities', [])}
    jobs = []
    for authored in source.get('entities', []):
        bindings = _bindings(authored)
        for binding in bindings:
            _, original_part, original, document, bounds = _domain(
                source, root, authored['id'], binding['part_id'])
            if binding['domain_id'] != document['domain_id']:
                raise AuthoringMeshError('Retained stroke stack belongs to a different surface domain')
            entity = compiled.get(authored['id'])
            if entity is None:
                raise AuthoringMeshError('Compiled stroke stack lost its entity owner')
            parts = active_geometry_parts(entity)
            source_parts = active_geometry_parts(authored)
            if len(source_parts) == len(parts) == 1:
                part = parts[0]
            else:
                matches = [part for part in parts if part.get('id') == original_part.get('id')]
                if original_part.get('id') is None or len(matches) != 1:
                    raise AuthoringMeshError('Compiled stroke stack lost its stable part identity')
                part = matches[0]
            material_id = effective_material_id(entity, part) or 'default'
            material = snapshot.get('materials', {}).get(material_id)
            if material is None:
                raise AuthoringMeshError('Compiled surface paint refers to a missing effective material')
            from .material_coordinates import paint_coordinate_map
            coordinate_map = paint_coordinate_map(source, root, authored['id'], binding['part_id'])
            preflight_surface_paint_material(material, root, binding['strokes'], document['domain_id'], bounds,
                                             coordinate_map=coordinate_map)
            _stable_input(root, original)
            jobs.append((entity, part, binding, document, bounds, material_id, copy.deepcopy(material), coordinate_map))
    reports = []
    for entity, part, binding, document, bounds, material_id, material, coordinate_map in jobs:
        outcome = bake_surface_paint_material(material, root, binding['strokes'], document['domain_id'], bounds,
                                              coordinate_map=coordinate_map)
        # The core owns the derived ID and its manifest association. The
        # finished material and its field-backed input are never renamed.
        derived_id = outcome['material']['id']
        if derived_id in snapshot['materials'] and snapshot['materials'][derived_id] != outcome['material']:
            raise AuthoringMeshError('Derived surface material identity collides with another material')
        snapshot['materials'][derived_id] = outcome['material']
        geometry = entity.get('geometry', {})
        if geometry.get('parts') and geometry.get('render_parts') is not False:
            part['material'] = derived_id
        else:
            entity['material'] = derived_id
        reports.append({'entity_id': entity['id'], 'part_id': binding['part_id'], 'type': 'surface_paint',
                        'status': 'pass', 'domain_id': document['domain_id'],
                        'source_material_id': material_id, 'compiled_material_id': derived_id,
                        'stroke_count': len(binding['strokes']), 'manifest': outcome['manifest_ref'],
                        'cache_hit': outcome['cache_hit']})
    return reports
