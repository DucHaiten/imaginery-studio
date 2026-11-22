"""Finite single-field source interventions shared by probes and repair dispatch.

The intervention contains no evaluator answer. It names an existing source
property and is translated to the ordinary Store/Authoring mutation, never to
an alternate scene representation.
"""
from __future__ import annotations

import copy
import math

from .store import merge_dict, validate_source


TRANSFORMS = frozenset({'position', 'rotation', 'scale'})
MATERIAL_FIELDS = frozenset({'base_color', 'roughness', 'metallic', 'ior',
    'clearcoat', 'anisotropic', 'sheen', 'opacity', 'transmission', 'emission_strength'})
LIGHT_FIELDS = frozenset({'position', 'rotation', 'color', 'intensity', 'size'})
PRIMITIVE_FIELDS = {
    'box': {'params.size': 3}, 'sphere': {'params.radius': 0},
    'cylinder': {'params.radius': 0, 'params.length': 0},
    'rectangle': {'params.size': 2}, 'disk': {'params.radius': 0},
}


def _number(value, name, low=None, high=None, strict=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(name + ' must be finite')
    if low is not None and (value <= low if strict else value < low):
        raise ValueError(name + ' is below its admitted domain')
    if high is not None and value > high:
        raise ValueError(name + ' is above its admitted domain')
    return float(value)


def _vector(value, name, count=3, low=None, high=None, strict=False):
    if not isinstance(value, list) or len(value) != count:
        raise ValueError(name + ' must contain ' + str(count) + ' coordinates')
    return [_number(v, name, low, high, strict) for v in value]


def field_value(value, field):
    for part in field.split('.'):
        if not isinstance(value, dict) or part not in value:
            raise ValueError('Intervention field is absent from the retained source: ' + field)
        value = value[part]
    return value


def nested_patch(field, value):
    result = copy.deepcopy(value)
    for part in reversed(field.split('.')):
        result = {part: result}
    return result


def normalize_patch(source, patch):
    if not isinstance(patch, dict):
        raise ValueError('An intervention must be an object')
    if set(patch) == {'entity_id', 'field', 'value'}:
        if patch['field'] not in TRANSFORMS:
            raise ValueError('Legacy intervention changes exactly one admitted entity transform field')
        target = 'entity:' + str(patch['entity_id'])
    elif set(patch) == {'target', 'field', 'value'}:
        target = patch['target']
    else:
        raise ValueError('An intervention changes exactly one admitted source field')
    if not isinstance(target, str) or ':' not in target:
        raise ValueError('Intervention needs a stable source target')
    kind, identity = target.split(':', 1)
    field = patch['field']
    if not identity or not isinstance(field, str):
        raise ValueError('Intervention needs a stable target and field')
    if kind == 'entity':
        matches = [e for e in source['entities'] if e['id'] == identity]
        if len(matches) != 1:
            raise ValueError('Intervention entity is absent from the retained source')
        obj = matches[0]
        if field in TRANSFORMS:
            value = _vector(patch['value'], field, low=0.000001 if field == 'scale' else None)
        elif field in PRIMITIVE_FIELDS.get(obj['kind'], {}):
            if obj.get('geometry', {}).get('path') or obj.get('geometry', {}).get('parts'):
                raise ValueError('A retained mesh owns this geometry; primitive parameters cannot replace its edits')
            count = PRIMITIVE_FIELDS[obj['kind']][field]
            value = (_vector(patch['value'], field, count, low=0, strict=True) if count
                     else _number(patch['value'], field, low=0, strict=True))
        else:
            raise ValueError('Entity field is outside the admitted intervention profile')
    elif kind == 'material':
        if identity not in source['materials']:
            raise ValueError('Intervention material is absent from the retained source')
        obj = source['materials'][identity]
        if field not in MATERIAL_FIELDS:
            raise ValueError('Material field is outside the admitted intervention profile')
        if field == 'base_color':
            value = _vector(patch['value'], field, low=0, high=1)
        elif field == 'emission_strength':
            value = _number(patch['value'], field, 0)
        elif field == 'ior':
            value = _number(patch['value'], field, 1.00001, 10)
        else:
            value = _number(patch['value'], field, 0, 1)
    elif kind == 'light':
        matches = [l for l in source.get('lights', []) if l['id'] == identity]
        if len(matches) != 1:
            raise ValueError('Intervention light is absent from the retained source')
        obj = matches[0]
        if field not in LIGHT_FIELDS:
            raise ValueError('Light field is outside the admitted intervention profile')
        if field == 'intensity':
            value = _number(patch['value'], field, 0)
        elif field == 'size':
            if obj.get('type') != 'area':
                raise ValueError('Only area lights consume an emitter size')
            value = _vector(patch['value'], field, 2, low=0, strict=True)
        else:
            value = _vector(patch['value'], field, low=0 if field == 'color' else None)
    else:
        raise ValueError('Unsupported intervention target')
    before = field_value(obj, field)
    if before == value:
        raise ValueError('Intervention has no source effect')
    return {'target': target, 'field': field, 'value': value}


def patch_operation(source, patch):
    normalized = normalize_patch(source, patch)
    kind, identity = normalized['target'].split(':', 1)
    return {'operation': kind + '.update',
            'args': {'id': identity, 'patch': nested_patch(normalized['field'], normalized['value'])}}


def apply_intervention(source, patch):
    normalized = normalize_patch(source, patch)
    kind, identity = normalized['target'].split(':', 1)
    if kind == 'material':
        target = source['materials'][identity]
    else:
        target = next(row for row in source['entities' if kind == 'entity' else 'lights'] if row['id'] == identity)
    merge_dict(target, nested_patch(normalized['field'], normalized['value']))
    from .bindings import resolve_opening_bindings
    resolve_opening_bindings(source)
    validate_source(source)
    return normalized
