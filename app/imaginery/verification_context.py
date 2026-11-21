"""CPS contract records and NCL replay for an owned verification loop.

The loop controller owns execution and measured predicates.  This adapter keeps
the original intent, observations and causal repair history in the existing CPS
and NCL formats.  Recorded observations never certify subjective quality or a
physical outcome.  Nothing here edits the authored scene.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from . import cps, narrative
from .store import atomic_json, digest

SCHEMA = 'imaginery.verification-context/1'


def _event_identity(event):
    return event.get('event_hash') or event.get('hash') or digest(event)


def _event_reference(event):
    """Keep an exact hash reference to the separately retained replay snapshot."""
    compact={key:copy.deepcopy(value) for key,value in event.items() if key!='state'}
    if 'state' in event:
        state=event['state']
        compact['state_sha256']=digest(state)
        compact['state_summary']={key:copy.deepcopy(state.get(key)) for key in
                                  ('loop_id','status','current_gate','contract_hash')}
    return compact


def _contract(state, folder):
    if isinstance(state.get('contract'), dict):
        return copy.deepcopy(state['contract'])
    path = Path(folder) / 'contract.json'
    if path.is_file():
        return json.loads(path.read_text(encoding='utf-8'))
    raise ValueError('Verification context needs the actual retained contract')


def _record(context, name, payload, *, role='host', refs=()):
    kernel = context['cps']['kernel']
    context['cps'] = cps.apply(context['cps'], {
        'action': 'record', 'expected_version': kernel['version'],
        'role': role, 'type': name, 'payload': payload, 'basis_refs': list(refs),
    }, {'id': context['project_id']})


def validate(context, *, project_id=None, loop_id=None, contract_hash=None):
    if context.get('schema') != SCHEMA:
        raise ValueError('Unsupported verification context')
    for key, expected in [('project_id', project_id), ('loop_id', loop_id),
                          ('contract_hash', contract_hash)]:
        if expected is not None and context.get(key) != expected:
            raise ValueError('Verification context binding changed: ' + key)
    cps.validate_kernel(context['cps'])
    narrative.validate_narrative(context['ncl'], context['project_id'])
    events = context['observed_events']
    if len(events) != len(set(events)):
        raise ValueError('A verification observation was recorded twice')
    replayed = narrative.replay(context['ncl'], project_id=context['project_id'])
    canon = replayed['canon'].get('verification', {})
    if (canon.get('contract_hash') != context['contract_hash'] or
            canon.get('observed_events') != events):
        raise ValueError('NCL replay does not reproduce the retained loop history')
    return replayed


def sync(service, state, event, folder):
    """Idempotently accept one already emitted controller event.

    A failed write is retried with the same event identity.  The state is derived
    from controller receipts, not a new authority allowed to mark gates passed.
    """
    folder = Path(folder)
    contract = _contract(state, folder)
    contract_hash = digest(contract)
    loop_id = state.get('loop_id') or state.get('id') or folder.name
    project_id = service.store.source['id']
    identity = _event_identity(event)
    path = folder / 'cps_ncl_context.json'
    if path.is_file():
        context = json.loads(path.read_text(encoding='utf-8'))
        validate(context, project_id=project_id, loop_id=loop_id,
                 contract_hash=contract_hash)
        if identity in context['observed_events']:
            return summary(context, path)
    else:
        intent = contract.get('intent') or contract.get('goal')
        if isinstance(intent, dict):
            intent = intent.get('intent') or intent.get('text')
        if not isinstance(intent, str) or not intent.strip():
            raise ValueError('CPS context cannot substitute an empty original intent')
        context = {'schema': SCHEMA, 'project_id': project_id,
                   'loop_id': loop_id, 'contract_hash': contract_hash,
                   'observed_events': [], 'ncl': {},
                   'cps': cps.start({'utterance': intent, 'explicit': True,
                                     'profile': 'FULL',
                                     'features': {'system': True, 'replay': True}},
                                    {'id': project_id})}
        required = [item['id'] for item in contract['requirements']]
        _record(context, 'IntentField', {
            'source_utterance_id': 'utterance-1', 'original_intent': intent,
            'contract_hash': contract_hash,
            'interpretation': 'Execute the retained requirements without weakening them',
        })
        _record(context, 'ConstraintSet', {'items': copy.deepcopy(contract['requirements'])})
        _record(context, 'OutputContract', {
            'format': 'verified editable production artifact and execution evidence',
            'required_ids': required, 'excluded_ids': [],
            'contract_hash': contract_hash,
            'completion_authority': 'current controller measurements and final consumer checks',
        })
        _record(context, 'RetryPolicy', {
            'sequential_gates': True, 'preserve_original_contract': True,
            'final_failure': 'trace full history and reopen demonstrated causes plus consumed descendants',
            'unchanged_retry': 'retain failure and require causal inquiry',
            'finite_host_boundary': 'incomplete, never completed',
        })
    kind = event.get('kind') or event.get('action') or 'controller_observation'
    _record(context, 'VerificationRecord', {
        'target': {'loop_id': loop_id, 'contract_hash': contract_hash},
        'evidence': [{'controller_event_hash': identity,
                      'event': _event_reference(event)}],
        'mutates_core': False, 'assurance': 'measured predicates only',
        'semantic_quality_certified': False,
    }, role='Verifier', refs=[identity])
    failures = copy.deepcopy(state.get('failures', state.get('findings', [])))
    if isinstance(failures, dict):
        failures = list(failures.values())
    _record(context, 'ViolationSet', {'items': failures,
                                     'controller_event_hash': identity})
    if any(word in str(kind).lower() for word in ('repair', 'rewind', 'invalidate')):
        _record(context, 'RepairContract', {
            'contract_hash': contract_hash, 'event_hash': identity,
            'source': 'controller causal repair record',
            'decision': _event_reference(event),
            'protected_requirement_ids': [r['id'] for r in contract['requirements']],
        })
    context['observed_events'].append(identity)
    prior = narrative.replay(context['ncl'], project_id=project_id)
    accepted = {
        'loop_id': loop_id, 'contract_hash': contract_hash,
        'observed_events': list(context['observed_events']),
        'last_event_hash': identity, 'last_event_kind': kind,
        'reported_controller_status': state.get('status'),
        'current_gate': state.get('current_gate'),
        'scope': 'Accepted operational observations; no inferred quality or physical outcome',
    }
    context['ncl'] = narrative.apply_event(context['ncl'], {
        'event_id': 'verification:' + loop_id + ':' + identity,
        'kind': 'authored_canon', 'expected_version': prior['version'],
        'delta': {'verification': accepted},
    }, project_id)
    context['latest_event'] = _event_reference(event)
    validate(context, project_id=project_id, loop_id=loop_id,
             contract_hash=contract_hash)
    atomic_json(path, context)
    return summary(context, path)


def summary(context, path=None):
    replayed = validate(context)
    return {'schema': SCHEMA, 'loop_id': context['loop_id'],
            'contract_hash': context['contract_hash'],
            'cps_version': context['cps']['kernel']['version'],
            'ncl_version': replayed['version'],
            'ncl_lineage_digest': replayed['lineage_digest'],
            'observed_event_count': len(context['observed_events']),
            'model_calls_during_replay': replayed['model_calls'],
            'path': str(path) if path is not None else None,
            'scope': 'CPS contract and repair records; NCL deterministic accepted-event replay'}


def replay_context(folder):
    path = Path(folder) / 'cps_ncl_context.json'
    context = json.loads(path.read_text(encoding='utf-8'))
    return {'context': summary(context, path), 'accepted_state': validate(context)['canon']}
