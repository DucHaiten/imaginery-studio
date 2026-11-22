"""Measure declared spatial relations on the source consumed by authoring.

The caller owns publication and supplies a trusted previous retained report.
These checks concern the explicitly selected geometry, not all scene objects.
Clearance includes closed-shell containment; surface_gap only measures distance
between surfaces and therefore does not establish absence of penetration.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.metadata
import math
from pathlib import Path
import time

import numpy as np

from .meshes import active_geometry_parts, rounded_box, validate_mesh_arrays
from .physics import entity_meshes, scene_transforms
from .store import digest

SCHEMA = 'imaginery.authoring-relations.v051'
MAX_RELATIONS = 128


class _Unavailable(ValueError):
    pass


class _Missing(ValueError):
    pass


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(label + ' must be a nonempty string')
    return value


def _selector(value):
    if not isinstance(value, dict) or set(value) - {'entity_id', 'part_id'}:
        raise ValueError('Relation endpoints require entity_id and an optional part_id')
    result = {'entity_id': _text(value.get('entity_id'), 'entity_id')}
    if 'part_id' in value:
        result['part_id'] = _text(value['part_id'], 'part_id')
    return result


def _normalize(relations):
    if not isinstance(relations, list) or len(relations) > MAX_RELATIONS:
        raise ValueError('spatial_relations must be a list of at most 128 relations')
    output = []; ids = set()
    for relation in relations:
        if not isinstance(relation, dict):
            raise ValueError('Each spatial relation must be an object')
        kind = relation.get('kind')
        if kind not in {'clearance', 'surface_gap', 'swept_clearance'}:
            raise ValueError('Spatial relation kind must be clearance, surface_gap or swept_clearance')
        bound = 'max_m' if kind == 'surface_gap' else 'min_m'
        expected = {'id', 'kind', 'a', 'b', bound} | ({'motion'} if kind == 'swept_clearance' else set())
        if set(relation) != expected:
            raise ValueError('Spatial relation has missing or unsupported fields')
        identity = _text(relation['id'], 'Relation id')
        if identity in ids:
            raise ValueError('Spatial relation ids must be unique')
        ids.add(identity)
        a, b = _selector(relation['a']), _selector(relation['b'])
        if a['entity_id'] == b['entity_id'] and (
                'part_id' not in a or 'part_id' not in b or a['part_id'] == b['part_id']):
            raise ValueError('Relation endpoints overlap the same source geometry')
        value = relation[bound]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError('Relation distance must be a finite number of metres')
        if value < 0 or (kind != 'surface_gap' and value == 0):
            raise ValueError('clearance min_m must be positive; surface_gap max_m must be nonnegative')
        result = {'id': identity, 'kind': kind, 'a': a, 'b': b, bound: float(value)}
        if kind == 'swept_clearance':
            from .authoring_sweep import normalize_motion
            result['motion'] = normalize_motion(relation['motion'])
        output.append(result)
    return output


def _selected(source, selector):
    matches = [e for e in source.get('entities', []) if e.get('id') == selector['entity_id']]
    if len(matches) != 1:
        raise _Missing('Relation entity must identify exactly one source object: ' + selector['entity_id'])
    entity = matches[0]; parts = active_geometry_parts(entity)
    if 'part_id' in selector:
        parts = [p for p in parts if p.get('id') == selector['part_id']]
        if len(parts) != 1:
            raise _Missing('Relation part must identify exactly one active part within its entity')
    return entity, parts


def validate_relations(relations, source, *, future_entity_ids=()):
    """Validate immutable rule syntax and exact source selectors without I/O."""
    normalized = _normalize(relations)
    present = {e['id'] for e in source.get('entities', [])}
    future = set(future_entity_ids)
    for relation in normalized:
        for side in ('a', 'b'):
            if relation[side]['entity_id'] not in present and relation[side]['entity_id'] in future:
                continue
            _selected(source, relation[side])
    return normalized


def _implementation():
    folder = Path(__file__).parent
    files = ('authoring_relations.py', 'authoring_sweep.py', 'physics.py', 'meshes.py', 'geometry_v050.py', 'bindings.py', 'renderer.py')
    versions = {}
    for package in ('numpy', 'scipy', 'trimesh', 'python-fcl', 'mitsuba', 'drjit'):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
    return {'files': {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in files},
            'providers': versions}


def _endpoint(source, root, selector):
    entity, parts = _selected(source, selector)
    entities = {e['id']: e for e in source['entities']}
    ancestry = []; current = entity
    while True:
        if any(row['id'] == current['id'] for row in ancestry):
            raise _Unavailable('Parent cycle in selected geometry')
        ancestry.append({key: copy.deepcopy(current.get(key)) for key in
                         ('id', 'parent', 'position', 'rotation', 'scale', 'visible')})
        parent = current.get('parent')
        if not parent:
            break
        if parent not in entities:
            raise _Unavailable('Selected geometry has a missing parent')
        current = entities[parent]
    subset = {'entities': [entities[row['id']] for row in ancestry]}
    transforms, _ = scene_transforms(subset)
    # Rendering composes ScalarTransform4f matrices, whereas physics uses
    # Float64 matrices. In a translated parent hierarchy the two can differ
    # before any vertex is rounded. Retain the actual native matrix so its
    # discrepancy cannot be mistaken for proven clearance.
    from .renderer import _transform
    native = None
    for row in reversed(ancestry):
        local = _transform(entities[row['id']])
        native = local if native is None else native @ local
    native_transform = np.asarray(native.matrix, dtype=np.float64)
    if not np.isfinite(native_transform).all() or np.linalg.det(native_transform[:3, :3]) == 0:
        raise _Unavailable('Native geometry transform must be finite and nonsingular')
    params = entity.get('params', {})
    if source.get('timeline', {}).get('evaluate', False):
        raise _Unavailable('Active timeline needs an evaluated geometry checkpoint')
    if any(actor.get('entity_id') == entity['id'] for actor in source.get('actors', {}).values()):
        raise _Unavailable('Actor deformation needs an evaluated geometry checkpoint')
    if params.get('geometry_operations'):
        raise _Unavailable('Geometry operations need an evaluated geometry checkpoint')
    if entity['kind'] not in {'mesh', 'box', 'sphere', 'cylinder', 'rectangle', 'disk', 'curves'}:
        raise _Unavailable('Procedural geometry needs an evaluated geometry checkpoint')
    if entity['kind'] == 'curves':
        raise _Unavailable('Native curve geometry has no complete triangle collider')

    footprint = {'selector': selector, 'kind': entity['kind'], 'ancestors': ancestry,
                 'world_transform': transforms[entity['id']].tolist(),
                 'native_world_transform': native_transform.tolist(),
                 'explicit_selection_policy': 'includes hidden and no_collision-tagged geometry',
                 'tags': sorted(entity.get('tags', [])), 'parts': []}
    # Match the native snapshot compiler's ownership precedence exactly.
    owned_source = params.get('source_rounded_box') or params.get('source_mesh')
    if owned_source:
        if 'part_id' in selector or len(active_geometry_parts(entity)) != 1:
            raise _Unavailable('An authoritative source mesh needs one unambiguous whole-entity selector')
        footprint['authoritative_source_sha256'] = digest(owned_source)
        footprint['authoritative_kind'] = 'source_rounded_box' if params.get('source_rounded_box') else 'source_mesh'
    else:
        for part in parts:
            row = {'id': part.get('id')}
            if part.get('path'):
                path = (root / part['path']).resolve()
                if not path.is_file():
                    raise _Unavailable('Selected geometry file is unavailable: ' + str(part['path']))
                row.update(path=str(part['path']), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                declared = part.get('artifact_sha256') or part.get('sha256')
                if declared and row['sha256'] != declared:
                    raise _Unavailable('Selected geometry differs from its declared content identity')
            else:
                row['primitive_params'] = copy.deepcopy(params)
            footprint['parts'].append(row)
    return {'entity': entity, 'parts': parts, 'footprint': footprint,
            'transform': transforms[entity['id']], 'native_transform': native_transform, 'selector': selector}


def _primitive_approximation(entity, mesh):
    """Bound exact primitive surface versus the adapter's local Float32 facets.

    Curved primitives are convex. Their inscribed facet planes bound the radial
    deficit; any outward Float32 vertex error is included separately. Affine
    scaling of this local Hausdorff bound happens in _geometry.
    """
    if mesh['scope'] not in {'native_planar_surface', 'tessellated_analytic_surface'}:
        return 0.
    kind = entity['kind']; params = entity.get('params', {}); vertices = mesh['vertices'].astype(float)
    if kind in {'box', 'rectangle'}:
        default = [1, 1, 1] if kind == 'box' else [1, 1]
        half = np.asarray(params.get('size', default), dtype=float) / 2
        if kind == 'rectangle':
            half = np.r_[half, 0.]
        exact = np.sign(vertices) * half
        return float(np.linalg.norm(exact - vertices, axis=1).max())
    radius = float(params.get('radius', .5))
    if kind == 'sphere':
        tri = vertices[mesh['faces']]
        normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        planes = np.abs(np.einsum('ij,ij->i', normals, tri[:, 0])) / np.linalg.norm(normals, axis=1)
        return max(0., radius - float(planes.min()), float(np.linalg.norm(vertices, axis=1).max()) - radius)
    xy = np.unique(vertices[:, :2], axis=0)
    xy = xy[np.linalg.norm(xy, axis=1) > radius / 2]
    xy = xy[np.argsort(np.arctan2(xy[:, 1], xy[:, 0]))]
    following = np.roll(xy, -1, axis=0)
    planes = np.abs(xy[:, 0] * following[:, 1] - xy[:, 1] * following[:, 0]) / np.linalg.norm(following - xy, axis=1)
    radial = max(0., radius - float(planes.min()), float(np.linalg.norm(xy, axis=1).max()) - radius)
    axial = 0.
    if kind == 'cylinder':
        half = float(params.get('length', params.get('height', 1))) / 2
        axial = max(abs(float(vertices[:, 2].max()) - half), abs(float(vertices[:, 2].min()) + half))
    return math.hypot(radial, axial)


def _geometry(endpoint, root):
    entity = copy.deepcopy(endpoint['entity']); params = entity.get('params', {})
    if params.get('source_rounded_box'):
        authored = params['source_rounded_box']
        checked = validate_mesh_arrays(*rounded_box(authored['size'], authored.get('bevel', .008)))
        meshes = [{**checked, 'part_id': None, 'scope': 'authoritative_source_rounded_box'}]
    elif params.get('source_mesh'):
        authored = params['source_mesh']
        checked = validate_mesh_arrays(authored['vertices'], authored['faces'], authored.get('normals'), authored.get('uv'))
        meshes = [{**checked, 'part_id': None, 'scope': 'authoritative_source_mesh'}]
    else:
        # Constrain the existing adapter to exactly the selected part(s).
        if 'part_id' in endpoint['selector']:
            entity['geometry'] = {'parts': copy.deepcopy(endpoint['parts']), 'render_parts': True}
        meshes, reason = entity_meshes(entity, root)
        if reason or not meshes:
            raise _Unavailable(reason or 'Selected geometry has no triangles')
    vertices = []; faces = []; offset = 0; coverage = []; approximation = 0.; native_error = 0.
    transform = endpoint['transform']
    native = endpoint['native_transform']
    for mesh in meshes:
        local = np.asarray(mesh['vertices'], dtype=np.float64)
        world = local @ transform[:3, :3].T + transform[:3, 3]
        native_world = local @ native[:3, :3].T + native[:3, 3]
        if not np.isfinite(native_world).all() or np.any(np.abs(native_world) > np.finfo(np.float32).max):
            raise _Unavailable('Native transformed geometry exceeds the finite Float32 range')
        # Signed axis permutations have one exact product per row; only the
        # final addition rounds. General affine evaluation also includes an
        # allowance for Float32 products, sums and primitive scale composition.
        linear = native[:3, :3]
        axis_exact = (np.count_nonzero(linear, axis=1) == 1).all() and np.isin(linear, [-1., 0., 1.]).all()
        if axis_exact:
            arithmetic = float(np.linalg.norm(native_world - native_world.astype(np.float32).astype(float), axis=1).max())
        else:
            unit = np.finfo(np.float32).eps / 2
            gamma = 8 * unit / (1 - 8 * unit)
            magnitudes = np.abs(local) @ np.abs(linear).T + np.abs(native[:3, 3])
            arithmetic = float(np.linalg.norm(gamma * magnitudes + np.finfo(np.float32).tiny, axis=1).max())
        native_error = max(native_error, float(np.linalg.norm(world - native_world, axis=1).max()) + arithmetic)
        vertices.append(world); faces.append(np.asarray(mesh['faces'], dtype=np.int64) + offset)
        offset += len(world)
        coverage.append({'entity_id': entity['id'], 'part_id': mesh['part_id'],
                         'triangles': len(mesh['faces']), 'scope': mesh['scope']})
        approximation = max(approximation, _primitive_approximation(entity, mesh))
    world = np.concatenate(vertices); indices = np.concatenate(faces)
    checked = validate_mesh_arrays(world, indices)
    error = float(np.linalg.norm(world - checked['vertices'].astype(float), axis=1).max())
    approximation *= float(np.linalg.norm(transform[:3, :3], 2))
    return checked['vertices'], checked['faces'], error, approximation, coverage, native_error


def _measure(a, b, root, relation):
    from .geometry_v050 import contact_measurement
    av, af, ae, aa, ac, an = _geometry(a, root); bv, bf, be, ba, bc, bn = _geometry(b, root)
    measured = contact_measurement(av, af, bv, bf)
    gap = measured['minimum_gap_m']
    if not math.isfinite(gap) or any(not math.isfinite(float(x)) for p in measured['nearest_points'] for x in p):
        raise _Unavailable('Native spatial measurement is nonfinite')
    numeric = float(max(1., float(np.abs(av).max()), float(np.abs(bv).max())) * np.finfo(float).eps * 64)
    uncertainty = ae + be + aa + ba + an + bn + numeric
    lower, upper = max(0., gap - uncertainty), gap + uncertainty
    measured.update(gap_interval_m=[lower, upper], world_rounding_bound_m=ae + be,
                    analytic_surface_bound_m=aa + ba,
                    native_transform_bound_m=an + bn,
                    numerical_tolerance_m=numeric,
                    precision='Float32 world geometry with source rounding, native transform evaluation and analytic-faceting bounds')
    status = 'unknown'; reason = None; violation = None
    if relation['kind'] == 'clearance':
        limit = relation['min_m']
        if upper < limit:
            status = 'fail'; reason = 'clearance_below_minimum'; violation = limit - upper
        elif not all(measured['solid_closed']):
            reason = 'clearance_requires_closed_orientable_surfaces'
        elif measured['solid_overlap']:
            if lower > 0:
                status = 'fail'; reason = 'closed_solids_overlap'; violation = None
            else:
                reason = 'overlap_near_measurement_precision'
        elif lower >= limit:
            status = 'pass'
        else:
            reason = 'clearance_threshold_within_measurement_precision'
    else:
        limit = relation['max_m']
        if upper <= limit:
            status = 'pass'
        elif lower > limit:
            status = 'fail'; reason = 'surface_gap_above_maximum'; violation = lower - limit
        elif gap == 0 and limit == 0 and ae == 0 and be == 0 and aa == 0 and ba == 0 and an == 0 and bn == 0 and measured['surfaces_intersect']:
            status = 'pass'  # An actual surface intersection establishes zero surface gap.
        else:
            reason = 'surface_gap_threshold_within_measurement_precision'
    return {'status': status, 'reason': reason, 'violation_margin_m': violation,
            'measurement': measured, 'coverage': {'a': ac, 'b': bc},
            'scope': ('closed orientable surfaces, surface separation and component containment'
                      if relation['kind'] == 'clearance' else 'minimum surface distance; penetration is not constrained')}


def _resolved_selection(source, rule):
    """Resolve only the selected entities and their actual binding ancestry."""
    entities = {entity['id']: entity for entity in source.get('entities', [])}
    selected = set()
    pending = [rule[side]['entity_id'] for side in ('a', 'b')]
    while pending:
        identity = pending.pop()
        if identity in selected or identity not in entities:
            continue
        selected.add(identity)
        entity = entities[identity]
        if entity.get('parent'):
            pending.append(entity['parent'])
        binding = entity.get('params', {}).get('opening_binding')
        if binding:
            pending.append(binding['wall_id'])
    subset = {**source, 'entities': [copy.deepcopy(entity) for entity in source.get('entities', [])
                                   if entity['id'] in selected]}
    if any(entity.get('params', {}).get('opening_binding') for entity in subset['entities']):
        from .bindings import resolve_opening_bindings
        try:
            resolve_opening_bindings(subset)
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            raise _Unavailable('Opening binding could not be evaluated: ' + str(exc)) from exc
    return subset


def evaluate_relations(source, root, relations, previous=None, *, defer_missing_owned=()):
    """Return measurements; only unchanged trusted pass/fail checks are reused.

    Unknown checks are retried because an unavailable provider may become ready.
    No source or file is written and no final product acceptance is implied.
    """
    started = time.perf_counter(); root = Path(root).resolve(); rules = _normalize(relations)
    implementation = _implementation()
    prior = {row['id']: row for row in previous.get('checks', []) if isinstance(row, dict) and 'id' in row} if (
        isinstance(previous, dict) and previous.get('schema') == SCHEMA) else {}
    checks = []; reuse_count = 0; measured_count = 0
    present = {e['id'] for e in source.get('entities', [])}
    deferred = set(defer_missing_owned)
    for rule in rules:
        then = time.perf_counter()
        row = {'id': rule['id'], 'kind': rule['kind'], 'relation': copy.deepcopy(rule), 'reused': False}
        try:
            missing = {rule[side]['entity_id'] for side in ('a', 'b')} - present
            for side in ('a', 'b'):
                if rule[side]['entity_id'] in present:
                    _selected(source, rule[side])
            if missing and missing.issubset(deferred):
                row.update(status='deferred', reason='awaiting_owned_geometry', missing_entity_ids=sorted(missing))
                row['elapsed_seconds'] = time.perf_counter() - then
                checks.append(row)
                continue
            # Match native opening resolution, including its bound ancestors,
            # without letting unrelated broken bindings affect this rule.
            resolved = _resolved_selection(source, rule)
            a, b = [_endpoint(resolved, root, rule[side]) for side in ('a', 'b')]
            basis = {'relation': rule, 'a': a['footprint'], 'b': b['footprint'], 'implementation': implementation}
            identity = digest(basis); old = prior.get(rule['id'])
            row.update(basis=basis, measurement_identity=identity)
            if old and old.get('measurement_identity') == identity and old.get('status') in {'pass', 'fail'}:
                row = copy.deepcopy(old); row['reused'] = True; reuse_count += 1
            else:
                if rule['kind'] == 'swept_clearance':
                    from .authoring_sweep import measure_sweep
                    row.update(measure_sweep(a, b, root, rule))
                else:
                    row.update(_measure(a, b, root, rule))
                measured_count += 1
                # Detect an asset changing while the native query was running.
                if any(_endpoint(resolved, root, rule[side])['footprint'] != basis[side] for side in ('a', 'b')):
                    row.update(status='unknown', reason='geometry_changed_during_measurement')
        except _Missing as exc:
            row.update(status='fail', reason='selected_geometry_missing', message=str(exc))
        except (ImportError, OSError, ValueError, KeyError, TypeError, OverflowError, RuntimeError) as exc:
            row.update(status='unknown', reason='spatial_measurement_unavailable', message=str(exc))
        row['elapsed_seconds'] = time.perf_counter() - then
        checks.append(row)
    status = 'fail' if any(row['status'] == 'fail' for row in checks) else (
        'unknown' if any(row['status'] == 'unknown' for row in checks) else (
        'deferred' if any(row['status'] == 'deferred' for row in checks) else 'pass'))
    return {'schema': SCHEMA, 'status': status, 'checks': checks, 'requested_count': len(rules),
            'measured_count': measured_count, 'reused_count': reuse_count,
            'elapsed_seconds': time.perf_counter() - started,
            'scope': 'only declared source relations; final visual and product acceptance remain separate'}
