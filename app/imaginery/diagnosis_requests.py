"""Pure diagnostic request shape; no retained input or worker is consulted."""
from __future__ import annotations

import re

from .diagnosis_interventions import InterventionEnvelopeError, parse_patch_envelope
from .request_errors import RequestEnvelopeRejected


class DiagnosisRequestRejected(RequestEnvelopeRejected):
    """A structural rejection before entering diagnostic execution."""


def validate_probe_request(request):
    def reject(code, message):
        raise DiagnosisRequestRejected(code, message, request)

    if not isinstance(request, dict):
        reject('probe_object', 'Exploratory probe requires an object request')
    if set(request) - {'diagnosis_id', 'patch'}:
        reject('probe_fields', 'Exploratory probe accepts no predictions or target answers')
    if set(request) != {'diagnosis_id', 'patch'}:
        reject('probe_fields', 'Exploratory probe requires diagnosis_id and one patch')
    identity = request['diagnosis_id']
    if not isinstance(identity, str) or not re.fullmatch('[a-f0-9]{32}', identity):
        reject('diagnosis_identity', 'Invalid diagnosis identity')
    try:
        parse_patch_envelope(request['patch'])
    except InterventionEnvelopeError as exc:
        raise DiagnosisRequestRejected(exc.code, str(exc), request) from exc
