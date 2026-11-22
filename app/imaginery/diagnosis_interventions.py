"""Finite single-field source interventions shared by probes and repair dispatch.

The intervention contains no evaluator answer. It names an existing source
property and is translated to the ordinary Store/Authoring mutation, never to
an alternate scene representation.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import re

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
MESH_FIELDS = frozenset({'geometry.vertices', 'geometry.uv', 'geometry.uv_atlas'})


class InterventionEnvelopeError(ValueError):
    """Only source-independent intervention shape is invalid."""

    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def parse_patch_envelope(patch):
    """Read one target and field without looking up a source or opening assets.

    Admission of the field/value for the actual entity, material or light stays
    in normalize_patch, including all mesh identity and effective-change checks.
    """
    if not isinstance(patch, dict):
        raise InterventionEnvelopeError('patch_object', 'An intervention must be an object')
    legacy = set(patch) == {'entity_id', 'field', 'value'}
    if legacy:
        target = 'entity:' + str(patch['entity_id'])
    elif set(patch) == {'target', 'field', 'value'}:
        target = patch['target']
    else:
        raise InterventionEnvelopeError('patch_fields', 'An intervention changes exactly one admitted source field')
    if not isinstance(target, str) or ':' not in target:
        raise InterventionEnvelopeError('patch_target', 'Intervention needs a stable source target')
    kind, identity = target.split(':', 1)
    field = patch['field']
    if not identity or not isinstance(field, str):
        raise InterventionEnvelopeError('patch_identity', 'Intervention needs a stable target and field')
    if legacy and field not in TRANSFORMS:
        raise InterventionEnvelopeError('legacy_field', 'Legacy intervention changes exactly one admitted entity transform field')
    if kind not in {'entity', 'material', 'light'}:
        raise InterventionEnvelopeError('patch_target', 'Unsupported intervention target')
    return target, kind, identity, field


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


def _mesh_value(source, identity, field, supplied, root):
    """Canonicalize an exact retained-surface edit without creating any asset."""
    import numpy as np
    from .authoring_geometry import _indices
    from .authoring_uv import retained_surface
    if root is None:
        raise ValueError('Mesh interventions require their retained project root')
    if not isinstance(supplied, dict):
        raise ValueError('Mesh intervention value must be an explicit edit object')
    common = {'part_id', 'expected_mesh_sha256'}
    allowed = common | ({'padding'} if field == 'geometry.uv_atlas' else
                        {'vertex_indices', 'protected_vertex_indices', 'positions_m' if field == 'geometry.vertices' else 'uv'})
    if set(supplied) - allowed:
        raise ValueError('Mesh intervention contains an unsupported edit field')
    expected = supplied.get('expected_mesh_sha256')
    if not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected):
        raise ValueError('Mesh intervention requires the exact expected_mesh_sha256')
    _, part, arrays = retained_surface(source, root, identity, supplied.get('part_id'), expected)
    result = {'part_id': part.get('id'), 'expected_mesh_sha256': expected}
    if field == 'geometry.uv_atlas':
        if len(arrays['vertices']) > 200000 or len(arrays['faces']) > 400000:
            raise ValueError('The admitted UV atlas profile is bounded to 200000 vertices and 400000 triangles')
        padding = _number(supplied.get('padding', .01), 'atlas padding', 0)
        if padding >= .15:
            raise ValueError('Atlas padding must be below 0.15')
        result['padding'] = padding
        return result
    indices = _indices(supplied.get('vertex_indices'), len(arrays['vertices']), 'vertex_indices')
    if len(indices) > 4096:
        raise ValueError('Mesh interventions cannot exceed 4096 selected vertices')
    key, count = ('positions_m', 3) if field == 'geometry.vertices' else ('uv', 2)
    value = supplied.get(key)
    if not isinstance(value, list) or len(value) != len(indices):
        raise ValueError(key + ' must match the selected vertices')
    values = [_vector(row, key, count) for row in value]
    with np.errstate(over='ignore', invalid='ignore'):
        values = np.asarray(values, dtype=np.float32)
    if not np.isfinite(values).all():
        raise ValueError(key + ' must fit finite Float32 coordinates')
    original = arrays['vertices'] if field == 'geometry.vertices' else arrays['uv']
    if original is None:
        raise ValueError('UV interventions require an existing per-vertex UV array')
    changed = np.any(values != original[indices], axis=1)
    indices, values = indices[changed], values[changed]
    if not len(indices):
        raise ValueError('Mesh intervention has no Float32 source effect')
    protected = supplied.get('protected_vertex_indices', [])
    if not isinstance(protected, list):
        raise ValueError('protected_vertex_indices must be a list')
    if protected and np.intersect1d(indices, _indices(protected, len(original), 'protected_vertex_indices')).size:
        raise ValueError('Mesh intervention changes a protected vertex')
    # All unselected values are intrinsically kept by the ordinary writers.
    # A redundant protected mask or no-op row must not relabel one experiment.
    order = np.argsort(indices, kind='stable')
    result.update(vertex_indices=indices[order].tolist(), **{key: values[order].astype(float).tolist()})
    return result


def normalize_patch(source, patch, *, root=None):
    target, kind, identity, field = parse_patch_envelope(patch)
    if kind == 'entity':
        matches = [e for e in source['entities'] if e['id'] == identity]
        if len(matches) != 1:
            raise ValueError('Intervention entity is absent from the retained source')
        obj = matches[0]
        if field in MESH_FIELDS:
            value = _mesh_value(source, identity, field, patch['value'], root)
            return {'target': target, 'field': field, 'value': value}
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


def patch_operation(source, patch, *, root=None):
    normalized = normalize_patch(source, patch, root=root)
    kind, identity = normalized['target'].split(':', 1)
    if normalized['field'] in MESH_FIELDS:
        field = {'geometry.vertices': 'geometry_edits', 'geometry.uv': 'uv_edits',
                 'geometry.uv_atlas': 'uv_atlas'}[normalized['field']]
        return {'operation': 'authoring.edit', 'args': {field: [{'entity_id': identity, **normalized['value']}]}}
    return {'operation': kind + '.update',
            'args': {'id': identity, 'patch': nested_patch(normalized['field'], normalized['value'])}}


def apply_intervention(source, patch, *, root=None):
    normalized = normalize_patch(source, patch, root=root)
    kind, identity = normalized['target'].split(':', 1)
    if normalized['field'] in MESH_FIELDS:
        from .authoring_geometry import apply_mesh_edits
        from .authoring_uv import apply_uv_atlas, apply_uv_edits
        writer = {'geometry.vertices': apply_mesh_edits, 'geometry.uv': apply_uv_edits,
                  'geometry.uv_atlas': apply_uv_atlas}[normalized['field']]
        outcome = writer(source, root, [{'entity_id': identity, **normalized['value']}])
        source.clear(); source.update(outcome['source'])
        validate_source(source)
        return normalized
    if kind == 'material':
        target = source['materials'][identity]
    else:
        target = next(row for row in source['entities' if kind == 'entity' else 'lights'] if row['id'] == identity)
    merge_dict(target, nested_patch(normalized['field'], normalized['value']))
    from .bindings import resolve_opening_bindings
    resolve_opening_bindings(source)
    validate_source(source)
    return normalized


def canonical_intervention_source_hash(source, root):
    """Hash the full source and actual dependency bytes independent of relocation.

    Existing dependency discovery and relocation semantics define exactly which
    strings are consumed paths. All other source fields remain in the hash. A
    deterministic virtual slot preserves every dependency and alias while the
    relocation planner rewrites embedded file relationships and hash fields in
    memory. No output is materialized by this function.
    """
    from .provenance import DependencyClosure, RelocationPlan
    from .store import digest
    canonical = json.loads(json.dumps(source, sort_keys=True, allow_nan=False))
    closure = DependencyClosure(canonical, root)
    virtual = Path(Path(root).resolve().anchor) / '__imaginery_diagnosis_identity__'
    mapping = {key: virtual / ('dependency-' + str(index).zfill(8) + Path(key).suffix.lower())
               for index, key in enumerate(closure.records)}
    plan = RelocationPlan(closure, mapping, relative_to=virtual)
    rewritten = plan.rewrite(canonical)
    payloads = []
    for key, path in mapping.items():
        payload = plan.payload(key)
        payloads.append({'slot': path.name, 'bytes': len(payload), 'sha256': hashlib.sha256(payload).hexdigest()})
    closure.verify_originals()
    return digest({'source': rewritten, 'dependencies': payloads})
