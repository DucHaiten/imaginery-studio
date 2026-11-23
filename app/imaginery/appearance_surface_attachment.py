"""Continuous parent-surface field transfer for editable child meshes.

Closest triangle coordinates are captured once. Current skin and morph fields
are interpolated there, then ordinary child LBS applies to the child's rest
position and offset. This is explicit weight transfer, not a claim that LBS of
an interpolated point equals interpolation of already-skinned triangle points.
"""
from __future__ import annotations

import numpy as np


SCHEMA = 'imaginery.actor-surface-weight-attachment.v1'
PROFILE = 'surface_weight_lbs'
FIELDS = {'anchor_vertex_indices', 'anchor_face_indices', 'anchor_barycentric_weights',
          'anchor_triangle_rest_positions', 'anchor_rest_positions',
          'child_rest_positions', 'rest_offsets', 'eligible_parent_vertices'}


def _closest(points, parent, faces):
    """Exact Euclidean closest point over all supplied triangles, in batches."""
    triangles = parent[faces]
    a = triangles[:, 0]
    ab, ac = triangles[:, 1] - a, triangles[:, 2] - a
    d00 = np.einsum('ij,ij->i', ab, ab)
    d01 = np.einsum('ij,ij->i', ab, ac)
    d11 = np.einsum('ij,ij->i', ac, ac)
    cross = np.cross(ab, ac)
    denominator = np.einsum('ij,ij->i', cross, cross)
    if not len(faces) or np.any(denominator <= 0) or not np.isfinite(denominator).all():
        raise ValueError('Surface attachment requires nondegenerate eligible triangles')
    chosen_faces, chosen_weights = [], []
    # Stable face ordering plus argmin chooses the lowest original face on a tie.
    for first in range(0, len(points), 32):
        point = points[first:first + 32]
        ap = point[:, None] - a[None]
        d20 = np.einsum('nfi,fi->nf', ap, ab)
        d21 = np.einsum('nfi,fi->nf', ap, ac)
        b1 = (d11 * d20 - d01 * d21) / denominator
        b2 = (d00 * d21 - d01 * d20) / denominator
        bary = np.stack((1 - b1 - b2, b1, b2), axis=-1)
        projected = np.einsum('nfk,fki->nfi', bary, triangles)
        delta = point[:, None] - projected
        squared = np.einsum('nfi,nfi->nf', delta, delta)
        squared[~np.all(bary >= 0, axis=2)] = np.inf
        for i, j in ((0, 1), (1, 2), (2, 0)):
            edge = triangles[:, j] - triangles[:, i]
            delta = point[:, None] - triangles[None, :, i]
            t = np.clip(np.einsum('nfi,fi->nf', delta, edge)
                        / np.einsum('fi,fi->f', edge, edge), 0, 1)
            residual = delta - t[:, :, None] * edge
            edge_squared = np.einsum('nfi,nfi->nf', residual, residual)
            better = edge_squared < squared
            candidate = np.zeros_like(bary)
            candidate[:, :, i], candidate[:, :, j] = 1 - t, t
            squared[better], bary[better] = edge_squared[better], candidate[better]
        index = np.argmin(squared, axis=1)
        chosen_faces.append(index)
        chosen_weights.append(bary[np.arange(len(point)), index])
    return np.concatenate(chosen_faces), np.concatenate(chosen_weights)


def bind_coordinates(vertices, parent_vertices, faces, eligible):
    face_indices = np.flatnonzero(eligible[faces].all(axis=1))
    if not len(face_indices):
        raise ValueError('Surface attachment has no fully eligible parent triangle')
    selected, bary = _closest(vertices, parent_vertices, faces[face_indices])
    original_faces = face_indices[selected]
    anchors = faces[original_faces].copy()
    triangle_rest = parent_vertices[anchors].copy()
    point = np.einsum('ni,nij->nj', bary, triangle_rest)
    offsets = vertices - point
    arrays = {'anchor_vertex_indices': anchors, 'anchor_face_indices': original_faces,
        'anchor_barycentric_weights': bary, 'anchor_triangle_rest_positions': triangle_rest,
        'anchor_rest_positions': point, 'child_rest_positions': vertices.copy(),
        'rest_offsets': offsets, 'eligible_parent_vertices': eligible.copy()}
    return arrays, np.linalg.norm(offsets, axis=1)


def validate_coordinates(arrays, count, parent_vertices, faces):
    if set(arrays) != FIELDS:
        raise ValueError('Surface attachment coordinate fields differ from their schema')
    anchors, face_ids = arrays['anchor_vertex_indices'], arrays['anchor_face_indices']
    bary = arrays['anchor_barycentric_weights']
    if (anchors.dtype.kind not in 'iu' or anchors.shape != (count, 3)
            or face_ids.dtype.kind not in 'iu' or face_ids.shape != (count,)
            or np.any(face_ids < 0) or np.any(face_ids >= len(faces))
            or np.any(anchors < 0) or np.any(anchors >= len(parent_vertices))
            or not np.array_equal(anchors, faces[face_ids])
            or bary.shape != (count, 3) or not np.isfinite(bary).all()
            or np.any(bary < 0) or np.any(bary > 1)
            or not np.allclose(bary.sum(axis=1), 1, rtol=0, atol=.000000000001)):
        raise ValueError('Surface attachment triangle correspondence or convex coordinates changed')
    for name, shape in [('anchor_triangle_rest_positions', (count, 3, 3)),
                        ('anchor_rest_positions', (count, 3)),
                        ('child_rest_positions', (count, 3)), ('rest_offsets', (count, 3))]:
        if arrays[name].shape != shape or not np.isfinite(arrays[name]).all():
            raise ValueError('Surface attachment rest coordinate dimensions changed')
    if (not np.array_equal(arrays['anchor_rest_positions'],
            np.einsum('ni,nij->nj', bary, arrays['anchor_triangle_rest_positions']))
            or not np.array_equal(arrays['rest_offsets'],
                arrays['child_rest_positions'] - arrays['anchor_rest_positions'])):
        raise ValueError('Surface attachment retained rest interpolation changed')


def skin_rows(parent, anchors, bary):
    """Aggregate exact convex skin support, never discard a fifth influence."""
    from .appearance_hair import _skin_rows
    indices, weights = _skin_rows(parent, anchors)
    total = np.zeros((len(anchors), len(parent['rig']['joints'])))
    contribution = weights * bary[:, :, None]
    for joint in range(total.shape[1]):
        total[:, joint] = np.sum(np.where(indices == joint, contribution, 0), axis=(1, 2))
    if np.any(np.count_nonzero(total, axis=1) > 4):
        raise ValueError('Surface attachment needs more than four exact skin influences; no support is truncated')
    order = np.argsort(-total, axis=1, kind='stable')[:, :4]
    shares = np.take_along_axis(total, order, axis=1)
    indices = np.zeros((len(anchors), 4), dtype=np.int64)
    weights = np.zeros((len(anchors), 4), dtype=np.float64)
    indices[:, :order.shape[1]], weights[:, :order.shape[1]] = order, shares
    indices[weights == 0] = 0
    return indices, weights
