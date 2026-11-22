"""Declarative structured assets on the ordinary retained-mesh source path.

Each part is a real editable PLY, not a preview proxy. Stages add parts and
consume explicitly declared parent geometry. Bounds attachments read the live
edited parent mesh. A changed attachment moves only its generated placement;
hand-authored mesh bytes, material overrides and local transform deltas survive.
AuthoringSession remains the sole publisher and spatial/ownership authority.
"""
from __future__ import annotations

import copy
import math
from pathlib import Path
import re

import numpy as np

from .authoring_geometry import _owner_check, _persist, _read
from .meshes import active_geometry_parts, primitive_mesh_arrays, rounded_box, validate_mesh_arrays
from .physics import matrix
from .store import digest, validate_source


SCHEMA = 'imaginery.asset-authoring.v051'
VERSION = 1
IMPLEMENTATION_MODULES = ('authoring_geometry', 'authoring_relations', 'authoring_topology',
                          'authoring_uv', 'geometry_v050', 'reconstruction_surface',
                          'surface_domain', 'meshes', 'physics', 'store')
MAX_PARTS = 128
_DEFAULT_MATERIAL = {'type': 'principled', 'base_color': [.5, .5, .5], 'roughness': .5,
                     'metallic': 0, 'ior': 1.5, 'clearcoat': 0, 'anisotropic': 0,
                     'sheen': 0, 'opacity': 1, 'transmission': 0, 'textures': {}, 'fields': {}}


def _number(value, name, *, lower=None, upper=None, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(name + ' must be a finite number')
    value = float(value)
    if positive and value <= 0 or lower is not None and value < lower or upper is not None and value > upper:
        raise ValueError(name + ' is outside its admitted range')
    return value


def _vector(value, name, *, length=3, **limits):
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise ValueError(name + ' must contain ' + str(length) + ' numbers')
    return [_number(x, name, **limits) for x in value]


def _id(value, name):
    if not isinstance(value, str) or re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,47}', value) is None:
        raise ValueError(name + ' must be a stable identifier of at most 48 characters')
    return value


def _count(value, name, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(name + ' must be an integer in its admitted range')
    return value


def _shape(value):
    if not isinstance(value, dict):
        raise ValueError('Each asset part requires a typed shape')
    shape = copy.deepcopy(value);kind = shape.get('kind')
    allowed = {'box': {'size_m'}, 'rounded_box': {'size_m', 'radius_m', 'segments'},
               'sphere': {'radius_m', 'segments', 'rings'},
               'cylinder': {'radius_m', 'length_m', 'segments'},
               'lathe': {'profile_m', 'closed_profile', 'segments'}}
    if kind not in allowed or set(shape) - allowed[kind] - {'kind'}:
        raise ValueError('Unsupported asset shape or shape field')
    if kind in {'box', 'rounded_box'}:
        shape['size_m'] = _vector(shape.get('size_m'), 'shape.size_m', lower=.000001, upper=1000)
    if kind == 'rounded_box':
        shape['radius_m'] = _number(shape.get('radius_m'), 'shape.radius_m', positive=True)
        if shape['radius_m'] > min(shape['size_m']) * .475:
            raise ValueError('Rounded-box radius cannot exceed 95 percent of the smallest half dimension')
        shape['segments'] = _count(shape.get('segments', 3), 'shape.segments', 1, 16)
    if kind in {'sphere', 'cylinder'}:
        shape['radius_m'] = _number(shape.get('radius_m'), 'shape.radius_m', lower=.000001, upper=1000)
    if kind == 'cylinder':
        shape['length_m'] = _number(shape.get('length_m'), 'shape.length_m', lower=.000001, upper=1000)
    if kind in {'sphere', 'cylinder', 'lathe'}:
        shape['segments'] = _count(shape.get('segments', 48), 'shape.segments', 8, 256)
    if kind == 'sphere':
        shape['rings'] = _count(shape.get('rings', 24), 'shape.rings', 4, 128)
    if kind == 'lathe':
        profile = shape.get('profile_m')
        closed = shape.get('closed_profile', False)
        if type(closed) is not bool or not isinstance(profile, list) or not (3 if closed else 2) <= len(profile) <= 128:
            raise ValueError('Lathe needs 2 to 128 radius/height points, or at least 3 for a closed profile')
        profile = [_vector(p, 'shape.profile_m', length=2, lower=-1000, upper=1000) for p in profile]
        if any(p[0] < .000001 for p in profile) or len({tuple(p) for p in profile}) != len(profile):
            raise ValueError('Lathe radii must be positive and profile points distinct')
        if closed:
            _simple_profile(profile)
            area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(profile, profile[1:] + profile[:1]))
            if abs(area) <= .000000000001:
                raise ValueError('Closed lathe profile must enclose a measurable area')
            if area < 0:
                profile.reverse()
        elif any(b[1] <= a[1] for a, b in zip(profile, profile[1:])):
            raise ValueError('Open capped lathe profile heights must increase strictly')
        shape.update(profile_m=profile, closed_profile=closed)
    return shape


def _simple_profile(points):
    """Reject crossed/touching nonadjacent edges before revolving a profile."""
    def cross(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    def between(a, b, c):
        return all(min(a[k], b[k]) <= c[k] <= max(a[k], b[k]) for k in (0, 1))
    n = len(points)
    for i in range(n):
        a, b = points[i], points[(i + 1) % n]
        for j in range(i + 1, n):
            if j in {i, (i + 1) % n} or (j + 1) % n == i:
                continue
            c, d = points[j], points[(j + 1) % n]
            values = [cross(a, b, c), cross(a, b, d), cross(c, d, a), cross(c, d, b)]
            if values[0] * values[1] < 0 and values[2] * values[3] < 0 or any(
                    v == 0 and between(*edge) for v, edge in zip(values, [(a, b, c), (a, b, d), (c, d, a), (c, d, b)])):
                raise ValueError('Closed lathe profile has intersecting or touching nonadjacent edges')


def _materials(values, prefix):
    if not isinstance(values, dict) or len(values) > 64:
        raise ValueError('Asset materials must be an object with at most 64 definitions')
    result = {}
    scalar = {'roughness', 'metallic', 'clearcoat', 'anisotropic', 'sheen', 'opacity', 'transmission'}
    for name, fields in values.items():
        _id(name, 'material ID')
        if not isinstance(fields, dict) or set(fields) - scalar - {'base_color', 'ior', 'emission_color', 'emission_strength', 'name'}:
            raise ValueError('Unknown asset material field')
        material = copy.deepcopy(_DEFAULT_MATERIAL)
        for key, value in fields.items():
            if key in scalar:
                material[key] = _number(value, key, lower=0, upper=1)
            elif key in {'base_color', 'emission_color'}:
                material[key] = _vector(value, key, lower=0, upper=1)
            elif key == 'ior':
                material[key] = _number(value, key, lower=1.00001, upper=10)
            elif key == 'emission_strength':
                material[key] = _number(value, key, lower=0)
            elif not isinstance(value, str) or not value:
                raise ValueError('Material name must be a nonempty string')
            else:
                material[key] = value
        material['id'] = prefix + '-material-' + name
        material.setdefault('name', name)
        result[name] = material
    return result


def _configuration(args, source):
    allowed = {'recipe', 'prefix', 'name', 'materials', 'stages', 'parts', 'lights', 'spatial_relations', 'adopt_existing'}
    if not isinstance(args, dict) or set(args) - allowed or args.get('recipe') != 'asset':
        raise ValueError('Unknown structured asset arguments')
    adopt = args.get('adopt_existing', False)
    if type(adopt) is not bool:
        raise ValueError('adopt_existing must be an explicit boolean')
    prefix = _id(args.get('prefix', 'asset'), 'asset prefix')
    stages = args.get('stages', ['blockout', 'structure', 'detail'])
    if not isinstance(stages, list) or not 1 <= len(stages) <= 8 or len(set(stages)) != len(stages):
        raise ValueError('Asset stages must contain one to eight unique stage IDs')
    for stage in stages:
        _id(stage, 'stage')
    raw_parts = args.get('parts')
    if not isinstance(raw_parts, list) or not 1 <= len(raw_parts) <= MAX_PARTS:
        raise ValueError('Structured assets require one to 128 parts')
    materials = _materials(args.get('materials', {}), prefix)
    parts = []
    for row in raw_parts:
        if not isinstance(row, dict) or set(row) - {'id', 'name', 'stage', 'shape', 'material', 'position_m', 'rotation_deg', 'attach', 'tags'}:
            raise ValueError('Unknown asset part field')
        part = {'id': _id(row.get('id'), 'part ID'), 'stage': row.get('stage', stages[0]),
                'shape': _shape(row.get('shape')), 'material': row.get('material', 'default'),
                'position_m': _vector(row.get('position_m', [0, 0, 0]), 'part.position_m'),
                'rotation_deg': _vector(row.get('rotation_deg', [0, 0, 0]), 'part.rotation_deg')}
        if part['stage'] not in stages or not isinstance(part['material'], str):
            raise ValueError('Part stage/material is not declared')
        if part['material'] not in materials and part['material'] not in source.get('materials', {}):
            raise ValueError('Part material is not an asset definition or an existing source material')
        part['name'] = row.get('name', part['id'].replace('-', ' ').title())
        if not isinstance(part['name'], str) or not part['name']:
            raise ValueError('Part name must be a nonempty string')
        tags = row.get('tags', [])
        if not isinstance(tags, list) or any(not isinstance(x, str) or not x for x in tags) or len(set(tags)) != len(tags):
            raise ValueError('Part tags must be unique nonempty strings')
        part['tags'] = copy.deepcopy(tags)
        if 'attach' in row:
            attach = row['attach']
            if not isinstance(attach, dict) or set(attach) - {'part', 'anchor', 'self_anchor', 'offset_m'}:
                raise ValueError('Unknown asset attachment field')
            part['attach'] = {'part': _id(attach.get('part'), 'attachment target'),
                'anchor': _vector(attach.get('anchor', [0, 0, 0]), 'attachment.anchor', lower=-1, upper=1),
                'self_anchor': _vector(attach.get('self_anchor', [0, 0, 0]), 'attachment.self_anchor', lower=-1, upper=1),
                'offset_m': _vector(attach.get('offset_m', [0, 0, 0]), 'attachment.offset_m')}
        parts.append(part)
    by_id = {part['id']: part for part in parts}
    if len(by_id) != len(parts):
        raise ValueError('Asset part IDs must be unique')
    for part in parts:
        if 'attach' in part:
            target = by_id.get(part['attach']['part'])
            if target is None or stages.index(target['stage']) >= stages.index(part['stage']):
                raise ValueError('Attachments must name a part produced in an earlier stage')
    lights = []
    light_rows = args.get('lights', [])
    if not isinstance(light_rows, list) or len(light_rows) > 16:
        raise ValueError('An asset supports at most sixteen declared lights')
    for row in light_rows:
        if not isinstance(row, dict) or set(row) - {'id', 'type', 'position_m', 'rotation_deg', 'color', 'intensity', 'size_m'}:
            raise ValueError('Unknown asset light field')
        light = {'id': prefix + '-' + _id(row.get('id'), 'light ID'), 'type': row.get('type', 'point'),
                 'enabled': True, 'position': _vector(row.get('position_m'), 'light.position_m'),
                 'rotation': _vector(row.get('rotation_deg', [0, 0, 0]), 'light.rotation_deg'),
                 'color': _vector(row.get('color', [1, 1, 1]), 'light.color', lower=0, upper=1),
                 'intensity': _number(row.get('intensity'), 'light.intensity', lower=0)}
        if light['type'] not in {'point', 'area'}:
            raise ValueError('Asset lights support point or area sources')
        if 'size_m' in row:
            if light['type'] != 'area':
                raise ValueError('Only area lights have a size')
            light['size'] = _vector(row['size_m'], 'light.size_m', length=2, positive=True)
        elif light['type'] == 'area':
            light['size'] = [1, 1]
        lights.append(light)
    ids = [prefix + '-' + p['id'] for p in parts] + [l['id'] for l in lights]
    existing = {e['id'] for e in source['entities']} | {l['id'] for l in source.get('lights', [])}
    if len(set(ids)) != len(ids) or not adopt and existing & set(ids):
        raise ValueError('Asset instance IDs collide; choose a distinct prefix')
    if not adopt and {m['id'] for m in materials.values()} & set(source.get('materials', {})):
        raise ValueError('Asset material IDs already exist; choose a distinct prefix')
    if adopt:
        _adopt_retained(source, prefix, parts, materials, lights)
    name = args.get('name', prefix)
    if not isinstance(name, str) or not name:
        raise ValueError('Asset name must be a nonempty string')
    relations = args.get('spatial_relations', [])
    if not isinstance(relations, list):
        raise ValueError('Asset spatial_relations must be an explicit relation list')
    return {'prefix': prefix, 'name': name, 'stages': [s for s in stages if any(p['stage'] == s for p in parts)],
            'materials': materials, 'parts': parts, 'lights': lights, 'spatial_relations': copy.deepcopy(relations),
            'adopt_existing': adopt}


def _retained_part(source, entity, part, prefix, *, root=None):
    """Admit one declared rigid owner without rewriting its retained source."""
    eid = prefix + '-' + part['id']
    params = entity.get('params', {})
    owner = params.get('asset_authoring', {})
    if (entity.get('id') != eid or entity.get('kind') != 'mesh' or not isinstance(owner, dict) or
            owner.get('schema') != SCHEMA or type(owner.get('version')) is not int or owner['version'] != VERSION or
            owner.get('part_id') != part['id']):
        raise ValueError('Adoption requires the declared retained asset owner for ' + eid)
    _owner_check(source, entity)
    if params.get('source_mesh') or params.get('import'):
        raise ValueError('Adoption cannot replace an inline or imported geometry owner for ' + eid)
    _shape(owner.get('shape'))
    if not isinstance(owner.get('spec_sha256'), str) or re.fullmatch(r'[0-9a-f]{64}', owner['spec_sha256']) is None:
        raise ValueError('Adoption requires a retained asset specification identity for ' + eid)
    generated = owner.get('generated_transform')
    expected_parent = prefix + '-' + part['attach']['part'] if 'attach' in part else None
    if not isinstance(generated, dict) or 'parent' not in generated or generated['parent'] != expected_parent:
        raise ValueError('Adoption attachment ownership differs for ' + eid)
    for field in ('position', 'rotation', 'scale'):
        _vector(generated.get(field), 'retained generated ' + field, positive=field == 'scale')
    material = source.get('materials', {}).get(entity.get('material'))
    if not isinstance(material, dict) or material.get('id') != entity.get('material'):
        raise ValueError('Adoption requires the retained part material for ' + eid)
    for label, geometry in (('geometry', entity.get('geometry')), ('baseline', owner.get('baseline_geometry'))):
        if (not isinstance(geometry, dict) or geometry.get('parts') or geometry.get('import_record') or
                geometry.get('id') != part['id'] or geometry.get('source_entity_id') != eid or
                geometry.get('format') != 'ply'):
            raise ValueError('Adoption requires matching retained PLY ' + label + ' ownership for ' + eid)
        name, sha = geometry.get('path'), geometry.get('artifact_sha256')
        if (not isinstance(name, str) or not name or Path(name).is_absolute() or '..' in Path(name).parts or
                Path(name).suffix.lower() != '.ply' or not isinstance(sha, str) or re.fullmatch(r'[0-9a-f]{64}', sha) is None):
            raise ValueError('Adoption requires a retained PLY ' + label + ' path and byte identity for ' + eid)
        if root is not None:
            _read(geometry, root)


def _adopt_retained(source, prefix, parts, materials, lights, *, root=None):
    """Explicit adoption requires every declared owner, never a partial collision bypass.

    Portable projects retain these source declarations and mesh dependencies;
    they do not retain a live procedural checkpoint. This validates a fresh
    plan against that source. Execution rechecks the current chunk and bytes
    before generating anything, then uses the same ordinary merge path.
    """
    entities = source.get('entities', []);retained_lights = source.get('lights', [])
    for part in parts:
        eid = prefix + '-' + part['id']
        matches = [entity for entity in entities if entity.get('id') == eid]
        if len(matches) != 1 or any(light.get('id') == eid for light in retained_lights):
            raise ValueError('Adoption requires exactly one retained asset part ' + eid)
        _retained_part(source, matches[0], part, prefix, root=root)
    for material in materials.values():
        retained = source.get('materials', {}).get(material['id'])
        if not isinstance(retained, dict) or retained.get('id') != material['id']:
            raise ValueError('Adoption requires the declared asset material ' + material['id'])
    for light in lights:
        matches = [item for item in retained_lights if item.get('id') == light['id']]
        if (len(matches) != 1 or any(entity.get('id') == light['id'] for entity in entities) or
                matches[0].get('type') != light['type']):
            raise ValueError('Adoption requires the declared asset light owner ' + light['id'])


def build_plan(args, source):
    config = _configuration(args, source)
    prefix = config['prefix'];by_id = {part['id']: part for part in config['parts']};chunks = []
    owned = [prefix + '-' + p['id'] for p in config['parts']]
    from .authoring_relations import validate_relations
    relations = validate_relations(config['spatial_relations'], source, future_entity_ids=owned)
    for index, stage in enumerate(config['stages']):
        parts = [p for p in config['parts'] if p['stage'] == stage]
        parents = {p['attach']['part'] for p in parts if 'attach' in p}
        dependencies = sorted({prefix + ':' + by_id[p]['stage'] for p in parents} |
                              ({prefix + ':' + config['stages'][index - 1]} if index else set()))
        reads = ['/entities/' + prefix + '-' + p + '/' + field for p in parents for field in ('kind', 'geometry')]
        reads += ['/entities/' + prefix + '-' + p['id'] + '/params/asset_authoring/shape' for p in parts]
        if config['adopt_existing']:
            reads += ['/entities/' + prefix + '-' + p['id'] for p in parts]
            reads += ['/materials/' + material['id'] + '/id' for material in config['materials'].values()]
            reads += ['/lights/' + light['id'] for light in config['lights']] if index == 0 else []
        chunks.append({'id': prefix + ':' + stage, 'depends_on': dependencies,
            'reads': sorted(set(reads)),
            'writes': [prefix + '-' + part['id'] for part in parts],
            'light_writes': [l['id'] for l in config['lights']] if index == 0 else [],
            'payload': {'stage': stage, 'prefix': prefix, 'parts': parts,
                        'materials': config['materials'], 'lights': config['lights'] if index == 0 else [],
                        'adopt_existing': config['adopt_existing']}})
    return {'id': prefix + ':structured-asset', 'schema': SCHEMA, 'version': VERSION,
            'name': config['name'], 'owned_entity_ids': owned,
            'owned_light_ids': [l['id'] for l in config['lights']],
            'material_ids': [m['id'] for m in config['materials'].values()], 'initial_relations': relations, 'chunks': chunks}


def _lathe(shape):
    profile = shape['profile_m'];segments = shape['segments'];closed = shape['closed_profile']
    vertices, faces, normals, uv = [], [], [], []
    edges = list(zip(profile, profile[1:] + (profile[:1] if closed else [])))
    distance = 0.0
    for a, b in edges:
        dr, dz = b[0] - a[0], b[1] - a[1];length = math.hypot(dr, dz);start = len(vertices)
        for point, v in ((a, distance), (b, distance + length)):
            for j in range(segments + 1):
                angle = math.tau * (j % segments) / segments;c, s = math.cos(angle), math.sin(angle)
                vertices.append([point[0] * c, point[0] * s, point[1]])
                normals.append([dz * c / length, dz * s / length, -dr / length])
                uv.append([math.tau * point[0] * j / segments, v])
        for j in range(segments):
            a_idx = start + j;b_idx = a_idx + segments + 1
            faces.extend([[a_idx, a_idx + 1, b_idx + 1], [a_idx, b_idx + 1, b_idx]])
        distance += length
    if not closed:
        for point, sign in ((profile[0], -1), (profile[-1], 1)):
            center = len(vertices);vertices.append([0, 0, point[1]]);normals.append([0, 0, sign]);uv.append([0, 0])
            for j in range(segments + 1):
                angle = math.tau * (j % segments) / segments;x, y = point[0] * math.cos(angle), point[0] * math.sin(angle)
                vertices.append([x, y, point[1]]);normals.append([0, 0, sign]);uv.append([x, y])
            for j in range(segments):
                a_idx, b_idx = center + 1 + j, center + 2 + j
                faces.append([center, a_idx, b_idx] if sign > 0 else [center, b_idx, a_idx])
    return vertices, faces, normals, uv


def _arrays(shape):
    kind = shape['kind']
    if kind == 'rounded_box':
        arrays = rounded_box(shape['size_m'], radius=shape['radius_m'], segments=shape['segments'])
    elif kind == 'lathe':
        arrays = _lathe(shape)
    else:
        params = {'size': shape['size_m']} if kind == 'box' else {'radius': shape['radius_m']}
        if kind == 'cylinder':
            params['length'] = shape['length_m']
        arrays = primitive_mesh_arrays(kind, params, segments=shape.get('segments', 48), rings=shape.get('rings', 24))
    return validate_mesh_arrays(*arrays, require_closed=True)


def _geometry(arrays, root, entity_id, part_id):
    path, sha = _persist(arrays, root)
    return {'id': part_id, 'path': path, 'format': 'ply', 'artifact_sha256': sha,
            'source_entity_id': entity_id, 'vertices': len(arrays['vertices']),
            'triangles': len(arrays['faces']), 'bounds': arrays['report']['bounds']}


def _bounds(source, root, entity_id):
    entity = next(e for e in source['entities'] if e['id'] == entity_id)
    parts = active_geometry_parts(entity)
    if entity['kind'] != 'mesh' or len(parts) != 1:
        raise ValueError('Asset attachment requires one retained native mesh parent')
    arrays = _read(parts[0], root)
    return arrays['vertices'].min(axis=0).astype(float), arrays['vertices'].max(axis=0).astype(float)


def _candidate(part, prefix, materials, source, root):
    eid = prefix + '-' + part['id'];arrays = _arrays(part['shape'])
    geometry = _geometry(arrays, root, eid, part['id'])
    position = np.asarray(part['position_m'], dtype=float);parent = None
    if 'attach' in part:
        attach = part['attach'];parent = prefix + '-' + attach['part'];lo, hi = _bounds(source, root, parent)
        own_lo, own_hi = np.asarray(arrays['report']['bounds'], dtype=float)
        own_anchor = (own_lo + own_hi) / 2 + np.asarray(attach['self_anchor']) * (own_hi - own_lo) / 2
        rotated_anchor = matrix({'rotation': part['rotation_deg']})[:3, :3] @ own_anchor
        position += (lo + hi) / 2 + np.asarray(attach['anchor']) * (hi - lo) / 2 + np.asarray(attach['offset_m']) - rotated_anchor
    generated = {'position': position.tolist(), 'rotation': copy.deepcopy(part['rotation_deg']), 'scale': [1, 1, 1], 'parent': parent}
    return {'id': eid, 'name': part['name'], 'kind': 'mesh', 'visible': True, **copy.deepcopy(generated),
        'material': materials.get(part['material'], {}).get('id', part['material']), 'tags': copy.deepcopy(part['tags']),
        'geometry': geometry,
        'params': {'asset_authoring': {'schema': SCHEMA, 'version': VERSION, 'part_id': part['id'],
            'shape': copy.deepcopy(part['shape']), 'baseline_geometry': copy.deepcopy(geometry),
            'generated_transform': generated, 'spec_sha256': digest(part)}}}


def _merge(existing, candidate, root):
    old = existing.get('params', {}).get('asset_authoring', {})
    fresh = candidate['params']['asset_authoring']
    if old.get('schema') != SCHEMA or existing['kind'] != 'mesh':
        raise ValueError('Asset part no longer has its declared retained-mesh ownership')
    baseline = old.get('baseline_geometry', {})
    # Reading the baseline validates its retained byte identity even when the
    # new generation would use the same array shape.
    old_arrays = _read(baseline, root)
    if existing['geometry'].get('authoring', {}).get('topology_refinement') is not None:
        from .authoring_topology import refinement_history
        refinement_history(existing['geometry'], root, entity_id=existing['id'])
    if 'surface_domain' in existing['geometry']:
        from .surface_domain import read_surface_domain
        read_surface_domain(root, existing['geometry']['surface_domain'], entity_id=existing['id'],
            part_id=existing['geometry'].get('id'), mesh_ref={'path': existing['geometry']['path'],
                'sha256': existing['geometry']['artifact_sha256'], 'immutable': True})
    if baseline.get('artifact_sha256') == fresh['baseline_geometry']['artifact_sha256']:
        _read(existing['geometry'], root)
        candidate['geometry'] = copy.deepcopy(existing['geometry'])
        # A portable archive rewrites dependency paths without changing bytes.
        # Keep that validated reference when the baseline itself did not change.
        fresh['baseline_geometry'] = copy.deepcopy(baseline)
    elif existing['geometry'].get('artifact_sha256') == baseline.get('artifact_sha256'):
        # A retained, unedited baseline can be regenerated with a different
        # tessellation. There are no vertex/UV deltas requiring correspondence.
        _read(existing['geometry'], root)
    elif existing['geometry'].get('authoring', {}).get('topology_refinement') is not None:
        from .authoring_topology import replay_refinement_deltas
        replayed = replay_refinement_deltas(existing, baseline, fresh['baseline_geometry'], root)
        candidate['geometry'] = _geometry(replayed['arrays'], root, candidate['id'], fresh['part_id'])
        candidate['geometry']['authoring'] = replayed['authoring']
        replayed['measurement']['output_mesh'] = {
            'path': candidate['geometry']['path'], 'sha256': candidate['geometry']['artifact_sha256'],
            'immutable': True}
        candidate['geometry']['authoring']['topology_replay'] = replayed['measurement']
    else:
        current = _read(existing['geometry'], root);new = _read(candidate['geometry'], root)
        if (current['vertices'].shape != old_arrays['vertices'].shape or new['vertices'].shape != old_arrays['vertices'].shape or
                not np.array_equal(current['faces'], old_arrays['faces']) or not np.array_equal(new['faces'], old_arrays['faces'])):
            raise ValueError('Asset regeneration requires explicit topology correspondence before replacing edited geometry')
        vertices = new['vertices'].astype(float) + current['vertices'].astype(float) - old_arrays['vertices'].astype(float)
        if any(arrays['uv'] is None for arrays in (current, old_arrays, new)):
            raise ValueError('Asset regeneration requires retained UV correspondence')
        uv = new['uv'].astype(float) + current['uv'].astype(float) - old_arrays['uv'].astype(float)
        merged = validate_mesh_arrays(vertices, current['faces'], uv=uv, require_closed=True)
        candidate['geometry'] = _geometry(merged, root, candidate['id'], fresh['part_id'])
    if 'surface_domain' in existing['geometry']:
        # A metric field belongs to its retained surface rows, independently
        # of presentation UV and compatible producer dimension changes.
        from .surface_domain import read_surface_domain
        read_surface_domain(root, existing['geometry']['surface_domain'], entity_id=candidate['id'],
            part_id=candidate['geometry'].get('id'), mesh_ref={'path': candidate['geometry']['path'],
                'sha256': candidate['geometry']['artifact_sha256'], 'immutable': True})
        candidate['geometry']['surface_domain'] = copy.deepcopy(existing['geometry']['surface_domain'])
    generated = old['generated_transform']
    for field in ('position', 'rotation'):
        candidate[field] = (np.asarray(candidate[field]) + np.asarray(existing[field]) - np.asarray(generated[field])).tolist()
    candidate['scale'] = (np.asarray(candidate['scale']) * np.asarray(existing['scale']) / np.asarray(generated['scale'])).tolist()
    if existing.get('parent') != generated.get('parent'):
        candidate['parent'] = existing.get('parent')
    for field in ('name', 'visible', 'material', 'tags'):
        candidate[field] = copy.deepcopy(existing[field])
    for key, value in existing.get('params', {}).items():
        if key != 'asset_authoring':
            candidate['params'][key] = copy.deepcopy(value)
    return candidate


def execute_chunk(chunk, source, root):
    root = Path(root).resolve();payload = chunk['payload'];proposal = copy.deepcopy(source)
    if payload.get('adopt_existing'):
        _adopt_retained(source, payload['prefix'], payload['parts'], payload['materials'], payload['lights'], root=root)
    material_ids = []
    for material in payload['materials'].values():
        if material['id'] not in proposal['materials']:
            proposal['materials'][material['id']] = copy.deepcopy(material);material_ids.append(material['id'])
    changed, preserved, parents = [], [], {}
    for planned_part in payload['parts']:
        part = copy.deepcopy(planned_part)
        existing = next((e for e in proposal['entities'] if e['id'] == payload['prefix'] + '-' + part['id']), None)
        if existing is not None:
            current_shape = existing.get('params', {}).get('asset_authoring', {}).get('shape')
            part['shape'] = _shape(current_shape)
        candidate = _candidate(part, payload['prefix'], payload['materials'], proposal, root)
        if existing is None:
            proposal['entities'].append(candidate);changed.append(candidate['id'])
        else:
            candidate = _merge(existing, candidate, root)
            if candidate == existing:
                preserved.append(candidate['id'])
            else:
                proposal['entities'][proposal['entities'].index(existing)] = candidate;changed.append(candidate['id'])
        if 'attach' in part:
            parent = candidate['params']['asset_authoring']['generated_transform']['parent']
            parents[parent] = copy.deepcopy(next(e for e in source['entities'] if e['id'] == parent)['geometry'])
    for light in payload['lights']:
        if not any(row['id'] == light['id'] for row in proposal['lights']):
            proposal['lights'].append(copy.deepcopy(light))
    validate_source(proposal)
    return {'source': proposal, 'material_ids': material_ids,
            'measurements': {'schema': SCHEMA, 'stage': payload['stage'], 'changed_entity_ids': changed,
                'unchanged_entity_ids': preserved, 'consumed_attachment_geometry': parents,
                'part_count': len(payload['parts']), 'source_units': 'm',
                'scope': 'Retained editable mesh generation and bounds attachment; final appearance requires actual host review'}}
