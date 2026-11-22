"""Executable control adapters over the existing service and retained contracts.

The coordinator remains a synchronous, budgeted caller. Image transport returns
exact bytes to a configured host and makes no visual judgement. Diagnosis can
only replace one already declared source field; original checks remain
owned by VerificationLoop.
"""
from __future__ import annotations

import base64
import copy
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re

from .file_lock import exclusive_file_lock
from .provenance import file_sha256, source_basis
from .store import digest

_OWNED_CONTINUATION = ContextVar('imaginery_owned_continuation_dispatch', default=False)
MAX_REVIEW_IMAGE_BYTES = 64000000
MAX_REVIEW_CHUNK_BYTES = 12000


@contextmanager
def owned_continuation_dispatch():
    """A host-owned task.run must not recursively start another host loop."""
    token = _OWNED_CONTINUATION.set(True)
    try:
        yield
    finally:
        _OWNED_CONTINUATION.reset(token)


def _integer(value, name, minimum=0, maximum=1000000):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(name + ' is outside the admitted integer range')
    return value


def _identity(value, length=32):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{%d}' % length, value):
        raise ValueError('Invalid owned identity')
    return value


def _continuation_summary(record):
    names = ('status', 'adapter_id', 'budget', 'current_task_status',
             'current_remaining_count', 'current_basis_matches', 'reason')
    return {'run_id': record.get('id'), **{k: copy.deepcopy(record[k]) for k in names if k in record}}


def run_task(service, request):
    """Run task work, release its lock, then use the configured finite host.

    A retained continuation is resumed before any new TaskDriver invocation, so
    an unacknowledged action or an exhausted budget cannot be bypassed by calling
    the public task.run route again. Host-issued task.run uses the guarded raw
    driver and never re-enters the coordinator.
    """
    from .capabilities import TaskDriver
    from .task_continuation import TaskContinuation
    request = copy.deepcopy(request or {})
    task_id = _identity(request.get('task_id'))
    driver = TaskDriver(service)
    if _OWNED_CONTINUATION.get():
        return driver.run(request)
    continuation = TaskContinuation(service)
    config = continuation._configuration()
    if not config or not config.get('auto_continue', True):
        return driver.run(request)
    index = continuation.folder / ('task-' + task_id + '.json')
    lock = continuation.folder / ('coordinator-' + task_id + '.lock')
    with exclusive_file_lock(lock):
        # The existing continuation journal owns budget/ACK reconciliation.
        if index.is_file():
            with owned_continuation_dispatch():
                outcome = continuation.run({'task_id': task_id})
            return {**driver.read(task_id), 'continuation': _continuation_summary(outcome)}
        result = driver.run(request)  # TaskDriver's task lock is released here.
        if result['status'] in {'completed', 'cancelled', 'requires_replanning'}:
            return result
        if result['status'] == 'WAIT_HOST_PULL':
            return {**result, 'continuation': {'status': 'requires_implementation',
                    'reason': 'The granted continuation actions do not build an absent provider.'}}
        if result['status'] == 'needs_repair' and not result.get('verification_loop'):
            return {**result, 'continuation': {'status': 'requires_inquiry',
                    'reason': 'This task has no owned verification repair scope.'}}
        budget = config.get('continuation_budget', {'max_turns': 16, 'max_elapsed_seconds': 300})
        with owned_continuation_dispatch():
            outcome = continuation.run({'task_id': task_id, **budget})
        return {**driver.read(task_id), 'continuation': _continuation_summary(outcome)}


def _review_manifest(service, request_id=None):
    from .production_review import review_request
    manifest = review_request(service.store)
    if request_id is not None and _identity(request_id, 64) != manifest['request_id']:
        raise ValueError('Visual review request is no longer current')
    retained = json.loads(Path(manifest['request_path']).read_text(encoding='utf-8'))
    if digest(retained) != manifest['request_id']:
        raise ValueError('Retained visual review manifest changed')
    return manifest


def _image_rows(manifest):
    return [dict(row, image_id=role + ':' + row['id'], role=role)
            for role, key in (('view', 'views'), ('reference', 'references'))
            for row in manifest[key]]


def _verified_image(row):
    from PIL import Image
    path = Path(row['path'])
    size = path.stat().st_size
    if size > MAX_REVIEW_IMAGE_BYTES:
        raise ValueError('Review image exceeds the exact-byte transport profile')
    payload = path.read_bytes()
    if len(payload) != size or hashlib.sha256(payload).hexdigest() != row['sha256']:
        raise ValueError('Visual review image bytes changed')
    with Image.open(BytesIO(payload)) as picture:
        dimensions = list(picture.size)
        mime = Image.MIME.get(picture.format, 'application/octet-stream')
        picture.verify()
    return payload, mime, dimensions


def review_context(service, request=None):
    """Read the exact current manifest and verified image handles for the host."""
    request = request or {}
    if set(request) - {'request_id', 'offset', 'limit'}:
        raise ValueError('Review context accepts request identity and image paging only')
    manifest = _review_manifest(service, request.get('request_id'))
    offset = _integer(request.get('offset', 0), 'review image offset')
    limit = _integer(request.get('limit', 16), 'review image page', 1, 32)
    rows = _image_rows(manifest)
    if offset > len(rows):
        raise ValueError('Review image offset exceeds manifest membership')
    images = []
    for row in rows[offset:offset + limit]:
        payload, mime, dimensions = _verified_image(row)
        images.append({'image_id': row['image_id'], 'role': row['role'],
                       'id': row['id'], 'path': row['path'], 'sha256': row['sha256'],
                       'bytes': len(payload), 'mime_type': mime, 'dimensions': dimensions,
                       'read_operation': 'production.review_image',
                       'read_arguments': {'request_id': manifest['request_id'],
                                          'image_id': row['image_id'], 'offset': 0,
                                          'max_bytes': MAX_REVIEW_CHUNK_BYTES}})
    following = offset + len(images)
    return {'status': manifest['status'], 'request_id': manifest['request_id'],
            'schema': manifest['schema'], 'project_id': manifest['project_id'],
            'manifest_path': manifest['request_path'],
            'manifest_sha256': file_sha256(manifest['request_path']),
            'intent': manifest['intent'], 'basis_fingerprint': manifest['basis_fingerprint'],
            'required_parts': manifest['required_parts'],
            'reference_assumptions': manifest['reference_assumptions'],
            'required_view_ids': manifest['required_view_ids'],
            'missing_view_ids': manifest['missing_view_ids'],
            'checks': manifest['checks'], 'visual_requirements': manifest['visual_requirements'],
            'required_reviewers': manifest['required_reviewers'], 'images': images,
            'image_coverage': {'total_count': len(rows), 'offset': offset,
                               'returned_count': len(images),
                               'complete': offset == 0 and following == len(rows)},
            'next_offset': following if following < len(rows) else None,
            'scope': 'Exact manifest and decoded image identities for the configured host; no visual judgement has been produced.'}


def review_image(service, request):
    """Return a bounded byte page of a manifest-owned image, without resizing."""
    if set(request) - {'request_id', 'image_id', 'offset', 'max_bytes'}:
        raise ValueError('Review image accepts an owned image identity and byte paging only')
    manifest = _review_manifest(service, request['request_id'])
    rows = [row for row in _image_rows(manifest) if row['image_id'] == request.get('image_id')]
    if len(rows) != 1:
        raise ValueError('Review image does not belong to the current manifest')
    payload, mime, dimensions = _verified_image(rows[0])
    offset = _integer(request.get('offset', 0), 'review byte offset', 0, len(payload))
    size = _integer(request.get('max_bytes', MAX_REVIEW_CHUNK_BYTES), 'review byte page', 1, MAX_REVIEW_CHUNK_BYTES)
    data = payload[offset:offset + size]
    following = offset + len(data)
    return {'status': 'image_bytes', 'request_id': manifest['request_id'],
            'image_id': rows[0]['image_id'], 'sha256': rows[0]['sha256'],
            'mime_type': mime, 'dimensions': dimensions, 'total_bytes': len(payload),
            'offset': offset, 'returned_bytes': len(data),
            'next_offset': following if following < len(payload) else None,
            'complete': offset == 0 and following == len(payload),
            'encoding': 'base64', 'data': base64.b64encode(data).decode('ascii'),
            'scope': 'Exact original image bytes; host owns any subsequent visual interpretation.'}


def _inquiry(reason, **binding):
    return {'status': 'requires_inquiry', 'reason': reason, **binding,
            'scope': 'Only one already declared source field can be mapped from a retained diagnosis trial.'}


def _field_parent(value, field):
    """Locate an existing nested field without creating or replacing siblings."""
    keys = field.split('.')
    if not all(keys):
        return None
    for key in keys[:-1]:
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return (value, keys[-1]) if isinstance(value, dict) and keys[-1] in value else None


def _native_diagnosis_dependencies(folder, contract, trial, measured):
    """Keep actual consumer bytes in the verification dependency footprint."""
    baseline_path = folder / 'baseline.json'
    baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    paths = [folder / 'source.json', Path(contract['source_manifest']), baseline_path]
    paths.extend(Path(path) for path in contract['context_files'])
    for result in (baseline, trial, measured):
        paths.extend(Path(row['path']) for row in result['measurement'].get('artifacts', []))
        run = Path(result['actual_receipt']['run_path'])
        paths.extend(run / name for name in ('input.json', 'output.json', 'receipt.json'))
    # Frozen sources and native renders declare their assets in these manifests.
    # Reading a JSON metadata reference alone would not track its payload bytes.
    for path in list(paths):
        if path.suffix == '.json':
            value = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(value, dict) and value.get('kind') == 'retained_dependency_manifest':
                paths.extend(path.parent / row['path'] if value.get('paths_relative_to') == 'manifest'
                             else Path(row['path']) for row in value['files'])
    return list(dict.fromkeys(paths))


def repair_from_diagnosis(service, request):
    """Map one demonstrated source field into unchanged loop work/check scope."""
    from .diagnosis import Diagnosis
    from .diagnosis_interventions import patch_operation
    from .verification_loop import VerificationLoop
    allowed = {'loop_id', 'failure_ids', 'cause_gate_id', 'diagnosis_id', 'trial_id', 'work_index', 'rationale'}
    if set(request) - allowed:
        raise ValueError('Diagnosis mapping cannot replace observations, checks or original requirements')
    loop_id = _identity(request['loop_id'])
    diagnosis_id = _identity(request['diagnosis_id'])
    trial_id = _identity(request['trial_id'])
    failures = request.get('failure_ids')
    if not isinstance(failures, list) or not failures or not all(isinstance(x, str) for x in failures):
        raise ValueError('Diagnosis mapping requires current failure identities')
    cause = request['cause_gate_id']
    controller = VerificationLoop(service)
    with exclusive_file_lock(controller._folder(loop_id) / 'control.lock'):
        state, _ = controller._load(loop_id)
        for identity in failures:
            if identity not in state['current_blockers']:
                raise ValueError('Diagnosis mapping names an unavailable failure')
            failure = state['failures'][identity]
            if cause not in failure['cause_gate_ids'] or failure['earliest_unresolved_gate'] != cause:
                raise ValueError('Diagnosis mapping must repair the earliest observed causal gate')
        work = copy.deepcopy(state['effective_work'][cause])
        event_hash = state['event_hash']
    driver = Diagnosis(service)
    folder, record, contract = driver._read(diagnosis_id)
    trial = next((row for row in record['trials'] if row['id'] == trial_id), None)
    if trial is None:
        raise ValueError('Diagnosis mapping requires an actual retained trial')
    trial_path = folder / (trial_id + '.trial.json')
    if json.loads(trial_path.read_text(encoding='utf-8')) != trial:
        raise ValueError('Retained diagnosis trial bytes differ from its recorded intervention')
    patch = trial['patch']
    binding = {'loop_id': loop_id, 'diagnosis_id': diagnosis_id, 'trial_id': trial_id}
    retained_source = json.loads((folder / 'source.json').read_text(encoding='utf-8'))
    try:
        operation = patch_operation(retained_source, patch, root=folder / 'input')
    except ValueError as exc:
        return _inquiry('The trial is outside the admitted source intervention profile: ' + str(exc), **binding)
    operation_name = operation['operation']
    if operation_name == 'authoring.edit':
        return _inquiry('A measured mesh or UV intervention applies through its owning authoring checkpoint; '
                        'the task continuation retains that applied repair as evidence for its existing production work.',
                        required_operation='diagnosis.repair', requires_authoring_binding=True, **binding)
    target_id = operation['args']['id']
    field = patch['field']
    candidates = [i for i, spec in enumerate(work)
                  if spec.get('operation') == operation_name
                  and spec.get('args', {}).get('id') == target_id
                  and _field_parent(spec.get('args', {}).get('patch', {}), field) is not None]
    if 'work_index' in request:
        selected = _integer(request['work_index'], 'work index', 0, max(0, len(work) - 1))
        candidates = [selected] if selected in candidates else []
    if len(candidates) != 1:
        return _inquiry('No unique existing ' + operation_name + ' work item owns the demonstrated source field.', **binding)
    index = candidates[0]
    container, key = _field_parent(work[index]['args']['patch'], field)
    if container[key] == patch['value']:
        return _inquiry('The demonstrated value does not change the retained causal work.', **binding)
    service.store.refresh()
    if source_basis(service.store.snapshot(), service.store.project_dir) != contract['original_current_basis']:
        raise ValueError('Diagnosis input differs from the current scene')
    measured = service.call('diagnosis.repair', {'diagnosis_id': diagnosis_id,
                                              'trial_id': trial_id, 'apply': False})
    if measured.get('passed') is not True:
        return _inquiry('The independent repair probe did not satisfy every original diagnosis observation.',
                        diagnosis_check=measured, **binding)
    service.store.refresh()
    if source_basis(service.store.snapshot(), service.store.project_dir) != contract['original_current_basis']:
        return {'status': 'requires_reassessment', **binding,
                'reason': 'The current scene changed during the independent diagnosis probe.'}
    with exclusive_file_lock(controller._folder(loop_id) / 'control.lock'):
        current, _ = controller._load(loop_id)
        if current['event_hash'] != event_hash or current['effective_work'][cause] != work:
            return {'status': 'requires_reassessment', **binding,
                    'reason': 'The verification loop changed during the independent diagnosis probe.'}
    before = copy.deepcopy(container[key])
    container[key] = copy.deepcopy(patch['value'])
    evidence = [folder / 'contract.json', trial_path,
                folder / (measured['id'] + '.repair.json')]
    if contract.get('native'):
        evidence.extend(_native_diagnosis_dependencies(folder, contract, trial, measured))
        evidence = list(dict.fromkeys(evidence))
    work[index]['dependencies'] = list(dict.fromkeys(work[index].get('dependencies', []) + [str(p) for p in evidence]))
    result = service.call('verification.repair', {'loop_id': loop_id, 'failure_ids': failures,
        'cause_gate_ids': [cause], 'work_updates': {cause: work},
        'expected_event_hash': event_hash,
        'rationale': request.get('rationale') or 'Use the independently remeasured retained source intervention; retain all original loop checks.'})
    return {**result, 'diagnosis_mapping': {**binding, 'cause_gate_id': cause,
        'work_index': index, 'operation': operation_name,
        'target': patch.get('target', 'entity:' + target_id), 'field': field,
        **({'entity_id': target_id} if operation_name == 'entity.update' else {'target_id': target_id}),
        'old_value': before, 'new_value': copy.deepcopy(patch['value']),
        'diagnosis_checks': measured['checks'],
        'evidence': [{'path': str(path), 'sha256': file_sha256(path)} for path in evidence],
        'scope': 'Original diagnosis observations passed; original loop requirements and checks must still be re-executed.'}}
