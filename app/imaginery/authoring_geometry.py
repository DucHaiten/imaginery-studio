"""Immutable, index-preserving edits of retained native PLY source geometry.

Explicit vertex coordinates are metres in the entity's local frame; radial
brushes can use that frame or world space. The validation receipt describes
the edited triangle neighbourhood, not a whole-project quality gate.
Revision compare-and-swap and checkpoint ownership belong to the caller.
"""
from __future__ import annotations

import copy
import hashlib
import io
import os
from pathlib import Path
import tempfile

import numpy as np

from .meshes import active_geometry_parts, validate_mesh_arrays, write_ply


class AuthoringMeshError(ValueError):
    pass


def _indices(values, count, name, *, empty=False):
    try:
        raw = np.asarray(values)
    except (TypeError, ValueError) as exc:
        raise AuthoringMeshError(name + ' must contain integer indices') from exc
    if (raw.ndim != 1 or raw.dtype.kind not in 'iu' or (not empty and not len(raw)) or
            any(isinstance(item, (bool, np.bool_)) for item in np.asarray(values, dtype=object))):
        raise AuthoringMeshError(name + ' must contain integer indices')
    if len(raw) and (raw.min() < 0 or raw.max() >= count):
        raise AuthoringMeshError(name + ' is outside the retained mesh range')
    if len(np.unique(raw)) != len(raw):
        raise AuthoringMeshError(name + ' must not contain duplicates')
    return raw.astype(np.int64)


def _target(source, entity_id, part_id=None):
    found = [e for e in source.get('entities', []) if e.get('id') == entity_id]
    if len(found) != 1 or found[0].get('kind') != 'mesh':
        raise AuthoringMeshError('Select one existing native mesh entity')
    entity = found[0]
    parts = active_geometry_parts(entity)
    if part_id is None:
        if len(parts) != 1:
            raise AuthoringMeshError('part_id is required for a multipart entity')
        part = parts[0]
    else:
        selected = [p for p in parts if p.get('id') == part_id]
        if len(selected) != 1:
            raise AuthoringMeshError('part_id must identify one active geometry part')
        part = selected[0]
    return entity, part


def _read(part, root):
    from trimesh.exchange.ply import load_ply
    root = Path(root).resolve()
    path = (root / str(part.get('path', ''))).resolve()
    if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() != '.ply':
        raise AuthoringMeshError('Editable geometry must be a retained PLY inside the project')
    payload = path.read_bytes()
    sha = hashlib.sha256(payload).hexdigest()
    declared = part.get('artifact_sha256') or part.get('sha256')
    if declared is not None and declared != sha:
        raise AuthoringMeshError('Retained geometry bytes differ from their declared identity')
    from .operation_reads import note_validation_read
    note_validation_read(root, str(part.get('path', '')), path, sha)
    raw = load_ply(io.BytesIO(payload), fix_texture=False, skip_materials=True)
    elements = raw.get('metadata', {}).get('_ply_raw', {})
    vertex = elements.get('vertex', {})
    names = set(vertex.get('properties', {}))
    if names - {'x', 'y', 'z', 'nx', 'ny', 'nz', 'u', 'v', 's', 't', 'texture_u', 'texture_v'}:
        raise AuthoringMeshError('PLY has attributes outside the position/normal/per-vertex UV edit profile')
    face_names = set(elements.get('face', {}).get('properties', {}))
    if face_names - {'vertex_index', 'vertex_indices'}:
        raise AuthoringMeshError('Per-face PLY attributes need an explicit correspondence adapter')
    normals = raw.get('vertex_normals')
    if names & {'nx', 'ny', 'nz'} and not {'nx', 'ny', 'nz'} <= names:
        raise AuthoringMeshError('PLY normals require nx, ny and nz')
    uv = None
    for a, b in (('u', 'v'), ('texture_u', 'texture_v'), ('s', 't')):
        if a in names or b in names:
            if not {a, b} <= names:
                raise AuthoringMeshError('PLY UV requires both coordinate components')
            uv = np.column_stack([vertex['data'][a], vertex['data'][b]])
            break
    checked = validate_mesh_arrays(raw.get('vertices'), raw.get('faces'), normals, uv)
    if len(checked['faces']) != elements.get('face', {}).get('length'):
        raise AuthoringMeshError('Only existing triangle faces preserve native primitive indices')
    return {**checked, 'path': path.relative_to(root).as_posix(), 'sha256': sha}


def read_mesh_part(source, root, *, entity_id, part_id=None, vertex_indices=None,
                   face_indices=None, offset=0, limit=256, include_faces=False, include_uv=False,
                   include_surface_domain=False):
    """Read an exact vertex page, explicit indices, or a native pick's faces."""
    entity, part = _target(source, entity_id, part_id)
    arrays = _read(part, root)
    vertices, faces = arrays['vertices'], arrays['faces']
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 4096:
        raise AuthoringMeshError('Vertex pages require offset >= 0 and limit between 1 and 4096')
    if type(include_uv) is not bool:
        raise AuthoringMeshError('include_uv must be boolean')
    if type(include_surface_domain) is not bool:
        raise AuthoringMeshError('include_surface_domain must be boolean')
    if vertex_indices is not None and face_indices is not None:
        raise AuthoringMeshError('Select vertex_indices or face_indices, not both')
    next_offset = None
    if face_indices is not None:
        picked = _indices(face_indices, len(faces), 'face_indices')
        selected = np.unique(faces[picked].reshape(-1))
    elif vertex_indices is not None:
        selected = _indices(vertex_indices, len(vertices), 'vertex_indices')
    else:
        selected = np.arange(min(offset, len(vertices)), min(offset + limit, len(vertices)))
        if offset + limit < len(vertices):
            next_offset = offset + limit
    if len(selected) > 4096:
        raise AuthoringMeshError('An explicit vertex selection cannot exceed 4096 vertices')
    from .physics import scene_transforms
    transforms, _ = scene_transforms(source)
    result = {'entity_id': entity_id, 'part_id': part.get('id'), 'path': arrays['path'],
              'sha256': arrays['sha256'], 'coordinate_space': 'entity_local_m',
              'world_transform': transforms[entity_id].tolist(),
              'vertices_count': len(vertices), 'triangles_count': len(faces),
              'bounds': arrays['report']['bounds'], 'vertex_indices': selected.tolist(),
              'vertices': vertices[selected].tolist(), 'offset': offset, 'next_offset': next_offset}
    if include_faces or face_indices is not None:
        selected_faces = picked if face_indices is not None else np.flatnonzero(np.isin(faces, selected).any(axis=1))
        result.update(face_indices=selected_faces.tolist(), faces=faces[selected_faces].tolist())
    if include_uv:
        result['uv'] = None if arrays['uv'] is None else arrays['uv'][selected].tolist()
        result['uv_binding'] = 'one UV per retained vertex; seam vertices keep their separate indices'
    if include_surface_domain:
        result['surface_domain'] = None
        if part.get('surface_domain') is not None:
            from .surface_domain import read_surface_domain, measure_surface_domain
            reference = {'path': arrays['path'], 'sha256': arrays['sha256'], 'immutable': True}
            domain = read_surface_domain(root, part['surface_domain'], entity_id=entity_id,
                part_id=part.get('id'), mesh_ref=reference)
            result['surface_domain'] = {'reference': copy.deepcopy(part['surface_domain']),
                'domain_id': domain['domain_id'], 'coordinate_space': 'material_surface_m',
                'vertex_indices': selected.tolist(), 'uv_m': np.asarray(domain['uv_m'])[selected].tolist(),
                'measurement': measure_surface_domain(root, part['surface_domain'], reference,
                    entity_id=entity_id, part_id=part.get('id'))}
    return result


def _owner_check(source, entity):
    params = entity.get('params', {})
    if params.get('source_rounded_box') or params.get('geometry_operations'):
        raise AuthoringMeshError('This geometry has an active generator; edit its source or bake an explicit mesh first')
    if any(actor.get('entity_id') == entity['id'] for actor in source.get('actors', {}).values()):
        raise AuthoringMeshError('Actor geometry is owned by its rest mesh and skin binding')
    for clip in source.get('timeline', {}).get('clips', []):
        info = params.get('import', {})
        if clip.get('enabled', True) and (entity['id'] in clip.get('entity_ids', []) or
                (not clip.get('entity_ids') and info.get('asset_id') == clip.get('asset_id') and info)):
            raise AuthoringMeshError('An active imported clip owns this geometry')


def _brush_vector(value, name):
    try:
        raw = np.asarray(value)
    except (TypeError, ValueError) as exc:
        raise AuthoringMeshError(name + ' must be a finite numeric XYZ vector') from exc
    if (raw.shape != (3,) or raw.dtype.kind not in 'fiu' or
            any(isinstance(item, (bool, np.bool_)) for item in np.asarray(value, dtype=object)) or
            not np.isfinite(raw).all()):
        raise AuthoringMeshError(name + ' must be a finite numeric XYZ vector')
    return raw.astype(np.float64)


def expand_mesh_brushes(source, root, brushes):
    """Expand bounded radial brushes into ordinary immutable mesh edits.

    The sphere, radius and displacement are in ``space`` (world by default).
    Parent transforms and nonuniform scale therefore do not turn a world-space
    brush into a local-space sphere. Protected indices are an explicit mask.
    Boundary vertices have zero weight and are not selected. Expansion neither
    writes assets nor approves topology: apply_mesh_edits performs that work.
    Every generated edit names the exact PLY input hash that was observed here.
    """
    if not isinstance(brushes, list) or not brushes:
        raise AuthoringMeshError('brushes must be a nonempty list')
    allowed = {'entity_id', 'part_id', 'center_m', 'radius_m', 'displacement_m',
               'space', 'falloff', 'expected_mesh_sha256', 'protected_vertex_indices'}
    from .physics import scene_transforms
    transforms, _ = scene_transforms(source)
    cached, selected_by_part = {}, {}
    edits, measurements = [], []
    total_selected = 0
    for index, brush in enumerate(brushes):
        if not isinstance(brush, dict) or set(brush) - allowed:
            raise AuthoringMeshError('Unknown mesh brush fields')
        center = _brush_vector(brush.get('center_m'), 'center_m')
        displacement = _brush_vector(brush.get('displacement_m'), 'displacement_m')
        radius = brush.get('radius_m')
        if isinstance(radius, (bool, np.bool_)) or not isinstance(radius, (int, float, np.integer, np.floating)) or not np.isfinite(radius) or radius <= 0:
            raise AuthoringMeshError('radius_m must be a positive finite metre value')
        radius = float(radius)
        if not np.isfinite(radius):
            raise AuthoringMeshError('radius_m must fit a finite metre value')
        space, falloff = brush.get('space', 'world'), brush.get('falloff', 'smoothstep')
        if space not in ('world', 'entity_local'):
            raise AuthoringMeshError('Brush space must be world or entity_local')
        if falloff not in ('smoothstep', 'linear'):
            raise AuthoringMeshError('Brush falloff must be smoothstep or linear')
        if not np.any(displacement):
            raise AuthoringMeshError('Brush displacement must change a position')
        entity, part = _target(source, brush.get('entity_id'), brush.get('part_id'))
        _owner_check(source, entity)
        key = (entity['id'], part.get('id'))
        if key not in cached:
            cached[key] = _read(part, root)
        original = cached[key]
        if brush.get('expected_mesh_sha256', original['sha256']) != original['sha256']:
            raise AuthoringMeshError('Mesh brush has a stale expected_mesh_sha256')
        vertices = original['vertices'].astype(np.float64)
        protected = brush.get('protected_vertex_indices', [])
        if not isinstance(protected, list):
            raise AuthoringMeshError('protected_vertex_indices must be a list of integer indices')
        protected = (_indices(protected, len(vertices), 'protected_vertex_indices')
                     if protected else np.empty(0, dtype=np.int64))
        transform = transforms[entity['id']]
        linear = transform[:3, :3]
        with np.errstate(over='ignore', invalid='ignore'):
            positions = vertices @ linear.T + transform[:3, 3] if space == 'world' else vertices
            offsets = positions - center
            distances = np.hypot.reduce(offsets, axis=1)
        if not np.isfinite(positions).all() or not np.isfinite(distances).all():
            raise AuthoringMeshError('Brush coordinates overflow the selected coordinate space')
        inside = np.flatnonzero(distances < radius)
        if not len(inside):
            raise AuthoringMeshError('Brush sphere contains no vertices with positive weight')
        chosen = np.setdiff1d(inside, protected, assume_unique=True)
        if not len(chosen):
            raise AuthoringMeshError('Brush sphere contains no unprotected vertices')
        weights = 1. - distances[chosen] / radius
        if falloff == 'smoothstep':
            weights = weights * weights * (3. - 2. * weights)
        try:
            local_displacement = np.linalg.solve(linear, displacement) if space == 'world' else displacement
        except np.linalg.LinAlgError as exc:
            raise AuthoringMeshError('Brush world transform is not invertible') from exc
        with np.errstate(over='ignore', invalid='ignore'):
            candidate = (vertices[chosen] + weights[:, None] * local_displacement).astype(np.float32)
        if not np.isfinite(local_displacement).all() or not np.isfinite(candidate).all():
            raise AuthoringMeshError('Brush positions overflow Float32 geometry')
        effective = np.any(candidate != original['vertices'][chosen], axis=1)
        quantized_no_change = int(np.count_nonzero(~effective))
        chosen, candidate, weights = chosen[effective], candidate[effective], weights[effective]
        if not len(chosen):
            raise AuthoringMeshError('No brush position changed after Float32 conversion')
        previous = selected_by_part.setdefault(key, set())
        if previous.intersection(map(int, chosen)):
            raise AuthoringMeshError('Overlapping effective brush selections in one transaction are ambiguous')
        previous.update(map(int, chosen))
        total_selected += len(chosen)
        if total_selected > 4096:
            raise AuthoringMeshError('A brush transaction cannot exceed 4096 effective vertices')
        local_delta = candidate.astype(np.float64) - vertices[chosen]
        with np.errstate(over='ignore', invalid='ignore'):
            world_delta = local_delta @ linear.T
            world_lengths = np.hypot.reduce(world_delta, axis=1)
        if not np.isfinite(world_delta).all() or not np.isfinite(world_lengths).all():
            raise AuthoringMeshError('Brush displacement overflows the world coordinate space')
        requested_delta = world_delta if space == 'world' else local_delta
        edits.append({'entity_id': entity['id'], 'part_id': part.get('id'),
                      'vertex_indices': chosen.tolist(), 'positions_m': candidate.astype(float).tolist(),
                      'protected_vertex_indices': protected.tolist(),
                      'expected_mesh_sha256': original['sha256']})
        measurements.append({'brush_index': index, 'entity_id': entity['id'], 'part_id': part.get('id'),
                             'input_mesh_sha256': original['sha256'], 'input_path': original['path'],
                             'space': space, 'center_m': center.tolist(), 'radius_m': radius,
                             'displacement_m': displacement.tolist(), 'falloff': falloff,
                             'inside_radius_vertices': int(len(inside)), 'selected_vertices': int(len(chosen)),
                             'protected_inside_vertices': int(np.intersect1d(inside, protected).size),
                             'quantized_no_change_vertices': quantized_no_change,
                             'selected_vertex_indices_sample': chosen[:16].tolist(),
                             'selection_indices_in': 'edits[' + str(index) + '].vertex_indices',
                             'weight_range': [float(weights.min()), float(weights.max())],
                             'weighted_displacement_bounds_m': [requested_delta.min(axis=0).tolist(), requested_delta.max(axis=0).tolist()],
                             'max_displacement_local_m': float(np.hypot.reduce(local_delta, axis=1).max()),
                             'max_displacement_world_m': float(world_lengths.max()),
                             'world_transform': transform.tolist(),
                             'scope': 'Float32-effective radial vertex selection; topology and collisions require apply_mesh_edits'})
    return {'edits': edits, 'measurements': measurements}


def _affected_intersections(vertices, faces, affected):
    """Every affected triangle against the entire part, including adjacent fans.

    Exact-position aliases recognize native normal/UV seam boundaries without
    welding or renumbering any delivered vertex.  Broad-phase exhaustion rejects
    the edit rather than reporting an incomplete scan as a clean surface.
    """
    from .reconstruction_surface import surface_self_intersections
    points, alias = np.unique(vertices, axis=0, return_inverse=True)
    welded = alias[faces]
    tri = vertices[faces].astype(np.float64)
    lo, hi = tri.min(axis=1), tri.max(axis=1)
    tolerance = max(float(np.ptp(vertices.astype(float), axis=0).max()), 1.) * 1e-10
    order = np.argsort(lo[:, 0], kind='stable')
    sorted_left = lo[order, 0]
    candidates = []
    count = 0
    for index in affected:
        pool = order[:np.searchsorted(sorted_left, hi[index, 0] + tolerance, side='right')]
        overlap = np.all((hi[pool] + tolerance >= lo[index]) & (lo[pool] <= hi[index] + tolerance), axis=1)
        pool = pool[overlap & (pool != index)]
        count += len(pool)
        if count > 2000000:
            raise AuthoringMeshError('Affected geometry collision scan exceeded its complete-pair budget')
        if len(pool):
            candidates.append(np.column_stack([np.full(len(pool), index), pool]))
    pairs = np.concatenate(candidates) if candidates else np.empty((0, 2), dtype=np.int64)
    pairs.sort(axis=1)
    pairs = np.unique(pairs, axis=0)
    hits = surface_self_intersections(points.astype(float), welded, _candidates=pairs)
    return hits, len(pairs)


def _persist(arrays, root):
    directory = Path(root).resolve() / 'geometry' / 'authoring'
    directory.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.candidate-', suffix='.ply', dir=directory)
    os.close(fd)
    temporary = Path(name)
    try:
        write_ply(temporary, arrays['vertices'], arrays['faces'], arrays['normals'], arrays['uv'])
        sha = hashlib.sha256(temporary.read_bytes()).hexdigest()
        path = directory / ('mesh-' + sha + '.ply')
        if path.exists():
            if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
                raise AuthoringMeshError('An existing content-addressed geometry asset was modified')
        else:
            os.link(temporary, path)
        return path.relative_to(Path(root).resolve()).as_posix(), sha
    finally:
        temporary.unlink(missing_ok=True)


def apply_mesh_edits(source, root, edits):
    """Return an uncommitted source proposal and measured native geometry edits.

    Each edit selects entity_id/part_id, vertex_indices and exactly one of
    displacement_m (one XYZ vector) or positions_m (one XYZ per selected index).
    Multiple selections of one part must be disjoint.  Protected indices and all
    unselected vertices retain their exact Float32 positions.  No mesh repair,
    retessellation, texture bake, project commit or quality acceptance is done.
    """
    if not isinstance(edits, list) or not edits:
        raise AuthoringMeshError('edits must be a nonempty list')
    proposal = copy.deepcopy(source)
    groups = {}
    allowed = {'entity_id', 'part_id', 'vertex_indices', 'displacement_m', 'positions_m',
               'protected_vertex_indices', 'expected_mesh_sha256'}
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) - allowed:
            raise AuthoringMeshError('Unknown mesh edit fields')
        entity, part = _target(proposal, edit.get('entity_id'), edit.get('part_id'))
        _owner_check(proposal, entity)
        key = (entity['id'], part.get('id'))
        if key not in groups:
            original = _read(part, root)
            mesh = entity.get('params', {}).get('source_mesh')
            if mesh:
                if len(active_geometry_parts(entity)) != 1:
                    raise AuthoringMeshError('source_mesh cannot own multiple active geometry parts')
                authored = validate_mesh_arrays(mesh['vertices'], mesh['faces'], mesh.get('normals'), mesh.get('uv'))
                # A cached PLY can have current positions but stale UV values.
                # Adopting those values here would overwrite authoritative
                # source edits even though this operation only moves vertices.
                corresponding = all(np.array_equal(authored[name], original[name])
                                    for name in ('vertices', 'faces'))
                # write_ply emits zero UV when the source has no UV. This is
                # a storage default, not an authored chart to restore later.
                authored_uv = authored['uv']
                if authored_uv is None and original['uv'] is not None:
                    authored_uv = np.zeros((len(authored['vertices']), 2), dtype=np.float32)
                corresponding = corresponding and (
                    (authored_uv is None and original['uv'] is None) or
                    (authored_uv is not None and original['uv'] is not None and
                     np.array_equal(authored_uv, original['uv'])))
                if not corresponding:
                    raise AuthoringMeshError('Retained PLY differs from the authoritative source_mesh; compile the current source first')
            groups[key] = {'entity': entity, 'part': part, 'original': original,
                           'vertices': original['vertices'].astype(np.float64), 'selected': set(), 'protected': set()}
        group = groups[key]
        original = group['original']
        if edit.get('expected_mesh_sha256', original['sha256']) != original['sha256']:
            raise AuthoringMeshError('Mesh edit has a stale expected_mesh_sha256')
        chosen = _indices(edit.get('vertex_indices'), len(group['vertices']), 'vertex_indices')
        if group['selected'].intersection(map(int, chosen)):
            raise AuthoringMeshError('Repeated vertex selections in one edit transaction are ambiguous')
        group['selected'].update(map(int, chosen))
        protected = edit.get('protected_vertex_indices', [])
        if not isinstance(protected, list):
            raise AuthoringMeshError('protected_vertex_indices must be a list of integer indices')
        if protected:
            group['protected'].update(map(int, _indices(protected, len(group['vertices']), 'protected_vertex_indices')))
        if ('displacement_m' in edit) == ('positions_m' in edit):
            raise AuthoringMeshError('Specify displacement_m or positions_m exactly once')
        input_value = edit.get('displacement_m', edit.get('positions_m'))
        try:
            value = np.asarray(input_value)
        except (TypeError, ValueError) as exc:
            raise AuthoringMeshError('Edited coordinates must be finite numeric metre coordinates') from exc
        shape = (3,) if 'displacement_m' in edit else (len(chosen), 3)
        if (value.shape != shape or value.dtype.kind not in 'fiu' or not np.isfinite(value).all() or
                any(isinstance(item, (bool, np.bool_)) for item in np.asarray(input_value, dtype=object).flat)):
            raise AuthoringMeshError('Edited coordinates must be finite numeric metre coordinates')
        group['vertices'][chosen] = (original['vertices'][chosen].astype(float) + value
                                      if 'displacement_m' in edit else value)
    # Validate every group before writing even the first immutable candidate.
    for group in groups.values():
        original = group['original']; faces = original['faces']
        checked = validate_mesh_arrays(group['vertices'], faces, uv=original['uv'])
        current = checked['vertices']
        changed = np.flatnonzero(np.any(current != original['vertices'], axis=1))
        if not len(changed):
            raise AuthoringMeshError('No selected position changed after Float32 conversion')
        if set(map(int, changed)) & group['protected']:
            raise AuthoringMeshError('An edit changed protected vertex positions')
        affected = np.flatnonzero(np.isin(faces, changed).any(axis=1))
        before_tri = original['vertices'][faces[affected]].astype(float)
        after_tri = current[faces[affected]].astype(float)
        before_n = np.cross(before_tri[:, 1] - before_tri[:, 0], before_tri[:, 2] - before_tri[:, 0])
        after_n = np.cross(after_tri[:, 1] - after_tri[:, 0], after_tri[:, 2] - after_tri[:, 0])
        dots = np.einsum('ij,ij->i', before_n, after_n)
        if np.any(dots <= 0):
            raise AuthoringMeshError('An affected triangle reversed or lost its reference orientation')
        hits, pair_count = _affected_intersections(current, faces, affected)
        if len(hits):
            raise AuthoringMeshError('Edited triangle neighbourhood self-intersects: ' + str(hits[:8].tolist()))
        from .geometry_v050 import _normals
        checked = validate_mesh_arrays(current, faces, _normals(current.astype(float), faces), original['uv'])
        group.update(checked=checked, changed=changed, affected=affected, pair_count=pair_count)
    for group in groups.values():
        if hashlib.sha256((Path(root) / group['original']['path']).read_bytes()).hexdigest() != group['original']['sha256']:
            raise AuthoringMeshError('Input geometry changed while the edit was being prepared')
    measurements, before, after = [], [], []
    for (entity_id, part_id), group in groups.items():
        original = group['original']; arrays = group['checked']; part = group['part']; entity = group['entity']
        path, sha = _persist(arrays, root)
        selected = sorted(group['selected']); protected = sorted(group['protected'])
        delta = arrays['vertices'].astype(float) - original['vertices'].astype(float)
        receipt = {'entity_id': entity_id, 'part_id': part_id, 'before_path': original['path'], 'after_path': path,
                   'before_sha256': original['sha256'], 'after_sha256': sha,
                   'coordinate_space': 'entity_local_m', 'vertex_indices': selected,
                   'changed_vertex_indices': group['changed'].tolist(), 'affected_face_indices': group['affected'].tolist(),
                   'protected_vertex_indices': protected, 'protected_positions_unchanged': True,
                   'unselected_positions_unchanged': True, 'faces_unchanged': True, 'uv_unchanged': True,
                   'vertices_count': len(arrays['vertices']), 'triangles_count': len(arrays['faces']),
                   'max_displacement_m': float(np.linalg.norm(delta, axis=1).max()),
                   'bounds': arrays['report']['bounds'],
                   'validation': {'status': 'pass', 'precision': 'Float32 output positions',
                       'scope': 'affected faces against every face in the same edited part; other parts/entities not tested',
                       'reference_orientation_preserved': True, 'degenerate_triangles': 0,
                       'self_intersections': 0, 'candidate_pairs_tested': group['pair_count'],
                       'adjacent_fans_included': True, 'exact_position_seams_recognized': True,
                       'normals': 'recomputed from edited triangle geometry', 'final_quality': 'not_assessed'}}
        part.update(path=path, artifact_sha256=sha, bounds=arrays['report']['bounds'],
                    vertices=len(arrays['vertices']), triangles=len(arrays['faces']), mesh_validation=arrays['report'])
        if 'sha256' in part:
            part['sha256'] = sha
        part.setdefault('authoring', {})['local_edit'] = copy.deepcopy(receipt)
        mesh = entity.get('params', {}).get('source_mesh')
        if mesh:
            mesh.update(vertices=arrays['vertices'].tolist(), faces=arrays['faces'].tolist(),
                        normals=arrays['normals'].tolist(),
                        uv=None if mesh.get('uv') is None else arrays['uv'].tolist())
        measurements.append(receipt)
        before.append({'entity_id': entity_id, 'part_id': part_id, 'path': original['path'], 'sha256': original['sha256']})
        after.append({'entity_id': entity_id, 'part_id': part_id, 'path': path, 'sha256': sha})
    for entity in {id(g['entity']): g['entity'] for g in groups.values()}.values():
        geometry = entity['geometry']; parts = active_geometry_parts(entity)
        bounds = [(_read(p, root)['report']['bounds']) for p in parts]
        geometry['bounds'] = [np.min(np.asarray(bounds)[:, 0], axis=0).tolist(), np.max(np.asarray(bounds)[:, 1], axis=0).tolist()]
        if parts != [geometry]:
            for name in ('path', 'binary_path', 'glb_path', 'manifest_path', 'artifact_sha256', 'artifact_hashes', 'manifest_payload_sha256'):
                geometry.pop(name, None)
    return {'source': proposal, 'measurements': measurements, 'geometry_basis': {'before': before, 'after': after}}
