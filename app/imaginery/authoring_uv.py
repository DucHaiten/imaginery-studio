"""Immutable UV edits and measured seam-atlas construction on retained meshes.

The caller owns source publication, checkpoint permissions and spatial guards.
These operations keep the measured input mesh intact and return an ordinary
source proposal over content-addressed PLY assets.
"""
from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import numpy as np

from .authoring_geometry import AuthoringMeshError, _indices, _owner_check, _persist, _read, _target
from .meshes import active_geometry_parts, validate_mesh_arrays


def retained_surface(source, root, entity_id, part_id=None, expected_mesh_sha256=None):
    """Resolve one exact editable surface without accepting a stale source cache."""
    entity, part = _target(source, entity_id, part_id)
    _owner_check(source, entity)
    original = _read(part, root)
    if expected_mesh_sha256 is not None and expected_mesh_sha256 != original['sha256']:
        raise AuthoringMeshError('Surface edit has a stale expected_mesh_sha256')
    mesh = entity.get('params', {}).get('source_mesh')
    if mesh:
        if len(active_geometry_parts(entity)) != 1:
            raise AuthoringMeshError('source_mesh cannot own multiple active geometry parts')
        authored = validate_mesh_arrays(mesh['vertices'], mesh['faces'], mesh.get('normals'), mesh.get('uv'))
        if not all(np.array_equal(authored[name], original[name]) for name in ('vertices', 'faces')):
            raise AuthoringMeshError('Retained PLY differs from the authoritative source_mesh; compile the current source first')
        uv = authored['uv']
        if uv is None and original['uv'] is not None:
            uv = np.zeros((len(authored['vertices']), 2), dtype=np.float32)
        if not ((uv is None and original['uv'] is None) or
                (uv is not None and original['uv'] is not None and np.array_equal(uv, original['uv']))):
            raise AuthoringMeshError('Retained PLY differs from the authoritative source_mesh UV; compile the current source first')
        if authored['normals'] is not None and not np.array_equal(authored['normals'], original['normals']):
            raise AuthoringMeshError('Retained PLY differs from authoritative source_mesh normals')
    return entity, part, original


def _stable_input(root, original):
    if hashlib.sha256((Path(root) / original['path']).read_bytes()).hexdigest() != original['sha256']:
        raise AuthoringMeshError('Input geometry changed while the surface edit was being prepared')


def _publish_part(entity, part, arrays, root, receipt):
    path, sha = _persist(arrays, root)
    part.update(path=path, artifact_sha256=sha, bounds=arrays['report']['bounds'],
                vertices=len(arrays['vertices']), triangles=len(arrays['faces']),
                mesh_validation=arrays['report'])
    if 'sha256' in part:
        part['sha256'] = sha
    receipt.update(after_path=path, after_sha256=sha)
    part.setdefault('authoring', {})['surface_edit'] = copy.deepcopy(receipt)
    mesh = entity.get('params', {}).get('source_mesh')
    if mesh:
        mesh.update(vertices=arrays['vertices'].tolist(), faces=arrays['faces'].tolist(),
                    normals=None if arrays['normals'] is None else arrays['normals'].tolist(),
                    uv=None if arrays['uv'] is None else arrays['uv'].tolist())
    return path, sha


def _finish(proposal, groups, root):
    measurements, before, after = [], [], []
    for group in groups:
        _stable_input(root, group['original'])
    for group in groups:
        entity, part, original, arrays, receipt = (group[k] for k in ('entity', 'part', 'original', 'arrays', 'receipt'))
        path, sha = _publish_part(entity, part, arrays, root, receipt)
        measurements.append(receipt)
        before.append({'entity_id': entity['id'], 'part_id': part.get('id'),
                       'path': original['path'], 'sha256': original['sha256']})
        after.append({'entity_id': entity['id'], 'part_id': part.get('id'), 'path': path, 'sha256': sha})
    for entity in {id(g['entity']): g['entity'] for g in groups}.values():
        geometry = entity['geometry']; parts = active_geometry_parts(entity)
        bounds = [_read(part, root)['report']['bounds'] for part in parts]
        geometry['bounds'] = [np.min(np.asarray(bounds)[:, 0], axis=0).tolist(),
                              np.max(np.asarray(bounds)[:, 1], axis=0).tolist()]
        if parts != [geometry]:
            for name in ('path', 'binary_path', 'glb_path', 'manifest_path', 'artifact_sha256',
                         'artifact_hashes', 'manifest_payload_sha256'):
                geometry.pop(name, None)
    return {'source': proposal, 'measurements': measurements, 'geometry_basis': {'before': before, 'after': after}}


def apply_uv_edits(source, root, edits):
    """Change selected per-vertex UVs, keeping positions, normals and faces exact."""
    from .geometry_v050 import uv_metrics
    if not isinstance(edits, list) or not edits:
        raise AuthoringMeshError('uv_edits must be a nonempty list')
    proposal = copy.deepcopy(source)
    groups = {}
    allowed = {'entity_id', 'part_id', 'vertex_indices', 'uv', 'expected_mesh_sha256', 'protected_vertex_indices'}
    total = 0
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) - allowed:
            raise AuthoringMeshError('Unknown UV edit fields')
        entity, part, original = retained_surface(proposal, root, edit.get('entity_id'), edit.get('part_id'),
                                                 edit.get('expected_mesh_sha256'))
        key = (entity['id'], part.get('id'))
        if original['uv'] is None:
            raise AuthoringMeshError('Explicit UV edits require an existing per-vertex UV array')
        if key not in groups:
            groups[key] = {'entity': entity, 'part': part, 'original': original,
                           'uv': original['uv'].copy(), 'selected': set(), 'protected': set()}
        group = groups[key]
        selected = _indices(edit.get('vertex_indices'), len(original['vertices']), 'vertex_indices')
        if group['selected'].intersection(map(int, selected)):
            raise AuthoringMeshError('Repeated UV selections in one transaction are ambiguous')
        total += len(selected)
        if total > 4096:
            raise AuthoringMeshError('A UV transaction cannot exceed 4096 selected vertices')
        value = edit.get('uv')
        try:
            raw = np.asarray(value)
        except (TypeError, ValueError) as exc:
            raise AuthoringMeshError('UV values must be finite numeric pairs') from exc
        if (raw.shape != (len(selected), 2) or raw.dtype.kind not in 'fiu' or
                any(isinstance(x, (bool, np.bool_)) for x in np.asarray(value, dtype=object).flat)):
            raise AuthoringMeshError('UV values must be finite numeric pairs')
        with np.errstate(over='ignore', invalid='ignore'):
            values = raw.astype(np.float32)
        if not np.isfinite(values).all():
            raise AuthoringMeshError('UV values must fit finite Float32 pairs')
        protected = edit.get('protected_vertex_indices', [])
        if not isinstance(protected, list):
            raise AuthoringMeshError('protected_vertex_indices must be a list')
        if protected:
            group['protected'].update(map(int, _indices(protected, len(original['vertices']), 'protected_vertex_indices')))
        group['selected'].update(map(int, selected)); group['uv'][selected] = values
    for group in groups.values():
        original = group['original']; uv = group['uv']
        changed = np.flatnonzero(np.any(uv != original['uv'], axis=1))
        if not len(changed):
            raise AuthoringMeshError('No selected UV changed after Float32 conversion')
        if set(map(int, changed)) & group['protected']:
            raise AuthoringMeshError('An edit changed protected UV coordinates')
        affected = np.flatnonzero(np.isin(original['faces'], changed).any(axis=1))
        arrays = validate_mesh_arrays(original['vertices'], original['faces'], original['normals'], uv)
        measured = (uv_metrics(arrays['vertices'], arrays['faces'][affected], arrays['uv'])
                    if len(affected) else {'status': 'pass', 'triangles': 0, 'degenerate_triangles': 0})
        if measured['status'] != 'pass':
            raise AuthoringMeshError('Edited UV neighbourhood contains degenerate UV triangles')
        group['arrays'] = arrays
        group['receipt'] = {'operation': 'uv_edit', 'entity_id': group['entity']['id'],
            'part_id': group['part'].get('id'), 'before_path': original['path'],
            'before_sha256': original['sha256'], 'vertex_indices': sorted(group['selected']),
            'changed_vertex_indices': changed.tolist(), 'affected_face_indices': affected.tolist(),
            'protected_vertex_indices': sorted(group['protected']), 'protected_uv_unchanged': True,
            'unselected_uv_unchanged': True, 'positions_unchanged': True,
            'normals_unchanged': original['normals'] is not None,
            'normals_generated': original['normals'] is None,
            'faces_unchanged': True, 'vertices_count': len(arrays['vertices']),
            'triangles_count': len(arrays['faces']), 'max_uv_displacement': float(np.linalg.norm(
                uv.astype(float) - original['uv'].astype(float), axis=1).max()),
            'validation': {'status': 'pass', 'affected_uv': measured,
                'scope': 'Affected UV triangles; texture appearance and whole-asset acceptance require their consumer',
                'final_quality': 'not_assessed'}}
    return _finish(proposal, list(groups.values()), root)


def atlas_arrays(original, *, padding=.01):
    """Run the real atlas producer and derive exact indexed surface ancestry.

    Face provenance disambiguates coincident seam vertices. Matching is exact
    within each declared source triangle, never a spatial nearest-neighbour
    search. A shared output row must name the same source row at every corner.
    Cyclic corner permutations preserve winding and remain explicit in the map.
    """
    from .geometry_v050 import project_uv
    if len(original['vertices']) > 200000 or len(original['faces']) > 400000:
        raise AuthoringMeshError('The admitted UV atlas profile is bounded to 200000 vertices and 400000 triangles')
    result = project_uv(original['vertices'], original['faces'], original['normals'], padding=padding)
    arrays = validate_mesh_arrays(result['vertices'], result['faces'], result['normals'], result['uv'])
    if len(arrays['vertices']) > 200000 or len(arrays['faces']) > 400000:
        raise AuthoringMeshError('UV atlas output exceeds 200000 vertices or 400000 triangles')
    face_sources = np.asarray(result['face_sources'])
    if (face_sources.ndim != 1 or face_sources.dtype.kind not in 'iu' or
            len(face_sources) != len(original['faces']) or
            not np.array_equal(np.sort(face_sources), np.arange(len(original['faces'])))):
        raise AuthoringMeshError('UV atlas failed exact source face correspondence')
    source_faces = original['faces'][face_sources]
    output_corners = arrays['vertices'][arrays['faces']]
    source_corners = original['vertices'][source_faces]
    matches = np.all(output_corners[:, :, None, :] == source_corners[:, None, :, :], axis=3)
    if not np.all(matches.sum(axis=2) == 1):
        raise AuthoringMeshError('UV atlas failed exact source surface corner correspondence')
    corner_sources = matches.argmax(axis=2)
    if (not np.all(np.sort(corner_sources, axis=1) == [0, 1, 2]) or
            not np.all((corner_sources[:, 1:] - corner_sources[:, :-1]) % 3 == 1)):
        raise AuthoringMeshError('UV atlas changed source triangle orientation')
    corner_vertices = np.take_along_axis(source_faces, corner_sources, axis=1)
    lowest = np.full(len(arrays['vertices']), len(original['vertices']), dtype=np.int64)
    highest = np.full(len(arrays['vertices']), -1, dtype=np.int64)
    np.minimum.at(lowest, arrays['faces'].reshape(-1), corner_vertices.reshape(-1))
    np.maximum.at(highest, arrays['faces'].reshape(-1), corner_vertices.reshape(-1))
    if not np.array_equal(lowest, highest):
        raise AuthoringMeshError('UV atlas has ambiguous or unused source vertex correspondence')
    if (not np.array_equal(arrays['vertices'], original['vertices'][lowest]) or
            original['normals'] is not None and
            not np.array_equal(arrays['normals'], original['normals'][lowest])):
        raise AuthoringMeshError('UV atlas failed exact source surface and normal correspondence')
    if result['report']['uv']['status'] != 'pass':
        raise AuthoringMeshError('Generated UV atlas contains degenerate charts')
    mapping = {'input_vertices': len(original['vertices']), 'input_faces': len(original['faces']),
               'vertex_sources': lowest.tolist(), 'face_sources': face_sources.tolist(),
               'corner_sources': corner_sources.tolist()}
    measurement = {'operation': 'uv_atlas', 'face_sources': face_sources.tolist(),
        'surface_positions_unchanged': True,
        'surface_normals_unchanged': original['normals'] is not None,
        'normals_generated': original['normals'] is None, 'source_faces_covered_once': True,
        'input_vertices': len(original['vertices']), 'output_vertices': len(arrays['vertices']),
        'triangles_count': len(arrays['faces']), 'padding': result['report']['padding'],
        'charts': result['report']['charts'],
        'validation': {'status': 'pass', 'uv': result['report']['uv'],
            'scope': 'Exact indexed geometric face/corner correspondence with seam topology and measured UV Jacobians',
            'final_quality': 'not_assessed'}}
    return {'arrays': arrays, 'mapping': mapping, 'measurement': measurement}


def apply_uv_atlas(source, root, requests):
    """Build deterministic charts within the retained surface-operation chain."""
    from .authoring_topology import (MAX_HISTORY, append_correspondence, refinement_history,
                                    validate_surface_domain_input)
    if not isinstance(requests, list) or not requests:
        raise AuthoringMeshError('uv_atlas must be a nonempty list')
    proposal = copy.deepcopy(source)
    groups = []; seen = set()
    for request in requests:
        if not isinstance(request, dict) or set(request) - {'entity_id', 'part_id', 'padding', 'expected_mesh_sha256'}:
            raise AuthoringMeshError('Unknown UV atlas fields')
        entity, part, original = retained_surface(proposal, root, request.get('entity_id'), request.get('part_id'),
                                                 request.get('expected_mesh_sha256'))
        key = (entity['id'], part.get('id'))
        if key in seen:
            raise AuthoringMeshError('Repeated UV atlas target in one transaction')
        seen.add(key)
        history = refinement_history(part, root, entity_id=entity['id'])
        if len(history) >= MAX_HISTORY:
            raise AuthoringMeshError('Surface correspondence history reached its admitted depth of 32')
        validate_surface_domain_input(root, entity, part, original)
        result = atlas_arrays(original, padding=request.get('padding', .01))
        arrays = result['arrays']
        if all(np.array_equal(arrays[name], original[name]) for name in ('vertices', 'faces', 'normals', 'uv')):
            raise AuthoringMeshError('UV atlas makes no source surface change')
        receipt = copy.deepcopy(result['measurement'])
        receipt.update(entity_id=entity['id'], part_id=part.get('id'),
                       before_path=original['path'], before_sha256=original['sha256'])
        groups.append({'entity': entity, 'part': part, 'original': original, 'arrays': arrays,
                       'receipt': receipt, 'refined': result, 'history': history})
    outcome = _finish(proposal, groups, root)
    for group in groups:
        append_correspondence(group, root, operation='uv_atlas')
    return outcome
