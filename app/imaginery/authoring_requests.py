"""Pure authoring request envelopes, checked before any action is dispatched.

This module reads no project files and performs no source or geometry work.
Ownership, mesh correspondence, relations and source validation remain the
authoritative session's responsibility after this structural preflight.
"""
from __future__ import annotations

import re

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
    names = ('patches', 'geometry_edits', 'geometry_brushes', 'uv_edits', 'uv_atlas', 'topology_refinements')
    lists = {key: request.get(key, []) for key in names}
    if any(not isinstance(value, list) for value in lists.values()):
        reject('edit_lists', 'Authoring edits must be explicit lists')
    if sum(bool(lists[key]) for key in names[1:]) > 1:
        reject('exclusive_geometry', 'Choose one geometry edit, brush, UV edit, UV atlas or topology refinement per transaction')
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
