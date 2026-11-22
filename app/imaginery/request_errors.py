"""Typed rejection of a pure request envelope before an operation is entered.

This type is not evidence that a dispatched operation had no effects. The
continuation controller uses its no-effect receipt path only before persisting
the active action marker; failures after dispatch remain unresolved.
"""
from __future__ import annotations

import hashlib
import json


class RequestEnvelopeRejected(ValueError):
    result_scope = 'Pure request-envelope validation before action dispatch; no operation result or acceptance'

    def __init__(self, code, message, request):
        self.code = code
        payload = json.dumps(request, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        self.arguments_sha256 = hashlib.sha256(payload).hexdigest()
        super().__init__(message)

    def result(self):
        return {'status': 'rejected', 'error_type': type(self).__name__, 'code': self.code,
                'reason': str(self), 'arguments_sha256': self.arguments_sha256,
                'dispatched': False, 'source_changed': False, 'scope': self.result_scope}
