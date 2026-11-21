"""Sequential, durable execution of an immutable measured acceptance contract.

Only the shared service executes work and checkers.  This controller records
their observations, not a second scene and not a general quality oracle.  A
requirement's prose is not proved merely by attaching its ID to a predicate.
Unknown read footprints conservatively bind the whole authored scene.  Explicit
read footprints and actual result/file support permit independent work reuse.
Freshness covers those scene reads, recognized/declared file bytes and the
actual app/provider implementation. Opaque external file, environment or
network reads outside that footprint are not inferred or semantically proved.
"""
from __future__ import annotations

import copy
from contextvars import ContextVar
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import time
from types import SimpleNamespace
import uuid

from .file_lock import exclusive_file_lock
from .provenance import DependencyClosure, file_sha256, implementation_hash
from .store import atomic_json, digest

SCHEMA = 'imaginery.verification-loop/1'
SCOPE = ('Actual service executions, declared measurements, current dependencies '
         'and independent repeated checks; no inferred semantic or visual quality.')
ACTIVE_LOOP_ID = ContextVar('imaginery_active_verification_loop', default=None)
FINAL = '__final__'
MAX_INLINE_RESULT_BYTES = 64_000
MAX_OUTPUT_PROJECTION_BYTES = 8_000
MAX_STRUCTURED_QUERY_BYTES = 16_000
PATH_KEYS = {'path', 'source_path', 'input_path', 'input_files', 'dependencies',
             'image', 'images', 'video', 'mask', 'depth', 'model', 'body_path',
             'output_path', 'image_path', 'mesh_path', 'texture_path', 'preview',
             'manifest_path', 'receipt_path', 'candidate_path', 'alignment_path'}
ASYNC = {'render.start': ('render.status', 'job_id'),
         'authoring.produce': ('authoring.resume', 'session_id'),
         'render.resume': ('render.status', 'job_id'),
         'export.video': ('render.status', 'job_id'),
         'convergence.run': ('convergence.status', 'run_id'),
         'convergence.resume': ('convergence.status', 'run_id'),
         'material.fit': ('material.fit_status', 'run_id'),
         'material.fit_resume': ('material.fit_status', 'run_id')}


def active_loop_id():
    return ACTIVE_LOOP_ID.get()


def _encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def _read_selection(value, selector):
    """Exact query traversal, including literal/empty JSON Pointer keys."""
    if not isinstance(selector, str):
        raise ValueError('Exact query selector must be a string')
    if not selector:
        return value
    if selector.startswith('/'):
        parts = selector[1:].split('/')
        if any(re.search(r'~(?:[^01]|$)', part) for part in parts):
            raise ValueError('Invalid JSON Pointer escape in exact query selector')
        parts = [part.replace('~1', '/').replace('~0', '~') for part in parts]
    else:
        parts = selector.split('.')
        if any(not part for part in parts):
            raise ValueError('Dot selector cannot contain empty path segments')
    try:
        for part in parts:
            if isinstance(value, dict):
                value = value[part]
            elif isinstance(value, list):
                if not re.fullmatch('0|[1-9][0-9]*', part):
                    raise ValueError('A list selector needs its exact nonnegative index')
                value = value[int(part)]
            else:
                raise KeyError(part)
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError('Exact query selector is unavailable: ' + selector) from exc
    return value


def _exact_page(value, selector, offset, maximum):
    if (type(offset) is not int or offset < 0 or type(maximum) is not int or
            not 1 <= maximum <= 1_000_000):
        raise ValueError('Invalid exact byte range')
    selected = _read_selection(value, selector)
    encoded = _encoded(selected)
    if offset > len(encoded):
        raise ValueError('Query offset exceeds the exact selected payload')
    end = min(len(encoded), offset + maximum)
    complete = offset == 0 and end == len(encoded)
    structured = complete and len(encoded) <= MAX_STRUCTURED_QUERY_BYTES
    page = {'selector': selector, 'encoding': 'json-ascii', 'selected_sha256': hashlib.sha256(encoded).hexdigest(),
            'total_bytes': len(encoded), 'offset': offset, 'returned_bytes': end - offset,
            'omitted_prefix_bytes': offset, 'omitted_suffix_bytes': len(encoded) - end,
            'next_offset': end if end < len(encoded) else None, 'complete': complete,
            'text': encoded[offset:end].decode('ascii'), 'value_included': structured}
    if structured:
        page['value'] = copy.deepcopy(selected)
    return page


def _project_result(value):
    """Bounded metadata projection; the exact result always has a receipt."""
    omitted = []
    remaining = MAX_OUTPUT_PROJECTION_BYTES
    def visit(item, path, depth):
        nonlocal remaining
        if isinstance(item, dict) and depth < 3:
            result = {}
            for key, child in item.items():
                projected, kept = visit(child, path + [str(key)], depth + 1)
                if kept:
                    cost = len(_encoded({key: projected}))
                    if cost <= remaining:
                        result[key] = projected
                        remaining -= cost
                    else:
                        omitted.append('.'.join(path + [str(key)]))
            return result, True
        encoded = _encoded(item)
        if len(encoded) <= min(1024, remaining):
            return copy.deepcopy(item), True
        omitted.append('.'.join(path) or '$result')
        return None, False
    projected, kept = visit(value, [], 0)
    if not kept:
        projected = None
    return projected, {'complete': not omitted, 'projection_bytes': len(_encoded(projected)),
                       'omitted_subtree_count': len(omitted), 'omitted_subtrees': omitted[:32],
                       'omitted_subtree_names_count': max(0, len(omitted) - 32)}


class IntegrityError(ValueError):
    """The owned log/receipt cannot support a claimed current acceptance."""


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(name + ' must be a nonempty string')
    return value


def _identity(value):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{32}', value):
        raise ValueError('Invalid verification loop identity')
    return value


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _finite(value):
    if _number(value):
        return True
    if isinstance(value, (list, dict)) and value:
        return all(_finite(x) for x in (value.values() if isinstance(value, dict) else value))
    return False


def _get(value, selector):
    parts = selector if isinstance(selector, list) else selector.strip('/').replace('/', '.').split('.')
    for part in parts:
        if part == '':
            continue
        if isinstance(value, dict):
            value = value[str(part)]
        elif isinstance(value, list):
            if str(part).isdigit():
                value = value[int(part)]
            else:
                value = next(item for item in value if isinstance(item, dict) and item.get('id') == part)
        else:
            raise KeyError(str(part))
    return copy.deepcopy(value)


def _scene(source):
    # Control-plane receipts and UI selection are not authored scene effects.
    return {key: copy.deepcopy(value) for key, value in source.items()
            if key not in {'revision', 'selection', 'workflow'}}


def _goal_identity(source):
    workflow = source.get('workflow', {})
    return {'goal_id': workflow.get('goal_id'), 'goal_hash': digest(workflow.get('goal', {})),
            'criteria_hash': digest(sorted(workflow.get('criteria', []), key=lambda row: row['id']))}


def _select(source, selector):
    if selector == '$source':
        return _scene(source)
    try:
        return _get(source, selector)
    except (KeyError, IndexError, StopIteration, TypeError, ValueError):
        return {'$absent': True}


def _references(value):
    if isinstance(value, dict):
        if set(value) == {'$result'}:
            yield _text(value['$result'], 'Result reference').split('.', 1)[0]
        else:
            for item in value.values():
                yield from _references(item)
    elif isinstance(value, list):
        for item in value:
            yield from _references(item)


def _paths(value, key=None):
    if isinstance(value, dict):
        for name, item in value.items():
            if name not in {'basis', 'basis_before', 'basis_after', 'history', 'attempts'}:
                yield from _paths(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from _paths(item, key)
    elif isinstance(value, str) and key in PATH_KEYS:
        yield value


def _overlap(left, right):
    return (left == '$source' or right == '$source' or left == right or
            left.startswith(right + '.') or right.startswith(left + '.'))


def _changes(before, after, prefix=''):
    if before == after:
        return []
    if isinstance(before, dict) and isinstance(after, dict):
        result = []
        for key in sorted(set(before) | set(after)):
            path = prefix + '.' + key if prefix else key
            if key not in before or key not in after:
                result.append(path)
            else:
                result.extend(_changes(before[key], after[key], path))
        return result
    if isinstance(before, list) and isinstance(after, list):
        if all(isinstance(item, dict) and isinstance(item.get('id'), str) for item in before + after):
            return _changes({x['id']: x for x in before}, {x['id']: x for x in after}, prefix)
    return [prefix or '$source']


def _string_list(value, name):
    if not isinstance(value, list) or any(not isinstance(x, str) or not x for x in value):
        raise ValueError(name + ' must contain strings')
    if len(value) != len(set(value)):
        raise ValueError(name + ' contains duplicate identities')
    return value


def _operation(spec, *, check=False):
    if not isinstance(spec, dict):
        raise ValueError('An executable operation must be an object')
    allowed = {'id', 'operation', 'args', 'reads', 'dependencies', 'effects', 'consumes'}
    if check:
        allowed |= {'assertions', 'requirement_ids'}
    if set(spec) - allowed:
        raise ValueError('Unsupported operation fields: ' + ', '.join(sorted(set(spec) - allowed)))
    _text(spec.get('operation'), 'Operation')
    if spec['operation'].startswith('verification.'):
        raise ValueError('A loop may not invoke its own control operations')
    if spec['operation'] == 'workflow.configure':
        raise ValueError('The original goal and criteria must be configured before verification.create')
    if not isinstance(spec.get('args', {}), dict):
        raise ValueError('Operation args must be an object')
    for name in ('reads', 'effects', 'consumes', 'dependencies'):
        if name in spec:
            _string_list(spec[name], name)
    if check:
        _text(spec.get('id'), 'Check ID')
        assertions = spec.get('assertions')
        if not isinstance(assertions, list) or not assertions:
            raise ValueError('A check requires actual nonempty assertions')
        for assertion in assertions:
            if not isinstance(assertion, dict) or set(assertion) - {'path', 'equals', 'min', 'max', 'finite', 'file'}:
                raise ValueError('Unsupported assertion contract')
            if not isinstance(assertion.get('path'), str):
                raise ValueError('An assertion needs a result path')
            predicates = set(assertion) - {'path'}
            if not predicates:
                raise ValueError('An assertion needs a predicate')
            for key in ('min', 'max'):
                if key in assertion and not _number(assertion[key]):
                    raise ValueError('Numeric assertion bounds must be finite')
            if assertion.get('min', -math.inf) > assertion.get('max', math.inf):
                raise ValueError('Assertion interval is empty')
            if 'finite' in assertion and assertion['finite'] is not True:
                raise ValueError('finite:false cannot prove a measurement')
            if 'file' in assertion:
                rule = assertion['file']
                if rule is not True and not isinstance(rule, dict):
                    raise ValueError('file must be true or a file constraint object')
                if isinstance(rule, dict) and set(rule) - {'sha256', 'min_bytes', 'max_bytes'}:
                    raise ValueError('Unknown file constraint')
                if isinstance(rule, dict):
                    if 'sha256' in rule and not re.fullmatch('[a-f0-9]{64}', str(rule['sha256'])):
                        raise ValueError('File SHA-256 must name exact bytes')
                    for key in ('min_bytes', 'max_bytes'):
                        if key in rule and (type(rule[key]) is not int or rule[key] < 0):
                            raise ValueError('File byte bounds must be nonnegative integers')
    json.dumps(spec, allow_nan=False)


def validate_contract(request):
    """Validate the executable mapping, never infer prose coverage from IDs."""
    if not isinstance(request, dict):
        raise ValueError('Verification contract must be an object')
    allowed = {'intent', 'source_goal_ref', 'requirements', 'gates', 'final_checks',
               'requirement_bindings', 'upgrade_contract_ref', 'contract_sha256', 'external_prerequisites'}
    if set(request) - allowed:
        raise ValueError('Unsupported contract fields: ' + ', '.join(sorted(set(request) - allowed)))
    contract = copy.deepcopy(request)
    _text(contract.get('intent'), 'Original intent')
    if 'source_goal_ref' in contract:
        _text(contract['source_goal_ref'], 'Original goal reference')
    requirements = contract.get('requirements')
    if not isinstance(requirements, list) or not requirements:
        raise ValueError('An immutable contract needs requirements')
    ids = []
    for item in requirements:
        if not isinstance(item, dict) or not {'id', 'text', 'source_ref'} <= set(item):
            raise ValueError('Each requirement needs id, text and source_ref')
        for name in ('id', 'text'):
            _text(item[name], 'Requirement ' + name)
        if not isinstance(item['source_ref'], (str, dict)) or not item['source_ref']:
            raise ValueError('Requirement source_ref must retain its actual source identity')
        ids.append(item['id'])
    _string_list(ids, 'Requirement identities')
    gates = contract.get('gates')
    if not isinstance(gates, list) or not gates:
        raise ValueError('A verification contract needs ordered gates')
    seen, covered, check_ids = set(), set(), set()
    for gate in gates:
        if not isinstance(gate, dict) or set(gate) - {'id', 'requirement_ids', 'depends_on', 'consumes',
                'work', 'checks', 'reads', 'dependencies', 'effects'}:
            raise ValueError('Unsupported gate contract fields')
        identity = _text(gate.get('id'), 'Gate ID')
        if identity == FINAL or identity in seen:
            raise ValueError('Gate IDs must be unique and nonreserved')
        mapped = _string_list(gate.get('requirement_ids', []), 'Gate requirements')
        if not set(mapped) <= set(ids):
            raise ValueError('A gate maps an unknown requirement')
        covered.update(mapped)
        for name in ('depends_on', 'consumes'):
            declared = _string_list(gate.get(name, []), name)
            if not set(declared) <= seen:
                raise ValueError('Prerequisites must precede their ordered gate')
            gate[name] = declared
        for name in ('reads', 'dependencies', 'effects'):
            if name in gate:
                _string_list(gate[name], name)
        if not isinstance(gate.get('work'), list) or not gate['work']:
            raise ValueError('Every gate requires actual work')
        if not isinstance(gate.get('checks'), list) or not gate['checks']:
            raise ValueError('Every gate requires actual checks')
        checked_requirements = set()
        for spec in gate['work'] + gate['checks']:
            check = spec in gate['checks']
            _operation(spec, check=check)
            support = set(spec.get('consumes', [])) | set(_references(spec.get('args', {})))
            if not support <= (seen | ({identity} if check else set())):
                raise ValueError('A result must refer to an earlier producer or this gate work')
            if check:
                spec.setdefault('requirement_ids', list(mapped))
                if not set(_string_list(spec['requirement_ids'], 'Check requirements')) <= set(mapped):
                    raise ValueError('Gate check requirements differ from the gate mapping')
                checked_requirements.update(spec['requirement_ids'])
                if spec['id'] in check_ids:
                    raise ValueError('Check IDs must be globally unique')
                check_ids.add(spec['id'])
        if set(mapped) - checked_requirements:
            raise ValueError('A gate requirement has no actual check')
        seen.add(identity)
    if set(ids) - covered:
        raise ValueError('Missing required gate mapping: ' + ', '.join(sorted(set(ids) - covered)))
    finals = contract.get('final_checks')
    if not isinstance(finals, list) or not finals:
        raise ValueError('Final consumer checks cannot be empty')
    final_covered = set()
    for spec in finals:
        _operation(spec, check=True)
        mapped = _string_list(spec.get('requirement_ids', []), 'Final check requirements')
        if not mapped or not set(mapped) <= set(ids):
            raise ValueError('Final checks must map original requirements')
        final_covered.update(mapped)
        if spec['id'] in check_ids:
            raise ValueError('Check IDs must be globally unique')
        check_ids.add(spec['id'])
        support = set(spec.get('consumes', [])) | set(_references(spec.get('args', {})))
        if not support <= seen:
            raise ValueError('Final check references an unknown producer')
    if set(ids) - final_covered:
        raise ValueError('Missing required final mapping: ' + ', '.join(sorted(set(ids) - final_covered)))
    if contract.get('upgrade_contract_ref'):
        from .upgrade_contract import validate_plan_coverage
        assessed = validate_plan_coverage(contract)
        if not assessed.get('valid') or not assessed.get('ready'):
            raise ValueError('Full upgrade contract is not executable: ' + json.dumps(assessed, ensure_ascii=False))
    json.dumps(contract, allow_nan=False)
    return contract


class VerificationLoop:
    def __init__(self, service, *, create_history=True):
        self.service = service
        self.store = service.store
        self.folder = self.store.project_dir / 'history' / 'verification_loops'
        if create_history:
            self.folder.mkdir(parents=True, exist_ok=True)

    def _folder(self, loop_id):
        return self.folder / _identity(loop_id)

    def _sync_cps_ncl(self, state, event, folder):
        from .verification_context import sync
        return sync(self.service, state, event, folder)

    def _publish_event(self, event):
        """Optional observer hook; its output is never an acceptance verdict."""

    def _checkpoint(self, state):
        atomic_json(Path(state['history_dir']) / 'state.json', state)

    def _append(self, state, kind, payload=None):
        folder = Path(state['history_dir'])
        snapshot = copy.deepcopy(state)
        snapshot.pop('context', None)
        snapshot.pop('context_error', None)
        sequence = state.get('sequence', 0) + 1
        event = {'schema': SCHEMA, 'loop_id': state['loop_id'], 'sequence': sequence,
                 'kind': kind, 'payload': copy.deepcopy(payload or {}), 'state': snapshot,
                 'previous_hash': state.get('event_hash'), 'created_ns': time.time_ns()}
        event['event_hash'] = digest(event)
        path = folder / 'events' / ('%010d.json' % sequence)
        if path.exists():
            raise IntegrityError('An immutable verification event already exists')
        atomic_json(path, event)
        state.update(sequence=sequence, event_hash=event['event_hash'])
        try:
            state['context'] = self._sync_cps_ncl(state, event, folder)
            state.pop('context_error', None)
        except Exception as exc:
            state['context_error'] = type(exc).__name__ + ': ' + str(exc)
            state['status'] = 'needs_repair'
        self._checkpoint(state)
        self._publish_event(copy.deepcopy(event))
        return event

    def _read_events(self, loop_id):
        folder = self._folder(loop_id)
        events, previous, contract_hash = [], None, None
        paths = sorted((folder / 'events').glob('*.json'))
        if not paths:
            raise ValueError('Verification loop not found')
        for number, path in enumerate(paths, 1):
            try:
                event = json.loads(path.read_text(encoding='utf-8'))
                unsigned = {key: value for key, value in event.items() if key != 'event_hash'}
                if (path.name != '%010d.json' % number or event['sequence'] != number or
                        event['loop_id'] != loop_id or event['previous_hash'] != previous or
                        event['event_hash'] != digest(unsigned)):
                    raise IntegrityError('Event hash chain changed at sequence ' + str(number))
                state = event['state']
                observed = digest(state['contract'])
                if contract_hash is None:
                    contract_hash = observed
                if observed != contract_hash or state['contract_hash'] != contract_hash:
                    raise IntegrityError('Immutable original acceptance contract changed')
                previous = event['event_hash']
                events.append(event)
            except (KeyError, TypeError, json.JSONDecodeError) as exc:
                raise IntegrityError('Unreadable verification event: ' + path.name) from exc
        contract_path = folder / 'contract.json'
        if not contract_path.is_file() or digest(json.loads(contract_path.read_text(encoding='utf-8'))) != contract_hash:
            raise IntegrityError('Retained contract bytes changed or disappeared')
        checkpoint = folder / 'state.json'
        if checkpoint.is_file():
            try:
                cached = json.loads(checkpoint.read_text(encoding='utf-8'))
                if cached.get('sequence', 0) > len(events):
                    raise IntegrityError('Append-only history was truncated')
                if cached.get('sequence') == len(events) and cached.get('event_hash') != previous:
                    raise IntegrityError('Checkpoint disagrees with the event chain')
            except json.JSONDecodeError as exc:
                raise IntegrityError('Unreadable verification checkpoint') from exc
        state = copy.deepcopy(events[-1]['state'])
        state.update(sequence=events[-1]['sequence'], event_hash=previous)
        if state['project_id'] != self.store.source['id'] or Path(state['history_dir']) != folder:
            raise IntegrityError('Verification history belongs to another project or folder')
        return state, events

    def _load(self, loop_id, *, context=True):
        state, events = self._read_events(loop_id)
        if context:
            try:
                # The context adapter is idempotent. Replay missed events after
                # a crash between durable controller append and CPS/NCL sync.
                from .verification_context import validate, summary
                context_path = Path(state['history_dir']) / 'cps_ncl_context.json'
                observed_ids = []
                if context_path.is_file():
                    retained = json.loads(context_path.read_text(encoding='utf-8'))
                    validate(retained, project_id=state['project_id'], loop_id=loop_id,
                             contract_hash=state['contract_hash'])
                    observed_ids = retained['observed_events']
                    expected = [event['event_hash'] for event in events]
                    if observed_ids != expected[:len(observed_ids)]:
                        raise IntegrityError('CPS/NCL context is not a prefix of the actual event history')
                    state['context'] = summary(retained, context_path)
                for event in events[len(observed_ids):]:
                    observed = copy.deepcopy(event['state'])
                    observed.update(sequence=event['sequence'], event_hash=event['event_hash'])
                    state['context'] = self._sync_cps_ncl(observed, event, Path(state['history_dir']))
                state.pop('context_error', None)
            except Exception as exc:
                state['context_error'] = type(exc).__name__ + ': ' + str(exc)
                state['status'] = 'needs_repair'
        return state, events

    def _summary(self, state):
        output = copy.deepcopy(state)
        output['scope'] = SCOPE
        output['accepted'] = (state['status'] == 'completed' and not state.get('context_error')
                              and not state['current_blockers'])
        output['remaining_gate_ids'] = [g['id'] for g in state['contract']['gates']
                                        if state['gates'][g['id']]['status'] != 'accepted']
        output['receipt_paths'] = [row['path'] for row in state['receipt_index'].values()]
        output['outputs'], output['output_handles'], output['output_coverage'] = {}, {}, {}
        for identity, node in state['gates'].items():
            if node['status'] != 'accepted' or not node['attempts']:
                continue
            attempt = node['attempts'][-1]
            if 'result_ref' in attempt:
                output['outputs'][identity] = copy.deepcopy(attempt['result_projection'])
                output['output_handles'][identity] = {'loop_id': state['loop_id'], **copy.deepcopy(attempt['result_ref'])}
                output['output_coverage'][identity] = {**copy.deepcopy(attempt['result_coverage']),
                                                     'total_bytes': attempt['result_ref']['total_bytes']}
            elif 'result' in attempt:
                output['outputs'][identity] = copy.deepcopy(attempt['result'])
                output['output_coverage'][identity] = {'complete': True, 'total_bytes': len(_encoded(attempt['result'])),
                                                       'omitted_subtree_count': 0}
        return output

    def _integrity(self, loop_id, exc):
        return {'schema': SCHEMA, 'loop_id': loop_id, 'status': 'integrity_error',
                'accepted': False, 'current_gate': None, 'scope': SCOPE,
                'current_blockers': [{'kind': 'history_integrity', 'message': str(exc)}]}

    def create(self, request, *, _owned_loop_id=None):
        contract = validate_contract(request)
        self.store.refresh()
        original_intent = self.store.snapshot().get('workflow', {}).get('goal', {}).get('intent')
        if original_intent and original_intent != contract['intent']:
            raise ValueError('Verification must retain the active original goal intent')
        loop_id = _identity(_owned_loop_id) if _owned_loop_id is not None else uuid.uuid4().hex
        contract.setdefault('source_goal_ref', 'verification:' + loop_id + '#original-intent')
        if _owned_loop_id is not None:
            binding = self.store.snapshot().get('workflow', {}).get('goal', {}).get('verification_loop')
            if binding != {'loop_id': loop_id, 'contract_hash': digest(contract)}:
                raise ValueError('Preallocated loop identity must already belong to the exact active goal contract')
        folder = self._folder(loop_id)
        if folder.exists():
            prior = folder / 'contract.json'
            unexpected = {path.name for path in folder.iterdir()} - {'contract.json', 'events', 'receipts', 'control.lock'}
            if (_owned_loop_id is None or any((folder / 'events').glob('*.json')) or
                    any((folder / 'receipts').glob('*')) or
                    unexpected or
                    (prior.is_file() and digest(json.loads(prior.read_text())) != digest(contract))):
                raise ValueError('Reserved loop folder contains existing or conflicting execution evidence')
        folder.mkdir(exist_ok=_owned_loop_id is not None)
        (folder / 'events').mkdir(exist_ok=_owned_loop_id is not None)
        (folder / 'receipts').mkdir(exist_ok=_owned_loop_id is not None)
        self.store.refresh()
        source = self.store.snapshot()
        contract.setdefault('source_goal_ref', 'verification:' + loop_id + '#original-intent')
        state = {'schema': SCHEMA, 'loop_id': loop_id, 'project_id': source['id'],
                 'history_dir': str(folder), 'contract': contract,
                 'contract_hash': digest(contract), 'source_goal_ref': contract['source_goal_ref'],
                 'source_goal': _goal_identity(source), 'source_goal_sealed': False,
                 'source_goal_contract': copy.deepcopy(source.get('workflow', {}).get('goal', {})),
                 'source_criteria_contract': copy.deepcopy(source.get('workflow', {}).get('criteria', [])),
                 'status': 'ready', 'current_gate': contract['gates'][0]['id'],
                 'gates': {g['id']: {'status': 'pending', 'attempts': [], 'accepted': None}
                           for g in contract['gates']},
                 'effective_work': {g['id']: copy.deepcopy(g['work']) for g in contract['gates']},
                 'final': {'status': 'pending', 'attempts': [], 'accepted': None},
                 'receipt_index': {}, 'current_blockers': [], 'failures': {},
                 'hypotheses': [], 'accepted_facts': [], 'inflight': None,
                 'pending': None, 'completed_transition': None, 'check_implementations': {},
                 'sequence': 0, 'event_hash': None, 'retry_without_change': 0}
        atomic_json(folder / 'contract.json', contract)
        self._append(state, 'created', {'contract_hash': state['contract_hash'],
                                       'original_requirement_ids': [r['id'] for r in contract['requirements']]})
        return self._summary(state)

    def _gate(self, state, identity):
        if identity == FINAL:
            return {'id': FINAL, 'requirement_ids': [r['id'] for r in state['contract']['requirements']],
                    'checks': state['contract']['final_checks'], 'work': [], 'consumes': []}
        return next(g for g in state['contract']['gates'] if g['id'] == identity)

    def _node(self, state, identity):
        return state['final'] if identity == FINAL else state['gates'][identity]

    def _resolve(self, value, state):
        if isinstance(value, dict) and set(value) == {'$result'}:
            identity, _, selector = value['$result'].partition('.')
            attempts = state['gates'][identity]['attempts']
            if not attempts or not ({'result', 'result_ref'} & set(attempts[-1])):
                raise ValueError('Consumed work result is unavailable: ' + identity)
            attempt = attempts[-1]
            result = self._receipt(state, attempt['result_ref']['receipt_id'])['result'] if 'result_ref' in attempt else attempt['result']
            if 'result_ref' in attempt and digest(result) != attempt['result_ref']['result_sha256']:
                raise IntegrityError('Retained exact work result identity changed')
            return _get(result, selector)
        if isinstance(value, dict):
            return {key: self._resolve(item, state) for key, item in value.items()}
        if isinstance(value, list):
            return [self._resolve(item, state) for item in value]
        return copy.deepcopy(value)

    def _provider(self, operation, args):
        name = args.get('provider_id', operation) if operation == 'factory.invoke' else operation
        folder = self.store.project_dir / 'history' / 'capabilities'
        database = folder / 'coordinator.sqlite3'
        provider, version, active = None, None, None
        # A publication assessment must never reconcile/promote providers or
        # acquire the project's transaction lock. Read the actual authority.
        if database.is_file():
            with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as db:
                row = db.execute('SELECT h.version_id,v.record_json FROM heads h JOIN versions v USING(version_id) WHERE h.provider_id=?', (name,)).fetchone()
            if row:
                version, provider = row[0], json.loads(row[1])
                target = folder / 'activation.sqlite3'
                if target.is_file():
                    with sqlite3.connect(target.as_uri() + '?mode=ro', uri=True) as db:
                        row = db.execute('SELECT version_id FROM active WHERE provider_id=?', (name,)).fetchone()
                    active = row[0] if row else None
        result = {'id': name, 'kind': 'native'}
        if provider:
            path = provider.get('path') or provider.get('implementation_path')
            result.update(kind=provider.get('kind'), registered_hash=provider.get('implementation_hash'),
                          semantic_signature_hash=digest(provider.get('semantic_signature')),
                          activation_status='active' if active == version else 'pending_reconciliation')
            if path:
                resolved = self.store.resolve(path).resolve()
                result.update(path=str(resolved), sha256=file_sha256(resolved) if resolved.is_file() else None)
        else:
            from .capabilities import builtin_specs
            from .store import COMMANDS
            builtin = next((item for item in builtin_specs() if item['id'] == name), None)
            path = (Path(builtin['implementation_path']) if builtin else
                    Path(__file__).with_name('store.py' if name in COMMANDS else 'service.py'))
            result.update(path=str(path.resolve()), sha256=file_sha256(path) if path.is_file() else None)
        return result

    @staticmethod
    def _checker_identity(basis):
        executable = {'.py', '.pyc', '.pyw', '.js', '.cjs', '.mjs', '.so', '.dll', '.dylib', '.exe', '.wasm',
                      '.sh', '.bash', '.zsh', '.ksh', '.csh', '.fish', '.ps1', '.bat', '.cmd', '.command',
                      '.pl', '.pm', '.rb', '.lua', '.r', '.php', '.com', '.jar', '.class', '.node'}
        declared = set(basis.get('declared_dependencies', []))
        def is_body(filename):
            path = Path(filename)
            if path.suffix.lower() in executable:
                return True
            if filename in declared:
                # A declared extensionless command or executable file is
                # conservatively code, regardless of the invoking shell.
                if not path.suffix:
                    return True
                try:
                    return bool(path.stat().st_mode & 0o111)
                except OSError:
                    pass
            return False
        return {'provider': copy.deepcopy(basis['provider']),
                'body_dependencies': {path: sha for path, sha in basis['files'].items()
                                      if is_body(path)}}

    def _basis(self, state, gate, spec, args):
        self.store.refresh()
        source = self.store.snapshot()
        reads = spec.get('reads', gate.get('reads', ['$source']))
        observed = {selector: _select(source, selector) for selector in reads}
        declared = set(gate.get('dependencies', [])) | set(spec.get('dependencies', []))
        files = {}
        input_args = copy.deepcopy(args)
        input_args.pop('output_path', None)
        if spec['operation'] in {'export.glb', 'export.video', 'project.bundle', 'production.export_candidate'}:
            input_args.pop('path', None)
        for name in set(_paths(input_args)) | set(_paths(observed)) | declared:
            if name.startswith(('http://', 'https://', 'data:')):
                if name in declared:
                    raise ValueError('A dependency must be materialized locally: ' + name)
                continue
            path = self.store.resolve(name).resolve()
            files[str(path)] = file_sha256(path) if path.is_file() else None
        # Expand recognized meshes/material manifests to their actual input
        # bytes. Opaque Python/network/environment reads remain outside inference.
        closure_error = None
        try:
            closure = DependencyClosure(observed, self.store.project_dir)
            for path, record in closure.records.items():
                files[path] = record['sha256']
        except (OSError, ValueError, KeyError, TypeError) as exc:
            closure_error = type(exc).__name__ + ': ' + str(exc)
        support = set(gate.get('consumes', [])) | set(spec.get('consumes', [])) | set(_references(spec.get('args', {})))
        support.discard(gate['id'])
        for identity, node in state['gates'].items():
            if identity == gate['id'] or not node.get('accepted'):
                continue
            accepted = node['accepted']
            if (set(files) & set(accepted.get('produced_files', {})) or
                    any(_overlap(read, write) for read in observed for write in accepted.get('effects', []))):
                support.add(identity)
        consumed = {key: (state['gates'][key].get('accepted') or {}).get('proof_hash') for key in sorted(support)}
        return {'loop_id': state['loop_id'], 'gate_id': gate['id'], 'scene_hash': digest(_scene(source)),
                'reads': {key: digest(value) for key, value in observed.items()},
                'files': files, 'declared_dependencies': sorted(str(self.store.resolve(x).resolve()) for x in declared),
                'implementation_hash': implementation_hash(), 'provider': self._provider(spec['operation'], args),
                'operation': spec['operation'], 'args_hash': digest(args),
                'provider_args': {'provider_id': args['provider_id']} if spec['operation'] == 'factory.invoke' and 'provider_id' in args else {},
                'consumed': consumed, 'closure_error': closure_error,
                'source_goal': _goal_identity(source)}

    def validate_evidence_basis(self, basis, state=None):
        errors = []
        self.store.refresh()
        source = self.store.snapshot()
        if state is None:
            try:
                state, _ = self._read_events(basis['loop_id'])
            except (OSError, ValueError, KeyError) as exc:
                return {'current': False, 'errors': [{'kind': 'history_integrity', 'message': str(exc)}]}
        if implementation_hash() != basis.get('implementation_hash'):
            errors.append({'kind': 'implementation_changed'})
        for selector, expected in basis.get('reads', {}).items():
            if digest(_select(source, selector)) != expected:
                errors.append({'kind': 'scene_read_changed', 'selector': selector})
        for filename, expected in basis.get('files', {}).items():
            path = Path(filename)
            actual = file_sha256(path) if path.is_file() else None
            if actual != expected or (expected is None and filename in basis.get('declared_dependencies', [])):
                errors.append({'kind': 'dependency_changed', 'path': filename, 'expected': expected, 'observed': actual})
        if basis.get('closure_error'):
            errors.append({'kind': 'dependency_closure_unknown', 'message': basis['closure_error']})
        provider = self._provider(basis['operation'], basis.get('provider_args', basis.get('args', {})))
        if provider != basis.get('provider'):
            errors.append({'kind': 'provider_body_changed', 'provider_id': provider.get('id')})
        for identity, expected in basis.get('consumed', {}).items():
            actual = (state['gates'].get(identity, {}).get('accepted') or {}).get('proof_hash')
            if expected is None or actual != expected:
                errors.append({'kind': 'consumed_support_changed', 'gate_id': identity})
        goal = _goal_identity(source)
        if basis.get('source_goal') != goal:
            errors.append({'kind': 'source_goal_changed'})
        return {'current': not errors, 'errors': errors}

    def is_basis_current(self, basis):
        return self.validate_evidence_basis(basis)['current']

    def _receipt(self, state, identity):
        entry = state['receipt_index'][identity]
        path = Path(entry['path'])
        try:
            receipt = json.loads(path.read_text(encoding='utf-8'))
            unsigned = {key: value for key, value in receipt.items() if key != 'receipt_hash'}
            if (receipt['id'] != identity or receipt['receipt_hash'] != entry['receipt_hash'] or
                    digest(unsigned) != entry['receipt_hash']):
                raise IntegrityError('Retained invocation evidence changed: ' + identity)
            if receipt.get('arguments_ref'):
                reference = receipt['arguments_ref']
                argument_path = Path(reference['path'])
                if (not argument_path.is_file() or file_sha256(argument_path) != reference['sha256'] or
                        digest(receipt['args']) != reference['value_sha256']):
                    raise IntegrityError('Retained exact invocation arguments changed: ' + identity)
            return receipt
        except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise IntegrityError('Retained invocation evidence is unavailable: ' + identity) from exc

    def _artifacts(self, result):
        files = {}
        for name in _paths(result):
            if name.startswith(('http://', 'https://', 'data:')):
                continue
            path = self.store.resolve(name).resolve()
            if path.is_file():
                files[str(path)] = {'path': str(path), 'sha256': file_sha256(path), 'bytes': path.stat().st_size}
        return list(files.values())

    def _assertions(self, result, assertions):
        observed, artifacts = [], []
        for assertion in assertions:
            try:
                value = _get(result, assertion['path'])
                missing = None
            except (KeyError, IndexError, StopIteration, ValueError, TypeError) as exc:
                value, missing = None, type(exc).__name__ + ': ' + str(exc)
            for predicate, expected in assertion.items():
                if predicate == 'path':
                    continue
                passed = missing is None
                actual = value
                if passed:
                    if predicate == 'equals':
                        passed = type(value) == type(expected) and value == expected
                        if _number(value) and _number(expected):
                            passed = value == expected
                    elif predicate in ('min', 'max'):
                        passed = _number(value) and (value >= expected if predicate == 'min' else value <= expected)
                    elif predicate == 'finite':
                        passed = _finite(value)
                    elif predicate == 'file':
                        path = self.store.resolve(value).resolve() if isinstance(value, str) else None
                        passed = path is not None and path.is_file()
                        if passed:
                            actual = {'path': str(path), 'sha256': file_sha256(path), 'bytes': path.stat().st_size}
                            artifacts.append(actual)
                            if isinstance(expected, dict):
                                passed = (('sha256' not in expected or expected['sha256'] == actual['sha256']) and
                                          actual['bytes'] >= expected.get('min_bytes', 0) and
                                          actual['bytes'] <= expected.get('max_bytes', math.inf))
                observed.append({'path': assertion['path'], 'predicate': predicate,
                                 'expected': copy.deepcopy(expected), 'observed': actual,
                                 'passed': bool(passed), 'error': missing})
        return observed, artifacts

    def _findings(self, result):
        from .operation_status import result_exit_code, PENDING
        findings = []
        if result_exit_code(result, allow_pending=False):
            findings.append({'kind': 'operation_not_accepted', 'operation_status': result.get('status') if isinstance(result, dict) else None})
        def visit(value):
            if not isinstance(value, dict):
                return
            for name in ('current_findings', 'current_blockers', 'findings', 'blockers'):
                if value.get(name):
                    findings.append({'kind': 'checker_findings', 'field': name, 'observed': copy.deepcopy(value[name])})
            if value.get('ok') is False:
                findings.append({'kind': 'operation_rejected'})
            for name in ('result', 'output', 'application', 'acceptance'):
                visit(value.get(name))
        visit(result)
        return findings

    def _new_attempt(self, state, identity):
        node = self._node(state, identity)
        attempt = {'id': uuid.uuid4().hex, 'number': len(node['attempts']) + 1,
                   'status': 'working' if identity != FINAL else 'checking', 'receipt_ids': [],
                   'work_index': 0, 'round': 1, 'check_index': 0, 'rounds': {'1': [], '2': []},
                   'created_ns': time.time_ns(), 'repair_generation': state.get('repair_generation', 0)}
        node['attempts'].append(attempt)
        node['status'] = attempt['status']
        state['status'] = 'running'
        state['current_gate'] = identity
        self._append(state, 'attempt_started', {'gate_id': identity, 'attempt_id': attempt['id']})
        return attempt

    def _dispatch(self, state, identity, spec, *, phase, round_number=0, poll=None):
        gate = self._gate(state, identity)
        args = self._resolve(spec.get('args', {}), state)
        basis_before = self._basis(state, gate, spec, args)
        before_source = self.store.snapshot()
        checker_error = None
        if phase in {'check', 'final_check'}:
            identity_now = self._checker_identity(basis_before)
            # A poll is part of the pinned original invocation, not a new
            # implementation of that checker operation.
            if not poll:
                pinned = state['check_implementations'].get(spec['id'])
                if pinned is None:
                    state['check_implementations'][spec['id']] = identity_now
                elif pinned != identity_now:
                    checker_error = {'kind': 'checker_implementation_changed', 'check_id': spec['id'],
                                     'expected': pinned, 'observed': identity_now}
        receipt_id = uuid.uuid4().hex
        arguments_ref = None
        if len(_encoded(args)) > MAX_INLINE_RESULT_BYTES:
            argument_hash = digest(args)
            argument_folder = Path(state['history_dir']) / 'inputs'
            argument_folder.mkdir(exist_ok=True)
            argument_path = argument_folder / (argument_hash + '.json')
            if argument_path.is_file():
                if digest(json.loads(argument_path.read_text(encoding='utf-8'))) != argument_hash:
                    raise IntegrityError('Immutable invocation argument payload changed')
            else:
                atomic_json(argument_path, args)
            arguments_ref = {'path': str(argument_path), 'sha256': file_sha256(argument_path),
                             'value_sha256': argument_hash, 'bytes': argument_path.stat().st_size}
        state['inflight'] = {'receipt_id': receipt_id, 'gate_id': identity, 'phase': phase,
                             'operation': spec['operation'], 'round': round_number,
                             'check_id': spec.get('id'), 'basis_before': basis_before}
        state['inflight']['args_ref' if arguments_ref else 'args'] = arguments_ref or args
        self._append(state, 'invocation_started', copy.deepcopy(state['inflight']))
        token = ACTIVE_LOOP_ID.set(state['loop_id']) if phase in {'check', 'final_check'} else None
        error, result = checker_error, None
        try:
            if state.get('context_error'):
                error = {'kind': 'context_synchronization_error', 'message': state['context_error']}
            if not error:
                result = self.service.call(spec['operation'], copy.deepcopy(args))
                json.dumps(result, allow_nan=False)
        except Exception as exc:
            error = {'kind': 'invocation_error', 'type': type(exc).__name__, 'message': str(exc)}
            result = None
        finally:
            if token is not None:
                ACTIVE_LOOP_ID.reset(token)
        self.store.refresh()
        after_source = self.store.snapshot()
        basis_after = self._basis(state, gate, spec, args)
        effects = _changes(_scene(before_source), _scene(after_source))
        findings = [error] if error else []
        pending = None
        if isinstance(result, dict) and spec['operation'] in ASYNC and result.get('status') not in {'failed', 'error', 'cancelled', 'completed'}:
            operation, key = ASYNC[spec['operation']]
            handle = result.get(key) or result.get('id')
            if handle:
                pending = {'operation': operation, 'args': {key: handle}}
        if poll and isinstance(result, dict):
            from .operation_status import PENDING
            if result.get('status') in PENDING:
                pending = {'operation': spec['operation'], 'args': args}
        if not error and not pending:
            findings += self._findings(result)
        assertions, check_artifacts = ([], [])
        if phase in {'check', 'final_check'} and not pending and not error:
            assertions, check_artifacts = self._assertions(result, spec['assertions'])
            findings += [{'kind': 'assertion_failed', 'assertion': row} for row in assertions if not row['passed']]
            if effects:
                findings.append({'kind': 'checker_mutated_scene', 'effects': effects})
            for filename in set(basis_before['files']) | set(basis_after['files']):
                if basis_before['files'].get(filename) != basis_after['files'].get(filename):
                    findings.append({'kind': 'checker_mutated_dependency', 'path': filename})
        allowed = spec.get('effects', gate.get('effects', ['$source']))
        if phase == 'work' and any(not any(_overlap(change, effect) for effect in allowed) for change in effects):
            findings.append({'kind': 'undeclared_scene_effect', 'effects': effects, 'allowed': allowed})
        if basis_before['implementation_hash'] != basis_after['implementation_hash'] or basis_before['provider'] != basis_after['provider']:
            findings.append({'kind': 'implementation_changed_during_invocation'})
        if basis_before['source_goal'] != basis_after['source_goal']:
            findings.append({'kind': 'source_goal_changed_during_invocation',
                             'before': basis_before['source_goal'], 'after': basis_after['source_goal']})
        if basis_after['closure_error']:
            findings.append({'kind': 'dependency_closure_unknown', 'message': basis_after['closure_error']})
        for filename in basis_after['declared_dependencies']:
            if basis_after['files'].get(filename) is None:
                findings.append({'kind': 'missing_required_dependency', 'path': filename})
        artifacts = {row['path']: row for row in self._artifacts(result)}
        artifacts.update({row['path']: row for row in check_artifacts})
        receipt = {'schema': SCHEMA, 'id': receipt_id, 'loop_id': state['loop_id'],
                   'contract_hash': state['contract_hash'], 'gate_id': identity, 'phase': phase,
                   'round': round_number, 'check_id': spec.get('id'), 'operation': spec['operation'],
                   'args': args, 'result': result, 'assertions': assertions, 'artifacts': list(artifacts.values()),
                   'basis_before': basis_before, 'basis_after': basis_after, 'effects': effects,
                   'findings': findings, 'created_ns': time.time_ns(),
                   'status': 'failed' if findings else 'pending' if pending else 'passed',
                   'invocation_started_event_hash': state['event_hash']}
        if arguments_ref:
            receipt['arguments_ref'] = arguments_ref
        receipt['receipt_hash'] = digest(receipt)
        path = Path(state['history_dir']) / 'receipts' / (receipt_id + '.json')
        atomic_json(path, receipt)
        state['receipt_index'][receipt_id] = {'path': str(path), 'receipt_hash': receipt['receipt_hash'],
                                             'gate_id': identity, 'phase': phase, 'status': receipt['status'],
                                             'consumed_gate_ids': sorted(set(basis_before['consumed']) | set(basis_after['consumed']))}
        state['inflight'] = None
        attempt = self._node(state, identity)['attempts'][-1]
        attempt['receipt_ids'].append(receipt_id)
        original_spec = copy.deepcopy((poll or {}).get('spec', spec))
        if pending:
            state['pending'] = {'gate_id': identity, 'spec': original_spec, 'poll': pending,
                                'phase': phase, 'round': round_number,
                                'original_receipt_id': (poll or {}).get('original_receipt_id', receipt_id)}
        else:
            state['pending'] = None
        state['completed_transition'] = {'gate_id': identity, 'spec': original_spec,
                                         'receipt_id': receipt_id, 'phase': phase, 'round': round_number}
        self._append(state, 'invocation_finished', {'receipt_id': receipt_id, 'receipt_hash': receipt['receipt_hash'],
                                                   'status': receipt['status'], 'gate_id': identity})
        return receipt

    def _graph(self, state):
        graph = {g['id']: set(g.get('consumes', [])) for g in state['contract']['gates']}
        for gate in state['contract']['gates']:
            for spec in state['effective_work'][gate['id']] + gate['checks']:
                graph[gate['id']].update(spec.get('consumes', []))
                graph[gate['id']].update(_references(spec.get('args', {})))
            graph[gate['id']].discard(gate['id'])
        for receipt_id, entry in state['receipt_index'].items():
            if entry['gate_id'] == FINAL:
                continue
            # The append-only event retains these edges even if a separate
            # receipt is later corrupted and cannot be used as evidence.
            graph[entry['gate_id']].update(entry.get('consumed_gate_ids', []))
            try:
                receipt = self._receipt(state, receipt_id)
                graph[entry['gate_id']].update(receipt['basis_before'].get('consumed', {}))
            except IntegrityError:
                pass
        return graph

    def _ancestors(self, graph, identities):
        result = set(identities)
        while True:
            added = {parent for key in result for parent in graph.get(key, set())} - result
            if not added:
                return result
            result.update(added)

    def _descendants(self, graph, identities):
        result = set(identities)
        while True:
            added = {key for key, parents in graph.items() if parents & result} - result
            if not added:
                return result
            result.update(added)

    def _invalidate(self, state, identities, reason):
        affected = self._descendants(self._graph(state), identities)
        for identity in affected:
            node = state['gates'][identity]
            if node['attempts'] and node['attempts'][-1]['status'] not in {'failed', 'invalidated'}:
                node['attempts'][-1]['status'] = 'invalidated'
                node['attempts'][-1]['invalidated_reason'] = reason
            node.update(status='pending', accepted=None)
        if state['final']['attempts']:
            state['final']['attempts'][-1]['status'] = 'invalidated'
        state['final'].update(status='pending', accepted=None)
        for fact in state['accepted_facts']:
            if fact['gate_id'] in affected or fact['gate_id'] == FINAL:
                fact['current'] = False
        state['pending'] = None
        return [g['id'] for g in state['contract']['gates'] if g['id'] in affected]

    def _trace(self, state, identity, check_ids):
        _, events = self._read_events(state['loop_id'])
        graph = self._graph(state)
        reviewed, corrupt = [], []
        for receipt_id in state['receipt_index']:
            try:
                receipt = self._receipt(state, receipt_id)
                reviewed.append({'receipt_id': receipt_id, 'gate_id': receipt['gate_id'],
                                 'status': receipt['status'], 'receipt_hash': receipt['receipt_hash']})
            except IntegrityError as exc:
                corrupt.append({'receipt_id': receipt_id, 'message': str(exc)})
        if identity == FINAL:
            specs = [spec for spec in state['contract']['final_checks'] if not check_ids or spec['id'] in check_ids]
            requirements = {r for spec in specs for r in spec['requirement_ids']}
            origins = {g['id'] for g in state['contract']['gates'] if requirements & set(g['requirement_ids'])}
            origins.update(x for spec in specs for x in _references(spec.get('args', {})))
            origins.update(x for spec in specs for x in spec.get('consumes', []))
            for receipt_id in state['final']['attempts'][-1]['receipt_ids']:
                try:
                    origins.update(self._receipt(state, receipt_id)['basis_before'].get('consumed', {}))
                except IntegrityError:
                    pass
        else:
            origins = {identity}
        causes = self._ancestors(graph, origins)
        ordered = [g['id'] for g in state['contract']['gates'] if g['id'] in causes]
        return {'history_sequence_range': [1, state['sequence']], 'history_event_count': len(events),
                'history_head_hash': state['event_hash'], 'event_hashes': [event['event_hash'] for event in events],
                'reviewed_invocations': reviewed, 'corrupt_invocations': corrupt,
                'all_gate_ids_reviewed': [g['id'] for g in state['contract']['gates']],
                'work_order_dependencies': {g['id']: g.get('depends_on', []) for g in state['contract']['gates']},
                'consumed_dependencies': {key: sorted(value) for key, value in graph.items()},
                'candidate_cause_gate_ids': ordered, 'earliest_unresolved_gate': ordered[0] if ordered else None,
                'causal_status': 'Prerequisite candidates require repair and renewed measurement; causality is not inferred from a local pass.'}

    def _fail(self, state, identity, findings, *, check_ids=(), kind='check_failed', direct_causes=None):
        trace = self._trace(state, identity, set(check_ids))
        # A local failure identifies its current gate as the repair boundary.
        # Earlier still-current measurements are not disproved merely because
        # they are prerequisite candidates. A final consumer failure requires
        # the wider rewind because local acceptance did not establish delivery.
        causes = list(direct_causes or (trace['candidate_cause_gate_ids'] if identity == FINAL else [identity]))
        if not causes:
            causes = [state['contract']['gates'][0]['id']]
        affected = self._invalidate(state, causes, kind)
        failure_id = uuid.uuid4().hex
        failure = {'id': failure_id, 'kind': kind, 'gate_id': identity,
                   'check_ids': list(check_ids), 'findings': copy.deepcopy(findings),
                   'cause_gate_ids': causes, 'affected_gate_ids': affected,
                   'earliest_unresolved_gate': next(g['id'] for g in state['contract']['gates'] if g['id'] in causes),
                   'cause_scope': 'unresolved_final_prerequisites' if identity == FINAL else 'observed_local_failure_boundary',
                   'requires_repair': True, 'status': 'open', 'trace': trace,
                   'created_ns': time.time_ns()}
        state['failures'][failure_id] = failure
        state['current_blockers'].append(failure_id)
        for cause in trace['candidate_cause_gate_ids']:
            state['hypotheses'].append({'failure_id': failure_id, 'gate_id': cause,
                                        'status': 'unresolved', 'claim': 'Candidate source of the observed failed requirement',
                                        'evidence': trace['history_head_hash']})
        state['gates'][failure['earliest_unresolved_gate']]['status'] = 'needs_repair'
        state['status'] = 'needs_repair'
        state['current_gate'] = failure['earliest_unresolved_gate']
        self._append(state, 'causal_rewind', {'failure_id': failure_id, 'gate_id': identity,
                                           'earliest_unresolved_gate': state['current_gate'],
                                           'affected_gate_ids': affected, 'trace': trace})

    def _revalidate(self, state):
        self.store.refresh()
        source = self.store.snapshot()
        actual_goal = _goal_identity(source)
        if not state.get('source_goal_sealed'):
            permitted = actual_goal == state['source_goal']
            if not permitted:
                # The public create route configures precisely its own loop
                # binding after retaining the contract. This is the only
                # admitted goal change before the first invocation.
                from .workflow import DEFAULT_CRITERIA
                expected_goal = copy.deepcopy(state['source_goal_contract'])
                expected_goal.setdefault('profile', 'generic')
                expected_goal['intent'] = state['contract']['intent']
                expected_goal['verification_loop'] = {'loop_id': state['loop_id'], 'contract_hash': state['contract_hash']}
                expected_criteria = state['source_criteria_contract'] or DEFAULT_CRITERIA
                permitted = (not state['receipt_index'] and
                    source.get('workflow', {}).get('goal') == expected_goal and
                    actual_goal['criteria_hash'] == digest(sorted(expected_criteria, key=lambda row: row['id'])) and
                    state['source_goal']['goal_id'] in {None, actual_goal['goal_id']})
            if permitted:
                original = copy.deepcopy(state['source_goal'])
                state['source_goal'] = actual_goal
                state['source_goal_sealed'] = True
                self._append(state, 'source_goal_sealed', {'before_binding': original, 'sealed': actual_goal})
            else:
                if not any(state['failures'][key]['kind'] == 'source_goal_changed' for key in state['current_blockers']):
                    self._fail(state, state['contract']['gates'][0]['id'],
                               [{'kind': 'source_goal_changed_before_execution', 'expected': state['source_goal'], 'observed': actual_goal}],
                               kind='source_goal_changed', direct_causes=[g['id'] for g in state['contract']['gates']])
                return
        elif actual_goal != state['source_goal']:
            if not any(state['failures'][key]['kind'] == 'source_goal_changed' for key in state['current_blockers']):
                self._fail(state, state['contract']['gates'][0]['id'],
                           [{'kind': 'source_goal_changed', 'expected': state['source_goal'], 'observed': actual_goal}],
                           kind='source_goal_changed', direct_causes=[g['id'] for g in state['contract']['gates']])
            return
        if state.get('completed_transition'):
            pending = copy.deepcopy(state['completed_transition'])
            receipt = self._receipt(state, pending['receipt_id'])
            self._advance(state, pending['gate_id'], pending['spec'], receipt,
                          phase=pending['phase'], round_number=pending['round'])
        if state.get('inflight'):
            inflight = copy.deepcopy(state['inflight'])
            state['inflight'] = None
            self._fail(state, inflight['gate_id'], [{'kind': 'interrupted_unknown_effect', 'invocation': inflight}],
                       kind='interrupted_invocation')
            return
        for identity in [g['id'] for g in state['contract']['gates']] + [FINAL]:
            node = self._node(state, identity)
            accepted = node.get('accepted')
            # Check the partial active attempt too: a host boundary may not
            # turn a stale first pass into a valid independent second pass.
            attempt = node['attempts'][-1] if node['attempts'] else None
            ids = accepted['receipt_ids'] if accepted else (attempt['receipt_ids'] if attempt and attempt['status'] in {'working', 'checking'} else [])
            stale = []
            for receipt_id in ids:
                try:
                    receipt = self._receipt(state, receipt_id)
                except IntegrityError as exc:
                    stale.append({'kind': 'evidence_tampered', 'receipt_id': receipt_id, 'message': str(exc)})
                    continue
                if receipt['status'] != 'passed':
                    continue
                # After work mutates its own declared read scope, the actual
                # post-work state is what a subsequent checker must inspect.
                if receipt['phase'] == 'work':
                    continue
                result = self.validate_evidence_basis(receipt['basis_after'], state)
                stale.extend(result['errors'])
                for artifact in receipt['artifacts']:
                    path = Path(artifact['path'])
                    if not path.is_file() or file_sha256(path) != artifact['sha256']:
                        stale.append({'kind': 'artifact_changed', 'path': str(path), 'receipt_id': receipt_id})
            if accepted:
                for basis in accepted['producer_bases']:
                    # Producer inputs not overwritten by its own work remain
                    # pinned even when checkers only read a produced output.
                    result = self.validate_evidence_basis(basis, state)
                    stale.extend(result['errors'])
                for artifact in accepted['artifacts']:
                    path = Path(artifact['path'])
                    if not path.is_file() or file_sha256(path) != artifact['sha256']:
                        stale.append({'kind': 'artifact_changed', 'path': str(path)})
            elif not stale and attempt and attempt['status'] in {'working', 'checking'}:
                basis_rows, artifacts, _, _ = self._producer_evidence(state, attempt)
                for basis in basis_rows:
                    stale.extend(self.validate_evidence_basis(basis, state)['errors'])
                for artifact in artifacts:
                    path = Path(artifact['path'])
                    if not path.is_file() or file_sha256(path) != artifact['sha256']:
                        stale.append({'kind': 'artifact_changed', 'path': str(path)})
            if stale:
                self._fail(state, identity, stale, kind='stale_evidence',
                           direct_causes=[identity] if identity != FINAL else None)
                return

    def _producer_evidence(self, state, attempt):
        receipts = [self._receipt(state, key) for key in attempt['receipt_ids']]
        effects, produced_files, artifacts = set(), {}, {}
        for receipt in receipts:
            for item in receipt['artifacts']:
                artifacts[item['path']] = item
            if receipt['phase'] == 'work' and receipt['status'] == 'passed':
                effects.update(receipt['effects'])
                for filename, sha in receipt['basis_after']['files'].items():
                    if sha != receipt['basis_before']['files'].get(filename):
                        produced_files[filename] = sha
                for item in receipt['artifacts']:
                    if item['sha256'] != receipt['basis_before']['files'].get(item['path']):
                        produced_files[item['path']] = item['sha256']
        bases = []
        for receipt in receipts:
            if receipt['phase'] != 'work' or receipt['status'] != 'passed':
                continue
            basis = copy.deepcopy(receipt['basis_after'])
            basis['reads'] = {key: sha for key, sha in basis['reads'].items()
                              if not any(_overlap(key, change) for change in effects)}
            basis['files'] = {key: sha for key, sha in basis['files'].items() if key not in produced_files}
            basis['declared_dependencies'] = [key for key in basis['declared_dependencies'] if key not in produced_files]
            bases.append(basis)
        return bases, list(artifacts.values()), sorted(effects), produced_files

    def _accept(self, state, identity, attempt):
        gate = self._gate(state, identity)
        first = [self._receipt(state, key) for key in attempt['rounds']['1']]
        second = [self._receipt(state, key) for key in attempt['rounds']['2']]
        if len(first) != len(gate['checks']) or len(second) != len(gate['checks']):
            raise IntegrityError('No acceptance without two complete independent checker rounds')
        observations = lambda rows: [{'check_id': r['check_id'], 'assertions': r['assertions'],
                                     'artifacts': r['artifacts']} for r in rows]
        if observations(first) != observations(second):
            self._fail(state, identity, [{'kind': 'unstable_independent_check',
                                         'first': observations(first), 'second': observations(second)}],
                       check_ids=[r['check_id'] for r in second], kind='unstable_check')
            return False
        if set(r['id'] for r in first) & set(r['id'] for r in second):
            raise IntegrityError('Independent checks reused the same invocation')
        producer_bases, artifacts, effects, produced_files = self._producer_evidence(state, attempt)
        acceptance = {'gate_id': identity, 'receipt_ids': list(attempt['receipt_ids']),
                      'round_receipt_ids': copy.deepcopy(attempt['rounds']),
                      'artifacts': artifacts, 'producer_bases': producer_bases,
                      'effects': effects, 'produced_files': produced_files,
                      'requirement_ids': gate['requirement_ids'], 'accepted_ns': time.time_ns()}
        acceptance['proof_hash'] = digest(acceptance)
        node = self._node(state, identity)
        node.update(status='accepted', accepted=acceptance)
        attempt['status'] = 'accepted'
        state['accepted_facts'].append({'gate_id': identity, 'current': True,
                                       'proof_hash': acceptance['proof_hash'],
                                       'requirement_ids': gate['requirement_ids'],
                                       'claim': 'Declared assertions passed in two independently invoked stable check rounds',
                                       'receipt_ids': list(attempt['receipt_ids'])})
        for failure_id in list(state['current_blockers']):
            failure = state['failures'][failure_id]
            if (not failure['requires_repair'] and failure['gate_id'] != FINAL and
                    all(state['gates'][key]['status'] == 'accepted' for key in failure['affected_gate_ids'])):
                failure['status'] = 'resolved_by_recheck'
                state['current_blockers'].remove(failure_id)
        self._append(state, 'final_checks_accepted' if identity == FINAL else 'gate_accepted',
                     {'gate_id': identity, 'proof_hash': acceptance['proof_hash']})
        return True

    def _advance(self, state, identity, spec, receipt, *, phase, round_number):
        state['completed_transition'] = None
        attempt = self._node(state, identity)['attempts'][-1]
        if receipt['status'] == 'failed':
            attempt['status'] = 'failed'
            self._fail(state, identity, receipt['findings'],
                       check_ids=[spec['id']] if spec.get('id') else [], kind='work_failed' if phase == 'work' else 'check_failed')
            return
        if receipt['status'] == 'pending':
            state['status'] = 'incomplete'
            return
        if phase == 'work':
            result_bytes = len(_encoded(receipt['result']))
            if result_bytes > MAX_INLINE_RESULT_BYTES:
                path = Path(state['receipt_index'][receipt['id']]['path'])
                attempt['result_ref'] = {'receipt_id': receipt['id'], 'path': str(path),
                                         'receipt_hash': receipt['receipt_hash'], 'receipt_sha256': file_sha256(path),
                                         'result_sha256': digest(receipt['result']), 'total_bytes': result_bytes}
                projection, coverage = _project_result(receipt['result'])
                attempt['result_projection'], attempt['result_coverage'] = projection, coverage
                attempt.pop('result', None)
            else:
                attempt['result'] = copy.deepcopy(receipt['result'])
                for key in ('result_ref', 'result_projection', 'result_coverage'):
                    attempt.pop(key, None)
            attempt['work_index'] += 1
            if attempt['work_index'] == len(state['effective_work'][identity]):
                attempt['status'] = 'checking'
                self._node(state, identity)['status'] = 'checking'
        else:
            attempt['rounds'][str(round_number)].append(receipt['id'])
            attempt['check_index'] += 1
            if attempt['check_index'] == len(self._gate(state, identity)['checks']):
                attempt['check_index'] = 0
                if round_number == 1:
                    attempt['round'] = 2
                else:
                    self._accept(state, identity, attempt)
        self._append(state, 'cursor_advanced', {'gate_id': identity, 'attempt_id': attempt['id'],
                                               'work_index': attempt['work_index'], 'round': attempt['round'],
                                               'check_index': attempt['check_index']})

    def _retry_blocked(self, state, reason):
        state['retry_without_change'] += 1
        state['status'] = 'escalated' if state['retry_without_change'] >= 2 else 'needs_repair'
        self._append(state, 'unchanged_retry_rejected', {'reason': reason, 'count': state['retry_without_change'],
                                                       'required_action': 'Change a traced cause; tail retries cannot close the failure'})
        return self._summary(state)

    def run(self, request):
        if set(request) - {'loop_id', 'max_steps', 'resume', 'cancel'}:
            raise ValueError('run accepts control fields only, never caller evidence')
        loop_id = _identity(request.get('loop_id'))
        if request.get('cancel'):
            return self.cancel({'loop_id': loop_id})
        budget = request.get('max_steps', 32)
        if type(budget) is not int or not 1 <= budget <= 1000:
            raise ValueError('max_steps must be a finite integer from 1 to 1000')
        folder = self._folder(loop_id)
        with exclusive_file_lock(folder / 'control.lock'):
            try:
                state, _ = self._load(loop_id)
            except IntegrityError as exc:
                return self._integrity(loop_id, exc)
            if request.get('resume') is True:
                (folder / 'cancel.json').unlink(missing_ok=True)
                if state['status'] == 'cancelled':
                    state['status'] = 'ready'
                self._append(state, 'resumed')
            self._revalidate(state)
            if state.get('context_error'):
                return self._summary(state)
            if any(state['failures'][key]['requires_repair'] for key in state['current_blockers']):
                return self._retry_blocked(state, 'Unresolved observed failure has no changed repair')
            used = 0
            while used < budget:
                if (folder / 'cancel.json').exists():
                    state['status'] = 'cancelled'
                    self._append(state, 'cancelled', {'operation_boundary': True})
                    return self._summary(state)
                self._revalidate(state)
                if state['status'] in {'needs_repair', 'escalated'} or state.get('context_error'):
                    return self._summary(state)
                identity = next((g['id'] for g in state['contract']['gates']
                                 if state['gates'][g['id']]['status'] != 'accepted'), FINAL)
                node = self._node(state, identity)
                if identity == FINAL and node['status'] == 'accepted':
                    for failure_id in list(state['current_blockers']):
                        state['failures'][failure_id]['status'] = 'resolved_by_final_recheck'
                    state['current_blockers'].clear()
                    for hypothesis in state['hypotheses']:
                        if hypothesis['status'] == 'unresolved':
                            hypothesis['status'] = 'repair_rechecked_without_claiming_unique_cause'
                    state.update(status='completed', current_gate=None)
                    self._append(state, 'completed', {'scope': SCOPE, 'required_count': len(state['contract']['requirements'])})
                    return self._summary(state)
                gate = self._gate(state, identity)
                if identity != FINAL and any(state['gates'][key]['status'] != 'accepted'
                                             for key in gate['depends_on'] + gate['consumes']):
                    raise IntegrityError('Sequential gate reached before its prerequisites')
                attempt = node['attempts'][-1] if node['attempts'] else None
                if attempt is None or attempt['status'] in {'failed', 'invalidated'}:
                    attempt = self._new_attempt(state, identity)
                state.update(status='running', current_gate=identity)
                pending = state.get('pending')
                if pending:
                    if pending['gate_id'] != identity:
                        raise IntegrityError('A pending job belongs to a different active gate')
                    original = pending['spec']
                    polling = {**copy.deepcopy(original), **pending['poll']}
                    receipt = self._dispatch(state, identity, polling, phase=pending['phase'],
                                             round_number=pending['round'], poll=pending)
                    phase, round_number, spec = pending['phase'], pending['round'], original
                elif identity != FINAL and attempt['work_index'] < len(state['effective_work'][identity]):
                    spec = state['effective_work'][identity][attempt['work_index']]
                    phase, round_number = 'work', 0
                    receipt = self._dispatch(state, identity, spec, phase=phase)
                else:
                    spec = gate['checks'][attempt['check_index']]
                    phase, round_number = ('final_check' if identity == FINAL else 'check'), attempt['round']
                    receipt = self._dispatch(state, identity, spec, phase=phase, round_number=round_number)
                used += 1
                self._advance(state, identity, spec, receipt, phase=phase, round_number=round_number)
                if state.get('context_error') or state['status'] in {'needs_repair', 'escalated'}:
                    return self._summary(state)
                if state.get('pending'):
                    state['status'] = 'incomplete'
                    self._append(state, 'awaiting_operation', {'pending': state['pending'], 'used_steps': used})
                    return self._summary(state)
            state['status'] = 'incomplete'
            self._append(state, 'budget_exhausted', {'used_steps': used, 'max_steps': budget,
                                                     'completion_claimed': False})
            return self._summary(state)

    def status(self, request):
        if set(request) != {'loop_id'}:
            raise ValueError('status accepts an owned loop identity only')
        loop_id = _identity(request.get('loop_id'))
        with exclusive_file_lock(self._folder(loop_id) / 'control.lock'):
            try:
                state, _ = self._load(loop_id)
                self._revalidate(state)
                return self._summary(state)
            except IntegrityError as exc:
                return self._integrity(loop_id, exc)

    def cancel(self, request):
        if set(request) != {'loop_id'}:
            raise ValueError('cancel accepts an owned loop identity only')
        loop_id = _identity(request.get('loop_id'))
        folder = self._folder(loop_id)
        if not (folder / 'contract.json').is_file():
            raise ValueError('Verification loop not found')
        # No controller lock: an in-flight service call must not prevent the
        # user from requesting cancellation at its next durable boundary.
        atomic_json(folder / 'cancel.json', {'loop_id': loop_id, 'requested_ns': time.time_ns()})
        return {'loop_id': loop_id, 'status': 'cancellation_requested', 'accepted': False,
                'scope': 'Stops before the next dispatch; an executing operation is retained and never blindly repeated'}

    def repair(self, request):
        allowed = {'loop_id', 'failure_ids', 'cause_gate_ids', 'work_updates', 'changed_dependencies', 'rationale', 'expected_event_hash'}
        if set(request) - allowed:
            raise ValueError('Repair cannot weaken the original requirements, checks, mappings or thresholds')
        loop_id = _identity(request.get('loop_id'))
        with exclusive_file_lock(self._folder(loop_id) / 'control.lock'):
            try:
                state, _ = self._load(loop_id)
            except IntegrityError as exc:
                return self._integrity(loop_id, exc)
            expected = request.get('expected_event_hash')
            if expected is not None:
                if not isinstance(expected, str) or not re.fullmatch('[a-f0-9]{64}', expected):
                    raise ValueError('Repair expected event hash must identify an exact retained head')
                if state['event_hash'] != expected:
                    return {**self._summary(state), 'status': 'requires_reassessment',
                            'expected_event_hash': expected, 'observed_event_hash': state['event_hash'],
                            'reason': 'The verification loop changed before this causal repair could be admitted.'}
            failures = _string_list(request.get('failure_ids', []), 'Repair failure IDs')
            causes = _string_list(request.get('cause_gate_ids', []), 'Repair cause gate IDs')
            if not failures or not causes:
                raise ValueError('Repair must name observed failures and their causal gates')
            if not set(failures) <= set(state['current_blockers']):
                raise ValueError('Repair names an unavailable current failure')
            allowed_causes = set()
            for failure_id in failures:
                failure = state['failures'][failure_id]
                allowed_causes.update(failure['cause_gate_ids'])
                if failure['earliest_unresolved_gate'] not in causes:
                    raise ValueError('Repair must return to the earliest unresolved cause, not retry the tail')
            if not set(causes) <= allowed_causes:
                raise ValueError('Repair cause was not found in the full failure trace')
            updates = copy.deepcopy(request.get('work_updates', {}))
            if not isinstance(updates, dict) or not set(updates) <= set(causes):
                raise ValueError('Work updates must belong to the named causal gates')
            changed, diffs = set(), []
            for identity, work in updates.items():
                if not isinstance(work, list) or not work:
                    raise ValueError('A repair cannot remove required work')
                for spec in work:
                    _operation(spec)
                    support = set(spec.get('consumes', [])) | set(_references(spec.get('args', {})))
                    preceding = {g['id'] for g in state['contract']['gates'][:next(i for i, g in enumerate(state['contract']['gates']) if g['id'] == identity)]}
                    if not support <= preceding:
                        raise ValueError('Repair creates unavailable or forward support')
                previous = state['effective_work'][identity]
                # Original declared inputs and read scopes remain obligations.
                for index, old in enumerate(previous):
                    if index < len(work):
                        for key in ('reads', 'dependencies', 'consumes'):
                            if key in old and not set(old[key]) <= set(work[index].get(key, old[key])):
                                raise ValueError('Repair cannot narrow a retained dependency/read footprint')
                            if key in old:
                                work[index].setdefault(key, copy.deepcopy(old[key]))
                if digest(previous) != digest(work):
                    changed.add(identity)
                    diffs.append({'gate_id': identity, 'old_work_hash': digest(previous), 'new_work_hash': digest(work)})
            dependency_changes = request.get('changed_dependencies', [])
            if not isinstance(dependency_changes, list):
                raise ValueError('changed_dependencies must list actual changed files')
            for change in dependency_changes:
                if not isinstance(change, dict) or set(change) - {'path', 'sha256'}:
                    raise ValueError('A changed dependency needs a path and optional exact hash')
                path = self.store.resolve(_text(change.get('path'), 'Changed dependency path')).resolve()
                if not path.is_file():
                    raise ValueError('A repair dependency is missing')
                actual = file_sha256(path)
                if change.get('sha256', actual) != actual:
                    raise ValueError('Repair dependency bytes differ from the supplied identity')
                linked = False
                for identity in causes:
                    known = []
                    local_check_ids = {check_id for failure_id in failures
                                       if state['failures'][failure_id]['gate_id'] == identity
                                       for check_id in state['failures'][failure_id]['check_ids']}
                    for attempt in state['gates'][identity]['attempts']:
                        for receipt_id in attempt['receipt_ids']:
                            try:
                                receipt = self._receipt(state, receipt_id)
                            except IntegrityError:
                                continue
                            checker_input = (receipt['phase'] == 'check' and receipt['check_id'] in local_check_ids)
                            if checker_input:
                                pinned = state['check_implementations'].get(receipt['check_id'], {})
                                if (str(path) in pinned.get('body_dependencies', {}) or
                                        pinned.get('provider', {}).get('path') == str(path)):
                                    checker_input = False
                            if receipt['phase'] == 'work' or checker_input:
                                basis = receipt['basis_after']
                                if str(path) in basis['files']:
                                    known.append(basis['files'][str(path)])
                                if basis['provider'].get('path') == str(path):
                                    known.append(basis['provider'].get('sha256'))
                    if known:
                        linked = True
                        if actual != known[-1]:
                            changed.add(identity)
                            diffs.append({'gate_id': identity, 'path': str(path), 'old_sha256': known[-1], 'new_sha256': actual})
                if not linked:
                    raise ValueError('Changed dependency was not consumed by the named producer or failed local checker')
            if not changed:
                return self._retry_blocked(state, 'Repair supplied no changed causal work or input/body bytes')
            for failure_id in failures:
                if state['failures'][failure_id]['earliest_unresolved_gate'] not in changed:
                    raise ValueError('The earliest unresolved cause has no actual repair change')
            affected = self._invalidate(state, changed, 'causal_repair')
            for identity, work in updates.items():
                state['effective_work'][identity] = copy.deepcopy(work)
            for failure_id in failures:
                state['failures'][failure_id].update(requires_repair=False, status='awaiting_recheck')
            state['repair_generation'] = state.get('repair_generation', 0) + 1
            state['retry_without_change'] = 0
            state['status'] = 'ready'
            state['current_gate'] = next(g['id'] for g in state['contract']['gates'] if g['id'] in affected)
            self._append(state, 'repair_admitted', {'failure_ids': failures, 'cause_gate_ids': causes,
                                                  'changed_gate_ids': sorted(changed), 'affected_gate_ids': affected,
                                                  'changes': diffs, 'rationale': request.get('rationale')})
            return self._summary(state)

    def history(self, request):
        if set(request) - {'loop_id', 'after_sequence', 'limit'}:
            raise ValueError('History accepts an owned identity and a bounded cursor')
        loop_id = _identity(request.get('loop_id'))
        after, limit = request.get('after_sequence', 0), request.get('limit', 100)
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('Invalid verification history cursor or limit')
        try:
            state, events = self._read_events(loop_id)
        except IntegrityError as exc:
            return self._integrity(loop_id, exc)
        page = [event for event in events if event['sequence'] > after][:limit]
        last = page[-1]['sequence'] if page else after
        return {'schema': SCHEMA, 'loop_id': loop_id, 'events': page,
                'head_sequence': state['sequence'], 'head_hash': state['event_hash'],
                'after_sequence': after, 'next_sequence': last if last < state['sequence'] else None,
                'complete': last >= state['sequence'], 'hash_chain_valid': True}

    def result(self, request):
        """Read an exact owned result, with explicit byte coverage for big data."""
        if set(request) - {'loop_id', 'receipt_id', 'selector', 'offset', 'max_bytes'}:
            raise ValueError('Result reading accepts an owned receipt and a bounded exact selector')
        loop_id = _identity(request.get('loop_id'))
        receipt_id = _identity(request.get('receipt_id'))
        offset, maximum = request.get('offset', 0), request.get('max_bytes', MAX_INLINE_RESULT_BYTES)
        selector = request.get('selector', '')
        state, _ = self._read_events(loop_id)
        if receipt_id not in state['receipt_index']:
            raise ValueError('Receipt does not belong to the named loop')
        receipt = self._receipt(state, receipt_id)
        return {'schema': SCHEMA, 'loop_id': loop_id, 'receipt_id': receipt_id,
                'receipt_hash': receipt['receipt_hash'], 'receipt_path': state['receipt_index'][receipt_id]['path'],
                'receipt_status': receipt['status'], 'full_result_sha256': digest(receipt['result']),
                **_exact_page(receipt['result'], selector, offset, maximum),
                'scope': 'Exact retained invocation result; current goal acceptance is assessed independently'}

    def read(self, request):
        """Read byte pages of an immutable event snapshot without reconciling it."""
        if set(request) - {'loop_id', 'sequence', 'event_hash', 'selector', 'offset', 'max_bytes'}:
            raise ValueError('State reading accepts an owned event identity and a bounded exact selector')
        loop_id = _identity(request.get('loop_id'))
        state, events = self._read_events(loop_id)
        sequence = request.get('sequence', state['sequence'])
        if type(sequence) is not int or not 1 <= sequence <= state['sequence']:
            raise ValueError('Snapshot sequence is outside the owned immutable history')
        event = events[sequence - 1]
        expected = request.get('event_hash', event['event_hash'])
        if not isinstance(expected, str) or not re.fullmatch('[a-f0-9]{64}', expected) or expected != event['event_hash']:
            raise ValueError('Snapshot event identity does not belong to the named loop and sequence')
        selected_state = event['state']
        return {'schema': SCHEMA, 'loop_id': loop_id, 'sequence': sequence,
                'event_hash': event['event_hash'], 'head_sequence': state['sequence'],
                'head_event_hash': state['event_hash'], 'is_head': sequence == state['sequence'],
                'full_state_sha256': digest(selected_state),
                **_exact_page(selected_state, request.get('selector', ''), request.get('offset', 0),
                              request.get('max_bytes', MAX_INLINE_RESULT_BYTES)),
                'scope': 'Exact immutable stored event-state snapshot; sequence and event_hash identify its containing event'}


def summarize_for_host(state, max_findings=6, max_bytes=16_000):
    """Bounded control view with real checker causes and explicit omissions.

The full contract, attempts, receipts and history remain owned by the loop.
This projection never replaces those records as evidence.
"""
    if type(max_findings) is not int or not 1 <= max_findings <= 100:
        raise ValueError('max_findings must be between 1 and 100')
    if type(max_bytes) is not int or not 2048 <= max_bytes <= 1_000_000:
        raise ValueError('Summary byte budget must be between 2048 and 1000000')
    def short(value, depth=0):
        if isinstance(value, str):
            return value if len(value) <= 320 else {'text_prefix': value[:320], 'total_chars': len(value), 'omitted_chars': len(value) - 320}
        if isinstance(value, (dict, list)):
            if depth >= 3:
                return {'retained_value_sha256': digest(value), 'item_count': len(value), 'content_omitted': True}
            if isinstance(value, list):
                return {'items': [short(item, depth + 1) for item in value[:max_findings]],
                        'total_count': len(value), 'omitted_count': max(0, len(value) - max_findings)}
            rows = list(value.items())
            result = {key: short(item, depth + 1) for key, item in rows[:16]}
            if len(rows) > 16:
                result['omitted_field_count'] = len(rows) - 16
            return result
        return value

    blockers, original_ids = [], list(state.get('current_blockers', []))
    for entry in original_ids[:max_findings]:
        failure = state.get('failures', {}).get(entry, {}) if isinstance(entry, str) else entry
        causes = failure.get('cause_gate_ids', [])
        findings = failure.get('findings', [])
        row = {'failure_id': failure.get('id', entry if isinstance(entry, str) else None),
               'kind': failure.get('kind'), 'gate_id': failure.get('gate_id'),
               'cause_scope': failure.get('cause_scope'), 'repair_gate_ids': causes[:16],
               'repair_gate_count': len(causes), 'omitted_repair_gate_count': max(0, len(causes) - 16),
               'earliest_unresolved_gate': failure.get('earliest_unresolved_gate'),
               'requires_repair': failure.get('requires_repair', True),
               'findings': [short(item) for item in findings[:max_findings]],
               'finding_count': len(findings), 'omitted_finding_count': max(0, len(findings) - max_findings)}
        trace = failure.get('trace', {})
        row['trace'] = {'history_event_count': trace.get('history_event_count'),
                        'history_head_hash': trace.get('history_head_hash'),
                        'candidate_cause_gate_count': len(trace.get('candidate_cause_gate_ids', []))}
        node = state.get('final', {}) if failure.get('gate_id') == FINAL else state.get('gates', {}).get(failure.get('gate_id'), {})
        attempts = node.get('attempts', [])
        for attempt in reversed(attempts):
            found = False
            for receipt_id in reversed(attempt.get('receipt_ids', [])):
                reference = state.get('receipt_index', {}).get(receipt_id, {})
                if reference.get('status') != 'failed':
                    continue
                try:
                    receipt = json.loads(Path(reference['path']).read_text(encoding='utf-8'))
                    unsigned = {key: value for key, value in receipt.items() if key != 'receipt_hash'}
                    if digest(unsigned) != reference['receipt_hash'] or receipt.get('receipt_hash') != reference['receipt_hash']:
                        raise IntegrityError('Actual failure receipt changed')
                    if failure.get('check_ids') and receipt.get('check_id') not in failure['check_ids']:
                        continue
                    row['actual_result_handle'] = {'loop_id': state.get('loop_id'), 'receipt_id': receipt_id,
                                                    'receipt_path': reference['path'], 'receipt_hash': reference['receipt_hash']}
                    body, prefix = receipt.get('result'), ''
                    for _ in range(4):
                        if not isinstance(body, dict):
                            break
                        key = next((name for name in ('blockers', 'current_blockers', 'findings', 'current_findings')
                                    if isinstance(body.get(name), list)), None)
                        if key:
                            actual = body[key]
                            row['actual_checker_blockers'] = [short(item) for item in actual[:max_findings]]
                            row['actual_checker_blocker_count'] = len(actual)
                            row['omitted_checker_blocker_count'] = max(0, len(actual) - max_findings)
                            row['actual_result_handle']['selector'] = prefix + key
                            break
                        nested = next((name for name in ('result', 'output') if isinstance(body.get(name), dict)), None)
                        if not nested:
                            break
                        prefix += nested + '.'
                        body = body[nested]
                    found = True
                    break
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    row['evidence_error'] = short(str(exc))
            if found:
                break
        blockers.append(row)
    gates = state.get('gates', {})
    remaining = [key for key, node in gates.items() if node.get('status') != 'accepted']
    summary = {'schema': 'imaginery.verification-host-summary/1', 'loop_id': state.get('loop_id'),
               'status': state.get('status'), 'accepted': state.get('status') == 'completed' and not original_ids and not state.get('context_error'),
               'contract_hash': state.get('contract_hash'), 'source_goal_ref': state.get('source_goal_ref'),
               'current_gate': state.get('current_gate'), 'gate_count': len(gates),
               'accepted_gate_count': len(gates) - len(remaining), 'remaining_gate_count': len(remaining),
               'remaining_gate_ids': remaining[:16], 'omitted_remaining_gate_count': max(0, len(remaining) - 16),
               'blocker_count': len(original_ids), 'blockers': blockers,
               'omitted_failure_count': len(original_ids) - len(blockers),
               'context_error': short(state.get('context_error')),
               'history': {'path': state.get('history_dir'), 'head_sequence': state.get('sequence'),
                           'head_hash': state.get('event_hash')},
               'full_history_retained': True, 'scope': 'Bounded control projection; exact contract, results and attempts remain in owned history',
               'summary_bytes': 0}
    while len(_encoded(summary)) > max_bytes - 32 and summary['blockers']:
        if len(summary['blockers']) > 1:
            summary['blockers'].pop()
            summary['omitted_failure_count'] += 1
        else:
            row = summary['blockers'][0]
            if row.get('actual_checker_blockers'):
                row['omitted_checker_blocker_count'] = row.get('actual_checker_blocker_count', 0)
                row['actual_checker_blockers'] = []
            elif row.get('findings'):
                row['omitted_finding_count'] = row['finding_count']
                row['findings'] = []
            else:
                summary['blockers'].pop()
                summary['omitted_failure_count'] += 1
    summary['summary_bytes'] = len(_encoded(summary))
    summary['summary_bytes'] = len(_encoded(summary))
    return summary


def acceptance(store, loop_id, contract_hash):
    """Publication gate, reading actual owned evidence without dispatching work."""
    controller = VerificationLoop(SimpleNamespace(store=store), create_history=False)
    # No loop lock or context reconciliation here: publication can already own
    # the project's transaction lock while an executing checker owns its loop.
    # All files are published atomically. A changing head yields incomplete.
    try:
        result, events = controller._read_events(loop_id)
        failures, verified_by_round = [], {'1': {}, '2': {}}
        if result.get('contract_hash') != contract_hash:
            failures.append({'kind': 'contract_mismatch'})
        if result['status'] != 'completed' or result['current_blockers']:
            return {'passed': False, 'accepted': False, 'current': False, 'status': result['status'],
                    'loop_id': loop_id, 'contract_hash': result['contract_hash'],
                    'current_gate': result.get('current_gate'), 'current_blockers': result['current_blockers'], 'scope': SCOPE}
        from .verification_context import validate
        context = json.loads((controller._folder(loop_id) / 'cps_ncl_context.json').read_text(encoding='utf-8'))
        validate(context, project_id=result['project_id'], loop_id=loop_id, contract_hash=contract_hash)
        if context['observed_events'] != [event['event_hash'] for event in events]:
            failures.append({'kind': 'context_history_incomplete'})
        for identity in [g['id'] for g in result['contract']['gates']] + [FINAL]:
            node = controller._node(result, identity)
            accepted = node.get('accepted')
            if node['status'] != 'accepted' or not accepted:
                failures.append({'kind': 'unaccepted_gate', 'gate_id': identity})
                continue
            if accepted['proof_hash'] != digest({key: value for key, value in accepted.items() if key != 'proof_hash'}):
                failures.append({'kind': 'acceptance_identity_changed', 'gate_id': identity})
            checks = controller._gate(result, identity)['checks']
            rounds = accepted['round_receipt_ids']
            if (len(rounds['1']) != len(checks) or len(rounds['2']) != len(checks) or
                    set(rounds['1']) & set(rounds['2'])):
                failures.append({'kind': 'missing_independent_checks', 'gate_id': identity})
            for receipt_id in accepted['receipt_ids']:
                receipt = controller._receipt(result, receipt_id)
                if receipt['phase'] in {'check', 'final_check'}:
                    if receipt['status'] != 'passed' or not receipt['assertions'] or not all(row['passed'] for row in receipt['assertions']):
                        failures.append({'kind': 'check_not_passed', 'receipt_id': receipt_id})
                    failures.extend(controller.validate_evidence_basis(receipt['basis_after'], result)['errors'])
                    if identity == FINAL:
                        for assertion in receipt['assertions']:
                            if assertion['predicate'] == 'file' and assertion['passed']:
                                artifact = assertion['observed']
                                if isinstance(artifact, dict) and artifact in accepted['artifacts']:
                                    verified_by_round[str(receipt['round'])][artifact['path']] = artifact
            for basis in accepted['producer_bases']:
                failures.extend(controller.validate_evidence_basis(basis, result)['errors'])
            for artifact in accepted['artifacts']:
                path = Path(artifact['path'])
                if not path.is_file() or file_sha256(path) != artifact['sha256']:
                    failures.append({'kind': 'artifact_changed', 'path': str(path)})
        current_head = sorted((controller._folder(loop_id) / 'events').glob('*.json'))
        if len(current_head) != len(events):
            failures.append({'kind': 'concurrent_history_change'})
        passed = not failures
        verified_artifacts = [artifact for path, artifact in verified_by_round['1'].items()
                              if verified_by_round['2'].get(path) == artifact] if passed else []
        return {'passed': passed, 'accepted': passed, 'current': passed,
                'status': 'completed' if passed else 'invalid_evidence', 'loop_id': loop_id,
                'contract_hash': contract_hash, 'current_gate': result.get('current_gate'),
                'current_blockers': failures, 'verified_artifacts': verified_artifacts, 'scope': SCOPE}
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        return {'passed': False, 'accepted': False, 'current': False, 'status': 'invalid_evidence',
                'loop_id': loop_id, 'contract_hash': contract_hash,
                'current_blockers': [{'kind': 'evidence_integrity', 'message': str(exc)}], 'scope': SCOPE}
