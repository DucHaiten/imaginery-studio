"""Pure authoring request envelopes, checked before any action is dispatched.

This module reads no project files and performs no source or geometry work.
Ownership, mesh correspondence, relations and source validation remain the
authoritative session's responsibility after this structural preflight.
"""
from __future__ import annotations

import re
import math

from .request_errors import RequestEnvelopeRejected


class AuthoringRequestRejected(RequestEnvelopeRejected):
    """A structurally invalid request has not entered authoring execution."""
    result_scope = 'Pure request-envelope validation before action dispatch; no authoring result or acceptance'


# These checks also preceded every source/geometry write in the old edit path.
# Later geometry/UV/ownership errors are deliberately outside legacy recovery.
LEGACY_RECONCILABLE_ERRORS = frozenset({
    'spatial_relations', 'adopt_type', 'edit_lists', 'exclusive_geometry',
    'adopt_with_edit', 'patch_envelope', 'patch_target',
})


def validate_edit_request(request):
    """Validate only deterministic request shape, without touching a session."""
    def reject(code, message):
        raise AuthoringRequestRejected(code, message, request)
    if not isinstance(request, dict):
        reject('request_object', 'Authoring edit requires an object request')
    for key, label in (('session_id', 'session identity'), ('expected_checkpoint', 'checkpoint identity'),
                       ('action_id', 'action identity')):
        value = request.get(key)
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', value):
            reject('identity', 'Invalid authoring ' + label)
    if type(request.get('base_revision')) is not int or request['base_revision'] < 0:
        reject('revision', 'Authoring requires a nonnegative integer base_revision')
    if 'spatial_relations' in request:
        reject('spatial_relations', 'Spatial relations are retained at session creation and cannot be weakened by an edit')
    adopt = request.get('adopt_current', False)
    if type(adopt) is not bool:
        reject('adopt_type', 'adopt_current must be boolean')
    names = ('patches', 'geometry_edits', 'geometry_brushes', 'uv_edits', 'uv_atlas', 'topology_refinements', 'surface_domains', 'surface_strokes', 'material_coordinates', 'cloth_refinements')
    lists = {key: request.get(key, []) for key in names}
    if any(not isinstance(value, list) for value in lists.values()):
        reject('edit_lists', 'Authoring edits must be explicit lists')
    if sum(bool(lists[key]) for key in names[1:]) > 1:
        reject('exclusive_geometry', 'Choose one geometry edit, brush, UV edit, UV atlas, topology refinement, surface binding or surface stroke transaction')
    if adopt and any(lists.values()):
        reject('adopt_with_edit', 'Adopting current source cannot also submit a new mutation')
    for item in lists['patches']:
        if not isinstance(item, dict) or set(item) != {'target', 'patch'} or not isinstance(item['patch'], dict):
            reject('patch_envelope', 'Authoring patch needs one target and object patch')
        target = item['target']
        if (not isinstance(target, str) or not (target == 'camera' or
                any(target.startswith(prefix) and len(target) > len(prefix)
                    for prefix in ('entity:', 'material:', 'light:')))):
            reject('patch_target', 'Unsupported authoring patch target')
    for key in names[1:]:
        if any(not isinstance(item, dict) or not isinstance(item.get('entity_id'), str)
               or not item['entity_id'] for item in lists[key]):
            reject('geometry_envelope', 'Each authoring geometry, UV or topology operation needs an entity_id object')
    for item in lists['surface_domains']:
        required = {'entity_id', 'expected_mesh_sha256', 'uv_units', 'metre_scale'}
        if not required <= set(item) or set(item) - (required | {'part_id'}):
            reject('surface_binding_envelope', 'Surface binding needs a mesh identity, explicit UV units and metre scale')
        if (not isinstance(item['expected_mesh_sha256'], str) or
                not re.fullmatch('[0-9a-f]{64}', item['expected_mesh_sha256']) or
                item['uv_units'] not in ('metres', 'scaled')):
            reject('surface_binding_envelope', 'Surface binding needs a SHA256 mesh identity and metres or scaled UV units')
        scale = item['metre_scale']
        if (not isinstance(scale, list) or len(scale) != 2 or
                any(isinstance(value, bool) or not isinstance(value, (int, float)) or
                    not math.isfinite(value) or value <= 0 for value in scale) or
                item['uv_units'] == 'metres' and scale != [1, 1]):
            reject('surface_binding_envelope', 'Surface metre_scale must be two finite positive numbers, or [1, 1] for metres')
    if lists['surface_strokes']:
        from .authoring_surface_paint import validate_surface_stroke_requests
        try:
            validate_surface_stroke_requests(lists['surface_strokes'])
        except (ValueError, TypeError) as exc:
            reject('surface_stroke_envelope', str(exc))
    if lists['material_coordinates']:
        from .material_coordinates import validate_requests
        try:
            validate_requests(lists['material_coordinates'])
        except (ValueError, TypeError) as exc:
            reject('material_coordinate_envelope', str(exc))
    if lists['cloth_refinements']:
        from .cloth_normals import validate_requests
        try:
            validate_requests(lists['cloth_refinements'])
        except (ValueError, TypeError) as exc:
            reject('cloth_refinement_envelope', str(exc))
    protected = request.get('protect_fields', [])
    if (not isinstance(protected, list) or any(not isinstance(value, str) or not value for value in protected)
            or len(set(protected)) != len(protected)):
        reject('protect_fields', 'protect_fields must be a list of unique nonempty strings')
    return None


def validate_step_request(request):
    """Reuse the compound operation's pure envelope before it is dispatched.

    Its authoritative envelope differs from edit: it requires a nonempty edit
    and permits observation options, but cannot adopt a source or add protected
    fields. Keep that exact contract in one place. Source-dependent observation
    controls and native execution still run inside the compound operation.
    """
    from .authoring_step import _request
    try:
        _request(request)
    except ValueError as exc:
        raise AuthoringRequestRejected('step_envelope', str(exc), request) from exc
    validate_edit_request(request)
