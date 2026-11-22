"""Conform an unobserved lower anatomical prior to photographed garment support.

The complete head/neck and every observed skin triangle remain fixed.  This
operator changes positions only, using the supplied current garment and source
observations.  It neither creates an image mask nor changes camera calibration.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve
from scipy.spatial import cKDTree

from .portrait_detail import SurfaceContact, portrait_frame
from .reconstruction import camera_model, project_points, rasterize_mesh
from .reconstruction_surface import surface_self_intersections


def conform_portrait_parts(parts, anatomy, views, categories, frame, *, max_iterations=16):
    """Apply the support operator before outer binding, detail and appearance.

    The input parts remain untouched.  Only the anatomy positions/normals are
    replaced; original vertex indices and the independent garment stay intact.
    """
    if 'anatomy' not in parts or 'clothing' not in parts:
        return parts, {'status': 'not_applicable_no_clothing', 'changed_vertices': 0,
                       'topology_changed': False, 'visual_acceptance': 'NOT_ASSESSED',
                       'pipeline_stage': 'after_garment_closure_before_outer_binding_detail_and_appearance'}
    body, garment = parts['anatomy'], parts['clothing']
    positions, receipt = conform_observed_garment_support(
        body['vertices'], body['faces'], garment['vertices'], garment['faces'],
        views, categories, anatomy['landmark_vertices'], anatomy['face_height_m'],
        frame, max_iterations=max_iterations)
    normals, _ = _normals(positions, np.asarray(body['faces'], dtype=np.int64))
    result = dict(parts)
    result['anatomy'] = {**body, 'vertices': positions, 'normals': normals}
    receipt['pipeline_stage'] = 'after_garment_closure_before_outer_binding_detail_and_appearance'
    receipt['visual_acceptance'] = 'NOT_ASSESSED'
    return result, receipt


def _identity(value):
    value = np.ascontiguousarray(value)
    return hashlib.sha256(value.dtype.str.encode() + str(value.shape).encode() + value.tobytes()).hexdigest()


def _mesh(vertices, faces):
    vertices = np.asarray(vertices, dtype=float)
    raw_faces = np.asarray(faces)
    if (vertices.ndim != 2 or vertices.shape[1] != 3 or not len(vertices)
            or not np.isfinite(vertices).all() or raw_faces.ndim != 2
            or raw_faces.shape[1] != 3 or not len(raw_faces)
            or not np.issubdtype(raw_faces.dtype, np.integer)):
        raise ValueError('Garment support requires finite positions and indexed triangles')
    faces = np.asarray(raw_faces, dtype=np.int64)
    if faces.min() < 0 or faces.max() >= len(vertices):
        raise ValueError('Garment support triangle index is outside the current mesh')
    return vertices, faces


def _normals(vertices, faces):
    cross = np.cross(vertices[faces[:, 1]] - vertices[faces[:, 0]],
                     vertices[faces[:, 2]] - vertices[faces[:, 0]])
    normals = np.zeros_like(vertices)
    for corner in range(3):
        np.add.at(normals, faces[:, corner], cross)
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-30)
    return normals, cross


def _pixels(points, camera):
    xy, depth = project_points(points, camera)
    inside = ((xy[:, 0] >= -.5) & (xy[:, 0] <= camera['width'] - .5)
              & (xy[:, 1] >= -.5) & (xy[:, 1] <= camera['height'] - .5)
              & (depth > camera['near_m']))
    x = np.clip(np.rint(xy[:, 0]).astype(int), 0, camera['width'] - 1)
    y = np.clip(np.rint(xy[:, 1]).astype(int), 0, camera['height'] - 1)
    return inside, x, y, depth


def _clothing_witness(points, observations, tolerance):
    supported = np.zeros(len(points), bool)
    for observation in observations:
        camera = observation['camera']
        inside, x, y, depth = _pixels(points, camera)
        outer_depth = observation['outer_depth'][y, x]
        visible = np.isfinite(outer_depth) & (abs(depth - outer_depth) <= tolerance)
        supported |= inside & visible & observation['foreground'][y, x] & (observation['labels'][y, x] == 4)
    return supported


def conform_observed_garment_support(anatomy_vertices, anatomy_faces,
                                    outer_vertices, outer_faces, views, categories,
                                    landmark_vertices, face_height, frame,
                                    *, max_iterations=16):
    """Return positions and measured receipt, preserving the input topology.

    Only the anatomical prior below the lowest facial anchor by 0.30 face
    heights is eligible.  Source-visible skin, the complete superior region
    and all semantic anchors are exact Dirichlet constraints.  A movable
    point must have a nearby, similarly facing garment triangle with a
    foreground-clothing observation at its actual contact location.

    A smooth displacement field is solved over that eligible region.  Every
    accepted step preserves total orientation relative to the input and is
    checked for self intersection in float32, the export precision.  The
    receipt is geometric evidence; it does not assert visual acceptance.
    """
    initial, faces = _mesh(anatomy_vertices, anatomy_faces)
    outer, outer_faces = _mesh(outer_vertices, outer_faces)
    initial = initial.copy()
    positions = initial.copy()
    raw_anchors = np.asarray(landmark_vertices)
    if (raw_anchors.ndim != 1 or not len(raw_anchors)
            or not np.issubdtype(raw_anchors.dtype, np.integer)
            or raw_anchors.min() < 0 or raw_anchors.max() >= len(initial)):
        raise ValueError('Garment support needs current semantic vertex indices')
    anchors = np.unique(raw_anchors.astype(np.int64))
    face_height = float(face_height)
    if not np.isfinite(face_height) or face_height <= 0:
        raise ValueError('Garment support face height must be positive')
    if len(views) != len(categories):
        raise ValueError('Every garment view must have its original semantic labels')
    if type(max_iterations) is not int or max_iterations < 1:
        raise ValueError('Garment support work budget must be a positive integer')
    current_frame = portrait_frame(frame=frame)
    origin, up = current_frame['origin'], current_frame['up']
    heights = (initial - origin) @ up
    lowest_face = float(heights[anchors].min())
    neck_limit = lowest_face - face_height * .30
    used = np.zeros(len(initial), bool)
    used[np.unique(faces)] = True
    protected_skin = np.zeros(len(initial), bool)
    protected = ~used | (heights >= neck_limit)
    protected[anchors] = True
    anatomy_normals, original_cross = _normals(initial, faces)
    outer_normals, _ = _normals(outer, outer_faces)
    original_area_squared = np.einsum('ij,ij->i', original_cross, original_cross)
    if np.any(original_area_squared <= 1e-30):
        raise ValueError('Anatomical support contains a degenerate triangle')
    observations, observation_rows, witnessed_points, witnessed_normals = [], [], [], []
    observed_outer_faces = np.zeros(len(outer_faces), bool)
    visibility_tolerance = face_height * .012
    coordinate_tolerance = max(float(np.ptp(initial, axis=0).max()), face_height) * float(np.finfo(np.float32).eps) * 8
    for view, source_labels in zip(views, categories):
        if view.get('role') == 'heldout':
            continue
        camera = camera_model(view['camera'])
        foreground = np.asarray(view['mask'], dtype=bool)
        labels = np.asarray(source_labels).squeeze()
        shape = (camera['height'], camera['width'])
        if foreground.shape != shape or labels.shape != shape:
            raise ValueError('Garment source masks must match their current camera')
        anatomical = rasterize_mesh(initial, faces, camera)
        garment = rasterize_mesh(outer, outer_faces, camera)
        skin_pixels = foreground & np.isin(labels, [2, 3]) & anatomical['mask']
        skin_faces = np.unique(anatomical['face_ids'][skin_pixels])
        if len(skin_faces):
            protected_skin[np.unique(faces[skin_faces])] = True
        inside, x, y, depth = _pixels(initial, camera)
        visible_vertices = inside & anatomical['mask'][y, x] & (abs(depth-anatomical['depth'][y, x]) <= visibility_tolerance)
        protected_skin |= visible_vertices & foreground[y, x] & np.isin(labels[y, x], [2, 3])
        clothing_pixels = foreground & (labels == 4) & garment['mask']
        witnessed_faces = np.unique(garment['face_ids'][clothing_pixels])
        observed_outer_faces[witnessed_faces] = True
        if clothing_pixels.any():
            pixel_faces = garment['face_ids'][clothing_pixels]
            barycentric = garment['barycentric'][clothing_pixels].astype(float)
            barycentric /= barycentric.sum(axis=1, keepdims=True)
            witnessed_points.append(np.einsum('ij,ijk->ik', barycentric, outer[outer_faces[pixel_faces]]))
            sampled_normals = np.einsum('ij,ijk->ik', barycentric, outer_normals[outer_faces[pixel_faces]])
            sampled_normals /= np.maximum(np.linalg.norm(sampled_normals, axis=1, keepdims=True), 1e-30)
            witnessed_normals.append(sampled_normals)
        observations.append({'camera': camera, 'foreground': foreground, 'labels': labels,
                             'outer_depth': garment['depth']})
        observation_rows.append({'id': str(view.get('id', '')), 'source_skin_pixels': int(skin_pixels.sum()),
                                 'source_clothing_pixels_on_garment': int(clothing_pixels.sum()),
                                 'witnessed_garment_triangles': len(witnessed_faces),
                                 'foreground_sha256': _identity(foreground), 'semantic_sha256': _identity(labels),
                                 'camera_sha256': hashlib.sha256(json.dumps(camera, sort_keys=True).encode()).hexdigest()})
    protected |= protected_skin
    source_identity = {'anatomy_vertices': _identity(initial), 'anatomy_faces': _identity(faces),
                       'outer_vertices': _identity(outer), 'outer_faces': _identity(outer_faces)}
    receipt = {'method': 'source-supported lower anatomical prior conform with fixed head, neck, observed skin and semantic anchors',
               'scope': 'Measured geometric correction only; native visual review remains separate.',
               'source_identity': source_identity, 'observations': observation_rows,
               'coordinate_frame': {key: np.asarray(value).tolist() for key, value in current_frame.items()},
               'lowest_facial_anchor_height_m': lowest_face, 'fixed_neck_lower_height_m': neck_limit,
               'neck_preservation_face_heights': .30, 'coordinate_tolerance_m': coordinate_tolerance,
               'observed_skin_vertices': int(protected_skin.sum()), 'semantic_anchor_vertices': len(anchors),
               'observed_garment_triangles': int(observed_outer_faces.sum()),
               'input_vertices': len(initial), 'input_triangles': len(faces), 'history': [],
               'topology_changed': False, 'cameras_or_source_observations_changed': False}

    def finish(status, permitted, contact=None, remaining=None):
        displacement = np.linalg.norm(positions-initial, axis=1)
        fixed = ~permitted
        changed = displacement > coordinate_tolerance
        ratio = np.einsum('ij,ij->i', original_cross,
                          np.cross(positions[faces[:, 1]]-positions[faces[:, 0]],
                                   positions[faces[:, 2]]-positions[faces[:, 0]])) / original_area_squared
        receipt.update(status=status, eligible_vertices=int(permitted.sum()), changed_vertices=int(changed.sum()),
                       changed_vertex_ids=np.flatnonzero(changed).tolist(),
                       protected_vertex_ids=np.flatnonzero(fixed).tolist(),
                       protected_displacement_max_m=float(displacement[fixed].max()) if fixed.any() else 0.,
                       observed_skin_displacement_max_m=float(displacement[protected_skin].max()) if protected_skin.any() else 0.,
                       semantic_anchor_displacement_max_m=float(displacement[anchors].max()),
                       maximum_displacement_m=float(displacement.max()), minimum_original_orientation_ratio=float(ratio.min()),
                       corrected_vertices_sha256=_identity(positions), output_faces_sha256=_identity(faces))
        if remaining is not None:
            receipt.update(remaining_outward_vertices=int(np.sum(remaining > coordinate_tolerance)),
                           maximum_remaining_outward_gap_m=float(max(0., remaining.max())) if len(remaining) else 0.)
        return positions, receipt

    possible = used & ~protected
    if not possible.any() or not observed_outer_faces.any():
        return finish('not_applicable_no_observed_lower_garment_support', np.zeros(len(initial), bool))
    contact = SurfaceContact({'vertices': outer, 'faces': outer_faces[observed_outer_faces], 'normals': outer_normals})
    source_points = np.vstack(witnessed_points)
    source_normals = np.vstack(witnessed_normals)
    source_tree = cKDTree(source_points)
    receipt['witnessed_clothing_surface_samples'] = len(source_points)
    receipt['target_witness_method'] = ('exact nearest point on a source-observed garment triangle; '
        'when that point falls outside the observed clothing pixels, use the nearest actual '
        'pixel/triangle surface intersection from the unchanged clothing observations')

    def witnessed_contact(points):
        nearest = contact.closest_exact(points)
        witnessed = _clothing_witness(nearest['points'], observations, visibility_tolerance)
        if not witnessed.all():
            distance, indices = source_tree.query(points[~witnessed])
            nearest['points'][~witnessed] = source_points[indices]
            nearest['normals'][~witnessed] = source_normals[indices]
            nearest['distance'][~witnessed] = distance
        return nearest

    candidates = np.flatnonzero(possible)
    nearest = witnessed_contact(initial[candidates])
    source_supported = _clothing_witness(nearest['points'], observations, visibility_tolerance)
    same_side = np.einsum('ij,ij->i', anatomy_normals[candidates], nearest['normals']) > .05
    lower_target = ((nearest['points']-origin) @ up) < neck_limit
    nearby = nearest['distance'] <= face_height * .75
    allowed = np.zeros(len(initial), bool)
    allowed[candidates[source_supported & same_side & lower_target & nearby]] = True
    receipt['candidate_exclusions'] = {'without_clothing_witness': int((~source_supported).sum()),
                                       'opposite_facing_surface': int((~same_side).sum()),
                                       'target_above_preserved_neck': int((~lower_target).sum()),
                                       'beyond_local_anatomical_extent': int((~nearby).sum())}
    if not allowed.any():
        return finish('not_applicable_no_supported_contact_targets', allowed)
    initial_collisions = surface_self_intersections(initial.astype(np.float32), faces)
    receipt['input_float32_self_intersections'] = len(initial_collisions)
    if len(initial_collisions):
        raise ValueError('Anatomical support already self-intersects before garment conform')
    ids = np.flatnonzero(allowed)
    edges = np.unique(np.sort(np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1), axis=0)
    adjacency = sparse.coo_matrix((np.ones(len(edges)*2),
                                   (np.r_[edges[:, 0], edges[:, 1]], np.r_[edges[:, 1], edges[:, 0]])),
                                  shape=(len(initial), len(initial))).tocsr()
    laplacian = sparse.diags(np.asarray(adjacency.sum(axis=1)).ravel()) - adjacency
    free_laplacian = laplacian[ids][:, ids]
    embedding = face_height * .004
    receipt['target_embedding_m'] = embedding
    remaining = np.empty(0)
    topology_locked = np.zeros(len(initial), bool)
    for iteration in range(max_iterations):
        # A local triangle at the original orientation barrier must not reduce
        # every unrelated garment correction to its vanishing global step.
        # Hold its incident vertices at their current feasible positions, then
        # re-solve the remaining field with exact zero-displacement constraints.
        # The orientation reference and both geometric acceptance gates remain
        # the complete original anatomy throughout this operation.
        current_cross = np.cross(positions[faces[:, 1]]-positions[faces[:, 0]],
                                 positions[faces[:, 2]]-positions[faces[:, 0]])
        current_ratio = np.einsum('ij,ij->i', original_cross, current_cross)/original_area_squared
        near_barrier = np.flatnonzero(current_ratio <= .021)
        if len(near_barrier):
            topology_locked[np.unique(faces[near_barrier])] = True
        free = np.flatnonzero(~topology_locked[ids])
        if not len(free):
            break
        nearest = witnessed_contact(positions[ids])
        witness = _clothing_witness(nearest['points'], observations, visibility_tolerance)
        signed = np.einsum('ij,ij->i', positions[ids]-nearest['points'], nearest['normals'])
        outside = witness & (signed > -embedding + coordinate_tolerance)
        remaining = signed + embedding
        if not outside.any():
            break
        desired = np.zeros((len(ids), 3))
        desired[outside] = nearest['points'][outside] - nearest['normals'][outside]*embedding - positions[ids[outside]]
        weights = np.where(outside, 1., .05)
        system = sparse.diags(weights) + free_laplacian * .8
        delta_free = np.zeros((len(ids), 3))
        delta_free[free] = spsolve(system[free][:, free], (weights[:, None]*desired)[free])
        delta = np.zeros_like(initial)
        delta[ids] = delta_free
        accepted = False
        reasons = []
        step = 1.
        for attempt in range(18):
            proposal = positions + step*delta
            cross = np.cross(proposal[faces[:, 1]]-proposal[faces[:, 0]], proposal[faces[:, 2]]-proposal[faces[:, 0]])
            ratio = np.einsum('ij,ij->i', original_cross, cross)/original_area_squared
            if not np.isfinite(proposal).all() or np.any(ratio <= .02):
                reasons.append('original_orientation'); step *= .5; continue
            collisions = surface_self_intersections(proposal.astype(np.float32), faces)
            if len(collisions):
                reasons.append('float32_self_intersection'); step *= .5; continue
            positions = proposal
            accepted = True
            break
        receipt['history'].append({'iteration': iteration+1, 'source_supported_outward_vertices': int(outside.sum()),
                                   'maximum_outward_gap_m': float(signed[outside].max()), 'accepted': accepted,
                                   'step': step if accepted else 0., 'backtrack_reasons': reasons,
                                   'topology_active_vertices': int(topology_locked[ids].sum()),
                                   'maximum_step_m': float(np.linalg.norm(delta, axis=1).max()*step) if accepted else 0.})
        if not accepted or np.linalg.norm(delta, axis=1).max()*step <= coordinate_tolerance:
            break
    receipt['topology_active_vertex_ids'] = np.flatnonzero(topology_locked & allowed).tolist()
    final_contact = witnessed_contact(positions[ids])
    final_witness = _clothing_witness(final_contact['points'], observations, visibility_tolerance)
    final_gap = np.einsum('ij,ij->i', positions[ids]-final_contact['points'], final_contact['normals'])
    remaining = final_gap[final_witness]
    final_collisions = surface_self_intersections(positions.astype(np.float32), faces)
    if len(final_collisions):
        raise ValueError('Garment conform produced float32 self intersection')
    receipt['output_float32_self_intersections'] = 0
    receipt['final_contact_targets_with_clothing_witness'] = int(final_witness.sum())
    assert np.array_equal(positions[~allowed], initial[~allowed])
    return finish('conformed' if np.any(positions != initial) else 'unchanged_geometry_constraint', allowed,
                  contact=final_contact, remaining=remaining)
