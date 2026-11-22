"""Close only an exactly evidenced, synchronously rejected authoring edit.

This path never submits the old action again. A missing acknowledgement of an
external operation, a running worker, or a partially prepared authoring commit
remains unresolved. Callers provide an identity, not a desired outcome.

The checkpoint basis includes the implementation. A rejected request retained
under an older application is historical evidence, not permission to rebind its
source or resume it under changed code.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import time

from .authoring_requests import AuthoringRequestRejected, LEGACY_RECONCILABLE_ERRORS, validate_edit_request
from .file_lock import exclusive_file_lock
from .provenance import file_sha256, implementation_hash, source_basis, verify_retained
from .store import ProjectStore, atomic_json, digest


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _require(condition, message):
    if not condition:
        raise ValueError('Continuation reconciliation refused: ' + message)


def _receipt_result(path, value, *, idempotent=False):
    return {'status': 'reconciled', 'outcome': value['outcome'],
            'task_id': value['request']['task_id'], 'run_id': value['request']['run_id'],
            'request_id': value['request']['request_id'],
            'arguments_sha256': value['request']['arguments_sha256'],
            'receipt_path': str(path), 'receipt_sha256': file_sha256(path),
            'replayed': False, 'source_changed': False, 'idempotent': idempotent,
            'scope': 'The retained structural rejection was acknowledged; original task requirements and failed evidence remain unchanged'}


def _verify_receipt(path, request):
    value = _read(path)
    _require(value.get('request') == request, 'retained reconciliation names a different action')
    _require(digest({key: item for key, item in value.items() if key != 'receipt_hash'}) == value.get('receipt_hash'),
             'retained reconciliation receipt changed')
    for item in value['evidence']:
        retained = Path(item['retained_path']).resolve()
        _require(retained.is_relative_to(Path(path).parent.resolve()) and retained.is_file()
                 and file_sha256(retained) == item['sha256'], 'retained reconciliation evidence changed')
    return value


def reconcile_rejected_action(controller, request):
    """Acknowledge one legacy precommit rejection without inventing an ACK."""
    from .authoring_session import AuthoringSession
    from .task_continuation import _identity, PROTOCOL
    from .verification_loop import VerificationLoop

    _require(isinstance(request, dict) and set(request) == {
        'task_id', 'run_id', 'request_id', 'arguments_sha256'}, 'exact task, run, request and argument identities are required')
    request = copy.deepcopy(request)
    for key in ('task_id', 'run_id', 'request_id'):
        _identity(request[key])
    _identity(request['arguments_sha256'], 64)
    task_id, run_id, request_id = (request[key] for key in ('task_id', 'run_id', 'request_id'))
    run_path = controller._run_path(run_id)
    folder = controller.folder / 'reconciliations' / digest(request)
    receipt_path = folder / 'receipt.json'
    task_lock = controller.folder / ('task-' + task_id + '.lock')
    with exclusive_file_lock(task_lock):
        run_bytes = run_path.read_bytes()
        record = json.loads(run_bytes)
        _require(record.get('task_id') == task_id and record.get('id') == run_id, 'run belongs to another task')
        prior = [row for row in record.get('reconciliations', []) if row.get('request') == request]
        if prior:
            _require(len(prior) == 1 and Path(prior[0]['path']).resolve() == receipt_path.resolve()
                     and file_sha256(receipt_path) == prior[0]['sha256'], 'reconciliation index changed')
            return _receipt_result(receipt_path, _verify_receipt(receipt_path, request), idempotent=True)
        active = record.get('active_action') or {}
        _require(record.get('status') in {'failed', 'requires_reconciliation'} and not record.get('active_worker'),
                 'the submitted action has no conclusive synchronous failure')
        _require(active.get('operation') == 'authoring.edit' and active.get('read_only') is False,
                 'only a rejected owned authoring.edit is supported; unknown external effects remain blocked')
        _require(all(active.get(key) == request[key] for key in ('task_id', 'request_id', 'arguments_sha256')),
                 'active action identity differs from the requested reconciliation')
        turns = [row for row in record['turns'] if row.get('request_id') == request_id]
        _require(len(turns) == 1 and turns[0] is record['turns'][-1], 'active turn is missing or not final')
        turn = turns[0]
        _require(turn.get('status') == 'failed' and isinstance(turn.get('error'), str)
                 and not turn.get('execution_results') and len(turn.get('actions', [])) == 1,
                 'recovery requires a single synchronously rejected action without earlier unacknowledged effects')

        adapter_folder = controller.runs / run_id / request_id
        adapter_path = adapter_folder / 'receipt.json'
        adapter = _read(adapter_path)
        _require(adapter == turn.get('adapter_receipt') and adapter.get('status') == 'executed'
                 and adapter.get('process_exit_code') == 0 and adapter.get('error') is None,
                 'exact successful adapter receipt is unavailable')
        evidence_paths = [run_path, adapter_path]
        for key, name in (('input', 'input.json'), ('output', 'stdout.json'), ('stderr', 'stderr.txt')):
            path = Path(adapter[key + '_path']).resolve()
            _require(path == (adapter_folder / name).resolve() and path.is_file()
                     and file_sha256(path) == adapter[key + '_sha256'], 'adapter ' + key + ' bytes changed')
            evidence_paths.append(path)
        message = _read(adapter['input_path'])
        answer = _read(adapter['output_path'])
        _require(message.get('protocol') == PROTOCOL and message.get('request_id') == request_id
                 and message.get('kind') == 'propose' and message.get('context', {}).get('task_id') == task_id,
                 'adapter input correlation changed')
        _require(answer.get('protocol') == PROTOCOL and answer.get('request_id') == request_id
                 and answer.get('actions') == turn['actions'], 'adapter proposal or stored action changed')
        context = message['context']
        _require(digest(context) == turn.get('context_sha256'), 'adapter context hash changed')
        capture_id = _identity(context.get('snapshot_handle'), 64)
        capture_path = controller.views / (capture_id + '.json')
        capture = _read(capture_path)
        _require(digest(capture) == capture_id and capture.get('task_id') == task_id,
                 'original immutable task capture changed')
        evidence_paths.append(capture_path)
        owned = capture.get('authoring') or {}
        ownership = capture.get('authoring_ownership') or {}
        _require(owned and ownership and owned.get('session_id') == ownership.get('session_id')
                 and context.get('authoring') == owned and context.get('authoring_ownership') == ownership,
                 'action has no exact captured production ownership')
        action = turn['actions'][0]
        _require(action.get('operation') == 'authoring.edit' and isinstance(action.get('arguments'), dict),
                 'retained action is not an authoring edit')
        arguments = copy.deepcopy(action['arguments'])
        _require(arguments.get('session_id', owned['session_id']) == owned['session_id'], 'action names a foreign authoring session')
        arguments['session_id'] = owned['session_id']
        _require(digest(arguments) == request['arguments_sha256'], 'retained exact action arguments changed')
        try:
            validate_edit_request(arguments)
        except AuthoringRequestRejected as exc:
            rejection = exc
        else:
            raise ValueError('Continuation reconciliation refused: the action is not structurally rejected before execution')
        _require(rejection.code in LEGACY_RECONCILABLE_ERRORS and str(rejection) == turn['error'],
                 'current structural rejection does not prove the original precommit failure')
        _require(arguments['base_revision'] == owned['base_revision']
                 and arguments['expected_checkpoint'] == owned['checkpoint_id'], 'rejected action was based on another checkpoint')

        task_path = controller._task_path(task_id)
        task = _read(task_path)
        _require(digest(task) == active.get('before_task_sha256') == digest(capture['task']), 'task changed since rejected dispatch')
        _require(not task_path.with_suffix('.cancel').exists(), 'owner has stopped the task')
        binding = task.get('verification_loop') or {}
        _require(ownership['loop_id'] == binding.get('loop_id')
                 and digest(task.get('production_contract')) == binding.get('contract_hash'), 'original task contract or loop identity changed')
        loop_root = controller.store.project_dir / 'history' / 'verification_loops' / binding['loop_id']
        contract_path = loop_root / 'contract.json'
        state_path = loop_root / 'state.json'
        contract, loop = _read(contract_path), _read(state_path)
        _require(digest(contract) == binding['contract_hash'] and contract == task['production_contract'], 'original verification contract changed')
        origin = VerificationLoop(controller.service)._receipt(loop, ownership['receipt_id'])
        _require(origin['receipt_hash'] == ownership['receipt_hash'] and origin['operation'] == 'authoring.produce'
                 and origin['phase'] == 'work' and origin['gate_id'] == ownership['gate_id']
                 and origin.get('result', {}).get('session_id') == owned['session_id'], 'original production invocation does not own this session')
        origin_path = Path(ownership['receipt_path']).resolve()
        _require(origin_path == Path(loop['receipt_index'][ownership['receipt_id']]['path']).resolve(), 'production receipt path changed')
        evidence_paths.extend((task_path, contract_path, state_path, origin_path))
        config = controller._configuration()
        _require(config is not None and config.get('adapter_id') == record['adapter_id']
                 and config.get('body_basis') == adapter['body_basis']
                 and controller._body_basis(config) == adapter['body_basis'], 'configured adapter identity or bytes changed')

        authoring = AuthoringSession(controller.service)
        session_folder = authoring._folder(owned['session_id'])
        session_path = session_folder / 'session.json'
        with exclusive_file_lock(session_folder / 'session.lock'):
            with controller.store.lock, exclusive_file_lock(controller.store.project_dir / 'history' / 'transaction.lock'):
                # Do not call the session's recovery loader until pending work
                # has been excluded; reconciliation never resumes a commit.
                raw_session = _read(session_path)
                _require(not raw_session.get('pending'), 'authoring has a prepared or unknown transaction')
                state = authoring._load(owned['session_id'])
                _require(state['checkpoint']['id'] == owned['checkpoint_id']
                         and state['checkpoint']['basis'] == owned['checkpoint']['basis'], 'authoring checkpoint changed')
                action_id = arguments['action_id']
                _require(action_id not in state.get('actions', {})
                         and not (session_folder / ('action-' + action_id + '.json')).exists(),
                         'authoring has a successful or unindexed response for this action')
                current_store = ProjectStore.open(controller.store.project_dir)
                current_source = current_store.snapshot()
                source_path = controller.store.project_dir / 'project.json'
                basis = source_basis(current_source, controller.store.project_dir)
                _require(basis == owned['checkpoint']['basis'] and current_source['revision'] == arguments['base_revision']
                         and file_sha256(source_path) == capture['source_sha256'], 'source, assets, implementation or persisted source bytes changed')
                head_source = authoring._head_source(state)
                _require(digest(current_source) == digest(head_source), 'current source differs from the immutable checkpoint')
                journal_path = controller.store.project_dir / 'history' / 'journal.ndjson'
                marker = 'authoring:' + owned['session_id'] + ':' + action_id
                if journal_path.is_file():
                    for line in journal_path.read_text(encoding='utf-8').splitlines():
                        entry = json.loads(line)
                        _require(entry.get('args', {}).get('script') != marker, 'store journal contains an actual commit for this action')
                    evidence_paths.append(journal_path)
                evidence_paths.extend((session_path, source_path, Path(state['checkpoint']['source_path']),
                                       Path(state['checkpoint']['retained_manifest'])))
                verify_retained(state['checkpoint']['retained_manifest'])
                if receipt_path.exists():
                    receipt = _verify_receipt(receipt_path, request)
                    _require(receipt['original_run_sha256'] == hashlib.sha256(run_bytes).hexdigest()
                             and receipt['source_basis'] == basis, 'partially written reconciliation no longer describes this state')
                else:
                    folder.mkdir(parents=True, exist_ok=True)
                    evidence = []
                    for index, original in enumerate(dict.fromkeys(Path(path).resolve() for path in evidence_paths)):
                        payload = run_bytes if original == run_path.resolve() else original.read_bytes()
                        retained = folder / ('evidence-' + str(index).zfill(2) + '-' + original.name)
                        if retained.exists():
                            _require(retained.read_bytes() == payload, 'partial reconciliation evidence changed')
                        else:
                            retained.write_bytes(payload)
                        evidence.append({'original_path': str(original), 'retained_path': str(retained),
                                         'sha256': hashlib.sha256(payload).hexdigest(), 'bytes': len(payload)})
                    receipt = {'schema': 'imaginery.continuation-reconciliation.v051', 'request': request,
                               'outcome': 'rejected_before_source_mutation', 'created_ns': time.time_ns(),
                               'original_run_sha256': hashlib.sha256(run_bytes).hexdigest(),
                               'operation': 'authoring.edit', 'arguments': arguments,
                               'rejection': {'code': rejection.code, 'message': str(rejection)},
                               'source_basis': basis, 'checkpoint_id': state['checkpoint']['id'],
                               'session_id': state['id'], 'ownership': ownership,
                               'implementation_hash': implementation_hash(), 'evidence': evidence,
                               'proof': {'adapter_bytes_verified': True, 'original_capture_verified': True,
                                         'precommit_structural_rejection_reproduced': True,
                                         'same_source_checkpoint_and_task': True, 'pending_transaction_absent': True,
                                         'successful_action_ledger_entry_absent': True, 'matching_store_commit_absent': True},
                               'replayed': False, 'source_changed': False}
                    receipt['receipt_hash'] = digest(receipt)
                    atomic_json(receipt_path, receipt)
                # A durable proof exists before the unresolved marker closes.
                # Failure here can be retried from the same receipt without
                # invoking authoring.edit or changing any source data.
                event = controller._append_event(task_id, 'acknowledged_rejected_authoring_action', {
                    'run_id': run_id, 'request_id': request_id,
                    'receipt_path': str(receipt_path), 'receipt_sha256': file_sha256(receipt_path)})
                record.setdefault('reconciliations', []).append({'request': request, 'path': str(receipt_path),
                    'sha256': file_sha256(receipt_path), 'event_hash': event['event_hash']})
                record.setdefault('closed_actions', []).append({'action': copy.deepcopy(active),
                    'outcome': receipt['outcome'], 'reconciliation_path': str(receipt_path)})
                record.pop('active_action')
                record.update(status='failed', reason='The exact authoring request was rejected before mutation; a fresh proposal may continue the unchanged task.')
                atomic_json(run_path, record)
                return _receipt_result(receipt_path, receipt)
