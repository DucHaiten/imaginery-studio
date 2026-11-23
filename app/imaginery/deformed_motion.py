"""Native actor triangle correspondence after recorded CPU deformation.

Only evaluated PLY parts with an explicit native-actor owner, rest mesh, rig,
performance and producer identity enter this route. Equal triangle order is
verified from the actual immutable file bytes at both evaluated times. This
module maps surfaces, never decides previous visibility or blends radiance.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import numpy as np


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def evaluated_actor_part(entity, geometry, part, project_dir, world):
    """Return a measured source part, or None for unsupported declarations."""
    if not isinstance(part, dict) or not ('id' in part or 'part_id' in part):
        return None
    composition = geometry.get('facial_composition') or {}
    deformation = geometry.get('deformation') or {}
    if (not isinstance(composition, dict) or composition.get('owner') != 'native_actor'
            or not isinstance(deformation, dict) or deformation.get('backend') != 'cpu'
            or geometry.get('source_entity_id') != entity.get('id')):
        return None
    identity_fields = ('rest_mesh_identity', 'rig_identity', 'performance_id',
                       'deformation_sha256', 'implementation_sha256')
    identity = {key: composition.get(key) for key in identity_fields}
    if not all(isinstance(value, str) and value for value in identity.values()):
        return None
    operations = geometry.get('features', {}).get('geometry_operations', [])
    actor_ops = [op for op in operations if op.get('operation') == 'actor_pose']
    if (len(actor_ops) != 1 or not actor_ops[0].get('actor_id')
            or actor_ops[0].get('rig_identity') != identity['rig_identity']):
        return None
    path = Path(part.get('path', ''))
    if path.suffix.lower() != '.ply':
        return None
    if not path.is_absolute():
        path = Path(project_dir) / path
    payload = path.read_bytes()
    import trimesh
    mesh = trimesh.load(io.BytesIO(payload), file_type='ply', force='mesh', process=False)
    positions = np.asarray(mesh.vertices, dtype=np.float64)
    indices = np.asarray(mesh.faces, dtype=np.int64)
    if (positions.ndim != 2 or positions.shape[1] != 3 or not np.isfinite(positions).all()
            or indices.ndim != 2 or indices.shape[1] != 3 or len(indices) == 0
            or np.min(indices) < 0 or np.max(indices) >= len(positions)):
        raise ValueError('Invalid evaluated actor triangle data for temporal correspondence')
    if (part.get('vertex_count') != len(positions)
            or part.get('triangle_count') != len(indices)):
        raise ValueError('Evaluated actor part counts differ from recorded source counts')
    attachment = part.get('actor_surface') or {}
    identity.update(actor_id=actor_ops[0]['actor_id'],
                    actor_method=actor_ops[0].get('method'),
                    deformation_policy=deformation,
                    source_entity_id=entity['id'],
                    source_part_id=part.get('id', part.get('part_id')),
                    surface_binding={key: attachment.get(key) for key in
                                     ('schema', 'actor_id', 'binding_identity', 'rest_part_id',
                                      'rest_vertex_indices')})
    topology = hashlib.sha256(indices.astype('<i8', copy=False).tobytes()).hexdigest()
    signature = _digest({'owner': identity, 'vertex_count': len(positions),
                         'triangle_count': len(indices), 'triangle_indices_sha256': topology})
    world_positions = positions @ world[:3, :3].T + world[:3, 3]
    return {'positions': world_positions, 'indices': indices,
            'correspondence_signature': signature,
            'file_sha256': hashlib.sha256(payload).hexdigest(), 'file_bytes': len(payload),
            'owner_identity': _digest(identity), 'triangle_indices_sha256': topology,
            'vertex_count': len(positions), 'triangle_count': len(indices)}


def native_geometry_matches(shape, record, mi):
    """Bind the CPU file witness to the mesh the native ray query really uses."""
    parameters = mi.traverse(shape)
    if 'vertex_positions' not in parameters or 'faces' not in parameters:
        return False
    positions = np.asarray(parameters['vertex_positions'], dtype=np.float64).reshape(-1, 3)
    indices = np.asarray(parameters['faces'], dtype=np.int64).reshape(-1, 3)
    if positions.shape != record['positions'].shape or not np.array_equal(indices, record['indices']):
        return False
    scale = max(float(np.max(np.abs(record['positions']))),
                float(np.max(np.ptp(record['positions'], axis=0))), .001)
    tolerance = 8 * np.finfo(np.float32).eps * scale
    return bool(np.all(np.abs(positions - record['positions']) <= tolerance))


def previous_surface(points, normals, primitive, current, previous):
    """Use native primitive indices and measured barycentrics, with validity."""
    count = len(points)
    prior_points = np.zeros((count, 3), dtype=np.float64)
    prior_normals = np.zeros((count, 3), dtype=np.float64)
    valid = ((primitive >= 0) & (primitive < current['triangle_count'])
             & np.isfinite(points).all(axis=1) & np.isfinite(normals).all(axis=1))
    selected = np.flatnonzero(valid)
    if not len(selected):
        return prior_points, prior_normals, valid
    faces = current['indices'][primitive[selected]]
    now = current['positions'][faces]
    before = previous['positions'][previous['indices'][primitive[selected]]]
    a, b, c = (now[:, i] for i in range(3))
    ab, ac, ap = b - a, c - a, points[selected] - a
    ab2 = np.einsum('ij,ij->i', ab, ab)
    ac2 = np.einsum('ij,ij->i', ac, ac)
    abac = np.einsum('ij,ij->i', ab, ac)
    apab = np.einsum('ij,ij->i', ap, ab)
    apac = np.einsum('ij,ij->i', ap, ac)
    determinant = ab2 * ac2 - abac * abac
    nondegenerate = determinant > np.finfo(np.float64).eps * ab2 * ac2 * 32
    v = np.divide(ac2 * apab - abac * apac, determinant,
                  out=np.zeros_like(determinant), where=nondegenerate)
    w = np.divide(ab2 * apac - abac * apab, determinant,
                  out=np.zeros_like(determinant), where=nondegenerate)
    weights = np.stack([1 - v - w, v, w], axis=1)
    reconstructed = np.einsum('ni,nij->nj', weights, now)
    scale = np.maximum(np.max(np.abs(now), axis=(1, 2)),
                       np.maximum(np.max(np.ptp(now, axis=1), axis=1), .001))
    tolerance = 32 * np.finfo(np.float32).eps * scale
    current_normal = np.cross(ab, ac)
    current_length = np.linalg.norm(current_normal, axis=1)
    old_normal = np.cross(before[:, 1] - before[:, 0], before[:, 2] - before[:, 0])
    old_length = np.linalg.norm(old_normal, axis=1)
    orientation = np.sum(normals[selected] * current_normal, axis=1)
    okay = (nondegenerate & (old_length > np.finfo(np.float64).tiny)
            & (np.min(weights, axis=1) >= -.0001) & (np.max(weights, axis=1) <= 1.0001)
            & (np.linalg.norm(reconstructed - points[selected], axis=1) <= tolerance)
            & (orientation >= .999 * current_length))
    prior_points[selected] = np.einsum('ni,nij->nj', weights, before)
    prior_normals[selected] = np.divide(old_normal, old_length[:, None],
                                        out=np.zeros_like(old_normal), where=old_length[:, None] > 0)
    valid[selected] = okay
    prior_points[~valid] = 0
    prior_normals[~valid] = 0
    return prior_points, prior_normals, valid
