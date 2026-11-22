"""Retain an ordinary task's production owner after its build gate completes.

Ownership comes from exact invocation receipts of that task's unchanged loop.
A measured source repair can reopen existing work with its retained evidence;
it never supplies acceptance or changes the original work arguments/checks.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .provenance import source_basis


def authoring_owner(service, state):
    from .verification_loop import VerificationLoop

    if state.get('status') == 'integrity_error':
        return None, None
    declared = {gate['id'] for gate in state['contract']['gates']
                if any(work.get('operation') == 'authoring.produce' for work in gate['work'])}
    if not declared:
        return None, None
    driver = VerificationLoop(service)
    origins = []
    for receipt_id, entry in state['receipt_index'].items():
        if entry.get('gate_id') not in declared or entry.get('phase') != 'work':
            continue
        receipt = driver._receipt(state, receipt_id)
        result = receipt.get('result')
        if (receipt['operation'] == 'authoring.produce' and receipt['status'] in {'pending', 'passed'}
                and isinstance(result, dict) and result.get('session_id')):
            origins.append(receipt)
    if not origins:
        return None, None
    pending = state.get('pending') or {}
    target = ((pending.get('poll') or {}).get('args') or {}).get('session_id')
    if target:
        origins = [row for row in origins if row['result']['session_id'] == target]
        if not origins:
            raise ValueError('Pending production session has no exact owned origin receipt')
    latest = max(origins, key=lambda row: (row['created_ns'], row['id']))
    session_id = latest['result']['session_id']
    current = service.call('authoring.read', {'session_id': session_id})
    ownership = {'loop_id': state['loop_id'], 'gate_id': latest['gate_id'],
                 'receipt_id': latest['id'], 'receipt_hash': latest['receipt_hash'],
                 'receipt_path': state['receipt_index'][latest['id']]['path'],
                 'session_id': session_id,
                 'scope': 'Exact original production invocation; retained across final review and source repair.'}
    return current, ownership


def resume_measured_repair(service, task, ownership, request, result):
    """Attach an actual owned repair to affected existing work and recheck it.

The authoring edit has already committed through Diagnosis. Its original
observation contract and exact worker evidence are revalidated before the
verification loop is allowed to rerun anything. This is a repair admission,
never a visual review or a completed-task result.
    """
    from .control_wiring import _native_diagnosis_dependencies
    from .diagnosis import Diagnosis
    from .verification_loop import summarize_for_host

    if not result.get('applied') or not ownership:
        return None
    binding = task['verification_loop']
    if ownership['loop_id'] != binding['loop_id']:
        raise ValueError('Measured repair owner differs from the task verification loop')
    if ((result.get('authoring_request') or {}).get('session_id') != ownership['session_id']
            or (result.get('application') or {}).get('session_id') != ownership['session_id']):
        raise ValueError('Measured repair was not applied through the owned production session')
    diagnosis = Diagnosis(service)
    folder, record, contract = diagnosis._read(request['diagnosis_id'])
    trial = diagnosis._trial(folder, record, request['trial_id'])
    saved = next((row for row in record['repairs'] if row['id'] == result['id']), None)
    repair_path = folder / (result['id'] + '.repair.json')
    if saved is None or json.loads(repair_path.read_text()) != saved:
        raise ValueError('Measured repair application has no unchanged retained receipt')
    diagnosis._verify_result(saved['measurement'], saved['actual_receipt'])
    service.store.refresh()
    if (saved.get('passed') is not True or not all(row['passed'] for row in saved['checks'])
            or saved.get('applied_basis') != source_basis(service.store.snapshot(), service.store.project_dir)):
        raise ValueError('Owned repair no longer describes the current measured source')

    state = service.call('verification.status', {'loop_id': binding['loop_id']})
    if state['contract_hash'] != binding['contract_hash']:
        raise ValueError('Production repair cannot replace the original verification contract')
    if state.get('context_error') or state['status'] in {'integrity_error', 'cancelled', 'escalated'}:
        return summarize_for_host(state)
    if state.get('current_blockers'):
        causes = set()
        for identity in state['current_blockers']:
            failure = state['failures'][identity]
            ancestors = failure.get('trace', {}).get('candidate_cause_gate_ids', [])
            if (failure['kind'] not in {'stale_evidence', 'check_failed'}
                    or ownership['gate_id'] not in ancestors):
                return {**summarize_for_host(state), 'repair_admission': 'requires_inquiry',
                        'reason': 'An unresolved failure is outside this measured production repair.'}
            causes.add(failure['earliest_unresolved_gate'])
        evidence = [Path(ownership['receipt_path']), folder / 'contract.json',
                    folder / (trial['id'] + '.trial.json'), repair_path]
        if contract.get('native'):
            evidence.extend(_native_diagnosis_dependencies(folder, contract, trial, saved))
        else:
            evidence.extend(Path(row['path']) for row in saved['measurement'].get('artifacts', []))
            run = Path(saved['actual_receipt']['run_path'])
            evidence.extend(run / name for name in ('input.json', 'output.json', 'receipt.json'))
        dependencies = list(dict.fromkeys(str(path.resolve()) for path in evidence))
        updates = {}
        for identity in causes:
            work = copy.deepcopy(state['effective_work'][identity])
            # Preserve every original operation and argument. The new actual
            # input is the independently measured, already committed repair.
            for spec in work:
                spec['dependencies'] = list(dict.fromkeys(spec.get('dependencies', []) + dependencies))
            updates[identity] = work
        resumed = service.call('verification.repair', {
            'loop_id': binding['loop_id'], 'failure_ids': state['current_blockers'],
            'cause_gate_ids': sorted(causes), 'work_updates': updates,
            'expected_event_hash': state['event_hash'],
            'rationale': 'Recheck the original production work and every original consumer after the exact owned native repair.'})
        state = resumed
    if state['status'] == 'ready':
        latest = service.call('task.status', {'task_id': task['id']})
        owned = [step for step in latest['steps'] if step['operation'] == 'verification.run'
                 and step.get('args', {}).get('loop_id') == binding['loop_id']]
        if len(owned) != 1:
            raise ValueError('Production task has no unique original verification driver')
        if latest['items'][owned[0]['id']]['status'] == 'failed':
            service.call('task.retry', {'task_id': task['id'], 'step_id': owned[0]['id']})
    return summarize_for_host(state)
